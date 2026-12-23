"""First-Run & Re-Runnable Guided Setup Wizard, Selective Backup Restore, and 3-Layer Spend Dashboard."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
from typing import Any
import webbrowser

import ctypes
import json
import subprocess
import urllib.request

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from cost_service import (
    ConversationCostLedger,
    GlobalBillingLedger,
    format_usd_compact,
    get_global_billing_ledger,
)
from credential_store import CredentialStore
from palace_config import (
    CONFIG_PATH,
    OPENROUTER_PRESET_TIERS,
    PROVIDER_CATALOG,
    load_openrouter_hub_settings,
    load_provider_configs,
    save_openrouter_hub_settings,
    save_personalization_settings,
    save_provider_config,
    save_ui_settings,
)


def _style_wizard_card(card: QFrame, obj_name: str, lay=None, pad_h: int = 14, pad_v: int = 12) -> QFrame:
    """Apply scoped QFrame styling so child QLabels never inherit card borders."""
    card.setObjectName(obj_name)
    card.setStyleSheet(
        f"QFrame#{obj_name} {{ background:#131720; border:1px solid #262c3a; border-radius:10px; }}"
    )
    if lay is not None:
        lay.setContentsMargins(pad_h, pad_v, pad_h, pad_v)
    return card


def _make_scrolled_page() -> tuple[QScrollArea, QWidget, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    inner = QWidget()
    lay = QVBoxLayout(inner)
    lay.setContentsMargins(16, 14, 16, 16)
    lay.setSpacing(12)
    scroll.setWidget(inner)
    return scroll, inner, lay


def recommend_setup_plan(
    needs: set[str] | list[str],
    voice_pref: str = "best_deepgram",
    tone_pref: str = "warm",
    billing_pref: str = "openrouter_one_bill",
    budget_pref: str = "balanced",
) -> dict[str, Any]:
    """Compute a concrete, plain-English Fairybread key checklist & config patches from questionnaire answers."""
    norm_needs = {str(n).strip().lower() for n in (needs or set()) if str(n).strip()}
    if not norm_needs:
        norm_needs = {"chat"}
    if "everything" in norm_needs:
        norm_needs.update({"chat", "writing", "learning", "simple_code", "complex_code", "images", "everything"})

    v_pref = (voice_pref or "best_deepgram").strip().lower()
    if v_pref not in {"best_deepgram", "builtin_openrouter", "free_windows"}:
        v_pref = "best_deepgram"

    t_pref = (tone_pref or "warm").strip().lower()
    if t_pref not in {"warm", "balanced", "direct"}:
        t_pref = "warm"

    b_pref = (billing_pref or "openrouter_one_bill").strip().lower()
    if b_pref not in {"openrouter_one_bill", "direct_keys"}:
        b_pref = "openrouter_one_bill"

    bud_pref = (budget_pref or "balanced").strip().lower()
    if bud_pref not in OPENROUTER_PRESET_TIERS:
        bud_pref = "balanced"

    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _add_provider_item(prov_id: str, *, subtitle: str, optional: bool = False, supports_balance: bool = False) -> None:
        pid = prov_id.strip().lower()
        if pid in seen_ids:
            return
        seen_ids.add(pid)
        cat = PROVIDER_CATALOG.get(pid, {})
        items.append({
            "id": pid,
            "title": str(cat.get("display_name") or pid.title()),
            "subtitle": subtitle,
            "url": str(cat.get("key_url") or "https://openrouter.ai/settings/keys"),
            "kind": "provider",
            "credential_key": pid,
            "optional": bool(optional),
            "supports_balance": bool(supports_balance),
            "default_model": str(cat.get("default_model") or ""),
            "default_base_url": str(cat.get("default_base_url") or ""),
        })

    def _add_voice_item(eng_id: str, *, title: str, subtitle: str, url: str, optional: bool = False, supports_balance: bool = False) -> None:
        eid = eng_id.strip().lower()
        if eid in seen_ids:
            return
        seen_ids.add(eid)
        items.append({
            "id": eid,
            "title": title,
            "subtitle": subtitle,
            "url": url,
            "kind": "voice",
            "credential_key": eid,
            "optional": bool(optional),
            "supports_balance": bool(supports_balance),
            "default_model": "",
            "default_base_url": "",
        })

    if b_pref == "openrouter_one_bill":
        _add_provider_item(
            "openrouter",
            subtitle=(
                f"One prepaid wallet powers Claude, Gemini, GPT, DeepSeek, Qwen, Mistral & Image Fallback "
                f"({bud_pref.title()} tier preset · strict top-up balance, zero auto-overage)."
            ),
            optional=False,
            supports_balance=True,
        )
        if v_pref == "best_deepgram":
            _add_voice_item(
                "deepgram",
                title="Deepgram Voice (Flux + Aura-2 — Best Spoken Experience)",
                subtitle="Powers natural real-time speech-to-text & 89 expressive voices (~$0.025–$0.03/1k chars; $200 free starter credit).",
                url="https://console.deepgram.com/",
                optional=False,
                supports_balance=True,
            )
        if "images" in norm_needs or "everything" in norm_needs:
            _add_provider_item(
                "gemini",
                subtitle="Optional native Google Imagen 3/4 renderer (Free tier via Google AI Studio; OpenRouter image fallback works even without it).",
                optional=True,
                supports_balance=False,
            )
    else:
        # Direct BYOK keys tailored to selected needs
        _add_provider_item(
            "gemini",
            subtitle="Fast multimodal reasoning, search grounding & native Imagen picture creation (Free tier or pay-as-you-go).",
            optional=False,
        )
        _add_provider_item(
            "openai",
            subtitle="Conversational clarity, writing, and visual composition + optional GPT-4o-mini neural TTS.",
            optional=False,
        )
        if any(k in norm_needs for k in ("writing", "learning", "chat", "complex_code", "everything")):
            _add_provider_item(
                "anthropic",
                subtitle="Claude Sonnet — warm natural prose, university writing & high-EQ dialogue.",
                optional=("everything" not in norm_needs and "writing" not in norm_needs),
            )
        if any(k in norm_needs for k in ("simple_code", "complex_code", "everything")):
            _add_provider_item(
                "deepseek",
                subtitle="High-value coding, debugging & architecture specialist (prepaid top-up wallet).",
                optional=False,
            )
            _add_provider_item(
                "mistral",
                subtitle="Codestral specialist for crisp refactors and syntax review (Pro/Teams monthly API allowance or prepaid pay-as-you-go credits; Free API ends Jan 1, 2027).",
                optional=("complex_code" not in norm_needs and "everything" not in norm_needs),
            )
        if "everything" in norm_needs:
            _add_provider_item(
                "qwen",
                subtitle="Qwen via DeepInfra — analytical decomposition & code critique.",
                optional=True,
            )
            _add_provider_item(
                "cohere",
                subtitle="Cohere Command — Free Trial tier key great for zero-cost local memory fast-recall.",
                optional=True,
            )
            _add_provider_item(
                "openrouter",
                subtitle="Optional OpenRouter hub key for 300+ extra roleplay, coding & fallback models on 1 prepaid wallet.",
                optional=True,
                supports_balance=True,
            )
        if v_pref == "best_deepgram":
            _add_voice_item(
                "deepgram",
                title="Deepgram Voice (Flux + Aura-2 — Best Spoken Experience)",
                subtitle="Powers natural real-time speech-to-text & 89 expressive voices (~$0.025–$0.03/1k chars; $200 free starter credit).",
                url="https://console.deepgram.com/",
                optional=False,
                supports_balance=True,
            )
        elif v_pref == "builtin_openrouter":
            _add_provider_item(
                "openrouter",
                subtitle="OpenRouter Audio (gpt-audio-mini) — good built-in voice TTS/STT on 1 wallet.",
                optional=False,
                supports_balance=True,
            )

    if v_pref == "best_deepgram":
        voice_patch: dict[str, Any] = {
            "tts_engine": "deepgram",
            "tts_fallback_engine": "openrouter" if b_pref == "openrouter_one_bill" else "auto",
            "deepgram_voice_name": "flux-sienna-en",
        }
    elif v_pref == "builtin_openrouter":
        voice_patch = {
            "tts_engine": "openrouter",
            "tts_fallback_engine": "system",
        }
    else:
        voice_patch = {
            "tts_engine": "system",
            "tts_fallback_engine": "none",
        }

    if t_pref == "warm":
        pers_patch = {
            "base_style": "Friendly",
            "warmth": "More",
            "enthusiasm": "Default",
        }
    elif t_pref == "direct":
        pers_patch = {
            "base_style": "Candid & Direct (No Flattery)",
            "warmth": "Less",
            "enthusiasm": "Less",
        }
    else:
        pers_patch = {
            "base_style": "Friendly",
            "warmth": "Default",
            "enthusiasm": "Less",
        }

    hub_patch = {
        "auto_fill_seats": (b_pref == "openrouter_one_bill"),
        "tier": bud_pref,
        "enable_image_fallback": True,
        "enable_audio_fallback": True,
    }

    return {
        "needs": sorted(norm_needs),
        "voice_pref": v_pref,
        "tone_pref": t_pref,
        "billing_pref": b_pref,
        "openrouter_tier": bud_pref,
        "auto_fill_seats": (b_pref == "openrouter_one_bill"),
        "required_items": items,
        "voice_settings_patch": voice_patch,
        "personalization_patch": pers_patch,
        "hub_settings_patch": hub_patch,
    }


class GuidedSetupWizardDialog(QDialog):
    """Non-destructive 4-page Guided Setup & Selective Backup Restore Wizard."""

    def __init__(
        self,
        parent=None,
        *,
        config_path: Path = CONFIG_PATH,
        credential_store: CredentialStore | None = None,
        initial_page: int = 0,
        appdata_root: Path | None = None,
    ):
        super().__init__(parent)
        self.config_path = Path(config_path)
        self.appdata_root = Path(appdata_root) if appdata_root is not None else None
        self.credential_store = credential_store or CredentialStore()
        self.open_manual_requested = False
        self.restored_anything = False
        self._restored_keys_any = False
        self._current_plan: dict[str, Any] = {}
        self._checklist_widgets: list[dict[str, Any]] = []
        self._selected_zip_path: Path | None = None
        self._zip_info: dict[str, Any] = {}

        self.setWindowTitle("Fairybread — Guided Setup & Restore Wizard")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowTitleHint, True)
        self.setWindowFlag(Qt.WindowType.WindowSystemMenuHint, True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, False)
        self.resize(900, 680)
        self.setMinimumSize(780, 560)
        self.setStyleSheet(
            "QDialog { background:#0d1117; color:#e6edf3; } "
            "QLabel { color:#e6edf3; } "
            "QLineEdit { background:#0b0f17; color:#f0f6fc; border:1px solid #2b313e; border-radius:6px; padding:6px 10px; } "
            "QPushButton { background:#161b22; color:#e6edf3; border:1px solid #30363d; border-radius:6px; padding:6px 12px; font-weight:600; } "
            "QPushButton:hover { border-color:#58a6ff; background:#1f2735; } "
            "QCheckBox, QRadioButton { color:#e6edf3; spacing:8px; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(8)

        self.pages_stack = QStackedWidget()
        root.addWidget(self.pages_stack, 1)

        self._build_page0_welcome()
        self._build_page1_questionnaire()
        self._build_page2_checklist()
        self._build_page3_restore()
        self._build_page4_local_ai()
        self._build_page5_profiles_squads()
        self._build_page6_voice_memory_safety()

        eff_page = max(0, min(6, int(initial_page or 0)))
        self.pages_stack.setCurrentIndex(eff_page)

    # ------------------------------------------------------------------ Page 0: Welcome
    def _build_page0_welcome(self):
        scroll, _, lay = _make_scrolled_page()

        title = QLabel("Welcome to Fairybread")
        title.setStyleSheet("font-size:20px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(title)

        sub = QLabel(
            "Everything runs locally on your PC with zero subscriptions and zero vendor lock-in. "
            "Choose how you'd like to get started or reconfigure your workspace:"
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("font-size:13px; color:#8b949e;")
        lay.addWidget(sub)

        existing_provs = []
        try:
            existing_provs = self.credential_store.list_providers()
        except Exception:
            existing_provs = []
        from access_policy import load_access_permissions
        from palace_config import is_local_or_lan_endpoint, load_provider_configs

        provs_snap = load_provider_configs(self.config_path) or {}
        local_provs = [
            k for k, v in provs_snap.items()
            if isinstance(v, dict) and is_local_or_lan_endpoint(k, str(v.get("base_url") or ""))
        ]
        total_ai_ready = len(set(existing_provs) | set(local_provs))
        ap_mode_now = str(load_access_permissions(self.config_path).get("mode") or "default")

        # Live Resumable Setup Status Card (always shown so reruns show exactly what is done)
        status_card = QFrame()
        st_lay = QVBoxLayout(status_card)
        _style_wizard_card(status_card, "wizardSetupStatusCard", st_lay, pad_h=14, pad_v=12)
        st_lay.setSpacing(6)
        st_hdr_row = QHBoxLayout()
        st_hdr = QLabel("<b>📋 Your Setup Progress (Non-Destructive — Re-Run Anytime)</b>")
        st_hdr.setTextFormat(Qt.TextFormat.RichText)
        st_hdr_row.addWidget(st_hdr, 1)
        resume_target = 1 if total_ai_ready == 0 else 5
        resume_btn = QPushButton("▶ Continue Setup →" if total_ai_ready == 0 else "▶ Review / Change Setup →")
        resume_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        resume_btn.setStyleSheet(
            "QPushButton { background:#1f6feb; color:#ffffff; border:none; padding:5px 12px; border-radius:6px; font-weight:700; }"
        )
        resume_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(resume_target))
        st_hdr_row.addWidget(resume_btn)
        st_lay.addLayout(st_hdr_row)

        def _add_status_row(done: bool, text: str, jump_label: str, jump_fn):
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl = QLabel(f"{'✅' if done else '⬜'}  {text}")
            lbl.setWordWrap(True)
            lbl.setStyleSheet("color:#86efac; font-size:12px;" if done else "color:#e6edf3; font-size:12px;")
            row.addWidget(lbl, 1)
            jbtn = QPushButton(jump_label)
            jbtn.setCursor(Qt.CursorShape.PointingHandCursor)
            jbtn.clicked.connect(jump_fn)
            row.addWidget(jbtn)
            st_lay.addLayout(row)

        _add_status_row(
            total_ai_ready > 0,
            f"Step 1–2 · AI Providers & Keys: {total_ai_ready} ready ({len(existing_provs)} encrypted key(s), {len(local_provs)} local/LAN server(s))"
            if total_ai_ready > 0
            else "Step 1–2 · AI Providers & Keys: Not connected yet (add Cloud API keys, OpenRouter, or Local/LAN Ollama)",
            "Configure Keys →",
            lambda: self.pages_stack.setCurrentIndex(1),
        )
        _add_status_row(
            True,
            "Step 3 · Profiles & Multi-AI Squads: Built-in defaults ready (customize single-AI & multi-AI squads anytime)",
            "Review Profiles →",
            lambda: self.pages_stack.setCurrentIndex(5),
        )
        _add_status_row(
            True,
            f"Step 4 · Voice, Memory & Safety: Speak Only & Full Conversation ready · Permission Mode: {ap_mode_now}",
            "Review Voice & Safety →",
            lambda: self.pages_stack.setCurrentIndex(6),
        )
        lay.addWidget(status_card)

        self.welcome_cards: list[QPushButton] = []

        def _make_choice_card(btn_text: str, desc_text: str, tip: str, accent: str, slot) -> QFrame:
            card = QFrame()
            c_lay = QVBoxLayout(card)
            _style_wizard_card(card, f"welcomeCard_{len(self.welcome_cards)}", c_lay, pad_h=16, pad_v=14)
            c_lay.setSpacing(6)
            btn = QPushButton(btn_text)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(tip)
            btn.setStyleSheet(
                f"QPushButton {{ background:{accent}; color:#ffffff; border:none; padding:9px 14px; "
                f"border-radius:7px; font-size:13.5px; font-weight:700; text-align:left; }} "
                f"QPushButton:hover {{ opacity:0.92; }}"
            )
            btn.clicked.connect(slot)
            desc = QLabel(desc_text)
            desc.setWordWrap(True)
            desc.setStyleSheet("color:#9da7b3; font-size:12.5px;")
            c_lay.addWidget(btn)
            c_lay.addWidget(desc)
            self.welcome_cards.append(btn)
            return card

        lay.addWidget(_make_choice_card(
            "🧭  1. Guided Setup (Recommended — Easy Step-by-Step)",
            "Answer 5 quick plain-English questions about what you want to do (chat, coding, pictures, best voice), "
            "and Fairybread prepares a tailored key checklist with direct links and live tick-off verification.",
            "Walk through needs questionnaire and generate your customized API key checklist",
            "#1f6feb",
            lambda: self.pages_stack.setCurrentIndex(1),
        ))
        lay.addWidget(_make_choice_card(
            "♻️  2. Restore From Backup (.zip)",
            "Selectively restore your Memory Palace & conversations, your Settings & profiles, and/or your AES-256 encrypted API keys "
            "from one backup or two separate files (Data + Keys).",
            "Open the selective Backup Restore tool",
            "#238636",
            lambda: self.pages_stack.setCurrentIndex(3),
        ))
        lay.addWidget(_make_choice_card(
            "⚙  3. Advanced Manual Setup (Open AI Providers Page)",
            "Skip the walkthrough and jump straight into manual per-provider API key configuration and OpenRouter hub controls.",
            "Close wizard and open Settings -> AI Providers directly",
            "#30363d",
            self._choose_manual_setup,
        ))
        lay.addWidget(_make_choice_card(
            "🏠 4. Free Local AI (Ollama — 100% Free & Offline, No API Key)",
            "Auto-detect your GPU/RAM, connect to local Ollama (or install it), pull fast local models like Gemma 3 4B or Qwen 3 8B, and start chatting 100% free & offline.",
            "Open Free Local AI (Ollama) setup",
            "#7c3aed",
            lambda: self.pages_stack.setCurrentIndex(4),
        ))

        lay.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        later_btn = QPushButton("Close / Skip for Now")
        later_btn.setToolTip("Close the wizard (you can re-open it anytime from Tools → Guided Setup / Restore Wizard… or Options → Setup & Restore)")
        later_btn.clicked.connect(self.reject)
        foot.addWidget(later_btn)
        lay.addLayout(foot)

        self.pages_stack.addWidget(scroll)

    def _mark_wizard_completed(self) -> None:
        try:
            save_ui_settings({"setup_wizard_completed": True}, config_path=self.config_path)
        except Exception:
            pass

    def reject(self):
        self._mark_wizard_completed()
        super().reject()

    def _choose_manual_setup(self):
        self.open_manual_requested = True
        self._mark_wizard_completed()
        self.accept()

    # ------------------------------------------------------------------ Page 1: Questionnaire
    def _build_page1_questionnaire(self):
        scroll, _, lay = _make_scrolled_page()

        hdr = QLabel("Step 1 of 4 — What Will You Use Fairybread For?")
        hdr.setStyleSheet("font-size:17px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(hdr)

        # Card A: Use Cases (Multi-select)
        use_card = QFrame()
        u_lay = QVBoxLayout(use_card)
        _style_wizard_card(use_card, "wizardUseCasesCard", u_lay)
        u_lay.setSpacing(6)
        u_hdr = QLabel("<b>1. Pick everything you want to do (select one or more):</b>")
        u_hdr.setTextFormat(Qt.TextFormat.RichText)
        u_lay.addWidget(u_hdr)

        self.need_checks: dict[str, QCheckBox] = {}
        need_specs = [
            ("chat", "💬  Light social chat, daily questions & deep research (replacing generic search)"),
            ("writing", "🎓  University assignments, essays, reports & structured writing"),
            ("learning", "🌍  Learning a language, tutoring & step-by-step explanations"),
            ("simple_code", "🧩  Simple coding, scripts & troubleshooting"),
            ("complex_code", "🛠  Complex coding, software architecture & multi-file engineering"),
            ("images", "🎨  Drawing & creating pictures, banners & visual concepts"),
            ("everything", "🚀  Give me EVERYTHING — most options, full council & best overall experience"),
        ]
        for key, text in need_specs:
            cb = QCheckBox(text)
            cb.setToolTip(f"Include recommendations tailored for: {text}")
            if key == "chat":
                cb.setChecked(True)
            self.need_checks[key] = cb
            u_lay.addWidget(cb)

        def _on_everything_toggled(checked: bool):
            if checked:
                for k, box in self.need_checks.items():
                    if k != "everything":
                        box.setChecked(True)

        self.need_checks["everything"].toggled.connect(_on_everything_toggled)
        lay.addWidget(use_card)

        # Card B: Voice Quality
        voice_card = QFrame()
        v_lay = QVBoxLayout(voice_card)
        _style_wizard_card(voice_card, "wizardVoiceCard", v_lay)
        v_lay.setSpacing(6)
        v_hdr = QLabel("<b>2. Choose your Spoken Voice quality:</b>")
        v_hdr.setTextFormat(Qt.TextFormat.RichText)
        v_lay.addWidget(v_hdr)
        self._voice_group = QButtonGroup(self)
        self.voice_radios: dict[str, QRadioButton] = {}
        voice_specs = [
            ("best_deepgram", "🎙  Best Voice — Deepgram Flux + Aura-2 (ultra-natural real-time speech · $200 free starter credit)"),
            ("builtin_openrouter", "🔊  Good Built-In Voice via OpenRouter Audio (uses same OpenRouter wallet · zero extra account)"),
            ("free_windows", "💻  Free Windows Voice (offline robotic Windows SAPI 5 · $0 forever)"),
        ]
        for key, text in voice_specs:
            rb = QRadioButton(text)
            rb.setToolTip(text)
            if key == "best_deepgram":
                rb.setChecked(True)
            self._voice_group.addButton(rb)
            self.voice_radios[key] = rb
            v_lay.addWidget(rb)
        lay.addWidget(voice_card)

        # Card C: Personality & Warmth
        tone_card = QFrame()
        t_lay = QVBoxLayout(tone_card)
        _style_wizard_card(tone_card, "wizardToneCard", t_lay)
        t_lay.setSpacing(6)
        t_hdr = QLabel("<b>3. How should Fairybread sound when chatting with you?</b>")
        t_hdr.setTextFormat(Qt.TextFormat.RichText)
        t_lay.addWidget(t_hdr)
        self._tone_group = QButtonGroup(self)
        self.tone_radios: dict[str, QRadioButton] = {}
        tone_specs = [
            ("warm", "☀️  Warm & witty (friendly rapport, remembers humor/banter mid-work, zero flattery)"),
            ("balanced", "💬  Balanced & natural (clear, personable collaborator)"),
            ("direct", "⚡  Concise & direct (straight to facts and code)"),
        ]
        for key, text in tone_specs:
            rb = QRadioButton(text)
            rb.setToolTip(text)
            if key == "warm":
                rb.setChecked(True)
            self._tone_group.addButton(rb)
            self.tone_radios[key] = rb
            t_lay.addWidget(rb)
        lay.addWidget(tone_card)

        # Card D: Billing Style
        bill_card = QFrame()
        b_lay = QVBoxLayout(bill_card)
        _style_wizard_card(bill_card, "wizardBillingCard", b_lay)
        b_lay.setSpacing(6)
        b_hdr = QLabel("<b>4. How do you want to manage API billing?</b>")
        b_hdr.setTextFormat(Qt.TextFormat.RichText)
        b_lay.addWidget(b_hdr)
        self._billing_group = QButtonGroup(self)
        self.billing_radios: dict[str, QRadioButton] = {}
        bill_specs = [
            ("openrouter_one_bill", "⊕  Simplified 1-Bill Hub via OpenRouter (Recommended — 1 prepaid wallet covers all AIs, no juggling keys)"),
            ("direct_keys", "🔑  Separate Direct API Keys (bring your own keys directly to Google, OpenAI, Anthropic, DeepSeek, etc.)"),
        ]
        for key, text in bill_specs:
            rb = QRadioButton(text)
            rb.setToolTip(text)
            if key == "openrouter_one_bill":
                rb.setChecked(True)
            self._billing_group.addButton(rb)
            self.billing_radios[key] = rb
            b_lay.addWidget(rb)
        lay.addWidget(bill_card)

        # Card E: Budget Tier
        bud_card = QFrame()
        bud_lay = QVBoxLayout(bud_card)
        _style_wizard_card(bud_card, "wizardBudgetCard", bud_lay)
        bud_lay.setSpacing(6)
        bud_hdr = QLabel("<b>5. Monthly spend / model tier preference:</b>")
        bud_hdr.setTextFormat(Qt.TextFormat.RichText)
        bud_lay.addWidget(bud_hdr)
        self._budget_group = QButtonGroup(self)
        self.budget_radios: dict[str, QRadioButton] = {}
        bud_specs = [
            ("free", "🆓  Free / Starter ($0 free models & trial keys where available)"),
            ("balanced", "⚖️  Balanced Best Value (fast, warm & inexpensive — typically pennies per session)"),
            ("flagship", "🏆  Flagship Top-End (Claude Sonnet 5.5, Gemini 4 Neon, GPT-6.2, Grok 4)"),
        ]
        for key, text in bud_specs:
            rb = QRadioButton(text)
            rb.setToolTip(text)
            if key == "balanced":
                rb.setChecked(True)
            self._budget_group.addButton(rb)
            self.budget_radios[key] = rb
            bud_lay.addWidget(rb)
        lay.addWidget(bud_card)

        nav = QHBoxLayout()
        back_btn = QPushButton("← Back")
        back_btn.setToolTip("Return to Welcome choices")
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(0))
        nav.addWidget(back_btn)
        nav.addStretch(1)
        next_btn = QPushButton("Next: Build My Key Checklist →")
        next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        next_btn.setToolTip("Generate your customized API key list with site buttons and live tick-off checks")
        next_btn.setStyleSheet("QPushButton { background:#1f6feb; color:#ffffff; border:none; padding:8px 16px; border-radius:6px; font-weight:700; }")
        next_btn.clicked.connect(self._advance_to_checklist)
        nav.addWidget(next_btn)
        lay.addLayout(nav)

        self.pages_stack.addWidget(scroll)

    def _gather_questionnaire_plan(self) -> dict[str, Any]:
        selected_needs = {k for k, cb in self.need_checks.items() if cb.isChecked()}
        voice_pref = next((k for k, rb in self.voice_radios.items() if rb.isChecked()), "best_deepgram")
        tone_pref = next((k for k, rb in self.tone_radios.items() if rb.isChecked()), "warm")
        billing_pref = next((k for k, rb in self.billing_radios.items() if rb.isChecked()), "openrouter_one_bill")
        budget_pref = next((k for k, rb in self.budget_radios.items() if rb.isChecked()), "balanced")
        return recommend_setup_plan(
            selected_needs,
            voice_pref=voice_pref,
            tone_pref=tone_pref,
            billing_pref=billing_pref,
            budget_pref=budget_pref,
        )

    # ------------------------------------------------------------------ Page 2: Live Tick-Off Checklist
    def _build_page2_checklist(self):
        scroll, _, lay = _make_scrolled_page()

        top_row = QHBoxLayout()
        hdr = QLabel("Step 2 of 4 — Paste Your Keys & Tick Everything Off")
        hdr.setStyleSheet("font-size:17px; font-weight:700; color:#f0f6fc;")
        top_row.addWidget(hdr, 1)
        self.checklist_progress_label = QLabel("0 / 0 Ready")
        self.checklist_progress_label.setStyleSheet(
            "font-family:Consolas, monospace; font-size:12.5px; font-weight:700; "
            "color:#eab308; background:#29230f; border:1px solid #eab308; border-radius:6px; padding:4px 10px;"
        )
        top_row.addWidget(self.checklist_progress_label)
        lay.addLayout(top_row)

        self.checklist_summary_label = QLabel("")
        self.checklist_summary_label.setWordWrap(True)
        self.checklist_summary_label.setStyleSheet("color:#8b949e; font-size:12.5px;")
        lay.addWidget(self.checklist_summary_label)

        self.checklist_container = QWidget()
        self.checklist_layout = QVBoxLayout(self.checklist_container)
        self.checklist_layout.setContentsMargins(0, 0, 0, 0)
        self.checklist_layout.setSpacing(10)
        lay.addWidget(self.checklist_container)
        lay.addStretch(1)

        nav = QHBoxLayout()
        back_btn = QPushButton("← Change Answers")
        back_btn.setToolTip("Go back to Step 1 questionnaire")
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(1))
        nav.addWidget(back_btn)
        nav.addStretch(1)
        next_step3_btn = QPushButton("Next: Step 3 (Profiles & Squads) →")
        next_step3_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        next_step3_btn.setToolTip("Save pasted keys and continue to Step 3: Profiles & Multi-AI Squads")
        next_step3_btn.setStyleSheet("QPushButton { background:#1f6feb; color:#ffffff; border:none; padding:8px 16px; border-radius:6px; font-weight:700; }")
        next_step3_btn.clicked.connect(self._save_keys_and_goto_step3)
        nav.addWidget(next_step3_btn)
        apply_btn = QPushButton("✓ Save & Finish Now")
        apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        apply_btn.setToolTip("Save selected OpenRouter hub, voice & personality settings and finish immediately")
        apply_btn.setStyleSheet("QPushButton { background:#238636; color:#ffffff; border:none; padding:8px 18px; border-radius:6px; font-weight:700; }")
        apply_btn.clicked.connect(self._apply_and_finish_wizard)
        nav.addWidget(apply_btn)
        lay.addLayout(nav)

        self.pages_stack.addWidget(scroll)

    def _advance_to_checklist(self):
        plan = self._gather_questionnaire_plan()
        self.populate_checklist(plan)
        self.pages_stack.setCurrentIndex(2)

    def populate_checklist(self, plan: dict[str, Any]) -> None:
        self._current_plan = dict(plan)
        while self.checklist_layout.count():
            item = self.checklist_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._checklist_widgets.clear()

        billing_desc = (
            f"1-Bill Hub via OpenRouter ({plan.get('openrouter_tier', 'balanced').title()} tier)"
            if plan.get("auto_fill_seats")
            else "Direct BYOK Keys"
        )
        self.checklist_summary_label.setText(
            f"Tailored Plan: {billing_desc} · Voice: {plan.get('voice_pref', '').replace('_', ' ').title()} · "
            "Click 'Open Site ↗' to grab a key, paste it below (encrypted immediately via Windows DPAPI), and click 'Test'."
        )

        for idx, spec in enumerate(plan.get("required_items") or []):
            cred_key = str(spec["credential_key"])
            has_existing = False
            try:
                has_existing = bool((self.credential_store.get_api_key(cred_key) or "").strip())
            except Exception:
                has_existing = False

            card = QFrame()
            c_lay = QVBoxLayout(card)
            _style_wizard_card(card, f"wizardKeyCard_{idx}", c_lay, pad_h=12, pad_v=10)
            c_lay.setSpacing(7)

            row_top = QHBoxLayout()
            tick_lbl = QLabel("✅ Ready" if has_existing else ("⚪ Optional" if spec.get("optional") else "⬜ Needed"))
            tick_lbl.setStyleSheet(
                "font-weight:700; font-size:12px; color:#22c55e;"
                if has_existing
                else ("font-weight:600; font-size:12px; color:#8b949e;" if spec.get("optional") else "font-weight:700; font-size:12px; color:#eab308;")
            )
            title_lbl = QLabel(f"<b>{spec['title']}</b>")
            title_lbl.setTextFormat(Qt.TextFormat.RichText)
            title_lbl.setStyleSheet("font-size:13.5px; color:#f0f6fc;")
            open_btn = QPushButton("Open Site ↗")
            open_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            open_btn.setToolTip(f"Open {spec['url']} in your web browser to create or copy this API key")
            open_btn.clicked.connect(lambda _c=False, u=spec["url"]: webbrowser.open(u))
            row_top.addWidget(tick_lbl)
            row_top.addWidget(title_lbl, 1)
            row_top.addWidget(open_btn)
            c_lay.addLayout(row_top)

            sub_lbl = QLabel(spec["subtitle"])
            sub_lbl.setWordWrap(True)
            sub_lbl.setStyleSheet("color:#8b949e; font-size:12px;")
            c_lay.addWidget(sub_lbl)

            row_in = QHBoxLayout()
            key_edit = QLineEdit()
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            key_edit.setPlaceholderText(
                "✓ Existing DPAPI key already stored (paste a new key only if you want to replace it)"
                if has_existing
                else "Paste API key here — auto-saves & encrypts with Windows DPAPI"
            )
            key_edit.setToolTip(f"Enter API key for {spec['title']}")

            show_btn = QPushButton("👁")
            show_btn.setCheckable(True)
            show_btn.setToolTip("Show or hide entered key text")
            show_btn.toggled.connect(
                lambda chk, le=key_edit: le.setEchoMode(QLineEdit.EchoMode.Normal if chk else QLineEdit.EchoMode.Password)
            )

            test_btn = QPushButton("Test")
            test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            test_btn.setToolTip("Verify key & check live credit balance if supported")

            status_lbl = QLabel("Encrypted key detected in DPAPI vault." if has_existing else "Waiting for key…")
            status_lbl.setWordWrap(True)
            status_lbl.setStyleSheet("color:#86efac; font-size:11.5px;" if has_existing else "color:#8b949e; font-size:11.5px;")

            def _on_key_edited(raw_val: str, ckey=cred_key, t_lbl=tick_lbl, s_lbl=status_lbl, opt=bool(spec.get("optional"))):
                clean = (raw_val or "").strip()
                if clean:
                    try:
                        self.credential_store.set_api_key(ckey, clean)
                        t_lbl.setText("✅ Ready")
                        t_lbl.setStyleSheet("font-weight:700; font-size:12px; color:#22c55e;")
                        s_lbl.setText("Saved & encrypted with Windows DPAPI.")
                        s_lbl.setStyleSheet("color:#86efac; font-size:11.5px;")
                    except Exception as exc:
                        s_lbl.setText(f"Could not save key: {exc}")
                        s_lbl.setStyleSheet("color:#f87171; font-size:11.5px;")
                else:
                    exists_now = bool((self.credential_store.get_api_key(ckey) or "").strip())
                    if not exists_now:
                        t_lbl.setText("⚪ Optional" if opt else "⬜ Needed")
                        t_lbl.setStyleSheet("font-weight:600; font-size:12px; color:#8b949e;" if opt else "font-weight:700; font-size:12px; color:#eab308;")
                        s_lbl.setText("Waiting for key…")
                        s_lbl.setStyleSheet("color:#8b949e; font-size:11.5px;")
                self._refresh_checklist_progress()

            def _on_test_clicked(_c=False, sp=spec, le=key_edit, t_lbl=tick_lbl, s_lbl=status_lbl):
                ckey = str(sp["credential_key"])
                val = le.text().strip() or (self.credential_store.get_api_key(ckey) or "").strip()
                if not val:
                    s_lbl.setText("Paste a key first before testing.")
                    s_lbl.setStyleSheet("color:#eab308; font-size:11.5px;")
                    return
                if sp.get("supports_balance") or ckey in {"openrouter", "deepgram"}:
                    try:
                        from voice_service import fetch_tts_account_balance
                        res = fetch_tts_account_balance(ckey, api_key=val)
                        if res.get("ok"):
                            t_lbl.setText("✅ Verified")
                            t_lbl.setStyleSheet("font-weight:700; font-size:12px; color:#22c55e;")
                            s_lbl.setText(str(res.get("summary") or "Verified OK"))
                            s_lbl.setStyleSheet("color:#86efac; font-size:11.5px;")
                        else:
                            s_lbl.setText(str(res.get("summary") or "Verification failed — check key"))
                            s_lbl.setStyleSheet("color:#f87171; font-size:11.5px;")
                    except Exception as exc:
                        s_lbl.setText(f"Check error: {exc}")
                        s_lbl.setStyleSheet("color:#eab308; font-size:11.5px;")
                else:
                    t_lbl.setText("✅ Ready")
                    t_lbl.setStyleSheet("font-weight:700; font-size:12px; color:#22c55e;")
                    s_lbl.setText("Key stored & encrypted locally via Windows DPAPI.")
                    s_lbl.setStyleSheet("color:#86efac; font-size:11.5px;")
                self._refresh_checklist_progress()

            key_edit.textEdited.connect(_on_key_edited)
            test_btn.clicked.connect(_on_test_clicked)

            row_in.addWidget(key_edit, 1)
            row_in.addWidget(show_btn)
            row_in.addWidget(test_btn)

            if spec.get("kind") == "voice":
                test_voice_btn = QPushButton("🔊 Test Voice")
                test_voice_btn.setToolTip("Play a brief sample with your configured voice engine")
                def _on_test_voice(_c=False, ckey=cred_key, le=key_edit, s_lbl=status_lbl):
                    if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
                        s_lbl.setText("Voice check simulated OK (offscreen mode).")
                        return
                    try:
                        from voice_service import speak_agent_response
                        speak_agent_response(
                            "Hi, this is Fairybread. Your voice setup is ready!",
                            config_path=self.config_path,
                            credential_store=self.credential_store,
                        )
                        s_lbl.setText("Triggered live voice sample.")
                    except Exception as exc:
                        s_lbl.setText(f"Voice test note: {exc}")
                test_voice_btn.clicked.connect(_on_test_voice)
                row_in.addWidget(test_voice_btn)

            c_lay.addLayout(row_in)
            c_lay.addWidget(status_lbl)

            self.checklist_layout.addWidget(card)
            self._checklist_widgets.append({
                "spec": spec,
                "tick_label": tick_lbl,
                "key_edit": key_edit,
                "status_label": status_lbl,
            })

        self._refresh_checklist_progress()

    def _refresh_checklist_progress(self) -> None:
        required = [w for w in self._checklist_widgets if not w["spec"].get("optional")]
        target_list = required or self._checklist_widgets
        ready_n = 0
        for item in target_list:
            ckey = str(item["spec"]["credential_key"])
            entered = bool(item["key_edit"].text().strip())
            stored = False
            try:
                stored = bool((self.credential_store.get_api_key(ckey) or "").strip())
            except Exception:
                stored = False
            if entered or stored:
                ready_n += 1
        total_n = len(target_list)
        all_ok = (ready_n >= total_n and total_n > 0)
        self.checklist_progress_label.setText(f"{ready_n} / {total_n} Ready")
        if all_ok:
            self.checklist_progress_label.setStyleSheet(
                "font-family:Consolas, monospace; font-size:12.5px; font-weight:700; "
                "color:#22c55e; background:#11281b; border:1px solid #22c55e; border-radius:6px; padding:4px 10px;"
            )
        else:
            self.checklist_progress_label.setStyleSheet(
                "font-family:Consolas, monospace; font-size:12.5px; font-weight:700; "
                "color:#eab308; background:#29230f; border:1px solid #eab308; border-radius:6px; padding:4px 10px;"
            )

    def _save_checklist_only(self) -> bool:
        plan = dict(self._current_plan or self._gather_questionnaire_plan())
        try:
            for item in self._checklist_widgets:
                ckey = str(item["spec"]["credential_key"])
                raw = item["key_edit"].text().strip()
                if raw:
                    self.credential_store.set_api_key(ckey, raw)
                if item["spec"].get("kind") == "provider":
                    has_k = bool((self.credential_store.get_api_key(ckey) or "").strip())
                    if has_k or ckey == "openrouter":
                        save_provider_config(
                            provider_name=ckey,
                            enabled=True if has_k else None,
                            model=item["spec"].get("default_model") or None,
                            base_url=item["spec"].get("default_base_url") or None,
                            config_path=self.config_path,
                        )
            hub_patch = plan.get("hub_settings_patch") or {}
            if hub_patch:
                save_openrouter_hub_settings(hub_patch, config_path=self.config_path)
            pers_patch = plan.get("personalization_patch") or {}
            if pers_patch:
                save_personalization_settings(pers_patch, config_path=self.config_path)
            voice_patch = plan.get("voice_settings_patch") or {}
            if voice_patch:
                from voice_service import save_voice_settings
                save_voice_settings(voice_patch, config_path=self.config_path)
            return True
        except Exception as exc:
            QMessageBox.warning(self, "Setup Save Error", str(exc))
            return False

    def _save_keys_and_goto_step3(self):
        if self._save_checklist_only():
            self.pages_stack.setCurrentIndex(5)

    def _apply_and_finish_wizard(self):
        if self._checklist_widgets and not self._save_checklist_only():
            return
        try:
            if hasattr(self, "wizard_perm_mode_combo"):
                from access_policy import save_access_permissions
                sel_perm = str(self.wizard_perm_mode_combo.currentData() or "default")
                save_access_permissions({"permission_mode": sel_perm}, config_path=self.config_path)
            save_ui_settings({"setup_wizard_completed": True}, config_path=self.config_path)
        except Exception as exc:
            QMessageBox.warning(self, "Setup Save Error", str(exc))
            return

        parent = self.parent()
        if parent is not None and hasattr(parent, "reload_providers_from_config"):
            try:
                parent.reload_providers_from_config()
            except Exception:
                pass
        self.accept()

    # ------------------------------------------------------------------ Page 5: Step 3 of 4 — Profiles & Multi-AI Squads
    def _build_page5_profiles_squads(self):
        scroll, _, lay = _make_scrolled_page()

        hdr = QLabel("Step 3 of 4 — Understanding Profiles & Multi-AI Squads")
        hdr.setStyleSheet("font-size:17px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(hdr)

        sub = QLabel(
            "Fairybread works out of the box with sensible defaults. Here is what each mode is for so you never have to guess:"
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#8b949e; font-size:12.5px;")
        lay.addWidget(sub)

        c1 = QFrame()
        c1_lay = QVBoxLayout(c1)
        _style_wizard_card(c1, "wizardStep3SingleCard", c1_lay, pad_h=14, pad_v=12)
        c1_lbl = QLabel(
            "<b>1. Single-AI Profiles (One AI, Your Rules)</b><br>"
            "<span style='color:#9da7b3;'>Talk directly to one specific AI (e.g. Gemini, OpenAI, or Local Ollama). "
            "You can create custom profiles under <b>Options → Text Mode → Single-AI Profiles</b> to lock in a specific model depth, "
            "memory length, or fast/flagship tier.</span>"
        )
        c1_lbl.setWordWrap(True)
        c1_lbl.setTextFormat(Qt.TextFormat.RichText)
        c1_lay.addWidget(c1_lbl)
        lay.addWidget(c1)

        c2 = QFrame()
        c2_lay = QVBoxLayout(c2)
        _style_wizard_card(c2, "wizardStep3SquadCard", c2_lay, pad_h=14, pad_v=12)
        c2_lbl = QLabel(
            "<b>2. Multi-AI Squads (Multiple AIs Collaborating)</b><br>"
            "<span style='color:#9da7b3;'>Ask one question and let several AIs debate, fact-check each other, and synthesize one clean answer. "
            "Built-in squads (Light Chat, Deeper Chat, Coding, Graphics &amp; Vision) are ready immediately — customize or add your own under "
            "<b>Options → Text Mode → Multi-AI Squads</b>.</span>"
        )
        c2_lbl.setWordWrap(True)
        c2_lbl.setTextFormat(Qt.TextFormat.RichText)
        c2_lay.addWidget(c2_lbl)
        lay.addWidget(c2)

        c3 = QFrame()
        c3_lay = QVBoxLayout(c3)
        _style_wizard_card(c3, "wizardStep3VoiceCard", c3_lay, pad_h=14, pad_v=12)
        c3_lbl = QLabel(
            "<b>3. Optional Voice Profiles &amp; Voice Squads</b><br>"
            "<span style='color:#9da7b3;'>Want spoken back-and-forth conversations or a multi-AI voice table with distinct voices &amp; 3D avatars? "
            "Configure those anytime under <b>Options → Voice Mode</b> — completely optional.</span>"
        )
        c3_lbl.setWordWrap(True)
        c3_lbl.setTextFormat(Qt.TextFormat.RichText)
        c3_lay.addWidget(c3_lbl)
        lay.addWidget(c3)

        lay.addStretch(1)
        nav = QHBoxLayout()
        back_btn = QPushButton("← Back to Keys (Step 2)")
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(2 if self._checklist_widgets else 0))
        nav.addWidget(back_btn)
        nav.addStretch(1)
        next_btn = QPushButton("Next: Step 4 (Voice, Memory & Safety) →")
        next_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        next_btn.setStyleSheet("QPushButton { background:#1f6feb; color:#ffffff; border:none; padding:8px 16px; border-radius:6px; font-weight:700; }")
        next_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(6))
        nav.addWidget(next_btn)
        lay.addLayout(nav)
        self.pages_stack.addWidget(scroll)

    # ------------------------------------------------------------------ Page 6: Step 4 of 4 — Voice, Memory & Safety Orientation
    def _build_page6_voice_memory_safety(self):
        scroll, _, lay = _make_scrolled_page()

        hdr = QLabel("Step 4 of 4 — Voice, Memory Palace & Safety")
        hdr.setStyleSheet("font-size:17px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(hdr)

        sub = QLabel(
            "Three quick things to know before you start — everything here is pre-configured and safe out of the box:"
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#8b949e; font-size:12.5px;")
        lay.addWidget(sub)

        v_card = QFrame()
        v_lay = QVBoxLayout(v_card)
        _style_wizard_card(v_card, "wizardStep4VoiceCard", v_lay, pad_h=14, pad_v=12)
        v_lbl = QLabel(
            "<b>🎙️ Speech Button on the Main Chat Bar (Ready on Every Profile)</b><br>"
            "<span style='color:#9da7b3;'>Click the Speech button (<b>▾</b>) next to Send anytime to switch between "
            "<b>🎤 Speak Only</b> (live dictation into the chat box, no spoken reply) and "
            "<b>🎙️ Full Conversation</b> (two-way spoken audio using your active profile).</span>"
        )
        v_lbl.setWordWrap(True)
        v_lbl.setTextFormat(Qt.TextFormat.RichText)
        v_lay.addWidget(v_lbl)
        lay.addWidget(v_card)

        m_card = QFrame()
        m_lay = QVBoxLayout(m_card)
        _style_wizard_card(m_card, "wizardStep4MemoryCard", m_lay, pad_h=14, pad_v=12)
        m_lbl = QLabel(
            "<b>🏛️ 100% Local Shared Memory Palace</b><br>"
            "<span style='color:#9da7b3;'>All your connected AIs share one encrypted local SQLite Memory Palace on your PC — "
            "switch models anytime without losing context. Back it up anytime under <b>Options → Setup &amp; Restore → Backup &amp; Restore</b>.</span>"
        )
        m_lbl.setWordWrap(True)
        m_lbl.setTextFormat(Qt.TextFormat.RichText)
        m_lay.addWidget(m_lbl)
        lay.addWidget(m_card)

        s_card = QFrame()
        s_lay = QVBoxLayout(s_card)
        _style_wizard_card(s_card, "wizardStep4SafetyCard", s_lay, pad_h=14, pad_v=12)
        s_lay.setSpacing(6)
        s_lbl = QLabel(
            "<b>🛡 AI Access &amp; Permission Mode</b><br>"
            "<span style='color:#9da7b3;'>Controls whether Fairybread asks for your approval before editing files or running commands on your PC.</span>"
        )
        s_lbl.setWordWrap(True)
        s_lbl.setTextFormat(Qt.TextFormat.RichText)
        s_lay.addWidget(s_lbl)

        from access_policy import load_access_permissions
        cur_perm = str(load_access_permissions(self.config_path).get("permission_mode") or "default")
        self.wizard_perm_mode_combo = QComboBox()
        self.wizard_perm_mode_combo.addItem("Request Review — Ask before every file edit or command (Safest)", "request_review")
        self.wizard_perm_mode_combo.addItem("Default — Safe read-only tools automatic; ask before writes (Recommended)", "default")
        self.wizard_perm_mode_combo.addItem("Auto — Allow routine workspace edits; ask before risky commands", "auto")
        self.wizard_perm_mode_combo.addItem("Turbo — Full speed (Write Exclusion List still strictly enforced)", "turbo")
        p_idx = self.wizard_perm_mode_combo.findData(cur_perm)
        if p_idx >= 0:
            self.wizard_perm_mode_combo.setCurrentIndex(p_idx)
        s_lay.addWidget(self.wizard_perm_mode_combo)
        lay.addWidget(s_card)

        lay.addStretch(1)
        nav = QHBoxLayout()
        back_btn = QPushButton("← Back to Step 3")
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(5))
        nav.addWidget(back_btn)
        nav.addStretch(1)
        fin_btn = QPushButton("✓ Apply & Open Fairybread")
        fin_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        fin_btn.setStyleSheet("QPushButton { background:#238636; color:#ffffff; border:none; padding:8px 18px; border-radius:6px; font-weight:700; }")
        fin_btn.clicked.connect(self._apply_and_finish_wizard)
        nav.addWidget(fin_btn)
        lay.addLayout(nav)
        self.pages_stack.addWidget(scroll)

    # ------------------------------------------------------------------ Page 3: Selective Restore Backup
    def _build_page3_restore(self):
        scroll, _, lay = _make_scrolled_page()

        hdr = QLabel("Restore From Backup (.zip)")
        hdr.setStyleSheet("font-size:17px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(hdr)

        sub = QLabel(
            "Choose a Fairybread backup (.zip) to inspect its contents and choose exactly what to restore "
            "(your Memories & Conversations, your Settings & Profiles, and/or your Encrypted API Keys). "
            "If you exported Data and Keys separately, you can restore both archives one after another right here."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#8b949e; font-size:12.5px;")
        lay.addWidget(sub)

        pick_card = QFrame()
        p_lay = QVBoxLayout(pick_card)
        _style_wizard_card(pick_card, "wizardRestorePickCard", p_lay)
        p_lay.setSpacing(8)

        pick_row = QHBoxLayout()
        self.restore_path_label = QLabel("No backup .zip selected yet.")
        self.restore_path_label.setWordWrap(True)
        self.restore_path_label.setStyleSheet("color:#c9d1d9; font-size:12.5px;")
        choose_btn = QPushButton("📂 Choose Backup (.zip)…")
        choose_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        choose_btn.setToolTip("Select a Fairybread backup archive to inspect and restore")
        choose_btn.clicked.connect(self._browse_backup_zip)
        pick_row.addWidget(self.restore_path_label, 1)
        pick_row.addWidget(choose_btn)
        p_lay.addLayout(pick_row)

        self.restore_info_label = QLabel("")
        self.restore_info_label.setWordWrap(True)
        self.restore_info_label.setStyleSheet("color:#8b949e; font-size:12px;")
        p_lay.addWidget(self.restore_info_label)

        self.restore_version_banner = QLabel("")
        self.restore_version_banner.setWordWrap(True)
        self.restore_version_banner.setStyleSheet(
            "background:#2b1f0e; color:#fbbf24; border:1px solid #92400e; border-radius:6px; padding:8px 10px; font-size:12px;"
        )
        self.restore_version_banner.hide()
        p_lay.addWidget(self.restore_version_banner)

        self.restore_mem_check = QCheckBox("🧠 Restore Memory Palace, Conversations & Projects")
        self.restore_mem_check.setToolTip("Restore SQLite Memory Palace (memory.db), sessions, and uploaded/generated files")
        self.restore_settings_check = QCheckBox("⚙ Restore Settings, Profiles & Themes")
        self.restore_settings_check.setToolTip("Restore palace_config.json settings and custom UI themes")
        self.restore_keys_check = QCheckBox("🔑 Restore Encrypted API Keys")
        self.restore_keys_check.setToolTip("Unlock password-protected vault (if locked) and re-seal API keys into local Windows DPAPI")
        for box in (self.restore_mem_check, self.restore_settings_check, self.restore_keys_check):
            box.setEnabled(False)
            p_lay.addWidget(box)

        pw_row = QHBoxLayout()
        self.restore_pw_label = QLabel("Backup Password:")
        self.restore_pw_edit = QLineEdit()
        self.restore_pw_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.restore_pw_edit.setPlaceholderText("Required if backup contains password-locked API keys")
        self.restore_pw_edit.setToolTip("Password used to lock API keys inside the backup archive")
        pw_row.addWidget(self.restore_pw_label)
        pw_row.addWidget(self.restore_pw_edit, 1)
        p_lay.addLayout(pw_row)
        self.restore_pw_label.hide()
        self.restore_pw_edit.hide()

        self.restore_keys_check.toggled.connect(self._sync_restore_pw_visibility)

        act_row = QHBoxLayout()
        self.restore_exec_btn = QPushButton("♻️ Restore Selected")
        self.restore_exec_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.restore_exec_btn.setToolTip("Restore only the checked components from this backup archive")
        self.restore_exec_btn.setEnabled(False)
        self.restore_exec_btn.setStyleSheet("QPushButton { background:#238636; color:#ffffff; border:none; padding:7px 14px; border-radius:6px; font-weight:700; }")
        self.restore_exec_btn.clicked.connect(self._execute_selective_restore)

        self.restore_another_btn = QPushButton("+ Restore Another Backup (.zip)…")
        self.restore_another_btn.setToolTip("Load a second backup archive (e.g., separate API Keys backup after restoring Data)")
        self.restore_another_btn.clicked.connect(self._browse_backup_zip)
        self.restore_another_btn.hide()

        act_row.addWidget(self.restore_exec_btn)
        act_row.addWidget(self.restore_another_btn)
        act_row.addStretch(1)
        p_lay.addLayout(act_row)

        self.restore_progress_bar = QProgressBar()
        self.restore_progress_bar.setRange(0, 100)
        self.restore_progress_bar.setValue(0)
        self.restore_progress_bar.setTextVisible(True)
        self.restore_progress_bar.setFixedHeight(18)
        self.restore_progress_bar.hide()
        p_lay.addWidget(self.restore_progress_bar)

        self.restore_status_label = QLabel("")
        self.restore_status_label.setWordWrap(True)
        self.restore_status_label.setStyleSheet("color:#86efac; font-size:12px;")
        p_lay.addWidget(self.restore_status_label)

        lay.addWidget(pick_card)
        lay.addStretch(1)

        nav = QHBoxLayout()
        back_btn = QPushButton("← Back")
        back_btn.setToolTip("Return to Welcome choices")
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(0))
        nav.addWidget(back_btn)
        nav.addStretch(1)

        self.restore_handoff_btn = QPushButton("Next: Set Up API Keys Now →")
        self.restore_handoff_btn.setToolTip("Your data is restored — continue into Guided Setup to configure your API keys")
        self.restore_handoff_btn.setStyleSheet("QPushButton { background:#1f6feb; color:#ffffff; border:none; padding:8px 14px; border-radius:6px; font-weight:700; }")
        self.restore_handoff_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(1))
        self.restore_handoff_btn.hide()
        nav.addWidget(self.restore_handoff_btn)

        self.restore_done_btn = QPushButton("Done")
        self.restore_done_btn.setToolTip("Close Wizard and return to Fairybread")
        self.restore_done_btn.clicked.connect(self._finish_restore_page)
        nav.addWidget(self.restore_done_btn)
        lay.addLayout(nav)

        self.pages_stack.addWidget(scroll)

    def _finish_restore_page(self):
        self._mark_wizard_completed()
        self.accept()

    def _sync_restore_pw_visibility(self):
        needs_pw = bool(
            self.restore_keys_check.isChecked()
            and self._zip_info.get("password_protected", False)
        )
        self.restore_pw_label.setVisible(needs_pw)
        self.restore_pw_edit.setVisible(needs_pw)

    def load_backup_zip_for_restore(self, zip_path: Path) -> None:
        from backup_service import inspect_backup_zip
        info = inspect_backup_zip(Path(zip_path))
        self._selected_zip_path = Path(zip_path)
        self._zip_info = info
        created_txt = str(info.get("created_at") or "")[:19].replace("T", " ")
        bak_ver = str(info.get("backup_version") or "unknown")
        self.restore_path_label.setStyleSheet("color:#86efac; font-weight:600; font-size:12.5px;")
        self.restore_path_label.setText(
            f"✓ Backup archive accepted: {self._selected_zip_path.name} ({info.get('file_count', 0)} files · v{bak_ver}"
            + (f" · {created_txt}" if created_txt else "")
            + ")"
        )
        parts = []
        if info.get("has_memory"):
            parts.append("Memory & Chats")
        if info.get("has_settings"):
            parts.append("Settings & Themes")
        if info.get("has_credentials"):
            parts.append("Encrypted API Keys" + (" [Password-Locked]" if info.get("password_protected") else " [Same-PC DPAPI]"))
        self.restore_info_label.setText("Contains: " + (", ".join(parts) if parts else "No recognized sections"))

        ver_status = str(info.get("version_status") or "match")
        ver_note = str(info.get("version_note") or "")
        if ver_status == "incompatible_format":
            self.restore_version_banner.setStyleSheet(
                "background:#3b1219; color:#fca5a5; border:1px solid #991b1b; border-radius:6px; padding:8px 10px; font-size:12px;"
            )
            self.restore_version_banner.setText(f"⛔ {ver_note}")
            self.restore_version_banner.show()
        elif ver_status in {"older_backup", "newer_backup"}:
            self.restore_version_banner.setStyleSheet(
                "background:#2b1f0e; color:#fbbf24; border:1px solid #92400e; border-radius:6px; padding:8px 10px; font-size:12px;"
            )
            self.restore_version_banner.setText(f"⚠ {ver_note}")
            self.restore_version_banner.show()
        else:
            self.restore_version_banner.hide()

        for chk, flag in (
            (self.restore_mem_check, bool(info.get("has_memory"))),
            (self.restore_settings_check, bool(info.get("has_settings"))),
            (self.restore_keys_check, bool(info.get("has_credentials"))),
        ):
            chk.setEnabled(flag and ver_status != "incompatible_format")
            chk.setChecked(flag and ver_status != "incompatible_format")
        self.restore_exec_btn.setEnabled(
            ver_status != "incompatible_format"
            and any(bool(info.get(k)) for k in ("has_memory", "has_settings", "has_credentials"))
        )
        self.restore_pw_edit.clear()
        self.restore_progress_bar.hide()
        self.restore_status_label.setStyleSheet("color:#93c5fd; font-size:12px;")
        self.restore_status_label.setText("Archive verified & ready. Review checkboxes above and click 'Restore Selected'.")
        self._sync_restore_pw_visibility()

    def _browse_backup_zip(self):
        fp, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Fairybread Backup Archive",
            str(Path.home() / "Documents"),
            "Backup ZIP (*.zip);;All Files (*.*)",
        )
        if not fp:
            return
        try:
            self.load_backup_zip_for_restore(Path(fp))
        except Exception as exc:
            self.restore_status_label.setStyleSheet("color:#f87171; font-size:12px;")
            self.restore_status_label.setText(f"⚠ Archive rejected: {exc}")
            QMessageBox.warning(self, "Invalid Backup Archive", str(exc))

    def _on_restore_complete(self, summary: dict[str, Any]):
        from backup_service import format_restore_report_text

        self.restore_exec_btn.setEnabled(True)
        self.restore_progress_bar.setValue(100)
        self.restored_anything = True
        keys_n = int(summary.get("restored_keys_count") or 0)
        if self.restore_keys_check.isChecked() and not summary.get("skipped_credentials"):
            self._restored_keys_any = True

        report_txt = format_restore_report_text(summary)
        self.restore_status_label.setStyleSheet("color:#86efac; font-size:12px;")
        self.restore_status_label.setText(f"✓ Restore Complete\n{report_txt}")
        self.restore_another_btn.show()

        has_any_keys = False
        try:
            has_any_keys = len(self.credential_store.list_providers()) > 0
        except Exception:
            has_any_keys = self._restored_keys_any
        self.restore_handoff_btn.setVisible(not has_any_keys)

        try:
            save_ui_settings({"setup_wizard_completed": True}, config_path=self.config_path)
        except Exception:
            pass
        parent = self.parent()
        if parent is not None:
            for meth in ("reload_providers_from_config", "refresh_sessions", "load_history"):
                fn = getattr(parent, meth, None)
                if callable(fn):
                    try:
                        fn()
                    except Exception:
                        pass
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QMessageBox.information(self, "Fairybread Restore Report", report_txt)

    def _on_restore_failed(self, err_msg: str):
        self.restore_exec_btn.setEnabled(True)
        self.restore_progress_bar.hide()
        self.restore_status_label.setStyleSheet("color:#f87171; font-size:12px;")
        self.restore_status_label.setText(f"⚠ Restore error: {err_msg}")
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            QMessageBox.warning(self, "Restore Failed", f"Could not restore backup:\n\n{err_msg}")

    def _execute_selective_restore(self):
        if not self._selected_zip_path:
            return
        from backup_service import restore_full_backup_zip

        zip_p = self._selected_zip_path
        pw = self.restore_pw_edit.text()
        do_mem = self.restore_mem_check.isChecked()
        do_set = self.restore_settings_check.isChecked()
        do_keys = self.restore_keys_check.isChecked()

        self.restore_exec_btn.setEnabled(False)
        self.restore_progress_bar.setValue(0)
        self.restore_progress_bar.show()
        self.restore_status_label.setStyleSheet("color:#93c5fd; font-size:12px;")
        self.restore_status_label.setText(f"Starting restore from {zip_p.name}…")

        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            try:
                summary = restore_full_backup_zip(
                    zip_p,
                    config_path=self.config_path,
                    appdata_root=self.appdata_root,
                    backup_password=pw,
                    restore_memory=do_mem,
                    restore_settings=do_set,
                    restore_credentials=do_keys,
                    progress_cb=lambda cur, tot, msg: (
                        self.restore_progress_bar.setValue(int(cur * 100 / max(1, tot))),
                        self.restore_status_label.setText(msg),
                    ),
                )
            except Exception as exc:
                self._on_restore_failed(str(exc))
                return
            self._on_restore_complete(summary)
            return

        class _WizardRestoreWorker(QThread):
            progress = Signal(int, str)
            finished_ok = Signal(dict)
            failed = Signal(str)

            def run(self_w):
                try:
                    res = restore_full_backup_zip(
                        zip_p,
                        config_path=self.config_path,
                        appdata_root=self.appdata_root,
                        backup_password=pw,
                        restore_memory=do_mem,
                        restore_settings=do_set,
                        restore_credentials=do_keys,
                        progress_cb=lambda cur, tot, msg: self_w.progress.emit(int(cur * 100 / max(1, tot)), msg),
                    )
                    self_w.finished_ok.emit(res)
                except Exception as exc:
                    self_w.failed.emit(str(exc))

        worker = _WizardRestoreWorker(self)
        self._restore_worker = worker
        worker.progress.connect(
            lambda pct, msg: (
                self.restore_progress_bar.setValue(pct),
                self.restore_status_label.setText(msg),
            )
        )
        worker.finished_ok.connect(self._on_restore_complete)
        worker.failed.connect(self._on_restore_failed)
        worker.finished.connect(worker.deleteLater)
        worker.start()

    # ------------------------------------------------------------------ Page 4: Free Local AI (Ollama)
    def _build_page4_local_ai(self):
        scroll, _, lay = _make_scrolled_page()

        title = QLabel("Free Local AI (Ollama — Offline, No API Key)")
        title.setStyleSheet("font-size:20px; font-weight:700; color:#f0f6fc;")
        lay.addWidget(title)

        sub = QLabel(
            "Run models locally on your PC 100% free and offline — no API keys, subscriptions, or cloud meters. "
            "Install or detect Ollama below, pull a local model, and connect in one click."
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color:#8b949e; font-size:12.5px;")
        lay.addWidget(sub)

        # Hardware summary card
        hw_card = QFrame()
        hw_lay = QVBoxLayout(hw_card)
        _style_wizard_card(hw_card, "wizardLocalAIHardwareCard", hw_lay)

        hw_heading = QLabel("💻 System Hardware Summary")
        hw_heading.setStyleSheet("font-size:13px; font-weight:700; color:#58a6ff;")
        hw_lay.addWidget(hw_heading)

        ram_gb = get_system_ram_gb()
        gpu_summary = "Standard CPU / Integrated Graphics"
        try:
            import palace_config

            detect_fn = getattr(palace_config, "detect_system_gpu_and_power", None)
            if callable(detect_fn):
                detected = detect_fn()
                if isinstance(detected, dict):
                    g_name = detected.get("gpu_name") or detected.get("name") or detected.get("gpu")
                    g_vram = detected.get("gpu_vram_gb") or detected.get("vram_gb") or detected.get("vram")
                    if g_name:
                        gpu_summary = f"{g_name} ({g_vram} GB VRAM)" if g_vram else str(g_name)
                    elif detected.get("summary"):
                        gpu_summary = str(detected["summary"])
                elif detected:
                    gpu_summary = str(detected)
        except Exception:
            pass

        ram_text = f"{ram_gb:.1f} GB" if ram_gb > 0 else "Unavailable"
        rec_text = (
            "qwen3:14b or gemma3:12b run great on 12–16GB+ GPU/RAM systems."
            if ram_gb >= 15.5
            else "gemma3:4b or qwen3:8b are ideal for CPU / 8GB systems."
        )
        hw_summary = QLabel(
            f"• GPU: {gpu_summary}\n"
            f"• System RAM: {ram_text}\n"
            f"• Suggested fit: {rec_text}"
        )
        hw_summary.setWordWrap(True)
        hw_summary.setStyleSheet("color:#c9d1d9; font-size:12px;")
        hw_lay.addWidget(hw_summary)
        lay.addWidget(hw_card)

        # Ollama status & model pull card
        ollama_card = QFrame()
        ollama_lay = QVBoxLayout(ollama_card)
        _style_wizard_card(ollama_card, "wizardLocalAIOllamaCard", ollama_lay)
        ollama_lay.setSpacing(8)

        ollama_heading = QLabel("🦙 Local Ollama Status & Models")
        ollama_heading.setStyleSheet("font-size:13px; font-weight:700; color:#a78bfa;")
        ollama_lay.addWidget(ollama_heading)

        self.ollama_status_label = QLabel("Click '🔍 Detect Local Ollama' to check whether Ollama is running.")
        self.ollama_status_label.setWordWrap(True)
        self.ollama_status_label.setStyleSheet("color:#c9d1d9; font-size:12px;")
        ollama_lay.addWidget(self.ollama_status_label)

        status_row = QHBoxLayout()
        detect_btn = QPushButton("🔍 Detect Local Ollama")
        detect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        detect_btn.setToolTip("Query http://127.0.0.1:11434/api/tags for running Ollama and installed models")

        download_btn = QPushButton("⬇ Download Ollama ↗")
        download_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        download_btn.setToolTip("Open https://ollama.com/download in your browser")
        download_btn.clicked.connect(lambda: webbrowser.open("https://ollama.com/download"))

        status_row.addWidget(detect_btn)
        status_row.addWidget(download_btn)
        status_row.addStretch(1)
        ollama_lay.addLayout(status_row)

        model_row = QHBoxLayout()
        model_lbl = QLabel("Model:")
        model_lbl.setStyleSheet("color:#c9d1d9; font-weight:600; font-size:12px;")
        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.addItems([
            "gemma3:4b",
            "qwen3:8b",
            "gemma3:12b",
            "qwen3:14b",
            "devstral",
        ])
        model_row.addWidget(model_lbl)
        model_row.addWidget(self.ollama_model_combo, 1)
        ollama_lay.addLayout(model_row)

        tier_note = QLabel(
            "Recommended tiers: gemma3:4b / qwen3:8b for CPU or 8GB RAM; "
            "qwen3:14b / gemma3:12b for 12–16GB+ GPU/RAM; devstral for local coding."
        )
        tier_note.setWordWrap(True)
        tier_note.setStyleSheet("color:#8b949e; font-size:12px;")
        ollama_lay.addWidget(tier_note)

        action_row = QHBoxLayout()
        pull_btn = QPushButton("⬇ Pull Selected Model")
        pull_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pull_btn.setToolTip("Download the selected model via 'ollama pull' in the background")

        connect_btn = QPushButton("✓ Connect & Enable Local AI")
        connect_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        connect_btn.setStyleSheet(
            "QPushButton { background:#238636; color:#ffffff; border:none; "
            "padding:8px 14px; border-radius:6px; font-weight:700; }"
        )
        action_row.addWidget(pull_btn)
        action_row.addWidget(connect_btn)
        action_row.addStretch(1)
        ollama_lay.addLayout(action_row)

        self.ollama_pull_status = QLabel("")
        self.ollama_pull_status.setWordWrap(True)
        self.ollama_pull_status.setStyleSheet("color:#8b949e; font-size:11.5px;")
        ollama_lay.addWidget(self.ollama_pull_status)

        lay.addWidget(ollama_card)
        lay.addStretch(1)

        footer = QHBoxLayout()
        back_btn = QPushButton("← Back")
        back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        back_btn.clicked.connect(lambda: self.pages_stack.setCurrentIndex(0))
        footer.addWidget(back_btn)
        footer.addStretch(1)
        lay.addLayout(footer)

        def detect_ollama():
            try:
                req = urllib.request.Request(
                    "http://127.0.0.1:11434/api/tags",
                    headers={"User-Agent": "Fairybread"},
                )
                with urllib.request.urlopen(req, timeout=2.5) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                models = payload.get("models", []) if isinstance(payload, dict) else []
                names = [
                    str(item.get("name") or item.get("model") or "")
                    for item in models
                    if isinstance(item, dict)
                ]
                names = [n for n in names if n]
                self.ollama_status_label.setStyleSheet("color:#86efac; font-size:12px;")
                self.ollama_status_label.setText(
                    "✓ Ollama is running. Installed models: "
                    + (", ".join(names) if names else "none yet — select a model below and click Pull.")
                )
            except Exception as exc:
                self.ollama_status_label.setStyleSheet("color:#f0b37e; font-size:12px;")
                self.ollama_status_label.setText(
                    f"Ollama is not responding at http://127.0.0.1:11434 ({exc}). "
                    "Install or start Ollama, then click Detect Local Ollama again."
                )

        detect_btn.clicked.connect(detect_ollama)

        def on_pull_finished(success: bool, message: str):
            pull_btn.setEnabled(True)
            if success:
                self.ollama_pull_status.setStyleSheet("color:#86efac; font-size:12px;")
                self.ollama_pull_status.setText(message or "✓ Model pull completed.")
                detect_ollama()
            else:
                self.ollama_pull_status.setStyleSheet("color:#f85149; font-size:12px;")
                self.ollama_pull_status.setText(f"Model pull failed: {message}")

        def start_pull():
            selected_model = self.ollama_model_combo.currentText().strip()
            if not selected_model:
                return
            pull_btn.setEnabled(False)
            self.ollama_pull_status.setStyleSheet("color:#58a6ff; font-size:12px;")
            self.ollama_pull_status.setText(
                f"Pulling '{selected_model}' in the background… This may take a few minutes."
            )
            worker = OllamaPullWorker(selected_model, self)
            self.ollama_pull_worker = worker
            worker.pull_finished.connect(on_pull_finished)
            worker.start()

        pull_btn.clicked.connect(start_pull)

        def connect_local_ai():
            selected_model = self.ollama_model_combo.currentText().strip() or "gemma3:4b"
            try:
                save_provider_config(
                    "ollama",
                    enabled=True,
                    model=selected_model,
                    base_url="http://localhost:11434/v1",
                    config_path=self.config_path,
                )
                ensure_ollama_light_chat_profile(self.config_path)
                save_ui_settings(
                    {"setup_wizard_completed": True},
                    config_path=self.config_path,
                )
            except Exception as exc:
                QMessageBox.warning(self, "Could Not Enable Local AI", str(exc))
                return

            parent = self.parent()
            reload_fn = getattr(parent, "reload_providers_from_config", None)
            if callable(reload_fn):
                try:
                    reload_fn()
                except Exception:
                    pass

            QMessageBox.information(
                self,
                "Local AI Enabled",
                f"Ollama is now connected and enabled with model '{selected_model}'.",
            )
            self.accept()

        connect_btn.clicked.connect(connect_local_ai)
        self.pages_stack.addWidget(scroll)


class MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_system_ram_gb() -> float:
    """Return total system RAM in GiB via Windows GlobalMemoryStatusEx with POSIX fallback."""
    try:
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return round(float(status.ullTotalPhys) / (1024 ** 3), 1)
    except Exception:
        pass
    try:
        return round(float(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")) / (1024 ** 3), 1)
    except Exception:
        return 8.0


class OllamaPullWorker(QThread):
    pull_finished = Signal(bool, str)

    def __init__(self, model: str, parent=None):
        super().__init__(parent)
        self.model = model

    def run(self):
        try:
            proc = subprocess.run(
                ["ollama", "pull", self.model],
                capture_output=True,
                text=True,
                check=False,
                timeout=900,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            output = (proc.stdout or proc.stderr or "").strip()
            if output:
                output = output[-800:]
            if proc.returncode == 0:
                self.pull_finished.emit(True, output or f"✓ Pulled '{self.model}' successfully.")
            else:
                self.pull_finished.emit(
                    False,
                    output or f"ollama pull exited with code {proc.returncode}",
                )
        except Exception as exc:
            self.pull_finished.emit(False, str(exc))


def ensure_ollama_light_chat_profile(config_path) -> None:
    """Ensure 'ollama' is included in light_chat profile inside palace_config.json safely."""
    path = Path(config_path or CONFIG_PATH)
    try:
        if not path.is_file():
            return
        config_data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(config_data, dict):
        return

    changed = False

    def add_to_profile(profile):
        nonlocal changed
        if isinstance(profile, list):
            if "ollama" not in profile:
                profile.append("ollama")
                changed = True
        elif isinstance(profile, dict):
            for list_key in ("providers", "squad", "members"):
                if isinstance(profile.get(list_key), list):
                    if "ollama" not in profile[list_key]:
                        profile[list_key].append("ollama")
                        changed = True
                    return
            providers = profile.get("providers")
            if isinstance(providers, str):
                vals = [v.strip() for v in providers.split(",") if v.strip()]
                if "ollama" not in vals:
                    vals.append("ollama")
                    profile["providers"] = vals
                    changed = True
            elif isinstance(providers, dict):
                if "ollama" not in providers:
                    providers["ollama"] = True
                    changed = True
            elif "primary" in profile and not profile.get("primary"):
                profile["primary"] = "ollama"
                changed = True
            elif providers is None and "primary" not in profile:
                profile["providers"] = ["ollama"]
                changed = True

    def visit(node):
        if isinstance(node, dict):
            for k, v in list(node.items()):
                if str(k).lower() == "light_chat":
                    add_to_profile(v)
                elif isinstance(v, (dict, list)):
                    visit(v)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, dict) and str(item.get("name", "")).lower() == "light_chat":
                    add_to_profile(item)
                elif isinstance(item, (dict, list)):
                    visit(item)

    visit(config_data)
    if not changed:
        return

    tmp_path = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path.write_text(json.dumps(config_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


class SpendBillingDialog(QDialog):
    """3-Layer Live Spend & Billing Dashboard: Active Conversation, Resettable Per-Provider Cycle, & Cumulative."""

    def __init__(
        self,
        parent=None,
        *,
        conv_ledger: ConversationCostLedger | None = None,
        global_ledger: GlobalBillingLedger | None = None,
        credential_store: CredentialStore | None = None,
    ):
        super().__init__(parent)
        self.conv_ledger = conv_ledger or ConversationCostLedger()
        self.global_ledger = global_ledger or get_global_billing_ledger()
        self.credential_store = credential_store or CredentialStore()
        self._balance_cache: dict[str, str] = {}

        self.setWindowTitle("Fairybread — Spend & Billing Tickers")
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setWindowFlag(Qt.WindowType.WindowTitleHint, True)
        self.setWindowFlag(Qt.WindowType.WindowSystemMenuHint, True)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, False)
        self.resize(820, 620)
        self.setMinimumSize(700, 500)
        self.setStyleSheet(
            "QDialog { background:#0d1117; color:#e6edf3; } "
            "QLabel { color:#e6edf3; } "
            "QPushButton { background:#161b22; color:#e6edf3; border:1px solid #30363d; border-radius:6px; padding:5px 10px; font-weight:600; } "
            "QPushButton:hover { border-color:#58a6ff; background:#1f2735; }"
        )

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        top_bar = QHBoxLayout()
        title = QLabel("💵 Spend & Billing Tickers (Cumulative, Resettable Per-Provider & Live Session)")
        title.setStyleSheet("font-size:15.5px; font-weight:700; color:#f0f6fc;")
        top_bar.addWidget(title, 1)
        self.refresh_bal_btn = QPushButton("🔄 Refresh Live Balances")
        self.refresh_bal_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.refresh_bal_btn.setToolTip("Fetch remaining prepaid USD credit from OpenRouter and Deepgram APIs")
        self.refresh_bal_btn.clicked.connect(self._refresh_live_balances)
        top_bar.addWidget(self.refresh_bal_btn)
        root.addLayout(top_bar)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._body_widget = QWidget()
        self._body_lay = QVBoxLayout(self._body_widget)
        self._body_lay.setContentsMargins(2, 2, 2, 2)
        self._body_lay.setSpacing(12)
        scroll.setWidget(self._body_widget)
        root.addWidget(scroll, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.setToolTip("Close Spend & Billing window")
        close_btn.clicked.connect(self.accept)
        btn_row.addWidget(close_btn)
        root.addLayout(btn_row)

        self.rebuild_view()

    def rebuild_view(self) -> None:
        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        snap = self.global_ledger.snapshot()
        c = self.conv_ledger

        # Card 1: Active Conversation
        conv_card = QFrame()
        c_lay = QVBoxLayout(conv_card)
        _style_wizard_card(conv_card, "spendConvCard", c_lay)
        c_lay.setSpacing(5)
        c_hdr = QLabel("<b>1. Active Conversation (Live Session Ticker)</b>")
        c_hdr.setTextFormat(Qt.TextFormat.RichText)
        c_lay.addWidget(c_hdr)
        c_tot = c.total_cost_usd
        c_details = QLabel(
            f"Total This Conversation: <b>{format_usd_compact(c_tot)} USD</b> &nbsp;|&nbsp; "
            f"Chat LLMs: {format_usd_compact(c.llm_cost_usd)} ({(c.input_tokens + c.output_tokens):,} tokens) &nbsp;|&nbsp; "
            f"Pictures: {c.image_count} ({format_usd_compact(c.image_cost_usd)}) &nbsp;|&nbsp; "
            f"Voice Live: {format_usd_compact(c.voice_tts_cost_usd + c.voice_stt_cost_usd)} "
            f"({c.voice_tts_seconds:.0f}s TTS / {c.voice_stt_seconds:.0f}s STT)"
        )
        c_details.setTextFormat(Qt.TextFormat.RichText)
        c_details.setWordWrap(True)
        c_details.setStyleSheet("color:#90d7c1; font-size:12.5px;")
        c_lay.addWidget(c_details)
        self._body_lay.addWidget(conv_card)

        # Card 2: Per-Provider Spend Since Last Paid (with Mark Paid / Reset button per row)
        prov_card = QFrame()
        p_lay = QVBoxLayout(prov_card)
        _style_wizard_card(prov_card, "spendProvidersCard", p_lay)
        p_lay.setSpacing(8)
        p_hdr = QLabel("<b>2. Per-Provider Spend Since Last Paid (Reset Each Time You Pay / Top Up)</b>")
        p_hdr.setTextFormat(Qt.TextFormat.RichText)
        p_lay.addWidget(p_hdr)

        _non_billing_keys = {"email_connector"}
        stored_provs: list[str] = []
        try:
            stored_provs = [
                p for p in self.credential_store.list_providers()
                if str(p).strip().lower() not in _non_billing_keys
            ]
        except Exception:
            stored_provs = []

        prov_map: dict[str, dict[str, Any]] = dict(snap.get("providers") or {})
        all_names = list(dict.fromkeys([*prov_map.keys(), *stored_provs]))

        if not all_names:
            empty_lbl = QLabel("No provider spend or API keys recorded yet.")
            empty_lbl.setStyleSheet("color:#8b949e; font-size:12px;")
            p_lay.addWidget(empty_lbl)
        else:
            for pname in sorted(all_names):
                pdata = prov_map.get(pname, {})
                cyc = float(pdata.get("cycle_usd", 0.0) or 0.0)
                life = float(pdata.get("lifetime_usd", 0.0) or 0.0)
                last_rst = str(pdata.get("last_reset_at") or "").strip()
                rst_txt = last_rst[:16].replace("T", " ") if last_rst else "Never reset"
                disp = PROVIDER_CATALOG.get(pname, {}).get("display_name", pname.title())

                row_w = QFrame()
                row_w.setObjectName(f"spendProvRow_{pname}")
                row_w.setStyleSheet(
                    f"QFrame#spendProvRow_{pname} {{ background:#0d1117; border:1px solid #21262d; border-radius:7px; }}"
                )
                r_lay = QHBoxLayout(row_w)
                r_lay.setContentsMargins(10, 7, 10, 7)
                r_lay.setSpacing(10)

                info_txt = (
                    f"<b>{disp}</b> — Since Paid: <span style='color:#eab308;'>{format_usd_compact(cyc)}</span> "
                    f"&nbsp;·&nbsp; All-Time: {format_usd_compact(life)} &nbsp;·&nbsp; Last Paid: {rst_txt}"
                )
                if pname in self._balance_cache:
                    info_txt += f"<br><span style='color:#86efac; font-size:11.5px;'>Live Balance: {self._balance_cache[pname]}</span>"
                info_lbl = QLabel(info_txt)
                info_lbl.setTextFormat(Qt.TextFormat.RichText)
                info_lbl.setWordWrap(True)
                r_lay.addWidget(info_lbl, 1)

                sync_btn = QPushButton("✎ Set / Sync Amount…")
                sync_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                sync_btn.setToolTip(
                    f"Manually enter {disp}'s current cycle spend (USD) from your provider billing dashboard to calibrate your local ticker"
                )
                sync_btn.clicked.connect(lambda _c=False, p=pname, d=disp, cur=cyc: self._sync_provider_amount(p, d, cur))
                r_lay.addWidget(sync_btn)

                reset_btn = QPushButton("↺ Mark Paid / Reset")
                reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
                reset_btn.setToolTip(f"Reset {disp}'s 'Since Last Paid' counter to $0.000 (keeps All-Time total & logs reset date)")
                reset_btn.clicked.connect(lambda _c=False, p=pname: self._mark_paid(p))
                r_lay.addWidget(reset_btn)
                p_lay.addWidget(row_w)

        self._body_lay.addWidget(prov_card)

        # Card 3: All-Time Cumulative Summary + Payment History
        cum_card = QFrame()
        cm_lay = QVBoxLayout(cum_card)
        _style_wizard_card(cum_card, "spendCumulativeCard", cm_lay)
        cm_lay.setSpacing(5)
        cm_hdr = QLabel("<b>3. All-Time Cumulative Totals Across All Sessions</b>")
        cm_hdr.setTextFormat(Qt.TextFormat.RichText)
        cm_lay.addWidget(cm_hdr)
        cm_txt = QLabel(
            f"All-Time Total Spend: <b>{format_usd_compact(snap.get('lifetime_total_usd', 0.0))} USD</b> &nbsp;|&nbsp; "
            f"Chat LLMs: {format_usd_compact(snap.get('lifetime_llm_usd', 0.0))} &nbsp;|&nbsp; "
            f"Pictures: {int(snap.get('lifetime_image_count', 0))} ({format_usd_compact(snap.get('lifetime_image_usd', 0.0))}) &nbsp;|&nbsp; "
            f"Voice (TTS + STT): {format_usd_compact(snap.get('lifetime_voice_usd', 0.0))}"
        )
        cm_txt.setTextFormat(Qt.TextFormat.RichText)
        cm_txt.setWordWrap(True)
        cm_txt.setStyleSheet("color:#c9d1d9; font-size:12.5px;")
        cm_lay.addWidget(cm_txt)

        recent_resets: list[str] = []
        for pn, pd in prov_map.items():
            for h in pd.get("payment_history") or []:
                ts = str(h.get("paid_at") or "")[:16].replace("T", " ")
                if "synced_to_usd" in h:
                    s_to = float(h.get("synced_to_usd") or 0.0)
                    recent_resets.append(f"{ts} · {pn}: synced to {format_usd_compact(s_to)}")
                else:
                    clr = float(h.get("cleared_cycle_usd") or 0.0)
                    recent_resets.append(f"{ts} · {pn}: cleared {format_usd_compact(clr)}")
        if recent_resets:
            rec_lbl = QLabel("Recent Payment Resets & Syncs: " + "  |  ".join(sorted(recent_resets, reverse=True)[:5]))
            rec_lbl.setWordWrap(True)
            rec_lbl.setStyleSheet("color:#8b949e; font-size:11.5px;")
            cm_lay.addWidget(rec_lbl)

        self._body_lay.addWidget(cum_card)
        self._body_lay.addStretch(1)

    def _mark_paid(self, provider_name: str) -> None:
        self.global_ledger.mark_provider_paid(provider_name, note=f"Reset at {datetime.now().strftime('%Y-%m-%d %H:%M')}")
        self.rebuild_view()

    def _sync_provider_amount(self, provider_name: str, display_name: str, current_cycle_usd: float) -> None:
        from PySide6.QtWidgets import QInputDialog
        val, ok = QInputDialog.getDouble(
            self,
            f"Sync {display_name} Billing Cycle Spend",
            f"Enter your current {display_name} billing cycle spend (USD) from your provider console:\n"
            f"(Current tracked amount: ${current_cycle_usd:.4f} USD)",
            float(current_cycle_usd or 0.0),
            0.0,
            1000000.0,
            4,
        )
        if not ok:
            return
        self.global_ledger.set_provider_cycle_usd(
            provider_name,
            val,
            note=f"Synced to ${val:.4f} at {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        )
        self.rebuild_view()

    def _refresh_live_balances(self) -> None:
        from voice_service import fetch_tts_account_balance
        for eng in ("openrouter", "deepgram"):
            try:
                key = (self.credential_store.get_api_key(eng) or "").strip()
            except Exception:
                key = ""
            if not key:
                continue
            try:
                res = fetch_tts_account_balance(eng, api_key=key)
                self._balance_cache[eng] = str(res.get("summary") or "Unavailable")
            except Exception as exc:
                self._balance_cache[eng] = f"Error: {exc}"
        self.rebuild_view()
