#!/usr/bin/env python3
"""PreToolUse (Bash): checks the message of every `git commit` BEFORE it runs.

Checks (see `commit` in .claude/devflow.json):
  - Conventional Commits subject `type(scope)!: description` (conventional: true)
  - ASCII only, subject <= maxSubject, no body except trailer lines
  - --no-verify / -n is forbidden
  - trailer "required": exactly `Co-Authored-By: Claude <Model> <noreply@anthropic.com>`
    where <Model> is the REAL model read from the session transcript (any `Claude ...`
    trailer is accepted when the model cannot be determined); "forbidden": no
    Co-Authored-By at all; "optional": not checked.

A message that cannot be read from the command (-F file, editor, --amend without -m,
$VAR) is not checked. Fails OPEN: any internal error exits 0. Violation = exit 2.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

TYPES = "feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert"
SUBJECT_RE = re.compile(rf"^(?:(?:{TYPES})(?:\([^()\s]+\))?!?: \S|Revert \"\S|Merge (?:branch|pull request|remote-tracking branch) \S)")
TRAILER_LINE_RE = re.compile(r"^([A-Za-z][A-Za-z -]*?):\s+\S")
ALLOWED_TRAILER_KEYS = {
    "co-authored-by", "signed-off-by", "reviewed-by", "acked-by", "tested-by",
    "fixes", "closes", "resolves", "refs", "see-also", "breaking change", "breaking-change",
}  # fmt: skip
GENERIC_CLAUDE_RE = re.compile(r"^Co-Authored-By: Claude \S.* <noreply@anthropic\.com>$")
MODEL_RE = re.compile(r'"model"\s*:\s*"(claude-[A-Za-z0-9.\-]+(?:\[[^\]"]*\])?)"')


def model_name(model_id: str) -> str | None:
    """claude-opus-5-5-20260101 -> 'Opus 5.5'; claude-sonnet-5 -> 'Sonnet 5'."""
    m = re.sub(r"\[[^\]]*\]$", "", model_id.strip())
    m = re.sub(r"^claude-", "", m)
    m = re.sub(r"-(?:\d{8}|latest)$", "", m)
    parts = [p for p in m.split("-") if p]
    family = next((p for p in parts if re.match(r"^[A-Za-z]+$", p)), None)
    if not family:
        return None
    nums = [p for p in parts if p.isdigit()]
    name = family.capitalize()
    return f"{name} {'.'.join(nums)}" if nums else name


def real_model(transcript_path: str | None) -> str | None:
    if not transcript_path or not isinstance(transcript_path, str):
        return None
    try:
        if not os.path.isfile(transcript_path):
            return None
        for entry in C.iter_assistant_entries_reversed(transcript_path):
            msg = entry.get("message")
            mid = msg.get("model") if isinstance(msg, dict) else None
            if isinstance(mid, str) and mid.startswith("claude-"):
                return model_name(mid)
    except Exception:  # noqa: BLE001
        return None
    return None


# --- message extraction -------------------------------------------------------

_SUBST_HEREDOC = re.compile(r"^\$\(\s*cat\s*<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1[ \t]*\n(.*?)\n[ \t]*\2[ \t]*\n?\s*\)$", re.S)


def _word_message(w: C.Word) -> str | None:
    m = _SUBST_HEREDOC.match(w.text)
    if m:
        return m.group(3)
    if w.expands:
        return None
    return w.text


def extract_message(op: C.Op) -> str | None:
    """Message as git would store it, or None when it cannot be read."""
    words = op.words
    paras: list[str] = []
    extra: list[str] = []  # --trailer values
    file_stdin = False
    i = 0
    while i < len(words):
        t = words[i].text
        if t in ("--message", "-m") or re.match(r"^-[A-Za-z]*m$", t):
            if i + 1 >= len(words):
                return None
            m = _word_message(words[i + 1])
            if m is None:
                return None
            paras.append(m)
            i += 2
            continue
        if t == "--trailer" and i + 1 < len(words):
            extra.append(words[i + 1].text.strip())
            i += 2
            continue
        if t.startswith("--trailer="):
            extra.append(t[len("--trailer="):].strip())
            i += 1
            continue
        if t.startswith("--message="):
            if words[i].expands:
                return None
            paras.append(t[len("--message="):])
        elif re.match(r"^-m.+", t) and not t.startswith("--"):
            if words[i].expands:
                return None
            paras.append(t[2:])
        elif t in ("-F", "--file") or re.match(r"^-[A-Za-z]*F$", t):
            nxt = words[i + 1].text if i + 1 < len(words) else ""
            if nxt == "-" and op.seg.heredocs:
                file_stdin = True
                i += 2
                continue
            return None
        elif t.startswith("--file="):
            return None
        elif t in ("-C", "-c", "--reuse-message", "--reedit-message", "-e", "--edit", "-t", "--template"):
            return None
        i += 1
    if file_stdin and not paras:
        return op.seg.heredocs[0]
    if not paras:
        return None
    return "\n\n".join(paras + (["\n".join(extra)] if extra else []))


def has_no_verify(op: C.Op) -> bool:
    skip_next = False
    for w in op.words:
        t = w.text
        if skip_next:
            skip_next = False
            continue
        if t == "--no-verify":
            return True
        if t in ("-m", "--message", "-F", "--file", "-C", "-c", "-t"):
            skip_next = True
            continue
        if re.match(r"^-[A-Za-z]+$", t):
            letters = t[1:]
            cut = re.search(r"[mFCct]", letters)
            head = letters[: cut.start()] if cut else letters
            if "n" in head:
                return True
            if cut and cut.start() == len(letters) - 1:
                skip_next = True
    return False


# --- checks -------------------------------------------------------------------


def check_message(message: str, commit_cfg: dict, model: str | None) -> tuple[list[str], str]:
    problems: list[str] = []
    lines = message.replace("\r\n", "\n").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    expected = (
        f"Co-Authored-By: Claude {model} <noreply@anthropic.com>"
        if model
        else "Co-Authored-By: Claude <Model> <noreply@anthropic.com>"
    )
    if not lines:
        return problems, expected
    subject = lines[0]
    if not message.isascii():
        problems.append("message must be ASCII only")
    if commit_cfg["conventional"] and not SUBJECT_RE.match(subject):
        problems.append(f"subject must be `type(scope)!: description` with type one of {TYPES.replace('|', '/')}")
    if len(subject) > commit_cfg["maxSubject"]:
        problems.append(f"subject is {len(subject)} chars, limit {commit_cfg['maxSubject']}")
    rest = [ln.strip() for ln in lines[1:] if ln.strip()]
    trailers: list[str] = []
    for ln in rest:
        m = TRAILER_LINE_RE.match(ln)
        if m and m.group(1).strip().lower() in ALLOWED_TRAILER_KEYS:
            trailers.append(ln)
        else:
            problems.append(f"no body allowed, only trailer lines: {ln[:50]!r}")
            break
    claude = [t for t in trailers if t.lower().startswith("co-authored-by:")]
    mode = commit_cfg["trailer"]
    if mode == "forbidden":
        if claude:
            problems.append("Co-Authored-By trailer is forbidden in this project")
    elif mode == "required":
        mine = [t for t in claude if re.match(r"(?i)^co-authored-by:\s*claude\b", t)]
        if model:
            if expected not in mine or len(mine) != 1:
                found = f" (found: {mine[0][:70]!r})" if mine else ""
                problems.append(f"trailer must be exactly `{expected}`{found}")
        else:
            if len(mine) != 1 or not GENERIC_CLAUDE_RE.match(mine[0]):
                problems.append("missing trailer `Co-Authored-By: Claude <Model> <noreply@anthropic.com>`")
    return problems, expected


def evaluate(data: dict) -> str | None:
    """Block message for a parsed hook input, or None. Fails open."""
    try:
        ti = data.get("tool_input") or {}
        cmd = ti.get("command") if isinstance(ti, dict) else None
        if not isinstance(cmd, str) or "commit" not in cmd:
            return None
        ops = [o for o in C.git_ops(cmd) if o.kind == "commit"]
        if not ops:
            return None
        cfg, _ = C.load_config(C.project_dir(data))
        ccfg = cfg["commit"]
        model = real_model(data.get("transcript_path")) if ccfg["trailer"] == "required" else None
        problems: list[str] = []
        expected = ""
        for op in ops:
            if has_no_verify(op):
                problems.append("--no-verify / -n skips every gate; fix the cause instead")
            msg = extract_message(op)
            if msg is None:
                continue
            p, expected = check_message(msg, ccfg, model)
            problems.extend(p)
        if not problems:
            return None
        lines = ["devflow commit_format: commit stopped."] + [f"  - {p}" for p in dict.fromkeys(problems)]
        if ccfg["trailer"] == "required":
            trailer = expected or "Co-Authored-By: Claude <Model> <noreply@anthropic.com>"
            lines.append(f'Use: git commit -m "type(scope): subject" -m "{trailer}"')
        else:
            lines.append('Use: git commit -m "type(scope): subject"')
        return "\n".join(lines)
    except Exception:  # noqa: BLE001 - format hook fails open
        return None


def main() -> int:
    try:
        data = json.loads(C.read_stdin())
        msg = evaluate(data)
    except Exception:  # noqa: BLE001
        return 0
    return C.block(msg) if msg else 0


if __name__ == "__main__":
    sys.exit(main())
