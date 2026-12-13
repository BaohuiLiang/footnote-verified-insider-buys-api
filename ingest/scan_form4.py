#!/usr/bin/env python3
"""SEC EDGAR Form 4 ingestion, footnote verification, scoring, and D1 export.

Data verification only, not investment advice.
Stdlib + requests only.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote, urlparse
import xml.etree.ElementTree as ET

try:
    import requests
except ImportError:  # pragma: no cover - allows offline unit testing without requests
    requests = None  # type: ignore[assignment]


EFTS_SEARCH_URL = "https://efts.sec.gov/LATEST/search-index"
SEC_ARCHIVES_BASE = "https://www.sec.gov/Archives/edgar/data"
ALLOWED_SEC_HOSTS = frozenset({"efts.sec.gov", "www.sec.gov"})
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{ticker}"
ALLOWED_YAHOO_HOSTS = frozenset({"query1.finance.yahoo.com"})
DEFAULT_YAHOO_RATE_LIMIT_RPS = 2.0

MIN_PURCHASE_USD = 1_000_000.0
MAX_PRICE_ABOVE_DAY_HIGH_RATIO = 1.30
MAX_SEC_RATE_LIMIT_RPS = 10.0
DEFAULT_SEC_RATE_LIMIT_RPS = 8.0
DEFAULT_PAGE_SIZE = 100

DISCLAIMER = "Data verification only, not investment advice."

# --- Exclusion Reason Constants ---
REASON_10B5_1 = "10b5-1"
REASON_DIRECTED_SHARE_IPO = "directed_share_ipo_allocation"
REASON_NON_OPEN_MARKET = "non_open_market_purchase"
REASON_PRICE_SUSPICIOUS = "price_above_day_high_30pct"
REASON_BELOW_MIN_AMOUNT = "below_min_amount"
REASON_NON_P_TRANSACTION = "non_p_transaction"
REASON_MISSING_PRICE_OR_SHARES = "missing_price_or_shares"
REASON_DUAL_CLASS_NON_CONSERVATIVE = "dual_class_conservative_selection"

# --- Regex Patterns for Footnote & Remarks Inspection ---
RULE_10B5_1_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\b10b5\s*[-–—]?\s*1\b", re.IGNORECASE),
    re.compile(r"\b10b\s*-\s*5\s*-\s*1\b", re.IGNORECASE),
    re.compile(r"\brule\s+10b5\s*[-–—]?\s*1\b", re.IGNORECASE),
)

DIRECTED_SHARE_IPO_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\bdirected\s+share(?:\s+program)?\b", re.IGNORECASE),
    re.compile(r"\binitial\s+public\s+offering\b", re.IGNORECASE),
    re.compile(
        r"\bIPO\s+(?:allocation|offering|shares|purchase|price|participation|program)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bin\s+(?:the\s+)?(?:issuer'?s\s+|company'?s\s+)?IPO\b", re.IGNORECASE),
    re.compile(r"\bfriends\s+and\s+family\s+(?:program|allocation|shares)\b", re.IGNORECASE),
    re.compile(r"\breserved\s+share\s+program\b", re.IGNORECASE),
    re.compile(r"\bunderwriter(?:s)?\s+(?:allocation|directed)\b", re.IGNORECASE),
)

NON_OPEN_MARKET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\bprivate\s+(?:placement|purchase|transaction|offering|sale|negotiation)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bprivately\s+negotiated\b", re.IGNORECASE),
    re.compile(
        r"\bpurchased?\s+directly\s+from\s+(?:the\s+)?(?:issuer|company)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bdirect(?:ly)?\s+from\s+(?:the\s+)?(?:issuer|company)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bsubscription\s+agreement\b", re.IGNORECASE),
    re.compile(r"\b(?:securities|stock|share)\s+purchase\s+agreement\b", re.IGNORECASE),
    re.compile(r"\bunderwritten\s+(?:public\s+)?offering\b", re.IGNORECASE),
    re.compile(r"\b(?:public|registered\s+direct|follow[- ]on|secondary)\s+offering\b", re.IGNORECASE),
    re.compile(r"\brights\s+offering\b", re.IGNORECASE),
    re.compile(r"\btender\s+offer\b", re.IGNORECASE),
    re.compile(r"\bdividend\s+reinvestment(?:\s+plan)?\b", re.IGNORECASE),
    re.compile(r"\bemployee\s+stock\s+purchase\s+plan\b", re.IGNORECASE),
    re.compile(r"\bESPP\b"),
    re.compile(r"\bdebt\s+(?:conversion|settlement|exchange)\b", re.IGNORECASE),
    re.compile(r"\boff[- ]market\b", re.IGNORECASE),
    re.compile(r"\bnon[- ]open[- ]market\b", re.IGNORECASE),
    re.compile(r"\bnot\s+(?:an?\s+)?open[- ]market\b", re.IGNORECASE),
    re.compile(r"\bexercise\s+of\s+(?:warrants?|options?|rights?)\b", re.IGNORECASE),
    re.compile(r"\bwarrant\s+exercise\b", re.IGNORECASE),
    re.compile(r"\bconversion\s+of\s+(?:preferred|convertible|notes?|debentures?)\b", re.IGNORECASE),
    re.compile(r"\b(?:share\s+|stock\s+)?exchange\s+agreement\b", re.IGNORECASE),
    re.compile(r"\bbackstop\s+(?:agreement|commitment|purchase)\b", re.IGNORECASE),
    re.compile(r"\bforward\s+purchase\s+agreement\b", re.IGNORECASE),
    re.compile(r"\bat\s+a\s+fixed\s+price\b", re.IGNORECASE),
)

NEGATION_PREFIX_RE = re.compile(
    r"\b(?:not|no|never|neither|without|other\s+than|does\s+not\s+constitute|was\s+not)\b[^.;\n]{0,55}$",
    re.IGNORECASE,
)

XML_UNSAFE_DECL_RE = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class CompletenessError(RuntimeError):
    """Raised when SEC EDGAR EFTS search results are truncated or incomplete."""


@dataclass(frozen=True)
class FilingSummary:
    accession_number: str
    filing_date: str
    cik: str
    source_url: str


@dataclass(frozen=True)
class ReportingOwner:
    cik: str
    name: str
    is_director: bool
    is_officer: bool
    is_ten_percent_owner: bool
    is_other: bool
    officer_title: Optional[str]


@dataclass(frozen=True)
class NonDerivativeTx:
    security_title: str
    transaction_date: str
    transaction_code: str
    shares: Optional[float]
    price_per_share: Optional[float]
    acquired_disposed_code: str
    ownership_nature: str
    footnote_ids: Tuple[str, ...] = ()


@dataclass(frozen=True)
class ParsedForm4:
    accession_number: str
    filing_date: str
    source_url: str
    issuer_cik: str
    issuer_name: str
    ticker: str
    owners: Tuple[ReportingOwner, ...]
    transactions: Tuple[NonDerivativeTx, ...]
    footnotes: Dict[str, str]
    remarks: str
    aff_10b5_one: bool
    form_type: str = "4"


@dataclass(frozen=True)
class ScoreBreakdown:
    purchase_size: int
    insider_seniority: int
    cluster_buying: int
    purchase_pattern: int
    voluntariness: int

    @property
    def total(self) -> int:
        return (
            self.purchase_size
            + self.insider_seniority
            + self.cluster_buying
            + self.purchase_pattern
            + self.voluntariness
        )


@dataclass
class VerifiedBuy:
    accession_number: str
    filing_date: str
    transaction_date: str
    ticker: str
    issuer_cik: str
    issuer_name: str
    insider_cik: str
    insider_name: str
    insider_title: Optional[str]
    is_director: bool
    is_officer: bool
    is_ten_percent_owner: bool
    security_title: str
    transaction_code: str
    shares: float
    price_per_share: float
    amount_usd: float
    ownership_nature: str
    transaction_count: int
    cluster_insider_count: int
    footnote_count: int
    score: int
    score_purchase_size: int
    score_insider_seniority: int
    score_cluster_buying: int
    score_purchase_pattern: int
    score_voluntariness: int
    source_url: str
    verified_at: str
    price_above_day_high: bool = field(default=False, repr=False)


@dataclass(frozen=True)
class Exclusion:
    accession_number: str
    filing_date: str
    ticker: Optional[str]
    issuer_cik: Optional[str]
    issuer_name: Optional[str]
    insider_cik: Optional[str]
    insider_name: Optional[str]
    security_title: Optional[str]
    transaction_code: Optional[str]
    amount_usd: Optional[float]
    reason: str
    reason_detail: str
    source_url: str
    excluded_at: str


def parse_sec_bool(value: Optional[str]) -> bool:
    """Rule 7: Relationship and SEC XML boolean flags accept '1' and 'true'."""
    if value is None:
        return False
    return value.strip().lower() in ("1", "true")


def validate_iso_date(date_str: str) -> str:
    if not ISO_DATE_RE.match(date_str):
        raise ValueError(f"Invalid date '{date_str}'. Expected YYYY-MM-DD.")
    datetime.strptime(date_str, "%Y-%m-%d")
    return date_str


def validate_user_agent(user_agent: str) -> str:
    """Rule 8: Require a declared SEC EDGAR User-Agent identifying app and contact."""
    cleaned = (user_agent or "").strip()
    if not cleaned:
        raise ValueError(
            "A declared SEC EDGAR User-Agent is required (e.g. 'MyApp/1.0 contact@example.com')."
        )
    lowered = cleaned.lower()
    forbidden = ("python-requests", "curl/", "wget/", "mozilla/5.0")
    if any(token in lowered for token in forbidden):
        raise ValueError(
            f"Generic User-Agent '{cleaned}' is not permitted for SEC EDGAR. "
            "Declare an application name and contact email."
        )
    if "@" not in cleaned and "http://" not in lowered and "https://" not in lowered:
        raise ValueError(
            f"User-Agent '{cleaned}' must include a contact email or URL per SEC EDGAR fair access policy."
        )
    return cleaned


def assert_sec_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_SEC_HOSTS:
        raise ValueError(f"Refusing non-SEC URL: {url}")
    return url


def build_accession_txt_url(cik: str, accession_number: str) -> str:
    """Rule 8: Construct SEC Archives {accession}.txt URL."""
    digits = re.sub(r"\D", "", cik or "")
    if not digits:
        raise ValueError(f"Invalid CIK '{cik}' for accession '{accession_number}'.")
    cik_int = str(int(digits))
    acc_clean = accession_number.strip()
    acc_no_hyphens = acc_clean.replace("-", "")
    if not re.match(r"^\d{10}-\d{2}-\d{6}$", acc_clean):
        raise ValueError(f"Invalid SEC accession number '{accession_number}'.")
    url = f"{SEC_ARCHIVES_BASE}/{cik_int}/{acc_no_hyphens}/{acc_clean}.txt"
    return assert_sec_url(url)


class RateLimiter:
    """Rule 8: Enforce <= 10 requests/second to SEC EDGAR."""

    def __init__(
        self,
        max_requests_per_second: float = DEFAULT_SEC_RATE_LIMIT_RPS,
        clock: Callable[[], float] = time.monotonic,
        sleeper: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_requests_per_second <= 0 or max_requests_per_second > MAX_SEC_RATE_LIMIT_RPS:
            raise ValueError(
                f"rate_limit must be > 0 and <= {MAX_SEC_RATE_LIMIT_RPS} req/s."
            )
        self.max_requests_per_second = float(max_requests_per_second)
        self.min_interval = 1.0 / self.max_requests_per_second
        self._clock = clock
        self._sleeper = sleeper
        self._last_request_time: Optional[float] = None

    def wait(self) -> float:
        now = self._clock()
        slept = 0.0
        if self._last_request_time is not None:
            elapsed = now - self._last_request_time
            remaining = self.min_interval - elapsed
            if remaining > 0:
                self._sleeper(remaining)
                slept = remaining
                now = self._clock()
        self._last_request_time = now
        return slept


class EdgarClient:
    """Rate-limited SEC EDGAR client using stdlib + requests only."""

    def __init__(
        self,
        user_agent: str,
        rate_limit_rps: float = DEFAULT_SEC_RATE_LIMIT_RPS,
        timeout_seconds: float = 30.0,
        session: Optional[Any] = None,
        rate_limiter: Optional[RateLimiter] = None,
    ) -> None:
        self.user_agent = validate_user_agent(user_agent)
        self.timeout_seconds = timeout_seconds
        self.rate_limiter = rate_limiter or RateLimiter(rate_limit_rps)
        if session is not None:
            self._session = session
        else:
            if requests is None:
                raise RuntimeError(
                    "The 'requests' package is required for live EDGAR HTTP calls. "
                    "Install with: pip install requests"
                )
            sess = requests.Session()
            sess.headers.update(
                {
                    "User-Agent": self.user_agent,
                    "Accept-Encoding": "gzip, deflate",
                }
            )
            self._session = sess

    def _get(
        self,
        url: str,
        params: Optional[Mapping[str, Any]] = None,
        max_retries: int = 3,
        backoff_base: float = 0.5,
    ) -> Any:
        assert_sec_url(url)
        headers = {
            "User-Agent": self.user_agent,
            "Accept-Encoding": "gzip, deflate",
        }
        last_exc: Optional[Exception] = None
        for attempt in range(max_retries + 1):
            self.rate_limiter.wait()
            try:
                response = self._session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=self.timeout_seconds,
                )
                status = getattr(response, "status_code", 200)
                if status in (429, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep(backoff_base * (2 ** attempt))
                    continue
                response.raise_for_status()
                return response
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries:
                    raise
                time.sleep(backoff_base * (2 ** attempt))
        assert last_exc is not None
        raise last_exc

    def search_form4_filings(
        self,
        filing_date: str,
        page_size: int = DEFAULT_PAGE_SIZE,
    ) -> Tuple[List[FilingSummary], int]:
        """Rule 8: Empty-q EFTS search + forms=4 + filing-date filter + completeness check."""
        validate_iso_date(filing_date)
        if page_size < 1 or page_size > 200:
            raise ValueError("page_size must be between 1 and 200.")

        offset = 0
        expected_total: Optional[int] = None
        raw_hits_seen = 0
        filings_by_accession: Dict[str, FilingSummary] = {}

        while True:
            params = {
                "q": "",
                "forms": "4",
                "dateRange": "custom",
                "startdt": filing_date,
                "enddt": filing_date,
                "from": offset,
                "size": page_size,
            }
            response = self._get(EFTS_SEARCH_URL, params=params)
            payload = response.json()

            hits_obj = payload.get("hits") or {}
            total_obj = hits_obj.get("total")
            if not isinstance(total_obj, dict):
                raise CompletenessError(
                    "EFTS response missing hits.total metadata; cannot verify completeness."
                )

            relation = total_obj.get("relation")
            total_value = total_obj.get("value")
            if relation != "eq":
                raise CompletenessError(
                    f"Incomplete EFTS search result for {filing_date}: "
                    f"total.relation='{relation}' (expected 'eq', value={total_value})."
                )
            if not isinstance(total_value, int) or total_value < 0:
                raise CompletenessError(
                    f"Invalid EFTS hits.total.value={total_value!r} for {filing_date}."
                )

            if expected_total is None:
                expected_total = total_value
            elif total_value != expected_total:
                raise CompletenessError(
                    f"EFTS total shifted during pagination for {filing_date}: "
                    f"{expected_total} -> {total_value}."
                )

            page_hits = hits_obj.get("hits") or []
            if not page_hits:
                break

            raw_hits_seen += len(page_hits)
            for hit in page_hits:
                summary = parse_efts_hit(hit, default_date=filing_date)
                if summary and summary.accession_number not in filings_by_accession:
                    filings_by_accession[summary.accession_number] = summary

            offset += len(page_hits)
            if offset >= expected_total:
                break

        if expected_total is None or raw_hits_seen < expected_total:
            raise CompletenessError(
                f"Incomplete EFTS pagination for {filing_date}: "
                f"retrieved {raw_hits_seen} of {expected_total} hits."
            )

        ordered = sorted(filings_by_accession.values(), key=lambda f: f.accession_number)
        return ordered, expected_total

    def fetch_accession_txt(self, filing: FilingSummary) -> str:
        """Rule 8: Fetch complete {accession}.txt SGML submission containing embedded XML."""
        response = self._get(filing.source_url)
        return response.text




class YahooChartClient:
    """Rate-limited, cached Yahoo Finance Chart API client (daily high only; named exception)."""

    def __init__(
        self,
        user_agent: str = "Mozilla/5.0 (compatible; AlphaHiveResearch/1.0)",
        rate_limit_rps: float = DEFAULT_YAHOO_RATE_LIMIT_RPS,
        timeout_seconds: float = 15.0,
        cache_path: Optional[Path] = None,
        session: Optional[Any] = None,
        rate_limiter: Optional[RateLimiter] = None,
    ) -> None:
        self.user_agent = user_agent
        self.timeout_seconds = timeout_seconds
        self.cache_path = cache_path
        self.rate_limiter = rate_limiter or RateLimiter(rate_limit_rps)
        self._cache: Dict[str, Optional[float]] = {}
        if cache_path is not None and cache_path.exists():
            try:
                loaded = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for k, v in loaded.items():
                        self._cache[str(k)] = float(v) if isinstance(v, (int, float)) and math.isfinite(v) and v > 0 else None
            except Exception:
                pass
        if session is not None:
            self._session = session
        else:
            if requests is None:  # pragma: no cover
                raise RuntimeError("The 'requests' package is required for live Yahoo Chart requests.")
            self._session = requests.Session()

    def _save_cache(self) -> None:
        if self.cache_path is None:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._cache, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self.cache_path)

    def get_day_high(self, ticker: str, tx_date: str) -> Optional[float]:
        ticker_clean = (ticker or "").strip().upper()
        if not ticker_clean or not tx_date:
            return None
        cache_key = f"{ticker_clean}:{tx_date}"
        if cache_key in self._cache:
            return self._cache[cache_key]

        try:
            dt = datetime.strptime(tx_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            return None

        period1 = int((dt - timedelta(days=2)).timestamp())
        period2 = int((dt + timedelta(days=2)).timestamp())
        url = YAHOO_CHART_URL.format(ticker=quote(ticker_clean, safe=".-"))
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.netloc not in ALLOWED_YAHOO_HOSTS:
            return None

        day_high: Optional[float] = None
        try:
            self.rate_limiter.wait()
            resp = self._session.get(
                url,
                params={"period1": period1, "period2": period2, "interval": "1d"},
                headers={"User-Agent": self.user_agent, "Accept": "application/json"},
                timeout=self.timeout_seconds,
            )
            resp.raise_for_status()
            payload = resp.json()
            results = (payload.get("chart") or {}).get("result") or []
            if results:
                res0 = results[0]
                timestamps = res0.get("timestamp") or []
                quotes = ((res0.get("indicators") or {}).get("quote") or [{}])[0]
                highs = quotes.get("high") or []
                ny_tz = ZoneInfo("America/New_York")
                for ts, h in zip(timestamps, highs):
                    if ts is None or not isinstance(h, (int, float)) or not math.isfinite(h) or h <= 0:
                        continue
                    bar_date_ny = datetime.fromtimestamp(int(ts), tz=ny_tz).strftime("%Y-%m-%d")
                    bar_date_utc = datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d")
                    if bar_date_ny == tx_date or bar_date_utc == tx_date:
                        day_high = float(h)
                        break
        except Exception:
            day_high = None

        self._cache[cache_key] = day_high
        self._save_cache()
        return day_high

def parse_efts_hit(hit: Mapping[str, Any], default_date: str) -> Optional[FilingSummary]:
    source = hit.get("_source") or {}
    accession = source.get("adsh")
    if not accession:
        raw_id = str(hit.get("_id") or "")
        accession = raw_id.split(":")[0] if raw_id else ""
    accession = str(accession or "").strip()
    if not accession:
        return None

    ciks = source.get("ciks") or []
    cik = ""
    if isinstance(ciks, list) and ciks:
        cik = str(ciks[0]).strip()
    elif isinstance(ciks, str):
        cik = ciks.strip()
    if not cik:
        return None

    file_date = str(source.get("file_date") or default_date).strip()
    source_url = build_accession_txt_url(cik, accession)
    return FilingSummary(
        accession_number=accession,
        filing_date=file_date,
        cik=cik.zfill(10),
        source_url=source_url,
    )


def extract_form4_xml(submission_txt: str) -> str:
    """Extract embedded Form 4 <ownershipDocument> XML from an SEC {accession}.txt filing."""
    if not submission_txt:
        raise ValueError("Empty submission text.")

    # Prefer a <DOCUMENT> section whose <TYPE> is 4 or 4/A
    doc_blocks = re.findall(
        r"<DOCUMENT>(.*?)</DOCUMENT>",
        submission_txt,
        flags=re.IGNORECASE | re.DOTALL,
    )
    candidates: List[str] = []
    for block in doc_blocks:
        type_match = re.search(r"<TYPE>\s*([^\r\n<]+)", block, flags=re.IGNORECASE)
        doc_type = type_match.group(1).strip().upper() if type_match else ""
        if doc_type in ("4", "4/A"):
            candidates.append(block)
    candidates.append(submission_txt)

    for candidate in candidates:
        match = re.search(
            r"(<ownershipDocument\b.*?</ownershipDocument>)",
            candidate,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if match:
            if XML_UNSAFE_DECL_RE.search(candidate):
                raise ValueError("Unsafe XML declaration detected in Form 4 document.")
            return match.group(1).strip()

    raise ValueError("No embedded <ownershipDocument> XML found in submission.")


def _find_text(element: Optional[ET.Element], path: str) -> str:
    if element is None:
        return ""
    node = element.find(path)
    if node is None or node.text is None:
        return ""
    return node.text.strip()


def _find_value(element: Optional[ET.Element], tag: str) -> str:
    if element is None:
        return ""
    value_node = element.find(f"{tag}/value")
    if value_node is not None and value_node.text is not None:
        return value_node.text.strip()
    direct_node = element.find(tag)
    if direct_node is not None and direct_node.text is not None:
        return direct_node.text.strip()
    return ""


def _parse_float(raw: str) -> Optional[float]:
    if not raw:
        return None
    cleaned = raw.replace(",", "").replace("$", "").strip()
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


def _collect_footnote_ids(element: ET.Element) -> Tuple[str, ...]:
    ids: List[str] = []
    for fn in element.findall(".//footnoteId"):
        fn_id = (fn.attrib.get("id") or "").strip()
        if fn_id and fn_id not in ids:
            ids.append(fn_id)
    return tuple(ids)


def parse_form4_xml(
    xml_text: str,
    accession_number: str,
    filing_date: str,
    source_url: str,
) -> ParsedForm4:
    """Parse Form 4 <ownershipDocument> XML into structured records."""
    if XML_UNSAFE_DECL_RE.search(xml_text):
        raise ValueError("Unsafe XML declaration detected in Form 4 XML.")

    root = ET.fromstring(xml_text)

    issuer_cik = _find_text(root, "issuer/issuerCik").zfill(10)
    issuer_name = _find_text(root, "issuer/issuerName")
    ticker = _find_text(root, "issuer/issuerTradingSymbol").upper()
    aff_10b5_one = parse_sec_bool(_find_text(root, "aff10b5One"))
    form_type = (_find_text(root, "documentType") or "4").strip().upper()
    remarks = _find_text(root, "remarks")

    owners: List[ReportingOwner] = []
    for owner_el in root.findall("reportingOwner"):
        owner_cik = _find_text(owner_el, "reportingOwnerId/rptOwnerCik").zfill(10)
        owner_name = _find_text(owner_el, "reportingOwnerId/rptOwnerName")
        rel_el = owner_el.find("reportingOwnerRelationship")
        is_director = parse_sec_bool(_find_text(rel_el, "isDirector"))
        is_officer = parse_sec_bool(_find_text(rel_el, "isOfficer"))
        is_ten_pct = parse_sec_bool(_find_text(rel_el, "isTenPercentOwner"))
        is_other = parse_sec_bool(_find_text(rel_el, "isOther"))
        officer_title = _find_text(rel_el, "officerTitle") or None
        owners.append(
            ReportingOwner(
                cik=owner_cik,
                name=owner_name,
                is_director=is_director,
                is_officer=is_officer,
                is_ten_percent_owner=is_ten_pct,
                is_other=is_other,
                officer_title=officer_title,
            )
        )

    footnotes: Dict[str, str] = {}
    for fn_el in root.findall("footnotes/footnote"):
        fn_id = (fn_el.attrib.get("id") or f"F{len(footnotes) + 1}").strip()
        fn_text = "".join(fn_el.itertext()).strip()
        if fn_text:
            footnotes[fn_id] = fn_text

    transactions: List[NonDerivativeTx] = []
    for tx_el in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        security_title = _find_value(tx_el, "securityTitle")
        tx_date = _find_value(tx_el, "transactionDate") or filing_date
        tx_code = _find_text(tx_el, "transactionCoding/transactionCode").upper()

        amounts_el = tx_el.find("transactionAmounts")
        shares = _parse_float(_find_value(amounts_el, "transactionShares"))
        price = _parse_float(_find_value(amounts_el, "transactionPricePerShare"))
        acq_disp = _find_value(amounts_el, "transactionAcquiredDisposedCode").upper()

        ownership_nature = (
            _find_value(tx_el.find("ownershipNature"), "directOrIndirectOwnership").upper()
            or "D"
        )
        fn_ids = _collect_footnote_ids(tx_el)

        transactions.append(
            NonDerivativeTx(
                security_title=security_title,
                transaction_date=tx_date,
                transaction_code=tx_code,
                shares=shares,
                price_per_share=price,
                acquired_disposed_code=acq_disp,
                ownership_nature=ownership_nature,
                footnote_ids=fn_ids,
            )
        )

    return ParsedForm4(
        accession_number=accession_number,
        filing_date=filing_date,
        source_url=source_url,
        issuer_cik=issuer_cik,
        issuer_name=issuer_name,
        ticker=ticker,
        owners=tuple(owners),
        transactions=tuple(transactions),
        footnotes=footnotes,
        remarks=remarks,
        aff_10b5_one=aff_10b5_one,
        form_type=form_type,
    )


def normalize_security_class(security_title: str) -> str:
    return " ".join(security_title.strip().lower().split())


def _is_negated(text: str, start_idx: int) -> bool:
    prefix = text[max(0, start_idx - 80):start_idx]
    return bool(NEGATION_PREFIX_RE.search(prefix))


def _match_patterns(
    footnotes: Mapping[str, str],
    remarks: str,
    patterns: Sequence[re.Pattern[str]],
) -> Optional[Tuple[str, str]]:
    """Scan all footnotes (even unlinked) and remarks against regex patterns."""
    for fn_id, text in footnotes.items():
        for pattern in patterns:
            for match in pattern.finditer(text):
                if not _is_negated(text, match.start()):
                    return fn_id, match.group(0)
    if remarks:
        for pattern in patterns:
            for match in pattern.finditer(remarks):
                if not _is_negated(remarks, match.start()):
                    return "remarks", match.group(0)
    return None


def _lookup_day_high(
    market_ranges: Optional[Mapping[Any, Any]],
    ticker: str,
    tx_date: str,
) -> Optional[float]:
    if not market_ranges or not ticker or not tx_date:
        return None
    ticker_upper = ticker.upper()
    entry: Any = None
    if (ticker_upper, tx_date) in market_ranges:
        entry = market_ranges[(ticker_upper, tx_date)]
    elif f"{ticker_upper}:{tx_date}" in market_ranges:
        entry = market_ranges[f"{ticker_upper}:{tx_date}"]
    elif ticker_upper in market_ranges and isinstance(market_ranges[ticker_upper], Mapping):
        entry = market_ranges[ticker_upper].get(tx_date)

    if isinstance(entry, Mapping):
        high = entry.get("high")
        if isinstance(high, (int, float)) and math.isfinite(high) and high > 0:
            return float(high)
    return None


def _select_primary_owner(owners: Sequence[ReportingOwner]) -> ReportingOwner:
    if not owners:
        return ReportingOwner(
            cik="0000000000",
            name="Unknown",
            is_director=False,
            is_officer=False,
            is_ten_percent_owner=False,
            is_other=False,
            officer_title=None,
        )
    return max(owners, key=lambda o: score_insider_seniority(o))


# --- 100-Point Scoring Rubric (Objective Structural Scoring Only) ---

def score_purchase_size(amount_usd: float) -> int:
    """Max 30 points based on verified open-market USD purchase amount."""
    if amount_usd >= 25_000_000:
        return 30
    if amount_usd >= 10_000_000:
        return 26
    if amount_usd >= 5_000_000:
        return 22
    if amount_usd >= 2_000_000:
        return 16
    if amount_usd >= MIN_PURCHASE_USD:
        return 10
    return 0


def score_insider_seniority(owner: ReportingOwner) -> int:
    """Max 25 points based on Form 4 reporting owner role and title."""
    title = (owner.officer_title or "").lower()
    if owner.is_officer:
        if any(
            kw in title
            for kw in (
                "chief executive officer",
                "ceo",
                "president",
                "executive chairman",
                "executive chair",
            )
        ):
            return 25
        if any(
            kw in title
            for kw in (
                "chief financial officer",
                "cfo",
                "chief operating officer",
                "coo",
            )
        ):
            return 22
        return 16
    if owner.is_director:
        return 14
    if owner.is_ten_percent_owner:
        return 10
    return 5


def score_cluster_buying(distinct_insider_count: int) -> int:
    """Max 20 points based on distinct verified insiders buying the same issuer."""
    if distinct_insider_count >= 4:
        return 20
    if distinct_insider_count == 3:
        return 16
    if distinct_insider_count == 2:
        return 12
    return 4


def score_purchase_pattern(
    transaction_count: int,
    ownership_nature: str,
    price_above_day_high: bool = False,
) -> int:
    """Max 15 points based on execution structure and ownership nature."""
    points = 10
    if transaction_count >= 2:
        points += 3
    if ownership_nature == "D":
        points += 2
    if price_above_day_high:
        points = max(4, points - 4)
    return min(15, points)


def score_voluntariness(footnote_count: int, ownership_nature: str) -> int:
    """Max 10 points for surviving all voluntariness & footnote exclusion checks."""
    if footnote_count == 0:
        return 10
    if ownership_nature == "I":
        return 6
    return 8


def compute_score(
    amount_usd: float,
    owner: ReportingOwner,
    cluster_insider_count: int,
    transaction_count: int,
    ownership_nature: str,
    footnote_count: int,
    price_above_day_high: bool = False,
) -> ScoreBreakdown:
    return ScoreBreakdown(
        purchase_size=score_purchase_size(amount_usd),
        insider_seniority=score_insider_seniority(owner),
        cluster_buying=score_cluster_buying(cluster_insider_count),
        purchase_pattern=score_purchase_pattern(
            transaction_count=transaction_count,
            ownership_nature=ownership_nature,
            price_above_day_high=price_above_day_high,
        ),
        voluntariness=score_voluntariness(
            footnote_count=footnote_count,
            ownership_nature=ownership_nature,
        ),
    )


def verify_form4_filing(
    filing: ParsedForm4,
    market_ranges: Optional[Mapping[Any, Any]] = None,
    verified_at: Optional[str] = None,
    yahoo_client: Optional[YahooChartClient] = None,
) -> Tuple[List[VerifiedBuy], List[Exclusion]]:
    """Apply frozen verification rules 1-7 to a parsed Form 4 filing."""
    timestamp = verified_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    owner = _select_primary_owner(filing.owners)
    exclusions: List[Exclusion] = []

    def make_exclusion(
        reason: str,
        detail: str,
        security_title: Optional[str] = None,
        tx_code: Optional[str] = None,
        amount_usd: Optional[float] = None,
    ) -> Exclusion:
        return Exclusion(
            accession_number=filing.accession_number,
            filing_date=filing.filing_date,
            ticker=filing.ticker or None,
            issuer_cik=filing.issuer_cik or None,
            issuer_name=filing.issuer_name or None,
            insider_cik=owner.cik or None,
            insider_name=owner.name or None,
            security_title=security_title,
            transaction_code=tx_code,
            amount_usd=round(amount_usd, 2) if amount_usd is not None else None,
            reason=reason,
            reason_detail=detail,
            source_url=filing.source_url,
            excluded_at=timestamp,
        )

    # Rule 1a: Transaction code P only
    p_transactions = [tx for tx in filing.transactions if tx.transaction_code == "P"]
    if not p_transactions:
        return [], exclusions

    # Rule 6: Group strictly by security class; dual security classes are never mixed
    grouped: Dict[str, List[NonDerivativeTx]] = defaultdict(list)
    class_titles: Dict[str, str] = {}
    for tx in p_transactions:
        sec_title = tx.security_title.strip() or "Common Stock"
        key = normalize_security_class(sec_title)
        grouped[key].append(tx)
        if key not in class_titles:
            class_titles[key] = sec_title

    # Evaluate Rule 1b (amount >= $1,000,000) independently per security class
    class_summaries: List[Dict[str, Any]] = []
    for class_key, txs in grouped.items():
        sec_title = class_titles[class_key]
        if any(
            tx.shares is None
            or tx.shares <= 0
            or tx.price_per_share is None
            or tx.price_per_share <= 0
            for tx in txs
        ):
            continue

        total_shares = sum(float(tx.shares) for tx in txs)  # type: ignore[arg-type]
        amount_usd = sum(
            float(tx.shares) * float(tx.price_per_share)  # type: ignore[arg-type]
            for tx in txs
        )
        weighted_price = amount_usd / total_shares
        earliest_tx_date = min(tx.transaction_date for tx in txs)
        ownership_natures = {tx.ownership_nature for tx in txs}
        ownership_nature = "D" if "D" in ownership_natures else "I"

        if amount_usd < MIN_PURCHASE_USD - 1e-9:
            continue

        class_summaries.append(
            {
                "security_title": sec_title,
                "transactions": txs,
                "shares": total_shares,
                "amount_usd": amount_usd,
                "price_per_share": weighted_price,
                "transaction_date": earliest_tx_date,
                "ownership_nature": ownership_nature,
            }
        )

    if not class_summaries:
        return [], exclusions

    # Rule 2: Filing-level blanket footnote check for 10b5-1 (even if not linked via footnoteId)
    match_10b5_1 = _match_patterns(filing.footnotes, filing.remarks, RULE_10B5_1_PATTERNS)
    if filing.aff_10b5_one or match_10b5_1 is not None:
        if match_10b5_1 is not None:
            loc, snippet = match_10b5_1
            detail = f"Blanket filing-level 10b5-1 indicator detected in {loc} ('{snippet}')."
        else:
            detail = "Form 4 aff10b5One checkbox indicates Rule 10b5-1 trading plan."
        for summary in class_summaries:
            exclusions.append(
                make_exclusion(
                    reason=REASON_10B5_1,
                    detail=detail,
                    security_title=summary["security_title"],
                    tx_code="P",
                    amount_usd=summary["amount_usd"],
                )
            )
        return [], exclusions

    # Rule 3: Directed share / IPO allocation footnote -> exclude
    match_dsp = _match_patterns(filing.footnotes, filing.remarks, DIRECTED_SHARE_IPO_PATTERNS)
    if match_dsp is not None:
        loc, snippet = match_dsp
        detail = f"Directed share or IPO allocation indicator detected in {loc} ('{snippet}')."
        for summary in class_summaries:
            exclusions.append(
                make_exclusion(
                    reason=REASON_DIRECTED_SHARE_IPO,
                    detail=detail,
                    security_title=summary["security_title"],
                    tx_code="P",
                    amount_usd=summary["amount_usd"],
                )
            )
        return [], exclusions

    # Rule 4: Non-open-market purchase indicators -> exclude
    match_non_om = _match_patterns(filing.footnotes, filing.remarks, NON_OPEN_MARKET_PATTERNS)
    if match_non_om is not None:
        loc, snippet = match_non_om
        detail = f"Non-open-market purchase indicator detected in {loc} ('{snippet}')."
        for summary in class_summaries:
            exclusions.append(
                make_exclusion(
                    reason=REASON_NON_OPEN_MARKET,
                    detail=detail,
                    security_title=summary["security_title"],
                    tx_code="P",
                    amount_usd=summary["amount_usd"],
                )
            )
        return [], exclusions

    # Rule 5: Buy price > 30% above day high (when market range provided) -> exclude as suspicious
    surviving_candidates: List[VerifiedBuy] = []
    for summary in class_summaries:
        suspicious_detail: Optional[str] = None
        price_above_day_high = False

        for tx in summary["transactions"]:
            day_high = _lookup_day_high(market_ranges, filing.ticker, tx.transaction_date)
            if day_high is None and market_ranges is None and yahoo_client is not None:
                day_high = yahoo_client.get_day_high(filing.ticker, tx.transaction_date)
            if day_high is not None:
                tx_price = float(tx.price_per_share)
                if tx_price > day_high:
                    price_above_day_high = True
                if tx_price > day_high * MAX_PRICE_ABOVE_DAY_HIGH_RATIO + 1e-9:
                    pct_above = ((tx_price / day_high) - 1.0) * 100.0
                    suspicious_detail = (
                        f"Purchase price USD {tx_price:.4f} on {tx.transaction_date} is "
                        f"{pct_above:.1f}% above market day high USD {day_high:.4f} (>30% threshold)."
                    )
                    break

        if suspicious_detail is not None:
            exclusions.append(
                make_exclusion(
                    reason=REASON_PRICE_SUSPICIOUS,
                    detail=suspicious_detail,
                    security_title=summary["security_title"],
                    tx_code="P",
                    amount_usd=summary["amount_usd"],
                )
            )
            continue

        breakdown = compute_score(
            amount_usd=summary["amount_usd"],
            owner=owner,
            cluster_insider_count=1,
            transaction_count=len(summary["transactions"]),
            ownership_nature=summary["ownership_nature"],
            footnote_count=len(filing.footnotes),
            price_above_day_high=price_above_day_high,
        )

        surviving_candidates.append(
            VerifiedBuy(
                accession_number=filing.accession_number,
                filing_date=filing.filing_date,
                transaction_date=summary["transaction_date"],
                ticker=filing.ticker,
                issuer_cik=filing.issuer_cik,
                issuer_name=filing.issuer_name,
                insider_cik=owner.cik,
                insider_name=owner.name,
                insider_title=owner.officer_title,
                is_director=owner.is_director,
                is_officer=owner.is_officer,
                is_ten_percent_owner=owner.is_ten_percent_owner,
                security_title=summary["security_title"],
                transaction_code="P",
                shares=round(summary["shares"], 4),
                price_per_share=round(summary["price_per_share"], 4),
                amount_usd=round(summary["amount_usd"], 2),
                ownership_nature=summary["ownership_nature"],
                transaction_count=len(summary["transactions"]),
                cluster_insider_count=1,
                footnote_count=len(filing.footnotes),
                score=breakdown.total,
                score_purchase_size=breakdown.purchase_size,
                score_insider_seniority=breakdown.insider_seniority,
                score_cluster_buying=breakdown.cluster_buying,
                score_purchase_pattern=breakdown.purchase_pattern,
                score_voluntariness=breakdown.voluntariness,
                source_url=filing.source_url,
                verified_at=timestamp,
                price_above_day_high=price_above_day_high,
            )
        )

    if not surviving_candidates:
        return [], exclusions

    # Rule 6: Dual security classes never mixed; score conservative class
    if len(surviving_candidates) > 1:
        surviving_candidates.sort(
            key=lambda c: (c.score, c.amount_usd, c.security_title.lower())
        )
        conservative = surviving_candidates[0]
        for non_selected in surviving_candidates[1:]:
            exclusions.append(
                make_exclusion(
                    reason=REASON_DUAL_CLASS_NON_CONSERVATIVE,
                    detail=(
                        f"Dual security class filing: retained conservative class "
                        f"'{conservative.security_title}' (score={conservative.score}, "
                        f"amount_usd={conservative.amount_usd:,.2f}) without mixing classes."
                    ),
                    security_title=non_selected.security_title,
                    tx_code="P",
                    amount_usd=non_selected.amount_usd,
                )
            )
        return [conservative], exclusions

    return surviving_candidates, exclusions


def apply_cluster_scores(verified_buys: List[VerifiedBuy]) -> List[VerifiedBuy]:
    """Recompute cluster buying scores across all surviving verified buys by issuer."""
    insiders_by_issuer: Dict[str, set[str]] = defaultdict(set)
    for buy in verified_buys:
        issuer_key = buy.issuer_cik or buy.ticker
        insiders_by_issuer[issuer_key].add(buy.insider_cik or buy.insider_name)

    for buy in verified_buys:
        issuer_key = buy.issuer_cik or buy.ticker
        cluster_count = max(1, len(insiders_by_issuer[issuer_key]))
        buy.cluster_insider_count = cluster_count
        buy.score_cluster_buying = score_cluster_buying(cluster_count)
        buy.score = (
            buy.score_purchase_size
            + buy.score_insider_seniority
            + buy.score_cluster_buying
            + buy.score_purchase_pattern
            + buy.score_voluntariness
        )
    return verified_buys


# --- Resumable Checkpoint Persistence ---

def load_scan_state(state_path: Path, filing_date: str) -> Dict[str, Any]:
    if not state_path.exists():
        return {
            "filing_date": filing_date,
            "processed_accessions": [],
            "verified_buys": [],
            "exclusions": [],
        }
    with state_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("filing_date") != filing_date:
        raise ValueError(
            f"State file {state_path} belongs to {data.get('filing_date')}, not {filing_date}."
        )
    return data


def save_scan_state(state_path: Path, state: Mapping[str, Any]) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = state_path.with_suffix(state_path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
    os.replace(tmp_path, state_path)


def _verified_buy_to_dict(buy: VerifiedBuy) -> Dict[str, Any]:
    data = asdict(buy)
    data.pop("price_above_day_high", None)
    return data


def _verified_buy_from_dict(data: Mapping[str, Any]) -> VerifiedBuy:
    return VerifiedBuy(
        accession_number=str(data["accession_number"]),
        filing_date=str(data["filing_date"]),
        transaction_date=str(data["transaction_date"]),
        ticker=str(data["ticker"]),
        issuer_cik=str(data["issuer_cik"]),
        issuer_name=str(data["issuer_name"]),
        insider_cik=str(data["insider_cik"]),
        insider_name=str(data["insider_name"]),
        insider_title=data.get("insider_title"),
        is_director=bool(data["is_director"]),
        is_officer=bool(data["is_officer"]),
        is_ten_percent_owner=bool(data["is_ten_percent_owner"]),
        security_title=str(data["security_title"]),
        transaction_code=str(data["transaction_code"]),
        shares=float(data["shares"]),
        price_per_share=float(data["price_per_share"]),
        amount_usd=float(data["amount_usd"]),
        ownership_nature=str(data["ownership_nature"]),
        transaction_count=int(data["transaction_count"]),
        cluster_insider_count=int(data["cluster_insider_count"]),
        footnote_count=int(data["footnote_count"]),
        score=int(data["score"]),
        score_purchase_size=int(data["score_purchase_size"]),
        score_insider_seniority=int(data["score_insider_seniority"]),
        score_cluster_buying=int(data["score_cluster_buying"]),
        score_purchase_pattern=int(data["score_purchase_pattern"]),
        score_voluntariness=int(data["score_voluntariness"]),
        source_url=str(data["source_url"]),
        verified_at=str(data["verified_at"]),
    )


def _exclusion_from_dict(data: Mapping[str, Any]) -> Exclusion:
    return Exclusion(
        accession_number=str(data["accession_number"]),
        filing_date=str(data["filing_date"]),
        ticker=data.get("ticker"),
        issuer_cik=data.get("issuer_cik"),
        issuer_name=data.get("issuer_name"),
        insider_cik=data.get("insider_cik"),
        insider_name=data.get("insider_name"),
        security_title=data.get("security_title"),
        transaction_code=data.get("transaction_code"),
        amount_usd=float(data["amount_usd"]) if data.get("amount_usd") is not None else None,
        reason=str(data["reason"]),
        reason_detail=str(data["reason_detail"]),
        source_url=str(data["source_url"]),
        excluded_at=str(data["excluded_at"]),
    )


# --- D1 SQL & JSON Serialization ---

def sql_literal(value: Any) -> str:
    """Safely format a Python scalar as a SQLite literal for D1 SQL import."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite float cannot be serialized to SQL: {value!r}")
        return repr(value)
    text = str(value).replace("\x00", "")
    escaped = text.replace("'", "''")
    return f"'{escaped}'"


def render_d1_sql(
    verified_buys: Sequence[VerifiedBuy],
    exclusions: Sequence[Exclusion],
    filing_date: Optional[str] = None,
    filings_scanned: Optional[int] = None,
    scanned_at: Optional[str] = None,
    excluded_filings_count: Optional[int] = None,
    non_candidate_count: int = 0,
    skipped_count: int = 0,
) -> str:
    """Generate standalone D1-compatible INSERT OR REPLACE statements."""
    lines: List[str] = [
        "-- Generated by ingest/scan_form4.py for Cloudflare D1 import",
        f"-- {DISCLAIMER}",
        "",
    ]

    if filing_date is not None and filings_scanned is not None:
        ts = scanned_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        verified_filings = {b.accession_number for b in verified_buys}
        excl_filings = excluded_filings_count if excluded_filings_count is not None else len({e.accession_number for e in exclusions} - verified_filings)
        run_values = [
            filing_date,
            int(filings_scanned),
            len(verified_buys),
            len(exclusions),
            int(excl_filings),
            int(non_candidate_count),
            int(skipped_count),
            ts,
        ]
        rendered_run = ", ".join(sql_literal(v) for v in run_values)
        lines.append(
            "INSERT OR REPLACE INTO scan_runs ("
            "filing_date, filings_scanned, verified_count, excluded_count, "
            "excluded_filings_count, non_candidate_count, skipped_count, scanned_at"
            f") VALUES ({rendered_run});"
        )

    for buy in verified_buys:
        values = [
            buy.accession_number,
            buy.filing_date,
            buy.transaction_date,
            buy.ticker,
            buy.issuer_cik,
            buy.issuer_name,
            buy.insider_cik,
            buy.insider_name,
            buy.insider_title,
            buy.is_director,
            buy.is_officer,
            buy.is_ten_percent_owner,
            buy.security_title,
            buy.transaction_code,
            buy.shares,
            buy.price_per_share,
            buy.amount_usd,
            buy.ownership_nature,
            buy.transaction_count,
            buy.cluster_insider_count,
            buy.footnote_count,
            buy.score,
            buy.score_purchase_size,
            buy.score_insider_seniority,
            buy.score_cluster_buying,
            buy.score_purchase_pattern,
            buy.score_voluntariness,
            buy.source_url,
            buy.verified_at,
        ]
        rendered = ", ".join(sql_literal(v) for v in values)
        lines.append(
            "INSERT OR REPLACE INTO verified_buys ("
            "accession_number, filing_date, transaction_date, ticker, issuer_cik, issuer_name, "
            "insider_cik, insider_name, insider_title, is_director, is_officer, is_ten_percent_owner, "
            "security_title, transaction_code, shares, price_per_share, amount_usd, ownership_nature, "
            "transaction_count, cluster_insider_count, footnote_count, score, score_purchase_size, "
            "score_insider_seniority, score_cluster_buying, score_purchase_pattern, score_voluntariness, "
            "source_url, verified_at"
            f") VALUES ({rendered});"
        )

    for excl in exclusions:
        values = [
            excl.accession_number,
            excl.filing_date,
            excl.ticker,
            excl.issuer_cik,
            excl.issuer_name,
            excl.insider_cik,
            excl.insider_name,
            excl.security_title,
            excl.transaction_code,
            excl.amount_usd,
            excl.reason,
            excl.reason_detail,
            excl.source_url,
            excl.excluded_at,
        ]
        rendered = ", ".join(sql_literal(v) for v in values)
        lines.append(
            "INSERT OR REPLACE INTO exclusions ("
            "accession_number, filing_date, ticker, issuer_cik, issuer_name, "
            "insider_cik, insider_name, security_title, transaction_code, amount_usd, "
            "reason, reason_detail, source_url, excluded_at"
            f") VALUES ({rendered});"
        )

    return "\n".join(lines) + "\n"


def write_outputs(
    output_dir: Path,
    filing_date: str,
    verified_buys: Sequence[VerifiedBuy],
    exclusions: Sequence[Exclusion],
    total_filings: int,
    excluded_filings_count: int = 0,
    non_candidate_count: int = 0,
    skipped_count: int = 0,
) -> Tuple[Path, Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / f"form4_{filing_date}.json"
    sql_path = output_dir / f"form4_{filing_date}.sql"

    payload = {
        "filing_date": filing_date,
        "data_as_of": filing_date,
        "disclaimer": DISCLAIMER,
        "stats": {
            "total_filings_scanned": total_filings,
            "verified_count": len(verified_buys),
            "excluded_count": len(exclusions),
            "excluded_filings_count": excluded_filings_count,
            "non_candidate_count": non_candidate_count,
            "skipped_count": skipped_count,
        },
        "verified_buys": [_verified_buy_to_dict(b) for b in verified_buys],
        "exclusions": [asdict(e) for e in exclusions],
    }

    json_tmp = json_path.with_suffix(".json.tmp")
    with json_tmp.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    os.replace(json_tmp, json_path)

    scanned_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sql_tmp = sql_path.with_suffix(".sql.tmp")
    sql_tmp.write_text(
        render_d1_sql(
            verified_buys,
            exclusions,
            filing_date=filing_date,
            filings_scanned=total_filings,
            scanned_at=scanned_at,
            excluded_filings_count=excluded_filings_count,
            non_candidate_count=non_candidate_count,
            skipped_count=skipped_count,
        ),
        encoding="utf-8",
    )
    os.replace(sql_tmp, sql_path)

    return json_path, sql_path


def scan_date(
    filing_date: str,
    client: EdgarClient,
    output_dir: Path,
    state_path: Optional[Path] = None,
    market_ranges: Optional[Mapping[Any, Any]] = None,
    yahoo_client: Optional[YahooChartClient] = None,
    enable_yahoo_price_check: bool = True,
) -> Dict[str, Any]:
    """Run a complete, resumable scan for a single SEC filing date."""
    validate_iso_date(filing_date)
    resolved_state = state_path or (output_dir / "state" / f"{filing_date}.state.json")
    state = load_scan_state(resolved_state, filing_date)

    if market_ranges is None and yahoo_client is None and enable_yahoo_price_check:
        yahoo_client = YahooChartClient(
            cache_path=output_dir / "state" / "yahoo_chart_cache.json"
        )

    processed = set(state.get("processed_accessions", []))
    skipped_accessions = set(state.get("skipped_accessions", []))
    amended_pairs = set(tuple(pair) for pair in state.get("amended_pairs", []))
    verified_buys = [_verified_buy_from_dict(d) for d in state.get("verified_buys", [])]
    exclusions = [_exclusion_from_dict(d) for d in state.get("exclusions", [])]

    filings, total_hits = client.search_form4_filings(filing_date)

    for summary in filings:
        if summary.accession_number in processed:
            continue

        try:
            submission_txt = client.fetch_accession_txt(summary)
            xml_text = extract_form4_xml(submission_txt)
            parsed = parse_form4_xml(
                xml_text=xml_text,
                accession_number=summary.accession_number,
                filing_date=summary.filing_date,
                source_url=summary.source_url,
            )
            if parsed.form_type == "4/A":
                primary_owner = _select_primary_owner(parsed.owners)
                pair = (parsed.issuer_cik, primary_owner.cik)
                amended_pairs.add(pair)
                verified_buys = [
                    b for b in verified_buys
                    if (b.issuer_cik, b.insider_cik) != pair
                ]
                exclusions = [
                    e for e in exclusions
                    if (e.issuer_cik, e.insider_cik) != pair
                ]
            buys, excls = verify_form4_filing(
                parsed,
                market_ranges=market_ranges,
                yahoo_client=yahoo_client,
            )
            if parsed.form_type != "4/A":
                primary_owner = _select_primary_owner(parsed.owners)
                if (parsed.issuer_cik, primary_owner.cik) in amended_pairs:
                    buys = []
                    excls = []
            verified_buys.extend(buys)
            exclusions.extend(excls)
        except (ValueError, ET.ParseError) if requests is None else (ValueError, ET.ParseError, requests.RequestException):
            skipped_accessions.add(summary.accession_number)

        processed.add(summary.accession_number)

        save_scan_state(
            resolved_state,
            {
                "filing_date": filing_date,
                "processed_accessions": sorted(processed),
                "skipped_accessions": sorted(skipped_accessions),
                "amended_pairs": sorted([list(p) for p in amended_pairs]),
                "verified_buys": [_verified_buy_to_dict(b) for b in verified_buys],
                "exclusions": [asdict(e) for e in exclusions],
            },
        )

    apply_cluster_scores(verified_buys)
    verified_buys.sort(key=lambda b: (-b.score, -b.amount_usd, b.accession_number))

    verified_filings = {b.accession_number for b in verified_buys}
    excluded_filings = {e.accession_number for e in exclusions} - verified_filings
    excluded_filings_count = len(excluded_filings)
    skipped_count = len(skipped_accessions)
    non_candidate_count = max(
        0,
        len(filings) - len(verified_filings) - excluded_filings_count - skipped_count,
    )
    reconciles = (
        len(verified_filings) + excluded_filings_count + non_candidate_count + skipped_count
        == len(filings)
    )

    json_path, sql_path = write_outputs(
        output_dir=output_dir,
        filing_date=filing_date,
        verified_buys=verified_buys,
        exclusions=exclusions,
        total_filings=len(filings),
        excluded_filings_count=excluded_filings_count,
        non_candidate_count=non_candidate_count,
        skipped_count=skipped_count,
    )

    return {
        "filing_date": filing_date,
        "total_efts_hits": total_hits,
        "total_filings": len(filings),
        "verified_count": len(verified_buys),
        "excluded_count": len(exclusions),
        "excluded_filings_count": excluded_filings_count,
        "non_candidate_count": non_candidate_count,
        "skipped_count": skipped_count,
        "reconciles": reconciles,
        "json_path": str(json_path),
        "sql_path": str(sql_path),
        "state_path": str(resolved_state),
    }


def load_market_ranges(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if path is None:
        return None
    with path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError("Market ranges JSON must be an object.")
    return data


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Scan SEC EDGAR Form 4 filings for a filing date, apply footnote verification rules, "
            "score survivors, and emit JSON and SQL for Cloudflare D1 import."
        )
    )
    parser.add_argument("--date", required=True, help="Filing date in YYYY-MM-DD format.")
    parser.add_argument(
        "--user-agent",
        default=os.environ.get("SEC_USER_AGENT", ""),
        help="SEC EDGAR User-Agent header (or set SEC_USER_AGENT env var).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="Directory for generated JSON and D1 SQL files (default: output).",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="Optional checkpoint JSON path for resumable scans.",
    )
    parser.add_argument(
        "--market-ranges",
        type=Path,
        default=None,
        help="Optional JSON file mapping 'TICKER:YYYY-MM-DD' to {'high': float, 'low': float}.",
    )
    parser.add_argument(
        "--rate-limit",
        type=float,
        default=DEFAULT_SEC_RATE_LIMIT_RPS,
        help="Max requests per second to SEC EDGAR (must be <= 10.0, default: 8.0).",
    )
    parser.add_argument(
        "--no-yahoo-price-check",
        action="store_true",
        help="Disable Yahoo Finance Chart API daily-high lookup (Rule 5).",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    market_ranges = load_market_ranges(args.market_ranges)
    client = EdgarClient(
        user_agent=args.user_agent,
        rate_limit_rps=args.rate_limit,
    )
    result = scan_date(
        filing_date=args.date,
        client=client,
        output_dir=args.output_dir,
        state_path=args.state_file,
        market_ranges=market_ranges,
        enable_yahoo_price_check=not args.no_yahoo_price_check,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
