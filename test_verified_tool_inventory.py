"""Regression coverage for authenticated registry restoration inventory."""

import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from quarantined_tool_builder import construct_candidates
from verified_tool_service import (
    VerifiedToolPermissionError,
    VerifiedToolService,
)


class VerifiedInventoryTests(unittest.TestCase):

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.key = b"I" * 32
        self.denied = set()
        self.denied_operations = set()
        self.service = self.reopen()

    def authorize(self, operation, candidate_id, assignment_id):
        return (
            candidate_id not in self.denied
            and operation not in self.denied_operations
        )

    def reopen(self):
        return VerifiedToolService(
            self.root,
            integrity_key=self.key,
            authorize=self.authorize,
        )

    def register(self, name, amount):
        source = (
            f"def {name}(x):\n"
            f"    return x + {amount}\n"
        )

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

        self.service.register(
            raw,
            digest,
            candidate_id=candidate_id,
            expected_entry_point=name,
            expected_parameters=[{
                "name": "x",
                "required": True,
                "keyword_only": False,
            }],
            test_cases=[
                {"arguments": {"x": 1}, "expected": 1 + amount},
                {"arguments": {"x": 4}, "expected": 4 + amount},
            ],
        )

        return candidate_id

    def test_empty_inventory(self):
        self.assertEqual(
            self.service.list_verified_capabilities(),
            [],
        )

    def test_restart_restores_authenticated_inventory(self):
        candidate_id = self.register("increment", 1)
        inventory = self.reopen().list_verified_capabilities()

        self.assertEqual(len(inventory), 1)
        self.assertEqual(inventory[0]["candidate_id"], candidate_id)
        self.assertEqual(inventory[0]["entry_point"], "increment")
        self.assertFalse(inventory[0]["native_python_execution"])

    def test_inventory_contains_only_compact_fields(self):
        self.register("increment", 1)
        inventory = self.service.list_verified_capabilities()

        self.assertEqual(
            set(inventory[0]),
            {
                "candidate_id",
                "entry_point",
                "scope",
                "native_python_execution",
            },
        )

    def test_inventory_does_not_run_arithmetic_worker(self):
        self.register("increment", 1)

        with patch(
            "quarantined_tool_isolation._run_worker"
        ) as worker:
            inventory = self.reopen().list_verified_capabilities()
            worker.assert_not_called()

        self.assertEqual(len(inventory), 1)

    def test_no_default_prompt_growth(self):
        before = self.service.default_prompt_context()

        self.register("increment", 1)
        self.register("increment_more", 2)
        self.service.list_verified_capabilities()

        after = self.service.default_prompt_context()

        self.assertEqual(before, "")
        self.assertEqual(before, after)

    def test_inspection_denial_hides_capability(self):
        candidate_id = self.register("increment", 1)
        self.denied.add(candidate_id)

        self.assertEqual(
            self.reopen().list_verified_capabilities(),
            [],
        )

    def test_wrong_authentication_key_hides_inventory(self):
        self.register("increment", 1)

        other = VerifiedToolService(
            self.root,
            integrity_key=b"Z" * 32,
            authorize=self.authorize,
        )

        self.assertEqual(other.list_verified_capabilities(), [])

    def test_bad_record_does_not_hide_valid_capability(self):
        damaged_id = self.register("increment", 1)
        valid_id = self.register("increment_more", 2)

        damaged = self.root / (damaged_id + ".json")
        damaged.write_bytes(b"{bad data")

        inventory = self.reopen().list_verified_capabilities()

        self.assertEqual(
            [item["candidate_id"] for item in inventory],
            [valid_id],
        )

    def test_unrelated_json_files_are_ignored(self):
        self.register("increment", 1)
        (self.root / "other.json").write_text(
            "{}",
            encoding="utf-8",
        )

        inventory = self.reopen().list_verified_capabilities()
        self.assertEqual(len(inventory), 1)

    def test_inventory_is_deterministic(self):
        first = self.register("increment", 1)
        second = self.register("increment_more", 2)

        inventory = self.reopen().list_verified_capabilities()

        self.assertEqual(
            [item["candidate_id"] for item in inventory],
            sorted([first, second]),
        )
        self.assertEqual(
            inventory,
            self.reopen().list_verified_capabilities(),
        )

    def test_revoked_capability_not_restored(self):
        candidate_id = self.register("increment", 1)
        self.assertTrue(self.service.revoke(candidate_id))

        self.assertEqual(
            self.reopen().list_verified_capabilities(),
            [],
        )

    def test_inventory_does_not_bypass_execution_denial(self):
        candidate_id = self.register("increment", 1)
        self.denied_operations.add("execute")

        inventory = self.reopen().list_verified_capabilities()
        self.assertEqual(len(inventory), 1)

        with self.assertRaises(VerifiedToolPermissionError):
            self.reopen().execute(candidate_id, {"x": 1})

    def test_authenticated_inventory_rejects_renamed_record(self):
        candidate_id = self.register("increment", 1)
        original = self.root / (candidate_id + ".json")
        replacement_id = (
            "a" * 64 if candidate_id != "a" * 64 else "b" * 64
        )
        renamed = self.root / (replacement_id + ".json")
        original.rename(renamed)

        self.assertEqual(
            self.reopen().list_verified_capabilities(),
            [],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)