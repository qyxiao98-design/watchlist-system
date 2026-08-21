"""Incremental, zero-cost backfill for AUG-only stocks."""

from __future__ import annotations

import random
import time
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd
import requests

from src.core.value import Tier, Value
from src.ingest.adapters.market import enforce_yahoo_boundary
from src.ingest.router import Router
from src.ingest.universe import UniverseRecord


YAHOO_STATEMENT_FIELDS = {
    "income_statement": (
        "TotalRevenue", "CostOfRevenue", "GrossProfit", "OperatingExpense",
        "OperatingIncome", "PretaxIncome", "TaxProvision", "NetIncome",
        "NetIncomeCommonStockholders", "DilutedEPS", "DilutedAverageShares",
    ),
    "balance_sheet": (
        "CashCashEquivalentsAndShortTermInvestments", "AccountsReceivable",
        "Inventory", "CurrentAssets", "TotalAssets", "AccountsPayable",
        "CurrentLiabilities", "LongTermDebt", "TotalDebt", "TotalLiabilitiesNetMinorityInterest",
        "StockholdersEquity", "CommonStockEquity", "OrdinarySharesNumber", "ShareIssued",
    ),
    "cash_flow": (
        "OperatingCashFlow", "CapitalExpenditure", "FreeCashFlow",
        "InvestingCashFlow", "FinancingCashFlow", "RepurchaseOfCapitalStock",
        "IssuanceOfCapitalStock", "CashDividendsPaid", "EndCashPosition",
    ),
}

GLOBAL_COMPONENT_FIELDS = (
    "trailingNetIncomeCommonStockholders", "trailingNetIncome", "trailingTotalRevenue",
    "quarterlyStockholdersEquity", "quarterlyCommonStockEquity",
    "annualStockholdersEquity", "annualCommonStockEquity",
    "quarterlyOrdinarySharesNumber", "quarterlyShareIssued",
    "annualOrdinarySharesNumber", "annualShareIssued",
)


@dataclass(frozen=True, slots=True)
class BackfillCoverage:
    ticker: str
    market: str
    price_history: bool
    income_statement: bool
    balance_sheet: bool
    cash_flow: bool
    share_series: bool
    selfbuilt_valuation: bool
    disclosure_date: bool
    financial_statement_tier: str | None
    financial_statement_scope: str | None
    failure_class: str | None
    error: str | None


def select_aug_only(records: Iterable[UniverseRecord]) -> list[UniverseRecord]:
    """Select only new AUG stocks; existing SHEN/WU names can never be refetched here."""

    return sorted(
        (
            item for item in records
            if item.asset_type == "STOCK" and item.watchers == ("AUG",)
        ),
        key=lambda item: (item.market, item.symbol),
    )


class IncrementalAugCollector:
    def __init__(self, output_dir: Path | str, *, minimum_interval: float = 1.0) -> None:
        self.output_dir = Path(output_dir)
        self.minimum_interval = minimum_interval
        self.last_request = 0.0
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "watchlist-system/1.0"})
        self.router = Router()
        self._fx_cache: dict[tuple[str, str], float] = {}

    def _wait(self) -> None:
        delay = self.minimum_interval - (time.monotonic() - self.last_request)
        if delay > 0:
            time.sleep(delay + random.uniform(0.05, 0.25))
        self.last_request = time.monotonic()

    def _get(self, url: str, *, params: dict[str, Any], timeout: int = 45) -> requests.Response:
        enforce_yahoo_boundary(url)
        self._wait()
        response = self.session.get(url, params=params, timeout=timeout)
        response.raise_for_status()
        return response

    def _yahoo_history(self, symbol: str) -> tuple[pd.DataFrame, str | None]:
        period2 = int(datetime.now(timezone.utc).timestamp()) + 86400
        period1 = period2 - int(10 * 365.25 * 86400)
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        response = self._get(url, params={
            "period1": period1, "period2": period2, "interval": "1d",
            "events": "div,splits", "includeAdjustedClose": "true",
        })
        result = response.json()["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        stamps = result.get("timestamp", [])
        adjusted = (result["indicators"].get("adjclose") or [{}])[0].get("adjclose")
        frame = pd.DataFrame({
            "date": pd.to_datetime(stamps, unit="s", utc=True).tz_convert(None).normalize(),
            "open_raw": quote.get("open"), "high_raw": quote.get("high"),
            "low_raw": quote.get("low"), "close_raw": quote.get("close"),
            "volume_raw": quote.get("volume"),
        })
        ratio = (
            pd.Series(adjusted, dtype="float64") / pd.to_numeric(frame["close_raw"], errors="coerce")
            if adjusted is not None else pd.Series(1.0, index=frame.index)
        )
        for field in ("open", "high", "low", "close"):
            frame[f"{field}_qfq"] = pd.to_numeric(frame[f"{field}_raw"], errors="coerce") * ratio
        frame["volume_qfq"] = frame["volume_raw"]
        frame["source"] = "Yahoo chart"
        return frame, result.get("meta", {}).get("currency")

    def _cn_history(self, symbol: str) -> tuple[pd.DataFrame, str | None]:
        import akshare as ak

        code = ("sh" if symbol.endswith(".SH") else "sz") + symbol[:6]
        start = (date.today() - timedelta(days=3653)).strftime("%Y%m%d")
        end = date.today().strftime("%Y%m%d")
        self._wait()
        raw = ak.stock_zh_a_daily(symbol=code, start_date=start, end_date=end, adjust="")
        self._wait()
        adjusted = ak.stock_zh_a_daily(symbol=code, start_date=start, end_date=end, adjust="qfq")
        raw = raw.rename(columns={
            "date": "date", "open": "open_raw", "high": "high_raw", "low": "low_raw",
            "close": "close_raw", "volume": "volume_raw", "amount": "amount_raw",
        })
        adjusted = adjusted.rename(columns={
            "date": "date", "open": "open_qfq", "high": "high_qfq", "low": "low_qfq",
            "close": "close_qfq", "volume": "volume_qfq", "amount": "amount_qfq",
        })
        fields = [item for item in adjusted if item == "date" or item.endswith("_qfq")]
        frame = raw.merge(adjusted[fields], on="date", how="left")
        frame["date"] = pd.to_datetime(frame["date"], errors="coerce")
        frame["source"] = "AkShare/Sina"
        return frame, "CNY"

    def fetch_history(self, record: UniverseRecord) -> tuple[pd.DataFrame, str | None]:
        return self._cn_history(record.symbol) if record.market == "CN" else self._yahoo_history(record.yfinance_symbol or record.symbol)

    def _yahoo_timeseries(self, symbol: str, types: Iterable[str]) -> pd.DataFrame:
        url = f"https://query1.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}"
        now = int(datetime.now(timezone.utc).timestamp()) + 86400
        response = self._get(url, params={
            "symbol": symbol, "type": ",".join(types),
            "period1": int(datetime(2016, 1, 1, tzinfo=timezone.utc).timestamp()),
            "period2": now,
        })
        rows: list[dict[str, Any]] = []
        for item in response.json().get("timeseries", {}).get("result", []):
            type_names = item.get("meta", {}).get("type", [])
            field = type_names[0] if type_names else None
            if not field:
                continue
            for point in item.get(field, []):
                rows.append({
                    "field": field, "as_of_date": point.get("asOfDate"),
                    "period_type": point.get("periodType"), "currency": point.get("currencyCode"),
                    "value": (point.get("reportedValue") or {}).get("raw"),
                    "source": "Yahoo fundamentals-timeseries", "tier": "T3",
                    "capability": "T3-partial", "scope": "selected_line_items",
                })
        return pd.DataFrame(rows)

    def fetch_global_statements(self, symbol: str) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
        statements: dict[str, pd.DataFrame] = {}
        for statement, fields in YAHOO_STATEMENT_FIELDS.items():
            annual = ["annual" + field for field in fields]
            statements[statement] = self._yahoo_timeseries(symbol, annual)
        components = self._yahoo_timeseries(symbol, GLOBAL_COMPONENT_FIELDS)
        return statements, components

    @staticmethod
    def _fact_frame(values: dict[str, Value | None]) -> pd.DataFrame:
        rows = []
        for field, value in values.items():
            if value is None:
                continue
            if value.source == "sec_edgar":
                capability, scope = "companyfacts_xbrl", "selected_xbrl_concepts"
            elif value.source == "yahoo_fundamentals_timeseries":
                capability, scope = "T3-partial", "selected_line_items"
            else:
                capability, scope = "selected_line_items", "selected_line_items"
            rows.append({
                "field": field, "as_of_date": value.as_of.isoformat(),
                "period_type": "TTM" if ".ttm_" in value.method else "REPORTED",
                "currency": value.currency, "value": value.value,
                "source": value.source, "tier": value.tier.value,
                "capability": capability, "scope": scope,
                "method": value.method, "source_url": value.source_url,
            })
        return pd.DataFrame(rows)

    def fetch_us_statements(self, symbol: str) -> tuple[dict[str, pd.DataFrame], pd.DataFrame]:
        """Use SEC companyfacts first; Router may fall back only for unresolved fields."""

        values: dict[str, Value | None] = {}
        for field in (
            "net_income", "revenue", "equity_begin", "equity", "shares",
            "operating_cash_flow", "capital_expenditure",
        ):
            value = self.router.fetch(
                "US", "financial_statements", [symbol], adapter_field=field,
            ).get(symbol)
            values[field] = value if value is not None and value.source == "sec_edgar" else None
        statements = {
            "income_statement": self._fact_frame({
                "trailingNetIncome": values["net_income"],
                "trailingTotalRevenue": values["revenue"],
            }),
            "balance_sheet": self._fact_frame({
                "quarterlyStockholdersEquity": values["equity_begin"],
                "quarterlyCommonStockEquity": values["equity"],
                "quarterlyOrdinarySharesNumber": values["shares"],
            }),
            "cash_flow": self._fact_frame({
                "trailingOperatingCashFlow": values["operating_cash_flow"],
                "trailingCapitalExpenditure": values["capital_expenditure"],
            }),
        }
        components = pd.concat(
            [statements["income_statement"], statements["balance_sheet"]],
            ignore_index=True,
        )
        return statements, components

    def fetch_hk_filing_manifest(self, symbol: str) -> dict[str, Any]:
        """Locate the latest official HKEX results filing before using partial fallbacks."""

        adapter = self.router.adapters.get("hkexnews")
        if adapter is None or not hasattr(adapter, "actual_results_notices"):
            raise RuntimeError("HKEXnews adapter is unavailable")
        notices = adapter.actual_results_notices(symbol)
        if not notices:
            raise RuntimeError("HKEXnews has no results filing")
        notice = notices[0]
        return {
            "ticker": symbol,
            "published_at": str(notice.get("DATE_TIME")),
            "title": str(notice.get("LONG_TEXT", "")),
            "source": "hkexnews",
            "tier": "T1",
            "source_url": "https://www1.hkexnews.hk" + str(notice["FILE_LINK"]),
            "parse_status": "LOCATED_NOT_PARSED",
        }

    def fetch_cn_statements(self, symbol: str) -> dict[str, pd.DataFrame]:
        import akshare as ak

        code = ("sh" if symbol.endswith(".SH") else "sz") + symbol[:6]
        output: dict[str, pd.DataFrame] = {}
        for statement, label in (
            ("income_statement", "利润表"),
            ("balance_sheet", "资产负债表"),
            ("cash_flow", "现金流量表"),
        ):
            self._wait()
            output[statement] = ak.stock_financial_report_sina(stock=code, symbol=label)
            output[statement]["source"] = "AkShare/Sina"
            output[statement]["tier"] = "T3"
            output[statement]["capability"] = "complete_table"
            output[statement]["scope"] = "reported_statement_table"
        return output

    def fetch_cn_shares(self, symbol: str) -> pd.DataFrame:
        import akshare as ak

        self._wait()
        return ak.stock_zh_a_gbjg_em(symbol=symbol)

    @staticmethod
    def _latest_component(frame: pd.DataFrame, *fields: str) -> pd.Series | None:
        if frame.empty:
            return None
        candidates = frame.loc[frame["field"].isin(fields) & frame["value"].notna()].copy()
        if candidates.empty:
            return None
        candidates["as_of_date"] = pd.to_datetime(candidates["as_of_date"], errors="coerce")
        return candidates.sort_values("as_of_date").iloc[-1]

    @staticmethod
    def _ttm_equity_pair(
        frame: pd.DataFrame, ending_as_of: str | pd.Timestamp | None, *fields: str,
    ) -> tuple[pd.Series | None, pd.Series | None]:
        """Return corresponding beginning/end equity; never substitute latest-only equity."""

        if frame.empty or ending_as_of is None:
            return None, None
        candidates = frame.loc[frame["field"].isin(fields) & frame["value"].notna()].copy()
        candidates["as_of_date"] = pd.to_datetime(candidates["as_of_date"], errors="coerce")
        candidates = candidates.dropna(subset=["as_of_date"]).sort_values("as_of_date")
        ending_date = pd.Timestamp(ending_as_of)
        ending = candidates.loc[candidates["as_of_date"] <= ending_date]
        if ending.empty:
            return None, None
        ending = ending.iloc[-1]
        target = pd.Timestamp(ending["as_of_date"]) - pd.DateOffset(years=1)
        prior = candidates.loc[candidates["as_of_date"] < pd.Timestamp(ending["as_of_date"])].copy()
        if prior.empty:
            return None, ending
        prior["distance_days"] = (prior["as_of_date"] - target).abs().dt.days
        prior = prior.loc[prior["distance_days"] <= 45]
        if prior.empty:
            return None, ending
        beginning = prior.sort_values(["distance_days", "as_of_date"]).iloc[0]
        return beginning, ending

    def _fx(self, source: str | None, target: str | None) -> float | None:
        if not source or not target:
            return None
        if source == target:
            return 1.0
        key = (source, target)
        if key in self._fx_cache:
            return self._fx_cache[key]
        frame, _ = self._yahoo_history(f"{source}{target}=X")
        value = pd.to_numeric(frame["close_raw"], errors="coerce").dropna()
        if value.empty:
            return None
        self._fx_cache[key] = float(value.iloc[-1])
        return self._fx_cache[key]

    def build_global_valuation(
        self, record: UniverseRecord, history: pd.DataFrame, price_currency: str | None,
        components: pd.DataFrame, *, financial_source: str = "Yahoo fundamentals-timeseries",
        financial_tier: str = "T3-partial", financial_scope: str = "selected_line_items",
    ) -> dict[str, Any]:
        net = self._latest_component(components, "trailingNetIncomeCommonStockholders", "trailingNetIncome")
        revenue = self._latest_component(components, "trailingTotalRevenue")
        equity_begin, equity = self._ttm_equity_pair(
            components, net["as_of_date"] if net is not None else None,
            "quarterlyStockholdersEquity", "quarterlyCommonStockEquity",
            "annualStockholdersEquity", "annualCommonStockEquity",
        )
        shares = self._latest_component(
            components, "quarterlyOrdinarySharesNumber", "quarterlyShareIssued",
            "annualOrdinarySharesNumber", "annualShareIssued",
        )
        price_values = pd.to_numeric(history["close_raw"], errors="coerce").dropna()
        price = float(price_values.iloc[-1]) if not price_values.empty else None
        financial_currency = next(
            (str(item["currency"]) for item in (net, revenue, equity) if item is not None and pd.notna(item["currency"])),
            None,
        )
        conversion = self._fx(price_currency, financial_currency)
        share_value = float(shares["value"]) if shares is not None else None
        market_cap = price * share_value * conversion if price is not None and share_value is not None and conversion is not None else None
        net_value = float(net["value"]) if net is not None else None
        revenue_value = float(revenue["value"]) if revenue is not None else None
        equity_value = float(equity["value"]) if equity is not None else None
        equity_begin_value = float(equity_begin["value"]) if equity_begin is not None else None
        average_equity = (
            (equity_begin_value + equity_value) / 2
            if equity_begin_value is not None and equity_value is not None else None
        )
        return {
            "ticker": record.symbol, "market": record.market, "price": price,
            "price_currency": price_currency, "financial_currency": financial_currency,
            "fx_to_financial_currency": conversion, "shares": share_value,
            "net_income_ttm": net_value, "revenue_ttm": revenue_value,
            "parent_equity": equity_value, "market_cap_selfbuilt": market_cap,
            "roe_beginning_equity": equity_begin_value,
            "roe_ending_equity": equity_value,
            "roe_average_equity": average_equity,
            "roe_beginning_equity_date": (
                pd.Timestamp(equity_begin["as_of_date"]).date().isoformat()
                if equity_begin is not None else None
            ),
            "roe_ending_equity_date": (
                pd.Timestamp(equity["as_of_date"]).date().isoformat()
                if equity is not None else None
            ),
            "pe_ttm_selfbuilt": market_cap / net_value if market_cap is not None and net_value and net_value > 0 else None,
            "pb_selfbuilt": market_cap / equity_value if market_cap is not None and equity_value and equity_value > 0 else None,
            "ps_ttm_selfbuilt": market_cap / revenue_value if market_cap is not None and revenue_value and revenue_value > 0 else None,
            "roe_selfbuilt": net_value / average_equity if net_value is not None and average_equity else None,
            "pe_status": "NUMERIC" if net_value is not None and net_value > 0 else "NOT_MEANINGFUL_NEGATIVE_EARNINGS" if net_value is not None else "DATA_UNAVAILABLE",
            "financial_as_of_date": max(
                (str(item["as_of_date"]) for item in (net, revenue, equity, shares) if item is not None),
                default=None,
            ),
            "financial_statement_source": financial_source,
            "financial_statement_tier": financial_tier,
            "financial_statement_scope": financial_scope,
            "method": "selfbuilt.trailing_income_revenue.average_equity_shares.v2",
        }

    @staticmethod
    def _cn_report_dates(frame: pd.DataFrame) -> pd.Series:
        return pd.to_datetime(frame["报告日"].astype(str), format="%Y%m%d", errors="coerce")

    @staticmethod
    def _first_column(frame: pd.DataFrame, names: Iterable[str]) -> str | None:
        return next((name for name in names if name in frame.columns), None)

    def build_cn_valuation(
        self, record: UniverseRecord, history: pd.DataFrame,
        statements: dict[str, pd.DataFrame], shares: pd.DataFrame,
    ) -> dict[str, Any]:
        income = statements["income_statement"].copy()
        balance = statements["balance_sheet"].copy()
        income["report_end"] = self._cn_report_dates(income)
        balance["report_end"] = self._cn_report_dates(balance)
        net_column = self._first_column(income, (
            "归属于母公司所有者的净利润", "归属于母公司股东的净利润", "归属于母公司的净利润",
        ))
        revenue_column = self._first_column(income, ("营业收入",))
        equity_column = self._first_column(balance, (
            "归属于母公司股东权益合计", "归属于母公司所有者权益合计", "归属于母公司的股东权益合计",
        ))
        if not net_column or not revenue_column or not equity_column:
            raise ValueError("required CN financial statement columns unavailable")
        income["net_income_ytd"] = pd.to_numeric(income[net_column], errors="coerce")
        income["revenue_ytd"] = pd.to_numeric(income[revenue_column], errors="coerce")
        income = income.dropna(subset=["report_end"]).sort_values("report_end").drop_duplicates("report_end", keep="last")
        balance["parent_equity"] = pd.to_numeric(balance[equity_column], errors="coerce")
        balance = balance.dropna(subset=["report_end"]).sort_values("report_end").drop_duplicates("report_end", keep="last")
        latest = income.iloc[-1]

        def ttm(field: str) -> float | None:
            current = latest[field]
            report_end = pd.Timestamp(latest["report_end"])
            if pd.isna(current):
                return None
            if report_end.month == 12:
                return float(current)
            prior_fy = income.loc[income["report_end"] == pd.Timestamp(report_end.year - 1, 12, 31), field]
            prior_same = income.loc[
                (income["report_end"].dt.year == report_end.year - 1)
                & (income["report_end"].dt.month == report_end.month)
                & (income["report_end"].dt.day == report_end.day), field,
            ]
            if prior_fy.empty or prior_same.empty or pd.isna(prior_fy.iloc[-1]) or pd.isna(prior_same.iloc[-1]):
                return None
            return float(current + prior_fy.iloc[-1] - prior_same.iloc[-1])

        net_value = ttm("net_income_ytd")
        revenue_value = ttm("revenue_ytd")
        equity_rows = balance.loc[balance["parent_equity"].notna()]
        equity_value = float(equity_rows.iloc[-1]["parent_equity"]) if not equity_rows.empty else None
        share_column = self._first_column(shares, ("总股本", "总股本(股)"))
        share_value = None
        if share_column:
            share_values = pd.to_numeric(shares[share_column], errors="coerce").dropna()
            share_value = float(share_values.iloc[-1]) if not share_values.empty else None
        prices = pd.to_numeric(history["close_raw"], errors="coerce").dropna()
        price = float(prices.iloc[-1]) if not prices.empty else None
        market_cap = price * share_value if price is not None and share_value is not None else None
        return {
            "ticker": record.symbol, "market": record.market, "price": price,
            "price_currency": "CNY", "financial_currency": "CNY",
            "fx_to_financial_currency": 1.0, "shares": share_value,
            "net_income_ttm": net_value, "revenue_ttm": revenue_value,
            "parent_equity": equity_value, "market_cap_selfbuilt": market_cap,
            "pe_ttm_selfbuilt": market_cap / net_value if market_cap is not None and net_value and net_value > 0 else None,
            "pb_selfbuilt": market_cap / equity_value if market_cap is not None and equity_value and equity_value > 0 else None,
            "ps_ttm_selfbuilt": market_cap / revenue_value if market_cap is not None and revenue_value and revenue_value > 0 else None,
            "roe_selfbuilt": net_value / equity_value if net_value is not None and equity_value else None,
            "pe_status": "NUMERIC" if net_value is not None and net_value > 0 else "NOT_MEANINGFUL_NEGATIVE_EARNINGS" if net_value is not None else "DATA_UNAVAILABLE",
            "financial_as_of_date": pd.Timestamp(latest["report_end"]).date().isoformat(),
            "method": "selfbuilt.cn_ytd_ttm.latest_equity_shares.v1",
        }

    def fetch_disclosure(self, record: UniverseRecord) -> dict[str, Any]:
        values = self.router.fetch(record.market, "disclosure_date", [record.symbol])
        value = values.get(record.symbol)
        if value is None:
            failure = self.router.last_failures.get(record.symbol)
            raise RuntimeError(f"disclosure unavailable: {failure.value if failure else 'DATA_UNAVAILABLE'}")
        return {
            "ticker": record.symbol, "disclosure_date": value.as_of.isoformat(),
            "source": value.source, "tier": value.tier.value, "method": value.method,
            "source_url": value.source_url,
        }

    def _write_frame(self, path: Path, frame: pd.DataFrame) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(path, index=False)

    @staticmethod
    def _statement_coverage_eligible(frame: pd.DataFrame) -> bool:
        if frame.empty:
            return False
        capabilities = set(frame.get("capability", pd.Series(dtype="object")).dropna().astype(str))
        complete_capabilities = {
            "companyfacts_xbrl", "complete_table", "official_filing", "company_filing",
        }
        return bool(capabilities) and capabilities.issubset(complete_capabilities)

    @staticmethod
    def _financial_provenance(
        statements: dict[str, pd.DataFrame],
    ) -> tuple[str | None, str | None, str | None]:
        sources: set[str] = set()
        tiers: set[str] = set()
        capabilities: set[str] = set()
        scopes: set[str] = set()
        for frame in statements.values():
            if frame.empty:
                continue
            sources.update(frame.get("source", pd.Series(dtype="object")).dropna().astype(str))
            tiers.update(frame.get("tier", pd.Series(dtype="object")).dropna().astype(str))
            capabilities.update(frame.get("capability", pd.Series(dtype="object")).dropna().astype(str))
            scopes.update(frame.get("scope", pd.Series(dtype="object")).dropna().astype(str))
        source = " + ".join(sorted(sources)) or None
        if "T3-partial" in capabilities:
            tier = "T3-partial"
        elif len(tiers) == 1:
            tier = next(iter(tiers))
        else:
            tier = max(tiers, default=None)
        if len(scopes) == 1:
            scope = next(iter(scopes))
        elif scopes:
            scope = " + ".join(sorted(scopes))
        elif len(capabilities) == 1:
            scope = next(iter(capabilities))
        elif capabilities:
            scope = " + ".join(sorted(capabilities))
        else:
            scope = None
        return source, tier, scope

    def collect_one(self, record: UniverseRecord) -> tuple[BackfillCoverage, dict[str, Any] | None]:
        status = {key: False for key in (
            "price_history", "income_statement", "balance_sheet", "cash_flow",
            "share_series", "selfbuilt_valuation", "disclosure_date",
        )}
        errors: list[str] = []
        valuation: dict[str, Any] | None = None
        history = pd.DataFrame()
        price_currency: str | None = None
        statements: dict[str, pd.DataFrame] = {}
        components = pd.DataFrame()
        shares = pd.DataFrame()
        financial_tier: str | None = None
        financial_scope: str | None = None
        financial_source: str | None = None
        try:
            history, price_currency = self.fetch_history(record)
            status["price_history"] = not history.empty
            if status["price_history"]:
                self._write_frame(self.output_dir / "market_data" / f"{record.symbol}.parquet", history)
        except Exception as exc:
            errors.append(f"history:{type(exc).__name__}:{exc}")
        try:
            if record.market == "CN":
                statements = self.fetch_cn_statements(record.symbol)
                shares = self.fetch_cn_shares(record.symbol)
                status["share_series"] = not shares.empty
                if status["share_series"]:
                    self._write_frame(self.output_dir / "share_series" / f"{record.symbol}.parquet", shares)
            elif record.market == "US":
                statements, components = self.fetch_us_statements(record.symbol)
                if any(frame.empty for frame in statements.values()):
                    fallback_statements, fallback_components = self.fetch_global_statements(record.yfinance_symbol or record.symbol)
                    for name, frame in statements.items():
                        if frame.empty:
                            statements[name] = fallback_statements[name]
                    if components.empty:
                        components = fallback_components
                status["share_series"] = self._latest_component(
                    components, "quarterlyOrdinarySharesNumber", "quarterlyShareIssued",
                    "annualOrdinarySharesNumber", "annualShareIssued",
                ) is not None
                if not components.empty:
                    self._write_frame(self.output_dir / "share_series" / f"{record.symbol}.parquet", components)
            else:
                try:
                    manifest = self.fetch_hk_filing_manifest(record.symbol)
                    filing_dir = self.output_dir / "financials" / record.symbol
                    filing_dir.mkdir(parents=True, exist_ok=True)
                    pd.DataFrame([manifest]).to_csv(
                        filing_dir / "official_filing_manifest.csv", index=False,
                    )
                except Exception as exc:
                    errors.append(f"hkex_filing:{type(exc).__name__}:{exc}")
                statements, components = self.fetch_global_statements(record.yfinance_symbol or record.symbol)
                status["share_series"] = self._latest_component(
                    components, "quarterlyOrdinarySharesNumber", "quarterlyShareIssued",
                    "annualOrdinarySharesNumber", "annualShareIssued",
                ) is not None
                if not components.empty:
                    self._write_frame(self.output_dir / "share_series" / f"{record.symbol}.parquet", components)
            financial_source, financial_tier, financial_scope = self._financial_provenance(statements)
            for name, frame in statements.items():
                status[name] = self._statement_coverage_eligible(frame)
                if not frame.empty:
                    self._write_frame(self.output_dir / "financials" / record.symbol / f"{name}.parquet", frame)
        except Exception as exc:
            errors.append(f"financials:{type(exc).__name__}:{exc}")
        try:
            if record.market == "CN" and not history.empty and statements and not shares.empty:
                valuation = self.build_cn_valuation(record, history, statements, shares)
            elif record.market != "CN" and not history.empty and not components.empty:
                valuation = self.build_global_valuation(
                    record, history, price_currency, components,
                    financial_source=financial_source or "unknown",
                    financial_tier=financial_tier or "T3-partial",
                    financial_scope=financial_scope or "selected_line_items",
                )
            if valuation is not None:
                status["selfbuilt_valuation"] = any(
                    valuation.get(field) is not None
                    for field in ("pe_ttm_selfbuilt", "pb_selfbuilt", "ps_ttm_selfbuilt", "roe_selfbuilt")
                )
        except Exception as exc:
            errors.append(f"valuation:{type(exc).__name__}:{exc}")
        try:
            disclosure = self.fetch_disclosure(record)
            (self.output_dir / "disclosures").mkdir(parents=True, exist_ok=True)
            pd.DataFrame([disclosure]).to_csv(
                self.output_dir / "disclosures" / f"{record.symbol}.csv", index=False,
            )
            status["disclosure_date"] = True
        except Exception as exc:
            errors.append(f"disclosure:{type(exc).__name__}:{exc}")
        failure_class = None
        if errors:
            message = " | ".join(errors)
            lowered = message.lower()
            failure_class = "RATE_LIMITED" if "429" in lowered else "NETWORK_UNAVAILABLE" if "resolve" in lowered or "connection" in lowered else "DATA_UNAVAILABLE"
        return BackfillCoverage(
            record.symbol, record.market, **status,
            financial_statement_tier=financial_tier,
            financial_statement_scope=financial_scope,
            failure_class=failure_class, error=" | ".join(errors) or None,
        ), valuation

    def run(self, records: Iterable[UniverseRecord]) -> pd.DataFrame:
        targets = select_aug_only(records)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        coverage_rows: list[dict[str, Any]] = []
        valuations: list[dict[str, Any]] = []
        for index, record in enumerate(targets, start=1):
            coverage, valuation = self.collect_one(record)
            coverage_rows.append(asdict(coverage))
            if valuation:
                valuations.append(valuation)
            print(f"[AUG {index:02d}/{len(targets)}] {record.symbol}: {coverage.failure_class or 'OK'}", flush=True)
        coverage_frame = pd.DataFrame(coverage_rows)
        coverage_frame.to_csv(self.output_dir / "coverage.csv", index=False, encoding="utf-8-sig")
        pd.DataFrame(valuations).to_csv(
            self.output_dir / "selfbuilt_valuation.csv", index=False, encoding="utf-8-sig",
        )
        return coverage_frame
