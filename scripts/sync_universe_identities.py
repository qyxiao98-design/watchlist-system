#!/usr/bin/env python3
"""Refresh official identity snapshots before running GATE-0."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.ingest.identity import IdentityResolver
from src.ingest.universe import UniverseBuilder
from src.ingest.warehouse import Warehouse


def run() -> dict[str, int]:
    build = UniverseBuilder().build()
    enriched = IdentityResolver().enrich(build, refresh=False, retry_missing=True)
    corrected = Warehouse().reconcile_reference_identities(
        enriched.records, corrected_at=datetime.now(timezone.utc)
    )
    return {
        "symbols": len(enriched.records),
        "resolved": sum(item.entity_identifier is not None for item in enriched.records),
        "missing": sum(item.entity_identifier is None for item in enriched.records),
        "reference_identity_corrections": len(corrected),
    }


if __name__ == "__main__":
    print(run())
