# ADR 005: Holdings-Derived Factor Taxonomy

- Status: accepted
- Effective date: 2026-08-15

## Context

The scoring framework serves a defined watchlist whose material exposures include digital-asset companies, pre-profit frontier technology, pre-profit biotech, and cyclical agriculture. A generic sector taxonomy loses the valuation rules that make those exposures comparable.

## Decision

The ten factor templates follow the holdings-derived categories in `config/factors/README.md`. T2 and T10 retain their required subprofiles. Generic taxonomies may be stored later as descriptive metadata, but they cannot replace the factor-template classification.

Every template exposes `disabled_factors`. Part 3 must use that field to turn off inapplicable factors rather than forcing a conventional valuation model onto the company.

## Consequences

Template identity is a governed methodology choice. Any future naming, grouping, or field-semantic change requires an explicit deviation statement and human approval before implementation.
