"""Small MCP-compatible gateway for registered remote tools."""

from typing import Any

import httpx

from app.agent.tool_registry import ToolDefinition

HTTP_ERROR_STATUS = 400


class MCPGatewayError(RuntimeError):
    pass


class MCPRemoteClient:
    def __init__(
        self,
        endpoint: str,
        *,
        timeout: float = 10,
        token: str = "",
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.endpoint = endpoint
        self.timeout = timeout
        self.token = token
        self.transport = transport

    async def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        async with httpx.AsyncClient(
            timeout=self.timeout, transport=self.transport, trust_env=False
        ) as client:
            response = await client.post(self.endpoint, json=payload, headers=headers)
        if response.status_code >= HTTP_ERROR_STATUS:
            raise MCPGatewayError(f"MCP_HTTP_{response.status_code}")
        body = response.json()
        if body.get("error"):
            raise MCPGatewayError(str(body["error"]))
        return body

    async def list_tools(self) -> set[str]:
        if not self.endpoint:
            raise MCPGatewayError("MCP_ENDPOINT_NOT_CONFIGURED")
        body = await self._request(
            {"jsonrpc": "2.0", "id": "catalog", "method": "tools/list", "params": {}}
        )
        tools = body.get("result", {}).get("tools", [])
        if not isinstance(tools, list):
            raise MCPGatewayError("MCP_TOOL_CATALOG_INVALID")
        names = {item.get("name") for item in tools if isinstance(item, dict)}
        return {name for name in names if isinstance(name, str)}

    async def call(self, tool: ToolDefinition, arguments: dict[str, Any]) -> dict[str, Any]:
        if not self.endpoint:
            raise MCPGatewayError("MCP_ENDPOINT_NOT_CONFIGURED")
        payload = {
            "jsonrpc": "2.0",
            "id": arguments.get("request_id", tool.tool_id),
            "method": "tools/call",
            "params": {"name": tool.tool_id, "arguments": arguments},
        }
        available = await self.list_tools()
        if tool.tool_id not in available:
            raise MCPGatewayError(f"MCP_TOOL_NOT_FOUND:{tool.tool_id}")
        body = await self._request(payload)
        result = body.get("result")
        if not isinstance(result, dict):
            raise MCPGatewayError("MCP_RESULT_INVALID")
        return result
