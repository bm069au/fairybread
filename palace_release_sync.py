r"""Fairybread End-of-Day & Major Update Master Release Sync Pipeline (`palace_release_sync.py`).

One command to ensure we NEVER miss a local folder, website file, installer binary, or GitHub Release:
  python palace_release_sync.py [--version 0.95h] [--build-installers] [--publish-github-release] [--notes "Summary"]

What this script does automatically in sequence:
1. Reads or bumps `FAIRYBREAD_VERSION` in `palace_config.py` (and computes the 4-part Windows version `0.95.8.0`).
2. Updates all version references across:
   - `palace_config.py` (`FAIRYBREAD_VERSION`)
   - `fairybread_setup.iss` (`AppDispVer`, `AppWinVer`, `OutputExeBase`)
   - `README.md` & `USER_GUIDE.md`
   - `docs/index.html` (all download button hrefs, labels, version badges, and cache-busting `?v=` query strings)
   - `docs/app.js` (`currentSiteVersion = 'v...'`)
   - `test_palace_gui.py` & `test_pipeline_and_autopatch.py` version assertions
3. Compiles (`py_compile`) every `.py` module and syncs all source files + `assets/avatars/` + `theme_assets/` identically across:
   - Master Repository: `E:\Visual_studio\Palace`
   - Live Runtime: `C:\Palace_Live`
   - Agent Sandbox Source Mirror: `C:\Palace_Idle_Sandbox\source_mirror`
   - Agent Sandbox Staging: `C:\Palace_Idle_Sandbox\staging`
4. When `--build-installers` is passed:
   - Runs `build_release.py` to compile the 64-bit Windows Setup `.exe` (Public & Developer) and `.msix`, plus `SHA256SUMS.txt`, `SHA256SUMS.txt.sig`, and `dist/verify.html`.
   - Copies the freshly generated `dist/verify.html` to `docs/verify.html` so `https://fairybread.me/verify.html` always has the exact SHA-256 hashes of the new installers.
5. Commits and pushes all updated source, docs, and website files (`docs/*`) to `origin/main` on GitHub.
6. When `--publish-github-release` is passed:
   - Publishes or updates the official GitHub Release tag (`v<VERSION>`) on `bm069au/fairybread` via `gh release create` with the built `.exe` / `.msix` / `SHA256SUMS` assets attached so the website's `releases/latest/download/...` link works immediately.
"""
from __future__ import annotations

import argparse
import hashlib
import py_compile
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"E:\Visual_studio\Palace")
LIVE_DIR = Path(r"C:\Palace_Live")
SANDBOX_ROOT = Path(r"C:\Palace_Idle_Sandbox")
MIRROR_DIR = SANDBOX_ROOT / "source_mirror"
STAGING_DIR = SANDBOX_ROOT / "staging"
LKG_DIR = SANDBOX_ROOT / "last_known_good"

EXCLUDED_FILES = {
    "key.txt",
    "capture.txt",
    "palace_config.json",
    "credentials.json",
    "ask_gpt_WORKING_BACKUP.py",
    "owner_keygen.py",
}


_VER_RE = r"\d+\.\d+(?:\.\d+)?(?:\.?[a-z])?"


def version_to_windows_4part(version_str: str) -> str:
    clean = str(version_str or "").strip().lstrip("vV")
    m = re.match(r"^(\d+)\.(\d+)(?:\.(\d+))?\.?([a-z])?$", clean, re.IGNORECASE)
    if not m:
        return "0.95.0.0"
    major = int(m.group(1))
    minor = int(m.group(2))
    patch_raw = m.group(3)
    letter = (m.group(4) or "").lower()
    letter_num = (ord(letter) - ord("a") + 1) if letter else 0
    if patch_raw is None:
        return f"{major}.{minor}.{letter_num}.0"
    return f"{major}.{minor}.{int(patch_raw)}.{letter_num}"


def get_current_version() -> str:
    cfg_txt = (ROOT / "palace_config.py").read_text(encoding="utf-8")
    m = re.search(r'FAIRYBREAD_VERSION\s*=\s*"([^"]+)"', cfg_txt)
    if not m:
        raise RuntimeError("Could not find FAIRYBREAD_VERSION in palace_config.py")
    return m.group(1).strip()


def _compute_live_codebase_stats() -> tuple[int, int]:
    """Return `(total_source_lines, py_module_count)` across live Fairybread source files."""
    skip_dirs = {".git", ".venv", "venv", ".build_venv", "__pycache__", "build", "dist", ".vs", ".idea", ".fairybread"}
    total_lines = 0
    py_modules = 0
    for p in ROOT.rglob("*"):
        if not p.is_file() or any(part in skip_dirs for part in p.parts):
            continue
        ext = p.suffix.lower()
        if ext in {".py", ".cpp", ".h", ".iss", ".html", ".css", ".js"}:
            try:
                total_lines += len(p.read_text(encoding="utf-8", errors="ignore").splitlines())
            except OSError:
                pass
            if ext == ".py" and not p.name.startswith("test_"):
                py_modules += 1
    return total_lines, py_modules


def update_all_version_references(ver: str) -> str:
    ver = ver.strip().lstrip("vV")
    win_ver = version_to_windows_4part(ver)
    print(f"[1/6] Synchronizing version references to v{ver} ({win_ver})...")

    # 1. palace_config.py
    p_cfg = ROOT / "palace_config.py"
    txt = p_cfg.read_text(encoding="utf-8")
    txt = re.sub(r'FAIRYBREAD_VERSION\s*=\s*"[^"]+"', f'FAIRYBREAD_VERSION = "{ver}"', txt)
    p_cfg.write_text(txt, encoding="utf-8")

    # 2. fairybread_setup.iss
    p_iss = ROOT / "fairybread_setup.iss"
    if p_iss.is_file():
        iss = p_iss.read_text(encoding="utf-8")
        iss = re.sub(r'#define AppDispVer\s+"[^"]+"', f'#define AppDispVer "{ver}"', iss)
        iss = re.sub(r'#define AppWinVer\s+"[^"]+"', f'#define AppWinVer "{win_ver}"', iss)
        iss = re.sub(
            r'#define OutputExeBase\s+"Fairybread_v[^"]+_Win_x64_Setup"',
            f'#define OutputExeBase "Fairybread_v{ver}_Win_x64_Setup"',
            iss,
        )
        p_iss.write_text(iss, encoding="utf-8")

    # 3. README.md & USER_GUIDE.md
    p_readme = ROOT / "README.md"
    if p_readme.is_file():
        rm = p_readme.read_text(encoding="utf-8")
        rm = re.sub(rf"# Fairybread v{_VER_RE} —", f"# Fairybread v{ver} —", rm)
        rm = re.sub(rf"Latest — v{_VER_RE}", f"Latest — v{ver}", rm)
        rm = re.sub(rf"Fairybread_v{_VER_RE}_Win_x64_Setup\.exe", f"Fairybread_v{ver}_Win_x64_Setup.exe", rm)
        rm = re.sub(rf"## Key Technical Highlights \(`v{_VER_RE}`\)", f"## Key Technical Highlights (`v{ver}`)", rm)
        rm = re.sub(rf"## What's New & Technical Highlights \(`v{_VER_RE}`", f"## What's New & Technical Highlights (`v{ver}`", rm)
        p_readme.write_text(rm, encoding="utf-8")

    p_ug = ROOT / "USER_GUIDE.md"
    if p_ug.is_file():
        ug = p_ug.read_text(encoding="utf-8")
        ug = re.sub(
            rf"# Fairybread \((?:Beta )?v{_VER_RE}\) — User Guide & Setup Handbook",
            f"# Fairybread (v{ver}) — User Guide & Setup Handbook",
            ug,
        )
        p_ug.write_text(ug, encoding="utf-8")

    # 4. Website: docs/app.js (update FIRST so SHA-256 hash matches committed bytes), docs/index.html, docs/features.html, catalog_feed_template.json & docs/feed/catalog.json
    p_js = ROOT / "docs" / "app.js"
    if p_js.is_file():
        js = p_js.read_text(encoding="utf-8")
        js = re.sub(rf"const currentSiteVersion = 'v{_VER_RE}';", f"const currentSiteVersion = 'v{ver}';", js)
        p_js.write_text(js, encoding="utf-8")

    p_css = ROOT / "docs" / "styles.css"
    css_sha8 = hashlib.sha256(p_css.read_bytes()).hexdigest()[:8] if p_css.is_file() else ""
    js_sha8 = hashlib.sha256(p_js.read_bytes()).hexdigest()[:8] if p_js.is_file() else ""

    p_idx = ROOT / "docs" / "index.html"
    if p_idx.is_file():
        idx = p_idx.read_text(encoding="utf-8")
        css_q = f"styles.css?v={ver}-{css_sha8}" if css_sha8 else f"styles.css?v={ver}"
        js_q = f"app.js?v={ver}-{js_sha8}" if js_sha8 else f"app.js?v={ver}"
        idx = re.sub(r'styles\.css(?:\?v=[^"\'>\s]+)?', css_q, idx)
        idx = re.sub(r'app\.js(?:\?v=[^"\'>\s]+)?', js_q, idx)
        idx = re.sub(rf'"softwareVersion"\s*:\s*"{_VER_RE}"', f'"softwareVersion": "{ver}"', idx)
        idx = re.sub(
            rf'(<span class="brand-tag dynamic-version-tag">)v{_VER_RE}(</span>)',
            rf"\g<1>v{ver}\2",
            idx,
        )
        idx = re.sub(
            rf'(<span class="dynamic-version-text">)v{_VER_RE}(</span>)',
            rf"\g<1>v{ver}\2",
            idx,
        )
        idx = re.sub(
            rf"Fairybread_v{_VER_RE}_Win_x64_Setup\.exe",
            f"Fairybread_v{ver}_Win_x64_Setup.exe",
            idx,
        )
        idx = re.sub(rf"⬇ Download v{_VER_RE} \(Win_x64\)", f"⬇ Download v{ver} (Win_x64)", idx)
        idx = re.sub(rf"⬇ Download Fairybread v{_VER_RE}", f"⬇ Download Fairybread v{ver}", idx)
        idx = re.sub(rf"⬇ Download v{_VER_RE} \(14-Day Trial\)", f"⬇ Download v{ver} (14-Day Trial)", idx)
        idx = re.sub(rf"Download v{_VER_RE} \(14-Day Trial\)", f"Download v{ver} (14-Day Trial)", idx)
        idx = re.sub(rf"Download v{_VER_RE} ↓", f"Download v{ver} ↓", idx)
        idx = re.sub(rf"Fairybread v{_VER_RE} Official Release", f"Fairybread v{ver} Official Release", idx)
        idx = re.sub(rf"Everything built into Fairybread v{_VER_RE}", f"Everything built into Fairybread v{ver}", idx)
        idx = re.sub(rf"Windows 10/11 Native \(v{_VER_RE}\)", f"Windows 10/11 Native (v{ver})", idx)
        idx = re.sub(rf"Fairybread v{_VER_RE} architecture highlights", f"Fairybread v{ver} architecture highlights", idx)
        tot_lines, _ = _compute_live_codebase_stats()
        if tot_lines >= 100_000:
            floored_k = (tot_lines // 1000) * 1000
            idx = re.sub(
                r"\b\d{3},\d{3}\+\s+Lines Native Python \+ C\+\+ AEC",
                f"{floored_k:,}+ Lines Native Python + C++ AEC",
                idx,
            )
            idx = re.sub(
                r'(<div class="fb-arch-item"><strong>)[\d,]+(</strong><span>Indexed Source Lines</span></div>)',
                rf"\g<1>{tot_lines:,}\2",
                idx,
            )
        p_idx.write_text(idx, encoding="utf-8")

    p_feat = ROOT / "docs" / "features.html"
    if p_feat.is_file():
        ft = p_feat.read_text(encoding="utf-8")
        css_q = f"styles.css?v={ver}-{css_sha8}" if css_sha8 else f"styles.css?v={ver}"
        ft = re.sub(r'styles\.css(?:\?v=[^"\'>\s]+)?', css_q, ft)
        ft = re.sub(rf"Fairybread v{_VER_RE}", f"Fairybread v{ver}", ft)
        ft = re.sub(rf"View Complete v{_VER_RE} Feature List", f"View Complete v{ver} Feature List", ft)
        p_feat.write_text(ft, encoding="utf-8")

    # Auto-stamp today's ISO date on / and /verify.html in docs/sitemap.xml so Googlebot recrawls immediately
    p_smap = ROOT / "docs" / "sitemap.xml"
    if p_smap.is_file():
        today_iso = datetime.now().strftime("%Y-%m-%d")
        sm = p_smap.read_text(encoding="utf-8")
        sm = re.sub(
            r'(<loc>https://fairybread\.me/(?:verify\.html)?</loc>\s*<lastmod>)\d{4}-\d{2}-\d{2}(</lastmod>)',
            rf"\g<1>{today_iso}\2",
            sm,
        )
        p_smap.write_text(sm, encoding="utf-8")

    # Normalize catalog feed's latest_app_version to dotless letter suffix ('1.0.0.a' -> '1.0.0a')
    # so older clients (v0.96..v1.0) whose _VERSION_RE lacked '\.?' before '[a-z]*' always detect updates.
    feed_compat_ver = re.sub(r"\.([a-zA-Z]+)$", r"\1", ver)
    for cat_p in (ROOT / "catalog_feed_template.json", ROOT / "docs" / "feed" / "catalog.json"):
        if cat_p.is_file():
            cat_txt = cat_p.read_text(encoding="utf-8")
            cat_txt = re.sub(rf'"latest_app_version"\s*:\s*"{_VER_RE}"', f'"latest_app_version": "{feed_compat_ver}"', cat_txt)
            cat_txt = re.sub(
                rf'releases/download/v{_VER_RE}/Fairybread_v{_VER_RE}_Win_x64_Setup\.exe',
                f'releases/download/v{ver}/Fairybread_v{ver}_Win_x64_Setup.exe',
                cat_txt,
            )
            cat_p.write_text(cat_txt, encoding="utf-8")

    # 5. Test assertions
    p_tg = ROOT / "test_palace_gui.py"
    if p_tg.is_file():
        tg = p_tg.read_text(encoding="utf-8")
        tg = re.sub(rf"self\.assertEqual\(FAIRYBREAD_VERSION,\s*'{_VER_RE}'\)", f"self.assertEqual(FAIRYBREAD_VERSION, '{ver}')", tg)
        p_tg.write_text(tg, encoding="utf-8")

    p_tp = ROOT / "test_pipeline_and_autopatch.py"
    if p_tp.is_file():
        tp = p_tp.read_text(encoding="utf-8")
        tp = re.sub(
            r'self\.assertEqual\(FAIRYBREAD_WINDOWS_VERSION,\s*"\d+\.\d+\.\d+\.\d+"\)',
            f'self.assertEqual(FAIRYBREAD_WINDOWS_VERSION, "{win_ver}")',
            tp,
        )
        tp = re.sub(rf'self\.assertIn\(\'AppDispVer "{_VER_RE}"\', iss\)', f'self.assertIn(\'AppDispVer "{ver}"\', iss)', tp)
        tp = re.sub(r'self\.assertIn\(\'AppWinVer "\d+\.\d+\.\d+\.\d+"\'', f'self.assertIn(\'AppWinVer "{win_ver}"\'', tp)
        p_tp.write_text(tp, encoding="utf-8")

    return win_ver


def sync_local_directories() -> None:
    print("[2/6] Compiling & syncing Master (E:), Live (C:\\Palace_Live), and Sandbox (C:\\Palace_Idle_Sandbox)...")
    for src_f in sorted(ROOT.glob("*")):
        if not src_f.is_file() or src_f.name in EXCLUDED_FILES:
            continue
        if src_f.suffix == ".py":
            compile(src_f.read_text(encoding="utf-8", errors="replace"), str(src_f), "exec")
        if src_f.suffix in (".py", ".md", ".iss", ".txt", ".ico", ".png", ".json", ".dll"):
            for dst_root in (LIVE_DIR, MIRROR_DIR, STAGING_DIR, LKG_DIR):
                if dst_root.exists():
                    shutil.copy2(src_f, dst_root / src_f.name)

    for subdir in ("streaming", "audio_aec_native", "assets/avatars", "theme_assets", "docs"):
        s_sub = ROOT / subdir
        if s_sub.is_dir():
            dst_roots = (LIVE_DIR, MIRROR_DIR, STAGING_DIR, LKG_DIR) if subdir in ("streaming", "audio_aec_native") else (LIVE_DIR, MIRROR_DIR, STAGING_DIR)
            for dst_root in dst_roots:
                if dst_root.exists():
                    for f in s_sub.rglob("*"):
                        if not f.is_file() or "__pycache__" in f.parts or ".fairybread" in f.parts or f.suffix in (".pyc", ".obj", ".exp", ".lib", ".pdb"):
                            continue
                        if f.suffix == ".py":
                            compile(f.read_text(encoding="utf-8", errors="replace"), str(f), "exec")
                        rel = f.relative_to(s_sub)
                        out_fp = dst_root / subdir / rel
                        out_fp.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(f, out_fp)

    # Clear stale crash_report.json / post_reboot_task.json / reboot_handoff.json so a verified master sync
    # never triggers a false post-mortem banner on the next PalaceWindow launch.
    for stale_file in (
        SANDBOX_ROOT / "crash_report.json",
        SANDBOX_ROOT / "post_reboot_task.json",
        SANDBOX_ROOT / "reboot_handoff.json",
    ):
        if stale_file.is_file():
            try:
                stale_file.unlink()
            except OSError:
                pass
    print("  ✓ All local directories (Master, Live, Mirror, Staging, LastKnownGood) are 100% synchronized.")


def build_installers_and_sync_verify_html() -> list[Path]:
    print("[3/6] Building 64-bit Windows Setup.exe & .msix packages via build_release.py...")
    subprocess.run([sys.executable, str(ROOT / "build_release.py")], cwd=str(ROOT), check=True)
    dist_verify = ROOT / "dist" / "verify.html"
    docs_verify = ROOT / "docs" / "verify.html"
    if dist_verify.is_file():
        shutil.copy2(dist_verify, docs_verify)
        print("  ✓ Copied dist/verify.html -> docs/verify.html.")
    ver = get_current_version()
    dist_dir = ROOT / "dist"
    setup_exe = dist_dir / f"Fairybread_v{ver}_Win_x64_Setup.exe"
    if setup_exe.is_file():
        sha256_hex = hashlib.sha256(setup_exe.read_bytes()).hexdigest()
        now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for cat_p in (ROOT / "catalog_feed_template.json", ROOT / "docs" / "feed" / "catalog.json"):
            if cat_p.is_file():
                cat_txt = cat_p.read_text(encoding="utf-8")
                cat_txt = re.sub(r'"installer_sha256"\s*:\s*"[^"]*"', f'"installer_sha256": "{sha256_hex}"', cat_txt)
                cat_txt = re.sub(r'"updated_at"\s*:\s*"[^"]*"', f'"updated_at": "{now_iso}"', cat_txt)
                cat_p.write_text(cat_txt, encoding="utf-8")
        print(f"  ✓ Updated installer_sha256 ({sha256_hex[:12]}…) in catalog feed JSONs.")
    expected = [
        setup_exe,
        dist_dir / f"Fairybread_Developer_v{ver}_Win_x64_Setup.exe",
        dist_dir / f"Fairybread_v{ver}_Win_x64_StoreUpload.msix",
        dist_dir / "SHA256SUMS.txt",
        dist_dir / "SHA256SUMS.txt.sig",
        dist_dir / "verify.html",
    ]
    return [p for p in expected if p.is_file()]


def commit_and_push_git(ver: str, notes: str) -> None:
    print("[4/6] Staging, committing, and pushing source + website (docs/) to GitHub...")
    subprocess.run(["git", "add", "-u"], cwd=str(ROOT), check=True)
    root_py_files = [
        p.name
        for p in sorted(ROOT.glob("*.py"))
        if p.is_file() and p.name not in EXCLUDED_FILES
    ]
    extra_paths = [
        "streaming/",
        "audio_aec_native/fairybread_audio_aec.cpp",
        "fairybread_audio_aec.dll",
        "docs/",
        ":(exclude)docs/.fairybread",
        ":(exclude)docs/ARCHITECTURE_MAP.md",
        "assets/avatars/",
        "theme_assets/",
        "fairybread_setup.iss",
        "CHANGELOG.md",
        "README.md",
        "USER_GUIDE.md",
        "catalog_feed_template.json",
    ]
    if (ROOT / "ARCHITECTURE_MAP.md").is_file():
        extra_paths.append("ARCHITECTURE_MAP.md")
    subprocess.run(
        ["git", "add", "--", *root_py_files, *extra_paths],
        cwd=str(ROOT),
        check=True,
    )
    msg = notes.strip() or f"Release v{ver}: Sync codebase, website (docs/), and installer metadata"
    res = subprocess.run(["git", "commit", "-m", msg], cwd=str(ROOT), capture_output=True, text=True)
    if res.stdout:
        print(res.stdout.strip())
    subprocess.run(["git", "push", "origin", "main"], cwd=str(ROOT), check=True)
    print("  ✓ Pushed to origin/main.")


def publish_github_release(ver: str, assets: list[Path], notes: str) -> None:
    tag = f"v{ver}"
    title = f"Fairybread v{ver} Official Release (Win_x64)"
    print(f"[5/6] Publishing GitHub Release {tag} ({title}) with {len(assets)} asset(s)...")
    rel_notes = notes.strip() or f"Fairybread v{ver} (Win_x64) Official Release. See CHANGELOG.md for full details."
    # Check if release tag already exists
    chk = subprocess.run(["gh", "release", "view", tag, "--repo", "bm069au/fairybread"], cwd=str(ROOT), capture_output=True, text=True)
    if chk.returncode == 0:
        if assets:
            subprocess.run(
                ["gh", "release", "upload", tag, "--clobber", *[str(a) for a in assets], "--repo", "bm069au/fairybread"],
                cwd=str(ROOT),
                check=True,
            )
        print(f"  ✓ Updated existing GitHub Release {tag}.")
    else:
        cmd = [
            "gh",
            "release",
            "create",
            tag,
            *[str(a) for a in assets],
            "--title",
            title,
            "--notes",
            rel_notes,
            "--latest",
            "--repo",
            "bm069au/fairybread",
        ]
        subprocess.run(cmd, cwd=str(ROOT), check=True)
        print(f"  ✓ Published new latest GitHub Release {tag}.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Fairybread End-of-Day Master Release & Website Sync Pipeline")
    parser.add_argument("--version", type=str, default="", help="Target version string (e.g. 0.95h). Defaults to current FAIRYBREAD_VERSION.")
    parser.add_argument("--build-installers", action="store_true", help="Compile Setup.exe & .msix packages via build_release.py and update docs/verify.html")
    parser.add_argument("--publish-github-release", action="store_true", help="Create/update the official GitHub Release tag and upload Setup.exe binaries")
    parser.add_argument("--notes", type=str, default="", help="Commit / release notes summary")
    args = parser.parse_args()

    ver = (args.version or get_current_version()).strip().lstrip("vV")
    update_all_version_references(ver)
    sync_local_directories()

    built_assets: list[Path] = []
    if args.build_installers:
        built_assets = build_installers_and_sync_verify_html()
        sync_local_directories()

    commit_and_push_git(ver, args.notes)

    if args.publish_github_release:
        if not built_assets:
            dist_dir = ROOT / "dist"
            built_assets = [
                p
                for p in (
                    dist_dir / f"Fairybread_v{ver}_Win_x64_Setup.exe",
                    dist_dir / f"Fairybread_Developer_v{ver}_Win_x64_Setup.exe",
                    dist_dir / f"Fairybread_v{ver}_Win_x64_StoreUpload.msix",
                    dist_dir / "SHA256SUMS.txt",
                    dist_dir / "SHA256SUMS.txt.sig",
                    dist_dir / "verify.html",
                )
                if p.is_file()
            ]
        publish_github_release(ver, built_assets, args.notes)

    print(f"\n[6/6] COMPLETE — Fairybread v{ver} is synced across all local folders, website (docs/), and GitHub!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
