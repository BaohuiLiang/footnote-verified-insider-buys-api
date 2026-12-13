---
name: sec-form4-footnote-auditor
description: Audit US SEC Form 4 insider purchases by parsing XML footnotes to filter out 10b5-1 plans, DRIPs, tax withholdings, RSU settlements, and IPO directed shares before scoring conviction.
---

# SEC Form 4 Footnote Auditor

Use this skill when a user asks to verify whether a US public company's SEC Form 4 insider buy is a genuine discretionary open-market purchase or an excluded non-discretionary transaction (such as a Rule 10b5-1 plan, tax withholding, RSU/option settlement, DRIP, or directed share allocation).

## Scope & Compliance
- **Data verification only, not investment advice.** Never recommend buying, selling, or holding any security.
- Cite the exact SEC EDGAR `source_url` and `accession_number` for every verified buy or exclusion returned.
- Always surface `data_as_of` and reconciliation counts so the user knows the exact filing coverage window.

## API Configuration
Set the base URL and bearer token in your agent runtime environment:
- `FOOTNOTE_API_BASE_URL`: `https://footnote-verified-insider-buys-api.baohui-liang-dunelm.workers.dev`
- `AGENT_MARKET_TOKEN`: Bearer token provided for authenticated agent requests.

Include the header on every `GET` request:
```http
Authorization: Bearer ${AGENT_MARKET_TOKEN}
```

## Endpoints

### 1. Check Service Health & Latest Reconciliation
`GET /health`

Returns `data_as_of`, `filings_scanned`, and `reconciliation` (`verified_count`, `excluded_filings_count`, `non_candidate_count`, `skipped_count`).

### 2. List Footnote-Verified Open-Market Buys
`GET /v1/verified-buys?date=YYYY-MM-DD&min_amount=1000000&limit=50`
- `date` (optional): Defaults to `data_as_of`.
- `min_amount` (optional): Minimum USD transaction value (default `1000000`).
- `limit` (optional): `1..200` (default `50`).

### 3. Audit a Specific Ticker Over a Rolling Window
`GET /v1/verified-buys/{ticker}?days=90&limit=100`
- `ticker`: 1–12 character US equity ticker (e.g., `SKYD`, `ACME`).
- `days` (optional): Lookback window `1..365` (default `90`).
- `limit` (optional): `1..200` (default `100`).

### 4. Inspect Footnote Exclusions (False-Positive Trap Audit)
`GET /v1/exclusions?date=YYYY-MM-DD&limit=100`
- `date` (optional): Defaults to `data_as_of`.
- `limit` (optional): `1..500` (default `100`).

Returns filings that carried transaction code `P` or met initial size thresholds but were excluded due to footnote indicators (`10b5-1`, `tax_withholding`, `rsu_vesting`, `drip`, `directed_share_ipo_allocation`, etc.) along with `reason_detail` and `source_url`.

## Audit Workflow
1. Call `GET /health` first if you need to confirm the latest `data_as_of` date.
2. For a single-company audit, call `GET /v1/verified-buys/{ticker}?days=90` and `GET /v1/exclusions` (for the relevant filing date) to check both verified buys and excluded filings.
3. For a daily market scan, call `GET /v1/verified-buys` and `GET /v1/exclusions`.
4. Present results in a concise table containing:
   - `ticker`, `filing_date`, `insider_name`, `insider_title`, `amount_usd`, `score` (0–100)
   - For exclusions: `reason`, `reason_detail`
   - Verbatim `source_url` to SEC EDGAR
   - Trailing line: `Data verification only, not investment advice.`
