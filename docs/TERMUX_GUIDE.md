# Kaiser AI v3.0 — Android Termux Setup & Optimization Guide

## 1. Prerequisites

1. Install **Termux** from F-Droid (avoid the outdated Google Play Store build).
2. Optional: install **Termux:API** from F-Droid for battery status, notifications, clipboard, and TTS.

## 2. Installation

```bash
pkg update && pkg upgrade -y
pkg install python git -y
# Optional for Android device integration:
pkg install termux-api -y

termux-setup-storage

git clone https://github.com/Ankit-Sahu-AI/Kaiser-AI-Termux-v1.git
cd Kaiser-AI-Termux-v1
cp .env.example .env
```

> **Note:** Kaiser AI v3.0 requires **zero** `pip install` packages to run! It uses Python's standard library for HTTP, streaming, SQLite memory, TF-IDF search, math evaluation, and CSV/JSON analysis.

If you still want the optional packages:
```bash
pip install -r requirements.txt
```

## 3. Running Kaiser AI

```bash
# Recommended
python -m kaiser

# Safe Workspace Mode (confines file tools to workspace/)
python -m kaiser --safe

# System health check
python -m kaiser --health

# Legacy launcher (also uses v3.0)
cd agent && python main.py
```

## 4. Configuring Free API Keys Safely

Run `/key` inside Kaiser AI to enter keys using hidden input (`getpass()`). Keys are written to `.env` with `chmod 600` and are never echoed to the screen or logs.

Recommended free-tier providers:
- **Gemini**: https://aistudio.google.com/apikey
- **Groq**: https://console.groq.com/keys
- **NVIDIA**: https://ngc.nvidia.com/setup/api-key
- **OpenRouter**: https://openrouter.ai/keys

After adding keys, run `/discover` to refresh the fastest active free chat models.

## 5. Mobile Performance & Battery Tips

- **Concurrency**: On Termux, Kaiser automatically caps parallel specialist workers to `2` to keep RAM usage and thermals low. Override with `MAX_CONCURRENT_AGENTS=1` on low-RAM phones.
- **Wake Lock**: When `termux-api` / `termux-wake-lock` is available, Kaiser acquires a wake lock during heavy/marathon tasks and always releases it in a `finally` block.
- **Tier Routing**: Leave mode on `/auto` — simple greetings and short questions use `light` models and skip multi-agent planning.
- **Response Cache**: Enabled by default (`CACHE_TTL_SECONDS=1800`) to preserve daily free-tier API quota.
- **Colors**: Set `NO_COLOR=1` in `.env` if using a monochrome terminal theme.

## 6. Optional Local Model (Ollama / llama.cpp)

You can point Kaiser at any local OpenAI-compatible server running on your phone or LAN:
```env
CUSTOM_LLM_BASE_URL=http://127.0.0.1:11434/v1
CUSTOM_LLM_MODEL=qwen2.5:1.5b
```

## 7. Troubleshooting

- **Network drops on Gemini OpenAI endpoint**: Kaiser automatically falls back to Gemini's native `v1beta/models/...:generateContent` REST endpoint.
- **`termux-api` errors**: Ensure both the Termux package (`pkg install termux-api`) and the F-Droid Termux:API Android app are installed and permissions granted.
- **App launching restricted**: Android 11+ restricts `am start` from Termux. Pair Wireless ADB (`pkg install android-tools`) to enable `manage_apps`.
- **Inspect system status**: Run `/health` inside Kaiser or `python -m kaiser --health`.
