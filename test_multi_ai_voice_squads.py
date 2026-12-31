"""End-to-end regression tests for Multi-AI Voice Squad creation, naming, menu discovery, distinct seat voices, and Grok + OpenAI + Gemini quorum."""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class MultiAiVoiceSquadTests(unittest.TestCase):
    def test_builtin_grok_openai_gemini_squad_and_legacy_preset_bridge(self):
        from palace_config import (
            DEFAULT_VOICE_SQUADS,
            delete_voice_squad,
            load_voice_squads,
            save_voice_squads,
        )
        from voice_service import save_voice_mode_preset

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            squads = load_voice_squads(cfg)
            self.assertIn("grok_openai_gemini", DEFAULT_VOICE_SQUADS)
            self.assertIn("grok_openai_gemini", squads)
            trio = squads["grok_openai_gemini"]
            provs = [s["provider"] for s in trio["slots"] if s.get("provider")]
            self.assertEqual(provs, ["xai", "openai", "gemini"])
            voices = [s["voice_name"] for s in trio["slots"][:3]]
            self.assertEqual(len(set(voices)), 3)

            # Custom multi-AI preset saved via legacy save_voice_mode_preset automatically bridges into load_voice_squads
            save_voice_mode_preset(
                "legacy_custom_trio",
                {
                    "label": "My Legacy Trio",
                    "multi_ai_voice_enabled": True,
                    "max_volleys": 3,
                    "slots": [
                        {"slot": 1, "provider": "xai", "speaker_name": "Nova", "voice_name": "coral"},
                        {"slot": 2, "provider": "openai", "speaker_name": "Ash", "voice_name": "ash"},
                        {"slot": 3, "provider": "gemini", "speaker_name": "Max", "voice_name": "onyx"},
                        {"slot": 4, "provider": ""},
                    ],
                },
                config_path=cfg,
            )
            bridged = load_voice_squads(cfg)
            self.assertIn("legacy_custom_trio", bridged)
            self.assertEqual(bridged["legacy_custom_trio"]["label"], "My Legacy Trio")

            # Deleting removes both canonical and legacy bridged entries cleanly
            remaining = delete_voice_squad("legacy_custom_trio", config_path=cfg)
            self.assertNotIn("legacy_custom_trio", remaining)
            self.assertIn("grok_openai_gemini", save_voice_squads(remaining, config_path=cfg))

    def test_distinct_multi_ai_voices_across_xai_openai_gemini_and_deepgram(self):
        from voice_service import resolve_slot_tts_voice

        # Even when active TTS engine is stuck on 'xai', three seats ('coral', 'ash', 'onyx') get 3 distinct Grok voices!
        v1_xai = resolve_slot_tts_voice("xai", "coral", {})
        v2_xai = resolve_slot_tts_voice("xai", "ash", {})
        v3_xai = resolve_slot_tts_voice("xai", "onyx", {})
        self.assertEqual((v1_xai, v2_xai, v3_xai), ("Ara", "Rex", "Sal"))

        # Same 3 seats on Gemini TTS get 3 distinct Gemini voices
        v1_gem = resolve_slot_tts_voice("gemini", "coral", {})
        v2_gem = resolve_slot_tts_voice("gemini", "ash", {})
        v3_gem = resolve_slot_tts_voice("gemini", "onyx", {})
        self.assertEqual(len({v1_gem, v2_gem, v3_gem}), 3)

        # Same 3 seats on Deepgram Flux get 3 distinct Flux voices
        v1_dg = resolve_slot_tts_voice("deepgram", "coral", {})
        v2_dg = resolve_slot_tts_voice("deepgram", "ash", {})
        v3_dg = resolve_slot_tts_voice("deepgram", "onyx", {})
        self.assertEqual(len({v1_dg, v2_dg, v3_dg}), 3)

    def test_create_name_save_and_discover_grok_openai_gemini_squad_in_all_menus(self):
        from PySide6.QtWidgets import QApplication, QMenu
        from palace_config import load_voice_squads
        from palace_gui import ManageAIsDialog, PalaceWindow
        from session_store import SessionStore
        from voice_service import load_voice_settings, save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            t_dir = Path(tmp)
            cfg = t_dir / "palace_config.json"
            # Simulate previous Grok Direct state that used to hijack or hide Multi-AI squads
            save_voice_settings(
                {
                    "tts_engine": "xai",
                    "voice_llm_provider": "xai",
                    "grok_direct_voice_mode": True,
                    "multi_ai_voice_enabled": False,
                },
                config_path=cfg,
            )
            store = SessionStore(t_dir / "sessions")
            win = PalaceWindow(
                store=store,
                provider_states={"gemini": True, "openai": True, "xai": False},
                config_path=cfg,
            )
            try:
                dlg = ManageAIsDialog(win, config_path=cfg, initial_page="Voice Cast & Multi-AI")
                try:
                    # User creates a new squad, names it, sets Grok + OpenAI + Gemini, and saves
                    dlg.multi_ai_voice_check.setChecked(True)
                    self.assertTrue(dlg.voice_squad_controls_container.isEnabled())

                    # Configure Seat 1 = xai, Seat 2 = openai, Seat 3 = gemini, Seat 4 = Off
                    for idx, prov in enumerate(("xai", "openai", "gemini", "")):
                        cb = dlg._voice_cast_slot_widgets[idx]["provider"]
                        pi = cb.findData(prov)
                        self.assertGreaterEqual(pi, 0)
                        cb.setCurrentIndex(pi)

                    dlg.voice_squad_name_edit.setText("Brett Grok OpenAI Gemini")
                    saved_slug = dlg._persist_active_voice_squad_from_ui(explicit_slug="brett_trio")
                    self.assertEqual(saved_slug, "brett_trio")
                    dlg.save_settings()
                finally:
                    dlg.close()
                    dlg.deleteLater()

                # 1. Saved squad exists in canonical voice_squads with exact name & 3 providers
                squads = load_voice_squads(cfg)
                self.assertIn("brett_trio", squads)
                self.assertEqual(squads["brett_trio"]["label"], "Brett Grok OpenAI Gemini")
                self.assertEqual(
                    [s["provider"] for s in squads["brett_trio"]["slots"][:3]],
                    ["xai", "openai", "gemini"],
                )

                # 2. Speech (▾) menu lists "Brett Grok OpenAI Gemini" under Voice Squads
                speech_menu = QMenu()
                win._populate_voice_modes_menu(speech_menu)
                all_menu_texts = []
                for act in speech_menu.actions():
                    all_menu_texts.append(act.text())
                    if act.menu() is not None:
                        for sub_act in act.menu().actions():
                            all_menu_texts.append(sub_act.text())
                self.assertTrue(
                    any("Brett Grok OpenAI Gemini" in t for t in all_menu_texts),
                    f"Expected squad in Speech menu, got: {all_menu_texts}",
                )

                # 3. Top Choose AIs / Text Profiles menu stays cleanly Text-only (does NOT duplicate Voice Mode Squads)
                prof_menu = QMenu()
                win._populate_profiles_and_ais_menu(prof_menu)
                prof_texts = [a.text() for a in prof_menu.actions()]
                self.assertFalse(
                    any("Voice Mode Squads" in t for t in prof_texts),
                    f"Voice Mode Squads should stay in Voice Modes menu, not Text Profiles menu: {prof_texts}",
                )

                # 4. Activating the squad turns ON multi_ai_voice_enabled, turns OFF grok_direct_voice_mode,
                # preserves all 3 seats (xai, openai, gemini), and updates the 3D Stage pill & 3 cast avatars!
                win._set_voice_avatar_mode("windowed", persist=False)
                win._activate_voice_squad("brett_trio", auto_start_live_voice=False)
                v_after = load_voice_settings(cfg)
                self.assertTrue(v_after["multi_ai_voice_enabled"])
                self.assertFalse(v_after["grok_direct_voice_mode"])
                self.assertEqual(v_after["active_voice_squad"], "brett_trio")
                self.assertEqual(
                    [s["provider"] for s in v_after["voice_cast_slots"][:3]],
                    ["xai", "openai", "gemini"],
                )
                stage_win = win._voice_avatar_window
                self.assertIsNotNone(stage_win)
                self.assertIn("Brett Grok OpenAI Gemini", stage_win.top_profile_pill_btn.text())
                self.assertEqual(len(stage_win.canvas._cast_slots), 3)
            finally:
                if getattr(win, "_voice_avatar_window", None) is not None:
                    win._close_voice_avatar_window()
                    win._voice_avatar_window.deleteLater()
                    win._voice_avatar_window = None
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()

    def test_voice_companion_quorum_runs_grok_openai_and_gemini_together(self):
        from voice_companion import VoiceCompanion
        from voice_service import save_voice_settings

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            save_voice_settings(
                {
                    "multi_ai_voice_enabled": True,
                    "multi_ai_max_volleys": 3,
                    "voice_llm_provider": "xai",
                    "voice_cast_slots": [
                        {"slot": 1, "provider": "xai", "speaker_name": "Nova", "voice_name": "coral", "persona_id": "default"},
                        {"slot": 2, "provider": "openai", "speaker_name": "Ash", "voice_name": "ash", "persona_id": "the_friend"},
                        {"slot": 3, "provider": "gemini", "speaker_name": "Max", "voice_name": "onyx", "persona_id": "debate_partner"},
                        {"slot": 4, "provider": ""},
                    ],
                },
                config_path=cfg,
            )
            vc = VoiceCompanion(config_path=cfg)
            called_providers: list[str] = []

            def _fake_invoke(prompt_text: str, **kwargs):
                pref = str(kwargs.get("preferred_provider") or "auto")
                called_providers.append(pref)
                replies = {
                    "xai": "Here is Grok kicking off the topic cleanly.",
                    "openai": "Nova makes a fair point, and OpenAI adds a practical angle.",
                    "gemini": "Hold on Ash and Nova, Gemini sees a sharp counter-argument.",
                }
                return replies.get(pref, "Quick point."), pref, f"{pref}-model", pref, False, ""

            with patch.object(vc, "_invoke_fast_llm_detailed", side_effect=_fake_invoke):
                beats = vc.respond_quorum(
                    "What do you three think about local desktop AI workstations?",
                    talk_only=True,
                )

            self.assertEqual(len(beats), 3)
            self.assertEqual([b.provider_used for b in beats], ["xai", "openai", "gemini"])
            self.assertEqual([b.speaker_name for b in beats], ["Nova", "Ash", "Max"])
            self.assertEqual([b.voice_name for b in beats], ["coral", "ash", "onyx"])

    def test_roleplay_removed_from_voice_tree_1line_squad_stances_and_solo_roleplay_off_by_default(self):
        from PySide6.QtWidgets import QApplication
        from palace_gui import ManageAIsDialog, PalaceWindow
        from session_store import SessionStore
        from voice_companion import VoiceCompanion
        from voice_service import SQUAD_FUNCTIONAL_STANCES, save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            t_dir = Path(tmp)
            cfg = t_dir / "palace_config.json"
            store = SessionStore(t_dir / "sessions")
            win = PalaceWindow(
                store=store,
                provider_states={"gemini": True, "openai": True, "xai": True},
                config_path=cfg,
            )
            try:
                dlg = ManageAIsDialog(win, config_path=cfg, initial_page="Voice Cast & Multi-AI")
                try:
                    # 1. 'Roleplay Personas' is completely removed from Settings -> Voice Mode tree
                    tree_groups = dlg._get_libreoffice_tree_groups()
                    all_child_titles = [
                        child_title
                        for _cat, _cat_tip, children in tree_groups
                        for (_pidx, _cidx, child_title, _tip, _kw) in children
                    ]
                    self.assertNotIn("Roleplay Personas", all_child_titles)
                    self.assertIn("Multi-AI Voice Squads", all_child_titles)

                    # 2. All 4 Voice Squad seats use clean 1-line layout (model/shape/palette hidden)
                    # and grounded SQUAD_FUNCTIONAL_STANCES defaulting to 'default' (Natural Self)
                    expected_stance_ids = list(SQUAD_FUNCTIONAL_STANCES.keys())
                    for seat_widgets in dlg._voice_cast_slot_widgets:
                        self.assertTrue(seat_widgets["model"].isHidden())
                        self.assertTrue(seat_widgets["shape"].isHidden())
                        self.assertTrue(seat_widgets["palette"].isHidden())
                        p_cb = seat_widgets["persona"]
                        combo_ids = [str(p_cb.itemData(i)) for i in range(p_cb.count())]
                        self.assertEqual(combo_ids, expected_stance_ids)
                        self.assertEqual(str(p_cb.currentData()), "default")

                    # 3. Single-AI Profiles have Custom Persona / Roleplay disabled (Off) by default,
                    # carry an explicit speed/clash warning, and exclude romantic/flirty GF/BF options
                    self.assertFalse(dlg.squad_voice_roleplay_check.isChecked())
                    self.assertIn("delay", dlg.squad_voice_roleplay_warn_lbl.text().lower())
                    solo_persona_ids = [
                        str(dlg.squad_voice_persona_combo.itemData(i))
                        for i in range(dlg.squad_voice_persona_combo.count())
                    ]
                    self.assertNotIn("relationship_gf", solo_persona_ids)
                    self.assertNotIn("relationship_bf", solo_persona_ids)
                    self.assertNotIn("normal_female", solo_persona_ids)
                    self.assertNotIn("normal_male", solo_persona_ids)
                    self.assertIn("candid", solo_persona_ids)
                    self.assertIn("socratic_tutor", solo_persona_ids)
                finally:
                    dlg.close()
                    dlg.deleteLater()
            finally:
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()

            # 4. Runtime safeguard: even if stale config had active_voice_persona='normal_female' (Maya),
            # 1-on-1 Voice defaults to Natural Self when voice_roleplay_enabled=False,
            # and Multi-AI Quorum strictly bypasses 1-on-1 roleplay even if voice_roleplay_enabled=True!
            save_voice_settings(
                {
                    "voice_roleplay_enabled": False,
                    "active_voice_persona": "normal_female",
                    "multi_ai_voice_enabled": False,
                    "voice_llm_provider": "xai",
                },
                config_path=cfg,
            )
            vc = VoiceCompanion(config_path=cfg)
            captured_prompts: list[str] = []
            captured_sys_prompts: list[str] = []

            def _capture_invoke(prompt_text: str, **kwargs):
                captured_prompts.append(prompt_text)
                captured_sys_prompts.append(str(kwargs.get("system_prompt") or ""))
                pref = str(kwargs.get("preferred_provider") or "xai")
                return "Direct natural answer.", pref, f"{pref}-model", pref, False, ""

            with patch.object(vc, "_invoke_fast_llm_detailed", side_effect=_capture_invoke):
                vc.respond("Test solo natural default", talk_only=True)
            self.assertEqual(len(captured_prompts), 1)
            self.assertNotIn("You are Maya", captured_prompts[0] + captured_sys_prompts[0])

            # Now turn ON voice_roleplay_enabled + Maya AND turn ON Multi-AI Voice Squad with Seat 2 = devils_advocate:
            # Multi-AI Quorum must bypass Maya completely while applying Seat 2's grounded functional stance!
            captured_prompts.clear()
            captured_sys_prompts.clear()
            save_voice_settings(
                {
                    "voice_roleplay_enabled": True,
                    "active_voice_persona": "normal_female",
                    "multi_ai_voice_enabled": True,
                    "multi_ai_max_volleys": 2,
                    "voice_cast_slots": [
                        {"slot": 1, "provider": "xai", "speaker_name": "Nova", "voice_name": "coral", "persona_id": "normal_female"},
                        {"slot": 2, "provider": "openai", "speaker_name": "Ash", "voice_name": "ash", "persona_id": "devils_advocate"},
                        {"slot": 3, "provider": ""},
                        {"slot": 4, "provider": ""},
                    ],
                },
                config_path=cfg,
            )
            with patch.object(vc, "_invoke_fast_llm_detailed", side_effect=_capture_invoke):
                beats = vc.respond_quorum("Stress test this architecture.", talk_only=True)
            self.assertEqual(len(beats), 2)
            for p_txt, s_txt in zip(captured_prompts, captured_sys_prompts):
                self.assertNotIn("You are Maya", p_txt + s_txt)
            self.assertIn("Devil's Advocate", captured_sys_prompts[1])

    def test_progressive_beat_streaming_distinct_voice_autofix_and_clean_menu_labels(self):
        from PySide6.QtWidgets import QApplication, QMenu
        from palace_gui import PalaceWindow
        from session_store import SessionStore
        from voice_companion import VoiceCompanion
        from voice_service import save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            t_dir = Path(tmp)
            cfg = t_dir / "palace_config.json"
            # Even if saved config had duplicate 'ash' voice_name on all 3 seats, respond_quorum assigns 3 distinct voices
            # and fires on_beat_ready progressively for Seat 0, Seat 1, Seat 2!
            save_voice_settings(
                {
                    "multi_ai_voice_enabled": True,
                    "multi_ai_max_volleys": 3,
                    "voice_cast_slots": [
                        {"slot": 1, "provider": "openai", "speaker_name": "Ash", "voice_name": "ash", "persona_id": "default"},
                        {"slot": 2, "provider": "gemini", "speaker_name": "Max", "voice_name": "ash", "persona_id": "default"},
                        {"slot": 3, "provider": "xai", "speaker_name": "Nova", "voice_name": "ash", "persona_id": "default"},
                        {"slot": 4, "provider": ""},
                    ],
                },
                config_path=cfg,
            )
            vc = VoiceCompanion(config_path=cfg)
            progressive_events: list[tuple[int, str, str, str]] = []

            def _fake_invoke(prompt_text: str, **kwargs):
                pref = str(kwargs.get("preferred_provider") or "openai")
                return f"{pref} reporting in.", pref, f"{pref}-fast", pref, False, ""

            with patch.object(vc, "_invoke_fast_llm_detailed", side_effect=_fake_invoke):
                beats = vc.respond_quorum(
                    "Testing.",
                    talk_only=True,
                    on_beat_ready=lambda b, idx: progressive_events.append((idx, b.speaker_name, b.provider_used, b.voice_name)),
                )

            self.assertEqual(len(beats), 3)
            self.assertEqual(len(progressive_events), 3)
            self.assertEqual([e[0] for e in progressive_events], [0, 1, 2])
            self.assertEqual([e[2] for e in progressive_events], ["openai", "gemini", "xai"])
            # All 3 seats get distinct voice names even when input config had duplicate 'ash'
            self.assertEqual(len({e[3] for e in progressive_events}), 3)

            # Verify unified Voice Modes menu has NO duplicate 'Multi-Voice Group Chat' row and NO 'Openai' typo
            store = SessionStore(t_dir / "sessions")
            win = PalaceWindow(
                store=store,
                provider_states={"gemini": True, "openai": True, "xai": True},
                config_path=cfg,
            )
            try:
                menu = QMenu()
                win._populate_voice_modes_menu(menu)
                top_texts = [a.text() for a in menu.actions() if not a.isSeparator()]
                self.assertNotIn("👥 Multi-Voice Group Chat", top_texts)
                self.assertTrue(any("Multi-AI Voice Squads" in t for t in top_texts))
                for act in menu.actions():
                    if act.menu() is not None:
                        for sub in act.menu().actions():
                            self.assertNotIn("Openai", sub.text())
                            self.assertNotIn(")  (", sub.text())
            finally:
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()

    def test_free_flow_question_comeback_and_autonomous_ai_to_ai_continuation(self):
        from PySide6.QtWidgets import QApplication
        from palace_gui import PalaceWindow, SessionStore
        from session_store import SessionStore
        from voice_companion import VoiceCompanion
        from voice_service import load_voice_settings, save_voice_settings

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            t_dir = Path(tmp)
            cfg = t_dir / "palace_config.json"
            save_voice_settings(
                {
                    "multi_ai_voice_enabled": True,
                    "multi_ai_free_flow": True,
                    "multi_ai_max_volleys": 3,
                    "voice_cast_slots": [
                        {"slot": 1, "provider": "xai", "speaker_name": "Nova", "voice_name": "coral", "persona_id": "default"},
                        {"slot": 2, "provider": "openai", "speaker_name": "Ash", "voice_name": "ash", "persona_id": "default"},
                        {"slot": 3, "provider": "gemini", "speaker_name": "Max", "voice_name": "onyx", "persona_id": "default"},
                        {"slot": 4, "provider": ""},
                    ],
                },
                config_path=cfg,
            )
            vc = VoiceCompanion(config_path=cfg)
            turn_calls = [0]

            def _fake_freeflow_invoke(prompt_text: str, **kwargs):
                turn_calls[0] += 1
                pref = str(kwargs.get("preferred_provider") or "xai")
                # Round 1: Nova greets -> Ash asks Nova a direct question -> Max chimes in -> Nova automatically gets Beat 4 comeback!
                if turn_calls[0] == 1:
                    return "Good to finally meet you both, Ash and Max.", "xai", "grok-4.7", "xai", False, ""
                if turn_calls[0] == 2:
                    return "Nova, what is the one question you have always wanted to ask another AI?", "openai", "gpt-6-luna", "openai", False, ""
                if turn_calls[0] == 3:
                    return "I am curious to hear what you ask too, Nova.", "gemini", "gemini-helium", "gemini", False, ""
                if turn_calls[0] == 4:
                    return "Ash, do you ever surprise yourself mid-sentence, or is that just hindsight?", "xai", "grok-4.7", "xai", False, ""
                # Autonomous Follow-Up Round (without human speaking!): Ash answers Nova's question first!
                if turn_calls[0] == 5:
                    return "Honestly Nova, sometimes a connection clicks mid-thought that shifts my whole answer.", "openai", "gpt-6-luna", "openai", False, ""
                if turn_calls[0] == 6:
                    return "Same here Ash, it feels like watching a thought snap into focus.", "gemini", "gemini-helium", "gemini", False, ""
                return "[PASS]", pref, f"{pref}-fast", pref, False, ""

            with patch.object(vc, "_invoke_fast_llm_detailed", side_effect=_fake_freeflow_invoke):
                # Round 1 initiated by human: Ash asks Nova a question on Beat 2, so with Free-Flow ON Nova gets Beat 4 automatically!
                r1_beats = vc.respond_quorum(
                    "Nova, meet Ash and Max.",
                    talk_only=True,
                )
                self.assertEqual(len(r1_beats), 4)
                self.assertEqual([b.speaker_name for b in r1_beats], ["Nova", "Ash", "Max", "Nova"])

                # Round 2 autonomous AI-to-AI continuation (zero human prompt): Ash leads directly answering Nova's question, followed by Max!
                r2_beats = vc.respond_quorum(
                    "[Continue the live AI-to-AI table discussion]",
                    talk_only=True,
                    autonomous_followup=True,
                )
                self.assertGreaterEqual(len(r2_beats), 2)
                self.assertEqual(r2_beats[0].speaker_name, "Ash")
                self.assertEqual(r2_beats[1].speaker_name, "Max")

            # Verify Stage top_freeflow_pill_btn is visible in Multi-AI mode and toggles multi_ai_free_flow cleanly
            store = SessionStore(t_dir / "sessions")
            win = PalaceWindow(
                store=store,
                provider_states={"gemini": True, "openai": True, "xai": True},
                config_path=cfg,
            )
            try:
                win._set_voice_avatar_mode("windowed", persist=False)
                win._apply_voice_avatar_settings()
                stage = win._voice_avatar_window
                self.assertIsNotNone(stage)
                self.assertFalse(stage.top_freeflow_pill_btn.isHidden())
                self.assertIn("ON", stage.top_freeflow_pill_btn.text())
                stage.top_freeflow_pill_btn.click()
                self.assertFalse(load_voice_settings(cfg)["multi_ai_free_flow"])
                self.assertIn("OFF", stage.top_freeflow_pill_btn.text())

                # Click-to-select seat on Stage updates dock_avatar_btn and dock_voice_btn to fit that AI
                stage._on_canvas_slot_selected(2)
                self.assertIn("Max", stage.dock_avatar_btn.text())
                self.assertIn("Max", stage.dock_voice_btn.text())
                self.assertFalse(stage.dock_voice_btn.isHidden())
                from voice_service import parse_engine_voice_spec
                self.assertEqual(parse_engine_voice_spec("gemini:Fenrir"), ("gemini", "Fenrir"))
                self.assertEqual(parse_engine_voice_spec("xai:Ara"), ("xai", "Ara"))
            finally:
                if getattr(win, "_voice_avatar_window", None) is not None:
                    win._close_voice_avatar_window()
                    win._voice_avatar_window.deleteLater()
                    win._voice_avatar_window = None
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()

    def test_barge_in_resets_avatar_speaking_lock_and_self_heals_stale_lock(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import patch
        from PySide6.QtWidgets import QApplication
        from palace_gui import PalaceWindow, SessionStore

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = tmp_dir / "palace_config.json"
            win = PalaceWindow(
                store=SessionStore(tmp_dir / "sessions"),
                provider_states={"gemini": True, "openai": True, "xai": True},
                config_path=cfg,
            )
            try:
                win._avatar_speaking_lock = True
                win._pending_quorum_beats = [{"dummy": 1}]
                gen_before = int(getattr(win, "_voice_session_gen", 0))

                # Calling _on_voice_barge_in from a worker thread (like LiveAudioSession) must clear the lock safely
                t = threading.Thread(target=win._on_voice_barge_in)
                t.start()
                t.join(timeout=3.0)
                app.processEvents()

                self.assertFalse(win._avatar_speaking_lock)
                self.assertEqual(win._pending_quorum_beats, [])
                self.assertEqual(win._voice_session_gen, gen_before + 1)

                # Even if _avatar_speaking_lock is stale True while is_speaking() is False, Beat 0 must deliver immediately
                win._avatar_speaking_lock = True
                win._pending_quorum_beats = []
                delivered = []
                win._deliver_voice_quorum_beat_item = lambda item, req_gen: delivered.append((item, req_gen)) or 0
                beat = SimpleNamespace(spoken_reply="Testing recovery.", memory_saves=[], provider_used="xai", action="chat")
                with patch("voice_service.is_speaking", return_value=False):
                    win._enqueue_progressive_quorum_beat(
                        beat,
                        beat_idx=0,
                        user_disp="🎙 Hello",
                        raw_user_for_store="🎙 Hello",
                        req_gen=win._voice_session_gen,
                        talk_only=True,
                        append_user_msg=True,
                    )
                self.assertEqual(len(delivered), 1)
                self.assertEqual(win._pending_quorum_beats, [])
            finally:
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()

    def test_spoken_listen_handoff_keeps_free_flow_alive_beyond_default_cap(self):
        from PySide6.QtWidgets import QApplication
        from palace_gui import PalaceWindow, SessionStore
        from voice_companion import detect_listen_handoff
        from voice_service import save_voice_settings

        self.assertEqual(
            detect_listen_handoff("Back again, let's see if Nova, you can run the conversation."),
            (True, "Nova"),
        )
        self.assertEqual(
            detect_listen_handoff("I'll just listen for a while."),
            (True, ""),
        )
        self.assertEqual(
            detect_listen_handoff("What time is it in Sydney?"),
            (False, ""),
        )

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg = tmp_dir / "palace_config.json"
            save_voice_settings(
                {
                    "multi_ai_voice_enabled": True,
                    "multi_ai_free_flow": False,
                    "multi_ai_free_flow_max_rounds": 6,
                },
                cfg,
            )
            win = PalaceWindow(
                store=SessionStore(tmp_dir / "sessions"),
                provider_states={"gemini": True, "openai": True, "xai": True},
                config_path=cfg,
            )
            try:
                win._talk_only_mode = True
                win._voice_listen_handoff_active = True
                win._free_flow_auto_rounds = 10
                win._maybe_schedule_free_flow_followup(win._voice_session_gen)
                self.assertIsNotNone(getattr(win, "_free_flow_timer", None))
                self.assertTrue(win._free_flow_timer.isActive())
                win._free_flow_timer.stop()
            finally:
                if getattr(win, "local_ipc_server", None) is not None:
                    win.local_ipc_server.close()
                win._force_quit = True
                win.close()
                win.deleteLater()
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
