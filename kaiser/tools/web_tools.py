"""Web intelligence tools with per-hop SSRF redirect guards, size caps, and untrusted wrapping."""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request

from kaiser.config import KaiserConfig
from kaiser.memory.sanitizer import wrap_untrusted_content
from kaiser.tools.registry import ToolRegistry, ToolSpec
from kaiser.tools.security import validate_url

MAX_FETCH_BYTES = 512_000
MAX_TEXT_CHARS = 6000
MAX_REDIRECTS = 5


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Validates every HTTP redirect hop to prevent SSRF bypass via 301/302 redirects."""

    def __init__(self, allow_loopback: bool = False) -> None:
        super().__init__()
        self.allow_loopback = allow_loopback
        self._hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self._hops += 1
        if self._hops > MAX_REDIRECTS:
            raise urllib.error.HTTPError(newurl, code, "Too many redirects", headers, fp)
        ok, reason = validate_url(newurl, allow_loopback=self.allow_loopback)
        if not ok:
            raise urllib.error.HTTPError(newurl, 403, f"Redirect blocked ({reason})", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _strip_html(raw: str) -> str:
    cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return html.unescape(re.sub(r"\s+", " ", cleaned)).strip()


def _http_get_text(url: str, timeout: int = 12, allow_loopback: bool = False) -> str:
    opener = urllib.request.build_opener(_SafeRedirectHandler(allow_loopback=allow_loopback))
    req = urllib.request.Request(url, headers={"User-Agent": "KaiserAI-Termux/3.1"}, method="GET")
    with opener.open(req, timeout=timeout) as resp:
        raw = resp.read(MAX_FETCH_BYTES)
        charset = resp.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def register_web_tools(registry: ToolRegistry, config: KaiserConfig) -> None:
    def web_search(query: str) -> str:
        q = (query or "").strip()
        if not q:
            return "ERROR: Search query cannot be empty."
        encoded = urllib.parse.urlencode({"q": q, "format": "json", "no_html": 1, "skip_disambig": 1})
        snippets: list[str] = []
        try:
            raw_json = _http_get_text(f"https://api.duckduckgo.com/?{encoded}", timeout=10)
            data = json.loads(raw_json)
            if data.get("AbstractText"):
                snippets.append(f"Summary: {data['AbstractText']}")
            for topic in data.get("RelatedTopics", [])[:6]:
                if isinstance(topic, dict) and topic.get("Text"):
                    url = topic.get("FirstURL", "")
                    suffix = f" ({url})" if url else ""
                    snippets.append(f"- {topic['Text']}{suffix}")
        except Exception:
            pass

        if snippets:
            return wrap_untrusted_content("\n".join(snippets)[:3500], source="web_search")

        try:
            lite_q = urllib.parse.urlencode({"q": q})
            page = _http_get_text(f"https://lite.duckduckgo.com/lite/?{lite_q}", timeout=12)
            links = re.findall(
                r'class="result-link"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
                page,
                flags=re.IGNORECASE | re.DOTALL,
            )
            for href, title_html in links[:6]:
                title = _strip_html(title_html)
                if title:
                    snippets.append(f"- {title} ({href})")
            if snippets:
                return wrap_untrusted_content("\n".join(snippets)[:3500], source="web_search")
        except Exception as err:
            return f"INFO: Web search unavailable ({config.mask_secrets(str(err))})."

        return f"INFO: No instant web results found for '{q}'."

    def web_fetch(url: str) -> str:
        target = (url or "").strip()
        ok, reason = validate_url(target, allow_loopback=False)
        if not ok:
            return f"ERROR: Unsafe URL blocked ({reason})."
        try:
            raw = _http_get_text(target, timeout=12, allow_loopback=False)
            text = _strip_html(raw)
            body = text[:MAX_TEXT_CHARS] or "(No readable text found on page)"
            return wrap_untrusted_content(body, source=f"web_fetch:{target[:40]}")
        except Exception as err:
            return f"ERROR: Web fetch failed: {config.mask_secrets(str(err))}"

    def http_request(url: str, method: str = "GET", headers: dict[str, str] | None = None, body: str = "") -> str:
        target = (url or "").strip()
        ok, reason = validate_url(target, allow_loopback=True)
        if not ok:
            return f"ERROR: Unsafe URL blocked ({reason})."
        verb = (method or "GET").strip().upper()
        if verb not in ("GET", "HEAD", "POST"):
            return "ERROR: Only GET, HEAD, and POST methods are supported."
        req_headers = {"User-Agent": "KaiserAI-Termux/3.1"}
        if isinstance(headers, dict):
            req_headers.update({str(k): str(v) for k, v in headers.items()})
        data_bytes = body.encode("utf-8") if (body and verb == "POST") else None
        opener = urllib.request.build_opener(_SafeRedirectHandler(allow_loopback=True))
        req = urllib.request.Request(target, data=data_bytes, headers=req_headers, method=verb)
        try:
            with opener.open(req, timeout=12) as resp:
                status = int(getattr(resp, "status", 200))
                raw = resp.read(MAX_FETCH_BYTES).decode("utf-8", errors="replace") if verb != "HEAD" else ""
                payload = config.mask_secrets(f"STATUS: {status}\nBODY:\n{raw[:4000]}")
                return wrap_untrusted_content(payload, source="http_request")
        except Exception as err:
            return f"ERROR: HTTP request failed: {config.mask_secrets(str(err))}"

    registry.register(
        ToolSpec(
            name="web_search",
            description="Search the web via DuckDuckGo (JSON API with lite HTML fallback; untrusted output wrapped).",
            handler=web_search,
            input_schema={
                "type": "object",
                "properties": {"query": {"type": "string", "description": "Search query."}},
                "required": ["query"],
            },
            permission="network",
            timeout_seconds=20,
            untrusted_output=True,
            category="web",
        )
    )
    registry.register(
        ToolSpec(
            name="web_fetch",
            description="Fetch and extract readable text from an external http/https URL (redirect-safe SSRF guard).",
            handler=web_fetch,
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string", "description": "Full http/https URL."}},
                "required": ["url"],
            },
            permission="network",
            timeout_seconds=20,
            untrusted_output=True,
            category="web",
        )
    )
    registry.register(
        ToolSpec(
            name="http_request",
            description="Perform an HTTP GET, HEAD, or POST request (redirect-safe, allows loopback for local server checks).",
            handler=http_request,
            input_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target URL."},
                    "method": {"type": "string", "enum": ["GET", "HEAD", "POST"]},
                    "headers": {"type": "object", "description": "Optional request headers."},
                    "body": {"type": "string", "description": "Optional POST body."},
                },
                "required": ["url"],
            },
            permission="network",
            timeout_seconds=20,
            untrusted_output=True,
            category="web",
        )
    )
