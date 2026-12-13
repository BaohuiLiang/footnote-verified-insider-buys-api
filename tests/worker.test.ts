import assert from "node:assert/strict";
import crypto from "node:crypto";
if (!globalThis.crypto) {
  Object.defineProperty(globalThis, "crypto", { value: crypto.webcrypto });
}
import { describe, it } from "node:test";
import { createWorkerHandler, DISCLAIMER } from "../src/worker.ts";
import type {
  D1Database,
  D1PreparedStatement,
  D1Result,
  Env,
  ExclusionRow,
  VerifiedBuyRow,
} from "../src/types.ts";

const TEST_SECRET = "test-rapidapi-proxy-secret-value";
const TEST_AGENT_TOKEN = "test-agent-market-bearer-token";
const TEST_NEAR_SECRET = "test-near-webhook-hmac-secret";

const FIXTURE_VERIFIED_BUYS: VerifiedBuyRow[] = [
  {
    id: 1,
    accession_number: "0000950170-26-001001",
    filing_date: "2026-03-10",
    transaction_date: "2026-03-09",
    ticker: "ACME",
    issuer_cik: "0001000001",
    issuer_name: "Acme Widgets Corp",
    insider_cik: "0002000001",
    insider_name: "Example Jane",
    insider_title: "Chief Executive Officer",
    is_director: 1,
    is_officer: 1,
    is_ten_percent_owner: 0,
    security_title: "Common Stock",
    transaction_code: "P",
    shares: 50000,
    price_per_share: 50,
    amount_usd: 2500000,
    ownership_nature: "D",
    transaction_count: 2,
    cluster_insider_count: 2,
    footnote_count: 0,
    score: 78,
    score_purchase_size: 16,
    score_insider_seniority: 25,
    score_cluster_buying: 12,
    score_purchase_pattern: 15,
    score_voluntariness: 10,
    source_url: "https://www.sec.gov/Archives/edgar/data/1000001/000095017026001001/0000950170-26-001001.txt",
    verified_at: "2026-03-10T22:00:00Z",
  },
  {
    id: 2,
    accession_number: "0000950170-26-001007",
    filing_date: "2026-03-10",
    transaction_date: "2026-03-09",
    ticker: "DUAL",
    issuer_cik: "0001000007",
    issuer_name: "Dual Class Holdings Inc",
    insider_cik: "0002000007",
    insider_name: "Fixture Riley",
    insider_title: "Chief Financial Officer",
    is_director: 1,
    is_officer: 1,
    is_ten_percent_owner: 0,
    security_title: "Class A Common Stock",
    transaction_code: "P",
    shares: 30000,
    price_per_share: 50,
    amount_usd: 1500000,
    ownership_nature: "D",
    transaction_count: 1,
    cluster_insider_count: 1,
    footnote_count: 0,
    score: 58,
    score_purchase_size: 10,
    score_insider_seniority: 22,
    score_cluster_buying: 4,
    score_purchase_pattern: 12,
    score_voluntariness: 10,
    source_url: "https://www.sec.gov/Archives/edgar/data/1000007/000095017026001007/0000950170-26-001007.txt",
    verified_at: "2026-03-10T22:01:00Z",
  },
  {
    id: 3,
    accession_number: "0000950170-25-000501",
    filing_date: "2025-11-01",
    transaction_date: "2025-10-31",
    ticker: "ACME",
    issuer_cik: "0001000001",
    issuer_name: "Acme Widgets Corp",
    insider_cik: "0002000001",
    insider_name: "Example Jane",
    insider_title: "Chief Executive Officer",
    is_director: 1,
    is_officer: 1,
    is_ten_percent_owner: 0,
    security_title: "Common Stock",
    transaction_code: "P",
    shares: 100000,
    price_per_share: 40,
    amount_usd: 4000000,
    ownership_nature: "D",
    transaction_count: 1,
    cluster_insider_count: 1,
    footnote_count: 0,
    score: 67,
    score_purchase_size: 16,
    score_insider_seniority: 25,
    score_cluster_buying: 4,
    score_purchase_pattern: 12,
    score_voluntariness: 10,
    source_url: "https://www.sec.gov/Archives/edgar/data/1000001/000095017025000501/0000950170-25-000501.txt",
    verified_at: "2025-11-01T22:00:00Z",
  },
];

const FIXTURE_EXCLUSIONS: ExclusionRow[] = [
  {
    id: 1,
    accession_number: "0000950170-26-001004",
    filing_date: "2026-03-10",
    ticker: "DLTA",
    issuer_cik: "0001000004",
    issuer_name: "Delta Photonics Corp",
    insider_cik: "0002000004",
    insider_name: "Specimen Alex",
    security_title: "Common Stock",
    transaction_code: "P",
    amount_usd: 2000000,
    reason: "10b5-1",
    reason_detail: "Blanket filing-level 10b5-1 indicator detected in F9 ('10b5-1').",
    source_url: "https://www.sec.gov/Archives/edgar/data/1000004/000095017026001004/0000950170-26-001004.txt",
    excluded_at: "2026-03-10T22:00:00Z",
  },
  {
    id: 2,
    accession_number: "0000950170-26-001005",
    filing_date: "2026-03-09",
    ticker: "ECHO",
    issuer_cik: "0001000005",
    issuer_name: "Echo Robotics Inc",
    insider_cik: "0002000005",
    insider_name: "Fixture Jordan",
    security_title: "Common Stock",
    transaction_code: "P",
    amount_usd: 1800000,
    reason: "directed_share_ipo_allocation",
    reason_detail: "Directed share or IPO allocation indicator detected in F1 ('directed share program').",
    source_url: "https://www.sec.gov/Archives/edgar/data/1000005/000095017026001005/0000950170-26-001005.txt",
    excluded_at: "2026-03-09T22:00:00Z",
  },
];

interface ScanRunRow {
  filing_date: string;
  filings_scanned: number;
  verified_count: number;
  excluded_filings_count: number;
  non_candidate_count: number;
  skipped_count: number;
}

const FIXTURE_SCAN_RUNS: ScanRunRow[] = [
  {
    filing_date: "2026-03-10",
    filings_scanned: 42,
    verified_count: 2,
    excluded_filings_count: 1,
    non_candidate_count: 39,
    skipped_count: 0,
  },
];

interface MockDbOptions {
  scanRuns?: ScanRunRow[];
  verifiedBuys?: VerifiedBuyRow[];
  exclusions?: ExclusionRow[];
  failWithUnsuccessfulResult?: boolean;
  throwOnQuery?: boolean;
}

function createMockD1(options: MockDbOptions = {}): D1Database {
  const scanRuns = options.scanRuns ?? FIXTURE_SCAN_RUNS;
  const verifiedBuys = options.verifiedBuys ?? FIXTURE_VERIFIED_BUYS;
  const exclusions = options.exclusions ?? FIXTURE_EXCLUSIONS;

  return {
    prepare(query: string): D1PreparedStatement {
      let boundValues: unknown[] = [];

      const execute = (): unknown[] => {
        if (options.throwOnQuery) {
          throw new Error("Simulated D1 connection failure");
        }
        const normalized = query.replace(/\s+/g, " ").trim();

        if (normalized.includes("MAX(latest_date) AS data_as_of")) {
          const allDates = [
            ...scanRuns.map((r) => r.filing_date),
            ...verifiedBuys.map((r) => r.filing_date),
            ...exclusions.map((r) => r.filing_date),
          ].sort();
          const latest = allDates.length > 0 ? allDates[allDates.length - 1] : null;
          return [{ data_as_of: latest }];
        }

        if (normalized.includes("FROM scan_runs WHERE filing_date = ?")) {
          const [date] = boundValues as [string];
          return scanRuns.filter((r) => r.filing_date === date);
        }

        if (normalized.includes("FROM verified_buys WHERE filing_date = ? AND amount_usd >= ?")) {
          const [date, minAmount, limit] = boundValues as [string, number, number];
          return verifiedBuys
            .filter((r) => r.filing_date === date && r.amount_usd >= minAmount)
            .sort((a, b) => b.score - a.score || b.amount_usd - a.amount_usd || b.id - a.id)
            .slice(0, limit);
        }

        if (normalized.includes("FROM verified_buys WHERE amount_usd >= ?")) {
          const [minAmount, limit] = boundValues as [number, number];
          return verifiedBuys
            .filter((r) => r.amount_usd >= minAmount)
            .sort(
              (a, b) =>
                b.filing_date.localeCompare(a.filing_date) ||
                b.score - a.score ||
                b.amount_usd - a.amount_usd ||
                b.id - a.id,
            )
            .slice(0, limit);
        }

        if (normalized.includes("FROM verified_buys WHERE UPPER(ticker) = ? AND filing_date >= ?")) {
          const [ticker, cutoff, limit] = boundValues as [string, string, number];
          return verifiedBuys
            .filter((r) => r.ticker.toUpperCase() === ticker && r.filing_date >= cutoff)
            .sort(
              (a, b) =>
                b.filing_date.localeCompare(a.filing_date) ||
                b.score - a.score ||
                b.amount_usd - a.amount_usd,
            )
            .slice(0, limit);
        }

        if (normalized.includes("FROM exclusions WHERE UPPER(ticker) = ? AND filing_date >= ?")) {
          const [ticker, cutoff, limit] = boundValues as [string, string, number];
          return exclusions
            .filter((r) => (r.ticker ?? "").toUpperCase() === ticker && r.filing_date >= cutoff)
            .sort((a, b) => b.filing_date.localeCompare(a.filing_date) || b.id - a.id)
            .slice(0, limit);
        }

        if (normalized.includes("FROM exclusions WHERE filing_date = ?")) {
          const [date, limit] = boundValues as [string, number];
          return exclusions
            .filter((r) => r.filing_date === date)
            .sort((a, b) => b.id - a.id)
            .slice(0, limit);
        }

        if (normalized.includes("FROM exclusions ORDER BY")) {
          const [limit] = boundValues as [number];
          return [...exclusions]
            .sort((a, b) => b.filing_date.localeCompare(a.filing_date) || b.id - a.id)
            .slice(0, limit);
        }

        throw new Error(`Unexpected SQL query in mock D1: ${normalized}`);
      };

      const stmt: D1PreparedStatement = {
        bind(...values: unknown[]): D1PreparedStatement {
          boundValues = values;
          return stmt;
        },
        async first<T = Record<string, unknown>>(): Promise<T | null> {
          const rows = execute();
          return (rows[0] as T | undefined) ?? null;
        },
        async all<T = Record<string, unknown>>(): Promise<D1Result<T>> {
          if (options.failWithUnsuccessfulResult) {
            return { results: [], success: false, error: "D1 internal failure" };
          }
          const rows = execute() as T[];
          return { results: rows, success: true };
        },
        async run<T = Record<string, unknown>>(): Promise<D1Result<T>> {
          return { results: [], success: true };
        },
      };
      return stmt;
    },
  };
}

function makeRequest(
  path: string,
  options?: { method?: string; secret?: string | null; bearerToken?: string | null },
): Request {
  const headers = new Headers();
  if (options?.bearerToken !== undefined) {
    if (options.bearerToken !== null) {
      headers.set("Authorization", `Bearer ${options.bearerToken}`);
    }
  } else {
    const secret = options?.secret === undefined ? TEST_SECRET : options.secret;
    if (secret !== null) {
      headers.set("X-RapidAPI-Proxy-Secret", secret);
    }
  }
  return new Request(`https://api.example.com${path}`, {
    method: options?.method ?? "GET",
    headers,
  });
}

function signNearBody(secret: string, body: string): string {
  return crypto.createHmac("sha256", secret).update(body).digest("hex");
}

function makeNearWebhookRequest(
  body: string,
  options?: { method?: string; signature?: string | null; headerName?: string },
): Request {
  const headers = new Headers({ "Content-Type": "application/json" });
  if (options?.signature !== null) {
    const sig = options?.signature ?? signNearBody(TEST_NEAR_SECRET, body);
    headers.set(options?.headerName ?? "X-NEAR-Signature", sig);
  }
  return new Request("https://api.example.com/near/webhook", {
    method: options?.method ?? "POST",
    headers,
    body: (options?.method ?? "POST") === "GET" ? undefined : body,
  });
}

describe("Cloudflare Worker API", () => {
  const handler = createWorkerHandler({ now: () => new Date("2026-03-15T12:00:00Z") });
  const env: Env = {
    DB: createMockD1(),
    RAPIDAPI_PROXY_SECRET: TEST_SECRET,
    AGENT_MARKET_TOKEN: TEST_AGENT_TOKEN,
    NEAR_WEBHOOK_SECRET: TEST_NEAR_SECRET,
  };

  it("rejects missing or invalid RapidAPI proxy secret with 401 on all endpoints", async () => {
    const paths = [
      "/health",
      "/v1/verified-buys",
      "/v1/verified-buys/ACME",
      "/v1/exclusions",
    ];
    for (const path of paths) {
      const missingRes = await handler.fetch(makeRequest(path, { secret: null }), env);
      assert.equal(missingRes.status, 401);

      const invalidRes = await handler.fetch(makeRequest(path, { secret: "wrong-secret" }), env);
      assert.equal(invalidRes.status, 401);
    }
  });

  it("accepts Authorization Bearer AGENT_MARKET_TOKEN and rejects invalid tokens", async () => {
    const okRes = await handler.fetch(
      makeRequest("/v1/verified-buys/ACME?days=90", { bearerToken: TEST_AGENT_TOKEN }),
      env,
    );
    assert.equal(okRes.status, 200);
    const okBody = (await okRes.json()) as { count: number; ticker: string };
    assert.equal(okBody.ticker, "ACME");
    assert.equal(okBody.count, 1);

    const badRes = await handler.fetch(
      makeRequest("/health", { bearerToken: "wrong-bearer-token" }),
      env,
    );
    assert.equal(badRes.status, 401);
  });

  it("fails closed with 500 when neither RAPIDAPI_PROXY_SECRET nor AGENT_MARKET_TOKEN is configured", async () => {
    const res = await handler.fetch(makeRequest("/health"), {
      DB: createMockD1(),
      RAPIDAPI_PROXY_SECRET: "",
      AGENT_MARKET_TOKEN: "",
    });
    assert.equal(res.status, 500);
  });

  it("enforces read-only GET method and returns 405 for write attempts", async () => {
    const res = await handler.fetch(makeRequest("/v1/verified-buys", { method: "POST" }), env);
    assert.equal(res.status, 405);
    assert.equal(res.headers.get("Allow"), "GET");
  });

  it("GET /health returns status ok, data_as_of, filings_scanned, disclaimer, and security headers", async () => {
    const res = await handler.fetch(makeRequest("/health"), env);
    assert.equal(res.status, 200);
    assert.equal(res.headers.get("Access-Control-Allow-Origin"), null);
    assert.equal(res.headers.get("X-Content-Type-Options"), "nosniff");
    const body = (await res.json()) as Record<string, unknown>;
    assert.equal(body.status, "ok");
    assert.equal(body.data_as_of, "2026-03-10");
    assert.equal(body.filings_scanned, 42);
    assert.deepEqual(body.reconciliation, {
      verified_count: 2,
      excluded_filings_count: 1,
      non_candidate_count: 39,
      skipped_count: 0,
    });
    assert.equal(body.disclaimer, DISCLAIMER);

    const emptyRes = await handler.fetch(makeRequest("/health"), {
      DB: createMockD1({ scanRuns: [], verifiedBuys: [], exclusions: [] }),
      RAPIDAPI_PROXY_SECRET: TEST_SECRET,
    });
    assert.equal(emptyRes.status, 200);
    const emptyBody = (await emptyRes.json()) as Record<string, unknown>;
    assert.equal(emptyBody.data_as_of, null);
    assert.equal(emptyBody.filings_scanned, 0);
  });

  it("GET /v1/verified-buys filters by date, min_amount, and limit", async () => {
    const res = await handler.fetch(
      makeRequest("/v1/verified-buys?date=2026-03-10&min_amount=2000000&limit=10"),
      env,
    );
    assert.equal(res.status, 200);
    const body = (await res.json()) as {
      data: Array<Record<string, unknown>>;
      count: number;
      data_as_of: string;
      disclaimer: string;
    };
    assert.equal(body.count, 1);
    assert.equal(body.data_as_of, "2026-03-10");
    assert.equal(body.disclaimer, DISCLAIMER);
    const item = body.data[0]!;
    assert.equal(item.ticker, "ACME");
    assert.equal(item.score, 78);
    assert.deepEqual(item.relationship, {
      is_director: true,
      is_officer: true,
      is_ten_percent_owner: false,
    });
    assert.equal("recommendation" in item, false);
    assert.equal("price_target" in item, false);
  });

  it("GET /v1/verified-buys accepts blank query params and returns 200 with empty list + data_as_of when none match", async () => {
    const allRes = await handler.fetch(
      makeRequest("/v1/verified-buys?date=&min_amount=&limit="),
      env,
    );
    assert.equal(allRes.status, 200);
    const allBody = (await allRes.json()) as { count: number; filters: { date: string } };
    assert.equal(allBody.count, 2);
    assert.equal(allBody.filters.date, "2026-03-10");

    const emptyRes = await handler.fetch(
      makeRequest("/v1/verified-buys?date=2026-01-01&min_amount=1000000&limit=10"),
      env,
    );
    assert.equal(emptyRes.status, 200);
    const emptyBody = (await emptyRes.json()) as {
      data: unknown[];
      count: number;
      data_as_of: string;
    };
    assert.deepEqual(emptyBody.data, []);
    assert.equal(emptyBody.count, 0);
    assert.equal(emptyBody.data_as_of, "2026-03-10");
  });

  it("GET /v1/verified-buys/{ticker}?days=90 filters by ticker and rolling window", async () => {
    const res90 = await handler.fetch(makeRequest("/v1/verified-buys/acme?days=90"), env);
    assert.equal(res90.status, 200);
    const body90 = (await res90.json()) as {
      ticker: string;
      days: number;
      count: number;
      data_as_of: string;
    };
    assert.equal(body90.ticker, "ACME");
    assert.equal(body90.days, 90);
    assert.equal(body90.count, 1);
    assert.equal(body90.data_as_of, "2026-03-10");

    const res180 = await handler.fetch(makeRequest("/v1/verified-buys/ACME?days=180"), env);
    assert.equal(res180.status, 200);
    const body180 = (await res180.json()) as { count: number; limit: number };
    assert.equal(body180.count, 2);
    assert.equal(body180.limit, 100);

    const resLimit1 = await handler.fetch(makeRequest("/v1/verified-buys/ACME?days=180&limit=1"), env);
    assert.equal(resLimit1.status, 200);
    const bodyLimit1 = (await resLimit1.json()) as { count: number; limit: number };
    assert.equal(bodyLimit1.count, 1);
    assert.equal(bodyLimit1.limit, 1);

    const emptyTickerRes = await handler.fetch(makeRequest("/v1/verified-buys/ZZZZ?days=90"), env);
    assert.equal(emptyTickerRes.status, 200);
    const emptyBody = (await emptyTickerRes.json()) as { data: unknown[]; data_as_of: string };
    assert.deepEqual(emptyBody.data, []);
    assert.equal(emptyBody.data_as_of, "2026-03-10");
  });

  it("GET /v1/exclusions?date= returns exclusion records and handles empty dates", async () => {
    const res = await handler.fetch(makeRequest("/v1/exclusions?date=2026-03-10"), env);
    assert.equal(res.status, 200);
    const body = (await res.json()) as {
      data: Array<{ reason: string; ticker: string }>;
      count: number;
      data_as_of: string;
    };
    assert.equal(body.count, 1);
    assert.equal(body.data[0]?.reason, "10b5-1");
    assert.equal(body.data[0]?.ticker, "DLTA");
    assert.equal(body.data_as_of, "2026-03-10");

    const emptyRes = await handler.fetch(makeRequest("/v1/exclusions?date=2026-01-01"), env);
    assert.equal(emptyRes.status, 200);
    const emptyBody = (await emptyRes.json()) as { data: unknown[]; data_as_of: string };
    assert.deepEqual(emptyBody.data, []);
    assert.equal(emptyBody.data_as_of, "2026-03-10");
  });

  it("POST /near/webhook verifies HMAC-SHA256 signature and returns ticker & market audit reports", async () => {
    const getRes = await handler.fetch(
      makeNearWebhookRequest("", { method: "GET", signature: null }),
      env,
    );
    assert.equal(getRes.status, 405);
    assert.equal(getRes.headers.get("Allow"), "POST");

    const unconfiguredRes = await handler.fetch(
      makeNearWebhookRequest(JSON.stringify({ ticker: "ACME" })),
      { DB: createMockD1(), NEAR_WEBHOOK_SECRET: "" },
    );
    assert.equal(unconfiguredRes.status, 500);

    const missingSigRes = await handler.fetch(
      makeNearWebhookRequest(JSON.stringify({ ticker: "ACME" }), { signature: null }),
      env,
    );
    assert.equal(missingSigRes.status, 401);

    const badSigRes = await handler.fetch(
      makeNearWebhookRequest(JSON.stringify({ ticker: "ACME" }), { signature: "deadbeef" }),
      env,
    );
    assert.equal(badSigRes.status, 401);

    const tickerPayload = JSON.stringify({ task_id: "near-task-1", ticker: "DLTA", days: 30 });
    const tickerRes = await handler.fetch(
      makeNearWebhookRequest(tickerPayload, {
        signature: `sha256=${signNearBody(TEST_NEAR_SECRET, tickerPayload)}`,
        headerName: "X-Hub-Signature-256",
      }),
      env,
    );
    assert.equal(tickerRes.status, 200);
    const tickerBody = (await tickerRes.json()) as {
      status: string;
      task_id: string;
      ticker: string;
      verified_buys: unknown[];
      exclusions: Array<{ reason: string }>;
      report_markdown: string;
      disclaimer: string;
    };
    assert.equal(tickerBody.status, "ok");
    assert.equal(tickerBody.task_id, "near-task-1");
    assert.equal(tickerBody.ticker, "DLTA");
    assert.equal(tickerBody.verified_buys.length, 0);
    assert.equal(tickerBody.exclusions.length, 1);
    assert.equal(tickerBody.exclusions[0]?.reason, "10b5-1");
    assert.ok(tickerBody.report_markdown.includes("SEC Form 4 Footnote Audit Report"));
    assert.ok(tickerBody.report_markdown.includes("10b5-1"));
    assert.equal(tickerBody.disclaimer, DISCLAIMER);

    const marketPayload = JSON.stringify({ task_id: "near-task-2" });
    const marketRes = await handler.fetch(makeNearWebhookRequest(marketPayload), env);
    assert.equal(marketRes.status, 200);
    const marketBody = (await marketRes.json()) as {
      verified_buys: Array<{ ticker: string }>;
      exclusions: Array<{ ticker: string }>;
      report_markdown: string;
    };
    assert.equal(marketBody.verified_buys.length, 2);
    assert.equal(marketBody.exclusions.length, 1);
    assert.ok(marketBody.report_markdown.includes("ACME"));
  });

  it("validates invalid query parameters and unknown routes", async () => {
    const badDate = await handler.fetch(makeRequest("/v1/verified-buys?date=2026-02-30"), env);
    assert.equal(badDate.status, 400);
    const badDateBody = (await badDate.json()) as { disclaimer: string };
    assert.equal(badDateBody.disclaimer, DISCLAIMER);

    const badMin = await handler.fetch(makeRequest("/v1/verified-buys?min_amount=-5"), env);
    assert.equal(badMin.status, 400);

    const badLimit = await handler.fetch(makeRequest("/v1/verified-buys?limit=999"), env);
    assert.equal(badLimit.status, 400);

    const badDays = await handler.fetch(makeRequest("/v1/verified-buys/ACME?days=0"), env);
    assert.equal(badDays.status, 400);

    const badTicker = await handler.fetch(makeRequest("/v1/verified-buys/BAD$TICKER"), env);
    assert.equal(badTicker.status, 400);

    const notFound = await handler.fetch(makeRequest("/v1/unknown-route"), env);
    assert.equal(notFound.status, 404);
  });

  it("returns 5xx on D1 errors without leaking internals", async () => {
    const dbFailureRes = await handler.fetch(makeRequest("/v1/verified-buys"), {
      DB: createMockD1({ failWithUnsuccessfulResult: true }),
      RAPIDAPI_PROXY_SECRET: TEST_SECRET,
    });
    assert.equal(dbFailureRes.status, 503);

    const thrownRes = await handler.fetch(makeRequest("/v1/exclusions"), {
      DB: createMockD1({ throwOnQuery: true }),
      RAPIDAPI_PROXY_SECRET: TEST_SECRET,
    });
    assert.equal(thrownRes.status, 500);
    const bodyText = await thrownRes.text();
    assert.equal(bodyText.includes("Simulated D1 connection failure"), false);
    assert.equal(JSON.parse(bodyText).disclaimer, DISCLAIMER);
  });
});
