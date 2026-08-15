# ADR-001: Fixed Technology Stack

- Status: Accepted
- Date: 2026-08-15

## Decision

Use Python 3.11+, Parquet with DuckDB for analytical data, SQLite WAL for transactional research records, FastAPI for the API, React with Vite and PWA support for the web client, `launchd` for local scheduling, Cloudflare Tunnel for authenticated external access, and Docker as the data/Web service boundary.

## Consequences

Part 1 defines interfaces and configuration only. Later parts must not replace these choices without a superseding ADR and human approval.
