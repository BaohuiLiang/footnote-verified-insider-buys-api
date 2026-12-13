import http from "node:http";
import worker, { DISCLAIMER, SERVICE_NAME } from "./worker.ts";
import type { D1Database, D1PreparedStatement, D1Result, Env } from "./types.ts";

const PORT = Number.parseInt(process.env.PORT ?? "3000", 10) || 3000;
const HOST = "0.0.0.0";

function createLocalEmptyD1(): D1Database {
  return {
    prepare(query: string): D1PreparedStatement {
      const normalized = query.replace(/\s+/g, " ").trim();
      const stmt: D1PreparedStatement = {
        bind(): D1PreparedStatement {
          return stmt;
        },
        async first<T = Record<string, unknown>>(): Promise<T | null> {
          if (normalized.includes("MAX(latest_date) AS data_as_of")) {
            return { data_as_of: null } as T;
          }
          return null;
        },
        async all<T = Record<string, unknown>>(): Promise<D1Result<T>> {
          return { results: [], success: true };
        },
        async run<T = Record<string, unknown>>(): Promise<D1Result<T>> {
          return { results: [], success: true };
        },
      };
      return stmt;
    },
  };
}

const localDb = createLocalEmptyD1();

const server = http.createServer(async (req, res) => {
  try {
    const hostHeader = req.headers.host ?? `localhost:${PORT}`;
    const reqUrl = new URL(req.url ?? "/", `http://${hostHeader}`);

    if (req.method === "GET" && reqUrl.pathname === "/") {
      const info = {
        service: SERVICE_NAME,
        mode: "local-dev",
        disclaimer: DISCLAIMER,
        endpoints: [
          "GET /health",
          "GET /v1/verified-buys?date=&min_amount=&limit=",
          "GET /v1/verified-buys/{ticker}?days=90",
          "GET /v1/exclusions?date=",
        ],
        auth_header: "X-RapidAPI-Proxy-Secret",
        auth_configured: Boolean(process.env.RAPIDAPI_PROXY_SECRET?.trim()),
      };
      const payload = JSON.stringify(info, null, 2);
      res.writeHead(200, {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
      });
      res.end(payload);
      return;
    }

    const headers = new Headers();
    for (const [key, value] of Object.entries(req.headers)) {
      if (Array.isArray(value)) {
        for (const item of value) {
          headers.append(key, item);
        }
      } else if (typeof value === "string") {
        headers.set(key, value);
      }
    }

    const webRequest = new Request(reqUrl.toString(), {
      method: req.method ?? "GET",
      headers,
    });

    const env: Env = {
      DB: localDb,
      RAPIDAPI_PROXY_SECRET: process.env.RAPIDAPI_PROXY_SECRET,
    };

    const webResponse = await worker.fetch(webRequest, env);
    const responseHeaders: Record<string, string> = {};
    webResponse.headers.forEach((value, key) => {
      responseHeaders[key] = value;
    });

    res.writeHead(webResponse.status, responseHeaders);
    const bodyText = await webResponse.text();
    res.end(bodyText);
  } catch {
    res.writeHead(500, {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    });
    res.end(
      JSON.stringify({
        error: "internal_error",
        message: "An unexpected server error occurred.",
      }),
    );
  }
});

server.listen(PORT, HOST, () => {
  console.log(`${SERVICE_NAME} local dev server listening on http://${HOST}:${PORT}`);
});
