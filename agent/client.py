"""The claim agent's HTTP client for bookkeeping and the direct route."""

from __future__ import annotations

import os

import httpx

BACKEND_URL = "http://localhost:8000"


def backend() -> httpx.Client:
    """Return a client for the UnderCover backend."""
    headers = {}
    key = os.getenv("UNDERCOVER_API_KEY", "")
    if key:
        headers["X-API-Key"] = key
    return httpx.Client(base_url=BACKEND_URL, timeout=60, headers=headers)
