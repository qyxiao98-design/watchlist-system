"""T3 market-data adapters and the permanent Yahoo interface boundary."""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from typing import Any

import requests

from src.core.failure import FailureClass
from src.core.value import Tier, Value
from src.ingest.adapters.base import Adapter, SourceError, utc_now


def enforce_yahoo_boundary(url: str) -> None:
    lowered = url.lower()
    if "quotesummary" in lowered or "/v10/finance/" in lowered:
        raise SourceError(
            "Yahoo quoteSummary family is permanently blocked by policy",
            FailureClass.BLOCKED,
        )


class YahooChartAdapter(Adapter):
    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("yahoo_chart", Tier.T3, rate_limit, **kwargs)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        if field not in {"current_price", "daily_bars", "close_raw", "close_qfq"}:
            raise SourceError(f"unsupported Yahoo chart field: {field}", FailureClass.DATA_UNAVAILABLE)
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
        enforce_yahoo_boundary(url)
        response = requests.get(
            url,
            params={"range": kwargs.get("range", "5d"), "interval": kwargs.get("interval", "1d")},
            headers={"User-Agent": "watchlist-system/1.0"},
            timeout=kwargs.get("timeout", 20),
        )
        if response.status_code == 429:
            raise SourceError("Yahoo chart 429", FailureClass.RATE_LIMITED)
        if response.status_code == 404:
            raise SourceError("invalid symbol 404", FailureClass.SYMBOL_INVALID)
        response.raise_for_status()
        result = response.json()["chart"]["result"][0]
        closes = result["indicators"]["quote"][0]["close"]
        points = [(stamp, close) for stamp, close in zip(result["timestamp"], closes) if close is not None]
        if not points:
            raise SourceError("Yahoo chart returned no close", FailureClass.DATA_UNAVAILABLE)
        timestamp, close = points[-1]
        as_of = datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
        currency = result.get("meta", {}).get("currency")
        return Value(
            float(close), self.source_id, self.tier, as_of, utc_now(),
            "market.close.v1", currency=currency, unit="currency/share", source_url=response.url,
        )


class YahooFundamentalsAdapter(Adapter):
    ALLOWED_FIELDS = {
        "net_income": "annualNetIncome",
        "revenue": "annualTotalRevenue",
        "equity": "annualStockholdersEquity",
        "shares": "annualDilutedAverageShares",
    }

    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("yahoo_fundamentals_timeseries", Tier.T3, rate_limit, **kwargs)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        metric = self.ALLOWED_FIELDS.get(field)
        if metric is None:
            raise SourceError(f"unsupported fundamentals field: {field}", FailureClass.DATA_UNAVAILABLE)
        url = f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{symbol}"
        enforce_yahoo_boundary(url)
        now = int(datetime.now(tz=timezone.utc).timestamp())
        response = requests.get(
            url,
            params={"symbol": symbol, "type": metric, "period1": 0, "period2": now},
            headers={"User-Agent": "watchlist-system/1.0"}, timeout=kwargs.get("timeout", 20),
        )
        if response.status_code == 429:
            raise SourceError("Yahoo fundamentals 429", FailureClass.RATE_LIMITED)
        response.raise_for_status()
        series = response.json().get("timeseries", {}).get("result", [])
        values = next((item.get(metric, []) for item in series if metric in item), [])
        values = [item for item in values if item.get("reportedValue", {}).get("raw") is not None]
        if not values:
            raise SourceError("fundamentals series is empty", FailureClass.DATA_UNAVAILABLE)
        item = values[-1]
        as_of = date.fromisoformat(item["asOfDate"])
        return Value(
            float(item["reportedValue"]["raw"]), self.source_id, self.tier, as_of,
            utc_now(), f"financial.{field}.v1", unit="reported currency", source_url=response.url,
        )


class FinnhubAdapter(Adapter):
    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("finnhub", Tier.T3, rate_limit, **kwargs)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        token = os.getenv("FINNHUB_API_KEY")
        if not token:
            raise SourceError("FINNHUB_API_KEY is not configured", FailureClass.NOT_TESTED)
        if field not in {"earnings_calendar", "next_earnings_date"}:
            raise SourceError(f"unsupported Finnhub field: {field}", FailureClass.DATA_UNAVAILABLE)
        url = "https://finnhub.io/api/v1/calendar/earnings"
        response = requests.get(url, params={"symbol": symbol, "token": token}, timeout=20)
        if response.status_code == 429:
            raise SourceError("Finnhub 429", FailureClass.RATE_LIMITED)
        response.raise_for_status()
        items = response.json().get("earningsCalendar", [])
        if not items:
            raise SourceError("Finnhub calendar is empty", FailureClass.DATA_UNAVAILABLE)
        event_date = date.fromisoformat(items[0]["date"])
        return Value(
            float(event_date.strftime("%Y%m%d")), self.source_id, self.tier,
            event_date, utc_now(), "calendar.earnings_date.v1", unit="YYYYMMDD",
            source_url=response.url,
        )


class AkshareAdapter(Adapter):
    def __init__(self, source_id: str, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__(source_id, Tier.T3, rate_limit, **kwargs)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        import akshare as ak

        if self.source_id == "akshare" and symbol.endswith(".GFE") and field in {"current_price", "daily_bars"}:
            contract = symbol.split(".")[0] + "0"
            frame = ak.futures_zh_spot(symbol=contract, market="CF", adjust="0")
            if frame.empty:
                raise SourceError("AkShare futures quote is empty", FailureClass.DATA_UNAVAILABLE)
            price_column = "current_price" if "current_price" in frame else frame.columns[8]
            return Value(
                float(frame.iloc[0][price_column]), self.source_id, self.tier,
                date.today(), utc_now(), "market.current.v1", currency="CNY",
                unit="currency/contract", source_url="https://hq.sinajs.cn/",
            )
        if self.source_id == "akshare" and field in {"net_income", "revenue", "equity", "shares"}:
            prefix = "sh" if symbol.endswith(".SH") else "sz"
            stock = prefix + symbol[:6]
            statement = "利润表" if field in {"net_income", "revenue"} else "资产负债表"
            frame = ak.stock_financial_report_sina(stock=stock, symbol=statement)
            columns = {
                "net_income": ("归属于母公司的净利润", "归属于母公司股东的净利润"),
                "revenue": ("营业收入",),
                "equity": ("归属于母公司的股东权益合计", "归属于母公司所有者权益合计"),
                "shares": ("实收资本净额", "股本"),
            }[field]
            column = next((item for item in columns if item in frame.columns), None)
            if column is None or frame.empty:
                raise SourceError(f"AkShare financial field unavailable: {field}", FailureClass.DATA_UNAVAILABLE)
            valid = frame[frame[column].notna()]
            if valid.empty:
                raise SourceError(f"AkShare financial field empty: {field}", FailureClass.DATA_UNAVAILABLE)
            row = valid.iloc[0]
            as_of = datetime.strptime(str(int(row["报告日"])), "%Y%m%d").date()
            return Value(
                float(row[column]), self.source_id, self.tier, as_of, utc_now(),
                f"financial.{field}.reported.v1", currency=None if field == "shares" else "CNY",
                unit="shares" if field == "shares" else "CNY",
                source_url="https://money.finance.sina.com.cn/",
            )
        if field not in {"current_price", "daily_bars"}:
            raise SourceError(f"unsupported AkShare field: {field}", FailureClass.DATA_UNAVAILABLE)
        if self.source_id == "akshare_sina_us":
            frame = ak.stock_us_spot()
            code_column, price_column = "symbol", "price"
        elif self.source_id == "akshare_sina_hk":
            frame = ak.stock_hk_spot()
            code_column, price_column = "代码", "最新价"
        else:
            frame = ak.stock_zh_a_spot()
            code_column, price_column = "代码", "最新价"
        target = symbol.replace(".HK", "").replace(".SH", "").replace(".SZ", "")
        matches = frame[frame[code_column].astype(str).str.upper().str.replace(".", "", regex=False) == target.upper()]
        if matches.empty:
            raise SourceError("invalid symbol in AkShare snapshot", FailureClass.SYMBOL_INVALID)
        value = float(matches.iloc[0][price_column])
        return Value(value, self.source_id, self.tier, date.today(), utc_now(), "market.current.v1")


class MootdxAdapter(Adapter):
    def __init__(self, rate_limit: dict[str, Any], **kwargs: Any) -> None:
        super().__init__("mootdx", Tier.T3, rate_limit, **kwargs)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        if field not in {"current_price", "daily_bars"}:
            raise SourceError(f"unsupported mootdx field: {field}", FailureClass.DATA_UNAVAILABLE)
        from mootdx.quotes import Quotes

        client = Quotes.factory(market="std", multithread=False)
        market = 1 if symbol.endswith(".SH") else 0
        frame = client.quotes(symbol=[(market, symbol[:6])])
        if frame is None or frame.empty:
            raise SourceError("mootdx returned no quote", FailureClass.DATA_UNAVAILABLE)
        return Value(
            float(frame.iloc[0]["price"]), self.source_id, self.tier, date.today(),
            utc_now(), "market.current.v1", currency="CNY", unit="currency/share",
        )
