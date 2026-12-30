"""Install the plugin in a real OpenCode, and check that its skills and tools work.

    uv run python -m scripts.ci.smoke_opencode

The unit tests in scripts/adapters call the adapter with a stand-in for OpenCode, so an
OpenCode release can break it while they pass (ADR 041). This installs the last commit the
way the README says to, from a local repository in place of GitHub, and needs no model.

It uses whichever `opencode` is on PATH, with a home directory of its own, so it neither
reads nor changes the configuration of whoever runs it. It acts on the tree it ships in
(ADR 027).
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from scripts.ci.validate_manifests import PUBLISHED_SKILL_ROOT, SKILL_FILENAME, skill_dirs

REPO_ROOT = Path(__file__).resolve().parents[2]

COMMAND_TIMEOUT_SECONDS = 180
QUERY_TIMEOUT_SECONDS = 10
READY_TIMEOUT_SECONDS = 60
STOP_TIMEOUT_SECONDS = 10

# How much of OpenCode's log to show when a skill is missing
LOG_TAIL_LINES = 40

# How much of a field to show when it differs, since `content` is a whole skill
SHOWN_CHARACTERS = 200

# What OpenCode takes from a skill. `path` differs by install, so misplaced() checks it
COMPARED_FIELDS = ("autoinvoke", "content", "description", "id", "name")


def isolated_env(home: Path) -> dict[str, str]:
    """Return an environment in which OpenCode sees only what this test installs."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith(("OPENCODE", "XDG_"))}
    return kept | {
        "HOME": str(home),
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_PASSWORD": secrets.token_hex(),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_DATA_HOME": str(home / "data"),
        "XDG_STATE_HOME": str(home / "state"),
    }


def run(command: list[str], timeout: int = COMMAND_TIMEOUT_SECONDS, **kwargs) -> str:
    """Run a command and return its stdout, raising with its output if it fails."""
    result = subprocess.run(
        command,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        text=True,
        timeout=timeout,
        **kwargs,
    )
    if result.returncode:
        raise RuntimeError(
            f"{' '.join(command)} exited {result.returncode}\n{result.stdout}{result.stderr}"
        )
    return result.stdout


def free_port() -> int:
    """Return a port nothing is listening on."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def loaded_skills(expected: set[str], cwd: Path, env: dict[str, str]) -> dict[str, dict]:
    """Start OpenCode, wait for the expected skills to load, and return those by ID.

    Plugins load after the server starts to answer, so an early reply can lack them.
    Skills still missing at the deadline are missing from what this returns, and the end of
    OpenCode's log is printed, since the scratch directory it sits in is deleted.
    """
    port = free_port()
    log = Path(env["XDG_STATE_HOME"]) / "serve.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    query = ["opencode", "api", "--server", f"http://127.0.0.1:{port}", "get", "/api/skill"]
    with log.open("w") as output:
        server = subprocess.Popen(
            ["opencode", "serve", "--port", str(port)],
            cwd=cwd,
            env=env,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            stdout=output,
        )
        try:
            found: dict[str, dict] = {}
            last_error: Exception | None = None
            deadline = time.monotonic() + READY_TIMEOUT_SECONDS
            while time.monotonic() < deadline and not expected <= found.keys():
                time.sleep(1)
                if server.poll() is not None:
                    raise RuntimeError(f"opencode serve stopped:\n{log.read_text()}")
                try:
                    listed = json.loads(
                        run(query, timeout=QUERY_TIMEOUT_SECONDS, cwd=cwd, env=env)
                    )["data"]
                except (RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as exc:
                    last_error = exc
                    continue
                found = {skill["id"]: skill for skill in listed if skill["id"] in expected}
            if not expected <= found.keys():
                tail = "\n".join(log.read_text().splitlines()[-LOG_TAIL_LINES:])
                print(f"⚠️ last query error: {last_error}\n⚠️ OpenCode's log:\n{tail}")
            return found
        finally:
            server.terminate()
            try:
                server.wait(timeout=STOP_TIMEOUT_SECONDS)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


def compare(expected: set[str], native: dict[str, dict], plugin: dict[str, dict]) -> list[str]:
    """Return how the plugin's skills differ from the same ones OpenCode loads by itself."""
    problems = []
    for name in sorted(expected):
        if name not in native or name not in plugin:
            source = "the plugin" if name in native else "OpenCode's own loader"
            problems.append(f"{source} did not load {name}")
            continue
        for field in COMPARED_FIELDS:
            ours, theirs = plugin[name].get(field), native[name].get(field)
            if ours != theirs:
                problems.append(
                    f"{name} has {field} {str(ours)[:SHOWN_CHARACTERS]!r}; "
                    f"OpenCode reads {str(theirs)[:SHOWN_CHARACTERS]!r}"
                )
    return problems


def misplaced(skills: dict[str, dict], root: Path) -> list[str]:
    """Return the skills that were not loaded from under `root`."""
    return [
        f"{name} was loaded from {skill['path']}, not from under {root}"
        for name, skill in sorted(skills.items())
        if not Path(skill["path"]).is_relative_to(root)
    ]


def smoke(repo_root: Path, scratch: Path) -> list[str]:
    """Install the plugin from `repo_root`'s last commit, and return what is wrong."""
    expected = {
        directory.name
        for directory in skill_dirs(PUBLISHED_SKILL_ROOT, repo_root)
        if (repo_root / directory / SKILL_FILENAME).is_file()
    }
    project = scratch / "project"
    project.mkdir()

    # A branch called `main`, so the install follows a branch as a user's does. It is the
    # initial branch too, because npm fails on a repository whose HEAD names no branch
    origin = scratch / "origin.git"
    run(["git", "init", "--bare", "--initial-branch=main", "--quiet", str(origin)])
    run(["git", "push", "--quiet", str(origin), "HEAD:refs/heads/main"], cwd=repo_root)

    env = isolated_env(scratch / "plugin")
    source = f"git+file://{origin}#main"
    run(["opencode", "plugin", "add", source], cwd=project, env=env)
    plugin = loaded_skills(expected, project, env)

    # The same skills through OpenCode's own loader, to hold the adapter's parsing to
    native_env = isolated_env(scratch / "native")
    config = Path(native_env["XDG_CONFIG_HOME"]) / "opencode" / "opencode.json"
    config.parent.mkdir(parents=True)
    config.write_text(json.dumps({"skills": [str(repo_root / PUBLISHED_SKILL_ROOT)]}))
    native = loaded_skills(expected, project, native_env)

    problems = compare(expected, native, plugin)
    problems += misplaced(plugin, Path(env["XDG_CACHE_HOME"]))
    if "writing-adrs" in plugin:
        # The one tool that reads files at the plugin's root, so it proves they were installed
        launcher = Path(plugin["writing-adrs"]["path"]).with_name("adr.sh")
        try:
            run(["sh", str(launcher), "check"], cwd=repo_root, env=env | {"OPENCODE": "1"})
        except RuntimeError as exc:
            problems.append(f"the installed writing-adrs tool failed: {exc}")
    return problems


def main(repo_root: Path) -> int:
    """Run the smoke test. Return 0 on success, 1 on any problem."""
    print(f"▶️ OpenCode {run(['opencode', '--version']).strip()}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        problems = smoke(repo_root, Path(directory).resolve())
    for problem in problems:
        print(f"❌ {problem}", file=sys.stderr)
    if problems:
        return 1
    print("✅ the plugin installs, its skills load, and its tools run")
    return 0


if __name__ == "__main__":
    sys.exit(main(REPO_ROOT))
