// Fairybread.me Static Portal Engine (News, Custom JSON Color Theme Studio, Donors, Code Viewer & Release Resolver)

const FORUM_DISCUSSIONS_URL = 'https://github.com/bm069au/fairybread/discussions';

const STORAGE_KEYS = {
  userSkins: 'fb_custom_user_skins_v2',
};

// Purge retired localStorage keys from older builds so returning browsers never display stale threads, fake accounts, or retired presets
const LEGACY_KEYS_TO_CLEAR = [
  'fb_news_posts_v2',
  'fb_forum_threads_v2',
  'fb_forum_threads_v1',
  'fb_current_user_v1',
  'fb_mod_queue_v1',
  'fb_badge_review_queue_v1',
  'fb_theme_skins_v1',
  'fb_donor_wall_v1',
  'fb_supabase_config_v1',
];

const DEFAULT_NEWS = [
  {
    id: 'news-v100b-release',
    title: 'Fairybread v1.0.0.b: Pure Keys-Only Encrypted Vault Export, Unified Credential Store & Self-Patcher Gate Refinements',
    tag: 'Official Release v1.0.0.b',
    date: '2026-12-29',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v1.0.0.b (Windows Build 1.0.0.2 — now 165,600+ lines of native Python + C++ WASAPI AEC) ships targeted backup, credential-vault, and self-patcher improvements:

• Pure "Keys Only" Encrypted Vault Export & Restore: Decoupled credential vault export from settings/themes so clicking "🔑 Keys Only…" exports a compact ~2 KB AES-256-GCM archive containing strictly manifest.json and vault/credentials.vault.enc — zero theme files and zero plaintext config snapshots — and restores cleanly without touching your local settings or themes.
• Unified Canonical Credential Store & Legacy Key Merge: Unified CredentialStore and Backup/Restore onto %LOCALAPPDATA%\\Fairybread\\credentials.json with automatic, non-destructive key merging from legacy %LOCALAPPDATA%\\Palace\\credentials.json so newly added provider keys are never left behind.
• Ouroboros Gate Scoping & Multi-Hop Parked-Job Cleanup: Refined module-scoped security checks in palace_ouroboros.py, added confirmed sibling batch context to 2-AI peer reviews, and linked automatic post-reboot continuations so completed multi-pass patches automatically clear their parent Parked Job.`,
  },
  {
    id: 'news-v100a-release',
    title: 'Fairybread v1.0.0.a: 1-Step Grok Voice 3.0 Realtime + Native C++ Echo Filter, Natural Human Prosody Across 11 Speech Engines, Peer-AI Voice Handoff & Always-Active Tool Card',
    tag: 'Official Release v1.0.0.a',
    date: '2026-12-28',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v1.0.0.a (Windows Build 1.0.0.1) adopts our new 4-part v1.0.0.x release numbering and delivers a major leap in natural human voice conversation, multi-AI voice handoffs, and reliable desktop tooling:

• Direct 1-Step xAI Grok Voice 3.0 Realtime + Native C++ WASAPI Echo Cancellation: Connects directly over wss://api.x.ai/v1/realtime for pure 24 kHz speech-to-speech (with Nova / Ara companion defaults, zero chunk-stretching crackle, and instant spoken "Stop" / "Hold on" interruption) paired with a compiled native C++ WASAPI Loopback + Residual Echo Barge-In Filter (fairybread_audio_aec.dll) so you can interrupt mid-sentence without speaker bleed cutting the AI off.
• Natural Human Prosody & 11-Engine Vocal Tag Translator: Choose Natural Human Range (default), Subtle / Calm, or Off / Neutral delivery right from Settings or the Engine menu. Fairybread translates expressive vocal cues ([sigh], [laugh], [chuckle], [pause], [whisper]) into each engine's native syntax across xAI Grok Voice, Cartesia Sonic-3, ElevenLabs, OpenAI gpt-4o-mini-tts, Gemini Neural, Deepgram Flux, Mistral Voxtral, Groq Orpheus, DeepSeek, OpenRouter Audio, and offline Windows SAPI 5 — so no engine ever reads bracket tags aloud.
• Full Agentic Peer-AI Voice Handoff, Live Settings Self-Editing & Chat-to-Voice Paste: Ask Nova during a live voice call to hand off coding, file edits, or second opinions to Claude 5.6, OpenAI, Gemini, or DeepSeek with full tool/command execution (rendered as inline Peer Handoff cards), adjust voice sensitivity or speed live by voice, paste links/screenshots (Ctrl+V / ↑) straight into active voice sessions, and watch exact $0.08/min Realtime Voice spend live.
• Always-Active Full Tool Card, YouTube/SPA Web Fetch & Start Menu Rescue Shortcuts: Every connected AI now receives Fairybread's full live tool card + quarantined Python & C++ (MSVC/MinGW) auto-tool builder on every turn, web_fetch extracts JS-rendered pages and YouTube metadata cleanly, and the installer adds dedicated Windows Start Menu rescue shortcuts (Reset Window Size, Safe Mode Theme, Disaster Recovery Settings) alongside roomy 1480x908 persistent window geometry.`,
  },
  {
    id: 'news-v10-official',
    title: 'Fairybread v1.0 Official Release: Automatic Verified Tool Builder, 1200-DPI Picture Studio, Offline Licensing & Full Desktop Polish',
    tag: 'Official Release v1.0',
    date: '2026-12-26',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v1.0 is officially live for Windows 10 & 11 (64-bit):

• Automatic Tool Search, Quarantine Testing & Verified Local Build: When a job needs a missing tool, Fairybread searches GitHub for real source-code implementations (never blindly running untrusted prebuilt binaries), builds and tests the candidate inside an isolated local quarantine sandbox, and registers it into an HMAC-verified local tool runtime so it can finish your assignment seamlessly.
• 7 On-Demand Playbooks & Living Codebase Architecture Atlas: Keeps everyday prompts light with a 1-line directory of 7 built-in domain playbooks loaded only when needed, backed by a full AST Living Architecture Atlas, 2-AI mutual cross-review, single-AI exact-diff review, and Native Gate Architect self-healing.
• Flagship Picture Studio (Create + Edit up to 1200 DPI) & Built-In #Fairybread Live Support Chat: Create new artwork or edit existing images up to print-ready 1200 DPI, and hop into the built-in TLS-encrypted #Fairybread IRC support channel anytime for live community help.
• Modern Desktop Polish: Smooth sticky-bottom scrolling that never yanks your view while reading upward, remembered window size and screen position, date-aware timestamps, inline working status right below the active turn, invisible image-paste fallback prompts, and native Windows 11 notifications.
• 14-Day Full Trial & 100% Offline Ed25519 Licensing: Try every v1.0 feature free for 14 days, backed by offline FB1- cryptographic license keys with zero subscriptions and zero phone-home DRM servers.`,
  },
  {
    id: 'news-v0991-rc',
    title: 'Fairybread v0.991 Release Candidate: Unsupervised Hot-Reboot Continuation, Token Deduplication, Custom AI Names & Claude 5.6',
    tag: 'Release v0.991',
    date: '2026-12-25',
    author: 'Brett Martin Moore (bm069au)',
    body: `Christmas Day pre-1.0 Release Candidate milestones leading into v1.0:

• Unsupervised Multi-Step Hot-Reboot Continuation: Long multi-stage engineering and self-patching runs now save state cleanly across detached Windows hot-reboots and resume the next step automatically on startup.
• Lossless Token-Saving Deduplication: Eliminates repeated profile blocks and duplicate source-code lines across multi-turn context so your API budget goes toward real reasoning instead of redundant tokens.
• Custom Personal Names for Your AIs & Direct Anthropic Claude 5.6: Give individual AIs their own personal names (like Ash or Max) across chat, team rounds, and voice, alongside direct Bring-Your-Own-Key support for Claude Sonnet 5.6, Opus 5.6, and Haiku 5.5.
• Picture Studio Create + Edit Modes & #Fairybread Live Chat Preview: Introduces dedicated Create and Edit workflows up to 1200 DPI alongside the built-in TLS #Fairybread live community chat client.`,
  },
  {
    id: 'news-v098c-preview',
    title: 'Fairybread v0.98c (Preview): 4-Layer Durable Job Recovery, 3D Website, Licensing & Auto-Loaded Tool Registry',
    tag: 'Preview v0.98c',
    date: '2026-12-22',
    author: 'Brett Martin Moore (bm069au)',
    body: `Live in the desktop workspace ahead of the v0.98c packaged build:

• Consumer-First Durable Job Recovery (4-Layer Stack): Adds a green Resubmit button to both Summary and Full Record views of the Parked Work Library, zero-duplicate superseded-parent handling, guaranteed end-of-turn cleanup, and pre-patch rollback + hot-reboot continuation.
• Crisp Chat Typography & Dynamic Complementary Accents: Bundles official SIL-OFL Inter v4.1 static TTFs alongside Cascadia Mono, real nested Markdown lists (14px / 140% line-height), and WCAG >=5.5:1 complementary accents with zero background highlight clutter.
• Phase 1 Auto-Loaded Tool Registry: Adds 8 built-in tools (list_tools, read-only git_inspect, isolated headless browser_preview, syntax_check, web_validate, media_inspect, read_web_file, search_web_files), drop-in local tools, and strict M:/E: path guards.
• Windows 11 Taskbar Icon, Top-Bar Alignment & Staging-Sync Self-Patch (v0196): Unifies AppUserModelID + Win32 WM_SETICON taskbar icon loading, vertically centers History & Memory on the menu bar, and fixes stale staging/mirror drift for docs/ and CHANGELOG.md.
• 3D Website, Google Card & Licensing: Rebuilt fairybread.me with a 3D machined obsidian/amber navbar, 4-Act Live Product Reel, SoftwareApplication JSON-LD + 1200x630 og-card.png, flying fairy easter egg, and full Licensing tab (Free Dec 31 v1.x signup, $29 AUD/seat, Corporate negotiable, Pay-What-You-Can hardship even $1, offline Ed25519 keyring).`,
  },
  {
    id: 'news-v098b-release',
    title: 'Fairybread v0.98b: 5-Tier Color Scale, Dual-Gear Coding, True 1-AI Solo Bypass & Exhaustive Email Search',
    tag: 'Release v0.98b',
    date: '2026-12-21',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.98b (Win_x64 Unified Release) sharpens speed, coding quality, personal-assistant recall, and onboarding:

• 5-Tier Color Scale & Dual-Gear Coding: Pairs fast low-cost workhorse models with flagship reasoning/coding models visually in one clean selector.
• True 1-AI Solo Bypass (~1x Cost): Runs direct single-AI turns without multi-AI deliberation overhead whenever you want maximum speed and minimal token spend.
• 100%-Exhaustive Email Search: Upgrades IMAP / Outlook / Gmail connector searches so mailboxes are searched exhaustively rather than returning shallow snippet guesses.
• First-Time Guides & Unified Release Polish: Adds approachable inline guides and hardens unified Win_x64 packaging.`,
  },
  {
    id: 'news-v098-release',
    title: 'Fairybread v0.98: Unified Semantic Turn Router, Docked History & Memory Controls + Offline Ed25519 Licensing Engine',
    tag: 'Release v0.98',
    date: '2026-12-20',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.98 introduces smarter routing, deeper context budgets, and offline cryptographic licensing:

• Unified Semantic Turn Router: Replaces brittle phrase regexes on live turns with a structured JSON semantic classifier and strict offline fallback.
• Top Menu Bar History & Split Memory Toggle + Deeper Context: Moves History and Memory into the menu bar, renames Tools -> Options to Tools -> Settings, and expands Context Depth (48k / 96k / 160k).
• Resizable Non-Modal User Guide (F1), 1080p 3-Column Picture Studio Polish & Offline Ed25519 Keyring (license_service.py): Lays the offline cryptographic foundation for FB1-/FBM1-/FBP1- per-person licenses with zero phone-home DRM.
• Audit Grounding & Forged Tool-Output Sanitization: Strips hallucinated tool banners at raw ingress and locks shared_evidence_locker across worker threads.`,
  },
  {
    id: 'news-v097a-release',
    title: 'Fairybread v0.97a: Uncapped Living Architecture Atlas, Credit Guard, Waiting Jobs & 1200 DPI Studio',
    tag: 'Release v0.97a',
    date: '2026-12-18',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.97a adds codebase mapping, credit-exhaustion protection, and print-grade DPI options:

• Uncapped Living Architecture Atlas (atlas_service.py): Incremental AST indexer generating ARCHITECTURE_MAP.md with automatic refresh on every patch.
• Credit Guard, Temp-Worker Borrowing & Waiting Jobs: Distinguishes 402 credit exhaustion from 429/413/network faults, borrows healthy workers, and parks unfinished jobs with SHA-256 staleness checks.
• Soft-Coded Runtime Policy Adaptation & 1200 DPI Studio: Dynamically adjusts payload caps on 413 faults with immutable safety locks, and adds 300/600/1200 DPI print presets.`,
  },
  {
    id: 'news-v097-release',
    title: 'Fairybread v0.97: 2026 Picture Studio (Create + Edit Modes) & Built-In Rizon Live Support IRC Client',
    tag: 'Release v0.97',
    date: '2026-12-17',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.97 launches the redesigned Picture Studio and native #Fairybread support IRC client:

• 2026 Picture Studio (Create + Edit): Charcoal & amber UI with 8 style cards, natural-language prompt translator, animated progress bar, 12 Photoshop-style Edit tools, and Undo/Redo adjustment sliders.
• Built-In Rizon Live Support IRC Client: Returning vs. First-Time login portal, safe DPAPI credential memory, NickServ recovery strip, Unix slash commands, and secret masking.
• Per-Class AST Method Resolution Gate & CloseWait Deadlock Fix: Catches undefined self._method() callbacks before patch promotion and bounds dropped streaming sockets.`,
  },
  {
    id: 'news-v096f-release',
    title: 'Fairybread v0.96f: Unlimited Local Images & 512 MB PDFs, Write-Once Memory Palace OCR, Configured-Only Profiles & Hardened /autopatch',
    tag: 'Release v0.96f',
    date: '2026-12-07',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96f (Win_x64 Unified Release) removes artificial attachment limits, polishes AI profile setup, and hardens self-patching and hot-reboots:

• Unlimited Local Images, 512 MB PDFs & Read-Once Attachments: Removes the 8 MB image cap so local master images attach without artificial ceilings (auto-fitted only for cloud vision API transport), raises PDFs to 512 MB, text/code to 256 MB, and DOCX to 100 MB. Dropping a file with no prompt triggers smart examination, attachments are read once instead of re-submitted on every Enter press, scanned image-only PDFs ask explicit consent before DeepSeek/Mistral OCR, and OCR/visual scrapes cache once by SHA-256 in Memory Palace (media_assets) for later recall.
• Configured-Only AI Profile Checkboxes & Pinned Profiles List: Options → Profiles now displays only the AI providers actually configured/loaded in your system (eliminating phantom unconfigured checkboxes) and wraps the right panel in an independent scroll area so the Profiles / Squads list stays pinned.
• Approval-Gated /autopatch, Reality Check Guard & Clean Hot-Reboot: Enforces explicit user approval gates before self-patching, recognizes natural multi-sentence patch approvals, stamps a Reality Check footer if 0 files were changed on disk, preserves clean pre-patch rollback snapshots, and fixes an in-app hot-reboot deadlock.
• Pink Send Button & Memory Recall Accuracy: Fixes a Qt clicked(bool) signal conflict on the composer Send button and tightens high-confidence local Memory Palace recall so follow-up corrections are never hijacked.`,
  },
  {
    id: 'news-v096e-release',
    title: 'Fairybread v0.96e: 3-Drafts vs. Final Graphic Studio UX, Unified 1-AI Fast Routing, 3-Path Vision Relay & Always-on-Top Avatar Pin',
    tag: 'Release v0.96e',
    date: '2026-12-06',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96e (Win_x64 Unified Release) streamlines visual creation, single-AI fast routing, multi-model vision collaboration, and media lineage:

• 3-Drafts vs. Final Graphic Studio UX: Introduces the 🎨 Auto / 3× / 1× composer pill, a 2-button draft choice bar, inline [ ✎ Tweak ] links, Vision Framing QC, and anti-phantom asset verification for high-res 300-DPI and banner creation.
• Unified 1-AI Fast Turn Router & 3-Path Vision Relay: Fast single-AI turns route cleanly without council overhead, while Vision-Caption Relay lets non-vision text AIs collaborate on attached images through a vision captioner.
• Permanent Partitioned FTS5 media_assets & Multi-Parent Lineage: Tracks generated images, edits, and visual derivations in Memory Palace with multi-parent lineage across revisions.
• Optional Always-on-Top Voice Avatar Pin (📌): Lets you keep the 60 FPS Avatar Stage unpinned behind other windows by default, or pin it above windows on demand.`,
  },
  {
    id: 'news-v096d-release',
    title: 'Fairybread v0.96d: Parallel Multi-Tab Execution, Movable Alt+Drag Sidebar, Automations, Outbound & Async MCP + Website Features Tab',
    tag: 'Release v0.96d',
    date: '2026-12-06',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96d (Win_x64 Unified Release) brings true parallel multi-tab workspaces, scheduled Automations, two-way MCP tooling, and hardened self-patching:

• Parallel Multi-Tab Execution & Status-Grouped Sidebar: Switch chats, open + New Conversation, or browse Projects while active AI turns finish cleanly in background tabs. Conversations auto-group into Running, Unread (green indicator), Projects, Idle, and Archived.
• Movable Sidebar with Alt+Drag Width Memory: Drag the sidebar divider (200–520px) anytime, Alt+Drag to persist your preferred default width, and Alt+Double-Click to reset cleanly to 275px.
• Automations Scheduler & Slim No-History Banner: Schedule recurring hourly, daily, or weekly background prompts (with missed-sleep coalescing and crash recovery) and toggle a compact No-History / Tangent bar.
• Outbound MCP Client & Async Inbound MCP Job Handoff: Connect Fairybread to external stdio and HTTP/SSE MCP tool servers, plus async fairybread_submit_job / fairybread_job_status handoffs and hardened media-tag / /autopatch validation.`,
  },
  {
    id: 'news-v096c-release',
    title: 'Fairybread v0.96c: 3-Step Same-Model Recovery, Auto Free-Tier Profiler, ~30s Image Retries & Visible Queue/Steer Badges',
    tag: 'Release v0.96c',
    date: '2026-12-03',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96c (Win_x64 Unified Release) hardens disconnect recovery, free/limited account handling, graphics resilience, and live queue/steer UX:

• 3-Step LLM Recovery Ladder & Chip Self-Heal: Transient disconnects reconnect the same disconnected model first with checkpoint continuation before stepping down 1 rung within the same family or failing over. Expired circuit breakers auto-probe cleanly across turns, and clicking Stopped / Too Big / Tier Cap chips clears the provider's circuit immediately.
• Automatic Free / Limited Account Profiler: Learns tight input-token caps & ITPM/RPM limits from HTTP headers and 413/429 responses (auto-clearing on tier upgrades), skips oversized prompts cleanly without wedging circuits, deprioritizes tightly capped accounts for image prompting/coding, and replaces Groq's retired llama-3.3-70b-versatile with openai/gpt-oss-20b.
• ~30s Cancel-Aware Graphics Retries & Code-Mode Drawing Fix: Gives the primary image engine progressive (5s + 25s) cancel-aware retries honoring Retry-After, and preserves [GENERATE_IMAGE] tags whenever drawing is active alongside {} Code mode.
• Visible Queue & Steer Badges + Clean Turn Endings: Stamps ⏳ QUEUE and 🧭 STEER badges directly onto live chat bubbles, labels Parallel busy mode honestly as ⚡ Parallel ▾, isolates model thinking tokens from final output, and blocks late telemetry from sticking chips in Processing.`,
  },
  {
    id: 'news-v096b-release',
    title: 'Fairybread v0.96b: Live Gemini 3.5/4 Model Migration, Auto 404 Failover & Hardened Drawing Pipeline',
    tag: 'Release v0.96b',
    date: '2026-12-03',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96b (Win_x64 Unified Release) fixes the retired Gemini 2.5 model 404 outage and hardens drawing failover:

• Live Gemini 3.5 / 3.8 / 4 Model Migration: Replaces retired gemini-2.5-* defaults across all thinking ladders, tiers, squads, voice profiles, and capability matrices with live verified models (gemini-3.5-flash-lite, gemini-3.5-flash, gemini-3.8-flash, gemini-4-hydrogen, gemini-4-neon, gemini-4-carbon).
• Automatic Gemini 404 Retired-Model Fallback: GeminiProvider now automatically detects retired/404 model IDs and retries seamlessly on the live successor model mid-turn.
• Hardened Drawing Failover & Error Visibility: Strips binary image attachments when falling back to non-vision providers, preserves direct image-render fallback when all prompt optimizers pass/fail, extracts clear human-readable API errors, and logs runtime failures cleanly to %LOCALAPPDATA%\\Palace\\runtime_errors.log.`,
  },
  {
    id: 'news-v096a-release',
    title: 'Fairybread v0.96a: Live Agents Bar Telemetry Polish, Uniform Options Grid & Compact Sliders',
    tag: 'Release v0.96a',
    date: '2026-12-03',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96a (Win_x64 Unified Release) is live on GitHub Releases:

• Bottom Agents Bar Telemetry Fix: Keeps live seat chips crisp and color-coded while streaming (Working, Responded, Timeout, Unavailable) with full streaming tok/s and reasoning token metrics in chip hover tooltips and the Parallel Ops AIs popover, eliminating overlap and 10 Hz relayout jitter.
• Strict Uniform Options Menu Grid: Standardizes dropdown and text field widths across all Options pages (while widening popup menus when opened) so every control aligns cleanly with zero horizontal clipping at the default window size.
• Compact, Non-Clipping Thinking Range & Memory Depth Sliders: Scaled down proportionally with clamped tick labels so every tier fits cleanly inside Text Mode split cards and Voice Mode without text clipping.`,
  },
  {
    id: 'news-v096-release',
    title: 'Fairybread v0.96 Unified Release: Streaming Wire/Semantic Heartbeat, Capability Ceilings, Autonomous Continuation & 2-Watcher Panel',
    tag: 'Release v0.96',
    date: '2026-12-02',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.96 marks our transition to a single unified repository & release (retiring the legacy two-edition split) and introduces a complete streaming and resilience overhaul:

• Token Streaming + Wire/Semantic Heartbeat: All 5 core providers (OpenAI, Gemini, Groq, Cohere, Mistral) stream token-by-token over per-attempt monitored httpx transports with immediate socket abort on Cancel/Switch. Long 10–15+ minute deep-thinking and synthesis runs stay protected while blackholed connections and truncated EOF drops are caught immediately.
• Objective Model Capability Matrix & Hard Floors: Models are gated by domain capability tiers (reasoning, coding, architecture, synthesis, tooling). Low-tier fast chat routes are strictly excluded from high-need coding or architecture turns rather than silently degrading answer quality.
• Autonomous Mid-Stream Continuation & Same-Family Step-Down: Dropped streams preserve clean checkpoint anchors, step down within the same frontier family first, validate seams (including Python code fence/AST integrity and macro-loop scrubbing), and continue seamlessly without manual prompt blocking.
• Advisory 2-Model Top-Tier Watcher Panel: Ambiguous high-stakes stalls consult two independent frontier Watcher models (consensus/advisory verdicts: HEALTHY, WARN, RESTART, STEP_DOWN, AXE) backed by hysteresis and anti-storm rate limits.
• Live 10 Hz Seat Telemetry, Per-Seat Escape Hatches & Route Health Inspector: Parallel Operations Bar popovers display real-time seat states, tok/s throughput, thinking/output tokens, stall countdowns, and one-click controls (Switch AI, Step Down Model, Keep Waiting +5m, Skip Seat, Stop All), plus a Route Health & Circuit Breakers inspector in Options.`,
  },
  {
    id: 'news-v094-release',
    title: 'Fairybread v0.94: OpenAI Flagship Graphics, Deeper Chat Profiles, 3D Voice Avatar & Setup Wizard Fix',
    tag: 'Release v0.94',
    date: '2026-11-23',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread v0.94 (Win_x64) is live on GitHub Releases and ready for 1-click Update Only installation:

• OpenAI Flagship Graphics & Pixel-Anchored Edits: Defaults image rendering to gpt-image-2.6-sunburst (flagship) and gpt-image-2.6-flare (fast drafts) with configurable Primary/Draft engines, Single Vision Optimizer / Direct / 2-AI Prompt Duo pipeline modes, and automatic prior-render + reference photo editing.
• Light Chat vs. Deeper Chat Profiles: Switch between zero-cost Light Chat and Deeper Chat (Paid — Reasoning & Long) with expanded context depth (12K / 36K / 64K) and automatic Direct <-> OpenRouter model translation plus OpenRouter vision image support.
• Optional 3D Audio-Reactive Voice Avatar: Off / Windowed / Full Screen Stage holographic avatar animated by live FFT speech telemetry.
• Natural Tangents, Humor Calibration & Weather Radar Fixes: Tune humor from No Humor to High Humor, keep casual side banter snappy, and get accurate radar map geocoding with a thread-safe HUD fallback.
• Setup Wizard & External Bridge Polish: Setup Wizard auto-launches only once on fresh installs with zero AI agents configured (while always accessible in Settings), and External Agent Bridge auto-detects local CLIs cleanly with a Re-scan CLIs button.`,
  },
  {
    id: 'news-v093-overview',
    title: 'Inside Current Fairybread: Guided Setup Wizard, OpenRouter Hub, Live Cost Tickers, Weather Radar & $0.00 Recall',
    tag: 'Platform Update',
    date: '2026-11-22',
    author: 'Brett Martin Moore (bm069au)',
    body: `Fairybread has taken a major leap forward to make multi-AI desktop use simple for beginners while giving power users complete control over memory and spend:

• Guided Setup Wizard & Selective Backup Restore: Walks you through picking your exact needs (Light Chat & Research, Study & Assignments, Coding, or Everything), opens each provider's key page in a live tick-off checklist, and lets you restore saved API keys, settings, or memories together or individually.
• All-in-One OpenRouter Hub (Or Direct Keys): Enter a single OpenRouter key to unlock 300+ models across Council seats with a strict prepaid cap—leaving only optional Graphics and Deepgram Flux Voice. Direct keys always keep priority.
• 3-Layer Live Cost Tickers: Track cumulative and resettable spend per provider, per-picture costs on generated artwork, and live ongoing Voice Mode spending right in the workspace bar—zero hidden surprises.
• 100% Local Memory Palace + $0.00 Free-Agent Recall: Answers already stored locally on your PC can be pulled by free-tier agents for $0.00 instead of repeating paid web searches.
• Live Weather Radar Maps & Natural Multi-Turn Rapport: Weather questions render RainViewer radar maps plus hourly & 7-day forecasts inline in chat, alongside pure Steer/Queue mid-turn controls, honest amber Cutoff chips, and natural conversational synthesis.
• 1-Click In-App Updates & Update-Only Installer: Download new versions from the top notice bar, keep all settings untouched with the "Update only" option, and hot-reboot cleanly.`,
  },
  {
    id: 'news-founders-note',
    title: 'Why I Built Fairybread (Founder’s Note)',
    tag: "Founder's Note",
    date: '2026-11-22',
    author: 'Brett Martin Moore (bm069au)',
    body: `Every major AI vendor asks for another $20–$30/month subscription, siloes your conversation history on their servers, and leaves you stuck with a single perspective. If you cancel, move platforms, or hit opaque limits, your workflow stops.

I built Fairybread to fix three things permanently:
1. Own Your Memory: Everything is indexed locally in SQLite FTS5 right on your own hard drive alongside an editable Living Memory Summary—shared across whichever AI models you choose.
2. Pay for What You Actually Use: Use free tiers, local Ollama, one prepaid OpenRouter hub, or your own direct API keys—and watch every fraction of a cent live in real time.
3. Let Top Models Collaborate: Instead of trusting one model blindly, your active agents cross-check each other, render charts, weather radar maps, and 300-DPI artwork locally, and speak naturally through Deepgram Flux.

Have a feature idea or noticed something we missed? Post it on our GitHub Community Forum (github.com/bm069au/fairybread/discussions)—useful suggestions adopted into Fairybread are credited inside the app under About -> Community Contributors.`,
  },
  {
    id: 'news-unified-release-2026-12-02',
    title: 'Single Unified Release Model: Why We Retired the Two-Edition Split',
    tag: 'Architecture & Safety',
    date: '2026-12-02',
    author: 'Brett Martin Moore (bm069au)',
    body: `As of Fairybread v0.96, the separate Public vs. Developer Edition repositories and dual-build split have been retired (the legacy private dev repository bm069au/fairybread-dev is archived).

Every installation now runs from one unified codebase (bm069au/fairybread):
1. In-App Access Policy Switch: Developer / Self-Patch permissions (allow_self_patch) and explicit ^/autopatch / Propose Self-Patch workflows are controlled cleanly through local Access Policy and Options switches rather than maintaining two separate versions.
2. Consistent Verification & Faster Fixes: All streaming, telemetry, capability routing, and safety updates land in one canonical build tested by the full automated regression suite.
3. Local Control & Licensing: Installations retain 100% local Shared Memory, Ed25519 / SHA-256 verification tools, and the Proprietary Source-Available Donationware license (free up to 2 seats; corporate license for > 2 seats).

Have a suggestion or improvement? Post it on GitHub Discussions (github.com/bm069au/fairybread/discussions) or email bm069au@gmail.com.`,
  },
  {
    id: 'news-themes-2026-11-22',
    title: '14 Built-in & Curated .JSON Color Themes (Safe Palette Files, Zero Executable Code)',
    tag: 'Color Themes',
    date: '2026-11-22',
    author: 'Brett Martin Moore (bm069au)',
    body: `Every Fairybread theme is a clean, human-readable .json color palette dictionary stored in %LOCALAPPDATA%\\Palace\\themes\\.

Because themes contain only hex color tokens (plus an optional sprinkles accent flag) and zero executable code, you can inspect, customize, download, and share palettes safely—from Midnight Dark and Winamp Classic 1999 (color homage) to Nord Frost, Amber CRT 1984, Tokyo Night, Catppuccin Mocha, Gruvbox Warm Studio, and Emerald CAD Blueprint.`,
  },
];

// 14 polished 13-token JSON palettes strictly matching palace_theme.py schema
const DEFAULT_SKINS = [
  {
    id: 'dark',
    name: 'Midnight Dark (Official Default)',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'dark',
      name: 'Midnight Dark (Default)',
      bg_main: '#0d1117',
      bg_sidebar: '#11161d',
      bg_card: '#161b22',
      bg_hover: '#1f242d',
      border: '#21262d',
      text_primary: '#e6edf3',
      text_secondary: '#c9d1d9',
      text_muted: '#6e7681',
      user_bubble_bg: '#1c2128',
      user_bubble_border: '#30363d',
      user_bubble_text: '#f0f6fc',
      send_bg: '#e6edf3',
      send_fg: '#0d1117',
      sprinkles: false,
    },
  },
  {
    id: 'light',
    name: 'Clean Daylight',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'light',
      name: 'Clean Daylight',
      bg_main: '#ffffff',
      bg_sidebar: '#f6f8fa',
      bg_card: '#f3f4f6',
      bg_hover: '#eaeef2',
      border: '#d0d7de',
      text_primary: '#1f2328',
      text_secondary: '#24292f',
      text_muted: '#57606a',
      user_bubble_bg: '#ddf4ff',
      user_bubble_border: '#54aeff',
      user_bubble_text: '#0969da',
      send_bg: '#0969da',
      send_fg: '#ffffff',
      sprinkles: false,
    },
  },
  {
    id: 'winamp_1999',
    name: 'Winamp Classic 1999 (2.x LED Palette)',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'winamp_1999',
      name: 'Winamp Classic 1999 (2.x LED)',
      bg_main: '#121612',
      bg_sidebar: '#0a0d0a',
      bg_card: '#1b241b',
      bg_hover: '#253325',
      border: '#375237',
      text_primary: '#00ff41',
      text_secondary: '#b8e6b8',
      text_muted: '#6b9e6b',
      user_bubble_bg: '#1e2e1e',
      user_bubble_border: '#ffb000',
      user_bubble_text: '#ffdf80',
      send_bg: '#ffb000',
      send_fg: '#0a0d0a',
      sprinkles: false,
    },
  },
  {
    id: 'cyberpunk_2077',
    name: 'Cyberpunk Night City',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'cyberpunk_2077',
      name: 'Cyberpunk Night City',
      bg_main: '#0b0c14',
      bg_sidebar: '#07080d',
      bg_card: '#141726',
      bg_hover: '#1e2238',
      border: '#00f0ff',
      text_primary: '#fcee0a',
      text_secondary: '#e0f7fa',
      text_muted: '#00b8d4',
      user_bubble_bg: '#290924',
      user_bubble_border: '#ff0055',
      user_bubble_text: '#ffffff',
      send_bg: '#ff0055',
      send_fg: '#ffffff',
      sprinkles: false,
    },
  },
  {
    id: 'matrix_crt',
    name: 'Matrix Phosphor (CRT Terminal)',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'matrix_crt',
      name: 'Matrix Phosphor (CRT Terminal)',
      bg_main: '#050805',
      bg_sidebar: '#020402',
      bg_card: '#0b140b',
      bg_hover: '#122112',
      border: '#194d19',
      text_primary: '#39ff14',
      text_secondary: '#76ff7a',
      text_muted: '#2e8b57',
      user_bubble_bg: '#0d1f0d',
      user_bubble_border: '#39ff14',
      user_bubble_text: '#ccffcc',
      send_bg: '#39ff14',
      send_fg: '#020402',
      sprinkles: false,
    },
  },
  {
    id: 'dracula_pro',
    name: 'Dracula Pro',
    author: 'bm069au',
    origin: 'Built-in',
    theme: {
      id: 'dracula_pro',
      name: 'Dracula Pro',
      bg_main: '#282a36',
      bg_sidebar: '#1e1f29',
      bg_card: '#343746',
      bg_hover: '#44475a',
      border: '#6272a4',
      text_primary: '#f8f8f2',
      text_secondary: '#e2e2dc',
      text_muted: '#9ea8c7',
      user_bubble_bg: '#3b2d4a',
      user_bubble_border: '#bd93f9',
      user_bubble_text: '#f8f8f2',
      send_bg: '#ff79c6',
      send_fg: '#1e1f29',
      sprinkles: false,
    },
  },
  {
    id: 'nord_frost',
    name: 'Nord Frost (Arctic Slate & Cyan)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'nord_frost',
      name: 'Nord Frost (Arctic Slate & Cyan)',
      bg_main: '#2e3440',
      bg_sidebar: '#242933',
      bg_card: '#3b4252',
      bg_hover: '#434c5e',
      border: '#4c566a',
      text_primary: '#eceff4',
      text_secondary: '#d8dee9',
      text_muted: '#8fbcbb',
      user_bubble_bg: '#2b3b4e',
      user_bubble_border: '#88c0d0',
      user_bubble_text: '#eceff4',
      send_bg: '#88c0d0',
      send_fg: '#1f242d',
      sprinkles: false,
    },
  },
  {
    id: 'amber_crt_1984',
    name: 'Amber CRT 1984 (Monochrome Terminal)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'amber_crt_1984',
      name: 'Amber CRT 1984 (Monochrome Terminal)',
      bg_main: '#120d05',
      bg_sidebar: '#0a0702',
      bg_card: '#1b1307',
      bg_hover: '#291d0b',
      border: '#593d12',
      text_primary: '#ffb000',
      text_secondary: '#ffd27a',
      text_muted: '#b37b16',
      user_bubble_bg: '#241908',
      user_bubble_border: '#ff9900',
      user_bubble_text: '#ffe6ad',
      send_bg: '#ffb000',
      send_fg: '#0a0702',
      sprinkles: false,
    },
  },
  {
    id: 'tokyo_night',
    name: 'Tokyo Night (Deep Indigo & Electric Blue)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'tokyo_night',
      name: 'Tokyo Night (Deep Indigo & Electric Blue)',
      bg_main: '#1a1b26',
      bg_sidebar: '#13141c',
      bg_card: '#24283b',
      bg_hover: '#2f3549',
      border: '#414868',
      text_primary: '#c0caf5',
      text_secondary: '#a9b1d6',
      text_muted: '#737aa2',
      user_bubble_bg: '#232946',
      user_bubble_border: '#7aa2f7',
      user_bubble_text: '#e0e7ff',
      send_bg: '#7aa2f7',
      send_fg: '#13141c',
      sprinkles: false,
    },
  },
  {
    id: 'catppuccin_mocha',
    name: 'Catppuccin Mocha (Warm Espresso & Mauve)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'catppuccin_mocha',
      name: 'Catppuccin Mocha (Warm Espresso & Mauve)',
      bg_main: '#1e1e2e',
      bg_sidebar: '#181825',
      bg_card: '#2a2b3d',
      bg_hover: '#313244',
      border: '#45475a',
      text_primary: '#cdd6f4',
      text_secondary: '#bac2de',
      text_muted: '#9399b2',
      user_bubble_bg: '#322b47',
      user_bubble_border: '#cba6f7',
      user_bubble_text: '#f5e0dc',
      send_bg: '#cba6f7',
      send_fg: '#11111b',
      sprinkles: false,
    },
  },
  {
    id: 'gruvbox_studio',
    name: 'Gruvbox Warm Studio (Earthy Ochre & Cream)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'gruvbox_studio',
      name: 'Gruvbox Warm Studio (Earthy Ochre & Cream)',
      bg_main: '#1d2021',
      bg_sidebar: '#17191a',
      bg_card: '#282828',
      bg_hover: '#3c3836',
      border: '#504945',
      text_primary: '#ebdbb2',
      text_secondary: '#d5c4a1',
      text_muted: '#a89984',
      user_bubble_bg: '#332b20',
      user_bubble_border: '#fabd2f',
      user_bubble_text: '#fbf1c7',
      send_bg: '#fe8019',
      send_fg: '#1d2021',
      sprinkles: false,
    },
  },
  {
    id: 'emerald_blueprint',
    name: 'Emerald CAD Blueprint (Technical Navy & Teal)',
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'emerald_blueprint',
      name: 'Emerald CAD Blueprint (Technical Navy & Teal)',
      bg_main: '#09151c',
      bg_sidebar: '#060e13',
      bg_card: '#0f222d',
      bg_hover: '#163140',
      border: '#1e4e5f',
      text_primary: '#d8f8f2',
      text_secondary: '#a8ded5',
      text_muted: '#589b99',
      user_bubble_bg: '#0d2b36',
      user_bubble_border: '#14b8a6',
      user_bubble_text: '#ecfeff',
      send_bg: '#14b8a6',
      send_fg: '#041216',
      sprinkles: false,
    },
  },
  {
    id: 'outrun_synthwave',
    name: "Outrun Synthwave '84",
    author: 'Fairybread Studio',
    origin: 'Preset',
    theme: {
      id: 'outrun_synthwave',
      name: "Outrun Synthwave '84",
      bg_main: '#191124',
      bg_sidebar: '#110b1a',
      bg_card: '#241836',
      bg_hover: '#32214a',
      border: '#ff2a85',
      text_primary: '#fff5f8',
      text_secondary: '#f3d1e4',
      text_muted: '#b388eb',
      user_bubble_bg: '#2c1642',
      user_bubble_border: '#00f5d4',
      user_bubble_text: '#ffffff',
      send_bg: '#00f5d4',
      send_fg: '#110b1a',
      sprinkles: true,
    },
  },
  {
    id: 'obsidian_gold',
    name: 'Obsidian Gold (Luxury Matte & Champagne)',
    author: 'bm069au',
    origin: 'Preset',
    theme: {
      id: 'obsidian_gold',
      name: 'Obsidian Gold',
      bg_main: '#0c0c0e',
      bg_sidebar: '#070708',
      bg_card: '#16161a',
      bg_hover: '#202026',
      border: '#4a3f28',
      text_primary: '#f5ebd6',
      text_secondary: '#d4c5a9',
      text_muted: '#8c7d62',
      user_bubble_bg: '#1f1b12',
      user_bubble_border: '#d4af37',
      user_bubble_text: '#fff8e7',
      send_bg: '#d4af37',
      send_fg: '#0c0c0e',
      sprinkles: false,
    },
  },
];

const DEFAULT_DONORS = [
  {
    name: 'Brett Martin Moore (Creator)',
    tier: '👑 Founder & Architect',
    note: 'Built Fairybread to end corporate AI subscription lock-in and keep memory 100% local.',
  },
  {
    name: 'Join the Fairybread Supporters',
    tier: '❤️ GitHub Sponsors',
    note: 'Sponsor $5+ USD via GitHub Sponsors to support ongoing development and appear on the Donor Wall.',
  },
];

const CODE_EXCERPTS = {
  'LICENSE.md': `# Fairybread Proprietary Source-Available & Commercial Threshold License
Copyright © 2026 Brett Martin Moore (bm069au@gmail.com). All Rights Reserved.

IMPORTANT NOTICE — THIS SOFTWARE IS PROPRIETARY SOURCE-AVAILABLE (NOT "OPEN SOURCE"):
Making the source code visible for security auditing, personal transparency,
and community contributions does NOT grant an Open Source license.

1. Personal & Small-Team Use (Up to 2 Seats): Free Donationware.
2. Strict Prohibitions: No public forks, no redistribution, no rebranding or competing SaaS.
3. Corporate & Enterprise Use (> 2 Seats): Commercial license required (bm069au@gmail.com).`,

  'memory_service.py (100% Local Memory + $0.00 Recall)': `# Zero Cloud Lock-In: All memories are indexed locally in %LOCALAPPDATA%\\Palace\\memory.db
# using SQLite FTS5 BM25 ranking + zlib compression + Living Memory Summary.

def find_high_confidence_local_recall(prompt: str, db_path: Path | None = None) -> dict[str, Any]:
    """Check local SQLite memory for strong matches first so free-tier agents can recall
    previously stored knowledge for $0.00 instead of repeating paid web searches."""`,

  'setup_wizard.py (Guided Wizard & Spend Dashboard)': `# Walks beginners and experienced users through choosing a workflow profile,
# optionally routing seats through OpenRouter with one key, restoring backups selectively,
# and inspecting cumulative/resettable spend tickers per provider, image, and Voice Mode.

def recommend_setup_plan(answers: dict[str, Any]) -> dict[str, Any]:
    """Recommend provider keys, OpenRouter hub tier, and Deepgram Flux voice based on goals."""`,

  'cost_service.py (3-Layer Spend Ledger & OpenRouter Exact Cost)': `# Records explicit API usage.cost alongside estimated token, image, and Deepgram Flux
# voice/STT seconds into per-conversation totals and %LOCALAPPDATA%\\Palace\\billing_ledger.json.

class GlobalBillingLedger:
    """Cumulative + resettable per-provider/image/voice spend ledger with explicit reset timestamps."""`,

  'voice_service.py (Deepgram Flux + 89 Voices & Live Mic Meter)': `# Streams 16 kHz mono PCM from QAudioSource, drives the live volume meter,
# and supports Deepgram Flux, Cartesia, OpenAI, and Gemini voice engines with live spend tracking.

class LiveAudioSession(QObject):
    level_changed = Signal(float)          # 0.0 .. 1.0 real-time soundwave meter
    utterance_ready = Signal(str)          # WAV path emitted on speech pause`,

  'palace_theme.py (Safe .JSON Color Theme Engine)': `# Themes are pure 13-token JSON color palettes stored in %LOCALAPPDATA%\\Palace\\themes\\*.json
# Zero executable code is ever evaluated when loading a custom color theme.

def load_theme_dict(theme_id: str = "dark") -> dict[str, Any]:
    """Load built-in or user-imported JSON hex tokens and apply cleanly to the Qt stylesheet."""`,
};

function loadState(key, fallback) {
  try {
    const raw = localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (_) {
    return fallback;
  }
}

function saveState(key, val) {
  try {
    localStorage.setItem(key, JSON.stringify(val));
  } catch (_) {}
}

function clearLegacyWebsiteCaches() {
  try {
    LEGACY_KEYS_TO_CLEAR.forEach((k) => localStorage.removeItem(k));
  } catch (_) {}
}

function getRequestedTabFromUrl() {
  try {
    const params = new URLSearchParams(window.location.search || '');
    const qTab = (params.get('tab') || '').trim().toLowerCase();
    const hTab = (window.location.hash || '').replace(/^#(?:tab-)?/, '').trim().toLowerCase();
    if (hTab && document.getElementById(`tab-${hTab}`)) return hTab;
    if (qTab && document.getElementById(`tab-${qTab}`)) return qTab;
    return 'home';
  } catch (_) {
    return 'home';
  }
}

function switchTab(tabId, opts) {
  const options = opts || {};
  const target = document.getElementById(`tab-${tabId}`) ? tabId : 'home';
  document.querySelectorAll('.tab-section').forEach((sec) => {
    sec.classList.toggle('active', sec.id === `tab-${target}`);
  });
  document.querySelectorAll('.nav-btn').forEach((btn) => {
    const isActive = btn.dataset.tab === target;
    btn.classList.toggle('active', isActive);
    if (isActive) {
      btn.setAttribute('aria-current', 'page');
    } else {
      btn.removeAttribute('aria-current');
    }
  });
  if (!options.skipHash && window.history && typeof window.history.replaceState === 'function') {
    const params = new URLSearchParams(window.location.search || '');
    params.delete('tab');
    const cleanQuery = params.toString();
    const baseUrl = window.location.pathname + (cleanQuery ? `?${cleanQuery}` : '');
    const nextUrl = target === 'home' ? baseUrl : `${baseUrl}#${target}`;
    try {
      window.history.replaceState(null, '', nextUrl);
    } catch (_) {}
  }
  if (!options.skipScroll) {
    const reduceMotion = typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduceMotion ? 'instant' : 'smooth' });
  }
}

function copyFeaturesLink(btnEl) {
  const shareUrl = 'https://fairybread.me/features.html';
  const showCopied = () => {
    if (!btnEl) return;
    const orig = btnEl.dataset.origLabel || btnEl.textContent;
    btnEl.dataset.origLabel = orig;
    btnEl.textContent = 'Link copied';
    setTimeout(() => {
      btnEl.textContent = orig;
    }, 2200);
  };
  const fallbackCopy = () => {
    try {
      const ta = document.createElement('textarea');
      ta.value = shareUrl;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok) showCopied();
    } catch (_) {}
  };
  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    navigator.clipboard.writeText(shareUrl).then(showCopied).catch(fallbackCopy);
  } else {
    fallbackCopy();
  }
}

// ================= NEWS =================
function renderNews() {
  const container = document.getElementById('newsFeedContainer');
  if (!container) return;
  container.innerHTML = DEFAULT_NEWS.map(
    (p) => `
    <article class="news-card">
      <div class="news-meta">
        <span class="news-tag">${escapeHtml(p.tag)}</span>
        <time datetime="${escapeHtml(p.date)}">${escapeHtml(p.date)}</time>
        <span>By ${escapeHtml(p.author)}</span>
      </div>
      <h3>${escapeHtml(p.title)}</h3>
      <p style="white-space: pre-line; color: var(--text-secondary); margin: 8px 0 0;">${escapeHtml(p.body)}</p>
    </article>
  `
  ).join('');
}

// ================= INTERACTIVE THEME SHOWCASE (.fbskin v2 + .json) =================
const FLAGSHIP_FBSKINS = [
  {
    id: 'borg_fbskin',
    name: 'Borg Unimatrix Zero',
    kind: 'fbskin',
    preview: 'skins/previews/borg_fbskin.png',
    download: 'skins/borg_fbskin.fbskin',
    dot: '#22c55e',
    defaultDim: 52,
    theme: {
      bg_main: '#0b1411',
      bg_sidebar: '#060c0a',
      bg_card: '#11211b',
      bg_hover: '#183329',
      border: '#2dd4bf',
      text_primary: '#ecfdf5',
      text_secondary: '#b6dfd0',
      text_muted: '#6ea08e',
      user_bubble_bg: '#0e2820',
      user_bubble_border: '#22c55e',
      user_bubble_text: '#eafff5',
      send_bg: '#22c55e',
      send_fg: '#04140d',
    },
  },
  {
    id: 'matrix_fbskin',
    name: 'Matrix',
    kind: 'fbskin',
    preview: 'skins/previews/matrix_fbskin.png',
    download: 'skins/matrix_fbskin.fbskin',
    dot: '#39ff14',
    defaultDim: 58,
    theme: {
      bg_main: '#040a04',
      bg_sidebar: '#020602',
      bg_card: '#081408',
      bg_hover: '#102610',
      border: '#22c55e',
      text_primary: '#dcfce7',
      text_secondary: '#86efac',
      text_muted: '#4d9b64',
      user_bubble_bg: '#0a1f0a',
      user_bubble_border: '#39ff14',
      user_bubble_text: '#ecfff0',
      send_bg: '#39ff14',
      send_fg: '#020802',
    },
  },
  {
    id: 'sunset_fbskin',
    name: 'Twilight Sunset',
    kind: 'fbskin',
    preview: 'skins/previews/sunset_fbskin.png',
    download: 'skins/sunset_fbskin.fbskin',
    dot: '#f59e0b',
    defaultDim: 54,
    theme: {
      bg_main: '#19101f',
      bg_sidebar: '#110a16',
      bg_card: '#27172e',
      bg_hover: '#362040',
      border: '#f59e0b',
      text_primary: '#fff7ed',
      text_secondary: '#f3d5bc',
      text_muted: '#b993a8',
      user_bubble_bg: '#351b2d',
      user_bubble_border: '#fb923c',
      user_bubble_text: '#fff7ed',
      send_bg: '#f59e0b',
      send_fg: '#1f1103',
    },
  },
];

let _activeThemeDemo = FLAGSHIP_FBSKINS[0];

function scrollGuideTo(id) {
  const el = document.getElementById(id);
  if (!el) return;
  const reduce = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  el.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
}

function getAllSkins() {
  return DEFAULT_SKINS;
}

function applyThemeToStage(item) {
  const stage = document.getElementById('fbThemeStage');
  const bg = document.getElementById('fbAppBg');
  const badge = document.getElementById('fbActiveThemeBadge');
  const dlBtn = document.getElementById('fbThemeDownloadBtn');
  const dimWrap = document.getElementById('fbDimControlWrap');
  const dimSlider = document.getElementById('fbThemeDimSlider');
  const dimVal = document.getElementById('fbThemeDimValue');
  if (!stage || !item) return;

  _activeThemeDemo = item;
  const t = item.theme;
  stage.style.setProperty('--fb-bg', t.bg_main);
  stage.style.setProperty('--fb-sidebar', t.bg_sidebar);
  stage.style.setProperty('--fb-card', t.bg_card);
  stage.style.setProperty('--fb-hover', t.bg_hover);
  stage.style.setProperty('--fb-border', t.border);
  stage.style.setProperty('--fb-text', t.text_primary);
  stage.style.setProperty('--fb-text-2', t.text_secondary);
  stage.style.setProperty('--fb-muted', t.text_muted);
  stage.style.setProperty('--fb-user-bg', t.user_bubble_bg);
  stage.style.setProperty('--fb-user-border', t.user_bubble_border);
  stage.style.setProperty('--fb-user-text', t.user_bubble_text || t.text_primary);
  stage.style.setProperty('--fb-send-bg', t.send_bg);
  stage.style.setProperty('--fb-send-fg', t.send_fg);

  if (item.kind === 'fbskin' && item.preview) {
    bg.style.backgroundImage = `url('${item.preview}')`;
    const dim = item.defaultDim ?? 55;
    stage.style.setProperty('--fb-scrim-alpha', (dim / 100).toFixed(2));
    if (dimSlider) dimSlider.value = String(dim);
    if (dimVal) dimVal.textContent = `${dim}%`;
    if (dimWrap) dimWrap.style.opacity = '1';
    if (badge) badge.textContent = `${item.name} · .fbskin v2`;
    if (dlBtn) {
      dlBtn.textContent = '⬇ Download .fbskin';
      dlBtn.href = item.download;
      dlBtn.setAttribute('download', '');
      dlBtn.onclick = null;
    }
  } else {
    bg.style.backgroundImage = 'none';
    stage.style.setProperty('--fb-scrim-alpha', '0');
    if (dimWrap) dimWrap.style.opacity = '0.35';
    if (dimVal) dimVal.textContent = 'Color';
    if (badge) badge.textContent = `${item.name} · .json`;
    if (dlBtn) {
      dlBtn.textContent = '⬇ Download .json';
      dlBtn.href = '#themes';
      dlBtn.removeAttribute('download');
      dlBtn.onclick = (e) => {
        e.preventDefault();
        downloadThemeObjectAsJson(item.theme);
      };
    }
  }

  document.querySelectorAll('.fb-theme-chip').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.demoId === item.id);
  });
}

function setThemeDemoDim(val) {
  const stage = document.getElementById('fbThemeStage');
  const dimVal = document.getElementById('fbThemeDimValue');
  if (!stage || !_activeThemeDemo || _activeThemeDemo.kind !== 'fbskin') return;
  const pct = Math.max(20, Math.min(90, Number(val) || 55));
  stage.style.setProperty('--fb-scrim-alpha', (pct / 100).toFixed(2));
  if (dimVal) dimVal.textContent = `${pct}%`;
}

function selectThemeDemo(id) {
  const found =
    FLAGSHIP_FBSKINS.find((s) => s.id === id) ||
    DEFAULT_SKINS.find((s) => s.id === id);
  if (found) applyThemeToStage(found);
}

function downloadThemeObjectAsJson(themeObj) {
  const jsonStr = JSON.stringify(themeObj, null, 2) + '\n';
  const blob = new Blob([jsonStr], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${themeObj.id || 'custom_theme'}.json`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  URL.revokeObjectURL(url);
}

function updateLiveThemePreview() {
  applyThemeToStage(_activeThemeDemo);
}

function renderSkinGallery() {
  const skinWrap = document.getElementById('fbFbskinChips');
  const colorWrap = document.getElementById('fbColorThemeChips');
  if (!skinWrap || !colorWrap) return;

  skinWrap.innerHTML = FLAGSHIP_FBSKINS.map(
    (s) =>
      `<button type="button" class="fb-theme-chip" data-demo-id="${escapeHtml(s.id)}" onclick="selectThemeDemo(this.dataset.demoId)">` +
      `<span class="fb-chip-dot" style="background:${s.dot}"></span>${escapeHtml(s.name)}</button>`
  ).join('');

  colorWrap.innerHTML = DEFAULT_SKINS.map(
    (s) =>
      `<button type="button" class="fb-theme-chip" data-demo-id="${escapeHtml(s.id)}" onclick="selectThemeDemo(this.dataset.demoId)">` +
      `<span class="fb-chip-dot" style="background:${s.theme.send_bg}"></span>${escapeHtml(s.name.replace(/\s*\([^)]*\)/, ''))}</button>`
  ).join('');

  applyThemeToStage(FLAGSHIP_FBSKINS[0]);
}

// ================= DONOR WALL =================
function renderDonorWall() {
  const grid = document.getElementById('donorWallGrid');
  if (!grid) return;
  grid.innerHTML = DEFAULT_DONORS.map(
    (d) => `
    <div class="donor-card">
      <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:6px;">
        <strong>${escapeHtml(d.name)}</strong>
        <span class="badge-donor">${escapeHtml(d.tier)}</span>
      </div>
      <p class="muted-sub">${escapeHtml(d.note)}</p>
    </div>
  `
  ).join('');
}

// ================= READ-ONLY CODE VIEWER =================
function renderCodeExplorer() {
  const listEl = document.getElementById('codeFileList');
  if (!listEl) return;
  const files = Object.keys(CODE_EXCERPTS);
  listEl.innerHTML = files
    .map(
      (fname, idx) => `
    <button type="button" class="code-file-btn ${idx === 0 ? 'active' : ''}" data-file-name="${escapeHtml(fname)}" onclick="selectCodeFile(this.dataset.fileName, this)" aria-controls="codeViewerContent">
      ${escapeHtml(fname)}
    </button>
  `
    )
    .join('');
  selectCodeFile(files[0]);
}

function selectCodeFile(fname, btnEl) {
  if (btnEl) {
    document.querySelectorAll('.code-file-btn').forEach((b) => b.classList.remove('active'));
    btnEl.classList.add('active');
  }
  const titleEl = document.getElementById('codeViewerTitle');
  const preEl = document.getElementById('codeViewerContent');
  if (titleEl) titleEl.textContent = fname;
  if (preEl) preEl.textContent = CODE_EXCERPTS[fname] || '';
}

function escapeHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function compareVersionTags(a, b) {
  function _parse(v) {
    const m = String(v || '').trim().match(/^v?(\d+)(?:\.(\d+))?(?:\.(\d+))?\.?([a-z]*)$/i);
    if (!m) return [0, 0, 0, String(v || '').toLowerCase()];
    return [
      parseInt(m[1] || '0', 10),
      parseInt(m[2] || '0', 10),
      parseInt(m[3] || '0', 10),
      String(m[4] || '').toLowerCase(),
    ];
  }
  const ta = _parse(a);
  const tb = _parse(b);
  for (let i = 0; i < 3; i++) {
    if (ta[i] !== tb[i]) return ta[i] < tb[i] ? -1 : 1;
  }
  if (ta[3] === tb[3]) return 0;
  return ta[3] < tb[3] ? -1 : 1;
}

// ================= DYNAMIC GITHUB RELEASE AUTO-UPDATER =================
async function autoUpdateLatestRelease() {
  try {
    const res = await fetch('https://api.github.com/repos/bm069au/fairybread/releases/latest');
    if (!res.ok) return;
    const release = await res.json();
    if (!release || !release.tag_name) return;

    const rawTag = release.tag_name;
    const cleanTag = rawTag.replace(/-beta$/i, '');

    // Never downgrade if fetched release tag is older than the currently published baseline
    const currentSiteVersion = 'v1.0.0.d';
    if (compareVersionTags(cleanTag, currentSiteVersion) < 0) {
      return;
    }

    const assets = release.assets || [];
    const installerAsset =
      assets.find((a) => {
        const n = a.name.toLowerCase();
        return n.endsWith('.exe') && n.includes('setup');
      }) ||
      assets.find((a) => {
        const n = a.name.toLowerCase();
        return n.endsWith('.zip') && (n.includes('setup') || n.includes('installer') || n.includes('win'));
      }) ||
      assets.find((a) => {
        const n = a.name.toLowerCase();
        return n.endsWith('.exe') || n.endsWith('.zip');
      }) ||
      assets[0];

    const downloadUrl = installerAsset
      ? installerAsset.browser_download_url
      : `https://github.com/bm069au/fairybread/releases/tag/${rawTag}`;

    const isBetaTag = /-beta$/i.test(rawTag);
    const labelVersion = isBetaTag ? `BETA ${cleanTag}` : cleanTag;

    document.querySelectorAll('.brand-tag.dynamic-version-tag').forEach((el) => {
      el.textContent = labelVersion;
    });
    document.querySelectorAll('.dynamic-version-text').forEach((el) => {
      el.textContent = cleanTag;
    });

    document.querySelectorAll('.dynamic-download-btn').forEach((btn) => {
      btn.href = downloadUrl;
      if (btn.id === 'heroDownloadBtn') {
        btn.textContent = `Download ${cleanTag} ↓`;
      } else if (btn.classList.contains('btn-download-sm')) {
        btn.textContent = `Download ${cleanTag}`;
      } else if (btn.classList.contains('btn-tier')) {
        btn.textContent = `⬇ Download ${cleanTag} (14-Day Trial)`;
      } else {
        btn.textContent = `⬇ Download Fairybread ${cleanTag}`;
      }
    });
  } catch (err) {
    console.debug('[Fairybread] Release auto-resolve fallback:', err);
  }
}

window.addEventListener('hashchange', () => {
  switchTab(getRequestedTabFromUrl(), { skipHash: true });
});

document.addEventListener('DOMContentLoaded', () => {
  clearLegacyWebsiteCaches();
  const initialTab = getRequestedTabFromUrl();
  switchTab(initialTab, { skipHash: true, skipScroll: true });
  autoUpdateLatestRelease();
  renderNews();
  renderSkinGallery();
  renderDonorWall();
  renderCodeExplorer();
  initFairybreadPhysicalDisplay();
  initFairybreadFairyEasterEgg();
});

function initFairybreadPhysicalDisplay() {
  const consoleEl = document.getElementById('fb-console');
  if (!consoleEl) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches) return;

  let raf = 0;
  let targetRx = 0;
  let targetRy = 0;
  let rx = 0;
  let ry = 0;
  const max = 2.2;

  consoleEl.style.setProperty('--fb-rx', '0deg');
  consoleEl.style.setProperty('--fb-ry', '0deg');

  consoleEl.addEventListener('pointerenter', () => {
    consoleEl.classList.add('fb-tilting');
  });

  consoleEl.addEventListener('pointermove', (event) => {
    const rect = consoleEl.getBoundingClientRect();
    const x = Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    const y = Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height));
    targetRy = (x - 0.5) * 2 * max;
    targetRx = (0.5 - y) * 2 * max;
    if (!updateTilt._lightRaf) {
      updateTilt._lightRaf = requestAnimationFrame(() => {
        updateTilt._lightRaf = 0;
        const lightX = max ? ((targetRy / (2 * max)) + 0.5) * 100 : 50;
        const lightY = max ? (0.5 - (targetRx / (2 * max))) * 100 : 50;
        consoleEl.style.setProperty('--fb-light-x', `${lightX.toFixed(2)}%`);
        consoleEl.style.setProperty('--fb-light-y', `${lightY.toFixed(2)}%`);
      });
    }
    if (!raf) raf = requestAnimationFrame(updateTilt);
  });

  consoleEl.addEventListener('pointerleave', () => {
    consoleEl.classList.remove('fb-tilting');
    targetRx = 0;
    targetRy = 0;
    if (!raf) raf = requestAnimationFrame(updateTilt);
  });

  function updateTilt() {
    rx += (targetRx - rx) * 0.18;
    ry += (targetRy - ry) * 0.18;
    consoleEl.style.setProperty('--fb-rx', `${rx.toFixed(3)}deg`);
    consoleEl.style.setProperty('--fb-ry', `${ry.toFixed(3)}deg`);
    if (Math.abs(targetRx - rx) > 0.01 || Math.abs(targetRy - ry) > 0.01) {
      raf = requestAnimationFrame(updateTilt);
    } else {
      raf = 0;
      rx = targetRx;
      ry = targetRy;
      consoleEl.style.setProperty('--fb-rx', `${rx.toFixed(3)}deg`);
      consoleEl.style.setProperty('--fb-ry', `${ry.toFixed(3)}deg`);
    }
  }
}

function initFairybreadFairyEasterEgg() {
  const logo = document.getElementById('brand-logo-img');
  if (!logo || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  let flying = false;
  logo.addEventListener('click', (event) => {
    event.stopPropagation();
    if (flying) return;
    flying = true;
    launchFairyFlight(logo, () => {
      flying = false;
    });
  });
}

function launchFairyFlight(logo, done) {
  const src = logo.currentSrc || logo.src;
  if (!src) {
    done();
    return;
  }

  const layer = document.createElement('div');
  layer.className = 'fb-flight-layer';
  layer.style.position = 'fixed';
  layer.style.inset = '0';
  layer.style.pointerEvents = 'none';
  layer.style.zIndex = '9999';
  document.body.appendChild(layer);

  const sparkleLayer = document.createElement('div');
  sparkleLayer.className = 'fb-flight-layer fb-flight-sparkles';
  sparkleLayer.style.position = 'absolute';
  sparkleLayer.style.inset = '0';
  sparkleLayer.style.pointerEvents = 'none';
  layer.appendChild(sparkleLayer);

  const sprite = document.createElement('img');
  sprite.src = src;
  sprite.alt = '';
  sprite.className = 'fb-flight-sprite';
  const rect = logo.getBoundingClientRect();
  sprite.style.width = `${rect.width}px`;
  sprite.style.height = `${rect.height}px`;
  sprite.style.position = 'absolute';
  sprite.style.left = `${rect.left}px`;
  sprite.style.top = `${rect.top}px`;
  sprite.style.pointerEvents = 'none';
  sprite.style.willChange = 'left, top, transform';
  sprite.style.transformOrigin = 'center center';
  layer.appendChild(sprite);

  const colors = ['#ffbd59', '#ffd28c', '#f472b6', '#a78bfa', '#34d399'];
  const start = { x: rect.left, y: rect.top };
  const control1 = { x: window.innerWidth * 0.72, y: window.innerHeight * 0.18 };
  const control2 = { x: window.innerWidth * 0.28, y: window.innerHeight * 0.62 };
  const end = { x: rect.left, y: rect.top };

  function cubicPoint(t, p0, p1, p2, p3) {
    const mt = 1 - t;
    const a = mt * mt * mt;
    const b = 3 * mt * mt * t;
    const c = 3 * mt * t * t;
    const d = t * t * t;
    return {
      x: a * p0.x + b * p1.x + c * p2.x + d * p3.x,
      y: a * p0.y + b * p1.y + c * p2.y + d * p3.y
    };
  }

  const duration = 3500;
  const startTime = performance.now();
  let lastSparkleAt = 0;

  logo.classList.add('fb-fairy-away');

  function spawnSparkle(x, y) {
    const sparkle = document.createElement('span');
    sparkle.className = 'fb-flight-sparkle';
    if (Math.random() > 0.82) sparkle.classList.add('fb-sparkle-star');
    const size = 3 + Math.random() * 4;
    sparkle.style.setProperty('--spark-size', `${size}px`);
    sparkle.style.color = colors[Math.floor(Math.random() * colors.length)];
    sparkle.style.left = `${x + (Math.random() - 0.5) * 64}px`;
    sparkle.style.top = `${y + (Math.random() - 0.5) * 64}px`;
    sparkleLayer.appendChild(sparkle);
    sparkle.addEventListener('animationend', () => sparkle.remove(), { once: true });
    setTimeout(() => sparkle.remove(), 900);
  }

  function tick(now) {
    const raw = Math.min(1, (now - startTime) / duration);
    const t = raw * raw * (3 - 2 * raw);
    const liveRect = logo.getBoundingClientRect();
    const liveEnd = { x: liveRect.left, y: liveRect.top };
    const pos = cubicPoint(t, start, control1, control2, liveEnd);
    const scale = 1 + Math.sin(t * Math.PI) * 0.35;
    const rotation = 14 * Math.sin(t * Math.PI * 1.5) - 4 * Math.sin(t * Math.PI * 3);
    sprite.style.left = `${pos.x}px`;
    sprite.style.top = `${pos.y}px`;
    sprite.style.transform = `scale(${scale}) rotate(${rotation}deg)`;
    if (now - lastSparkleAt > 48) {
      lastSparkleAt = now;
      spawnSparkle(pos.x + rect.width * 0.5, pos.y + rect.height * 0.5);
    }
    if (raw < 1) {
      requestAnimationFrame(tick);
    } else {
      sprite.style.transition = 'opacity 140ms ease';
      sprite.style.opacity = '0';
      logo.classList.remove('fb-fairy-away');
      setTimeout(() => {
        layer.remove();
        done();
      }, 160);
    }
  }

  requestAnimationFrame(tick);
}
