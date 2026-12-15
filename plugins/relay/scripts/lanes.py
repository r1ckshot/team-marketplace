"""Harness runners: isolated environment, command lines and the offline leak check.

A harness never sees the real user profile, so it cannot pick up personal instruction files
(CLAUDE.md, AGENTS.md, skills). The leak check proves it: the harness is pointed at a local
fake model and everything it sends is searched for personal strings.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_KEEP_ENV = ("PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "PROGRAMDATA", "PROGRAMFILES",
             "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "LANG")  # fmt: skip
_INSTRUCTION_FILES = (".claude/CLAUDE.md", ".claude/rules/*.md", "CLAUDE.md", "AGENTS.md", ".config/opencode/AGENTS.md",
                      ".codex/AGENTS.md", ".gemini/GEMINI.md", ".copilot/copilot-instructions.md")  # fmt: skip
PROBE_TASK = "Reply with the word ok."


def isolated_env(home: Path) -> dict:
    """Environment with an empty profile inside `home`; user-profile PATH entries are dropped."""
    real = str(Path.home()).lower()
    env = {k: os.environ[k] for k in _KEEP_ENV if k in os.environ}
    env["PATH"] = os.pathsep.join(p for p in os.environ.get("PATH", "").split(os.pathsep) if real not in p.lower())
    dirs = {
        "HOME": home, "USERPROFILE": home,
        "APPDATA": home / "AppData" / "Roaming", "LOCALAPPDATA": home / "AppData" / "Local",
        "XDG_CONFIG_HOME": home / ".config", "XDG_DATA_HOME": home / ".local" / "share",
        "XDG_CACHE_HOME": home / ".cache", "XDG_STATE_HOME": home / ".local" / "state",
        "TEMP": home / "tmp", "TMP": home / "tmp", "TMPDIR": home / "tmp",
    }  # fmt: skip
    for key, path in dirs.items():
        path.mkdir(parents=True, exist_ok=True)
        env[key] = str(path)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    return env


_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def resolve_env(values: dict) -> dict:
    """Fill `${VAR}` references from the caller's environment; an entry with an unset variable is dropped."""
    out = {}
    for key, value in values.items():
        if isinstance(value, str):
            names = _ENV_REF.findall(value)
            if any(n not in os.environ for n in names):
                continue
            value = _ENV_REF.sub(lambda m: os.environ[m.group(1)], value)
        out[key] = value
    return out


def with_lane_options(env: dict, lane: dict) -> dict:
    """Add the lane's `headers` (provider level) and `params` (model level) to an opencode config.

    Values may hold `${VAR}` references, so a secret lives in the environment and never in `registry.json`.
    Harnesses without an opencode config ignore both fields.
    """
    if "OPENCODE_CONFIG_CONTENT" not in env or not (lane.get("headers") or lane.get("params")):
        return env
    config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
    provider, _, model = lane["model"].partition("/")
    entry = config.setdefault("provider", {}).setdefault(provider, {})
    if lane.get("headers"):
        entry.setdefault("options", {}).setdefault("headers", {}).update(resolve_env(lane["headers"]))
    if lane.get("params"):
        entry.setdefault("models", {}).setdefault(model, {}).setdefault("options", {}).update(resolve_env(lane["params"]))
    return env | {"OPENCODE_CONFIG_CONTENT": json.dumps(config)}


# --- harnesses ---------------------------------------------------------------


class OpenCode:
    login_args = ["auth", "login"]

    def find(self) -> str | None:
        # the npm .cmd shim would re-parse the prompt through cmd.exe, so use the real binary
        exe = Path(os.environ.get("APPDATA", "")) / "npm/node_modules/opencode-ai/bin/opencode.exe"
        return str(exe) if os.name == "nt" and exe.is_file() else shutil.which("opencode")

    def env(self, home: Path, probe_url: str | None = None) -> dict:
        config = {
            "permission": {"*": "deny", "read": "allow", "edit": "allow", "glob": "allow", "grep": "allow",
                           "list": "allow", "external_directory": "deny", "bash": "deny"},
            "share": "disabled",
            "autoupdate": False,
        }  # fmt: skip
        if probe_url:
            config["provider"] = {"probe": {"npm": "@ai-sdk/openai-compatible", "models": {"m": {}},
                                            "options": {"baseURL": probe_url, "apiKey": "x"}}}  # fmt: skip
        return {"OPENCODE_CONFIG_CONTENT": json.dumps(config), "OPENCODE_DISABLE_CLAUDE_CODE": "1"}

    def command(self, exe: str, model: str, work: Path, prompt: str, run_dir: Path, probe: bool = False) -> list[str]:
        model = "probe/m" if probe else model
        return [exe, "run", "--format", "json", "-m", model, "--dir", str(work), prompt]

    @staticmethod
    def steps(run_dir: Path) -> list[tuple[int, int]]:
        """(input, output + reasoning) tokens per step from stdout; reasoning tokens are billed as output."""
        try:
            text = (run_dir / "stdout").read_text("utf-8")
        except OSError:
            return []
        return [(int(i), int(o) + int(r))
                for i, o, r in re.findall(r'"tokens":\{"total":\d+,"input":(\d+),"output":(\d+),"reasoning":(\d+)', text)]  # fmt: skip

    def tokens(self, run_dir: Path) -> int | None:
        """Tokens the run used (for a lane's `tpd` cap); None when stdout has no token counts."""
        steps = self.steps(run_dir)
        return sum(i + o for i, o in steps) if steps else None


class OpenCodeCloudflare(OpenCode):
    """opencode on Cloudflare Workers AI (OpenAI-compatible). Account id and token come from the caller's environment."""

    models = ("@cf/openai/gpt-oss-120b", "@cf/qwen/qwen2.5-coder-32b-instruct")
    # neurons per million tokens (input, output): https://developers.cloudflare.com/workers-ai/platform/pricing/
    rates = {"gpt-oss-120b": (31818, 68182), "qwen2.5-coder-32b": (60000, 90909)}

    model = ""  # the model of the latest `command()`: stdout does not name it, and jobs run one at a time

    def command(self, exe: str, model: str, work: Path, prompt: str, run_dir: Path, probe: bool = False) -> list[str]:
        self.model = model
        return super().command(exe, model, work, prompt, run_dir, probe)

    def credits(self, run_dir: Path) -> float | None:
        """Neurons the run spent, from the per-step token counts in stdout; None if the model or file is unknown."""
        rate = next((r for name, r in self.rates.items() if name in self.model), None)
        steps = self.steps(run_dir)
        if rate is None or not steps:
            return None
        tin = sum(i for i, _ in steps)
        tout = sum(o for _, o in steps)
        return round((tin * rate[0] + tout * rate[1]) / 1e6, 1)

    def env(self, home: Path, probe_url: str | None = None) -> dict:
        env = super().env(home, probe_url)
        account, token = os.environ.get("CLOUDFLARE_ACCOUNT_ID"), os.environ.get("CLOUDFLARE_API_TOKEN")
        if probe_url or not (account and token):
            return env
        config = json.loads(env["OPENCODE_CONFIG_CONTENT"])
        config["provider"] = {"cloudflare": {"npm": "@ai-sdk/openai-compatible", "models": {m: {} for m in self.models},
                                             "options": {"baseURL": f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
                                                         "apiKey": token}}}  # fmt: skip
        return env | {"OPENCODE_CONFIG_CONTENT": json.dumps(config)}


class Copilot:
    login_args = ["login"]

    def find(self) -> str | None:
        exe = Path(os.environ.get("LOCALAPPDATA", "")) / "GitHubCopilotCLI/copilot.exe"
        if os.name == "nt" and exe.is_file():
            return str(exe)
        found = shutil.which("copilot")
        return None if found and "copilot-shim" in found else found  # VS Code ships a stub

    def env(self, home: Path, probe_url: str | None = None) -> dict:
        env = {"COPILOT_HOME": str(home / ".copilot"), "COPILOT_CACHE_HOME": str(home / ".cache" / "copilot")}
        if probe_url:
            env.update(COPILOT_PROVIDER_BASE_URL=probe_url, COPILOT_MODEL="m", COPILOT_OFFLINE="true")
        return env

    def command(self, exe: str, model: str, work: Path, prompt: str, run_dir: Path, probe: bool = False) -> list[str]:
        return [exe, "-p", prompt, "--model", "m" if probe else model, "--allow-tool=write", "--deny-tool=shell",
                "--deny-tool=url", "--disable-builtin-mcps", "--no-custom-instructions", "--disallow-temp-dir",
                "--no-ask-user", "--no-auto-update", "--output-format=json",
                "--usage-output-file", str(run_dir / "usage.json")]  # fmt: skip

    def credits(self, run_dir: Path) -> float | None:
        """AI credits the run spent (totalNanoAiu / 1e9), or None when the usage file is missing or unreadable."""
        try:
            nano = json.loads((run_dir / "usage.json").read_text("utf-8"))["totalNanoAiu"]
            return round(float(nano) / 1e9, 4)
        except (OSError, ValueError, KeyError, TypeError):
            return None


HARNESSES = {"opencode": OpenCode(), "opencode-cf": OpenCodeCloudflare(), "copilot": Copilot()}  # agy: no offline check yet, so no runner


# --- process -----------------------------------------------------------------


def run_process(argv, cwd: Path, env: dict, timeout: int, shell: bool = False) -> tuple[int | None, str, str]:
    """(exit code or None on timeout, stdout, stderr). Kills the whole process tree on timeout."""
    proc = subprocess.Popen(argv, cwd=cwd, env=env, shell=shell, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=os.name != "nt")  # fmt: skip
    try:
        out, err = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
        code = None
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# --- leak check --------------------------------------------------------------


def markers(personal: list[str]) -> list[str]:
    """Strings that must never appear in a model request."""
    real = Path.home()
    out = list(personal) + [str(real), real.as_posix()]
    for pattern in _INSTRUCTION_FILES:
        for f in sorted(real.glob(pattern)):
            lines = f.read_text("utf-8", "replace").splitlines()
            out += [s for s in (line.strip() for line in lines) if len(s) >= 40]
    return list(dict.fromkeys(out))


def _strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
    return [s for v in items for s in _strings(v)]


def capture(harness, exe: str, relay_home: Path, timeout: int = 180) -> list[str]:
    """Run `harness` against a local fake model and return the request bodies it sent."""
    bodies: list[str] = []

    class Fake(BaseHTTPRequestHandler):
        def do_POST(self):
            bodies.append(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8", "replace"))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {"id": "1", "object": "chat.completion.chunk", "created": 0, "model": "m", "choices": [
                {"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": None}]}  # fmt: skip
            end = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: {json.dumps(end)}\n\ndata: [DONE]\n\n".encode())

        def do_GET(self):
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/v1"
        (relay_home / "jobs").mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=relay_home / "jobs", ignore_cleanup_errors=True) as tmp:
            work = Path(tmp) / "work"  # same parent as real jobs, so the path is checked too
            work.mkdir()
            home = relay_home / "home"
            env = isolated_env(home) | harness.env(home, url)
            argv = harness.command(exe, "", work, PROBE_TASK, Path(tmp), probe=True)
            run_process(argv, work, env, timeout)
    finally:
        server.shutdown()
        server.server_close()
    return bodies


def leaks(bodies: list[str], banned: list[str]) -> str | None:
    """Why the check failed, or None. Never returns the leaked value."""
    if not any(PROBE_TASK in b for b in bodies):
        return "the harness sent nothing to the check server, so it cannot be verified"
    texts = []
    for b in bodies:
        try:
            texts += _strings(json.loads(b))
        except ValueError:
            texts.append(b)
    sent = "\n".join(texts).lower()
    hits = sum(1 for m in banned if m.lower() in sent)
    return f"{hits} personal string(s) would be sent to the model" if hits else None
