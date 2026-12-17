"""The app's only way to call the Copilot, laptop or Runtime."""

from __future__ import annotations

import json
import logging
import os
import time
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
_CONFLICT_TRIES = 4
_CONFLICT_WAIT = 1.0
_DOWN = "The Copilot isn't running."
_RELOAD = "Reload the page to see whether it went through."
_CONFLICT_CODES = {"ConflictException", "SessionConflictException"}


def copilot_url() -> str:
    """Return the address of the Copilot on the laptop."""
    return os.getenv("UNDERCOVER_COPILOT", "http://127.0.0.1:8081")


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


def _invoke_laptop(payload: dict[str, Any], token: str) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        response = httpx.post(
            f"{copilot_url()}/invocations",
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


def _is_conflict(exc: ClientError) -> bool:
    code = str(exc.response.get("Error", {}).get("Code") or "")
    return code in _CONFLICT_CODES


def _invoke_runtime_once(payload: dict[str, Any], session_id: str) -> dict[str, Any]:
    try:
        client = _runtime_client()
    except BotoCoreError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    try:
        response = client.invoke_agent_runtime(
            agentRuntimeArn=os.environ["UNDERCOVER_COPILOT_RUNTIME"],
            runtimeSessionId=session_id,
            payload=json.dumps(payload).encode(),
            contentType="application/json",
            accept="application/json",
        )
        raw = response["response"].read()
    except BotocoreConnectionError as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
        ) from exc
    except ClientError:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_RELOAD
        ) from exc
    return _from_runtime(response, raw)


def _invoke_runtime(payload: dict[str, Any], session_id: str) -> dict[str, Any]:
    last: ClientError | None = None
    for attempt in range(_CONFLICT_TRIES):
        try:
            return _invoke_runtime_once(payload, session_id)
        except ClientError as exc:
            last = exc
            if not _is_conflict(exc) or attempt == _CONFLICT_TRIES - 1:
                logger.warning("Copilot runtime invoke failed")
                raise HTTPException(
                    status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
                ) from exc
            time.sleep(_CONFLICT_WAIT)
    raise HTTPException(
        status_code=HTTPStatus.SERVICE_UNAVAILABLE, detail=_DOWN
    ) from last


def send(payload: dict[str, Any], token: str, session_id: str) -> dict[str, Any]:
    """Send one payload. A timeout changes nothing."""
    if os.getenv("UNDERCOVER_COPILOT_RUNTIME"):
        return _invoke_runtime(payload, session_id)
    return _invoke_laptop(payload, token)


def start_turn(conversation_id: str, turn_id: str, message: str, token: str) -> None:
    """Ask the Copilot to work a turn."""
    send(
        {
            "operation": "turn",
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "message": message,
            "token": token,
        },
        token,
        conversation_id,
    )


def resume_turn(conversation_id: str, turn_id: str, accepted: bool, token: str) -> None:
    """Ask the Copilot to resume a confirmation."""
    send(
        {
            "operation": "resume",
            "conversation_id": conversation_id,
            "turn_id": turn_id,
            "accepted": accepted,
            "token": token,
        },
        token,
        conversation_id,
    )
