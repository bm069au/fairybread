"""Regression tests for lightweight tool discovery and instruction lookup."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from tool_registry import ToolRegistry

class LightweightToolContextTests(unittest.TestCase):

    def setUp(self):
        self.registry = ToolRegistry.__new__(ToolRegistry)
        self.ready = SimpleNamespace(
            name="example_ready",
            description="Inspect a selected file.",
            usage_hint="DETAILED_USAGE_SENTINEL --file example.py",
            trust_kind="built_in",
            enabled=True,
            status="ready",
        )
        self.disabled = SimpleNamespace(
            name="example_disabled",
            description="Disabled capability.",
            usage_hint="DISABLED_USAGE_SENTINEL",
            trust_kind="local_user",
            enabled=False,
            status="ready",
        )
        self.unavailable = SimpleNamespace(
            name="example_unavailable",
            description="Unavailable capability.",
            usage_hint="UNAVAILABLE_USAGE_SENTINEL",
            trust_kind="local_user",
            enabled=True,
            status="missing",
        )
        self.registry._tools = {
            spec.name: spec
            for spec in (self.ready, self.disabled, self.unavailable)
        }
        self.handler = Mock()
        self.registry._handlers = {"example_ready": self.handler}
        self.registry.list_specs = Mock(
            return_value=list(self.registry._tools.values())
        )

    def test_directory_contains_capability(self):
        directory = self.registry.format_directory_for_prompt()
        self.assertIn("example_ready", directory)
        self.assertIn("Inspect a selected file.", directory)

    def test_directory_excludes_detailed_instructions(self):
        directory = self.registry.format_directory_for_prompt()
        self.assertNotIn("DETAILED_USAGE_SENTINEL", directory)
        self.assertNotIn("--file example.py", directory)
        self.assertNotIn("built_in", directory)

    def test_directory_excludes_unavailable_tools(self):
        directory = self.registry.format_directory_for_prompt()
        self.assertNotIn("example_disabled", directory)
        self.assertNotIn("example_unavailable", directory)

    def test_description_is_bounded(self):
        text = self.registry._compact_capability_description(
            "Inspect files and directories. " * 500
        )
        self.assertLessEqual(len(text), 120)
        self.assertTrue(text.endswith("..."))

    def test_description_is_single_line(self):
        text = self.registry._compact_capability_description(
            "Inspect\nfiles\tand\r\ndirectories."
        )
        self.assertEqual(text, "Inspect files and directories.")

    def test_long_unbroken_description_is_bounded(self):
        text = self.registry._compact_capability_description("x" * 500)
        self.assertLessEqual(len(text), 120)

    def test_instruction_lookup_returns_requested_tool_only(self):
        result = self.registry.get_tool_instructions("example_ready")
        self.assertTrue(result["ok"])
        self.assertEqual(result["tool"], "example_ready")
        self.assertEqual(result["usage_hint"], self.ready.usage_hint)
        self.assertNotIn("DISABLED_USAGE_SENTINEL", str(result))
        self.handler.assert_not_called()

    def test_instruction_lookup_normalizes_name(self):
        result = self.registry.get_tool_instructions(" EXAMPLE_READY ")
        self.assertTrue(result["ok"])

    def test_instruction_lookup_rejects_unavailable_tools(self):
        for name in (
            "",
            "unknown",
            "example_disabled",
            "example_unavailable",
        ):
            with self.subTest(name=name):
                result = self.registry.get_tool_instructions(name)
                self.assertFalse(result["ok"])
                self.assertNotIn("usage_hint", result)
        self.handler.assert_not_called()

    def test_instruction_lookup_does_not_expand_directory(self):
        before = self.registry.format_directory_for_prompt()
        self.registry.get_tool_instructions("example_ready")
        after = self.registry.format_directory_for_prompt()
        self.assertEqual(before, after)
        self.assertNotIn("DETAILED_USAGE_SENTINEL", after)

    def test_empty_registry_has_no_directory(self):
        self.registry.list_specs.return_value = []
        self.assertEqual(self.registry.format_directory_for_prompt(), "")

    def test_directory_order_is_deterministic(self):
        another = SimpleNamespace(
            name="alpha",
            description="Another capability.",
            usage_hint="OTHER_USAGE_SENTINEL",
            trust_kind="built_in",
            enabled=True,
            status="ready",
        )
        self.registry.list_specs.return_value = [self.ready, another]
        directory = self.registry.format_directory_for_prompt()
        self.assertLess(directory.index("alpha"), directory.index("example_ready"))
        self.assertNotIn("OTHER_USAGE_SENTINEL", directory)

if __name__ == "__main__":
    unittest.main()