from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

from gemini_provider import (
    GeminiProvider,
    _is_retired_gemini_model_error,
    _resolve_retired_gemini_fallback,
)
from orchestrator import PalaceOrchestrator
from palace_config import (
    append_runtime_error_log,
    format_inline_provider_error,
    resolve_model_for_thinking_range,
    resolve_model_for_tier,
)
from provider_registry import ProviderRegistry
from providers import AIProvider, ProviderResponse
from synthesizer import PalaceSynthesizer


class _FakeGeminiError(RuntimeError):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class GeminiFallbackAndFailoverTests(unittest.TestCase):
    def test_retired_gemini_ladder_and_tiers_return_live_models(self):
        for tier in ("light", "intermediate", "heavy", "auto"):
            m = resolve_model_for_tier("gemini", tier, "Draw a release banner")
            self.assertNotIn("2.5", m)
            self.assertNotIn("2.0", m)
        for tick in range(1, 7):
            m, chosen, _short = resolve_model_for_thinking_range(
                "gemini", tick, tick, lock_single_model=True
            )
            self.assertEqual(chosen, tick)
            self.assertNotIn("2.5", m)
            self.assertNotIn("2.0", m)

    def test_retired_gemini_model_error_detection_and_mapping(self):
        err_404 = _FakeGeminiError(404, "models/gemini-2.5-flash is not found")
        self.assertTrue(_is_retired_gemini_model_error(err_404))
        self.assertEqual(_resolve_retired_gemini_fallback("gemini-2.5-flash"), "gemini-3.5-flash")
        self.assertEqual(_resolve_retired_gemini_fallback("gemini-2.5-pro"), "gemini-4-hydrogen")
        self.assertEqual(_resolve_retired_gemini_fallback("gemini-2.5-flash-lite"), "gemini-3.5-flash-lite")

    def test_stream_content_auto_retries_on_404_retired_model(self):
        provider = GeminiProvider("test-key", model="gemini-2.5-flash")
        seen_models: list[str] = []

        class _FakePart:
            def __init__(self, text: str):
                self.text = text
                self.thought = False

        class _FakeCandidate:
            def __init__(self, text: str, finish: str = "STOP"):
                self.content = SimpleNamespace(parts=[_FakePart(text)])
                self.finish_reason = finish

        class _FakeStream:
            def __init__(self, items):
                self._items = iter(items)

            def __iter__(self):
                return self

            def __next__(self):
                return next(self._items)

            def close(self):
                pass

        class _FakeModels:
            def generate_content_stream(self, **req):
                m = req["model"]
                seen_models.append(m)
                if m == "gemini-2.5-flash":
                    raise _FakeGeminiError(
                        404,
                        "404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model models/gemini-2.5-flash is no longer available to new users.'}}",
                    )
                return _FakeStream([
                    SimpleNamespace(
                        candidates=[_FakeCandidate("OK from 3.5", "STOP")],
                        usage_metadata=SimpleNamespace(prompt_token_count=5, candidates_token_count=3),
                    )
                ])

        fake_client = SimpleNamespace(models=_FakeModels())
        from streaming import AttemptAbortHandle
        from gemini_provider import _AttemptEvents

        handle = AttemptAbortHandle(attempt_id="test-gem-404")
        events = _AttemptEvents(handle)
        out = list(provider._stream_content(fake_client, "gemini-2.5-flash", "", "Reply OK", [], events))
        self.assertEqual(seen_models, ["gemini-2.5-flash", "gemini-3.5-flash"])
        self.assertEqual(provider.model, "gemini-3.5-flash")
        done_ev = [e for e in out if str(e.kind) == "StreamEventKind.DONE" or getattr(e.kind, "value", "") == "done"]
        self.assertTrue(done_ev)
        self.assertEqual(done_ev[-1].usage.get("model"), "gemini-3.5-flash")

    def test_blocking_mock_auto_retries_on_404_retired_model(self):
        seen_models: list[str] = []

        class _MockModels:
            def generate_content(self, model: str, contents, **kwargs):
                seen_models.append(model)
                if model == "gemini-2.5-pro":
                    raise _FakeGeminiError(404, "404 NOT_FOUND")
                return SimpleNamespace(text="Fallback Hydrogen OK", usage_metadata=None)

        provider = GeminiProvider("test-key", model="gemini-2.5-pro")
        provider.client = SimpleNamespace(models=_MockModels())
        resp = provider.generate("Hello")
        self.assertEqual(seen_models, ["gemini-2.5-pro", "gemini-4-hydrogen"])
        self.assertEqual(resp.model, "gemini-4-hydrogen")
        self.assertEqual(resp.text, "Fallback Hydrogen OK")

    def test_drawing_failover_strips_images_for_non_vision_and_uses_direct_fallback(self):
        class _DummyMem:
            def search(self, _q: str):
                return SimpleNamespace(succeeded=True, context="", error=None)

        class _RecordingFailProvider(AIProvider):
            def __init__(self, name: str, err: str | None = None, text: str = ""):
                self.name = name
                self.err = err
                self.text = text
                self.seen_images = []

            def generate(self, prompt: str, *, images=None, **_kw) -> ProviderResponse:
                self.seen_images.append(images)
                if self.err:
                    raise RuntimeError(self.err)
                return ProviderResponse(text=self.text, model=f"{self.name}-m", provider=self.name)

        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "fairy.png"
            img_path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            # Attach via [ATTACHED_FILE_META ...] tag resolved against uploaded_files dir
            q = 'Draw me a release banner\n[ATTACHED_FILE_META kind="image" name="fairy.png" stored="fairy.png"]'

            reg = ProviderRegistry()
            gem = _RecordingFailProvider("gemini", err="404 NOT_FOUND")
            oai = _RecordingFailProvider("openai", text="[PASS] — Deferring to Gemini.")
            ds = _RecordingFailProvider("deepseek", err="400 model rejected")
            reg.register("gemini", gem)
            reg.register("openai", oai)
            reg.register("deepseek", ds)

            synth = PalaceSynthesizer("palace_synth", _RecordingFailProvider("palace_synth", err="503"), fallback_providers={})
            orch = PalaceOrchestrator(_DummyMem(), __import__("dispatcher").ProviderDispatcher(reg), synthesizer=synth)

            with patch(
                "attachment_service.get_uploaded_files_dir",
                return_value=Path(td),
            ), patch(
                "palace_config.load_graphics_settings",
                return_value={"prompt_duo": ["gemini", "openai"], "prompt_duo_fallback": ["deepseek"], "pipeline_mode": "single_vision"},
            ), patch("palace_theme.prewarm_generated_images") as mock_prewarm:
                res = orch.run(q, provider_names=["gemini", "openai", "deepseek"], include_context=False, save_to_context=False)

            # OpenAI (vision-capable) received images, DeepSeek (non-vision) had images stripped
            self.assertEqual(len(oai.seen_images), 1)
            self.assertTrue(oai.seen_images[0])
            self.assertEqual(len(ds.seen_images), 1)
            self.assertIsNone(ds.seen_images[0])
            # Failover error from deepseek was preserved in provider_results instead of discarded
            self.assertIn("deepseek", res.provider_results)
            self.assertFalse(res.provider_results["deepseek"].succeeded)
            # Direct-render fallback produced a valid [GENERATE_IMAGE] tag and called prewarm with reference image
            self.assertIn("[GENERATE_IMAGE", res.final_answer or "")
            mock_prewarm.assert_called_once()
            self.assertTrue(mock_prewarm.call_args.kwargs.get("reference_image_paths"))

    def test_inline_error_formatting_and_runtime_error_log(self):
        raw_google = (
            "404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model models/gemini-2.5-flash "
            "is no longer available to new users. Please update your code to use models/gemini-3.5-flash-lite.', "
            "'status': 'NOT_FOUND'}}"
        )
        formatted = format_inline_provider_error(raw_google, max_len=160)
        self.assertIn("models/gemini-2.5-flash", formatted)
        self.assertLessEqual(len(formatted), 160)

        with tempfile.TemporaryDirectory() as td:
            lp = Path(td) / "runtime_errors.log"
            append_runtime_error_log("unit.test", "Gemini 404 verified", log_path=lp)
            txt = lp.read_text(encoding="utf-8")
            self.assertIn("[unit.test] Gemini 404 verified", txt)


if __name__ == "__main__":
    unittest.main()
