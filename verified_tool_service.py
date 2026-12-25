"""Persistent restricted capabilities for verified quarantined tools.

Trusted application code supplies the storage root, authentication key,
authorization callback, test vectors and assignment continuation callback.

Downloaded Python is never imported or executed.
"""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import tempfile
import threading

from quarantined_tool_builder import MAX_PACKAGE_BYTES
from quarantined_tool_isolation import (
    _integer,
    _prepare_cases,
    _prepare_function,
    _run_worker,
    _selected_function,
    validate_isolated_candidate,
)

SCHEMA_VERSION = 1
SCOPE = "restricted_integer_expression_v1"
MAX_RECORD_BYTES = 4 * 1024 * 1024
MAX_ASSIGNMENT_ID = 256
_DIGEST = re.compile(r"[0-9a-f]{64}")

class VerifiedToolError(ValueError):
    """A restricted capability failed integrity or lifecycle checks."""

class VerifiedToolPermissionError(PermissionError):
    """The trusted permission broker denied an operation."""

def _canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("ascii")

def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise VerifiedToolError("Duplicate persisted field.")
        result[key] = value
    return result

def _identifier(value):
    if type(value) is not str or not _DIGEST.fullmatch(value):
        raise VerifiedToolError("Invalid capability identity.")
    return value

def _assignment(value):
    if (
        type(value) is not str
        or not value.strip()
        or len(value) > MAX_ASSIGNMENT_ID
        or any(ord(character) < 32 for character in value)
    ):
        raise VerifiedToolError("Invalid assignment identity.")
    return value

class VerifiedToolService:
    """A deny-by-default store for restricted expression capabilities.

    The authorize callable receives (operation, candidate_id, assignment_id).
    It must explicitly return True. The authentication key must be obtained
    from trusted application storage, never from a downloaded package or
    the capability directory itself.

    Supported operations:
        register, inspect, execute, resume, revoke
    """

    def __init__(self, root, *, integrity_key, authorize):
        if type(integrity_key) is not bytes or len(integrity_key) < 32:
            raise VerifiedToolError("A trusted 256-bit key is required.")
        if not callable(authorize):
            raise VerifiedToolError("A permission broker is required.")

        root = Path(root)
        if root.is_symlink():
            raise VerifiedToolError("Symlink storage root rejected.")

        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not root.is_dir():
            raise VerifiedToolError("Invalid capability storage root.")

        self._root = root.resolve()
        self._key = integrity_key
        self._authorize = authorize
        self._lock = threading.RLock()

    def _allow(self, operation, candidate_id, assignment_id=None):
        if self._authorize(
            operation, candidate_id, assignment_id
        ) is not True:
            raise VerifiedToolPermissionError(
                "Restricted capability permission denied."
            )

    def _path(self, candidate_id):
        return self._root / (_identifier(candidate_id) + ".json")

    def _signature(self, record):
        return hmac.new(
            self._key,
            b"fairybread.verified-tool.v1\x00" + _canonical(record),
            hashlib.sha256,
        ).hexdigest()

    def _write(self, candidate_id, record):
        destination = self._path(candidate_id)

        envelope = {
            "record": record,
            "hmac_sha256": self._signature(record),
        }
        payload = _canonical(envelope)
        if len(payload) > MAX_RECORD_BYTES:
            raise VerifiedToolError("Capability record exceeds limit.")

        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                prefix=".verified-",
                dir=str(self._root),
                delete=False,
            ) as handle:
                temporary = Path(handle.name)
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())

            os.replace(str(temporary), str(destination))
            temporary = None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink()
                except FileNotFoundError:
                    pass

    def _read(self, candidate_id):
        path = self._path(candidate_id)
        if path.is_symlink():
            raise VerifiedToolError("Symlink capability rejected.")

        try:
            with path.open("rb") as handle:
                payload = handle.read(MAX_RECORD_BYTES + 1)

            if not payload or len(payload) > MAX_RECORD_BYTES:
                raise VerifiedToolError("Invalid capability record size.")

            envelope = json.loads(
                payload.decode("ascii"),
                object_pairs_hook=_unique_object,
            )

            if type(envelope) is not dict or set(envelope) != {
                "record", "hmac_sha256"
            }:
                raise VerifiedToolError("Invalid capability envelope.")

            record = envelope["record"]
            signature = envelope["hmac_sha256"]

            if (
                type(record) is not dict
                or type(signature) is not str
                or not _DIGEST.fullmatch(signature)
                or not hmac.compare_digest(
                    self._signature(record), signature
                )
            ):
                raise VerifiedToolError("Capability authentication failed.")

            if (
                type(record.get("schema_version")) is not int
                or record["schema_version"] != SCHEMA_VERSION
                or record.get("scope") != SCOPE
                or record.get("candidate_id") != candidate_id
                or record.get("native_python_execution") is not False
                or record.get("enabled") is not True
            ):
                raise VerifiedToolError("Invalid capability state.")

            return record
        except VerifiedToolError:
            raise
        except (
            OSError, ValueError, UnicodeError, TypeError,
            KeyError, RecursionError,
        ) as exc:
            raise VerifiedToolError(
                "Capability unavailable or corrupt."
            ) from exc

    @staticmethod
    def _raw(record):
        try:
            raw = base64.b64decode(
                record["package_base64"], validate=True
            )
            digest = _identifier(record["package_sha256"])

            if (
                not raw
                or len(raw) > MAX_PACKAGE_BYTES
                or not hmac.compare_digest(
                    hashlib.sha256(raw).hexdigest(), digest
                )
            ):
                raise VerifiedToolError("Package integrity mismatch.")
            return raw
        except VerifiedToolError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise VerifiedToolError(
                "Invalid persisted package."
            ) from exc

    @staticmethod
    def _validate(raw, record):
        report = validate_isolated_candidate(
            raw,
            record["package_sha256"],
            candidate_id=record["candidate_id"],
            expected_entry_point=record["entry_point"],
            expected_parameters=record["parameters"],
            test_cases=record["test_cases"],
        )

        if (
            report.get("runtime_validation") != "passed"
            or report.get("validation_scope") != SCOPE
            or report.get("native_python_execution") is not False
            or report.get("candidate_id") != record["candidate_id"]
            or report.get("package_sha256") != record["package_sha256"]
        ):
            raise VerifiedToolError("Restricted validation failed.")

        return report

    def register(
        self,
        raw,
        expected_sha256,
        *,
        candidate_id,
        expected_entry_point,
        expected_parameters,
        test_cases,
    ):
        """Register only after broker approval and fresh isolated tests."""
        candidate_id = _identifier(candidate_id)
        expected_sha256 = _identifier(expected_sha256)
        self._allow("register", candidate_id)

        if type(raw) is not bytes or not 1 <= len(raw) <= MAX_PACKAGE_BYTES:
            raise VerifiedToolError("Invalid package size.")

        contract = json.loads(_canonical({
            "entry_point": expected_entry_point,
            "parameters": expected_parameters,
            "test_cases": test_cases,
        }))

        record = {
            "schema_version": SCHEMA_VERSION,
            "scope": SCOPE,
            "candidate_id": candidate_id,
            "package_sha256": expected_sha256,
            "package_base64": base64.b64encode(raw).decode("ascii"),
            "entry_point": contract["entry_point"],
            "parameters": contract["parameters"],
            "test_cases": contract["test_cases"],
            "native_python_execution": False,
            "enabled": True,
        }

        self._validate(raw, record)

        with self._lock:
            self._allow("register", candidate_id)
            self._write(candidate_id, record)

        return {
            "candidate_id": candidate_id,
            "entry_point": record["entry_point"],
            "scope": SCOPE,
            "registered": True,
            "native_python_execution": False,
        }

    def describe(self, candidate_id):
        """Return an authorized on-demand contract, never package source."""
        candidate_id = _identifier(candidate_id)
        self._allow("inspect", candidate_id)

        with self._lock:
            record = self._read(candidate_id)
            self._raw(record)

        return {
            "candidate_id": candidate_id,
            "entry_point": record["entry_point"],
            "parameters": record["parameters"],
            "scope": SCOPE,
            "native_python_execution": False,
        }

    def list_verified_capabilities(self):
        """Return compact authenticated inventory for registry restoration.

        Enumeration does not grant execution permission. Every capability
        must still pass execution authorization and isolated validation
        when used. Downloaded metadata cannot supply registry descriptions
        or executable paths.
        """
        capabilities = []

        with self._lock:
            try:
                paths = sorted(
                    self._root.glob("*.json"),
                    key=lambda item: item.name,
                )
            except OSError:
                return []

            for path in paths:
                candidate_id = path.stem
                if not _DIGEST.fullmatch(candidate_id):
                    continue

                try:
                    if path.is_symlink() or not path.is_file():
                        continue

                    description = self.describe(candidate_id)
                    entry_point = description["entry_point"]

                    if (
                        type(entry_point) is not str
                        or not entry_point.isascii()
                        or not entry_point.isidentifier()
                        or entry_point.startswith("_")
                        or len(entry_point) > 128
                    ):
                        continue

                    capabilities.append({
                        "candidate_id": candidate_id,
                        "entry_point": entry_point,
                        "scope": SCOPE,
                        "native_python_execution": False,
                    })
                except (
                    VerifiedToolError,
                    PermissionError,
                    OSError,
                    KeyError,
                    TypeError,
                    ValueError,
                ):
                    # A single unavailable capability must not prevent
                    # restoration of unrelated authorized capabilities.
                    continue

        return capabilities

    @staticmethod
    def default_prompt_context():
        """No downloaded source or per-capability schemas by default."""
        return ""

    def execute(self, candidate_id, arguments, *, assignment_id=None):
        """Reauthenticate and evaluate exclusively in the existing worker."""
        candidate_id = _identifier(candidate_id)
        if assignment_id is not None:
            assignment_id = _assignment(assignment_id)

        self._allow("execute", candidate_id, assignment_id)

        if type(arguments) is not dict:
            raise VerifiedToolError("Expected a named argument dictionary.")

        with self._lock:
            record = self._read(candidate_id)
            raw = self._raw(record)

            # Recheck the original trusted vectors after reload and before
            # use. A cached validation flag is never treated as approval.
            self._validate(raw, record)

            function = _selected_function(
                raw,
                record["package_sha256"],
                candidate_id,
                record["entry_point"],
            )
            names, defaults, expression = _prepare_function(function)

            prepared, unused_expected = _prepare_cases(
                [{"arguments": dict(arguments), "expected": 0}],
                names,
                defaults,
            )

            self._allow("execute", candidate_id, assignment_id)
            results = _run_worker(expression, prepared)

            if type(results) is not list or len(results) != 1:
                raise VerifiedToolError("Unexpected execution result.")

            return _integer(results[0])

    def revoke(self, candidate_id):
        """Remove local availability; broker revocation remains authoritative."""
        candidate_id = _identifier(candidate_id)
        self._allow("revoke", candidate_id)

        with self._lock:
            path = self._path(candidate_id)
            try:
                path.unlink()
            except FileNotFoundError:
                return False
            return True

    def execute_and_resume(
        self,
        candidate_id,
        arguments,
        *,
        assignment_id,
        resume,
    ):
        """Deliver a successful result to a trusted assignment handler.

        The handler must verify ownership and atomically deduplicate the
        delivery_id against the originating assignment's durable state.
        """
        candidate_id = _identifier(candidate_id)
        assignment_id = _assignment(assignment_id)

        if not callable(resume):
            raise VerifiedToolError("Trusted continuation handler required.")

        self._allow("resume", candidate_id, assignment_id)

        if type(arguments) is not dict:
            raise VerifiedToolError("Expected named arguments.")

        arguments = dict(arguments)
        delivery_id = hmac.new(
            self._key,
            b"fairybread.resume.v1\x00" + _canonical({
                "assignment_id": assignment_id,
                "candidate_id": candidate_id,
                "arguments": arguments,
            }),
            hashlib.sha256,
        ).hexdigest()

        value = self.execute(
            candidate_id,
            arguments,
            assignment_id=assignment_id,
        )

        event = {
            "delivery_id": delivery_id,
            "assignment_id": assignment_id,
            "candidate_id": candidate_id,
            "scope": SCOPE,
            "result": value,
        }

        self._allow("resume", candidate_id, assignment_id)

        if resume(dict(event)) is not True:
            raise VerifiedToolError(
                "Assignment continuation was not acknowledged."
            )

        return event

    def register_execute_and_resume(
        self,
        raw,
        expected_sha256,
        *,
        candidate_id,
        expected_entry_point,
        expected_parameters,
        test_cases,
        arguments,
        assignment_id,
        resume,
    ):
        """Trusted orchestration entry point for Sections 7A through 7C."""
        assignment_id = _assignment(assignment_id)
        candidate_id = _identifier(candidate_id)

        if not callable(resume):
            raise VerifiedToolError("Trusted continuation handler required.")

        self._allow("resume", candidate_id, assignment_id)
        self._allow("execute", candidate_id, assignment_id)

        self.register(
            raw,
            expected_sha256,
            candidate_id=candidate_id,
            expected_entry_point=expected_entry_point,
            expected_parameters=expected_parameters,
            test_cases=test_cases,
        )

        return self.execute_and_resume(
            candidate_id,
            arguments,
            assignment_id=assignment_id,
            resume=resume,
        )