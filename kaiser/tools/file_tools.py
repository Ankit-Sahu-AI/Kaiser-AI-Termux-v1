"""File management tools with workspace confinement and safe delete confirmation."""

from __future__ import annotations

import os
from pathlib import Path

from kaiser.config import KaiserConfig
from kaiser.tools.registry import ConfirmCallback, ToolRegistry, ToolSpec
from kaiser.tools.security import GLOBAL_FILE_LOCKS, is_critical_file, resolve_safe_path

MAX_READ_CHARS = 12000


def _atomic_write_text(target: Path, text: str) -> None:
    import threading
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise


def register_file_tools(
    registry: ToolRegistry,
    config: KaiserConfig,
    confirm: ConfirmCallback | None = None,
) -> None:
    def read_file(path: str) -> str:
        try:
            target = resolve_safe_path(config, path, for_write=False)
            if not target.is_file():
                return f"ERROR: File not found: {target}"
            with GLOBAL_FILE_LOCKS.lock_for(target):
                with target.open("r", encoding="utf-8", errors="replace") as f:
                    chunk = f.read(MAX_READ_CHARS + 1)
            if not chunk:
                return "(File is empty)"
            if len(chunk) > MAX_READ_CHARS:
                return chunk[:MAX_READ_CHARS] + f"\n... [truncated at {MAX_READ_CHARS} chars]"
            return chunk
        except Exception as err:
            return f"ERROR: {err}"

    def write_file(path: str, content: str) -> str:
        try:
            target = resolve_safe_path(config, path, for_write=True)
            if target.exists() and target.is_dir():
                return f"ERROR: '{target}' is a directory; provide a file path."
            if is_critical_file(target) and config.confirm_destructive_tools:
                if confirm is None or not confirm(f"[SAFETY] Overwrite sensitive file `{target}`? (y/N): "):
                    return f"CANCELLED: Confirmation required to write `{target.name}`."
            text = str(content)
            with GLOBAL_FILE_LOCKS.lock_for(target):
                _atomic_write_text(target, text)
            return f"SUCCESS: Wrote {len(text)} chars -> {target}"
        except Exception as err:
            return f"ERROR: {err}"

    def edit_file(path: str, old_text: str, new_text: str) -> str:
        if not old_text:
            return "ERROR: 'old_text' cannot be empty."
        try:
            target = resolve_safe_path(config, path, for_write=True)
            if not target.is_file():
                return f"ERROR: File not found: {target}"
            if is_critical_file(target) and config.confirm_destructive_tools:
                if confirm is None or not confirm(f"[SAFETY] Edit sensitive file `{target}`? (y/N): "):
                    return f"CANCELLED: Confirmation required to edit `{target.name}`."
            with GLOBAL_FILE_LOCKS.lock_for(target):
                content = target.read_text(encoding="utf-8", errors="replace")
                if old_text not in content:
                    return f"ERROR: Exact 'old_text' snippet not found in '{target}'."
                updated = content.replace(old_text, str(new_text), 1)
                _atomic_write_text(target, updated)
            return f"SUCCESS: Updated file -> {target}"
        except Exception as err:
            return f"ERROR: {err}"

    def delete_file(path: str) -> str:
        try:
            target = resolve_safe_path(config, path, for_write=True)
            if not target.exists():
                return f"ERROR: Path not found: {target}"
            if target.is_dir():
                return f"ERROR: Refusing to delete directory `{target}` via delete_file."
            with GLOBAL_FILE_LOCKS.lock_for(target):
                target.unlink()
            return f"SUCCESS: Deleted file -> {target}"
        except Exception as err:
            return f"ERROR: {err}"

    def file_info(path: str) -> str:
        try:
            target = resolve_safe_path(config, path, for_write=False)
            if not target.exists():
                return f"ERROR: Path not found: {target}"
            st = target.stat()
            kind = "directory" if target.is_dir() else "file"
            return (
                f"Path: {target}\n"
                f"Type: {kind}\n"
                f"Size: {st.st_size} bytes\n"
                f"Modified: {st.st_mtime:.0f}"
            )
        except Exception as err:
            return f"ERROR: {err}"

    def list_dir(path: str = ".") -> str:
        try:
            target = resolve_safe_path(config, path, for_write=False)
            if not target.is_dir():
                return f"ERROR: Directory not found: {target}"
            entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            if not entries:
                return f"(Empty folder: {target})"
            lines = [f"📂 {target}"]
            for entry in entries[:150]:
                tag = "[DIR] " if entry.is_dir() else "[FILE]"
                lines.append(f"  {tag} {entry.name}")
            if len(entries) > 150:
                lines.append(f"  ... (+{len(entries) - 150} more)")
            return "\n".join(lines)
        except Exception as err:
            return f"ERROR: {err}"

    def search_files(query: str, path: str = ".", content_search: bool = False) -> str:
        q = (query or "").strip().lower()
        if not q:
            return "ERROR: Search query cannot be empty."
        try:
            root = resolve_safe_path(config, path, for_write=False)
            if not root.is_dir():
                return f"ERROR: Directory not found: {root}"
            skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
            matches: list[str] = []
            for current_root, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d not in skip_dirs]
                for fname in files:
                    full = Path(current_root) / fname
                    if not content_search:
                        if q in fname.lower():
                            matches.append(str(full))
                    else:
                        try:
                            if full.stat().st_size > 250_000:
                                continue
                            text = full.read_text(encoding="utf-8", errors="ignore")
                            if q in text.lower():
                                matches.append(str(full))
                        except OSError:
                            continue
                    if len(matches) >= 50:
                        break
                if len(matches) >= 50:
                    break
            return "\n".join(matches) if matches else f"No matches found for '{query}' inside {root}"
        except Exception as err:
            return f"ERROR: {err}"

    registry.register(
        ToolSpec(
            name="read_file",
            description="Read a text file from workspace or permitted storage.",
            handler=read_file,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File path."}},
                "required": ["path"],
            },
            permission="read",
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="write_file",
            description="Create or overwrite a text file.",
            handler=write_file,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path."},
                    "content": {"type": "string", "description": "Full text content."},
                },
                "required": ["path", "content"],
            },
            permission="write",
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="edit_file",
            description="Replace an exact text snippet inside an existing file.",
            handler=edit_file,
            input_schema={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Target file path."},
                    "old_text": {"type": "string", "description": "Exact existing snippet."},
                    "new_text": {"type": "string", "description": "Replacement text."},
                },
                "required": ["path", "old_text", "new_text"],
            },
            permission="write",
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="delete_file",
            description="Delete a single file (always requires user confirmation).",
            handler=delete_file,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File path to delete."}},
                "required": ["path"],
            },
            permission="write",
            requires_confirmation=True,
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="file_info",
            description="Return metadata (type, size, modified time) for a file or folder.",
            handler=file_info,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Path to inspect."}},
                "required": ["path"],
            },
            permission="read",
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="list_dir",
            description="List files and folders inside a directory.",
            handler=list_dir,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Directory path (default '.')."}},
            },
            permission="read",
            category="file",
        )
    )
    registry.register(
        ToolSpec(
            name="search_files",
            description="Search files by filename or text content.",
            handler=search_files,
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Filename or text snippet."},
                    "path": {"type": "string", "description": "Root directory (default '.')."},
                    "content_search": {"type": "boolean", "description": "True to search inside file contents."},
                },
                "required": ["query"],
            },
            permission="read",
            category="file",
        )
    )
