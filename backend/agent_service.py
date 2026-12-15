"""The backend's only way to call the agent."""

from __future__ import annotations

import json
import logging
import os
import uuid
from http import HTTPStatus
from typing import Any

import boto3
import httpx
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.exceptions import ConnectionError as BotocoreConnectionError
from fastapi import HTTPException

logger = logging.getLogger(__name__)
_TIMEOUT = 10
_CONNECT_TIMEOUT = 5
_READ_TIMEOUT = 20
_DOWN = "The agent isn't running."
_RELOAD = "Reload the page to see whether it went through."
_PATHS = {
    "/dispatches": "start_dispatch",
    "/evaluations": "start_evaluation",
    "/rounds": "start_round",
}
_ROUND_ACTIONS = {
    "approve": "approve_proposal",
    "reject": "reject_proposal",
    "stop": "stop_round",
}


def agent_url() -> str:
    """Return the address of the agent on the laptop."""
    return os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8080")


def _outcome(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD)
    if "error" in body:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN)
    if "refused" in body:
        raise HTTPException(
            status_code=HTTPStatus.CONFLICT, detail=str(body["refused"])
        )
    return body


def _from_http(response: httpx.Response) -> dict[str, Any]:
    if response.is_error:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN)
    try:
        body = response.json()
    except ValueError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD
        ) from exc
    return _outcome(body)


def _invoke_laptop(payload: dict[str, Any]) -> dict[str, Any]:
    key = os.getenv("UNDERCOVER_API_KEY", "")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        response = httpx.post(
            f"{agent_url()}/invocations",
            json=payload,
            headers=headers,
            timeout=_TIMEOUT,
        )
    except httpx.ConnectError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    return _from_http(response)


def _runtime_client() -> Any:
    config = Config(
        retries={"total_max_attempts": 1},
        connect_timeout=_CONNECT_TIMEOUT,
        read_timeout=_READ_TIMEOUT,
    )
    region = os.getenv("AWS_REGION") or os.getenv("AWS_DEFAULT_REGION")
    if region:
        return boto3.client("bedrock-agentcore", region_name=region, config=config)
    return boto3.client("bedrock-agentcore", config=config)


def _from_runtime(response: dict[str, Any], raw: bytes) -> dict[str, Any]:
    try:
        body = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD
        ) from exc
    status = int(response.get("statusCode") or HTTPStatus.OK)
    refused = isinstance(body, dict) and "refused" in body
    if status >= HTTPStatus.BAD_REQUEST and not refused:
        raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN)
    return _outcome(body)


def _invoke_runtime(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        client = _runtime_client()
    except BotoCoreError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    try:
        response = client.invoke_agent_runtime(
            agentRuntimeArn=os.environ["UNDERCOVER_AGENT_RUNTIME"],
            runtimeSessionId=str(uuid.uuid4()),
            payload=json.dumps(payload).encode(),
            contentType="application/json",
            accept="application/json",
        )
        raw = response["response"].read()
    except BotocoreConnectionError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    except ClientError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD
        ) from exc
    return _from_runtime(response, raw)


def send(payload: dict[str, Any]) -> dict[str, Any]:
    """Send one payload. A refusal is a 409. A timeout changes nothing."""
    if os.getenv("UNDERCOVER_AGENT_RUNTIME"):
        return _invoke_runtime(payload)
    return _invoke_laptop(payload)


def notify_agent(claim_id: str) -> None:
    """Ask the agent to carry on a claim. The sign-off stands if it can't be reached."""
    try:
        send({"operation": "resume_claim", "claim_id": claim_id})
    except HTTPException as exc:
        logger.warning(
            "The agent could not be reached for %s: %s", claim_id, exc.detail
        )


def _payload(path: str, body: dict[str, Any]) -> dict[str, Any]:
    if path in _PATHS:
        return {"operation": _PATHS[path], **body}
    rest = path.removeprefix("/rounds/")
    if rest != path and "/" in rest:
        round_id, action = rest.split("/", 1)
        if action in _ROUND_ACTIONS and "/" not in action:
            return {
                "operation": _ROUND_ACTIONS[action],
                "round_id": round_id,
                **body,
            }
    raise HTTPException(status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN)


def ask_agent(path: str, body: dict[str, Any]) -> dict[str, Any]:
    """Forward a start request to the agent. This writes no run."""
    return send(_payload(path, body))


def request_run(claim_id: str) -> dict[str, Any]:
    """Ask the agent to work one claim."""
    return send({"operation": "run_claim", "claim_id": claim_id})
