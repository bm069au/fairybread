# Fairybread Public Changelog

All notable changes to **Fairybread** are documented in this file.  
Download official signed builds from **[GitHub Releases](https://github.com/bm069au/fairybread/releases)** and verify checksums at **[fairybread.me/verify.html](https://fairybread.me/verify.html)**.

---

## [v0.96p](https://github.com/bm069au/fairybread/releases/tag/v0.96p) — 2026-12-14
### Added
- **OpenAI GPT-6.3 Astra (`gpt-6.3-astra`)**: Added across the OpenAI catalog, OpenRouter model map, Tier 6 Flagship (`Rocket Scientist`) slot, Spend Ledger (`$8.00 / $40.00` per 1M tokens), and updated built-in Profiles & Squads (`GPT-6.0–6.3`, `2-AI Squad`, `3-AI Squad`).
- **Native Options Tree Overhaul**: Replaced the old flat ASCII sidebar with a real native `QTreeWidget` featuring custom-drawn mIRC-style `[+]`/`[-]` expand boxes, crisp 1px LibreOffice-style connector lines, compact 23px row density, collapsed-by-default categories, and a true LibreOffice Dark Charcoal palette.
- **On-Demand Read-Only Code Inspection (Voice & Text Mode)**: Ask Fairybread in natural language to inspect or self-analyse its own source code in either Voice Mode or Normal Text Mode without needing `{}` toggled ON and with zero prompt bloat on casual turns (self-patching stays strictly gated behind `{}` ON).
- **Editable Vocal Stop / Interrupt Speaking Phrases**: New editable phrase list under *Voice Mode → Voice Filters & Commands* (`"stop"`, `"stop talking"`, `"quiet"`, `"shut up"`, `"hold on"`, `"enough"`, `"got it"`) that immediately silences TTS without sending a message to the AI.
- **Gemini TTS 2-Sentence Pipelining**: Added sentence-pipelined Gemini TTS inside `StreamingSpeechQueue` (with 24 kHz speaker resampling) while keeping true PCM streaming engines (`openai`, `deepgram`, `cartesia`, `elevenlabs`) first in `auto` mode.
- **Attachments in Voice Mode**: Removed the old Talk Mode attachment block — screenshots and files pasted/dropped during Voice Mode now route directly through the active Vision AI without leaving Voice Mode.

### Fixed
- **Voice Provider Routing & Quality-First `auto` Order**: Fixed `voice_cast_slots[0]['provider'] == 'auto'` shadowing a concrete `voice_llm_provider` (`openai`), moved `auto` Talk Mode order to quality-first (`OpenAI → Gemini → DeepSeek → Groq`), scoped `voice_model_override` to the active provider (preventing `Groq · GPT-6.2 Sol` mismatches), and synced generic provider speaker labels.
- **Clean 2-Pill 3D Avatar Header**: Left pill shows the single active AI model (`🧠 OpenAI · GPT-6.3 Astra ▾`); right pill shows the clearly labelled Speech Engine (`🔊 Speech: Gemini ▾`), preventing overflow of ⚙️ Settings & 📌 Pin.
- **Duplicate Voice Menus & False `⚠ Needs AI` Badges**: Removed the duplicate `Single-AI Profiles` list from the top `Voice Modes` menu, enforced hands-free accessibility suppression of the 3D Avatar Stage in `Speak & Auto-Send` / `Dictate to Box`, and fixed profile readiness checks using `CredentialStore`.
- **Whisper Phantom Hallucination Filter & Turn-Drop Guard**: Widened short-noise hallucination filtering to `3.20s` (blocking lone `"Thanks."`, `"All right."`, and `"I"` on quiet mic clicks) and moved `_voice_turn_seq` superseding to *after* STT confirms real non-filler speech.
- **Persona & Safe-Bool Polish**: Dropped confusing `(ChatGPT Style)` label from the generic `"default"` voice persona, hid the global `"Active for Solo Voice"` override button, and fixed `multi_ai_voice_enabled` safe-bool coercion.

---

## [v0.96o](https://github.com/bm069au/fairybread/releases/tag/v0.96o) — 2026-12-14
### Added
- **Google Gemini Transcribe 1 (`gemini-transcribe-1`)**: Upgraded Gemini STT with user-approved custom vocabulary (up to 1,000 terms) and added dropped/attached audio file transcription (`.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.aac`, `.webm`, `.wma` up to 8 hours / 512 MB) with a **SHA-256 `$0.00` disk transcript cache**.
- **Opt-In Gemini Transcribe Live 1 (`gemini-transcribe-live-1`)**: Added WebSocket streaming STT toggle under *Voice Mode → Audio & Microphone* with explicit 16 kHz mono PCM resampling, TTS echo gating, 45s idle auto-close, and automatic clip fallback.
- **Spend Ledger STT Rates**: Added exact per-minute pricing for `gemini:gemini-transcribe-1` (`$0.00233/min`) and `gemini:gemini-transcribe-live-1` (`$0.005/min`).

### Fixed
- **Composer Restore-on-Error Hardening**: Prevented internal `ATTACHED FILE EXCERPTS` / `[ATTACHED_FILE_META ...]` blocks from leaking into the send box on failed sends, and preserved active user text across all 5 restore sites.

---

## [v0.96n](https://github.com/bm069au/fairybread/releases/tag/v0.96n) — 2026-12-13
### Added
- **ChatGPT-Grade Flagship-First Image Studio**: Defaults to `1×` high-res `gpt-image-2.6-sunburst` (`1024×1024`), adds **Google Nano Banana 3 Pro (`gemini-3-pro-image`)** and **Nano Banana 3.1 Flash (`gemini-3.1-flash-image`)**, natural-language inline engine switching with `fresh="true"`, live `"🎨 Drawing your image using: <Engine>…"` status, and directional text-placement protection.
- **Natural-Language Self-Mod AI Intent Router (`{}`)**: AI JSON classifier (`chat` | `inspect` | `propose` | `patch`) gated strictly behind `{}` ON, running before drawing classification.
- **On-Demand Settings Tools (Zero Regex)**: Added `[TOOL: inspect_settings]` and JSON `[TOOL: set_setting {"key": "...", "value": "..."}]` with strict allowlist, primary/draft engine separation, and strict boolean validation.
- **Live `/` Slash-Command Autocomplete**: Typing `/` in the composer opens a filterable command popup.

---

## [v0.96m](https://github.com/bm069au/fairybread/releases/tag/v0.96m) — 2026-12-13
### Added
- **Clean 3+3 Default Profiles & Squads** with `∞ Unlimited` Memory Depth and `PROFILES_SCHEMA_VERSION = 2` migration.
- **Profile Role/Persona + Voice-Only `Customize` Override** wired live into Voice Mode activation.
- **Settings Tree Reorganization**, **Spend Ledger…** quick button, and **Help → Slash Commands & Voice Commands…** reference dialog.

### Fixed
- Fixed Gemini TTS `"Read aloud naturally:"` prompt leak, `"All right."` phantom STT filter, stuck Stop button in `stop_all_voice_modes`, missing `import os` in `orchestrator.py`, bounded 90s/180s tool-hop timeouts, and repetition-loop output sanitization.

---

## [v0.96l](https://github.com/bm069au/fairybread/releases/tag/v0.96l) — 2026-12-12
- Added **Agent Skills (`SKILL.md`)** loader and **Skills, Plugins & Integrations** sidebar view.
- Added Tick 4+ quality-first model defaults, per-profile Heartbeat, email password visibility toggle, and 5-round Single-AI speed & deadlock hardening.

## [v0.96k](https://github.com/bm069au/fairybread/releases/tag/v0.96k) — 2026-12-11
- Added Gemini 4 `cacheControl` & differential cache cost tracking, VAD onset/noise-floor calibration fixes, natural AI voice/style self-control, and Options UI polish.

## [v0.96j](https://github.com/bm069au/fairybread/releases/tag/v0.96j) — 2026-12-11
- Added Living Companion natural-language layer, streaming voice speedup & stability improvements, adaptive deliberation rounds, Beta-Free EULA, and 5-round cross-module bug hardening.

## [v0.96i](https://github.com/bm069au/fairybread/releases/tag/v0.96i) — 2026-12-10
- Voice Mode auto-send & mutual-exclusivity fixes and live mode-switch hardening.

## [v0.96h](https://github.com/bm069au/fairybread/releases/tag/v0.96h) — 2026-12-10
- Linear 10-section Options redesign, 4-step resumable Guided Setup Wizard, Single-AI defaults, and autonomous patch-pipeline fixes.

## [v0.96g](https://github.com/bm069au/fairybread/releases/tag/v0.96g) — 2026-12-09
- 5-layer anti-hallucination code-audit gate, LAN Ollama support, backup restore progress & version-mismatch reporting, and OpenRouter catalog hardening.

## [v0.96f](https://github.com/bm069au/fairybread/releases/tag/v0.96f) — 2026-12-07
- Mandatory 2-AI patch consensus gate, anti-hallucination verdict ledger, hot-reboot deadlock fix, unlimited streamed attachments & 1× OCR caching in Memory Palace.

## [v0.96e](https://github.com/bm069au/fairybread/releases/tag/v0.96e) — 2026-12-07
- Unified 1-AI fast turn router, 3-path Vision & Vision-Relay Smart Routing, partitioned FTS5 Memory Palace `media_assets`, Vision Framing QC, optional Always-on-Top Voice Avatar pin.

## [v0.96d](https://github.com/bm069au/fairybread/releases/tag/v0.96d) — 2026-12-06
- Parallel multi-tab execution, status-grouped `Alt+Drag` sidebar, Automations scheduler, Outbound & Async Inbound MCP bridge, slim No-History banner.

## [v0.96c](https://github.com/bm069au/fairybread/releases/tag/v0.96c) — 2026-12-03
- 3-step LLM reconnect/step-down recovery, automatic free/limited account profiler, cancel-aware graphics retries, Queue/Steer chat badges.

## [v0.96b](https://github.com/bm069au/fairybread/releases/tag/v0.96b) — 2026-12-03
- Gemini 3.5/4 migration, auto 404 fallback, hardened drawing failover, and BYO-API/local-AI web portal refresh.
