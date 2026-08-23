"""Read-only adapters from persisted L0-L4A evidence to API view models."""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from src.derive.methods import METHOD_SPECS


VALUE_KEYS = {"value", "source", "tier", "as_of", "fetched", "method"}
METHODS = {item.method_id: item for item in METHOD_SPECS}


def value_record(
    value: float | int | None,
    *,
    source: str,
    tier: str,
    as_of: str,
    fetched: str,
    method: str,
    unit: str | None = None,
    currency: str | None = None,
    source_url: str | None = None,
    reason: str | None = None,
    display: str | None = None,
) -> dict[str, Any]:
    return {
        "value": float(value) if value is not None else None,
        "source": source,
        "tier": tier,
        "as_of": as_of,
        "fetched": fetched,
        "method": method,
        "unit": unit,
        "currency": currency,
        "source_url": source_url,
        "reason": reason,
        "display": display,
    }


def normalize_value(record: dict[str, Any], *, reason: str | None = None) -> dict[str, Any]:
    result = {
        "value": record.get("value"),
        "source": record.get("source", "unknown"),
        "tier": record.get("tier", "T3"),
        "as_of": record.get("as_of", date.today().isoformat()),
        "fetched": record.get("fetched", datetime.now(timezone.utc).isoformat()),
        "method": record.get("method", "unknown"),
        "unit": record.get("unit"),
        "currency": record.get("currency"),
        "source_url": record.get("source_url"),
        "reason": reason if record.get("value") is None else None,
        "display": None,
    }
    value = result["value"]
    if value is not None:
        if result["unit"] == "points":
            result["display"] = str(round(float(value)))
        elif result["unit"] == "percentile":
            result["display"] = f"{float(value) * 100:.0f}%"
        elif result["unit"] == "percent":
            result["display"] = f"{float(value):+.1f}%"
        else:
            result["display"] = f"{float(value):,.2f}"
    return result


def unavailable_value(*, as_of: str, reason: str, unit: str | None = None) -> dict[str, Any]:
    return value_record(
        None,
        source="read-only API",
        tier="T3",
        as_of=as_of,
        fetched=datetime.now(timezone.utc).isoformat(),
        method="api.unavailable.v1",
        unit=unit,
        reason=reason,
        display="待补",
    )


class ResearchStore(Protocol):
    def universe(self) -> dict[str, Any]: ...
    def symbol(self, code: str) -> dict[str, Any] | None: ...
    def portfolio(self) -> dict[str, Any]: ...
    def earnings_calendar(self) -> dict[str, Any]: ...
    def earnings_quadrant(self) -> dict[str, Any]: ...
    def health(self) -> dict[str, Any]: ...


class FileReadOnlyStore:
    """View adapter; opens local persistence in SQLite read-only mode."""

    def __init__(
        self,
        *,
        registry_path: Path | str | None = None,
        watchlist_path: Path | str | None = None,
        ledger_dir: Path | str | None = None,
        fx_path: Path | str | None = None,
    ) -> None:
        self.registry_path = Path(
            registry_path or os.getenv("REGISTRY_DB_PATH", "data/registry.sqlite")
        )
        self.watchlist_path = Path(
            watchlist_path or os.getenv("WATCHLIST_DB_PATH", "data/watchlist.db")
        )
        preferred = Path("results/part3-v6-stage1/ledgers")
        self.ledger_dir = Path(
            ledger_dir
            or os.getenv(
                "WATCHLIST_LEDGER_DIR",
                str(preferred if preferred.exists() else Path("results/part3/ledgers")),
            )
        )
        configured_fx = fx_path or os.getenv("WATCHLIST_FX_RATES_FILE", "")
        self.fx_path = Path(configured_fx) if configured_fx else None

    @staticmethod
    def _connect(path: Path) -> sqlite3.Connection:
        if not path.exists():
            raise FileNotFoundError(f"read-only data file is missing: {path}")
        connection = sqlite3.connect(f"file:{path.resolve()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def _symbols(self) -> list[dict[str, Any]]:
        with self._connect(self.registry_path) as connection:
            return [dict(row) for row in connection.execute("SELECT * FROM symbols")]

    def _ledgers(self) -> dict[str, dict[str, Any]]:
        if not self.ledger_dir.exists():
            return {}
        result: dict[str, dict[str, Any]] = {}
        for path in self.ledger_dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            result[str(payload.get("symbol", path.stem))] = payload
        return result

    def _latest_prices(self) -> dict[str, dict[str, Any]]:
        if not self.watchlist_path.exists():
            return {}
        with self._connect(self.watchlist_path) as connection:
            rows = connection.execute(
                """
                SELECT p.*, s.currency FROM price_snapshots p
                JOIN stocks s ON s.ticker = p.ticker
                JOIN (
                    SELECT ticker, MAX(captured_at) AS captured_at
                    FROM price_snapshots GROUP BY ticker
                ) latest ON latest.ticker=p.ticker AND latest.captured_at=p.captured_at
                """
            )
            return {str(row["ticker"]): dict(row) for row in rows}

    def _item(
        self,
        row: dict[str, Any],
        ledger: dict[str, Any] | None,
        price: dict[str, Any] | None,
    ) -> dict[str, Any]:
        as_of = (
            ledger.get("final_score", {}).get("as_of") if ledger else None
        ) or str(row.get("updated_at", ""))[:10] or date.today().isoformat()
        score = normalize_value(
            ledger["final_score"], reason="评分因子历史或覆盖不足，见因子明细账"
        ) if ledger else unavailable_value(as_of=as_of, reason="评分明细账尚未生成", unit="points")
        if score["value"] is not None:
            score["display"] = str(round(float(score["value"])))
        p1 = list(ledger.get("p1_triggers", [])) if ledger else []
        rating = str(ledger.get("rating", "待补")) if ledger else "待补"
        level = {
            "Strong Buy": "最高优先",
            "Buy": "较高",
            "Neutral": "持续观察",
            "Avoid": "Avoid",
        }.get(rating, "待补")
        latest_price = unavailable_value(as_of=as_of, reason="最新行情快照不可得", unit="price")
        if price and price.get("price") is not None:
            latest_price = value_record(
                price["price"],
                source="watchlist.db:price_snapshots",
                tier="T3",
                as_of=str(price["captured_at"])[:10],
                fetched=str(price["captured_at"]),
                method="market.latest_snapshot.v1",
                unit="price",
                currency=price.get("currency"),
                display=f"{float(price['price']):,.2f}",
            )
        return {
            "code": row["symbol"],
            "name": row["name"],
            "market": row["market"],
            "asset_type": row["asset_type"],
            "watchers": [item.strip() for item in str(row["watchers"]).split("/")],
            "template": ledger.get("template_id") if ledger else None,
            "score": score,
            "attention_level": level,
            "rating": rating,
            "scoring_method": self._scoring_method(ledger),
            "p1_triggers": p1,
            "price": latest_price,
            "data_status": row.get("data_status", "DATA_AVAILABLE"),
            "data_status_reason": row.get("data_status_reason"),
        }

    @staticmethod
    def _scoring_method(ledger: dict[str, Any] | None) -> str:
        if not ledger:
            return "待补"
        methods = sorted({row.get("scoring_method", "") for row in ledger.get("rows", []) if row.get("status") == "SCORED"})
        return "/".join(methods) if methods else "待补"

    def universe(self) -> dict[str, Any]:
        ledgers = self._ledgers()
        prices = self._latest_prices()
        grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in self._symbols():
            item = self._item(row, ledgers.get(row["symbol"]), prices.get(row["symbol"]))
            grouped[item["market"]].append(item)
        for items in grouped.values():
            items.sort(
                key=lambda item: (
                    not bool(item["p1_triggers"]),
                    -(item["score"]["value"] if item["score"]["value"] is not None else -1),
                    item["code"],
                )
            )
        ordered_markets = ["US", "HK", "CN", "INDEX", "FUTURE"]
        ordered_markets.extend(sorted(set(grouped) - set(ordered_markets)))
        return {
            "as_of": self._as_of(ledgers),
            "markets": [
                {"market": market, "items": grouped[market]}
                for market in ordered_markets
                if market in grouped
            ],
            "health": self.health(),
            "diagnosis": self._diagnosis(grouped),
            "optimization": self._optimization(grouped),
        }

    @staticmethod
    def _as_of(ledgers: dict[str, dict[str, Any]]) -> str:
        dates = [item.get("final_score", {}).get("as_of") for item in ledgers.values()]
        return max((item for item in dates if item), default=date.today().isoformat())

    def health(self) -> dict[str, Any]:
        symbols = self._symbols()
        total = len(symbols)
        ledgers = self._ledgers()
        prices = self._latest_prices()
        with self._connect(self.registry_path) as connection:
            three_statements = connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT symbol FROM fact_values
                    WHERE field IN ('revenue','net_income','equity') AND value IS NOT NULL
                    GROUP BY symbol HAVING COUNT(DISTINCT field)=3
                )
                """
            ).fetchone()[0]
        selfbuilt = 0
        valuation_file = Path("data/part3_r2/selfbuilt_valuation.csv")
        if valuation_file.exists():
            with valuation_file.open(encoding="utf-8") as handle:
                selfbuilt = sum(1 for _ in csv.DictReader(handle))
        as_of = self._as_of(ledgers)
        fetched = datetime.now(timezone.utc).isoformat()
        def metric(label: str, available: int, source: str, method: str) -> dict[str, Any]:
            return {
                "label": label,
                "available": value_record(available, source=source, tier="T3", as_of=as_of, fetched=fetched, method=method, unit="symbols", display=str(available)),
                "total": value_record(total, source="registry.sqlite:symbols", tier="T1", as_of=as_of, fetched=fetched, method="api.universe_count.v1", unit="symbols", display=str(total)),
            }
        return {
            "as_of": as_of,
            "metrics": [
                metric("现价", len(prices), "watchlist.db:price_snapshots", "api.price_coverage.v1"),
                metric("评分明细账", len(ledgers), str(self.ledger_dir), "api.ledger_coverage.v1"),
                metric("三表", three_statements, "registry.sqlite:fact_values", "api.three_statement_coverage.v1"),
                metric("自建估值", selfbuilt, str(valuation_file), "api.valuation_coverage.v1"),
            ],
        }

    @staticmethod
    def _diagnosis(grouped: dict[str, list[dict[str, Any]]]) -> list[str]:
        all_items = [item for items in grouped.values() for item in items]
        pending = sum(item["score"]["value"] is None for item in all_items)
        p1 = sum(bool(item["p1_triggers"]) for item in all_items)
        return [f"{pending} 只标的评分待补", f"{p1} 只标的触发 P1 风险"]

    @staticmethod
    def _optimization(grouped: dict[str, list[dict[str, Any]]]) -> list[str]:
        result = []
        for market, items in grouped.items():
            ranked = [item for item in items if item["score"]["value"] is not None and not item["p1_triggers"]]
            if ranked:
                result.append(f"{market}: 优先复核 {ranked[0]['code']} 的已有研究证据")
        return result

    def symbol(self, code: str) -> dict[str, Any] | None:
        row = next((item for item in self._symbols() if item["symbol"] == code), None)
        if row is None:
            return None
        ledgers = self._ledgers()
        ledger = ledgers.get(code)
        item = self._item(row, ledger, self._latest_prices().get(code))
        if not ledger:
            return {"item": item, "categories": [], "redistribution_notes": [], "reason": "评分明细账尚未生成"}
        categories: dict[str, list[dict[str, Any]]] = defaultdict(list)
        as_of = ledger["final_score"]["as_of"]
        for factor in ledger.get("rows", []):
            spec = METHODS.get(factor["factor_id"])
            input_fields = list(spec.input_fields) if spec else ["原始因子值"]
            inputs = [self._input_fact(code, field, as_of) for field in input_fields]
            categories[factor["category"]].append({
                "factor_id": factor["factor_id"],
                "scoring_method": factor["scoring_method"],
                "status": factor["status"],
                "note": factor.get("note", ""),
                "raw_value": normalize_value(factor["raw_value"], reason=factor.get("note") or "原始值不可得"),
                "percentile": normalize_value(factor["percentile"], reason=factor.get("note") or "分位不可得"),
                "factor_score": normalize_value(factor["factor_score"], reason=factor.get("note") or "因子分不可得"),
                "contribution": normalize_value(factor["contribution"], reason=factor.get("note") or "贡献不可得"),
                "factor_weight": value_record(factor["factor_weight"], source="score ledger", tier="T3", as_of=as_of, fetched=ledger["final_score"]["fetched"], method="score.factor_weight.v1", unit="weight", display=f"{factor['factor_weight']:.2f}"),
                "category_weight": value_record(factor["effective_category_weight"], source="score ledger", tier="T3", as_of=as_of, fetched=ledger["final_score"]["fetched"], method="score.category_weight.v1", unit="weight", display=f"{factor['effective_category_weight']:.2f}"),
                "sample_size": value_record(factor.get("sample_size"), source="score ledger", tier="T3", as_of=as_of, fetched=ledger["final_score"]["fetched"], method="score.ranking_pool_sample_size.v1", unit="observations", reason="非分位打分" if factor.get("sample_size") is None else None, display=str(factor.get("sample_size")) if factor.get("sample_size") is not None else "不适用"),
                "ranking_pool": factor.get("ranking_pool"),
                "derivation": {
                    "formula": factor["raw_value"].get("method", factor["factor_id"]),
                    "input_fields": input_fields,
                    "inputs": inputs,
                },
            })
        category_payload = []
        for category, factors in categories.items():
            present = [factor["contribution"]["value"] for factor in factors if factor["contribution"]["value"] is not None]
            contribution = unavailable_value(as_of=as_of, reason="该类别无可用贡献", unit="points")
            if present:
                number = sum(float(value) for value in present)
                contribution = value_record(number, source="stored L3 factor contributions", tier="T3", as_of=as_of, fetched=ledger["final_score"]["fetched"], method="api.category_contribution.sum_stored.v1", unit="points", display=f"{number:+.1f}")
            category_payload.append({"category": category, "contribution": contribution, "factors": factors})
        return {
            "item": item,
            "score": normalize_value(ledger["final_score"]),
            "risk_deduction": normalize_value(ledger["risk_deduction"]),
            "categories": category_payload,
            "redistribution_notes": ledger.get("redistribution_notes", []),
            "p1_triggers": ledger.get("p1_triggers", []),
        }

    def _input_fact(self, symbol: str, field: str, as_of: str) -> dict[str, Any]:
        with self._connect(self.registry_path) as connection:
            row = connection.execute(
                """
                SELECT * FROM fact_values
                WHERE symbol=? AND field=? AND as_of<=?
                ORDER BY as_of DESC, fetched DESC LIMIT 1
                """,
                (symbol, field, as_of),
            ).fetchone()
        if row is None:
            value = unavailable_value(as_of=as_of, reason=f"底层字段 {field} 尚未落入事实仓", unit="raw")
        else:
            record = dict(row)
            value = value_record(record["value"], source=record["source"], tier=record["tier"], as_of=record["as_of"], fetched=record["fetched"], method=record["method"], unit=record["unit"], currency=record["currency"], source_url=record["source_url"], reason="原始值不可得" if record["value"] is None else None, display=f"{record['value']:,.2f}" if record["value"] is not None else "待补")
        return {"field": field, "value": value}

    def portfolio(self) -> dict[str, Any]:
        as_of = date.today().isoformat()
        if not self.watchlist_path.exists():
            return {"base_currency": "USD", "holdings": [], "suggested_attention": [], "total_value": unavailable_value(as_of=as_of, reason="私人持仓库不可得", unit="currency")}
        ledgers = self._ledgers()
        symbols = {row["symbol"]: row for row in self._symbols()}
        prices = self._latest_prices()
        fx = self._fx_rates()
        with self._connect(self.watchlist_path) as connection:
            holdings = [dict(row) for row in connection.execute("SELECT h.*, s.name, s.market, s.currency FROM portfolio_holdings h JOIN stocks s ON s.ticker=h.ticker")]
        payload = []
        converted_values: list[float] = []
        for row in holdings:
            ticker = row["ticker"]
            price = prices.get(ticker)
            score_ledger = ledgers.get(ticker)
            current_score = normalize_value(score_ledger["final_score"]) if score_ledger else unavailable_value(as_of=as_of, reason="评分明细账尚未生成", unit="points")
            shares = value_record(row["shares"], source="private portfolio database", tier="T1", as_of=str(row["updated_at"])[:10], fetched=row["updated_at"], method="portfolio.imported_shares.v1", unit="shares", display=f"{row['shares']:,.0f}")
            avg_cost = value_record(row["avg_cost"], source="private portfolio database", tier="T1", as_of=str(row["updated_at"])[:10], fetched=row["updated_at"], method="portfolio.imported_cost.v1", unit="price", currency=row["currency"], display=f"{row['avg_cost']:,.2f}")
            local_value = unavailable_value(as_of=as_of, reason="最新行情快照不可得", unit="currency")
            converted = unavailable_value(as_of=as_of, reason=f"{row['currency']}/USD 汇率序列不可得", unit="currency")
            if price and price.get("price") is not None:
                number = float(row["shares"]) * float(price["price"])
                local_value = value_record(number, source="stored shares × stored price", tier="T3", as_of=str(price["captured_at"])[:10], fetched=str(price["captured_at"]), method="portfolio.market_value.v1", unit="currency", currency=row["currency"], display=f"{number:,.0f}")
                rate = fx.get(row["currency"])
                if rate:
                    usd = number * float(rate["rate"])
                    converted_values.append(usd)
                    converted = value_record(usd, source=rate["source"], tier=rate["tier"], as_of=rate["as_of"], fetched=rate["fetched"], method="portfolio.fx_conversion.v1", unit="currency", currency="USD", display=f"{usd:,.0f}")
            rating = score_ledger.get("rating") if score_ledger else "待补"
            in_universe = ticker in symbols
            payload.append({
                "code": ticker, "name": row["name"], "market": row["market"], "account": row["account"],
                "shares": shares, "average_cost": avg_cost, "market_value_local": local_value,
                "market_value_base": converted, "current_score": current_score, "rating": rating,
                "research_status": "已有评分明细账" if score_ledger else "待补研究",
                "linkage_status": "Avoid 持仓" if rating == "Avoid" else ("已脱离观察名单" if not in_universe else "正常"),
            })
        payload.sort(key=lambda item: (item["linkage_status"] not in {"Avoid 持仓", "已脱离观察名单"}, item["code"]))
        total = unavailable_value(as_of=as_of, reason="部分持仓缺少可审计汇率，禁止汇总", unit="currency")
        if len(converted_values) == len(payload):
            number = sum(converted_values)
            total = value_record(number, source="converted holding values", tier="T3", as_of=as_of, fetched=datetime.now(timezone.utc).isoformat(), method="portfolio.total_value.v1", unit="currency", currency="USD", display=f"{number:,.0f}")
        held = {item["code"] for item in payload}
        suggestions = []
        for ledger in sorted(ledgers.values(), key=lambda item: item.get("final_score", {}).get("value") or -1, reverse=True):
            if ledger["symbol"] not in held and ledger.get("final_score", {}).get("value") is not None and not ledger.get("p1_triggers"):
                suggestions.append({"code": ledger["symbol"], "score": normalize_value(ledger["final_score"]), "rating": ledger.get("rating")})
            if len(suggestions) == 5:
                break
        return {"base_currency": "USD", "holdings": payload, "suggested_attention": suggestions, "total_value": total}

    def _fx_rates(self) -> dict[str, dict[str, Any]]:
        now = datetime.now(timezone.utc).isoformat()
        result = {"USD": {"rate": 1.0, "source": "currency identity", "tier": "T1", "as_of": date.today().isoformat(), "fetched": now}}
        if not self.fx_path or not self.fx_path.exists():
            return result
        with self.fx_path.open(encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                result[row["currency"]] = {"rate": float(row["rate_to_usd"]), "source": row["source"], "tier": row["tier"], "as_of": row["as_of"], "fetched": row.get("fetched") or now}
        return result

    def earnings_calendar(self) -> dict[str, Any]:
        today = date.today()
        ledgers = self._ledgers()
        with self._connect(self.registry_path) as connection:
            actual = [dict(row) for row in connection.execute("SELECT * FROM calendar_actual")]
            estimates = [dict(row) for row in connection.execute("SELECT * FROM calendar_estimates")]
        items = []
        actual_keys = {(row["symbol"], row["event_date"], row["source"]) for row in actual}
        for row in actual + estimates:
            event = date.fromisoformat(row["event_date"])
            delta = (event - today).days
            is_actual = (row["symbol"], row["event_date"], row["source"]) in actual_keys
            stage = "future_7d" if 0 <= delta <= 7 else ("released" if -7 <= delta < 0 and is_actual else "other")
            if stage == "other":
                continue
            score = normalize_value(ledgers[row["symbol"]]["final_score"]) if row["symbol"] in ledgers else unavailable_value(as_of=today.isoformat(), reason="评分明细账尚未生成", unit="points")
            items.append({"symbol": row["symbol"], "event_date": row["event_date"], "stage": stage, "date_type": "ACTUAL" if is_actual else "ESTIMATE", "source": row["source"], "tier": row["tier"], "source_url": row.get("source_url"), "score": score, "beat_history": unavailable_value(as_of=today.isoformat(), reason="历史 beat 序列尚未持久化", unit="releases")})
        return {"as_of": today.isoformat(), "items": items, "ai_drafts": []}

    def earnings_quadrant(self) -> dict[str, Any]:
        return {"as_of": date.today().isoformat(), "full": [], "degraded_cn": [], "reason": "Part 4A 计算结果尚未形成持久化四象限快照；5A 不在展示层重算"}


def assert_no_bare_floats(payload: Any, *, inside_value: bool = False) -> None:
    """Raise if a float escapes a provenance-bearing Value object."""
    if isinstance(payload, float) and not inside_value:
        raise AssertionError(f"bare float found in API payload: {payload}")
    if isinstance(payload, dict):
        is_value = VALUE_KEYS.issubset(payload)
        for item in payload.values():
            assert_no_bare_floats(item, inside_value=is_value)
    elif isinstance(payload, (list, tuple)):
        for item in payload:
            assert_no_bare_floats(item, inside_value=inside_value)
