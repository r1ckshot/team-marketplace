#!/usr/bin/env python3
"""relay: hand a small, specified coding job to a free external coding CLI.

    relay.py run <spec.md> [--repo DIR]   run one job and gate the diff
    relay.py night [--out DIR]            run open TASKS.md lines, write patches and a report
    relay.py publish <DIR>                open a PR for every patch that passed
    relay.py status                       lanes, quota left, leak check state
    relay.py check                        verify that no harness sends personal data
    relay.py login <opencode|copilot>     log in inside the isolated profile
    relay.py discover [--out FILE]        write the catalog of free models
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import core  # noqa: E402
import lanes  # noqa: E402

PLUGIN = Path(__file__).resolve().parent.parent
CATALOG_URL = "https://raw.githubusercontent.com/r1ckshot/team-marketplace/main/plugins/relay/catalog.json"
MODEL_LISTS = {
    "zen": "https://opencode.ai/zen/v1/models",
    "openrouter": "https://openrouter.ai/api/v1/models",
}
TIMEOUT = 15 * 60
FETCH_TIMEOUT = 5  # seconds; a slow source keeps its last good value instead of stalling discovery
NIGHT_TIMEOUT = 60 * 60
NIGHT_JOBS = 3
_QUOTA = re.compile(r"\b429\b|rate.?limit|quota|too many requests", re.I)


class Blocked(Exception):
    """The job must not run; the message says why and never contains the secret."""


def relay_home() -> Path:
    """RELAY_HOME, else a private folder whose path does not name the user (the model sees it)."""
    if os.environ.get("RELAY_HOME"):
        return Path(os.environ["RELAY_HOME"]).resolve()
    tag = hashlib.sha256(str(Path.home()).encode()).hexdigest()[:8]
    base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) if os.name == "nt" else Path("/var/tmp")
    return base / f"relay-{tag}"


def make_private(home: Path) -> None:
    """Only the current user may use the default folder: it sits in a shared place and holds logins."""
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "nt":
        user = f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ['USERNAME']}"
        r = subprocess.run(["icacls", str(home), "/inheritance:r", "/grant:r", f"{user}:(OI)(CI)F"],
                           capture_output=True, check=False)  # fmt: skip
        failed = r.returncode != 0
    else:
        failed = home.stat().st_uid != os.getuid()
        if not failed:
            home.chmod(0o700)
    if failed:
        raise Blocked(f"{home} belongs to someone else; set RELAY_HOME to a folder of your own")


def _read(path: Path, default: str = "") -> str:
    return path.read_text("utf-8-sig") if path.is_file() else default


def _json(path: Path, default):
    return json.loads(_read(path) or "null") or default


def personal_strings(home: Path) -> list[str]:
    return core.list_lines(_read(home / "scrub.txt"))


def read_ledger(home: Path) -> list[dict]:
    return [json.loads(line) for line in _read(home / "usage.jsonl").splitlines() if line.strip()]


def log_call(home: Path, entry: dict) -> None:
    home.mkdir(parents=True, exist_ok=True)
    with open(home / "usage.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


# --- registry and catalog ----------------------------------------------------


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "relay-discovery"})
    with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as r:  # noqa: S310 - fixed https URLs
        return r.read()


def catalog(home: Path, fetch=_fetch) -> dict:
    """Today's catalog from the repository, else the cached one, else the bundled one."""
    cached = home / "catalog.json"
    today = datetime.now(timezone.utc).date()
    fresh = cached.is_file() and datetime.fromtimestamp(cached.stat().st_mtime, timezone.utc).date() == today
    if not fresh:
        try:
            data = fetch(CATALOG_URL)
            json.loads(data)
            home.mkdir(parents=True, exist_ok=True)
            cached.write_bytes(data)
        except (OSError, ValueError):
            pass
    for path in (cached, PLUGIN / "catalog.json"):
        data = _json(path, None)
        if data:
            return data
    return {}


def load_lanes(home: Path, cat: dict) -> list[dict]:
    """Registry lanes, minus disabled ones and models that vanished from the catalog."""
    disabled = _json(home / "config.json", {}).get("disabled", [])
    out = []
    for lane in _json(PLUGIN / "registry.json", {}).get("lanes", []):
        models = cat.get("providers", {}).get(lane.get("provider", ""))
        gone = models and lane["model"].split("/", 1)[-1] not in models
        if lane["id"] not in disabled and not gone:
            out.append(lane)
    return out


# --- leak check --------------------------------------------------------------


def _version(exe: str, home: Path) -> str:
    profile = home / "home"
    return lanes.run_process([exe, "--version"], home, lanes.isolated_env(profile), 60)[1].strip()


def check_harness(name: str, home: Path, force: bool = False) -> str | None:
    """None when the harness is proven not to send personal data, else the reason."""
    harness = lanes.HARNESSES.get(name)
    exe = harness and harness.find()
    if not exe:
        return f"{name} is not installed or has no runner"
    banned = lanes.markers(personal_strings(home))
    home.mkdir(parents=True, exist_ok=True)
    code = b"".join((PLUGIN / "scripts" / f).read_bytes() for f in ("lanes.py", "relay.py"))
    key = hashlib.sha256(json.dumps([_version(exe, home), str(home), banned]).encode() + code).hexdigest()
    passed = _json(home / "checks.json", {})
    if not force and passed.get(name) == key:
        return None
    why = lanes.leaks(lanes.capture(harness, exe, home), banned)
    passed.pop(name, None)
    if not why:
        passed[name] = key
    (home / "checks.json").write_text(json.dumps(passed), "utf-8")
    return why


# --- job ---------------------------------------------------------------------


def _git(args: list, env: dict | None = None, cwd: Path | None = None) -> bytes:
    r = subprocess.run(["git", *map(str, args)], cwd=cwd, env=env, capture_output=True, check=False)
    if r.returncode:
        raise Blocked(f"git {args[0]} failed: {r.stderr.decode('utf-8', 'replace').strip()}")
    return r.stdout


def project_policy(repo: Path) -> dict:
    """no_train_only unless the repository is proven public and not marked sensitive."""
    cfg = _json(repo / ".claude" / "relay.json", {})
    if cfg.get("enabled") is False:
        raise Blocked("relay is disabled for this project (.claude/relay.json)")
    public = False
    if cfg.get("class") != "sensitive" and shutil.which("gh"):
        r = subprocess.run(["gh", "repo", "view", "--json", "visibility", "-q", ".visibility"], cwd=repo,
                           capture_output=True, text=True, timeout=60, check=False)  # fmt: skip
        public = r.returncode == 0 and r.stdout.strip() == "PUBLIC"
    return {"no_train_only": not public, "verify": cfg.get("verify", ""), "suite": cfg.get("suite", "")}


def collect_files(repo: Path, spec: dict, spec_text: str, personal: list[str]) -> dict[str, bytes]:
    """The files at HEAD that the job sends, each checked. Untracked files never leave."""
    why = core.scrub_text(spec_text, personal)
    if why:
        raise Blocked(f"spec contains: {why}")
    ignore = core.list_lines(_read(repo / ".relayignore"))
    tracked = set(_git(["ls-tree", "-r", "--name-only", "-z", "HEAD"], cwd=repo).decode().split("\0"))
    out = {}
    for path in dict.fromkeys(spec["files"] + spec["context"]):
        why = core.blocked_path(path, ignore)
        if why:
            raise Blocked(f"{path}: {why}")
        if path not in tracked:
            if path in spec["context"]:
                raise Blocked(f"context file is not committed: {path}")
            continue  # a new file the model is asked to create
        data = _git(["show", f"HEAD:{path}"], cwd=repo)
        why = core.scrub_text(f"{path}\n{data.decode('utf-8', 'replace')}", personal)
        if why:
            raise Blocked(f"{path} contains: {why}")
        out[path] = data
    return out


def _prompt(spec: dict) -> str:
    return (
        f"{spec['task']}\n\nChange only these files: {', '.join(spec['files'])}. "
        "You cannot run commands; do not try. Work only inside the current directory."
    )


def attempt(lane: dict, spec: dict, files: dict, run_dir: Path, home: Path, timeout: int) -> dict:
    """One lane, one try: export the files, run the harness, diff against the export."""
    harness = lanes.HARNESSES[lane["harness"]]
    work = home / "jobs" / run_dir.name / lane["id"]
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for path, data in files.items():
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_bytes(data)
    env = lanes.isolated_env(home / "home")
    git_env = env | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_AUTHOR_NAME": "relay", "GIT_AUTHOR_EMAIL": "relay@localhost",
                     "GIT_COMMITTER_NAME": "relay", "GIT_COMMITTER_EMAIL": "relay@localhost"}  # fmt: skip
    # the git directory lives outside the work tree, so the model cannot plant config or hooks
    git = [f"--git-dir={run_dir / (lane['id'] + '.git')}", f"--work-tree={work}"]
    _git([*git, "init", "-q"], git_env, work)
    _git([*git, "add", "-A", "-f"], git_env, work)
    _git([*git, "commit", "-q", "--allow-empty", "-m", "base"], git_env, work)

    argv = harness.command(harness.find(), lane["model"], work, _prompt(spec), run_dir)
    code, out, err = lanes.run_process(argv, work, env | lanes.with_lane_options(harness.env(home / "home"), lane), timeout)
    (run_dir / "stdout").write_text(out, "utf-8")
    (run_dir / "stderr").write_text(err, "utf-8")

    _git([*git, "add", "-A", "-f"], git_env, work)
    staged = [p for p in _git([*git, "diff", "--cached", "--no-renames", "--name-only", "-z"], git_env, work)
              .decode().split("\0") if p]  # fmt: skip
    for path in staged:  # CRLF written by the model would turn a 2-line fix into a whole-file diff
        target = work / path
        if target.is_file():
            data = target.read_bytes()
            fixed = core.normalize_eol(data, files.get(path))
            if fixed != data:
                target.write_bytes(fixed)
    _git([*git, "add", "-A", "-f"], git_env, work)
    diff = [*git, "diff", "--cached", "--no-renames"]
    changed = [p for p in _git([*diff, "--name-only", "-z"], git_env, work).decode().split("\0") if p]
    stat = _git([*diff, "--numstat"], git_env, work).decode().split("\n")
    lines = sum(int(n) for row in stat if row for n in row.split("\t")[:2] if n.isdigit())
    (run_dir / "diff.patch").write_bytes(_git([*diff, "--binary"], git_env, work))

    errors = err + "\n".join(line for line in out.splitlines() if '"error"' in line)
    quota = bool((code != 0 or not changed) and _QUOTA.search(errors))
    infra = "timeout" if code is None else "quota" if quota else f"exit code {code}" if code else None
    reason = infra or core.gate_diff(changed, spec["files"], lines)
    credits = getattr(harness, "credits", lambda _: None)(run_dir)
    tokens = getattr(harness, "tokens", lambda _: None)(run_dir)
    return {"lane": lane["id"], "model": lane["model"], "changed": changed, "diff_lines": lines, "reason": reason,
            "infra": bool(infra), "http_429": quota, "credits": credits, "tokens": tokens, "work": str(work)}  # fmt: skip


def verify(repo: Path, command: str, work: Path, changed: list[str], run_dir: Path, home: Path, timeout: int,
           suite: str = "", mutants: list | None = None) -> str | None:  # fmt: skip
    """Apply the result to a throwaway full worktree and run the checks there.

    Order: the done-when command, then the old suite, then each mutant (a deliberate bug the new tests must catch).
    Returns the reason to reject, or None.
    """
    tree = run_dir / "verify"
    _git(["worktree", "add", "-q", "--detach", tree, "HEAD"], cwd=repo)
    try:
        for path in changed:
            target = tree / path
            if (work / path).is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / path, target)
            else:
                target.unlink(missing_ok=True)
        # model-written code runs here: keep the empty profile, but the normal PATH for tools, and the user name
        # that tools such as icacls need
        keep = {k: os.environ[k] for k in ("PATH", "USERNAME", "USERDOMAIN") if k in os.environ}
        # no .pyc: a same-size mutant written within one second would otherwise run the cached, unmutated code
        env = lanes.isolated_env(home / "home") | keep | {"PYTHONDONTWRITEBYTECODE": "1"}
        log = []

        def run(cmd: str) -> int | None:
            code, out, err = lanes.run_process(cmd, tree, env, timeout, shell=True)
            log.append(f"$ {cmd}\n{out}{err}")
            return code

        try:
            for name, cmd in (("verify", command), ("old suite", suite)):
                if cmd and (code := run(cmd)) != 0:
                    return f"{name} timed out" if code is None else f"{name} failed (exit {code})"
            for path, find, replace in mutants or []:
                target = tree / path
                data = target.read_bytes() if target.is_file() else b""
                if find.encode() not in data:
                    return f"mutant does not apply: {find!r} not in {path}"
                target.write_bytes(data.replace(find.encode(), replace.encode(), 1))
                try:
                    killed = run(command) != 0
                finally:
                    target.write_bytes(data)
                if not killed:
                    return f"mutant survived: {find!r} -> {replace!r} in {path}; the new tests do not catch it"
            return None
        finally:
            (run_dir / "verify.log").write_text("\n".join(log), "utf-8")
    finally:
        subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=repo, capture_output=True, check=False)


def run_best_of(spec_path: Path, repo: Path, home: Path, n: int, timeout: int = TIMEOUT,
                all_lanes: list | None = None) -> dict:  # fmt: skip
    """Try up to `n` different lanes, best lane first; stop at the first result that passes gate and verify.

    A model that fails once can pass on the next run (pilot batch 3 vs 4), so a rejected result is not final until
    `n` lanes have failed. Returns the passing result, else the last one, with `attempts` listing every try.
    """
    pool = all_lanes if all_lanes is not None else load_lanes(home, catalog(home))
    attempts = []
    result = None
    for i in range(max(n, 1)):
        try:
            result = run_job(spec_path, repo, home, timeout, pool, f"-try{i + 1}" if n > 1 else "")
        except Blocked:
            if result is None:  # nothing ran at all: the caller needs the reason
                raise
            break  # no further lane is left
        attempts.append({k: result[k] for k in ("lane", "passed", "reason", "diff_lines", "run_dir")})
        if result["passed"]:
            break
        pool = [x for x in pool if x["id"] != result["lane"]]
    result["attempts"] = attempts
    return result


def run_job(spec_path: Path, repo: Path, home: Path, timeout: int = TIMEOUT, all_lanes: list | None = None,
            tag: str = "") -> dict:  # fmt: skip
    spec_text = _read(spec_path)
    spec = core.parse_spec(spec_text)
    policy = project_policy(repo)
    command = spec["verify"] or policy["verify"]
    if not command:
        raise Blocked("no verify command (spec 'verify:' or .claude/relay.json)")
    files = collect_files(repo, spec, spec_text, personal_strings(home))

    now = datetime.now(timezone.utc)
    pool = all_lanes if all_lanes is not None else load_lanes(home, catalog(home))
    usable = [x for x in pool if lanes.HARNESSES.get(x["harness"]) and lanes.HARNESSES[x["harness"]].find()]
    chosen = core.choose_lanes(usable, spec["tier"], policy["no_train_only"], read_ledger(home), now, spec["kind"])
    if not chosen:
        raise Blocked("no lane available (privacy, tier, quota or not installed); see `relay.py status`")

    run_id = f"{now:%Y%m%d-%H%M%S}-{spec_path.stem}{tag}"
    run_dir = home / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "spec.md").write_text(spec_text, "utf-8")

    result = None
    skipped = []
    tried = 0
    for lane in chosen:
        why = check_harness(lane["harness"], home)
        if why:
            skipped.append(f"{lane['id']}: leak check failed: {why}")
            continue
        started = datetime.now(timezone.utc)
        result = attempt(lane, spec, files, run_dir, home, timeout)
        result["seconds"] = round((datetime.now(timezone.utc) - started).total_seconds())
        entry = {"ts": started.isoformat(), "lane": lane["id"], "job": run_id,
                 "outcome": result["reason"] or "gated", "http_429": result["http_429"],
                 "infra": result["infra"]}  # fmt: skip
        if result["credits"] is not None:  # a lane that reports its cost is counted in credits, not calls
            entry["used"] = result["credits"]
        if result["tokens"] is not None:
            entry["tokens"] = result["tokens"]
        log_call(home, entry)
        tried += 1
        if not result["infra"] or tried == 2:  # infra failure: next lane, once
            break
    if result is None:
        raise Blocked("; ".join(skipped))

    if not result["reason"]:
        result["reason"] = verify(repo, command, Path(result["work"]), result["changed"], run_dir, home, timeout,
                                  spec["suite"] or policy["suite"], spec["mutants"])  # fmt: skip
    shutil.rmtree(home / "jobs" / run_id, ignore_errors=True)
    result.pop("work")
    result.update(passed=not result["reason"], run_dir=str(run_dir), diff=str(run_dir / "diff.patch"), skipped=skipped)
    (run_dir / "result.json").write_text(json.dumps(result, indent=2), "utf-8")
    return result


# --- night -------------------------------------------------------------------


def _gh(args: list, repo: Path) -> str:
    r = subprocess.run(["gh", *args], cwd=repo, capture_output=True, text=True, timeout=60, check=False)
    if r.returncode:
        raise Blocked(f"gh {args[0]} {args[1]} failed: {r.stderr.strip()}")
    return r.stdout


def night_done(repo: Path) -> set[str]:
    """Task ids that already have an open or merged night PR."""
    prs = json.loads(_gh(["pr", "list", "--state", "all", "--limit", "200", "--json", "headRefName,state"], repo))
    found = (re.match(r"relay/night-\d{8}-(.+)$", p["headRefName"]) for p in prs if p["state"] != "CLOSED")
    return {m[1] for m in found if m}


def night(repo: Path, home: Path, out: Path, done: set[str], all_lanes: list | None = None) -> dict:
    """Run up to NIGHT_JOBS tasks from TASKS.md. Writes patches and the report to `out`; pushes nothing."""
    out.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    jobs = []
    for task_id, spec_text in core.parse_tasks(_read(repo / "TASKS.md")):
        left = int(NIGHT_TIMEOUT - (time.monotonic() - start))
        if len(jobs) == NIGHT_JOBS or left <= 0:
            break
        if task_id in done:
            continue
        spec = out / f"{task_id}.md"
        spec.write_text(spec_text, "utf-8")
        job = {"id": task_id, "passed": False}
        try:
            result = run_job(spec, repo, home, min(TIMEOUT, left), all_lanes)
            job.update({k: result[k] for k in ("passed", "reason", "lane", "model", "diff_lines", "seconds")})
            if result["passed"]:
                shutil.copyfile(result["diff"], out / f"{task_id}.patch")
        except (Blocked, ValueError) as e:
            job["reason"] = str(e)
        jobs.append(job)
    report = {"date": f"{datetime.now(timezone.utc):%Y%m%d}", "jobs": jobs, "lanes": status(home)[1:]}
    write_report(out, report)
    return report


def write_report(out: Path, report: dict) -> None:
    rows = [
        f"| {j['id']} | {'pass' if j['passed'] else j.get('reason')} | {j.get('lane', '-')} "
        f"| {j.get('seconds', '-')} | {j.get('pr', '-')} |"
        for j in report["jobs"]
    ]
    lines = [f"# relay night {report['date']}", "", "| task | result | lane | s | PR |", "|---|---|---|---|---|",
             *rows, "", *(f"- {s}" for s in report["lanes"])]  # fmt: skip
    (out / "report.md").write_text("\n".join(lines) + "\n", "utf-8")
    (out / "report.json").write_text(json.dumps(report, indent=2), "utf-8")


def _open_pr(repo: Path, out: Path, task_id: str, spec: dict, job: dict) -> str:
    """Commit the patch on top of HEAD without touching the work tree, push it, open a PR."""
    patch = out / f"{task_id}.patch"
    rows = [r.split("\t", 2) for r in _git(["apply", "--numstat", "-z", patch], cwd=repo).decode().split("\0") if r]
    why = core.gate_diff([r[2] for r in rows], spec["files"], sum(int(n) for r in rows for n in r[:2] if n.isdigit()))
    if why:
        raise Blocked(why)
    env = os.environ | {"GIT_INDEX_FILE": str(out / "index")}
    title = f"chore(relay): night task {task_id}"
    _git(["read-tree", "HEAD"], env, repo)
    _git(["apply", "--cached", patch], env, repo)
    tree = _git(["write-tree"], env, repo).decode().strip()
    sha = _git(["commit-tree", tree, "-p", "HEAD", "-m", title], env, repo).decode().strip()
    branch = f"relay/night-{datetime.now(timezone.utc):%Y%m%d}-{task_id}"
    _git(["push", "-q", "origin", f"{sha}:refs/heads/{branch}"], cwd=repo)
    body = f"{spec['task']}\n\nLane `{job.get('lane')}`, model `{job.get('model')}`; gate and verify passed."
    return _gh(["pr", "create", "--head", branch, "--title", title, "--body", body, "--label", "relay"], repo).strip()


def publish(repo: Path, out: Path) -> dict:
    """Turn the passed patches of a night run into PRs. The report and patches are untrusted input."""
    report = json.loads((out / "report.json").read_text("utf-8"))
    specs = dict(core.parse_tasks(_read(repo / "TASKS.md")))
    for job in report["jobs"]:
        if not job["passed"]:
            continue
        try:
            if job["id"] not in specs:
                raise Blocked("task is not open in TASKS.md")
            job["pr"] = _open_pr(repo, out, job["id"], core.parse_spec(specs[job["id"]]), job)
        except (Blocked, ValueError) as e:
            job.update(passed=False, reason=f"no PR: {e}")
    write_report(out, report)
    return report


# --- discovery ---------------------------------------------------------------


def _is_free(model: dict) -> bool:
    if "pricing" in model:  # OpenRouter: strings, USD per token
        prices = [model["pricing"].get("prompt"), model["pricing"].get("completion")]
    else:  # Zen: cost.text.{input,output}.price
        text = model.get("cost", {}).get("text", {})
        prices = [text.get("input", {}).get("price"), text.get("output", {}).get("price")]
    return all(p is not None and float(p) == 0 for p in prices)


def _page_hash(raw: bytes) -> str:
    text = re.sub(r"(?s)<(script|style)\b.*?</\1>|<[^>]+>", " ", raw.decode("utf-8", "replace"))
    return hashlib.sha256(" ".join(text.split()).encode()).hexdigest()[:16]


def discover(previous: dict, registry: dict, fetch=_fetch) -> tuple[dict, list[str]]:
    """(new catalog, things to re-verify). A source that cannot be read keeps its old value."""
    providers = dict(previous.get("providers", {}))
    pages = dict(previous.get("pages", {}))
    notes = []
    for name, url in MODEL_LISTS.items():
        try:
            models = json.loads(fetch(url))["data"]
            providers[name] = sorted(m["id"] for m in models if _is_free(m))
        except (OSError, ValueError, KeyError, TypeError) as e:
            notes.append(f"{name}: model list unreadable ({type(e).__name__})")
    for lane in registry.get("lanes", []):
        url = lane["source"]
        try:
            digest = _page_hash(fetch(url))
            if url in previous.get("pages", {}) and pages[url] != digest:
                notes.append(f"{lane['id']}: source page changed: {url}")
            pages[url] = digest
        except OSError as e:
            notes.append(f"{lane['id']}: source unreadable ({type(e).__name__}): {url}")
        models = providers.get(lane.get("provider", ""))
        if models and lane["model"].split("/", 1)[-1] not in models:
            notes.append(f"{lane['id']}: model {lane['model']} is no longer listed as free")
    same = providers == previous.get("providers") and pages == previous.get("pages")
    date = previous.get("date") if same else f"{datetime.now(timezone.utc):%Y-%m-%d}"
    return {"date": date, "providers": providers, "pages": pages}, sorted(set(notes))


# --- CLI ---------------------------------------------------------------------


def status(home: Path) -> list[str]:
    now = datetime.now(timezone.utc)
    log = read_ledger(home)
    out = [f"RELAY_HOME {home}"]
    checked = _json(home / "checks.json", {})
    for lane in load_lanes(home, catalog(home)):
        harness = lanes.HARNESSES.get(lane["harness"])
        if not harness:
            state = "off: no leak check for this harness"
        elif not harness.find():
            state = "not installed"
        else:
            until = core.unavailable_until(lane, log, now)
            left = core.remaining(lane, log, now)
            unit = {"copilot": " credits", "opencode-cf": " neurons"}.get(lane["harness"], "") if left is not None else ""
            state = f"exhausted until {until:%Y-%m-%d %H:%M}Z" if until else f"left {'?' if left is None else left}{unit}"
            state += ", leak check passed" if lane["harness"] in checked else ", leak check not run"
        out.append(f"{lane['id']:10} tier {lane['tier']} {lane['privacy']:8} {state}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="relay", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("spec", type=Path)
    run.add_argument("--repo", type=Path, default=Path.cwd())
    run.add_argument("--timeout", type=int, default=TIMEOUT)
    run.add_argument("--best-of", type=int, default=1, metavar="N", help="try up to N lanes until one passes")
    night_cmd = sub.add_parser("night")
    night_cmd.add_argument("--repo", type=Path, default=Path.cwd())
    night_cmd.add_argument("--out", type=Path)
    publish_cmd = sub.add_parser("publish")
    publish_cmd.add_argument("out", type=Path)
    publish_cmd.add_argument("--repo", type=Path, default=Path.cwd())
    sub.add_parser("status")
    sub.add_parser("check")
    sub.add_parser("login").add_argument("harness", choices=sorted(lanes.HARNESSES))
    sub.add_parser("discover").add_argument("--out", type=Path, default=PLUGIN / "catalog.json")
    args = ap.parse_args(argv)
    home = relay_home()
    try:
        if not os.environ.get("RELAY_HOME") and args.cmd != "discover":
            make_private(home)
        if args.cmd == "run":
            result = run_best_of(args.spec, args.repo.resolve(), home, args.best_of, args.timeout)
            print(json.dumps(result, indent=2))
            return 0 if result["passed"] else 1
        if args.cmd == "night":
            repo = args.repo.resolve()
            out = (args.out or home / "reports" / f"{datetime.now(timezone.utc):%Y%m%d-%H%M%S}").resolve()
            night(repo, home, out, night_done(repo))
            print((out / "report.md").read_text("utf-8"))
        elif args.cmd == "publish":
            publish(args.repo.resolve(), args.out.resolve())
            print((args.out / "report.md").read_text("utf-8"))
        elif args.cmd == "status":
            print("\n".join(status(home)))
        elif args.cmd == "check":
            failed = 0
            for name, harness in lanes.HARNESSES.items():
                why = check_harness(name, home, force=True) if harness.find() else "not installed"
                print(f"{name}: {why or 'passed'}")
                failed += bool(why)
            return 1 if failed else 0
        elif args.cmd == "login":
            harness = lanes.HARNESSES[args.harness]
            if not harness.find():
                raise Blocked(f"{args.harness} is not installed")
            profile = home / "home"
            env = lanes.isolated_env(profile) | harness.env(profile)
            return subprocess.run([harness.find(), *harness.login_args], env=env, cwd=profile, check=False).returncode
        else:
            registry = _json(PLUGIN / "registry.json", {})
            data, notes = discover(_json(args.out, {}), registry)
            args.out.write_text(json.dumps(data, indent=2) + "\n", "utf-8")
            print("\n".join(notes))
        return 0
    except (Blocked, ValueError) as e:
        print(f"relay: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
