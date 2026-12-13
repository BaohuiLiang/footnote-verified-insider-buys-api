-- Cloudflare D1 (SQLite) schema for footnote-verified-insider-buys-api
-- Data verification only, not investment advice.

CREATE TABLE IF NOT EXISTS scan_runs (
  filing_date TEXT PRIMARY KEY,
  filings_scanned INTEGER NOT NULL,
  verified_count INTEGER NOT NULL DEFAULT 0,
  excluded_count INTEGER NOT NULL DEFAULT 0,
  excluded_filings_count INTEGER NOT NULL DEFAULT 0,
  non_candidate_count INTEGER NOT NULL DEFAULT 0,
  skipped_count INTEGER NOT NULL DEFAULT 0,
  scanned_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verified_buys (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  accession_number TEXT NOT NULL,
  filing_date TEXT NOT NULL,
  transaction_date TEXT NOT NULL,
  ticker TEXT NOT NULL,
  issuer_cik TEXT NOT NULL,
  issuer_name TEXT NOT NULL,
  insider_cik TEXT NOT NULL,
  insider_name TEXT NOT NULL,
  insider_title TEXT,
  is_director INTEGER NOT NULL DEFAULT 0 CHECK (is_director IN (0, 1)),
  is_officer INTEGER NOT NULL DEFAULT 0 CHECK (is_officer IN (0, 1)),
  is_ten_percent_owner INTEGER NOT NULL DEFAULT 0 CHECK (is_ten_percent_owner IN (0, 1)),
  security_title TEXT NOT NULL,
  transaction_code TEXT NOT NULL DEFAULT 'P' CHECK (transaction_code = 'P'),
  shares REAL NOT NULL CHECK (shares > 0),
  price_per_share REAL NOT NULL CHECK (price_per_share > 0),
  amount_usd REAL NOT NULL CHECK (amount_usd >= 1000000),
  ownership_nature TEXT NOT NULL DEFAULT 'D',
  transaction_count INTEGER NOT NULL DEFAULT 1 CHECK (transaction_count >= 1),
  cluster_insider_count INTEGER NOT NULL DEFAULT 1 CHECK (cluster_insider_count >= 1),
  footnote_count INTEGER NOT NULL DEFAULT 0 CHECK (footnote_count >= 0),
  score INTEGER NOT NULL CHECK (score >= 0 AND score <= 100),
  score_purchase_size INTEGER NOT NULL CHECK (score_purchase_size >= 0 AND score_purchase_size <= 30),
  score_insider_seniority INTEGER NOT NULL CHECK (score_insider_seniority >= 0 AND score_insider_seniority <= 25),
  score_cluster_buying INTEGER NOT NULL CHECK (score_cluster_buying >= 0 AND score_cluster_buying <= 20),
  score_purchase_pattern INTEGER NOT NULL CHECK (score_purchase_pattern >= 0 AND score_purchase_pattern <= 15),
  score_voluntariness INTEGER NOT NULL CHECK (score_voluntariness >= 0 AND score_voluntariness <= 10),
  source_url TEXT NOT NULL,
  verified_at TEXT NOT NULL,
  UNIQUE(accession_number, insider_cik, security_title)
);

CREATE INDEX IF NOT EXISTS idx_verified_buys_filing_date
  ON verified_buys (filing_date DESC, score DESC, amount_usd DESC);

CREATE INDEX IF NOT EXISTS idx_verified_buys_ticker_date
  ON verified_buys (ticker, filing_date DESC);

CREATE INDEX IF NOT EXISTS idx_verified_buys_amount
  ON verified_buys (amount_usd DESC);

CREATE TABLE IF NOT EXISTS exclusions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  accession_number TEXT NOT NULL,
  filing_date TEXT NOT NULL,
  ticker TEXT,
  issuer_cik TEXT,
  issuer_name TEXT,
  insider_cik TEXT NOT NULL,
  insider_name TEXT,
  security_title TEXT NOT NULL,
  transaction_code TEXT NOT NULL DEFAULT 'P' CHECK (transaction_code = 'P'),
  amount_usd REAL NOT NULL CHECK (amount_usd >= 1000000),
  reason TEXT NOT NULL,
  reason_detail TEXT NOT NULL,
  source_url TEXT NOT NULL,
  excluded_at TEXT NOT NULL,
  UNIQUE(accession_number, insider_cik, security_title, reason)
);

CREATE INDEX IF NOT EXISTS idx_exclusions_filing_date
  ON exclusions (filing_date DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_exclusions_reason
  ON exclusions (reason, filing_date DESC);

CREATE INDEX IF NOT EXISTS idx_exclusions_ticker
  ON exclusions (ticker, filing_date DESC);
