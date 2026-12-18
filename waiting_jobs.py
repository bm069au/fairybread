"""Provider failure handling and a persistent, thread-safe Waiting Jobs ledger."""

from __future__ import annotations

import difflib
import hashlib
import inspect
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from typing import Any


def _path_or_fallback(value: Any, fallback: Path) -> Path:
    try:
        if value:
            return Path(value).expanduser().resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        pass
    try:
        return fallback.expanduser().resolve()
    except (OSError, RuntimeError, TypeError, ValueError):
        return Path.cwd()


def _resolve_runtime_paths() -> tuple[Path, Path]:
    cwd = Path.cwd()
    sandbox_fallback = _path_or_fallback(
        os.environ.get("IDLE_SANDBOX_ROOT") or (cwd / "exp_mempalace"),
        cwd / "exp_mempalace",
    )
    live_fallback = _path_or_fallback(
        os.environ.get("IDLE_LIVE_DIR") or os.environ.get("PALACE_LIVE_DIR") or cwd,
        cwd,
    )
    sandbox_root, live_dir = sandbox_fallback, live_fallback

    try:
        import palace_ouroboros  # type: ignore

        sandbox_root = _path_or_fallback(
            getattr(palace_ouroboros, "SANDBOX_ROOT", None), sandbox_fallback
        )
        live_dir = _path_or_fallback(
            getattr(palace_ouroboros, "LIVE_DIR", None), live_fallback
        )
    except Exception:
        pass

    return sandbox_root, live_dir


SANDBOX_ROOT, LIVE_DIR = _resolve_runtime_paths()
WAITING_JOBS_PATH = SANDBOX_ROOT / "waiting_jobs.json"

_LEDGER_LOCK = threading.RLock()
_POPUP_LOCK = threading.Lock()
_POPUP_SHOWN: set[str] = set()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _provider_key(provider: str) -> str:
    return str(provider or "").strip().casefold()

PROVIDER_BILLING_URLS: dict[str, str] = {
    "openrouter": "https://openrouter.ai/settings/credits",
    "openai": "https://platform.openai.com/settings/organization/billing/overview",
    "gemini": "https://aistudio.google.com/app/apikey",
    "google": "https://aistudio.google.com/app/apikey",
    "deepseek": "https://platform.deepseek.com/top_up",
    "anthropic": "https://console.anthropic.com/settings/billing",
    "claude": "https://console.anthropic.com/settings/billing",
    "mistral": "https://console.mistral.ai/billing",
    "groq": "https://console.groq.com/settings/billing",
    "cohere": "https://dashboard.cohere.com/billing",
    "qwen": "https://deepinfra.com/dash/billing",
    "deepinfra": "https://deepinfra.com/dash/billing",
    "cerebras": "https://cloud.cerebras.ai/",
    "xai": "https://console.x.ai/",
    "grok": "https://console.x.ai/",
    "together": "https://api.together.ai/settings/billing",
    "perplexity": "https://www.perplexity.ai/settings/api",
}

def get_provider_billing_url(provider: str, *, is_openrouter: bool = False) -> str:
    """Return the provider's official billing/recharge URL, or an empty string if unknown/local."""
    if is_openrouter:
        return PROVIDER_BILLING_URLS["openrouter"]
    return PROVIDER_BILLING_URLS.get(_provider_key(provider), "")


# ---------------------------------------------------------------------------
# Provider failure classifier
# ---------------------------------------------------------------------------

def classify_provider_error(
    provider: str,
    error_text: str,
    status_code: int | None = None,
    *,
    is_openrouter: bool = False,
) -> dict[str, Any]:
    """Return a stable failure category and basic retry guidance."""
    text = str(error_text or "")
    low = text.casefold()
    try:
        status = int(status_code) if status_code is not None else None
    except (TypeError, ValueError):
        status = None

    if status == 402 or any(term in low for term in (
        "insufficient_quota",
        "exceeded your current quota",
        "out of credit",
        "credit balance",
        "payment required",
        "billing_hard_limit",
    )):
        kind = "CREDIT_EXHAUSTED"
    elif status == 429 or any(term in low for term in (
        "rate_limit", "otpm", "itpm", "rpm", "too many requests",
    )):
        kind = "RATE_LIMIT"
    elif status == 413 or any(term in low for term in (
        "request too large", "context_length_exceeded", "max_tokens",
    )) or (
        "finish_reason" in low and "length" in low
    ):
        kind = "CHUNK_LIMIT"
    elif status in {502, 503, 504} or any(term in low for term in (
        "getaddrinfo",
        "timed out",
        "timeout",
        "connection reset",
        "connection error",
        "streaming_dead_socket",
        "502",
        "503",
        "504",
    )):
        kind = "TRANSIENT_NETWORK"
    else:
        kind = "CODE_ERROR"

    return {
        "provider": str(provider or ""),
        "kind": kind,
        "retryable": kind in {"RATE_LIMIT", "CHUNK_LIMIT", "TRANSIENT_NETWORK"},
        "credit_depleted": kind == "CREDIT_EXHAUSTED",
        "is_openrouter": bool(is_openrouter),
        "reason": text.strip() or kind,
    }


# ---------------------------------------------------------------------------
# Temp-worker borrowing and once-per-session popup state
# ---------------------------------------------------------------------------

def _company(provider: str) -> str:
    """Best-effort provider family identification for cross-company selection."""
    value = re.sub(r"[^a-z0-9]+", "_", str(provider or "").casefold()).strip("_")
    aliases = (
        (("openai", "chatgpt", "gpt"), "openai"),
        (("google", "gemini"), "google"),
        (("anthropic", "claude"), "anthropic"),
        (("mistral",), "mistral"),
        (("cohere",), "cohere"),
        (("groq",), "groq"),
        (("cerebras",), "cerebras"),
        (("deepseek",), "deepseek"),
        (("qwen",), "qwen"),
        (("openrouter",), "openrouter"),
        (("ollama",), "ollama"),
    )
    tokens = value.split("_")
    for names, family in aliases:
        if any(token in names for token in tokens):
            return family
    # Strip a trailing numeric instance suffix for unrecognized providers.
    return re.sub(r"_\d+$", "", value)


def select_temp_worker(
    failed_provider: str,
    active_providers: list[str],
    *,
    funded_providers: list[str] | None = None,
    is_openrouter: bool = False,
    error_kind: str = "CREDIT_EXHAUSTED",
) -> dict[str, Any]:
    """Select a funded alternate, preferring a different provider company."""
    kind = str(error_kind or "").strip().upper()
    if is_openrouter and kind == "CREDIT_EXHAUSTED":
        return {
            "action": "PAUSE_WALLET_EMPTY",
            "replacement": "",
            "same_company": False,
            "reason": "OpenRouter shared wallet depleted — recharge required before continuing.",
        }

    source = funded_providers if funded_providers is not None else active_providers
    pool = [str(item).strip() for item in (source or []) if str(item).strip()]
    failed_key = _provider_key(failed_provider)

    # A depleted credential is not a healthy replacement. For other failure
    # kinds, a separately configured instance may still be a valid retry.
    if kind == "CREDIT_EXHAUSTED":
        pool = [item for item in pool if _provider_key(item) != failed_key]

    failed_company = _company(failed_provider)
    cross_company = [item for item in pool if _company(item) != failed_company]
    if cross_company:
        picked = cross_company[0]
        return {
            "action": "BORROW_CROSS_COMPANY",
            "replacement": picked,
            "same_company": False,
            "reason": f"Using funded provider {picked} from a different provider company.",
        }

    same_company = [item for item in pool if _company(item) == failed_company]
    if same_company:
        picked = same_company[0]
        return {
            "action": "BORROW_SAME_COMPANY_INSTANCE",
            "replacement": picked,
            "same_company": True,
            "reason": f"Using another funded {failed_provider} instance.",
        }

    return {
        "action": "PAUSE_WALLET_EMPTY",
        "replacement": "",
        "same_company": False,
        "reason": "No funded providers remain — park job and request user recharge.",
    }


def should_show_credit_popup(provider: str) -> bool:
    with _POPUP_LOCK:
        return _provider_key(provider) not in _POPUP_SHOWN


def mark_credit_popup_shown(provider: str) -> None:
    with _POPUP_LOCK:
        _POPUP_SHOWN.add(_provider_key(provider))


def reset_credit_popup_session() -> None:
    with _POPUP_LOCK:
        _POPUP_SHOWN.clear()


# ---------------------------------------------------------------------------
# Persistent Waiting Jobs ledger
# ---------------------------------------------------------------------------

def _read_jobs_unlocked() -> list[dict[str, Any]]:
    try:
        with WAITING_JOBS_PATH.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if isinstance(payload, list):
            return [job for job in payload if isinstance(job, dict)]
        if isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
            return [job for job in payload["jobs"] if isinstance(job, dict)]
    except (OSError, ValueError, TypeError):
        pass
    return []


def _write_jobs_unlocked(jobs: list[dict[str, Any]]) -> None:
    WAITING_JOBS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{WAITING_JOBS_PATH.name}.",
        suffix=".tmp",
        dir=str(WAITING_JOBS_PATH.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump({"version": 1, "jobs": jobs}, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, WAITING_JOBS_PATH)
    except Exception:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _mirror_summary(summary: str) -> None:
    """Best-effort Memory Palace mirror; ledger operations do not depend on it."""
    try:
        import memory_service  # type: ignore

        updater = getattr(memory_service, "ai_update_memory_summary", None)
        if not callable(updater):
            return
        try:
            signature = inspect.signature(updater)
        except (TypeError, ValueError):
            return

        parameters = signature.parameters
        for name in ("summary", "text", "content", "memory_summary"):
            parameter = parameters.get(name)
            if parameter is not None:
                updater(**{name: summary})
                return

        required_positional = [
            parameter for parameter in parameters.values()
            if parameter.default is inspect.Parameter.empty
            and parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        if len(required_positional) == 1:
            updater(summary)
    except Exception:
        pass


def _base_path(base_dir: Path | None) -> Path:
    return _path_or_fallback(base_dir, LIVE_DIR)


def _stored_target(target: str, base: Path) -> tuple[str, Path]:
    raw = Path(str(target)).expanduser()
    candidate = raw if raw.is_absolute() else base / raw
    try:
        resolved = candidate.resolve()
    except (OSError, RuntimeError):
        resolved = candidate.absolute()
    try:
        stored = resolved.relative_to(base).as_posix()
    except ValueError:
        stored = str(resolved)
    return stored, resolved


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _hash_targets(
    target_files: list[str] | None,
    base: Path,
) -> tuple[list[str], dict[str, str]]:
    targets: list[str] = []
    hashes: dict[str, str] = {}
    seen: set[str] = set()
    for target in target_files or []:
        stored, path = _stored_target(str(target), base)
        if stored in seen:
            continue
        seen.add(stored)
        targets.append(stored)
        try:
            if path.is_file():
                hashes[stored] = _sha256(path)
        except OSError:
            continue
    return targets, hashes


def _brief_summary(job: dict[str, Any]) -> str:
    prompt = str(job.get("prompt", "")).replace("\n", " ").strip()
    if len(prompt) > 240:
        prompt = prompt[:237] + "..."
    return (
        f"Waiting job {job.get('job_id', '')} "
        f"({job.get('status', 'waiting')}): {prompt}"
    )


def _new_job(
    prompt: str,
    *,
    target_files: list[str] | None,
    completed_steps: list[str] | None,
    remaining_steps: list[str] | None,
    blocker_kind: str,
    blocker_detail: str,
    provider: str,
    billing_url: str,
    base_dir: Path | None,
) -> dict[str, Any]:
    now = _now_iso()
    base = _base_path(base_dir)
    targets, hashes = _hash_targets(target_files, base)
    text = str(prompt or "")
    return {
        "job_id": uuid.uuid4().hex,
        "created_at": now,
        "updated_at": now,
        "status": "waiting",
        "prompt": text,
        "original_prompts": [text],
        "target_files": targets,
        "base_hashes": hashes,
        "completed_steps": list(completed_steps or []),
        "remaining_steps": list(remaining_steps or []),
        "blocker_kind": str(blocker_kind or ""),
        "blocker_detail": str(blocker_detail or ""),
        "provider": str(provider or ""),
        "billing_url": str(billing_url or ""),
    }


def park_waiting_job(
    prompt: str,
    *,
    target_files: list[str] | None = None,
    completed_steps: list[str] | None = None,
    remaining_steps: list[str] | None = None,
    blocker_kind: str = "",
    blocker_detail: str = "",
    provider: str = "",
    billing_url: str = "",
    base_dir: Path | None = None,
) -> dict[str, Any]:
    paused_provider = str(provider or "").strip()
    if not str(billing_url or "").strip() and paused_provider:
        billing_url = get_provider_billing_url(
            paused_provider,
            is_openrouter=(_provider_key(paused_provider) == "openrouter"),
        )
    job = _new_job(
        prompt,
        target_files=target_files,
        completed_steps=completed_steps,
        remaining_steps=remaining_steps,
        blocker_kind=blocker_kind,
        blocker_detail=blocker_detail,
        provider=provider,
        billing_url=billing_url,
        base_dir=base_dir,
    )
    with _LEDGER_LOCK:
        jobs = _read_jobs_unlocked()
        jobs.append(job)
        _write_jobs_unlocked(jobs)
    _mirror_summary(_brief_summary(job))
    return job


def list_waiting_jobs(status: str = "waiting") -> list[dict[str, Any]]:
    wanted = str(status or "").strip().casefold()
    with _LEDGER_LOCK:
        return [
            dict(job) for job in _read_jobs_unlocked()
            if str(job.get("status", "")).casefold() == wanted
        ]


def check_waiting_job_staleness(
    job_id: str,
    *,
    base_dir: Path | None = None,
) -> dict[str, Any]:
    with _LEDGER_LOCK:
        job = next(
            (item for item in _read_jobs_unlocked() if item.get("job_id") == job_id),
            None,
        )
    if job is None:
        return {
            "job_id": job_id,
            "found": False,
            "stale": False,
            "changed_files": [],
            "missing_files": [],
        }

    base = _base_path(base_dir)
    expected = job.get("base_hashes", {})
    if not isinstance(expected, dict):
        expected = {}

    changed: list[str] = []
    missing: list[str] = []
    for target in job.get("target_files", []):
        stored, path = _stored_target(str(target), base)
        try:
            exists = path.is_file()
        except OSError:
            exists = False
        if not exists:
            if stored in expected:
                missing.append(str(target))
            continue

        try:
            current_hash = _sha256(path)
        except OSError:
            missing.append(str(target))
            continue

        parked_hash = expected.get(stored, expected.get(str(target)))
        if parked_hash is None or current_hash != parked_hash:
            changed.append(str(target))

    return {
        "job_id": job_id,
        "found": True,
        "stale": bool(changed or missing),
        "changed_files": changed,
        "missing_files": missing,
    }


def resolve_waiting_job(job_id: str, decision: str) -> dict[str, Any]:
    normalized = str(decision or "").strip().casefold()
    if normalized not in {"approved", "declined"}:
        raise ValueError("decision must be 'approved' or 'declined'")

    with _LEDGER_LOCK:
        jobs = _read_jobs_unlocked()
        for job in jobs:
            if job.get("job_id") == job_id:
                now = _now_iso()
                job["status"] = normalized
                job["resolved_at"] = now
                job["updated_at"] = now
                _write_jobs_unlocked(jobs)
                result = dict(job)
                break
        else:
            return {"job_id": job_id, "found": False, "status": ""}

    _mirror_summary(_brief_summary(result))
    return result


# ---------------------------------------------------------------------------
# Duplicate detection and merge
# ---------------------------------------------------------------------------

def _prompt_similarity(first: str, second: str) -> float:
    a = str(first or "").casefold().strip()
    b = str(second or "").casefold().strip()
    if not a or not b:
        return 0.0

    sequence_score = difflib.SequenceMatcher(None, a, b).ratio()
    tokens_a = set(re.findall(r"\w+", a))
    tokens_b = set(re.findall(r"\w+", b))
    union = tokens_a | tokens_b
    token_score = len(tokens_a & tokens_b) / len(union) if union else 0.0
    return max(sequence_score, token_score)


def _job_prompt_candidates(job: dict[str, Any]) -> list[str]:
    prompts = job.get("original_prompts")
    candidates = [str(prompt) for prompt in prompts] if isinstance(prompts, list) else []
    current = str(job.get("prompt", "") or "")
    if current:
        candidates.append(current)
    return candidates or [str(job.get("merged_prompt", "") or "")]


def _job_similarity(first: dict[str, Any], second: dict[str, Any]) -> float:
    return max(
        (
            _prompt_similarity(a, b)
            for a in _job_prompt_candidates(first)
            for b in _job_prompt_candidates(second)
        ),
        default=0.0,
    )


def find_duplicate_waiting_jobs(
    similarity_threshold: float = 0.65,
) -> list[dict[str, Any]]:
    try:
        threshold = float(similarity_threshold)
    except (TypeError, ValueError):
        threshold = 0.65
    if not math.isfinite(threshold):
        threshold = 0.65
    threshold = max(0.0, min(1.0, threshold))

    jobs = list_waiting_jobs("waiting")
    adjacency: dict[int, set[int]] = {index: set() for index in range(len(jobs))}
    pair_scores: dict[tuple[int, int], float] = {}

    for first_index, first in enumerate(jobs):
        first_files = {str(item) for item in first.get("target_files", []) if item}
        for second_index in range(first_index + 1, len(jobs)):
            second = jobs[second_index]
            second_files = {str(item) for item in second.get("target_files", []) if item}
            shared = first_files & second_files
            identical_nonempty_files = bool(first_files) and first_files == second_files
            score = _job_similarity(first, second)
            if identical_nonempty_files or score >= threshold:
                adjacency[first_index].add(second_index)
                adjacency[second_index].add(first_index)
                pair_scores[(first_index, second_index)] = (
                    1.0 if identical_nonempty_files else score
                )

    groups: list[dict[str, Any]] = []
    visited: set[int] = set()
    for start in adjacency:
        if start in visited or not adjacency[start]:
            continue
        stack = [start]
        component: set[int] = set()
        while stack:
            current = stack.pop()
            if current in component:
                continue
            component.add(current)
            stack.extend(adjacency[current] - component)
        visited.update(component)

        indices = sorted(component)
        if len(indices) < 2:
            continue
        common_files = {
            str(item) for item in jobs[indices[0]].get("target_files", []) if item
        }
        for index in indices[1:]:
            common_files &= {
                str(item) for item in jobs[index].get("target_files", []) if item
            }
        group_scores = [
            score
            for (left, right), score in pair_scores.items()
            if left in component and right in component
        ]
        groups.append({
            "job_ids": [str(jobs[index].get("job_id", "")) for index in indices],
            "similarity": max(group_scores, default=0.0),
            "shared_files": sorted(common_files),
        })

    return groups


def merge_duplicate_waiting_jobs(
    job_ids: list[str],
    merged_prompt: str,
    *,
    cleaner_notes: str = "",
) -> dict[str, Any]:
    requested = list(dict.fromkeys(str(item) for item in job_ids if str(item)))
    if len(requested) < 2:
        raise ValueError("At least two waiting job IDs are required to merge.")

    with _LEDGER_LOCK:
        jobs = _read_jobs_unlocked()
        by_id = {
            str(job.get("job_id")): job
            for job in jobs
            if job.get("job_id") is not None
        }
        if any(
            job_id not in by_id or by_id[job_id].get("status") != "waiting"
            for job_id in requested
        ):
            return {
                "found": False,
                "job_ids": requested,
                "reason": "One or more jobs were not found in the active waiting queue.",
            }

        sources = [by_id[job_id] for job_id in requested]
        originals: list[str] = []
        targets: list[str] = []
        seen_targets: set[str] = set()
        combined_hashes: dict[str, str] = {}
        completed: list[str] = []
        remaining: list[str] = []

        for source in sources:
            prompts = source.get("original_prompts")
            if isinstance(prompts, list):
                originals.extend(str(prompt or "") for prompt in prompts)
            else:
                originals.append(str(source.get("prompt", "") or ""))

            for target in source.get("target_files", []):
                value = str(target)
                if value not in seen_targets:
                    seen_targets.add(value)
                    targets.append(value)

            hashes = source.get("base_hashes", {})
            if isinstance(hashes, dict):
                for path, digest in hashes.items():
                    combined_hashes.setdefault(str(path), str(digest))

            completed.extend(
                str(step) for step in source.get("completed_steps", []) if step
            )
            remaining.extend(
                str(step) for step in source.get("remaining_steps", []) if step
            )

        now = _now_iso()
        prompt = str(merged_prompt or "")
        merged = {
            "job_id": uuid.uuid4().hex,
            "created_at": now,
            "updated_at": now,
            "status": "waiting",
            "prompt": prompt,
            "original_prompts": originals,
            "target_files": targets,
            "base_hashes": combined_hashes,
            "completed_steps": list(dict.fromkeys(completed)),
            "remaining_steps": list(dict.fromkeys(remaining)),
            "blocker_kind": next(
                (str(source.get("blocker_kind", "")) for source in sources
                 if source.get("blocker_kind")),
                "",
            ),
            "blocker_detail": next(
                (str(source.get("blocker_detail", "")) for source in sources
                 if source.get("blocker_detail")),
                "",
            ),
            "provider": next(
                (str(source.get("provider", "")) for source in sources
                 if source.get("provider")),
                "",
            ),
            "billing_url": next(
                (str(source.get("billing_url", "")) for source in sources
                 if source.get("billing_url")),
                "",
            ),
            "cleaner_notes": str(cleaner_notes or ""),
            "merged_from": requested,
        }

        for source in sources:
            source["status"] = "merged"
            source["merged_into"] = merged["job_id"]
            source["resolved_at"] = now
            source["updated_at"] = now

        jobs.append(merged)
        _write_jobs_unlocked(jobs)

    _mirror_summary(_brief_summary(merged))
    return merged