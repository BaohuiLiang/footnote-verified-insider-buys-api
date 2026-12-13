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

        const expectedSecret = env.RAPIDAPI_PROXY_SECRET?.trim() ?? "";
        if (!expectedSecret) {
          return jsonResponse(
            {
              error: "service_misconfigured",
              message: "API proxy authentication is not configured.",
            },
            500,
          );
        }

        const providedSecret = request.headers.get("X-RapidAPI-Proxy-Secret");
        if (!providedSecret || !timingSafeEqual(providedSecret, expectedSecret)) {
          return jsonResponse(
            {
              error: "unauthorized",
              message: "Missing or invalid X-RapidAPI-Proxy-Secret header.",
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

        const url = new URL(request.url);
        const pathname = url.pathname.replace(/\/+$/, "") || "/";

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
