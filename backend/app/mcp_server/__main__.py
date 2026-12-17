"""Run the local MCP development server."""

import uvicorn


if __name__ == "__main__":
    uvicorn.run("app.mcp_server.server:app", host="127.0.0.1", port=9100, reload=False)
