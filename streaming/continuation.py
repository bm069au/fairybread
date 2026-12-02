"""Plan, route, and validate a replacement for an interrupted text stream."""

from __future__ import annotations

import ast
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from inspect import signature
from io import StringIO
import json
import math
import re
import tokenize
from typing import Any

from streaming.capability_matrix import (
    RouteCandidate,
    get_step_down_route,
    resolve_eligible_routes,
)

__all__ = [
    "CheckpointPlan",
    "scrub_macro_loops",
    "build_checkpoint_plan",
    "build_continuation_prompt",
    "detect_stream_restart",
    "validate_and_merge",
    "check_spend_cap",
    "select_continuation_route",
]

_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z")
_FENCE = re.compile(r"^( {0,3})(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_SETEXT = re.compile(r"^ {0,3}(?:=+|-+)[ \t]*$")
_LIST_ITEM = re.compile(r"^( {0,3})(?:[-+*]|\d{1,9}[.)])[ \t]+(\S.*)$")
_BOILERPLATE = re.compile(
    r"(?:pass|continue|break|return(?:\s+(?:None|null|undefined))?)\s*;?"
    r"|[{}\[\]();,]+"
)
_PYTHON = frozenset({"py", "python", "python3", "py3", "python313"})
_JSON = frozenset({"json", "application/json"})
_C_FAMILY = frozenset({"c", "h", "cpp", "c++", "cplusplus", "cc", "cxx", "hpp"})
_JS_FAMILY = frozenset({"js", "javascript", "mjs", "cjs", "ts", "typescript", "jsx", "tsx"})
_JSON_RESTART = "Restart the incomplete JSON document as one unit."
_JSON_MINIFIED = "Restart the minified JSON document as one unit."
_PARSE_ERRORS = (ValueError, RecursionError, OverflowError)
_EOL = ("\n", "\r")

@dataclass
class CheckpointPlan:
    mode: str
    clean_prefix: str
    verbatim_anchor: str
    loop_truncated_at_byte: int | None
    prefix_tokens_est: int
    open_fence_lang: str
    reason: str

def _lines(text: str) -> list[str]:
    return _LINE.findall(text)

def _body(line: str) -> str:
    return line.rstrip("\r\n")

def _offsets(lines: list[str]) -> list[int]:
    result = [0]
    for line in lines:
        result.append(result[-1] + len(line))
    return result

def _byte_len(text: str) -> int:
    return len(text.encode("utf-8", errors="surrogatepass"))

def scrub_macro_loops(
    text: str, min_block_chars: int = 120
) -> tuple[str, int | None]:
    """Remove the earliest adjacent replay of a substantial line-aligned block.

    Index the entire draft so a long replay or a replay followed by more
    output is not missed. Hashes only nominate matches; the original text
    confirms them. A missing final line ending is allowed on the replay.
    """
    if min_block_chars < 1:
        raise ValueError("min_block_chars must be positive")
    if len(text) < 2 * min_block_chars - 2:
        return text, None

    lines = _lines(text)
    offsets = _offsets(lines)
    size = len(lines)
    mask = (1 << 64) - 1
    base = 1_000_003
    rolling = [0]
    powers = [1]
    substantive = [0]
    keys: list[int] = []
    positions: dict[int, list[int]] = defaultdict(list)

    for index, line in enumerate(lines):
        body = _body(line)
        key = hash(body) & mask
        keys.append(key)
        positions[key].append(index)
        rolling.append((rolling[-1] * base + key) & mask)
        powers.append(powers[-1] * base & mask)
        stripped = body.strip()
        substantive.append(
            substantive[-1] + bool(stripped and not _BOILERPLATE.fullmatch(stripped))
        )

    if not substantive[-1]:
        return text, None

    def chunk_hash(start: int, stop: int) -> int:
        return (rolling[stop] - rolling[start] * powers[stop - start]) & mask

    for second in range(1, size):
        cut = offsets[second]
        if cut < min_block_chars or len(text) - cut < min_block_chars - 2:
            continue
        # A block of width (second - first) must fit again after second.
        starts = positions[keys[second]]
        low = bisect_left(starts, max(0, 2 * second - size))
        latest = bisect_right(offsets, cut - min_block_chars, 0, second) - 1
        high = bisect_right(starts, latest, lo=low)
        for pos in range(high - 1, low - 1, -1):
            first = starts[pos]
            end = 2 * second - first
            if substantive[second] == substantive[first]:
                continue
            if chunk_hash(first, second) != chunk_hash(second, end):
                continue
            original = text[offsets[first]:cut]
            replay = text[cut:offsets[end]]
            if original == replay or (
                end == size and not replay.endswith(_EOL) and _body(original) == replay
            ):
                return text[:cut], _byte_len(text[:cut])

    # Second pass: detect non-adjacent suffix repeat (block >= min_block_chars
    # from earlier in draft re-emitted inside the trailing tail).
    for second in range(1, size):
        if not _body(lines[second]).strip():
            continue
        cut = offsets[second]
        if cut < min_block_chars or len(text) - cut < min_block_chars - 2:
            continue
        if cut <= len(text) // 2 and len(text) - cut > 2500:
            continue
        # Grow max matching span ending by at least min_block_chars from any earlier occurrence
        starts = [f for f in positions[keys[second]] if f < second]
        for first in reversed(starts):
            w = 1
            while first + w < second and second + w < size and keys[first + w] == keys[second + w]:
                w += 1
            if second + w == size and first + w < second:
                if _body(lines[first + w]) == _body(lines[second + w - 1]):
                    pass
            span_end_2 = second + w
            span_end_1 = first + w
            orig_chars = offsets[span_end_1] - offsets[first]
            if orig_chars < min_block_chars:
                continue
            if substantive[span_end_2] == substantive[second]:
                continue
            original = text[offsets[first]:offsets[span_end_1]]
            replay = text[cut:offsets[span_end_2]]
            if original == replay or (
                span_end_2 == size and not replay.endswith(_EOL) and _body(original) == replay
            ):
                return text[:cut], _byte_len(text[:cut])
    return text, None

@dataclass(frozen=True, slots=True)
class _Fence:
    marker: str
    language: str
    indent: int
    start: int

def _opening_fence(line: str, index: int) -> _Fence | None:
    match = _FENCE.fullmatch(_body(line))
    if not match:
        return None
    indent, marker, info = match.groups()
    if marker[0] == "`" and "`" in info:
        return None
    words = info.split()
    language = words[0].lower() if words else ""
    # Accept both ordinary Markdown info strings and Pandoc's {.lang}.
    if language.startswith("{."):
        language = language[2:].rstrip("}")
    return _Fence(marker, language, len(indent), index)

def _closes_fence(line: str, fence: _Fence) -> bool:
    match = _FENCE.fullmatch(_body(line))
    if not match:
        return False
    _, marker, rest = match.groups()
    return (
        marker[0] == fence.marker[0]
        and len(marker) >= len(fence.marker)
        and not rest.strip(" \t")
    )

def _markdown_checkpoint(lines: list[str]) -> tuple[int, _Fence | None]:
    """Return the last completed top-level block boundary and any open fence."""
    boundary = 0
    fence = None
    paragraph = False
    list_indent: int | None = None

    for index, line in enumerate(lines):
        if fence is not None:
            if _closes_fence(line, fence):
                boundary = index + 1
                fence = None
            continue

        fence = _opening_fence(line, index)
        if fence is not None:
            boundary = index
            paragraph = False
            list_indent = None
            continue

        body = _body(line)
        if not body.strip():
            boundary = index + 1
            paragraph = False
            list_indent = None
            continue

        if _HEADING.match(body) or (paragraph and _SETEXT.fullmatch(body)):
            boundary = index
            if line.endswith(_EOL):
                boundary = index + 1
            paragraph = False
            list_indent = None
            continue

        item = _LIST_ITEM.match(body)
        if item:
            indent = len(item[1])
            if list_indent is not None and indent <= list_indent:
                boundary = index
            if list_indent is None or indent < list_indent:
                list_indent = indent
            paragraph = False
        elif list_indent is None:
            paragraph = True

    # A newline-terminated final list item is usable, unlike a cut-off line.
    if fence is None and list_indent is not None and lines[-1].endswith(_EOL):
        boundary = len(lines)
    return boundary, fence

_IDENT = re.compile(r"[A-Za-z_$][\w$]*")
_NUMBER = re.compile(r"\d(?:[\w.]|'(?=[0-9A-Fa-f]))*")
_RAW_CPP = re.compile(r'(?:u8|u|U|L)?R"([^\s()\\]{0,16})\(')
_REGEX_AFTER = frozenset(
    {"return", "throw", "case", "yield", "await", "typeof", "void", "delete",
     "in", "of", "instanceof", "else", "do"}
)
_CONTROL = frozenset({"if", "while", "for", "with", "switch", "catch"})

def _js_regex_end(text: str, start: int) -> int | None:
    in_class = False
    i = start + 1
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
            continue
        if char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif char == "/" and not in_class:
            i += 1
            while i < len(text) and text[i].isascii() and text[i].isalpha():
                i += 1
            return i
        i += 1
    return None

class _BraceLexer:
    """Lightweight lexical balance check, not a compiler or preprocessor."""

    def __init__(self, language: str) -> None:
        self.js = language in _JS_FAMILY
        self.c = language in _C_FAMILY
        self.generic = not (self.js or self.c)
        self.state = ""
        self.closer = ""
        self.braces: list[bool] = []  # True means resume a JS template.
        self.template_depth = 0
        self.control_parens: list[bool] = []
        self.control_pending = False
        self.regex_allowed = True
        self.error = ""

    def feed(self, line: str) -> bool:
        """Consume a physical line and report whether its end is splice-safe."""
        if self.error:
            return False
        text = _body(line)
        continued = text.rstrip(" \t").endswith("\\")
        if self.state == "line-comment":
            if not continued:
                self.state = ""
            return not self.state and not self.template_depth

        i = 0
        while i < len(text):
            char = text[i]
            pair = text[i:i + 2]
            if self.state in {"comment", "raw"}:
                end = text.find(self.closer, i)
                if end < 0:
                    break
                if self.state == "raw":
                    self.regex_allowed = False
                i = end + len(self.closer)
                self.state = ""
                continue

            if self.state in {"quote", "triple", "template"}:
                if char == "\\":
                    i += 2
                elif self.state == "template" and pair == "${":
                    self.braces.append(True)
                    self.template_depth += 1
                    self.state = ""
                    self.regex_allowed = True
                    i += 2
                elif text.startswith(self.closer, i):
                    i += len(self.closer)
                    self.state = ""
                    self.regex_allowed = False
                else:
                    i += 1
                continue

            if char.isspace():
                i += 1
                continue
            if pair == "//" or (self.generic and char == "#"):
                if continued and not self.js:
                    self.state = "line-comment"
                break
            if pair == "/*":
                self.state, self.closer = "comment", "*/"
                i += 2
                continue
            if self.c:
                raw = _RAW_CPP.match(text, i)
                if raw:
                    self.state, self.closer = "raw", ")" + raw[1] + '"'
                    i = raw.end()
                    continue
            if self.generic and text[i:i + 3] in {'"""', "'''"}:
                self.state, self.closer = "triple", text[i:i + 3]
                i += 3
                continue
            if char in {"'", '"'} or (self.js and char == "`"):
                self.state = "template" if char == "`" else "quote"
                self.closer = char
                self.control_pending = False
                i += 1
                continue
            if self.js and char == "/" and self.regex_allowed:
                end = _js_regex_end(text, i)
                if end is not None:
                    self.regex_allowed = False
                    self.control_pending = False
                    i = end
                    continue

            ident = _IDENT.match(text, i)
            if ident:
                word = ident[0]
                self.regex_allowed = word in _REGEX_AFTER
                self.control_pending = word in _CONTROL
                i = ident.end()
                continue
            number = _NUMBER.match(text, i)
            if number:
                self.regex_allowed = self.control_pending = False
                i = number.end()
                continue

            if char == "{":
                self.braces.append(False)
            elif char == "}":
                if not self.braces:
                    self.error = "unexpected closing brace"
                    return False
                if self.braces.pop():
                    self.template_depth -= 1
                    self.state, self.closer = "template", "`"

            if char == "(":
                self.control_parens.append(self.control_pending)
            if char == ")" and self.control_parens:
                self.regex_allowed = self.control_parens.pop()
            elif pair in {"++", "--"}:
                self.control_pending = False
                i += 2
                continue
            else:
                self.regex_allowed = char in "([{=,:;!~?+-*/%&|^<>"
            self.control_pending = False
            i += 1

        if self.state == "quote" and not continued:
            self.error = "unterminated quoted string"
        return not (self.state or self.template_depth or continued or self.error)

    def finish(self) -> str:
        if self.error:
            return self.error
        if self.state and self.state != "line-comment":
            return {
                "comment": "unclosed block comment",
                "raw": "unclosed raw string",
                "quote": "unclosed quoted string",
                "template": "unclosed template literal",
                "triple": "unclosed multiline string",
            }.get(self.state, "unclosed lexical construct")
        if self.braces:
            return "unclosed template interpolation" if self.template_depth else "unclosed brace"
        return ""

def _code_lines(lines: list[str], fence: _Fence) -> list[str]:
    if not fence.indent:
        return lines
    return [
        line[min(fence.indent, len(line) - len(line.lstrip(" "))):]
        for line in lines
    ]

def _safe_line_counts(lines: list[str], language: str) -> list[int]:
    if language in _PYTHON:
        # NEWLINE is a logical statement boundary. NL is not: it also occurs
        # inside open parentheses and other implicit continuations.
        source = "".join(_body(line) + "\n" for line in lines)
        safe: list[int] = []
        try:
            for token in tokenize.generate_tokens(StringIO(source).readline):
                if token.type == tokenize.ERRORTOKEN:
                    break
                if token.type == tokenize.NEWLINE and token.string == "\n":
                    row = token.end[0]
                    if (
                        1 <= row <= len(lines)
                        and lines[row - 1].endswith(_EOL)
                        and not _body(lines[row - 1]).rstrip(" \t").endswith("\\")
                    ):
                        safe.append(row)
        except (tokenize.TokenError, SyntaxError):
            # An unfinished token does not invalidate earlier boundaries.
            pass
        return safe

    lexer = _BraceLexer(language)
    safe = []
    for index, line in enumerate(lines, 1):
        if lexer.feed(line) and line.endswith(_EOL):
            safe.append(index)
        if lexer.error:
            break
    return safe

def _unique_anchor(
    prefix: str, *, min_lines: int, max_lines: int, min_nonspace: int = 1
) -> str:
    window = prefix[-2000:]
    # Keep the first line only if it begins at a real line boundary.
    if len(prefix) > len(window) and not prefix[-len(window) - 1].endswith(_EOL):
        partial = _LINE.match(window)
        window_lines = _lines(window[partial.end():]) if partial else []
    else:
        window_lines = _lines(window)
    for size in range(min_lines, min(max_lines, len(window_lines)) + 1):
        anchor = "".join(window_lines[-size:])
        if (
            sum(not char.isspace() for char in anchor) >= min_nonspace
            and window.count(anchor) == 1
        ):
            return anchor
    return ""

def _plan(
    mode: str,
    prefix: str,
    anchor: str,
    loop_offset: int | None,
    reason: str,
    *,
    language: str = "",
) -> CheckpointPlan:
    return CheckpointPlan(
        mode, prefix, anchor, loop_offset, (_byte_len(prefix) + 3) // 4,
        language, reason,
    )

def build_checkpoint_plan(raw_draft: str) -> CheckpointPlan:
    draft, loop_offset = scrub_macro_loops(raw_draft)
    starts_like_json = raw_draft.lstrip().startswith(("{", "["))
    valid_json = False
    if starts_like_json and len(raw_draft) < 6000:
        try:
            json.loads(raw_draft)
            valid_json = True
        except _PARSE_ERRORS:
            return _plan("RESTART_UNIT", "", "", loop_offset, _JSON_RESTART)

    lines = _lines(draft)
    if len(lines) <= 3 and any(len(_body(line)) > 400 for line in lines):
        reason = _JSON_MINIFIED if valid_json else "Restart the long, compact output as one unit."
        return _plan("RESTART_UNIT", "", "", loop_offset, reason)

    offsets = _offsets(lines)
    boundary, fence = _markdown_checkpoint(lines)
    if fence is not None:
        code = lines[fence.start + 1:]
        reason = "Resume before the short, unfinished code fence."
        if len(code) >= 40:
            # Discard the trailing line even if newline-terminated: the
            # provider may have stopped just after writing an incomplete unit.
            eligible = _code_lines(code[:-1], fence)
            safe_counts = _safe_line_counts(eligible, fence.language)
            if safe_counts:
                end = fence.start + 1 + safe_counts[-1]
                prefix = draft[:offsets[end]]
                # The splice anchor must come entirely from inside the fence.
                anchor = _unique_anchor(
                    prefix, min_lines=3, max_lines=min(12, safe_counts[-1]),
                    min_nonspace=80,
                )
                if anchor:
                    return _plan(
                        "IN_FENCE_SPLICE", prefix, anchor, loop_offset,
                        "Resume at the last lexer-safe boundary inside the open fence.",
                        language=fence.language,
                    )
            reason = "Resume before the fence because no safe, uniquely anchored splice was found."
        prefix = draft[:offsets[fence.start]]
        anchor = _unique_anchor(prefix, min_lines=2, max_lines=8)
        if not anchor and fence.start == 1:
            anchor = _unique_anchor(prefix, min_lines=1, max_lines=1)
        return _plan("STRUCTURAL_BLOCK", prefix, anchor, loop_offset, reason)

    prefix = draft[:offsets[boundary]]
    if not prefix.strip():
        return _plan(
            "RESTART_UNIT", "", "", loop_offset,
            "Restart because no complete structural block was available.",
        )
    return _plan(
        "STRUCTURAL_BLOCK", prefix,
        _unique_anchor(prefix, min_lines=2, max_lines=8), loop_offset,
        "Resume after the last complete Markdown block.",
    )

def build_continuation_prompt(
    original_prompt: str,
    plan: CheckpointPlan,
    *,
    include_audit_instruction: bool = True,
) -> str:
    """Build a prompt with length-labelled, unescaped draft and anchor data."""
    instructions = [
        "Continue the interrupted answer to the original request below.",
        "Return only the requested answer text, with no preamble or audit report.",
    ]
    if plan.mode == "RESTART_UNIT" or not plan.clean_prefix:
        instructions.append(
            "No draft text will be retained. Recreate the complete interrupted unit "
            "in the format requested; do not add a restart announcement."
        )
    else:
        instructions.append(
            "The retained draft is already in the answer. Do not restart from the top, "
            "rewrite it, or repeat any of it except for the required anchor."
        )
        if plan.mode == "IN_FENCE_SPLICE":
            instructions.append(
                "The retained draft is inside an open code fence. Continue the code "
                "with matching indentation, do not open a new fence, and close the "
                "existing fence when the code is complete."
            )
        if plan.verbatim_anchor:
            instructions.append(
                "Begin at output character zero with the exact anchor below. Copy "
                "every character, including indentation and line endings, then "
                "continue immediately from the end of the anchor. Do not output "
                "the anchor label or wrap the anchor in an extra fence."
            )
        else:
            instructions.append("Start immediately after the retained draft.")
    if include_audit_instruction:
        instructions.append(
            "Before writing, privately audit the partial work for imports, "
            "invariants, and type consistency. Use that check to keep the "
            "continuation consistent; do not print the audit."
        )

    def section(name: str, payload: str) -> str:
        return f"{name} ({len(payload)} characters; payload begins on the next line):\n{payload}"

    parts = [
        "\n".join(instructions),
        section("ORIGINAL REQUEST", original_prompt),
        section("RETAINED DRAFT", plan.clean_prefix),
    ]
    if plan.verbatim_anchor:
        parts.append(section("EXACT OUTPUT ANCHOR", plan.verbatim_anchor))
    return "\n\n".join(parts)

def _opening_text(text: str) -> str:
    text = text.lstrip()
    lines = _lines(text)
    if lines and lines[0].endswith(_EOL) and _opening_fence(lines[0], 0):
        text = text[len(lines[0]):].lstrip()
    return text.replace("\r\n", "\n").replace("\r", "\n")

def _common_prefix_len(left: str, right: str) -> int:
    for index, (a, b) in enumerate(zip(left, right)):
        if a != b:
            return index
    return min(len(left), len(right))

def detect_stream_restart(
    first_250_chars: str, original_draft: str, plan: CheckpointPlan
) -> bool:
    anchor = plan.verbatim_anchor
    if not anchor or first_250_chars.startswith(anchor):
        return False

    incoming = _opening_text(first_250_chars)
    original = _opening_text(original_draft)
    expected = _opening_text(anchor)
    if not incoming or not original or not expected:
        return False
    if incoming.startswith(expected) or expected.startswith(incoming):
        return False

    opening_match = _common_prefix_len(incoming, original)
    anchor_match = _common_prefix_len(incoming, expected)
    first_line = original.split("\n", 1)[0]
    # Across a full line, include its terminator when available; otherwise
    # allow a substantial partial match only when the sample itself ends there.
    full_line = opening_match > len(first_line) or (
        opening_match == len(first_line) == len(original)
        and (len(incoming) == opening_match or incoming[opening_match] == "\n")
    )
    partial_line = opening_match == len(incoming) >= 24
    return opening_match > anchor_match and (full_line or partial_line)

def _validate_block(fence: _Fence, body: list[str]) -> str:
    lines = _code_lines(body, fence)
    language = fence.language
    try:
        if language in _PYTHON:
            ast.parse("".join(lines))
        elif language in _JSON:
            json.loads("".join(lines))
        elif language in _C_FAMILY or language in _JS_FAMILY:
            lexer = _BraceLexer(language)
            for line in lines:
                lexer.feed(line)
                if lexer.error:
                    break
            return lexer.finish()
    except (SyntaxError, *_PARSE_ERRORS) as exc:
        return str(exc)
    return ""

def _finish_and_validate_fences(text: str) -> tuple[str, str]:
    active: _Fence | None = None
    body: list[str] = []
    first_error = ""
    lines = _lines(text)
    for index, line in enumerate(lines):
        if active is None:
            active = _opening_fence(line, index)
        elif _closes_fence(line, active):
            error = _validate_block(active, body)
            if error and not first_error:
                first_error = f"{active.language} fence at line {active.start + 1}: {error}"
            active = None
            body = []
        else:
            body.append(line)

    if active is not None:
        opening_line = lines[active.start]
        newline = (
            "\r\n" if opening_line.endswith("\r\n")
            else "\r" if opening_line.endswith("\r") else "\n"
        )
        if not text.endswith(_EOL):
            text += newline
            if body:
                body[-1] += newline
        text += active.marker + newline
        error = _validate_block(active, body)
        if error and not first_error:
            first_error = f"{active.language} fence at line {active.start + 1}: {error}"
    return text, first_error

def validate_and_merge(
    plan: CheckpointPlan, continuation_text: str
) -> tuple[bool, str, str]:
    """Merge without deleting anything except an exact, leading anchor."""
    if plan.mode == "RESTART_UNIT" or not plan.clean_prefix:
        merged = continuation_text
    else:
        anchor = plan.verbatim_anchor
        suffix = continuation_text.removeprefix(anchor) if anchor else continuation_text
        prefix = plan.clean_prefix
        separator = ""
        if prefix and suffix and not prefix.endswith(_EOL) and not suffix.startswith(_EOL):
            separator = "\r\n" if "\r\n" in prefix else "\n"
        merged = prefix + separator + suffix

    if plan.mode == "RESTART_UNIT" and plan.reason in {_JSON_RESTART, _JSON_MINIFIED}:
        try:
            json.loads(merged)
        except _PARSE_ERRORS as exc:
            return False, merged, f"JSON document: {exc}"
        return True, merged, ""

    merged, error = _finish_and_validate_fences(merged)
    return not error, merged, error

def check_spend_cap(
    initial_est_cost: float,
    spent_cost: float,
    projected_cost: float,
    *,
    max_multiplier: float = 2.2,
) -> bool:
    """Check the inclusive cap; reject negative and non-finite inputs."""
    values = (initial_est_cost, spent_cost, projected_cost, max_multiplier)
    if any(not math.isfinite(value) or value < 0 for value in values):
        return False
    total = spent_cost + projected_cost
    cap = initial_est_cost * max_multiplier
    return math.isfinite(total) and math.isfinite(cap) and total <= cap

def _route_ids(route: RouteCandidate) -> tuple[str, str]:
    provider = getattr(route, "provider", None)
    model = getattr(route, "model", None)
    if provider is None:
        provider = getattr(route, "provider_id", None)
    if model is None:
        model = getattr(route, "model_id", None)
    if not isinstance(provider, str) or not isinstance(model, str):
        raise TypeError("RouteCandidate must expose string provider and model identifiers")
    return provider, model

def _health_allows(
    registry: Any, route: RouteCandidate, provider: str, model: str
) -> bool:
    if registry is None:
        return True
    try:
        from streaming.health import RouteRef
        route_ref = RouteRef(provider=provider, model_id=model)
    except Exception:
        route_ref = route
    # Accept either a provider/model predicate or a route predicate. Inspect
    # arity before calling so an error inside the predicate is not swallowed.
    for name in ("is_eligible", "is_route_eligible", "is_healthy"):
        predicate = getattr(registry, name, None)
        if not callable(predicate):
            continue
        try:
            parameters = signature(predicate)
        except (ValueError, TypeError):
            return bool(predicate(provider, model))
        by_route = ((route_ref,), {})
        by_cand = ((route,), {})
        by_ids = ((provider, model), {})
        named_ids = ((), {"provider": provider, "model": model})
        forms = (
            (by_route, by_cand, by_ids, named_ids) if name == "is_route_eligible"
            else (by_ids, named_ids, by_route)
        )
        for args, kwargs in forms:
            try:
                parameters.bind(*args, **kwargs)
            except TypeError:
                continue
            return bool(predicate(*args, **kwargs))
    raise TypeError(
        "health_registry must expose is_eligible, is_route_eligible, or is_healthy"
    )

def select_continuation_route(
    failed_provider: str,
    failed_model: str,
    failure_scope_local: bool,
    available_providers: list[str],
    *,
    target_tick: int,
    hard_floor_tick: int,
    required_domains: tuple[str, ...] = (),
    health_registry: Any = None,
) -> RouteCandidate | None:
    """Try a local model step-down first, then follow the matrix's peer ranking."""
    failed_key = failed_provider.casefold()
    available = {provider.casefold() for provider in available_providers}
    if failure_scope_local:
        step_down = get_step_down_route(
            failed_provider,
            failed_model,
            hard_floor_tick=hard_floor_tick,
            required_domains=required_domains,
        )
        if step_down is not None:
            provider, model = _route_ids(step_down)
            key = provider.casefold()
            if (
                key == failed_key
                and key in available
                and model != failed_model
                and _health_allows(health_registry, step_down, provider, model)
            ):
                return step_down

    peers = [
        provider for provider in available_providers
        if provider.casefold() != failed_key
    ]
    if not peers:
        return None

    ranked_routes = resolve_eligible_routes(
        peers,
        target_tick=target_tick,
        hard_floor_tick=hard_floor_tick,
        required_domains=required_domains,
    )
    for route in ranked_routes:
        provider, model = _route_ids(route)
        key = provider.casefold()
        if (
            key != failed_key
            and key in available
            and _health_allows(health_registry, route, provider, model)
        ):
            return route
    return None
