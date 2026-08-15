# GATE-X Gate Report Template

- Report ID: `<unique report_id>`
- Gate version: `<version>`
- Executed: `<timezone-aware timestamp>`
- Input items: `<count>`
- Sources: `<source list>`
- Time range: `<start> to <end>`
- Action: `PASS | BLOCK | DEGRADE | FLAG`
- Requires human: `true | false`
- Awaiting human: `true | false`
- Passed checks: `<passed> / <total>`

## Checks

| Rule | Result | Failure class | Matched items | Detail |
|---|---|---|---|---|
| `<named rule>` | `PASS/FAIL` | `<G-7 state>` | `<identifiers>` | `<traceable detail>` |

## Failure Classification

Only failure states are listed, including zero counts. `DATA_AVAILABLE` is shown through the passed-check count and must not appear in this section. Checker implementation failures use `CHECK_ERROR`, never `DATA_UNAVAILABLE`.

## Human Confirmation

Confirmed by: `<name or pending / not required>`

For a human gate, the initial report remains pending and immutable. Confirmation must reference its `report_id` and be stored as a separate append-only record containing the original report hashes.
