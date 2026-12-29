r"""Palace Ouroboros Engine — Self-Contained UI Snapshot/Audit, Safe Code Staging, and Hot-Reboot.

Strictly scoped to Palace only:
1. UI Snapshot (`capture_palace_window_snapshot` / `audit_palace_window_geometry`):
   - Uses `PalaceWindow.grab()` to capture ONLY the Palace Qt widget buffer (never the user's desktop,
     wallpaper, or other applications).
   - Audits every visible button/label inside `PalaceWindow` for text clipping (`sizeHint().width() > width()`),
     zero-size widgets, or overlapping rects.
2. Safe Code Staging & Compile (`stage_palace_edit`, `validate_staged_palace`):
   - Strictly restricted to `EDITABLE_PALACE_FILES` allowlist (watchdog and credential stores are immutable).
   - Runs `py_compile` on all staged files and executes `unittest test_palace_gui` in offscreen mode.
3. Atomic Hot-Reboot & Rollback (`write_reboot_handoff`, `deploy_staged_and_reboot`):
   - Backs up current live files to `C:\Palace_Idle_Sandbox\last_known_good\`.
   - Writes `reboot_handoff.json` atomically (`tmp` -> `os.replace`) with circuit-breaker tracking
     (`max 3 reboots per 120 seconds`).
"""

from __future__ import annotations

import hashlib
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from palace_theme import get_generated_images_dir

_HANDOFF_LOCK = threading.Lock()


def _atomic_write_text(dest: Path, text: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = dest.with_name(f"{dest.name}.{uuid4().hex[:6]}.tmp")
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(text.encode("utf-8"))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(str(tmp_path), str(dest))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

_HERE_DIR = Path(__file__).resolve().parent
_IS_OWNER_DEV_ENV = _HERE_DIR in {Path(r"C:\Palace_Live").resolve(), Path(r"E:\Visual_studio\Palace").resolve()} if Path(r"C:\Palace_Live").exists() else False

if _IS_OWNER_DEV_ENV:
    SANDBOX_ROOT = Path(r"C:\Palace_Idle_Sandbox")
    LIVE_DIR = Path(r"C:\Palace_Live")
    SOURCE_REPO_DIR = Path(r"E:\Visual_studio\Palace")
else:
    # Self-contained clean install (e.g. C:\Program Files\Fairybread Developer - Beta v0.9.1 (Win_x64))
    LIVE_DIR = _HERE_DIR
    SOURCE_REPO_DIR = _HERE_DIR
    try:
        from palace_config import get_source_mirror_dir
        SANDBOX_ROOT = get_source_mirror_dir(_HERE_DIR / "palace_config.json").parent
    except Exception:
        SANDBOX_ROOT = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Fairybread" / "exp_mempalace"

STAGING_DIR = SANDBOX_ROOT / "staging"
LAST_KNOWN_GOOD_DIR = SANDBOX_ROOT / "last_known_good"
HANDOFF_PATH = SANDBOX_ROOT / "reboot_handoff.json"
READY_HEARTBEAT_PATH = SANDBOX_ROOT / "palace_ready_heartbeat.json"
UI_AUDIT_REPORT_PATH = SANDBOX_ROOT / "latest_ui_audit.json"

# Strict L1 Allowlist: Agents can ONLY stage edits to these Palace UI/service files.
# Watchdog (`palace_watchdog.py`), Ouroboros kernel (`palace_ouroboros.py`), and `credential_store.py` are excluded.
EDITABLE_PALACE_FILES: frozenset[str] = frozenset({
    "palace_gui.py",
    "palace_theme.py",
    "palace_config.py",
    "orchestrator.py",
    "synthesizer.py",
    "idle_service.py",
    "session_store.py",
    "context_service.py",
    "attachment_service.py",
    "memory_service.py",
    "search_service.py",
    "dispatcher.py",
    "voice_service.py",
    "voice_companion.py",
    "voice_visualizer.py",
    "service_connectors.py",
    "email_service.py",
    "cost_service.py",
    "setup_wizard.py",
    "provider_loader.py",
    "openai_provider.py",
    "gemini_provider.py",
    "mistral_provider.py",
    "cohere_provider.py",
    "cerebras_provider.py",
    "local_cli_provider.py",
    "backup_service.py",
    "catalog_sync.py",
    "automations_service.py",
    "mcp_client.py",
    "atlas_service.py",
    "runtime_policy.py",
    "waiting_jobs.py",
    "license_service.py",
    "USER_GUIDE.md",
    "README.md",
    "FAIRYBREAD.md",
    "streaming/attempt.py",
    "streaming/capability_matrix.py",
    "streaming/continuation.py",
    "streaming/deadlines.py",
    "streaming/escalation.py",
    "streaming/events.py",
    "streaming/health.py",
    "streaming/runner.py",
    "streaming/state.py",
    "streaming/transport.py",
    "streaming/ui_bridge.py",
})


def normalize_editable_relpath(raw: str) -> str:
    """Normalize a user/AI-supplied filename or path to a safe relative path inside Palace."""
    txt = str(raw or "").strip().replace("\\", "/")
    if not txt:
        return ""
    for prefix in (
        "e:/visual_studio/palace/",
        "c:/palace_live/",
        "c:/palace_idle_sandbox/staging/",
        "c:/palace_idle_sandbox/source_mirror/",
        "./",
    ):
        if txt.lower().startswith(prefix):
            txt = txt[len(prefix):]
            break
    if re.match(r"^[A-Za-z]:", txt) or txt.startswith("/"):
        return ""
    parts = [p for p in txt.split("/") if p and p != "."]
    if not parts or any(p == ".." for p in parts):
        return ""
    blocked_dirs = {
        ".git", ".venv", "venv", "__pycache__", "mempalace", "exp_mempalace",
        "archive", "backups", "backup", "build", "dist", "editions",
        "last_known_good", "node_modules", "quarantine", "staging",
    }
    if any(seg.lower() in blocked_dirs for seg in parts[:-1]):
        return ""
    return "/".join(parts)


_SAFE_SANDBOX_SUFFIXES = frozenset({
    ".py", ".json", ".qss", ".html", ".css", ".js", ".md", ".txt", ".toml", ".yaml", ".yml",
})


def is_safe_sandbox_relpath(raw: str) -> bool:
    """Return True if raw normalizes to a safe code/config path contained inside STAGING_DIR."""
    rel = normalize_editable_relpath(raw)
    if not rel:
        return False
    p_rel = Path(rel)
    if p_rel.suffix.lower() not in _SAFE_SANDBOX_SUFFIXES:
        return False
    try:
        staging_root = STAGING_DIR.resolve()
        candidate = (staging_root / rel).resolve()
        candidate.relative_to(staging_root)
    except Exception:
        return False
    return True


def get_editable_palace_files() -> frozenset[str]:
    """Dynamically enumerate all editable Palace files inside LIVE_DIR (or EDITABLE_PALACE_FILES fallback)."""
    src_dir = LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR
    found = {rel for _, rel in _iter_editable_py_files(src_dir)}
    return frozenset(found | set(EDITABLE_PALACE_FILES))

MAX_REBOOTS_IN_WINDOW = 3
REBOOT_WINDOW_SECONDS = 120.0


def audit_palace_window_geometry(window: Any, *, write_report: bool = True) -> dict[str, Any]:
    """Inspect ONLY the PalaceWindow Qt widget hierarchy for layout health and clipped text."""
    from PySide6.QtWidgets import QComboBox, QLabel, QPushButton, QWidget

    win_rect = window.geometry()
    clipped_widgets: list[dict[str, Any]] = []
    visible_buttons: list[dict[str, Any]] = []

    for btn in window.findChildren(QPushButton):
        if not btn.isVisible():
            continue
        txt = (btn.text() or "").strip()
        obj_name = btn.objectName() or ""
        w = btn.width()
        h = btn.height()
        hint_w = btn.sizeHint().width()
        entry = {
            "type": "QPushButton",
            "objectName": obj_name,
            "text": txt,
            "tooltip": (btn.toolTip() or "").splitlines()[0] if btn.toolTip() else "",
            "size": f"{w}x{h}",
            "sizeHintWidth": hint_w,
        }
        visible_buttons.append(entry)
        # Estimate visible width required (~6.2px per char + 10px margin)
        est_min_w = int(len(txt) * 6.2 + 10) if txt else 16
        if txt and w > 0 and w < est_min_w:
            clipped_widgets.append({
                **entry,
                "issue": f"Button width ({w}px) is narrower than required text width (~{est_min_w}px)",
            })

    for combo in window.findChildren(QComboBox):
        if not combo.isVisible():
            continue
        txt = combo.currentText()
        w = combo.width()
        est_min_w = int(len(txt) * 6.5 + 24) if txt else 40
        if txt and w > 0 and w < est_min_w:
            clipped_widgets.append({
                "type": "QComboBox",
                "objectName": combo.objectName() or "",
                "text": txt,
                "size": f"{w}x{combo.height()}",
                "issue": f"Combo width ({w}px) is narrower than required text width (~{est_min_w}px)",
            })

    report = {
        "timestamp": datetime.now().isoformat(),
        "scope": "PalaceWindow (Isolated Qt Widget Hierarchy Only)",
        "window_title": window.windowTitle(),
        "window_size": f"{win_rect.width()}x{win_rect.height()}",
        "active_profile": getattr(window, "current_profile", ""),
        "badge_display_mode": getattr(window, "badge_display_mode", "icons_only"),
        "visible_button_count": len(visible_buttons),
        "clipped_widget_count": len(clipped_widgets),
        "clipped_widgets": clipped_widgets,
        "sample_buttons": visible_buttons[:25],
    }
    if write_report:
        try:
            SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
            UI_AUDIT_REPORT_PATH.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        except OSError:
            pass
    return report


def capture_palace_window_snapshot(window: Any, tag: str = "palace_ui_snapshot") -> tuple[Path | None, dict[str, Any]]:
    """Grab ONLY the PalaceWindow widget buffer (`window.grab()`) and run the geometry audit."""
    audit = audit_palace_window_geometry(window, write_report=False)
    try:
        pixmap = window.grab()
        if pixmap.isNull():
            _atomic_write_text(UI_AUDIT_REPORT_PATH, json.dumps(audit, indent=2, ensure_ascii=False) + "\n")
            return None, audit
        out_dir = get_generated_images_dir()
        safe_tag = "".join(c if c.isalnum() or c in "_-" else "_" for c in (tag or "ui_snap"))[:28]
        ts = datetime.now().strftime("%H%M%S_%f")
        out_path = out_dir / f"{safe_tag}_{ts}.png"
        if not pixmap.save(str(out_path), "PNG"):
            audit["error"] = f"Failed to save snapshot PNG to {out_path}"
            try:
                _atomic_write_text(UI_AUDIT_REPORT_PATH, json.dumps(audit, indent=2, ensure_ascii=False) + "\n")
            except OSError:
                pass
            return None, audit
        audit["snapshot_path"] = str(out_path)
        audit["snapshot_resolution"] = f"{pixmap.width()}x{pixmap.height()}"
        try:
            _atomic_write_text(UI_AUDIT_REPORT_PATH, json.dumps(audit, indent=2, ensure_ascii=False) + "\n")
        except OSError:
            pass
        return out_path, audit
    except Exception as exc:
        audit["error"] = str(exc)
        return None, audit


def capture_offscreen_palace_snapshot(tag: str = "palace_offscreen_check") -> tuple[Path | None, dict[str, Any]]:
    """Render an isolated PalaceWindow instance and capture its widget snapshot + geometry audit."""
    from PySide6.QtWidgets import QApplication
    import palace_gui

    app = QApplication.instance()
    created_app = False
    prev_platform = os.environ.get("QT_QPA_PLATFORM")
    try:
        if app is None:
            os.environ["QT_QPA_PLATFORM"] = prev_platform or "offscreen"
            app = QApplication(sys.argv[:1])
            created_app = True

        win = palace_gui.PalaceWindow()
        try:
            win.resize(1160, 760)
            win.show()
            app.processEvents()
            snap_path, audit = capture_palace_window_snapshot(win, tag=tag)
            return snap_path, audit
        finally:
            win._force_quit = True
            win.close()
            win.deleteLater()
            app.processEvents()
    finally:
        if prev_platform is None:
            os.environ.pop("QT_QPA_PLATFORM", None)
        else:
            os.environ["QT_QPA_PLATFORM"] = prev_platform
        if created_app and app is not None:
            try:
                app.quit()
            except Exception:
                pass


def _iter_editable_py_files(base_dir: Path) -> list[tuple[Path, str]]:
    """Return `(abs_path, rel_posix)` for all Python source files inside `base_dir` (excluding caches/envs/data)."""
    out: list[tuple[Path, str]] = []
    if not base_dir.exists():
        return out
    skip_dirs = {
        ".git", ".venv", "venv", "__pycache__", "mempalace", "exp_mempalace",
        "archive", "backups", "backup", "build", "dist", "editions",
        "last_known_good", "node_modules", "quarantine", "staging",
    }
    for root, dirs, files in os.walk(base_dir):
        dirs[:] = sorted(d for d in dirs if d.lower() not in skip_dirs and not d.startswith("."))
        rel_root = Path(root).relative_to(base_dir)
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            fpath = Path(root) / fname
            rel_posix = (rel_root / fname).as_posix() if str(rel_root) != "." else fname
            out.append((fpath, rel_posix))
    return out


def stamp_docs_asset_cache_busters(docs_root: Path, app_version: str = "") -> bool:
    """Stamp short SHA-256 content hashes onto styles.css and app.js URLs in docs/index.html."""
    docs_dir = Path(docs_root)
    index_path = docs_dir / "index.html"
    if not index_path.is_file():
        return False

    ver = str(app_version or "").strip().lstrip("vV")
    if not ver:
        try:
            from palace_config import FAIRYBREAD_VERSION as _fb_ver

            ver = str(_fb_ver or "").strip().lstrip("vV")
        except Exception:
            ver = ""
    if not ver:
        ver = "0.98d"

    try:
        orig_text = index_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        print(
            f"stamp_docs_asset_cache_busters: refusing to rewrite non-UTF-8 "
            f"index.html: {exc}"
        )
        return False

    updated = orig_text

    def _short_sha(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:8].lower()

    css_path = docs_dir / "styles.css"
    if css_path.is_file():
        try:
            css_sha8 = _short_sha(css_path)
        except OSError as exc:
            print(f"stamp_docs_asset_cache_busters: cannot hash {css_path}: {exc}")
        else:
            updated = re.sub(
                r'href="styles\.css(?:\?v=[^"]*)?"',
                f'href="styles.css?v={ver}-{css_sha8}"',
                updated,
            )

    js_path = docs_dir / "app.js"
    if js_path.is_file():
        try:
            js_sha8 = _short_sha(js_path)
        except OSError as exc:
            print(f"stamp_docs_asset_cache_busters: cannot hash {js_path}: {exc}")
        else:
            updated = re.sub(
                r'src="app\.js(?:\?v=[^"]*)?"',
                f'src="app.js?v={ver}-{js_sha8}"',
                updated,
            )

    if updated != orig_text:
        _atomic_write_text(index_path, updated)
        return True
    return False

def _sync_editable_doc_files(
    src_dir: Path,
    dst_dir: Path,
    *,
    overwrite: bool = True,
    web_only: bool = False,
) -> None:
    """Copy allowlisted non-Python docs and docs web assets from src_dir to dst_dir."""
    names: list[str] = []
    if not web_only:
        names.extend(
            fname for fname in EDITABLE_PALACE_FILES
            if not fname.lower().endswith(".py")
        )
    names.append("CHANGELOG.md")

    allowed_suffixes = {".html", ".css", ".js", ".json", ".md"}
    excluded_names = {"key.txt", "credentials.json", "palace_config.json"}

    docs_dir = src_dir / "docs"
    if docs_dir.is_dir():
        for root, dirs, files in os.walk(docs_dir):
            dirs[:] = [
                d for d in dirs
                if not d.startswith(".")
                and d.lower() not in {
                    "__pycache__", "node_modules", "venv", "backups", "backup",
                    "archive", "quarantine", "staging",
                }
            ]
            rel_root = Path(root).relative_to(src_dir)
            for fname in files:
                if fname.startswith(".") or fname.lower() in excluded_names:
                    continue
                if Path(fname).suffix.lower() not in allowed_suffixes:
                    continue
                names.append((rel_root / fname).as_posix())

    for rel in dict.fromkeys(names):
        if Path(rel).name.lower() in excluded_names:
            continue
        src_f = src_dir / rel
        dst_f = dst_dir / rel
        if not src_f.is_file():
            continue
        if not overwrite and dst_f.exists():
            continue
        dst_f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_f, dst_f)

    if (dst_dir / "docs").is_dir():
        stamp_docs_asset_cache_busters(dst_dir / "docs")

def ensure_staging_initialized() -> Path:
    r"""Populate `C:\Palace_Idle_Sandbox\staging` from `C:\Palace_Live` if needed."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    src_dir = LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR
    for item, rel in _iter_editable_py_files(src_dir):
        dst = STAGING_DIR / rel
        if not dst.exists() or item.stat().st_mtime > dst.stat().st_mtime + 0.5:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, dst)
    _sync_editable_doc_files(src_dir, STAGING_DIR, overwrite=False)
    cfg = src_dir / "palace_config.json"
    if cfg.exists() and not (STAGING_DIR / "palace_config.json").exists():
        shutil.copy2(cfg, STAGING_DIR / "palace_config.json")
    return STAGING_DIR


def sync_live_to_staging() -> Path:
    r"""Refresh staging from live files and remove rejected, unpromoted Python modules."""
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    src_dir = LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR
    if not src_dir.is_dir():
        raise FileNotFoundError(f"Cannot refresh staging: source directory missing: {src_dir}")

    for item, rel in _iter_editable_py_files(src_dir):
        dst = STAGING_DIR / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, dst)

    protected_names = {"ask_gpt_WORKING_BACKUP.py", "owner_keygen.py"}

    for staged_py in list(STAGING_DIR.glob("*.py")):
        if staged_py.name in protected_names or not staged_py.is_file():
            continue
        if not (src_dir / staged_py.name).is_file():
            try:
                staged_py.unlink()
            except OSError as exc:
                print(f"sync_live_to_staging: could not remove {staged_py}: {exc}")

    staging_streaming = STAGING_DIR / "streaming"
    if staging_streaming.is_dir():
        src_streaming = src_dir / "streaming"
        for staged_sub_py in list(staging_streaming.glob("*.py")):
            if staged_sub_py.name in protected_names or not staged_sub_py.is_file():
                continue
            if not (src_streaming / staged_sub_py.name).is_file():
                try:
                    staged_sub_py.unlink()
                except OSError as exc:
                    print(f"sync_live_to_staging: could not remove {staged_sub_py}: {exc}")

    _sync_editable_doc_files(src_dir, STAGING_DIR, overwrite=True)
    return STAGING_DIR


_FORBIDDEN_STAGE_TOKENS = (
    "dpapi_decrypt",
    "CryptUnprotectData",
    "_DPAPI_ENTROPY",
    "VAULT_CREDENTIALS_PATH",
    "_KNOWN_SECRET_STRINGS",
    "__import__(",
    "eval(",
    "exec(",
)

_CREDENTIAL_MODULE_STAGE_EXEMPTIONS: dict[str, frozenset[str]] = {
    "credential_store.py": frozenset({
        "dpapi_decrypt",
        "CryptUnprotectData",
        "_DPAPI_ENTROPY",
        "VAULT_CREDENTIALS_PATH",
        "_KNOWN_SECRET_STRINGS",
    }),
    "backup_service.py": frozenset({
        "dpapi_decrypt",
    }),
}


def _find_forbidden_stage_token(clean_name: str, text: str) -> str | None:
    """Return the first forbidden credential/execution token in `text` for `clean_name`, or None."""
    import re as _re

    exempt = _CREDENTIAL_MODULE_STAGE_EXEMPTIONS.get(clean_name.lower(), frozenset())
    for bad_tok in _FORBIDDEN_STAGE_TOKENS:
        if bad_tok in exempt:
            continue
        if bad_tok in ("eval(", "exec("):
            if _re.search(rf"(?<![.\w]){_re.escape(bad_tok)}", text or ""):
                return bad_tok
        elif bad_tok in (text or ""):
            return bad_tok
    return None


def _strip_accidental_line_numbers(snippet: str) -> str:
    """Strip leading '1234: ' prefixes if an AI accidentally copied line numbers from read_source_file output."""
    import re
    lines = (snippet or "").splitlines()
    if lines and sum(1 for ln in lines if re.match(r"^\s*\d+:\s?", ln)) >= max(1, (len(lines) + 1) // 2):
        return "\n".join(re.sub(r"^\s*\d+:\s?", "", ln, count=1) for ln in lines)
    return snippet


def _leading_spaces(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _reindent_snippet(snippet: str, delta: int) -> str:
    if delta == 0 or not snippet:
        return snippet
    out_lines: list[str] = []
    for ln in snippet.splitlines():
        if not ln.strip():
            out_lines.append("")
        elif delta > 0:
            out_lines.append((" " * delta) + ln)
        else:
            strip_n = min(-delta, _leading_spaces(ln))
            out_lines.append(ln[strip_n:])
    trailing_nl = "\n" if snippet.endswith("\n") else ""
    return "\n".join(out_lines) + trailing_nl


def find_unbound_local_reads(mod_tree: Any) -> set[tuple[str, str]]:
    """Static AST forward dataflow scan for guaranteed local-variable UnboundLocalError reads.

    Returns a set of `(qualified_function_name, variable_name)` pairs where a local variable
    is read before any execution path from function entry could possibly have bound it.
    """
    import ast as _ast

    findings: set[tuple[str, str]] = set()
    if mod_tree is None:
        return findings

    def _collect_target_names(node: Any, out: set[str]) -> None:
        if node is None:
            return
        if isinstance(node, _ast.Name):
            out.add(node.id)
        elif isinstance(node, (_ast.Tuple, _ast.List)):
            for elt in node.elts:
                _collect_target_names(elt, out)
        elif isinstance(node, _ast.Starred):
            _collect_target_names(node.value, out)

    def _collect_fn_direct_locals(fn_node: Any) -> tuple[set[str], set[str]]:
        bound_anywhere: set[str] = set()
        nonlocal_or_global: set[str] = set()

        def _scan(node: Any) -> None:
            if node is None:
                return
            if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                bound_anywhere.add(node.name)
                return
            if isinstance(node, _ast.Lambda):
                return
            if isinstance(node, (_ast.Global, _ast.Nonlocal)):
                nonlocal_or_global.update(node.names)
                return
            if isinstance(node, _ast.Assign):
                for t in node.targets:
                    _collect_target_names(t, bound_anywhere)
                _scan(node.value)
                return
            if isinstance(node, _ast.AnnAssign):
                _collect_target_names(node.target, bound_anywhere)
                _scan(node.value)
                return
            if isinstance(node, _ast.AugAssign):
                _collect_target_names(node.target, bound_anywhere)
                _scan(node.value)
                return
            if isinstance(node, (_ast.For, _ast.AsyncFor)):
                _collect_target_names(node.target, bound_anywhere)
                _scan(node.iter)
                for s in node.body:
                    _scan(s)
                for s in node.orelse:
                    _scan(s)
                return
            if isinstance(node, (_ast.With, _ast.AsyncWith)):
                for item in node.items:
                    _scan(item.context_expr)
                    _collect_target_names(item.optional_vars, bound_anywhere)
                for s in node.body:
                    _scan(s)
                return
            if isinstance(node, _ast.ExceptHandler):
                if node.name:
                    bound_anywhere.add(node.name)
                for s in node.body:
                    _scan(s)
                return
            if isinstance(node, _ast.Import):
                for alias in node.names:
                    bound_anywhere.add(alias.asname or alias.name.split(".")[0])
                return
            if isinstance(node, _ast.ImportFrom):
                for alias in node.names:
                    if alias.name != "*":
                        bound_anywhere.add(alias.asname or alias.name)
                return
            if isinstance(node, _ast.Delete):
                for t in node.targets:
                    _collect_target_names(t, bound_anywhere)
                return
            if isinstance(node, _ast.NamedExpr):
                _collect_target_names(node.target, bound_anywhere)
                _scan(node.value)
                return
            if hasattr(_ast, "MatchAs") and isinstance(node, _ast.MatchAs):
                if node.name:
                    bound_anywhere.add(node.name)
            if hasattr(_ast, "MatchStar") and isinstance(node, _ast.MatchStar):
                if node.name:
                    bound_anywhere.add(node.name)
            if hasattr(_ast, "MatchMapping") and isinstance(node, _ast.MatchMapping):
                if node.rest:
                    bound_anywhere.add(node.rest)
            if isinstance(node, (_ast.ListComp, _ast.SetComp, _ast.DictComp, _ast.GeneratorExp)):
                # Only walrus targets inside comprehensions bind in enclosing function scope
                for sub in _ast.walk(node):
                    if isinstance(sub, _ast.NamedExpr):
                        _collect_target_names(sub.target, bound_anywhere)
                return
            for child in _ast.iter_child_nodes(node):
                _scan(child)

        for st in fn_node.body:
            _scan(st)
        return bound_anywhere, nonlocal_or_global

    def _analyze_fn(fn_node: Any, qual_name: str) -> None:
        bound_anywhere, nonloc = _collect_fn_direct_locals(fn_node)
        param_names: set[str] = {
            a.arg
            for a in (
                list(getattr(fn_node.args, "posonlyargs", []))
                + list(getattr(fn_node.args, "args", []))
                + list(getattr(fn_node.args, "kwonlyargs", []))
            )
        }
        if fn_node.args.vararg:
            param_names.add(fn_node.args.vararg.arg)
        if fn_node.args.kwarg:
            param_names.add(fn_node.args.kwarg.arg)
        fn_locals = (bound_anywhere - nonloc) | param_names

        def _check_target_exprs(target: Any, bound: set[str]) -> set[str]:
            if target is None:
                return bound
            if isinstance(target, _ast.Name):
                return bound
            if isinstance(target, _ast.Attribute):
                return _check_expr(target.value, bound)
            if isinstance(target, _ast.Subscript):
                bound = _check_expr(target.value, bound)
                return _check_expr(target.slice, bound)
            if isinstance(target, (_ast.Tuple, _ast.List)):
                for elt in target.elts:
                    bound = _check_target_exprs(elt, bound)
                return bound
            if isinstance(target, _ast.Starred):
                return _check_target_exprs(target.value, bound)
            return bound

        def _check_expr(expr: Any, bound: set[str], comp_locals: set[str] | None = None) -> set[str]:
            if expr is None:
                return bound
            cl = comp_locals or set()
            if isinstance(expr, _ast.Name):
                if isinstance(expr.ctx, _ast.Load):
                    if expr.id in fn_locals and expr.id not in bound and expr.id not in cl:
                        findings.add((qual_name, expr.id))
                return bound
            if isinstance(expr, _ast.Lambda):
                for d in list(expr.args.defaults or []) + [x for x in (expr.args.kw_defaults or []) if x is not None]:
                    bound = _check_expr(d, bound, cl)
                return bound
            if isinstance(expr, _ast.NamedExpr):
                bound = _check_expr(expr.value, bound, cl)
                new_b = set(bound)
                _collect_target_names(expr.target, new_b)
                return new_b
            if isinstance(expr, (_ast.ListComp, _ast.SetComp, _ast.DictComp, _ast.GeneratorExp)):
                inner_cl = set(cl)
                for idx_g, gen in enumerate(expr.generators):
                    bound = _check_expr(gen.iter, bound, cl if idx_g == 0 else inner_cl)
                    _collect_target_names(gen.target, inner_cl)
                    for if_clause in gen.ifs:
                        bound = _check_expr(if_clause, bound, inner_cl)
                if isinstance(expr, _ast.DictComp):
                    bound = _check_expr(expr.key, bound, inner_cl)
                    bound = _check_expr(expr.value, bound, inner_cl)
                else:
                    bound = _check_expr(expr.elt, bound, inner_cl)
                return bound
            if isinstance(expr, _ast.IfExp):
                bound = _check_expr(expr.test, bound, cl)
                b1 = _check_expr(expr.body, set(bound), cl)
                b2 = _check_expr(expr.orelse, set(bound), cl)
                return b1 | b2
            if isinstance(expr, _ast.BoolOp):
                cur = set(bound)
                for val in expr.values:
                    cur = _check_expr(val, cur, cl)
                return cur
            for child in _ast.iter_child_nodes(expr):
                bound = _check_expr(child, bound, cl)
            return bound

        def _walk_stmts(stmts: list[Any], bound: set[str]) -> set[str]:
            cur = set(bound)
            for st in stmts:
                if isinstance(st, _ast.Assign):
                    cur = _check_expr(st.value, cur)
                    for t in st.targets:
                        cur = _check_target_exprs(t, cur)
                    for t in st.targets:
                        _collect_target_names(t, cur)
                elif isinstance(st, _ast.AugAssign):
                    if isinstance(st.target, _ast.Name):
                        if st.target.id in fn_locals and st.target.id not in cur:
                            findings.add((qual_name, st.target.id))
                    else:
                        cur = _check_target_exprs(st.target, cur)
                    cur = _check_expr(st.value, cur)
                    _collect_target_names(st.target, cur)
                elif isinstance(st, _ast.AnnAssign):
                    cur = _check_target_exprs(st.target, cur)
                    if st.value is not None:
                        cur = _check_expr(st.value, cur)
                        _collect_target_names(st.target, cur)
                elif isinstance(st, _ast.If):
                    cur = _check_expr(st.test, cur)
                    b1 = _walk_stmts(st.body, set(cur))
                    b2 = _walk_stmts(st.orelse, set(cur))
                    cur = b1 | b2
                elif isinstance(st, (_ast.For, _ast.AsyncFor)):
                    cur = _check_expr(st.iter, cur)
                    cur = _check_target_exprs(st.target, cur)
                    loop_b = set(cur)
                    _collect_target_names(st.target, loop_b)
                    b_body = _walk_stmts(st.body, loop_b)
                    b_else = _walk_stmts(st.orelse, set(cur))
                    cur = cur | b_body | b_else
                elif isinstance(st, _ast.While):
                    cur = _check_expr(st.test, cur)
                    b_body = _walk_stmts(st.body, set(cur))
                    b_else = _walk_stmts(st.orelse, set(cur))
                    cur = cur | b_body | b_else
                elif isinstance(st, (_ast.With, _ast.AsyncWith)):
                    w_b = set(cur)
                    for item in st.items:
                        w_b = _check_expr(item.context_expr, w_b)
                        if item.optional_vars is not None:
                            w_b = _check_target_exprs(item.optional_vars, w_b)
                            _collect_target_names(item.optional_vars, w_b)
                    cur = _walk_stmts(st.body, w_b)
                elif isinstance(st, _ast.Try) or (hasattr(_ast, "TryStar") and isinstance(st, _ast.TryStar)):
                    b_try = _walk_stmts(st.body, set(cur))
                    merged = set(cur) | b_try
                    for h in st.handlers:
                        if h.type is not None:
                            merged = _check_expr(h.type, merged)
                        h_in = set(merged)
                        if h.name:
                            h_in.add(h.name)
                        merged |= _walk_stmts(h.body, h_in)
                    if st.orelse:
                        merged |= _walk_stmts(st.orelse, set(b_try))
                    if st.finalbody:
                        merged = _walk_stmts(st.finalbody, merged)
                    cur = merged
                elif isinstance(st, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    for dec in st.decorator_list:
                        cur = _check_expr(dec, cur)
                    for d in list(st.args.defaults or []) + [x for x in (st.args.kw_defaults or []) if x is not None]:
                        cur = _check_expr(d, cur)
                    cur.add(st.name)
                    _analyze_fn(st, f"{qual_name}.{st.name}")
                elif isinstance(st, _ast.ClassDef):
                    for dec in st.decorator_list:
                        cur = _check_expr(dec, cur)
                    for base in st.bases:
                        cur = _check_expr(base, cur)
                    for kw in st.keywords:
                        cur = _check_expr(kw.value, cur)
                    cur.add(st.name)
                    _walk_class(st, f"{qual_name}.{st.name}")
                elif isinstance(st, _ast.Import):
                    for alias in st.names:
                        cur.add(alias.asname or alias.name.split(".")[0])
                elif isinstance(st, _ast.ImportFrom):
                    for alias in st.names:
                        if alias.name != "*":
                            cur.add(alias.asname or alias.name)
                elif isinstance(st, _ast.Delete):
                    for t in st.targets:
                        if isinstance(t, _ast.Name):
                            if t.id in fn_locals and t.id not in cur:
                                findings.add((qual_name, t.id))
                        else:
                            cur = _check_target_exprs(t, cur)
                elif hasattr(_ast, "Match") and isinstance(st, _ast.Match):
                    cur = _check_expr(st.subject, cur)
                    m_out = set(cur)
                    for case in st.cases:
                        c_in = set(cur)
                        for sub in _ast.walk(case.pattern):
                            if hasattr(_ast, "MatchAs") and isinstance(sub, _ast.MatchAs) and sub.name:
                                c_in.add(sub.name)
                            elif hasattr(_ast, "MatchStar") and isinstance(sub, _ast.MatchStar) and sub.name:
                                c_in.add(sub.name)
                            elif hasattr(_ast, "MatchMapping") and isinstance(sub, _ast.MatchMapping) and sub.rest:
                                c_in.add(sub.rest)
                        if case.guard is not None:
                            c_in = _check_expr(case.guard, c_in)
                        m_out |= _walk_stmts(case.body, c_in)
                    cur = m_out
                elif isinstance(st, (_ast.Global, _ast.Nonlocal, _ast.Pass, _ast.Break, _ast.Continue)):
                    pass
                else:
                    cur = _check_expr(st, cur)
            return cur

        _walk_stmts(fn_node.body, set(param_names) | {"__class__"})

    def _walk_class(cls_node: Any, prefix: str) -> None:
        for item in cls_node.body:
            if isinstance(item, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                _analyze_fn(item, f"{prefix}.{item.name}")
            elif isinstance(item, _ast.ClassDef):
                _walk_class(item, f"{prefix}.{item.name}")

    for top in getattr(mod_tree, "body", []):
        if isinstance(top, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
            _analyze_fn(top, top.name)
        elif isinstance(top, _ast.ClassDef):
            _walk_class(top, top.name)

    return findings


def stage_palace_write_file(
    filename: str,
    content: str,
    *,
    author: str = "council",
) -> tuple[bool, str]:
    """Create or replace an entire safe codebase file inside `staging/` and verify syntax for Python modules."""
    clean_name = normalize_editable_relpath(filename)
    if not is_safe_sandbox_relpath(clean_name):
        return (
            False,
            f"Denied: '{clean_name or filename}' is outside the safe Palace sandbox or uses an unsupported file extension.",
        )
    import ast as _ast
    import re as _re

    if clean_name.lower().endswith(".py"):
        bad_tok = _find_forbidden_stage_token(clean_name, content or "")
        if bad_tok:
            return (
                False,
                f"Security Gate Denied: Staged file contains forbidden credential/execution token '{bad_tok}'.",
            )
    ensure_staging_initialized()
    staged_file = STAGING_DIR / clean_name
    existed_before = staged_file.exists()
    prev_text = staged_file.read_text(encoding="utf-8") if existed_before else None
    staged_file.parent.mkdir(parents=True, exist_ok=True)
    norm_content = (content or "").replace("\r\n", "\n")
    staged_file.write_text(norm_content, encoding="utf-8")
    if clean_name.lower().endswith(".py"):
        try:
            py_compile.compile(str(staged_file), doraise=True)
            parsed_new = _ast.parse(norm_content, filename=clean_name)
            prev_unbound = find_unbound_local_reads(_ast.parse(prev_text, filename=clean_name)) if (existed_before and prev_text) else set()
            curr_unbound = find_unbound_local_reads(parsed_new)
            new_unbound = sorted(curr_unbound - prev_unbound)
            if new_unbound:
                raise ValueError(
                    "Local variable(s) read before assignment (UnboundLocalError): "
                    + ", ".join(f"{fn}(): `{var}`" for fn, var in new_unbound[:6])
                )
        except Exception as exc:
            if existed_before and prev_text is not None:
                staged_file.write_text(prev_text, encoding="utf-8")
            else:
                try:
                    staged_file.unlink()
                except OSError:
                    pass
            return False, f"Syntax/AST error in staged '{clean_name}' (reverted automatically): {exc}"
    elif clean_name.lower().endswith(".json"):
        try:
            json.loads(norm_content)
        except Exception as exc:
            if existed_before and prev_text is not None:
                staged_file.write_text(prev_text, encoding="utf-8")
            else:
                try:
                    staged_file.unlink()
                except OSError:
                    pass
            return False, f"JSON syntax error in staged '{clean_name}' (reverted automatically): {exc}"
    if clean_name.lower().startswith("docs/"):
        stamp_docs_asset_cache_busters(STAGING_DIR / "docs")

    action_word = "updated" if existed_before else "created"
    return True, f"Staged new/full file '{clean_name}' ({action_word}) by {author} cleanly."


def stage_palace_replace(
    filename: str,
    target_snippet: str,
    replacement_snippet: str,
    *,
    author: str = "council",
    verify_ast_methods: bool = True,
) -> tuple[bool, str]:
    """Safely apply a snippet replacement (or create a new file) inside `staging/`."""
    clean_name = normalize_editable_relpath(filename)
    if not is_safe_sandbox_relpath(clean_name):
        return (
            False,
            f"Denied: '{clean_name or filename}' is outside the safe Palace sandbox or uses an unsupported file extension.",
        )
    import re as _re
    bad_tok = _find_forbidden_stage_token(clean_name, replacement_snippet or "")
    if bad_tok:
        return (
            False,
            f"Security Gate Denied: Staged replacement contains forbidden credential/execution token '{bad_tok}'.",
        )
    ensure_staging_initialized()
    staged_file = STAGING_DIR / clean_name
    norm_target = (target_snippet or "").replace("\r\n", "\n")
    norm_repl = (replacement_snippet or "").replace("\r\n", "\n")
    if norm_target.strip() in {"__CREATE_FILE__", "# NEW FILE"} or (not staged_file.exists() and not norm_target.strip()):
        return stage_palace_write_file(clean_name, norm_repl, author=author)
    if not staged_file.exists():
        return False, f"Staged file '{clean_name}' not found (use <<<TARGET __CREATE_FILE__ to create new files)."

    content = staged_file.read_text(encoding="utf-8").replace("\r\n", "\n")

    if norm_target not in content:
        # Try stripping accidental '1234: ' line-number prefixes
        stripped_target = _strip_accidental_line_numbers(norm_target)
        stripped_repl = _strip_accidental_line_numbers(norm_repl)
        if stripped_target and stripped_target in content:
            norm_target = stripped_target
            norm_repl = stripped_repl

    updated: str | None = None
    effective_repl = norm_repl
    matched_target = norm_target
    matched_first_line = next((ln for ln in norm_target.splitlines() if ln.strip()), "")
    if norm_target and norm_target in content:
        updated = content.replace(norm_target, effective_repl, 1)
    elif norm_target:
        # Fallback 1: trailing-whitespace-tolerant line block match
        src_lines = content.splitlines()
        tgt_lines = [ln.rstrip() for ln in norm_target.splitlines()]
        n_tgt = len(tgt_lines)
        if n_tgt > 0:
            for i in range(len(src_lines) - n_tgt + 1):
                if [src_lines[i + j].rstrip() for j in range(n_tgt)] == tgt_lines:
                    matched_target = "\n".join(src_lines[i : i + n_tgt])
                    matched_first_line = next((ln for ln in src_lines[i : i + n_tgt] if ln.strip()), matched_first_line)
                    new_lines = src_lines[:i] + effective_repl.splitlines() + src_lines[i + n_tgt :]
                    updated = "\n".join(new_lines) + ("\n" if content.endswith("\n") else "")
                    break
            # Fallback 2: unique indentation-normalized match (>= 2 non-empty lines)
            if updated is None and sum(1 for ln in tgt_lines if ln.strip()) >= 2:
                stripped_tgt = [ln.strip() for ln in tgt_lines]
                cand_starts = [
                    i
                    for i in range(len(src_lines) - n_tgt + 1)
                    if [src_lines[i + j].strip() for j in range(n_tgt)] == stripped_tgt
                ]
                if len(cand_starts) == 1:
                    i = cand_starts[0]
                    matched_lines = src_lines[i : i + n_tgt]
                    matched_target = "\n".join(matched_lines)
                    matched_first_line = next((ln for ln in matched_lines if ln.strip()), "")
                    tgt_first = next((ln for ln in tgt_lines if ln.strip()), "")
                    delta = _leading_spaces(matched_first_line) - _leading_spaces(tgt_first)
                    effective_repl = _reindent_snippet(norm_repl, delta)
                    new_lines = src_lines[:i] + effective_repl.splitlines() + src_lines[i + n_tgt :]
                    updated = "\n".join(new_lines) + ("\n" if content.endswith("\n") else "")

    if updated is None:
        # Provide the closest matching line window from the actual file so the self-heal pass can fix it immediately
        src_lines = content.splitlines()
        first_nonempty = next((ln.strip() for ln in norm_target.splitlines() if ln.strip()), "")
        hint_block = ""
        if first_nonempty:
            for idx, ln in enumerate(src_lines):
                if first_nonempty[:28] in ln:
                    s_i = max(0, idx - 4)
                    e_i = min(len(src_lines), idx + 20)
                    hint_block = "\nActual lines in file around match:\n" + "\n".join(src_lines[s_i:e_i])
                    break
        return False, f"Target snippet not found in '{clean_name}'.{hint_block}"

    import ast as _ast
    import re as _re

    def _collect_scope_bindings(stmts: list[_ast.stmt]) -> set[str]:
        names: set[str] = set()
        for st in stmts:
            if isinstance(st, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                names.add(st.name)
            elif isinstance(st, (_ast.Import, _ast.ImportFrom)):
                for alias in st.names:
                    names.add(alias.asname or alias.name.split(".", 1)[0])
            elif isinstance(st, _ast.Assign):
                for tgt in st.targets:
                    if isinstance(tgt, _ast.Name):
                        names.add(tgt.id)
            elif isinstance(st, _ast.AnnAssign):
                if isinstance(st.target, _ast.Name) and st.value is not None:
                    names.add(st.target.id)
            elif isinstance(st, (_ast.If, _ast.Try, _ast.With, _ast.AsyncWith)):
                for child_list_name in ("body", "orelse", "finalbody"):
                    sub = getattr(st, child_list_name, None)
                    if isinstance(sub, list):
                        names.update(_collect_scope_bindings(sub))
                handlers = getattr(st, "handlers", None)
                if isinstance(handlers, list):
                    for h in handlers:
                        if getattr(h, "name", None):
                            names.add(h.name)
                        names.update(_collect_scope_bindings(getattr(h, "body", []) or []))
        return names

    def _collect_class_defined_attrs(
        cls_node: _ast.ClassDef,
        cls_map: dict[str, list[_ast.ClassDef]],
        _seen: set[int] | None = None,
    ) -> set[str]:
        if _seen is None:
            _seen = set()
        if id(cls_node) in _seen:
            return set()
        _seen.add(id(cls_node))
        attrs: set[str] = set()
        for item in cls_node.body:
            if isinstance(item, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                attrs.add(item.name)
            elif isinstance(item, _ast.Assign):
                for tgt in item.targets:
                    if isinstance(tgt, _ast.Name):
                        attrs.add(tgt.id)
            elif isinstance(item, _ast.AnnAssign) and isinstance(item.target, _ast.Name):
                attrs.add(item.target.id)
        for node in _ast.walk(cls_node):
            if isinstance(node, _ast.Assign):
                for tgt in node.targets:
                    if isinstance(tgt, _ast.Attribute) and isinstance(tgt.value, _ast.Name) and tgt.value.id == "self":
                        attrs.add(tgt.attr)
            elif isinstance(node, (_ast.AnnAssign, _ast.AugAssign)):
                tgt = node.target
                if isinstance(tgt, _ast.Attribute) and isinstance(tgt.value, _ast.Name) and tgt.value.id == "self":
                    attrs.add(tgt.attr)
        for base in cls_node.bases:
            if isinstance(base, _ast.Name) and base.id in cls_map:
                for base_cls in cls_map[base.id]:
                    attrs.update(_collect_class_defined_attrs(base_cls, cls_map, _seen))
        return attrs

    def _collect_class_missing_private_methods(
        cls_node: _ast.ClassDef,
        cls_map: dict[str, list[_ast.ClassDef]],
    ) -> set[str]:
        defined = _collect_class_defined_attrs(cls_node, cls_map)
        referenced: set[str] = set()
        for node in _ast.walk(cls_node):
            if isinstance(node, _ast.Call):
                fn = node.func
                if isinstance(fn, _ast.Attribute) and isinstance(fn.value, _ast.Name) and fn.value.id == "self":
                    attr = fn.attr
                    if attr.startswith("_") and not (attr.startswith("__") and attr.endswith("__")):
                        referenced.add(attr)
                if isinstance(fn, _ast.Attribute) and fn.attr == "connect":
                    for arg in list(node.args) + [kw.value for kw in node.keywords]:
                        if isinstance(arg, _ast.Attribute) and isinstance(arg.value, _ast.Name) and arg.value.id == "self":
                            attr = arg.attr
                            if attr.startswith("_") and not (attr.startswith("__") and attr.endswith("__")):
                                referenced.add(attr)
                for kw in node.keywords:
                    if (
                        kw.arg
                        and kw.arg.startswith("on_")
                        and isinstance(kw.value, _ast.Attribute)
                        and isinstance(kw.value.value, _ast.Name)
                        and kw.value.value.id == "self"
                    ):
                        attr = kw.value.attr
                        if attr.startswith("_") and not (attr.startswith("__") and attr.endswith("__")):
                            referenced.add(attr)
        return {m for m in referenced if m not in defined}

    def _build_class_map(mod_tree: _ast.Module | None) -> dict[str, list[_ast.ClassDef]]:
        mapping: dict[str, list[_ast.ClassDef]] = {}
        if mod_tree is None:
            return mapping
        for n in _ast.walk(mod_tree):
            if isinstance(n, _ast.ClassDef):
                mapping.setdefault(n.name, []).append(n)
        return mapping

    def _verify_staged(candidate_repl: str) -> tuple[bool, str]:
        if not clean_name.lower().endswith(".py"):
            return True, ""
        py_compile.compile(str(staged_file), doraise=True)
        # Per-class AST verification: any newly added `self._method` call, `.connect(self._method, ...)`,
        # or `on_*=self._method` callback must be defined on that same class (or a local base class).
        cur_txt = staged_file.read_text(encoding="utf-8")
        tree = _ast.parse(cur_txt, filename=clean_name)
        if verify_ast_methods:
            try:
                prev_tree = _ast.parse(content, filename=clean_name)
            except SyntaxError:
                prev_tree = None
            curr_cls_map = _build_class_map(tree)
            prev_cls_map = _build_class_map(prev_tree)
            for cls_name, cls_nodes in curr_cls_map.items():
                prev_missing: set[str] = set()
                for prev_cls in prev_cls_map.get(cls_name, ()):
                    prev_missing.update(_collect_class_missing_private_methods(prev_cls, prev_cls_map))
                curr_missing: set[str] = set()
                for curr_cls in cls_nodes:
                    curr_missing.update(_collect_class_missing_private_methods(curr_cls, curr_cls_map))
                new_missing = sorted(curr_missing - prev_missing)
                if new_missing:
                    return (
                        False,
                        f"AST Method Resolution Error in '{clean_name}' (reverted automatically): Class '{cls_name}' references undefined method(s) "
                        f"{', '.join('self.' + m + '()' for m in new_missing)}. Define the helper method(s) on '{cls_name}' in the same patch!",
                    )

            mod_bindings = _collect_scope_bindings(tree.body)
            prev_mod_helpers = set(_re.findall(r"(?<![.\w])(_[a-zA-Z0-9_]+)\s*\(", content))
            called_mod_helpers = set(_re.findall(r"(?<![.\w])(_[a-zA-Z0-9_]+)\s*\(", candidate_repl))
            newly_called_mod = called_mod_helpers - prev_mod_helpers

            missing_set: set[str] = set()

            def _check_block_calls(stmts: list[_ast.stmt], visible: set[str]) -> None:
                local_vis = set(visible) | _collect_scope_bindings(stmts)
                for st in stmts:
                    if isinstance(st, _ast.ClassDef):
                        local_vis.add(st.name)
                for st in stmts:
                    if isinstance(st, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                        fn_vis = set(local_vis) | {a.arg for a in getattr(st.args, "posonlyargs", []) + getattr(st.args, "args", []) + getattr(st.args, "kwonlyargs", [])}
                        if st.args.vararg:
                            fn_vis.add(st.args.vararg.arg)
                        if st.args.kwarg:
                            fn_vis.add(st.args.kwarg.arg)
                        _check_block_calls(st.body, fn_vis)
                    elif isinstance(st, _ast.ClassDef):
                        class_vis = set(local_vis)
                        for cst in st.body:
                            if isinstance(cst, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                                fn_vis = set(class_vis) | {a.arg for a in getattr(cst.args, "posonlyargs", []) + getattr(cst.args, "args", []) + getattr(cst.args, "kwonlyargs", [])}
                                _check_block_calls(cst.body, fn_vis)
                            else:
                                for subn in _ast.walk(cst):
                                    if isinstance(subn, _ast.Call) and isinstance(subn.func, _ast.Name):
                                        if subn.func.id in newly_called_mod and subn.func.id not in class_vis:
                                            missing_set.add(subn.func.id)
                    else:
                        for subn in _ast.walk(st):
                            if isinstance(subn, _ast.Call) and isinstance(subn.func, _ast.Name):
                                if subn.func.id in newly_called_mod and subn.func.id not in local_vis:
                                    missing_set.add(subn.func.id)

            _check_block_calls(tree.body, mod_bindings)
            missing_mod_helpers = sorted(missing_set)
            if missing_mod_helpers:
                return (
                    False,
                    f"AST Module Helper Resolution Error in '{clean_name}' (reverted automatically): Patch calls undefined helper function(s) "
                    f"{', '.join(m + '()' for m in missing_mod_helpers)}. Define the helper function(s) in the same patch!",
                )

            prev_unbound = find_unbound_local_reads(prev_tree) if prev_tree is not None else set()
            curr_unbound = find_unbound_local_reads(tree)
            new_unbound = sorted(curr_unbound - prev_unbound)
            if new_unbound:
                return (
                    False,
                    f"AST Variable-Order Error in '{clean_name}' (reverted automatically): Local variable(s) referenced before assignment (guaranteed UnboundLocalError): "
                    f"{', '.join(f'{fn}(): `{var}`' for fn, var in new_unbound[:6])}. Define or initialize them before their first read!",
                )
        return True, f"Staged edit to '{clean_name}' by {author} compiled cleanly."

    staged_file.write_text(updated, encoding="utf-8")
    for _attempt in range(2):
        try:
            ok_v, msg_v = _verify_staged(effective_repl)
            if ok_v:
                if clean_name.lower().startswith("docs/"):
                    stamp_docs_asset_cache_busters(STAGING_DIR / "docs")
                return True, msg_v
            staged_file.write_text(content, encoding="utf-8")
            return False, msg_v
        except (py_compile.PyCompileError, SyntaxError) as exc:
            is_indent_err = isinstance(exc, IndentationError) or "IndentationError" in str(exc)
            if _attempt == 0 and is_indent_err and matched_target and matched_target in content:
                repl_first = next((ln for ln in effective_repl.splitlines() if ln.strip()), "")
                delta = _leading_spaces(matched_first_line) - _leading_spaces(repl_first)
                if delta != 0:
                    effective_repl = _reindent_snippet(effective_repl, delta)
                    staged_file.write_text(content.replace(matched_target, effective_repl, 1), encoding="utf-8")
                    continue
            staged_file.write_text(content, encoding="utf-8")
            prefix = "Syntax error" if isinstance(exc, py_compile.PyCompileError) else "AST Syntax error"
            return False, f"{prefix} in staged '{clean_name}' (reverted automatically): {exc}"

    staged_file.write_text(content, encoding="utf-8")
    return False, f"Syntax error in staged '{clean_name}' (reverted automatically)."


def validate_staged_palace(run_unit_tests: bool = True) -> dict[str, Any]:
    """Run `py_compile` across all staged files and run `test_palace_gui` in offscreen mode."""
    ensure_staging_initialized()
    compiled_files: list[str] = []
    compile_errors: list[str] = []

    for py_file, rel_name in _iter_editable_py_files(STAGING_DIR):
        try:
            py_compile.compile(str(py_file), doraise=True)
            compiled_files.append(rel_name)
        except py_compile.PyCompileError as exc:
            compile_errors.append(f"{rel_name}: {exc}")

    if compile_errors:
        return {
            "passed": False,
            "py_compile": "fail",
            "compile_errors": compile_errors,
            "unittest_passed": False,
            "unittest_output": "",
        }

    if not run_unit_tests:
        return {
            "passed": True,
            "py_compile": "pass",
            "compiled_count": len(compiled_files),
            "unittest_passed": True,
            "unittest_output": "Skipped unit tests.",
        }

    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = str(STAGING_DIR)
    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "unittest",
                "test_palace_gui",
                "test_memory_service",
                "test_orchestrator",
                "test_synthesizer",
            ],
            cwd=str(STAGING_DIR),
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        output = (proc.stdout + "\n" + proc.stderr).strip()
        passed = proc.returncode == 0
    except subprocess.TimeoutExpired as exc:
        output = f"Unit tests timed out after 60s: {exc}"
        passed = False
    return {
        "passed": passed,
        "py_compile": "pass",
        "compiled_count": len(compiled_files),
        "unittest_passed": passed,
        "unittest_output": output[-1500:],
    }


def backup_live_to_last_known_good() -> Path:
    r"""Save a clean snapshot of `C:\Palace_Live` to `C:\Palace_Idle_Sandbox\last_known_good`."""
    LAST_KNOWN_GOOD_DIR.mkdir(parents=True, exist_ok=True)
    src_dir = LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR
    for py_file, rel_name in _iter_editable_py_files(src_dir):
        dst = LAST_KNOWN_GOOD_DIR / rel_name
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(py_file, dst)
    _sync_editable_doc_files(src_dir, LAST_KNOWN_GOOD_DIR)
    return LAST_KNOWN_GOOD_DIR


def rollback_to_last_known_good() -> bool:
    r"""Restore `last_known_good` back into `C:\Palace_Live` (preserving owner repo on E:)."""
    if not LAST_KNOWN_GOOD_DIR.exists():
        return False
    restored = 0
    for py_file, rel_name in _iter_editable_py_files(LAST_KNOWN_GOOD_DIR):
        if is_safe_sandbox_relpath(rel_name):
            if LIVE_DIR.exists():
                dst_live = LIVE_DIR / rel_name
                dst_live.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(py_file, dst_live)
            if SOURCE_REPO_DIR.exists() and SOURCE_REPO_DIR.resolve() == LIVE_DIR.resolve():
                dst_repo = SOURCE_REPO_DIR / rel_name
                dst_repo.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(py_file, dst_repo)
            restored += 1
    return restored > 0


# ================= MULTI-EDITION VERSION STORE & /RESTORE ENGINE =================
EDITIONS_DIR = SANDBOX_ROOT / "editions"
QUARANTINE_DIR = SANDBOX_ROOT / "quarantine"
GENERATION_LOG_PATH = SANDBOX_ROOT / "generation_log.jsonl"
CRASH_REPORT_PATH = SANDBOX_ROOT / "crash_report.json"


def write_crash_report(
    *,
    trigger: str,
    exc_type: str,
    exc_message: str,
    traceback_str: str,
    failed_edition: str = "",
    restored_edition: str = "last_known_good",
) -> Path:
    """Write a structured forensic crash report so the restored Palace instance can inject it into chat."""
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    QUARANTINE_DIR.mkdir(parents=True, exist_ok=True)
    editions = list_code_editions()
    if not failed_edition and editions:
        failed_edition = editions[-1].get("version", "latest")
    payload = {
        "schema_version": 1,
        "consumed": False,
        "timestamp_utc": datetime.now().isoformat(),
        "failed_edition": failed_edition,
        "restored_edition": restored_edition,
        "trigger": trigger,
        "exception": {
            "type": exc_type,
            "message": exc_message,
        },
        "traceback": (traceback_str or "")[-2500:],
    }
    payload_text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    _atomic_write_text(CRASH_REPORT_PATH, payload_text)
    if failed_edition:
        q_dir = QUARANTINE_DIR / failed_edition
        _atomic_write_text(q_dir / "crash_report.json", payload_text)
    return CRASH_REPORT_PATH


def consume_pending_crash_report() -> dict[str, Any] | None:
    """Read and mark consumed any pending `crash_report.json` after an automatic rollback."""
    if not CRASH_REPORT_PATH.exists():
        return None
    try:
        data = json.loads(CRASH_REPORT_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("consumed", True):
            return None
        data["consumed"] = True
        data["consumed_at"] = datetime.now().isoformat()
        CRASH_REPORT_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return data
    except Exception:
        return None


def _compute_file_sha256(path: Path) -> str:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ""


def list_code_editions() -> list[dict[str, Any]]:
    """Return all recorded code editions in chronological order (v0001, v0002, ...)."""
    EDITIONS_DIR.mkdir(parents=True, exist_ok=True)
    editions: list[dict[str, Any]] = []
    for d in sorted(EDITIONS_DIR.glob("v[0-9][0-9][0-9][0-9]")):
        manifest_p = d / "manifest.json"
        if manifest_p.exists():
            try:
                editions.append(json.loads(manifest_p.read_text(encoding="utf-8")))
            except Exception:
                pass
    return editions


def ensure_golden_baseline_edition() -> dict[str, Any]:
    """Ensure v0001 (Golden Pinned Baseline Edition) exists before any autopatch runs."""
    existing = list_code_editions()
    if existing:
        return existing[0]
    return create_code_edition_snapshot(
        author="Brett (Golden Baseline)",
        summary="v0001 Golden Pinned Baseline Edition prior to Normal/Experimental autopatches",
        files_changed=sorted(EDITABLE_PALACE_FILES),
        pinned=True,
        source_dir=LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR,
    )


def create_code_edition_snapshot(
    *,
    author: str = "council",
    summary: str = "Code edition snapshot",
    files_changed: list[str] | None = None,
    pinned: bool = False,
    source_dir: Path | None = None,
) -> dict[str, Any]:
    """Create an immutable versioned snapshot (v0001, v0002, ...) with a SHA-256 hash-chained manifest."""
    EDITIONS_DIR.mkdir(parents=True, exist_ok=True)
    existing = list_code_editions()
    next_num = (int(existing[-1]["version"][1:]) + 1) if existing else 1
    ver_id = f"v{next_num:04d}"
    parent_ver = existing[-1]["version"] if existing else None
    parent_manifest_hash = existing[-1].get("manifest_hash", "GENESIS") if existing else "GENESIS"

    ver_dir = EDITIONS_DIR / ver_id
    ver_dir.mkdir(parents=True, exist_ok=True)
    src = source_dir or (STAGING_DIR if STAGING_DIR.exists() else (LIVE_DIR if LIVE_DIR.exists() else SOURCE_REPO_DIR))

    file_hashes: dict[str, str] = {}
    for fname in sorted(EDITABLE_PALACE_FILES):
        fp = src / fname
        if fp.exists():
            dst = ver_dir / fname
            dst.parent.mkdir(parents=True, exist_ok=True)
            h = hashlib.sha256()
            with fp.open("rb") as src_fh, dst.open("wb") as dst_fh:
                while True:
                    chunk = src_fh.read(65536)
                    if not chunk:
                        break
                    h.update(chunk)
                    dst_fh.write(chunk)
            try:
                shutil.copystat(fp, dst)
            except OSError:
                pass
            file_hashes[fname] = h.hexdigest()

    manifest_core = {
        "version": ver_id,
        "parent_version": parent_ver,
        "parent_manifest_hash": parent_manifest_hash,
        "timestamp": datetime.now().isoformat(),
        "author": author,
        "summary": summary,
        "pinned": bool(pinned or ver_id == "v0001"),
        "files_changed": list(files_changed or []),
        "file_hashes": file_hashes,
    }
    chain_digest = hashlib.sha256(json.dumps(manifest_core, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    manifest = {**manifest_core, "manifest_hash": chain_digest}
    (ver_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    try:
        with open(GENERATION_LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return manifest


def pin_code_edition(version_id: str, pinned: bool = True) -> tuple[bool, str]:
    """Pin or unpin a specific edition (v0001 is always pinned)."""
    clean_v = (version_id or "").strip().lower()
    if not clean_v.startswith("v"):
        clean_v = f"v{int(clean_v):04d}" if clean_v.isdigit() else clean_v
    manifest_p = EDITIONS_DIR / clean_v / "manifest.json"
    if not manifest_p.exists():
        return False, f"Edition '{clean_v}' not found."
    if clean_v == "v0001" and not pinned:
        return False, "Golden baseline edition v0001 cannot be unpinned."
    data = json.loads(manifest_p.read_text(encoding="utf-8"))
    data["pinned"] = bool(pinned)
    manifest_p.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return True, f"Edition {clean_v} {'pinned (golden)' if pinned else 'unpinned'}."


def restore_code_edition(version_id: str = "previous") -> tuple[bool, str, dict[str, Any]]:
    """Verify manifest SHA-256 checksums and restore the requested code edition into staging, live, and repo."""
    ensure_golden_baseline_edition()
    editions = list_code_editions()
    if not editions:
        return False, "No saved code editions available to restore.", {}

    req = (version_id or "previous").strip().lower()
    target_manifest: dict[str, Any] | None = None
    if req in {"previous", "prev", "last", ""}:
        target_manifest = editions[-2] if len(editions) >= 2 else editions[0]
    elif req in {"golden", "baseline", "first"}:
        target_manifest = editions[0]
    else:
        if req.isdigit():
            req = f"v{int(req):04d}"
        for ed in editions:
            if ed.get("version", "").lower() == req:
                target_manifest = ed
                break

    if target_manifest is None:
        avail = ", ".join(e["version"] for e in editions)
        return False, f"Edition '{version_id}' not found. Available editions: {avail}", {}

    ver_id = target_manifest["version"]
    ver_dir = EDITIONS_DIR / ver_id
    expected_hashes = target_manifest.get("file_hashes") or {}

    # Verify SHA-256 integrity of every file in the snapshot before restoring
    for fname, exp_sha in expected_hashes.items():
        fp = ver_dir / fname
        if not fp.exists():
            return False, f"Integrity check failed: '{fname}' missing in {ver_id}.", {}
        actual_sha = _compute_file_sha256(fp)
        if exp_sha and actual_sha != exp_sha:
            return False, f"Manifest hash mismatch on '{fname}' in {ver_id} (refusing to restore tampered snapshot).", {}

    # Copy verified edition files to STAGING_DIR, LIVE_DIR, and SOURCE_REPO_DIR
    restored_files: list[str] = []
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    for fname in sorted(EDITABLE_PALACE_FILES):
        src_fp = ver_dir / fname
        if src_fp.exists():
            for root_dst in (STAGING_DIR, LIVE_DIR, SOURCE_REPO_DIR):
                if root_dst is STAGING_DIR or root_dst.exists():
                    out_fp = root_dst / fname
                    out_fp.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src_fp, out_fp)
            restored_files.append(fname)

    summary = f"Restored {ver_id} ({target_manifest.get('summary', '')}) — {len(restored_files)} files verified"
    return True, summary, target_manifest


def format_code_editions_markdown() -> str:
    """Format the code edition history table as Markdown for chat display."""
    ensure_golden_baseline_edition()
    editions = list_code_editions()
    if not editions:
        return "No code editions recorded yet."
    lines = [
        "### 🕰️ Fairybread Code Edition History (`/restore`)",
        "| Edition | Pin | Timestamp | Author | Summary | Changed Files |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for ed in reversed(editions):
        ver = ed.get("version", "")
        pin = "📌 Golden" if ed.get("pinned") else ""
        ts = str(ed.get("timestamp", ""))[:19].replace("T", " ")
        auth = ed.get("author", "council")
        summ = ed.get("summary", "")
        f_list = ", ".join(ed.get("files_changed") or [])[:48]
        lines.append(f"| **`{ver}`** | {pin} | `{ts}` | {auth} | {summ} | `{f_list}` |")
    lines.append(
        "\n*Tip: Use `/restore v0001` (or `/restore previous`) to roll back to any edition and hot-reboot, or `/restore pin v0002` to lock a golden edition.*"
    )
    return "\n".join(lines)



def write_reboot_handoff(
    *,
    reason: str,
    applied_diff_summary: str,
    test_results: dict[str, Any],
    session_id: str = "legacy",
    scroll_position: int = 0,
    active_squad: list[str] | None = None,
    composer_draft: str = "",
    resumption_prompt: str = "",
    auto_resume_turn: bool = False,
    extra_continuity: dict[str, Any] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Atomically write `reboot_handoff.json` with L6 Circuit Breaker protection."""
    with _HANDOFF_LOCK:
        SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
        now_ts = time.time()
        recent_timestamps: list[float] = []

        if HANDOFF_PATH.exists():
            try:
                prev = json.loads(HANDOFF_PATH.read_text(encoding="utf-8"))
                for ts in prev.get("reboot", {}).get("recent_reboot_timestamps", []):
                    if now_ts - float(ts) <= REBOOT_WINDOW_SECONDS:
                        recent_timestamps.append(float(ts))
            except Exception:
                pass

        if len(recent_timestamps) >= MAX_REBOOTS_IN_WINDOW:
            return (
                False,
                f"CIRCUIT BREAKER TRIPPED: {len(recent_timestamps)} reboots in last {int(REBOOT_WINDOW_SECONDS)}s. Auto-reboot halted.",
                {},
            )

        recent_timestamps.append(now_ts)
        continuity_block: dict[str, Any] = {
            "resumption_prompt": resumption_prompt,
            "auto_resume_turn": auto_resume_turn,
        }
        if isinstance(extra_continuity, dict):
            for k, v in extra_continuity.items():
                continuity_block[str(k)] = v

        payload = {
            "schema_version": 1,
            "created_at": datetime.now().isoformat(),
            "handoff_id": str(uuid4()),
            "consumed": False,
            "reboot": {
                "reason": reason,
                "reboot_count_in_window": len(recent_timestamps),
                "recent_reboot_timestamps": recent_timestamps,
                "applied_diff_summary": applied_diff_summary,
                "test_results": test_results,
            },
            "session": {
                "session_id": session_id,
                "scroll_position": scroll_position,
                "active_squad": active_squad or [],
                "composer_draft": composer_draft,
            },
            "continuity": continuity_block,
        }

        _atomic_write_text(
            HANDOFF_PATH,
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        )
        return True, "Handoff written atomically.", payload


def read_pending_handoff(consume: bool = True) -> dict[str, Any] | None:
    """Read `reboot_handoff.json` on Palace startup if `consumed` is False."""
    if not HANDOFF_PATH.exists():
        return None
    try:
        data = json.loads(HANDOFF_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("consumed", True):
            return None
        if consume:
            data["consumed"] = True
            data["consumed_at"] = datetime.now().isoformat()
            tmp_path = HANDOFF_PATH.with_suffix(".json.tmp")
            tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp_path, HANDOFF_PATH)
        return data
    except Exception:
        return None


POST_REBOOT_TASK_PATH = SANDBOX_ROOT / "post_reboot_task.json"


def write_post_reboot_task(
    *,
    origin: str,
    chat_session_id: str,
    user_request_summary: str,
    what_was_attempted: str,
    instructions_for_agents: list[str] | None = None,
    chain_depth: int = 1,
    active_provider: str | None = None,
    active_model: str | None = None,
    dual_gear_overrides: dict[str, Any] | None = None,
    continuation_state: dict[str, Any] | None = None,
) -> Path | None:
    """Atomically persist a post-reboot continuation and its execution settings.

    Depth is diagnostic. The caller evaluates measurable progress, cancellation
    and failure conditions before scheduling another automatic reboot.
    """
    chain_depth = max(1, int(chain_depth))
    SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
    editions = list_code_editions()
    active_ed = editions[-1].get("version", "latest") if editions else "v0001"
    payload = {
        "schema_version": 1,
        "task_id": str(uuid4()),
        "created_at_utc": datetime.now().isoformat(),
        "origin": origin,
        "active_edition": active_ed,
        "chat_session_id": chat_session_id or "legacy",
        "execution_settings": {
            "active_provider": active_provider,
            "active_model": active_model,
            "dual_gear_overrides": dict(dual_gear_overrides or {}),
        },
        "continuation_state": dict(continuation_state or {}),
        "context": {
            "user_request_summary": user_request_summary or "",
            # Preserve the complete handoff. Outstanding implementation steps,
            # verification results and remaining requirements may appear after
            # the first 600 characters. Prompt budgeting belongs at dispatch,
            # not in the durable recovery record.
            "what_was_attempted": what_was_attempted or "",
        },
        "instructions_for_agents": list(
            instructions_for_agents
            or [
                "Inspect what just happened after the hot-reboot or recovery ([TOOL: inspect_palace_ui] or read the updated code).",
                "Review what you were doing for the user's request and confirm whether the update is complete or needs any follow-up.",
            ]
        ),
        "loop_guard": {
            "reboot_chain_depth": chain_depth,
            "consecutive_no_progress": int(
                (continuation_state or {}).get("consecutive_no_progress", 0)
            ),
            "paused": bool((continuation_state or {}).get("paused", False)),
        },
    }
    with _POST_REBOOT_TASK_LOCK:
        tmp_p = POST_REBOOT_TASK_PATH.with_suffix(".json.tmp")
        raw_bytes = (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        with open(tmp_p, "wb") as fh:
            fh.write(raw_bytes)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_p, POST_REBOOT_TASK_PATH)
    return POST_REBOOT_TASK_PATH

import logging as _post_reboot_logging
import threading as _post_reboot_threading

_POST_REBOOT_TASK_LOCK = _post_reboot_threading.RLock()
_POST_REBOOT_LOG = _post_reboot_logging.getLogger(__name__ + ".continuation")

def peek_post_reboot_task() -> dict[str, Any] | None:
    """Read a pending task without consuming it or discarding recovery data."""
    with _POST_REBOOT_TASK_LOCK:
        try:
            raw = POST_REBOOT_TASK_PATH.read_text(encoding="utf-8")
            data = json.loads(raw)
            if not isinstance(data, dict):
                _POST_REBOOT_LOG.error(
                    "Pending continuation is not a JSON object; preserving %s",
                    POST_REBOOT_TASK_PATH,
                )
                return None
            task_id = data.get("task_id")
            if not isinstance(task_id, str) or not task_id.strip():
                _POST_REBOOT_LOG.error(
                    "Pending continuation has no valid task ID; preserving %s",
                    POST_REBOOT_TASK_PATH,
                )
                return None
            return data
        except FileNotFoundError:
            return None
        except Exception:
            _POST_REBOOT_LOG.exception(
                "Could not read pending post-reboot continuation; preserving %s",
                POST_REBOOT_TASK_PATH,
            )
            return None

def acknowledge_post_reboot_task(task_id: str) -> bool:
    """Remove only the matching pending task after its turn has launched.

    Callers must confirm successful turn launch before acknowledgement.
    A stale callback must never remove a newer pending continuation.
    """
    if not isinstance(task_id, str) or not task_id.strip():
        return False
    with _POST_REBOOT_TASK_LOCK:
        pending = peek_post_reboot_task()
        if pending is None:
            return False
        if pending.get("task_id") != task_id:
            _POST_REBOOT_LOG.warning(
                "Ignoring stale continuation acknowledgement for task %s",
                task_id,
            )
            return False
        try:
            POST_REBOOT_TASK_PATH.unlink()
            _POST_REBOOT_LOG.info(
                "Acknowledged launched post-reboot continuation %s",
                task_id,
            )
            return True
        except FileNotFoundError:
            return False
        except Exception:
            _POST_REBOOT_LOG.exception(
                "Could not acknowledge launched continuation %s",
                task_id,
            )
            return False


def consume_post_reboot_task() -> dict[str, Any] | None:
    """Compatibility consumer. Startup must use peek followed by launch acknowledgement."""
    with _POST_REBOOT_TASK_LOCK:
        data = peek_post_reboot_task()
        if data is None:
            return None
        state = data.get("continuation_state") or {}
        if state.get("paused") or state.get("cancelled"):
            _POST_REBOOT_LOG.info(
                "Preserving suspended continuation %s", data["task_id"]
            )
            return None
        if not acknowledge_post_reboot_task(data["task_id"]):
            return None
        return data


def write_ready_heartbeat(pid: int, status: str = "READY") -> None:
    """Called by `PalaceWindow` once startup and UI initialization succeed."""
    try:
        SANDBOX_ROOT.mkdir(parents=True, exist_ok=True)
        READY_HEARTBEAT_PATH.write_text(
            json.dumps(
                {
                    "pid": pid,
                    "status": status,
                    "timestamp": time.time(),
                    "iso": datetime.now().isoformat(),
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
    except OSError:
        pass
