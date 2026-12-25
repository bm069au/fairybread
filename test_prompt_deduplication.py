"""Standalone prompt deduplication regressions."""
import sys
import unittest
from types import ModuleType
from unittest.mock import Mock, patch

from prompt_deduplication import (
    deduplicate_profile_blocks,
    merge_source_evidence_ranges,
    select_matching_domain_playbooks,
)

PROFILE = "[USER PROFILE SUMMARY]:\n"
SHARED = "[USER & PROJECT MEMORY SUMMARY — SHARED ACROSS ALL COUNCIL AIs]:\n"
FACTS = "### Work\n- Python\n\n"
NAMES = (
    "repo_workflow", "email_workflow", "jellyfin_media", "service_and_mcp",
    "voice_tuning", "media_generation", "release_validation",
)

def source_row(n):
    return f"{n}: " + (f"    value_{n} = {n}  " if n % 7 else "")

def window(lo, hi, label="src/app.py", digest="aaa", total=500, eol="\n"):
    header = f"[{label} lines {lo}-{hi} of {total} | sha256:{digest} | VERIFIED IN-SYNC]:"
    return eol.join([header, *(source_row(n) for n in range(lo, hi + 1))])

class ProfileTests(unittest.TestCase):
    def test_duplicate_summary_leaves_independent_record_exactly_intact(self):
        record = "  [MEMORY HIT] Old chat\n- Python\n" + PROFILE + FACTS
        personal = "Stable first line\n" + PROFILE + FACTS
        self.assertEqual(
            deduplicate_profile_blocks(personal, SHARED + FACTS + record),
            (personal, record),
        )

    def test_repeated_sections_and_personalisation(self):
        tone = "[USER PERSONALISATION, TONE VECTOR & SPEECH STYLE]:\n- Direct\n"
        unique = "### Interests\n- Chess\n"
        personal = tone + PROFILE + FACTS
        self.assertEqual(
            deduplicate_profile_blocks(personal, tone + SHARED + FACTS + unique),
            (personal, SHARED + unique),
        )

    def test_unlabelled_memory_and_changed_sections_survive(self):
        changed = SHARED + "### Work\n- Python\n- Rust\n"
        for memory in (changed, "Independent note\n- Python\n"):
            with self.subTest(memory=memory):
                self.assertEqual(
                    deduplicate_profile_blocks(PROFILE + FACTS, memory),
                    (PROFILE + FACTS, memory),
                )

class EvidenceTests(unittest.TestCase):
    def assert_union(self, result, lo, hi):
        rows = result.splitlines()
        self.assertIn(f"lines {lo}-{hi} of 500", rows[0])
        self.assertEqual(rows[1:], [source_row(n) for n in range(lo, hi + 1)])
        self.assertNotIn("sha256:", result)

    def test_overlap_and_adjacency_in_both_orders(self):
        for a, b, lo, hi in (
            (window(84, 120), window(85, 121, digest="bbb"), 84, 121),
            (window(10, 20), window(21, 30), 10, 30),
        ):
            for blocks in ([a, b], [b, a]):
                with self.subTest(lo=lo, first=blocks[0].splitlines()[0]):
                    self.assert_union(merge_source_evidence_ranges(blocks), lo, hi)

    def test_bridge_and_exact_terminal_line_ending(self):
        for eol in ("\n", "\r\n"):
            for terminal in ("", eol):
                with self.subTest(eol=eol, terminal=terminal):
                    text = eol.join(
                        window(a, b, eol=eol) for a, b in ((1, 5), (9, 12), (4, 8))
                    ) + terminal
                    result = merge_source_evidence_ranges(text)
                    self.assert_union(result, 1, 12)
                    self.assertEqual(result.endswith(eol), bool(terminal))
                    self.assertEqual(
                        result.split(eol, 1)[1],
                        eol.join(source_row(n) for n in range(1, 13)) + terminal,
                    )

    def test_unmergeable_windows_pass_through_exactly(self):
        base = window(10, 20)
        for other in (
            window(40, 50),
            window(15, 25, label="other/app.py"),
            window(15, 25, total=501),
            window(15, 25, total=24),
            window(15, 25).replace("VERIFIED IN-SYNC", "OTHER REVISION"),
            window(15, 25).replace(source_row(17), "17: different"),
            window(15, 25).rsplit("\n", 1)[0],
        ):
            with self.subTest(header=other.splitlines()[0]):
                text = "\n\n".join([base, other])
                self.assertEqual(merge_source_evidence_ranges(text), text)

    def test_source_references_survive_containment_and_overlap(self):
        result = merge_source_evidence_ranges([
            window(1, 10, label="FILE READ: src/app.py"),
            window(3, 5, label="SYMBOL: src/app.py::run"),
            window(8, 12, label="REGEX WINDOW: src/app.py"),
        ])
        self.assert_union(result, 1, 12)
        self.assertIn("src/app.py::run", result)
        self.assertIn("REGEX WINDOW:", result)
        self.assertEqual(merge_source_evidence_ranges(result), result)

    def test_non_window_text_is_untouched(self):
        note = "Search explanation\nKeep these spaces.  \n"
        self.assertEqual(merge_source_evidence_ranges(note), note)
        result = merge_source_evidence_ranges([window(1, 5), note, window(3, 8)])
        self.assertIn(note, result)
        self.assertEqual(result.splitlines().count(source_row(3)), 1)

class PlaybookTests(unittest.TestCase):
    def setUp(self):
        self.registry = Mock()
        self.registry.get_tool_instructions.side_effect = self.instructions
        self.accessor = Mock(return_value=self.registry)
        module = ModuleType("tool_registry")
        module.get_default_registry = self.accessor
        self.modules = patch.dict(sys.modules, {"tool_registry": module})
        self.modules.start()
        self.addCleanup(self.modules.stop)

    @staticmethod
    def instructions(name):
        return f"  Instructions for {name}\n"

    def test_all_seven_domains_and_explicit_names(self):
        requests = (
            "Inspect my repo", "Search my inbox", "Check Jellyfin",
            "Call the MCP server", "Adjust voice customisation",
            "Generate an image of a lighthouse", "Validate the installer",
        )
        for name, question in zip(NAMES, requests):
            for request in (question, "Show me " + name):
                with self.subTest(request=request):
                    self.registry.reset_mock()
                    self.assertEqual(
                        select_matching_domain_playbooks(request, self.registry),
                        [self.instructions(name)],
                    )
                    self.registry.get_tool_instructions.assert_called_once_with(name)
        self.accessor.assert_not_called()

    def test_default_registry_is_lazy_and_ignores_attachment_keywords(self):
        for question in (
            "What is the capital of France?",
            "Summarise this.\n\nATTACHED FILE EXCERPTS (user-provided reference material):\nGitHub Gmail Jellyfin",
            "### Attached File Excerpts\nvoice_tuning",
        ):
            with self.subTest(question=question):
                self.assertEqual(select_matching_domain_playbooks(question), [])
        self.accessor.assert_not_called()
        self.assertEqual(self.registry.mock_calls, [])

    def test_fetched_once_each_in_fixed_order_without_attachment_matches(self):
        result = select_matching_domain_playbooks(
            "Check Jellyfin, then email my inbox and inspect GitHub.\n"
            "[ATTACHED FILE EXCERPTS]:\nValidate the installer and call MCP"
        )
        self.accessor.assert_called_once_with()
        self.assertEqual(result, [self.instructions(name) for name in NAMES[:3]])
        self.assertEqual(
            [call.args[0] for call in self.registry.get_tool_instructions.call_args_list],
            list(NAMES[:3]),
        )

if __name__ == "__main__":
    unittest.main()