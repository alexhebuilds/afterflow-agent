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
