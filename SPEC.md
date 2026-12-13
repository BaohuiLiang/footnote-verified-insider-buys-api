SPEC — Footnote-Verified Insider Buys API (RapidAPI)
Status: FROZEN v1, 2026-12-12. Owner: Baohui Liang. Director/auditor: Muse.
Pipeline: Muse spec → AI Studio code (via Gemini on US VPS VNC) → GitHub →
tests pass → deploy Cloudflare → RapidAPI listing by Gemini (user authorized
deploy+listing 2026-12-13 CST) → Muse post-hoc audit of code, deployment and
listing; defects go back to Gemini as a fix list for redeploy/listing update.
Product
Not raw Form 4 rows. A daily, market-wide, footnote-verified list of genuine
open-market insider purchases (transaction code P, >= USD 1,000,000), each with
verification verdict, exclusion reasoning for rejected filings, and a 100-point
score. Every record links back to the source filing.
Disclaimer on every response: data verification only, not investment advice.
Deploy target (chosen before coding)
- API: Cloudflare Worker (TypeScript), read-only JSON.
- Data store: Cloudflare D1 (or KV) populated by a daily ingestion job.
- Ingestion: Python script (runs on schedule, e.g. GitHub Actions cron or
  Cloudflare Cron Trigger) scanning SEC EDGAR Form 4 filings.
- Repo: GitHub public repo footnote-verified-insider-buys-api (name TBC free).
Data source rules (hard)
- SEC EDGAR only. efts full-text search with empty q + forms=4 + filing-date
  filter (metadata basis); verify completeness via total relation=eq.
  NEVER q="beneficial ownership" (index lag, ~91% missed, verified 2026-10-07).
- Fetch each filing's embedded XML via {accession}.txt; respect SEC fair
  access: declared User-Agent, <=10 req/s, retry with backoff, resumable.
- No other data vendor. No scraping of non-SEC sites for core data.
Verification rules (the product; each filing checked)
1. Code P only; exclude option exercises, gifts, grants, private placements.
2. 10b5-1: check footnotes at filing level (blanket check) — a 10b5-1 footnote
   may not be linked to the transaction via footnoteId. Any 10b5-1 mention
   tied to the purchase => excluded, reason recorded.
3. Directed share / IPO allocation programs (footnote text) => excluded.
4. Non-open-market purchases (from issuer/another person, fixed price) =>
   excluded. Code P alone does not prove open market.
5. Price sanity: buy price >30% above that day's market high => flagged
   suspicious, excluded from verified list, reason recorded.
6. Dual security classes (common vs ADS): amounts/holdings never mixed;
   score on the conservative class.
7. Relationship flags accept both "1" and "true".
8. Behavior scoring (first/accelerated buying) only vs same-issuer history.
Scoring (100 points, frozen weights in code + README)
Purchase size, insider seniority, cluster buying, purchase pattern,
voluntariness. Score is a data summary, never a buy/sell recommendation.
API endpoints (v1)
- GET /health -> {status, data_as_of, filings_scanned}
- GET /v1/verified-buys?date=YYYY-MM-DD&min_amount=1000000&limit=50
  -> verified list for that filing date (default: latest available)
- GET /v1/verified-buys/{ticker}?days=90 -> verified buys for one issuer
- GET /v1/exclusions?date=YYYY-MM-DD -> rejected code-P filings with reasons
  (the audit trail competitors do not provide)
- Auth: RapidAPI proxy secret header check; direct calls without it -> 401.
- Hard cap behaviour documented; empty result returns 200 with empty list and
  data_as_of (never fabricate rows). Errors return 5xx so they are not billed.
Pricing (RapidAPI; prices approved 2026-12-13 CST, quotas pending user)
Basic $0 / 100 req/mo (yesterday summary), Pro $25, Ultra $75 (full history +
exclusion detail), Mega $150. Hard caps, no silent overage in listing copy.
Acceptance criteria
1. Ingestion reproduces a known day: filings scanned count matches EDGAR
   total for that date; known exclusion cases (10b5-1 blanket, directed
   share, price-deviation) are excluded with correct reasons in tests.
2. pytest/unit tests pass; Worker responds on all endpoints with fixture data.
3. README: what it verifies, what it excludes, scoring, disclaimer, pricing.
4. No secrets in repo; no fabricated performance/ratings/users.
5. Before listing: ingest at least the latest filing day of real EDGAR data;
   /health must show filings_scanned > 0 matching the EDGAR total for that
   date. Never list an empty or fixture-only API. Muse audits code,
   deployment and listing after the fact (user-authorized order, 2026-12-13);
   defects are fixed and redeployed before the listing is promoted.
Kill lines
- No raw-row price war ($1-3/1k). No investment advice language.
- Pricing approved by user 2026-12-13 CST ($0/$25/$75/$150); monthly request
  quotas per tier still to be set by user before listing — Gemini must not
  invent quotas. No PayPal/credential handling by Muse or Gemini; user
  binds payout personally.
- If free-tier conversion is zero after a fair window, stop and report.

