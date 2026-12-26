"""Safe pure-Python math evaluator, CSV/JSON data analyzer, and static security scanner tools."""

from __future__ import annotations

import ast
import csv
import json
import math
import operator
import os
import statistics
from pathlib import Path
from typing import Any

from kaiser.config import KaiserConfig
from kaiser.tools.registry import ToolRegistry, ToolSpec
from kaiser.tools.security import resolve_safe_path, scan_text_for_security_issues

_ALLOWED_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_ALLOWED_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_ALLOWED_MATH_FUNCS: dict[str, Any] = {
    "abs": abs,
    "round": round,
    "min": min,
    "max": max,
    "sum": sum,
    "sqrt": math.sqrt,
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "log": math.log,
    "log10": math.log10,
    "log2": math.log2,
    "exp": math.exp,
    "floor": math.floor,
    "ceil": math.ceil,
    "factorial": math.factorial,
    "gcd": math.gcd,
    "degrees": math.degrees,
    "radians": math.radians,
}
_ALLOWED_CONSTANTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
    "tau": math.tau,
}


def safe_math_eval(expression: str) -> float | int:
    """Safely evaluate a mathematical expression via AST (never calls eval())."""
    expr = (expression or "").strip().replace("^", "**")
    if not expr or len(expr) > 300:
        raise ValueError("Expression must be between 1 and 300 characters.")
    tree = ast.parse(expr, mode="eval")

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name) and node.id in _ALLOWED_CONSTANTS:
            return _ALLOWED_CONSTANTS[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in _ALLOWED_UNARY_OPS:
            return _ALLOWED_UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _ALLOWED_BIN_OPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("Exponent too large (max |1000|).")
            return _ALLOWED_BIN_OPS[type(node.op)](left, right)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            fn = _ALLOWED_MATH_FUNCS.get(node.func.id)
            if fn is None:
                raise ValueError(f"Unsupported math function: {node.func.id}")
            if node.keywords:
                raise ValueError("Keyword arguments are not supported.")
            args = [_eval(a) for a in node.args]
            if node.func.id == "factorial" and args and args[0] > 1000:
                raise ValueError("factorial argument too large (max 1000).")
            return fn(*args)
        if isinstance(node, (ast.Tuple, ast.List)):
            return [_eval(el) for el in node.elts]
        raise ValueError(f"Unsupported expression element: {type(node).__name__}")

    return _eval(tree)


def _profile_rows(rows: list[dict[str, Any]], label: str) -> str:
    if not rows:
        return f"Dataset `{label}` has 0 rows."
    cols = list(rows[0].keys())
    lines = [f"📊 Data Profile: {label}", f"Rows: {len(rows)} | Columns: {len(cols)} ({', '.join(cols[:12])})"]

    for col in cols[:15]:
        values = [r.get(col) for r in rows]
        non_empty = [v for v in values if v not in (None, "", "null", "None", "NA", "N/A")]
        null_count = len(values) - len(non_empty)
        nums: list[float] = []
        for v in non_empty:
            try:
                nums.append(float(v))
            except (ValueError, TypeError):
                pass
        if nums and len(nums) >= max(1, int(len(non_empty) * 0.7)):
            mean = statistics.fmean(nums)
            median = statistics.median(nums)
            lines.append(
                f"  • {col} [numeric]: n={len(nums)}, null={null_count}, "
                f"min={min(nums):.4g}, max={max(nums):.4g}, mean={mean:.4g}, median={median:.4g}"
            )
        else:
            unique = len({str(v) for v in non_empty})
            sample = ", ".join(sorted({str(v) for v in non_empty})[:3])
            lines.append(
                f"  • {col} [text]: n={len(non_empty)}, null={null_count}, unique={unique}, sample=[{sample[:60]}]"
            )
    return "\n".join(lines)


def register_data_tools(registry: ToolRegistry, config: KaiserConfig) -> None:
    def math_eval(expression: str) -> str:
        try:
            result = safe_math_eval(expression)
            return f"{expression.strip()} = {result}"
        except Exception as err:
            return f"ERROR: Math evaluation failed: {err}"

    def analyze_data(path: str) -> str:
        try:
            target = resolve_safe_path(config, path, for_write=False)
            if not target.is_file():
                return f"ERROR: Data file not found: {target}"
            suffix = target.suffix.lower()
            if suffix == ".csv":
                with target.open("r", encoding="utf-8", errors="replace", newline="") as f:
                    reader = csv.DictReader(f)
                    rows = [dict(r) for _, r in zip(range(5000), reader)]
                return _profile_rows(rows, target.name)
            if suffix == ".json":
                data = json.loads(target.read_text(encoding="utf-8", errors="replace"))
                if isinstance(data, list) and data and isinstance(data[0], dict):
                    return _profile_rows(data[:5000], target.name)
                if isinstance(data, dict):
                    keys = list(data.keys())
                    return f"📊 JSON Object: {target.name}\nKeys ({len(keys)}): {', '.join(keys[:20])}"
                return f"📊 JSON ({type(data).__name__}): {target.name}, length={len(data) if hasattr(data, '__len__') else 1}"
            return f"ERROR: Unsupported format '{suffix}'. Use .csv or .json."
        except Exception as err:
            return f"ERROR: Data analysis failed: {err}"

    def scan_secrets(path: str = ".") -> str:
        try:
            target = resolve_safe_path(config, path, for_write=False)
            if not target.exists():
                return f"ERROR: Path not found: {target}"
            skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
            files_to_scan: list[Path] = []
            if target.is_file():
                files_to_scan.append(target)
            else:
                for root, dirs, files in os.walk(target):
                    dirs[:] = [d for d in dirs if d not in skip_dirs]
                    for fname in files:
                        if fname.endswith((".py", ".js", ".ts", ".json", ".yaml", ".yml", ".sh", ".env", ".md", ".txt")):
                            files_to_scan.append(Path(root) / fname)
                        if len(files_to_scan) >= 120:
                            break
                    if len(files_to_scan) >= 120:
                        break

            all_findings: list[dict[str, Any]] = []
            for fp in files_to_scan:
                try:
                    if fp.stat().st_size > 300_000:
                        continue
                    text = fp.read_text(encoding="utf-8", errors="ignore")
                    all_findings.extend(scan_text_for_security_issues(text, filename=str(fp)))
                except OSError:
                    continue

            if not all_findings:
                return f"OK: Scanned {len(files_to_scan)} file(s) — no obvious secrets or risky patterns found."
            lines = [f"⚠️ Security scan found {len(all_findings)} issue(s) across {len(files_to_scan)} file(s):"]
            for f in all_findings[:30]:
                lines.append(f"  - [{f['severity']}] {f['type']} @ {Path(f['file']).name}:{f['line']} — {f['detail']}")
            return "\n".join(lines)
        except Exception as err:
            return f"ERROR: Security scan failed: {err}"

    registry.register(
        ToolSpec(
            name="math_eval",
            description="Safely evaluate mathematical expressions (arithmetic, trig, logs, factorial, constants) without eval().",
            handler=math_eval,
            input_schema={
                "type": "object",
                "properties": {"expression": {"type": "string", "description": "Math expression, e.g. 'sqrt(144) + 2**5'."}},
                "required": ["expression"],
            },
            permission="read",
            category="math",
        )
    )
    registry.register(
        ToolSpec(
            name="analyze_data",
            description="Profile a CSV or JSON file (rows, columns, nulls, min/max/mean/median, unique values).",
            handler=analyze_data,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "Path to .csv or .json file."}},
                "required": ["path"],
            },
            permission="read",
            category="data",
        )
    )
    registry.register(
        ToolSpec(
            name="scan_secrets",
            description="Scan a file or folder for hardcoded secrets and risky Python AST patterns (eval/exec/shell=True/pickle).",
            handler=scan_secrets,
            input_schema={
                "type": "object",
                "properties": {"path": {"type": "string", "description": "File or folder path (default '.')."}},
            },
            permission="read",
            category="security",
        )
    )
