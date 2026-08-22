# Synthetic watchlist fixtures

`SHEN.xlsx`, `WU.xlsx` and `AUG.xlsx` contain only invented names and format examples. They
exercise Wind suffixes, bare Hong Kong codes, indices, futures, ETFs, aliases,
archives, duplicate rows, cross-watcher merging and AUG valuation/basis fields. They contain no private
holdings, prices, recommendations or research records.

`ZESONG.xlsx` reproduces the seven membership rows explicitly approved in v6.0. Its
`135.1HK` value is retained only to test price/currency parsing; imported prices are T3
snapshots and the warehouse rejects them from the fact layer.
