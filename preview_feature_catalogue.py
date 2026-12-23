"""Generate a standalone local HTML preview of the redesigned Fairybread feature catalogue.

Reads the live feature list from ``docs/index.html`` when available (falling back to
illustrative sample content otherwise), renders a self-contained offline HTML preview
in a temporary directory, and opens it in the default web browser without modifying
any published website files.
"""

from __future__ import annotations

import argparse
import html
from html.parser import HTMLParser
from pathlib import Path
import re
import tempfile
import webbrowser

VERSION_RE = re.compile(r"\bv\d+\.\d+[a-z0-9._-]*\b", re.IGNORECASE)
LEADING_NUMBER_RE = re.compile(r"^\d+\.\s*")

# Curated plain-English framing paired 1-to-1 with the 7 feature sections in docs/index.html.
CATEGORIES: tuple[tuple[str, str, str, str, str], ...] = (
    (
        "multi-ai",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<circle cx="6" cy="6" r="2.5"/><circle cx="18" cy="6" r="2.5"/>'
            '<circle cx="12" cy="18" r="2.5"/><path d="M8.2 7.2 10.6 15.8"/>'
            '<path d="M15.8 7.2 13.4 15.8"/><path d="M8.5 6h7"/></svg>'
        ),
        "Multi-AI Team & Smart Routing",
        "#58a6ff",
        "Run direct API keys, OpenRouter, and free offline local models side by side with peer critique, durable recovery, and live spend tracking.",
    ),
    (
        "workspace",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<rect x="3" y="4" width="18" height="16" rx="2.5"/>'
            '<path d="M9 4v16"/><path d="M13 9h5"/><path d="M13 13h5"/></svg>'
        ),
        "Workspace, Tabs & Guided Help",
        "#38bdf8",
        "Parallel background tabs, crisp bundled reading typography, status-grouped projects, and built-in non-modal F1 help.",
    ),
    (
        "media",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<rect x="3" y="4" width="18" height="16" rx="2.5"/>'
            '<circle cx="8.5" cy="9.5" r="1.8"/><path d="m21 15-4.5-4.5L7 20"/></svg>'
        ),
        "Graphics Studio, Docs & Live Radar",
        "#f472b6",
        "Create flagship images, drop 512 MB PDFs or 8-hour audio recordings, and view inline live RainViewer weather radar cards.",
    ),
    (
        "voice",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<rect x="9" y="3" width="6" height="11" rx="3"/>'
            '<path d="M5 11a7 7 0 0 0 14 0"/><path d="M12 18v3"/><path d="M8.5 21h7"/></svg>'
        ),
        "Voice Mode & 60 FPS 3D Avatars",
        "#c084fc",
        "Low-latency two-agent voice conversations across 10 speech engines with hands-free modes, custom stop phrases, and reactive avatars.",
    ),
    (
        "tools",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M14.7 6.3a4 4 0 0 0-5.4 5.4l-6 6a1.5 1.5 0 0 0 2.1 2.1l6-6a4 4 0 0 0 5.4-5.4l-2.6 2.6-2.1-2.1 2.6-2.6Z"/></svg>'
        ),
        "Tools, Connectors, Schedules & MCP",
        "#34d399",
        "Auto-loaded local tools, exhaustive email & home-media connectors, background scheduled jobs, and two-way MCP server integration.",
    ),
    (
        "security",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="M12 3 5 6v6c0 4.5 3 7.9 7 9 4-1.1 7-4.5 7-9V6l-7-3Z"/>'
            '<path d="m9.5 12 1.8 1.8 3.5-3.6"/></svg>'
        ),
        "Local Vault, Memory & Portable Backup",
        "#fbbf24",
        "Windows DPAPI + AES-256 encrypted secrets, $0.00 local SQLite FTS5 memory recall, persistent FAIRYBREAD.md rules, and guided rescue.",
    ),
    (
        "modding",
        (
            '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
            'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            '<path d="m12 3 1.9 4.6L18.5 9l-4.6 1.9L12 15.5l-1.9-4.6L5.5 9l4.6-1.4L12 3Z"/>'
            '<path d="m18.5 15.5.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9.9-2.1Z"/></svg>'
        ),
        "Source-Visible Modding, Autopatch & Skins",
        "#fb7185",
        "Inspect shipped Python source, run sandboxed multi-AI self-patches with hot-reboot rollback, and customize 3-zone .fbskin themes.",
    ),
)

OVERFLOW_ICON = (
    '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<rect x="4" y="4" width="7" height="7" rx="1.5"/>'
    '<rect x="13" y="4" width="7" height="7" rx="1.5"/>'
    '<rect x="4" y="13" width="7" height="7" rx="1.5"/>'
    '<rect x="13" y="13" width="7" height="7" rx="1.5"/></svg>'
)
OVERFLOW_ACCENTS: tuple[str, ...] = ("#60a5fa", "#a78bfa", "#2dd4bf", "#f59e0b")

SAMPLE_FEATURES: list[tuple[str, list[tuple[str, str]]]] = [
    (
        "1. Multi-AI Team, OpenRouter, Dual-Gear Coding & Orchestration",
        [
            (
                "Direct BYO API Keys + OpenRouter Hub",
                "Run OpenAI, Gemini, DeepSeek, Claude, Mistral, Groq, Qwen, Cohere, Cerebras, OpenRouter, and local Ollama / LM Studio models side by side.",
            ),
            (
                "Consumer-First Durable Job Recovery",
                "Mid-stream checkpoint reconnect, Waiting Jobs credit recovery, and a crash-proof Parked Work Library with 1-click Resubmit.",
            ),
            (
                "3-Layer Live Spend & Billing Ledger",
                "Real-time per-provider token, image, and Voice Mode dollar tickers per conversation, per cycle, and cumulatively.",
            ),
        ],
    ),
    (
        "2. Workspace, Typography, Parallel Multi-Tab & First-Time Guides",
        [
            (
                "True Parallel Multi-Tab Execution",
                "Switch chats or open new conversations while background jobs keep running cleanly in parallel.",
            ),
            (
                "First-Time Guides & Searchable Non-Modal Help (F1)",
                "Resizable offline User Guide, Drawing Pictures Handbook, and Guided Setup Wizard.",
            ),
        ],
    ),
    (
        "3. Flagship Graphics Studio, Video & Live Weather Radar",
        [
            (
                "Flagship-First Image Studio",
                "Generate high-resolution artwork via GPT-Image, Google Nano Banana, or local ComfyUI / SD WebUI.",
            ),
            (
                "Unlimited Local Images, 512 MB PDFs & 8-Hour Audio",
                "Drop large PDFs and long recordings with SHA-256 cached transcription.",
            ),
        ],
    ),
    (
        "4. Next-Gen Voice Mode, Two-Agent Fine-Tuning & 3D Avatar Stage",
        [
            (
                "Ultra-Fast Streaming Voice Pipeline",
                "Warm PCM streaming, two-agent reasoning + speaking controls, and 60 FPS reactive 3D/portrait avatars across 10 TTS engines.",
            ),
        ],
    ),
    (
        "5. Auto-Loaded Tool Registry, Automations & Two-Way MCP Plugins",
        [
            (
                "Built-In Tools, Schedules & Two-Way MCP",
                "Auto-loaded inspection tools, recurring background automations, and inbound/outbound MCP tool servers.",
            ),
        ],
    ),
    (
        "6. Security, Backup, Move Folders & Rescue",
        [
            (
                "AES-256-GCM + Windows DPAPI & $0.00 Memory Palace",
                "Hardware-backed local key encryption, portable encrypted backups, and local SQLite FTS5 recall at zero token cost.",
            ),
        ],
    ),
    (
        "7. Experimental Mode, Self-Patching, Personal Modding & Themes",
        [
            (
                "Source-Visible Autopatch & Winamp-Grade .fbskin Themes",
                "Approval-gated sandbox self-patching with hot-reboot watchdog plus 18 themes and 3-zone background dimming.",
            ),
        ],
    ),
]


def _clean_space(value: str) -> str:
    """Collapse runs of whitespace into single spaces."""
    return re.sub(r"\s+", " ", value).strip()


class FeatureParser(HTMLParser):
    """Extract version metadata and grouped feature bullets from ``#tab-features``."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.section_depth = 0
        self.seen_h3 = False
        self.in_heading = False
        self.heading_parts: list[str] = []
        self.in_h3 = False
        self.h3_parts: list[str] = []
        self.in_item = False
        self.label_parts: list[str] = []
        self.body_parts: list[str] = []
        self.strong_depth = 0
        self.capturing_label = False
        self.label_done = False
        self.version = ""
        self.groups: list[tuple[str, list[tuple[str, str]]]] = []
        self.current_group: tuple[str, list[tuple[str, str]]] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)
        if tag == "section":
            if self.section_depth == 0 and attr_map.get("id") == "tab-features":
                self.section_depth = 1
            elif self.section_depth > 0:
                self.section_depth += 1
            return

        if self.section_depth <= 0:
            return

        if tag in ("h1", "h2") and not self.seen_h3:
            self.in_heading = True
            self.heading_parts = []
        elif tag == "h3":
            if self.in_item:
                self._flush_item()
            self.seen_h3 = True
            self.in_h3 = True
            self.h3_parts = []
        elif tag == "li" and self.current_group is not None:
            if self.in_item:
                self._flush_item()
            self.in_item = True
            self.label_parts = []
            self.body_parts = []
            self.strong_depth = 0
            self.capturing_label = False
            self.label_done = False
        elif tag == "strong" and self.in_item:
            if not self.label_done and not "".join(self.body_parts).strip():
                self.capturing_label = True
                self.strong_depth = 1
            elif self.capturing_label:
                self.strong_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if self.section_depth <= 0:
            return

        if tag == "section":
            if self.in_item:
                self._flush_item()
            self.section_depth -= 1
            return

        if tag in ("h1", "h2") and self.in_heading:
            self.in_heading = False
            heading_text = _clean_space("".join(self.heading_parts))
            match = VERSION_RE.search(heading_text)
            if match and not self.version:
                self.version = match.group(0)
        elif tag == "h3" and self.in_h3:
            self.in_h3 = False
            title = _clean_space("".join(self.h3_parts))
            if title:
                self.current_group = (title, [])
                self.groups.append(self.current_group)
        elif tag == "strong" and self.in_item and self.capturing_label:
            self.strong_depth -= 1
            if self.strong_depth <= 0:
                self.strong_depth = 0
                self.capturing_label = False
                self.label_done = True
        elif tag == "li" and self.in_item:
            self._flush_item()

    def handle_data(self, data: str) -> None:
        if self.section_depth <= 0:
            return
        if self.in_heading:
            self.heading_parts.append(data)
        elif self.in_h3:
            self.h3_parts.append(data)
        elif self.in_item:
            if self.capturing_label:
                self.label_parts.append(data)
            else:
                self.body_parts.append(data)

    def _flush_item(self) -> None:
        if not self.in_item or self.current_group is None:
            self.in_item = False
            return
        label = _clean_space("".join(self.label_parts)).rstrip(":").strip()
        body = _clean_space("".join(self.body_parts)).lstrip(":-–— ").strip()
        if not label and body:
            if ":" in body:
                head, _, tail = body.partition(":")
                label = head.strip()
                body = tail.strip()
            else:
                label, body = body, ""
        if label:
            self.current_group[1].append((label, body))
        self.in_item = False
        self.capturing_label = False
        self.strong_depth = 0


def parse_features_html(raw_html: str) -> tuple[list[tuple[str, list[tuple[str, str]]]], str]:
    """Parse ``#tab-features`` from ``docs/index.html`` markup."""
    parser = FeatureParser()
    parser.feed(raw_html)
    parser.close()
    groups = [(title, rows) for title, rows in parser.groups if rows]
    return groups, parser.version


def _candidate_sources(explicit_source: Path | None) -> list[Path]:
    if explicit_source is not None:
        return [explicit_source]
    here = Path(__file__).resolve().parent
    return [
        here / "docs" / "index.html",
        Path.cwd() / "docs" / "index.html",
        here.parent / "Palace_Live" / "docs" / "index.html",
        Path(r"C:\Palace_Live\docs\index.html"),
    ]


def load_features(
    explicit_source: Path | None = None,
) -> tuple[list[tuple[str, list[tuple[str, str]]]], str, Path | None]:
    """Load real website features from ``docs/index.html``, or return sample content."""
    if explicit_source is not None and not explicit_source.is_file():
        raise ValueError(f"Source file not found: {explicit_source}")

    for candidate in _candidate_sources(explicit_source):
        if candidate.is_file():
            raw_html = candidate.read_text(encoding="utf-8")
            groups, version = parse_features_html(raw_html)
            if groups:
                return groups, version, candidate
            if explicit_source is not None:
                raise ValueError(f"No #tab-features items found in: {candidate}")

    return SAMPLE_FEATURES, "v0.98b", None


def _category_meta(index: int, original_heading: str, item_count: int) -> tuple[str, str, str, str, str]:
    """Return ``(slug, icon_svg, friendly_title, accent_hex, summary)`` safely for any group index."""
    clean_heading = LEADING_NUMBER_RE.sub("", original_heading).strip() or f"Category {index + 1}"
    if index < len(CATEGORIES):
        return CATEGORIES[index]
    slug = f"category-{index + 1}"
    accent = OVERFLOW_ACCENTS[index % len(OVERFLOW_ACCENTS)]
    noun = "capability" if item_count == 1 else "capabilities"
    summary = f"Explore {item_count} built-in {noun} in {clean_heading}."
    return slug, OVERFLOW_ICON, clean_heading, accent, summary


def render_catalogue(groups: list[tuple[str, list[tuple[str, str]]]]) -> tuple[str, str]:
    """Render filter buttons and bento category cards."""
    filter_parts: list[str] = []
    card_parts: list[str] = []

    for index, (original_heading, rows) in enumerate(groups):
        slug, icon_svg, friendly_title, accent, summary = _category_meta(
            index, original_heading, len(rows)
        )
        escaped_slug = html.escape(slug, quote=True)
        escaped_title = html.escape(friendly_title)
        escaped_original = html.escape(original_heading)
        escaped_summary = html.escape(summary)
        escaped_accent = html.escape(accent, quote=True)
        count_label = f"{len(rows)} feature" if len(rows) == 1 else f"{len(rows)} features"

        filter_parts.append(
            f'<button type="button" class="filter" data-category="{escaped_slug}" '
            f'aria-pressed="false" style="--accent:{escaped_accent}">'
            f'<span class="filter-dot" aria-hidden="true"></span>'
            f"{escaped_title}"
            f'<span class="filter-count">{len(rows)}</span>'
            f"</button>"
        )

        feature_items: list[str] = []
        for feat_label, feat_body in rows:
            escaped_feat_label = html.escape(feat_label)
            body_html = f"<p>{html.escape(feat_body)}</p>" if feat_body else ""
            feature_items.append(
                '<li class="feature">'
                '<div class="feature-bullet" aria-hidden="true"></div>'
                '<div class="feature-copy">'
                f"<h3>{escaped_feat_label}</h3>"
                f"{body_html}"
                "</div>"
                "</li>"
            )

        open_attr = " open" if index < 2 else ""
        card_parts.append(
            f'<article class="card" data-category="{escaped_slug}" style="--accent:{escaped_accent}">'
            '<div class="card-head">'
            f'<div class="card-icon">{icon_svg}</div>'
            '<div class="card-title-wrap">'
            '<div class="card-meta">'
            f'<span class="original">{escaped_original}</span>'
            f'<span class="count">{count_label}</span>'
            "</div>"
            f"<h2>{escaped_title}</h2>"
            f'<p class="summary">{escaped_summary}</p>'
            "</div>"
            "</div>"
            f"<details{open_attr}>"
            '<summary><span class="summary-open">Show capabilities</span>'
            '<span class="summary-close">Hide capabilities</span></summary>'
            f'<ul class="feature-list">{"".join(feature_items)}</ul>'
            "</details>"
            "</article>"
        )

    return "\n    ".join(filter_parts), "\n    ".join(card_parts)


PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Fairybread Feature Catalogue — Design Preview</title>
<style>
:root {
  --bg: #0b0e14;
  --bg-elevated: #12161f;
  --bg-card: #151b26;
  --bg-hover: #1b2332;
  --border: #263042;
  --text: #f0f6fc;
  --text-secondary: #b1bac4;
  --text-muted: #7d8590;
  --blue: #58a6ff;
  --pink: #ec4899;
  --amber: #f59e0b;
  --green: #2ea043;
}
*, *::before, *::after { box-sizing: border-box; }
body {
  margin: 0;
  background:
    radial-gradient(900px 420px at 12% -5%, rgba(88, 166, 255, 0.13), transparent 65%),
    radial-gradient(800px 380px at 88% 0%, rgba(236, 72, 153, 0.10), transparent 60%),
    var(--bg);
  color: var(--text);
  font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif;
  line-height: 1.5;
  -webkit-font-smoothing: antialiased;
}
.preview-banner {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 22px;
  background: rgba(11, 14, 20, 0.88);
  backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}
.banner-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.preview-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  background: rgba(46, 160, 67, 0.16);
  border: 1px solid rgba(46, 160, 67, 0.45);
  color: #7ee787;
  font-weight: 700;
  font-size: 11.5px;
  letter-spacing: 0.02em;
}
.banner-note { color: var(--text-secondary); }
main {
  max-width: 1280px;
  margin: 0 auto;
  padding: 28px 20px 64px;
}
.hero {
  display: grid;
  grid-template-columns: 1.3fr 0.7fr;
  gap: 24px;
  align-items: center;
  padding: 30px 32px;
  border-radius: 18px;
  background: radial-gradient(circle at top right, #1d263b, #12161f 68%);
  border: 1px solid var(--border);
  box-shadow: 0 18px 40px rgba(0, 0, 0, 0.38);
}
@media (max-width: 860px) {
  .hero { grid-template-columns: 1fr; padding: 24px 20px; }
}
.eyebrow {
  display: inline-block;
  padding: 4px 12px;
  border-radius: 999px;
  background: #132238;
  border: 1px solid #2b4c7e;
  color: var(--blue);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.03em;
  text-transform: uppercase;
  margin-bottom: 12px;
}
.hero h1 {
  margin: 0 0 12px;
  font-size: clamp(28px, 4vw, 40px);
  line-height: 1.15;
  letter-spacing: -0.02em;
}
.gradient {
  background: linear-gradient(90deg, var(--blue), var(--pink), var(--amber));
  -webkit-background-clip: text;
  background-clip: text;
  -webkit-text-fill-color: transparent;
}
.lead {
  margin: 0;
  max-width: 62ch;
  color: var(--text-secondary);
  font-size: 15.5px;
}
.stats {
  display: grid;
  grid-template-columns: repeat(2, minmax(120px, 1fr));
  gap: 14px;
}
.stat {
  padding: 18px 16px;
  border-radius: 14px;
  background: rgba(11, 14, 20, 0.65);
  border: 1px solid var(--border);
  text-align: center;
}
.stat b {
  display: block;
  font-size: 32px;
  line-height: 1.1;
  color: var(--text);
}
.stat span {
  font-size: 12.5px;
  color: var(--text-muted);
  text-transform: uppercase;
  letter-spacing: 0.05em;
}
.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
  margin-top: 22px;
}
.search {
  flex: 1 1 320px;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 10px 14px;
  border-radius: 11px;
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.search:focus-within {
  border-color: var(--blue);
  box-shadow: 0 0 0 3px rgba(88, 166, 255, 0.16);
}
.search svg {
  width: 18px;
  height: 18px;
  color: var(--text-muted);
  flex-shrink: 0;
}
.search input {
  width: 100%;
  border: 0;
  outline: none;
  background: transparent;
  color: var(--text);
  font-size: 14.5px;
}
.search input::placeholder { color: var(--text-muted); }
.search kbd {
  padding: 2px 7px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-muted);
  font-size: 11.5px;
  font-family: inherit;
}
.action-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.action {
  padding: 9px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  background: var(--bg-card);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease;
}
.action:hover, .action[aria-pressed="true"] {
  border-color: var(--blue);
  color: var(--text);
  background: var(--bg-hover);
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 14px;
}
.filter {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 13px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--bg-elevated);
  color: var(--text-secondary);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  transition: all 0.15s ease;
}
.filter:hover {
  border-color: var(--accent, var(--blue));
  color: var(--text);
}
.filter[aria-pressed="true"] {
  background: rgba(88, 166, 255, 0.15);
  border-color: var(--accent, var(--blue));
  color: var(--text);
  box-shadow: inset 0 0 0 1px var(--accent, var(--blue));
}
.filter-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent, var(--blue));
}
.filter-count {
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.07);
  color: var(--text-muted);
  font-size: 11.5px;
}
.result-line {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin: 18px 2px 14px;
  font-size: 13px;
  color: var(--text-muted);
}
#reset {
  border: 0;
  background: none;
  color: var(--blue);
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
}
#reset:hover { text-decoration: underline; }
.grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 18px;
  align-items: start;
}
.grid.single, .grid.compact {
  grid-template-columns: 1fr;
}
@media (max-width: 960px) {
  .grid { grid-template-columns: 1fr; }
}
.card {
  position: relative;
  border-radius: 16px;
  background: var(--bg-card);
  border: 1px solid var(--border);
  border-top: 3px solid var(--accent, var(--blue));
  padding: 22px;
  box-shadow: 0 10px 26px rgba(0, 0, 0, 0.24);
}
.card[hidden], .feature[hidden] { display: none !important; }
.card-head {
  display: flex;
  align-items: flex-start;
  gap: 15px;
}
.card-icon {
  width: 44px;
  height: 44px;
  border-radius: 12px;
  display: grid;
  place-items: center;
  flex-shrink: 0;
  background: rgba(255, 255, 255, 0.04);
  border: 1px solid rgba(255, 255, 255, 0.09);
  color: var(--accent, var(--blue));
}
.card-icon svg { width: 22px; height: 22px; }
.card-title-wrap { flex: 1; min-width: 0; }
.card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}
.original {
  font-size: 11.5px;
  color: var(--text-muted);
}
.count {
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.06);
  color: var(--text-secondary);
  font-size: 11.5px;
  font-weight: 600;
}
.card h2 {
  margin: 0 0 6px;
  font-size: 19px;
  line-height: 1.25;
}
.summary {
  margin: 0;
  color: var(--text-secondary);
  font-size: 13.8px;
}
details {
  margin-top: 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.07);
  padding-top: 12px;
}
summary {
  list-style: none;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  color: var(--accent, var(--blue));
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  user-select: none;
}
summary::-webkit-details-marker { display: none; }
summary::after {
  content: "▾";
  transition: transform 0.15s ease;
}
details[open] summary::after { transform: rotate(180deg); }
details[open] .summary-open { display: none; }
details:not([open]) .summary-close { display: none; }
.feature-list {
  list-style: none;
  margin: 14px 0 0;
  padding: 0;
  display: grid;
  gap: 11px;
}
.grid.compact .feature-list {
  grid-template-columns: repeat(auto-fill, minmax(340px, 1fr));
  gap: 10px;
}
.feature {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 12px 14px;
  border-radius: 11px;
  background: rgba(11, 14, 20, 0.55);
  border: 1px solid rgba(255, 255, 255, 0.06);
}
.feature-bullet {
  width: 7px;
  height: 7px;
  margin-top: 7px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--accent, var(--blue));
}
.feature-copy h3 {
  margin: 0;
  font-size: 14px;
  line-height: 1.35;
  color: var(--text);
}
.feature-copy p {
  margin: 4px 0 0;
  font-size: 13px;
  line-height: 1.48;
  color: var(--text-secondary);
}
.grid.compact .feature-copy p {
  font-size: 12.5px;
}
#empty {
  text-align: center;
  padding: 44px 20px;
  border-radius: 16px;
  background: var(--bg-card);
  border: 1px dashed var(--border);
}
#empty h2 { margin: 0 0 6px; font-size: 19px; }
#empty p { margin: 0 0 16px; color: var(--text-secondary); font-size: 14px; }
footer {
  max-width: 1280px;
  margin: 0 auto;
  padding: 18px 20px 38px;
  border-top: 1px solid var(--border);
  color: var(--text-muted);
  font-size: 12.5px;
  text-align: center;
}
@media print {
  .preview-banner, .toolbar, .filters, #reset, summary { display: none !important; }
  body { background: #ffffff; color: #111827; }
  .hero, .card, .feature, .stat {
    background: #ffffff !important;
    color: #111827 !important;
    border-color: #d1d5db !important;
    box-shadow: none !important;
  }
  .lead, .summary, .feature-copy p, .original { color: #374151 !important; }
  .grid { grid-template-columns: 1fr !important; }
}
</style>
</head>
<body>
<header class="preview-banner">
  <div class="banner-left">
    <span class="preview-pill">● LOCAL DESIGN PREVIEW</span>
    <span class="banner-note">@@SOURCE_BADGE@@ — Safe temporary preview; your live <code>docs/index.html</code> is untouched.</span>
  </div>
  <div class="action-group" role="group" aria-label="Layout density">
    <button class="action" id="view-cards" type="button" aria-pressed="true">2-Column Bento Cards</button>
    <button class="action" id="view-compact" type="button" aria-pressed="false">Full-Width Scannable Grid</button>
  </div>
</header>
<main>
  <section class="hero" aria-labelledby="headline">
    <div>
      <div class="eyebrow">@@EYEBROW@@</div>
      <h1 id="headline">Everything <span class="gradient">Fairybread can do.</span></h1>
      <p class="lead">Instead of one long wall of technical bullet points, capabilities are grouped into scannable cards with plain-English summaries, instant search, and expandable specifications.</p>
    </div>
    <div class="stats">
      <div class="stat"><b>@@TOTAL@@</b><span>Capabilities</span></div>
      <div class="stat"><b>@@GROUPS@@</b><span>Categories</span></div>
    </div>
  </section>

  <div class="toolbar">
    <label class="search">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
        <circle cx="10.5" cy="10.5" r="7.5"></circle><path d="m16 16 5 5"></path>
      </svg>
      <input id="search" type="search" aria-label="Search all features"
             placeholder="Filter features — try OpenRouter, voice, DPAPI, radar, or MCP…" autocomplete="off">
      <kbd title="Press / to focus search">/</kbd>
    </label>
    <div class="action-group">
      <button class="action" id="expand" type="button">＋ Expand all</button>
      <button class="action" id="collapse" type="button">− Collapse all</button>
    </div>
  </div>

  <nav class="filters" aria-label="Feature categories">
    <button type="button" class="filter" data-category="all" aria-pressed="true">All categories</button>
    @@FILTERS@@
  </nav>

  <div class="result-line">
    <span id="results" role="status" aria-live="polite"></span>
    <button id="reset" type="button" hidden>Clear filters ×</button>
  </div>

  <section class="grid" id="cards" aria-label="Feature catalogue">
    @@CARDS@@
  </section>

  <div id="empty" hidden>
    <h2>No matching features</h2>
    <p>Try a shorter keyword or switch back to all categories.</p>
    <button class="action" id="show-all" type="button">Show all features</button>
  </div>
</main>
<footer>@@SOURCE_FOOTER@@ · Generated offline by <code>preview_feature_catalogue.py</code> · Live website files have not been modified.</footer>
<script>
"use strict";
const search = document.getElementById("search");
const cards = Array.from(document.querySelectorAll(".card"));
const filters = Array.from(document.querySelectorAll(".filter"));
const grid = document.getElementById("cards");
const results = document.getElementById("results");
const reset = document.getElementById("reset");
const empty = document.getElementById("empty");
const viewCards = document.getElementById("view-cards");
const viewCompact = document.getElementById("view-compact");

let selected = "all";
let previousQuery = "";
let savedOpen = cards.map(card => card.querySelector("details").open);
const normalise = value => value.toLocaleLowerCase().replace(/\s+/g, " ").trim();

function update() {
  const query = normalise(search.value);
  const words = query.split(" ").filter(Boolean);
  if (query && !previousQuery) {
    savedOpen = cards.map(card => card.querySelector("details").open);
  }
  let visibleCategories = 0;
  let visibleFeatures = 0;

  cards.forEach((card, index) => {
    const categoryMatch = selected === "all" || card.dataset.category === selected;
    const cardContext = normalise(
      card.querySelector("h2").textContent + " " +
      card.querySelector(".original").textContent + " " +
      card.querySelector(".summary").textContent
    );
    const rows = Array.from(card.querySelectorAll(".feature"));
    let matches = 0;
    rows.forEach(row => {
      const haystack = cardContext + " " + normalise(row.textContent);
      const match = words.every(word => haystack.includes(word));
      row.hidden = !match;
      if (match) matches++;
    });

    const details = card.querySelector("details");
    card.hidden = !categoryMatch || matches === 0;
    card.querySelector(".count").textContent =
      matches + (matches === 1 ? " feature" : " features");

    if (!query && previousQuery) {
      details.open = Boolean(savedOpen[index]);
    }
    if (!card.hidden) {
      visibleCategories++;
      visibleFeatures += matches;
      if (query || selected !== "all") {
        details.open = true;
      }
    }
  });

  previousQuery = query;
  filters.forEach(button => {
    button.setAttribute("aria-pressed", String(button.dataset.category === selected));
  });
  grid.classList.toggle("single", visibleCategories === 1);
  empty.hidden = visibleCategories !== 0;
  reset.hidden = !query && selected === "all";
  results.textContent =
    "Showing " + visibleFeatures +
    (visibleFeatures === 1 ? " capability across " : " capabilities across ") +
    visibleCategories +
    (visibleCategories === 1 ? " category" : " categories");
}

function clearFilters() {
  selected = "all";
  search.value = "";
  update();
  search.focus();
}

function setExpanded(open) {
  cards.forEach(card => {
    if (!card.hidden) {
      card.querySelector("details").open = open;
    }
  });
  if (!normalise(search.value)) {
    savedOpen = cards.map(card => card.querySelector("details").open);
  }
}

function setCompactMode(compact) {
  grid.classList.toggle("compact", compact);
  viewCards.setAttribute("aria-pressed", String(!compact));
  viewCompact.setAttribute("aria-pressed", String(compact));
  if (compact) {
    setExpanded(true);
  }
}

filters.forEach(button => {
  button.addEventListener("click", () => {
    selected = button.dataset.category;
    update();
  });
});
search.addEventListener("input", update);
reset.addEventListener("click", clearFilters);
document.getElementById("show-all").addEventListener("click", clearFilters);
document.getElementById("expand").addEventListener("click", () => setExpanded(true));
document.getElementById("collapse").addEventListener("click", () => setExpanded(false));
viewCards.addEventListener("click", () => setCompactMode(false));
viewCompact.addEventListener("click", () => setCompactMode(true));

document.addEventListener("keydown", event => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === "/" && document.activeElement !== search) {
    event.preventDefault();
    search.focus();
  } else if (event.key === "Escape" && (search.value || selected !== "all")) {
    event.preventDefault();
    clearFilters();
  }
});

let printState = [];
window.addEventListener("beforeprint", () => {
  printState = cards.map(card => card.querySelector("details").open);
  cards.forEach(card => { card.querySelector("details").open = true; });
});
window.addEventListener("afterprint", () => {
  cards.forEach((card, index) => {
    card.querySelector("details").open = Boolean(printState[index]);
  });
});

update();
</script>
</body>
</html>
"""


def build_preview(
    groups: list[tuple[str, list[tuple[str, str]]]],
    version: str = "",
    source: Path | None = None,
) -> str:
    """Return a complete offline HTML document with no external dependencies."""
    filters_html, cards_html = render_catalogue(groups)
    total = sum(len(rows) for _, rows in groups)
    clean_version = version.strip()
    eyebrow = f"Feature catalogue · {clean_version}" if clean_version else "Feature catalogue"
    if source is not None:
        source_badge = "Imported live content from docs/index.html"
        source_footer = f"Source: {source}"
    else:
        source_badge = "Illustrative sample content (docs/index.html not found)"
        source_footer = "Source: Illustrative sample content"

    values = {
        "EYEBROW": html.escape(eyebrow),
        "TOTAL": str(total),
        "GROUPS": str(len(groups)),
        "FILTERS": filters_html,
        "CARDS": cards_html,
        "SOURCE_BADGE": html.escape(source_badge),
        "SOURCE_FOOTER": html.escape(source_footer),
    }
    return re.sub(r"@@([A-Z_]+)@@", lambda match: values[match.group(1)], PAGE)


def main(argv: list[str] | None = None) -> int:
    """Generate the preview HTML in a temporary directory and open it in a browser."""
    parser = argparse.ArgumentParser(
        description="Preview the redesigned Fairybread feature catalogue locally."
    )
    parser.add_argument(
        "--source",
        type=Path,
        help="Optional path to the website's docs/index.html.",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Generate the preview file without launching a web browser.",
    )
    args = parser.parse_args(argv)

    try:
        groups, version, source = load_features(args.source)
        document = build_preview(groups, version, source)
        directory = Path(tempfile.mkdtemp(prefix="fairybread_catalogue_"))
        output = directory / "feature_catalogue_preview.html"
        output.write_text(document, encoding="utf-8")
    except (OSError, ValueError) as exc:
        parser.error(str(exc))

    print("Fairybread feature catalogue preview")
    print("Source:", source if source is not None else "Illustrative sample content")
    print("Version:", version or "(unspecified)")
    print("Categories:", len(groups))
    print("Features:", sum(len(rows) for _, rows in groups))
    print("Preview:", output)
    print("The live website has not been modified.")

    if not args.no_open:
        try:
            opened = webbrowser.open_new_tab(output.resolve().as_uri())
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            print("Open the preview file path above in your browser.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())