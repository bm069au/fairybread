# Fairybread Public Changelog

All notable changes to **Fairybread** are documented in this file.  
Download official signed builds from **[GitHub Releases](https://github.com/bm069au/fairybread/releases)** and verify checksums at **[fairybread.me/verify.html](https://fairybread.me/verify.html)**.

---

## [v1.0.0.b] — 2026-12-29 (Pure Keys-Only Vault Export, Unified Credential Store & Self-Patcher Gate Refinements)
### Fixed
- **Pure "Keys Only" Encrypted Backup Export & Restore (`backup_service.py`, `palace_gui.py`, `test_backup_credential_isolation.py`)**:
  - Decoupled `include_credentials` from `include_settings` so **`🔑 Keys Only…`** exports strictly `manifest.json` and `vault/credentials.vault.enc` (`Fairybread_Keys_Only_Backup_<timestamp>.zip`, ~2 KB) — eliminating bundled theme JSON files (`appdata/themes/*`), unencrypted plaintext `config/palace_config.json`, and redundant `config_snapshot` payloads inside the key vault.
  - Updated `inspect_backup_zip` and `restore_full_backup_zip` to unlock and restore pure keys-only archives cleanly without requiring, creating, or overwriting `palace_config.json` or themes.
- **Unified Canonical Credential Store Path & Non-Destructive Legacy Key Merge (`credential_store.py`)**:
  - Unified `CredentialStore` onto `%LOCALAPPDATA%\Fairybread\credentials.json` (matching `backup_service.py`) and automatically merges any missing provider keys from legacy `%LOCALAPPDATA%\Palace\credentials.json` so newer keys (`anthropic`, `xai`, IRC/service connectors) are never left behind during backups or restores.
- **Ouroboros Security Gate Module Scoping, Multi-Hop Parked-Job Cleanup & Batch Consensus Context (`palace_ouroboros.py`, `orchestrator.py`, `palace_gui.py`, `parked_work_service.py`)**:
  - Scoped DPAPI/vault symbol checks in `palace_ouroboros.py` so `credential_store.py` and `backup_service.py` can be self-patched legitimately while keeping `dpapi_decrypt` / `VAULT_CREDENTIALS_PATH` strictly blocked in all other modules and `eval(` / `exec(` / `__import__(` blocked everywhere.
  - Linked `parked_job_id` → `retry_of_job_id` across automatic post-reboot continuations (with full `retry_of` ancestor-chain cleanup in `complete_job`) so completed multi-pass self-patches clear their parent Parked Job automatically, and passed confirmed sibling filenames to 2nd-AI peer reviewers in multi-file atomic batches.

---

## [v1.0.0.a] — 2026-12-28 (4-Part `v1.0.0.x` Series — Direct Grok Voice 3.0 Realtime, Natural Prosody & Full Agentic Voice Handoff)
### Added
- **Direct 1-Step xAI Grok Voice 3.0 Realtime (`wss://api.x.ai/v1/realtime`) + Native C++ WASAPI Echo Cancellation (`xai_realtime_voice.py`, `audio_aec_native/fairybread_audio_aec.cpp`, `fairybread_audio_aec.dll`, `palace_gui.py`)**:
  - Dedicated 1-step full-duplex WebSocket speech-to-speech engine (`grok-voice-3.0`) with raw 24 kHz PCM hardware playback (`MAX_INFLIGHT = 16` / `1.36s` zero-underrun buffer headroom), native `session.audio.output.speed` control (`xai_speech_speed = 1.0x`), default **`Nova`** (`Ara`) companion identity, and instant spoken `"Stop"` / `"Hold on"` / `"Wait"` reflex (`is_spoken_stop_command()`).
  - Bundled native C++ WASAPI Loopback + Residual Echo Barge-In Filter (`fairybread_audio_aec.dll`) comparing post-OS-AEC `mic_pct` (`75–4800 Hz` voiced/sibilant band) against `residual_bleed_ema` with a `90ms` confirmation gate and `260ms` pre-roll so you can interrupt mid-sentence without speaker bleed self-triggering.
- **Natural Human Prosody & 11-Engine Vocal Tag Translator (`voice_service.py`, `voice_companion.py`, `xai_realtime_voice.py`, `palace_gui.py`)**:
  - Added 3 selectable **Delivery & Prosody** modes (**Natural Human Range** default, **Subtle / Calm**, and **Off / Neutral**) in both `Settings → Audio & Microphone` and the quick `🔊 Engine ▾ → 🎭 Delivery & Prosody` menu, grounded in natural breathing rhythm, anti-breathiness guardrails, and genuine conversational wit.
  - Built `translate_expressive_cues_for_engine()` and `strip_expressive_vocal_tags()` across all 11 speech paths — passing native vocal cues (`[sigh]`, `[laugh]`, `[chuckle]`, `[pause]`, `[whisper]`, `[inhale]`) directly to xAI Grok Voice & REST TTS, translating to Cartesia Sonic-3 `[laughter]`/`[sigh]`, converting to clean punctuation/ellipses for ElevenLabs, OpenAI `gpt-4o-mini-tts`, Gemini Neural, Mistral Voxtral & Deepgram Flux, and stripping tags cleanly for Groq Orpheus, DeepSeek & Windows SAPI 5 so no engine ever reads `[sigh]` aloud literally.
- **Full Agentic Peer-AI Voice Handoff, Live Voice Settings Self-Editing & Chat-to-Voice Bridge (`xai_realtime_voice.py`, `palace_gui.py`)**:
  - Added `ask_other_fairybread_ais` routed through Fairybread's full `PalaceOrchestrator` so Nova/Grok can hand off coding, research, or second-opinion tasks mid-conversation to Claude 5.6, OpenAI, Gemini, or DeepSeek with full `[FILE_WRITE]`, `[RUN_CMD]`, and `[TOOL: ...]` execution and an inline `🤝 Peer Handoff` chat card.
  - Added `get_fairybread_settings`, `update_fairybread_voice_and_settings`, and `inspect_fairybread_architecture` so voice agents can inspect and adjust sensitivity, speed, voice character, and settings live on request, plus seamless `Ctrl+V` link/image/text paste and submit-arrow (`↑`) injection into active Realtime Voice sessions.
- **Always-Active Full Tool Card, JS/SPA & YouTube Web Fetch, and Python + Native C++/MinGW/MSVC Auto-Tool Builder (`orchestrator.py`, `tool_registry.py`, `builtin_playbooks.py`)**:
  - Every live turn across every AI (Claude, Grok, Gemini, OpenAI, DeepSeek, Ollama) now receives the full live `ToolRegistry` card and quarantined GitHub/local Python + native C++ (`cl.exe` / `g++`) tool-builder awareness up front.
  - Upgraded `web_fetch` with Chromium headers, `1.5 MB` read window, OpenGraph/JSON-LD/`ytInitialData` extraction, and headless Edge/Chrome `--dump-dom` fallback for JavaScript-rendered pages and YouTube channels.
- **4-Part `v1.0.0.a` (`1.0.0.1`) Version Convention & Start Menu Disaster-Recovery Shortcuts (`palace_config.py`, `palace_release_sync.py`, `fairybread_setup.iss`)**:
  - Adopted 4-part `1.0.0.a` (`Windows/MSIX 1.0.0.1`) versioning for granular release headroom and added dedicated Windows Start Menu rescue shortcuts (`--reset-window`, `--restore-default-theme`, `--restore-default-settings`) that recover UI geometry or settings while keeping DPAPI API keys and Memory Palace untouched.

### Fixed
- **Live `$0.08/min` Realtime Voice Spend Ticker & Clean 3D Avatar Stage Pills (`cost_service.py`, `palace_config.py`, `xai_realtime_voice.py`, `palace_gui.py`)**:
  - Added exact `$0.08/min` (`xai:grok-voice-3.0`) active session metering every 2 seconds without double-counting `output_audio_seconds`, added `grok-4.7`/`4.6`/`4.5`/`4.3` and `claude-sonnet-5-6`/`claude-opus-5-6` pricing tables, and cleaned up duplicate 3D Voice Avatar Stage header pills (`🧠 𝕏 Grok · Voice 3.0 Realtime ▾` & `🔊 Nova (Ara) · Warm & Inquisitive`).
- **Spacious `1480×908` Default Window Geometry, `WM_CLOSE` Save & User-Folder Atlas Guard (`palace_gui.py`, `workspace_tools.py`)**:
  - Expanded default first-launch geometry to `1480×908` (clamped cleanly to screen work area), saved maximized/normal geometry reliably across titlebar close, `File → Quit`, tray exit, and hot-reboots, and blocked `ARCHITECTURE_MAP.md` generation inside non-repo user folders (`Desktop`, `Documents`, `Downloads`).

---

## [v1.0] — 2026-12-26 (Official Version 1.0 Release)
### Added
- **Official `v1.0` Offline Ed25519 Licensing & 14-Day Full Evaluation Trial (`license_service.py`, `palace_gui.py`, `test_license_service.py`)**:
  - Replaced Beta exemption with full `v1.0` 14-day evaluation trial tracking (`first_seen_date` + active days), clickable **`🔑 Unlicensed copy`** bottom status-bar indicator, startup & 24-hour reminder dialog with inline key/file activation, and 14-day workspace lockout that preserves all local conversations and Memory Palace data while allowing instant offline unlock upon entering a valid `FB1-` key.
  - Supports stacked offline Ed25519 keyring entitlements for Core `v1.x` (`FB1-`) and future add-on modules (`FBM1-`, e.g. Movie Maker) plus signed revocation lists (`docs/feed/revoked_keys.json`).
- **NativeGate Architect Decomposition & Post-Reboot Verification Completion (`orchestrator.py`)**:
  - Added automatic `NATIVE GATE ARCHITECT DIRECTIVE` class-method ordering guidance on AST method-resolution rejections and clean completion of verified post-reboot continuation turns (eliminating false post-reboot parked jobs).
- **`fairybread.me` Official `v1.0` Release & Direct Licensing Launch (`docs/index.html`, `docs/terms.html`, `README.md`)**:
  - Updated public website, Schema.org `SoftwareApplication` metadata, and EULA terms for official `v1.0` release and direct license ordering.

### Fixed
- **Native Windows 11 `ToastGeneric` Notifications & Registered `Fairybread` AUMID (`palace_gui.py`, `fairybread_setup.iss`)**:
  - Registered `HKCU\Software\Classes\AppUserModelId\Fairybread` (`DisplayName = "Fairybread"`, `IconUri = fairybread_icon.ico`) and switched Windows desktop notifications to native WinRT `ToastGeneric` XML — eliminating the legacy Win32 `Shell_NotifyIcon` blue `(i)` badge and raw internal AUMID string.
- **Invisible Default Attachment Fallback Prompts (`palace_gui.py`)**:
  - Pasting or sending an image/file without typed text now displays only the user's screenshot/attachment in the chat view while keeping the internal OCR/analysis fallback prompt invisible.

---

## [v0.991] — 2026-12-25 (Pre-1.0 Release Candidate)
### Added
- **Unsupervised Post-Reboot Task Continuation (`palace_gui.py`, `palace_ouroboros.py`, `orchestrator.py`)**: Unified foreground, background, Single-AI, and Multi-AI Squad continuation after hot-reboots with durable `peek_post_reboot_task()` / `acknowledge_post_reboot_task()` delivery, execution-setting preservation, lossless reboot history handoff, and removal of the legacy 3-reboot chain cap.
- **Single-AI Exact-Diff Self-Review & 2-AI Squad Mutual Cross-Review (`patch_review_policy.py`, `orchestrator.py`)**: Added strict exact-diff review for Single-AI mode and unanimous `Multi-AI Mutual Cross-Review` for 2-AI squads (eliminating 2-AI coder/reviewer deadlocks), plus clearer peer-rejection consensus hold wording.
- **Built-In Domain Playbooks & Compact On-Demand Tool Directory (`builtin_playbooks.py`, `tool_registry.py`, `prompt_deduplication.py`, `orchestrator.py`)**: Registered 7 first-class built-in playbooks (`repo_workflow`, `email_workflow`, `jellyfin_media`, `service_and_mcp`, `voice_tuning`, `media_generation`, `release_validation`) surfaced in `ToolRegistry.list_specs()` with 1-line prompt awareness (`format_directory_for_prompt()`) and on-demand full tag instructions (`get_tool_instructions()`).
- **Lossless Prompt & Source-Evidence Deduplication (`prompt_deduplication.py`, `orchestrator.py`)**: Deduplicates repeated `[USER PROFILE SUMMARY]` blocks without dropping lines from unrelated memory records, and merges overlapping or adjacent same-file source evidence windows (e.g. `84–120` + `85–121` → `84–121`) while preserving stable prompt prefixes for provider caching.
- **Source-First External Tool Discovery, Quarantine Builder & HMAC-Verified Runtime (`external_tool_discovery.py`, `github_tool_source.py`, `quarantined_tool_builder.py`, `verified_tool_service.py`, `verified_tool_runtime.py`, `tool_registry.py`)**: Immutable GitHub source discovery, isolated static candidate construction & contract validation, dedicated owner-ACL 32-byte app-local HMAC key store (fail-closed on missing/tampered keys or records), and assignment-bound `verified_tool` execution via `ToolRegistry`.
- **Direct Anthropic Claude 5.6 Integration (`palace_config.py`)**: Replaced retired Claude 3.7 defaults with live Claude 5.6 models (`claude-sonnet-5-6`, `claude-opus-5-6`, `claude-haiku-5-5`) and fixed live Anthropic model discovery (`x-api-key` + `anthropic-version: 2023-06-01`).

### Fixed
- **Decluttered Chat Workspace, Sticky Bottom Scroll, Smooth Scroll, Persistent Window Geometry & Date-Aware Timestamps (`palace_gui.py`)**:
  - Replaced fragile scroll-position checks with an explicit `ChatView._stick_to_bottom` state machine wired to `rangeChanged`, `showEvent`, `resizeEvent`, wheel/drag/key events, and 200ms `OutCubic` smooth scroll so tabs always open and stay at the most recent entries while preserving user scroll position when browsing upward.
  - Added persistent multi-monitor-safe window size/position (`window_geometry.json`), date-aware message footers (today = time only; yesterday = `Yesterday · …`; older = `Dec 23 · …`), inline active working indicator inside the chat stream, borderless right-aligned tinted human prompts, error-only bottom status text, and removed duplicate `Studio` button from the composer bar.
- **Atomic Parked-Work Delivery & Trusted Assignment Scope (`parked_work_service.py`, `tool_registry.py`, `idle_service.py`)**: Atomic SQLite savepoint delivery, pinned manifest approval checks, and end-to-end `trusted_assignment_id` forwarding across Round 1 and Round 2 autopatch tool execution.

---

## [Unreleased / v0.98c target] — 2026-12-22
### Added
- **Consumer-First Durable Job Recovery & Parked Work Library `Resubmit` (`parked_work_service.py`, `palace_gui.py`, `orchestrator.py`)**: Added green **`Resubmit`** button to both Summary and Full Record views, wired `retry_of_job_id` end-to-end, added `discard_in_flight()` and superseded-parent deduplication, and guaranteed end-of-turn cleanup before `return result`.
- **Bundled `Inter v4.1` + `Cascadia Mono` Typography & Dynamic Complementary Chat Accents (`palace_theme.py`, `palace_gui.py`, `assets/fonts/`)**: Registered official SIL-OFL Inter static TTFs at startup, upgraded Markdown rendering to real nested `<ul>`/`<ol>`/`<li>` lists (`14px`, `140%` line-height), added theme-linked `derive_complementary_chat_accents()` (`>=5.5:1` WCAG contrast, neutral → ice-blue, chromatic → `+180°` rotation), and removed cluttered inline-code background boxes.
- **Phase 1 Auto-Loaded Tool Registry (`tool_registry.py`, `idle_service.py`, `orchestrator.py`)**: Built 4-tier trust registry with separate approval store, audit log, Layer 1 drop-in scanner, central `PermissionBroker` + `M:` / `E:` path guards, and 8 ready built-in tools (`list_tools`, read-only `git_inspect`, isolated `127.0.0.1` headless `browser_preview`, `syntax_check`, `web_validate`, `media_inspect`, `read_web_file`, `search_web_files`).
- **Redesigned 3D `fairybread.me` Front Page, Google Card & Licensing (`docs/`)**: Smoked obsidian + feathered amber horizon navbar with recessed pill rail and raised active capsule, 3D machined Product Reel bezel with subtle `±2.2°` tilt/sheen, 4-Act Live Product Reel, Architecture Telemetry Strip, 3-Way Positioning Matrix highlighting Durable Job Recovery, flying fairy logo easter egg, `SoftwareApplication` JSON-LD Schema + `1200×630` `og-card.png` + Twitter `summary_large_image`, full Licensing tab (`#pricing`: Free Dec 31 `v1.x` signup, `$29 AUD` per seat from Jan 1 2027, Corporate negotiable, Pay-What-You-Can hardship even `$1`, Offline Ed25519 keyring), updated Features list, and updated News feed.

### Fixed
- **Staging-Clobber Self-Patch (`palace_ouroboros.py`, `idle_service.py`, edition `v0196`)**: `_sync_editable_doc_files()` and `sync_source_to_sandbox()` now mirror allowlisted `docs/*.html`, `.css`, `.js`, `.json`, `.md` plus `CHANGELOG.md`; `ensure_staging_initialized()` uses `overwrite=False` so earlier staged hunks are never clobbered; and first-touch per-file refresh copies `LIVE_DIR/<rel_file>` into `STAGING_DIR/<rel_file>` before rollback snapshotting.
- **Windows 11 Taskbar Icon, Top-Bar Alignment & Bottom Agents Chip Lock (`palace_gui.py`)**: Unified `AppUserModelID` + native Win32 `LoadImageW`/`WM_SETICON` taskbar icon loading, vertically centered `History` and `● Memory ▾` on `QMenuBar`, locked bottom `Agents:` chip widths against longest status label (`0 px` shift), and added instant `⏳ Reading <filename>…` PDF drop chips.
- **Pause-Gate & Continuation Display (`orchestrator.py`, `palace_gui.py`)**: Honored `PAUSED — WAITING FOR USER INPUT` alongside `[NEEDS_USER_DECISION:` on autopatch turns and unified `_is_post_reboot_continuation_msg()` prefix detection across all 4 UI checks.

---

## [v0.98b](https://github.com/bm069au/fairybread/releases/tag/v0.98b) — 2026-12-21
### Added
- **5-Tier Color Scale & Dual-Gear Coding**: Visual selector pairing fast low-cost workhorses with flagship reasoning/coding models.
- **True 1-AI Solo Bypass (`~1×` Cost)**: Direct single-AI execution without unnecessary multi-AI deliberation overhead.
- **100%-Exhaustive Email Search**: Upgraded IMAP / Outlook / Gmail connector searches for exhaustive mailbox recall instead of shallow snippet guesses.
- **First-Time Guides & Unified Release Polish**: Inline onboarding guidance and unified `Win_x64` release hardening.

---

## [v0.98](https://github.com/bm069au/fairybread/releases/tag/v0.98) — 2026-12-20
### Added
- **Unified Semantic Turn Router (`orchestrator.py`, `search_service.py`)**: Replaced brittle phrase regexes on live turns with a structured JSON semantic classifier (`fairybread_code`, `external_code`, `general_chat`, `inspect`/`propose`/`apply`, `audit_requested`, `recommended_tier`, `recommended_rounds`) with strict offline fallback and automatic multi-AI `specialist_squad` routing floors.
- **Top Menu Bar `History` & Split `● Memory | ▾` Controls + Expanded Context Depth (`palace_gui.py`, `palace_config.py`, `context_service.py`, `memory_service.py`)**: Docked `History` and a unified split `● Memory | ▾` toggle button in the top menu bar right corner (1-click toggle for cross-chat Context & Personal Memory while keeping Custom Coding/General Rules active, freeing vertical chat space), renamed `Tools → Options` to `Tools → Settings`, and raised Context Depth token/turn budgets (`48k` Standard, `96k` Moderate/Extended, `160k` Deep).
- **Resizable Non-Modal User Guide & Drawing Handbook (`palace_gui.py`, `USER_GUIDE.md`)**: Upgraded `F1` / `Help → Fairybread Help & Guide` to a non-modal resizable window clamped to screen geometry with scaled inline previews and click-to-open full-resolution viewer support.
- **1080p 3-Column Picture Studio Polish, Responsive Main Window Reflow & Offline Ed25519 Licensing Keyring Engine (`palace_theme.py`, `palace_gui.py`, `license_service.py`)**: Added Create-mode stay-put workflow, prominent `Text to Render Inside Picture` (`Headline` & `Subhead`), responsive drag-resize reflow + dynamic 1/2/3-row bottom Agents bar with optical glyph centering, isolated `🤖 External Agent` IPC background session (with `thinking_tier` and Tick-5/6 Pro `model_overrides` un-clamping in `dispatcher.py`), and offline Ed25519 stacked keyring engine (`license_service.py`).

### Fixed
- **Multi-AI Audit Grounding & Forged Tool-Output Sanitization (`orchestrator.py`, `idle_service.py`)**: Stripped LLM-hallucinated `[🛠 Tool ...]` / `[ON-DEMAND SOURCE CODE TOOL RESULT]` banners at raw ingress, locked `shared_evidence_locker` mutations across worker threads, added Lead Detective + post-Round-1 zero-evidence safety net, and required real tool execution records for code-audit synthesis.
- **Multimodal Live Steer, Hidden Internal Continuations, Auto-Scroll & Self-Patcher Resilience (`palace_gui.py`, `orchestrator.py`, `palace_ouroboros.py`, `session_store.py`, `synthesizer.py`)**: Enabled image/file attachments during Live Steer, hid internal `[POST-REBOOT CONTINUATION]` prompts from user chat bubbles, fixed background-tab hot-reboot scheduling and deferred layout-settled auto-scroll, removed red strikethrough flash on skipped voice filler words, added `find_unbound_local_reads` AST safety checks, hardened `conversations.json` corruption recovery, and snapped tool-read truncation to clean word boundaries.

---

## [v0.97a](https://github.com/bm069au/fairybread/releases/tag/v0.97a) — 2026-12-18
### Added
- **Uncapped Living Architecture Atlas & Map-First Vibe Coding (`atlas_service.py`, `workspace_tools.py`)**: Incremental AST codebase indexer mapping modules, classes, functions, docstrings, and uncapped cross-file callers (`ARCHITECTURE_MAP.md`), exposed via `[TOOL: atlas_index]`, `[TOOL: atlas_flow]`, `[TOOL: atlas_symbol]`, and policy-gated read-only `[FILE_MAP]`. Automatically refreshes `ARCHITECTURE_MAP.md` on every patch and `[FILE_WRITE]` / `[FILE_PATCH]`.
- **Credit Guard, Temp-Worker Borrowing & Waiting Jobs (`waiting_jobs.py`, `orchestrator.py`, `palace_gui.py`)**: Distinguishes `402` credit exhaustion from `429` rate limits, `413` chunk limits, and transient network errors; maps 17 provider keys to official billing/top-up pages (`get_provider_billing_url()`); borrows cross-company/same-company temp workers with a once-per-session non-modal **`Recharge <Provider> ↗`** popup when a direct key runs empty; and parks unfinished OpenRouter/all-empty jobs into **Memory Palace → Waiting Jobs** with SHA-256 staleness detection, duplicate cluster merging, **`▶ Approve & Continue`**, and **`✕ Decline`**.
- **Soft-Coded Runtime Policy Adaptation (`runtime_policy.py`)**: Atomic `runtime_policies.json` store with immutable safety locks (`require_compile`, `require_diff_review`, `fail_closed_access` locked `True`), TTL auto-expiry, and bounded per-job error loop-breakers that dynamically halve `max_output_tokens` / `max_payload_chars` on `413` / length faults without recompiling.
- **Picture Studio 1200 DPI & Auto-Linked Controls (`palace_theme.py`)**: Expanded print DPI options (`300`, `600`, `1200 DPI`) with visibly auto-linked resolution/preset button states so dependent options highlight automatically.
- **Talk Stage 3-Pill Selector & Direct Audio Routing (`palace_gui.py`, `voice_visualizer.py`)**: Added context-driven **Voice Character** pill directly on the 3D Voice Avatar Stage alongside Thinking AI and Speaking Engine, and routed voice settings gears/shortcuts straight to **Voice Mode → Audio & Microphone**.

### Fixed
- **Closed-Loop Self-Patcher Hardening (`orchestrator.py`, `idle_service.py`, `palace_ouroboros.py`)**: Enabled full sandbox file creation via `__CREATE_FILE__`; closed fail-open 0-approval consensus promotion; enforced fail-closed `last_known_good` backups and atomic rollback; stopped false retries on completed `[POST-REBOOT CONTINUATION]` turns and read-only `.py` references; added `[NO_PATCH_NEEDED]` exit hatch; and deduplicated nested rejection banners.

---

## [v0.97](https://github.com/bm069au/fairybread/releases/tag/v0.97) — 2026-12-17
### Added
- **2026 Picture Studio (Create + Edit Modes)**: Modern charcoal & amber `PictureStudioWindow` with Create/Edit mode tabs, compact Nano Banana 3 tab (`Nano Banana 3 (2K/4K · Alpha)`), 8 visual style cards, natural-language prompt translator, `[Generate]` button that morphs into an animated left-to-right green progress bar, 12 Photoshop-style Edit tools (`pan`, `marquee`, `lasso`, `wand`, `crop`, `mask_brush`, `eraser`, `fill`, `spot_heal`, `text`, `eyedropper`, `blur`), and non-cumulative image adjustment sliders with full Undo/Redo history.
- **Built-In Rizon Live Support IRC Client & Recovery Suite**:
  - **Returning vs. First-Time Flow**: Explicit `Returning User (Sign In)` vs `First-Time User (Register New Nick)` portal mode selector (`Email` optional for returning users, required for first-time registration). Returning users send `PRIVMSG NickServ :IDENTIFY <password>`, skip the 60s registration timer, and join `#Fairybread` after the 5-second connect delay or immediately upon NickServ acceptance.
  - **Safe DPAPI Credential Memory**: `Remember` checkbox defaults checked (`True`), staging credentials in RAM during connection and persisting `registered=True` to Windows DPAPI only after NickServ confirms identification or registration — keeping the user's chosen login password rather than Rizon's one-time email `CONFIRM` code. Includes **`Forget Saved Login`** and `/msg NickServ` guidance.
  - **No Dead Disconnected Screen & Rizon Recovery Strip (`#regStrip` / `#recoveryStrip`)**: Added `<- Login`, automatic reset to Login Portal on close/reopen when disconnected, crimson `Disconnected from Rizon` status, `Disconnect` / `Reconnect` button toggle, single-border **One-Time Email Code** strip (`code_edit` full width), and inline `#recoveryStrip` supporting **`Identify`**, **`Send Reset Email`** (`RESETPASS`), **`Resend Code`** (`RESENDCODE`), **`Confirm Reset`** (`ENTERCODE`), **`Ghost Old Session`** (`GHOST` + `NICK`), and **`Recover & Release`** (`RECOVER` + `RELEASE` + `NICK`).
  - **Unix IRC Slash Commands & Secret Masking**: Intercepts `/` commands before active-connection checks so `/login`, `/connect`, `/reconnect`, and `/server` work offline; auto-normalizes `nickserve` → `NickServ`; supports `/msg`, `/query`, `/ns`, `/nickserv`, `/nickserve`, `/cs`, `/chanserv`, `/notice`, `/nick`, `/me`, `/join`, `/part`, `/whois`, `/topic`, `/mode`, `/quit`, `/raw`, `/quote`; blocks unknown `/` commands from leaking to `#Fairybread`; masks sensitive NickServ/ChanServ arguments in Notifications; and surfaces server numerics (`311`/`312`/`313`/`317`/`318`/`319`/`332`/`401`/`404`) and private messages.

### Fixed
- **Per-Class AST Method Resolution Gate (`palace_ouroboros.py`) & Continuation Safety Net (`palace_gui.py`)**: Replaced file-wide attribute matching with per-class AST verification catching undefined `self._method()`, multi-arg `.connect(self._method, ...)`, and `on_*=self._method` callbacks before promotion; expanded post-reboot continuation summary capture to 2,000 characters; updated autonomous continuation instructions through the Consensus Gate; and wired `_on_turn_failed` logging into `runtime_errors.log`.
- **`CloseWait` Streaming Deadlock Fix (`dispatcher.py`)**: Enforced `last_activity_at` (updated only on real wire/semantic progress) and `streaming_dead_socket_timeout` bounds on non-legacy streaming seats so dropped VPN/TCP sockets cannot hang `dispatch()`.
- **Multi-AI Closed-Loop Consensus Repair & Sanitizer (`orchestrator.py`)**: Added multi-round Consensus Repair & targeted re-vote loops and expanded anti-hallucination narration sanitization when zero files are modified.

---

## [v0.96q](https://github.com/bm069au/fairybread/releases/tag/v0.96q) — 2026-12-15
### Added
- **Two-Agent Voice Fine-Tuning & AI Voice Matcher**: Separate **Reasoning Agent** (`⚙ Edit AI Personality…` with optional Voice-Only personality override) and **Speaking Agent** live pills directly on the chat header. A cached, non-regex AI Voice Matcher (`voice_matcher_cache.json`, 0ms live-turn overhead) automatically pairs each persona with a compatible voice and highlights **🟢 Recommended** vs **🔴 Clashing** voices with 1-line explanations, plus live **⚡ Speed**, engine-aware **🎭 Delivery / Mood**, and **▶ Test Voice Now** without closing the voice session.
- **Ultra-Fast Streaming Voice Pipeline**: Warm HTTP PCM streaming (`~575ms` first-audio OpenAI TTS), cached API clients, full 3-part DeepSeek Neural raw-PCM streaming (`24 kHz`), 3-character sentence-1 flush with abbreviation protection (`Dr.`, `Mr.`, etc.), and OpenAI `reasoning={"effort": "none"}` fast path for low-latency voice turns.
- **Winamp-Grade `.fbskin` v2 Theme Engine & 3-Zone Dimming**: Full-window edge-to-edge skin canvas with three truly independent `0–95%` dimming sliders (**Conversation Dim**, **Surround Frame Dim**, **Sidebar Dim**) saved per theme, **Disable background picture** per-theme toggle, customizable Input Box Edges / Discussion Borders / Corner Radius, `View → Theme → ↩ Revert to Previous Theme`, atomic security-hardened `.fbskin` package import, and three flagship high-res `.fbskin` bundles (**Borg Unimatrix Zero**, **Matrix**, **Twilight Sunset**).
- **AI-Native Evidence Locker & Self-Patcher Hardening**: Dynamic model-aware context budgeting (`get_model_context_window()`), active-patch file pinning before truncation, fair per-file waterfill allocation, multi-file staged self-patching with whole-transaction `py_compile` before 2-AI Consensus, shared line-anchored hunk parser, persistent deduplicated `unapplied_patch` ledger in Memory Palace, and fresh child-subprocess MCP job execution with 150s stall watchdog.
- **Drawing Pictures Guide & Photorealism Restraint**: Added `Help → 🎨 Drawing Pictures Guide…` dialog and instant `$0.00` `"help drawing pictures"` chat guide, plus prompt restraint rules preventing over-rendered CGI artifacts (e.g., giant glass water droplets on `"light dew"`).
- **Persistent Rules (`FAIRYBREAD.md`) Auto-Injection**: Automatically loads global rules from `%LOCALAPPDATA%\Fairybread\FAIRYBREAD.md` and per-project rules from `<attached_folder>\FAIRYBREAD.md` on every turn (zero overhead when absent), matching `GEMINI.md` / `CLAUDE.md` workflows natively across all connected AIs.
- **Release & Docs Operations Skill (`fairybread-release-and-docs`)**: Installed and enabled native `SKILL.md` playbook so Fairybread knows the exact Tier 1 → Tier 2 → Tier 3 distribution sync, version-letter bump, changelog, website, and Windows hot-reboot procedures.

### Fixed
- **Weather Geocoder Duration-Phrase Bug (`search_service.py`)**: Stripped duration/time clauses (`"for the next seven days"`), expanded `_WEATHER_STOPWORDS` with number words and common filler/typos, prioritized `<City> weather` ahead of generic prepositions, and added Home Location region tie-breaking so queries like *"Adelaide weather for the next seven days"* always resolve to **Adelaide, South Australia, AU** instead of *"Seven, Balearic Islands, Spain"*.
- **3-Zone Dimming Scale Parity & Compact Sliders**: Removed the hidden `60%` washout floor in `bake_washed_backdrop_pixmap()` and the `or 38` / `10%` floor in `palace_gui.py`, moved Surround Frame dimming into `ChatSurroundPanel` (with `QPainterPath` import verified via offscreen pixel render, excluding `chatView`'s rounded rect) and Conversation/Sidebar dimming onto unified `bg_main` QSS `rgba` layers so all three sliders match identically at equal percentages, unblocked `theme_side_dim_slider` on theme switch, and shrank all three sliders to a responsive 50% width.
- **Pinned Conversations UX**: Fixed `pinned_list` vertical height auto-shrinking to exact item count and added `⋯` action buttons on every pinned row for Unpin, Rename, Archive, and Delete.
- **Spend & Billing Ledger Reliability**: Added cross-process file locking with retry and no-clobber protection on `GlobalBillingLedger`, and mapped `nano-banana` / `imagen` / `veo` image spend to `"gemini"` so cumulative spend never resets or drops Gemini image credits.
- **UI & Image Chat Polish**: Fixed `inline_status_label` layout jump during active turns (fixed 16px non-bold slot), stripped leading `/fullrender ` from user chat bubbles, and migrated user themes cleanly to `%LOCALAPPDATA%\Fairybread\themes\` with full backup/restore support (preserving active theme on restore).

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

---

# Fairybread — v0.96j Unified Release (Win_x64) Changelog

**Version:** `0.96j` (`0.96.10.0`)

## Summary of Changes in `v0.96j`
- **Living Companion Natural-Language Action Layer (`companion_actions.py`, `orchestrator.py`, `voice_companion.py`, `memory_service.py`, `palace_gui.py`):**
  - Unified natural-language naming across Single/Multi × Text/Voice (`"your name is now Greg"`, `"Claude, I want to call you Bill, and DeepSeek, I'd like to call you Jimmy"`, `"I want you to pick a name"` with `[MY_NAME]` validation & junk/false-positive guards).
  - Automatic standing style & behavior rules (`"be funnier"`, `"less formal"`, `"never use bullet points"`, etc.) saved atomically to `memory.db` with SQL-level `memory_type` filtering, upsert-before-delete contradiction cleanup, and symmetric Text + Voice learning (`evolve_conversational_signature_from_turns()` in both modes).
  - Session-scoped `RiffBuffer` and context-aware `"draw that for me"` across Text Mode (never bypassing LLM on referential draws) and Voice/Talk Mode (speak-first immediate confirmation + async image rendering).
- **Voice Speedup, Stability & Adaptive Rounds (`voice_companion.py`, `voice_service.py`, `orchestrator.py`, `openai_provider.py`, `gemini_provider.py`):**
  - Fixed Gemini 4 empty-reply trap (`thinking_level="low"`), added streaming LLM → `StreamingSpeechQueue` TTS, per-attempt system-prompt `[ACTIVE RUNTIME: provider=... | model=...]` self-awareness, strict 4-step voice resolution chain + per-chunk TTS diagnostics, ghost-audio cancellation on End Talk, and needs-based 2+ AI fast routing + Smart Round-1 Agreement Gate.
- **Beta-Free Software License Agreement & Acceptable Use Terms (`LICENSE.txt`, `LICENSE.md`, `docs/terms.html`, `palace_gui.py`):**
  - Updated EULA clearly stating Beta editions are 100% free during Beta, adding dual-jurisdiction anti-criminal/anti-hacking/anti-fraud/anti-impersonation Acceptable Use + automatic revocation, Agentic Actions disclaimer, AS-IS & consequential-damages exclusion, AUD $0 Beta liability cap, user indemnification, class-action waiver, South Australia venue, and Australian Consumer Law savings clause. Added `Help → License & Terms of Use…` in-app dialog.
- **5-Round Cross-Module Bug Audit Hardening (`cost_service.py`, `attachment_service.py`, `email_service.py`, `palace_config.py`, `memory_service.py`, `palace_gui.py`):**
  - Fixed input-token under-counting & delimiter-safe model-rate matching in `cost_service.py`, oversized vision image fallback guard in `attachment_service.py`, atomic config updates (`atomic_update_raw_config`) + multi-provider app-password whitespace stripping in `email_service.py`, verbatim-evidence support gate in `memory_service.py`, and excluding `"jellyfin"` from AI provider count in `palace_gui.py`.

---

# Fairybread — v0.96i Unified Release (Win_x64) Changelog

**Version:** `0.96i` (`0.96.9.0`)

## Summary of Changes in `v0.96i`
- **Voice Mode Auto-Send & Mutual-Exclusivity Fixes (`palace_gui.py`):**
  - Fixed `_activate_talk_only_mode()` so starting Voice / Talk Mode or any Voice Profile/Squad always enters `full_conversation` instead of inheriting a stale `speech_button_mode: "input_only"` from config (which previously forced manual Enter/Send).
  - Enforced strict mutual exclusivity in the `Voice & Audio` menu (`_rebuild_audio_menu()`) so *Voice Mode* and *Voice Input Only* can never be checked/active at the same time.
  - Synced live `LiveAudioSession._progressive_chunk_sec`, status banner text, composer/footer bar visibility, and non-duplicate model picker visibility when switching speech modes while the mic is active.
  - Cleared stale dictation clause stacks (`_voice_input_clause_stack`, `_voice_input_heard_clauses`) across live mode transitions.
  - Preserved `auto_send_silent` in `_apply_squad_preset()` instead of collapsing it into `full_conversation`.
  - Silenced active TTS playback (`stop_speaking()`) in `_toggle_live_voice_mode(True)` before opening a new mic session so speaker output doesn't contaminate noise-floor calibration.

---

# Fairybread — v0.96h Unified Release (Win_x64) Changelog

**Version:** `0.96h` (`0.96.8.0`)

## Summary of Changes in `v0.96h`
- **Linear 10-Section LibreOffice-Style Options Redesign (`palace_gui.py`):**
  - Reordered Options into a strictly top-to-bottom human workflow (`Setup & Restore` → `AI Providers & API Keys` → `Text Mode` → `Voice Mode` → `Image Engine` → `Memory Palace` → `Appearance & Startup` → `Email & Connected Apps` → `Security & Permissions` → `Storage & Advanced`).
  - Split `Direct Providers & Ollama`, `OpenRouter Hub`, `Service Connectors`, and `AI Identity & Role` into separate bite-sized views; separated `Backup & Restore` from `Storage & Limits`; folded read-aloud toggles into `Audio & Microphone` and removed redundant `Text Dictation & Read-Aloud` & top profile-switcher dropdown.
  - Fixed Qt `&` mnemonic labels and unwrapped the `Configured AI Providers` header.
- **4-Step Resumable Guided Setup Wizard (`setup_wizard.py`):**
  - Added live non-destructive Setup Progress Card on Page 0 with `Continue Setup` and direct step jumps.
  - Added Step 3 (Profiles & Multi-AI Squads explained) and Step 4 (Voice, Memory Palace & Safety Permissions).
- **Built-In Editable Single-AI Text Profiles (`palace_config.py`):**
  - Seeded 4 built-in editable Single-AI Text Profiles (`Quick`, `Balanced`, `Deep Thinking`, `Solo Coder`), restorable per section via `↺ Reset`.
- **Autonomous Self-Patch Pipeline Hardening & 6 Verified Fixes (`orchestrator.py`, `search_service.py`, `idle_service.py`, `fairybread_mcp.py`, `catalog_sync.py`, `cost_service.py`, `attachment_service.py`, `backup_service.py`, `session_store.py`, `provider_loader.py`, `email_service.py`):**
  - Anti-fake-execution narration sanitizer & unconditional `0 Files Modified` reality check; dynamic `.py` filename intent detection; BOM-safe reads; atomic billing ledger saves; SQLite `-wal`/`-shm` cleanup on backup restore; PDF truncation flag; safe custom `max_tokens` and email cache timestamp guards.

---

# Fairybread — v0.96g Unified Release (Win_x64) Changelog

**Version:** `0.96g` (`0.96.7.0`)

## Summary of Changes in `v0.96g`

- **5-Layer Anti-Hallucination Code-Audit Engine (`orchestrator.py`, `FAIRYBREAD_INVARIANTS.json`, `palace_config.py`, `openai_provider.py`):**
  - Stale-history & Memory Palace quarantine on code-audit turns.
  - Deterministic Claim-to-Code Evidence Gate (`verify_bug_findings_against_disk`) verifying file existence, exact snippet match, AST symbol presence, and project design invariants.
  - Machine-readable `FAIRYBREAD_INVARIANTS.json` (protecting intentional post-release letter versioning `0.96f < 0.96g`, disabled-only grey, keyless local/LAN Ollama, etc.).
  - Round 2 Adversarial Falsifier directive and zero-tool-call generic-filler exclusion, plus Ollama `num_ctx=16384`.
- **Backup Restore UX & Version-Mismatch Protection (`backup_service.py`, `setup_wizard.py`, `palace_gui.py`):**
  - Immediate archive acceptance acknowledgement, explicit version-mismatch detection & handling guidance, non-freezing background `QThread` with live `QProgressBar`, and structured Post-Restore Report dialog.
- **LAN / Local Ollama & Clean Grid-Aligned Options UI (`palace_gui.py`, `palace_config.py`, `provider_loader.py`, `palace_theme.py`, `voice_visualizer.py`):**
  - Dedicated `+ Add AI Provider…` dialog with live model detection (never overwrites existing providers), visible Configured AI Providers list, strict grid-aligned Options forms, active non-grey colors + shared Ollama house icon, and Multi-AI Squads universal tier slider (`Tier 1 Fast` → `Tier 6 Flagship`).
- **Sidebar, OpenRouter, & Hardening (`palace_gui.py`, `session_store.py`, `catalog_sync.py`, `memory_service.py`, `attachment_service.py`, `cost_service.py`, `fairybread_mcp.py`):**
  - Antigravity-style 5-row sidebar collapse with persistent expansion, full un-truncated OpenRouter live catalog + new models (`qwen/qwen4-35b-a3b`, `minimax/minimax-m4`, `z-ai/glm-5.4`, `amazon/ergo-1.0`, `stealth/tinsel-alpha`), `catalog_sync.py` HTTPS host allowlist & schema hardening, and natural-language self-patch cleanup.

---

# Fairybread — v0.96f Unified Release (Win_x64) Changelog
**Release Date:** 2026-12-07
**Version:** `0.96f` (`0.96.6.0`)

## Summary of Changes in `v0.96f`
1. **Pink `↑` Send Button & Idle Step `bool` Signal Guard (`palace_gui.py`):**
   - Normalized `bool` emitted by Qt's `QPushButton.clicked` signal inside `send_message()` and `run_idle_exchange_step()` and wrapped button signals cleanly so clicking `↑` behaves identically to pressing `Enter`.
2. **`/autopatch` Approval-Gate Enforcement, In-App Hot-Reboot Deadlock Fix & Clean `last_known_good` Rollback (`search_service.py`, `orchestrator.py`, `palace_watchdog.py`, `idle_service.py`, `palace_gui.py`):**
   - Enforced explicit pre-patch review/approval clauses (`present ... before patching`, `wait for approval`) even when `/autopatch` is used, blocking automated Lead-Coder fallback execution when paused for approval.
   - Removed the `parent_pid` exclusion deadlock in `_stop_existing_palace_gui()`, detached watchdog spawn with clean window shutdown (`QLocalServer` release), and preserved pre-patch `last_known_good` snapshots via `_lkg_pre_patch.json`.
   - Added natural-language multi-sentence approval recognition (`is_natural_patch_approval`) plus a structural `⚠ Reality Check` footer whenever zero files are modified on disk, and tightened `find_high_confidence_local_recall` to avoid follow-up hijacks.
3. **Unlimited Streamed Attachments & Write-Once SHA-256 Memory Palace OCR (`attachment_service.py`, `memory_service.py`, `context_service.py`, `orchestrator.py`, `palace_theme.py`, `gemini_provider.py`, `openai_provider.py`, `mistral_provider.py`, `palace_gui.py`):**
   - Removed the artificial 8 MB cap on images, raised per-type streamed limits (`MAX_PDF_BYTES = 512 MB`, `MAX_TEXT_BYTES = 256 MB`, `MAX_DOCX_BYTES = 100 MB`, `MAX_TEXT_CHARS = 120,000`), and added vision API transport auto-fit (`prepare_image_bytes_for_vision_api`).
   - Added empty-prompt thorough attachment examination prompts, explicit scanned-PDF remote OCR consent prompts, SHA-256-keyed Memory Palace OCR caching (up to 16,000 chars per asset) with `[MEMORY_PALACE_OCR ...]` marker recall, and read-once history compaction (`_compact_historical_attachments`).
4. **Options → Profiles Configured-Only AI Checkboxes & Pinned List Layout (`palace_gui.py`):**
   - Filtered `Included AI Providers in this Profile:` to loaded/configured providers only (removing phantom unconfigured AI checkboxes) with live refresh on page entry, and pinned the left `Profiles / Squads` list while scrolling only the right-hand editor card.

---

# Fairybread — v0.96e Unified Release (Win_x64) Changelog
**Release Date:** 2026-12-07
**Version:** `0.96e` (`0.96.5.0`)

## Summary of Changes in `v0.96e`
1. **Unified 1-AI Fast Turn Router & 3-Path Vision / Vision-Relay Smart Routing (`orchestrator.py`):**
   - Replaced multi-model regex tie-breaks with a single fast AI turn router (`3.5s` text / `4.5s` vision timeout, 1-step failover) + deterministic hard-contract overrides and confidence tier step-up.
   - Removed the attached-image Smart Routing kill-switch and introduced `vision_duo` (quick photo/graphic inspection on vision models only) and `vision_relay_squad` (extracting a concise `[VISION TRANSCRIPT]` for fast coding/strategy specialists without sending raw pixels to text-only models or stalling on Ollama).
2. **Permanent Partitioned FTS5 `media_assets` & Multi-Parent Lineage (`memory_service.py`, `orchestrator.py`, `palace_theme.py`):**
   - Stores every uploaded and generated image permanently with `extracted_text`, `batch_id`, `draft_index`, `is_pinned`, FTS5 search (`media_assets_fts`), and multi-parent `parent_asset_ids` JSON.
   - Strictly partitions `[CURRENT CHAT MEDIA ASSETS]` from other chats (no cross-chat backfill), plus `[PINNED BRAND / FAVORITE ASSETS]` and on-demand `[MATCHED PAST PALACE ASSETS (OTHER CHATS)]`, resolving pixel `+ref` and lineage per `[GENERATE_IMAGE]` tag.
3. **Structural Anti-Phantom Verification & Vision Framing QC (`orchestrator.py`, `palace_theme.py`, `palace_config.py`):**
   - Switches `[GENERATE_IMAGE]` tag stripping to blocklist-only, stamps verified on-disk POSIX `path="..."` attributes directly into tags, and appends `⚠ Image Render Failed` if rendering produces zero PNGs.
   - Adds automatic bleed-margin framing prompts, `21:9` banner aspect awareness, and bounded Vision Framing QC (`+qc-crop` / `+qc-fixed`).
4. **Restored 3-Drafts vs. Final UX, Composer Pill & Slash-Command Guard (`palace_gui.py`, `palace_theme.py`, `palace_config.py`, `search_service.py`, `idle_service.py`):**
   - Adds `image_draft_behavior` (`ask` | `drafts` | `final`) in Settings → Agent Defaults, the `🎨 Auto / 🎨 3× / 🖼 1×` composer pill, the pre-clear 2-button choice bar (`🎨 3 Fast Drafts` / `🖼 Go Straight to Final High-Res`), and `[ ✎ Tweak ]` links on image cards.
   - Restricts `/fullrender`, `/single`, `/code`, `/tangent`, and `/search*` matching to message boundaries with an advisory read-only guard, and widens `_IDLE_PATCH_PATTERN` blank-line tolerance.
5. **Optional Always-on-Top Voice Avatar Pin & Text-First Copy/Paste (`voice_service.py`, `voice_visualizer.py`, `palace_gui.py`):**
   - Changes Voice Avatar Stage Always-on-Top to optional (`False` default) with a live `📌` pin toggle and Win32 `SetWindowPos` sync, and updates chat selection/paste to preserve plain text cleanly over embedded attachments.

---

# Fairybread — v0.96d Unified Release (Win_x64) Changelog
**Release Date:** 2026-12-06
**Version:** `0.96d` (`0.96.4.0`)

## Summary of Changes in `v0.96d`
1. **True Parallel Multi-Tab Execution & Status-Grouped Movable Sidebar (`palace_gui.py`, `session_store.py`, `orchestrator.py`):**
   - Allows switching conversations, opening `+ New Conversation`, or navigating Projects while active queries continue executing in background tabs.
   - Organizes conversations into **Running**, **Unread**, **Projects**, **Idle**, and **Archived**, and adds click-drag sidebar resizing (200–520px) with `Alt+Drag` width persistence and `Alt+Double-Click` reset to 275px.
2. **Built-In Automations Scheduler & Slim No-History Banner (`automations_service.py`, `palace_gui.py`):**
   - Adds recurring background Automations (hourly, daily, weekly) with missed-sleep coalescing, crash recovery, and a slim No-History / Tangent status bar.
3. **Outbound MCP Client & Async Inbound MCP Job Handoff (`mcp_client.py`, `fairybread_mcp.py`, `setup_wizard.py`):**
   - Connects Fairybread to external `stdio` and HTTP/SSE MCP tool servers with live tool discovery, and adds non-blocking `fairybread_submit_job` / `fairybread_job_status` MCP handoffs.
4. **Hardened Media-Tag Scanning, `/autopatch` Atomic Gates & Website Features Tab (`orchestrator.py`, `palace_theme.py`, `idle_service.py`, `palace_ouroboros.py`, `docs/`):**
   - Hardens `[GENERATE_IMAGE]` / media-tag resolution and `/autopatch` sandbox preflight validation, and publishes the shareable **Features** tab on `https://fairybread.me/features.html` (`#features`).

---

# Fairybread — v0.96c Unified Release (Win_x64) Changelog
**Release Date:** 2026-12-03
**Version:** `0.96c` (`0.96.3.0`)

## Summary of Changes in `v0.96c`
1. **3-Step LLM Disconnect Recovery Ladder, Auto-Heal Circuit Probes & Manual Chip Reset (`dispatcher.py`, `streaming/health.py`, `palace_gui.py`):**
   - Upgrades recovery to a 3-attempt ladder (`_MAX_ATTEMPTS = 3`): transient disconnects (`TRANSPORT`, `STALL_SILENT`, `SERVER_5XX`) first attempt a reconnect on the **same disconnected model** with checkpoint continuation, then step down 1 rung inside the same model family (`get_step_down_route`), falling back to peer failover only if the family step-down fails.
   - Enables across-turn self-healing via single-flight half-open probes on expired `OPEN_CIRCUIT` routes at any capability floor (with token-matched release and neutral `CANCEL` handling) while keeping strict anti-downgrade guarantees.
   - Clicking an inactive or circuit-tripped chip (`Stopped`, `Too Big`, `Tier Cap`) now enables the provider and calls `HealthRegistry.reset_provider()` with a stale-failure `attempt_started_at` epoch guard.
2. **Automatic Free / Heavily-Limited Account Profiler & Groq `413` Sit-Out (`streaming/health.py`, `dispatcher.py`, `orchestrator.py`, `palace_config.py`):**
   - Automatically learns tight `max_input_tokens` and ITPM/RPM caps from HTTP response headers (`x-ratelimit-limit-tokens`, `x-ratelimit-limit-requests`, etc.) and `413`/`429` error bodies (`Limit 7000`, `ITPM`, `Upgrade to Dev Tier`), auto-clearing when higher tier headers arrive and supporting optional `account_tier` config overrides.
   - Adds `FailureKind.PAYLOAD_TOO_LARGE` (`weight=0.0`, no `OPEN_CIRCUIT`) and pre-flight token estimation (prompt + history + system prompt) so oversized turns sit out cleanly without burning retries or tripping cross-turn circuits, deprioritizes `tightly_limited` accounts for Graphics Prompt Optimizer / Lead Coder, and replaces retired Groq `llama-3.3-70b-versatile` with `openai/gpt-oss-20b`.
3. **Generous ~30s Cancel-Aware Primary Graphics Retries (`palace_theme.py`, `orchestrator.py`):**
   - Replaces the primary image engine's single `1.5s` wait with progressive `(5.0, 25.0)`s (~30s total) cancel-aware retries (`0.25s` sleep slices, honoring `Retry-After` up to 30s, emitting live `on_status` updates, and skipping permanent 400/401/403/404/safety errors).
4. **Stuck-Status & Late-Telemetry Generation Guard, Visible `⏳ QUEUE` / `🧭 STEER` Badges & Honest `⚡ Parallel ▾` Mode (`palace_gui.py`, `streaming/ui_bridge.py`):**
   - Adds `_primary_turn_gen` and `TelemetryUIBridge.clear_primary(bump_epoch=True)` so flushed/late primary turn events cannot overwrite idle status or agent chips after completion or `Stop`, disconnects `w.progress` safely on stop, treats `awaiting_input` draft selectors as idle, and avoids auto-draining `queued_prompts` on Stop.
   - Renders visible **`⏳ QUEUE`** (with in-place promotion by `queue_id` bound to `session_id`) and **`🧭 STEER`** badges directly on queued/steered chat bubbles, and displays **`⚡ Parallel ▾`** when Parallel submit mode is active.
5. **Gemini Thought-Leak Isolation & Code-Mode Drawing Preservation (`streaming/runner.py`, `orchestrator.py`):**
   - Keeps `THINKING_DELTA` strictly inside `thinking_text` (only buffering `OUTPUT_DELTA` into `ThreeTierBuffer` / `committed_text`) and ensures explicit `drawing_mode != "none"` requests preserve `[GENERATE_IMAGE]` tags even when `{}` Code mode (`include_palace_code=True`) is enabled.
6. **`streaming/*.py` Self-Patch, Promotion & Release Sync Support (`palace_ouroboros.py`, `idle_service.py`, `palace_promote.py`, `palace_release_sync.py`):**
   - Registers all `streaming/*.py` modules in `EDITABLE_PALACE_FILES` and sandbox/autopatch/promotion tools via `normalize_editable_relpath`, generalizes `palace_release_sync.py` for `0.96+` versions, syncs `streaming/` across Master/Live/Mirror/Staging/LastKnownGood, and automatically stamps fresh `installer_sha256` digests into catalog JSON feeds.

---

# Fairybread — v0.96b Unified Release (Win_x64) Changelog
**Release Date:** 2026-12-03
**Version:** `0.96b` (`0.96.2.0`)

## Summary of Changes in `v0.96b`
1. **Live Gemini 3.5 / 3.8 / 4 Model Migration & Automatic 404 Fallback (`palace_config.py`, `gemini_provider.py`, `streaming/capability_matrix.py`, `cost_service.py`, `voice_companion.py`, `voice_service.py`, `memory_service.py`, `voice_visualizer.py`):**
   - Replaces retired `gemini-2.5-*` and `gemini-2.0-*` defaults (`404 NOT_FOUND`) across all thinking ladders (`Tick 1: gemini-3.5-flash-lite`, `Tick 2: gemini-3.5-flash`, `Tick 3: gemini-3.8-flash`, `Tick 4: gemini-4-hydrogen`, `Tick 5: gemini-4-neon`, `Tick 6: gemini-4-carbon`), tier mappings, default squads, voice profiles, catalog feeds, and capability matrices.
   - Adds automatic retired-model `404 NOT_FOUND` detection and transparent one-shot model fallback in `GeminiProvider._stream_content()` and `_generate_blocking_mock()`.
2. **Hardened Drawing Failover, Non-Vision Strip & Runtime Error Logging (`orchestrator.py`, `palace_gui.py`, `palace_config.py`):**
   - Strips binary `images` attachments when drawing failover falls back to non-vision text providers (and retries without images on 400 vision errors), while keeping user reference images attached to the final image renderer.
   - Adds a direct-render `[GENERATE_IMAGE]` fallback if every prompt-optimizer AI fails or `[PASS]`es on a non-draft drawing turn, preserves failover error status on agent chips, extracts concise error reasons (`160` chars) instead of cutting off mid-model-name, and writes timestamped errors/tracebacks to `%LOCALAPPDATA%\Palace\runtime_errors.log`.

---

# Fairybread — Beta v0.95h (Win_x64) Changelog
**Release Date:** 2026-11-28
**Version:** `0.95h` (`0.95.8.0`)

## Summary of Changes in `v0.95h`
1. **🎮 3D & Lifelike Avatar Studio + Game-Style 3.5s Live GPU Benchmark (`voice_visualizer.py`, `voice_service.py`, `assets/avatars/*`):**
   - **5 Avatar Engine Modes (`🎨 Customize`):**
     - **✨ 3D Pixar / Studio Animated Character (`studio_3d`):** High-resolution 3D Pixar studio Male (bearded) & Female (Mockup #2) character portraits with 60 FPS chest/shoulder breathing, 2.5D head tilt, independent dual-eye blink masks, and audio-driven jaw/lip-sync.
     - **📸 Lifelike Photorealistic Human Portrait (`lifelike_portrait`):** Animates photorealistic human portraits (built-in Female Bedroom Portrait, Male Study Portrait, or any custom `.png`/`.jpg` photo with auto `stat()` overwrite cache invalidation and 720×720 aspect-fill center crop) with natural blinking, breathing, and lip-sync, plus a **ComfyUI LivePortrait (`127.0.0.1:8188`)** synthesis hook.
     - **🧱 3D Brick Movie Minifig Character (`voxel_3d`):** Macro stop-motion *Lego Movie*-style glossy ABS plastic minifig portraits (Male with molded 3D beard & navy hoodie, Female with molded 3D top-bun & knit sweater) animated at 60 FPS with dual-eye blinks, breathing, and audio lip-sync.
     - **🎮 Unreal Tournament GOTY 360° Rotatable 3D Mesh (`ut_3d_mesh`):** Z-buffered Phong-lit 360° rotatable 3D polygon bust with hardened Wavefront `.OBJ` mesh loader (`Load 3D .OBJ…` — 32 MB / 20k-vertex DoS guard, parse-time negative index resolution, and out-of-bounds/degenerate triangle filtering).
     - **🎨 Classic 2D Vector Cartoon (`vector_2d`):** Upgraded with chiseled masculine vs. tapered feminine jawlines, sculpted 3D beard with mouth cutout, and automatic gender preset coherence (`_on_gender_changed`).
   - **Game-Style System Requirements & Live 3.5s GPU Benchmark (`🚀 Run 3.5s 3D Benchmark`):**
     - Detects dedicated NVIDIA/Radeon/Quadro vs. integrated or software GPU, VRAM, display refresh rate (`Hz`), and AC/Battery power state; runs a 3.5-second live 3D spin benchmark (discarding the first 1.2s shader warmup window and timing real `QPainter` polygon rasterization via `time.perf_counter()`) to score Average FPS and p95 frame time (`ms`); auto-selects **`Full 3D`**, **`Lite 3D`**, or **`2D Fallback`** with a plain-English decision reason; stops cleanly if the dialog is closed mid-run; and includes a **Manual Tier Override** and step-down-only **Sleep Heavy 3D on Laptop Battery** guard.
2. **🎬 Local ComfyUI & SD WebUI Video/Image Engine Hardening (`palace_theme.py`, `synthesizer.py`, `palace_config.py`, `palace_gui.py`):**
   - **Interactive `[GENERATE_VIDEO ...]` Cards:** Preserves `[GENERATE_VIDEO]` tags through `synthesizer.py`, unwraps fenced tags, prewarms video jobs in `palace_theme.py`, and renders inline HTML video cards (`🎬 Title`, `▶ Play / Show Video`, `💾 Download / Save As…`, `🗑 Delete`).
   - **ComfyUI Graph & Port Intelligence:** Automatically hops `:7860` → `:8188` for ComfyUI video calls, traces `KSampler` / `KSamplerAdvanced` / `SamplerCustom` `positive` links to inject prompts into the right `CLIPTextEncode` node, breaks immediately on ComfyUI `status_str == "error"`, rounds SD WebUI dimensions to multiples of 8, and adds **`↻ Fetch Local Models`** directly to the **ComfyUI Video Engine** card.
   - **Keyless Local Model Discovery (`fetch_live_provider_models`):** Resolves `eff_url` before checking for an API key so local Ollama (`:11434`), LM Studio (`:1234`), vLLM, and llama.cpp servers on `localhost`/`127.0.0.1` can fetch models without a dummy API key, and hides the irrelevant OpenRouter fallback checkbox on localhost custom profiles.
3. **🛠️ Options Dialog Ergonomics & Ouroboros AST Signal Verification (`palace_gui.py`, `palace_ouroboros.py`, `idle_service.py`):**
   - **Appearance → `Washout Strength` SpinBox (`60%`–`96%`):** Adds an editable `QSpinBox` beside the `Washout Strength` slider with a 140ms single-shot debounce timer so dragging or typing is instant and lag-free.
   - **Providers → Direct API Key:** Removes the non-functional `👁 Show` / `🙈 Hide` button next to DPAPI-vaulted API keys.
   - **Memory Palace → Experimental → `Source Mirror Folder`:** Locks the `Source Mirror Folder` row inside `QFormLayout` (`maxWidth=360` + trailing stretch) so resizing the Options window never shifts the line horizontally.
   - **Ouroboros AST Gate Upgrade:** Verifies module-level private helpers (`_helper_fn(`) and Qt signal bindings (`.connect(self._method)`) before any `/autopatch` can hot-swap live files.

---

# Fairybread — Beta v0.95e (Win_x64) Changelog
**Release Date:** 2026-11-27
**Version:** `0.95e` (`0.95.5.0`)

![Fairybread v0.95e — Slim 22px Composer Toolbar, Option 2 Segmented 8-AI Progress Bar & uTorrent-Style System Tray](theme_assets/composer_and_tray_guide.png)

## Summary of Changes in `v0.95e`
1. **⚡ Live Parallel Operations Bar, Option 2 Segmented Multi-Color 8–15 AI Progress Bar & Dedicated `⚡ Parallel` Launch (`palace_gui.py`):**
   - **Context-Aware `🧭 Steer ▾` & `⚡ Parallel` (Hidden When Idle, Active When Processing):** Keeps **`🧭 Steer ▾`** and **`⚡ Parallel`** hidden while idle (`0` queries running) for wide open breathing space, and reveals them automatically as soon as a query starts processing.
   - **Option 2 Segmented Multi-Color Progress Bar + `[ 5/8 AIs ▾ ]` Popover Pill:** Scales cleanly to 8–15 simultaneous AIs by rendering 1 color-coded segment per active AI inside the job progress bar (`#22c55e` green = Responded, `#06b6d4` cyan = Working/Deliberating, `#eab308` amber = Limited, `#ef4444` red = Failed) paired with a clickable **`[ 5/8 AIs ▾ ]`** popover pill listing every AI's icon, name, status, and elapsed time.
   - **Anchored Question/Answer Ordering:** Each parallel job reserves an anchored answer slot directly underneath its own question card in the chat stream so answers always land under their corresponding question in submission order.
2. **🧹 Design `1A` Slim `22px` Decluttered Single-Row Composer Toolbar (`palace_gui.py`):**
   - Slim `22px` toolbar height with icon-only **`{}`** (*"Insert Fairybread source code into conversation"*) and **`↗`** (*"Tangent: Ask a side question without prior chat history"*) pills, compact **`2 AIs ▾`** selector pill, **`⚙ Options ▾`** (grouping 2-Round Peer Deliberation, Web Search Depth, AI Access Permissions, and `/` Slash Commands), and **removable active override chips** (`(Deliberate ×)`, `🔎 Moderate ×`, `🌐 Deep ×`).
   - **Unclipped `32px` Bottom `Agents:` Bar:** Ensures `⚙ Settings & AIs`, `Agents:`, and `Tokens:` have full vertical padding and never clip at the bottom window edge.
3. **🖥️ uTorrent-Style System Tray Controls, Auto-Completing `380px` Home Location Box & `#Fairybread` Rizon IRC Support (`palace_config.py`, `search_service.py`, `palace_gui.py`, `USER_GUIDE.md`):**
   - Adds a 2-column uTorrent-style **System Tray** group in `Tools → Options → Fairybread → General` (**Close to tray**, **Minimize to tray**, **Always show tray icon**, **Single click on tray icon to open**, **Show balloon notifications in tray**, **Always activate when clicked**) plus **Show confirmation dialog on exit**.
   - Upgrades **`📍 Home Location:`** to a wide `380–480px` live auto-completing `LocationAutocompleteLineEdit` (`search_location_autocomplete()` powered by Open-Meteo Geocoding + AU Postcodes + built-in city list) and cleans up **`🌦️ Weather Display:`** labels (**`Radar Map + 7-Day Forecast`** / **`Text Forecast Only (No Radar Map)`**).
   - Adds the official **`#Fairybread` on Rizon IRC (`irc.rizon.net:+6697` / webchat)** live support link to the `Help` menu, `About Fairybread` dialog, `USER_GUIDE.md`, and `README.md`, along with bundled static visual help diagrams in `theme_assets/`.
4. **🔗 Live On-Screen External Agent IPC Bridge & Local-Path `[GENERATE_IMAGE path="..."]` Rendering (`fairybread_mcp.py`, `palace_theme.py`, `palace_gui.py`):**
   - External agent tool calls (`fairybread_ask_council`, `fairybread_generate_image`) push their prompts, multi-AI council deliberations, and rendered images live over `QLocalSocket` (`FairybreadPalaceDesktopSingleInstance_v1`) directly into the currently open Fairybread chat window, and `[GENERATE_IMAGE path="..."]` renders existing local PNG files inline immediately.
5. **🎨 Universal WCAG 4.5:1 Theme Contrast Engine, Dual-Stroke Checkbox Ticks (`✓`), Double-Quoted Voice Filter Lists & 3-Layer Rescue System (`palace_theme.py`, `voice_service.py`, `palace_config.py`, `palace_gui.py`, `fairybread_setup.iss`):**
   - Enforces automatic `>= 4.5:1` contrast guardrails across all 19+ built-in and custom themes (preventing white-on-white, black-on-black, or red-on-red text/buttons) and renders crisp dual-stroke (`✓`) checkbox tick marks on both dark and neon/light accent fills.
   - Adds the **`🛡️ Advanced Voice Input Filters & Commands`** sub-section under `Options → Voice & Audio` with 4 full-width `"..."` double-quoted editable boxes (**Physical Mic Noises** + On/Off toggle, **Spoken Filler Words** + On/Off toggle, **Words Never Filtered**, and **2+ Word Vocal Submit & Editing Commands**).
   - Adds 3-layer UI recovery: `Setup.exe` maintenance radio options (**Restore Default Theme Only** / **Restore All Default Settings**), `--restore-default-theme` / `--restore-default-settings` CLI flags, and **`Ctrl+Shift+Alt+R`** emergency in-app theme/settings rescue.

---

# Fairybread — Beta v0.95c (Win_x64) Changelog
**Release Date:** 2026-11-26
**Version:** `0.95c` (`0.95.3.0`)

## Summary of Changes in `v0.95c`
1. **🎙️ Live Voice Anti-Cutoff Barge-In, Interruption Sensitivity Slider (`0–100%`), Built-In Human Noise/Filler Filter & AI Self-Adjustment (`voice_service.py`, `voice_companion.py`, `orchestrator.py`, `palace_gui.py`):**
   - **Root-Cause Fix for Premature Voice Cutoffs:** Replaces the old hardcoded `220 ms` (`4 ticks @ lvl >= 18`) hair-trigger `stop_speaking()` barge-in check—which killed AI speech on any brief throat-clear, cough, sigh, chair creak, or `"um"` before transcription even ran—with sustained vocal-cadence gating (`compute_sensitivity_thresholds()`, defaulting to `35% Relaxed`: `lvl >= 37` sustained across `10 ticks / ~550 ms` with 1-tick syllable dip tolerance, scaling up to `lvl >= 52 / ~825 ms` at `0% Noise-Immune`). Also prevents short pre-buffer noise bursts (`< 50%` of sustained threshold) from firing phantom turns when TTS playback finishes.
   - **Built-In Human Vocal Noise & Filler Catalog (`BUILTIN_HUMAN_VOCAL_NOISES` + `is_unconscious_human_noise_or_filler()`):** Ships a 60+ entry catalog of unconscious human sounds—hesitation fillers (`"um"`, `"umm"`, `"uh"`, `"uhh"`, `"er"`, `"erm"`, `"ah"`, `"mm"`, `"hmm"`, `"mhm"`, `"uh-huh"`, `"huh"`), throat/mouth/breath noises (`"ahem"`, `"tsk"`, `"tut"`, `"pff"`, `"pfft"`, `"phew"`, `"ugh"`, `"oof"`, `"cough"`, `"sigh"`, `"sniff"`, `"yawn"`, `"groan"`, `"grunt"`, `"clears throat"`), bracketed/asterisk STT sound tags (`[cough]`, `(sighs)`, `*clears throat*`, `[blank_audio]`), and short `< 1.25s` Whisper acoustic noise hallucinations (`"thank you."`, `"thanks for watching."`, `"you"`). Unconscious noises are silently dropped in `VoiceCompanionWorker` without interrupting or triggering false AI turns.
   - **Interactive Sensitivity Slider & AI Voice-Control Tools (`[SET_VOICE_SENSITIVITY]` & `[ADD_IGNORED_NOISE]`):** Adds **`Interruption & Noise Sensitivity` (`0%–100%`)**, **`Ignore unconscious human noises, coughs, sighs & fillers`**, and **`Extra Ignored Noises / Words`** to **`Tools → Options → Voice & Audio → Section 3 (Microphone Input)`** with instant live hot-reload (`LiveAudioSession.reload_live_settings()`). Users can also tell any AI out loud (e.g., *"Lower your interruption sensitivity to 20% and ignore my ums and ahs"*), and the AI will move the slider and update the ignored-noise list automatically in real time.
2. **💻 Full `{ } Code` Implementation Inspection in Talk Mode (`voice_companion.py`):**
   - Fixes the bug where asking an AI in Talk Mode to *"Look at the code"* (with **`{ } Code`** turned ON) stripped all query words as stopwords and fell back to showing only the top 18 lines (`(header)` imports) of 3 files.
   - Expands the Talk Mode source budget from `4,800` chars to **`18,000` chars**, injects a complete **Codebase Symbol Map** (every module with its classes, functions, and line numbers), carries over recent voice-turn context so follow-ups like *"Look at the code for that"* resolve the active topic automatically, and extracts real implementation bodies (`_extract_significant_code_bodies()`, skipping import boilerplate) across the most recently modified and core modules.
3. **🔌 Option 3 — App & Service API Keys Vault (Jellyfin Media Server, TMDB, Plex, Home Assistant, GitHub, Brave & Custom Local/Web REST APIs) (`service_connectors.py`, `orchestrator.py`, `palace_gui.py`, `build_release.py`):**
   - Adds **`🔌 Option 3 — App & Service API Keys (Jellyfin, Media & Custom APIs)`** under **`Tools → Options (Alt+F12) → Providers → AI Keys & Models`** with presets for **🎬 Jellyfin Media Server** (`http://localhost:8096`), **🎞️ TMDB**, **📺 Plex**, **🏠 Home Assistant**, **🐙 GitHub PAT**, **🦁 Brave Search API**, and **3 Custom Service / Local API slots** (with selectable `Authorization: Bearer`, `X-Api-Key`, `X-Emby-Token`, or `?api_key=` auth).
   - Stores service keys encrypted in Fairybread's Windows DPAPI Vault (`credentials.json` under `service:<service_id>`) and executes `[JELLYFIN_STATUS]`, `[JELLYFIN_SEARCH query="..."]`, `[JELLYFIN_REFRESH]`, and `[SERVICE_API ...]` locally in Python so raw service API keys are never exposed in cloud LLM prompts.

---

# Fairybread — Beta v0.95b (Win_x64) Changelog
**Release Date:** 2026-11-26
**Version:** `0.95b` (`0.95.2.0`)

## Summary of Changes in `v0.95b`
1. **❖ Full DeepSeek V4.1-Flash & V4-Pro + Web Search/Fetch, Scanned-PDF OCR & Neural Voice (`palace_config.py`, `openai_provider.py`, `cost_service.py`, `voice_companion.py`, `search_service.py`, `attachment_service.py`, `voice_service.py`):**
   - Upgrades DeepSeek default to **`deepseek-flash`** (`DeepSeek-V4.1-Flash-1017` — 1M context, 384K max output, native image/vision input, `$0.15/1M` in · `$0.60/1M` out) and routes **Deeper Chat** (plus legacy `deepseek-reasoner` calls) to **`deepseek-v4-pro`** (`DeepSeek-V4-Pro-0813`).
   - Integrates DeepSeek **`POST /v1/tools/search`** and **`POST /v1/tools/fetch`** (clean Markdown extraction) into `search_service.py`, chains **`POST /v1/tools/ocr`** (`$0.225 / 1k pages`) ahead of Mistral OCR for scanned image-only PDFs, and adds **`DeepSeek Neural (stella / tide · ~$0.023/1k chars)`** (`POST /v1/tools/tts` 24 kHz PCM streaming) and **`POST /v1/tools/asr`** (`$0.058/hr`) to `voice_service.py`.
2. **📋 `Ctrl+V` & Right-Click Clipboard Picture Paste Fix (`palace_gui.py`):**
   - Fixes Python 3.13 / PySide6 `TypeError: QImage(QPixmap)` in `Composer.insertFromMimeData` by decoding `QPixmap.toImage()`, `QImage`, raw `image/png`/`image/jpeg`/`image/webp`/`image/gif`/`image/bmp` MIME buffers, and `QApplication.clipboard().image()` / `.pixmap()`; enables right-click **Paste** whenever the clipboard contains an image or local files; and forwards `Ctrl+V` / `Edit → Paste` from the read-only chat pane directly to the composer input box.

---

# Fairybread — Beta v0.95a (Win_x64) Changelog
**Release Date:** 2026-11-26
**Version:** `0.95a` (`0.95.1.0`)

## Summary of Changes in `v0.95a`
1. **▲ Universal Direct & OpenRouter Mistral Upgrade (`mistral_provider.py`, `palace_config.py`, `provider_loader.py`, `voice_service.py`, `attachment_service.py`):**
   - Upgrades direct Mistral default from `codestral-latest` to general-purpose **`mistral-medium-latest`** with profile-aware routing (`Light Chat` → `mistral-small-latest`, `Generalist`/`Work Mode` → `mistral-medium-latest`, `Deeper Chat` → `mistral-large-latest`, `Code AIs` → `codestral-latest`), native vision (`image_url`), Magistral thinking-chunk sanitization, and `403`/`404` model failover.
   - Adds **Mistral Voxtral** neural TTS (`voxtral-mini-tts-latest`) and microphone transcription (`voxtral-mini-transcribe-3`), plus automatic **Mistral OCR (`mistral-ocr-latest`)** fallback whenever a scanned image-only PDF extracts zero selectable text.
2. **🚦 Accurate Failure-Code Bottom-Bar Status Chips (`orchestrator.py`, `palace_gui.py`):**
   - Replaces catch-all `Limited` badges with exact HTTP/error classification: **`No Plan`** (amber `#d29922` for HTTP `402` / missing billing plan or zero balance), **`Auth Err`** (red `#f85149` for `401`/`403` bad/unauthorized keys), **`Bad Model`** (red `#f85149` for `404` retired/invalid models), **`Limited`** strictly for true `429`/`413` rate/size limits, and **`Failed`** for network/runtime errors.
3. **🎨 19 Built-In Themes, Bundled Picture Artwork & Recent-First Scrollable Picker (`palace_theme.py`, `palace_config.py`, `palace_gui.py`, `build_release.py`, `theme_assets/*.png`):**
   - Expands to 19 built-in themes with bundled high-resolution PNG artwork (`deep_ocean.png`, `royal_amethyst.png`, `velvet_rose.png`), widened `60%–96%` washout range (auto-activating at `82%` on picture-backed themes), and a recent-first scrollable 11-row `View → Theme` picker.
4. **📧 Email Settings Reorganization, Gmail `"recent"`/`"unread"` Search Fix & Plain-English Silent Tool Follow-Ups (`email_service.py`, `palace_config.py`, `orchestrator.py`, `synthesizer.py`, `palace_gui.py`):**
   - Reorganizes `Options → Email & Alerts` into `1. Email Account & AI Access` (with live status banner, `🔌 Test Connection`, and `📧 Send Test Email`) and `2. Optional Completion Alerts`; fixes Gmail `X-GM-RAW` natural-language `"recent"`/`"unread"` inbox queries; executes `[EMAIL_TEST]`, `[EMAIL_SEARCH]`, `[EMAIL_DRAFT]`, and confirmation-gated `[EMAIL_SEND]` tags silently with automatic synthesis follow-up; and defaults all agent replies to plain, non-technical everyday English unless technical depth is requested.
5. **🪟 Python 3.13 / PySide6 Dialog Close `[ ✕ ]` Button Fix (`palace_gui.py`, `setup_wizard.py`, `install_fairybread_beta.py`, `uninstall_fairybread.py`):**
   - Replaces `~Qt.WindowType.WindowContextHelpButtonHint` bitmask inversion (which cleared `WindowCloseButtonHint` in Python 3.13/Shiboken6 and disabled Win32 `SC_CLOSE`) with explicit `setWindowFlag(..., False)` calls so every dialog's top-right `[ ✕ ]` close button works natively.
6. **📖 Beginner-Friendly Setup Handbook & Unified Physical Distro License (`USER_GUIDE.md`, `LICENSE.txt`, `LICENSE.md`, `build_release.py`, `fairybread_setup.iss`):**
   - Overhauls `USER_GUIDE.md` with an uncluttered 2-path Recommended First Setup (Free smoke test with honest limitations vs OpenRouter + Graphics + 1 Top-Tier Voice Engine), plain-English *"What Do I Say?"* prompt table, 15-provider and 9-voice comparison tables (including Anthropic anti-roleplay notes), bottom-bar chip guide, and bug-reporting instructions.
   - Ships both plain-text `LICENSE.txt` (wired to Inno Setup's `LicenseFile=` screen) and `LICENSE.md` in all distros with updated 2-seat / 3+ seat commercial terms, anti-bypass restrictions, contributor grant, GNU LGPLv3 (`PySide6`) notices, third-party API disclaimer, and South Australia governing law.

---

# Fairybread — Beta v0.95 (Win_x64) Changelog
**Release Date:** 2026-11-25
**Version:** `0.95` (`0.95.0.0`)

## Summary of Changes in `v0.95`
1. **🧭 LibreOffice-Style 7-Tab Menu Bar & Expandable `Options — Fairybread` Tree (`palace_gui.py`, `palace_theme.py`):**
   - Replaces scattered menu/toolbar clutter with a clean 7-tab desktop menu bar (`File  Edit  View  Council  Audio  Tools  Help`), keeping `Audio` as a dedicated top-level menu and `Tools → Options… (Alt+F12)` as the single doorway to settings.
   - Reorganizes `Options — Fairybread` into an expandable hierarchical tree (`▾ Fairybread`, `▾ Council` including `Response Timing`, `▾ Providers`, `▾ Voice & Audio`, `▾ Image Engine`, `▾ Memory Palace`) with neutral desktop palette styling, `[ Help ]` + `[ Reset Page ] [ Cancel ] [ Apply ] [ OK ]` footer, and plain-English `External Apps (MCP)` badges/tooltips.
2. **🧠 Single Auto-Saving `Living Profile…` (`palace_gui.py`, `memory_service.py`):**
   - Consolidates all Living User Profile access into one `Living Profile…` button under `Options → Memory Palace → Memory & Profile` (removing duplicate buttons from `Tools` and the right-hand `Memory` panel) and automatically saves open direct edits on window close so agent-updated and user-edited profiles stay 100% synchronized.
3. **⚡ Response Timing Presets, Arrival-Order Dispatch & Plain-English Failure Tooltips (`palace_config.py`, `dispatcher.py`, `orchestrator.py`, `palace_gui.py`):**
   - Adds `Quick (60s / 0s / 30s)`, `Standard (180s / 120s / 90s)`, and `Deep (300s / 240s / 90s)` phase ceilings (`straggler_grace_sec: 0`), 15s connection handshakes, live `on_activity` heartbeat tracking, arrival-order result recording, and greyed-out failed agent chips with plain-English `What went wrong:` / `How to fix:` hover tooltips.
4. **🎨 4 New WCAG-AAA Themes & HiDPI Washed-Out Background Engine (`palace_theme.py`, `palace_config.py`, `palace_gui.py`):**
   - Adds `Deep Ocean Abyss` (dark blue & ocean), `Royal Amethyst` (purple), `Velvet Rose` (dark pink), and `Sakura Silk` (soft light pink), plus a 60-FPS HiDPI pre-baked `75%–96%` washed-out background picture engine across Chat, Left Sidebar, and Memory panels.
5. **🎙️ Low-Latency Voice Mode, `{ } Code` Voice Inspection & Windows Compliance (`voice_companion.py`, `voice_service.py`, `voice_visualizer.py`, `setup_wizard.py`, `palace_gui.py`):**
   - Eliminates Voice Mode barge-in lock inversion, fixes instant live 3D Avatar shape/palette switching, wires `{ } Code` local Python source lookup into both `Talk Only` and Live Voice Mode, adds persistent TLS pools + `950 ms` silence cutoff + low-latency reasoning for snappy voice replies, ensures all configured AIs stay active after every run & on `+ New Conversation`, and enforces native Windows `[ □ ] [ ✕ ]` / `Esc` / `Cancel` compliance across all dialogs.
6. **📎 Unlimited Multi-Batch Attachments, Clean Daylight Contrast, First-Ask Drawing & OpenAI Retirement Failover (`attachment_service.py`, `openai_provider.py`, `gemini_provider.py`, `orchestrator.py`, `palace_theme.py`, `palace_gui.py`):**
   - Removes per-turn attachment count caps, improves Clean Daylight theme readability, rescues `[GENERATE_IMAGE]` tags for reliable first-ask image rendering, removes false autopatch notices, and adds automatic OpenAI model retirement failover (`gpt-5` / `o3` → `gpt-6.2-sol` / `gpt-6-luna` / `gpt-6.2-astra`).
7. **🎯 Exclusive Solo-AI Menu Selector & Full Mistral via OpenRouter (`palace_gui.py`, `palace_config.py`, `provider_loader.py`, `cost_service.py`):**
   - Separates `Choose AIs ▾` / `Council` menu selection into structured sections (`Profiles & AI Squads`, `Multi-AI Selection`, `Solo AI`) where clicking an individual AI selects **only** that 1 AI in `Direct` (1-round) mode and updates the pill immediately, while keeping the bottom `Agents:` bar chips as quick individual on/off switches.
   - Upgrades OpenRouter presets and routed Mistral seats from narrow `Codestral` to **full general-purpose Mistral** (`mistralai/mistral-medium-3.1` on Balanced, `mistralai/mistral-large-2411` on Flagship, `mistralai/mistral-small-3.1-24b-instruct:free` on Free), while reserving `Codestral` (`mistralai/codestral-2508`) as an automatic override for `💻 Code AIs`.

---

# Fairybread — v0.94 (Win_x64) Changelog
**Release Date:** 2026-11-23
**Version:** `0.94` (`0.94.0.0`)

## Summary of Changes in `v0.94`
1. **🎨 OpenAI Flagship Graphics & Pixel-Anchored Editing (`palace_config.py`, `cost_service.py`, `openai_provider.py`, `gemini_provider.py`, `orchestrator.py`, `palace_theme.py`, `palace_gui.py`):**
   - Defaults image generation to OpenAI **`gpt-image-2.6-sunburst`** (flagship) and **`gpt-image-2.6-flare`** (fast drafts), with **`chatgpt-image-latest`**, **`openrouter:openai/gpt-5.4-image-2`**, Google **`gemini-3-pro-image`** / **`gemini-3.1-flash-image`**, and FLUX fallbacks, selectable in **Settings → ⚡ Agent Defaults**.
   - Adds 3 configurable pipeline modes (`single_vision`, `direct`, `prompt_duo`), pixel-anchored prior-render & multi-reference `image[]` editing, visual critique follow-up routing, OpenRouter Chat Completions `image_url` support with plain-text fallback retry, secret-redacted HTTP error bodies in `image_diagnostics.log`, and updated render costs (`flux-1-schnell`, `openai/gpt-5-image-mini`).
2. **🧠 Two Chat Profiles (`Light Chat (Free / Fast)` vs. `Deeper Chat (Paid — Reasoning & Long)`) (`palace_config.py`, `dispatcher.py`, `orchestrator.py`, `palace_gui.py`):**
   - Adds configurable `context_depth` (`standard` 12K / `deep` 36K / `extended` 64K) and per-profile `model_overrides` with automatic Direct API ↔ OpenRouter slug translation (`resolve_profile_model_override()`).
3. **◎ Optional 3-Mode 3D Audio-Reactive Voice Avatar (`voice_visualizer.py`, `voice_service.py`, `palace_gui.py`, `build_release.py`):**
   - Adds **Off / Windowed / Full Screen Stage** geometric hologram visualizer (`6` shapes, palette presets, real-time TTS FFT audio telemetry, autohide dock, and tray/close cleanup).
4. **⚙ Scrollable Auto-Save Settings & Windows 11 SpinBox Fix (`palace_theme.py`, `palace_gui.py`):**
   - Fixes overlapping up/down arrows on `QSpinBox` under Windows 11 and makes Settings pages scroll smoothly with viewport-clamped auto-save.
5. **💬 Natural Tangents, Humor Calibration & Deduplication (`palace_config.py`, `search_service.py`, `dispatcher.py`, `synthesizer.py`, `orchestrator.py`, `voice_companion.py`, `palace_gui.py`):**
   - Adds configurable **Humor** calibration (`No Humor` / `Minimal` / `Average` / `High Humor`) across Chat and Talk Mode, negated draw-intent guard, scoped autopatch confirmation, 1-AI casual banter fast-path, and inline history deduplication.
6. **🌦️ Weather Radar Map Geocoding & Headless Bitmap HUD Fixes (`search_service.py`):**
   - Expands `_WEATHER_STOPWORDS`, anchors place candidates on prepositions, rejects phonetic geocoding mismatches, fetches radar tiles across 6 concurrent workers, and adds a thread-safe 5×7 bitmap HUD fallback when Pillow/`QFont` is unavailable.
7. **🧭 Setup Wizard First-Run Fix, External CLI Path Detection & Audit Fixes (`credential_store.py`, `setup_wizard.py`, `palace_gui.py`, `local_cli_provider.py`, `catalog_sync.py`, `fairybread_mcp.py`):**
   - Implements missing `CredentialStore.list_providers()`, restricts Setup Wizard auto-launch to fresh installs with zero configured AI agents (`has_any_configured_ai_agents()`), persists dismissal via `setup_wizard_completed`, and excludes non-billing `email_connector` from Spend & Billing.
   - Detects CLIs in `%USERPROFILE%\.local\bin` and `%APPDATA%\npm` (plus inline install hints and **🔄 Re-scan CLIs** button), and fixes missing imports/path unpacking in `catalog_sync.fetch_openrouter_live_catalog()` and `fairybread_mcp.cleanup_external_mcp_for_dir()`.

---

# Fairybread — v0.93 (Win_x64) Changelog
**Release Date:** 2026-11-22
**Version:** `0.93` (`0.93.0.0`)

## Summary of Changes in `v0.93`
1. **🧭 Guided Setup Wizard & Selective Backup Restore (`setup_wizard.py`, `backup_service.py`, `palace_gui.py`):**
   - Added `GuidedSetupWizardDialog` with workflow usage profiles (*Light Chat & Research*, *Assignments & Writing*, *Coding*, or *Everything*), a clickable tick-off API key checklist, and first-run + Settings re-launch (`Settings → Launch Setup Wizard…`).
   - Added independent selective backup restore (`restore_credentials`, settings, and memory) in both Setup Wizard and Settings.
2. **🌐 All-in-One Hybrid OpenRouter Hub (`palace_config.py`, `providers.py`, `openai_provider.py`, `provider_loader.py`, `catalog_sync.py`, `voice_service.py`):**
   - Single DPAPI `openrouter` key auto-fills unconfigured Council seats across `free`, `balanced`, and `flagship` preset tiers while keeping direct provider keys at top priority.
   - Added exact `usage.cost` extraction, `/api/v1/credits` + `/api/v1/models` live syncing, and OpenRouter image/audio fallback with `.cost` sidecar badges.
3. **💵 3-Layer Live Cost Tickers (`cost_service.py`, `setup_wizard.py`, `palace_gui.py`):**
   - Added `GlobalBillingLedger` (`billing_ledger.json`) with cumulative & per-provider resettable spend dashboard (`SpendBillingDialog`, clickable bottom spend bar), per-picture cost badges, and live ongoing Voice Mode cost badge in `composer_live_bar`.
4. **🌦️ Live Weather Radar Map (`search_service.py`, `palace_theme.py`, `orchestrator.py`, `voice_service.py`):**
   - Enriched `fetch_live_weather_bundle()` and `render_live_weather_map_png()` (RainViewer `z=7` precipitation radar + CartoDB Dark Matter `z=7` + Open-Meteo UV, gusts, sunrise/sunset, 12h hourly, and 7-day forecast) with Pillow + `PySide6.QtGui.QImage` fallback, inline `[WEATHER_MAP]` card rendering, and speech stripping.
5. **🏛️ Free-Agent Local Memory Fast-Recall (`$0.00`) (`memory_service.py`, `orchestrator.py`):**
   - Added `find_high_confidence_local_recall()` so high-confidence local SQLite matches skip paid web search and route 1 round to free-tier agents (`$0.00`), with explicit `"recheck with full council"` bypass.
6. **💬 Natural Conversational Synthesizer, Steer/Queue & Zero-Clipping Status Chips (`synthesizer.py`, `dispatcher.py`, `orchestrator.py`, `palace_gui.py`):**
   - Passed `personalization_context`, compact user profile summary, `conversational_scale`, and multi-turn `history_messages` into `PalaceSynthesizer`, plus a 1-voice fast-path for brief casual banter.
   - Added pure **Steer / Queue** composer dropdown (`busy_submit_mode`) and context/reasoning-aware straggler cutoff scaling with honest amber `Cutoff`/`Timeout` chips and width-balanced zero-clipping agent bar layout.
7. **📦 64-Bit Inno Setup `Update only` Hot-Reboot Installer, MSIX & Contributors (`fairybread_setup.iss`, `build_release.py`, `palace_config.py`, `palace_gui.py`):**
   - Updated version to `0.93` (`0.93.0.0`), added default `Update only` installer option + `/UPDATEONLY` silent relaunch, Ed25519 + SHA-256 verification (`integrity_manifest.json`, `SHA256SUMS.txt`, `verify.html`), Microsoft Store MSIX packaging (`0.93.0.0`), 1-click in-app update download dialog, and `Community Contributors` in About.

---

# Fairybread — Beta v0.92e (Win_x64) Changelog
**Release Date:** 2026-11-22
**Version:** `v0.92e_beta_Win_x64`

## Summary of Changes in `v0.92e`
1. **🗑️ Microsoft-Guidelines-Compliant Uninstaller & Windows Installer Upgrade (`uninstall_fairybread.py`, `install_fairybread_beta.py`, `fairybread_icon.ico`):**
   - Replaced the old 4-line uninstaller stub with a complete standalone uninstaller ([uninstall_fairybread.py](uninstall_fairybread.py)) supporting interactive GUI confirmation (`UninstallString` via `pythonw.exe`) and non-interactive silent uninstall (`QuietUninstallString` with `--quiet`, `/S`, and optional `--purge-data`), plus automatic UAC elevation for `Program Files` / `HKLM` installs.
   - Tracks installations via `install_manifest.json` so uninstall stops only processes running inside that exact install folder, removes all installed files + Desktop/Start Menu `.lnk` shortcuts + `HKCU`/`HKLM` (64-bit) Uninstall registry entries, removes only matching External Agent Bridge (MCP) links (without breaking sibling Fairybread installs), preserves user data (`%LOCALAPPDATA%\Palace`) by default with explicit opt-in purge, and uses a detached `%TEMP%` self-delete + `MoveFileExW` fallback to remove the folder cleanly with zero leftovers.
   - Added multi-resolution `fairybread_icon.ico` (`16, 32, 48, 64, 128, 256 px`), full Windows *Settings → Apps* (`ARP`) registry metadata (`EstimatedSize`, `InstallDate`, `QuietUninstallString`, `URLInfoAbout`, `HelpLink`, `Comments`, `DisplayIcon` → `.ico`, `NoModify=1`, `NoRepair=1`), UAC elevation check in `install_fairybread_beta.py`, and scoped `QFrame` installer cards.

---

# Fairybread — Beta v0.92d (Win_x64) Changelog
**Release Date:** 2026-11-22
**Version:** `v0.92d_beta_Win_x64`

## Summary of Changes in `v0.92d`
1. **✍️ Native Windows Live Spellcheck & Right-Click Suggestions (`spellcheck_service.py`, `palace_config.py`, `palace_gui.py`):**
   - Added zero-dependency native Windows Spell Checking COM integration (`MsSpellCheckingFacility.dll` / `ISpellCheckerFactory` via `ctypes`, preferring `en-AU` with `en-US`/`en-GB` fallback).
   - Added `SpellCheckHighlighter` (`SpellCheckUnderline` red squiggles, skipping the word currently under your cursor while typing) and `Composer.contextMenuEvent()` top-of-menu spelling suggestions, **Add to Dictionary**, and **Ignore Word**, while skipping `/commands`, `@mentions`, URLs, file paths, `snake_case`/`camelCase` tokens, acronyms, inline backticks, and built-in domain terms (`Fairybread`, `DeepSeek`, `Jellyfin`, etc.).
   - Added persistent `spellcheck_enabled` setting (`DEFAULT_UI_SETTINGS`, default `True`) and Settings → General toggle.
2. **📦 Backup & Restore + Settings Card Border & Width Cleanup (`palace_gui.py`):**
   - Scoped all 17 Settings `QFrame` cards via `_style_settings_card()` (`QFrame#<objectName>`) with layout margins so plain child `QLabel`s (`Normal Mode Cap:`, `100 MB`, `Unlimited`, etc.) no longer inherit dark bordered boxes.
   - Placed `Fairybread Storage Folder:` above its input row so the full folder path displays without clipping, narrowed the cap edit box (`165 px → 115 px`), and trimmed Backup & Restore action buttons (`Browse…`, `🚚 Move Data`, `💾 Save As…`, `🔍 Open`, `🗑 Delete`, `↻ Refresh`, `📦 Backup (.zip)…`, `♻ Restore (.zip)…`, `↺ Reset Defaults…`) for zero clipping at `960×720`.
3. **💬 Chat Sidebar Topic Row Spacing (`+1 px`) (`palace_gui.py`):**
   - Bumped `refresh_sessions()` sidebar `session_list` row heights by `+1 px` (`23 px` sessions, `24 px` projects, `21 px` empty placeholders, `22 px` section/archived headers).

---

# Fairybread — Beta v0.92c (Win_x64) Changelog
**Release Date:** 2026-11-22
**Version:** `v0.92c_beta_Win_x64`

## Summary of Changes in `v0.92c`
1. **🎙️ Deepgram Flux (`/v2/speak`) + All 89 English Voices in Contextual Dropdown (`voice_service.py`, `cost_service.py`, `palace_gui.py`):**
   - Added all **89** English Deepgram voices to `DEEPGRAM_TTS_VOICES`: **36 Flux** voices (defaulting to Sienna `flux-sienna-en`, plus Hannah, Kit, Alexis, Cliff, Cole, Colin, Gemma, Haley, Sharon [AU], etc.), **41 Aura-2** voices (including Hyperion [AU] & Theia [AU]), and **12 Aura-1** voices.
   - Upgraded `_stream_deepgram_pcm()` to route `flux-*` voices to `https://api.deepgram.com/v2/speak` with clamped `speed` (`0.5`–`1.5`) and `expressivity` (`-2` Calm to `+2` Animated), while keeping `aura-*` / `aura-2-*` on `/v1/speak`.
   - Made **Settings → Voice & Audio** contextually swap the **Voice Character** dropdown (`voice_name_combo`) per speaking engine, enabled **↻ Refresh Voices** (`fetch_remote_tts_voices`) live fetching from Deepgram `/v2/models` + `/v1/models`, added the contextual **Flux Expressivity** control (visible only for Deepgram, enabled for `flux-*`), and added `deepgram:flux` (`$0.030` / 1k chars) cost metering.
2. **🧠 Memory Retrieval & Personalisation Overhaul (`memory_service.py`, `bootstrap.py`, `palace_config.py`, `orchestrator.py`, `palace_gui.py`):**
   - Upgraded memory context injection to a two-stage `7500`-char budget (`Stage A` personalization + compact summary + top 4 durable facts `<= 3400` chars; `Stage B` up to 6 hybrid hits + 3 substantive recent exchanges), fixing the `4000`-char and standing-fact starvation that previously crowded out `memory.db` query results.
   - Added hybrid FTS5 + 128-d local vector cosine search, AU-English/casual synonym expansion, composite scoring (`relevance + recency + importance + project scope`), contradiction supersession (`active=0` + `superseded_by`), duplicate confirmation deduplication, canonical 4-section profile category normalization, trivial voice filler filtering, and computed Tone Vector + Speech Grammar prompt alignment (`flattery: 0.00`).
3. **💬 Chat Bubble & Sidebar Line Spacing Refinements (`palace_gui.py`):**
   - Removed mismatched `line-height:1.48` on user chat bubbles and `line-height:1.6` on the assistant wrapper so user input bubbles and AI replies render at identical natural Qt line spacing.
   - Tightened left sidebar topic row heights (`22px` sessions, `23px` projects, `20px` empty placeholders) with proportional `18×18` hover pin/menu hitboxes.

---

# Fairybread — Beta v0.92b (Win_x64) Changelog
**Release Date:** 2026-11-21
**Version:** `v0.92b_beta_Win_x64`

## Summary of Changes in `v0.92b`
1. **💬 Antigravity-Style Sidebar Discussion & Project Controls (`palace_gui.py`, `session_store.py`):**
   - Added hover **`⋮`** action menus and vector **`📌` Pin / `+` New Discussion** buttons directly inside the sidebar (`SidebarSessionList` + `SidebarItemDelegate`), plus full context-menu controls: **Rename**, **Pin / Unpin**, **Mark Read / Unread**, **Copy** (Title or Full Transcript), **Duplicate Discussion**, **Move to Project**, **Archive / Unarchive** (with collapsible `Archived (N)` drawer), and **Delete** (backed by disk-merge deletion guards in `SessionStore`).
   - Added the animated **2×2 4-dot active working spinner** on running discussions and the **blue unread indicator dot** (`#3b82f6`) for unread/completed background discussions (cleared automatically on selection).
2. **📬 Agent Mail `READ` / `UNREAD` Controls & Orchestrator Fixes (`idle_service.py`, `palace_gui.py`, `orchestrator.py`, `search_service.py`, `context_service.py`, `memory_proposal_service.py`):**
   - Added explicit `● [UNREAD]` / `✓ [READ]` row indicators, status pill badge, **`Mark Unread / Mark Read`** toggle (with auto-read suppression), and **`✓ Read All`** action bar in Agent Mail with zero UI clipping at `1024×700` and `1120×740`.
   - Fixed `detect_organic_turn_intents()` so read-only/advisory audits cannot hijack auto-patch mode, switched `orchestrator.py` & `palace_gui.py` dispatch compatibility to `inspect.signature` filtering instead of broad `except TypeError:`, added thread-safe locking in `ContextService`, safe `LOCALAPPDATA` fallbacks, and `PalaceRunResult.peer_rounds` contributor/answer fallback.
3. **⚡ Performance & Reliability Hardening (`dispatcher.py`, `memory_service.py`, `palace_theme.py`, `attachment_service.py`, `voice_service.py`, `backup_service.py`, `palace_ouroboros.py`, `palace_config.py`, `palace_watchdog.py`):**
   - Added `<= 0.15s` cancel-event response in `ProviderDispatcher`, batched SQLite `memories_blob` hydration (`_hydrate_rows_batch`) eliminating N+1 per-turn queries, thread-safe `QImage` SVG prewarming, mtime-validated Markdown/theme caches, and single-read attachment & snapshot hashing.
   - Enforced `max_retries=0` & explicit timeouts across Groq/Cerebras/OpenAI/Gemini/Cohere clients, ZipSlip symlink & path-traversal validation on backup restores, atomic locked handoff/crash writes, Cartesia/Groq Orpheus voice guards, and `Name LIKE 'python%'` + PID exclusions in watchdog termination.

---

# Fairybread — Beta v0.92a (Win_x64) Changelog
**Release Date:** 2026-11-20
**Version:** `v0.92a_beta_Win_x64`

## Summary of Changes in `v0.92a`
1. **⚖ Corrected `About Fairybread` License Text (`palace_gui.py`, `test_palace_gui.py`):**
   - Replaced the inaccurate `Open-Source / Source-Available Donationware` wording in **Help → About Fairybread** with the exact **Proprietary Source-Available Donationware (NOT Open Source)** copyright and licensing terms from `LICENSE.md`, guarded by regression assertions.
2. **🎨 Fixed Graphics Prompt-Optimization → Image Engine Handoff (`orchestrator.py`, `synthesizer.py`, `palace_config.py`, `palace_gui.py`, `test_pipeline_and_autopatch.py`):**
   - Expanded contextual visual follow-up detection so photographic/style/framing refinements (`"more photo realistic please"`, `"still hyper realistic"`, `"3:2"`, `"too cgi"`, etc.) stay inside the 2-AI **Prompt Duo** and emit 1 updated high-resolution `[GENERATE_IMAGE ... quality="high"]` master rather than dropping into generic multi-round text deliberation.
   - Clarified in prompt rules and `DEFAULT_PROVIDER_PROFILES` that active specialists act as **Prompt Optimizers** whose `[GENERATE_IMAGE prompt="..."]` tags are executed automatically by Fairybread's Python Image Engine (`gemini-3-pro-image` / `gemini-3.1-flash-image` / `gpt-image-2` / `FLUX-1-dev`) — preventing `[PASS]` handoffs to Gemini.
   - Fixed the broken `^\[PASS\]\b` regex bug in `is_pass_or_defer_text` / `PalaceSynthesizer` (`]` followed by space/dash never matched `\b`), required a populated `prompt="..."` attribute to treat a `[GENERATE_IMAGE]` mention as executable, skipped redundant primary retries on `429`/rate-limit/timeout errors, and passed an explicit active Prompt Optimizer failover directive to fallback specialists.
   - Widened the composer `/ Commands ▾` button (`88px` → `98px`) so its leading `/` never clips on Windows Segoe UI.

---

# Fairybread — Beta v0.92 (Win_x64) Changelog
**Release Date:** 2026-11-20
**Version:** `v0.92_beta_Win_x64`

## Summary of Changes in `v0.92`
1. **🛡 AI Access Permissions & Unlimited Write Exclusion List (`access_policy.py`, `workspace_tools.py`, `palace_gui.py`, `orchestrator.py`, `idle_service.py`):**
   - Added Antigravity-style execution modes (`Request Review`, `Default`, `Auto`, `Turbo`) in Settings and via the composer **`🛡 <Mode> ▾`** pill with an inline **Approve / Reject** banner above the composer.
   - Added an unlimited **Write Exclusion List** (empty by default, with a per-row **Include Subdirectories** checkbox) enforced deterministically on top of every mode — including `Turbo` and `[IDLE_PATCH]` self-modification — using `Path.resolve()` checks and Windows `GetLogicalDrives()` drive enumeration.
   - Consolidated workspace access controls under **AI Access Permissions**, removed developer-specific UI copy, and added `[FILE_LIST]`, `[FILE_READ]`, `[FILE_WRITE]`, `[FILE_PATCH]`, and `[RUN_CMD]` project workspace tools.
2. **🔗 External Agent Bridge (MCP) — Foreman Mode vs. Council Member Mode (`fairybread_mcp.py`, `local_cli_provider.py`, `provider_loader.py`, `palace_cli.py`, `palace_gui.py`):**
   - Redesigned **Settings → External Agent Bridge (MCP)** with 4 platform cards (**ChatGPT Desktop / Codex CLI**, **Google Antigravity**, **Grok (xAI Build CLI / Grok Bot)**, **Claude Desktop / Claude Code CLI**), built-in mode guide, and mutually interlocked **Foreman Mode** vs. **Council Member** switches to prevent feedback loops (`FAIRYBREAD_MCP_DEPTH` guard + `stdout` isolation + `pythonw.exe` → `python.exe` resolution + live **`🧪 Test MCP Bridge`** check).
   - Added atomic `.fairybread.bak` + `tomllib`-validated TOML and JSON config merge/unlink writers and local CLI Council Member wrapping (`LocalCLIProvider`).
3. **🔄 Live Model/Pricing Catalog Auto-Sync & Update Notification Pill (`catalog_sync.py`, `palace_gui.py`):**
   - Added zero-telemetry startup sync against `https://fairybread.me/feed/catalog.json` (`ETag` + 6h cache, offline fallback) refreshing token/voice/image rate tables and suggested model lists without touching user picks.
   - Added Antigravity-style top-bar **`⬆ v... — Update`** pill, **`Help → Check for Updates & Refresh Model Rates…`**, and SHA-256-verified installer downloads.
4. **↺ Fail-Safe Restore Default Settings & VLC-Style Pre-Upgrade Backup Installer (`palace_config.py`, `install_fairybread_beta.py`):**
   - Added **`↺ Restore Default Settings…`** in both the **Settings** menu and **Backup & Restore**, automatically saving a timestamped pre-reset JSON snapshot while protecting Memory Palaces, chats, DPAPI API keys, and (by default) Write Exclusions and MCP links.
   - Upgraded the Windows installer with automatic pre-upgrade ZIP backups (`pre_upgrade_backups/`), safe upgrades on existing Fairybread folders, and VLC-style defaults preserving settings, API keys, and Memory Palaces (even for custom non-`Program Files` installs).

---

# Fairybread — Beta v0.9.1g (Win_x64) Changelog
**Release Date:** 2026-11-19
**Version:** `v0.9.1g_beta_Win_x64` (Minor Letter Iteration `g` of `v0.9.1`)

## Summary of Changes in `v0.9.1g`
1. **🎙️ Talk Mode Only & Persistent Voice History (`voice_companion.py`, `context_service.py`, `palace_gui.py`):**
   - Added **Talk Mode Only (Fast Voice Chat · No Council)** to the top of the Mode / Choose AIs menu (compact pill badge `🎙️ Talk Only  ▾` so zero controls clip).
   - Routes both spoken and typed messages strictly to 1 low-latency non-reasoning AI (`groq` -> `deepseek-chat` forcing off `deepseek-reasoner` -> `gemini-4-hydrogen`/`2.5-flash` -> `openai` -> `cerebras`) without JSON router wrappers, council deliberation, tools, or accidental background delegation.
   - Persists Voice Companion & Talk Mode turns into `SessionStore` (`speaker_id="voice_companion"`, `phase="voice_chat"`) so switching modes or adding agents mid-conversation carries over full spoken context seamlessly.
   - Escaped Qt mnemonic `&` characters (`&&`) across the Choose AIs / Squads menu so `&` renders properly on every entry.
2. **Graphics Draft-Selection, 1-Retry-Before-Downgrade & Verbose `[PASS]` Failover (`palace_theme.py`, `orchestrator.py`):**
   - Recognized bare and natural draft picks (`1`, `2`, `3`, `#1`, `go with 2`, `first one`, `mix 1 and 3`) as `direct_draw` visual turns when prior drafts exist in session history, instructing graphic specialists to emit the full-resolution master immediately.
   - Added a **1-retry-before-downgrade policy scoped strictly to graphics** on both the primary image engine (`generate_ai_image_to_png`) and the primary graphic prompt specialist (`orchestrator`), retrying transient misses once before dropping to lower-priority/fallback engines while skipping retry immediately on permanent auth/quota/safety errors.
   - Updated `_is_silent_pass_or_defer()` to catch verbose `[PASS] — ...` messages, filtered `[PASS]` replies out of synthesis, enabled failover when peers only `[PASS]` or fail, and added a deterministic Draft #N master upgrade backstop if all specialists fail or `[PASS]`.

---

# Fairybread — Beta v0.9.1f (Win_x64) Changelog
**Release Date:** 2026-11-19
**Version:** `v0.9.1f_beta_Win_x64` (Minor Letter Iteration `f` of `v0.9.1`)

## Summary of Changes in `v0.9.1f`
1. **Live Multi-Modal Conversation Cost Meter (`cost_service.py`, `providers.py`, `orchestrator.py`, `palace_gui.py`):**
   - Added real API token extraction (`input_tokens`, `output_tokens` from `usage` / `usage_metadata`) across OpenAI, Gemini, DeepSeek, Groq, Qwen, Mistral, Cerebras, Cohere, and Voice Companion turns via `extract_sdk_usage_tokens()`.
   - Metered all four cost buckets incrementally in real time as calls finish: (1) Chat / Council / Synthesizer / Voice Companion LLMs using per-model pricing, (2) Neural TTS duration from actual spoken PCM bytes, (3) Speech-to-Text WAV duration (`whisper-large-v3-turbo`, `whisper-1`, Gemini), and (4) Network image renders (`gemini-3-pro-image`, `gemini-3.1-flash-image`, `gpt-image-2`, `flux-1-dev`).
   - Wired live updates into the bottom status bar (`Tokens: ... · Conv: ~$...`) with a detailed hover tooltip breakdown (Chat LLMs, Voice TTS + Mic, Images, Last Step, By Provider) and per-session persistence in `SessionStore` (`session_store.py`).

---

# Fairybread — Beta v0.9.1e (Win_x64) Changelog
**Release Date:** 2026-11-19
**Version:** `v0.9.1e_beta_Win_x64` (Minor Letter Iteration `e` of `v0.9.1`)

## Summary of Changes in `v0.9.1e`
1. **Streaming Human Neural Voice & Always-On Voice Companion (`voice_service.py`, `voice_companion.py`, `palace_gui.py`):**
   - Replaced legacy SAPI-5-only PowerShell TTS with direct 24 kHz 16-bit mono PCM streaming (`_WaveOutStream` via `winmm`) defaulting to **Warm American** (`tts_engine="auto"`, primary `coral`, fallback Gemini `Kore`, `voice_style="warm_american"`, `1.0x` speed).
   - Automatic fallback chain across OpenAI `gpt-4o-mini-tts` (streaming PCM + accent/tone instructions) -> Gemini Neural TTS (`gemini-3.8-flash-lite-tts` / `gemini-3.8-flash-tts` / `gemini-2.5-flash-preview-tts`) -> Windows System SAPI 5.
   - Added independent **Conversational Voice Companion** (`VoiceCompanionWorker`, `VoiceSummaryWorker`) so Live Voice Mode keeps talking naturally (~1–2s response) while delegating complex image/code/research tasks to the AI crew in the background, supporting spoken mid-run live steering (`steer`) and concise spoken completion summaries, with anti-echo microphone gating.
   - Upgraded **Settings → Voice & Audio** with Voice Engine selector, dynamic Primary Voice & Fallback Gemini Voice dropdowns, Accent & Style presets, Custom Tone Note, Speaking Speed slider, Speaker Volume, Test/Stop controls, and Companion toggles.
2. **Agent Defaults Control Panel & Organic Intent (`palace_config.py`, `search_service.py`, `orchestrator.py`, `palace_gui.py`):**
   - Added `Settings → Agent Defaults` (`approval_policy` with `auto_deploy`, `sandbox_mode`, `web_search_default`, `output_detail`, `reasoning_summary`, `synthesizer_mode`, `smart_routing`, `provider_timeout_sec`, `straggler_grace_sec`).
   - Added `detect_organic_turn_intents()` so natural phrasing (e.g. *"no need to ask for approval"*, *"keep it short"*) and scoped self-modification work without `/` switches.
3. **Gemini 4 Neon, Multimodal Vision, 2-Provider Graphics Duo & Speed/Scale Optimizations:**
   - Default Gemini model updated to `gemini-4-neon`; real multimodal PNG byte dispatch added across `dispatcher.py`, `gemini_provider.py`, and native `openai_provider.py`.
   - Default 2-provider Graphic Prompt Duo (`gemini` + `openai`) with parallel 3-draft rendering (`prewarm_generated_images()`), primary + fallback image engines (`gemini-3-pro-image` / `gemini-3.1-flash-image` / `gpt-image-2` / `flux-1-dev`), and Windows attachment archival fix (`attachment_service.py`).
   - Dedicated fast synthesizer (`auto_fast`), smart intent routing, `45s` per-provider timeouts + straggler quorum cutoff, bounded markdown/message LRU caches, and chunked tail-seek session loading (`context_service.py`).

---

# Fairybread — Beta v0.9.1d (Win_x64) Changelog
**Release Date:** 2026-11-19
**Version:** `v0.9.1d_beta_Win_x64` (Minor Letter Iteration `d` of `v0.9.1`)

## Summary of Changes in `v0.9.1d`
1. **Hardwired Edition Gate (`FAIRYBREAD_EDITION = "public"` vs `"developer"`):**
   - **Public (non-Dev) Edition** still includes Experimental Mode (Free Talk lounge, Shared Experimental Memory, Agent Mail), but **live code self-modification (`/autopatch`, `[IDLE_PATCH]`, `⚡ Live Patch`, and source-mirror writing) is hardwired OFF** in code (`palace_config.py`, `idle_service.py`, `orchestrator.py`, `palace_gui.py`).
   - Public installers physically omit `palace_ouroboros.py`, `palace_watchdog.py`, `palace_promote.py`, and `test_*.py` so public installs cannot fork themselves or bypass restrictions.
   - Public users see clear notices in Settings, About, README, User Guide, and `fairybread.me` explaining why self-patching is disabled in non-Dev builds and inviting them to post proposed patches to **https://fairybread.me/forum.html** or email **bm069au@gmail.com**.
2. **Installer `payload/` Packaging Bug Fixed:**
   - Cleaned stray duplicate files out of `dist/Fairybread_Beta_v0.9.1_Installer/` root and updated `payload/` directly so both Public and Developer `Win_x64` zips are clean (~370 KB) and ship the exact `v0.9.1d` code.
