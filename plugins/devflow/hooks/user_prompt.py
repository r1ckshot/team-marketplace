#!/usr/bin/env python3
"""UserPromptSubmit dispatcher: context_guard + interim_text in one process.

Combines both additionalContext texts (newline separated). Never blocks; fails open.
The transcript tail is read once and shared (see _common.tail_text).
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402


def main() -> int:
    """Run context_guard and interim_text, emitting merged additionalContext."""
    try:
        data = C.json.loads(C.read_stdin() or "{}")
        if not isinstance(data, dict):
            return 0
        texts: list[str] = []
        try:
            import context_guard as X

            res = X.evaluate(dict(data, hook_event_name="UserPromptSubmit"))
            if res:
                texts.append(res[1])
        except Exception:  # noqa: BLE001
            pass
        try:
            import interim_text as Y

            t = Y.evaluate(data)
            if t:
                texts.append(t)
        except Exception:  # noqa: BLE001
            pass
        if texts:
            C.add_context("UserPromptSubmit", "\n".join(texts))
    except Exception:  # noqa: BLE001 - never block a prompt
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
