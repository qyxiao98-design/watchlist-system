"""Authenticated, read-only HTTP boundary for the research pipeline."""

from src.api.app import create_app

__all__ = ["create_app"]
