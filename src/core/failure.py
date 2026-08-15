"""Canonical source and field availability classifications from global rule G-7."""

from enum import StrEnum


class FailureClass(StrEnum):
    """Mutually exclusive availability states used across the pipeline."""

    DATA_AVAILABLE = "DATA_AVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    DATA_UNAVAILABLE = "DATA_UNAVAILABLE"
    BLOCKED = "BLOCKED"
    SYMBOL_INVALID = "SYMBOL_INVALID"
    NOT_TESTED = "NOT_TESTED"
    CHECK_ERROR = "CHECK_ERROR"
