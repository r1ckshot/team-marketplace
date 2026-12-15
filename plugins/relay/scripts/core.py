"""Pure logic of relay: reset windows, ledger, lane choice, spec, scrub and gate checks.

No network and no subprocess here, so all of it is unit-testable.
"""

from __future__ import annotations

import fnmatch
import re
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

TIERS = {"A": 0, "B": 1, "C": 2}
MAX_DIFF_LINES = 300
FAIL_STREAK = 3
BENCH_BASE = timedelta(minutes=30)
_FAR = datetime.max.replace(tzinfo=timezone.utc)


# --- reset windows (all resets are 00:00 UTC) --------------------------------


def window_start(window: str, now: datetime) -> datetime | None:
    """Start of the current quota window, or None when the window is unknown."""
    day = now.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if window == "hour":
        return now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    if window == "day":
        return day
    if window == "week":  # assumed to start on Monday: providers do not publish the anchor
        return day - timedelta(days=day.weekday())
    if window == "month":
        return day.replace(day=1)
    return None


def next_reset(window: str, now: datetime) -> datetime | None:
    start = window_start(window, now)
    if start is None:
        return None
    if window == "month":
        return (start + timedelta(days=32)).replace(day=1)
    return start + {"hour": timedelta(hours=1), "day": timedelta(days=1), "week": timedelta(weeks=1)}[window]


# --- ledger ------------------------------------------------------------------


def _ts(entry: dict) -> datetime:
    return datetime.fromisoformat(entry["ts"])


def exhausted_until(lane: dict, ledger: list[dict], now: datetime) -> datetime | None:
    """When a lane that answered 429 becomes usable again; None if it is usable now."""
    streak = 0
    last = None
    for e in ledger:
        if e.get("lane") != lane["id"]:
            continue
        if e.get("http_429"):
            streak, last = streak + 1, _ts(e)
        else:
            streak, last = 0, None
    if last is None:
        return None
    until = next_reset(lane["limit"].get("window", "unknown"), last)
    if until is None:  # unknown reset: 1 h cooldown, doubling up to 24 h
        until = last + timedelta(hours=min(2 ** (streak - 1), 24))
    return until if until > now else None


def benched_until(lane: dict, ledger: list[dict], now: datetime) -> datetime | None:
    """Pause after FAIL_STREAK infra failures in a row (not 429, not a rejected diff); None if usable.

    The pause starts at 30 min and doubles with each further failure up to 24 h. It ends by itself:
    after it the lane gets another try, and one answer that is not an infra failure clears the streak.
    """
    streak = 0
    last = None
    for e in ledger:
        if e.get("lane") != lane["id"]:
            continue
        if e.get("infra") and not e.get("http_429"):
            streak, last = streak + 1, _ts(e)
        else:
            streak, last = 0, None
    if last is None or streak < FAIL_STREAK:
        return None
    until = last + min(BENCH_BASE * 2 ** (streak - FAIL_STREAK), timedelta(hours=24))
    return until if until > now else None


def over_daily(lane: dict, ledger: list[dict], now: datetime) -> bool:
    """True when the lane used up its `rpd` (requests per day) or `tpd` (tokens per day) since 00:00 UTC."""
    rpd, tpd = lane.get("rpd"), lane.get("tpd")
    start = window_start("day", now)
    today = [e for e in ledger if e.get("lane") == lane["id"] and _ts(e) >= start]
    return bool((rpd is not None and len(today) >= rpd) or (tpd is not None and sum(e.get("tokens", 0) for e in today) >= tpd))


def unavailable_until(lane: dict, ledger: list[dict], now: datetime) -> datetime | None:
    """When the lane is usable again after a 429, a failure streak or a daily cap; None if usable now."""
    times = [exhausted_until(lane, ledger, now), benched_until(lane, ledger, now)]
    if over_daily(lane, ledger, now):
        times.append(next_reset("day", now))
    times = [t for t in times if t]
    return max(times) if times else None


def remaining(lane: dict, ledger: list[dict], now: datetime) -> int | None:
    """Estimated quota left in the current window; None when it cannot be known."""
    amount = lane["limit"].get("amount")
    start = window_start(lane["limit"].get("window", "unknown"), now)
    if amount is None or start is None:
        return None
    used = sum(e.get("used", 1) for e in ledger if e.get("lane") == lane["id"] and _ts(e) >= start)
    return max(round(amount - used, 2), 0)  # `used` may be a fraction of a credit (Copilot)


# --- lane choice -------------------------------------------------------------


def choose_lanes(lanes: list[dict], tier: str, no_train_only: bool, ledger: list[dict], now: datetime,
                 kind: str = "") -> list[dict]:  # fmt: skip
    """Eligible lanes, best first: last-resort lanes last, then tier, then the soonest reset.

    A lane with a `good_for` list is skipped for a job `kind` that is not in it; no list or no kind means no filter.
    """
    out = []
    for lane in lanes:
        if TIERS[lane["tier"]] > TIERS[tier]:
            continue
        if kind and lane.get("good_for") and kind not in lane["good_for"]:
            continue
        if no_train_only and lane.get("privacy") != "no-train":  # unknown counts as "trains"
            continue
        if unavailable_until(lane, ledger, now) or remaining(lane, ledger, now) == 0:
            continue
        out.append(lane)
    return sorted(
        out,
        key=lambda x: (
            bool(x.get("last_resort")),
            TIERS[x["tier"]],
            next_reset(x["limit"].get("window", "unknown"), now) or _FAR,
        ),
    )


# --- job spec ----------------------------------------------------------------


def _safe_rel(path: str) -> str:
    p = path.strip().replace("\\", "/")
    parts = PurePosixPath(p).parts
    if not p or p.startswith("/") or ":" in p or ".." in parts or ".git" in parts:
        raise ValueError(f"spec path must be relative and inside the repo: {path!r}")
    return PurePosixPath(p).as_posix()


def parse_spec(text: str) -> dict:
    """`key: value` header lines, a `---` line, then the task text."""
    head, sep, body = text.replace("\r\n", "\n").partition("\n---\n")
    if not sep or not body.strip():
        raise ValueError("spec needs a header, a '---' line and a task text")
    meta = {}
    for line in head.splitlines():
        key, colon, value = line.partition(":")
        if colon:
            meta[key.strip().lower()] = value.strip()
    files = [_safe_rel(f) for f in meta.get("files", "").split(",") if f.strip()]
    if not files:
        raise ValueError("spec needs 'files:' (the only files the model may change)")
    tier = meta.get("tier", "A").upper()
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}")
    mutants = [parse_mutant(m) for m in meta.get("mutants", "").split(";;") if m.strip()]
    return {
        "files": files,
        "context": [_safe_rel(f) for f in meta.get("context", "").split(",") if f.strip()],
        "verify": meta.get("verify", ""),
        "suite": meta.get("suite", ""),
        "kind": meta.get("kind", "").lower(),
        "mutants": mutants,
        "tier": tier,
        "task": body.strip(),
    }


def parse_mutant(text: str) -> tuple[str, str, str]:
    """`path :: find :: replace` -> (path, find, replace): a deliberate bug the new tests must catch."""
    parts = [p.strip() for p in text.split("::")]
    if len(parts) != 3 or not parts[1] or parts[1] == parts[2]:
        raise ValueError(f"mutant must be 'path :: find :: replace' with different texts: {text.strip()!r}")
    return _safe_rel(parts[0]), parts[1], parts[2]


def normalize_eol(new: bytes, old: bytes | None) -> bytes:
    """Models often write CRLF on Windows. Keep CRLF only if the file at HEAD already had it."""
    if b"\0" in new or (old is not None and b"\r\n" in old):
        return new
    return new.replace(b"\r\n", b"\n")


# --- night queue -------------------------------------------------------------

_TASK = re.compile(r"^- \[ \] ([A-Za-z0-9][A-Za-z0-9_-]*) (.+)$")


def parse_tasks(text: str) -> list[tuple[str, str]]:
    """Open TASKS.md lines `- [ ] T1 task | files: a | verify: cmd` as (id, spec text)."""
    out = []
    for line in text.splitlines():
        m = _TASK.match(line.strip())
        if m:
            task, *header = m[2].split(" | ")
            out.append((m[1], "\n".join(header) + f"\n---\n{task}\n"))
    return out


# --- scrub -------------------------------------------------------------------

_SECRET_NAMES = [
    r"^\.env(rc)?(\..*)?$",
    r"^.+\.env$",
    r"^.+\.(pem|key|p12|pfx)$",
    r"^id_(rsa|ed25519|ecdsa|dsa)(?!.*\.pub$).*$",
    r"^.*credentials.*\.json$",
    r"^secrets\.(ya?ml|json|toml|txt)$",
]
_SAFE_ENV_SUFFIX = (".example", ".sample", ".template", ".dist")

# copied from devflow hooks/secrets_guard.py (plugins cannot import each other)
_SECRET_PATTERNS = [
    ("GitHub token", r"gh[pousr]_[A-Za-z0-9]{36,}"),
    ("GitHub fine-grained token", r"github_pat_[A-Za-z0-9_]{22,}"),
    ("Anthropic API key", r"sk-ant-[A-Za-z0-9_\-]{20,}"),
    ("OpenAI-style API key", r"(?<![A-Za-z0-9])sk-(?:(?:proj|svcacct|admin|or-v1)-[A-Za-z0-9_\-]{20,}|[A-Za-z0-9]{20,})"),
    ("AWS access key id", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("Slack token", r"xox[abprs]-[A-Za-z0-9\-]{10,}"),
    ("private key block", r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
]
_GENERIC = r"""(?i)(?:api|secret|access|auth|private|client)[_-]?(?:key|token|secret)\b['"]?\s*[:=]\s*['"]([A-Za-z0-9/+_\-.=]{20,})['"]"""
_PLACEHOLDER = r"(?i)example|your|placeholder|changeme|xxxx|\*{3,}|<|\{\{|dummy|sample|redacted"


# Personal data that has a recognisable shape. Names and street addresses have none: they go in scrub.txt.
_EMAIL = re.compile(r"(?<![\w.+-])([\w.+-]+)@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.([A-Za-z]{2,}))(?![\w-])")
_MAIL_PLACEHOLDER_DOMAINS = ("example.com", "example.org", "example.net", "localhost", "anthropic.com")
_MAIL_PLACEHOLDER_NAMES = ("noreply", "no-reply", "donotreply", "user", "name", "email", "you", "me")
_FILE_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "svg", "webp", "ico", "js", "ts", "py", "md", "json", "css", "html"}
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\d)(?!\.\d)")
_PHONE = re.compile(r"(?<![\w+])\+\d[\d ()-]{7,17}\d")
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){3,7}(?: ?[A-Z0-9]{1,3})?\b")


def _public_ip(octets: tuple[str, ...]) -> bool:
    a, b, c, _ = (int(x) for x in octets)
    if max(int(x) for x in octets) > 255:
        return False
    private = (a in (0, 10, 127, 255) or (a == 169 and b == 254) or (a == 172 and 16 <= b <= 31)
               or (a, b) == (192, 168) or (a, b, c) in ((192, 0, 2), (198, 51, 100), (203, 0, 113)))  # fmt: skip
    return not private


def personal_shape(text: str) -> str | None:
    """Label of the first email, public IPv4, phone number or IBAN in `text`; placeholders and local addresses pass."""
    for m in _EMAIL.finditer(text):
        local, domain, tld = m.group(1).lower(), m.group(2).lower(), m.group(3).lower()
        placeholder = (domain in _MAIL_PLACEHOLDER_DOMAINS or domain.endswith(".example.com")
                       or domain.endswith(".noreply.github.com") or local in _MAIL_PLACEHOLDER_NAMES)  # fmt: skip
        if not placeholder and tld not in _FILE_EXTENSIONS:
            return "email address"
    if any(_public_ip(m.groups()) for m in _IPV4.finditer(text)):
        return "public IP address"
    if any(9 <= sum(ch.isdigit() for ch in m.group()) <= 15 for m in _PHONE.finditer(text)):
        return "phone number"
    if _IBAN.search(text):
        return "bank account number (IBAN)"
    return None


def blocked_path(path: str, ignore: list[str]) -> str | None:
    """Why this file must never be sent, or None."""
    base = path.rsplit("/", 1)[-1].lower()
    if not base.endswith(_SAFE_ENV_SUFFIX) and any(re.match(p, base) for p in _SECRET_NAMES):
        return "secret file name"
    for pat in ignore:
        pat = pat.rstrip("/")
        if any(fnmatch.fnmatchcase(c, pat) for c in (path, base)) or path.startswith(pat + "/"):
            return f".relayignore pattern {pat!r}"
    return None


def scrub_text(text: str, personal: list[str]) -> str | None:
    """Label of the first secret or personal string found. Never returns the value."""
    for label, src in _SECRET_PATTERNS:
        if re.search(src, text):
            return label
    for m in re.finditer(_GENERIC, text):
        if not re.search(_PLACEHOLDER, m.group(1)) and len(set(m.group(1))) >= 6:
            return "generic api key/token assignment"
    low = text.lower()
    for i, s in enumerate(personal):
        if s.lower() in low:
            return f"personal string #{i + 1} from scrub.txt"
    return personal_shape(text)


def list_lines(text: str) -> list[str]:
    """Non-empty, non-comment lines (scrub.txt, .relayignore)."""
    return [s for s in (line.strip() for line in text.splitlines()) if s and not s.startswith("#")]


# --- gate --------------------------------------------------------------------


def gate_diff(changed: list[str], allowed: list[str], diff_lines: int) -> str | None:
    """Reason to reject a result before Claude reads it, or None."""
    if not changed:
        return "no changes"
    extra = sorted(set(changed) - set(allowed))
    if extra:
        return f"changed files outside the spec: {', '.join(extra)}"
    if diff_lines > MAX_DIFF_LINES:
        return f"diff is {diff_lines} lines (limit {MAX_DIFF_LINES})"
    return None
