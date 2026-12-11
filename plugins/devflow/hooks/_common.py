"""Shared helpers for the devflow hooks (Python 3 standard library only).

Contains: config loading, a small shell lexer, git/gh operation detection,
transcript helpers and the JSON output shapes. The lexer is a heuristic for
guardrails against accidents, not a security boundary.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import sys

# --------------------------------------------------------------------------
# stdio
# --------------------------------------------------------------------------


def read_stdin() -> str:
    try:
        return sys.stdin.buffer.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""


def _safe_stderr() -> None:
    try:
        sys.stderr.reconfigure(errors="replace")  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        pass


def block(message: str) -> int:
    """Exit code 2 + stderr is a block."""
    _safe_stderr()
    print(message, file=sys.stderr)
    return 2


def ask_json(reason: str) -> str:
    return json.dumps(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": reason,
            }
        }
    )


def ask(reason: str) -> None:
    print(ask_json(reason))


def add_context(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

DEFAULTS = {
    "git": "ask",
    "commit": {"maxSubject": 72, "trailer": "required", "conventional": True},
    "context": {"soft": 200000, "hard": 250000},
    "protect": [],
}
GIT_POLICIES = ("ask", "commit", "branch", "full")
TRAILER_MODES = ("required", "forbidden", "optional")


def project_dir(data: dict | None) -> str:
    return os.environ.get("CLAUDE_PROJECT_DIR") or (data or {}).get("cwd") or os.getcwd()


def _copy_defaults() -> dict:
    return json.loads(json.dumps(DEFAULTS))


def load_config(proj: str) -> tuple[dict, bool]:
    """Return (config, valid). Missing file -> defaults, valid. Broken -> defaults, invalid."""
    cfg = _copy_defaults()
    path = os.path.join(proj, ".claude", "devflow.json")
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = json.load(fh)
    except FileNotFoundError:
        return cfg, True
    except Exception:  # noqa: BLE001
        return cfg, False
    if not isinstance(raw, dict):
        return cfg, False
    valid = True
    g = raw.get("git")
    if g is not None:
        if g in GIT_POLICIES:
            cfg["git"] = g
        else:
            valid = False
    c = raw.get("commit")
    if isinstance(c, dict):
        ms = c.get("maxSubject")
        if isinstance(ms, int) and not isinstance(ms, bool) and 10 <= ms <= 200:
            cfg["commit"]["maxSubject"] = ms
        tr = c.get("trailer")
        if tr in TRAILER_MODES:
            cfg["commit"]["trailer"] = tr
        cv = c.get("conventional")
        if isinstance(cv, bool):
            cfg["commit"]["conventional"] = cv
    elif c is not None:
        valid = False
    x = raw.get("context")
    if isinstance(x, dict):
        s, h = x.get("soft"), x.get("hard")
        if isinstance(s, int) and isinstance(h, int) and 0 < s < h:
            cfg["context"]["soft"], cfg["context"]["hard"] = s, h
    elif x is not None:
        valid = False
    p = raw.get("protect")
    if isinstance(p, list) and all(isinstance(i, str) for i in p):
        cfg["protect"] = p
    elif p is not None:
        valid = False
    return cfg, valid


# --------------------------------------------------------------------------
# paths
# --------------------------------------------------------------------------


def conv_path(p: str) -> str:
    """Forward slashes; on Windows also map Git-Bash /c/Users/... to C:/Users/..."""
    p = p.strip().replace("\\", "/")
    if os.name == "nt":
        m = re.match(r"^/([A-Za-z])(/.*)?$", p)
        if m:
            p = f"{m.group(1).upper()}:{m.group(2) or '/'}"
    return p


def norm_path(p: str) -> str:
    return conv_path(p).lower().rstrip("/")


def is_inside(path: str, root: str) -> bool:
    a, b = norm_path(path), norm_path(root)
    return a == b or a.startswith(b + "/")


def resolve_dir(cur: str | None, target: str) -> str | None:
    """Resolve a cd/-C target against cur. None when it cannot be known."""
    if cur is None:
        return None
    t = target.strip()
    if not t or t == "-" or t.startswith("~") or "$" in t or "`" in t:
        return None
    t = conv_path(t)
    if t.startswith("/") or re.match(r"^[A-Za-z]:/", t):
        return posixpath.normpath(t)
    return posixpath.normpath(conv_path(cur) + "/" + t)


# --------------------------------------------------------------------------
# shell lexer
# --------------------------------------------------------------------------


class Word:
    """text: shell-processed (quotes removed, escapes resolved); alt: backslashes kept literally
    (Windows paths); redirect: target of > >> < &>; expands: contains an active $ or backtick."""

    __slots__ = ("text", "alt", "redirect", "expands")

    def __init__(self, text: str, alt: str, redirect: bool = False, expands: bool = False):
        self.text, self.alt, self.redirect, self.expands = text, alt, redirect, expands


class Seg:
    __slots__ = ("words", "heredocs")

    def __init__(self, words=None, heredocs=None):
        self.words = words if words is not None else []
        self.heredocs = heredocs if heredocs is not None else []


_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][\w-]*)\1")


def _read_heredoc(s: str, pos: int, delim: str) -> tuple[str, int]:
    n = len(s)
    lines: list[str] = []
    while pos < n:
        e = s.find("\n", pos)
        if e == -1:
            e = n
        line = s[pos:e]
        pos = e + 1
        if line.strip() == delim:
            return "\n".join(lines), min(pos, n)
        lines.append(line)
    return "\n".join(lines), n


def _read_subst(s: str, i: int) -> int:
    """s[i:i+2] == '$('. Return the index just after the matching ')'."""
    n = len(s)
    j = i + 2
    depth = 1
    while j < n:
        ch = s[j]
        if ch == "'":
            k = s.find("'", j + 1)
            j = k + 1 if k != -1 else n
            continue
        if ch == '"':
            j += 1
            while j < n and s[j] != '"':
                j += 2 if s[j] == "\\" else 1
            j += 1
            continue
        if ch == "\\":
            j += 2
            continue
        if s.startswith("<<", j) and not s.startswith("<<<", j):
            m = _HEREDOC_RE.match(s, j)
            if m:
                e = s.find("\n", m.end())
                if e == -1:
                    return n
                _, j = _read_heredoc(s, e + 1, m.group(2))
                continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j + 1
        j += 1
    return n


def substitutions(text: str) -> list[str]:
    """Inner command strings of $(...) and `...` found in text."""
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text.startswith("$(", i):
            j = _read_subst(text, i)
            inner = text[i + 2 : j - 1] if j <= n and text[j - 1 : j] == ")" else text[i + 2 : j]
            out.append(inner)
            i = j
        elif text[i] == "`":
            j = text.find("`", i + 1)
            if j == -1:
                j = n
            out.append(text[i + 1 : j])
            i = j + 1
        else:
            i += 1
    return out


def lex(s: str) -> list[Seg]:
    segs: list[Seg] = []
    words: list[Word] = []
    heredocs: list[str] = []
    cur: list[str] = []
    alt: list[str] = []
    has = False
    expands = False
    redirect_next = False
    heredoc_next = False
    pending: list[tuple[str, list[str]]] = []
    n = len(s)
    i = 0

    def flush() -> None:
        nonlocal cur, alt, has, expands, redirect_next, heredoc_next
        if not has:
            return
        text, a = "".join(cur), "".join(alt)
        if heredoc_next:
            pending.append((text, heredocs))
            heredoc_next = False
        else:
            words.append(Word(text, a, redirect_next, expands))
        redirect_next = False
        cur, alt, has, expands = [], [], False, False

    def end_seg() -> None:
        nonlocal words, heredocs, redirect_next, heredoc_next
        flush()
        if words or heredocs:
            segs.append(Seg(words, heredocs))
        words, heredocs = [], []
        redirect_next = False
        heredoc_next = False

    def drop_fd() -> bool:
        """`2>` : a bare number right before a redirect is a file descriptor."""
        nonlocal cur, alt, has
        if has and "".join(cur).isdigit():
            cur, alt, has = [], [], False
            return True
        return False

    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n:
                nx = s[i + 1]
                if nx == "\n":
                    i += 2
                    continue
                cur.append(nx)
                alt.append("\\" + nx)
                has = True
                i += 2
                continue
            cur.append("\\")
            alt.append("\\")
            has = True
            i += 1
            continue
        if c == "'":
            j = s.find("'", i + 1)
            if j == -1:
                j = n
            chunk = s[i + 1 : j]
            cur.append(chunk)
            alt.append(chunk)
            has = True
            i = j + 1
            continue
        if c == '"':
            has = True
            i += 1
            while i < n and s[i] != '"':
                ch = s[i]
                if ch == "\\" and i + 1 < n and s[i + 1] in '"\\$`\n':
                    if s[i + 1] != "\n":
                        cur.append(s[i + 1])
                        alt.append("\\" + s[i + 1])
                    i += 2
                elif ch == "$" and s.startswith("$(", i):
                    j = _read_subst(s, i)
                    cur.append(s[i:j])
                    alt.append(s[i:j])
                    expands = True
                    i = j
                elif ch == "`":
                    j = s.find("`", i + 1)
                    j = n - 1 if j == -1 else j
                    cur.append(s[i : j + 1])
                    alt.append(s[i : j + 1])
                    expands = True
                    i = j + 1
                else:
                    if ch == "$":
                        expands = True
                    cur.append(ch)
                    alt.append(ch)
                    i += 1
            i += 1  # closing quote
            continue
        if c == "$" and s.startswith("$(", i):
            j = _read_subst(s, i)
            cur.append(s[i:j])
            alt.append(s[i:j])
            has = True
            expands = True
            i = j
            continue
        if c == "`":
            j = s.find("`", i + 1)
            j = n - 1 if j == -1 else j
            cur.append(s[i : j + 1])
            alt.append(s[i : j + 1])
            has = True
            expands = True
            i = j + 1
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "\n":
            end_seg()
            i += 1
            if pending:
                for delim, hl in pending:
                    body, i = _read_heredoc(s, i, delim)
                    hl.append(body)
                pending.clear()
            continue
        if c == ";" or c == "(" or c == ")":
            end_seg()
            i += 1
            continue
        if c == "|":
            end_seg()
            i += 2 if s[i + 1 : i + 2] in ("|", "&") else 1
            continue
        if c == "&":
            nx = s[i + 1 : i + 2]
            if nx == ">":
                flush()
                redirect_next = True
                i += 3 if s[i + 2 : i + 3] == ">" else 2
            else:
                end_seg()
                i += 2 if nx == "&" else 1
            continue
        if c == ">":
            if not drop_fd():
                flush()
            j = i + 1
            if s[j : j + 1] in (">", "&", "|"):
                j += 1
            redirect_next = True
            i = j
            continue
        if c == "<":
            if not drop_fd():
                flush()
            if s.startswith("<<<", i):
                redirect_next = False
                i += 3
            elif s.startswith("<<", i):
                j = i + 2
                if s[j : j + 1] == "-":
                    j += 1
                heredoc_next = True
                i = j
            else:
                redirect_next = True
                i += 1
            continue
        if c == "#" and not has and (i == 0 or s[i - 1] in " \t\n;&|()"):
            j = s.find("\n", i)
            i = n if j == -1 else j
            continue
        if c == "$":
            expands = True
        cur.append(c)
        alt.append(c)
        has = True
        i += 1
    end_seg()
    return segs


# --------------------------------------------------------------------------
# command analysis
# --------------------------------------------------------------------------

SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "eval"}
WRAPPERS = {
    "sudo", "doas", "command", "exec", "builtin", "time", "nohup", "nice", "ionice",
    "stdbuf", "timeout", "xargs", "env", "then", "do", "else", "if", "while", "until",
    "!", "{", "setsid", "watch",
}  # fmt: skip
_NUMERIC_WRAPPER_ARGS = {"timeout", "nice", "ionice", "stdbuf"}
_ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*\+?=")


def cmd_base(text: str) -> str:
    b = re.split(r"[\\/]", text.strip())[-1].lower()
    return b[:-4] if b.endswith(".exe") else b


def cmd_word(seg: Seg) -> tuple[str | None, int, list[str]]:
    """Return (command name | None, index of its word, wrappers skipped)."""
    wrappers: list[str] = []
    i = 0
    ws = seg.words
    while i < len(ws):
        w = ws[i]
        if w.redirect:
            i += 1
            continue
        t = w.text
        if _ASSIGN_RE.match(t):
            i += 1
            continue
        b = cmd_base(t)
        if b in WRAPPERS:
            wrappers.append(b)
            i += 1
            while i < len(ws):
                nt = ws[i].text
                if nt.startswith("-") or _ASSIGN_RE.match(nt) or ws[i].redirect:
                    i += 1
                elif wrappers[-1] in _NUMERIC_WRAPPER_ARGS and re.match(r"^\d+[smhd]?$", nt):
                    i += 1
                else:
                    break
            continue
        return b, i, wrappers
    return None, len(ws), wrappers


def all_segments(cmd: str, depth: int = 0) -> list[Seg]:
    """Segments of cmd plus those hidden in $(...), backticks, `sh -c` and shell heredocs."""
    out: list[Seg] = []
    for seg in lex(cmd):
        out.append(seg)
        if depth >= 4:
            continue
        for w in seg.words:
            if "$(" in w.text or "`" in w.text:
                for inner in substitutions(w.text):
                    out.extend(all_segments(inner, depth + 1))
        name, idx, _ = cmd_word(seg)
        if name in SHELLS:
            rest = seg.words[idx + 1 :]
            if name == "eval":
                out.extend(all_segments(" ".join(w.text for w in rest), depth + 1))
            else:
                for k, w in enumerate(rest):
                    if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w.text) and k + 1 < len(rest):
                        out.extend(all_segments(rest[k + 1].text, depth + 1))
                        break
            for body in seg.heredocs:
                out.extend(all_segments(body, depth + 1))
    return out


class Op:
    """kind: git subcommand ("commit", "push", ...) or "gh_pr_merge"; words: arguments after it;
    c_dirs: git -C values; opaque_dir: --git-dir/--work-tree used; cds: earlier cd targets."""

    __slots__ = ("kind", "words", "seg", "c_dirs", "opaque_dir", "cds")

    def __init__(self, kind, words, seg, c_dirs=None, opaque_dir=False, cds=None):
        self.kind, self.words, self.seg = kind, words, seg
        self.c_dirs = c_dirs if c_dirs is not None else []
        self.opaque_dir = opaque_dir
        self.cds = cds if cds is not None else []


_GIT_OPT_WITH_ARG = {"-c", "--namespace", "--super-prefix", "--config-env", "--exec-path"}
_GIT_OPT_OPAQUE_ARG = {"--git-dir", "--work-tree"}


def git_ops(cmd: str) -> list[Op]:
    ops: list[Op] = []
    cds: list[str] = []
    for seg in all_segments(cmd):
        name, idx, _ = cmd_word(seg)
        rest = seg.words[idx + 1 :] if name else []
        if name in ("cd", "pushd"):
            tgt = next((w.text for w in rest if not w.text.startswith("-")), "")
            cds.append(tgt)
        elif name == "git":
            c_dirs: list[str] = []
            opaque = False
            k = 0
            sub = None
            while k < len(rest):
                t = rest[k].text
                if t == "-C" and k + 1 < len(rest):
                    c_dirs.append(rest[k + 1].text)
                    k += 2
                elif t in _GIT_OPT_WITH_ARG:
                    k += 2
                elif t in _GIT_OPT_OPAQUE_ARG:
                    opaque = True
                    k += 2
                elif t.startswith(("--git-dir=", "--work-tree=")):
                    opaque = True
                    k += 1
                elif t.startswith("-"):
                    k += 1
                else:
                    sub = t
                    break
            if sub is not None:
                ops.append(Op(sub, rest[k + 1 :], seg, c_dirs, opaque, list(cds)))
        elif name == "gh":
            texts = [w.text for w in rest]
            if "pr" in texts and "merge" in texts[texts.index("pr") + 1 :]:
                ops.append(Op("gh_pr_merge", rest, seg, [], False, list(cds)))
            elif "api" in texts and any(re.search(r"/(?:pulls/\d+/)?merge\b|merge-?pull", t) for t in texts):
                ops.append(Op("gh_pr_merge", rest, seg, [], False, list(cds)))
    return ops


# --------------------------------------------------------------------------
# transcript helpers (tail only: never read a whole transcript)
# --------------------------------------------------------------------------

TAIL_BYTES = 256 * 1024
_TAIL_CACHE: dict[str, str] = {}


def tail_text(path: str, nbytes: int = TAIL_BYTES) -> str:
    """Last nbytes of a file as text, without the first (probably cut) line. Cached per path."""
    key = f"{path}|{nbytes}"
    if key in _TAIL_CACHE:
        return _TAIL_CACHE[key]
    with open(path, "rb") as fh:
        fh.seek(0, os.SEEK_END)
        size = fh.tell()
        start = max(0, size - nbytes)
        fh.seek(start)
        data = fh.read()
    text = data.decode("utf-8", "replace")
    if start > 0:
        nl = text.find("\n")
        text = "" if nl < 0 else text[nl + 1 :]
    _TAIL_CACHE[key] = text
    return text


def iter_assistant_entries_reversed(path: str):
    """Yield assistant transcript entries (main chain), newest first, from the tail window."""
    for line in reversed(tail_text(path).split("\n")):
        if len(line) < 20 or '"assistant"' not in line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "assistant" and obj.get("isSidechain") is not True:
            yield obj


def session_key(session_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", session_id or "unknown")[:80]
