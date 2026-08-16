"""Adapter registry built only from the audited source configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from src.ingest.adapters.base import Adapter, HealthState, HealthStatus, SourceError
from src.ingest.adapters.market import (
    AkshareAdapter,
    FinnhubAdapter,
    MootdxAdapter,
    YahooChartAdapter,
    YahooFundamentalsAdapter,
    enforce_yahoo_boundary,
)
from src.ingest.adapters.official import (
    CninfoAdapter,
    CompanyIRAdapter,
    HkexNewsAdapter,
    SecEdgarAdapter,
)


def build_adapters(config_path: Path | str = Path("config/sources.yaml")) -> dict[str, Adapter]:
    config = yaml.safe_load(Path(config_path).read_text(encoding="utf-8"))
    limits = config["rate_limits"]
    threshold = int(config["policies"]["blocked_after_zero_success_requests"])
    common = {"blocked_threshold": threshold}
    adapters: dict[str, Adapter] = {
        "mootdx": MootdxAdapter(limits["mootdx"], **common),
        "akshare": AkshareAdapter("akshare", limits["akshare"], **common),
        "akshare_sina": AkshareAdapter("akshare_sina", limits["akshare_sina"], **common),
        "akshare_sina_hk": AkshareAdapter("akshare_sina_hk", limits["akshare_sina_hk"], **common),
        "akshare_sina_us": AkshareAdapter("akshare_sina_us", limits["akshare_sina_us"], **common),
        "yahoo_chart": YahooChartAdapter(limits["yahoo_chart"], **common),
        "yahoo_fundamentals_timeseries": YahooFundamentalsAdapter(limits["yahoo_fundamentals_timeseries"], **common),
        "finnhub": FinnhubAdapter(limits["finnhub"], **common),
        "sec_edgar": SecEdgarAdapter(limits["sec_edgar"], **common),
        "hkexnews": HkexNewsAdapter(limits["hkexnews"], **common),
        "cninfo": CninfoAdapter(limits["cninfo"], **common),
        "company_ir": CompanyIRAdapter(limits["company_ir"], **common),
        "company_disclosure": CompanyIRAdapter(
            limits["company_disclosure"], source_id="company_disclosure", **common
        ),
    }
    return adapters


__all__ = [
    "Adapter", "HealthState", "HealthStatus", "SourceError", "build_adapters",
    "enforce_yahoo_boundary",
]
