import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from idle_service import execute_sandbox_tool
from orchestrator import (
    PalaceOrchestrator,
    _execute_internal_agent_tools,
    _has_readonly_chain_tool_tag,
    _strip_fenced_code_blocks,
)
from providers import ProviderResponse
from repo_registry import inspect_local_repo, lookup_repos, scan_local_repos
from search_service import detect_organic_turn_intents, parse_turn_commands
from service_connectors import _build_service_request, call_service_connector
from workspace_tools import execute_readonly_workspace_tools_in_text


class _DummyMemory:
    def format_context(self, _question: str) -> str:
        return "Memory not included."


class _DummyDispatcher:
    def __init__(self, round1_map: dict[str, str], followup_map: dict[str, list[str]] | None = None):
        self.round1_map = dict(round1_map)
        self.followup_map = {k: list(v) for k, v in (followup_map or {}).items()}
        self.prompts: list[tuple[list[str], str]] = []

    def dispatch(self, prompt: str, provider_names=None, **_kwargs):
        targets = list(provider_names or self.round1_map.keys())
        self.prompts.append((targets, prompt))
        out = {}
        for p in targets:
            if len(targets) == 1 and p in self.followup_map and self.followup_map[p]:
                txt = self.followup_map[p].pop(0)
            else:
                txt = self.round1_map.get(p, "")
            from provider_result import ProviderResult
            out[p] = ProviderResult(
                provider_name=p,
                response=ProviderResponse(provider=p, model=f"{p}-test", text=txt),
                error=None,
            )
        return out


class RepoAndWorkspaceFixTests(unittest.TestCase):
    def test_review_only_prompt_does_not_set_self_code_change_intent(self):
        prompt = (
            "Review-only critique (do NOT apply patches): check Fairybread orchestrator.py "
            "and fix ideas in your report."
        )
        intents = detect_organic_turn_intents(prompt)
        self.assertFalse(intents["self_code_change_intent"])
        self.assertFalse(intents["auto_approved"])

    def test_turn1_nfomaker_prompt_does_not_promote_to_autopatch(self):
        q = (
            "NFO Maker on my local store and in Git. It has a problem. Some TV shows in batch "
            "do not auto load correctly. That is not normally a problem but TYPE column is not "
            "editable and it needs to be. Take a look at this, find a solution and also look for "
            "other improvements to better workflow. Also make sure Fairybread can use this tool when asked."
        )
        disp = _DummyDispatcher({"openai": "We should inspect NfoMaker first."})
        orch = PalaceOrchestrator(_DummyMemory(), disp)
        with patch("access_policy.load_access_permissions", return_value={
            "permission_mode": "turbo",
            "write_exclusions": [],
            "allow_workspace_writes": True,
            "allow_shell_commands": True,
            "allow_self_patch": True,
        }):
            res = orch.run(q, provider_names=["openai"], include_memory=False, include_context=False, max_rounds=1)
        self.assertNotIn("[OPERATOR /AUTOPATCH DIRECTIVE ACTIVE]", res.prompt)

    def test_palace_patch_mentioning_nfomaker_still_allows_self_code_intent(self):
        q_non_explicit = "Fix orchestrator.py so Fairybread loads NfoMaker cleanly."
        self.assertFalse(detect_organic_turn_intents(q_non_explicit)["self_code_change_intent"])
        q = "/autopatch Fix orchestrator.py so Fairybread loads NfoMaker cleanly."
        intents = detect_organic_turn_intents(q)
        self.assertTrue(intents["self_code_change_intent"])
        disp = _DummyDispatcher({"openai": "Checking orchestrator.py."})
        orch = PalaceOrchestrator(_DummyMemory(), disp)
        with patch("access_policy.load_access_permissions", return_value={
            "permission_mode": "turbo",
            "write_exclusions": [],
            "allow_workspace_writes": True,
            "allow_shell_commands": True,
            "allow_self_patch": True,
        }):
            res = orch.run(q, provider_names=["openai"], include_memory=False, include_context=False, max_rounds=1)
        self.assertIn("[OPERATOR /AUTOPATCH DIRECTIVE ACTIVE]", res.prompt)

    def test_mid_sentence_autopatch_and_ambiguity_rule(self):
        c1 = parse_turn_commands("discussing /autopatch misfires in a message", "default")
        self.assertFalse(c1["autopatch"])
        self.assertFalse(c1["self_code_change_intent"])
        c2 = parse_turn_commands("/autopatch fix the button", "default")
        self.assertTrue(c2["autopatch"])
        self.assertTrue(c2["self_code_change_intent"])
        disp = _DummyDispatcher({"openai": "Done."})
        orch = PalaceOrchestrator(_DummyMemory(), disp)
        res = orch.run("What should I pick?", provider_names=["openai"], include_memory=False, include_context=False, max_rounds=1)
        self.assertIn("Refine Ambiguous Requests", res.prompt)

    def test_placeholder_paths_rejected_by_workspace_tools(self):
        res1 = execute_readonly_workspace_tools_in_text('[FILE_LIST path="..."]')
        self.assertIn("Placeholder path", res1)
        res2 = execute_readonly_workspace_tools_in_text('[FILE_READ path="<absolute-path>" start=1 end=50]')
        self.assertIn("Placeholder path", res2)

    def test_idle_service_not_found_points_to_workspace_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            sb = Path(tmp)
            sm = sb / "source_mirror"
            sm.mkdir()
            (sm / "dummy.py").write_text("x = 1\n", encoding="utf-8")
            msg_read = execute_sandbox_tool("read_source_file", file_arg="Batch.cs", sandbox_root=sb)
            self.assertIn("source_mirror", msg_read)
            self.assertIn("[FILE_LIST", msg_read)
            self.assertIn("[FILE_READ", msg_read)
            msg_search = execute_sandbox_tool("search_source_code", query_arg="Batch.cs", sandbox_root=sb)
            self.assertIn("[FILE_LIST", msg_search)

    def test_tokenized_lookup_repos_and_inspect_local_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "test_mem.db"
            scan_local_repos(roots=[r"E:\Visual_studio"], db_path=db)
            self.assertEqual([r["repo_name"] for r in lookup_repos("nfo maker github", db_path=db)], ["NfoMaker"])
            self.assertEqual([r["repo_name"] for r in lookup_repos("NfoMaker Batch.cs", db_path=db)], ["NfoMaker"])
            inspected = inspect_local_repo("NfoMaker", include_remote=False, db_path=db)
            self.assertIn("Repo: NfoMaker", inspected)
            self.assertIn("Batch.cs", inspected)
            self.assertIn("NfoMaker.cs", inspected)

    def test_inspect_local_repo_blocks_m_drive(self):
        with patch("repo_registry.lookup_repos", return_value=[{
            "repo_name": "Secret",
            "local_path": r"M:\BACK_UP E DRIVE\Secret",
            "git_remotes": {},
            "current_branch": "main",
            "ownership": "owned",
        }]):
            with self.assertRaises(PermissionError):
                inspect_local_repo("Secret")

    def test_service_connectors_allows_anon_github_get_and_blocks_post(self):
        with patch("service_connectors.CredentialStore") as mock_cs_cls:
            mock_cs_cls.return_value.get_api_key.return_value = ""
            req = _build_service_request("github", method="GET", path="/repos/bm069au/nfo-maker")
            self.assertEqual(req.get_method(), "GET")
            self.assertNotIn("Authorization", req.headers)
            with self.assertRaises(ValueError):
                _build_service_request("github", method="POST", path="/repos/bm069au/nfo-maker/issues")

    def test_hop2_chaining_detects_file_read_and_ignores_fenced_examples(self):
        fenced_only = "Example:\n```text\n[FILE_READ path=\"E:\\Visual_studio\\NfoMaker\\Batch.cs\"]\n```"
        self.assertEqual(_strip_fenced_code_blocks(fenced_only).strip(), "Example:")
        self.assertFalse(_has_readonly_chain_tool_tag(fenced_only))
        real_call = '[FILE_READ path="E:\\Visual_studio\\NfoMaker\\Batch.cs" start=1 end=20]'
        self.assertTrue(_has_readonly_chain_tool_tag(real_call))

    def test_orchestrator_chains_file_list_to_file_read_in_hop2(self):
        disp = _DummyDispatcher(
            round1_map={"openai": '[FILE_LIST path="E:\\Visual_studio\\NfoMaker"]'},
            followup_map={
                "openai": [
                    '[FILE_READ path="E:\\Visual_studio\\NfoMaker\\Batch.cs" start=1 end=25]',
                    "Verified Batch.cs lines 1-25.",
                ]
            },
        )
        orch = PalaceOrchestrator(_DummyMemory(), disp)
        res = orch.run("Inspect Batch.cs in NfoMaker", provider_names=["openai"], include_memory=False, include_context=False, max_rounds=1)
        self.assertIn("Verified Batch.cs", res.provider_results["openai"].response.text)
        # Ensure Hop 2 actually sent Batch.cs contents to the model
        combined_prompts = "\n".join(p for _, p in disp.prompts)
        self.assertIn("FILE_READ", combined_prompts)
        self.assertIn("Batch.cs", combined_prompts)
        self.assertIn("using System", combined_prompts)


    def test_stage2_schema_and_migration_idempotent(self):
        from palace_config import _normalize_squad_entry, migrate_legacy_text_sliders_from_voice, _read_raw_config
        import json
        s1 = _normalize_squad_entry("solo_test", {"label": "Solo", "providers": ["gemini"], "deliberate": False, "deliberation_rounds": 4})
        self.assertEqual(s1["profile_kind"], "single")
        self.assertEqual(s1["deliberation_rounds"], 1)
        self.assertFalse(s1["deliberate"])
        s2 = _normalize_squad_entry("squad_test", {"label": "Squad", "providers": ["gemini", "openai"], "thinking_min_tick": 2, "thinking_max_tick": 6, "deliberation_rounds": 0, "context_depth": "unlimited"})
        self.assertEqual(s2["profile_kind"], "squad")
        self.assertEqual(s2["deliberation_rounds"], 0)
        self.assertTrue(s2["deliberate"])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            cfg.write_text(json.dumps({
                "voice_settings": {
                    "voice_min_thinking_tick": 4,
                    "voice_max_thinking_tick": 6,
                    "voice_lock_single_model": False,
                    "voice_memory_depth": "unlimited",
                    "voice_memory_palace_access": True,
                    "voice_user_profile_access": False,
                },
                "agent_defaults": {},
            }), encoding="utf-8")
            self.assertTrue(migrate_legacy_text_sliders_from_voice(cfg))
            self.assertFalse(migrate_legacy_text_sliders_from_voice(cfg))
            ad = _read_raw_config(cfg)["agent_defaults"]
            self.assertEqual(ad["text_thinking_min_tick"], 4)
            self.assertEqual(ad["text_thinking_max_tick"], 6)
            self.assertEqual(ad["text_default_context_depth"], "unlimited")
            self.assertFalse(ad["text_use_user_profile"])

    def test_stage4_option_a_tree_and_voice_text_separation(self):
        import os
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        import palace_gui

        _app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "palace_config.json"
            dlg = palace_gui.ManageAIsDialog(config_path=cfg, initial_page="Single AI Profiles")
            groups = [g[0] for g in dlg._get_libreoffice_tree_groups()]
            self.assertEqual(
                groups,
                ["General", "AI Providers", "Text Mode", "Voice Mode", "Apps & Connectors", "Image Engine", "Memory Palace", "Experimental Mode"],
            )
            dlg._select_profiles_submode(0)
            single_keys = [dlg.squad_list_widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dlg.squad_list_widget.count())]
            self.assertTrue(all(not str(k).startswith("voice") for k in single_keys))
            self.assertTrue(dlg.squad_rounds_row_widget.isHidden())
            dlg._select_profiles_submode(1)
            squad_keys = [dlg.squad_list_widget.item(i).data(Qt.ItemDataRole.UserRole) for i in range(dlg.squad_list_widget.count())]
            self.assertTrue(all(not str(k).startswith("voice") for k in squad_keys))
            self.assertFalse(dlg.squad_rounds_row_widget.isHidden())
            dlg._select_voice_subpage(3)
            self.assertEqual(dlg.voice_sub_pages.currentIndex(), 3)
            dlg._select_voice_subpage(5)
            self.assertEqual(dlg.voice_sub_pages.currentIndex(), 5)
            dlg.close()


if __name__ == "__main__":
    unittest.main()
