# Workspace Architecture Map

- **Base directory:** `C:\Palace_Live`
- **Generated (UTC):** 2026-12-20T04:49:28.061711+00:00
- **Totals:** 106 modules, 194 classes, 3413 functions and methods, 131930 lines
- Automatically refreshed when the atlas is rebuilt after edits.

## System Flows & Invariants

### Coding Pipeline

User request -> context & policy -> provider/council work -> reviewed patch -> validation -> promotion.

**Steps:** request -> access_policy -> orchestrator -> provider_or_council -> idle_patch_validation -> staging -> promotion

**Invariants:**
- Respect write exclusions and approval policy before modifying files.
- Review the exact diff and compile changed Python files before promotion.
- Do not describe staged or proposed changes as live until verified.

### Credit Guard Waiting Jobs

Provider credit or cooldown conditions defer eligible work without losing or duplicating jobs.

**Steps:** job_claim -> provider_policy_check -> wallet_or_cooldown_check -> wait_or_run -> record_result

**Invariants:**
- A waiting job remains recoverable and is not reported as completed.
- Cooldown timestamps are treated as provider state, not universal vendor capability limits.
- Repeated identical failures are bounded and do not create unbounded retry loops.

### Picture Studio

Picture Studio turns a user-approved visual request into a generated image and presents the result.

**Steps:** request -> prompt_and_options -> consent_or_policy_check -> image_provider -> result_validation -> display_or_save

**Invariants:**
- Do not generate an image unless explicitly requested.
- Provider failures surface without claiming a false successful image.
- Preserve requested output intent and content safeguards.

### Voice Talk Mode

Talk Mode coordinates microphone input, speech recognition, response generation, and speech output.

**Steps:** capture -> transcribe -> route_request -> generate_response -> select_voice -> speak -> stop_or_cleanup

**Invariants:**
- Stopping or disabling Talk Mode releases active audio resources.
- Voice selection follows active speech engine settings.
- Input-only and full conversation modes remain distinguishable.

## Module Directory

### `access_policy.py` — 494 lines

Deterministic AI Access Permissions & Write Exclusion Policy for Fairybread.

**Key symbols:**
- `class AccessDecision` (79-83)
- `normalize_permission_mode` (86-92)
- `normalize_exclusion_path_str` (95-101)
- `_canonicalize_path` (104-111)
- `_sanitize_exclusions` (114-141)
- `list_local_drives` (144-155) — Return available drive roots using Windows bitmask without touching any drive filesystem.
- `load_access_permissions` (158-188)
- `save_access_permissions` (191-215)
- `match_write_exclusion` (218-250) — Return the most specific matching Write Exclusion entry for target_path, or None.
- `evaluate_path_access` (253-304) — Evaluate read/write/patch/delete against Write Exclusion List first, then Action Mode.

**Top dependencies:** `__future__`, `ctypes`, `dataclasses`, `os`, `palace_config`, `pathlib`, `re`, `typing`

### `ask_council.py` — 130 lines

Foreman Bridge (ask_council.py) — Lets Max (Antigravity) dispatch prompts to the Palace AI Council.

**Key symbols:**
- `run_foreman_query` (21-92)
- `main` (95-126)

**Top dependencies:** `__future__`, `argparse`, `bootstrap`, `credential_store`, `os`, `palace_config`, `pathlib`, `provider_loader` (+2 more)

### `ask_gpt.py` — 150 lines

**Key symbols:**
- `load_api_key` (13-19)

**Top dependencies:** `datetime`, `openai_provider`, `os`, `subprocess`, `sys`

### `ask_gpt_WORKING_BACKUP.py` — 157 lines

**Top dependencies:** `datetime`, `openai`, `os`, `subprocess`, `sys`

### `ask_memory.py` — 65 lines

**Key symbols:**
- `clean_output` (4-7)
- `search_memory` (9-25)

**Top dependencies:** `subprocess`, `sys`

### `atlas_service.py` — 1041 lines

Static best-effort architecture atlas for Fairybread's codebase.

**Key symbols:**
- `_sandbox_root` (33-54)
- `_atlas_path` (57-58)
- `_flows_path` (61-62)
- `_atomic_json_write` (65-82)
- `_read_json` (85-89)
- `_default_source_root` (92-100)
- `_fallback_python_files` (103-110)
- `_editable_python_files` (113-140) — Safely resolve Python files handling both Path lists and (Path, relposix) tuples.
- `_signature` (143-149)
- `_end_line` (152-153)

**Top dependencies:** `__future__`, `ast`, `datetime`, `inspect`, `json`, `os`, `palace_ouroboros`, `pathlib` (+5 more)

### `attachment_service.py` — 859 lines

Local text and image attachment extraction. Original files are never modified or uploaded blindly.

**Key symbols:**
- `get_uploaded_files_dir` (12-19)
- `_hash_file_sha256` (22-27)
- `_archive_uploaded_bytes` (30-54)
- `_archive_uploaded_file_stream` (57-87) — Compute full SHA-256 and stream-copy untouched file to uploaded_files/ without loading into RAM.
- `_get_transcript_cache_dir` (129-136)
- `_lookup_cached_transcript_by_sha256` (139-152)
- `_save_cached_transcript_by_sha256` (155-164)
- `class Attachment` (168-184)
- `Attachment.name` (183-184)
- `_detect_valid_image` (187-206) — Validate image magic headers and return (mime_type, width, height) when valid.

**Top dependencies:** `PIL`, `PySide6.QtCore`, `PySide6.QtGui`, `base64`, `credential_store`, `dataclasses`, `docx`, `docx.table` (+15 more)

### `automations_service.py` — 347 lines

Crash-safe recurring background automations store and scheduler for Fairybread.

**Key symbols:**
- `default_automations_path` (15-17)
- `_is_pid_alive` (20-52)
- `_parse_hhmm` (55-63)
- `compute_next_run_at` (66-93) — Return the next ISO timestamp strictly after `now`.
- `_normalize_job` (96-134)
- `load_automations` (137-147)
- `save_automations` (150-159)
- `upsert_automation` (162-189)
- `set_automation_enabled` (192-206)
- `delete_automation` (209-216)

**Top dependencies:** `__future__`, `ctypes`, `datetime`, `json`, `os`, `pathlib`, `threading`, `typing` (+1 more)

### `backup_service.py` — 738 lines

Complete Atomic ZIP Backup & Restore Service for Fairybread ('All of It' — Settings, API Keys, Sessions, Memory Palace, Idle Palace, Themes & Images) with AES-256-GCM Password Lock.

**Key symbols:**
- `_get_machine_fingerprint` (23-34) — Return a non-sensitive hash of the current machine/user so cross-machine restores know whether DPAPI keys are valid.
- `get_palace_appdata_root` (37-40)
- `encrypt_vault_payload` (43-64) — Encrypt a dictionary of sensitive settings & API keys with PBKDF2-HMAC-SHA256 + AES-256-GCM.
- `decrypt_vault_payload` (67-88) — Decrypt a password-locked AES-256-GCM backup vault, raising PermissionError on bad password.
- `_extract_decrypted_api_keys` (91-109) — Read credentials.json (or live CredentialStore) and decrypt all DPAPI keys in memory.
- `create_full_backup_zip` (112-287) — Create an atomic, SHA-256 checksummed ZIP archive of Fairybread Palace Memory, Conversations,
- `_safe_resolve_under` (290-299) — Resolve `rel_path` strictly inside `base_dir` to block ZipSlip / path traversal.
- `_assess_backup_version_compatibility` (302-366) — Compare backup app/format versions against this Fairybread build and explain how Fairybread handles mismatches.
- `inspect_backup_zip` (369-405) — Read backup manifest.json cleanly without extracting files, reporting contents and password status.
- `restore_full_backup_zip` (408-705) — Verify SHA-256 manifest checksums, unlock AES-256-GCM password-protected API keys (if present)

**Top dependencies:** `__future__`, `base64`, `credential_store`, `cryptography.hazmat.primitives.ciphers.aead`, `datetime`, `hashlib`, `json`, `memory_service` (+10 more)

### `bootstrap.py` — 78 lines

**Key symbols:**
- `build_palace` (10-78)

**Top dependencies:** `context_service`, `dispatcher`, `memory_service`, `orchestrator`, `palace_config`, `provider_registry`, `providers`, `synthesizer`

### `build_release.py` — 702 lines

Reproducible Release Build Pipeline for Fairybread (64-bit .exe + Inno Setup .exe + Microsoft Store .msix + Ed25519 Integrity).

**Key symbols:**
- `find_iscc_exe` (50-61)
- `find_makeappx_exe` (64-71)
- `_write_pe_version_file` (74-122)
- `stage_clean_source` (125-172)
- `write_pyinstaller_spec` (175-371)
- `compile_pyinstaller_edition` (374-447)
- `compile_inno_setup` (450-478)
- `_generate_msix_tile_assets` (481-517)
- `build_msix_package` (520-616)
- `main` (619-698)

**Top dependencies:** `__future__`, `argparse`, `glob`, `integrity_service`, `json`, `os`, `palace_config`, `pathlib` (+4 more)

### `catalog_sync.py` — 657 lines

Live model catalog, pricing rate auto-sync, and verified release update checker for Fairybread.

**Key symbols:**
- `parse_version_tuple` (46-56) — Parse Fairybread version strings ('0.9.1', 'v0.9.1g', '0.9.2a') into a sortable tuple.
- `compare_versions` (59-67) — Return -1 if v_a < v_b, 0 if equal, 1 if v_a > v_b.
- `_valid_float` (70-79)
- `_safe_https_url` (91-107)
- `validate_catalog_payload` (110-209) — Strictly sanitize an untrusted remote catalog dict into whitelisted data fields only.
- `apply_catalog_overrides` (212-248) — Apply validated pricing rates and catalog models in memory (never touches user config files).
- `export_bundled_catalog_json` (251-285) — Export a clean catalog.json manifest from Fairybread's bundled pricing and provider defaults.
- `_default_fetcher` (288-307)
- `_read_cache` (310-317)
- `_atomic_write_json_text` (320-341) — Write text atomically to target_path using a unique temp file in the same directory.

**Top dependencies:** `__future__`, `cost_service`, `datetime`, `hashlib`, `json`, `math`, `os`, `palace_config` (+9 more)

### `cerebras_provider.py` — 58 lines

**Key symbols:**
- `class CerebrasProvider` (11-58)
- `CerebrasProvider.__init__` (12-31)
- `CerebrasProvider.generate` (33-58)

**Top dependencies:** `cerebras.cloud.sdk`, `cost_service`, `httpx`, `providers`

### `cohere_provider.py` — 257 lines

**Key symbols:**
- `_field` (21-22)
- `_label` (24-25)
- `_text` (27-33)
- `_usage_dict` (35-48)
- `_content_deltas` (50-69)
- `class CohereProvider` (71-257)
- `CohereProvider.__init__` (72-85)
- `CohereProvider.generate_stream` (87-197)
- `CohereProvider.generate` (199-257)

**Top dependencies:** `__future__`, `cohere`, `collections.abc`, `concurrent.futures`, `contextlib`, `cost_service`, `providers`, `queue` (+8 more)

### `companion_actions.py` — 336 lines

Shared Natural-Language Companion Action Layer for Fairybread.

**Key symbols:**
- `clean_valid_agent_name` (147-154) — Validate a candidate AI name, rejecting reserved/junk words and 'auto'.
- `normalize_provider_alias` (157-160) — Resolve a spoken/typed provider name (e.g. 'ChatGPT', 'DeepSeek') to its canonical provider ID.
- `parse_natural_rename_commands` (163-223) — Extract (provider_id, new_name) pairs from natural English sentences.
- `is_pick_name_request` (226-228) — Return True if the user is asking the AI to choose its own name.
- `extract_picked_name_tag` (231-243) — Extract and strip `[MY_NAME: ChosenName]` from an AI reply.
- `parse_standing_style_rules` (246-269) — Extract durable user style/behavior rules from natural phrasing (including short nudges).
- `is_referential_draw_request` (272-277) — Return True for short referential draw prompts like 'draw that for me' or 'turn that into a cartoon'.
- `class RiffBuffer` (281-319) — Session-scoped rolling buffer of recent conversational turns for 'draw that' and callbacks.
- `RiffBuffer.add` (289-302)
- `RiffBuffer.clear` (304-305)

**Top dependencies:** `__future__`, `dataclasses`, `re`, `typing`

### `context_service.py` — 468 lines

**Key symbols:**
- `normalize_message_entry` (17-74)
- `_compact_historical_attachments` (77-100) — Compact previously-sent attachment text dumps into 1-line stubs so files are read once.
- `class ContextService` (103-468)
- `ContextService.__init__` (104-119)
- `ContextService.append` (121-170)
- `ContextService.append_exchange` (172-270) — Persist the user's question, any peer speaker messages, and the final answer.
- `ContextService.get_latest_pending_proposal` (272-296) — Return an open application-owned proposal only when the immediately preceding exchange offered one.
- `ContextService.read_messages` (298-316)
- `ContextService.read_entry` (318-345) — Resolve a source ID to its full stored entry, without prompt clipping.
- `ContextService.load_recent` (347-454) — Return the newest history within a strict prompt character budget.

**Top dependencies:** `datetime`, `json`, `os`, `pathlib`, `re`, `threading`, `typing`, `uuid`

### `cost_service.py` — 884 lines

Live Multi-Modal Conversation Cost Metering & Ledger Service for Fairybread.

**Key symbols:**
- `estimate_tokens_from_text` (136-140)
- `_usage_attr_optional_int` (143-158)
- `_usage_attr_int` (161-163)
- `extract_sdk_usage_tokens` (166-237) — Extract (input_tokens, output_tokens) from OpenAI/Gemini/Groq/Mistral/Cerebras/Cohere responses.
- `_lookup_model_rates` (243-258)
- `estimate_llm_cost_usd` (264-292) — Estimate LLM turn cost in USD with differential Gemini 4 cache read (-0.95x) and write (+0.25x) accounting.
- `estimate_tts_cost_usd` (295-320)
- `estimate_stt_cost_usd` (323-338)
- `estimate_image_cost_usd` (341-346)
- `format_usd_compact` (349-357)

**Top dependencies:** `__future__`, `dataclasses`, `datetime`, `json`, `os`, `palace_config`, `pathlib`, `sys` (+4 more)

### `credential_store.py` — 301 lines

**Key symbols:**
- `class _DATA_BLOB` (20-24)
- `_make_blob` (27-29)
- `dpapi_encrypt` (32-68) — Encrypt string using Windows DPAPI (CryptProtectData) with CRYPTPROTECT_UI_FORBIDDEN (silent, per-user).
- `dpapi_decrypt` (71-106) — Decrypt a `dpapi:<base64>` string using Windows DPAPI (CryptUnprotectData).
- `set_idle_vault_lock` (109-112) — When True, background worker threads are blocked from reading raw keys directly via CredentialStore.
- `redact_secrets` (115-123) — Scrub any known API key substrings before text is written to logs, Idle Palace, or UI.
- `_default_local_credentials_path` (126-130)
- `class CredentialStore` (133-301)
- `CredentialStore.__init__` (134-154)
- `CredentialStore._resolve_readable_path` (156-165)

**Top dependencies:** `base64`, `ctypes`, `json`, `os`, `palace_config`, `pathlib`, `threading`, `typing`

### `dispatcher.py` — 1232 lines

**Key symbols:**
- `_strip_duplicate_inline_history` (51-59) — Remove duplicate inline history when structured turns are passed natively.
- `_symbol` (62-73)
- `_state` (75-76)
- `_notify` (78-93)
- `_positive` (95-100)
- `_cancelled` (102-104)
- `_abort` (106-111)
- `_resolve_override` (113-124)
- `_override_model_tick` (126-145)
- `_legacy_kwargs` (147-162)

**Top dependencies:** `__future__`, `concurrent.futures`, `dataclasses`, `functools`, `importlib`, `inspect`, `palace_config`, `provider_registry` (+11 more)

### `docs/app.js` — 415 lines

Fairybread.me — 2026 Concept 3 ("Creative Pro Workstation") Interactive Portal Engine

**Key symbols:**
- `function setShowcaseSlide` (40-40)
- `method setShowcaseSlide` (40-40)
- `function pauseShowcase` (56-56)
- `method pauseShowcase` (56-56)
- `function startShowcaseLoop` (60-60)
- `method startShowcaseLoop` (60-60)
- `function openCurrentShowcaseLightbox` (69-69)
- `method openCurrentShowcaseLightbox` (69-69)
- `function switchTab` (77-77)
- `method switchTab` (77-77)

### `docs/features.html` — 13 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <meta http-equiv="refresh" content="0; url=index.html#features" />` (6-6)
- `element <title>` (7-7)
- `element <script>` (8-8)
- `element <body>` (10-10)
- `element <p>` (11-11)

### `docs/forum.html` — 33 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <meta name="robots" content="noindex, follow" />` (6-6)
- `element <link rel="canonical" href="https://fairybread.me/" />` (7-7)
- `element <meta http-equiv="refresh" content="0; url=https://github.com/bm069au/fairybread/discussions" />` (8-8)
- `element <title>` (9-9)
- `element <link rel="icon" type="image/png" href="fairybread_icon.png" />` (10-10)
- `element <link rel="stylesheet" href="styles.css?v=0.96f" />` (11-11)

### `docs/index.html` — 676 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <title>` (6-6)
- `element <meta name="description" content="Fairybread is a native Windows 10/11 AI workstation for creating, coding, talking and directing — featuring 10+ frontier &amp;` (7-7)
- `element <meta property="og:type" content="website" />` (10-10)
- `element <meta property="og:title" content="Fairybread — Creative Pro Workstation" />` (11-11)
- `element <meta property="og:description" content="Native Windows desktop workstation for Multi-AI direct steering, 4K picture generation, 3D voice directorship, and loca` (12-12)
- `element <meta property="og:image" content="fairybread_icon.png" />` (13-13)

### `docs/styles.css` — 1204 lines

==========================================================================

**Key symbols:**
- `selector :root` (7-7)
- `selector *, *::before, *::after` (47-47)
- `selector html` (51-51)
- `selector body` (56-56)
- `selector .sprinkle-hairline` (74-74)
- `selector .container` (84-84)
- `selector .site-header` (91-91)
- `selector .header-inner` (104-104)
- `selector .brand` (111-111)
- `selector .brand-logo-wrap` (119-119)

### `docs/terms.html` — 77 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <link rel="canonical" href="https://fairybread.me/terms.html" />` (6-6)
- `element <title>` (7-7)
- `element <link rel="icon" type="image/png" href="fairybread_icon.png" />` (8-8)
- `element <link rel="stylesheet" href="styles.css?v=0.97b" />` (9-9)
- `element <style>` (10-10)
- `element <body>` (18-18)

### `docs/verify.html` — 74 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="utf-8">` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1">` (5-5)
- `element <title>` (6-6)
- `element <style>` (7-7)
- `element <body>` (20-20)
- `element <h1>` (21-21)
- `element <p class="muted">` (22-22)
- `element <div id="dropZone" class="drop">` (23-23)

### `email_service.py` — 1105 lines

Exhaustive Email Connector (IMAP/SMTP + Microsoft Graph) and Desktop/Email Notification Engine for Fairybread.

**Key symbols:**
- `load_email_settings` (141-147)
- `save_email_settings` (150-177)
- `get_email_password` (180-182)
- `_resolve_email_credentials` (185-197) — Return `(cfg, addr, pw, error_message)` without logging or exposing secrets.
- `is_email_configured` (200-205)
- `_decode_mime_header` (208-222)
- `_sanitize_untrusted_email_body` (225-239) — Strip HTML tags and neutralize any Fairybread action tags inside external emails to block prompt injection.
- `class _HTMLTextExtractor` (242-269) — Stdlib HTML-to-text converter that skips script/style blocks and preserves block line breaks.
- `_HTMLTextExtractor.__init__` (248-251)
- `_HTMLTextExtractor.handle_starttag` (253-258)

**Top dependencies:** `__future__`, `credential_store`, `dataclasses`, `email`, `email.header`, `email.message`, `email.utils`, `html` (+13 more)

### `fairybread_mcp.py` — 1429 lines

Universal MCP (Model Context Protocol) Server & Bidirectional Agent Bridge for Fairybread.

**Key symbols:**
- `_normalize_platform_mode` (58-60)
- `load_bridge_settings` (63-89)
- `save_bridge_settings` (92-115)
- `get_council_cli_platforms` (118-121)
- `resolve_console_python_executable` (124-134) — Resolve pythonw.exe (windowless GUI host) to console python.exe so stdio MCP pipes work.
- `get_mcp_script_path` (137-142)
- `get_mcp_server_entry` (145-156)
- `_norm_dir_match` (159-164)
- `_entry_points_into_dir` (167-176)
- `cleanup_external_mcp_for_dir` (179-234) — Remove external MCP bridge entries only when they point inside install_dir.

**Top dependencies:** `PySide6.QtGui`, `PySide6.QtNetwork`, `__future__`, `contextlib`, `email_service`, `importlib`, `json`, `local_cli_provider` (+17 more)

### `gemini_provider.py` — 619 lines

**Key symbols:**
- `_guess_image_mime` (27-33)
- `_get` (35-38)
- `_finish_reason` (40-50)
- `_rejects_thinking` (52-68)
- `_is_retired_gemini_model_error` (84-102)
- `_resolve_retired_gemini_fallback` (105-117)
- `class _AttemptEvents` (119-159)
- `_AttemptEvents.__init__` (120-123)
- `_AttemptEvents.check` (125-130)
- `_AttemptEvents.event` (132-135)

**Top dependencies:** `__future__`, `attachment_service`, `collections.abc`, `contextlib`, `cost_service`, `google`, `google.genai`, `palace_config` (+7 more)

### `groq_provider.py` — 263 lines

**Key symbols:**
- `_field` (21-22)
- `_usage_dict` (24-37)
- `_can_retry_without_stream_options` (39-52)
- `class GroqProvider` (54-263)
- `GroqProvider.__init__` (55-65)
- `GroqProvider.generate_stream` (67-205)
- `GroqProvider.generate` (207-263)

**Top dependencies:** `__future__`, `collections.abc`, `concurrent.futures`, `contextlib`, `cost_service`, `groq`, `providers`, `queue` (+8 more)

### `idle_service.py` — 3018 lines

Idle Mode Sanctuary service: RAM-only live chat, consensus join vote, and AI-only Idle Memory.

**Key symbols:**
- `is_agreement_or_pass_turn` (65-86) — Detect whether an agent turn is a [PASS] or repetitive agreement loop.
- `_extract_tool_call_fields` (107-137) — Parse `[TOOL: name ...]` attributes cleanly regardless of attribute ordering.
- `strip_unclosed_idle_patch_blocks` (159-210) — Strip complete or truncated [IDLE_PATCH] spans from prose and report truncated files.
- `_parse_idle_tag_attrs` (223-229)
- `_safe_filename` (232-244)
- `sync_source_to_sandbox` (247-305) — Copy Palace source code (.py, .md) into the configured source_mirror_dir for read-only agent inspection.
- `execute_sandbox_tool` (315-898) — Execute a Stage-1 sandboxed read-only tool for Idle or Normal Mode agents.
- `execute_all_code_tools_in_text` (930-1022) — Parse and run all [TOOL: ...] tags in response_text and return concatenated tool results without ever middle-eliding code blocks.
- `_iter_idle_patch_blocks` (1025-1064) — Structurally find real `[IDLE_PATCH]` spans; mark unclosed blocks truncated instead of scavenging them.
- `extract_patch_manifest_files` (1067-1102) — Return ordered, deduplicated target .py files explicitly requested (respecting negative exclusions).

**Top dependencies:** `__future__`, `access_policy`, `ast`, `atlas_service`, `builtins`, `cost_service`, `datetime`, `difflib` (+20 more)

### `install_fairybread_beta.py` — 705 lines

Version-Explicit Windows Beta Installer for Fairybread (Beta v0.92e).

**Key symbols:**
- `is_admin` (98-104)
- `relaunch_as_admin` (107-120) — Request UAC elevation to relaunch this installer with Administrator privileges.
- `get_payload_source_dir` (123-126)
- `is_existing_fairybread_dir` (129-131)
- `create_pre_upgrade_backup` (134-198) — Create an atomic pre-upgrade ZIP backup of existing user settings, keys, chats, and Memory Palaces.
- `create_windows_shortcut` (201-212)
- `register_uninstaller` (215-257) — Write Microsoft ARP (Settings -> Apps) Uninstall metadata and return (hive_name, reg_key).
- `perform_installation_detailed` (260-413) — Install or upgrade Fairybread with automatic pre-upgrade backup and VLC-style data preservation.
- `perform_installation` (416-424) — Install all clean Fairybread files into target_dir (refusing to overwrite an existing installation).
- `run_gui_installer` (427-701)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtWidgets`, `__future__`, `ctypes`, `datetime`, `json`, `os`, `pathlib` (+7 more)

### `integrity_service.py` — 366 lines

Free Cryptographic Integrity Signing & Verification Service (SHA-256 + Ed25519) for Fairybread.

**Key symbols:**
- `get_local_signing_key_dir` (20-24) — Private Ed25519 signing keys are stored STRICTLY outside the git repository under %LOCALAPPDATA%.
- `sha256_file` (27-35)
- `_load_public_key_b64` (38-52)
- `get_or_create_signing_keypair` (55-83) — Return (private_pkcs8_pem_bytes, raw_public_key_base64), generating an Ed25519 pair once if absent.
- `sign_bytes` (86-91)
- `verify_bytes` (94-104)
- `_canonical_manifest_bytes` (107-109)
- `build_integrity_manifest` (112-154) — Hash all installed/staged files in app_dir (excluding runtime logs/manifests) and sign with Ed25519.
- `write_signed_sha256_sums` (157-187) — Write dist/SHA256SUMS.txt + detached Ed25519 signature dist/SHA256SUMS.txt.sig.
- `write_client_verify_html` (190-276) — Generate a self-contained static Web Crypto SHA-256 drag-and-drop verifier for fairybread.me/verify.html.

**Top dependencies:** `__future__`, `base64`, `cryptography.hazmat.primitives`, `cryptography.hazmat.primitives.asymmetric.ed25519`, `datetime`, `hashlib`, `html`, `json` (+5 more)

### `license_service.py` — 485 lines

Offline Ed25519 per-person major-version license & plugin keyring service for Fairybread.

**Key symbols:**
- `get_license_store_path` (27-30) — Return the per-user license keyring path (parent is created lazily on write).
- `parse_version_info` (32-49) — Parse a version string into major/minor/is_beta.
- `_b64url_decode` (51-59)
- `_resolve_public_key_b64` (61-65)
- `_extract_token_from_text` (67-76) — Strip comments/whitespace and select the first FB1-/FBM1-/FBP1- token line.
- `verify_license_token` (78-175) — Verify an Ed25519-signed Fairybread license token and return the normalized payload.
- `_default_store` (177-184)
- `load_keyring` (186-226) — Load the local keyring, returning a valid default on missing/corrupt JSON.
- `save_keyring` (228-258) — Atomically persist the keyring JSON (temp file + os.replace in same directory).
- `activate_license_key` (260-293) — Verify, stack, and persist a license key (paste-text OR file path like .fblicense).

**Top dependencies:** `__future__`, `base64`, `datetime`, `integrity_service`, `json`, `os`, `palace_config`, `pathlib` (+3 more)

### `local_cli_provider.py` — 355 lines

Local CLI provider & external AI platform detector for Fairybread Council Member mode.

**Key symbols:**
- `_grok_extra_paths` (22-27)
- `_extra_cli_paths` (30-70)
- `get_mcp_depth` (117-121)
- `find_cli_binary` (124-157) — Locate the local CLI executable (or SDK marker for Antigravity) if installed.
- `_platform_config_path` (160-169)
- `_is_fairybread_in_config` (172-185)
- `detect_external_platforms` (188-213) — Inspect config paths and local CLI availability for all supported platforms without mutating files.
- `_extract_text_from_json_obj` (216-228)
- `class LocalCLIProvider` (231-355) — Run a locally installed external AI CLI cleanly as a Fairybread council provider.
- `LocalCLIProvider.__init__` (234-249)

**Top dependencies:** `__future__`, `importlib.util`, `json`, `os`, `pathlib`, `providers`, `shutil`, `subprocess` (+3 more)

### `mcp_client.py` — 625 lines

Zero-dependency Outbound MCP Client for Fairybread (Phase 2).

**Key symbols:**
- `default_mcp_servers_path` (26-30)
- `_normalize_server` (33-87)
- `load_mcp_servers` (90-100)
- `save_mcp_servers` (103-111)
- `upsert_mcp_server` (114-129)
- `set_mcp_server_enabled` (132-143)
- `delete_mcp_server` (146-153)
- `list_enabled_mcp_servers` (156-157)
- `_find_server` (160-175)
- `_start_stdout_reader` (178-192)

**Top dependencies:** `__future__`, `datetime`, `json`, `os`, `pathlib`, `queue`, `subprocess`, `threading` (+4 more)

### `memory_assistant.py` — 194 lines

**Key symbols:**
- `load_api_key` (18-24)

**Top dependencies:** `datetime`, `openai`, `os`, `subprocess`, `sys`

### `memory_proposal_service.py` — 194 lines

**Key symbols:**
- `class MemoryProposalService` (10-194) — Store reviewable durable-memory proposals separately from session history.
- `MemoryProposalService.__init__` (15-23)
- `MemoryProposalService.propose_from_session` (25-66) — Copy one exact session entry into a proposed durable-memory record.
- `MemoryProposalService.list_proposals` (68-94)
- `MemoryProposalService.read_proposal` (96-113)
- `MemoryProposalService._validate` (116-133)
- `MemoryProposalService.approve_proposal` (135-162) — Promote a proposed memory into the SQLite FTS5 durable memory index and remove from pending queue.
- `MemoryProposalService.reject_proposal` (164-170) — Reject and remove a pending memory proposal, recording an audit entry.
- `MemoryProposalService._remove_from_pending` (172-194)

**Top dependencies:** `context_service`, `datetime`, `json`, `memory_service`, `os`, `pathlib`, `uuid`

### `memory_service.py` — 2628 lines

High-speed in-process SQLite FTS5 (BM25 + temporal decay) durable memory engine with mempalace bridge.

**Key symbols:**
- `extract_keywords` (88-105)
- `_expand_query_terms` (108-123)
- `build_fts_match_query` (126-131)
- `_embed_text_vec` (134-164) — Compute a fast L2-normalized local 128-d float32 feature vector over words, synonyms, and char n-grams.
- `_cosine_sim_bytes` (167-178)
- `_extract_quoted_visual_text` (181-194) — Extract quoted signage, headlines, or labels from visual prompts/titles.
- `_infer_draft_index` (197-206) — Extract draft/option number (e.g. 'Draft 2 - ...' -> 2) from an asset title.
- `_has_opposite_polarity` (209-217)
- `_is_trivial_exchange` (220-224)
- `_normalize_profile_category` (227-241)

**Top dependencies:** `__future__`, `array`, `collections`, `contextlib`, `cost_service`, `credential_store`, `dataclasses`, `datetime` (+19 more)

### `mistral_provider.py` — 426 lines

**Key symbols:**
- `_field` (30-31)
- `_guess_image_mime` (33-41)
- `_extract_mistral_content_text` (43-57) — Extract user-facing text without including Magistral's thinking chunks.
- `_text_fragment` (59-65)
- `_content_deltas` (67-82)
- `_usage_dict` (84-97)
- `_candidate_models` (99-100)
- `_legacy_can_fallback` (102-106)
- `_stream_can_fallback` (108-116)
- `class MistralProvider` (118-426)

**Top dependencies:** `__future__`, `attachment_service`, `base64`, `collections.abc`, `concurrent.futures`, `contextlib`, `cost_service`, `mistralai.client` (+11 more)

### `openai_provider.py` — 649 lines

**Key symbols:**
- `_guess_image_mime` (37-43)
- `_get` (45-48)
- `_status_code` (50-51)
- `_is_retired_model_error` (53-65)
- `class _ResponsesFailure` (67-70)
- `_ResponsesFailure.__init__` (68-70)
- `class _AttemptEvents` (72-115)
- `_AttemptEvents.__init__` (73-75)
- `_AttemptEvents.check` (77-82)
- `_AttemptEvents.event` (84-87)

**Top dependencies:** `__future__`, `attachment_service`, `base64`, `collections.abc`, `contextlib`, `cost_service`, `httpx`, `openai` (+8 more)

### `orchestrator.py` — 10227 lines

**Key symbols:**
- `_merge_steering_notes_multimodal` (51-82) — Merge live steering notes while keeping all multimodal attachment tags under the attachment marker.
- `_sanitize_degenerate_hop_output` (85-110) — Detect and truncate parameter-repetition / token-spam loops in Post-Tool Hop output.
- `_strip_internal_tool_scaffolding` (113-123) — Strip leaked internal [TOOL: ...], [Round N Post-Tool Hop ...], and [ON-DEMAND SOURCE CODE TOOL RESULT] dumps from final_answer.
- `_strip_forged_tool_outputs` (160-198) — Strip LLM-forged `[🛠 Tool #... result:]` and `[ON-DEMAND SOURCE CODE TOOL RESULT]` blocks from raw model output.
- `_extract_positive_draft_numbers` (364-389) — Return deduplicated positive draft/option numbers (e.g. 'No, not Draft 1 - use Draft 2' -> [2]).
- `_extract_selected_draft_number` (392-417)
- `_is_draft_mix_followup` (420-424)
- `_extract_requested_image_size` (427-447)
- `_has_prior_single_or_master_render` (450-474) — Return True when the most recent assistant response already rendered a single/master image.
- `_extract_prior_draft_tag_from_context` (477-516)

**Top dependencies:** `access_policy`, `ast`, `attachment_service`, `companion_actions`, `concurrent.futures`, `context_service`, `copy`, `cost_service` (+31 more)

### `palace_cli.py` — 137 lines

**Key symbols:**
- `build_configured_palace` (14-54)
- `main` (57-133)

**Top dependencies:** `argparse`, `bootstrap`, `context_service`, `credential_store`, `local_cli_provider`, `palace_config`, `pathlib`, `provider_loader` (+1 more)

### `palace_config.py` — 4850 lines

**Key symbols:**
- `is_frozen_app` (13-15) — Return True when running from a compiled PyInstaller executable (Fairybread.exe / FairybreadMCP.exe).
- `is_msix_packaged` (18-27) — Return True when executing inside a Windows MSIX / Microsoft Store package identity.
- `_migrate_legacy_palace_appdata_once` (34-166) — Safely copy legacy %LOCALAPPDATA%\Palace data into %LOCALAPPDATA%\Fairybread once.
- `get_appdata_root` (169-175) — Return per-user anchored AppData root (%LOCALAPPDATA%\Fairybread) for keys, config, and themes.
- `append_runtime_error_log` (182-200) — Append a bounded timestamped diagnostic entry to %LOCALAPPDATA%\Palace\runtime_errors.log.
- `format_inline_provider_error` (203-215) — Condense raw provider/JSON errors into a readable single-line message without mid-model truncation.
- `get_app_install_dir` (218-222) — Return the directory containing the running executable (frozen) or main Python source (dev).
- `get_resource_path` (225-240) — Resolve bundled read-only resource path cleanly across dev runs, PyInstaller _MEIPASS, and install dir.
- `version_to_windows_4part` (243-256) — Convert Fairybread version ('0.92f', '0.9.1a') into strict 4-part Windows/MSIX numeric version.
- `_resolve_default_config_path` (259-274)

**Top dependencies:** `access_policy`, `cerebras.cloud.sdk`, `cohere`, `credential_store`, `ctypes`, `datetime`, `email_service`, `fairybread_mcp` (+20 more)

### `palace_gui.py` — 30975 lines

Palace desktop interface. Provider and memory work remains in core services.

**Key symbols:**
- `class _LibreOptionsTreeWidget` (131-203) — Native tree sidebar combining mIRC's crisp [+]/[-] expand boxes with LibreOffice's clean 1px connector lines.
- `_LibreOptionsTreeWidget.__init__` (134-145)
- `_LibreOptionsTreeWidget.set_branch_palette` (147-156)
- `_LibreOptionsTreeWidget.drawBranches` (158-203)
- `class _NoScrollWheelFilter` (206-217) — Prevent mouse-wheel scrolling inside a QScrollArea from accidentally changing unfocused combos/sliders.
- `_NoScrollWheelFilter.eventFilter` (209-217)
- `format_chat_timestamp` (220-239) — Format ISO timestamp to human-friendly ChatGPT-style display ('Today 8:51 AM', etc.).
- `format_time_only` (242-254) — Format ISO timestamp to time only ('12:59 PM') for message bubble footers, matching ChatGPT exactly.
- `has_any_configured_ai_agents` (266-303) — Return True if at least one AI agent (API key, OpenRouter seat, local CLI council member, or enabled Ollama) is configured.
- `_is_light_theme` (306-315) — Return True when theme background luminance indicates a light theme.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtNetwork`, `PySide6.QtWidgets`, `access_policy`, `argparse`, `attachment_service`, `automations_service` (+56 more)

### `palace_ouroboros.py` — 1685 lines

Palace Ouroboros Engine — Self-Contained UI Snapshot/Audit, Safe Code Staging, and Hot-Reboot.

**Key symbols:**
- `_atomic_write_text` (40-54)
- `normalize_editable_relpath` (133-160) — Normalize a user/AI-supplied filename or path to a safe relative path inside Palace.
- `is_safe_sandbox_relpath` (168-182) — Return True if raw normalizes to a safe code/config path contained inside STAGING_DIR.
- `get_editable_palace_files` (185-189) — Dynamically enumerate all editable Palace files inside LIVE_DIR (or EDITABLE_PALACE_FILES fallback).
- `audit_palace_window_geometry` (195-261) — Inspect ONLY the PalaceWindow Qt widget hierarchy for layout health and clipped text.
- `capture_palace_window_snapshot` (264-292) — Grab ONLY the PalaceWindow widget buffer (`window.grab()`) and run the geometry audit.
- `capture_offscreen_palace_snapshot` (295-330) — Render an isolated PalaceWindow instance and capture its widget snapshot + geometry audit.
- `_iter_editable_py_files` (333-352) — Return `(abs_path, rel_posix)` for all Python source files inside `base_dir` (excluding caches/envs/data).
- `_sync_editable_doc_files` (355-364) — Copy allowlisted non-Python doc files (such as USER_GUIDE.md) from src_dir to dst_dir.
- `ensure_staging_initialized` (367-380) — Populate `C:\Palace_Idle_Sandbox\staging` from `C:\Palace_Live` if needed.

**Top dependencies:** `PySide6.QtWidgets`, `__future__`, `ast`, `datetime`, `hashlib`, `json`, `os`, `palace_config` (+12 more)

### `palace_promote.py` — 228 lines

Fairybread Code Promotion Tool — Sandbox to Master & Git Pipeline.

**Key symbols:**
- `_iter_py_relpaths` (35-47)
- `show_diff` (50-92) — Compare staged files against master E: files and display differences.
- `promote_to_main` (95-145) — Validate sandbox staging files and promote them into E: repository with a safe backup.
- `push_to_git` (148-205) — Stage, commit, and push changes from master E: repository to GitHub remotes.
- `main` (208-224)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `difflib`, `filecmp`, `os`, `pathlib`, `py_compile` (+4 more)

### `palace_release_sync.py` — 365 lines

Fairybread End-of-Day & Major Update Master Release Sync Pipeline (`palace_release_sync.py`).

**Key symbols:**
- `version_to_windows_4part` (55-67)
- `get_current_version` (70-75)
- `update_all_version_references` (78-178)
- `sync_local_directories` (181-221)
- `build_installers_and_sync_verify_html` (224-253)
- `commit_and_push_git` (256-287)
- `publish_github_release` (290-321)
- `main` (324-361)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `hashlib`, `pathlib`, `py_compile`, `re`, `shutil` (+2 more)

### `palace_theme.py` — 9142 lines

Palace Theme, Custom Vector Icons, Markdown Formatter, and AI Drawing/Image Engine.

**Key symbols:**
- `get_generated_images_dir` (95-102)
- `_load_cached_attributions` (109-137) — Mtime-cached read of provider attributions (zero disk I/O per paint frame).
- `_is_ollama_like_provider` (153-166)
- `_stable_custom_idx` (169-170)
- `provider_icon` (173-182)
- `provider_color` (185-194)
- `provider_bg_color` (197-198)
- `provider_given_name` (221-223)
- `provider_display_name` (226-239)
- `format_ai_badge_html` (242-249)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtSvg`, `PySide6.QtWidgets`, `__future__`, `attachment_service`, `base64`, `collections` (+22 more)

### `palace_watchdog.py` — 361 lines

Immutable Palace Watchdog & Hot-Reboot Launcher (`palace_watchdog.py`).

**Key symbols:**
- `_log` (46-54)
- `_stop_existing_palace_gui` (57-71) — Stop any running `pythonw.exe` / `python.exe` executing `palace_gui.py` inside LIVE_DIR.
- `_launch_palace_on_interactive_desktop` (74-96) — Launch the active PalaceWindow instance onto the desktop.
- `_atomic_write_json` (99-116)
- `perform_hot_reboot` (119-323)
- `main` (326-357)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `json`, `os`, `palace_ouroboros`, `pathlib`, `shutil` (+4 more)

### `provider_loader.py` — 262 lines

**Key symbols:**
- `load_configured_providers` (20-262)

**Top dependencies:** `cerebras_provider`, `cohere_provider`, `credential_store`, `fairybread_mcp`, `gemini_provider`, `groq_provider`, `local_cli_provider`, `mistral_provider` (+5 more)

### `provider_registry.py` — 27 lines

**Key symbols:**
- `class ProviderRegistry` (4-27)
- `ProviderRegistry.__init__` (5-6)
- `ProviderRegistry.register` (8-15)
- `ProviderRegistry.get` (17-21)
- `ProviderRegistry.names` (23-24)
- `ProviderRegistry.all` (26-27)

**Top dependencies:** `providers`

### `provider_result.py` — 15 lines

**Key symbols:**
- `class ProviderResult` (8-15)
- `ProviderResult.succeeded` (14-15)

**Top dependencies:** `dataclasses`, `providers`, `typing`

### `providers.py` — 23 lines

**Key symbols:**
- `class ProviderResponse` (7-15)
- `class AIProvider` (18-22)
- `AIProvider.generate` (20-22) — Generate a response for the supplied prompt.

**Top dependencies:** `abc`, `dataclasses`, `typing`

### `repo_registry.py` — 1049 lines

Fairybread lazy repository registry & safe multi-repo sync planner.

**Key symbols:**
- `_blocked` (68-78)
- `_assert_ok` (81-83)
- `_db` (89-93)
- `_connect` (96-101)
- `_parse_config` (107-128) — Extract only `[remote "..."]` url entries, resetting section on any `[`.
- `_parse_head` (131-142)
- `_aliases` (145-149)
- `_rules_file` (152-156)
- `_ownership` (159-165)
- `scan_local_repos` (171-294)

**Top dependencies:** `__future__`, `filecmp`, `hashlib`, `json`, `memory_service`, `os`, `palace_release_sync`, `pathlib` (+6 more)

### `runtime_policy.py` — 355 lines

Soft-coded live runtime policy store for Fairybread.

**Key symbols:**
- `_sandbox_root` (49-70)
- `_policy_path` (73-74)
- `_utc_now` (77-78)
- `_new_store` (81-88)
- `_clamp_int` (91-96)
- `_enforce_entry` (99-106)
- `_normalize_store` (109-125)
- `_read_store_unlocked` (128-134)
- `_write_store_unlocked` (137-156)
- `_prune_expired` (159-184)

**Top dependencies:** `__future__`, `collections`, `copy`, `datetime`, `json`, `os`, `palace_ouroboros`, `pathlib` (+4 more)

### `search_service.py` — 3064 lines

3-Tier Hybrid & Sharded Web Search Engine for Fairybread (Default Light, Moderate /msearch, Deep /deepsearch).

**Key symbols:**
- `_get_live_palace_py_filenames` (185-199) — Derive known Fairybread .py filenames dynamically from the app directory (cached 15s).
- `detect_organic_turn_intents` (208-271) — Infer natural-language authorization, Fairybread self-modification intent, and detail preference.
- `has_explicit_approval_gate` (295-307) — Return True when the user explicitly asks to see findings/plans before any code patch or restart.
- `is_explicit_advisory_only` (323-339) — Return True only when the user explicitly requests a read-only/advisory audit forbidding implementation.
- `is_natural_patch_approval` (353-369) — Return True for multi-sentence imperative approvals of a prior plan (e.g. 'Proceed with this update...').
- `has_palace_modification_topic` (372-381) — Return True when the prompt describes changing Fairybread/Palace UI or code behavior.
- `is_terse_patch_confirmation` (384-396) — Return True only when the entire user message is an unconditional approval of a pending proposal.
- `parse_turn_commands` (400-525) — Parse inline slash switches (/autopatch, /code, /tangent, /fullrender, /search, /searchm, /searchd)
- `parse_search_command` (528-577) — Return (resolved_depth, cleaned_question) where resolved_depth is 'none', 'light', 'moderate', or 'deep'.
- `class WebSearchHit` (581-587)

**Top dependencies:** `PIL`, `PySide6.QtCore`, `PySide6.QtGui`, `__future__`, `concurrent.futures`, `credential_store`, `dataclasses`, `datetime` (+15 more)

### `service_connectors.py` — 2411 lines

DPAPI-Backed App & Service API Connectors (Jellyfin, TMDB, Plex, Home Assistant, GitHub, Brave Search & Custom REST APIs).

**Key symbols:**
- `_strip_irc_formatting` (29-37) — Remove IRC mIRC color codes and formatting control bytes from text.
- `_parse_nickserv_command` (40-48) — Return whether text addresses NickServ, plus its command arguments.
- `_mask_nickserv_notification` (51-72) — Build a local command summary without exposing NickServ/ChanServ secrets.
- `_extract_confirm_code` (75-98) — Extract a clean passcode token from a bare code or full NickServ confirm line.
- `get_service_cred_key` (199-201)
- `load_service_connectors_config` (204-216)
- `save_service_connector_config` (219-243)
- `is_service_connector_configured` (246-260)
- `list_active_service_connectors` (263-286)
- `_build_service_request` (289-360)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtWidgets`, `__future__`, `credential_store`, `datetime`, `json`, `palace_config`, `pathlib` (+8 more)

### `session_store.py` — 683 lines

Named local conversations and logical projects, independent of UI and permanent memory.

**Key symbols:**
- `_get_index_path_lock` (15-25)
- `class SessionStore` (28-683)
- `SessionStore.__init__` (29-61)
- `SessionStore._recover_corrupt_index` (63-104) — Back up a damaged conversation index and rebuild from sessions files.
- `SessionStore._is_hex32` (107-108)
- `SessionStore._validate` (110-159)
- `SessionStore.projects` (162-163)
- `SessionStore.selected_project` (166-167)
- `SessionStore.sessions` (170-171)
- `SessionStore.selected` (174-175)

**Top dependencies:** `context_service`, `json`, `os`, `palace_config`, `pathlib`, `threading`, `time`, `uuid`

### `setup_wizard.py` — 2110 lines

First-Run & Re-Runnable Guided Setup Wizard, Selective Backup Restore, and 3-Layer Spend Dashboard.

**Key symbols:**
- `_style_wizard_card` (56-64) — Apply scoped QFrame styling so child QLabels never inherit card borders.
- `_make_scrolled_page` (67-76)
- `recommend_setup_plan` (79-292) — Compute a concrete, plain-English Fairybread key checklist & config patches from questionnaire answers.
- `class GuidedSetupWizardDialog` (295-1723) — Non-destructive 4-page Guided Setup & Selective Backup Restore Wizard.
- `GuidedSetupWizardDialog.__init__` (298-353)
- `GuidedSetupWizardDialog._build_page0_welcome` (356-505)
- `GuidedSetupWizardDialog._mark_wizard_completed` (507-511)
- `GuidedSetupWizardDialog.reject` (513-515)
- `GuidedSetupWizardDialog._choose_manual_setup` (517-520)
- `GuidedSetupWizardDialog._build_page1_questionnaire` (523-679)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtWidgets`, `__future__`, `access_policy`, `backup_service`, `cost_service`, `credential_store`, `ctypes` (+10 more)

### `skills_service.py` — 470 lines

Agent Skills service for Fairybread.

**Key symbols:**
- `get_skills_root` (56-59)
- `get_skills_state_path` (61-62)
- `_read_text` (64-65)
- `_find_skill_md` (67-78)
- `_parse_frontmatter` (80-107) — Parse the small YAML frontmatter subset used by SKILL.md.
- `_contains_scripts` (109-113)
- `_sanitize_skill_id` (115-123)
- `_is_valid_skill_id` (125-129)
- `_load_state_unlocked` (131-157)
- `load_skills_state` (159-161)

**Top dependencies:** `__future__`, `json`, `os`, `palace_config`, `pathlib`, `re`, `shutil`, `tempfile` (+4 more)

### `source_id_demo.py` — 51 lines

Offline learning exercise: save once, then retrieve in another process.

**Top dependencies:** `argparse`, `context_service`, `memory_proposal_service`, `pathlib`

### `spellcheck_service.py` — 401 lines

Zero-dependency native Windows SpellChecker COM service (en-AU / system dictionaries).

**Key symbols:**
- `class _GUID` (65-82)
- `_GUID.from_str` (74-82)
- `_in_inline_backticks` (85-89)
- `should_skip_word` (92-120) — Return True for technical tokens, commands, mentions, paths, URLs, acronyms, and domain words.
- `class WindowsSpellChecker` (123-388) — Thread-safe wrapper over Windows MsSpellCheckingFacility COM (ISpellCheckerFactory/ISpellChecker).
- `WindowsSpellChecker.__init__` (129-144)
- `WindowsSpellChecker._vtbl` (147-151)
- `WindowsSpellChecker._release_ptr` (153-161)
- `WindowsSpellChecker._ensure_init` (163-234)
- `WindowsSpellChecker.available` (237-238)

**Top dependencies:** `__future__`, `collections`, `ctypes`, `os`, `re`, `threading`, `typing`

### `streaming/__init__.py` — 129 lines

Fairybread Palace — Stage 1 streaming / heartbeat / capability architecture.

**Top dependencies:** `.attempt`, `.capability_matrix`, `.continuation`, `.deadlines`, `.escalation`, `.events`, `.health`, `.runner` (+4 more)

### `streaming/attempt.py` — 200 lines

Per-attempt abort fencing, three-tier buffer, and error primitives.

**Key symbols:**
- `class StreamAbortedError` (8-18) — Attempt / socket abort signal.
- `StreamAbortedError.__init__` (16-18)
- `class TruncatedStreamError` (20-21) — Raised (strict mode) when a stream ends without a `DONE` event.
- `class AttemptAbortHandle` (23-145) — Owns one attempt's lifecycle: fencing, cancellation and teardown.
- `AttemptAbortHandle.__init__` (37-52)
- `AttemptAbortHandle.fence` (55-61) — Atomically mark this attempt as retired. Returns True on first fence.
- `AttemptAbortHandle.is_fenced` (63-65)
- `AttemptAbortHandle._drain` (68-76)
- `AttemptAbortHandle._safe_close` (79-83)
- `AttemptAbortHandle.abort` (85-101) — Fence first (so late attachers see the fence), then close everything.

**Top dependencies:** `__future__`, `hashlib`, `threading`, `typing`

### `streaming/capability_matrix.py` — 342 lines

Route-level objective capability metadata + routing helpers.

**Key symbols:**
- `_cap` (30-44) — Build a capability record with per-domain tick totals.
- `class RouteCandidate` (175-181)
- `_normalize_provider` (190-192)
- `_default_ladder_map` (194-201) — Lazily pull `PROVIDER_MODEL_LADDER` from `palace_config` (soft dependency).
- `_candidate_for` (203-252)
- `resolve_eligible_routes` (254-293) — Return eligible routes sorted by highest ladder tick first.
- `get_step_down_route` (295-342) — One-rung (`tick-1`) same-family step-down that still satisfies

**Top dependencies:** `__future__`, `dataclasses`, `palace_config`, `typing`

### `streaming/continuation.py` — 860 lines

Plan, route, and validate a replacement for an interrupted text stream.

**Key symbols:**
- `class CheckpointPlan` (53-60)
- `_lines` (62-63)
- `_body` (65-66)
- `_offsets` (68-72)
- `_byte_len` (74-75)
- `scrub_macro_loops` (77-175) — Remove the earliest adjacent replay of a substantial line-aligned block.
- `class _Fence` (178-182)
- `_opening_fence` (184-196)
- `_closes_fence` (198-207)
- `_markdown_checkpoint` (209-259) — Return the last completed top-level block boundary and any open fence.

**Top dependencies:** `__future__`, `ast`, `bisect`, `collections`, `dataclasses`, `inspect`, `io`, `json` (+6 more)

### `streaming/deadlines.py` — 94 lines

Deadline policies per provider group / stage.

**Key symbols:**
- `class DeadlinePolicy` (10-20) — All policy knobs in seconds, monotonic-clock based.
- `get_deadline_policy` (54-94) — Resolve a `DeadlinePolicy` for a provider group and deliberation stage.

**Top dependencies:** `__future__`, `dataclasses`

### `streaming/escalation.py` — 606 lines

Advisory two-watcher panel for stalled streams.

**Key symbols:**
- `class WatcherVerdictAction` (40-44)
- `class WatcherVote` (47-56)
- `class PanelDecision` (59-67)
- `class _MenuOption` (70-82)
- `_MenuOption.as_dict` (76-82)
- `should_invoke_watcher_panel` (106-124) — Check eligibility; the caller must reserve shared slots atomically.
- `_registry_allows` (126-148) — Use route-based health checks; skip routes with unverifiable health.
- `select_watcher_pair` (150-210) — Return the first two eligible independent routes, or neither.
- `_menu_index` (212-234)
- `_route_identity` (236-239)

**Top dependencies:** `__future__`, `collections.abc`, `concurrent.futures`, `dataclasses`, `enum`, `json`, `math`, `re` (+5 more)

### `streaming/events.py` — 41 lines

Wire-level stream events shared by transport, state machine, and runner.

**Key symbols:**
- `class StreamEventKind` (9-19) — Canonical kinds of events emitted while a single attempt streams.
- `class StreamEvent` (22-41) — One atomic observation about an in-flight streaming attempt.

**Top dependencies:** `__future__`, `dataclasses`, `enum`, `time`, `typing`

### `streaming/health.py` — 929 lines

Thread-safe route health tracking and synchronous recovery probes.

**Key symbols:**
- `class RouteHealthState` (38-43)
- `class FailureKind` (45-55)
- `class RouteRef` (58-81)
- `RouteRef.gateway_host` (66-75)
- `RouteRef.failure_domain` (77-81)
- `class _Circuit` (99-101)
- `class _RouteRecord` (104-114)
- `_RouteRecord.evidence` (113-114)
- `class _Probe` (117-125)
- `_Probe.circuits` (124-125)

**Top dependencies:** `__future__`, `asyncio`, `collections`, `collections.abc`, `concurrent.futures`, `dataclasses`, `datetime`, `email.utils` (+9 more)

### `streaming/runner.py` — 355 lines

StreamRunner: worker thread + supervisor loop over a queue.Queue.

**Key symbols:**
- `class AttemptOutcome` (36-54)
- `class StreamRunner` (56-355) — Executes one streaming attempt in a daemon thread and supervises it.
- `StreamRunner.__init__` (59-85)
- `StreamRunner.grant_grace` (90-91)
- `StreamRunner.abort` (93-94)
- `StreamRunner._fire_state_change` (97-111)
- `StreamRunner._worker` (114-170)
- `StreamRunner.execute` (173-353)

**Top dependencies:** `.attempt`, `.deadlines`, `.events`, `.state`, `__future__`, `dataclasses`, `math`, `queue` (+3 more)

### `streaming/state.py` — 285 lines

Liveness state machine for a single streaming attempt (thread-safe, monotonic clock).

**Key symbols:**
- `class LivenessState` (14-28)
- `class LivenessSnapshot` (54-73) — Immutable point-in-time view handed to `on_state_change` callbacks.
- `class LivenessStateMachine` (75-285) — Tracks monotonic timestamps and transitions for one attempt.
- `LivenessStateMachine.__init__` (83-103)
- `LivenessStateMachine.grant_grace` (108-112) — Add extra grace (seconds) to stall/semantic budgets. Returns new total.
- `LivenessStateMachine.set_state` (114-116)
- `LivenessStateMachine._mark_semantic` (118-122)
- `LivenessStateMachine.on_event` (124-191) — Fold one event into the machine. Returns the new state.
- `LivenessStateMachine.evaluate_timers` (196-236) — Evaluate all deadlines at `now`; perform transitions; return fired timer names.
- `LivenessStateMachine.next_deadline_at` (238-260) — Earliest applicable monotonic deadline (`math.inf` if none / terminal).

**Top dependencies:** `.deadlines`, `.events`, `__future__`, `dataclasses`, `enum`, `math`, `threading`, `time` (+1 more)

### `streaming/transport.py` — 279 lines

Monitored httpx transport: byte-level wire activity + abort propagation.

**Key symbols:**
- `_parse_retry_after_sec` (27-46) — Parse an HTTP `Retry-After` header (seconds or HTTP-date) into seconds.
- `_default_socket_options` (48-56) — Safe cross-platform socket options. Never raise.
- `_try_apply_windows_keepalive` (58-71) — Best-effort `SIO_KEEPALIVE_VALS` ioctl. Never raises.
- `class MonitoredByteStream` (76-135) — Wraps an inner `SyncByteStream`, invoking `on_wire_bytes(len(chunk))` on
- `MonitoredByteStream.__init__` (81-94)
- `MonitoredByteStream.__iter__` (96-117)
- `MonitoredByteStream.close` (119-135)
- `class MonitoredHTTPTransport` (140-239) — Wraps each response stream with `MonitoredByteStream` and emits
- `MonitoredHTTPTransport.__init__` (145-195)
- `MonitoredHTTPTransport._unregister` (198-203)

**Top dependencies:** `.attempt`, `__future__`, `email.utils`, `httpx`, `os`, `socket`, `threading`, `time` (+1 more)

### `streaming/ui_bridge.py` — 566 lines

Live streaming telemetry, route health rows, and operator controls.

**Key symbols:**
- `class SeatTelemetryView` (39-56)
- `_text` (58-59)
- `_state_name` (61-62)
- `_number` (64-69)
- `_count` (71-75)
- `format_seat_telemetry` (96-187) — Render the reported state without inferring model activity from keepalives.
- `class TelemetryUIBridge` (191-372) — Coalesce events by seat and publish only changed views, normally at 10 Hz.
- `TelemetryUIBridge.__init__` (203-227)
- `TelemetryUIBridge.set_on_batch` (229-232) — Replace the callback, or pass None to disconnect it.
- `TelemetryUIBridge._is_parallel_job_seat` (235-236)

**Top dependencies:** `PySide6.QtCore`, `__future__`, `collections.abc`, `dataclasses`, `enum`, `importlib`, `inspect`, `math` (+4 more)

### `synthesizer.py` — 814 lines

**Key symbols:**
- `_strip_raw_tool_markup` (47-54) — Remove raw DSML and XML tool-call markup from model output.
- `_is_raw_tool_markup_only` (57-60) — Return True when text contains tool markup and nothing remains after stripping.
- `_load_symbol` (78-89)
- `_symbol` (92-94)
- `_notify` (97-103)
- `_label` (106-109)
- `class _Candidate` (113-125)
- `_Candidate.streaming` (120-121)
- `_Candidate.key` (124-125)
- `_route_ref` (128-135)

**Top dependencies:** `cost_service`, `dataclasses`, `dispatcher`, `functools`, `importlib`, `inspect`, `provider_result`, `providers` (+6 more)

### `test_bootstrap.py` — 73 lines

**Key symbols:**
- `class FakeProvider` (6-15)
- `FakeProvider.__init__` (7-8)
- `FakeProvider.generate` (10-15)
- `test_build_palace` (18-52)
- `test_build_palace_rejects_empty_provider_set` (55-66)

**Top dependencies:** `bootstrap`, `orchestrator`, `providers`

### `test_cerebras_provider.py` — 53 lines

**Key symbols:**
- `class FakeCompletions` (6-25)
- `FakeCompletions.create` (7-25)
- `class FakeChat` (28-30)
- `FakeChat.__init__` (29-30)
- `class FakeClient` (33-35)
- `FakeClient.__init__` (34-35)
- `test_cerebras_provider` (38-48)

**Top dependencies:** `cerebras_provider`, `types`

### `test_cohere_provider.py` — 43 lines

**Key symbols:**
- `class FakeClient` (6-25)
- `FakeClient.chat` (7-25)
- `test_cohere_provider` (28-38)

**Top dependencies:** `cohere_provider`, `types`

### `test_credential_store.py` — 33 lines

**Key symbols:**
- `test_credential_store` (8-28)

**Top dependencies:** `credential_store`, `json`, `pathlib`, `tempfile`

### `test_dispatcher.py` — 104 lines

**Key symbols:**
- `class FakeProvider` (7-16)
- `FakeProvider.__init__` (8-9)
- `FakeProvider.generate` (11-16)
- `class SynchronisedProvider` (18-30)
- `SynchronisedProvider.__init__` (19-21)
- `SynchronisedProvider.generate` (23-30)
- `class FailingProvider` (33-35)
- `FailingProvider.generate` (34-35)
- `test_dispatcher` (38-99)

**Top dependencies:** `dispatcher`, `provider_registry`, `providers`, `threading`

### `test_gemini_fallback.py` — 201 lines

**Key symbols:**
- `class _FakeGeminiError` (26-29)
- `_FakeGeminiError.__init__` (27-29)
- `class GeminiFallbackAndFailoverTests` (32-197)
- `GeminiFallbackAndFailoverTests.test_retired_gemini_ladder_and_tiers_return_live_models` (33-44)
- `GeminiFallbackAndFailoverTests.test_retired_gemini_model_error_detection_and_mapping` (46-51)
- `GeminiFallbackAndFailoverTests.test_stream_content_auto_retries_on_404_retired_model` (53-107)
- `GeminiFallbackAndFailoverTests.test_blocking_mock_auto_retries_on_404_retired_model` (109-124)
- `GeminiFallbackAndFailoverTests.test_drawing_failover_strips_images_for_non_vision_and_uses_direct_fallback` (126-181)
- `GeminiFallbackAndFailoverTests.test_inline_error_formatting_and_runtime_error_log` (183-197)

**Top dependencies:** `__future__`, `gemini_provider`, `orchestrator`, `palace_config`, `pathlib`, `provider_registry`, `providers`, `streaming` (+5 more)

### `test_gemini_provider.py` — 34 lines

**Key symbols:**
- `class FakeInteraction` (4-5)
- `class FakeInteractions` (8-13)
- `FakeInteractions.create` (9-13)
- `class FakeClient` (16-18)
- `FakeClient.__init__` (17-18)
- `test_gemini_provider` (21-29)

**Top dependencies:** `gemini_provider`

### `test_groq_provider.py` — 53 lines

**Key symbols:**
- `class FakeCompletions` (6-25)
- `FakeCompletions.create` (7-25)
- `class FakeChat` (28-30)
- `FakeChat.__init__` (29-30)
- `class FakeClient` (33-35)
- `FakeClient.__init__` (34-35)
- `test_groq_provider` (38-48)

**Top dependencies:** `groq_provider`, `types`

### `test_memory_proposals.py` — 112 lines

**Key symbols:**
- `class MemoryProposalTests` (12-108)
- `MemoryProposalTests.test_proposal_preserves_detail_and_source_across_restart` (13-45)
- `MemoryProposalTests.test_invalid_or_missing_source_does_not_write` (47-66)
- `MemoryProposalTests.test_list_proposals_is_lightweight_and_newest_first` (68-93)
- `MemoryProposalTests.test_duplicate_and_corrupt_proposals_fail_visibly` (95-108)

**Top dependencies:** `context_service`, `json`, `memory_proposal_service`, `pathlib`, `subprocess`, `sys`, `tempfile`, `unittest`

### `test_memory_service.py` — 90 lines

**Key symbols:**
- `test_memory_service` (7-85)

**Top dependencies:** `memory_service`, `types`, `unittest.mock`

### `test_mistral_provider.py` — 113 lines

**Key symbols:**
- `class FakeChat` (6-25)
- `FakeChat.complete` (7-25)
- `class FakeClient` (28-30)
- `FakeClient.__init__` (29-30)
- `test_mistral_provider` (33-43)
- `test_mistral_multimodal_chunks_override_and_fallback` (46-107)

**Top dependencies:** `mistral_provider`, `pathlib`, `tempfile`, `types`

### `test_openai_provider.py` — 35 lines

**Key symbols:**
- `class FakeAPIResponse` (4-5)
- `class FakeResponses` (8-12)
- `FakeResponses.create` (9-12)
- `class FakeClient` (15-17)
- `FakeClient.__init__` (16-17)
- `test_openai_provider` (20-28)

**Top dependencies:** `openai_provider`

### `test_orchestrator.py` — 324 lines

**Key symbols:**
- `class FakeMemoryService` (6-13)
- `FakeMemoryService.__init__` (7-9)
- `FakeMemoryService.search` (11-13)
- `class FakeDispatcher` (16-33)
- `FakeDispatcher.__init__` (17-19)
- `FakeDispatcher.dispatch` (21-33)
- `test_orchestrator` (36-204)
- `class OrchestratorRegressionTests` (210-319)
- `OrchestratorRegressionTests.test_basic_orchestrator_memory_flow` (211-212)
- `OrchestratorRegressionTests.test_plain_language_source_guard_and_silent_tools` (214-276)

**Top dependencies:** `orchestrator`, `palace_config`, `synthesizer`, `types`, `unittest`, `unittest.mock`

### `test_palace_cli.py` — 132 lines

**Key symbols:**
- `class FakePalace` (7-26)
- `FakePalace.__init__` (8-9)
- `FakePalace.run` (11-26)
- `test_build_configured_palace` (29-68)
- `test_build_configured_palace_rejects_no_providers` (71-89)
- `test_main` (92-107)
- `test_empty_question` (110-123)

**Top dependencies:** `palace_cli`, `types`, `unittest.mock`

### `test_palace_gui.py` — 4017 lines

**Key symbols:**
- `class Provider` (24-34)
- `Provider.__init__` (25-27)
- `Provider.generate` (29-34)
- `class ServiceTests` (37-175)
- `ServiceTests.setUp` (38-41)
- `ServiceTests.test_text_snapshot_unicode_and_limits` (43-54)
- `ServiceTests.test_unsupported_binary_directory_and_empty` (56-63)
- `ServiceTests.test_word_paragraph_table_order` (65-75)
- `ServiceTests.test_pdf_blank_and_encrypted_rejected` (77-89)
- `ServiceTests.test_named_sessions_isolate_history_and_restore_selection` (91-103)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtTest`, `PySide6.QtWidgets`, `attachment_service`, `backup_service`, `base64`, `bootstrap` (+44 more)

### `test_pipeline_and_autopatch.py` — 8890 lines

**Key symbols:**
- `_make_sample_png_bytes` (49-56)
- `class _FakeMemory` (59-61)
- `_FakeMemory.search` (60-61)
- `class _StubProvider` (64-72)
- `_StubProvider.__init__` (65-68)
- `_StubProvider.generate` (70-72)
- `class PipelineAndAutopatchTests` (75-1984)
- `PipelineAndAutopatchTests.test_autopatch_command_and_typo_variations` (76-103)
- `PipelineAndAutopatchTests.test_provider_loader_forwards_models_and_preserves_defaults` (105-140)
- `PipelineAndAutopatchTests.test_openai_provider_rejects_empty_thinking_output` (142-150)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtWidgets`, `access_policy`, `attachment_service`, `backup_service`, `base64`, `bootstrap` (+60 more)

### `test_provider_loader.py` — 167 lines

**Key symbols:**
- `class FakeCredentialStore` (15-20)
- `FakeCredentialStore.__init__` (16-17)
- `FakeCredentialStore.get_api_key` (19-20)
- `test_provider_loader_with_gemini` (23-47)
- `test_provider_loader_with_openai_and_custom_ai` (50-95)
- `test_credential_store_and_palace_config_helpers` (98-143)
- `test_provider_loader_with_no_keys` (146-158)

**Top dependencies:** `credential_store`, `palace_config`, `pathlib`, `provider_loader`, `tempfile`, `unittest.mock`

### `test_provider_registry.py` — 61 lines

**Key symbols:**
- `class FakeProvider` (5-14)
- `FakeProvider.__init__` (6-7)
- `FakeProvider.generate` (9-14)
- `test_provider_registry` (17-57)

**Top dependencies:** `provider_registry`, `providers`

### `test_providers.py` — 28 lines

**Key symbols:**
- `class FakeProvider` (4-10)
- `FakeProvider.generate` (5-10)
- `test_fake_provider` (13-19)

**Top dependencies:** `providers`

### `test_repo_and_workspace_fixes.py` — 249 lines

**Key symbols:**
- `class _DummyMemory` (20-22)
- `_DummyMemory.format_context` (21-22)
- `class _DummyDispatcher` (25-46)
- `_DummyDispatcher.__init__` (26-29)
- `_DummyDispatcher.dispatch` (31-46)
- `class RepoAndWorkspaceFixTests` (49-245)
- `RepoAndWorkspaceFixTests.test_review_only_prompt_does_not_set_self_code_change_intent` (50-57)
- `RepoAndWorkspaceFixTests.test_turn1_nfomaker_prompt_does_not_promote_to_autopatch` (59-76)
- `RepoAndWorkspaceFixTests.test_palace_patch_mentioning_nfomaker_still_allows_self_code_intent` (78-94)
- `RepoAndWorkspaceFixTests.test_mid_sentence_autopatch_and_ambiguity_rule` (96-106)

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtWidgets`, `idle_service`, `json`, `orchestrator`, `os`, `palace_config`, `palace_gui` (+10 more)

### `test_session_context.py` — 155 lines

**Key symbols:**
- `class RecordingProvider` (18-28)
- `RecordingProvider.__init__` (19-22)
- `RecordingProvider.generate` (24-28)
- `class SessionContextTests` (31-151)
- `SessionContextTests.setUp` (32-36)
- `SessionContextTests.palace` (38-43)
- `SessionContextTests.test_exchange_is_saved_once_and_used_on_next_run` (45-57)
- `SessionContextTests.test_no_context_does_not_read_or_write` (59-66)
- `SessionContextTests.test_failed_providers_do_not_save_an_exchange` (68-71)
- `SessionContextTests.test_corrupt_history_warns_and_preserves_file` (73-78)

**Top dependencies:** `bootstrap`, `context_service`, `io`, `json`, `memory_service`, `os`, `palace_cli`, `pathlib` (+6 more)

### `test_source_ids.py` — 55 lines

**Key symbols:**
- `class SourceIdTests` (9-52)
- `SourceIdTests.test_full_source_survives_restart_and_context_clipping` (10-22)
- `SourceIdTests.test_legacy_history_preserved_and_identical_messages_are_distinct` (24-39)
- `SourceIdTests.test_duplicate_or_corrupt_sources_fail_visibly` (41-52)

**Top dependencies:** `context_service`, `json`, `pathlib`, `subprocess`, `sys`, `tempfile`, `unittest`

### `test_streaming_resilience.py` — 1217 lines

Stage 4 fault replays against the real streaming and routing code.

**Key symbols:**
- `_export` (33-43)
- `_bind` (45-57) — Bind known fixture values; never catch errors thrown by production code.
- `_name` (59-60)
- `_member` (62-66)
- `_attempt_fields` (142-159)
- `_handle` (161-164)
- `_event` (166-178)
- `_deliver` (180-185)
- `_snapshot` (187-189)
- `_machine` (191-198)

**Top dependencies:** `__future__`, `ast`, `collections.abc`, `contextlib`, `dataclasses`, `dispatcher`, `http.server`, `importlib` (+14 more)

### `test_synthesizer.py` — 107 lines

**Key symbols:**
- `class FakeProvider` (6-17)
- `FakeProvider.__init__` (7-8)
- `FakeProvider.generate` (10-17)
- `test_multiple_responses` (20-70)
- `test_single_response` (73-100)

**Top dependencies:** `provider_result`, `providers`, `synthesizer`

### `uninstall_fairybread.py` — 710 lines

Microsoft-guidelines-compliant Windows uninstaller for Fairybread.

**Key symbols:**
- `is_admin` (22-28)
- `_is_forbidden_drive` (31-36)
- `_is_unsafe_delete_root` (39-58)
- `_normalize_path_str` (61-66)
- `_iter_strings` (69-77)
- `_entry_references_dir` (80-87)
- `_strip_toml_server_blocks` (90-110)
- `load_install_manifest` (113-179) — Load install_manifest.json or synthesize safe defaults from install_dir.
- `ensure_elevated_if_needed` (182-203) — Relaunch elevated via UAC when uninstalling Program Files or HKLM installs; return True if relaunched.
- `stop_running_fairybread_in_dir` (206-229) — Terminate only Python processes launched from inside install_dir.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtWidgets`, `__future__`, `argparse`, `ctypes`, `json`, `os`, `pathlib` (+8 more)

### `voice_companion.py` — 3298 lines

Conversational Front-Desk Voice Companion for Fairybread.

**Key symbols:**
- `_get_cached_openai_client` (40-61)
- `_get_cached_gemini_client` (64-74)
- `_extract_module_symbol_outline` (99-109) — Extract a compact outline of top-level classes and functions with line numbers from a Python module.
- `_extract_significant_code_bodies` (112-121) — Return actual implementation lines (skipping top import boilerplate) so AIs see real code, never just headers.
- `_get_cached_source_index` (124-171) — Return cached (file_lines_cache, outline_rows, manifest) keyed by directory path and per-file (name, mtime_ns, size) fingerprint.
- `build_voice_code_context` (174-397) — Fast local Python source lookup for Voice Mode when `{ } Code` is toggled ON.
- `parse_set_model_tier_tags` (413-466) — Extract and strip `[SET_MODEL_TIER tier="light|intermediate|heavy|auto" provider="..." model="..."]` tags.
- `parse_voice_sensitivity_and_noise_tags` (469-561) — Extract and strip `[SET_VOICE_SENSITIVITY ...]`, `[ADD_IGNORED_NOISE ...]`,
- `_parse_voice_sound_attrs` (590-693) — Normalize speed/style/tone/volume/voice/personality attributes into voice_settings updates + style rules.
- `parse_set_voice_sound_tags` (696-720) — Extract and strip `[SET_VOICE_SOUND ...]` tags so the AI can live-adjust speed, style, tone, volume, and voice.

**Top dependencies:** `__future__`, `cerebras.cloud.sdk`, `cohere`, `companion_actions`, `cost_service`, `credential_store`, `dataclasses`, `google` (+14 more)

### `voice_service.py` — 6683 lines

Live Voice Mode, Microphone Dictation (QAudioSource PCM), Streaming Human Neural TTS & Transcriber for Fairybread.

**Key symbols:**
- `get_provider_native_persona_label` (654-668) — Return a clean provider-native default persona label instead of forcing one company's label on all AIs.
- `format_quoted_phrase_list` (683-695) — Format a sequence of words/phrases as double-quoted strings: '"cough", "clears throat", "submit query"'.
- `parse_quoted_phrase_list` (698-731) — Parse double-quoted items ('"cough", "clears throat"') and any unquoted comma/newline-separated items.
- `_compute_pcm_rms_and_bands` (830-876) — Compute smoothed RMS energy (0..1) and 16 logarithmic FFT frequency bands (0..1) from mono int16 PCM.
- `record_tts_pcm_telemetry` (879-908) — Slice played 16-bit mono PCM into ~21ms frames aligned to speaker hardware playback time.
- `clear_tts_audio_telemetry` (911-914) — Clear queued TTS FFT telemetry frames (e.g., on stop or barge-in).
- `get_tts_audio_telemetry` (917-947) — Return latest playback-aligned FFT spectrum and RMS amplitude for voice avatar animation.
- `get_last_tts_status` (950-953) — Return a snapshot of the most recently active TTS engine/voice and any failure reason.
- `_log_voice_diagnostic` (956-968) — Append a timestamped diagnostic note for audio/TTS debugging (size-capped at ~64 KB).
- `set_live_volume` (971-980) — Update active playback volume in memory immediately without restarting TTS or touching Windows Mixer.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtMultimedia`, `__future__`, `array`, `asyncio`, `base64`, `catalog_sync`, `collections` (+30 more)

### `voice_visualizer.py` — 4718 lines

Audio-reactive 3D geometric Voice Avatar visualizer & autohide Full-Screen / Windowed stage.

**Key symbols:**
- `resolve_avatar_palette` (166-194) — Return concrete core/primary/secondary/glow/bg hex colors for the chosen avatar palette.
- `_rotation_matrix_xyz` (197-204)
- `_build_neural_core_geometry` (207-257) — Build deterministic multi-shell irregular crystalline web + rim spike clusters + corona rays.
- `_build_tesseract_geometry` (260-293) — 16 vertices & 32 edges of a 4D hypercube plus outer octahedral crystalline shell.
- `_build_torus_knot_geometry` (296-299) — Precompute parametric (3, 5) torus knot + secondary phase strand.
- `_build_swarm_geometry` (302-315)
- `detect_system_gpu_and_power` (390-482) — Detect Windows GPU adapters, dedicated NVIDIA vs integrated GPU, VRAM, refresh rate, and AC/Battery state.
- `_build_ut_goty_3d_head_mesh` (485-607) — Build a rotatable 360-degree Unreal Tournament GOTY style low-poly 3D character bust mesh with jaw & eyelid vertex morph groups.
- `load_custom_obj_3d_mesh` (610-687) — Load an external Wavefront .OBJ 3D character mesh so users can drop in custom 3D models and spin them 360 degrees.
- `class VoiceAvatarCanvas` (690-2893) — 60fps CPU-efficient PySide6 + NumPy 3D geometric voice avatar renderer.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtWidgets`, `__future__`, `ctypes`, `json`, `math`, `numpy` (+9 more)

### `waiting_jobs.py` — 766 lines

Provider failure handling and a persistent, thread-safe Waiting Jobs ledger.

**Key symbols:**
- `_path_or_fallback` (20-29)
- `_resolve_runtime_paths` (32-56)
- `_now_iso` (67-68)
- `_provider_key` (71-72)
- `get_provider_billing_url` (94-98) — Return the provider's official billing/recharge URL, or an empty string if unknown/local.
- `classify_provider_error` (105-161) — Return a stable failure category and basic retry guidance.
- `_company` (168-189) — Best-effort provider family identification for cross-company selection.
- `select_temp_worker` (192-245) — Select a funded alternate, preferring a different provider company.
- `should_show_credit_popup` (248-250)
- `mark_credit_popup_shown` (253-255)

**Top dependencies:** `__future__`, `datetime`, `difflib`, `hashlib`, `inspect`, `json`, `math`, `memory_service` (+8 more)

### `workspace_tools.py` — 511 lines

Antigravity-style Workspace File & Command Tools for Fairybread.

**Key symbols:**
- `_parse_attrs` (46-50)
- `_is_placeholder_path` (53-61)
- `_resolve_target_path` (64-74)
- `_resolve_workspace_map_root` (77-111) — Resolve the best workspace root directory for a given target path.
- `_refresh_workspace_map_safe` (114-146) — Rebuild ARCHITECTURE_MAP.md for the target's workspace if path policy allows writing it.
- `execute_readonly_workspace_tools_in_text` (149-268) — Execute read-only [FILE_LIST], [FILE_READ], and [FILE_MAP] requests and return formatted results.
- `execute_approved_action` (271-354) — Execute one approved workspace action dict (`file_write`, `file_patch`, or `run_cmd`).
- `process_workspace_actions_in_text` (357-511) — Evaluate [FILE_WRITE], [FILE_PATCH], and [RUN_CMD] blocks via access_policy.

**Top dependencies:** `__future__`, `access_policy`, `atlas_service`, `os`, `palace_config`, `pathlib`, `re`, `subprocess` (+2 more)
