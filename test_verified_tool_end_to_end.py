"""Section 8 end-to-end lifecycle tests for verified_tool + measured prompt savings."""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from orchestrator import PalaceOrchestrator
from quarantined_tool_builder import construct_candidates
from tool_registry import ToolRegistry
from verified_tool_runtime import VerifiedToolRuntime


class VerifiedToolEndToEndTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.data_root = Path(self._tmp.name)
        self.vt_root = self.data_root / "verified_tools"
        self.assignment_id = "assignment-e2e-99"

        def _authorize(operation, candidate_id, assignment_id):
            if operation == "execute":
                return assignment_id == self.assignment_id
            return operation in {"register", "inspect"}

        self.authorize = _authorize

        source = "def double_plus_one(n):\n    return (n * 2) + 1\n"
        self.raw = json.dumps(
            {
                "security_review": "pending",
                "sources": [
                    {
                        "source_base64": base64.b64encode(
                            source.encode("utf-8")
                        ).decode("ascii"),
                    }
                ],
            },
            sort_keys=True,
        ).encode("utf-8")
        self.digest = hashlib.sha256(self.raw).hexdigest()
        report = construct_candidates(self.raw, self.digest)
        self.candidate_id = report["candidates"][0]["candidate_id"]
        self.contract = {
            "candidate_id": self.candidate_id,
            "expected_entry_point": "double_plus_one",
            "expected_parameters": [
                {"name": "n", "required": True, "keyword_only": False}
            ],
            "test_cases": [
                {"arguments": {"n": 0}, "expected": 1},
                {"arguments": {"n": 5}, "expected": 11},
            ],
        }

    def _fresh_registry(self) -> ToolRegistry:
        reg = ToolRegistry(data_root=self.data_root)
        rt = VerifiedToolRuntime(self.vt_root, authorize=self.authorize)
        reg.set_verified_tool_runtime(rt)
        return reg

    def test_full_lifecycle_register_restart_execute_and_fail_closed(self):
        # 1. Build, validate, and register capability on initial runtime
        rt1 = VerifiedToolRuntime(self.vt_root, authorize=self.authorize)
        rt1.register_capability(self.raw, self.digest, **self.contract)

        # 2. Simulate full restart with fresh ToolRegistry + fresh VerifiedToolRuntime
        reg = self._fresh_registry()

        # 3. Listing & inspection require trusted assignment at registry gate
        denied_no_id = reg.execute(
            "verified_tool",
            query_arg=json.dumps(
                {
                    "action": "run",
                    "candidate_id": self.candidate_id,
                    "arguments": {"n": 10},
                }
            ),
        )
        self.assertFalse(denied_no_id["ok"])
        self.assertEqual(denied_no_id.get("status"), "denied")

        # 4. Smuggled assignment_id inside JSON payload cannot bypass trusted_assignment_id
        denied_smuggled = reg.execute(
            "verified_tool",
            query_arg=json.dumps(
                {
                    "action": "run",
                    "candidate_id": self.candidate_id,
                    "arguments": {"n": 10},
                    "assignment_id": self.assignment_id,
                    "trusted_assignment_id": self.assignment_id,
                }
            ),
            trusted_assignment_id="",
        )
        self.assertFalse(denied_smuggled["ok"])
        self.assertEqual(denied_smuggled.get("status"), "denied")

        # 5. Authorized list, inspect, and run with trusted_assignment_id succeed
        listed = reg.execute(
            "verified_tool",
            query_arg='{"action":"list"}',
            trusted_assignment_id=self.assignment_id,
        )
        self.assertTrue(listed["ok"], listed)
        self.assertEqual(len(listed["capabilities"]), 1)

        inspected = reg.execute(
            "verified_tool",
            query_arg=json.dumps({"action": "inspect", "candidate_id": self.candidate_id}),
            trusted_assignment_id=self.assignment_id,
        )
        self.assertTrue(inspected["ok"], inspected)

        executed = reg.execute(
            "verified_tool",
            query_arg=json.dumps(
                {
                    "action": "run",
                    "candidate_id": self.candidate_id,
                    "arguments": {"n": 20},
                }
            ),
            trusted_assignment_id=self.assignment_id,
        )
        self.assertTrue(executed["ok"], executed)
        self.assertEqual(executed["result"], 41)

        # 6. Tampering with a persisted verified record fails closed on next run
        record_files = list((self.vt_root / "records").glob("*.json"))
        self.assertTrue(record_files)
        rec_data = json.loads(record_files[0].read_text(encoding="utf-8"))
        rec_data["entry_point"] = "tampered_fn"
        record_files[0].write_text(json.dumps(rec_data), encoding="utf-8")
        reg_after_tamper = self._fresh_registry()
        tampered_res = reg_after_tamper.execute(
            "verified_tool",
            query_arg=json.dumps(
                {
                    "action": "run",
                    "candidate_id": self.candidate_id,
                    "arguments": {"n": 20},
                }
            ),
            trusted_assignment_id=self.assignment_id,
        )
        self.assertFalse(tampered_res["ok"])

    def test_prompt_directory_and_deduplication_token_savings(self):
        orch = PalaceOrchestrator.__new__(PalaceOrchestrator)
        dup_profile = (
            "[USER PROFILE SUMMARY]:\n"
            "Name: Brett\n"
            "Timezone: Australia/Adelaide\n"
            "Preference: Direct technical explanations without flattery."
        )
        overlapping_evidence = (
            "[FILE READ: sample.py lines 84-86]:\n"
            "  84: alpha = 1\n"
            "  85: beta = 2\n"
            "  86: gamma = 3\n\n"
            "[FILE READ: sample.py lines 85-87]:\n"
            "  85: beta = 2\n"
            "  86: gamma = 3\n"
            "  87: delta = 4\n"
        )
        p_ord = orch._build_prompt(
            "What is the capital of Australia?",
            f"{dup_profile}\n\n[MEMORY]:\nLikes concise answers.",
            active_providers=["anthropic", "openai"],
            personalization_context=dup_profile,
            extra_workspace_context=overlapping_evidence,
        )
        p_mail = orch._build_prompt(
            "Search my emails for an invoice from Acme",
            "Memory not included.",
            active_providers=["anthropic", "openai"],
        )
        # Compact directory is present; unused domain tag syntax is NOT dumped into ordinary prompts
        self.assertIn("AUTO-LOADED TOOL REGISTRY", p_ord)
        self.assertNotIn("EMAIL_SEARCH", p_ord)
        self.assertNotIn("ALWAYS_INCLUDE_WORD", p_ord)
        # Domain-matched email prompt loads email playbook syntax on demand
        self.assertIn("EMAIL_SEARCH", p_mail)
        # Profile summary appears once instead of twice
        self.assertEqual(p_ord.count("Timezone: Australia/Adelaide"), 1)
        # Overlapping lines 85-86 merged cleanly without duplication
        self.assertEqual(p_ord.count("85: beta = 2"), 1)
        self.assertIn("87: delta = 4", p_ord)


if __name__ == "__main__":
    unittest.main()
