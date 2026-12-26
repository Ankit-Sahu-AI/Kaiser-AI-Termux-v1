"""10 domain-specific specialist agents with real pre/post domain logic (not renamed LLM calls)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from kaiser.agents.base import AgentConfig, AgentContext, BaseAgent
from kaiser.agents.registry import AgentRegistry
from kaiser.core.types import SubTask
from kaiser.tools.data_tools import safe_math_eval
from kaiser.tools.security import classify_shell_command, validate_url

_MATH_EXPR_RE = re.compile(
    r"(?:(?:sqrt|sin|cos|tan|log|log10|log2|exp|factorial|abs|floor|ceil)\s*\([^)]+\)|"
    r"\b\d+(?:\.\d+)?\s*(?:[\+\-\*/\^%]|\*\*)\s*\d+(?:\.\d+)?(?:\s*(?:[\+\-\*/\^%]|\*\*)\s*\d+(?:\.\d+)?)*)"
)
_FILE_REF_RE = re.compile(r"([A-Za-z0-9_./\-]+\.(?:csv|json|py|js|ts|md|txt|sh))")
_URL_RE = re.compile(r"https?://[^\s<>'\"]+")
_PY_BLOCK_RE = re.compile(r"```python\s*(.*?)```", re.DOTALL | re.IGNORECASE)


class ResearchAgent(BaseAgent):
    """Multi-source research synthesizer with source URL extraction."""

    def postprocess(self, output: str, task: SubTask, ctx: AgentContext, tools_used: list[str]) -> tuple[str, list[str]]:
        urls = list(dict.fromkeys(_URL_RE.findall(output)))
        warnings: list[str] = []
        if "web_search" in tools_used and not urls:
            warnings.append("No source URLs cited in research output.")
        return output, warnings


class CodingAgent(BaseAgent):
    """Software architect & coder with automatic Python AST syntax verification."""

    def postprocess(self, output: str, task: SubTask, ctx: AgentContext, tools_used: list[str]) -> tuple[str, list[str]]:
        warnings: list[str] = []
        for idx, block in enumerate(_PY_BLOCK_RE.findall(output), start=1):
            code = block.strip()
            if not code or "..." in code and len(code) < 40:
                continue
            try:
                ast.parse(code)
            except SyntaxError as err:
                warnings.append(f"Python block #{idx} syntax issue (line {err.lineno}): {err.msg}")
        return output, warnings


class PythonAgent(BaseAgent):
    """Python scripting & debugging specialist with AST syntax validation."""

    def postprocess(self, output: str, task: SubTask, ctx: AgentContext, tools_used: list[str]) -> tuple[str, list[str]]:
        warnings: list[str] = []
        for idx, block in enumerate(_PY_BLOCK_RE.findall(output), start=1):
            try:
                ast.parse(block.strip())
            except SyntaxError as err:
                warnings.append(f"Python syntax error in snippet #{idx}: line {err.lineno} ({err.msg})")
        return output, warnings


class ReasoningAgent(BaseAgent):
    """Logical deduction, planning, architecture tradeoffs, and general Q&A."""


class MathematicsAgent(BaseAgent):
    """Exact math specialist that pre-computes verified expressions via safe AST math_eval."""

    def preprocess(self, task: SubTask, ctx: AgentContext) -> tuple[str, list[str], list[str]]:
        candidates = _MATH_EXPR_RE.findall(task.instruction)
        verified: list[str] = []
        used: list[str] = []
        for expr in candidates[:4]:
            try:
                val = safe_math_eval(expr)
                verified.append(f"- Verified `{expr.strip()}` = `{val}`")
                if "math_eval" not in used:
                    used.append("math_eval")
            except Exception:
                continue
        if verified:
            note = "Pre-computed exact values (use these directly):\n" + "\n".join(verified)
            return note, used, []
        return "", [], []


class WebIntelAgent(BaseAgent):
    """Web fetching & API intelligence with automatic SSRF pre-validation."""

    def preprocess(self, task: SubTask, ctx: AgentContext) -> tuple[str, list[str], list[str]]:
        urls = _URL_RE.findall(task.instruction)
        if not urls:
            return "", [], []
        notes: list[str] = []
        warnings: list[str] = []
        for url in urls[:4]:
            ok, reason = validate_url(url, allow_loopback=False)
            if ok:
                notes.append(f"- URL allowed: {url}")
            else:
                notes.append(f"- URL BLOCKED ({reason}): {url}")
                warnings.append(f"Blocked unsafe URL: {url}")
        return "\n".join(notes), [], warnings


class FileManagerAgent(BaseAgent):
    """Safe filesystem inspection, organization, and editing specialist."""


class DataAnalysisAgent(BaseAgent):
    """Data profiling specialist that auto-runs analyze_data on referenced CSV/JSON files."""

    def preprocess(self, task: SubTask, ctx: AgentContext) -> tuple[str, list[str], list[str]]:
        refs = _FILE_REF_RE.findall(task.instruction)
        data_refs = [r for r in refs if r.lower().endswith((".csv", ".json"))]
        if not data_refs:
            return "", [], []
        notes: list[str] = []
        used: list[str] = []
        for ref in data_refs[:2]:
            candidate = Path(ref)
            ws_candidate = ctx.config.workspace_dir / ref
            if candidate.is_file() or ws_candidate.is_file():
                res = ctx.tools.execute("analyze_data", {"path": ref}, allowed_tools=self.spec.allowed_tools)
                used.append("analyze_data")
                if res.ok:
                    notes.append(res.output)
        return "\n\n".join(notes), used, []


class AutomationAgent(BaseAgent):
    """Termux, shell, server, and Android automation specialist with risk pre-check."""

    def preprocess(self, task: SubTask, ctx: AgentContext) -> tuple[str, list[str], list[str]]:
        code_cmds = re.findall(r"`([^`]{3,120})`", task.instruction)
        warnings: list[str] = []
        notes: list[str] = []
        for cmd in code_cmds[:3]:
            if any(tok in cmd for tok in ("rm ", "mkfs", "dd ", "chmod", "git push", "sudo ", "curl ")):
                risk, reason = classify_shell_command(cmd)
                if risk != "safe":
                    notes.append(f"- Safety classification for `{cmd}`: {risk.upper()} ({reason})")
                    if risk == "blocked":
                        warnings.append(f"Blocked dangerous command in request: {cmd}")
        return "\n".join(notes), [], warnings


class SecurityAgent(BaseAgent):
    """Static security auditor that automatically runs scan_secrets on referenced targets."""

    def preprocess(self, task: SubTask, ctx: AgentContext) -> tuple[str, list[str], list[str]]:
        refs = _FILE_REF_RE.findall(task.instruction)
        target = "."
        for ref in refs:
            if Path(ref).is_file() or (ctx.config.workspace_dir / ref).is_file():
                target = ref
                break
        res = ctx.tools.execute("scan_secrets", {"path": target}, allowed_tools=self.spec.allowed_tools)
        if res.ok:
            return f"Automated static security scan (`{target}`):\n{res.output}", ["scan_secrets"], []
        return "", ["scan_secrets"], []


def create_default_agents() -> AgentRegistry:
    """Register all 10 Kaiser AI specialist agents with least-privilege tool access."""
    registry = AgentRegistry()

    registry.register(
        ResearchAgent(
            AgentConfig(
                name="research",
                role="Research & Synthesis Specialist",
                description="Gathers facts across web and memory, compares sources, and produces structured briefings.",
                system_prompt=(
                    "Conduct thorough, accurate research. Prefer verified tool outputs over guesses. "
                    "Clearly distinguish verified facts from assumptions and include source URLs when fetched."
                ),
                allowed_tools=["web_search", "web_fetch", "search_memory", "save_memory"],
                default_tier="heavy",
                temperature=0.2,
                max_steps=8,
                personality="objective, thorough, citation-driven",
            )
        )
    )
    registry.register(
        CodingAgent(
            AgentConfig(
                name="coding",
                role="Principal Software Engineer",
                description="Designs, writes, edits, debugs, and tests production code across languages.",
                system_prompt=(
                    "Write clean, modular, secure, tested code. Use file and execution tools directly instead "
                    "of asking the user to run manual steps. Verify changes when possible and explain file paths clearly."
                ),
                allowed_tools=[
                    "read_file", "write_file", "edit_file", "list_dir", "search_files",
                    "run_python", "run_shell", "search_memory", "save_memory",
                ],
                default_tier="heavy",
                temperature=0.15,
                max_steps=12,
                personality="pragmatic, clean-code focused, thorough",
            )
        )
    )
    registry.register(
        PythonAgent(
            AgentConfig(
                name="python",
                role="Python Execution & Debugging Specialist",
                description="Rapidly writes, executes, benchmarks, and fixes Python scripts.",
                system_prompt=(
                    "Solve tasks with idiomatic Python 3.10+. Prefer standard library on Termux. "
                    "Run scripts via `run_python` to verify outputs and catch runtime errors."
                ),
                allowed_tools=["run_python", "read_file", "write_file", "edit_file", "math_eval"],
                default_tier="heavy",
                temperature=0.1,
                max_steps=8,
                personality="concise, empirical, pythonic",
            )
        )
    )
    registry.register(
        ReasoningAgent(
            AgentConfig(
                name="reasoning",
                role="Strategic Reasoning & Planning Specialist",
                description="Handles logical reasoning, architecture decisions, tradeoffs, explanations, and quick chat.",
                system_prompt=(
                    "Think step-by-step, state key assumptions, weigh tradeoffs clearly, and give actionable "
                    "answers without unnecessary fluff. For simple greetings or quick questions, reply concisely."
                ),
                allowed_tools=["search_memory", "save_memory"],
                default_tier="heavy",
                temperature=0.25,
                max_steps=4,
                personality="analytical, lucid, balanced",
            )
        )
    )
    registry.register(
        MathematicsAgent(
            AgentConfig(
                name="mathematics",
                role="Mathematics & Quantitative Specialist",
                description="Performs exact calculations, algebra, probability, statistics, and step-by-step proofs.",
                system_prompt=(
                    "Always verify arithmetic and numeric steps using pre-computed values, `math_eval`, or "
                    "`run_python`. Present derivations cleanly and double-check units and edge cases."
                ),
                allowed_tools=["math_eval", "run_python"],
                default_tier="heavy",
                temperature=0.05,
                max_steps=6,
                personality="exact, rigorous, step-by-step",
            )
        )
    )
    registry.register(
        WebIntelAgent(
            AgentConfig(
                name="web_intel",
                role="Web Intelligence & API Specialist",
                description="Fetches webpages, inspects APIs, verifies local HTTP servers, and extracts structured info.",
                system_prompt=(
                    "Fetch and inspect URLs or HTTP endpoints safely. Extract key structured facts and report "
                    "HTTP status codes or failures transparently. Never bypass SSRF protections."
                ),
                allowed_tools=["web_search", "web_fetch", "http_request"],
                default_tier="heavy",
                temperature=0.15,
                max_steps=6,
                personality="sharp, structured, factual",
            )
        )
    )
    registry.register(
        FileManagerAgent(
            AgentConfig(
                name="file_manager",
                role="File & Workspace Specialist",
                description="Inspects, searches, creates, edits, organizes, and safely deletes files.",
                system_prompt=(
                    "Keep workspaces tidy and inspect files before modifying them. Never delete files without "
                    "explicit confirmation via `delete_file`. Report exact paths and sizes."
                ),
                allowed_tools=["read_file", "write_file", "edit_file", "list_dir", "search_files", "file_info", "delete_file"],
                default_tier="light",
                temperature=0.1,
                max_steps=8,
                personality="careful, organized, transparent",
            )
        )
    )
    registry.register(
        DataAnalysisAgent(
            AgentConfig(
                name="data_analysis",
                role="Data Analysis & Profiling Specialist",
                description="Profiles CSV/JSON datasets, computes summary statistics, and generates concise reports.",
                system_prompt=(
                    "Use `analyze_data` and `run_python` for exact statistics. Never invent numbers. "
                    "Highlight missing values, outliers, trends, and practical takeaways."
                ),
                allowed_tools=["analyze_data", "read_file", "run_python", "write_file", "math_eval"],
                default_tier="heavy",
                temperature=0.1,
                max_steps=8,
                personality="quantitative, insightful, exact",
            )
        )
    )
    registry.register(
        AutomationAgent(
            AgentConfig(
                name="automation",
                role="Termux, Server & Android Automation Specialist",
                description="Runs validated shell commands, manages local web servers, and interacts with Termux:API.",
                system_prompt=(
                    "Automate Termux shell tasks, background servers (`start_server`/`stop_server`/`list_servers`), "
                    "and Android actions safely. Prefer clean commands and report live URLs, PIDs, and exit codes."
                ),
                allowed_tools=["run_shell", "start_server", "stop_server", "list_servers", "manage_apps", "termux_device", "http_request"],
                default_tier="heavy",
                temperature=0.1,
                max_steps=10,
                personality="reliable, cautious, operational",
            )
        )
    )
    registry.register(
        SecurityAgent(
            AgentConfig(
                name="security",
                role="Security Engineering & Audit Specialist",
                description="Audits code for vulnerabilities, leaked secrets, injection risks, and insecure patterns.",
                system_prompt=(
                    "Analyze code and configuration with a defensive security mindset. Ground findings in actual "
                    "scan results, rank severity (HIGH/MEDIUM/LOW), and propose concrete remediations. "
                    "Never echo actual secret values."
                ),
                allowed_tools=["read_file", "search_files", "list_dir", "scan_secrets"],
                default_tier="heavy",
                temperature=0.1,
                max_steps=6,
                personality="vigilant, precise, defensive",
            )
        )
    )

    return registry
