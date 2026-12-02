# Fairybread Autonomous Self-Diagnosis, Autopatch, Distro Build & Website Update Manual

This runbook documents the exact tools and commands for Fairybread Council AIs (and the operator) to:
1. Scan Fairybread's own source code for faults and cross-verify them across multiple AIs.
2. Apply verified fixes cleanly via `[IDLE_PATCH]`.
3. Promote staged fixes into the master repository (`E:\Visual_studio\Palace`).
4. Rebuild the 64-bit Windows Setup `.exe` & `.msix` distributions and update the website (`https://fairybread.me` / `docs/`).

---

## 1. Searching Fairybread for Faults (Read-Only Mirror & Shared Evidence Locker)

- **Source Mirror Location:** `C:\Palace_Idle_Sandbox\source_mirror` (automatically synced with `E:\Visual_studio\Palace` and `C:\Palace_Live`).
- **On-Demand Read Tools (Emit anywhere in Round 1 or Round 2):**
  - `[TOOL: list_source_files]` — List all Python modules and verify live version sync.
  - `[TOOL: list_symbols file="palace_gui.py" query="optional_filter"]` — List classes and methods with exact `start..end` line numbers.
  - `[TOOL: read_symbol file="palace_gui.py" query="_relayout_composer_toolbar"]` — Read the **complete** function/method by name (includes numbered lines + a clean verbatim block ready for `<<<TARGET`).
  - `[TOOL: search_source_code query="search_term"]` — Search across all `.py` files (returns 44-line verbatim windows around matches).
  - `[TOOL: read_source_file file="orchestrator.py" start=2500 end=2650]` — Read up to 450 lines per call on demand.
  - `[TOOL: inspect_palace_ui]` — Run a live `PalaceWindow` offscreen geometry & UI clipping audit.
  - `[TOOL: sync_release query="next"]` (or `[TOOL: sync_release query="0.95j"]` / `[TOOL: sync_codebase]`) — Promote validated Live/Sandbox patches into Master (`E:\Visual_studio\Palace`), bump `FAIRYBREAD_VERSION` across `palace_config.py`, `fairybread_setup.iss`, `README.md`, `USER_GUIDE.md`, and the website (`docs/index.html` & `docs/app.js`), and synchronize all 4 local copies (`E:\Visual_studio\Palace`, `C:\Palace_Live`, `C:\Palace_Idle_Sandbox\source_mirror`, `C:\Palace_Idle_Sandbox\staging`).
- **Shared Evidence Locker:** Every `[TOOL: ...]` read executed in Round 1 is automatically placed into the `=== SHARED VERIFIED SOURCE CODE EVIDENCE LOCKER ===` in Round 2 and Final Synthesis so at least two AIs can independently verify the exact same code lines before reporting or patching a bug.

---

## 2. Applying Bug Fixes (`/autopatch` & `[IDLE_PATCH]`)

1. Always read the exact target function or line range first using `[TOOL: read_symbol ...]` or `[TOOL: read_source_file ...]`.
2. Emit an executable `[IDLE_PATCH]` block targeting one of the allowlisted files (`palace_gui.py`, `palace_theme.py`, `palace_config.py`, `orchestrator.py`, `synthesizer.py`, `idle_service.py`, `session_store.py`, `context_service.py`, `attachment_service.py`, `memory_service.py`, `search_service.py`, `dispatcher.py`, `voice_service.py`, `voice_companion.py`, `voice_visualizer.py`, `service_connectors.py`, `email_service.py`, `cost_service.py`, `setup_wizard.py`, `provider_loader.py`, `openai_provider.py`, `gemini_provider.py`, `mistral_provider.py`, `cohere_provider.py`, `cerebras_provider.py`, `local_cli_provider.py`):

```text
[IDLE_PATCH file="palace_gui.py" summary="Short description of fix"]
<<<TARGET
exact existing lines from file (NO line numbers!)
===REPLACE
new replacement lines
>>>
[/IDLE_PATCH]
```

3. Fairybread's Ouroboros engine automatically:
   - Compiles and AST-checks the patched file (rolling back atomically if any syntax or undefined-helper error is detected).
   - Stages the patch in `C:\Palace_Idle_Sandbox\staging\<file>.py`, updates `C:\Palace_Idle_Sandbox\source_mirror\<file>.py` and `C:\Palace_Live\<file>.py`, and logs a notification in **Agent Mail**.

---

## 3. Promoting Staged Fixes to Master (`E:\Visual_studio\Palace`)

From `E:\Visual_studio\Palace`:

```powershell
# 1. Inspect the unified diff between sandbox staging and E:\Visual_studio\Palace
python palace_promote.py --diff

# 2. Promote validated files to E:\Visual_studio\Palace (creates automatic timestamped backup in E:\Visual_studio\Palace_Backups)
python palace_promote.py --promote
```

---

## 4. Updating Local Distributions (`Setup.exe` & `.msix`), Website (`docs/`), and GitHub

All version bumps, installer builds, SHA-256 verification page updates, and website updates are handled by **`palace_release_sync.py`** in `E:\Visual_studio\Palace`:

```powershell
# Full Release (Bumps version, syncs all 4 local folders, builds Public & Developer Setup.exe + .msix in dist\, updates docs/index.html + docs/app.js + docs/verify.html, commits/pushes to GitHub, and publishes GitHub Release):
python E:\Visual_studio\Palace\palace_release_sync.py --version 0.95i --build-installers --publish-github-release --notes "Summary of fixes"
```

### What `palace_release_sync.py` Updates Automatically:
1. **Version References:**
   - `palace_config.py` (`FAIRYBREAD_VERSION = "<VER>"`)
   - `fairybread_setup.iss` (`AppDispVer`, `AppWinVer`, `OutputExeBase`)
   - `README.md` & `USER_GUIDE.md`
   - `test_palace_gui.py` & `test_pipeline_and_autopatch.py`
2. **Website (`https://fairybread.me` / `E:\Visual_studio\Palace\docs\`):**
   - `docs/index.html` (all download links, button labels, version badges, and `?v=` cache-busters)
   - `docs/app.js` (`currentSiteVersion = 'v<VER>'`)
   - `docs/verify.html` (copied from `dist/verify.html` with fresh SHA-256 hashes and Ed25519 signature)
3. **All Local Directories Synchronized:**
   - `E:\Visual_studio\Palace` (Master Repository)
   - `C:\Palace_Live` (Live Runtime Mirror)
   - `C:\Palace_Idle_Sandbox\source_mirror` (Read-Only Agent Inspection Mirror)
   - `C:\Palace_Idle_Sandbox\staging` (Agent Staging Sandbox)
4. **Local Distributions Built in `E:\Visual_studio\Palace\dist\`:**
   - `Fairybread_v<VER>_Win_x64_Setup.exe` (Public 64-bit Windows Installer)
   - `Fairybread_Developer_v<VER>_Win_x64_Setup.exe` (Developer Edition 64-bit Windows Installer)
   - `Fairybread_v<VER>_Win_x64_StoreUpload.msix` (Microsoft Store MSIX Package)
   - `SHA256SUMS.txt` & `SHA256SUMS.txt.sig`
