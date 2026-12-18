# ⚡ Kaiser AI v1 — Master Termux Autonomous Orchestrator

> **A modular, beginner-readable, zero-crash AI Agent framework built for Android Termux.**

Kaiser AI is a self-improving, multi-provider AI orchestrator that runs entirely on your Android device via Termux. It can write code, run shell commands, manage files, start web servers, browse the web, and remember everything across sessions — all without leaving your phone.

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 🧠 **Persistent Memory** | Learns rules, preferences, and project milestones in `kaiser_memory.md` |
| 🔄 **Multi-Provider Fallback** | Gemini → Groq → NVIDIA → OpenRouter with heavy/light model cascading |
| 🔍 **Auto-Discovery** | `/discover` command fetches live free models from provider APIs |
| 🛠 **13 Powerful Tools** | File ops, shell execution, Python runner, web server, web search, Android API |
| 🌐 **Web Server Management** | `start_server` / `stop_server` for instant localhost preview |
| 📱 **Termux:API Integration** | Battery, notifications, clipboard, TTS, app management |
| 🔐 **Hidden API Key Input** | `getpass()` — keys never appear on screen (screenshot-safe) |
| 📊 **Usage Tracking** | Daily per-provider request counts in `usage.json` |
| ⚙️ **Config-Driven** | All models, providers, timeouts in `config.py` — no hardcoding |

---

## 📁 Project Structure

```
Kaiser_AI_v1_public/
└── agent/
    ├── main.py                 # CLI entry point
    ├── agent_loop.py           # Core orchestration loop (Plan → Act → Observe)
    ├── config.py               # Central configuration (providers, models, paths)
    ├── llm_client.py           # Multi-provider LLM client with fallback & discovery
    ├── memory.py               # Persistent memory & session manager
    ├── tools.py                # 13 tool definitions (file, shell, web, android)
    ├── ui.py                   # Terminal UI & logging
    ├── usage.py                # API usage tracker
    ├── kaiser_memory.md        # Learned rules, preferences, milestones (sanitized)
    ├── .env.example            # Template for API keys (copy to .env)
    ├── .gitignore              # Ignores secrets, cache, logs, workspace
    └── README.md               # This file
```

---

## 🚀 Quick Start (Termux)

```bash
# 1. Install Termux & Termux:API (from F-Droid recommended)
# 2. Grant storage permission
termux-setup-storage

# 3. Clone this repo
git clone https://github.com/<your-username>/Kaiser_AI_v1_public.git
cd Kaiser_AI_v1_public/agent

# 4. Install Python dependencies
pkg install python python-pip -y
pip install -r requirements.txt  # or: pip install openai requests python-dotenv

# 5. Copy env template and add your API keys
cp .env.example .env
# Edit .env with your keys (or run Kaiser and use /key command for hidden input)

# 6. Run Kaiser AI
python main.py
```

---

## 🔑 API Keys (Free Tiers)

| Provider | Free Tier | Get Key |
|----------|-----------|---------|
| **Gemini** | 15 RPM, 1M tokens/day | [Google AI Studio](https://aistudio.google.com/apikey) |
| **Groq** | 30 RPM, 6k TPM | [Groq Console](https://console.groq.com/keys) |
| **NVIDIA** | Generous free tier | [NVIDIA NGC](https://ngc.nvidia.com/setup/api-key) |
| **OpenRouter** | Many free models | [OpenRouter Keys](https://openrouter.ai/keys) |

> **Tip:** Use `/key` command inside Kaiser for hidden, screenshot-safe key entry!

---

## 🎮 Commands

| Command | Description |
|---------|-------------|
| `/discover` | Auto-discover live free models from all providers |
| `/key` | Add/update API keys (hidden input) |
| `/usage` | Show today's API request counts |
| `/memory` | View `kaiser_memory.md` |
| `/remember <rule>` | Save a permanent rule to memory |
| `/forget` | Reset memory to default template |
| `/servers` | List active localhost servers |
| `/stopservers` | Stop all background servers |
| `/marathon` | Toggle deep-build mode (45 steps) |
| `/auto \| /heavy \| /light` | Set model tier routing |
| `/access` | Toggle Full Phone Access ↔ Safe Workspace |
| `/logs` | Toggle background activity logs |
| `/status` | Show current config & session status |
| `/clear` | Clear chat session (memory preserved) |
| `/help` | Show this help |
| `exit` | Quit Kaiser AI |

---

## 🛠 Tools Available to Kaiser

| Tool | Purpose |
|------|---------|
| `read_file` | Read any file (text) |
| `write_file` | Create/overwrite files |
| `edit_file` | Surgical string replacement |
| `list_dir` | List directory contents |
| `search_files` | Find files by name or content |
| `run_python` | Execute Python code (10s timeout) |
| `run_shell` | Run Termux shell commands (45s timeout) |
| `start_server` | Start background HTTP server |
| `stop_server` | Stop background server by PID |
| `web_search` | Search the web (DuckDuckGo HTML) |
| `web_fetch` | Fetch clean text from URL |
| `manage_apps` | List/open Android apps |
| `termux_device` | Battery, notify, clipboard, TTS |
| `save_memory` | Persist rules/preferences/projects |

---

## 🧠 Memory System

`kaiser_memory.md` has three sections:

1. **Learned Rules & Workflow** — Auto-captured from phrases like "yaad rakhna", "hamesha", "remember that"
2. **User Preferences** — Owner info, device, preferences
3. **Completed Projects & Milestones** — Auto-logged when build tools are used

---

## 🔒 Security & Privacy

- **No telemetry** — Everything runs locally on your device
- **API keys in `.env`** — Never committed (in `.gitignore`)
- **Hidden key entry** — `/key` uses `getpass()` (no screen echo)
- **Secret masking** — Logs automatically redact API keys
- **Safe mode** — `/access` toggles filesystem restrictions

---

## 📦 Requirements

- Android 7+ with Termux (F-Droid version recommended)
- Termux:API app (for notifications, clipboard, TTS, battery)
- Python 3.10+
- `openai`, `requests`, `python-dotenv` packages

```bash
pip install openai requests python-dotenv
```

---

## 🤝 Contributing

1. Fork the repo
2. Create a feature branch
3. Make your changes (keep code beginner-readable!)
4. Test on Termux
5. Submit a PR

---

## 📄 License

MIT License — Feel free to use, modify, and distribute.

---

## 🙏 Credits

Built with ❤️ for the Termux community by **Ankit Sahu** (BCA Student, POCO F6).

Inspired by: AutoGPT, BabyAGI, LangChain, and the amazing free-tier providers (Google, Groq, NVIDIA, OpenRouter).

---

> **Kaiser AI** — *Your autonomous AI orchestrator, running entirely in your pocket.* 📱⚡