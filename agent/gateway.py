"""The Gateway route: signed MCP calls, one session per call."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import boto3
import httpx
from botocore.auth import SigV4Auth as BotocoreSigV4Auth
from botocore.awsrequest import AWSRequest
from langchain_core.tools import ToolException
from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp.shared.exceptions import McpError
from mcp.types import ErrorData


class GatewayDenied(Exception):
    """The Gateway's policy refused the call."""


class SigV4Auth(httpx.Auth):
    """Sign each request with AWS Signature Version 4 for bedrock-agentcore."""

    requires_request_body = True

    def __init__(self, service: str = "bedrock-agentcore") -> None:
        self.service = service

    def auth_flow(self, request: httpx.Request):
        """Add the AWS signature headers and yield the request."""
        session = boto3.Session()
        credentials = session.get_credentials()
        region = session.region_name or ""
        headers = {
            "Host": request.url.netloc.decode(),
            "Content-Type": request.headers.get("content-type", ""),
        }
        aws_request = AWSRequest(
            method=request.method,
            url=str(request.url),
            data=request.content,
            headers=headers,
        )
        frozen = credentials.get_frozen_credentials() if credentials else None
        BotocoreSigV4Auth(frozen, self.service, region).add_auth(aws_request)
        for name in ("Authorization", "X-Amz-Date", "X-Amz-Security-Token"):
            if name in aws_request.headers:
                request.headers[name] = aws_request.headers[name]
        yield request


def run_sync(coro: Coroutine[Any, Any, str]) -> str:
    """Run one async call on its own loop, and leave the thread's loop alone."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def tool_text(result: Any) -> str:
    """The text a Gateway tool returned."""
    if isinstance(result, str):
        return result
    if isinstance(result, list) and result and isinstance(result[0], dict):
        return str(result[0].get("text", result))
    return str(result)


async def _ainvoke(url: str, name: str, arguments: dict) -> str:
    client = MultiServerMCPClient(
        {
            "undercover": {
                "transport": "streamable_http",
                "url": url,
                "auth": SigV4Auth(),
            }
        },
        handle_tool_errors=False,
    )
    selected = {tool.name: tool for tool in await client.get_tools()}
    result = await selected[name].ainvoke(arguments)
    return tool_text(result)


def invoke_tool(url: str, name: str, arguments: dict) -> str:
    """Call one Gateway tool. Tests replace this with a stand-in."""
    return run_sync(_ainvoke(url, name, arguments))


class GatewayRoute:
    """Call the Gateway's MCP tools by the names it publishes."""

    def __init__(
        self, url: str, context_url: str, memory_id: str, store: Any = None
    ) -> None:
        self.url = url
        self.context_url = context_url
        self.memory_id = memory_id
        self.store = store
        self.model_tools: list = []

    def call(self, target: str, operation: str, arguments: dict) -> str:
        """Call `<target>___<operation>`. A policy refusal raises GatewayDenied."""
        name = f"{target}___{operation}"
        try:
            return invoke_tool(self.url, name, arguments)
        except McpError as exc:
            if str(exc).startswith("Tool Execution Denied"):
                raise GatewayDenied(str(exc)) from exc
            raise
        except ToolException:
            raise


def denied(message: str) -> McpError:
    """A Gateway policy error, for tests."""
    return McpError(ErrorData(code=-32000, message=message))
