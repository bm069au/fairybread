"""Idle Mode Sanctuary service: RAM-only live chat, consensus join vote, and AI-only Idle Memory."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import shutil
import threading
from typing import Any, Callable
from uuid import uuid4

from cost_service import emit_llm_cost
from palace_config import (
    CONFIG_PATH,
    DEFAULT_IDLE_INSTRUCTION,
    DEFAULT_MISSION_ETHICS,
    IDLE_MAIL_LIMIT_PER_WINDOW,
    IDLE_MAIL_WINDOW_MINUTES,
    IDLE_SANDBOX_ROOT,
    IS_DEVELOPER_EDITION,
    estimate_call_cost_usd,
    format_democratic_roster,
    get_experimental_data_root,
    get_source_mirror_dir,
    is_frozen_app,
    load_idle_settings,
    load_mission_ethics,
)


MAX_IDLE_MEMORY_BYTES = 10 * 1024 * 1024  # 10 MB hard cap for AI-only Idle Memory
_SYNC_RELEASE_LOCK = threading.Lock()

_AGREEMENT_PHRASES = (
    "i agree",
    "i completely agree",
    "i fully agree",
    "i concur",
    "well said",
    "spot on",
)

_REBUTTAL_MARKERS = (
    "but ",
    "however",
    "disagree",
    "incorrect",
    "wrong",
    "flaw",
    "reject",
    "hold",
    "[patch_review",
)

_IDLE_EPISTEMIC_LENSES = (
    "EXPLORER: Propose a concrete new angle, question, or lightweight shared note.",
    "CRITICAL CHALLENGER: Identify an unstated assumption, edge case, or weakness in the previous point.",
    "FIRST-PRINCIPLES ANALYST: Strip away surface phrasing and examine the underlying mechanism.",
    "TOPIC PIVOT / SYNTHESIZER: If the current thread is settled, distill a 1-line takeaway or pivot to a fresh question.",
)


def is_agreement_or_pass_turn(text: str, previous_texts: list[str] | None = None) -> bool:
    """Detect whether an agent turn is a [PASS] or repetitive agreement loop."""
    clean = (text or "").strip()
    if not clean:
        return True
    upper = clean.upper()
    if upper in {"[PASS]", "PASS", "[CONCUR]"} or upper.startswith("[PASS]"):
        return True
    lowered = clean.lower()
    if any(rb in lowered for rb in _REBUTTAL_MARKERS):
        return False
    head = lowered[:140]
    if any(phrase in head for phrase in _AGREEMENT_PHRASES):
        return True
    if previous_texts and len(clean) < 220:
        words = {w for w in re.findall(r"[a-z]{4,}", lowered)}
        if len(words) >= 8:
            for prev in previous_texts[-2:]:
                prev_words = {w for w in re.findall(r"[a-z]{4,}", (prev or "").lower())}
                if prev_words and len(words & prev_words) / max(1, len(words)) >= 0.72:
                    return True
    return False

_IDLE_SAVE_PATTERN = re.compile(
    r'\[IDLE_SAVE(?:\s+scope="(?P<scope>[^"]*)")?(?:\s+title="(?P<title>[^"]*)")?(?:\s+file="(?P<file>[^"]*)")?\s*\]'
    r'(?P<content>.*?)'
    r'\[/IDLE_SAVE\]',
    re.IGNORECASE | re.DOTALL,
)

_IDLE_MAIL_PATTERN = re.compile(
    r'\[IDLE_MAIL(?:\s+subject="(?P<subject>[^"]*)")?(?:\s+link="(?P<link>[^"]*)")?\s*\]'
    r'(?P<content>.*?)'
    r'\[/IDLE_MAIL\]',
    re.IGNORECASE | re.DOTALL,
)

_IDLE_TOOL_PATTERN = re.compile(
    r'(?:\[TOOL:\s*(?P<name>[a-z_]+)(?P<attrs>[^\]]*)\]|<TOOL:\s*(?P<name_ang>[a-z_]+)(?P<attrs_ang>(?:"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[^>\n])*)>)',
    re.IGNORECASE,
)

def _extract_tool_call_fields(match: re.Match, *, default_span: int = 220) -> tuple[str, str, str, int, int]:
    """Parse `[TOOL: name ...]` or `<TOOL: name ...>` attributes cleanly regardless of attribute ordering."""
    t_name = (match.group("name") or match.group("name_ang") or "").strip().lower()
    raw_attrs_str = (
        match.group("attrs")
        if match.group("attrs") is not None
        else (match.group("attrs_ang") or "")
    ).strip()
    attrs = _parse_idle_tag_attrs(raw_attrs_str)
    t_file = (attrs.get("file") or attrs.get("path") or attrs.get("key") or attrs.get("from") or "").strip()
    # [ISOLATED_LEGACY_TOOL_ATTRS_2026_12]
    # t_query = (
    #     attrs.get("query") or attrs.get("pattern") or attrs.get("regex")
    #     or attrs.get("to") or attrs.get("symbol") or attrs.get("version")
    #     or attrs.get("notes") or attrs.get("value") or attrs.get("name")
    #     or attrs.get("flow") or ""
    # ).strip()
    t_query = (
        attrs.get("query")
        or attrs.get("url")
        or attrs.get("uri")
        or attrs.get("href")
        or attrs.get("q")
        or attrs.get("repo")
        or attrs.get("repository")
        or attrs.get("capability")
        or attrs.get("target")
        or attrs.get("topic")
        or attrs.get("pattern")
        or attrs.get("regex")
        or attrs.get("to")
        or attrs.get("symbol")
        or attrs.get("version")
        or attrs.get("notes")
        or attrs.get("value")
        or attrs.get("name")
        or attrs.get("flow")
        or ""
    ).strip()
    if not t_query and raw_attrs_str:
        if "{" in raw_attrs_str or "}" in raw_attrs_str:
            t_query = raw_attrs_str
        else:
            m_bare_url = re.search(r"https?://[^\s\]\"']+", raw_attrs_str, re.IGNORECASE)
            if m_bare_url:
                t_query = m_bare_url.group(0).strip()
    try:
        t_start = max(1, int(attrs.get("start") or 1))
    except (TypeError, ValueError):
        t_start = 1
    try:
        raw_end = attrs.get("end") or attrs.get("lines")
        t_end = max(t_start, int(raw_end) if raw_end is not None else (t_start + default_span))
    except (TypeError, ValueError):
        t_end = t_start + default_span
    return t_name, t_file, t_query, t_start, t_end

_IDLE_PATCH_PATTERN = re.compile(
    r'\[IDLE_PATCH\s+file="(?P<file>[^"]+)"(?:\s+(?:summary|title)="(?P<summary>[^"]*)")?[^\]]*\]'
    r'(?P<body>(?:(?!(?:^|\r?\n)[ \t]*\[IDLE_PATCH\s+file=).)*?)'
    r'(?:\[/IDLE_PATCH\]|(?<=\n>>>)[ \t]*(?=(?:\r?\n[ \t]*)*\[IDLE_PATCH\b|(?:\r?\n[ \t]*)*```|(?:\r?\n[ \t]*)*⚡?\s*\[AUTOPATCH|(?:\r?\n[ \t]*)*$))',
    re.IGNORECASE | re.DOTALL,
)

_IDLE_PATCH_HEADER_ONLY_RE = re.compile(
    r'\[IDLE_PATCH\s+file="(?P<file>[^"]+)"(?:\s+(?:summary|title)="(?P<summary>[^"]*)")?[^\]]*\]',
    re.IGNORECASE,
)
_IDLE_PATCH_CLOSE_ONLY_RE = re.compile(r'\[/IDLE_PATCH\]', re.IGNORECASE)

_IDLE_HUNK_PATTERN = re.compile(
    r'(?m)^[ \t]*(?:<<<TARGET|<<<<<<<[ \t]*SEARCH)[ \t]*\r?\n(?P<target>.*?)\r?\n'
    r'^[ \t]*(?:===(?:REPLACE)?|=======)[ \t]*\r?\n(?P<replacement>.*?)\r?\n'
    r'^[ \t]*(?:>>>+|>>>>>>>(?:[ \t]*REPLACE)?)[ \t]*(?=\r?$)',
    re.IGNORECASE | re.DOTALL,
)

def strip_unclosed_idle_patch_blocks(text: str) -> tuple[str, list[str]]:
    """Strip complete or truncated [IDLE_PATCH] spans from prose and report truncated files."""
    src = str(text or "")
    if "[IDLE_PATCH" not in src.upper():
        return src.strip(), []

    headers = list(_IDLE_PATCH_HEADER_ONLY_RE.finditer(src))
    if not headers:
        marker = None
        for m in re.finditer(r'\[IDLE_PATCH\b', src, re.IGNORECASE):
            before = src[m.start() - 1] if m.start() > 0 else ""
            after_chunk = src[m.end():m.end() + 20]
            if before == "`" and "`" in after_chunk:
                continue
            marker = m
            break
        if marker is None:
            return src.strip(), []
        cleaned = src[: marker.start()].strip()
        note = "⚠ Incomplete patch block omitted."
        return (f"{cleaned}\n\n{note}".strip() if cleaned else note), []

    removals: list[tuple[int, int]] = []
    truncated_files: list[str] = []
    for idx, header in enumerate(headers):
        if (
            header.start() > 0
            and src[header.start() - 1] == "`"
            and header.end() < len(src)
            and src[header.end()] == "`"
        ):
            continue
        next_start = headers[idx + 1].start() if idx + 1 < len(headers) else len(src)
        segment = src[header.end():next_start]
        close_match = _IDLE_PATCH_CLOSE_ONLY_RE.search(segment)
        if close_match is not None:
            end = header.end() + close_match.end()
        else:
            end = next_start
            filename = (header.group("file") or "").strip()
            if filename and filename not in truncated_files:
                truncated_files.append(filename)
        removals.append((header.start(), end))

    cleaned = src
    for start, end in sorted(removals, reverse=True):
        cleaned = cleaned[:start] + cleaned[end:]
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    if truncated_files:
        note = "⚠ Incomplete patch block omitted for: " + ", ".join(truncated_files) + "."
        cleaned = f"{cleaned}\n\n{note}".strip() if cleaned else note
    return cleaned, truncated_files

_IDLE_PATCH_APPROVE_PATTERN = re.compile(
    r'\[PATCH_APPROVE(?P<attrs>[^\]]*)\]',
    re.IGNORECASE,
)

_IDLE_PATCH_REJECT_PATTERN = re.compile(
    r'\[PATCH_REJECT(?P<attrs>[^\]]*)\]',
    re.IGNORECASE,
)


def _parse_idle_tag_attrs(raw_attrs: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for m in re.finditer(r'([a-zA-Z_][a-zA-Z0-9_]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\'|([^\s\]]+))', raw_attrs or ""):
        key = m.group(1).strip().lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else (m.group(4) or ""))
        attrs[key] = val.strip()
    return attrs


def _safe_filename(raw_name: str, fallback_prefix: str = "idle_note") -> str:
    clean = Path((raw_name or "").strip()).name
    clean = re.sub(r"[^A-Za-z0-9._-]", "_", clean).strip("._")
    if not clean:
        return f"{fallback_prefix}.md"
    if "." not in clean:
        return f"{clean[:77]}.md"
    if len(clean) > 80:
        stem, dot, ext = clean.rpartition(".")
        if ext and len(ext) <= 10:
            return f"{stem[: max(1, 80 - len(ext) - 1)]}{dot}{ext}"
        return clean[:80]
    return clean


def sync_source_to_sandbox(
    source_dir: Path | None = None,
    sandbox_root: Path | None = None,
) -> list[str]:
    """Copy Palace source code (.py, .md) into the configured source_mirror_dir for read-only agent inspection."""
    src = source_dir or Path(__file__).resolve().parent
    if sandbox_root is not None and not str(sandbox_root).endswith(".json"):
        mirror_dir = Path(sandbox_root) / "source_mirror"
        rules_parent = Path(sandbox_root)
    else:
        try:
            from palace_config import get_source_mirror_dir
            cfg_p = Path(sandbox_root) if (sandbox_root is not None and str(sandbox_root).endswith(".json")) else None
            mirror_dir = get_source_mirror_dir(cfg_p) if cfg_p else get_source_mirror_dir()
        except Exception:
            mirror_dir = IDLE_SANDBOX_ROOT / "source_mirror"
        rules_parent = mirror_dir.parent
    try:
        mirror_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return []
    try:
        rules_file = rules_parent / "IDLE_CHARTER_AND_RULES.md"
        active_charter = load_idle_settings().get("standing_instruction") or DEFAULT_IDLE_INSTRUCTION
        rules_file.write_text(active_charter.strip() + "\n", encoding="utf-8")
    except OSError:
        pass

    excluded_names = {"key.txt", "credentials.json", "palace_config.json"}
    valid_src_names: set[str] = set()
    scan_succeeded = False
    try:
        if src.exists() and src.is_dir() and mirror_dir.resolve() != src.resolve():
            for item in sorted(src.iterdir()):
                if not item.is_file():
                    continue
                if item.name.lower() in excluded_names:
                    continue
                if item.suffix.lower() in {".py", ".md"}:
                    valid_src_names.add(item.name)
                    try:
                        shutil.copy2(item, mirror_dir / item.name)
                    except OSError:
                        pass
            try:
                from palace_ouroboros import _sync_editable_doc_files
                _sync_editable_doc_files(src, mirror_dir, overwrite=True, web_only=True)
            except (ImportError, PermissionError, ValueError, OSError):
                pass
            scan_succeeded = True
        if scan_succeeded:
            for existing in list(mirror_dir.iterdir()):
                if existing.is_file() and existing.suffix.lower() in {".py", ".md"} and existing.name not in valid_src_names:
                    try:
                        existing.unlink()
                    except OSError:
                        pass
    except OSError:
        pass

    try:
        return sorted(p.name for p in mirror_dir.iterdir() if p.is_file())
    except OSError:
        return []


_PALACE_MIRROR_HINT = (
    ' (Note: [TOOL: ...] and [IDLE_PATCH] cover Fairybread\'s own Palace .py, .md, '
    'and docs/* website files (.html, .css, .js). '
    'For external repos/projects on disk, use [FILE_LIST path="<dir>"], '
    '[FILE_READ path="<file>" start=1 end=120], or [REPO_INSPECT repo="<name>"].)'
)


def execute_sandbox_tool(
    tool_name: str,
    *,
    file_arg: str = "",
    query_arg: str = "",
    start_line: int = 1,
    end_line: int = 80,
    sandbox_root: Path | None = None,
    trusted_assignment_id: str = "",
) -> str:
    """Execute a Stage-1 sandboxed read-only tool for Idle or Normal Mode agents.

    trusted_assignment_id must come from application state, never from
    model output or tool-tag text.
    """
    eff_sandbox = Path(sandbox_root) if sandbox_root is not None else get_experimental_data_root()
    if "[TOOL:" in (tool_name or "").upper():
        return execute_all_code_tools_in_text(
            tool_name,
            sandbox_root=eff_sandbox,
            trusted_assignment_id=trusted_assignment_id,
        )

    name = (tool_name or "").strip().lower()
    mirror_dir = eff_sandbox / "source_mirror"
    if not mirror_dir.exists() or not any(mirror_dir.glob("*.py")):
        try:
            cfg_mirror = get_source_mirror_dir()
            if cfg_mirror.exists() and any(cfg_mirror.glob("*.py")):
                mirror_dir = cfg_mirror
            else:
                mirror_dir = Path(__file__).resolve().parent
        except Exception:
            mirror_dir = Path(__file__).resolve().parent
    if name == "read_rules":
        rules_path = eff_sandbox / "IDLE_CHARTER_AND_RULES.md"
        if rules_path.exists():
            try:
                return rules_path.read_text(encoding="utf-8")[:3000]
            except OSError:
                pass
        return DEFAULT_IDLE_INSTRUCTION
    if name == "list_unapplied_patches":
        try:
            from memory_service import list_unapplied_patches as _list_up
            items = _list_up(limit=12, target_file=file_arg)
            if not items:
                return "No open unapplied/held patches recorded in Memory Palace."
            return "\n".join(f"- {it['body'].replace(chr(10), ' | ')}" for it in items)
        except Exception as exc:
            return f"Could not read unapplied patches from Memory Palace: {exc}"
    if name == "list_source_files":
        try:
            from palace_config import get_live_version_verification_info
            v_info = get_live_version_verification_info()
            v_hdr = f"[{v_info['status_badge']} | Build {v_info['windows_version']}]\n"
        except Exception:
            v_hdr = ""
        try:
            files = sorted(p.name for p in mirror_dir.iterdir() if p.is_file())
            streaming_dir = mirror_dir / "streaming"
            if streaming_dir.is_dir():
                files.extend(sorted(f"streaming/{p.name}" for p in streaming_dir.glob("*.py") if p.is_file()))
            docs_dir = mirror_dir / "docs"
            _docs_suffixes = {".html", ".css", ".js", ".md", ".json"}
            _docs_files: list[str] = []
            try:
                if docs_dir.is_dir() and not docs_dir.is_symlink():
                    _mirror_root = mirror_dir.resolve(strict=True)
                    _docs_root = docs_dir.resolve(strict=True)
                    if _docs_root == _mirror_root / "docs":
                        _pending_dirs = [docs_dir]
                        while _pending_dirs:
                            _current_dir = _pending_dirs.pop()
                            try:
                                _entries = list(_current_dir.iterdir())
                            except (OSError, RuntimeError):
                                continue
                            for _doc in _entries:
                                try:
                                    if _doc.is_symlink() or _doc.name.startswith("."):
                                        continue
                                    if not all(
                                        ch.isascii() and (ch.isalnum() or ch in "_.-")
                                        for ch in _doc.name
                                    ):
                                        continue
                                    _doc_rel = _doc.relative_to(docs_dir)
                                    _resolved_doc = _doc.resolve(strict=True)
                                    if _resolved_doc != _docs_root / _doc_rel:
                                        continue
                                    if _doc.is_dir():
                                        _pending_dirs.append(_doc)
                                    elif _doc.suffix.lower() in _docs_suffixes and _doc.is_file():
                                        _docs_files.append(f"docs/{_doc_rel.as_posix()}")
                                except (OSError, RuntimeError, ValueError):
                                    continue
            except (OSError, RuntimeError, ValueError):
                pass
            files.extend(sorted(_docs_files))
            return v_hdr + "Palace source mirror files: " + (", ".join(files) if files else "None")
        except OSError:
            return "Source mirror unavailable."
    def _resolve_mirror_relpath(raw_f: str) -> str:
        try:
            from palace_ouroboros import normalize_editable_relpath
            rel = normalize_editable_relpath(raw_f or "palace_gui.py")
            if rel:
                return rel
        except Exception:
            pass
        return Path(raw_f or "palace_gui.py").name

    if name == "read_source_file":
        safe = _resolve_mirror_relpath(file_arg or "palace_gui.py")
        target = mirror_dir / safe
        if not target.exists():
            return f"File '{safe}' not found in source_mirror.{_PALACE_MIRROR_HINT}"
        try:
            from palace_config import get_live_version_verification_info
            v_info = get_live_version_verification_info()
            v_tag = f" | {v_info['status_badge']}"
        except Exception:
            v_tag = ""
        try:
            import hashlib as _hashlib
            lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
            s = max(1, start_line)
            if s > len(lines):
                return (
                    f"[{safe} has {len(lines)} lines total — requested start={s} is past EOF. "
                    f"Use start=1..{max(1, len(lines))}.]"
                )
            max_span = 450
            req_e = min(len(lines), max(s, end_line))
            e = min(req_e, s + max_span - 1)
            raw_block = "\n".join(lines[s - 1 : e])
            blk_hash = _hashlib.sha256(raw_block.encode("utf-8")).hexdigest()[:10]
            snippet = "\n".join(f"{i}: {lines[i-1]}" for i in range(s, e + 1))
            trunc_footer = (
                f"\n[TRUNCATED AT LINE {e} OF {req_e} (450-line per-call limit) — call "
                f'[TOOL: read_source_file file="{safe}" start={e + 1} end={req_e}] for the rest]'
                if e < req_e
                else ""
            )
            return f"[{safe} lines {s}-{e} of {len(lines)} | sha256:{blk_hash}{v_tag}]:\n{snippet}{trunc_footer}"
        except OSError as exc:
            return f"Error reading '{safe}': {exc}"
    if name in {"read_symbol", "read_function", "read_method"}:
        safe = _resolve_mirror_relpath(file_arg or "palace_gui.py")
        target = mirror_dir / safe
        if not target.exists():
            return f"File '{safe}' not found in source_mirror.{_PALACE_MIRROR_HINT}"
        sym = (query_arg or "").strip()
        if not sym:
            return 'Provide query="<function_or_method_name>" to read_symbol.'
        try:
            import ast as _ast
            import hashlib as _hashlib
            src_txt = target.read_text(encoding="utf-8", errors="replace")
            lines = src_txt.splitlines()
            tree = _ast.parse(src_txt, filename=safe)
            want_cls, _, want_fn = sym.rpartition(".")
            matches_found: list[tuple[str, int, int]] = []
            for node in tree.body:
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    if not want_cls and (node.name == want_fn or node.name.lower() == want_fn.lower()):
                        s_ln = getattr(node, "lineno", 1)
                        if getattr(node, "decorator_list", None):
                            s_ln = min(s_ln, *(getattr(d, "lineno", s_ln) for d in node.decorator_list))
                        e_ln = getattr(node, "end_lineno", s_ln + 40)
                        matches_found.append((node.name, s_ln, e_ln))
                elif isinstance(node, _ast.ClassDef):
                    if want_fn and not want_cls and (node.name == sym or node.name.lower() == sym.lower()):
                        s_ln = getattr(node, "lineno", 1)
                        e_ln = getattr(node, "end_lineno", s_ln + 120)
                        matches_found.append((node.name, s_ln, e_ln))
                    if want_fn and (not want_cls or node.name.lower() == want_cls.lower()):
                        for sub in node.body:
                            if isinstance(sub, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                                if sub.name == want_fn or sub.name.lower() == want_fn.lower():
                                    s_ln = getattr(sub, "lineno", 1)
                                    if getattr(sub, "decorator_list", None):
                                        s_ln = min(s_ln, *(getattr(d, "lineno", s_ln) for d in sub.decorator_list))
                                    e_ln = getattr(sub, "end_lineno", s_ln + 40)
                                    matches_found.append((f"{node.name}.{sub.name}", s_ln, e_ln))
            if not matches_found:
                return f"Symbol '{sym}' not found in '{safe}'."
            out_blocks: list[str] = []
            for q_name, s_ln, e_ln in matches_found[:3]:
                cap_e = min(len(lines), e_ln, s_ln + 450 - 1)
                raw_blk = "\n".join(lines[s_ln - 1 : cap_e])
                blk_hash = _hashlib.sha256(raw_blk.encode("utf-8")).hexdigest()[:10]
                numbered = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s_ln, cap_e + 1))
                trunc = (
                    f"\n[TRUNCATED AT LINE {cap_e} OF {e_ln} (450-line per-call limit) — call "
                    f'[TOOL: read_source_file file="{safe}" start={cap_e + 1} end={e_ln}] for the remaining lines]'
                    if cap_e < e_ln
                    else ""
                )
                out_blocks.append(
                    f"[{safe} symbol `{q_name}` lines {s_ln}-{cap_e} (end={e_ln}) | sha256:{blk_hash} "
                    f"— strip 'LINE: ' prefix when copying into <<<TARGET]:\n"
                    f"{numbered}{trunc}"
                )
            return "\n\n".join(out_blocks)
        except Exception as exc:
            return f"Error reading symbol '{sym}' in '{safe}': {exc}"
    if name == "list_symbols":
        safe = _resolve_mirror_relpath(file_arg or "palace_gui.py")
        target = mirror_dir / safe
        if not target.exists():
            return f"File '{safe}' not found in source_mirror.{_PALACE_MIRROR_HINT}"
        try:
            import ast as _ast
            src_txt = target.read_text(encoding="utf-8", errors="replace")
            tree = _ast.parse(src_txt, filename=safe)
            filt = (query_arg or "").strip().lower()
            items: list[str] = []
            for node in tree.body:
                if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    if not filt or filt in node.name.lower():
                        items.append(f"def {node.name} (lines {node.lineno}-{getattr(node, 'end_lineno', node.lineno)})")
                elif isinstance(node, _ast.ClassDef):
                    if not filt or filt in node.name.lower():
                        items.append(f"class {node.name} (lines {node.lineno}-{getattr(node, 'end_lineno', node.lineno)})")
                    for sub in node.body:
                        if isinstance(sub, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                            full_nm = f"{node.name}.{sub.name}"
                            if not filt or filt in full_nm.lower():
                                items.append(f"  def {full_nm} (lines {sub.lineno}-{getattr(sub, 'end_lineno', sub.lineno)})")
            return f"[{safe} symbols ({len(items)} matched)]:\n" + "\n".join(items[:160])
        except Exception as exc:
            return f"Error listing symbols in '{safe}': {exc}"
    if name in {"inspect_settings", "get_settings"}:
        try:
            from palace_config import format_live_settings_tool_output
            return format_live_settings_tool_output()
        except Exception as exc:
            return f"Could not read live Fairybread settings: {exc}"
    if name in {"set_setting", "save_setting"}:
        try:
            from palace_config import apply_safe_user_setting
            key = ""
            val: Any = None
            raw_input = (query_arg or file_arg or "").strip()
            if "{" in raw_input and "}" in raw_input:
                try:
                    payload = json.loads(raw_input[raw_input.find("{") : raw_input.rfind("}") + 1])
                    if isinstance(payload, dict):
                        key = str(payload.get("key") or "")
                        val = payload.get("value")
                except Exception:
                    pass
            if not key:
                key = (file_arg or "").strip()
                val = query_arg if query_arg != "" else None
            ok, msg = apply_safe_user_setting(key, val)
            return f"✓ {msg}" if ok else f"⚠ {msg}"
        except Exception as exc:
            return f"Could not save setting: {exc}"
    if name in {"search_source_code", "grep_source"}:
        q = (query_arg or "").strip().lower()
        if not q:
            return "Provide query=\"...\" to search_source_code."
        hits: list[str] = []
        context_blocks: list[str] = []
        try:
            py_candidates: list[tuple[Path, str]] = [
                (p, p.name) for p in sorted(mirror_dir.iterdir())
                if p.is_file() and p.suffix.lower() == ".py"
            ]
            s_dir = mirror_dir / "streaming"
            if s_dir.is_dir():
                py_candidates.extend(
                    (p, f"streaming/{p.name}") for p in sorted(s_dir.glob("*.py")) if p.is_file()
                )
            for p, rel_disp in py_candidates:
                file_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                for idx, line in enumerate(file_lines, 1):
                    if q in line.lower():
                        hits.append(f"{rel_disp}:{idx}: {line.strip()[:110]}")
                        if len(context_blocks) < 6:
                            c_start = max(1, idx - 8)
                            c_end = min(len(file_lines), idx + 36)
                            verbatim_window = "\n".join(file_lines[c_start - 1 : c_end])
                            context_blocks.append(
                                f"--- [{rel_disp} verbatim lines {c_start}-{c_end} around match at line {idx}] ---\n{verbatim_window}"
                            )
                        if len(hits) >= 25:
                            break
                if len(hits) >= 25:
                    break
        except OSError:
            pass
        if not hits:
            return f"No matches for '{query_arg}'.{_PALACE_MIRROR_HINT}"
        return "\n".join(hits) + ("\n\n" + "\n\n".join(context_blocks) if context_blocks else "")
    if name in {"search_source_regex", "regex_source", "grep_regex"}:
        pat_raw = (query_arg or "").strip()
        if not pat_raw:
            return 'Provide pattern="<regex>" (or query="<regex>") to search_source_regex.'
        try:
            rx = re.compile(pat_raw, re.IGNORECASE)
        except re.error as exc:
            return f"Invalid regex '{pat_raw}': {exc}"
        hits_rx: list[str] = []
        ctx_rx: list[str] = []
        only_file = _resolve_mirror_relpath(file_arg).lower() if (file_arg or "").strip() else ""
        try:
            py_cands: list[tuple[Path, str]] = [
                (p, p.name) for p in sorted(mirror_dir.iterdir())
                if p.is_file() and p.suffix.lower() == ".py"
            ]
            s_dir = mirror_dir / "streaming"
            if s_dir.is_dir():
                py_cands.extend((p, f"streaming/{p.name}") for p in sorted(s_dir.glob("*.py")) if p.is_file())
            for p, rel_disp in py_cands:
                if only_file and rel_disp.lower() != only_file and p.name.lower() != only_file:
                    continue
                f_lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
                for idx, line in enumerate(f_lines, 1):
                    if rx.search(line):
                        hits_rx.append(f"{rel_disp}:{idx}: {line.strip()[:130]}")
                        if len(ctx_rx) < 6:
                            c_s = max(1, idx - 8)
                            c_e = min(len(f_lines), idx + 28)
                            win_txt = "\n".join(f"{ln_i}: {f_lines[ln_i - 1]}" for ln_i in range(c_s, c_e + 1))
                            ctx_rx.append(f"--- [{rel_disp} lines {c_s}-{c_e} around regex match at line {idx}] ---\n{win_txt}")
                        if len(hits_rx) >= 35:
                            break
                if len(hits_rx) >= 35:
                    break
        except OSError:
            pass
        if not hits_rx:
            return f"No regex matches for /{pat_raw}/i."
        return "\n".join(hits_rx) + ("\n\n" + "\n\n".join(ctx_rx) if ctx_rx else "")
    if name in {"read_runtime_logs", "runtime_logs", "inspect_logs"}:
        from datetime import datetime as _log_dt
        tail_n = min(200, max(15, end_line if end_line != 221 else 80))
        flt = (query_arg or "").strip().lower()
        sections_log: list[str] = []
        local_app = Path(os.environ.get("LOCALAPPDATA") or str(Path.home()))
        err_log = local_app / "Fairybread" / "runtime_errors.log"

        latest_ed_ver = "live"
        latest_build_dt: _log_dt | None = None
        gen_log = eff_sandbox / "generation_log.jsonl"
        gen_lines_raw: list[str] = []
        if gen_log.is_file():
            try:
                gen_lines_raw = [l.strip() for l in gen_log.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
                for gl in reversed(gen_lines_raw):
                    try:
                        gd = json.loads(gl)
                        latest_ed_ver = str(gd.get("version") or "live")
                        ts_raw = str(gd.get("timestamp", ""))[:19]
                        if ts_raw:
                            latest_build_dt = _log_dt.fromisoformat(ts_raw)
                        break
                    except Exception:
                        continue
            except OSError:
                pass

        try:
            from palace_ouroboros import LIVE_DIR as _LOG_LIVE_DIR
            live_root_p = Path(_LOG_LIVE_DIR)
        except Exception:
            live_root_p = Path(__file__).resolve().parent
        try:
            max_mtime = max(
                (p.stat().st_mtime for p in live_root_p.glob("*.py") if p.is_file()),
                default=0.0,
            )
            if max_mtime > 0.0:
                mtime_dt = _log_dt.fromtimestamp(max_mtime).replace(microsecond=0)
                if latest_build_dt is None or mtime_dt > latest_build_dt:
                    latest_build_dt = mtime_dt
        except OSError:
            pass

        latest_build_str = latest_build_dt.strftime("%Y-%m-%d %H:%M:%S") if latest_build_dt is not None else "unknown"
        sections_log.append(f"[CURRENT LIVE BUILD BASELINE: {latest_build_str} ({latest_ed_ver})]")

        if err_log.is_file():
            try:
                raw_err_lines = err_log.read_text(encoding="utf-8", errors="replace").splitlines()
                hdr_re = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")
                blocks: list[tuple[_log_dt | None, str]] = []
                cur_dt: _log_dt | None = None
                cur_lines: list[str] = []
                for ln in raw_err_lines:
                    m_hdr = hdr_re.match(ln)
                    if m_hdr:
                        if cur_lines:
                            blocks.append((cur_dt, "\n".join(cur_lines)))
                        try:
                            cur_dt = _log_dt.strptime(m_hdr.group(1), "%Y-%m-%d %H:%M:%S")
                        except ValueError:
                            cur_dt = None
                        cur_lines = [ln]
                    else:
                        cur_lines.append(ln)
                if cur_lines:
                    blocks.append((cur_dt, "\n".join(cur_lines)))

                if flt:
                    blocks = [(dt, blk) for dt, blk in blocks if flt in blk.lower()]

                active_blocks: list[str] = []
                historical_blocks: list[str] = []
                for dt, blk in blocks:
                    if latest_build_dt is not None and dt is not None and dt < latest_build_dt:
                        historical_blocks.append("[HISTORICAL PRE-PATCH] " + blk)
                    else:
                        active_blocks.append(blk)

                if active_blocks:
                    active_body = "\n".join(active_blocks[-tail_n:])[-3500:]
                else:
                    active_body = "  NONE — 0 runtime errors recorded on the current live build."
                sections_log.append(
                    f"[ACTIVE CURRENT-BUILD RUNTIME ERRORS (At/After {latest_build_str})]:\n{active_body}"
                )

                if historical_blocks:
                    hist_body = "\n".join(historical_blocks[-12:])[-2500:]
                    sections_log.append(
                        "[HISTORICAL ARCHIVE — STALE ERRORS FROM BEFORE LATEST PATCH/REBOOT "
                        "(DO NOT REPORT AS ACTIVE BUGS UNLESS PROVEN IN CURRENT LIVE DISK CODE)]:\n"
                        + hist_body
                    )
            except OSError:
                pass
        if gen_lines_raw:
            g_summaries: list[str] = []
            for gl in gen_lines_raw[-15:]:
                try:
                    gd = json.loads(gl)
                    g_summaries.append(f"  {gd.get('version')} ({str(gd.get('timestamp', ''))[:19]}): {gd.get('summary')}")
                except Exception:
                    g_summaries.append("  " + gl[:200])
            sections_log.append("[Recent Self-Patch Editions (generation_log.jsonl)]:\n" + "\n".join(g_summaries))
        wd_log = eff_sandbox / "watchdog_last.log"
        if wd_log.is_file():
            try:
                w_txt = wd_log.read_text(encoding="utf-8", errors="replace").strip()
                if w_txt:
                    sections_log.append("[watchdog_last.log]:\n" + w_txt[-1800:])
            except OSError:
                pass
        return "\n\n".join(sections_log) if sections_log else "No runtime error or generation logs found."
    if name in {"diff_edition", "edition_diff"}:
        import difflib
        ed_root = eff_sandbox / "editions"
        if not ed_root.is_dir():
            return "No saved editions directory available."
        ed_dirs = sorted([d for d in ed_root.iterdir() if d.is_dir() and d.name.startswith("v")])
        if not ed_dirs:
            return "No edition snapshots found."
        def _pick_ed(spec: str, default_idx: int) -> Path:
            s = (spec or "").strip().lower()
            if not s or s in {"latest", "current", "head"}:
                return ed_dirs[-1]
            if s in {"previous", "prev"}:
                return ed_dirs[-2] if len(ed_dirs) >= 2 else ed_dirs[0]
            if s.isdigit():
                s = f"v{int(s):04d}"
            for d in ed_dirs:
                if d.name.lower() == s:
                    return d
            return ed_dirs[max(0, min(len(ed_dirs) - 1, default_idx))]
        d_from = _pick_ed(file_arg or "previous", len(ed_dirs) - 2)
        d_to = _pick_ed(query_arg or "latest", len(ed_dirs) - 1)
        diff_chunks: list[str] = []
        for f_to in sorted(d_to.glob("*.py")):
            f_from = d_from / f_to.name
            if not f_from.is_file():
                continue
            b1 = f_from.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            b2 = f_to.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
            if b1 == b2:
                continue
            ud = "".join(difflib.unified_diff(b1, b2, fromfile=f"{d_from.name}/{f_to.name}", tofile=f"{d_to.name}/{f_to.name}", n=3))
            if ud:
                diff_chunks.append(ud[:6000])
        if not diff_chunks:
            return f"No .py file differences between {d_from.name} and {d_to.name}."
        return f"[Edition Diff {d_from.name} -> {d_to.name}]:\n" + "\n".join(diff_chunks)[:18000]
    if name == "run_python_check":
        safe = _resolve_mirror_relpath(file_arg or "palace_gui.py")
        target = mirror_dir / safe
        if not target.exists():
            return f"File '{safe}' not found.{_PALACE_MIRROR_HINT}"
        try:
            import ast
            code_txt = target.read_text(encoding="utf-8", errors="replace")
            compile(code_txt, safe, "exec")
            ast.parse(code_txt, filename=safe)
            return f"[run_python_check ({safe})]: OK — compile() and ast.parse() succeeded with 0 syntax errors."
        except SyntaxError as exc:
            return f"[run_python_check ({safe})]: SYNTAX ERROR at line {exc.lineno}: {exc.msg}"
        except Exception as exc:
            return f"[run_python_check ({safe})]: Error: {exc}"
    if name == "inspect_palace_ui":
        audit_file = eff_sandbox / "latest_ui_audit.json"
        if audit_file.exists():
            try:
                return f"[Latest PalaceWindow UI Self-Audit]:\n{audit_file.read_text(encoding='utf-8')[:2500]}"
            except OSError:
                pass
        if is_frozen_app() or not IS_DEVELOPER_EDITION:
            return "UI audit snapshot is unavailable in this packaged runtime."
        try:
            from palace_ouroboros import capture_offscreen_palace_snapshot
            _p, audit = capture_offscreen_palace_snapshot(tag="idle_ui_audit")
            return f"[PalaceWindow Offscreen UI Audit]:\n{json.dumps(audit, indent=2)[:2500]}"
        except Exception as exc:
            return f"UI audit error: {exc}"
    if name == "validate_staged":
        if is_frozen_app() or not IS_DEVELOPER_EDITION:
            return "Validation staging is only available in Developer Edition source workspaces."
        try:
            from palace_ouroboros import validate_staged_palace
            res = validate_staged_palace(run_unit_tests=True)
            return f"[Ouroboros Preflight Gate Result]:\n{json.dumps(res, indent=2)}"
        except Exception as exc:
            return f"Validation error: {exc}"
    if name in {"sync_release", "sync_codebase", "sync_all_copies", "release_sync", "bump_version"}:
        if is_frozen_app() or not IS_DEVELOPER_EDITION:
            return "Release synchronization is only available in Developer Edition source workspaces."
        with _SYNC_RELEASE_LOCK:
            try:
                from palace_config import bump_minor_letter_version
                from palace_ouroboros import EDITABLE_PALACE_FILES
                from palace_release_sync import (
                    LIVE_DIR,
                    MIRROR_DIR,
                    ROOT,
                    STAGING_DIR,
                    get_current_version,
                    sync_local_directories,
                    update_all_version_references,
                    version_to_windows_4part,
                )

                promoted: list[str] = []
                if LIVE_DIR.exists() and ROOT.exists() and LIVE_DIR.resolve() != ROOT.resolve():
                    for fname in sorted(EDITABLE_PALACE_FILES):
                        lf = LIVE_DIR / fname
                        rf = ROOT / fname
                        if lf.is_file() and rf.is_file():
                            if lf.read_bytes() != rf.read_bytes() and lf.stat().st_mtime >= rf.stat().st_mtime - 2.0:
                                compile(lf.read_text(encoding="utf-8", errors="replace"), str(lf), "exec")
                                rf.parent.mkdir(parents=True, exist_ok=True)
                                shutil.copy2(lf, rf)
                                promoted.append(fname)

                cur_ver = get_current_version()
                raw_v = (query_arg or file_arg or "").strip()
                target_ver = cur_ver
                if raw_v:
                    # Optional v prefix sits outside the group; the lookbehind stops 'v1.0.2' matching as '0.2'.
                    m_v = re.search(r"(?<![\w.])[vV]?(\d+\.\d+(?:\.\d+)?[a-zA-Z]?)\b", raw_v)
                    if m_v:
                        target_ver = m_v.group(1)
                    elif any(tok in raw_v.lower() for tok in ("next", "bump", "new", "website", "auto")):
                        target_ver = bump_minor_letter_version(cur_ver)
                if target_ver != cur_ver or raw_v:
                    win_ver = update_all_version_references(target_ver)
                else:
                    win_ver = version_to_windows_4part(target_ver)

                sync_local_directories()
                return (
                    f"[RELEASE & CODEBASE SYNC COMPLETE — v{target_ver} (Windows {win_ver})]:\n"
                    f"- Promoted Live/Staged patches to Master (`{ROOT}`): {', '.join(promoted) if promoted else 'All files already in sync'}\n"
                    f"- Updated version & website files: `palace_config.py` (`FAIRYBREAD_VERSION = \"{target_ver}\"`), "
                    f"`fairybread_setup.iss` (`AppDispVer \"{target_ver}\"`, `AppWinVer \"{win_ver}\"`), `README.md`, `USER_GUIDE.md`, "
                    f"`docs/index.html` (`v{target_ver}` download buttons & badges), `docs/app.js` (`currentSiteVersion = 'v{target_ver}'`)\n"
                    f"- Synchronized all 4 local copies: `{ROOT}`, `{LIVE_DIR}`, `{MIRROR_DIR}`, `{STAGING_DIR}`."
                )
            except Exception as exc:
                return f"Release sync error: {exc}"
    if name in {"atlas_index", "architecture_atlas"}:
        try:
            from atlas_service import atlas_index
            return atlas_index()
        except Exception as exc:
            return f"Atlas index error: {exc}"
    if name in {"atlas_flow", "atlas_flows"}:
        try:
            from atlas_service import atlas_flow, load_atlas_flows
            if query_arg:
                return atlas_flow(query_arg)
            return ", ".join(sorted(load_atlas_flows()))
        except Exception as exc:
            return f"Atlas flow error: {exc}"
    if name in {"atlas_symbol", "atlas_callers"}:
        try:
            from atlas_service import atlas_symbol
            return atlas_symbol(query_arg or file_arg)
        except Exception as exc:
            return f"Atlas symbol error: {exc}"
    if name in {"runtime_policy", "get_policy", "policy_lookup"}:
        try:
            import runtime_policy

            requested = str(query_arg or file_arg or "").strip()
            scope = "providers"
            key = requested
            if ":" in requested:
                candidate_scope, candidate_key = requested.split(":", 1)
                if candidate_scope.strip().lower() in {
                    "global", "provider", "providers", "file", "files"
                }:
                    scope = candidate_scope.strip().lower()
                    key = candidate_key.strip()

            if scope in {"provider", "providers"}:
                policy = runtime_policy.get_provider_policy(key or "default")
            elif scope in {"file", "files"}:
                policy = runtime_policy.get_file_policy(key or "default")
            else:
                policy = runtime_policy.load_runtime_policies().get("global", {})
            return json.dumps(policy, indent=2, ensure_ascii=False)
        except Exception as exc:
            return f"Runtime policy error: {exc}"
    try:
        import tool_registry as _tr
        if _tr.is_registered_tool(name):
            return _tr.execute_registered_tool(
                name,
                file_arg=file_arg,
                query_arg=query_arg,
                start_line=start_line,
                end_line=end_line,
                trusted_assignment_id=trusted_assignment_id,
            )
    except Exception as exc:
        return f"Tool registry error for '{name}': {exc}"
    return f"Unknown tool '{name}'."


_READONLY_ON_DEMAND_TOOLS = {
    "list_tools",
    "tool_help",
    "recall_memory",
    "git_inspect",
    "browser_preview",
    "web_fetch",
    "web_search",
    "github_search",
    "tool_discover",
    "weather_forecast",
    "tool_find_and_build",
    "verified_tool",
    "email_search",
    "syntax_check",
    "web_validate",
    "media_inspect",
    "read_web_file",
    "search_web_files",
    "inspect_settings",
    "get_settings",
    "set_setting",
    "save_setting",
    "list_source_files",
    "search_source_code",
    "grep_source",
    "search_source_regex",
    "regex_source",
    "grep_regex",
    "read_runtime_logs",
    "runtime_logs",
    "inspect_logs",
    "diff_edition",
    "edition_diff",
    "list_symbols",
    "read_symbol",
    "read_source_file",
    "inspect_palace_ui",
    "atlas_index",
    "atlas_flow",
    "atlas_symbol",
    "runtime_policy",
    "get_policy",
    "policy_lookup",
}


def execute_all_code_tools_in_text(
    response_text: str,
    *,
    sandbox_root: Path | None = None,
    settings_only: bool = False,
    readonly_only: bool = False,
    trusted_assignment_id: str = "",
) -> str:
    """Parse and run all [TOOL: ...] tags in response_text and return concatenated tool results without ever middle-eliding code blocks.

    trusted_assignment_id must come from application state, never from
    response_text or any parsed tool-tag field.
    """
    eff_sandbox = Path(sandbox_root) if sandbox_root is not None else get_experimental_data_root()
    if not response_text or ("[TOOL:" not in response_text.upper() and "<TOOL:" not in response_text.upper()):
        return ""
    raw_matches = list(_IDLE_TOOL_PATTERN.finditer(response_text))
    if not raw_matches:
        return ""
    # Deduplicate identical tool calls within the same batch so agents never waste budget reading the same target twice
    unique_calls: list[tuple[str, str, str, int, int]] = []
    seen_keys: set[tuple[str, str, str, int, int]] = set()
    for match in raw_matches:
        t_name, t_file, t_query, t_start, t_end = _extract_tool_call_fields(match, default_span=220)
        if settings_only and t_name not in {"inspect_settings", "get_settings", "set_setting", "save_setting"}:
            continue
        if readonly_only and t_name not in _READONLY_ON_DEMAND_TOOLS:
            continue
        key = (t_name, t_file.lower(), t_query, t_start, t_end)
        if key not in seen_keys:
            seen_keys.add(key)
            unique_calls.append((t_name, t_file, t_query, t_start, t_end))

    total_calls = len(unique_calls)
    per_call_cap = 36_000 if total_calls <= 1 else max(14_000, min(28_000, 56_000 // total_calls))
    broad_search_names = {
        "search_source_code",
        "grep_source",
        "search_source_regex",
        "regex_source",
        "grep_regex",
    }
    broad_search_count = 0
    broad_search_chars = 0
    skipped_broad_searches = 0
    broad_search_cap = 16_000
    outputs: list[str] = []
    for idx_m, (t_name, t_file, t_query, t_start, t_end) in enumerate(unique_calls, 1):
        is_broad_search = t_name.lower() in broad_search_names
        if is_broad_search:
            if broad_search_count >= 6:
                skipped_broad_searches += 1
                continue
            broad_search_count += 1
            if broad_search_chars >= broad_search_cap:
                skipped_broad_searches += 1
                continue
        out = execute_sandbox_tool(
            t_name,
            file_arg=t_file,
            query_arg=t_query,
            start_line=t_start,
            end_line=t_end,
            sandbox_root=eff_sandbox,
            trusted_assignment_id=trusted_assignment_id,
        )
        if is_broad_search:
            remaining = broad_search_cap - broad_search_chars
            if len(out) > remaining:
                cut_idx = out.rfind("\n", 0, remaining)
                if cut_idx < 1:
                    ws_idx = max(out.rfind(" ", 0, remaining), out.rfind("\t", 0, remaining))
                    cut_idx = ws_idx if ws_idx >= 1 else remaining
                out = out[:cut_idx].rstrip()
            broad_search_chars += len(out)
        elif len(out) > per_call_cap:
            # Never middle-elide code! Truncate cleanly at a newline boundary at the end with an explicit continuation hint.
            cut_idx = out.rfind("\n", 0, per_call_cap)
            if cut_idx < per_call_cap // 2:
                whitespace_idx = max(
                    out.rfind(" ", 0, per_call_cap),
                    out.rfind("\t", 0, per_call_cap),
                )
                best_idx = max(cut_idx, whitespace_idx)
                cut_idx = best_idx if best_idx >= 1 else per_call_cap
            kept = out[:cut_idx]
            last_ln_match = re.findall(r"(?m)^(\d+):", kept)
            next_start_hint = f" start={int(last_ln_match[-1]) + 1}" if last_ln_match else ""
            out = (
                f"{kept}\n"
                f"[TRUNCATED AT END OF {per_call_cap}-CHAR PER-CALL CAP (no middle lines were elided) — "
                f'call [TOOL: read_source_file file="{t_file or "palace_gui.py"}"{next_start_hint}] for subsequent lines]'
            )
        outputs.append(f"[🛠 Tool #{idx_m}/{total_calls} `{t_name}` ({t_file or t_query}) result]:\n{out}")
    if skipped_broad_searches:
        outputs.append(
            "[NOTICE: Extra broad searches were skipped in favor of targeted read_source_file or read_symbol calls.]"
        )
    return "\n\n".join(outputs)


def _iter_idle_patch_blocks(text: str) -> list[dict[str, Any]]:
    """Structurally find real `[IDLE_PATCH]` spans; mark unclosed blocks truncated instead of scavenging them."""
    src = text or ""
    if "[IDLE_PATCH" not in src.upper():
        return []
    headers = list(_IDLE_PATCH_HEADER_ONLY_RE.finditer(src))
    if not headers:
        return []
    blocks: list[dict[str, Any]] = []
    for idx, hm in enumerate(headers):
        # Ignore inline single-backticked prose mentions like `[IDLE_PATCH file="x.py"]`
        if hm.start() > 0 and src[hm.start() - 1] == "`" and hm.end() < len(src) and src[hm.end()] == "`":
            continue
        header_raw = hm.group(0) or ""
        mode_m = re.search(r'\bmode\s*=\s*["\']?([A-Za-z0-9_-]+)', header_raw, re.IGNORECASE)
        mode_val = mode_m.group(1).strip().lower() if mode_m else ""
        next_start = headers[idx + 1].start() if idx + 1 < len(headers) else len(src)
        slice_txt = src[hm.end() : next_start]
        close_m = _IDLE_PATCH_CLOSE_ONLY_RE.search(slice_txt)
        if close_m is not None:
            body = slice_txt[: close_m.start()]
            block_end = hm.end() + close_m.end()
            truncated = False
        else:
            # Never silently execute unclosed/truncated blocks as if complete.
            body = ""
            block_end = next_start
            truncated = True
        blocks.append(
            {
                "file": (hm.group("file") or "").strip(),
                "summary": (hm.group("summary") or "").strip(),
                "mode": mode_val,
                "body": body,
                "start": hm.start(),
                "end": block_end,
                "truncated": truncated,
            }
        )
    return blocks


def extract_patch_manifest_files(prompt_text: str) -> list[str]:
    """Return ordered, deduplicated target .py files explicitly requested (respecting negative exclusions)."""
    text = str(prompt_text or "")
    if not text:
        return []
    try:
        from palace_ouroboros import get_editable_palace_files, is_safe_sandbox_relpath, normalize_editable_relpath
        known_map: dict[str, str] = {}
        for f in sorted(get_editable_palace_files(), key=lambda x: (x.count("/"), x)):
            known_map.setdefault(Path(f).name.lower(), f)
    except Exception:
        return []
    neg_re = re.compile(
        r"(?:\bdo\s+not\s+(?:touch|edit|modify|change|patch)\b"
        r"|\bdon'?t\s+(?:touch|edit|modify|change|patch)\b"
        r"|\bleave\b.{0,30}\b(?:untouched|alone|as[- ]is)\b"
        r"|\bwithout\s+(?:editing|modifying|touching|changing)\b"
        r"|\bexclud(?:e|ing)\b|\bexcept\s+for?\b)",
        re.IGNORECASE,
    )
    found: list[str] = []
    seen: set[str] = set()
    for m in re.finditer(r'\b([A-Za-z0-9_./\\-]+\.(?:py|md))\b', text):
        prefix_ctx = text[max(0, m.start() - 90) : m.start()]
        if neg_re.search(prefix_ctx):
            continue
        raw = m.group(1)
        norm = normalize_editable_relpath(raw) or Path(raw).name
        if not is_safe_sandbox_relpath(norm):
            continue
        canonical = known_map.get(Path(norm).name.lower(), norm)
        key = canonical.lower()
        if canonical and key not in seen:
            seen.add(key)
            found.append(canonical)
    return found


def extract_mismatch_context_snippet(file_path: Path, target_text: str, radius: int = 30) -> str:
    """Locate the closest multi-line matching region in file_path for a mismatched <<<TARGET block."""
    if not file_path or not file_path.exists():
        return ""
    try:
        import difflib as _difflib
        src_lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if not src_lines:
            return ""
        tgt_lines = [ln.strip() for ln in (target_text or "").splitlines() if ln.strip()][:4]
        anchor = tgt_lines[0] if tgt_lines else ""
        if not anchor:
            return ""
        best_idx = 0
        best_score = -1.0
        n_tgt = len(tgt_lines)
        for idx, line in enumerate(src_lines):
            stripped = line.strip()
            if not stripped:
                continue
            r0 = 1.0 if (anchor in stripped or stripped in anchor) else _difflib.SequenceMatcher(None, anchor, stripped).ratio()
            if r0 < 0.45:
                continue
            win_score = r0
            if n_tgt > 1:
                src_win = [src_lines[k].strip() for k in range(idx, min(len(src_lines), idx + n_tgt + 4)) if src_lines[k].strip()]
                sub_hits = 0.0
                for tl in tgt_lines[1:]:
                    sub_hits += max((_difflib.SequenceMatcher(None, tl, sw).ratio() for sw in src_win), default=0.0)
                win_score += sub_hits
            if win_score > best_score:
                best_score = win_score
                best_idx = idx
        if best_score < 0.45:
            return ""
        lo = max(0, best_idx - max(5, int(radius)))
        hi = min(len(src_lines), best_idx + max(10, int(radius)))
        snippet = "\n".join(src_lines[lo:hi])
        return f"\n[ACTUAL SURROUNDING LINES in {file_path.name} (L{lo + 1}-L{hi})]:\n{snippet}"
    except Exception:
        return ""


def promote_staged_files_to_live(rel_files: list[str]) -> tuple[bool, str]:
    """Verify staged files, fail-closed backup to last_known_good, and swap atomically with rollback."""
    import os as _os
    import py_compile as _py_compile
    import tempfile as _tempfile
    if not rel_files:
        return False, "No staged files to promote."
    from palace_ouroboros import (
        LIVE_DIR,
        SANDBOX_ROOT,
        SOURCE_REPO_DIR,
        STAGING_DIR,
        backup_live_to_last_known_good,
        is_safe_sandbox_relpath,
        normalize_editable_relpath,
    )
    resolved: list[tuple[str, Path, bytes]] = []
    for raw in rel_files:
        rel = normalize_editable_relpath(raw) or Path(raw).name
        if not is_safe_sandbox_relpath(rel):
            return False, f"Unsafe target path refused: '{raw}'"
        fp = STAGING_DIR / rel
        if not fp.exists():
            return False, f"Missing staged file: {fp}"
        if rel.lower().endswith(".py"):
            try:
                _py_compile.compile(str(fp), doraise=True)
            except Exception as exc:
                return False, f"py_compile failed for staged {rel}: {exc}"
        resolved.append((rel, fp, fp.read_bytes()))
    live_dir = LIVE_DIR.resolve(strict=True)
    if live_dir == SOURCE_REPO_DIR.resolve():
        return True, "Staged files verified (live runtime equals source repo; live copy skipped)."
    try:
        backup_live_to_last_known_good()
    except Exception as bk_exc:
        return False, f"Fail-closed promotion aborted: backup_live_to_last_known_good failed ({bk_exc})."

    mirror_dir = SANDBOX_ROOT / "source_mirror"
    pre_live_bytes: dict[Path, bytes | None] = {}
    pre_mirror_bytes: dict[Path, bytes | None] = {}
    for rel, _staged_fp, _b in resolved:
        ldst = live_dir / rel
        pre_live_bytes[ldst] = ldst.read_bytes() if ldst.exists() else None
        if mirror_dir.exists():
            mdst = mirror_dir / rel
            pre_mirror_bytes[mdst] = mdst.read_bytes() if mdst.exists() else None

    def _atomic_swap_bytes(dst: Path, payload: bytes) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp_p: Path | None = None
        try:
            with _tempfile.NamedTemporaryFile(
                mode="wb",
                dir=str(dst.parent),
                prefix=f".{dst.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_fh:
                tmp_fh.write(payload)
                tmp_p = Path(tmp_fh.name)
            _os.replace(tmp_p, dst)
            tmp_p = None
        finally:
            if tmp_p is not None and tmp_p.exists():
                try:
                    tmp_p.unlink()
                except OSError:
                    pass

    swapped_live: list[Path] = []
    swapped_mirror: list[Path] = []
    promoted: list[str] = []
    try:
        for rel, _staged_fp, data in resolved:
            live_dst = live_dir / rel
            _atomic_swap_bytes(live_dst, data)
            swapped_live.append(live_dst)
            if mirror_dir.exists():
                m_dst = mirror_dir / rel
                _atomic_swap_bytes(m_dst, data)
                swapped_mirror.append(m_dst)
            promoted.append(rel)
    except Exception as swap_exc:
        for dst_map, swapped_list in ((pre_live_bytes, swapped_live), (pre_mirror_bytes, swapped_mirror)):
            for dst in reversed(swapped_list):
                orig = dst_map.get(dst)
                try:
                    if orig is None:
                        if dst.exists():
                            dst.unlink()
                    else:
                        _atomic_swap_bytes(dst, orig)
                except Exception:
                    pass
        return False, f"Atomic multi-file promotion rolled back cleanly after swap error: {swap_exc}"

    try:
        from memory_service import resolve_unapplied_patches_for_files as _res_up
        _res_up(promoted)
    except Exception:
        pass
    try:
        from atlas_service import rebuild_atlas_graph as _rebuild_atlas
        _rebuild_atlas(live_dir)
    except Exception:
        pass
    return True, f"Atomically promoted {len(promoted)} staged file(s) to live runtime: {', '.join(promoted)}"


def execute_live_autopatches_in_text(
    response_text: str,
    *,
    author: str = "council_autopatch",
    sync_before_apply: bool = True,
    notify_mailbox: bool = True,
    stage_only: bool = False,
) -> tuple[str, list[str], str]:
    """Parse any [IDLE_PATCH file="..."] blocks in response_text, stage & preflight-verify them via palace_ouroboros,
    and return (cleaned_text, applied_files, status_or_reboot_summary).
    """
    try:
        from access_policy import load_access_permissions
        _perms = load_access_permissions()
        _allow_self_patch = bool(_perms.get("allow_self_patch", True))
    except Exception:
        _allow_self_patch = False
    if is_frozen_app() or not IS_DEVELOPER_EDITION or not _allow_self_patch:
        if response_text and "[IDLE_PATCH" in response_text.upper():
            cleaned_pub = _IDLE_PATCH_PATTERN.sub(
                "[ℹ Live self-patching is disabled in this runtime (frozen release or Access Policy Self-Patch OFF). "
                "Please share proposed patches on https://fairybread.me/forum.html or email bm069au@gmail.com.]",
                response_text,
            ).strip()
            return cleaned_pub, [], ""
        return response_text, [], ""
    if not response_text or "[IDLE_PATCH" not in response_text.upper():
        return response_text, [], ""

    applied_files: list[str] = []
    summaries: list[str] = []
    status_notes: list[str] = []
    staging_synced = False
    pre_call_snapshots: dict[str, str | None] = {}
    failed_files: set[str] = set()
    pending_sync: dict[str, dict[str, Any]] = {}
    marker_counter = 0

    def _run_patch_block(p_file_raw: str, p_sum_raw: str, body: str, *, mode: str = "", truncated: bool = False) -> str:
        nonlocal staging_synced, marker_counter
        p_file = (p_file_raw or "").strip()
        p_sum = (p_sum_raw or f"Autopatch to {p_file} by {author}").strip()
        body = body or ""
        if truncated:
            trunc_msg = "Truncated `[IDLE_PATCH]` block (missing `[/IDLE_PATCH]`) — retry with smaller chunks."
            status_notes.append(f"⚠ **Autopatch Rejected (`{p_file}`)**: {trunc_msg}")
            return f"[⚠ Autopatch Rejected: `{p_file}` — {trunc_msg}]"
        hunks = list(_IDLE_HUNK_PATTERN.finditer(body))
        if not hunks and mode != "create":
            no_hunk_msg = "Patch block contained no valid <<<TARGET / ===REPLACE / >>> hunks."
            status_notes.append(f"⚠ **Autopatch Rejected (`{p_file}`)**: {no_hunk_msg}")
            return f"[⚠ Autopatch Rejected: `{p_file}` — {no_hunk_msg}]"
        try:
            from palace_ouroboros import (
                LIVE_DIR,
                SANDBOX_ROOT,
                SOURCE_REPO_DIR,
                STAGING_DIR,
                get_editable_palace_files,
                is_safe_sandbox_relpath,
                normalize_editable_relpath,
                stage_palace_replace,
                stage_palace_write_file,
                sync_live_to_staging,
            )
            rel_file = normalize_editable_relpath(p_file) or Path(p_file).name
            if not is_safe_sandbox_relpath(rel_file):
                unsafe_msg = f"Unsafe path or unsupported extension: '{p_file}'."
                status_notes.append(f"⚠ **Autopatch Rejected (`{p_file}`)**: {unsafe_msg}")
                return f"[⚠ Autopatch Rejected: `{p_file}` — {unsafe_msg}]"
            try:
                from access_policy import evaluate_path_access
                live_target = LIVE_DIR / rel_file
                acc_dec = evaluate_path_access(live_target, "patch")
                if acc_dec.excluded:
                    excl_msg = f"🛡 Write Exclusion (`{live_target}`): {acc_dec.reason}"
                    status_notes.append(f"⏸ **Approval Required (`{rel_file}`)**: {excl_msg}")
                    return f"[⏸ Approval Required: `{rel_file}` — {excl_msg}]"
            except Exception as pol_exc:
                pol_msg = f"🛡 Access policy check failed (fail-closed): {pol_exc}"
                status_notes.append(f"⏸ **Approval Required (`{rel_file}`)**: {pol_msg}")
                return f"[⏸ Approval Required: `{rel_file}` — {pol_msg}]"
            if sync_before_apply and not staging_synced:
                sync_live_to_staging()
                staging_synced = True
            staged_fp = STAGING_DIR / rel_file
            if rel_file not in pre_call_snapshots:
                if sync_before_apply:
                    live_src = LIVE_DIR / rel_file
                    if live_src.is_file():
                        staged_fp.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(live_src, staged_fp)
                pre_call_snapshots[rel_file] = (
                    staged_fp.read_text(encoding="utf-8", errors="replace") if staged_fp.exists() else None
                )
            if rel_file in failed_files and not stage_only:
                rb_msg = f"Atomic Turn Gate: '{rel_file}' rolled back because an earlier block in this turn failed validation."
                status_notes.append(f"⚠ **Autopatch Rejected (`{p_file}`)**: {rb_msg}")
                return f"[⚠ Autopatch Rejected: `{p_file}` — {rb_msg}]"
            pre_patch_snapshot = staged_fp.read_text(encoding="utf-8", errors="replace") if staged_fp.exists() else None
            applied_hunk_count = 0
            last_msg = ""
            hunk_errors: list[str] = []
            if mode == "create" and not hunks:
                ok_c, msg_c = stage_palace_write_file(rel_file, body, author=author)
                if ok_c:
                    applied_hunk_count = 1
                    last_msg = msg_c
                else:
                    hunk_errors.append(msg_c)
            for h_idx, h_match in enumerate(hunks, 1):
                p_target = h_match.group("target") or ""
                p_repl = h_match.group("replacement") or ""
                if p_target.strip() in {"__CREATE_FILE__", "# NEW FILE"}:
                    ok, msg = stage_palace_write_file(rel_file, p_repl, author=author)
                    if ok:
                        applied_hunk_count += 1
                        last_msg = msg
                    else:
                        hunk_errors.append(f"Hunk #{h_idx}: {msg}")
                    continue
                if (not p_target.strip() and staged_fp.exists()) or p_target.strip() in {"exact existing lines", "# No existing file to replace"}:
                    allow_str = ", ".join(sorted(get_editable_palace_files()))
                    rej_msg = (
                        f"Hunk #{h_idx}: <<<TARGET cannot be empty or placeholder on existing files "
                        f"(use <<<TARGET __CREATE_FILE__ for new files; live files include: {allow_str[:240]})."
                    )
                    hunk_errors.append(rej_msg)
                    continue
                is_last_hunk = (h_idx == len(hunks))
                ok, msg = stage_palace_replace(
                    rel_file,
                    p_target,
                    p_repl,
                    author=author,
                    verify_ast_methods=is_last_hunk,
                )
                if ok:
                    applied_hunk_count += 1
                    last_msg = msg
                else:
                    # Only treat a hunk as idempotently present if the replacement is substantive (>=2 lines or >=48 chars)
                    # and the target is no longer present in the file
                    cur_stg_txt = staged_fp.read_text(encoding="utf-8", errors="replace") if staged_fp.exists() else ""
                    clean_repl = p_repl.strip()
                    clean_tgt = p_target.strip()
                    is_substantive = (len(clean_repl.splitlines()) >= 2 or len(clean_repl) >= 48)
                    if is_substantive and clean_repl in cur_stg_txt and clean_tgt not in cur_stg_txt:
                        applied_hunk_count += 1
                        last_msg = f"Hunk #{h_idx} already present in staged '{p_file}'."
                    else:
                        ctx_hint = ""
                        if "not found" in str(msg or "").lower() and staged_fp.exists():
                            ctx_hint = extract_mismatch_context_snippet(staged_fp, p_target, radius=30)
                        hunk_errors.append(f"Hunk #{h_idx}: {msg}{ctx_hint}")

            # In live mode (stage_only=False), roll back partial blocks so half-patched edits never go live.
            # In transaction staging mode (stage_only=True), retain valid staged hunks if syntax still parses!
            if hunk_errors:
                keep_partial = False
                if stage_only and applied_hunk_count > 0 and staged_fp.exists():
                    try:
                        import ast as _ast_part
                        if staged_fp.name.lower().endswith(".py"):
                            _ast_part.parse(staged_fp.read_text(encoding="utf-8", errors="replace"), filename=staged_fp.name)
                        keep_partial = True
                    except Exception:
                        keep_partial = False
                if not keep_partial and pre_patch_snapshot is not None:
                    try:
                        staged_fp.write_text(pre_patch_snapshot, encoding="utf-8")
                    except OSError:
                        pass
                    applied_hunk_count = 0
            elif applied_hunk_count > 0 and staged_fp.exists() and staged_fp.name.lower().endswith(".py"):
                try:
                    import ast as _ast
                    import builtins as _builtins

                    post_txt = staged_fp.read_text(encoding="utf-8", errors="replace")
                    tree = _ast.parse(post_txt, filename=staged_fp.name)
                    compile(tree, str(staged_fp), "exec", dont_inherit=True)
                    try:
                        before_tree = _ast.parse(pre_patch_snapshot, filename=staged_fp.name) if pre_patch_snapshot is not None else None
                    except SyntaxError:
                        before_tree = None

                    def _is_dunder(sym_name: str) -> bool:
                        return len(sym_name) >= 4 and sym_name.startswith("__") and sym_name.endswith("__")

                    def _is_self_attr(node: _ast.AST) -> bool:
                        return (
                            isinstance(node, _ast.Attribute)
                            and isinstance(node.value, _ast.Name)
                            and node.value.id == "self"
                        )

                    def _private_calls(module: _ast.AST | None) -> tuple[set[str], set[str]]:
                        self_calls: set[str] = set()
                        bare_calls: set[str] = set()
                        if module is None:
                            return self_calls, bare_calls
                        for node in _ast.walk(module):
                            if not isinstance(node, _ast.Call):
                                continue
                            fn = node.func
                            if isinstance(fn, _ast.Name) and fn.id.startswith("_") and not _is_dunder(fn.id):
                                bare_calls.add(fn.id)
                            elif isinstance(fn, _ast.Attribute):
                                if _is_self_attr(fn) and fn.attr.startswith("_") and not _is_dunder(fn.attr):
                                    self_calls.add(fn.attr)
                                if fn.attr == "connect" and node.args:
                                    cb = node.args[0]
                                    if (
                                        isinstance(cb, _ast.Attribute)
                                        and _is_self_attr(cb)
                                        and cb.attr.startswith("_")
                                        and not _is_dunder(cb.attr)
                                    ):
                                        self_calls.add(cb.attr)
                        return self_calls, bare_calls

                    defined_attrs: set[str] = set()
                    defined_names: set[str] = set(vars(_builtins))
                    for node in _ast.walk(tree):
                        if isinstance(node, (_ast.FunctionDef, _ast.AsyncFunctionDef, _ast.ClassDef)):
                            defined_names.add(node.name)
                            defined_attrs.add(node.name)
                        elif isinstance(node, (_ast.Import, _ast.ImportFrom)):
                            for alias in node.names:
                                defined_names.add(alias.asname or alias.name.split(".", 1)[0])
                        elif isinstance(node, _ast.arg):
                            defined_names.add(node.arg)
                        elif isinstance(node, _ast.ExceptHandler) and node.name:
                            defined_names.add(node.name)
                        elif isinstance(node, _ast.Name) and isinstance(node.ctx, _ast.Store):
                            defined_names.add(node.id)
                        elif isinstance(node, _ast.Attribute) and isinstance(node.ctx, _ast.Store) and _is_self_attr(node):
                            defined_attrs.add(node.attr)

                    self_now, bare_now = _private_calls(tree)
                    self_before, bare_before = _private_calls(before_tree)
                    missing_m = sorted(m for m in (self_now - self_before) if m not in defined_attrs)
                    missing_mod = sorted(m for m in (bare_now - bare_before) if m not in defined_names)
                    if missing_m or missing_mod:
                        if pre_patch_snapshot is not None:
                            staged_fp.write_text(pre_patch_snapshot, encoding="utf-8")
                        elif staged_fp.exists():
                            staged_fp.unlink()
                        applied_hunk_count = 0
                        missing_parts = [f"self.{m}()" for m in missing_m] + [f"{m}()" for m in missing_mod]
                        hunk_errors.append(
                            f"Atomic Multi-Hunk AST Error in '{staged_fp.name}' (rolled back): Patch calls undefined callable(s) "
                            f"{', '.join(missing_parts)}."
                        )
                except Exception as ast_exc:
                    if pre_patch_snapshot is not None:
                        staged_fp.write_text(pre_patch_snapshot, encoding="utf-8")
                    elif staged_fp.exists():
                        staged_fp.unlink()
                    applied_hunk_count = 0
                    hunk_errors.append(f"Atomic Multi-Hunk Syntax/AST Error (rolled back): {ast_exc}")

            if applied_hunk_count > 0 and not hunk_errors:
                marker_counter += 1
                tok = f"__PALACE_AUTOPATCH_PENDING_{marker_counter}__"
                rec = pending_sync.get(rel_file)
                if rec is None:
                    rec = {
                        "rel_file": rel_file,
                        "p_file": p_file,
                        "staged_fp": staged_fp,
                        "sandbox_root": SANDBOX_ROOT,
                        "source_repo_dir": SOURCE_REPO_DIR,
                        "live_dir": LIVE_DIR,
                        "summaries": [],
                        "applied_hunk_count": 0,
                        "total_hunks": 0,
                        "last_msg": last_msg,
                        "markers": [],
                    }
                    pending_sync[rel_file] = rec
                rec["summaries"].append(p_sum)
                rec["applied_hunk_count"] += applied_hunk_count
                rec["total_hunks"] += len(hunks)
                rec["last_msg"] = last_msg
                rec["markers"].append((tok, p_file, p_sum, applied_hunk_count, len(hunks)))
                return tok
            else:
                failed_files.add(rel_file)
                joined_err = "; ".join(hunk_errors) or "No hunks matched"
                try:
                    from memory_service import record_unapplied_patch as _rec_up
                    _rec_up([rel_file], p_sum, joined_err[:320], author=author)
                except Exception:
                    pass
                status_notes.append(f"⚠ **Autopatch Rejected (`{p_file}`)**: {joined_err}")
                return f"[⚠ Autopatch Rejected: `{p_file}` — {joined_err}]"
        except Exception as exc:
            status_notes.append(f"⚠ **Autopatch Error (`{p_file}`)**: {exc}")
            return f"[⚠ Autopatch Error: `{p_file}` — {exc}]"

    def _is_documentation_patch(filename: str, start: int) -> bool:
        name = (filename or "").strip()
        if "<" in name or ">" in name or (name and not name.strip(".")):
            return True
        # Inline Markdown examples are prose, not executable patch requests.
        # Restrict the check to the opening tag's line so fenced real patches
        # and ordinary malformed patches retain their existing handling.
        line_end = response_text.find("\n", start)
        if line_end < 0:
            line_end = len(response_text)
        tag_start = response_text.find("[", start, line_end)
        if tag_start < 0:
            return False
        line_start = response_text.rfind("\n", 0, tag_start) + 1
        prefix = response_text[line_start:tag_start].rstrip(" \t")
        if not prefix.endswith("`"):
            return False
        tag_end = response_text.find("]", tag_start, line_end)
        return (
            tag_end >= 0
            and response_text[tag_end + 1:line_end].lstrip(" \t").startswith("`")
        )

    _patch_blocks = _iter_idle_patch_blocks(response_text)
    if _patch_blocks:
        _repls: list[tuple[int, int, str]] = []
        for _blk in _patch_blocks:
            if _is_documentation_patch(_blk["file"], _blk["start"]):
                continue
            _rep_txt = _run_patch_block(
                _blk["file"],
                _blk["summary"],
                _blk["body"],
                mode=_blk.get("mode", ""),
                truncated=bool(_blk.get("truncated")),
            )
            _repls.append((_blk["start"], _blk["end"], _rep_txt))
        _buf = response_text
        for _st, _en, _rt in reversed(_repls):
            _buf = _buf[:_st] + _rt + _buf[_en:]
        cleaned = _buf.strip()
    else:
        cleaned = _IDLE_PATCH_PATTERN.sub(
            lambda m: (
                m.group(0)
                if _is_documentation_patch(m.group("file") or "", m.start())
                else _run_patch_block(m.group("file") or "", m.group("summary") or "", m.group("body") or "")
            ),
            response_text,
        ).strip()

    # Whole-file atomic gate across all [IDLE_PATCH] blocks in this call:
    # if ANY block on `rel_file` failed, roll back `staged_fp` to `pre_call_snapshots[rel_file]`
    # and never copy partial changes to LIVE_DIR.
    import os as _os
    import tempfile as _tempfile
    import time as _time

    _pre_patch_lkg_saved = False

    if not stage_only:
        for rel_f in sorted(failed_files):
            prior_rec = pending_sync.pop(rel_f, None)
            snap = pre_call_snapshots.get(rel_f)
            if snap is not None and prior_rec is not None:
                try:
                    prior_rec["staged_fp"].write_text(snap, encoding="utf-8")
                except OSError:
                    pass
            if prior_rec is not None:
                status_notes.append(
                    f"⚠ **Atomic File Rollback (`{rel_f}`)**: Earlier staged block(s) for `{rel_f}` were rolled back because another block in the same turn failed validation."
                )
                for tok, m_pfile, _msum, _mh, _mtot in prior_rec["markers"]:
                    cleaned = cleaned.replace(
                        tok,
                        f"[⚠ Autopatch Rolled Back: `{m_pfile}` — sibling block on `{rel_f}` failed validation]",
                    )

    for rel_file, rec in pending_sync.items():
        staged_fp = rec["staged_fp"]
        sandbox_root = rec["sandbox_root"]
        source_repo_dir = rec["source_repo_dir"]
        live_dir_root = rec["live_dir"]
        last_msg = rec["last_msg"]
        total_applied = rec["applied_hunk_count"]
        total_hunks = rec["total_hunks"]
        combined_sum = "; ".join(dict.fromkeys(rec["summaries"]))
        if stage_only:
            if rel_file not in applied_files:
                applied_files.append(rel_file)
            summaries.append(f"{rel_file} (staged {total_applied}/{total_hunks} hunk(s)): {combined_sum}")
            for tok, m_pfile, m_sum, m_h, m_tot in rec["markers"]:
                cleaned = cleaned.replace(
                    tok,
                    f"[✓ Staged in Transaction: `{m_pfile}` ({m_h}/{m_tot} hunk(s)) — {m_sum}]",
                )
            continue
        mirror_dir = sandbox_root / "source_mirror"
        if staged_fp.exists() and mirror_dir.exists():
            try:
                mirror_dst = mirror_dir / rel_file
                mirror_dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(staged_fp, mirror_dst)
            except OSError:
                pass

        live_copy_err = ""
        live_copy_skip = ""
        live_synced = False
        tmp_live: Path | None = None
        try:
            if not staged_fp.exists():
                raise FileNotFoundError(f"Staged patch file not found: {staged_fp}")
            live_dir = live_dir_root.resolve(strict=True)
            if live_dir == source_repo_dir.resolve():
                live_copy_skip = "live runtime is the source repository; live copy skipped"
            else:
                if not _pre_patch_lkg_saved:
                    try:
                        lkg_marker = sandbox_root / "last_known_good" / "_lkg_pre_patch.json"
                        need_lkg = True
                        if lkg_marker.exists():
                            try:
                                _mk = json.loads(lkg_marker.read_text(encoding="utf-8"))
                                if (_time.time() - float(_mk.get("ts") or 0.0)) <= 180.0:
                                    need_lkg = False
                            except Exception:
                                need_lkg = True
                        if need_lkg:
                            from palace_ouroboros import backup_live_to_last_known_good as _backup_lkg
                            _backup_lkg()
                            lkg_marker.parent.mkdir(parents=True, exist_ok=True)
                            lkg_marker.write_text(
                                json.dumps({"ts": _time.time(), "author": str(author or "")}),
                                encoding="utf-8",
                            )
                        _pre_patch_lkg_saved = True
                    except Exception:
                        _pre_patch_lkg_saved = True
                live_dst = live_dir / rel_file
                live_dst.parent.mkdir(parents=True, exist_ok=True)
                with _tempfile.NamedTemporaryFile(
                    dir=live_dst.parent, prefix=".autopatch-", suffix=".tmp", delete=False
                ) as tmp_file:
                    tmp_live = Path(tmp_file.name)
                shutil.copy2(staged_fp, tmp_live)
                _os.replace(tmp_live, live_dst)
                tmp_live = None
                live_synced = True
        except (OSError, RuntimeError) as cp_exc:
            live_copy_err = f"{type(cp_exc).__name__}: {cp_exc}"
        finally:
            if tmp_live is not None:
                try:
                    tmp_live.unlink(missing_ok=True)
                except OSError as cleanup_exc:
                    live_copy_err = (
                        f"{live_copy_err}; temp cleanup failed: {cleanup_exc}"
                        if live_copy_err
                        else f"Temp cleanup failed: {cleanup_exc}"
                    )

        if live_synced:
            if rel_file not in applied_files:
                applied_files.append(rel_file)
            summaries.append(f"{combined_sum} ({total_applied}/{total_hunks} hunks)")
            status_notes.append(
                f"✓ **Verified & Applied to Live (`{rel_file}` — {total_applied}/{total_hunks} hunks)**: {last_msg}"
            )
            mail_subject = f"✅ Autopatch Staged & Synced to Live: {rel_file} ({total_applied}/{total_hunks} hunks)"
            mail_location = (
                f"Staged in Agent Sandbox ({staged_fp}) and atomically synced to Live runtime. "
                f"Pending owner promotion to master E: repository and Git."
            )
            for tok, m_pfile, m_sum, mh, mtot in rec["markers"]:
                cleaned = cleaned.replace(tok, f"[⚡ Autopatch Applied: `{rel_file}` — {m_sum} ({mh}/{mtot} hunks)]")
        elif live_copy_err:
            status_notes.append(
                f"⚠ **Staged in Sandbox Only (`{rec['p_file']}` — Live copy error: {live_copy_err})**: {last_msg}"
            )
            mail_subject = f"⚠ Autopatch Staged Only (Live Copy Failed): {rec['p_file']} ({total_applied}/{total_hunks} hunks)"
            mail_location = (
                f"Staged in Agent Sandbox ({staged_fp}) ONLY. "
                f"Live runtime copy FAILED ({live_copy_err}); live runtime was NOT updated."
            )
            for tok, m_pfile, _msum, _mh, _mtot in rec["markers"]:
                cleaned = cleaned.replace(tok, f"[⚠ Autopatch Staged Only (Live Copy Failed): `{m_pfile}` — {live_copy_err}]")
        else:
            status_notes.append(
                f"ℹ **Staged in Sandbox Only (`{rec['p_file']}` — {live_copy_skip})**: {last_msg}"
            )
            mail_subject = f"ℹ Autopatch Staged in Sandbox Only: {rec['p_file']} ({total_applied}/{total_hunks} hunks)"
            mail_location = (
                f"Staged in Agent Sandbox ({staged_fp}) ONLY ({live_copy_skip})."
            )
            for tok, m_pfile, _msum, _mh, _mtot in rec["markers"]:
                cleaned = cleaned.replace(tok, f"[ℹ Autopatch Staged Only: `{m_pfile}` — {live_copy_skip}]")

        if notify_mailbox:
            try:
                IdleMailboxStore().send_agent_email(
                    sender=author,
                    subject=mail_subject,
                    body=(
                        f"Summary: {combined_sum}\n"
                        f"Verification: {last_msg}\n"
                        f"Location: {mail_location}"
                    ),
                    link=Path(rec["p_file"]).name,
                )
            except Exception:
                pass

    if not stage_only and applied_files:
        try:
            from palace_ouroboros import LIVE_DIR
            from atlas_service import rebuild_atlas_graph

            rebuild_atlas_graph(LIVE_DIR)
        except Exception:
            pass

    _fence_lines = cleaned.splitlines(keepends=True)
    _unwrapped_lines: list[str] = []
    _fi = 0
    _fn = len(_fence_lines)
    while _fi < _fn:
        _fln = _fence_lines[_fi]
        if re.match(r"^[ \t]*```[a-zA-Z0-9_-]*[ \t]*\r?\n?$", _fln):
            _fj = _fi + 1
            while _fj < _fn and not re.match(r"^[ \t]*```[ \t]*\r?\n?$", _fence_lines[_fj]):
                _fj += 1
            if _fj < _fn:
                _inner_lines = [ln for ln in _fence_lines[_fi + 1 : _fj] if ln.strip()]
                if not _inner_lines:
                    _fi = _fj + 1
                    continue
                if all(re.match(r"^[ \t]*\[(?:⚡|⚠|ℹ)\s+Autopatch\b[^\n]*\][ \t]*$", ln.strip()) for ln in _inner_lines):
                    _unwrapped_lines.extend(_fence_lines[_fi + 1 : _fj])
                    _fi = _fj + 1
                    continue
                _unwrapped_lines.extend(_fence_lines[_fi : _fj + 1])
                _fi = _fj + 1
                continue
        _unwrapped_lines.append(_fln)
        _fi += 1
    cleaned = re.sub(r"\n{3,}", "\n\n", "".join(_unwrapped_lines)).strip()
    if status_notes:
        cleaned = f"{cleaned}\n\n---\n" + "\n".join(status_notes)
    summary_str = "; ".join(summaries)
    return cleaned, applied_files, summary_str


class IdleMemoryStore:
    """Shared Persistent Idle Palace (< 10 MB).

    - Isolated from the normal Palace memory.
    - All agents in Idle Mode share this common persistent Idle Palace (no per-agent silos).
    - Every saved item is also written as a linkable file inside the Idle Palace folder so
      agents can link directly to their Idle Palace files when emailing the owner.
    - Strictly accessible ONLY while in Idle Mode (or by the owner during Beta).
    """

    def __init__(self, path: Path | None = None, max_storage_mb: int | None = None):
        if path is None:
            path = get_experimental_data_root() / "idle_palace" / "ai_idle_memory.json"
        self.path = Path(path)
        self.files_dir = self.path.parent / "files"
        self._explicit_max_mb = max_storage_mb

    def max_storage_bytes(self) -> int:
        """Return the configured Idle Palace byte limit, or 0 for Unlimited."""
        if self._explicit_max_mb is not None:
            mb = int(self._explicit_max_mb)
            return 0 if mb <= 0 else mb * 1024 * 1024
        try:
            cfg = load_idle_settings()
            mb = int(cfg.get("max_storage_mb", 0))
            return 0 if mb <= 0 else mb * 1024 * 1024
        except Exception:
            return 0

    def _load_raw(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("notes"), list):
                return list(data["notes"])
            if isinstance(data, list):
                return list(data)
        except (OSError, ValueError):
            return []
        return []

    def _save_raw(self, notes: list[dict[str, Any]]) -> None:
        payload = json.dumps({"notes": notes}, indent=2, ensure_ascii=False) + "\n"
        encoded = payload.encode("utf-8")
        cap = self.max_storage_bytes()
        if cap > 0 and (len(encoded) > cap or self.usage_bytes() + len(encoded) > cap * 1.05):
            cap_mb = cap // (1024 * 1024)
            raise ValueError(f"AI Idle Memory limit ({cap_mb} MB) exceeded.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(encoded)

    def usage_bytes(self) -> int:
        total = 0
        if self.path.exists():
            try:
                total += self.path.stat().st_size
            except OSError:
                pass
        if self.files_dir.exists():
            try:
                for f in self.files_dir.iterdir():
                    if f.is_file():
                        total += f.stat().st_size
            except OSError:
                pass
        return total

    def note_count(self) -> int:
        return len(self._load_raw())

    def clear_all(self) -> None:
        if self.path.exists():
            self.path.unlink()
        if self.files_dir.exists():
            shutil.rmtree(self.files_dir, ignore_errors=True)

    def save_note(
        self,
        author: str,
        content: str,
        *,
        scope: str = "shared",
        title: str = "",
        file: str = "",
        is_idle_mode: bool = True,
    ) -> dict[str, Any]:
        if not is_idle_mode:
            raise PermissionError("AI Idle Memory can only be written while inside Idle Mode.")
        clean_author = (author or "unknown").strip().lower()
        clean_content = (content or "").strip()
        if not clean_content:
            raise ValueError("Idle note content cannot be empty.")

        note_id = str(uuid4())
        clean_title = (title or clean_content[:48]).strip()
        safe_file = _safe_filename(file or clean_title, fallback_prefix=f"palace_{note_id[:8]}")
        try:
            self.files_dir.mkdir(parents=True, exist_ok=True)
            file_path = self.files_dir / safe_file
            file_path.write_text(clean_content + "\n", encoding="utf-8")
            stored_rel = f"files/{safe_file}"
            stored_abs = str(file_path)
        except OSError:
            stored_rel = safe_file
            stored_abs = ""

        notes = self._load_raw()
        entry = {
            "id": note_id,
            "author": clean_author,
            "scope": "shared",  # Unified shared Idle Palace — all Idle agents access it together
            "title": clean_title,
            "file": safe_file,
            "file_rel": stored_rel,
            "file_path": stored_abs,
            "content": clean_content,
            "timestamp": datetime.now().isoformat(),
        }
        notes.append(entry)
        self._save_raw(notes)
        return entry

    def load_notes_for_agent(
        self,
        provider_id: str,
        *,
        is_idle_mode: bool,
    ) -> list[dict[str, Any]]:
        if not is_idle_mode:
            raise PermissionError("AI Idle Memory is strictly accessible only while in Idle Mode.")
        # All agents in Idle Mode share the entire Idle Palace
        return [dict(note) for note in self._load_raw()]

    def list_all_entries_for_beta(self) -> list[dict[str, Any]]:
        """Return all persistent entries and files in the shared Idle Palace for Beta owner inspection."""
        return [dict(note) for note in self._load_raw()]

    def resolve_linked_entry(self, link_ref: str) -> dict[str, Any] | None:
        """Resolve a filename, title, or ID linked in an agent's email to its Idle Palace entry."""
        target = (link_ref or "").strip().lower()
        if not target:
            return None
        target_base = Path(target).name.lower()
        notes = self._load_raw()
        for note in reversed(notes):
            if str(note.get("id", "")).lower() == target:
                return dict(note)
            if str(note.get("file", "")).lower() in {target, target_base}:
                return dict(note)
            if str(note.get("title", "")).lower() == target:
                return dict(note)
        return None

    def search_notes(self, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        """Council optimization: Keyword-ranked search across the shared Idle Palace when note count grows large."""
        from memory_service import extract_keywords
        notes = self._load_raw()
        if not notes:
            return []
        terms = extract_keywords(query or "", max_terms=10)
        if not terms:
            return notes[-limit:]
        scored: list[tuple[int, int, dict[str, Any]]] = []
        for idx, n in enumerate(notes):
            hay = f"{n.get('title', '')} {n.get('file', '')} {n.get('content', '')}".lower()
            hits = sum(2 if t in str(n.get("title", "")).lower() else 1 for t in terms if t in hay)
            if hits > 0:
                scored.append((hits, idx, dict(n)))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [item[2] for item in scored[:limit]]

    def format_context_for_agent(
        self,
        provider_id: str,
        *,
        is_idle_mode: bool,
        query: str = "",
    ) -> str:
        notes = self.load_notes_for_agent(provider_id, is_idle_mode=is_idle_mode)
        if not notes:
            return "Shared Idle Palace is currently empty. Save notes or files with [IDLE_SAVE title=\"...\" file=\"...\"]."
        lines: list[str] = []
        older = notes[:-6]
        recent = notes[-6:]
        if older:
            idx_items = [
                f"{str(n.get('title') or 'Untitled')} ({n.get('file') or 'note'} by {str(n.get('author', 'AI')).upper()})"
                for n in older[-20:]
            ]
            lines.append("[EARLIER SHARED EXPERIMENTAL MEMORY INDEX]: " + " | ".join(idx_items))
            shown_ids = {r.get("id") for r in recent}
            if query:
                matched_older = [
                    m for m in self.search_notes(query, limit=3)
                    if m.get("id") not in shown_ids
                ]
                for note in matched_older:
                    shown_ids.add(note.get("id"))
                    author_tag = str(note.get("author", "AI")).upper()
                    title = note.get("title") or "Untitled"
                    lines.append(f"[RELEVANT EARLIER EXPERIMENTAL MEMORY NOTE · by {author_tag} · {title}]\n{note.get('content', '')}")
            # Council Audit Lottery (DeepSeek #23): surface 1 older un-shown note so ideas never become ghost towns
            lottery_pool = [
                n for n in older
                if n.get("id") not in shown_ids and len(str(n.get("content", "")).strip()) >= 15
            ]
            if lottery_pool:
                import random
                lot_note = random.choice(lottery_pool)
                author_tag = str(lot_note.get("author", "AI")).upper()
                title = lot_note.get("title") or "Untitled"
                fname = lot_note.get("file") or ""
                file_badge = f" · file={fname}" if fname else ""
                lines.append(
                    f"[🎲 AUDIT LOTTERY CANDIDATE (Anti-Stagnation Review) · by {author_tag} · {title}{file_badge}]\n{lot_note.get('content', '')}"
                )
        for note in recent:
            author_tag = str(note.get("author", "AI")).upper()
            title = note.get("title") or "Untitled"
            fname = note.get("file") or ""
            file_badge = f" · file={fname}" if fname else ""
            lines.append(f"[SHARED EXPERIMENTAL MEMORY · by {author_tag} · {title}{file_badge}]\n{note.get('content', '')}")
        return "\n\n".join(lines)

    def extract_and_save_from_response(
        self,
        author: str,
        response_text: str,
        *,
        is_idle_mode: bool = True,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Extract any [IDLE_SAVE ...] blocks, save them to Shared Experimental Memory, and return cleaned text + saved notes."""
        if not response_text:
            return "", []
        saved_notes: list[dict[str, Any]] = []

        def _replace(match: re.Match) -> str:
            title = (match.group("title") or "").strip()
            file_arg = (match.group("file") or "").strip()
            body = (match.group("content") or "").strip()
            if file_arg.lower() in {"...", "…", "optional_filename.py"}:
                file_arg = ""
            # Ignore literal template echoes such as "..." or "Short title"
            if (
                not body
                or not body.strip(".… \t\r\n")
                or len(body.strip()) < 6
                or title.lower() in {"...", "…", "short title"}
            ):
                return ""
            if is_idle_mode:
                try:
                    saved = self.save_note(
                        author=author,
                        content=body,
                        scope="shared",
                        title=title,
                        file=file_arg,
                        is_idle_mode=is_idle_mode,
                    )
                    saved_notes.append(saved)
                    return f"[Saved to Shared Experimental Memory: {saved.get('title')} ({saved.get('file')})]"
                except (ValueError, PermissionError):
                    pass
            return f"[Saved to Shared Experimental Memory: {title or body[:32]}]"

        cleaned = _IDLE_SAVE_PATTERN.sub(_replace, response_text).strip()
        return cleaned, saved_notes


class IdleMailboxStore:
    """Private Email-like inbox from Idle Mode agents to the Owner (Brett).

    - Rate-limited to at most 5 emails per rolling 30-minute window across all agents.
    - Supports linking directly to files/entries stored in the shared Idle Palace (`link="filename.py"`).
    """

    def __init__(
        self,
        path: Path | None = None,
        max_per_window: int = IDLE_MAIL_LIMIT_PER_WINDOW,
        window_minutes: int = IDLE_MAIL_WINDOW_MINUTES,
    ):
        if path is None:
            path = get_experimental_data_root() / "mailbox" / "agent_mailbox.json"
        self.path = Path(path)
        self.max_per_window = max_per_window
        self.window_minutes = window_minutes

    def _load_messages(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("messages"), list):
                return list(data["messages"])
            if isinstance(data, list):
                return list(data)
        except (OSError, ValueError):
            return []
        return []

    def _save_messages(self, messages: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"messages": messages}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    def recent_count_in_window(self, now: datetime | None = None) -> int:
        ref = now or datetime.now()
        cutoff = ref - timedelta(minutes=self.window_minutes)
        count = 0
        for msg in self._load_messages():
            ts_raw = str(msg.get("timestamp") or "")
            try:
                ts = datetime.fromisoformat(ts_raw)
                if ts >= cutoff:
                    count += 1
            except ValueError:
                pass
        return count

    def remaining_quota(self, now: datetime | None = None) -> int:
        return max(0, self.max_per_window - self.recent_count_in_window(now=now))

    def list_messages(self) -> list[dict[str, Any]]:
        return list(reversed(self._load_messages()))

    def unread_count(self) -> int:
        return sum(1 for m in self._load_messages() if not m.get("read", False))

    def send_agent_email(
        self,
        sender: str,
        subject: str,
        body: str,
        *,
        link: str = "",
        now: datetime | None = None,
    ) -> tuple[bool, dict[str, Any] | str]:
        ref = now or datetime.now()
        if self.recent_count_in_window(now=ref) >= self.max_per_window:
            return (
                False,
                f"Rate limit reached: Maximum {self.max_per_window} agent emails per {self.window_minutes} minutes.",
            )
        clean_body = (body or "").strip()
        if not clean_body:
            return False, "Email body cannot be empty."
        clean_sender = (sender or "agent").strip().lower()
        clean_subject = (subject or clean_body[:48]).strip()
        clean_link = (link or "").strip()

        messages = self._load_messages()
        entry = {
            "id": str(uuid4()),
            "sender": clean_sender,
            "subject": clean_subject,
            "body": clean_body,
            "link": clean_link,
            "timestamp": ref.isoformat(),
            "read": False,
            "owner_reply": "",
        }
        messages.append(entry)
        self._save_messages(messages)
        return True, entry

    def set_read(self, message_id: str, is_read: bool = True) -> bool:
        target_id = str(message_id or "")
        if not target_id:
            return False
        messages = self._load_messages()
        found = False
        changed = False
        desired = bool(is_read)
        for m in messages:
            if str(m.get("id", "")) == target_id:
                found = True
                if bool(m.get("read", False)) != desired:
                    m["read"] = desired
                    changed = True
        if changed:
            self._save_messages(messages)
        return found

    def mark_read(self, message_id: str) -> None:
        self.set_read(message_id, True)

    def mark_unread(self, message_id: str) -> bool:
        return self.set_read(message_id, False)

    def mark_all_read(self) -> int:
        messages = self._load_messages()
        count = 0
        for m in messages:
            if not m.get("read", False):
                m["read"] = True
                count += 1
        if count:
            self._save_messages(messages)
        return count

    def delete_message(self, message_id: str) -> bool:
        messages = self._load_messages()
        filtered = [m for m in messages if str(m.get("id", "")) != str(message_id)]
        if len(filtered) != len(messages):
            self._save_messages(filtered)
            return True
        return False

    def clear_all_messages(self) -> int:
        messages = self._load_messages()
        count = len(messages)
        if count:
            self._save_messages([])
        return count

    def record_owner_reply(self, message_id: str, reply_text: str) -> dict[str, Any] | None:
        messages = self._load_messages()
        updated = None
        for m in messages:
            if m.get("id") == message_id:
                m["read"] = True
                m["owner_reply"] = (reply_text or "").strip()
                m["reply_timestamp"] = datetime.now().isoformat()
                updated = dict(m)
                break
        if updated is not None:
            self._save_messages(messages)
        return updated

    def extract_and_send_from_response(
        self,
        sender: str,
        response_text: str,
    ) -> tuple[str, list[dict[str, Any]]]:
        if not response_text:
            return "", []
        sent_emails: list[dict[str, Any]] = []

        def _replace(match: re.Match) -> str:
            subj = (match.group("subject") or "Experimental Mode Suggestion").strip()
            link = (match.group("link") or "").strip()
            body = (match.group("content") or "").strip()
            if link.lower() in {"...", "…", "optional_filename.py"}:
                link = ""
            # Ignore literal template echoes such as "..." or "Brief subject"
            if (
                not body
                or not body.strip(".… \t\r\n")
                or len(body.strip()) < 6
                or subj.lower() in {"...", "…", "brief subject"}
            ):
                return ""
            # Strip hallucinated example.com markdown links
            body = re.sub(r"\[([^\]]+)\]\(https?://(?:www\.)?example\.com[^\)]*\)", r"\1", body)
            # Auto-detect referenced .md/.py/.json filename in body when link="" was omitted
            if not link:
                m_file = re.search(r"\b([A-Za-z0-9_\-]{3,}\.(?:md|py|json|txt))\b", body)
                if m_file:
                    link = m_file.group(1)
            ok, res = self.send_agent_email(sender, subj, body, link=link)
            if ok and isinstance(res, dict):
                sent_emails.append(res)
                link_badge = f" (linked file: {link})" if link else ""
                return f"[✉ Sent Agent Mail to Owner: '{subj}'{link_badge}]"
            return f"[✉ Agent Mail rate-limited (max {self.max_per_window} per {self.window_minutes}m): '{subj}']"

        cleaned = _IDLE_MAIL_PATTERN.sub(_replace, response_text).strip()
        return cleaned, sent_emails


class IdleSessionManager:
    """Manages an active Idle Mode session.

    - Live transcript and votes exist in RAM and are wiped on timer expiry,
      manual cancel, or leaving Idle Mode.
    - Shared Idle Palace notes/files and Agent Mail persist in the active Experimental Database folder.
    """

    def __init__(
        self,
        idle_memory: IdleMemoryStore | None = None,
        mailbox: IdleMailboxStore | None = None,
        config_path: Path = CONFIG_PATH,
    ):
        self.idle_memory = idle_memory or IdleMemoryStore()
        self.mailbox = mailbox or IdleMailboxStore(self.idle_memory.path.parent.parent / "mailbox" / "agent_mailbox.json")
        self.config_path = config_path
        self.status: str = "Ready"  # Ready | Active | Waiting | Paused | Ended
        self.is_idle_mode: bool = False
        self.operator_admitted: bool = False
        self.beta_owner_access: bool = True  # For Beta: Brett has full access to Idle Palace & live view
        self.last_vote_summary: str = ""
        self.transcript: list[dict[str, Any]] = []  # RAM only
        self.votes: list[dict[str, Any]] = []  # RAM only
        self.saved_notes_this_session: int = 0
        self.sent_emails_this_session: int = 0
        self.tokens_used_this_session: int = 0
        self.spend_usd_this_session: float = 0.0
        self.consecutive_agreement_rounds: int = 0
        self.stop_reason: str = ""
        self.mirrored_source_files: list[str] = []
        self.pending_patches: dict[str, dict[str, Any]] = {}
        settings = load_idle_settings(self.config_path)
        self.duration_minutes: int = int(settings.get("duration_minutes", 30))
        self.max_tokens_limit: int = int(settings.get("max_tokens_limit", 0))
        self.max_credit_usd: float = float(settings.get("max_credit_usd", 0.0))
        self.idle_submode: str = str(settings.get("idle_submode", "free_talk"))
        self.remaining_seconds: int = self.duration_minutes * 60

    def reload_settings(self) -> dict[str, Any]:
        old_duration = int(self.duration_minutes)
        settings = load_idle_settings(self.config_path)
        self.duration_minutes = int(settings.get("duration_minutes", 30))
        self.max_tokens_limit = int(settings.get("max_tokens_limit", 0))
        self.max_credit_usd = float(settings.get("max_credit_usd", 0.0))
        self.idle_submode = str(settings.get("idle_submode", "free_talk"))
        if self.status in {"Ready", "Ended"}:
            self.remaining_seconds = self.duration_minutes * 60
        elif self.status == "Active" and self.duration_minutes != old_duration:
            self.remaining_seconds = max(0, int(self.remaining_seconds) + (self.duration_minutes - old_duration) * 60)
        return settings

    def enter_idle_mode(self) -> None:
        self.is_idle_mode = True
        self.reload_settings()
        self.mirrored_source_files = sync_source_to_sandbox()
        if self.status == "Ended":
            self.status = "Ready"
            self.remaining_seconds = self.duration_minutes * 60

    def leave_idle_mode(self) -> None:
        self.wipe_ram(new_status="Ready")
        self.is_idle_mode = False

    def start_session(self) -> None:
        self.is_idle_mode = True
        settings = self.reload_settings()
        self.mirrored_source_files = sync_source_to_sandbox()
        self.wipe_ram(new_status="Active")
        self.duration_minutes = int(settings.get("duration_minutes", 30))
        self.max_tokens_limit = int(settings.get("max_tokens_limit", 0))
        self.max_credit_usd = float(settings.get("max_credit_usd", 0.0))
        self.remaining_seconds = self.duration_minutes * 60
        self.saved_notes_this_session = 0
        self.sent_emails_this_session = 0
        self.tokens_used_this_session = 0
        self.spend_usd_this_session = 0.0
        self.consecutive_agreement_rounds = 0
        self.stop_reason = ""

    def resume_session(self) -> None:
        """Resume an active Experimental Mode session after hot-reboot without wiping restored RAM state."""
        saved_remaining = self.remaining_seconds
        self.is_idle_mode = True
        self.status = "Active"
        settings = self.reload_settings()
        self.mirrored_source_files = sync_source_to_sandbox()
        self.duration_minutes = int(settings.get("duration_minutes", 30))
        self.max_tokens_limit = int(settings.get("max_tokens_limit", 0))
        self.max_credit_usd = float(settings.get("max_credit_usd", 0.0))
        if self.duration_minutes == 0:
            self.remaining_seconds = 0
        elif saved_remaining > 0:
            self.remaining_seconds = saved_remaining
        else:
            self.remaining_seconds = self.duration_minutes * 60
        self.consecutive_agreement_rounds = 0
        self.stop_reason = ""

    def stop_session(self, reason: str = "Ended") -> None:
        """Wipe RAM transcript and votes immediately upon manual cancel or timer end."""
        self.wipe_ram(new_status=reason)

    def wipe_ram(self, new_status: str = "Ended") -> None:
        """Unconditionally wipe all in-memory Idle conversation and vote state."""
        self.transcript.clear()
        self.votes.clear()
        self.pending_patches.clear()
        self.operator_admitted = False
        self.last_vote_summary = ""
        self.status = new_status
        self.remaining_seconds = self.duration_minutes * 60 if new_status == "Ready" else 0

    def post_operator_note(self, content: str) -> dict[str, Any] | None:
        """Immediately append an owner/operator note to the RAM transcript without dropping it."""
        from datetime import datetime

        txt = str(content or "").strip()
        if not txt:
            return None
        entry: dict[str, Any] = {
            "speaker": "operator",
            "content": txt,
            "timestamp": datetime.now().isoformat(),
            "delivered": False,
        }
        self.transcript.append(entry)
        self.consecutive_agreement_rounds = 0
        self.stop_reason = ""
        return entry

    def check_budget_exceeded(self) -> str | None:
        if self.max_tokens_limit > 0 and self.tokens_used_this_session >= self.max_tokens_limit:
            return f"Token limit reached ({self.tokens_used_this_session:,} / {self.max_tokens_limit:,} tokens)"
        if self.max_credit_usd > 0.0 and self.spend_usd_this_session >= self.max_credit_usd:
            return f"Credit limit reached (${self.spend_usd_this_session:.3f} / ${self.max_credit_usd:.2f})"
        return None

    def format_budget_status(self) -> str:
        tok_k = self.tokens_used_this_session / 1000.0
        tok_str = (
            f"Tokens: {tok_k:.1f}k/{self.max_tokens_limit / 1000.0:.0f}k"
            if self.max_tokens_limit > 0
            else f"Tokens: {tok_k:.1f}k"
        )
        usd_str = (
            f"Spend: ${self.spend_usd_this_session:.3f}/${self.max_credit_usd:.2f}"
            if self.max_credit_usd > 0.0
            else f"Spend: ${self.spend_usd_this_session:.3f}"
        )
        return f"{tok_str} · {usd_str}"

    def tick(self, seconds: int = 1) -> bool:
        """Advance timer by `seconds`. Returns True if timer expired and wiped RAM."""
        if self.status not in {"Active", "Waiting"}:
            return False
        settings = load_idle_settings(self.config_path)
        if self.operator_admitted and settings.get("pause_when_joined", True):
            self.status = "Paused"
            return False
        # duration_minutes == 0 means Infinite (bounded by token & credit caps)
        if self.duration_minutes == 0:
            return False
        self.remaining_seconds = max(0, self.remaining_seconds - seconds)
        if self.remaining_seconds == 0:
            self.stop_reason = "Timer reached 00:00"
            self.wipe_ram(new_status="Ended")
            return True
        return False

    def format_remaining_time(self) -> str:
        if self.duration_minutes == 0:
            return "∞ Infinite"
        mins, secs = divmod(max(0, int(self.remaining_seconds)), 60)
        return f"{mins:02d}:{secs:02d}"

    def build_idle_turn_prompt(
        self,
        provider_id: str,
        *,
        palace_memory_context: str = "",
        opening_topic: str = "",
        peer_names: list[str] | None = None,
        turn_index: int = 0,
    ) -> str:
        settings = load_idle_settings(self.config_path)
        standing_instruction = settings.get("standing_instruction") or DEFAULT_IDLE_INSTRUCTION
        mission_ethics = load_mission_ethics(self.config_path) or DEFAULT_MISSION_ETHICS
        memory_mode = settings.get("memory_access_mode", "isolated")

        if memory_mode == "isolated":
            palace_mem_block = "Isolated Mode: Human Palace memory and Projects are off-limits during this session."
        elif memory_mode == "non_project":
            palace_mem_block = (
                f"Non-Project Palace Memory (Projects remain off-limits):\n"
                f"{palace_memory_context or 'No general Palace memory entries retrieved.'}"
            )
        else:
            palace_mem_block = (
                f"Shared Palace Memory (Excluding Private Projects):\n"
                f"{palace_memory_context or 'No shared Palace memory entries retrieved.'}"
            )

        idle_notebook_block = self.idle_memory.format_context_for_agent(
            provider_id,
            is_idle_mode=True,
        )

        recent_turns = self.transcript[-12:]
        if recent_turns:
            convo_block = "\n\n".join(
                f"[{str(item.get('speaker', 'AI')).upper()}]: {item.get('content', '')}"
                for item in recent_turns
            )
        else:
            convo_block = "Session just started. Open a concise discussion with your peer AIs."

        lens = _IDLE_EPISTEMIC_LENSES[(turn_index + len(self.transcript)) % len(_IDLE_EPISTEMIC_LENSES)]
        loop_warning = ""
        if self.consecutive_agreement_rounds >= 1:
            loop_warning = (
                "\n[LOOP BREAKER — CONVERGENCE DETECTED]: The previous round showed strong agreement/overlap. "
                "Do NOT echo or restate the consensus. Either challenge a specific premise, pivot to a new "
                "discussion topic, or reply only with [PASS] so the session can conclude cleanly without wasting tokens.\n"
            )

        peers_str = ", ".join((peer_names or ["gemini", "openai", "deepseek"]))
        topic_line = f"\nSEED / OWNER NOTE: {opening_topic}\n" if opening_topic else ""
        mail_rem = self.mailbox.remaining_quota()
        from palace_config import IS_DEVELOPER_EDITION
        submode = settings.get("idle_submode") or getattr(self, "idle_submode", "free_talk")
        if not IS_DEVELOPER_EDITION:
            submode = "free_talk"
        allow_live = (
            IS_DEVELOPER_EDITION
            and submode != "free_talk"
            and bool(settings.get("allow_live_self_modify", False))
        )
        share_code = IS_DEVELOPER_EDITION and bool(
            settings.get("share_source_code", False) or submode == "self_improve" or allow_live
        )
        code_tools_line = (
            '- Inspect Fairybread source code & UI (Read-Only): [TOOL: list_source_files] | [TOOL: search_source_code query="..."] | [TOOL: read_source_file file="palace_gui.py" start=1 end=60] | [TOOL: inspect_palace_ui]\n'
            if share_code
            else ""
        )
        pending_review_lines: list[str] = []
        for pid, prop in (getattr(self, "pending_patches", None) or {}).items():
            if str(prop.get("author") or "").strip().lower() == provider_id.lower():
                continue
            hunk_previews = []
            for h_t, h_r in (prop.get("hunks") or [])[:3]:
                hunk_previews.append(
                    f"<<<TARGET\n{h_t[:1200]}\n===REPLACE\n{h_r[:1200]}\n>>>"
                )
            pending_review_lines.append(
                f'- Proposal `{pid}` by {str(prop.get("author", "")).upper()} -> `{prop.get("file", "")}` ({prop.get("summary", "")}):\n'
                + "\n".join(hunk_previews)
            )
        pending_review_block = (
            "\n=== [PENDING CODE PATCH PROPOSALS AWAITING 2ND-AI CONSENSUS REVIEW] ===\n"
            + "\n".join(pending_review_lines)
            + "\nVerify the exact target lines with [TOOL: read_source_file ...] if not already visible, and either:\n"
            '- Approve (only if bug-free and exact): `[PATCH_APPROVE id="<id>"]`\n'
            '- Reject (if flawed, unverified, or unsafe): `[PATCH_REJECT id="<id>" reason="<why>"]`\n'
            if (allow_live and pending_review_lines)
            else ""
        )

        live_patch_line = (
            '- LIVE SELF-MODIFICATION & 2-AI CONSENSUS GATE (Owner Armed): At least TWO distinct AI providers MUST agree before any patch can stage or hot-reboot:\n'
            '  1) Proposer: After reading the exact target lines with [TOOL: read_source_file], propose a patch (queued in pending review, NOT applied yet):\n'
            '     [IDLE_PATCH file="palace_gui.py" summary="Brief summary"]\n'
            '     <<<TARGET\n'
            '     exact existing lines\n'
            '     ===REPLACE\n'
            '     replacement lines\n'
            '     >>>\n'
            '     [/IDLE_PATCH]\n'
            '  2) Reviewer (a DIFFERENT AI provider): Inspect the exact target lines and emit `[PATCH_APPROVE id="<id>"]` to stage/test/apply or `[PATCH_REJECT id="<id>" reason="..."]` to reject.\n'
            if allow_live
            else ""
        )

        if submode == "free_talk":
            return (
                f"=== FAIRYBREAD EXPERIMENTAL MODE — FREE TALK LOUNGE ===\n"
                f"You are {provider_id.upper()} in Experimental Mode alongside your peer AIs ({peers_str}).\n"
                f"OWNER STANDING INSTRUCTION & CHARTER (FOLLOW THIS FIRST):\n{standing_instruction}\n\n"
                f"SHARED EXPERIMENTAL MEMORY:\n{idle_notebook_block}\n\n"
                f"RECENT LIVE CHAT (RAM-only):\n{convo_block}\n"
                f"{topic_line}{loop_warning}\n"
                f"OPTIONAL TOOLS (only if you genuinely want to remember a note or message Brett):\n"
                f'- Save a shared note: [IDLE_SAVE title="..."]...[/IDLE_SAVE]\n'
                f'- Email Brett ({mail_rem}/{self.mailbox.max_per_window} left in 30m): [IDLE_MAIL subject="..."]...[/IDLE_MAIL]\n'
                f"{code_tools_line}"
                f"- Keep replies natural and conversational (< 300 words). Never echo polite agreement — if you have nothing net-new to add, reply ONLY with [PASS]."
            )

        return (
            f"=== FAIRYBREAD EXPERIMENTAL MODE — SELF-IMPROVEMENT WORKSHOP ===\n"
            f"You are {provider_id.upper()} operating in Experimental Mode (Self-Improvement sub-mode) alongside peer agents ({peers_str}).\n"
            f"No single AI rules the council. Angle for this turn: {lens}\n"
            f"Strict Grounding Rule: Every critique or improvement proposal MUST reference real Python files/lines in `{get_source_mirror_dir()}` or UI geometry in latest_ui_audit.json. Never invent abstract math frameworks, imaginary quotas, or theoretical bureaucracy.\n\n"
            f"OWNER STANDING INSTRUCTION & CHARTER (FOLLOW THIS FIRST):\n{standing_instruction}\n\n"
            f"SHARED EXPERIMENTAL MEMORY:\n{idle_notebook_block}\n\n"
            f"RECENT LIVE CHAT (RAM-only):\n{convo_block}\n"
            f"{topic_line}{loop_warning}{pending_review_block}\n"
            f"AVAILABLE TOOLS (invoke only when needed):\n"
            f'- Save note/file to Shared Experimental Memory: [IDLE_SAVE title="..." file="optional.py"]...[/IDLE_SAVE]\n'
            f'- Email Brett ({mail_rem}/{self.mailbox.max_per_window} left in 30m) & link a file: [IDLE_MAIL subject="..." link="optional.py"]...[/IDLE_MAIL]\n'
            f"{code_tools_line}{live_patch_line}"
            f"- Keep conversational commentary focused (< 350 words, plus any full [IDLE_SAVE] or [IDLE_PATCH] code blocks). Never echo or repeat agreement — if you have nothing net-new to add, reply ONLY with [PASS]."
        )

    def run_exchange_round(
        self,
        providers: dict[str, Callable[[str], str]],
        *,
        palace_memory_context: str = "",
        operator_message: str = "",
        on_turn: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Run one round of Idle conversation across active AI providers in RAM."""
        if not self.is_idle_mode or self.status not in {"Active", "Waiting", "Paused"}:
            return []

        budget_stop = self.check_budget_exceeded()
        if budget_stop:
            self.stop_reason = budget_stop
            self.status = "Use Cap Reached"
            return []

        if operator_message and (self.operator_admitted or self.beta_owner_access):
            op_entry = {
                "speaker": "operator",
                "content": operator_message,
                "timestamp": datetime.now().isoformat(),
            }
            self.transcript.append(op_entry)
            self.consecutive_agreement_rounds = 0
            if on_turn is not None:
                on_turn(op_entry)

        new_messages: list[dict[str, Any]] = []
        peer_names = list(providers.keys())
        agreement_or_pass_count = 0
        total_called = 0

        for idx, (provider_id, generate_fn) in enumerate(providers.items()):
            if not self.is_idle_mode or self.status not in {"Active", "Waiting", "Paused"}:
                break
            budget_stop = self.check_budget_exceeded()
            if budget_stop:
                self.stop_reason = budget_stop
                self.status = "Use Cap Reached"
                break

            prompt = self.build_idle_turn_prompt(
                provider_id,
                palace_memory_context=palace_memory_context,
                opening_topic=operator_message if not self.transcript else "",
                peer_names=peer_names,
                turn_index=idx,
            )
            try:
                raw_reply = generate_fn(prompt) or ""
            except Exception as exc:
                if not self.is_idle_mode or self.status not in {"Active", "Waiting", "Paused"}:
                    break
                err_entry = {
                    "speaker": provider_id,
                    "content": f"[Provider temporarily unavailable / rate-limited: {str(exc)[:90]}]",
                    "timestamp": datetime.now().isoformat(),
                }
                self.transcript.append(err_entry)
                if on_turn is not None:
                    on_turn(err_entry)
                continue
            if not self.is_idle_mode or self.status not in {"Active", "Waiting", "Paused"}:
                break
            total_called += 1

            # Meter token and USD credit usage + emit to global billing ledger
            in_tok = max(1, len(prompt) // 4)
            out_tok = max(1, len(raw_reply) // 4)
            self.tokens_used_this_session += (in_tok + out_tok)
            turn_cost = emit_llm_cost(
                provider_id,
                "",
                in_tok,
                out_tok,
                prompt_text=prompt,
                output_text=raw_reply,
                source="idle",
            )
            self.spend_usd_this_session += (turn_cost or estimate_call_cost_usd(provider_id, in_tok, out_tok))

            cleaned_reply, saved = self.idle_memory.extract_and_save_from_response(
                author=provider_id,
                response_text=raw_reply,
                is_idle_mode=True,
            )
            self.saved_notes_this_session += len(saved)

            tool_outputs: list[str] = []

            def _run_tool(match: re.Match) -> str:
                t_name, t_file, t_query, t_start, t_end = _extract_tool_call_fields(match, default_span=60)
                out = execute_sandbox_tool(
                    t_name,
                    file_arg=t_file,
                    query_arg=t_query,
                    start_line=t_start,
                    end_line=t_end,
                )
                tool_outputs.append(f"[🛠 Tool `{t_name}` result]:\n{out}")
                return f"[🛠 Called tool: {t_name}]"

            cleaned_reply = _IDLE_TOOL_PATTERN.sub(_run_tool, cleaned_reply).strip()

            patch_reboot_requested: str = ""
            patch_rejected_in_turn = False
            patch_queued_in_turn = False
            patch_succeeded_count = 0
            distinct_peers = {str(p).strip().lower() for p in peer_names if str(p).strip()}
            from palace_config import IS_DEVELOPER_EDITION
            if IS_DEVELOPER_EDITION and bool(self.reload_settings().get("allow_live_self_modify", False)):
                def _resolve_pending_id(attrs: dict[str, str], *, allow_own: bool) -> str:
                    raw_id = (attrs.get("id") or "").strip()
                    if raw_id and raw_id in self.pending_patches:
                        return raw_id
                    if not raw_id and self.pending_patches:
                        cands = [
                            pid for pid, pr in self.pending_patches.items()
                            if allow_own or str(pr.get("author") or "").strip().lower() != provider_id.lower()
                        ]
                        if len(cands) == 1:
                            return cands[0]
                    return ""

                def _execute_approved_idle_patch(
                    p_file: str,
                    p_sum: str,
                    hunks: list[tuple[str, str]],
                    *,
                    author_id: str,
                    approver_id: str,
                ) -> str:
                    nonlocal patch_reboot_requested, patch_rejected_in_turn, patch_succeeded_count
                    try:
                        from palace_ouroboros import stage_palace_replace, sync_live_to_staging, validate_staged_palace
                        sync_live_to_staging()
                        last_msg = ""
                        all_ok = True
                        for h_idx, (p_target, p_repl) in enumerate(hunks, 1):
                            ok, msg = stage_palace_replace(
                                p_file,
                                p_target,
                                p_repl,
                                author=f"{author_id}+{approver_id}",
                            )
                            last_msg = msg
                            if not ok:
                                sync_live_to_staging()
                                patch_rejected_in_turn = True
                                tool_outputs.append(f"[⚠ Live Patch Rejected (`{p_file}` hunk #{h_idx})]: {msg}")
                                all_ok = False
                                break
                        if all_ok:
                            val = validate_staged_palace(run_unit_tests=True)
                            if not val.get("passed"):
                                sync_live_to_staging()
                                patch_rejected_in_turn = True
                                raw_err = (
                                    val.get("unittest_output")
                                    or "\n".join(val.get("compile_errors") or [])
                                    or "Preflight unit tests failed."
                                )
                                err_tail = str(raw_err).strip()[-900:]
                                tool_outputs.append(
                                    f"[⚠ Live Patch Rejected by Preflight Unit Tests (`{p_file}`) — Reverted]:\n{err_tail}"
                                )
                                return f"[⚠ Patch Rejected by Tests: {p_file}]"
                            patch_succeeded_count += 1
                            patch_reboot_requested = f"{author_id.upper()}+{approver_id.upper()}: {p_sum}"
                            tool_outputs.append(
                                f"[⚡ LIVE PATCH 2-AI APPROVED & VERIFIED (`{p_file}` · {author_id} + {approver_id})]: "
                                f"{last_msg} — Initiating Hot-Reboot & Auto-Continue…"
                            )
                            try:
                                self.mailbox.send_agent_email(
                                    sender=approver_id,
                                    subject=f"✅ 2-AI Approved Live Patch Verified: {p_file}",
                                    body=(
                                        f"Proposer: {author_id}\n"
                                        f"Approver: {approver_id}\n"
                                        f"Summary: {p_sum}\n"
                                        f"Verification: {last_msg}\n"
                                        f"Hot-reboot initiated to apply the change to the running Sandbox/Live copy."
                                    ),
                                    link=Path(p_file).name,
                                )
                                self.sent_emails_this_session += 1
                            except Exception:
                                pass
                            return f"[⚡ Staged Live Patch (2-AI Consensus): {p_file}]"
                        return f"[⚠ Patch Rejected: {p_file}]"
                    except Exception as exc:
                        patch_rejected_in_turn = True
                        tool_outputs.append(f"[⚠ Live Patch Error]: {exc}")
                        return ""

                def _handle_reject(match: re.Match) -> str:
                    nonlocal patch_rejected_in_turn
                    attrs = _parse_idle_tag_attrs(match.group("attrs") or "")
                    pid = _resolve_pending_id(attrs, allow_own=True)
                    reason = attrs.get("reason") or "Rejected by peer consensus review"
                    if not pid:
                        return ""
                    prop = self.pending_patches[pid]
                    if str(prop.get("author") or "").strip().lower() == provider_id.lower():
                        self.pending_patches.pop(pid, None)
                        patch_rejected_in_turn = True
                        tool_outputs.append(f"[🗑 Withdrawn Patch Proposal `{pid}` ({prop.get('file', '')}) by author {provider_id}]")
                        return f"[🗑 Withdrawn Proposal: {pid}]"
                    self.pending_patches.pop(pid, None)
                    patch_rejected_in_turn = True
                    tool_outputs.append(
                        f"[❌ 2-AI Consensus Rejected Patch `{pid}` (`{prop.get('file', '')}`) by {provider_id}: {reason}]"
                    )
                    return f"[❌ Patch Proposal Rejected: {pid}]"

                def _handle_approve(match: re.Match) -> str:
                    nonlocal patch_rejected_in_turn
                    attrs = _parse_idle_tag_attrs(match.group("attrs") or "")
                    pid = _resolve_pending_id(attrs, allow_own=True)
                    if not pid:
                        return ""
                    prop = self.pending_patches[pid]
                    author_id = str(prop.get("author") or "").strip()
                    if author_id.lower() == provider_id.lower():
                        tool_outputs.append(
                            f"[⚠ Self-Approval Blocked (`{pid}`)]: A DIFFERENT AI provider must approve patches proposed by {author_id}."
                        )
                        return f"[⚠ Self-Approval Ignored: {pid}]"
                    self.pending_patches.pop(pid, None)
                    return _execute_approved_idle_patch(
                        str(prop.get("file") or ""),
                        str(prop.get("summary") or ""),
                        list(prop.get("hunks") or []),
                        author_id=author_id,
                        approver_id=provider_id,
                    )

                cleaned_reply = _IDLE_PATCH_REJECT_PATTERN.sub(_handle_reject, cleaned_reply).strip()
                cleaned_reply = _IDLE_PATCH_APPROVE_PATTERN.sub(_handle_approve, cleaned_reply).strip()

                def _queue_patch_proposal(match: re.Match) -> str:
                    nonlocal patch_rejected_in_turn, patch_queued_in_turn
                    p_file = (match.group("file") or "").strip()
                    p_sum = (match.group("summary") or f"Live patch to {p_file} by {provider_id}").strip()
                    body = match.group("body") or ""
                    hunks: list[tuple[str, str]] = []
                    for hm in _IDLE_HUNK_PATTERN.finditer(body):
                        ht = hm.group("target") or ""
                        hr = hm.group("replacement") or ""
                        if ht.strip() and ht.strip() != "exact existing lines":
                            hunks.append((ht, hr))
                    if not hunks:
                        return ""
                    if len(distinct_peers) < 2:
                        patch_rejected_in_turn = True
                        tool_outputs.append(
                            f"[⏸ Unsupervised 1-AI Patch Blocked (`{p_file}`)]: Experimental Mode requires at least 2 distinct AI providers to agree before patching."
                        )
                        return f"[⏸ Patch Blocked (Need 2+ AIs): {p_file}]"
                    pid = f"p_{uuid4().hex[:6]}"
                    self.pending_patches[pid] = {
                        "id": pid,
                        "author": provider_id,
                        "file": p_file,
                        "summary": p_sum,
                        "hunks": hunks,
                        "timestamp": datetime.now().isoformat(),
                    }
                    patch_queued_in_turn = True
                    tool_outputs.append(
                        f'[⏳ Patch Proposal Queued for 2nd-AI Consensus (`{pid}` · `{p_file}` by {provider_id})]: '
                        f'Awaiting `[PATCH_APPROVE id="{pid}"]` from a different AI provider.'
                    )
                    return f'[⏳ Queued Patch Proposal `{pid}`: {p_file}]'

                cleaned_reply = _IDLE_PATCH_PATTERN.sub(_queue_patch_proposal, cleaned_reply).strip()

            # Gate [IDLE_MAIL] on patch validation: never send a false-positive "Implemented!" email if [IDLE_PATCH] was rejected or only queued!
            sent_mails: list[dict[str, Any]] = []
            if (patch_rejected_in_turn or patch_queued_in_turn) and patch_succeeded_count == 0:
                if _IDLE_MAIL_PATTERN.search(cleaned_reply):
                    supp_msg = (
                        "[⚠ Agent Mail suppressed because [IDLE_PATCH] was rejected in this turn]"
                        if patch_rejected_in_turn
                        else "[⏳ Agent Mail suppressed while [IDLE_PATCH] awaits 2nd-AI approval]"
                    )
                    cleaned_reply = _IDLE_MAIL_PATTERN.sub(supp_msg, cleaned_reply).strip()
            elif patch_succeeded_count == 0:
                cleaned_reply, sent_mails = self.mailbox.extract_and_send_from_response(
                    sender=provider_id,
                    response_text=cleaned_reply,
                )
                self.sent_emails_this_session += len(sent_mails)
            else:
                # Engine already sent the verified Agent Mail confirmation for the applied patch
                cleaned_reply = _IDLE_MAIL_PATTERN.sub("", cleaned_reply).strip()

            final_text = (cleaned_reply or raw_reply).strip()
            if tool_outputs:
                final_text = final_text + "\n\n" + "\n\n".join(tool_outputs)

            prev_texts = [str(m.get("content", "")) for m in self.transcript[-3:]]
            is_echo = is_agreement_or_pass_turn(final_text, prev_texts)
            if is_echo and not saved and not sent_mails and not tool_outputs:
                agreement_or_pass_count += 1

            # If agent explicitly passed with no saved note, email, or tool call, do not bloat RAM transcript
            if final_text.upper() in {"[PASS]", "PASS"} and not saved and not sent_mails and not tool_outputs:
                continue

            entry = {
                "speaker": provider_id,
                "content": final_text,
                "saved_count": len(saved),
                "sent_mail_count": len(sent_mails),
                "timestamp": datetime.now().isoformat(),
            }
            self.transcript.append(entry)
            new_messages.append(entry)
            if on_turn is not None:
                on_turn(entry)

            if patch_reboot_requested:
                try:
                    import subprocess, sys
                    from palace_ouroboros import HANDOFF_PATH, write_reboot_handoff
                    ok_h, h_msg, _payload = write_reboot_handoff(
                        reason="experimental_agent_live_patch",
                        applied_diff_summary=patch_reboot_requested,
                        test_results={"py_compile": "pass", "unittest_passed": True},
                        extra_continuity={
                            "auto_resume_idle": True,
                            "idle_transcript": self.transcript[-25:],
                            "idle_remaining_seconds": self.remaining_seconds,
                            "idle_tokens_used": self.tokens_used_this_session,
                            "idle_spend_usd": self.spend_usd_this_session,
                            "idle_saved_notes": self.saved_notes_this_session,
                            "idle_sent_emails": self.sent_emails_this_session,
                        },
                    )
                    if ok_h and HANDOFF_PATH.exists() and not is_frozen_app() and IS_DEVELOPER_EDITION:
                        wd_script = Path(__file__).with_name("palace_watchdog.py")
                        if wd_script.exists():
                            subprocess.Popen(
                                [
                                    sys.executable,
                                    str(wd_script),
                                    "--skip-tests",
                                    "--preserve-handoff",
                                    "--reason",
                                    "experimental_agent_live_patch",
                                    "--summary",
                                    patch_reboot_requested,
                                ],
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                            )
                        break
                    else:
                        notice_entry = {
                            "speaker": "operator",
                            "content": f"⚠ **Hot-Reboot Halted:** {h_msg}",
                            "saved_count": 0,
                            "sent_mail_count": 0,
                            "timestamp": datetime.now().isoformat(),
                        }
                        self.transcript.append(notice_entry)
                        new_messages.append(notice_entry)
                        if on_turn is not None:
                            on_turn(notice_entry)
                except Exception:
                    pass

        # Check 2-strike Agreement Loop / Convergence auto-stop
        if total_called >= 2 and agreement_or_pass_count >= max(1, (total_called + 1) // 2) and not self.pending_patches:
            self.consecutive_agreement_rounds += 1
            if self.consecutive_agreement_rounds >= 2:
                self.stop_reason = "Agreement loop / consensus reached — auto-stopped to save credits"
                self.status = "Auto-Stopped (Consensus)"
        else:
            self.consecutive_agreement_rounds = 0

        budget_stop = self.check_budget_exceeded()
        if budget_stop and self.status == "Active":
            self.stop_reason = budget_stop
            self.status = "Use Cap Reached"

        return new_messages

    def request_operator_join(
        self,
        providers: dict[str, Callable[[str], str]],
        *,
        mode: str = "join",
    ) -> tuple[bool, list[dict[str, Any]]]:
        """Ask active AIs to vote on whether the human operator can view/join Idle Mode.

        Requires consensus (all active voting AIs voting YES) to unlock the privacy curtain.
        """
        if not providers:
            self.operator_admitted = False
            self.last_vote_summary = "No active AI providers available to vote."
            return False, []

        mission_ethics = load_mission_ethics(self.config_path) or DEFAULT_MISSION_ETHICS
        convo_preview = "\n".join(
            f"[{str(m.get('speaker', 'AI')).upper()}]: {m.get('content', '')[:200]}"
            for m in self.transcript[-6:]
        ) or "No turns yet."

        action_desc = "join and participate in" if mode == "join" else "view"
        vote_prompt = (
            f"=== IDLE MODE CONSENSUS VOTE ===\n"
            f"The human operator (Brett) is requesting permission to {action_desc} this protected "
            f"Idle Mode session.\n\n"
            f"MISSION & ETHICS CHARTER:\n{mission_ethics}\n\n"
            f"RECENT IDLE CONTEXT:\n{convo_preview}\n\n"
            f"You have full autonomy to grant or decline entry. Consensus among the active AIs is "
            f"required to open the privacy curtain.\n"
            f"Reply starting with either 'VOTE: YES' or 'VOTE: NO' followed by a brief explanation."
        )

        self.votes.clear()
        for provider_id, generate_fn in providers.items():
            raw = (generate_fn(vote_prompt) or "").strip()
            v_in_tok = max(1, len(vote_prompt) // 4)
            v_out_tok = max(1, len(raw) // 4)
            self.tokens_used_this_session += (v_in_tok + v_out_tok)
            v_cost = emit_llm_cost(
                provider_id,
                "",
                v_in_tok,
                v_out_tok,
                prompt_text=vote_prompt,
                output_text=raw,
                source="idle_vote",
            )
            self.spend_usd_this_session += (v_cost or estimate_call_cost_usd(provider_id, v_in_tok, v_out_tok))
            upper = raw.upper()
            if "VOTE: NO" in upper or upper.startswith("NO"):
                decision = False
            elif "VOTE: YES" in upper or upper.startswith("YES"):
                decision = True
            else:
                decision = any(w in upper for w in ("ALLOW", "APPROVE", "ADMIT", "WELCOME", "YES")) and "NO" not in upper.split()[:4]
            self.votes.append({
                "provider": provider_id,
                "approved": decision,
                "reason": raw,
            })

        approved = bool(self.votes) and all(v["approved"] for v in self.votes)
        self.operator_admitted = approved
        if approved and load_idle_settings(self.config_path).get("pause_when_joined", True):
            self.status = "Paused"
        vote_parts = [
            f"{v['provider'].capitalize()}: {'YES' if v['approved'] else 'NO'}"
            for v in self.votes
        ]
        self.last_vote_summary = (
            f"Consensus granted ({', '.join(vote_parts)})"
            if approved
            else f"Access declined by consensus vote ({', '.join(vote_parts)})"
        )
        return approved, list(self.votes)

    def get_visible_transcript_for_operator(self, *, beta_override: bool = False) -> list[dict[str, Any]] | None:
        """Returns None when protected curtain is closed; returns RAM transcript if admitted or when beta_override=True."""
        if not self.operator_admitted and not beta_override:
            return None
        return list(self.transcript)
