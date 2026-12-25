"""Offline regression coverage for restricted candidate isolation."""

import base64
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import quarantined_tool_isolation as isolation
from quarantined_tool_builder import (
    ToolConstructionError,
    construct_candidates,
)


class QuarantinedToolIsolationTests(unittest.TestCase):

    @staticmethod
    def prepare(source):
        raw = json.dumps({
            "security_review": "pending",
            "sources": [{
                "source_base64": base64.b64encode(
                    source.encode("utf-8")
                ).decode("ascii"),
            }],
        }, sort_keys=True).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        report = construct_candidates(raw, digest)
        candidate_id = report["candidates"][0]["candidate_id"]
        return raw, digest, candidate_id

    @staticmethod
    def parameter(name, required=True, keyword_only=False):
        return {
            "name": name,
            "required": required,
            "keyword_only": keyword_only,
        }

    @staticmethod
    def case(expected, **arguments):
        return {"arguments": arguments, "expected": expected}

    def validate(self, source, cases, parameters=None):
        raw, digest, candidate_id = self.prepare(source)
        if parameters is None:
            parameters = [self.parameter("value")]
        return isolation.validate_isolated_candidate(
            raw,
            digest,
            candidate_id=candidate_id,
            expected_entry_point="calculate",
            expected_parameters=parameters,
            test_cases=cases,
        )

    def test_real_worker_preserves_quarantine_and_identity(self):
        source = (
            "def calculate(value, scale=2, *, offset=1):\n"
            '    """Restricted arithmetic."""\n'
            "    return value * scale + offset\n"
        )
        cases = [
            self.case(7, value=3),
            self.case(-7, value=-4),
            self.case(14, value=3, scale=4, offset=2),
            self.case(0, value=0, offset=0),
        ]
        parameters = [
            self.parameter("value"),
            self.parameter("scale", False),
            self.parameter("offset", False, True),
        ]
        raw, digest, candidate_id = self.prepare(source)
        result = isolation.validate_isolated_candidate(
            raw,
            digest,
            candidate_id=candidate_id,
            expected_entry_point="calculate",
            expected_parameters=parameters,
            test_cases=cases,
        )
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["package_sha256"], digest)
        self.assertEqual(result["candidate_id"], candidate_id)
        self.assertEqual(result["entry_point"], "calculate")
        self.assertEqual(result["state"], "quarantined")
        self.assertEqual(result["runtime_validation"], "passed")
        self.assertEqual(
            result["validation_scope"],
            "restricted_integer_expression_v1",
        )
        self.assertEqual(result["test_case_count"], len(cases))
        self.assertEqual(result["security_review"], "pending")
        for key in (
            "native_python_execution",
            "build_approved",
            "execution_approved",
            "registration_approved",
        ):
            self.assertIs(result[key], False)
        for key in ("source", "source_base64", "bytecode", "callable"):
            self.assertNotIn(key, result)

    def test_real_worker_supported_integer_operations(self):
        source = (
            "def calculate(value):\n"
            "    return -(value // 3) + (+value % 3) - 2\n"
        )
        values = [-10, -3, 0, 1, 8, 21]
        cases = [
            self.case(-(value // 3) + (value % 3) - 2, value=value)
            for value in values
        ]
        result = self.validate(source, cases)
        self.assertEqual(result["runtime_validation"], "passed")

    def test_real_worker_constant_expression(self):
        result = self.validate(
            "def calculate():\n    return 42\n",
            [self.case(42)],
            [],
        )
        self.assertEqual(result["test_case_count"], 1)
        self.assertIs(result["execution_approved"], False)

    def test_wrong_expected_result_fails_closed(self):
        with self.assertRaisesRegex(
            isolation.IsolationError, "trusted expectations"
        ):
            self.validate(
                "def calculate(value):\n    return value + 1\n",
                [self.case(3, value=2), self.case(99, value=3)],
            )

    def test_arithmetic_failure_and_intermediate_overflow(self):
        for expression, value in (
            ("value // 0", 1),
            ("value % 0", 1),
            ("value * value", 1 << 100),
            ("(value * value) - (value * value)", 1 << 100),
        ):
            with self.subTest(expression=expression):
                with self.assertRaisesRegex(
                    isolation.IsolationError, "evaluation failed"
                ):
                    self.validate(
                        f"def calculate(value):\n    return {expression}\n",
                        [self.case(0, value=value)],
                    )

    def test_unsupported_expressions_never_reach_worker(self):
        expressions = [
            "abs(value)",
            "value.real",
            "value[0]",
            "value ** 2",
            "value / 2",
            "value << 1",
            "value & 1",
            "~value",
            "value if value else 0",
            "value == 1",
            "value or 0",
            "unknown",
            "True",
            "1.5",
            "'text'",
            "[value]",
            "(lambda item: item)(value)",
            str(1 << isolation.MAX_INTEGER_BITS),
        ]
        with patch.object(isolation, "_run_worker") as worker:
            for expression in expressions:
                with self.subTest(expression=expression):
                    with self.assertRaises(ToolConstructionError):
                        self.validate(
                            f"def calculate(value):\n    return {expression}\n",
                            [self.case(1, value=1)],
                        )
            worker.assert_not_called()

    def test_side_effecting_body_is_never_executed(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "unexpected.txt"
            sources = [
                (
                    "def calculate(value):\n"
                    f"    open({str(marker)!r}, 'w').close()\n"
                    "    return value\n"
                ),
                (
                    "def calculate(value):\n"
                    f"    return open({str(marker)!r}, 'w')\n"
                ),
                (
                    "def calculate(value):\n"
                    "    import pathlib\n"
                    f"    pathlib.Path({str(marker)!r}).touch()\n"
                    "    return value\n"
                ),
            ]
            with patch.object(isolation, "_run_worker") as worker:
                for source in sources:
                    with self.subTest(source=source):
                        with self.assertRaises(ToolConstructionError):
                            self.validate(
                                source, [self.case(1, value=1)]
                            )
                        self.assertFalse(marker.exists())
                worker.assert_not_called()

    def test_expression_depth_and_node_budgets(self):
        deep = "-" * (isolation.MAX_EXPRESSION_DEPTH + 1) + "value"
        wide = "value"
        while wide.count("value") <= isolation.MAX_EXPRESSION_NODES // 2:
            wide = f"({wide} + {wide})"
        with patch.object(isolation, "_run_worker") as worker:
            for expression in (deep, wide):
                with self.subTest(expression=expression):
                    with self.assertRaisesRegex(
                        isolation.IsolationError, "expression limit"
                    ):
                        self.validate(
                            f"def calculate(value):\n    return {expression}\n",
                            [self.case(1, value=1)],
                        )
            worker.assert_not_called()

    def test_invalid_default_values_rejected_before_worker(self):
        with patch.object(isolation, "_run_worker") as worker:
            for default in ("False", "None", "'text'", "1.25"):
                with self.subTest(default=default):
                    with self.assertRaises(ToolConstructionError):
                        self.validate(
                            f"def calculate(value={default}):\n"
                            "    return value\n",
                            [self.case(1)],
                            [self.parameter("value", False)],
                        )
            worker.assert_not_called()

    def test_invalid_trusted_vectors_rejected_before_worker(self):
        valid = self.case(1, value=1)
        invalid = [
            None,
            {},
            [],
            [valid] * (isolation.MAX_CASES + 1),
            [None],
            [{}],
            [{"arguments": {"value": 1}}],
            [{"expected": 1}],
            [dict(valid, extra=True)],
            [{"arguments": [], "expected": 1}],
            [self.case(1)],
            [self.case(1, value=1, unexpected=2)],
            [self.case(True, value=1)],
            [self.case(1, value=True)],
            [self.case(1, value=1.0)],
            [self.case(1, value="1")],
            [self.case(1, value=None)],
            [self.case(1, value=1 << isolation.MAX_INTEGER_BITS)],
            [self.case(1 << isolation.MAX_INTEGER_BITS, value=1)],
        ]
        with patch.object(isolation, "_run_worker") as worker:
            for cases in invalid:
                with self.subTest(cases=cases):
                    with self.assertRaises(isolation.IsolationError):
                        self.validate(
                            "def calculate(value):\n    return value\n",
                            cases,
                        )
            worker.assert_not_called()

    def test_maximum_case_count_and_integer_boundary(self):
        maximum = (1 << isolation.MAX_INTEGER_BITS) - 1
        cases = [
            self.case(value, value=value)
            for value in (
                maximum if index % 2 else -maximum
                for index in range(isolation.MAX_CASES)
            )
        ]
        result = self.validate(
            "def calculate(value):\n    return value\n",
            cases,
        )
        self.assertEqual(result["test_case_count"], isolation.MAX_CASES)

    def test_integrity_identity_and_contract_checked_before_worker(self):
        raw, digest, candidate_id = self.prepare(
            "def calculate(value):\n    return value\n"
        )
        trusted = {
            "raw": raw,
            "expected_sha256": digest,
            "candidate_id": candidate_id,
            "expected_entry_point": "calculate",
            "expected_parameters": [self.parameter("value")],
            "test_cases": [self.case(1, value=1)],
        }
        changes = [
            {"raw": raw + b" "},
            {"expected_sha256": "0" * 64},
            {"candidate_id": "0" * 64},
            {"expected_entry_point": "other"},
            {"expected_parameters": [self.parameter("other")]},
            {"expected_parameters": [self.parameter("value", False)]},
        ]
        with patch.object(isolation, "_run_worker") as worker:
            for change in changes:
                with self.subTest(change=change):
                    with self.assertRaises(ToolConstructionError):
                        isolation.validate_isolated_candidate(
                            **dict(trusted, **change)
                        )
            worker.assert_not_called()

    def test_worker_receives_only_restricted_data_and_clean_environment(self):
        source = (
            "def calculate(value):\n"
            '    """Source marker never sent to worker."""\n'
            "    return value + 2\n"
        )
        completed = subprocess.CompletedProcess([], 0, stdout=b"[5]")
        with patch.dict(os.environ, {"FAIRYBREAD_TEST_MARKER": "private"}):
            with patch.object(
                isolation.subprocess, "run", return_value=completed
            ) as run:
                result = self.validate(source, [self.case(5, value=3)])
        self.assertEqual(result["runtime_validation"], "passed")
        run.assert_called_once()
        command = run.call_args.args[0]
        options = run.call_args.kwargs
        self.assertEqual(
            command,
            [sys.executable, "-I", "-S", "-B", "-c", isolation._WORKER],
        )
        self.assertIs(options["shell"], False)
        self.assertIs(options["close_fds"], True)
        self.assertIs(options["check"], False)
        self.assertEqual(options["stdout"], subprocess.PIPE)
        self.assertEqual(options["stderr"], subprocess.DEVNULL)
        self.assertEqual(
            options["timeout"], isolation.WORKER_TIMEOUT_SECONDS
        )
        self.assertNotIn("FAIRYBREAD_TEST_MARKER", options["env"])
        self.assertTrue(
            set(options["env"]).issubset({"SYSTEMROOT", "WINDIR"})
        )
        self.assertFalse(Path(options["cwd"]).exists())
        payload = json.loads(options["input"].decode("ascii"))
        self.assertEqual(payload, {
            "expression": [
                "add", ["parameter", "value"], ["constant", 2]
            ],
            "cases": [{"value": 3}],
        })
        self.assertNotIn(b"Source marker", options["input"])
        self.assertNotIn(b"expected", options["input"])

    def test_worker_timeout_and_launch_failures_fail_closed(self):
        failures = [
            subprocess.TimeoutExpired("worker", 5),
            OSError("worker unavailable"),
            subprocess.SubprocessError("worker failure"),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with patch.object(
                    isolation.subprocess, "run", side_effect=failure
                ) as run:
                    with self.assertRaises(isolation.IsolationError):
                        self.validate(
                            "def calculate(value):\n    return value\n",
                            [self.case(1, value=1)],
                        )
                    run.assert_called_once()
                    self.assertFalse(
                        Path(run.call_args.kwargs["cwd"]).exists()
                    )

    def test_worker_invalid_output_and_nonzero_exit_fail_closed(self):
        outputs = [
            (1, b"[1]"),
            (0, None),
            (0, b""),
            (0, b"x" * (isolation.MAX_WORKER_OUTPUT + 1)),
            (0, b"\xff"),
            (0, b"not-json"),
            (0, b"{}"),
            (0, b"[]"),
            (0, b"[1,1]"),
            (0, b"[true]"),
            (0, b"[1.0]"),
            (0, b'["1"]'),
            (0, b"[null]"),
            (0, json.dumps([1 << isolation.MAX_INTEGER_BITS]).encode()),
        ]
        for returncode, output in outputs:
            with self.subTest(
                returncode=returncode, output=repr(output)[:60]
            ):
                completed = subprocess.CompletedProcess(
                    [], returncode, stdout=output
                )
                with patch.object(
                    isolation.subprocess, "run", return_value=completed
                ):
                    with self.assertRaises(isolation.IsolationError):
                        self.validate(
                            "def calculate(value):\n    return value\n",
                            [self.case(1, value=1)],
                        )

    def test_worker_input_size_limit_prevents_launch(self):
        oversized = "x" * (isolation.MAX_WORKER_INPUT + 1)
        with patch.object(isolation.subprocess, "run") as run:
            with self.assertRaisesRegex(
                isolation.IsolationError, "input limit"
            ):
                isolation._run_worker(
                    ["parameter", oversized], [{oversized: 1}]
                )
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()