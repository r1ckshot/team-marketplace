#!/usr/bin/env python3
"""PreToolUse hook: keeps secrets out of Claude's reach.

Blocks (exit 2, message on stderr):
1. file tools (Read/Edit/Write/MultiEdit/NotebookEdit/Grep/Glob) that touch .env files,
   private keys, credential files, or any glob from `protect` in .claude/devflow.json;
2. Bash commands that read or write those files, or dump the environment
   (bare env / printenv / set / export / declare -x);
3. Write/Edit content that looks like a secret (tokens, private keys, api_key = "...").

Messages name what was blocked, never the secret. A heuristic guardrail against
accidents, not a sandbox. Fails CLOSED: unreadable input that mentions a protected
thing is blocked.
"""

from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _common as C  # noqa: E402

def _fn(name: str, pat: str) -> bool:
    """Case-sensitive glob match used for protect patterns."""
    import fnmatch  # lazy: only needed for glob/protect checks

    return fnmatch.fnmatchcase(name, pat)


SAFE_ENV_SUFFIX = (".example", ".sample", ".template", ".dist")

# --- file-name rules ---------------------------------------------------------


def _clean_base(path: str) -> str:
    """Normalize a path to its lowercased base name for rule matching."""
    b = re.split(r"[\\/]", path.strip().strip("\"'"))[-1]
    b = b.split("::")[0]  # NTFS alternate data stream (.env::$DATA)
    b = re.sub(r"[. ]+$", "", b)  # Win32 ignores trailing dots and spaces
    return b.lower()


_ENV_RE = re.compile(r"^\.env(?:rc)?(?:[.*?\[].*)?$")
_ENV_SUFFIX_RE = re.compile(r"^.+\.env$")  # prod.env
_KEY_RE = re.compile(r"^.+\.(?:pem|key|p12|pfx)$")
_SSH_RE = re.compile(r"^id_(?:rsa|ed25519|ecdsa|dsa)(?!.*\.pub$).*$")
_CRED_RE = re.compile(r"^.*credentials.*\.json$")
_SECRETS_RE = re.compile(r"^secrets\.ya?ml$")


def protected_kind(base: str) -> str | None:
    """What kind of secret file this base name is, or None."""
    b = base
    if not b:
        return None
    if _ENV_RE.match(b) or _ENV_SUFFIX_RE.match(b):
        stem = b.rstrip("*?")
        if stem.endswith(SAFE_ENV_SUFFIX):
            return None
        return "env file"
    if _KEY_RE.match(b):
        return "key/certificate file"
    if _SSH_RE.match(b):
        return "ssh private key"
    if _CRED_RE.match(b):
        return "credentials file"
    if _SECRETS_RE.match(b):
        return "secrets file"
    return None


_GLOB_CANDIDATES = (
    ".env", ".env.local", ".env.production", ".env.development", "app.env", "server.pem",
    "server.key", "cert.p12", "id_rsa", "id_ed25519", "credentials.json", "secrets.yml",
    "secrets.yaml",
)  # fmt: skip


def _expand_braces(b: str, depth: int = 0) -> list[str]:
    """Expand simple shell-style brace alternatives such as .env{.local,}."""
    m = re.search(r"\{([^{}]*)\}", b)
    if not m or depth > 3:
        return [b]
    out: list[str] = []
    for alt in m.group(1).split(","):
        out.extend(_expand_braces(b[: m.start()] + alt + b[m.end() :], depth + 1))
    return out


def check_name(path: str, proj: str, protect: list[str], bash_token: bool = False) -> str | None:
    """Reason string when `path` (a file path, token or glob) is protected."""
    if not path:
        return None
    base = _clean_base(path)
    if bash_token and re.search(r"\s", base):
        return None  # prose such as a commit message, not a file name
    for b in _expand_braces(base):
        kind = protected_kind(b)
        if kind:
            return f"{b} is protected ({kind})"
        if re.search(r"[*?\[]", b) and re.search(r"[A-Za-z0-9_]", b):  # glob such as .e* or *.pe?
            for cand in _GLOB_CANDIDATES:
                if _fn(cand, b) and protected_kind(cand):
                    return f"{b} could match a secret file"
    return check_protect_globs(path, proj, protect)


def check_protect_globs(path: str, proj: str, protect: list[str]) -> str | None:
    """Reason string when `path` matches a user-configured protect pattern."""
    if not protect:
        return None
    p = C.conv_path(path.strip().strip("\"'")).lower()
    if C.is_inside(p, proj):
        rel = p[len(C.norm_path(proj)) :].lstrip("/")
    else:
        rel = p.lstrip("./") if p.startswith("./") else p
    base = rel.rsplit("/", 1)[-1]
    # committed templates (config.example.yaml, secrets.sample.json, x.template) are never secrets
    if any(f".{s}." in f".{base}." for s in ("example", "sample", "template", "dist")):
        return None
    for pat in protect:
        pt = C.conv_path(pat).lower()
        if pt.endswith("/"):
            pt += "*"
        cands = [pt]
        if pt.startswith("**/"):
            cands.append(pt[3:])
        for cp in cands:
            if "/" in cp:
                if _fn(rel, cp) or _fn(p, cp):
                    return f"{rel or path} matches protect pattern {pat!r}"
            elif _fn(base, cp):
                return f"{rel or path} matches protect pattern {pat!r}"
    return None


# --- Bash --------------------------------------------------------------------

# commands that never read file contents, so a protected name as argument is fine
# (a redirect to/from a protected file is still blocked)
SAFE_NOREAD = {"ls", "dir", "test", "[", "[[", "stat", "echo", "printf", "true", "false", "which", "whereis", "pwd", "cd"}  # fmt: skip
SAFE_GIT_SUBS = {"check-ignore", "ls-files", "status", "rev-parse", "ls-tree", "branch", "remote", "config"}  # fmt: skip
INLINE_CODE = {"python", "python3", "py", "node", "nodejs", "deno", "bun", "ruby", "perl", "php", "awk", "gawk", "pwsh", "powershell", "lua"}  # fmt: skip
_INLINE_NAME_SRC = (
    r"(?<![A-Za-z0-9_])\.env(?![A-Za-z0-9_])(?!\.(?:example|sample|template|dist))"
    r"|[A-Za-z0-9_.\-]+\.(?:pem|key|p12|pfx)(?![A-Za-z0-9_])"
    r"|id_(?:rsa|ed25519|ecdsa|dsa)(?![A-Za-z0-9_.])"
    r"|credentials[\w.\-]*\.json|secrets\.ya?ml"
)
_PROC_ENVIRON = re.compile(r"^/proc/[^/]+/environ$")


def _env_dump(name: str | None, rest: list[C.Word], wrappers: list[str]) -> str | None:
    """Name of the environment-dumping command, or None if this is not one."""
    args = [w.text for w in rest if not w.redirect]
    if name is None:
        return "env" if "env" in wrappers else None
    if name == "printenv":
        return "printenv"
    if name == "set" and not args:
        return "set"
    if name == "export" and (not args or args == ["-p"]):
        return "export"
    if name in ("declare", "typeset") and (not args or any(re.match(r"^-[A-Za-z]*[xp][A-Za-z]*$", a) for a in args)):
        return f"{name} -x/-p"
    return None


def check_bash(cmd: str, proj: str, protect: list[str]) -> str | None:
    """Reason string when a shell command would touch secrets or print the environment."""
    for seg in C.all_segments(cmd):
        name, idx, wrappers = C.cmd_word(seg)
        rest = seg.words[idx + 1 :] if name else seg.words
        dump = _env_dump(name, rest, wrappers)
        if dump:
            return f"`{dump}` would print the environment (secrets)"
        safe = False
        if name in SAFE_NOREAD:
            safe = True
        elif name == "git" and rest:
            sub = next((w.text for w in rest if not w.text.startswith("-")), "")
            safe = sub in SAFE_GIT_SUBS
        scan = seg.words
        for w in scan:
            for form in {w.text, w.alt}:
                if _PROC_ENVIRON.match(form):
                    return "reading /proc/*/environ would expose the environment"
                if safe and not w.redirect:
                    continue
                # candidates: whole token, and pieces around = : @ < > (--file=.env, HEAD:.env, @.env)
                cands = {form} | set(re.split(r"[=:@<>]", form))
                for cand in cands:
                    if not cand or cand in ("-", "--"):
                        continue
                    why = check_name(cand, proj, protect, bash_token=True)
                    if why:
                        return f"command references protected path: {why}"
        if name in INLINE_CODE or name in ("sh", "bash", "zsh"):
            for w in rest:
                if len(w.text) > 3 and re.search(_INLINE_NAME_SRC, w.text, re.I):
                    return "inline code references a protected secret file"
    return None


# --- content patterns --------------------------------------------------------

_PATTERN_SRC = [
    ("GitHub token", r"gh[pousr]_[A-Za-z0-9]{36,}"),
    ("GitHub fine-grained token", r"github_pat_[A-Za-z0-9_]{22,}"),
    ("Anthropic API key", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("OpenAI-style API key", r"(?<![A-Za-z0-9])sk-(?:(?:proj|svcacct|admin)-[A-Za-z0-9_\-]{20,}|[A-Za-z0-9]{20,})"),
    ("AWS access key id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Slack token", r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    ("private key block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_GENERIC_SRC = r"""(?i)(?:api|secret|access|auth|private|client)[_-]?(?:key|token|secret)\b['"]?\s*[:=]\s*['"]([A-Za-z0-9/+_\-.=]{20,})['"]"""
_PLACEHOLDER_SRC = r"(?i)example|your|placeholder|changeme|xxxx|\*{3,}|<|\{\{|dummy|sample|redacted"


def scan_content(text: str) -> str | None:
    """Label of the secret type found in text, or None if it looks safe."""
    if len(text) < 20:
        return None
    for label, src in _PATTERN_SRC:
        if re.search(src, text):
            return label
    for m in re.finditer(_GENERIC_SRC, text):
        val = m.group(1)
        if re.search(_PLACEHOLDER_SRC, val) or len(set(val)) < 6:
            continue
        return "generic api key/token assignment"
    return None


def content_of(tool: str, ti: dict) -> list[str]:
    """Content strings written or edited by the given tool input."""
    if tool == "Write":
        return [str(ti.get("content") or "")]
    if tool == "Edit":
        return [str(ti.get("new_string") or "")]
    if tool == "MultiEdit":
        return [str(e.get("new_string") or "") for e in ti.get("edits") or [] if isinstance(e, dict)]
    if tool == "NotebookEdit":
        return [str(ti.get("new_source") or "")]
    return []


# --- main --------------------------------------------------------------------

_FALLBACK_RE = re.compile(
    r"\.env(?![A-Za-z0-9_]*(?:\.example|\.sample|\.template))|\.pem\b|\.key\b|id_rsa|id_ed25519|credentials[\w.\-]*\.json|secrets\.ya?ml|printenv|/environ\b"
)


def decide(data: dict) -> str | None:
    """Short block reason for a parsed hook input, or None to allow it."""
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if not isinstance(ti, dict):
        return None
    proj = C.project_dir(data)
    cfg, _ = C.load_config(proj)
    protect = cfg["protect"]
    if tool == "Bash":
        return check_bash(str(ti.get("command") or ""), proj, protect)
    fields = ["file_path", "notebook_path", "path"]
    if tool == "Grep":
        fields.append("glob")
    if tool == "Glob":
        fields.append("pattern")
    for k in fields:
        v = ti.get(k)
        if isinstance(v, str):
            why = check_name(v, proj, protect)
            if why:
                return f"{tool} blocked: {why}"
    for chunk in content_of(tool, ti):
        label = scan_content(chunk)
        if label:
            return f"{tool} blocked: content looks like a secret ({label}); the value is not shown"
    return None


def unparseable(raw: str) -> str | None:
    """Fail-closed message for input that could not be parsed but mentions a protected thing."""
    if _FALLBACK_RE.search(raw):
        return "devflow secrets_guard: could not parse the hook input and it mentions a protected file; blocked to be safe."
    return None


def evaluate(data: dict) -> str | None:
    """Full block message for a parsed hook input, or None."""
    reason = decide(data)
    if reason:
        return f"devflow secrets_guard: {reason}. Edit secrets by hand outside Claude; use .env.example for names only."
    return None


def main() -> int:
    """Read hook input from stdin, evaluate it, and return the process exit code."""
    raw = C.read_stdin()
    try:
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("not an object")
        msg = evaluate(data)
    except Exception:  # noqa: BLE001 - fail closed when the input mentions secrets
        msg = unparseable(raw)
    return C.block(msg) if msg else 0


if __name__ == "__main__":
    sys.exit(main())
