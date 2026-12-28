"""Tests for the built-in domain playbooks and their registry integration."""

from __future__ import annotations

import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import builtin_playbooks as bp
import tool_registry as tr

# Tags are stored as (kind, attributes) so this file contains no live native tags.
EXPECTED_TAGS = {
    "repo_workflow": (
        ("REPO_LOOKUP", 'query="..."'),
        ("REPO_INSPECT", 'repo="..." path="..." remote="true|false"'),
        ("REPO_SYNC", 'scope="owned" bump_website="..." installer_path="..."'),
    ),
    "email_workflow": (
        ("EMAIL_TEST", ""),
        ("EMAIL_SEARCH", 'query="..."'),
        ("EMAIL_DRAFT", 'to="..." subject="..." body="..."'),
        ("EMAIL_SEND", 'to="..." subject="..." body="..."'),
    ),
    "jellyfin_media": (
        ("JELLYFIN_STATUS", ""),
        ("JELLYFIN_SEARCH", 'query="..."'),
        ("JELLYFIN_REFRESH", ""),
    ),
    "service_and_mcp": (
        ("SERVICE_API", 'service="..." method="GET" path="/..."'),
        ("MCP_CALL", 'server="..." tool="..." args=\'{"..."}\''),
    ),
    "voice_tuning": (
        (
            "SET_VOICE_SENSITIVITY",
            'level="..." barge_in="..." ignore_fillers="..." silence_ms="..." highlight_fillers="..."',
        ),
        ("ADD_IGNORED_NOISE", 'phrase="..."'),
        ("ALWAYS_INCLUDE_WORD", 'phrase="..."'),
        ("REMOVE_IGNORED_NOISE", 'phrase="..."'),
        ("ADD_VOICE_SUBMIT_PHRASE", 'phrase="..."'),
    ),
    "workspace_and_voice_actions": (
        ("FILE_LIST", 'path="..."'),
        ("FILE_READ", 'path="..." start="1" end="80"'),
        ("FILE_WRITE", 'path="..."'),
        ("FILE_PATCH", 'path="..."'),
        ("RUN_CMD", 'cmd="..." cwd="..."'),
        ("SAVE_MEMORY", 'summary="..." memory_type="standing"'),
        ("TOOL", 'recall_memory query="room:..."'),
        ("SET_VOICE_SOUND", 'voice="..."'),
        ("SET_MODEL_TIER", 'tier="..."'),
        ("SET_AGENT_NAME", 'provider="..." name="..."'),
        ("DELEGATE_TASK", '"..."'),
    ),
    "media_generation": (
        ("GENERATE_IMAGE", 'prompt="..." title="..." size="..." quality="high"'),
        ("GENERATE_VIDEO", 'prompt="..."'),
    ),
    "release_validation": (),
}

PRE_EXISTING_BUILTINS = {
    "list_tools", "git_inspect", "git_exec", "browser_preview", "web_fetch",
    "create_pdf", "create_document", "email_search", "syntax_check",
    "web_validate", "media_inspect", "read_web_file", "search_web_files",
    "tool_help", "recall_memory",
}

def render_tag(kind: str, attrs: str) -> str:
    return "[" + kind + (" " + attrs if attrs else "") + "]"

class BuiltinPlaybookTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)
        self.tools_dir = self.tmp_path / "tools"
        self.tools_dir.mkdir()
        self.reg = self.make_registry()

    def make_registry(self) -> tr.ToolRegistry:
        return tr.ToolRegistry(data_root=self.tmp_path, tools_dir=self.tools_dir)

    def assert_playbooks_registered(self, reg: tr.ToolRegistry) -> None:
        listed = list(reg.list_specs())
        names = [spec.name for spec in listed]
        specs = {spec.name: spec for spec in listed}
        self.assertTrue(PRE_EXISTING_BUILTINS.issubset(names))
        self.assertNotIn("rescan", vars(reg))
        directory = reg.format_directory_for_prompt()
        directory_lines = directory.splitlines()
        for name, tags in EXPECTED_TAGS.items():
            with self.subTest(playbook=name):
                self.assertEqual(names.count(name), 1, name)
                spec = specs[name]
                self.assertIsInstance(spec, tr.ToolSpec)
                self.assertEqual(spec.origin, "built_in")
                self.assertEqual(spec.trust_kind, tr.TRUST_BUILT_IN)
                self.assertEqual(spec.status, "ready")
                self.assertEqual(spec.version, "1.0")
                self.assertIs(spec.read_only, True)
                self.assertIs(spec.enabled, True)
                self.assertTrue(spec.description.strip())
                self.assertEqual(len(spec.description.splitlines()), 1)
                self.assertLessEqual(len(spec.description), 120)
                matches = [
                    line for line in directory_lines
                    if line.startswith(f"- `{name}`:")
                ]
                self.assertEqual(matches, [f"- `{name}`: {spec.description}"])
                result = reg.get_tool_instructions(name)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["tool"], name)
                hint = result["usage_hint"]
                self.assertTrue(hint.strip())
                self.assertEqual(hint, spec.usage_hint)
                self.assertNotIn(hint, directory)
                expected = [render_tag(kind, attrs) for kind, attrs in tags]
                actual = re.findall(r"\[[A-Z][A-Z0-9_]*\b[^\]\r\n]*\]", hint)
                self.assertCountEqual(actual, expected)
                for kind, attrs in tags:
                    self.assertEqual(hint.splitlines().count(render_tag(kind, attrs)), 1)
                    self.assertNotIn("[" + kind, directory)

    def test_expected_names_are_unique(self) -> None:
        self.assertEqual(len(bp.PLAYBOOK_NAMES), 8)
        self.assertEqual(set(bp.PLAYBOOK_NAMES), set(EXPECTED_TAGS))
        built = list(bp.build_playbook_specs())
        self.assertEqual(len(built), 8)
        self.assertCountEqual([spec.name for spec in built], EXPECTED_TAGS.keys())
        self.assertTrue(set(EXPECTED_TAGS).isdisjoint(PRE_EXISTING_BUILTINS))
        for spec in built:
            with self.subTest(playbook=spec.name):
                self.assertIsInstance(spec, tr.ToolSpec)
                self.assertEqual(spec.origin, "built_in")
                self.assertEqual(spec.trust_kind, tr.TRUST_BUILT_IN)
                self.assertEqual(spec.status, "ready")
                self.assertEqual(spec.version, "1.0")
                self.assertIs(spec.read_only, True)

    def test_fresh_construction_and_repeated_rescans(self) -> None:
        self.assert_playbooks_registered(self.reg)
        original_names = [spec.name for spec in self.reg.list_specs()]
        original_hints = {
            name: self.reg.get_tool_instructions(name)["usage_hint"]
            for name in EXPECTED_TAGS
        }
        for iteration in range(3):
            with self.subTest(rescan=iteration + 1):
                self.reg.rescan()
                self.assert_playbooks_registered(self.reg)
                self.assertEqual(
                    [spec.name for spec in self.reg.list_specs()], original_names
                )
                for name, hint in original_hints.items():
                    self.assertEqual(
                        self.reg.get_tool_instructions(name)["usage_hint"], hint, name
                    )
        fresh = self.make_registry()
        self.assert_playbooks_registered(fresh)
        self.assertEqual([spec.name for spec in fresh.list_specs()], original_names)

    def test_rescan_is_not_replaced_on_the_instance(self) -> None:
        self.assertNotIn("rescan", vars(self.reg))
        self.assertIs(self.reg.rescan.__func__, tr.ToolRegistry.rescan)
        self.reg.rescan()
        self.assertNotIn("rescan", vars(self.reg))
        self.assertIs(self.reg.rescan.__func__, tr.ToolRegistry.rescan)

    def test_spec_metadata(self) -> None:
        specs = {spec.name: spec for spec in self.reg.list_specs()}
        for name in EXPECTED_TAGS:
            with self.subTest(playbook=name):
                spec = specs[name]
                self.assertEqual(spec.origin, "built_in")
                self.assertEqual(spec.trust_kind, tr.TRUST_BUILT_IN)
                self.assertEqual(spec.status, "ready")
                self.assertEqual(spec.version, "1.0")
                self.assertIs(spec.read_only, True)
                self.assertIs(spec.enabled, True)

    def test_specs_are_not_shared_between_builds(self) -> None:
        for first, second in zip(bp.build_playbook_specs(), bp.build_playbook_specs()):
            self.assertIsNot(first, second)

    def test_names_do_not_collide_with_existing_builtins(self) -> None:
        with mock.patch.object(bp, "build_playbook_specs", return_value=[]) as build:
            baseline = self.make_registry()
            build.assert_called()
            baseline_specs = {
                spec.name: spec for spec in baseline.list_specs()
                if spec.origin == "built_in"
            }
        self.assertTrue(PRE_EXISTING_BUILTINS.issubset(baseline_specs))
        self.assertTrue(set(EXPECTED_TAGS).isdisjoint(baseline_specs))
        for iteration in range(4):
            with self.subTest(rescan=iteration):
                if iteration:
                    self.reg.rescan()
                current = [
                    spec for spec in self.reg.list_specs()
                    if spec.origin == "built_in"
                ]
                self.assertCountEqual(
                    [spec.name for spec in current],
                    list(baseline_specs) + list(EXPECTED_TAGS),
                )
                current_specs = {spec.name: spec for spec in current}
                for name, spec in baseline_specs.items():
                    self.assertEqual(current_specs[name], spec, name)

    def test_colliding_playbook_cannot_overwrite_existing_tool(self) -> None:
        originals = {
            spec.name: spec for spec in self.reg.list_specs()
            if spec.origin == "built_in" and spec.name not in EXPECTED_TAGS
        }
        self.assertIn("email_search", originals)
        real_builder = bp.build_playbook_specs

        def build_with_collisions():
            impostors = [
                tr.ToolSpec(
                    name=name,
                    origin="built_in",
                    version="99.0",
                    trust_kind=tr.TRUST_BUILT_IN,
                    description="Impostor",
                )
                for name in originals
            ]
            return impostors + list(real_builder())

        with mock.patch.object(
            bp, "build_playbook_specs", side_effect=build_with_collisions
        ) as build:
            reg = self.make_registry()
            build.assert_called()
            for iteration in range(4):
                with self.subTest(rescan=iteration):
                    if iteration:
                        build.reset_mock()
                        reg.rescan()
                        build.assert_called()
                    self.assert_playbooks_registered(reg)
                    listed = list(reg.list_specs())
                    for name, original in originals.items():
                        matches = [spec for spec in listed if spec.name == name]
                        self.assertEqual(matches, [original], name)
                        self.assertNotEqual(matches[0].description, "Impostor")
                        self.assertNotEqual(matches[0].version, "99.0")

    def test_directory_has_one_compact_line_per_playbook(self) -> None:
        directory = self.reg.format_directory_for_prompt()
        lines = directory.splitlines()
        specs = {spec.name: spec for spec in self.reg.list_specs()}
        for name, tags in EXPECTED_TAGS.items():
            with self.subTest(playbook=name):
                spec = specs[name]
                self.assertTrue(spec.description)
                self.assertNotIn("\n", spec.description)
                self.assertLessEqual(len(spec.description), 120)
                matches = [line for line in lines if line.startswith(f"- `{name}`:")]
                self.assertEqual(matches, [f"- `{name}`: {spec.description}"])
                self.assertNotIn(spec.usage_hint, directory)
                for kind, _attrs in tags:
                    self.assertNotIn("[" + kind, directory)

    def test_instructions_return_full_exact_syntax(self) -> None:
        specs = {spec.name: spec for spec in self.reg.list_specs()}
        for name, tags in EXPECTED_TAGS.items():
            with self.subTest(playbook=name):
                result = self.reg.get_tool_instructions(name)
                self.assertTrue(result["ok"], result)
                self.assertEqual(result["tool"], name)
                self.assertTrue(result["usage_hint"])
                self.assertEqual(result["usage_hint"], specs[name].usage_hint)
                lines = result["usage_hint"].splitlines()
                for kind, attrs in tags:
                    self.assertEqual(lines.count(render_tag(kind, attrs)), 1, kind)

    def test_approval_notes_are_present(self) -> None:
        repo = self.reg.get_tool_instructions("repo_workflow")["usage_hint"]
        self.assertIn("dry-run only", repo)
        self.assertIn("requires explicit user approval", repo)
        email = self.reg.get_tool_instructions("email_workflow")["usage_hint"]
        self.assertIn(
            "External sends require explicit user confirmation unless sending to self.",
            email,
        )

    def test_release_validation_is_safe_prose(self) -> None:
        result = self.reg.get_tool_instructions("release_validation")
        self.assertTrue(result["ok"], result)
        text = result["usage_hint"]
        self.assertTrue(text.strip())
        self.assertIn("owner", text.lower())
        self.assertIn("review", text.lower())
        self.assertRegex(text.lower(), r"\blocal(?:ly)?\b")
        self.assertRegex(text.lower(), r"\b(?:validat\w*|checks?|tests?)\b")
        self.assertNotIn("[", text)
        self.assertNotIn("]", text)
        self.assertNotIn("`", text)
        for pattern in (
            r"\be\s*:",
            r"\bgit\b",
            r"\bgithub\b",
            r"\bgh(?:\.exe)?\s",
            r"\bpush(?:es|ed|ing)?\b",
            r"\b(?:copy|xcopy|robocopy)\s+\S+\s+\S+:",
            r"\b(?:build_release|palace_release_sync|palace_promote)\b",
            r"\b(?:create|publish|upload|deploy)\s+(?:a\s+|the\s+)?release\b",
            r"\brelease\s+(?:create|publish|upload|edit|delete)\b",
            r"\b(?:set-content|add-content|out-file|copy-item|move-item)\b",
            r"(?m)^\s*(?:\$|>|PS>)\s+\S+",
        ):
            with self.subTest(pattern=pattern):
                self.assertIsNone(re.search(pattern, text, re.IGNORECASE))

if __name__ == "__main__":
    unittest.main(verbosity=2)