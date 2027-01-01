import unittest
from pathlib import Path
from unittest.mock import patch

import build_release
from palace_config import bump_minor_letter_version, version_to_windows_4part

class VersionBumpTests(unittest.TestCase):
    def test_three_part_1x_versions_bump_numeric_patch(self):
        cases = {
            "1.0.1": "1.0.2",
            "1.0.2": "1.0.3",
            "1.0.9": "1.0.10",
            "1.2.9": "1.2.10",
            "v1.0.1": "1.0.2",
        }
        for current, expected in cases.items():
            with self.subTest(current=current):
                self.assertEqual(bump_minor_letter_version(current), expected)

    def test_legacy_0x_versions_keep_letter_bumps(self):
        cases = {
            "0.9.1": "0.9.1a",
            "0.9.1a": "0.9.1b",
            "0.9.1Z": "0.9.2A",
        }
        for current, expected in cases.items():
            with self.subTest(current=current):
                self.assertEqual(bump_minor_letter_version(current), expected)

    def test_bumped_version_has_zero_windows_revision(self):
        for current, expected in {"1.0.1": "1.0.2.0", "1.0.9": "1.0.10.0"}.items():
            with self.subTest(current=current):
                bumped = bump_minor_letter_version(current)
                self.assertEqual(version_to_windows_4part(bumped), expected)

class MsixStoreVersionTests(unittest.TestCase):
    def test_accepts_zero_revision(self):
        for version in ("1.0.1.0", "1.0.10.0"):
            with self.subTest(version=version):
                build_release.validate_msix_store_version(version)

    def test_rejects_noncompliant_versions(self):
        for version in ("1.0.1.1", "1.0.1.10", "1.0.0", "1.0.1.a", ""):
            with self.subTest(version=version):
                with self.assertRaises(ValueError):
                    build_release.validate_msix_store_version(version)

    def test_build_stops_before_staging_or_makeappx(self):
        unused = Path("unused")
        with patch.object(build_release, "FAIRYBREAD_WINDOWS_VERSION", "1.0.1.1"), \
                patch.object(build_release.shutil, "rmtree") as rmtree, \
                patch.object(build_release.shutil, "copytree") as copytree, \
                patch.object(build_release.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "Revision"):
                build_release.build_msix_package(
                    makeappx_exe=unused,
                    app_dir=unused,
                    dist_dir=unused,
                    venv_python=unused,
                    private_pem=b"",
                    public_key_b64="",
                )
        rmtree.assert_not_called()
        copytree.assert_not_called()
        run.assert_not_called()

if __name__ == "__main__":
    unittest.main()