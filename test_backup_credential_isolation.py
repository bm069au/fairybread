import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from backup_service import (
    create_full_backup_zip,
    inspect_backup_zip,
    restore_full_backup_zip,
)
from credential_store import CredentialStore
from palace_config import get_appdata_root


class BackupCredentialIsolationTests(unittest.TestCase):
    PASSWORD = "Synthetic-Backup-Password-123!"
    VAULT = "vault/credentials.vault.enc"

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

        environment = patch.dict(
            os.environ,
            {"LOCALAPPDATA": str(self.root)},
        )
        environment.start()
        self.addCleanup(environment.stop)

        # Create all source files under the real AppData root so
        # create_full_backup_zip can discover them with its default helpers.
        self.appdata = get_appdata_root()
        self.appdata.mkdir(parents=True, exist_ok=True)

        self.config = self.appdata / "palace_config.json"
        self.config.write_text(
            json.dumps({
                "private": "DO_NOT_EXPORT_CONFIGURATION",
                "theme": "synthetic-theme",
            }),
            encoding="utf-8",
        )

        themes = self.appdata / "themes"
        themes.mkdir()
        for index in range(19):
            (themes / f"theme_{index}.json").write_text(
                json.dumps({"private_theme": f"synthetic-theme-{index}"}),
                encoding="utf-8",
            )

        self.expected_keys = {
            "anthropic": "synthetic-anthropic-secret",
            "xai": "synthetic-xai-secret",
            "irc:rizon_creds": "synthetic-irc-secret",
        }
        store = CredentialStore(path=self.appdata / "credentials.json")
        for provider, secret in self.expected_keys.items():
            store.set_api_key(provider, secret)

        self.destination = self.root / "destination"
        self.destination.mkdir()
        self.archive = self.root / "keys.zip"

    def export_keys_only(self):
        return create_full_backup_zip(
            self.archive,
            config_path=self.config,
            include_memory=False,
            include_settings=False,
            include_generated_images=False,
            include_credentials=True,
            backup_password=self.PASSWORD,
        )

    def test_keys_only_archive_contains_exactly_manifest_and_vault(self):
        manifest = self.export_keys_only()

        self.assertTrue(manifest.get("password_protected"))
        self.assertTrue(self.archive.is_file())

        with zipfile.ZipFile(self.archive) as archive:
            self.assertCountEqual(
                archive.namelist(),
                ["manifest.json", self.VAULT],
            )
            self.assertEqual(len(archive.infolist()), 2)

            metadata = archive.read("manifest.json")
            self.assertIsInstance(json.loads(metadata), dict)
            encrypted = archive.read(self.VAULT)
            self.assertTrue(encrypted)

            for secret in self.expected_keys.values():
                self.assertNotIn(secret.encode("utf-8"), metadata)
                self.assertNotIn(secret.encode("utf-8"), encrypted)

            self.assertNotIn(b"DO_NOT_EXPORT_CONFIGURATION", metadata)
            self.assertNotIn(b"DO_NOT_EXPORT_CONFIGURATION", encrypted)
            self.assertNotIn(b"config/palace_config.json", metadata)
            self.assertNotIn(b"appdata/themes/", metadata)

            from backup_service import decrypt_vault_payload

            payload = decrypt_vault_payload(encrypted, self.PASSWORD)
            self.assertEqual(payload.get("api_keys"), self.expected_keys)
            self.assertNotIn("config_snapshot", payload)
            self.assertNotIn("email_password", payload)
            self.assertNotIn("settings", payload)
            self.assertNotIn("themes", payload)
            self.assertNotIn(
                "DO_NOT_EXPORT_CONFIGURATION",
                json.dumps(payload),
            )

    def test_keys_only_archive_can_be_inspected_without_settings(self):
        self.export_keys_only()
        original = self.archive.read_bytes()

        inspection = inspect_backup_zip(self.archive)

        self.assertIsNotNone(inspection)
        self.assertTrue(inspection.get("has_credentials"))
        self.assertTrue(inspection.get("password_protected"))
        self.assertFalse(inspection.get("has_settings"))
        self.assertFalse(inspection.get("has_memory"))
        self.assertFalse(inspection.get("included_settings"))
        self.assertFalse(inspection.get("included_memory"))
        self.assertEqual(self.archive.read_bytes(), original)

    def test_keys_only_explicit_credential_exclusion_is_respected(self):
        self.export_keys_only()
        target = self.destination / "credentials.json"
        config = self.destination / "palace_config.json"
        CredentialStore(path=target).set_api_key(
            "gemini", "synthetic-preserved-gemini"
        )
        original = target.read_bytes()

        report = restore_full_backup_zip(
            self.archive,
            config_path=config,
            appdata_root=self.destination,
            restore_memory=False,
            restore_settings=False,
            restore_credentials=False,
        )

        self.assertFalse(report["password_unlocked"])
        self.assertEqual(report["restored_keys_count"], 0)
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(config.exists())

    def test_keys_only_wrong_password_does_not_modify_credentials(self):
        self.export_keys_only()
        target = self.destination / "credentials.json"
        config = self.destination / "palace_config.json"
        CredentialStore(path=target).set_api_key(
            "gemini", "synthetic-preserved-gemini"
        )
        original = target.read_bytes()

        with self.assertRaises((PermissionError, ValueError, RuntimeError)):
            restore_full_backup_zip(
                self.archive,
                config_path=config,
                appdata_root=self.destination,
                backup_password="synthetic-incorrect-password",
                restore_memory=False,
                restore_settings=False,
                restore_credentials=True,
            )

        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(config.exists())
        self.assertFalse((self.destination / "themes").exists())

    def test_keys_only_restore_preserves_existing_credentials_and_config(self):
        self.export_keys_only()

        target = self.destination / "credentials.json"
        CredentialStore(path=target).set_api_key(
            "gemini", "synthetic-existing-gemini"
        )

        config = self.destination / "palace_config.json"
        config.write_text(
            '{"keep":true,"theme":"destination-theme"}',
            encoding="utf-8",
        )
        original_config = config.read_bytes()

        report = restore_full_backup_zip(
            self.archive,
            config_path=config,
            appdata_root=self.destination,
            backup_password=self.PASSWORD,
            restore_memory=False,
            restore_settings=False,
        )

        self.assertTrue(report["password_unlocked"])
        self.assertEqual(
            report["restored_keys_count"], len(self.expected_keys)
        )
        self.assertCountEqual(
            report["restored_key_providers"],
            self.expected_keys.keys(),
        )
        self.assertEqual(report["restored_settings_files"], 0)
        self.assertEqual(report["restored_memory_files"], 0)
        self.assertFalse(report["email_password_restored"])

        restored = CredentialStore(path=target)
        for provider, secret in self.expected_keys.items():
            self.assertEqual(restored.get_api_key(provider), secret)
        self.assertEqual(
            restored.get_api_key("gemini"),
            "synthetic-existing-gemini",
        )
        self.assertEqual(config.read_bytes(), original_config)
        self.assertFalse((self.destination / "themes").exists())

    def test_keys_only_restore_does_not_create_missing_config(self):
        self.export_keys_only()
        config = self.destination / "palace_config.json"

        report = restore_full_backup_zip(
            self.archive,
            config_path=config,
            appdata_root=self.destination,
            backup_password=self.PASSWORD,
            restore_memory=False,
            restore_settings=False,
        )

        self.assertEqual(
            report["restored_keys_count"], len(self.expected_keys)
        )
        self.assertFalse(config.exists())
        self.assertFalse((self.destination / "themes").exists())

        restored = CredentialStore(
            path=self.destination / "credentials.json"
        )
        for provider, secret in self.expected_keys.items():
            self.assertEqual(restored.get_api_key(provider), secret)

    def test_settings_without_credentials_does_not_export_vault(self):
        create_full_backup_zip(
            self.archive,
            config_path=self.config,
            include_memory=False,
            include_settings=True,
            include_generated_images=False,
            include_credentials=False,
            backup_password=self.PASSWORD,
        )

        with zipfile.ZipFile(self.archive) as archive:
            names = archive.namelist()
            self.assertIn("manifest.json", names)
            self.assertIn("config/palace_config.json", names)
            self.assertNotIn(self.VAULT, names)
            self.assertNotIn("appdata/credentials.json", names)
            self.assertNotIn("credentials.json", names)


class LegacyCredentialMergeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

        environment = patch.dict(
            os.environ,
            {"LOCALAPPDATA": str(self.root)},
        )
        environment.start()
        self.addCleanup(environment.stop)

        self.current = self.root / "Fairybread" / "credentials.json"
        self.legacy = self.root / "Palace" / "credentials.json"

    @staticmethod
    def write_credentials(path, providers):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps({
                "providers": {
                    provider: {"api_key": secret}
                    for provider, secret in providers.items()
                }
            }),
            encoding="utf-8",
        )

    def assert_credentials(self, store, expected):
        for provider, secret in expected.items():
            with self.subTest(provider=provider):
                self.assertEqual(store.get_api_key(provider), secret)

    def test_default_store_uses_fairybread_directory(self):
        self.write_credentials(
            self.current,
            {"anthropic": "synthetic-current-anthropic"},
        )

        self.assertEqual(get_appdata_root(), self.current.parent)

        store = CredentialStore()
        self.assertEqual(
            store.get_api_key("anthropic"),
            "synthetic-current-anthropic",
        )
        store.set_api_key("xai", "synthetic-current-xai")

        canonical = CredentialStore(path=self.current)
        self.assertEqual(
            canonical.get_api_key("xai"),
            "synthetic-current-xai",
        )
        self.assertFalse(self.legacy.exists())

    def test_legacy_only_credentials_migrate_to_fairybread(self):
        expected = {
            "gemini": "synthetic-legacy-gemini",
            "groq": "synthetic-legacy-groq",
        }
        self.write_credentials(self.legacy, expected)

        store = CredentialStore()
        self.assert_credentials(store, expected)

        self.assertTrue(self.current.is_file())
        self.assert_credentials(
            CredentialStore(path=self.current),
            expected,
        )

    def test_merge_preserves_canonical_conflicts_and_newer_providers(self):
        current = {
            "anthropic": "synthetic-new-anthropic",
            "xai": "synthetic-new-xai",
            "irc:rizon_creds": "synthetic-new-irc",
            "gemini": "synthetic-new-gemini",
        }
        legacy = {
            "gemini": "synthetic-old-gemini",
            "groq": "synthetic-legacy-groq",
            "openai": "synthetic-legacy-openai",
        }

        self.write_credentials(self.current, current)
        self.write_credentials(self.legacy, legacy)

        expected = dict(legacy)
        expected.update(current)

        store = CredentialStore()
        self.assert_credentials(store, expected)
        self.assert_credentials(
            CredentialStore(path=self.current),
            expected,
        )

    def test_merge_is_idempotent_and_preserves_later_updates(self):
        self.write_credentials(
            self.current,
            {"anthropic": "synthetic-current-anthropic"},
        )
        self.write_credentials(
            self.legacy,
            {
                "groq": "synthetic-old-groq",
                "xai": "synthetic-old-xai",
            },
        )

        first = CredentialStore()
        self.assertEqual(
            first.get_api_key("groq"),
            "synthetic-old-groq",
        )
        first.set_api_key("groq", "synthetic-updated-groq")
        first.set_api_key("irc:rizon_creds", "synthetic-added-irc")

        expected = {
            "anthropic": "synthetic-current-anthropic",
            "groq": "synthetic-updated-groq",
            "xai": "synthetic-old-xai",
            "irc:rizon_creds": "synthetic-added-irc",
        }

        self.assert_credentials(CredentialStore(), expected)
        self.assert_credentials(CredentialStore(), expected)
        self.assert_credentials(
            CredentialStore(path=self.current),
            expected,
        )

    def test_explicit_custom_store_does_not_import_live_credentials(self):
        self.write_credentials(
            self.current,
            {"anthropic": "synthetic-current-anthropic"},
        )
        self.write_credentials(
            self.legacy,
            {"groq": "synthetic-legacy-groq"},
        )
        custom = self.root / "isolated" / "credentials.json"
        self.write_credentials(
            custom,
            {"gemini": "synthetic-isolated-gemini"},
        )

        original_current = self.current.read_bytes()
        original_legacy = self.legacy.read_bytes()

        isolated = CredentialStore(path=custom)
        self.assertEqual(
            isolated.get_api_key("gemini"),
            "synthetic-isolated-gemini",
        )
        self.assertIsNone(isolated.get_api_key("anthropic"))
        self.assertIsNone(isolated.get_api_key("groq"))

        isolated.set_api_key("xai", "synthetic-isolated-xai")

        self.assertEqual(self.current.read_bytes(), original_current)
        self.assertEqual(self.legacy.read_bytes(), original_legacy)


class OuroborosAndParkedChainRegressionTests(unittest.TestCase):
    def test_security_gate_allows_credential_modules_but_blocks_other_files(self):
        from palace_ouroboros import _find_forbidden_stage_token

        self.assertIsNone(
            _find_forbidden_stage_token("backup_service.py", "email_plain_pw = dpapi_decrypt(val)")
        )
        self.assertIsNone(
            _find_forbidden_stage_token("credential_store.py", "p = VAULT_CREDENTIALS_PATH; dpapi_decrypt(x)")
        )
        self.assertEqual(
            _find_forbidden_stage_token("palace_gui.py", "leak = dpapi_decrypt(val)"),
            "dpapi_decrypt",
        )
        self.assertEqual(
            _find_forbidden_stage_token("palace_gui.py", "leak = VAULT_CREDENTIALS_PATH"),
            "VAULT_CREDENTIALS_PATH",
        )
        self.assertEqual(
            _find_forbidden_stage_token("backup_service.py", "eval('1+1')"),
            "eval(",
        )

    def test_multi_hop_continuation_clears_entire_parked_ancestor_chain(self):
        import parked_work_service as work

        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "parked_work"
            root.mkdir(parents=True, exist_ok=True)
            with patch.object(work, "_root", return_value=root):
                pass1 = work.begin_job("Pass 1 multi-file fix", target="fairybread")
                self.assertTrue(work.park_job(pass1, "Partial apply pass 1"))
                self.assertEqual(work.counts(), (1, 1))

                pass2 = work.begin_job("Pass 2 continuation", target="fairybread", retry_of=pass1)
                self.assertTrue(work.park_job(pass2, "Partial apply pass 2"))
                self.assertEqual(work.counts(), (2, 2))

                pass3 = work.begin_job("Pass 3 final verification", target="fairybread", retry_of=pass2)
                self.assertTrue(work.complete_job(pass3, verified=True))
                self.assertEqual(work.counts(), (0, 0))


if __name__ == "__main__":
    unittest.main()