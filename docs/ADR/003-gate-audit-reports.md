# ADR-003: Every Gate Run Leaves Two Audit Records

- Status: Accepted
- Date: 2026-08-15

## Decision

Every gate execution writes equivalent JSON and Markdown reports, including all-pass runs. The result contains named checks, matched identifiers, G-7 failure counts, the action taken, and human-confirmation state.

## Consequences

Runtime gate reports are local artifacts and ignored by Git. A synthetic report is committed only as an implementation example.
