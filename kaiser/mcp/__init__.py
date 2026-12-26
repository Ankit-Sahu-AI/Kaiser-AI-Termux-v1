"""Optional Model Context Protocol (MCP) client & permission-gated ToolRegistry bridge."""

from __future__ import annotations

from kaiser.mcp.bridge import MCPToolBridge, load_mcp_config
from kaiser.mcp.client import HttpMCPClient, MCPClient, MCPServerConfig, StdioMCPClient

__all__ = [
    "HttpMCPClient",
    "MCPClient",
    "MCPServerConfig",
    "MCPToolBridge",
    "StdioMCPClient",
    "load_mcp_config",
]
