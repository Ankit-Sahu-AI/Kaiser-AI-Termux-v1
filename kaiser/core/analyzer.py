"""RequestAnalyzer — fast deterministic intent, domain, and complexity classification."""

from __future__ import annotations

import re

from kaiser.core.types import RequestAnalysis, TaskComplexity

_SIMPLE_CHAT_RE = re.compile(
    r"^\s*(?:hi+|hey+|hello+|hlo+|namaste|yo|good\s+(?:morning|evening|afternoon|night)|"
    r"thanks?|thank\s+you|shukriya|ok(?:ay)?|bye|kaise\s+ho|kya\s+haal(?:\s+hai)?|who\s+are\s+you)\s*[!.?]*\s*$",
    re.IGNORECASE,
)

_CONTINUATION_RE = re.compile(
    r"^\s*(?:continue|resume|go\s+on|aage\s+badh[ao]?|continue\s+kro|keep\s+going)\s*[!.?]*\s*$",
    re.IGNORECASE,
)

# Domain scoring keywords (word-boundary matched to prevent substring bugs).
_DOMAIN_PATTERNS: dict[str, tuple[str, ...]] = {
    "security": (
        r"\bsecurity\b", r"\bvulnerab\w*\b", r"\baudit\b", r"\bsecret(?:s)?\b",
        r"\bapi\s+key\b", r"\bexploit\b", r"\binjection\b", r"\bxss\b", r"\bssrf\b",
        r"\bthreat\b", r"\bowasp\b", r"\bhardcoded\b", r"\bscan\b",
    ),
    "mathematics": (
        r"\bmath\w*\b", r"\bcalculat\w*\b", r"\bequation\b", r"\balgebra\b",
        r"\bcalculus\b", r"\bderivative\b", r"\bintegral\b", r"\bprobabilit\w*\b",
        r"\bmatrix\b", r"\bsqrt\b", r"\bfactorial\b", r"\bsolve\b",
        r"\b\d+\s*[\+\-\*/\^]\s*\d+\b",
    ),
    "data_analysis": (
        r"\bcsv\b", r"\bdataset\b", r"\banaly[sz]e\b", r"\banalysis\b",
        r"\bstatistics?\b", r"\bmean\b", r"\bmedian\b", r"\bprofile\b",
        r"\bdataframe\b", r"\bpandas\b", r"\bmetrics?\b", r"\breport\b",
        r"\.csv\b", r"\.json\b",
    ),
    "python": (
        r"\bpython\b", r"\bpytest\b", r"\btraceback\b", r"\bpip\b",
        r"\.py\b", r"\bscript\b",
    ),
    "coding": (
        r"\bcode\b", r"\bcoding\b", r"\bbuild\b", r"\bcreate\b", r"\bimplement\b",
        r"\brefactor\b", r"\bdebug\b", r"\bfix\b", r"\bwebsite\b", r"\bweb\s+app\b",
        r"\breact\b", r"\bhtml\b", r"\bcss\b", r"\bjavascript\b", r"\btypescript\b",
        r"\bapi\b", r"\bfunction\b", r"\bclass\b", r"\bapp\b", r"\bbanao\b",
        r"\bprogram\b", r"\brepo\w*\b", r"\barchitecture\b",
    ),
    "web_intel": (
        r"https?://", r"\bfetch\b", r"\bscrape\b", r"\bwebpage\b", r"\burl\b",
        r"\bendpoint\b", r"\bhttp\b",
    ),
    "research": (
        r"\bresearch\b", r"\bcompare\b", r"\blatest\b", r"\bnews\b",
        r"\bdocs\b", r"\bdocumentation\b", r"\bsearch\s+(?:the\s+)?web\b",
        r"\blook\s+up\b", r"\bstate\s+of\s+the\s+art\b", r"\bversus\b", r"\bvs\.?\b",
    ),
    "file_manager": (
        r"\blist\s+(?:files|dir|folder)\b", r"\bread\s+(?:the\s+)?file\b",
        r"\bdelete\s+(?:the\s+)?file\b", r"\bsearch\s+files\b", r"\bfind\s+file\b",
        r"\bmove\s+file\b", r"\brename\b", r"\bfolder\b", r"\bdirectory\b",
        r"\bfile_info\b", r"\bworkspace\b",
    ),
    "automation": (
        r"\bshell\b", r"\btermux\b", r"\bstart_server\b", r"\bstop_server\b",
        r"\bserver\b", r"\bdeploy\b", r"\binstall\b", r"\bbattery\b",
        r"\bnotify\b", r"\bnotification\b", r"\bclipboard\b", r"\btts\b",
        r"\bandroid\b", r"\bopen\s+app\b", r"\bcommand\b", r"\blocalhost\b",
        r"\bport\b",
    ),
    "reasoning": (
        r"\bwhy\b", r"\bexplain\b", r"\bplan\b", r"\bdesign\b",
        r"\btradeoff\w*\b", r"\bpros\s+and\s+cons\b", r"\bstrategy\b",
        r"\bsummariz\w*\b", r"\bthink\b",
    ),
}

_MULTI_STEP_MARKERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\band\s+then\b", re.IGNORECASE),
    re.compile(r"\bafter\s+that\b", re.IGNORECASE),
    re.compile(r"\bfirst\b.*\bthen\b", re.IGNORECASE | re.DOTALL),
    re.compile(r"\bstep\s+by\s+step\b", re.IGNORECASE),
    re.compile(r"\bend[- ]to[- ]end\b", re.IGNORECASE),
    re.compile(r"\band\s+(?:also|test|audit|verify|deploy|start|check|run|analyze)\b", re.IGNORECASE),
    re.compile(r"\baur\s+(?:phir|uske\s+baad|check|run|test|start|deploy|audit)\b", re.IGNORECASE),
)

_PRIORITY_ORDER: tuple[str, ...] = (
    "security",
    "data_analysis",
    "mathematics",
    "web_intel",
    "automation",
    "file_manager",
    "research",
    "python",
    "coding",
    "reasoning",
)


class RequestAnalyzer:
    """Classifies user requests without wasting extra LLM tokens."""

    def analyze(self, raw_input: str, forced_tier: str = "auto") -> RequestAnalysis:
        text = (raw_input or "").strip()
        norm = " ".join(text.lower().split())

        if _SIMPLE_CHAT_RE.match(text):
            tier = forced_tier if forced_tier in ("heavy", "light") else "light"
            return RequestAnalysis(
                raw_input=raw_input,
                normalized=norm,
                intent="chat",
                complexity=TaskComplexity.SIMPLE,
                primary_agent="reasoning",
                candidate_agents=["reasoning"],
                tier=tier,
                requires_tools=False,
                confidence=0.95,
            )

        is_cont = bool(_CONTINUATION_RE.match(text))

        scores: dict[str, int] = {}
        matched_keywords: list[str] = []
        for domain, patterns in _DOMAIN_PATTERNS.items():
            hits = 0
            for pat in patterns:
                if re.search(pat, text, flags=re.IGNORECASE):
                    hits += 1
                    matched_keywords.append(pat.strip(r"\b"))
            if hits:
                scores[domain] = hits

        if not scores:
            tier = forced_tier if forced_tier in ("heavy", "light") else ("light" if len(text) <= 80 else "heavy")
            complexity = TaskComplexity.SIMPLE if len(text) <= 100 else TaskComplexity.MODERATE
            return RequestAnalysis(
                raw_input=raw_input,
                normalized=norm,
                intent="general_qa",
                complexity=complexity,
                primary_agent="reasoning",
                candidate_agents=["reasoning"],
                tier=tier,
                requires_tools=False,
                is_continuation=is_cont,
                confidence=0.65,
            )

        # Rank domains by hit count, breaking ties by specificity order.
        ranked = sorted(
            scores.keys(),
            key=lambda d: (-scores[d], _PRIORITY_ORDER.index(d) if d in _PRIORITY_ORDER else 99),
        )
        # Drop generic `reasoning` only when a concrete domain matches as strongly or stronger.
        concrete = [d for d in ranked if d != "reasoning"]
        if concrete and (scores.get("reasoning", 0) <= scores.get(concrete[0], 0)):
            primary = concrete[0]
            candidates = concrete[:3]
        else:
            primary = ranked[0]
            candidates = [primary]

        # Avoid spawning both `python` and `coding` for a single Python script task.
        if "python" in candidates and "coding" in candidates and len(candidates) == 2:
            if not any(m.search(text) for m in _MULTI_STEP_MARKERS):
                candidates = [primary]

        multi_step_signal = any(m.search(text) for m in _MULTI_STEP_MARKERS)
        is_complex = (len(candidates) >= 2 and (multi_step_signal or len(text) >= 65)) or (
            multi_step_signal and len(text) >= 100
        )

        if is_complex:
            complexity = TaskComplexity.COMPLEX
        elif primary in ("reasoning", "mathematics") and len(text) <= 70 and not multi_step_signal:
            complexity = TaskComplexity.SIMPLE
        else:
            complexity = TaskComplexity.MODERATE

        requires_tools = primary != "reasoning"
        if forced_tier in ("heavy", "light"):
            tier = forced_tier
        elif complexity == TaskComplexity.SIMPLE and primary in ("reasoning", "file_manager"):
            tier = "light"
        else:
            tier = "heavy"

        return RequestAnalysis(
            raw_input=raw_input,
            normalized=norm,
            intent=primary,
            complexity=complexity,
            primary_agent=primary,
            candidate_agents=candidates,
            tier=tier,
            requires_tools=requires_tools,
            is_continuation=is_cont,
            keywords=list(dict.fromkeys(matched_keywords))[:10],
            confidence=min(0.95, 0.65 + 0.1 * scores.get(primary, 0)),
        )
