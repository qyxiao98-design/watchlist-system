"""FastAPI application exposing only authenticated GET endpoints."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles

from src.api.auth import AuthSettings, is_authenticated, unauthorized
from src.api.store import FileReadOnlyStore, ResearchStore, assert_no_bare_floats


def create_app(
    *,
    store: ResearchStore | None = None,
    auth: AuthSettings | None = None,
    web_dist: Path | str = Path("web/dist"),
) -> FastAPI:
    research = store or FileReadOnlyStore()
    settings = auth or AuthSettings.from_env()
    app = FastAPI(title="Watchlist Research Read-Only API", version="5A")

    @app.middleware("http")
    async def require_authentication(request: Request, call_next):
        if not settings.configured or not is_authenticated(request, settings):
            return unauthorized()
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        return response

    def checked(payload):
        assert_no_bare_floats(payload)
        return payload

    @app.get("/api/universe")
    def universe():
        return checked(research.universe())

    @app.get("/api/symbol/{code}")
    def symbol(code: str):
        payload = research.symbol(code)
        if payload is None:
            raise HTTPException(status_code=404, detail="Symbol not found")
        return checked(payload)

    @app.get("/api/portfolio")
    def portfolio():
        return checked(research.portfolio())

    @app.get("/api/earnings/calendar")
    def earnings_calendar():
        return checked(research.earnings_calendar())

    @app.get("/api/earnings/quadrant")
    def earnings_quadrant():
        return checked(research.earnings_quadrant())

    @app.get("/api/health")
    def health():
        return checked(research.health())

    dist = Path(web_dist)
    if dist.exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


app = create_app()
