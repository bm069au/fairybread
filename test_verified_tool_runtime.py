"""Offline regression coverage for the verified tool runtime."""

import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from quarantined_tool_builder import construct_candidates
from verified_tool_runtime import VerifiedToolRuntime
from verified_tool_service import (
    VerifiedToolError,
    VerifiedToolPermissionError,
)

class VerifiedToolRuntimeTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)

        self.root = Path(temporary.name) / "verified_tools"
        self.key_path = self.root / "verified_tool_hmac.key"
        self.records = self.root / "records"
        self.calls = []
        self.denied = set()
        self.assignment_id = "trusted-job-42"

        def authorize(operation, candidate_id, assignment_id):
            self.calls.append(
                (operation, candidate_id, assignment_id)
            )

            if operation in self.denied:
                return False

            if operation == "execute":
                return assignment_id == self.assignment_id

            return operation in {"register", "inspect"}

        self.authorize = authorize

        source = "def increment(x):\n    return x + 1\n"

        self.raw = json.dumps({
            "security_review": "pending",
            "sources": [{
                "source_base64": base64.b64encode(
                    source.encode("utf-8")
                ).decode("ascii"),
            }],
        }, sort_keys=True).encode("utf-8")

        self.digest = hashlib.sha256(self.raw).hexdigest()
        report = construct_candidates(self.raw, self.digest)

        self.candidate_id = report["candidates"][0]["candidate_id"]

        self.contract = {
            "candidate_id": self.candidate_id,
            "expected_entry_point": "increment",
            "expected_parameters": [{
                "name": "x",
                "required": True,
                "keyword_only": False,
            }],
            "test_cases": [
                {"arguments": {"x": 0}, "expected": 1},
                {"arguments": {"x": 9}, "expected": 10},
            ],
        }

    def reopen(self):
        return VerifiedToolRuntime(
            self.root,
            authorize=self.authorize,
        )

    def register(self, runtime):
        return runtime.register_capability(
            self.raw,
            self.digest,
            **self.contract,
        )

    def run_increment(self, runtime, value=41):
        return runtime.run_capability(
            self.candidate_id,
            {"x": value},
            trusted_assignment_id=self.assignment_id,
        )

    def record_path(self):
        return self.records / (self.candidate_id + ".json")

    def read_envelope(self):
        return json.loads(
            self.record_path().read_text(encoding="ascii")
        )

    def write_envelope(self, envelope):
        self.record_path().write_text(
            json.dumps(envelope, sort_keys=True),
            encoding="ascii",
        )

    def resign(self, envelope):
        canonical = json.dumps(
            envelope["record"],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        ).encode("ascii")

        envelope["hmac_sha256"] = hmac.new(
            self.key_path.read_bytes(),
            b"fairybread.verified-tool.v1\x00" + canonical,
            hashlib.sha256,
        ).hexdigest()

        self.write_envelope(envelope)

    def test_initial_creation_generates_exactly_32_random_bytes(self):
        generated = bytes(range(32))

        with patch(
            "verified_tool_runtime.secrets.token_bytes",
            return_value=generated,
        ) as random_bytes:
            runtime = self.reopen()

        random_bytes.assert_called_once_with(32)

        self.assertTrue(self.key_path.is_file())
        self.assertEqual(self.key_path.read_bytes(), generated)
        self.assertEqual(self.key_path.stat().st_size, 32)
        self.assertTrue(self.records.is_dir())
        self.assertEqual(runtime.list_capabilities(), [])
        self.assertFalse(
            (self.records / "verified_tool_hmac.key").exists()
        )
        self.assertEqual(
            list(self.root.glob(".verified-key-*")),
            [],
        )

    def test_default_storage_root(self):
        data_root = self.root.parent / "application-data"

        with patch(
            "verified_tool_runtime.get_palace_data_root",
            return_value=data_root,
        ) as resolver:
            runtime = VerifiedToolRuntime(
                authorize=self.authorize,
            )

        resolver.assert_called_once_with()

        expected = data_root / "verified_tools"

        self.assertTrue(
            (expected / "verified_tool_hmac.key").is_file()
        )
        self.assertTrue((expected / "records").is_dir())
        self.assertEqual(runtime.list_capabilities(), [])

    @unittest.skipIf(os.name == "nt", "POSIX permission check")
    def test_owner_only_key_and_directory_permissions(self):
        self.reopen()

        self.assertEqual(
            stat.S_IMODE(self.key_path.stat().st_mode),
            0o600,
        )
        self.assertEqual(
            stat.S_IMODE(self.root.stat().st_mode),
            0o700,
        )
        self.assertEqual(
            stat.S_IMODE(self.records.stat().st_mode),
            0o700,
        )
        self.assertEqual(
            self.key_path.stat().st_uid,
            os.getuid(),
        )

    @unittest.skipIf(os.name == "nt", "POSIX permission check")
    def test_existing_insecure_key_permissions_are_rejected(self):
        self.reopen()
        self.key_path.chmod(0o644)

        with self.assertRaises(VerifiedToolError):
            self.reopen()

    def test_windows_acl_command_restricts_access_to_current_sid(self):
        from verified_tool_runtime import _restrict_windows_file

        sid = "S-1-5-21-100-200-300-1001"

        with patch(
            "verified_tool_runtime._windows_user_sid",
            return_value=sid,
        ), patch(
            "verified_tool_runtime._windows_program",
            return_value="icacls.exe",
        ), patch(
            "verified_tool_runtime.subprocess.run"
        ) as command:
            _restrict_windows_file(self.key_path)

        self.assertEqual(command.call_count, 2)

        reset = command.call_args_list[0]
        restrict = command.call_args_list[1]

        self.assertEqual(
            reset.args[0],
            ["icacls.exe", str(self.key_path), "/reset"],
        )
        self.assertEqual(
            restrict.args[0],
            [
                "icacls.exe",
                str(self.key_path),
                "/inheritance:r",
                "/grant:r",
                "*" + sid + ":(F)",
            ],
        )
        self.assertIs(restrict.kwargs["check"], True)
        self.assertNotIn("shell", restrict.kwargs)

    @unittest.skipUnless(os.name == "nt", "Windows ACL check")
    def test_windows_acl_failure_prevents_key_publication(self):
        failure = subprocess.CalledProcessError(1, "icacls.exe")

        with patch(
            "verified_tool_runtime._restrict_windows_file",
            side_effect=failure,
        ), patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        generated.assert_not_called()
        self.assertFalse(self.key_path.exists())
        self.assertEqual(
            list(self.root.glob(".verified-key-*")),
            [],
        )

    def test_restart_reuses_existing_key_without_generation(self):
        self.reopen()
        original = self.key_path.read_bytes()

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            self.reopen()
            self.reopen()

        generated.assert_not_called()
        self.assertEqual(self.key_path.read_bytes(), original)

    def test_failed_write_does_not_publish_partial_key(self):
        with patch(
            "verified_tool_runtime.os.fsync",
            side_effect=OSError("simulated write failure"),
        ):
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        self.assertFalse(self.key_path.exists())
        self.assertEqual(
            list(self.root.glob(".verified-key-*")),
            [],
        )

    def test_invalid_generated_key_is_not_published(self):
        with patch(
            "verified_tool_runtime.secrets.token_bytes",
            return_value=b"short",
        ):
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        self.assertFalse(self.key_path.exists())

    def test_missing_key_with_existing_record_fails_closed(self):
        runtime = self.reopen()
        self.register(runtime)

        original_record = self.record_path().read_bytes()
        self.key_path.unlink()

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        generated.assert_not_called()
        self.assertFalse(self.key_path.exists())
        self.assertEqual(
            self.record_path().read_bytes(),
            original_record,
        )

    def test_corrupt_key_with_existing_record_fails_closed(self):
        runtime = self.reopen()
        self.register(runtime)

        original_record = self.record_path().read_bytes()

        for malformed in (
            b"",
            b"short",
            b"A" * 31,
            b"B" * 33,
            b"C" * 64,
        ):
            with self.subTest(length=len(malformed)):
                self.key_path.write_bytes(malformed)

                with patch(
                    "verified_tool_runtime.secrets.token_bytes"
                ) as generated:
                    with self.assertRaises(VerifiedToolError):
                        self.reopen()

                generated.assert_not_called()
                self.assertEqual(
                    self.key_path.read_bytes(),
                    malformed,
                )
                self.assertEqual(
                    self.record_path().read_bytes(),
                    original_record,
                )

    def test_corrupt_key_without_records_is_not_silently_replaced(self):
        self.root.mkdir(parents=True)
        self.key_path.write_bytes(b"corrupt")
        self.key_path.chmod(0o600)

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        generated.assert_not_called()
        self.assertEqual(
            self.key_path.read_bytes(),
            b"corrupt",
        )

    def test_missing_key_with_unreadable_record_fails_closed(self):
        self.records.mkdir(parents=True)
        self.record_path().write_bytes(b"{broken")

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        generated.assert_not_called()
        self.assertFalse(self.key_path.exists())

    def test_missing_key_with_direct_root_record_fails_closed(self):
        self.root.mkdir(parents=True)

        legacy_record = self.root / (self.candidate_id + ".json")
        legacy_record.write_bytes(b"{broken")

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            with self.assertRaises(VerifiedToolError):
                self.reopen()

        generated.assert_not_called()
        self.assertFalse(self.key_path.exists())
        self.assertEqual(legacy_record.read_bytes(), b"{broken")

    def test_live_runtime_rejects_removed_key(self):
        runtime = self.reopen()
        self.register(runtime)
        self.key_path.unlink()

        with self.assertRaises(VerifiedToolError):
            self.run_increment(runtime)

        with self.assertRaises(VerifiedToolError):
            runtime.list_capabilities()

        with self.assertRaises(VerifiedToolError):
            runtime.inspect_capability(self.candidate_id)

        with self.assertRaises(VerifiedToolError):
            self.register(runtime)

        self.assertFalse(self.key_path.exists())

    def test_live_runtime_rejects_replaced_key(self):
        runtime = self.reopen()
        self.register(runtime)

        original = self.key_path.read_bytes()
        changed = bytes(value ^ 255 for value in original)
        self.key_path.write_bytes(changed)

        with self.assertRaises(VerifiedToolError):
            self.run_increment(runtime)

        self.assertEqual(self.key_path.read_bytes(), changed)

    def test_wrong_length_valid_key_after_restart_rejects_records(self):
        runtime = self.reopen()
        self.register(runtime)

        original = self.key_path.read_bytes()
        changed = bytes(value ^ 255 for value in original)
        self.key_path.write_bytes(changed)

        with patch(
            "verified_tool_runtime.secrets.token_bytes"
        ) as generated:
            reopened = self.reopen()

            with self.assertRaises(VerifiedToolError):
                self.run_increment(reopened)

            with self.assertRaises(VerifiedToolError):
                reopened.inspect_capability(self.candidate_id)

        generated.assert_not_called()
        self.assertEqual(self.key_path.read_bytes(), changed)

    def test_signing_key_symlink_rejected(self):
        self.root.mkdir(parents=True)
        outside = self.root.parent / "outside.key"
        outside.write_bytes(b"A" * 32)
        outside.chmod(0o600)

        try:
            self.key_path.symlink_to(outside)
        except (NotImplementedError, OSError):
            self.skipTest("Symlink creation unavailable")

        with self.assertRaises(VerifiedToolError):
            self.reopen()

        self.assertEqual(outside.read_bytes(), b"A" * 32)

    def test_hard_linked_signing_key_rejected(self):
        self.reopen()
        alias = self.root.parent / "duplicate.key"

        try:
            os.link(self.key_path, alias)
        except (NotImplementedError, OSError):
            self.skipTest("Hard links unavailable")

        with self.assertRaises(VerifiedToolError):
            self.reopen()

    def test_registration_reload_and_authorized_run(self):
        runtime = self.reopen()
        registered = self.register(runtime)

        self.assertIs(registered["registered"], True)
        self.assertEqual(
            registered["candidate_id"],
            self.candidate_id,
        )
        self.assertIs(
            registered["native_python_execution"],
            False,
        )

        original_key = self.key_path.read_bytes()

        reopened = self.reopen()
        self.calls.clear()

        result = self.run_increment(reopened)

        self.assertEqual(result, 42)
        self.assertEqual(self.key_path.read_bytes(), original_key)

        execution_checks = [
            call for call in self.calls if call[0] == "execute"
        ]

        self.assertEqual(
            execution_checks,
            [
                ("execute", self.candidate_id, self.assignment_id),
                ("execute", self.candidate_id, self.assignment_id),
            ],
        )

    def test_authenticated_listing_and_inspection(self):
        runtime = self.reopen()
        self.register(runtime)

        reopened = self.reopen()
        inventory = reopened.list_capabilities()

        self.assertEqual(len(inventory), 1)
        self.assertEqual(
            inventory[0]["candidate_id"],
            self.candidate_id,
        )
        self.assertEqual(
            inventory[0]["entry_point"],
            "increment",
        )
        self.assertIs(
            inventory[0]["native_python_execution"],
            False,
        )

        description = reopened.inspect_capability(
            self.candidate_id
        )

        self.assertEqual(
            description["parameters"],
            self.contract["expected_parameters"],
        )

        for field in (
            "package_base64",
            "hmac_sha256",
            "test_cases",
            "integrity_key",
        ):
            self.assertNotIn(field, description)
            self.assertNotIn(field, inventory[0])

    def test_default_broker_denies_registration(self):
        runtime = VerifiedToolRuntime(self.root)

        with self.assertRaises(VerifiedToolPermissionError):
            self.register(runtime)

        self.assertFalse(self.record_path().exists())

    def test_default_broker_denies_existing_capability(self):
        self.register(self.reopen())
        runtime = VerifiedToolRuntime(self.root)

        with self.assertRaises(VerifiedToolPermissionError):
            self.run_increment(runtime)

        with self.assertRaises(VerifiedToolPermissionError):
            runtime.inspect_capability(self.candidate_id)

        self.assertEqual(runtime.list_capabilities(), [])

    def test_invalid_broker_rejected(self):
        with self.assertRaises(VerifiedToolError):
            VerifiedToolRuntime(
                self.root,
                authorize="not-a-broker",
            )

    def test_registration_requires_explicit_approval(self):
        runtime = self.reopen()
        self.denied.add("register")

        with self.assertRaises(VerifiedToolPermissionError):
            self.register(runtime)

        self.assertFalse(self.record_path().exists())

    def test_inspection_requires_explicit_approval(self):
        runtime = self.reopen()
        self.register(runtime)
        self.denied.add("inspect")

        with self.assertRaises(VerifiedToolPermissionError):
            runtime.inspect_capability(self.candidate_id)

        self.assertEqual(runtime.list_capabilities(), [])

    def test_missing_assignment_rejected_before_worker(self):
        runtime = self.reopen()
        self.register(runtime)
        self.calls.clear()

        with patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolPermissionError):
                runtime.run_capability(
                    self.candidate_id,
                    {"x": 41},
                )

        worker.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_invalid_assignments_rejected_before_authorization(self):
        runtime = self.reopen()
        self.register(runtime)
        self.calls.clear()

        for identity in (
            None,
            "",
            " ",
            "\t",
            "job\n42",
            "job\x0042",
            "x" * 257,
            42,
            True,
            {},
            [],
        ):
            with self.subTest(identity=identity):
                with self.assertRaises(VerifiedToolPermissionError):
                    runtime.run_capability(
                        self.candidate_id,
                        {"x": 41},
                        trusted_assignment_id=identity,
                    )

        self.assertEqual(self.calls, [])

    def test_assignment_inside_arguments_does_not_grant_permission(self):
        runtime = self.reopen()
        self.register(runtime)

        with self.assertRaises(VerifiedToolPermissionError):
            runtime.run_capability(
                self.candidate_id,
                {
                    "x": 41,
                    "trusted_assignment_id": self.assignment_id,
                },
            )

    def test_unauthorized_assignment_rejected_before_validation(self):
        runtime = self.reopen()
        self.register(runtime)
        self.calls.clear()

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation, patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolPermissionError):
                runtime.run_capability(
                    self.candidate_id,
                    {"x": 41},
                    trusted_assignment_id="wrong-job",
                )

        validation.assert_not_called()
        worker.assert_not_called()

        self.assertEqual(
            self.calls,
            [("execute", self.candidate_id, "wrong-job")],
        )

    def test_execution_revocation_after_reload(self):
        self.register(self.reopen())
        self.denied.add("execute")
        reopened = self.reopen()

        with self.assertRaises(VerifiedToolPermissionError):
            self.run_increment(reopened)

    def test_execution_permission_rechecked_before_worker(self):
        self.register(self.reopen())
        checks = []

        def changing_policy(operation, candidate_id, assignment_id):
            if operation != "execute":
                return True

            checks.append((candidate_id, assignment_id))
            return len(checks) == 1

        runtime = VerifiedToolRuntime(
            self.root,
            authorize=changing_policy,
        )

        with patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolPermissionError):
                self.run_increment(runtime)

        worker.assert_not_called()

        self.assertEqual(
            checks,
            [
                (self.candidate_id, self.assignment_id),
                (self.candidate_id, self.assignment_id),
            ],
        )

    def test_truthy_non_boolean_approval_rejected(self):
        self.register(self.reopen())

        for response in (1, "approved", [True], None):
            with self.subTest(response=response):
                runtime = VerifiedToolRuntime(
                    self.root,
                    authorize=Mock(return_value=response),
                )

                with self.assertRaises(VerifiedToolPermissionError):
                    self.run_increment(runtime)

    def test_broker_exception_fails_closed(self):
        self.register(self.reopen())

        runtime = VerifiedToolRuntime(
            self.root,
            authorize=Mock(
                side_effect=RuntimeError("broker unavailable")
            ),
        )

        with patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolPermissionError):
                self.run_increment(runtime)

        worker.assert_not_called()

    def test_tampered_manifest_rejected_before_validation(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["entry_point"] = "changed"
        self.write_envelope(envelope)

        reopened = self.reopen()

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation, patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolError):
                self.run_increment(reopened)

        validation.assert_not_called()
        worker.assert_not_called()

        with self.assertRaises(VerifiedToolError):
            reopened.inspect_capability(self.candidate_id)

        self.assertEqual(reopened.list_capabilities(), [])

    def test_tampered_artifact_rejected_before_validation(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["package_base64"] = "YWJj"
        self.write_envelope(envelope)

        reopened = self.reopen()

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation, patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolError):
                self.run_increment(reopened)

        validation.assert_not_called()
        worker.assert_not_called()

    def test_authenticated_artifact_with_wrong_digest_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["package_base64"] = "YWJj"
        self.resign(envelope)

        reopened = self.reopen()

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation, patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolError):
                self.run_increment(reopened)

        validation.assert_not_called()
        worker.assert_not_called()

        with self.assertRaises(VerifiedToolError):
            reopened.inspect_capability(self.candidate_id)

    def test_tampered_signature_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["hmac_sha256"] = "0" * 64
        self.write_envelope(envelope)

        with self.assertRaises(VerifiedToolError):
            self.run_increment(self.reopen())

    def test_tampered_test_vectors_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["test_cases"][0]["expected"] = 999
        self.write_envelope(envelope)

        with self.assertRaises(VerifiedToolError):
            self.run_increment(self.reopen())

    def test_authenticated_disabled_capability_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["enabled"] = False
        self.resign(envelope)

        reopened = self.reopen()

        with patch(
            "verified_tool_service._run_worker"
        ) as worker:
            with self.assertRaises(VerifiedToolError):
                self.run_increment(reopened)

        worker.assert_not_called()
        self.assertEqual(reopened.list_capabilities(), [])

    def test_authenticated_unsafe_execution_state_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["native_python_execution"] = True
        self.resign(envelope)

        with self.assertRaises(VerifiedToolError):
            self.run_increment(self.reopen())

    def test_authenticated_identity_mismatch_rejected(self):
        self.register(self.reopen())

        envelope = self.read_envelope()
        envelope["record"]["candidate_id"] = "0" * 64
        self.resign(envelope)

        with self.assertRaises(VerifiedToolError):
            self.run_increment(self.reopen())

    def test_missing_record_cannot_execute(self):
        runtime = self.reopen()

        with self.assertRaises(VerifiedToolError):
            self.run_increment(runtime)

    def test_corrupt_record_cannot_execute(self):
        runtime = self.reopen()
        self.register(runtime)

        self.record_path().write_bytes(b"{broken")

        with self.assertRaises(VerifiedToolError):
            self.run_increment(runtime)

        self.assertEqual(runtime.list_capabilities(), [])

if __name__ == "__main__":
    unittest.main()