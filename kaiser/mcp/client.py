"""Pure-stdlib JSON-RPC 2.0 MCP client supporting stdio and HTTP transports."""

from __future__ import annotations

import json
import subprocess
import threading
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from kaiser.tools.security import validate_url


@dataclass
class MCPServerConfig:
    name: str
    transport: str = "stdio"  # "stdio" | "http"
    command: list[str] = field(default_factory=list)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = False
    trusted: bool = False  # Even trusted servers stay sandboxed behind Kaiser permissions
    allow_loopback: bool = True
    timeout_seconds: int = 20
    require_confirmation: bool = True


class MCPClient(ABC):
    """Abstract MCP JSON-RPC client contract."""

    def __init__(self, config: MCPServerConfig) -> None:
        self.config = config
        self._req_id = 0
        self._lock = threading.Lock()

    def _next_id(self) -> int:
        with self._lock:
            self._req_id += 1
            return self._req_id

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]: ...

    def initialize(self) -> dict[str, Any]:
        return self.request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "kaiser-ai-termux", "version": "3.1.0"},
            },
        )

    def list_tools(self) -> list[dict[str, Any]]:
        resp = self.request("tools/list", {})
        tools = resp.get("tools") or []
        return [t for t in tools if isinstance(t, dict) and t.get("name")]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> str:
        resp = self.request("tools/call", {"name": name, "arguments": arguments})
        content = resp.get("content")
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, dict) and "text" in item:
                    parts.append(str(item["text"]))
                else:
                    parts.append(json.dumps(item, ensure_ascii=False))
            return "\n".join(parts)
        return json.dumps(resp, ensure_ascii=False) if isinstance(resp, dict) else str(resp)


class StdioMCPClient(MCPClient):
    """MCP client communicating over newline-delimited JSON-RPC stdio."""

    def __init__(self, config: MCPServerConfig) -> None:
        super().__init__(config)
        self._proc: subprocess.Popen[str] | None = None

    def connect(self) -> None:
        if not self.config.command:
            raise ValueError(f"MCP stdio server '{self.config.name}' requires a non-empty command list.")
        self._proc = subprocess.Popen(
            self.config.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self.initialize()

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise RuntimeError(f"MCP server '{self.config.name}' is not connected.")
        rid = self._next_id()
        payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
        with self._lock:
            self._proc.stdin.write(json.dumps(payload) + "\n")
            self._proc.stdin.flush()

            result_holder: list[str] = []
            err_holder: list[Exception] = []

            def _read_line() -> None:
                try:
                    assert self._proc and self._proc.stdout
                    result_holder.append(self._proc.stdout.readline())
                except Exception as exc:
                    err_holder.append(exc)

            reader = threading.Thread(target=_read_line, daemon=True)
            reader.start()
            reader.join(timeout=max(1, self.config.timeout_seconds))
            if reader.is_alive():
                raise TimeoutError(f"MCP '{self.config.name}' timed out on {method}")
            if err_holder:
                raise err_holder[0]
            raw = result_holder[0].strip() if result_holder else ""
            if not raw:
                raise RuntimeError(f"MCP '{self.config.name}' closed stream unexpectedly.")
            data = json.loads(raw)

        if "error" in data and data["error"]:
            raise RuntimeError(f"MCP error: {data['error']}")
        return dict(data.get("result") or {})


class HttpMCPClient(MCPClient):
    """MCP JSON-RPC 2.0 client over HTTP with SSRF validation."""

    def connect(self) -> None:
        ok, reason = validate_url(self.config.url, allow_loopback=self.config.allow_loopback)
        if not ok:
            raise PermissionError(f"MCP URL blocked ({reason}): {self.config.url}")
        self.initialize()

    def close(self) -> None:
        return None

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        ok, reason = validate_url(self.config.url, allow_loopback=self.config.allow_loopback)
        if not ok:
            raise PermissionError(f"MCP URL blocked ({reason}): {self.config.url}")
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(),
            "method": method,
            "params": params or {},
        }
        headers = {"Content-Type": "application/json", **self.config.headers}
        req = urllib.request.Request(
            self.config.url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=max(1, self.config.timeout_seconds)) as resp:
            data = json.loads(resp.read(512_000).decode("utf-8", errors="replace"))
        if "error" in data and data["error"]:
            raise RuntimeError(f"MCP HTTP error: {data['error']}")
        return dict(data.get("result") or {})
