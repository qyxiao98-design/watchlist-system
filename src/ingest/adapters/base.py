"""Shared adapter contract, serial rate limiting, retry, and circuit breaking."""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Callable, Mapping, Sequence

from src.core.failure import FailureClass
from src.core.value import Tier, Value


class HealthState(StrEnum):
    HEALTHY = "HEALTHY"
    DEGRADED = "DEGRADED"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class HealthStatus:
    source_id: str
    state: HealthState
    requests_attempted: int
    successes: int
    rate_limited: int
    last_error: str | None = None


class SourceError(RuntimeError):
    def __init__(self, message: str, failure_class: FailureClass) -> None:
        super().__init__(message)
        self.failure_class = failure_class


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    concurrency: int
    min_interval_seconds: float
    jitter_seconds: tuple[float, float]
    max_retries: int
    backoff: str

    @classmethod
    def from_mapping(cls, item: Mapping[str, Any]) -> RateLimitPolicy:
        jitter = item.get("jitter_seconds", (0.0, 0.0))
        return cls(
            concurrency=int(item["concurrency"]),
            min_interval_seconds=float(item["min_interval_seconds"]),
            jitter_seconds=(float(jitter[0]), float(jitter[1])),
            max_retries=int(item["max_retries"]),
            backoff=str(item.get("backoff", "exponential")),
        )


class Adapter:
    """All providers return per-symbol Value or None and never abort a batch."""

    source_id: str
    tier: Tier

    def __init__(
        self,
        source_id: str,
        tier: Tier,
        rate_limit: Mapping[str, Any],
        *,
        blocked_threshold: int = 100,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        random_uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        self.source_id = source_id
        self.tier = tier
        self.policy = RateLimitPolicy.from_mapping(rate_limit)
        if self.policy.concurrency != 1:
            raise ValueError("same-source concurrency must be exactly one")
        self.blocked_threshold = blocked_threshold
        self.sleeper = sleeper
        self.clock = clock
        self.random_uniform = random_uniform
        self._lock = threading.Lock()
        self._last_call = 0.0
        self.requests_attempted = 0
        self.successes = 0
        self.rate_limited = 0
        self.last_error: str | None = None
        self.circuit_failure: FailureClass | None = None
        self.failures: dict[str, FailureClass] = {}

    def fetch(
        self, symbols: Sequence[str], field: str, **kwargs: Any
    ) -> dict[str, Value | None]:
        results: dict[str, Value | None] = {}
        for symbol in symbols:
            if self.circuit_failure is FailureClass.BLOCKED:
                results[symbol] = None
                self.failures[symbol] = FailureClass.BLOCKED
                continue
            value = self._fetch_with_policy(symbol, field, **kwargs)
            results[symbol] = value
        return results

    def _fetch_with_policy(self, symbol: str, field: str, **kwargs: Any) -> Value | None:
        last_failure = FailureClass.DATA_UNAVAILABLE
        for attempt in range(self.policy.max_retries + 1):
            try:
                with self._lock:
                    self._wait()
                    self.requests_attempted += 1
                    value = self.fetch_one(symbol, field, **kwargs)
                    self._last_call = self.clock()
                if not isinstance(value, Value):
                    raise TypeError(f"{self.source_id} returned a non-Value fact")
                self.successes += 1
                self.failures.pop(symbol, None)
                return value
            except Exception as exc:
                self._last_call = self.clock()
                failure = classify_exception(exc)
                last_failure = failure
                self.last_error = f"{type(exc).__name__}: {exc}"
                if failure is FailureClass.RATE_LIMITED:
                    self.rate_limited += 1
                if self.requests_attempted > self.blocked_threshold and self.successes == 0:
                    self.circuit_failure = FailureClass.BLOCKED
                    last_failure = FailureClass.BLOCKED
                    break
                if isinstance(exc, SourceError) and failure in {
                    FailureClass.DATA_UNAVAILABLE,
                    FailureClass.SYMBOL_INVALID,
                    FailureClass.NOT_TESTED,
                    FailureClass.BLOCKED,
                }:
                    break
                if failure not in {FailureClass.RATE_LIMITED, FailureClass.DATA_UNAVAILABLE}:
                    break
                if attempt < self.policy.max_retries:
                    delay = 2**attempt if self.policy.backoff == "exponential" else 1.0
                    self.sleeper(delay)
        self.failures[symbol] = last_failure
        return None

    def _wait(self) -> None:
        jitter = self.random_uniform(*self.policy.jitter_seconds)
        delay = self.policy.min_interval_seconds + jitter - (self.clock() - self._last_call)
        if delay > 0:
            self.sleeper(delay)

    def fetch_one(self, symbol: str, field: str, **kwargs: Any) -> Value:
        raise NotImplementedError

    def health_check(self) -> HealthStatus:
        if self.circuit_failure is FailureClass.BLOCKED:
            state = HealthState.BLOCKED
        elif self.last_error:
            state = HealthState.DEGRADED
        else:
            state = HealthState.HEALTHY
        return HealthStatus(
            source_id=self.source_id,
            state=state,
            requests_attempted=self.requests_attempted,
            successes=self.successes,
            rate_limited=self.rate_limited,
            last_error=self.last_error,
        )


def classify_exception(exc: Exception) -> FailureClass:
    if isinstance(exc, SourceError):
        return exc.failure_class
    message = f"{type(exc).__name__}: {exc}".lower()
    if "429" in message or "rate limit" in message or "too many requests" in message:
        return FailureClass.RATE_LIMITED
    if "403" in message or "blocked" in message or "forbidden" in message:
        return FailureClass.BLOCKED
    if "404" in message or "invalid symbol" in message:
        return FailureClass.SYMBOL_INVALID
    if isinstance(exc, (TypeError, ValueError)) and "non-value" in message:
        return FailureClass.CHECK_ERROR
    return FailureClass.DATA_UNAVAILABLE


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
