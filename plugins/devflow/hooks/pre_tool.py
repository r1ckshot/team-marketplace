#!/usr/bin/env python3
"""PreToolUse dispatcher: one process for secrets_guard, git_gate and commit_format.

Runs the three checks in-process and returns the strictest result:
block (exit 2, reasons combined on stderr) > ask (JSON, reasons combined) > no output.
Modules are imported lazily, so a Read of a normal file only loads secrets_guard and a Bash
command without git/gh/commit never loads the git machinery.
Fail-closed parts (secrets, git) stay fail-closed here; commit_format fails open.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402


def run(raw: str) -> tuple[list[str], list[str]]:
    """(block messages, ask reasons) for one raw hook input."""
    blocks: list[str] = []
    asks: list[str] = []
    import secrets_guard as S

    try:
        data = C.json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except Exception:  # noqa: BLE001 - unparseable: fail closed where relevant
        m = S.unparseable(raw)
        if m:
            blocks.append(m)
        if "git" in raw or "gh" in raw:
            import git_gate as G

            r = G.unparseable(raw)
            if r:
                asks.append(r)
        return blocks, asks

    try:
        m = S.evaluate(data)
    except Exception:  # noqa: BLE001
        m = S.unparseable(raw)
    if m:
        blocks.append(m)

    if data.get("tool_name") == "Bash":
        ti = data.get("tool_input")
        cmd = ti.get("command") if isinstance(ti, dict) else None
        if isinstance(cmd, str):
            if "git" in cmd or "gh" in cmd:
                import git_gate as G

                try:
                    r = G.evaluate(data)
                except Exception:  # noqa: BLE001 - a guard must not fail open
                    r = G.unparseable(raw)
                if r:
                    asks.append(r)
            if "commit" in cmd:
                import commit_format as F

                m = F.evaluate(data)
                if m:
                    blocks.append(m)
    return blocks, asks


def main() -> int:
    """Read hook input from stdin, dispatch checks, and return the exit code."""
    raw = C.read_stdin()
    try:
        blocks, asks = run(raw)
    except Exception:  # noqa: BLE001 - last resort: fail closed if the input mentions a secret file
        low = raw.lower()
        if any(t in low for t in (".env", ".pem", ".key", "id_rsa", "id_ed25519", "credentials", "secrets.y", "printenv")):
            return C.block("devflow pre_tool: internal error while the input mentions a protected file; blocked to be safe.")
        return 0
    if blocks:
        return C.block("\n".join(blocks))
    if asks:
        print(C.ask_json("; ".join(dict.fromkeys(asks))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
