# footnote-verified-insider-buys-api

Read-only JSON API and SEC EDGAR Form 4 verification pipeline that filters large insider stock purchases (`>= USD 1,000,000`) by inspecting filing-level footnotes, XML flags, security classes, and optional daily market ranges before scoring survivors.

> **Disclaimer:** Data verification only, not investment advice. This API does not produce buy/sell recommendations, investment ratings, or price predictions.

## Architecture

- **API Runtime (`src/worker.ts`, `src/types.ts`, `wrangler.toml`)**: Read-only Cloudflare Worker in TypeScript serving JSON from Cloudflare D1 with `X-RapidAPI-Proxy-Secret` header authentication.
- **Database Schema (`schema.sql`)**: Cloudflare D1 (SQLite) schema defining the `scan_runs`, `verified_buys`, and `exclusions` tables and query indexes.
- **Ingestion Pipeline (`ingest/scan_form4.py`)**: Python script (standard library + `requests` only) that queries SEC EDGAR Form 4 filings for a target filing date, applies all eight verification/exclusion rules, scores surviving purchases, and outputs JSON and D1-ready SQL files.
- **Tests (`tests/`)**: `pytest`-compatible Python ingestion tests with fixture Form 4 filings and Node test runner (`node:test`) tests for the Cloudflare Worker endpoints.

## Verification & Exclusion Rules

Every scanned Form 4 filing passes through the following deterministic rules:

1. **Transaction Code `P` & Minimum Amount**: Only non-derivative transactions with `transactionCode == "P"` and a per-security-class purchase total `>= USD 1,000,000` are eligible. Non-`P` filings are excluded (`non_p_transaction`), rows missing positive shares/price are excluded (`missing_price_or_shares`), and classes under `$1,000,000` are excluded (`below_min_amount`).
2. **Filing-Level Blanket `10b5-1` Footnote Check**: Every footnote and remark in the filing is inspected regardless of whether it is linked via `<footnoteId>` (along with `<aff10b5One>`). Any match excludes the filing with reason `"10b5-1"`.
3. **Directed Share / IPO Allocation Exclusion**: Footnotes or remarks referencing directed share programs, IPO allocations, reserved share programs, or friends-and-family offerings are excluded (`directed_share_ipo_allocation`).
4. **Non-Open-Market Purchase Exclusion**: Footnotes or remarks indicating private placements, privately negotiated trades, purchases directly from the issuer, subscription/stock/securities purchase agreements, underwritten/public/registered direct/follow-on/secondary/rights offerings, tender offers, DRIPs, ESPPs, off-market trades, or debt conversions are excluded (`non_open_market_purchase`).
5. **Suspicious Price Check (`> 30%` Above Day High)**: When daily market high/low ranges are provided for `(ticker, transaction_date)`, any `P` transaction executed strictly more than `30%` above the day high is excluded (`price_above_day_high_30pct`).
6. **Dual Security Class Isolation**: Different security classes (for example `Class A Common Stock` and `Class B Common Stock`) are never summed or mixed. Each class is verified and scored independently; if multiple classes survive within a single filing, only the conservative class (lowest score, breaking ties by lower `amount_usd`) is retained in `verified_buys`, while the other surviving class is recorded in `exclusions` (`dual_class_conservative_selection`).
7. **Boolean Relationship Flags**: SEC XML relationship flags (`isDirector`, `isOfficer`, `isTenPercentOwner`, `isOther`) and `aff10b5One` accept both `"1"` and `"true"` (case-insensitive).
8. **SEC EDGAR Fair-Access Compliance**:
   - Uses EFTS search (`https://efts.sec.gov/LATEST/search-index`) with empty `q=""`, `forms="4"`, and filing-date filter (`dateRange="custom"`, `startdt`, `enddt`).
   - Verifies result completeness via `hits.total.relation == "eq"` and retrieved hit count (raising `CompletenessError` if truncated).
   - Requires a declared SEC-compliant `User-Agent` header (`AppName/Version contact@domain.com`).
   - Enforces a rate limit `<= 10 req/s` (default `8.0 req/s`).
   - Supports atomic JSON checkpoints so interrupted daily scans resume without re-fetching processed accessions.
   - Fetches complete `{accession}.txt` submissions from `www.sec.gov/Archives/edgar/data/...` and parses the embedded `<ownershipDocument>` XML.

## Scoring Model (100 Points Total)

Surviving verified buys receive an objective structural score from `0` to `100` across five documented dimensions. The score measures filing structure and disclosure attributes only—never investment quality, expected return, or trade direction.

| Dimension | Max Points | Rubric |
| --- | ---: | --- |
| **Purchase Size** | 30 | `>= $25M`: 30; `>= $10M`: 26; `>= $5M`: 22; `>= $2M`: 16; `>= $1M`: 10 |
| **Insider Seniority** | 25 | CEO / President / Executive Chair: 25; CFO / COO: 22; Other Officer: 16; Director: 14; 10% Owner only: 10; Other: 5 |
| **Cluster Buying** | 20 | Distinct verified insiders buying the same issuer in the scan batch — `4+`: 20; `3`: 16; `2`: 12; `1`: 4 |
| **Purchase Pattern** | 15 | Base `10` for verified code `P` execution; `+3` for multi-tranche accumulation (`>= 2` tranches in class); `+2` for direct ownership (`D`); `-4` (floor `4`) if execution price exceeded market day high within the allowed `<= 30%` band |
| **Voluntariness** | 10 | Passed all voluntariness/footnote exclusions — `0` footnotes: 10; benign footnotes with direct ownership: 8; benign footnotes with indirect-only ownership (`I`): 6 |
| **Total** | **100** | Sum of the five component scores |

## API Endpoints

All endpoints are strictly read-only (`GET` only; other methods return `405`) and require the RapidAPI shared proxy secret header:

```http
X-RapidAPI-Proxy-Secret: <RAPIDAPI_PROXY_SECRET>
```

- Missing or invalid secret: `401 Unauthorized`
- Unconfigured server secret: `500 Internal Server Error`
- Invalid query parameters or ticker format: `400 Bad Request`
- Empty result sets: `200 OK` with `"data": []`, `"count": 0`, and `"data_as_of"`
- Database or unexpected server errors: `5xx` JSON error response (no internal details leaked)

### `GET /health`

Returns service health, the latest filing date present in D1 (`data_as_of`), and the total Form 4 filings scanned for that date (`filings_scanned`, returning `0` when the database is empty).

### `GET /v1/verified-buys?date=&min_amount=&limit=`

Returns verified open-market Form 4 purchases.

- `date` (optional): Filing date (`YYYY-MM-DD`). Blank or omitted returns latest records across dates.
- `min_amount` (optional): Minimum USD purchase amount (default `1000000`).
- `limit` (optional): Integer `1`–`200` (default `50`).

### `GET /v1/verified-buys/{ticker}?days=90`

Returns verified purchases for a single ticker symbol within a rolling UTC day window.

- `ticker` (path): 1–12 characters (`A-Z`, `0-9`, `.`, `-`), normalized to uppercase.
- `days` (optional): Integer `1`–`365` (default `90`).

### `GET /v1/exclusions?date=`

Returns excluded Form 4 filings with machine-readable `reason` (such as `"10b5-1"`, `"directed_share_ipo_allocation"`, `"non_open_market_purchase"`, `"price_above_day_high_30pct"`) and `reason_detail`.

- `date` (optional): Filing date (`YYYY-MM-DD`).
- `limit` (optional): Integer `1`–`500` (default `100`).

## Pricing Tiers

Configured RapidAPI plan structure with **hard monthly request caps and no silent overage billing** (data verification only, not investment advice; no SLA or return claims):

| Tier | Monthly Price (USD) | Hard Monthly Quota | Overage Policy | Included Endpoints |
| --- | ---: | ---: | --- | --- |
| **Basic** | $0 | 100 / month | Hard cap (no overage) | `/health`, `/v1/verified-buys` |
| **Pro** | $25 | 5,000 / month | Hard cap (no overage) | All `/v1/*` endpoints |
| **Ultra** | $75 | 25,000 / month | Hard cap (no overage) | All `/v1/*` endpoints |
| **Mega** | $150 | 100,000 / month | Hard cap (no overage) | All `/v1/*` endpoints |

## Local Usage

### 1. Run SEC Form 4 Ingestion

```bash
pip install -r requirements.txt
export SEC_USER_AGENT="YourAppName/1.0 your-contact@yourdomain.com"

python3 ingest/scan_form4.py \
  --date 2026-03-10 \
  --output-dir output
```

Optional market range file for Rule 5 (`--market-ranges ranges.json`):

```json
{
  "ACME:2026-03-09": { "high": 51.25, "low": 48.10 }
}
```

### 2. Initialize & Import into Cloudflare D1

```bash
wrangler d1 execute footnote-verified-insider-buys --file=schema.sql
wrangler d1 execute footnote-verified-insider-buys --file=output/form4_2026-03-10.sql
```

Configure the RapidAPI secret in Cloudflare Workers (never commit secrets):

```bash
wrangler secret put RAPIDAPI_PROXY_SECRET
```

### 3. Build, Lint & Run Tests

```bash
# TypeScript type-check & Worker bundle
npm run lint
npm run build

# Worker endpoint tests
npm test

# Python ingestion rule tests
pytest tests/test_scan_form4.py
# or without pytest installed:
python3 -m unittest discover -s tests -v
```

---

**Disclaimer:** Data verification only, not investment advice.
