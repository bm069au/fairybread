"""Offline regression coverage for restricted verified capabilities."""

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from quarantined_tool_builder import (
    ToolConstructionError,
    construct_candidates,
)
from verified_tool_service import (
    VerifiedToolError,
    VerifiedToolPermissionError,
    VerifiedToolService,
)


class VerifiedToolServiceTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = b"K" * 32
        self.denied = set()
        self.calls = []

        def authorize(operation, candidate_id, assignment_id):
            self.calls.append(
                (operation, candidate_id, assignment_id)
            )
            return operation not in self.denied

        self.authorize = authorize
        self.service = self.reopen()
        self.prepare("def increment(x):\n    return x + 1\n")

    def reopen(self):
        return VerifiedToolService(
            self.root,
            integrity_key=self.key,
            authorize=self.authorize,
        )

    def prepare(self, source):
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

    def register(self):
        return self.service.register(
            self.raw,
            self.digest,
            **self.contract,
        )

    def record_path(self):
        return self.root / (self.candidate_id + ".json")

    def test_registration_and_restricted_execution(self):
        result = self.register()
        self.assertTrue(result["registered"])
        self.assertFalse(result["native_python_execution"])
        self.assertEqual(
            result["scope"],
            "restricted_integer_expression_v1",
        )
        self.assertEqual(
            self.service.execute(self.candidate_id, {"x": 41}),
            42,
        )

    def test_resume_delivery_id_is_stable_across_reopened_services(self):
        self.register()
        deliveries = []

        def acknowledge(event):
            deliveries.append(dict(event))
            return True

        requested = {"x": 41}
        first = self.reopen().execute_and_resume(
            self.candidate_id,
            requested,
            assignment_id="job-a",
            resume=acknowledge,
        )
        self.assertEqual(requested, {"x": 41})
        self.assertEqual(first["result"], 42)
        self.assertEqual(first["assignment_id"], "job-a")
        self.assertEqual(first["candidate_id"], self.candidate_id)
        self.assertTrue(first["delivery_id"])

        reopened = self.reopen()
        repeated = reopened.execute_and_resume(
            self.candidate_id,
            {"x": 41},
            assignment_id="job-a",
            resume=acknowledge,
        )
        self.assertEqual(repeated, first)

        changed = reopened.execute_and_resume(
            self.candidate_id,
            {"x": 42},
            assignment_id="job-a",
            resume=acknowledge,
        )
        self.assertEqual(changed["result"], 43)
        self.assertNotEqual(changed["delivery_id"], first["delivery_id"])
        self.assertEqual(deliveries, [first, repeated, changed])

    def test_restart_preserves_capability(self):
        self.register()
        reopened = self.reopen()
        self.assertEqual(
            reopened.execute(self.candidate_id, {"x": 20}),
            21,
        )

    def test_default_context_remains_empty(self):
        before = self.service.default_prompt_context()
        self.register()
        after = self.service.default_prompt_context()
        self.assertEqual(before, "")
        self.assertEqual(before, after)

    def test_description_excludes_source_and_vectors(self):
        self.register()
        description = self.service.describe(self.candidate_id)
        self.assertEqual(description["entry_point"], "increment")
        self.assertEqual(
            description["parameters"],
            self.contract["expected_parameters"],
        )
        for field in (
            "package_base64",
            "test_cases",
            "source",
            "hmac_sha256",
        ):
            self.assertNotIn(field, description)

    def test_description_does_not_modify_persisted_contract(self):
        self.register()
        description = self.service.describe(self.candidate_id)
        description["parameters"][0]["name"] = "changed"
        fresh = self.reopen().describe(self.candidate_id)
        self.assertEqual(fresh["parameters"][0]["name"], "x")

    def test_wrong_restart_key_rejected(self):
        self.register()
        reopened = VerifiedToolService(
            self.root,
            integrity_key=b"Z" * 32,
            authorize=self.authorize,
        )
        with self.assertRaises(VerifiedToolError):
            reopened.execute(self.candidate_id, {"x": 3})

    def test_missing_or_short_key_rejected(self):
        for key in (None, b"", b"short", "K" * 32):
            with self.subTest(key=key):
                with self.assertRaises(VerifiedToolError):
                    VerifiedToolService(
                        self.root,
                        integrity_key=key,
                        authorize=self.authorize,
                    )

    def test_missing_permission_broker_rejected(self):
        with self.assertRaises(VerifiedToolError):
            VerifiedToolService(
                self.root,
                integrity_key=self.key,
                authorize=None,
            )

    def test_tampered_package_rejected_before_validation(self):
        self.register()
        path = self.record_path()
        envelope = json.loads(path.read_text(encoding="ascii"))
        envelope["record"]["package_base64"] = "YWJj"
        path.write_text(json.dumps(envelope), encoding="ascii")

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation:
            with self.assertRaises(VerifiedToolError):
                self.reopen().execute(self.candidate_id, {"x": 3})
            validation.assert_not_called()

    def test_tampered_test_plan_rejected(self):
        self.register()
        path = self.record_path()
        envelope = json.loads(path.read_text(encoding="ascii"))
        envelope["record"]["test_cases"][0]["expected"] = 999
        path.write_text(json.dumps(envelope), encoding="ascii")

        with self.assertRaises(VerifiedToolError):
            self.reopen().execute(self.candidate_id, {"x": 5})

    def test_tampered_permission_state_rejected(self):
        self.register()
        path = self.record_path()
        envelope = json.loads(path.read_text(encoding="ascii"))
        envelope["record"]["native_python_execution"] = True
        path.write_text(json.dumps(envelope), encoding="ascii")

        with self.assertRaises(VerifiedToolError):
            self.reopen().describe(self.candidate_id)

    def test_tampered_signature_rejected(self):
        self.register()
        path = self.record_path()
        envelope = json.loads(path.read_text(encoding="ascii"))
        envelope["hmac_sha256"] = "0" * 64
        path.write_text(json.dumps(envelope), encoding="ascii")

        with self.assertRaises(VerifiedToolError):
            self.reopen().describe(self.candidate_id)

    def test_corrupt_record_rejected(self):
        self.register()
        self.record_path().write_bytes(b"{broken")
        with self.assertRaises(VerifiedToolError):
            self.reopen().describe(self.candidate_id)

    def test_duplicate_persisted_field_rejected(self):
        self.register()
        payload = self.record_path().read_bytes()
        self.record_path().write_bytes(
            b'{"record":null,' + payload[1:]
        )

        with self.assertRaises(VerifiedToolError):
            self.reopen().describe(self.candidate_id)

    def test_missing_record_rejected(self):
        with self.assertRaises(VerifiedToolError):
            self.service.execute(self.candidate_id, {"x": 1})

    def test_registration_permission_required(self):
        self.denied.add("register")
        with self.assertRaises(VerifiedToolPermissionError):
            self.register()
        self.assertFalse(self.record_path().exists())

    def test_execution_permission_rechecked_after_restart(self):
        self.register()
        self.denied.add("execute")

        with patch(
            "verified_tool_service.validate_isolated_candidate"
        ) as validation:
            with self.assertRaises(VerifiedToolPermissionError):
                self.reopen().execute(self.candidate_id, {"x": 9})
            validation.assert_not_called()

    def test_permission_revoked_between_validation_and_worker(self):
        self.register()
        execution_checks = []

        def changing_policy(operation, candidate_id, assignment_id):
            if operation == "execute":
                execution_checks.append(candidate_id)
                return len(execution_checks) == 1
            return True

        service = VerifiedToolService(
            self.root,
            integrity_key=self.key,
            authorize=changing_policy,
        )

        with patch("verified_tool_service._run_worker") as worker:
            with self.assertRaises(VerifiedToolPermissionError):
                service.execute(self.candidate_id, {"x": 3})
            worker.assert_not_called()

        self.assertEqual(len(execution_checks), 2)

    def test_truthy_non_boolean_permission_rejected(self):
        service = VerifiedToolService(
            self.root,
            integrity_key=self.key,
            authorize=lambda *args: 1,
        )
        with self.assertRaises(VerifiedToolPermissionError):
            service.register(
                self.raw,
                self.digest,
                **self.contract,
            )

    def test_inspection_permission_required(self):
        self.register()
        self.denied.add("inspect")
        with self.assertRaises(VerifiedToolPermissionError):
            self.service.describe(self.candidate_id)

    def test_incorrect_trusted_digest_rejected(self):
        with self.assertRaises(ToolConstructionError):
            self.service.register(
                self.raw,
                "0" * 64,
                **self.contract,
            )
        self.assertFalse(self.record_path().exists())

    def test_failed_isolated_test_never_registers(self):
        self.contract["test_cases"][0]["expected"] = 1000

        with self.assertRaises(ToolConstructionError):
            self.register()

        self.assertFalse(self.record_path().exists())

    def test_failed_replacement_preserves_valid_record(self):
        self.register()
        original = self.record_path().read_bytes()
        self.contract["test_cases"][0]["expected"] = 1000

        with self.assertRaises(ToolConstructionError):
            self.register()

        self.assertEqual(self.record_path().read_bytes(), original)
        self.assertEqual(
            self.reopen().execute(self.candidate_id, {"x": 41}),
            42,
        )

    def test_unsupported_function_call_rejected(self):
        self.prepare(
            "def increment(x):\n"
            "    return abs(x)\n"
        )

        with patch(
            "quarantined_tool_isolation._run_worker"
        ) as worker:
            with self.assertRaises(ToolConstructionError):
                self.register()
            worker.assert_not_called()

        self.assertFalse(self.record_path().exists())

    def test_unsupported_expression_rejected(self):
        self.prepare(
            "def increment(x):\n"
            "    return x ** 2\n"
        )

        with self.assertRaises(ToolConstructionError):
            self.register()

        self.assertFalse(self.record_path().exists())

    def test_bad_arguments_rejected(self):
        self.register()

        for arguments in (
            {},
            {"x": True},
            {"x": 2 ** 129},
            {"x": "1"},
            {"x": 1, "extra": 2},
        ):
            with self.subTest(arguments=arguments):
                with self.assertRaises(ToolConstructionError):
                    self.service.execute(
                        self.candidate_id,
                        arguments,
                    )

    def test_non_dictionary_arguments_rejected(self):
        self.register()

        for arguments in (None, [], "x=1", 1):
            with self.subTest(arguments=arguments):
                with self.assertRaises(VerifiedToolError):
                    self.service.execute(
                        self.candidate_id,
                        arguments,
                    )

    def test_invalid_capability_identity_rejected(self):
        for identity in (
            "../untrusted",
            "",
            "a" * 63,
            "z" * 64,
            None,
        ):
            with self.subTest(identity=identity):
                with self.assertRaises(VerifiedToolError):
                    self.service.execute(identity, {"x": 1})

    def test_revocation_survives_restart(self):
        self.register()
        self.assertTrue(self.service.revoke(self.candidate_id))

        with self.assertRaises(VerifiedToolError):
            self.reopen().execute(self.candidate_id, {"x": 1})

    def test_denied_revocation_preserves_record(self):
        self.register()
        self.denied.add("revoke")

        with self.assertRaises(VerifiedToolPermissionError):
            self.service.revoke(self.candidate_id)

        self.assertTrue(self.record_path().exists())

    def test_automatic_originating_assignment_continuation(self):
        resume = Mock(return_value=True)

        event = self.service.register_execute_and_resume(
            self.raw,
            self.digest,
            **self.contract,
            arguments={"x": 41},
            assignment_id="assignment-0254",
            resume=resume,
        )

        resume.assert_called_once_with(event)
        self.assertEqual(event["assignment_id"], "assignment-0254")
        self.assertEqual(event["candidate_id"], self.candidate_id)
        self.assertEqual(event["result"], 42)
        self.assertEqual(len(event["delivery_id"]), 64)

    def test_resume_after_service_restart(self):
        self.register()
        resumed = Mock(return_value=True)

        event = self.reopen().execute_and_resume(
            self.candidate_id,
            {"x": 12},
            assignment_id="assignment-restart",
            resume=resumed,
        )

        self.assertEqual(event["result"], 13)
        self.assertEqual(
            event["assignment_id"],
            "assignment-restart",
        )
        resumed.assert_called_once_with(event)

    def test_resume_permission_denial_prevents_delivery(self):
        self.register()
        self.denied.add("resume")
        resume = Mock(return_value=True)

        with self.assertRaises(VerifiedToolPermissionError):
            self.service.execute_and_resume(
                self.candidate_id,
                {"x": 2},
                assignment_id="assignment-0254",
                resume=resume,
            )
        resume.assert_not_called()

    def test_execution_failure_prevents_delivery(self):
        self.register()
        resume = Mock(return_value=True)

        with self.assertRaises(ToolConstructionError):
            self.service.execute_and_resume(
                self.candidate_id,
                {"x": False},
                assignment_id="assignment-0254",
                resume=resume,
            )

        resume.assert_not_called()

    def test_failed_registration_prevents_delivery(self):
        resume = Mock(return_value=True)
        self.contract["test_cases"][0]["expected"] = 999

        with self.assertRaises(ToolConstructionError):
            self.service.register_execute_and_resume(
                self.raw,
                self.digest,
                **self.contract,
                arguments={"x": 41},
                assignment_id="assignment-0254",
                resume=resume,
            )

        resume.assert_not_called()
        self.assertFalse(self.record_path().exists())

    def test_unacknowledged_continuation_is_not_success(self):
        self.register()

        with self.assertRaises(VerifiedToolError):
            self.service.execute_and_resume(
                self.candidate_id,
                {"x": 2},
                assignment_id="assignment-0254",
                resume=lambda event: False,
            )

    def test_invalid_assignment_identity_rejected(self):
        self.register()
        resume = Mock(return_value=True)

        for assignment in (
            "",
            "  ",
            "invalid\nassignment",
            "a" * 257,
            None,
        ):
            with self.subTest(assignment=assignment):
                with self.assertRaises(VerifiedToolError):
                    self.service.execute_and_resume(
                        self.candidate_id,
                        {"x": 2},
                        assignment_id=assignment,
                        resume=resume,
                    )

        resume.assert_not_called()

    def test_delivery_identity_stable_across_restart(self):
        self.register()

        first = self.service.execute_and_resume(
            self.candidate_id,
            {"x": 2},
            assignment_id="assignment-0254",
            resume=lambda event: True,
        )

        second = self.reopen().execute_and_resume(
            self.candidate_id,
            {"x": 2},
            assignment_id="assignment-0254",
            resume=lambda event: True,
        )

        self.assertEqual(
            first["delivery_id"],
            second["delivery_id"],
        )

    def test_delivery_identity_bound_to_assignment(self):
        self.register()
        identifiers = []

        for assignment in ("assignment-A", "assignment-B"):
            event = self.service.execute_and_resume(
                self.candidate_id,
                {"x": 2},
                assignment_id=assignment,
                resume=lambda event: True,
            )
            identifiers.append(event["delivery_id"])

        self.assertNotEqual(*identifiers)

    def test_delivery_identity_bound_to_arguments(self):
        self.register()
        identifiers = []

        for value in (2, 3):
            event = self.service.execute_and_resume(
                self.candidate_id,
                {"x": value},
                assignment_id="assignment-A",
                resume=lambda event: True,
            )
            identifiers.append(event["delivery_id"])

        self.assertNotEqual(*identifiers)

    def test_assignment_permissions_receive_originating_identity(self):
        self.register()
        self.calls.clear()

        self.service.execute_and_resume(
            self.candidate_id,
            {"x": 4},
            assignment_id="origin-123",
            resume=lambda event: True,
        )

        for operation, candidate_id, assignment_id in self.calls:
            if operation in ("execute", "resume"):
                self.assertEqual(candidate_id, self.candidate_id)
                self.assertEqual(assignment_id, "origin-123")


if __name__ == "__main__":
    unittest.main(verbosity=2)