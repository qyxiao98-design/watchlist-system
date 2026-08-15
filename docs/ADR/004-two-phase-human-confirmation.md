# ADR 004: Two-Phase Human Confirmation

- Status: accepted
- Effective date: 2026-08-15

## Context

A human reviewer must see a persisted pre-execution report before approving a destructive or otherwise gated action. Accepting a reviewer name in the same call that performs checks permits approval before the evidence exists.

## Decision

`Gate.run()` performs checks, assigns a unique `report_id`, and writes immutable JSON and Markdown reports. For `requires_human=true`, it always returns `awaiting_human=true` and `may_proceed=false`.

`Gate.confirm()` accepts only an existing report ID. It validates the reviewer and timezone-aware timestamp, then writes a separate confirmation record containing SHA-256 hashes of the original report files. It never rewrites the original report. A second confirmation for the same report is rejected.

## Consequences

Automated callers cannot collapse preview and approval into one action. Consumers must retain the report ID between stages, and audit history remains append-only.
