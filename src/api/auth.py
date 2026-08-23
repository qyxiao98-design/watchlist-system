"""GET-only authentication for local Basic Auth and Cloudflare Access."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
from dataclasses import dataclass

from fastapi import Request
from fastapi.responses import JSONResponse


@dataclass(frozen=True, slots=True)
class AuthSettings:
    username: str
    password_hash: str
    trust_cloudflare_access: bool
    cloudflare_emails: frozenset[str]

    @classmethod
    def from_env(cls) -> "AuthSettings":
        emails = frozenset(
            item.strip().lower()
            for item in os.getenv("WATCHLIST_CLOUDFLARE_EMAILS", "").split(",")
            if item.strip()
        )
        return cls(
            username=os.getenv("WATCHLIST_AUTH_USERNAME", ""),
            password_hash=os.getenv("WATCHLIST_AUTH_PASSWORD_HASH", ""),
            trust_cloudflare_access=os.getenv(
                "WATCHLIST_TRUST_CLOUDFLARE_ACCESS", "false"
            ).lower() == "true",
            cloudflare_emails=emails,
        )

    @property
    def configured(self) -> bool:
        return bool(
            (self.username and self.password_hash)
            or (self.trust_cloudflare_access and self.cloudflare_emails)
        )


def hash_password(password: str, *, salt: str, iterations: int = 210_000) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode(), salt.encode(), iterations
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hash_password(password, salt=salt, iterations=int(iterations)).split("$", 3)[3]
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(actual, expected)


def is_authenticated(request: Request, settings: AuthSettings) -> bool:
    if settings.trust_cloudflare_access:
        email = request.headers.get("cf-access-authenticated-user-email", "").lower()
        if email and email in settings.cloudflare_emails:
            return True

    authorization = request.headers.get("authorization", "")
    if not authorization.startswith("Basic "):
        return False
    try:
        decoded = base64.b64decode(authorization[6:]).decode("utf-8")
        username, password = decoded.split(":", 1)
    except (ValueError, UnicodeDecodeError):
        return False
    return hmac.compare_digest(username, settings.username) and verify_password(
        password, settings.password_hash
    )


def unauthorized() -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": "Authentication required"},
        headers={"WWW-Authenticate": 'Basic realm="Watchlist Research"'},
    )
