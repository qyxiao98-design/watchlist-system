"""L0 watchlist ingestion with source-specific parsers and auditable normalization."""

from __future__ import annotations

import io
import math
import os
import re
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping
from xml.etree import ElementTree

import pandas as pd
import yaml


@dataclass(frozen=True, slots=True)
class ImportedValuationInput:
    as_of: str
    current_price: float | None
    currency: str | None
    pe_ttm: float | None
    pb_mrq: float | None
    ps_ttm: float | None
    eps_ttm: float | None
    peg: float | None
    forecast_net_income_yoy: float | None
    financial_basis: str
    remark: str


@dataclass(frozen=True, slots=True)
class UniverseInputRow:
    watcher: str
    source_file: str
    row_number: int
    source_value: str
    name: str
    snapshot_price: float | None = None
    snapshot_currency: str | None = None
    imported_valuation: ImportedValuationInput | None = None
    resolution_type: str | None = None
    resolution_note: str | None = None


@dataclass(frozen=True, slots=True)
class ImportedPriceSnapshot:
    symbol: str
    watcher: str
    source_file: str
    row_number: int
    current_price: float | None
    currency: str | None
    source: str = "watchlist_excel"
    tier: str = "T3"


@dataclass(frozen=True, slots=True)
class ImportedValuationSnapshot:
    symbol: str
    source_file: str
    row_number: int
    as_of: str
    source: str
    tier: str
    current_price: float | None
    currency: str | None
    pe_ttm: float | None
    pb_mrq: float | None
    ps_ttm: float | None
    eps_ttm: float | None
    peg: float | None
    forecast_net_income_yoy: float | None
    financial_basis: str
    remark: str


@dataclass(frozen=True, slots=True)
class UniverseRecord:
    symbol: str
    source_values: tuple[str, ...]
    name: str
    market: str
    asset_type: str
    watchers: tuple[str, ...]
    source_files: tuple[str, ...]
    yfinance_symbol: str | None
    resolution_type: str | None = None
    entity_id: str | None = None
    entity_identifier: str | None = None
    listing_start_date: str | None = None
    risk_flags: tuple[str, ...] = ()

    @property
    def watcher_label(self) -> str:
        return " / ".join(self.watchers)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["watcher_label"] = self.watcher_label
        return payload


@dataclass(slots=True)
class UniverseBuildResult:
    records: list[UniverseRecord]
    file_summaries: list[dict[str, Any]] = field(default_factory=list)
    invalid_rows: list[dict[str, Any]] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    alias_hits: list[dict[str, Any]] = field(default_factory=list)
    archived_hits: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[dict[str, Any]] = field(default_factory=list)
    inferred_items: list[dict[str, Any]] = field(default_factory=list)
    dual_listing_hits: list[dict[str, Any]] = field(default_factory=list)
    dual_listing_candidates: list[dict[str, Any]] = field(default_factory=list)
    identity_warnings: list[dict[str, Any]] = field(default_factory=list)
    imported_valuation_snapshots: list[ImportedValuationSnapshot] = field(default_factory=list)
    imported_price_snapshots: list[ImportedPriceSnapshot] = field(default_factory=list)
    non_tradable_watch: list[dict[str, Any]] = field(default_factory=list)

    @property
    def asset_type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self.records:
            counts[record.asset_type] = counts.get(record.asset_type, 0) + 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "records": [item.to_dict() for item in self.records],
            "file_summaries": self.file_summaries,
            "invalid_rows": self.invalid_rows,
            "duplicates": self.duplicates,
            "alias_hits": self.alias_hits,
            "archived_hits": self.archived_hits,
            "conflicts": self.conflicts,
            "inferred_items": self.inferred_items,
            "dual_listing_hits": self.dual_listing_hits,
            "dual_listing_candidates": self.dual_listing_candidates,
            "identity_warnings": self.identity_warnings,
            "imported_valuation_snapshots": [
                asdict(item) for item in self.imported_valuation_snapshots
            ],
            "imported_price_snapshots": [
                asdict(item) for item in self.imported_price_snapshots
            ],
            "non_tradable_watch": self.non_tradable_watch,
            "asset_type_counts": self.asset_type_counts,
            "total": len(self.records),
        }


def _raw_code(value: Any) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _read_excel(path: Path) -> pd.DataFrame:
    payload = path.read_bytes()
    try:
        return pd.read_excel(io.BytesIO(payload), dtype=object)
    except (TypeError, ValueError, KeyError, zipfile.BadZipFile):
        return _read_xlsx_xml(payload)


def _read_xlsx_xml(payload: bytes) -> pd.DataFrame:
    namespace = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in archive.namelist():
            root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
            shared_strings = [
                "".join(node.text or "" for node in item.iter(namespace + "t"))
                for item in root.findall(namespace + "si")
            ]
        sheets = sorted(
            name for name in archive.namelist()
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)
        )
        sheet = ElementTree.fromstring(archive.read(sheets[0]))
    rows: list[list[Any]] = []
    for row in sheet.findall(f".//{namespace}sheetData/{namespace}row"):
        values: dict[int, Any] = {}
        for cell in row.findall(namespace + "c"):
            column_match = re.match(r"([A-Z]+)", cell.get("r", "A1"))
            column = 0
            for character in column_match.group(1) if column_match else "A":
                column = column * 26 + ord(character) - 64
            column -= 1
            cell_type = cell.get("t")
            value_node = cell.find(namespace + "v")
            value: Any = "" if value_node is None else value_node.text or ""
            if cell_type == "s" and value:
                value = shared_strings[int(value)]
            elif cell_type == "inlineStr":
                value = "".join(node.text or "" for node in cell.iter(namespace + "t"))
            elif cell_type not in {"str", "inlineStr"} and value:
                try:
                    numeric = float(value)
                    value = int(numeric) if numeric.is_integer() else numeric
                except ValueError:
                    pass
            values[column] = value
        if values:
            rows.append([values.get(index, "") for index in range(max(values) + 1)])
    if not rows:
        return pd.DataFrame()
    width = max(len(row) for row in rows)
    header = [
        str(value).strip() or f"unnamed_{index + 1}"
        for index, value in enumerate(rows[0] + [""] * (width - len(rows[0])))
    ]
    body = [row + [""] * (width - len(row)) for row in rows[1:]]
    return pd.DataFrame(body, columns=header)


def parse_shen_wind(path: Path, watcher: str) -> list[UniverseInputRow]:
    """Parse the Wind export, including its snapshot price column."""

    frame = _read_excel(path)
    required = {"代码", "名称", "现价"}
    if not required.issubset({str(item).strip() for item in frame.columns}):
        raise ValueError(f"{path.name} is not a SHEN Wind export")
    rows: list[UniverseInputRow] = []
    for index, item in frame.iterrows():
        source_value = _raw_code(item.get("代码"))
        if not source_value or source_value.startswith("数据来源"):
            continue
        price_value = item.get("现价")
        try:
            snapshot_price = float(price_value) if str(price_value).strip() else None
        except (TypeError, ValueError):
            snapshot_price = None
        rows.append(UniverseInputRow(
            watcher=watcher,
            source_file=path.name,
            row_number=index + 2,
            source_value=source_value,
            name=str(item.get("名称") or "").strip(),
            snapshot_price=snapshot_price,
        ))
    return rows


def parse_wu_plain(path: Path, watcher: str) -> list[UniverseInputRow]:
    """Parse WU's plain code table; numeric codes are deliberately retained."""

    frame = _read_excel(path)
    columns = {str(item).strip(): item for item in frame.columns}
    if "Ticker" not in columns or "Stock name" not in columns:
        raise ValueError(f"{path.name} is not a WU plain-code export")
    rows: list[UniverseInputRow] = []
    for index, item in frame.iterrows():
        source_value = _raw_code(item.get(columns["Ticker"]))
        if not source_value:
            continue
        rows.append(UniverseInputRow(
            watcher=watcher,
            source_file=path.name,
            row_number=index + 2,
            source_value=source_value,
            name=str(item.get(columns["Stock name"]) or "").strip(),
        ))
    return rows


def _price_with_currency(value: Any) -> tuple[float | None, str | None]:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None, None
    text = str(value).strip().upper()
    if not text:
        return None, None
    match = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*([A-Z]{2,4})?", text)
    if not match:
        return None, None
    currency = match.group(2)
    if currency == "HK":
        currency = "HKD"
    return float(match.group(1)), currency


def parse_zesong_watchlist(path: Path, watcher: str) -> list[UniverseInputRow]:
    """Parse ZESONG's compact name/code/price worksheet."""

    frame = _read_excel(path)
    required = {"名称", "股票代码", "现价"}
    if not required.issubset({str(item).strip() for item in frame.columns}):
        raise ValueError(f"{path.name} is not a ZESONG watchlist export")
    rows: list[UniverseInputRow] = []
    for index, item in frame.iterrows():
        source_value = _raw_code(item.get("股票代码"))
        if not source_value:
            continue
        snapshot_price, snapshot_currency = _price_with_currency(item.get("现价"))
        rows.append(UniverseInputRow(
            watcher=watcher,
            source_file=path.name,
            row_number=index + 2,
            source_value=source_value,
            name=str(item.get("名称") or "").strip(),
            snapshot_price=snapshot_price,
            snapshot_currency=snapshot_currency,
        ))
    return rows


def _optional_number(value: Any) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "NA"}:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_aug_valuation(path: Path, watcher: str) -> list[UniverseInputRow]:
    """Parse AUG's TTM valuation snapshot without promoting it to trusted facts."""

    frame = _read_excel(path)
    required = {
        "序号", "名称", "代码", "市场", "现价", "货币", "PE(TTM)", "PB(MRQ)",
        "PS(TTM)", "EPS(TTM)", "PEG", "预测净利YoY(%)", "财报基准", "备注",
    }
    if not required.issubset({str(item).strip() for item in frame.columns}):
        raise ValueError(f"{path.name} is not an AUG valuation export")
    as_of = datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    rows: list[UniverseInputRow] = []
    for index, item in frame.iterrows():
        source_value = _raw_code(item.get("代码"))
        if not source_value:
            continue
        imported = ImportedValuationInput(
            as_of=as_of,
            current_price=_optional_number(item.get("现价")),
            currency=str(item.get("货币") or "").strip() or None,
            pe_ttm=_optional_number(item.get("PE(TTM)")),
            pb_mrq=_optional_number(item.get("PB(MRQ)")),
            ps_ttm=_optional_number(item.get("PS(TTM)")),
            eps_ttm=_optional_number(item.get("EPS(TTM)")),
            peg=_optional_number(item.get("PEG")),
            forecast_net_income_yoy=_optional_number(item.get("预测净利YoY(%)")),
            financial_basis=str(item.get("财报基准") or "").strip(),
            remark=str(item.get("备注") or "").strip(),
        )
        rows.append(UniverseInputRow(
            watcher=watcher,
            source_file=path.name,
            row_number=index + 2,
            source_value=source_value,
            name=str(item.get("名称") or "").strip(),
            snapshot_price=imported.current_price,
            imported_valuation=imported,
        ))
    return rows


class UniverseBuilder:
    """Build the proposed active universe without mutating production state."""

    def __init__(
        self,
        config_path: Path | str = Path("config/universe.yaml"),
        dual_listings_path: Path | str = Path("config/dual_listings.yaml"),
        input_dir: Path | str | None = None,
        file_overrides: Mapping[str, Path | str] | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.dual_listings_path = Path(dual_listings_path)
        self.config = yaml.safe_load(self.config_path.read_text(encoding="utf-8"))
        self.dual_config = yaml.safe_load(self.dual_listings_path.read_text(encoding="utf-8"))
        self.explicit_input_dir = input_dir is not None
        self.input_dir = self._resolve_input_dir(input_dir)
        self.file_overrides = {
            str(label): Path(path).expanduser().resolve()
            for label, path in (file_overrides or {}).items()
        }

    def _resolve_input_dir(self, input_dir: Path | str | None) -> Path:
        if input_dir is not None:
            return Path(input_dir).expanduser().resolve()
        directory_config = self.config.get("input_directory", {})
        environment_variable = str(
            directory_config.get("environment_variable", "WATCHLIST_INPUT_DIR")
        )
        configured = os.environ.get(environment_variable)
        if configured:
            candidate = Path(configured).expanduser()
        else:
            candidate = Path(str(directory_config.get("default_relative_path", "inputs")))
        if not candidate.is_absolute():
            candidate = self.config_path.resolve().parent.parent / candidate
        return candidate.resolve()

    def _input_path(self, label: str, file_config: Mapping[str, Any]) -> Path:
        if label in self.file_overrides:
            return self.file_overrides[label]
        environment_variable = file_config.get("path_environment_variable")
        configured_path = (
            os.environ.get(str(environment_variable))
            if environment_variable else None
        ) or str(file_config["path"])
        path = Path(configured_path).expanduser()
        return path if path.is_absolute() else self.input_dir / path

    def build(self) -> UniverseBuildResult:
        result = UniverseBuildResult(records=[])
        input_rows: list[UniverseInputRow] = []
        for label, file_config in self.config["files"].items():
            path = self._input_path(str(label), file_config)
            try:
                parser = {
                    "aug_valuation": parse_aug_valuation,
                    "shen_wind": parse_shen_wind,
                    "wu_plain": parse_wu_plain,
                    "zesong_watchlist": parse_zesong_watchlist,
                }[file_config["parser"]]
                rows = parser(path, str(file_config["watcher"]))
                if not rows:
                    raise ValueError("file contains no security rows")
                input_rows.extend(rows)
                result.file_summaries.append({
                    "label": label,
                    "path": str(path),
                    "source_file": path.name,
                    "row_count": len(rows),
                    "readable": True,
                    "error": None,
                })
            except Exception as exc:
                result.file_summaries.append({
                    "label": label,
                    "path": str(path),
                    "source_file": path.name,
                    "row_count": 0,
                    "readable": False,
                    "error": f"{type(exc).__name__}: {exc}",
                })

        for watcher, manual_config in self.config.get("manual_entries", {}).items():
            for index, item in enumerate(manual_config.get("rows", ()), start=1):
                input_rows.append(UniverseInputRow(
                    watcher=str(watcher),
                    source_file=str(manual_config["source_file"]),
                    row_number=index,
                    source_value=str(item["source_value"]),
                    name=str(item["name"]),
                    resolution_type=item.get("resolution_type"),
                    resolution_note=item.get("note"),
                ))
        result.non_tradable_watch = [
            dict(item) for item in self.config.get("non_tradable_watch", ())
        ]

        grouped: dict[str, list[tuple[UniverseInputRow, dict[str, Any]]]] = {}
        source_seen: set[tuple[str, str]] = set()
        for row in input_rows:
            try:
                canonical, resolution = self._normalize(row.source_value)
            except ValueError as exc:
                result.invalid_rows.append({**asdict(row), "error": str(exc)})
                continue
            if row.resolution_type:
                resolution = {
                    **resolution,
                    "resolution_type": row.resolution_type,
                    "note": row.resolution_note or "manual universe decision",
                }
            if resolution.get("resolution_type") == "INFERRED":
                result.inferred_items.append({
                    "watcher": row.watcher,
                    "source_value": row.source_value,
                    "resolved_to": canonical,
                    **resolution,
                })
            archive = self.config.get("symbol_resolutions", {}).get("archived", {}).get(canonical)
            if archive:
                result.archived_hits.append({
                    **asdict(row),
                    "symbol": canonical,
                    "archived_at": archive["archived_at"],
                    "reason": archive["reason"],
                    "warning": f"该标的曾于 {archive['archived_at']} 被移出",
                })
                continue
            if row.imported_valuation is not None:
                result.imported_valuation_snapshots.append(ImportedValuationSnapshot(
                    symbol=canonical,
                    source_file=row.source_file,
                    row_number=row.row_number,
                    source="AUG_excel",
                    tier="T3",
                    **asdict(row.imported_valuation),
                ))
            if row.watcher == "ZESONG":
                result.imported_price_snapshots.append(ImportedPriceSnapshot(
                    symbol=canonical,
                    watcher=row.watcher,
                    source_file=row.source_file,
                    row_number=row.row_number,
                    current_price=row.snapshot_price,
                    currency=row.snapshot_currency,
                ))
            key = (row.watcher, canonical)
            if key in source_seen:
                result.duplicates.append({
                    "watcher": row.watcher,
                    "symbol": canonical,
                    "source_value": row.source_value,
                    "row_number": row.row_number,
                    "action": "deduplicated",
                })
            source_seen.add(key)
            grouped.setdefault(canonical, []).append((row, resolution))
            if resolution:
                result.alias_hits.append({
                    "watcher": row.watcher,
                    "source_value": row.source_value,
                    "resolved_to": canonical,
                    **resolution,
                })

        entities = self._entity_map()
        watcher_order = list(self.config["membership"]["watcher_order"])
        for symbol, items in grouped.items():
            rows = [item[0] for item in items]
            resolutions = [item[1] for item in items if item[1]]
            watchers = tuple(sorted({item.watcher for item in rows}, key=watcher_order.index))
            name = next((item.name for item in rows if item.name), symbol)
            correction = self.config.get("symbol_resolutions", {}).get("name_corrections", {}).get(symbol)
            if correction:
                name = correction["verified_name"]
            market = self._market(symbol)
            asset_type = self._asset_type(symbol)
            flags: list[str] = []
            if symbol in self.config["normalization"].get("risk_warning_symbols", []):
                flags.append("RISK_WARNING_STOCK")
            resolution_type = next(
                (item.get("resolution_type") for item in resolutions if item.get("resolution_type")),
                correction.get("resolution_type") if correction else None,
            )
            if resolution_type == "INFERRED":
                flags.append("INFERRED_SYMBOL")
            record = UniverseRecord(
                symbol=symbol,
                source_values=tuple(dict.fromkeys(item.source_value for item in rows)),
                name=name,
                market=market,
                asset_type=asset_type,
                watchers=watchers,
                source_files=tuple(dict.fromkeys(item.source_file for item in rows)),
                yfinance_symbol=self._yfinance_symbol(symbol, market),
                resolution_type=resolution_type,
                entity_id=entities.get(symbol),
                risk_flags=tuple(flags),
            )
            result.records.append(record)

        result.records.sort(key=lambda item: (item.asset_type, item.market, item.symbol))
        active_symbols = {item.symbol for item in result.records}
        result.conflicts = [
            {"symbol": symbol, **details}
            for symbol, details in self.config.get("known_unresolved_conflicts", {}).items()
            if symbol in active_symbols
        ]
        aliases = self.config.get("symbol_resolutions", {}).get("aliases", {})
        configured_inferences = [
            {"source_value": source, "resolved_to": item["resolved_to"], **item}
            for source, item in aliases.items()
            if item.get("resolution_type") == "INFERRED" and item["resolved_to"] in active_symbols
        ]
        seen_inferences = {
            (item.get("source_value"), item.get("resolved_to"))
            for item in result.inferred_items
        }
        result.inferred_items.extend(
            item for item in configured_inferences
            if (item.get("source_value"), item.get("resolved_to")) not in seen_inferences
        )
        result.dual_listing_hits, result.dual_listing_candidates = self._dual_listing_results(active_symbols)
        return result

    def _normalize(self, raw: str) -> tuple[str, dict[str, Any]]:
        value = raw.upper().replace(" ", "").replace("HKEX:", "").replace("HK:", "")
        aliases = self.config.get("symbol_resolutions", {}).get("aliases", {})
        if value in aliases:
            resolution = dict(aliases[value])
            return str(resolution["resolved_to"]), resolution
        if value.endswith(".O"):
            value = value[:-2]
        if value.endswith(".HK"):
            head = value[:-3]
            if not head.isdigit():
                raise ValueError(f"invalid HK code: {raw}")
            return (head.lstrip("0") or "0").zfill(4) + ".HK", {}
        if re.fullmatch(r"HK\d{1,5}", value):
            head = value[2:]
            return (head.lstrip("0") or "0").zfill(4) + ".HK", {}
        if re.fullmatch(r"\d{1,5}", value):
            return value.zfill(int(self.config["normalization"]["rules"]["hk_zero_pad_width"])) + ".HK", {}
        if re.fullmatch(r"\d{6}", value):
            exchange = "SH" if value.startswith(("5", "6")) else "SZ" if value.startswith(("0", "3")) else None
            if exchange is None:
                raise ValueError(f"cannot infer A-share exchange: {raw}")
            return f"{value}.{exchange}", {
                "resolution_type": "INFERRED",
                "note": f"A-share exchange inferred from first digit: {value[0]}→{exchange}",
            }
        if re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", value):
            return value, {}
        if re.fullmatch(r"[A-Z0-9]+\.(GI|GFE)", value):
            return value, {}
        if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,14}", value):
            return value, {}
        raise ValueError(f"cannot normalize symbol: {raw}")

    def _market(self, symbol: str) -> str:
        if symbol in self.config["normalization"].get("crypto_symbols", []):
            return "CRYPTO"
        if symbol.endswith(".HK"):
            return "HK"
        if symbol.endswith((".SH", ".SZ", ".BJ")):
            return "CN"
        if symbol.endswith(".GI"):
            return "INDEX"
        if symbol.endswith(".GFE"):
            return "FUTURE"
        return "US"

    def _asset_type(self, symbol: str) -> str:
        normalization = self.config["normalization"]
        if symbol in normalization.get("crypto_symbols", []):
            return "CRYPTO"
        if symbol in normalization.get("index_symbols", {}):
            return "INDEX"
        if symbol in normalization.get("futures_symbols", []):
            return "FUTURES"
        if symbol in normalization.get("etf_symbols", []):
            return "ETF"
        return "STOCK"

    def _yfinance_symbol(self, symbol: str, market: str) -> str | None:
        mapped = self.config["normalization"].get("index_symbols", {}).get(symbol)
        if mapped:
            return mapped
        if market in {"HK", "US", "CRYPTO"}:
            return symbol
        return None

    def _entity_map(self) -> dict[str, str]:
        entity_map: dict[str, str] = {}
        for entity_id, item in self.dual_config.get("entities", {}).items():
            for listing in item.get("listings", []):
                symbol = listing["symbol"] if isinstance(listing, Mapping) else listing
                entity_map[str(symbol)] = entity_id
        return entity_map

    def _dual_listing_results(
        self, active_symbols: set[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        hits: list[dict[str, Any]] = []
        for entity_id, item in self.dual_config.get("entities", {}).items():
            symbols = [
                str(listing["symbol"] if isinstance(listing, Mapping) else listing)
                for listing in item.get("listings", [])
            ]
            present = [symbol for symbol in symbols if symbol in active_symbols]
            if present:
                hits.append({
                    "entity_id": entity_id,
                    "entity_name": item["entity_name"],
                    "configured_listings": symbols,
                    "present_listings": present,
                    "status": item.get("status", "CONFIRMED"),
                })
        candidates = []
        configured_candidates = self.dual_config.get("screening_candidates", [])
        for item in configured_candidates:
            symbols = list(item.get("possible_listings", []))
            present = [symbol for symbol in symbols if symbol in active_symbols]
            candidates.append({**item, "present_listings": present})
        for entity_id, item in self.dual_config.get(
            "screened_counterparts_not_in_current_pool", {}
        ).items():
            candidates.append({"entity_id": entity_id, **item})
        return hits, candidates


def record_maps(records: Iterable[UniverseRecord]) -> list[Mapping[str, Any]]:
    """Expose records to the generic gate contract without losing structure."""

    return [item.to_dict() for item in records]
