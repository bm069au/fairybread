"""Offline regression tests for GitHub source discovery."""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import github_tool_source as source

class GithubToolSourceTests(unittest.TestCase):
    def setUp(self):
        self.revision = "a" * 40
        self.tree_sha = "b" * 40
        self.data = b"def inspect(value):\n    return len(value)\n"
        header = b"blob " + str(len(self.data)).encode("ascii") + b"\0"
        self.blob_sha = hashlib.sha1(header + self.data).hexdigest()
        self.candidate = source.SourceCandidate(
            "example/tool",
            self.revision,
            "Python",
            "MIT",
            25,
        )

    def fetch(self, endpoint):
        if endpoint.startswith("/search/repositories?"):
            return {
                "items": [{
                    "full_name": "example/tool",
                    "private": False,
                    "archived": False,
                    "disabled": False,
                    "fork": False,
                    "default_branch": "main",
                    "language": "Python",
                    "license": {"spdx_id": "MIT"},
                    "stargazers_count": 25,
                }]
            }
        if endpoint == "/repos/example/tool/commits/main":
            return {"sha": self.revision}
        if endpoint == "/repos/example/tool/git/commits/" + self.revision:
            return {
                "sha": self.revision,
                "tree": {"sha": self.tree_sha},
            }
        if endpoint.endswith("/git/trees/" + self.tree_sha + "?recursive=1"):
            return {
                "sha": self.tree_sha,
                "truncated": False,
                "tree": [{
                    "path": "src/tool.py",
                    "type": "blob",
                    "mode": "100644",
                    "sha": self.blob_sha,
                    "size": len(self.data),
                }],
            }
        if endpoint.endswith("/git/blobs/" + self.blob_sha):
            return {
                "sha": self.blob_sha,
                "encoding": "base64",
                "content": base64.b64encode(self.data).decode("ascii"),
            }
        raise AssertionError(endpoint)

    def test_search_pins_revision(self):
        results = source.search_github("file inspection", fetch=self.fetch)
        self.assertEqual(results, [self.candidate])
        self.assertFalse(results[0].compact()["execution_approved"])

    def test_missing_capability_rejected_before_network(self):
        fetch = Mock()
        with self.assertRaises(source.SourceDiscoveryError):
            source.search_github("", fetch=fetch)
        fetch.assert_not_called()

    def test_invalid_repository_identifiers(self):
        for value in (
            "../tool",
            "example/..",
            "https://other.example/tool",
            "example/tool/extra",
            "example/tool?token=secret",
        ):
            with self.subTest(value=value):
                with self.assertRaises(source.SourceDiscoveryError):
                    source._repository(value)

    def test_mutable_revision_rejected(self):
        with self.assertRaises(source.SourceDiscoveryError):
            source._revision("main")

    def test_source_path_traversal_rejected(self):
        for value in (
            "../escape.py",
            "/absolute.py",
            "src/../../escape.py",
            "C:\\escape.py",
            "src/file.py:stream",
            "src/tool.exe",
        ):
            with self.subTest(value=value):
                with self.assertRaises(source.SourceDiscoveryError):
                    source._source_path(value)

    def test_quarantine_is_inert_and_unapproved(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(source, "_data_root", return_value=Path(directory)):
                with patch("subprocess.Popen") as process:
                    result = source.quarantine_source(
                        self.candidate, fetch=self.fetch
                    )
                    process.assert_not_called()

            self.assertEqual(result["state"], "quarantined")
            self.assertFalse(result["execution_approved"])
            self.assertFalse(result["build_approved"])
            files = list(Path(directory).rglob("*"))
            self.assertFalse(any(item.suffix == ".py" for item in files))
            packages = [item for item in files if item.suffix == ".json"]
            self.assertEqual(len(packages), 1)
            raw = packages[0].read_bytes()
            self.assertEqual(
                hashlib.sha256(raw).hexdigest(),
                result["package_sha256"],
            )
            package = json.loads(raw)
            self.assertEqual(package["security_review"], "pending")
            recovered = base64.b64decode(
                package["sources"][0]["source_base64"]
            )
            self.assertEqual(recovered, self.data)

    def test_quarantine_to_static_candidate_construction(self):
        import quarantined_tool_builder as builder

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(source, "_data_root", return_value=Path(directory)):
                result = source.quarantine_source(
                    self.candidate, fetch=self.fetch
                )

            packages = list(Path(directory).rglob("*.json"))
            self.assertEqual(len(packages), 1)
            original = packages[0].read_bytes()

            with patch("subprocess.Popen") as process:
                report = builder.construct_candidates(
                    original, result["package_sha256"]
                )
                process.assert_not_called()

            self.assertEqual(report["candidate_count"], 1)
            self.assertEqual(
                report["candidates"][0]["entry_point"],
                "inspect",
            )
            self.assertEqual(report["state"], "quarantined")
            self.assertEqual(report["security_review"], "pending")
            self.assertEqual(report["runtime_validation"], "not_run")
            self.assertFalse(report["execution_approved"])
            self.assertFalse(report["build_approved"])
            self.assertFalse(report["registration_approved"])
            self.assertEqual(packages[0].read_bytes(), original)
            self.assertFalse(any(Path(directory).rglob("*.py")))

    def test_corrupt_blob_rejected(self):
        def corrupt(endpoint):
            result = self.fetch(endpoint)
            if "/git/blobs/" in endpoint:
                result["content"] = base64.b64encode(
                    b"x" * len(self.data)
                ).decode("ascii")
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.quarantine_source(self.candidate, fetch=corrupt)

    def test_truncated_tree_rejected(self):
        def truncated(endpoint):
            result = self.fetch(endpoint)
            if "/git/trees/" in endpoint:
                result["truncated"] = True
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.inspect_source_tree(self.candidate, fetch=truncated)

    def test_symlinks_rejected(self):
        def symlink(endpoint):
            result = self.fetch(endpoint)
            if "/git/trees/" in endpoint:
                result["tree"][0]["mode"] = "120000"
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.inspect_source_tree(self.candidate, fetch=symlink)

    def test_submodules_rejected(self):
        def submodule(endpoint):
            result = self.fetch(endpoint)
            if "/git/trees/" in endpoint:
                result["tree"][0]["type"] = "commit"
                result["tree"][0]["mode"] = "160000"
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.inspect_source_tree(self.candidate, fetch=submodule)

    def test_oversized_source_rejected(self):
        def oversized(endpoint):
            result = self.fetch(endpoint)
            if "/git/trees/" in endpoint:
                result["tree"][0]["size"] = source.MAX_SOURCE_BYTES + 1
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.inspect_source_tree(self.candidate, fetch=oversized)

    def test_private_repository_excluded(self):
        def private(endpoint):
            result = self.fetch(endpoint)
            if "/search/" in endpoint:
                result["items"][0]["private"] = True
            return result

        self.assertEqual(
            source.search_github("inspection", fetch=private),
            [],
        )

    def test_revision_mismatch_rejected(self):
        def mismatch(endpoint):
            result = self.fetch(endpoint)
            if "/git/commits/" in endpoint:
                result["sha"] = "c" * 40
            return result

        with self.assertRaises(source.SourceDiscoveryError):
            source.inspect_source_tree(self.candidate, fetch=mismatch)

    def test_compact_metadata_does_not_include_source(self):
        metadata = self.candidate.compact()
        self.assertNotIn("sources", metadata)
        self.assertNotIn("source_base64", metadata)
        self.assertNotIn("usage_hint", metadata)

if __name__ == "__main__":
    unittest.main()