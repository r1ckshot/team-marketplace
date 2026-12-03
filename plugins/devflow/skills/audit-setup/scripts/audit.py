#!/usr/bin/env python3
"""Audit a project's Claude Code setup. Read-only, standard library only.

    python3 audit.py [PROJECT_DIR] [--json]

Reports:
  - estimated startup tokens (chars/4; Cyrillic chars/1.8) of CLAUDE.md (+ @imports),
    always-loaded .claude/rules (no `paths:`), skill and agent descriptions
  - rules over 2 KB without `paths:`
  - one-off / stale allow rules in .claude/settings.local.json
  - agent lint (.claude/agents): model, description length, explicit tools
  - STATE.md <= 60 lines, ROADMAP.md present

Exit code 1 when at least one error was found, else 0.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

RULE_MAX_BYTES = 2048
DESC_HARD = 1024
DESC_WARN = 130
STATE_MAX_LINES = 60
MODELS = {"haiku", "sonnet", "opus", "fable", "inherit"}
CYR = re.compile("[Ѐ-ӿ]")

Finding = tuple[str, str]  # (level, text); level in {"error", "warn"}


def est_tokens(text: str) -> int:
    cyr = len(CYR.findall(text))
    return round(cyr / 1.8 + (len(text) - cyr) / 4)


def read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def split_frontmatter(text: str) -> tuple[dict[str, object], str]:
    """Tiny YAML-subset parser: scalars, folded/literal blocks, `- item` lists."""
    m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n?(.*)$", text, re.S)
    if not m:
        return {}, text
    fm: dict[str, object] = {}
    key: str | None = None
    for line in m.group(1).splitlines():
        km = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line)
        if km and not line.startswith((" ", "\t")):
            key = km.group(1)
            val = km.group(2).strip()
            if val in (">", "|", ">-", "|-", ">+", "|+", ""):
                fm[key] = ""
                continue
            fm[key] = val.strip("\"'")
        elif key is not None and line.strip():
            s = line.strip()
            if s.startswith("- "):
                cur = fm.get(key)
                if not isinstance(cur, list):
                    cur = [] if not cur else [str(cur)]
                cur.append(s[2:].strip().strip("\"'"))
                fm[key] = cur
            else:
                cur = fm.get(key, "")
                fm[key] = (str(cur) + " " + s).strip() if not isinstance(cur, list) else cur
    return fm, m.group(2)


def as_text(v: object) -> str:
    if isinstance(v, list):
        return ", ".join(str(i) for i in v)
    return str(v or "")


# --- CLAUDE.md with imports --------------------------------------------------

IMPORT_RE = re.compile(r"(?<![\w`])@([\w./~\\-]+\.[A-Za-z0-9]+)")


def collect_claude_md(root: Path) -> list[tuple[Path, int]]:
    seen: set[Path] = set()
    out: list[tuple[Path, int]] = []

    def visit(path: Path, depth: int) -> None:
        path = path.resolve()
        if path in seen or not path.is_file() or depth > 5:
            return
        seen.add(path)
        text = read(path)
        out.append((path, est_tokens(text)))
        for rel in IMPORT_RE.findall(text):
            p = Path(rel).expanduser()
            visit(p if p.is_absolute() else path.parent / p, depth + 1)

    for cand in (root / "CLAUDE.md", root / ".claude" / "CLAUDE.md", root / "CLAUDE.local.md"):
        visit(cand, 0)
    return out


# --- settings.local.json ------------------------------------------------------

TEMP_PATH_RE = re.compile(r"(?i)(?:/tmp/|/var/folders/|\\temp\\|appdata\\local\\temp|/private/tmp/|%temp%)")
CONTAINER_RE = re.compile(r"\b[0-9a-f]{12,64}\b")


def audit_settings_local(root: Path) -> list[Finding]:
    path = root / ".claude" / "settings.local.json"
    if not path.is_file():
        return []
    try:
        data = json.loads(read(path))
    except ValueError:
        return [("error", f"{path.name}: invalid JSON")]
    allow = (data.get("permissions") or {}).get("allow") or []
    out: list[Finding] = []
    for rule in allow:
        if not isinstance(rule, str):
            continue
        short = rule if len(rule) <= 70 else rule[:67] + "..."
        why = []
        if len(rule) > 120:
            why.append(f"very long ({len(rule)} chars)")
        if "\n" in rule or "<<" in rule:
            why.append("contains a heredoc or newline")
        if TEMP_PATH_RE.search(rule):
            why.append("absolute temp path")
        if CONTAINER_RE.search(rule) and re.search(r"(?i)docker|podman|container", rule):
            why.append("container ID")
        if why:
            out.append(("warn", f"settings.local.json allow rule is one-off ({', '.join(why)}): {short}"))
    return out


# --- agents --------------------------------------------------------------------


def lint_agent(path: Path) -> list[Finding]:
    out: list[Finding] = []
    fm, _ = split_frontmatter(read(path))
    if not fm:
        return [("error", f"{path.name}: no frontmatter")]
    if fm.get("name") != path.stem:
        out.append(("error", f"{path.name}: name={as_text(fm.get('name'))!r} does not match the file name"))
    desc = as_text(fm.get("description")).strip()
    if not desc:
        out.append(("error", f"{path.name}: no description, the agent will not be seen"))
    elif len(desc) > DESC_HARD:
        out.append(("error", f"{path.name}: description is {len(desc)} chars, hard limit {DESC_HARD}"))
    elif len(desc) > DESC_WARN:
        out.append(("warn", f"{path.name}: description is {len(desc)} chars, over {DESC_WARN} (costs startup tokens)"))
    model = as_text(fm.get("model")).strip()
    if not model:
        out.append(("warn", f"{path.name}: no model, it inherits the session's"))
    elif model not in MODELS:
        out.append(("error", f"{path.name}: unknown model {model!r}; use one of {', '.join(sorted(MODELS))}"))
    tools = [t.strip() for t in as_text(fm.get("tools")).split(",") if t.strip()]
    if not tools:
        out.append(("warn", f"{path.name}: no explicit tools, the agent gets all of them"))
    return out


# --- main audit ----------------------------------------------------------------


def audit(root: Path) -> dict:
    findings: list[Finding] = []
    startup: list[dict] = []

    for path, tok in collect_claude_md(root):
        startup.append({"item": _rel(path, root), "tokens": tok, "kind": "CLAUDE.md"})
        if tok > 4000:
            findings.append(("warn", f"{_rel(path, root)} is about {tok} tokens; keep CLAUDE.md to facts"))

    home_md = Path.home() / ".claude" / "CLAUDE.md"
    if home_md.is_file():
        startup.append({"item": "~/.claude/CLAUDE.md (user level)", "tokens": est_tokens(read(home_md)), "kind": "user"})

    rules_dir = root / ".claude" / "rules"
    if rules_dir.is_dir():
        for rule in sorted(rules_dir.rglob("*.md")):
            text = read(rule)
            fm, _ = split_frontmatter(text)
            scoped = "paths" in fm
            size = len(text.encode("utf-8"))
            if not scoped:
                startup.append({"item": _rel(rule, root), "tokens": est_tokens(text), "kind": "rule (always loaded)"})
                if size > RULE_MAX_BYTES:
                    findings.append(("warn", f"{_rel(rule, root)} is {size} bytes with no `paths:`; add `paths:` or shrink it below {RULE_MAX_BYTES}"))

    skills_dir = root / ".claude" / "skills"
    if skills_dir.is_dir():
        for sk in sorted(skills_dir.glob("*/SKILL.md")):
            fm, _ = split_frontmatter(read(sk))
            desc = as_text(fm.get("description"))
            startup.append({"item": _rel(sk, root) + " (description)", "tokens": est_tokens(as_text(fm.get("name")) + desc), "kind": "skill"})
            if not desc:
                findings.append(("error", f"{_rel(sk, root)}: no description, the skill will not be found"))
            elif len(desc) > DESC_HARD:
                findings.append(("error", f"{_rel(sk, root)}: description is {len(desc)} chars, hard limit {DESC_HARD}"))
            elif len(desc) > DESC_WARN:
                findings.append(("warn", f"{_rel(sk, root)}: description is {len(desc)} chars, over {DESC_WARN}"))

    agents_dir = root / ".claude" / "agents"
    if agents_dir.is_dir():
        for ag in sorted(agents_dir.glob("*.md")):
            fm, _ = split_frontmatter(read(ag))
            startup.append({"item": _rel(ag, root) + " (description)", "tokens": est_tokens(as_text(fm.get("name")) + as_text(fm.get("description"))), "kind": "agent"})
            findings.extend(lint_agent(ag))

    findings.extend(audit_settings_local(root))

    state = next((p for p in (root / "STATE.md", root / "docs" / "STATE.md") if p.is_file()), None)
    if state is None:
        findings.append(("warn", "no STATE.md (repo root or docs/); sessions have no hand-off file"))
    else:
        lines = len(read(state).splitlines())
        if lines > STATE_MAX_LINES:
            findings.append(("warn", f"{_rel(state, root)} is {lines} lines, limit {STATE_MAX_LINES}; move closed items out"))
    if not any(p.is_file() for p in (root / "ROADMAP.md", root / "docs" / "ROADMAP.md")):
        findings.append(("warn", "no ROADMAP.md (repo root or docs/); the begin skill has nothing to start from"))

    total = sum(i["tokens"] for i in startup)
    return {"root": str(root), "startup_tokens": total, "startup": startup, "findings": findings}


def _rel(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def render(result: dict) -> str:
    out = [f"devflow audit of {result['root']}", ""]
    out.append(f"Estimated startup tokens: ~{result['startup_tokens']}")
    for item in sorted(result["startup"], key=lambda i: -i["tokens"]):
        out.append(f"  {item['tokens']:>6}  {item['item']}  [{item['kind']}]")
    findings: list[Finding] = result["findings"]
    errors = [t for lv, t in findings if lv == "error"]
    warns = [t for lv, t in findings if lv == "warn"]
    out.append("")
    out.append(f"Errors: {len(errors)}")
    out.extend(f"  ERROR {t}" for t in errors)
    out.append(f"Warnings: {len(warns)}")
    out.extend(f"  WARN  {t}" for t in warns)
    return "\n".join(out)


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    root = Path(args[0]) if args else Path.cwd()
    if not root.is_dir():
        print(f"not a directory: {root}", file=sys.stderr)
        return 2
    result = audit(root)
    if "--json" in argv:
        print(json.dumps(result, indent=2))
    else:
        print(render(result))
    return 1 if any(lv == "error" for lv, _ in result["findings"]) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
