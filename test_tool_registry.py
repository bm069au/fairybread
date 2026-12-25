"""Security and live end-to-end verification tests for tool_registry.py."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, r"C:\Palace_Live")

import idle_service
import tool_registry as tr


class ToolRegistrySecurityAndLiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self._tmp.name)
        self.tools_dir = self.tmp_path / "tools"
        self.tools_dir.mkdir(parents=True, exist_ok=True)
        self.reg = tr.ToolRegistry(data_root=self.tmp_path, tools_dir=self.tools_dir)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_1_m_drive_blocked(self) -> None:
        for bad in (r"M:\secret\file.txt", r"m:\BACK_UP E DRIVE", r"\\?\M:\test.py"):
            with self.assertRaises(PermissionError):
                tr.validate_safe_path(bad, write=False)

    def test_2_e_master_write_blocked(self) -> None:
        with self.assertRaises(PermissionError):
            tr.validate_safe_path(r"E:\Visual_studio\Palace\palace_gui.py", write=True)
        # Read-only validation on E: is permitted
        p = tr.validate_safe_path(r"E:\Visual_studio\Palace", write=False)
        self.assertTrue(p.exists())

    def test_3_modified_pinned_script_and_builtin_shadow_blocked(self) -> None:
        # Shadow built-in tool rejected
        shadow_mf = self.tools_dir / "shadow.json"
        shadow_mf.write_text(json.dumps({"name": "git_inspect", "executable": r"C:\Windows\System32\cmd.exe"}), encoding="utf-8")
        # Valid custom local script
        script = self.tmp_path / "my_tool.py"
        script.write_text("print('ok')\n", encoding="utf-8")
        custom_mf = self.tools_dir / "my_tool.json"
        custom_mf.write_text(json.dumps({
            "name": "my_custom_tool",
            "executable": sys.executable,
            "script_path": str(script),
            "description": "Test pinned tool",
        }), encoding="utf-8")
        self.reg.rescan()
        specs = {s.name: s for s in self.reg.list_specs()}
        # Built-in git_inspect remains built_in and not overwritten
        self.assertEqual(specs["git_inspect"].trust_kind, tr.TRUST_BUILT_IN)
        self.assertTrue(any("shadow-blocked" in n for n in specs))
        # Unapproved custom tool is quarantined
        self.assertEqual(specs["my_custom_tool"].status, "approval_required")
        ok, _msg = self.reg.approve_local_tool("my_custom_tool")
        self.assertTrue(ok)
        ok_auth, _ = self.reg.broker.authorize(specs["my_custom_tool"])
        self.assertTrue(ok_auth)
        # Tamper with pinned script -> immediately blocked as changed/quarantined
        script.write_text("print('tampered')\n", encoding="utf-8")
        ok_auth2, reason = self.reg.broker.authorize(specs["my_custom_tool"])
        self.assertFalse(ok_auth2)
        self.assertIn("changed", reason.lower())

    def test_4_git_disallowed_ops_blocked_and_readonly_allowed(self) -> None:
        for bad_q in ("push origin main", "reset --hard HEAD", "checkout main", "status --exec-path=C:\\evil", "branch -D old"):
            r = self.reg.execute("git_inspect", file_arg=r"E:\Visual_studio\Palace", query_arg=bad_q)
            self.assertFalse(r["ok"], f"Should have blocked: {bad_q}")
        ok_r = self.reg.execute("git_inspect", file_arg=r"E:\Visual_studio\Palace", query_arg="status --short")
        self.assertTrue(ok_r["ok"], f"git status failed: {ok_r}")
        log_r = self.reg.execute("git_inspect", file_arg=r"E:\Visual_studio\Palace", query_arg="log -n 1 --oneline")
        self.assertTrue(log_r["ok"], f"git log failed: {log_r}")

    def test_5_ssrf_blocked_and_public_https_allowed(self) -> None:
        # Private/SSRF targets must stay blocked even with allow_public
        for bad_url in ("http://169.254.169.254/latest/meta-data/", "http://192.168.1.1/", "file:///C:/Windows/win.ini"):
            r = self.reg.execute("web_fetch", query_arg=bad_url)
            self.assertFalse(r["ok"], f"Should have blocked SSRF: {bad_url}")
            rb = self.reg.execute("browser_preview", query_arg=bad_url)
            self.assertFalse(rb["ok"], f"Should have blocked browser SSRF: {bad_url}")
        # network_policy='deny' still blocks external URLs in PermissionBroker
        deny_spec = tr.ToolSpec(name="deny_net_test", origin="test", version="1.0", trust_kind=tr.TRUST_BUILT_IN, network_policy="deny")
        ok_d, reason_d = self.reg.broker.authorize(deny_spec, target_url="https://example.com/")
        self.assertFalse(ok_d)
        self.assertIn("blocked", reason_d.lower())

    def test_6_malformed_manifest_quarantined(self) -> None:
        bad_mf = self.tools_dir / "broken.json"
        bad_mf.write_text("{not valid json!!!", encoding="utf-8")
        self.reg.rescan()
        q = [s for s in self.reg.list_specs() if s.manifest_path == str(bad_mf)]
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0].trust_kind, tr.TRUST_QUARANTINED)
        self.assertFalse(q[0].enabled)

    def test_7_runaway_child_process_killed_on_timeout(self) -> None:
        rc, _out, _err, timed_out = tr.run_subprocess_bounded(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            timeout_sec=1,
        )
        self.assertTrue(timed_out)
        self.assertEqual(rc, -1)

    def test_8_tool_disabled_mid_turn_denied(self) -> None:
        self.assertTrue(self.reg.set_enabled("syntax_check", False))
        r = self.reg.execute("syntax_check", file_arg=r"C:\Palace_Live\tool_registry.py")
        self.assertFalse(r["ok"])
        self.assertIn("disabled", r["error"].lower())
        self.assertTrue(self.reg.set_enabled("syntax_check", True))

    def test_9_live_docs_tools_end_to_end(self) -> None:
        # syntax_check on tool_registry.py & docs\app.js
        r_py = self.reg.execute("syntax_check", file_arg=r"C:\Palace_Live\tool_registry.py")
        self.assertTrue(r_py["ok"], r_py)
        r_js = self.reg.execute("syntax_check", file_arg=r"C:\Palace_Live\docs\app.js")
        self.assertTrue(r_js["ok"], r_js)

        # media_inspect on fairybread_icon.png
        r_img = self.reg.execute("media_inspect", file_arg=r"C:\Palace_Live\docs\fairybread_icon.png")
        self.assertTrue(r_img["ok"], r_img)
        self.assertGreater(r_img.get("width", 0), 0)

        # web_validate on docs\index.html
        r_val = self.reg.execute("web_validate", file_arg=r"C:\Palace_Live\docs\index.html")
        self.assertIn("refs_checked", r_val)
        self.assertGreater(r_val["refs_checked"], 0)

        # search_web_files & read_web_file
        r_srch = self.reg.execute("search_web_files", file_arg=r"C:\Palace_Live\docs", query_arg="Fairybread")
        self.assertTrue(r_srch["ok"], r_srch)
        self.assertGreater(len(r_srch["hits"]), 0)
        r_read = self.reg.execute("read_web_file", file_arg=r"C:\Palace_Live\docs\index.html", start_line=1, end_line=25)
        self.assertTrue(r_read["ok"], r_read)

        # browser_preview -> real desktop + mobile PNGs (visually_inspected=False)
        r_bp = self.reg.execute("browser_preview", file_arg=r"C:\Palace_Live\docs\index.html")
        self.assertTrue(r_bp["ok"], r_bp)
        self.assertFalse(r_bp["visually_inspected"])
        self.assertEqual(len(r_bp["screenshots"]), 2)
        for sp in r_bp["screenshots"]:
            self.assertTrue(os.path.isfile(sp) and os.path.getsize(sp) > 5000, f"Bad screenshot: {sp}")
        print("\nLIVE_BROWSER_PREVIEW_PNGS:", r_bp["screenshots"])
        print("LIVE_DOM_SUMMARY:", ascii(r_bp["dom_summary"]))
        print("LIVE_WEB_VALIDATE:", r_val["summary"], "| missing=", r_val["missing_assets"], "| dup_ids=", r_val["duplicate_ids"])

        # Dispatch through idle_service [TOOL: list_tools]
        out_txt = idle_service.execute_all_code_tools_in_text("[TOOL: list_tools]")
        self.assertIn("git_inspect", out_txt)
        self.assertIn("browser_preview", out_txt)
        self.assertIn("UNTRUSTED_TOOL_OUTPUT", out_txt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
