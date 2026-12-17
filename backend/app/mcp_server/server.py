"""Local MCP demo server for development and gateway integration tests."""

from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict


class JsonRpcRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    jsonrpc: str
    id: str | int | None = None
    method: str
    params: dict = {}


app = FastAPI(title="AfterFlow Local MCP Server", version="0.1.0")


def order_result(arguments: dict) -> dict:
    order_ref = str(arguments.get("order_ref") or "DEMO-ORDER")
    return {
        "status": "found",
        "grant_id": str(arguments.get("grant_id") or "demo-grant"),
        "lines": [],
        "observed_at": datetime.now(UTC).isoformat(),
        "order_ref": order_ref,
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "local-mcp"}


@app.post("/mcp")
def call(request: JsonRpcRequest):
    if request.jsonrpc != "2.0":
        return JSONResponse(
            status_code=400,
            content={"jsonrpc": "2.0", "id": request.id, "error": {"code": -32600, "message": "Invalid Request"}},
        )
    if request.method == "tools/list":
        return {"jsonrpc": "2.0", "id": request.id, "result": {"tools": [
            {"name": "lookup_order", "description": "Query order and line information"},
            {"name": "lookup_logistics", "description": "Query delivery status"},
        ]}}
    if request.method == "tools/call":
        name = request.params.get("name")
        if name in {"lookup_order", "lookup_logistics"}:
            return {"jsonrpc": "2.0", "id": request.id, "result": order_result(request.params.get("arguments") or {})}
        return {"jsonrpc": "2.0", "id": request.id, "error": {"code": -32601, "message": f"Unknown tool: {name}"}}
    return {"jsonrpc": "2.0", "id": request.id, "error": {"code": -32601, "message": f"Unknown method: {request.method}"}}
