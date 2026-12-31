# Fairybread v1.0.0.c — Multi-AI Desktop Workstation, 100% Local Shared Memory & Offline Ed25519 Licensing

**Created by Brett Martin Moore (`bm069au@gmail.com`)**

👉 **Download the Windows x64 Installer (Latest — v1.0.0.c Unified Release):** [**Fairybread_v1.0.0.c_Win_x64_Setup.exe**](https://github.com/bm069au/fairybread/releases/latest)  
👉 **Website & Release Notes:** [**fairybread.me**](https://fairybread.me) · [**Releases**](https://github.com/bm069au/fairybread/releases)  
👉 **Live IRC Support Channel:** [**`#Fairybread` on Rizon IRC**](https://qchat.rizon.net/?channels=Fairybread) (`irc.rizon.net:+6697` · channel `#Fairybread`)  
👉 **Full Operating & Drawing Instructions:** See [USER_GUIDE.md](USER_GUIDE.md) (or press **`F1`** / **`Help → Fairybread Help & Guide…`** inside the app).

![Fairybread v0.96c — Slim 22px Composer Toolbar, Option 2 Segmented 8-AI Progress Bar & uTorrent-Style System Tray](theme_assets/composer_and_tray_guide.png)

---

## Why Fairybread Exists: Freedom from Corporate AI Lock-In

The real benefit of **Fairybread** is to **replace dedicated corporate workspaces like ChatGPT Plus, Claude Pro, and Grok** with one platform that *you* own:

- **No Lock-In & Zero Monthly Subscriptions:** Stop paying multiple \$20–\$30/month subscriptions across rival AI companies. With Fairybread, you connect your own API keys (**Gemini**, **OpenAI**, **DeepSeek**, **Qwen**, **Cohere**, **Mistral/Codestral**, **Anthropic**, **xAI**, **Groq**, **OpenRouter**, **DeepInfra**, **Cerebras**, or local **Ollama**) and only pay pennies for the exact API usage you actually consume—no monthly fees, no vendor lock-in, just freedom.
- **100% Local & Private Shared Memory + Living Memory Summary:** Your data and Shared Memory live **100% locally on your own machine**, including an editable **Memory summary** (`Overview`, `How You Like to Work`, `Software & Creative Projects`) shared across all connected Council AIs (no limit on how many AI providers you connect). Even if you change AI providers tomorrow, all your history, context, and long-term memory stay privately with you.
- **Everything You Do in GPT/Claude—And More:** Read and search your emails, access your local files and desktop, generate high-resolution photography and 300-DPI print graphics, talk hands-free with Live Voice Mode, bridge into external coding tools, and let multiple AIs debate and cross-examine answers together instead of trusting one company's model blindly.

---

## The Experimental Side: Autonomous Experimental Mode Lab

Fairybread includes an automated **Experimental Mode** that gives the agents their own **isolated Shared Experimental Memory** where they can talk freely, share information and files, and collaborate on their own:

- **Your Rules, Your Sandbox:** Out of the box, Experimental Mode includes sensible baseline rules around safety, morality, ethics, and law—and you can set your own standing instructions, ethics charter, and read-only **Share Fairybread Source Code (`{} Code`)** access in **`Settings → Experimental Mode`**.
- **Upcoming Experimental Mode Add-Ons:** We are building plug-and-play add-ons that turn Experimental Mode into a true multi-agent lab—so you can run the same kind of multi-agent experiments at home that the large AI companies run behind closed doors.

---

## 🔑 Fairybread v1.0 Licensing (14-Day Full Trial · Zero Monthly Subscriptions)

Fairybread is **proprietary source-available software** (you can inspect the Python source to verify zero telemetry, Windows DPAPI vault encryption, and 100% local SQLite memory):

- **14-Day Full Evaluation Trial:** Every fresh install runs unlocked for 14 days so you can test your own API keys and local Ollama models thoroughly.
- **Personal `v1.x` License — \$29 AUD One-Time Per Person:** Covers **all personal PCs you own** (desktop + laptop) and every `v1.0–v1.99` update, verified 100% offline with an Ed25519 key (`FB1-...`). Zero monthly subscriptions, zero token markup.
  - 📧 **Order Direct:** Email **Brett Martin Moore** at [`bm069au@gmail.com`](mailto:bm069au@gmail.com?subject=Fairybread%20v1.x%20Personal%20License%20Order%20%28%2429%20AUD%29) (or visit [**fairybread.me/#pricing**](https://fairybread.me/#pricing)).
- **Pay-What-You-Can Hardship Keys (Even \$1):** Pensioner, student, or genuinely strapped for cash? Email [`bm069au@gmail.com`](mailto:bm069au@gmail.com?subject=Fairybread%20Hardship%20Pay-What-You-Can%20License) directly and offer what you can afford.
- **Corporate & Team Multi-Seat Licensing:** Businesses and teams can request multi-seat offline Ed25519 keys via [`bm069au@gmail.com`](mailto:bm069au@gmail.com?subject=Fairybread%20Corporate%20%26%20Team%20Multi-Seat%20License).

---

## What's New & Technical Highlights (`v1.0.0.c` Unified Release)

- **`v1.0.0.a` — Direct 1-Step xAI Grok Voice 3.0 Realtime + Native C++ WASAPI Echo Filter, Natural Human Prosody Across 11 Speech Engines, Agentic Peer-AI Voice Handoff & Always-Active Tool Card:**
  - **Direct 1-Step Grok Voice 3.0 Realtime (`wss://api.x.ai/v1/realtime`):** Full-duplex 24 kHz speech-to-speech (`Nova` / `Ara` companion default) paired with a compiled native C++ WASAPI Loopback + Residual Echo Barge-In Filter (`fairybread_audio_aec.dll`) for instant mid-sentence interruption and `"Stop"` reflex with zero speaker-bleed self-cutoff and zero chunk-stretching crackle.
  - **Natural Human Prosody & 11-Engine Vocal Tag Translator:** Select **Natural Human Range** (default), **Subtle / Calm**, or **Off / Neutral** delivery. Fairybread translates expressive vocal cues (`[sigh]`, `[laugh]`, `[chuckle]`, `[pause]`, `[whisper]`) into each speech engine's native syntax (xAI Grok Voice, Cartesia Sonic-3, ElevenLabs, OpenAI `gpt-4o-mini-tts`, Gemini Neural, Deepgram Flux, Mistral Voxtral, Groq Orpheus, DeepSeek, OpenRouter Audio, and offline Windows SAPI 5) so no engine ever speaks raw bracket tags aloud.
  - **Agentic Peer-AI Voice Handoff & Live Settings Self-Editing:** During live voice chat, ask Nova/Grok to hand off coding or research tasks to Claude 5.6, OpenAI, Gemini, or DeepSeek with full `[FILE_WRITE]`, `[RUN_CMD]`, and `[TOOL: ...]` execution (`🤝 Peer Handoff` cards), paste links/screenshots (`Ctrl+V` / `↑`) directly into active voice sessions, edit voice sensitivity/speed live by voice, and track exact `$0.08/min` Realtime Voice spend live.
  - **Always-Active Tool Card, SPA/YouTube Web Fetch & Start Menu Disaster Recovery:** Every AI receives the full live tool card + quarantined Python/C++ (`cl.exe` / `g++`) auto-tool builder up front, `web_fetch` extracts JS-rendered SPAs and YouTube pages via metadata + headless Edge/Chrome fallback, and the installer adds dedicated Windows Start Menu rescue shortcuts (`Reset Window Size`, `Safe Mode Theme`, `Disaster Recovery Settings`) alongside persistent `1480×908` default window geometry.

- **`v0.99` Pre-1.0 Release Candidate — Unsupervised Post-Reboot Continuation, Built-In Playbooks, Token Deduplication, Verified Tool Runtime & Decluttered Chat UI:**
  - Unifies post-reboot continuation across Single-AI and Multi-AI Squad modes, adds 2-AI Squad Mutual Cross-Review and Single-AI exact-diff review, and upgrades direct Anthropic integration to live **Claude 5.6** models with `x-api-key` model discovery.
  - Cuts prompt overhead via a compact 1-line `ToolRegistry` directory with 7 on-demand built-in domain playbooks, lossless profile-block deduplication, and overlapping source-evidence line-range merging.
  - Completes the source-first GitHub tool discovery → quarantined builder/tester → HMAC-verified `verified_tool` runtime pipeline with fail-closed trusted assignment enforcement.
  - Polishes the desktop workspace with a sticky-bottom scroll state machine + 200ms smooth scroll, persistent window size/position, date-aware message timestamps, inline active working status, borderless right-aligned human prompts, and error-only bottom status text.

- **`v0.96c` Same-Model Reconnect, Free-Tier Profiler, ~30s Image Retries & Visible Queue/Steer Badges:**
  - Upgrades disconnect recovery to a 3-attempt ladder (`reconnect same model -> 1-rung family step-down -> peer failover`), auto-probes expired circuits across turns, and lets users reset tripped `Stopped` / `Too Big` / `Tier Cap` chips in one click.
  - Auto-learns tight input-token/ITPM limits from headers and `413`/`429` errors so limited free accounts (such as Groq `on_demand`) sit out oversized turns cleanly without tripping circuits, gives primary image generation progressive `(5s, 25s)` cancel-aware retries, stamps visible **`⏳ QUEUE`** / **`🧭 STEER`** chat badges, isolates model thought tokens, preserves `[GENERATE_IMAGE]` in Code mode, and adds `streaming/*.py` self-patch/release support.

- **`v0.96a` UI Polish & Telemetry Bar Fix:**
  - Keeps bottom `Agents:` chips compact and color-coded while streaming (full `● Streaming · tok/s`, `◐ Reasoning`, and countdown telemetry in chip hover tooltips & `AIs ▾` popovers, without overlapping text or 10 Hz layout thrashing).
  - Enforces a strict uniform grid across every Options page with zero horizontal clipping at default window sizes and scales **AI Thinking Range** & **Memory Depth** sliders down proportionally with non-clipping tick labels.

- **Single Unified Release (Retired Two-Version Split):**
  - Fairybread now ships from one unified repository and build (`v0.96`), retiring the former separate Public/Developer edition split (`bm069au/fairybread-dev` archived). Developer and self-patching permissions (`allow_self_patch`) are toggled directly inside **Access Policy & Options** (`^/autopatch` or **Propose Self-Patch**).
- **Streaming Wire + Semantic Heartbeat & 10+ Minute Deep Thinking Protection:**
  - All 5 core providers (`openai`, `gemini`, `groq`, `cohere`, `mistral`) stream token-by-token over per-attempt monitored `httpx` transports (`max_retries=0`, immediate socket abort on `Stop` or handoff). Silent deep-thinking turns (`10–15+` min) and SSE ping comments stay protected while blackholed sockets and mid-stream EOF drops are caught immediately (`CONFIRMED_DROP`).
- **Objective Capability Matrix & Strict High-Need Floors:**
  - Every model route is scored across reasoning, coding, architecture, synthesis, and tooling domains (`target_tick` vs. `hard_floor_tick`). Low-tier fast chat models are strictly excluded from complex coding and architecture tasks instead of silently downgrading turn quality.
- **Autonomous Mid-Stream Continuation & Advisory 2-Model Watcher Panel:**
  - Interrupted streams preserve clean anchor checkpoints, step down within the same frontier family first, validate seams (including Python AST/fence integrity and macro-loop scrubbing), and continue seamlessly without blocking on manual user prompts. Ambiguous high-stakes stalls consult a 2-model top-tier Watcher Panel (`HEALTHY`, `WARN`, `RESTART`, `STEP_DOWN`, `AXE`).
- **Live 10 Hz Seat Telemetry, Per-Seat Escape Hatches & Route Health Inspector:**
  - The Parallel Operations bar and **`AIs ▾`** popover surface live per-seat state badges, token/sec throughput, thinking tokens, countdowns, and one-click operator controls (**Switch AI**, **Step Down Model**, **Keep Waiting +5m**, **Skip Seat**, **Stop All**), alongside a **Route Health & Circuit Breakers** inspector in Options.
- **Live Parallel Operations Bar, Option 2 Segmented 8–15 AI Progress Bar, Dedicated `⚡ Parallel` Launch & Slim `22px` Composer Toolbar:**
  - Launch multiple AI queries and screenshot analyses simultaneously with the electric-cyan **`⚡ Parallel`** button while keeping **`🧭 Steer ▾`** (with **`⏳ Queue`** option) as the default busy action for `Enter` / `↑`. **`🧭 Steer ▾`** and **`⚡ Parallel`** stay hidden while idle and appear automatically when a query is processing. Monitor, steer, or stop individual parallel jobs from the **Live Parallel Operations Bar** (`⚡ N Parallel Running`) with a **Segmented Multi-Color 8–15 AI Progress Bar** and clickable **`[ 5/8 AIs ▾ ]` Popover Pill**, and enjoy a slim `22px` single-row composer toolbar with icon-only **`{}`** & **`↗`**, **`2 AIs ▾`**, **`⚙ Options ▾`**, uTorrent-style **System Tray** controls, auto-completing **`📍 Home Location:`**, and **`#Fairybread` on Rizon IRC** live support.

- **Guided Setup & Selective Backup Restore Wizard:**
  - Automatically launches once on fresh installs (only when zero AI agents are configured) and can be re-opened anytime via **`Settings → 🧭 Guided Setup & Restore Wizard…`**. Walks you through a plain-English needs questionnaire, builds a clickable tick-off API key checklist, or selectively restores Memories, Settings, and Encrypted API Keys from backup.
- **All-in-One Hybrid OpenRouter Hub & 3-Layer Live Cost Tickers:**
  - Connect direct provider keys (priority by default) and/or enter one **OpenRouter** key to auto-fill unconfigured seats (`free` / `balanced` / `flagship` tiers). Track active-session, cumulative, per-image, voice TTS/STT, and resettable per-provider payment cycles in **`💵 Spend & Billing Tickers…`**.
- **Two Chat Profiles (`Light Chat (Free / Fast)` vs. `Deeper Chat (Paid — Reasoning & Long)`):**
  - Choose zero-cost/fast banter models or switch to deep-reasoning models with expanded **`context_depth`** (`12K` / `36K` / `64K`) and per-profile model overrides that automatically translate between Direct API IDs and OpenRouter slugs.
- **Next-Gen High-Resolution Image & Pixel-Anchored Editing Pipeline:**
  - Configurable primary/draft image engines defaulting to OpenAI **`gpt-image-2.6-sunburst`** (flagship) & **`gpt-image-2.6-flare`** (fast drafts), with **`chatgpt-image-latest`**, Google **`gemini-3-pro-image`** / **`gemini-3.1-flash-image`**, **`openrouter:openai/gpt-5.4-image-2`**, and FLUX fallbacks.
  - Supports **Single Vision Optimizer** (default), **Direct to Image Engine**, and **2-AI Prompt Duo** modes; **pixel-anchored follow-up edits** (`image[]` multi-ref); 300-DPI social/wallpaper/print presets; and **`🔍 View Full Size · 💾 Download / Save As… · 📂 Show in Folder · 🗑 Delete`**.
- **Live Voice Mode (`|||✨`), Dictation (`🎤`) & Optional 3D Audio-Reactive Voice Avatar:**
  - Supports **Deepgram Flux** (89 English voices), **Cartesia Sonic**, **ElevenLabs**, **OpenAI/Gemini TTS**, live mic boost (`50–300%`) & green level meter, and an optional **Off / Windowed / Full Screen** 3D geometric **Voice Avatar** animated via live FFT audio telemetry.
- **Live Weather Radar Maps, Native Windows Spellcheck, Soft Tangents & Humor Calibration:**
  - Inline RainViewer (`z=7`) + CartoDB Dark Matter radar maps with 7-day Open-Meteo forecasts, zero-dependency Windows spellcheck (`en-AU`), natural conversational flow (`No Humor` → `High Humor`), and `$0.00` free-agent local memory recall.
- **16-Worker Parallel Council, Live Turn Control (`■ Stop`, `Steer / Queue ▾`) & 3-Tier Web Search:**
  - Dispatches active AIs in parallel with width-balanced status chips (`Responded` / `Cutoff` / `Limited`), live turn interruption (`Esc`) or mid-turn **`Steer / Queue ▾`**, and 1/3/5-angle sharded web search (`/search`, `/msearch`, `/deepsearch`).
- **Universal Bidirectional External Agent Bridge (MCP & Local CLIs):**
  - In **`Settings → 🔗 External Agent Bridge (MCP)`**, toggle **Foreman Mode** (external app drives Fairybread over MCP) or **Council Member Mode** (local CLI joins Fairybread's Council) across **ChatGPT Desktop / Codex CLI**, **Google Antigravity**, **Grok**, and **Claude Desktop / Claude Code CLI**, with automatic CLI path detection and **🔄 Re-scan CLIs**.
- **Exhaustive Multi-Folder Email Connector & Completion Notifications:**
  - Zero-truncation IMAP scanning across all mailbox folders (`[Gmail]/All Mail`, `INBOX`, `Archive`, `Sent`) plus Windows toast and email completion alerts.
- **Durable SQLite FTS5 + Vector Shared Memory, Living Memory Summary, Drive Mover & AES-256 Backups:**
  - Hybrid FTS5 + 128-d cosine search, editable **Memory summary** (`Overview`, `How You Like to Work`, `Software & Creative Projects`), `100 MB` → `Unlimited` storage sliders, one-click **`🚚 Move Fairybread Data Here`**, and **AES-256-GCM password-locked ZIP backups** (`PBKDF2-HMAC-SHA256`, 600,000 iterations).
- **1-Click `Update only` Hot-Reboot Installer & Verification:**
  - 64-bit Windows installer defaulting to **Update only** (preserves settings/memory cleanly), backed by Ed25519 + SHA-256 verification (`SHA256SUMS.txt.sig` & [`verify.html`](https://fairybread.me/verify.html)).
