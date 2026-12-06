"""The backend's only way to call the agent's service."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)


def agent_url() -> str:
    """Return the address of the agent's service."""
    return os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")


def notify_agent(claim_id: str) -> None:
    """Ask the agent to carry on a claim. The sign-off stands if it can't be reached."""
    try:
        httpx.post(f"{agent_url()}/claims/{claim_id}/resume", timeout=5)
    except httpx.HTTPError as exc:
        logger.warning("The agent could not be reached for %s: %s", claim_id, exc)


def ask_agent(path: str, body: dict[str, Any]) -> None:
    """Forward a start request to the agent's service. This writes no run."""
    try:
        response = httpx.post(f"{agent_url()}{path}", json=body, timeout=5)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="The agent isn't running.") from exc
    if response.status_code == httpx.codes.CONFLICT:
        detail = "A run is already going."
        if response.headers.get("content-type", "").startswith("application/json"):
            detail = str(response.json().get("detail", detail))
        raise HTTPException(status_code=409, detail=detail)
    if response.is_error:
        raise HTTPException(status_code=503, detail="The agent isn't running.")


def request_run(claim_id: str) -> None:
    """Ask the agent's service to work one claim."""
    try:
        httpx.post(f"{agent_url()}/claims/{claim_id}/run", timeout=5)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=503, detail="The agent isn't running.") from exc
