"""Conservative prompt deduplication helpers for Fairybread."""
from __future__ import annotations

import re
from dataclasses import dataclass

_PROFILE = re.compile(
    r"[ \t]*\[(?P<name>USER PROFILE SUMMARY|"
    r"USER & PROJECT MEMORY SUMMARY\b[^\]]*|"
    r"USER PERSONALI[ZS]ATION\b[^\]]*)\][ \t]*:?[ \t]*", re.I
)
_MEMORY_HIT = re.compile(r"[ \t]*\[MEMORY HIT\b", re.I)
_BOUNDARY = re.compile(
    r"[ \t]*(?:\[[^\]\r\n]+\][ \t]*:?|"
    r"(?:MEMORY CONTEXT|CONVERSATION HISTORY|USER QUESTION|"
    r"ATTACHED FILE EXCERPTS)\b[^\r\n]*)[ \t]*", re.I
)
_SECTION = re.compile(r"#{2,4}[ \t]+\S")

def _lines(text: str) -> list[str]:
    return re.findall(r"[^\n]*\n|[^\n]+", text)

def _body(line: str) -> str:
    if line.endswith("\r\n"):
        return line[:-2]
    return line[:-1] if line.endswith("\n") else line

def deduplicate_profile_blocks(
    personalization_context: str, memory_context: str,
) -> tuple[str, str]:
    """Keep the first complete copy of explicitly labeled profile material."""
    seen: set[tuple[str, str]] = set()

    def process(text: str) -> str:
        rows = _lines(text)
        output: list[str] = []
        i = 0
        while i < len(rows):
            line = _body(rows[i])
            if _MEMORY_HIT.match(line):
                output.extend(rows[i:])
                break
            header = _PROFILE.fullmatch(line)
            if not header:
                output.append(rows[i])
                i += 1
                continue
            j = i + 1
            while j < len(rows):
                candidate = _body(rows[j])
                if _MEMORY_HIT.match(candidate) or _BOUNDARY.fullmatch(candidate):
                    break
                j += 1
            kind = (
                "persona" if header["name"].upper().startswith("USER PERSONALI")
                else "profile"
            )
            cuts = [i + 1]
            if kind == "profile":
                cuts.extend(k for k in range(i + 2, j) if _SECTION.match(rows[k]))
            cuts.append(j)
            kept: list[str] = []
            removed = False
            for a, b in zip(cuts, cuts[1:]):
                section = "".join(rows[a:b])
                key = section.replace("\r\n", "\n").strip("\n")
                if key.strip() and (kind, key) in seen:
                    removed = True
                    continue
                if key.strip():
                    seen.add((kind, key))
                kept.append(section)
            if not removed or "".join(kept).strip():
                output.extend([rows[i], *kept])
            i = j
        return "".join(output)

    return process(personalization_context), process(memory_context)

_HEADER = re.compile(
    r"\[(?P<label>[^\]\r\n]+?)[ \t]+(?:lines?|L)[ \t]*(?P<lo>\d+)"
    r"[ \t]*(?:-|–|\.\.)[ \t]*L?(?P<hi>\d+)"
    r"(?:[ \t]+of[ \t]+(?P<total>\d+))?"
    r"(?P<meta>(?:[ \t]*\|[^\]\r\n]*)?)\][ \t]*:?[ \t]*", re.I
)
_PREFIX = re.compile(
    r"^(?:FILE READ|SOURCE FILE|SYMBOL READ|REGEX WINDOW|REGEX MATCH|"
    r"SEARCH RESULT|SYMBOL|FILE)(?:[ \t]*:[ \t]*|[ \t]+)", re.I
)
_PATH = re.compile(
    r"(?P<path>.+\.[A-Za-z0-9_+-]+?)"
    r"(?P<detail>(?:::.*|[ \t]+(?:symbol|around match|match)\b.*)?)", re.I
)
_ROW = re.compile(r"[ \t]*(\d+)(?::|[ \t]*\|).*")
_HASH = re.compile(r"sha256[ \t]*:[ \t]*[0-9a-f]+", re.I)

@dataclass
class _Window:
    path: str
    lo: int
    hi: int
    total: int | None
    metadata: tuple[str, ...]
    references: tuple[str, ...]
    rows: dict[int, str]
    raw: str

def _parse_window(rows: list[str], i: int) -> tuple[_Window, int] | None:
    header = _HEADER.fullmatch(_body(rows[i]))
    if not header:
        return None
    label = header["label"]
    path_match = _PATH.fullmatch(_PREFIX.sub("", label))
    if not path_match:
        return None
    path = path_match["path"]
    lo, hi = int(header["lo"]), int(header["hi"])
    total = int(header["total"]) if header["total"] else None
    stop = i + 2 + hi - lo
    if lo < 1 or hi < lo or stop > len(rows) or (total is not None and hi > total):
        return None
    numbered: dict[int, str] = {}
    for number, row in enumerate(rows[i + 1:stop], lo):
        match = _ROW.fullmatch(_body(row))
        if not match or int(match[1]) != number:
            return None
        numbered[number] = row
    metadata = tuple(
        value for part in header["meta"].split("|")
        if (value := part.strip()) and not _HASH.fullmatch(value)
    )
    references = (label,) if label != path else ()
    return _Window(
        path, lo, hi, total, metadata, references, numbered,
        "".join(rows[i:stop]),
    ), stop

def _combine(a: _Window, b: _Window) -> _Window | None:
    if a.path != b.path or a.metadata != b.metadata:
        return None
    if a.total is not None and b.total is not None and a.total != b.total:
        return None
    total = a.total if a.total is not None else b.total
    lo, hi = min(a.lo, b.lo), max(a.hi, b.hi)
    if total is not None and hi > total:
        return None
    if a.hi + 1 < b.lo or b.hi + 1 < a.lo:
        return None
    if any(_body(a.rows[n]) != _body(b.rows[n]) for n in a.rows.keys() & b.rows.keys()):
        return None
    return _Window(
        a.path, lo, hi, total, a.metadata,
        tuple(dict.fromkeys(a.references + b.references)),
        {**b.rows, **a.rows}, a.raw,
    )

def _eol(line: str) -> str:
    return line[len(_body(line)):]

def _render(window: _Window, last_eol: str) -> str:
    first_line = _lines(window.raw)[0]
    eol = _eol(first_line) or "\n"
    header = f"[{window.path} lines {window.lo}-{window.hi}"
    if window.total is not None:
        header += f" of {window.total}"
    header += "".join(f" | {part}" for part in window.metadata)
    if window.references:
        header += " | includes: " + "; ".join(window.references)
    result = [header + "]:" + eol]
    for n in range(window.lo, window.hi + 1):
        row = window.rows[n]
        result.append(_body(row) + (last_eol if n == window.hi else _eol(row) or eol))
    return "".join(result)

def merge_source_evidence_ranges(blocks: list[str] | str) -> str:
    """Merge compatible windows from one evidence snapshot; pass other text through."""
    rows = _lines(blocks if isinstance(blocks, str) else "\n\n".join(blocks))
    parts: list[str | _Window | None] = []
    groups: dict[str, list[int]] = {}
    i = 0
    while i < len(rows):
        parsed = _parse_window(rows, i)
        if not parsed:
            parts.append(rows[i])
            i += 1
            continue
        window, i = parsed
        groups.setdefault(window.path, []).append(len(parts))
        parts.append(window)

    for positions in groups.values():
        for offset, first in enumerate(positions):
            left = parts[first]
            if not isinstance(left, _Window):
                continue
            merged = {first}
            changed = True
            while changed:
                changed = False
                for second in positions[offset + 1:]:
                    right = parts[second]
                    if not isinstance(right, _Window):
                        continue
                    union = _combine(left, right)
                    if union is not None:
                        left = union
                        parts[second] = None
                        merged.add(second)
                        changed = True
            if len(merged) == 1:
                continue
            last = max(merged)
            # Only consume separators when no independent record is between members.
            contiguous = all(
                p in merged or isinstance(parts[p], str) and not parts[p].strip()
                for p in range(first, last + 1)
            )
            last_eol = _eol(_lines(left.raw)[-1])
            if contiguous:
                # Use the original span's final line ending, not the first member's.
                last_eol = _eol(rows[-1]) if not any(
                    part is not None for part in parts[last + 1:]
                ) else last_eol or _eol(_lines(left.raw)[0])
                for p in range(first + 1, last + 1):
                    parts[p] = None
            parts[first] = _render(left, last_eol)

    return "".join(
        part.raw if isinstance(part, _Window) else part
        for part in parts if part is not None
    )

_ATTACHMENT = re.compile(
    r"^[ \t]*(?:[#=*\-\[]+[ \t]*)?ATTACHED[ \t]+FILE[ \t]+EXCERPTS\b",
    re.I | re.M,
)
_DOMAINS = (
    ("repo_workflow", r"\b(?:repos?|repositor(?:y|ies)|github|gitlab|git\s+(?:status|diff|log|branch|remote))\b"),
    ("email_workflow", r"\b(?:e-?mails?|inbox|gmail|mailbox|imap|smtp)\b"),
    ("jellyfin_media", r"\b(?:jellyfin|media\s+(?:server|library))\b"),
    ("service_and_mcp", r"\b(?:mcp|model context protocol|(?:service|rest) api|api connectors?|service connectors?)\b"),
    ("voice_tuning", r"\b(?:dictation|barge[- ]in|filler words?|voice\s+(?:customi[sz]ation|tuning|sensitivity|settings?|recognition)|(?:mic|microphone)\s+(?:sensitivity|settings?|threshold)|adjust\s+(?:the\s+)?microphone)\b"),
    ("media_generation", r"\b(?:(?:generate|create|make|draw|render|animate)\b[^.?!\n]{0,60}\b(?:images?|pictures?|illustrations?|videos?|animations?)|comfyui)\b"),
    ("release_validation", r"\b(?:release\s+(?:candidate|validation|checklist|readiness|handoff)|(?:validate|verify|check|review)\s+(?:(?:the|an?|this)\s+)?(?:release|installer)|installer\s+(?:validation|verification|checks?)|owner\s+hand-?off)\b"),
)

def select_matching_domain_playbooks(question: str, registry=None) -> list[str]:
    """Return only matched instruction text, in fixed registry-name order."""
    request = _ATTACHMENT.split(question, maxsplit=1)[0]
    names = [
        name for name, pattern in _DOMAINS
        if re.search(pattern, request, re.I)
        or re.search(rf"(?<!\w){re.escape(name)}(?!\w)", request, re.I)
    ]
    if not names:
        return []
    if registry is None:
        from tool_registry import get_default_registry

        registry = get_default_registry()
    result = []
    for name in names:
        entry = registry.get_tool_instructions(name)
        if isinstance(entry, str) and entry.strip():
            result.append(entry)
        elif isinstance(entry, dict) and entry.get("ok"):
            hint = str(entry.get("usage_hint") or "").strip()
            if hint:
                desc = str(entry.get("description") or "").strip()
                tool_label = str(entry.get("tool") or name).strip()
                header = f"[{tool_label}] {desc}" if desc else f"[{tool_label}]"
                result.append(f"{header}\n{hint}")
    return result