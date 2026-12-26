"""Modular ToolSpec and ToolRegistry with schema validation, permissions, untrusted wrapping & side-effect flags."""

from __future__ import annotations

import concurrent.futures
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from kaiser.core.events import EventBus
from kaiser.memory.sanitizer import wrap_untrusted_content


@dataclass
class ToolResult:
    tool_name: str
    ok: bool
    output: str
    elapsed_seconds: float = 0.0
    error: str = ""
    side_effect: bool = False
    untrusted: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        return self.output


@dataclass
class ToolSpec:
    name: str
    description: str
    handler: Callable[..., str]
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] = field(default_factory=lambda: {"type": "string"})
    permission: str = "read"  # "read" | "write" | "exec" | "network" | "device" | "memory" | "mcp_external"
    timeout_seconds: int = 30
    requires_confirmation: bool = False
    side_effect: bool = False
    untrusted_output: bool = False
    category: str = "general"

    def to_openai_schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.input_schema,
            },
        }


ConfirmCallback = Callable[[str], bool]


class ToolRegistry:
    """Extensible registry managing tool discovery, validation, permissions, and safe execution."""

    def __init__(
        self,
        events: EventBus | None = None,
        confirm_callback: ConfirmCallback | None = None,
        masker: Callable[[str], str] | None = None,
    ) -> None:
        self._tools: dict[str, ToolSpec] = {}
        self.events = events or EventBus()
        self.confirm_callback = confirm_callback
        self._masker = masker or (lambda s: s)

    def register(self, spec: ToolSpec) -> None:
        self._tools[spec.name] = spec

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return sorted(self._tools.keys())

    def is_side_effect_tool(self, name: str) -> bool:
        spec = self._tools.get(name)
        if spec is None:
            return False
        return spec.side_effect or spec.permission in ("write", "exec", "device", "memory", "mcp_external")

    def list_specs(self, allowed: list[str] | set[str] | None = None) -> list[ToolSpec]:
        if allowed is None:
            return [self._tools[k] for k in sorted(self._tools)]
        allow_set = set(allowed)
        return [self._tools[k] for k in sorted(self._tools) if k in allow_set]

    def openai_schemas(self, allowed: list[str] | set[str] | None = None) -> list[dict[str, Any]]:
        return [spec.to_openai_schema() for spec in self.list_specs(allowed)]

    def format_for_prompt(self, allowed: list[str] | set[str] | None = None) -> str:
        lines: list[str] = []
        for spec in self.list_specs(allowed):
            props = list((spec.input_schema.get("properties") or {}).keys())
            lines.append(f"- {spec.name}({', '.join(props)}): {spec.description}")
        return "\n".join(lines)

    def request_confirmation(self, message: str) -> bool:
        if self.confirm_callback is None:
            return False
        try:
            return bool(self.confirm_callback(message))
        except Exception:
            return False

    def validate_args(self, spec: ToolSpec, arguments: Any) -> tuple[dict[str, Any], str]:
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return {}, f"ERROR: Tool '{spec.name}' expects object arguments, got {type(arguments).__name__}."

        required = spec.input_schema.get("required") or []
        missing = [r for r in required if r not in arguments or arguments[r] is None]
        if missing:
            return {}, f"ERROR: Tool '{spec.name}' missing required argument(s): {', '.join(missing)}."

        props = spec.input_schema.get("properties") or {}
        cleaned: dict[str, Any] = {}
        for key, val in arguments.items():
            if props and key not in props:
                continue
            schema = props.get(key) or {}
            expected_type = schema.get("type")
            if expected_type == "integer" and isinstance(val, str) and val.strip().lstrip("-").isdigit():
                val = int(val.strip())
            elif expected_type == "boolean" and isinstance(val, str):
                val = val.strip().lower() in ("true", "1", "yes")
            elif expected_type == "string" and val is not None and not isinstance(val, str):
                val = str(val)
            elif expected_type == "number" and isinstance(val, str):
                try:
                    val = float(val)
                except ValueError:
                    return {}, f"ERROR: Argument '{key}' must be a number."
            enum_vals = schema.get("enum")
            if enum_vals and val not in enum_vals:
                return {}, f"ERROR: Invalid value '{val}' for '{key}'. Allowed: {enum_vals}"
            cleaned[key] = val
        return cleaned, ""

    def execute(
        self,
        name: str,
        arguments: dict[str, Any] | None = None,
        allowed_tools: list[str] | set[str] | None = None,
    ) -> ToolResult:
        t0 = time.monotonic()
        spec = self._tools.get(name)
        if spec is None:
            msg = f"ERROR: Unknown tool '{name}'. Available: {', '.join(self.names())}"
            return ToolResult(tool_name=name, ok=False, output=msg, error=msg)

        if allowed_tools is not None and name not in allowed_tools:
            msg = f"ERROR: Permission denied — tool '{name}' is not enabled for this agent."
            self.events.emit("tool", "DENY", f"{name} blocked by agent policy", level="warn")
            return ToolResult(tool_name=name, ok=False, output=msg, error=msg)

        clean_args, validation_err = self.validate_args(spec, arguments)
        if validation_err:
            return ToolResult(tool_name=name, ok=False, output=validation_err, error=validation_err)

        safe_preview = self._masker(str(clean_args)).replace("\n", " ")[:120]
        self.events.emit("tool", name.upper(), safe_preview, level="info", meta={"tool": name, "permission": spec.permission})

        if spec.requires_confirmation:
            prompt = f"\n[CONFIRM] Tool `{name}` ({spec.permission}) args={safe_preview}\nProceed? (y/N): "
            if not self.request_confirmation(prompt):
                msg = f"CANCELLED: User denied confirmation for tool '{name}'."
                self.events.emit("tool", "CANCEL", msg, level="warn")
                return ToolResult(tool_name=name, ok=False, output=msg, error="cancelled", elapsed_seconds=time.monotonic() - t0)

        timeout = max(1, int(spec.timeout_seconds))
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = executor.submit(spec.handler, **clean_args)
        try:
            raw_out = future.result(timeout=timeout)
            output = self._masker(str(raw_out))
            elapsed = time.monotonic() - t0
            ok = not output.startswith(("ERROR:", "CANCELLED:"))
            wrapped = False
            if ok and spec.untrusted_output and "<untrusted_tool_output" not in output:
                output = wrap_untrusted_content(output, source=spec.name)
                wrapped = True
            return ToolResult(
                tool_name=name,
                ok=ok,
                output=output,
                elapsed_seconds=elapsed,
                error="" if ok else output[:200],
                side_effect=(ok and self.is_side_effect_tool(name)),
                untrusted=wrapped or spec.untrusted_output,
            )
        except concurrent.futures.TimeoutError:
            msg = f"ERROR: Tool '{name}' timed out after {timeout}s."
            self.events.emit("tool", "TIMEOUT", msg, level="error")
            return ToolResult(tool_name=name, ok=False, output=msg, error="timeout", elapsed_seconds=time.monotonic() - t0)
        except TypeError as err:
            msg = f"ERROR: Invalid arguments for tool '{name}': {err}"
            return ToolResult(tool_name=name, ok=False, output=msg, error=str(err), elapsed_seconds=time.monotonic() - t0)
        except Exception as err:
            msg = f"ERROR: Tool '{name}' failed safely: {self._masker(str(err))}"
            self.events.emit("tool", "ERROR", msg, level="error")
            return ToolResult(tool_name=name, ok=False, output=msg, error=str(err), elapsed_seconds=time.monotonic() - t0)
        finally:
            executor.shutdown(wait=False, cancel_futures=True)
