"""Local Parquet warehouse with SQLite provenance registry and DuckDB index."""

from __future__ import annotations

import json
import shutil
import sqlite3
from dataclasses import asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

import duckdb
import pandas as pd

from src.core.calendar import CalendarDateFact, CalendarDateType
from src.core.value import Value
from src.ingest.universe import UniverseRecord


class Warehouse:
    """Persistence boundary: every scalar fact must enter as a Value."""

    def __init__(self, root: Path | str = Path("data")) -> None:
        self.root = Path(root)
        self.warehouse_root = self.root / "warehouse"
        self.registry_path = self.root / "registry.sqlite"
        self.duckdb_path = self.root / "facts.duckdb"
        self.root.mkdir(parents=True, exist_ok=True)
        for directory in ("prices", "financials", "shares", "valuation"):
            (self.warehouse_root / directory).mkdir(parents=True, exist_ok=True)
        self._initialize_registry()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.registry_path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize_registry(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS symbols (
                    symbol TEXT PRIMARY KEY,
                    source_values_json TEXT NOT NULL,
                    name TEXT NOT NULL,
                    market TEXT NOT NULL,
                    asset_type TEXT NOT NULL,
                    watchers TEXT NOT NULL,
                    source_files_json TEXT NOT NULL,
                    yfinance_symbol TEXT,
                    status TEXT NOT NULL,
                    resolution_type TEXT,
                    entity_id TEXT,
                    entity_identifier TEXT,
                    listing_start_date TEXT,
                    risk_flags_json TEXT NOT NULL,
                    data_status TEXT NOT NULL DEFAULT 'DATA_AVAILABLE',
                    data_status_reason TEXT,
                    data_status_updated_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS disclosure_dates (
                    symbol TEXT NOT NULL,
                    report_period TEXT NOT NULL,
                    disclosure_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    source_url TEXT,
                    fetched_at TEXT NOT NULL,
                    PRIMARY KEY(symbol, report_period, disclosure_date, source)
                );
                CREATE TABLE IF NOT EXISTS share_events (
                    symbol TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    shares_before REAL,
                    shares_after REAL NOT NULL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    source_url TEXT,
                    fetched_at TEXT NOT NULL,
                    PRIMARY KEY(symbol, event_date, shares_after, source)
                );
                CREATE TABLE IF NOT EXISTS data_versions (
                    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    field TEXT NOT NULL,
                    report_period TEXT,
                    fetched_at TEXT NOT NULL,
                    source_update_date TEXT,
                    source_release TEXT NOT NULL,
                    is_revision INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    UNIQUE(symbol, field, fetched_at, source_release)
                );
                CREATE TABLE IF NOT EXISTS fetch_log (
                    fetch_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    field TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL,
                    requests INTEGER NOT NULL,
                    successes INTEGER NOT NULL,
                    failures_json TEXT NOT NULL,
                    latency_ms REAL NOT NULL,
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS calendar_actual (
                    symbol TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    method TEXT NOT NULL,
                    source_url TEXT,
                    announcement_published_at TEXT,
                    fetched_at TEXT NOT NULL,
                    PRIMARY KEY(symbol, event_kind, event_date, source)
                );
                CREATE TABLE IF NOT EXISTS calendar_estimates (
                    symbol TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    method TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    source_url TEXT,
                    fetched_at TEXT NOT NULL,
                    PRIMARY KEY(symbol, event_kind)
                );
                CREATE TABLE IF NOT EXISTS calendar_estimate_history (
                    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    source TEXT NOT NULL,
                    rationale TEXT NOT NULL,
                    archived_at TEXT NOT NULL,
                    archive_reason TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS disclosure_latency (
                    symbol TEXT NOT NULL,
                    event_kind TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    announcement_published_at TEXT NOT NULL,
                    ingested_at TEXT NOT NULL,
                    latency_hours REAL NOT NULL,
                    status TEXT NOT NULL,
                    PRIMARY KEY(symbol, event_kind, source_url)
                );
                CREATE TABLE IF NOT EXISTS archived_symbols (
                    archive_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    archived_at TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    decision_record TEXT,
                    source_values_json TEXT NOT NULL,
                    entity_identifier TEXT,
                    listing_start_date TEXT,
                    UNIQUE(symbol, archived_at, reason)
                );
                CREATE TABLE IF NOT EXISTS fact_values (
                    fact_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    field TEXT NOT NULL,
                    value REAL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    fetched TEXT NOT NULL,
                    method TEXT NOT NULL,
                    currency TEXT,
                    unit TEXT,
                    source_url TEXT,
                    used_on TEXT,
                    disclosure_date TEXT,
                    UNIQUE(symbol, field, as_of, fetched, source, method)
                );
                CREATE TABLE IF NOT EXISTS imported_valuation_snapshot (
                    snapshot_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    as_of TEXT NOT NULL,
                    current_price REAL,
                    currency TEXT,
                    pe_ttm REAL,
                    pb_mrq REAL,
                    ps_ttm REAL,
                    eps_ttm REAL,
                    peg REAL,
                    forecast_net_income_yoy REAL,
                    financial_basis TEXT NOT NULL,
                    remark TEXT NOT NULL,
                    source TEXT NOT NULL,
                    tier TEXT NOT NULL,
                    source_file TEXT NOT NULL,
                    row_number INTEGER NOT NULL,
                    fetched_at TEXT NOT NULL,
                    UNIQUE(symbol, as_of, source, source_file)
                );
                CREATE TABLE IF NOT EXISTS universe_confirmations (
                    report_id TEXT PRIMARY KEY,
                    confirmed_by TEXT NOT NULL,
                    confirmed_at TEXT NOT NULL,
                    record_count INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS identity_corrections (
                    correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    symbol TEXT NOT NULL,
                    previous_identifier TEXT,
                    corrected_identifier TEXT NOT NULL,
                    previous_listing_start_date TEXT,
                    corrected_listing_start_date TEXT,
                    reason TEXT NOT NULL,
                    corrected_at TEXT NOT NULL,
                    UNIQUE(symbol, previous_identifier, corrected_identifier)
                );
                """
            )
            self._ensure_column(connection, "symbols", "entity_identifier", "TEXT")
            self._ensure_column(connection, "symbols", "listing_start_date", "TEXT")
            self._ensure_column(
                connection, "symbols", "data_status",
                "TEXT NOT NULL DEFAULT 'DATA_AVAILABLE'",
            )
            self._ensure_column(connection, "symbols", "data_status_reason", "TEXT")
            self._ensure_column(connection, "symbols", "data_status_updated_at", "TEXT")
            self._ensure_column(connection, "archived_symbols", "entity_identifier", "TEXT")
            self._ensure_column(connection, "archived_symbols", "listing_start_date", "TEXT")

    @staticmethod
    def _ensure_column(connection: sqlite3.Connection, table: str, column: str, sql_type: str) -> None:
        existing = {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")

    def persist_calendar_fact(self, symbol: str, event_kind: str, fact: CalendarDateFact) -> None:
        if not isinstance(fact, CalendarDateFact):
            raise TypeError("calendar facts must be CalendarDateFact objects")
        if not event_kind.strip():
            raise ValueError("event_kind is required")
        with self.connect() as connection:
            if fact.date_type is CalendarDateType.ESTIMATED:
                connection.execute(
                    """
                    INSERT INTO calendar_estimates(
                        symbol,event_kind,event_date,source,tier,method,rationale,source_url,fetched_at
                    ) VALUES (?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(symbol,event_kind) DO UPDATE SET
                        event_date=excluded.event_date,source=excluded.source,tier=excluded.tier,
                        method=excluded.method,rationale=excluded.rationale,
                        source_url=excluded.source_url,fetched_at=excluded.fetched_at
                    """,
                    (
                        symbol, event_kind, fact.event_date.isoformat(), fact.source,
                        fact.tier.value, fact.method, fact.rationale, fact.source_url,
                        fact.fetched.isoformat(),
                    ),
                )
                return
            connection.execute(
                """
                INSERT OR IGNORE INTO calendar_actual(
                    symbol,event_kind,event_date,source,tier,method,source_url,
                    announcement_published_at,fetched_at
                ) VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    symbol, event_kind, fact.event_date.isoformat(), fact.source,
                    fact.tier.value, fact.method, fact.source_url,
                    fact.announcement_published_at.isoformat()
                    if fact.announcement_published_at else None,
                    fact.fetched.isoformat(),
                ),
            )
            estimate = connection.execute(
                "SELECT * FROM calendar_estimates WHERE symbol=? AND event_kind=?",
                (symbol, event_kind),
            ).fetchone()
            if estimate is not None:
                connection.execute(
                    """
                    INSERT INTO calendar_estimate_history(
                        symbol,event_kind,event_date,source,rationale,archived_at,archive_reason
                    ) VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        symbol, event_kind, estimate["event_date"], estimate["source"],
                        estimate["rationale"], fact.fetched.isoformat(),
                        "superseded_by_actual",
                    ),
                )
                connection.execute(
                    "DELETE FROM calendar_estimates WHERE symbol=? AND event_kind=?",
                    (symbol, event_kind),
                )
            if fact.announcement_published_at and fact.source_url:
                latency = (fact.fetched - fact.announcement_published_at).total_seconds() / 3600
                connection.execute(
                    """
                    INSERT OR REPLACE INTO disclosure_latency VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        symbol, event_kind, fact.source_url,
                        fact.announcement_published_at.isoformat(), fact.fetched.isoformat(),
                        latency, "PASS" if latency <= 24 else "LATE",
                    ),
                )

    def calendar_status(self, symbol: str, event_kind: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            actual = connection.execute(
                "SELECT *, 'ACTUAL' AS date_type FROM calendar_actual WHERE symbol=? AND event_kind=? ORDER BY event_date DESC LIMIT 1",
                (symbol, event_kind),
            ).fetchone()
            if actual is not None:
                return dict(actual)
            estimate = connection.execute(
                "SELECT *, 'ESTIMATED' AS date_type FROM calendar_estimates WHERE symbol=? AND event_kind=?",
                (symbol, event_kind),
            ).fetchone()
        return dict(estimate) if estimate is not None else None

    def record_disclosure_capture(
        self,
        symbol: str,
        event_kind: str,
        source_url: str,
        announcement_published_at: datetime,
        ingested_at: datetime,
        *,
        status: str,
    ) -> None:
        if announcement_published_at.tzinfo is None or ingested_at.tzinfo is None:
            raise ValueError("capture timestamps must be timezone-aware")
        latency = (ingested_at - announcement_published_at).total_seconds() / 3600
        with self.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO disclosure_latency VALUES (?,?,?,?,?,?,?)",
                (
                    symbol, event_kind, source_url,
                    announcement_published_at.isoformat(), ingested_at.isoformat(),
                    latency, status if latency <= 24 else f"LATE_{status}",
                ),
            )

    def supersede_estimate_before(
        self, symbol: str, event_kind: str, actual_date: date, *, archived_at: datetime
    ) -> bool:
        with self.connect() as connection:
            estimate = connection.execute(
                "SELECT * FROM calendar_estimates WHERE symbol=? AND event_kind=?",
                (symbol, event_kind),
            ).fetchone()
            if estimate is None or estimate["event_date"] > actual_date.isoformat():
                return False
            connection.execute(
                """INSERT INTO calendar_estimate_history(
                    symbol,event_kind,event_date,source,rationale,archived_at,archive_reason
                ) VALUES (?,?,?,?,?,?,?)""",
                (
                    symbol, event_kind, estimate["event_date"], estimate["source"],
                    estimate["rationale"], archived_at.isoformat(),
                    "event_realized_by_actual_disclosure",
                ),
            )
            connection.execute(
                "DELETE FROM calendar_estimates WHERE symbol=? AND event_kind=?",
                (symbol, event_kind),
            )
        return True

    def persist_value(
        self,
        symbol: str,
        field: str,
        value: Value,
        *,
        used_on: date | None = None,
        disclosure_date: date | None = None,
    ) -> int:
        if not isinstance(value, Value):
            raise TypeError("warehouse facts must be Value objects; bare scalars are forbidden")
        if value.source in {"AUG_excel", "watchlist_excel"}:
            raise ValueError(
                "imported watchlist snapshots are T3 comparison data and cannot enter fact_values"
            )
        if used_on is not None and disclosure_date is not None and used_on < disclosure_date:
            raise ValueError("PIT violation: fact used before its actual disclosure date")
        record = value.to_record()
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO fact_values(
                    symbol, field, value, source, tier, as_of, fetched, method,
                    currency, unit, source_url, used_on, disclosure_date
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    symbol, field, record["value"], record["source"], record["tier"],
                    record["as_of"], record["fetched"], record["method"],
                    record["currency"], record["unit"], record["source_url"],
                    used_on.isoformat() if used_on else None,
                    disclosure_date.isoformat() if disclosure_date else None,
                ),
            )
            return int(cursor.lastrowid)

    def persist_imported_valuation_snapshot(self, snapshot: Mapping[str, Any]) -> int:
        """Store AUG comparison values outside the authoritative fact layer."""

        if snapshot.get("source") != "AUG_excel" or snapshot.get("tier") != "T3":
            raise ValueError("imported valuation snapshots must be source=AUG_excel and tier=T3")
        required = {"symbol", "as_of", "source_file", "row_number", "financial_basis", "remark"}
        missing = sorted(key for key in required if key not in snapshot)
        if missing:
            raise ValueError(f"imported valuation snapshot missing fields: {missing}")
        fetched_at = datetime.now(timezone.utc).isoformat()
        fields = (
            "symbol", "as_of", "current_price", "currency", "pe_ttm", "pb_mrq",
            "ps_ttm", "eps_ttm", "peg", "forecast_net_income_yoy", "financial_basis",
            "remark", "source", "tier", "source_file", "row_number",
        )
        values = [snapshot.get(field) for field in fields]
        with self.connect() as connection:
            cursor = connection.execute(
                f"""
                INSERT INTO imported_valuation_snapshot({','.join(fields)},fetched_at)
                VALUES ({','.join('?' for _ in fields)},?)
                ON CONFLICT(symbol,as_of,source,source_file) DO UPDATE SET
                    current_price=excluded.current_price,currency=excluded.currency,
                    pe_ttm=excluded.pe_ttm,pb_mrq=excluded.pb_mrq,ps_ttm=excluded.ps_ttm,
                    eps_ttm=excluded.eps_ttm,peg=excluded.peg,
                    forecast_net_income_yoy=excluded.forecast_net_income_yoy,
                    financial_basis=excluded.financial_basis,remark=excluded.remark,
                    row_number=excluded.row_number,fetched_at=excluded.fetched_at
                """,
                (*values, fetched_at),
            )
            return int(cursor.lastrowid)

    def imported_valuation_snapshots(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM imported_valuation_snapshot ORDER BY financial_basis,symbol"
            ).fetchall()
        return [dict(row) for row in rows]

    def read_value(self, fact_id: int) -> Value:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM fact_values WHERE fact_id = ?", (fact_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"fact not found: {fact_id}")
        return Value.from_record(dict(row))

    def persist_disclosure_date(
        self, symbol: str, report_period: date, disclosure: Value
    ) -> None:
        if not isinstance(disclosure, Value):
            raise TypeError("disclosure must be a Value")
        if disclosure.value is None:
            raise ValueError("a null disclosure date cannot form the PIT baseline")
        with self.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO disclosure_dates VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    symbol, report_period.isoformat(), disclosure.as_of.isoformat(),
                    disclosure.source, disclosure.tier.value, disclosure.source_url,
                    disclosure.fetched.isoformat(),
                ),
            )

    def persist_data_version(
        self,
        symbol: str,
        field: str,
        value: Value,
        *,
        report_period: date | None,
        source_release: str,
        is_revision: bool,
    ) -> None:
        if not isinstance(value, Value):
            raise TypeError("versioned facts must be Value objects")
        if not source_release.strip():
            raise ValueError("source_release is required")
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO data_versions(
                    symbol, field, report_period, fetched_at, source_update_date,
                    source_release, is_revision, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    symbol, field, report_period.isoformat() if report_period else None,
                    value.fetched.isoformat(), value.as_of.isoformat(), source_release,
                    int(is_revision), json.dumps(value.to_record(), ensure_ascii=False),
                ),
            )

    def apply_universe(
        self,
        records: Iterable[UniverseRecord],
        *,
        report_id: str,
        confirmed_by: str,
        confirmed_at: datetime,
        configured_archives: Iterable[Mapping[str, Any]] = (),
    ) -> None:
        """Atomically activate the confirmed proposal and archive removals."""

        if confirmed_at.tzinfo is None:
            raise ValueError("confirmed_at must be timezone-aware")
        records = list(records)
        proposed = {item.symbol for item in records}
        with self.connect() as connection:
            if connection.execute(
                "SELECT 1 FROM universe_confirmations WHERE report_id = ?", (report_id,)
            ).fetchone():
                raise FileExistsError(f"universe report already applied: {report_id}")
            previous = connection.execute(
                "SELECT * FROM symbols WHERE status = 'ACTIVE'"
            ).fetchall()
            for row in previous:
                if row["symbol"] not in proposed:
                    connection.execute(
                        """INSERT OR IGNORE INTO archived_symbols(
                            symbol, archived_at, reason, decision_record, source_values_json,
                            entity_identifier, listing_start_date
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (
                            row["symbol"], confirmed_at.date().isoformat(),
                            "removed by confirmed GATE-0 universe sync", report_id,
                            row["source_values_json"], row["entity_identifier"],
                            row["listing_start_date"],
                        ),
                    )
                    connection.execute(
                        "UPDATE symbols SET status = 'ARCHIVED', updated_at = ? WHERE symbol = ?",
                        (confirmed_at.isoformat(), row["symbol"]),
                    )
            for item in records:
                connection.execute(
                    """
                    INSERT INTO symbols(
                        symbol, source_values_json, name, market, asset_type, watchers,
                        source_files_json, yfinance_symbol, status, resolution_type,
                        entity_id, entity_identifier, listing_start_date,
                        risk_flags_json, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE', ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(symbol) DO UPDATE SET
                        source_values_json=excluded.source_values_json,
                        name=excluded.name, market=excluded.market,
                        asset_type=excluded.asset_type, watchers=excluded.watchers,
                        source_files_json=excluded.source_files_json,
                        yfinance_symbol=excluded.yfinance_symbol, status='ACTIVE',
                        resolution_type=excluded.resolution_type,
                        entity_id=excluded.entity_id,
                        entity_identifier=excluded.entity_identifier,
                        listing_start_date=excluded.listing_start_date,
                        risk_flags_json=excluded.risk_flags_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        item.symbol, json.dumps(item.source_values, ensure_ascii=False),
                        item.name, item.market, item.asset_type, item.watcher_label,
                        json.dumps(item.source_files, ensure_ascii=False),
                        item.yfinance_symbol, item.resolution_type, item.entity_id,
                        item.entity_identifier, item.listing_start_date,
                        json.dumps(item.risk_flags, ensure_ascii=False),
                        confirmed_at.isoformat(),
                    ),
                )
            for item in configured_archives:
                connection.execute(
                    """INSERT OR IGNORE INTO archived_symbols(
                        symbol, archived_at, reason, decision_record, source_values_json,
                        entity_identifier, listing_start_date
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (
                        item["symbol"], item.get("archived_at", confirmed_at.date().isoformat()),
                        item.get("reason", "configured archive"), item.get("decision_record"),
                        json.dumps([item.get("source_value", item["symbol"])], ensure_ascii=False),
                        item.get("entity_identifier"), item.get("listing_start_date"),
                    ),
                )
            connection.execute(
                "INSERT INTO universe_confirmations VALUES (?, ?, ?, ?)",
                (report_id, confirmed_by, confirmed_at.isoformat(), len(records)),
            )

    def active_symbols(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM symbols WHERE status = 'ACTIVE' ORDER BY symbol"
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_data_status(
        self,
        symbol: str,
        data_status: str,
        *,
        reason: str | None,
        updated_at: datetime,
    ) -> None:
        """Record data availability without changing universe membership."""

        if data_status not in {"DATA_AVAILABLE", "PENDING_BACKFILL"}:
            raise ValueError(f"unsupported data status: {data_status}")
        if updated_at.tzinfo is None:
            raise ValueError("updated_at must be timezone-aware")
        if data_status == "PENDING_BACKFILL" and not reason:
            raise ValueError("pending backfill requires a reason")
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE symbols
                SET data_status=?, data_status_reason=?, data_status_updated_at=?
                WHERE symbol=? AND status='ACTIVE'
                """,
                (data_status, reason, updated_at.isoformat(), symbol),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"active symbol not found: {symbol}")

    def pending_backfill_symbols(self) -> list[str]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT symbol FROM symbols
                WHERE status='ACTIVE' AND data_status='PENDING_BACKFILL'
                ORDER BY symbol
                """
            ).fetchall()
        return [str(row["symbol"]) for row in rows]

    def reconcile_reference_identities(
        self,
        records: Iterable[UniverseRecord],
        *,
        corrected_at: datetime,
    ) -> list[str]:
        """Repair legacy stock identities assigned to configured reference assets."""

        if corrected_at.tzinfo is None:
            raise ValueError("corrected_at must be timezone-aware")
        corrected: list[str] = []
        with self.connect() as connection:
            for item in records:
                if item.asset_type not in {"INDEX", "FUTURES"}:
                    continue
                expected = f"REFERENCE:{item.symbol}"
                row = connection.execute(
                    "SELECT * FROM symbols WHERE symbol=? AND status='ACTIVE'",
                    (item.symbol,),
                ).fetchone()
                if row is None or row["entity_identifier"] == expected:
                    continue
                connection.execute(
                    """
                    INSERT OR IGNORE INTO identity_corrections(
                        symbol,previous_identifier,corrected_identifier,
                        previous_listing_start_date,corrected_listing_start_date,
                        reason,corrected_at
                    ) VALUES (?,?,?,?,?,?,?)
                    """,
                    (
                        item.symbol, row["entity_identifier"], expected,
                        row["listing_start_date"], item.listing_start_date,
                        "legacy stock identity assigned to configured reference asset",
                        corrected_at.isoformat(),
                    ),
                )
                connection.execute(
                    """
                    UPDATE symbols
                    SET entity_identifier=?, listing_start_date=?, updated_at=?
                    WHERE symbol=?
                    """,
                    (
                        expected, item.listing_start_date,
                        corrected_at.isoformat(), item.symbol,
                    ),
                )
                corrected.append(item.symbol)
        return corrected

    def append_price_row(
        self,
        market: str,
        symbol: str,
        trading_date: date,
        fields: Mapping[str, Value],
    ) -> Path:
        if not fields:
            raise ValueError("at least one price field is required")
        for field, value in fields.items():
            if not isinstance(value, Value):
                raise TypeError(f"price field {field} must be a Value")
            if value.as_of != trading_date:
                raise ValueError(f"price field {field} as_of does not match trading date")
        row: dict[str, Any] = {"date": pd.Timestamp(trading_date)}
        for field, value in fields.items():
            row[field] = value.value
            for key, metadata in value.to_record().items():
                if key != "value":
                    row[f"{field}__{key}"] = metadata
        target = self.warehouse_root / "prices" / market / f"{symbol}.parquet"
        target.parent.mkdir(parents=True, exist_ok=True)
        incoming = pd.DataFrame([row])
        existing = pd.read_parquet(target) if target.exists() else pd.DataFrame()
        combined = pd.concat([existing, incoming], ignore_index=True)
        combined = combined.sort_values("date").drop_duplicates("date", keep="last")
        combined.to_parquet(target, index=False)
        return target

    def migrate_phase0_prices(
        self,
        source: Path | str = Path("phase0_zero_cost/warehouse/parquet/market_data"),
        market_by_symbol: Mapping[str, str] | None = None,
    ) -> dict[str, int]:
        """Reuse Stage-0 files locally; this method never calls an external source."""

        source = Path(source)
        market_by_symbol = dict(market_by_symbol or {})
        copied = skipped = rows = 0
        for input_path in source.glob("*.parquet"):
            symbol = input_path.stem
            market = market_by_symbol.get(symbol) or _infer_market(symbol)
            target = self.warehouse_root / "prices" / market / input_path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            existing_columns = set(pd.read_parquet(target).columns) if target.exists() else set()
            if target.exists() and "close_raw__method" in existing_columns:
                skipped += 1
            else:
                frame = pd.read_parquet(input_path)
                imported_at = datetime.fromtimestamp(
                    input_path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
                dates = pd.to_datetime(frame["date"]).dt.date.astype(str)
                for field in [
                    name for name in frame.columns
                    if name.endswith(("_raw", "_qfq")) and name != "source"
                ]:
                    frame[f"{field}__source"] = frame.get("source", "phase0_import")
                    frame[f"{field}__tier"] = "T3"
                    frame[f"{field}__as_of"] = dates
                    frame[f"{field}__fetched"] = imported_at
                    frame[f"{field}__method"] = "market.price.phase0_migrated.v1"
                    frame[f"{field}__currency"] = _market_currency(market)
                    frame[f"{field}__unit"] = "currency/share" if "volume" not in field and "amount" not in field else "raw"
                    frame[f"{field}__source_url"] = None
                frame.to_parquet(target, index=False)
                copied += 1
            rows += len(pd.read_parquet(input_path, columns=["date"]))
        return {"copied_files": copied, "skipped_files": skipped, "rows_reused": rows}

    def migrate_phase0_facts(
        self,
        source_root: Path | str = Path("phase0_zero_cost/warehouse"),
        market_by_symbol: Mapping[str, str] | None = None,
    ) -> dict[str, int]:
        """Convert existing Stage-0 fact artifacts without any external refetch."""

        source_root = Path(source_root)
        market_by_symbol = dict(market_by_symbol or {})
        counts = {
            "financial_files": 0, "financial_rows": 0,
            "share_files": 0, "share_rows": 0,
            "valuation_files": 0, "valuation_rows": 0,
        }
        financial_root = source_root / "parquet" / "financials"
        for symbol_dir in financial_root.iterdir() if financial_root.exists() else ():
            if not symbol_dir.is_dir():
                continue
            long_frames = []
            for statement_path in symbol_dir.glob("*.parquet"):
                frame = pd.read_parquet(statement_path)
                if frame.empty or "index" not in frame:
                    continue
                long = frame.melt(
                    id_vars=["index"], var_name="report_period", value_name="value"
                )
                long.insert(0, "statement", statement_path.stem)
                long = long.rename(columns={"index": "line_item"})
                long["line_item"] = long["line_item"].astype(str)
                long["report_period"] = long["report_period"].astype(str)
                long["value"] = pd.to_numeric(long["value"], errors="coerce")
                long_frames.append(long)
            if not long_frames:
                continue
            output = pd.concat(long_frames, ignore_index=True)
            output["imported_from"] = "phase0_zero_cost"
            imported_at = datetime.fromtimestamp(
                max(path.stat().st_mtime for path in symbol_dir.glob("*.parquet")),
                tz=timezone.utc,
            ).isoformat()
            output["source"] = "phase0_financial_import"
            output["tier"] = "T3"
            output["as_of"] = output["report_period"]
            output["fetched"] = imported_at
            output["method"] = "financial.statement.phase0_migrated.v1"
            market = market_by_symbol.get(symbol_dir.name) or _infer_market(symbol_dir.name)
            target = self.warehouse_root / "financials" / market / f"{symbol_dir.name}.parquet"
            target.parent.mkdir(parents=True, exist_ok=True)
            output.to_parquet(target, index=False)
            counts["financial_files"] += 1
            counts["financial_rows"] += len(output)
        copies = (
            (source_root / "v2" / "share_history_a", "shares", "share"),
            (source_root / "v2" / "valuation_daily_a", "valuation", "valuation"),
        )
        for source_dir, destination, prefix in copies:
            for input_path in source_dir.glob("*.parquet") if source_dir.exists() else ():
                market = market_by_symbol.get(input_path.stem) or _infer_market(input_path.stem)
                target = self.warehouse_root / destination / market / input_path.name
                target.parent.mkdir(parents=True, exist_ok=True)
                frame = pd.read_parquet(input_path)
                frame["source"] = "akshare" if destination == "shares" else "phase0_derived"
                frame["tier"] = "T3"
                frame["fetched"] = datetime.fromtimestamp(
                    input_path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
                frame["method"] = (
                    "share_event.phase0_migrated.v1"
                    if destination == "shares" else "valuation.selfbuilt.phase0_migrated.v2"
                )
                frame.to_parquet(target, index=False)
                rows = len(frame)
                counts[f"{prefix}_files"] += 1
                counts[f"{prefix}_rows"] += rows
        return counts

    def refresh_duckdb(self) -> None:
        with duckdb.connect(str(self.duckdb_path)) as connection:
            connection.execute("CREATE SCHEMA IF NOT EXISTS warehouse")
            patterns = {
                "prices": self.warehouse_root / "prices" / "*" / "*.parquet",
                "financials": self.warehouse_root / "financials" / "*" / "*.parquet",
                "shares": self.warehouse_root / "shares" / "*" / "*.parquet",
                "valuation": self.warehouse_root / "valuation" / "*" / "*.parquet",
            }
            for name, pattern in patterns.items():
                if list(pattern.parent.parent.glob("*/*.parquet")):
                    escaped = str(pattern).replace("'", "''")
                    connection.execute(
                        f"CREATE OR REPLACE VIEW warehouse.{name} AS "
                        f"SELECT * FROM read_parquet('{escaped}', union_by_name=true, filename=true)"
                    )


def _infer_market(symbol: str) -> str:
    if symbol.endswith(".HK"):
        return "HK"
    if symbol.endswith((".SH", ".SZ", ".BJ")):
        return "CN"
    if symbol.startswith("^") or symbol.endswith(".GI"):
        return "INDEX"
    if symbol.endswith(".GFE"):
        return "FUTURE"
    if symbol.endswith("-USD"):
        return "CRYPTO"
    if symbol.endswith("=X"):
        return "FX"
    return "US"


def _market_currency(market: str) -> str | None:
    return {"CN": "CNY", "HK": "HKD", "US": "USD"}.get(market)
