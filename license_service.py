"""Offline Ed25519 per-person major-version license & plugin keyring service for Fairybread."""
from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

from integrity_service import _load_public_key_b64, verify_bytes
from palace_config import FAIRYBREAD_VERSION, get_app_install_dir

BUY_CORE_LICENSE_URL = "https://fairybread.me/#pricing"
COMMUNITY_KEY_REQUEST_URL = (
    "mailto:bm069au@gmail.com?subject=Fairybread%20Community%20License%20Request"
    "&body=Hi%20Brett%2C%0A%0AI%20would%20like%20to%20request%20a%20needs-based%20free"
    "%20community%20license%20key%20for%20Fairybread%20v1.x.%0A%0AName%3A%20"
)
HARDSHIP_KEY_REQUEST_URL = (
    "mailto:bm069au@gmail.com?subject=Fairybread%20Hardship%20License%20Request"
)

TRIAL_DAYS = 14
_ACCEPTED_PREFIXES = ("FBM1-", "FBP1-", "FB1-")
_ACTIVE_DAYS_CAP = 400
_STORE_SCHEMA_VERSION = 1

def get_license_store_path() -> Path:
    """Return the per-user license keyring path (parent is created lazily on write)."""
    root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    return root / "Fairybread" / "license.json"

def parse_version_info(version_str: str = "") -> dict[str, Any]:
    """Parse a version string into major/minor/is_beta.

    A leading 'v'/'V' is stripped. Any major == 0 is considered a beta build.
    Falls back to ``FAIRYBREAD_VERSION`` when ``version_str`` is empty.
    """
    raw = str(version_str or "").strip()
    if not raw:
        raw = str(FAIRYBREAD_VERSION or "").strip()
    clean = raw.lstrip("vV")
    match = re.match(r"^(\d+)\.(\d+)", clean)
    major = int(match.group(1)) if match else 0
    minor = int(match.group(2)) if match else 0
    return {
        "major": major,
        "minor": minor,
        "is_beta": major == 0,
    }

def _b64url_decode(value: str) -> bytes:
    text = str(value or "").strip()
    if not text:
        raise ValueError("Empty base64url field")
    padded = text + ("=" * (-len(text) % 4))
    try:
        return base64.b64decode(padded, altchars=b"-_", validate=True)
    except Exception as exc:
        raise ValueError("Malformed base64url license token") from exc

def _resolve_public_key_b64(public_b64: str = "") -> str:
    if public_b64 and public_b64.strip():
        return public_b64.strip()
    loaded = _load_public_key_b64(get_app_install_dir())
    return str(loaded or "").strip()

def _sanitize_visible_part(value: str) -> str:
    cleaned = " ".join(str(value or "").split())
    return cleaned.replace("[", "(").replace("]", ")").replace("|", "/")


def _normalize_token_line(line: str) -> str:
    stripped = line.strip()
    matched_prefix = next((p for p in _ACCEPTED_PREFIXES if stripped.startswith(p)), "")
    if not matched_prefix:
        return "".join(stripped.split())
    body = stripped[len(matched_prefix):]
    if body.startswith("["):
        end_idx = body.find("]-")
        if end_idx != -1:
            tag_inner = " ".join(body[1:end_idx].split())
            rest = "".join(body[end_idx + 2:].split())
            return f"{matched_prefix}[{tag_inner}]-{rest}"
    return "".join(stripped.split())


def _extract_token_from_text(raw_text: str) -> str:
    """Strip comments/whitespace and select the first FB1-/FBM1-/FBP1- token line."""
    raw = str(raw_text or "")
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith(_ACCEPTED_PREFIXES):
            return _normalize_token_line(stripped)
    return _normalize_token_line(raw)

def verify_license_token(token: str, public_b64: str = "") -> dict[str, Any]:
    """Verify an Ed25519-signed Fairybread license token and return the normalized payload.

    Token format:
      <PREFIX>[<holder>|<email>]-<base64url(payload_json)>.<base64url(ed25519_sig_raw)>
      (or legacy <PREFIX><base64url(payload_json)>.<base64url(ed25519_sig_raw)>)
    Accepted prefixes: FBM1- (add-on), FBP1- (product), FB1- (core v1.x).
    """
    clean_token = _extract_token_from_text(token)
    if not clean_token:
        raise ValueError("Empty license token")

    matched_prefix = next((p for p in _ACCEPTED_PREFIXES if clean_token.startswith(p)), "")
    if not matched_prefix:
        raise ValueError(f"Unrecognized license token prefix (expected one of {_ACCEPTED_PREFIXES})")

    body = clean_token[len(matched_prefix):]
    vis_holder: str | None = None
    vis_email: str | None = None
    if body.startswith("["):
        end_idx = body.find("]-")
        if end_idx == -1:
            raise ValueError("Malformed license token (unterminated visible identity tag)")
        tag_inner = body[1:end_idx]
        body = body[end_idx + 2:]
        if "|" in tag_inner:
            h_part, e_part = tag_inner.split("|", 1)
            vis_holder = " ".join(h_part.split())
            vis_email = " ".join(e_part.split())
        else:
            vis_holder = " ".join(tag_inner.split())
            vis_email = ""

    parts = body.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError("Malformed license token (expected payload.signature)")

    try:
        payload_bytes = _b64url_decode(parts[0])
        sig_raw = _b64url_decode(parts[1])
    except ValueError as exc:
        raise ValueError(f"Malformed license token: {exc}") from exc

    pub = _resolve_public_key_b64(public_b64)
    if not pub:
        raise ValueError("Invalid Ed25519 license signature")

    sig_std_b64 = base64.b64encode(sig_raw).decode("ascii")
    if not verify_bytes(payload_bytes, sig_std_b64, pub):
        raise ValueError("Invalid Ed25519 license signature")

    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError("License payload is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ValueError("License payload must be a JSON object")

    key_id_raw = payload.get("key_id")
    if not isinstance(key_id_raw, str) or not key_id_raw.strip():
        raise ValueError("License payload requires a non-empty 'key_id' string")
    key_id = key_id_raw.strip()

    holder_raw = payload.get("holder", "Licensed User")
    email_raw = payload.get("email", "")
    tier_raw = payload.get("tier", "personal")
    issued_raw = payload.get("issued", "")
    for name, value in (
        ("holder", holder_raw),
        ("email", email_raw),
        ("tier", tier_raw),
        ("issued", issued_raw),
    ):
        if not isinstance(value, str):
            raise ValueError(f"License payload field '{name}' must be a string")

    holder = holder_raw.strip() or "Licensed User"
    email = email_raw.strip()
    tier = tier_raw.strip().lower() or "personal"
    issued = issued_raw.strip()

    users_raw = payload.get("users", 1)
    major_raw = payload.get("major", 1)
    if isinstance(users_raw, bool) or not isinstance(users_raw, int) or users_raw < 1:
        raise ValueError("License payload field 'users' must be an integer >= 1")
    if isinstance(major_raw, bool) or not isinstance(major_raw, int) or major_raw < 1:
        raise ValueError("License payload field 'major' must be an integer >= 1")
    users = int(users_raw)
    major = int(major_raw)

    products_raw = payload.get("products")
    if isinstance(products_raw, str):
        products_raw = [products_raw]
    if not isinstance(products_raw, list) or not products_raw:
        raise ValueError("License payload field 'products' must be a non-empty list")
    products: list[str] = []
    for product in products_raw:
        if not isinstance(product, str) or not product.strip():
            raise ValueError("License payload field 'products' may only contain non-empty strings")
        normalized = product.strip().lower()
        if normalized not in products:
            products.append(normalized)
    if not products:
        raise ValueError("License payload field 'products' cannot be empty")

    if vis_holder is not None:
        expected_holder = _sanitize_visible_part(holder)
        expected_email = _sanitize_visible_part(email)
        if vis_holder != expected_holder or (vis_email or "") != expected_email:
            raise ValueError("Visible license holder/email does not match signed payload")

    return {
        "key_id": key_id,
        "holder": holder,
        "email": email,
        "users": users,
        "major": major,
        "products": products,
        "tier": tier,
        "issued": issued,
        "raw_token": clean_token,
    }

def _parse_iso_date(raw_value: Any) -> date | None:
    text = str(raw_value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None

def _default_store() -> dict[str, Any]:
    return {
        "schema_version": _STORE_SCHEMA_VERSION,
        "first_seen_date": "",
        "keys": [],
        "revoked_key_ids": [],
        "active_days": [],
        "ai_turns_count": 0,
    }

def load_keyring(store_path: Path | None = None) -> dict[str, Any]:
    """Load the local keyring, returning a valid default on missing/corrupt JSON."""
    path = Path(store_path) if store_path is not None else get_license_store_path()
    try:
        if not path.is_file():
            return _default_store()
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _default_store()

    if not isinstance(data, dict):
        return _default_store()

    store = _default_store()
    try:
        store["schema_version"] = int(
            data.get("schema_version", _STORE_SCHEMA_VERSION) or _STORE_SCHEMA_VERSION
        )
    except (TypeError, ValueError):
        store["schema_version"] = _STORE_SCHEMA_VERSION

    parsed_first_seen = _parse_iso_date(data.get("first_seen_date", ""))
    if parsed_first_seen is not None:
        store["first_seen_date"] = parsed_first_seen.isoformat()

    keys = data.get("keys")
    if isinstance(keys, list):
        store["keys"] = [item for item in keys if isinstance(item, dict)]

    revoked = data.get("revoked_key_ids")
    if isinstance(revoked, list):
        store["revoked_key_ids"] = sorted({
            str(item).strip() for item in revoked if str(item).strip()
        })

    days = data.get("active_days")
    if isinstance(days, list):
        store["active_days"] = sorted({
            str(item) for item in days if str(item)
        })[-_ACTIVE_DAYS_CAP:]

    turns = data.get("ai_turns_count", 0)
    if isinstance(turns, int) and not isinstance(turns, bool):
        store["ai_turns_count"] = max(0, turns)
    return store

def save_keyring(store: dict[str, Any], store_path: Path | None = None) -> None:
    """Atomically persist the keyring JSON (temp file + os.replace in same directory)."""
    path = Path(store_path) if store_path is not None else get_license_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name = ""
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=str(path.parent),
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as temp_file:
            tmp_name = temp_file.name
            json.dump(store, temp_file, ensure_ascii=False, indent=2)
            temp_file.write("\n")
            temp_file.flush()
            try:
                os.fsync(temp_file.fileno())
            except OSError:
                pass
        os.replace(tmp_name, str(path))
    except Exception:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise

def activate_license_key(
    raw_text_or_path: str,
    *,
    public_b64: str = "",
    store_path: Path | None = None,
) -> dict[str, Any]:
    """Verify, stack, and persist a license key (paste-text OR file path like .fblicense)."""
    src = str(raw_text_or_path or "").strip()
    if not src:
        raise ValueError("Empty license input")

    text = src
    try:
        candidate = Path(src)
        if candidate.is_file():
            text = candidate.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError):
        pass

    verified = verify_license_token(text, public_b64=public_b64)
    key_id = verified["key_id"]

    store = load_keyring(store_path=store_path)
    if key_id in set(store.get("revoked_key_ids", [])):
        raise ValueError(f"License key {key_id} has been revoked (publicly leaked key).")

    kept = [
        item for item in store.get("keys", [])
        if not isinstance(item, dict) or str(item.get("key_id") or "").strip() != key_id
    ]
    kept.append(verified)
    store["keys"] = kept
    save_keyring(store, store_path=store_path)
    return verified

def remove_license_key(key_id: str, *, store_path: Path | None = None) -> bool:
    """Remove one stored key by key_id. Returns True if a key was removed."""
    target = str(key_id or "").strip()
    if not target:
        return False

    store = load_keyring(store_path=store_path)
    before = len(store.get("keys", []))
    store["keys"] = [
        item for item in store.get("keys", [])
        if not isinstance(item, dict) or str(item.get("key_id") or "").strip() != target
    ]
    if len(store["keys"]) == before:
        return False
    save_keyring(store, store_path=store_path)
    return True

def ensure_trial_started(
    *,
    store_path: Path | None = None,
    today_str: str = "",
) -> str:
    """Ensure ``first_seen_date`` is recorded in the keyring and return its ISO date."""
    store = load_keyring(store_path=store_path)
    existing = _parse_iso_date(store.get("first_seen_date", ""))
    if existing is not None:
        return existing.isoformat()

    today_date = _parse_iso_date(today_str) or date.today()
    candidate_dates = [today_date]
    for raw_day in store.get("active_days", []):
        parsed_day = _parse_iso_date(raw_day)
        if parsed_day is not None:
            candidate_dates.append(parsed_day)

    first_seen = min(candidate_dates).isoformat()
    store["first_seen_date"] = first_seen
    save_keyring(store, store_path=store_path)
    return first_seen

def record_active_usage_day(
    *,
    increment_turns: int = 0,
    store_path: Path | None = None,
) -> dict[str, Any]:
    """Record today's local usage date (capped at 400) and optionally add AI turns."""
    store = load_keyring(store_path=store_path)
    today_date = date.today()
    today = today_date.isoformat()

    days = {str(item) for item in store.get("active_days", []) if str(item)}
    days.add(today)
    store["active_days"] = sorted(days)[-_ACTIVE_DAYS_CAP:]

    if _parse_iso_date(store.get("first_seen_date", "")) is None:
        valid_days = [today_date]
        for raw_day in store["active_days"]:
            parsed_day = _parse_iso_date(raw_day)
            if parsed_day is not None:
                valid_days.append(parsed_day)
        store["first_seen_date"] = min(valid_days).isoformat()

    try:
        turns_to_add = max(0, int(increment_turns))
    except (TypeError, ValueError, OverflowError):
        turns_to_add = 0

    current_turns = store.get("ai_turns_count", 0)
    if not isinstance(current_turns, int) or isinstance(current_turns, bool):
        current_turns = 0
    store["ai_turns_count"] = max(0, current_turns + turns_to_add)

    save_keyring(store, store_path=store_path)
    return {
        "first_seen_date": store["first_seen_date"],
        "active_days_count": len(store["active_days"]),
        "ai_turns_count": store["ai_turns_count"],
    }

def apply_signed_revocation_doc(
    doc: dict[str, Any],
    *,
    public_b64: str = "",
    store_path: Path | None = None,
) -> bool:
    """Verify a signed revocation document and merge its revoked_key_ids into the keyring.

    The document must carry an 'ed25519_signature' (standard base64) over the canonical
    JSON of all other fields (sort_keys=True, separators=(',',':')).
    """
    if not isinstance(doc, dict):
        return False

    signature = doc.get("ed25519_signature")
    if not isinstance(signature, str) or not signature.strip():
        return False

    pub = _resolve_public_key_b64(public_b64)
    if not pub:
        return False

    clean_doc = {key: value for key, value in doc.items() if key != "ed25519_signature"}
    try:
        canonical_bytes = json.dumps(
            clean_doc,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
    except (TypeError, ValueError):
        return False

    if not verify_bytes(canonical_bytes, signature, pub):
        return False

    revoked_raw = clean_doc.get("revoked_key_ids")
    if not isinstance(revoked_raw, list):
        return False
    new_ids = {str(item).strip() for item in revoked_raw if str(item).strip()}

    store = load_keyring(store_path=store_path)
    existing_ids = {str(item) for item in store.get("revoked_key_ids", []) if str(item).strip()}
    existing_ids.update(new_ids)
    store["revoked_key_ids"] = sorted(existing_ids)
    save_keyring(store, store_path=store_path)
    return True

def get_license_status(
    *,
    version_str: str = "",
    public_b64: str = "",
    store_path: Path | None = None,
) -> dict[str, Any]:
    """Compute the full license/entitlement status snapshot for the running version."""
    vinfo = parse_version_info(version_str)
    req_major = 1 if vinfo["is_beta"] else max(1, int(vinfo["major"]))

    store = load_keyring(store_path=store_path)
    revoked_ids = {str(item) for item in store.get("revoked_key_ids", []) if str(item).strip()}

    valid_keys: list[dict[str, Any]] = []
    for entry in store.get("keys", []):
        if not isinstance(entry, dict):
            continue
        token = entry.get("raw_token")
        if not isinstance(token, str) or not token.strip():
            continue
        try:
            verified = verify_license_token(token, public_b64=public_b64)
        except (ValueError, TypeError, UnicodeError):
            continue
        if verified["key_id"] not in revoked_ids:
            valid_keys.append(verified)

    from datetime import date as _date

    req_major = max(1, int(vinfo["major"]))
    core_keys = [key for key in valid_keys if "core" in key["products"]]
    eligible_core_keys = [key for key in core_keys if int(key["major"]) >= req_major]

    active_days_raw = store.get("active_days", [])
    active_days_count = len(active_days_raw) if isinstance(active_days_raw, list) else 0

    today_dt = _date.today()
    raw_first_seen = str(store.get("first_seen_date") or "").strip()
    first_seen_dt = today_dt
    if raw_first_seen:
        try:
            first_seen_dt = _date.fromisoformat(raw_first_seen)
        except ValueError:
            first_seen_dt = today_dt
    elif isinstance(active_days_raw, list) and active_days_raw:
        parsed_active = []
        for item in active_days_raw:
            try:
                parsed_active.append(_date.fromisoformat(str(item).strip()))
            except ValueError:
                continue
        if parsed_active:
            first_seen_dt = min(parsed_active)

    elapsed_days = max(0, (today_dt - first_seen_dt).days)
    trial_limit = int(globals().get("TRIAL_DAYS", 14))

    if eligible_core_keys:
        core_state = "licensed"
        is_licensed = True
        trial_expired = False
        trial_days_remaining = 0
        is_workspace_locked = False
        status_bar_license_text = ""
    else:
        is_licensed = False
        trial_expired = (elapsed_days >= trial_limit) or (active_days_count > trial_limit)
        trial_days_remaining = 0 if trial_expired else max(1, trial_limit - elapsed_days)
        if core_keys:
            core_state = "renewal_needed"
        elif trial_expired:
            core_state = "trial_expired"
        else:
            core_state = "unlicensed_trial"
        is_workspace_locked = (not is_licensed) and trial_expired
        if trial_expired:
            status_bar_license_text = "Unlicensed copy (Expired)"
        else:
            status_bar_license_text = f"Unlicensed copy ({trial_days_remaining}d left)"

    movie_maker_licensed = any(
        "movie_maker" in key["products"] and int(key["major"]) >= req_major
        for key in valid_keys
    )
    highest_core_major = max((int(key["major"]) for key in core_keys), default=0)

    primary_pool = eligible_core_keys or core_keys or valid_keys
    if primary_pool:
        primary = max(
            primary_pool,
            key=lambda key: (
                int(key["major"]),
                int(key["users"]),
                str(key.get("issued") or ""),
                str(key["key_id"]),
            ),
        )
        primary_holder = str(primary["holder"])
        primary_email = str(primary["email"])
        primary_users = int(primary["users"])
        primary_key_id = str(primary["key_id"])
    else:
        primary_holder = ""
        primary_email = ""
        primary_users = 0
        primary_key_id = ""

    raw_turns = store.get("ai_turns_count", 0)
    ai_turns_count = raw_turns if isinstance(raw_turns, int) and not isinstance(raw_turns, bool) else 0
    ai_turns_count = max(0, ai_turns_count)

    should_show_startup_evaluation_notice = not is_licensed

    if is_licensed:
        window_title_tag = ""
    elif core_state == "renewal_needed":
        window_title_tag = f"[v{highest_core_major}.x KEY — RENEW FOR v{req_major}.0]"
    elif trial_expired:
        window_title_tag = "[UNLICENSED COPY — TRIAL EXPIRED]"
    else:
        window_title_tag = f"[UNLICENSED COPY — {trial_days_remaining}D TRIAL]"

    return {
        "core_state": core_state,
        "is_licensed": is_licensed,
        "trial_days_remaining": trial_days_remaining,
        "trial_expired": trial_expired,
        "is_workspace_locked": is_workspace_locked,
        "status_bar_license_text": status_bar_license_text,
        "movie_maker_licensed": movie_maker_licensed,
        "primary_holder": primary_holder,
        "primary_email": primary_email,
        "primary_users": primary_users,
        "primary_key_id": primary_key_id,
        "highest_core_major": highest_core_major,
        "active_days_count": active_days_count,
        "ai_turns_count": ai_turns_count,
        "should_show_startup_evaluation_notice": should_show_startup_evaluation_notice,
        "window_title_tag": window_title_tag,
    }
