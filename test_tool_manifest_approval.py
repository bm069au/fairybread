"""Regression tests for pinned tool manifest approval checks."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tool_registry import (
    TRUST_LOCAL_USER,
    TRUST_QUARANTINED,
    ToolRegistry,
    ToolSpec,
    sha256_file,
)

class ToolManifestApprovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)

        # Approval checks hash this fixture; they never execute it.
        executable = root / "executable.fixture"
        executable.write_bytes(b"fixture")
        self.manifest = root / "manifest.json"
        self.manifest.write_text("{}", encoding="utf-8")

        self.spec = ToolSpec(
            name="fixture_tool",
            origin="local_manifest",
            version="1",
            trust_kind=TRUST_LOCAL_USER,
            executable=str(executable),
            manifest_path=str(self.manifest),
        )
        self.approval = {
            "executable_sha256": sha256_file(executable),
            "manifest_sha256": sha256_file(self.manifest),
        }
        self.approvals_path = root / "tool_approvals.json"
        self.save_approval()
        with patch.object(ToolRegistry, "_register_builtins"):
            self.registry = ToolRegistry(data_root=root)

    def save_approval(self):
        self.approvals_path.write_text(
            json.dumps({self.spec.name: self.approval}),
            encoding="utf-8",
        )

    def test_intact_pinned_manifest_is_accepted(self):
        self.assertEqual(self.registry.verify_approval(self.spec), (True, ""))

    def test_deleted_pinned_manifest_is_denied(self):
        self.manifest.unlink()
        ok, reason = self.registry.broker.authorize(self.spec)
        self.assertFalse(ok)
        self.assertEqual(reason, "Approved manifest missing.")
        self.assertEqual(self.spec.status, "missing")
        self.assertEqual(self.spec.trust_kind, TRUST_QUARANTINED)

    def test_missing_manifest_path_is_denied_when_pinned(self):
        self.spec.manifest_path = ""
        self.assertFalse(self.registry.verify_approval(self.spec)[0])

    def test_changed_pinned_manifest_is_denied(self):
        self.manifest.write_text('{"changed": true}', encoding="utf-8")
        ok, reason = self.registry.broker.authorize(self.spec)
        self.assertFalse(ok)
        self.assertEqual(reason, "Manifest changed since approval.")
        self.assertEqual(self.spec.status, "changed")
        self.assertEqual(self.spec.trust_kind, TRUST_QUARANTINED)

    def test_legacy_approval_without_manifest_pin_is_accepted(self):
        del self.approval["manifest_sha256"]
        self.save_approval()
        self.manifest.unlink()
        self.assertEqual(self.registry.verify_approval(self.spec), (True, ""))