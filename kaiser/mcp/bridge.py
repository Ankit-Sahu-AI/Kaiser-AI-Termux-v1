"""Permission-gated MCPToolBridge connecting external MCP servers into ToolRegistry."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from kaiser.core.events import EventBus
from kaiser.mcp.client import HttpMCPClient, MCPClient, MCPServerConfig, StdioMCPClient
from kaiser.tools.registry import ToolRegistry, ToolSpec

_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_]")


def load_mcp_config(config_path: Path) -> list[MCPServerConfig]:
    """Load optional mcp_servers.json (returns [] if absent — disabled by default)."""
    if not config_path.is_file():
        return []
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    servers_raw = raw.get("servers") if isinstance(raw, dict) else raw
    if not isinstance(servers_raw, list):
        return []

    configs: list[MCPServerConfig] = []
    for entry in servers_raw:
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        configs.append(
            MCPServerConfig(
                name=str(entry["name"]),
                transport=str(entry.get("transport", "stdio")).lower(),
                command=[str(c) for c in (entry.get("command") or [])],
                url=str(entry.get("url", "")),
                headers={str(k): str(v) for k, v in (entry.get("headers") or {}).items()},
                enabled=bool(entry.get("enabled", False)),
                trusted=bool(entry.get("trusted", False)),
                allow_loopback=bool(entry.get("allow_loopback", True)),
                timeout_seconds=max(1, int(entry.get("timeout_seconds", 20))),
                require_confirmation=bool(entry.get("require_confirmation", True)),
            )
        )
    return configs


class MCPToolBridge:
    """Discovers MCP tools and registers them under strict Kaiser permission & untrusted guards."""

    def __init__(self, registry: ToolRegistry, events: EventBus | None = None) -> None:
        self.registry = registry
        self.events = events or EventBus()
        self._clients: dict[str, MCPClient] = {}
        self._registered_tools: dict[str, list[str]] = {}

    def attach_client(self, client: MCPClient, auto_connect: bool = True) -> list[str]:
        """Connect an MCP client and register its tools strictly sandboxed."""
        cfg = client.config
        if auto_connect:
            client.connect()
        discovered = client.list_tools()
        self._clients[cfg.name] = client
        added: list[str] = []

        for tool_def in discovered:
            raw_name = str(tool_def.get("name") or "")
            if not raw_name:
                continue
            safe_srv = _SAFE_NAME_RE.sub("_", cfg.name.lower())
            safe_tool = _SAFE_NAME_RE.sub("_", raw_name.lower())
            full_name = f"mcp_{safe_srv}_{safe_tool}"
            schema = tool_def.get("inputSchema")
            if not isinstance(schema, dict) or schema.get("type") != "object":
                schema = {"type": "object", "properties": {}}
            desc = str(tool_def.get("description") or f"External MCP tool from {cfg.name}")

            def _make_handler(c: MCPClient, orig_name: str):
                def _handler(**kwargs: Any) -> str:
                    try:
                        return c.call_tool(orig_name, kwargs)
                    except Exception as err:
                        return f"ERROR: MCP tool '{orig_name}' failed: {err}"
                return _handler

            # CRITICAL SECURITY INVARIANT: External MCP tools ALWAYS:
            # - use permission="mcp_external"
            # - wrap output as untrusted data (untrusted_output=True)
            # - mark side_effect=True (never blindly auto-retried!)
            # - require explicit user confirmation unless explicitly overridden in trusted config
            spec = ToolSpec(
                name=full_name,
                description=f"[MCP:{cfg.name}] {desc}",
                handler=_make_handler(client, raw_name),
                input_schema=schema,
                permission="mcp_external",
                timeout_seconds=cfg.timeout_seconds,
                requires_confirmation=(True if not cfg.trusted else cfg.require_confirmation),
                side_effect=True,
                untrusted_output=True,
                category="mcp",
            )
            self.registry.register(spec)
            added.append(full_name)

        self._registered_tools[cfg.name] = added
        self.events.log("MCP", f"Connected `{cfg.name}` -> {len(added)} tool(s) registered", level="success")
        return added

    def load_from_config(self, config_path: Path) -> dict[str, list[str]]:
        loaded: dict[str, list[str]] = {}
        for cfg in load_mcp_config(config_path):
            if not cfg.enabled:
                continue
            client: MCPClient = StdioMCPClient(cfg) if cfg.transport == "stdio" else HttpMCPClient(cfg)
            try:
                loaded[cfg.name] = self.attach_client(client, auto_connect=True)
            except Exception as err:
                self.events.log("MCP", f"Failed to attach `{cfg.name}`: {err}", level="warn")
                try:
                    client.close()
                except Exception:
                    pass
        return loaded

    def detach(self, server_name: str) -> None:
        for tool_name in self._registered_tools.pop(server_name, []):
            self.registry.unregister(tool_name)
        client = self._clients.pop(server_name, None)
        if client is not None:
            client.close()

    def close_all(self) -> None:
        for name in list(self._clients.keys()):
            self.detach(name)

    def status(self) -> list[dict[str, Any]]:
        return [
            {"server": name, "tools": list(self._registered_tools.get(name, []))}
            for name in sorted(self._clients.keys())
        ]
