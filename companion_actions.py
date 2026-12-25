"""Shared Natural-Language Companion Action Layer for Fairybread.

Runs identically across Single AI, Multi AI, Text Mode, and Voice Mode so users
can speak naturally ("your name is now Greg", "Claude, I want to call you Bill,
and DeepSeek, I'd like to call you Jimmy", "pick a name", "be funnier",
"never use bullet points", "draw that for me") without touching Settings menus.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Iterable


KNOWN_PROVIDERS: tuple[str, ...] = (
    "openai",
    "gemini",
    "claude",
    "anthropic",
    "deepseek",
    "qwen",
    "mistral",
    "groq",
    "cerebras",
    "cohere",
    "xai",
    "grok",
    "openrouter",
    "ollama",
    "laptop_ollama",
)

_PROVIDER_ALIAS_TO_ID: dict[str, str] = {
    "openai": "openai",
    "chatgpt": "openai",
    "gpt": "openai",
    "gemini": "gemini",
    "google": "gemini",
    "claude": "anthropic",
    "anthropic": "anthropic",
    "deepseek": "deepseek",
    "deep seek": "deepseek",
    "qwen": "qwen",
    "mistral": "mistral",
    "groq": "groq",
    "cerebras": "cerebras",
    "cohere": "cohere",
    "xai": "xai",
    "grok": "xai",
    "openrouter": "openrouter",
    "ollama": "ollama",
    "local ollama": "ollama",
    "laptop_ollama": "laptop_ollama",
    "laptop ollama": "laptop_ollama",
}

_RESERVED_BAD_NAMES: set[str] = {
    "auto", "none", "null", "true", "false", "certainly", "sure", "okay", "ok",
    "yes", "no", "please", "thanks", "thank", "here", "there", "this", "that",
    "what", "when", "where", "which", "assistant", "system", "user", "model",
    "provider", "name", "default", "seat", "ai", "bot",
    "later", "back", "soon", "now", "today", "tomorrow", "tonight", "anyway",
    "again", "shortly", "sometime", "someday", "crazy", "silly", "stupid",
    "chosenname", "customname", "newname", "agentname", "yourname", "placeholder",
    *KNOWN_PROVIDERS,
    *_PROVIDER_ALIAS_TO_ID.keys(),
}

_MARKDOWN_CODE_SPAN_RE = re.compile(r"```[\s\S]*?```|`[^`\n]+`")


def _strip_markdown_code_spans(text: str) -> str:
    return _MARKDOWN_CODE_SPAN_RE.sub("", str(text or ""))

_MY_NAME_TAG_RE = re.compile(r"\[MY_NAME:\s*([A-Za-z][A-Za-z'\-]{1,20})\]", re.IGNORECASE)

_PICK_NAME_RE = re.compile(
    r"\b(?:"
    r"(?:pick|choose|select|invent|make\s+up|give\s+yourself|come\s+up\s+with)\s+(?:a\s+|your\s+own\s+)?name"
    r"|name\s+yourself"
    r"|what\s+name\s+(?:do\s+you\s+want|would\s+you\s+like)"
    r")\b"
    r"(?!\s+for\s+(?:my|a|an|the|this|that|our|his|her|their)\b)",
    re.IGNORECASE,
)

_REFERENTIAL_DRAW_RE = re.compile(
    r"\b(?:"
    r"(?:draw|sketch|paint|render|illustrate|picture|cartoon(?:ize|ise)?)\s+(?:that|it|this)(?:\s+(?:for\s+me|now|please|as\s+a\s+\w+(?:\s+\w+)?))?"
    r"|(?:make|turn|create|generate)\s+(?:that|it|this)\s+(?:into\s+)?(?:a\s+)?(?:picture|image|cartoon|comic|comic\s+strip|drawing|sketch|illustration|meme)"
    r"|(?:make|draw|generate|create)\s+(?:me\s+)?a\s+(?:picture|image|cartoon|comic|comic\s+strip|drawing|sketch|illustration|meme)\s+of\s+(?:that|it|this)"
    r")\b",
    re.IGNORECASE,
)

# Vocative multi-AI rename pattern:
# Matches "Claude, I want to call you Bill" and "DeepSeek, I'd like to call you Jimmy"
# WITHOUT splitting on the comma after the provider name.
_PROV_TOK_ALT = "|".join(
    sorted((re.escape(k) for k in _PROVIDER_ALIAS_TO_ID.keys()), key=len, reverse=True)
)
_VOCATIVE_RENAME_RE = re.compile(
    rf"\b(?P<prov>{_PROV_TOK_ALT})\b"
    r"\s*(?:[:,—\-]\s*|\s+)"
    r"(?:i(?:\s+(?:want\s+to|would\s+like\s+to|am\s+going\s+to|will)|'d\s+like\s+to|'m\s+going\s+to|'ll)\s+call\s+you|"
    r"let'?s\s+call\s+you|i'?m\s+calling\s+you|from\s+now\s+on\s+you(?:'re|\s+are)|"
    r"you(?:'re|\s+are)\s+now|your\s+name\s+is(?:\s+now)?|call\s+yourself|rename\s+yourself\s+to|go\s+by)"
    r"\s+(?P<name>[A-Za-z][A-Za-z'\-]{1,20})\b",
    re.IGNORECASE,
)

# Direct self-rename pattern (no explicit provider prefix):
# "your name is now Greg", "I want to call you John", "from now on you're Ash", "call yourself Sam"
_DIRECT_RENAME_RE = re.compile(
    r"\b(?:"
    r"your\s+name\s+is(?:\s+now)?|"
    r"i(?:\s+(?:want\s+to|would\s+like\s+to|will)|'d\s+like\s+to|'ll)\s+call\s+you|"
    r"i'?m\s+(?:going\s+to\s+call|calling)\s+you|"
    r"let'?s\s+call\s+you|"
    r"call\s+yourself|"
    r"from\s+now\s+on\s+you(?:'re|\s+are)|"
    r"you\s+can\s+go\s+by|"
    r"rename\s+yourself\s+to"
    r")\s+(?P<name>[A-Za-z][A-Za-z'\-]{1,20})\b",
    re.IGNORECASE,
)

# Standing style/behavior rule patterns (short nudges + explicit rules)
_STYLE_RULE_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:be\s+funnier|more\s+humor|more\s+humour|joke\s+around\s+more|more\s+playful|more\s+witty)\b", re.I),
     "Use more natural humor, dry wit, and playful banter."),
    (re.compile(r"\b(?:less\s+formal|more\s+casual|be\s+casual|drop\s+the\s+formality|talk\s+like\s+a\s+(?:friend|mate))\b", re.I),
     "Keep tone casual, relaxed, and conversational — never stiff or corporate."),
    (re.compile(r"\b(?:more\s+formal|be\s+professional|stay\s+formal)\b", re.I),
     "Keep tone polished and professional."),
    (re.compile(r"\b(?:never\s+use\s+bullet\s+points?|no\s+bullet\s+points?|stop\s+using\s+bullet\s+points?|skip\s+bullets?)\b", re.I),
     "Never use bullet points; reply in natural prose."),
    (re.compile(r"\b(?:always\s+keep\s+answers?\s+(?:brief|short|concise)|be\s+more\s+concise|keep\s+it\s+short|shorter\s+answers?)\b", re.I),
     "Keep replies brief, direct, and concise by default."),
    (re.compile(r"\b(?:no\s+flattery|stop\s+flattering|don'?t\s+flatter|skip\s+the\s+praise|be\s+brutally\s+honest|be\s+more\s+direct)\b", re.I),
     "Never flatter or over-agree; prioritize direct honesty and technical accuracy."),
    (re.compile(r"\b(?:more\s+detail|give\s+me\s+deeper\s+answers?|be\s+more\s+thorough)\b", re.I),
     "Give deeper, more thorough explanations by default."),
)

# General explicit rule directive: allows sentence boundaries & lead-ins like "Okay, never use emojis"
_GENERAL_RULE_RE = re.compile(
    r"(?:^|[.!?,]\s+|\b(?:and|from\s+now\s+on|going\s+forward|in\s+future|please|rule:?)\s*,?\s*)"
    r"(?P<rule>(?:always|never|don'?t\s+ever|stop\s+using)\s+[^.!?\n]{4,140})",
    re.IGNORECASE,
)


def clean_valid_agent_name(raw_name: str) -> str:
    """Validate a candidate AI name, rejecting reserved/junk words and 'auto'."""
    name = re.sub(r"[^A-Za-z'\-]", "", str(raw_name or "").strip())
    if not name or len(name) < 2 or len(name) > 20:
        return ""
    if name.lower() in _RESERVED_BAD_NAMES:
        return ""
    return name[0].upper() + name[1:]


def normalize_provider_alias(raw_provider: str) -> str:
    """Resolve a spoken/typed provider name (e.g. 'ChatGPT', 'DeepSeek') to its canonical provider ID."""
    key = re.sub(r"\s+", " ", str(raw_provider or "").strip().lower())
    return _PROVIDER_ALIAS_TO_ID.get(key, "")


def parse_natural_rename_commands(
    text: str,
    *,
    active_provider: str = "",
    known_aliases: dict[str, str] | None = None,
) -> list[tuple[str, str]]:
    """Extract (provider_id, new_name) pairs from natural English sentences.

    Supports multi-AI compound sentences like:
      'Claude, I want to call you Bill, and DeepSeek, I'd like to call you Jimmy'
    as well as single-AI renames like:
      'your name is now Greg' / 'I want to call you John'
    Always rejects provider='auto' and reserved junk names.
    """
    raw = (text or "").strip()
    if not raw:
        return []

    found: list[tuple[str, str]] = []
    seen_provs: set[str] = set()

    # 1. Explicit vocative multi-AI matches first (handles commas cleanly without breaking clauses)
    for m in _VOCATIVE_RENAME_RE.finditer(raw):
        pid = normalize_provider_alias(m.group("prov"))
        nm = clean_valid_agent_name(m.group("name"))
        if pid and pid != "auto" and nm and pid not in seen_provs:
            found.append((pid, nm))
            seen_provs.add(pid)

    # Also support addressing an AI by its existing custom alias (e.g. "Ash, your name is now Sam")
    if known_aliases:
        for alias_low, pid in known_aliases.items():
            if not alias_low or not pid or pid == "auto" or pid in seen_provs:
                continue
            pat = re.compile(
                rf"\b{re.escape(alias_low)}\b\s*(?:[:,—\-]\s*|\s+)"
                r"(?:i(?:\s+(?:want\s+to|would\s+like\s+to|am\s+going\s+to|will)|'d\s+like\s+to|'m\s+going\s+to|'ll)\s+call\s+you|"
                r"i'?m\s+(?:going\s+to\s+call|calling)\s+you|let'?s\s+call\s+you|"
                r"your\s+name\s+is(?:\s+now)?|from\s+now\s+on\s+you(?:'re|\s+are)|"
                r"you(?:'re|\s+are)\s+now|call\s+yourself|rename\s+yourself\s+to|go\s+by)"
                r"\s+(?P<name>[A-Za-z][A-Za-z'\-]{1,20})\b",
                re.IGNORECASE,
            )
            m_al = pat.search(raw)
            if m_al:
                nm = clean_valid_agent_name(m_al.group("name"))
                if nm:
                    found.append((pid, nm))
                    seen_provs.add(pid)

    # 2. If no explicit provider was named in the sentence, apply direct self-rename to active_provider
    if not found:
        eff_p = normalize_provider_alias(active_provider) or str(active_provider or "").strip().lower()
        if eff_p and eff_p != "auto":
            m_dir = _DIRECT_RENAME_RE.search(raw)
            if m_dir:
                nm = clean_valid_agent_name(m_dir.group("name"))
                if nm:
                    found.append((eff_p, nm))

    return found


def is_pick_name_request(text: str) -> bool:
    """Return True if the user is asking the AI to choose its own name."""
    return bool(_PICK_NAME_RE.search(text or ""))


def extract_picked_name_tag(text: str) -> tuple[str, str]:
    """Extract and strip `[MY_NAME: ...]` from an AI reply (ignoring code/backtick examples).

    Returns (cleaned_text, valid_chosen_name_or_empty).
    """
    raw = str(text or "")
    scan_text = _strip_markdown_code_spans(raw)
    chosen = ""
    m = _MY_NAME_TAG_RE.search(scan_text)
    if m:
        chosen = clean_valid_agent_name(m.group(1))
        if chosen:
            raw = _MY_NAME_TAG_RE.sub("", raw).strip()
            raw = re.sub(r"\n{3,}", "\n\n", raw).strip()
    return raw, chosen


def parse_standing_style_rules(text: str) -> list[str]:
    """Extract durable user style/behavior rules from natural phrasing (including short nudges)."""
    raw = (text or "").strip()
    if not raw:
        return []
    rules: list[str] = []
    seen_low: set[str] = set()
    for pat, canonical in _STYLE_RULE_PATTERNS:
        if pat.search(raw):
            low = canonical.lower()
            if low not in seen_low:
                rules.append(canonical)
                seen_low.add(low)
    for m_gen in _GENERAL_RULE_RE.finditer(raw):
        cand = re.sub(r"\s+", " ", m_gen.group("rule")).strip(" .")
        if len(cand) >= 12 and not any(tok in cand.lower() for tok in ("call you", "name is", "draw that")):
            # Avoid duplicating a preset rule that already captured the exact same directive
            if any(p.search(cand) for p, _ in _STYLE_RULE_PATTERNS):
                continue
            canon = cand[0].upper() + cand[1:] + "."
            if canon.lower() not in seen_low:
                rules.append(canon)
                seen_low.add(canon.lower())
    return rules


def is_referential_draw_request(text: str) -> bool:
    """Return True for short referential draw prompts like 'draw that for me' or 'turn that into a cartoon'."""
    raw = (text or "").strip()
    if not raw or len(raw) > 240:
        return False
    return bool(_REFERENTIAL_DRAW_RE.search(raw))


@dataclass
class RiffBuffer:
    """Session-scoped rolling buffer of recent conversational turns for 'draw that' and callbacks.

    Never global — instantiated per orchestrator / voice companion session and cleared on reset.
    """
    max_turns: int = 6
    _turns: list[tuple[str, str]] = field(default_factory=list)

    def add(self, role: str, text: str) -> None:
        clean = re.sub(r"\s+", " ", str(text or "")).strip()
        if not clean:
            return
        # Skip pure command/rename/style turns so the riff buffer stays focused on actual creative banter
        if is_referential_draw_request(clean) or is_pick_name_request(clean):
            return
        if _VOCATIVE_RENAME_RE.search(clean) or _DIRECT_RENAME_RE.search(clean):
            return
        if parse_standing_style_rules(clean):
            return
        self._turns.append((str(role or "user").strip().lower(), clean[:400]))
        if len(self._turns) > self.max_turns:
            self._turns = self._turns[-self.max_turns:]

    def clear(self) -> None:
        self._turns.clear()

    def has_context(self) -> bool:
        return bool(self._turns)

    def format_for_draw_expansion(self, user_request: str) -> str:
        if not self._turns:
            return user_request
        lines = [f"{'User' if r == 'user' else 'AI'}: {t}" for r, t in self._turns[-4:]]
        return (
            "The user just asked to draw/illustrate what you were both riffing on in the recent conversation below.\n"
            "Expand 'that' into a vivid, funny, specific image scene based on this exact banter:\n"
            + "\n".join(lines)
            + f"\n\nUser's draw request: {user_request}"
        )


def format_standing_rules_prompt_block(rules: Iterable[str], *, max_items: int = 12) -> str:
    """Format saved user standing rules for top-of-prompt injection across Text and Voice modes."""
    clean_rules: list[str] = []
    seen: set[str] = set()
    for r in rules or ():
        txt = str(r or "").strip()
        if txt and txt.lower() not in seen:
            clean_rules.append(txt)
            seen.add(txt.lower())
        if len(clean_rules) >= max_items:
            break
    if not clean_rules:
        return ""
    bullets = "\n".join(f"- {r}" for r in clean_rules)
    return f"USER STANDING RULES & PREFERENCES (follow naturally in every reply):\n{bullets}\n"
