"""Small MCP-compatible gateway for registered remote tools."""

from typing import Any

import httpx

from app.agent.tool_registry import ToolDefinition

HTTP_ERROR_STATUS = 400


class MCPGatewayError(RuntimeError):
    pass


class MCPRemoteClient:
    def __init__(self, endpoint: str, *, timeout: float = 10):
        self.endpoint = endpoint
        self.timeout = timeout

    async def call(self, tool: ToolDefinition, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.endpoint:
            raise MCPGatewayError("MCP_ENDPOINT_NOT_CONFIGURED")
        payload = {
            "jsonrpc": "2.0",
            "id": arguments.get("request_id", tool.tool_id),
            "method": "tools/call",
            "params": {"name": tool.tool_id, "arguments": arguments},
        }
        async with httpx.AsyncClient(timeout=self.timeout, trust_env=False) as client:
            response = await client.post(self.endpoint, json=payload)
        if response.status_code >= HTTP_ERROR_STATUS:
            raise MCPGatewayError(f"MCP_HTTP_{response.status_code}")
        body = response.json()
        if body.get("error"):
            raise MCPGatewayError(str(body["error"]))
        result = body.get("result")
        if not isinstance(result, dict):
            raise MCPGatewayError("MCP_RESULT_INVALID")
        return result
