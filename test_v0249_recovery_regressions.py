"""Regression coverage for durable recovery across v0247-v0249."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import palace_ouroboros as ouroboros
import parked_work_service as parked

REMAINING_WORK = [
    "Finish v0247-v0249 dispatch regression tests and verify ee2bf6b7.",
    "Section 6: isolated construction and testing of quarantined tools.",
    "Section 7: verified on-demand registration and persistent retention.",
    "Section 8: end-to-end verification and measured token savings.",
]

class DurableRecoveryRegressionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.task_path = self.root / "post_reboot_task.json"

        replacements = (
            patch.object(ouroboros, "SANDBOX_ROOT", self.root),
            patch.object(
                ouroboros, "POST_REBOOT_TASK_PATH", self.task_path
            ),
            patch.object(
                ouroboros,
                "list_code_editions",
                return_value=[{"version": "v0249"}],
            ),
        )
        for replacement in replacements:
            replacement.start()
            self.addCleanup(replacement.stop)

    def write_recovery(
        self, reason, *, history=None, depth=1, paused=False
    ):
        if history is None:
            history = (
                "Prepared compiled diff retained for recovery.\n"
                + ("Recovery evidence. " * 100)
                + "\n"
                + reason
                + "\n"
                + "\n".join(REMAINING_WORK)
            )

        state = {
            "recovery_reason": reason,
            "remaining_work": list(REMAINING_WORK),
            "consecutive_no_progress": 0,
            "paused": paused,
        }

        result = ouroboros.write_post_reboot_task(
            origin="regression_test",
            chat_session_id="isolated-recovery-session",
            user_request_summary="\n".join(REMAINING_WORK),
            what_was_attempted=history,
            instructions_for_agents=list(REMAINING_WORK),
            chain_depth=depth,
            active_provider="openai",
            active_model="offline-regression-model",
            continuation_state=state,
        )

        self.assertEqual(result, self.task_path)
        self.assertTrue(self.task_path.is_file())
        self.assertFalse(
            self.task_path.with_suffix(".json.tmp").exists()
        )

        record = json.loads(
            self.task_path.read_text(encoding="utf-8")
        )
        self.assertEqual(
            record["context"]["what_was_attempted"], history
        )
        self.assertEqual(record["continuation_state"], state)
        self.assertEqual(
            record["instructions_for_agents"], REMAINING_WORK
        )
        return record

    def test_execution_budget_recovery_preserves_complete_history(self):
        record = self.write_recovery("execution_budget_exhausted")
        history = record["context"]["what_was_attempted"]

        self.assertGreater(len(history), 600)
        self.assertIn("execution_budget_exhausted", history)
        self.assertIn("Prepared compiled diff", history)
        self.assertEqual(
            record["context"]["user_request_summary"],
            "\n".join(REMAINING_WORK),
        )
        self.assertEqual(record["active_edition"], "v0249")
        self.assertFalse(record["loop_guard"]["paused"])

    def test_cancelled_handoff_preserves_suspension(self):
        record = self.write_recovery(
            "user_cancelled", paused=True
        )
        self.assertTrue(record["loop_guard"]["paused"])
        self.assertTrue(record["continuation_state"]["paused"])
        self.assertEqual(
            record["continuation_state"]["recovery_reason"],
            "user_cancelled",
        )
        self.assertNotIn(
            "execution_budget_exhausted",
            record["context"]["what_was_attempted"],
        )

    def test_recovery_reasons_remain_distinct(self):
        reasons = (
            "execution_budget_exhausted",
            "user_cancelled",
            "independent_reviewer_unavailable",
        )
        identifiers = set()

        for reason in reasons:
            with self.subTest(reason=reason):
                record = self.write_recovery(
                    reason, paused=(reason == "user_cancelled")
                )
                self.assertEqual(
                    record["continuation_state"]["recovery_reason"],
                    reason,
                )
                self.assertNotIn(record["task_id"], identifiers)
                identifiers.add(record["task_id"])

        self.assertEqual(len(identifiers), len(reasons))

    def test_repeated_reboots_preserve_ordered_remaining_work(self):
        record = self.write_recovery(
            "execution_budget_exhausted", depth=1
        )
        previous_ids = {record["task_id"]}

        for depth in (2, 3, 8, 16, 32):
            persisted = json.loads(
                self.task_path.read_text(encoding="utf-8")
            )
            previous_history = persisted["context"][
                "what_was_attempted"
            ]
            history = (
                previous_history
                + "\nRecovery checkpoint "
                + str(depth)
            )

            record = self.write_recovery(
                persisted["continuation_state"]["recovery_reason"],
                history=history,
                depth=depth,
            )

            self.assertNotIn(record["task_id"], previous_ids)
            previous_ids.add(record["task_id"])
            self.assertEqual(
                record["loop_guard"]["reboot_chain_depth"], depth
            )
            self.assertEqual(
                record["continuation_state"]["remaining_work"],
                REMAINING_WORK,
            )
            self.assertEqual(
                record["execution_settings"]["active_provider"],
                "openai",
            )
            self.assertEqual(
                record["execution_settings"]["active_model"],
                "offline-regression-model",
            )
            self.assertEqual(
                record["chat_session_id"],
                "isolated-recovery-session",
            )

            positions = [
                history.index(item) for item in REMAINING_WORK
            ]
            self.assertEqual(positions, sorted(positions))

    def test_failed_atomic_replace_keeps_previous_recovery(self):
        original = self.write_recovery(
            "execution_budget_exhausted"
        )
        original_bytes = self.task_path.read_bytes()

        with patch.object(
            ouroboros.os,
            "replace",
            side_effect=OSError("simulated atomic replace failure"),
        ):
            with self.assertRaises(OSError):
                self.write_recovery("user_cancelled", paused=True)

        self.assertEqual(self.task_path.read_bytes(), original_bytes)
        restored = json.loads(
            self.task_path.read_text(encoding="utf-8")
        )
        self.assertEqual(restored, original)

class ParkedRecoveryLookupRegressionTests(unittest.TestCase):
    FIRST_ID = "ee2bf6b7-1111-4111-8111-111111111111"
    SECOND_ID = "ee2bf6b7-2222-4222-8222-222222222222"

    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.connection.row_factory = sqlite3.Row

        self.connection.executescript(
            """
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                artifact TEXT NOT NULL
            );
            CREATE TABLE events (
                seq INTEGER PRIMARY KEY,
                job_id TEXT NOT NULL,
                stamp TEXT NOT NULL,
                kind TEXT NOT NULL,
                provider TEXT,
                body TEXT NOT NULL
            );
            """
        )

        @contextmanager
        def isolated_database():
            with self.connection:
                yield self.connection

        replacement = patch.object(
            parked, "_db", isolated_database
        )
        replacement.start()
        self.addCleanup(replacement.stop)

    def insert_job(self, job_id, state="parked"):
        with self.connection:
            self.connection.execute(
                "INSERT INTO jobs(id,state,artifact) VALUES(?,?,?)",
                (job_id, state, "original-prepared-diff"),
            )
            self.connection.execute(
                """INSERT INTO events(
                       job_id,stamp,kind,provider,body
                   ) VALUES(?,?,?,?,?)""",
                (
                    job_id,
                    "2026-12-24T18:34:27",
                    "recovery",
                    "offline-provider",
                    "execution_budget_exhausted",
                ),
            )

    def snapshot(self):
        return (
            self.connection.execute(
                "SELECT * FROM jobs ORDER BY id"
            ).fetchall(),
            self.connection.execute(
                "SELECT * FROM events ORDER BY seq"
            ).fetchall(),
        )

    def test_unique_short_id_recovers_without_mutation(self):
        self.insert_job(self.FIRST_ID)
        before = self.snapshot()

        record = parked.full_record("ee2bf6b7")

        self.assertIsNotNone(record)
        self.assertEqual(record["id"], self.FIRST_ID)
        self.assertEqual(record["state"], "parked")
        self.assertEqual(
            record["artifact"], "original-prepared-diff"
        )
        self.assertEqual(
            record["providers"], ["offline-provider"]
        )
        self.assertEqual(
            record["events"][0]["body"],
            "execution_budget_exhausted",
        )
        self.assertEqual(self.snapshot(), before)

    def test_uppercase_short_id_resolves_read_only(self):
        self.insert_job(self.FIRST_ID)
        before = self.snapshot()

        record = parked.full_record("EE2BF6B7")

        self.assertEqual(record["id"], self.FIRST_ID)
        self.assertEqual(self.snapshot(), before)

    def test_missing_short_id_does_not_create_job(self):
        before = self.snapshot()
        self.assertIsNone(parked.full_record("ee2bf6b7"))
        self.assertEqual(self.snapshot(), before)

    def test_ambiguous_short_id_fails_without_mutation(self):
        self.insert_job(self.FIRST_ID)
        self.insert_job(self.SECOND_ID)
        before = self.snapshot()

        with self.assertRaisesRegex(
            ValueError, "Ambiguous parked job ID"
        ):
            parked.full_record("ee2bf6b7")

        self.assertEqual(self.snapshot(), before)

    def test_nonparked_job_is_not_recovered(self):
        self.insert_job(self.FIRST_ID, state="completed")
        before = self.snapshot()

        self.assertIsNone(parked.full_record("ee2bf6b7"))
        self.assertEqual(self.snapshot(), before)

    def test_nonparked_collision_does_not_hide_parked_job(self):
        self.insert_job(self.FIRST_ID)
        self.insert_job(self.SECOND_ID, state="completed")
        before = self.snapshot()

        record = parked.full_record("ee2bf6b7")

        self.assertEqual(record["id"], self.FIRST_ID)
        self.assertEqual(self.snapshot(), before)

if __name__ == "__main__":
    unittest.main()