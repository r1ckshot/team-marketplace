#!/usr/bin/env python3
"""Night queue: put a task into the queue repo, list it, show night results.

The queue repo URL comes from the env var NIGHT_QUEUE_REPO (a private git repo; tasks live in
`queue/open/`, the night runner moves them to `queue/done/` or `queue/failed/`). A local clone
is cached in NIGHT_QUEUE_CACHE (default ~/.cache/devflow-night/queue).

Commands (run from inside the project repo):
  add <spec.md> [--first]
                  validate a spec, commit + push it to the queue, delete the spec file; a repo with no
                  finished night task yet is refused without --first (can the runner's token open it?)
  list [--all]    open and running tasks of this repo (or of all repos)
  status          night results for this repo (open `night` PRs, failed tasks, a task running now,
                  tasks that did not run and why); prints nothing when there is nothing, or when
                  the queue is not configured
  cancel <id>     remove an open or failed task (a running one is refused)
  where <id>...   one line per id: open [waiting: ...] | running ... | done <pr> [PR state] |
                  failed: <reason> | none (for ROADMAP `(night: <id>)` markers)
  fits [--priority N]
                  would a new task of priority N (default 1) run tonight? Reads the runner's
                  forecast (`metrics/forecast.json`) and the queue; first word "fits" or not
  machine         what the night machine has (tools, packages, limits): one list for all projects, kept by
                  the runner in `metrics/machine.md`
"""

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

FORECAST_MAX_AGE_H = 20

REQUIRED = ("files", "verify")
DEFAULTS = {"model": "sonnet", "priority": "2", "risk": "medium"}
CHOICES = {
    "model": {"haiku", "sonnet", "opus"},
    "priority": {"1", "2", "3"},
    "risk": {"low", "medium", "high"},
    "kind": {"mechanical", "tests", "bug-test", "bug-symptom", "new-file", "multi-file"},
}
ORDER = ("repo", "base", "after", "files", "context", "verify", "setup", "needs",
         "kind", "model", "model_why", "priority", "risk", "queued")

SECRET_PATTERNS = [
    re.compile(p) for p in (
        r"gh[pousr]_[A-Za-z0-9]{20,}", r"github_pat_[A-Za-z0-9_]{20,}", r"sk-ant-[A-Za-z0-9_-]{10,}",
        r"\bsk-[A-Za-z0-9]{20,}", r"\bAKIA[0-9A-Z]{16}\b", r"\bxox[abps]-[A-Za-z0-9-]{10,}",
        r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    )
]
EMAIL = re.compile(r"[\w.+-]+@([\w-]+\.)+[A-Za-z]{2,}")
EMAIL_OK = re.compile(r"@(example\.(com|org|net)|users\.noreply\.github\.com|anthropic\.com)$", re.I)
IPV4 = re.compile(r"\b(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})\b")
IP_OK = ("127.", "0.", "10.", "192.168.", "203.0.113.", "198.51.100.", "192.0.2.")


class NightError(Exception):
    pass


def git(*args, cwd=None, check=True):
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise NightError(f"git {' '.join(args)}: {p.stderr.strip() or p.stdout.strip()}")
    return p.stdout.strip()


# ---------- spec ----------

def parse_spec(text):
    head, sep, body = text.replace("\r\n", "\n").partition("\n---\n")
    if not sep:
        raise NightError("spec needs a header, a line '---', then the goal")
    fields = {}
    for line in head.splitlines():
        if not line.strip():
            continue
        key, colon, value = line.partition(":")
        if not colon:
            raise NightError(f"bad header line: {line!r}")
        fields[key.strip().lower()] = value.strip()
    return fields, body.strip()


def validate(fields, body):
    errors = [f"missing '{k}:'" for k in REQUIRED if not fields.get(k)]
    if not body:
        errors.append("missing goal text after '---'")
    for key, allowed in CHOICES.items():
        if fields.get(key) and fields[key] not in allowed:
            errors.append(f"{key}: {fields[key]!r} not in {sorted(allowed)}")
    if fields.get("model") == "opus" and not fields.get("model_why"):
        errors.append("model: opus needs 'model_why:' (one line: why sonnet is not enough)")
    unknown = set(fields) - set(ORDER)
    if unknown:
        errors.append(f"unknown keys: {sorted(unknown)}")
    if errors:
        raise NightError("; ".join(errors))


def scan(text, extra=()):
    """Return a list of problems: secrets, real emails, public IPs, scrub-list words."""
    hits = [f"secret-like string ({p.pattern[:20]}...)" for p in SECRET_PATTERNS if p.search(text)]
    for m in EMAIL.finditer(text):
        if not EMAIL_OK.search(m.group(0)):
            hits.append(f"email {m.group(0)}")
    for m in IPV4.finditer(text):
        ip = m.group(0)
        if all(int(x) <= 255 for x in m.groups()) and not ip.startswith(IP_OK) \
                and not re.match(r"172\.(1[6-9]|2\d|3[01])\.", ip):
            hits.append(f"public IP {ip}")
    low = text.lower()
    hits += [f"scrub word #{i + 1}" for i, w in enumerate(extra) if w and w.lower() in low]
    return hits


def scrub_words():
    path = os.environ.get("NIGHT_SCRUB_FILE")
    if not path or not Path(path).is_file():
        return []
    return [w.strip() for w in Path(path).read_text(encoding="utf-8").splitlines()
            if w.strip() and not w.startswith("#")]


def render(fields, body):
    lines = [f"{k}: {fields[k]}" for k in ORDER if fields.get(k)]
    return "\n".join(lines) + "\n---\n" + body.strip() + "\n"


def slug(body, n=6):
    first = next((ln for ln in body.splitlines() if ln.strip()), "task")
    words = re.findall(r"[a-z0-9]+", first.lower())[:n]
    return "-".join(words)[:40].strip("-") or "task"


# ---------- project repo ----------

def project_root():
    try:
        return Path(git("rev-parse", "--show-toplevel"))
    except (NightError, FileNotFoundError):
        return None


def repo_slug(root):
    url = git("remote", "get-url", "origin", cwd=root)
    m = re.search(r"github\.com[:/]+([^/]+/[^/]+?)(?:\.git)?/?$", url)
    if m:
        return m.group(1)
    return Path(url.rstrip("/")).name.removesuffix(".git")  # non-GitHub origin (tests)


def default_branch(root):
    ref = git("symbolic-ref", "--short", "refs/remotes/origin/HEAD", cwd=root, check=False)
    return ref.split("/", 1)[1] if "/" in ref else git("branch", "--show-current", cwd=root)


def night_config(root):
    path = root / ".claude" / "devflow.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("night", {})
    except (OSError, ValueError):
        return {}


def fill_from_project(fields, root):
    fields.setdefault("repo", repo_slug(root))
    fields.setdefault("base", default_branch(root))
    cfg = night_config(root)
    if cfg.get("setup"):
        fields.setdefault("setup", cfg["setup"])
    for k, v in DEFAULTS.items():
        fields.setdefault(k, v)
    base = fields["base"]
    git("fetch", "-q", "origin", base, cwd=root)
    after = fields.get("after") or git("rev-parse", "HEAD", cwd=root)
    ok = subprocess.run(["git", "merge-base", "--is-ancestor", after, f"origin/{base}"],
                        cwd=root, capture_output=True).returncode == 0
    if not ok:
        raise NightError(f"commit {after[:10]} is not on origin/{base}: push it first "
                         f"(the night runner starts from origin/{base})")
    fields["after"] = after


# ---------- queue repo ----------

def queue_url():
    url = os.environ.get("NIGHT_QUEUE_REPO", "").strip()
    if not url:
        raise NightError("NIGHT_QUEUE_REPO is not set (git URL of the private queue repo)")
    return url


def sync_queue():
    url = queue_url()
    cache = Path(os.environ.get("NIGHT_QUEUE_CACHE") or Path.home() / ".cache/devflow-night/queue")
    if not (cache / ".git").is_dir():
        if cache.exists():
            shutil.rmtree(cache)
        cache.parent.mkdir(parents=True, exist_ok=True)
        git("clone", "-q", url, str(cache))
    else:
        git("fetch", "-q", "origin", cwd=cache)
    branch = default_branch(cache)
    git("reset", "-q", "--hard", f"origin/{branch}", cwd=cache)
    git("clean", "-qfd", cwd=cache)
    return cache, branch


def commit_push(change, message):
    """change(cache) edits the working tree and returns paths; retried once on a rejected push."""
    for attempt in (1, 2):
        cache, branch = sync_queue()
        paths = change(cache)
        git("add", "-A", "--", *paths, cwd=cache)
        git("commit", "-q", "-m", message, cwd=cache)
        p = subprocess.run(["git", "push", "-q", "origin", f"HEAD:{branch}"], cwd=cache,
                           capture_output=True, text=True)
        if p.returncode == 0:
            return
        if attempt == 2:
            raise NightError(f"push failed: {p.stderr.strip()}")


def read_tasks(cache, state):
    folder = cache / "queue" / state
    out = []
    for f in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        try:
            fields, body = parse_spec(f.read_text(encoding="utf-8"))
        except NightError:
            fields, body = {}, ""
        out.append((f.stem, fields, body))
    return out


def first_line(body):
    return next((ln.strip() for ln in body.splitlines() if ln.strip()), "")[:90]


# ---------- commands ----------

def cmd_add(spec_path, first=False):
    root = project_root()
    if root is None:
        raise NightError("run inside the project's git repo")
    spec = Path(spec_path)
    fields, body = parse_spec(spec.read_text(encoding="utf-8"))
    validate(fields, body)
    hits = scan(render(fields, body), scrub_words())
    if hits:
        raise NightError("spec holds data that must not leave: " + ", ".join(hits))
    fill_from_project(fields, root)
    if not first and all(f.get("repo") != fields["repo"] for _, f, _ in read_tasks(sync_queue()[0], "done")):
        raise NightError(f"{fields['repo']} has no finished night task yet: ask the user whether the runner's "
                         "GitHub token covers this repo (a token sees one owner only), then add with --first")
    now =dt.datetime.now()
    fields["queued"] = now.strftime("%Y-%m-%d %H:%M")
    name = fields["repo"].split("/")[-1]
    task_id = f"{now:%Y%m%d-%H%M%S}-{name}-{slug(body)}"
    text = render(fields, body)

    def change(cache):
        target = cache / "queue" / "open" / f"{task_id}.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        return [str(target.relative_to(cache).as_posix())]

    commit_push(change, f"chore(queue): add {task_id}")
    spec.unlink()
    print(f"queued {task_id}")


def cmd_list(all_repos):
    cache, _ = sync_queue()
    mine = None if all_repos else (repo_slug(project_root()) if project_root() else None)
    rows = [(s, i, f, b) for s in ("running", "open") for i, f, b in read_tasks(cache, s)
            if mine is None or f.get("repo") == mine]
    for state, task_id, f, b in rows:
        tag = "RUNNING now, " if state == "running" else ""
        print(f"{task_id}  [{tag}{f.get('model')}, p{f.get('priority')}, risk {f.get('risk')}]  {first_line(b)}")
    if not rows:
        print("no open night tasks")


def cmd_status():
    root = project_root()
    if root is None or not os.environ.get("NIGHT_QUEUE_REPO"):
        return
    mine = repo_slug(root)
    try:
        cache, _ = sync_queue()
    except NightError as e:
        print(f"night queue unreachable: {e}")
        return
    failed = [(i, f) for i, f, _ in read_tasks(cache, "failed") if f.get("repo") == mine]
    running = [(i, f) for i, f, _ in read_tasks(cache, "running") if f.get("repo") == mine]
    open_ = [(i, f) for i, f, _ in read_tasks(cache, "open") if f.get("repo") == mine]
    waiting = [(i, f) for i, f in open_ if f.get("waiting")]
    prs = []
    if shutil.which("gh"):
        p = subprocess.run(["gh", "pr", "list", "--label", "night", "--state", "open",
                            "--json", "number,title,url"], cwd=root, capture_output=True, text=True)
        if p.returncode == 0 and p.stdout.strip():
            prs = json.loads(p.stdout)
    for pr in prs:
        print(f"night PR #{pr['number']}: {pr['title']} {pr['url']}")
    for task_id, f in failed:
        print(f"night FAILED {task_id}: {f.get('reason', 'no reason recorded')}")
    for task_id, f in running:
        print(f"night RUNNING now {task_id} (started {f.get('started', '?')}): do not touch {f.get('files')}")
    for task_id, f in waiting:
        print(f"night DID NOT RUN {task_id}: {f['waiting']}")
    if len(open_) > len(waiting):
        print(f"night tasks still queued: {len(open_) - len(waiting)}")


def cmd_fits(priority):
    """Forecast for a task queued now with this priority: the runner's account pick for tonight and
    the tasks that run before it (same or higher priority, all repos) against the per-night PR cap."""
    cache, _ = sync_queue()
    try:
        fc = json.loads((cache / "metrics" / "forecast.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("unknown: no forecast in the queue repo")
        return 1
    age_h = (time.time() - fc.get("computed", 0)) / 3600
    if age_h > FORECAST_MAX_AGE_H:
        print(f"unknown: the forecast is {age_h:.0f} h old")
        return 1
    if not fc.get("account"):
        why = "; ".join(f"{k}: {v}" for k, v in (fc.get("reasons") or {}).items())
        print(f"does not fit: no account has room tonight ({why})")
        return 1
    ahead = [i for i, f, _ in read_tasks(cache, "open") if f.get("priority", "2") <= str(priority)]
    cap = int(fc.get("max_prs", 5))
    if len(ahead) >= cap:
        print(f"does not fit: {len(ahead)} tasks run before it, the cap is {cap} per night")
        return 1
    print(f"fits tonight: {len(ahead)} tasks before it, cap {cap}, account with room: {fc['account']}")
    return 0


def cmd_machine():
    path = sync_queue()[0] / "metrics" / "machine.md"
    if not path.is_file():
        print("unknown: the night runner has not written its machine list yet")
        return 1
    print(path.read_text(encoding="utf-8").strip())
    return 0


def pr_state(url):
    """MERGED / OPEN / CLOSED via gh, or "" when gh is missing or fails."""
    if not shutil.which("gh"):
        return ""
    p = subprocess.run(["gh", "pr", "view", url, "--json", "state", "-q", ".state"],
                       capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def cmd_where(ids):
    cache, _ = sync_queue()
    found = {}
    for state in ("running", "open", "failed", "done"):
        for task_id, f, _ in read_tasks(cache, state):
            found.setdefault(task_id, (state, f))
    for task_id in ids:
        state, f = found.get(task_id, ("none", {}))
        if state == "open":
            extra = f" waiting: {f['waiting']}" if f.get("waiting") else ""
        elif state == "running":
            extra = f" started {f.get('started', '?')}"
        elif state == "done":
            extra = f" {f.get('pr', '')} {pr_state(f['pr']) if f.get('pr') else ''}".rstrip()
        elif state == "failed":
            extra = f": {f.get('reason', 'no reason recorded')}"
        else:
            extra = ""
        print(f"{task_id} {state}{extra}")


def cmd_cancel(task_id):
    def change(cache):
        if (cache / "queue" / "running" / f"{task_id}.md").exists():
            raise NightError(f"{task_id} is running on the night machine now; wait for its PR, then close it")
        for state in ("open", "failed"):
            path = cache / "queue" / state / f"{task_id}.md"
            if path.exists():
                path.unlink()
                return [str(path.relative_to(cache).as_posix())]
        raise NightError(f"no open or failed task {task_id}")

    commit_push(change, f"chore(queue): cancel {task_id}")
    print(f"cancelled {task_id}")


def main(argv):
    if not argv or argv[0] not in {"add", "list", "status", "cancel", "fits", "where", "machine"}:
        print(__doc__)
        return 2
    try:
        if argv[0] == "add" and (len(argv) == 2 or argv[2:] == ["--first"]):
            cmd_add(argv[1], first=len(argv) == 3)
        elif argv[0] == "fits" and argv[1:] in ([], ["--priority", "1"], ["--priority", "2"], ["--priority", "3"]):
            return cmd_fits(int(argv[2]) if len(argv) == 3 else 1)
        elif argv == ["machine"]:
            return cmd_machine()
        elif argv[0] == "where" and len(argv) > 1:
            cmd_where(argv[1:])
        elif argv[0] == "list":
            cmd_list("--all" in argv)
        elif argv[0] == "status":
            cmd_status()
        elif argv[0] == "cancel" and len(argv) == 2:
            cmd_cancel(argv[1])
        else:
            print(__doc__)
            return 2
    except NightError as e:
        print(f"night: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
