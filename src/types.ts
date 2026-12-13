export interface D1Meta {
  changed_db?: boolean;
  changes?: number;
  duration?: number;
  last_row_id?: number;
  rows_read?: number;
  rows_written?: number;
}

export interface D1Result<T = Record<string, unknown>> {
  results: T[];
  success: boolean;
  error?: string;
  meta?: D1Meta;
}

export interface D1PreparedStatement {
  bind(...values: unknown[]): D1PreparedStatement;
  first<T = Record<string, unknown>>(column?: string): Promise<T | null>;
  all<T = Record<string, unknown>>(): Promise<D1Result<T>>;
  run<T = Record<string, unknown>>(): Promise<D1Result<T>>;
}

export interface D1Database {
  prepare(query: string): D1PreparedStatement;
}

export interface Env {
  DB: D1Database;
  RAPIDAPI_PROXY_SECRET?: string;
  AGENT_MARKET_TOKEN?: string;
  NEAR_WEBHOOK_SECRET?: string;
}

export interface ExecutionContext {
  waitUntil(promise: Promise<unknown>): void;
  passThroughOnException(): void;
}

export interface WorkerHandler {
  fetch(request: Request, env: Env, ctx?: ExecutionContext): Promise<Response>;
}

export interface VerifiedBuyRow {
  id: number;
  accession_number: string;
  filing_date: string;
  transaction_date: string;
  ticker: string;
  issuer_cik: string;
  issuer_name: string;
  insider_cik: string;
  insider_name: string;
  insider_title: string | null;
  is_director: number;
  is_officer: number;
  is_ten_percent_owner: number;
  security_title: string;
  transaction_code: string;
  shares: number;
  price_per_share: number;
  amount_usd: number;
  ownership_nature: string;
  transaction_count: number;
  cluster_insider_count: number;
  footnote_count: number;
  score: number;
  score_purchase_size: number;
  score_insider_seniority: number;
  score_cluster_buying: number;
  score_purchase_pattern: number;
  score_voluntariness: number;
  source_url: string;
  verified_at: string;
}

export interface ExclusionRow {
  id: number;
  accession_number: string;
  filing_date: string;
  ticker: string | null;
  issuer_cik: string | null;
  issuer_name: string | null;
  insider_cik: string | null;
  insider_name: string | null;
  security_title: string | null;
  transaction_code: string | null;
  amount_usd: number | null;
  reason: string;
  reason_detail: string;
  source_url: string;
  excluded_at: string;
}

export interface ScoreBreakdown {
  purchase_size: number;
  insider_seniority: number;
  cluster_buying: number;
  purchase_pattern: number;
  voluntariness: number;
}

export interface VerifiedBuyDTO {
  accession_number: string;
  filing_date: string;
  transaction_date: string;
  ticker: string;
  issuer_cik: string;
  issuer_name: string;
  insider_cik: string;
  insider_name: string;
  insider_title: string | null;
  relationship: {
    is_director: boolean;
    is_officer: boolean;
    is_ten_percent_owner: boolean;
  };
  security_title: string;
  transaction_code: string;
  shares: number;
  price_per_share: number;
  amount_usd: number;
  ownership_nature: string;
  transaction_count: number;
  cluster_insider_count: number;
  footnote_count: number;
  score: number;
  score_breakdown: ScoreBreakdown;
  source_url: string;
  verified_at: string;
}

export interface ExclusionDTO {
  accession_number: string;
  filing_date: string;
  ticker: string | null;
  issuer_cik: string | null;
  issuer_name: string | null;
  insider_cik: string | null;
  insider_name: string | null;
  security_title: string | null;
  transaction_code: string | null;
  amount_usd: number | null;
  reason: string;
  reason_detail: string;
  source_url: string;
  excluded_at: string;
}
