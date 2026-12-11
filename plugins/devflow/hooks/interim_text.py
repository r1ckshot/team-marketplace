#!/usr/bin/env python3
"""UserPromptSubmit: reminds Claude (never blocks) when the previous reply talked between tool calls.

Counted: in the last completed assistant turn (everything after the last real user prompt),
a `text` block, or a non-empty `thinking` block, that is followed by at least one more
`tool_use` block. Text after the last tool call is the allowed summary.
Why not a Stop hook: Stop with a reminder sends Claude back to work, which forces one more
message, and the goal is the opposite.

When the new prompt starts with "begin", a one-line kickoff note is injected instead of
treating the first interim message of the previous turn as a violation of that turn.
Fails OPEN: any error means no output and exit 0.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

QUOTE_CHARS = 60
BEGIN_RE = re.compile(r"^\s*begin\b", re.I)


def is_begin(text: object) -> bool:
    """True when text is a string starting with the "begin" keyword."""
    return isinstance(text, str) and bool(BEGIN_RE.match(text))


def _content(entry: dict) -> object:
    """Return the message content of a transcript entry, or None."""
    msg = entry.get("message")
    return msg.get("content") if isinstance(msg, dict) else None


def is_prompt(entry: dict) -> bool:
    """True when the entry is a real user prompt rather than meta or tool output."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isSidechain"):
        return False
    c = _content(entry)
    if isinstance(c, str):
        return bool(c.strip())
    if isinstance(c, list):
        types = [b.get("type") for b in c if isinstance(b, dict)]
        return "text" in types and "tool_result" not in types
    return False


def prompt_text(entry: dict) -> str:
    """Return the text of a prompt entry, joining text blocks when needed."""
    c = _content(entry)
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "\n".join(str(b.get("text", "")) for b in c if isinstance(b, dict) and b.get("type") == "text")
    return ""


def last_turn(text: str) -> tuple[list[dict], str]:
    """(blocks of the last completed assistant turn in order, the prompt that started it)."""
    entries: list[dict] = []
    for line in text.split("\n"):
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            entries.append(obj)
    end = len(entries)
    # the new prompt may already be in the transcript: the turn then ends before it
    while end > 0 and entries[end - 1].get("type") != "assistant":
        if is_prompt(entries[end - 1]):
            end -= 1
            break
        end -= 1
    blocks: list[dict] = []
    prompt = ""
    for i in range(end - 1, -1, -1):
        e = entries[i]
        if is_prompt(e):
            prompt = prompt_text(e)
            break
        if e.get("type") != "assistant" or e.get("isSidechain"):
            continue
        c = _content(e)
        if isinstance(c, list):
            blocks[0:0] = [b for b in c if isinstance(b, dict)]
    return blocks, prompt


def spoken(block: dict) -> str:
    """Return the trimmed text or thinking content of a block, or an empty string."""
    if block.get("type") == "text":
        return str(block.get("text") or "").strip()
    if block.get("type") == "thinking":
        return str(block.get("thinking") or "").strip()
    return ""


def interim_messages(blocks: list[dict]) -> list[str]:
    """Return spoken texts that occur before the last tool call in the blocks."""
    last_tool = max((i for i, b in enumerate(blocks) if b.get("type") == "tool_use"), default=-1)
    return [s for s in (spoken(b) for b in blocks[: max(last_tool, 0)]) if s]


def evaluate(data: dict) -> str | None:
    """Reminder text for a parsed UserPromptSubmit input, or None."""
    notes: list[str] = []
    path = data.get("transcript_path")
    if isinstance(path, str) and os.path.isfile(path):
        blocks, prompt = last_turn(C.tail_text(path))
        interim = interim_messages(blocks)[1 if is_begin(prompt) else 0 :]
        if interim:
            q = re.sub(r"\s+", " ", interim[0])[:QUOTE_CHARS]
            notes.append(
                f'Last reply talked between tool calls ("{q}"). '
                "Rule: silent between tool calls; report only when a block is done."
            )
    if is_begin(data.get("prompt")):
        notes.append("Begin: say in one line what this session will do and what you need from the user, then work silently.")
    return "\n".join(notes) if notes else None


def main() -> int:
    """Read the hook input, inject any reminder, and always return 0."""
    try:
        text = evaluate(json.loads(C.read_stdin() or "{}"))
        if text:
            C.add_context("UserPromptSubmit", text)
    except Exception:  # noqa: BLE001 - never block a prompt
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
