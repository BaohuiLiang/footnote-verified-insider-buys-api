import type {
  D1Database,
  Env,
  ExclusionDTO,
  ExclusionRow,
  VerifiedBuyDTO,
  VerifiedBuyRow,
  WorkerHandler,
} from "./types.ts";

export const SERVICE_NAME = "footnote-verified-insider-buys-api";
export const DISCLAIMER = "Data verification only, not investment advice.";

const DEFAULT_MIN_AMOUNT = 1_000_000;
const DEFAULT_VERIFIED_LIMIT = 50;
const MAX_VERIFIED_LIMIT = 200;
const DEFAULT_TICKER_LIMIT = 100;
const MAX_TICKER_LIMIT = 200;
const DEFAULT_EXCLUSIONS_LIMIT = 100;
const MAX_EXCLUSIONS_LIMIT = 500;
const DEFAULT_TICKER_DAYS = 90;
const MAX_TICKER_DAYS = 365;
const NEAR_REPORT_LIMIT = 15;

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const TICKER_RE = /^[A-Z0-9.-]{1,12}$/;
const STRICT_INT_RE = /^\d+$/;

const BASE_HEADERS: Record<string, string> = {
  "Content-Type": "application/json; charset=utf-8",
  "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff",
};

interface ScanRunSummary {
  filings_scanned: number;
  verified_count: number;
  excluded_filings_count: number;
  non_candidate_count: number;
  skipped_count: number;
}

interface NearWebhookPayload {
  task_id?: unknown;
  ticker?: unknown;
  date?: unknown;
  days?: unknown;
  min_amount?: unknown;
  limit?: unknown;
  input?: {
    ticker?: unknown;
    date?: unknown;
    days?: unknown;
    min_amount?: unknown;
    limit?: unknown;
  };
}

function jsonResponse(
  body: Record<string, unknown>,
  status = 200,
  extraHeaders?: Record<string, string>,
): Response {
  const payload = "disclaimer" in body ? body : { ...body, disclaimer: DISCLAIMER };
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      ...BASE_HEADERS,
      ...(extraHeaders ?? {}),
    },
  });
}

function timingSafeEqual(a: string, b: string): boolean {
  const encoder = new TextEncoder();
  const aBytes = encoder.encode(a);
  const bBytes = encoder.encode(b);
  const maxLen = Math.max(aBytes.length, bBytes.length);
  let diff = aBytes.length ^ bBytes.length;
  for (let i = 0; i < maxLen; i += 1) {
    const aByte = i < aBytes.length ? (aBytes[i] ?? 0) : 0;
    const bByte = i < bBytes.length ? (bBytes[i] ?? 0) : 0;
    diff |= aByte ^ bByte;
  }
  return diff === 0;
}

function extractBearerToken(headerValue: string | null): string | null {
  if (!headerValue) {
    return null;
  }
  const match = /^Bearer\s+(.+)$/i.exec(headerValue.trim());
  if (!match || !match[1]) {
    return null;
  }
  return match[1].trim();
}

async function computeHmacSha256Hex(secret: string, body: string): Promise<string> {
  const encoder = new TextEncoder();
  const key = await globalThis.crypto.subtle.importKey(
    "raw",
    encoder.encode(secret),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  const sigBuffer = await globalThis.crypto.subtle.sign("HMAC", key, encoder.encode(body));
  const bytes = new Uint8Array(sigBuffer);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function normalizeSignatureHeader(rawHeader: string | null): string | null {
  if (!rawHeader) {
    return null;
  }
  const trimmed = rawHeader.trim().toLowerCase();
  if (!trimmed) {
    return null;
  }
  return trimmed.startsWith("sha256=") ? trimmed.slice("sha256=".length) : trimmed;
}

function parseIsoDate(raw: string | null): { value: string | null; error?: string } {
  if (raw === null || raw.trim() === "") {
    return { value: null };
  }
  const trimmed = raw.trim();
  if (!ISO_DATE_RE.test(trimmed)) {
    return { value: null, error: "Invalid 'date' parameter. Expected YYYY-MM-DD." };
  }
  const [yearStr, monthStr, dayStr] = trimmed.split("-");
  const year = Number(yearStr);
  const month = Number(monthStr);
  const day = Number(dayStr);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  if (
    Number.isNaN(parsed.getTime()) ||
    parsed.getUTCFullYear() !== year ||
    parsed.getUTCMonth() !== month - 1 ||
    parsed.getUTCDate() !== day
  ) {
    return { value: null, error: "Invalid calendar date for 'date' parameter." };
  }
  return { value: trimmed };
}

function parseMinAmount(raw: string | null): { value: number; error?: string } {
  if (raw === null || raw.trim() === "") {
    return { value: DEFAULT_MIN_AMOUNT };
  }
  const trimmed = raw.trim();
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num < 0) {
    return {
      value: DEFAULT_MIN_AMOUNT,
      error: "Invalid 'min_amount' parameter. Expected a non-negative number.",
    };
  }
  return { value: num };
}

function parseBoundedInt(
  raw: string | null,
  name: string,
  defaultValue: number,
  minValue: number,
  maxValue: number,
): { value: number; error?: string } {
  if (raw === null || raw.trim() === "") {
    return { value: defaultValue };
  }
  const trimmed = raw.trim();
  if (!STRICT_INT_RE.test(trimmed)) {
    return {
      value: defaultValue,
      error: `Invalid '${name}' parameter. Expected an integer between ${minValue} and ${maxValue}.`,
    };
  }
  const num = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(num) || num < minValue || num > maxValue) {
    return {
      value: defaultValue,
      error: `Invalid '${name}' parameter. Expected an integer between ${minValue} and ${maxValue}.`,
    };
  }
  return { value: num };
}

function subtractDaysUtc(referenceDate: Date, days: number): string {
  const utcMidnight = Date.UTC(
    referenceDate.getUTCFullYear(),
    referenceDate.getUTCMonth(),
    referenceDate.getUTCDate(),
  );
  const cutoff = new Date(utcMidnight - days * 86_400_000);
  return cutoff.toISOString().slice(0, 10);
}

function toVerifiedBuyDTO(row: VerifiedBuyRow): VerifiedBuyDTO {
  return {
    accession_number: row.accession_number,
    filing_date: row.filing_date,
    transaction_date: row.transaction_date,
    ticker: row.ticker,
    issuer_cik: row.issuer_cik,
    issuer_name: row.issuer_name,
    insider_cik: row.insider_cik,
    insider_name: row.insider_name,
    insider_title: row.insider_title,
    relationship: {
      is_director: row.is_director === 1,
      is_officer: row.is_officer === 1,
      is_ten_percent_owner: row.is_ten_percent_owner === 1,
    },
    security_title: row.security_title,
    transaction_code: row.transaction_code,
    shares: row.shares,
    price_per_share: row.price_per_share,
    amount_usd: row.amount_usd,
    ownership_nature: row.ownership_nature,
    transaction_count: row.transaction_count,
    cluster_insider_count: row.cluster_insider_count,
    footnote_count: row.footnote_count,
    score: row.score,
    score_breakdown: {
      purchase_size: row.score_purchase_size,
      insider_seniority: row.score_insider_seniority,
      cluster_buying: row.score_cluster_buying,
      purchase_pattern: row.score_purchase_pattern,
      voluntariness: row.score_voluntariness,
    },
    source_url: row.source_url,
    verified_at: row.verified_at,
  };
}

function toExclusionDTO(row: ExclusionRow): ExclusionDTO {
  return {
    accession_number: row.accession_number,
    filing_date: row.filing_date,
    ticker: row.ticker,
    issuer_cik: row.issuer_cik,
    issuer_name: row.issuer_name,
    insider_cik: row.insider_cik,
    insider_name: row.insider_name,
    security_title: row.security_title,
    transaction_code: row.transaction_code,
    amount_usd: row.amount_usd,
    reason: row.reason,
    reason_detail: row.reason_detail,
    source_url: row.source_url,
    excluded_at: row.excluded_at,
  };
}

function formatUsd(amount: number | null): string {
  if (amount === null || !Number.isFinite(amount)) {
    return "N/A";
  }
  return `$${Math.round(amount).toLocaleString("en-US")}`;
}

function buildNearAuditMarkdown(params: {
  ticker: string | null;
  dataAsOf: string | null;
  effectiveDate: string | null;
  days: number;
  summary: ScanRunSummary;
  verifiedBuys: VerifiedBuyDTO[];
  exclusions: ExclusionDTO[];
}): string {
  const scope = params.ticker
    ? `Ticker \`${params.ticker}\` (last ${params.days} days)`
    : `Market-wide scan (${params.effectiveDate ?? "no data"})`;

  const lines: string[] = [
    `# SEC Form 4 Footnote Audit Report`,
    `- **Scope:** ${scope}`,
    `- **Data As Of:** ${params.dataAsOf ?? "N/A"}`,
    `- **Latest Scan Reconciliation:** ${params.summary.filings_scanned} filings scanned (${params.summary.verified_count} verified, ${params.summary.excluded_filings_count} excluded, ${params.summary.non_candidate_count} non-candidate, ${params.summary.skipped_count} skipped)`,
    "",
    `## Verified Open-Market Buys (${params.verifiedBuys.length})`,
  ];

  if (params.verifiedBuys.length === 0) {
    lines.push("No footnote-verified open-market buys matched the requested scope.");
  } else {
    for (const item of params.verifiedBuys) {
      const title = item.insider_title ? ` (${item.insider_title})` : "";
      lines.push(
        `- **${item.ticker}** | ${item.filing_date} | ${item.insider_name}${title} | ${formatUsd(item.amount_usd)} (${item.shares.toLocaleString("en-US")} sh @ $${item.price_per_share}) | Score: ${item.score}/100 | [SEC Filing](${item.source_url})`,
      );
    }
  }

  lines.push("", `## Footnote Exclusions (${params.exclusions.length})`);
  if (params.exclusions.length === 0) {
    lines.push("No footnote exclusions matched the requested scope.");
  } else {
    for (const ex of params.exclusions) {
      lines.push(
        `- **${ex.ticker ?? "N/A"}** | ${ex.filing_date} | \`${ex.reason}\` | ${ex.reason_detail} | [SEC Filing](${ex.source_url})`,
      );
    }
  }

  lines.push("", `> ${DISCLAIMER}`);
  return lines.join("\n");
}

async function fetchDataAsOf(db: D1Database): Promise<string | null> {
  const row = await db
    .prepare(
      `SELECT MAX(latest_date) AS data_as_of FROM (
        SELECT MAX(filing_date) AS latest_date FROM scan_runs
        UNION ALL
        SELECT MAX(filing_date) AS latest_date FROM verified_buys
        UNION ALL
        SELECT MAX(filing_date) AS latest_date FROM exclusions
      )`,
    )
    .first<{ data_as_of: string | null }>();
  return row?.data_as_of ?? null;
}

async function fetchRunSummary(db: D1Database, dataAsOf: string | null): Promise<ScanRunSummary> {
  if (!dataAsOf) {
    return {
      filings_scanned: 0,
      verified_count: 0,
      excluded_filings_count: 0,
      non_candidate_count: 0,
      skipped_count: 0,
    };
  }
  const row = await db
    .prepare(
      `SELECT filings_scanned, verified_count, excluded_filings_count, non_candidate_count, skipped_count
       FROM scan_runs
       WHERE filing_date = ?`,
    )
    .bind(dataAsOf)
    .first<Partial<ScanRunSummary>>();
  return {
    filings_scanned: row?.filings_scanned ?? 0,
    verified_count: row?.verified_count ?? 0,
    excluded_filings_count: row?.excluded_filings_count ?? 0,
    non_candidate_count: row?.non_candidate_count ?? 0,
    skipped_count: row?.skipped_count ?? 0,
  };
}

export interface WorkerOptions {
  now?: () => Date;
}

export function createWorkerHandler(options: WorkerOptions = {}): WorkerHandler {
  const getNow = options.now ?? (() => new Date());

  return {
    async fetch(request: Request, env: Env): Promise<Response> {
      try {
        const url = new URL(request.url);
        const pathname = url.pathname.replace(/\/+$/, "") || "/";

        if (pathname === "/near/webhook") {
          if (request.method !== "POST") {
            return jsonResponse(
              {
                error: "method_not_allowed",
                message: "NEAR webhook requires POST requests.",
              },
              405,
              { Allow: "POST" },
            );
          }

          const webhookSecret = env.NEAR_WEBHOOK_SECRET?.trim() ?? "";
          if (!webhookSecret) {
            return jsonResponse(
              {
                error: "service_misconfigured",
                message: "NEAR webhook authentication is not configured.",
              },
              500,
            );
          }

          const providedSig = normalizeSignatureHeader(
            request.headers.get("X-NEAR-Signature") ??
              request.headers.get("X-Signature") ??
              request.headers.get("X-Hub-Signature-256"),
          );
          if (!providedSig) {
            return jsonResponse(
              {
                error: "unauthorized",
                message: "Missing or invalid webhook HMAC-SHA256 signature.",
              },
              401,
            );
          }

          const rawBody = await request.text();
          const expectedSig = await computeHmacSha256Hex(webhookSecret, rawBody);
          if (!timingSafeEqual(providedSig, expectedSig)) {
            return jsonResponse(
              {
                error: "unauthorized",
                message: "Missing or invalid webhook HMAC-SHA256 signature.",
              },
              401,
            );
          }

          if (!env.DB) {
            return jsonResponse(
              {
                error: "service_unavailable",
                message: "Database binding is unavailable.",
              },
              503,
            );
          }

          let payload: NearWebhookPayload = {};
          if (rawBody.trim() !== "") {
            try {
              const parsed = JSON.parse(rawBody) as unknown;
              if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
                return jsonResponse(
                  { error: "bad_request", message: "Webhook payload must be a JSON object." },
                  400,
                );
              }
              payload = parsed as NearWebhookPayload;
            } catch {
              return jsonResponse(
                { error: "bad_request", message: "Malformed JSON webhook body." },
                400,
              );
            }
          }

          const rawTicker = payload.ticker ?? payload.input?.ticker;
          const rawDate = payload.date ?? payload.input?.date;
          const rawDays = payload.days ?? payload.input?.days;
          const rawMinAmount = payload.min_amount ?? payload.input?.min_amount;
          const rawLimit = payload.limit ?? payload.input?.limit;
          const taskId = typeof payload.task_id === "string" ? payload.task_id : null;

          let normalizedTicker: string | null = null;
          if (rawTicker !== undefined && rawTicker !== null && String(rawTicker).trim() !== "") {
            normalizedTicker = String(rawTicker).trim().toUpperCase();
            if (!TICKER_RE.test(normalizedTicker)) {
              return jsonResponse(
                {
                  error: "bad_request",
                  message: "Invalid ticker symbol. Expected 1-12 alphanumeric, dot, or hyphen characters.",
                },
                400,
              );
            }
          }

          const parsedDate = parseIsoDate(
            rawDate === undefined || rawDate === null ? null : String(rawDate),
          );
          if (parsedDate.error) {
            return jsonResponse({ error: "bad_request", message: parsedDate.error }, 400);
          }

          const parsedDays = parseBoundedInt(
            rawDays === undefined || rawDays === null ? null : String(rawDays),
            "days",
            DEFAULT_TICKER_DAYS,
            1,
            MAX_TICKER_DAYS,
          );
          if (parsedDays.error) {
            return jsonResponse({ error: "bad_request", message: parsedDays.error }, 400);
          }

          const parsedMinAmount = parseMinAmount(
            rawMinAmount === undefined || rawMinAmount === null ? null : String(rawMinAmount),
          );
          if (parsedMinAmount.error) {
            return jsonResponse({ error: "bad_request", message: parsedMinAmount.error }, 400);
          }

          const parsedLimit = parseBoundedInt(
            rawLimit === undefined || rawLimit === null ? null : String(rawLimit),
            "limit",
            NEAR_REPORT_LIMIT,
            1,
            MAX_VERIFIED_LIMIT,
          );
          if (parsedLimit.error) {
            return jsonResponse({ error: "bad_request", message: parsedLimit.error }, 400);
          }

          const dataAsOf = await fetchDataAsOf(env.DB);
          const summary = await fetchRunSummary(env.DB, dataAsOf);
          const effectiveDate = parsedDate.value ?? dataAsOf;

          let verifiedRows: VerifiedBuyRow[] = [];
          let exclusionRows: ExclusionRow[] = [];

          if (normalizedTicker) {
            const cutoffDate = subtractDaysUtc(getNow(), parsedDays.value);
            const [buysRes, exclRes] = await Promise.all([
              env.DB.prepare(
                `SELECT * FROM verified_buys
                 WHERE UPPER(ticker) = ? AND filing_date >= ?
                 ORDER BY filing_date DESC, score DESC, amount_usd DESC, id DESC
                 LIMIT ?`,
              )
                .bind(normalizedTicker, cutoffDate, parsedLimit.value)
                .all<VerifiedBuyRow>(),
              env.DB.prepare(
                `SELECT * FROM exclusions
                 WHERE UPPER(ticker) = ? AND filing_date >= ?
                 ORDER BY filing_date DESC, id DESC
                 LIMIT ?`,
              )
                .bind(normalizedTicker, cutoffDate, parsedLimit.value)
                .all<ExclusionRow>(),
            ]);
            if (!buysRes.success || !exclRes.success) {
              return jsonResponse(
                { error: "database_error", message: "Unable to query audit data." },
                503,
              );
            }
            verifiedRows = buysRes.results ?? [];
            exclusionRows = exclRes.results ?? [];
          } else if (effectiveDate) {
            const [buysRes, exclRes] = await Promise.all([
              env.DB.prepare(
                `SELECT * FROM verified_buys
                 WHERE filing_date = ? AND amount_usd >= ?
                 ORDER BY score DESC, amount_usd DESC, id DESC
                 LIMIT ?`,
              )
                .bind(effectiveDate, parsedMinAmount.value, parsedLimit.value)
                .all<VerifiedBuyRow>(),
              env.DB.prepare(
                `SELECT * FROM exclusions
                 WHERE filing_date = ?
                 ORDER BY id DESC
                 LIMIT ?`,
              )
                .bind(effectiveDate, parsedLimit.value)
                .all<ExclusionRow>(),
            ]);
            if (!buysRes.success || !exclRes.success) {
              return jsonResponse(
                { error: "database_error", message: "Unable to query audit data." },
                503,
              );
            }
            verifiedRows = buysRes.results ?? [];
            exclusionRows = exclRes.results ?? [];
          }

          const verifiedBuys = verifiedRows.map(toVerifiedBuyDTO);
          const exclusions = exclusionRows.map(toExclusionDTO);
          const reportMarkdown = buildNearAuditMarkdown({
            ticker: normalizedTicker,
            dataAsOf,
            effectiveDate,
            days: parsedDays.value,
            summary,
            verifiedBuys,
            exclusions,
          });

          return jsonResponse({
            status: "ok",
            task_id: taskId,
            ticker: normalizedTicker,
            data_as_of: dataAsOf,
            summary,
            verified_buys: verifiedBuys,
            exclusions,
            report_markdown: reportMarkdown,
            disclaimer: DISCLAIMER,
          });
        }

        if (request.method !== "GET") {
          return jsonResponse(
            {
              error: "method_not_allowed",
              message: "This API is read-only. Only GET requests are supported.",
            },
            405,
            { Allow: "GET" },
          );
        }

        const expectedRapidApiSecret = env.RAPIDAPI_PROXY_SECRET?.trim() ?? "";
        const expectedAgentToken = env.AGENT_MARKET_TOKEN?.trim() ?? "";
        if (!expectedRapidApiSecret && !expectedAgentToken) {
          return jsonResponse(
            {
              error: "service_misconfigured",
              message: "API authentication is not configured.",
            },
            500,
          );
        }

        const providedRapidApiSecret = request.headers.get("X-RapidAPI-Proxy-Secret");
        const providedBearerToken = extractBearerToken(request.headers.get("Authorization"));

        const validRapidApi =
          expectedRapidApiSecret !== "" &&
          providedRapidApiSecret !== null &&
          timingSafeEqual(providedRapidApiSecret, expectedRapidApiSecret);
        const validAgentToken =
          expectedAgentToken !== "" &&
          providedBearerToken !== null &&
          timingSafeEqual(providedBearerToken, expectedAgentToken);

        if (!validRapidApi && !validAgentToken) {
          return jsonResponse(
            {
              error: "unauthorized",
              message:
                "Missing or invalid X-RapidAPI-Proxy-Secret or Authorization Bearer token.",
            },
            401,
          );
        }

        if (!env.DB) {
          return jsonResponse(
            {
              error: "service_unavailable",
              message: "Database binding is unavailable.",
            },
            503,
          );
        }

        if (pathname === "/health") {
          const dataAsOf = await fetchDataAsOf(env.DB);
          const summary = await fetchRunSummary(env.DB, dataAsOf);
          return jsonResponse({
            status: "ok",
            service: SERVICE_NAME,
            data_as_of: dataAsOf,
            filings_scanned: summary.filings_scanned,
            reconciliation: {
              verified_count: summary.verified_count,
              excluded_filings_count: summary.excluded_filings_count,
              non_candidate_count: summary.non_candidate_count,
              skipped_count: summary.skipped_count,
            },
            disclaimer: DISCLAIMER,
          });
        }

        if (pathname === "/v1/verified-buys") {
          const parsedDate = parseIsoDate(url.searchParams.get("date"));
          if (parsedDate.error) {
            return jsonResponse({ error: "bad_request", message: parsedDate.error }, 400);
          }

          const parsedMinAmount = parseMinAmount(url.searchParams.get("min_amount"));
          if (parsedMinAmount.error) {
            return jsonResponse({ error: "bad_request", message: parsedMinAmount.error }, 400);
          }

          const parsedLimit = parseBoundedInt(
            url.searchParams.get("limit"),
            "limit",
            DEFAULT_VERIFIED_LIMIT,
            1,
            MAX_VERIFIED_LIMIT,
          );
          if (parsedLimit.error) {
            return jsonResponse({ error: "bad_request", message: parsedLimit.error }, 400);
          }

          const dataAsOf = await fetchDataAsOf(env.DB);
          const effectiveDate = parsedDate.value ?? dataAsOf;

          if (!effectiveDate) {
            return jsonResponse({
              data: [],
              count: 0,
              filters: {
                date: null,
                min_amount: parsedMinAmount.value,
                limit: parsedLimit.value,
              },
              data_as_of: null,
              disclaimer: DISCLAIMER,
            });
          }

          const queryResult = await env.DB.prepare(
            `SELECT * FROM verified_buys
             WHERE filing_date = ? AND amount_usd >= ?
             ORDER BY score DESC, amount_usd DESC, id DESC
             LIMIT ?`,
          )
            .bind(effectiveDate, parsedMinAmount.value, parsedLimit.value)
            .all<VerifiedBuyRow>();

          if (!queryResult.success) {
            return jsonResponse(
              {
                error: "database_error",
                message: "Unable to query verified insider buys.",
              },
              503,
            );
          }

          const items = (queryResult.results ?? []).map(toVerifiedBuyDTO);
          return jsonResponse({
            data: items,
            count: items.length,
            filters: {
              date: effectiveDate,
              min_amount: parsedMinAmount.value,
              limit: parsedLimit.value,
            },
            data_as_of: dataAsOf,
            disclaimer: DISCLAIMER,
          });
        }

        if (pathname.startsWith("/v1/verified-buys/")) {
          const rawSegment = pathname.slice("/v1/verified-buys/".length);
          if (rawSegment.includes("/")) {
            return jsonResponse(
              { error: "not_found", message: "Endpoint not found." },
              404,
            );
          }

          let decodedTicker: string;
          try {
            decodedTicker = decodeURIComponent(rawSegment).trim().toUpperCase();
          } catch {
            return jsonResponse(
              { error: "bad_request", message: "Malformed ticker symbol." },
              400,
            );
          }

          if (!TICKER_RE.test(decodedTicker)) {
            return jsonResponse(
              {
                error: "bad_request",
                message: "Invalid ticker symbol. Expected 1-12 alphanumeric, dot, or hyphen characters.",
              },
              400,
            );
          }

          const parsedDays = parseBoundedInt(
            url.searchParams.get("days"),
            "days",
            DEFAULT_TICKER_DAYS,
            1,
            MAX_TICKER_DAYS,
          );
          if (parsedDays.error) {
            return jsonResponse({ error: "bad_request", message: parsedDays.error }, 400);
          }

          const parsedLimit = parseBoundedInt(
            url.searchParams.get("limit"),
            "limit",
            DEFAULT_TICKER_LIMIT,
            1,
            MAX_TICKER_LIMIT,
          );
          if (parsedLimit.error) {
            return jsonResponse({ error: "bad_request", message: parsedLimit.error }, 400);
          }

          const cutoffDate = subtractDaysUtc(getNow(), parsedDays.value);
          const [queryResult, dataAsOf] = await Promise.all([
            env.DB.prepare(
              `SELECT * FROM verified_buys
               WHERE UPPER(ticker) = ? AND filing_date >= ?
               ORDER BY filing_date DESC, score DESC, amount_usd DESC, id DESC
               LIMIT ?`,
            )
              .bind(decodedTicker, cutoffDate, parsedLimit.value)
              .all<VerifiedBuyRow>(),
            fetchDataAsOf(env.DB),
          ]);

          if (!queryResult.success) {
            return jsonResponse(
              {
                error: "database_error",
                message: "Unable to query verified insider buys for ticker.",
              },
              503,
            );
          }

          const items = (queryResult.results ?? []).map(toVerifiedBuyDTO);
          return jsonResponse({
            ticker: decodedTicker,
            days: parsedDays.value,
            limit: parsedLimit.value,
            cutoff_date: cutoffDate,
            data: items,
            count: items.length,
            data_as_of: dataAsOf,
            disclaimer: DISCLAIMER,
          });
        }

        if (pathname === "/v1/exclusions") {
          const parsedDate = parseIsoDate(url.searchParams.get("date"));
          if (parsedDate.error) {
            return jsonResponse({ error: "bad_request", message: parsedDate.error }, 400);
          }

          const parsedLimit = parseBoundedInt(
            url.searchParams.get("limit"),
            "limit",
            DEFAULT_EXCLUSIONS_LIMIT,
            1,
            MAX_EXCLUSIONS_LIMIT,
          );
          if (parsedLimit.error) {
            return jsonResponse({ error: "bad_request", message: parsedLimit.error }, 400);
          }

          const dataAsOf = await fetchDataAsOf(env.DB);
          const effectiveDate = parsedDate.value ?? dataAsOf;

          if (!effectiveDate) {
            return jsonResponse({
              data: [],
              count: 0,
              filters: {
                date: null,
                limit: parsedLimit.value,
              },
              data_as_of: null,
              disclaimer: DISCLAIMER,
            });
          }

          const queryResult = await env.DB.prepare(
            `SELECT * FROM exclusions
             WHERE filing_date = ?
             ORDER BY id DESC
             LIMIT ?`,
          )
            .bind(effectiveDate, parsedLimit.value)
            .all<ExclusionRow>();

          if (!queryResult.success) {
            return jsonResponse(
              {
                error: "database_error",
                message: "Unable to query exclusions.",
              },
              503,
            );
          }

          const items = (queryResult.results ?? []).map(toExclusionDTO);
          return jsonResponse({
            data: items,
            count: items.length,
            filters: {
              date: effectiveDate,
              limit: parsedLimit.value,
            },
            data_as_of: dataAsOf,
            disclaimer: DISCLAIMER,
          });
        }

        return jsonResponse(
          { error: "not_found", message: "Endpoint not found." },
          404,
        );
      } catch {
        return jsonResponse(
          {
            error: "internal_error",
            message: "An unexpected server error occurred.",
          },
          500,
        );
      }
    },
  };
}

const worker: WorkerHandler = createWorkerHandler();
export default worker;
