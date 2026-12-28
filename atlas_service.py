"""Static best-effort architecture atlas for Fairybread's codebase.

The atlas is an AST snapshot for fast agent context querying (< 0.5s rebuild target).
Dynamic Qt signal connections, runtime dispatch, and lazy imports are omitted.
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
import inspect
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any

_LOCK = threading.RLock()
_EXCLUDED_DIRS = {
    ".git", ".venv", "venv", ".build_venv", "store_build", "__pycache__", "backups", "mempalace",
    "exp_mempalace", "node_modules", "dist", "build", ".mypy_cache",
}
_EXCLUDED_WORKSPACE_DIRS = {
    ".git", ".venv", "venv", ".build_venv", "store_build", "node_modules", "__pycache__", "dist", "build",
    ".fairybread", "backups", "last_known_good", "staging", "editions",
    "quarantine", "mempalace", "exp_mempalace", ".mypy_cache",
}
_MAX_QUERY_CHARS = 12000


def _sandbox_root() -> Path:
    try:
        import palace_ouroboros  # type: ignore
        root = getattr(palace_ouroboros, "SANDBOX_ROOT", None)
        if root:
            return Path(root).expanduser().resolve()
    except Exception:
        pass
    fallback = os.environ.get("IDLE_SANDBOX_ROOT", "").strip()
    if fallback:
        return Path(fallback).expanduser().resolve()
    for cand in (
        Path(r"C:\Palace_Idle_Sandbox"),
        Path.cwd() / "exp_mempalace",
        Path.cwd(),
    ):
        try:
            if cand.exists():
                return cand.resolve()
        except OSError:
            continue
    return (Path(__file__).resolve().parent / "exp_mempalace").resolve()


def _atlas_path() -> Path:
    return _sandbox_root() / "atlas_graph.json"


def _flows_path() -> Path:
    return _sandbox_root() / "atlas_flows.json"


def _atomic_json_write(path: Path, value: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return path


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return default


def _default_source_root() -> Path:
    try:
        import palace_ouroboros  # type: ignore
        live = getattr(palace_ouroboros, "LIVE_DIR", None)
        if live:
            return Path(live).expanduser().resolve()
    except Exception:
        pass
    return Path(__file__).resolve().parent


def _fallback_python_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name.lower() not in _EXCLUDED_DIRS)
        for name in files:
            if name.endswith(".py"):
                found.append(Path(current) / name)
    return sorted(found)


def _editable_python_files(root: Path) -> list[Path]:
    """Safely resolve Python files handling both Path lists and (Path, relposix) tuples."""
    try:
        import palace_ouroboros  # type: ignore
        iterator = getattr(palace_ouroboros, "_iter_editable_py_files", None)
        if callable(iterator):
            candidates: Any = None
            try:
                candidates = iterator(root)
            except TypeError:
                candidates = iterator()
            if candidates is not None:
                paths: list[Path] = []
                for item in candidates:
                    if isinstance(item, (tuple, list)) and len(item) >= 1:
                        raw_path = item[0]
                    else:
                        raw_path = item
                    path = Path(raw_path)
                    if not path.is_absolute():
                        path = root / path
                    if path.suffix.lower() == ".py" and path.is_file():
                        paths.append(path.resolve())
                if paths:
                    return sorted(set(paths))
    except Exception:
        pass
    return _fallback_python_files(root)


def _signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    try:
        args = ast.unparse(node.args)
    except Exception:
        args = "..."
    prefix = "async " if isinstance(node, ast.AsyncFunctionDef) else ""
    return f"{prefix}{node.name}({args})"


def _end_line(node: ast.AST) -> int:
    return int(getattr(node, "end_lineno", getattr(node, "lineno", 1)) or 1)


def _atomic_text_write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return path


class _StaticCalls(ast.NodeVisitor):
    def __init__(self, caller: str) -> None:
        self.caller = caller
        self.items: list[tuple[str, str, int]] = []
        self.seen: set[tuple[str, str]] = set()

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name):
            target = func.id
        elif isinstance(func, ast.Attribute):
            target = func.attr
        else:
            target = ""
        key = (self.caller, target)
        if (
            target
            and not (target.startswith("__") and target.endswith("__"))
            and key not in self.seen
        ):
            self.seen.add(key)
            self.items.append(
                (self.caller, target, int(getattr(node, "lineno", 1)))
            )
        self.generic_visit(node)


def _doc_summary(node: ast.AST) -> str:
    try:
        doc = ast.get_docstring(node) or ""
    except (TypeError, ValueError):
        return ""
    return next((line.strip() for line in doc.splitlines() if line.strip()), "")


def _imports(tree: ast.AST) -> list[str]:
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.add("." * int(node.level or 0) + (node.module or ""))
    return sorted(found)


def _parse_module(path: Path, root: Path, text: str) -> dict[str, Any]:
    tree = ast.parse(text, filename=str(path))
    try:
        relpath = path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        relpath = path.name
    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []
    raw_calls: list[tuple[str, str, int]] = []
    seen_calls: set[tuple[str, str]] = set()

    def collect_calls(node: ast.AST, caller: str) -> None:
        visitor = _StaticCalls(caller)
        visitor.visit(node)
        for call_caller, target, line in visitor.items:
            key = (call_caller, target)
            if key not in seen_calls:
                seen_calls.add(key)
                raw_calls.append((call_caller, target, line))

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            methods: list[dict[str, Any]] = []
            for child in node.body:
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    methods.append({
                        "name": child.name,
                        "start_line": int(child.lineno),
                        "end_line": _end_line(child),
                        "signature": _signature(child),
                        "doc": _doc_summary(child),
                    })
                    collect_calls(child, f"{node.name}.{child.name}")
            classes.append({
                "name": node.name,
                "start_line": int(node.lineno),
                "end_line": _end_line(node),
                "doc": _doc_summary(node),
                "methods": methods,
            })
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append({
                "name": node.name,
                "start_line": int(node.lineno),
                "end_line": _end_line(node),
                "signature": _signature(node),
                "doc": _doc_summary(node),
            })
            collect_calls(node, node.name)

    return {
        "relpath": relpath,
        "line_count": len(text.splitlines()),
        "doc": _doc_summary(tree),
        "classes": classes,
        "functions": functions,
        "imports": _imports(tree),
        "calls": [],
        "_raw_calls": raw_calls,
        "stale_syntax_error": False,
    }


def rebuild_atlas_graph(base_dir: Path | None = None) -> dict[str, Any]:
    """Rebuild an AST atlas; retain previous module state on temporary SyntaxErrors."""
    started = time.perf_counter()
    with _LOCK:
        root = Path(base_dir).expanduser().resolve() if base_dir is not None else _default_source_root()
        previous = _read_json(_atlas_path(), {})
        old_modules = previous.get("modules", {}) if isinstance(previous, dict) else {}
        if not isinstance(old_modules, dict):
            old_modules = {}
        modules: dict[str, Any] = {}
        parse_errors: list[dict[str, str]] = []

        for path in _editable_python_files(root):
            try:
                relpath = path.resolve().relative_to(root.resolve()).as_posix()
            except (ValueError, OSError):
                relpath = path.name
            try:
                st = path.stat()
                mtime_ns = int(st.st_mtime_ns)
                size = int(st.st_size)
                old = old_modules.get(relpath)
                cached_calls = old.get("_raw_calls") if isinstance(old, dict) else None
                cache_has_complete_calls = (
                    isinstance(cached_calls, list)
                    and all(
                        isinstance(call, (list, tuple))
                        and len(call) == 3
                        and isinstance(call[0], str)
                        and isinstance(call[1], str)
                        and isinstance(call[2], int)
                        for call in cached_calls
                    )
                )
                if (
                    isinstance(old, dict)
                    and cache_has_complete_calls
                    and old.get("mtime_ns") == mtime_ns
                    and old.get("size") == size
                    and not old.get("stale_syntax_error")
                ):
                    modules[relpath] = old
                    continue

                text = path.read_text(encoding="utf-8-sig", errors="replace")
                entry = _parse_module(path, root, text)
                entry["mtime_ns"] = mtime_ns
                entry["size"] = size
                modules[entry["relpath"]] = entry
            except SyntaxError as exc:
                old = old_modules.get(relpath)
                if isinstance(old, dict):
                    retained = dict(old)
                    retained["stale_syntax_error"] = True
                    retained["mtime_ns"] = int(st.st_mtime_ns)
                    retained["size"] = int(st.st_size)
                    modules[relpath] = retained
                else:
                    modules[relpath] = {
                        "relpath": relpath,
                        "line_count": 0,
                        "classes": [],
                        "functions": [],
                        "imports": [],
                        "calls": [],
                        "stale_syntax_error": True,
                        "mtime_ns": int(st.st_mtime_ns),
                        "size": int(st.st_size),
                    }
                parse_errors.append({
                    "file": relpath,
                    "error": f"SyntaxError: {exc.msg}",
                    "line": str(exc.lineno or ""),
                })
            except (OSError, UnicodeError) as exc:
                parse_errors.append({"file": relpath, "error": f"{type(exc).__name__}: {exc}"})

        repo_symbols: set[str] = set()
        for mod in modules.values():
            for cls in mod.get("classes", []):
                name = str(cls.get("name", ""))
                if name and not (name.startswith("__") and name.endswith("__")):
                    repo_symbols.add(name)
                for method in cls.get("methods", []):
                    name = str(method.get("name", ""))
                    if name and not (name.startswith("__") and name.endswith("__")):
                        repo_symbols.add(name)
            for function in mod.get("functions", []):
                name = str(function.get("name", ""))
                if name and not (name.startswith("__") and name.endswith("__")):
                    repo_symbols.add(name)

        for mod in modules.values():
            raw_calls = mod.get("_raw_calls")
            if isinstance(raw_calls, list):
                filtered: list[dict[str, Any]] = []
                for item in raw_calls:
                    try:
                        caller, target, line = item
                    except (TypeError, ValueError):
                        continue
                    if str(target) in repo_symbols:
                        filtered.append({
                            "caller": str(caller),
                            "target": str(target),
                            "line": int(line),
                        })
                mod["calls"] = filtered
            else:
                filtered = []
                for call in mod.get("calls", []):
                    if not isinstance(call, dict):
                        continue
                    if str(call.get("target", "")) in repo_symbols:
                        filtered.append(call)
                mod["calls"] = filtered

        class_count = sum(len(item.get("classes", [])) for item in modules.values())
        function_count = sum(
            len(item.get("functions", []))
            + sum(len(cls.get("methods", [])) for cls in item.get("classes", []))
            for item in modules.values()
        )
        total_lines = sum(
            int(item.get("line_count", 0) or 0) for item in modules.values()
        )
        result: dict[str, Any] = {
            "version": 1,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "base_dir": str(root),
            "elapsed_build_ms": round((time.perf_counter() - started) * 1000, 2),
            "counts": {
                "modules": len(modules),
                "classes": class_count,
                "functions_and_methods": function_count,
                "total_lines": total_lines,
                "parse_errors": len(parse_errors),
            },
            "modules": modules,
            "parse_errors": parse_errors,
            "limitations": "Static best-effort AST graph; dynamic Qt signals, lazy imports, and runtime dispatch may be absent.",
        }
        _atomic_json_write(_atlas_path(), result)

        try:
            markdown = render_architecture_map_markdown(result, load_atlas_flows())
        except Exception:
            markdown = None
        if markdown is not None:
            try:
                _atomic_text_write(_sandbox_root() / "ARCHITECTURE_MAP.md", markdown)
            except OSError:
                pass
            if root.exists():
                try:
                    _atomic_text_write(root / "ARCHITECTURE_MAP.md", markdown)
                except OSError:
                    pass

        result["elapsed_build_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return result


_INITIAL_FLOWS: dict[str, Any] = {
    "coding_pipeline": {
        "summary": "User request -> context & policy -> provider/council work -> reviewed patch -> validation -> promotion.",
        "steps": ["request", "access_policy", "orchestrator", "provider_or_council", "idle_patch_validation", "staging", "promotion"],
        "invariants": [
            "Respect write exclusions and approval policy before modifying files.",
            "Review the exact diff and compile changed Python files before promotion.",
            "Do not describe staged or proposed changes as live until verified.",
        ],
    },
    "credit_guard_waiting_jobs": {
        "summary": "Provider credit or cooldown conditions defer eligible work without losing or duplicating jobs.",
        "steps": ["job_claim", "provider_policy_check", "wallet_or_cooldown_check", "wait_or_run", "record_result"],
        "invariants": [
            "A waiting job remains recoverable and is not reported as completed.",
            "Cooldown timestamps are treated as provider state, not universal vendor capability limits.",
            "Repeated identical failures are bounded and do not create unbounded retry loops.",
        ],
    },
    "voice_talk_mode": {
        "summary": "Talk Mode coordinates microphone input, speech recognition, response generation, and speech output.",
        "steps": ["capture", "transcribe", "route_request", "generate_response", "select_voice", "speak", "stop_or_cleanup"],
        "invariants": [
            "Stopping or disabling Talk Mode releases active audio resources.",
            "Voice selection follows active speech engine settings.",
            "Input-only and full conversation modes remain distinguishable.",
        ],
    },
    "picture_studio": {
        "summary": "Picture Studio turns a user-approved visual request into a generated image and presents the result.",
        "steps": ["request", "prompt_and_options", "consent_or_policy_check", "image_provider", "result_validation", "display_or_save"],
        "invariants": [
            "Do not generate an image unless explicitly requested.",
            "Provider failures surface without claiming a false successful image.",
            "Preserve requested output intent and content safeguards.",
        ],
    },
}


def load_atlas_flows() -> dict[str, Any]:
    raw = _read_json(_flows_path(), {})
    flows = dict(raw) if isinstance(raw, dict) else {}
    changed = False
    for name, spec in _INITIAL_FLOWS.items():
        if name not in flows or not isinstance(flows[name], dict):
            flows[name] = json.loads(json.dumps(spec))
            changed = True
    if changed:
        save_atlas_flows(flows)
    return flows


def save_atlas_flows(flows: dict[str, Any]) -> Path:
    if not isinstance(flows, dict):
        raise TypeError("flows must be a dictionary")
    merged = dict(flows)
    for name, spec in _INITIAL_FLOWS.items():
        if name not in merged or not isinstance(merged[name], dict):
            merged[name] = json.loads(json.dumps(spec))
    return _atomic_json_write(_flows_path(), merged)


def _load_graph() -> dict[str, Any]:
    """Return the in-memory atlas, rebuilding it when the source tree changes.

    The source-file fingerprint catches additions, edits, and removals—including
    an empty source tree—without reading the persisted JSON on every query.
    """
    with _LOCK:
        root = _default_source_root()
        files = _editable_python_files(root)
        fingerprint_items: list[tuple[str, int, int]] = []
        for path in files:
            try:
                stat = path.stat()
                fingerprint_items.append(
                    (str(path.resolve()), int(stat.st_mtime_ns), int(stat.st_size))
                )
            except OSError:
                # Treat an inaccessible or disappearing file as a changed tree.
                fingerprint_items.append((str(path), -1, -1))
        fingerprint = (str(root.resolve()), tuple(sorted(fingerprint_items)))

        cached_graph = getattr(_load_graph, "_cached_graph", None)
        cached_fingerprint = getattr(_load_graph, "_cached_fingerprint", None)
        if cached_graph is not None and cached_fingerprint == fingerprint:
            return cached_graph

        # Rebuild rather than trust a disk cache with no source fingerprint:
        # it may contain entries for files removed while the process was down.
        graph = rebuild_atlas_graph(root)
        if not isinstance(graph, dict) or not isinstance(graph.get("modules"), dict):
            graph = {"modules": {}}
        _load_graph._cached_graph = graph
        _load_graph._cached_fingerprint = fingerprint
        return graph


def atlas_index(max_modules: int = 60) -> str:
    graph = _load_graph()
    modules = graph.get("modules", {})
    cap = max(1, min(200, int(max_modules)))
    lines = [
        f"Fairybread static architecture atlas — {len(modules)} modules",
        "Best-effort AST snapshot; dynamic wiring may be absent.",
    ]
    for relpath in sorted(modules)[:cap]:
        entry = modules[relpath]
        symbols = [item["name"] for item in entry.get("classes", [])]
        symbols.extend(item["name"] for item in entry.get("functions", []))
        preview = ", ".join(symbols[:8]) or "(no top-level symbols)"
        if len(symbols) > 8:
            preview += ", …"
        flag = " [STALE_SYNTAX]" if entry.get("stale_syntax_error") else ""
        lines.append(f"- {relpath} ({entry.get('line_count', 0)} lines){flag}: {preview}")
    if len(modules) > cap:
        lines.append(f"… {len(modules) - cap} more modules omitted.")
    return "\n".join(lines)[:_MAX_QUERY_CHARS]


def atlas_flow(flow_name: str) -> str:
    flows = load_atlas_flows()
    key = str(flow_name or "").strip()
    if key not in flows:
        matches = [name for name in flows if key.lower() in name.lower()]
        if len(matches) == 1:
            key = matches[0]
        else:
            return "Flow not found. Available flows: " + ", ".join(sorted(flows))
    return json.dumps({"name": key, **flows[key]}, ensure_ascii=False, indent=2)[:_MAX_QUERY_CHARS]


def atlas_symbol(query: str, max_hits: int = 12) -> str:
    term = str(query or "").strip().lower()
    if not term:
        return "Enter a symbol or file name to search the static atlas."
    graph = _load_graph()
    modules = graph.get("modules", {})
    candidates: list[dict[str, Any]] = []
    for relpath, module in modules.items():
        for cls in module.get("classes", []):
            cls_name = cls.get("name", "")
            candidates.append({
                "file": relpath,
                "name": cls_name,
                "display": f"class {cls_name}",
                "start": cls.get("start_line"),
                "end": cls.get("end_line"),
                "signature": f"class {cls_name}",
            })
            for method in cls.get("methods", []):
                candidates.append({
                    "file": relpath,
                    "name": f"{cls_name}.{method['name']}",
                    "display": f"{cls_name}.{method.get('signature', '')}",
                    "start": method.get("start_line"),
                    "end": method.get("end_line"),
                    "signature": method.get("signature", ""),
                })
        for function in module.get("functions", []):
            candidates.append({
                "file": relpath,
                "name": function["name"],
                "display": function.get("signature", ""),
                "start": function.get("start_line"),
                "end": function.get("end_line"),
                "signature": function.get("signature", ""),
            })
    matches = [
        item for item in candidates
        if term in item["name"].lower()
        or term in item["file"].lower()
        or term in item["signature"].lower()
    ]
    cap = max(1, min(50, int(max_hits)))
    matches.sort(key=lambda item: (item["name"].lower() != term, item["file"], item["start"] or 0))
    lines: list[str] = []
    for item in matches[:cap]:
        callers: list[str] = []
        for relpath, module in modules.items():
            for call in module.get("calls", []):
                if call.get("target", "").lower() == item["name"].split(".")[-1].lower():
                    callers.append(f"{relpath}:{call.get('line')} ({call.get('caller')})")
        unique_callers = list(dict.fromkeys(callers))
        caller_text = ", ".join(unique_callers[:8]) if unique_callers else "none found statically"
        lines.append(
            f"{item['file']}:{item['start']}-{item['end']} "
            f"{item['display']} — static callers: {caller_text}"
        )
    if not lines:
        return f"No static symbol matches for {query!r}."
    if len(matches) > cap:
        lines.append(f"… {len(matches) - cap} additional matches omitted.")
    return "\n".join(lines)[:_MAX_QUERY_CHARS]


def render_architecture_map_markdown(
    graph: dict[str, Any],
    flows: dict[str, Any] | None = None,
    *,
    title: str = "Codebase Architecture Map",
) -> str:
    modules = graph.get("modules", {})
    modules = modules if isinstance(modules, dict) else {}
    counts = graph.get("counts", {})
    counts = counts if isinstance(counts, dict) else {}
    lines = [
        f"# {title}",
        "",
        f"- **Base directory:** `{graph.get('base_dir', '')}`",
        f"- **Generated (UTC):** {graph.get('generated_at', '')}",
        f"- **Totals:** {counts.get('modules', len(modules))} modules, "
        f"{counts.get('classes', 0)} classes, "
        f"{counts.get('functions_and_methods', 0)} functions and methods, "
        f"{counts.get('total_lines', 0)} lines",
        "- Automatically refreshed when the atlas is rebuilt after edits.",
        "",
        "## System Flows & Invariants",
        "",
    ]
    for name, spec in sorted((flows or {}).items()):
        if not isinstance(spec, dict):
            continue
        lines.extend([f"### {str(name).replace('_', ' ').title()}", ""])
        summary = str(spec.get("summary", "")).strip()
        if summary:
            lines.extend([summary, ""])
        steps = spec.get("steps", [])
        if isinstance(steps, list) and steps:
            lines.extend(["**Steps:** " + " -> ".join(map(str, steps)), ""])
        invariants = spec.get("invariants", [])
        if isinstance(invariants, list) and invariants:
            lines.append("**Invariants:**")
            lines.extend(f"- {item}" for item in invariants)
            lines.append("")

    lines.extend(["## Module Directory", ""])
    for relpath, mod in sorted(modules.items(), key=lambda item: str(item[0])):
        if not isinstance(mod, dict):
            continue
        lines.extend([
            f"### `{relpath}` — {mod.get('line_count', 0)} lines",
            "",
        ])
        doc = str(mod.get("doc", "")).strip()
        if doc:
            lines.extend([doc, ""])

        symbols: list[tuple[int, int, str, str]] = []
        for cls in mod.get("classes", []):
            if not isinstance(cls, dict):
                continue
            symbols.append((
                int(cls.get("start_line", 0) or 0),
                int(cls.get("end_line", 0) or 0),
                f"class {cls.get('name', '')}",
                str(cls.get("doc", "")).strip(),
            ))
            for method in cls.get("methods", []):
                if isinstance(method, dict):
                    symbols.append((
                        int(method.get("start_line", 0) or 0),
                        int(method.get("end_line", 0) or 0),
                        f"{cls.get('name', '')}.{method.get('name', '')}",
                        str(method.get("doc", "")).strip(),
                    ))
        for function in mod.get("functions", []):
            if isinstance(function, dict):
                symbols.append((
                    int(function.get("start_line", 0) or 0),
                    int(function.get("end_line", 0) or 0),
                    str(function.get("name", "")),
                    str(function.get("doc", "")).strip(),
                ))
        for symbol in mod.get("symbols", []):
            if isinstance(symbol, dict):
                kind = str(symbol.get("kind", "symbol")).strip()
                name = str(symbol.get("name", "")).strip()
                symbols.append((
                    int(symbol.get("start_line", 0) or 0),
                    int(symbol.get("end_line", 0) or 0),
                    f"{kind} {name}".strip(),
                    str(symbol.get("doc", "")).strip(),
                ))
        symbols.sort(key=lambda item: (item[0], item[2]))
        if symbols:
            lines.append("**Key symbols:**")
            for start, end, name, symbol_doc in symbols[:10]:
                suffix = f" — {symbol_doc}" if symbol_doc else ""
                lines.append(f"- `{name}` ({start}-{end}){suffix}")
            lines.append("")

        imports = mod.get("imports", [])
        if isinstance(imports, list) and imports:
            deps = sorted({str(item) for item in imports if str(item)})
            if deps:
                preview = ", ".join(f"`{item}`" for item in deps[:8])
                if len(deps) > 8:
                    preview += f" (+{len(deps) - 8} more)"
                lines.extend([f"**Top dependencies:** {preview}", ""])
    return "\n".join(lines).rstrip() + "\n"


def _workspace_comment_summary(lines: list[str]) -> str:
    for line in lines[:80]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(("//", "#", "--", "%")):
            summary = stripped.lstrip("/#-% ").strip()
            if summary:
                return summary
        if stripped.startswith(("/*", "<!--")):
            summary = stripped[2:].lstrip("*- ").strip()
            if summary:
                return summary
        if not stripped.startswith(("*", "*/", "-->")):
            break
    return ""


def _workspace_outline(path: Path, root: Path, text: str) -> dict[str, Any]:
    lines = text.splitlines()
    suffix = path.suffix.lower()
    symbols: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int]] = set()

    def add(kind: str, name: str, line_no: int) -> None:
        name = name.strip().rstrip("{;")
        if not name:
            return
        key = (kind, name, line_no)
        if key not in seen:
            seen.add(key)
            symbols.append({
                "kind": kind,
                "name": name[:160],
                "start_line": line_no,
                "end_line": line_no,
            })

    for number, line in enumerate(lines, 1):
        match = re.match(
            r"^\s*(?:(?:export|default|public|private|protected|static|abstract|async|virtual|override)\s+)*class\s+([A-Za-z_$][\w$]*)",
            line,
        )
        if match:
            add("class", match.group(1), number)

        match = re.match(
            r"^\s*(?:(?:export|default|async|public|private|protected|static)\s+)*function\s+([A-Za-z_$][\w$]*)",
            line,
        )
        if match:
            add("function", match.group(1), number)

        match = re.match(
            r"^\s*export\s+(?:default\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)",
            line,
        )
        if match:
            add("export", match.group(1), number)
        elif re.match(r"^\s*export\s+", line):
            add("export", line.strip(), number)

        if suffix == ".css":
            match = re.match(r"^\s*([^@{}][^{}]*)\s*\{", line)
            if match:
                add("selector", match.group(1).strip(), number)
        elif suffix == ".html":
            match = re.match(r"^\s*<([A-Za-z][\w:-]*)\b([^>]*)>", line)
            if match:
                heading = f"<{match.group(1)}{match.group(2)}>"
                add("element", heading, number)

        if suffix in {".cs", ".cpp", ".c", ".h", ".js", ".ts", ".tsx", ".jsx"}:
            match = re.match(
                r"^\s*(?:(?:public|private|protected|internal|static|virtual|override|async| "
                r"export|readonly|final|inline|[\w:<>,\[\]?*&]+\s+)+)?"
                r"([A-Za-z_$][\w$]*)\s*\([^;]*\)\s*(?:\{|=>)",
                line,
            )
            if match and match.group(1) not in {"if", "for", "while", "switch", "catch"}:
                add("method", match.group(1), number)

        if suffix == ".sql":
            match = re.match(
                r"^\s*CREATE\s+(?:(?:OR\s+REPLACE|TEMP(?:ORARY)?|UNIQUE)\s+)*"
                r"(MATERIALIZED\s+VIEW|TABLE|VIEW|FUNCTION|PROCEDURE|TRIGGER|INDEX|SCHEMA|TYPE)"
                r"\s+(?:IF\s+NOT\s+EXISTS\s+)?([`\"\[]?[\w.$-]+[`\"\]]?)",
                line,
                re.IGNORECASE,
            )
            if match:
                object_name = match.group(2).strip("`\"[]")
                add(f"sql {match.group(1).lower()}", object_name, number)

    try:
        relpath = path.resolve().relative_to(root).as_posix()
    except (ValueError, OSError):
        relpath = path.name
    return {
        "relpath": relpath,
        "line_count": len(lines),
        "doc": _workspace_comment_summary(lines),
        "classes": [],
        "functions": [],
        "symbols": symbols,
        "imports": [],
        "calls": [],
        "stale_syntax_error": False,
    }


def rebuild_workspace_atlas(
    workspace_root: Path | str,
    *,
    write_markdown: bool = True,
) -> dict[str, Any]:
    root = Path(workspace_root).expanduser().resolve()
    cache_path = root / ".fairybread" / "atlas_graph.json"
    previous = _read_json(cache_path, {})
    old_modules = previous.get("modules", {}) if isinstance(previous, dict) else {}
    if not isinstance(old_modules, dict):
        old_modules = {}

    modules: dict[str, Any] = {}
    parse_errors: list[dict[str, str]] = []
    extensions = {
        ".py", ".js", ".ts", ".tsx", ".jsx", ".cs", ".cpp", ".c",
        ".h", ".html", ".css", ".sql",
    }
    paths: list[Path] = []
    for current, dirs, files in os.walk(root):
        dirs[:] = sorted(
            name for name in dirs
            if name.lower() not in _EXCLUDED_WORKSPACE_DIRS
        )
        for name in files:
            candidate = Path(current) / name
            if candidate.suffix.lower() in extensions:
                paths.append(candidate)

    for path in sorted(paths):
        try:
            relpath = path.resolve().relative_to(root).as_posix()
        except (ValueError, OSError):
            relpath = path.name
        stat = None
        try:
            stat = path.stat()
            mtime_ns = int(stat.st_mtime_ns)
            size = int(stat.st_size)
            old = old_modules.get(relpath)
            if (
                isinstance(old, dict)
                and old.get("mtime_ns") == mtime_ns
                and old.get("size") == size
                and not old.get("stale_syntax_error")
            ):
                modules[relpath] = old
                continue

            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if path.suffix.lower() == ".py":
                entry = _parse_module(path, root, text)
            else:
                entry = _workspace_outline(path, root, text)
            entry["mtime_ns"] = mtime_ns
            entry["size"] = size
            modules[relpath] = entry
        except SyntaxError as exc:
            old = old_modules.get(relpath)
            if isinstance(old, dict):
                entry = dict(old)
                entry["stale_syntax_error"] = True
                if stat is not None:
                    entry["mtime_ns"] = int(stat.st_mtime_ns)
                    entry["size"] = int(stat.st_size)
                modules[relpath] = entry
            else:
                modules[relpath] = {
                    "relpath": relpath,
                    "line_count": 0,
                    "doc": "",
                    "classes": [],
                    "functions": [],
                    "symbols": [],
                    "imports": [],
                    "calls": [],
                    "_raw_calls": [],
                    "stale_syntax_error": True,
                    "mtime_ns": int(stat.st_mtime_ns) if stat else 0,
                    "size": int(stat.st_size) if stat else 0,
                }
            parse_errors.append({
                "file": relpath,
                "error": f"SyntaxError: {exc.msg}",
                "line": str(exc.lineno or ""),
            })
        except (OSError, UnicodeError) as exc:
            parse_errors.append({
                "file": relpath,
                "error": f"{type(exc).__name__}: {exc}",
            })

    repo_symbols: set[str] = set()
    for mod in modules.values():
        for cls in mod.get("classes", []):
            name = str(cls.get("name", ""))
            if name and not (name.startswith("__") and name.endswith("__")):
                repo_symbols.add(name)
            for method in cls.get("methods", []):
                name = str(method.get("name", ""))
                if name and not (name.startswith("__") and name.endswith("__")):
                    repo_symbols.add(name)
        for function in mod.get("functions", []):
            name = str(function.get("name", ""))
            if name and not (name.startswith("__") and name.endswith("__")):
                repo_symbols.add(name)

    for mod in modules.values():
        raw_calls = mod.get("_raw_calls")
        if isinstance(raw_calls, list):
            filtered = []
            for item in raw_calls:
                try:
                    caller, target, line = item
                except (TypeError, ValueError):
                    continue
                if str(target) in repo_symbols:
                    filtered.append({
                        "caller": str(caller),
                        "target": str(target),
                        "line": int(line),
                    })
            mod["calls"] = filtered
        else:
            mod["calls"] = [
                call for call in mod.get("calls", [])
                if isinstance(call, dict)
                and str(call.get("target", "")) in repo_symbols
            ]

    counts = {
        "modules": len(modules),
        "classes": sum(len(mod.get("classes", [])) for mod in modules.values()),
        "functions_and_methods": sum(
            len(mod.get("functions", []))
            + sum(len(cls.get("methods", [])) for cls in mod.get("classes", []))
            + len(mod.get("symbols", []))
            for mod in modules.values()
        ),
        "total_lines": sum(
            int(mod.get("line_count", 0) or 0) for mod in modules.values()
        ),
        "parse_errors": len(parse_errors),
    }
    graph: dict[str, Any] = {
        "version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_dir": str(root),
        "counts": counts,
        "modules": modules,
        "parse_errors": parse_errors,
        "limitations": "Best-effort Python AST and regex outlines for common web/app files.",
    }
    _atomic_json_write(cache_path, graph)
    if write_markdown:
        _atomic_text_write(
            root / "ARCHITECTURE_MAP.md",
            render_architecture_map_markdown(
                graph, load_atlas_flows(), title="Workspace Architecture Map"
            ),
        )
    return graph


def read_workspace_map(workspace_root: Path | str, max_chars: int = 12000) -> str:
    root = Path(workspace_root).expanduser().resolve()
    map_path = root / "ARCHITECTURE_MAP.md"
    if not map_path.is_file():
        rebuild_workspace_atlas(root)
    try:
        content = map_path.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return ""
    limit = max(0, int(max_chars))
    if len(content) <= limit:
        return content
    if limit == 0:
        return ""
    boundary = content.rfind("\n", 0, limit + 1)
    return content[:boundary if boundary > 0 else limit]