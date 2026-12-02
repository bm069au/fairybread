"""Fairybread lazy repository registry & safe multi-repo sync planner.

Architecture:
- Stores discovered local Git repos in a dedicated SQLite `local_repos` table
  inside Fairybread's `memory.db` (completely outside Stage A memory compaction).
- Pure-Python scanner parses `.git/config` and `.git/HEAD` directly (depth 1-2,
  no subprocess spawning during scan).
- Hard-blocks `M:` drive at every entry point.
- Zero-token casual chat: deterministic pre-turn matcher returns `[]` unless a
  registered repo/alias is actually named in the query.
- Two-step safe sync: dry-run plan card first, explicit approval before any
  pull, commit, push, or website release version bump.
"""

from __future__ import annotations

import filecmp
import hashlib
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any

from memory_service import get_default_memory_db_path

FORBIDDEN_PREFIXES = ("M:",)
DEFAULT_SCAN_ROOTS = [r"E:\Visual_studio"]
STAGING_ROOT = Path(r"C:\Palace_Idle_Sandbox\staging")
PALACE_MASTER = Path(r"E:\Visual_studio\Palace")
PALACE_DOCS_ROOT = PALACE_MASTER / "docs"
WEBSITE_ROOT = Path(r"E:\Visual_studio\FairybreadWeb")
WEBSITE_FILES = ("index.html", "app.js", "forum.html", "verify.html", "feed/catalog.json")
PALACE_DOCS_FILES = ("index.html", "app.js", "verify.html")

ALIAS_MAP: dict[str, list[str]] = {
    "palace": ["palace", "fairybread"],
    "fairybreadweb": ["fairybreadweb", "fairybread.me", "website"],
    "fairybreadserver": ["fairybreadserver", "jellyfin-fork"],
    "nfomaker": ["nfomaker", "nfo maker", "nfo"],
    "evidencebenchdesktop": ["evidencebenchdesktop", "evidencebench"],
    "evidenceworkbench": ["evidenceworkbench"],
    "shadowwarrioredits": ["shadowwarrioredits", "shadowwarrior", "jfsw"],
    "dukenukemedits": ["dukenukemedits", "dukenukem", "jfduke3d"],
    "brewlogcalculator": ["brewlogcalculator", "brewlog"],
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS local_repos (
    repo_name      TEXT PRIMARY KEY COLLATE NOCASE,
    aliases        TEXT,
    local_path     TEXT NOT NULL,
    git_remotes    TEXT,
    current_branch TEXT,
    ownership      TEXT CHECK(ownership IN ('owned','third_party')),
    rules_file     TEXT,
    last_scanned   REAL
);
CREATE INDEX IF NOT EXISTS idx_local_repos_scan ON local_repos(last_scanned);
"""


# ---------------------------------------------------------------------------
# Strict M: drive hard-block
# ---------------------------------------------------------------------------
def _blocked(path_like: str | Path | None) -> bool:
    if not path_like:
        return False
    raw = str(path_like).strip()
    if raw.upper().startswith(FORBIDDEN_PREFIXES):
        return True
    try:
        resolved = str(Path(raw).resolve())
    except Exception:
        return True
    return resolved.upper().startswith(FORBIDDEN_PREFIXES)


def _assert_ok(path_like: str | Path) -> None:
    if _blocked(path_like):
        raise PermissionError(f"Refusing to touch {path_like!s} (M: drive is strictly off-limits).")


# ---------------------------------------------------------------------------
# SQLite helpers (dedicated table inside memory.db, outside Stage A compaction)
# ---------------------------------------------------------------------------
def _db(db_path: Path | str | None) -> Path:
    target = Path(db_path) if db_path else Path(get_default_memory_db_path())
    _assert_ok(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _connect(db_path: Path | str | None) -> sqlite3.Connection:
    target = _db(db_path)
    conn = sqlite3.connect(str(target), timeout=15.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.executescript(SCHEMA)
    return conn


# ---------------------------------------------------------------------------
# Pure-Python .git parsers
# ---------------------------------------------------------------------------
def _parse_config(config_path: Path) -> dict[str, str]:
    """Extract only `[remote "..."]` url entries, resetting section on any `[`."""
    remotes: dict[str, str] = {}
    if not config_path.is_file():
        return remotes
    current: str | None = None
    try:
        for raw_line in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith((";", "#")):
                continue
            if line.startswith("["):
                m = re.match(r'\[remote\s+"?([^"\]]+)"?\]', line)
                current = m.group(1).strip() if m else None
                continue
            if current and "=" in line:
                key, _, val = line.partition("=")
                if key.strip().lower() == "url":
                    remotes[current] = val.strip().strip('"')
    except Exception:
        pass
    return remotes


def _parse_head(head_path: Path) -> str:
    if not head_path.is_file():
        return "unknown"
    try:
        content = head_path.read_text(encoding="utf-8", errors="replace").strip()
    except Exception:
        return "unknown"
    if content.startswith("ref: refs/heads/"):
        return content[len("ref: refs/heads/"):].strip()
    if re.fullmatch(r"[0-9a-fA-F]{7,40}", content):
        return f"(detached {content[:7]})"
    return content or "unknown"


def _aliases(name: str) -> list[str]:
    base = list(ALIAS_MAP.get(name.lower(), []))
    if name.lower() not in [a.lower() for a in base]:
        base.append(name.lower())
    return sorted(set(base))


def _rules_file(repo_dir: Path) -> str:
    for fname in ("GEMINI.md", "WORKSPACE_RULES.md"):
        if (repo_dir / fname).is_file():
            return fname
    return ""


def _ownership(remotes: dict[str, str], owned_owners: tuple[str, ...]) -> str:
    for url in remotes.values():
        low = url.lower()
        for owner in owned_owners:
            if owner.lower() in low:
                return "owned"
    return "third_party"


# ---------------------------------------------------------------------------
# Pure-Python Scanner
# ---------------------------------------------------------------------------
def scan_local_repos(
    roots: list[str] | None = None,
    db_path: Path | str | None = None,
    owned_owners: tuple[str, ...] = ("bm069au", "fairybread-media"),
) -> dict[str, Any]:
    raw_roots = list(roots) if roots else list(DEFAULT_SCAN_ROOTS)
    scan_roots: list[str] = []
    skipped_m = 0
    for r in raw_roots:
        if _blocked(r):
            skipped_m += 1
        else:
            scan_roots.append(r)

    scanned = 0
    upserted = 0
    discovered: list[dict[str, Any]] = []

    conn = _connect(db_path)
    now = time.time()
    try:
        candidates: list[Path] = []
        seen_paths: set[str] = set()

        def _add_candidate(p: Path) -> None:
            nonlocal skipped_m
            if _blocked(p):
                skipped_m += 1
                return
            try:
                key = str(p.resolve()).lower()
            except Exception:
                return
            if key not in seen_paths:
                seen_paths.add(key)
                candidates.append(p)

        for root_str in scan_roots:
            root = Path(root_str)
            if not root.is_dir():
                continue
            if (root / ".git").is_dir():
                _add_candidate(root)
            try:
                for level1 in root.iterdir():
                    if not level1.is_dir():
                        continue
                    if _blocked(level1):
                        skipped_m += 1
                        continue
                    if level1.name.startswith(".") or level1.name.lower() in {"node_modules", "__pycache__", "venv", ".venv"}:
                        continue
                    _add_candidate(level1)
                    if not (level1 / ".git").is_dir():
                        try:
                            for level2 in level1.iterdir():
                                if level2.is_dir() and not level2.name.startswith("."):
                                    _add_candidate(level2)
                        except (PermissionError, OSError):
                            pass
            except (PermissionError, OSError):
                continue

        for cand in candidates:
            git_dir = cand / ".git"
            if not git_dir.is_dir():
                continue
            if _blocked(git_dir):
                skipped_m += 1
                continue
            scanned += 1
            remotes = _parse_config(git_dir / "config")
            branch = _parse_head(git_dir / "HEAD")
            rules = _rules_file(cand)
            owned = _ownership(remotes, owned_owners)
            name = cand.name
            aliases = _aliases(name)
            local_path = str(cand.resolve())

            with conn:
                conn.execute(
                    """
                    INSERT INTO local_repos
                        (repo_name, aliases, local_path, git_remotes, current_branch,
                         ownership, rules_file, last_scanned)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(repo_name) DO UPDATE SET
                        aliases        = excluded.aliases,
                        local_path     = excluded.local_path,
                        git_remotes    = excluded.git_remotes,
                        current_branch = excluded.current_branch,
                        ownership      = excluded.ownership,
                        rules_file     = excluded.rules_file,
                        last_scanned   = excluded.last_scanned
                    """,
                    (
                        name,
                        json.dumps(aliases),
                        local_path,
                        json.dumps(remotes),
                        branch,
                        owned,
                        rules,
                        now,
                    ),
                )
            upserted += 1
            discovered.append({
                "name": name,
                "path": local_path,
                "branch": branch,
                "ownership": owned,
                "remotes": remotes,
                "rules_file": rules,
            })

        return {
            "scanned": scanned,
            "upserted": upserted,
            "skipped_m": skipped_m,
            "discovered": discovered,
        }
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Lazy lookup & zero-token pre-turn matcher
# ---------------------------------------------------------------------------
_LOOKUP_STOPWORDS = frozenset({
    "git", "github", "repo", "repos", "repository", "repositories",
    "branch", "main", "master", "remote", "origin", "file", "files",
    "local", "my", "the", "a", "an", "in", "on", "of", "for", "to",
    "check", "look", "inspect", "source", "code",
})


def lookup_repos(
    query: str,
    db_path: Path | str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    conn = _connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        q = str(query or "").strip()
        pattern = f"%{q}%"
        cur = conn.cursor()
        cur.execute(
            """
            SELECT repo_name, aliases, local_path, git_remotes,
                   current_branch, ownership, rules_file, last_scanned
            FROM local_repos
            WHERE ? = ''
               OR repo_name   LIKE ?
               OR aliases     LIKE ?
               OR local_path  LIKE ?
               OR git_remotes LIKE ?
            ORDER BY
                CASE WHEN LOWER(repo_name) = LOWER(?) THEN 0 ELSE 1 END,
                ownership ASC,
                repo_name COLLATE NOCASE ASC
            LIMIT ?
            """,
            (q, pattern, pattern, pattern, pattern, q, max(1, int(limit))),
        )
        out: list[dict[str, Any]] = []
        for row in cur.fetchall():
            out.append({
                **dict(row),
                "aliases": json.loads(row["aliases"] or "[]"),
                "git_remotes": json.loads(row["git_remotes"] or "{}"),
            })
        if out or not q:
            return out

        # Tokenized fallback for multi-word queries (e.g., "nfo maker github" or "NfoMaker Batch.cs")
        raw_tokens = [t.lower() for t in re.split(r"[^A-Za-z0-9_.-]+", q) if len(t) >= 2]
        tokens = [t for t in raw_tokens if t not in _LOOKUP_STOPWORDS] or raw_tokens
        if not tokens:
            return []
        all_rows = cur.execute(
            """
            SELECT repo_name, aliases, local_path, git_remotes,
                   current_branch, ownership, rules_file, last_scanned
            FROM local_repos
            ORDER BY ownership ASC, repo_name COLLATE NOCASE ASC
            """
        ).fetchall()
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in all_rows:
            aliases_list = json.loads(row["aliases"] or "[]")
            remotes_dict = json.loads(row["git_remotes"] or "{}")
            hay_name = (row["repo_name"] or "").lower()
            hay_aliases = " ".join(str(a).lower() for a in aliases_list)
            hay_rest = f"{row['local_path'] or ''} {' '.join(remotes_dict.values())}".lower()
            compact_name = re.sub(r"[^a-z0-9]", "", hay_name)
            score = 0
            for tok in tokens:
                compact_tok = re.sub(r"[^a-z0-9]", "", tok)
                if tok == hay_name or (compact_tok and compact_tok == compact_name):
                    score += 5
                elif tok in hay_name or tok in hay_aliases or (compact_tok and len(compact_tok) >= 3 and compact_tok in compact_name):
                    score += 3
                elif tok in hay_rest:
                    score += 1
            # Also match joined consecutive tokens like "nfo maker" -> "nfomaker"
            joined = "".join(re.sub(r"[^a-z0-9]", "", t) for t in tokens)
            if len(joined) >= 4 and (joined == compact_name or joined in compact_name):
                score += 4
            if score > 0:
                scored.append((
                    score,
                    {
                        **dict(row),
                        "aliases": aliases_list,
                        "git_remotes": remotes_dict,
                    },
                ))
        scored.sort(key=lambda item: (-item[0], item[1]["ownership"], item[1]["repo_name"].lower()))
        return [item[1] for item in scored[:max(1, int(limit))]]
    finally:
        conn.close()


_CRED_IN_URL_RE = re.compile(r"(https?://)([^/@\s]+@)", re.IGNORECASE)
_GITHUB_SLUG_RE = re.compile(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?$", re.IGNORECASE)


def _redact_remote_url(url: str) -> str:
    return _CRED_IN_URL_RE.sub(r"\1***@", str(url or "").strip())


def _run_git_readonly(repo_path: Path, args: list[str], timeout: float = 12.0) -> tuple[bool, str]:
    import os
    _assert_ok(repo_path)
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_path), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = (proc.stdout or "").strip()
        err = (proc.stderr or "").strip()
        if proc.returncode != 0:
            return False, _redact_remote_url(err or out or f"git exited with code {proc.returncode}")
        return True, _redact_remote_url(out)
    except FileNotFoundError:
        return False, "git CLI not found on PATH."
    except subprocess.TimeoutExpired:
        return False, f"git {' '.join(args)} timed out after {int(timeout)}s."
    except Exception as exc:
        return False, _redact_remote_url(str(exc))


def inspect_local_repo(
    query: str,
    *,
    include_remote: bool = False,
    path_filter: str = "",
    db_path: Path | str | None = None,
    max_files: int = 150,
) -> str:
    """Read-only inspection of a registered repository (never fetches, writes, or touches M:)."""
    q = str(query or "").strip()
    if not q:
        return "[REPO_INSPECT ERROR]: Provide repo=\"<repo-name>\"."
    rows = lookup_repos(q, db_path=db_path, limit=1)
    if not rows:
        return f"[REPO_INSPECT RESULT]: No registered repository matched '{q}'."

    rec = rows[0]
    raw_path = rec.get("local_path") or ""
    _assert_ok(raw_path)
    repo_path = Path(raw_path).resolve(strict=False)
    _assert_ok(repo_path)
    if not repo_path.is_dir():
        return f"[REPO_INSPECT RESULT]: Registered repo '{rec['repo_name']}' directory not found at '{repo_path}'."

    remotes = rec.get("git_remotes") or {}
    origin_raw = remotes.get("origin") or next(iter(remotes.values()), "")
    origin_redacted = _redact_remote_url(origin_raw) if origin_raw else "(no remote configured)"
    branch = _parse_head(repo_path / ".git" / "HEAD") or rec.get("current_branch") or "unknown"

    lines: list[str] = [
        f"Repo: {rec['repo_name']} | Branch: {branch} | Ownership: {rec.get('ownership') or 'unknown'}",
        f"Local Path: {repo_path}",
        f"Remote: {origin_redacted}",
    ]

    ok_head, head_sha = _run_git_readonly(repo_path, ["rev-parse", "--short", "HEAD"])
    if ok_head and head_sha:
        lines.append(f"Local HEAD: {head_sha}")

    ok_st, st_out = _run_git_readonly(repo_path, ["status", "-sb"])
    lines.append(f"Git Status:\n{st_out if ok_st else '(unavailable: ' + st_out + ')'}")

    ok_log, log_out = _run_git_readonly(repo_path, ["log", "-n", "5", "--oneline"])
    lines.append(f"Recent Commits:\n{log_out if ok_log else '(unavailable: ' + log_out + ')'}")

    ls_args = ["ls-files"]
    clean_filter = str(path_filter or "").strip()
    if clean_filter and not _blocked(clean_filter):
        ls_args.extend(["--", clean_filter])
    ok_ls, ls_out = _run_git_readonly(repo_path, ls_args)
    if ok_ls:
        tracked = [f for f in ls_out.splitlines() if f.strip()]
        cap = max(1, int(max_files))
        shown = tracked[:cap]
        more = f"\n... (+{len(tracked) - cap} more tracked files)" if len(tracked) > cap else ""
        lines.append(f"Tracked Files ({len(tracked)} total):\n" + ("\n".join(shown) if shown else "(none)") + more)
    else:
        lines.append(f"Tracked Files: (unavailable: {ls_out})")

    if include_remote:
        if not origin_raw:
            lines.append("Remote Check: No remote configured (local-only repository).")
        else:
            ok_rem, rem_out = _run_git_readonly(repo_path, ["ls-remote", "--heads", "origin"])
            if ok_rem:
                rem_lines = [ln for ln in rem_out.splitlines() if ln.strip()][:10]
                lines.append("Remote Heads (ls-remote origin):\n" + ("\n".join(rem_lines) if rem_lines else "(no heads)"))
            else:
                lines.append(f"Remote ls-remote: {rem_out}")

            slug_m = _GITHUB_SLUG_RE.search(origin_raw)
            if slug_m and not branch.startswith("(detached"):
                owner, repo_slug = slug_m.group(1), slug_m.group(2)
                try:
                    from service_connectors import call_service_connector
                    gh_res = call_service_connector(
                        "github",
                        method="GET",
                        path=f"/repos/{owner}/{repo_slug}/git/trees/{branch}",
                        query_params={"recursive": "1"},
                        timeout=10.0,
                    )
                    if gh_res.get("ok") and isinstance(gh_res.get("data"), dict):
                        tree_items = [
                            str(it.get("path") or "")
                            for it in (gh_res["data"].get("tree") or [])
                            if it.get("type") == "blob" and it.get("path")
                        ]
                        cap = max(1, int(max_files))
                        more = f"\n... (+{len(tree_items) - cap} more)" if len(tree_items) > cap else ""
                        lines.append(
                            f"GitHub Remote Tree ({owner}/{repo_slug}@{branch}, {len(tree_items)} files):\n"
                            + "\n".join(tree_items[:cap])
                            + more
                        )
                    else:
                        lines.append(
                            f"GitHub Remote Tree ({owner}/{repo_slug}@{branch}): "
                            f"{gh_res.get('error') or 'unavailable'}"
                        )
                except Exception as exc:
                    lines.append(f"GitHub Remote Tree check error: {exc}")

    return "\n".join(lines)


def _format_card(row: dict[str, Any]) -> str:
    remotes = row.get("git_remotes") or {}
    origin = remotes.get("origin") or next(iter(remotes.values()), "no remote")
    rules_note = f" | Rules: {row['rules_file']}" if row.get("rules_file") else ""
    return (
        f"Repo: {row['repo_name']} | Branch: {row['current_branch']} | "
        f"Ownership: {row['ownership']}{rules_note}\n"
        f"Path: {row['local_path']} | Remote: {origin}"
    )


def match_repos_in_text(text: str, db_path: Path | str | None = None) -> list[str]:
    """Deterministic pre-turn matcher. Returns [] on casual chat (0 tokens)."""
    raw = str(text or "").strip()
    if len(raw) < 3:
        return []
    try:
        conn = _connect(db_path)
    except Exception:
        return []
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT repo_name, aliases, local_path, current_branch, ownership, rules_file, git_remotes "
            "FROM local_repos"
        ).fetchall()
    finally:
        conn.close()

    cards: list[str] = []
    raw_low = raw.lower()
    for row in rows:
        tokens = [row["repo_name"], *json.loads(row["aliases"] or "[]")]
        if any(
            len(tok) >= 3
            and re.search(rf"(?<![\w.-]){re.escape(tok.lower())}(?![\w.-])", raw_low)
            for tok in tokens
        ):
            cards.append(_format_card({
                "repo_name": row["repo_name"],
                "current_branch": row["current_branch"],
                "ownership": row["ownership"],
                "rules_file": row["rules_file"],
                "local_path": row["local_path"],
                "git_remotes": json.loads(row["git_remotes"] or "{}"),
            }))
    return cards


# ---------------------------------------------------------------------------
# Dry-run inspection & safe staging/website checks
# ---------------------------------------------------------------------------
def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _staging_diff_summary(
    staging_root: Path = STAGING_ROOT,
    master_root: Path = PALACE_MASTER,
) -> str:
    if not staging_root.is_dir() or not master_root.is_dir():
        return "(staging baseline unavailable)"
    diffs: list[str] = []
    for sf in sorted(staging_root.glob("*.py")):
        if sf.name == "ask_gpt_WORKING_BACKUP.py":
            continue
        mf = master_root / sf.name
        if not mf.is_file():
            diffs.append(f"new in staging: {sf.name}")
        elif not filecmp.cmp(str(sf), str(mf), shallow=False):
            diffs.append(f"modified: {sf.name}")
    if not diffs:
        return "clean (matches E:\\Visual_studio\\Palace)"
    suffix = f" (+{len(diffs) - 10} more)" if len(diffs) > 10 else ""
    return ", ".join(diffs[:10]) + suffix


def _website_status(
    target_version: str,
    installer_path: str = "",
    *,
    website_root: Path = WEBSITE_ROOT,
    palace_docs_root: Path = PALACE_DOCS_ROOT,
) -> dict[str, Any]:
    clean_ver = str(target_version or "").strip().lstrip("vV")
    web_present = website_root.is_dir()
    docs_present = palace_docs_root.is_dir()
    missing_web = [f for f in WEBSITE_FILES if not (website_root / f).is_file()] if web_present else list(WEBSITE_FILES)
    missing_docs = [f for f in PALACE_DOCS_FILES if not (palace_docs_root / f).is_file()] if docs_present else list(PALACE_DOCS_FILES)

    if not web_present and not docs_present:
        return {
            "available": False,
            "target_version": clean_ver,
            "reason": f"Neither {palace_docs_root} nor {website_root} was found.",
        }

    # Auto-detect built installer in Palace\dist if caller didn't pass an explicit path
    installer: Path | None = Path(installer_path) if installer_path else None
    if (installer is None or not installer.is_file()) and clean_ver:
        cand = PALACE_MASTER / "dist" / f"Fairybread_v{clean_ver}_Win_x64_Setup.exe"
        if cand.is_file():
            installer = cand

    if installer is not None and installer.is_file():
        _assert_ok(installer)
        return {
            "available": True,
            "target_version": clean_ver,
            "installer": str(installer),
            "sha256": _sha256(installer),
            "palace_docs_ready": docs_present and not missing_docs,
            "fairybread_web_ready": web_present and not missing_web,
            "missing_web": missing_web,
            "missing_docs": missing_docs,
        }

    return {
        "available": False,
        "target_version": clean_ver,
        "palace_docs_ready": docs_present and not missing_docs,
        "fairybread_web_ready": web_present and not missing_web,
        "reason": (
            f"No verified installer found for v{clean_ver or '(unspecified)'} — "
            f"website version bump blocked to avoid pushing a 404 download link to fairybread.me."
        ),
    }


def _git_status_parsed(repo_path: Path, do_fetch: bool) -> dict[str, Any]:
    """Run git status using NUL-delimited `-z` output so spaces & renames parse accurately."""
    if do_fetch:
        try:
            subprocess.run(
                ["git", "fetch", "--quiet"],
                cwd=str(repo_path),
                timeout=8,
                capture_output=True,
                check=False,
            )
        except Exception:
            pass
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z", "--branch"],
            cwd=str(repo_path),
            timeout=8,
            capture_output=True,
            text=True,
            check=False,
        )
        raw_out = res.stdout or ""
    except Exception as exc:
        return {
            "branch_line": f"(git status failed: {exc})",
            "ahead": 0,
            "behind": 0,
            "files_to_stage": [],
            "dirty_count": 0,
        }

    tokens = raw_out.split("\0")
    branch_line = ""
    files_to_stage: list[str] = []
    idx = 0
    if tokens and tokens[0].startswith("## "):
        branch_line = tokens[0][3:].strip()
        idx = 1

    while idx < len(tokens):
        entry = tokens[idx]
        idx += 1
        if not entry or len(entry) < 4:
            continue
        xy = entry[:2]
        path_part = entry[3:]
        # In `-z` mode, rename/copy entries emit a second NUL token for the original path
        if "R" in xy or "C" in xy:
            if idx < len(tokens):
                orig_path = tokens[idx]
                idx += 1
                if orig_path:
                    files_to_stage.append(orig_path)
        if path_part:
            files_to_stage.append(path_part)

    m_ahead = re.search(r"ahead\s+(\d+)", branch_line)
    m_behind = re.search(r"behind\s+(\d+)", branch_line)
    return {
        "branch_line": branch_line or "clean",
        "ahead": int(m_ahead.group(1)) if m_ahead else 0,
        "behind": int(m_behind.group(1)) if m_behind else 0,
        "files_to_stage": list(dict.fromkeys(files_to_stage)),
        "dirty_count": len(files_to_stage),
    }


def inspect_all_repos_sync_plan(
    scope: str = "owned",
    db_path: Path | str | None = None,
    bump_website_version: str = "",
    installer_path: str = "",
    fetch: bool = False,
) -> dict[str, Any]:
    repos = lookup_repos("", db_path=db_path, limit=500)
    actions: list[dict[str, Any]] = []
    skipped_third_party: list[str] = []
    skipped_m: list[str] = []
    warnings: list[str] = []

    for r in repos:
        if _blocked(r["local_path"]):
            skipped_m.append(r["repo_name"])
            continue
        if scope == "owned" and r["ownership"] != "owned":
            skipped_third_party.append(r["repo_name"])
            continue
        repo_path = Path(r["local_path"])
        if not repo_path.is_dir():
            warnings.append(f"{r['repo_name']}: path missing ({repo_path})")
            continue

        st = _git_status_parsed(repo_path, do_fetch=fetch)
        actions.append({
            "name": r["repo_name"],
            "path": str(repo_path),
            "branch": r["current_branch"],
            "ownership": r["ownership"],
            "status": st["branch_line"],
            "ahead": st["ahead"],
            "behind": st["behind"],
            "files_to_stage": st["files_to_stage"],
        })

    palace_diff = ""
    if any(a["name"].lower() == "palace" for a in actions):
        palace_diff = _staging_diff_summary()

    website = _website_status(bump_website_version, installer_path) if bump_website_version else None
    if website and not website.get("available"):
        warnings.append(f"Website bump blocked: {website.get('reason')}")

    md_lines = [f"### Repository Sync Plan (scope: `{scope}`)", ""]
    if actions:
        md_lines.append("**Owned repos inspected:**")
        for a in actions:
            bits = []
            if a["behind"]:
                bits.append(f"behind {a['behind']} (will ff-pull)")
            if a["files_to_stage"]:
                bits.append(f"{len(a['files_to_stage'])} uncommitted file(s)")
            if a["ahead"]:
                bits.append(f"ahead {a['ahead']} (will push)")
            summary = ", ".join(bits) if bits else "clean & up to date"
            md_lines.append(f"- `{a['name']}` on `{a['branch']}` — {summary}")
    else:
        md_lines.append("_No matching repositories indexed yet. Click **↻ Rescan Repos** first._")

    if skipped_third_party:
        md_lines.append(f"\n**Skipped (third-party, read-only):** {', '.join(skipped_third_party)}")
    if skipped_m:
        md_lines.append(f"\n**Skipped (M: drive blocked):** {', '.join(skipped_m)}")
    if palace_diff:
        md_lines.append(f"\n**Palace (`E:`) vs Staging (`C:\\Palace_Idle_Sandbox\\staging`):** {palace_diff}")
    if website:
        md_lines.append(f"\n**Website Version Bump (`v{website.get('target_version', '')}`):**")
        if website.get("available"):
            md_lines.append(f"- Verified Installer: `{website['installer']}`")
            md_lines.append(f"- SHA-256: `{website['sha256']}`")
            md_lines.append(
                f"- Targets: Palace `docs/`={'Ready' if website.get('palace_docs_ready') else 'Missing'}, "
                f"`FairybreadWeb`={'Ready' if website.get('fairybread_web_ready') else 'Missing'}"
            )
        else:
            md_lines.append(f"- ❌ {website.get('reason')}")
    if warnings:
        md_lines.append("\n**Warnings:**")
        for w in warnings:
            md_lines.append(f"- ⚠️ {w}")
    md_lines.append("\n_Dry-run only — no files were modified or pushed. Approve explicitly to execute._")

    return {
        "scope": scope,
        "actions": actions,
        "skipped_third_party": skipped_third_party,
        "skipped_m": skipped_m,
        "palace_diff": palace_diff,
        "website": website,
        "warnings": warnings,
        "plan_markdown": "\n".join(md_lines),
    }


# ---------------------------------------------------------------------------
# Website version sync helper (updates FairybreadWeb if present + delegates Palace/docs)
# ---------------------------------------------------------------------------
def _update_fairybread_web_version(
    ver: str,
    sha256_hex: str = "",
    *,
    website_root: Path = WEBSITE_ROOT,
) -> list[str]:
    """Update version references in standalone E:\\Visual_studio\\FairybreadWeb files."""
    clean_ver = str(ver or "").strip().lstrip("vV")
    if not clean_ver or not website_root.is_dir():
        return []
    _assert_ok(website_root)
    updated: list[str] = []

    p_idx = website_root / "index.html"
    if p_idx.is_file():
        txt = p_idx.read_text(encoding="utf-8", errors="replace")
        new_txt = re.sub(r"styles\.css\?v=[0-9]+\.[0-9]+[a-z0-9.-]*", f"styles.css?v={clean_ver}", txt)
        new_txt = re.sub(r"app\.js\?v=[0-9]+\.[0-9]+[a-z0-9.-]*", f"app.js?v={clean_ver}", new_txt)
        new_txt = re.sub(
            r'(<span class="brand-tag dynamic-version-tag">)v[0-9]+\.[0-9]+[a-z]?(</span>)',
            rf"\g<1>v{clean_ver}\2",
            new_txt,
        )
        new_txt = re.sub(
            r"Fairybread_v[0-9]+\.[0-9]+[a-z]?_Win_x64_Setup\.exe",
            f"Fairybread_v{clean_ver}_Win_x64_Setup.exe",
            new_txt,
        )
        new_txt = re.sub(r"⬇ Download v[0-9]+\.[0-9]+[a-z]? \(Win_x64\)", f"⬇ Download v{clean_ver} (Win_x64)", new_txt)
        new_txt = re.sub(r"⬇ Download Fairybread v[0-9]+\.[0-9]+[a-z]?", f"⬇ Download Fairybread v{clean_ver}", new_txt)
        if new_txt != txt:
            p_idx.write_text(new_txt, encoding="utf-8")
            updated.append("index.html")

    p_forum = website_root / "forum.html"
    if p_forum.is_file():
        txt = p_forum.read_text(encoding="utf-8", errors="replace")
        new_txt = re.sub(r"styles\.css\?v=[0-9]+\.[0-9]+[a-z0-9.-]*", f"styles.css?v={clean_ver}-web", txt)
        if new_txt != txt:
            p_forum.write_text(new_txt, encoding="utf-8")
            updated.append("forum.html")

    p_js = website_root / "app.js"
    if p_js.is_file():
        txt = p_js.read_text(encoding="utf-8", errors="replace")
        new_txt = re.sub(
            r"const currentSiteVersion = 'v[0-9]+\.[0-9]+[a-z]?';",
            f"const currentSiteVersion = 'v{clean_ver}';",
            txt,
        )
        if new_txt != txt:
            p_js.write_text(new_txt, encoding="utf-8")
            updated.append("app.js")

    p_cat = website_root / "feed" / "catalog.json"
    if p_cat.is_file():
        try:
            cat = json.loads(p_cat.read_text(encoding="utf-8"))
            if isinstance(cat, dict):
                cat["latest_app_version"] = clean_ver
                cat["download_url"] = (
                    f"https://github.com/bm069au/fairybread/releases/download/"
                    f"v{clean_ver}/Fairybread_v{clean_ver}_Win_x64_Setup.exe"
                )
                if sha256_hex:
                    cat["installer_sha256"] = sha256_hex
                p_cat.write_text(json.dumps(cat, indent=2) + "\n", encoding="utf-8")
                updated.append("feed/catalog.json")
        except Exception:
            pass

    p_ver = website_root / "verify.html"
    if p_ver.is_file():
        txt = p_ver.read_text(encoding="utf-8", errors="replace")
        new_txt = re.sub(r"\(v[0-9]+\.[0-9]+[a-z]?\)", f"(v{clean_ver})", txt)
        new_txt = re.sub(r"Official v[0-9]+\.[0-9]+[a-z]? Release", f"Official v{clean_ver} Release", new_txt)
        new_txt = re.sub(r"official v[0-9]+\.[0-9]+[a-z]? build", f"official v{clean_ver} build", new_txt)
        new_txt = re.sub(
            r"Fairybread_v[0-9]+\.[0-9]+[a-z]?_Win_x64_Setup\.exe",
            f"Fairybread_v{clean_ver}_Win_x64_Setup.exe",
            new_txt,
        )
        new_txt = re.sub(
            r"Fairybread_Developer_v[0-9]+\.[0-9]+[a-z]?_Win_x64_Setup\.exe",
            f"Fairybread_Developer_v{clean_ver}_Win_x64_Setup.exe",
            new_txt,
        )
        new_txt = re.sub(
            r"Fairybread_v[0-9]+\.[0-9]+[a-z]?_Win_x64_StoreUpload\.msix",
            f"Fairybread_v{clean_ver}_Win_x64_StoreUpload.msix",
            new_txt,
        )
        if new_txt != txt:
            p_ver.write_text(new_txt, encoding="utf-8")
            updated.append("verify.html")

    return updated


# ---------------------------------------------------------------------------
# Approved execution
# ---------------------------------------------------------------------------
def execute_approved_repo_sync(
    plan: dict[str, Any],
    commit_message: str = "",
    allow_website_bump: bool = False,
    force_without_installer: bool = False,
) -> dict[str, Any]:
    actions_done: list[str] = []
    errors: list[str] = []

    for a in plan.get("actions", []):
        if _blocked(a.get("path")):
            errors.append(f"{a['name']}: blocked (M: drive)")
            continue
        if a.get("ownership") != "owned":
            continue
        repo_path = Path(a["path"])
        if not repo_path.is_dir():
            errors.append(f"{a['name']}: path missing")
            continue

        # 1. Fast-forward pull if behind remote
        if int(a.get("behind") or 0) > 0 or "behind" in (a.get("status") or "").lower():
            pull = subprocess.run(
                ["git", "pull", "--ff-only"],
                cwd=str(repo_path),
                timeout=20,
                capture_output=True,
                text=True,
                check=False,
            )
            if pull.returncode != 0:
                errors.append(f"{a['name']}: pull failed ({pull.stderr.strip()[:200]})")
                continue
            actions_done.append(f"{a['name']}: fast-forwarded")

        # 2. Commit enumerated dirty files (never blind `git add .`)
        files = list(a.get("files_to_stage") or [])
        did_commit = False
        if files and commit_message:
            add = subprocess.run(
                ["git", "add", "--", *files],
                cwd=str(repo_path),
                timeout=15,
                capture_output=True,
                text=True,
                check=False,
            )
            if add.returncode != 0:
                errors.append(f"{a['name']}: add failed ({add.stderr.strip()[:200]})")
                continue
            commit = subprocess.run(
                ["git", "commit", "-m", commit_message],
                cwd=str(repo_path),
                timeout=20,
                capture_output=True,
                text=True,
                check=False,
            )
            if commit.returncode != 0:
                errors.append(f"{a['name']}: commit failed ({commit.stderr.strip()[:200]})")
                continue
            did_commit = True

        # 3. Push if we committed OR if the repo was already clean & ahead of remote
        is_ahead = int(a.get("ahead") or 0) > 0 or "ahead" in (a.get("status") or "").lower()
        if did_commit or is_ahead:
            push = subprocess.run(
                ["git", "push"],
                cwd=str(repo_path),
                timeout=30,
                capture_output=True,
                text=True,
                check=False,
            )
            if push.returncode != 0:
                errors.append(f"{a['name']}: push failed ({push.stderr.strip()[:200]})")
                continue
            actions_done.append(
                f"{a['name']}: committed & pushed" if did_commit else f"{a['name']}: pushed ahead commits"
            )

    # 4. Website version bump (respects real palace_release_sync signatures + FairybreadWeb)
    website = plan.get("website") or {}
    if allow_website_bump and website:
        if not website.get("available") and not force_without_installer:
            errors.append("Website bump refused: installer not verified.")
        else:
            version = str(website.get("target_version") or "").strip().lstrip("vV")
            sha_hex = str(website.get("sha256") or "").strip()
            try:
                if website.get("palace_docs_ready"):
                    import palace_release_sync as prs

                    prs.update_all_version_references(version)
                    notes = commit_message or f"Release v{version}"
                    prs.commit_and_push_git(version, notes)
                    inst_p = Path(website["installer"]) if website.get("installer") else None
                    if inst_p is not None and inst_p.is_file():
                        prs.publish_github_release(version, [inst_p], notes)
                    actions_done.append(f"Palace docs/ & GitHub release synced to v{version}")
                if website.get("fairybread_web_ready"):
                    changed = _update_fairybread_web_version(version, sha256_hex)
                    if changed:
                        actions_done.append(f"FairybreadWeb updated ({', '.join(changed)}) to v{version}")
            except Exception as exc:
                errors.append(f"Website bump failed: {exc}")

    return {"success": not errors, "actions": actions_done, "errors": errors}
