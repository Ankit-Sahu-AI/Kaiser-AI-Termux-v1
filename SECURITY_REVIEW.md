# SECURITY_REVIEW.md — Kaiser AI v3.1 Adversarial Security Review

> Scope: Full review of `kaiser/` v3.1 covering 10 adversarial threat vectors.

---

## Threat Matrix & Controls

| Threat Vector | Status | Controls & Evidence | Remaining Risk / Note |
|---|---|---|---|
| **1. Prompt Injection** | Hardened | `wrap_untrusted_content()` wraps `web_search`, `web_fetch`, `http_request`, and all MCP outputs in `<untrusted_tool_output>` tags, neutralizes spoofed closing tags, flags injection markers (`warning="injection_patterns:..."`), and `BaseAgent` system prompt instructs models never to treat wrapped output as instructions. | Probabilistic LLMs cannot guarantee 100% immunity against novel indirect prompt injections; permission gates act as the hard backstop. |
| **2. Malicious Tool Outputs** | Hardened | Tool outputs are masked via `config.mask_secrets()`, truncated by `compact_tool_output()`, and wrapped as untrusted for external sources. `ReviewCoordinator.quick_audit()` flags outputs containing injection markers. | Local file reads (`read_file`) are trusted only within workspace; consider opt-in untrusted wrapping for unknown external files. |
| **3. Path Traversal** | Hardened | `resolve_safe_path()` rejects null bytes (`\x00`), resolves symlinks via `Path.resolve()`, enforces `candidate.is_relative_to(workspace_root)` in safe mode, and blocks writes under `/system`, `/proc`, `/dev`, `/etc`, `/root`, `/boot`, `/sys` with segment-safe `is_relative_to()` (fixing v1's `/etcetera` bug). | Full Phone Access mode (`ALLOW_FULL_PHONE_ACCESS=true`) intentionally permits user-dir access; use `--safe` for untrusted tasks. |
| **4. SSRF & Redirect Bypass** | Hardened | `validate_url()` blocks non-HTTP schemes, embedded URL credentials, metadata hosts (`169.254.169.254`, `metadata.google.internal`), link-local/multicast/reserved IPs, and RFC1918 private IPs on external `web_fetch`. `_SafeRedirectHandler` re-validates **every redirect hop** (max 5 hops). | DNS rebinding between pre-check and `connect()` remains theoretically possible on compromised DNS; mitigated partially by redirect/IP checks. |
| **5. Command Execution** | Hardened | `classify_shell_command()` blocks fork bombs, `mkfs`, `dd of=/dev/`, `rm -rf /`, `shutil.rmtree('/')`, and power controls; gates `rm -r`, `curl\|sh`, `chmod -R 777`, `sudo`/`su`, `git push --force`, `eval`, and `authorized_keys` overwrites behind confirmation. Extended to `start_server(command=...)`. | Shell commands still run via `shell=True` when explicitly used; never enable auto-confirm in production. |
| **6. Secret Leakage** | Hardened | `scrubbed_subprocess_env()` strips all API keys and secret-like env vars before `run_python`, `run_shell`, and `start_server`. `mask_secrets()` redacts both exact loaded values and known key regexes (Google, Groq, NVIDIA, OpenRouter, Anthropic, OpenAI, GitHub, AWS, private keys). `scan_secrets` never prints secret values. | Secrets echoed inside transformed formats (e.g., base64-encoded by malicious code) would not match regex redaction. |
| **7. Memory Poisoning** | Hardened | `is_memory_poisoning_attempt()` rejects rules/edits containing override/jailbreak/exfiltration/disable-safety directives before SQLite or Markdown storage. Credential sanitizer redacts API keys & password assignments. | Subtle social-engineering preferences without trigger keywords could still be saved via explicit user approval; `/memory` inspection/deletion provides control. |
| **8. Permission Escalation** | Hardened | Least-privilege tool allowlists per specialist agent enforced inside `ToolRegistry.execute(..., allowed_tools=...)`. Critical files (`.env`, SSH keys, `.git/hooks`, `.git/config`, `mcp_servers.json`) require confirmation on write/edit. | Users running Full Phone Access have broad Termux filesystem access by design. |
| **9. Concurrent File Modifications** | Hardened | `GLOBAL_FILE_LOCKS` serializes concurrent `read`/`write`/`edit`/`delete` on the same resolved path, paired with thread-unique atomic temp-file replacement (`os.replace`). Verified by 6-thread concurrent write test in `tests/test_v31_features.py`. | Multi-process concurrent edits from outside Kaiser rely on OS semantics. |
| **10. External MCP Tool Trust** | Hardened | `MCPToolBridge` forces `permission="mcp_external"`, `untrusted_output=True`, `side_effect=True`, and `requires_confirmation=True` by default on every discovered MCP tool. Verified end-to-end against a mock stdio MCP server subprocess. | Stdio MCP servers execute locally as the user's UID; only enable servers in `mcp_servers.json` whose binaries you trust. |

---

## Automated Security Verification
All security controls above are directly tested in:
- `tests/test_tools_and_security.py` (9 tests)
- `tests/test_v31_features.py` (prompt injection, memory poisoning, RFC1918/redirect SSRF, shell hardening, concurrent file atomicity, MCP sandbox — 10 tests)
