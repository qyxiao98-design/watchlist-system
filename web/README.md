# Watchlist Research Web

React/Vite read-only client for Part 5A. It contains no watchlist, portfolio, or
research data; every screen loads authenticated API responses at runtime.

```bash
pnpm install
pnpm build
```

The production build is served by `src.api.app` and remains behind the same
authentication middleware as the API.
