import json
import os
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

_CONTEXT_WRITE_LOCK = threading.RLock()


VALID_ROLES = {"user", "assistant"}
VALID_PHASES = {"prompt", "initial", "peer_reply", "synthesis"}


def normalize_message_entry(
    entry: dict[str, Any],
    default_session_id: str = "default",
    default_sequence: int = 1
) -> dict[str, Any]:
    if (
        not isinstance(entry, dict)
        or entry.get("role") not in VALID_ROLES
        or not isinstance(entry.get("content"), str)
    ):
        raise ValueError("Invalid session history entry")

    role = entry["role"]
    msg_id = str(entry.get("message_id") or entry.get("id") or "")
    reply_to = (
        entry.get("reply_to_message_id")
        if "reply_to_message_id" in entry
        else entry.get("reply_to")
    )
    phase = entry.get("phase")
    if phase not in VALID_PHASES:
        phase = "prompt" if role == "user" else "synthesis"

    speaker_id = entry.get("speaker_id")
    if not isinstance(speaker_id, str) or not speaker_id.strip():
        speaker_id = "user" if role == "user" else str(
            entry.get("provider_id") or "palace"
        )

    provider_id = str(entry.get("provider_id") or ("" if role == "user" else speaker_id))
    model_id = str(entry.get("model_id") or "")
    context_ids = entry.get("context_message_ids")
    if not isinstance(context_ids, list):
        context_ids = [reply_to] if isinstance(reply_to, str) and reply_to else []

    normalized = dict(entry)
    if msg_id:
        normalized["id"] = msg_id
        normalized["message_id"] = msg_id
    normalized.setdefault("session_id", default_session_id)
    normalized.setdefault("exchange_id", str(entry.get("exchange_id") or msg_id or "legacy"))
    normalized.setdefault("sequence", int(entry.get("sequence") or default_sequence))
    normalized["speaker_id"] = speaker_id
    normalized["role"] = role
    normalized["provider_id"] = provider_id
    normalized["model_id"] = model_id
    normalized["phase"] = phase
    normalized["reply_to_message_id"] = reply_to
    if reply_to and "reply_to" not in normalized:
        normalized["reply_to"] = reply_to
    normalized["context_message_ids"] = list(context_ids)
    contributors = entry.get("contributors")
    if isinstance(contributors, list):
        normalized["contributors"] = [str(c) for c in contributors if c]
    else:
        normalized["contributors"] = []
    normalized.setdefault("timestamp", "")
    return normalized


def _compact_historical_attachments(content: str) -> str:
    """Compact previously-sent attachment text dumps into 1-line stubs so files are read once."""
    marker = "ATTACHED FILE EXCERPTS (user-provided reference material):"
    if not content or marker not in content:
        return content
    head, tail = content.split(marker, 1)
    head = head.rstrip()
    stubs: list[str] = []
    ocr_markers = re.findall(r"\[MEMORY_PALACE_OCR\s+[^\]]+\]", tail)
    metas = list(re.finditer(r"\[ATTACHED_FILE_META\s+([^\]]+)\]", tail))
    if metas:
        for raw_m in metas:
            raw_attrs = raw_m.group(1) or ""
            attrs = dict(re.findall(r'([a-z0-9_]+)\s*=\s*"([^"]*)"', raw_attrs, flags=re.IGNORECASE))
            name = attrs.get("name") or "file"
            kind = attrs.get("kind") or "file"
            stored = attrs.get("stored") or ""
            stored_bit = f", stored: {stored}" if stored else ""
            stubs.append(f"{raw_m.group(0)}\n[Previously attached & read once: {name} ({kind}{stored_bit})]")
    else:
        for m in re.finditer(r"(?m)^File:\s+([^\r\n\[]+)", tail):
            stubs.append(f"[Previously attached & read once: {m.group(1).strip()}]")
    parts = [p for p in [head, "\n".join(stubs), "\n".join(ocr_markers)] if p]
    return "\n\n".join(parts)


class ContextService:
    def __init__(self, path: Path | None = None, session_id: str | None = None):
        if path is None:
            local_app_data = os.environ.get("LOCALAPPDATA") or str(Path.home())

            path = (
                Path(local_app_data)
                / "Palace"
                / "session_context.jsonl"
            )

        self.path = Path(path)
        self.session_id = session_id or self.path.stem
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def append(
        self,
        role: str,
        content: str,
        *,
        speaker_id: str | None = None,
        provider_id: str = "",
        model_id: str = "",
        phase: str | None = None,
        exchange_id: str | None = None,
        sequence: int = 1,
        reply_to_message_id: str | None = None,
        context_message_ids: list[str] | None = None
    ) -> str:
        message_id = str(uuid4())
        resolved_phase = phase or ("prompt" if role == "user" else "synthesis")
        resolved_speaker = speaker_id or (
            "user" if role == "user" else (provider_id or "palace")
        )
        entry: dict[str, Any] = {
            "id": message_id,
            "message_id": message_id,
            "session_id": self.session_id,
            "exchange_id": exchange_id or message_id,
            "sequence": sequence,
            "speaker_id": resolved_speaker,
            "role": role,
            "provider_id": provider_id,
            "model_id": model_id,
            "phase": resolved_phase,
            "reply_to_message_id": reply_to_message_id,
            "context_message_ids": list(context_message_ids or []),
            "timestamp": datetime.now().isoformat(),
            "content": content,
        }
        if reply_to_message_id:
            entry["reply_to"] = reply_to_message_id

        with _CONTEXT_WRITE_LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open(
                "a",
                encoding="utf-8"
            ) as file:
                file.write(
                    json.dumps(entry)
                    + "\n"
                )

        return message_id

    def append_exchange(
        self,
        question: str,
        answer: str,
        *,
        speaker_messages: list[dict[str, Any]] | None = None,
        contributors: list[str] | None = None,
        answer_speaker_id: str = "palace",
        answer_phase: str = "synthesis",
        metadata: dict[str, Any] | None = None,
    ) -> tuple[str, str]:
        """Persist the user's question, any peer speaker messages, and the final answer."""
        timestamp = datetime.now().isoformat()
        exchange_id = str(uuid4())
        question_id = str(uuid4())
        answer_id = str(uuid4())
        resolved_contributors = list(contributors or [])
        if not resolved_contributors and speaker_messages:
            for item in speaker_messages:
                sp = str(item.get("provider_id") or item.get("speaker_id") or "")
                if sp and sp not in resolved_contributors:
                    resolved_contributors.append(sp)

        entries: list[dict[str, Any]] = [
            {
                "id": question_id,
                "message_id": question_id,
                "session_id": self.session_id,
                "exchange_id": exchange_id,
                "sequence": 1,
                "speaker_id": "user",
                "role": "user",
                "provider_id": "",
                "model_id": "",
                "phase": "prompt",
                "reply_to_message_id": None,
                "context_message_ids": [],
                "timestamp": timestamp,
                "content": question,
            }
        ]

        seq = 2
        peer_ids: list[str] = []
        for item in speaker_messages or []:
            msg_id = str(item.get("message_id") or item.get("id") or uuid4())
            peer_ids.append(msg_id)
            reply_to = item.get("reply_to_message_id") or question_id
            ctx_ids = list(item.get("context_message_ids") or [question_id])
            speaker_id = str(item.get("speaker_id") or item.get("provider_id") or "assistant")
            entries.append(
                {
                    "id": msg_id,
                    "message_id": msg_id,
                    "session_id": self.session_id,
                    "exchange_id": exchange_id,
                    "sequence": seq,
                    "speaker_id": speaker_id,
                    "role": "assistant",
                    "provider_id": str(item.get("provider_id") or speaker_id),
                    "model_id": str(item.get("model_id") or ""),
                    "phase": str(item.get("phase") or "initial"),
                    "reply_to": reply_to,
                    "reply_to_message_id": reply_to,
                    "context_message_ids": ctx_ids,
                    "timestamp": item.get("timestamp") or timestamp,
                    "content": str(item.get("content") or ""),
                }
            )
            seq += 1

        answer_entry: dict[str, Any] = {
            "id": answer_id,
            "message_id": answer_id,
            "session_id": self.session_id,
            "exchange_id": exchange_id,
            "sequence": seq,
            "speaker_id": answer_speaker_id or "palace",
            "role": "assistant",
            "provider_id": answer_speaker_id or "palace",
            "model_id": "",
            "phase": answer_phase or "synthesis",
            "reply_to": question_id,
            "reply_to_message_id": question_id,
            "context_message_ids": [question_id, *peer_ids],
            "contributors": resolved_contributors,
            "timestamp": timestamp,
            "content": answer,
        }
        if isinstance(metadata, dict) and metadata:
            answer_entry["metadata"] = dict(metadata)
        entries.append(answer_entry)

        with _CONTEXT_WRITE_LOCK:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as file:
                file.write("".join(json.dumps(entry) + "\n" for entry in entries))

        return question_id, answer_id

    def get_latest_pending_proposal(self) -> dict[str, Any] | None:
        """Return an open application-owned proposal only when the immediately preceding exchange offered one."""
        try:
            messages = self.read_messages()
        except Exception:
            return None
        if not messages:
            return None
        for entry in reversed(messages):
            role = entry.get("role")
            if role == "user":
                return None
            if role == "assistant" and entry.get("phase") in {"synthesis", "initial"}:
                meta = entry.get("metadata")
                if not isinstance(meta, dict):
                    return None
                prop = meta.get("pending_proposal")
                if (
                    isinstance(prop, dict)
                    and prop.get("status") == "open"
                    and prop.get("kind") == "palace_patch_plan"
                ):
                    return dict(prop)
                return None
        return None

    def read_messages(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        messages: list[dict[str, Any]] = []
        seq = 1
        with self.path.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                raw = json.loads(line)
                messages.append(
                    normalize_message_entry(
                        raw,
                        default_session_id=self.session_id,
                        default_sequence=seq,
                    )
                )
                seq += 1
        return messages

    def read_entry(self, entry_id: str) -> dict | None:
        """Resolve a source ID to its full stored entry, without prompt clipping.

        Older entries without IDs remain readable as context. They are not
        rewritten or assigned unstable IDs during a read.
        """
        if not isinstance(entry_id, str) or not entry_id.strip():
            raise ValueError("A non-empty source ID is required")
        if not self.path.exists():
            return None
        found = None
        seq = 1
        with self.path.open(encoding="utf-8") as file:
            for line in file:
                if not line.strip():
                    continue
                raw = json.loads(line)
                entry = normalize_message_entry(
                    raw,
                    default_session_id=self.session_id,
                    default_sequence=seq,
                )
                seq += 1
                if entry.get("id") == entry_id or entry.get("message_id") == entry_id:
                    if found is not None:
                        raise ValueError("Duplicate session source ID")
                    found = entry
        return found

    def load_recent(self, max_chars: int = 48000, *, include_peer_drafts: bool = False) -> str:
        """Return the newest history within a strict prompt character budget.

        Council optimization: Prioritizes HOT entries ('prompt' and 'synthesis' phases), skips
        redundant intermediate peer drafts ('initial', 'peer_reply') whenever an exchange already
        has a synthesized final answer, compacts internal `[POST-REBOOT CONTINUATION]` steps so
        automated reboots never push human design instructions out of context, and uses tail-seek
        chunk reading on large (>128 KB) logs.
        """
        if max_chars <= 0 or not self.path.exists():
            return ""

        def _collect_from_text(raw_text: str, *, drop_first_partial: bool) -> tuple[str, bool]:
            lines = raw_text.splitlines()
            if drop_first_partial and lines:
                lines = lines[1:]
            parsed_entries: list[dict[str, Any]] = []
            exchanges_with_synthesis: set[str] = set()
            internal_reboot_exchanges: set[str] = set()
            for idx, line in enumerate(lines, start=1):
                if not line.strip():
                    continue
                raw = json.loads(line)
                entry = normalize_message_entry(
                    raw,
                    default_session_id=self.session_id,
                    default_sequence=idx,
                )
                parsed_entries.append(entry)
                if entry.get("phase") == "synthesis" and entry.get("exchange_id"):
                    exchanges_with_synthesis.add(str(entry["exchange_id"]))
                if entry.get("role") == "user" and "[POST-REBOOT CONTINUATION" in str(entry.get("content") or "").upper():
                    if entry.get("exchange_id"):
                        internal_reboot_exchanges.add(str(entry["exchange_id"]))

            entries: list[str] = []
            remaining = max_chars
            hit_budget = False
            for entry in reversed(parsed_entries):
                phase = entry.get("phase")
                eid = str(entry.get("exchange_id") or "")
                if (
                    not include_peer_drafts
                    and phase in {"initial", "peer_reply"}
                    and eid in exchanges_with_synthesis
                ):
                    continue
                if eid and eid in internal_reboot_exchanges:
                    if entry.get("role") == "user":
                        continue
                    first_ln = next((ln.strip() for ln in str(entry.get("content") or "").splitlines() if ln.strip()), "")
                    compact_note = f"ASSISTANT: [Post-reboot verification completed: {first_ln[:160]}]"
                    sep_c = 2 if entries else 0
                    if remaining - sep_c > len(compact_note):
                        entries.append(compact_note)
                        remaining -= sep_c + len(compact_note)
                    continue
                speaker = entry.get("speaker_id") or entry["role"]
                label = (
                    "USER"
                    if entry["role"] == "user"
                    else (
                        "ASSISTANT"
                        if speaker in {"assistant", "palace"}
                        else f"ASSISTANT ({speaker.upper()})"
                    )
                )
                prefix = f"{label}: "
                separator = 2 if entries else 0
                available = remaining - separator
                if available <= len(prefix):
                    hit_budget = True
                    break
                raw_content = (
                    _compact_historical_attachments(entry["content"])
                    if entry["role"] == "user"
                    else entry["content"]
                )
                text = prefix + raw_content
                clipped = len(text) > available
                if clipped:
                    text = prefix + raw_content[:available - len(prefix)]
                entries.append(text)
                remaining -= separator + len(text)
                if clipped or remaining <= 0:
                    hit_budget = True
                    break
            return "\n\n".join(reversed(entries)), hit_budget

        file_size = self.path.stat().st_size
        if file_size <= 131_072:
            res_txt, _ = _collect_from_text(self.path.read_text(encoding="utf-8"), drop_first_partial=False)
            return res_txt

        chunk_bytes = max(131_072, max_chars * 12)
        while True:
            read_from = max(0, file_size - chunk_bytes)
            with self.path.open("rb") as fh:
                if read_from > 0:
                    fh.seek(read_from)
                raw_bytes = fh.read()
            res_txt, hit_budget = _collect_from_text(
                raw_bytes.decode("utf-8", errors="replace"),
                drop_first_partial=(read_from > 0),
            )
            if hit_budget or read_from == 0:
                return res_txt
            chunk_bytes *= 2

    def get_peer_drafts(self, exchange_id: str | None = None, message_id: str | None = None) -> list[dict[str, Any]]:
        """Retrieve intermediate peer deliberation drafts ('initial', 'peer_reply') on demand by ID."""
        if not self.path.exists():
            return []
        all_msgs = self.read_messages()
        if message_id:
            return [m for m in all_msgs if m.get("id") == message_id or m.get("message_id") == message_id]
        if exchange_id:
            return [
                m for m in all_msgs
                if m.get("exchange_id") == exchange_id and m.get("phase") in {"initial", "peer_reply"}
            ]
        return [m for m in all_msgs if m.get("phase") in {"initial", "peer_reply"}]
