"""Regression coverage for post-reboot completion classification."""

import unittest
from types import SimpleNamespace

from orchestrator import (
    _is_post_reboot_continuation_prompt,
    _is_post_reboot_verified_complete,
)

class PostRebootVerificationTests(unittest.TestCase):
    def test_empty_response_is_not_completion(self):
        self.assertFalse(_is_post_reboot_verified_complete(""))
        self.assertFalse(_is_post_reboot_verified_complete("   "))
        self.assertFalse(_is_post_reboot_verified_complete("", {}))

    def test_absence_of_blockers_is_not_completion(self):
        for text in (
            "No blockers found.",
            "No blockers remain.",
            "No blockers came up.",
            "No blockers found. Ready to begin implementation.",
            "No blockers remain. The next step is integration.",
        ):
            with self.subTest(text=text):
                self.assertFalse(_is_post_reboot_verified_complete(text))

    def test_explicit_unfinished_work_prevents_completion(self):
        for text in (
            "Implementation is pending.",
            "Integration remains incomplete.",
            "Verification is still pending.",
            "Testing is unfinished.",
            "The feature is not yet implemented.",
            "The changes are still not applied.",
            "Additional changes are required.",
            "Further work is still needed.",
            "I still need to implement the integration.",
            "We need to verify the result.",
            "The requested feature is still missing.",
            "This needs another patch.",
            "Remaining blocker: missing integration.",
            "The reboot succeeded. Further work is needed.",
            "The previous patch is live. Additional changes are required.",
            "The first task is complete. Integration is still pending.",
            "The application restarted. We still need to test the result.",
            "More edits are needed.",
            "Further patches are still required.",
            "No blockers remain. Implementation is incomplete.",
        ):
            with self.subTest(text=text):
                self.assertFalse(
                    _is_post_reboot_verified_complete(
                        text + "\n[ALL TASKS COMPLETED SUCCESSFULLY]"
                    )
                )

    def test_affirmative_completion_is_preserved(self):
        for text in (
            "[ALL TASKS COMPLETED SUCCESSFULLY]",
            "No further patch is needed.",
            "No further patches are needed.",
            "No additional changes are necessary.",
            "No remaining work.",
            "No more edits are needed.",
            "Already live and working cleanly.",
            "Already on disk and complete.",
            "Already applied. Nothing else is outstanding.",
        ):
            with self.subTest(text=text):
                self.assertTrue(_is_post_reboot_verified_complete(text))

    def test_empty_target_discovery_is_not_completion(self):
        for text in (
            "No patch targets detected.",
            "No editable files were identified.",
            "The reboot was successful.",
            "The application is running.",
            "Inspecting the remaining implementation.",
        ):
            with self.subTest(text=text):
                self.assertFalse(_is_post_reboot_verified_complete(text))

    def test_reported_no_patches_staged_failure_is_not_completion(self):
        for text in (
            "Incomplete. No patches have been staged.",
            "Incomplete, No patches have been staged.",
            "No patches have been staged.",
            "No patches were staged.",
            "No patches have been staged. Implementation is pending.",
            "The reboot succeeded. No patches have been staged.",
            "No patch targets detected. Further work is needed.",
        ):
            with self.subTest(text=text):
                self.assertFalse(
                    _is_post_reboot_verified_complete(text)
                )
                results = {
                    "provider": SimpleNamespace(
                        succeeded=True,
                        response=SimpleNamespace(text=text),
                    )
                }
                self.assertFalse(
                    _is_post_reboot_verified_complete("", results)
                )

    def test_unstaged_synthesis_overrides_provider_completion(self):
        results = {
            "provider": SimpleNamespace(
                succeeded=True,
                response=SimpleNamespace(
                    text="[ALL TASKS COMPLETED SUCCESSFULLY]"
                ),
            )
        }
        for text in (
            "Incomplete. No patches have been staged.",
            "Incomplete, No patches have been staged.",
            "No patches have been staged.",
            "No patches were staged.",
            "The reboot succeeded. No patches have been staged.",
            "No patch targets detected. Further work is needed.",
        ):
            with self.subTest(text=text):
                self.assertFalse(
                    _is_post_reboot_verified_complete(text, results)
                )

    def test_successful_provider_fallback(self):
        results = {
            "provider": SimpleNamespace(
                succeeded=True,
                response=SimpleNamespace(text="No further edits are needed."),
            )
        }
        self.assertTrue(_is_post_reboot_verified_complete("", results))

    def test_failed_provider_cannot_establish_completion(self):
        results = {
            "provider": SimpleNamespace(
                succeeded=False,
                response=SimpleNamespace(
                    text="[ALL TASKS COMPLETED SUCCESSFULLY]"
                ),
            )
        }
        self.assertFalse(_is_post_reboot_verified_complete("", results))

    def test_synthesis_takes_precedence_over_provider_fallback(self):
        results = {
            "provider": SimpleNamespace(
                succeeded=True,
                response=SimpleNamespace(
                    text="[ALL TASKS COMPLETED SUCCESSFULLY]"
                ),
            )
        }
        self.assertFalse(
            _is_post_reboot_verified_complete(
                "Implementation is still pending.",
                results,
            )
        )

    def test_continuation_detection_is_case_insensitive(self):
        self.assertTrue(
            _is_post_reboot_continuation_prompt(
                "[post-reboot continuation] Resume unfinished work."
            )
        )
        self.assertFalse(_is_post_reboot_continuation_prompt("continue"))

if __name__ == "__main__":
    unittest.main()