r"""Agent Skills service for Fairybread.

Skills live under:
    %LOCALAPPDATA%\Fairybread\skills\<skill_id>\SKILL.md

State lives in:
    %LOCALAPPDATA%\Fairybread\skills\skills_state.json

Stdlib only. New imports default to disabled.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

try:
    from palace_config import get_appdata_root
except Exception:
    def get_appdata_root() -> Path:
        return Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "Fairybread"

SCRIPT_EXTENSIONS = {
    ".py", ".js", ".ts", ".sh", ".bash", ".ps1", ".bat", ".cmd",
    ".exe", ".dll", ".so", ".dylib", ".vbs", ".wsf", ".pl", ".rb",
}

_RESERVED_IDS = {
    "con", "prn", "aux", "nul",
    "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
    "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
}

_STATE_LOCK = threading.RLock()
_STATE_VERSION = 1
_MAX_BODY_CHARS = 6000
_MAX_TOTAL_CHARS = 12000
_MAX_ENABLED_SCAN = 50

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your",
    "you", "use", "when", "what", "how", "are", "can", "will", "should",
    "skill", "skills", "agent", "agents", "please", "need", "want",
}

_TOKEN_RE = re.compile(r"[a-z0-9_]+")

def get_skills_root() -> Path:
    root = Path(get_appdata_root()) / "skills"
    root.mkdir(parents=True, exist_ok=True)
    return root

def get_skills_state_path() -> Path:
    return get_skills_root() / "skills_state.json"

def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")

def _find_skill_md(skill_dir: Path) -> Path | None:
    if not skill_dir.is_dir():
        return None

    direct = skill_dir / "SKILL.md"
    if direct.is_file():
        return direct

    for p in skill_dir.iterdir():
        if p.is_file() and p.name.lower() == "skill.md":
            return p
    return None

def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Parse the small YAML frontmatter subset used by SKILL.md."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text.strip()

    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break

    if end is None:
        return {}, text.strip()

    meta: dict[str, str] = {}
    for line in lines[1:end]:
        s = line.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        key, val = s.split(":", 1)
        key = key.strip().lower()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        meta[key] = val

    return meta, "\n".join(lines[end + 1:]).strip()

def _contains_scripts(skill_dir: Path) -> bool:
    for p in skill_dir.rglob("*"):
        if p.is_file() and p.suffix.lower() in SCRIPT_EXTENSIONS:
            return True
    return False

def _sanitize_skill_id(raw: str) -> str:
    s = (raw or "").strip().lower().replace(" ", "_")
    s = re.sub(r"[^a-z0-9_-]+", "", s).strip("_-")
    if not s:
        s = "skill"
    s = s[:64]
    if s.lower() in _RESERVED_IDS:
        s = f"skill_{s}"
    return s

def _is_valid_skill_id(skill_id: str) -> bool:
    return (
        bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", skill_id or ""))
        and skill_id.lower() not in _RESERVED_IDS
    )

def _load_state_unlocked() -> dict[str, bool]:
    p = get_skills_state_path()
    if not p.is_file():
        return {}

    try:
        raw = json.loads(_read_text(p))
    except Exception:
        return {}

    val = raw.get("enabled", raw) if isinstance(raw, dict) else {}

    if isinstance(val, dict):
        return {
            str(k): bool(v)
            for k, v in val.items()
            if _is_valid_skill_id(str(k))
        }

    if isinstance(val, list):
        return {
            str(k): True
            for k in val
            if _is_valid_skill_id(str(k))
        }

    return {}

def load_skills_state() -> dict[str, bool]:
    with _STATE_LOCK:
        return dict(_load_state_unlocked())

def _save_state_unlocked(state: dict[str, bool]) -> None:
    p = get_skills_state_path()
    tmp = p.with_name(
        f".skills_state-{os.getpid()}-{threading.get_ident()}-{uuid4().hex}.tmp"
    )
    payload = json.dumps(
        {"version": _STATE_VERSION, "enabled": state},
        ensure_ascii=False,
        indent=2,
    )
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, p)

def save_skills_state(state: dict[str, bool]) -> None:
    with _STATE_LOCK:
        _save_state_unlocked(state)

def set_skill_enabled(skill_id: str, enabled: bool) -> None:
    if not _is_valid_skill_id(skill_id):
        raise ValueError("Invalid skill id")
    with _STATE_LOCK:
        state = _load_state_unlocked()
        state[skill_id] = bool(enabled)
        _save_state_unlocked(state)

def parse_skill_md(skill_dir: Path | str) -> dict[str, Any]:
    skill_dir = Path(skill_dir)
    md = _find_skill_md(skill_dir)
    if md is None:
        raise FileNotFoundError(f"No SKILL.md found in {skill_dir}")

    text = _read_text(md)
    meta, body = _parse_frontmatter(text)

    skill_id = skill_dir.name
    fallback_name = skill_id.replace("_", " ").replace("-", " ").title()
    name = (meta.get("name") or fallback_name).strip()
    description = (meta.get("description") or "").strip()

    return {
        "id": skill_id,
        "name": name,
        "description": description,
        "body": body,
        "path": str(skill_dir),
        "skill_md_path": str(md),
        "contains_scripts": _contains_scripts(skill_dir),
    }

def list_installed_skills(include_body: bool = False) -> list[dict[str, Any]]:
    root = get_skills_root()
    state = load_skills_state()
    skills: list[dict[str, Any]] = []

    for item in root.iterdir():
        if not item.is_dir() or item.name.startswith("."):
            continue
        if not _is_valid_skill_id(item.name):
            continue

        try:
            meta = parse_skill_md(item)
        except Exception:
            continue

        meta["enabled"] = bool(state.get(item.name, False))

        if not include_body:
            meta.pop("body", None)

        skills.append(meta)

    skills.sort(key=lambda s: (s["name"].lower(), s["id"]))
    return skills

def get_skill_md_text(skill_id: str) -> str:
    if not _is_valid_skill_id(skill_id):
        raise ValueError("Invalid skill id")

    root = get_skills_root().resolve()
    skill_dir = (root / skill_id).resolve()
    try:
        skill_dir.relative_to(root)
    except ValueError:
        raise ValueError("Invalid skill id") from None

    md = _find_skill_md(skill_dir)
    if md is None:
        raise FileNotFoundError("SKILL.md not found")
    return _read_text(md)

def _safe_copy_tree(src: Path, dst: Path) -> None:
    src = src.resolve()
    dst = dst.resolve()

    if not src.is_dir():
        raise ValueError("Source is not a directory")

    for p in src.rglob("*"):
        if p.is_symlink():
            raise ValueError(f"Symlinks are not allowed in skill imports: {p}")

    dst.mkdir(parents=True, exist_ok=True)

    for p in src.rglob("*"):
        rel = p.relative_to(src)
        target = (dst / rel).resolve()
        try:
            target.relative_to(dst)
        except ValueError:
            raise ValueError("Unsafe path in skill folder") from None

        if p.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, target)

def _import_from_source(src_dir: Path, id_hint: str | None = None) -> dict[str, Any]:
    src_dir = Path(src_dir).resolve()
    if not src_dir.is_dir():
        raise ValueError("Skill source folder not found")
    if _find_skill_md(src_dir) is None:
        raise ValueError("Selected folder does not contain SKILL.md")

    skill_id = _sanitize_skill_id(id_hint or src_dir.name)
    root = get_skills_root()
    dest = root / skill_id

    if dest.exists():
        raise FileExistsError(f"Skill '{skill_id}' already exists")

    staging = root / f".staging-{uuid4().hex}"

    try:
        _safe_copy_tree(src_dir, staging)
        if _find_skill_md(staging) is None:
            raise ValueError("Imported skill has no SKILL.md")
        os.replace(staging, dest)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    set_skill_enabled(skill_id, False)
    return parse_skill_md(dest)

def import_skill_from_folder(folder_path: Path | str) -> dict[str, Any]:
    return _import_from_source(Path(folder_path))

def _safe_extract_zip(zf: zipfile.ZipFile, dest_root: Path) -> None:
    dest_root = dest_root.resolve()

    for member in zf.infolist():
        raw = member.filename.replace("\\", "/")
        if not raw or raw.endswith("/"):
            continue

        if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
            raise ValueError(f"Zip-slip path detected: {member.filename}")

        parts = PurePosixPath(raw).parts
        if any(part in ("", ".", "..") for part in parts):
            raise ValueError(f"Zip-slip path detected: {member.filename}")

        target = (dest_root / Path(*parts)).resolve()
        try:
            target.relative_to(dest_root)
        except ValueError:
            raise ValueError(f"Zip-slip path detected: {member.filename}") from None

        mode = (member.external_attr >> 16) & 0o170000
        if mode == 0o120000:
            raise ValueError(f"Symlink entries are not allowed: {member.filename}")

        target.parent.mkdir(parents=True, exist_ok=True)
        with zf.open(member) as src, open(target, "wb") as out:
            shutil.copyfileobj(src, out)

def import_skill_from_zip(zip_path: Path | str) -> dict[str, Any]:
    zpath = Path(zip_path).resolve()
    if not zpath.is_file() or zpath.suffix.lower() != ".zip":
        raise ValueError("Select a .zip file")

    with tempfile.TemporaryDirectory(prefix="fairybread-skill-") as tmp:
        tmp_root = Path(tmp)

        with zipfile.ZipFile(zpath, "r") as zf:
            _safe_extract_zip(zf, tmp_root)

        candidates = [
            p for p in tmp_root.rglob("*")
            if p.is_file() and p.name.lower() == "skill.md"
        ]
        if not candidates:
            raise ValueError("No SKILL.md found in the zip")

        md = min(candidates, key=lambda p: len(p.relative_to(tmp_root).parts))
        src_dir = md.parent
        hint = src_dir.name if src_dir != tmp_root else zpath.stem

        return _import_from_source(src_dir, hint)

def delete_skill(skill_id: str) -> None:
    if not _is_valid_skill_id(skill_id):
        raise ValueError("Invalid skill id")

    root = get_skills_root().resolve()
    target = (root / skill_id).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        raise ValueError("Invalid skill id") from None

    if target.is_dir():
        shutil.rmtree(target)

    with _STATE_LOCK:
        state = _load_state_unlocked()
        state.pop(skill_id, None)
        _save_state_unlocked(state)

def _tokens(text: str) -> set[str]:
    return {
        t for t in _TOKEN_RE.findall((text or "").lower())
        if len(t) > 2 and t not in _STOPWORDS
    }

def build_active_skills_prompt_block(question: str, max_matched: int = 2) -> str:
    """Return a bounded prompt block for enabled, matching skills.

    Returns "" immediately when no skills are enabled.
    """
    q = (question or "").strip()
    if not q:
        return ""

    limit = max(0, int(max_matched))
    if limit == 0:
        return ""

    state = load_skills_state()
    enabled_ids = [
        sid for sid, on in state.items()
        if on and _is_valid_skill_id(sid)
    ]

    # Zero-overhead path: no enabled skills means no skill scan and empty prompt.
    if not enabled_ids:
        return ""

    q_tokens = _tokens(q)
    q_lower = q.lower()
    root = get_skills_root()
    scored: list[tuple[int, str, str, str]] = []

    for sid in enabled_ids[:_MAX_ENABLED_SCAN]:
        skill_dir = root / sid
        md = _find_skill_md(skill_dir)
        if md is None:
            continue

        try:
            meta, body = _parse_frontmatter(_read_text(md))
        except Exception:
            continue

        fallback_name = sid.replace("_", " ").replace("-", " ").title()
        name = (meta.get("name") or fallback_name).strip()
        description = (meta.get("description") or "").strip()

        skill_tokens = _tokens(f"{sid} {name} {description}")
        overlap = len(q_tokens & skill_tokens)

        score = overlap * 10
        if name and name.lower() in q_lower:
            score += 20

        if score <= 0:
            continue

        scored.append((score, name, description, body))

    if not scored:
        return ""

    scored.sort(key=lambda x: (-x[0], x[1].lower()))

    parts = ["## Active Agent Skills"]
    total = len(parts[0])

    for _score, name, description, body in scored[:limit]:
        body = (body or "").strip()
        if len(body) > _MAX_BODY_CHARS:
            body = body[:_MAX_BODY_CHARS].rstrip() + "\n\n[Skill instructions truncated]"

        chunk = f"### {name}\n{description}\n{body}".strip()
        if total + len(chunk) > _MAX_TOTAL_CHARS:
            remaining = _MAX_TOTAL_CHARS - total
            if remaining < 200:
                break
            chunk = chunk[:remaining].rstrip() + "\n[Skill block truncated]"

        parts.append(chunk)
        total += len(chunk)
        if total >= _MAX_TOTAL_CHARS:
            break

    return "\n\n".join(parts) if len(parts) > 1 else ""
