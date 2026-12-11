#!/usr/bin/env python3
"""PreToolUse (Bash): ask before git commit / push / merge and `gh pr merge`.

Policy comes from `git` in .claude/devflow.json (default "ask"):
  ask    - ask on commit, push, merge and gh pr merge
  commit - commits pass; ask on push, on merge into main/master and on gh pr merge
  branch - commits and pushes to non-main branches pass; ask on commit/push/merge
           on main or master (explicit refspec or current branch) and on gh pr merge;
           also ask on force pushes, --all/--mirror, and when the branch is unknown
  full   - no decision at all

Never answers "allow": the output is either an "ask" decision or nothing.
Fails closed: if anything goes wrong and the input mentions git/gh write verbs, it asks.
Commands that leave the project directory (cd / git -C elsewhere, --git-dir) are asked
about because this project's policy does not describe that repository.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

MAIN = {"main", "master"}
_TRIGGER = re.compile(r"\bgit\b[^;&|\n]*?\b(?:commit|push|merge)\b|\bgh\b[^;&|\n]*?\b(?:pr|api)\b")
_PUSH_ARG_OPTS = {"--repo", "-o", "--push-option", "--receive-pack", "--exec", "--signed"}


def current_branch(directory: str | None) -> str | None:
    """Current branch name in `directory`, or None if it cannot be determined."""
    if not directory:
        return None
    import subprocess  # lazy: only the branch check needs it

    for args in (["rev-parse", "--abbrev-ref", "HEAD"], ["symbolic-ref", "--short", "HEAD"]):
        try:
            out = subprocess.run(
                ["git", "-C", directory, *args],
                capture_output=True,
                text=True,
                timeout=5,
                stdin=subprocess.DEVNULL,
            )
        except Exception:  # noqa: BLE001
            return None
        name = out.stdout.strip()
        if out.returncode == 0 and name and name != "HEAD":
            return name
    return None


def effective_dir(op: C.Op, proj: str) -> str | None:
    """Directory the op ends up in after applying its cd arguments."""
    cur: str | None = proj
    for t in op.cds:
        cur = C.resolve_dir(cur, t)
    for d in op.c_dirs:
        cur = C.resolve_dir(cur, d)
    return cur


def push_targets(words: list[C.Word]) -> tuple[list[str], dict[str, bool]]:
    """(positional args after `push`, flags)."""
    flags = {"force": False, "all": False, "mirror": False}
    pos: list[str] = []
    skip = False
    for w in words:
        t = w.text
        if skip:
            skip = False
            continue
        if t in _PUSH_ARG_OPTS:
            skip = True
        elif t.startswith("--force") or t == "-f" or re.match(r"^-[A-Za-z]*f[A-Za-z]*$", t):
            flags["force"] = True
        elif t in ("--all", "--branches"):
            flags["all"] = True
        elif t == "--mirror":
            flags["mirror"] = True
        elif t.startswith("-"):
            continue
        else:
            pos.append(t)
    return pos, flags


def refspec_hits_main(spec: str, current: str | None) -> bool | None:
    """True/False, or None when the target cannot be known."""
    s = spec.lstrip("+")
    target = s.split(":", 1)[1] if ":" in s else s
    if target == "" and ":" in s:
        target = s.split(":", 1)[0]
    if target == "HEAD":
        if current is None:
            return None
        target = current
    if any(ch in target for ch in "*?["):
        return True
    target = re.sub(r"^refs/heads/", "", target)
    return target in MAIN


def decide_op(op: C.Op, policy: str, proj: str) -> str | None:
    """Ask reason for a single git/gh op under `policy`, or None to stay silent."""
    kind = op.kind
    if kind == "gh_pr_merge":
        return "gh pr merge needs confirmation"
    if kind not in ("commit", "push", "merge"):
        return None
    if kind == "merge" and any(w.text in ("--abort", "--quit") for w in op.words):
        return None
    if policy == "ask":
        return f"git {kind} needs confirmation (devflow git policy: ask)"
    directory = effective_dir(op, proj)
    leaves = op.opaque_dir or directory is None or not C.is_inside(directory, proj)
    if leaves:
        return f"git {kind} leaves the project directory; devflow policy '{policy}' does not cover that repository"
    if policy == "commit":
        if kind == "commit":
            return None
        if kind == "push":
            return "git push needs confirmation (devflow git policy: commit)"
        branch = current_branch(directory)
        if branch is None or branch in MAIN:
            return "git merge into main/master (or unknown branch) needs confirmation"
        return None
    # policy == "branch"
    branch = current_branch(directory)
    if kind in ("commit", "merge"):
        if branch is None:
            return f"git {kind}: cannot determine the current branch; confirm"
        if branch in MAIN:
            return f"git {kind} on {branch} needs confirmation (devflow git policy: branch)"
        return None
    pos, flags = push_targets(op.words)
    if flags["all"] or flags["mirror"]:
        return "git push --all/--mirror may update main; confirm"
    if flags["force"]:
        return "force push needs confirmation"
    specs = pos[1:]
    if specs:
        for sp in specs:
            hit = refspec_hits_main(sp, branch)
            if hit is None:
                return "git push HEAD: cannot determine the current branch; confirm"
            if hit:
                return "git push to main/master needs confirmation"
        return None
    if branch is None:
        return "git push: cannot determine the current branch; confirm"
    if branch in MAIN:
        return f"git push from {branch} needs confirmation"
    return None


def unparseable(raw: str) -> str | None:
    """Fail-closed reason for input that could not be parsed but mentions git/gh write verbs."""
    if (re.search(r"\bgit\b", raw) and re.search(r"commit|push|merge", raw)) or re.search(r"\bgh\b.*\bmerge\b", raw):
        return "devflow git_gate could not read its input; confirm by hand"
    return None


def evaluate(data: dict) -> str | None:
    """Combined ask reason for a parsed hook input, or None for no decision."""
    ti = data.get("tool_input") or {}
    cmd = ti.get("command") if isinstance(ti, dict) else None
    if not isinstance(cmd, str) or not ("git" in cmd or "gh" in cmd) or not _TRIGGER.search(cmd):
        return None
    proj = C.project_dir(data)
    cfg, valid = C.load_config(proj)
    policy = cfg["git"] if valid else "ask"
    if policy == "full":
        return None
    reasons: list[str] = []
    for op in C.git_ops(cmd):
        why = decide_op(op, policy, proj)
        if why and why not in reasons:
            reasons.append(why)
    if not reasons:
        return None
    suffix = "" if valid else " (devflow.json is invalid; defaulting to ask)"
    return "; ".join(reasons) + suffix


def main() -> int:
    """Read the hook input, ask when needed, and exit successfully."""
    raw = C.read_stdin()
    try:
        data = json.loads(raw)
        reason = evaluate(data)
    except Exception:  # noqa: BLE001 - a guard must not fail open
        reason = unparseable(raw)
    if reason:
        C.ask(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
