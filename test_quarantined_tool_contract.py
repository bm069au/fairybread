"""Offline regression tests for quarantined tool compilation and contracts."""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from quarantined_tool_builder import (
    ToolConstructionError,
    construct_candidates,
    validate_candidate_contract,
)

class QuarantinedToolContractTests(unittest.TestCase):

    @staticmethod
    def package(source):
        raw = json.dumps({
            "security_review": "pending",
            "sources": [{
                "source_base64": base64.b64encode(
                    source.encode("utf-8")
                ).decode("ascii"),
            }],
        }, sort_keys=True).encode("utf-8")
        return raw, hashlib.sha256(raw).hexdigest()

    def prepare(self, source):
        raw, digest = self.package(source)
        report = construct_candidates(raw, digest)
        candidate = report["candidates"][0]
        return raw, digest, candidate["candidate_id"]

    @staticmethod
    def parameter(name, required=True, keyword_only=False):
        return {
            "name": name,
            "required": required,
            "keyword_only": keyword_only,
        }

    def validate(self, source, parameters, entry_point="calculate"):
        raw, digest, candidate_id = self.prepare(source)
        return validate_candidate_contract(
            raw,
            digest,
            candidate_id=candidate_id,
            expected_entry_point=entry_point,
            expected_parameters=parameters,
        )

    def test_compilation_and_exact_contract_pass(self):
        result = self.validate(
            "def calculate(value: int, scale=2, *, rounded=False):\n"
            "    return value * scale\n",
            [
                self.parameter("value"),
                self.parameter("scale", False),
                self.parameter("rounded", False, True),
            ],
        )
        self.assertEqual(result["compilation"], "passed")
        self.assertEqual(result["contract_validation"], "passed")
        self.assertEqual(result["state"], "quarantined")
        self.assertEqual(result["runtime_validation"], "not_run")
        self.assertEqual(result["security_review"], "pending")
        for key in (
            "build_approved",
            "execution_approved",
            "registration_approved",
        ):
            self.assertIs(result[key], False)

    def test_compile_rejects_ast_valid_invalid_function(self):
        source = "def calculate():\n    break\n"
        raw, digest, candidate_id = self.prepare(source)
        with self.assertRaisesRegex(
            ToolConstructionError, "compilation failed"
        ):
            validate_candidate_contract(
                raw,
                digest,
                candidate_id=candidate_id,
                expected_entry_point="calculate",
                expected_parameters=[],
            )

    def test_rejects_duplicate_python_argument(self):
        source = "def calculate(value, value):\n    return value\n"
        with self.assertRaises(ToolConstructionError):
            self.validate(source, [self.parameter("value")])

    def test_parameter_contract_mismatches_fail_closed(self):
        source = (
            "def calculate(value, scale=1, *, rounded=False):\n"
            "    return value\n"
        )
        expected = [
            self.parameter("value"),
            self.parameter("scale", False),
            self.parameter("rounded", False, True),
        ]
        contracts = [
            [],
            expected[:-1],
            [self.parameter("other")] + expected[1:],
            [self.parameter("value", False)] + expected[1:],
            expected[:2] + [self.parameter("rounded", False)],
            [expected[1], expected[0], expected[2]],
            expected + [self.parameter("extra", False, True)],
        ]
        for contract in contracts:
            with self.subTest(contract=contract):
                with self.assertRaises(ToolConstructionError):
                    self.validate(source, contract)

    def test_wrong_entry_point_rejected(self):
        with self.assertRaisesRegex(
            ToolConstructionError, "Entry point contract mismatch"
        ):
            self.validate(
                "def calculate():\n    return 42\n",
                [],
                entry_point="different",
            )

    def test_untrusted_candidate_identity_rejected(self):
        raw, digest, unused = self.prepare(
            "def calculate():\n    return 42\n"
        )
        with self.assertRaises(ToolConstructionError):
            validate_candidate_contract(
                raw,
                digest,
                candidate_id="0" * 64,
                expected_entry_point="calculate",
                expected_parameters=[],
            )

    def test_changed_package_rejected(self):
        raw, digest, candidate_id = self.prepare(
            "def calculate():\n    return 42\n"
        )
        with self.assertRaisesRegex(
            ToolConstructionError, "integrity mismatch"
        ):
            validate_candidate_contract(
                raw + b" ",
                digest,
                candidate_id=candidate_id,
                expected_entry_point="calculate",
                expected_parameters=[],
            )

    def test_malformed_trusted_contract_rejected(self):
        invalid = [
            None,
            {},
            [None],
            [{"name": "value"}],
            [self.parameter("value", 1)],
            [self.parameter("value", True, 0)],
            [self.parameter("value"), self.parameter("value")],
            [self.parameter("_hidden")],
            [dict(self.parameter("value"), extra=True)],
        ]
        for contract in invalid:
            with self.subTest(contract=contract):
                with self.assertRaises(ToolConstructionError):
                    self.validate(
                        "def calculate(value):\n    return value\n",
                        contract,
                    )

    def test_function_body_is_never_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "executed.txt"
            source = (
                "def calculate():\n"
                f"    open({str(marker)!r}, 'w').close()\n"
                "    raise RuntimeError('must not execute')\n"
            )
            result = self.validate(source, [])
            self.assertEqual(result["compilation"], "passed")
            self.assertFalse(marker.exists())

    def test_definition_time_side_effects_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "executed.txt"
            expression = f"open({str(marker)!r}, 'w')"
            cases = [
                (
                    f"{expression}.close()\n"
                    "def calculate():\n    return 1\n",
                    [],
                ),
                (
                    f"def calculate(value={expression}):\n"
                    "    return 1\n",
                    [self.parameter("value", False)],
                ),
                (
                    f"def calculate(value: {expression}):\n"
                    "    return 1\n",
                    [self.parameter("value")],
                ),
                (
                    "import os\n"
                    "def calculate():\n    return 1\n",
                    [],
                ),
                (
                    "def calculate():\n    return 1\n"
                    "calculate = None\n",
                    [],
                ),
            ]
            for source, parameters in cases:
                with self.subTest(source=source):
                    with self.assertRaises(ToolConstructionError):
                        self.validate(source, parameters)
                    self.assertFalse(marker.exists())

    def test_docstring_and_constant_defaults_supported(self):
        result = self.validate(
            '"""Pure callable module."""\n'
            "def calculate(value=None):\n"
            "    return value\n",
            [self.parameter("value", False)],
        )
        self.assertEqual(result["contract_validation"], "passed")

    def test_candidate_source_cannot_approve_itself(self):
        result = self.validate(
            "def calculate():\n"
            "    execution_approved = True\n"
            "    return execution_approved\n",
            [],
        )
        self.assertFalse(result["execution_approved"])
        self.assertFalse(result["registration_approved"])
        self.assertNotIn("source", result)
        self.assertNotIn("source_base64", result)

if __name__ == "__main__":
    unittest.main()