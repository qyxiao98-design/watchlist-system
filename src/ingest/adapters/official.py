"""T1 disclosure adapters plus the configured T2 issuer calendar adapter."""

from __future__ import annotations

import io
import html
import json
import re
import statistics
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping

import requests
import yaml
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.core.failure import FailureClass
from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.value import Tier, Value
from src.ingest.adapters.base import Adapter, SourceError, utc_now


def _date_value(
    event_date: date,
    source: str,
    tier: Tier,
    method: str,
    source_url: str,
) -> Value:
    return Value(
        float(event_date.strftime("%Y%m%d")), source, tier, event_date, utc_now(),
        method, unit="YYYYMMDD", source_url=source_url,
    )


class SecEdgarAdapter(Adapter):
    """Read filing/report dates from official SEC submissions JSON."""

    def __init__(
        self,
        rate_limit: dict[str, Any],
        *,
        contact_email: str = "research@example.com",
        **kwargs: Any,
    ) -> None:
        super().__init__("sec_edgar", Tier.T1, rate_limit, **kwargs)
        self.headers = {
            "User-Agent": f"watchlist-system/1.0 {contact_email}",
            "Accept-Encoding": "gzip, deflate",
        }
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self._ticker_map: dict[str, str] | None = None
        self._submissions_cache: dict[str, dict[str, Any]] = {}
        self._companyfacts_cache: dict[str, dict[str, Any]] = {}
        self._earnings_cache: dict[str, list[CalendarDateFact]] = {}

    def _cik(self, symbol: str) -> str:
        if self._ticker_map is None:
            url = "https://www.sec.gov/files/company_tickers.json"
            response = self.session.get(url, timeout=20)
            response.raise_for_status()
            self._ticker_map = {
                str(item["ticker"]).upper(): str(item["cik_str"]).zfill(10)
                for item in response.json().values()
            }
        cik = self._ticker_map.get(symbol.upper())
        if not cik:
            raise SourceError("symbol not present in SEC ticker map", FailureClass.SYMBOL_INVALID)
        return cik

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        if field in {
            "net_income", "revenue", "equity", "equity_begin", "shares",
            "operating_cash_flow", "capital_expenditure",
        }:
            return self._company_fact(symbol, field)
        if field not in {"disclosure_date", "actual_disclosure_date"}:
            raise SourceError(f"unsupported SEC field: {field}", FailureClass.DATA_UNAVAILABLE)
        if kwargs.get("earnings_related"):
            return self.earnings_disclosures(symbol, limit=1)[0].to_actual_value()
        cik = self._cik(symbol)
        recent = self._submissions(symbol).get("filings", {}).get("recent", {})
        report_period = kwargs.get("report_period")
        candidates = []
        for form, filing_date, report_date, accession, document in zip(
            recent.get("form", []), recent.get("filingDate", []),
            recent.get("reportDate", []), recent.get("accessionNumber", []),
            recent.get("primaryDocument", []),
        ):
            if form not in {"10-K", "10-Q", "20-F", "40-F"}:
                continue
            if report_period and report_date != str(report_period):
                continue
            filing = date.fromisoformat(filing_date)
            archive_accession = accession.replace("-", "")
            filing_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{archive_accession}/{document}"
            candidates.append((filing, filing_url))
        if not candidates:
            raise SourceError("no matching SEC periodic filing", FailureClass.DATA_UNAVAILABLE)
        filing, filing_url = max(candidates)
        return _date_value(filing, self.source_id, self.tier, "disclosure.actual.v1", filing_url)

    def _submissions(self, symbol: str) -> dict[str, Any]:
        if symbol not in self._submissions_cache:
            cik = self._cik(symbol)
            url = f"https://data.sec.gov/submissions/CIK{cik}.json"
            response = self.session.get(url, timeout=20)
            response.raise_for_status()
            self._submissions_cache[symbol] = response.json()
        return self._submissions_cache[symbol]

    def earnings_disclosures(self, symbol: str, *, limit: int = 4) -> list[CalendarDateFact]:
        """Return SEC-filed earnings disclosures, not generic 6-K/8-K traffic."""

        if symbol in self._earnings_cache and len(self._earnings_cache[symbol]) >= limit:
            return self._earnings_cache[symbol][:limit]
        cik = self._cik(symbol)
        recent = self._submissions(symbol).get("filings", {}).get("recent", {})
        row_count = len(recent.get("form", []))
        found: list[CalendarDateFact] = []
        seen_dates: set[date] = set()
        for index in range(row_count):
            form = str(recent["form"][index])
            if form not in {"6-K", "8-K"}:
                continue
            filing_date = date.fromisoformat(str(recent["filingDate"][index]))
            report_text = str(recent.get("reportDate", [""] * row_count)[index] or "")
            report_date = date.fromisoformat(report_text) if report_text else None
            document = str(recent.get("primaryDocument", [""] * row_count)[index] or "")
            items = str(recent.get("items", [""] * row_count)[index] or "")
            filing_size = int(recent.get("size", [0] * row_count)[index] or 0)
            accession = str(recent["accessionNumber"][index])
            archive_accession = accession.replace("-", "")
            source_url = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{archive_accession}/{document}"
            earnings_related = form == "8-K" and "2.02" in items
            if form == "6-K" and not earnings_related:
                earnings_related = self._looks_like_earnings_filing(
                    symbol, document, filing_date, report_date, source_url, filing_size
                )
            if not earnings_related:
                continue
            if filing_date in seen_dates:
                continue
            seen_dates.add(filing_date)
            found.append(CalendarDateFact(
                filing_date, CalendarDateType.ACTUAL, self.source_id, self.tier,
                utc_now(), "disclosure.earnings.sec_6k_8k.v1", source_url=source_url,
            ))
            if len(found) >= max(limit * 2, 10):
                break
        if not found:
            raise SourceError("no earnings-related SEC 6-K/8-K filing", FailureClass.DATA_UNAVAILABLE)
        chronological = sorted(found, key=lambda item: item.event_date)
        clusters: list[list[CalendarDateFact]] = []
        for item in chronological:
            if not clusters or (item.event_date - clusters[-1][-1].event_date).days > 14:
                clusters.append([item])
            else:
                clusters[-1].append(item)
        normalized = [min(cluster, key=lambda item: item.event_date) for cluster in clusters]
        normalized.sort(key=lambda item: item.event_date, reverse=True)
        if symbol == "IBN" and normalized:
            quarterly = [normalized[0]]
            for item in normalized[1:]:
                gap = (quarterly[-1].event_date - item.event_date).days
                if 60 <= gap <= 130:
                    quarterly.append(item)
                if len(quarterly) >= limit:
                    break
            normalized = quarterly
        self._earnings_cache[symbol] = normalized
        return normalized[:limit]

    def estimate_next_earnings(self, symbol: str, *, today: date | None = None) -> CalendarDateFact:
        today = today or date.today()
        actuals = sorted({item.event_date for item in self.earnings_disclosures(symbol, limit=5)})
        if len(actuals) < 3:
            raise SourceError("fewer than three SEC earnings disclosures for estimate", FailureClass.DATA_UNAVAILABLE)
        intervals = [(right - left).days for left, right in zip(actuals, actuals[1:])]
        raw_cadence = int(statistics.median(intervals))
        cadence = raw_cadence if 70 <= raw_cadence <= 120 else 91
        estimate = actuals[-1] + timedelta(days=cadence)
        while estimate <= today:
            estimate += timedelta(days=cadence)
        rationale = (
            f"依据最近{len(actuals)}次 SEC 6-K/8-K 业绩披露节奏；"
            f"历史中位间隔 {raw_cadence} 天；用于提醒的标准化间隔 {cadence} 天；"
            f"仅作提醒，不进入评分或估值计算"
        )
        return CalendarDateFact(
            estimate, CalendarDateType.ESTIMATED, "sec_edgar_history", Tier.T1,
            utc_now(), "calendar.estimated.sec_cadence.v1",
            source_url=self.earnings_disclosures(symbol, limit=1)[0].source_url,
            rationale=rationale,
        )

    def _looks_like_earnings_filing(
        self,
        symbol: str,
        document: str,
        filing_date: date,
        report_date: date | None,
        source_url: str,
        filing_size: int,
    ) -> bool:
        filename = document.lower()
        if re.search(
            r"dividend|voting|info.?circ|ncib|budget|swap|tender|agm|articles|"
            r"agreement|presentation|offering|repurchase|buyback|acquisition|board.?meeting|audiocall",
            filename,
        ):
            return False
        if "arxmaster" in filename:
            return False
        if symbol == "IBN":
            return filing_size >= 500_000
        if re.search(r"earn|quarter|q[1-4]|financial.?result|results|half.?year", filename):
            return True
        if report_date and report_date != filing_date and report_date.month in {3, 6, 9, 12} and report_date.day >= 25:
            return True
        if filing_size and filing_size < 30_000:
            return False
        directory_url = source_url.rsplit("/", 1)[0]
        index_response = self.session.get(f"{directory_url}/index.json", timeout=12)
        index_response.raise_for_status()
        items = index_response.json().get("directory", {}).get("item", [])
        candidates = [
            str(item.get("name")) for item in items
            if str(item.get("name", "")).lower().endswith((".htm", ".html"))
            and not str(item.get("name", "")).lower().endswith(("-index.html", "-index-headers.html"))
        ]
        preferred = [name for name in candidates if re.search(r"ex(?:hibit)?99|press|earn|result", name, re.I)]
        candidates = preferred or candidates[:3]
        text_parts = []
        for name in candidates[:4]:
            response = self.session.get(f"{directory_url}/{name}", timeout=12)
            response.raise_for_status()
            text_parts.append(re.sub(r"<[^>]+>", " ", response.text[:2_000_000]))
        text = re.sub(r"\s+", " ", " ".join(text_parts)).lower()[:8_000]
        lead = text[:2_500]
        exclusion_zone = lead[:1_200]
        if re.search(
            r"date of board meeting|to report.{0,120}financial results|"
            r"will (release|report).{0,120}financial results|"
            r"subsidiary.{0,220}(announces|preliminary)|"
            r"announces.{0,100}business highlights|annual report",
            exclusion_zone,
        ):
            return False
        if symbol == "PONY" and filing_size < 800_000 and re.search(
            r"pony ai inc\..{0,500}(quarter|revenues|financial results)", lead
        ):
            return True
        return bool(re.search(
            r"(reports|announces|released).{0,300}(unaudited )?(financial results|quarterly results)|"
            r"(quarterly report|interim report).{0,240}(period|quarter|six months|ended)",
            lead,
        ))

    def _company_fact(self, symbol: str, field: str) -> Value:
        cik = self._cik(symbol)
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
        if symbol not in self._companyfacts_cache:
            response = self.session.get(url, timeout=30)
            response.raise_for_status()
            self._companyfacts_cache[symbol] = response.json()
        facts = self._companyfacts_cache[symbol].get("facts", {})
        candidates = {
            "net_income": (("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss")),
            "revenue": (("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"), ("us-gaap", "Revenues"), ("us-gaap", "SalesRevenueNet")),
            "equity": (("us-gaap", "StockholdersEquity"), ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
            "equity_begin": (("us-gaap", "StockholdersEquity"), ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
            "shares": (("dei", "EntityCommonStockSharesOutstanding"), ("us-gaap", "CommonStockSharesOutstanding")),
            "operating_cash_flow": (("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),),
            "capital_expenditure": (("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),),
        }[field]
        entries = None
        for taxonomy, concept in candidates:
            fact = facts.get(taxonomy, {}).get(concept)
            if fact:
                unit_entries = fact.get("units", {})
                preferred = "shares" if field == "shares" else "USD"
                selected_unit = preferred if preferred in unit_entries else next(iter(unit_entries), None)
                entries = unit_entries.get(selected_unit) if selected_unit else None
                if entries:
                    break
        if not entries:
            raise SourceError(f"SEC companyfacts missing {field}", FailureClass.DATA_UNAVAILABLE)
        periodic = [
            item for item in entries
            if item.get("form") in {"10-K", "10-Q", "20-F", "40-F"}
            and item.get("end") and item.get("filed") and item.get("val") is not None
        ]
        if not periodic:
            raise SourceError(f"SEC companyfacts has no periodic {field}", FailureClass.DATA_UNAVAILABLE)
        if field in {"net_income", "revenue", "operating_cash_flow", "capital_expenditure"}:
            item, value, component_accessions = _assemble_sec_ttm(periodic)
        elif field == "equity_begin":
            _, item = _corresponding_equity_entries(periodic)
            value = float(item["val"])
            component_accessions = [str(item.get("accn", ""))]
        else:
            item = max(periodic, key=lambda value: (value["filed"], value["end"]))
            value = float(item["val"])
            component_accessions = [str(item.get("accn", ""))]
        accession = str(item.get("accn", "")).replace("-", "")
        source_url = (
            f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession}/"
            if accession else url
        )
        return Value(
            value, self.source_id, self.tier, date.fromisoformat(item["end"]),
            utc_now(), (
                f"financial.{field}.ttm_assembled.v1:"
                + ",".join(component_accessions)
                if field in {"net_income", "revenue", "operating_cash_flow", "capital_expenditure"}
                else f"financial.{field}.reported.v1"
            ),
            currency=(None if field == "shares" else selected_unit if len(str(selected_unit)) == 3 else None),
            unit="shares" if field == "shares" else str(selected_unit), source_url=source_url,
        )


def _corresponding_equity_entries(
    entries: list[dict[str, Any]], *, tolerance_days: int = 45,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return end and one-year-prior equity facts from reported fiscal dates."""

    if not entries:
        raise SourceError("SEC companyfacts has no equity facts", FailureClass.DATA_UNAVAILABLE)
    by_end: dict[str, dict[str, Any]] = {}
    for item in entries:
        end = str(item["end"])
        prior = by_end.get(end)
        if prior is None or str(item["filed"]) > str(prior["filed"]):
            by_end[end] = item
    ending = max(by_end.values(), key=lambda item: (item["end"], item["filed"]))
    ending_date = date.fromisoformat(str(ending["end"]))
    try:
        target = ending_date.replace(year=ending_date.year - 1)
    except ValueError:
        target = ending_date.replace(year=ending_date.year - 1, day=28)
    candidates = [
        item for item in by_end.values()
        if date.fromisoformat(str(item["end"])) < ending_date
        and abs((date.fromisoformat(str(item["end"])) - target).days) <= tolerance_days
    ]
    if not candidates:
        raise SourceError(
            "SEC companyfacts lacks corresponding beginning equity",
            FailureClass.DATA_UNAVAILABLE,
        )
    beginning = min(
        candidates,
        key=lambda item: (
            abs((date.fromisoformat(str(item["end"])) - target).days),
            -date.fromisoformat(str(item["filed"])).toordinal(),
        ),
    )
    return ending, beginning


def _assemble_sec_ttm(entries: list[dict[str, Any]]) -> tuple[dict[str, Any], float, list[str]]:
    """Assemble TTM from the latest annual filing plus current and prior comparable YTD facts."""

    annuals = [
        item for item in entries
        if item.get("form") == "10-K" and item.get("fp") == "FY"
        and item.get("start") and (date.fromisoformat(item["end"]) - date.fromisoformat(item["start"])).days >= 300
    ]
    quarters = [
        item for item in entries
        if item.get("form") == "10-Q" and item.get("fp") in {"Q1", "Q2", "Q3"} and item.get("start")
    ]
    if not annuals:
        raise SourceError("SEC companyfacts has no annual net income fact", FailureClass.DATA_UNAVAILABLE)
    latest_annual = max(annuals, key=lambda item: (item["filed"], item["end"]))
    if not quarters or max(item["filed"] for item in quarters) <= latest_annual["filed"]:
        return latest_annual, float(latest_annual["val"]), [str(latest_annual.get("accn", ""))]

    latest_accession = max(quarters, key=lambda item: (item["filed"], item["end"]))["accn"]
    filing_entries = [item for item in quarters if item.get("accn") == latest_accession]
    latest_end = max(date.fromisoformat(item["end"]) for item in filing_entries)
    current_candidates = [item for item in filing_entries if date.fromisoformat(item["end"]) == latest_end]
    current_ytd = max(
        current_candidates,
        key=lambda item: (date.fromisoformat(item["end"]) - date.fromisoformat(item["start"])).days,
    )
    current_days = (date.fromisoformat(current_ytd["end"]) - date.fromisoformat(current_ytd["start"])).days
    prior_candidates = [
        item for item in filing_entries
        if date.fromisoformat(item["end"]) < latest_end
        and abs((date.fromisoformat(item["end"]) - date.fromisoformat(item["start"])).days - current_days) <= 20
    ]
    if not prior_candidates:
        raise SourceError("SEC companyfacts lacks comparable prior YTD net income", FailureClass.DATA_UNAVAILABLE)
    prior_ytd = max(prior_candidates, key=lambda item: item["end"])
    eligible_annuals = [item for item in annuals if item["filed"] < current_ytd["filed"]]
    if not eligible_annuals:
        raise SourceError("SEC companyfacts lacks prior annual net income", FailureClass.DATA_UNAVAILABLE)
    latest_annual = max(eligible_annuals, key=lambda item: (item["filed"], item["end"]))
    value = float(latest_annual["val"]) + float(current_ytd["val"]) - float(prior_ytd["val"])
    return current_ytd, value, [
        str(latest_annual.get("accn", "")),
        str(current_ytd.get("accn", "")),
        str(prior_ytd.get("accn", "")),
    ]


class HkexNewsAdapter(Adapter):
    """Query official HKEX title-search endpoints and retain announcement URLs."""

    PREFIX_URL = "https://www1.hkexnews.hk/search/prefix.do"
    SEARCH_URL = "https://www1.hkexnews.hk/search/titleSearchServlet.do"

    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("hkexnews", Tier.T1, rate_limit, **kwargs)
        self.headers = {"User-Agent": "Mozilla/5.0 watchlist-system/1.0"}
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=3, connect=3, read=3, backoff_factor=0.5,
            status_forcelist=(429, 500, 502, 503, 504),
        )))
        self._stock_id_cache: dict[str, int] = {}
        self.last_notice: dict[str, dict[str, Any]] = {}

    def _stock_id(self, symbol: str) -> int:
        if symbol in self._stock_id_cache:
            return self._stock_id_cache[symbol]
        code = symbol.split(".")[0].zfill(5)
        response = self.session.get(
            self.PREFIX_URL,
            params={"callback": "callback", "lang": "EN", "type": "A", "name": code[-4:], "market": "SEHK"},
            headers=self.headers, timeout=20,
        )
        response.raise_for_status()
        text = response.text
        payload_start, payload_end = text.find("{"), text.rfind("}")
        if payload_start < 0 or payload_end < payload_start:
            raise SourceError("invalid HKEX prefix response", FailureClass.DATA_UNAVAILABLE)
        items = json.loads(text[payload_start:payload_end + 1]).get("stockInfo", [])
        match = next((item for item in items if int(item["code"]) == int(code)), None)
        if match is None:
            raise SourceError("HKEX stock code not found", FailureClass.SYMBOL_INVALID)
        stock_id = int(match["stockId"])
        self._stock_id_cache[symbol] = stock_id
        return stock_id

    def _search(self, symbol: str, title: str, from_date: date, to_date: date) -> list[dict[str, Any]]:
        response = self.session.get(
            self.SEARCH_URL,
            params={
                "sortDir": "0", "sortByOptions": "DateTime", "category": "0",
                "market": "SEHK", "stockId": self._stock_id(symbol), "documentType": "-1",
                "fromDate": from_date.strftime("%Y%m%d"), "toDate": to_date.strftime("%Y%m%d"),
                "title": title, "searchType": "1", "t1code": "-2", "t2Gcode": "-2",
                "t2code": "-2", "rowRange": "100", "lang": "E",
            },
            headers=self.headers, timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        result = payload.get("result", "[]")
        return json.loads(result) if isinstance(result, str) else result

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        today = kwargs.get("today", date.today())
        if field in {"next_earnings_date", "earnings_calendar"}:
            captured = self.capture_board_notice(symbol, today=today)
            if captured and captured.get("event_date"):
                return _date_value(captured["event_date"], self.source_id, self.tier, "calendar.board_meeting.v1", captured["source_url"])
            raise SourceError("no future board-meeting date in official notices", FailureClass.DATA_UNAVAILABLE)
        if field in {"disclosure_date", "actual_disclosure_date"}:
            notices = self.actual_results_notices(symbol, today=today)
            if not notices:
                raise SourceError("no HKEX results announcement", FailureClass.DATA_UNAVAILABLE)
            notice = notices[0]
            event_date = _parse_hkex_timestamp(str(notice["DATE_TIME"]))
            source_url = "https://www1.hkexnews.hk" + notice["FILE_LINK"]
            return _date_value(event_date, self.source_id, self.tier, "disclosure.actual.v1", source_url)
        raise SourceError(f"unsupported HKEX field: {field}", FailureClass.DATA_UNAVAILABLE)

    def actual_results_notices(self, symbol: str, *, today: date | None = None) -> list[dict[str, Any]]:
        """Return financial results only, excluding AGM/EGM and briefing-result false positives."""

        today = today or date.today()
        by_link: dict[str, dict[str, Any]] = {}
        for query in ("RESULTS", "FIRST QUARTER", "THIRD QUARTER"):
            for notice in self._search(symbol, query, today - timedelta(days=900), today) or []:
                title = html.unescape(str(notice.get("LONG_TEXT", ""))).lower()
                if any(value in title for value in (
                    "results of agm", "results of egm", "results of sgm", "allotment results",
                )):
                    continue
                if not any(value in title for value in (
                    "final results", "interim results", "quarterly results",
                )):
                    continue
                by_link[str(notice.get("FILE_LINK"))] = notice
        return sorted(
            by_link.values(),
            key=lambda item: _parse_hkex_datetime(str(item["DATE_TIME"])),
            reverse=True,
        )

    def capture_board_notice(self, symbol: str, *, today: date | None = None) -> dict[str, Any] | None:
        """Capture the notice independently from whether its attachment is parseable."""

        today = today or date.today()
        notices = self._search(symbol, "BOARD MEETING", today - timedelta(days=180), today)
        for notice in notices:
            source_url = "https://www1.hkexnews.hk" + notice["FILE_LINK"]
            published_at = _parse_hkex_datetime(str(notice["DATE_TIME"]))
            captured = {
                "symbol": symbol,
                "source_url": source_url,
                "published_at": published_at,
                "file_type": notice.get("FILE_TYPE"),
                "event_date": None,
                "parse_status": "DATA_UNAVAILABLE",
            }
            try:
                event_date = self._extract_board_date(source_url, today)
            except SourceError as exc:
                captured["error"] = str(exc)
                if (today - published_at.date()).days <= 14:
                    self.last_notice[symbol] = captured
                    return captured
                continue
            if event_date and event_date >= today:
                captured["event_date"] = event_date
                captured["parse_status"] = "PARSED"
                self.last_notice[symbol] = captured
                return captured
        return None

    def _extract_board_date(self, url: str, reference: date) -> date | None:
        if not url.lower().endswith(".pdf"):
            raise SourceError(
                f"unsupported HKEX board attachment type; URL retained: {url}",
                FailureClass.DATA_UNAVAILABLE,
            )
        response = self.session.get(url, headers=self.headers, timeout=30)
        response.raise_for_status()
        try:
            from pypdf import PdfReader

            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(response.content)).pages[:5])
        except Exception as exc:
            raise SourceError(f"could not parse HKEX PDF: {exc}", FailureClass.DATA_UNAVAILABLE) from exc
        patterns = [
            r"(?:on|held on)\s+(?:[A-Za-z]+,?\s+)?(\d{1,2}\s+[A-Za-z]+\s+20\d{2})",
            r"(?:on|held on)\s+(?:[A-Za-z]+,?\s+)?([A-Za-z]+\s+\d{1,2},?\s+20\d{2})",
        ]
        for pattern in patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                for fmt in ("%d %B %Y", "%B %d, %Y", "%B %d %Y"):
                    try:
                        return datetime.strptime(match.group(1), fmt).date()
                    except ValueError:
                        continue
        return None


class CninfoAdapter(Adapter):
    """Production wrapper around AkShare's official-CNInfo disclosure schedule."""

    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("cninfo", Tier.T1, rate_limit, **kwargs)
        self._schedule_cache: dict[str, Any] = {}

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        if field not in {"next_earnings_date", "earnings_calendar", "disclosure_date", "actual_disclosure_date"}:
            raise SourceError(f"unsupported CNInfo field: {field}", FailureClass.DATA_UNAVAILABLE)
        import akshare as ak

        period = kwargs.get("period") or f"{date.today().year}半年报"
        if period not in self._schedule_cache:
            self._schedule_cache[period] = ak.stock_report_disclosure(market="沪深京", period=period)
        frame = self._schedule_cache[period]
        match = frame[frame["股票代码"].astype(str).str.zfill(6) == symbol[:6]].head(1)
        if match.empty:
            raise SourceError("symbol absent from CNInfo schedule", FailureClass.DATA_UNAVAILABLE)
        row = match.iloc[0]
        columns = (
            ("实际披露", "实际披露日期")
            if field in {"disclosure_date", "actual_disclosure_date"}
            else ("三次变更", "二次变更", "初次变更", "首次预约")
        )
        raw = next((row[column] for column in columns if column in row and str(row[column]) not in {"nan", "NaT", "None"}), None)
        if raw is None:
            raise SourceError("requested CNInfo date is empty", FailureClass.DATA_UNAVAILABLE)
        event_date = _coerce_date(raw)
        url = "https://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice"
        method = "disclosure.actual.v1" if field in {"disclosure_date", "actual_disclosure_date"} else "calendar.scheduled.v1"
        return _date_value(event_date, self.source_id, self.tier, method, url)


class CompanyIRAdapter(Adapter):
    """Configuration-driven T2 calendar reader for foreign issuers and ADRs."""

    def __init__(
        self,
        rate_limit: dict[str, Any],
        *,
        source_id: str = "company_ir",
        config_path: Path | str = Path("config/foreign_issuer_ir.yaml"),
        **kwargs: Any,
    ) -> None:
        super().__init__(source_id, Tier.T2, rate_limit, **kwargs)
        self.config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        if field not in {"next_earnings_date", "earnings_calendar", "disclosure_date", "actual_disclosure_date", "eps_actual_vs_estimate"}:
            raise SourceError(f"unsupported company IR field: {field}", FailureClass.DATA_UNAVAILABLE)
        issuer = self.config.get("issuers", {}).get(symbol)
        if issuer is None:
            raise SourceError("issuer does not have a configured IR calendar", FailureClass.NOT_TESTED)
        url = issuer["ir_calendar_url"]
        response = requests.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 watchlist-system/1.0"},
            timeout=kwargs.get("timeout", 30),
        )
        response.raise_for_status()
        text = re.sub(r"<[^>]+>", " ", response.text)
        dates = _dates_in_text(text)
        today = kwargs.get("today", date.today())
        if field in {"next_earnings_date", "earnings_calendar"}:
            dates = [item for item in dates if item >= today]
            if not dates:
                raise SourceError("no future dated IR event parsed", FailureClass.DATA_UNAVAILABLE)
            event_date = min(dates)
            method = "calendar.company_ir.v1"
        else:
            dates = [item for item in dates if item <= today]
            if not dates:
                raise SourceError("no historical IR disclosure parsed", FailureClass.DATA_UNAVAILABLE)
            event_date = max(dates)
            method = "disclosure.company_ir.v1"
        return _date_value(event_date, self.source_id, self.tier, method, response.url)


def _parse_hkex_timestamp(value: str) -> date:
    for fmt in ("%d/%m/%Y %H:%M", "%Y/%m/%d %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            continue
    raise ValueError(f"unsupported HKEX timestamp: {value}")


def _parse_hkex_datetime(value: str) -> datetime:
    from zoneinfo import ZoneInfo

    for fmt in ("%d/%m/%Y %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt).replace(tzinfo=ZoneInfo("Asia/Hong_Kong"))
        except ValueError:
            continue
    return datetime.combine(_parse_hkex_timestamp(value), datetime.min.time(), tzinfo=ZoneInfo("Asia/Hong_Kong"))


def _coerce_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip().replace("/", "-")
    return datetime.fromisoformat(text[:10]).date()


def _dates_in_text(text: str) -> list[date]:
    found: set[date] = set()
    for match in re.findall(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", text):
        try:
            found.add(date(int(match[0]), int(match[1]), int(match[2])))
        except ValueError:
            pass
    months = "January|February|March|April|May|June|July|August|September|October|November|December"
    for value in re.findall(rf"\b(?:{months})\s+\d{{1,2}},?\s+20\d{{2}}\b", text, flags=re.IGNORECASE):
        for fmt in ("%B %d, %Y", "%B %d %Y"):
            try:
                found.add(datetime.strptime(value, fmt).date())
                break
            except ValueError:
                continue
    return sorted(found)
