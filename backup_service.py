"""Complete Atomic ZIP Backup & Restore Service for Fairybread ('All of It' — Settings, API Keys, Sessions, Memory Palace, Idle Palace, Themes & Images) with AES-256-GCM Password Lock."""
from __future__ import annotations

import base64
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from typing import Any
import zipfile

from credential_store import CredentialStore, dpapi_decrypt, dpapi_encrypt
from palace_config import CONFIG_PATH, get_appdata_root, get_experimental_data_root, get_palace_data_root


BACKUP_FORMAT_VERSION = 2
_PBKDF2_ITERATIONS = 600_000


def _get_machine_fingerprint() -> str:
    """Return a non-sensitive hash of the current machine/user so cross-machine restores know whether DPAPI keys are valid."""
    raw_id = f"{os.environ.get('COMPUTERNAME', '')}:{os.environ.get('USERNAME', '')}"
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography") as key:
                mguid, _ = winreg.QueryValueEx(key, "MachineGuid")
                raw_id = f"{mguid}:{os.environ.get('USERNAME', '')}"
        except Exception:
            pass
    return hashlib.sha256(raw_id.encode("utf-8", errors="replace")).hexdigest()[:24]


def get_palace_appdata_root(custom_root: Path | None = None) -> Path:
    if custom_root is not None:
        return Path(custom_root)
    return get_palace_data_root(CONFIG_PATH)


def encrypt_vault_payload(payload_dict: dict[str, Any], password: str) -> bytes:
    """Encrypt a dictionary of sensitive settings & API keys with PBKDF2-HMAC-SHA256 + AES-256-GCM."""
    clean_pw = (password or "").strip()
    if not clean_pw:
        raise ValueError("A non-empty backup password is required to lock API keys.")
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", clean_pw.encode("utf-8"), salt, _PBKDF2_ITERATIONS, dklen=32)
    plaintext = json.dumps(payload_dict, ensure_ascii=False).encode("utf-8")

    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aesgcm = AESGCM(key)
    ciphertext = aesgcm.encrypt(nonce, plaintext, b"Fairybread.BackupVault.v2")
    envelope = {
        "kdf": "PBKDF2-HMAC-SHA256",
        "iterations": _PBKDF2_ITERATIONS,
        "cipher": "AES-256-GCM",
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
    }
    return (json.dumps(envelope, indent=2) + "\n").encode("utf-8")


def decrypt_vault_payload(vault_bytes: bytes, password: str) -> dict[str, Any]:
    """Decrypt a password-locked AES-256-GCM backup vault, raising PermissionError on bad password."""
    clean_pw = (password or "").strip()
    if not clean_pw:
        raise PermissionError("This backup contains password-protected API keys. Please enter the backup password.")
    try:
        envelope = json.loads(vault_bytes.decode("utf-8"))
        salt = base64.b64decode(envelope["salt"])
        nonce = base64.b64decode(envelope["nonce"])
        ciphertext = base64.b64decode(envelope["ciphertext"])
        iters = int(envelope.get("iterations", _PBKDF2_ITERATIONS))
    except Exception as exc:
        raise ValueError(f"Damaged encrypted backup vault: {exc}") from exc

    key = hashlib.pbkdf2_hmac("sha256", clean_pw.encode("utf-8"), salt, iters, dklen=32)
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, b"Fairybread.BackupVault.v2")
        data = json.loads(plaintext.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        raise PermissionError("Incorrect backup password — could not unlock API keys vault.") from exc


def _extract_decrypted_api_keys(cred_file: Path) -> dict[str, str]:
    """Read credentials.json (or live CredentialStore) and decrypt all DPAPI keys in memory."""
    decrypted_keys: dict[str, str] = {}
    store = CredentialStore(path=cred_file if cred_file.exists() else None)
    target = cred_file if cred_file.exists() else store._resolve_readable_path()
    if not target.exists():
        return decrypted_keys
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        providers = raw.get("providers", {}) if isinstance(raw, dict) else {}
        for pname, pentry in providers.items():
            if isinstance(pentry, dict) and pentry.get("api_key"):
                val = str(pentry["api_key"]).strip()
                plain = dpapi_decrypt(val) if val.startswith("dpapi:") else val
                if plain:
                    decrypted_keys[str(pname)] = plain
    except Exception:
        pass
    return decrypted_keys


def create_full_backup_zip(
    dest_zip_path: Path,
    *,
    config_path: Path = CONFIG_PATH,
    appdata_root: Path | None = None,
    include_memory: bool = True,
    include_settings: bool = True,
    include_generated_images: bool = True,
    include_credentials: bool = True,
    backup_password: str = "",
) -> dict[str, Any]:
    """Create an atomic, SHA-256 checksummed ZIP archive of Fairybread Palace Memory, Conversations,
    Uploaded Files, Generated Images, and (optionally password-locked AES-256-GCM) Settings & API Keys.
    """
    root = get_palace_appdata_root(appdata_root)
    dest_zip = Path(dest_zip_path)
    dest_zip.parent.mkdir(parents=True, exist_ok=True)

    manifest_files: dict[str, dict[str, Any]] = {}
    tmp_zip = dest_zip.with_suffix(".zip.tmp")
    clean_pw = (backup_password or "").strip()
    is_password_locked = False

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        stage_dir = Path(tmp_dir_str)

        def _stage_bytes(data: bytes, arc_rel: str) -> None:
            sha = hashlib.sha256(data).hexdigest()
            target = stage_dir / arc_rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
            manifest_files[arc_rel] = {"size": len(data), "sha256": sha}

        def _stage_file(src: Path, arc_rel: str) -> None:
            if not src.exists() or not src.is_file():
                return
            _stage_bytes(src.read_bytes(), arc_rel)

        # 1. Settings (palace_config.json & custom themes)
        cfg_dict: dict[str, Any] = {}
        if include_settings:
            if Path(config_path).exists():
                try:
                    cfg_dict = json.loads(Path(config_path).read_text(encoding="utf-8"))
                except Exception:
                    cfg_dict = {}
                _stage_file(Path(config_path), "config/palace_config.json")

            # Custom themes & .fbskin folders (anchored in %LOCALAPPDATA%\Fairybread\themes unless appdata_root overridden)
            if appdata_root is not None:
                themes_dir = root / "themes"
            else:
                from palace_theme import get_themes_dir as _get_fb_themes_dir
                themes_dir = _get_fb_themes_dir()
            if themes_dir.is_dir():
                for fp in sorted(themes_dir.rglob("*")):
                    if fp.is_file():
                        rel = fp.relative_to(themes_dir).as_posix()
                        _stage_file(fp, f"appdata/themes/{rel}")

        # 1b. API Keys & Credentials Vault (decoupled from include_settings so Keys-Only exports stay pure)
        if include_credentials:
            if appdata_root is None:
                # Ensure any legacy %LOCALAPPDATA%\Palace\credentials.json keys are merged first
                CredentialStore()
                anchored_cred = get_appdata_root() / "credentials.json"
                cred_file = anchored_cred if (anchored_cred.exists() or not (root / "credentials.json").exists()) else (root / "credentials.json")
            else:
                cred_file = root / "credentials.json"
            if clean_pw:
                api_keys = _extract_decrypted_api_keys(cred_file)
                email_plain_pw = ""
                if include_settings:
                    email_cfg = (
                        cfg_dict.get("email_and_notifications") or cfg_dict.get("email_settings") or {}
                    ) if isinstance(cfg_dict, dict) else {}
                    if isinstance(email_cfg, dict) and email_cfg.get("password_dpapi"):
                        email_plain_pw = dpapi_decrypt(str(email_cfg["password_dpapi"]))
                vault_payload: dict[str, Any] = {
                    "api_keys": api_keys,
                }
                if include_settings:
                    vault_payload["email_password"] = email_plain_pw
                    if cfg_dict:
                        vault_payload["config_snapshot"] = cfg_dict
                enc_bytes = encrypt_vault_payload(vault_payload, clean_pw)
                _stage_bytes(enc_bytes, "vault/credentials.vault.enc")
                is_password_locked = True
            else:
                _stage_file(cred_file, "appdata/credentials.json")

        # 2. Palace Memory, Conversations, Uploaded Files, Idle Palace & Generated Images
        if include_memory:
            mem_db = root / "memory.db"
            if mem_db.exists():
                staged_db = stage_dir / "appdata/memory.db"
                staged_db.parent.mkdir(parents=True, exist_ok=True)
                backed_up = False
                try:
                    from memory_service import SQLiteMemoryIndex
                    SQLiteMemoryIndex(mem_db).backup_to_file(staged_db)
                    backed_up = staged_db.exists()
                except Exception:
                    backed_up = False
                if not backed_up:
                    try:
                        import sqlite3 as _sq3
                        with _sq3.connect(str(mem_db)) as _src_c, _sq3.connect(str(staged_db)) as _dst_c:
                            _src_c.backup(_dst_c)
                        backed_up = staged_db.exists()
                    except Exception as _bk_exc:
                        if mem_db.with_name(mem_db.name + "-wal").exists():
                            raise RuntimeError(
                                f"Cannot safely back up WAL-mode memory.db while locked: {_bk_exc}"
                            ) from _bk_exc
                        _stage_file(mem_db, "appdata/memory.db")
                if backed_up and staged_db.exists():
                    data = staged_db.read_bytes()
                    manifest_files["appdata/memory.db"] = {
                        "size": len(data),
                        "sha256": hashlib.sha256(data).hexdigest(),
                    }

            mem_top_files = [
                "conversations.json",
                "session_context.jsonl",
                "memory_proposals.jsonl",
                "memory_promotions_audit.jsonl",
                "email_uid_cache.json",
            ]
            for fname in mem_top_files:
                _stage_file(root / fname, f"appdata/{fname}")

            subdirs = ["sessions", "uploaded_files", "idle_notebooks", "idle_palace", "mailbox"]
            if include_generated_images:
                subdirs.append("generated_images")
            for sdir in subdirs:
                dpath = root / sdir
                if dpath.is_dir():
                    for fp in sorted(dpath.rglob("*")):
                        if fp.is_file():
                            rel = fp.relative_to(root).as_posix()
                            _stage_file(fp, f"appdata/{rel}")

            sandbox_root = get_experimental_data_root(config_path)
            if sandbox_root.is_dir():
                for sb_rel in (
                    "ai_idle_memory.json",
                    "agent_mailbox.json",
                    "idle_palace/ai_idle_memory.json",
                    "mailbox/agent_mailbox.json",
                ):
                    _stage_file(sandbox_root / sb_rel, f"sandbox/{sb_rel}")
                for sb_dir in (sandbox_root / "files", sandbox_root / "idle_palace" / "files"):
                    if sb_dir.is_dir():
                        for fp in sorted(sb_dir.rglob("*")):
                            if fp.is_file():
                                rel = fp.relative_to(sandbox_root).as_posix()
                                _stage_file(fp, f"sandbox/{rel}")

        from palace_config import FAIRYBREAD_VERSION as _FB_VER
        manifest = {
            "format_version": BACKUP_FORMAT_VERSION,
            "fairybread_version": str(_FB_VER),
            "created_at": datetime.now().astimezone().isoformat(),
            "machine_fingerprint": _get_machine_fingerprint(),
            "password_protected": is_password_locked,
            "included_memory": bool(include_memory),
            "included_settings": bool(include_settings),
            "file_count": len(manifest_files),
            "files": manifest_files,
        }
        manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
        (stage_dir / "manifest.json").write_bytes(manifest_bytes)

        with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(stage_dir.rglob("*")):
                if fp.is_file():
                    zf.write(fp, fp.relative_to(stage_dir).as_posix())

    os.replace(tmp_zip, dest_zip)
    return manifest


def _safe_resolve_under(base_dir: Path, rel_path: str, *, label: str) -> Path:
    """Resolve `rel_path` strictly inside `base_dir` to block ZipSlip / path traversal."""
    clean_rel = (rel_path or "").replace("\\", "/").lstrip("/")
    if not clean_rel or rel_path.startswith(("/", "\\")) or ":" in rel_path.split("/")[0]:
        raise ValueError(f"Unsafe path in {label}: {rel_path}")
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / clean_rel).resolve()
    if not candidate.is_relative_to(base_resolved):
        raise ValueError(f"Unsafe path traversal in {label}: {rel_path}")
    return candidate


def _assess_backup_version_compatibility(manifest: dict[str, Any]) -> dict[str, Any]:
    """Compare backup app/format versions against this Fairybread build and explain how Fairybread handles mismatches."""
    from palace_config import FAIRYBREAD_VERSION, version_to_windows_4part

    cur_ver = str(FAIRYBREAD_VERSION or "").strip()
    bak_ver = str(manifest.get("fairybread_version") or "").strip()
    bak_fmt = int(manifest.get("format_version", BACKUP_FORMAT_VERSION) or BACKUP_FORMAT_VERSION)

    def _ver_tuple(v: str) -> tuple[int, ...]:
        try:
            return tuple(int(x) for x in version_to_windows_4part(v).split("."))
        except Exception:
            return (0, 0, 0, 0)

    if bak_fmt > BACKUP_FORMAT_VERSION:
        return {
            "backup_version": bak_ver or f"format v{bak_fmt}",
            "current_version": cur_ver,
            "version_status": "incompatible_format",
            "version_note": (
                f"Backup uses newer archive format v{bak_fmt} (this Fairybread supports up to v{BACKUP_FORMAT_VERSION}). "
                "Update Fairybread to the latest version before restoring this archive."
            ),
        }

    if not bak_ver:
        return {
            "backup_version": "older (pre-versioned)",
            "current_version": cur_ver,
            "version_status": "older_backup",
            "version_note": (
                f"Version mismatch: backup was created by an older Fairybread build (this PC is running v{cur_ver}). "
                "Fairybread handles this safely: your memory, chats, keys, and settings are restored, and any new settings use safe defaults."
            ),
        }

    if bak_ver == cur_ver:
        return {
            "backup_version": bak_ver,
            "current_version": cur_ver,
            "version_status": "match",
            "version_note": f"Version match (v{cur_ver}).",
        }

    if _ver_tuple(bak_ver) > _ver_tuple(cur_ver):
        return {
            "backup_version": bak_ver,
            "current_version": cur_ver,
            "version_status": "newer_backup",
            "version_note": (
                f"Version mismatch: backup is from a NEWER Fairybread (v{bak_ver}) than this PC (v{cur_ver}). "
                "Fairybread will restore compatible data and preserve unknown settings fields without crashing, "
                "but updating Fairybread on this PC first is recommended for full feature parity."
            ),
        }

    return {
        "backup_version": bak_ver,
        "current_version": cur_ver,
        "version_status": "older_backup",
        "version_note": (
            f"Version mismatch: backup is from an older Fairybread (v{bak_ver}; this PC is running v{cur_ver}). "
            "Fairybread automatically migrates older settings forward — missing new options fill in with current defaults."
        ),
    }


def inspect_backup_zip(src_zip_path: Path) -> dict[str, Any]:
    """Read backup manifest.json cleanly without extracting files, reporting contents and password status."""
    src_zip = Path(src_zip_path)
    if not src_zip.is_file():
        raise FileNotFoundError(f"Backup archive not found: {src_zip}")
    with zipfile.ZipFile(src_zip, "r") as zf:
        if "manifest.json" not in zf.namelist():
            raise ValueError("Invalid backup archive: missing manifest.json.")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
    files_meta: dict[str, dict[str, Any]] = manifest.get("files") or {}
    arc_names = set(files_meta.keys())
    has_creds = ("vault/credentials.vault.enc" in arc_names) or ("appdata/credentials.json" in arc_names)
    has_settings = (
        "config/palace_config.json" in arc_names
        or any(name.startswith("appdata/themes/") for name in arc_names)
    )
    has_memory = any(
        (name.startswith("appdata/") and name != "appdata/credentials.json" and not name.startswith("appdata/themes/"))
        or name.startswith("sandbox/")
        for name in arc_names
    )
    ver_info = _assess_backup_version_compatibility(manifest)
    return {
        "path": str(src_zip),
        "created_at": str(manifest.get("created_at") or ""),
        "format_version": manifest.get("format_version", BACKUP_FORMAT_VERSION),
        "file_count": len(arc_names),
        "files": files_meta,
        "included_memory": bool(manifest.get("included_memory", has_memory)),
        "included_settings": bool(manifest.get("included_settings", has_settings)),
        "has_memory": has_memory,
        "has_settings": has_settings,
        "has_credentials": has_creds,
        "password_protected": bool(manifest.get("password_protected") or ("vault/credentials.vault.enc" in arc_names)),
        "same_machine": manifest.get("machine_fingerprint") == _get_machine_fingerprint(),
        **ver_info,
    }


def restore_full_backup_zip(
    src_zip_path: Path,
    *,
    config_path: Path = CONFIG_PATH,
    appdata_root: Path | None = None,
    backup_password: str = "",
    restore_memory: bool = True,
    restore_settings: bool = True,
    restore_credentials: bool | None = None,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """Verify SHA-256 manifest checksums, unlock AES-256-GCM password-protected API keys (if present)
    and re-seal them into local Windows DPAPI, and atomically restore selected components.
    """
    def _emit_progress(done: int, total: int, stage: str) -> None:
        if callable(progress_cb):
            try:
                progress_cb(int(done), max(1, int(total)), str(stage))
            except Exception:
                pass

    eff_restore_creds = bool(restore_settings) if restore_credentials is None else bool(restore_credentials)
    src_zip = Path(src_zip_path)
    if not src_zip.exists():
        raise FileNotFoundError(f"Backup archive not found: {src_zip}")

    root = get_palace_appdata_root(appdata_root)
    root.mkdir(parents=True, exist_ok=True)
    _emit_progress(0, 100, f"Opening backup archive {src_zip.name}…")

    with tempfile.TemporaryDirectory() as tmp_dir_str:
        extract_dir = Path(tmp_dir_str)
        with zipfile.ZipFile(src_zip, "r") as zf:
            members = zf.infolist()
            for member in members:
                if ((member.external_attr >> 16) & 0o170000) == 0o120000:
                    raise ValueError(f"Unsafe symlink in backup archive: {member.filename}")
                if not member.filename:
                    continue
                _safe_resolve_under(extract_dir, member.filename, label="backup archive")
            _emit_progress(5, 100, f"Extracting {len(members)} archive item(s)…")
            zf.extractall(extract_dir)

        manifest_path = extract_dir / "manifest.json"
        if not manifest_path.exists():
            raise ValueError("Invalid backup archive: missing manifest.json.")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        ver_info = _assess_backup_version_compatibility(manifest)
        if ver_info.get("version_status") == "incompatible_format":
            raise ValueError(str(ver_info.get("version_note") or "Incompatible backup archive format version."))
        files_meta: dict[str, dict[str, Any]] = manifest.get("files", {})
        arc_names_set = set(files_meta.keys())
        has_creds_in_arc = ("vault/credentials.vault.enc" in arc_names_set) or ("appdata/credentials.json" in arc_names_set)
        is_keys_only_arc = (
            has_creds_in_arc
            and not bool(manifest.get("included_settings", True))
            and not bool(manifest.get("included_memory", True))
        )
        if restore_credentials is None:
            eff_restore_creds = True if is_keys_only_arc else bool(restore_settings)
        else:
            eff_restore_creds = bool(restore_credentials)
        total_files = max(1, len(files_meta))

        # 1. Verify SHA-256 integrity of every file BEFORE modifying live disk state
        for idx, (arc_rel, meta) in enumerate(files_meta.items(), start=1):
            fp = _safe_resolve_under(extract_dir, str(arc_rel), label="backup manifest")
            if not fp.exists():
                raise ValueError(f"Corrupt backup archive: missing file {arc_rel}")
            actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
            if actual_sha != meta.get("sha256"):
                raise ValueError(f"Checksum mismatch in backup archive for {arc_rel}")
            pct = 10 + int((idx / total_files) * 35)
            _emit_progress(pct, 100, f"Verifying SHA-256 checksums ({idx}/{total_files})…")

        # 2. If restoring credentials and a password-locked vault is present, verify password FIRST
        vault_rel = "vault/credentials.vault.enc"
        unlocked_vault: dict[str, Any] | None = None
        if eff_restore_creds and vault_rel in files_meta:
            _emit_progress(48, 100, "Unlocking encrypted API key vault…")
            vault_fp = _safe_resolve_under(extract_dir, vault_rel, label="backup vault")
            unlocked_vault = decrypt_vault_payload(vault_fp.read_bytes(), backup_password)

        same_machine = manifest.get("machine_fingerprint") == _get_machine_fingerprint()
        restored_count = 0
        restored_memory_files = 0
        restored_settings_files = 0
        restored_keys_count = 0
        restored_key_providers: list[str] = []
        skipped_credentials = False

        # 3. Restore files atomically
        _pre_restore_active_theme = ""
        try:
            _cfg_pre_p = Path(config_path)
            if _cfg_pre_p.is_file():
                _pre_cfg = json.loads(_cfg_pre_p.read_text(encoding="utf-8"))
                _pre_restore_active_theme = str(((_pre_cfg.get("ui") or {}).get("theme")) or "").strip()
        except Exception:
            _pre_restore_active_theme = ""

        for idx, arc_rel in enumerate(files_meta, start=1):
            if arc_rel == vault_rel:
                continue
            src_fp = _safe_resolve_under(extract_dir, str(arc_rel), label="backup manifest")
            is_cred_item = (arc_rel == "appdata/credentials.json")
            is_setting_item = (
                arc_rel == "config/palace_config.json"
                or arc_rel.startswith("appdata/themes/")
            )
            if is_cred_item and not eff_restore_creds:
                continue
            if is_setting_item and not restore_settings:
                continue
            if not is_cred_item and not is_setting_item and not restore_memory:
                continue

            if arc_rel == "config/palace_config.json":
                target = Path(config_path)
            elif arc_rel == "appdata/credentials.json":
                if not same_machine:
                    if unlocked_vault is None:
                        skipped_credentials = True
                    continue
                target = (root / "credentials.json") if appdata_root is not None else (get_appdata_root() / "credentials.json")
            elif arc_rel.startswith("appdata/themes/"):
                sub_rel = arc_rel[len("appdata/themes/") :]
                if appdata_root is not None:
                    themes_dir_dst = root / "themes"
                else:
                    from palace_theme import get_themes_dir as _get_fb_themes_dir_r
                    themes_dir_dst = _get_fb_themes_dir_r()
                target = _safe_resolve_under(themes_dir_dst, sub_rel, label="themes restore target")
            elif arc_rel.startswith("appdata/"):
                sub_rel = arc_rel[len("appdata/") :]
                target = _safe_resolve_under(root, sub_rel, label="appdata restore target")
            elif arc_rel.startswith("sandbox/"):
                sub_rel = arc_rel[len("sandbox/") :]
                target = _safe_resolve_under(get_experimental_data_root(config_path), sub_rel, label="sandbox restore target")
            else:
                continue

            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_target = target.with_suffix(target.suffix + ".restore_tmp")
            shutil.copy2(src_fp, tmp_target)
            os.replace(tmp_target, target)
            if arc_rel == "config/palace_config.json" and _pre_restore_active_theme:
                try:
                    _post_cfg = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(_post_cfg, dict):
                        _ui_sec = _post_cfg.setdefault("ui", {})
                        if isinstance(_ui_sec, dict):
                            _ui_sec["theme"] = _pre_restore_active_theme
                            _t_post = target.with_suffix(".theme_keep_tmp")
                            _t_post.write_text(json.dumps(_post_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                            os.replace(_t_post, target)
                except Exception:
                    pass
            if arc_rel == "appdata/memory.db":
                # A SQLite WAL/SHM pair belongs to the database file it was created with.
                # Leaving stale sidecars beside a freshly restored memory.db can replay old
                # WAL frames and corrupt the restored DB — fail loudly if locked.
                for sidecar_suffix in ("-wal", "-shm"):
                    sc_path = target.with_name(target.name + sidecar_suffix)
                    if sc_path.exists():
                        try:
                            sc_path.unlink()
                        except OSError as _sc_err:
                            raise RuntimeError(
                                f"Restore blocked: could not remove stale SQLite sidecar {sc_path.name} ({_sc_err}). "
                                "Close other Fairybread instances and retry restore."
                            ) from _sc_err
            restored_count += 1
            if is_setting_item:
                restored_settings_files += 1
            elif not is_cred_item:
                restored_memory_files += 1
            pct = 50 + int((idx / total_files) * 40)
            _emit_progress(pct, 100, f"Restoring files ({restored_count}/{total_files})…")

        # 4. Re-encrypt unlocked API keys into local machine's Windows DPAPI
        email_password_restored = False
        partial_warnings: list[str] = []
        sanitized_paths: list[str] = []

        if not same_machine and restore_settings and "config/palace_config.json" in files_meta:
            cfg_path = Path(config_path)
            if cfg_path.exists():
                tmp_cfg = cfg_path.with_suffix(cfg_path.suffix + ".restore_tmp")
                try:
                    cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
                    if not isinstance(cfg_data, dict):
                        raise ValueError("palace_config.json root must be a JSON object")

                    path_keys = {
                        "palace_data_dir",
                        "custom_data_dir",
                        "source_mirror_dir",
                        "source_mirror",
                        "avatar_image_path",
                        "avatar_mesh_path",
                    }
                    cleared_benchmark = False

                    def _clear_missing_drives(node: Any) -> None:
                        nonlocal cleared_benchmark
                        if isinstance(node, dict):
                            if "desktop_gpu_benchmark" in node:
                                del node["desktop_gpu_benchmark"]
                                cleared_benchmark = True
                            for key, value in list(node.items()):
                                if key in path_keys and isinstance(value, str) and value.strip():
                                    drive = Path(value.strip()).drive
                                    if drive and not os.path.exists(drive + os.sep):
                                        sanitized_paths.append(f"{key}: {value}")
                                        node[key] = ""
                                else:
                                    _clear_missing_drives(value)
                        elif isinstance(node, list):
                            for item in node:
                                _clear_missing_drives(item)

                    _clear_missing_drives(cfg_data)
                    if sanitized_paths or cleared_benchmark:
                        tmp_cfg.write_text(json.dumps(cfg_data, indent=2) + "\n", encoding="utf-8")
                        os.replace(tmp_cfg, cfg_path)
                    if sanitized_paths:
                        partial_warnings.append(
                            f"Removed {len(sanitized_paths)} desktop-only path(s) from restored settings because their drives do not exist on this PC."
                        )
                    if cleared_benchmark:
                        partial_warnings.append(
                            "Cleared cached desktop GPU benchmark data from restored settings."
                        )
                except Exception as exc:
                    try:
                        tmp_cfg.unlink(missing_ok=True)
                    except OSError:
                        pass
                    partial_warnings.append(f"Could not sanitize restored settings paths: {exc}")
        if unlocked_vault is not None:
            _emit_progress(92, 100, "Re-sealing API keys into local Windows DPAPI…")
            api_keys = unlocked_vault.get("api_keys", {})
            if isinstance(api_keys, dict) and api_keys:
                cred_dst = (root / "credentials.json") if appdata_root is not None else (get_appdata_root() / "credentials.json")
                cred_store = CredentialStore(path=cred_dst)
                for pname, plain_key in api_keys.items():
                    if plain_key:
                        cred_store.set_api_key(str(pname), str(plain_key))
                        restored_keys_count += 1
                        restored_key_providers.append(str(pname))
                restored_count += 1
            email_pw = str(unlocked_vault.get("email_password") or "").strip()
            if email_pw:
                cfg_path = Path(config_path)
                if not cfg_path.exists():
                    partial_warnings.append(
                        "Email password present in vault, but palace_config.json does not exist to receive it."
                    )
                else:
                    tmp_cfg = cfg_path.with_suffix(cfg_path.suffix + ".restore_tmp")
                    try:
                        cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
                        if not isinstance(cfg_data, dict):
                            raise ValueError("palace_config.json root must be a JSON object")
                        email_block = cfg_data.get("email_and_notifications")
                        if not isinstance(email_block, dict):
                            email_block = cfg_data.get("email_settings")
                        if isinstance(email_block, dict):
                            email_block["password_dpapi"] = dpapi_encrypt(email_pw)
                            tmp_cfg.write_text(json.dumps(cfg_data, indent=2) + "\n", encoding="utf-8")
                            os.replace(tmp_cfg, cfg_path)
                            email_password_restored = True
                        else:
                            partial_warnings.append(
                                "Email password present in vault, but no email configuration section was found in palace_config.json."
                            )
                    except Exception as exc:
                        try:
                            tmp_cfg.unlink(missing_ok=True)
                        except OSError:
                            pass
                        raise RuntimeError(
                            f"Partial restore: restored {restored_count} files and {restored_keys_count} API keys, "
                            f"but failed to restore email password to {cfg_path}: {exc}"
                        ) from exc

        if ver_info.get("version_status") in {"older_backup", "newer_backup"}:
            partial_warnings.insert(0, str(ver_info.get("version_note") or ""))

        _emit_progress(100, 100, f"Restore complete — {restored_count} item(s) restored.")
        return {
            "archive_name": src_zip.name,
            "restored_files": restored_count,
            "restored_memory_files": restored_memory_files,
            "restored_settings_files": restored_settings_files,
            "restored_keys_count": restored_keys_count,
            "restored_key_providers": restored_key_providers,
            "password_unlocked": unlocked_vault is not None,
            "same_machine": same_machine,
            "skipped_credentials": skipped_credentials,
            "email_password_restored": email_password_restored,
            "partial_restore": bool(partial_warnings),
            "warnings": partial_warnings,
            "sanitized_paths": sanitized_paths,
            "created_at": manifest.get("created_at", ""),
            **ver_info,
        }


def format_restore_report_text(summary: dict[str, Any]) -> str:
    """Build a clear, human-readable post-restore report for dialogs and status banners."""
    archive = str(summary.get("archive_name") or "Backup archive")
    created = str(summary.get("created_at") or "unknown date")
    bak_ver = str(summary.get("backup_version") or "unknown")
    cur_ver = str(summary.get("current_version") or "")
    ver_line = f"Version: Backup {bak_ver} → This PC v{cur_ver}" if cur_ver else f"Backup Version: {bak_ver}"
    lines = [
        f"Archive: {archive}",
        f"Backup Created: {created}",
        ver_line,
        f"Total Items Restored: {int(summary.get('restored_files') or 0)}",
        f"  • Memory, Chats & Files: {int(summary.get('restored_memory_files') or 0)}",
        f"  • Settings & Themes: {int(summary.get('restored_settings_files') or 0)}",
    ]
    keys_n = int(summary.get("restored_keys_count") or 0)
    provs = list(summary.get("restored_key_providers") or [])
    if keys_n > 0:
        prov_txt = f" ({', '.join(provs)})" if provs else ""
        lines.append(f"  • API Keys Unlocked & Re-Sealed (DPAPI): {keys_n}{prov_txt}")
    elif summary.get("skipped_credentials"):
        lines.append("  • API Keys: Skipped (same-PC DPAPI keys from another machine — re-enter keys or restore a password-locked Keys backup)")
    if summary.get("email_password_restored"):
        lines.append("  • Email Password: Restored & re-sealed (DPAPI)")
    warnings = list(summary.get("warnings") or [])
    if warnings:
        lines.append("")
        lines.append("Notes / Adjustments:")
        for w in warnings:
            lines.append(f"  • {w}")
    return "\n".join(lines)
