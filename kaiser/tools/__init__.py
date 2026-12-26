"""Modular tool ecosystem factory and exports."""

from __future__ import annotations

from kaiser.config import KaiserConfig
from kaiser.core.events import EventBus
from kaiser.memory.manager import MemoryManager
from kaiser.tools.android_tools import register_android_tools
from kaiser.tools.data_tools import register_data_tools
from kaiser.tools.exec_tools import (
    list_active_servers_text,
    register_exec_tools,
    stop_servers_action,
)
from kaiser.tools.file_tools import register_file_tools
from kaiser.tools.memory_tools import register_memory_tools
from kaiser.tools.registry import ConfirmCallback, ToolRegistry, ToolResult, ToolSpec
from kaiser.tools.web_tools import register_web_tools


def create_default_registry(
    config: KaiserConfig,
    memory: MemoryManager,
    events: EventBus | None = None,
    confirm_callback: ConfirmCallback | None = None,
) -> ToolRegistry:
    """Create and populate the default Kaiser ToolRegistry with all built-in tools."""
    registry = ToolRegistry(
        events=events,
        confirm_callback=confirm_callback,
        masker=config.mask_secrets,
    )
    register_file_tools(registry, config, confirm=confirm_callback)
    register_exec_tools(registry, config, confirm=confirm_callback)
    register_web_tools(registry, config)
    register_data_tools(registry, config)
    register_android_tools(registry, config)
    register_memory_tools(registry, memory)
    return registry


__all__ = [
    "ConfirmCallback",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "create_default_registry",
    "list_active_servers_text",
    "stop_servers_action",
]
