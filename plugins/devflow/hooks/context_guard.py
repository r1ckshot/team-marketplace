#!/usr/bin/env python3
"""UserPromptSubmit + PostToolUse: tells Claude once when the context grows large.

Current context = usage of the last main-chain assistant message in the transcript:
input_tokens + cache_creation_input_tokens + cache_read_input_tokens.
Thresholds `context.soft` / `context.hard` come from .claude/devflow.json
(defaults 200000 / 250000). Each level fires once per session (state file keyed by
session_id). The counter resets after /compact (context well below soft).
A prompt like "work until it's done" silences both levels for the rest of the
session; only one notice remains at KEEP_GOING_LIMIT.
Never blocks; fails OPEN.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

RESET_FRACTION = 0.6  # below this share of `soft` the flags are cleared (after /compact)
STATE_MAX_AGE = 14 * 24 * 3600
KEEP_GOING_LIMIT = 300_000
_KEEP_GOING_RE = re.compile(
    r"\b(?:work(?:ing)?|keep going)\b[^.!?\n]{0,20}?\b(?:un)?till?\b[^.!?\n]{0,15}?\b(?:done|finished)\b"
    r"|\b(?:прац|роби)\w*[^.!?\n]{0,20}?(?:до кінця|(?:доки|поки) не (?:закінч|зроб|заверш))",
    re.IGNORECASE,
)


def last_context_tokens(transcript: str) -> int | None:
    for entry in C.iter_assistant_entries_reversed(transcript):
        msg = entry.get("message")
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if not isinstance(usage, dict):
            continue
        total = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        if total > 0:  # zero usage = synthetic message
            return total
    return None


def state_dir() -> str:
    base = os.environ.get("CLAUDE_PLUGIN_DATA")
    return os.path.join(base, "state") if base else os.path.join(os.environ.get("TMPDIR") or os.environ.get("TEMP") or os.environ.get("TMP") or "/tmp", "devflow-state")


def load_state(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            obj = json.load(fh)
        return obj if isinstance(obj, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_state(directory: str, path: str, state: dict) -> None:
    os.makedirs(directory, exist_ok=True)
    state["ts"] = time.time()
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(state, fh)
    try:  # best-effort cleanup of old session files
        now = time.time()
        for name in os.listdir(directory):
            fp = os.path.join(directory, name)
            if name.startswith("context-") and now - os.path.getmtime(fp) > STATE_MAX_AGE:
                os.remove(fp)
    except Exception:  # noqa: BLE001
        pass


def evaluate(data: dict) -> tuple[str, str] | None:
    """(event, text) to inject, or None. Updates the once-per-session state."""
    directory = state_dir()
    path = os.path.join(directory, f"context-{C.session_key(str(data.get('session_id') or ''))}.json")
    state = load_state(path)
    prompt = data.get("prompt")
    # Recorded before the transcript is read: the first prompt has no usage yet.
    if isinstance(prompt, str) and not state.get("keep_going") and _KEEP_GOING_RE.search(prompt):
        state["keep_going"] = True
        save_state(directory, path, state)

    tp = data.get("transcript_path")
    if not isinstance(tp, str) or not os.path.isfile(tp):
        return None
    ctx = last_context_tokens(tp)
    if ctx is None:
        return None
    cfg, _ = C.load_config(C.project_dir(data))
    soft, hard = cfg["context"]["soft"], cfg["context"]["hard"]

    keep_going = bool(state.get("keep_going"))
    if ctx < soft * RESET_FRACTION:
        if state.get("soft") or state.get("hard"):
            save_state(directory, path, {"keep_going": True} if keep_going else {})
        return None

    if keep_going:
        hard = max(hard, KEEP_GOING_LIMIT)
        level = "max" if ctx >= hard else None
    else:
        level = "hard" if ctx >= hard else "soft" if ctx >= soft else None
    if level is None or state.get(level):
        return None
    state["soft"] = True
    if level != "soft":
        state[level] = state["hard"] = True
    save_state(directory, path, state)

    n = round(ctx / 1000)
    if level != "soft":
        text = f"Context {n}k \u2265 {hard // 1000}k: stop and wrap now."
    else:
        text = (
            f"Context {n}k \u2265 {soft // 1000}k. If the current block of work fits within "
            f"{hard // 1000}k, say 'finishing up to {hard // 1000}k' and finish it; "
            "otherwise run the wrap skill and propose a new session."
        )
    event = data.get("hook_event_name")
    if event not in ("UserPromptSubmit", "PostToolUse"):
        event = "UserPromptSubmit"
    return event, text


def main() -> int:
    try:
        res = evaluate(json.loads(C.read_stdin()))
        if res:
            C.add_context(res[0], res[1])
    except Exception:  # noqa: BLE001 - context hook fails open
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
