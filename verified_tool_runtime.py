"""Trusted application runtime for restricted verified capabilities."""

import csv
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile

from palace_config import get_palace_data_root
from verified_tool_service import (
    MAX_ASSIGNMENT_ID,
    VerifiedToolError,
    VerifiedToolPermissionError,
    VerifiedToolService,
)

_KEY_NAME = "verified_tool_hmac.key"
_KEY_BYTES = 32
_RECORD_DIRECTORY = "records"
_WINDOWS_SID = re.compile(r"S-1-(?:[0-9]+-)+[0-9]+", re.ASCII)

def _prepare_directory(path):
    if path.is_symlink():
        raise VerifiedToolError("Symlink storage directory rejected.")

    path.mkdir(mode=0o700, parents=True, exist_ok=True)

    if path.is_symlink() or not path.is_dir():
        raise VerifiedToolError("Invalid verified tool storage directory.")

    info = path.lstat()

    if getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    ):
        raise VerifiedToolError("Storage reparse point rejected.")

    if os.name != "nt":
        if info.st_uid != os.getuid():
            raise VerifiedToolError("Storage directory owner mismatch.")

        if stat.S_IMODE(info.st_mode) != 0o700:
            os.chmod(path, 0o700)

        if stat.S_IMODE(path.stat().st_mode) != 0o700:
            raise VerifiedToolError("Storage permissions are not private.")

    return path.resolve(strict=True)

def _windows_program(name):
    system_root = os.environ.get("SystemRoot")

    if not system_root:
        raise VerifiedToolError("Windows system directory unavailable.")

    directory = Path(system_root)

    if not directory.is_absolute():
        raise VerifiedToolError("Invalid Windows system directory.")

    program = directory / "System32" / name

    if not program.is_file():
        raise VerifiedToolError("Required Windows security utility missing.")

    return str(program)

def _windows_user_sid():
    result = subprocess.run(
        [
            _windows_program("whoami.exe"),
            "/user",
            "/fo",
            "csv",
            "/nh",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        errors="replace",
        check=True,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

    rows = list(csv.reader(result.stdout.splitlines()))

    if len(rows) != 1 or len(rows[0]) != 2:
        raise VerifiedToolError("Unable to establish Windows user identity.")

    sid = rows[0][1].strip()

    if not _WINDOWS_SID.fullmatch(sid):
        raise VerifiedToolError("Invalid Windows user identity.")

    return sid

def _restrict_windows_file(path):
    sid = _windows_user_sid()
    utility = _windows_program("icacls.exe")

    options = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "check": True,
        "timeout": 15,
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }

    subprocess.run(
        [utility, str(path), "/reset"],
        **options,
    )

    subprocess.run(
        [
            utility,
            str(path),
            "/inheritance:r",
            "/grant:r",
            "*" + sid + ":(F)",
        ],
        **options,
    )

def _check_key_file(path):
    info = path.lstat()

    if not stat.S_ISREG(info.st_mode):
        raise VerifiedToolError("Signing key must be a regular file.")

    if getattr(info, "st_file_attributes", 0) & getattr(
        stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400
    ):
        raise VerifiedToolError("Signing key reparse point rejected.")

    if info.st_nlink != 1:
        raise VerifiedToolError("Unexpected signing key link count.")

    if os.name != "nt":
        if info.st_uid != os.getuid():
            raise VerifiedToolError("Signing key owner mismatch.")

        if stat.S_IMODE(info.st_mode) != 0o600:
            raise VerifiedToolError("Signing key permissions are not private.")

    return info

def _read_key(path):
    before = _check_key_file(path)

    if before.st_size != _KEY_BYTES:
        raise VerifiedToolError("Malformed verified tool signing key.")

    flags = os.O_RDONLY
    flags |= getattr(os, "O_BINARY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0)

    descriptor = os.open(path, flags)

    with os.fdopen(descriptor, "rb") as handle:
        opened = os.fstat(handle.fileno())

        if not os.path.samestat(before, opened):
            raise VerifiedToolError("Signing key changed while opening.")

        if not stat.S_ISREG(opened.st_mode):
            raise VerifiedToolError("Invalid signing key file.")

        key = handle.read(_KEY_BYTES + 1)

    after = _check_key_file(path)

    if not os.path.samestat(before, after):
        raise VerifiedToolError("Signing key changed while reading.")

    if len(key) != _KEY_BYTES:
        raise VerifiedToolError("Malformed verified tool signing key.")

    return key

def _has_records(root, records):
    for directory in (root, records):
        with os.scandir(directory) as entries:
            for entry in entries:
                if entry.name.lower().endswith(".json"):
                    return True

    return False

def _publish_key(root, records, destination):
    temporary = None

    try:
        descriptor, name = tempfile.mkstemp(
            prefix=".verified-key-",
            dir=str(root),
        )
        temporary = Path(name)

        with os.fdopen(descriptor, "wb") as handle:
            os.chmod(temporary, 0o600)

            if os.name == "nt":
                _restrict_windows_file(temporary)

            key = secrets.token_bytes(_KEY_BYTES)

            if type(key) is not bytes or len(key) != _KEY_BYTES:
                raise VerifiedToolError("Signing key generation failed.")

            if handle.write(key) != _KEY_BYTES:
                raise VerifiedToolError("Incomplete signing key write.")

            handle.flush()
            os.fsync(handle.fileno())

        if _has_records(root, records):
            raise VerifiedToolError(
                "Existing verified records require their original signing key."
            )

        try:
            if os.name == "nt":
                os.rename(temporary, destination)
                temporary = None
            else:
                os.link(temporary, destination)
                temporary.unlink()
                temporary = None
        except FileExistsError:
            pass

        if os.name != "nt":
            directory_fd = os.open(
                root,
                os.O_RDONLY | getattr(os, "O_DIRECTORY", 0),
            )
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)

    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except FileNotFoundError:
                pass

    return _read_key(destination)

def _load_or_create_key(root, records):
    destination = root / _KEY_NAME

    try:
        destination.lstat()
    except FileNotFoundError:
        if _has_records(root, records):
            raise VerifiedToolError(
                "Verified records exist but their signing key is missing."
            )

        return _publish_key(root, records, destination)

    return _read_key(destination)

def _deny(operation, candidate_id, assignment_id):
    return False

def _trusted_assignment(value):
    if (
        type(value) is not str
        or not value.strip()
        or len(value) > MAX_ASSIGNMENT_ID
        or any(ord(character) < 32 for character in value)
    ):
        raise VerifiedToolPermissionError(
            "A valid trusted assignment identity is required."
        )

    return value

class VerifiedToolRuntime:
    """Application-owned storage and authorization for verified tools.

    The trusted broker receives operation, candidate identity and assignment
    identity. Only an explicit boolean approval permits an operation.

    Signing material is stored separately from authenticated capability
    records. A missing or corrupt existing key is never repaired implicitly.
    """

    def __init__(self, root=None, *, authorize=None):
        if authorize is not None and not callable(authorize):
            raise VerifiedToolError("Invalid permission broker.")

        self._authorize = authorize if authorize is not None else _deny

        try:
            if root is None:
                root = get_palace_data_root() / "verified_tools"

            self._root = _prepare_directory(Path(root))
            self._records = _prepare_directory(
                self._root / _RECORD_DIRECTORY
            )

            self._key = _load_or_create_key(
                self._root,
                self._records,
            )

        except VerifiedToolError:
            raise
        except (OSError, subprocess.SubprocessError, csv.Error) as exc:
            raise VerifiedToolError(
                "Unable to establish private verified tool storage."
            ) from exc

        self._service = VerifiedToolService(
            self._records,
            integrity_key=self._key,
            authorize=self._permission,
        )

    def _permission(self, operation, candidate_id, assignment_id=None):
        if operation == "execute":
            _trusted_assignment(assignment_id)

        try:
            approved = self._authorize(
                operation,
                candidate_id,
                assignment_id,
            )
        except Exception as exc:
            raise VerifiedToolPermissionError(
                "Verified tool authorization failed."
            ) from exc

        return approved is True

    def _require_live_key(self):
        try:
            current = _read_key(self._root / _KEY_NAME)
        except VerifiedToolError:
            raise
        except OSError as exc:
            raise VerifiedToolError(
                "Verified tool signing key unavailable."
            ) from exc

        if not secrets.compare_digest(current, self._key):
            raise VerifiedToolError(
                "Verified tool signing key changed."
            )

    def list_capabilities(self):
        """Return authenticated inventory visible to the current broker."""
        self._require_live_key()
        return self._service.list_verified_capabilities()

    def inspect_capability(self, candidate_id):
        """Return an authorized contract without downloaded package data."""
        self._require_live_key()
        return self._service.describe(candidate_id)

    def register_capability(
        self,
        raw,
        expected_sha256,
        *,
        candidate_id,
        expected_entry_point,
        expected_parameters,
        test_cases,
    ):
        """Register after explicit approval and isolated validation."""
        self._require_live_key()

        return self._service.register(
            raw,
            expected_sha256,
            candidate_id=candidate_id,
            expected_entry_point=expected_entry_point,
            expected_parameters=expected_parameters,
            test_cases=test_cases,
        )

    def run_capability(
        self,
        candidate_id,
        arguments,
        *,
        trusted_assignment_id=None,
    ):
        """Run only for an explicitly authorized trusted assignment."""
        assignment_id = _trusted_assignment(trusted_assignment_id)

        self._require_live_key()

        return self._service.execute(
            candidate_id,
            arguments,
            assignment_id=assignment_id,
        )