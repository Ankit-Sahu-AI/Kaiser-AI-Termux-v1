"""Memory & knowledge tools allowing agents to safely store and retrieve persistent context."""

from __future__ import annotations

from kaiser.memory.manager import MemoryManager
from kaiser.tools.registry import ToolRegistry, ToolSpec


def register_memory_tools(registry: ToolRegistry, memory: MemoryManager) -> None:
    def save_memory(note: str, section: str = "rules") -> str:
        saved = memory.add_rule(note, section=section)
        return (
            f"SUCCESS: Saved to persistent memory under '{section}'."
            if saved
            else "INFO: Entry already exists in memory or was too short."
        )

    def search_memory(query: str, top_k: int = 5) -> str:
        mems = memory.search_memories(query, top_k=max(1, min(10, int(top_k or 5))))
        kb = memory.search_knowledge(query, top_k=3)
        lines: list[str] = []
        if mems:
            lines.append("Matching Memories:")
            for m in mems:
                lines.append(f"  - [#{m['id']} {m['section']} score={m.get('score', 0)}] {m['content']}")
        if kb:
            lines.append("Matching Knowledge:")
            for k in kb:
                snippet = k["chunk"].replace("\n", " ")[:220]
                lines.append(f"  - [{k['title']} score={k.get('score', 0)}] {snippet}")
        return "\n".join(lines) if lines else f"No matching memories found for '{query}'."

    registry.register(
        ToolSpec(
            name="save_memory",
            description="Save a reusable rule, preference, fact, or milestone to persistent memory (secrets auto-redacted).",
            handler=save_memory,
            input_schema={
                "type": "object",
                "properties": {
                    "note": {"type": "string", "description": "Concise note to remember."},
                    "section": {"type": "string", "enum": ["rules", "preferences", "projects", "facts"]},
                },
                "required": ["note"],
            },
            permission="memory",
            category="memory",
        )
    )
    registry.register(
        ToolSpec(
            name="search_memory",
            description="Semantically search persistent memories and indexed knowledge.",
            handler=search_memory,
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query."},
                    "top_k": {"type": "integer", "description": "Max results (default 5)."},
                },
                "required": ["query"],
            },
            permission="read",
            category="memory",
        )
    )
