"""Official entity-identity lookup used to detect recycled listing symbols."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.ingest.universe import UniverseBuildResult, UniverseRecord


@dataclass(frozen=True, slots=True)
class EntityIdentity:
    symbol: str
    identifier: str | None
    official_name: str | None
    listing_start_date: str | None
    source_url: str
    status: str


class IdentityResolver:
    SEC_URL = "https://www.sec.gov/files/company_tickers_exchange.json"
    HKEX_PREFIX_URL = "https://www1.hkexnews.hk/search/prefix.do"
    CNINFO_URL = "https://webapi.cninfo.com.cn/#/company"
    NASDAQ_TRADED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"

    def __init__(
        self,
        *,
        cache_path: Path | str = Path("data/entity_identity_snapshot.json"),
        warehouse_root: Path | str = Path("data/warehouse/prices"),
        contact_email: str = "qyxiao98@163.com",
    ) -> None:
        self.cache_path = Path(cache_path)
        self.warehouse_root = Path(warehouse_root)
        self.headers = {"User-Agent": f"watchlist-system/1.0 {contact_email}"}
        self.session = requests.Session()
        self.session.mount("https://", HTTPAdapter(max_retries=Retry(
            total=3, backoff_factor=0.8, status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=("GET",),
        )))

    def enrich(
        self,
        build: UniverseBuildResult,
        *,
        refresh: bool = False,
        retry_missing: bool = False,
    ) -> UniverseBuildResult:
        cached = self._load_cache()
        cached_identities = {
            symbol: EntityIdentity(**payload)
            for symbol, payload in cached.get("identities", {}).items()
        }
        if refresh or not cached or cached.get("as_of") != date.today().isoformat():
            identities = self.resolve(build.records, initial=cached_identities)
            self._save_cache(identities)
        else:
            missing = [item for item in build.records if not cached_identities.get(item.symbol) or not cached_identities[item.symbol].identifier]
            identities = (
                self.resolve(missing, initial=cached_identities)
                if missing and retry_missing else cached_identities
            )
        build.records = [
            replace(
                item,
                entity_identifier=(identities.get(item.symbol).identifier if identities.get(item.symbol) else None),
                listing_start_date=(identities.get(item.symbol).listing_start_date if identities.get(item.symbol) else None),
            )
            for item in build.records
        ]
        return build

    def resolve(
        self,
        records: list[UniverseRecord],
        *,
        initial: dict[str, EntityIdentity] | None = None,
    ) -> dict[str, EntityIdentity]:
        try:
            sec = self._sec_map()
        except Exception:
            sec = {}
        try:
            exchange = self._exchange_map()
        except Exception:
            exchange = {}
        resolved: dict[str, EntityIdentity] = dict(initial or {})
        for item in records:
            listing_start = self._earliest_local_date(item.market, item.symbol)
            try:
                if item.asset_type in {"INDEX", "FUTURES"}:
                    resolved[item.symbol] = EntityIdentity(
                        item.symbol, f"REFERENCE:{item.symbol}", item.name, listing_start,
                        "local:configured-reference-instrument", "RESOLVED",
                    )
                elif item.market == "US":
                    row = sec.get(item.symbol)
                    exchange_row = exchange.get(item.symbol) if item.asset_type == "ETF" else None
                    resolved[item.symbol] = EntityIdentity(
                        item.symbol,
                        (f"SEC-CIK:{str(row['cik']).zfill(10)}" if row else
                         f"NASDAQTRADER:{item.symbol}:{exchange_row['name']}" if exchange_row else None),
                        str(row["name"]) if row else str(exchange_row["name"]) if exchange_row else None,
                        listing_start,
                        self.SEC_URL if row else self.NASDAQ_TRADED_URL,
                        "RESOLVED" if row or exchange_row else "NOT_IN_SEC_EXCHANGE_MAP",
                    )
                elif item.market == "HK":
                    resolved[item.symbol] = self._hk_identity(item, listing_start)
                elif item.market == "CN":
                    resolved[item.symbol] = (
                        EntityIdentity(
                            item.symbol, f"CN-ETF:{item.symbol}:{item.name}", item.name,
                            listing_start, "local:approved-watchlist-etf", "RESOLVED",
                        )
                        if item.asset_type == "ETF" else self._cn_identity(item, listing_start)
                    )
                else:
                    resolved[item.symbol] = EntityIdentity(
                        item.symbol, f"REFERENCE:{item.symbol}", item.name, listing_start,
                        "local:configured-reference-instrument", "RESOLVED",
                    )
            except Exception as exc:
                resolved[item.symbol] = EntityIdentity(
                    item.symbol, None, None, listing_start, "lookup:error",
                    f"ERROR:{type(exc).__name__}:{exc}",
                )
            self._save_cache(resolved)
        return resolved

    def _sec_map(self) -> dict[str, dict[str, Any]]:
        response = self.session.get(self.SEC_URL, headers=self.headers, timeout=30)
        response.raise_for_status()
        payload = response.json()
        fields = payload["fields"]
        return {
            str(row[2]).upper(): dict(zip(fields, row))
            for row in payload["data"]
        }

    def _exchange_map(self) -> dict[str, dict[str, str]]:
        response = self.session.get(self.NASDAQ_TRADED_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        response.raise_for_status()
        rows: dict[str, dict[str, str]] = {}
        for line in response.text.splitlines()[1:]:
            fields = line.split("|")
            if len(fields) >= 4 and fields[1]:
                rows[fields[1].upper()] = {"name": fields[2], "exchange": fields[3]}
        return rows

    def _hk_identity(self, item: UniverseRecord, listing_start: str | None) -> EntityIdentity:
        code = item.symbol.split(".")[0].zfill(5)
        response = self.session.get(
            self.HKEX_PREFIX_URL,
            params={"callback": "callback", "lang": "EN", "type": "A", "name": code[-4:], "market": "SEHK"},
            headers={"User-Agent": "Mozilla/5.0 watchlist-system/1.0"}, timeout=20,
        )
        response.raise_for_status()
        start, end = response.text.find("{"), response.text.rfind("}")
        rows = json.loads(response.text[start:end + 1]).get("stockInfo", []) if start >= 0 else []
        match = next((row for row in rows if int(row["code"]) == int(code)), None)
        return EntityIdentity(
            item.symbol,
            f"HKEX-ISSUER:{match['stockId']}:{match['name']}" if match else None,
            str(match["name"]) if match else None,
            listing_start,
            self.HKEX_PREFIX_URL,
            "RESOLVED" if match else "NOT_IN_HKEX_PREFIX",
        )

    def _cn_identity(self, item: UniverseRecord, listing_start: str | None) -> EntityIdentity:
        import akshare as ak

        frame = ak.stock_profile_cninfo(symbol=item.symbol[:6])
        if frame.empty:
            return EntityIdentity(item.symbol, None, None, listing_start, self.CNINFO_URL, "NOT_IN_CNINFO")
        row = frame.iloc[0]
        official_name = str(row.get("公司名称") or item.name).strip()
        introduction = str(row.get("机构简介") or "")
        credit = re.search(r"统一社会信用代码为?([0-9A-Z]{18})", introduction)
        listing = row.get("上市日期")
        listing_text = str(listing)[:10] if listing is not None and str(listing) != "NaT" else listing_start
        return EntityIdentity(
            item.symbol,
            f"CN-CREDIT:{credit.group(1)}" if credit else f"CN-NAME:{official_name}",
            official_name,
            listing_text,
            self.CNINFO_URL,
            "RESOLVED",
        )

    def _earliest_local_date(self, market: str, symbol: str) -> str | None:
        path = self.warehouse_root / market / f"{symbol}.parquet"
        if not path.exists():
            return None
        frame = pd.read_parquet(path, columns=["date"])
        if frame.empty:
            return None
        return pd.to_datetime(frame["date"]).min().date().isoformat()

    def _load_cache(self) -> dict[str, Any]:
        if not self.cache_path.exists():
            return {}
        return json.loads(self.cache_path.read_text(encoding="utf-8"))

    def _save_cache(self, identities: dict[str, EntityIdentity]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "as_of": date.today().isoformat(),
            "fetched_at": datetime.now(timezone.utc).isoformat(),
            "identities": {symbol: asdict(item) for symbol, item in identities.items()},
        }
        self.cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
