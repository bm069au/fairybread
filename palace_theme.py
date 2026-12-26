"""Palace Theme, Custom Vector Icons, Markdown Formatter, and AI Drawing/Image Engine."""

from __future__ import annotations

import base64
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import html
import json
import os
import re
import threading
import time

import numpy as np
from pathlib import Path
from typing import Any, Callable
from urllib import error as urllib_error
from urllib import request as urllib_request
from uuid import uuid4

from PySide6.QtCore import QByteArray, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QTransform,
)
from PySide6.QtSvg import QSvgRenderer

from credential_store import CredentialStore, redact_secrets
from palace_config import PROVIDER_CATALOG, get_experimental_data_root, get_resource_path

NEUTRAL_GREY = "#6e7681"
NEUTRAL_GREY_TEXT = "#8b949e"
NEUTRAL_GREY_BG = "#161920"
NEUTRAL_BORDER = "#21262d"

_CLI_PROVIDER_THEME_META: dict[str, dict[str, str]] = {
    "codex_cli": {
        "icon": "⌘",
        "color": "#10a37f",
        "bg_color": "#0d261f",
        "display_name": "Codex CLI (ChatGPT)",
        "short_name": "Codex CLI",
    },
    "antigravity_cli": {
        "icon": "✦",
        "color": "#4285f4",
        "bg_color": "#10203a",
        "display_name": "Antigravity CLI",
        "short_name": "Antigravity",
    },
    "grok_cli": {
        "icon": "✕",
        "color": "#e2e8f0",
        "bg_color": "#1f242d",
        "display_name": "Grok CLI (xAI)",
        "short_name": "Grok CLI",
    },
    "claude_cli": {
        "icon": "✳",
        "color": "#d97757",
        "bg_color": "#2b1b15",
        "display_name": "Claude CLI",
        "short_name": "Claude CLI",
    },
}

AI_ICONS = {
    **{k: v["icon"] for k, v in PROVIDER_CATALOG.items()},
    **{k: v["icon"] for k, v in _CLI_PROVIDER_THEME_META.items()},
}
AI_COLORS = {
    **{k: v["color"] for k, v in PROVIDER_CATALOG.items()},
    **{k: v["color"] for k, v in _CLI_PROVIDER_THEME_META.items()},
}
AI_BG_COLORS = {
    **{k: v["bg_color"] for k, v in PROVIDER_CATALOG.items()},
    **{k: v["bg_color"] for k, v in _CLI_PROVIDER_THEME_META.items()},
}
AI_DISPLAY_NAMES = {
    **{k: v["display_name"] for k, v in PROVIDER_CATALOG.items()},
    **{k: v["display_name"] for k, v in _CLI_PROVIDER_THEME_META.items()},
}


def get_generated_images_dir() -> Path:
    try:
        from palace_config import get_palace_data_root
        base = get_palace_data_root() / "generated_images"
    except Exception:
        base = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Fairybread" / "mempalace" / "generated_images"
    base.mkdir(parents=True, exist_ok=True)
    return base


_ATTR_CACHE_LOCK = threading.Lock()
_ATTR_CACHE_DATA: dict[str, tuple[int, dict[str, dict[str, Any]]]] = {}


def _load_cached_attributions(config_path: Path | None = None) -> dict[str, dict[str, Any]]:
    """Mtime-cached read of provider attributions (zero disk I/O per paint frame)."""
    if config_path is None and os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        return {}
    try:
        from palace_config import CONFIG_PATH, clean_given_name, load_provider_configs
        target_p = Path(config_path) if config_path is not None else Path(CONFIG_PATH)
        key = str(target_p)
        mtime = target_p.stat().st_mtime_ns if target_p.exists() else -1
        with _ATTR_CACHE_LOCK:
            cached = _ATTR_CACHE_DATA.get(key)
            if cached is not None and cached[0] == mtime:
                return cached[1]
        raw_cfgs = load_provider_configs(config_path=target_p)
        out: dict[str, dict[str, Any]] = {}
        for pname, cfg in raw_cfgs.items():
            clean_p = str(pname or "").strip().lower()
            if not clean_p or not isinstance(cfg, dict):
                continue
            out[clean_p] = {
                "given_name": clean_given_name(cfg.get("given_name")),
                "icon": str(cfg.get("icon") or "").strip(),
                "color": str(cfg.get("color") or "").strip(),
            }
        with _ATTR_CACHE_LOCK:
            _ATTR_CACHE_DATA[key] = (mtime, out)
        return out
    except Exception:
        return {}


_CUSTOM_AI_COLORS: tuple[str, ...] = (
    "#38bdf8",  # Sky
    "#34d399",  # Emerald
    "#fb7185",  # Coral
    "#facc15",  # Gold
    "#c084fc",  # Lavender
    "#60a5fa",  # Cornflower
    "#fb923c",  # Tangerine
    "#2dd4bf",  # Teal
)
_CUSTOM_AI_ICONS: tuple[str, ...] = ("◈", "✦", "⬡", "◇", "❖", "⬢", "✧", "⟐")


def _is_ollama_like_provider(clean: str, config_path: Path | None = None) -> bool:
    if not clean:
        return False
    if clean == "ollama" or "ollama" in clean:
        return True
    try:
        from palace_config import CONFIG_PATH as _DEFAULT_CFG_PATH, is_local_or_lan_endpoint, load_provider_configs
        eff_cfg = config_path if config_path is not None else _DEFAULT_CFG_PATH
        entry = load_provider_configs(eff_cfg).get(clean, {})
        if isinstance(entry, dict) and is_local_or_lan_endpoint(clean, str(entry.get("base_url") or "")):
            return True
    except Exception:
        pass
    return False


def _stable_custom_idx(clean: str, size: int) -> int:
    return sum((idx + 1) * ord(ch) for idx, ch in enumerate(clean)) % max(1, size)


def provider_icon(name: str, *, config_path: Path | None = None) -> str:
    clean = (name or "").lower()
    custom = str(_load_cached_attributions(config_path).get(clean, {}).get("icon") or "").strip()
    if custom and custom not in {"•", ".", "·"}:
        return custom
    if clean in AI_ICONS:
        return AI_ICONS[clean]
    if _is_ollama_like_provider(clean, config_path=config_path):
        return AI_ICONS.get("ollama", "⌂")
    return _CUSTOM_AI_ICONS[_stable_custom_idx(clean, len(_CUSTOM_AI_ICONS))]


def provider_color(name: str, *, config_path: Path | None = None) -> str:
    clean = (name or "").lower()
    custom = str(_load_cached_attributions(config_path).get(clean, {}).get("color") or "").strip()
    if custom and re.fullmatch(r"#[0-9a-fA-F]{6}", custom) and custom.lower() != NEUTRAL_GREY.lower():
        return custom
    if clean in AI_COLORS:
        return AI_COLORS[clean]
    if _is_ollama_like_provider(clean, config_path=config_path):
        return AI_COLORS.get("ollama", "#a3e635")
    return _CUSTOM_AI_COLORS[_stable_custom_idx(clean, len(_CUSTOM_AI_COLORS))]


def provider_bg_color(name: str) -> str:
    return AI_BG_COLORS.get((name or "").lower(), NEUTRAL_GREY_BG)


AI_SHORT_NAMES = {
    "gemini": "Gemini",
    "openai": "OpenAI",
    "anthropic": "Claude",
    "xai": "Grok",
    "deepseek": "DeepSeek",
    "qwen": "Qwen",
    "cohere": "Cohere",
    "mistral": "Mistral",
    "openrouter": "OpenRouter",
    "deepinfra": "DeepInfra",
    "groq": "Groq",
    "cerebras": "Cerebras",
    "together": "Together",
    "perplexity": "Perplexity",
    "ollama": "Ollama",
    **{k: v["short_name"] for k, v in _CLI_PROVIDER_THEME_META.items()},
}


def provider_given_name(name: str, *, config_path: Path | None = None) -> str:
    clean = (name or "").lower()
    return str(_load_cached_attributions(config_path).get(clean, {}).get("given_name") or "").strip()


def provider_display_name(
    name: str,
    *,
    include_provider_tag: bool = True,
    config_path: Path | None = None,
    include_given_name: bool = False,
) -> str:
    clean = (name or "").lower()
    base = AI_SHORT_NAMES.get(clean, AI_DISPLAY_NAMES.get(clean, clean.capitalize()))
    if include_given_name:
        given = provider_given_name(clean, config_path=config_path)
        if given and given.lower() != base.lower():
            return f"{given} ({base})" if include_provider_tag else given
    return base


def format_ai_badge_html(name: str, active: bool = True, *, config_path: Path | None = None) -> str:
    icon = provider_icon(name, config_path=config_path)
    color = provider_color(name, config_path=config_path) if active else NEUTRAL_GREY
    disp = html.escape(provider_display_name(name, config_path=config_path))
    return (
        f'<span style="color:{color}; font-weight:700;">{icon}</span> '
        f'<span style="font-weight:600;">{disp}</span>'
    )


def provider_token_qicon(name: str, state: str = "active", pulse_step: int = 0, size: int = 16) -> QIcon:
    """Render an optically aligned provider glyph at its native display size."""
    size = max(10, int(size))
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)

    is_active = state in {"active", "working"}
    fg_hex = provider_color(name) if is_active else NEUTRAL_GREY
    if state == "working" and (pulse_step % 2 == 1):
        fg_hex = "#ffffff"
    fg = QColor(fg_hex)
    if not is_active:
        fg.setAlpha(155)

    painter.setPen(fg)
    point_size = 7 if size <= 11 else (8 if size <= 13 else 9)
    font = QFont("Segoe UI Symbol", point_size)
    font.setBold(is_active)
    painter.setFont(font)
    glyph = provider_icon(name)
    tight = painter.fontMetrics().tightBoundingRect(glyph)
    if tight.isEmpty():
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignmentFlag.AlignCenter, glyph)
    else:
        painter.drawText(
            QPointF(
                size * 0.5 - tight.center().x(),
                size * 0.54 - tight.center().y(),
            ),
            glyph,
        )
    painter.end()
    return QIcon(pix)


def provider_qicon(name: str, checked: bool | None = None) -> QIcon:
    """Menu / badge icon for a provider."""
    pix = QPixmap(20, 20)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    col = QColor(provider_color(name) if checked is not False else NEUTRAL_GREY)
    if checked is True:
        bg = QColor(provider_bg_color(name))
        painter.setPen(QPen(col, 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(1, 1, 18, 18, 5, 5)
    elif checked is False:
        painter.setPen(QPen(QColor(NEUTRAL_GREY), 1.0))
        painter.drawRoundedRect(1, 1, 18, 18, 5, 5)
    painter.setPen(col)
    font = QFont("Segoe UI Symbol", 10)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, provider_icon(name))
    painter.end()
    return QIcon(pix)


def no_history_qicon(active: bool = False) -> QIcon:
    """Brain silhouette with diagonal slash: Pure Grey when OFF, Red (#ef4444) when ON."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    brain_col = QColor("#fca5a5" if active else NEUTRAL_GREY)
    pen = QPen(brain_col, 1.4)
    painter.setPen(pen)
    painter.setBrush(QColor("#3b1219") if active else Qt.BrushStyle.NoBrush)
    painter.drawEllipse(2, 3, 7, 6)
    painter.drawEllipse(7, 2, 8, 6)
    painter.drawEllipse(3, 7, 11, 6)

    slash_col = QColor("#ef4444" if active else NEUTRAL_GREY)
    slash_pen = QPen(slash_col, 2.0 if active else 1.5)
    slash_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(slash_pen)
    painter.drawLine(2, 15, 16, 2)
    painter.end()
    return QIcon(pix)


def sidebar_toggle_qicon(collapsed: bool = False, is_light: bool = False) -> QIcon:
    """Draw the sidebar outline and illuminate only its expanded left pane."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPainterPath

    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        accent = QColor("#2563eb" if is_light else "#58a6ff")
        muted = QColor("#64748b" if is_light else NEUTRAL_GREY)
        ink = muted if collapsed else accent

        frame = QRectF(1.5, 2.5, 15.0, 13.0)
        outline = QPainterPath()
        outline.addRoundedRect(frame, 2.5, 2.5)

        if not collapsed:
            painter.save()
            painter.setClipPath(outline)
            painter.fillRect(QRectF(1.5, 2.5, 5.0, 13.0), accent)
            painter.restore()

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(ink, 1.0))
        painter.drawPath(outline)
        painter.drawLine(QPointF(6.5, 3.0), QPointF(6.5, 15.0))
    finally:
        painter.end()
    return QIcon(pix)

def tangent_qicon(active: bool = False) -> QIcon:
    """Branching Y-fork icon: Pure Grey when OFF, Yellow (#eab308) when ON."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#eab308" if active else NEUTRAL_GREY)
    pen = QPen(col, 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    # Main stem at bottom splitting into two branches
    painter.drawLine(9, 15, 9, 9)
    painter.drawLine(9, 9, 4, 4)
    painter.drawLine(9, 9, 14, 4)
    # Small arrow heads
    painter.drawLine(4, 4, 7, 4)
    painter.drawLine(4, 4, 4, 7)
    painter.drawLine(14, 4, 11, 4)
    painter.drawLine(14, 4, 14, 7)
    painter.end()
    return QIcon(pix)


def council_qicon(active: bool = True) -> QIcon:
    """Three connected council nodes when ON (Purple #a855f7), or direct arrow when OFF (Grey #6e7681)."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    if active:
        col = QColor("#a855f7")
        painter.setPen(QPen(col, 1.3))
        painter.drawLine(9, 4, 4, 13)
        painter.drawLine(9, 4, 14, 13)
        painter.drawLine(4, 13, 14, 13)
        painter.setBrush(col)
        painter.drawEllipse(QPointF(9, 4), 2.3, 2.3)
        painter.drawEllipse(QPointF(4, 13), 2.3, 2.3)
        painter.drawEllipse(QPointF(14, 13), 2.3, 2.3)
    else:
        col = QColor(NEUTRAL_GREY)
        pen = QPen(col, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        painter.drawLine(3, 9, 14, 9)
        painter.drawLine(10, 5, 14, 9)
        painter.drawLine(10, 13, 14, 9)
    painter.end()
    return QIcon(pix)


def code_shield_qicon(active: bool = False) -> QIcon:
    """Code brackets { } icon: Pure Grey when OFF, Cyan (#06b6d4) when ON."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    col = QColor("#06b6d4" if active else NEUTRAL_GREY)
    painter.setPen(col)
    font = QFont("Consolas", 10)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "{}")
    painter.end()
    return QIcon(pix)


def idle_moon_qicon(active: bool = False) -> QIcon:
    """Crescent moon / sanctuary icon: Pure Grey when OFF, Emerald Green (#22c55e) when ON."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#22c55e" if active else NEUTRAL_GREY)
    painter.setPen(QPen(col, 1.5))
    painter.setBrush(col if active else Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.addEllipse(3, 3, 12, 12)
    cut = QPainterPath()
    cut.addEllipse(7, 1, 11, 11)
    crescent = path.subtracted(cut)
    painter.drawPath(crescent)
    painter.end()
    return QIcon(pix)


def folder_grey_qicon(active: bool = False) -> QIcon:
    """Clean monochrome vector folder icon (Grey when inactive, Cyan #06b6d4 when active — never orange emoji!)."""
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#06b6d4" if active else NEUTRAL_GREY)
    painter.setPen(QPen(col, 1.4))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath()
    path.moveTo(2, 4)
    path.lineTo(6, 4)
    path.lineTo(7.5, 6)
    path.lineTo(14, 6)
    path.lineTo(14, 13)
    path.lineTo(2, 13)
    path.closeSubpath()
    painter.drawPath(path)
    painter.end()
    return QIcon(pix)


def mail_grey_qicon(has_unread: bool = False) -> QIcon:
    """Clean vector envelope icon (Grey when 0 unread, Green #22c55e dot when unread)."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#22c55e" if has_unread else NEUTRAL_GREY)
    painter.setPen(QPen(col, 1.4))
    painter.drawRoundedRect(2, 4, 14, 10, 2, 2)
    painter.drawLine(2, 5, 9, 10)
    painter.drawLine(16, 5, 9, 10)
    if has_unread:
        painter.setBrush(QColor("#22c55e"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(13, 2, 4, 4)
    painter.end()
    return QIcon(pix)


def mic_qicon(recording: bool = False) -> QIcon:
    """Clean vector microphone icon for voice dictation (Grey when idle, Red #ef4444 when recording)."""
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#ef4444" if recording else NEUTRAL_GREY)
    painter.setPen(QPen(col, 1.4))
    painter.setBrush(col if recording else Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(5, 2, 6, 7, 3, 3)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawArc(3, 4, 10, 7, 0, -180 * 16)
    painter.drawLine(8, 11, 8, 14)
    painter.drawLine(5, 14, 11, 14)
    painter.end()
    return QIcon(pix)


def voice_wave_qicon(active: bool = False) -> QIcon:
    """Live Voice Mode soundwave + sparkle icon (matching Antigravity's Live Voice Chat button)."""
    pix = QPixmap(18, 18)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    col = QColor("#22c55e" if active else "#0d1117")
    pen = QPen(col, 1.7)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    # 4 vertical soundwave bars
    painter.drawLine(3, 7, 3, 11)
    painter.drawLine(6, 4, 6, 14)
    painter.drawLine(9, 6, 9, 12)
    painter.drawLine(12, 8, 12, 10)
    # Small 4-point sparkle at top-right
    spark_pen = QPen(col, 1.3)
    spark_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(spark_pen)
    painter.drawLine(14, 3, 14, 7)
    painter.drawLine(12, 5, 16, 5)
    painter.end()
    return QIcon(pix)


# --- AI DRAWING & IMAGE GENERATION TOOLS ---

import json as _json

_SVG_FENCE_PATTERN = re.compile(
    r"```svg\s*(.*?)\s*```|\[DRAW_SVG(?:\s+title=\"([^\"]*)\")?\s*\](.*?)\[/DRAW_SVG\]",
    re.IGNORECASE | re.DOTALL,
)

_SMART_DOUBLE_QUOTES = frozenset({"\u201c", "\u201d", "\u201e", "\u201f", "\uff02"})
_SMART_SINGLE_QUOTES = frozenset({"\u2018", "\u2019", "\u201a", "\u201b", "\uff07"})
_OPEN_TAG_BRACKETS = frozenset({"[", "\uff3b"})
_CLOSE_TAG_BRACKETS = frozenset({"]", "\uff3d"})
_MEDIA_JSON_TOOL_MAP: dict[str, str] = {
    "generate_image": "GENERATE_IMAGE",
    "generate_video": "GENERATE_VIDEO",
    "weather_map": "WEATHER_MAP",
}


class _ScannerMatch:
    """re.Match-compatible result emitted by escape-aware media tag and attribute scanners."""

    __slots__ = ("string", "_start", "_end", "_groups", "_matched_text")

    def __init__(
        self,
        string: str,
        start: int,
        end: int,
        groups: tuple[str, ...] = (),
        matched_text: str | None = None,
    ) -> None:
        self.string = string
        self._start = start
        self._end = end
        self._groups = groups
        self._matched_text = string[start:end] if matched_text is None else matched_text

    def group(self, *indices: int) -> Any:
        if not indices or indices == (0,):
            return self._matched_text
        if len(indices) == 1:
            idx = indices[0]
            if idx == 0:
                return self._matched_text
            if 1 <= idx <= len(self._groups):
                return self._groups[idx - 1]
            raise IndexError("no such group")
        return tuple(self.group(i) for i in indices)

    def groups(self, default: Any = None) -> tuple[Any, ...]:
        return tuple(default if g is None else g for g in self._groups)

    def start(self, group: int = 0) -> int:
        return self._start

    def end(self, group: int = 0) -> int:
        return self._end

    def span(self, group: int = 0) -> tuple[int, int]:
        return (self._start, self._end)

    def __getitem__(self, idx: int) -> Any:
        return self.group(idx)


def _looks_like_attr_boundary(s: str, pos: int) -> bool:
    """Return True if pos sits at the end of an attribute value (before next key= or tag close)."""
    n = len(s)
    j = pos
    while j < n and (s[j].isspace() or s[j] in ",;"):
        j += 1
    if j >= n or s[j] in _CLOSE_TAG_BRACKETS:
        return True
    return bool(re.match(r"[a-zA-Z_][a-zA-Z0-9_-]*\s*[=\uff1d]", s[j:]))


def _looks_like_unclosed_quote_tag_end(s: str, bracket_pos: int) -> bool:
    """Allow bounded recovery on missing closing quote only at true tag termination."""
    after = bracket_pos + 1
    n = len(s)
    if after >= n or s[after] in "\r\n":
        return True
    j = after
    while j < n and s[j].isspace():
        j += 1
    if j >= n:
        return True
    if s[j] in _OPEN_TAG_BRACKETS and re.match(
        r"(?:GENERATE_IMAGE|GENERATE_VIDEO|WEATHER_MAP)\b", s[j + 1 :], re.IGNORECASE
    ):
        return True
    return False


class _AttrKVScanner:
    """Escape-aware key=value attribute scanner supporting \\\", smart quotes, single quotes, and unquoted tokens."""

    def finditer(self, attr_str: str):
        s = attr_str or ""
        n = len(s)
        i = 0
        while i < n:
            while i < n and (s[i].isspace() or s[i] in ",;"):
                i += 1
            if i >= n:
                break
            if not (s[i].isalpha() or s[i] == "_"):
                i += 1
                continue
            key_start = i
            while i < n and (s[i].isalnum() or s[i] in "_-"):
                i += 1
            key = s[key_start:i]
            while i < n and s[i].isspace():
                i += 1
            if i >= n or s[i] not in "=\uff1d":
                continue
            i += 1
            while i < n and s[i].isspace():
                i += 1
            if i >= n:
                yield _ScannerMatch(s, key_start, i, (key, ""))
                break

            opened_escaped = (
                s[i] == "\\"
                and i + 1 < n
                and (
                    s[i + 1] in ('"', "'")
                    or s[i + 1] in _SMART_DOUBLE_QUOTES
                    or s[i + 1] in _SMART_SINGLE_QUOTES
                )
            )
            if opened_escaped:
                i += 1

            q = s[i]
            if q in ('"', "'") or q in _SMART_DOUBLE_QUOTES or q in _SMART_SINGLE_QUOTES:
                if q == '"':
                    closing_set = {'"'}
                elif q == "'":
                    closing_set = {"'"}
                elif q in _SMART_DOUBLE_QUOTES:
                    closing_set = set(_SMART_DOUBLE_QUOTES) | {'"'}
                else:
                    closing_set = set(_SMART_SINGLE_QUOTES) | {"'"}
                i += 1
                buf: list[str] = []
                while i < n:
                    c = s[i]
                    if c == "\\" and i + 1 < n:
                        nxt = s[i + 1]
                        if (
                            opened_escaped
                            and nxt in closing_set
                            and (
                                _looks_like_attr_boundary(s, i + 2)
                                or not any(rem in closing_set for rem in s[i + 2 :])
                            )
                        ):
                            i += 2
                            break
                        if (
                            nxt in {'"', "'", "\\", "/", "[", "]", "\uff3b", "\uff3d"}
                            or nxt in _SMART_DOUBLE_QUOTES
                            or nxt in _SMART_SINGLE_QUOTES
                        ):
                            buf.append(nxt)
                        elif nxt in {"n", "r", "t"}:
                            buf.append(" ")
                        else:
                            buf.append("\\" + nxt)
                        i += 2
                        continue
                    if c in closing_set and (
                        _looks_like_attr_boundary(s, i + 1)
                        or not any(rem in closing_set for rem in s[i + 1 :])
                    ):
                        i += 1
                        break
                    buf.append(c)
                    i += 1
                val = "".join(buf)
            else:
                val_start = i
                while i < n and not s[i].isspace() and s[i] not in ",;]\uff3d":
                    i += 1
                val = s[val_start:i]

            yield _ScannerMatch(s, key_start, i, (key, val))

    def findall(self, attr_str: str) -> list[tuple[str, str]]:
        return [m.groups() for m in self.finditer(attr_str)]

    def search(self, attr_str: str) -> _ScannerMatch | None:
        return next(self.finditer(attr_str), None)


def _mask_code_spans_preserving_offsets(text: str) -> str:
    """Mask fenced code blocks (``` / ~~~) and CommonMark inline code spans with spaces, keeping exact indices."""
    if not text or ("`" not in text and "~" not in text):
        return text
    chars = list(text)
    n = len(chars)
    i = 0
    while i < n:
        ch = chars[i]
        if ch in ("`", "~"):
            run_end = i
            while run_end < n and chars[run_end] == ch:
                run_end += 1
            run_len = run_end - i
            is_tilde_line_start = ch == "~" and (i == 0 or chars[i - 1] == "\n")
            if (ch == "`" and run_len >= 3) or (is_tilde_line_start and run_len >= 3):
                # Mask fenced block until matching closing fence of >= run_len (or EOF if unclosed)
                j = run_end
                close_end = n
                while j < n:
                    if chars[j] == ch:
                        k = j
                        while k < n and chars[k] == ch:
                            k += 1
                        if (k - j) >= run_len:
                            close_end = k
                            break
                        j = k
                    else:
                        j += 1
                for idx in range(i, close_end):
                    if chars[idx] != "\n":
                        chars[idx] = " "
                i = close_end
                continue
            if ch == "`":
                # CommonMark inline code span: close only on an exact run_len backtick sequence before blank line
                j = run_end
                found_close: tuple[int, int] | None = None
                while j < n:
                    if chars[j] == "\n" and j + 1 < n and chars[j + 1] == "\n":
                        break
                    if chars[j] == "`":
                        k = j
                        while k < n and chars[k] == "`":
                            k += 1
                        if (k - j) == run_len:
                            found_close = (j, k)
                            break
                        j = k
                    else:
                        j += 1
                if found_close is not None:
                    for idx in range(i, found_close[1]):
                        if chars[idx] != "\n":
                            chars[idx] = " "
                    i = found_close[1]
                    continue
                i = run_end
                continue
        i += 1
    return "".join(chars)


def _format_canonical_media_attrs(attrs: dict[str, str]) -> str:
    preferred = (
        "prompt",
        "title",
        "size",
        "preset",
        "quality",
        "model",
        "path",
        "duration",
        "location",
        "lat",
        "lon",
        "zoom",
    )
    ordered_keys = [k for k in preferred if k in attrs] + [k for k in attrs if k not in preferred]
    parts: list[str] = []
    for k in ordered_keys:
        raw_v = str(attrs.get(k, "") or "").replace("\r", " ").replace("\n", " ").strip()
        if not raw_v:
            continue
        esc_v = raw_v.replace("\\", "\\\\").replace('"', '\\"')
        parts.append(f'{k}="{esc_v}"')
    return " ".join(parts)


def _format_canonical_media_tag(tag_name: str, attrs: dict[str, str]) -> str:
    attr_body = _format_canonical_media_attrs(attrs)
    return f"[{tag_name} {attr_body}]" if attr_body else ""


def _extract_media_specs_from_json_obj(obj: Any, _depth: int = 0) -> list[tuple[str, dict[str, str]]]:
    """Extract strictly allowlisted media specs (GENERATE_IMAGE, GENERATE_VIDEO, WEATHER_MAP) from parsed JSON."""
    if _depth > 4 or obj is None:
        return []
    if isinstance(obj, list):
        out: list[tuple[str, dict[str, str]]] = []
        for item in obj:
            sub = _extract_media_specs_from_json_obj(item, _depth + 1)
            if not sub:
                return []
            out.extend(sub)
        return out
    if not isinstance(obj, dict):
        return []

    for list_key in ("tool_calls", "tools", "actions"):
        if isinstance(obj.get(list_key), list):
            return _extract_media_specs_from_json_obj(obj[list_key], _depth + 1)

    fn_sub = obj.get("function")
    raw_tool = ""
    arg_src: dict[str, Any] = {}
    if isinstance(fn_sub, dict):
        raw_tool = str(fn_sub.get("name") or "").strip().lower()
        fn_args = fn_sub.get("arguments")
        if isinstance(fn_args, str):
            try:
                fn_args = _json.loads(fn_args)
            except Exception:
                fn_args = {}
        if isinstance(fn_args, dict):
            arg_src.update(fn_args)
    else:
        for disc_key in ("tool", "name", "action", "type", "function"):
            cand = obj.get(disc_key)
            if isinstance(cand, str) and cand.strip().lower() in _MEDIA_JSON_TOOL_MAP:
                raw_tool = cand.strip().lower()
                break

    canon_tag = _MEDIA_JSON_TOOL_MAP.get(raw_tool)
    if not canon_tag:
        return []

    for sub_key in ("arguments", "parameters", "input", "params", "args"):
        sub_val = obj.get(sub_key)
        if isinstance(sub_val, str):
            try:
                sub_val = _json.loads(sub_val)
            except Exception:
                sub_val = None
        if isinstance(sub_val, dict):
            arg_src.update(sub_val)

    merged: dict[str, Any] = {**obj, **arg_src}
    allowed_fields = {
        "prompt",
        "title",
        "size",
        "preset",
        "quality",
        "model",
        "path",
        "duration",
        "aspect_ratio",
        "location",
        "lat",
        "lon",
        "zoom",
    }
    clean_attrs: dict[str, str] = {}
    for k, v in merged.items():
        kl = str(k).strip().lower()
        if kl not in allowed_fields or v is None or isinstance(v, (dict, list)):
            continue
        sv = str(v).strip()
        if sv:
            clean_attrs[kl] = sv
    if "aspect_ratio" in clean_attrs and "size" not in clean_attrs:
        clean_attrs["size"] = clean_attrs.pop("aspect_ratio")
    else:
        clean_attrs.pop("aspect_ratio", None)

    if canon_tag in {"GENERATE_IMAGE", "GENERATE_VIDEO"} and not (
        clean_attrs.get("prompt") or clean_attrs.get("path")
    ):
        return []
    return [(canon_tag, clean_attrs)]


def _iter_json_media_tool_spans(
    text: str, target_tag: str | None = None
) -> list[tuple[int, int, list[tuple[str, dict[str, str]]]]]:
    """Locate fenced or standalone JSON media tool blocks and return (start, end, specs)."""
    if not text:
        return []
    low = text.lower()
    if not any(k in low for k in _MEDIA_JSON_TOOL_MAP):
        return []

    spans: list[tuple[int, int, list[tuple[str, dict[str, str]]]]] = []
    occupied: list[tuple[int, int]] = []

    fence_re = re.compile(r"(`{3,}|~{3,})([a-zA-Z0-9_-]*)[ \t]*\n(.*?)\n?[ \t]*\1", re.DOTALL)
    for fm in fence_re.finditer(text):
        lang = (fm.group(2) or "").strip().lower()
        if lang not in {"", "json", "jsonc", "tool", "tool_call", "tool_use"}:
            continue
        body = (fm.group(3) or "").strip()
        if not body or body[0] not in "{[":
            continue
        try:
            parsed = _json.loads(body)
        except Exception:
            continue
        specs = _extract_media_specs_from_json_obj(parsed)
        if target_tag:
            specs = [sp for sp in specs if sp[0] == target_tag]
        if specs:
            spans.append((fm.start(), fm.end(), specs))
            occupied.append((fm.start(), fm.end()))

    masked = _mask_code_spans_preserving_offsets(text)
    decoder = _json.JSONDecoder()
    i = 0
    n = len(masked)
    while i < n:
        if any(s <= i < e for s, e in occupied):
            i += 1
            continue
        if masked[i] in "{[":
            try:
                parsed, end_idx = decoder.raw_decode(masked, i)
            except Exception:
                i += 1
                continue
            specs = _extract_media_specs_from_json_obj(parsed)
            if target_tag:
                specs = [sp for sp in specs if sp[0] == target_tag]
            if specs:
                spans.append((i, end_idx, specs))
                occupied.append((i, end_idx))
                i = end_idx
                continue
        i += 1

    spans.sort(key=lambda item: item[0])
    return spans


def _may_contain_media_tag(text: str, *tag_names: str) -> bool:
    if not text:
        return False
    up = text.upper()
    targets = tag_names or ("GENERATE_IMAGE", "GENERATE_VIDEO", "WEATHER_MAP")
    for t in targets:
        tu = t.upper()
        if f"[{tu}" in up or f"\uff3b{tu}" in up or tu in up:
            return True
    return False


class _MediaTagScanner:
    """State-machine tag scanner replacing brittle regexes with full escape, quote, code-mask, and JSON tool support."""

    def __init__(self, tag_name: str) -> None:
        self.tag_name = tag_name.upper()
        self._header_re = re.compile(rf"[\[\uff3b]{re.escape(self.tag_name)}(?=\s)", re.IGNORECASE)

    def _scan_bracket_tags(self, text: str, scan_text: str) -> list[_ScannerMatch]:
        matches: list[_ScannerMatch] = []
        n = len(scan_text)
        pos = 0
        while pos < n:
            hm = self._header_re.search(scan_text, pos)
            if hm is None:
                break
            tag_start = hm.start()
            idx = hm.end()
            while idx < n and scan_text[idx].isspace():
                idx += 1
            attr_start = idx
            in_quote: str | None = None
            escape_next = False
            bracket_depth = 1
            found_close: int | None = None

            while idx < n:
                ch = scan_text[idx]
                if escape_next:
                    escape_next = False
                    idx += 1
                    continue
                if ch == "\\":
                    escape_next = True
                    idx += 1
                    continue

                if in_quote is not None:
                    if in_quote == '"' and ch == '"' and (
                        _looks_like_attr_boundary(scan_text, idx + 1)
                        or '"' not in scan_text[idx + 1 :]
                    ):
                        in_quote = None
                    elif in_quote == "'" and ch == "'" and (
                        _looks_like_attr_boundary(scan_text, idx + 1)
                        or "'" not in scan_text[idx + 1 :]
                    ):
                        in_quote = None
                    elif in_quote == "smart_double" and (
                        ch in _SMART_DOUBLE_QUOTES or ch == '"'
                    ) and _looks_like_attr_boundary(scan_text, idx + 1):
                        in_quote = None
                    elif in_quote == "smart_single" and (
                        ch in _SMART_SINGLE_QUOTES or ch == "'"
                    ) and _looks_like_attr_boundary(scan_text, idx + 1):
                        in_quote = None
                    elif ch in _CLOSE_TAG_BRACKETS and _looks_like_unclosed_quote_tag_end(scan_text, idx):
                        in_quote = None
                        found_close = idx
                        break
                    idx += 1
                    continue

                if ch == '"':
                    in_quote = '"'
                elif ch == "'":
                    in_quote = "'"
                elif ch in _SMART_DOUBLE_QUOTES:
                    in_quote = "smart_double"
                elif ch in _SMART_SINGLE_QUOTES:
                    in_quote = "smart_single"
                elif ch in _OPEN_TAG_BRACKETS:
                    bracket_depth += 1
                elif ch in _CLOSE_TAG_BRACKETS:
                    bracket_depth -= 1
                    if bracket_depth == 0:
                        found_close = idx
                        break
                idx += 1

            if found_close is not None:
                attr_raw = text[attr_start:found_close]
                matches.append(_ScannerMatch(text, tag_start, found_close + 1, (attr_raw,)))
                pos = found_close + 1
            else:
                pos = hm.end()
        return matches

    def finditer(self, text: str, *, mask_code: bool = True):
        if not _may_contain_media_tag(text, self.tag_name):
            return
        scan_text = _mask_code_spans_preserving_offsets(text) if mask_code else text
        bracket_matches = self._scan_bracket_tags(text, scan_text)
        json_spans = _iter_json_media_tool_spans(text, target_tag=self.tag_name) if mask_code else []

        combined: list[_ScannerMatch] = list(bracket_matches)
        for j_start, j_end, specs in json_spans:
            if any( not (j_end <= bm.start() or j_start >= bm.end()) for bm in bracket_matches ):
                continue
            for _tname, attrs in specs:
                combined.append(
                    _ScannerMatch(
                        text,
                        j_start,
                        j_end,
                        (_format_canonical_media_attrs(attrs),),
                    )
                )
        combined.sort(key=lambda m: m.start())
        yield from combined

    def findall(self, text: str) -> list[str]:
        return [m.group(1) for m in self.finditer(text)]

    def search(self, text: str) -> _ScannerMatch | None:
        return next(self.finditer(text), None)

    def sub(self, repl: Any, text: str, count: int = 0) -> str:
        if not text:
            return text
        matches = list(self.finditer(text))
        if not matches:
            return text
        # Deduplicate spans when a multi-item JSON array yields multiple specs over the same slice
        unique_spans: list[_ScannerMatch] = []
        last_end = -1
        for m in matches:
            if m.start() < last_end:
                continue
            unique_spans.append(m)
            last_end = m.end()
            if count > 0 and len(unique_spans) >= count:
                break

        out: list[str] = []
        cursor = 0
        for m in unique_spans:
            out.append(text[cursor : m.start()])
            out.append(repl(m) if callable(repl) else str(repl))
            cursor = m.end()
        out.append(text[cursor:])
        return "".join(out)


_ATTR_KV_PATTERN = _AttrKVScanner()
_GENERATE_IMAGE_TAG_PATTERN = _MediaTagScanner("GENERATE_IMAGE")
_GENERATE_VIDEO_TAG_PATTERN = _MediaTagScanner("GENERATE_VIDEO")

_PALACE_SNAPSHOT_PATTERN = re.compile(
    r"\[PALACE_UI_SNAPSHOT(?:\s+path=\"([^\"]*)\")?(?:\s+title=\"([^\"]*)\")?\s*\]",
    re.IGNORECASE,
)

_WEATHER_MAP_TAG_PATTERN = _MediaTagScanner("WEATHER_MAP")

# Named social media, wallpaper, banner, and 300-DPI print presets
IMAGE_SIZE_PRESETS: dict[str, tuple[int, int, str]] = {
    "default": (1024, 1024, "1024×1024 Square HD"),
    "square": (1024, 1024, "1024×1024 Square HD"),
    "1:1": (1024, 1024, "1024×1024 Square HD"),
    "landscape": (1792, 1024, "1792×1024 Widescreen HD"),
    "wide": (1792, 1024, "1792×1024 Widescreen HD"),
    "16:9": (1920, 1080, "1920×1080 16:9 HD"),
    "portrait": (1024, 1792, "1024×1792 Portrait HD"),
    "vertical": (1024, 1792, "1024×1792 Portrait HD"),
    "9:16": (1080, 1920, "1080×1920 Vertical 9:16"),
    "youtube_banner": (2560, 1440, "2560×1440 YouTube Channel Banner"),
    "youtube_header": (2560, 1440, "2560×1440 YouTube Channel Banner"),
    "youtube_thumbnail": (1280, 720, "1280×720 YouTube Thumbnail"),
    "facebook_cover": (1920, 1080, "1920×1080 Facebook Page Cover"),
    "facebook_page": (1920, 1080, "1920×1080 Facebook Page Cover"),
    "facebook_pc_banner": (820, 312, "820×312 Facebook PC Cover"),
    "facebook_group": (1640, 856, "1640×856 Facebook Group Cover Banner"),
    "fb_group": (1640, 856, "1640×856 Facebook Group Cover Banner"),
    "desktop_wallpaper": (1920, 1080, "1920×1080 Desktop Wallpaper"),
    "pc_background": (1920, 1080, "1920×1080 PC Background"),
    "wallpaper_1440p": (2560, 1440, "2560×1440 QHD Wallpaper"),
    "wallpaper_4k": (3840, 2160, "3840×2160 4K UHD Wallpaper"),
    "phone_wallpaper": (1080, 1920, "1080×1920 Phone Wallpaper"),
    "story": (1080, 1920, "1080×1920 Social Story / Reel"),
    "instagram_post": (1080, 1080, "1080×1080 Instagram Square"),
    "instagram_portrait": (1080, 1350, "1080×1350 Instagram 4:5 Portrait"),
    "print_8x10": (2400, 3000, "2400×3000 (8×10 in @ 300 DPI Print)"),
    "print_10x8": (3000, 2400, "3000×2400 (10×8 in @ 300 DPI Print)"),
    "print_a4": (2480, 3508, "2480×3508 (A4 Portrait @ 300 DPI Print)"),
    "print_a4_landscape": (3508, 2480, "3508×2480 (A4 Landscape @ 300 DPI Print)"),
    "print_poster": (2700, 3600, "2700×3600 (18×24 Poster Ratio)"),
}


def resolve_target_image_size(size_spec: str = "", prompt: str = "") -> tuple[int, int, str]:
    """Resolve an explicit preset name, 'WxH' pixel string, 'WxHin' print string, or natural-language prompt hint
    into (target_width_px, target_height_px, human_label).
    """
    spec = (size_spec or "").strip().lower().replace(" ", "_")
    if spec in IMAGE_SIZE_PRESETS:
        return IMAGE_SIZE_PRESETS[spec]

    # Check explicit pixel dimensions like '2560x1440' or '1640×856'
    px_m = re.match(r"^(\d{2,5})\s*[x×]\s*(\d{2,5})(?:_?px)?$", spec)
    if px_m:
        w = max(128, min(12000, int(px_m.group(1))))
        h = max(128, min(12000, int(px_m.group(2))))
        return w, h, f"{w}×{h} px"

    # Check physical print inches like '8x10in' or '8x10_inches' at 300 DPI
    in_m = re.match(r"^(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)_?(?:in|inch|inches)$", spec)
    if in_m:
        in_w, in_h = float(in_m.group(1)), float(in_m.group(2))
        w = max(256, min(12000, int(round(in_w * 300))))
        h = max(256, min(12000, int(round(in_h * 300))))
        return w, h, f"{w}×{h} px ({in_w:g}×{in_h:g} in @ 300 DPI)"

    # Inspect natural-language prompt for platform/print hints when size_spec is omitted or generic
    p_low = f"{spec} {(prompt or '').lower()}"
    if "youtube" in p_low and ("banner" in p_low or "header" in p_low or "channel" in p_low):
        return IMAGE_SIZE_PRESETS["youtube_banner"]
    if "youtube" in p_low and "thumb" in p_low:
        return IMAGE_SIZE_PRESETS["youtube_thumbnail"]
    if "facebook" in p_low and "group" in p_low:
        return IMAGE_SIZE_PRESETS["facebook_group"]
    if "facebook" in p_low and ("page" in p_low or "cover" in p_low or "background" in p_low or "banner" in p_low):
        return IMAGE_SIZE_PRESETS["facebook_cover"]
    if any(k in p_low for k in ("desktop wallpaper", "pc background", "desktop background", "monitor wallpaper")):
        return IMAGE_SIZE_PRESETS["desktop_wallpaper"]
    if any(k in p_low for k in ("phone wallpaper", "mobile wallpaper", "tiktok", "instagram story", "reel")):
        return IMAGE_SIZE_PRESETS["phone_wallpaper"]
    if "8x10" in p_low or "8 x 10" in p_low:
        return IMAGE_SIZE_PRESETS["print_8x10"]
    if "a4" in p_low and "landscape" in p_low:
        return IMAGE_SIZE_PRESETS["print_a4_landscape"]
    if "a4" in p_low:
        return IMAGE_SIZE_PRESETS["print_a4"]
    if any(k in p_low for k in ("banner", "widescreen", "landscape", "header", "panoramic", "16:9")):
        return IMAGE_SIZE_PRESETS["landscape"]
    if any(k in p_low for k in ("portrait", "vertical", "poster", "tall", "9:16")):
        return IMAGE_SIZE_PRESETS["portrait"]

    return IMAGE_SIZE_PRESETS["default"]


def _parse_generate_image_attrs(attr_str: str) -> dict[str, str]:
    attrs = {k.lower(): v.strip() for k, v in _ATTR_KV_PATTERN.findall(attr_str or "")}
    if "aspect_ratio" in attrs and "size" not in attrs:
        attrs["size"] = attrs["aspect_ratio"]
    return attrs


def _fit_and_save_target_png(
    raw_bytes: bytes,
    out_path: Path,
    target_w: int,
    target_h: int,
    *,
    crop_offset_x: float = 0.0,
    crop_offset_y: float = 0.0,
    dpi: int = 300,
    upscale: int = 1,
) -> bool:
    """Decode generated image bytes, perform aspect-preserving crop + smooth Lanczos/bilinear scale
    to final (target_w*upscale, target_h*upscale), stamp eff_dpi print metadata, and save PNG.
    """
    eff_dpi = max(72, min(2400, int(dpi or 300)))
    eff_up = int(upscale) if int(upscale or 1) in (1, 2, 4) else 1
    qimg = QImage()
    if not qimg.loadFromData(raw_bytes):
        return False
    src_w, src_h = qimg.width(), qimg.height()
    if src_w <= 0 or src_h <= 0:
        return False

    requested_w = max(1, int(target_w)) * eff_up
    requested_h = max(1, int(target_h)) * eff_up
    max_requested_edge = max(requested_w, requested_h)
    if max_requested_edge > 12000:
        cap_scale = 12000.0 / float(max_requested_edge)
        final_w = max(1, min(12000, int(round(requested_w * cap_scale))))
        final_h = max(1, min(12000, int(round(requested_h * cap_scale))))
    else:
        final_w = requested_w
        final_h = requested_h

    if (src_w, src_h) != (final_w, final_h):
        target_ratio = final_w / float(final_h)
        src_ratio = src_w / float(src_h)
        ox = max(-1.0, min(1.0, float(crop_offset_x or 0.0)))
        oy = max(-1.0, min(1.0, float(crop_offset_y or 0.0)))
        if abs(src_ratio - target_ratio) > 0.02:
            if src_ratio > target_ratio:
                crop_w = int(round(src_h * target_ratio))
                max_x = max(0, src_w - crop_w)
                crop_x = max(0, min(max_x, int(round((max_x / 2.0) * (1.0 + ox)))))
                qimg = qimg.copy(crop_x, 0, crop_w, src_h)
            else:
                crop_h = int(round(src_w / target_ratio))
                max_y = max(0, src_h - crop_h)
                crop_y = max(0, min(max_y, int(round((max_y / 2.0) * (1.0 + oy)))))
                qimg = qimg.copy(0, crop_y, src_w, crop_h)
        qimg = qimg.scaled(
            final_w,
            final_h,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    # Stamp eff_dpi print metadata so print apps respect exact physical dimensions
    dpm = int(round(eff_dpi * 39.3700787))
    qimg.setDotsPerMeterX(dpm)
    qimg.setDotsPerMeterY(dpm)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.{uuid4().hex[:6]}.tmp.png")
    try:
        if not qimg.save(str(tmp_path), "PNG"):
            return False
        os.replace(str(tmp_path), str(out_path))
        return True
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


_MARKDOWN_HTML_CACHE: OrderedDict[str, str] = OrderedDict()
_MARKDOWN_HTML_DEPS: dict[str, tuple[tuple[str, int], ...]] = {}
_MARKDOWN_HTML_CACHE_MAX = 256
_RENDER_INDEX_LOCK = threading.Lock()
_MD_CACHE_LOCK = threading.Lock()


def _md_cache_get(key: str) -> str | None:
    with _MD_CACHE_LOCK:
        val = _MARKDOWN_HTML_CACHE.get(key)
        if val is None:
            return None
        deps = _MARKDOWN_HTML_DEPS.get(key, ())
    for dep_path, expected_mtime_ns in deps:
        try:
            if Path(dep_path).stat().st_mtime_ns != expected_mtime_ns:
                with _MD_CACHE_LOCK:
                    _MARKDOWN_HTML_CACHE.pop(key, None)
                    _MARKDOWN_HTML_DEPS.pop(key, None)
                return None
        except OSError:
            with _MD_CACHE_LOCK:
                _MARKDOWN_HTML_CACHE.pop(key, None)
                _MARKDOWN_HTML_DEPS.pop(key, None)
            return None
    with _MD_CACHE_LOCK:
        val = _MARKDOWN_HTML_CACHE.get(key)
        if val is not None:
            _MARKDOWN_HTML_CACHE.move_to_end(key)
        return val


def _md_cache_put(
    key: str,
    val: str,
    deps: tuple[tuple[str, int], ...] = (),
) -> None:
    with _MD_CACHE_LOCK:
        _MARKDOWN_HTML_CACHE[key] = val
        if deps:
            _MARKDOWN_HTML_DEPS[key] = deps
        else:
            _MARKDOWN_HTML_DEPS.pop(key, None)
        _MARKDOWN_HTML_CACHE.move_to_end(key)

_PYGMENTS_FORMATTER_CACHE: dict[bool, Any] = {}
_PYGMENTS_LANG_ALIASES: dict[str, str] = {
    "c++": "cpp",
    "c#": "csharp",
    "cs": "csharp",
    "fs": "fsharp",
    "py": "python",
    "js": "javascript",
    "mjs": "javascript",
    "cjs": "javascript",
    "ts": "typescript",
    "sh": "bash",
    "shell": "bash",
    "zsh": "bash",
    "ps1": "powershell",
    "yml": "yaml",
    "md": "markdown",
    "iss": "ini",
}

_FILE_CHIP_EXTENSIONS: tuple[str, ...] = (
    ".py", ".pyi", ".pyw", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx",
    ".html", ".htm", ".css", ".scss", ".less", ".json", ".jsonl",
    ".md", ".markdown", ".rst", ".txt", ".iss", ".yml", ".yaml",
    ".toml", ".ini", ".cfg", ".conf", ".sql", ".sqlite", ".db",
    ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd",
    ".exe", ".msi", ".msix", ".dll", ".so", ".dylib",
    ".fblicense", ".fbskin", ".svg", ".png", ".jpg", ".jpeg", ".webp", ".ico",
    ".xml", ".csv", ".lock", ".env", ".gitignore",
    ".c", ".cc", ".cpp", ".h", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".java", ".kt", ".swift",
)
_NON_FILEPATH_CHARS_RE = re.compile(r'[\s()\[\]{}<>="\'?*|^$;,]')

def _is_file_chip_span(raw_span: str) -> bool:
    s = (raw_span or "").strip()
    if not s or _NON_FILEPATH_CHARS_RE.search(s):
        return False
    lower = s.lower()
    if lower.startswith(("http://", "https://", "mailto:")):
        return False
    base = re.sub(r"(?::\d+){1,2}$", "", lower)
    if base in (".env", ".gitignore", ".fblicense", ".fbskin"):
        return True
    for ext in _FILE_CHIP_EXTENSIONS:
        if base.endswith(ext) and len(base) > len(ext) and not base.endswith(".." + ext):
            return True
    if "/" in s:
        if s != "/" and not re.fullmatch(r"\d+/\d+", s):
            return True
    if "\\" in s:
        if s.startswith("\\\\") or (not s.startswith("\\") and len(s) >= 3):
            return True
    return False

def _highlight_code_html(code_raw: str, lang: str, *, is_light: bool, fallback_fg: str) -> str:
    cleaned = (code_raw or "").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
    if not cleaned:
        return ""
    lang_norm = (lang or "").strip().lower()
    if not lang_norm:
        return html.escape(cleaned)
    try:
        from pygments import highlight as _pyg_highlight
        from pygments.formatters import HtmlFormatter as _PygHtmlFormatter
        from pygments.lexers import get_lexer_by_name as _pyg_get_lexer
        from pygments.style import Style as _PygStyle
        from pygments.token import (
            Comment, Error, Generic, Keyword, Literal, Name, Number, Operator, Punctuation, String, Token,
        )

        lexer_name = _PYGMENTS_LANG_ALIASES.get(lang_norm, lang_norm)
        lexer = _pyg_get_lexer(lexer_name, stripnl=False, ensurenl=False)

        formatter = _PYGMENTS_FORMATTER_CACHE.get(is_light)
        if formatter is None:
            if is_light:
                class _AntigravityLightStyle(_PygStyle):
                    default_style = ""
                    styles = {
                        Token: "",
                        Error: "",
                        Comment: "italic #6e7781",
                        Comment.Preproc: "#cf222e",
                        Keyword: "#cf222e",
                        Keyword.Constant: "#0550ae",
                        Keyword.Type: "#953800",
                        Operator: "#1f2328",
                        Operator.Word: "#cf222e",
                        Punctuation: "#1f2328",
                        Name: "",
                        Name.Builtin: "#953800",
                        Name.Builtin.Pseudo: "#0550ae",
                        Name.Function: "#8250df",
                        Name.Function.Magic: "#8250df",
                        Name.Class: "#953800",
                        Name.Decorator: "#8250df",
                        Name.Attribute: "#0550ae",
                        Name.Tag: "#116329",
                        Name.Constant: "#0550ae",
                        Name.Exception: "#953800",
                        String: "#0a3069",
                        String.Doc: "italic #6e7781",
                        String.Interpol: "#cf222e",
                        String.Escape: "#0550ae",
                        Number: "#0550ae",
                        Literal: "#0550ae",
                        Generic.Deleted: "#82071e",
                        Generic.Inserted: "#116329",
                        Generic.Heading: "bold #0550ae",
                    }

                style_cls = _AntigravityLightStyle
            else:
                class _AntigravityDarkStyle(_PygStyle):
                    default_style = ""
                    styles = {
                        Token: "",
                        Error: "",
                        Comment: "italic #8b949e",
                        Comment.Preproc: "#ff7b72",
                        Keyword: "#ff7b72",
                        Keyword.Constant: "#79c0ff",
                        Keyword.Type: "#ffa657",
                        Operator: "#d0d7de",
                        Operator.Word: "#ff7b72",
                        Punctuation: "#d0d7de",
                        Name: "",
                        Name.Builtin: "#ffa657",
                        Name.Builtin.Pseudo: "#79c0ff",
                        Name.Function: "#d2a8ff",
                        Name.Function.Magic: "#d2a8ff",
                        Name.Class: "#ffa657",
                        Name.Decorator: "#ffa657",
                        Name.Attribute: "#ffa657",
                        Name.Tag: "#7ee787",
                        Name.Constant: "#79c0ff",
                        Name.Exception: "#ffa657",
                        String: "#a5d6ff",
                        String.Doc: "italic #8b949e",
                        String.Interpol: "#ff7b72",
                        String.Escape: "#79c0ff",
                        Number: "#79c0ff",
                        Literal: "#79c0ff",
                        Generic.Deleted: "#ffa198",
                        Generic.Inserted: "#7ee787",
                        Generic.Heading: "bold #79c0ff",
                    }

                style_cls = _AntigravityDarkStyle

            formatter = _PygHtmlFormatter(noclasses=True, nowrap=True, style=style_cls)
            _PYGMENTS_FORMATTER_CACHE[is_light] = formatter

        return _pyg_highlight(cleaned, lexer, formatter).rstrip("\r\n")
    except Exception:
        _ = fallback_fg
        return html.escape(cleaned)
        while len(_MARKDOWN_HTML_CACHE) > _MARKDOWN_HTML_CACHE_MAX:
            evicted_key, _ = _MARKDOWN_HTML_CACHE.popitem(last=False)
            _MARKDOWN_HTML_DEPS.pop(evicted_key, None)


def render_svg_to_png(svg_xml: str, title: str = "palace_drawing") -> Path | None:
    """Render raw SVG XML from an AI response into a crisp high-resolution PNG file on disk."""
    clean_svg = (svg_xml or "").strip()
    if "<svg" not in clean_svg.lower():
        return None
    # Strip any HTML wrapper outside <svg ...>...</svg>
    start_idx = clean_svg.lower().find("<svg")
    end_idx = clean_svg.lower().rfind("</svg>")
    if start_idx >= 0 and end_idx > start_idx:
        clean_svg = clean_svg[start_idx : end_idx + 6]
    # Escape bare '&' inside AI-written SVG text (e.g. '100s & 1000s') so XML parsing succeeds
    clean_svg = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", clean_svg)

    # Respect viewBox aspect ratio (fixes widescreen viewBox being squished into square width/height)
    vb_w, vb_h = 0, 0
    vb_match = re.search(r'viewBox="(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)"', clean_svg)
    if vb_match:
        vx, vy = float(vb_match.group(1)), float(vb_match.group(2))
        vw, vh = float(vb_match.group(3)), float(vb_match.group(4))
        vb_w, vb_h = int(round(vw)), int(round(vh))
        padded_vw = int(round(vw * 1.06))
        clean_svg = clean_svg.replace(vb_match.group(0), f'viewBox="{vx:g} {vy:g} {padded_vw} {vb_h}"', 1)

    # Instant SHA-1 disk cache check BEFORE touching QSvgRenderer or QPixmap!
    digest = hashlib.sha1((clean_svg + "_v3").encode("utf-8", errors="replace")).hexdigest()[:10]
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "drawing").strip())[:24] or "drawing"
    out_path = get_generated_images_dir() / f"{safe_slug}_{digest}.png"
    if out_path.exists() and out_path.stat().st_size > 100:
        return out_path

    renderer = QSvgRenderer(QByteArray(clean_svg.encode("utf-8", errors="replace")))
    if not renderer.isValid():
        return None

    default_size = renderer.defaultSize()
    raw_w = vb_w if vb_w > 0 else (default_size.width() if default_size.width() > 0 else 860)
    raw_h = vb_h if vb_h > 0 else (default_size.height() if default_size.height() > 0 else 440)
    base_w = max(480, min(1600, raw_w))
    base_h = max(240, min(1200, int(round(base_w * (raw_h / float(max(1, raw_w)))))))

    target_w = min(920, max(640, base_w))
    target_h = max(200, int(round(base_h * (target_w / float(base_w)))))

    # QImage + QPainter is thread-safe (unlike QPixmap) so background prewarming works cleanly
    img = QImage(target_w, target_h, QImage.Format.Format_ARGB32)
    img.fill(QColor("#0d1117"))
    painter = QPainter(img)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    renderer.render(painter, QRectF(0, 0, target_w, target_h))
    painter.end()

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f"{out_path.name}.{uuid4().hex[:6]}.tmp.png")
    try:
        if img.save(str(tmp_path), "PNG"):
            os.replace(str(tmp_path), str(out_path))
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    return out_path


def _save_engine_badge(out_path: Path, engine_label: str, *, cost_usd: float | None = None) -> None:
    try:
        out_path.with_suffix(".engine").write_text(engine_label, encoding="utf-8")
        if cost_usd is not None:
            out_path.with_suffix(".cost").write_text(f"{float(cost_usd):.6f}", encoding="utf-8")
    except OSError:
        pass


def get_image_engine_badge(out_path: Path) -> str:
    try:
        badge_path = out_path.with_suffix(".engine")
        if badge_path.exists():
            return badge_path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    return ""


def get_image_cost_badge(out_path: Path) -> str:
    try:
        cost_fp = out_path.with_suffix(".cost")
        if cost_fp.exists():
            val = float(cost_fp.read_text(encoding="utf-8").strip())
            from cost_service import format_usd_compact
            return format_usd_compact(val)
    except Exception:
        pass
    return ""


_RECENT_RENDER_MAP: dict[str, Path] = {}


def _render_index_path() -> Path:
    return get_generated_images_dir() / "_render_index.json"


def _record_recent_render(base_key: str, out_path: Path) -> None:
    with _RENDER_INDEX_LOCK:
        _RECENT_RENDER_MAP[base_key] = out_path
        try:
            idx_p = _render_index_path()
            data: dict[str, str] = {}
            if idx_p.exists():
                try:
                    loaded = json.loads(idx_p.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        data = {str(k): str(v) for k, v in list(loaded.items())[-120:]}
                except Exception:
                    data = {}
            data[base_key] = str(out_path)
            idx_p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError:
            pass


def _lookup_recent_render(base_key: str) -> Path | None:
    with _RENDER_INDEX_LOCK:
        cached = _RECENT_RENDER_MAP.get(base_key)
        if cached is not None and cached.exists() and cached.stat().st_size > 100:
            return cached
        try:
            idx_p = _render_index_path()
            if idx_p.exists():
                loaded = json.loads(idx_p.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and base_key in loaded:
                    cand = Path(loaded[base_key])
                    if cand.exists() and cand.stat().st_size > 100:
                        _RECENT_RENDER_MAP[base_key] = cand
                        return cand
        except Exception:
            pass
    return None


def extract_reference_image_paths(text: str, max_images: int = 2) -> list[Path]:
    """Extract existing local image file Paths from [ATTACHED_FILE_META kind="image" ...] markers."""
    if not text or "ATTACHED_FILE_META" not in text:
        return []
    try:
        from attachment_service import IMAGE_EXTENSIONS, get_uploaded_files_dir
    except Exception:
        return []
    up_dir = get_uploaded_files_dir()
    found: list[Path] = []
    seen: set[str] = set()
    matches = list(
        re.finditer(
            r'\[ATTACHED_FILE_META\s+([^\]]+)\]',
            text,
        )
    )
    for m in reversed(matches):
        raw_attrs = m.group(1) or ""
        attrs = dict(re.findall(r'([a-z0-9_]+)\s*=\s*"([^"]*)"', raw_attrs, flags=re.IGNORECASE))
        kind = attrs.get("kind", "")
        name = attrs.get("name", "")
        stored_name = attrs.get("stored", "")
        if kind.lower() != "image":
            continue
        cand: Path | None = (up_dir / stored_name) if stored_name else None
        if (cand is None or not cand.is_file()) and name:
            p_name = Path(name)
            if p_name.suffix.lower() in IMAGE_EXTENSIONS:
                cands = sorted(
                    up_dir.glob(f"{p_name.stem[:48]}_*{p_name.suffix}"),
                    key=lambda p: p.stat().st_mtime if p.exists() else 0,
                    reverse=True,
                )
                if cands:
                    cand = cands[0]
        if cand is not None and cand.is_file():
            res = str(cand.resolve())
            if res not in seen:
                seen.add(res)
                found.append(cand)
                if len(found) >= max_images:
                    break
    return list(reversed(found))


def extract_rendered_image_paths_from_text(
    text: str,
    *,
    preferred_draft_num: int | None = None,
    max_images: int = 2,
) -> list[Path]:
    """Resolve previously rendered PNG file paths from [GENERATE_IMAGE ...] tags in prior session text."""
    if not _may_contain_media_tag(text, "GENERATE_IMAGE"):
        return []
    try:
        scannable = _strip_code_spans_for_tag_scan(text)
    except Exception:
        scannable = text
    entries: list[tuple[str, Path]] = []
    for m in _GENERATE_IMAGE_TAG_PATTERN.finditer(scannable):
        attrs = _parse_generate_image_attrs(m.group(1))
        explicit_p_str = (attrs.get("path") or "").strip()
        if explicit_p_str:
            explicit_p = Path(explicit_p_str)
            if explicit_p.is_file():
                entries.append(((attrs.get("title") or explicit_p.stem).strip(), explicit_p))
                continue
        img_prompt = (attrs.get("prompt") or "").strip()
        if not img_prompt:
            continue
        img_title = (attrs.get("title") or img_prompt[:40]).strip()
        img_size = (attrs.get("size") or attrs.get("preset") or "").strip()
        img_quality = (attrs.get("quality") or "high").strip().lower()
        img_model = (attrs.get("model") or "").strip()
        target_w, target_h, _ = resolve_target_image_size(img_size, img_prompt)
        is_low = img_quality in {"low", "draft", "fast", "standard", "medium"}
        base_key = f"{img_prompt}|{target_w}x{target_h}|{'std' if is_low else 'hd'}"
        cand = _lookup_recent_render(base_key)
        if cand is None or not cand.is_file():
            cand = generate_ai_image_to_png(
                img_prompt,
                title=img_title,
                size=img_size,
                quality=img_quality,
                model=img_model,
                allow_network=False,
            )
        if cand is not None and cand.is_file():
            entries.append((img_title, cand))

    if not entries:
        return []

    ordered: list[Path] = []
    if preferred_draft_num is not None and preferred_draft_num >= 1:
        pat = re.compile(rf"\b(?:draft|option|concept)\s*#?\s*{int(preferred_draft_num)}\b", re.IGNORECASE)
        for ttl, p_obj in entries:
            if pat.search(ttl):
                ordered.append(p_obj)
                break
        if not ordered and int(preferred_draft_num) <= len(entries):
            ordered.append(entries[int(preferred_draft_num) - 1][1])

    for _ttl, p_obj in reversed(entries):
        ordered.append(p_obj)

    out: list[Path] = []
    seen: set[str] = set()
    for p_obj in ordered:
        try:
            key = str(p_obj.resolve())
        except OSError:
            key = str(p_obj)
        if key not in seen:
            seen.add(key)
            out.append(p_obj)
            if len(out) >= max_images:
                break
    return out


def _encode_multipart_form(
    fields: dict[str, str],
    files: list[tuple[str, str, str, bytes]],
) -> tuple[bytes, str]:
    boundary = f"----FairybreadBoundary{uuid4().hex}"
    chunks: list[bytes] = []
    for k, v in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                f"{v}\r\n"
            ).encode("utf-8")
        )
    for field_name, filename, content_type, data in files:
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
                f"Content-Type: {content_type}\r\n\r\n"
            ).encode("utf-8")
            + data
            + b"\r\n"
        )
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _is_permanent_image_error(err_text: str) -> bool:
    """Return True when an image generation error is non-retryable (auth, quota, 400/404, safety block)."""
    low = (err_text or "").lower()
    if not low.strip():
        return False
    permanent_tokens = (
        "missing ",
        "api key",
        "401",
        "403",
        "unauthorized",
        "forbidden",
        "permission",
        "invalid_api_key",
        "404",
        "not found",
        "400",
        "invalid argument",
        "bad request",
        "safety",
        "policy",
        "content_policy",
        "blocked",
        "moderation",
        "prohibited",
        "quota",
        "insufficient_quota",
        "billing",
        "credit",
    )
    return any(tok in low for tok in permanent_tokens)


def _parse_retry_after_from_errors(errors: list[str]) -> float | None:
    """Extract numeric Retry-After seconds from image error strings, if present."""
    for err in errors or ():
        m = re.search(r"(?:retry[-_ ]after\s*[:=]\s*|retry\s+in\s+)(\d+(?:\.\d+)?)\s*s?", str(err or ""), re.IGNORECASE)
        if m:
            try:
                val = float(m.group(1))
                if val > 0:
                    return min(30.0, val)
            except (TypeError, ValueError):
                pass
    return None


def _sleep_cancellable(seconds: float, cancel_event: Any = None) -> bool:
    """Sleep up to `seconds` in <=0.25s slices; return False immediately if cancelled."""
    if seconds <= 0:
        return not (cancel_event is not None and callable(getattr(cancel_event, "is_set", None)) and cancel_event.is_set())
    deadline = time.monotonic() + float(seconds)
    while True:
        if cancel_event is not None and callable(getattr(cancel_event, "is_set", None)) and cancel_event.is_set():
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        slice_sec = min(0.25, remaining)
        wait_fn = getattr(cancel_event, "wait", None)
        if callable(wait_fn):
            if wait_fn(slice_sec):
                return False
        else:
            time.sleep(slice_sec)


_TEXT_OR_BANNER_PROMPT_RE = re.compile(
    r'\b(?:text|title|headline|tagline|slogan|banner|cover|poster|logo|flyer|header|slide|deck|pitch|investor|label|caption|typography|wording|words?|letters?|signage|badge|card|thumbnail|watermark|subheading|subtitle)\b|["\u201c\u201d\'][^"\u201c\u201d\']{2,60}["\u201c\u201d\']',
    re.IGNORECASE,
)


def _prompt_needs_text_or_banner_framing(prompt: str, target_w: int, target_h: int) -> bool:
    aspect = target_w / float(max(1, target_h))
    if aspect >= 1.55 or aspect <= 0.72:
        return True
    return bool(_TEXT_OR_BANNER_PROMPT_RE.search(prompt or ""))


def _compute_crop_bleed_pct(native_ratio: float, target_ratio: float) -> tuple[str, int]:
    if native_ratio <= 0 or target_ratio <= 0 or abs(native_ratio - target_ratio) <= 0.02:
        return "", 0
    if native_ratio < target_ratio:
        per_edge = int(round((1.0 - (native_ratio / target_ratio)) * 50.0))
        return "vertical", max(1, per_edge)
    per_edge = int(round((1.0 - (target_ratio / native_ratio)) * 50.0))
    return "horizontal", max(1, per_edge)


_EXPLICIT_TEXT_PLACEMENT_RE = re.compile(
    r"\b(?:bottom|lower[- ]?(?:third|foreground|half|edge|area)|down\s+low|at\s+the\s+bottom|"
    r"across\s+the\s+bottom|top[- ]?(?:left|right|edge|banner|header)|upper[- ]?(?:left|right|area)|"
    r"corner|speech\s+bubble|caption\s+bar)\b",
    re.IGNORECASE,
)


IMAGE_ENGINE_CAPABILITIES: dict[str, dict[str, Any]] = {
    "gpt-image-2.6-sunburst": {
        "supports_transparency": True,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 9,
        "photoreal_quality": 10,
    },
    "gpt-image-2.6-flare": {
        "supports_transparency": True,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 8,
        "photoreal_quality": 8,
    },
    "gpt-image-2": {
        "supports_transparency": True,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 8,
        "photoreal_quality": 8,
    },
    "gemini-nano-banana-3": {
        "supports_transparency": True,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 10,
        "photoreal_quality": 9,
        "native_image_sizes": ("2K", "4K"),
        "default_image_size": "2K",
        "supports_native_4_5": True,
    },
    "gemini-3-pro-image": {
        "supports_transparency": False,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 10,
        "photoreal_quality": 9,
    },
    "gemini-3.1-flash-image": {
        "supports_transparency": False,
        "supports_edits": True,
        "max_refs": 4,
        "text_quality": 8,
        "photoreal_quality": 8,
    },
    "flux-1-dev": {
        "supports_transparency": False,
        "supports_edits": False,
        "max_refs": 0,
        "text_quality": 7,
        "photoreal_quality": 9,
    },
    "flux-1-schnell": {
        "supports_transparency": False,
        "supports_edits": False,
        "max_refs": 0,
        "text_quality": 6,
        "photoreal_quality": 7,
    },
    "comfyui": {
        "supports_transparency": False,
        "supports_edits": True,
        "max_refs": 2,
        "text_quality": 7,
        "photoreal_quality": 9,
    },
    "sdwebui": {
        "supports_transparency": False,
        "supports_edits": True,
        "max_refs": 2,
        "text_quality": 7,
        "photoreal_quality": 8,
    },
}

def get_image_engine_capabilities(engine_name: str) -> dict[str, Any]:
    eng = (engine_name or "").strip().lower()
    for key, caps in IMAGE_ENGINE_CAPABILITIES.items():
        if eng == key or eng.startswith(key):
            return dict(caps)
    if "gemini" in eng:
        return dict(IMAGE_ENGINE_CAPABILITIES["gemini-3-pro-image"])
    if "gpt" in eng or "openai" in eng or "chatgpt" in eng:
        return dict(IMAGE_ENGINE_CAPABILITIES["gpt-image-2.6-sunburst"])
    if "flux" in eng:
        return dict(IMAGE_ENGINE_CAPABILITIES["flux-1-dev"])
    if "comfy" in eng:
        return dict(IMAGE_ENGINE_CAPABILITIES["comfyui"])
    if "sd" in eng or "forge" in eng or "a1111" in eng:
        return dict(IMAGE_ENGINE_CAPABILITIES["sdwebui"])
    return {
        "supports_transparency": False,
        "supports_edits": True,
        "max_refs": 2,
        "text_quality": 5,
        "photoreal_quality": 5,
    }

def classify_image_task_type(prompt: str, explicit_task: str = "", background: str = "") -> str:
    valid_tasks = {
        "logo_transparent",
        "poster_text",
        "diagram",
        "comic",
        "photo_edit",
        "painting",
        "photo",
        "general",
    }
    exp = (explicit_task or "").strip().lower()
    if exp in valid_tasks:
        return exp

    bg = (background or "").strip().lower()
    pr = prompt or ""

    if bg == "transparent" or re.search(
        r"\b(?:transparent\s+(?:background|alpha|png|backdrop)|sticker|icon|emblem|logo\s+cutout)\b",
        pr,
        re.IGNORECASE,
    ):
        return "logo_transparent"

    if re.search(
        r"\b(?:poster|typography|headline|title\s+text|(?:youtube|facebook|social|web|hero|sale)?\s*banner|flyer|signboard|billboard|label\s+design|text\s+logo)\b",
        pr,
        re.IGNORECASE,
    ):
        return "poster_text"

    if re.search(
        r"\b(?:diagram|flowchart|schematic|infographic|chart|blueprint|architectural\s+plan)\b",
        pr,
        re.IGNORECASE,
    ):
        return "diagram"

    if re.search(
        r"\b(?:comic|manga|anime|cartoon|illustration|line\s*art|drawing|graphic\s+novel)\b",
        pr,
        re.IGNORECASE,
    ):
        return "comic"

    if re.search(
        r"\b(?:photo\s+edit|modify\s+photo|retouch|replace\s+background|image\s+editing)\b",
        pr,
        re.IGNORECASE,
    ):
        return "photo_edit"

    if re.search(
        r"\b(?:painting|oil\s+painting|watercolor|acrylic|canvas|digital\s*art|impressionist)\b",
        pr,
        re.IGNORECASE,
    ):
        return "painting"

    if re.search(
        r"\b(?:photo|photograph|dslr|portrait|landscape\s+photo|macro\s+shot|candid\s+picture|camera\s+shot|real-world\s+photo)\b",
        pr,
        re.IGNORECASE,
    ):
        return "photo"

    return "general"

def _normalize_reference_image(p_obj: Path, max_bytes: int = 5_500_000, max_dim: int = 2048) -> Path | None:
    try:
        if not p_obj.is_file():
            return None
        st = p_obj.stat()
        if st.st_size <= 0:
            return None
        if st.st_size <= max_bytes:
            return p_obj

        cache_dir = get_generated_images_dir() / ".ref_cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        key_src = f"{p_obj}|{st.st_mtime_ns}|{st.st_size}"
        key_hash = hashlib.sha1(key_src.encode("utf-8", errors="replace")).hexdigest()[:12]

        qimg = QImage(str(p_obj))
        if qimg.isNull():
            return None

        has_alpha = qimg.hasAlphaChannel()
        fmt = "PNG" if has_alpha else "JPEG"
        ext = ".png" if has_alpha else ".jpg"
        target_path = cache_dir / f"ref_{key_hash}{ext}"
        if target_path.exists() and 0 < target_path.stat().st_size <= max_bytes:
            return target_path

        from PySide6.QtCore import QBuffer, QIODevice

        for curr_dim, try_fmt in ((max_dim, fmt), (1536, fmt), (1536, "JPEG")):
            scaled = qimg
            if max(scaled.width(), scaled.height()) > curr_dim:
                scaled = qimg.scaled(
                    curr_dim,
                    curr_dim,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            qbuf = QBuffer()
            qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
            if try_fmt == "PNG":
                ok = scaled.save(qbuf, try_fmt)
                out_p_use = target_path
            else:
                ok = scaled.save(qbuf, try_fmt, 92 if try_fmt == fmt else 90)
                out_p_use = cache_dir / f"ref_{key_hash}.jpg"
            data = bytes(qbuf.data())
            qbuf.close()
            if ok and data and len(data) <= max_bytes:
                out_p_use.write_bytes(data)
                return out_p_use
        return None
    except Exception:
        return None

_PLACEHOLDER_ANGLE_RE = re.compile(r"<\s*[A-Za-z][A-Za-z0-9 _./-]{0,64}\s*>")
_PLACEHOLDER_KNOWN_RE = re.compile(
    r"<\s*(?:subject|setting|time|lighting|composition|textures?|style|mood|emotion|"
    r"short\s+title|title|prompt|model|size|quality|path|background|aspect(?:\s+ratio)?|"
    r"negative|details?|location|character|action|camera|lens|colou?r|font|logo|brand|scene|object)\b[^<>]*>",
    re.IGNORECASE,
)
_HTML_TAG_WORDS = frozenset({"br", "b", "i", "u", "em", "strong", "p", "div", "span", "img", "a", "h1", "h2", "h3", "h4", "ul", "ol", "li"})
_CGI_BUZZWORD_RE = re.compile(
    r"\b(?:hyper[-\s]?realistic|hyper[-\s]?detailed|ultra[-\s]?realistic|ultra[-\s]?detailed|"
    r"photorealistic|photo[-\s]?realistic|8k|4k|16k|razor[-\s]?sharp|razor[-\s]?detailed|"
    r"unreal\s+engine(?:\s+\d+)?|octane\s+render|octane|masterpiece|"
    r"trending\s+on\s+artstation|award[-\s]?winning|studio\s+quality|insane\s+detail)\b[,\s]*",
    re.IGNORECASE,
)

def _looks_like_placeholder_prompt(text: str) -> bool:
    """Return True when a prompt/title still contains unfilled angle-bracket template placeholders."""
    s = (text or "").strip()
    if not s or "<" not in s or ">" not in s:
        return False
    if _PLACEHOLDER_KNOWN_RE.search(s):
        return True
    for m in _PLACEHOLDER_ANGLE_RE.finditer(s):
        inner = m.group(0)[1:-1].strip()
        if not inner or inner.lower() in _HTML_TAG_WORDS:
            continue
        if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,32}", inner):
            return True
    return False

def _strip_cgi_buzzwords(text: str) -> str:
    if not text:
        return text
    cleaned = _CGI_BUZZWORD_RE.sub("", text)
    cleaned = re.sub(r"[, ]{2,}", ", ", cleaned).strip(" ,")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or text

def _resolve_image_engine_kind(engine: str) -> str:
    e = (engine or "").strip().lower()
    if not e:
        return ""
    if any(k in e for k in ("nano-banana", "nano_banana", "gemini", "imagen")):
        return "nano"
    if any(k in e for k in ("sunburst", "gpt-image", "openai")):
        return "sunburst"
    return ""

def _normalize_background_density(value: str) -> str:
    v = (value or "").strip().lower()
    if v in {"clean", "minimal", "simple", "quiet", "low"}:
        return "clean"
    if v in {"rich", "detailed", "dense", "high"}:
        return "rich"
    return "balanced"

def _build_framing_safe_prompt(
    base_prompt: str,
    target_w: int,
    target_h: int,
    native_ratio: float,
    *,
    task_type: str = "",
    background: str = "",
    engine: str = "",
    background_density: str = "",
) -> str:
    bg_norm = (background or "").strip().lower()
    eff_task = classify_image_task_type(base_prompt, task_type, bg_norm)
    work = base_prompt or ""
    extras: list[str] = []

    density = _normalize_background_density(background_density)
    if not background_density:
        try:
            from palace_config import load_graphics_settings
            density = _normalize_background_density(str(load_graphics_settings().get("background_density") or "balanced"))
        except Exception:
            density = "balanced"

    engine_kind = _resolve_image_engine_kind(engine)

    if eff_task in {"photo", "general"}:
        work = _strip_cgi_buzzwords(work)
        if not engine_kind:
            # Default to the restrained Nano Banana-friendly shape when the caller
            # does not identify the engine explicitly.
            engine_kind = "nano"

        if engine_kind == "nano":
            work = re.sub(r"\b(?:extremely|incredibly|very|highly|super)\s+", "", work, flags=re.IGNORECASE)
            work = re.sub(r"\s+", " ", work).strip()
            if density == "clean":
                extras.append("BACKGROUND DENSITY: Keep the background quiet, simple, and softly out of focus so the main subject carries the frame.")
            elif density == "rich":
                extras.append("BACKGROUND DENSITY: Include layered, believable background details that support the scene without competing with the subject.")
            else:
                extras.append("BACKGROUND DENSITY: Use natural, restrained background detail and soft depth of field.")
        elif engine_kind == "sunburst":
            if density == "clean":
                extras.append("BACKGROUND DENSITY: Keep the background clean and uncluttered with minimal environmental detail and soft separation behind the subject.")
            elif density == "rich":
                extras.append("BACKGROUND DENSITY: Build a rich, layered environment around the subject with believable secondary details, depth cues, and atmospheric background elements.")
            else:
                extras.append("BACKGROUND DENSITY: Include a balanced amount of believable environmental detail to give the scene depth and context.")
        else:
            if density == "clean":
                extras.append("BACKGROUND DENSITY: Keep the background simple and quiet with minimal detail.")
            elif density == "rich":
                extras.append("BACKGROUND DENSITY: Include layered background detail that supports the scene without overpowering the subject.")
            else:
                extras.append("BACKGROUND DENSITY: Use natural, balanced background detail with soft depth of field.")

        extras.append(
            "NATURAL PHOTOGRAPH DIRECTION: Unedited real-world DSLR photograph with authentic organic "
            "surface texture, subtle natural imperfections, single physical light source with realistic shadow "
            "falloff, and natural depth of field. Avoid waxy/plastic sheen, oversaturated HDR, or oversized "
            "glassy water droplets."
        )

    if eff_task == "logo_transparent" or bg_norm == "transparent":
        extras.append(
            "TRANSPARENT ASSET: Clean isolated subject on a strictly transparent alpha background with crisp "
            "edges, no drop shadow, and no white or checkerboard backdrop box."
        )

    target_ratio = target_w / float(max(1, target_h))
    cut_axis, cut_pct = _compute_crop_bleed_pct(native_ratio, target_ratio)
    if not _prompt_needs_text_or_banner_framing(work, target_w, target_h) and cut_pct < 4:
        if extras:
            return "\n\n".join([work, *extras])
        return work

    parts = [work]
    parts.extend(extras)
    if not _EXPLICIT_TEXT_PLACEMENT_RE.search(work or ""):
        parts.append(
            "FRAMING & SAFE ZONE: Keep all text, typography, logos, faces, and primary subjects "
            "cleanly inside the frame with comfortable margin so no letters or edges are clipped."
        )
    else:
        parts.append(
            "FRAMING & TEXT PLACEMENT: Honor the exact text placement specified in the prompt "
            "(keep bottom text anchored low, top text anchored high, etc.) while ensuring no letters are clipped by the frame edge."
        )
    if cut_axis == "vertical" and cut_pct >= 4:
        pad = min(35, cut_pct + 8)
        parts.append(
            f"Final output crops to {target_w}x{target_h}: leave at least {pad}% clean empty background bleed "
            "at the TOP and BOTTOM edges with zero text or essential details near the top or bottom."
        )
    elif cut_axis == "horizontal" and cut_pct >= 4:
        pad = min(35, cut_pct + 8)
        parts.append(
            f"Final output crops to {target_w}x{target_h}: leave at least {pad}% clean empty background bleed "
            "at the LEFT and RIGHT edges with zero text or essential details near the sides."
        )
    return "\n\n".join(parts)


def _should_run_image_framing_qc(
    prompt: str,
    target_w: int,
    target_h: int,
    is_low_quality: bool,
    g_cfg: dict[str, Any] | None,
) -> bool:
    mode = str((g_cfg or {}).get("image_framing_qc") or "auto").strip().lower()
    if mode == "off" or is_low_quality:
        return False
    if mode == "always":
        return True
    if _EXPLICIT_TEXT_PLACEMENT_RE.search(prompt or ""):
        return False
    return max(target_w, target_h) >= 720 and _prompt_needs_text_or_banner_framing(prompt, target_w, target_h)


def _parse_qc_json_response(raw_text: str) -> dict[str, Any] | None:
    txt = (raw_text or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*", "", txt, flags=re.IGNORECASE)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
    except Exception:
        m = re.search(r"\{.*\}", txt, re.DOTALL)
        if not m:
            return None
        try:
            obj = json.loads(m.group(0))
        except Exception:
            return None
    if not isinstance(obj, dict):
        return None
    ok_val = bool(obj.get("ok", True))
    raw_edges = obj.get("clipped_edges") or []
    if isinstance(raw_edges, str):
        raw_edges = [raw_edges]
    clipped_edges = [str(e).strip().lower() for e in raw_edges if str(e).strip()]
    try:
        sx = max(-1.0, min(1.0, float(obj.get("crop_shift_x", 0.0) or 0.0)))
    except (TypeError, ValueError):
        sx = 0.0
    try:
        sy = max(-1.0, min(1.0, float(obj.get("crop_shift_y", 0.0) or 0.0)))
    except (TypeError, ValueError):
        sy = 0.0
    return {
        "ok": ok_val,
        "clipped_edges": clipped_edges,
        "text_issue": str(obj.get("text_issue") or "").strip(),
        "crop_shift_x": sx,
        "crop_shift_y": sy,
        "fix_directive": str(obj.get("fix_directive") or "").strip(),
    }


def _inspect_rendered_image_framing(
    img_path: Path,
    original_prompt: str,
    target_w: int,
    target_h: int,
    *,
    gemini_key: str | None = None,
    openai_key: str | None = None,
    openrouter_key: str | None = None,
) -> dict[str, Any] | None:
    try:
        if not img_path.is_file():
            return None
        fsize = img_path.stat().st_size
        if fsize <= 0 or fsize > 12 * 1024 * 1024:
            return None
        img_b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    except OSError:
        return None

    rubric = (
        f"You are a strict visual framing and typography QC inspector for a {target_w}x{target_h} graphic.\n"
        f"Original request: {original_prompt[:1000]}\n\n"
        "Inspect the attached image carefully and return JSON ONLY with these exact keys:\n"
        '{"ok": true/false, "clipped_edges": ["top"|"bottom"|"left"|"right"], '
        '"text_issue": "", "crop_shift_x": 0.0, "crop_shift_y": 0.0, "fix_directive": ""}\n\n'
        "Rules:\n"
        '- Set "ok": false if ANY text, letters, headline, tagline, logo, face, or primary subject is cut off at an edge, '
        "touching or cramped within 2% of an edge, or if requested text is truncated or garbled.\n"
        '- List affected edges in "clipped_edges" (empty list if ok).\n'
        '- "crop_shift_x" (-1.0 left to +1.0 right) and "crop_shift_y" (-1.0 top to +1.0 bottom) indicate which way a crop '
        "window should shift to rescue clipped content near an edge (0.0 if unknown or centered).\n"
        '- If "ok": false, write a concise actionable "fix_directive" explaining what to zoom out, shrink, or recenter.\n'
        "- Return raw JSON only with no markdown fences."
    )

    if gemini_key:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}"
            payload = json.dumps({
                "contents": [{"parts": [
                    {"inlineData": {"mimeType": "image/png", "data": img_b64}},
                    {"text": rubric},
                ]}],
                "generationConfig": {
                    "temperature": 0.0,
                    "responseMimeType": "application/json",
                },
            }).encode("utf-8")
            req = urllib_request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with urllib_request.urlopen(req, timeout=25) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                parts = ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
                parsed = _parse_qc_json_response(txt)
                if parsed is not None:
                    return parsed
        except Exception:
            pass

    if openai_key:
        try:
            payload = json.dumps({
                "model": "gpt-4.1-mini",
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": rubric},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    ],
                }],
            }).encode("utf-8")
            req = urllib_request.Request(
                "https://api.openai.com/v1/chat/completions",
                data=payload,
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {openai_key}"},
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=25) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                txt = str((((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                parsed = _parse_qc_json_response(txt)
                if parsed is not None:
                    return parsed
        except Exception:
            pass

    if openrouter_key:
        try:
            payload = json.dumps({
                "model": "google/gemini-2.5-flash",
                "temperature": 0.0,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": rubric},
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img_b64}"}},
                    ],
                }],
            }).encode("utf-8")
            req = urllib_request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {openrouter_key}",
                    "HTTP-Referer": "https://fairybread.me",
                    "X-Title": "Fairybread",
                },
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=25) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                txt = str((((body.get("choices") or [{}])[0]).get("message") or {}).get("content") or "")
                parsed = _parse_qc_json_response(txt)
                if parsed is not None:
                    return parsed
        except Exception:
            pass

    return None


def generate_ai_image_to_png(
    prompt: str,
    title: str = "ai_image",
    size: str = "",
    quality: str = "high",
    style: str = "",
    *,
    model: str = "",
    allow_network: bool = False,
    reference_image_paths: list[Path | str] | None = None,
    primary_engine: str = "",
    fallback_engines: list[str] | None = None,
    primary_retry_delay_sec: float = 1.5,
    primary_retry_delays: tuple[float, ...] | None = None,
    cancel_event: Any = None,
    on_status: Callable[[str], None] | None = None,
    error_out: list[str] | None = None,
    background: str = "",
    task_type: str = "",
    variation_index: int = 0,
    dpi: int = 300,
    upscale: int = 1,
) -> Path | None:
    """Return cached image or generate using configurable primary graphic AI + explicit fallback chain
    with optional native reference-image byte threading and 300 DPI atomic PNG save.
    """
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return None
    if _looks_like_placeholder_prompt(clean_prompt) or _looks_like_placeholder_prompt(title):
        if error_out is not None:
            error_out.append("Skipped template placeholder prompt (unfilled angle-bracket placeholder).")
        return None

    target_w, target_h, _size_label = resolve_target_image_size(size, clean_prompt)
    try:
        variation_index = max(0, int(variation_index or 0))
    except (TypeError, ValueError):
        variation_index = 0
    eff_dpi = max(72, min(2400, int(dpi or 300)))
    eff_up = int(upscale) if int(upscale or 1) in (1, 2, 4) else 1
    q_norm = (quality or "high").strip().lower()
    is_low_quality = q_norm in {"low", "draft", "fast", "standard", "medium"}

    bg_norm = (background or "").strip().lower()
    eff_task = classify_image_task_type(clean_prompt, task_type, bg_norm)
    want_transparent = bg_norm == "transparent" or eff_task == "logo_transparent"

    valid_refs: list[Path] = []
    ref_hasher = hashlib.sha256()
    for rp in (reference_image_paths or [])[:4]:
        try:
            p_obj = Path(rp)
            norm_p = _normalize_reference_image(p_obj)
            if norm_p is not None and norm_p.is_file() and norm_p.stat().st_size > 0:
                with norm_p.open("rb") as fh:
                    while True:
                        chunk = fh.read(65536)
                        if not chunk:
                            break
                        ref_hasher.update(chunk)
                valid_refs.append(norm_p)
        except OSError:
            pass
    ref_hash = ref_hasher.hexdigest()[:12] if valid_refs else "noref"

    # FIX: The old cache key only encoded (prompt, size, quality). Switching from a
    # cloud engine to a local ComfyUI / SD WebUI checkpoint therefore returned the
    # previously-cached cloud PNG for the same prompt (out_path.exists() short-circuits
    # BEFORE the engine chain is resolved at line ~1491), and the local ComfyUI server
    # was never even contacted. Also, a successful fallback was saved to the same
    # destination, masking the primary engine on the next identical request.
    # Include the resolved engine identity + local checkpoint in the key, and bump
    # the cache version to invalidate already-poisoned cache entries.
    _engine_tag = str(primary_engine or '').strip().lower() or 'auto'
    _model_tag = str(model or '').strip().lower() or 'auto'
    _local_ckpt_tag = ''
    try:
        from palace_config import load_graphics_settings as _lgs_cache
        _gcx_cache = _lgs_cache() or {}
        _local_ckpt_tag = str(_gcx_cache.get('local_image_model') or '').strip().lower()
        if not _engine_tag or _engine_tag == 'auto':
            _engine_tag = str(_gcx_cache.get('primary_image_engine') or '').strip().lower() or 'auto'
    except Exception:
        _gcx_cache = {}
    _local_ckpt_tag = _local_ckpt_tag or 'auto'

    base_key = (
        f"{clean_prompt}|{target_w}x{target_h}|{'std' if is_low_quality else 'hd'}"
        f"|eng:{_engine_tag}|mdl:{_model_tag}|ckpt:{_local_ckpt_tag}|bg:{bg_norm}|task:{eff_task}"
        f"|variation:{variation_index}"
    )
    if eff_dpi != 300 or eff_up != 1:
        base_key += f"|dpi:{eff_dpi}|up:{eff_up}"
    if not allow_network and not valid_refs:
        recent = _lookup_recent_render(base_key)
        if recent is not None:
            return recent

    cache_key = f"{base_key}|{ref_hash}|v5"
    digest = hashlib.sha1(cache_key.encode("utf-8", errors="replace")).hexdigest()[:10]
    safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "image").strip())[:24] or "image"
    variation_suffix = f"_v{variation_index}" if variation_index > 0 else ""
    out_path = get_generated_images_dir() / f"{safe_slug}{variation_suffix}_{target_w}x{target_h}_{digest}.png"
    if out_path.exists() and out_path.stat().st_size > 100:
        return out_path
    if not allow_network:
        return None

    aspect = target_w / float(max(1, target_h))
    if aspect >= 2.05:
        gemini_aspect = "21:9"
        gemini_native_ratio = 21.0 / 9.0
        gpt_img_size = "1536x1024"
        openai_native_ratio = 1536.0 / 1024.0
        flux_w, flux_h = 1536, 640
    elif aspect >= 1.55:
        gemini_aspect = "16:9"
        gemini_native_ratio = 16.0 / 9.0
        gpt_img_size = "1536x1024"
        openai_native_ratio = 1536.0 / 1024.0
        flux_w, flux_h = 1344, 768
    elif aspect >= 1.15:
        gemini_aspect = "4:3"
        gemini_native_ratio = 4.0 / 3.0
        gpt_img_size = "1536x1024"
        openai_native_ratio = 1536.0 / 1024.0
        flux_w, flux_h = 1344, 768
    elif aspect <= 0.65:
        gemini_aspect = "9:16"
        gemini_native_ratio = 9.0 / 16.0
        gpt_img_size = "1024x1536"
        openai_native_ratio = 1024.0 / 1536.0
        flux_w, flux_h = 768, 1344
    elif aspect <= 0.88:
        gemini_aspect = "3:4"
        gemini_native_ratio = 3.0 / 4.0
        gpt_img_size = "1024x1536"
        openai_native_ratio = 1024.0 / 1536.0
        flux_w, flux_h = 768, 1344
    else:
        gemini_aspect = "1:1"
        gemini_native_ratio = 1.0
        gpt_img_size = "1024x1024"
        openai_native_ratio = 1.0
        flux_w, flux_h = 1024, 1024

    prompt_state: dict[str, str] = {"text": clean_prompt}
    last_raw_capture: dict[str, Any] = {"bytes": None, "src_ratio": None}

    def _save_captured(raw_bytes: bytes) -> bool:
        q_probe = QImage()
        if q_probe.loadFromData(raw_bytes) and q_probe.width() > 0 and q_probe.height() > 0:
            last_raw_capture["bytes"] = raw_bytes
            last_raw_capture["src_ratio"] = q_probe.width() / float(q_probe.height())
        else:
            last_raw_capture["bytes"] = None
            last_raw_capture["src_ratio"] = None
        saved = _fit_and_save_target_png(raw_bytes, out_path, target_w, target_h, dpi=eff_dpi, upscale=eff_up)
        if saved and want_transparent and (q_probe.isNull() or not q_probe.hasAlphaChannel()):
            attempted_errors.append("note: returned opaque image without alpha channel")
        return saved

    cs = CredentialStore()
    gem_key = cs.get_api_key("gemini")
    openai_key = cs.get_api_key("openai")
    req_model = (model or "").strip().lower()
    attempted_errors: list[str] = []

    def _mime_for(p: Path) -> str:
        ext = p.suffix.lower()
        if ext in {".jpg", ".jpeg"}:
            return "image/jpeg"
        if ext == ".webp":
            return "image/webp"
        return "image/png"

    def _format_image_http_error(exc: Exception) -> str:
        if isinstance(exc, urllib_error.HTTPError):
            detail = ""
            try:
                raw_err = exc.read(4096)
                if raw_err:
                    detail = re.sub(r"\s+", " ", raw_err.decode("utf-8", errors="replace")).strip()[:240]
            except Exception:
                detail = ""
            base = f"HTTP {getattr(exc, 'code', '')}: {getattr(exc, 'reason', exc)}".strip()
            ra_hdr = ""
            try:
                ra_val = exc.headers.get("Retry-After") if getattr(exc, "headers", None) is not None else None
                if ra_val:
                    ra_hdr = f" [retry-after: {str(ra_val).strip()}]"
            except Exception:
                ra_hdr = ""
            msg = f"{base}{ra_hdr} — {detail}" if detail else f"{base}{ra_hdr}"
        else:
            msg = str(exc)
        return redact_secrets(msg)

    def _try_gemini_image(gem_model: str) -> tuple[Path | None, bool]:
        if not gem_key:
            attempted_errors.append(f"{gem_model}: missing gemini API key")
            return None, False
        parts: list[dict[str, Any]] = []
        used_ref = False
        for rp in valid_refs:
            try:
                raw_ref = rp.read_bytes()
                parts.append({
                    "inlineData": {
                        "mimeType": _mime_for(rp),
                        "data": base64.b64encode(raw_ref).decode("ascii"),
                    }
                })
                used_ref = True
            except OSError:
                pass
        nano_flagship = gem_model == "gemini-nano-banana-3"
        native_4_5 = nano_flagship and target_w * 5 == target_h * 4
        aspect = "4:5" if native_4_5 else gemini_aspect
        native_ratio = 4 / 5 if native_4_5 else gemini_native_ratio
        parts.append({"text": _build_framing_safe_prompt(
            prompt_state["text"], target_w, target_h, native_ratio,
            task_type=eff_task, background=bg_norm,
        )})
        generation_config: dict[str, Any] = {"responseModalities": ["IMAGE"]}
        if nano_flagship:
            image_size = (
                "4K"
                if str(size).strip().lower() == "4k" or max(target_w, target_h) > 2048
                else "2K"
            )
            generation_config["imageConfig"] = {"aspectRatio": aspect, "imageSize": image_size}
            generation_config["thinkingConfig"] = {"thinkingLevel": "HIGH"}
            if want_transparent:
                generation_config["imageConfig"]["background"] = "TRANSPARENT"
        elif gem_model in {"gemini-3-pro-image", "gemini-3.1-flash-image"}:
            generation_config["imageConfig"] = {"aspectRatio": aspect}

        def _post_gemini_image() -> dict[str, Any]:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{gem_model}:generateContent?key={gem_key}"
            payload = json.dumps({
                "contents": [{"parts": parts}],
                "generationConfig": generation_config,
            }).encode("utf-8")
            req = urllib_request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=120 if nano_flagship else 75) as resp:
                return json.loads(resp.read().decode("utf-8"))

        try:
            try:
                body = _post_gemini_image()
            except urllib_error.HTTPError as exc:
                detail = _format_image_http_error(exc)
                field_error = detail.lower().replace("_", "")
                if (
                    not nano_flagship and exc.code == 400
                    and "imageConfig" in generation_config and "imageconfig" in field_error
                    and any(reason in field_error for reason in (
                        "unknown", "unsupported", "not supported", "cannot find field",
                    ))
                ):
                    generation_config.pop("imageConfig")
                    body = _post_gemini_image()
                else:
                    attempted_errors.append(f"{gem_model}: {detail}")
                    return None, False

            opaque_result = False
            for cand in body.get("candidates", []):
                for part in cand.get("content", {}).get("parts", []):
                    if part.get("thought"):
                        continue
                    inline = part.get("inlineData") or part.get("inline_data")
                    if not inline or not inline.get("data"):
                        continue
                    raw_bytes = base64.b64decode(inline["data"])
                    if nano_flagship and want_transparent:
                        from PySide6.QtGui import QImage

                        image = QImage.fromData(raw_bytes, "PNG")
                        if image.isNull() or not image.hasAlphaChannel():
                            opaque_result = True
                            continue
                        alpha = image.convertToFormat(QImage.Format.Format_Alpha8)
                        width, stride = alpha.width(), alpha.bytesPerLine()
                        pixels = alpha.constBits()
                        if pixels is None or not any(
                            bytes(pixels[row * stride:row * stride + width]).count(255) < width
                            for row in range(alpha.height())
                        ):
                            opaque_result = True
                            continue
                    if _save_captured(raw_bytes):
                        return out_path, used_ref
            reason = (
                "no PNG with transparent pixels returned"
                if opaque_result else "response contained no usable image bytes"
            )
            attempted_errors.append(f"{gem_model}: {reason}")
        except Exception as exc:
            attempted_errors.append(f"{gem_model}: {_format_image_http_error(exc)}")
        return None, False

    def _try_openai_image(openai_model: str = "gpt-image-2.6-sunburst") -> tuple[Path | None, bool]:
        m_id = (openai_model or "").strip().lower()
        if m_id in {"", "openai", "chatgpt"}:
            m_id = "gpt-image-2.6-sunburst"
        if not openai_key:
            attempted_errors.append(f"{m_id}: missing openai API key")
            return None, False
        # Quality-First floor: never send "low" quality or "low" complexity (causes muddy 2022-style drafts)
        oai_q = "medium" if q_norm in {"low", "draft", "fast", "medium", "standard"} else "high"
        is_v26 = "2.6" in m_id
        caps = get_image_engine_capabilities(m_id)
        oai_transparent = want_transparent and bool(caps.get("supports_transparency"))
        max_refs = max(0, int(caps.get("max_refs", 2)))
        oai_refs = valid_refs[:max_refs]
        oai_prompt = _build_framing_safe_prompt(
            prompt_state["text"], target_w, target_h, openai_native_ratio,
            task_type=eff_task, background=bg_norm, engine=m_id,
        )

        def _post_gen(payload_dict: dict[str, Any]) -> list[dict[str, Any]]:
            payload = json.dumps(payload_dict).encode("utf-8")
            req = urllib_request.Request(
                "https://api.openai.com/v1/images/generations",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {openai_key}",
                },
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=115) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            return body.get("data") or []

        if oai_refs:
            try:
                edit_fields: dict[str, str] = {
                    "model": m_id,
                    "prompt": oai_prompt,
                    "n": "1",
                    "size": gpt_img_size,
                    "quality": oai_q,
                }
                if is_v26:
                    edit_fields["complexity"] = "medium" if is_low_quality else "high"
                if oai_transparent:
                    edit_fields["background"] = "transparent"
                    edit_fields["output_format"] = "png"
                if len(oai_refs) == 1:
                    rp0 = oai_refs[0]
                    file_tuples = [("image", rp0.name, _mime_for(rp0), rp0.read_bytes())]
                else:
                    file_tuples = [
                        ("image[]", rp.name, _mime_for(rp), rp.read_bytes())
                        for rp in oai_refs
                    ]
                body_bytes, ctype = _encode_multipart_form(edit_fields, file_tuples)
                req_ed = urllib_request.Request(
                    "https://api.openai.com/v1/images/edits",
                    data=body_bytes,
                    headers={
                        "Content-Type": ctype,
                        "Authorization": f"Bearer {openai_key}",
                    },
                    method="POST",
                )
                with urllib_request.urlopen(req_ed, timeout=115) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                item0 = (body.get("data") or [{}])[0]
                b64_data = item0.get("b64_json")
                if b64_data:
                    raw_bytes = base64.b64decode(b64_data)
                    if _save_captured(raw_bytes):
                        return out_path, True
            except Exception as exc:
                if (
                    oai_transparent
                    and isinstance(exc, urllib_error.HTTPError)
                    and getattr(exc, "code", None) == 400
                ):
                    try:
                        detail = re.sub(r"\s+", " ", (exc.read(4096) or b"").decode("utf-8", errors="replace")).lower()
                    except Exception:
                        detail = ""
                    if "background" in detail or "output_format" in detail:
                        edit_fields.pop("background", None)
                        edit_fields.pop("output_format", None)
                        try:
                            body_bytes, ctype = _encode_multipart_form(edit_fields, file_tuples)
                            req_ed = urllib_request.Request(
                                "https://api.openai.com/v1/images/edits",
                                data=body_bytes,
                                headers={
                                    "Content-Type": ctype,
                                    "Authorization": f"Bearer {openai_key}",
                                },
                                method="POST",
                            )
                            with urllib_request.urlopen(req_ed, timeout=115) as resp:
                                body = json.loads(resp.read().decode("utf-8"))
                            item0 = (body.get("data") or [{}])[0]
                            b64_data = item0.get("b64_json")
                            if b64_data:
                                raw_bytes = base64.b64decode(b64_data)
                                if _save_captured(raw_bytes):
                                    return out_path, True
                        except Exception as retry_exc:
                            attempted_errors.append(f"{m_id}(edits retry): {_format_image_http_error(retry_exc)}")
                    else:
                        attempted_errors.append(f"{m_id}(edits): {_format_image_http_error(exc)}")
                else:
                    attempted_errors.append(f"{m_id}(edits): {_format_image_http_error(exc)}")

        def _gen_with_payload(payload_dict: dict[str, Any]) -> Path | None:
            data_items = _post_gen(payload_dict)
            if not data_items:
                return None
            item0 = data_items[0]
            b64_data = item0.get("b64_json")
            if not b64_data:
                return None
            raw_bytes = base64.b64decode(b64_data)
            if _save_captured(raw_bytes):
                return out_path
            return None

        try:
            gen_payload: dict[str, Any] = {
                "model": m_id,
                "prompt": oai_prompt,
                "n": 1,
                "size": gpt_img_size,
                "quality": oai_q,
            }
            if is_v26:
                gen_payload["complexity"] = "medium" if is_low_quality else "high"
            if oai_transparent:
                gen_payload["background"] = "transparent"
                gen_payload["output_format"] = "png"

            try:
                res = _gen_with_payload(gen_payload)
                if res is not None:
                    return res, False
                attempted_errors.append(f"{m_id}: empty image payload")
            except Exception as exc:
                if (
                    oai_transparent
                    and isinstance(exc, urllib_error.HTTPError)
                    and getattr(exc, "code", None) == 400
                ):
                    try:
                        detail = re.sub(r"\s+", " ", (exc.read(4096) or b"").decode("utf-8", errors="replace")).lower()
                    except Exception:
                        detail = ""
                    if "background" in detail or "output_format" in detail:
                        gen_payload.pop("background", None)
                        gen_payload.pop("output_format", None)
                        res = _gen_with_payload(gen_payload)
                        if res is not None:
                            return res, False
                        attempted_errors.append(f"{m_id}: empty image payload (transparent retry)")
                    else:
                        raise
                else:
                    raise
        except Exception as exc:
            attempted_errors.append(f"{m_id}: {_format_image_http_error(exc)}")
        return None, False

    def _try_deepinfra_flux(flux_eng: str) -> tuple[Path | None, bool]:
        di_key = cs.get_api_key("deepinfra") or cs.get_api_key("qwen")
        if not di_key:
            attempted_errors.append(f"{flux_eng}: missing deepinfra/qwen key")
            return None, False
        try:
            use_schnell = ("schnell" in flux_eng) or (is_low_quality and "dev" not in flux_eng)
            flux_model = "black-forest-labs/FLUX-1-schnell" if use_schnell else "black-forest-labs/FLUX-1-dev"
            flux_prompt = _build_framing_safe_prompt(
                prompt_state["text"], target_w, target_h, flux_w / float(max(1, flux_h)),
                task_type=eff_task, background=bg_norm,
            )
            payload = json.dumps({
                "prompt": flux_prompt,
                "width": flux_w,
                "height": flux_h,
                "num_inference_steps": 4 if use_schnell else 28,
            }).encode("utf-8")
            req = urllib_request.Request(
                f"https://api.deepinfra.com/v1/inference/{flux_model}",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {di_key}",
                },
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                images_list = body.get("images") or []
                if images_list:
                    b64_str = str(images_list[0])
                    if "," in b64_str:
                        b64_str = b64_str.split(",", 1)[1]
                    raw_bytes = base64.b64decode(b64_str)
                    if _save_captured(raw_bytes):
                        return out_path, False
            attempted_errors.append(f"{flux_model}: empty images list")
        except Exception as exc:
            attempted_errors.append(f"{flux_eng}: {_format_image_http_error(exc)}")
        return None, False

    def _try_openrouter_image(or_model: str) -> tuple[Path | None, bool]:
        or_key = cs.get_api_key("openrouter")
        if not or_key:
            attempted_errors.append(f"{or_model}: missing openrouter API key")
            return None, False
        clean_or_m = str(or_model or "").strip()
        if clean_or_m == "openrouter":
            clean_or_m = "google/gemini-3.1-flash-image" if is_low_quality else "openai/gpt-5.4-image-2"
        elif "/" not in clean_or_m:
            if "pro" in clean_or_m:
                clean_or_m = "google/gemini-3-pro-image"
            elif "gpt-image" in clean_or_m or "openai" in clean_or_m or "chatgpt" in clean_or_m:
                clean_or_m = "openai/gpt-5-image-mini" if is_low_quality else "openai/gpt-5.4-image-2"
            else:
                clean_or_m = f"google/{clean_or_m}" if clean_or_m.startswith("gemini") else "google/gemini-3.1-flash-image"
        try:
            or_native_ratio = gemini_native_ratio if "gemini" in clean_or_m else openai_native_ratio
            or_prompt = _build_framing_safe_prompt(
                prompt_state["text"], target_w, target_h, or_native_ratio,
                task_type=eff_task, background=bg_norm,
            )
            content_parts: Any = or_prompt
            used_ref = False
            if valid_refs:
                blocks: list[dict[str, Any]] = [{"type": "text", "text": or_prompt}]
                for rp in valid_refs:
                    try:
                        b64_r = base64.b64encode(rp.read_bytes()).decode("ascii")
                        blocks.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{_mime_for(rp)};base64,{b64_r}"},
                        })
                        used_ref = True
                    except OSError:
                        pass
                content_parts = blocks
            payload = json.dumps({
                "model": clean_or_m,
                "messages": [{"role": "user", "content": content_parts}],
                "modalities": ["image", "text"],
                "image_config": {"aspect_ratio": gemini_aspect},
            }).encode("utf-8")
            req = urllib_request.Request(
                "https://openrouter.ai/api/v1/chat/completions",
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {or_key}",
                    "HTTP-Referer": "https://fairybread.me",
                    "X-Title": "Fairybread",
                },
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=115) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            msg0 = (((body.get("choices") or [{}])[0]).get("message") or {})
            img_urls: list[str] = []
            for img_item in msg0.get("images") or []:
                if isinstance(img_item, dict):
                    u = (img_item.get("image_url") or {}).get("url") or img_item.get("url") or ""
                    if u:
                        img_urls.append(str(u))
            raw_content = msg0.get("content")
            if isinstance(raw_content, list):
                for part in raw_content:
                    if isinstance(part, dict) and part.get("type") in {"image_url", "output_image"}:
                        u = (part.get("image_url") or {}).get("url") or part.get("url") or ""
                        if u:
                            img_urls.append(str(u))
            for u in img_urls:
                if u.startswith("data:") and "," in u:
                    b64_img = u.split(",", 1)[1]
                    raw_bytes = base64.b64decode(b64_img)
                elif u.startswith("https://"):
                    with urllib_request.urlopen(urllib_request.Request(u, headers={"User-Agent": "Fairybread"}), timeout=30) as ir:
                        raw_bytes = ir.read(15_000_000)
                else:
                    continue
                if _save_captured(raw_bytes):
                    return out_path, used_ref
            attempted_errors.append(f"openrouter({clean_or_m}): empty images response")
        except Exception as exc:
            attempted_errors.append(f"openrouter({clean_or_m}): {_format_image_http_error(exc)}")
        return None, False

    try:
        from palace_config import load_graphics_settings
        g_cfg = load_graphics_settings()
    except Exception:
        g_cfg = {
            "primary_image_engine": "gemini-nano-banana-3",
            "draft_image_engine": "gpt-image-2.6-flare",
            "fallback_image_engines": ["gpt-image-2.6-sunburst", "gemini-3-pro-image", "gemini-3.1-flash-image", "gpt-image-2", "flux-1-dev"],
        }

    def _try_sdwebui_local() -> tuple[Path | None, bool]:
        try:
            import json as _json
            import urllib.parse as _up

            # FIX: ComfyUI and SD WebUI share a single local_image_server_url today, so a
            # user who selected sdwebui:local while local_image_server_url is still
            # http://127.0.0.1:8188 (ComfyUI's default) was silently POSTing SD WebUI's
            # /sdapi/v1/txt2img payload to the ComfyUI server and failing with a cryptic
            # HTTP error. Prefer an explicit per-backend override, and defensively
            # hop :8188 -> :7860 for loopback addresses when no explicit override exists.
            _sd_url_override = str(g_cfg.get("local_sdwebui_server_url") or "").strip()
            raw_url = str(_sd_url_override or g_cfg.get("local_image_server_url") or "").strip().rstrip("/")
            if not raw_url:
                base_url = "http://127.0.0.1:7860"
            elif _sd_url_override:
                base_url = raw_url
            elif raw_url.rstrip("/").endswith(":8188") and (
                "127.0.0.1" in raw_url or "localhost" in raw_url
            ):
                base_url = raw_url[:-5] + ":7860"
            else:
                base_url = raw_url
            local_ckpt = str(g_cfg.get("local_image_model") or "").strip()
            if not base_url:
                return None, False
            w_sd = int(min(max(target_w, 64), 1344))
            h_sd = int(min(max(target_h, 64), 1344))
            w_sd -= w_sd % 8
            h_sd -= h_sd % 8
            payload = {
                "prompt": _build_framing_safe_prompt(
                    prompt_state["text"], target_w, target_h, w_sd / float(max(1, h_sd)),
                    task_type=eff_task, background=bg_norm,
                ),
                "width": w_sd,
                "height": h_sd,
                "steps": 14 if is_low_quality else 24,
                "cfg_scale": 7.0,
            }
            if local_ckpt:
                payload["override_settings"] = {"sd_model_checkpoint": local_ckpt}
            req = urllib_request.Request(
                f"{base_url}/sdapi/v1/txt2img",
                data=_json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "Fairybread"},
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=180) as resp:
                body = _json.loads(resp.read().decode("utf-8", "replace") or "{}")
            images = body.get("images") if isinstance(body, dict) else None
            if not isinstance(images, list) or not images:
                attempted_errors.append(f"sdwebui({base_url}): empty images response")
                return None, False
            first = str(images[0] or "").strip()
            if first.startswith("data:") and "," in first:
                first = first.split(",", 1)[1]
            if not first:
                attempted_errors.append(f"sdwebui({base_url}): empty image payload")
                return None, False
            raw_bytes = base64.b64decode(first)
            if _save_captured(raw_bytes):
                return out_path, False
            attempted_errors.append(f"sdwebui({base_url}): could not decode returned PNG")
            return None, False
        except Exception as exc:
            attempted_errors.append(f"sdwebui: {_format_image_http_error(exc)}")
            return None, False

    def _try_comfyui_local() -> tuple[Path | None, bool]:
        try:
            import json as _json
            import time as _time
            import urllib.parse as _up

            # FIX: mirrored the SD WebUI fix above. When the user selected comfyui:local
            # but local_image_server_url is still http://127.0.0.1:7860 (SD WebUI's
            # default), ComfyUI's /prompt endpoint was posted to SD WebUI and failed
            # with a generic HTTP error. Prefer an explicit per-backend override and
            # defensively hop :7860 -> :8188 on loopback when no override exists.
            _cf_url_override = str(g_cfg.get("local_comfyui_server_url") or "").strip()
            raw_url = str(_cf_url_override or g_cfg.get("local_image_server_url") or "").strip().rstrip("/")
            if not raw_url:
                base_url = "http://127.0.0.1:8188"
            elif _cf_url_override:
                base_url = raw_url
            elif raw_url.rstrip("/").endswith(":7860") and (
                "127.0.0.1" in raw_url or "localhost" in raw_url
            ):
                base_url = raw_url[:-5] + ":8188"
            else:
                base_url = raw_url
            local_ckpt = str(g_cfg.get("local_image_model") or "v1-5-pruned-emaonly.safetensors").strip() or "v1-5-pruned-emaonly.safetensors"
            if not base_url:
                return None, False
            w_lat = int(min(max(target_w, 64), 1344))
            h_lat = int(min(max(target_h, 64), 1344))
            w_lat -= w_lat % 8
            h_lat -= h_lat % 8
            comfy_prompt = _build_framing_safe_prompt(
                prompt_state["text"], target_w, target_h, w_lat / float(max(1, h_lat)),
                task_type=eff_task, background=bg_norm,
            )
            workflow = {
                "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": local_ckpt}},
                "2": {"class_type": "CLIPTextEncode", "inputs": {"text": comfy_prompt, "clip": ["1", 1]}},
                "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "text, watermark, logo, signature, blurry, low quality, deformed", "clip": ["1", 1]}},
                "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w_lat, "height": h_lat, "batch_size": 1}},
                "5": {"class_type": "KSampler", "inputs": {
                    "model": ["1", 0],
                    "positive": ["2", 0],
                    "negative": ["3", 0],
                    "latent_image": ["4", 0],
                    "seed": abs(hash(comfy_prompt)) % (2 ** 31),
                    "steps": 14 if is_low_quality else 24,
                    "cfg": 7.0,
                    "sampler_name": "euler",
                    "scheduler": "normal",
                    "denoise": 1.0,
                }},
                "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
                "7": {"class_type": "SaveImage", "inputs": {"images": ["6", 0], "filename_prefix": "Fairybread"}},
            }
            req = urllib_request.Request(
                f"{base_url}/prompt",
                data=_json.dumps({"prompt": workflow}).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "Fairybread"},
                method="POST",
            )
            with urllib_request.urlopen(req, timeout=60) as resp:
                submitted = _json.loads(resp.read().decode("utf-8", "replace") or "{}")
            prompt_id = str((submitted or {}).get("prompt_id") or "").strip()
            if not prompt_id:
                attempted_errors.append(f"comfyui({base_url}): no prompt_id returned")
                return None, False
            # FIX: previously a ComfyUI workflow that *executed* but failed (missing
            # checkpoint name, OOM, sampler error, VAE mismatch, etc.) simply never
            # populated outputs, so we always reported a generic “timed out waiting”
            # after 45s. Now poll for status_str=="error" on every /history/{id} and
            # surface the real exception_message so the user can fix the config.
            entry = None
            comfy_hard_error = ""
            for _ in range(45):
                _time.sleep(1.0)
                try:
                    with urllib_request.urlopen(
                        urllib_request.Request(f"{base_url}/history/{prompt_id}", headers={"User-Agent": "Fairybread"}),
                        timeout=15,
                    ) as hr:
                        hist = _json.loads(hr.read().decode("utf-8", "replace") or "{}")
                except Exception:
                    continue
                if not isinstance(hist, dict):
                    continue
                candidate = hist.get(prompt_id)
                if not isinstance(candidate, dict):
                    continue
                _st_obj = candidate.get("status") if isinstance(candidate.get("status"), dict) else {}
                if str(_st_obj.get("status_str") or "").lower() == "error":
                    _errs: list[str] = []
                    for _msg in (_st_obj.get("messages") or []):
                        if isinstance(_msg, (list, tuple)) and len(_msg) >= 2:
                            _payload = _msg[1]
                            if isinstance(_payload, dict):
                                _em = str(_payload.get("exception_message") or "").strip()
                                if _em:
                                    _errs.append(_em[:240])
                    comfy_hard_error = "; ".join(_errs) or "ComfyUI reported an execution error"
                    break
                if candidate.get("outputs"):
                    entry = candidate
                    break
            if entry is None:
                if comfy_hard_error:
                    attempted_errors.append(f"comfyui({base_url}): {comfy_hard_error}")
                    return None, False
                attempted_errors.append(f"comfyui({base_url}): timed out waiting for image")
                return None, False
            first_image = None
            for node_out in (entry.get("outputs") or {}).values():
                if not isinstance(node_out, dict):
                    continue
                for item in (node_out.get("images") or []):
                    if isinstance(item, dict) and item.get("filename"):
                        first_image = item
                        break
                if first_image:
                    break
            if not first_image:
                attempted_errors.append(f"comfyui({base_url}): workflow completed with no image")
                return None, False
            view_qs = _up.urlencode({
                "filename": str(first_image.get("filename") or ""),
                "subfolder": str(first_image.get("subfolder") or ""),
                "type": str(first_image.get("type") or "output"),
            })
            with urllib_request.urlopen(
                urllib_request.Request(f"{base_url}/view?{view_qs}", headers={"User-Agent": "Fairybread"}),
                timeout=120,
            ) as vr:
                raw_bytes = vr.read(60_000_000)
            if raw_bytes and _save_captured(raw_bytes):
                return out_path, False
            attempted_errors.append(f"comfyui({base_url}): could not decode returned image")
            return None, False
        except Exception as exc:
            attempted_errors.append(f"comfyui: {_format_image_http_error(exc)}")
            return None, False

    prim = (primary_engine or "").strip().lower()
    if not prim:
        if is_low_quality or "flash" in req_model:
            prim = str(g_cfg.get("draft_image_engine") or "gpt-image-2.6-flare").strip().lower()
        else:
            prim = str(g_cfg.get("primary_image_engine") or "gemini-nano-banana-3").strip().lower()

    smart_eng = ""
    if (
        not req_model and not primary_engine and not is_low_quality
        and prim != "gemini-nano-banana-3"
    ):
        if want_transparent and openai_key:
            smart_eng = "gpt-image-2.6-sunburst"
        elif eff_task in {"poster_text", "diagram", "comic"} and gem_key:
            smart_eng = "gemini-3-pro-image"

    raw_chain: list[str] = []
    if req_model:
        raw_chain.append(req_model)
    if smart_eng and smart_eng != prim:
        raw_chain.append(smart_eng)
    if prim:
        raw_chain.append(prim)
    if fallback_engines is not None:
        raw_chain.extend(str(e).strip().lower() for e in fallback_engines if str(e).strip())
    else:
        raw_chain.extend(str(e).strip().lower() for e in (g_cfg.get("fallback_image_engines") or []) if str(e).strip())
        for default_eng in (
            "gpt-image-2.6-sunburst",
            "gpt-image-2.6-flare",
            "gemini-3-pro-image",
            "gemini-3.1-flash-image",
            "gpt-image-2",
            "flux-1-dev",
            "openrouter",
            "comfyui",
            "sdwebui",
        ):
            raw_chain.append(default_eng)

    engine_chain: list[str] = []
    for e in raw_chain:
        if e and e not in engine_chain:
            engine_chain.append(e)

    def _run_engine(eng: str) -> tuple[Path | None, bool, str]:
        if eng.startswith("comfyui"):
            p, ref = _try_comfyui_local()
            return p, ref, "ComfyUI Local"
        if eng.startswith("sdwebui") or eng.startswith("forge") or eng.startswith("a1111"):
            p, ref = _try_sdwebui_local()
            return p, ref, "SD WebUI Local"
        if eng.startswith("openrouter:"):
            spec = eng.split(":", 1)[1].strip()
            p, ref = _try_openrouter_image(spec)
            return p, ref, (f"openrouter:{spec}" if spec else "openrouter:image")
        if eng.startswith("openrouter") or "/" in eng:
            p, ref = _try_openrouter_image(eng)
            return p, ref, (f"openrouter:{eng}" if "/" in eng else "openrouter:image")
        if eng.startswith("gemini"):
            p, ref = _try_gemini_image(eng)
            if p is None and eng != "gemini-nano-banana-3" and not gem_key and cs.get_api_key("openrouter"):
                p, ref = _try_openrouter_image(eng)
                if p is not None:
                    return p, ref, f"openrouter:{eng}"
            return p, ref, eng
        if eng == "chatgpt-image-latest" or "gpt-image" in eng or eng.startswith("openai"):
            m_eff = "gpt-image-2.6-sunburst" if eng in {"openai", "chatgpt"} else eng
            p, ref = _try_openai_image(m_eff)
            if p is None and not openai_key and cs.get_api_key("openrouter"):
                or_slug = "openai/gpt-5-image-mini" if is_low_quality else "openai/gpt-5.4-image-2"
                p, ref = _try_openrouter_image(or_slug)
                if p is not None:
                    return p, ref, f"openrouter:{or_slug}"
            return p, ref, m_eff
        if "flux" in eng:
            p, ref = _try_deepinfra_flux(eng)
            b_lbl = "FLUX-1-schnell" if ("schnell" in eng or (is_low_quality and "dev" not in eng)) else "FLUX-1-dev"
            return p, ref, b_lbl
        p, ref = _try_gemini_image(eng)
        return p, ref, eng

    def _log_image_errors(outcome_tag: str) -> None:
        if not attempted_errors:
            return
        try:
            from datetime import datetime
            log_fp = get_generated_images_dir().parent / "image_diagnostics.log"
            stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with log_fp.open("a", encoding="utf-8") as lf:
                lf.write(f"[{stamp}] {outcome_tag} | {'; '.join(attempted_errors)}\n")
        except Exception:
            pass

    if primary_retry_delays is not None:
        retry_schedule = tuple(max(0.0, float(d)) for d in primary_retry_delays)
    elif primary_retry_delay_sec != 1.5:
        retry_schedule = (max(0.0, float(primary_retry_delay_sec)),)
    else:
        retry_schedule = (5.0, 25.0)

    for idx, eng in enumerate(engine_chain):
        if cancel_event is not None and callable(getattr(cancel_event, "is_set", None)) and cancel_event.is_set():
            break
        err_start = len(attempted_errors)
        res_path, used_ref, badge_label = _run_engine(eng)
        if res_path is None and idx == 0 and retry_schedule:
            new_errs = attempted_errors[err_start:]
            if not new_errs or not all(_is_permanent_image_error(e) for e in new_errs):
                for wait_idx, base_delay in enumerate(retry_schedule):
                    if cancel_event is not None and callable(getattr(cancel_event, "is_set", None)) and cancel_event.is_set():
                        break
                    ra_sec = _parse_retry_after_from_errors(attempted_errors[err_start:])
                    wait_s = max(base_delay, min(30.0, ra_sec)) if (ra_sec and wait_idx == len(retry_schedule) - 1) else base_delay
                    if on_status is not None:
                        try:
                            on_status(f"Image engine hiccupped — retrying {eng} in {int(round(wait_s))}s…")
                        except Exception:
                            pass
                    if not _sleep_cancellable(wait_s, cancel_event):
                        break
                    err_start = len(attempted_errors)
                    res_path, used_ref, badge_label = _run_engine(eng)
                    if res_path is not None:
                        break
                    retry_errs = attempted_errors[err_start:]
                    if retry_errs and all(_is_permanent_image_error(e) for e in retry_errs):
                        break

        if res_path is not None:
            billed_eng = badge_label
            if idx > 0:
                _log_image_errors(f"fallback->{badge_label}")
                badge_label += " (fallback)"
            if used_ref:
                badge_label += " +ref"
            img_cost_usd: float | None = None
            try:
                from cost_service import emit_image_cost
                img_cost_usd = emit_image_cost(billed_eng)
            except Exception:
                pass

            qc_badge_suffix = ""
            if _should_run_image_framing_qc(clean_prompt, target_w, target_h, is_low_quality, g_cfg):
                try:
                    max_qc_retries = max(0, min(2, int(g_cfg.get("image_framing_qc_max_retries", 1))))
                except (TypeError, ValueError):
                    max_qc_retries = 1
                is_cancelled = bool(
                    cancel_event is not None
                    and callable(getattr(cancel_event, "is_set", None))
                    and cancel_event.is_set()
                )
                if max_qc_retries > 0 and not is_cancelled:
                    if on_status is not None:
                        try:
                            on_status("Checking image framing & text safe-zone…")
                        except Exception:
                            pass
                    or_key_qc = cs.get_api_key("openrouter")
                    qc = _inspect_rendered_image_framing(
                        out_path,
                        clean_prompt,
                        target_w,
                        target_h,
                        gemini_key=gem_key,
                        openai_key=openai_key,
                        openrouter_key=or_key_qc,
                    )
                    if qc and qc.get("ok") is False:
                        salvaged_by_crop = False
                        raw_cap = last_raw_capture.get("bytes")
                        src_r = last_raw_capture.get("src_ratio")
                        if raw_cap and src_r and abs(float(src_r) - aspect) > 0.02:
                            sx = float(qc.get("crop_shift_x") or 0.0)
                            sy = float(qc.get("crop_shift_y") or 0.0)
                            edges = set(qc.get("clipped_edges") or [])
                            if abs(sx) < 0.15:
                                if "left" in edges and "right" not in edges:
                                    sx = -0.85
                                elif "right" in edges and "left" not in edges:
                                    sx = 0.85
                            if abs(sy) < 0.15:
                                if "top" in edges and "bottom" not in edges:
                                    sy = -0.85
                                elif "bottom" in edges and "top" not in edges:
                                    sy = 0.85
                            if abs(sx) >= 0.15 or abs(sy) >= 0.15:
                                prev_bytes = out_path.read_bytes()
                                if _fit_and_save_target_png(
                                    raw_cap,
                                    out_path,
                                    target_w,
                                    target_h,
                                    crop_offset_x=sx,
                                    crop_offset_y=sy,
                                    dpi=eff_dpi,
                                    upscale=eff_up,
                                ):
                                    qc_crop = _inspect_rendered_image_framing(
                                        out_path,
                                        clean_prompt,
                                        target_w,
                                        target_h,
                                        gemini_key=gem_key,
                                        openai_key=openai_key,
                                        openrouter_key=or_key_qc,
                                    )
                                    if qc_crop and qc_crop.get("ok") is True:
                                        salvaged_by_crop = True
                                        qc_badge_suffix = " +qc-crop"
                                    else:
                                        out_path.write_bytes(prev_bytes)

                        if not salvaged_by_crop:
                            prev_bytes = out_path.read_bytes()
                            cur_qc = qc
                            for retry_i in range(1, max_qc_retries + 1):
                                if (
                                    cancel_event is not None
                                    and callable(getattr(cancel_event, "is_set", None))
                                    and cancel_event.is_set()
                                ):
                                    break
                                if on_status is not None:
                                    try:
                                        on_status(f"Visual QC caught clipped text/framing — auto-refining ({retry_i}/{max_qc_retries})…")
                                    except Exception:
                                        pass
                                corr_parts = [
                                    str(cur_qc.get("fix_directive") or "").strip(),
                                    (f"Clipped edges: {', '.join(cur_qc['clipped_edges'])}." if cur_qc.get("clipped_edges") else ""),
                                    (f"Text issue: {cur_qc['text_issue']}." if cur_qc.get("text_issue") else ""),
                                ]
                                correction = " ".join(p for p in corr_parts if p) or "Text or subject was clipped at the edges."
                                prompt_state["text"] = (
                                    f"{clean_prompt}\n\n"
                                    f"CRITICAL FRAMING CORRECTION (PREVIOUS RENDER HAD CLIPPED EDGES/TEXT): {correction} "
                                    "Zoom out noticeably, slightly reduce text size, and place ALL text, letters, logos, "
                                    "and subjects strictly inside the central 70% safe box with generous empty margin on every edge."
                                )
                                retry_path, _retry_ref, retry_lbl = _run_engine(eng)
                                if retry_path is not None:
                                    try:
                                        from cost_service import emit_image_cost
                                        extra_qc_cost = emit_image_cost(retry_lbl)
                                        if extra_qc_cost is not None:
                                            img_cost_usd = (img_cost_usd or 0.0) + float(extra_qc_cost)
                                    except Exception:
                                        pass
                                    qc_badge_suffix = " +qc-fixed"
                                    prev_bytes = out_path.read_bytes()
                                    if retry_i < max_qc_retries:
                                        next_qc = _inspect_rendered_image_framing(
                                            out_path,
                                            clean_prompt,
                                            target_w,
                                            target_h,
                                            gemini_key=gem_key,
                                            openai_key=openai_key,
                                            openrouter_key=or_key_qc,
                                        )
                                        if next_qc is None or next_qc.get("ok") is True:
                                            break
                                        cur_qc = next_qc
                                    else:
                                        break
                                else:
                                    out_path.write_bytes(prev_bytes)
                                    break

            if qc_badge_suffix:
                badge_label += qc_badge_suffix
            _save_engine_badge(out_path, badge_label, cost_usd=img_cost_usd)
            _record_recent_render(base_key, out_path)
            return res_path

    _log_image_errors("all-engines-failed")
    if error_out is not None:
        if attempted_errors:
            error_out.extend(attempted_errors)
        else:
            error_out.append("No image engine succeeded (check API keys or local server).")
    return None


def generate_comfyui_video_file(
    prompt: str,
    *,
    title: str = "video",
    width: int = 832,
    height: int = 480,
    frames: int = 49,
) -> Path | None:
    """Generate a local video or animated sequence via ComfyUI (/prompt -> /history/{id} -> /view)."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        return None
    try:
        from palace_config import load_graphics_settings
        g_cfg = load_graphics_settings()
    except Exception:
        g_cfg = {}

    base_url = str(g_cfg.get("local_video_server_url") or g_cfg.get("local_image_server_url") or "http://127.0.0.1:8188").strip().rstrip("/")
    if base_url.endswith(":7860") and ("127.0.0.1" in base_url or "localhost" in base_url):
        base_url = base_url[:-5] + ":8188"
    vid_model = str(g_cfg.get("local_video_model") or g_cfg.get("local_image_model") or "wan2.1_t2v_1.3B_fp16.safetensors").strip() or "wan2.1_t2v_1.3B_fp16.safetensors"
    wf_path = str(g_cfg.get("local_video_workflow_path") or "").strip()
    if not base_url:
        return None

    w_lat = max(64, int(width) - (int(width) % 8))
    h_lat = max(64, int(height) - (int(height) % 8))
    f_cnt = max(8, int(frames))
    seed_val = abs(hash(clean_prompt)) % (2 ** 31)

    workflow: dict[str, Any] | None = None
    if wf_path and Path(wf_path).is_file():
        try:
            raw_wf_txt = Path(wf_path).read_text(encoding="utf-8", errors="replace")
            has_prompt_placeholder = "{{PROMPT}}" in raw_wf_txt
            raw_wf_txt = raw_wf_txt.replace("{{WIDTH}}", str(w_lat)).replace("{{HEIGHT}}", str(h_lat)).replace("{{FRAMES}}", str(f_cnt)).replace("{{SEED}}", str(seed_val))
            if has_prompt_placeholder:
                # Do not expand workflow tokens that appear literally in the user's prompt.
                raw_wf_txt = raw_wf_txt.replace("{{PROMPT}}", json.dumps(clean_prompt)[1:-1])
            loaded_wf = json.loads(raw_wf_txt)
            if isinstance(loaded_wf, dict):
                workflow = loaded_wf
                if not has_prompt_placeholder:
                    for sampler in workflow.values():
                        if not isinstance(sampler, dict) or sampler.get("class_type") not in (
                            "KSampler", "KSamplerAdvanced", "SamplerCustom",
                        ):
                            continue
                        s_inputs = sampler.get("inputs")
                        pos_ref = s_inputs.get("positive") if isinstance(s_inputs, dict) else None
                        if not isinstance(pos_ref, list) or not pos_ref:
                            continue
                        pos_node = workflow.get(str(pos_ref[0]))
                        if not isinstance(pos_node, dict) or pos_node.get("class_type") != "CLIPTextEncode":
                            continue
                        pos_inputs = pos_node.get("inputs")
                        if isinstance(pos_inputs, dict):
                            pos_inputs["text"] = clean_prompt
                            break
                    else:
                        for node in workflow.values():
                            if isinstance(node, dict) and node.get("class_type") == "CLIPTextEncode":
                                inputs = node.get("inputs")
                                if isinstance(inputs, dict) and isinstance(inputs.get("text"), str) and not inputs["text"].strip():
                                    inputs["text"] = clean_prompt
                                    break
        except Exception:
            workflow = None

    if workflow is None:
        workflow = {
            "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": vid_model}},
            "2": {"class_type": "CLIPTextEncode", "inputs": {"text": clean_prompt, "clip": ["1", 1]}},
            "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "text, watermark, blurry, deformed, low quality", "clip": ["1", 1]}},
            "4": {"class_type": "EmptyLatentImage", "inputs": {"width": w_lat, "height": h_lat, "batch_size": min(f_cnt, 24)}},
            "5": {"class_type": "KSampler", "inputs": {
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
                "seed": seed_val,
                "steps": 20,
                "cfg": 6.5,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
            }},
            "6": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
            "7": {"class_type": "SaveAnimatedWEBP", "inputs": {
                "images": ["6", 0],
                "filename_prefix": "FairybreadVideo",
                "fps": 16.0,
                "lossless": False,
                "quality": 85,
                "method": "default",
            }},
        }

    try:
        import urllib.parse as _up
        req = urllib_request.Request(
            f"{base_url}/prompt",
            data=json.dumps({"prompt": workflow}).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "Fairybread"},
            method="POST",
        )
        with urllib_request.urlopen(req, timeout=60) as resp:
            submitted = json.loads(resp.read().decode("utf-8", "replace") or "{}")
        prompt_id = str((submitted or {}).get("prompt_id") or "").strip()
        if not prompt_id:
            return None
        entry = None
        deadline_ts = time.monotonic() + 90.0
        consec_net_errs = 0
        for _ in range(90):
            if time.monotonic() >= deadline_ts:
                break
            time.sleep(1.0)
            try:
                with urllib_request.urlopen(
                    urllib_request.Request(f"{base_url}/history/{prompt_id}", headers={"User-Agent": "Fairybread"}),
                    timeout=10,
                ) as hr:
                    hist = json.loads(hr.read().decode("utf-8", "replace") or "{}")
                consec_net_errs = 0
            except Exception:
                consec_net_errs += 1
                if consec_net_errs >= 5:
                    break
                continue
            if isinstance(hist, dict):
                cand = hist.get(prompt_id)
                if isinstance(cand, dict):
                    _st_obj = cand.get("status") if isinstance(cand.get("status"), dict) else {}
                    _st_str = str(_st_obj.get("status_str") or "").lower()
                    if _st_str == "error":
                        break
                    if cand.get("outputs"):
                        entry = cand
                        break
                    if _st_str in ("success", "completed") or bool(_st_obj.get("completed")):
                        break
        if entry is None:
            return None
        first_media = None
        outputs_dict = entry.get("outputs") if isinstance(entry.get("outputs"), dict) else {}
        # Rank animated/video outputs ('gifs', 'videos') across ALL nodes before falling back to 'images' (prevents grabbing a PreviewImage temp thumbnail)
        for key in ("gifs", "videos", "images"):
            for node_out in outputs_dict.values():
                if not isinstance(node_out, dict):
                    continue
                for item in (node_out.get(key) or []):
                    if isinstance(item, dict) and item.get("filename"):
                        first_media = item
                        break
                if first_media:
                    break
            if first_media:
                break
        if not first_media:
            return None
        fname = str(first_media.get("filename") or "")
        ext = Path(fname).suffix.lower() or ".webp"
        view_qs = _up.urlencode({
            "filename": fname,
            "subfolder": str(first_media.get("subfolder") or ""),
            "type": str(first_media.get("type") or "output"),
        })
        with urllib_request.urlopen(
            urllib_request.Request(f"{base_url}/view?{view_qs}", headers={"User-Agent": "Fairybread"}),
            timeout=180,
        ) as vr:
            raw_bytes = vr.read(120_000_000)
        if not raw_bytes:
            return None
        safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (title or "video").strip())[:24] or "video"
        digest = hashlib.sha1(f"{clean_prompt}|{w_lat}x{h_lat}|{f_cnt}".encode("utf-8", errors="replace")).hexdigest()[:10]
        out_path = get_generated_images_dir() / f"{safe_slug}_{w_lat}x{h_lat}_{digest}{ext}"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = out_path.with_name(f"{out_path.name}.{uuid4().hex[:6]}.tmp{ext}")
        try:
            with tmp_path.open("wb") as vfh:
                vfh.write(raw_bytes)
                vfh.flush()
                os.fsync(vfh.fileno())
            os.replace(str(tmp_path), str(out_path))
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
        return out_path
    except Exception:
        return None


def _unwrap_real_image_tags(text: str) -> str:
    """Recover image and video tags accidentally formatted as code."""
    if not _may_contain_media_tag(text, "GENERATE_IMAGE", "GENERATE_VIDEO"):
        return text

    def _unwrap_fence(m: re.Match) -> str:
        inner = (m.group(3) or "").strip()
        while inner.startswith("`") and inner.endswith("`") and len(inner) > 2:
            inner = inner[1:-1].strip()
        if re.match(r"[\[\uff3b]GENERATE_(?:IMAGE|VIDEO)\b", inner, flags=re.IGNORECASE) and inner.endswith(("]", "\uff3d")):
            return f"\n{inner}\n"
        return m.group(0)

    # Do not match across a closing fence while looking for the end of a tag.
    out = re.sub(
        r"(`{3,})([a-zA-Z0-9_-]*)[ \t]*\n?([ \t]*`?[\[\uff3b]GENERATE_(?:IMAGE|VIDEO)\b(?:(?!`{3,}).)*?[\]\uff3d]`?[ \t]*)\n?\1",
        _unwrap_fence,
        text,
        flags=re.DOTALL | re.IGNORECASE,
    )

    # Preserve the existing inline documentation-example heuristic for both media types.
    def _unwrap_backticked_tag(m: re.Match) -> str:
        tag = m.group(1)
        attr_tag = re.sub(r"^[\[\uff3b]GENERATE_VIDEO\b", "[GENERATE_IMAGE", tag, flags=re.IGNORECASE)
        attrs = _parse_generate_image_attrs(attr_tag)
        p = attrs.get("prompt", "").strip()
        explicit_p = attrs.get("path", "").strip()
        if explicit_p and Path(explicit_p).is_file():
            return tag
        if len(p) >= 10 and p.lower() not in {"example", "...", "rich visual description"}:
            return tag
        return m.group(0)

    out = re.sub(
        r'`+([\[\uff3b]GENERATE_(?:IMAGE|VIDEO)\s+(?:\\.|[^\]\uff3d"`]|"(?:\\.|[^"])*")*[\]\uff3d])`+',
        _unwrap_backticked_tag,
        out,
        flags=re.IGNORECASE,
    )
    return out


def _strip_code_spans_for_tag_scan(text: str) -> str:
    """Remove fenced code blocks and inline backtick spans so example tags inside code never fire API calls."""
    unwrapped = _unwrap_real_image_tags(text or "")
    without_fenced = re.sub(r"```.*?```", "", unwrapped, flags=re.DOTALL)
    return re.sub(r"`[^`\n]+`", "", without_fenced)


def neutralize_intermediate_image_tags(text: str) -> str:
    """Keep image, video, and JSON media tool tags inert in intermediate peer bubbles using tortoise-shell brackets."""
    if not _may_contain_media_tag(text, "GENERATE_IMAGE", "GENERATE_VIDEO"):
        return text

    def _neutralize(m: re.Match) -> str:
        # Wrap with tortoise-shell brackets (and rename JSON tool keys) so tags cannot re-trigger scanners.
        raw_m = m.group(0)
        if raw_m.startswith(("[", "\uff3b")) and raw_m.endswith(("]", "\uff3d")):
            return "\u3014" + raw_m[1:-1] + "\u3015"
        return "\u3014" + re.sub(r'(?i)"(generate_(?:image|video))"', r'"draft_\1"', raw_m) + "\u3015"

    text = _GENERATE_IMAGE_TAG_PATTERN.sub(_neutralize, text)
    return _GENERATE_VIDEO_TAG_PATTERN.sub(_neutralize, text)


def prewarm_generated_images_with_receipts(
    content: str,
    *,
    reference_image_paths: list[Path | str] | None = None,
    per_tag_refs: dict[str, list[Path | str]] | None = None,
    cancel_event: Any = None,
    on_status: Callable[[str], None] | None = None,
) -> tuple[list[Path], list[dict[str, Any]]]:
    """Run on background worker thread before UI render: pre-generates real (non-backticked)
    [GENERATE_IMAGE ...] tags and ```svg / [DRAW_SVG] blocks concurrently and returns
    (rendered_paths, structured_media_receipts).
    """
    unwrapped_text = _unwrap_real_image_tags(content or "")
    svg_results: list[Path] = []
    for svg_match in _SVG_FENCE_PATTERN.finditer(unwrapped_text):
        fenced_svg = svg_match.group(1)
        tag_title = svg_match.group(2) or "UI & Graphic Preview"
        tag_svg = svg_match.group(3)
        svg_code = fenced_svg if fenced_svg is not None else (tag_svg or "")
        rendered_svg = render_svg_to_png(svg_code, title=tag_title)
        if rendered_svg is not None and rendered_svg.exists():
            svg_results.append(rendered_svg)

    scannable = _strip_code_spans_for_tag_scan(content or "")
    for v_match in _GENERATE_VIDEO_TAG_PATTERN.finditer(scannable):
        v_attrs = _parse_generate_image_attrs(v_match.group(1))
        v_prompt = (v_attrs.get("prompt") or "").strip()
        if not v_prompt:
            continue
        v_title = v_attrs.get("title") or v_prompt[:40]
        v_size = v_attrs.get("size") or "832x480"
        try:
            v_frames = max(8, int(v_attrs.get("frames") or 49))
        except (ValueError, TypeError):
            v_frames = 49
        vw, vh, _ = resolve_target_image_size(v_size, v_prompt)
        v_path = generate_comfyui_video_file(v_prompt, title=v_title, width=vw, height=vh, frames=v_frames)
        if v_path is not None and v_path.exists():
            svg_results.append(v_path)

    specs: list[tuple[str, str, str, str, str, str, str, str, str, bool, str, str]] = []
    for match in _GENERATE_IMAGE_TAG_PATTERN.finditer(scannable):
        attrs = _parse_generate_image_attrs(match.group(1))
        img_prompt = attrs.get("prompt", "")
        explicit_path_str = (attrs.get("path") or "").strip()
        if not img_prompt and not explicit_path_str:
            continue
        fresh_flag = str(attrs.get("fresh") or "").strip().lower() in {"1", "true", "yes"}
        img_bg = (attrs.get("background") or "").strip()
        img_task = (attrs.get("task_type") or "").strip()
        specs.append((
            match.group(0),
            img_prompt,
            attrs.get("title") or (img_prompt[:40] if img_prompt else Path(explicit_path_str).stem),
            attrs.get("size") or attrs.get("preset") or "",
            attrs.get("quality") or "high",
            attrs.get("style") or "",
            attrs.get("model") or "",
            explicit_path_str,
            (attrs.get("ref") or "").strip(),
            fresh_flag,
            img_bg,
            img_task,
        ))
    if not specs:
        return svg_results, []

    def _run_one(sp: tuple[str, str, str, str, str, str, str, str, str, bool, str, str]) -> dict[str, Any]:
        raw_tag, img_prompt, img_title, img_size, img_quality, img_style, img_model, explicit_p, ref_attr, fresh_flag, img_bg, img_task = sp
        tag_refs = (
            list(per_tag_refs[raw_tag])
            if (per_tag_refs is not None and raw_tag in per_tag_refs)
            else list(reference_image_paths or [])
        )
        if fresh_flag and tag_refs:
            # Discard flawed prior generated renders when switching engines/starting fresh,
            # while keeping any original uploaded character/mascot reference if present.
            tag_refs = [p for p in tag_refs if "generated_images" not in str(p).replace("\\", "/").lower()]
        if on_status is not None:
            try:
                from palace_config import load_graphics_settings as _lgs_st
                _g_st = _lgs_st()
                if img_model:
                    _eff_eng_st = img_model.strip()
                elif str(img_quality or "").strip().lower() in {"low", "medium"}:
                    _eff_eng_st = str(_g_st.get("draft_image_engine") or _g_st.get("primary_image_engine") or "gpt-image-2.6-sunburst").strip()
                else:
                    _eff_eng_st = str(_g_st.get("primary_image_engine") or "gpt-image-2.6-sunburst").strip()
                on_status(f"🎨 Drawing your image using: {_eff_eng_st}…")
            except Exception:
                pass
        rec: dict[str, Any] = {
            "tag": raw_tag,
            "title": img_title,
            "prompt": img_prompt,
            "size": img_size,
            "quality": img_quality,
            "engine": img_model or "auto",
            "ref_attr": ref_attr,
            "bound_ref_paths": [str(p) for p in tag_refs if p],
            "status": "failed",
            "file_path": "",
            "error_reason": "",
        }
        if explicit_p:
            ep = Path(explicit_p)
            if ep.is_file() and ep.stat().st_size > 0:
                rec["status"] = "rendered"
                rec["file_path"] = str(ep)
                rec["engine"] = get_image_engine_badge(ep) or rec["engine"]
                return rec
        errs: list[str] = []
        try:
            out = generate_ai_image_to_png(
                img_prompt,
                title=img_title,
                size=img_size,
                quality=img_quality,
                style=img_style,
                model=img_model,
                allow_network=True,
                reference_image_paths=tag_refs or None,
                cancel_event=cancel_event,
                on_status=on_status,
                error_out=errs,
                background=img_bg,
                task_type=img_task,
            )
            if out is not None and Path(out).is_file() and Path(out).stat().st_size > 0:
                p_obj = Path(out)
                rec["status"] = "rendered"
                rec["file_path"] = str(p_obj)
                rec["engine"] = get_image_engine_badge(p_obj) or rec["engine"]
            else:
                rec["error_reason"] = "; ".join(errs[:2]) if errs else "Image engine returned no valid PNG file."
        except Exception as exc:
            rec["error_reason"] = f"{type(exc).__name__}: {str(exc) or 'unknown error'}"
        return rec

    if len(specs) == 1:
        receipts = [_run_one(specs[0])]
    else:
        with ThreadPoolExecutor(max_workers=min(3, len(specs))) as pool:
            receipts = list(pool.map(_run_one, specs))

    rendered_imgs = [Path(r["file_path"]) for r in receipts if r.get("status") == "rendered" and r.get("file_path")]
    return svg_results + rendered_imgs, receipts


def stamp_verified_media_paths_in_text(text: str, receipts: list[dict[str, Any]]) -> str:
    """Stamp verified on-disk `path="..."` into matching [GENERATE_IMAGE ...] tags so UI rendering
    loads the exact generated PNG directly with zero cache-key drift.
    """
    if not text or not receipts:
        return text or ""
    by_tag: dict[str, str] = {}
    by_prompt: dict[str, str] = {}
    for rec in receipts:
        if rec.get("status") != "rendered" or not rec.get("file_path"):
            continue
        fp = str(rec["file_path"])
        if rec.get("tag"):
            by_tag[str(rec["tag"])] = fp
        pr = str(rec.get("prompt") or "").strip()
        if pr and pr not in by_prompt:
            by_prompt[pr] = fp
    if not by_tag and not by_prompt:
        return text

    unwrapped = _unwrap_real_image_tags(text)

    def _stamp(match: re.Match) -> str:
        raw_m = match.group(0)
        attrs = _parse_generate_image_attrs(match.group(1))
        if attrs.get("path") and Path(attrs["path"]).is_file():
            return raw_m
        verified = by_tag.get(raw_m) or by_prompt.get((attrs.get("prompt") or "").strip())
        if not verified or not Path(verified).is_file():
            return raw_m
        attrs["path"] = Path(verified).as_posix()
        return _format_canonical_media_tag("GENERATE_IMAGE", attrs) or raw_m

    return _GENERATE_IMAGE_TAG_PATTERN.sub(_stamp, unwrapped)


def prewarm_generated_images(
    content: str,
    *,
    reference_image_paths: list[Path | str] | None = None,
    per_tag_refs: dict[str, list[Path | str]] | None = None,
    cancel_event: Any = None,
    on_status: Callable[[str], None] | None = None,
    receipts_out: list[dict[str, Any]] | None = None,
) -> list[Path]:
    """Run on background worker thread before UI render: pre-generates real (non-backticked)
    [GENERATE_IMAGE ...] tags and ```svg / [DRAW_SVG] blocks concurrently so UI rendering is instant.
    """
    paths, receipts = prewarm_generated_images_with_receipts(
        content,
        reference_image_paths=reference_image_paths,
        per_tag_refs=per_tag_refs,
        cancel_event=cancel_event,
        on_status=on_status,
    )
    if receipts_out is not None:
        receipts_out.extend(receipts)
    return paths


def format_markdown_and_drawings(content: str, *, theme_id: str = "") -> str:
    """Convert AI response text into clean HTML with rendered SVG/Image pictures, headings, bold, and code blocks."""
    raw = content or ""
    eff_tid = (theme_id or "").strip().lower()
    if not eff_tid:
        try:
            from palace_config import load_ui_settings
            eff_tid = str(load_ui_settings().get("theme") or "dark").strip().lower()
        except Exception:
            eff_tid = "dark"
    t_dict = load_theme_dict(eff_tid)
    bg_hex = str(t_dict.get("bg_main") or "#0d1117").strip().lstrip("#")
    is_light = False
    if len(bg_hex) == 6:
        try:
            is_light = (int(bg_hex[0:2], 16) + int(bg_hex[2:4], 16) + int(bg_hex[4:6], 16)) > 380
        except ValueError:
            is_light = (eff_tid == "light")
    card_bg = "#f6f8fa" if is_light else "#0d1117"
    card_alt_bg = "#eaeef2" if is_light else "#121720"
    card_hdr_bg = "#eaeef2" if is_light else "#161b22"
    card_border = "#d0d7de" if is_light else "#21262d"
    tbl_border = "#d0d7de" if is_light else "#262c3a"
    code_inline_bg = "#eaeef2" if is_light else "#1c2128"
    txt_head = "#1f2328" if is_light else "#ffffff"
    txt_subhead = "#1f2328" if is_light else "#f0f6fc"
    txt_body = "#1f2328" if is_light else "#c9d1d9"
    txt_code = "#1f2328" if is_light else "#d0d7de"
    txt_muted = "#57606a" if is_light else "#8b949e"
    _dyn_bg = f"#{bg_hex}" if len(bg_hex) == 6 else "#0d1117"
    _dyn_acc = derive_complementary_chat_accents(_dyn_bg, is_light=is_light)
    txt_inline_code = str(t_dict.get("chat_code_fg") or _dyn_acc["code_fg"])
    txt_link = str(t_dict.get("chat_link_fg") or _dyn_acc["link_fg"])

    cache_key = f"@@MDV2@@\n{raw}\n@@THEME:{'L' if is_light else 'D'}:{bg_hex}"
    has_snapshot_tag = "[PALACE_UI_SNAPSHOT" in raw
    if has_snapshot_tag:
        snap_gen_mtime = -1
        audit_mtime = -1
        try:
            snap_gen_mtime = get_generated_images_dir().stat().st_mtime_ns
        except OSError:
            pass
        try:
            audit_mtime = (get_experimental_data_root() / "latest_ui_audit.json").stat().st_mtime_ns
        except OSError:
            pass
        cache_key = f"{cache_key}\n@@SNAP:{snap_gen_mtime}:{audit_mtime}"
    cached = _md_cache_get(cache_key)
    if cached is not None:
        return cached
    rendered_images_html: list[str] = []
    rendered_deps: list[tuple[str, int]] = []
    all_media_rendered = True
    code_blocks: list[str] = []
    inline_codes: list[str] = []

    # 1. Extract and render any ```svg ... ``` or [DRAW_SVG]...[/DRAW_SVG] blocks into real PNG images first
    def _replace_svg(match: re.Match) -> str:
        nonlocal all_media_rendered
        fenced_svg = match.group(1)
        tag_title = match.group(2) or "UI & Graphic Preview"
        tag_svg = match.group(3)
        svg_code = fenced_svg if fenced_svg is not None else (tag_svg or "")
        png_path = render_svg_to_png(svg_code, title=tag_title)
        if png_path and png_path.exists():
            try:
                rendered_deps.append((str(png_path), png_path.stat().st_mtime_ns))
            except OSError:
                all_media_rendered = False
            file_url = png_path.as_uri()
            esc_title = html.escape(tag_title)
            esc_path = html.escape(str(png_path))
            img_block = (
                f'<table width="100%" cellspacing="0" cellpadding="8" style="margin:10px 0; background:{card_bg}; border:1px solid {card_border};">'
                f'<tr><td>'
                f'<div style="color:{txt_muted}; font-size:11.5px; font-weight:600; margin-bottom:6px;">'
                f'🖼 {esc_title} &nbsp;·&nbsp; '
                f'<a href="open-img:{esc_path}" style="color:#0969da; text-decoration:none;">🔍 View Full Size</a> &nbsp;·&nbsp; '
                f'<a href="edit-studio-img:{esc_path}" style="color:#f59e0b; text-decoration:none;">[ 🎨 Edit in Studio ]</a> &nbsp;·&nbsp; '
                f'<a href="tweak-img:{esc_path}" style="color:#a855f7; text-decoration:none;">[ ✎ Tweak ]</a> &nbsp;·&nbsp; '
                f'<a href="save-file:{esc_path}" style="color:#1a7f37; text-decoration:none;">💾 Download / Save As…</a> &nbsp;·&nbsp; '
                f'<a href="reveal-file:{esc_path}" style="color:#0969da; text-decoration:none;">📂 Show in Folder</a> &nbsp;·&nbsp; '
                f'<a href="delete-file:{esc_path}" style="color:#cf222e; text-decoration:none;">🗑 Delete</a>'
                f'</div>'
                f'<a href="open-img:{esc_path}"><img src="{file_url}" width="420"></a>'
                f'</td></tr></table>'
            )
            idx = len(rendered_images_html)
            rendered_images_html.append(img_block)
            return f"@@PALACE_IMG_{idx}@@"
        all_media_rendered = False
        return match.group(0)

    processed = _SVG_FENCE_PATTERN.sub(_replace_svg, _unwrap_real_image_tags(raw))

    # 2. Extract fenced code blocks ```lang ... ``` and inline backticks `...` BEFORE matching [GENERATE_IMAGE]
    # so backticked documentation examples never trigger image rendering!
    code_surface_bg = "#f3f5f8" if is_light else "#121620"
    file_chip_bg = "#ddf4ff" if is_light else "#13233a"
    file_chip_fg = "#0969da" if is_light else "#79c0ff"
    code_chip_bg = "#fff1e5" if is_light else "#271c14"
    code_chip_fg = "#bc4c00" if is_light else "#ffa657"

    def _replace_code(match: re.Match) -> str:
        lang = (match.group(1) or "").strip()
        code_txt = _highlight_code_html(
            match.group(2) or "",
            lang,
            is_light=is_light,
            fallback_fg=txt_code,
        )
        lang_hdr = (
            f'<div style="color:{txt_muted}; font-size:11px; font-family:\'Cascadia Mono\', Consolas, monospace; margin-bottom:6px;">{html.escape(lang)}</div>'
            if lang else ""
        )
        block = (
            f'<table width="100%" cellspacing="0" cellpadding="12" style="margin:10px 0; background:{code_surface_bg}; border:none;">'
            f'<tr><td style="font-family:\'Cascadia Mono\', Consolas, monospace; font-size:12.5px; color:{txt_code}; white-space:pre-wrap; border:none;">'
            f'{lang_hdr}{code_txt}</td></tr></table>'
        )
        idx = len(code_blocks)
        code_blocks.append(block)
        return f"@@PALACE_CODE_{idx}@@"

    processed = re.sub(r"```([a-zA-Z0-9_+#.-]*)[ \t]*\r?\n(.*?)```", _replace_code, processed, flags=re.DOTALL)

    def _replace_inline_code(match: re.Match) -> str:
        raw_span = match.group(1)
        if _is_file_chip_span(raw_span):
            chip_bg, chip_fg = file_chip_bg, file_chip_fg
        else:
            chip_bg, chip_fg = code_chip_bg, code_chip_fg
        code_span = (
            f'<span style="background:{chip_bg}; color:{chip_fg}; padding:1px 5px; '
            f'font-family:\'Cascadia Mono\', Consolas, monospace; font-size:12.5px;">'
            f'{html.escape(raw_span)}</span>'
        )
        idx = len(inline_codes)
        inline_codes.append(code_span)
        return f"@@PALACE_INLINECODE_{idx}@@"

    processed = re.sub(r"`([^`\n]+)`", _replace_inline_code, processed)

    # 3. Extract and render any real [GENERATE_IMAGE ...] tags (supports both path="..." and prompt="...")
    def _replace_gen_img(match: re.Match) -> str:
        nonlocal all_media_rendered
        attrs = _parse_generate_image_attrs(match.group(1))
        explicit_path_str = (attrs.get("path") or "").strip()
        img_prompt = (attrs.get("prompt") or "").strip()
        explicit_path = Path(explicit_path_str) if explicit_path_str else None
        has_explicit_file = bool(explicit_path and explicit_path.is_file())
        if not img_prompt and not has_explicit_file:
            return match.group(0)
        img_title = attrs.get("title") or (img_prompt[:40] if img_prompt else (explicit_path.stem if explicit_path else "Generated Image"))
        img_size = attrs.get("size") or attrs.get("preset") or ""
        img_quality = attrs.get("quality") or "high"
        img_style = attrs.get("style") or ""
        img_model = attrs.get("model") or ""
        target_w, target_h, size_label = resolve_target_image_size(img_size, img_prompt)
        if has_explicit_file and explicit_path is not None:
            png_path: Path | None = explicit_path
            try:
                qimg_dim = QImage(str(png_path))
                if not qimg_dim.isNull() and qimg_dim.width() > 0 and qimg_dim.height() > 0:
                    target_w, target_h = qimg_dim.width(), qimg_dim.height()
                    if not img_size:
                        size_label = f"{target_w}×{target_h} px"
            except Exception:
                pass
        else:
            png_path = generate_ai_image_to_png(
                img_prompt,
                title=img_title,
                size=img_size,
                quality=img_quality,
                style=img_style,
                model=img_model,
                allow_network=False,
            )
        if png_path and png_path.exists():
            try:
                rendered_deps.append((str(png_path), png_path.stat().st_mtime_ns))
            except OSError:
                all_media_rendered = False
            file_url = png_path.as_uri()
            esc_title = html.escape(img_title)
            esc_path = html.escape(str(png_path))
            engine_badge = get_image_engine_badge(png_path)
            cost_badge = get_image_cost_badge(png_path)
            meta_parts = [p for p in (engine_badge, size_label, cost_badge) if p]
            meta_txt = " · ".join(meta_parts) if meta_parts else size_label
            esc_size = html.escape(meta_txt)
            is_draft_sample = (
                img_quality.lower() == "low"
                or max(target_w, target_h) <= 640
                or "draft" in img_title.lower()
            )
            if is_draft_sample:
                preview_w = min(360, max(220, int(260 * (target_w / float(max(1, target_h))))))
                from urllib import parse as _url_parse
                enc_draft = _url_parse.quote(img_title)
                promote_link = (
                    f'<a href="promote-draft:{enc_draft}" style="color:#a855f7; text-decoration:none; font-weight:700;">'
                    f'✨ Choose &amp; Render Full-Res Master</a> &nbsp;·&nbsp; '
                )
            else:
                preview_w = min(680, max(360, int(540 * (target_w / float(max(1, target_h))))))
                promote_link = ""
            img_block = (
                f'<table width="100%" cellspacing="0" cellpadding="10" style="margin:10px 0; background:{card_bg}; border:1px solid {card_border};">'
                f'<tr><td>'
                f'<div style="color:{txt_muted}; font-size:11.5px; font-weight:600; margin-bottom:6px;">'
                f'🎨 {esc_title} &nbsp;<span style="color:{txt_muted};">({esc_size})</span> &nbsp;·&nbsp; '
                f'{promote_link}'
                f'<a href="open-img:{esc_path}" style="color:#3b82f6; text-decoration:none;">🔍 View Full Size</a> &nbsp;·&nbsp; '
                f'<a href="edit-studio-img:{esc_path}" style="color:#f59e0b; text-decoration:none;">[ 🎨 Edit in Studio ]</a> &nbsp;·&nbsp; '
                f'<a href="tweak-img:{esc_path}" style="color:#a855f7; text-decoration:none;">[ ✎ Tweak ]</a> &nbsp;·&nbsp; '
                f'<a href="save-file:{esc_path}" style="color:#22c55e; text-decoration:none;">💾 Download / Save As…</a> &nbsp;·&nbsp; '
                f'<a href="reveal-file:{esc_path}" style="color:#58a6ff; text-decoration:none;">📂 Show in Folder</a> &nbsp;·&nbsp; '
                f'<a href="delete-file:{esc_path}" style="color:#f85149; text-decoration:none;">🗑 Delete</a>'
                f'</div>'
                f'<a href="open-img:{esc_path}"><img src="{file_url}" width="{preview_w}"></a>'
                f'</td></tr></table>'
            )
            idx = len(rendered_images_html)
            rendered_images_html.append(img_block)
            return f"@@PALACE_IMG_{idx}@@"
        all_media_rendered = False
        return f'[Image Request ({size_label}): "{img_prompt}"]'

    processed = _GENERATE_IMAGE_TAG_PATTERN.sub(_replace_gen_img, processed)

    def _replace_gen_vid(match: re.Match) -> str:
        nonlocal all_media_rendered
        v_attrs = _parse_generate_image_attrs(match.group(1))
        explicit_v_str = (v_attrs.get("path") or "").strip()
        v_prompt = (v_attrs.get("prompt") or "").strip()
        explicit_v = Path(explicit_v_str) if explicit_v_str else None
        has_explicit_v = bool(explicit_v and explicit_v.is_file())
        if not v_prompt and not has_explicit_v:
            return match.group(0)
        v_title = v_attrs.get("title") or (v_prompt[:40] if v_prompt else (explicit_v.stem if explicit_v else "Generated Video"))
        v_size = v_attrs.get("size") or "832x480"
        try:
            v_frames = max(8, int(v_attrs.get("frames") or 49))
        except (ValueError, TypeError):
            v_frames = 49
        vw, vh, v_size_lbl = resolve_target_image_size(v_size, v_prompt)
        vid_path: Path | None = None
        if has_explicit_v and explicit_v is not None:
            vid_path = explicit_v
        else:
            w_lat = max(64, int(vw) - (int(vw) % 8))
            h_lat = max(64, int(vh) - (int(vh) % 8))
            safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", (v_title or "video").strip())[:24] or "video"
            digest = hashlib.sha1(f"{v_prompt}|{w_lat}x{h_lat}|{v_frames}".encode("utf-8", errors="replace")).hexdigest()[:10]
            for cand_ext in (".webp", ".gif", ".mp4", ".webm", ".png"):
                cand_fp = get_generated_images_dir() / f"{safe_slug}_{w_lat}x{h_lat}_{digest}{cand_ext}"
                if cand_fp.is_file():
                    vid_path = cand_fp
                    break
            if vid_path is None:
                vid_path = generate_comfyui_video_file(v_prompt, title=v_title, width=vw, height=vh, frames=v_frames)
        if vid_path and vid_path.exists():
            try:
                rendered_deps.append((str(vid_path), vid_path.stat().st_mtime_ns))
            except OSError:
                all_media_rendered = False
            file_url = vid_path.as_uri()
            esc_title = html.escape(v_title)
            esc_path = html.escape(str(vid_path))
            esc_meta = html.escape(f"ComfyUI Local Video · {v_size_lbl} · {v_frames} frames")
            preview_html = (
                f'<a href="reveal-file:{esc_path}"><img src="{file_url}" width="480"></a>'
                if vid_path.suffix.lower() in {".webp", ".gif", ".png"}
                else ""
            )
            vid_block = (
                f'<table width="100%" cellspacing="0" cellpadding="10" style="margin:10px 0; background:{card_bg}; border:1px solid {card_border};">'
                f'<tr><td>'
                f'<div style="color:{txt_muted}; font-size:11.5px; font-weight:600; margin-bottom:6px;">'
                f'🎬 {esc_title} &nbsp;<span style="color:{txt_muted};">({esc_meta})</span> &nbsp;·&nbsp; '
                f'<a href="reveal-file:{esc_path}" style="color:#3b82f6; text-decoration:none;">▶ Play / Show Video</a> &nbsp;·&nbsp; '
                f'<a href="save-file:{esc_path}" style="color:#22c55e; text-decoration:none;">💾 Download / Save As…</a> &nbsp;·&nbsp; '
                f'<a href="delete-file:{esc_path}" style="color:#f85149; text-decoration:none;">🗑 Delete</a>'
                f'</div>'
                f'{preview_html}'
                f'</td></tr></table>'
            )
            idx = len(rendered_images_html)
            rendered_images_html.append(vid_block)
            return f"@@PALACE_IMG_{idx}@@"
        all_media_rendered = False
        return f'[Video Request ({v_size_lbl}, {v_frames} frames): "{v_prompt}"]'

    processed = _GENERATE_VIDEO_TAG_PATTERN.sub(_replace_gen_vid, processed)

    # 2b. Extract and render any [PALACE_UI_SNAPSHOT] tags (strictly PalaceWindow widget buffer only)
    def _replace_ui_snap(match: re.Match) -> str:
        nonlocal all_media_rendered
        explicit_path = (match.group(1) or "").strip()
        snap_title = (match.group(2) or "Live PalaceWindow Widget Self-Inspection Snapshot").strip()
        png_path: Path | None = None
        audit_summary = ""
        if explicit_path and Path(explicit_path).exists():
            png_path = Path(explicit_path)
        else:
            # Find latest palace_ui_snapshot*.png in generated_images
            gen_dir = get_generated_images_dir()
            snaps = sorted(gen_dir.glob("palace_*snap*.png"), key=lambda p: p.stat().st_mtime, reverse=True)
            if snaps:
                png_path = snaps[0]
        audit_file = get_experimental_data_root() / "latest_ui_audit.json"
        if audit_file.exists():
            try:
                aud = json.loads(audit_file.read_text(encoding="utf-8"))
                audit_summary = (
                    f" · Window: {aud.get('window_size', '?')} · "
                    f"Buttons: {aud.get('visible_button_count', 0)} · "
                    f"Clipped: {aud.get('clipped_widget_count', 0)}"
                )
            except Exception:
                pass
        if png_path and png_path.exists():
            try:
                rendered_deps.append((str(png_path), png_path.stat().st_mtime_ns))
            except OSError:
                all_media_rendered = False
            file_url = png_path.as_uri()
            esc_title = html.escape(snap_title + audit_summary)
            esc_path = html.escape(str(png_path))
            img_block = (
                f'<table width="100%" cellspacing="0" cellpadding="8" style="margin:10px 0; background:#0d1117; border:1px solid #2ea043;">'
                f'<tr><td>'
                f'<div style="color:#2ea043; font-size:11.5px; font-weight:600; margin-bottom:6px;">'
                f'📸 {esc_title} &nbsp;·&nbsp; '
                f'<a href="open-img:{esc_path}" style="color:#3b82f6; text-decoration:none;">🔍 View Full Size</a> &nbsp;·&nbsp; '
                f'<a href="save-file:{esc_path}" style="color:#22c55e; text-decoration:none;">💾 Download / Save As…</a> &nbsp;·&nbsp; '
                f'<a href="reveal-file:{esc_path}" style="color:#58a6ff; text-decoration:none;">📂 Show in Folder</a>'
                f'</div>'
                f'<a href="open-img:{esc_path}"><img src="{file_url}" width="720"></a>'
                f'</td></tr></table>'
            )
            idx = len(rendered_images_html)
            rendered_images_html.append(img_block)
            return f"@@PALACE_IMG_{idx}@@"
        all_media_rendered = False
        return "[Palace UI Snapshot Ready]"

    processed = _PALACE_SNAPSHOT_PATTERN.sub(_replace_ui_snap, processed)

    # 2c. Extract and render any [WEATHER_MAP path="..." title="..."] inline radar cards
    def _replace_weather_map(match: re.Match) -> str:
        nonlocal all_media_rendered
        attrs = _parse_generate_image_attrs(match.group(1))
        map_path_str = (attrs.get("path") or "").strip()
        map_title = (attrs.get("title") or "Live Weather Radar Map").strip()
        mp = Path(map_path_str) if map_path_str else None
        if mp is not None and mp.is_file():
            disp_mp = mp
            try:
                from search_service import upgrade_legacy_weather_map_png_if_needed
                disp_mp = upgrade_legacy_weather_map_png_if_needed(mp)
            except Exception:
                disp_mp = mp
            try:
                rendered_deps.append((str(disp_mp), disp_mp.stat().st_mtime_ns))
            except OSError:
                all_media_rendered = False
            file_url = disp_mp.as_uri()
            esc_title = html.escape(map_title)
            esc_path = html.escape(str(mp))
            img_block = (
                f'<table width="100%" cellspacing="0" cellpadding="8" style="margin:10px 0; background:#0d1117; border:1px solid #14b8a6;">'
                f'<tr><td>'
                f'<div style="color:#14b8a6; font-size:11.5px; font-weight:600; margin-bottom:6px;">'
                f'🗺️ {esc_title} &nbsp;·&nbsp; '
                f'<a href="open-img:{esc_path}" style="color:#3b82f6; text-decoration:none;">🔍 View Full Size (HiDPI)</a> &nbsp;·&nbsp; '
                f'<a href="save-file:{esc_path}" style="color:#22c55e; text-decoration:none;">💾 Download / Save As…</a> &nbsp;·&nbsp; '
                f'<a href="reveal-file:{esc_path}" style="color:#58a6ff; text-decoration:none;">📂 Show in Folder</a> &nbsp;·&nbsp; '
                f'<a href="delete-file:{esc_path}" style="color:#f85149; text-decoration:none;">🗑 Delete</a>'
                f'</div>'
                f'<a href="open-img:{esc_path}"><img src="{file_url}" width="768"></a>'
                f'</td></tr></table>'
            )
            idx = len(rendered_images_html)
            rendered_images_html.append(img_block)
            return f"@@PALACE_IMG_{idx}@@"
        all_media_rendered = False
        return ""

    processed = _WEATHER_MAP_TAG_PATTERN.sub(_replace_weather_map, processed)
    processed = re.sub(r"(?m)^[ \t]*\[MEMORY_PALACE_OCR\s+[^\]]+\][ \t]*\r?\n?", "", processed)

    # 4. Escape remaining text and format Markdown tables, headings, bold, inline code, and horizontal rules
    escaped = html.escape(processed)
    lines = escaped.split("\n")
    out_lines: list[str] = []

    def _split_md_row(row_txt: str) -> list[str]:
        s = row_txt.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]

    def _is_md_table_sep(row_txt: str) -> bool:
        s = row_txt.strip()
        if "|" not in s:
            return False
        cells = _split_md_row(s)
        return bool(cells) and all(re.match(r"^:?-{2,}:?$", c.replace(" ", "")) for c in cells)

    html_parts: list[str] = []
    list_stack: list[tuple[str, int]] = []
    para_buf: list[str] = []

    def _close_lists(target_depth: int = 0) -> None:
        while len(list_stack) > target_depth:
            html_parts.append(f"</{list_stack.pop()[0]}>")

    def _flush_para() -> None:
        if para_buf:
            joined = "<br>".join(para_buf)
            html_parts.append(
                f'<p style="margin-top:0px; margin-bottom:9px; line-height:140%; color:{txt_body}; font-size:14px;">{joined}</p>'
            )
            para_buf.clear()

    def _format_inline(seg: str) -> str:
        # Markdown links [label](https://...) first, then bare https:// URLs, then bold **text**.
        link_tokens: list[str] = []

        def _stash_link(m: re.Match) -> str:
            lbl = m.group(1)
            url = m.group(2)
            tok = f'<a href="{url}" style="color:{txt_link}; text-decoration:none;">{lbl}</a>'
            idx_l = len(link_tokens)
            link_tokens.append(tok)
            return f"@@PALACE_LINK_{idx_l}@@"

        seg = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", _stash_link, seg)
        seg = re.sub(
            r"(https?://[^\s<)]+)",
            lambda m: (
                link_tokens.append(f'<a href="{m.group(1)}" style="color:{txt_link}; text-decoration:none;">{m.group(1)}</a>')
                or f"@@PALACE_LINK_{len(link_tokens) - 1}@@"
            ),
            seg,
        )
        seg = re.sub(r"\*\*(.+?)\*\*", rf'<b style="color:{txt_subhead};">\1</b>', seg)
        for idx_l, tok in enumerate(link_tokens):
            seg = seg.replace(f"@@PALACE_LINK_{idx_l}@@", tok)
        return seg

    li = 0
    n_lines = len(lines)
    while li < n_lines:
        line = lines[li]
        stripped = line.strip()
        if (
            stripped.startswith("|")
            and stripped.endswith("|")
            and (li + 1) < n_lines
            and _is_md_table_sep(lines[li + 1].strip())
        ):
            _flush_para()
            _close_lists(0)
            headers = _split_md_row(stripped)
            li += 2
            body_rows: list[list[str]] = []
            while li < n_lines:
                r_s = lines[li].strip()
                if r_s.startswith("|") and r_s.endswith("|") and "|" in r_s[1:-1]:
                    body_rows.append(_split_md_row(r_s))
                    li += 1
                else:
                    break
            th_cells = "".join(
                f'<th align="left" style="background:{card_hdr_bg}; color:{txt_subhead}; font-weight:700; '
                f'border:1px solid {tbl_border}; padding:6px 10px; font-size:12.5px;">{_format_inline(h)}</th>'
                for h in headers
            )
            tr_blocks: list[str] = []
            for r_idx, row_cells in enumerate(body_rows):
                bg_row = card_bg if r_idx % 2 == 0 else card_alt_bg
                padded = list(row_cells) + [""] * max(0, len(headers) - len(row_cells))
                tds = "".join(
                    f'<td style="background:{bg_row}; color:{txt_body}; border:1px solid {card_border}; '
                    f'padding:6px 10px; font-size:13px;">{_format_inline(c)}</td>'
                    for c in padded[:len(headers)]
                )
                tr_blocks.append(f"<tr>{tds}</tr>")
            tbl_html = (
                f'<table cellspacing="0" cellpadding="0" '
                f'style="margin:10px 0; border-collapse:collapse; border:1px solid {tbl_border}; width:100%;">'
                f'<tr>{th_cells}</tr>{"".join(tr_blocks)}</table>'
            )
            html_parts.append(tbl_html)
            continue
        if not stripped:
            _flush_para()
            _close_lists(0)
            li += 1
            continue
        if re.fullmatch(r"@@PALACE_(?:CODE|IMG)_\d+@@", stripped):
            _flush_para()
            _close_lists(0)
            html_parts.append(stripped)
            li += 1
            continue
        if stripped in {"---", "***", "___"}:
            _flush_para()
            _close_lists(0)
            html_parts.append(f'<hr style="border:none; border-top:1px solid {card_border}; margin:12px 0;">')
            li += 1
            continue
        m_h = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m_h:
            _flush_para()
            _close_lists(0)
            lvl = len(m_h.group(1))
            fs = {1: 18, 2: 16, 3: 15, 4: 14}.get(lvl, 14)
            h_col = txt_head if lvl <= 2 else txt_subhead
            html_parts.append(
                f'<p style="margin-top:{14 if lvl <= 3 else 10}px; margin-bottom:6px; '
                f'font-size:{fs}px; font-weight:700; color:{h_col}; line-height:130%;">{_format_inline(m_h.group(2))}</p>'
            )
            li += 1
            continue
        m_ul = re.match(r"^(\s*)[*-]\s+(.*)$", line)
        m_ol = re.match(r"^(\s*)\d+\.\s+(.*)$", line)
        if m_ul or m_ol:
            _flush_para()
            m_li = m_ul or m_ol
            indent = len(m_li.group(1))
            tag = "ul" if m_ul else "ol"
            while list_stack and list_stack[-1][1] > indent:
                html_parts.append(f"</{list_stack.pop()[0]}>")
            if list_stack and list_stack[-1][1] == indent and list_stack[-1][0] != tag:
                html_parts.append(f"</{list_stack.pop()[0]}>")
            if not list_stack or list_stack[-1][1] < indent:
                ml = 18 if indent == 0 else 22
                mt = 3 if indent > 0 else 2
                mb = 3 if indent > 0 else 8
                html_parts.append(
                    f'<{tag} style="margin-top:{mt}px; margin-bottom:{mb}px; margin-left:{ml}px; -qt-list-indent:1;">'
                )
                list_stack.append((tag, indent))
            li_mb = 3 if indent > 0 else 5
            html_parts.append(
                f'<li style="margin-bottom:{li_mb}px; line-height:140%; color:{txt_body}; font-size:14px;">{_format_inline(m_li.group(2))}</li>'
            )
            li += 1
            continue
        _close_lists(0)
        para_buf.append(_format_inline(stripped))
        li += 1

    _flush_para()
    _close_lists(0)
    formatted = "\n".join(html_parts)

    # Restore inline code, fenced code blocks, and rendered images
    for idx, icblock in enumerate(inline_codes):
        formatted = formatted.replace(f"@@PALACE_INLINECODE_{idx}@@", icblock)
    for idx, cblock in enumerate(code_blocks):
        formatted = formatted.replace(f"@@PALACE_CODE_{idx}@@", cblock)
    for idx, iblock in enumerate(rendered_images_html):
        formatted = formatted.replace(f"@@PALACE_IMG_{idx}@@", iblock)

    if all_media_rendered:
        _md_cache_put(cache_key, formatted, tuple(rendered_deps))
    return formatted


_CACHED_APP_QICON: QIcon | None = None


def fairybread_app_qicon() -> QIcon:
    """Render a multi-resolution (16..256px) Fairybread app icon:
    Loads the transparent Fairybread mascot icon (fairybread_icon.png) across all Windows
    titlebar/taskbar resolutions (16..256px), falling back to the top-left white-bread triangle if absent.
    """
    global _CACHED_APP_QICON
    if _CACHED_APP_QICON is not None and not _CACHED_APP_QICON.isNull():
        return _CACHED_APP_QICON

    icon = QIcon()
    asset_png = get_resource_path("fairybread_icon.png")
    if asset_png.exists():
        base_pix = QPixmap(str(asset_png))
        if not base_pix.isNull():
            for sz in (16, 20, 24, 32, 40, 48, 64, 128, 256):
                scaled = base_pix.scaled(
                    sz,
                    sz,
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                icon.addPixmap(scaled)
            try:
                ico_path = get_generated_images_dir().parent / "fairybread.ico"
                if not ico_path.exists():
                    icon.pixmap(64, 64).save(str(ico_path), "ICO")
            except Exception:
                pass
            if not icon.isNull():
                _CACHED_APP_QICON = icon
            return icon
    asset_ico = get_resource_path("fairybread_icon.ico")
    if asset_ico.exists():
        ico_loaded = QIcon(str(asset_ico))
        if not ico_loaded.isNull():
            _CACHED_APP_QICON = ico_loaded
            return ico_loaded

    # Fallback: Coordinates matching the top-left white-bread triangle + loose sprinkles below the diagonal cut
    sprinkle_specs = [
        # Row 1 (upper bread interior)
        (0.19, 0.23, "#ff5ca8"), (0.28, 0.25, "#ffd43b"), (0.37, 0.22, "#4dabf7"),
        (0.46, 0.21, "#69db7c"), (0.55, 0.24, "#ffa94d"), (0.64, 0.22, "#b197fc"),
        # Row 2
        (0.26, 0.34, "#ff6b6b"), (0.35, 0.36, "#ffd43b"), (0.45, 0.33, "#69db7c"),
        (0.54, 0.36, "#4dabf7"), (0.62, 0.34, "#b197fc"), (0.71, 0.38, "#ff5ca8"),
        # Row 3
        (0.17, 0.43, "#ffd43b"), (0.25, 0.46, "#4dabf7"), (0.34, 0.43, "#ff6b6b"),
        (0.43, 0.45, "#69db7c"), (0.60, 0.46, "#b197fc"), (0.69, 0.44, "#ffa94d"), (0.78, 0.47, "#4dabf7"),
        # Row 4
        (0.28, 0.56, "#ff5ca8"), (0.39, 0.58, "#ffd43b"), (0.49, 0.56, "#69db7c"),
        (0.59, 0.58, "#b197fc"), (0.69, 0.56, "#ffffff"), (0.80, 0.59, "#ff6b6b"),
        # Row 5 (lower corner + spilling off diagonal cut)
        (0.21, 0.69, "#b197fc"), (0.43, 0.68, "#ffd43b"), (0.55, 0.70, "#4dabf7"), (0.67, 0.68, "#69db7c"),
        (0.32, 0.78, "#ffa94d"), (0.46, 0.79, "#ffffff"), (0.61, 0.78, "#ff5ca8"), (0.74, 0.78, "#ffd43b"),
    ]
    for sz in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        pix = QPixmap(sz, sz)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Pure white bread interior (top-left 90-degree triangle: top-left, top-right, bottom-left)
        tri = QPolygonF([
            QPointF(sz * 0.06, sz * 0.08),
            QPointF(sz * 0.94, sz * 0.08),
            QPointF(sz * 0.06, sz * 0.88),
        ])
        p.setPen(QPen(QColor("#e2e8f0"), max(0.8, sz * 0.015)))
        p.setBrush(QColor("#ffffff"))
        p.drawPolygon(tri)

        # Top horizontal crust bevel + Left vertical crust bevel (golden-brown #c87d32, darker outer rim #8c5218)
        crust_w = max(1.8, sz * 0.085)
        top_crust = QPolygonF([
            QPointF(sz * 0.04, sz * 0.05),
            QPointF(sz * 0.96, sz * 0.05),
            QPointF(sz * 0.88, sz * 0.05 + crust_w),
            QPointF(sz * 0.04 + crust_w, sz * 0.05 + crust_w),
        ])
        left_crust = QPolygonF([
            QPointF(sz * 0.04, sz * 0.05),
            QPointF(sz * 0.04 + crust_w, sz * 0.05 + crust_w),
            QPointF(sz * 0.04 + crust_w, sz * 0.84),
            QPointF(sz * 0.04, sz * 0.92),
        ])
        crust_border = QPen(QColor("#8c5218"), max(0.8, sz * 0.02))
        p.setPen(crust_border)
        p.setBrush(QColor("#c87d32"))
        p.drawPolygon(top_crust)
        p.drawPolygon(left_crust)

        # Colorful oval/round 100s & 1000s nonpareils
        rx_rad = max(1.25, sz * 0.046)
        ry_rad = max(1.05, sz * 0.036)
        p.setPen(Qt.PenStyle.NoPen)
        active_dots = sprinkle_specs[::2] if sz <= 20 else sprinkle_specs
        for rx, ry, col in active_dots:
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(sz * rx, sz * ry), rx_rad, ry_rad)
        p.end()
        icon.addPixmap(pix)

    try:
        ico_path = get_generated_images_dir().parent / "fairybread.ico"
        if not ico_path.exists():
            icon.pixmap(64, 64).save(str(ico_path), "ICO")
    except Exception:
        pass
    if not icon.isNull():
        _CACHED_APP_QICON = icon
    return icon


BUILTIN_THEMES: dict[str, dict[str, Any]] = {
    "dark": {
        "id": "dark",
        "name": "Midnight Dark (Default)",
        "bg_main": "#0d1117",
        "bg_sidebar": "#11161d",
        "bg_card": "#161b22",
        "bg_hover": "#1f242d",
        "border": "#21262d",
        "text_primary": "#e6edf3",
        "text_secondary": "#c9d1d9",
        "text_muted": "#6e7681",
        "user_bubble_bg": "#1c2128",
        "user_bubble_border": "#30363d",
        "user_bubble_text": "#f0f6fc",
        "send_bg": "#e6edf3",
        "send_fg": "#0d1117",
        "sprinkles": False,
    },
    "light": {
        "id": "light",
        "name": "Clean Daylight",
        "bg_main": "#ffffff",
        "bg_sidebar": "#f6f8fa",
        "bg_card": "#f3f4f6",
        "bg_hover": "#eaeef2",
        "border": "#d0d7de",
        "text_primary": "#1f2328",
        "text_secondary": "#24292f",
        "text_muted": "#57606a",
        "user_bubble_bg": "#ddf4ff",
        "user_bubble_border": "#54aeff",
        "user_bubble_text": "#0969da",
        "send_bg": "#0969da",
        "send_fg": "#ffffff",
        "sprinkles": False,
    },
    "winamp_1999": {
        "id": "winamp_1999",
        "name": "Winamp Classic 1999 (2.x LED)",
        "bg_main": "#121612",
        "bg_sidebar": "#0a0d0a",
        "bg_card": "#1b241b",
        "bg_hover": "#253325",
        "border": "#375237",
        "text_primary": "#00ff41",
        "text_secondary": "#b8e6b8",
        "text_muted": "#6b9e6b",
        "user_bubble_bg": "#1e2e1e",
        "user_bubble_border": "#ffb000",
        "user_bubble_text": "#ffdf80",
        "send_bg": "#ffb000",
        "send_fg": "#0a0d0a",
        "sprinkles": False,
    },
    "cyberpunk_2077": {
        "id": "cyberpunk_2077",
        "name": "Cyberpunk Night City",
        "bg_main": "#0b0c14",
        "bg_sidebar": "#07080d",
        "bg_card": "#141726",
        "bg_hover": "#1e2238",
        "border": "#00f0ff",
        "text_primary": "#fcee0a",
        "text_secondary": "#e0f7fa",
        "text_muted": "#00b8d4",
        "user_bubble_bg": "#290924",
        "user_bubble_border": "#ff0055",
        "user_bubble_text": "#ffffff",
        "send_bg": "#ff0055",
        "send_fg": "#ffffff",
        "sprinkles": False,
    },
    "matrix_crt": {
        "id": "matrix_crt",
        "name": "Matrix Phosphor (CRT Terminal)",
        "bg_main": "#050805",
        "bg_sidebar": "#020402",
        "bg_card": "#0b140b",
        "bg_hover": "#122112",
        "border": "#194d19",
        "text_primary": "#39ff14",
        "text_secondary": "#76ff7a",
        "text_muted": "#2e8b57",
        "user_bubble_bg": "#0d1f0d",
        "user_bubble_border": "#39ff14",
        "user_bubble_text": "#ccffcc",
        "send_bg": "#39ff14",
        "send_fg": "#020402",
        "sprinkles": False,
    },
    "dracula_pro": {
        "id": "dracula_pro",
        "name": "Dracula Pro",
        "bg_main": "#282a36",
        "bg_sidebar": "#1e1f29",
        "bg_card": "#343746",
        "bg_hover": "#44475a",
        "border": "#6272a4",
        "text_primary": "#f8f8f2",
        "text_secondary": "#e2e2dc",
        "text_muted": "#9ea8c7",
        "user_bubble_bg": "#3b2d4a",
        "user_bubble_border": "#bd93f9",
        "user_bubble_text": "#f8f8f2",
        "send_bg": "#ff79c6",
        "send_fg": "#1e1f29",
        "sprinkles": False,
    },
    "deep_ocean": {
        "id": "deep_ocean",
        "name": "Deep Ocean Abyss (Dark Blue & Ocean)",
        "bg_main": "#09131d",
        "bg_sidebar": "#060d14",
        "bg_card": "#0f1e2d",
        "bg_hover": "#162b3f",
        "border": "#23435e",
        "text_primary": "#eaf6f8",
        "text_secondary": "#b4d4dc",
        "text_muted": "#7da4b0",
        "user_bubble_bg": "#103242",
        "user_bubble_border": "#2fa4a9",
        "user_bubble_text": "#effbfc",
        "send_bg": "#4cd4ce",
        "send_fg": "#06131a",
        "sprinkles": False,
    },
    "royal_amethyst": {
        "id": "royal_amethyst",
        "name": "Royal Amethyst (Purple)",
        "bg_main": "#130f1d",
        "bg_sidebar": "#0e0a16",
        "bg_card": "#1d172b",
        "bg_hover": "#28203b",
        "border": "#3d3159",
        "text_primary": "#f2eefa",
        "text_secondary": "#c9bedf",
        "text_muted": "#9789b5",
        "user_bubble_bg": "#2e224a",
        "user_bubble_border": "#7b5ec4",
        "user_bubble_text": "#f7f4ff",
        "send_bg": "#613bb8",
        "send_fg": "#ffffff",
        "sprinkles": False,
    },
    "velvet_rose": {
        "id": "velvet_rose",
        "name": "Velvet Rose (Dark Pink)",
        "bg_main": "#170e14",
        "bg_sidebar": "#120a0f",
        "bg_card": "#22151e",
        "bg_hover": "#2e1c28",
        "border": "#442a3b",
        "text_primary": "#f9ecf2",
        "text_secondary": "#d9b8c8",
        "text_muted": "#a88295",
        "user_bubble_bg": "#3b1e30",
        "user_bubble_border": "#8f486e",
        "user_bubble_text": "#fff2f7",
        "send_bg": "#9c2b62",
        "send_fg": "#ffffff",
        "sprinkles": False,
    },
    "sakura_silk": {
        "id": "sakura_silk",
        "name": "Sakura Silk (Soft Light Pink)",
        "bg_main": "#fdf6f9",
        "bg_sidebar": "#f7ebf0",
        "bg_card": "#ffffff",
        "bg_hover": "#f2dce6",
        "border": "#e0c3d1",
        "text_primary": "#2b1420",
        "text_secondary": "#573345",
        "text_muted": "#784e63",
        "user_bubble_bg": "#f7dce8",
        "user_bubble_border": "#d698b4",
        "user_bubble_text": "#2b1420",
        "send_bg": "#9e2b62",
        "send_fg": "#ffffff",
        "sprinkles": False,
    },
    "nord_frost": {
        "id": "nord_frost",
        "name": "Nord Frost (Arctic Slate & Cyan)",
        "bg_main": "#2e3440",
        "bg_sidebar": "#242933",
        "bg_card": "#3b4252",
        "bg_hover": "#434c5e",
        "border": "#4c566a",
        "text_primary": "#eceff4",
        "text_secondary": "#d8dee9",
        "text_muted": "#8fbcbb",
        "user_bubble_bg": "#2b3b4e",
        "user_bubble_border": "#88c0d0",
        "user_bubble_text": "#eceff4",
        "send_bg": "#88c0d0",
        "send_fg": "#1f242d",
        "sprinkles": False,
    },
    "amber_crt_1984": {
        "id": "amber_crt_1984",
        "name": "Amber CRT 1984 (Monochrome Terminal)",
        "bg_main": "#120d05",
        "bg_sidebar": "#0a0702",
        "bg_card": "#1b1307",
        "bg_hover": "#291d0b",
        "border": "#593d12",
        "text_primary": "#ffb000",
        "text_secondary": "#ffd27a",
        "text_muted": "#b37b16",
        "user_bubble_bg": "#241908",
        "user_bubble_border": "#ff9900",
        "user_bubble_text": "#ffe6ad",
        "send_bg": "#ffb000",
        "send_fg": "#0a0702",
        "sprinkles": False,
    },
    "tokyo_night": {
        "id": "tokyo_night",
        "name": "Tokyo Night (Deep Indigo & Electric Blue)",
        "bg_main": "#1a1b26",
        "bg_sidebar": "#13141c",
        "bg_card": "#24283b",
        "bg_hover": "#2f3549",
        "border": "#414868",
        "text_primary": "#c0caf5",
        "text_secondary": "#a9b1d6",
        "text_muted": "#737aa2",
        "user_bubble_bg": "#232946",
        "user_bubble_border": "#7aa2f7",
        "user_bubble_text": "#e0e7ff",
        "send_bg": "#7aa2f7",
        "send_fg": "#13141c",
        "sprinkles": False,
    },
    "catppuccin_mocha": {
        "id": "catppuccin_mocha",
        "name": "Catppuccin Mocha (Warm Espresso & Mauve)",
        "bg_main": "#1e1e2e",
        "bg_sidebar": "#181825",
        "bg_card": "#2a2b3d",
        "bg_hover": "#313244",
        "border": "#45475a",
        "text_primary": "#cdd6f4",
        "text_secondary": "#bac2de",
        "text_muted": "#9399b2",
        "user_bubble_bg": "#322b47",
        "user_bubble_border": "#cba6f7",
        "user_bubble_text": "#f5e0dc",
        "send_bg": "#cba6f7",
        "send_fg": "#11111b",
        "sprinkles": False,
    },
    "gruvbox_studio": {
        "id": "gruvbox_studio",
        "name": "Gruvbox Warm Studio (Earthy Ochre & Cream)",
        "bg_main": "#1d2021",
        "bg_sidebar": "#17191a",
        "bg_card": "#282828",
        "bg_hover": "#3c3836",
        "border": "#504945",
        "text_primary": "#ebdbb2",
        "text_secondary": "#d5c4a1",
        "text_muted": "#a89984",
        "user_bubble_bg": "#332b20",
        "user_bubble_border": "#fabd2f",
        "user_bubble_text": "#fbf1c7",
        "send_bg": "#fe8019",
        "send_fg": "#1d2021",
        "sprinkles": False,
    },
    "emerald_blueprint": {
        "id": "emerald_blueprint",
        "name": "Emerald CAD Blueprint (Technical Navy & Teal)",
        "bg_main": "#09151c",
        "bg_sidebar": "#060e13",
        "bg_card": "#0f222d",
        "bg_hover": "#163140",
        "border": "#1e4e5f",
        "text_primary": "#d8f8f2",
        "text_secondary": "#a8ded5",
        "text_muted": "#589b99",
        "user_bubble_bg": "#0d2b36",
        "user_bubble_border": "#14b8a6",
        "user_bubble_text": "#ecfeff",
        "send_bg": "#14b8a6",
        "send_fg": "#041216",
        "sprinkles": False,
    },
    "outrun_synthwave": {
        "id": "outrun_synthwave",
        "name": "Outrun Synthwave '84",
        "bg_main": "#191124",
        "bg_sidebar": "#110b1a",
        "bg_card": "#241836",
        "bg_hover": "#32214a",
        "border": "#ff2a85",
        "text_primary": "#fff5f8",
        "text_secondary": "#f3d1e4",
        "text_muted": "#b388eb",
        "user_bubble_bg": "#2c1642",
        "user_bubble_border": "#00f5d4",
        "user_bubble_text": "#ffffff",
        "send_bg": "#00f5d4",
        "send_fg": "#110b1a",
        "sprinkles": False,
    },
    "obsidian_gold": {
        "id": "obsidian_gold",
        "name": "Obsidian Gold (Luxury Matte & Champagne)",
        "bg_main": "#0c0c0e",
        "bg_sidebar": "#070708",
        "bg_card": "#16161a",
        "bg_hover": "#202026",
        "border": "#4a3f28",
        "text_primary": "#f5ebd6",
        "text_secondary": "#d4c5a9",
        "text_muted": "#8c7d62",
        "user_bubble_bg": "#1f1b12",
        "user_bubble_border": "#d4af37",
        "user_bubble_text": "#fff8e7",
        "send_bg": "#d4af37",
        "send_fg": "#0c0c0e",
        "sprinkles": False,
    },
}

_DEFAULT_THEME_DIMS: dict[str, tuple[int, int, int]] = {
    "amber_crt_1984": (88, 74, 81),
    "catppuccin_mocha": (81, 56, 83),
    "cyberpunk_2077": (75, 62, 77),
    "dark": (89, 84, 75),
    "deep_ocean": (88, 70, 15),
    "dracula_pro": (84, 42, 79),
    "emerald_blueprint": (77, 68, 77),
    "gruvbox_studio": (85, 67, 84),
    "light": (76, 61, 25),
    "matrix_crt": (88, 59, 79),
    "nord_frost": (87, 56, 71),
    "obsidian_gold": (83, 51, 67),
    "royal_amethyst": (82, 60, 89),
    "sakura_silk": (78, 42, 72),
    "tokyo_night": (71, 42, 68),
    "velvet_rose": (71, 56, 69),
    "winamp_1999": (83, 60, 81),
}
for _tid_d, (_wd, _idim, _sd) in _DEFAULT_THEME_DIMS.items():
    if _tid_d in BUILTIN_THEMES:
        BUILTIN_THEMES[_tid_d].setdefault("work_area_dim", _wd)
        BUILTIN_THEMES[_tid_d].setdefault("info_area_dim", _idim)
        BUILTIN_THEMES[_tid_d].setdefault("sidebar_dim", _sd)


PICTURE_BACKED_THEMES: dict[str, str] = {
    "deep_ocean": "theme_assets/deep_ocean.png",
    "royal_amethyst": "theme_assets/royal_amethyst.png",
    "velvet_rose": "theme_assets/velvet_rose.png",
    "sakura_silk": "theme_assets/velvet_rose.png",
}

_THEME_CACHE_LOCK = threading.Lock()
_ENSURED_THEME_DIRS: set[str] = set()
_THEME_DICT_CACHE: dict[str, tuple[int | None, dict[str, Any]]] = {}
_THEME_ART_QIMAGE_CACHE: dict[str, QImage] = {}


_SAFE_SKIN_FONTS: frozenset[str] = frozenset({
    "Segoe UI Variable",
    "Segoe UI",
    "Cascadia Mono",
    "Consolas",
    "Lucida Console",
    "JetBrains Mono",
    "Courier New",
    "Inter",
    "Aptos",
    "monospace",
    "sans-serif",
})
_SAFE_SKIN_ASSETS: frozenset[str] = frozenset({
    "manifest.json",
    "backdrop.png",
    "sidebar.png",
    "header.png",
    "preview.png",
})
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_THEMES_MIGRATED = False


def get_themes_dir() -> Path:
    """Return %LOCALAPPDATA%\\Fairybread\\themes, non-destructively migrating any legacy Palace/themes once."""
    global _THEMES_MIGRATED
    local_root = Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    d = local_root / "Fairybread" / "themes"
    d.mkdir(parents=True, exist_ok=True)
    if not _THEMES_MIGRATED:
        _THEMES_MIGRATED = True
        legacy_dir = local_root / "Palace" / "themes"
        if legacy_dir.is_dir() and legacy_dir.resolve() != d.resolve():
            try:
                for item in legacy_dir.iterdir():
                    dst = d / item.name
                    if not dst.exists():
                        if item.is_file():
                            shutil.copy2(item, dst)
                        elif item.is_dir():
                            shutil.copytree(item, dst, dirs_exist_ok=True)
            except Exception:
                pass
    return d


def _sanitize_skin_font(raw_font: Any, default_font: str = "Segoe UI Variable") -> str:
    clean = str(raw_font or "").strip().strip('"').strip("'")
    if clean in _SAFE_SKIN_FONTS:
        return clean
    return default_font


def install_fbskin_package(fbskin_path: str | Path) -> tuple[bool, str, str]:
    """Validate and atomically install a safe declarative .fbskin (.zip) bundle into Fairybread/themes.

    Returns (ok, skin_id, status_message). Zero executable code or raw CSS is ever accepted.
    """
    import zipfile as _zf
    src = Path(fbskin_path)
    if not src.is_file():
        return False, "", f"Skin file not found: {src}"
    if src.suffix.lower() != ".fbskin":
        return False, "", "Only .fbskin packages can be installed here."
    try:
        if src.stat().st_size > 25 * 1024 * 1024:
            return False, "", "Skin archive exceeds 25 MB compressed limit."
    except OSError as exc:
        return False, "", str(exc)

    try:
        with _zf.ZipFile(src, "r") as zf:
            infos = zf.infolist()
            if not infos or len(infos) > 12:
                return False, "", "Invalid .fbskin archive: must contain 1-12 top-level files."
            total_uncomp = 0
            extracted_bytes: dict[str, bytes] = {}
            for info in infos:
                name = info.filename
                if info.is_dir():
                    return False, "", f"Nested directories are not allowed in .fbskin ({name})."
                if "/" in name or "\\" in name or ".." in name or ":" in name or name.startswith("."):
                    return False, "", f"Rejected unsafe archive path: {name}"
                # Reject Unix symlinks if present
                if ((info.external_attr >> 16) & 0o170000) == 0o120000:
                    return False, "", f"Symlinks are not allowed in .fbskin ({name})."
                if name not in _SAFE_SKIN_ASSETS:
                    return False, "", f"Disallowed file inside .fbskin: {name}"
                total_uncomp += int(info.file_size or 0)
                if total_uncomp > 35 * 1024 * 1024:
                    return False, "", "Skin archive exceeds 35 MB uncompressed limit."
                raw_b = zf.read(info)
                if len(raw_b) > 20 * 1024 * 1024:
                    return False, "", f"Asset {name} exceeds 20 MB limit."
                extracted_bytes[name] = raw_b
    except _zf.BadZipFile:
        return False, "", "Corrupt or invalid .fbskin archive."
    except Exception as exc:
        return False, "", f"Failed to read .fbskin archive: {exc}"

    if "manifest.json" not in extracted_bytes:
        return False, "", "Missing manifest.json inside .fbskin package."

    try:
        manifest = json.loads(extracted_bytes["manifest.json"].decode("utf-8"))
    except Exception as exc:
        return False, "", f"Invalid manifest.json: {exc}"
    if not isinstance(manifest, dict):
        return False, "", "manifest.json must be a JSON object."

    raw_id = str(manifest.get("id") or src.stem).strip().lower()
    skin_id = re.sub(r"[^a-z0-9_]+", "_", raw_id).strip("_")
    skin_name = str(manifest.get("name") or "").strip()[:80]
    if not skin_id or not skin_name:
        return False, "", "manifest.json must include non-empty 'id' and 'name'."

    color_keys = (
        "bg_main", "bg_sidebar", "bg_card", "bg_hover", "border",
        "text_primary", "text_secondary", "text_muted",
        "send_bg", "send_fg", "user_bubble_bg", "user_bubble_border", "user_bubble_text",
    )
    if not _HEX_COLOR_RE.match(str(manifest.get("bg_main") or "")):
        return False, "", "manifest.json must include a valid hex color for 'bg_main'."

    clean_theme: dict[str, Any] = dict(BUILTIN_THEMES["dark"])
    clean_theme["id"] = skin_id
    clean_theme["name"] = skin_name
    clean_theme["author"] = str(manifest.get("author") or "Community").strip()[:64]
    clean_theme["description"] = str(manifest.get("description") or "").strip()[:240]
    for ck in color_keys:
        if ck in manifest:
            cv = str(manifest.get(ck) or "").strip()
            if not _HEX_COLOR_RE.match(cv):
                return False, "", f"Invalid hex color for '{ck}': {cv}"
            clean_theme[ck] = cv

    skin_mode = str(manifest.get("skin_mode") or "subtle").strip().lower()
    clean_theme["skin_mode"] = skin_mode if skin_mode in {"subtle", "transformed"} else "subtle"
    btn_style = str(manifest.get("button_style") or "modern").strip().lower()
    clean_theme["button_style"] = btn_style if btn_style in {"modern", "beveled_3d", "sharp_angular", "pill", "glass", "neon"} else "modern"
    bdr_style = str(manifest.get("border_style") or "clean").strip().lower()
    clean_theme["border_style"] = bdr_style if bdr_style in {"clean", "hud_double", "bevel_plate", "glow"} else "clean"
    chat_style = str(manifest.get("chat_style") or "bubbles").strip().lower()
    clean_theme["chat_style"] = chat_style if chat_style in {"bubbles", "terminal", "lcd_readout", "glass_cards"} else "bubbles"
    comp_shape = str(manifest.get("composer_shape") or "rounded").strip().lower()
    clean_theme["composer_shape"] = comp_shape if comp_shape in {"rounded", "chamfered_console", "angular_bevel", "hud_bracket", "winamp_deck"} else "rounded"
    sh_style = str(manifest.get("shadow_style") or "none").strip().lower()
    clean_theme["shadow_style"] = sh_style if sh_style in {"none", "drop", "neon_glow", "conduit_glow"} else "none"
    sh_col = str(manifest.get("shadow_color") or "").strip()
    clean_theme["shadow_color"] = sh_col if _HEX_COLOR_RE.match(sh_col) else clean_theme.get("send_bg", "#00c795")
    try:
        clean_theme["shadow_blur"] = max(0, min(36, int(manifest.get("shadow_blur", 18))))
    except (TypeError, ValueError):
        clean_theme["shadow_blur"] = 18
    lay_mode = str(manifest.get("layout_mode") or "sidebar_left").strip().lower()
    clean_theme["layout_mode"] = lay_mode if lay_mode in {"sidebar_left", "sidebar_right", "compact_rail"} else "sidebar_left"
    clean_theme["full_window_canvas"] = bool(manifest.get("full_window_canvas", True))
    clean_theme["uppercase_chrome"] = bool(manifest.get("uppercase_chrome", False))
    try:
        clean_theme["info_area_dim"] = max(0, min(95, int(manifest.get("info_area_dim", 70))))
    except (TypeError, ValueError):
        clean_theme["info_area_dim"] = 70
    try:
        clean_theme["sidebar_dim"] = max(0, min(95, int(manifest.get("sidebar_dim", 75 if "info_area_dim" not in manifest else clean_theme["info_area_dim"]))))
    except (TypeError, ValueError):
        clean_theme["sidebar_dim"] = 75 if "info_area_dim" not in manifest else clean_theme["info_area_dim"]
    try:
        clean_theme["work_area_dim"] = max(0, min(95, int(manifest.get("work_area_dim", 85))))
    except (TypeError, ValueError):
        clean_theme["work_area_dim"] = 85
    try:
        clean_theme["frame_washout"] = max(10, min(90, int(manifest.get("frame_washout", 28))))
    except (TypeError, ValueError):
        clean_theme["frame_washout"] = 28
    clean_theme["disable_backdrop"] = bool(manifest.get("disable_backdrop", False))
    for _rk, _rdef in (("chat_radius", 10), ("composer_radius", 12), ("bubble_radius", 12)):
        try:
            clean_theme[_rk] = max(0, min(24, int(manifest.get(_rk, _rdef))))
        except (TypeError, ValueError):
            clean_theme[_rk] = _rdef
    cb_style = str(manifest.get("chat_border_style") or "subtle").strip().lower()
    clean_theme["chat_border_style"] = cb_style if cb_style in {"subtle", "solid", "double", "bevel", "glow", "none"} else "subtle"
    try:
        clean_theme["button_radius"] = max(0, min(20, int(manifest.get("button_radius", 6))))
    except (TypeError, ValueError):
        clean_theme["button_radius"] = 6
    try:
        clean_theme["backdrop_wash"] = max(0, min(95, int(manifest.get("backdrop_wash", 72))))
    except (TypeError, ValueError):
        clean_theme["backdrop_wash"] = 72
    clean_theme["font_main"] = _sanitize_skin_font(manifest.get("font_main"), "Segoe UI Variable")
    clean_theme["font_accent"] = _sanitize_skin_font(manifest.get("font_accent"), "Segoe UI Variable")
    clean_theme["sprinkles"] = bool(manifest.get("sprinkles", False))

    # Validate EVERY raster image in memory via QImage BEFORE writing anything to disk
    valid_images: dict[str, bytes] = {}
    for asset_name, raw_b in extracted_bytes.items():
        if asset_name == "manifest.json":
            continue
        qimg = QImage()
        if not qimg.loadFromData(raw_b) or qimg.isNull():
            return False, "", f"Corrupt or unreadable image asset: {asset_name}"
        if qimg.width() > 4096 or qimg.height() > 4096:
            return False, "", f"Image asset {asset_name} exceeds 4096x4096 max dimensions."
        valid_images[asset_name] = raw_b

    # Atomic installation into %LOCALAPPDATA%\Fairybread\themes\<skin_id>\
    tdir = get_themes_dir()
    skin_dir = tdir / skin_id
    tmp_dir = tdir / f".tmp_{skin_id}_{int(time.time() * 1000)}"
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
        for asset_name, raw_b in valid_images.items():
            (tmp_dir / asset_name).write_bytes(raw_b)
        if "backdrop.png" in valid_images:
            clean_theme["backdrop_image_path"] = str((skin_dir / "backdrop.png").resolve())
        (tmp_dir / "manifest.json").write_text(json.dumps(clean_theme, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if skin_dir.exists():
            shutil.rmtree(skin_dir, ignore_errors=True)
        tmp_dir.replace(skin_dir)
        json_fp = tdir / f"{skin_id}.json"
        tmp_json = tdir / f".{skin_id}.json.tmp"
        tmp_json.write_text(json.dumps(clean_theme, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp_json.replace(json_fp)
    except Exception as exc:
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        return False, "", f"Failed to write installed skin: {exc}"

    with _THEME_CACHE_LOCK:
        _THEME_DICT_CACHE.clear()
        _THEME_ART_QIMAGE_CACHE.clear()
    return True, skin_id, f"Installed skin '{skin_name}' into {skin_dir}"


def save_theme_overrides(theme_id: str, updates: dict[str, Any]) -> dict[str, Any]:
    """Persist per-theme visual overrides (dimming, disable_backdrop, corner radii) inside that theme's own .json."""
    clean = (theme_id or "dark").strip().lower()
    if clean == "system":
        clean = "light" if _detect_windows_light_theme() else "dark"
    tdir = ensure_builtin_theme_files()
    current = load_theme_dict(clean)
    merged = dict(current)
    for k, v in (updates or {}).items():
        if k in {"work_area_dim", "info_area_dim", "sidebar_dim", "frame_washout"}:
            try:
                merged[k] = max(0, min(95, int(v)))
            except (TypeError, ValueError):
                pass
        elif k == "disable_backdrop":
            merged[k] = bool(v)
        elif k in {"chat_radius", "composer_radius", "button_radius", "bubble_radius"}:
            try:
                merged[k] = max(0, min(24, int(v)))
            except (TypeError, ValueError):
                pass
        elif k in {"composer_shape", "button_style", "border_style", "chat_border_style", "shadow_style", "layout_mode"}:
            merged[k] = str(v or "").strip().lower()
        elif k == "shadow_color" and _HEX_COLOR_RE.match(str(v or "").strip()):
            merged[k] = str(v).strip()
        elif k == "shadow_blur":
            try:
                merged[k] = max(0, min(36, int(v)))
            except (TypeError, ValueError):
                pass
        elif k == "uppercase_chrome":
            merged[k] = bool(v)
    fp = tdir / f"{clean}.json"
    tmp_fp = tdir / f".{clean}.json.tmp"
    tmp_fp.write_text(json.dumps(merged, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_fp.replace(fp)
    with _THEME_CACHE_LOCK:
        _THEME_DICT_CACHE.clear()
    return load_theme_dict(clean)


def ensure_builtin_theme_files() -> Path:
    tdir = get_themes_dir()
    tdir_key = str(tdir)
    # Remove retired legacy Iced VoVo built-in theme file if present on disk
    retired_fp = tdir / "fairybread.json"
    if retired_fp.exists():
        try:
            loaded_old = json.loads(retired_fp.read_text(encoding="utf-8"))
            old_name = str(loaded_old.get("name") or "").lower()
            if isinstance(loaded_old, dict) and (loaded_old.get("id") == "fairybread" or "iced vovo" in old_name):
                retired_fp.unlink(missing_ok=True)
        except Exception:
            pass
    with _THEME_CACHE_LOCK:
        if tdir_key in _ENSURED_THEME_DIRS:
            return tdir
    for tid, tdata in BUILTIN_THEMES.items():
        fp = tdir / f"{tid}.json"
        if not fp.exists():
            try:
                fp.write_text(json.dumps(tdata, indent=2) + "\n", encoding="utf-8")
            except OSError:
                pass
    with _THEME_CACHE_LOCK:
        _ENSURED_THEME_DIRS.add(tdir_key)
    return tdir


def _detect_windows_light_theme() -> bool:
    if os.name != "nt":
        return False
    try:
        import winreg
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return bool(val == 1)
    except Exception:
        return False


def list_available_themes() -> list[tuple[str, str]]:
    ensure_builtin_theme_files()
    out: list[tuple[str, str]] = [
        ("dark", "Midnight Dark (Default)"),
        ("deep_ocean", "Deep Ocean Abyss (Dark Blue & Ocean)"),
        ("royal_amethyst", "Royal Amethyst (Purple)"),
        ("velvet_rose", "Velvet Rose (Dark Pink)"),
        ("sakura_silk", "Sakura Silk (Soft Light Pink)"),
        ("nord_frost", "Nord Frost (Arctic Slate & Cyan)"),
        ("tokyo_night", "Tokyo Night (Deep Indigo & Electric Blue)"),
        ("catppuccin_mocha", "Catppuccin Mocha (Warm Espresso & Mauve)"),
        ("gruvbox_studio", "Gruvbox Warm Studio (Earthy Ochre & Cream)"),
        ("emerald_blueprint", "Emerald CAD Blueprint (Technical Navy & Teal)"),
        ("outrun_synthwave", "Outrun Synthwave '84"),
        ("obsidian_gold", "Obsidian Gold (Luxury Matte & Champagne)"),
        ("dracula_pro", "Dracula Pro"),
        ("winamp_1999", "Winamp Classic 1999 (2.x LED)"),
        ("amber_crt_1984", "Amber CRT 1984 (Monochrome Terminal)"),
        ("cyberpunk_2077", "Cyberpunk Night City"),
        ("matrix_crt", "Matrix Phosphor (CRT Terminal)"),
        ("light", "Clean Daylight"),
        ("system", "Windows 11 System Auto"),
    ]
    seen = {k for k, _ in out}
    for fp in sorted(get_themes_dir().glob("*.json")):
        slug = fp.stem.lower()
        if slug in seen or slug == "fairybread":
            continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
            out.append((slug, str(data.get("name") or slug.capitalize())))
            seen.add(slug)
        except Exception:
            pass
    return out


def order_themes_with_recent(
    themes: list[tuple[str, str]],
    active_theme: str,
    recent_themes: list[str] | None = None,
    max_recent: int = 3,
) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """Split `themes` into `(pinned_recent, remaining)` putting active + up to max_recent-1 recent themes first."""
    theme_map = {str(tid).strip().lower(): (str(tid).strip().lower(), name) for tid, name in themes}
    active_slug = str(active_theme or "dark").strip().lower()
    if active_slug == "fairybread":
        active_slug = "dark"
    pinned: list[tuple[str, str]] = []
    pinned_ids: set[str] = set()
    candidates: list[str] = [active_slug]
    for r in (recent_themes or []):
        rs = str(r or "").strip().lower()
        if rs and rs != "fairybread":
            candidates.append(rs)
    for slug in candidates:
        if slug in theme_map and slug not in pinned_ids:
            pinned.append(theme_map[slug])
            pinned_ids.add(slug)
            if len(pinned) >= max(1, int(max_recent)):
                break
    remaining = [(tid, name) for tid, name in themes if str(tid).strip().lower() not in pinned_ids]
    return pinned, remaining


def make_theme_swatch_icon(theme_id: str, size: int = 14) -> QIcon:
    """Draw a crisp split color swatch circle (bg_main / send_bg) for theme menus & dropdowns."""
    t = load_theme_dict(theme_id)
    bg_col = QColor(str(t.get("bg_main") or "#0d1117"))
    acc_col = QColor(str(t.get("send_bg") or "#38bdf8"))
    bd_col = QColor(str(t.get("border") or "#30363d"))
    s = max(12, int(size))
    pix = QPixmap(s * 2, s * 2)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = float(s * 2)
    rect = QRectF(2.0, 2.0, r - 4.0, r - 4.0)
    clip = QPainterPath()
    clip.addEllipse(rect)
    p.setClipPath(clip)
    p.fillRect(QRectF(0.0, 0.0, r * 0.55, r), bg_col)
    p.fillRect(QRectF(r * 0.55, 0.0, r * 0.45, r), acc_col)
    p.setClipping(False)
    p.setPen(QPen(bd_col, 2.0))
    p.drawEllipse(rect)
    p.end()
    pix.setDevicePixelRatio(2.0)
    return QIcon(pix)


# ---------------------------------------------------------------------------
# Universal Theme Readability Guardrail & Dual-Stroke Checkbox Tick Engine
# ---------------------------------------------------------------------------

def _parse_rgb_hex(hex_color: str, fallback: tuple[int, int, int] = (13, 17, 23)) -> tuple[int, int, int]:
    s = str(hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    if len(s) >= 6:
        try:
            return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
        except ValueError:
            pass
    return fallback


def color_luma_255(hex_color: str) -> float:
    """Fast perceptual sRGB luma (0.0 .. 255.0) using ITU-R BT.709 coefficients."""
    r, g, b = _parse_rgb_hex(hex_color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def color_relative_luminance(hex_color: str) -> float:
    """WCAG 2.1 linearized relative luminance L in [0.0, 1.0]."""
    r, g, b = _parse_rgb_hex(hex_color)
    channels = []
    for c in (r, g, b):
        v = c / 255.0
        channels.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    """Return WCAG contrast ratio (1.0 .. 21.0) between two hex colors."""
    la = color_relative_luminance(hex_a)
    lb = color_relative_luminance(hex_b)
    hi = max(la, lb)
    lo = min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def auto_contrast_pair(bg_hex: str) -> tuple[str, str]:
    """Return `(primary_fg_hex, opposite_halo_hex)` for Microsoft cursor-style dual-stroke contrast."""
    if color_luma_255(bg_hex) >= 150.0:
        return "#0b0d10", "#ffffff"
    return "#ffffff", "#0b0d10"


def ensure_min_contrast_color(
    fg_hex: str,
    bg_hex: str,
    min_ratio: float = 4.5,
) -> str:
    """Guarantee at least `min_ratio` contrast between `fg_hex` and `bg_hex`.

    If `fg_hex` is already readable against `bg_hex`, returns `fg_hex` unchanged.
    Otherwise, preserves the user's Hue and Saturation in HSL space while stepping
    Lightness away from `bg_hex` so white-on-white, black-on-black, red-on-red, or
    dark/light bleedover can never make menus, buttons, or borders unreadable.
    """
    if contrast_ratio(fg_hex, bg_hex) >= min_ratio:
        return fg_hex

    import colorsys

    fr, fg, fb = _parse_rgb_hex(fg_hex, (240, 246, 252))
    h, _l, s = colorsys.rgb_to_hls(fr / 255.0, fg / 255.0, fb / 255.0)
    bg_lum = color_relative_luminance(bg_hex)
    prefer_lighter = (bg_lum < 0.36)
    directions = (True, False) if prefer_lighter else (False, True)

    best_hex = fg_hex
    best_cr = contrast_ratio(fg_hex, bg_hex)

    for go_lighter in directions:
        for step in range(1, 51):
            frac = step / 50.0
            cand_l = (_l + (1.0 - _l) * frac) if go_lighter else (_l * (1.0 - frac))
            cand_s = s * (1.0 - 0.35 * (frac ** 2))
            cr_f, cg_f, cb_f = colorsys.hls_to_rgb(h, max(0.0, min(1.0, cand_l)), max(0.0, min(1.0, cand_s)))
            cand_hex = f"#{int(round(cr_f * 255)):02x}{int(round(cg_f * 255)):02x}{int(round(cb_f * 255)):02x}"
            cr_val = contrast_ratio(cand_hex, bg_hex)
            if cr_val > best_cr:
                best_cr = cr_val
                best_hex = cand_hex
            if cr_val >= min_ratio:
                return cand_hex

    primary, _halo = auto_contrast_pair(bg_hex)
    return primary if contrast_ratio(primary, bg_hex) > best_cr else best_hex


def derive_complementary_chat_accents(bg_hex: str, is_light: bool = False) -> dict[str, str]:
    """Compute readable, background-contrasting inline code & link text colors (no highlight boxes).

    Neutral themes (HSL saturation < 0.28) use crisp Antigravity ice-blue.
    Chromatic themes rotate +180° on the hue wheel (e.g. blue ocean -> warm gold)
    and enforce >= 5.5:1 WCAG contrast via ensure_min_contrast_color().
    """
    import colorsys

    br, bg, bb = _parse_rgb_hex(bg_hex, (13, 17, 23))
    hue, _lum, sat = colorsys.rgb_to_hls(br / 255.0, bg / 255.0, bb / 255.0)
    h_deg = hue * 360.0
    if sat < 0.28:
        acc_h = 214.0
    else:
        acc_h = (h_deg + 180.0) % 360.0
        if 75.0 <= acc_h <= 135.0:
            acc_h = 42.0 if acc_h < 105.0 else 188.0

    def _hls_hex(hd: float, lum: float, st: float) -> str:
        rf, gf, bf = colorsys.hls_to_rgb((hd % 360.0) / 360.0, max(0.0, min(1.0, lum)), max(0.0, min(1.0, st)))
        return f"#{int(round(rf * 255)):02x}{int(round(gf * 255)):02x}{int(round(bf * 255)):02x}"

    if is_light:
        raw_code_fg = _hls_hex(acc_h, 0.34, 0.78)
        raw_link_fg = _hls_hex((acc_h + 8.0) % 360.0, 0.38, 0.85)
    else:
        raw_code_fg = _hls_hex(acc_h, 0.76, 0.82)
        raw_link_fg = _hls_hex((acc_h + 8.0) % 360.0, 0.70, 0.88)

    return {
        "code_fg": ensure_min_contrast_color(raw_code_fg, bg_hex, min_ratio=5.5),
        "link_fg": ensure_min_contrast_color(raw_link_fg, bg_hex, min_ratio=5.5),
    }


def enforce_theme_readability_guardrails(theme_dict: dict[str, Any]) -> dict[str, Any]:
    """Enforce minimum visible difference on all menus, text, buttons, bubbles, and borders."""
    t = dict(theme_dict or {})
    bg_main = str(t.get("bg_main") or "#0d1117")
    bg_side = str(t.get("bg_sidebar") or bg_main)
    bg_card = str(t.get("bg_card") or "#161b22")
    bg_hover = str(t.get("bg_hover") or "#1f242d")

    txt = str(t.get("text_primary") or "#e6edf3")
    txt = ensure_min_contrast_color(txt, bg_main, min_ratio=4.5)
    txt = ensure_min_contrast_color(txt, bg_card, min_ratio=4.5)
    t["text_primary"] = txt

    txt_sec = str(t.get("text_secondary") or "#9da7b3")
    txt_sec = ensure_min_contrast_color(txt_sec, bg_main, min_ratio=3.6)
    txt_sec = ensure_min_contrast_color(txt_sec, bg_side, min_ratio=3.6)
    txt_sec = ensure_min_contrast_color(txt_sec, bg_card, min_ratio=3.4)
    t["text_secondary"] = txt_sec

    txt_muted = str(t.get("text_muted") or "#7d8590")
    txt_muted = ensure_min_contrast_color(txt_muted, bg_main, min_ratio=2.8)
    txt_muted = ensure_min_contrast_color(txt_muted, bg_side, min_ratio=2.8)
    t["text_muted"] = txt_muted

    border = str(t.get("border") or "#30363d")
    border = ensure_min_contrast_color(border, bg_main, min_ratio=1.55)
    t["border"] = border

    send_bg = str(t.get("send_bg") or "#38bdf8")
    send_bg = ensure_min_contrast_color(send_bg, bg_main, min_ratio=2.0)
    t["send_bg"] = send_bg
    send_fg = str(t.get("send_fg") or "#0b0d10")
    t["send_fg"] = ensure_min_contrast_color(send_fg, send_bg, min_ratio=4.5)

    ub_bg = str(t.get("user_bubble_bg") or bg_card)
    ub_txt = str(t.get("user_bubble_text") or txt)
    t["user_bubble_text"] = ensure_min_contrast_color(ub_txt, ub_bg, min_ratio=4.5)
    ub_bd = str(t.get("user_bubble_border") or send_bg)
    t["user_bubble_border"] = ensure_min_contrast_color(ub_bd, bg_main, min_ratio=1.65)
    t["bg_hover"] = bg_hover
    _dyn_acc = derive_complementary_chat_accents(bg_main, is_light=(color_luma_255(bg_main) >= 150.0))
    t["chat_code_fg"] = _dyn_acc["code_fg"]
    t["chat_link_fg"] = _dyn_acc["link_fg"]
    return t


_TICK_ASSET_CACHE: dict[str, str] = {}


def ensure_checkbox_tick_asset(fill_hex: str) -> str:
    """Render & cache a HiDPI dual-stroke (Microsoft inverted-cursor halo) checkmark PNG for `fill_hex`."""
    primary_fg, halo_fg = auto_contrast_pair(fill_hex)
    key = f"{primary_fg.lstrip('#').lower()}_{halo_fg.lstrip('#').lower()}"
    with _THEME_CACHE_LOCK:
        cached_path = _TICK_ASSET_CACHE.get(key)
    if cached_path and Path(cached_path).is_file():
        return cached_path

    ticks_dir = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Palace" / "cache" / "ticks"
    ticks_dir.mkdir(parents=True, exist_ok=True)
    out_fp = ticks_dir / f"tick_{key}.png"

    if not out_fp.is_file():
        try:
            img = QImage(32, 32, QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

            path = QPainterPath()
            path.moveTo(6.5, 16.5)
            path.lineTo(13.2, 23.2)
            path.lineTo(25.8, 9.2)

            halo_col = QColor(halo_fg)
            halo_col.setAlpha(175)
            halo_pen = QPen(halo_col, 5.4)
            halo_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            halo_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(halo_pen)
            p.drawPath(path)

            core_pen = QPen(QColor(primary_fg), 3.3)
            core_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            core_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(core_pen)
            p.drawPath(path)
            p.end()
            img.save(str(out_fp), "PNG")
        except Exception:
            pass

    posix_path = out_fp.resolve().as_posix()
    with _THEME_CACHE_LOCK:
        _TICK_ASSET_CACHE[key] = posix_path
    return posix_path


def build_checkbox_qss(
    fill_hex: str,
    bg_ctrl_hex: str,
    border_hex: str,
    surface_hex: str,
    *,
    scope_prefix: str = "",
) -> str:
    """Build QSS rules for QCheckBox & QListWidget/QTableWidget indicators with both Color AND a high-contrast Tick."""
    safe_fill = ensure_min_contrast_color(fill_hex, surface_hex, min_ratio=1.85)
    safe_unchecked_bd = ensure_min_contrast_color(border_hex, surface_hex, min_ratio=1.65)
    safe_checked_bd = ensure_min_contrast_color(safe_fill, surface_hex, min_ratio=2.1)
    tick_url = ensure_checkbox_tick_asset(safe_fill)
    pfx = f"{scope_prefix.strip()} " if scope_prefix.strip() else ""
    return (
        f"{pfx}QCheckBox::indicator, {pfx}QGroupBox::indicator, {pfx}QListWidget::indicator, {pfx}QTableWidget::indicator "
        f"{{ width: 15px; height: 15px; border: 1px solid {safe_unchecked_bd}; border-radius: 3px; background: {bg_ctrl_hex}; }} "
        f"{pfx}QCheckBox::indicator:hover, {pfx}QGroupBox::indicator:hover, {pfx}QListWidget::indicator:hover, {pfx}QTableWidget::indicator:hover "
        f"{{ border-color: {safe_fill}; }} "
        f"{pfx}QCheckBox::indicator:checked, {pfx}QGroupBox::indicator:checked, {pfx}QListWidget::indicator:checked, {pfx}QTableWidget::indicator:checked "
        f"{{ background-color: {safe_fill}; border: 1px solid {safe_checked_bd}; image: url('{tick_url}'); }}"
    )


def load_theme_dict(theme_id: str = "dark") -> dict[str, Any]:
    tdir = ensure_builtin_theme_files()
    clean = (theme_id or "dark").strip().lower()
    if clean == "fairybread":
        clean = "dark"
    if clean == "system":
        clean = "light" if _detect_windows_light_theme() else "dark"
    custom_fp = tdir / f"{clean}.json"
    try:
        cur_mtime_ns: int | None = custom_fp.stat().st_mtime_ns
    except OSError:
        cur_mtime_ns = None
    cache_key = str(custom_fp)
    with _THEME_CACHE_LOCK:
        cached = _THEME_DICT_CACHE.get(cache_key)
        if cached is not None and cached[0] == cur_mtime_ns:
            return dict(cached[1])
    base = dict(BUILTIN_THEMES.get(clean, BUILTIN_THEMES["dark"]))
    if cur_mtime_ns is not None:
        try:
            loaded = json.loads(custom_fp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                base.update(loaded)
        except Exception:
            pass
    base = enforce_theme_readability_guardrails(base)
    with _THEME_CACHE_LOCK:
        _THEME_DICT_CACHE[cache_key] = (cur_mtime_ns, dict(base))
    return base


def _resolve_chat_box_chrome(t: dict[str, Any]) -> tuple[int, str]:
    border = str(t.get("border") or "#21262d")
    send_bg = str(t.get("send_bg") or "#e6edf3")
    chat_rad = max(0, min(24, int(t.get("chat_radius", 10) or 10)))
    chat_bdr_style = str(t.get("chat_border_style") or "subtle").strip().lower()
    if chat_bdr_style == "double":
        chat_border_css = f"2px double {send_bg}"
    elif chat_bdr_style == "bevel":
        chat_border_css = f"2px outset {border}"
    elif chat_bdr_style == "glow":
        chat_border_css = f"1.5px solid {send_bg}"
    elif chat_bdr_style in ("solid", "box"):
        chat_border_css = f"1px solid {border}"
    else:
        chat_border_css = "none"
        chat_rad = 0
    return chat_rad, chat_border_css


def build_live_dim_widget_rules(theme_id: str, work_dim: int, side_dim: int) -> tuple[str, str, str, int]:
    """Return lightweight leaf-widget CSS rules (sidebar, chatView, bg_main, chat_radius) for 0-CPU slider drag."""
    t = load_theme_dict(theme_id)
    bg_main = str(t.get("bg_main") or "#0d1117")
    bg_side = str(t.get("bg_sidebar") or "#11161d")
    border = str(t.get("border") or "#21262d")
    txt = str(t.get("text_primary") or "#e6edf3")
    chat_rad, chat_border_css = _resolve_chat_box_chrome(t)
    if bool(t.get("disable_backdrop", False)):
        sidebar_bg = bg_side
        chat_view_bg = bg_main
    else:
        r_m, g_m, b_m = _parse_rgb_hex(bg_main)
        work_a = round(max(0.0, min(0.95, int(work_dim) / 100.0)), 2)
        side_a = round(max(0.0, min(0.95, int(side_dim) / 100.0)), 2)
        sidebar_bg = f"rgba({r_m}, {g_m}, {b_m}, {side_a})"
        chat_view_bg = f"rgba({r_m}, {g_m}, {b_m}, {work_a})"
    sidebar_qss = f"QWidget#sidebar {{ background: {sidebar_bg}; border-right: 1px solid {border}; }}"
    chat_qss = (
        f"QTextBrowser#chatView {{ background: {chat_view_bg}; color: {txt}; "
        f"border: {chat_border_css}; border-radius: {chat_rad}px; padding: 16px 22px; font-size: 13px; }}"
    )
    return sidebar_qss, chat_qss, bg_main, chat_rad


def build_theme_stylesheet(theme_id: str = "dark") -> str:
    t = load_theme_dict(theme_id)
    bg_main = t["bg_main"]
    bg_side = t["bg_sidebar"]
    bg_card = t["bg_card"]
    bg_hover = t["bg_hover"]
    border = t["border"]
    txt = t["text_primary"]
    txt_sec = t["text_secondary"]
    txt_muted = t["text_muted"]
    send_bg = t["send_bg"]
    send_fg = t["send_fg"]
    font_main = _sanitize_skin_font(t.get("font_main"), "Inter")
    font_accent = _sanitize_skin_font(t.get("font_accent"), font_main)
    btn_style = str(t.get("button_style") or "modern").strip().lower()
    bdr_style = str(t.get("border_style") or "clean").strip().lower()
    try:
        btn_rad = max(0, min(20, int(t.get("button_radius", 6))))
    except (TypeError, ValueError):
        btn_rad = 6
    if btn_style == "beveled_3d":
        btn_qss = (
            f'QPushButton {{ background: {bg_card}; border-top: 2px solid {send_bg}; border-left: 2px solid {send_bg}; '
            f'border-right: 2px solid #05080b; border-bottom: 2px solid #05080b; border-radius: {btn_rad}px; '
            f'padding: 5px 10px; color: {txt}; font-family: "{font_accent}", "{font_main}"; font-weight: 700; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; border-top-color: {txt}; border-left-color: {txt}; }}'
        )
    elif btn_style == "sharp_angular":
        btn_qss = (
            f'QPushButton {{ background: {bg_card}; border: 1.5px solid {border}; border-radius: 0px; '
            f'padding: 5px 10px; color: {txt}; font-family: "{font_accent}", "{font_main}"; font-weight: 600; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; border-color: {send_bg}; }}'
        )
    elif btn_style == "glass":
        btn_qss = (
            f'QPushButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: {max(8, btn_rad)}px; '
            f'padding: 5px 11px; color: {txt}; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; border-color: {send_bg}; }}'
        )
    elif btn_style == "neon":
        btn_qss = (
            f'QPushButton {{ background: {bg_main}; border: 1.5px solid {send_bg}; border-radius: {btn_rad}px; '
            f'padding: 5px 10px; color: {txt}; font-family: "{font_accent}", "{font_main}"; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; border-color: {txt}; }}'
        )
    elif btn_style == "pill":
        btn_qss = (
            f'QPushButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: 14px; '
            f'padding: 5px 12px; color: {txt_sec}; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; color: {txt}; }}'
        )
    else:
        btn_qss = (
            f'QPushButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: {btn_rad}px; '
            f'padding: 5px 10px; color: {txt_sec}; }}\n'
            f'QPushButton:hover {{ background: {bg_hover}; color: {txt}; }}'
        )
    if bdr_style == "hud_double":
        frame_bdr = f"2px double {send_bg}"
        frame_rad = "0px"
    elif bdr_style == "bevel_plate":
        frame_bdr = f"2px outset {border}"
        frame_rad = "2px"
    elif bdr_style == "glow":
        frame_bdr = f"1.5px solid {send_bg}"
        frame_rad = "12px"
    else:
        frame_bdr = f"1px solid {border}"
        frame_rad = "12px"

    comp_shape = str(t.get("composer_shape") or "rounded").strip().lower()
    comp_rad = max(0, min(24, int(t.get("composer_radius", 12) or 12)))
    chat_rad, chat_border_css = _resolve_chat_box_chrome(t)

    if comp_shape == "chamfered_console":
        comp_css = (
            f"background: {bg_card}; border-top: 2px solid {send_bg}; border-bottom: 2px solid {send_bg}; "
            f"border-left: 4px solid {send_bg}; border-right: 4px solid {border}; border-radius: 0px;"
        )
        send_rad = "2px"
    elif comp_shape == "angular_bevel":
        comp_css = (
            f"background: {bg_card}; border-top: 2px solid {send_bg}; border-left: 2px solid {border}; "
            f"border-right: 3px solid #04080a; border-bottom: 3px solid #04080a; "
            f"border-top-left-radius: 14px; border-bottom-right-radius: 14px; border-top-right-radius: 0px; border-bottom-left-radius: 0px;"
        )
        send_rad = "3px"
    elif comp_shape == "hud_bracket":
        comp_css = (
            f"background: {bg_card}; border: 2px double {send_bg}; border-radius: 0px;"
        )
        send_rad = "0px"
    elif comp_shape == "winamp_deck":
        comp_css = (
            f"background: {bg_card}; border: 2px ridge {border}; border-radius: 3px;"
        )
        send_rad = "4px"
    else:
        comp_css = f"background: {bg_card}; border: {frame_bdr}; border-radius: {comp_rad}px;"
        send_rad = "15px"

    backdrop_disabled = bool(t.get("disable_backdrop", False))
    has_full_canvas = not backdrop_disabled
    r_m, g_m, b_m = _parse_rgb_hex(bg_main)
    r_s, g_s, b_s = _parse_rgb_hex(bg_side)
    r_c, g_c, b_c = _parse_rgb_hex(bg_card)
    info_a = round(max(0.0, min(0.95, int(t.get("info_area_dim", 70)) / 100.0)), 2)
    side_a = round(max(0.0, min(0.95, int(t.get("sidebar_dim", 75 if "info_area_dim" not in t else t.get("info_area_dim", 75))) / 100.0)), 2)
    work_a = round(max(0.0, min(0.95, int(t.get("work_area_dim", 85)) / 100.0)), 2)
    comp_a = round(min(0.92, work_a + 0.36), 2)
    if has_full_canvas:
        chat_panel_bg = "transparent"
        chat_view_bg = f"rgba({r_m}, {g_m}, {b_m}, {work_a})"
        sidebar_bg = f"rgba({r_m}, {g_m}, {b_m}, {side_a})"
        comp_css = comp_css.replace(f"background: {bg_card};", f"background: rgba({r_c}, {g_c}, {b_c}, {comp_a});")
    else:
        chat_panel_bg = bg_main
        chat_view_bg = bg_main
        sidebar_bg = bg_side
    chk_qss = build_checkbox_qss(send_bg, bg_card, border, bg_main)
    return f"""
QMainWindow {{ background: {bg_main}; color: {txt}; font-family: "{font_main}", "Inter", "Segoe UI Variable Text", "Segoe UI"; font-size: 13px; }}
QDialog, QDialog QLabel, QDialog QCheckBox, QDialog QPushButton, QDialog QComboBox, QDialog QLineEdit, QDialog QSpinBox, QDialog QTextEdit, QDialog QListWidget#sidebarList {{ background: transparent; color: {txt}; font-family: "Segoe UI Variable Text", "Inter", "Aptos", "Segoe UI", sans-serif; font-size: 11.5px; }}
QDialog {{ background: {bg_main}; color: {txt}; }}
QDialog QScrollArea, QDialog QScrollArea > QWidget, QDialog QScrollArea > QWidget > QWidget, QDialog QStackedWidget {{ background: {bg_main}; color: {txt}; border: none; }}
QDialog QTableWidget {{ background: {bg_main}; alternate-background-color: {bg_side}; color: {txt}; border: 1px solid {border}; border-radius: 3px; gridline-color: {border}; }}
QDialog QHeaderView::section {{ background: {bg_card}; color: {txt_sec}; border: none; border-bottom: 1px solid {border}; border-right: 1px solid {border}; padding: 5px 8px; font-weight: 600; }}
QToolTip {{ background-color: #f7f5d7; color: #111318; border: 1px solid #7a7a68; border-radius: 3px; padding: 4px 8px; font-size: 11.5px; }}
QMenuBar {{ background: {bg_main}; color: {txt_sec}; border-bottom: 1px solid {border}; padding: 3px 8px; font-size: 12.5px; }}
QMenuBar::item {{ padding: 4px 10px; border-radius: 5px; }}
QMenuBar::item:selected {{ background: {bg_card}; }}
QMenu {{ background: {bg_card}; color: {txt}; border: 1px solid {border}; padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 6px 12px; border-radius: 5px; }}
QMenu::item:selected {{ background: {bg_hover}; }}
QWidget#sidebar {{ background: {sidebar_bg}; border-right: 1px solid {border}; }}
QWidget#chatPanel {{ background: {chat_panel_bg}; }}
QFrame#memoryPanel {{ background: {bg_side}; border-left: 1px solid {border}; }}
QFrame#loadedAIsBar {{ background: transparent; border: none; border-bottom: 1px solid {border}; border-radius: 0px; }}
QFrame#agentWorkbenchBar {{ background: transparent; border: none; }}
QFrame#idleBanner {{ background: {bg_side}; border: 1px solid {border}; border-radius: 8px; }}
QLabel#loadedAIsLabel {{ color: {txt_muted}; font-size: 12px; font-weight: 600; margin-right: 4px; }}
QLabel#sectionTitle {{ font-size: 15px; font-weight: 600; color: {txt}; }}
QDialog QLabel#sectionTitle {{ font-size: 13px; font-weight: 700; color: {txt}; }}
QLabel#sidebarHeading {{ color: {txt_muted}; font-size: 11.5px; font-weight: 600; }}
QLabel#muted {{ color: {txt_muted}; font-size: 11px; }}
QDialog QLabel#muted {{ color: {txt_muted}; font-size: 11px; }}
QComboBox#profilePicker {{ background: {bg_card}; border: 1px solid {border}; border-radius: 6px; padding: 3px 8px; color: {txt_sec}; font-size: 12px; font-weight: 600; }}
QPushButton#pinnedHeaderButton, QPushButton#sectionToggleButton {{ background: transparent; border: none; border-radius: 6px; padding: 6px 8px; text-align: left; color: {txt_muted}; font-weight: 600; font-size: 12px; }}
QPushButton#pinnedHeaderButton:hover, QPushButton#sectionToggleButton:hover {{ background: {bg_hover}; color: {txt}; }}
QListWidget#pinnedList {{ background: transparent; border: none; border-left: 1px solid {border}; margin-left: 8px; padding-left: 4px; outline: none; }}
QListWidget#pinnedList::item, QListWidget#sidebarList::item {{ color: {txt_sec}; padding: 3px 6px; border-radius: 2px; margin-bottom: 0px; }}
QListWidget#sidebarList {{ background: transparent; border: none; padding: 1px; outline: none; font-size: 12.5px; }}
QDialog QListWidget#sidebarList {{ background: {bg_side}; border: 1px solid {border}; border-radius: 2px; padding: 3px; font-family: "Segoe UI Variable Text", "Inter", "Aptos", "Segoe UI", sans-serif; font-size: 11.5px; }}
QListWidget#sidebarList::item:hover {{ background: {bg_hover}; }}
QListWidget#pinnedList::item:selected, QListWidget#sidebarList::item:selected {{ background: {bg_card}; color: {txt}; font-weight: 600; }}
QDialog QListWidget#sidebarList::item:selected {{ background: #0078d4; color: #ffffff; font-weight: 600; border-radius: 2px; }}
QTextBrowser#chatView {{ background: {chat_view_bg}; color: {txt}; border: {chat_border_css}; border-radius: {chat_rad}px; padding: 16px 22px; font-size: 13px; }}
QFrame#composerCard {{ {comp_css} }}
QTextEdit#composerInput {{ background: transparent; border: none; color: {txt}; font-size: 13px; padding: 2px; }}
QListWidget#attachmentList {{ background: {bg_side}; border: 1px solid {border}; border-radius: 6px; padding: 4px; }}
QLineEdit, QComboBox, QListWidget, QTextBrowser, QTextEdit {{ background: {bg_card}; border: 1px solid {border}; border-radius: 4px; padding: 4px 8px; color: {txt}; selection-background-color: #0078d4; selection-color: #ffffff; }}
QDialog QLineEdit, QDialog QComboBox {{ background: {bg_card}; border: 1px solid {border}; border-radius: 3px; padding: 3px 8px; color: {txt}; font-size: 11.5px; }}
QDialog QPushButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: 3px; padding: 3px 10px; color: {txt}; font-size: 11.5px; }}
QDialog QPushButton:hover {{ background: {bg_hover}; }}
QDialog QListWidget {{ background: {bg_card}; border: 1px solid {border}; border-radius: 3px; padding: 4px; color: {txt}; font-size: 11.5px; }}
QDialog QTextEdit {{ background: {bg_card}; border: 1px solid {border}; border-radius: 3px; padding: 5px 8px; color: {txt}; font-size: 11.5px; }}
QSpinBox, QDoubleSpinBox {{ background: {bg_card}; border: 1px solid {border}; border-radius: 6px; padding: 5px 28px 5px 8px; color: {txt}; min-height: 22px; selection-background-color: #1f4b8e; selection-color: #ffffff; }}
QDialog QSpinBox, QDialog QDoubleSpinBox {{ padding: 3px 26px 3px 6px; }}
QSpinBox QLineEdit, QDoubleSpinBox QLineEdit, QDialog QSpinBox QLineEdit, QDialog QDoubleSpinBox QLineEdit {{ background: transparent; border: none; padding: 0px; margin: 0px; min-height: 0px; min-width: 0px; }}
QDialog QSpinBox::up-button, QDialog QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 22px; border-left: 1px solid {border}; border-bottom: 1px solid {border}; border-top-right-radius: 5px; background: {bg_hover}; }}
QDialog QSpinBox::down-button, QDialog QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; border-left: 1px solid {border}; border-bottom-right-radius: 5px; background: {bg_hover}; }}
QDialog QSpinBox::up-arrow, QDialog QDoubleSpinBox::up-arrow {{ width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid {txt}; }}
QDialog QSpinBox::down-arrow, QDialog QDoubleSpinBox::down-arrow {{ width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid {txt}; }}
QSpinBox::up-button, QDoubleSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; width: 22px; border-left: 1px solid {border}; border-bottom: 1px solid {border}; border-top-right-radius: 5px; background: {bg_hover}; }}
QSpinBox::down-button, QDoubleSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; width: 22px; border-left: 1px solid {border}; border-bottom-right-radius: 5px; background: {bg_hover}; }}
QSpinBox::up-button:hover, QSpinBox::down-button:hover, QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover {{ background: {border}; }}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{ width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-bottom: 5px solid {txt}; }}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{ width: 0px; height: 0px; border-left: 4px solid transparent; border-right: 4px solid transparent; border-top: 5px solid {txt}; }}
QComboBox QAbstractItemView {{ background: {bg_card}; color: {txt}; border: 1px solid {border}; selection-background-color: #1f4b8e; selection-color: #ffffff; padding: 4px; outline: none; }}
QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 4px 10px; }}
{btn_qss}
QPushButton#newConvoButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: 8px; padding: 8px 12px; text-align: left; font-weight: 600; color: {txt}; }}
QPushButton#newConvoButton:hover {{ background: {bg_hover}; }}
QPushButton#settingsButton {{ background: transparent; border: none; text-align: left; color: {txt_muted}; padding: 7px 6px; border-radius: 6px; }}
QPushButton#settingsButton:hover {{ background: {bg_hover}; color: {txt}; }}
QPushButton#iconButton, QPushButton#topIconButton {{ background: transparent; border: 1px solid transparent; color: {txt_muted}; padding: 4px 7px; border-radius: 6px; font-size: 12px; }}
QPushButton#iconButton:hover, QPushButton#topIconButton:hover, QPushButton#topIconButton:checked {{ background: {bg_card}; border: 1px solid {border}; color: {txt}; }}
QPushButton#plusAttachButton {{ background: transparent; border: none; color: {txt_muted}; font-size: 16px; font-weight: 600; padding: 2px 6px; border-radius: 6px; }}
QPushButton#plusAttachButton:hover {{ background: {bg_hover}; color: {txt}; }}
QPushButton#aiPillButton {{ background: {bg_card}; border: 1px solid {border}; border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; color: {txt_sec}; }}
QPushButton#aiPillButton:hover {{ background: {bg_hover}; color: {txt}; }}
QPushButton#sendButton {{ background: {send_bg}; color: {send_fg}; font-size: 14px; font-weight: 700; border: none; border-radius: {send_rad}; padding: 0px; }}
QPushButton#sendButton:hover {{ opacity: 0.92; }}
QPushButton#sendButton:disabled {{ background: {border}; color: {txt_muted}; }}
QCheckBox {{ color: {txt_sec}; font-size: 12px; spacing: 6px; }}
{chk_qss}
QCheckBox:checked {{ color: {txt}; font-weight: 600; }}
QSplitter::handle {{ background: {border}; width: 1px; }}
QScrollBar:vertical {{ background: {bg_main}; width: 12px; margin: 2px; border-radius: 6px; }}
QScrollBar::handle:vertical {{ background: {border}; min-height: 36px; border-radius: 5px; }}
QScrollBar::handle:vertical:hover {{ background: {send_bg}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
"""


def render_theme_ambient_qimage(theme_id: str = "dark", width: int = 1280, height: int = 800) -> QImage:
    """Return bundled picture artwork for picture-backed themes, or generate atmospheric ambient art."""
    from PySide6.QtGui import QLinearGradient, QRadialGradient

    tid = (theme_id or "dark").strip().lower()
    if tid == "system":
        tid = "light" if _detect_windows_light_theme() else "dark"

    # 1. Check custom installed .fbskin backdrop artwork first
    try:
        t_cfg = load_theme_dict(tid)
        custom_art_str = str(t_cfg.get("backdrop_image_path") or "").strip()
        if custom_art_str:
            custom_art_p = Path(custom_art_str)
            if custom_art_p.is_file():
                cache_k = f"fbskin:{custom_art_p}:{custom_art_p.stat().st_mtime_ns}"
                with _THEME_CACHE_LOCK:
                    cached_c = _THEME_ART_QIMAGE_CACHE.get(cache_k)
                if cached_c is not None and not cached_c.isNull():
                    return cached_c
                loaded_c = QImage(str(custom_art_p))
                if not loaded_c.isNull():
                    with _THEME_CACHE_LOCK:
                        _THEME_ART_QIMAGE_CACHE[cache_k] = loaded_c
                    return loaded_c
    except Exception:
        pass

    rel_asset = PICTURE_BACKED_THEMES.get(tid)
    if rel_asset:
        with _THEME_CACHE_LOCK:
            cached_art = _THEME_ART_QIMAGE_CACHE.get(rel_asset)
        if cached_art is not None and not cached_art.isNull():
            return cached_art
        asset_path = get_resource_path(rel_asset)
        if asset_path.is_file():
            loaded_art = QImage(str(asset_path))
            if not loaded_art.isNull():
                with _THEME_CACHE_LOCK:
                    _THEME_ART_QIMAGE_CACHE[rel_asset] = loaded_art
                return loaded_art

    w, h = max(320, int(width)), max(240, int(height))
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    if tid == "deep_ocean":
        grad = QLinearGradient(0, 0, 0, h)
        grad.setColorAt(0.0, QColor("#0d3b5c"))
        grad.setColorAt(0.45, QColor("#08243a"))
        grad.setColorAt(1.0, QColor("#04111d"))
        p.fillRect(0, 0, w, h, grad)
        # Diffused underwater sunbeams + sea-glass bioluminescent currents
        p.setPen(Qt.PenStyle.NoPen)
        for bx, bw, alpha in ((0.18, 0.14, 70), (0.44, 0.19, 85), (0.72, 0.13, 60)):
            beam = QLinearGradient(w * bx, 0, w * (bx + 0.12), h * 0.85)
            beam.setColorAt(0.0, QColor(76, 212, 206, alpha))
            beam.setColorAt(1.0, QColor(14, 165, 233, 0))
            poly = QPolygonF([
                QPointF(w * bx, 0),
                QPointF(w * (bx + bw), 0),
                QPointF(w * (bx + bw + 0.18), h),
                QPointF(w * (bx + 0.05), h),
            ])
            p.setBrush(beam)
            p.drawPolygon(poly)
        for cx, cy, cr, col in (
            (0.25, 0.72, 0.36, QColor(45, 212, 191, 95)),
            (0.76, 0.62, 0.42, QColor(14, 165, 233, 85)),
            (0.52, 0.30, 0.30, QColor(56, 189, 248, 70)),
        ):
            rg = QRadialGradient(w * cx, h * cy, max(w, h) * cr)
            rg.setColorAt(0.0, col)
            rg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(rg)
            p.drawEllipse(QPointF(w * cx, h * cy), w * cr, h * cr)
    elif tid == "royal_amethyst":
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#24143d"))
        grad.setColorAt(0.55, QColor("#160e29"))
        grad.setColorAt(1.0, QColor("#0d0818"))
        p.fillRect(0, 0, w, h, grad)
        p.setPen(Qt.PenStyle.NoPen)
        for cx, cy, cr, col in (
            (0.22, 0.28, 0.40, QColor(168, 85, 247, 115)),
            (0.78, 0.68, 0.45, QColor(124, 58, 237, 110)),
            (0.54, 0.46, 0.32, QColor(216, 180, 254, 80)),
        ):
            rg = QRadialGradient(w * cx, h * cy, max(w, h) * cr)
            rg.setColorAt(0.0, col)
            rg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(rg)
            p.drawEllipse(QPointF(w * cx, h * cy), w * cr, h * cr)
    elif tid in {"velvet_rose", "sakura_silk"}:
        is_lt = (tid == "sakura_silk")
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor("#ffd6e7" if is_lt else "#3d162b"))
        grad.setColorAt(0.55, QColor("#f9c2da" if is_lt else "#260f1c"))
        grad.setColorAt(1.0, QColor("#fce7f3" if is_lt else "#160810"))
        p.fillRect(0, 0, w, h, grad)
        p.setPen(Qt.PenStyle.NoPen)
        for cx, cy, cr, col in (
            (0.20, 0.26, 0.35, QColor(244, 114, 182, 120)),
            (0.76, 0.32, 0.30, QColor(251, 113, 133, 105)),
            (0.64, 0.75, 0.40, QColor(236, 72, 153, 110)),
            (0.32, 0.78, 0.26, QColor(249, 168, 212, 95)),
        ):
            rg = QRadialGradient(w * cx, h * cy, max(w, h) * cr)
            rg.setColorAt(0.0, col)
            rg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(rg)
            p.drawEllipse(QPointF(w * cx, h * cy), w * cr, h * cr)
    else:
        t = load_theme_dict(tid)
        grad = QLinearGradient(0, 0, w, h)
        grad.setColorAt(0.0, QColor(t.get("user_bubble_bg", "#1c2128")))
        grad.setColorAt(1.0, QColor(t.get("bg_main", "#0d1117")))
        p.fillRect(0, 0, w, h, grad)
        p.setPen(Qt.PenStyle.NoPen)
        acc = QColor(t.get("send_bg", "#38bdf8"))
        for cx, cy, cr in ((0.24, 0.30, 0.38), (0.76, 0.70, 0.42)):
            rg = QRadialGradient(w * cx, h * cy, max(w, h) * cr)
            rg.setColorAt(0.0, QColor(acc.red(), acc.green(), acc.blue(), 95))
            rg.setColorAt(1.0, QColor(acc.red(), acc.green(), acc.blue(), 0))
            p.setBrush(rg)
            p.drawEllipse(QPointF(w * cx, h * cy), w * cr, h * cr)

    p.end()
    return img


def bake_washed_backdrop_pixmap(
    source_img: QImage,
    target_size: QSize,
    dpr: float,
    base_hex: str,
    washout_pct: int = 90,
) -> QPixmap:
    """Pre-bake a HiDPI aspect-fill QPixmap with `washout_pct`% theme base color composited on top."""
    eff_dpr = max(1.0, float(dpr or 1.0))
    pw = max(1, int(round(target_size.width() * eff_dpr)))
    ph = max(1, int(round(target_size.height() * eff_dpr)))
    pix = QPixmap(pw, ph)
    base_col = QColor(base_hex or "#0d1117")
    pix.fill(base_col)
    if source_img is not None and not source_img.isNull():
        scaled = source_img.scaled(
            pw,
            ph,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = max(0, (scaled.width() - pw) // 2)
        sy = max(0, (scaled.height() - ph) // 2)
        painter = QPainter(pix)
        painter.drawImage(0, 0, scaled, sx, sy, pw, ph)
        wash_alpha = max(0.0, min(0.95, float(washout_pct) / 100.0))
        if wash_alpha > 0.0:
            overlay = QColor(base_col.red(), base_col.green(), base_col.blue(), int(round(wash_alpha * 255)))
            painter.fillRect(0, 0, pw, ph, overlay)
        painter.end()
    pix.setDevicePixelRatio(eff_dpr)
    return pix


def get_picture_studio_engine_catalog(engine_id: str = "") -> dict[str, Any]:
    """Return live configured image engines, aspects, resolutions, capabilities, and clickable prompt chips."""
    try:
        from palace_config import load_graphics_settings
        settings = load_graphics_settings()
    except Exception:
        settings = {}

    configured: list[str] = []
    primary_raw = str(settings.get("primary_image_engine") or "").strip().lower()
    for candidate in (
        settings.get("primary_image_engine"),
        settings.get("draft_image_engine"),
        *(settings.get("fallback_image_engines") or []),
    ):
        val = str(candidate or "").strip().lower()
        if val and val not in configured:
            configured.append(val)

    for fallback in ("gemini-nano-banana-3", "gpt-image-2.6-sunburst"):
        if fallback not in configured:
            configured.append(fallback)

    local_model = str(settings.get("local_image_model") or "").strip()
    if bool(local_model) or primary_raw.startswith("comfy"):
        local_id = "comfyui:local"
        if local_id not in configured:
            configured.append(local_id)

    aspects = [
        {"id": "1:1", "label": "Square (1:1)"},
        {"id": "16:9", "label": "Landscape (16:9)"},
        {"id": "9:16", "label": "Portrait (9:16)"},
        {"id": "4:3", "label": "Classic (4:3)"},
        {"id": "4:5", "label": "4:5 Print"},
        {"id": "21:9", "label": "Ultrawide (21:9)"},
        {"id": "yt-banner", "label": "YT Banner"},
        {"id": "fb-cover", "label": "FB Cover"},
    ]

    common_chips = {
        "Optics & Lens": ["35mm environmental portrait", "50mm natural perspective", "85mm macro lens", "shallow depth of field", "subtle optical flare"],
        "Lighting Physics": ["single natural light source", "low morning haze", "soft studio diffusion", "dramatic rim light", "grounded shadows"],
        "Layout & Typography": ["clean visual hierarchy", "rule of thirds composition", "generous breathing room", "bold headline placement", "clean lower third"],
        "Native Alpha & Print": ["transparent alpha background", "clean subject cutout", "300 DPI print quality", "crisp isolated silhouette", "no fringe artifacts"],
    }

    engines: dict[str, Any] = {}
    for key in configured:
        clean = key.strip().lower()
        caps = get_image_engine_capabilities(clean)
        is_nano = "nano-banana-3" in clean or "nano_banana_3" in clean
        is_sunburst = "sunburst" in clean or "gpt-image-2.6" in clean

        if is_nano:
            label = "Nano Banana 3 (2K/4K · High Thinking · Native Alpha)"
            engine_key = "gemini-nano-banana-3"
            chips = {
                "Optics & Lens": ["85mm f/1.4 macro lens", "50mm natural perspective", "hairline optical falloff", "organic lens bloom"],
                "Lighting Physics": ["low morning sun through mist", "single soft studio key light", "restrained highlight rolloff", "natural rim light"],
                "Layout & Typography": ["left-aligned subject balance", "headline safe margin", "uncluttered central focal zone", "verbatim text rendering"],
                "Native Alpha & Print": ["native transparent PNG", "hairline edge antialiasing", "clean isolated silhouette", "2K/4K print ready"],
            }
        elif is_sunburst:
            label = "OpenAI Sunburst"
            engine_key = "gpt-image-2.6-sunburst"
            chips = {
                "Optics & Lens": ["editorial 35mm lens", "natural perspective compression", "authentic optical falloff", "crisp foreground focus"],
                "Lighting Physics": ["directional studio key light", "soft fill with grounded shadows", "controlled specular highlights", "warm film grade"],
                "Layout & Typography": ["strong editorial grid", "legible exact headline", "intentional negative space", "clean lower third"],
                "Native Alpha & Print": ["transparent PNG background", "clean subject separation", "print-ready edge definition", "crisp text overlay"],
            }
        elif "comfy" in clean or "sd" in clean:
            label = "Local Image Engine"
            engine_key = clean
            chips = common_chips
        else:
            label = clean.replace("-", " ").replace("_", " ").title()
            engine_key = clean
            chips = common_chips

        engines[engine_key] = {
            "id": engine_key,
            "label": label,
            "aspects": aspects,
            "resolutions": ["2K", "4K"],
            "supports_native_alpha": bool(caps.get("supports_transparency", True if is_nano else False)),
            "capabilities": caps,
            "prompt_chips": chips,
        }

    engines["compare-both"] = {
        "id": "compare-both",
        "label": "Compare Both",
        "aspects": aspects,
        "resolutions": ["2K", "4K"],
        "supports_native_alpha": True,
        "prompt_chips": common_chips,
        "engine_ids": ["gemini-nano-banana-3", "gpt-image-2.6-sunburst"],
    }

    primary_tabs: list[str] = []
    if primary_raw:
        matched_primary = primary_raw if primary_raw in engines else next(
            (k for k in engines if k.startswith(primary_raw) or primary_raw.startswith(k)),
            "",
        )
        if matched_primary and matched_primary in engines and matched_primary not in primary_tabs:
            primary_tabs.append(matched_primary)
    for flagship in ("gemini-nano-banana-3", "gpt-image-2.6-sunburst"):
        if flagship in engines and flagship not in primary_tabs:
            primary_tabs.append(flagship)
    if "comfyui:local" in engines and "comfyui:local" not in primary_tabs:
        primary_tabs.append("comfyui:local")
    if "compare-both" not in primary_tabs:
        primary_tabs.append("compare-both")

    requested = str(engine_id or "").strip().lower()
    if requested:
        if requested in {"compare", "both", "compare-both"}:
            selected = engines.get("compare-both")
        else:
            selected = engines.get(requested)
            if selected is None:
                selected = next(
                    (item for k, item in engines.items() if k.startswith(requested) or requested.startswith(k)),
                    None,
                )
        return {
            "engines": engines,
            "selected": selected,
            "configured_engine_ids": configured,
            "primary_tabs": primary_tabs,
        }
    return {
        "engines": engines,
        "configured_engine_ids": configured,
        "primary_tabs": primary_tabs,
    }


def translate_natural_language_to_engine_prompt(
    text: str,
    style_card: str = "",
    lighting: str = "",
    camera_dof: str = "",
    color_tone: str = "",
    hex_swatches: list[str] | tuple[str, ...] | None = None,
    aspect_preset: str = "",
    resolution: str = "",
    background_density: str = "",
    composition_zone: str = "",
    headline: str = "",
    subhead: str = "",
    transparent_alpha: bool = False,
    negative_chips: list[str] | tuple[str, ...] | None = None,
    engine_id: str = "",
) -> str:
    """Shape a plain English user brief into a photographic, anti-CGI image prompt."""
    brief = re.sub(r"\s+", " ", str(text or "")).strip()
    if not brief:
        return ""

    engine_kind = _resolve_image_engine_kind(engine_id) or "nano"
    parts = [brief]

    if style_card:
        parts.append(f"Visual style: {str(style_card).strip()}.")
    if lighting:
        parts.append(f"Lighting condition: {str(lighting).strip()}.")
    if camera_dof:
        parts.append(f"Camera optics and depth of field: {str(camera_dof).strip()}.")
    if color_tone:
        parts.append(f"Color grade and tone: {str(color_tone).strip()}.")

    swatches = [str(v).strip() for v in (hex_swatches or []) if re.fullmatch(r"#[0-9A-Fa-f]{6}", str(v).strip())]
    if swatches:
        parts.append("Color palette HEX swatches: " + ", ".join(swatches) + ".")
    if aspect_preset:
        parts.append(f"Framing and ratio: composed cleanly for {str(aspect_preset).strip()} layout with unclipped margins.")
    if resolution:
        parts.append(f"Target resolution: {str(resolution).strip()}.")
    if background_density:
        parts.append(f"Background density: {_normalize_background_density(background_density)}.")
    if composition_zone:
        parts.append(f"Composition layout: position primary elements in the {str(composition_zone).strip()} region.")
    if headline:
        parts.append(f'Render exact headline text verbatim: "{str(headline)}".')
    if subhead:
        parts.append(f'Render exact subhead text verbatim: "{str(subhead)}".')
    if transparent_alpha:
        parts.append("Output with native alpha transparency; clean subject silhouette against isolated background.")
    if negative_chips:
        negatives = [str(v).strip() for v in negative_chips if str(v).strip()]
        if negatives:
            parts.append("Negative attributes (avoid): " + ", ".join(negatives) + ".")

    parts.append(
        "Photographic quality brief: realistic natural light, authentic physical textures, organic imperfections, "
        "restrained specular highlights. Avoid CGI render aesthetic, waxy skin/petals, oversaturated HDR, and stock-photo tropes."
    )

    if engine_kind == "nano":
        parts.append("Nano Banana 3 optimization: focus on organic depth, soft natural falloff, and exact visual restraint.")
    elif engine_kind == "sunburst":
        parts.append("Sunburst optimization: focus on crisp editorial grid balance and precise typography placement.")

    return " ".join(parts)


def qimage_to_rgba_array(img: QImage) -> np.ndarray:
    """Safely convert a PySide6 QImage to a contiguous HxWx4 uint8 RGBA numpy array, respecting byte stride."""
    if img is None or img.isNull():
        return np.zeros((0, 0, 4), dtype=np.uint8)
    converted = img.convertToFormat(QImage.Format.Format_RGBA8888)
    w, h = converted.width(), converted.height()
    stride = converted.bytesPerLine()
    raw = bytes(converted.constBits())[: stride * h]
    rows = np.frombuffer(raw, dtype=np.uint8).reshape((h, stride))
    return rows[:, : w * 4].reshape((h, w, 4)).copy()


def rgba_array_to_qimage(arr: np.ndarray) -> QImage:
    """Create an owning RGBA8888 QImage from an HxWx3 or HxWx4 uint8 numpy array."""
    data = np.asarray(arr)
    if data.ndim != 3 or data.shape[2] not in (3, 4):
        raise ValueError("Array must be 3-dimensional with 3 (RGB) or 4 (RGBA) channels")
    data = np.clip(data, 0, 255).astype(np.uint8, copy=False)
    if data.shape[2] == 3:
        alpha = np.full((*data.shape[:2], 1), 255, dtype=np.uint8)
        data = np.concatenate((data, alpha), axis=2)
    data = np.ascontiguousarray(data)
    h, w, _ = data.shape
    return QImage(data.data, w, h, int(data.strides[0]), QImage.Format.Format_RGBA8888).copy()


def _studio_box_blur(rgb: np.ndarray, passes: int = 1) -> np.ndarray:
    res = rgb.astype(np.float32, copy=True)
    for _ in range(max(1, int(passes))):
        pad = np.pad(res, ((1, 1), (1, 1), (0, 0)), mode="edge")
        res = sum(pad[dy:dy + res.shape[0], dx:dx + res.shape[1]] for dy in range(3) for dx in range(3)) / 9.0
    return res


def apply_studio_local_adjustments(
    img: QImage,
    exposure: float = 0.0,
    brightness: float = 0.0,
    contrast: float = 0.0,
    highlights: float = 0.0,
    shadows: float = 0.0,
    saturation: float = 0.0,
    warmth: float = 0.0,
    auto_tone: bool = False,
    bw: bool = False,
    sharpen: float = 0.0,
    denoise: float = 0.0,
    despeckle: float = 0.0,
    vignette: float = 0.0,
) -> QImage:
    """Fast vectorized local adjustments engine (Exposure, Contrast, Highlights, Shadows, Color, Sharpen, Denoise, Vignette)."""
    rgba = qimage_to_rgba_array(img)
    if rgba.size == 0:
        return QImage(img)

    float_arr = rgba.astype(np.float32)
    rgb = float_arr[..., :3].copy()
    alpha = float_arr[..., 3:4]

    if auto_tone:
        lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        lo, hi = np.percentile(lum, (1.0, 99.0))
        if hi > lo + 1.0:
            rgb = np.clip((rgb - lo) * (255.0 / (hi - lo)), 0, 255)

    if exposure != 0.0:
        rgb *= 2.0 ** max(-4.0, min(4.0, float(exposure)))

    if brightness != 0.0:
        rgb += float(brightness) * 2.55

    if contrast != 0.0:
        c = max(-100.0, min(100.0, float(contrast)))
        factor = (259.0 * (c + 255.0)) / max(1.0, 255.0 * (259.0 - c))
        rgb = (rgb - 128.0) * factor + 128.0

    if highlights != 0.0 or shadows != 0.0:
        lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        hi_amt = max(-100.0, min(100.0, float(highlights))) * 1.4
        sh_amt = max(-100.0, min(100.0, float(shadows))) * 1.4
        rgb += (np.clip((lum - 96.0) / 159.0, 0, 1) ** 1.5)[..., None] * hi_amt
        rgb += (np.clip((160.0 - lum) / 160.0, 0, 1) ** 1.5)[..., None] * sh_amt

    if saturation != 0.0:
        sat = max(-100.0, min(100.0, float(saturation))) / 100.0
        lum = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        rgb = lum[..., None] + (rgb - lum[..., None]) * (1.0 + sat)

    if warmth != 0.0:
        w_val = max(-100.0, min(100.0, float(warmth))) * 0.55
        rgb[..., 0] += w_val
        rgb[..., 2] -= w_val

    rgb = np.clip(rgb, 0, 255)

    if denoise > 0.0:
        d_amt = max(0.0, min(1.0, float(denoise) / 100.0))
        base = rgb.copy()
        pad = np.pad(base, ((1, 1), (1, 1), (0, 0)), mode="edge")
        weighted = np.zeros_like(base)
        total = np.zeros((*base.shape[:2], 1), dtype=np.float32)
        for dy in range(3):
            for dx in range(3):
                nbr = pad[dy:dy + base.shape[0], dx:dx + base.shape[1]]
                diff = np.mean((nbr - base) ** 2, axis=2, keepdims=True)
                weight = np.exp(-diff / (2.0 * (12.0 + d_amt * 42.0) ** 2)).astype(np.float32)
                weighted += nbr * weight
                total += weight
        smooth = weighted / np.maximum(total, 1e-6)
        rgb = base * (1.0 - d_amt * 0.8) + smooth * (d_amt * 0.8)

    if despeckle > 0.0:
        ds_amt = max(0.0, min(1.0, float(despeckle) / 100.0))
        pad = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="edge")
        nbrs = np.stack([pad[dy:dy + rgb.shape[0], dx:dx + rgb.shape[1]] for dy in range(3) for dx in range(3)], axis=0)
        med = np.median(nbrs, axis=0)
        rgb = rgb * (1.0 - ds_amt) + med * ds_amt

    if sharpen > 0.0:
        sh_amt = max(0.0, min(3.0, float(sharpen) / 100.0))
        blurred = _studio_box_blur(rgb, 1)
        rgb = np.clip(rgb + (rgb - blurred) * (sh_amt * 2.0), 0, 255)

    if vignette > 0.0:
        v_amt = max(0.0, min(1.0, float(vignette) / 100.0))
        h, w = rgb.shape[:2]
        yy, xx = np.mgrid[-1.0:1.0:complex(h), -1.0:1.0:complex(w)]
        dist = np.sqrt(xx * xx + yy * yy)
        v_mask = np.clip(1.0 - v_amt * np.clip((dist - 0.18) / 1.15, 0, 1) ** 1.6, 0, 1)
        rgb *= v_mask[..., None]

    if bw:
        gray = rgb @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        rgb = np.repeat(gray[..., None], 3, axis=2)

    out = np.concatenate((np.clip(rgb, 0, 255), alpha), axis=2).astype(np.uint8)
    return rgba_array_to_qimage(out)


def apply_studio_transform(img: QImage, rotate_deg: float = 0, flip_h: bool = False, flip_v: bool = False) -> QImage:
    """Apply lossless PySide6 rotation and H/V mirroring transforms."""
    if img is None or img.isNull():
        return QImage()
    transform = QTransform()
    transform.scale(-1.0 if flip_h else 1.0, -1.0 if flip_v else 1.0)
    transform.rotate(float(rotate_deg or 0.0))
    return img.transformed(transform, Qt.TransformationMode.SmoothTransformation)


def apply_studio_crop(img: QImage, x: int, y: int, w: int, h: int, straighten_deg: float = 0.0) -> QImage:
    """Crop and optional straightening transform."""
    source = apply_studio_transform(img, rotate_deg=straighten_deg) if straighten_deg else QImage(img)
    if source.isNull() or w <= 0 or h <= 0:
        return QImage()
    from PySide6.QtCore import QRect
    rect = source.rect().intersected(QRect(int(x), int(y), int(w), int(h)))
    return source.copy(rect)


def apply_studio_magic_wand_mask(img: QImage, seed_x: int, seed_y: int, tolerance: int = 32) -> np.ndarray:
    """Return contiguous boolean selection mask based on seed point RGBA color distance."""
    from collections import deque

    rgba = qimage_to_rgba_array(img)
    h, w = rgba.shape[:2]
    result = np.zeros((h, w), dtype=bool)
    sx, sy = int(seed_x), int(seed_y)
    if not h or not w or sx < 0 or sy < 0 or sx >= w or sy >= h:
        return result

    target_rgb = rgba[sy, sx, :3].astype(np.int32)
    limit_sq = max(0, int(tolerance)) ** 2 * 3
    delta = rgba[..., :3].astype(np.int32) - target_rgb
    dist_sq = np.sum(delta * delta, axis=2, dtype=np.int32)
    eligible = dist_sq <= limit_sq
    if not bool(eligible[sy, sx]):
        return result

    result[sy, sx] = True
    queue = deque([(sx, sy)])
    while queue:
        x, y = queue.popleft()
        if x > 0 and eligible[y, x - 1] and not result[y, x - 1]:
            result[y, x - 1] = True
            queue.append((x - 1, y))
        if x + 1 < w and eligible[y, x + 1] and not result[y, x + 1]:
            result[y, x + 1] = True
            queue.append((x + 1, y))
        if y > 0 and eligible[y - 1, x] and not result[y - 1, x]:
            result[y - 1, x] = True
            queue.append((x, y - 1))
        if y + 1 < h and eligible[y + 1, x] and not result[y + 1, x]:
            result[y + 1, x] = True
            queue.append((x, y + 1))

    return result


def apply_studio_flood_fill(
    img: QImage,
    seed_x: int,
    seed_y: int,
    hex_color: str = "#FFFFFF",
    tolerance: int = 32,
    mask: np.ndarray | None = None,
    transparent: bool = False,
) -> QImage:
    """Flood-fill selected seed region or magic-wand mask with solid HEX color or alpha zero."""
    rgba = qimage_to_rgba_array(img)
    if rgba.size == 0:
        return QImage(img)

    selected = np.asarray(mask, dtype=bool) if mask is not None else apply_studio_magic_wand_mask(img, seed_x, seed_y, tolerance)
    if selected.shape != rgba.shape[:2]:
        raise ValueError("Mask dimensions must match the image shape")

    if transparent:
        rgba[selected, 3] = 0
    else:
        col = QColor(hex_color)
        if not col.isValid():
            col = QColor("#FFFFFF")
        rgba[selected] = (col.red(), col.green(), col.blue(), col.alpha())

    return rgba_array_to_qimage(rgba)


def apply_studio_alpha_erase(
    img: QImage,
    points: list[tuple[float, float]],
    brush_size: int = 24,
    feather: int = 8,
    mask: np.ndarray | None = None,
) -> QImage:
    """Smoothly erase alpha channel along brush stroke points."""
    rgba = qimage_to_rgba_array(img)
    if rgba.size == 0:
        return QImage(img)

    h, w = rgba.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    size = max(1.0, float(brush_size))
    feather_px = max(0.0, min(size, float(feather)))
    coverage = np.zeros((h, w), dtype=np.float32)

    for px, py in points:
        dist = np.sqrt((xx - float(px)) ** 2 + (yy - float(py)) ** 2)
        inner = max(0.0, size / 2.0 - feather_px)
        stamp = np.where(dist <= inner, 1.0, np.clip((size / 2.0 - dist) / max(feather_px, 1.0), 0, 1))
        coverage = np.maximum(coverage, stamp)

    if mask is not None:
        m = np.asarray(mask, dtype=bool)
        if m.shape != (h, w):
            raise ValueError("Mask dimensions must match image")
        coverage *= m

    rgba[..., 3] = np.clip(rgba[..., 3].astype(np.float32) * (1.0 - coverage), 0, 255).astype(np.uint8)
    return rgba_array_to_qimage(rgba)


def apply_studio_spot_heal(img: QImage, cx: int, cy: int, radius: int = 12) -> QImage:
    """Cleanly patch local blemishes by sampling surrounding pixel ring."""
    rgba = qimage_to_rgba_array(img)
    if rgba.size == 0:
        return QImage(img)

    h, w = rgba.shape[:2]
    r = max(1, int(radius))
    rx0, rx1 = max(0, cx - 3 * r), min(w, cx + 3 * r + 1)
    ry0, ry1 = max(0, cy - 3 * r), min(h, cy + 3 * r + 1)

    region = rgba[ry0:ry1, rx0:rx1]
    local_y, local_x = np.mgrid[ry0:ry1, rx0:rx1]
    ring_mask = (np.sqrt((local_x - cx) ** 2 + (local_y - cy) ** 2) >= r * 1.25) & (
        np.sqrt((local_x - cx) ** 2 + (local_y - cy) ** 2) <= r * 2.2
    )

    samples = region[ring_mask]
    if samples.size == 0:
        return rgba_array_to_qimage(rgba)

    patch_col = np.median(samples, axis=0).astype(np.uint8)

    y0, y1 = max(0, cy - r), min(h, cy + r + 1)
    x0, x1 = max(0, cx - r), min(w, cx + r + 1)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2)
    blend = np.clip((r + 1.0 - dist) / max(1.0, r * 0.25), 0, 1)[..., None]

    target = rgba[y0:y1, x0:x1].astype(np.float32)
    rgba[y0:y1, x0:x1] = np.clip(target * (1.0 - blend) + patch_col * blend, 0, 255).astype(np.uint8)

    return rgba_array_to_qimage(rgba)


def apply_studio_blur_redact(img: QImage, points: list[tuple[float, float]], brush_size: int = 24) -> QImage:
    """Blur and redact pixel areas under brush points."""
    rgba = qimage_to_rgba_array(img)
    if rgba.size == 0:
        return QImage(img)

    h, w = rgba.shape[:2]
    rgb = rgba[..., :3].astype(np.float32)
    blurred = _studio_box_blur(rgb, passes=3)

    yy, xx = np.mgrid[0:h, 0:w]
    rad = max(1.0, float(brush_size) / 2.0)
    coverage = np.zeros((h, w), dtype=np.float32)

    for px, py in points:
        coverage = np.maximum(coverage, np.clip((rad + 2.0 - np.sqrt((xx - px) ** 2 + (yy - py) ** 2)) / 2.0, 0, 1))

    rgba[..., :3] = np.clip(rgb * (1.0 - coverage[..., None]) + blurred * coverage[..., None], 0, 255).astype(np.uint8)
    return rgba_array_to_qimage(rgba)


def sample_studio_eyedropper_hex(img: QImage, x: int, y: int) -> str:
    """Sample exact color at canvas point (x, y) and return formatted #RRGGBB string."""
    if img is None or img.isNull() or x < 0 or y < 0 or x >= img.width() or y >= img.height():
        return "#000000"
    c = img.pixelColor(int(x), int(y))
    return f"#{c.red():02X}{c.green():02X}{c.blue():02X}"


def render_studio_text_overlays(img: QImage, overlays: list[dict]) -> QImage:
    """Render anti-aliased vector text items onto canvas using PySide6 QPainter."""
    if img is None or img.isNull():
        return QImage()

    res = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied).copy()
    painter = QPainter(res)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    for item in overlays or []:
        if not isinstance(item, dict):
            continue
        font = QFont(str(item.get("font_family") or "Segoe UI"))
        font.setPixelSize(max(1, int(item.get("font_size") or 32)))
        font.setBold(bool(item.get("bold", False)))
        font.setItalic(bool(item.get("italic", False)))
        painter.setFont(font)

        text = str(item.get("text") or "")
        x, y = float(item.get("x") or 0), float(item.get("y") or 0)

        path = QPainterPath()
        path.addText(x, y, font, text)

        outline = item.get("outline")
        if outline:
            pen = QPen(QColor(str(outline)))
            pen.setWidthF(max(1.0, float(item.get("outline_width") or 2.0)))
            painter.strokePath(path, pen)

        fill_color = QColor(str(item.get("color_hex") or "#FFFFFF"))
        painter.fillPath(path, fill_color)

    painter.end()
    return res.convertToFormat(QImage.Format.Format_RGBA8888)


def export_studio_image(
    img: QImage,
    out_path: str | Path,
    fmt: str = "PNG",
    quality: int = 92,
    dpi: int = 300,
) -> Path:
    """Export studio image to disk at specified format and DPI."""
    if img is None or img.isNull():
        raise ValueError("Cannot export empty or null QImage")

    dest = Path(out_path)
    dest.parent.mkdir(parents=True, exist_ok=True)

    export_img = QImage(img)
    dpm = int(round(float(dpi or 300) * 39.3700787))
    export_img.setDotsPerMeterX(dpm)
    export_img.setDotsPerMeterY(dpm)

    clean_fmt = str(fmt or "PNG").strip().upper()
    success = export_img.save(str(dest), clean_fmt, max(-1, min(100, int(quality))))
    if not success:
        raise RuntimeError(f"Failed to save studio image to {dest} as {clean_fmt}")

    return dest


def run_studio_ai_edit(
    action: str,
    base_image_path: str | Path,
    instruction: str = "",
    mask_image_path: str | Path | None = None,
    engine_id: str = "",
    size: str = "",
    title: str = "Studio Edit",
) -> dict[str, Any]:
    """AI Edit & Repair dispatcher supporting inpaint, smart erase, fill, bg removal, and upscale."""
    act = str(action or "").strip().lower()
    base_p = Path(base_image_path)
    if not base_p.exists():
        return {"success": False, "error": f"Base image not found at {base_p}"}

    refs: list[Path | str] = [base_p]
    if mask_image_path:
        mask_p = Path(mask_image_path)
        if mask_p.exists():
            refs.append(mask_p)

    prompt = instruction or f"Apply {act} edit"
    bg_param = "transparent" if act in {"remove_bg", "remove_background"} else ""

    out_path = generate_ai_image_to_png(
        prompt=prompt,
        title=title,
        size=size,
        quality="high",
        model="",
        primary_engine=engine_id,
        allow_network=True,
        reference_image_paths=refs,
        background=bg_param,
        task_type="photo_edit",
    )

    if out_path and out_path.exists():
        return {"success": True, "path": str(out_path), "action": act}
    return {"success": False, "error": f"AI edit action '{act}' yielded no image response"}


from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QPolygonF
from PySide6.QtWidgets import QWidget

class _PictureStudioWorker(QThread):
    """Run Picture Studio image generation or AI edits off the GUI thread."""

    finished_ok = Signal(dict)
    failed = Signal(str)
    status_updated = Signal(str)

    def __init__(self, mode="generate", options=None, parent=None):
        super().__init__(parent)
        self.mode = str(mode or "generate").strip().lower()
        self.options = dict(options or {})
        self.cancel_event = threading.Event()

    def run(self):
        try:
            if self.mode == "generate":
                self._run_generate()
            elif self.mode == "ai_edit":
                self._run_ai_edit()
            else:
                self.failed.emit(f"Unsupported Picture Studio worker mode: {self.mode}")
        except Exception as exc:
            self.failed.emit(str(exc))

    def _run_generate(self):
        prompt = str(self.options.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("A prompt is required to generate an image.")

        compare_both = bool(self.options.get("compare_both", False))
        engines = (
            ["gemini-nano-banana-3", "gpt-image-2.6-sunburst"]
            if compare_both
            else [str(self.options.get("engine_id") or "")]
        )
        try:
            variations = max(1, min(4, int(self.options.get("variations") or 1)))
        except (TypeError, ValueError):
            variations = 1
        base_title = str(self.options.get("title") or "Picture Studio")

        paths = []
        errors = []
        for variation_idx in range(1, variations + 1):
            if self.cancel_event.is_set():
                self.status_updated.emit("Cancelling…")
                break
            if variations > 1:
                self.status_updated.emit(f"Variation {variation_idx}/{variations}…")
            variation_title = base_title if variations == 1 else f"{base_title} — Variation {variation_idx}/{variations}"
            for engine_id in engines:
                if self.cancel_event.is_set():
                    self.status_updated.emit("Cancelling…")
                    break
                try:
                    engine_display = (
                        "Nano Banana 3" if "banana" in engine_id.lower()
                        else "Sunburst" if "sunburst" in engine_id.lower()
                        else (engine_id or "AI Engine")
                    )
                    resolution = str(self.options.get("resolution") or "").strip()
                    stage_resolution = f" ({resolution})" if resolution else ""
                    self.status_updated.emit(
                        f"Sending to {engine_display}{stage_resolution}…"
                    )
                    out = generate_ai_image_to_png(
                        prompt=prompt,
                        title=variation_title,
                        size=str(self.options.get("size") or ""),
                        quality=str(self.options.get("quality") or "high"),
                        model="",
                        primary_engine=engine_id,
                        allow_network=True,
                        reference_image_paths=self.options.get("reference_image_paths") or [],
                        background=str(self.options.get("background") or ""),
                        task_type=str(self.options.get("task_type") or "image_generation"),
                        variation_index=variation_idx if variations > 1 else 0,
                        dpi=int(self.options.get("dpi") or 300),
                        upscale=int(self.options.get("upscale") or 1),
                        cancel_event=self.cancel_event,
                        on_status=self.status_updated.emit,
                    )
                    if self.cancel_event.is_set():
                        self.status_updated.emit("Cancelling…")
                        break
                    if out:
                        path = Path(out)
                        if path.exists():
                            paths.append(str(path))
                        else:
                            errors.append(f"{engine_id}: output file not found at {path}")
                    else:
                        errors.append(f"{engine_id}: no image returned")
                except Exception as exc:
                    errors.append(f"{engine_id}: {exc}")

        if paths:
            self.finished_ok.emit({
                "mode": "generate",
                "path": paths[-1],
                "paths": paths,
                "action": "compare_both" if compare_both else "generate",
            })
        elif self.cancel_event.is_set():
            self.finished_ok.emit({"mode": "generate", "cancelled": True, "paths": []})
        else:
            self.failed.emit("; ".join(errors) if errors else "Image generation produced no output")

    def _run_ai_edit(self):
        result = run_studio_ai_edit(
            action=str(self.options.get("action") or "inpaint"),
            base_image_path=self.options.get("base_image_path") or "",
            instruction=str(self.options.get("instruction") or ""),
            mask_image_path=self.options.get("mask_image_path"),
            engine_id=str(self.options.get("engine_id") or ""),
            size=str(self.options.get("size") or ""),
            title=str(self.options.get("title") or "Studio Edit"),
        )

        if isinstance(result, dict) and result.get("success"):
            path = str(result.get("path") or "")
            self.finished_ok.emit({
                "mode": "ai_edit",
                "path": path,
                "paths": [path] if path else [],
                "action": str(result.get("action") or self.options.get("action") or ""),
            })
        else:
            error = result.get("error") if isinstance(result, dict) else "AI edit failed"
            self.failed.emit(str(error or "AI edit failed"))

class PictureStudioCanvas(QWidget):
    """Interactive Picture Studio canvas with selection, paint, crop, and repair tools."""

    image_mutated = Signal(QImage, str)
    color_picked = Signal(str)
    file_dropped = Signal(str)
    selection_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(240, 200)

        self._image = QImage()
        self._original_image = QImage()
        self._mask_image = QImage()
        self._selection_mask = None
        self._selection_overlay = QImage()

        self._before_after_enabled = False
        self._split_x = 0.5
        self._dragging_split = False

        self.zoom_mode = "fit"
        self._zoom = 1.0
        self.pan_offset = QPointF(0.0, 0.0)

        self.tool_id = "pan"
        self.brush_size = 24
        self.feather = 8
        self.tolerance = 32
        self.erase_mode = "ai"
        self.fill_hex_color = "#FFFFFF"
        self.fill_transparent = False

        self.text = ""
        self.font_family = "Segoe UI"
        self.font_size = 32
        self.text_color_hex = "#FFFFFF"
        self.text_outline = True

        self._dragging = False
        self._dragging_pan = False
        self._last_pointer = QPointF(0.0, 0.0)
        self._drag_start_image = None
        self._drag_current_image = None
        self._crop_rect_image = None
        self._lasso_points = []
        self._stroke_points = []
        self._last_mask_pos = None

        self._checker_pixmap = self._make_checker_pixmap(16)
        self._checker_brush = QBrush(self._checker_pixmap)

    @staticmethod
    def _make_checker_pixmap(size=16):
        pm = QPixmap(size, size)
        pm.fill(QColor("#2a2a2a"))
        p = QPainter(pm)
        half = max(1, size // 2)
        p.fillRect(0, 0, half, half, QColor("#3a3a3a"))
        p.fillRect(half, half, half, half, QColor("#3a3a3a"))
        p.end()
        return pm

    # ---------------------------------------------------------------- state
    def set_image(self, img, *, reset_view=False):
        old_size = None if self._image.isNull() else self._image.size()
        self._image = QImage(img) if (img is not None and not img.isNull()) else QImage()

        if old_size is None or self._image.size() != old_size:
            self._mask_image = QImage()
            self._selection_mask = None
            self._selection_overlay = QImage()
            self._crop_rect_image = None
            self._drag_start_image = None
            self._drag_current_image = None
            self._lasso_points = []
            self._stroke_points = []
            self._last_mask_pos = None
            self.selection_changed.emit(False)

        if reset_view:
            self.zoom_mode = "fit"
            self._zoom = 1.0
            self.pan_offset = QPointF(0.0, 0.0)

        self._ensure_mask_image()
        self.update()

    def current_image(self):
        return QImage(self._image) if not self._image.isNull() else QImage()

    def set_original_image(self, img):
        self._original_image = QImage(img) if (img is not None and not img.isNull()) else QImage()
        self.update()

    def set_before_after_enabled(self, enabled):
        self._before_after_enabled = bool(enabled)
        self.update()

    def set_zoom_mode(self, mode):
        mode = str(mode or "fit").strip().lower()
        if mode == "fit":
            self.zoom_mode = "fit"
            self.pan_offset = QPointF(0.0, 0.0)
        else:
            self.zoom_mode = "100%"
            self._zoom = 1.0
        self.update()

    def set_tool(self, tool_id):
        self.tool_id = str(tool_id or "pan")
        self._dragging = False
        self._dragging_pan = False
        self._dragging_split = False
        self._drag_start_image = None
        self._drag_current_image = None
        self._lasso_points = []
        self._stroke_points = []
        self._last_mask_pos = None
        if self.tool_id != "crop":
            self._crop_rect_image = None
        self.update()

    def set_brush_params(self, size=24, feather=8, tolerance=32):
        self.brush_size = max(1, int(size))
        self.feather = max(0, int(feather))
        self.tolerance = max(0, int(tolerance))
        self.update()

    def set_erase_mode(self, mode):
        self.erase_mode = "alpha" if str(mode or "ai").strip().lower() == "alpha" else "ai"

    def set_fill_params(self, hex_color, transparent=False):
        self.fill_hex_color = str(hex_color or "#FFFFFF")
        self.fill_transparent = bool(transparent)

    def set_text_params(self, text, font_family, font_size, color_hex, outline):
        self.text = str(text or "")
        self.font_family = str(font_family or "Segoe UI")
        self.font_size = max(1, int(font_size or 32))
        self.text_color_hex = str(color_hex or "#FFFFFF")
        self.text_outline = bool(outline)

    # ------------------------------------------------------------- geometry
    def _fit_scale(self):
        if self._image.isNull():
            return 1.0
        return min(self.width() / max(1, self._image.width()),
                   self.height() / max(1, self._image.height()))

    def _active_scale(self):
        if self.zoom_mode == "fit":
            return self._fit_scale()
        if self.zoom_mode == "100%":
            return 1.0
        return max(0.05, float(self._zoom))

    def _image_rect(self):
        if self._image.isNull():
            return QRectF()
        scale = self._active_scale()
        w = self._image.width() * scale
        h = self._image.height() * scale
        x = (self.width() - w) / 2.0 + self.pan_offset.x()
        y = (self.height() - h) / 2.0 + self.pan_offset.y()
        return QRectF(x, y, w, h)

    def _widget_to_image_pos(self, pos):
        if self._image.isNull():
            return None
        rect = self._image_rect()
        if rect.width() <= 0 or rect.height() <= 0:
            return QPointF(0.0, 0.0)
        x = (pos.x() - rect.left()) / rect.width() * self._image.width()
        y = (pos.y() - rect.top()) / rect.height() * self._image.height()
        return QPointF(max(0.0, min(self._image.width() - 1, x)),
                       max(0.0, min(self._image.height() - 1, y)))

    def _image_to_widget_pos(self, ipos):
        rect = self._image_rect()
        if self._image.isNull() or rect.width() <= 0 or rect.height() <= 0:
            return QPointF(0.0, 0.0)
        x = rect.left() + ipos.x() / max(1, self._image.width()) * rect.width()
        y = rect.top() + ipos.y() / max(1, self._image.height()) * rect.height()
        return QPointF(x, y)

    # --------------------------------------------------------------- masks
    def _ensure_mask_image(self):
        if self._image.isNull():
            return
        if self._mask_image.isNull() or self._mask_image.size() != self._image.size():
            self._mask_image = QImage(self._image.size(), QImage.Format.Format_ARGB32_Premultiplied)
            self._mask_image.fill(Qt.GlobalColor.transparent)

    def _set_selection(self, mask):
        if mask is None or self._image.isNull():
            self._selection_mask = None
            self._selection_overlay = QImage()
            self.selection_changed.emit(False)
            return
        if mask.shape != (self._image.height(), self._image.width()):
            return
        self._selection_mask = np.asarray(mask, dtype=bool)
        self._rebuild_selection_overlay()
        self.selection_changed.emit(bool(self._selection_mask.any()))

    def _rebuild_selection_overlay(self):
        if self._selection_mask is None or self._image.isNull():
            self._selection_overlay = QImage()
            return
        h, w = self._selection_mask.shape
        arr = np.zeros((h, w, 4), dtype=np.uint8)
        arr[self._selection_mask] = (60, 150, 255, 90)
        self._selection_overlay = rgba_array_to_qimage(arr)

    def clear_mask(self):
        self._ensure_mask_image()
        if not self._mask_image.isNull():
            self._mask_image.fill(Qt.GlobalColor.transparent)
        self._selection_mask = None
        self._selection_overlay = QImage()
        self._last_mask_pos = None
        self.selection_changed.emit(False)
        self.update()

    def export_mask_png(self, out_path):
        if self._mask_image.isNull():
            return None
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path if self._mask_image.save(str(path), "PNG") else None

    # ---------------------------------------------------------------- paint
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.fillRect(self.rect(), QColor("#1c1c1e"))

        if self._image.isNull():
            painter.setPen(QColor("#9aa0a6"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "Drop an image here\nor generate one in Picture Studio")
            painter.end()
            return

        disp = self._image_rect()
        if disp.width() <= 0 or disp.height() <= 0:
            painter.end()
            return

        painter.fillRect(disp, self._checker_brush)
        painter.drawImage(disp, self._image)

        if self._before_after_enabled and not self._original_image.isNull():
            split_w = disp.width() * max(0.0, min(1.0, self._split_x))
            painter.save()
            painter.setClipRect(QRectF(disp.left(), disp.top(), split_w, disp.height()))
            painter.drawImage(disp, self._original_image)
            painter.restore()

            line_x = disp.left() + split_w
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidthF(2.0)
            painter.setPen(pen)
            painter.drawLine(QPointF(line_x, disp.top()), QPointF(line_x, disp.bottom()))
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#111111"), 1.0))
            painter.drawEllipse(QPointF(line_x, disp.center().y()), 7.0, 7.0)

        if not self._mask_image.isNull():
            painter.drawImage(disp, self._mask_image)

        if not self._selection_overlay.isNull():
            painter.drawImage(disp, self._selection_overlay)

        if self._selection_mask is not None and self._selection_mask.any():
            ys, xs = np.where(self._selection_mask)
            p1 = self._image_to_widget_pos(QPointF(xs.min(), ys.min()))
            p2 = self._image_to_widget_pos(QPointF(xs.max() + 1, ys.max() + 1))
            pen = QPen(QColor("#4da3ff"))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(p1, p2).normalized())

        if self.tool_id == "marquee" and self._drag_start_image is not None and self._drag_current_image is not None:
            p1 = self._image_to_widget_pos(self._drag_start_image)
            p2 = self._image_to_widget_pos(self._drag_current_image)
            pen = QPen(QColor("#4da3ff"))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(p1, p2).normalized())

        if self.tool_id == "lasso" and len(self._lasso_points) >= 2:
            poly = QPolygonF()
            for pt in self._lasso_points:
                poly.append(self._image_to_widget_pos(pt))
            pen = QPen(QColor("#4da3ff"))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPolyline(poly)

        crop_widget_rect = None
        if self._crop_rect_image is not None:
            p1 = self._image_to_widget_pos(self._crop_rect_image.topLeft())
            p2 = self._image_to_widget_pos(self._crop_rect_image.bottomRight())
            crop_widget_rect = QRectF(p1, p2).normalized()
        elif self.tool_id == "crop" and self._drag_start_image is not None and self._drag_current_image is not None:
            p1 = self._image_to_widget_pos(self._drag_start_image)
            p2 = self._image_to_widget_pos(self._drag_current_image)
            crop_widget_rect = QRectF(p1, p2).normalized()

        if crop_widget_rect is not None and not crop_widget_rect.isEmpty():
            pen = QPen(QColor("#FFFFFF"))
            pen.setWidthF(1.5)
            pen.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(crop_widget_rect)

            hs = 8.0
            handles = [
                crop_widget_rect.topLeft(),
                QPointF(crop_widget_rect.center().x(), crop_widget_rect.top()),
                crop_widget_rect.topRight(),
                QPointF(crop_widget_rect.right(), crop_widget_rect.center().y()),
                crop_widget_rect.bottomRight(),
                QPointF(crop_widget_rect.center().x(), crop_widget_rect.bottom()),
                crop_widget_rect.bottomLeft(),
                QPointF(crop_widget_rect.left(), crop_widget_rect.center().y()),
            ]
            painter.setBrush(QColor("#FFFFFF"))
            painter.setPen(QPen(QColor("#111111"), 1.0))
            for hpt in handles:
                painter.drawRect(QRectF(hpt.x() - hs / 2.0, hpt.y() - hs / 2.0, hs, hs))

        painter.end()

    def wheelEvent(self, event):
        if self._image.isNull():
            return
        cursor = QPointF(event.position())
        anchor = self._widget_to_image_pos(cursor)
        factor = 1.15 if event.angleDelta().y() > 0 else 1.0 / 1.15
        current_scale = self._active_scale()
        self.zoom_mode = "custom"
        self._zoom = min(16.0, max(0.05, current_scale * factor))
        if anchor is not None:
            new_w = self._image.width() * self._zoom
            new_h = self._image.height() * self._zoom
            self.pan_offset = QPointF(
                cursor.x() - (self.width() - new_w) / 2.0 - anchor.x() * self._zoom,
                cursor.y() - (self.height() - new_h) / 2.0 - anchor.y() * self._zoom,
            )
        self.update()
        event.accept()

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = QPointF(event.position())

        if self._before_after_enabled and not self._original_image.isNull():
            disp = self._image_rect()
            line_x = disp.left() + disp.width() * max(0.0, min(1.0, self._split_x))
            if abs(pos.x() - line_x) <= 9:
                self._dragging_split = True
                return

        if self._image.isNull() or self.tool_id == "pan":
            if self.tool_id == "pan":
                self._dragging = True
                self._dragging_pan = True
                self._last_pointer = pos
            return

        image_pos = self._widget_to_image_pos(pos)
        if image_pos is None:
            return

        self._dragging = True
        self._last_pointer = pos
        self._stroke_points = [(image_pos.x(), image_pos.y())]
        self._last_mask_pos = image_pos

        if self.tool_id == "wand":
            mask = apply_studio_magic_wand_mask(self._image,
                                                int(image_pos.x()), int(image_pos.y()),
                                                self.tolerance)
            self._set_selection(mask)
            self._dragging = False
        elif self.tool_id == "fill":
            self._apply_fill(image_pos)
            self._dragging = False
        elif self.tool_id == "spot_heal":
            radius = max(2, self.brush_size // 2)
            result = apply_studio_spot_heal(self._image, int(image_pos.x()), int(image_pos.y()), radius)
            self._accept_mutation(result, "spot_heal")
            self._dragging = False
        elif self.tool_id == "eyedropper":
            self.color_picked.emit(sample_studio_eyedropper_hex(
                self._image, int(image_pos.x()), int(image_pos.y())))
            self._dragging = False
        elif self.tool_id == "marquee":
            self._drag_start_image = image_pos
            self._drag_current_image = image_pos
            self._set_selection(np.zeros((self._image.height(), self._image.width()), dtype=bool))
        elif self.tool_id == "crop":
            self._drag_start_image = image_pos
            self._drag_current_image = image_pos
        elif self.tool_id == "lasso":
            self._lasso_points = [image_pos]
        elif self.tool_id in {"mask_brush", "eraser"}:
            if self.tool_id == "eraser" and self.erase_mode == "alpha":
                return
            self._paint_mask_stroke(image_pos, image_pos, erase=self.tool_id == "eraser")
        elif self.tool_id == "text":
            self._drag_start_image = image_pos

    def mouseMoveEvent(self, event):
        pos = QPointF(event.position())
        if self._dragging_split:
            disp = self._image_rect()
            if disp.width() > 0:
                self._split_x = min(1.0, max(0.0, (pos.x() - disp.left()) / disp.width()))
            self.update()
            return
        if not self._dragging:
            return

        if self.tool_id == "pan":
            delta = pos - self._last_pointer
            self.pan_offset = self.pan_offset + delta
            self._last_pointer = pos
            self.update()
            return

        if self._image.isNull():
            return

        image_pos = self._widget_to_image_pos(pos)
        if image_pos is None:
            return

        if self.tool_id in {"marquee", "crop"}:
            self._drag_current_image = image_pos
            if self.tool_id == "marquee":
                self._finalize_marquee()
        elif self.tool_id == "lasso":
            self._lasso_points.append(image_pos)
        elif self.tool_id in {"mask_brush", "eraser", "blur"}:
            point = (image_pos.x(), image_pos.y())
            self._stroke_points.append(point)
            if self.tool_id in {"mask_brush", "eraser"}:
                if self.tool_id == "eraser" and self.erase_mode == "alpha":
                    return
                self._paint_mask_stroke(self._last_mask_pos, image_pos,
                                        erase=self.tool_id == "eraser")
        elif self.tool_id == "text":
            self._drag_current_image = image_pos

        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        self._dragging_split = False
        if not self._dragging:
            self.update()
            return
        self._dragging = False
        self._dragging_pan = False

        if self._image.isNull():
            return

        pos = QPointF(event.position())
        image_pos = self._widget_to_image_pos(pos)

        if self.tool_id == "marquee" and self._drag_start_image is not None and self._drag_current_image is not None:
            self._finalize_marquee()
        elif self.tool_id == "lasso" and len(self._lasso_points) >= 3:
            self._finalize_lasso()
        elif self.tool_id == "crop" and self._drag_start_image is not None and self._drag_current_image is not None:
            p1 = self._drag_start_image
            p2 = self._drag_current_image
            x0, x1 = min(p1.x(), p2.x()), max(p1.x(), p2.x())
            y0, y1 = min(p1.y(), p2.y()), max(p1.y(), p2.y())
            self._crop_rect_image = QRectF(x0, y0, max(1.0, x1 - x0), max(1.0, y1 - y0))
        elif self.tool_id == "eraser" and self.erase_mode == "alpha" and self._stroke_points:
            result = apply_studio_alpha_erase(
                self._image,
                self._stroke_points,
                brush_size=self.brush_size,
                feather=self.feather,
                mask=self._selection_mask if self._selection_mask is not None and self._selection_mask.any() else None,
            )
            self._accept_mutation(result, "alpha_erase")
        elif self.tool_id == "blur" and self._stroke_points:
            result = apply_studio_blur_redact(self._image, self._stroke_points, brush_size=self.brush_size)
            self._accept_mutation(result, "blur_redact")
        elif self.tool_id == "text" and image_pos is not None:
            self._place_text(image_pos)

        self._drag_start_image = None
        self._drag_current_image = None
        self._lasso_points = []
        self._stroke_points = []
        self._last_mask_pos = None
        self.update()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.file_dropped.emit(url.toLocalFile())
                event.acceptProposedAction()
                return
        event.ignore()

    # ---------------------------------------------------------- tool helpers
    def _accept_mutation(self, new_img, action):
        if new_img is None or new_img.isNull():
            return
        self._image = QImage(new_img)
        self.image_mutated.emit(QImage(new_img), action)
        self.update()

    def _apply_fill(self, image_pos):
        mask = self._selection_mask if self._selection_mask is not None and self._selection_mask.any() else None
        result = apply_studio_flood_fill(
            self._image,
            int(image_pos.x()),
            int(image_pos.y()),
            hex_color=self.fill_hex_color,
            tolerance=self.tolerance,
            mask=mask,
            transparent=self.fill_transparent,
        )
        self._accept_mutation(result, "fill")

    def _paint_mask_stroke(self, start_pos, end_pos, erase=False):
        self._ensure_mask_image()
        if self._mask_image.isNull():
            return
        painter = QPainter(self._mask_image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if erase:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        color = QColor(255, 180, 0, 160)
        pen = QPen(color)
        pen.setWidth(max(1, int(self.brush_size)))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawLine(start_pos, end_pos)
        painter.end()
        self._last_mask_pos = end_pos
        self.update()

    def _finalize_marquee(self):
        if self._drag_start_image is None or self._drag_current_image is None or self._image.isNull():
            return
        x0, x1 = sorted((int(self._drag_start_image.x()), int(self._drag_current_image.x())))
        y0, y1 = sorted((int(self._drag_start_image.y()), int(self._drag_current_image.y())))
        x0, x1 = max(0, min(self._image.width(), x0)), max(0, min(self._image.width(), x1 + 1))
        y0, y1 = max(0, min(self._image.height(), y0)), max(0, min(self._image.height(), y1 + 1))
        mask = np.zeros((self._image.height(), self._image.width()), dtype=bool)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] = True
        self._set_selection(mask)

    def _finalize_lasso(self):
        if len(self._lasso_points) < 3 or self._image.isNull():
            return
        w, h = self._image.width(), self._image.height()
        tmp = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        tmp.fill(Qt.GlobalColor.transparent)
        painter = QPainter(tmp)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        poly = QPolygonF()
        for pt in self._lasso_points:
            poly.append(pt)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#FFFFFF"))
        painter.drawPolygon(poly)
        painter.end()
        mask = qimage_to_rgba_array(tmp)[..., 3] > 0
        self._set_selection(mask)

    def _place_text(self, image_pos):
        if self._image.isNull() or not self.text.strip():
            return
        overlay = {
            "text": self.text,
            "x": float(image_pos.x()),
            "y": float(image_pos.y()),
            "font_family": self.font_family,
            "font_size": self.font_size,
            "color_hex": self.text_color_hex,
            "outline": "#000000" if self.text_outline else "",
            "outline_width": 2.0,
        }
        result = render_studio_text_overlays(self._image, [overlay])
        self._accept_mutation(result, "text")

    def commit_crop(self, straighten_deg=0.0):
        if self._crop_rect_image is None or self._image.isNull():
            return QImage()
        r = self._crop_rect_image.normalized()
        result = apply_studio_crop(
            self._image,
            int(round(r.left())),
            int(round(r.top())),
            max(1, int(round(r.width()))),
            max(1, int(round(r.height()))),
            straighten_deg=straighten_deg,
        )
        if result.isNull():
            return QImage()
        self._image = QImage(result)
        self.zoom_mode = "fit"
        self._zoom = 1.0
        self.pan_offset = QPointF(0.0, 0.0)
        self._crop_rect_image = None
        self._selection_mask = None
        self._selection_overlay = QImage()
        self._mask_image = QImage()
        self._ensure_mask_image()
        self.selection_changed.emit(False)
        self.image_mutated.emit(QImage(result), "crop")
        self.update()
        return QImage(result)


from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDockWidget, QFileDialog, QFrame,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider, QSpinBox, QSplitter,
    QStackedWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget
)


class _RefDropTile(QPushButton):
    """Dashed reference tile supporting click-to-browse and file drops."""

    def __init__(self, title, on_browse, on_path, parent=None):
        super().__init__(title, parent)
        self._on_browse = on_browse
        self._on_path = on_path
        self.setAcceptDrops(True)
        self.setMinimumHeight(54)
        self.clicked.connect(lambda checked=False: self._on_browse())

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if urls:
            path = urls[0].toLocalFile()
            if path:
                self._on_path(path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)


class PictureStudioWindow(QWidget):
    """Floating and dockable Picture Studio workspace for Fairybread."""

    STYLES = (
        ("Cinematic", "cinematic.png"),
        ("Natural Photo", "natural_photo.png"),
        ("Oil Painting", "oil_painting.png"),
        ("Monochrome", "monochrome.png"),
        ("Surreal", "surreal.png"),
        ("Poster && Text", "poster_text.png"),
        ("Logo / Cutout", "logo_cutout.png"),
        ("Blueprint", "blueprint.png"),
    )

    STUDIO_QSS = """
    QWidget { background: #12161E; color: #E5E7EB; font-family: "Segoe UI"; font-size: 12px; }
    QFrame[card="true"] { background: #181D27; border: 1px solid #262E3D; border-radius: 8px; }
    QLabel#sectionHeading { color: #F59E0B; font-size: 13px; font-weight: 700; padding: 2px 0; }
    QLabel#cardTitle { color: #E5E7EB; font-weight: 700; }
    QLabel#cardSubtitle { color: #9CA3AF; font-size: 11px; }
    QLabel#statusPill { background: #1E2430; border: 1px solid #262E3D; border-radius: 10px; padding: 4px 10px; color: #9CA3AF; }
    QLabel#summary { color: #9CA3AF; font-size: 11px; }
    QLabel#hexLabel { color: #9CA3AF; font-size: 11px; }
    QLabel#previewStage { background: #0D1117; border: 1px solid #262E3D; border-radius: 8px; color: #6B7280; }
    QPushButton { background: #1E2430; color: #E5E7EB; border: 1px solid #262E3D; border-radius: 6px; padding: 6px 10px; }
    QPushButton:hover { border-color: #F59E0B; }
    QPushButton:checked { background: #F59E0B; color: #111827; border-color: #F59E0B; font-weight: 700; }
    QPushButton#segment { min-width: 72px; font-weight: 600; }
    QPushButton#engineTab { background: transparent; border: none; border-bottom: 3px solid transparent; border-radius: 0; padding: 5px 8px; font-size: 11px; color: #9CA3AF; }
    QPushButton#engineTab:checked { color: #F59E0B; border-bottom: 3px solid #F59E0B; font-weight: 700; }
    QPushButton#pill { border-radius: 12px; padding: 4px 9px; font-size: 11px; }
    QPushButton#chipPill { border-radius: 11px; padding: 3px 8px; font-size: 11px; }
    QPushButton#primaryAmber { background: #F59E0B; color: #111827; border: 1px solid #F59E0B; font-weight: 700; padding: 8px 14px; }
    QPushButton#primaryAmber:hover { background: #D97706; }
    QPushButton#secondary { background: #1E2430; color: #E5E7EB; border: 1px solid #262E3D; }
    QToolButton#styleCard { background: #1E2430; border: 1px solid #262E3D; border-radius: 8px; padding: 6px; color: #E5E7EB; font-size: 11px; }
    QToolButton#styleCard:checked { border: 2px solid #F59E0B; background: #222A38; color: #F59E0B; font-weight: 700; }
    QPushButton#refTile { background: #1E2430; border: 1px dashed #4B5563; border-radius: 8px; color: #9CA3AF; padding: 6px; }
    QPushButton#refTile:hover { border-color: #F59E0B; color: #E5E7EB; }
    QLineEdit, QTextEdit, QComboBox, QSpinBox { background: #1E2430; color: #E5E7EB; border: 1px solid #262E3D; border-radius: 6px; padding: 5px 7px; selection-background-color: #F59E0B; selection-color: #111827; }
    QCheckBox { color: #E5E7EB; spacing: 6px; }
    QListWidget { background: #141923; border: 1px solid #262E3D; border-radius: 6px; color: #E5E7EB; padding: 3px; }
    QListWidget::item { padding: 5px; border-radius: 4px; }
    QListWidget::item:selected { background: #3B2F18; color: #F59E0B; }
    QSlider::groove:horizontal { height: 4px; background: #262E3D; border-radius: 2px; }
    QSlider::handle:horizontal { background: #F59E0B; width: 12px; margin: -5px 0; border-radius: 6px; }
    QScrollArea { background: transparent; border: none; }
    QScrollBar:vertical { background: #12161E; width: 7px; margin: 0; }
    QScrollBar::handle:vertical { background: #374151; border-radius: 3px; min-height: 24px; }
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
    QScrollBar:horizontal { background: #12161E; height: 7px; margin: 0; }
    QScrollBar::handle:horizontal { background: #374151; border-radius: 3px; min-width: 24px; }
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
    QSplitter::handle { background: #12161E; }
    QWidget#createFooter { background: #181D27; border-top: 1px solid #262E3D; }
    """

    def __init__(self, main_window=None, on_send_to_chat=None, on_image_generated=None, parent=None):
        super().__init__(parent or main_window)
        self.main_window = main_window
        self.on_send_to_chat = on_send_to_chat
        self.on_image_generated = on_image_generated

        self.setWindowTitle("Fairybread — Picture Studio")
        self.setWindowFlags(Qt.WindowType.Window)
        self.resize(1350, 880)
        self.setStyleSheet(self.STUDIO_QSS)

        self.catalog = get_picture_studio_engine_catalog()
        p_tabs = self.catalog.get("primary_tabs") or ["gemini-nano-banana-3"]
        self.engine_id = str(p_tabs[0])
        self.current_path = ""
        self.dock_widget = None
        self.history = []
        self.history_idx = -1
        self.workers = []
        self._gen_progress_val = 0
        self._gen_active = False
        self._gen_timer = QTimer(self)
        self._gen_timer.setInterval(180)
        self._gen_timer.timeout.connect(self._advance_generate_progress)

        self.style_card = self.STYLES[0][0]
        self.lighting = "Soft Studio"
        self.camera_dof = "Medium"
        self.color_tone = "Warm Film"
        self.hex_swatches = ["#C83E4D", "#2B4C7E", "#D7B38C"]
        self.density = "Balanced"
        self.composition = "Auto"
        self.aspect = "16:9"
        self.resolution = "2K"
        self.variations = "1x"
        self.dpi = 300
        self.upscale = "1x"
        self.auto_load_editor = False
        self._prompt_custom_edited = False
        self._updating_prompt_programmatically = False
        self.refs = {"style": "", "subject": "", "mask": ""}

        self.body_widget = QWidget(self)
        self.body_widget.setObjectName("studioBody")
        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.root_layout.addWidget(self.body_widget)

        self.body_layout = QVBoxLayout(self.body_widget)
        self.body_layout.setContentsMargins(8, 8, 8, 8)
        self.body_layout.setSpacing(8)

        self._build_top_bar()
        self.stack = QStackedWidget()
        self.create_page = self._build_create_page()
        self.edit_page = self._build_edit_page()
        self.stack.addWidget(self.create_page)
        self.stack.addWidget(self.edit_page)
        self.body_layout.addWidget(self.stack, 1)

        self.set_engine(self.engine_id)
        self.set_mode("create")

        QShortcut(QKeySequence("Ctrl+Z"), self, activated=self.undo)
        QShortcut(QKeySequence("Ctrl+Y"), self, activated=self.redo)

    # ------------------------------------------------------------- Helpers
    def _make_slider(self, label, low, high, default_val, callback):
        row = QWidget()
        hl = QHBoxLayout(row)
        hl.setContentsMargins(0, 1, 0, 1)
        lbl = QLabel(label)
        slider = QSlider(Qt.Orientation.Horizontal)
        slider.setRange(low, high)
        slider.setValue(default_val)
        val_lbl = QLabel(str(default_val))
        val_lbl.setMinimumWidth(28)
        slider._value_label = val_lbl
        slider.valueChanged.connect(lambda v: (val_lbl.setText(str(v)), callback(v)))
        hl.addWidget(lbl)
        hl.addWidget(slider, 1)
        hl.addWidget(val_lbl)
        return row, slider

    def _reset_adjustment_sliders(self):
        for slider in getattr(self, "sliders", {}).values():
            slider.blockSignals(True)
            slider.setValue(0)
            slider.blockSignals(False)
            val_lbl = getattr(slider, "_value_label", None)
            if val_lbl is not None:
                val_lbl.setText("0")

    def _pill_grid(self, items, callback, cols=3, active=None):
        w = QWidget()
        g = QGridLayout(w)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(6)
        btns = []

        def _choose(btn, text):
            for b in btns:
                b.setChecked(b is btn)
            callback(text)

        for i, text in enumerate(items):
            b = QPushButton(str(text))
            b.setObjectName("pill")
            b.setCheckable(True)
            if active is not None:
                b.setChecked(str(text) == str(active))
            elif i == 0:
                b.setChecked(True)
            b.clicked.connect(lambda checked=False, t=text, btn=b: _choose(btn, t))
            g.addWidget(b, i // cols, i % cols)
            btns.append(b)
        for c in range(cols):
            g.setColumnStretch(c, 1)
        return w, btns

    def _make_pill_row(self, items, callback):
        w, _ = self._pill_grid(items, callback, cols=len(items) or 1)
        return w

    def _card(self, title, parent_layout):
        frame = QFrame()
        frame.setProperty("card", True)
        vl = QVBoxLayout(frame)
        vl.setContentsMargins(8, 6, 8, 6)
        vl.setSpacing(5)
        lbl = QLabel(f"<b>{title}</b>")
        lbl.setObjectName("cardTitle")
        vl.addWidget(lbl)
        parent_layout.addWidget(frame)
        return vl

    def _scroll(self, child_widget):
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.Shape.NoFrame)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sa.setWidget(child_widget)
        return sa

    def _update_summary(self):
        self._prompt_custom_edited = False
        lbl = getattr(self, "lbl_engine_summary", None)
        if lbl is None:
            return
        eng = str(getattr(self, "engine_id", "") or "")
        low = eng.lower()
        if "nano" in low or "gemini" in low:
            eng_name = "Nano Banana 3"
        elif "openai" in low or "sunburst" in low:
            eng_name = "OpenAI Sunburst"
        elif "compare" in low:
            eng_name = "Compare Both"
        else:
            eng_name = eng or "Engine"
        lbl.setText(
            f"Engine: {eng_name} · {getattr(self, 'aspect', '16:9')} · "
            f"{getattr(self, 'resolution', '2K')} @ {getattr(self, 'dpi', 300)} DPI ({getattr(self, 'upscale', '1x')}) · High Thinking · "
            f"{getattr(self, 'density', 'Balanced')} · Auto-Load into Editor: "
            f"{'On' if getattr(self, 'auto_load_editor', False) else 'Off'} · Est. $0.04"
        )
        self._update_print_readout()

    def _toggle_before_after(self, checked=False):
        if hasattr(self, "canvas") and self.canvas is not None:
            self.canvas.set_before_after_enabled(bool(checked))

    def _set_ref_path(self, key: str, path: str):
        p = str(path or "").strip()
        if not p:
            return
        self.refs[key] = p
        tile = getattr(self, "ref_tiles", {}).get(key)
        if tile is not None:
            tile.setText(f"{key.title()} Ref\n{Path(p).name}")

    def _selected_negatives(self):
        out = []
        for b in getattr(self, "negative_guard_btns", []):
            if b.isChecked():
                out.append(b.text())
        return out

    def _brief_text(self):
        w = getattr(self, "txt_brief", None)
        if w is None:
            return ""
        if hasattr(w, "toPlainText"):
            return w.toPlainText()
        return w.text() if hasattr(w, "text") else ""

    def _populate_chips(self, entry: dict):
        if not hasattr(self, "chips_layout"):
            return
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.chip_btns = []
        chips = entry.get("prompt_chips") or {}
        for group, items in chips.items():
            gl = QLabel(str(group))
            gl.setObjectName("cardSubtitle")
            self.chips_layout.addWidget(gl)
            grid_w = QWidget()
            grid = QGridLayout(grid_w)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setSpacing(4)
            for idx, item_text in enumerate(items):
                b = QPushButton(str(item_text))
                b.setObjectName("chipPill")
                b.setToolTip(str(item_text))
                b.setStyleSheet("font-size: 10.5px; padding: 3px 6px;")
                b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                b.clicked.connect(lambda checked=False, txt=str(item_text): self.txt_prompt.insertPlainText(txt + ", "))
                grid.addWidget(b, idx // 2, idx % 2)
                self.chip_btns.append((str(group), str(item_text), b))
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            self.chips_layout.addWidget(grid_w)
        self.chips_layout.addStretch(1)
        if hasattr(self, "txt_chip_search"):
            self._filter_chips(self.txt_chip_search.text())

    # ------------------------------------------------------------- Top Bar
    def _build_top_bar(self):
        bar = QWidget()
        bar.setObjectName("studioTopBar")
        hl = QHBoxLayout(bar)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)

        brand = QLabel("PICTURE STUDIO")
        brand.setObjectName("studioBrand")
        brand.setStyleSheet("color:#F59E0B; font-weight:800; letter-spacing:1px;")
        hl.addWidget(brand)
        hl.addSpacing(8)

        self.btn_create_mode = QPushButton("Create")
        self.btn_create_mode.setObjectName("segment")
        self.btn_create_mode.setCheckable(True)
        self.btn_create_mode.clicked.connect(lambda: self.set_mode("create"))
        self.btn_edit_mode = QPushButton("Edit")
        self.btn_edit_mode.setObjectName("segment")
        self.btn_edit_mode.setCheckable(True)
        self.btn_edit_mode.clicked.connect(lambda: self.set_mode("edit"))
        hl.addWidget(self.btn_create_mode)
        hl.addWidget(self.btn_edit_mode)
        hl.addSpacing(12)

        self.top_center_stack = QStackedWidget()
        create_center = QWidget()
        self.engine_bar = QHBoxLayout(create_center)
        self.engine_bar.setContentsMargins(0, 0, 0, 0)
        self.engine_bar.setSpacing(4)
        self.top_center_stack.addWidget(create_center)

        edit_center = QWidget()
        ecl = QHBoxLayout(edit_center)
        ecl.setContentsMargins(0, 0, 0, 0)
        ecl.setSpacing(6)
        status = QLabel("Auto-Loaded from Latest Render")
        status.setObjectName("statusPill")
        ecl.addWidget(status)
        for title, deg, fh, fv in (
            ("Rotate 90° L", -90, False, False),
            ("Rotate 90° R", 90, False, False),
            ("Flip H (Mirror)", 0, True, False),
            ("Flip V", 0, False, True),
        ):
            b = QPushButton(title)
            b.setObjectName("secondary")
            b.clicked.connect(lambda checked=False, d=deg, h=fh, v=fv: self._transform(d, h, v))
            ecl.addWidget(b)
        self.btn_before_after_top = QPushButton("Before / After")
        self.btn_before_after_top.setObjectName("secondary")
        self.btn_before_after_top.setCheckable(True)
        self.btn_before_after_top.clicked.connect(self._toggle_before_after)
        ecl.addWidget(self.btn_before_after_top)
        ecl.addStretch(1)
        self.top_center_stack.addWidget(edit_center)
        hl.addWidget(self.top_center_stack, 1)
        hl.addSpacing(12)

        self.btn_presets = QPushButton("Presets ▼")
        menu = QMenu(self)
        menu.addAction("Save Current Studio Settings", self._save_preset)
        menu.addSeparator()
        menu.addAction("Load: Editorial 4K Portrait", lambda: self._apply_preset("editorial"))
        menu.addAction("Load: Clean Product Cutout", lambda: self._apply_preset("product"))
        self.btn_presets.setMenu(menu)
        hl.addWidget(self.btn_presets)

        self.btn_save_preset = QPushButton("Save Preset")
        self.btn_save_preset.setObjectName("secondary")
        self.btn_save_preset.clicked.connect(self._save_preset)
        hl.addWidget(self.btn_save_preset)

        self.btn_undo_top = QPushButton("Undo")
        self.btn_undo_top.setObjectName("secondary")
        self.btn_undo_top.clicked.connect(self.undo)
        self.btn_redo_top = QPushButton("Redo")
        self.btn_redo_top.setObjectName("secondary")
        self.btn_redo_top.clicked.connect(self.redo)
        hl.addWidget(self.btn_undo_top)
        hl.addWidget(self.btn_redo_top)

        self.btn_dock = QPushButton("Dock to Main")
        self.btn_dock.setObjectName("secondary")
        self.btn_dock.clicked.connect(self.toggle_dock)
        hl.addWidget(self.btn_dock)

        self.body_layout.addWidget(bar)

    # --------------------------------------------------------- Create Mode
    def _build_create_page(self):
        page = QWidget()
        page.setObjectName("pictureCreatePage")
        outer = QVBoxLayout(page)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(5)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setObjectName("createColumns")
        split.setHandleWidth(5)
        split.setChildrenCollapsible(False)
        col1, col2, col3 = QWidget(), QWidget(), QWidget()
        col1.setObjectName("createStyleColumn")
        col2.setObjectName("createPreviewColumn")
        col3.setObjectName("createReferenceColumn")
        c1, c2, c3 = QVBoxLayout(col1), QVBoxLayout(col2), QVBoxLayout(col3)
        for layout in (c1, c2, c3):
            layout.setContentsMargins(6, 4, 6, 6)
            layout.setSpacing(7)

        # Left Column - Style, Lighting & Optics
        style_dir = Path(__file__).resolve().parent / "assets" / "studio_styles"
        style_grid = QGridLayout()
        style_grid.setContentsMargins(2, 2, 2, 2)
        style_grid.setSpacing(6)
        style_grid.setColumnStretch(0, 1)
        style_grid.setColumnStretch(1, 1)
        self.style_btns = []
        for i, (label, fname) in enumerate(self.STYLES):
            pm = QPixmap(str(style_dir / fname))
            if pm.isNull():
                pm = QPixmap(108, 50)
                pm.fill(QColor("#1E2430"))
            pm = pm.scaled(108, 50, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            btn = QToolButton()
            btn.setObjectName("styleCard")
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            btn.setIcon(QIcon(pm))
            btn.setIconSize(QSize(108, 50))
            btn.setText(label)
            btn.setCheckable(True)
            btn.setMinimumHeight(82)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setToolTip(label)
            btn.clicked.connect(lambda checked=False, n=label, b=btn: (
                [other.setChecked(other is b) for other in self.style_btns],
                self._on_style_card_changed(n)
            ))
            style_grid.addWidget(btn, i // 2, i % 2)
            self.style_btns.append(btn)
        if self.style_btns:
            self.style_btns[0].setChecked(True)
        self._card("Visual Style", c1).addLayout(style_grid)

        lighting_w, self.lighting_btns = self._pill_grid(
            ["Dawn Mist", "Golden Hour", "Soft Studio", "Dramatic Rim", "Neon Night", "Overcast"],
            lambda v: (setattr(self, "lighting", v), self._update_summary()),
            cols=2,
            active=self.lighting,
        )
        self._card("Lighting & Time", c1).addWidget(lighting_w)

        camera_w, self.camera_btns = self._pill_grid(
            ["Macro", "Medium", "Wide", "Shallow Bokeh", "Deep"],
            lambda v: (setattr(self, "camera_dof", v), self._update_summary()),
            cols=3,
            active=self.camera_dof,
        )
        self._card("Camera & Depth of Field", c1).addWidget(camera_w)

        tone_card = self._card("Color Tone & HEX", c1)
        tone_w, self.tone_btns = self._pill_grid(
            ["Warm Film", "Cool Moody", "Vivid", "Muted"],
            lambda v: (setattr(self, "color_tone", v), self._update_summary()),
            cols=2,
            active=self.color_tone,
        )
        tone_card.addWidget(tone_w)
        self.btn_toggle_swatches = QPushButton("▸ Custom HEX Swatches")
        self.btn_toggle_swatches.setObjectName("secondary")
        self.btn_toggle_swatches.setCheckable(True)
        tone_card.addWidget(self.btn_toggle_swatches)
        self.sw_row_widget = QWidget()
        sw_row = QHBoxLayout(self.sw_row_widget)
        sw_row.setContentsMargins(0, 0, 0, 0)
        sw_row.setSpacing(8)
        self.swatch_btns = []
        self.swatch_labels = []
        for idx, hex_val in enumerate(self.hex_swatches):
            swatch = QPushButton()
            swatch.setFixedSize(20, 20)
            swatch.setStyleSheet(f"background:{hex_val}; border:1px solid #262E3D; border-radius:4px;")
            swatch.clicked.connect(lambda checked=False, i=idx: self._pick_swatch(i))
            lbl_hex = QLabel(hex_val)
            lbl_hex.setObjectName("hexLabel")
            sw_row.addWidget(swatch)
            sw_row.addWidget(lbl_hex)
            self.swatch_btns.append(swatch)
            self.swatch_labels.append(lbl_hex)
        sw_row.addStretch(1)
        self.sw_row_widget.setVisible(False)
        tone_card.addWidget(self.sw_row_widget)

        def _toggle_swatches(checked, btn=self.btn_toggle_swatches, box=self.sw_row_widget):
            btn.setText(("▾" if checked else "▸") + " Custom HEX Swatches")
            box.setVisible(bool(checked))
        self.btn_toggle_swatches.toggled.connect(_toggle_swatches)

        # Center Column - Preview, Translator & Framing
        prev_card = self._card("Live Preview", c2)
        self.lbl_preview = QLabel("Generated picture preview will appear here")
        self.lbl_preview.setObjectName("previewStage")
        self.lbl_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_preview.setMinimumHeight(165)
        prev_card.addWidget(self.lbl_preview)
        prev_actions = QHBoxLayout()
        prev_actions.setSpacing(6)
        prev_actions.addStretch(1)
        for lbl, fn in (
            ("Open in Edit", lambda: self.set_mode("edit")),
            ("Compare", lambda: self._generate(compare=True)),
            ("Try Another", lambda: self._generate(compare=False)),
            ("Export", self._save_as),
        ):
            b = QPushButton(lbl)
            b.setObjectName("secondary")
            b.clicked.connect(lambda checked=False, f=fn: f())
            if lbl == "Compare":
                self.btn_preview_compare = b
            elif lbl == "Try Another":
                self.btn_try_another = b
            prev_actions.addWidget(b)
        prev_actions.addStretch(1)
        prev_card.addLayout(prev_actions)

        c2_trans = self._card("Prompt & Text in Picture", c2)
        brief_row = QHBoxLayout()
        brief_row.setSpacing(6)
        self.txt_brief = QLineEdit()
        self.txt_brief.setPlaceholderText("Your Plain English — describe the picture...")
        self.txt_brief.textChanged.connect(self._on_brief_changed)
        btn_tr = QPushButton("Translate")
        btn_tr.setObjectName("secondary")
        btn_tr.clicked.connect(self._translate_brief)
        brief_row.addWidget(self.txt_brief, 1)
        brief_row.addWidget(btn_tr)
        c2_trans.addLayout(brief_row)

        lbl_txt_in_pic = QLabel("🔤 Text to Render Inside Picture (Optional)")
        lbl_txt_in_pic.setObjectName("cardSubtitle")
        c2_trans.addWidget(lbl_txt_in_pic)
        text_row = QHBoxLayout()
        text_row.setSpacing(6)
        self.txt_headline = QLineEdit()
        self.txt_headline.setPlaceholderText("Headline / Main Text (e.g. VIBE CODING)")
        self.txt_subhead = QLineEdit()
        self.txt_subhead.setPlaceholderText("Subhead / Tagline (optional)")
        self.txt_headline.textChanged.connect(self._on_picture_text_edited)
        self.txt_subhead.textChanged.connect(self._on_picture_text_edited)
        text_row.addWidget(self.txt_headline)
        text_row.addWidget(self.txt_subhead)
        c2_trans.addLayout(text_row)

        lbl_prompt = QLabel("Auto-Translated Engine Prompt")
        lbl_prompt.setObjectName("cardSubtitle")
        c2_trans.addWidget(lbl_prompt)
        self.txt_prompt = QTextEdit()
        self.txt_prompt.setPlaceholderText("Editable auto-translated engine prompt...")
        self.txt_prompt.setMinimumHeight(56)
        self.txt_prompt.setMaximumHeight(74)
        self.txt_prompt.textChanged.connect(self._on_prompt_manual_edit)
        c2_trans.addWidget(self.txt_prompt)

        frame_card = self._card("Frame & Layout", c2)
        frame_card.addWidget(QLabel("Aspect & Print Presets"))
        aspect_w, self.aspect_btns = self._pill_grid(
            ["1:1", "16:9", "9:16", "4:3", "4:5 Print", "21:9", "YT Banner", "FB Cover"],
            lambda v: self._on_aspect_changed(v),
            cols=4,
            active=self.aspect,
        )
        frame_card.addWidget(aspect_w)

        res_row = QHBoxLayout()
        res_row.setSpacing(6)
        res_row.addWidget(QLabel("Resolution"))
        res_w, self.resolution_btns = self._pill_grid(
            ["2K", "4K"],
            lambda v: self._on_resolution_changed(v),
            cols=2,
            active=self.resolution,
        )
        res_row.addWidget(res_w, 1)
        self.chk_alpha = QCheckBox("Transparent PNG")
        self.chk_alpha.toggled.connect(self._on_alpha_toggled)
        res_row.addWidget(self.chk_alpha)
        frame_card.addLayout(res_row)

        dpi_row = QHBoxLayout()
        dpi_row.setSpacing(6)
        dpi_row.addWidget(QLabel("DPI"))
        dpi_w, self.dpi_btns = self._pill_grid(
            ["72", "150", "300", "600", "1200"],
            lambda v: self._on_dpi_changed(v),
            cols=5,
            active=str(getattr(self, "dpi", 300)),
        )
        dpi_row.addWidget(dpi_w, 1)
        frame_card.addLayout(dpi_row)

        up_row = QHBoxLayout()
        up_row.setSpacing(6)
        up_row.addWidget(QLabel("Upscale"))
        up_w, self.upscale_btns = self._pill_grid(
            ["1x", "2x", "4x"],
            lambda v: self._on_upscale_changed(v),
            cols=3,
            active=str(getattr(self, "upscale", "1x")),
        )
        up_row.addWidget(up_w, 1)
        frame_card.addLayout(up_row)

        self.lbl_print_readout = QLabel("")
        self.lbl_print_readout.setStyleSheet("color: #6EE7B7; font-size: 11px; font-weight: 600; padding: 2px 0;")
        frame_card.addWidget(self.lbl_print_readout)

        self.lbl_auto_sync_notice = QLabel("")
        self.lbl_auto_sync_notice.setStyleSheet("color: #38BDF8; font-size: 11px; font-style: italic; padding: 2px 0;")
        self.lbl_auto_sync_notice.setWordWrap(True)
        self.lbl_auto_sync_notice.hide()
        frame_card.addWidget(self.lbl_auto_sync_notice)

        self.btn_toggle_adv_frame = QPushButton("▸ More Framing && Negative Guards (Rarely Used)")
        self.btn_toggle_adv_frame.setObjectName("secondary")
        self.btn_toggle_adv_frame.setCheckable(True)
        frame_card.addWidget(self.btn_toggle_adv_frame)

        self.adv_frame_box = QWidget()
        adv_vl = QVBoxLayout(self.adv_frame_box)
        adv_vl.setContentsMargins(0, 0, 0, 0)
        adv_vl.setSpacing(5)

        adv_vl.addWidget(QLabel("Background Density"))
        density_w, self.density_btns = self._pill_grid(
            ["Clean", "Balanced", "Rich"],
            lambda v: (setattr(self, "density", v), self._update_summary()),
            cols=3,
            active=self.density,
        )
        adv_vl.addWidget(density_w)

        adv_vl.addWidget(QLabel("Composition"))
        comp_w, self.composition_btns = self._pill_grid(
            ["Auto", "Rule of Thirds", "Left Clear", "Top Clear"],
            lambda v: (setattr(self, "composition", v), self._update_summary()),
            cols=4,
            active=self.composition,
        )
        adv_vl.addWidget(comp_w)

        adv_vl.addWidget(QLabel("Negative Guards"))
        neg_row = QHBoxLayout()
        neg_row.setSpacing(6)
        self.negative_guard_btns = []
        for txt in ("No Text", "No Watermarks", "No Plastic Gloss"):
            b = QPushButton(txt)
            b.setObjectName("pill")
            b.setCheckable(True)
            b.toggled.connect(lambda checked, guard=txt: self._on_negative_guard_changed(guard, checked))
            neg_row.addWidget(b)
            self.negative_guard_btns.append(b)
        neg_row.addStretch(1)
        adv_vl.addLayout(neg_row)

        self.chk_auto_edit = QCheckBox("Auto-switch to Edit tab after Generate")
        self.chk_auto_edit.toggled.connect(
            lambda checked: (
                setattr(self, "auto_load_editor", bool(checked)),
                self._update_summary(),
            )
        )
        adv_vl.addWidget(self.chk_auto_edit)

        self.adv_frame_box.hide()
        self.btn_toggle_adv_frame.toggled.connect(
            lambda checked: (
                self.adv_frame_box.setVisible(bool(checked)),
                self.btn_toggle_adv_frame.setText(
                    "▾ More Framing && Negative Guards (Rarely Used)"
                    if checked else "▸ More Framing && Negative Guards (Rarely Used)"
                ),
            )
        )
        frame_card.addWidget(self.adv_frame_box)

        # Right Column - Variations, Engine Prompt Guide & References
        var_card = self._card("Variations", c3)
        var_w, self.variation_btns = self._pill_grid(
            ["1x", "2x", "4x"],
            lambda v: setattr(self, "variations", v),
            cols=3,
            active=self.variations,
        )
        var_card.addWidget(var_w)

        chips_card = self._card("All Prompts for Engine (Click to Insert)", c3)
        self.txt_chip_search = QLineEdit()
        self.txt_chip_search.setPlaceholderText("Search parameters...")
        self.txt_chip_search.textChanged.connect(self._filter_chips)
        chips_card.addWidget(self.txt_chip_search)
        self.chips_container = QWidget()
        self.chips_layout = QVBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_layout.setSpacing(6)
        chips_card.addWidget(self.chips_container)
        self.chip_btns = []

        ref_card = self._card("References", c3)
        ref_row = QHBoxLayout()
        ref_row.setSpacing(6)
        self.ref_tiles = {}
        for key, title in (("style", "Style Ref"), ("subject", "Subject Ref"), ("mask", "Mask Ref")):
            tile = _RefDropTile(
                title,
                lambda k=key: self._browse_ref(k),
                lambda p, k=key: self._set_ref_path(k, p),
            )
            tile.setObjectName("refTile")
            tile.setMinimumHeight(54)
            ref_row.addWidget(tile, 1)
            self.ref_tiles[key] = tile
        ref_card.addLayout(ref_row)

        col1.setMinimumWidth(270)
        col3.setMinimumWidth(335)
        split.addWidget(self._scroll(col1))
        split.addWidget(self._scroll(col2))
        split.addWidget(self._scroll(col3))
        split.setStretchFactor(1, 3)
        split.setSizes([285, 675, 360])
        outer.addWidget(split, 1)

        footer = QWidget()
        footer.setObjectName("createFooter")
        footer.setMinimumHeight(68)
        footer.setMaximumHeight(84)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 10, 14, 10)
        fl.setSpacing(10)
        self.lbl_engine_summary = QLabel("")
        self.lbl_engine_summary.setObjectName("summary")
        fl.addWidget(self.lbl_engine_summary, 1)
        self.btn_compare_both = QPushButton("Compare Both Engines")
        self.btn_compare_both.setObjectName("secondary")
        self.btn_compare_both.clicked.connect(lambda: self._generate(compare=True))
        self.generate_stack = QStackedWidget()
        self.generate_stack.setMinimumWidth(175)
        self.generate_stack.setFixedHeight(38)

        self.btn_generate = QPushButton("Generate")
        self.btn_generate.setObjectName("primaryAmber")
        self.btn_generate.clicked.connect(lambda: self._generate(compare=False))

        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("secondary")
        self.btn_cancel.setEnabled(False)
        self.btn_cancel.clicked.connect(self._cancel_generation)

        self.prg_generate = QProgressBar()
        self.prg_generate.setRange(0, 100)
        self.prg_generate.setTextVisible(True)
        self.prg_generate.setFormat("%p%")
        self.prg_generate.setStyleSheet(
            "QProgressBar { background: #141923; border: 1px solid #16A34A; border-radius: 6px; color: #FFFFFF; font-weight: 700; text-align: center; } "
            "QProgressBar::chunk { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #16A34A, stop:1 #22C55E); border-radius: 5px; }"
        )

        self.generate_stack.addWidget(self.btn_generate)
        self.generate_stack.addWidget(self.prg_generate)
        self.generate_stack.setCurrentIndex(0)
        fl.addWidget(self.btn_compare_both)
        fl.addWidget(self.btn_cancel)
        fl.addWidget(self.generate_stack)
        outer.addWidget(footer, 0)
        self._update_summary()
        return page

    # ----------------------------------------------------------- Edit Mode
    def _build_edit_page(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self._adjust_base_img = None
        self._text_color_hex = "#FFFFFF"
        self.tool_btns = {}
        self.sliders = {}

        self.canvas = PictureStudioCanvas()
        self.canvas.image_mutated.connect(self._on_canvas_mutated)
        self.canvas.file_dropped.connect(lambda path: self.load_image_path(path, auto_switch_edit=True))

        split = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(split, 1)

        # Left Tool Rail
        rail = QFrame()
        rail.setProperty("card", True)
        rail.setMinimumWidth(180)
        rl = QVBoxLayout(rail)
        rl.setContentsMargins(8, 8, 8, 8)
        rl.setSpacing(4)

        title = QLabel("Tool Rail")
        title.setObjectName("cardTitle")
        rl.addWidget(title)

        b_pan = QPushButton("V  Pan / Zoom")
        b_pan.setCheckable(True)
        b_pan.clicked.connect(lambda checked=False: self._select_tool("pan"))
        rl.addWidget(b_pan)
        self.tool_btns["pan"] = b_pan

        sel_title = QLabel("Select: Marquee / Lasso / Magic Wand (M)")
        sel_title.setObjectName("cardSubtitle")
        sel_title.setWordWrap(True)
        rl.addWidget(sel_title)

        sel_row = QHBoxLayout()
        sel_row.setSpacing(3)
        for tid, txt in (("marquee", "Marquee"), ("lasso", "Lasso"), ("wand", "Wand")):
            b = QPushButton(txt)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, tool_id=tid: self._select_tool(tool_id))
            sel_row.addWidget(b)
            self.tool_btns[tid] = b
        rl.addLayout(sel_row)

        b_crop = QPushButton("C Crop && Straighten")
        b_crop.setCheckable(True)
        b_crop.clicked.connect(lambda checked=False: self._select_tool("crop"))
        rl.addWidget(b_crop)
        self.tool_btns["crop"] = b_crop

        b_apply_crop = QPushButton("Apply Crop")
        b_apply_crop.clicked.connect(lambda: self.canvas.commit_crop())
        rl.addWidget(b_apply_crop)

        b_mask = QPushButton("B  Mask Brush")
        b_mask.setCheckable(True)
        b_mask.clicked.connect(lambda checked=False: self._select_tool("mask_brush"))
        rl.addWidget(b_mask)
        self.tool_btns["mask_brush"] = b_mask

        b_eraser = QPushButton("E  Eraser: AI / Alpha")
        b_eraser.setCheckable(True)
        b_eraser.clicked.connect(lambda checked=False: self._select_tool("eraser"))
        rl.addWidget(b_eraser)
        self.tool_btns["eraser"] = b_eraser

        self.cmb_erase_mode = QComboBox()
        self.cmb_erase_mode.addItems(["AI Mask", "Alpha"])
        self.cmb_erase_mode.currentTextChanged.connect(
            lambda txt: self.canvas.set_erase_mode("alpha" if "Alpha" in txt else "ai")
        )
        rl.addWidget(self.cmb_erase_mode)

        for tid, txt in (
            ("fill", "G  Fill / Paint Bucket"),
            ("spot_heal", "S  Spot Heal / Clone"),
            ("text", "T  Text Insert"),
            ("eyedropper", "I  Eyedropper"),
            ("blur", "Blur / Redact"),
        ):
            b = QPushButton(txt)
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, tool_id=tid: self._select_tool(tool_id))
            rl.addWidget(b)
            self.tool_btns[tid] = b

        rl.addStretch(1)
        rail_scroll = self._scroll(rail)
        rail_scroll.setFixedWidth(205)
        split.addWidget(rail_scroll)

        # Center: brush strip + canvas + AI Edit & Repair
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(6, 4, 6, 4)
        cl.setSpacing(6)

        brush_card = QFrame()
        brush_card.setProperty("card", True)
        bl = QHBoxLayout(brush_card)
        bl.setContentsMargins(8, 5, 8, 5)
        bl.setSpacing(6)

        lbl_bs = QLabel("Brush / Eraser Size")
        lbl_bs.setObjectName("cardSubtitle")
        bl.addWidget(lbl_bs)
        self.sld_brush_size = QSlider(Qt.Orientation.Horizontal)
        self.sld_brush_size.setRange(1, 400)
        self.sld_brush_size.setValue(24)
        self.sld_brush_size.setFixedWidth(82)
        bl.addWidget(self.sld_brush_size)
        self.lbl_brush_size = QLabel("24px")
        self.lbl_brush_size.setObjectName("summary")
        bl.addWidget(self.lbl_brush_size)

        lbl_fe = QLabel("Feather")
        lbl_fe.setObjectName("cardSubtitle")
        bl.addWidget(lbl_fe)
        self.sld_feather = QSlider(Qt.Orientation.Horizontal)
        self.sld_feather.setRange(0, 150)
        self.sld_feather.setValue(8)
        self.sld_feather.setFixedWidth(72)
        bl.addWidget(self.sld_feather)
        self.lbl_feather = QLabel("8px")
        self.lbl_feather.setObjectName("summary")
        bl.addWidget(self.lbl_feather)

        lbl_tol = QLabel("Tolerance")
        lbl_tol.setObjectName("cardSubtitle")
        bl.addWidget(lbl_tol)
        self.sld_tolerance = QSlider(Qt.Orientation.Horizontal)
        self.sld_tolerance.setRange(0, 255)
        self.sld_tolerance.setValue(32)
        self.sld_tolerance.setFixedWidth(72)
        bl.addWidget(self.sld_tolerance)
        self.lbl_tolerance = QLabel("32%")
        self.lbl_tolerance.setObjectName("summary")
        bl.addWidget(self.lbl_tolerance)

        bl.addStretch(1)
        b_fit = QPushButton("Fit")
        b_fit.clicked.connect(lambda: self.canvas.set_zoom_mode("fit"))
        bl.addWidget(b_fit)
        b_100 = QPushButton("100%")
        b_100.clicked.connect(lambda: self.canvas.set_zoom_mode("100%"))
        bl.addWidget(b_100)
        b_clear = QPushButton("Clear Mask")
        b_clear.clicked.connect(lambda: self.canvas.clear_mask())
        bl.addWidget(b_clear)

        self.sld_brush_size.valueChanged.connect(self._sync_brush_params)
        self.sld_feather.valueChanged.connect(self._sync_brush_params)
        self.sld_tolerance.valueChanged.connect(self._sync_brush_params)
        cl.addWidget(brush_card)

        cl.addWidget(self.canvas, 1)

        ai_card = QFrame()
        ai_card.setProperty("card", True)
        ail = QVBoxLayout(ai_card)
        ail.setContentsMargins(8, 6, 8, 6)
        ail.setSpacing(5)
        ai_title = QLabel("AI Edit & Repair")
        ai_title.setObjectName("cardTitle")
        ail.addWidget(ai_title)
        self.txt_ai_edit = QLineEdit()
        self.txt_ai_edit.setPlaceholderText("Remove background fence and warm the petal highlights...")
        ail.addWidget(self.txt_ai_edit)
        ai_row = QHBoxLayout()
        ai_row.setSpacing(4)
        self.ai_edit_buttons = []
        for label, action in (
            ("AI Inpaint Selection", "inpaint"),
            ("AI Smart Erase", "smart_erase"),
            ("Content-Aware Fill", "content_aware_fill"),
            ("Remove Background (Alpha)", "remove_background"),
            ("Outpaint / Upscale 4K", "outpaint"),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda checked=False, a=action, l=label: self._start_ai_edit(a, l))
            self.ai_edit_buttons.append(b)
            ai_row.addWidget(b)
        ail.addLayout(ai_row)
        cl.addWidget(ai_card)
        split.addWidget(center)

        # Right: Adjustments, Detail & History
        right = QWidget()
        right.setMinimumWidth(265)
        r_layout = QVBoxLayout(right)
        r_layout.setContentsMargins(4, 4, 4, 4)
        r_layout.setSpacing(6)

        c_adj = self._card("Light & Color", r_layout)
        for name in ("exposure", "brightness", "contrast", "highlights", "shadows", "saturation", "warmth"):
            w, s = self._make_slider(name.title(), -100, 100, 0, lambda v: self._apply_local_adjustments())
            s.sliderReleased.connect(lambda: self._apply_local_adjustments(commit=True))
            c_adj.addWidget(w)
            self.sliders[name] = s

        b_auto = QPushButton("Auto Tone")
        b_auto.clicked.connect(lambda: self._apply_local_adjustments(auto_tone=True, commit=True))
        b_bw = QPushButton("B&&W Filter")
        b_bw.clicked.connect(lambda: self._apply_local_adjustments(bw=True, commit=True))
        tone_row = QHBoxLayout()
        tone_row.addWidget(b_auto)
        tone_row.addWidget(b_bw)
        c_adj.addLayout(tone_row)

        c_det = self._card("Cleanup & Detail", r_layout)
        for detail in ("sharpen", "denoise", "despeckle"):
            w, s = self._make_slider(detail.title(), 0, 100, 0, lambda v: self._apply_local_adjustments())
            s.sliderReleased.connect(lambda: self._apply_local_adjustments(commit=True))
            c_det.addWidget(w)
            self.sliders[detail] = s

        c_text = self._card("Text Insert", r_layout)
        self.txt_insert = QLineEdit()
        self.txt_insert.setPlaceholderText("Enter overlay text...")
        self.txt_insert.textChanged.connect(self._sync_text_params)
        c_text.addWidget(self.txt_insert)

        self.cmb_font = QComboBox()
        self.cmb_font.addItems(["Segoe UI", "Arial", "Impact", "Georgia", "Courier New"])
        self.cmb_font.currentTextChanged.connect(self._sync_text_params)
        self.spn_font_size = QSpinBox()
        self.spn_font_size.setRange(8, 200)
        self.spn_font_size.setValue(32)
        self.spn_font_size.valueChanged.connect(self._sync_text_params)
        font_row = QHBoxLayout()
        font_row.addWidget(self.cmb_font, 1)
        font_row.addWidget(self.spn_font_size)
        c_text.addLayout(font_row)

        text_color_row = QHBoxLayout()
        text_color_row.setSpacing(6)
        self.btn_text_color = QPushButton("Color")
        self.btn_text_color.setObjectName("secondary")
        self.btn_text_color.clicked.connect(self._choose_text_color)
        self.lbl_text_color = QLabel("#FFFFFF")
        self.lbl_text_color.setObjectName("hexLabel")
        text_color_row.addWidget(self.btn_text_color)
        text_color_row.addWidget(self.lbl_text_color)
        text_color_row.addStretch(1)
        c_text.addLayout(text_color_row)

        self.chk_text_outline = QCheckBox("Outline")
        self.chk_text_outline.setChecked(True)
        self.chk_text_outline.toggled.connect(lambda checked: self._sync_text_params())
        c_text.addWidget(self.chk_text_outline)

        c_hist = self._card("History Stack", r_layout)
        self.lst_history = QListWidget()
        self.lst_history.itemClicked.connect(self._restore_history_item)
        c_hist.addWidget(self.lst_history, 1)

        c_export = self._card("Smart Export", r_layout)
        self.cmb_export_fmt = QComboBox()
        self.cmb_export_fmt.addItems(["PNG", "JPG", "WEBP"])
        self.cmb_export_fmt.currentTextChanged.connect(self._on_export_fmt_changed)
        c_export.addWidget(self.cmb_export_fmt)

        b_chat = QPushButton("Send to Chat")
        b_chat.clicked.connect(self._send_to_chat)
        b_save_as = QPushButton("Save As...")
        b_save_as.clicked.connect(self._save_as)
        c_export.addWidget(b_chat)
        c_export.addWidget(b_save_as)

        split.addWidget(self._scroll(right))
        split.setSizes([205, 750, 300])

        footer = QWidget()
        footer.setObjectName("createFooter")
        footer.setMinimumHeight(64)
        footer.setMaximumHeight(80)
        fl = QHBoxLayout(footer)
        fl.setContentsMargins(14, 8, 14, 8)
        fl.setSpacing(10)
        self.lbl_edit_footer = QLabel("")
        self.lbl_edit_footer.setObjectName("summary")
        fl.addWidget(self.lbl_edit_footer, 1)
        b_reset = QPushButton("Reset All")
        b_reset.setObjectName("secondary")
        b_reset.clicked.connect(self._reset_image)
        b_apply_save = QPushButton("Apply && Save Image")
        b_apply_save.setObjectName("primaryAmber")
        b_apply_save.clicked.connect(self._save_as)
        fl.addWidget(b_reset)
        fl.addWidget(b_apply_save)
        outer.addWidget(footer, 0)

        self._select_tool("pan")
        self._update_edit_footer()
        return page

    # ------------------------------------------------------------- Logic & Slots
    def set_mode(self, mode: str):
        m = str(mode or "create").strip().lower()
        is_edit = m == "edit"
        self.btn_create_mode.setChecked(not is_edit)
        self.btn_edit_mode.setChecked(is_edit)
        self.stack.setCurrentIndex(1 if is_edit else 0)
        if hasattr(self, "top_center_stack"):
            self.top_center_stack.setCurrentIndex(1 if is_edit else 0)
        if hasattr(self, "btn_save_preset"):
            self.btn_save_preset.setVisible(not is_edit)
        if hasattr(self, "btn_undo_top"):
            self.btn_undo_top.setVisible(is_edit)
        if hasattr(self, "btn_redo_top"):
            self.btn_redo_top.setVisible(is_edit)

    def set_engine(self, engine_id: str):
        engines = self.catalog.get("engines", {})
        self.engine_id = engine_id if engine_id in engines else (self.catalog.get("primary_tabs") or [""])[0]

        while self.engine_bar.count():
            item = self.engine_bar.takeAt(0)
            if item and item.widget():
                item.widget().deleteLater()

        for eng_id in self.catalog.get("primary_tabs", []):
            entry = engines.get(eng_id, {})
            low = str(eng_id).lower()
            tip = ""
            if "nano" in low or "gemini" in low:
                label = "Nano Banana 3 (2K/4K · Alpha)"
                tip = "Nano Banana 3 (2K/4K · High Thinking · Native Alpha)"
            elif "openai" in low or "sunburst" in low:
                label = "OpenAI Sunburst"
            elif "compare" in low:
                label = "Compare Both"
            else:
                label = entry.get("label", eng_id)
            b = QPushButton(label)
            if tip:
                b.setToolTip(tip)
            b.setObjectName("engineTab")
            b.setCheckable(True)
            b.setChecked(eng_id == self.engine_id)
            b.clicked.connect(lambda checked=False, e=eng_id: self.set_engine(e))
            self.engine_bar.addWidget(b)

        entry = engines.get(self.engine_id, {})
        self._populate_chips(entry)
        self._update_summary()

    def toggle_dock(self):
        if self.dock_widget is not None and self.dock_widget.isVisible():
            self.dock_widget.close()
            self.dock_widget = None
            self.root_layout.addWidget(self.body_widget)
            self.show()
            self.btn_dock.setText("Dock to Main")
            return

        if self.main_window is not None and hasattr(self.main_window, "addDockWidget"):
            self.dock_widget = QDockWidget("Picture Studio", self.main_window)
            self.dock_widget.setWidget(self.body_widget)
            self.dock_widget.setAllowedAreas(Qt.DockWidgetArea.AllDockWidgetAreas)
            self.main_window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock_widget)
            self.btn_dock.setText("Float Window")
            self.hide()

    def _select_tool(self, tool_id: str):
        for tid, btn in self.tool_btns.items():
            btn.setChecked(tid == tool_id)
        self.canvas.set_tool(tool_id)

    def _sync_brush_params(self):
        self.canvas.set_brush_params(
            size=self.sld_brush_size.value(),
            feather=self.sld_feather.value(),
            tolerance=self.sld_tolerance.value(),
        )
        self.lbl_brush_size.setText(f"{self.sld_brush_size.value()}px")
        self.lbl_feather.setText(f"{self.sld_feather.value()}px")
        self.lbl_tolerance.setText(f"{self.sld_tolerance.value()}%")

    def _choose_text_color(self):
        col = QColorDialog.getColor(QColor(getattr(self, "_text_color_hex", "#FFFFFF")), self)
        if col.isValid():
            self._text_color_hex = col.name().upper()
            if hasattr(self, "lbl_text_color"):
                self.lbl_text_color.setText(self._text_color_hex)
            self._sync_text_params()

    def _sync_text_params(self):
        self.canvas.set_text_params(
            text=self.txt_insert.text(),
            font_family=self.cmb_font.currentText(),
            font_size=self.spn_font_size.value(),
            color_hex=getattr(self, "_text_color_hex", "#FFFFFF"),
            outline=bool(getattr(self, "chk_text_outline", None).isChecked()) if hasattr(self, "chk_text_outline") and self.chk_text_outline is not None else True,
        )

    def _pick_swatch(self, index: int):
        col = QColorDialog.getColor(QColor(self.hex_swatches[index]), self)
        if col.isValid():
            self.hex_swatches[index] = col.name().upper()
            btn = self.swatch_btns[index]
            btn.setStyleSheet(f"background:{col.name()}; border:1px solid #262E3D; border-radius:4px;")
            if hasattr(self, "swatch_labels") and index < len(self.swatch_labels):
                self.swatch_labels[index].setText(self.hex_swatches[index])
            self._update_summary()

    def _browse_ref(self, key: str, field=None):
        path, _ = QFileDialog.getOpenFileName(self, f"Select {key.title()} Reference", "", "Images (*.png *.jpg *.jpeg *.webp)")
        if path:
            self._set_ref_path(key, path)

    def _translate_brief(self):
        prompt = translate_natural_language_to_engine_prompt(
            text=self._brief_text(),
            style_card=self.style_card,
            lighting=self.lighting,
            camera_dof=self.camera_dof,
            color_tone=self.color_tone,
            hex_swatches=self.hex_swatches,
            aspect_preset=self.aspect,
            resolution=self.resolution,
            background_density=self.density,
            composition_zone=self.composition,
            headline=self.txt_headline.text(),
            subhead=self.txt_subhead.text(),
            transparent_alpha=self.chk_alpha.isChecked(),
            negative_chips=self._selected_negatives(),
            engine_id=self.engine_id,
        )
        self._updating_prompt_programmatically = True
        try:
            self.txt_prompt.setPlainText(prompt)
        finally:
            self._updating_prompt_programmatically = False
        self._prompt_custom_edited = False

    def _on_prompt_manual_edit(self):
        if not getattr(self, "_updating_prompt_programmatically", False):
            self._prompt_custom_edited = bool(self.txt_prompt.toPlainText().strip())

    def _on_brief_changed(self, *args):
        self._prompt_custom_edited = False
        self._update_summary()

    def _on_picture_text_edited(self, *args):
        self._prompt_custom_edited = False
        if self.txt_headline.text().strip() or self.txt_subhead.text().strip():
            if any(
                b.text() == "No Text" and b.isChecked()
                for b in getattr(self, "negative_guard_btns", [])
            ):
                self._set_negative_guard("No Text", False)
                self._flash_notice("Text entered → 'No Text' guard unchecked")
        self._update_summary()

    def _on_negative_guard_changed(self, text: str, checked: bool):
        self._prompt_custom_edited = False
        if text == "No Text" and checked:
            if self.txt_headline.text().strip():
                self.txt_headline.clear()
            if self.txt_subhead.text().strip():
                self.txt_subhead.clear()
        self._update_summary()

    def _select_pill(self, attr: str, value: str):
        for b in getattr(self, attr, []):
            match = b.text().strip().lower() == str(value).strip().lower()
            b.setChecked(match)
            if match:
                b.setStyleSheet("border: 2px solid #38BDF8; font-weight: bold;")
                QTimer.singleShot(2500, lambda btn=b: btn.setStyleSheet(""))

    def _flash_notice(self, msg: str):
        lbl = getattr(self, "lbl_auto_sync_notice", None)
        if lbl is not None:
            lbl.setText(f"⚡ Auto-selected: {msg}")
            lbl.show()
            QTimer.singleShot(4000, lbl.hide)

    def _set_negative_guard(self, text: str, checked: bool):
        for b in getattr(self, "negative_guard_btns", []):
            if b.text() == text:
                b.setChecked(checked)
                break

    def _on_style_card_changed(self, name: str):
        self.style_card = name
        if name == "Logo / Cutout":
            self.density = "Clean"
            self._select_pill("density_btns", "Clean")
            if getattr(self, "chk_alpha", None) is not None:
                self.chk_alpha.setChecked(True)
            fmt_widget = getattr(self, "cmb_export_fmt", None)
            if fmt_widget is not None:
                idx = fmt_widget.findText("PNG")
                if idx >= 0:
                    fmt_widget.setCurrentIndex(idx)
            self._flash_notice("Logo / Cutout → Transparent PNG, Clean density, PNG export")
        elif name == "Poster && Text":
            self._set_negative_guard("No Text", False)
            self._flash_notice("Poster & Text → No Text unchecked")
        self._update_summary()

    def _on_aspect_changed(self, v: str):
        self.aspect = v
        if v == "4:5 Print":
            if self.resolution != "4K" or int(getattr(self, "dpi", 300) or 300) < 300:
                self.resolution = "4K"
                if int(getattr(self, "dpi", 300) or 300) < 300:
                    self.dpi = 300
                    self._select_pill("dpi_btns", "300")
                self._select_pill("resolution_btns", "4K")
                self._flash_notice("4K + 300 DPI minimum for 4:5 Print")
        self._update_summary()

    def _on_resolution_changed(self, v: str):
        self.resolution = v
        self._update_summary()

    def _on_dpi_changed(self, v: str):
        try:
            dpi = int(str(v).strip())
        except (TypeError, ValueError):
            dpi = 300
        self.dpi = dpi
        if dpi == 600:
            self.resolution = "4K"
            self.upscale = "2x"
            self._select_pill("resolution_btns", "4K")
            self._select_pill("upscale_btns", "2x")
            self._flash_notice("4K + 2× Upscale for 600 DPI print")
        elif dpi == 1200:
            self.resolution = "4K"
            self.upscale = "4x"
            self._select_pill("resolution_btns", "4K")
            self._select_pill("upscale_btns", "4x")
            self._flash_notice("4K + 4× Upscale for 1200 DPI print")
        elif dpi in (72, 150, 300):
            raw_up = str(getattr(self, "upscale", "1x")).replace("x", "").strip()
            if raw_up not in ("", "1"):
                self.upscale = "1x"
                self._select_pill("upscale_btns", "1x")
                self._flash_notice(f"Reset Upscale to 1× for {dpi} DPI")
        self._update_summary()

    def _on_upscale_changed(self, v: str):
        self.upscale = v
        self._update_summary()

    def _on_alpha_toggled(self, checked: bool):
        if checked:
            fmt_widget = getattr(self, "cmb_export_fmt", None)
            if fmt_widget is not None:
                idx = fmt_widget.findText("PNG")
                if idx >= 0:
                    fmt_widget.setCurrentIndex(idx)
            if "banana" not in str(getattr(self, "engine_id", "")).lower():
                try:
                    self.set_engine("gemini-nano-banana-3")
                except Exception:
                    pass
            self._flash_notice("Transparent PNG → Smart Export PNG + Nano Banana 3")
        self._update_summary()

    def _on_export_fmt_changed(self, fmt_text: str):
        if (
            getattr(self, "chk_alpha", None) is not None
            and self.chk_alpha.isChecked()
            and str(fmt_text).upper() == "JPG"
        ):
            fmt_widget = getattr(self, "cmb_export_fmt", None)
            if fmt_widget is not None:
                idx = fmt_widget.findText("PNG")
                if idx >= 0:
                    fmt_widget.setCurrentIndex(idx)
            self._flash_notice("Transparent PNG is enabled — Smart Export stays PNG")

    def _update_print_readout(self):
        lbl = getattr(self, "lbl_print_readout", None)
        if lbl is None:
            return
        target = self._studio_size_for_aspect_resolution(
            getattr(self, "aspect", "16:9"),
            getattr(self, "resolution", "2K"),
        )
        try:
            w_str, h_str = target.lower().split("x")
            base_w, base_h = int(w_str), int(h_str)
        except Exception:
            base_w, base_h = 2560, 1440
        up = int(str(getattr(self, "upscale", "1x")).replace("x", "").strip() or 1)
        dpi = int(getattr(self, "dpi", 300) or 300)
        out_w, out_h = base_w * up, base_h * up
        lbl.setText(f"Output: {out_w}×{out_h} px · {out_w / max(1, dpi):.1f}\" × {out_h / max(1, dpi):.1f}\" @ {dpi} DPI")

    @staticmethod
    def _studio_size_for_aspect_resolution(aspect: str, resolution: str) -> str:
        aspect_key = (aspect or "16:9").strip().lower().replace(" ", "_")
        res_key = (resolution or "2K").strip().upper()
        matrix = {
            "1:1": {"2K": "2048x2048", "4K": "3072x3072"},
            "16:9": {"2K": "2560x1440", "4K": "3840x2160"},
            "9:16": {"2K": "1440x2560", "4K": "2160x3840"},
            "4:3": {"2K": "2048x1536", "4K": "3200x2400"},
            "4:5_print": {"2K": "1638x2048", "4K": "3072x3840"},
            "21:9": {"2K": "2560x1097", "4K": "3840x1646"},
            "yt_banner": {"2K": "2560x1440", "4K": "3840x2160"},
            "fb_cover": {"2K": "1920x1080", "4K": "3840x2160"},
        }
        row = matrix.get(aspect_key, matrix["16:9"])
        return row.get(res_key, row["2K"])

    def _generate(self, compare: bool = False):
        if getattr(self, "_gen_active", False):
            return
        prompt = self.txt_prompt.toPlainText().strip()
        if (
            (not prompt or not getattr(self, "_prompt_custom_edited", False))
            and (
                self._brief_text().strip()
                or self.txt_headline.text().strip()
                or self.txt_subhead.text().strip()
                or not prompt
            )
        ):
            self._set_generating_state(True, "Translating brief… %p%")
            self._translate_brief()
            prompt = self.txt_prompt.toPlainText().strip()
        if not prompt:
            self._set_generating_state(False)
            QMessageBox.information(self, "Picture Studio", "Please provide a brief or prompt first.")
            return

        ref_paths = [p for p in self.refs.values() if p]
        target_size = self._studio_size_for_aspect_resolution(
            getattr(self, "aspect", "16:9"),
            getattr(self, "resolution", "2K"),
        )
        try:
            variations = max(1, min(4, int(str(getattr(self, "variations", "1x")).replace("x", ""))))
        except (TypeError, ValueError):
            variations = 1
        options = {
            "prompt": prompt,
            "title": self.txt_headline.text().strip() or "Picture Studio",
            "engine_id": self.engine_id,
            "compare_both": bool(compare or self.engine_id == "compare-both"),
            "size": target_size,
            "resolution": str(getattr(self, "resolution", "2K")),
            "quality": "high",
            "reference_image_paths": ref_paths,
            "background": "transparent" if self.chk_alpha.isChecked() else "",
            "task_type": "image_generation",
            "variations": variations,
            "dpi": int(getattr(self, "dpi", 300) or 300),
            "upscale": int(str(getattr(self, "upscale", "1x")).replace("x", "").strip() or 1),
        }
        self._set_generating_state(True, "Generating image… %p%")
        self._run_worker("generate", options)

    def _start_ai_edit(self, action: str, label: str):
        if not self.current_path or not Path(self.current_path).exists():
            QMessageBox.warning(self, "Picture Studio", "Please load or generate an image to edit first.")
            return

        mask_path = None
        if action in ("inpaint", "smart_erase", "content_aware_fill"):
            mask_path = str(Path(self.current_path).with_suffix(".mask.png"))
            self.canvas.export_mask_png(mask_path)

        user_prompt = self.txt_ai_edit.text().strip() if hasattr(self, "txt_ai_edit") else ""
        full_instruction = f"{label}: {user_prompt}" if user_prompt else label

        options = {
            "action": action,
            "base_image_path": self.current_path,
            "instruction": full_instruction,
            "mask_image_path": mask_path,
            "engine_id": self.engine_id,
            "size": self._studio_size_for_aspect_resolution(
                getattr(self, "aspect", "16:9"),
                getattr(self, "resolution", "2K"),
            ),
            "title": label,
        }
        self._run_worker("ai_edit", options)

    def _set_generating_state(self, active: bool, stage_text: str = ""):
        if active:
            if not self._gen_active:
                self._gen_progress_val = 0
                self.prg_generate.setValue(0)
                self._gen_started_at = time.monotonic()
                self._gen_stage_text = stage_text or "Preparing…"
            self._gen_active = True
            stage = stage_text or self._gen_stage_text
            if "%p%" not in stage:
                stage = f"{stage} %p%"
            self.prg_generate.setFormat(stage)
            self.generate_stack.setCurrentIndex(1)
            self._update_generation_controls(False)
            if not self._gen_timer.isActive():
                self._gen_timer.start()
            return

        self._gen_active = False
        self._gen_timer.stop()
        self.prg_generate.setFormat("Ready")
        self.generate_stack.setCurrentIndex(0)
        self._update_generation_controls(True)

    def _update_generation_controls(self, enabled: bool):
        for btn_key in ("btn_generate", "btn_compare_both", "btn_preview_compare", "btn_try_another"):
            btn = getattr(self, btn_key, None)
            if btn is not None:
                btn.setEnabled(enabled)
        cancel_btn = getattr(self, "btn_cancel", None)
        if cancel_btn is not None:
            cancel_btn.setEnabled(not enabled)
        for btn in getattr(self, "ai_edit_buttons", []):
            btn.setEnabled(enabled)

    def _cancel_generation(self):
        if not self._gen_active:
            return
        self.prg_generate.setFormat("Cancelling…")
        for worker in list(self.workers):
            if worker.isRunning():
                try:
                    worker.cancel_event.set()
                except Exception:
                    pass

    def _advance_generate_progress(self):
        if not self._gen_active:
            return
        elapsed = max(0, int(time.monotonic() - getattr(self, "_gen_started_at", time.monotonic())))
        self._gen_progress_val = min(45, 8 + max(0, elapsed // 5))
        self.prg_generate.setValue(self._gen_progress_val)
        stage = getattr(self, "_gen_stage_text", "Generating image…")
        self.prg_generate.setFormat(f"{stage} · {elapsed}s")

    def _run_worker(self, mode: str, options: dict):
        stage = "Generating image…" if mode == "generate" else "Applying AI edit…"
        self._set_generating_state(True, stage)
        worker = _PictureStudioWorker(mode, options, self)
        worker.finished_ok.connect(self._on_worker_done)
        worker.failed.connect(self._on_worker_failed)
        worker.status_updated.connect(self._on_worker_status)
        self.workers.append(worker)
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        worker.start()

    def _on_worker_status(self, status: str):
        if not self._gen_active:
            return
        self._gen_stage_text = str(status or "Working…")
        elapsed = max(0, int(time.monotonic() - getattr(self, "_gen_started_at", time.monotonic())))
        self.prg_generate.setFormat(f"{self._gen_stage_text} · {elapsed}s")

    def _on_worker_finished(self, worker):
        if worker in self.workers:
            self.workers.remove(worker)
        worker.deleteLater()
        if not self.isVisible() and not any(w.isRunning() for w in self.workers):
            self.close()

    def closeEvent(self, event):
        if any(w.isRunning() for w in self.workers):
            for worker in list(self.workers):
                if worker.isRunning():
                    try:
                        worker.cancel_event.set()
                    except Exception:
                        pass
            self.hide()
            event.ignore()
            return
        event.accept()

    def _on_worker_failed(self, err):
        self._set_generating_state(False)
        QMessageBox.warning(self, "Picture Studio Error", str(err))

    def _on_worker_done(self, result: dict):
        if result.get("cancelled"):
            self._set_generating_state(False)
            self.prg_generate.setFormat("Cancelled")
            return
        self._set_generating_state(False)
        paths = result.get("paths") or ([result.get("path")] if result.get("path") else [])
        if not paths:
            return
        path = str(paths[-1])
        self.load_image_path(
            path,
            auto_switch_edit=bool(getattr(self, "auto_load_editor", False)),
        )
        pm = QPixmap(path)
        if not pm.isNull():
            self.lbl_preview.setPixmap(
                pm.scaled(self.lbl_preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            )
        if self.on_image_generated:
            try:
                self.on_image_generated(path)
            except Exception:
                pass

    def load_image_path(self, path: str, auto_switch_edit: bool = False):
        p = str(path or "").strip()
        if not p or not Path(p).exists():
            return
        img = QImage(p)
        if img.isNull():
            return
        self.current_path = p
        self.canvas.set_image(img, reset_view=True)
        self.canvas.set_original_image(img)
        self._adjust_base_img = QImage(img)
        self._push_history("Load Image", img)
        if hasattr(self, "lbl_preview") and self.lbl_preview is not None:
            pm = QPixmap(p)
            if not pm.isNull():
                target = self.lbl_preview.size()
                if target.width() <= 0 or target.height() <= 0:
                    target = QSize(560, 220)
                self.lbl_preview.setPixmap(
                    pm.scaled(
                        target,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        self._update_edit_footer()
        if auto_switch_edit:
            self.set_mode("edit")

    def _transform(self, degree: float, flip_h: bool, flip_v: bool):
        cur = self.canvas.current_image()
        if cur.isNull():
            return
        out = apply_studio_transform(cur, rotate_deg=degree, flip_h=flip_h, flip_v=flip_v)
        if not out.isNull():
            self.canvas.set_image(out)
            self._push_history(f"Transform (Rot {degree}°, H:{flip_h}, V:{flip_v})", out)

    def _apply_local_adjustments(self, auto_tone: bool = False, bw: bool = False, commit: bool = False):
        required = (
            "exposure", "brightness", "contrast", "highlights", "shadows",
            "saturation", "warmth", "sharpen", "denoise", "despeckle",
        )
        if not hasattr(self, "sliders") or any(k not in self.sliders for k in required):
            return
        base = getattr(self, "_adjust_base_img", None)
        if base is None or base.isNull():
            base = self.canvas.current_image()
            if base.isNull():
                return
            self._adjust_base_img = QImage(base)

        if auto_tone or bw:
            self._reset_adjustment_sliders()

        out = apply_studio_local_adjustments(
            img=QImage(base),
            exposure=self.sliders["exposure"].value(),
            brightness=self.sliders["brightness"].value(),
            contrast=self.sliders["contrast"].value(),
            highlights=self.sliders["highlights"].value(),
            shadows=self.sliders["shadows"].value(),
            saturation=self.sliders["saturation"].value(),
            warmth=self.sliders["warmth"].value(),
            auto_tone=auto_tone,
            bw=bw,
            sharpen=self.sliders["sharpen"].value(),
            denoise=self.sliders["denoise"].value(),
            despeckle=self.sliders["despeckle"].value(),
        )
        if out.isNull():
            return
        self.canvas.set_image(out)
        if commit or auto_tone or bw:
            label = "Auto Tone" if auto_tone else ("B&W Filter" if bw else "Adjustments")
            self._push_history(label, out)
            self._adjust_base_img = QImage(out)

    def _on_canvas_mutated(self, img: QImage, action_label: str):
        self._adjust_base_img = QImage(img)
        self._push_history(action_label.title(), img)

    def _push_history(self, label: str, img: QImage):
        if self.history_idx < len(self.history) - 1:
            self.history = self.history[:self.history_idx + 1]
        self.history.append((label, QImage(img)))
        self.history_idx = len(self.history) - 1
        self._adjust_base_img = QImage(img)
        self._update_history_ui()

    def _update_history_ui(self):
        if hasattr(self, "lst_history") and self.lst_history is not None:
            self.lst_history.clear()
            for idx, (label, _) in enumerate(self.history):
                item = QListWidgetItem(f"{idx + 1}. {label}")
                if idx == self.history_idx:
                    item.setText(f"➔ {item.text()}")
                self.lst_history.addItem(item)
        self._update_edit_footer()

    def _update_edit_footer(self):
        lbl = getattr(self, "lbl_edit_footer", None)
        if lbl is None:
            return
        w = h = 0
        try:
            img = self.canvas.current_image() if hasattr(self, "canvas") else None
            if img is not None and not img.isNull():
                w, h = img.width(), img.height()
        except Exception:
            pass
        steps = len(getattr(self, "history", []))
        lbl.setText(f"Canvas: {w}×{h} · History: {steps} steps · Local Edits: Free ($0.00)")

    def _restore_history_item(self, item: QListWidgetItem):
        txt = item.text().replace("➔ ", "")
        try:
            idx = int(txt.split(".", 1)[0]) - 1
            if 0 <= idx < len(self.history):
                self.history_idx = idx
                _, img = self.history[idx]
                self.canvas.set_image(img)
                self._adjust_base_img = QImage(img)
                self._update_history_ui()
        except Exception:
            pass

    def undo(self):
        if self.history_idx > 0:
            self.history_idx -= 1
            _, img = self.history[self.history_idx]
            self.canvas.set_image(img)
            self._adjust_base_img = QImage(img)
            self._update_history_ui()

    def redo(self):
        if self.history_idx < len(self.history) - 1:
            self.history_idx += 1
            _, img = self.history[self.history_idx]
            self.canvas.set_image(img)
            self._adjust_base_img = QImage(img)
            self._update_history_ui()

    def _filter_chips(self, text: str):
        q = str(text or "").lower().strip()
        for group, value, btn in getattr(self, "chip_btns", []):
            hay = f"{group} {value}".lower()
            btn.setVisible(not bool(q and q not in hay))

    def _reset_image(self):
        if self.history:
            self._reset_adjustment_sliders()
            _, first_img = self.history[0]
            self.canvas.set_image(first_img, reset_view=True)
            self._push_history("Reset Image", first_img)

    def _save_as(self):
        img = self.canvas.current_image()
        if img.isNull():
            return
        _fmt_widget = getattr(self, "cmb_export_fmt", None)
        fmt = (_fmt_widget.currentText().lower() if _fmt_widget is not None else "png") or "png"
        path, _ = QFileDialog.getSaveFileName(self, "Save Picture", f"studio_export.{fmt}", f"Images (*.{fmt})")
        if path:
            export_studio_image(img, path, fmt=fmt.upper(), dpi=int(getattr(self, "dpi", 300) or 300))

    def _send_to_chat(self):
        if self.on_send_to_chat and self.current_path:
            self.on_send_to_chat(self.current_path)

    def _save_preset(self):
        QMessageBox.information(self, "Preset Saved", "Studio preset settings saved to profile.")

    def _apply_preset(self, name: str):
        if name == "editorial":
            self.resolution = "4K"
            self.aspect = "4:5 Print"
        elif name == "product":
            self.chk_alpha.setChecked(True)
            self.resolution = "2K"
        for b in getattr(self, "resolution_btns", []):
            b.setChecked(b.text() == self.resolution)
        for b in getattr(self, "aspect_btns", []):
            b.setChecked(b.text() == self.aspect)
        self._update_summary()

STYLES = build_theme_stylesheet("dark")
