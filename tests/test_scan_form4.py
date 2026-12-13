"""Pytest & unittest test suite for SEC EDGAR Form 4 ingestion and verification rules."""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from typing import Any, Dict, List, Mapping, Optional

from ingest.scan_form4 import (
    CompletenessError,
    EdgarClient,
    YahooChartClient,
    FilingSummary,
    REASON_10B5_1,
    REASON_BELOW_MIN_AMOUNT,
    REASON_DIRECTED_SHARE_IPO,
    REASON_DUAL_CLASS_NON_CONSERVATIVE,
    REASON_NON_OPEN_MARKET,
    REASON_NON_P_TRANSACTION,
    REASON_PRICE_SUSPICIOUS,
    RateLimiter,
    apply_cluster_scores,
    build_accession_txt_url,
    extract_form4_xml,
    parse_form4_xml,
    parse_sec_bool,
    render_d1_sql,
    scan_date,
    sql_literal,
    validate_user_agent,
    verify_form4_filing,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SCHEMA_SQL_PATH = REPO_ROOT / "schema.sql"


def load_fixture_parsed(filename: str, accession: str = "0000950170-26-001001", filing_date: str = "2026-03-10"):
    txt = (FIXTURES_DIR / filename).read_text(encoding="utf-8")
    xml_text = extract_form4_xml(txt)
    url = build_accession_txt_url("0001000001", accession)
    return parse_form4_xml(xml_text, accession_number=accession, filing_date=filing_date, source_url=url)


class MockHttpResponse:
    def __init__(self, status_code: int = 200, json_data: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.text = text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self) -> Any:
        return self._json_data


class MockEdgarSession:
    def __init__(self, responses: Mapping[str, Any]) -> None:
        self.responses = responses
        self.calls: List[Dict[str, Any]] = []

    def get(
        self,
        url: str,
        params: Optional[Mapping[str, Any]] = None,
        headers: Optional[Mapping[str, str]] = None,
        timeout: float = 30.0,
    ) -> MockHttpResponse:
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        if "search-index" in url:
            offset = int((params or {}).get("from", 0))
            pages = self.responses["efts_pages"]
            return MockHttpResponse(200, json_data=pages[offset])
        if url in self.responses.get("archives", {}):
            payload = self.responses["archives"][url]
            if isinstance(payload, Exception):
                raise payload
            return MockHttpResponse(200, text=payload)
        return MockHttpResponse(404, text="Not Found")


class TestVerificationRules(unittest.TestCase):
    def test_rule_1_valid_p_buy_at_or_above_1m_survives_and_scores(self) -> None:
        parsed = load_fixture_parsed("form4_valid_buy.txt", "0000950170-26-001001")
        buys, excls = verify_form4_filing(parsed, verified_at="2026-03-10T22:00:00Z")
        self.assertEqual(len(excls), 0)
        self.assertEqual(len(buys), 1)
        buy = buys[0]
        self.assertEqual(buy.ticker, "ACME")
        self.assertEqual(buy.transaction_code, "P")
        self.assertEqual(buy.shares, 50000.0)
        self.assertEqual(buy.price_per_share, 50.0)
        self.assertEqual(buy.amount_usd, 2_500_000.0)
        self.assertEqual(buy.transaction_count, 2)
        # Purchase size ($2.5M = 16) + CEO (25) + Cluster(1 = 4) + Pattern(10+3+2 = 15) + Voluntariness(0 fn = 10) = 70
        self.assertEqual(buy.score_purchase_size, 16)
        self.assertEqual(buy.score_insider_seniority, 25)
        self.assertEqual(buy.score_cluster_buying, 4)
        self.assertEqual(buy.score_purchase_pattern, 15)
        self.assertEqual(buy.score_voluntariness, 10)
        self.assertEqual(buy.score, 70)

    def test_rule_1_non_p_transaction_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_non_p_sale.txt", "0000950170-26-001002")
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 0)

    def test_rule_1_below_1m_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_below_1m.txt", "0000950170-26-001003")
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 0)

    def test_rule_2_unlinked_blanket_10b5_1_footnote_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_unlinked_10b5_1.txt", "0000950170-26-001004")
        # Confirm fixture transaction has NO footnoteId links at all
        self.assertEqual(parsed.transactions[0].footnote_ids, ())
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_10B5_1)
        self.assertIn("F9", excls[0].reason_detail)

    def test_rule_2_aff10b5one_flag_excluded(self) -> None:
        txt = (FIXTURES_DIR / "form4_valid_buy.txt").read_text(encoding="utf-8")
        modified = txt.replace("<aff10b5One>0</aff10b5One>", "<aff10b5One>true</aff10b5One>")
        parsed = parse_form4_xml(
            extract_form4_xml(modified),
            accession_number="0000950170-26-001099",
            filing_date="2026-03-10",
            source_url=build_accession_txt_url("0001000001", "0000950170-26-001099"),
        )
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_10B5_1)

    def test_rule_3_directed_share_ipo_allocation_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_directed_share_ipo.txt", "0000950170-26-001005")
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_DIRECTED_SHARE_IPO)

    def test_rule_4_non_open_market_purchase_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_non_open_market.txt", "0000950170-26-001006")
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_NON_OPEN_MARKET)

    def test_rule_5_buy_price_over_30pct_above_day_high_excluded(self) -> None:
        parsed = load_fixture_parsed("form4_valid_buy.txt", "0000950170-26-001001")
        # Buy price is $50.00. Day high $38.00 -> 1.30 * 38.00 = $49.40 -> $50.00 is +31.6% (>30%) -> exclude
        market_ranges = {"ACME:2026-03-09": {"high": 38.00, "low": 35.00}}
        buys, excls = verify_form4_filing(parsed, market_ranges=market_ranges)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_PRICE_SUSPICIOUS)

    def test_rule_5_buy_price_within_30pct_of_day_high_survives(self) -> None:
        parsed = load_fixture_parsed("form4_valid_buy.txt", "0000950170-26-001001")
        # Buy price is $50.00. Day high $40.00 -> +25.0% (<=30%) -> survives with pattern penalty
        market_ranges = {"ACME:2026-03-09": {"high": 40.00, "low": 38.00}}
        buys, excls = verify_form4_filing(parsed, market_ranges=market_ranges)
        self.assertEqual(len(excls), 0)
        self.assertEqual(len(buys), 1)
        self.assertEqual(buys[0].score_purchase_pattern, 11)  # 15 - 4 penalty

    def test_rule_6_dual_security_classes_never_mixed_below_threshold(self) -> None:
        parsed = load_fixture_parsed("form4_dual_class_below_1m.txt", "0000950170-26-001008")
        # Class A ($600k) + Class B ($600k) = $1.2M combined, but classes are NEVER mixed
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 0)
        self.assertEqual(len(excls), 0)

    def test_rule_6_dual_security_classes_never_mixed_scores_conservative_class(self) -> None:
        parsed = load_fixture_parsed("form4_dual_class_both_above_1m.txt", "0000950170-26-001007")
        # Class A = $1.5M (purchase size 10), Class B = $6.0M (purchase size 22)
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(buys), 1)
        self.assertEqual(buys[0].security_title, "Class A Common Stock")
        self.assertEqual(buys[0].amount_usd, 1_500_000.0)
        self.assertEqual(buys[0].score_purchase_size, 10)
        self.assertEqual(len(excls), 1)
        self.assertEqual(excls[0].reason, REASON_DUAL_CLASS_NON_CONSERVATIVE)
        self.assertEqual(excls[0].security_title, "Class B Common Stock")

    def test_rule_7_relationship_flags_accept_1_and_true(self) -> None:
        self.assertTrue(parse_sec_bool("1"))
        self.assertTrue(parse_sec_bool("true"))
        self.assertTrue(parse_sec_bool("True"))
        self.assertTrue(parse_sec_bool(" TRUE "))
        self.assertFalse(parse_sec_bool("0"))
        self.assertFalse(parse_sec_bool("false"))
        self.assertFalse(parse_sec_bool(""))
        self.assertFalse(parse_sec_bool(None))

        parsed = load_fixture_parsed("form4_true_flags.txt", "0000950170-26-001009")
        owner = parsed.owners[0]
        self.assertTrue(owner.is_director)
        self.assertTrue(owner.is_officer)
        self.assertTrue(owner.is_ten_percent_owner)
        self.assertFalse(owner.is_other)
        buys, excls = verify_form4_filing(parsed)
        self.assertEqual(len(excls), 0)
        self.assertEqual(len(buys), 1)
        self.assertTrue(buys[0].is_director)
        self.assertTrue(buys[0].is_officer)
        self.assertTrue(buys[0].is_ten_percent_owner)
        self.assertEqual(buys[0].score_insider_seniority, 25)  # President


class TestRule8EdgarAccessAndPipeline(unittest.TestCase):
    def test_rule_8_user_agent_validation(self) -> None:
        self.assertEqual(
            validate_user_agent("InsiderVerifier/1.0 ops@example.com"),
            "InsiderVerifier/1.0 ops@example.com",
        )
        with self.assertRaises(ValueError):
            validate_user_agent("")
        with self.assertRaises(ValueError):
            validate_user_agent("python-requests/2.31.0")
        with self.assertRaises(ValueError):
            validate_user_agent("MyScraper/1.0")

    def test_rule_8_rate_limiter_enforces_max_10_rps(self) -> None:
        with self.assertRaises(ValueError):
            RateLimiter(10.1)

        now = [100.0]
        sleeps: List[float] = []

        def fake_clock() -> float:
            return now[0]

        def fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            now[0] += seconds

        limiter = RateLimiter(10.0, clock=fake_clock, sleeper=fake_sleep)
        self.assertEqual(limiter.wait(), 0.0)
        # Immediate second request should sleep >= 0.1s
        slept = limiter.wait()
        self.assertAlmostEqual(slept, 0.1, places=6)
        self.assertEqual(len(sleeps), 1)

    def test_rule_8_efts_empty_q_forms4_date_filter_and_user_agent(self) -> None:
        acc1 = "0000950170-26-001001"
        session = MockEdgarSession(
            {
                "efts_pages": {
                    0: {
                        "hits": {
                            "total": {"value": 1, "relation": "eq"},
                            "hits": [
                                {
                                    "_id": f"{acc1}:form4.xml",
                                    "_source": {
                                        "adsh": acc1,
                                        "file_date": "2026-03-10",
                                        "ciks": ["0001000001"],
                                    },
                                }
                            ],
                        }
                    }
                }
            }
        )
        limiter = RateLimiter(10.0, clock=lambda: 0.0, sleeper=lambda _: None)
        client = EdgarClient(
            user_agent="FootnoteVerifier/1.0 data@example.com",
            session=session,
            rate_limiter=limiter,
        )
        filings, total = client.search_form4_filings("2026-03-10")
        self.assertEqual(total, 1)
        self.assertEqual(len(filings), 1)
        self.assertEqual(filings[0].accession_number, acc1)
        self.assertTrue(filings[0].source_url.endswith(f"/{acc1}.txt"))

        call = session.calls[0]
        self.assertEqual(call["params"]["q"], "")
        self.assertEqual(call["params"]["forms"], "4")
        self.assertEqual(call["params"]["dateRange"], "custom")
        self.assertEqual(call["params"]["startdt"], "2026-03-10")
        self.assertEqual(call["params"]["enddt"], "2026-03-10")
        self.assertEqual(call["headers"]["User-Agent"], "FootnoteVerifier/1.0 data@example.com")

    def test_rule_8_completeness_check_rejects_gte_relation(self) -> None:
        session = MockEdgarSession(
            {
                "efts_pages": {
                    0: {
                        "hits": {
                            "total": {"value": 10000, "relation": "gte"},
                            "hits": [],
                        }
                    }
                }
            }
        )
        limiter = RateLimiter(10.0, clock=lambda: 0.0, sleeper=lambda _: None)
        client = EdgarClient(
            user_agent="FootnoteVerifier/1.0 data@example.com",
            session=session,
            rate_limiter=limiter,
        )
        with self.assertRaises(CompletenessError):
            client.search_form4_filings("2026-03-10")

    def test_rule_8_resumable_scan_and_d1_sqlite_import(self) -> None:
        acc1 = "0000950170-26-001001"
        acc2 = "0000950170-26-001004"
        url1 = build_accession_txt_url("0001000001", acc1)
        url2 = build_accession_txt_url("0001000004", acc2)
        txt1 = (FIXTURES_DIR / "form4_valid_buy.txt").read_text(encoding="utf-8")
        txt2 = (FIXTURES_DIR / "form4_unlinked_10b5_1.txt").read_text(encoding="utf-8")

        efts_page = {
            "hits": {
                "total": {"value": 2, "relation": "eq"},
                "hits": [
                    {
                        "_id": f"{acc1}:form4.xml",
                        "_source": {"adsh": acc1, "file_date": "2026-03-10", "ciks": ["0001000001"]},
                    },
                    {
                        "_id": f"{acc2}:form4.xml",
                        "_source": {"adsh": acc2, "file_date": "2026-03-10", "ciks": ["0001000004"]},
                    },
                ],
            }
        }

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "out"
            state_path = Path(tmpdir) / "state.json"

            # First run fails on second accession after checkpointing first accession
            session_first = MockEdgarSession(
                {
                    "efts_pages": {0: efts_page},
                    "archives": {url1: txt1, url2: RuntimeError("Transient network drop")},
                }
            )
            limiter = RateLimiter(10.0, clock=lambda: 0.0, sleeper=lambda _: None)
            client_first = EdgarClient(
                user_agent="FootnoteVerifier/1.0 data@example.com",
                session=session_first,
                rate_limiter=limiter,
            )
            with self.assertRaises(RuntimeError):
                scan_date("2026-03-10", client_first, out_dir, state_path=state_path)

            # Second run resumes and must NOT re-fetch url1
            session_resume = MockEdgarSession(
                {
                    "efts_pages": {0: efts_page},
                    "archives": {url2: txt2},
                }
            )
            client_resume = EdgarClient(
                user_agent="FootnoteVerifier/1.0 data@example.com",
                session=session_resume,
                rate_limiter=limiter,
            )
            summary = scan_date("2026-03-10", client_resume, out_dir, state_path=state_path)
            self.assertEqual(summary["verified_count"], 1)
            self.assertEqual(summary["excluded_count"], 1)

            archive_calls = [c["url"] for c in session_resume.calls if "Archives" in c["url"]]
            self.assertEqual(archive_calls, [url2])

            # Verify JSON output
            json_data = json.loads(Path(summary["json_path"]).read_text(encoding="utf-8"))
            self.assertEqual(json_data["data_as_of"], "2026-03-10")
            self.assertEqual(len(json_data["verified_buys"]), 1)
            self.assertEqual(json_data["exclusions"][0]["reason"], REASON_10B5_1)

            # Verify generated SQL executes cleanly against schema.sql in SQLite
            conn = sqlite3.connect(":memory:")
            try:
                conn.executescript(SCHEMA_SQL_PATH.read_text(encoding="utf-8"))
                conn.executescript(Path(summary["sql_path"]).read_text(encoding="utf-8"))
                scan_run_rows = conn.execute(
                    "SELECT filing_date, filings_scanned, verified_count, excluded_count, excluded_filings_count, non_candidate_count, skipped_count FROM scan_runs"
                ).fetchall()
                verified_rows = conn.execute("SELECT ticker, amount_usd, score FROM verified_buys").fetchall()
                excl_rows = conn.execute("SELECT ticker, reason FROM exclusions").fetchall()
                self.assertEqual(scan_run_rows, [("2026-03-10", 2, 1, 1, 1, 0, 0)])
                self.assertEqual(verified_rows, [("ACME", 2500000.0, 70)])
                self.assertEqual(excl_rows, [("DLTA", REASON_10B5_1)])
            finally:
                conn.close()

    def test_cluster_buying_increases_score_across_distinct_insiders(self) -> None:
        parsed_a = load_fixture_parsed("form4_valid_buy.txt", "0000950170-26-001001")
        txt_b = (
            (FIXTURES_DIR / "form4_valid_buy.txt")
            .read_text(encoding="utf-8")
            .replace("0002000001", "0002000099")
            .replace("Example Jane", "Example Second")
        )
        parsed_b = parse_form4_xml(
            extract_form4_xml(txt_b),
            accession_number="0000950170-26-001010",
            filing_date="2026-03-10",
            source_url=build_accession_txt_url("0001000001", "0000950170-26-001010"),
        )
        buys_a, _ = verify_form4_filing(parsed_a)
        buys_b, _ = verify_form4_filing(parsed_b)
        combined = apply_cluster_scores(buys_a + buys_b)
        self.assertEqual(len(combined), 2)
        for buy in combined:
            self.assertEqual(buy.cluster_insider_count, 2)
            self.assertEqual(buy.score_cluster_buying, 12)
            self.assertEqual(buy.score, 78)  # 70 - 4 + 12

    def test_sql_literal_escaping_and_unsafe_xml_rejection(self) -> None:
        self.assertEqual(sql_literal("O'Reilly & Co\x00"), "'O''Reilly & Co'")
        self.assertEqual(sql_literal(None), "NULL")
        self.assertEqual(sql_literal(True), "1")
        with self.assertRaises(ValueError):
            extract_form4_xml("<!DOCTYPE foo><ownershipDocument></ownershipDocument>")



    def test_negation_prefix_and_yahoo_chart_day_high_and_reconciliation(self) -> None:
        txt = (FIXTURES_DIR / "form4_valid_buy.txt").read_text(encoding="utf-8")
        negated_txt = txt.replace(
            "<footnotes>",
            '<footnotes><footnote id="F1">Purchase was not made pursuant to a Rule 10b5-1 trading plan.</footnote>',
        )
        parsed = parse_form4_xml(
            extract_form4_xml(negated_txt),
            accession_number="0000950170-26-001088",
            filing_date="2026-03-10",
            source_url=build_accession_txt_url("0001000001", "0000950170-26-001088"),
        )
        # Mock Yahoo Chart API returning day high $38.00 -> $50.00 buy is >30% above day high
        yahoo_payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [1773072000],  # 2026-03-09 UTC
                        "indicators": {"quote": [{"high": [38.00]}]},
                    }
                ]
            }
        }
        class DummyResp:
            status_code = 200
            def raise_for_status(self) -> None:
                return None
            def json(self) -> dict:
                return yahoo_payload
        class DummySess:
            def get(self, *args, **kwargs):
                return DummyResp()

        yahoo = YahooChartClient(session=DummySess(), rate_limiter=RateLimiter(10.0))
        # First verify without Yahoo -> negation prevents false-positive 10b5-1 exclusion
        buys_ok, excls_ok = verify_form4_filing(parsed)
        self.assertEqual(len(buys_ok), 1)
        self.assertEqual(len(excls_ok), 0)
        # Now verify with Yahoo day high $38.00 -> excluded as price_above_day_high_30pct
        buys_excl, excls_price = verify_form4_filing(parsed, yahoo_client=yahoo)
        self.assertEqual(len(buys_excl), 0)
        self.assertEqual(len(excls_price), 1)
        self.assertEqual(excls_price[0].reason, REASON_PRICE_SUSPICIOUS)

if __name__ == "__main__":
    unittest.main()
