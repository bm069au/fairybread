"""Offline regression tests for closed-loop patch review policy."""

import unittest

from patch_review_policy import (
    ReviewPolicyError,
    diff_digest,
    require_solo_approval,
    select_review_plan,
    solo_review_prompt,
)

class PatchReviewPolicyTests(unittest.TestCase):

    def setUp(self):
        self.diff = (
            "--- a/example.py\n"
            "+++ b/example.py\n"
            "@@ -1 +1 @@\n"
            "-value = 1\n"
            "+value = 2\n"
        )

    def test_single_provider_requires_separate_self_review(self):
        plan = select_review_plan(["openai"], {"openai"})
        self.assertTrue(plan.solo_self_review)
        self.assertEqual(plan.reviewers, ("openai",))

    def test_provider_names_are_normalized(self):
        plan = select_review_plan(
            [" OpenAI ", "openai"],
            {"OPENAI"},
        )
        self.assertTrue(plan.solo_self_review)
        self.assertEqual(plan.reviewers, ("openai",))

    def test_multiple_providers_require_independence(self):
        plan = select_review_plan(
            ["openai", "gemini"],
            {"openai"},
        )
        self.assertFalse(plan.solo_self_review)
        self.assertEqual(plan.reviewers, ("gemini",))

    def test_multiple_coders_cannot_self_approve(self):
        with self.assertRaises(ReviewPolicyError):
            select_review_plan(
                ["openai", "gemini"],
                {"openai", "gemini"},
            )

    def test_multiple_providers_exclude_every_coder(self):
        plan = select_review_plan(
            ["openai", "gemini", "mistral"],
            {"openai", "gemini"},
        )
        self.assertFalse(plan.solo_self_review)
        self.assertEqual(plan.reviewers, ("mistral",))

    def test_no_provider_fails_closed(self):
        with self.assertRaises(ReviewPolicyError):
            select_review_plan([], set())

    def test_prompt_contains_exact_diff_and_digest(self):
        prompt = solo_review_prompt(self.diff)
        self.assertIn(self.diff, prompt)
        self.assertIn(diff_digest(self.diff), prompt)

    def test_exact_approval_is_accepted(self):
        digest = diff_digest(self.diff)
        result = require_solo_approval(
            self.diff,
            f"APPROVE {digest}",
        )
        self.assertEqual(result, digest)

    def test_changed_diff_invalidates_approval(self):
        digest = diff_digest(self.diff)
        changed = self.diff.replace("+value = 2", "+value = 3")
        with self.assertRaises(ReviewPolicyError):
            require_solo_approval(
                changed,
                f"APPROVE {digest}",
            )

    def test_ambiguous_or_negative_verdicts_fail_closed(self):
        digest = diff_digest(self.diff)
        for verdict in (
            None,
            "",
            "APPROVE",
            "REJECT",
            "Looks good",
            f"APPROVE {digest}\nREJECT",
            f"APPROVE {digest}\nAdditional commentary",
            f"APPROVE {'0' * 64}",
        ):
            with self.subTest(verdict=verdict):
                with self.assertRaises(ReviewPolicyError):
                    require_solo_approval(self.diff, verdict)

    def test_empty_diff_cannot_be_approved(self):
        for value in ("", "   ", None):
            with self.subTest(value=value):
                with self.assertRaises(ReviewPolicyError):
                    diff_digest(value)

if __name__ == "__main__":
    unittest.main()