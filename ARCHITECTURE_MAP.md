# Workspace Architecture Map

- **Base directory:** `E:\Visual_studio\Palace`
- **Generated (UTC):** 2026-12-28T01:59:07.738421+00:00
- **Totals:** 146 modules, 247 classes, 4775 functions and methods, 164341 lines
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

### `access_policy.py` — 500 lines

Deterministic AI Access Permissions & Write Exclusion Policy for Fairybread.

**Key symbols:**
- `class AccessDecision` (79-83)
- `normalize_permission_mode` (86-92)
- `normalize_exclusion_path_str` (95-101)
- `_canonicalize_path` (104-111)
- `_sanitize_exclusions` (114-141)
- `list_local_drives` (144-155) — Return available drive roots using Windows bitmask without touching any drive filesystem.
- `load_access_permissions` (158-190)
- `save_access_permissions` (193-221)
- `match_write_exclusion` (224-256) — Return the most specific matching Write Exclusion entry for target_path, or None.
- `evaluate_path_access` (259-310) — Evaluate read/write/patch/delete against Write Exclusion List first, then Action Mode.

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

### `audio_aec_native/fairybread_audio_aec.cpp` — 623 lines

Fairybread Native x64 WASAPI Communications + Speaker-Loopback Echo Filter DLL

**Key symbols:**
- `method ParseWaveFormat` (46-46)
- `method DecodeMonoFloat` (70-70)
- `class AecEngine` (102-102)
- `method preroll_` (108-108)
- `method Start` (114-114)
- `method Stop` (143-143)
- `method ReadPcm24k` (152-152)
- `method GetTelemetry` (164-164)
- `method SetMuted` (171-171)
- `method SetParams` (181-181)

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

### `build_release.py` — 724 lines

Reproducible Release Build Pipeline for Fairybread (64-bit .exe + Inno Setup .exe + Microsoft Store .msix + Ed25519 Integrity).

**Key symbols:**
- `find_iscc_exe` (53-64)
- `find_makeappx_exe` (67-74)
- `_write_pe_version_file` (77-125)
- `stage_clean_source` (128-176)
- `write_pyinstaller_spec` (179-393)
- `compile_pyinstaller_edition` (396-469)
- `compile_inno_setup` (472-500)
- `_generate_msix_tile_assets` (503-539)
- `build_msix_package` (542-638)
- `main` (641-720)

**Top dependencies:** `__future__`, `argparse`, `glob`, `integrity_service`, `json`, `os`, `palace_config`, `pathlib` (+4 more)

### `builtin_playbooks.py` — 172 lines

Built-in domain playbooks: compact directory entries with on-demand instructions.

**Key symbols:**
- `_tag` (15-17) — Return the exact native tag text for one action.
- `_doc` (19-20)
- `build_playbook_specs` (155-172) — Return fresh ToolSpec entries so registries never share mutable state.

**Top dependencies:** `__future__`, `tool_registry`, `typing`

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

### `companion_actions.py` — 345 lines

Shared Natural-Language Companion Action Layer for Fairybread.

**Key symbols:**
- `_strip_markdown_code_spans` (72-73)
- `clean_valid_agent_name` (154-161) — Validate a candidate AI name, rejecting reserved/junk words and 'auto'.
- `normalize_provider_alias` (164-167) — Resolve a spoken/typed provider name (e.g. 'ChatGPT', 'DeepSeek') to its canonical provider ID.
- `parse_natural_rename_commands` (170-230) — Extract (provider_id, new_name) pairs from natural English sentences.
- `is_pick_name_request` (233-235) — Return True if the user is asking the AI to choose its own name.
- `extract_picked_name_tag` (238-252) — Extract and strip `[MY_NAME: ...]` from an AI reply (ignoring code/backtick examples).
- `parse_standing_style_rules` (255-278) — Extract durable user style/behavior rules from natural phrasing (including short nudges).
- `is_referential_draw_request` (281-286) — Return True for short referential draw prompts like 'draw that for me' or 'turn that into a cartoon'.
- `class RiffBuffer` (290-328) — Session-scoped rolling buffer of recent conversational turns for 'draw that' and callbacks.
- `RiffBuffer.add` (298-311)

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

### `cost_service.py` — 903 lines

Live Multi-Modal Conversation Cost Metering & Ledger Service for Fairybread.

**Key symbols:**
- `estimate_tokens_from_text` (153-157)
- `_usage_attr_optional_int` (160-175)
- `_usage_attr_int` (178-180)
- `extract_sdk_usage_tokens` (183-254) — Extract (input_tokens, output_tokens) from OpenAI/Gemini/Groq/Mistral/Cerebras/Cohere responses.
- `_lookup_model_rates` (260-275)
- `estimate_llm_cost_usd` (281-309) — Estimate LLM turn cost in USD with differential Gemini 4 cache read (-0.95x) and write (+0.25x) accounting.
- `estimate_tts_cost_usd` (312-339)
- `estimate_stt_cost_usd` (342-357)
- `estimate_image_cost_usd` (360-365)
- `format_usd_compact` (368-376)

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

### `dispatcher.py` — 1532 lines

**Key symbols:**
- `_strip_duplicate_inline_history` (51-59) — Remove duplicate inline history when structured turns are passed natively.
- `_symbol` (62-73)
- `_state` (75-76)
- `_notify` (78-93)
- `_positive` (95-100)
- `_cancelled` (102-104)
- `_abort` (106-111)
- `_resolve_override` (113-124)
- `_ladder_flagships` (126-149) — Yield valid tick-6 model IDs and their requested-domain scores.
- `build_max_tier_model_overrides` (151-169) — Resolve only valid tick-6 models, respecting available domain scores.

**Top dependencies:** `__future__`, `concurrent.futures`, `copy`, `dataclasses`, `functools`, `importlib`, `inspect`, `palace_config` (+13 more)

### `docs/app.js` — 1342 lines

Fairybread.me Static Portal Engine (News, Custom JSON Color Theme Studio, Donors, Code Viewer & Release Resolver)

**Key symbols:**
- `class GlobalBillingLedger` (670-670)
- `class LiveAudioSession` (676-676)
- `function loadState` (687-687)
- `method loadState` (687-687)
- `function saveState` (696-696)
- `method saveState` (696-696)
- `function clearLegacyWebsiteCaches` (702-702)
- `method clearLegacyWebsiteCaches` (702-702)
- `function getRequestedTabFromUrl` (708-708)
- `method getRequestedTabFromUrl` (708-708)

### `docs/features.html` — 38 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <meta name="robots" content="noindex, follow" />` (6-6)
- `element <link rel="canonical" href="https://fairybread.me/" />` (7-7)
- `element <meta http-equiv="refresh" content="0; url=./#features" />` (8-8)
- `element <title>` (9-9)
- `element <meta name="description" content="Explore everything built into Fairybread v1.0.0.a: 1-Step xAI Grok Voice 3.0 Realtime + native C++ WASAPI Echo Cancellation, N` (10-10)
- `element <meta property="og:type" content="website" />` (11-11)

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

### `docs/index.html` — 1854 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <title>` (6-6)
- `element <meta name="description" content="No subscriptions. Stop overpaying for AI: bring direct API keys (OpenAI, Gemini, DeepSeek, Claude, Mistral, Groq, Qwen, Cohere` (7-7)
- `element <meta property="og:type" content="website" />` (8-8)
- `element <meta property="og:title" content="Fairybread.me — Multi-AI Desktop Workspace, 100% Local Memory Palace & Live Spend Control" />` (9-9)
- `element <meta property="og:description" content="Every top AI in one fast Windows app. No subscriptions. Direct BYO API keys, OpenRouter, local Ollama, Automations, 2-w` (10-10)
- `element <meta property="og:url" content="https://fairybread.me/" />` (11-11)

### `docs/styles.css` — 2808 lines

**Key symbols:**
- `selector :root` (1-1)
- `selector *` (16-16)
- `selector body` (20-20)
- `selector .sprinkle-bar` (28-28)
- `selector .sprinkle-bar::after` (42-42)
- `selector .site-header` (51-51)
- `selector .header-inner` (67-67)
- `selector .brand` (78-78)
- `selector .brand-icon` (85-85)
- `selector .brand-logo-img` (89-89)

### `docs/terms.html` — 70 lines

**Key symbols:**
- `element <html lang="en">` (2-2)
- `element <head>` (3-3)
- `element <meta charset="UTF-8" />` (4-4)
- `element <meta name="viewport" content="width=device-width, initial-scale=1.0" />` (5-5)
- `element <link rel="canonical" href="https://fairybread.me/terms.html" />` (6-6)
- `element <title>` (7-7)
- `element <style>` (8-8)
- `element <body>` (20-20)
- `element <div class="wrap">` (21-21)
- `element <h1>` (22-22)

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

### `external_tool_discovery.py` — 388 lines

Fairybread external tool discovery.

**Key symbols:**
- `class ExternalTool` (17-47)
- `ExternalTool.searchable_text` (29-39)
- `ExternalTool.metadata` (41-47)
- `get_tool` (200-206) — Return catalogue metadata by stable identifier.
- `list_categories` (208-210) — Return deterministic category names for menu construction.
- `search_tools` (212-229) — Search local metadata without contacting external services.
- `detect_local_tool` (231-264) — Report PATH candidates without executing or approving them.
- `discover_tools` (266-282) — Return serializable results for GUI, CLI and registry adapters.
- `format_discovery_summary` (284-312) — Generate a compact, on-demand discovery response.
- `discover_github_sources` (314-329) — Search upstream source only when explicitly requested.

**Top dependencies:** `__future__`, `argparse`, `dataclasses`, `github_tool_source`, `json`, `pathlib`, `shutil`, `typing`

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

### `fix_register_mismatch.py` — 8 lines

Retired registration fixer retained for legacy command-line invocations.

### `gemini_provider.py` — 670 lines

**Key symbols:**
- `_guess_image_mime` (27-33)
- `_get` (35-38)
- `_finish_reason` (40-50)
- `_rejects_thinking` (52-68)
- `_rejects_max_output_tokens` (71-80)
- `_is_retired_gemini_model_error` (96-114)
- `_resolve_retired_gemini_fallback` (117-129)
- `class _AttemptEvents` (131-171)
- `_AttemptEvents.__init__` (132-135)
- `_AttemptEvents.check` (137-142)

**Top dependencies:** `__future__`, `attachment_service`, `collections.abc`, `contextlib`, `cost_service`, `google`, `google.genai`, `palace_config` (+7 more)

### `github_tool_source.py` — 376 lines

Source-visible GitHub tool discovery for Fairybread.

**Key symbols:**
- `class SourceDiscoveryError` (47-48) — A source candidate failed a mandatory discovery check.
- `class _NoRedirect` (50-52)
- `_NoRedirect.redirect_request` (51-52)
- `class SourceCandidate` (55-70)
- `SourceCandidate.compact` (62-70)
- `_repository` (72-77)
- `_revision` (79-82)
- `_source_path` (84-104)
- `_api_json` (106-140)
- `search_github` (142-209) — Search public repositories using capability words, not job contents.

**Top dependencies:** `__future__`, `base64`, `dataclasses`, `hashlib`, `json`, `os`, `pathlib`, `re` (+6 more)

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

### `idle_service.py` — 3186 lines

Idle Mode Sanctuary service: RAM-only live chat, consensus join vote, and AI-only Idle Memory.

**Key symbols:**
- `is_agreement_or_pass_turn` (65-86) — Detect whether an agent turn is a [PASS] or repetitive agreement loop.
- `_extract_tool_call_fields` (107-158) — Parse `[TOOL: name ...]` attributes cleanly regardless of attribute ordering.
- `strip_unclosed_idle_patch_blocks` (180-231) — Strip complete or truncated [IDLE_PATCH] spans from prose and report truncated files.
- `_parse_idle_tag_attrs` (244-250)
- `_safe_filename` (253-265)
- `sync_source_to_sandbox` (268-331) — Copy Palace source code (.py, .md) into the configured source_mirror_dir for read-only agent inspection.
- `execute_sandbox_tool` (342-984) — Execute a Stage-1 sandboxed read-only tool for Idle or Normal Mode agents.
- `execute_all_code_tools_in_text` (1034-1132) — Parse and run all [TOOL: ...] tags in response_text and return concatenated tool results without ever middle-eliding code blocks.
- `_iter_idle_patch_blocks` (1135-1174) — Structurally find real `[IDLE_PATCH]` spans; mark unclosed blocks truncated instead of scavenging them.
- `extract_patch_manifest_files` (1177-1212) — Return ordered, deduplicated target .py files explicitly requested (respecting negative exclusions).

**Top dependencies:** `__future__`, `access_policy`, `ast`, `atlas_service`, `builtins`, `cost_service`, `datetime`, `difflib` (+21 more)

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

### `license_service.py` — 579 lines

Offline Ed25519 per-person major-version license & plugin keyring service for Fairybread.

**Key symbols:**
- `get_license_store_path` (31-34) — Return the per-user license keyring path (parent is created lazily on write).
- `parse_version_info` (36-53) — Parse a version string into major/minor/is_beta.
- `_b64url_decode` (55-63)
- `_resolve_public_key_b64` (65-69)
- `_extract_token_from_text` (71-80) — Strip comments/whitespace and select the first FB1-/FBM1-/FBP1- token line.
- `verify_license_token` (82-179) — Verify an Ed25519-signed Fairybread license token and return the normalized payload.
- `_parse_iso_date` (181-188)
- `_default_store` (190-198)
- `load_keyring` (200-244) — Load the local keyring, returning a valid default on missing/corrupt JSON.
- `save_keyring` (246-276) — Atomically persist the keyring JSON (temp file + os.replace in same directory).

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

### `mcp_client.py` — 1166 lines

Zero-dependency Outbound MCP Client for Fairybread (Phase 2).

**Key symbols:**
- `get_mcp_control_mode` (55-57)
- `set_mcp_control_mode` (60-71)
- `is_emergency_stopped` (74-75)
- `clear_emergency_stop` (78-82)
- `trigger_emergency_stop` (85-91)
- `_normalized_tool_annotations` (94-96)
- `is_mcp_tool_read_only` (99-116)
- `_require_mcp_tool_permission` (119-136)
- `default_mcp_servers_path` (139-143)
- `_normalize_server` (146-206)

**Top dependencies:** `__future__`, `atexit`, `base64`, `binascii`, `datetime`, `json`, `os`, `pathlib` (+8 more)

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

### `memory_service.py` — 3554 lines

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
- `normalize_notebook_room_slug` (227-235) — Return a stable, Unicode-aware room identifier.

**Top dependencies:** `__future__`, `array`, `collections`, `contextlib`, `cost_service`, `credential_store`, `dataclasses`, `datetime` (+20 more)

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

### `orchestrator.py` — 11797 lines

**Key symbols:**
- `_resilient_dispatch_single_map` (51-71) — Return a single-provider result map using resilient dispatch when available.
- `_merge_steering_notes_multimodal` (74-105) — Merge live steering notes while keeping all multimodal attachment tags under the attachment marker.
- `_sanitize_degenerate_hop_output` (108-133) — Detect and truncate parameter-repetition / token-spam loops in Post-Tool Hop output.
- `_strip_internal_tool_scaffolding` (136-146) — Strip leaked internal [TOOL: ...], [Round N Post-Tool Hop ...], and [ON-DEMAND SOURCE CODE TOOL RESULT] dumps from final_answer.
- `_strip_forged_tool_outputs` (183-221) — Strip LLM-forged `[🛠 Tool #... result:]` and `[ON-DEMAND SOURCE CODE TOOL RESULT]` blocks from raw model output.
- `_extract_positive_draft_numbers` (387-412) — Return deduplicated positive draft/option numbers (e.g. 'No, not Draft 1 - use Draft 2' -> [2]).
- `_extract_selected_draft_number` (415-440)
- `_is_draft_mix_followup` (443-447)
- `_extract_requested_image_size` (450-470)
- `_has_prior_single_or_master_render` (473-497) — Return True when the most recent assistant response already rendered a single/master image.

**Top dependencies:** `access_policy`, `ast`, `attachment_service`, `companion_actions`, `concurrent.futures`, `context_service`, `copy`, `cost_service` (+38 more)

### `owner_keygen.py` — 198 lines

Owner-Only Ed25519 License Key & Revocation List Signer for Fairybread (`owner_keygen.py`).

**Key symbols:**
- `_b64url_encode` (26-27)
- `_b64url_decode` (30-33)
- `canonical_payload_bytes` (36-37)
- `mint_license_key` (40-76)
- `verify_token_locally` (79-95)
- `update_revoked_keys_file` (98-125)
- `main` (128-194)

**Top dependencies:** `__future__`, `argparse`, `base64`, `csv`, `datetime`, `integrity_service`, `json`, `pathlib` (+1 more)

### `palace_cli.py` — 137 lines

**Key symbols:**
- `build_configured_palace` (14-54)
- `main` (57-133)

**Top dependencies:** `argparse`, `bootstrap`, `context_service`, `credential_store`, `local_cli_provider`, `palace_config`, `pathlib`, `provider_loader` (+1 more)

### `palace_config.py` — 5265 lines

**Key symbols:**
- `is_frozen_app` (13-15) — Return True when running from a compiled PyInstaller executable (Fairybread.exe / FairybreadMCP.exe).
- `is_msix_packaged` (18-27) — Return True when executing inside a Windows MSIX / Microsoft Store package identity.
- `_migrate_legacy_palace_appdata_once` (34-166) — Safely copy legacy %LOCALAPPDATA%\Palace data into %LOCALAPPDATA%\Fairybread once.
- `get_appdata_root` (169-175) — Return per-user anchored AppData root (%LOCALAPPDATA%\Fairybread) for keys, config, and themes.
- `append_runtime_error_log` (182-200) — Append a bounded timestamped diagnostic entry to %LOCALAPPDATA%\Palace\runtime_errors.log.
- `format_inline_provider_error` (203-215) — Condense raw provider/JSON errors into a readable single-line message without mid-model truncation.
- `get_app_install_dir` (218-222) — Return the directory containing the running executable (frozen) or main Python source (dev).
- `get_resource_path` (225-240) — Resolve bundled read-only resource path cleanly across dev runs, PyInstaller _MEIPASS, and install dir.
- `version_to_windows_4part` (243-256) — Convert Fairybread version ('0.92f', '0.9.1a', '1.0.0.a') into strict 4-part Windows/MSIX numeric version.
- `_resolve_default_config_path` (259-274)

**Top dependencies:** `access_policy`, `cerebras.cloud.sdk`, `cohere`, `copy`, `credential_store`, `ctypes`, `datetime`, `email_service` (+20 more)

### `palace_gui.py` — 35227 lines

Palace desktop interface. Provider and memory work remains in core services.

**Key symbols:**
- `class _LibreOptionsTreeWidget` (139-211) — Native tree sidebar combining mIRC's crisp [+]/[-] expand boxes with LibreOffice's clean 1px connector lines.
- `_LibreOptionsTreeWidget.__init__` (142-153)
- `_LibreOptionsTreeWidget.set_branch_palette` (155-164)
- `_LibreOptionsTreeWidget.drawBranches` (166-211)
- `class _NoScrollWheelFilter` (214-225) — Prevent mouse-wheel scrolling inside a QScrollArea from accidentally changing unfocused combos/sliders.
- `_NoScrollWheelFilter.eventFilter` (217-225)
- `format_chat_timestamp` (228-247) — Format ISO timestamp to human-friendly ChatGPT-style display ('Today 8:51 AM', etc.).
- `format_time_only` (250-262) — Format ISO timestamp to time only ('12:59 PM') for message bubble footers, matching ChatGPT exactly.
- `format_message_timestamp` (265-307) — Format a message footer relative to a local or supplied reference clock.
- `has_any_configured_ai_agents` (319-356) — Return True if at least one AI agent (API key, OpenRouter seat, local CLI council member, or enabled Ollama) is configured.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtNetwork`, `PySide6.QtWidgets`, `access_policy`, `argparse`, `attachment_service`, `automations_service` (+62 more)

### `palace_ouroboros.py` — 1905 lines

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
- `stamp_docs_asset_cache_busters` (355-416) — Stamp short SHA-256 content hashes onto styles.css and app.js URLs in docs/index.html.
- `_sync_editable_doc_files` (418-469) — Copy allowlisted non-Python docs and docs web assets from src_dir to dst_dir.

**Top dependencies:** `PySide6.QtWidgets`, `__future__`, `ast`, `datetime`, `hashlib`, `json`, `logging`, `os` (+13 more)

### `palace_promote.py` — 242 lines

Fairybread Code Promotion Tool — Sandbox to Master & Git Pipeline.

**Key symbols:**
- `_iter_promotable_relpaths` (36-42)
- `_iter_py_relpaths` (45-57)
- `show_diff` (60-102) — Compare staged files against master E: files and display differences.
- `promote_to_main` (105-159) — Validate sandbox staging files and promote them into E: repository with a safe backup.
- `push_to_git` (162-219) — Stage, commit, and push changes from master E: repository to GitHub remotes.
- `main` (222-238)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `difflib`, `filecmp`, `os`, `pathlib`, `py_compile` (+4 more)

### `palace_release_sync.py` — 398 lines

Fairybread End-of-Day & Major Update Master Release Sync Pipeline (`palace_release_sync.py`).

**Key symbols:**
- `version_to_windows_4part` (59-71)
- `get_current_version` (74-79)
- `update_all_version_references` (82-207)
- `sync_local_directories` (210-250)
- `build_installers_and_sync_verify_html` (253-282)
- `commit_and_push_git` (285-320)
- `publish_github_release` (323-354)
- `main` (357-394)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `hashlib`, `pathlib`, `py_compile`, `re`, `shutil` (+2 more)

### `palace_theme.py` — 9472 lines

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

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtSvg`, `PySide6.QtWidgets`, `__future__`, `attachment_service`, `base64`, `collections` (+27 more)

### `palace_watchdog.py` — 375 lines

Immutable Palace Watchdog & Hot-Reboot Launcher (`palace_watchdog.py`).

**Key symbols:**
- `_log` (46-54)
- `_stop_existing_palace_gui` (57-76) — Stop any running `pythonw.exe` / `python.exe` executing `palace_gui.py` inside LIVE_DIR.
- `_launch_palace_on_interactive_desktop` (79-110) — Launch the active PalaceWindow instance onto the desktop.
- `_atomic_write_json` (113-130)
- `perform_hot_reboot` (133-337)
- `main` (340-371)

**Top dependencies:** `__future__`, `argparse`, `datetime`, `json`, `os`, `palace_ouroboros`, `pathlib`, `shutil` (+4 more)

### `parked_work_service.py` — 611 lines

Durable local recovery journal for Fairybread coding and patch jobs.

**Key symbols:**
- `_now` (18-19)
- `_root` (22-26)
- `_job_id` (29-30)
- `_db` (34-73)
- `_lease_path` (76-77)
- `_acquire` (80-98) — Acquire a process-owned lease, released automatically on hard exit.
- `_release` (101-108)
- `begin_job` (111-146) — Commit the original request before dispatching any coding work.
- `record_event` (149-166) — Append one process event or verbatim artifact without truncation.
- `_store_verified_delivery` (169-341) — Persist a delivery using an independently authenticated owner binding.

**Top dependencies:** `__future__`, `contextlib`, `datetime`, `fcntl`, `json`, `msvcrt`, `os`, `palace_config` (+4 more)

### `patch_review_policy.py` — 101 lines

Review policy for closed-loop source patches.

**Key symbols:**
- `class ReviewPolicyError` (10-11) — No valid review route or affirmative review is available.
- `class ReviewPlan` (14-16)
- `select_review_plan` (18-52) — Select reviewers without weakening multi-provider independence.
- `diff_digest` (54-61) — Bind the review verdict to the exact proposed diff.
- `solo_review_prompt` (63-85) — Construct a dedicated adversarial review request.
- `require_solo_approval` (87-101) — Fail closed on missing, ambiguous, stale or negative verdicts.

**Top dependencies:** `dataclasses`, `hashlib`

### `preview_feature_catalogue.py` — 1162 lines

Generate a standalone local HTML preview of the redesigned Fairybread feature catalogue.

**Key symbols:**
- `_clean_space` (203-205) — Collapse runs of whitespace into single spaces.
- `class FeatureParser` (208-327) — Extract version metadata and grouped feature bullets from ``#tab-features``.
- `FeatureParser.__init__` (211-227)
- `FeatureParser.handle_starttag` (229-264)
- `FeatureParser.handle_endtag` (266-295)
- `FeatureParser.handle_data` (297-308)
- `FeatureParser._flush_item` (310-327)
- `parse_features_html` (330-336) — Parse ``#tab-features`` from ``docs/index.html`` markup.
- `_candidate_sources` (339-348)
- `load_features` (351-367) — Load real website features from ``docs/index.html``, or return sample content.

**Top dependencies:** `__future__`, `argparse`, `html`, `html.parser`, `pathlib`, `re`, `tempfile`, `webbrowser`

### `prompt_deduplication.py` — 273 lines

Conservative prompt deduplication helpers for Fairybread.

**Key symbols:**
- `_lines` (20-21)
- `_body` (23-26)
- `deduplicate_profile_blocks` (28-78) — Keep the first complete copy of explicitly labeled profile material.
- `class _Window` (98-106)
- `_parse_window` (108-136)
- `_combine` (138-155)
- `_eol` (157-158)
- `_render` (160-173)
- `merge_source_evidence_ranges` (175-231) — Merge compatible windows from one evidence snapshot; pass other text through.
- `select_matching_domain_playbooks` (247-273) — Return only matched instruction text, in fixed registry-name order.

**Top dependencies:** `__future__`, `dataclasses`, `re`, `tool_registry`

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

### `quarantined_tool_builder.py` — 439 lines

Non-executing construction of quarantined Python tool candidates.

**Key symbols:**
- `class ToolConstructionError` (22-23) — A quarantined candidate failed construction requirements.
- `_unique_object` (25-31)
- `_decode_package` (33-65)
- `_decode_source` (67-90)
- `_function_descriptor` (92-146)
- `construct_candidates` (148-217) — Construct inert descriptors without importing or executing source.
- `_validate_contract_module` (219-286) — Reject module-level behavior outside the supported static contract.
- `_validate_expected_parameters` (288-318) — Validate a trusted, ordered parameter contract.
- `validate_candidate_contract` (320-404) — Compile and check a selected candidate without executing its source.
- `compact_candidate_index` (406-439) — Return bounded identifiers without exposing downloaded source.

**Top dependencies:** `ast`, `base64`, `binascii`, `hashlib`, `hmac`, `json`, `re`

### `quarantined_tool_isolation.py` — 346 lines

Restricted, isolated runtime testing for quarantined tool candidates.

**Key symbols:**
- `class IsolationError` (33-34) — A candidate or its trusted test plan failed isolated validation.
- `_integer` (49-52)
- `_expression` (54-86)
- `_selected_function` (88-108)
- `_prepare_function` (110-150)
- `_prepare_cases` (152-178)
- `_run_worker` (238-292)
- `validate_isolated_candidate` (294-346) — Check trusted vectors using isolated restricted-expression evaluation.

**Top dependencies:** `ast`, `hashlib`, `json`, `os`, `quarantined_tool_builder`, `subprocess`, `sys`, `tempfile`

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

### `search_service.py` — 3148 lines

3-Tier Hybrid & Sharded Web Search Engine for Fairybread (Default Light, Moderate /msearch, Deep /deepsearch).

**Key symbols:**
- `_get_live_palace_py_filenames` (186-200) — Derive known Fairybread .py filenames dynamically from the app directory (cached 15s).
- `detect_organic_turn_intents` (209-272) — Infer natural-language authorization, Fairybread self-modification intent, and detail preference.
- `has_explicit_approval_gate` (296-308) — Return True when the user explicitly asks to see findings/plans before any code patch or restart.
- `is_explicit_advisory_only` (324-340) — Return True only when the user explicitly requests a read-only/advisory audit forbidding implementation.
- `is_natural_patch_approval` (354-370) — Return True for multi-sentence imperative approvals of a prior plan (e.g. 'Proceed with this update...').
- `has_palace_modification_topic` (373-382) — Return True when the prompt describes changing Fairybread/Palace UI or code behavior.
- `is_terse_patch_confirmation` (385-397) — Return True only when the entire user message is an unconditional approval of a pending proposal.
- `parse_turn_commands` (401-526) — Parse inline slash switches (/autopatch, /code, /tangent, /fullrender, /search, /searchm, /searchd)
- `parse_search_command` (529-578) — Return (resolved_depth, cleaned_question) where resolved_depth is 'none', 'light', 'moderate', or 'deep'.
- `class WebSearchHit` (582-588)

**Top dependencies:** `PIL`, `PySide6.QtCore`, `PySide6.QtGui`, `__future__`, `concurrent.futures`, `credential_store`, `dataclasses`, `datetime` (+16 more)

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

### `synthesizer.py` — 853 lines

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

### `test_builtin_playbooks.py` — 327 lines

Tests for the built-in domain playbooks and their registry integration.

**Key symbols:**
- `render_tag` (76-77)
- `class BuiltinPlaybookTests` (79-324)
- `BuiltinPlaybookTests.setUp` (80-86)
- `BuiltinPlaybookTests.make_registry` (88-89)
- `BuiltinPlaybookTests.assert_playbooks_registered` (91-130)
- `BuiltinPlaybookTests.test_expected_names_are_unique` (132-146)
- `BuiltinPlaybookTests.test_fresh_construction_and_repeated_rescans` (148-168)
- `BuiltinPlaybookTests.test_rescan_is_not_replaced_on_the_instance` (170-175)
- `BuiltinPlaybookTests.test_spec_metadata` (177-187)
- `BuiltinPlaybookTests.test_specs_are_not_shared_between_builds` (189-191)

**Top dependencies:** `__future__`, `builtin_playbooks`, `pathlib`, `re`, `sys`, `tempfile`, `tool_registry`, `unittest`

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

### `test_dispatcher.py` — 135 lines

**Key symbols:**
- `class FakeProvider` (9-18)
- `FakeProvider.__init__` (10-11)
- `FakeProvider.generate` (13-18)
- `class SynchronisedProvider` (20-32)
- `SynchronisedProvider.__init__` (21-23)
- `SynchronisedProvider.generate` (25-32)
- `class FailingProvider` (35-37)
- `FailingProvider.generate` (36-37)
- `test_dispatcher` (40-101)
- `test_streaming_dead_socket_limits` (104-129)

**Top dependencies:** `dispatcher`, `provider_registry`, `providers`, `streaming.deadlines`, `threading`, `types`

### `test_external_tool_discovery.py` — 141 lines

Regression tests for Fairybread external tool discovery.

**Key symbols:**
- `class ExternalToolDiscoveryTests` (12-138)
- `ExternalToolDiscoveryTests.test_catalogue_has_unique_identifiers` (14-19)
- `ExternalToolDiscoveryTests.test_catalogue_has_upstream_references` (21-28)
- `ExternalToolDiscoveryTests.test_tools_are_not_bundled` (30-38)
- `ExternalToolDiscoveryTests.test_case_insensitive_search` (40-42)
- `ExternalToolDiscoveryTests.test_multi_keyword_search` (44-46)
- `ExternalToolDiscoveryTests.test_category_filter` (48-53)
- `ExternalToolDiscoveryTests.test_unknown_tool_returns_none` (55-58)
- `ExternalToolDiscoveryTests.test_missing_executable_is_not_an_error` (60-68)
- `ExternalToolDiscoveryTests.test_detected_executable_is_not_approved` (70-81)

**Top dependencies:** `__future__`, `external_tool_discovery`, `json`, `pathlib`, `unittest`, `unittest.mock`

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

### `test_github_tool_source.py` — 253 lines

Offline regression tests for GitHub source discovery.

**Key symbols:**
- `class GithubToolSourceTests` (13-250)
- `GithubToolSourceTests.setUp` (14-26)
- `GithubToolSourceTests.fetch` (28-68)
- `GithubToolSourceTests.test_search_pins_revision` (70-73)
- `GithubToolSourceTests.test_missing_capability_rejected_before_network` (75-79)
- `GithubToolSourceTests.test_invalid_repository_identifiers` (81-91)
- `GithubToolSourceTests.test_mutable_revision_rejected` (93-95)
- `GithubToolSourceTests.test_source_path_traversal_rejected` (97-108)
- `GithubToolSourceTests.test_quarantine_is_inert_and_unapproved` (110-136)
- `GithubToolSourceTests.test_quarantine_to_static_candidate_construction` (138-169)

**Top dependencies:** `base64`, `github_tool_source`, `hashlib`, `json`, `pathlib`, `quarantined_tool_builder`, `tempfile`, `unittest` (+1 more)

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

### `test_license_service.py` — 237 lines

Unit and offscreen GUI tests for Fairybread's 14-day trial & Ed25519 license enforcement.

**Key symbols:**
- `_make_ephemeral_keypair` (21-46) — Create an in-memory Ed25519 keypair matching integrity_service's public-key format.
- `_mint_test_token` (48-78)
- `class TestLicenseServiceTrialAndActivation` (80-176)
- `TestLicenseServiceTrialAndActivation.setUp` (81-84)
- `TestLicenseServiceTrialAndActivation.tearDown` (86-87)
- `TestLicenseServiceTrialAndActivation.test_fresh_empty_keyring_starts_14_day_trial_without_beta_exemption` (89-102)
- `TestLicenseServiceTrialAndActivation.test_ensure_trial_started_persists_and_preserves_first_seen_date` (104-116)
- `TestLicenseServiceTrialAndActivation.test_first_seen_14_or_more_days_ago_expires_and_locks_workspace` (118-134)
- `TestLicenseServiceTrialAndActivation.test_active_days_over_14_expires_trial` (136-151)
- `TestLicenseServiceTrialAndActivation.test_activating_minted_fb1_core_key_unlocks_and_clears_status_text` (153-176)

**Top dependencies:** `PySide6.QtWidgets`, `__future__`, `base64`, `cryptography.hazmat.primitives`, `cryptography.hazmat.primitives.asymmetric`, `datetime`, `integrity_service`, `json` (+7 more)

### `test_lightweight_tool_context.py` — 131 lines

Regression tests for lightweight tool discovery and instruction lookup.

**Key symbols:**
- `class LightweightToolContextTests` (9-128)
- `LightweightToolContextTests.setUp` (11-45)
- `LightweightToolContextTests.test_directory_contains_capability` (47-50)
- `LightweightToolContextTests.test_directory_excludes_detailed_instructions` (52-56)
- `LightweightToolContextTests.test_directory_excludes_unavailable_tools` (58-61)
- `LightweightToolContextTests.test_description_is_bounded` (63-68)
- `LightweightToolContextTests.test_description_is_single_line` (70-74)
- `LightweightToolContextTests.test_long_unbroken_description_is_bounded` (76-78)
- `LightweightToolContextTests.test_instruction_lookup_returns_requested_tool_only` (80-86)
- `LightweightToolContextTests.test_instruction_lookup_normalizes_name` (88-90)

**Top dependencies:** `tool_registry`, `types`, `unittest`, `unittest.mock`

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

### `test_message_timestamps.py` — 176 lines

Regression coverage for Palace message footer timestamps.

**Key symbols:**
- `class MessageTimestampTests` (8-173)
- `MessageTimestampTests.setUp` (9-10)
- `MessageTimestampTests.check_timestamp` (12-19)
- `MessageTimestampTests.test_today_time_only` (21-25)
- `MessageTimestampTests.test_yesterday` (27-31)
- `MessageTimestampTests.test_older_same_year` (33-37)
- `MessageTimestampTests.test_older_different_year` (39-43)
- `MessageTimestampTests.test_single_digit_day_without_leading_zero` (45-49)
- `MessageTimestampTests.test_yesterday_across_year_boundary` (51-56)
- `MessageTimestampTests.test_midnight_calendar_boundary` (58-63)

**Top dependencies:** `datetime`, `palace_gui`, `unittest`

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

### `test_palace_gui.py` — 4073 lines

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

### `test_parked_work_service.py` — 316 lines

**Key symbols:**
- `_temporary_root` (7-10)
- `test_parked_work_preservation` (13-33)
- `test_short_id_recovers_original_without_mutation` (36-67)
- `test_short_id_rejects_ambiguous_parked_records` (69-94)
- `test_short_id_cannot_mutate_original` (96-119)
- `test_parked_work_success_and_reboot` (121-130)
- `test_parked_work_crash_and_parallel_isolation` (133-147)
- `test_parked_work_retry_preserves_original` (150-193)
- `test_interrupted_retry_preserves_original` (195-220)
- `test_discarded_retry_preserves_original` (222-236)

**Top dependencies:** `parked_work_service`, `pathlib`, `pytest`, `unittest.mock`, `uuid`

### `test_patch_review_policy.py` — 109 lines

Offline regression tests for closed-loop patch review policy.

**Key symbols:**
- `class PatchReviewPolicyTests` (13-106)
- `PatchReviewPolicyTests.setUp` (15-22)
- `PatchReviewPolicyTests.test_single_provider_requires_separate_self_review` (24-27)
- `PatchReviewPolicyTests.test_provider_names_are_normalized` (29-35)
- `PatchReviewPolicyTests.test_multiple_providers_require_independence` (37-43)
- `PatchReviewPolicyTests.test_multiple_coders_cannot_self_approve` (45-50)
- `PatchReviewPolicyTests.test_multiple_providers_exclude_every_coder` (52-58)
- `PatchReviewPolicyTests.test_no_provider_fails_closed` (60-62)
- `PatchReviewPolicyTests.test_prompt_contains_exact_diff_and_digest` (64-67)
- `PatchReviewPolicyTests.test_exact_approval_is_accepted` (69-75)

**Top dependencies:** `patch_review_policy`, `unittest`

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

### `test_post_reboot_task_delivery.py` — 277 lines

Regression tests for durable post-reboot continuation delivery.

**Key symbols:**
- `class PostRebootTaskDeliveryTests` (11-274)
- `PostRebootTaskDeliveryTests.setUp` (12-32)
- `PostRebootTaskDeliveryTests.write_task` (34-45)
- `PostRebootTaskDeliveryTests.test_repeated_startup_reads_do_not_consume_task` (47-51)
- `PostRebootTaskDeliveryTests.test_matching_launch_acknowledgement_removes_task` (53-59)
- `PostRebootTaskDeliveryTests.test_stale_callback_cannot_remove_replacement_task` (61-68)
- `PostRebootTaskDeliveryTests.test_execution_settings_survive_serialization` (70-94)
- `PostRebootTaskDeliveryTests.test_long_ordered_request_is_not_truncated` (96-103)
- `PostRebootTaskDeliveryTests.test_malformed_pending_task_is_preserved` (105-109)
- `PostRebootTaskDeliveryTests.test_missing_task_id_is_preserved` (111-118)

**Top dependencies:** `json`, `palace_ouroboros`, `pathlib`, `tempfile`, `unittest`, `unittest.mock`

### `test_post_reboot_verification.py` — 175 lines

Regression coverage for post-reboot completion classification.

**Key symbols:**
- `class PostRebootVerificationTests` (11-172)
- `PostRebootVerificationTests.test_empty_response_is_not_completion` (12-15)
- `PostRebootVerificationTests.test_absence_of_blockers_is_not_completion` (17-26)
- `PostRebootVerificationTests.test_explicit_unfinished_work_prevents_completion` (28-56)
- `PostRebootVerificationTests.test_affirmative_completion_is_preserved` (58-71)
- `PostRebootVerificationTests.test_empty_target_discovery_is_not_completion` (73-82)
- `PostRebootVerificationTests.test_reported_no_patches_staged_failure_is_not_completion` (84-106)
- `PostRebootVerificationTests.test_unstaged_synthesis_overrides_provider_completion` (108-128)
- `PostRebootVerificationTests.test_successful_provider_fallback` (130-137)
- `PostRebootVerificationTests.test_failed_provider_cannot_establish_completion` (139-148)

**Top dependencies:** `orchestrator`, `types`, `unittest`

### `test_prompt_deduplication.py` — 175 lines

Standalone prompt deduplication regressions.

**Key symbols:**
- `source_row` (21-22)
- `window` (24-26)
- `class ProfileTests` (28-53)
- `ProfileTests.test_duplicate_summary_leaves_independent_record_exactly_intact` (29-35)
- `ProfileTests.test_repeated_sections_and_personalisation` (37-44)
- `ProfileTests.test_unlabelled_memory_and_changed_sections_survive` (46-53)
- `class EvidenceTests` (55-117)
- `EvidenceTests.assert_union` (56-60)
- `EvidenceTests.test_overlap_and_adjacency_in_both_orders` (62-69)
- `EvidenceTests.test_bridge_and_exact_terminal_line_ending` (71-84)

**Top dependencies:** `prompt_deduplication`, `sys`, `types`, `unittest`, `unittest.mock`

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

### `test_quarantined_tool_builder.py` — 201 lines

Offline unittest coverage for quarantined tool construction.

**Key symbols:**
- `class QuarantinedToolBuilderTests` (11-198)
- `QuarantinedToolBuilderTests.package` (12-25)
- `QuarantinedToolBuilderTests.encode` (27-29)
- `QuarantinedToolBuilderTests.construct` (31-33)
- `QuarantinedToolBuilderTests.test_construct_public_function` (35-46)
- `QuarantinedToolBuilderTests.test_quarantine_cannot_be_promoted_by_construction` (48-57)
- `QuarantinedToolBuilderTests.test_module_body_is_never_executed` (59-67)
- `QuarantinedToolBuilderTests.test_external_process_is_never_started` (69-80)
- `QuarantinedToolBuilderTests.test_defaults_are_not_evaluated` (82-91)
- `QuarantinedToolBuilderTests.test_required_keyword_only_parameter` (93-99)

**Top dependencies:** `base64`, `hashlib`, `json`, `quarantined_tool_builder`, `unittest`, `unittest.mock`

### `test_quarantined_tool_contract.py` — 248 lines

Offline regression tests for quarantined tool compilation and contracts.

**Key symbols:**
- `class QuarantinedToolContractTests` (16-245)
- `QuarantinedToolContractTests.package` (19-28)
- `QuarantinedToolContractTests.prepare` (30-34)
- `QuarantinedToolContractTests.parameter` (37-42)
- `QuarantinedToolContractTests.validate` (44-52)
- `QuarantinedToolContractTests.test_compilation_and_exact_contract_pass` (54-74)
- `QuarantinedToolContractTests.test_compile_rejects_ast_valid_invalid_function` (76-88)
- `QuarantinedToolContractTests.test_rejects_duplicate_python_argument` (90-93)
- `QuarantinedToolContractTests.test_parameter_contract_mismatches_fail_closed` (95-117)
- `QuarantinedToolContractTests.test_wrong_entry_point_rejected` (119-127)

**Top dependencies:** `base64`, `hashlib`, `json`, `pathlib`, `quarantined_tool_builder`, `tempfile`, `unittest`

### `test_quarantined_tool_isolation.py` — 436 lines

Offline regression coverage for restricted candidate isolation.

**Key symbols:**
- `class QuarantinedToolIsolationTests` (21-432)
- `QuarantinedToolIsolationTests.prepare` (24-36)
- `QuarantinedToolIsolationTests.parameter` (39-44)
- `QuarantinedToolIsolationTests.case` (47-48)
- `QuarantinedToolIsolationTests.validate` (50-61)
- `QuarantinedToolIsolationTests.test_real_worker_preserves_quarantine_and_identity` (63-109)
- `QuarantinedToolIsolationTests.test_real_worker_supported_integer_operations` (111-122)
- `QuarantinedToolIsolationTests.test_real_worker_constant_expression` (124-131)
- `QuarantinedToolIsolationTests.test_wrong_expected_result_fails_closed` (133-140)
- `QuarantinedToolIsolationTests.test_arithmetic_failure_and_intermediate_overflow` (142-156)

**Top dependencies:** `base64`, `hashlib`, `json`, `os`, `pathlib`, `quarantined_tool_builder`, `quarantined_tool_isolation`, `subprocess` (+4 more)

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

### `test_round2_assignment_scope.py` — 59 lines

Static checks for trusted job ID forwarding in Round 2 dispatch.

**Key symbols:**
- `class Round2AssignmentScopeTests` (11-56)
- `Round2AssignmentScopeTests.setUpClass` (14-16)
- `Round2AssignmentScopeTests.test_round2_dispatch_forwards_trusted_job` (18-35)
- `Round2AssignmentScopeTests.test_job_id_never_resolves_as_a_global` (37-56) — A global lookup would raise a NameError hidden by the caller.

**Top dependencies:** `ast`, `pathlib`, `symtable`, `unittest`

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

### `test_tool_manifest_approval.py` — 79 lines

Regression tests for pinned tool manifest approval checks.

**Key symbols:**
- `class ToolManifestApprovalTests` (17-79)
- `ToolManifestApprovalTests.setUp` (18-44)
- `ToolManifestApprovalTests.save_approval` (46-50)
- `ToolManifestApprovalTests.test_intact_pinned_manifest_is_accepted` (52-53)
- `ToolManifestApprovalTests.test_deleted_pinned_manifest_is_denied` (55-61)
- `ToolManifestApprovalTests.test_missing_manifest_path_is_denied_when_pinned` (63-65)
- `ToolManifestApprovalTests.test_changed_pinned_manifest_is_denied` (67-73)
- `ToolManifestApprovalTests.test_legacy_approval_without_manifest_pin_is_accepted` (75-79)

**Top dependencies:** `json`, `pathlib`, `tempfile`, `tool_registry`, `unittest`, `unittest.mock`

### `test_tool_registry.py` — 161 lines

Security and live end-to-end verification tests for tool_registry.py.

**Key symbols:**
- `class ToolRegistrySecurityAndLiveTests` (18-157)
- `ToolRegistrySecurityAndLiveTests.setUp` (19-24)
- `ToolRegistrySecurityAndLiveTests.tearDown` (26-27)
- `ToolRegistrySecurityAndLiveTests.test_1_m_drive_blocked` (29-32)
- `ToolRegistrySecurityAndLiveTests.test_2_e_master_write_blocked` (34-39)
- `ToolRegistrySecurityAndLiveTests.test_3_modified_pinned_script_and_builtin_shadow_blocked` (41-70)
- `ToolRegistrySecurityAndLiveTests.test_4_git_disallowed_ops_blocked_and_readonly_allowed` (72-79)
- `ToolRegistrySecurityAndLiveTests.test_5_ssrf_blocked_and_public_https_allowed` (81-92)
- `ToolRegistrySecurityAndLiveTests.test_6_malformed_manifest_quarantined` (94-101)
- `ToolRegistrySecurityAndLiveTests.test_7_runaway_child_process_killed_on_timeout` (103-109)

**Top dependencies:** `__future__`, `idle_service`, `json`, `os`, `pathlib`, `sys`, `tempfile`, `tool_registry` (+1 more)

### `test_trusted_assignment_channel.py` — 117 lines

Regression coverage for the trusted assignment dispatch channel.

**Key symbols:**
- `class TrustedAssignmentChannelTests` (11-114)
- `TrustedAssignmentChannelTests.test_registered_tool_forwards_assignment` (13-25)
- `TrustedAssignmentChannelTests.test_registered_tool_defaults_to_no_assignment` (27-38)
- `TrustedAssignmentChannelTests._dispatch` (40-54)
- `TrustedAssignmentChannelTests.test_sandbox_tool_forwards_assignment` (56-59)
- `TrustedAssignmentChannelTests.test_sandbox_tool_ignores_assignment_in_model_arguments` (61-64)
- `TrustedAssignmentChannelTests._dispatch_tag` (66-79)
- `TrustedAssignmentChannelTests.test_tag_dispatch_forwards_application_assignment` (81-84)
- `TrustedAssignmentChannelTests.test_tag_dispatch_ignores_assignment_in_tag_text` (86-87)
- `TrustedAssignmentChannelTests._dispatch_raw_tag_text` (89-105)

**Top dependencies:** `idle_service`, `pathlib`, `tempfile`, `tool_registry`, `unittest`, `unittest.mock`

### `test_v0249_recovery_regressions.py` — 348 lines

Regression coverage for durable recovery across v0247-v0249.

**Key symbols:**
- `class DurableRecoveryRegressionTests` (21-214)
- `DurableRecoveryRegressionTests.setUp` (22-41)
- `DurableRecoveryRegressionTests.write_recovery` (43-91)
- `DurableRecoveryRegressionTests.test_execution_budget_recovery_preserves_complete_history` (93-105)
- `DurableRecoveryRegressionTests.test_cancelled_handoff_preserves_suspension` (107-120)
- `DurableRecoveryRegressionTests.test_recovery_reasons_remain_distinct` (122-142)
- `DurableRecoveryRegressionTests.test_repeated_reboots_preserve_ordered_remaining_work` (144-194)
- `DurableRecoveryRegressionTests.test_failed_atomic_replace_keeps_previous_recovery` (196-214)
- `class ParkedRecoveryLookupRegressionTests` (216-345)
- `ParkedRecoveryLookupRegressionTests.setUp` (220-252)

**Top dependencies:** `contextlib`, `json`, `palace_ouroboros`, `parked_work_service`, `pathlib`, `sqlite3`, `tempfile`, `unittest` (+1 more)

### `test_verified_tool_end_to_end.py` — 199 lines

Section 8 end-to-end lifecycle tests for verified_tool + measured prompt savings.

**Key symbols:**
- `class VerifiedToolEndToEndTests` (16-195)
- `VerifiedToolEndToEndTests.setUp` (17-58)
- `VerifiedToolEndToEndTests._fresh_registry` (60-64)
- `VerifiedToolEndToEndTests.test_full_lifecycle_register_restart_execute_and_fail_closed` (66-153)
- `VerifiedToolEndToEndTests.test_prompt_directory_and_deduplication_token_savings` (155-195)

**Top dependencies:** `base64`, `hashlib`, `json`, `orchestrator`, `pathlib`, `quarantined_tool_builder`, `tempfile`, `tool_registry` (+2 more)

### `test_verified_tool_inventory.py` — 225 lines

Regression coverage for authenticated registry restoration inventory.

**Key symbols:**
- `class VerifiedInventoryTests` (18-221)
- `VerifiedInventoryTests.setUp` (20-27)
- `VerifiedInventoryTests.authorize` (29-33)
- `VerifiedInventoryTests.reopen` (35-40)
- `VerifiedInventoryTests.register` (42-77)
- `VerifiedInventoryTests.test_empty_inventory` (79-83)
- `VerifiedInventoryTests.test_restart_restores_authenticated_inventory` (85-92)
- `VerifiedInventoryTests.test_inventory_contains_only_compact_fields` (94-106)
- `VerifiedInventoryTests.test_inventory_does_not_run_arithmetic_worker` (108-117)
- `VerifiedInventoryTests.test_no_default_prompt_growth` (119-129)

**Top dependencies:** `base64`, `hashlib`, `json`, `pathlib`, `quarantined_tool_builder`, `tempfile`, `unittest`, `unittest.mock` (+1 more)

### `test_verified_tool_metrics.py` — 50 lines

**Key symbols:**
- `class VerifiedToolMetricsTests` (5-47)
- `VerifiedToolMetricsTests.measure` (7-13)
- `VerifiedToolMetricsTests.test_accounting` (15-20)
- `VerifiedToolMetricsTests.test_regression_is_not_hidden` (22-25)
- `VerifiedToolMetricsTests.test_empty_baseline` (27-30)
- `VerifiedToolMetricsTests.test_reproducible_prompt_digests` (32-38)
- `VerifiedToolMetricsTests.test_missing_tokenizer_rejected` (40-47)

**Top dependencies:** `unittest`, `verified_tool_metrics`

### `test_verified_tool_runtime.py` — 899 lines

Offline regression coverage for the verified tool runtime.

**Key symbols:**
- `class VerifiedToolRuntimeTests` (22-896)
- `VerifiedToolRuntimeTests.setUp` (24-78)
- `VerifiedToolRuntimeTests.reopen` (80-84)
- `VerifiedToolRuntimeTests.register` (86-91)
- `VerifiedToolRuntimeTests.run_increment` (93-98)
- `VerifiedToolRuntimeTests.record_path` (100-101)
- `VerifiedToolRuntimeTests.read_envelope` (103-106)
- `VerifiedToolRuntimeTests.write_envelope` (108-112)
- `VerifiedToolRuntimeTests.resign` (114-129)
- `VerifiedToolRuntimeTests.test_initial_creation_generates_exactly_32_random_bytes` (131-153)

**Top dependencies:** `base64`, `hashlib`, `hmac`, `json`, `os`, `pathlib`, `quarantined_tool_builder`, `stat` (+6 more)

### `test_verified_tool_service.py` — 626 lines

Offline regression coverage for restricted verified capabilities.

**Key symbols:**
- `class VerifiedToolServiceTests` (22-622)
- `VerifiedToolServiceTests.setUp` (24-40)
- `VerifiedToolServiceTests.reopen` (42-47)
- `VerifiedToolServiceTests.prepare` (49-75)
- `VerifiedToolServiceTests.register` (77-82)
- `VerifiedToolServiceTests.record_path` (84-85)
- `VerifiedToolServiceTests.test_registration_and_restricted_execution` (87-98)
- `VerifiedToolServiceTests.test_resume_delivery_id_is_stable_across_reopened_services` (100-138)
- `VerifiedToolServiceTests.test_restart_preserves_capability` (140-146)
- `VerifiedToolServiceTests.test_default_context_remains_empty` (148-153)

**Top dependencies:** `base64`, `hashlib`, `json`, `pathlib`, `quarantined_tool_builder`, `tempfile`, `unittest`, `unittest.mock` (+1 more)

### `tool_registry.py` — 2579 lines

Auto-Loaded Tool Registry, Permission Broker, and Safe Executor for Fairybread.

**Key symbols:**
- `_now_iso` (96-97)
- `_data_root` (100-108)
- `sha256_file` (111-116)
- `_normalize_win_path_str` (119-124)
- `is_forbidden_m_drive` (127-137)
- `validate_safe_path` (140-173) — Resolve symlinks/junctions and enforce M: prohibition, E: write block, and allowed roots.
- `_find_binary` (176-184)
- `detect_git_exe` (187-188)
- `detect_browser_exe` (191-199)
- `detect_node_exe` (202-203)

**Top dependencies:** `__future__`, `ast`, `base64`, `builtin_playbooks`, `dataclasses`, `datetime`, `email_service`, `external_tool_discovery` (+32 more)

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

### `verified_tool_metrics.py` — 39 lines

Measure actual prompt token counts without character-based estimates.

**Key symbols:**
- `measure_prompt_savings` (5-39) — Compare two complete rendered prompts with the same tokenizer.

**Top dependencies:** `hashlib`

### `verified_tool_runtime.py` — 412 lines

Trusted application runtime for restricted verified capabilities.

**Key symbols:**
- `_prepare_directory` (25-51)
- `_windows_program` (53-69)
- `_windows_user_sid` (71-100)
- `_restrict_windows_file` (102-129)
- `_check_key_file` (131-152)
- `_read_key` (154-185)
- `_has_records` (187-194)
- `_publish_key` (196-256)
- `_load_or_create_key` (258-271)
- `_deny` (273-274)

**Top dependencies:** `csv`, `os`, `palace_config`, `pathlib`, `re`, `secrets`, `stat`, `subprocess` (+2 more)

### `verified_tool_service.py` — 539 lines

Persistent restricted capabilities for verified quarantined tools.

**Key symbols:**
- `class VerifiedToolError` (35-36) — A restricted capability failed integrity or lifecycle checks.
- `class VerifiedToolPermissionError` (38-39) — The trusted permission broker denied an operation.
- `_canonical` (41-48)
- `_unique_object` (50-56)
- `_identifier` (58-61)
- `_assignment` (63-71)
- `class VerifiedToolService` (73-539) — A deny-by-default store for restricted expression capabilities.
- `VerifiedToolService.__init__` (85-102)
- `VerifiedToolService._allow` (104-110)
- `VerifiedToolService._path` (112-113)

**Top dependencies:** `base64`, `hashlib`, `hmac`, `json`, `os`, `pathlib`, `quarantined_tool_builder`, `quarantined_tool_isolation` (+3 more)

### `voice_companion.py` — 4780 lines

Conversational Front-Desk Voice Companion for Fairybread.

**Key symbols:**
- `_get_cached_openai_client` (40-61)
- `_get_cached_gemini_client` (64-74)
- `_extract_module_symbol_outline` (99-109) — Extract a compact outline of top-level classes and functions with line numbers from a Python module.
- `_extract_significant_code_bodies` (112-121) — Return actual implementation lines (skipping top import boilerplate) so AIs see real code, never just headers.
- `_get_cached_source_index` (124-171) — Return cached (file_lines_cache, outline_rows, manifest) keyed by directory path and per-file (name, mtime_ns, size) fingerprint.
- `build_voice_code_context` (174-397) — Fast local Python source lookup for Voice Mode when `{ } Code` is toggled ON.
- `parse_set_model_tier_tags` (418-471) — Extract and strip `[SET_MODEL_TIER tier="light|intermediate|heavy|auto" provider="..." model="..."]` tags.
- `parse_voice_sensitivity_and_noise_tags` (474-566) — Extract and strip `[SET_VOICE_SENSITIVITY ...]`, `[ADD_IGNORED_NOISE ...]`,
- `_parse_voice_sound_attrs` (595-698) — Normalize speed/style/tone/volume/voice/personality attributes into voice_settings updates + style rules.
- `parse_set_voice_sound_tags` (701-725) — Extract and strip `[SET_VOICE_SOUND ...]` tags so the AI can live-adjust speed, style, tone, volume, and voice.

**Top dependencies:** `__future__`, `anthropic`, `cerebras.cloud.sdk`, `cohere`, `companion_actions`, `cost_service`, `credential_store`, `dataclasses` (+20 more)

### `voice_service.py` — 8054 lines

Live Voice Mode, Microphone Dictation (QAudioSource PCM), Streaming Human Neural TTS & Transcriber for Fairybread.

**Key symbols:**
- `get_provider_native_persona_label` (668-682) — Return a clean provider-native default persona label instead of forcing one company's label on all AIs.
- `format_quoted_phrase_list` (697-709) — Format a sequence of words/phrases as double-quoted strings: '"cough", "clears throat", "submit query"'.
- `parse_quoted_phrase_list` (712-745) — Parse double-quoted items ('"cough", "clears throat"') and any unquoted comma/newline-separated items.
- `_compute_pcm_rms_and_bands` (850-896) — Compute smoothed RMS energy (0..1) and 16 logarithmic FFT frequency bands (0..1) from mono int16 PCM.
- `record_tts_pcm_telemetry` (899-928) — Slice played 16-bit mono PCM into ~21ms frames aligned to speaker hardware playback time.
- `clear_tts_audio_telemetry` (931-934) — Clear queued TTS FFT telemetry frames (e.g., on stop or barge-in).
- `get_tts_audio_telemetry` (937-967) — Return latest playback-aligned FFT spectrum and RMS amplitude for voice avatar animation.
- `get_last_tts_status` (970-973) — Return a snapshot of the most recently active TTS engine/voice and any failure reason.
- `_log_voice_diagnostic` (976-988) — Append a timestamped diagnostic note for audio/TTS debugging (size-capped at ~64 KB).
- `set_live_volume` (991-1000) — Update active playback volume in memory immediately without restarting TTS or touching Windows Mixer.

**Top dependencies:** `PySide6.QtCore`, `PySide6.QtMultimedia`, `__future__`, `array`, `asyncio`, `base64`, `catalog_sync`, `collections` (+31 more)

### `voice_visualizer.py` — 4808 lines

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

**Top dependencies:** `PyQt6.QtWidgets`, `PySide6.QtCore`, `PySide6.QtGui`, `PySide6.QtWidgets`, `__future__`, `ctypes`, `json`, `math` (+10 more)

### `waiting_jobs.py` — 969 lines

Provider failure handling and a persistent, thread-safe Waiting Jobs ledger.

**Key symbols:**
- `_path_or_fallback` (21-30)
- `_resolve_runtime_paths` (33-57)
- `_now_iso` (68-69)
- `_provider_key` (72-73)
- `get_provider_billing_url` (95-99) — Return the provider's official billing/recharge URL, or an empty string if unknown/local.
- `classify_provider_error` (106-188) — Return a stable failure category and basic retry guidance.
- `_failsafe_duration` (200-205)
- `register_failsafe_listener` (207-215) — Register a callable that accepts one event dictionary.
- `unregister_failsafe_listener` (217-223)
- `_notify_failsafe_listeners` (225-231) — Call each listener once, outside the registry lock, with its own copy.

**Top dependencies:** `__future__`, `datetime`, `difflib`, `hashlib`, `inspect`, `json`, `math`, `memory_service` (+10 more)

### `workspace_tools.py` — 647 lines

Antigravity-style Workspace File & Command Tools for Fairybread.

**Key symbols:**
- `_workspace_markdown_spans` (46-113) — Return protected Markdown code spans without modifying action payloads.
- `class _UnquotedWorkspaceActionPattern` (116-152) — Filter action iteration by opening-tag position, retaining original matches.
- `_UnquotedWorkspaceActionPattern.__init__` (119-120)
- `_UnquotedWorkspaceActionPattern.__getattr__` (122-123)
- `_UnquotedWorkspaceActionPattern.finditer` (125-152)
- `_parse_attrs` (160-164)
- `_is_placeholder_path` (167-175)
- `_resolve_target_path` (178-188)
- `_resolve_workspace_map_root` (191-225) — Resolve the best workspace root directory for a given target path.
- `_refresh_workspace_map_safe` (228-282) — Rebuild ARCHITECTURE_MAP.md for the target's workspace if path policy allows writing it.

**Top dependencies:** `__future__`, `access_policy`, `atlas_service`, `os`, `palace_config`, `pathlib`, `re`, `subprocess` (+2 more)

### `xai_realtime_voice.py` — 2134 lines

Direct 1-Step xAI Grok Realtime Voice Session + Native C++ WASAPI AEC Bridge for Fairybread.

**Key symbols:**
- `compute_xai_vad_threshold` (70-73) — Map Fairybread's 0..100 interruption_sensitivity slider to xAI server_vad threshold.
- `is_spoken_stop_command` (76-97) — Return True when a short user utterance is a direct command to stop speaking immediately.
- `resolve_xai_voice_name` (100-102)
- `_level_to_bars` (105-114)
- `class NativeWasapiAecWrapper` (117-231) — Thin ctypes wrapper around fairybread_audio_aec.dll (Windows WASAPI Communications + Loopback AEC).
- `NativeWasapiAecWrapper._load_dll` (124-165)
- `NativeWasapiAecWrapper.__init__` (167-172)
- `NativeWasapiAecWrapper.available` (175-176)
- `NativeWasapiAecWrapper.start` (178-185)
- `NativeWasapiAecWrapper.read_pcm24k_bytes` (187-194)

**Top dependencies:** `PySide6.QtCore`, `__future__`, `access_policy`, `asyncio`, `atlas_service`, `base64`, `bootstrap`, `collections` (+20 more)
