import base64
import io
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import ExitStack

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def setUpModule():
    """Keep failed and held test autopatches out of the user's Parked Work Library."""
    global _parked_work_test_stack
    import parked_work_service

    with ExitStack() as stack:
        temp_dir = stack.enter_context(
            tempfile.TemporaryDirectory(prefix="fairybread_autopatch_")
        )
        parked_root = Path(temp_dir) / "parked_work"
        parked_root.mkdir(parents=True, exist_ok=True)
        stack.enter_context(
            patch.dict(os.environ, {"FAIRYBREAD_PARKED_WORK_ROOT": str(parked_root)})
        )
        _parked_work_test_stack = stack.pop_all()


def tearDownModule():
    """Restore the real storage resolver before removing temporary test data."""
    _parked_work_test_stack.close()

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from attachment_service import compose_question, extract_attachment
from bootstrap import build_palace
from context_service import ContextService
from dispatcher import ProviderDispatcher
from gemini_provider import GeminiProvider
from idle_service import _IDLE_PATCH_PATTERN, execute_live_autopatches_in_text
from openai_provider import OpenAIProvider
from orchestrator import PalaceOrchestrator, classify_drawing_request
from palace_config import (
    DEFAULT_AGENT_DEFAULTS,
    DEFAULT_GRAPHICS_SETTINGS,
    load_agent_defaults,
    load_graphics_settings,
    save_agent_defaults,
    save_graphics_settings,
)
from palace_theme import (
    _GENERATE_IMAGE_TAG_PATTERN,
    extract_reference_image_paths,
    format_markdown_and_drawings,
    generate_ai_image_to_png,
    get_image_engine_badge,
    prewarm_generated_images,
)
from provider_loader import load_configured_providers
from provider_registry import ProviderRegistry
from provider_result import ProviderResult
from providers import AIProvider, ProviderResponse
from search_service import detect_organic_turn_intents, is_terse_patch_confirmation, parse_turn_commands
from synthesizer import PalaceSynthesizer


def _make_sample_png_bytes(width: int = 32, height: int = 32, color: int = 0xFF3388FF) -> bytes:
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(color)
    from PySide6.QtCore import QBuffer, QIODevice
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class _FakeMemory:
    def search(self, query: str):
        return SimpleNamespace(succeeded=False, context="", error=None)


class _StubProvider(AIProvider):
    def __init__(self, name: str, reply_fn):
        self.name = name
        self.reply_fn = reply_fn
        self.calls: list[str] = []

    def generate(self, prompt: str) -> ProviderResponse:
        self.calls.append(prompt)
        return ProviderResponse(text=self.reply_fn(prompt), model=f"{self.name}-test", provider=self.name)


class PipelineAndAutopatchTests(unittest.TestCase):
    def test_autopatch_command_and_typo_variations(self):
        cases = [
            ("deploy and /autopatch", True, "deploy"),
            ("deploy and /authpatch", True, "deploy"),
            ("/autopatch", True, "/autopatch"),
            ("/authpatch", True, "/authpatch"),
            ("/auto-patch", True, "/auto-patch"),
            ("fix the renderer /auto-patch now", True, "fix the renderer"),
            ("make the image renderer faster /autopatch", True, "make the image renderer faster"),
            ("make the image renderer faster /authpatch", True, "make the image renderer faster"),
            ("Please autopatch the experimental notice", True, "Please autopatch the experimental notice"),
            ("apply experimental mode patches", True, "apply experimental mode patches"),
            ("apply staged patch", True, "apply staged patch"),
            ("deploy the patch now", True, "deploy the patch now"),
            ("self-deploy this fix", True, "self-deploy this fix"),
            ("self patch the config", True, "self patch the config"),
            ("can you explain how python functions work?", False, "can you explain how python functions work?"),
        ]
        for raw, exp_ap, exp_clean in cases:
            parsed = parse_turn_commands(raw)
            self.assertEqual(parsed["autopatch"], exp_ap, f"Failed autopatch parse for {raw!r}")
            self.assertEqual(parsed["cleaned_question"], exp_clean, f"Failed clean for {raw!r}")
            if exp_ap:
                self.assertTrue(parsed["include_code"], f"Expected include_code=True for {raw!r}")

        for ok_word in ("Apply", "Proceed", "Go", "Go ahead", "Do it", "Deploy", "Yes", "OK", "Approved"):
            self.assertTrue(is_terse_patch_confirmation(ok_word), ok_word)
        self.assertFalse(is_terse_patch_confirmation("Why did that happen?"))

    def test_provider_loader_forwards_models_and_preserves_defaults(self):
        class FakeCreds:
            def __init__(self, keys):
                self.keys = keys
            def get_api_key(self, name):
                return self.keys.get(name)

        creds = FakeCreds({
            "gemini": "gk",
            "openai": "ok",
            "groq": "grk",
            "mistral": "mk",
            "cerebras": "ck",
            "cohere": "coh",
        })
        cfgs = {
            "gemini": {"enabled": True, "model": "gemini-4-neon"},
            "openai": {"enabled": True, "model": "gpt-5-mini"},
            "groq": {"enabled": True, "model": "llama-3.3-70b-versatile"},
            "mistral": {"enabled": True, "model": "codestral-latest"},
            "cerebras": {"enabled": True, "model": "gpt-oss-120b"},
            "cohere": {"enabled": True, "model": "command-a-03-2025"},
        }
        with patch("provider_loader.GeminiProvider") as mg, \
             patch("provider_loader.OpenAIProvider") as mo, \
             patch("provider_loader.GroqProvider") as mgr, \
             patch("provider_loader.MistralProvider") as mm, \
             patch("provider_loader.CerebrasProvider") as mc, \
             patch("provider_loader.CohereProvider") as mcoh:
            load_configured_providers(creds, provider_configs=cfgs)
            mg.assert_called_once_with(api_key="gk", model="gemini-4-neon")
            mo.assert_called_once_with(api_key="ok", model="gpt-5-mini")
            mgr.assert_called_once_with(api_key="grk", model="llama-3.3-70b-versatile")
            mm.assert_called_once_with(api_key="mk", model="codestral-latest")
            mc.assert_called_once_with(api_key="ck", model="gpt-oss-120b")
            mcoh.assert_called_once_with(api_key="coh", model="command-a-03-2025")

    def test_version_bump_uses_numeric_patch_for_1x_semver(self):
        from palace_config import bump_minor_letter_version

        cases = [
            # 1.x+ three-part versions bump the numeric patch
            ("1.0.1", "1.0.2"),
            ("1.0.9", "1.0.10"),
            ("1.2.9", "1.2.10"),
            ("v1.0.1", "1.0.2"),
            # Legacy 0.x versions keep the letter-bump behavior
            ("0.9.1", "0.9.1a"),
            ("0.9.1a", "0.9.1b"),
            ("0.9.1Z", "0.9.2A"),
        ]
        for current, expected in cases:
            with self.subTest(current=current):
                self.assertEqual(bump_minor_letter_version(current), expected)

    def test_msix_build_rejects_nonzero_revision_before_makeappx(self):
        import build_release

        build_release.validate_msix_store_version("1.0.1.0")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with patch.object(build_release, "FAIRYBREAD_WINDOWS_VERSION", "1.0.1.1"), \
                 patch.object(build_release.shutil, "copytree") as mock_copytree, \
                 patch.object(build_release.shutil, "rmtree") as mock_rmtree, \
                 patch.object(build_release.subprocess, "run") as mock_run:
                with self.assertRaises(ValueError):
                    build_release.build_msix_package(
                        makeappx_exe=tmp_dir / "makeappx.exe",
                        app_dir=tmp_dir / "app",
                        dist_dir=tmp_dir / "dist",
                        venv_python=tmp_dir / "python.exe",
                        private_pem=b"",
                        public_key_b64="",
                    )
                mock_run.assert_not_called()
                mock_copytree.assert_not_called()
                mock_rmtree.assert_not_called()

    def test_openai_provider_rejects_empty_thinking_output(self):
        p = OpenAIProvider("k", model="Qwen/Qwen3.8-27B", base_url="https://example.invalid/v1", provider_name="qwen", max_tokens=4096)
        fake_msg = SimpleNamespace(content="", reasoning_content="thinking..." * 50)
        fake_comp = SimpleNamespace(choices=[SimpleNamespace(message=fake_msg, finish_reason="length")])
        p.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: fake_comp)))
        with self.assertRaises(RuntimeError) as ctx:
            p.generate("hi")
        self.assertIn("empty output", str(ctx.exception))
        self.assertIn("finish_reason=length", str(ctx.exception))

    def test_drawing_classifier_positive_and_negative_edges(self):
        self.assertEqual(
            classify_drawing_request("I want you to decide what to give me, and make 3 different banners and let me choose the best one. Surprise me."),
            "council_draw",
        )
        self.assertEqual(classify_drawing_request("Make 3 different banners for my Facebook group"), "direct_draw")
        self.assertEqual(classify_drawing_request("draw me a fairy with yellow hair"), "direct_draw")
        self.assertEqual(classify_drawing_request("work on the prompt to make a Facebook banner for Fairybread"), "council_draw")
        self.assertEqual(classify_drawing_request("option 2 in 1640x856"), "direct_draw")
        self.assertEqual(classify_drawing_request("create a fix for the image pipeline"), "none")
        self.assertEqual(classify_drawing_request("make the image renderer faster /autopatch"), "none")
        self.assertEqual(classify_drawing_request("make the image renderer faster /authpatch"), "none")
        self.assertEqual(classify_drawing_request("I need a clean image pipeline patch"), "none")
        self.assertEqual(classify_drawing_request("create a summary of the attached image"), "none")
        self.assertEqual(classify_drawing_request("review the banner layout code in python"), "none")
        self.assertEqual(
            classify_drawing_request(
                'summarize this\n\nATTACHED FILE EXCERPTS (user-provided reference material):\n'
                '[ATTACHED_FILE_META kind="image" name="draw_banner.png" stored="x.png"]'
            ),
            "none",
        )

    def test_two_provider_graphic_duo_and_empty_bubble_skip(self):
        reg = ProviderRegistry()
        calls_by_provider: dict[str, int] = {}
        for name in ("gemini", "openai", "deepseek", "mistral", "groq", "qwen", "cohere", "cerebras"):
            calls_by_provider[name] = 0
            def _mk(n=name):
                def _fn(_p):
                    calls_by_provider[n] += 1
                    if n == "qwen":
                        return "   "
                    return f'[GENERATE_IMAGE prompt="Warm fairy portrait by {n}" title="Draft 1" size="512x512" quality="low"]'
                return _fn
            reg.register(name, _StubProvider(name, _mk()))

        disp = ProviderDispatcher(reg)
        synth_prov = _StubProvider("palace_synth", lambda _p: '[GENERATE_IMAGE prompt="Final merged portrait" title="Draft 1" size="512x512" quality="low"]')
        synth = PalaceSynthesizer("palace_synth", synth_prov, fallback_providers={})
        orch = PalaceOrchestrator(_FakeMemory(), disp, synthesizer=synth)

        with patch("palace_theme.prewarm_generated_images") as mock_prewarm:
            res = orch.run("work on the prompt to make a fairy banner", include_context=False, max_rounds=2)

        dispatched_names = [k for k, v in calls_by_provider.items() if v > 0]
        self.assertEqual(len(dispatched_names), 2)
        self.assertEqual(set(dispatched_names), {"gemini", "openai"})
        self.assertEqual(len(res.peer_rounds), 0)
        mock_prewarm.assert_called_once()

        # Also verify direct draw uses ONLY the 2 specialists (gemini + openai) when pipeline_mode='prompt_duo'
        for k in calls_by_provider:
            calls_by_provider[k] = 0
        with patch("palace_theme.prewarm_generated_images"), \
             patch(
                 "palace_config.load_graphics_settings",
                 return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek", "qwen"], "pipeline_mode": "prompt_duo"},
             ):
            orch.run("draw me a fairy", include_context=False, max_rounds=2)
        dispatched_direct = [k for k, v in calls_by_provider.items() if v > 0]
        self.assertEqual(set(dispatched_direct), {"gemini", "openai"})

        # Explicit "All agents" honors full active pool
        for k in calls_by_provider:
            calls_by_provider[k] = 0
        with patch("palace_theme.prewarm_generated_images"):
            orch.run("All agents work on the prompt to draw a fairy", include_context=False, max_rounds=2)
        dispatched_all = [k for k, v in calls_by_provider.items() if v > 0]
        self.assertEqual(len(dispatched_all), 8)

        # Verify blank outputs are filtered out by synthesizer
        blank_only_res = synth.synthesize(
            "test",
            {
                "qwen": ProviderResult("qwen", response=ProviderResponse(text="   ", provider="qwen")),
                "gemini": ProviderResult("gemini", response=ProviderResponse(text="Real answer", provider="gemini")),
            },
        )
        self.assertEqual(blank_only_res.text, "Real answer")
        self.assertEqual(blank_only_res.contributors, ("gemini",))

    def test_graphics_fallback_and_reference_threading_and_brackets(self):
        tag = '[GENERATE_IMAGE prompt="A sunlit fairy [soft bokeh, golden wings]" title="Fairy"]'
        m = _GENERATE_IMAGE_TAG_PATTERN.search(tag)
        self.assertIsNotNone(m)
        self.assertIn("golden wings]", m.group(1))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            ref_path = tmp_dir / "ref_fairy_12345678.png"
            ref_bytes = _make_sample_png_bytes(48, 48, 0xFFFFAA00)
            ref_path.write_bytes(ref_bytes)

            sample_out_bytes = _make_sample_png_bytes(64, 64, 0xFF22CC88)
            seen_urls: list[str] = []
            seen_payloads: list[dict] = []

            class _FakeResp:
                def __init__(self, body_dict):
                    self._raw = json.dumps(body_dict).encode("utf-8")
                def read(self):
                    return self._raw
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False

            def fake_urlopen(req, timeout=60):
                url = req.full_url
                seen_urls.append(url)
                if "gemini-3-pro-image" in url:
                    raise RuntimeError("Simulated primary 503 overload")
                payload = json.loads(req.data.decode("utf-8"))
                seen_payloads.append(payload)
                return _FakeResp({
                    "candidates": [{
                        "content": {
                            "parts": [{
                                "inlineData": {
                                    "mimeType": "image/png",
                                    "data": base64.b64encode(sample_out_bytes).decode("ascii"),
                                }
                            }]
                        }
                    }]
                })

            class FakeCreds:
                def get_api_key(self, name):
                    return "fake-key" if name == "gemini" else None

            gen_dir = tmp_dir / "generated_images"
            gen_dir.mkdir()

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=FakeCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=fake_urlopen):
                out_png = generate_ai_image_to_png(
                    "Warm fairy [golden rim light]",
                    title="RefTest",
                    size="256x256",
                    quality="high",
                    allow_network=True,
                    reference_image_paths=[ref_path],
                    primary_engine="gemini-3-pro-image",
                    fallback_engines=["gemini-3.1-flash-image"],
                )
                self.assertIsNotNone(out_png)
                self.assertTrue(out_png.exists())
                badge = get_image_engine_badge(out_png)
                self.assertIn("gemini-3.1-flash-image", badge)
                self.assertIn("(fallback)", badge)
                self.assertIn("+ref", badge)
                self.assertTrue(any("gemini-3-pro-image" in u for u in seen_urls))
                self.assertTrue(any("gemini-3.1-flash-image" in u for u in seen_urls))
                self.assertGreaterEqual(len(seen_payloads), 1)
                parts0 = seen_payloads[0]["contents"][0]["parts"]
                self.assertIn("inlineData", parts0[0])

                # Verify non-network HTML formatter hits _RECENT_RENDER_MAP for the ref-rendered tag
                html_out = format_markdown_and_drawings(
                    '[GENERATE_IMAGE prompt="Warm fairy [golden rim light]" title="RefTest" size="256x256" quality="high"]'
                )
                self.assertIn("gemini-3.1-flash-image (fallback) +ref", html_out)
                self.assertNotIn("[Image Request", html_out)

    def test_autopatch_diagnostics_and_fake_banner_stripped(self):
        bad_patch = (
            '[IDLE_PATCH file="services/image_pipeline.py" summary="Ghost path"]\n'
            '<<<TARGET\n'
            '===REPLACE\n'
            'print("hi")\n'
            '>>>\n'
            '[/IDLE_PATCH]'
        )
        m = _IDLE_PATCH_PATTERN.search(bad_patch)
        self.assertIsNotNone(m)
        cleaned, applied, _sum = execute_live_autopatches_in_text(bad_patch, author="test")
        self.assertEqual(applied, [])
        self.assertIn("Autopatch Rejected", cleaned)

        reg = ProviderRegistry()
        reg.register(
            "gemini",
            _StubProvider(
                "gemini",
                lambda _p: (
                    '[IDLE_PATCH file="services/image_pipeline.py" summary="Bad"]\n'
                    '<<<TARGET\nfoo\n===REPLACE\nbar\n>>>\n[/IDLE_PATCH]\n\n'
                    '⚡ [AUTOPATCH STAGED: REBOOTING TO CONTINUE NEXT STEP]'
                ),
            ),
        )
        disp = ProviderDispatcher(reg)
        orch = PalaceOrchestrator(_FakeMemory(), disp, synthesizer=PalaceSynthesizer("gemini", reg.get("gemini")))
        res = orch.run("deploy and /authpatch", include_context=False)
        self.assertEqual(res.applied_autopatch_files, [])
        self.assertNotIn("⚡ [AUTOPATCH STAGED", res.final_answer or "")
        self.assertIn("Autopatch", res.final_answer or "")

    def test_graphics_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            loaded = load_graphics_settings(cfg)
            self.assertEqual(loaded["prompt_duo"], DEFAULT_GRAPHICS_SETTINGS["prompt_duo"])
            saved = save_graphics_settings({"prompt_duo": ["openai", "deepseek"]}, cfg)
            self.assertEqual(saved["prompt_duo"], ["openai", "deepseek"])

    def test_extract_attachment_archives_image_on_windows_and_resolves_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            up_dir = tmp_dir / "uploaded_files"
            up_dir.mkdir()
            img_path = tmp_dir / "fairy_sample.png"
            img_path.write_bytes(_make_sample_png_bytes(40, 40, 0xFFFACC15))
            with patch("attachment_service.get_uploaded_files_dir", return_value=up_dir):
                att = extract_attachment(img_path)
                self.assertIsNotNone(att.stored_path)
                self.assertTrue(att.stored_path.exists())
                q = compose_question("portrait keeping palette", [att])
                refs = extract_reference_image_paths(q)
                self.assertEqual(len(refs), 1)
                self.assertTrue(refs[0].exists())

    def test_organic_approval_intent_and_auto_deploy_scoping(self):
        i1 = detect_organic_turn_intents("Run all three. No need to ask for approval.")
        self.assertTrue(i1["auto_approved"])
        self.assertFalse(i1["self_code_change_intent"])

        i2 = detect_organic_turn_intents("Fix the Fairybread settings panel, no need to ask for approval")
        self.assertTrue(i2["auto_approved"])
        self.assertTrue(i2["self_code_change_intent"])

        i3 = detect_organic_turn_intents("What port does HTTPS use? Keep it short.")
        self.assertEqual(i3["output_detail_override"], "concise")

        i4 = detect_organic_turn_intents("Explain the cache architecture in full detail.")
        self.assertEqual(i4["output_detail_override"], "high")

        # Verify orchestrator scoping: auto_deploy promotes Fairybread self-modifications, NOT external C# projects
        seen_prompts: list[str] = []
        reg = ProviderRegistry()
        reg.register("gemini", _StubProvider("gemini", lambda p: (seen_prompts.append(p), "OK")[1]))
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=PalaceSynthesizer("gemini", reg.get("gemini")))

        with patch("palace_config.load_agent_defaults", return_value={**DEFAULT_AGENT_DEFAULTS, "approval_policy": "on_request"}):
            seen_prompts.clear()
            orch.run("Fix the Fairybread settings panel, no need to ask for approval", include_context=False)
            self.assertIn("[OPERATOR /AUTOPATCH DIRECTIVE ACTIVE]", seen_prompts[0])

        with patch("palace_config.load_agent_defaults", return_value={**DEFAULT_AGENT_DEFAULTS, "approval_policy": "auto_deploy"}):
            seen_prompts.clear()
            orch.run("Optimize Fairybread's image renderer", include_context=False)
            self.assertIn("[OPERATOR /AUTOPATCH DIRECTIVE ACTIVE]", seen_prompts[0])

            seen_prompts.clear()
            orch.run("Fix my C# WinUI 3 Project Kestrel database lock", include_context=False)
            self.assertNotIn("[OPERATOR /AUTOPATCH DIRECTIVE ACTIVE]", seen_prompts[0])

    def test_agent_defaults_roundtrip_and_control_panel_dialog(self):
        from palace_gui import ManageAIsDialog
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            loaded = load_agent_defaults(cfg)
            self.assertEqual(loaded["approval_policy"], "on_request")
            saved = save_agent_defaults(
                {
                    "approval_policy": "auto_deploy",
                    "output_detail": "concise",
                    "reasoning_summary": "detailed",
                    "synthesizer_mode": "deepseek",
                    "smart_routing": False,
                    "provider_timeout_sec": 60,
                    "straggler_grace_sec": 10,
                },
                cfg,
            )
            self.assertEqual(saved["approval_policy"], "auto_deploy")
            self.assertEqual(saved["output_detail"], "concise")
            self.assertEqual(saved["straggler_grace_sec"], 10)

            dlg_perm = ManageAIsDialog(config_path=cfg, initial_page="AI Access Permissions")
            self.assertIn("Access & Permissions", dlg_perm.nav_list.currentItem().text())
            self.assertEqual(dlg_perm.perm_mode_combo.currentData(), "turbo")
            dlg_perm.close()

            dlg = ManageAIsDialog(config_path=cfg, initial_page="Agent Defaults")
            self.assertIn("Routing & Defaults", dlg.nav_list.currentItem().text())
            self.assertEqual(dlg.ad_output_detail_combo.currentData(), "concise")
            idx_bal = dlg.ad_output_detail_combo.findData("balanced")
            dlg.ad_output_detail_combo.setCurrentIndex(idx_bal)
            dlg.ad_straggler_spin.setValue(18)
            dlg.save_settings()
            dlg.close()

            reloaded = load_agent_defaults(cfg)
            self.assertEqual(reloaded["output_detail"], "balanced")
            self.assertEqual(reloaded["straggler_grace_sec"], 18)
            app.processEvents()

    def test_parallel_prewarm_and_straggler_cutoff(self):
        tags = (
            '[GENERATE_IMAGE prompt="first test scene" title="D1" size="512x512" quality="low"]\n'
            '[GENERATE_IMAGE prompt="second test scene" title="D2" size="512x512" quality="low"]\n'
            '[GENERATE_IMAGE prompt="third test scene" title="D3" size="512x512" quality="low"]'
        )
        def fake_gen(prompt, **kwargs):
            time.sleep(0.32)
            return Path(f"{kwargs.get('title', 'x')}.png")

        t0 = time.monotonic()
        with patch("palace_theme.generate_ai_image_to_png", side_effect=fake_gen):
            out = prewarm_generated_images(tags)
        dt = time.monotonic() - t0
        self.assertEqual([p.name for p in out], ["D1.png", "D2.png", "D3.png"])
        self.assertLess(dt, 0.72)

        # Straggler quorum cutoff in dispatcher
        reg = ProviderRegistry()
        reg.register("fast1", _StubProvider("fast1", lambda p: (time.sleep(0.05), "r1")[1]))
        reg.register("fast2", _StubProvider("fast2", lambda p: (time.sleep(0.05), "r2")[1]))
        reg.register("slow", _StubProvider("slow", lambda p: (time.sleep(4.0), "r3")[1]))
        disp = ProviderDispatcher(reg)
        t0 = time.monotonic()
        res = disp.dispatch("hi", per_provider_timeout=10.0, straggler_grace_seconds=0.2)
        dt2 = time.monotonic() - t0
        self.assertLess(dt2, 0.8)
        self.assertTrue(res["fast1"].succeeded)
        self.assertTrue(res["fast2"].succeeded)
        self.assertFalse(res["slow"].succeeded)
        self.assertIn("straggler cutoff", res["slow"].error or "")

    def test_multimodal_vision_providers_and_graceful_text_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            img_p = Path(tmp) / "vision_sample.png"
            img_p.write_bytes(_make_sample_png_bytes(16, 16, 0xFFFF0000))

            gp = GeminiProvider("gk", model="gemini-4-neon")
            seen_gem: dict = {}
            gp.client = SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=lambda model, contents: (seen_gem.update({"model": model, "contents": contents}), SimpleNamespace(text="Red"))[1]
                )
            )
            gres = gp.generate("What color?", images=[img_p])
            self.assertEqual(gres.text, "Red")
            self.assertEqual(len(seen_gem["contents"]), 2)

            op = OpenAIProvider("ok", model="gpt-5-mini")
            seen_oai: dict = {}
            op.client = SimpleNamespace(
                responses=SimpleNamespace(
                    create=lambda model, input: (seen_oai.update({"model": model, "input": input}), SimpleNamespace(output_text="Red"))[1]
                )
            )
            ores = op.generate("What color?", images=[img_p])
            self.assertEqual(ores.text, "Red")
            self.assertEqual(seen_oai["input"][0]["content"][1]["type"], "input_image")

            # Dispatcher degrades cleanly when a provider's generate(prompt) doesn't accept images=
            reg = ProviderRegistry()
            class TextOnlyProvider(AIProvider):
                def generate(self, prompt: str) -> ProviderResponse:
                    return ProviderResponse(text="text-only-ok", model="t", provider="textonly")
            reg.register("textonly", TextOnlyProvider())
            d_res = ProviderDispatcher(reg).dispatch("hi", images=[img_p])
            self.assertTrue(d_res["textonly"].succeeded)
            self.assertEqual(d_res["textonly"].response.text, "text-only-ok")

    def test_fast_synthesizer_and_smart_intent_routing(self):
        with patch("palace_config.load_agent_defaults", return_value={**DEFAULT_AGENT_DEFAULTS, "synthesizer_mode": "auto_fast"}):
            provs = {
                "gemini": _StubProvider("gemini", lambda _p: "g"),
                "openai": _StubProvider("openai", lambda _p: "o"),
                "deepseek": _StubProvider("deepseek", lambda _p: "d"),
                "cerebras": _StubProvider("cerebras", lambda _p: "c"),
                "cohere": _StubProvider("cohere", lambda _p: "coh"),
            }
            palace = build_palace(provs)
            self.assertEqual(palace.synthesizer.provider_name, "deepseek")

            # Quick factual -> 2 fast providers
            r_quick = palace.run("What port does HTTPS use?", include_context=False, max_rounds=2)
            self.assertEqual(len(r_quick.provider_results), 2)
            self.assertEqual(len(r_quick.peer_rounds), 0)

            # Code -> <= 4 coding specialists
            r_code = palace.run("Debug why this Python SQLite module fails under concurrency", include_context=False, max_rounds=1)
            self.assertLessEqual(len(r_code.provider_results), 4)
            self.assertNotIn("cohere", r_code.provider_results)

            # Explicit "All agents" -> full pool
            r_all = palace.run("All agents answer this: what is 2+2?", include_context=False, max_rounds=1)
            self.assertEqual(len(r_all.provider_results), 5)

    def test_context_service_tail_seek_matches_full_parse(self):
        with tempfile.TemporaryDirectory() as tmp:
            sess_path = Path(tmp) / "large_session.jsonl"
            ctx = ContextService(sess_path, session_id="large")
            # Write > 160 KB of history across many exchanges
            pad = "Detailed log padding text for context testing. " * 25
            for i in range(130):
                ctx.append_exchange(
                    f"Question #{i}: {pad[:200]}",
                    f"Final answer #{i}: {pad}",
                    speaker_messages=[
                        {"speaker_id": "gemini", "phase": "initial", "content": f"Draft #{i}: {pad}"},
                    ],
                )
            self.assertGreater(sess_path.stat().st_size, 131_072)
            tail_out = ctx.load_recent(max_chars=4000)
            self.assertIn("Question #129:", tail_out)
            self.assertIn("Final answer #129:", tail_out)
            self.assertNotIn("Draft #129:", tail_out)
            self.assertLessEqual(len(tail_out), 4000)

    def test_voice_settings_warm_american_defaults_and_dialog(self):
        from palace_gui import ManageAIsDialog
        from palace_ouroboros import audit_palace_window_geometry
        from voice_service import load_voice_settings, save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            defaults = load_voice_settings(cfg)
            self.assertEqual(defaults["tts_engine"], "auto")
            self.assertEqual(defaults["voice_name"], "coral")
            self.assertEqual(defaults["gemini_voice_name"], "Kore")
            self.assertEqual(defaults["voice_style"], "warm_american")
            self.assertEqual(defaults["speech_speed"], 1.0)
            self.assertTrue(defaults["voice_companion_enabled"])
            self.assertTrue(defaults["spoken_summary_for_background"])

            saved = save_voice_settings(
                {
                    "tts_engine": "gemini",
                    "voice_name": "ash",
                    "gemini_voice_name": "Puck",
                    "voice_style": "warm_australian",
                    "custom_style_prompt": "Slightly slower",
                    "speech_speed": 1.15,
                    "voice_companion_enabled": False,
                },
                config_path=cfg,
            )
            self.assertEqual(saved["tts_engine"], "gemini")
            self.assertEqual(saved["gemini_voice_name"], "Puck")
            self.assertEqual(saved["voice_style"], "warm_australian")
            self.assertEqual(saved["speech_speed"], 1.15)
            self.assertFalse(saved["voice_companion_enabled"])

            dlg = ManageAIsDialog(config_path=cfg, initial_page="Voice & Audio")
            dlg.show()
            app.processEvents()
            audit = audit_palace_window_geometry(dlg)
            self.assertEqual(audit["clipped_widget_count"], 0, msg=str(audit.get("clipped_widgets")))
            self.assertEqual(dlg.tts_engine_combo.currentData(), "gemini")
            self.assertEqual(dlg.voice_name_combo.currentData(), "Puck")

            # Switching engine dynamically updates Primary Voice choices to OpenAI voices
            oai_idx = dlg.tts_engine_combo.findData("openai")
            dlg.tts_engine_combo.setCurrentIndex(oai_idx)
            app.processEvents()
            self.assertEqual(dlg.voice_name_combo.currentData(), "ash")

            dlg.voice_style_combo.setCurrentIndex(dlg.voice_style_combo.findData("warm_american"))
            dlg.voice_companion_check.setChecked(True)
            dlg.save_settings()
            dlg.close()

            reloaded = load_voice_settings(cfg)
            self.assertEqual(reloaded["tts_engine"], "openai")
            self.assertEqual(reloaded["voice_name"], "ash")
            self.assertEqual(reloaded["voice_style"], "warm_american")
            self.assertTrue(reloaded["voice_companion_enabled"])
            app.processEvents()

    def test_voice_tts_fallback_chunking_and_speech_cleanup(self):
        from voice_service import clean_text_for_speech, split_text_for_streaming_tts, synthesize_speech_pcm

        # Preserves legacy cleaning behavior while stripping UI banners, patches, and tools
        self.assertEqual(
            clean_text_for_speech('### Hello **Brett**! `[GENERATE_IMAGE prompt="x"]` Visit https://example.com'),
            "Hello Brett ! Visit",
        )
        noisy = (
            "Here is your update.\n"
            "[TOOL: read_source_file file=\"palace_gui.py\" start=1 end=50]\n"
            "[IDLE_PATCH file=\"dispatcher.py\" summary=\"x\"]<<<TARGET\na\n===REPLACE\nb\n>>>[/IDLE_PATCH]\n"
            "| ColA | ColB |\n| --- | --- |\n| 1 | 2 |\n"
            "✓ [ALL TASKS COMPLETED SUCCESSFULLY]"
        )
        cleaned = clean_text_for_speech(noisy)
        self.assertIn("Here is your update.", cleaned)
        self.assertNotIn("IDLE_PATCH", cleaned)
        self.assertNotIn("TOOL:", cleaned)
        self.assertNotIn("ALL TASKS COMPLETED", cleaned)
        self.assertNotIn("---", cleaned)

        # Streaming sentence chunker keeps chunk 1 concise and splits long paragraphs safely
        long_text = (
            "Sentence one is crisp and clear. "
            "Sentence two explains what the background crew started working on right now. "
            + ("Extra detail sentence with additional explanation about audio streaming. " * 6)
        )
        chunks = split_text_for_streaming_tts(long_text, first_chunk_max=120, max_chunk_chars=240)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertLessEqual(len(chunks[0]), 120)
        self.assertTrue(all(len(c) <= 240 for c in chunks[1:]))

        # Fallback test: OpenAI fails -> automatically falls back to Gemini neural PCM
        fake_store = SimpleNamespace(get_api_key=lambda p: {"openai": "sk-test", "gemini": "gk-test"}.get(p))
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            with patch("voice_service._stream_openai_pcm", side_effect=RuntimeError("429 simulated")), \
                 patch("voice_service._synthesize_gemini_pcm", return_value=(b"\x01\x00\x02\x00" * 100, 24000, "gemini-3.8-flash-lite-tts")) as gem_mock:
                pcm, sr, used = synthesize_speech_pcm("Testing fallback", config_path=cfg, credential_store=fake_store)
                self.assertEqual(sr, 24000)
                self.assertEqual(len(pcm), 400)
                self.assertTrue(used.startswith("gemini:"))
                instr_used = (gem_mock.call_args.kwargs.get("instructions") or "").lower()
                self.assertIn("warm, natural", instr_used)
                self.assertIn("american", instr_used)

    def test_voice_companion_chat_delegate_steer_and_status(self):
        from voice_companion import VoiceCompanion

        scripted: list[str] = []

        def fake_llm(prompt: str) -> str:
            return scripted.pop(0)

        vc = VoiceCompanion(llm_callable=fake_llm)

        scripted.append(json.dumps({
            "action": "chat",
            "spoken_reply": "Hey Brett! Doing great — what are we tackling next?",
            "delegated_task": "",
            "steer_note": "",
        }))
        d_chat = vc.respond("Hey there, how are you?", background_busy=False)
        self.assertEqual(d_chat.action, "chat")
        self.assertIn("Brett", d_chat.spoken_reply)

        scripted.append(json.dumps({
            "action": "delegate",
            "spoken_reply": "On it! I just handed those dark navy banner drafts to Gemini and OpenAI. Keep chatting while they build them.",
            "delegated_task": "Draw 3 variations of a minimalist dark navy geometric banner logo",
            "steer_note": "",
        }))
        d_del = vc.respond("Draw me three dark navy banner logo concepts", background_busy=False)
        self.assertEqual(d_del.action, "delegate")
        self.assertIn("navy", d_del.delegated_task.lower())

        scripted.append(json.dumps({
            "action": "steer",
            "spoken_reply": "Got it, telling them to add gold trim right now.",
            "delegated_task": "",
            "steer_note": "Add subtle gold trim accents to all banner variations",
        }))
        d_steer = vc.respond("Tell them to add subtle gold trim", background_busy=True, background_status="Round 1 running")
        self.assertEqual(d_steer.action, "steer")
        self.assertIn("gold trim", d_steer.steer_note.lower())

        scripted.append(json.dumps({
            "action": "status",
            "spoken_reply": "They are rendering the three banner images right now, almost ready.",
            "delegated_task": "",
            "steer_note": "",
        }))
        d_stat = vc.respond("How is it going?", background_busy=True, background_status="Rendering 3 drafts")
        self.assertEqual(d_stat.action, "status")

        scripted.append("Your three banner drafts are ready on screen now — option two has the cleanest navy and gold contrast.")
        summary = vc.summarize_completed_work("Draw banner", "Full markdown [GENERATE_IMAGE prompt=\"x\"] details...", contributors=["gemini", "openai"])
        self.assertIn("banner", summary.lower())
        self.assertNotIn("[GENERATE_IMAGE", summary)

    def test_live_audio_session_antichatter_echo_gate(self):
        from voice_service import LiveAudioSession
        import struct

        class FakeIODevice:
            def __init__(self, data: bytes):
                self._data = data

            def readAll(self) -> bytes:
                out = self._data
                self._data = b""
                return out

        loud_pcm = struct.pack("<800h", *([9000, -9000] * 400))
        seen_levels: list[int] = []
        sess = LiveAudioSession(live_mode=True, on_level=lambda lvl, bars, sp: seen_levels.append(lvl))
        sess.active = True
        sess._io_device = FakeIODevice(loud_pcm)

        # While TTS is speaking, LiveAudioSession drains device but discards echo PCM
        with patch("voice_service.is_speaking", return_value=True):
            sess._poll_audio()
        self.assertEqual(len(sess._pcm_buffer), 0)
        self.assertFalse(sess._speech_detected)
        self.assertEqual(seen_levels[-1], 0)

        # Once TTS finishes, incoming mic PCM records normally
        sess._io_device = FakeIODevice(loud_pcm)
        with patch("voice_service.is_speaking", return_value=False):
            sess._poll_audio()
        self.assertGreater(len(sess._pcm_buffer), 0)
        self.assertGreater(seen_levels[-1], 0)

    def test_cost_service_rates_ledger_formatting_and_persistence(self):
        from cost_service import (
            ConversationCostLedger,
            estimate_image_cost_usd,
            estimate_llm_cost_usd,
            estimate_stt_cost_usd,
            estimate_tts_cost_usd,
            format_usd_compact,
        )
        from session_store import SessionStore

        # Per-model pricing & sub-cent vs cent formatting
        c_gem = estimate_llm_cost_usd("gemini", "gemini-4-neon", 1_000_000, 1_000_000)
        self.assertAlmostEqual(c_gem, 3.50, places=4)
        c_mini = estimate_llm_cost_usd("openai", "gpt-5-mini-2026-01", 1000, 500)
        self.assertGreater(c_mini, 0.0)
        self.assertEqual(format_usd_compact(0.0), "~$0.000")
        self.assertEqual(format_usd_compact(0.00084), "~$0.0008")
        self.assertEqual(format_usd_compact(0.0184), "~$0.018")
        self.assertEqual(format_usd_compact(1.425), "~$1.43")

        self.assertAlmostEqual(estimate_tts_cost_usd("openai:gpt-4o-mini-tts", 60.0), 0.015, places=5)
        self.assertEqual(estimate_tts_cost_usd("system:sapi5", 30.0), 0.0)
        self.assertAlmostEqual(estimate_stt_cost_usd("openai:whisper-1", 60.0), 0.006, places=5)
        self.assertAlmostEqual(estimate_image_cost_usd("gemini-3-pro-image"), 0.06, places=5)

        ledger = ConversationCostLedger()
        ledger.record({"kind": "llm", "provider": "deepseek", "model": "deepseek-chat", "input_tokens": 1200, "output_tokens": 300, "cost_usd": 0.00065})
        ledger.record({"kind": "tts", "provider": "openai", "model": "openai:gpt-4o-mini-tts", "duration_sec": 12.0, "cost_usd": 0.003})
        ledger.record({"kind": "stt", "provider": "groq", "model": "groq:whisper-large-v3-turbo", "duration_sec": 10.0, "cost_usd": 0.00011})
        ledger.record({"kind": "image", "provider": "gemini", "model": "gemini-3-pro-image", "cost_usd": 0.06})

        bar = ledger.format_bottom_bar()
        self.assertIn("1.5k", bar)
        self.assertIn("~$0.064", bar)
        tip = ledger.format_tooltip()
        self.assertIn("Voice Audio:", tip)
        self.assertIn("1 render(s)", tip)
        self.assertIn("deepseek", tip)

        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp))
            sid = store.selected
            store.save_cost_ledger(sid, ledger.to_dict())
            reloaded_store = SessionStore(Path(tmp))
            restored = ConversationCostLedger.from_dict(reloaded_store.get_cost_ledger(sid))
            self.assertEqual(restored.total_tokens, 1500)
            self.assertEqual(restored.image_count, 1)
            self.assertAlmostEqual(restored.total_cost_usd, ledger.total_cost_usd, places=6)

    def test_provider_usage_extraction_and_live_bottom_bar_updates(self):
        from cost_service import emit_image_cost, emit_llm_cost, emit_stt_cost, emit_tts_cost
        from PySide6.QtCore import Qt
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        # Verify OpenAI & Gemini usage extraction
        op = OpenAIProvider("ok", model="gpt-5-mini")
        op.client = SimpleNamespace(
            responses=SimpleNamespace(
                create=lambda model, input: SimpleNamespace(
                    output_text="Hi",
                    usage=SimpleNamespace(input_tokens=1200, output_tokens=300),
                )
            )
        )
        ores = op.generate("Hello")
        self.assertEqual((ores.input_tokens, ores.output_tokens), (1200, 300))

        gp = GeminiProvider("gk", model="gemini-4-neon")
        gp.client = SimpleNamespace(
            interactions=SimpleNamespace(
                create=lambda model, input: SimpleNamespace(
                    output_text="Hi there",
                    usage=SimpleNamespace(input_tokens=900, output_tokens=150),
                )
            )
        )
        gres = gp.generate("Hello")
        self.assertEqual((gres.input_tokens, gres.output_tokens), (900, 150))

        # Verify live PalaceWindow bottom bar updates and per-session persistence
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            store = SessionStore(tmp_p)
            sid1 = store.selected
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True},
                config_path=cfg,
            )
            win.show()
            app.processEvents()
            self.assertIn("Conv: ~$0.000", win.bottom_token_label.text())

            emit_llm_cost("gemini", "gemini-4-neon", 1200, 300)
            emit_tts_cost("openai:gpt-4o-mini-tts", 12.0)
            emit_stt_cost("groq:whisper-large-v3-turbo", 6.0)
            emit_image_cost("gemini-3-pro-image")
            app.processEvents()

            txt1 = win.bottom_token_label.text()
            self.assertIn("1.5k", txt1)
            self.assertNotIn("~$0.000", txt1)
            tip1 = win.bottom_token_label.toolTip()
            self.assertIn("1,200 in / 300 out", tip1)
            self.assertIn("1 render(s)", tip1)

            audit = audit_palace_window_geometry(win)
            self.assertEqual(audit["clipped_widget_count"], 0, msg=str(audit.get("clipped_widgets")))

            # Creating a new session switches to clean zero ledger; selecting sid1 restores previous ledger
            win.new_conversation()
            app.processEvents()
            self.assertIn("Conv: ~$0.000", win.bottom_token_label.text())

            target_item = next(
                win.session_list.item(i)
                for i in range(win.session_list.count())
                if win.session_list.item(i).data(Qt.ItemDataRole.UserRole) == sid1
            )
            win.change_session(target_item, None)
            app.processEvents()
            self.assertIn("1.5k", win.bottom_token_label.text())
            self.assertNotIn("~$0.000", win.bottom_token_label.text())

            win._force_quit = True
            win.close()
            app.processEvents()

    def test_talk_mode_only_no_delegation_persistence_and_menu_escaping(self):
        from PySide6.QtWidgets import QMenu
        from palace_config import save_provider_config
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore
        from voice_companion import VoiceCompanion

        seen_prompts: list[str] = []

        def _fake_chat(prompt_text: str) -> str:
            seen_prompts.append(prompt_text)
            return "Sounds good, we can just talk through your ideas naturally."

        vc_talk = VoiceCompanion(llm_callable=_fake_chat)
        dec = vc_talk.respond("Please refactor and draw a banner for the code", talk_only=True)
        self.assertEqual(dec.action, "chat")
        self.assertEqual(dec.delegated_task, "")
        self.assertEqual(dec.steer_note, "")
        self.assertTrue(seen_prompts)
        self.assertNotIn("delegated_task", seen_prompts[-1])

        def _raising_llm(_prompt: str) -> str:
            raise RuntimeError("network down")

        vc_err = VoiceCompanion(llm_callable=_raising_llm)
        dec_err = vc_err.respond("Please refactor and draw a banner for the code", talk_only=True)
        self.assertEqual(dec_err.action, "chat")
        self.assertEqual(dec_err.delegated_task, "")

        # Verify Talk Mode Only candidate order prioritizes Groq over DeepSeek and avoids deepseek-reasoner
        with tempfile.TemporaryDirectory() as cfg_tmp:
            cfg_file = Path(cfg_tmp) / "palace_config.json"
            save_provider_config("groq", enabled=True, model="llama-3.3-70b-versatile", config_path=cfg_file)
            save_provider_config("deepseek", enabled=True, model="deepseek-reasoner", config_path=cfg_file)

            class _FakeCredStore:
                def get_api_key(self, name: str) -> str:
                    return {"groq": "gsk_fake", "deepseek": "sk_fake"}.get(name, "")

            vc_order = VoiceCompanion(config_path=cfg_file, credential_store=_FakeCredStore())
            talk_cands = vc_order._build_provider_candidates(talk_only=True)
            talk_names = [pname for pname, _fn in talk_cands]
            self.assertGreaterEqual(len(talk_names), 2)
            self.assertLess(talk_names.index("groq"), talk_names.index("deepseek"))

            used_models: list[str] = []

            class _FakeOpenAI:
                def __init__(self, **_kwargs):
                    self.chat = SimpleNamespace(
                        completions=SimpleNamespace(
                            create=lambda **kw: (
                                used_models.append(kw.get("model", "")),
                                SimpleNamespace(
                                    choices=[SimpleNamespace(message=SimpleNamespace(content="Hi back!"))],
                                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=3),
                                ),
                            )[1]
                        )
                    )

            ds_fn = dict(talk_cands)["deepseek"]
            with patch("openai.OpenAI", _FakeOpenAI):
                out_ds = ds_fn("Hello there")
            self.assertEqual(out_ds, "Hi back!")
            self.assertEqual(used_models, ["deepseek-chat"])

        # Verify PalaceWindow Talk Mode Only UI, typed send, persistence, escalation & menu & escaping
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            store = SessionStore(tmp_p)
            sid1 = store.selected
            factory_calls = 0

            def _counting_factory(_ctx):
                nonlocal factory_calls
                factory_calls += 1
                return PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry()))

            win = PalaceWindow(
                store=store,
                palace_factory=_counting_factory,
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg,
            )
            win.show()
            app.processEvents()

            menu = QMenu(win)
            win._populate_profiles_and_ais_menu(menu)
            top_actions = menu.actions()
            self.assertIn("Talk Mode Only", top_actions[0].text())
            self.assertTrue(top_actions[0].isCheckable())

            all_menu_texts: list[str] = []
            for act in top_actions:
                all_menu_texts.append(act.text())
                if act.menu() is not None:
                    for sub_act in act.menu().actions():
                        all_menu_texts.append(sub_act.text())
            joined_texts = "\n".join(all_menu_texts)
            self.assertIn("Graphics && Vision", joined_texts)
            self.assertIn("Custom Selection && How Many AIs", joined_texts)
            self.assertIn("Customize Profiles && Squads", joined_texts)
            self.assertIn("Manage AI Keys, Models && Tools", joined_texts)

            win._activate_talk_only_mode(auto_start_live_voice=False)
            app.processEvents()
            self.assertTrue(win._talk_only_mode)
            self.assertEqual(win.ai_pill_button.text(), "🎙️ Talk Only  ▾")
            self.assertIn("Talk Mode Only", win.ai_pill_button.toolTip())
            self.assertEqual(win.provider_states, {"gemini": True, "deepseek": True})

            audit = audit_palace_window_geometry(win)
            self.assertEqual(audit["clipped_widget_count"], 0, msg=str(audit.get("clipped_widgets")))

            win._voice_companion = VoiceCompanion(
                llm_callable=lambda _p: "Sure thing, let's keep chatting casually."
            )
            win.composer.setPlainText("Hey, let's just brainstorm for a minute.")
            win.send_message()

            deadline = time.monotonic() + 5.0
            while win._voice_threads and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            app.processEvents()

            self.assertEqual(factory_calls, 0)
            saved_msgs = store.messages(sid1)
            self.assertTrue(
                any(m.get("speaker_id") == "voice_companion" and "keep chatting casually" in m.get("content", "") for m in saved_msgs),
                msg=f"Expected voice_companion message in store: {saved_msgs}",
            )

            win.load_history()
            app.processEvents()
            self.assertIn("keep chatting casually", win.chat.toHtml())
            self.assertNotIn("voice_companion", win.conversation_contributors)

            # Switching mode via squad preset or toggling another AI exits Talk Mode Only while keeping context
            win._apply_squad_preset("🛠 Work Mode", ["deepseek", "gemini"], deliberate=True)
            app.processEvents()
            self.assertFalse(win._talk_only_mode)

            win._activate_talk_only_mode(auto_start_live_voice=False)
            self.assertTrue(win._talk_only_mode)
            win._toggle_provider_quick("openai", True)
            app.processEvents()
            self.assertFalse(win._talk_only_mode)

            ctx_txt = store.context(sid1).load_recent()
            self.assertIn("brainstorm for a minute", ctx_txt)
            self.assertIn("keep chatting casually", ctx_txt)

            for vw in list(win._voice_threads):
                vw.wait(1000)
            win._force_quit = True
            win.close()
            app.processEvents()

    def test_bare_draft_pick_verbose_pass_failover_and_deterministic_master_upgrade(self):
        prior_ctx = (
            "USER: Draw me an alien sunflower, 3 drafts.\n\n"
            "ASSISTANT: Here are three 512x512 drafts:\n"
            '[GENERATE_IMAGE prompt="A glowing macro alien sunflower with cyan veins" title="Draft 1 - Bioluminescent Macro" size="512x512" quality="low"]\n'
            '[GENERATE_IMAGE prompt="Whole tall alien sunflower in jungle clearing" title="Draft 2 - Whole Plant" size="512x512" quality="low"]\n'
            '[GENERATE_IMAGE prompt="Wide alien sunflower field panorama at sunrise" title="Draft 3 - Panorama" size="512x512" quality="low"]\n'
            "⏸ [PAUSED — WAITING FOR USER INPUT: which draft (1/2/3)]"
        )

        class _CountingFailThenSucceedProvider(AIProvider):
            def __init__(self, name: str, outcomes: list[str | Exception]):
                self.name = name
                self._outcomes = list(outcomes)
                self.calls: list[str] = []

            def generate(self, prompt: str) -> ProviderResponse:
                self.calls.append(prompt)
                idx = min(len(self.calls) - 1, len(self._outcomes) - 1)
                val = self._outcomes[idx]
                if isinstance(val, Exception):
                    raise val
                return ProviderResponse(text=val, model=f"{self.name}-test", provider=self.name)

        # Subtest A: Bare "1" classified as direct_draw -> Gemini fails once transiently, succeeds on 1 graphics retry
        reg_a = ProviderRegistry()
        gem_a = _CountingFailThenSucceedProvider(
            "gemini",
            [
                RuntimeError("503 Service Unavailable"),
                '[GENERATE_IMAGE prompt="Sunflower Draft 1 High-Res Master" title="Alien Sunflower Master" size="1024x1024" quality="high"]',
            ],
        )
        oai_a = _CountingFailThenSucceedProvider("openai", [RuntimeError("503 Service Unavailable")])
        ds_a = _StubProvider("deepseek", lambda _p: "[PASS] — Handing over for the 1024x1024 master.")
        reg_a.register("gemini", gem_a)
        reg_a.register("openai", oai_a)
        reg_a.register("deepseek", ds_a)
        synth_a = PalaceSynthesizer("palace_synth", _StubProvider("palace_synth", lambda p: p), fallback_providers={})

        class _StaticCtx:
            session_id = "sunflower_test"
            def load_recent(self, max_chars: int = 12000):
                return prior_ctx
            def append_exchange(self, *args, **kwargs):
                return ("q1", "a1")

        orch_a = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_a), synthesizer=synth_a, context_service=_StaticCtx())
        with patch("palace_theme.prewarm_generated_images") as mock_prewarm_a:
            res_a = orch_a.run(
                "1",
                provider_names=["gemini", "openai", "deepseek"],
                include_context=True,
                save_to_context=False,
                max_rounds=2,
            )
        self.assertEqual(len(gem_a.calls), 2)
        self.assertIn("[GRAPHICS RETRY]", gem_a.calls[1])
        self.assertEqual(len(ds_a.calls), 0)
        self.assertIn("[GENERATE_IMAGE", res_a.final_answer or "")
        self.assertIn("Sunflower Draft 1 High-Res Master", res_a.final_answer or "")
        mock_prewarm_a.assert_called_once()

        # Subtest B: Both graphic specialists fail + DeepSeek returns verbose [PASS] -> deterministic Draft 1 high-res upgrade
        reg_b = ProviderRegistry()
        gem_b = _CountingFailThenSucceedProvider("gemini", [RuntimeError("503 retry fail"), RuntimeError("503 second fail")])
        oai_b = _CountingFailThenSucceedProvider("openai", [RuntimeError("503 oai fail")])
        ds_b = _StubProvider(
            "deepseek",
            lambda _p: "[PASS] — The user's '1' is a draft selection. Handing over for the 1024x1024 master.",
        )
        reg_b.register("gemini", gem_b)
        reg_b.register("openai", oai_b)
        reg_b.register("deepseek", ds_b)
        synth_b = PalaceSynthesizer(
            "palace_synth",
            _StubProvider("palace_synth", lambda _p: "UNEXPECTED_SYNTH_CALL"),
            fallback_providers={},
        )
        orch_b = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_b), synthesizer=synth_b, context_service=_StaticCtx())
        with patch("palace_theme.prewarm_generated_images") as mock_prewarm_b:
            res_b = orch_b.run(
                "1",
                provider_names=["gemini", "openai", "deepseek"],
                include_context=True,
                save_to_context=False,
                max_rounds=2,
            )
        self.assertEqual(len(gem_b.calls), 2)
        self.assertEqual(len(ds_b.calls), 1)
        ans_b = res_b.final_answer or ""
        self.assertIn("A glowing macro alien sunflower with cyan veins", ans_b)
        self.assertIn('size="1024x1024"', ans_b)
        self.assertIn('quality="high"', ans_b)
        self.assertNotIn("[PASS]", ans_b)
        mock_prewarm_b.assert_called_once()

        # Non-drawing turns must NOT retry on errors, but DO fail over cleanly when peers only [PASS]
        reg_c = ProviderRegistry()
        ds_c = _CountingFailThenSucceedProvider("deepseek", ["[PASS] — Outside my specialty."])
        gem_c = _CountingFailThenSucceedProvider("gemini", [RuntimeError("503 temporary")])
        oai_c = _StubProvider("openai", lambda _p: "Direct real answer from OpenAI failover.")
        reg_c.register("deepseek", ds_c)
        reg_c.register("gemini", gem_c)
        reg_c.register("openai", oai_c)
        synth_c = PalaceSynthesizer("palace_synth", _StubProvider("palace_synth", lambda p: p), fallback_providers={})
        orch_c = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_c), synthesizer=synth_c)
        res_c = orch_c.run("Briefly explain photosynthetic quantum efficiency", provider_names=["deepseek", "gemini", "openai"], include_context=False, max_rounds=1)
        self.assertEqual(len(ds_c.calls), 1)
        self.assertEqual(len(gem_c.calls), 1)
        self.assertEqual(len(oai_c.calls), 1)
        self.assertIn("Direct real answer from OpenAI failover.", res_c.final_answer or "")

    def test_primary_image_engine_retries_once_before_downgrading_to_fallback(self):
        sample_png = _make_sample_png_bytes(64, 64, 0xFF33AA55)

        class _FakeResp:
            def __init__(self, body_dict):
                self._raw = json.dumps(body_dict).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        class _FakeCreds:
            def get_api_key(self, name):
                return "fake-key" if name == "gemini" else None

        def _ok_body():
            return {
                "candidates": [{
                    "content": {
                        "parts": [{
                            "inlineData": {
                                "mimeType": "image/png",
                                "data": base64.b64encode(sample_png).decode("ascii"),
                            }
                        }]
                    }
                }]
            }

        with tempfile.TemporaryDirectory() as tmp:
            gen_dir = Path(tmp) / "generated_images"
            gen_dir.mkdir()

            # Case 1: Transient 503 on primary attempt 1 -> retries primary ONCE and succeeds without downgrading
            seen_case1: list[str] = []

            def fake_urlopen_retry_ok(req, timeout=75):
                url = req.full_url
                seen_case1.append(url)
                if "gemini-3-pro-image" in url and seen_case1.count(url) == 1:
                    raise RuntimeError("HTTP Error 503: Service Unavailable")
                return _FakeResp(_ok_body())

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=_FakeCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=fake_urlopen_retry_ok):
                out1 = generate_ai_image_to_png(
                    "Retry case 1 unique cosmic bloom prompt",
                    title="RetryPrimaryOK",
                    size="256x256",
                    quality="high",
                    allow_network=True,
                    primary_engine="gemini-3-pro-image",
                    fallback_engines=["gemini-3.1-flash-image"],
                    primary_retry_delay_sec=0.0,
                )
            self.assertIsNotNone(out1)
            self.assertEqual(sum(1 for u in seen_case1 if "gemini-3-pro-image" in u), 2)
            self.assertEqual(sum(1 for u in seen_case1 if "gemini-3.1-flash-image" in u), 0)
            badge1 = get_image_engine_badge(out1)
            self.assertEqual(badge1, "gemini-3-pro-image")

            # Case 2: Permanent 403 Forbidden -> skips retry and falls back immediately
            seen_case2: list[str] = []

            def fake_urlopen_perm_err(req, timeout=75):
                url = req.full_url
                seen_case2.append(url)
                if "gemini-3-pro-image" in url:
                    raise RuntimeError("HTTP Error 403: Forbidden")
                return _FakeResp(_ok_body())

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=_FakeCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=fake_urlopen_perm_err):
                out2 = generate_ai_image_to_png(
                    "Retry case 2 permanent error prompt",
                    title="PermNoRetry",
                    size="256x256",
                    quality="high",
                    allow_network=True,
                    primary_engine="gemini-3-pro-image",
                    fallback_engines=["gemini-3.1-flash-image"],
                    primary_retry_delay_sec=0.0,
                )
            self.assertIsNotNone(out2)
            self.assertEqual(sum(1 for u in seen_case2 if "gemini-3-pro-image" in u), 1)
            self.assertEqual(sum(1 for u in seen_case2 if "gemini-3.1-flash-image" in u), 1)
            badge2 = get_image_engine_badge(out2)
            self.assertIn("(fallback)", badge2)

    def test_access_policy_modes_and_exclusion_subdirs_override_turbo(self):
        from access_policy import (
            evaluate_command_access,
            evaluate_path_access,
            load_access_permissions,
            save_access_permissions,
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            init_ap = load_access_permissions(cfg)
            self.assertEqual(init_ap["permission_mode"], "default")
            self.assertEqual(init_ap["write_exclusions"], [])

            # Set mode to Turbo with non-recursive C:\ & E:\ and recursive M:\
            save_access_permissions(
                {
                    "permission_mode": "turbo",
                    "write_exclusions": [
                        {"path": "C:\\", "include_subdirs": False},
                        {"path": "E:\\", "include_subdirs": False},
                        {"path": "M:\\", "include_subdirs": True},
                    ],
                },
                config_path=cfg,
            )

            # Root-only C:\ & E:\ protect root items even in Turbo, while allowing subdirs
            c_root = evaluate_path_access(r"C:\boot.txt", "write", config_path=cfg)
            self.assertEqual((c_root.decision, c_root.excluded), ("ask", True))
            c_sub = evaluate_path_access(r"C:\Palace_Live\palace_gui.py", "write", config_path=cfg)
            self.assertEqual((c_sub.decision, c_sub.excluded), ("allow", False))

            e_root = evaluate_path_access(r"E:\root.txt", "delete", config_path=cfg)
            self.assertEqual((e_root.decision, e_root.excluded), ("ask", True))
            e_sub = evaluate_path_access(r"E:\Visual_studio\Palace\foo.py", "write", config_path=cfg)
            self.assertEqual((e_sub.decision, e_sub.excluded), ("allow", False))

            # Recursive M:\ catches direct files, deeply nested trees, .. traversal & shell commands even in Turbo
            m_direct = evaluate_path_access(r"M:\file.txt", "write", config_path=cfg)
            self.assertEqual((m_direct.decision, m_direct.excluded), ("ask", True))
            m_nested = evaluate_path_access(r"M:\BACK_UP E DRIVE\nested\data.bin", "write", config_path=cfg)
            self.assertEqual((m_nested.decision, m_nested.excluded), ("ask", True))
            m_trav = evaluate_path_access(r"M:\sub\..\secret.txt", "patch", config_path=cfg)
            self.assertEqual((m_trav.decision, m_trav.excluded), ("ask", True))

            cmd_m = evaluate_command_access(r"Remove-Item M:\backup\file.txt", cwd=r"E:\Visual_studio", config_path=cfg)
            self.assertEqual((cmd_m.decision, cmd_m.excluded), ("ask", True))

            cmd_e_proj = evaluate_command_access("python -m unittest", cwd=r"E:\Visual_studio\Palace", config_path=cfg)
            self.assertEqual((cmd_e_proj.decision, cmd_e_proj.excluded), ("allow", False))

            # Verify mode behavior on unprotected paths across request_review, default, auto, turbo
            unprot = {"write_exclusions": []}
            self.assertEqual(evaluate_path_access(r"E:\proj\a.py", "write", permissions={**unprot, "permission_mode": "request_review"}).decision, "ask")
            self.assertEqual(evaluate_path_access(r"E:\proj\a.py", "write", permissions={**unprot, "permission_mode": "default"}).decision, "ask")
            self.assertEqual(evaluate_path_access(r"E:\proj\a.py", "write", permissions={**unprot, "permission_mode": "auto"}).decision, "allow")
            self.assertEqual(evaluate_path_access(r"E:\proj\a.py", "delete", permissions={**unprot, "permission_mode": "auto"}).decision, "ask")
            self.assertEqual(evaluate_command_access("git push origin main", permissions={**unprot, "permission_mode": "auto"}).decision, "ask")
            self.assertEqual(evaluate_command_access("python -m pytest", permissions={**unprot, "permission_mode": "auto"}).decision, "allow")
            self.assertEqual(evaluate_path_access(r"E:\proj\a.py", "delete", permissions={**unprot, "permission_mode": "turbo"}).decision, "allow")

    def test_workspace_tools_exclusion_approval_ui_and_zero_clipping(self):
        from PySide6.QtCore import Qt
        from access_policy import PERMISSION_MODES, load_access_permissions
        from palace_gui import ManageAIsDialog, PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore
        from workspace_tools import execute_approved_action, process_workspace_actions_in_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "palace_config.json"
            work_dir = root / "work_proj"
            work_dir.mkdir()
            prot_dir = root / "protected_vault"
            prot_dir.mkdir()

            perms = {
                "permission_mode": "turbo",
                "write_exclusions": [{"path": str(prot_dir), "include_subdirs": True}],
                "allow_workspace_writes": True,
                "allow_shell_commands": True,
            }

            agent_reply = (
                f'[FILE_WRITE path="{work_dir / "hello.py"}" summary="Create helper"]\n'
                "<<<CONTENT\nvalue = 1\n>>>\n[/FILE_WRITE]\n"
                f'[FILE_PATCH path="{work_dir / "hello.py"}" summary="Bump helper"]\n'
                "<<<TARGET\nvalue = 1\n===REPLACE\nvalue = 42\n>>>\n[/FILE_PATCH]\n"
                f'[FILE_WRITE path="{prot_dir / "secret.txt"}" summary="Write excluded file"]\n'
                "<<<CONTENT\nlocked-write\n>>>\n[/FILE_WRITE]"
            )

            executed, pending, _md = process_workspace_actions_in_text(
                agent_reply,
                project_folder=str(work_dir),
                config_path=cfg,
                permissions=perms,
            )
            self.assertEqual(len(executed), 2)
            self.assertEqual((work_dir / "hello.py").read_text(encoding="utf-8"), "value = 42")
            self.assertEqual(len(pending), 1)
            self.assertTrue(pending[0]["excluded"])
            self.assertFalse((prot_dir / "secret.txt").exists())

            ok_app, _msg_app = execute_approved_action(pending[0])
            self.assertTrue(ok_app)
            self.assertEqual((prot_dir / "secret.txt").read_text(encoding="utf-8"), "locked-write")

            # Verify AI Access Permissions UI has zero leaked internal strings & saves unlimited exclusions cleanly
            app = QApplication.instance() or QApplication([])
            dlg = ManageAIsDialog(config_path=cfg, initial_page="AI Access Permissions")
            self.assertIn("Access & Permissions", dlg.nav_list.currentItem().text())
            labels_text = "\n".join(
                getattr(lbl, "text", lambda: "")()
                for lbl in dlg.findChildren(type(dlg.perm_mode_desc_label))
            ) + "\n" + "\n".join(chk.text() for chk in dlg.tool_checks.values())
            for leaked in ("E: protected", "Tier 1 Sandbox", "M: blocked", r"C:\Palace_Idle_Sandbox"):
                self.assertNotIn(leaked, labels_text)

            dlg._add_exclusion_row("E:\\", include_subdirs=False)
            dlg._add_exclusion_row("M:\\", include_subdirs=True)
            dlg.save_settings()
            dlg.close()

            reloaded = load_access_permissions(cfg)
            self.assertEqual(
                reloaded["write_exclusions"],
                [
                    {"path": "E:\\", "include_subdirs": False},
                    {"path": "M:\\", "include_subdirs": True},
                ],
            )

            # Verify PalaceWindow permission pill geometry across all 4 modes + inline approval banner
            store = SessionStore(root / "sessions")
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg,
            )
            win.show()
            app.processEvents()

            for mk in PERMISSION_MODES:
                win._set_permission_mode_quick(mk)
                app.processEvents()
                audit = audit_palace_window_geometry(win)
                self.assertEqual(audit["clipped_widget_count"], 0, msg=f"Clipped on mode={mk}: {audit.get('clipped_widgets')}")

            # Pending action banner shows exclusion notice and Approve executes on click
            target_after_approve = prot_dir / "approved_banner.txt"
            self.assertFalse(target_after_approve.exists())
            win._show_pending_actions_banner([
                {
                    "id": "act-1",
                    "kind": "file_write",
                    "path": str(target_after_approve),
                    "cwd": str(prot_dir),
                    "summary": "Write after UI approve",
                    "preview": f"Write `{target_after_approve}`",
                    "excluded": True,
                    "reason": "Protected by Write Exclusion List",
                    "payload": {"content": "banner-ok"},
                }
            ])
            app.processEvents()
            self.assertTrue(win.approval_banner.isVisible())
            win.approve_actions_btn.click()
            app.processEvents()
            self.assertFalse(win.approval_banner.isVisible())
            self.assertEqual(target_after_approve.read_text(encoding="utf-8"), "banner-ok")

            win._force_quit = True
            win.close()
            app.processEvents()

    def test_external_bridge_mcp_stdio_python_fix_toml_json_and_recursion_guard(self):
        import tomllib
        from fairybread_mcp import (
            execute_bridge_tool,
            get_mcp_server_entry,
            get_platform_copy_snippet,
            install_antigravity_bridge,
            install_claude_desktop_bridge,
            install_codex_bridge,
            install_grok_bridge,
            is_mcp_server_registered,
            resolve_console_python_executable,
            save_bridge_settings,
            test_mcp_bridge_live,
            uninstall_antigravity_bridge,
            uninstall_claude_desktop_bridge,
            uninstall_codex_bridge,
            uninstall_grok_bridge,
        )
        from local_cli_provider import LocalCLIProvider

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            py_dir = root / "pybin"
            py_dir.mkdir()
            py_exe = py_dir / "python.exe"
            pyw_exe = py_dir / "pythonw.exe"
            py_exe.write_text("", encoding="utf-8")
            pyw_exe.write_text("", encoding="utf-8")
            self.assertEqual(Path(resolve_console_python_executable(str(pyw_exe))), py_exe)

            fake_entry = get_mcp_server_entry(
                python_exe=str(pyw_exe),
                script_path=Path(__file__).with_name("fairybread_mcp.py"),
            )
            self.assertEqual(Path(fake_entry["command"]), py_exe)
            self.assertIn("[mcp_servers.fairybread]", get_platform_copy_snippet("codex"))
            self.assertIn('"mcpServers"', get_platform_copy_snippet("antigravity"))

            temp_home = root / "home"
            temp_appdata = root / "appdata"

            # 1) Codex / ChatGPT Desktop TOML merge + preserve existing sections + .bak + clean unlink
            codex_toml = temp_home / ".codex" / "config.toml"
            codex_toml.parent.mkdir(parents=True)
            codex_toml.write_text(
                '[desktop]\ntheme = "dark"\n\n[mcp_servers.node_repl]\ncommand = \'node.exe\'\nargs = []\n',
                encoding="utf-8",
            )
            ok, _msg = install_codex_bridge(home_dir=temp_home, entry=fake_entry)
            self.assertTrue(ok)
            self.assertTrue((codex_toml.parent / "config.toml.fairybread.bak").exists())
            parsed_toml = tomllib.loads(codex_toml.read_text(encoding="utf-8"))
            self.assertIn("node_repl", parsed_toml["mcp_servers"])
            self.assertIn("fairybread", parsed_toml["mcp_servers"])
            self.assertEqual(parsed_toml["desktop"]["theme"], "dark")
            self.assertTrue(is_mcp_server_registered("codex", home_dir=temp_home, appdata_dir=temp_appdata))

            ok, _msg = uninstall_codex_bridge(home_dir=temp_home)
            self.assertTrue(ok)
            parsed_after = tomllib.loads(codex_toml.read_text(encoding="utf-8"))
            self.assertIn("node_repl", parsed_after["mcp_servers"])
            self.assertNotIn("fairybread", parsed_after["mcp_servers"])
            self.assertFalse(is_mcp_server_registered("codex", home_dir=temp_home, appdata_dir=temp_appdata))

            # 2) Antigravity JSON merge (preserving existing rea) + SKILL.md + clean unlink
            ag_json = temp_home / ".gemini" / "config" / "mcp_config.json"
            ag_json.parent.mkdir(parents=True)
            ag_json.write_text(json.dumps({"mcpServers": {"rea": {"command": "cmd.exe"}}}, indent=2), encoding="utf-8")
            ok, _msg = install_antigravity_bridge(home_dir=temp_home, entry=fake_entry)
            self.assertTrue(ok)
            skill_md = temp_home / ".gemini" / "config" / "skills" / "fairybread-council" / "SKILL.md"
            self.assertTrue(skill_md.exists())
            ag_data = json.loads(ag_json.read_text(encoding="utf-8"))
            self.assertIn("rea", ag_data["mcpServers"])
            self.assertIn("fairybread", ag_data["mcpServers"])

            ok, _msg = uninstall_antigravity_bridge(home_dir=temp_home)
            self.assertTrue(ok)
            ag_after = json.loads(ag_json.read_text(encoding="utf-8"))
            self.assertIn("rea", ag_after["mcpServers"])
            self.assertNotIn("fairybread", ag_after["mcpServers"])
            self.assertFalse(skill_md.exists())

            # 3) Grok & Claude Desktop merge + clean unlink
            ok, _ = install_grok_bridge(home_dir=temp_home, entry=fake_entry)
            self.assertTrue(ok)
            self.assertTrue(is_mcp_server_registered("grok", home_dir=temp_home, appdata_dir=temp_appdata))
            ok, _ = uninstall_grok_bridge(home_dir=temp_home)
            self.assertTrue(ok)
            self.assertFalse(is_mcp_server_registered("grok", home_dir=temp_home, appdata_dir=temp_appdata))

            ok, _ = install_claude_desktop_bridge(appdata_dir=temp_appdata, entry=fake_entry)
            self.assertTrue(ok)
            self.assertTrue(is_mcp_server_registered("claude", home_dir=temp_home, appdata_dir=temp_appdata))
            ok, _ = uninstall_claude_desktop_bridge(appdata_dir=temp_appdata)
            self.assertTrue(ok)
            self.assertFalse(is_mcp_server_registered("claude", home_dir=temp_home, appdata_dir=temp_appdata))

            # 4) Real stdio JSON-RPC handshake test
            live_ok, live_msg = test_mcp_bridge_live(script_path=Path(__file__).with_name("fairybread_mcp.py"))
            self.assertTrue(live_ok, msg=live_msg)

            # 5) Recursion guard blocks re-entrant MCP calls and LocalCLIProvider execution
            cfg = root / "cfg.json"
            save_bridge_settings({"enabled": True}, config_path=cfg)
            with patch.dict(os.environ, {"FAIRYBREAD_MCP_DEPTH": "1"}):
                blocked = execute_bridge_tool("fairybread_ask_council", {"question": "loop"}, config_path=cfg)
                self.assertIn("error", blocked)
                self.assertIn("FAIRYBREAD_MCP_DEPTH", blocked["error"])
                with self.assertRaises(RuntimeError):
                    LocalCLIProvider("codex", cli_path="codex").generate("hello")

            # 6) Output parsing for Grok JSON and plain text
            grok_cli = LocalCLIProvider("grok", cli_path="grok")
            self.assertEqual(grok_cli.parse_output('{"result": "Grok JSON answer"}'), "Grok JSON answer")
            self.assertEqual(grok_cli.parse_output('{"text": "part1"}\n{"text": "part2"}'), "part1\npart2")
            self.assertEqual(grok_cli.parse_output("Plain text reply"), "Plain text reply")

    def test_external_bridge_ui_interlock_guide_and_zero_clipping(self):
        import tomllib
        from access_policy import PERMISSION_MODES
        from bootstrap import build_palace
        from dispatcher import ProviderDispatcher
        from fairybread_mcp import load_bridge_settings, save_bridge_settings
        from orchestrator import PalaceOrchestrator
        from palace_gui import ManageAIsDialog, PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from provider_registry import ProviderRegistry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "config.json"
            temp_home = root / "home"
            temp_appdata = root / "appdata"
            (temp_home / ".codex").mkdir(parents=True)
            save_bridge_settings({"enabled": True}, config_path=cfg)

            # Pretend codex CLI is installed so both switches start unlocked for testing
            with patch("local_cli_provider.find_cli_binary", side_effect=lambda pk, **kw: ("codex.exe" if pk == "codex" else None)):
                dlg = ManageAIsDialog(
                    config_path=cfg,
                    initial_page="External Agent Bridge (MCP)",
                    bridge_home_dir=temp_home,
                    bridge_appdata_dir=temp_appdata,
                )
                app.processEvents()

                self.assertFalse(hasattr(dlg, "bridge_code_upgrade_check"))
                guide_txt = dlg.bridge_guide_label.text()
                self.assertIn("Foreman Mode", guide_txt)
                self.assertIn("Council Member Mode", guide_txt)

                ctrls = dlg.bridge_platform_controls["codex"]
                foreman_chk = ctrls["foreman"]
                council_chk = ctrls["council"]

                self.assertFalse(foreman_chk.isChecked())
                self.assertFalse(council_chk.isChecked())
                self.assertTrue(foreman_chk.isEnabled())
                self.assertTrue(council_chk.isEnabled())

                # Turn Foreman ON -> writes temp config.toml & disables Council Member
                foreman_chk.setChecked(True)
                app.processEvents()
                self.assertFalse(council_chk.isEnabled())
                self.assertFalse(council_chk.isChecked())
                codex_toml = temp_home / ".codex" / "config.toml"
                self.assertTrue(codex_toml.exists())
                self.assertIn("fairybread", tomllib.loads(codex_toml.read_text(encoding="utf-8"))["mcp_servers"])

                # Turn Foreman OFF -> cleanly unlinks config.toml & unlocks Council Member
                foreman_chk.setChecked(False)
                app.processEvents()
                self.assertTrue(council_chk.isEnabled())
                self.assertNotIn("fairybread", (tomllib.loads(codex_toml.read_text(encoding="utf-8")) if codex_toml.read_text(encoding="utf-8").strip() else {}).get("mcp_servers", {}))

                # Turn Council Member ON -> disables Foreman Mode and persists via save_settings()
                council_chk.setChecked(True)
                app.processEvents()
                self.assertFalse(foreman_chk.isEnabled())
                self.assertFalse(foreman_chk.isChecked())

                dlg.save_settings()
                saved = load_bridge_settings(cfg)
                self.assertEqual(saved["platforms"]["codex"], "council")

                # Turn Council Member OFF -> unlocks Foreman Mode again
                council_chk.setChecked(False)
                app.processEvents()
                self.assertTrue(foreman_chk.isEnabled())
                dlg.close()
                app.processEvents()

            class _FakeMemory:
                def build_prompt_context(self, _q):
                    return ""

            win = PalaceWindow(
                store=SessionStore(root / "sessions"),
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg,
            )
            win.show()
            app.processEvents()
            audit = audit_palace_window_geometry(win)
            self.assertEqual(audit["clipped_widget_count"], 0, msg=f"Clipped widgets: {audit.get('clipped_widgets')}")
            win._force_quit = True
            win.close()
            app.processEvents()

    def test_catalog_sync_rates_models_version_compare_and_sha256_verify(self):
        import hashlib
        import cost_service
        from catalog_sync import (
            compare_versions,
            download_and_verify_installer,
            sync_remote_catalog,
            validate_catalog_payload,
        )
        from palace_config import PROVIDER_CATALOG, save_ui_settings
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        self.assertEqual(compare_versions("0.9.1", "0.9.1a"), -1)
        self.assertEqual(compare_versions("0.9.1g", "0.9.1h"), -1)
        self.assertEqual(compare_versions("0.9.1g", "0.92"), -1)
        self.assertEqual(compare_versions("0.92", "0.93"), -1)
        self.assertEqual(compare_versions("v0.9.1g", "0.9.1g"), 0)
        self.assertEqual(compare_versions("0.9.2", "0.9.1z"), 1)
        self.assertEqual(compare_versions("0.96q", "1.0.0a"), -1)
        self.assertEqual(compare_versions("0.96q", "1.0.0.a"), -1)
        self.assertEqual(compare_versions("1.0", "1.0.0.a"), -1)
        self.assertEqual(compare_versions("1.0.0a", "1.0.0.a"), 0)
        self.assertEqual(
            validate_catalog_payload({"schema_version": 1, "latest_app_version": "1.0.0.a"})["latest_app_version"],
            "1.0.0.a",
        )
        self.assertEqual(
            validate_catalog_payload({"schema_version": 1, "latest_app_version": "1.0.0a"})["latest_app_version"],
            "1.0.0a",
        )

        bad_payload = {
            "latest_app_version": "0.9.1h",
            "download_url": "http://insecure.example.com/setup.zip",
            "installer_sha256": "not-a-sha",
            "model_token_rates_per_1m": {"bad-neg": [-1.0, 2.0], "good-m": [0.42, 1.25]},
            "unknown_code_hook": "rm -rf /",
        }
        cleaned = validate_catalog_payload(bad_payload)
        self.assertEqual(cleaned["download_url"], "")
        self.assertEqual(cleaned["installer_sha256"], "")
        self.assertNotIn("unknown_code_hook", cleaned)
        self.assertNotIn("bad-neg", cleaned["model_token_rates_per_1m"])
        self.assertEqual(cleaned["model_token_rates_per_1m"]["good-m"], (0.42, 1.25))

        orig_rates = dict(cost_service.MODEL_TOKEN_RATES_PER_1M)
        orig_openai_meta = json.loads(json.dumps(PROVIDER_CATALOG["openai"]))
        app = QApplication.instance() or QApplication([])
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = root / "config.json"
                cache_p = root / "cache.json"
                save_ui_settings({"auto_refresh_catalog": True}, config_path=cfg)

                fake_bin = b"FAIRYBREAD-TEST-INSTALLER-BYTES"
                good_sha = hashlib.sha256(fake_bin).hexdigest()
                remote_doc = {
                    "schema_version": 1,
                    "latest_app_version": "0.9.1h",
                    "release_summary": "Live catalog + VLC fail-safe upgrade.",
                    "download_url": "https://github.com/bm069au/fairybread/releases/download/v0.9.1h/setup.zip",
                    "installer_sha256": good_sha,
                    "model_token_rates_per_1m": {"gpt-test-new": [0.11, 0.55]},
                    "provider_catalog_updates": {
                        "openai": {"suggested_models": ["gpt-4o-mini", "gpt-5-mini"]}
                    },
                }

                # 1) Fresh network fetch updates rate tables & PROVIDER_CATALOG in memory
                res1 = sync_remote_catalog(
                    config_path=cfg,
                    cache_path=cache_p,
                    current_version="0.9.1g",
                    fetcher=lambda _u, _e, _t: (200, remote_doc, '"etag-1"'),
                )
                self.assertEqual(res1["source"], "network")
                self.assertTrue(res1["update_available"])
                self.assertEqual(cost_service.MODEL_TOKEN_RATES_PER_1M["gpt-test-new"], (0.11, 0.55))
                self.assertIn("gpt-5-mini", PROVIDER_CATALOG["openai"]["suggested_models"])

                # 2) Warm 6h cache avoids network call
                def _fail_fetch(_u, _e, _t):
                    raise AssertionError("Network should not be called while cache is warm")

                res2 = sync_remote_catalog(
                    config_path=cfg,
                    cache_path=cache_p,
                    current_version="0.9.1g",
                    fetcher=_fail_fetch,
                )
                self.assertEqual(res2["source"], "cache")
                self.assertTrue(res2["update_available"])

                # 3) Force HTTP 304 preserves cache cleanly
                res3 = sync_remote_catalog(
                    config_path=cfg,
                    cache_path=cache_p,
                    current_version="0.9.1g",
                    force=True,
                    fetcher=lambda _u, et, _t: (304, None, et),
                )
                self.assertEqual(res3["source"], "not_modified")

                # 4) Offline network failure falls back gracefully
                res_off = sync_remote_catalog(
                    config_path=cfg,
                    cache_path=root / "missing_cache.json",
                    current_version="0.9.1g",
                    force=True,
                    fetcher=lambda _u, _e, _t: (_ for _ in ()).throw(ConnectionError("offline")),
                )
                self.assertEqual(res_off["source"], "offline_fallback")
                self.assertFalse(res_off["update_available"])

                # 5) Dismissed version stays hidden until newer version arrives
                save_ui_settings({"dismissed_update_version": "0.9.1h"}, config_path=cfg)
                res_dis = sync_remote_catalog(
                    config_path=cfg,
                    cache_path=cache_p,
                    current_version="0.9.1g",
                    force=False,
                    fetcher=_fail_fetch,
                )
                self.assertFalse(res_dis["update_available"])
                self.assertTrue(res_dis["has_newer_version"])

                # 6) SHA-256 download verifier deletes mismatched files & keeps verified ones
                dl_dir = root / "downloads"
                ok_http, _m, _p = download_and_verify_installer(
                    "http://bad.example.com/x.zip", dl_dir
                )
                self.assertFalse(ok_http)
                ok_bad_sha, msg_bad, path_bad = download_and_verify_installer(
                    remote_doc["download_url"],
                    dl_dir,
                    expected_sha256="0" * 64,
                    downloader=lambda _u, dst, _t: dst.write_bytes(fake_bin),
                )
                self.assertFalse(ok_bad_sha)
                self.assertIsNone(path_bad)
                self.assertIn("SHA-256 mismatch", msg_bad)
                self.assertEqual(list(dl_dir.glob("*")), [])

                ok_good, _m_ok, path_good = download_and_verify_installer(
                    remote_doc["download_url"],
                    dl_dir,
                    expected_sha256=good_sha,
                    downloader=lambda _u, dst, _t: dst.write_bytes(fake_bin),
                )
                self.assertTrue(ok_good)
                self.assertTrue(path_good.is_file())
                self.assertEqual(path_good.read_bytes(), fake_bin)

                # 7) PalaceWindow update pill renders without clipping when shown
                class _FakeMemory:
                    def build_prompt_context(self, _q):
                        return ""

                win = PalaceWindow(
                    store=SessionStore(root / "sessions"),
                    palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                    provider_states={"gemini": True, "deepseek": True},
                    config_path=cfg,
                )
                win.show()
                win._apply_catalog_sync_result(res1, manual=False)
                app.processEvents()
                self.assertTrue(win.update_available_btn.isVisible())
                audit = audit_palace_window_geometry(win)
                self.assertEqual(audit["clipped_widget_count"], 0, msg=f"Clipped with update pill: {audit.get('clipped_widgets')}")
                win._force_quit = True
                win.close()
                app.processEvents()
        finally:
            cost_service.MODEL_TOKEN_RATES_PER_1M.clear()
            cost_service.MODEL_TOKEN_RATES_PER_1M.update(orig_rates)
            PROVIDER_CATALOG["openai"].clear()
            PROVIDER_CATALOG["openai"].update(orig_openai_meta)

    def test_restore_default_settings_preserves_memory_keys_and_write_exclusions_by_default(self):
        import tomllib
        from access_policy import load_access_permissions, save_access_permissions
        from fairybread_mcp import install_codex_bridge, load_bridge_settings, save_bridge_settings
        from palace_config import (
            load_ui_settings,
            restore_default_settings,
            save_agent_defaults,
            save_provider_config,
            save_ui_settings,
        )
        from palace_gui import RestoreDefaultSettingsDialog
        from voice_service import load_voice_settings, save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "palace_config.json"
            bak_dir = root / "bak"
            data_dir = root / "palace_data"
            data_dir.mkdir(parents=True)
            mem_db = data_dir / "memory.db"
            mem_db.write_text("KEEP-MEMORY-DB", encoding="utf-8")

            temp_home = root / "home"
            temp_appdata = root / "appdata"
            install_codex_bridge(home_dir=temp_home)

            save_provider_config("gemini", enabled=True, model="gemini-4-neon", config_path=cfg)
            save_ui_settings({"theme": "light", "enter_to_send": False, "custom_data_dir": str(data_dir)}, config_path=cfg)
            save_agent_defaults({"web_search_default": "deep"}, config_path=cfg)
            save_voice_settings({"gemini_voice_name": "Puck", "speech_speed": 1.25}, config_path=cfg)
            save_access_permissions(
                {"permission_mode": "turbo", "write_exclusions": [{"path": str(root / "KeepProt"), "include_subdirs": True}]},
                config_path=cfg,
            )
            save_bridge_settings({"enabled": True, "platforms": {"codex": "foreman"}}, config_path=cfg)

            # Default restore: resets UI/mode/voice, keeps Memory, providers, custom_data_dir, exclusions & MCP link
            res1 = restore_default_settings(
                cfg,
                clear_write_exclusions=False,
                unlink_external_bridges=False,
                backup_dir=bak_dir,
            )
            self.assertTrue(Path(res1["backup_path"]).is_file())
            self.assertEqual(res1["preserved_exclusions"], 1)
            self.assertEqual(mem_db.read_text(encoding="utf-8"), "KEEP-MEMORY-DB")
            self.assertEqual(load_ui_settings(cfg)["theme"], "dark")
            self.assertEqual(load_ui_settings(cfg)["custom_data_dir"], str(data_dir))
            self.assertEqual(load_agent_defaults(cfg)["web_search_default"], "default")
            self.assertEqual(load_voice_settings(cfg)["gemini_voice_name"], "Kore")
            ap1 = load_access_permissions(cfg)
            self.assertEqual(ap1["permission_mode"], "default")
            self.assertEqual(len(ap1["write_exclusions"]), 1)
            self.assertEqual(load_bridge_settings(cfg)["platforms"]["codex"], "foreman")
            self.assertIn("fairybread", tomllib.loads((temp_home / ".codex" / "config.toml").read_text(encoding="utf-8"))["mcp_servers"])

            # Dialog opt-in clear exclusions + unlink external MCP bridges
            dlg = RestoreDefaultSettingsDialog(
                config_path=cfg,
                backup_dir=bak_dir,
                bridge_home_dir=temp_home,
                bridge_appdata_dir=temp_appdata,
            )
            self.assertFalse(dlg.clear_exclusions_check.isChecked())
            self.assertFalse(dlg.unlink_bridges_check.isChecked())
            dlg.clear_exclusions_check.setChecked(True)
            dlg.unlink_bridges_check.setChecked(True)
            dlg._execute_reset()
            app.processEvents()

            self.assertEqual(load_access_permissions(cfg)["write_exclusions"], [])
            self.assertEqual(load_bridge_settings(cfg)["platforms"]["codex"], "off")
            codex_txt = (temp_home / ".codex" / "config.toml").read_text(encoding="utf-8")
            self.assertNotIn("fairybread", (tomllib.loads(codex_txt) if codex_txt.strip() else {}).get("mcp_servers", {}))
            self.assertEqual(mem_db.read_text(encoding="utf-8"), "KEEP-MEMORY-DB")

    def test_installer_vlc_upgrade_preserves_config_memory_and_creates_pre_upgrade_backup(self):
        import zipfile
        from install_fairybread_beta import perform_installation_detailed

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            unrelated_dir = root / "unrelated"
            unrelated_dir.mkdir()
            (unrelated_dir / "notes.txt").write_text("user notes", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                perform_installation_detailed(
                    unrelated_dir,
                    register_system_shortcuts=False,
                    allow_upgrade_existing=True,
                    data_dir=root / "data_unused",
                )

            custom_install_dir = root / "MyCustomFairybread"
            custom_install_dir.mkdir()
            (custom_install_dir / "palace_gui.py").write_text("# old", encoding="utf-8")
            local_cfg = {"providers": {"gemini": {"enabled": True, "model": "gemini-4-neon"}}, "ui_settings": {"theme": "custom_user_theme"}}
            (custom_install_dir / "palace_config.json").write_text(json.dumps(local_cfg), encoding="utf-8")

            fake_data_dir = root / "palace_appdata"
            (fake_data_dir / "sessions").mkdir(parents=True)
            (fake_data_dir / "idle_notebooks").mkdir(parents=True)
            (fake_data_dir / "memory.db").write_text("MEMORY-DATA", encoding="utf-8")
            (fake_data_dir / "credentials.json").write_text('{"openai": "enc"}', encoding="utf-8")
            (fake_data_dir / "sessions" / "s1.json").write_text("[]", encoding="utf-8")
            (fake_data_dir / "idle_notebooks" / "n1.md").write_text("idle note", encoding="utf-8")
            (fake_data_dir / "palace_config.json").write_text(json.dumps(local_cfg), encoding="utf-8")

            # Must refuse if allow_upgrade_existing=False
            with self.assertRaises(FileExistsError):
                perform_installation_detailed(
                    custom_install_dir,
                    register_system_shortcuts=False,
                    allow_upgrade_existing=False,
                    data_dir=fake_data_dir,
                )

            # VLC default upgrade: creates backup ZIP, preserves non-Program-Files palace_config.json + Memory + keys
            up_res = perform_installation_detailed(
                custom_install_dir,
                register_system_shortcuts=False,
                allow_upgrade_existing=True,
                keep_existing_settings=True,
                wipe_memory_and_chats=False,
                data_dir=fake_data_dir,
            )
            self.assertTrue(up_res["upgraded_existing"])
            bak_zip = Path(up_res["backup_zip"])
            self.assertTrue(bak_zip.is_file())
            with zipfile.ZipFile(bak_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("data/memory.db", names)
                self.assertIn("data/credentials.json", names)
                self.assertIn("install_dir/palace_config.json", names)
            self.assertEqual(json.loads((custom_install_dir / "palace_config.json").read_text(encoding="utf-8"))["ui_settings"]["theme"], "custom_user_theme")
            self.assertEqual((fake_data_dir / "memory.db").read_text(encoding="utf-8"), "MEMORY-DATA")

            # Opt-in Clean Install + Wipe Memory still keeps credentials.json & creates backup ZIP first
            clean_res = perform_installation_detailed(
                custom_install_dir,
                register_system_shortcuts=False,
                allow_upgrade_existing=True,
                keep_existing_settings=False,
                wipe_memory_and_chats=True,
                data_dir=fake_data_dir,
            )
            self.assertTrue(clean_res["wiped_memory"])
            self.assertEqual(json.loads((custom_install_dir / "palace_config.json").read_text(encoding="utf-8"))["ui_settings"]["theme"], "dark")
            self.assertTrue((fake_data_dir / "credentials.json").is_file())
            self.assertFalse((fake_data_dir / "memory.db").exists())


class GraphicsPromptOptimizationTests(unittest.TestCase):
    def test_visual_refinement_followups_route_to_prompt_duo_as_highres_master(self):
        prior_ctx = (
            "USER: Draw me a sunflower if it was grown on an alien world.\n\n"
            "ASSISTANT: # Alien Sunflower — Master Render (Draft 1)\n"
            '[GENERATE_IMAGE prompt="Ultra-detailed photorealistic environmental macro photograph of an alien sunflower at twilight" '
            'title="Alien Sunflower — Master" size="1024x1024" quality="high"]\n'
            "✓ [ALL TASKS COMPLETED SUCCESSFULLY]"
        )

        class _StaticCtx:
            session_id = "sunflower_refine_test"

            def load_recent(self, max_chars: int = 12000):
                return prior_ctx

            def append_exchange(self, *args, **kwargs):
                return ("q", "a")

        for q in (
            "its still hyper realistic. More photo realistic please",
            "The flower is nice but it's hyper realistic. How about making it photorealistic as if someone took a picture in this alien landscape",
            "Please finish the task. Tasks are supposed to be deligated to AIs for the prompt and then sent to the AI's in charge of creating the image.",
        ):
            reg = ProviderRegistry()
            calls: dict[str, list[str]] = {}
            for pname in ("gemini", "openai", "deepseek", "groq", "qwen", "cohere", "mistral", "cerebras"):
                def _make_fn(n=pname):
                    def _fn(prompt: str) -> str:
                        calls.setdefault(n, []).append(prompt)
                        if n in ("gemini", "openai"):
                            return (
                                '[GENERATE_IMAGE prompt="Unedited handheld 50mm photograph of an alien sunflower at overcast dusk" '
                                'title="Alien Sunflower Field Photo" size="1024x1024" quality="high"]'
                            )
                        return "Should not run on primary prompt duo turn"
                    return _fn
                reg.register(pname, _StubProvider(pname, _make_fn()))

            synth = PalaceSynthesizer(
                "palace_synth",
                _StubProvider(
                    "palace_synth",
                    lambda _p: '[GENERATE_IMAGE prompt="Unedited handheld 50mm photograph of an alien sunflower at overcast dusk" title="Alien Sunflower Field Photo" size="1024x1024" quality="high"]',
                ),
                fallback_providers={},
            )
            orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=synth, context_service=_StaticCtx())
            with patch("palace_theme.prewarm_generated_images") as mock_prewarm, \
                 patch(
                     "palace_config.load_graphics_settings",
                     return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek", "qwen"], "pipeline_mode": "prompt_duo"},
                 ):
                res = orch.run(
                    q,
                    provider_names=["gemini", "openai", "deepseek", "groq", "qwen", "cohere", "mistral", "cerebras"],
                    include_context=True,
                    save_to_context=False,
                    max_rounds=2,
                )
            self.assertEqual(set(res.provider_results.keys()), {"gemini", "openai"}, msg=f"Wrong duo routing for: {q}")
            self.assertEqual(len(calls["gemini"]), 1)
            self.assertEqual(len(calls["openai"]), 1)
            self.assertNotIn("deepseek", calls)
            self.assertEqual(res.peer_rounds, [])
            self.assertIn("YOUR ROLE IS PROMPT OPTIMIZATION", calls["gemini"][0])
            self.assertIn("[VISUAL REFINEMENT FOLLOW-UP", calls["gemini"][0])
            self.assertNotIn("NOT a drawing request", calls["gemini"][0])
            self.assertIn("[GENERATE_IMAGE", res.final_answer or "")
            mock_prewarm.assert_called_once()

    def test_verbose_pass_failover_and_rate_limit_skip_for_graphics_and_code_exclusion(self):
        from synthesizer import is_pass_or_defer_text

        self.assertTrue(is_pass_or_defer_text("[PASS]"))
        self.assertTrue(is_pass_or_defer_text("[PASS] — My strengths are software/architecture, not photoreal rendering."))
        self.assertTrue(is_pass_or_defer_text("[PASS] — Use the appropriate [GENERATE_IMAGE] command."))
        self.assertFalse(
            is_pass_or_defer_text(
                '[PASS] — Here is the tag anyway: [GENERATE_IMAGE prompt="A real dusk photograph of a sunflower" title="Sun"]'
            )
        )

        class _RateLimitThenFailProvider(AIProvider):
            def __init__(self, name: str, err_msg: str):
                self.name = name
                self.err_msg = err_msg
                self.calls: list[str] = []

            def generate(self, prompt: str) -> ProviderResponse:
                self.calls.append(prompt)
                raise RuntimeError(self.err_msg)

        prior_ctx = (
            "USER: Draw a sunflower.\n\n"
            "ASSISTANT: "
            '[GENERATE_IMAGE prompt="A sunlit sunflower on an exoplanet" title="Alien Sunflower Master" size="1024x1024" quality="high"]'
        )

        class _StaticCtx:
            session_id = "failover_429_test"

            def load_recent(self, max_chars: int = 12000):
                return prior_ctx

            def append_exchange(self, *args, **kwargs):
                return ("q", "a")

        reg = ProviderRegistry()
        gem = _RateLimitThenFailProvider("gemini", "429 RESOURCE_EXHAUSTED: Quota exceeded")
        oai_calls: list[str] = []
        ds_calls: list[str] = []

        def _oai_fn(p: str) -> str:
            oai_calls.append(p)
            return "[PASS] — Handing over to GEMINI for execution."

        def _ds_fn(p: str) -> str:
            ds_calls.append(p)
            return (
                '[GENERATE_IMAGE prompt="Raw unedited 10-year-old camera JPEG of an alien sunflower at dusk" '
                'title="Alien Sunflower — Actual Field Photograph" size="1024x1024" quality="high"]'
            )

        reg.register("gemini", gem)
        reg.register("openai", _StubProvider("openai", _oai_fn))
        reg.register("deepseek", _StubProvider("deepseek", _ds_fn))
        synth = PalaceSynthesizer("palace_synth", _StubProvider("palace_synth", lambda p: "UNEXPECTED"), fallback_providers={})
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=synth, context_service=_StaticCtx())

        with patch("palace_theme.prewarm_generated_images") as mock_prewarm:
            res = orch.run(
                "its still hyper realistic. More photo realistic please",
                provider_names=["gemini", "openai", "deepseek"],
                include_context=True,
                save_to_context=False,
                max_rounds=2,
            )
        self.assertEqual(len(gem.calls), 1)  # 429 skips redundant retry and fails over immediately
        self.assertEqual(len(oai_calls), 1)
        self.assertEqual(len(ds_calls), 1)
        self.assertIn("[GRAPHICS FAILOVER — YOU ARE THE ACTIVE PROMPT OPTIMIZER]", ds_calls[0])
        self.assertIn("Actual Field Photograph", res.final_answer or "")
        self.assertNotIn("[PASS]", res.final_answer or "")
        mock_prewarm.assert_called_once()

        # Coding prompt mentioning renderer/pipeline must remain drawing_mode='none'
        code_calls: list[str] = []
        reg_code = ProviderRegistry()
        reg_code.register("deepseek", _StubProvider("deepseek", lambda p: (code_calls.append(p) or "Fixed the renderer pipeline bug.")))
        reg_code.register("openai", _StubProvider("openai", lambda _p: "[PASS] — My strengths are visual design, deferring."))
        synth_code = PalaceSynthesizer("palace_synth", _StubProvider("palace_synth", lambda _p: "UNEXPECTED"), fallback_providers={})
        orch_code = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_code), synthesizer=synth_code, context_service=_StaticCtx())
        with patch("palace_theme.prewarm_generated_images") as mock_code_prewarm:
            res_code = orch_code.run(
                "Fix the photorealistic renderer pipeline bug in palace_theme.py",
                provider_names=["deepseek", "openai"],
                include_context=True,
                save_to_context=False,
                max_rounds=1,
            )
        self.assertIn("NOT a drawing request", code_calls[0])
        self.assertIn("Fixed the renderer pipeline bug.", res_code.final_answer or "")
        mock_code_prewarm.assert_not_called()

        # Synthesizer itself filters [PASS] — deferrals out when another peer returned real text
        s_res = synth.synthesize(
            "Explain X",
            {
                "gemini": ProviderResult(provider_name="gemini", response=ProviderResponse(text="[PASS] — Deferring to DeepSeek", model="m", provider="gemini")),
                "deepseek": ProviderResult(provider_name="deepseek", response=ProviderResponse(text="Direct explanation of X.", model="m", provider="deepseek")),
            },
        )
        self.assertEqual(s_res.text, "Direct explanation of X.")


class ExperimentalModeAutoResumeTests(unittest.TestCase):
    def test_watchdog_preserves_experimental_handoff_and_single_circuit_breaker_count(self):
        import palace_ouroboros
        import palace_watchdog

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            sandbox = root / "sandbox"
            staging = sandbox / "staging"
            live = root / "live"
            repo = root / "repo"
            editions = sandbox / "editions"
            for d in (sandbox, staging, live, repo, editions):
                d.mkdir(parents=True, exist_ok=True)
            (staging / "memory_service.py").write_text("# test\n", encoding="utf-8")
            (live / "memory_service.py").write_text("# test\n", encoding="utf-8")
            (repo / "memory_service.py").write_text("# test\n", encoding="utf-8")

            handoff_path = sandbox / "reboot_handoff.json"
            hb_path = sandbox / "palace_ready_heartbeat.json"

            with patch.object(palace_ouroboros, "SANDBOX_ROOT", sandbox), \
                 patch.object(palace_ouroboros, "STAGING_DIR", staging), \
                 patch.object(palace_ouroboros, "LIVE_DIR", live), \
                 patch.object(palace_ouroboros, "SOURCE_REPO_DIR", repo), \
                 patch.object(palace_ouroboros, "EDITIONS_DIR", editions), \
                 patch.object(palace_ouroboros, "HANDOFF_PATH", handoff_path), \
                 patch.object(palace_ouroboros, "READY_HEARTBEAT_PATH", hb_path), \
                 patch.object(palace_watchdog, "SANDBOX_ROOT", sandbox), \
                 patch.object(palace_watchdog, "STAGING_DIR", staging), \
                 patch.object(palace_watchdog, "LIVE_DIR", live), \
                 patch.object(palace_watchdog, "SOURCE_REPO_DIR", repo), \
                 patch.object(palace_watchdog, "HANDOFF_PATH", handoff_path), \
                 patch.object(palace_watchdog, "READY_HEARTBEAT_PATH", hb_path), \
                 patch.object(palace_watchdog, "WATCHDOG_LOG_PATH", sandbox / "wd.log"), \
                 patch.object(palace_watchdog, "validate_staged_palace", return_value={"passed": True, "py_compile": "pass", "unittest_passed": True}), \
                 patch.object(palace_watchdog, "backup_live_to_last_known_good"), \
                 patch.object(palace_watchdog, "ensure_golden_baseline_edition"), \
                 patch.object(palace_watchdog, "create_code_edition_snapshot"), \
                 patch.object(palace_watchdog, "_stop_existing_palace_gui"):

                ok_w, msg_w, _payload = palace_ouroboros.write_reboot_handoff(
                    reason="experimental_agent_live_patch",
                    applied_diff_summary="GEMINI: Improve search",
                    test_results={"py_compile": "pass", "unittest_passed": True},
                    extra_continuity={
                        "auto_resume_idle": True,
                        "idle_transcript": [{"speaker": "gemini", "content": "Patched FTS query."}],
                        "idle_remaining_seconds": 4321,
                        "idle_tokens_used": 12345,
                        "idle_spend_usd": 0.42,
                        "idle_saved_notes": 2,
                        "idle_sent_emails": 1,
                    },
                )
                self.assertTrue(ok_w, msg_w)

                def _fake_launch():
                    hb_path.write_text(
                        json.dumps({"pid": 99999, "status": "READY", "timestamp": time.time() + 1.0}),
                        encoding="utf-8",
                    )

                with patch.object(palace_watchdog, "_launch_palace_on_interactive_desktop", side_effect=_fake_launch):
                    ok_r, msg_r = palace_watchdog.perform_hot_reboot(
                        reason="ouroboros_self_upgrade",
                        diff_summary="GEMINI: Improve search",
                        skip_tests=True,
                        preserve_existing_handoff=True,
                    )
                self.assertTrue(ok_r, msg_r)

                saved = json.loads(handoff_path.read_text(encoding="utf-8"))
                self.assertFalse(saved["consumed"])
                self.assertEqual(saved["reboot"]["reason"], "experimental_agent_live_patch")
                self.assertEqual(saved["reboot"]["reboot_count_in_window"], 1)
                self.assertTrue(saved["reboot"]["test_results"]["unittest_passed"])
                cont = saved["continuity"]
                self.assertTrue(cont["auto_resume_idle"])
                self.assertEqual(cont["idle_remaining_seconds"], 4321)
                self.assertEqual(cont["idle_tokens_used"], 12345)
                self.assertAlmostEqual(cont["idle_spend_usd"], 0.42, places=4)
                self.assertEqual(len(cont["idle_transcript"]), 1)

    def test_idle_session_manager_and_window_resume_without_wiping_state(self):
        from idle_service import IdleMailboxStore, IdleMemoryStore, IdleSessionManager
        from palace_gui import PalaceWindow
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cfg_p = root / "palace_config.json"
            mem = IdleMemoryStore(root / "idle_mem.md")
            mb = IdleMailboxStore(root / "mailbox.json")
            mgr = IdleSessionManager(idle_memory=mem, mailbox=mb, config_path=cfg_p)
            mgr.transcript = [{"speaker": "cohere", "content": "Previous turn before reboot."}]
            mgr.remaining_seconds = 1440
            mgr.tokens_used_this_session = 8800
            mgr.spend_usd_this_session = 0.19
            mgr.saved_notes_this_session = 3
            mgr.sent_emails_this_session = 1
            mgr.status = "Ready"
            mgr.resume_session()
            self.assertTrue(mgr.is_idle_mode)
            self.assertEqual(mgr.status, "Active")
            self.assertEqual(mgr.remaining_seconds, 1440)
            self.assertEqual(mgr.tokens_used_this_session, 8800)
            self.assertAlmostEqual(mgr.spend_usd_this_session, 0.19, places=4)
            self.assertEqual(mgr.saved_notes_this_session, 3)
            self.assertEqual(mgr.sent_emails_this_session, 1)
            self.assertEqual(len(mgr.transcript), 1)

            store = SessionStore(root / "sess_root")
            win = PalaceWindow(store=store, palace_factory=lambda ctx: build_palace({}, context_service=ctx))
            try:
                continuity = {
                    "auto_resume_idle": True,
                    "idle_transcript": [
                        {"speaker": "cohere", "content": "Applied live FTS patch."},
                    ],
                    "idle_remaining_seconds": 1440,
                    "idle_tokens_used": 8800,
                    "idle_spend_usd": 0.19,
                    "idle_saved_notes": 3,
                    "idle_sent_emails": 1,
                }
                win.resume_idle_session(continuity, "COHERE: FTS synonym patch", auto_step=False)
                self.assertEqual(win.workspace_tabs.currentIndex(), 1)
                self.assertTrue(win.idle_switch_btn.isChecked())
                self.assertEqual(win.current_profile, "Idle")
                self.assertEqual(win.idle_manager.status, "Active")
                self.assertEqual(win.idle_manager.remaining_seconds, 1440)
                self.assertEqual(win.idle_manager.tokens_used_this_session, 8800)
                self.assertAlmostEqual(win.idle_manager.spend_usd_this_session, 0.19, places=4)
                self.assertEqual(len(win.idle_manager.transcript), 2)
                self.assertIn("Ouroboros Hot-Reboot Complete", win.idle_manager.transcript[-1]["content"])
                self.assertFalse(win.composer.isEnabled())

                # Rollback banner check
                win.resume_idle_session(
                    continuity,
                    "BAD: Broken patch",
                    rolled_back=True,
                    rollback_reason="Timed out waiting for READY",
                    auto_step=False,
                )
                self.assertIn("Ouroboros Rollback", win.idle_manager.transcript[-1]["content"])
                self.assertIn("Timed out waiting for READY", win.idle_manager.transcript[-1]["content"])
            finally:
                win.idle_timer.stop()
                win.idle_auto_timer.stop()
                win.close()
                app.processEvents()

    def test_experimental_preflight_unittest_gate_rejects_broken_patch_and_reverts(self):
        from idle_service import IdleMailboxStore, IdleMemoryStore, IdleSessionManager
        import palace_config
        import palace_ouroboros
        import subprocess

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cfg_p = root / "palace_config.json"
            palace_config.save_idle_settings(
                {"allow_live_self_modify": True, "share_source_code": True, "idle_submode": "self_improve"},
                config_path=cfg_p,
            )
            mem = IdleMemoryStore(root / "idle_mem.md")
            mb = IdleMailboxStore(root / "mailbox.json")
            mgr = IdleSessionManager(idle_memory=mem, mailbox=mb, config_path=cfg_p)
            mgr.is_idle_mode = True
            mgr.status = "Active"

            bad_reply = (
                '[IDLE_PATCH file="memory_service.py" summary="Expand synonyms"]\n'
                '<<<TARGET\n'
                'return " OR ".join(f\'"{t}"*\' for t in terms)\n'
                '===REPLACE\n'
                'return _SYNONYMS\n'
                '>>>\n'
                '[/IDLE_PATCH]'
            )
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "sync_live_to_staging") as mock_sync, \
                 patch.object(palace_ouroboros, "stage_palace_replace", return_value=(True, "compiled cleanly")), \
                 patch.object(
                     palace_ouroboros,
                     "validate_staged_palace",
                     return_value={"passed": False, "unittest_output": "NameError: name '_SYNONYMS' is not defined"},
                 ) as mock_val, \
                 patch.object(subprocess, "Popen") as mock_popen:
                msgs = mgr.run_exchange_round({
                    "cohere": lambda _p: bad_reply,
                    "deepseek": lambda _p: "[PATCH_APPROVE]" if "PENDING CODE PATCH" in _p else "[PASS]",
                })

            self.assertEqual(mock_sync.call_count, 2)
            mock_val.assert_called_once_with(run_unit_tests=True)
            mock_popen.assert_not_called()
            self.assertEqual(mb.list_messages(), [])
            self.assertTrue(msgs)
            combined = "\n".join(m.get("content", "") for m in msgs)
            self.assertIn("Live Patch Rejected by Preflight Unit Tests", combined)
            self.assertIn("NameError: name '_SYNONYMS' is not defined", combined)


class VoiceStopLayoutAndMemoryTests(unittest.TestCase):
    def test_composer_two_row_and_live_bar_zero_clipping(self):
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            store = SessionStore(tmp_p)
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg,
            )
            win._memory_db_path = lambda: tmp_p / "mem.db"
            try:
                win.show()
                for w, h in ((1024, 700), (1120, 740)):
                    win.resize(w, h)
                    app.processEvents()

                    # Idle state: auto-hiding live bar stays hidden and zero clipping
                    self.assertTrue(win.composer_live_bar.isHidden())
                    audit_idle = audit_palace_window_geometry(win)
                    self.assertEqual(
                        audit_idle["clipped_widget_count"],
                        0,
                        msg=f"Idle {w}x{h} clipped: {audit_idle.get('clipped_widgets')}",
                    )

                    # Live Voice active state: meter, mute, and end-talk controls visible
                    win.voice_level_badge.setText("🎙 ▁▂▃▄▅▆  42% · Live Voice")
                    win.voice_level_badge.show()
                    win.voice_mute_btn.show()
                    win.end_talk_btn.show()
                    win._sync_composer_live_bar_visibility()
                    app.processEvents()
                    self.assertFalse(win.composer_live_bar.isHidden())
                    audit_voice = audit_palace_window_geometry(win)
                    self.assertEqual(
                        audit_voice["clipped_widget_count"],
                        0,
                        msg=f"LiveVoice {w}x{h} clipped: {audit_voice.get('clipped_widgets')}",
                    )

                    # Live Voice + Busy state: steer & stop buttons visible alongside live controls
                    win.set_busy(True)
                    app.processEvents()
                    self.assertFalse(win.steer_button.isHidden())
                    self.assertFalse(win.stop_button.isHidden())
                    audit_busy = audit_palace_window_geometry(win)
                    self.assertEqual(
                        audit_busy["clipped_widget_count"],
                        0,
                        msg=f"LiveVoice+Busy {w}x{h} clipped: {audit_busy.get('clipped_widgets')}",
                    )

                    # Restore idle state cleanly
                    win.set_busy(False)
                    win.stop_all_voice_modes()
                    app.processEvents()
                    self.assertTrue(win.composer_live_bar.isHidden())
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()

    def test_voice_stop_mute_generation_and_close_cleanup(self):
        import threading
        from palace_gui import PalaceWindow
        from session_store import SessionStore
        from voice_companion import VoiceCompanion

        class _FakeSess:
            def __init__(self):
                self.muted = False
                self.stop_calls: list[tuple[str, bool]] = []

            def stop(self, filename: str = "x.wav", *, discard: bool = False):
                self.stop_calls.append((filename, discard))
                return None

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            store = SessionStore(tmp_p)
            sid = store.selected
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg,
            )
            win._memory_db_path = lambda: tmp_p / "mem.db"
            win.show()
            app.processEvents()

            win._activate_talk_only_mode(auto_start_live_voice=False)
            app.processEvents()
            self.assertTrue(win._talk_only_mode)
            self.assertFalse(win.end_talk_btn.isHidden())
            self.assertFalse(win.composer_live_bar.isHidden())

            fake_sess = _FakeSess()
            win._active_voice_session = fake_sess
            win._toggle_voice_mute(True)
            self.assertTrue(fake_sess.muted)
            self.assertIn("Unmute", win.voice_mute_btn.text())

            gen_before = win._voice_session_gen
            with patch("voice_service.stop_speaking") as mock_stop_speaking, \
                 patch.object(win, "_on_live_voice_utterance") as mock_utt:
                win.stop_all_voice_modes()
                app.processEvents()

            self.assertEqual(win._voice_session_gen, gen_before + 1)
            self.assertEqual(len(fake_sess.stop_calls), 1)
            self.assertIs(fake_sess.stop_calls[0][1], True)
            mock_utt.assert_not_called()
            mock_stop_speaking.assert_called_once()
            self.assertFalse(win._talk_only_mode)
            self.assertTrue(win.end_talk_btn.isHidden())
            self.assertTrue(win.composer_live_bar.isHidden())
            self.assertFalse(win.live_voice_button.isChecked())

            # Normal mode switch exits Talk Mode Only as well
            win._activate_talk_only_mode(auto_start_live_voice=False)
            app.processEvents()
            self.assertTrue(win._talk_only_mode)
            win._activate_normal_mode_from_menu()
            app.processEvents()
            self.assertFalse(win._talk_only_mode)
            self.assertTrue(win.end_talk_btn.isHidden())

            # Stale generation cancellation drops delayed VoiceCompanionWorker output
            win._activate_talk_only_mode(auto_start_live_voice=False)
            app.processEvents()
            entered = threading.Event()
            release = threading.Event()

            def _slow_reply(_prompt: str) -> str:
                entered.set()
                release.wait(3.0)
                return "SHOULD_BE_DISCARDED"

            win._voice_companion = VoiceCompanion(llm_callable=_slow_reply)
            win.composer.setPlainText("Remember blue")
            win.send_message()
            self.assertTrue(entered.wait(3.0))
            win.stop_all_voice_modes()
            release.set()

            deadline = time.monotonic() + 5.0
            while win._voice_threads and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.02)
            app.processEvents()

            self.assertFalse(
                any("SHOULD_BE_DISCARDED" in (m.get("content") or "") for m in store.messages(sid)),
                msg="Stale voice response must not be stored after stop_all_voice_modes()",
            )

            # Force close cleanly stops active voice session
            fake_sess2 = _FakeSess()
            win._active_voice_session = fake_sess2
            win._force_quit = True
            win.close()
            app.processEvents()
            self.assertEqual(len(fake_sess2.stop_calls), 1)
            self.assertIs(fake_sess2.stop_calls[0][1], True)

    def test_shared_memory_read_write_voice_and_orchestrator(self):
        from memory_service import MemoryService, extract_and_save_memory_tags
        from session_store import SessionStore
        from voice_companion import VoiceCompanion

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            db_p = tmp_p / "mem.db"
            mem_svc = MemoryService(db_path=db_p)

            # 1. Explicit [SAVE_MEMORY ...] extraction & retrieval
            cleaned, saved = extract_and_save_memory_tags(
                'Sure! [SAVE_MEMORY summary="Fav color" fact="Brett prefers cobalt blue"]',
                mem_svc,
                session_id="s1",
                replace_with_badge=True,
            )
            self.assertEqual(len(saved), 1)
            self.assertIn("Saved to Memory Palace", cleaned)
            search_res = mem_svc.search("cobalt blue")
            self.assertTrue(search_res.succeeded)
            self.assertIn("cobalt blue", search_res.context)

            # 2. backfill_from_sessions indexes phase='voice_chat'
            store_root = tmp_p / "store"
            st = SessionStore(store_root)
            sid = st.selected
            st.context(sid).append_exchange(
                "Where is the staging sandbox located?",
                "The staging sandbox lives at C:\\Palace_Idle_Sandbox\\staging.",
                contributors=["gemini"],
                answer_speaker_id="voice_companion",
                answer_phase="voice_chat",
            )
            added = mem_svc.backfill_from_sessions(store_root)
            self.assertGreaterEqual(added, 1)
            bf_res = mem_svc.search("Palace_Idle_Sandbox")
            self.assertTrue(bf_res.succeeded)
            self.assertIn("Palace_Idle_Sandbox", bf_res.context)

            # 3. VoiceCompanion Talk Mode read + write + No-History block
            prompts_seen: list[str] = []
            vc_talk = VoiceCompanion(
                llm_callable=lambda p: (
                    prompts_seen.append(p),
                    'I remember cobalt blue! [SAVE_MEMORY summary="Coffee" fact="Flat white with oat milk"]',
                )[1]
            )
            dec_talk = vc_talk.respond(
                "Save my coffee order",
                talk_only=True,
                memory_context="Fav color: cobalt blue",
                allow_memory_write=True,
            )
            self.assertIn("Fav color: cobalt blue", prompts_seen[-1])
            self.assertEqual(len(dec_talk.memory_saves), 1)
            self.assertEqual(dec_talk.memory_saves[0]["fact"], "Flat white with oat milk")
            self.assertNotIn("[SAVE_MEMORY", dec_talk.spoken_reply)

            dec_no_hist = vc_talk.respond(
                "Save tea order",
                talk_only=True,
                memory_context="",
                allow_memory_write=False,
            )
            self.assertEqual(dec_no_hist.memory_saves, [])

            # 4. VoiceCompanion Live JSON save_memory parsing
            vc_live = VoiceCompanion(
                llm_callable=lambda _p: json.dumps({
                    "action": "chat",
                    "spoken_reply": "Saved your audio interface setup.",
                    "delegated_task": "",
                    "steer_note": "",
                    "save_memory": {"summary": "Audio interface", "fact": "Focusrite Scarlett 2i2"},
                })
            )
            dec_live = vc_live.respond(
                "Remember my interface",
                talk_only=False,
                memory_context="Fav color: cobalt blue",
                allow_memory_write=True,
            )
            self.assertEqual(len(dec_live.memory_saves), 1)
            self.assertIn("Focusrite Scarlett 2i2", dec_live.memory_saves[0]["fact"])

            # 5. PalaceOrchestrator executes [SAVE_MEMORY ...] when include_memory=True and skips when False
            reg = ProviderRegistry()
            reg.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: 'Noted! [SAVE_MEMORY summary="Orch Coffee" fact="Long black no sugar"]',
                ),
            )
            orch = PalaceOrchestrator(mem_svc, ProviderDispatcher(reg), synthesizer=None)
            res_on = orch.run("Please remember my coffee order", provider_names=["gemini"], include_memory=True)
            synth_txt = res_on.synthesis.text if res_on.synthesis else ""
            self.assertIn("Saved to Memory Palace", synth_txt)
            self.assertIn("Long black no sugar", mem_svc.search("Long black no sugar").context)

            reg2 = ProviderRegistry()
            reg2.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: 'Ephemeral! [SAVE_MEMORY summary="NoHist Secret" fact="Must not persist offline"]',
                ),
            )
            orch2 = PalaceOrchestrator(mem_svc, ProviderDispatcher(reg2), synthesizer=None)
            orch2.run("Remember temporarily", provider_names=["gemini"], include_memory=False)
            self.assertNotIn("Must not persist offline", mem_svc.search("Must not persist offline").context or "")

    def test_tts_cost_per_char_and_per_minute(self):
        from cost_service import emit_tts_cost, estimate_tts_cost_usd, register_cost_listener, unregister_cost_listener

        self.assertEqual(estimate_tts_cost_usd("system:sapi5", 30.0, char_count=500), 0.0)
        self.assertAlmostEqual(estimate_tts_cost_usd("cartesia:sonic-2", 5.0, char_count=1000), 0.045, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("elevenlabs:eleven_flash_v2_5", 5.0, char_count=1000), 0.18, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("groq:canopylabs/orpheus-v1-english", 5.0, char_count=1000), 0.022, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("deepgram:aura-2-thalia-en", 5.0, char_count=1000), 0.025, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("openai:gpt-4o-mini-tts", 60.0), 0.015, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("gemini:gemini-3.8-flash-lite-tts", 60.0), 0.012, places=6)

        events: list[dict] = []
        register_cost_listener(events.append)
        try:
            cost = emit_tts_cost("cartesia:sonic-2", 2.0, char_count=200)
        finally:
            unregister_cost_listener(events.append)
        self.assertAlmostEqual(cost, 0.009, places=6)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["provider"], "cartesia")
        self.assertEqual(events[0]["char_count"], 200)

    def test_live_volume_slider_and_waveout_error_fallback(self):
        import threading
        import voice_service
        from palace_gui import ManageAIsDialog
        from voice_service import get_live_volume, load_voice_settings, save_voice_settings, set_live_volume

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            save_voice_settings(
                {"tts_engine": "openai", "tts_fallback_engine": "auto", "voice_name": "ash", "volume_percent": 90},
                config_path=cfg,
            )
            self.assertEqual(get_live_volume(cfg), 90)
            set_live_volume(35, config_path=cfg)
            self.assertEqual(get_live_volume(cfg), 35)

            dlg = ManageAIsDialog(config_path=cfg, initial_page="Voice & Audio")
            dlg.show()
            app.processEvents()
            dlg.voice_vol_slider.setValue(42)
            dlg._flush_live_volume_save()
            app.processEvents()
            self.assertEqual(get_live_volume(cfg), 42)
            # Persists volume immediately without clicking Save or clobbering other fields
            reloaded = load_voice_settings(cfg)
            self.assertEqual(reloaded["volume_percent"], 42)
            self.assertEqual(reloaded["voice_name"], "ash")
            dlg.reject()
            dlg.close()

            # Simulate waveOutWrite failure on primary (OpenAI) -> fallback to Gemini + meta event
            class _FakeCredStore:
                def get_api_key(self, name: str) -> str:
                    return {"openai": "sk_fake", "gemini": "gk_fake"}.get(name, "")

            attempt_counter = {"n": 0}

            class _FakeWaveOut:
                def __init__(self, **_kw):
                    attempt_counter["n"] += 1
                    self._idx = attempt_counter["n"]

                def write(self, _pcm: bytes, _cancel, **_kw) -> bool:
                    return self._idx >= 2  # Fail first (OpenAI), succeed second (Gemini)

                def drain(self, _cancel) -> None:
                    return None

                def stop(self) -> None:
                    return None

            metas: list[dict] = []
            done = threading.Event()
            with patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), \
                 patch.object(voice_service, "_WaveOutStream", _FakeWaveOut), \
                 patch.object(voice_service, "_stream_openai_pcm", return_value=iter([b"\x01\x00" * 120])), \
                 patch.object(voice_service, "_synthesize_gemini_pcm", return_value=(b"\x02\x00" * 120, 24000, "gemini-3.8-flash-lite-tts")):
                ok = voice_service.speak_agent_response(
                    "Testing audio fallback.",
                    config_path=cfg,
                    credential_store=_FakeCredStore(),
                    on_speech_meta=metas.append,
                    on_finished=done.set,
                )
                self.assertTrue(ok)
                self.assertTrue(done.wait(3.0))
            self.assertEqual(len(metas), 1)
            self.assertTrue(metas[0]["fell_back"])
            self.assertEqual(metas[0]["engine_id"], "gemini")
            self.assertIn("openai", metas[0]["fallback_reason"])

            # With fallback='none' and failing primary write -> on_error fires loudly
            save_voice_settings({"tts_engine": "openai", "tts_fallback_engine": "none", "volume_percent": 80}, config_path=cfg)
            errs: list[str] = []
            done2 = threading.Event()

            class _AlwaysFailWaveOut:
                def __init__(self, **_kw):
                    pass

                def write(self, _pcm: bytes, _cancel, **_kw) -> bool:
                    return False

                def drain(self, _cancel) -> None:
                    return None

                def stop(self) -> None:
                    return None

            with patch.dict(os.environ, {"QT_QPA_PLATFORM": "windows"}), \
                 patch.object(voice_service, "_WaveOutStream", _AlwaysFailWaveOut), \
                 patch.object(voice_service, "_stream_openai_pcm", return_value=iter([b"\x01\x00" * 120])):
                voice_service.speak_agent_response(
                    "Testing strict no-fallback error.",
                    config_path=cfg,
                    credential_store=_FakeCredStore(),
                    on_error=errs.append,
                    on_finished=done2.set,
                )
                self.assertTrue(done2.wait(3.0))
            self.assertEqual(len(errs), 1)
            self.assertIn("openai", errs[0].lower())

    def test_voice_companion_all_8_providers_primary_and_fallback(self):
        from voice_companion import VoiceCompanion

        all_8 = ("gemini", "openai", "deepseek", "groq", "cerebras", "qwen", "cohere", "mistral")

        class _AllCreds:
            def get_api_key(self, name: str) -> str:
                return f"key_{name}" if name in all_8 else ""

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            vc = VoiceCompanion(config_path=cfg, credential_store=_AllCreds())
            cands = vc._build_provider_candidates(talk_only=True, preferred_provider="qwen", fallback_provider="mistral")
            names = [n for n, _fn in cands]
            for req_p in all_8:
                self.assertIn(req_p, names)
            self.assertEqual(names[0], "qwen")
            self.assertEqual(names[1], "mistral")

            no_fb = vc._build_provider_candidates(talk_only=True, preferred_provider="qwen", fallback_provider="none")
            self.assertEqual([n for n, _fn in no_fb], ["qwen"])

            # Simulate primary ('qwen') failing -> fallback ('mistral') answers with explicit fallback metadata
            def _fail_qwen(_p: str) -> str:
                raise RuntimeError("qwen 503 timeout")

            def _ok_mistral(_p: str) -> str:
                return "Mistral answering after Qwen timed out."

            with patch.object(
                vc,
                "_build_provider_candidates",
                side_effect=lambda **_kw: (
                    setattr(vc, "_last_models", {"qwen": "Qwen/Qwen3.8-27B", "mistral": "mistral-small-latest"}),
                    setattr(vc, "_last_requested_provider", "qwen"),
                    setattr(vc, "_candidate_skip_reasons", []),
                    [("qwen", _fail_qwen), ("mistral", _ok_mistral)],
                )[-1],
            ):
                dec = vc.respond("Say hello", talk_only=True)
            self.assertEqual(dec.provider_used, "mistral")
            self.assertEqual(dec.model_used, "mistral-small-latest")
            self.assertEqual(dec.requested_provider, "qwen")
            self.assertTrue(dec.fell_back)
            self.assertIn("qwen", dec.fallback_reason.lower())

    def test_voice_ui_brain_speaker_badges_handoff_memory_and_zero_clipping(self):
        from memory_service import MemoryService
        from palace_gui import ManageAIsDialog, PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore
        from voice_companion import VoiceCompanionDecision
        from voice_service import is_loopback_audio_device

        self.assertTrue(is_loopback_audio_device("Stereo Mix (Realtek(R) Audio)"))
        self.assertFalse(is_loopback_audio_device("Microphone (Realtek(R) Audio)"))

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            mem_db = tmp_p / "mem.db"
            store = SessionStore(tmp_p)
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True, "groq": True},
                config_path=cfg,
            )
            win._memory_db_path = lambda: mem_db
            try:
                win.show()
                # 1. Verify MemoryService import works end-to-end in Voice Memory helpers
                saved = win._save_voice_memories(
                    [{"summary": "Fav editor", "fact": "Brett prefers Neovim with Lua"}],
                    author="deepseek",
                )
                self.assertEqual(len(saved), 1)
                win._persist_voice_exchange("🎙 Remember my tea order", "Noted, peppermint tea!", provider_used="deepseek")
                ms = MemoryService(db_path=mem_db)
                self.assertIn("Neovim", ms.search("Neovim").context)
                self.assertIn("peppermint tea", ms.search("peppermint tea").context)

                # 2. Verify 🧠 Thinking AI + 🔊 Speaking Voice attribution & switch/fallback dividers in chat HTML
                dec1 = VoiceCompanionDecision(
                    action="chat",
                    spoken_reply="Hi from DeepSeek.",
                    provider_used="deepseek",
                    model_used="deepseek-chat",
                    requested_provider="deepseek",
                )
                idx1 = win._deliver_voice_companion_reply(
                    user_disp="🎙 Hello",
                    raw_user_for_store="🎙 Hello",
                    disp_reply="Hi from DeepSeek.",
                    spoken_reply="Hi from DeepSeek.",
                    decision=dec1,
                    req_gen=win._voice_session_gen,
                    append_user_msg=True,
                    persist_exchange=False,
                    speak_aloud=False,
                )
                win.chat_items[idx1]["tts_label"] = "OpenAI (Sage)"

                dec2 = VoiceCompanionDecision(
                    action="chat",
                    spoken_reply="Now Gemini took over.",
                    provider_used="gemini",
                    model_used="gemini-2.5-flash",
                    requested_provider="openai",
                    fell_back=True,
                    fallback_reason="429 quota",
                )
                idx2 = win._deliver_voice_companion_reply(
                    user_disp="🎙 Switch",
                    raw_user_for_store="🎙 Switch",
                    disp_reply="Now Gemini took over.",
                    spoken_reply="Now Gemini took over.",
                    decision=dec2,
                    req_gen=win._voice_session_gen,
                    append_user_msg=True,
                    persist_exchange=False,
                    speak_aloud=False,
                )
                win.chat_items[idx2]["tts_label"] = "Windows Offline (David)"
                win.chat_items[idx2]["tts_fallback_note"] = "fallback from openai"
                win._render_chat_items()
                app.processEvents()

                html_out = win.chat.toHtml()
                self.assertIn("DeepSeek", html_out)
                self.assertIn("deepseek-chat", html_out)
                self.assertIn("OpenAI (Sage)", html_out)
                self.assertIn("Gemini", html_out)
                self.assertIn("took over", html_out)
                self.assertIn("Windows Offline (David)", html_out)

                # 3. Verify ManageAIsDialog inline external key prompt & loopback mic warning
                dlg = ManageAIsDialog(config_path=cfg, initial_page="Voice & Audio")
                dlg.show()
                app.processEvents()
                cart_idx = dlg.tts_engine_combo.findData("cartesia")
                self.assertGreaterEqual(cart_idx, 0)
                with patch.object(dlg.credential_store, "get_api_key", return_value=""):
                    dlg.tts_engine_combo.setCurrentIndex(cart_idx)
                    app.processEvents()
                    self.assertFalse(dlg.tts_inline_key_frame.isHidden())
                    sys_idx = dlg.tts_engine_combo.findData("system")
                    dlg.tts_engine_combo.setCurrentIndex(sys_idx)
                    app.processEvents()
                    self.assertTrue(dlg.tts_inline_key_frame.isHidden())
                dlg.mic_device_combo.addItem("Stereo Mix (Realtek(R) Audio)", "Stereo Mix (Realtek(R) Audio)")
                dlg.mic_device_combo.setCurrentText("Stereo Mix (Realtek(R) Audio)")
                app.processEvents()
                self.assertFalse(dlg.mic_loopback_warn_lbl.isHidden())
                dlg.reject()
                dlg.close()

                # 4. Verify zero clipping at 1024x700 and 1120x740 with 🧠 + 🔊 pills + Live Voice + Busy controls
                win._activate_talk_only_mode(auto_start_live_voice=False)
                win.voice_level_badge.setText("🎙 ▁▂▃▄▅▆ 42% · Listening")
                win.voice_level_badge.show()
                win.voice_mute_btn.show()
                win._sync_composer_live_bar_visibility()
                for w, h in ((1024, 700), (1120, 740)):
                    win.resize(w, h)
                    win.set_busy(False)
                    app.processEvents()
                    a1 = audit_palace_window_geometry(win)
                    self.assertEqual(a1["clipped_widget_count"], 0, msg=f"Voice {w}x{h} clipped: {a1.get('clipped_widgets')}")

                    win.set_busy(True)
                    win._on_voice_level_update(42, "▁▂▃▄▅▆", True)
                    app.processEvents()
                    a2 = audit_palace_window_geometry(win)
                    self.assertEqual(a2["clipped_widget_count"], 0, msg=f"Voice+Busy {w}x{h} clipped: {a2.get('clipped_widgets')}")
                win.set_busy(False)
                win.stop_all_voice_modes()
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()


class AuditFixRegressionTests(unittest.TestCase):
    def test_dpapi_encrypt_fails_closed_when_cryptprotect_fails(self):
        import ctypes
        import credential_store

        if os.name != "nt":
            return
        with patch.object(ctypes.windll.crypt32, "CryptProtectData", return_value=0):
            with self.assertRaises(RuntimeError):
                credential_store.dpapi_encrypt("secret-api-key-123")

    def test_memory_upsert_distinct_bodies_with_same_summary_and_project_fallback(self):
        from memory_service import SQLiteMemoryIndex

        with tempfile.TemporaryDirectory() as tmp:
            idx = SQLiteMemoryIndex(Path(tmp) / "mem.db")
            id1 = idx.upsert("Repeated title", "First distinct body", wing="w", project="p1")
            id2 = idx.upsert("Repeated title", "Second distinct body", wing="w", project="p1")
            id1_dup = idx.upsert("Repeated title", "First distinct body", wing="w", project="p1")
            self.assertNotEqual(id1, id2)
            self.assertEqual(id1, id1_dup)
            self.assertEqual(idx.count(wing="w"), 2)

            idx.upsert("Other project note", "Other secret", wing="w", project="p2")
            no_kw_p1 = idx.search("!!!", wing="w", project="p1", limit=10)
            self.assertTrue(all(item.get("project") == "p1" for item in no_kw_p1))

    def test_access_policy_command_bypass_defenses_and_optional_read_block(self):
        from access_policy import evaluate_command_access, evaluate_path_access
        from workspace_tools import execute_readonly_workspace_tools_in_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parent = root / "workspace"
            secret = parent / "Secret"
            secret.mkdir(parents=True)
            secret_file = secret / "notes.txt"
            secret_file.write_text("top secret line\n", encoding="utf-8")

            perms = {
                "permission_mode": "turbo",
                "write_exclusions": [{"path": str(secret), "include_subdirs": True}],
            }
            rel_dec = evaluate_command_access(r"del Secret\notes.txt", cwd=parent, permissions=perms)
            self.assertEqual((rel_dec.decision, rel_dec.excluded), ("ask", True))

            enc_dec = evaluate_command_access("powershell -EncodedCommand ZABlAGwA", cwd=parent, permissions=perms)
            self.assertEqual((enc_dec.decision, enc_dec.excluded), ("ask", True))

            with patch.dict(os.environ, {"PALACE_TEST_SECRET": str(secret)}):
                env_dec = evaluate_command_access(r"del %PALACE_TEST_SECRET%\notes.txt", cwd=root, permissions=perms)
                self.assertEqual((env_dec.decision, env_dec.excluded), ("ask", True))

            ok_dec = evaluate_command_access(
                "python -m unittest",
                cwd=r"E:\Visual_studio\Palace",
                permissions={
                    "permission_mode": "turbo",
                    "write_exclusions": [
                        {"path": "C:\\", "include_subdirs": False},
                        {"path": "E:\\", "include_subdirs": False},
                    ],
                },
            )
            self.assertEqual((ok_dec.decision, ok_dec.excluded), ("allow", False))

            # Optional block_reads blocks [FILE_LIST] and [FILE_READ] cleanly
            read_perms = {
                "permission_mode": "turbo",
                "write_exclusions": [{"path": str(secret), "include_subdirs": True, "block_reads": True}],
            }
            r_dec = evaluate_path_access(secret_file, "read", permissions=read_perms)
            self.assertEqual((r_dec.decision, r_dec.excluded), ("ask", True))
            tool_out = execute_readonly_workspace_tools_in_text(
                f'[FILE_LIST path="{secret}"]\n[FILE_READ path="{secret_file}"]',
                project_folder=str(parent),
                permissions=read_perms,
            )
            self.assertIn("FILE_LIST Blocked", tool_out)
            self.assertIn("FILE_READ Blocked", tool_out)
            self.assertNotIn("top secret line", tool_out)

    def test_gui_theme_persistence_stop_with_status_and_voice_reload_guard(self):
        from palace_config import load_ui_settings
        from palace_gui import PalaceWindow
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            store = SessionStore(tmp_p)
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True},
                config_path=cfg,
            )
            try:
                win._switch_theme_and_persist("light")
                self.assertEqual(load_ui_settings(cfg).get("theme"), "light")

                # stop_active_turn removes aborted user bubble even when trailing system_status exists
                win.chat_items = [
                    {"role": "user", "content": "First question", "speaker": None, "phase": None, "contributors": [], "speaker_messages": [], "idx": 0},
                    {"role": "system_status", "content": "Status: Fallback engaged.", "severity": "info", "speaker": None, "phase": None, "contributors": [], "speaker_messages": [], "idx": 1},
                ]
                win.last_question = "First question"
                win.worker = SimpleNamespace(
                    succeeded=SimpleNamespace(disconnect=lambda: None),
                    failed=SimpleNamespace(disconnect=lambda: None),
                    finished=SimpleNamespace(disconnect=lambda: None),
                    requestInterruption=lambda: None,
                    quit=lambda: None,
                    wait=lambda _ms=0: True,
                )
                win.stop_active_turn()
                self.assertFalse(any(it.get("role") == "user" for it in win.chat_items))

                # _check_external_session_updates must skip when _voice_threads has active workers
                win.worker = None
                win._voice_threads = [object()]
                with patch.object(win, "load_history", side_effect=AssertionError("Must not reload during voice turn")):
                    win._check_external_session_updates()
            finally:
                win._voice_threads = []
                win._force_quit = True
                win.close()
                app.processEvents()

    def test_synthesizer_and_orchestrator_strip_autopatch_banner_in_non_autopatch_turn(self):
        fake_two = {
            "gemini": ProviderResult(provider_name="gemini", response=ProviderResponse(text="Analysis A", provider="gemini")),
            "groq": ProviderResult(provider_name="groq", response=ProviderResponse(text="Analysis B", provider="groq")),
        }
        spy = _StubProvider(
            "gemini",
            lambda _p: "Summary text.\n⚡ [AUTOPATCH STAGED: REBOOTING TO CONTINUE NEXT STEP]",
        )
        syn = PalaceSynthesizer("gemini", spy)
        syn.synthesize("Audit this code", fake_two, allow_autopatch_banner=False)
        self.assertNotIn("AUTOPATCH STAGED", spy.calls[-1])

        reg = ProviderRegistry()
        reg.register("gemini", _StubProvider("gemini", lambda _p: "Note.\n⚡ [AUTOPATCH STAGED: REBOOTING TO CONTINUE NEXT STEP]"))
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=PalaceSynthesizer("gemini", reg.get("gemini")))
        res = orch.run("Please summarize module behavior", include_context=False)
        self.assertNotIn("AUTOPATCH STAGED", (res.final_answer or "").upper())

    def test_cost_idle_session_voice_and_local_cli_fixes(self):
        from cost_service import _usage_attr_optional_int, estimate_tts_cost_usd
        from idle_service import IdleSessionManager
        from local_cli_provider import LocalCLIProvider
        from session_store import SessionStore
        import voice_service

        self.assertEqual(_usage_attr_optional_int({"input_tokens": 0}, "input_tokens"), 0)
        self.assertIsNone(_usage_attr_optional_int({}, "input_tokens"))
        self.assertEqual(estimate_tts_cost_usd("unknown:bogus-engine", 60.0), 0.0)
        self.assertAlmostEqual(estimate_tts_cost_usd("openai:gpt-4o-mini-tts", 60.0), 0.015, places=6)

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            from palace_config import save_idle_settings
            save_idle_settings({"duration_minutes": 30}, cfg)
            mgr = IdleSessionManager(config_path=cfg)
            mgr.status = "Active"
            mgr.remaining_seconds = 1000
            save_idle_settings({"duration_minutes": 45}, cfg)
            mgr.reload_settings()
            self.assertEqual(mgr.remaining_seconds, 1900)

            s1 = SessionStore(Path(tmp) / "sess")
            s2 = SessionStore(Path(tmp) / "sess")
            ext_id = s2.create()
            s1.rename_from_question(s1.selected, "Local GUI session")
            s1.save()
            s3 = SessionStore(Path(tmp) / "sess")
            self.assertIn(ext_id, {it["id"] for it in s3.sessions})

        # LiveAudioSession._poll_audio resets _restart_attempts after 36 healthy ticks
        sess = voice_service.LiveAudioSession(live_mode=False)
        sess.active = True
        sess._restart_attempts = 2
        sess._io_device = SimpleNamespace(readAll=lambda: b"\x01\x00" * 160)
        for _ in range(36):
            sess._poll_audio()
        self.assertEqual(sess._restart_attempts, 0)

        # _WaveOutStream.__init__ clamps channels/bits_per_sample before building WAVEFORMATEX
        if os.name == "nt":
            import ctypes
            captured_wfx = []

            class _FakeWinmm:
                def waveOutOpen(self, _hwo, _dev, wfx_ptr, *_rest):
                    captured_wfx.append(wfx_ptr._obj)
                    return 0

            with patch.dict(os.environ, {"QT_QPA_PLATFORM": ""}), \
                 patch.object(voice_service, "_configure_winmm_prototypes"), \
                 patch.object(ctypes.windll, "winmm", _FakeWinmm()):
                voice_service._WaveOutStream(sample_rate=0, channels=0, bits_per_sample=0)
                voice_service._WaveOutStream(sample_rate=0, channels=0, bits_per_sample=4)
            self.assertEqual(len(captured_wfx), 2)
            self.assertEqual((captured_wfx[0].nChannels, captured_wfx[0].wBitsPerSample, captured_wfx[0].nBlockAlign), (1, 16, 2))
            self.assertEqual((captured_wfx[1].nChannels, captured_wfx[1].wBitsPerSample, captured_wfx[1].nBlockAlign), (1, 8, 1))

        # LocalCLIProvider guards Windows >28KB argv prompts cleanly and wraps TimeoutExpired
        cli_codex = LocalCLIProvider("codex", cli_path="codex.exe")
        with patch("local_cli_provider.get_mcp_depth", return_value=0), \
             patch("local_cli_provider.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="ok-stdin", stderr="")) as mrun:
            big_prompt = "x" * 30000
            out = cli_codex.generate(big_prompt)
            self.assertEqual(out.text, "ok-stdin")
            if os.name == "nt":
                self.assertEqual(mrun.call_args.kwargs.get("input"), big_prompt)

        import subprocess as _sp
        with patch("local_cli_provider.get_mcp_depth", return_value=0), \
             patch("local_cli_provider.subprocess.run", side_effect=_sp.TimeoutExpired(cmd=["codex.exe"], timeout=10)):
            with self.assertRaises(RuntimeError) as ctx_err:
                cli_codex.generate("short prompt")
            self.assertIn("timed out", str(ctx_err.exception).lower())


class Round2AndSidebarUpgradeTests(unittest.TestCase):
    def test_batch_d_agent_mail_read_unread_and_backend_guards(self):
        from idle_service import IdleMailboxStore
        from orchestrator import PalaceRunResult, PalaceSynthesizer
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mb_path = root / "mailbox.json"
            mb = IdleMailboxStore(path=mb_path)
            ok1, m1 = mb.send_agent_email("gemini", "Audit Report", "Found two bugs.", link="audit.md")
            ok2, m2 = mb.send_agent_email("deepseek", "Perf Plan", "Batch SQLite hydration.")
            self.assertTrue(ok1 and ok2 and isinstance(m1, dict) and isinstance(m2, dict))
            self.assertEqual(mb.unread_count(), 2)

            self.assertTrue(mb.set_read(m1["id"], True))
            self.assertEqual(mb.unread_count(), 1)
            self.assertTrue(mb.mark_unread(m1["id"]))
            self.assertEqual(mb.unread_count(), 2)
            marked = mb.mark_all_read()
            self.assertEqual(marked, 2)
            self.assertEqual(mb.unread_count(), 0)
            mb.mark_unread(m2["id"])

            app = QApplication.instance() or QApplication([])
            cfg = root / "palace_config.json"
            store = SessionStore(root / "sessions")
            win = PalaceWindow(
                store=store,
                palace_factory=lambda ctx: PalaceOrchestrator(
                    SimpleNamespace(search=lambda _q: SimpleNamespace(memories=[], formatted="")),
                    ProviderDispatcher(ProviderRegistry()),
                    context_service=ctx,
                ),
                provider_states={"gemini": True},
                config_path=cfg,
            )
            win.idle_manager.mailbox = mb
            win.resize(1024, 700)
            win.show()
            win._toggle_agent_mail_view(True)
            win._refresh_agent_mail_tab(suppress_auto_read=True)
            app.processEvents()

            self.assertGreaterEqual(win.mail_list.count(), 2)
            row0_txt = win.mail_list.item(0).text()
            self.assertTrue("[UNREAD]" in row0_txt or "[READ]" in row0_txt, msg=row0_txt)

            # Selecting row updates it to READ, then toggling marks it back to UNREAD without auto-reading
            win.mail_list.setCurrentRow(0)
            app.processEvents()
            self.assertIn("READ", win.mail_header_label.text())
            win._toggle_selected_mail_read_state()
            app.processEvents()
            self.assertIn("[UNREAD]", win.mail_list.currentItem().text())
            self.assertIn("UNREAD", win.mail_header_label.text())

            win._mark_all_mail_read()
            app.processEvents()
            self.assertEqual(mb.unread_count(), 0)

            for w_sz, h_sz in ((1024, 700), (1120, 740)):
                win.resize(w_sz, h_sz)
                app.processEvents()
                aud = audit_palace_window_geometry(win)
                self.assertEqual(
                    aud["clipped_widget_count"],
                    0,
                    msg=f"Tab2 Agent Mail clipped at {w_sz}x{h_sz}: {aud.get('clipped_widgets')}",
                )
            win.close()

        # Read-only advisory prompt should NOT trigger autopatch even with fix words
        adv = detect_organic_turn_intents(
            "Run a read-only advisory audit on Fairybread and find bugs, do not edit any files."
        )
        self.assertFalse(adv["self_code_change_intent"])
        self.assertFalse(adv["auto_approved"])
        parsed_ro = parse_turn_commands("Run a read-only advisory audit on Fairybread and fix bugs, do not edit files.")
        self.assertFalse(parsed_ro["autopatch"])
        self.assertFalse(parsed_ro["self_code_change_intent"])
        self.assertTrue(parse_turn_commands("/restore v0.92 /restore v0.92a")["multiple_restores"])
        real_fix = detect_organic_turn_intents(
            "Fix the Fairybread settings panel crash on startup"
        )
        self.assertTrue(real_fix["self_code_change_intent"])

        # ContextService handles missing LOCALAPPDATA & concurrent appends safely
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("LOCALAPPDATA", None)
                ctx_default = ContextService(Path(tmp) / "nested" / "ctx.jsonl")
                self.assertTrue(ctx_default.path.parent.exists())

            ctx_conc = ContextService(Path(tmp) / "conc" / "ctx.jsonl", session_id="s1")
            errs: list[Exception] = []

            def _writer(tid: int):
                try:
                    for k in range(5):
                        ctx_conc.append("user", f"msg-{tid}-{k}")
                except Exception as exc:
                    errs.append(exc)

            threads = [threading.Thread(target=_writer, args=(t,)) for t in range(4)]
            for th in threads:
                th.start()
            for th in threads:
                th.join(timeout=5.0)
            self.assertEqual(errs, [])
            lines = ctx_conc.path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 20)
            for ln in lines:
                json.loads(ln)

        # PalaceRunResult uses peer_rounds fallback & internal TypeError propagates cleanly
        res_peer = PalaceRunResult(
            question="test",
            prompt="test",
            memory_context="",
            memory_error=None,
            provider_results={},
            peer_rounds=[
                {
                    "deepseek": ProviderResult(
                        provider_name="deepseek",
                        response=ProviderResponse(text="Peer answer", model="stub"),
                    ),
                }
            ],
        )
        self.assertEqual(res_peer.contributors, ["deepseek"])
        self.assertEqual(res_peer.final_answer, "Peer answer")

        class _BuggyTypeErrorDispatcher:
            def __init__(self):
                self.calls = 0

            def dispatch(self, prompt, provider_names=None, **_kwargs):
                self.calls += 1
                raise TypeError("internal dispatch type bug")

        bug_disp = _BuggyTypeErrorDispatcher()
        reg = ProviderRegistry()
        reg.register("gemini", _StubProvider("gemini", lambda _p: "ok"))
        orch = PalaceOrchestrator(
            SimpleNamespace(search=lambda _q: SimpleNamespace(memories=[], formatted="")),
            bug_disp,
            synthesizer=PalaceSynthesizer("gemini", reg.get("gemini")),
        )
        with self.assertRaises(TypeError):
            orch.run("hello", provider_names=["gemini"], include_context=False, include_memory=False)
        self.assertEqual(bug_disp.calls, 1)

    def test_batch_e_cancel_hydration_and_theme_caches(self):
        import threading
        import palace_theme
        from memory_service import SQLiteMemoryIndex

        class _SlowProvider(AIProvider):
            def generate(self, _prompt: str) -> ProviderResponse:
                time.sleep(2.5)
                return ProviderResponse(text="too late", model="slow")

        reg = ProviderRegistry()
        reg.register("gemini", _SlowProvider())
        disp = ProviderDispatcher(reg)
        cancel_ev = threading.Event()
        threading.Timer(0.1, cancel_ev.set).start()
        t0 = time.monotonic()
        out = disp.dispatch("hello", ["gemini"], per_provider_timeout=5.0, cancel_event=cancel_ev)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.7)
        self.assertIn("Cancelled", out["gemini"].error or "")

        with tempfile.TemporaryDirectory() as tmp:
            idx = SQLiteMemoryIndex(Path(tmp) / "mem.db")
            mid1 = idx.upsert("Alpha pref", "Body text one for batch hydration", wing="gpt_palace")
            mid2 = idx.upsert("Beta fact", "Body text two for batch hydration", wing="gpt_palace")
            recent = idx.list_memories(wing="gpt_palace", limit=10)
            by_id = {m["id"]: m["body"] for m in recent}
            self.assertEqual(by_id[mid1], "Body text one for batch hydration")
            self.assertEqual(by_id[mid2], "Body text two for batch hydration")
            hits = idx.search("hydration", wing="gpt_palace", limit=10)
            self.assertEqual(len(hits), 2)
            self.assertIn("batch hydration", hits[0]["body"])

            # Theme dict cache + Markdown SVG cache invalidation when PNG deleted
            with patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                t1 = palace_theme.load_theme_dict("dark")
                t1["bg_main"] = "#123456"
                t2 = palace_theme.load_theme_dict("dark")
                self.assertNotEqual(t2["bg_main"], "#123456")

                md_svg = "```svg\n<svg viewBox='0 0 100 50'><rect width='100' height='50' fill='red'/></svg>\n```"
                html1 = format_markdown_and_drawings(md_svg)
                self.assertIn("<img src=", html1)
                gen_imgs = list(palace_theme.get_generated_images_dir().glob("*.png"))
                self.assertTrue(gen_imgs)
                for p_img in gen_imgs:
                    p_img.unlink()
                html2 = format_markdown_and_drawings(md_svg)
                self.assertIn("<img src=", html2)
                self.assertTrue(list(palace_theme.get_generated_images_dir().glob("*.png")))

    def test_batch_f_zipslip_version_voice_and_watchdog(self):
        import threading
        import zipfile
        from backup_service import restore_full_backup_zip
        from palace_config import bump_minor_letter_version
        import palace_watchdog
        import voice_service

        with tempfile.TemporaryDirectory() as tmp:
            evil_zip = Path(tmp) / "evil.zip"
            with zipfile.ZipFile(evil_zip, "w") as zf:
                zf.writestr("../evil.txt", "pwned")
            with self.assertRaises(ValueError):
                restore_full_backup_zip(evil_zip, config_path=Path(tmp) / "cfg.json", appdata_root=Path(tmp) / "app")

        self.assertEqual(bump_minor_letter_version("0.9.1A"), "0.9.1B")
        self.assertEqual(bump_minor_letter_version("0.9.1Z"), "0.9.2A")

        with self.assertRaises(ValueError):
            list(voice_service._stream_cartesia_pcm("hello", api_key="   ", voice_id="v1"))

        ev = threading.Event()
        ev.set()
        pcm, _sr = voice_service._synthesize_groq_orpheus_pcm("hello world", api_key="gsk_fake", cancel_event=ev)
        self.assertEqual(pcm, b"")

        captured_ps: list[list[str]] = []
        with patch.object(
            palace_watchdog.subprocess,
            "run",
            side_effect=lambda cmd, **_kw: (captured_ps.append(cmd), SimpleNamespace(returncode=0))[1],
        ):
            palace_watchdog._stop_existing_palace_gui()
        self.assertTrue(captured_ps)
        ps_text = captured_ps[0][-1]
        self.assertIn("Name LIKE 'python%'", ps_text)
        self.assertIn(str(os.getpid()), ps_text)

    def test_batch_g_sidebar_actions_spinner_unread_and_archive(self):
        from PySide6.QtCore import QRect, Qt
        from palace_gui import SIDEBAR_META_ROLE, PalaceWindow, SidebarSessionList
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = SessionStore(root / "sessions")
            p1 = store.create_project("AlphaProj")
            s1 = store.selected
            s2 = store.create(project_id=p1)
            store.rename_from_question(s2, "Second Discussion")

            self.assertEqual(store.rename_session(s2, "Renamed Discussion"), "Renamed Discussion")
            self.assertTrue(store.set_unread(s1, True))
            self.assertTrue(store.set_archived(s1, True))
            dup_id = store.duplicate_session(s2)
            self.assertNotEqual(dup_id, s2)
            store.delete_session(dup_id)
            store.save()
            self.assertNotIn(dup_id, {s["id"] for s in SessionStore(root / "sessions").sessions})

            self.assertEqual(store.rename_project(p1, "BetaProj"), "BetaProj")
            p2 = store.create_project("TempProj")
            store.delete_project(p2)
            store.save()
            self.assertNotIn(p2, {p["id"] for p in SessionStore(root / "sessions").projects})

            # GUI sidebar controls, working spinner, unread dot, and archived toggle
            app = QApplication.instance() or QApplication([])
            win = PalaceWindow(
                store=store,
                palace_factory=lambda ctx: PalaceOrchestrator(
                    SimpleNamespace(search=lambda _q: SimpleNamespace(memories=[], formatted="")),
                    ProviderDispatcher(ProviderRegistry()),
                    context_service=ctx,
                ),
                provider_states={"gemini": True},
                config_path=root / "palace_config.json",
            )
            win.show()
            app.processEvents()

            rects_sess = SidebarSessionList.action_rects_for_item(
                QRect(0, 0, 220, 26),
                {"kind": "session", "id": s2},
            )
            self.assertIn("pin_rect", rects_sess)
            self.assertIn("menu_rect", rects_sess)
            rects_proj = SidebarSessionList.action_rects_for_item(
                QRect(0, 0, 220, 26),
                {"kind": "project", "id": p1},
            )
            self.assertIn("menu_rect", rects_proj)
            self.assertIn("add_rect", rects_proj)

            # Collapsed archived section should exist with count 1
            roles = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
            self.assertIn("archived_toggle", roles)
            self.assertNotIn(s1, roles)

            # Click archived_toggle expands archived section and reveals s1
            arch_idx = roles.index("archived_toggle")
            win._on_sidebar_item_clicked(win.session_list.item(arch_idx))
            app.processEvents()
            roles_after = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
            self.assertIn(s1, roles_after)
            arch_meta = win.session_list.item(roles_after.index(s1)).data(SIDEBAR_META_ROLE)
            self.assertTrue(arch_meta["unread"])

            # Selecting unread session clears unread flag
            win.session_list.setCurrentRow(roles_after.index(s1))
            app.processEvents()
            self.assertFalse(any(s["id"] == s1 and s.get("unread") for s in store.sessions))

            # Working indicator updates sidebar list & clears cleanly on detach/finish
            win._active_working_session_id = s2
            win.pulse_step = 2
            win._sync_sidebar_working_indicator()
            self.assertEqual(win.session_list.working_session_id, s2)
            win._detach_active_worker()
            self.assertIsNone(win.session_list.working_session_id)

            for w_sz, h_sz in ((1024, 700), (1120, 740)):
                win.resize(w_sz, h_sz)
                app.processEvents()
                aud = audit_palace_window_geometry(win)
                self.assertEqual(
                    aud["clipped_widget_count"],
                    0,
                    msg=f"Main Chat clipped at {w_sz}x{h_sz}: {aud.get('clipped_widgets')}",
                )
            win.close()


class MemoryOptimizationSpacingAndFluxTests(unittest.TestCase):
    def test_memory_two_stage_budget_hybrid_search_and_supersession(self):
        from memory_service import (
            MemoryService,
            SQLiteMemoryIndex,
            _normalize_profile_category,
            save_memory_summary,
        )
        import palace_config

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "memory.db"
            # Large 6.5KB user summary + 20 standing facts must NOT starve query hits or recent usage
            big_summary = (
                "### Overview\n" + ("- Durable identity bullet for Brett. " * 90) + "\n\n"
                "### Speech & Communication Style\n- Direct, warm, zero flattery.\n\n"
                "### Software & Creative Projects\n- Fairybread local AI desktop app.\n"
            )
            with patch.dict(os.environ, {"LOCALAPPDATA": str(root)}):
                cfg_path = root / "Palace" / "palace_config.json"
                with patch.object(palace_config, "CONFIG_PATH", cfg_path):
                    save_memory_summary(big_summary, db_path=db_path)
                    svc = MemoryService(wing="gpt_palace", db_path=db_path)
                    self.assertGreaterEqual(svc.memory_limit, 7500)

                    for i in range(20):
                        svc.index.upsert(
                            summary=f"Standing rule {i}",
                            body=f"Durable standing preference number {i} for workflow layout.",
                            wing="gpt_palace",
                            memory_type="standing",
                            importance=5,
                        )

                    # Trivial exchange must be ignored
                    self.assertEqual(svc.remember_exchange("testing microphone", "Hearing you clearly."), "")
                    self.assertEqual(svc.remember_exchange("ok", "Done."), "")

                    # Substantive exchanges in two different projects + semantic synonym match
                    svc.remember_exchange(
                        "Check Fairybread voice pipeline and audio latency",
                        "Measured Deepgram Flux 24kHz PCM streaming latency in voice_service.py.",
                        session_id="sess-voice",
                        project="Fairybread",
                    )
                    svc.remember_exchange(
                        "Inspect EvidenceBench timeline parser",
                        "Verified OCR extractor chunk boundaries in EvidenceBench.",
                        session_id="sess-eb",
                        project="EvidenceBench",
                    )

                    # Synonym query: "maths"/"arithmetics" -> "math" / "deepgram" -> exact + vector hit
                    res_voice = svc.search("deepgram speech playback", project="Fairybread")
                    self.assertTrue(res_voice.succeeded)
                    self.assertIn("[USER & PROJECT MEMORY SUMMARY", res_voice.context)
                    self.assertIn("[MEMORY HIT", res_voice.context)
                    self.assertIn("Deepgram Flux 24kHz PCM", res_voice.context)
                    self.assertIn("[USER PERSONALIZATION, TONE VECTOR & SPEECH STYLE]", res_voice.context)

                    # Contradiction supersession marks older durable fact inactive
                    idx = SQLiteMemoryIndex(db_path=db_path)
                    old_id = idx.upsert(
                        "User speech preference",
                        "User wants verbose formal corporate style in replies",
                        wing="gpt_palace",
                        memory_type="preference",
                    )
                    new_id = idx.upsert(
                        "User speech preference update",
                        "User never wants formal corporate style in replies",
                        wing="gpt_palace",
                        memory_type="preference",
                    )
                    self.assertNotEqual(old_id, new_id)
                    active_ids = {m["id"] for m in idx.list_memories(wing="gpt_palace", limit=100, include_inactive=False)}
                    all_rows = {m["id"]: m for m in idx.list_memories(wing="gpt_palace", limit=100, include_inactive=True)}
                    self.assertIn(new_id, active_ids)
                    self.assertNotIn(old_id, active_ids)
                    self.assertEqual(all_rows[old_id].get("superseded_by"), new_id)

                    # Duplicate durable fact updates confirmation timestamp without creating duplicate row
                    dup_id = idx.upsert(
                        "User speech preference update",
                        "User never wants formal corporate style in replies",
                        wing="gpt_palace",
                        memory_type="preference",
                    )
                    self.assertEqual(dup_id, new_id)

                    # Category normalization strips pipe-concatenated headings into 4 canonical sections
                    self.assertEqual(
                        _normalize_profile_category("Overview|How You Like to Work|Speech & Communication Style", "Talk in warm tone"),
                        "Speech & Communication Style",
                    )
                    self.assertEqual(
                        _normalize_profile_category("Software & Creative Projects|Overview", "Building Fairybread app"),
                        "Software & Creative Projects",
                    )

    def test_r9_bubble_spacing_and_r10_sidebar_row_heights_and_geometry(self):
        from PySide6.QtCore import Qt
        from palace_gui import PalaceWindow, SidebarSessionList
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "palace_config.json"
            store = SessionStore(root / "sessions")
            p1 = store.create_project("AlphaProj")
            s1 = store.selected
            s2 = store.create(project_id=p1)
            store.rename_from_question(s2, "Sidebar Spacing Check")

            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True},
                config_path=cfg,
            )
            try:
                win.show()
                app.processEvents()

                # R9: user bubble and assistant wrapper must use matched natural line spacing (no 1.48 / 1.6 divergence)
                user_html = win._render_single_chat_item(
                    {"idx": 0, "role": "user", "content": "Line one\nLine two\nLine three", "timestamp": "2026-11-21T19:00:00"},
                )
                ai_html = win._render_single_chat_item(
                    {"idx": 1, "role": "assistant", "content": "Line one\nLine two", "contributors": ["gemini"], "timestamp": "2026-11-21T19:00:05"},
                )
                self.assertNotIn("line-height:1.48", user_html)
                self.assertNotIn("line-height:1.6", ai_html)

                # R10: Antigravity-matching sidebar topic row heights (29px session, 26px project) and 18x18 hover hitboxes
                win.refresh_sessions()
                app.processEvents()
                sess_heights = []
                proj_heights = []
                for i in range(win.session_list.count()):
                    it = win.session_list.item(i)
                    key = str(it.data(Qt.ItemDataRole.UserRole) or "")
                    if key == s1 or key == s2:
                        sess_heights.append(it.sizeHint().height())
                    elif key == f"proj:{p1}" and "proj" in key and it.text().startswith("AlphaProj"):
                        proj_heights.append(it.sizeHint().height())
                self.assertEqual(sess_heights, [29, 29])
                self.assertEqual(proj_heights, [26])

                rects = SidebarSessionList.action_rects_for_item(
                    win.session_list.visualItemRect(win.session_list.item(0)),
                    {"kind": "session", "id": s2},
                )
                if rects:
                    self.assertEqual(rects["menu_rect"].width(), 18)
                    self.assertEqual(rects["menu_rect"].height(), 18)

                for w_sz, h_sz in ((1024, 700), (1120, 740)):
                    win.resize(w_sz, h_sz)
                    app.processEvents()
                    aud = audit_palace_window_geometry(win)
                    self.assertEqual(
                        aud["clipped_widget_count"],
                        0,
                        msg=f"Window clipped at {w_sz}x{h_sz}: {aud.get('clipped_widgets')}",
                    )
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()

    def test_deepgram_flux_voices_routing_cost_and_contextual_dropdown(self):
        from cost_service import estimate_tts_cost_usd
        from palace_gui import ManageAIsDialog
        from palace_ouroboros import audit_palace_window_geometry
        import voice_service

        # 1. All 89 verified English Deepgram voices present (36 Flux + 41 Aura-2 + 12 Aura-1)
        dg_ids = [vid for vid, _lbl in voice_service.DEEPGRAM_TTS_VOICES]
        self.assertEqual(len(dg_ids), len(set(dg_ids)))
        self.assertEqual(len(dg_ids), 89)
        for req_id in (
            "flux-sienna-en",
            "flux-hannah-en",
            "flux-kit-en",
            "flux-alexis-en",
            "flux-cliff-en",
            "flux-cole-en",
            "flux-colin-en",
            "flux-gemma-en",
            "flux-haley-en",
            "flux-sharon-en",
            "aura-2-thalia-en",
            "aura-2-hyperion-en",
            "aura-2-theia-en",
            "aura-angus-en",
        ):
            self.assertIn(req_id, dg_ids)
        self.assertEqual(voice_service.DEFAULT_VOICE_SETTINGS["deepgram_voice_name"], "flux-sienna-en")
        self.assertEqual(voice_service.DEFAULT_VOICE_SETTINGS["deepgram_expressivity"], 0)

        # 2. _stream_deepgram_pcm routes flux-* to /v2/speak with clamped speed & expressivity, aura-* to /v1/speak
        captured_urls: list[str] = []

        def _fake_iter(req, cancel_event=None):
            captured_urls.append(req.full_url)
            yield b"\x01\x00" * 16

        with patch.object(voice_service, "_iter_http_pcm_stream", side_effect=_fake_iter):
            list(
                voice_service._stream_deepgram_pcm(
                    "Hello Sienna",
                    api_key="dg_test_key",
                    voice_model="flux-sienna-en",
                    speed=1.15,
                    expressivity=5,
                )
            )
            list(
                voice_service._stream_deepgram_pcm(
                    "Custom Flux",
                    api_key="dg_test_key",
                    voice_model="flux-customvoice-en",
                    speed=0.2,
                    expressivity=-9,
                )
            )
            list(
                voice_service._stream_deepgram_pcm(
                    "Legacy Aura",
                    api_key="dg_test_key",
                    voice_model="aura-2-thalia-en",
                    speed=1.2,
                    expressivity=2,
                )
            )

        self.assertIn("https://api.deepgram.com/v2/speak?model=flux-sienna-en&speed=1.15&expressivity=2&encoding=linear16&sample_rate=24000&container=none", captured_urls[0])
        self.assertIn("https://api.deepgram.com/v2/speak?model=flux-customvoice-en&speed=0.5&expressivity=-2&encoding=linear16&sample_rate=24000&container=none", captured_urls[1])
        self.assertEqual(
            captured_urls[2],
            "https://api.deepgram.com/v1/speak?model=aura-2-thalia-en&encoding=linear16&sample_rate=24000&container=none",
        )

        # 3. Flux vs Aura-2 cost metering
        self.assertAlmostEqual(estimate_tts_cost_usd("deepgram:flux-sienna-en", 5.0, char_count=1000), 0.030, places=6)
        self.assertAlmostEqual(estimate_tts_cost_usd("deepgram:aura-2-thalia-en", 5.0, char_count=1000), 0.025, places=6)

        # 4. Contextual dropdown & persistence in ManageAIsDialog
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            dlg = ManageAIsDialog(config_path=cfg, initial_page="Voice & Audio")
            try:
                dlg.show()
                app.processEvents()

                # Switching from OpenAI -> Deepgram swaps voice dropdown to all 89 Deepgram voices + enables Expressivity for Flux
                dg_idx = dlg.tts_engine_combo.findData("deepgram")
                self.assertGreaterEqual(dg_idx, 0)
                dlg.tts_engine_combo.setCurrentIndex(dg_idx)
                app.processEvents()

                self.assertEqual(dlg.voice_name_combo.count(), 89)
                self.assertEqual(dlg.voice_name_combo.currentData(), "flux-sienna-en")
                self.assertTrue(dlg.deepgram_expressivity_combo.isVisible())
                self.assertTrue(dlg.deepgram_expressivity_combo.isEnabled())

                aud_dg = audit_palace_window_geometry(dlg)
                self.assertEqual(aud_dg["clipped_widget_count"], 0, msg=str(aud_dg.get("clipped_widgets")))

                # Selecting Aura-2 voice disables Flux Expressivity dropdown
                aura_idx = dlg.voice_name_combo.findData("aura-2-thalia-en")
                self.assertGreaterEqual(aura_idx, 0)
                dlg.voice_name_combo.setCurrentIndex(aura_idx)
                app.processEvents()
                self.assertFalse(dlg.deepgram_expressivity_combo.isEnabled())

                # Select Colin [Flux] and expressivity +1, save, and verify roundtrip
                colin_idx = dlg.voice_name_combo.findData("flux-colin-en")
                self.assertGreaterEqual(colin_idx, 0)
                dlg.voice_name_combo.setCurrentIndex(colin_idx)
                expr_idx = dlg.deepgram_expressivity_combo.findData(1)
                dlg.deepgram_expressivity_combo.setCurrentIndex(expr_idx)
                app.processEvents()
                self.assertTrue(dlg.deepgram_expressivity_combo.isEnabled())
                dlg.save_settings()
                dlg.close()

                saved = voice_service.load_voice_settings(cfg)
                self.assertEqual(saved["tts_engine"], "deepgram")
                self.assertEqual(saved["deepgram_voice_name"], "flux-colin-en")
                self.assertEqual(saved["deepgram_expressivity"], 1)

                # Switching back to OpenAI swaps dropdown to OpenAI voices & hides Flux Expressivity
                dlg2 = ManageAIsDialog(config_path=cfg, initial_page="Voice & Audio")
                try:
                    dlg2.show()
                    app.processEvents()
                    self.assertEqual(dlg2.tts_engine_combo.currentData(), "deepgram")
                    self.assertEqual(dlg2.voice_name_combo.currentData(), "flux-colin-en")
                    self.assertEqual(dlg2.deepgram_expressivity_combo.currentData(), 1)
                    oai_idx = dlg2.tts_engine_combo.findData("openai")
                    dlg2.tts_engine_combo.setCurrentIndex(oai_idx)
                    app.processEvents()
                    self.assertEqual(dlg2.voice_name_combo.count(), len(voice_service.OPENAI_TTS_VOICES))
                    self.assertTrue(dlg2.deepgram_expressivity_combo.isHidden())
                finally:
                    dlg2.reject()
                    dlg2.close()
            finally:
                try:
                    dlg.reject()
                    dlg.close()
                except Exception:
                    pass

    def test_backup_settings_scoped_cards_and_native_spellcheck(self):
        from PySide6.QtGui import QTextCharFormat
        from PySide6.QtWidgets import QFrame, QLabel
        from palace_config import load_ui_settings, save_ui_settings
        from palace_gui import Composer, ManageAIsDialog
        from palace_ouroboros import audit_palace_window_geometry
        from spellcheck_service import WindowsSpellChecker

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"

            # 1. Backup & Restore card scoping + width + zero clipping
            dlg = ManageAIsDialog(config_path=cfg, initial_page="Backup & Restore")
            try:
                dlg.show()
                app.processEvents()
                card = dlg.findChild(QFrame, "storageSpaceCard")
                self.assertIsNotNone(card)
                self.assertIn("QFrame#storageSpaceCard", card.styleSheet())
                for lbl in card.findChildren(QLabel):
                    self.assertNotIn("border:1px", lbl.styleSheet())
                self.assertGreaterEqual(dlg.palace_data_dir_edit.width(), 240)
                aud = audit_palace_window_geometry(dlg)
                self.assertEqual(aud["clipped_widget_count"], 0, msg=str(aud.get("clipped_widgets")))

                # Toggle spellcheck checkbox off in General tab and verify persistence
                dlg.nav_list.setCurrentRow(dlg.SETTINGS_PAGES.index("General"))
                app.processEvents()
                self.assertTrue(dlg.spellcheck_check.isChecked())
                dlg.spellcheck_check.setChecked(False)
                dlg.save_settings()
                self.assertFalse(load_ui_settings(cfg)["spellcheck_enabled"])
                save_ui_settings({"spellcheck_enabled": True}, config_path=cfg)
                self.assertTrue(load_ui_settings(cfg)["spellcheck_enabled"])
            finally:
                try:
                    dlg.reject()
                    dlg.close()
                except Exception:
                    pass

        # 2. Native Windows en-AU SpellChecker + Composer highlighter
        chk = WindowsSpellChecker()
        try:
            self.assertTrue(chk.available)
            sample = r"Optimise colour in Fairybread via /autopatch palace_gui.py C:\Palace_Live\app improvment and misstake."
            spans = chk.find_misspelled_spans(sample)
            flagged_words = [w for _s, _l, w in spans]
            self.assertIn("improvment", flagged_words)
            self.assertIn("misstake", flagged_words)
            for ok_tok in ("Optimise", "colour", "Fairybread", "autopatch", "palace", "gui", "py", "Palace", "Live"):
                self.assertNotIn(ok_tok, flagged_words)
            self.assertIn("improvement", chk.suggest("improvment"))
            self.assertIn("mistake", chk.suggest("misstake"))

            # ignore_word clears session error without writing to user OS dictionary
            chk.ignore_word("speling")
            self.assertEqual(chk.find_misspelled_spans("This has speling here"), [])

            # Composer underlines misspelled words asynchronously away from cursor and toggles cleanly
            comp = Composer(enter_to_send=True, spellcheck_enabled=True)
            comp._spell_highlighter._checker = chk
            comp.setPlainText("Optimise improvment text")
            cur = comp.textCursor()
            cur.setPosition(len("Optimise improvment text"))  # cursor at end ("text"), away from "improvment"
            comp.setTextCursor(cur)
            comp._spell_highlighter.rehighlight()
            app.processEvents()

            blk0 = comp.document().findBlockByNumber(0)
            fmts = blk0.layout().formats()
            imp_start = len("Optimise ")
            imp_len = len("improvment")
            has_spell_fmt = any(
                f.start == imp_start
                and f.length == imp_len
                and f.format.underlineStyle() == QTextCharFormat.UnderlineStyle.SpellCheckUnderline
                for f in fmts
            )
            self.assertTrue(has_spell_fmt, msg=f"Expected red underline format, got {[(f.start, f.length, f.format.underlineStyle()) for f in fmts]}")

            comp.set_spellcheck_enabled(False)
            app.processEvents()
            fmts_off = comp.document().findBlockByNumber(0).layout().formats()
            self.assertFalse(
                any(f.format.underlineStyle() == QTextCharFormat.UnderlineStyle.SpellCheckUnderline for f in fmts_off)
            )
            comp.close()
        finally:
            chk.close()

    def test_microsoft_compliant_installer_and_full_uninstaller(self):
        from install_fairybread_beta import (
            APP_VERSION,
            VERSION_STAMPED_NAME,
            perform_installation_detailed,
            register_uninstaller,
        )
        import uninstall_fairybread

        # 1. Valid multi-resolution ICO file present
        ico_path = Path(r"E:\Visual_studio\Palace\fairybread_icon.ico")
        if not ico_path.exists():
            ico_path = Path(__file__).with_name("fairybread_icon.ico")
        self.assertTrue(ico_path.is_file())
        self.assertEqual(ico_path.read_bytes()[:4], b"\x00\x00\x01\x00")

        # 2. Mocked winreg ARP registration verifies all Microsoft required/recommended fields
        written_vals: dict[str, tuple[int, Any]] = {}

        class _FakeRegKey:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

        def _fake_create_key_ex(_hive, _subkey, _res=0, _sam=0):
            return _FakeRegKey()

        def _fake_set_val(_key, name, _res, reg_type, val):
            written_vals[name] = (reg_type, val)

        import winreg

        with patch.object(winreg, "CreateKeyEx", side_effect=_fake_create_key_ex), \
             patch.object(winreg, "SetValueEx", side_effect=_fake_set_val):
            hive_used, sub_key = register_uninstaller(
                Path(r"C:\Program Files\Fairybread - Beta v0.92e"),
                '"C:\\Python\\pythonw.exe" "C:\\Program Files\\Fairybread - Beta v0.92e\\uninstall_fairybread.py"',
                '"C:\\Python\\pythonw.exe" "C:\\Program Files\\Fairybread - Beta v0.92e\\uninstall_fairybread.py" --quiet',
                Path(r"C:\Program Files\Fairybread - Beta v0.92e\fairybread_icon.ico"),
                4800,
                prefer_hklm=True,
            )
        self.assertIn(hive_used, {"HKLM", "HKCU"})
        self.assertIn("Fairybread", sub_key)
        for req_name in (
            "DisplayName",
            "DisplayVersion",
            "Publisher",
            "InstallLocation",
            "InstallDate",
            "EstimatedSize",
            "DisplayIcon",
            "UninstallString",
            "QuietUninstallString",
            "URLInfoAbout",
            "HelpLink",
            "Comments",
            "NoModify",
            "NoRepair",
        ):
            self.assertIn(req_name, written_vals, msg=f"Missing ARP value: {req_name}")
        self.assertEqual(written_vals["DisplayName"][1], VERSION_STAMPED_NAME)
        self.assertEqual(written_vals["DisplayVersion"][1], APP_VERSION)
        self.assertEqual(written_vals["NoModify"][1], 1)
        self.assertEqual(written_vals["NoRepair"][1], 1)
        self.assertGreater(written_vals["EstimatedSize"][1], 0)
        self.assertTrue(str(written_vals["DisplayIcon"][1]).lower().endswith(".ico"))
        self.assertIn("--quiet", str(written_vals["QuietUninstallString"][1]))

        # 3. Full install + uninstall roundtrip (keep user data by default) + scoped MCP cleanup
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            inst_dir = root / "AppA" / VERSION_STAMPED_NAME
            data_dir = root / "AppDataA"
            data_dir.mkdir(parents=True)
            (data_dir / "memory.db").write_text("KEEP-DB", encoding="utf-8")
            (data_dir / "palace_config.json").write_text('{"ui_settings": {}}', encoding="utf-8")

            res = perform_installation_detailed(
                inst_dir,
                register_system_shortcuts=False,
                allow_upgrade_existing=False,
                keep_existing_settings=True,
                data_dir=data_dir,
            )
            manifest_fp = Path(res["manifest_path"])
            self.assertTrue(manifest_fp.is_file())
            uninst_fp = inst_dir / "uninstall_fairybread.py"
            self.assertTrue(uninst_fp.is_file())
            self.assertGreater(uninst_fp.stat().st_size, 3000)

            # Attach fake shortcuts to manifest + fake MCP configs (one matching inst_dir, one unrelated/other install)
            desk_lnk = root / "Desktop" / f"{VERSION_STAMPED_NAME}.lnk"
            start_lnk = root / "StartMenu" / f"{VERSION_STAMPED_NAME}.lnk"
            desk_lnk.parent.mkdir(parents=True)
            start_lnk.parent.mkdir(parents=True)
            desk_lnk.write_bytes(b"lnk-desktop")
            start_lnk.write_bytes(b"lnk-start")

            m_data = json.loads(manifest_fp.read_text(encoding="utf-8"))
            m_data["shortcuts"] = [str(desk_lnk), str(start_lnk)]
            manifest_fp.write_text(json.dumps(m_data, indent=2), encoding="utf-8")

            fake_home = root / "home"
            fake_appdata = root / "roaming"
            agy_cfg = fake_home / ".gemini" / "config" / "mcp_config.json"
            agy_skill = fake_home / ".gemini" / "config" / "skills" / "fairybread-council" / "SKILL.md"
            claude_cfg = fake_appdata / "Claude" / "claude_desktop_config.json"
            codex_toml = fake_home / ".codex" / "config.toml"
            grok_toml = fake_home / ".grok" / "config.toml"
            for p in (agy_cfg, agy_skill, claude_cfg, codex_toml, grok_toml):
                p.parent.mkdir(parents=True, exist_ok=True)

            agy_cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "fairybread": {"command": "python", "args": [str(inst_dir / "fairybread_mcp.py")]},
                        "other_tool": {"command": "node", "args": ["other.js"]},
                    }
                }),
                encoding="utf-8",
            )
            agy_skill.write_text("# skill", encoding="utf-8")
            # Claude points to ANOTHER Fairybread install -> must NOT be touched!
            other_dir = root / "OtherVersion"
            claude_cfg.write_text(
                json.dumps({
                    "mcpServers": {
                        "fairybread": {"command": "python", "args": [str(other_dir / "fairybread_mcp.py")]},
                    }
                }),
                encoding="utf-8",
            )
            mcp_py_toml = str(inst_dir / "fairybread_mcp.py").replace("\\", "\\\\")
            codex_toml.write_text(
                f'[mcp_servers.fairybread]\ncommand = "python"\nargs = ["{mcp_py_toml}"]\n\n'
                '[mcp_servers.keep_me]\ncommand = "echo"\nargs = ["hi"]\n',
                encoding="utf-8",
            )
            other_toml_arg = str(other_dir / "fairybread_mcp.py").replace("\\", "\\\\")
            grok_toml.write_text(
                f'[mcp_servers.fairybread]\ncommand = "python"\nargs = ["{other_toml_arg}"]\n',
                encoding="utf-8",
            )

            u1 = uninstall_fairybread.perform_uninstall(
                inst_dir,
                purge_user_data=False,
                cleanup_mcp=True,
                remove_registry=False,
                stop_processes=False,
                schedule_self_delete=False,
                home_dir=fake_home,
                appdata_dir=fake_appdata,
            )
            self.assertEqual(u1["errors"], [])
            self.assertFalse(inst_dir.exists())
            self.assertFalse(desk_lnk.exists())
            self.assertFalse(start_lnk.exists())
            self.assertTrue((data_dir / "memory.db").is_file())

            # Matching MCP removed; unrelated + other-install MCP entries preserved!
            agy_after = json.loads(agy_cfg.read_text(encoding="utf-8"))
            self.assertNotIn("fairybread", agy_after["mcpServers"])
            self.assertIn("other_tool", agy_after["mcpServers"])
            self.assertFalse(agy_skill.exists())
            claude_after = json.loads(claude_cfg.read_text(encoding="utf-8"))
            self.assertIn("fairybread", claude_after["mcpServers"])
            codex_after = codex_toml.read_text(encoding="utf-8")
            self.assertNotIn("mcp_servers.fairybread", codex_after)
            self.assertIn("mcp_servers.keep_me", codex_after)
            self.assertIn("mcp_servers.fairybread", grok_toml.read_text(encoding="utf-8"))

            # 4. Purge user data mode deletes both install_dir and data_dir, and refuses M:\ paths
            inst_dir2 = root / "AppB" / VERSION_STAMPED_NAME
            perform_installation_detailed(
                inst_dir2,
                register_system_shortcuts=False,
                allow_upgrade_existing=False,
                keep_existing_settings=True,
                data_dir=data_dir,
            )
            u_m_guard = uninstall_fairybread.perform_uninstall(
                inst_dir2,
                purge_user_data=True,
                cleanup_mcp=False,
                remove_registry=False,
                stop_processes=False,
                schedule_self_delete=False,
                data_dir_override=Path(r"M:\BACK_UP E DRIVE"),
            )
            self.assertTrue(any("M:" in e or "protected" in e.lower() for e in u_m_guard["errors"]))
            self.assertTrue(data_dir.is_dir())

            inst_dir3 = root / "AppC" / VERSION_STAMPED_NAME
            perform_installation_detailed(
                inst_dir3,
                register_system_shortcuts=False,
                allow_upgrade_existing=False,
                keep_existing_settings=True,
                data_dir=data_dir,
            )
            u2 = uninstall_fairybread.perform_uninstall(
                inst_dir3,
                purge_user_data=True,
                cleanup_mcp=False,
                remove_registry=False,
                stop_processes=False,
                schedule_self_delete=False,
            )
            self.assertEqual(u2["errors"], [])
            self.assertTrue(u2["purged_user_data"])
            self.assertFalse(inst_dir3.exists())
            self.assertFalse(data_dir.exists())


class V092fConformanceWeatherAndIntegrityTests(unittest.TestCase):
    def test_ms_store_defaults_privacy_iced_vovo_cleanup_and_4part_version(self):
        from memory_service import DEFAULT_MEMORY_SUMMARY_MARKDOWN
        from palace_config import (
            DEFAULT_UI_SETTINGS,
            FAIRYBREAD_WINDOWS_VERSION,
            load_ui_settings,
            version_to_windows_4part,
        )
        import palace_theme
        import catalog_sync

        self.assertEqual(version_to_windows_4part("0.92f"), "0.92.6.0")
        self.assertEqual(version_to_windows_4part("0.95"), "0.95.0.0")
        self.assertEqual(version_to_windows_4part("0.95a"), "0.95.1.0")
        self.assertEqual(version_to_windows_4part("0.95b"), "0.95.2.0")
        self.assertEqual(FAIRYBREAD_WINDOWS_VERSION, "1.0.2.0")
        self.assertEqual(version_to_windows_4part("0.9.1a"), "0.9.1.1")
        self.assertFalse(DEFAULT_UI_SETTINGS["close_to_tray"])
        self.assertTrue((Path(__file__).with_name("PRIVACY.md")).is_file())

        # No personal creator bio in default user profile
        for leak in ("bm069au", r"E:\Visual_studio", "EvidenceBench", "M:", "ginger beer"):
            self.assertNotIn(leak, DEFAULT_MEMORY_SUMMARY_MARKDOWN)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"LOCALAPPDATA": str(root)}):
                self.assertFalse(load_ui_settings(root / "cfg.json")["close_to_tray"])
                themes_dir = root / "Palace" / "themes"
                themes_dir.mkdir(parents=True, exist_ok=True)
                legacy_fp = themes_dir / "fairybread.json"
                legacy_fp.write_text(
                    json.dumps({"id": "fairybread", "name": "Fairybread (Iced VoVo & 100s & 1000s)"}),
                    encoding="utf-8",
                )
                palace_theme._ENSURED_THEME_DIRS.clear()
                available = {k for k, _ in palace_theme.list_available_themes()}
                self.assertNotIn("fairybread", available)
                self.assertFalse(legacy_fp.exists())
                self.assertEqual(palace_theme.load_theme_dict("fairybread")["id"], "dark")

                # MSIX suppression blocks external binary installer prompts while keeping catalog sync
                with patch.object(catalog_sync, "is_msix_packaged", return_value=True):
                    res = catalog_sync.sync_remote_catalog(
                        config_path=root / "cfg.json",
                        cache_path=root / "cache.json",
                        current_version="0.92f",
                        force=True,
                        fetcher=lambda _u, _e, _t: (
                            200,
                            {
                                "schema_version": 1,
                                "latest_app_version": "0.99z",
                                "download_url": "https://fairybread.me/Setup.exe",
                                "model_token_rates_per_1m": {},
                            },
                            "",
                        ),
                    )
                    self.assertTrue(res["store_managed_updates"])
                    self.assertFalse(res["has_newer_version"])
                    self.assertFalse(res["update_available"])
                    self.assertEqual(res["download_url"], "")

    def test_move_normal_and_experimental_dbs_and_keys_only_backup(self):
        from backup_service import create_full_backup_zip, inspect_backup_zip, restore_full_backup_zip
        from credential_store import CredentialStore
        from palace_config import (
            compute_palace_storage_stats,
            move_experimental_data_to_directory,
            move_palace_data_to_directory,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_app = root / "localapp"
            with patch.dict(os.environ, {"LOCALAPPDATA": str(local_app)}):
                app_dir = local_app / "Palace"
                app_dir.mkdir(parents=True)
                cfg = app_dir / "palace_config.json"
                cfg.write_text('{"providers": {"openai": {"enabled": true}}}', encoding="utf-8")
                CredentialStore(app_dir / "credentials.json").set_api_key("openai", "sk-anchor-test-999")
                (app_dir / "sessions").mkdir()
                (app_dir / "sessions" / "chat1.json").write_text("[]", encoding="utf-8")
                exp_src = app_dir / "experimental_sandbox" / "idle_palace"
                exp_src.mkdir(parents=True)
                (exp_src / "ai_idle_memory.json").write_text('{"notes": [{"title": "exp1"}]}', encoding="utf-8")

                # Move Normal DB to another folder while keeping credentials.json & palace_config.json in AppData
                norm_dst = root / "D_NormalDB"
                res_n = move_palace_data_to_directory(norm_dst, config_path=cfg)
                self.assertEqual(Path(res_n["new_root"]), norm_dst.resolve())
                self.assertTrue((norm_dst / "sessions" / "chat1.json").is_file())
                self.assertFalse((norm_dst / "credentials.json").exists())
                self.assertFalse((norm_dst / "palace_config.json").exists())
                self.assertTrue((app_dir / "credentials.json").is_file())

                # Move Experimental DB independently
                exp_dst = root / "E_ExpDB"
                res_e = move_experimental_data_to_directory(exp_dst, config_path=cfg)
                self.assertEqual(Path(res_e["new_root"]), exp_dst.resolve())
                self.assertTrue((exp_dst / "idle_palace" / "ai_idle_memory.json").is_file())
                st = compute_palace_storage_stats(cfg)
                self.assertEqual(Path(st["experimental_root"]), exp_dst.resolve())

                # Keys & Settings Only backup excludes memory/sessions/images
                keys_zip = root / "keys_only.zip"
                m = create_full_backup_zip(
                    keys_zip,
                    config_path=cfg,
                    include_memory=False,
                    include_settings=True,
                    include_generated_images=False,
                    include_credentials=True,
                    backup_password="StrongKeyPassword1!",
                )
                self.assertTrue(m["password_protected"])
                self.assertFalse(m["included_memory"])
                info = inspect_backup_zip(keys_zip)
                self.assertFalse(any("sessions/" in f or "memory.db" in f for f in info["files"]))
                self.assertIn("vault/credentials.vault.enc", info["files"])

                rest_app = root / "restored_app"
                rest_cfg = root / "restored_cfg.json"
                rsum = restore_full_backup_zip(
                    keys_zip,
                    config_path=rest_cfg,
                    appdata_root=rest_app,
                    backup_password="StrongKeyPassword1!",
                    restore_memory=False,
                    restore_settings=True,
                )
                self.assertTrue(rsum["password_unlocked"])
                self.assertEqual(
                    CredentialStore(rest_app / "credentials.json").get_api_key("openai"),
                    "sk-anchor-test-999",
                )

    def test_weather_auto_search_bing_fallback_qwen_retry_synthesizer_and_integrity(self):
        from openai_provider import OpenAIProvider
        from providers import ProviderResponse
        from provider_result import ProviderResult
        import search_service
        from synthesizer import PalaceSynthesizer
        from integrity_service import build_integrity_manifest, get_or_create_signing_keypair, verify_installation_integrity

        # 1) Real-time auto-promotion in Default mode
        depth, _q = search_service.parse_search_command(
            "what is the current weather forecast for Adelaide and area code 5075",
            ui_search_depth="default",
        )
        self.assertEqual(depth, "light")
        off_depth, _q2 = search_service.parse_search_command(
            "what is the current weather forecast for Adelaide",
            ui_search_depth="off",
        )
        self.assertEqual(off_depth, "none")

        # 2) Mocked live weather lookup (Zippopotam + Open-Meteo)
        class _FakeHTTPResp:
            def __init__(self, status: int, body: bytes):
                self.status = status
                self._body = body
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self, *_n): return self._body

        def _fake_net(req, timeout=5.0):
            u = req.full_url
            if "api.zippopotam.us/au/5075" in u:
                return _FakeHTTPResp(200, json.dumps({
                    "places": [{"place name": "Paradise", "state abbreviation": "SA", "latitude": "-34.8679", "longitude": "138.6767"}]
                }).encode("utf-8"))
            if "geocoding-api.open-meteo.com" in u:
                return _FakeHTTPResp(200, json.dumps({
                    "results": [{"name": "Adelaide", "admin1": "South Australia", "country_code": "AU", "latitude": -34.928, "longitude": 138.598}]
                }).encode("utf-8"))
            if "api.open-meteo.com/v1/forecast" in u:
                return _FakeHTTPResp(200, json.dumps({
                    "timezone": "Australia/Adelaide",
                    "current": {"time": "2026-11-22T15:00", "temperature_2m": 24.1, "apparent_temperature": 23.5, "relative_humidity_2m": 52, "weather_code": 2, "wind_speed_10m": 11.0, "wind_direction_10m": 315, "precipitation": 0.0},
                    "daily": {"time": ["2026-11-22", "2026-11-23", "2026-11-24"], "weather_code": [2, 61, 0], "temperature_2m_max": [28.7, 19.1, 22.2], "temperature_2m_min": [14.0, 12.1, 10.5], "precipitation_probability_max": [10, 80, 5], "precipitation_sum": [0.0, 4.2, 0.0]},
                }).encode("utf-8"))
            if "html.duckduckgo.com" in u:
                return _FakeHTTPResp(202, b"<html>anomaly challenge</html>")
            if "bing.com/search" in u:
                return _FakeHTTPResp(200, b"<rss><channel><item><title>Adelaide Forecast</title><link>https://example.org/adelaide</link><description>Sunny 28C</description></item></channel></rss>")
            raise AssertionError(f"Unexpected URL in mock: {u}")

        with patch("urllib.request.urlopen", side_effect=_fake_net):
            wblk = search_service.fetch_live_weather_context("weather forecast Adelaide 5075")
            self.assertIn("24.1", wblk)
            self.assertIn("Paradise", wblk)
            self.assertIn("BOM ACCESS-G", wblk)
            ddg_hits = search_service._search_duckduckgo_html("Adelaide weather")
            self.assertEqual(len(ddg_hits), 1)
            self.assertEqual(ddg_hits[0].source, "bing")

        # 3) Qwen empty-content auto-retry with enable_thinking=False
        calls = []
        class _FakeMsg:
            def __init__(self, content, reasoning=""):
                self.content = content
                self.reasoning_content = reasoning
                self.model_extra = {}
        class _FakeChoice:
            def __init__(self, msg, finish_reason="stop"):
                self.message = msg
                self.finish_reason = finish_reason
        class _FakeComp:
            def __init__(self, msg):
                self.choices = [_FakeChoice(msg)]
        class _FakeChatComp:
            def create(self, **kwargs):
                calls.append(kwargs)
                if len(calls) == 1:
                    return _FakeComp(_FakeMsg("", "thinking..."))
                return _FakeComp(_FakeMsg("24.1°C and partly cloudy."))

        qwen = OpenAIProvider("k", model="Qwen/Qwen3.8-27B", base_url="https://api.deepinfra.com/v1/openai", provider_name="qwen", max_tokens=8192)
        qwen.client = type("_C", (), {"chat": type("_Chat", (), {"completions": _FakeChatComp()})()})()
        qres = qwen.generate("Weather?")
        self.assertEqual(qres.text, "24.1°C and partly cloudy.")
        self.assertEqual(calls[1]["extra_body"]["chat_template_kwargs"]["enable_thinking"], False)

        # 4) Normal conversational synthesizer suppresses PAUSED / ALL TASKS COMPLETED footer instruction
        syn_prompts = []
        spy = type("_Spy", (), {"generate": lambda _s, p: (syn_prompts.append(p) or ProviderResponse(text="Sunny today.", provider="gemini"))})()
        syn = PalaceSynthesizer("gemini", spy)
        syn.synthesize(
            "What is the weather in Adelaide?",
            {
                "gemini": ProviderResult(provider_name="gemini", response=ProviderResponse(text="24C", provider="gemini")),
                "deepseek": ProviderResult(provider_name="deepseek", response=ProviderResponse(text="24C", provider="deepseek")),
            },
            allow_autopatch_banner=False,
        )
        self.assertNotIn("MANDATORY END-OF-TURN STATUS BANNER", syn_prompts[-1])
        self.assertIn("NORMAL REPLY FORMAT RULE", syn_prompts[-1])

        # 5) Integrity Ed25519 manifest signing & tamper detection
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key_dir = root / "keys"
            app_dir = root / "app"
            app_dir.mkdir()
            (app_dir / "Fairybread.exe").write_bytes(b"MZ-OFFICIAL-EXE")
            (app_dir / "palace_gui.py").write_text("print('ok')\n", encoding="utf-8")
            priv_pem, pub_b64 = get_or_create_signing_keypair(key_dir)
            build_integrity_manifest(app_dir, version="0.92f", private_pem=priv_pem, public_b64=pub_b64)
            v_ok = verify_installation_integrity(app_dir, public_b64=pub_b64)
            self.assertTrue(v_ok["ok"])
            self.assertEqual(v_ok["status"], "verified")
            # Tamper 1 byte -> must catch!
            (app_dir / "palace_gui.py").write_text("print('tampered')\n", encoding="utf-8")
            v_bad = verify_installation_integrity(app_dir, public_b64=pub_b64)
            self.assertFalse(v_bad["ok"])
            self.assertIn("palace_gui.py", v_bad["mismatches"])

    def test_backup_restore_4_cards_tooltips_and_top_menus_ui_audit(self):
        from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QLineEdit, QPushButton, QSlider
        from palace_gui import ManageAIsDialog, PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "palace_config.json"

            class _FakeMem:
                def build_prompt_context(self, _q): return ""

            win = PalaceWindow(
                store=SessionStore(root / "sess"),
                palace_factory=lambda _c: PalaceOrchestrator(_FakeMem(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "openai": True},
                config_path=cfg,
            )
            win.show()
            app.processEvents()
            for m in win._top_menus.values():
                self.assertTrue(m.toolTipsVisible())
            dlg = ManageAIsDialog(config_path=cfg, initial_page="Backup & Restore")
            dlg.resize(960, 740)
            dlg.show()
            app.processEvents()
            for cname in ("storageSpaceCard", "quickFoldersCard", "storedFilesCard", "backupVaultCard"):
                self.assertIsNotNone(dlg.findChild(QFrame, cname), msg=f"Missing card {cname}")
            cur_pg = dlg.pages.currentWidget()
            for cls in (QPushButton, QCheckBox, QLineEdit, QSlider):
                for w in cur_pg.findChildren(cls):
                    self.assertTrue(bool(w.toolTip()), msg=f"Missing tooltip on {cls.__name__}: {getattr(w, 'text', lambda: '')()}")
            aud = audit_palace_window_geometry(dlg)
            self.assertEqual(aud["clipped_widget_count"], 0, msg=str(aud.get("clipped_widgets")))
            dlg.reject()
            dlg.close()
            win._force_quit = True
            win.close()
            app.processEvents()


class V093ReleaseFeaturesTests(unittest.TestCase):
    def test_1_weather_map_radar_and_speech_stripping(self):
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor, QImage
        import urllib.request
        from palace_theme import format_markdown_and_drawings
        from search_service import render_live_weather_map_png
        from voice_service import clean_text_for_speech

        def _make_png_bytes(r: int, g: int, b: int, a: int) -> bytes:
            im = QImage(256, 256, QImage.Format.Format_ARGB32)
            im.fill(QColor(r, g, b, a))
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            im.save(buf, "PNG")
            return bytes(buf.data())

        tile_bytes = _make_png_bytes(25, 35, 50, 255)
        radar_bytes = _make_png_bytes(56, 189, 248, 120)

        class _FakeResp:
            def __init__(self, data: bytes):
                self._data = data
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
            def read(self, *_a):
                return self._data

        def _fake_urlopen(req, timeout=5.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "weather-maps.json" in url:
                return _FakeResp(json.dumps({
                    "host": "https://tilecache.rainviewer.com",
                    "radar": {"past": [{"path": "/v2/radar/1700000000", "time": 1700000000}]},
                }).encode("utf-8"))
            if "rainviewer" in url:
                return _FakeResp(radar_bytes)
            return _FakeResp(tile_bytes)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
                png_p = render_live_weather_map_png(
                    {"label": "Adelaide SA", "lat": -34.9285, "lon": 138.6007},
                    weather_data={"current": {"temperature_2m": 22.4, "apparent_temperature": 21.0, "wind_speed_10m": 14, "relative_humidity_2m": 55, "weather_code": 2}, "daily": {"uv_index_max": [7.5]}},
                    out_dir=root / "out",
                    cache_dir=root / "cache",
                )
            self.assertIsNotNone(png_p)
            self.assertTrue(png_p.is_file())
            out_img = QImage(str(png_p))
            self.assertEqual((out_img.width(), out_img.height()), (768, 512))

            rendered = format_markdown_and_drawings(
                f'[WEATHER_MAP path="{png_p}" title="Adelaide Live Radar"]\n\nMostly cloudy today.'
            )
            self.assertIn("Adelaide Live Radar", rendered)
            self.assertIn("<img", rendered)
            spoken = clean_text_for_speech(f'[WEATHER_MAP path="{png_p}" title="Adelaide Live Radar"] Warm afternoon ahead.')
            self.assertNotIn("WEATHER_MAP", spoken)
            self.assertIn("Warm afternoon ahead.", spoken)

    def test_2_straggler_grace_scaling_preserves_tiny_unit_test_timers(self):
        captured_graces: list[float | None] = []

        class _CapDispatcher:
            def __init__(self):
                self.providers = {k: object() for k in ("gemini", "openai", "qwen", "deepseek")}
                self.registry = None

            def dispatch(self, prompt, provider_names=None, on_result=None, per_provider_timeout=None, straggler_grace_seconds=None, cancel_event=None, **kw):
                captured_graces.append(straggler_grace_seconds)
                return {
                    p: ProviderResult(provider_name=p, response=ProviderResponse(text="ok", provider=p))
                    for p in (provider_names or ["gemini"])
                }

        class _NullMem:
            def search(self, _q):
                return SimpleNamespace(succeeded=True, context="ctx", error=None)

        orch = PalaceOrchestrator(_NullMem(), _CapDispatcher(), synthesizer=None)
        # Small test timer (< 5.0s) MUST NOT be inflated!
        with patch("palace_config.load_agent_defaults", return_value={
            **DEFAULT_AGENT_DEFAULTS,
            "smart_routing": False,
            "provider_timeout_sec": 45,
            "straggler_grace_sec": 0.25,
            "output_detail": "high",
        }):
            orch.run("Explain system architecture in detail", provider_names=["gemini", "openai", "qwen", "deepseek"], include_context=False)
        self.assertEqual(captured_graces[-1], 0.25)

        # Normal production grace (>= 5.0s) scales cleanly to >= 30.0s for reasoning models / high detail!
        with patch("palace_config.load_agent_defaults", return_value={
            **DEFAULT_AGENT_DEFAULTS,
            "smart_routing": False,
            "provider_timeout_sec": 45,
            "straggler_grace_sec": 15,
            "output_detail": "high",
        }):
            orch.run("Quick compare", provider_names=["gemini", "openai", "qwen", "deepseek"], include_context=False)
        self.assertGreaterEqual(float(captured_graces[-1] or 0.0), 30.0)

    def test_3_conversational_synthesizer_rapport_history_and_banter_fast_path(self):
        from memory_service import MemoryService
        from synthesizer import PalaceSynthesizer
        seen_hist: list[Any] = []
        seen_synth_prompts: list[str] = []

        class _ConvProv:
            def __init__(self, name: str):
                self.name = name
                self.calls = 0

            def generate(self, prompt: str, *, history_messages=None):
                self.calls += 1
                if "Create one strong final answer for the user." in prompt:
                    seen_synth_prompts.append(prompt)
                    seen_hist.append(history_messages)
                    return ProviderResponse(text="Natural direct synthesis", provider=self.name)
                return ProviderResponse(text=f"reply from {self.name}", provider=self.name)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx = ContextService(root / "sess.jsonl", session_id="s1")
            ctx.append_exchange("Let's fix the mutex bug", "Sure, here is the fix.")
            provs = {"openai": _ConvProv("openai"), "gemini": _ConvProv("gemini"), "deepseek": _ConvProv("deepseek")}
            reg = ProviderRegistry()
            for k, v in provs.items():
                reg.register(k, v)
            orch = PalaceOrchestrator(MemoryService(db_path=root / "mem.db"), ProviderDispatcher(reg), synthesizer=PalaceSynthesizer("openai", provs["openai"]), context_service=ctx)
            # Deep / regular coding runs council + synthesis receives direct-voice prompt & history
            orch.run("Compare mutex vs semaphore design tradeoffs cleanly", max_rounds=1)
            self.assertTrue(seen_synth_prompts)
            self.assertIn("Create one strong final answer for the user.", seen_synth_prompts[-1])
            self.assertIn("You are Fairybread, speaking directly to the user", seen_synth_prompts[-1])
            self.assertIsInstance(seen_hist[-1], list)
            self.assertTrue(any(m["role"] == "user" for m in seen_hist[-1]))

            # Pure short banter interlude routes to 1 fast natural voice without wasting all 3 calls
            calls_before = sum(p.calls for p in provs.values())
            res_banter = orch.run("haha tell me a quick programming joke!", max_rounds=2)
            calls_after = sum(p.calls for p in provs.values())
            self.assertEqual(len(res_banter.provider_results), 1)
            self.assertEqual(calls_after - calls_before, 1)

    def test_4_openrouter_hybrid_usage_cost_and_image_sidecar(self):
        from credential_store import CredentialStore
        from openai_provider import OpenAIProvider
        from palace_config import load_provider_configs, save_openrouter_hub_settings, save_provider_config
        from palace_theme import _save_engine_badge, get_image_cost_badge
        from provider_loader import load_configured_providers

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg = root / "cfg.json"
            cred = CredentialStore(path=root / "creds.json")
            cred.set_api_key("openrouter", "sk-or-test-key")
            cred.set_api_key("gemini", "AIza-direct-gemini")
            save_openrouter_hub_settings({"auto_fill_seats": True, "tier": "balanced"}, config_path=cfg)
            save_provider_config("deepseek", enabled=True, use_openrouter=True, config_path=cfg)

            loaded = load_configured_providers(cred, load_provider_configs(cfg), config_path=cfg, include_local_cli=False)
            # Direct key wins for gemini; OpenRouter fills deepseek (override) & openai/claude (auto-fill)
            self.assertIn("gemini", loaded)
            self.assertNotIsInstance(loaded["gemini"], OpenAIProvider)
            self.assertIn("deepseek", loaded)
            self.assertIsInstance(loaded["deepseek"], OpenAIProvider)
            self.assertEqual(loaded["deepseek"].base_url, "https://openrouter.ai/api/v1")
            self.assertIn("claude", loaded)

            # Extract exact usage.cost from OpenRouter response object
            fake_completion = SimpleNamespace(
                usage=SimpleNamespace(prompt_tokens=120, completion_tokens=45, cost=0.00123),
                choices=[SimpleNamespace(message=SimpleNamespace(content="Hello OpenRouter", reasoning_content=None), finish_reason="stop")],
            )
            self.assertAlmostEqual(OpenAIProvider._extract_explicit_cost(fake_completion), 0.00123, places=6)

            img_p = root / "sample.png"
            img_p.write_bytes(b"png")
            _save_engine_badge(img_p, "openai/gpt-5-image-mini (OpenRouter)", cost_usd=0.025)
            badge = get_image_cost_badge(img_p)
            self.assertIn("0.025", badge)

    def test_5_wizard_plan_selective_backup_restore_and_billing_ledger(self):
        from backup_service import create_full_backup_zip, inspect_backup_zip, restore_full_backup_zip
        from cost_service import GlobalBillingLedger
        from credential_store import CredentialStore
        from memory_service import MemoryService
        from setup_wizard import recommend_setup_plan

        plan = recommend_setup_plan(
            {"everything"},
            voice_pref="best_deepgram",
            tone_pref="warm",
            billing_pref="openrouter_one_bill",
            budget_pref="balanced",
        )
        ids = [i["id"] for i in plan["required_items"]]
        self.assertIn("openrouter", ids)
        self.assertIn("deepgram", ids)
        self.assertTrue(plan["auto_fill_seats"])
        self.assertEqual(plan["voice_settings_patch"]["tts_engine"], "deepgram")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_app = root / "src_app"
            src_app.mkdir()
            src_cfg = root / "src_cfg.json"
            src_cfg.write_text('{"ui_settings": {"theme": "dark"}}', encoding="utf-8")
            CredentialStore(path=src_app / "credentials.json").set_api_key("openai", "sk-secret-key-99")
            ms = MemoryService(db_path=src_app / "memory.db")
            ms.index.upsert("Router IP", "Router gateway is 192.168.1.1")

            zip_fp = root / "full_bak.zip"
            create_full_backup_zip(
                zip_fp,
                config_path=src_cfg,
                appdata_root=src_app,
                include_memory=True,
                include_settings=True,
                include_credentials=True,
                backup_password="pw123",
            )
            info = inspect_backup_zip(zip_fp)
            self.assertTrue(info["has_memory"])
            self.assertTrue(info["has_settings"])
            self.assertTrue(info["has_credentials"])
            self.assertTrue(info["password_protected"])

            # Selective restore: Memory ONLY (do not touch target credentials or config!)
            dst_app = root / "dst_app"
            dst_app.mkdir()
            dst_cfg = root / "dst_cfg.json"
            dst_cfg.write_text('{"ui_settings": {"theme": "custom"}}', encoding="utf-8")
            restore_full_backup_zip(
                zip_fp,
                config_path=dst_cfg,
                appdata_root=dst_app,
                restore_memory=True,
                restore_settings=False,
                restore_credentials=False,
            )
            self.assertTrue((dst_app / "memory.db").is_file())
            self.assertFalse((dst_app / "credentials.json").exists())
            self.assertIn("custom", dst_cfg.read_text(encoding="utf-8"))

            # GlobalBillingLedger cumulative + per-provider reset
            gl = GlobalBillingLedger(path=root / "gl.json", persist=True)
            gl.record({"kind": "llm", "provider": "openrouter", "cost_usd": 0.25})
            gl.record({"kind": "image", "provider": "gemini", "cost_usd": 0.04})
            gl.mark_provider_paid("openrouter", note="Paid card")
            snap = gl.snapshot()
            self.assertAlmostEqual(snap["lifetime_total_usd"], 0.29, places=6)
            self.assertAlmostEqual(snap["providers"]["openrouter"]["cycle_usd"], 0.0, places=6)
            self.assertAlmostEqual(snap["providers"]["openrouter"]["lifetime_usd"], 0.25, places=6)
            self.assertAlmostEqual(snap["providers"]["gemini"]["cycle_usd"], 0.04, places=6)

    def test_6_free_agent_local_memory_fast_recall_and_recheck_bypass(self):
        from memory_service import MemoryService
        called: list[str] = []

        class _RecProv:
            def __init__(self, name: str):
                self.name = name
            def generate(self, _p: str):
                called.append(self.name)
                return ProviderResponse(text=f"From {self.name}: gateway is 10.0.0.1", provider=self.name)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ms = MemoryService(db_path=root / "mem.db")
            ms.index.upsert("Home Router Gateway Address", "Home router gateway LAN IP address is 10.0.0.1")
            # Warm vector index / confirm recall hit exists
            hits = ms.find_high_confidence_local_recall("What is my home router gateway address?")
            self.assertTrue(hits)

            provs = {"openai": _RecProv("openai"), "cohere": _RecProv("cohere")}
            reg = ProviderRegistry()
            for k, v in provs.items():
                reg.register(k, v)
            orch = PalaceOrchestrator(ms, ProviderDispatcher(reg), synthesizer=None)
            res = orch.run("What is my home router gateway address?", include_memory=True, include_context=False)
            self.assertEqual(called, ["cohere"])
            self.assertIn("$0.00", res.final_answer or "")

            # Recheck bypasses free-agent shortcut and runs normal council
            called.clear()
            orch.run("recheck with full council what is my home router gateway address?", include_memory=True, include_context=False)
            self.assertEqual(set(called), {"openai", "cohere"})

    def test_7_installer_iss_v093_and_update_only(self):
        iss = (Path(__file__).with_name("fairybread_setup.iss")).read_text(encoding="utf-8")
        self.assertIn('AppDispVer "1.0.2"', iss)
        self.assertIn('AppWinVer "1.0.2.0"', iss)
        self.assertIn("1. Update only (Recommended", iss)
        self.assertIn("/UPDATEONLY", iss)
        self.assertIn("ShouldAutoRelaunchUpdateOnly", iss)


class TangentHumorAndWeatherFixTests(unittest.TestCase):
    def test_negated_drawing_request_and_no_stale_image_carryover(self):
        self.assertEqual(
            classify_drawing_request("Please do not try and draw the picture. Just write a prompt for me."),
            "none",
        )
        self.assertEqual(
            classify_drawing_request("don't render it, just give me the prompt"),
            "none",
        )
        self.assertNotEqual(classify_drawing_request("draw a red poppy with an ant"), "none")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_fp = root / "poppy.png"
            img_fp.write_bytes(_make_sample_png_bytes())

            class _PriorImageCtx:
                session_id = "negated_draw_test"

                def load_recent(self, max_chars: int = 12000):
                    return (
                        "USER: draw a red poppy with an ant\n\n"
                        f'ASSISTANT: [GENERATE_IMAGE path="{img_fp}" prompt="red poppy" title="Poppy"]'
                    )

                def append_exchange(self, *args, **kwargs):
                    return ("u", "a")

            captured_dispatch: list[dict[str, object]] = []
            reg = ProviderRegistry()
            reg.register("openai", _StubProvider("openai", lambda _p: "Here is a clean text prompt for the poppy."))
            disp = ProviderDispatcher(reg)
            orig_dispatch = disp.dispatch

            def _spy_dispatch(*args, **kwargs):
                captured_dispatch.append({"attached_images": kwargs.get("attached_images"), "kwargs": kwargs})
                return orig_dispatch(*args, **kwargs)

            disp.dispatch = _spy_dispatch  # type: ignore[method-assign]
            orch = PalaceOrchestrator(_FakeMemory(), disp, synthesizer=None, context_service=_PriorImageCtx())
            res = orch.run(
                "Please do not try and draw the picture. Just write a prompt for me.",
                provider_names=["openai"],
                include_context=True,
                save_to_context=False,
                max_rounds=1,
            )
            self.assertIn("prompt", (res.final_answer or "").lower())
            self.assertTrue(captured_dispatch)
            for call in captured_dispatch:
                self.assertFalse(call["attached_images"])

    def test_autopatch_terse_confirm_blocks_dark_patch_and_proceed_draw(self):
        self.assertFalse(is_terse_patch_confirmation("proceed and draw it"))
        self.assertFalse(is_terse_patch_confirmation("yes, write a prompt for the poppy"))
        self.assertTrue(is_terse_patch_confirmation("Apply. (just in case I confused you)."))
        self.assertTrue(is_terse_patch_confirmation("Proceed"))

        class _DarkPatchCtx:
            session_id = "dark_patch_ctx"

            def load_recent(self, max_chars: int = 12000):
                return (
                    "USER: Describe the poppy petals\n\n"
                    "ASSISTANT: Notice the dark patch at the base of the red poppy cup where the ant rests."
                )

            def append_exchange(self, *args, **kwargs):
                return ("u", "a")

        reg = ProviderRegistry()
        prov = _StubProvider("openai", lambda _p: "Sure thing, ready whenever you are.")
        reg.register("openai", prov)
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None, context_service=_DarkPatchCtx())
        with patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Autopatch must not fire on 'dark patch'!")):
            res = orch.run(
                "yes",
                provider_names=["openai"],
                include_context=True,
                save_to_context=False,
                max_rounds=1,
            )
        self.assertTrue(prov.calls)
        self.assertNotIn("AUTOPATCH", prov.calls[0].upper())
        self.assertEqual(res.final_answer, "Sure thing, ready whenever you are.")

    def test_soft_topic_shift_tangent_demotes_old_context_and_keeps_thread(self):
        from orchestrator import detect_topic_shift

        prior_snippet = 'USER:\ndraw a red poppy with an ant\n\nASSISTANT:\n[GENERATE_IMAGE prompt="red poppy"]'
        self.assertTrue(detect_topic_shift("I need to go buy milk from the shops, quick detour", prior_snippet))
        self.assertFalse(detect_topic_shift("add a second moon to the poppy", prior_snippet))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            img_fp = root / "poppy_tangent.png"
            img_fp.write_bytes(_make_sample_png_bytes())
            sess_path = root / "thread_session.jsonl"
            ctx = ContextService(sess_path)
            orig_sid = ctx.session_id
            ctx.append_exchange(
                "draw a red poppy with an ant",
                f'[GENERATE_IMAGE path="{img_fp}" prompt="red poppy" title="Red Poppy"]',
            )

            captured_attached: list[object] = []
            reg = ProviderRegistry()
            prov = _StubProvider("openai", lambda _p: "Grab full cream milk while you're out — watch out for the bakery aisle.")
            reg.register("openai", prov)
            disp = ProviderDispatcher(reg)
            orig_dispatch = disp.dispatch

            def _spy_dispatch(*args, **kwargs):
                captured_attached.append(kwargs.get("attached_images"))
                return orig_dispatch(*args, **kwargs)

            disp.dispatch = _spy_dispatch  # type: ignore[method-assign]
            orch = PalaceOrchestrator(_FakeMemory(), disp, synthesizer=None, context_service=ctx)
            res = orch.run(
                "I need to go buy milk from the shops, quick detour",
                provider_names=["openai"],
                include_context=True,
                save_to_context=True,
                max_rounds=1,
            )
            self.assertTrue(prov.calls)
            self.assertIn("[EARLIER IN THIS CONVERSATION — BACKGROUND ONLY", prov.calls[0])
            self.assertTrue(all(not x for x in captured_attached))
            self.assertEqual(ctx.session_id, orig_sid)
            records = [json.loads(line) for line in sess_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([r["role"] for r in records], ["user", "assistant", "user", "assistant"])
            self.assertIn("milk", (res.final_answer or "").lower())

    def test_casual_banter_fast_path_works_with_gui_provider_names_and_no_history_duplication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_path = root / "palace_config.json"
            provs = {
                "openai": _StubProvider("openai", lambda _p: "Haha, any time mate."),
                "cohere": _StubProvider("cohere", lambda _p: "Cohere should be skipped on 1-AI casual banter."),
            }
            reg = ProviderRegistry()
            for k, v in provs.items():
                reg.register(k, v)
            synth = PalaceSynthesizer(
                "openai",
                _StubProvider("openai_synth", lambda _p: "Synth should not run"),
                fallback_providers={},
            )
            orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=synth, context_service=None)
            with patch("palace_config.load_agent_defaults", return_value={"smart_routing": True, "synthesizer_mode": "auto_fast", "provider_timeout_sec": 30, "straggler_grace_sec": 0}), \
                 patch("palace_config.CONFIG_PATH", cfg_path):
                orch.run(
                    "haha nice one, thanks mate!",
                    provider_names=["openai", "cohere"],
                    include_context=False,
                    save_to_context=False,
                    max_rounds=2,
                )
            self.assertEqual(len(provs["openai"].calls), 1)
            self.assertEqual(len(provs["cohere"].calls), 0)
            self.assertNotIn("=== COUNCIL ROSTER", provs["openai"].calls[0])

        # Dispatcher + Synthesizer strip duplicate inline RECENT SESSION HISTORY only when history_messages is supported & passed
        class _HistoryAwareProv(AIProvider):
            name = "openai"

            def __init__(self):
                self.prompts: list[str] = []
                self.histories: list[object] = []

            def generate(self, prompt: str, history_messages=None) -> ProviderResponse:
                self.prompts.append(prompt)
                self.histories.append(history_messages)
                return ProviderResponse(text="Clean single-history reply", provider="openai", model="gpt-test")

        class _LegacyProv(AIProvider):
            name = "cohere"

            def __init__(self):
                self.prompts: list[str] = []

            def generate(self, prompt: str) -> ProviderResponse:
                self.prompts.append(prompt)
                return ProviderResponse(text="Legacy inline-history reply", provider="cohere", model="cohere-test")

        h_prov = _HistoryAwareProv()
        l_prov = _LegacyProv()
        reg2 = ProviderRegistry()
        reg2.register("openai", h_prov)
        reg2.register("cohere", l_prov)
        disp2 = ProviderDispatcher(reg2)
        inline_prompt = (
            "=== RECENT SESSION HISTORY (CONVERSATION MEMORY) ===\n"
            "USER: Remember the red poppy\n\n"
            "ASSISTANT: Got it.\n"
            "=== END SESSION HISTORY ===\n\n"
            "CURRENT USER QUESTION:\nWhat colour was the flower?"
        )
        hist_msgs = [{"role": "user", "content": "Remember the red poppy"}, {"role": "assistant", "content": "Got it."}]
        disp2.dispatch(
            inline_prompt,
            provider_names=["openai", "cohere"],
            history_messages=hist_msgs,
        )
        self.assertEqual(len(h_prov.prompts), 1)
        self.assertNotIn("RECENT SESSION HISTORY", h_prov.prompts[0])
        self.assertNotIn("Remember the red poppy", h_prov.prompts[0])
        self.assertIn("What colour was the flower?", h_prov.prompts[0])
        self.assertEqual(h_prov.histories[0], hist_msgs)
        self.assertEqual(len(l_prov.prompts), 1)
        self.assertIn("USER: Remember the red poppy", l_prov.prompts[0])

        synth_prov = _HistoryAwareProv()
        synth2 = PalaceSynthesizer("openai", synth_prov, fallback_providers={})
        synth_res = synth2.synthesize(
            "What colour was the flower?",
            {
                "cohere": ProviderResult(provider_name="cohere", response=ProviderResponse(text="It was red.", provider="cohere")),
                "gemini": ProviderResult(provider_name="gemini", response=ProviderResponse(text="Bright red petals with a black centre.", provider="gemini")),
            },
            session_context="USER: Remember the red poppy\n\nASSISTANT: Got it.",
            history_messages=hist_msgs,
        )
        self.assertTrue(synth_res.succeeded)
        self.assertEqual(len(synth_prov.prompts), 1)
        self.assertNotIn("RECENT SESSION HISTORY", synth_prov.prompts[0])
        self.assertNotIn("Remember the red poppy", synth_prov.prompts[0])
        self.assertEqual(synth_prov.histories[0], hist_msgs)

    def test_humor_setting_roundtrip_voice_companion_and_settings_dialog(self):
        from palace_config import (
            HUMOR_LEVEL_CHOICES,
            format_personalization_prompt_block,
            load_personalization_settings,
            save_personalization_settings,
        )
        from palace_gui import ManageAIsDialog
        from palace_ouroboros import audit_palace_window_geometry
        from voice_companion import VoiceCompanion

        self.assertEqual([slug for slug, _lbl in HUMOR_LEVEL_CHOICES], ["none", "minimal", "average", "high"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            temp_cfg = root / "palace_config.json"

            save_personalization_settings({"humor": "none"}, config_path=temp_cfg)
            self.assertEqual(load_personalization_settings(temp_cfg)["humor"], "none")
            none_blk = format_personalization_prompt_block(temp_cfg, conversational_scale="casual")
            self.assertIn("Strictly zero jokes", none_blk)
            self.assertIn("Conversational prose only", none_blk)

            save_personalization_settings({"humor": "high"}, config_path=temp_cfg)
            self.assertEqual(load_personalization_settings(temp_cfg)["humor"], "high")
            high_blk = format_personalization_prompt_block(temp_cfg, conversational_scale="casual")
            self.assertIn("Humor (High Humor)", high_blk)

            # VoiceCompanion injects humor & tangent rules for both talk_only=True and talk_only=False
            vc_prompts: list[str] = []

            def _fake_vc_llm(p: str) -> str:
                vc_prompts.append(p)
                if "JSON" in p and "spoken_reply" in p:
                    return json.dumps({"action": "chat", "spoken_reply": "Coffee first, code second."})
                return "Coffee first, code second."

            vc = VoiceCompanion(config_path=temp_cfg, llm_callable=_fake_vc_llm)
            vc.respond("Wait, before that, did I leave the kettle on?", talk_only=True)
            vc.respond("Anyway, back to coffee — flat white or long black?", talk_only=False)
            self.assertEqual(len(vc_prompts), 2)
            for p_txt in vc_prompts:
                self.assertIn("Humor (High Humor)", p_txt)
                self.assertIn("side tangents", p_txt)

            # Reset to average, then verify Cancel/reject() reverts while OK/save_settings() persists
            save_personalization_settings({"humor": "average"}, config_path=temp_cfg)
            app = QApplication.instance() or QApplication([])
            dlg = ManageAIsDialog(config_path=temp_cfg, initial_page="Memory & Personalization")
            try:
                h_idx = dlg.pers_humor_combo.findData("high")
                self.assertGreaterEqual(h_idx, 0)
                dlg.pers_humor_combo.setCurrentIndex(h_idx)
                dlg.show()
                app.processEvents()
                aud = audit_palace_window_geometry(dlg)
                self.assertEqual(aud["clipped_widget_count"], 0, msg=str(aud.get("clipped_widgets")))
                dlg.reject()
                app.processEvents()
            finally:
                dlg.deleteLater()
            self.assertEqual(load_personalization_settings(temp_cfg)["humor"], "average")

            dlg2 = ManageAIsDialog(config_path=temp_cfg, initial_page="Memory & Personalization")
            try:
                dlg2.pers_humor_combo.setCurrentIndex(dlg2.pers_humor_combo.findData("high"))
                dlg2.save_settings()
                app.processEvents()
            finally:
                dlg2.deleteLater()
            self.assertEqual(load_personalization_settings(temp_cfg)["humor"], "high")

    def test_weather_place_extraction_ignores_show_and_rejects_fuzzy_mismatch(self):
        import urllib.request
        from search_service import (
            _extract_weather_place_candidates,
            _pick_best_geocoding_result,
            fetch_live_weather_bundle,
        )

        self.assertEqual(_extract_weather_place_candidates("show me the current weather for Adelaide"), ["Adelaide"])
        self.assertEqual(
            _extract_weather_place_candidates("what's the weather in Port Adelaide tomorrow?"),
            ["Port Adelaide"],
        )
        self.assertIsNone(_pick_best_geocoding_result("show", [{"name": "Shut", "country_code": "IR"}]))

        class _FakeHTTPResp:
            def __init__(self, body: bytes):
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *_n):
                return self._body

        def _fake_urlopen(req, timeout=5.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "geocoding-api.open-meteo.com" in url:
                if "name=show" in url.lower():
                    return _FakeHTTPResp(json.dumps({
                        "results": [{"name": "Shut", "admin1": "West Azerbaijan Province", "country_code": "IR", "latitude": 39.2192, "longitude": 44.77}]
                    }).encode("utf-8"))
                return _FakeHTTPResp(json.dumps({
                    "results": [{"name": "Adelaide", "admin1": "South Australia", "country_code": "AU", "latitude": -34.92866, "longitude": 138.59863, "population": 1387290}]
                }).encode("utf-8"))
            if "api.open-meteo.com/v1/forecast" in url:
                return _FakeHTTPResp(json.dumps({
                    "timezone": "Australia/Adelaide",
                    "current": {
                        "time": "2026-11-22T21:45",
                        "temperature_2m": 18.1,
                        "apparent_temperature": 16.6,
                        "relative_humidity_2m": 73,
                        "weather_code": 0,
                        "wind_speed_10m": 17.7,
                        "wind_direction_10m": 225,
                        "wind_gusts_10m": 24.0,
                        "precipitation": 0.0,
                    },
                    "hourly": {"time": ["2026-11-22T22:00"], "temperature_2m": [17.8], "precipitation_probability": [0]},
                    "daily": {
                        "time": ["2026-11-22", "2026-11-23", "2026-11-24"],
                        "weather_code": [0, 51, 3],
                        "temperature_2m_max": [29.5, 18.5, 19.4],
                        "temperature_2m_min": [17.4, 14.2, 11.4],
                        "precipitation_probability_max": [49, 63, 0],
                        "precipitation_sum": [4.0, 1.4, 0.0],
                        "uv_index_max": [8.5, 6.0, 7.0],
                    },
                }).encode("utf-8"))
            raise AssertionError(f"Unexpected URL in mock: {url}")

        with patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
            bundle = fetch_live_weather_bundle("show me the current weather for Adelaide")
        self.assertIsNotNone(bundle.get("primary_location"))
        self.assertEqual(bundle["primary_location"]["label"], "Adelaide, South Australia, AU")
        self.assertNotIn("Shut", bundle.get("text", ""))

    def test_weather_map_render_threadsafe_without_pil_on_worker_thread(self):
        import sys
        import threading
        import urllib.request
        from PySide6.QtCore import QBuffer, QIODevice
        from PySide6.QtGui import QColor
        from search_service import render_live_weather_map_png

        def _make_tile(r: int, g: int, b: int, a: int) -> bytes:
            im = QImage(256, 256, QImage.Format.Format_ARGB32)
            im.fill(QColor(r, g, b, a))
            buf = QBuffer()
            buf.open(QIODevice.OpenModeFlag.WriteOnly)
            im.save(buf, "PNG")
            return bytes(buf.data())

        tile_bytes = _make_tile(20, 30, 44, 255)
        radar_bytes = _make_tile(56, 189, 248, 120)

        class _FakeResp:
            def __init__(self, data: bytes):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *_n):
                return self._data

        def _fake_urlopen(req, timeout=5.0):
            url = req.full_url if hasattr(req, "full_url") else str(req)
            if "weather-maps.json" in url:
                return _FakeResp(json.dumps({
                    "host": "https://tilecache.rainviewer.com",
                    "radar": {"past": [{"path": "/v2/radar/1700000000", "time": 1700000000}]},
                }).encode("utf-8"))
            if "rainviewer" in url:
                return _FakeResp(radar_bytes)
            return _FakeResp(tile_bytes)

        result_holder: dict[str, object] = {}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(sys.modules, {"PIL": None, "PIL.Image": None, "PIL.ImageDraw": None}), \
                 patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
                def _worker():
                    try:
                        result_holder["png"] = render_live_weather_map_png(
                            {"label": "Adelaide, South Australia, AU", "lat": -34.92866, "lon": 138.59863},
                            weather_data={
                                "current": {
                                    "temperature_2m": 18.1,
                                    "apparent_temperature": 16.6,
                                    "wind_speed_10m": 17.7,
                                    "relative_humidity_2m": 73,
                                    "weather_code": 0,
                                },
                                "daily": {"uv_index_max": [8.5]},
                            },
                            out_dir=root / "out",
                            cache_dir=root / "cache",
                        )
                    except Exception as exc:
                        result_holder["exc"] = exc

                t = threading.Thread(target=_worker)
                t.start()
                t.join(15.0)
            self.assertFalse(t.is_alive())
            self.assertNotIn("exc", result_holder)
            png_p = result_holder.get("png")
            self.assertIsNotNone(png_p)
            self.assertTrue(Path(png_p).is_file())
            out_img = QImage(str(png_p))
            self.assertEqual((out_img.width(), out_img.height()), (768, 512))


class GraphicsOpenAIAndDeepChatProfileTests(unittest.TestCase):
    def test_deep_chat_auto_merge_openrouter_translation_and_threadsafe_overrides(self):
        from palace_config import (
            load_ai_squads,
            resolve_profile_model_override,
            save_ai_squads,
        )

        self.assertEqual(
            resolve_profile_model_override("openai", "gpt-5.6-sol", is_openrouter=True),
            "openai/gpt-5.6-sol",
        )
        self.assertEqual(
            resolve_profile_model_override("gemini", "gemini-4-carbon", is_openrouter=True),
            "google/gemini-4-carbon",
        )
        self.assertEqual(
            resolve_profile_model_override("deepseek", "deepseek-reasoner", is_openrouter=True),
            "deepseek/deepseek-r1-0528",
        )
        self.assertEqual(
            resolve_profile_model_override("claude", "claude-3-7-sonnet-latest", is_openrouter=True),
            "anthropic/claude-sonnet-5.5",
        )
        self.assertEqual(
            resolve_profile_model_override("openai", "openai/gpt-5.6-sol", is_openrouter=False),
            "gpt-5.6-sol",
        )

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            # Legacy saved ai_squads without deep_chat -> auto-merges deep_chat cleanly after light_chat
            cfg.write_text(
                json.dumps({
                    "ai_squads": {
                        "light_chat": {
                            "label": "💬 Light Chat (Free / Fast)",
                            "providers": ["groq", "cohere"],
                            "deliberate": False,
                            "code_access": False,
                            "max_ais": 0,
                        },
                        "code": {
                            "label": "💻 Code AIs",
                            "providers": ["deepseek"],
                            "deliberate": True,
                            "code_access": True,
                            "max_ais": 0,
                        },
                    }
                }),
                encoding="utf-8",
            )
            squads = load_ai_squads(cfg)
            self.assertEqual(list(squads.keys()), ["light_chat", "deep_chat", "code"])
            self.assertEqual(squads["deep_chat"]["context_depth"], "deep")
            self.assertEqual(squads["deep_chat"]["model_overrides"]["openai"], "gpt-6.2-sol")
            self.assertEqual(squads["deep_chat"]["model_overrides"]["gemini"], "gemini-4-carbon")
            self.assertEqual(squads["deep_chat"]["model_overrides"]["deepseek"], "deepseek-v4-pro")
            self.assertIn("claude", squads["deep_chat"]["model_overrides"])

            # Deleted built-in stays deleted across reloads
            del squads["deep_chat"]
            save_ai_squads(squads, cfg, deleted_builtin_squads=["deep_chat"])
            self.assertNotIn("deep_chat", load_ai_squads(cfg))

        # Thread-safe per-call model_override + context_depth='deep' (64K / 32 turns)
        captured_oai: list[dict[str, object]] = []
        captured_or: list[dict[str, object]] = []
        captured_gem: list[dict[str, object]] = []

        oai_prov = OpenAIProvider(api_key="sk-test", model="gpt-5-mini")
        oai_prov.client = SimpleNamespace(
            responses=SimpleNamespace(
                create=lambda **kw: (
                    captured_oai.append(kw),
                    SimpleNamespace(output_text="Deep OpenAI Sol reply", usage=SimpleNamespace(input_tokens=10, output_tokens=5)),
                )[1]
            )
        )
        or_prov = OpenAIProvider(
            api_key="sk-or",
            model="deepseek/deepseek-chat",
            base_url="https://openrouter.ai/api/v1",
            provider_name="deepseek",
        )
        or_prov.client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **kw: (
                        captured_or.append(kw),
                        SimpleNamespace(
                            choices=[SimpleNamespace(message=SimpleNamespace(content="DeepSeek R1 OpenRouter reply", reasoning_content=""), finish_reason="stop")],
                            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                        ),
                    )[1]
                )
            )
        )
        gem_prov = GeminiProvider(api_key="AIza-test", model="gemini-4-neon")
        gem_prov.client = SimpleNamespace(
            models=SimpleNamespace(
                generate_content=lambda **kw: (
                    captured_gem.append(kw),
                    SimpleNamespace(text="Deep Gemini Carbon reply", usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5)),
                )[1]
            )
        )

        reg = ProviderRegistry()
        reg.register("openai", oai_prov)
        reg.register("deepseek", or_prov)
        reg.register("gemini", gem_prov)
        seen_max_chars: list[int] = []

        class _DepthCtx:
            session_id = "deep_chat_test"

            def load_recent(self, max_chars: int = 12000):
                seen_max_chars.append(max_chars)
                turns = [f"USER: Question {i}\n\nASSISTANT: Answer {i}" for i in range(25)]
                return "\n\n".join(turns)

            def append_exchange(self, *args, **kwargs):
                return ("q", "a")

        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None, context_service=_DepthCtx())
        res = orch.run(
            "Let's think deeply about system architecture across this long conversation",
            provider_names=["openai", "deepseek", "gemini"],
            include_context=True,
            save_to_context=False,
            max_rounds=1,
            model_overrides={"openai": "gpt-5.6-sol", "deepseek": "deepseek-reasoner", "gemini": "gemini-4-carbon"},
            context_depth="deep",
        )
        self.assertEqual(seen_max_chars, [64000])
        self.assertEqual(captured_oai[0]["model"], "gpt-5.6-sol")
        self.assertEqual(captured_or[0]["model"], "deepseek/deepseek-r1-0528")
        self.assertEqual(captured_gem[0]["model"], "gemini-4-carbon")
        # 25 exchanges = 50 historical messages + current user turn -> verify deep >16 messages preserved!
        self.assertGreater(len(captured_oai[0]["input"]), 30)
        self.assertEqual(res.provider_results["openai"].response.model, "gpt-5.6-sol")
        self.assertEqual(res.provider_results["gemini"].response.model, "gemini-4-carbon")
        # Base provider models remain unmutated!
        self.assertEqual(oai_prov.model, "gpt-5-mini")
        self.assertEqual(or_prov.model, "deepseek/deepseek-chat")
        self.assertEqual(gem_prov.model, "gemini-4-neon")

    def test_openai_image_26_sunburst_flare_complexity_and_multi_ref_edits(self):
        import urllib.request

        sample_out = _make_sample_png_bytes(64, 64, 0xFF2288CC)
        seen_requests: list[dict[str, object]] = []

        class _FakeResp:
            def __init__(self, body: bytes):
                self._body = body

            def read(self):
                return self._body

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def _fake_urlopen(req, timeout=115):
            raw_data = req.data or b""
            seen_requests.append({"url": req.full_url, "data": raw_data})
            return _FakeResp(json.dumps({"data": [{"b64_json": base64.b64encode(sample_out).decode("ascii")}]}).encode("utf-8"))

        class _OpenAIOnlyCreds:
            def get_api_key(self, name):
                return "sk-oai-test" if name == "openai" else None

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gen_dir = root / "generated_images"
            gen_dir.mkdir()
            ref1 = root / "prev_banner.png"
            ref2 = root / "fairy_icon.png"
            ref1.write_bytes(_make_sample_png_bytes(32, 32, 0xFF112233))
            ref2.write_bytes(_make_sample_png_bytes(32, 32, 0xFFFF66AA))

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=_OpenAIOnlyCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_fake_urlopen):
                out_sun = generate_ai_image_to_png(
                    "Keep kitchen workshop, move tiny fairy onto table rim",
                    title="SunburstEdit",
                    size="1024x1024",
                    quality="high",
                    allow_network=True,
                    primary_engine="gpt-image-2.6-sunburst",
                    fallback_engines=["gpt-image-2"],
                    reference_image_paths=[ref1, ref2],
                )
            self.assertIsNotNone(out_sun)
            self.assertTrue(out_sun.is_file())
            self.assertIn("gpt-image-2.6-sunburst", get_image_engine_badge(out_sun))
            self.assertIn("+ref", get_image_engine_badge(out_sun))
            self.assertEqual(len(seen_requests), 1)
            self.assertIn("/v1/images/edits", str(seen_requests[0]["url"]))
            body_bytes = seen_requests[0]["data"]
            self.assertIn(b'name="model"\r\n\r\ngpt-image-2.6-sunburst', body_bytes)
            self.assertIn(b'name="complexity"\r\n\r\nhigh', body_bytes)
            self.assertNotIn(b"input_fidelity", body_bytes)
            self.assertEqual(body_bytes.count(b'name="image[]"'), 2)

            # Flare draft generation (no refs -> /v1/images/generations with complexity=low)
            seen_requests.clear()
            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=_OpenAIOnlyCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_fake_urlopen):
                out_fl = generate_ai_image_to_png(
                    "Sunny kitchen table draft concept",
                    title="FlareDraft",
                    size="640x360",
                    quality="low",
                    allow_network=True,
                    primary_engine="gpt-image-2.6-flare",
                )
            self.assertIsNotNone(out_fl)
            self.assertIn("/v1/images/generations", str(seen_requests[0]["url"]))
            gen_json = json.loads(seen_requests[0]["data"].decode("utf-8"))
            self.assertEqual(gen_json["model"], "gpt-image-2.6-flare")
            self.assertEqual(gen_json["complexity"], "low")
            self.assertNotIn("input_fidelity", gen_json)
            self.assertIn("gpt-image-2.6-flare", get_image_engine_badge(out_fl))

            # Missing OpenAI key fails over immediately without sleeping
            class _GeminiOnlyCreds:
                def get_api_key(self, name):
                    return "gem-key" if name == "gemini" else None

            def _gem_open(req, timeout=75):
                return _FakeResp(json.dumps({
                    "candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(sample_out).decode("ascii")}}]}}]
                }).encode("utf-8"))

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=_GeminiOnlyCreds()), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_gem_open), \
                 patch("palace_theme.time.sleep", side_effect=AssertionError("Must not sleep on missing API key!")):
                out_fb = generate_ai_image_to_png(
                    "Instant missing-key failover render test",
                    title="MissingKeyFailover",
                    size="256x256",
                    quality="high",
                    allow_network=True,
                    primary_engine="gpt-image-2.6-sunburst",
                    fallback_engines=["gemini-3-pro-image"],
                    primary_retry_delay_sec=2.0,
                )
            self.assertIsNotNone(out_fb)
            self.assertIn("fallback", get_image_engine_badge(out_fb))
            self.assertTrue((root / "image_diagnostics.log").is_file())

    def test_pixel_anchored_prior_render_and_visual_critique_routing(self):
        from palace_theme import extract_rendered_image_paths_from_text

        self.assertEqual(classify_drawing_request("make this python function smaller"), "none")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gen_dir = root / "generated_images"
            up_dir = root / "uploads"
            gen_dir.mkdir()
            up_dir.mkdir()
            orig_png = root / "fairy_icon.png"
            orig_png.write_bytes(_make_sample_png_bytes(32, 32, 0xFFFF77AA))

            with patch("attachment_service.get_uploaded_files_dir", return_value=up_dir):
                att = extract_attachment(orig_png)

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme._RECENT_RENDER_MAP", {}):
                # Cache a previously rendered banner via network-less local write
                rendered_png = gen_dir / "Banner_1640x856_seed.png"
                rendered_png.write_bytes(_make_sample_png_bytes(64, 64, 0xFF446688))
                from palace_theme import _record_recent_render
                _record_recent_render("Warm fairy banner|1640x856|hd", rendered_png)

                prior_ctx = (
                    f"USER: make banner\n[ATTACHED_FILE_META kind=\"image\" name=\"{att.stored_path.name}\" stored=\"{att.stored_path.name}\"]\n\n"
                    "ASSISTANT: [GENERATE_IMAGE prompt=\"Warm fairy banner\" title=\"Banner\" size=\"1640x856\" quality=\"high\"]"
                )
                resolved_prev = extract_rendered_image_paths_from_text(prior_ctx)
                self.assertEqual(len(resolved_prev), 1)
                self.assertEqual(resolved_prev[0].resolve(), rendered_png.resolve())

                class _Ctx:
                    session_id = "critique_route_test"

                    def load_recent(self, max_chars: int = 12000):
                        return prior_ctx

                    def append_exchange(self, *args, **kwargs):
                        return ("q", "a")

                reg = ProviderRegistry()
                calls: dict[str, list[str]] = {}
                for pname in ("gemini", "openai", "deepseek", "mistral", "groq"):
                    def _mk(n=pname):
                        def _fn(p: str) -> str:
                            calls.setdefault(n, []).append(p)
                            return '[GENERATE_IMAGE prompt="Edited warm banner with teacup fairy on table rim" title="Banner Fixed" size="1640x856" quality="high"]'
                        return _fn
                    reg.register(pname, _StubProvider(pname, _mk()))
                disp = ProviderDispatcher(reg)
                dispatched_imgs: list[object] = []
                orig_disp = disp.dispatch

                def _spy_disp(*args, **kwargs):
                    dispatched_imgs.append(kwargs.get("images"))
                    return orig_disp(*args, **kwargs)

                disp.dispatch = _spy_disp  # type: ignore[method-assign]
                orch = PalaceOrchestrator(_FakeMemory(), disp, synthesizer=None, context_service=_Ctx())

                with patch("attachment_service.get_uploaded_files_dir", return_value=up_dir), \
                     patch("palace_theme.prewarm_generated_images") as mock_prewarm, \
                     patch("palace_config.load_graphics_settings", return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek"], "pipeline_mode": "single_vision"}):
                    res = orch.run(
                        "She's disproportionate to the chair and she's not really sitting on the chair properly. Clean up her image and have her smaller, and sitting on the table",
                        provider_names=["gemini", "openai", "deepseek", "mistral", "groq"],
                        include_context=True,
                        save_to_context=False,
                        max_rounds=2,
                    )

                self.assertEqual(set(res.provider_results.keys()), {"gemini"})
                self.assertFalse(calls.get("mistral"))
                self.assertFalse(calls.get("groq"))
                self.assertFalse(calls.get("deepseek"))
                self.assertIn("PIXEL-ANCHORED EDIT MODE", calls["gemini"][0])
                self.assertEqual(len(dispatched_imgs[0]), 2)
                self.assertEqual(Path(dispatched_imgs[0][0]).resolve(), rendered_png.resolve())
                self.assertEqual(Path(dispatched_imgs[0][1]).resolve(), att.stored_path.resolve())
                mock_prewarm.assert_called_once()
                passed_refs = mock_prewarm.call_args.kwargs.get("reference_image_paths")
                self.assertEqual(len(passed_refs), 2)

    def test_graphics_pipeline_modes_direct_and_single_vision(self):
        reg = ProviderRegistry()
        gem = _StubProvider("gemini", lambda _p: '[GENERATE_IMAGE prompt="Adelaide jetty at dusk" title="Jetty" size="1024x1024" quality="high"]')
        oai = _StubProvider("openai", lambda _p: '[GENERATE_IMAGE prompt="Adelaide jetty dusk 2" title="Jetty2" size="1024x1024" quality="high"]')
        ds = _StubProvider("deepseek", lambda _p: "DeepSeek text reply")
        reg.register("gemini", gem)
        reg.register("openai", oai)
        reg.register("deepseek", ds)

        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None)

        # 1) Direct mode bypasses ALL text LLMs and goes straight to prewarm_generated_images
        with patch("palace_theme.prewarm_generated_images") as mock_pw, \
             patch("palace_config.load_graphics_settings", return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek"], "pipeline_mode": "direct"}):
            res_d = orch.run(
                "draw a sunset over Adelaide jetty",
                provider_names=["gemini", "openai", "deepseek"],
                include_context=False,
                save_to_context=False,
            )
        self.assertEqual(len(gem.calls) + len(oai.calls) + len(ds.calls), 0)
        self.assertIsNotNone(res_d.synthesis)
        self.assertEqual(res_d.synthesis.provider_name, "direct_image")
        self.assertIn("[GENERATE_IMAGE", res_d.final_answer or "")
        self.assertIn("sunset over Adelaide jetty", res_d.final_answer or "")
        mock_pw.assert_called_once()

        # 2) Single Vision Optimizer mode routes to 1 vision specialist only
        with patch("palace_theme.prewarm_generated_images") as mock_pw2, \
             patch("palace_config.load_graphics_settings", return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek"], "pipeline_mode": "single_vision"}):
            orch.run(
                "draw a sunset over Adelaide jetty",
                provider_names=["gemini", "openai", "deepseek"],
                include_context=False,
                save_to_context=False,
                max_rounds=2,
            )
        self.assertEqual(len(gem.calls), 1)
        self.assertEqual(len(oai.calls), 0)
        self.assertEqual(len(ds.calls), 0)
        mock_pw2.assert_called_once()

    def test_settings_graphics_card_profiles_overrides_and_zero_clipping(self):
        from palace_config import PROVIDER_CATALOG, load_ai_squads
        from palace_gui import ManageAIsDialog
        from palace_ouroboros import audit_palace_window_geometry

        self.assertEqual(PROVIDER_CATALOG["openai"]["default_model"], "gpt-5-mini")

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            app = QApplication.instance() or QApplication([])
            dlg = ManageAIsDialog(config_path=cfg, initial_page="Agent Defaults")
            try:
                self.assertEqual(dlg.pages.count(), 12)
                p_idx = dlg.ad_primary_img_combo.findData("chatgpt-image-latest")
                d_idx = dlg.ad_draft_img_combo.findData("gemini-3.1-flash-image")
                pm_idx = dlg.ad_graphics_pipe_combo.findData("direct")
                self.assertGreaterEqual(p_idx, 0)
                self.assertGreaterEqual(d_idx, 0)
                self.assertGreaterEqual(pm_idx, 0)
                dlg.ad_primary_img_combo.setCurrentIndex(p_idx)
                dlg.ad_draft_img_combo.setCurrentIndex(d_idx)
                dlg.ad_graphics_pipe_combo.setCurrentIndex(pm_idx)

                dlg.show()
                app.processEvents()
                aud_ad = audit_palace_window_geometry(dlg)
                self.assertEqual(aud_ad["clipped_widget_count"], 0, msg=str(aud_ad.get("clipped_widgets")))

                prof_row = dlg.SETTINGS_PAGES.index("Profiles")
                dlg.nav_list.setCurrentRow(prof_row)
                app.processEvents()

                # Select deep_chat in squad list
                deep_row = -1
                for r in range(dlg.squad_list_widget.count()):
                    if dlg.squad_list_widget.item(r).data(256) == "deep_chat":  # Qt.ItemDataRole.UserRole == 256
                        deep_row = r
                        break
                self.assertGreaterEqual(deep_row, 0)
                dlg.squad_list_widget.setCurrentRow(deep_row)
                app.processEvents()

                cd_idx = dlg.squad_context_depth_combo.findData("extended")
                self.assertGreaterEqual(cd_idx, 0)
                dlg.squad_context_depth_combo.setCurrentIndex(cd_idx)
                dlg.squad_overrides_edit.setText("openai=gpt-5.6-sol, gemini=gemini-4-neon")
                dlg.squad_overrides_edit.textEdited.emit(dlg.squad_overrides_edit.text())
                app.processEvents()

                aud_prof = audit_palace_window_geometry(dlg)
                self.assertEqual(aud_prof["clipped_widget_count"], 0, msg=str(aud_prof.get("clipped_widgets")))

                dlg.save_settings()
                app.processEvents()
            finally:
                dlg.deleteLater()

            saved_g = load_graphics_settings(cfg)
            self.assertEqual(saved_g["primary_image_engine"], "chatgpt-image-latest")
            self.assertEqual(saved_g["draft_image_engine"], "gemini-3.1-flash-image")
            self.assertEqual(saved_g["pipeline_mode"], "direct")

            saved_sq = load_ai_squads(cfg)
            self.assertEqual(saved_sq["deep_chat"]["context_depth"], "extended")
            self.assertEqual(
                saved_sq["deep_chat"]["model_overrides"],
                {"openai": "gpt-5.6-sol", "gemini": "gemini-4-neon"},
            )

    def test_audit_fixes_catalog_sync_mcp_cleanup_openrouter_vision_and_cli_paths(self):
        from types import SimpleNamespace
        import catalog_sync
        import cost_service
        import fairybread_mcp
        import local_cli_provider
        from openai_provider import OpenAIProvider

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1. catalog_sync.fetch_openrouter_live_catalog(cache_path=None) must resolve get_appdata_root cleanly
            class _FakeResp:
                def __init__(self, payload: bytes):
                    self._payload = payload
                def __enter__(self):
                    return self
                def __exit__(self, *a):
                    return False
                def read(self, *_a):
                    return self._payload

            with (
                patch.object(catalog_sync, "get_appdata_root", return_value=root),
                patch.object(
                    catalog_sync.urllib_request,
                    "urlopen",
                    return_value=_FakeResp(json.dumps({"data": [{"id": "openai/gpt-5.6-sol"}]}).encode("utf-8")),
                ),
            ):
                models = catalog_sync.fetch_openrouter_live_catalog(cache_path=None)
            self.assertEqual(len(models), 1)
            self.assertEqual(models[0]["id"], "openai/gpt-5.6-sol")
            self.assertTrue((root / "openrouter_models_cache.json").is_file())

            # 2. fairybread_mcp.cleanup_external_mcp_for_dir must cleanly remove Antigravity MCP + SKILL.md
            fake_home = root / "home"
            fake_app = root / "app"
            inst_dir = root / "InstallV93"
            inst_dir.mkdir(parents=True)
            ag_mcp = fake_home / ".gemini" / "config" / "mcp_config.json"
            ag_skill = fake_home / ".gemini" / "config" / "skills" / "fairybread-council" / "SKILL.md"
            ag_mcp.parent.mkdir(parents=True, exist_ok=True)
            ag_skill.parent.mkdir(parents=True, exist_ok=True)
            ag_mcp.write_text(
                json.dumps({
                    "mcpServers": {
                        "fairybread": {"command": "python", "args": [str(inst_dir / "fairybread_mcp.py")]},
                        "keep": {"command": "node", "args": ["keep.js"]},
                    }
                }),
                encoding="utf-8",
            )
            ag_skill.write_text("# skill", encoding="utf-8")
            cleaned = fairybread_mcp.cleanup_external_mcp_for_dir(
                inst_dir, home_dir=fake_home, appdata_dir=fake_app
            )
            self.assertIn(str(ag_mcp), cleaned)
            self.assertIn(str(ag_skill), cleaned)
            self.assertNotIn("fairybread", json.loads(ag_mcp.read_text(encoding="utf-8"))["mcpServers"])
            self.assertIn("keep", json.loads(ag_mcp.read_text(encoding="utf-8"))["mcpServers"])
            self.assertFalse(ag_skill.exists())

            # 3. OpenAIProvider OpenRouter/Chat-Completions sends image_url blocks & retries text-only on rejection
            ref_png = root / "ref.png"
            ref_png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            sent_batches = []

            def _fake_chat_create(**kw):
                sent_batches.append(kw["messages"])
                if len(sent_batches) == 1:
                    raise RuntimeError("This text-only endpoint does not support image_url")
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="Fallback text answer"), finish_reason="stop")],
                    usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5),
                )

            prov = OpenAIProvider(api_key="sk-or-test", model="openai/gpt-5.6-sol", base_url="https://openrouter.ai/api/v1", provider_name="openrouter")
            prov.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=_fake_chat_create)))
            resp = prov.generate("Describe attachment", images=[ref_png])
            self.assertEqual(resp.text, "Fallback text answer")
            self.assertEqual(len(sent_batches), 2)
            self.assertIsInstance(sent_batches[0][-1]["content"], list)
            self.assertEqual(sent_batches[0][-1]["content"][1]["type"], "image_url")
            self.assertIsInstance(sent_batches[1][-1]["content"], str)

            # 4. find_cli_binary detects ~/.local/bin/claude.exe & IMAGE_COST includes flux-1-schnell + mini
            cli_home = root / "cli_home"
            (cli_home / ".local" / "bin").mkdir(parents=True)
            claude_exe = cli_home / ".local" / "bin" / "claude.exe"
            claude_exe.write_bytes(b"exe")
            with patch.object(local_cli_provider.shutil, "which", return_value=None):
                self.assertEqual(local_cli_provider.find_cli_binary("claude", home_dir=cli_home), str(claude_exe))
            self.assertIn("flux-1-schnell", cost_service.IMAGE_COST_PER_RENDER_USD)
            self.assertIn("openai/gpt-5-image-mini", cost_service.IMAGE_COST_PER_RENDER_USD)

    def test_streaming_subpackage_self_patch_and_progressive_image_retry(self):
        import threading
        import palace_ouroboros
        from palace_theme import generate_ai_image_to_png

        # 1. normalize_editable_relpath + EDITABLE_PALACE_FILES support streaming/*.py
        self.assertIn("streaming/health.py", palace_ouroboros.EDITABLE_PALACE_FILES)
        self.assertEqual(
            palace_ouroboros.normalize_editable_relpath(r"C:\Palace_Live\streaming\health.py"),
            "streaming/health.py",
        )
        self.assertEqual(palace_ouroboros.normalize_editable_relpath("../secret.py"), "")

        # 2. Progressive primary image engine retries honor cancel_event and progressive delays
        cancel_ev = threading.Event()
        statuses: list[str] = []
        attempts = {"n": 0}

        class _FakeResp:
            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        sample_png = _make_sample_png_bytes(16, 16, 0xFF3366FF)
        ok_body = {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "image/png", "data": base64.b64encode(sample_png).decode("ascii")}}]}}]}

        def _fake_urlopen(_req, timeout=75):
            attempts["n"] += 1
            if attempts["n"] <= 2:
                raise RuntimeError("HTTP Error 503: Busy")
            return _FakeResp(ok_body)

        with tempfile.TemporaryDirectory() as tmp:
            gen_dir = Path(tmp) / "generated_images"
            gen_dir.mkdir()
            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=SimpleNamespace(get_api_key=lambda n: "k" if n == "gemini" else "")), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_fake_urlopen):
                out = generate_ai_image_to_png(
                    "Progressive retry test art",
                    title="ProgRetry",
                    size="256x256",
                    quality="high",
                    allow_network=True,
                    primary_engine="gemini-3-pro-image",
                    fallback_engines=["gemini-3.1-flash-image"],
                    primary_retry_delays=(0.01, 0.01),
                    cancel_event=cancel_ev,
                    on_status=statuses.append,
                )
            self.assertIsNotNone(out)
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(len(statuses), 2)

    def test_image_framing_bleed_crop_offset_and_vision_qc(self):
        from PySide6.QtGui import QColor, QPainter
        from palace_theme import (
            _build_framing_safe_prompt,
            _compute_crop_bleed_pct,
            _fit_and_save_target_png,
            _should_run_image_framing_qc,
        )

        # 1. Crop bleed & safe-zone prompt construction
        axis, pct = _compute_crop_bleed_pct(1.5, 820.0 / 312.0)
        self.assertEqual(axis, "vertical")
        self.assertGreaterEqual(pct, 20)

        banner_p = _build_framing_safe_prompt(
            'Investor banner reading "FAIRYBREAD AI"',
            820,
            312,
            1.5,
        )
        self.assertIn("FRAMING & SAFE ZONE", banner_p)
        self.assertIn("TOP and BOTTOM edges", banner_p)

        plain_sq = _build_framing_safe_prompt("A calm misty pine forest at dawn", 1024, 1024, 1.0)
        self.assertEqual(plain_sq, "A calm misty pine forest at dawn")

        # 2. _should_run_image_framing_qc gating (high-res banners/text yes; drafts or small plain art no)
        self.assertTrue(_should_run_image_framing_qc("Investor banner with title", 1640, 856, False, {"image_framing_qc": "auto"}))
        self.assertFalse(_should_run_image_framing_qc("Investor banner with title", 1640, 856, True, {"image_framing_qc": "auto"}))
        self.assertFalse(_should_run_image_framing_qc("A red apple", 256, 256, False, {"image_framing_qc": "auto"}))
        self.assertFalse(_should_run_image_framing_qc("Investor banner with title", 1640, 856, False, {"image_framing_qc": "off"}))

        # 3. _fit_and_save_target_png crop_offset_y shifts window cleanly
        tall = QImage(300, 200, QImage.Format.Format_ARGB32)
        tall.fill(QColor(0, 0, 0))
        painter = QPainter(tall)
        painter.fillRect(0, 0, 300, 100, QColor(255, 0, 0))
        painter.fillRect(0, 100, 300, 100, QColor(0, 0, 255))
        painter.end()
        from PySide6.QtCore import QBuffer, QIODevice
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        tall.save(buf, "PNG")
        split_png = bytes(buf.data())

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            top_out = root / "top_crop.png"
            bot_out = root / "bot_crop.png"
            self.assertTrue(_fit_and_save_target_png(split_png, top_out, 300, 100, crop_offset_y=-1.0))
            self.assertTrue(_fit_and_save_target_png(split_png, bot_out, 300, 100, crop_offset_y=1.0))
            top_img = QImage(str(top_out))
            bot_img = QImage(str(bot_out))
            self.assertGreater(top_img.pixelColor(150, 50).red(), 200)
            self.assertGreater(bot_img.pixelColor(150, 50).blue(), 200)

        # 4. Vision QC: (a) $0 crop-shift salvage (+qc-crop) and (b) bounded 1-retry auto-refine (+qc-fixed)
        class _FakeResp:
            def __init__(self, payload: dict):
                self._raw = json.dumps(payload).encode("utf-8")
            def read(self):
                return self._raw
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        wide_sample = _make_sample_png_bytes(1536, 1024, 0xFF224466)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            gen_dir = root / "generated_images"
            gen_dir.mkdir()
            cfg_path = root / "palace_config.json"
            save_graphics_settings({"image_framing_qc": "auto", "image_framing_qc_max_retries": 1}, cfg_path)
            loaded_g = load_graphics_settings(cfg_path)
            self.assertEqual(loaded_g["image_framing_qc"], "auto")
            self.assertEqual(loaded_g["image_framing_qc_max_retries"], 1)

            # Case A: $0 crop-shift salvage without paying for a second image render
            img_calls_a = {"n": 0}
            qc_calls_a = {"n": 0}

            def _urlopen_crop_salvage(req, timeout=75):
                url = req.full_url
                if "/v1/images/generations" in url:
                    img_calls_a["n"] += 1
                    return _FakeResp({"data": [{"b64_json": base64.b64encode(wide_sample).decode("ascii")}]})
                if "generateContent" in url:
                    qc_calls_a["n"] += 1
                    verdict = (
                        {"ok": False, "clipped_edges": ["top"], "text_issue": "Top line clipped", "crop_shift_x": 0.0, "crop_shift_y": -0.8, "fix_directive": "Shift crop up"}
                        if qc_calls_a["n"] == 1
                        else {"ok": True, "clipped_edges": [], "text_issue": "", "crop_shift_x": 0.0, "crop_shift_y": 0.0, "fix_directive": ""}
                    )
                    return _FakeResp({"candidates": [{"content": {"parts": [{"text": json.dumps(verdict)}]}}]})
                raise AssertionError(f"Unexpected URL: {url}")

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=SimpleNamespace(get_api_key=lambda n: "k" if n in {"openai", "gemini"} else "")), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_urlopen_crop_salvage), \
                 patch("palace_config.load_graphics_settings", return_value=loaded_g):
                out_a = generate_ai_image_to_png(
                    'Investor banner with "FAIRYBREAD"',
                    title="InvestorBannerSalvage",
                    size="1640x856",
                    quality="high",
                    allow_network=True,
                    primary_engine="gpt-image-2.6-sunburst",
                )
            self.assertIsNotNone(out_a)
            self.assertEqual(img_calls_a["n"], 1)
            self.assertEqual(qc_calls_a["n"], 2)
            self.assertIn("+qc-crop", get_image_engine_badge(out_a))

            # Case B: Bounded 1-retry auto-refine when crop shift does not resolve clipping
            img_prompts_b: list[str] = []

            def _urlopen_auto_refine(req, timeout=75):
                url = req.full_url
                if "/v1/images/generations" in url:
                    body = json.loads(req.data.decode("utf-8"))
                    img_prompts_b.append(body["prompt"])
                    return _FakeResp({"data": [{"b64_json": base64.b64encode(wide_sample).decode("ascii")}]})
                if "generateContent" in url:
                    return _FakeResp({"candidates": [{"content": {"parts": [{"text": json.dumps({
                        "ok": False,
                        "clipped_edges": ["left", "right"],
                        "text_issue": "Headline touches both sides",
                        "crop_shift_x": 0.0,
                        "crop_shift_y": 0.0,
                        "fix_directive": "Zoom out 20% and reduce headline font size",
                    })}]}}]})
                raise AssertionError(f"Unexpected URL: {url}")

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.CredentialStore", return_value=SimpleNamespace(get_api_key=lambda n: "k" if n in {"openai", "gemini"} else "")), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_urlopen_auto_refine), \
                 patch("palace_config.load_graphics_settings", return_value=loaded_g):
                out_b = generate_ai_image_to_png(
                    'Investor pitch deck cover banner "FAIRYBREAD AI"',
                    title="InvestorBannerRefine",
                    size="1024x1024",
                    quality="high",
                    allow_network=True,
                    primary_engine="gpt-image-2.6-sunburst",
                )
            self.assertIsNotNone(out_b)
            self.assertEqual(len(img_prompts_b), 2)
            self.assertIn("CRITICAL FRAMING CORRECTION", img_prompts_b[1])
            self.assertIn("Zoom out 20%", img_prompts_b[1])
            self.assertIn("+qc-fixed", get_image_engine_badge(out_b))

    def test_voice_avatar_always_on_top_is_optional_and_live_toggleable(self):
        from PySide6.QtCore import Qt
        from voice_service import DEFAULT_VOICE_SETTINGS, load_voice_settings
        from voice_visualizer import VoiceAvatarStageWindow

        app = QApplication.instance() or QApplication([])
        self.assertFalse(DEFAULT_VOICE_SETTINGS["voice_avatar_always_on_top"])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_voice_settings(Path(tmp) / "missing_cfg.json")
            self.assertFalse(cfg["voice_avatar_always_on_top"])

        win = VoiceAvatarStageWindow(None)
        try:
            self.assertFalse(win._always_on_top)
            self.assertTrue(hasattr(win, "top_pin_btn"))
            self.assertFalse(win.top_pin_btn.isChecked())
            self.assertFalse(bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))

            win.resize(600, 440)
            win.move(120, 90)
            win.show()
            geom_before = win.geometry()

            emitted: list[dict] = []
            win.settings_changed.connect(emitted.append)

            win.top_pin_btn.click()
            app.processEvents()
            self.assertTrue(win._always_on_top)
            self.assertTrue(win.top_pin_btn.isChecked())
            self.assertTrue(bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
            self.assertEqual(emitted[-1], {"voice_avatar_always_on_top": True})
            self.assertEqual(win.geometry().size(), geom_before.size())

            # Updating via apply_settings must immediately clear WindowStaysOnTopHint without geometry jump
            win.apply_settings(always_on_top=False)
            app.processEvents()
            self.assertFalse(win._always_on_top)
            self.assertFalse(win.top_pin_btn.isChecked())
            self.assertFalse(bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
            self.assertEqual(win.geometry().size(), geom_before.size())
        finally:
            win.close_programmatically()
            win.deleteLater()

    def test_chat_highlight_copy_and_text_first_paste(self):
        from PySide6.QtCore import QMimeData
        from PySide6.QtGui import QColor
        from palace_gui import ChatBrowser, Composer

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            sample_png = Path(tmp) / "sample_attach.png"
            sample_png.write_bytes(_make_sample_png_bytes(48, 32, 0xFF3388FF))

            # 1. Highlighting a user bubble containing both an attached image and prompt text copies clean plain text
            browser = ChatBrowser()
            try:
                img_url = sample_png.as_uri()
                browser.setHtml(
                    f'<table><tr><td><img src="{img_url}" width="160" /></td></tr>'
                    f'<tr><td>My investor banner prompt<br>Keep text centered</td></tr></table>'
                )
                browser.selectAll()
                md = browser.createMimeDataFromSelection()
                self.assertIsNotNone(md)
                self.assertTrue(md.hasText())
                self.assertFalse(md.hasHtml())
                self.assertNotIn("\ufffc", md.text())
                self.assertEqual(md.text(), "My investor banner prompt\nKeep text centered")
            finally:
                browser.deleteLater()

            # 2. Pasting mixed HTML (containing <img src="file:///...">) + plain text inserts text rather than hijacking as attachment
            comp = Composer()
            try:
                pasted_imgs: list[bytes] = []
                comp.image_pasted.connect(pasted_imgs.append)
                mixed = QMimeData()
                mixed.setText("My investor banner prompt")
                mixed.setHtml(f'<img src="{sample_png.as_uri()}"><p>My investor banner prompt</p>')
                comp.insertFromMimeData(mixed)
                self.assertEqual(comp.toPlainText(), "My investor banner prompt")
                self.assertEqual(pasted_imgs, [])

                # 3. Direct binary image paste (screenshot / Copy Image) still attaches as an image
                qimg = QImage(12, 12, QImage.Format.Format_ARGB32)
                qimg.fill(QColor(255, 80, 140))
                direct_img = QMimeData()
                direct_img.setImageData(qimg)
                comp.insertFromMimeData(direct_img)
                self.assertEqual(len(pasted_imgs), 1)
                self.assertGreater(len(pasted_imgs[0]), 20)
            finally:
                comp.deleteLater()

    def test_media_assets_2ai_router_anti_phantom_and_draft_choice_ui(self):
        from memory_service import MemoryService
        from orchestrator import _classify_turn_visual_intent_ai
        from palace_theme import stamp_verified_media_paths_in_text

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_p = root / "memory.db"
            mem = MemoryService(db_path=db_p)

            png1 = root / "bakery_draft1.png"
            png1.write_bytes(_make_sample_png_bytes(64, 36, 0xFFDDAA44))
            png2 = root / "logo_upload.png"
            png2.write_bytes(_make_sample_png_bytes(32, 32, 0xFF2288EE))

            # 1. Permanent media_assets CRUD + deduplication + manifest
            aid1 = mem.register_media_asset(
                png1,
                origin="generated",
                session_id="sess_test_1",
                title="Sunburnt Crust Header",
                prompt="Warm bakery banner",
                size="1640x856",
                engine="gpt-image-2.6-sunburst",
            )
            aid1_dup = mem.register_media_asset(png1, origin="generated", session_id="sess_test_1")
            self.assertTrue(aid1.startswith("img_"))
            self.assertEqual(aid1, aid1_dup)
            aid2 = mem.register_media_asset(png2, origin="upload", session_id="sess_test_1", title="logo_upload.png")
            self.assertNotEqual(aid1, aid2)
            got1 = mem.get_media_asset(aid1)
            self.assertIsNotNone(got1)
            self.assertEqual(got1["title"], "Sunburnt Crust Header")
            manifest = mem.format_media_assets_manifest(session_id="sess_test_1")
            self.assertIn(aid1, manifest)
            self.assertIn(aid2, manifest)

            # 2. 2-AI fast semantic intent router (agreement, negative guard, disagreement)
            reg = ProviderRegistry()
            reg.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: json.dumps({
                        "mode": "edit_image",
                        "source_asset_ids": [aid1],
                        "draft_preference": "final",
                        "target_size": "1640x856",
                    }),
                ),
            )
            reg.register(
                "openai",
                _StubProvider(
                    "openai",
                    lambda _p: json.dumps({
                        "mode": "edit_image",
                        "source_asset_ids": [aid1],
                        "draft_preference": "final",
                        "target_size": "",
                    }),
                ),
            )
            disp = ProviderDispatcher(reg)
            res_agree = _classify_turn_visual_intent_ai(
                "nah chuck a cheeky kookaburra peeking in from the corner",
                session_context="ASSISTANT: [GENERATE_IMAGE prompt='bakery']",
                media_manifest=manifest,
                dispatcher=disp,
                pool=["gemini", "openai"],
                force_router=True,
            )
            self.assertIsNotNone(res_agree)
            self.assertTrue(res_agree["agreed"])
            self.assertEqual(res_agree["mode"], "edit_image")
            self.assertEqual(res_agree["source_asset_ids"], [aid1])

            # Negative guard skips network calls and forces chat
            res_neg = _classify_turn_visual_intent_ai(
                "hey what colors are in this? dont make a new one just tell me",
                dispatcher=disp,
                pool=["gemini", "openai"],
                force_router=True,
            )
            self.assertEqual(res_neg["mode"], "chat")
            self.assertTrue(res_neg["agreed"])

            # 3. Verified path stamping + blocklist-only anti-phantom protection in orchestrator
            stamped = stamp_verified_media_paths_in_text(
                'Here you go!\n\n[GENERATE_IMAGE prompt="Warm bakery banner" title="Bakery" size="1640x856" quality="high"]',
                [{"tag": '[GENERATE_IMAGE prompt="Warm bakery banner" title="Bakery" size="1640x856" quality="high"]', "prompt": "Warm bakery banner", "status": "rendered", "file_path": str(png1)}],
            )
            self.assertIn(f'path="{png1.as_posix()}"', stamped)

            # Even when user phrasing has zero drawing keywords, a valid synthesized [GENERATE_IMAGE] tag is NOT stripped,
            # and if render fails, an honest failure block is appended instead of bare phantom prose.
            reg2 = ProviderRegistry()
            reg2.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: 'Here is the updated banner!\n\n[GENERATE_IMAGE prompt="Tidy fairy pixie cut" title="Fairy" size="1600x900" quality="high"]',
                ),
            )
            orch = PalaceOrchestrator(mem, ProviderDispatcher(reg2), synthesizer=None)
            with patch("palace_theme.generate_ai_image_to_png", return_value=None), \
                 patch("palace_config.load_graphics_settings", return_value={"pipeline_mode": "single_vision", "prompt_duo": ["gemini"], "prompt_duo_fallback": [], "image_draft_behavior": "ask"}):
                fail_res = orch.run(
                    "I think you can tidy up her hair. Lets impress",
                    provider_names=["gemini"],
                    include_context=False,
                    save_to_context=False,
                )
            self.assertIn("[GENERATE_IMAGE", fail_res.final_answer or "")
            self.assertIn("Image Render Failed", fail_res.final_answer or "")

            # 4. GUI: pre-clear Drafts-vs-Final choice bar + Settings image_draft_behavior
            from palace_gui import ManageAIsDialog, PalaceWindow
            cfg_p = root / "palace_config.json"
            save_graphics_settings({"image_draft_behavior": "ask"}, cfg_p)
            app = QApplication.instance() or QApplication([])
            dlg = ManageAIsDialog(config_path=cfg_p, initial_page="Agent Defaults")
            try:
                self.assertTrue(hasattr(dlg, "ad_draft_behavior_combo"))
                self.assertEqual(dlg.ad_draft_behavior_combo.currentData(), "ask")
            finally:
                dlg.deleteLater()

            from session_store import SessionStore
            win = PalaceWindow(
                store=SessionStore(root / "sessions"),
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True, "deepseek": True},
                config_path=cfg_p,
            )
            try:
                self.assertTrue(hasattr(win, "draft_mode_btn"))
                self.assertTrue(hasattr(win, "_draft_choice_bar"))
                win.composer.setPlainText("whip up a cool bakery header for facebook")
                win.send_message()
                app.processEvents()
                # Must pause safely BEFORE clearing composer and show the 2-button choice bar!
                self.assertFalse(win._draft_choice_bar.isHidden())
                self.assertEqual(win.composer.toPlainText(), "whip up a cool bakery header for facebook")
                self.assertIsNotNone(win._pending_visual_choice)
                win._cancel_pending_draft_choice()
                self.assertTrue(win._draft_choice_bar.isHidden())
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()
                win.deleteLater()

    def test_unified_1ai_router_vision_relay_partitioned_assets_and_slash_guard(self):
        from memory_service import MemoryService
        from orchestrator import (
            _extract_positive_draft_numbers,
            _extract_selected_draft_number,
            _route_turn_with_ai,
        )

        # 1. Slash-command start/end guard (ignore mid-sentence prose mentions of /fullrender)
        c_mid = parse_turn_commands(
            "ARCHITECTURAL REVIEW ONLY — note that the /fullrender override at the bottom conflicts.",
            "default",
        )
        self.assertFalse(c_mid["full_render"])
        c_lead = parse_turn_commands("/fullrender draw a cozy bakery", "default")
        self.assertTrue(c_lead["full_render"])
        self.assertEqual(c_lead["cleaned_question"], "draw a cozy bakery")
        c_trail = parse_turn_commands("draw a cozy bakery /fullrender", "default")
        self.assertTrue(c_trail["full_render"])
        self.assertEqual(c_trail["cleaned_question"], "draw a cozy bakery")
        from orchestrator import classify_drawing_request
        self.assertEqual(
            classify_drawing_request("analyze this UI mockup and recommend CSS improvements; do not draw a new image"),
            "none",
        )

        # 2. Negated draft selection & positive extraction
        self.assertEqual(_extract_positive_draft_numbers("No, not Draft 1 — use Draft 2"), [2])
        self.assertEqual(_extract_selected_draft_number("No, not Draft 1 — use Draft 2"), 2)
        self.assertEqual(_extract_positive_draft_numbers("Mix Draft 1 and Draft 2"), [1, 2])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mem = MemoryService(db_path=root / "memory.db")
            p_d1 = root / "draft1.png"
            p_d2 = root / "draft2.png"
            p_d3 = root / "draft3.png"
            p_up = root / "brand_logo.png"
            for pp, col in ((p_d1, 0xFFAA4422), (p_d2, 0xFF44AA22), (p_d3, 0xFF2244AA), (p_up, 0xFFEEAA11)):
                pp.write_bytes(_make_sample_png_bytes(48, 32, col))

            id_d1 = mem.register_media_asset(
                p_d1,
                origin="generated",
                session_id="sess_bakery",
                title="Draft 1 - Rustic Spread",
                prompt="Bakery display with sourdough loaves",
                batch_id="batch_1",
            )
            id_d2 = mem.register_media_asset(
                p_d2,
                origin="generated",
                session_id="sess_bakery",
                title="Draft 2 - Timber Counter",
                prompt="Chalkboard sign reads 'Sunburnt Crust' on honey timber counter",
                batch_id="batch_1",
            )
            id_d3 = mem.register_media_asset(
                p_d3,
                origin="generated",
                session_id="sess_bakery",
                title="Draft 3 - Coastal Sourdough",
                prompt="Ocean cliff bakery view",
                batch_id="batch_1",
            )
            id_pin = mem.register_media_asset(
                p_up,
                origin="upload",
                session_id="sess_brand",
                title="Fairybread Mascot",
                prompt="Iconic winged fairy mascot 'FAIRYBREAD AI'",
                is_pinned=True,
            )

            # 3. Partitioned manifest: investor session has ZERO bakery bleed unless explicitly searched
            d2_row = mem.get_media_asset(id_d2)
            self.assertIn("Sunburnt Crust", d2_row["extracted_text"])
            self.assertEqual(d2_row["draft_index"], 2)
            self.assertEqual(mem.list_recent_media_assets(session_id="sess_investor", limit=8), [])
            inv_manifest = mem.format_media_assets_manifest(session_id="sess_investor", limit=8)
            self.assertNotIn("Sunburnt Crust", inv_manifest)
            self.assertIn(id_pin, inv_manifest)
            self.assertIn("[PINNED BRAND / FAVORITE ASSETS]", inv_manifest)

            past_hits = mem.search_past_media_assets("Sunburnt Crust chalkboard", exclude_session_id="sess_investor", limit=4)
            self.assertTrue(any(h["asset_id"] == id_d2 for h in past_hits))
            inv_past_manifest = mem.format_media_assets_manifest(
                session_id="sess_investor",
                past_query="Sunburnt Crust chalkboard",
                include_past_matches=True,
            )
            self.assertIn("[MATCHED PAST PALACE ASSETS (OTHER CHATS)]", inv_past_manifest)
            self.assertIn(id_d2, inv_past_manifest)

            # 4. 1-AI router: single call on success, sequential failover, confidence step-up
            calls_1: list[str] = []
            reg_r = ProviderRegistry()
            reg_r.register(
                "cerebras",
                _StubProvider(
                    "cerebras",
                    lambda _p: (calls_1.append("cerebras") or json.dumps({
                        "task_type": "quick_qa",
                        "execution_tier": "single_fast",
                        "rounds": 1,
                        "confidence": 0.92,
                    })),
                ),
            )
            reg_r.register(
                "groq",
                _StubProvider("groq", lambda _p: (calls_1.append("groq") or "{}")),
            )
            r_ok = _route_turn_with_ai(
                "what time is it in Adelaide?",
                dispatcher=ProviderDispatcher(reg_r),
                pool=["cerebras", "groq"],
                force_router=True,
            )
            self.assertEqual(calls_1, ["cerebras"])  # Only 1 AI called!
            self.assertEqual(r_ok["execution_tier"], "single_fast")
            self.assertTrue(r_ok["agreed"])

            # Failover + low confidence step-up
            class _BoomProvider(AIProvider):
                name = "cerebras"
                def generate(self, prompt: str) -> ProviderResponse:
                    raise RuntimeError("429")

            calls_2: list[str] = []
            reg_f = ProviderRegistry()
            reg_f.register("cerebras", _BoomProvider())
            reg_f.register(
                "groq",
                _StubProvider(
                    "groq",
                    lambda _p: (calls_2.append("groq") or json.dumps({
                        "task_type": "quick_qa",
                        "execution_tier": "single_fast",
                        "rounds": 1,
                        "confidence": 0.45,
                    })),
                ),
            )
            r_failover = _route_turn_with_ai(
                "ambiguous tricky question",
                dispatcher=ProviderDispatcher(reg_f),
                pool=["cerebras", "groq"],
                force_router=True,
            )
            self.assertEqual(calls_2, ["groq"])
            self.assertEqual(r_failover["execution_tier"], "specialist_squad")
            self.assertTrue(r_failover["stepped_up"])

            # 5. Vision-Aware Smart Routing: vision_duo drops blind models; vision_relay_squad feeds transcript to specialists
            seen_provs_duo: list[str] = []
            reg_vis = ProviderRegistry()
            for pn in ("gemini", "openai", "deepseek", "cerebras", "ollama"):
                reg_vis.register(
                    pn,
                    _StubProvider(
                        pn,
                        lambda _p, name=pn: (seen_provs_duo.append(name) or f"Visual check from {name}: indigo & gold."),
                    ),
                )
            from attachment_service import compose_question, extract_attachment
            up_dir = root / "uploads"
            up_dir.mkdir()
            with patch("attachment_service.get_uploaded_files_dir", return_value=up_dir):
                att_up = extract_attachment(str(p_up))
                q_duo = compose_question("What colors are mostly in this thing? dont make a new one", [att_up], allow_unlimited=True)
                q_relay = compose_question("Fix the bug in this screenshot, dont draw anything", [att_up], allow_unlimited=True)
                with patch(
                    "orchestrator._route_turn_with_ai",
                    return_value={
                        "task_type": "vision_inspect",
                        "mode": "chat",
                        "execution_tier": "vision_duo",
                        "rounds": 1,
                        "needs_vision": True,
                        "needs_past_assets": False,
                        "is_tangent": False,
                        "source_asset_ids": [],
                        "draft_pick": None,
                        "draft_preference": "ask",
                        "target_size": "",
                        "confidence": 1.0,
                        "agreed": True,
                        "router_provider": "",
                    },
                ):
                    orch_duo = PalaceOrchestrator(mem, ProviderDispatcher(reg_vis), synthesizer=None)
                    res_duo = orch_duo.run(
                        q_duo,
                        provider_names=["gemini", "openai", "deepseek", "cerebras", "ollama"],
                        include_context=False,
                        save_to_context=False,
                        max_rounds=2,
                    )
                self.assertEqual(set(res_duo.provider_results.keys()), {"gemini", "openai"})
                self.assertEqual(res_duo.peer_rounds, [])
                self.assertNotIn("ollama", seen_provs_duo)
                self.assertNotIn("deepseek", seen_provs_duo)

                # Vision-Caption Relay Squad test
                relay_calls: list[tuple[str, bool, str]] = []
                reg_relay = ProviderRegistry()
                for pn in ("gemini", "openai", "deepseek", "qwen", "ollama"):
                    def _mk_relay(name=pn):
                        class _RelayProv(AIProvider):
                            def generate(self, prompt: str, **kw) -> ProviderResponse:
                                has_imgs = bool(kw.get("images"))
                                relay_calls.append((name, has_imgs, prompt[:120]))
                                if "Extract EVERY detail visible in the attached image" in prompt:
                                    return ProviderResponse(text="VISIBLE ERROR: TypeError at line 42", model="m", provider=name)
                                return ProviderResponse(text=f"Specialist {name} fix for TypeError line 42", model="m", provider=name)
                        return _RelayProv()
                    reg_relay.register(pn, _mk_relay())

                with patch(
                    "orchestrator._route_turn_with_ai",
                    return_value={
                        "task_type": "vision_specialist",
                        "mode": "chat",
                        "execution_tier": "vision_relay_squad",
                        "rounds": 1,
                        "needs_vision": True,
                        "needs_past_assets": False,
                        "is_tangent": False,
                        "source_asset_ids": [],
                        "draft_pick": None,
                        "draft_preference": "ask",
                        "target_size": "",
                        "confidence": 0.95,
                        "agreed": True,
                        "router_provider": "gemini",
                    },
                ):
                    orch_relay = PalaceOrchestrator(mem, ProviderDispatcher(reg_relay), synthesizer=None)
                    res_relay = orch_relay.run(
                        q_relay,
                        provider_names=["gemini", "openai", "deepseek", "qwen", "ollama"],
                        include_context=False,
                        save_to_context=False,
                        max_rounds=1,
                    )
                self.assertIn("VISION TRANSCRIPT", res_relay.prompt)
                self.assertIn("TypeError at line 42", res_relay.prompt)
                self.assertIn("deepseek", res_relay.provider_results)
                self.assertNotIn("ollama", res_relay.provider_results)
                # DeepSeek must NEVER receive raw images!
                ds_calls = [c for c in relay_calls if c[0] == "deepseek"]
                self.assertTrue(ds_calls and all(not c[1] for c in ds_calls))

            # 6. Exact per-tag parent_asset_ids lineage:
            #    - Router guessed Draft 3, optimizer explicitly chose Draft 2 -> binds Draft 2!
            #    - Fresh new_image does NOT inherit Draft 3 from prior chat!
            #    - Multi-parent Mix Draft 1 + Draft 2 stores both parents!
            class _BakeryCtx:
                session_id = "sess_bakery"
                def load_recent(self, max_chars: int = 12000):
                    return (
                        "USER: whip up 3 bakery drafts\n\n"
                        f'ASSISTANT: [GENERATE_IMAGE prompt="Rustic" title="Draft 1" size="640x360" quality="low" path="{p_d1.as_posix()}"]\n'
                        f'[GENERATE_IMAGE prompt="Chalkboard Sunburnt Crust" title="Draft 2" size="640x360" quality="low" path="{p_d2.as_posix()}"]\n'
                        f'[GENERATE_IMAGE prompt="Coastal" title="Draft 3" size="640x360" quality="low" path="{p_d3.as_posix()}"]'
                    )
                def append_exchange(self, *args, **kwargs):
                    return ("q", "a")

            captured_refs: list[list[Path]] = []
            def _fake_gen(prompt: str, **kw) -> Path:
                captured_refs.append(list(kw.get("reference_image_paths") or []))
                out = root / f"gen_{len(captured_refs)}.png"
                out.write_bytes(_make_sample_png_bytes(64, 36, 0xFF339944))
                return out

            reg_g = ProviderRegistry()
            reg_g.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: 'Keeping Draft 2 timber counter from Draft 2:\n[GENERATE_IMAGE prompt="Updated counter" title="Updated Master" size="1920x1080" quality="high"]',
                ),
            )
            orch_g = PalaceOrchestrator(mem, ProviderDispatcher(reg_g), synthesizer=None, context_service=_BakeryCtx())
            with patch(
                "orchestrator._route_turn_with_ai",
                return_value={
                    "task_type": "edit_image",
                    "mode": "edit_image",
                    "execution_tier": "single_fast",
                    "rounds": 1,
                    "needs_vision": False,
                    "needs_past_assets": False,
                    "is_tangent": False,
                    "source_asset_ids": [id_d3],
                    "draft_pick": None,
                    "draft_preference": "final",
                    "target_size": "",
                    "confidence": 0.9,
                    "agreed": True,
                    "router_provider": "gemini",
                },
            ), patch("palace_theme.generate_ai_image_to_png", side_effect=_fake_gen), patch(
                "palace_config.load_graphics_settings",
                return_value={"pipeline_mode": "single_vision", "prompt_duo": ["gemini"], "prompt_duo_fallback": []},
            ):
                orch_g.run(
                    "nah spice up the wording a bit",
                    provider_names=["gemini"],
                    include_context=True,
                    save_to_context=False,
                )
            gen1_rec = mem.list_recent_media_assets(session_id="sess_bakery", limit=1)[0]
            self.assertEqual(gen1_rec["parent_asset_id"], id_d2)
            self.assertEqual(Path(captured_refs[0][0]).resolve(), p_d2.resolve())

            # Multi-parent Mix Draft 1 and Draft 2
            reg_mix = ProviderRegistry()
            reg_mix.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: f'[GENERATE_IMAGE prompt="Blended" title="Blended Master" size="1024x1024" quality="high" ref="{id_d1},{id_d2},img_99999999"]',
                ),
            )
            orch_mix = PalaceOrchestrator(mem, ProviderDispatcher(reg_mix), synthesizer=None, context_service=_BakeryCtx())
            with patch("orchestrator._route_turn_with_ai", return_value=None), patch(
                "palace_theme.generate_ai_image_to_png", side_effect=_fake_gen
            ), patch(
                "palace_config.load_graphics_settings",
                return_value={"pipeline_mode": "single_vision", "prompt_duo": ["gemini"], "prompt_duo_fallback": []},
            ):
                orch_mix.run(
                    "Mix Draft 1 and Draft 2 together",
                    provider_names=["gemini"],
                    include_context=True,
                    save_to_context=False,
                )
            mix_rec = mem.list_recent_media_assets(session_id="sess_bakery", limit=1)[0]
            self.assertEqual(mix_rec["parent_asset_ids"], [id_d1, id_d2])

            # Fresh new_image ("draw me a cat on a surfboard") must NOT inherit prior bakery asset!
            reg_cat = ProviderRegistry()
            reg_cat.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda _p: '[GENERATE_IMAGE prompt="Cat surfing a wave" title="Surfing Cat" size="1024x1024" quality="high"]',
                ),
            )
            orch_cat = PalaceOrchestrator(mem, ProviderDispatcher(reg_cat), synthesizer=None, context_service=_BakeryCtx())
            with patch(
                "orchestrator._route_turn_with_ai",
                return_value={
                    "task_type": "new_image",
                    "mode": "new_image",
                    "execution_tier": "single_fast",
                    "rounds": 1,
                    "needs_vision": False,
                    "needs_past_assets": False,
                    "is_tangent": True,
                    "source_asset_ids": [],
                    "draft_pick": None,
                    "draft_preference": "final",
                    "target_size": "",
                    "confidence": 0.95,
                    "agreed": True,
                    "router_provider": "gemini",
                },
            ), patch("palace_theme.generate_ai_image_to_png", side_effect=_fake_gen), patch(
                "palace_config.load_graphics_settings",
                return_value={"pipeline_mode": "single_vision", "prompt_duo": ["gemini"], "prompt_duo_fallback": []},
            ):
                orch_cat.run(
                    "draw me a cat on a surfboard",
                    provider_names=["gemini"],
                    include_context=True,
                    save_to_context=False,
                )
            cat_rec = mem.list_recent_media_assets(session_id="sess_bakery", limit=1)[0]
            self.assertEqual(cat_rec["parent_asset_id"], "")
            self.assertEqual(cat_rec["parent_asset_ids"], [])
            self.assertEqual(captured_refs[-1], [])


class ForensicBugFixesAToETests(unittest.TestCase):
    def test_fix_a_send_button_click_does_not_pass_false_as_queue_entry(self):
        from PySide6.QtWidgets import QApplication
        from palace_gui import PalaceWindow
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_p = root / "palace_config.json"
            win = PalaceWindow(
                store=SessionStore(root / "sessions"),
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True},
                config_path=cfg_p,
            )
            try:
                submitted: list[tuple[str, bool]] = []
                # Intercept _launch_session_turn so we verify send_message() reached dispatch without network calls
                def _capture_turn(*, question='', **_kw):
                    submitted.append((question, True))

                win._launch_session_turn = _capture_turn
                win.composer.setPlainText("/fullrender Draft 3 high-res")
                win.send_button.click()
                app.processEvents()
                self.assertEqual(submitted, [("/fullrender Draft 3 high-res", True)])
                self.assertNotIn(
                    "Enter a question or instructions for the attached files.",
                    win.status_label.text(),
                )
                # Direct bool arg (Qt clicked(bool)) must also treat composer text as prompt
                win.composer.setPlainText("second send via explicit bool")
                win.send_message(False)
                self.assertEqual(submitted[-1], ("second send via explicit bool", True))
                # Sibling idle step handler ignores bool gracefully
                win.worker = object()
                win.run_idle_exchange_step(False)
                win.worker = None
            finally:
                win.worker = None
                win._force_quit = True
                win.close()

    def test_fix_b_approval_gate_respected_even_with_slash_autopatch(self):
        from search_service import has_explicit_approval_gate, is_explicit_advisory_only

        q89 = (
            "/autopatch Independence check. Monday No.1. Your task is to look at the Fairybread source code "
            "and see if you can optimize anything, locate and fix any bugs, and then present them to me before patching. "
            'Once I say "proceed" you will patch Fairybread then hot restart.'
        )
        self.assertTrue(has_explicit_approval_gate(q89))
        self.assertTrue(is_explicit_advisory_only(q89))
        parsed = parse_turn_commands(q89)
        self.assertTrue(parsed["approval_gated"])
        self.assertFalse(parsed["autopatch"])
        self.assertTrue(parsed["include_code"])
        self.assertFalse(parsed["auto_approved"])

        reg = ProviderRegistry()
        calls: list[str] = []
        reg.register("deepseek", _StubProvider("deepseek", lambda p: (calls.append(p), "Findings only.\n⏸ [PAUSED — WAITING FOR USER INPUT: say \"proceed\"]")[1]))
        reg.register("gemini", _StubProvider("gemini", lambda p: (calls.append(p), "Confirmed read-only.\n⏸ [PAUSED — WAITING FOR USER INPUT: say \"proceed\"]")[1]))
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None)
        with patch("orchestrator._route_turn_with_ai", return_value=None), patch(
            "idle_service.execute_live_autopatches_in_text",
            side_effect=AssertionError("Must NOT apply patches when user asked to review before patching!"),
        ):
            res = orch.run(q89, include_memory=False, include_context=False, search_depth="none", max_rounds=1)
        self.assertEqual(res.applied_autopatch_files, [])
        self.assertTrue(any("APPROVAL GATE ACTIVE" in c for c in calls))

    def test_fix_c_watchdog_stop_does_not_exclude_parent_and_lkg_preserves_pre_patch(self):
        import idle_service
        import palace_ouroboros
        import palace_watchdog

        captured_ps: list[list[str]] = []
        with patch.object(
            palace_watchdog.subprocess,
            "run",
            side_effect=lambda cmd, **_kw: (captured_ps.append(cmd), SimpleNamespace(returncode=0))[1],
        ):
            palace_watchdog._stop_existing_palace_gui()
        self.assertTrue(captured_ps)
        ps_text = captured_ps[0][-1]
        self.assertIn("Name LIKE 'python%'", ps_text)
        self.assertIn(str(os.getpid()), ps_text)
        self.assertNotIn("$ex2", ps_text)

        # Verify perform_hot_reboot skips overwriting last_known_good when fresh _lkg_pre_patch.json exists
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sandbox = root / "sandbox"
            staging = sandbox / "staging"
            live = root / "live"
            repo = root / "repo"
            for d in (sandbox / "last_known_good", staging, live, repo):
                d.mkdir(parents=True, exist_ok=True)
            (staging / "palace_gui.py").write_text("print('new')\n", encoding="utf-8")
            (live / "palace_gui.py").write_text("print('new')\n", encoding="utf-8")
            (sandbox / "last_known_good" / "palace_gui.py").write_text("print('clean_pre_patch')\n", encoding="utf-8")
            marker = sandbox / "last_known_good" / "_lkg_pre_patch.json"
            marker.write_text(json.dumps({"ts": time.time(), "author": "test"}), encoding="utf-8")
            handoff_path = sandbox / "reboot_handoff.json"
            hb_path = sandbox / "palace_ready_heartbeat.json"

            with patch.object(palace_ouroboros, "SANDBOX_ROOT", sandbox), \
                 patch.object(palace_ouroboros, "STAGING_DIR", staging), \
                 patch.object(palace_ouroboros, "LIVE_DIR", live), \
                 patch.object(palace_ouroboros, "SOURCE_REPO_DIR", repo), \
                 patch.object(palace_ouroboros, "LAST_KNOWN_GOOD_DIR", sandbox / "last_known_good"), \
                 patch.object(palace_ouroboros, "HANDOFF_PATH", handoff_path), \
                 patch.object(palace_ouroboros, "READY_HEARTBEAT_PATH", hb_path), \
                 patch.object(palace_watchdog, "SANDBOX_ROOT", sandbox), \
                 patch.object(palace_watchdog, "STAGING_DIR", staging), \
                 patch.object(palace_watchdog, "LIVE_DIR", live), \
                 patch.object(palace_watchdog, "SOURCE_REPO_DIR", repo), \
                 patch.object(palace_watchdog, "HANDOFF_PATH", handoff_path), \
                 patch.object(palace_watchdog, "READY_HEARTBEAT_PATH", hb_path), \
                 patch.object(palace_watchdog, "WATCHDOG_LOG_PATH", sandbox / "wd.log"), \
                 patch.object(palace_watchdog, "validate_staged_palace", return_value={"passed": True, "py_compile": "pass", "unittest_passed": True}), \
                 patch.object(palace_watchdog, "ensure_golden_baseline_edition"), \
                 patch.object(palace_watchdog, "create_code_edition_snapshot"), \
                 patch.object(palace_watchdog, "_stop_existing_palace_gui"):
                with patch.object(palace_watchdog, "backup_live_to_last_known_good", side_effect=AssertionError("Must preserve pre-patch LKG!")):
                    def _fake_launch():
                        hb_path.write_text(json.dumps({"pid": 88888, "status": "READY", "timestamp": time.time() + 1.0}), encoding="utf-8")
                    with patch.object(palace_watchdog, "_launch_palace_on_interactive_desktop", side_effect=_fake_launch):
                        ok_r, msg_r = palace_watchdog.perform_hot_reboot(diff_summary="test", skip_tests=True)
                self.assertTrue(ok_r, msg_r)
                self.assertFalse(marker.exists())

    def test_fix_d_natural_patch_approval_and_reality_check_guard(self):
        from orchestrator import _last_assistant_has_patch_proposal
        from search_service import is_natural_patch_approval

        q119 = (
            "Yes this makes a lot of sense and is the correct flow for graphic arts and photoshop. "
            "Work on a low res to achieve the right look, then when its accepted, replay on the larger file. "
            "Proceed with this update and let me know if there are any problems applying. "
            "If you encounter any problems applying the patch, analyse what went wrong and give me solutions for approval."
        )
        self.assertTrue(is_natural_patch_approval(q119))
        self.assertFalse(is_natural_patch_approval("Do not proceed with this update yet."))

        prior_118 = "Nothing has been patched. This is just the direction I'd take. Want me to scope it into a proper staged plan and hold off until you say go?"
        ctx_118 = f"USER:\nThoughts?\n\nASSISTANT:\n{prior_118}"
        self.assertTrue(_last_assistant_has_patch_proposal(ctx_118))

        class _Ctx118:
            def load_recent(self, max_chars=12000):
                return ctx_118
            def append_exchange(self, *_a, **_kw):
                pass

        seen_prompts: list[str] = []
        reg = ProviderRegistry()
        reg.register(
            "gemini",
            _StubProvider(
                "gemini",
                lambda p: (seen_prompts.append(p), "What’s in now\nThe working-artist flow is now in place across the two areas I could patch cleanly.")[1],
            ),
        )
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None, context_service=_Ctx118())
        with patch("orchestrator._route_turn_with_ai", return_value=None):
            res = orch.run(q119, provider_names=["gemini"], include_memory=False, include_context=True, save_to_context=False, max_rounds=1)
        self.assertTrue(any("[OPERATOR CONFIRMATION RECEIVED — EXECUTE AUTOPATCH NOW]" in p for p in seen_prompts))
        self.assertEqual(res.applied_autopatch_files, [])
        self.assertIn("Reality Check:", res.final_answer or "")

    def test_fix_e_tightened_local_recall_avoids_correction_hijack(self):
        from memory_service import MemoryService

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ms = MemoryService(db_path=root / "mem.db")
            ms.index.upsert(
                "Antigravity Foreman Test",
                "Brett and Max wait for approval instruction when testing council.",
            )
            ms.index.upsert("Home Router Gateway Address", "Home router gateway LAN IP address is 10.0.0.1")

            self.assertEqual(
                ms.find_high_confidence_local_recall("you did not wait for my approval. The instruction was to wait for my approval"),
                [],
            )
            self.assertTrue(ms.find_high_confidence_local_recall("What is my home router gateway address?"))


class AttachmentAndProfilesFixesFToGTests(unittest.TestCase):
    def test_fix_f1_unlimited_image_and_512mb_pdf_limits_plus_vision_autofit(self):
        import struct
        import zlib
        import attachment_service

        self.assertEqual(attachment_service.MAX_PDF_BYTES, 512 * 1024 * 1024)
        self.assertEqual(attachment_service.MAX_TEXT_CHARS, 120_000)

        def _png_chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Build a real >9 MB valid PNG using pure Python stdlib (no Pillow dependency)
            large_png = root / "huge_master.png"
            w_px, h_px = 1850, 1850
            stride = 1 + w_px * 3
            raw_rows = bytearray(os.urandom(stride * h_px))
            for y in range(h_px):
                raw_rows[y * stride] = 0
            comp = zlib.compress(bytes(raw_rows), level=1)
            ihdr = struct.pack("!IIBBBBB", w_px, h_px, 8, 2, 0, 0, 0)
            large_png.write_bytes(
                b"\x89PNG\r\n\x1a\n"
                + _png_chunk(b"IHDR", ihdr)
                + _png_chunk(b"IDAT", comp)
                + _png_chunk(b"IEND", b"")
            )
            self.assertGreater(large_png.stat().st_size, 8 * 1024 * 1024)

            up_dir = root / "uploads"
            up_dir.mkdir()
            with patch("attachment_service.get_uploaded_files_dir", return_value=up_dir):
                att = attachment_service.extract_attachment(large_png)
            self.assertEqual(att.kind, "image")
            self.assertEqual(att.image_base64, "")
            self.assertTrue(att.sha256)
            self.assertTrue(att.stored_path and att.stored_path.exists())

            # Transport helper fits oversized >2MB limit cleanly via QImage/Pillow fallback
            fitted, f_mime = attachment_service.prepare_image_bytes_for_vision_api(
                large_png,
                max_bytes=2 * 1024 * 1024,
                max_dim=1024,
            )
            self.assertEqual(f_mime, "image/jpeg")
            self.assertLessEqual(len(fitted), 2 * 1024 * 1024)

    def test_fix_f2_empty_prompt_with_attachment_examines_and_asks(self):
        from PySide6.QtWidgets import QApplication
        from attachment_service import Attachment
        from palace_gui import PalaceWindow
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_p = root / "palace_config.json"
            img_p = root / "pic.png"
            img_p.write_bytes(b"\x89PNG\r\n\x1a\n" + (10).to_bytes(4, "big") + (10).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00")
            win = PalaceWindow(
                store=SessionStore(root / "sessions"),
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"gemini": True},
                config_path=cfg_p,
            )
            try:
                submitted: list[str] = []
                win._launch_session_turn = lambda *, question="", **_kw: submitted.append(question)
                win.attachments = [
                    Attachment(path=img_p, text="[Attached Image: pic.png]", kind="image", mime_type="image/png", stored_path=img_p)
                ]
                win.composer.setPlainText("")
                win.send_button.click()
                app.processEvents()
                self.assertEqual(len(submitted), 1)
                self.assertIn("Examine the attached image", submitted[0])
                self.assertIn("ask what I would like to do with it", submitted[0])
                self.assertEqual(win.attachments, [])
            finally:
                win.worker = None
                win._force_quit = True
                win.close()

    def test_fix_f3_read_once_context_and_one_time_ocr_marker_recall(self):
        from context_service import ContextService
        from memory_service import MemoryService
        from palace_theme import format_markdown_and_drawings

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ctx_path = root / "session.jsonl"
            cs = ContextService(ctx_path, session_id="s_readonce")
            ms = MemoryService(db_path=root / "mem.db")
            img_p = root / "receipt.png"
            img_p.write_bytes(b"\x89PNG\r\n\x1a\n" + (20).to_bytes(4, "big") + (20).to_bytes(4, "big") + b"\x08\x02\x00\x00\x00")

            aid = ms.register_media_asset(
                img_p,
                origin="upload",
                session_id="s_readonce",
                title="receipt.png",
                extracted_text="INVOICE #9942 Total: $420.50 Paid in full. " + ("detail " * 80),
            )
            self.assertTrue(aid)
            # Full extracted_text > 240 chars is preserved and retrievable by SHA-256
            rec_by_id = ms.get_media_asset(aid)
            self.assertGreater(len(rec_by_id["extracted_text"]), 300)
            rec_by_sha = ms.find_media_asset_by_sha256(rec_by_id["sha256"])
            self.assertEqual(rec_by_sha["asset_id"], aid)

            big_dump = (
                'Examine receipt\n\nATTACHED FILE EXCERPTS (user-provided reference material):\n\n'
                f'[ATTACHED_FILE_META kind="image" name="receipt.png" stored="{img_p.name}" sha256="{rec_by_id["sha256"][:16]}" ocr_asset_id="{aid}"]\n'
                f'[MEMORY_PALACE_OCR asset_id="{aid}" sha256="{rec_by_id["sha256"][:16]}" file="receipt.png"]\n'
                'File: receipt.png\n' + ("VERY_LONG_DUMP_LINE\n" * 60)
            )
            cs.append_exchange(big_dump, "It shows Invoice #9942 for $420.50.")

            recent = cs.load_recent(max_chars=12000)
            self.assertNotIn("VERY_LONG_DUMP_LINE", recent)
            self.assertIn("Previously attached & read once: receipt.png", recent)
            self.assertIn("MEMORY_PALACE_OCR", recent)

            # Rendered HTML hides internal MEMORY_PALACE_OCR marker
            html_out = format_markdown_and_drawings(f'Hello\n[MEMORY_PALACE_OCR asset_id="{aid}" sha256="abc" file="receipt.png"]\nWorld')
            self.assertNotIn("MEMORY_PALACE_OCR", html_out)

            # Follow-up ordinary text turn in orchestrator must NOT re-attach pixels and must inject stored OCR readout
            seen_calls: list[tuple[str, Any]] = []
            reg = ProviderRegistry()
            reg.register(
                "gemini",
                _StubProvider(
                    "gemini",
                    lambda p, **kw: (seen_calls.append((p, kw.get("images"))), "Invoice #9942 was $420.50.")[1],
                ),
            )
            # Wrap _StubProvider to capture images kwarg if passed
            class _CapProv(AIProvider):
                def generate(self, prompt: str, **kw) -> ProviderResponse:
                    seen_calls.append((prompt, kw.get("images")))
                    return ProviderResponse(text="Invoice #9942 was $420.50.", provider="gemini")
            reg2 = ProviderRegistry()
            reg2.register("gemini", _CapProv())
            orch = PalaceOrchestrator(ms, ProviderDispatcher(reg2), synthesizer=None, context_service=cs)
            with patch("orchestrator._route_turn_with_ai", return_value=None):
                res = orch.run(
                    "What was the invoice total again?",
                    provider_names=["gemini"],
                    include_memory=True,
                    include_context=True,
                    save_to_context=False,
                    search_depth="none",
                    max_rounds=1,
                )
            self.assertTrue(seen_calls)
            self.assertFalse(seen_calls[0][1])  # No images re-uploaded on ordinary text follow-up!
            self.assertIn("INVOICE #9942 Total: $420.50", res.prompt)

    def test_fix_g_profiles_configured_only_checkboxes_and_pinned_left_list(self):
        from PySide6.QtWidgets import QApplication, QScrollArea
        from palace_gui import ManageAIsDialog

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            cfg.write_text(
                json.dumps(
                    {
                        "providers": {
                            "gemini": {"enabled": True, "model": "gemini-3.8-flash"},
                            "deepseek": {"enabled": True, "model": "deepseek-flash"},
                            "openrouter": {"enabled": False, "model": ""},
                        }
                    }
                ),
                encoding="utf-8",
            )
            dlg = ManageAIsDialog(config_path=cfg, initial_page="Multi-AI Squads")
            try:
                dlg.resize(1000, 700)
                dlg.show()
                app.processEvents()
                self.assertEqual(set(dlg.squad_provider_checks.keys()), {"gemini", "deepseek"})
                self.assertNotIn("openrouter", dlg.squad_provider_checks)
                self.assertNotIn("anthropic", dlg.squad_provider_checks)
                prof_idx = dlg.SETTINGS_PAGES.index("Profiles")
                prof_pg = dlg.pages.widget(prof_idx)
                self.assertEqual(prof_pg.objectName(), "")
                right_scroll = prof_pg.findChild(QScrollArea, "profileRightScroll")
                self.assertIsNotNone(right_scroll)
                # Ensure squad_list_widget is NOT inside the right scroll area (stays pinned)
                self.assertIsNone(right_scroll.findChild(type(dlg.squad_list_widget)))
            finally:
                dlg.deleteLater()


class ConsensusAntiHallucinationAndScan1FixesTests(unittest.TestCase):
    def test_experimental_mode_blocks_single_ai_and_self_approval_requires_two_distinct_ais(self):
        from idle_service import IdleMailboxStore, IdleMemoryStore, IdleSessionManager
        import palace_config
        import palace_ouroboros
        import subprocess

        patch_msg = (
            '[IDLE_PATCH file="memory_service.py" summary="Safe tweak"]\n'
            '<<<TARGET\nreturn x\n===REPLACE\nreturn x or ""\n>>>\n'
            '[/IDLE_PATCH]'
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            cfg_p = root / "palace_config.json"
            palace_config.save_idle_settings(
                {"allow_live_self_modify": True, "share_source_code": True, "idle_submode": "self_improve"},
                config_path=cfg_p,
            )
            mgr = IdleSessionManager(
                idle_memory=IdleMemoryStore(root / "idle_mem.md"),
                mailbox=IdleMailboxStore(root / "mailbox.json"),
                config_path=cfg_p,
            )
            mgr.is_idle_mode = True
            mgr.status = "Active"

            # 1) Unsupervised 1-AI provider is blocked outright
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "stage_palace_replace") as mock_stage:
                msgs1 = mgr.run_exchange_round({"gemini": lambda _p: patch_msg})
            mock_stage.assert_not_called()
            self.assertEqual(mgr.pending_patches, {})
            self.assertIn("Unsupervised 1-AI Patch Blocked", "\n".join(m["content"] for m in msgs1))

            # 2) Propose in 2-AI session -> queued, NOT staged yet; self-approval rejected
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "stage_palace_replace") as mock_stage:
                msgs2 = mgr.run_exchange_round({
                    "gemini": lambda _p: patch_msg,
                    "openai": lambda _p: "[PASS]",
                })
            mock_stage.assert_not_called()
            self.assertEqual(len(mgr.pending_patches), 1)
            pid = next(iter(mgr.pending_patches))
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "stage_palace_replace") as mock_stage:
                msgs_self = mgr.run_exchange_round({
                    "gemini": lambda _p: f'[PATCH_APPROVE id="{pid}"]',
                    "openai": lambda _p: "[PASS]",
                })
            mock_stage.assert_not_called()
            self.assertIn(pid, mgr.pending_patches)
            self.assertIn("Self-Approval Blocked", "\n".join(m["content"] for m in msgs_self))

            # 3) Distinct 2nd AI can reject cleanly
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "stage_palace_replace") as mock_stage:
                msgs_rej = mgr.run_exchange_round({
                    "gemini": lambda _p: "[PASS]",
                    "openai": lambda _p: f'[PATCH_REJECT id="{pid}" reason="unsafe target"]',
                })
            mock_stage.assert_not_called()
            self.assertEqual(mgr.pending_patches, {})
            self.assertIn("Rejected Patch", "\n".join(m["content"] for m in msgs_rej))

            # 4) Distinct 2nd AI approval stages & validates cleanly
            with patch("palace_config.IS_DEVELOPER_EDITION", True), \
                 patch.object(palace_ouroboros, "sync_live_to_staging"), \
                 patch.object(palace_ouroboros, "stage_palace_replace", return_value=(True, "ok")) as mock_stage, \
                 patch.object(palace_ouroboros, "validate_staged_palace", return_value={"passed": True}), \
                 patch.object(palace_ouroboros, "write_reboot_handoff", return_value=(False, "skip", {})), \
                 patch.object(subprocess, "Popen"):
                msgs_ok = mgr.run_exchange_round({
                    "gemini": lambda _p: patch_msg,
                    "openai": lambda _p: f'[PATCH_APPROVE]' if "PENDING CODE PATCH" in _p else "[PASS]",
                })
            mock_stage.assert_called_once()
            self.assertEqual(mgr.pending_patches, {})
            self.assertIn("2-AI APPROVED & VERIFIED", "\n".join(m["content"] for m in msgs_ok))

    def test_normal_autopatch_two_ai_consensus_and_not_verified_rejection(self):
        patch_block = (
            '[IDLE_PATCH file="palace_config.py" summary="Test tweak"]\n'
            '<<<TARGET\nreturn {"providers": {}}\n===REPLACE\nreturn {"providers": {}}\n>>>\n'
            '[/IDLE_PATCH]'
        )
        reg = ProviderRegistry()
        # Gemini proposes a patch + hallucinated claim; OpenAI explicitly says "not verified" and emits HOLD
        reg.register("gemini", _StubProvider("gemini", lambda _p: patch_block))
        reg.register(
            "openai",
            _StubProvider(
                "openai",
                lambda _p: '[PATCH_REVIEW file="palace_config.py" verdict="HOLD" reason="not verified against exact source"]\nThis is not verified — hold application.',
            ),
        )
        synth_calls: list[str] = []

        class _FakeSynth:
            provider_name = "gemini"
            def synthesize(self, question, results, **kwargs):
                from synthesizer import SynthesisResult
                synth_calls.append(question)
                return SynthesisResult(text=f"Synthesized reply\n{patch_block}", provider_name="gemini", contributors=("gemini", "openai"))

        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=_FakeSynth())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("1-AI unconfirmed patch must NEVER execute!")):
            res = orch.run("/autopatch fix config saving", include_memory=False, include_context=False, search_depth="none", max_rounds=2)

        self.assertEqual(res.applied_autopatch_files, [])
        self.assertIn("2-AI Patch Consensus Gate", res.synthesis.text)
        self.assertNotIn("Autopatch Notice", res.synthesis.text)
        self.assertTrue(synth_calls)
        self.assertIn("BINDING COUNCIL VERDICT & EVIDENCE LEDGER", synth_calls[0])
        self.assertIn("HOLD=1", synth_calls[0])

    def test_lead_coder_fallback_requires_second_ai_confirmation(self):
        patch_block = (
            '[IDLE_PATCH file="palace_config.py" summary="Lead fix"]\n'
            '<<<TARGET\na = 1\n===REPLACE\na = 2\n>>>\n'
            '[/IDLE_PATCH]'
        )
        reg = ProviderRegistry()
        reg.register("deepseek", _StubProvider("deepseek", lambda p: patch_block if "Lead Coding Architect" in p else "Need a code read first."))
        reg.register("openai", _StubProvider("openai", lambda p: '[PATCH_REVIEW file="palace_config.py" verdict="REJECTED" reason="target mismatch"]' if "independent 2nd-AI Code Reviewer" in p else "Cannot confirm yet."))
        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=None)
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Unconfirmed lead-coder patch must NOT apply!")):
            res = orch.run("/autopatch patch palace_config.py", include_memory=False, include_context=False, search_depth="none", max_rounds=1)
        self.assertEqual(res.applied_autopatch_files, [])
        self.assertIn("2-AI Patch Consensus Gate", res.synthesis.text)

    def test_approval_gate_regex_read_tools_and_verdict_ledger_anti_hallucination(self):
        from search_service import has_explicit_approval_gate, parse_turn_commands
        q = "/autopatch Run a deeper scan. DO NOT PATCH without showing me what you want to do first."
        self.assertTrue(has_explicit_approval_gate(q))
        parsed = parse_turn_commands(q)
        self.assertTrue(parsed["approval_gated"])
        self.assertFalse(parsed["autopatch"])

        # Verify _execute_internal_agent_tools actually returns code excerpts on read-only turns
        out, did = __import__("orchestrator")._execute_internal_agent_tools(
            '[TOOL: read_symbol file="palace_config.py" query="_write_raw_config"]',
            allow_code_tools=True,
        )
        self.assertTrue(did)
        self.assertIn("def _write_raw_config", out)
        self.assertNotIn("Autopatch Notice", out)

    def test_scan1_fixes_atomic_config_optin_ocr_htmlparser_and_scaled_thumb(self):
        from concurrent.futures import ThreadPoolExecutor
        import attachment_service
        import email_service
        import palace_config
        from PySide6.QtGui import QImage, QImageReader, QPixmap
        from PySide6.QtWidgets import QApplication
        from PySide6.QtCore import QSize

        app = QApplication.instance() or QApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) Atomic locked config save under concurrency
            cfg_p = root / "palace_config.json"
            def _save_worker(i: int):
                palace_config._write_raw_config({"providers": {"gemini": {"enabled": True}}, "seq": i}, config_path=cfg_p)
            with ThreadPoolExecutor(max_workers=6) as pool:
                list(pool.map(_save_worker, range(24)))
            loaded = json.loads(cfg_p.read_text(encoding="utf-8"))
            self.assertIn("providers", loaded)
            self.assertEqual(list(root.glob("*.tmp")), [])

            # 2) Strict opt-in remote OCR (default None -> awaits consent; >50 MB rejected)
            fake_pdf = root / "scan.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            fake_page = SimpleNamespace(extract_text=lambda: "")
            with patch("pypdf.PdfReader", return_value=SimpleNamespace(is_encrypted=False, pages=[fake_page])), \
                 patch("attachment_service._ocr_scanned_pdf_with_deepseek", side_effect=AssertionError("Must not auto-OCR!")):
                att_default = attachment_service.extract_attachment(fake_pdf)
            self.assertTrue(att_default.needs_ocr_consent)

            with patch("pypdf.PdfReader", return_value=SimpleNamespace(is_encrypted=False, pages=[fake_page])), \
                 patch.object(attachment_service, "MAX_REMOTE_OCR_BYTES", 5):
                with self.assertRaises(ValueError) as ctx:
                    attachment_service.extract_attachment(fake_pdf, allow_remote_ocr=True)
                self.assertIn("remote OCR upload safety limit", str(ctx.exception))

            # 3) HTMLParser email text extraction
            cleaned = email_service._html_to_plain_text(
                "<html><head><style>.x{color:red}</style></head>"
                "<body><script>alert(1)</script><p>Hello <b>Brett</b> &amp; team,</p>"
                "<div>Invoice #42 is ready.</div></body></html>"
            )
            self.assertNotIn("alert", cleaned)
            self.assertNotIn("color:red", cleaned)
            self.assertIn("Hello Brett & team,", cleaned)
            self.assertIn("Invoice #42 is ready.", cleaned)

            # 4) Scaled QImageReader thumbnail load
            big_png = root / "big.png"
            img = QImage(320, 160, QImage.Format.Format_RGBA8888)
            img.fill(0xFF3B82F6)
            self.assertTrue(img.save(str(big_png), "PNG"))
            reader = QImageReader(str(big_png))
            reader.setScaledSize(QSize(116, 58))
            thumb = reader.read()
            del reader
            self.assertFalse(thumb.isNull())
            self.assertEqual(thumb.height(), 58)
            self.assertFalse(QPixmap.fromImage(thumb.copy(29, 0, 58, 58)).isNull())


class ConductorRoundFixesTests(unittest.TestCase):
    def test_round1_palace_gui_qthread_reaper_timers_and_turn_isolation(self):
        from types import SimpleNamespace
        from PySide6.QtCore import QTimer, Signal, QObject
        from PySide6.QtWidgets import QApplication
        from palace_gui import ManageAIsDialog, PalaceWindow, VoiceSummaryWorker

        app = QApplication.instance() or QApplication([])

        # 1) VoiceSummaryWorker logs exceptions instead of silently passing
        class _BoomComp:
            def summarize_completed_work(self, *_a, **_kw):
                raise RuntimeError("boom summary")
        w = VoiceSummaryWorker(_BoomComp(), "q", "ans", ["gemini"])
        with patch("palace_gui.append_runtime_error_log") as mock_log:
            w.run()
        mock_log.assert_called_once()
        self.assertIn("VoiceSummaryWorker", mock_log.call_args[0][0])

        # 2) ManageAIsDialog._stop_pending_debounce_timers stops all 4 timers cleanly
        class _FakeDlg:
            _stop_pending_debounce_timers = ManageAIsDialog._stop_pending_debounce_timers
            def __init__(self):
                self._autosave_timer = QTimer(); self._autosave_timer.start(5000)
                self._vol_save_timer = QTimer(); self._vol_save_timer.start(5000)
                self._bg_washout_timer = QTimer(); self._bg_washout_timer.start(5000)
                self._role_attr_save_timer = QTimer(); self._role_attr_save_timer.start(5000)
        fd = _FakeDlg()
        fd._stop_pending_debounce_timers()
        self.assertFalse(fd._autosave_timer.isActive())
        self.assertFalse(fd._vol_save_timer.isActive())
        self.assertFalse(fd._bg_washout_timer.isActive())
        self.assertFalse(fd._role_attr_save_timer.isActive())

        # 3) _retain_running_worker keeps still-running QThread alive until finished, and stop_active_turn isolates sessions
        class _FakeWorker(QObject):
            finished = Signal()
            def isRunning(self):
                return True
        fake_w = _FakeWorker()
        dummy_win = SimpleNamespace(_orphaned_workers=set())
        PalaceWindow._retain_running_worker(dummy_win, fake_w)
        self.assertIn(fake_w, dummy_win._orphaned_workers)
        fake_w.finished.emit()
        self.assertNotIn(fake_w, dummy_win._orphaned_workers)

    def test_round2_dispatcher_parallel_cancel_isolation_and_order_free_tool_tags(self):
        import threading
        import time
        from dispatcher import ProviderDispatcher
        from idle_service import execute_all_code_tools_in_text
        from provider_registry import ProviderRegistry
        from providers import ProviderResponse

        # 1) Cancelling dispatch #1 (tab1) MUST NOT abort an active seat from dispatch #2 (tab2)
        reg = ProviderRegistry()
        tab2_started = threading.Event()
        tab1_cancel = threading.Event()

        class _SlowStub:
            model = "m1"
            def generate(self, prompt, **_kw):
                return ProviderResponse(text="ok", provider=_kw.get("name", "x"))

        class _Tab1Prov:
            model = "m1"
            def generate(self, prompt, **_kw):
                time.sleep(0.35)
                return ProviderResponse(text="tab1", provider="gemini")

        class _Tab2Prov:
            model = "m2"
            def generate(self, prompt, **_kw):
                tab2_started.set()
                time.sleep(0.20)
                return ProviderResponse(text="tab2_ok", provider="openai")

        reg.register("gemini", _Tab1Prov())
        reg.register("openai", _Tab2Prov())
        disp = ProviderDispatcher(reg)
        t2_out: dict = {}
        t2 = threading.Thread(target=lambda: t2_out.update(disp.dispatch("q2", provider_names=["openai"])))
        t2.start()
        self.assertTrue(tab2_started.wait(timeout=2.0))
        tab1_cancel.set()
        disp.dispatch("q1", provider_names=["gemini"], cancel_event=tab1_cancel)
        t2.join(timeout=3.0)
        self.assertIn("openai", t2_out)
        self.assertTrue(t2_out["openai"].succeeded)
        self.assertEqual(t2_out["openai"].response.text, "tab2_ok")

        # 2) Order-independent [TOOL: ...] attribute parsing works even when query/start/end precede file
        out = execute_all_code_tools_in_text(
            '[TOOL: read_source_file end=25 start=1 file="dispatcher.py"]\n'
            '[TOOL: read_symbol symbol="_write_raw_config" file="palace_config.py"]'
        )
        self.assertIn("from __future__ import annotations", out)
        self.assertIn("def _write_raw_config", out)

    def test_round3_memory_cache_lock_session_path_lock_and_atomic_video_write(self):
        from concurrent.futures import ThreadPoolExecutor
        from memory_service import SQLiteMemoryIndex
        import palace_theme
        from session_store import SessionStore

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1) SQLiteMemoryIndex concurrent searches/writes share _cache_lock safely
            idx = SQLiteMemoryIndex(root / "mem.db")
            idx.upsert(wing="w1", room="r1", summary="Alpha note", body="Details about alpha video pipeline")
            def _mem_worker(i: int):
                if i % 4 == 0:
                    idx.upsert(wing="w1", room="r1", summary=f"Note {i}", body=f"Body {i}")
                return idx.search("alpha", wing="w1", limit=5)
            with ThreadPoolExecutor(max_workers=6) as pool:
                outs = list(pool.map(_mem_worker, range(18)))
            self.assertTrue(all(isinstance(o, list) for o in outs))

            # 2) Separate SessionStore instances pointing to the same file serialize safely via _INDEX_PATH_LOCKS
            s1 = SessionStore(root)
            s2 = SessionStore(root)
            def _sess_worker(i: int):
                store = s1 if (i % 2 == 0) else s2
                store.create_background_session(title=f"Tab {i}")
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(_sess_worker, range(8)))
            reloaded = SessionStore(root)
            self.assertEqual(len(reloaded.sessions), 9)  # 1 initial + 8 created concurrently
            self.assertEqual(list(root.glob(".conversations-*.tmp")), [])

            # 3) generate_comfyui_video_file writes atomically without leaving .tmp files
            gen_dir = root / "gen"
            gen_dir.mkdir(parents=True, exist_ok=True)
            class _FakeResp:
                def __init__(self, payload: bytes):
                    self._p = payload
                def read(self, *_a):
                    return self._p
                def __enter__(self):
                    return self
                def __exit__(self, *_a):
                    return False

            def _fake_urlopen(req, **_kw):
                u = req.full_url
                if u.endswith("/prompt"):
                    return _FakeResp(json.dumps({"prompt_id": "pid1"}).encode("utf-8"))
                if "/history/pid1" in u:
                    return _FakeResp(json.dumps({"pid1": {"outputs": {"7": {"gifs": [{"filename": "clip.webp"}]}}}}).encode("utf-8"))
                return _FakeResp(b"RIFF_FAKE_WEBP_VIDEO_BYTES")

            with patch("palace_theme.get_generated_images_dir", return_value=gen_dir), \
                 patch("palace_theme.urllib_request.urlopen", side_effect=_fake_urlopen), \
                 patch("palace_theme.time.sleep"):
                out_vid = palace_theme.generate_comfyui_video_file("cyberpunk fairy flight", title="clip")
            self.assertIsNotNone(out_vid)
            self.assertTrue(out_vid.is_file())
            self.assertEqual(out_vid.read_bytes(), b"RIFF_FAKE_WEBP_VIDEO_BYTES")
            self.assertEqual(list(gen_dir.glob("*.tmp*")), [])

    def test_pullup_menu_flattened_and_voice_input_only_in_audio_menu(self):
        from PySide6.QtWidgets import QApplication, QMenu
        from dispatcher import ProviderDispatcher
        from memory_service import MemoryService
        from orchestrator import PalaceOrchestrator
        from palace_gui import PalaceWindow
        from provider_registry import ProviderRegistry
        from session_store import SessionStore
        from voice_service import load_voice_settings

        app = QApplication.instance() or QApplication([])
        old_plat = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = root / "palace_config.json"
                mem = MemoryService(db_path=root / "mem.db")
                win = PalaceWindow(
                    store=SessionStore(root / "sess"),
                    palace_factory=lambda _c: PalaceOrchestrator(mem, ProviderDispatcher(ProviderRegistry())),
                    provider_states={"gemini": True, "openai": True, "deepseek": True, "qwen": True},
                    config_path=cfg,
                )
                win._memory_db_path = lambda: root / "mem.db"
                try:
                    # 1. Pull-up menu has NO Voice Mode entry and NO nested submenus
                    menu = QMenu(win)
                    win._populate_profiles_and_ais_menu(menu)
                    acts = menu.actions()
                    texts = [a.text() for a in acts if a.text().strip()]
                    self.assertFalse(any("Voice Mode" in t for t in texts), msg=f"Unexpected Voice Mode in {texts}")
                    self.assertTrue(all(a.menu() is None for a in acts), msg=f"Unexpected submenu in {texts}")

                    # Clicking a flattened profile entry (e.g. Coding & Work) activates it directly in one click
                    coding_act = next((a for a in acts if "Coding" in a.text()), None)
                    self.assertIsNotNone(coding_act, msg=f"Coding item missing in {texts}")
                    self.assertTrue(coding_act.isCheckable())
                    expected_label = coding_act.text().replace("&&", "&")
                    coding_act.trigger()
                    app.processEvents()
                    self.assertEqual(win.current_squad_label, expected_label)

                    # 2. Voice & Audio menu includes Voice Input Only (Current Profile) & fixed ampersand
                    win._rebuild_audio_menu()
                    audio_texts = [a.text() for a in win.audio_menu.actions() if a.text().strip()]
                    self.assertTrue(any("Start Voice Mode (Current Profile)" in t for t in audio_texts), msg=str(audio_texts))
                    input_only_act = next((a for a in win.audio_menu.actions() if "Voice Input Only (Current Profile)" in a.text()), None)
                    self.assertIsNotNone(input_only_act, msg=str(audio_texts))
                    self.assertTrue(any("Voice Profiles, Thinking Slider && Squad Settings" in t for t in audio_texts), msg=str(audio_texts))

                    # Triggering Voice Input Only preserves the active profile without flipping to Talk Only
                    input_only_act.trigger()
                    app.processEvents()
                    self.assertEqual(win.active_voice_mode, "input_only")
                    self.assertFalse(bool(getattr(win, "_talk_only_mode", False)))
                    self.assertEqual(win.current_squad_label, expected_label)
                    self.assertEqual(load_voice_settings(cfg).get("speech_button_mode"), "input_only")
                finally:
                    win._force_quit = True
                    win.close()
                    app.processEvents()
        finally:
            if old_plat is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = old_plat

    def test_inactive_ollama_stays_visible_in_agent_bar_and_profiles(self):
        from PySide6.QtWidgets import QApplication
        from dispatcher import ProviderDispatcher
        from memory_service import MemoryService
        from orchestrator import PalaceOrchestrator
        from palace_gui import ManageAIsDialog, PalaceWindow
        from provider_registry import ProviderRegistry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        old_plat = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = root / "palace_config.json"
                cfg.write_text(
                    json.dumps(
                        {
                            "providers": {
                                "gemini": {"enabled": True, "model": "gemini-3.8-flash"},
                                "ollama": {
                                    "enabled": False,
                                    "model": "gemma3:4b",
                                    "base_url": "http://localhost:11434/v1",
                                },
                                "openrouter": {"enabled": False, "model": ""},
                            }
                        }
                    ),
                    encoding="utf-8",
                )
                mem = MemoryService(db_path=root / "mem.db")
                win = PalaceWindow(
                    store=SessionStore(root / "sess"),
                    palace_factory=lambda _c: PalaceOrchestrator(mem, ProviderDispatcher(ProviderRegistry())),
                    provider_states=None,
                    config_path=cfg,
                )
                win._memory_db_path = lambda: root / "mem.db"
                try:
                    self.assertIn("ollama", win.provider_labels)
                    self.assertEqual(win.provider_details["ollama"]["status"], "Inactive")
                    self.assertFalse(win.provider_labels["ollama"].isHidden())
                    self.assertIn("Ollama — Inactive", win.provider_labels["ollama"].toolTip())
                finally:
                    win._force_quit = True
                    win.close()
                    app.processEvents()

                dlg = ManageAIsDialog(config_path=cfg, initial_page="Multi-AI Squads")
                try:
                    dlg.show()
                    app.processEvents()
                    self.assertIn("ollama", dlg.squad_provider_checks)
                    self.assertIn("gemini", dlg.squad_provider_checks)
                    self.assertNotIn("openrouter", dlg.squad_provider_checks)
                finally:
                    dlg.close()
                    dlg.deleteLater()
                    app.processEvents()
        finally:
            if old_plat is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = old_plat

    def test_squad_icon_picker_auto_suggest_no_category_and_missing_ai_readiness(self):
        from PySide6.QtWidgets import QApplication, QMenu
        from dispatcher import ProviderDispatcher
        from memory_service import MemoryService
        from orchestrator import PalaceOrchestrator
        from palace_config import (
            DEFAULT_AI_SQUADS,
            assess_squad_readiness,
            combine_squad_icon_and_name,
            split_squad_icon_and_name,
            suggest_squad_icon_for_name,
        )
        from palace_gui import ManageAIsDialog, PalaceWindow
        from provider_registry import ProviderRegistry
        from session_store import SessionStore

        # 1. Pure helpers + 4 default studio profiles
        for req_slug in ("chat_reasoning", "coding_work", "graphics", "video_studio"):
            self.assertIn(req_slug, DEFAULT_AI_SQUADS)
        self.assertEqual(split_squad_icon_and_name("💻 Coding & Work"), ("💻", "Coding & Work"))
        self.assertEqual(split_squad_icon_and_name("🛠 Work Mode"), ("🛠️", "Work Mode"))
        self.assertEqual(combine_squad_icon_and_name("🎬", "Movie Studio"), "🎬 Movie Studio")
        self.assertEqual(combine_squad_icon_and_name("💻", "🛠 Coding"), "💻 Coding")
        self.assertEqual(suggest_squad_icon_for_name("My Video Editor"), "🎬")
        self.assertEqual(suggest_squad_icon_for_name("Python Coding"), "💻")

        rd_miss = assess_squad_readiness(DEFAULT_AI_SQUADS["graphics"], {"groq"}, slug="graphics")
        self.assertTrue(rd_miss["is_missing_required"])
        self.assertIn("ComfyUI", rd_miss["hint"])
        rd_comfy = assess_squad_readiness(DEFAULT_AI_SQUADS["graphics"], {"groq"}, local_comfyui_configured=True, slug="graphics")
        self.assertFalse(rd_comfy["is_missing_required"])
        rd_or = assess_squad_readiness(DEFAULT_AI_SQUADS["coding_work"], set(), openrouter_enabled=True, slug="coding_work")
        self.assertFalse(rd_or["is_missing_required"])

        # 2. GUI checks: icon dropdown, Category removal, Smart Auto-Icon, and Missing-AI banner + pull-up tag
        app = QApplication.instance() or QApplication([])
        old_plat = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                cfg = root / "palace_config.json"
                cfg.write_text(
                    json.dumps({"providers": {"groq": {"enabled": True}}}),
                    encoding="utf-8",
                )
                dlg = ManageAIsDialog(config_path=cfg, initial_page="Multi-AI Squads")
                try:
                    dlg.show()
                    app.processEvents()
                    self.assertTrue(hasattr(dlg, "squad_icon_combo"))
                    self.assertFalse(hasattr(dlg, "squad_category_combo"))

                    # Select graphics profile -> Missing-AI banner appears and list shows (⚠ 0 ready)
                    gfx_row = next(
                        i for i in range(dlg.squad_list_widget.count())
                        if dlg.squad_list_widget.item(i).data(256) == "graphics"
                    )
                    dlg.squad_list_widget.setCurrentRow(gfx_row)
                    app.processEvents()
                    self.assertFalse(dlg.squad_missing_ai_banner.isHidden())
                    self.assertIn("⚠ 0 ready", dlg.squad_list_widget.item(gfx_row).text())

                    # Add new squad and edit name -> Smart Auto-Icon snaps to 💻 and saves "💻 Coding"
                    prof_pg = dlg.pages.widget(dlg.SETTINGS_PAGES.index("Profiles"))
                    add_btn = next(
                        b for b in prof_pg.findChildren(type(dlg.squad_open_providers_btn))
                        if b.text().strip() == "+ New"
                    )
                    add_btn.click()
                    app.processEvents()
                    dlg.squad_label_edit.setText("Coding")
                    dlg.squad_label_edit.textEdited.emit("Coding")
                    app.processEvents()
                    self.assertEqual(dlg.squad_icon_combo.currentData(), "💻")
                    dlg._flush_squad_editor()
                    cur_item = dlg.squad_list_widget.currentItem()
                    cur_key = cur_item.data(256)
                    self.assertEqual(dlg._squads_data[cur_key]["label"], "💻 Coding")
                    self.assertEqual(dlg._squads_data[cur_key]["icon"], "💻")
                finally:
                    dlg.close()
                    dlg.deleteLater()
                    app.processEvents()

                # 3. Pull-up menu tags missing-AI profiles with ⚠ Needs AI
                mem = MemoryService(db_path=root / "mem.db")
                win = PalaceWindow(
                    store=SessionStore(root / "sess"),
                    palace_factory=lambda _c: PalaceOrchestrator(mem, ProviderDispatcher(ProviderRegistry())),
                    provider_states={"groq": True},
                    config_path=cfg,
                )
                win._memory_db_path = lambda: root / "mem.db"
                try:
                    menu = QMenu(win)
                    win._populate_profiles_and_ais_menu(menu)
                    texts = [a.text() for a in menu.actions() if a.text().strip()]
                    self.assertTrue(any("Images && Graphics" in t and "⚠ Needs AI" in t for t in texts), msg=str(texts))
                    self.assertTrue(any("Chat && Reasoning" in t and "⚠ Needs AI" not in t for t in texts), msg=str(texts))
                finally:
                    win._force_quit = True
                    win.close()
                    app.processEvents()
        finally:
            if old_plat is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = old_plat

    def test_openai_realtime_tts_migration_and_gemini_quality_order(self):
        import base64
        import inspect
        import io
        import wave
        from types import SimpleNamespace
        from unittest.mock import patch
        import openai
        import cost_service
        import voice_service

        # 1. No deprecated tts-1 / gpt-4o-mini-tts in _stream_openai_pcm source
        src = inspect.getsource(voice_service._stream_openai_pcm)
        self.assertNotIn("gpt-4o-mini-tts", src)
        self.assertNotIn("tts-1", src)
        self.assertEqual(voice_service._resolve_openai_realtime_voice("nova"), "coral")
        self.assertEqual(voice_service._resolve_openai_realtime_voice("onyx"), "ash")
        self.assertEqual(voice_service._resolve_openai_realtime_voice("marin"), "marin")

        # 2. Primary Realtime WebSocket streaming yields even-aligned PCM deltas
        captured: dict = {}

        class _FakeConn:
            def __init__(self):
                self.session = SimpleNamespace(update=lambda **kw: captured.setdefault("session", kw))
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False
            def send(self, payload):
                captured["send"] = payload
            def __iter__(self):
                yield SimpleNamespace(type="response.output_audio.delta", delta=base64.b64encode(b"\x01\x02\x03").decode())
                yield SimpleNamespace(type="response.output_audio.delta", delta=base64.b64encode(b"\x04\x05\x06").decode())
                yield SimpleNamespace(type="response.output_audio.done")

        class _FakeClientRT:
            def __init__(self, **_kw):
                self.realtime = SimpleNamespace(
                    connect=lambda **kw: (captured.setdefault("connect", kw), _FakeConn())[1]
                )

        with patch.object(openai, "OpenAI", _FakeClientRT):
            pcm_chunks = list(
                voice_service._stream_openai_pcm(
                    "Read this exact sentence.",
                    api_key="sk-test",
                    voice="nova",
                    instructions="Warm clear",
                    speed=1.0,
                )
            )
        joined = b"".join(pcm_chunks)
        self.assertEqual(joined, b"\x01\x02\x03\x04\x05\x06")
        self.assertEqual(captured["connect"]["model"], "gpt-realtime-2.1-mini")
        self.assertEqual(captured["session"]["session"]["audio"]["output"]["voice"], "coral")
        self.assertEqual(captured["session"]["session"]["audio"]["output"]["format"], {"type": "audio/pcm", "rate": 24000})
        self.assertIn("verbatim", captured["send"]["response"]["instructions"].lower())

        # 3. HTTP chat/completions audio fallback works when Realtime WebSocket fails
        wav_buf = io.BytesIO()
        with wave.open(wav_buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b"\x10\x20\x30\x40")
        b64_wav = base64.b64encode(wav_buf.getvalue()).decode()

        class _FakeClientFallback:
            def __init__(self, **_kw):
                def _fail_rt(**_rt_kw):
                    raise RuntimeError("ws blocked")
                self.realtime = SimpleNamespace(connect=_fail_rt)
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(
                        create=lambda **kw: (
                            captured.setdefault("http_model", kw.get("model")),
                            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(audio=SimpleNamespace(data=b64_wav)))]),
                        )[1]
                    )
                )

        with patch.object(openai, "OpenAI", _FakeClientFallback):
            fb_chunks = list(
                voice_service._stream_openai_pcm(
                    "Fallback check.",
                    api_key="sk-test",
                    voice="marin",
                    instructions="",
                    speed=1.0,
                )
            )
        self.assertEqual(b"".join(fb_chunks), b"\x10\x20\x30\x40")
        self.assertEqual(captured["http_model"], "gpt-audio-1.5")

        # 4. Gemini TTS prioritizes full gemini-3.8-flash-tts BEFORE lite
        tried_gemini: list[str] = []
        from google import genai
        class _FakeGenAI:
            def __init__(self, **_kw):
                def _gen(model, **_gkw):
                    tried_gemini.append(model)
                    return SimpleNamespace(
                        candidates=[
                            SimpleNamespace(
                                content=SimpleNamespace(
                                    parts=[SimpleNamespace(inline_data=SimpleNamespace(data=b"\x01\x02\x03\x04", mime_type="audio/L16;rate=24000"))]
                                )
                            )
                        ]
                    )
                self.models = SimpleNamespace(generate_content=_gen)

        with patch.object(genai, "Client", _FakeGenAI):
            pcm_g, sr_g, gm_used = voice_service._synthesize_gemini_pcm("Hello", api_key="gem-test", voice="Kore")
        self.assertEqual(pcm_g, b"\x01\x02\x03\x04")
        self.assertEqual(sr_g, 24000)
        self.assertEqual(tried_gemini[0], "gemini-3.8-flash-tts")
        self.assertEqual(gm_used, "gemini-3.8-flash-tts")

        # 5. Cost table includes gpt-realtime-2.1-mini
        self.assertAlmostEqual(cost_service.estimate_tts_cost_usd("openai:gpt-realtime-2.1-mini", 60.0), 0.028, places=5)

    def test_large_update_pill_background_download_cache_and_recovery_dialog(self):
        import hashlib
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        import catalog_sync
        from dispatcher import ProviderDispatcher
        from memory_service import MemoryService
        from orchestrator import PalaceOrchestrator
        from palace_gui import PalaceWindow
        from palace_ouroboros import audit_palace_window_geometry
        from provider_registry import ProviderRegistry
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        old_plat = os.environ.get("QT_QPA_PLATFORM")
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                dl_dir = root / "updates"
                dl_dir.mkdir(parents=True, exist_ok=True)
                fake_bytes = b"MZ_FAKE_UPDATER_BINARY_" * 512
                sha = hashlib.sha256(fake_bytes).hexdigest()
                exe_path = dl_dir / "Fairybread_Setup.exe"
                exe_path.write_bytes(fake_bytes)

                # 1) Verified cache reuse avoids re-downloading and fires progress(size, size)
                prog_calls: list[tuple[int, int]] = []
                called_net = {"hit": False}
                def _fail_dl(*_a, **_kw):
                    called_net["hit"] = True
                    raise AssertionError("Should not re-download verified cached installer")

                with patch.object(catalog_sync, "_default_downloader", side_effect=_fail_dl):
                    ok_cached, msg_cached, out_p = catalog_sync.download_and_verify_installer(
                        "https://github.com/bm069au/fairybread/releases/download/v0.99a/Fairybread_Setup.exe",
                        dl_dir,
                        expected_sha256=sha,
                        on_progress=lambda d, t: prog_calls.append((d, t)),
                    )
                self.assertTrue(ok_cached, msg=msg_cached)
                self.assertFalse(called_net["hit"])
                self.assertEqual(out_p, exe_path)
                self.assertEqual(prog_calls[-1], (len(fake_bytes), len(fake_bytes)))

                # 2) Inno Setup script includes /REINSTALL param helper
                iss_txt = (Path(__file__).resolve().parent / "fairybread_setup.iss").read_text(encoding="utf-8")
                self.assertIn("IsReinstallParam", iss_txt)
                self.assertIn("'/REINSTALL'", iss_txt)

                # 3) Large Update Pill (>= 150px, zero clipping) + progress/ready transitions + Update/Recovery Dialog
                cfg = root / "palace_config.json"
                cfg.write_text(json.dumps({"providers": {"gemini": {"enabled": True}}}), encoding="utf-8")
                mem = MemoryService(db_path=root / "mem.db")
                win = PalaceWindow(
                    store=SessionStore(root / "sess"),
                    palace_factory=lambda _c: PalaceOrchestrator(mem, ProviderDispatcher(ProviderRegistry())),
                    provider_states={"gemini": True},
                    config_path=cfg,
                )
                win._memory_db_path = lambda: root / "mem.db"
                try:
                    win.show()
                    win._apply_catalog_sync_result(
                        {
                            "ok": True,
                            "update_available": True,
                            "has_newer_version": True,
                            "current_version": "0.96f",
                            "latest_app_version": "0.99a",
                            "release_summary": "Big update test",
                            "download_url": "https://github.com/bm069au/fairybread/releases/download/v0.99a/Fairybread_Setup.exe",
                            "installer_sha256": sha,
                        },
                        manual=False,
                    )
                    app.processEvents()
                    self.assertTrue(win.update_available_btn.isVisible())
                    self.assertGreaterEqual(win.update_available_btn.minimumWidth(), 150)

                    win._on_update_download_progress(50, 100)
                    self.assertIn("50%", win.update_available_btn.text())

                    win._on_update_download_finished(True, "Verified", str(exe_path))
                    app.processEvents()
                    self.assertIn("Install v0.99a Ready", win.update_available_btn.text())
                    audit = audit_palace_window_geometry(win)
                    self.assertEqual(audit["clipped_widget_count"], 0, msg=str(audit.get("clipped_widgets")))

                    dlg, hooks = win._build_update_available_dialog()
                    try:
                        self.assertEqual(hooks["primary_btn"].text(), "🚀 Install Update Now")
                        self.assertTrue(hooks["radio_standard"].isChecked())
                        self.assertFalse(hooks["clean_reset_settings_chk"].isEnabled())
                        hooks["radio_clean_reinstall"].setChecked(True)
                        app.processEvents()
                        self.assertTrue(hooks["clean_reset_settings_chk"].isEnabled())
                        self.assertEqual(hooks["rec_reset_btn"].text(), "↺ Reset Settings…")
                        self.assertEqual(hooks["rec_theme_btn"].text(), "🎨 Safe Theme Reset")
                        self.assertEqual(hooks["rec_backup_btn"].text(), "💾 Backup && Restore…")
                    finally:
                        dlg.close()
                        dlg.deleteLater()
                        app.processEvents()
                finally:
                    win._force_quit = True
                    win.close()
                    app.processEvents()
        finally:
            if old_plat is None:
                os.environ.pop("QT_QPA_PLATFORM", None)
            else:
                os.environ["QT_QPA_PLATFORM"] = old_plat

    def test_live_hunt_fixes_consensus_scoping_catalog_voice_watchdog_and_ouroboros(self):
        from PySide6.QtWidgets import QApplication
        import catalog_sync
        import palace_ouroboros
        import palace_watchdog
        import voice_service

        # 1) Multi-file 2-AI consensus: saying "voice_service.py unverified" must NOT veto catalog_sync.py when 2 peers propose it
        cat_patch = (
            '[IDLE_PATCH file="catalog_sync.py" summary="Catalog fix"]\n'
            '<<<TARGET\nx = 1\n===REPLACE\nx = 2\n>>>\n'
            '[/IDLE_PATCH]'
        )
        reg = ProviderRegistry()
        reg.register(
            "openai",
            _StubProvider("openai", lambda _p: f"{cat_patch}\nNote: voice_service.py stays unverified."),
        )
        reg.register(
            "deepseek",
            _StubProvider("deepseek", lambda _p: f"{cat_patch}\nCannot confirm voice_service.py yet."),
        )

        class _FakeSynthMulti:
            provider_name = "gemini"
            def synthesize(self, question, results, **kwargs):
                from synthesizer import SynthesisResult
                return SynthesisResult(text=cat_patch, provider_name="gemini", contributors=("openai", "deepseek"))

        orch = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg), synthesizer=_FakeSynthMulti())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", return_value=("Applied clean", ["catalog_sync.py"], "Catalog fix")) as mock_exec:
            res_ok = orch.run("/autopatch apply the catalog_sync fix", include_memory=False, include_context=False, search_depth="none", max_rounds=2)
        mock_exec.assert_called()
        self.assertEqual(res_ok.applied_autopatch_files, ["catalog_sync.py"])

        # 2) Inline backticked ⚡ [AUTOPATCH STAGED: ...] is stripped cleanly when consensus holds patches
        hold_patch = (
            '[IDLE_PATCH file="palace_config.py" summary="Held"]\n'
            '<<<TARGET\na = 1\n===REPLACE\na = 2\n>>>\n'
            '[/IDLE_PATCH]'
        )
        reg2 = ProviderRegistry()
        reg2.register("gemini", _StubProvider("gemini", lambda _p: hold_patch))
        reg2.register("openai", _StubProvider("openai", lambda _p: '[PATCH_REVIEW file="palace_config.py" verdict="HOLD" reason="hold"]'))

        class _FakeSynthInlineBanner:
            provider_name = "gemini"
            def synthesize(self, question, results, **kwargs):
                from synthesizer import SynthesisResult
                return SynthesisResult(
                    text="Staged clean `⚡ [AUTOPATCH STAGED: REBOOTING TO CONTINUE NEXT STEP]`\n" + hold_patch,
                    provider_name="gemini",
                    contributors=("gemini", "openai"),
                )

        orch2 = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg2), synthesizer=_FakeSynthInlineBanner())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Must hold!")):
            res_held = orch2.run("/autopatch fix config", include_memory=False, include_context=False, search_depth="none", max_rounds=2)
        self.assertEqual(res_held.applied_autopatch_files, [])
        self.assertNotIn("AUTOPATCH STAGED", res_held.synthesis.text)

        # 3) catalog_sync: live OpenRouter fetch survives cache-write OSError, atomic cache leaves no .tmp, and bad dest returns (False, ..., None)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_payload = json.dumps({"data": [{"id": "openai/gpt-6.2-sol", "name": "GPT 6.2"}]}).encode("utf-8")
            class _FakeHTTP:
                def read(self, *_a):
                    return fake_payload
                def __enter__(self):
                    return self
                def __exit__(self, *_a):
                    return False

            with patch.object(catalog_sync.urllib_request, "urlopen", return_value=_FakeHTTP()), \
                 patch.object(catalog_sync, "_atomic_write_json_text", side_effect=PermissionError("disk locked")):
                models = catalog_sync.fetch_openrouter_live_catalog(cache_path=root / "or_cache.json")
            self.assertEqual(len(models), 1)
            self.assertEqual(models[0]["id"], "openai/gpt-6.2-sol")

            cache_f = root / "cat.json"
            catalog_sync._write_cache(cache_f, fetched_at=1.0, etag="e1", payload={"latest_app_version": "0.96f"})
            self.assertTrue(cache_f.is_file())
            self.assertEqual(list(root.glob("*.tmp")), [])

            with patch.object(Path, "mkdir", side_effect=PermissionError("no mkdir")):
                ok_dl, msg_dl, path_dl = catalog_sync.download_and_verify_installer(
                    "https://github.com/bm069au/fairybread/releases/download/v0.97a/Setup.exe",
                    root / "blocked_dir",
                )
            self.assertFalse(ok_dl)
            self.assertIn("Download failed", msg_dl)
            self.assertIsNone(path_dl)

            # 4) watchdog _atomic_write_json writes cleanly with no .tmp leftovers
            wd_json = root / "handoff.json"
            palace_watchdog._atomic_write_json(wd_json, {"ok": True})
            self.assertEqual(json.loads(wd_json.read_text(encoding="utf-8")), {"ok": True})
            self.assertEqual(list(root.glob("*.tmp")), [])

        # 5) LiveAudioSession.stop logs drain failures via _log_voice_diagnostic instead of silent pass
        sess = voice_service.LiveAudioSession(live_mode=False)
        sess._io_device = SimpleNamespace(readAll=lambda: (_ for _ in ()).throw(RuntimeError("io read boom")))
        with patch.object(voice_service, "_log_voice_diagnostic") as mock_vlog:
            sess.stop(discard=False)
        mock_vlog.assert_called()
        self.assertIn("drain error", mock_vlog.call_args[0][0])

        # 6) palace_ouroboros.capture_palace_window_snapshot does not set snapshot_path when pixmap.save returns False
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp2:
            out_dir = Path(tmp2)
            fake_pixmap = SimpleNamespace(isNull=lambda: False, width=lambda: 100, height=lambda: 100, save=lambda *_a: False)
            fake_win = SimpleNamespace(
                grab=lambda: fake_pixmap,
                findChildren=lambda *_a: [],
                geometry=lambda: SimpleNamespace(width=lambda: 800, height=lambda: 600),
                windowTitle=lambda: "Fairybread",
            )
            with patch.object(palace_ouroboros, "get_generated_images_dir", return_value=out_dir), \
                 patch.object(palace_ouroboros, "UI_AUDIT_REPORT_PATH", out_dir / "audit.json"):
                snap_p, snap_audit = palace_ouroboros.capture_palace_window_snapshot(fake_win, tag="fail_save")
            self.assertIsNone(snap_p)
            self.assertNotIn("snapshot_path", snap_audit)
            self.assertIn("error", snap_audit)

    def test_patcher_structural_parser_per_file_consensus_exact_diff_review_and_honest_narration(self):
        import re
        from synthesizer import SynthesisResult

        voice_block = (
            "```text\n"
            '[IDLE_PATCH file="voice_service.py" summary="Voice VAD tweak"]\n'
            "<<<TARGET\n"
            "a = 1\n"
            "===REPLACE\n"
            "a = 2\n"
            ">>>\n"
            "[/IDLE_PATCH]\n"
            "```"
        )
        gui_block = (
            "```text\n"
            '[IDLE_PATCH file="palace_gui.py" summary="GUI tweak"]\n'
            "<<<TARGET\n"
            "b = 1\n"
            "===REPLACE\n"
            "b = 2\n"
            ">>>\n"
            "[/IDLE_PATCH]\n"
            "```"
        )

        # 1) Per-file consensus isolation + zero empty fences
        reg1 = ProviderRegistry()
        reg1.register("gemini", _StubProvider("gemini", lambda _p: gui_block))
        reg1.register(
            "openai",
            _StubProvider(
                "openai",
                lambda _p: (
                    '[PATCH_REVIEW file="palace_gui.py" verdict="CONFIRMED" reason="exact"]\n'
                    '[PATCH_REVIEW file="voice_service.py" verdict="HOLD" reason="needs check"]'
                ),
            ),
        )

        class _FakeSynthMulti:
            provider_name = "gemini"

            def synthesize(self, question, results, **kwargs):
                return SynthesisResult(
                    text=f"Summary of edits.\n\n{voice_block}\n\n{gui_block}",
                    provider_name="gemini",
                    contributors=("gemini", "openai"),
                )

        executed_texts: list[str] = []

        def _fake_exec(text, **_kwargs):
            executed_texts.append(text)
            return "Applied palace_gui", ["palace_gui.py"], "gui fix"

        orch1 = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg1), synthesizer=_FakeSynthMulti())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=_fake_exec):
            res1 = orch1.run(
                "/autopatch fix voice_service.py and palace_gui.py",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=2,
            )

        self.assertEqual(res1.applied_autopatch_files, ["palace_gui.py"])
        self.assertEqual(len(executed_texts), 1)
        self.assertIn("palace_gui.py", executed_texts[0])
        self.assertNotIn("voice_service.py", executed_texts[0])
        self.assertIn("2-AI Patch Consensus Gate", res1.synthesis.text)
        self.assertIn("voice_service.py", res1.synthesis.text)
        self.assertNotRegex(res1.synthesis.text, r"```[a-zA-Z0-9_-]*[ \t]*\r?\n[ \t\r\n]*```")

        # 2) Inline backticked [IDLE_PATCH] safety (zero \Z truncation on both non-autopatch and autopatch turns)
        prose_text = (
            "The real `[IDLE_PATCH]` bug happens on unclosed prose mentions.\n\n"
            "1. Never truncate to end-of-string.\n"
            "2. Keep all following points intact."
        )
        reg2 = ProviderRegistry()
        reg2.register("gemini", _StubProvider("gemini", lambda _p: prose_text))

        class _FakeSynthProse:
            provider_name = "gemini"

            def synthesize(self, question, results, **kwargs):
                return SynthesisResult(text=prose_text, provider_name="gemini", contributors=("gemini",))

        orch2 = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg2), synthesizer=_FakeSynthProse())
        with patch("orchestrator._route_turn_with_ai", return_value=None):
            res_non_ap = orch2.run(
                "Explain how patch parsing works",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=1,
            )
            res_ap = orch2.run(
                "/autopatch explain how patch parsing works without editing",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=1,
            )
        for _r in (res_non_ap, res_ap):
            self.assertIn("1. Never truncate to end-of-string.", _r.synthesis.text)
            self.assertIn("2. Keep all following points intact.", _r.synthesis.text)

        # 3A) Post-synthesis exact-diff 2nd-AI review (valid SHA-256 fingerprint)
        def _reviewer_ok(prompt: str) -> str:
            if "independent 2nd-AI Code Reviewer" in prompt:
                fp_m = re.search(r"SHA256-Fingerprint:\s*([0-9a-f]{12})", prompt, re.IGNORECASE)
                fp = fp_m.group(1) if fp_m else ""
                return f'[PATCH_REVIEW file="voice_service.py" fingerprint="{fp}" verdict="CONFIRMED" reason="verified exact diff"]'
            return "Analyzed voice_service.py in prose only."

        reg3a = ProviderRegistry()
        reg3a.register("gemini", _StubProvider("gemini", lambda _p: "Discussed voice_service.py in prose only."))
        reg3a.register("openai", _StubProvider("openai", _reviewer_ok))

        class _FakeSynthPostDiff:
            provider_name = "gemini"

            def synthesize(self, question, results, **kwargs):
                return SynthesisResult(
                    text=f"Synthesized patch:\n\n{voice_block}",
                    provider_name="gemini",
                    contributors=("gemini", "openai"),
                )

        orch3a = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg3a), synthesizer=_FakeSynthPostDiff())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", return_value=("Applied voice_service", ["voice_service.py"], "voice fix")) as mock_exec_3a:
            res3a = orch3a.run(
                "/autopatch fix voice_service.py",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=2,
            )
        mock_exec_3a.assert_called_once()
        self.assertEqual(res3a.applied_autopatch_files, ["voice_service.py"])

        # 3B) Post-synthesis 2nd-AI review rejects mismatched SHA-256 fingerprint
        def _reviewer_bad_fp(prompt: str) -> str:
            if "independent 2nd-AI Code Reviewer" in prompt:
                return '[PATCH_REVIEW file="voice_service.py" fingerprint="deadbeef0000" verdict="CONFIRMED" reason="stale diff"]'
            return "Analyzed voice_service.py in prose only."

        reg3b = ProviderRegistry()
        reg3b.register("gemini", _StubProvider("gemini", lambda _p: "Discussed voice_service.py in prose only."))
        reg3b.register("openai", _StubProvider("openai", _reviewer_bad_fp))

        orch3b = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg3b), synthesizer=_FakeSynthPostDiff())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Mismatched fingerprint must NEVER execute!")):
            res3b = orch3b.run(
                "/autopatch fix voice_service.py",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=2,
            )
        self.assertEqual(res3b.applied_autopatch_files, [])
        self.assertIn("2-AI Patch Consensus Gate", res3b.synthesis.text)
        self.assertIn("fingerprint", res3b.synthesis.text.lower())

        # 4) Honest narration when held (strips false staging / hot-reboot prose + empty fences)
        reg4 = ProviderRegistry()
        reg4.register("gemini", _StubProvider("gemini", lambda _p: voice_block))
        reg4.register("openai", _StubProvider("openai", lambda _p: '[PATCH_REVIEW file="voice_service.py" verdict="HOLD" reason="hold"]'))

        class _FakeSynthFalseNarration:
            provider_name = "gemini"

            def synthesize(self, question, results, **kwargs):
                return SynthesisResult(
                    text=(
                        "Here's the structural fix I've staged.\n"
                        "The patches are below. I'm staging them now and then hot-rebooting.\n\n"
                        f"{voice_block}"
                    ),
                    provider_name="gemini",
                    contributors=("gemini", "openai"),
                )

        orch4 = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg4), synthesizer=_FakeSynthFalseNarration())
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Held patch must NOT run!")):
            res4 = orch4.run(
                "/autopatch fix voice_service.py",
                include_memory=False,
                include_context=False,
                search_depth="none",
                max_rounds=2,
            )
        self.assertEqual(res4.applied_autopatch_files, [])
        self.assertNotIn("staging them now", res4.synthesis.text.lower())
        self.assertNotIn("hot-rebooting", res4.synthesis.text.lower())
        self.assertNotRegex(res4.synthesis.text, r"```text")
        self.assertIn("2-AI Patch Consensus Gate", res4.synthesis.text)

    def test_patcher_replay_01b1a4b9ee6f_no_self_hold_revised_synthesis_review_and_single_gate(self):
        import re
        from synthesizer import SynthesisResult

        openai_draft = (
            '[IDLE_PATCH file="palace_gui.py" summary="OpenAI draft"]\n'
            "<<<TARGET\n"
            "x = 1\n"
            "===REPLACE\n"
            "x = 2\n"
            ">>>\n"
            "[/IDLE_PATCH]"
        )
        deepseek_draft = (
            '[IDLE_PATCH file="palace_gui.py" summary="DeepSeek draft"]\n'
            "<<<TARGET\n"
            "x = 1\n"
            "===REPLACE\n"
            "x = 3\n"
            ">>>\n"
            "[/IDLE_PATCH]"
        )
        gemini_revised = (
            '[IDLE_PATCH file="palace_gui.py" summary="Merged fixed patch"]\n'
            "<<<TARGET\n"
            "x = 1\n"
            "===REPLACE\n"
            "x = 4\n"
            ">>>\n"
            "[/IDLE_PATCH]"
        )

        # Sub-case A: Round 2 critique targets OpenAI's draft; revised synthesis triggers exact-diff review by critic & applies cleanly
        review_prompts: list[str] = []

        def _ds_fn(prompt: str) -> str:
            if "independent 2nd-AI Code Reviewer" in prompt:
                review_prompts.append(prompt)
                fp_m = re.search(r"SHA256-Fingerprint:\s*([0-9a-f]{12})", prompt, re.IGNORECASE)
                fp = fp_m.group(1) if fp_m else ""
                return f'[PATCH_REVIEW file="palace_gui.py" fingerprint="{fp}" verdict="CONFIRMED" reason="fixed both objections"]'
            return (
                f'[PATCH_REVIEW file="palace_gui.py" target="openai" verdict="HOLD" reason="auto-sets _idle_expanded"]\n'
                f"{deepseek_draft}"
            )

        reg_a = ProviderRegistry()
        reg_a.register("openai", _StubProvider("openai", lambda _p: openai_draft))
        reg_a.register("deepseek", _StubProvider("deepseek", _ds_fn))
        reg_a.register("gemini", _StubProvider("gemini", lambda _p: "Analyzed palace_gui.py sidebar layout."))

        class _SynthRevised:
            provider_name = "gemini"

            def __init__(self, txt: str):
                self._txt = txt

            def synthesize(self, question, results, **kwargs):
                return SynthesisResult(text=self._txt, provider_name="gemini", contributors=("openai", "deepseek", "gemini"))

        orch_a = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_a), synthesizer=_SynthRevised(f"Merged:\n\n{gemini_revised}"))
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", return_value=("Applied palace_gui.py", ["palace_gui.py"], "sidebar fix")) as mock_exec_a:
            res_a = orch_a.run("/autopatch fix sidebar collapse in palace_gui.py", include_memory=False, include_context=False, search_depth="none", max_rounds=2)

        mock_exec_a.assert_called_once()
        self.assertEqual(res_a.applied_autopatch_files, ["palace_gui.py"])
        self.assertEqual(len(review_prompts), 1)
        self.assertIn("PRIOR ROUND 2 OBJECTIONS TO VERIFY FIXED", review_prompts[0])
        self.assertIn("auto-sets _idle_expanded", review_prompts[0])

        # Sub-case B: Revised synthesis held by reviewer -> "build-ready" stripped, single gate banner (zero duplicates)
        def _ds_hold(prompt: str) -> str:
            if "independent 2nd-AI Code Reviewer" in prompt:
                return '[PATCH_REVIEW file="palace_gui.py" verdict="HOLD" reason="still needs non-selectable flag"]'
            return (
                f'[PATCH_REVIEW file="palace_gui.py" target="openai" verdict="HOLD" reason="auto-sets _idle_expanded"]\n'
                f"{deepseek_draft}"
            )

        reg_b = ProviderRegistry()
        reg_b.register("openai", _StubProvider("openai", lambda _p: openai_draft))
        reg_b.register("deepseek", _StubProvider("deepseek", _ds_hold))
        reg_b.register("gemini", _StubProvider("gemini", lambda _p: "Analyzed palace_gui.py sidebar layout."))

        orch_b = PalaceOrchestrator(
            _FakeMemory(),
            ProviderDispatcher(reg_b),
            synthesizer=_SynthRevised(f"Brett, here's the sidebar collapse patch set, build-ready.\n\n{gemini_revised}"),
        )
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Held patch must NOT run!")):
            res_b = orch_b.run("/autopatch fix sidebar collapse in palace_gui.py", include_memory=False, include_context=False, search_depth="none", max_rounds=2)

        self.assertEqual(res_b.applied_autopatch_files, [])
        self.assertNotIn("build-ready", res_b.synthesis.text.lower())
        self.assertEqual(res_b.synthesis.text.count("2-AI Patch Consensus Gate"), 1)
        self.assertNotIn("Held/rejected by: deepseek, openai", res_b.synthesis.text)

        # Sub-case C: Whitespace-only reflow of rejected OpenAI draft STILL binds Round 2 HOLD without post-synthesis override
        openai_ws_reflow = (
            '[IDLE_PATCH file="palace_gui.py" summary="OpenAI draft"]\n'
            "<<<TARGET\n"
            "  x = 1\n"
            "===REPLACE\n"
            "  x = 2\n"
            ">>>\n"
            "[/IDLE_PATCH]"
        )

        def _ds_no_post(prompt: str) -> str:
            if "independent 2nd-AI Code Reviewer" in prompt:
                raise AssertionError("Post-synthesis review must NOT override unchanged semantic diff HOLD!")
            return '[PATCH_REVIEW file="palace_gui.py" target="openai" verdict="HOLD" reason="unchanged buggy diff"]'

        reg_c = ProviderRegistry()
        reg_c.register("openai", _StubProvider("openai", lambda _p: openai_draft))
        reg_c.register("deepseek", _StubProvider("deepseek", _ds_no_post))
        reg_c.register("gemini", _StubProvider("gemini", lambda _p: "Reviewed."))

        orch_c = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_c), synthesizer=_SynthRevised(openai_ws_reflow))
        with patch("orchestrator._route_turn_with_ai", return_value=None), \
             patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Rejected diff must NOT execute!")):
            res_c = orch_c.run("/autopatch fix sidebar collapse in palace_gui.py", include_memory=False, include_context=False, search_depth="none", max_rounds=2)

        self.assertEqual(res_c.applied_autopatch_files, [])
        self.assertIn("2-AI Patch Consensus Gate", res_c.synthesis.text)

    def test_sidebar_antigravity_five_row_collapse_active_pin_and_toggle_guards(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from palace_gui import PalaceWindow, SIDEBAR_META_ROLE
        from session_store import SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = SessionStore(root / "sessions")
            p1 = store.create_project("BusyProj")
            proj_sids = []
            for idx in range(7):
                sid = store.create(project_id=p1)
                store.rename_from_question(sid, f"ProjChat {idx}")
                proj_sids.append(sid)

            store.select_project(None)
            idle_sids = [s["id"] for s in store.sessions if not s.get("project_id")]
            while len(idle_sids) < 8:
                sid = store.create(project_id="")
                store.rename_from_question(sid, f"IdleChat {len(idle_sids)}")
                idle_sids.append(sid)
            store.save()

            win = PalaceWindow(
                store=store,
                palace_factory=lambda ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry()), context_service=ctx),
                provider_states={"gemini": True},
                config_path=root / "palace_config.json",
            )
            try:
                win.show()
                app.processEvents()

                # 1) Default collapsed state: <= 5 per section + Show N More rows (plus temporary pin if active > 5)
                roles = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
                self.assertIn("idle_more_toggle", roles)
                self.assertIn(f"proj_more_toggle:{p1}", roles)
                # Switch active session to first idle session (which sits at row #0 in session_store or tail; select index 7 so an older one is active)
                ordered_idle = [s["id"] for s in store.sessions if not s.get("project_id") and not s.get("archived")]
                tail_sid = ordered_idle[-1]
                top_sid = ordered_idle[0]

                # Test with top_sid active -> exactly 5 idle rows + Show 3 More
                win.session_id = top_sid
                win.refresh_sessions()
                roles_top = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
                idle_hdr_idx = roles_top.index("proj:")
                idle_tog_idx = roles_top.index("idle_more_toggle")
                self.assertEqual(idle_tog_idx - idle_hdr_idx - 1, 5)
                self.assertEqual(win.session_list.item(idle_tog_idx).text(), "Show 3 More")
                tog_item = win.session_list.item(idle_tog_idx)
                self.assertFalse(bool(tog_item.flags() & Qt.ItemFlag.ItemIsSelectable))
                self.assertFalse(bool(tog_item.flags() & Qt.ItemFlag.ItemIsDragEnabled))
                self.assertFalse(bool(tog_item.flags() & Qt.ItemFlag.ItemIsDropEnabled))
                self.assertEqual(tog_item.data(SIDEBAR_META_ROLE).get("kind"), "more_toggle")

                # 2) Selecting an older hidden idle chat keeps it temporarily pinned right after #5 without flipping _idle_expanded
                win.session_id = tail_sid
                win.refresh_sessions()
                self.assertFalse(win._idle_expanded)
                roles_pin = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
                self.assertIn(tail_sid, roles_pin)
                pin_hdr_idx = roles_pin.index("proj:")
                pin_tog_idx = roles_pin.index("idle_more_toggle")
                self.assertEqual(pin_tog_idx - pin_hdr_idx - 1, 6)
                self.assertEqual(win.session_list.item(pin_tog_idx).text(), "Show 2 More")

                # 3) Clicking Show 2 More expands all 8 + Show Less; clicking again collapses back without snapping open
                win._on_sidebar_item_clicked(win.session_list.item(pin_tog_idx))
                self.assertTrue(win._idle_expanded)
                roles_exp = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
                exp_tog_idx = roles_exp.index("idle_more_toggle")
                self.assertEqual(exp_tog_idx - roles_exp.index("proj:") - 1, 8)
                self.assertEqual(win.session_list.item(exp_tog_idx).text(), "Show Less")

                win._on_sidebar_item_clicked(win.session_list.item(exp_tog_idx))
                self.assertFalse(win._idle_expanded)
                roles_col = [win.session_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(win.session_list.count())]
                self.assertIn(tail_sid, roles_col)
                self.assertEqual(win.session_list.item(roles_col.index("idle_more_toggle")).text(), "Show 2 More")

                # 4) Toggle rows are ignored by change_session and /autopatch is absent from UI slash menu tooltip
                prev_sid = win.session_id
                win.change_session(win.session_list.item(roles_col.index("idle_more_toggle")), None)
                self.assertEqual(win.session_id, prev_sid)
                self.assertNotIn("/autopatch", win.slash_cmd_btn.toolTip())
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()

    def test_fairybread_concerns_unclosed_patch_bom_mime_cost_cache_sidebar_persist_and_base_check(self):
        import attachment_service
        import catalog_sync
        import cost_service
        import idle_service
        import memory_service
        import palace_ouroboros
        from session_store import SessionStore
        from synthesizer import SynthesisResult

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1) Unclosed [IDLE_PATCH] followed by ⚡ [AUTOPATCH STAGED] matches & stages cleanly
            stg_dir = root / "staging"
            live_dir = root / "live"
            src_dir = root / "source_mirror"
            for d in (stg_dir, live_dir, src_dir):
                d.mkdir(parents=True, exist_ok=True)
            (stg_dir / "catalog_sync.py").write_text("x = 1\n", encoding="utf-8")
            (live_dir / "catalog_sync.py").write_text("x = 1\n", encoding="utf-8")
            (src_dir / "catalog_sync.py").write_text("x = 1\n", encoding="utf-8")

            unclosed_txt = (
                "Confirmed fix:\n\n"
                '[IDLE_PATCH file="catalog_sync.py" summary="Unclosed block"]\n'
                "<<<TARGET\n"
                "x = 1\n"
                "===REPLACE\n"
                "x = 2\n"
                ">>>\n\n"
                "⚡ [AUTOPATCH STAGED: REBOOT REQUIRED]"
            )

            def _fake_stage(_pfile, _tgt, _repl, **_kw):
                (stg_dir / "catalog_sync.py").write_text("x = 2\n", encoding="utf-8")
                return True, "compiled cleanly"

            with patch.object(palace_ouroboros, "SANDBOX_ROOT", root), \
                 patch.object(palace_ouroboros, "STAGING_DIR", stg_dir), \
                 patch.object(palace_ouroboros, "LIVE_DIR", live_dir), \
                 patch.object(palace_ouroboros, "SOURCE_REPO_DIR", src_dir), \
                 patch.object(palace_ouroboros, "sync_live_to_staging"), \
                 patch.object(palace_ouroboros, "stage_palace_replace", side_effect=_fake_stage):
                cleaned, applied, _sum = idle_service.execute_live_autopatches_in_text(
                    unclosed_txt,
                    author="test_unclosed",
                    notify_mailbox=False,
                )
            self.assertEqual(applied, ["catalog_sync.py"])
            self.assertNotIn("[IDLE_PATCH", cleaned)
            self.assertEqual((live_dir / "catalog_sync.py").read_text(encoding="utf-8"), "x = 2\n")

            # 2) memory_service SQLiteMemoryIndex.upsert invalidates _search_cache immediately
            mem_idx = memory_service.SQLiteMemoryIndex(root / "mem.db")
            mem_idx._search_cache[("stale", 5)] = (time.time() + 300, [{"id": "old"}])
            self.assertEqual(len(mem_idx._search_cache), 1)
            mem_idx.upsert("Fresh note", "Fresh body content for recall")
            self.assertEqual(len(mem_idx._search_cache), 0)

            # 3) catalog_sync._default_fetcher safely decodes UTF-8 BOM JSON
            class _BomResp:
                status = 200
                headers = {"ETag": '"v96"'}
                def read(self, _n=-1):
                    return b'\xef\xbb\xbf{"latest_app_version": "0.96g"}'
                def __enter__(self):
                    return self
                def __exit__(self, *_a):
                    return False

            with patch.object(catalog_sync.urllib_request, "urlopen", return_value=_BomResp()):
                st_code, payload, new_etag = catalog_sync._default_fetcher("https://example.com/cat.json", "", 5.0)
            self.assertEqual(st_code, 200)
            self.assertEqual(payload, {"latest_app_version": "0.96g"})
            self.assertEqual(new_etag, '"v96"')

            # 4) attachment_service detects true PNG container MIME even when named .jpg
            misnamed_jpg = root / "actually_png.jpg"
            misnamed_jpg.write_bytes(_make_sample_png_bytes(48, 48, 0xFF00AAFF))
            raw_bytes, detected_mime = attachment_service.prepare_image_bytes_for_vision_api(misnamed_jpg)
            self.assertEqual(detected_mime, "image/png")
            self.assertTrue(raw_bytes.startswith(b"\x89PNG"))

            # 5) cost_service._lookup_model_rates never goes stale on same-size key swaps
            orig_rates = dict(cost_service.MODEL_TOKEN_RATES_PER_1M)
            try:
                cost_service.MODEL_TOKEN_RATES_PER_1M.clear()
                cost_service.MODEL_TOKEN_RATES_PER_1M["alpha-1"] = (1.0, 2.0)
                self.assertEqual(cost_service._lookup_model_rates("openai", "alpha-1-pro"), (1.0, 2.0))
                cost_service.MODEL_TOKEN_RATES_PER_1M.clear()
                cost_service.MODEL_TOKEN_RATES_PER_1M["bravo-2"] = (3.5, 7.0)
                self.assertEqual(cost_service._lookup_model_rates("openai", "bravo-2-pro"), (3.5, 7.0))
            finally:
                cost_service.MODEL_TOKEN_RATES_PER_1M.clear()
                cost_service.MODEL_TOKEN_RATES_PER_1M.update(orig_rates)

            # 6) session_store persists deliberate sidebar expansion and prunes stale/deleted project IDs
            sess_dir = root / "sessions"
            sstore = SessionStore(sess_dir)
            p1 = sstore.create_project("KeepProj")
            sstore.data["sidebar_expanded_projects"] = [p1, "0" * 32]
            sstore.set_sidebar_expansion(idle_expanded=True, expanded_projects=[p1, "f" * 32])
            reloaded = SessionStore(sess_dir)
            idle_exp, proj_exp = reloaded.get_sidebar_expansion()
            self.assertTrue(idle_exp)
            self.assertEqual(proj_exp, {p1})
            reloaded.delete_project(p1)
            reloaded2 = SessionStore(sess_dir)
            idle_exp2, proj_exp2 = reloaded2.get_sidebar_expansion()
            self.assertTrue(idle_exp2)
            self.assertEqual(proj_exp2, set())

            # 7) Pre-apply base file integrity check holds patch if file changed on disk between review & apply
            base_f = live_dir / "palace_config.py"
            base_f.write_text("CONFIG_VER = 1\n", encoding="utf-8")
            patch_blk = (
                '[IDLE_PATCH file="palace_config.py" summary="Bump"]\n'
                "<<<TARGET\n"
                "CONFIG_VER = 1\n"
                "===REPLACE\n"
                "CONFIG_VER = 2\n"
                ">>>\n"
                "[/IDLE_PATCH]"
            )

            def _r2_confirm_and_mutate(prompt: str) -> str:
                if "participating in Round 2" in prompt:
                    base_f.write_text("CONFIG_VER = 99\n", encoding="utf-8")
                    return f'[PATCH_REVIEW file="palace_config.py" verdict="CONFIRMED" reason="looks good"]\n{patch_blk}'
                return patch_blk

            reg_base = ProviderRegistry()
            reg_base.register("gemini", _StubProvider("gemini", _r2_confirm_and_mutate))
            reg_base.register("openai", _StubProvider("openai", lambda _p: patch_blk))

            class _FakeSynthBase:
                provider_name = "gemini"
                def synthesize(self, question, results, **kwargs):
                    return SynthesisResult(text=patch_blk, provider_name="gemini", contributors=("gemini", "openai"))

            orch_base = PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(reg_base), synthesizer=_FakeSynthBase())
            with patch.object(palace_ouroboros, "LIVE_DIR", live_dir), \
                 patch("orchestrator._route_turn_with_ai", return_value=None), \
                 patch("idle_service.execute_live_autopatches_in_text", side_effect=AssertionError("Stale base file must NOT execute!")):
                res_base = orch_base.run(
                    "/autopatch bump version in palace_config.py",
                    include_memory=False,
                    include_context=False,
                    search_depth="none",
                    max_rounds=2,
                )
            self.assertEqual(res_base.applied_autopatch_files, [])
            self.assertIn("changed on disk between review and apply", res_base.synthesis.text)

    def test_lan_ollama_configured_providers_list_greyed_bar_and_single_profile_helper(self):
        import io
        import urllib.request
        from palace_config import (
            DEFAULT_AI_SQUADS,
            fetch_live_provider_models,
            is_local_or_lan_endpoint,
            save_provider_config,
        )
        from palace_gui import ManageAIsDialog, PalaceWindow
        from provider_loader import load_configured_providers
        from session_store import SessionStore

        # 1. LAN/local endpoint recognition + never-grey / never-dot active custom provider theming
        from palace_theme import NEUTRAL_GREY, provider_color, provider_icon

        self.assertTrue(is_local_or_lan_endpoint("ollama", ""))
        self.assertTrue(is_local_or_lan_endpoint("laptop_ollama", "http://192.168.0.182:11434/v1"))
        self.assertTrue(is_local_or_lan_endpoint("lan_lm", "http://10.0.0.12:1234/v1"))
        self.assertTrue(is_local_or_lan_endpoint("mdns_box", "http://laptop.local:11434/v1"))
        self.assertFalse(is_local_or_lan_endpoint("openai", "https://api.openai.com/v1"))
        self.assertNotIn("ollama", DEFAULT_AI_SQUADS["light_chat"].get("model_overrides", {}))
        self.assertEqual(provider_icon("laptop_ollama"), provider_icon("ollama"))
        self.assertNotEqual(provider_color("laptop_ollama").lower(), NEUTRAL_GREY.lower())
        self.assertNotEqual(provider_icon("custom_proxy_ai"), "•")
        self.assertNotEqual(provider_color("custom_proxy_ai").lower(), NEUTRAL_GREY.lower())

        # 2. Live fetch for LAN Ollama returns ONLY installed models (never polluted by uninstalled fallbacks)
        class _FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return False

            def read(self):
                return b'{"data":[{"id":"llama3.2:3b"}]}'

        with patch.object(urllib.request, "urlopen", return_value=_FakeResp()):
            lan_models = fetch_live_provider_models("laptop_ollama", "", "http://192.168.0.182:11434/v1")
        self.assertEqual(lan_models, ["llama3.2:3b"])

        # 3. Custom keyless LAN Ollama profile loads via provider_loader with api_key='local'
        class _EmptyCreds:
            def get_api_key(self, _name):
                return None

            def has_api_key(self, _name):
                return False

            def list_providers(self):
                return []

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            cfg = tmp_p / "palace_config.json"
            save_provider_config(
                "ollama",
                enabled=True,
                model="llama3.2",
                base_url="http://192.168.0.182:11434/v1",
                given_name="Laptop Ollama",
                config_path=cfg,
            )
            save_provider_config(
                "laptop_ollama",
                enabled=False,
                model="llama3.2:3b",
                base_url="http://192.168.0.182:11434/v1",
                given_name="Backup LAN",
                config_path=cfg,
            )
            loaded = load_configured_providers(
                _EmptyCreds(),
                {
                    "ollama": {"enabled": True, "model": "llama3.2:3b", "base_url": "http://192.168.0.182:11434/v1"},
                    "laptop_ollama": {"enabled": True, "model": "llama3.2:3b", "base_url": "http://192.168.0.182:11434/v1"},
                },
                config_path=cfg,
                include_local_cli=False,
            )
            self.assertIn("ollama", loaded)
            self.assertIn("laptop_ollama", loaded)

            # 4. ManageAIsDialog shows visible Configured AI Providers list, switches model on live fetch,
            #    and shows the Single AI Profiles empty-state helper instead of a blank void.
            app = QApplication.instance() or QApplication([])
            store = SessionStore(tmp_p)
            win = PalaceWindow(
                store=store,
                palace_factory=lambda _ctx: PalaceOrchestrator(_FakeMemory(), ProviderDispatcher(ProviderRegistry())),
                provider_states={"ollama": True, "laptop_ollama": False},
                config_path=cfg,
            )
            try:
                # Bottom bar shows custom given_name for Ollama and keeps disabled provider visible greyed out (Inactive, NOT Off)
                win._refresh_voice_bar_pills()
                self.assertIn("Laptop Ollama", win.provider_labels["ollama"].text())
                self.assertEqual(win.provider_details["laptop_ollama"]["status"], "Inactive")
                self.assertFalse(win.provider_labels["laptop_ollama"].isHidden())

                dlg = ManageAIsDialog(win, config_path=cfg, initial_page="AI Providers")
                try:
                    rows = [dlg.configured_providers_list.item(i).text() for i in range(dlg.configured_providers_list.count())]
                    self.assertTrue(any("Laptop Ollama" in r and "Local / LAN" in r and "Active" in r for r in rows), rows)
                    self.assertTrue(any("Backup LAN" in r and "Inactive" in r for r in rows), rows)

                    dlg._load_selected_provider("ollama")
                    dlg._apply_live_fetched_models("ollama", ["llama3.2:3b"], auto=False)
                    self.assertEqual(dlg.model_edit.text().strip(), "llama3.2:3b")

                    # Single AI Profiles empty helper is visible when no custom single-AI profiles exist
                    self.assertFalse(dlg.add_single_from_configured_btn.isHidden())
                finally:
                    dlg.close()
            finally:
                win._force_quit = True
                win.close()
                app.processEvents()

    def test_backup_restore_acceptance_progress_version_mismatch_and_report(self):
        import zipfile
        from backup_service import (
            create_full_backup_zip,
            format_restore_report_text,
            inspect_backup_zip,
            restore_full_backup_zip,
        )
        from setup_wizard import GuidedSetupWizardDialog

        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = Path(tmp)
            src_cfg = tmp_p / "src_config.json"
            src_cfg.write_text('{"providers":{"gemini":{"enabled":true}}}\n', encoding="utf-8")
            src_app = tmp_p / "src_app"
            src_app.mkdir()
            (src_app / "memory.db").write_bytes(b"sqlite-test-bytes")

            zip_fp = tmp_p / "fb_test_backup.zip"
            create_full_backup_zip(
                zip_fp,
                config_path=src_cfg,
                appdata_root=src_app,
                include_memory=True,
                include_settings=True,
                include_credentials=False,
            )

            # 1. Inspect matching version
            info_match = inspect_backup_zip(zip_fp)
            self.assertEqual(info_match.get("version_status"), "match")

            # 2. Simulate an older-version backup manifest and verify version mismatch detection
            older_zip = tmp_p / "fb_older_backup.zip"
            with zipfile.ZipFile(zip_fp, "r") as zin, zipfile.ZipFile(older_zip, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == "manifest.json":
                        m = json.loads(data.decode("utf-8"))
                        m["fairybread_version"] = "0.50a"
                        data = json.dumps(m, indent=2).encode("utf-8")
                    zout.writestr(item, data)

            info_old = inspect_backup_zip(older_zip)
            self.assertEqual(info_old.get("version_status"), "older_backup")
            self.assertIn("Version mismatch", info_old.get("version_note", ""))

            # 3. Restore emits progress_cb events and returns structured counts + report
            progress_events: list[tuple[int, int, str]] = []
            dst_cfg = tmp_p / "dst_config.json"
            dst_app = tmp_p / "dst_app"
            summary = restore_full_backup_zip(
                older_zip,
                config_path=dst_cfg,
                appdata_root=dst_app,
                restore_memory=True,
                restore_settings=True,
                restore_credentials=False,
                progress_cb=lambda c, t, s: progress_events.append((c, t, s)),
            )
            self.assertTrue(len(progress_events) >= 3)
            self.assertEqual(progress_events[-1][0], 100)
            self.assertEqual(summary.get("version_status"), "older_backup")
            self.assertGreaterEqual(summary.get("restored_memory_files", 0), 1)
            self.assertGreaterEqual(summary.get("restored_settings_files", 0), 1)
            report = format_restore_report_text(summary)
            self.assertIn("fb_older_backup.zip", report)
            self.assertIn("0.50a", report)
            self.assertIn("Memory, Chats & Files:", report)

            # 4. GuidedSetupWizardDialog shows acceptance banner, version mismatch banner, and progress bar
            app = QApplication.instance() or QApplication([])
            wiz_app = tmp_p / "wiz_app"
            wiz = GuidedSetupWizardDialog(None, config_path=dst_cfg, initial_page=3, appdata_root=wiz_app)
            try:
                wiz.load_backup_zip_for_restore(older_zip)
                self.assertIn("Backup archive accepted", wiz.restore_path_label.text())
                self.assertFalse(wiz.restore_version_banner.isHidden())
                self.assertIn("Version mismatch", wiz.restore_version_banner.text())
                wiz._execute_selective_restore()
                self.assertEqual(wiz.restore_progress_bar.value(), 100)
                self.assertIn("Restore Complete", wiz.restore_status_label.text())
            finally:
                wiz.close()
                app.processEvents()

    def test_anti_hallucination_evidence_gate_invariants_ollama_ctx_and_catalog_hardening(self):
        from catalog_sync import compare_versions, validate_catalog_payload
        from openai_provider import OpenAIProvider
        from orchestrator import (
            filter_ungrounded_audit_contributors,
            is_code_audit_turn,
            verify_bug_findings_against_disk,
        )
        from palace_config import format_invariants_prompt_block, load_project_invariants

        # 1. Design invariants load cleanly and preserve intentional post-release letter versioning (0.96f > 0.96)
        invs = load_project_invariants()
        self.assertTrue(any(x.get("id") == "post_release_letter_versioning" for x in invs))
        self.assertIn("post_release_letter_versioning", format_invariants_prompt_block())
        self.assertEqual(compare_versions("0.96f", "0.96"), 1)

        # 2. Deterministic Claim-to-Code Evidence Gate verifies real snippets, rejects fake snippets/symbols, and blocks invariant violations
        with tempfile.TemporaryDirectory() as tmp:
            live = Path(tmp)
            (live / "sample.py").write_text("def real_fn(x):\n    return x + 1\n", encoding="utf-8")
            (live / "catalog_sync.py").write_text("def parse_version_tuple(v):\n    return (0, 96, 0, 'f')\n", encoding="utf-8")

            good_and_bad = (
                '[BUG_FINDING file="sample.py" line_start=1 line_end=2 symbol="real_fn" summary="Real check"]\n'
                "<<<SNIPPET\n"
                "def real_fn(x):\n"
                "    return x + 1\n"
                ">>>\n"
                "[/BUG_FINDING]\n\n"
                '[BUG_FINDING file="sample.py" line_start=1 line_end=2 symbol="phantom_fn" summary="Hallucinated"]\n'
                "<<<SNIPPET\n"
                "def real_fn(x):\n"
                ">>>\n"
                "[/BUG_FINDING]\n\n"
                '[BUG_FINDING file="catalog_sync.py" line_start=1 line_end=2 symbol="parse_version_tuple" summary="Prerelease version ordering is inverted"]\n'
                "<<<SNIPPET\n"
                "def parse_version_tuple(v):\n"
                ">>>\n"
                "[/BUG_FINDING]"
            )
            res = verify_bug_findings_against_disk(good_and_bad, live, invariants=invs)
            self.assertEqual(len(res["verified"]), 1)
            self.assertEqual(len(res["rejected"]), 1)
            self.assertEqual(len(res["invariant_blocked"]), 1)

            # 3. Zero-tool-call generic filler provider is excluded when other peers inspected real code
            self.assertTrue(is_code_audit_turn("Bug hunting exercise again. Find more bugs in the code."))
            r_good = ProviderResult(
                provider_name="gemini",
                response=ProviderResponse(text=good_and_bad, model="gemini-4", provider="gemini"),
            )
            r_filler = ProviderResult(
                provider_name="laptop_ollama",
                response=ProviderResponse(text="This is the Fairybread documentation. Add more testing and security.", model="llama3.2:3b", provider="laptop_ollama"),
            )
            filtered, excluded, ledger = filter_ungrounded_audit_contributors(
                {"gemini": r_good, "laptop_ollama": r_filler},
                live_dir=live,
                invariants=invs,
            )
            self.assertIn("gemini", filtered)
            self.assertNotIn("laptop_ollama", filtered)
            self.assertEqual(excluded, ["laptop_ollama"])
            self.assertIn("INVARIANT-BLOCKED", ledger)
            self.assertIn("REJECTED", ledger)

        # 4. Ollama requests include expanded num_ctx=16384
        oai = OpenAIProvider(api_key="local", model="qwen3:8b", base_url="http://192.168.0.182:11434/v1", provider_name="laptop_ollama")
        kw, _ = oai._request_kwargs("qwen3:8b", "hello", None, "", [])
        self.assertEqual((kw.get("extra_body") or {}).get("options", {}).get("num_ctx"), 16384)

        # 5. catalog_sync hardening (#5-#10)
        self.assertEqual(validate_catalog_payload({}), {})
        self.assertEqual(validate_catalog_payload({"schema_version": True, "latest_app_version": "0.96g"}), {})
        self.assertEqual(validate_catalog_payload({"schema_version": 999, "latest_app_version": "0.96g"}), {})
        bad_host = validate_catalog_payload({
            "schema_version": 1,
            "latest_app_version": "0.96g",
            "download_url": "https://evil.example.com/malware.exe",
            "provider_catalog_updates": {"openai": {"suggested_models": ["gpt-6.2-sol", True, 123]}},
        })
        self.assertEqual(bad_host["download_url"], "")
        self.assertEqual(bad_host["provider_catalog_updates"]["openai"]["suggested_models"], ["gpt-6.2-sol"])

        # 6. Past-tense fake-apply / fake-reboot roleplay is caught and stripped cleanly
        from orchestrator import _contains_false_patch_execution_claim, _sanitize_false_patch_narration

        fake_roleplay = (
            "Done. I kept the scope to the three fixes we both agreed on, applied them cleanly, then hot rebooted. "
            "Startup came back healthy—no watchdog rollback, no missed heartbeat this time.\n\n"
            "The reboot is complete."
        )
        self.assertTrue(_contains_false_patch_execution_claim(fake_roleplay))
        sanitized = _sanitize_false_patch_narration(fake_roleplay)
        self.assertNotIn("applied them cleanly", sanitized.lower())
        self.assertNotIn("hot rebooted", sanitized.lower())
        self.assertNotIn("startup came back healthy", sanitized.lower())
        self.assertNotIn("reboot is complete", sanitized.lower())


if __name__ == "__main__":
    unittest.main()
