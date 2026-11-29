"""Read-only Model Context Protocol (MCP) server exposing PIP analytical tools."""

from product_intelligence.infrastructure.mcp.server import (
    McpServerRuntime,
    build_mcp_server,
    run_mcp_stdio,
)

__all__ = [
    "McpServerRuntime",
    "build_mcp_server",
    "run_mcp_stdio",
]
