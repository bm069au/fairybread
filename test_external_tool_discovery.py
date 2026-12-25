"""Regression tests for Fairybread external tool discovery."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import external_tool_discovery as discovery

class ExternalToolDiscoveryTests(unittest.TestCase):

    def test_catalogue_has_unique_identifiers(self):
        identifiers = [
            tool.tool_id for tool in discovery.CATALOGUE
        ]
        self.assertTrue(identifiers)
        self.assertEqual(len(identifiers), len(set(identifiers)))

    def test_catalogue_has_upstream_references(self):
        for tool in discovery.CATALOGUE:
            with self.subTest(tool=tool.tool_id):
                self.assertTrue(tool.repository.startswith("https://"))
                self.assertTrue(tool.homepage.startswith("https://"))
                self.assertTrue(tool.download_url.startswith("https://"))
                self.assertTrue(tool.license_url.startswith("https://"))
                self.assertTrue(tool.executables)

    def test_tools_are_not_bundled(self):
        for tool in discovery.CATALOGUE:
            metadata = tool.metadata()
            self.assertFalse(metadata["bundled"])
            self.assertEqual(
                metadata["installation_scope"],
                "user_managed",
            )
            self.assertTrue(metadata["license_review_required"])

    def test_case_insensitive_search(self):
        matches = discovery.search_tools("FFMPEG")
        self.assertIn("ffmpeg", {item.tool_id for item in matches})

    def test_multi_keyword_search(self):
        matches = discovery.search_tools("video conversion")
        self.assertIn("ffmpeg", {item.tool_id for item in matches})

    def test_category_filter(self):
        matches = discovery.search_tools(category="local_ai")
        self.assertTrue(matches)
        self.assertTrue(
            all(tool.category == "local_ai" for tool in matches)
        )

    def test_unknown_tool_returns_none(self):
        self.assertIsNone(
            discovery.get_tool("nonexistent_fairybread_tool")
        )

    def test_missing_executable_is_not_an_error(self):
        tool = discovery.get_tool("git")
        self.assertIsNotNone(tool)
        result = discovery.detect_local_tool(
            tool,
            finder=lambda name: None,
        )
        self.assertFalse(result["detected"])
        self.assertEqual(result["candidates"], [])

    def test_detected_executable_is_not_approved(self):
        tool = discovery.get_tool("git")
        self.assertIsNotNone(tool)
        candidate = str(Path.cwd() / "example-bin" / "git")
        result = discovery.detect_local_tool(
            tool,
            finder=lambda name: candidate,
        )
        self.assertTrue(result["detected"])
        self.assertFalse(result["trusted"])
        self.assertFalse(result["execution_approved"])
        self.assertEqual(result["candidates"][0]["path"], candidate)

    def test_relative_candidates_are_not_accepted(self):
        tool = discovery.get_tool("git")
        self.assertIsNotNone(tool)
        result = discovery.detect_local_tool(
            tool,
            finder=lambda name: "relative/git",
        )
        self.assertFalse(result["detected"])

    def test_lookup_failure_is_isolated(self):
        finder = Mock(side_effect=OSError("lookup unavailable"))
        results = discovery.discover_tools(finder=finder)
        self.assertTrue(results)
        self.assertTrue(
            all(not entry["local"]["detected"] for entry in results)
        )

    def test_metadata_only_skips_local_lookup(self):
        finder = Mock()
        results = discovery.discover_tools(
            include_local=False,
            finder=finder,
        )
        finder.assert_not_called()
        self.assertTrue(
            all("local" not in entry for entry in results)
        )

    def test_discovery_results_are_json_serializable(self):
        results = discovery.discover_tools(
            finder=lambda name: None,
        )
        encoded = json.dumps(results)
        self.assertEqual(len(json.loads(encoded)), len(results))

    def test_discovery_does_not_execute_or_download(self):
        with patch("subprocess.Popen") as popen, \
                patch("urllib.request.urlopen") as urlopen, \
                patch("urllib.request.urlretrieve") as retrieve:
            results = discovery.discover_tools(
                finder=lambda name: None,
            )
            self.assertTrue(results)
            popen.assert_not_called()
            urlopen.assert_not_called()
            retrieve.assert_not_called()

    def test_categories_are_sorted_and_unique(self):
        categories = discovery.list_categories()
        self.assertEqual(categories, tuple(sorted(set(categories))))

    def test_empty_search_result(self):
        self.assertEqual(
            discovery.search_tools("zzzz_no_such_tool_62839"),
            [],
        )

if __name__ == "__main__":
    unittest.main()