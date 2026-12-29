# Fairybread (v1.0.0.b) — User Guide & Setup Handbook

**Created by Brett Martin Moore (`bm069au@gmail.com`)** · Official site: [fairybread.me](https://fairybread.me) · **Live IRC Support:** [**`#Fairybread` on Rizon IRC**](https://qchat.rizon.net/?channels=Fairybread) (`irc.rizon.net:+6697`)

> Topics are ordered from initial setup through everyday use and advanced troubleshooting. Click any topic in the left sidebar or use **Type to search…** above it to jump straight to what you need.

---

<a name="setup"></a>
## 1. Quick Setup (Start Simple — Zero Overwhelm)

Fairybread is a **multi-AI desktop workspace** for Windows where different AI models work side by side in one window — **no Fairybread subscription**, **Bring Your Own Key (BYOK)**, and **100% local privacy & memory** (`%LOCALAPPDATA%\Fairybread\`, DPAPI-encrypted keys).

### Recommended Path — Direct API Keys (Best Quality & Value)
Open **Settings → AI Providers & API Keys** and paste 1–2 keys:
- **Google Gemini** ([aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey)) — Strong general, coding, vision, image gen, and audio.
- **OpenAI** ([platform.openai.com/api-keys](https://platform.openai.com/api-keys)) — ChatGPT/GPT family, flagship `gpt-image-2.6-sunburst` graphics, Whisper STT, neural TTS.
- **DeepSeek** ([platform.deepseek.com/api_keys](https://platform.deepseek.com/api_keys)) — Low-cost frontier reasoning and coding.
- **Anthropic (Claude)** ([console.anthropic.com/settings/keys](https://console.anthropic.com/settings/keys)) — Nuanced writing and code review (`claude-sonnet-5-6`, `claude-opus-5-6`, `claude-haiku-5-5`, live model fetch via `x-api-key`; *note: strict anti-roleplay guardrails*).
- **xAI (Grok)** ([console.x.ai](https://console.x.ai)) — Direct **Grok 4.7 / 4.6 / 4.3** reasoning plus native **1-Step Grok Voice 3.0 Realtime** speech-to-speech (`Nova` / `Ara`, `Rex`, `Sal`, `Eve`, `Leo`) with full desktop tool access and peer-AI handoff.
- **Single-Account Alternative:** **OpenRouter** ([openrouter.ai/settings/keys](https://openrouter.ai/settings/keys)) lets you manage one prepaid balance across 300+ models.
- **Free Test Path (`$0`):** Free **Gemini** + **Groq** ([console.groq.com/keys](https://console.groq.com/keys)) for fast smoke-testing, or **Ollama** ([ollama.com/download](https://ollama.com/download)) for 100% offline local AI. *(Honest note: free cloud tiers hit tight per-minute rate limits and cannot showcase flagship graphics or heavy reasoning.)*

### Out-of-the-Box Quality-First Defaults
Fairybread ships tuned for **maximum capability first** — no intimidating knob wall on day one:
- **Everyday Solo Chat:** Flagship (`MAX`) tier by default.
- **Voice Mode:** Top-tier **heavy** model quality (thinking ticks 5–6).
- **Picture Studio:** Highest fidelity (`quality="high"`).
- **First-Time Tips:** Gentle dismissable instruction popups appear once when you enter Solo, Squad, Picture Studio, or Voice Mode. Click **Reset First-Time Tips** in the footer below to re-enable them anytime.

---

<a name="solo-mode"></a>
## 2. Solo AI Mode, Dual-Gear & 5-Tier Color Scale

When **1 AI** is selected, Fairybread bypasses all multi-AI deliberation, critics, and consensus banners — talking straight to that single AI at **1× token cost**, with full access to your local tools, web search, memory, and standing rules.

### 5-Tier Color Scale (Always Paired With Text Badges)
The left accent stripe on the Composer AI pill and in **Settings → Profiles & Squads** shows your active tier at a glance:

| Tier | Color | Badge | Purpose |
| :--- | :--- | :--- | :--- |
| **Flagship (Default)** | Deep Crimson (`#dc3545`) | `MAX` | Best performance for everyday chat, voice, and showcasing Fairybread. |
| **Dual-Gear High** | Coral Red (`#f07167`) | `HIGH` | Flagship planner/reviewer paired with a fast executor for coding & tool loops. |
| **Dual-Gear Med** | Royal Blue (`#2b6cb0`) | `MED` | High-speed frontier planner paired with a fast executor for lower token burn. |
| **Balanced** | Clean Green (`#2ea043`) | `BAL` | Faster everyday responses and multimodal tasks. |
| **Economy** | Muted Off-Yellow (`#cbb24c`) | `ECO` | Lowest cost for quick questions, drafts, and high-volume chats. |

### Dual-Gear Coding Pairings
On supported providers, Dual-Gear automatically keeps the heavy flagship model for planning, final answers, and patches while routing mechanical tool-read/supervisor hops to the fast executor:
- **Google Gemini (6-Tick Ladder: `3.5-flash-lite` → `3.8-flash` → `4-hydrogen` → `gemini-helium` → `4-neon` → `4-carbon`):**
  - **Dual-Gear High:** `gemini-4-carbon` + `gemini-helium`
  - **Dual-Gear Med:** `gemini-4-neon` + `gemini-helium`
- **OpenAI:**
  - **Dual-Gear High:** `gpt-6.3-astra` + `gpt-6-luna`
  - **Dual-Gear Med:** `gpt-6.2-sol` + `gpt-6-luna`

### Clone-on-Edit Custom Profiles
Built-in presets are **Locked** so you can never accidentally break your defaults. Inside **Settings → Profiles & Squads**, click **Clone…** on any preset tier to create an editable unlocked custom profile saved in your profile list.

---

<a name="squad-mode"></a>
## 3. Multi-AI Squads & Deliberation

Click the AI pill on the composer toolbar to pick dynamic **2-AI**, **3-AI**, or **All Configured AIs** squads — or customize your own in **Settings → Profiles & Squads**:
- **Round 1 (Parallel Independent Answers):** Every active AI answers independently with optional on-demand tool reads.
- **Smart Round-1 Agreement Gate:** Fast check that skips Round 2 on simple agreement to save latency.
- **Round 2 (Adversarial Peer Deliberation):** Models critique each other's drafts against verified disk evidence.
- **Synthesis & Answer Critic Gate:** One flagship model combines the strongest points and verifies accuracy.
- **Live Parallel Operations Bar:** While a turn runs, type live steering instructions (**`Steer ▾`**), queue follow-ups, or launch **`⚡ Parallel`** queries. The segmented progress bar tracks every active AI live.

![Fairybread Window — Active Processing State with Live Parallel Operations Bar, Segmented Multi-Color Progress & Context-Aware Steer / Parallel Controls](theme_assets/window_active_parallel_guide.png)

![Handling 8–15 Working AIs Cleanly — Segmented Multi-Color Progress Bar & Popover Pill Specification](theme_assets/parallel_8ai_options_guide.png)

---

<a name="voice-mode"></a>
## 4. Voice Mode, Direct Grok Voice 3.0 Realtime, Prosody & 3D Avatar

Voice in Fairybread defaults to **heavy (ticks 5–6)** model quality and pairs fastest with **Solo AI** (~0.5–1.5s conversational response).
- **Direct 1-Step xAI Grok Voice 3.0 Realtime (`Voice Modes → Start Grok Voice 3.0 Realtime` or `Engine: xAI Grok`):** True speech-to-speech WebSocket conversation (`Nova` / `Ara` companion default) backed by Fairybread's native C++ WASAPI Echo Barge-In Filter (`fairybread_audio_aec.dll`), instant spoken `"Stop"` / `"Hold on"` reflex, live `$0.08/min` spend metering, live voice-driven settings tuning, `Ctrl+V` / `↑` text & image injection, and full **Peer-AI Handoff** (ask Nova to consult Claude 5.6, OpenAI, Gemini, or DeepSeek with full file/command/tool execution).
- **Natural Human Prosody & Vocal Tag Translator (`🔊 Engine ▾ → 🎭 Delivery & Prosody`):** Switch between **Natural Human Range** (default), **Subtle / Calm**, and **Off / Neutral**. Expressive cues (`[sigh]`, `[laugh]`, `[chuckle]`, `[pause]`, `[whisper]`) are automatically translated into each speech engine's native format so non-tag engines never read bracket tags aloud.
- **Dictate (`🎤`):** Click once and speak; click again to transcribe directly into the composer.
- **Live Voice Mode (`|||✨`):** Hands-free full-duplex conversation across any Thinking AI with barge-in and anti-cutoff noise/filler filtering (`60+` sounds + custom ignored words).
- **11 Text-to-Speech & Speech-to-Speech Engines (`Settings → Voice Mode`):**
  - *Included with chat keys:* **Auto** (recommended), **xAI Grok Voice 3.0 Realtime & TTS**, **OpenAI Neural (`gpt-4o-mini-tts`)**, **Gemini Neural**, **Groq Orpheus**, **Mistral Voxtral**, **DeepSeek Neural**, **OpenRouter Audio**.
  - *Dedicated voice keys:* **Deepgram Flux / Aura-2** (`$200` starter credit), **Cartesia Sonic-3** (~50ms streaming), **ElevenLabs** (studio realism & voice cloning).
  - *Offline:* **Windows System SAPI 5** (`$0`).
- **Speech-to-Text Chain:** Groq Whisper → OpenAI Whisper → Gemini Multimodal Audio → Mistral Voxtral → OpenRouter Audio.
- **Warning:** Anthropic (Claude) has strict anti-roleplay rules; use OpenAI, Gemini, Mistral, DeepSeek, Grok, Qwen, or Ollama for character-driven Voice Cast sessions.

---

<a name="picture-studio"></a>
## 5. Picture Studio & 300-DPI Graphics

- **Default Engines:** OpenAI **`gpt-image-2.6-sunburst`** (primary) + **`gpt-image-2.6-flare`** (draft), or Google **`gemini-3-pro-image`** / **`gemini-3.1-flash-image`**.
- **Default Quality & Size:** Always **`quality="high"`** (`1024×1024` unless specified). Ask for `"fast"` or `"draft"` for rapid concepts.
- **Pixel-Anchored Editing:** Ask *"keep the dog the same, just change the sky to a starry night"* and Fairybread edits your previous image in place.
- **Plain-English Sizes (Auto-Stamped 300 DPI for Print):**

| What You Say | Output Pixels | Target |
| :--- | :--- | :--- |
| **"YouTube banner"** | `2560 × 1440 px` | YouTube Channel Art (`16:9`) |
| **"YouTube thumbnail"** | `1280 × 720 px` | YouTube Thumbnail (`16:9`) |
| **"Facebook cover"** / **"Desktop wallpaper"** | `1920 × 1080 px` | Full HD Cover / Wallpaper |
| **"Facebook group banner"** | `1640 × 856 px` | Exact Facebook Group Banner |
| **"Phone wallpaper"** / **"Story"** / **"Reel"** | `1080 × 1920 px` | Vertical Mobile (`9:16`) |
| **"Print 8x10"** | `2400 × 3000 px` | `8 × 10 in` @ **300 DPI** |
| **"A4 print"** | `2480 × 3508 px` | `A4` @ **300 DPI** |

Click any generated image to open the full-resolution viewer (**Save As**, **Copy Image**, **Show in Folder**, **Delete**).

---

<a name="memory-palace"></a>
## 6. Memory Palace, Composer Toolbar & Email Search

![Fairybread Window — Slim 22px Decluttered Composer Toolbar When Idle (Zero Clutter, Mouseover Tooltips)](theme_assets/window_idle_toolbar_guide.png)

- **Shared Memory (`memory.db`, SQLite FTS5):** Automatically indexes conversations when **History** is ON (top-right pill). Open **`• Memory ▾`** to search facts, add standing rules, forget memories, or open your **Living Profile…**.
- **Backups & Drive Mover:** Configure storage caps, move your data directory to another drive, or export AES-256-GCM password-encrypted `.zip` backups under **Settings → Memory Palace**.
- **Composer Controls:** `+` (Attach / `Ctrl+V` paste), `{}` (Fairybread source code), `↗` (Tangent side-question), AI Pill (Solo tiers & Squads), `⚙ Options ▾` (Deliberation, Web Search Depth: Default / Moderate / Deep, Access Permissions, `/` commands).
- **Exhaustive Email Search (`Tools → Options → Email & Alerts`):** Searches 100% of matching messages (zero silent truncation) with DPAPI-encrypted App Passwords, read/drafts-only default, and desktop/email completion alerts.
- **External Agent Bridge (MCP):** Connect Antigravity, ChatGPT Desktop, Claude Desktop, or Grok in **Settings → External Apps (MCP)**.
- **Themes & System Tray:** 19 built-in themes (**`View → Theme`**) and uTorrent-style system tray controls (**`Tools → Options → General`**).

![Fairybread 4-Panel Visual Specification — Idle Toolbar vs Active Processing Toolbar, Options Popup & System Tray Settings](theme_assets/composer_and_tray_guide.png)

---

<a name="coding-failsafe"></a>
## 7. Coding, Closed-Loop Safety & Zero-Loss Parked Work Library

- **Closed-Loop Patch Engine (Squad Mode):** Stages edits inside `C:\Palace_Idle_Sandbox\staging\`, runs local `py_compile` + AST + unbound-local checks, requires independent reviewer sign-off (fail-closed — unreviewed edits are never promoted), and enforces hard circuit breakers (max 3 attempts/file, 2 review cycles, 12 calls, 480s wall clock) with a **96,000-char** unified-diff review budget.
- **Zero-Loss Parked Work Library (`parked_work_service.py`):**
  - Every coding/patch job writes an **in-flight write-ahead journal** in `%LOCALAPPDATA%\Fairybread\parked_work\` when it starts and **auto-deletes on clean success**.
  - On failure, timeout, rejection, rollback, or hard crash, the job stays **Parked** with verbatim human input, process logs, preserved unapplied patches, and a plain-English failure summary (internal Fairybread bugs are flagged **CRITICAL**).
  - **Invisible when empty:** Zero placeholder in the top bar when `0` jobs are parked. When `≥ 1` job is parked, a compact **`⚠ N Parked`** alert pill appears beside **History** and **• Memory ▾** (red border for critical Fairybread bugs, amber otherwise).
  - **Two-step disclosure:** Clicking the pill (or asking *"what's parked?"*) opens the **Summary View** first; **Full Record View** loads only on demand. New tabs receive only a tiny 1-line awareness flag — external app code is never auto-loaded.
- **Universal Failsafe Standby:** Automatically fails over background stages when a provider hits 401/402/429 or outages, checks for recovery, and restores the primary provider when healthy.
- **Experimental Mode (`Tools → Experimental Mode`):** Autonomous peer-to-peer rounds with Shared Experimental Memory, Agent Mail, and hard duration/token/spend caps.

---

<a name="troubleshooting"></a>
## 8. Status Chips, Troubleshooting & Live Support

### Bottom Status Bar Chips
| Chip | Meaning | What To Do |
| :--- | :--- | :--- |
| **`Ready`** / **`Responded`** | Connected and healthy | Nothing needed |
| **`Working`** | Thinking / generating | Wait or click **`■ Stop`** (`Esc`) |
| **Amber `Limited`** | Rate limit (`429`) or prompt size cap (`413`) | Wait ~30–60s or switch to a higher tier/provider |
| **Amber `No Plan`** | Valid key, billing/API plan not active (`402`) | Enable pay-as-you-go / top up prepaid credits |
| **Red `Auth Err`** | Key rejected (`401`/`403`) | Re-paste a valid key in **Settings → AI Providers** |
| **Red `Bad Model`** | Retired or unknown model ID (`404`) | Pick a suggested model in **Settings** |
| **Red `Failed`** | Network timeout or unexpected error | Hover chip for details / check connection |

### Live Support & Bug Reports
- **Live IRC Support:** **`#Fairybread` on Rizon IRC** (`irc.rizon.net:+6697`) — [One-Click Webchat](https://qchat.rizon.net/?channels=Fairybread) (`Help → Live IRC Support`)
- **GitHub Issues:** [github.com/bm069au/fairybread/issues](https://github.com/bm069au/fairybread/issues)
- **Official Website:** [fairybread.me](https://fairybread.me)
- **Direct Email:** [`bm069au@gmail.com`](mailto:bm069au@gmail.com?subject=Fairybread%20Bug%20Report%20or%20Idea)
- **Security Warning:** Never include API keys, email passwords, or private credentials in bug reports, screenshots, or GitHub Issues.
