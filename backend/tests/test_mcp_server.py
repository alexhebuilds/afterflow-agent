import pytest
from fastapi.testclient import TestClient

from app.mcp_server.server import app


def test_local_mcp_lists_and_calls_order_tools():
    client = TestClient(app)
    listed = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )
    assert {item["name"] for item in listed.json()["result"]["tools"]} == {
        "lookup_order",
        "lookup_logistics",
    }
    called = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "lookup_order", "arguments": {"order_ref": "DEMO-1"}},
        },
    )
    assert called.json()["result"]["status"] == "found"
    assert called.json()["result"]["order_ref"] == "DEMO-1"


@pytest.mark.asyncio
async def test_gateway_discovers_and_calls_local_mcp_server():
    import httpx

    from app.agent.mcp_gateway import MCPRemoteClient
    from app.agent.tool_registry import get_tool

    transport = httpx.ASGITransport(app=app)
    client = MCPRemoteClient("http://testserver/mcp", transport=transport)
    assert await client.list_tools() == {"lookup_order", "lookup_logistics"}
    result = await client.call(get_tool("lookup_order"), {"order_ref": "DEMO-2"})
    assert result["order_ref"] == "DEMO-2"


def test_local_mcp_rejects_invalid_token(monkeypatch):
    monkeypatch.setenv("MCP_SERVER_TOKEN", "secret")
    response = TestClient(app).post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert response.status_code == 401
