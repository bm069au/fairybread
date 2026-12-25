"""Source-visible GitHub tool discovery for Fairybread.

Discovery is not execution approval. Source is retrieved at an immutable
revision into a non-executable quarantine representation. No repository
build scripts, package managers, imports or executables run here.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

from tool_registry import _data_root, validate_safe_path

API_ROOT = "https://api.github.com"
MAX_RESULTS = 8
MAX_API_BYTES = 4 * 1024 * 1024
MAX_SOURCE_BYTES = 512 * 1024
MAX_SOURCE_FILES = 64
MAX_TOTAL_BYTES = 4 * 1024 * 1024
REQUEST_TIMEOUT = 12

_REPOSITORY = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}"
)
_REVISION = re.compile(r"[0-9a-f]{40}")
_SOURCE_EXTENSIONS = frozenset({
    ".py", ".rs", ".go", ".c", ".h", ".cpp", ".hpp",
    ".cs", ".java", ".js", ".ts", ".toml", ".json",
    ".md", ".txt", ".lock", ".mod", ".sum",
})
_SOURCE_NAMES = frozenset({
    "license", "copying", "makefile", "cmakelists.txt",
    "cargo.toml", "cargo.lock", "go.mod", "go.sum",
})

class SourceDiscoveryError(RuntimeError):
    """A source candidate failed a mandatory discovery check."""

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SourceDiscoveryError("GitHub API redirects are prohibited.")

@dataclass(frozen=True)
class SourceCandidate:
    repository: str
    revision: str
    language: str
    license_id: str
    stars: int

    def compact(self) -> dict[str, Any]:
        return {
            "repository": self.repository,
            "revision": self.revision,
            "language": self.language,
            "license": self.license_id,
            "stars": self.stars,
            "execution_approved": False,
        }

def _repository(value: str) -> str:
    if not isinstance(value, str) or not _REPOSITORY.fullmatch(value):
        raise SourceDiscoveryError("Invalid GitHub repository identifier.")
    if value.split("/", 1)[1] in {".", ".."}:
        raise SourceDiscoveryError("Invalid repository name.")
    return value

def _revision(value: str) -> str:
    if not isinstance(value, str) or not _REVISION.fullmatch(value):
        raise SourceDiscoveryError("An immutable Git commit SHA is required.")
    return value

def _source_path(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 300:
        raise SourceDiscoveryError("Invalid source path.")
    if "\\" in value or ":" in value or "\x00" in value:
        raise SourceDiscoveryError("Unsafe source path.")
    parts = value.split("/")
    if any(
        not part
        or part in {".", ".."}
        or part.endswith((" ", "."))
        or any(ord(char) < 32 for char in part)
        for part in parts
    ):
        raise SourceDiscoveryError("Source path traversal rejected.")
    name = parts[-1].casefold()
    if (
        Path(name).suffix not in _SOURCE_EXTENSIONS
        and name not in _SOURCE_NAMES
    ):
        raise SourceDiscoveryError("Unsupported source file type.")
    return value

def _api_json(endpoint: str) -> Any:
    if not endpoint.startswith("/") or endpoint.startswith("//"):
        raise SourceDiscoveryError("Invalid GitHub API endpoint.")
    url = API_ROOT + endpoint
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "api.github.com":
        raise SourceDiscoveryError("Unapproved API destination.")
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Fairybread-Source-Discovery",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Accept-Encoding": "identity",
        },
    )
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _NoRedirect(),
    )
    try:
        with opener.open(request, timeout=REQUEST_TIMEOUT) as response:
            if response.geturl() != url:
                raise SourceDiscoveryError("Unexpected API destination.")
            raw = response.read(MAX_API_BYTES + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise SourceDiscoveryError(
            "GitHub API request failed: " + type(exc).__name__
        ) from exc
    if len(raw) > MAX_API_BYTES:
        raise SourceDiscoveryError("GitHub response exceeds size limit.")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeError) as exc:
        raise SourceDiscoveryError("Invalid GitHub API response.") from exc

def search_github(
    capability: str,
    *,
    limit: int = 5,
    fetch: Callable[[str], Any] | None = None,
) -> list[SourceCandidate]:
    """Search public repositories using capability words, not job contents."""
    fetch = fetch or _api_json
    words = re.findall(
        r"[A-Za-z0-9][A-Za-z0-9_+-]{0,39}",
        str(capability or "")[:240],
    )[:8]
    if not words:
        raise SourceDiscoveryError("A capability is required.")
    count = min(MAX_RESULTS, max(1, int(limit)))
    query = " ".join(words) + " archived:false fork:false is:public"
    params = urllib.parse.urlencode({
        "q": query,
        "sort": "stars",
        "order": "desc",
        "per_page": count,
    })
    response = fetch("/search/repositories?" + params)
    if not isinstance(response, dict):
        raise SourceDiscoveryError("Invalid search response.")
    items = response.get("items")
    if not isinstance(items, list):
        raise SourceDiscoveryError("Missing repository search results.")

    candidates: list[SourceCandidate] = []
    seen: set[str] = set()
    for item in items[:count]:
        if not isinstance(item, dict):
            continue
        if (
            item.get("private") is not False
            or item.get("archived")
            or item.get("disabled")
            or item.get("fork")
        ):
            continue
        try:
            repo = _repository(item.get("full_name", ""))
            if repo.casefold() in seen:
                continue
            branch = item.get("default_branch")
            if not isinstance(branch, str) or not branch or len(branch) > 200:
                continue
            if branch in {".", ".."}:
                continue
            ref = urllib.parse.quote(branch, safe="")
            commit = fetch(f"/repos/{repo}/commits/{ref}")
            if not isinstance(commit, dict):
                continue
            revision = _revision(commit.get("sha", ""))
            license_data = item.get("license") or {}
            if not isinstance(license_data, dict):
                license_data = {}
            license_id = str(license_data.get("spdx_id") or "UNKNOWN")[:64]
            language = str(item.get("language") or "unknown")[:40]
            stars = max(0, int(item.get("stargazers_count") or 0))
        except (SourceDiscoveryError, ValueError, TypeError):
            continue
        seen.add(repo.casefold())
        candidates.append(
            SourceCandidate(repo, revision, language, license_id, stars)
        )
    return candidates

def inspect_source_tree(
    candidate: SourceCandidate,
    *,
    fetch: Callable[[str], Any] | None = None,
) -> list[dict[str, Any]]:
    """Inspect a complete Git tree without checking it out."""
    fetch = fetch or _api_json
    repo = _repository(candidate.repository)
    revision = _revision(candidate.revision)
    commit = fetch(f"/repos/{repo}/git/commits/{revision}")
    if not isinstance(commit, dict) or commit.get("sha") != revision:
        raise SourceDiscoveryError("Commit identity mismatch.")
    tree_info = commit.get("tree")
    if not isinstance(tree_info, dict):
        raise SourceDiscoveryError("Commit has no source tree.")
    tree_sha = _revision(tree_info.get("sha", ""))
    result = fetch(f"/repos/{repo}/git/trees/{tree_sha}?recursive=1")
    if (
        not isinstance(result, dict)
        or result.get("sha") != tree_sha
        or result.get("truncated") is not False
        or not isinstance(result.get("tree"), list)
    ):
        raise SourceDiscoveryError("Incomplete or mismatched source tree.")

    files: list[dict[str, Any]] = []
    paths: set[str] = set()
    total = 0
    for entry in result["tree"]:
        if not isinstance(entry, dict):
            raise SourceDiscoveryError("Malformed source tree entry.")
        if entry.get("type") == "tree":
            continue
        if (
            entry.get("type") != "blob"
            or entry.get("mode") not in {"100644", "100755"}
        ):
            raise SourceDiscoveryError(
                "Symlinks, submodules and special files are unsupported."
            )
        path = _source_path(entry.get("path", ""))
        key = path.casefold()
        if key in paths:
            raise SourceDiscoveryError("Duplicate source path.")
        paths.add(key)
        size = entry.get("size")
        if type(size) is not int or not 0 <= size <= MAX_SOURCE_BYTES:
            raise SourceDiscoveryError("Source file exceeds size limit.")
        total += size
        if total > MAX_TOTAL_BYTES or len(files) >= MAX_SOURCE_FILES:
            raise SourceDiscoveryError("Repository exceeds quarantine limits.")
        files.append({
            "path": path,
            "sha": _revision(entry.get("sha", "")),
            "size": size,
        })
    if not files:
        raise SourceDiscoveryError("No reviewable source files.")
    return sorted(files, key=lambda item: item["path"])

def _verified_blob(
    repo: str,
    entry: dict[str, Any],
    fetch: Callable[[str], Any],
) -> bytes:
    sha = _revision(entry["sha"])
    result = fetch(f"/repos/{repo}/git/blobs/{sha}")
    if (
        not isinstance(result, dict)
        or result.get("sha") != sha
        or result.get("encoding") != "base64"
        or not isinstance(result.get("content"), str)
    ):
        raise SourceDiscoveryError("Invalid source blob response.")
    encoded = result["content"]
    if len(encoded) > MAX_SOURCE_BYTES * 2:
        raise SourceDiscoveryError("Encoded source exceeds size limit.")
    try:
        data = base64.b64decode("".join(encoded.split()), validate=True)
    except (ValueError, TypeError) as exc:
        raise SourceDiscoveryError("Invalid source encoding.") from exc
    if len(data) != entry["size"] or len(data) > MAX_SOURCE_BYTES:
        raise SourceDiscoveryError("Source length mismatch.")
    git_header = b"blob " + str(len(data)).encode("ascii") + b"\0"
    actual = hashlib.sha1(git_header + data).hexdigest()
    if actual != sha:
        raise SourceDiscoveryError("Git source integrity mismatch.")
    if b"\x00" in data:
        raise SourceDiscoveryError("Binary content rejected.")
    try:
        data.decode("utf-8")
    except UnicodeError as exc:
        raise SourceDiscoveryError("Non-UTF-8 source rejected.") from exc
    return data

def quarantine_source(
    candidate: SourceCandidate,
    *,
    fetch: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Store verified source as inert JSON, never as runnable project files."""
    fetch = fetch or _api_json
    repo = _repository(candidate.repository)
    revision = _revision(candidate.revision)
    entries = inspect_source_tree(candidate, fetch=fetch)
    sources = []
    for entry in entries:
        data = _verified_blob(repo, entry, fetch)
        sources.append({
            "path": entry["path"],
            "git_blob": entry["sha"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_base64": base64.b64encode(data).decode("ascii"),
        })

    payload = {
        "format": 1,
        "candidate": asdict(candidate),
        "state": "quarantined",
        "execution_approved": False,
        "build_approved": False,
        "security_review": "pending",
        "sources": sources,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()

    data_root = validate_safe_path(_data_root(), write=True)
    root = validate_safe_path(
        data_root / "source_quarantine",
        write=True,
        allowed_roots=[data_root],
    )
    root.mkdir(parents=True, exist_ok=True)
    destination = validate_safe_path(
        root / (digest + ".json"),
        write=True,
        allowed_roots=[root],
    )
    fd, temporary = tempfile.mkstemp(
        prefix=".source-", suffix=".tmp", dir=str(root)
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass

    return {
        "repository": repo,
        "revision": revision,
        "package_sha256": digest,
        "file_count": len(sources),
        "state": "quarantined",
        "security_review": "pending",
        "build_approved": False,
        "execution_approved": False,
    }