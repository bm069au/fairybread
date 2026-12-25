"""Regression tests for durable post-reboot continuation delivery."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import palace_ouroboros as ouroboros

class PostRebootTaskDeliveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "post_reboot_task.json"

        for name, value in (
            ("SANDBOX_ROOT", self.root),
            ("POST_REBOOT_TASK_PATH", self.path),
        ):
            replacement = patch.object(ouroboros, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

        editions = patch.object(
            ouroboros,
            "list_code_editions",
            return_value=[{"version": "test-edition"}],
        )
        editions.start()
        self.addCleanup(editions.stop)

    def write_task(self, **overrides):
        arguments = {
            "origin": "autopatch_hot_reboot",
            "chat_session_id": "original-open-tab",
            "user_request_summary": "Continue Sections 0 through 8.",
            "what_was_attempted": "Applied the preceding patch.",
            "chain_depth": 1,
        }
        arguments.update(overrides)
        result = ouroboros.write_post_reboot_task(**arguments)
        self.assertEqual(result, self.path)
        return ouroboros.peek_post_reboot_task()

    def test_repeated_startup_reads_do_not_consume_task(self):
        original = self.write_task()
        for _ in range(10):
            self.assertEqual(ouroboros.peek_post_reboot_task(), original)
            self.assertTrue(self.path.exists())

    def test_matching_launch_acknowledgement_removes_task(self):
        task = self.write_task()
        self.assertTrue(
            ouroboros.acknowledge_post_reboot_task(task["task_id"])
        )
        self.assertFalse(self.path.exists())
        self.assertIsNone(ouroboros.peek_post_reboot_task())

    def test_stale_callback_cannot_remove_replacement_task(self):
        first = self.write_task()
        second = self.write_task(chat_session_id="replacement-tab")
        self.assertNotEqual(first["task_id"], second["task_id"])
        self.assertFalse(
            ouroboros.acknowledge_post_reboot_task(first["task_id"])
        )
        self.assertEqual(ouroboros.peek_post_reboot_task(), second)

    def test_execution_settings_survive_serialization(self):
        task = self.write_task(
            active_provider="openai",
            active_model="selected-model",
            dual_gear_overrides={
                "enabled": True,
                "primary_model": "primary",
                "secondary_model": "secondary",
            },
            continuation_state={
                "current_section": 3,
                "remaining_sections": [3, 4, 5, 6, 7, 8],
                "consecutive_no_progress": 0,
            },
        )
        self.assertEqual(task["chat_session_id"], "original-open-tab")
        settings = task["execution_settings"]
        self.assertEqual(settings["active_provider"], "openai")
        self.assertEqual(settings["active_model"], "selected-model")
        self.assertTrue(settings["dual_gear_overrides"]["enabled"])
        self.assertEqual(task["continuation_state"]["current_section"], 3)
        self.assertEqual(
            task["continuation_state"]["remaining_sections"],
            [3, 4, 5, 6, 7, 8],
        )

    def test_long_ordered_request_is_not_truncated(self):
        request = "\n".join(
            "Section %d: %s" % (number, "work " * 100)
            for number in range(9)
        )
        task = self.write_task(user_request_summary=request)
        self.assertEqual(task["context"]["user_request_summary"], request)
        self.assertIn("Section 8:", task["context"]["user_request_summary"])

    def test_malformed_pending_task_is_preserved(self):
        self.path.write_text("{broken", encoding="utf-8")
        with self.assertLogs(ouroboros._POST_REBOOT_LOG, level="ERROR"):
            self.assertIsNone(ouroboros.peek_post_reboot_task())
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_missing_task_id_is_preserved(self):
        self.path.write_text(
            json.dumps({"chat_session_id": "original-open-tab"}),
            encoding="utf-8",
        )
        with self.assertLogs(ouroboros._POST_REBOOT_LOG, level="ERROR"):
            self.assertIsNone(ouroboros.peek_post_reboot_task())
        self.assertTrue(self.path.exists())

    def test_empty_acknowledgement_cannot_delete_task(self):
        task = self.write_task()
        self.assertFalse(ouroboros.acknowledge_post_reboot_task(""))
        self.assertEqual(ouroboros.peek_post_reboot_task(), task)

    def test_complete_implementation_history_is_preserved(self):
        history = "\n".join(
            "Section %d: %s" % (number, "implementation verified; " * 40)
            for number in range(9)
        )
        history += "\nNEXT: Implement outstanding integration and tests."
        self.assertGreater(len(history), 600)
        task = self.write_task(what_was_attempted=history)
        self.assertEqual(task["context"]["what_was_attempted"], history)
        persisted = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(
            persisted["context"]["what_was_attempted"],
            history,
        )
        self.assertIn(
            "NEXT: Implement outstanding integration and tests.",
            persisted["context"]["what_was_attempted"],
        )

    def test_repeated_reboots_preserve_original_request_and_progress(self):
        request = "\n".join(
            "Section %d: %s" % (number, "requested behaviour; " * 30)
            for number in range(9)
        )
        history = ""
        previous_id = None
        for depth in range(1, 13):
            history += (
                "Reboot %d: %s\n" % (depth, "verified implementation; " * 20)
            )
            history += "Next outstanding step: %d\n" % (depth + 1)
            task = self.write_task(
                user_request_summary=request,
                what_was_attempted=history,
                chain_depth=depth,
                active_provider="openai",
                active_model="selected-model",
                continuation_state={
                    "current_step": depth,
                    "consecutive_no_progress": 0,
                },
            )
            self.assertIsNotNone(task)
            self.assertNotEqual(task["task_id"], previous_id)
            self.assertEqual(
                task["context"]["user_request_summary"],
                request,
            )
            self.assertEqual(
                task["context"]["what_was_attempted"],
                history,
            )
            self.assertEqual(
                task["loop_guard"]["reboot_chain_depth"],
                depth,
            )
            self.assertEqual(
                task["continuation_state"]["current_step"],
                depth,
            )
            self.assertEqual(
                task["execution_settings"]["active_provider"],
                "openai",
            )
            self.assertEqual(
                task["execution_settings"]["active_model"],
                "selected-model",
            )
            previous_id = task["task_id"]
            expected_history = history
            expected_request = request

            # Simulate a fresh startup by discarding the working context
            # and rebuilding it exclusively from the durable handoff.
            del task, history, request
            recovered = ouroboros.peek_post_reboot_task()
            self.assertIsNotNone(recovered)
            self.assertEqual(recovered["task_id"], previous_id)
            history = recovered["context"]["what_was_attempted"]
            request = recovered["context"]["user_request_summary"]
            self.assertEqual(history, expected_history)
            self.assertEqual(request, expected_request)
            self.assertEqual(
                recovered["continuation_state"]["current_step"],
                depth,
            )
            self.assertIn(
                "Next outstanding step: %d\n" % (depth + 1),
                history,
            )
            for prior_depth in range(1, depth + 1):
                self.assertEqual(
                    history.count("Reboot %d: " % prior_depth),
                    1,
                )

            self.assertTrue(
                ouroboros.acknowledge_post_reboot_task(previous_id)
            )
            self.assertIsNone(ouroboros.peek_post_reboot_task())

    def test_deep_chain_does_not_discard_pending_work(self):
        task = self.write_task(
            chain_depth=100,
            what_was_attempted="Verified progress. More work remains.",
            continuation_state={
                "remaining_sections": [7, 8],
                "consecutive_no_progress": 0,
            },
        )
        self.assertIsNotNone(task)
        self.assertEqual(task["loop_guard"]["reboot_chain_depth"], 100)
        self.assertEqual(
            task["continuation_state"]["remaining_sections"],
            [7, 8],
        )
        self.assertEqual(ouroboros.peek_post_reboot_task(), task)

    def test_suspended_tasks_preserve_complete_recovery_history(self):
        history = "Completed implementation details.\n" * 100
        history += "Outstanding: finish integration and verification."
        for flag in ("paused", "cancelled"):
            with self.subTest(flag=flag):
                task = self.write_task(
                    what_was_attempted=history,
                    continuation_state={
                        flag: True,
                        "remaining_sections": [5, 6, 7, 8],
                    },
                )
                self.assertIsNone(ouroboros.consume_post_reboot_task())
                self.assertTrue(self.path.exists())
                recovered = ouroboros.peek_post_reboot_task()
                self.assertEqual(recovered, task)
                self.assertEqual(
                    recovered["context"]["what_was_attempted"],
                    history,
                )
                self.assertTrue(recovered["continuation_state"][flag])

    def test_unicode_and_multiline_handoff_survives_recovery(self):
        history = (
            "Implementation complete for previous section.\n" * 50
            + "Verification: ✓\n"
            + "Remaining work: integration → testing → delivery.\n"
            + "Preserve formatting, quotation marks and Unicode."
        )
        task = self.write_task(what_was_attempted=history)
        self.assertEqual(task["context"]["what_was_attempted"], history)
        self.assertEqual(ouroboros.peek_post_reboot_task(), task)

if __name__ == "__main__":
    unittest.main()