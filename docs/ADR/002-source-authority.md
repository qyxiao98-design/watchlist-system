# ADR-002: Source Authority Before Convenience

- Status: Accepted
- Date: 2026-08-15

## Decision

T1 regulatory disclosures outrank T2 company IR, which outranks T3 aggregators. T4 media and community material may be retained only as an unverified research lead and must never enter scoring.

## Consequences

Every persisted number is wrapped in a provenance-bearing `Value`. Source routing is versioned in `config/sources.yaml`; unavailable data remains `null`.
