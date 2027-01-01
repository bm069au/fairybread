"""Unit and offscreen GUI tests for Fairybread's 14-day trial & Ed25519 license enforcement."""
from __future__ import annotations

import base64
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519

from integrity_service import sign_bytes, verify_bytes
import license_service

def _make_ephemeral_keypair() -> tuple[bytes, str]:
    """Create an in-memory Ed25519 keypair matching integrity_service's public-key format."""
    priv = ed25519.Ed25519PrivateKey.generate()
    priv_pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    pub = priv.public_key()
    raw_b64 = base64.b64encode(
        pub.public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode("ascii")
    sig = sign_bytes(b"probe", priv_pem)
    if verify_bytes(b"probe", sig, raw_b64):
        return priv_pem, raw_b64

    spki_b64 = base64.b64encode(
        pub.public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
    ).decode("ascii")
    return priv_pem, spki_b64

def _mint_test_token(
    priv_pem: bytes,
    *,
    holder: str = "Alice Tester",
    email: str = "alice@example.com",
    users: int = 1,
    major: int = 1,
    products: list[str] | None = None,
    tier: str = "personal",
    key_id: str = "FB1-2026-TEST0001",
) -> str:
    prods = products or ["core"]
    prefix = "FBM1-" if prods == ["movie_maker"] else "FB1-"
    payload = {
        "email": email,
        "holder": holder,
        "issued": "2026-04-01",
        "key_id": key_id,
        "major": major,
        "products": prods,
        "tier": tier,
        "users": users,
    }
    payload_bytes = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    sig_std_b64 = sign_bytes(payload_bytes, priv_pem)
    sig_raw = base64.b64decode(sig_std_b64)
    p_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    s_b64 = base64.urlsafe_b64encode(sig_raw).decode("ascii").rstrip("=")
    return f"{prefix}{p_b64}.{s_b64}"

class TestLicenseServiceTrialAndActivation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store_path = Path(self._tmpdir.name) / "license.json"
        self.priv_pem, self.pub_b64 = _make_ephemeral_keypair()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_fresh_empty_keyring_starts_14_day_trial_without_beta_exemption(self) -> None:
        for ver in ("0.991", "1.0.0"):
            status = license_service.get_license_status(
                version_str=ver,
                store_path=self.store_path,
                public_b64=self.pub_b64,
            )
            self.assertEqual(status["core_state"], "unlicensed_trial")
            self.assertFalse(status["is_licensed"])
            self.assertFalse(status["trial_expired"])
            self.assertFalse(status["is_workspace_locked"])
            self.assertGreaterEqual(status["trial_days_remaining"], 1)
            self.assertLessEqual(status["trial_days_remaining"], 14)
            self.assertIn("Unlicensed copy", status["status_bar_license_text"])

    def test_ensure_trial_started_persists_and_preserves_first_seen_date(self) -> None:
        started = license_service.ensure_trial_started(
            store_path=self.store_path,
            today_str="2026-04-01",
        )
        self.assertEqual(started, "2026-04-01")
        again = license_service.ensure_trial_started(
            store_path=self.store_path,
            today_str="2026-04-10",
        )
        self.assertEqual(again, "2026-04-01")
        loaded = license_service.load_keyring(store_path=self.store_path)
        self.assertEqual(loaded["first_seen_date"], "2026-04-01")

    def test_first_seen_14_or_more_days_ago_expires_and_locks_workspace(self) -> None:
        expired_start = (date.today() - timedelta(days=14)).isoformat()
        store = license_service.load_keyring(store_path=self.store_path)
        store["first_seen_date"] = expired_start
        license_service.save_keyring(store, store_path=self.store_path)

        status = license_service.get_license_status(
            version_str="0.991",
            store_path=self.store_path,
            public_b64=self.pub_b64,
        )
        self.assertEqual(status["core_state"], "trial_expired")
        self.assertFalse(status["is_licensed"])
        self.assertTrue(status["trial_expired"])
        self.assertEqual(status["trial_days_remaining"], 0)
        self.assertTrue(status["is_workspace_locked"])
        self.assertIn("Unlicensed copy", status["status_bar_license_text"])

    def test_active_days_over_14_expires_trial(self) -> None:
        store = license_service.load_keyring(store_path=self.store_path)
        today = date.today()
        store["first_seen_date"] = (today - timedelta(days=5)).isoformat()
        store["active_days"] = [
            (today - timedelta(days=i)).isoformat() for i in range(15)
        ]
        license_service.save_keyring(store, store_path=self.store_path)

        status = license_service.get_license_status(
            store_path=self.store_path,
            public_b64=self.pub_b64,
        )
        self.assertEqual(status["core_state"], "trial_expired")
        self.assertTrue(status["trial_expired"])
        self.assertTrue(status["is_workspace_locked"])

    def test_activating_minted_fb1_core_key_unlocks_and_clears_status_text(self) -> None:
        store = license_service.load_keyring(store_path=self.store_path)
        store["first_seen_date"] = (date.today() - timedelta(days=20)).isoformat()
        license_service.save_keyring(store, store_path=self.store_path)

        token = _mint_test_token(self.priv_pem, holder="Brett Supporter", major=1)
        verified = license_service.activate_license_key(
            token,
            public_b64=self.pub_b64,
            store_path=self.store_path,
        )
        self.assertEqual(verified["holder"], "Brett Supporter")

        status = license_service.get_license_status(
            version_str="1.2.0",
            store_path=self.store_path,
            public_b64=self.pub_b64,
        )
        self.assertEqual(status["core_state"], "licensed")
        self.assertTrue(status["is_licensed"])
        self.assertFalse(status["trial_expired"])
        self.assertEqual(status["trial_days_remaining"], 0)
        self.assertFalse(status["is_workspace_locked"])
        self.assertEqual(status["status_bar_license_text"], "")

    def test_owner_keygen_visible_identity_mint_verify_and_tamper_rejection(self) -> None:
        import owner_keygen

        token, payload = owner_keygen.mint_license_key(
            holder="Corvin Example",
            email="corvin.rtcm@gmail.com",
            private_pem=self.priv_pem,
        )
        self.assertTrue(token.startswith("FB1-[Corvin Example|corvin.rtcm@gmail.com]-"))
        self.assertEqual(payload["holder"], "Corvin Example")
        self.assertEqual(payload["email"], "corvin.rtcm@gmail.com")

        verified = license_service.verify_license_token(token, public_b64=self.pub_b64)
        self.assertEqual(verified["holder"], "Corvin Example")
        self.assertEqual(verified["email"], "corvin.rtcm@gmail.com")

        # Tampering with visible name or email must fail verification
        tampered_name = token.replace("Corvin Example", "Other Person", 1)
        with self.assertRaises(ValueError):
            license_service.verify_license_token(tampered_name, public_b64=self.pub_b64)

        tampered_email = token.replace("corvin.rtcm@gmail.com", "other@example.com", 1)
        with self.assertRaises(ValueError):
            license_service.verify_license_token(tampered_email, public_b64=self.pub_b64)

        # Stripping the visible tag falls back to legacy payload, OR if corrupted fails
        broken_tag = token.replace("]-", "", 1)
        with self.assertRaises(ValueError):
            license_service.verify_license_token(broken_tag, public_b64=self.pub_b64)

        # Activating via keyring works cleanly
        activated = license_service.activate_license_key(
            token,
            public_b64=self.pub_b64,
            store_path=self.store_path,
        )
        self.assertEqual(activated["holder"], "Corvin Example")

class TestPalaceGuiLicenseEnforcement(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.store_path = Path(self._tmpdir.name) / "license.json"
        self.priv_pem, self.pub_b64 = _make_ephemeral_keypair()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_offscreen_gui_badge_lockout_and_instant_unlock(self) -> None:
        from PySide6.QtWidgets import QApplication
        import palace_gui

        app = QApplication.instance() or QApplication([])
        with (
            patch("license_service.get_license_store_path", return_value=self.store_path),
            patch("license_service._resolve_public_key_b64", return_value=self.pub_b64),
        ):
            win = palace_gui.PalaceWindow(demo=False)
            try:
                win._enforce_licensing_in_tests = True
                license_service.ensure_trial_started(store_path=self.store_path)
                win._refresh_license_enforcement_state()

                self.assertTrue(hasattr(win, "unlicensed_status_btn"))
                self.assertFalse(win.unlicensed_status_btn.isHidden())
                self.assertIn("Unlicensed copy", win.unlicensed_status_btn.text())
                self.assertTrue(win.send_button.isEnabled())

                # Expire the 14-day trial and verify workspace lockout
                store = license_service.load_keyring(store_path=self.store_path)
                store["first_seen_date"] = (date.today() - timedelta(days=15)).isoformat()
                license_service.save_keyring(store, store_path=self.store_path)
                win._refresh_license_enforcement_state()

                self.assertFalse(win.unlicensed_status_btn.isHidden())
                self.assertIn("Unlicensed copy", win.unlicensed_status_btn.text())
                self.assertFalse(win.send_button.isEnabled())
                composer_locked = (not win.composer.isEnabled()) or win.composer.isReadOnly()
                self.assertTrue(composer_locked)

                # Activate a valid FB1- key and verify immediate unlock
                token = _mint_test_token(self.priv_pem, holder="Unlocked User", major=1)
                license_service.activate_license_key(
                    token,
                    public_b64=self.pub_b64,
                    store_path=self.store_path,
                )
                win._refresh_license_enforcement_state()

                self.assertTrue(win.unlicensed_status_btn.isHidden())
                self.assertTrue(win.send_button.isEnabled())
                self.assertTrue(win.composer.isEnabled())
                self.assertFalse(win.composer.isReadOnly())
            finally:
                win.close()
                app.processEvents()

if __name__ == "__main__":
    unittest.main()