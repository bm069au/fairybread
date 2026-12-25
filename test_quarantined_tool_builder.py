"""Offline unittest coverage for quarantined tool construction."""

import base64
import hashlib
import json
import unittest
from unittest.mock import patch

import quarantined_tool_builder as builder

class QuarantinedToolBuilderTests(unittest.TestCase):
    def package(self, *sources):
        entries = [
            {
                "source_base64": base64.b64encode(
                    source.encode("utf-8")
                ).decode("ascii")
            }
            for source in sources
        ]
        payload = {
            "security_review": "pending",
            "sources": entries,
        }
        return self.encode(payload)

    def encode(self, payload):
        raw = json.dumps(payload, sort_keys=True).encode("utf-8")
        return raw, hashlib.sha256(raw).hexdigest()

    def construct(self, *sources):
        raw, digest = self.package(*sources)
        return builder.construct_candidates(raw, digest)

    def test_construct_public_function(self):
        report = self.construct(
            "def inspect(value):\n    return len(value)\n"
        )
        self.assertEqual(report["candidate_count"], 1)
        candidate = report["candidates"][0]
        self.assertEqual(candidate["entry_point"], "inspect")
        self.assertEqual(candidate["parameters"], [{
            "name": "value",
            "required": True,
            "keyword_only": False,
        }])

    def test_quarantine_cannot_be_promoted_by_construction(self):
        report = self.construct("def inspect(value):\n    return value\n")
        for record in (report, report["candidates"][0]):
            self.assertEqual(record["state"], "quarantined")
            self.assertFalse(record["execution_approved"])
            self.assertFalse(record["build_approved"])
            self.assertFalse(record["registration_approved"])

        self.assertEqual(report["security_review"], "pending")
        self.assertEqual(report["runtime_validation"], "not_run")

    def test_module_body_is_never_executed(self):
        source = (
            "raise RuntimeError('downloaded source executed')\n"
            "def inspect(value):\n"
            "    return value\n"
        )
        report = self.construct(source)
        self.assertEqual(report["candidate_count"], 1)
        self.assertFalse(report["execution_approved"])

    def test_external_process_is_never_started(self):
        source = (
            "import subprocess\n"
            "subprocess.Popen(['untrusted-program'])\n"
            "def inspect(value):\n"
            "    return value\n"
        )
        with patch("subprocess.Popen") as process:
            report = self.construct(source)
            process.assert_not_called()

        self.assertFalse(report["execution_approved"])

    def test_defaults_are_not_evaluated(self):
        source = (
            "def inspect(value=unknown_function(), *, limit=2):\n"
            "    return value\n"
        )
        report = self.construct(source)
        parameters = report["candidates"][0]["parameters"]
        self.assertFalse(parameters[0]["required"])
        self.assertFalse(parameters[1]["required"])
        self.assertTrue(parameters[1]["keyword_only"])

    def test_required_keyword_only_parameter(self):
        report = self.construct(
            "def inspect(value, *, limit):\n    return value\n"
        )
        parameters = report["candidates"][0]["parameters"]
        self.assertTrue(parameters[1]["required"])
        self.assertTrue(parameters[1]["keyword_only"])

    def test_integrity_mismatch_rejected(self):
        raw, digest = self.package("def inspect():\n    return 1\n")
        with self.assertRaises(builder.ToolConstructionError):
            builder.construct_candidates(raw + b" ", digest)

    def test_untrusted_digest_rejected(self):
        raw, unused = self.package("def inspect():\n    return 1\n")
        for digest in (None, "", "abc", "z" * 64):
            with self.subTest(digest=digest):
                with self.assertRaises(builder.ToolConstructionError):
                    builder.construct_candidates(raw, digest)

    def test_malformed_python_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct("def broken(:\n")

    def test_invalid_base64_rejected(self):
        raw, digest = self.encode({
            "security_review": "pending",
            "sources": [{"source_base64": "!!invalid!!"}],
        })
        with self.assertRaises(builder.ToolConstructionError):
            builder.construct_candidates(raw, digest)

    def test_private_only_module_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct("def _private():\n    return 1\n")

    def test_duplicate_definition_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct(
                "def inspect():\n    return 1\n"
                "def inspect():\n    return 2\n"
            )

    def test_duplicate_source_rejected(self):
        source = "def inspect():\n    return 1\n"
        with self.assertRaises(builder.ToolConstructionError):
            self.construct(source, source)

    def test_decorated_entry_point_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct("@external\ndef inspect():\n    return 1\n")

    def test_unsupported_variadic_signature_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct("def inspect(*args):\n    return args\n")

    def test_oversized_source_rejected(self):
        source = "#" * (builder.MAX_SOURCE_BYTES + 1)
        with self.assertRaises(builder.ToolConstructionError):
            self.construct(source)

    def test_empty_source_collection_rejected(self):
        with self.assertRaises(builder.ToolConstructionError):
            self.construct()

    def test_review_status_cannot_be_forged(self):
        raw, digest = self.encode({
            "security_review": "approved",
            "sources": [{"source_base64": "YWJj"}],
        })
        with self.assertRaises(builder.ToolConstructionError):
            builder.construct_candidates(raw, digest)

    def test_candidate_identity_is_deterministic(self):
        source = "def inspect(value):\n    return value\n"
        first = self.construct(source)
        second = self.construct(source)
        self.assertEqual(first, second)

    def test_source_change_changes_candidate_identity(self):
        first = self.construct("def inspect():\n    return 1\n")
        second = self.construct("def inspect():\n    return 2\n")
        self.assertNotEqual(
            first["candidates"][0]["candidate_id"],
            second["candidates"][0]["candidate_id"],
        )

    def test_compact_index_excludes_source_and_parameters(self):
        report = self.construct(
            "def inspect(value):\n    return len(value)\n"
        )
        compact = builder.compact_candidate_index(report)
        encoded = json.dumps(compact)
        self.assertNotIn("source_base64", encoded)
        self.assertNotIn("return len", encoded)
        self.assertNotIn("parameters", encoded)
        self.assertFalse(compact[0]["execution_approved"])

    def test_compact_index_is_smaller_than_full_report(self):
        report = self.construct(
            "def inspect(value, *, limit=10):\n    return value\n"
        )
        compact = builder.compact_candidate_index(report)
        full_bytes = len(json.dumps(report).encode("utf-8"))
        compact_bytes = len(json.dumps(compact).encode("utf-8"))
        self.assertLess(compact_bytes, full_bytes)

if __name__ == "__main__":
    unittest.main()