# Reflection ledger implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the `reflection` skill a ledger tool so that it counts a pattern across sessions, harnesses and machines.

**Architecture:** A standard-library Python tool ships beside the skill in `skills/reflection/`, in five flat modules: where the ledger is, what a file holds, the two stores, the counting, and the command line. The skill's text calls the tool, and a test holds the two together. ADR 048 and ADR 049 are the decisions, and both were committed before this plan as pre-work, with their entries on ADRs 017, 027 and 038 and the backlog items they owe.

**Tech Stack:** Python 3.12 standard library only, `unittest.TestCase` classes run by pytest, `git` as a subprocess, the root uv workspace for black, ruff and pytest.

**Spec:** `docs/superpowers/specs/2026-12-30-reflection-ledger-design.md`. Where the spec and ADR 048 or ADR 049 differ, the ADR wins: the spec's own last edits say which of its older lines they replace.

**Worktree:** none. Work in the repository checkout on branch `claude/zealous-franklin-70uzp6`, which is already pushed.

## Global Constraints

- Read `docs/adr/048-*.md`, `docs/adr/049-*.md` and `.agents/rules/testing.md` before the first task. Every task's requirements include them.
- The tool imports the standard library only. `skills/reflection/pyproject.toml` declares no runtime dependency.
- Every function annotates its parameters and its return type. Test functions are exempt.
- Only `ledger.py`'s `__main__` line works out where the ledger is. Every other function takes a location, a home, or an environment mapping as a required argument. No function reads `os.environ` or `Path.home()` except through an argument, so a test that omits one fails with a `TypeError`.
- No test writes outside a temporary directory, and no test reaches the network. A Git test uses a bare repository in a temporary directory as its remote.
- Every `git` subprocess gets its environment from an `env` argument, less `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` and `GIT_COMMON_DIR`, plus `GIT_TERMINAL_PROMPT=0`. An inherited `GIT_DIR` would point a command meant for the clone at the session's own repository.
- Every timestamp is a timezone-aware UTC `datetime`, since the root ruff configuration selects `DTZ`.
- Run `black .` in `skills/reflection/` before each `black --check .`: the snippets in this plan are not wrapped to 96 columns.
- No ledger file is rewritten after it is created. Create each with mode `x`.
- Every ledger file and the configuration file is JSON with the integer `"format": 1` as a top-level key.
- NZ English in prose, comments and identifiers. A comment sits on the line above its code.
- A comment that cites a decision names the constraint, since `skills/` ships without `docs/adr/`: for example `# ADR 048: Git commands in the session's checkout only read.`
- `skills/reflection/SKILL.md` stays under 48,000 bytes, names no data directory and no user-data home, and carries ADR 049's first fixed sentence once it uses `${CLAUDE_SKILL_DIR}`.
- This session loads the cached plugin, not the working tree. Run every command in this plan from the repository root against the working tree's files. Task 8 cannot run here: see its first step.

## Review Focus

1. A cloud session with no Git location: the tool must record nothing and exit 4, never write to the default directory. Tested in Task 1 (`ResolveCloudTests`) and Task 6 (`RecordCloudTests`).
2. A `.gitignore` in the ledger repository that ignores the ledger directory: the tool must stop and name the rule, never pass `-f`. Tested in Task 5 (`GitIgnoredTests`).
3. A ledger file written by a newer plugin: the tool must list it by key, hold every verdict at `ask`, and refuse to register. Tested in Task 3 (`UnreadableTests`), Task 4 (`OlderToolTests`) and Task 6 (`RegisterOlderToolTests`).
4. Two reflections in one session, or two harness sessions on one machine at once: each record gets its own file name and the session is counted once. Tested in Task 3 (`SessionFileNameTests`) and Task 4 (`SessionGroupingTests`).
5. A relative `XDG_DATA_HOME`, or no `HOME`: the tool must ignore the first and resolve no home for the second. Tested in Task 1 (`UserDataHomeTests`).

---

## File map

| File | Responsibility |
|------|----------------|
| `skills/reflection/pyproject.toml` | Workspace member: dev toolchain only, as `skills/nz-english/pyproject.toml` |
| `skills/reflection/.gitignore` | Copy of `skills/nz-english/.gitignore` |
| `skills/reflection/location.py` | The user-data home, cloud detection, and which ledger the user configured |
| `skills/reflection/records.py` | What a session record, a pattern file and an alias file hold; validation; context tags |
| `skills/reflection/store.py` | Reading and writing a ledger directory, and syncing one through a Git clone |
| `skills/reflection/counts.py` | Sessions, aliases, and the verdict for each pattern |
| `skills/reflection/ledger.py` | The command line: arguments, output, exit codes |
| `skills/reflection/tests/` | One test module per module above, `test_skill.py`, and `fixtures/ledger-v1/` |
| `skills/reflection/SKILL.md` | The skill's text, changed in Task 8 |
| `pyproject.toml`, `uv.lock` | The new workspace member |
| `README.md` | A `#### reflection` note under "Notes on specific skills" |
| `scripts/ci/validate_manifests.py`, `skills/writing-adrs/{adr.sh,hook.py,sync.sh}` | Citations of ADR 044 move to ADR 049 |
| `docs/adr/` | ADR 031's scope and summary, ADR 017's watch entry, a citation in ADR 046 |

The ledger directory's layout, which ADR 048 fixes for good:

```
<ledger>/patterns/<key>.json
<ledger>/aliases/<retired key>.json
<ledger>/sessions/<YYYYMMDDTHHMMSSZ>-<8 hex characters>.json
```

Under the user-data home, `reflection/` holds `config.json`, `ledger/` (the default ledger) and `pending/<location id>/` (records a push could not deliver, laid out as a ledger). The location id is the first 12 hex characters of the SHA-256 of `repository`, `branch or ""` and `path` joined by newlines, so a record held for one repository is never pushed to another. A directory location has no pending directory.

A pattern key matches `^[a-z0-9]+(-[a-z0-9]+)*$` and is at most 60 characters.

---

### Task 0: Commit the plan and set the hooks path

- [ ] **Step 1: Ask before changing the clone's configuration**

`git config core.hooksPath` is unset in this clone, so no commit regenerates `docs/adr/INDEX.md`. `AGENTS.md` says to run `git config core.hooksPath .githooks` once per clone. It changes `.git/config`, so ask the maintainer first. Without it, run `uv run python skills/writing-adrs/adr.py index` by hand before each commit that touches `docs/adr/`.

- [ ] **Step 2: Confirm the plan is committed**

Run: `git ls-files --error-unmatch docs/superpowers/plans/2026-12-30-reflection-ledger.md`
Expected: exit 0. If it exits 1, commit the plan first, with the `creative-commits` skill. Task 9 removes the file with `git rm`, which needs it tracked.

---

### Task 1: Workspace member and `location.py`

**Files:**
- Create: `skills/reflection/pyproject.toml`, `skills/reflection/.gitignore`, `skills/reflection/tests/__init__.py`, `skills/reflection/location.py`, `skills/reflection/tests/test_location.py`
- Modify: `pyproject.toml` (add `"skills/reflection"` to `members`, in alphabetical order), `uv.lock`

**Interfaces:**
- Produces:

```python
FORMAT = 1
# ADR 049: the directory keeps this name even if the skill is renamed.
USER_DATA_DIRECTORY = "reflection"
ENV_DIRECTORY = "PHX_REFLECTION_LEDGER_DIR"
ENV_REPOSITORY = "PHX_REFLECTION_LEDGER_REPO"
ENV_BRANCH = "PHX_REFLECTION_LEDGER_BRANCH"
ENV_PATH = "PHX_REFLECTION_LEDGER_PATH"
DEFAULT_REPOSITORY_PATH = "reflection-ledger"
CONFIG_FILE = "config.json"

class NoLedger(Exception):
    """No ledger can be used. `reason` is one of the REASON_ constants."""
    reason: str

REASON_NO_HOME = "no-home"
REASON_CLOUD_DEFAULT = "cloud-without-git-location"
REASON_NEWER_CONFIG = "configuration-from-a-newer-plugin"
REASON_UNREACHABLE = "repository-unreachable"

@dataclass(frozen=True)
class Location:
    kind: str            # "directory" or "git"
    directory: Path | None   # the ledger directory, for kind "directory"
    repository: str | None   # clone URL, for kind "git"
    branch: str | None       # None means the repository's default branch
    path: str | None         # directory inside the repository
    source: str          # "environment", "configuration" or "default"
    state: Path | None   # <home>/reflection, or None where there is no home

class BadConfiguration(Exception):
    """A location variable or config.json is malformed. ledger.py exits 3 for a variable, 2 for the file."""
    from_file: bool

def user_data_home(env: Mapping[str, str]) -> Path | None
def pending_directory(location: Location) -> Path | None
def is_cloud(env: Mapping[str, str]) -> bool
def resolve(env: Mapping[str, str]) -> Location
def write_config(state: Path, location: Location | None) -> Path
```

- [ ] **Step 1: Create the workspace member**

Copy `skills/nz-english/pyproject.toml` to `skills/reflection/pyproject.toml`. Change `name` to `"reflection"` and `description` to `"Cross-session ledger for the reflection skill"`, and reword the comment about `scan.py` to name `ledger.py`. Copy `skills/nz-english/.gitignore`. Create an empty `tests/__init__.py`. Add the member to the root `pyproject.toml`.

Run: `uv lock && uv sync --locked`
Expected: exit 0, and `uv.lock` gains a `reflection` package.

- [ ] **Step 2: Write the failing tests in `tests/test_location.py`**

The module docstring says the subject takes its environment as an argument, so no test changes the working directory or the process environment (ADR 027's stance in `.agents/rules/testing.md`).

```python
class UserDataHomeTests(unittest.TestCase):
    """Unit tests for ``user_data_home()``."""

    def test_absolute_xdg(self):
        """An absolute XDG_DATA_HOME gives the home beneath it."""
        self.assertEqual(user_data_home({"XDG_DATA_HOME": "/x", "HOME": "/h"}), Path("/x/phx"))

    def test_relative_xdg_is_ignored(self):
        """A relative XDG_DATA_HOME is invalid, so HOME decides."""
        self.assertEqual(user_data_home({"XDG_DATA_HOME": "rel", "HOME": "/h"}), Path("/h/.local/share/phx"))

    def test_no_home(self):
        """With neither variable there is no home, and no fallback to a temporary directory."""
        self.assertIsNone(user_data_home({}))

    def test_empty_or_relative_home(self):
        """An empty or relative HOME gives no home, as sync.sh treats an empty one."""
        self.assertIsNone(user_data_home({"HOME": ""}))
        self.assertIsNone(user_data_home({"HOME": "rel"}))

class SyncShAgreementTests(unittest.TestCase):
    """Integration tests: the home is the directory sync.sh gives OpenCode and Pi."""
```

`SyncShAgreementTests` runs `sh <repo>/skills/writing-adrs/sync.sh --data-dir` with an environment of exactly `PATH`, `OPENCODE=1`, and the variables under test, for three cases: an absolute `XDG_DATA_HOME`, a relative one with `HOME`, and `HOME` alone. Each asserts `Path(printed) == user_data_home(case)`. A fourth case, `HOME=""`, asserts that `sync.sh` prints nothing and the tool gives `None`. Locate `sync.sh` from `Path(__file__).resolve().parents[2] / "writing-adrs" / "sync.sh"`.

```python
class ResolveTests(unittest.TestCase):
    """Unit tests for ``resolve()``: which source wins."""
```

Cases, each one test with a temporary directory as `HOME`:
- nothing set: `kind == "directory"`, `directory == home/"reflection"/"ledger"`, `source == "default"`
- `ENV_DIRECTORY` set to an absolute path: that directory, `source == "environment"`
- `ENV_DIRECTORY` relative: `BadConfiguration` with `from_file` false
- `ENV_REPOSITORY` set alone: `kind == "git"`, `branch is None`, `path == DEFAULT_REPOSITORY_PATH`
- `ENV_REPOSITORY` with `ENV_BRANCH` and `ENV_PATH`: both carried
- `ENV_DIRECTORY` and `ENV_REPOSITORY` both set: `BadConfiguration`
- `ENV_PATH` absolute, empty, or holding a `..` component: `BadConfiguration`, since it would leave the clone
- a `config.json` that is not JSON, or lacks `format`: `BadConfiguration` with `from_file` true
- a `config.json` written by `write_config` and no variable: the configured location, `source == "configuration"`
- a `config.json` and `ENV_DIRECTORY`: the environment wins
- a `config.json` holding `"format": 2`: `NoLedger` with `REASON_NEWER_CONFIG`
- no `HOME`, nothing set: `NoLedger` with `REASON_NO_HOME`
- no `HOME`, `ENV_DIRECTORY` set: the named directory, `state is None`

```python
class ResolveCloudTests(unittest.TestCase):
    """Unit tests for ``resolve()`` in a cloud session."""
```

Cases: `CLAUDE_CODE_REMOTE=true` with nothing else raises `NoLedger` with `REASON_CLOUD_DEFAULT`; with `ENV_DIRECTORY` it also raises it, since a directory in a container is deleted with it; with `ENV_REPOSITORY` it returns the Git location. `is_cloud` is true only for the value `"true"`.

`WriteConfigTests`: `write_config(state, location)` writes `config.json` with `"format": 1` and the location's fields, replacing an earlier file; `write_config(state, None)` removes it; a round trip through `resolve` gives the same location. The configuration file is a setting, not a ledger file, so it may be replaced.

`PendingDirectoryTests`: a Git location gives `state / "pending" / <12 hex characters>`; two locations that differ only in `branch` give two directories; a directory location, or a location whose `state` is `None`, gives `None`.

- [ ] **Step 3: Run the tests and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_location.py -q`
Expected: collection error, `No module named 'location'`.

- [ ] **Step 4: Implement `location.py`**

Write `write_config` through a temporary file in `state` and `os.replace`, so an interrupted run leaves the old file whole.

- [ ] **Step 5: Run the tests and the linters**

Run: `uv run --directory skills/reflection pytest tests/test_location.py -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check .`
Expected: all pass, exit 0.

- [ ] **Step 6: Commit**

Run `git status` to catch any related unstaged or untracked files (`uv.lock` here), then use the `creative-commits` skill.

---

### Task 2: `records.py`

**Files:**
- Create: `skills/reflection/records.py`, `skills/reflection/tests/test_records.py`

**Interfaces:**
- Consumes: `location.FORMAT`, `location.is_cloud`
- Produces:

```python
SIGNALS = ("correction", "instruction-conflict", "repetitive-toil", "reorganisation", "stale-content")
OUTCOMES = ("recorded", "asked", "declined", "fixed")
SCOPES = ("user", "project")
UNKNOWN = "unknown"
KEY_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_KEY_LENGTH = 60

class Invalid(ValueError):
    """A file's content does not meet the format. The message names the field."""

@dataclass(frozen=True)
class Fix:
    file: str
    summary: str
    scope: str

@dataclass(frozen=True)
class Observation:
    key: str
    signal: str
    summary: str
    outcome: str
    covered: str | None      # "<file>#<heading>" of the instruction that already covers it
    fix: Fix | None          # required for outcome "fixed", refused otherwise
    implicates: str | None   # "<plugin>:<skill>@<version>", free text

@dataclass(frozen=True)
class Context:
    harness: str
    harness_version: str
    provider: str
    model: str
    variant: str
    cloud: bool
    project: str
    host: str          # UNKNOWN in a cloud session
    session_id: str    # UNKNOWN where the harness sets none
    plugin_version: str

@dataclass(frozen=True)
class SessionRecord:
    recorded_at: datetime    # UTC, to the second
    context: Context
    observations: tuple[Observation, ...]

@dataclass(frozen=True)
class Pattern:
    key: str
    definition: str
    is_not: str
    why_new: str
    registered_at: datetime

@dataclass(frozen=True)
class Alias:
    retired: str
    replacement: str
    created_at: datetime

def validate_key(key: str) -> str
def parse_observations(payload: object) -> tuple[Observation, ...]
def context_from(env: Mapping[str, str], supplied: Mapping[str, str], project: str, host: str, plugin_version: str) -> Context
def to_json(item: SessionRecord | Pattern | Alias) -> str
def from_json(text: str, kind: type) -> SessionRecord | Pattern | Alias
def format_of(text: str) -> int | None
```

`to_json` writes sorted keys, two-space indent, a trailing newline and `"format": FORMAT`. `from_json` raises `Invalid` on a missing or mistyped field and ignores a field it does not know, which is how an older tool reads a newer file of the same format. `format_of` returns the integer under `"format"`, or `None` where the text is not a JSON object with one.

`context_from` reads the harness from the environment, first match: `PI_SESSION_ID` gives `"pi"`, with `PI_PROVIDER`, `PI_MODEL` and `PI_REASONING_LEVEL`; `OPENCODE_SESSION_ID` gives `"opencode"`; `CLAUDE_CODE_SESSION_ID` gives `"claude-code"`, with `CLAUDE_CODE_VERSION`. Otherwise the harness is `supplied.get("harness", UNKNOWN)`. For every other tag the environment's value wins over `supplied`, and a tag neither gives is `UNKNOWN`. `host` is forced to `UNKNOWN` when the session is a cloud session.

The JSON on disk, which ADR 048 fixes for good. Keys are written sorted. A field shown as `null` is always present.

```json
{"format": 1, "key": "grep-instead-of-rg", "definition": "…", "is_not": "…", "why_new": "…", "registered_at": "2026-12-30T22:32:05Z"}
```

```json
{"format": 1, "retired": "used-grep", "replacement": "grep-instead-of-rg", "created_at": "2026-12-30T22:32:05Z"}
```

```json
{"format": 1, "recorded_at": "2026-12-30T22:32:05Z",
 "context": {"harness": "claude-code", "harness_version": "2.1.42", "provider": "unknown", "model": "unknown",
             "variant": "unknown", "cloud": false, "project": "acme/app", "host": "laptop",
             "session_id": "…", "plugin_version": "10.1.0"},
 "observations": [{"key": "grep-instead-of-rg", "signal": "correction", "summary": "…", "outcome": "fixed",
                   "covered": null, "implicates": null,
                   "fix": {"file": "AGENTS.md", "summary": "…", "scope": "project"}}]}
```

- [ ] **Step 1: Write the failing tests**

`ValidateKeyTests`: accepts `grep-instead-of-rg`; raises `Invalid` for an upper-case letter, a leading hyphen, a double hyphen, an empty string, a key of 61 characters, and a key containing `/` or `.`.

`ParseObservationsTests`, starting each case from one valid observation and breaking one field:

```python
VALID = {"key": "grep-instead-of-rg", "signal": "correction",
         "summary": "Used grep where the instructions name rg", "outcome": "recorded"}
```

- the valid one parses, and two parse as two
- an unknown `signal` or `outcome` raises `Invalid` naming the field
- `outcome: "fixed"` without `fix` raises; with `fix: {"file": "AGENTS.md", "summary": "…", "scope": "project"}` it parses
- `fix` present with any other outcome raises
- a `fix.scope` outside `SCOPES` raises
- a `fix.file` that is absolute and not under `~` raises: the message says to give the path relative to the repository or as `~/…`
- a `summary` holding a newline, or longer than 200 characters, raises
- a payload that is not a list raises

`ContextFromTests`: one test per harness row above; the environment's `PI_MODEL` wins over a supplied `model`; a supplied `model` is kept on Claude Code; nothing supplied gives `UNKNOWN` for `provider`, `model`, `variant`; a cloud environment gives `host == UNKNOWN` whatever is passed.

`RoundTripTests`: for a `SessionRecord` with two observations, a `Pattern` and an `Alias`, `from_json(to_json(x), type(x)) == x`. `to_json` output holds `"format": 1`. A text with an extra unknown field still parses. A text with `"format": 2` gives `format_of(text) == 2`. `format_of("not json")` is `None`.

- [ ] **Step 2: Run and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_records.py -q`
Expected: `No module named 'records'`.

- [ ] **Step 3: Implement `records.py`**

Timestamps are written as `YYYY-MM-DDTHH:MM:SSZ`.

- [ ] **Step 4: Run the tests and the linters**

Run: `uv run --directory skills/reflection pytest -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check .`
Expected: all pass.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 3: The directory store

**Files:**
- Create: `skills/reflection/store.py`, `skills/reflection/tests/test_store.py`, `skills/reflection/tests/fixtures/ledger-v1/` (one pattern, one alias, two session records, written by hand in format 1)

**Interfaces:**
- Consumes: Task 2's dataclasses, `to_json`, `from_json`, `format_of`, `validate_key`
- Produces:

```python
PATTERNS_DIR = "patterns"
ALIASES_DIR = "aliases"
SESSIONS_DIR = "sessions"

class KeyTaken(Exception):
    """A pattern or alias file with that key exists. `existing` holds the file's text."""
    existing: str

@dataclass(frozen=True)
class Unreadable:
    kind: str        # PATTERNS_DIR, ALIASES_DIR or SESSIONS_DIR
    name: str        # the file's stem: for a pattern or an alias, its key
    format: int | None   # None where the file is not JSON with a format

@dataclass(frozen=True)
class Ledger:
    patterns: tuple[Pattern, ...]
    aliases: tuple[Alias, ...]
    sessions: tuple[SessionRecord, ...]
    unreadable: tuple[Unreadable, ...]

def read(*directories: Path) -> Ledger
def session_file_name(record: SessionRecord, token: str) -> str
def write_session(directory: Path, record: SessionRecord, token: str) -> Path
def write_pattern(directory: Path, pattern: Pattern) -> Path
def write_alias(directory: Path, alias: Alias) -> Path
```

`read` merges several ledger directories, which is how a count includes the pending directory. It reads files named `*.json` only, so a `.gitkeep` or a `.DS_Store` is ignored. A file present in two directories under one name is read once. A file whose format is greater than `FORMAT`, or that fails `from_json`, becomes an `Unreadable` and never raises. A directory that does not exist reads as empty. `read` returns each tuple sorted by file name.

`write_pattern` and `write_alias` raise `KeyTaken` where `patterns/<key>.json` or `aliases/<key>.json` exists. `write_alias` also raises `Invalid` where the retired key and the replacement are equal, or where the replacement has no pattern file and no alias file.

- [ ] **Step 1: Write the failing tests**

`SessionFileNameTests`: a record at `2026-12-30T22:32:05Z` with token `"ab12cd34"` gives `20261230T223205Z-ab12cd34.json`; two tokens give two names.

`WriteTests`, in a temporary directory:
- `write_session` creates `sessions/` and a file that `from_json` reads back equal
- `write_pattern` twice with one key raises `KeyTaken`, `existing` holds the first file's text, and the first file is unchanged
- `write_alias` to an unregistered replacement raises `Invalid`
- `write_alias` of a key to itself raises `Invalid`
- every written file ends in a newline and holds `"format": 1`
- a second `write_session` with identical content and the same token returns the path and raises nothing
- a file that is not `*.json` in `patterns/` is not returned and is not `Unreadable`

`ReadTests`:
- an absent directory gives an empty `Ledger`
- two patterns and two sessions are all returned, guarding against a partial pass
- two directories holding the same session file name give that record once
- two directories holding different files give both

`UnreadableTests`:
- `patterns/newer.json` holding `{"format": 2, "key": "newer"}` gives `Unreadable("patterns", "newer", 2)` and no exception, and the readable pattern beside it is still returned
- a file that is not JSON gives `format=None`
- a format 1 file missing a required field gives an `Unreadable` with `format=1`

`FixtureLedgerTests` (the test ADR 048 requires): `read(FIXTURES / "ledger-v1")` returns one pattern, one alias and two sessions with no `Unreadable`. Its docstring says a new format adds a `ledger-v<n>` fixture and never edits this one.

- [ ] **Step 2: Run and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_store.py -q`
Expected: `No module named 'store'`.

- [ ] **Step 3: Implement the directory half of `store.py`**

Write each file whole to a temporary name in the same directory, then `os.link` it to its final name and remove the temporary one. `os.link` fails where the name exists, so creation is exclusive and a killed run never leaves half a file. Map `FileExistsError` to `KeyTaken` for a pattern or an alias. The temporary name does not end in `.json`. For a session file alone, where the existing file's text equals the new text, treat the write as done: a retry after a push whose acknowledgement was lost meets its own file. A session file that exists with other content is a programming error and propagates. A pattern or alias file that exists always raises `KeyTaken`, identical or not.

- [ ] **Step 4: Run the tests and the linters**

Run: `uv run --directory skills/reflection pytest -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check .`
Expected: all pass.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 4: `counts.py`

**Files:**
- Create: `skills/reflection/counts.py`, `skills/reflection/tests/test_counts.py`

**Interfaces:**
- Consumes: `store.Ledger`, Task 2's dataclasses
- Produces:

```python
SESSION_GAP = timedelta(hours=6)
ASK_SESSIONS = 2
APPLY_SESSIONS = 3
QUIET_SESSIONS = 3
REGISTRY_REVISIT_SIZE = 300
ALIAS_REVISIT_SHARE = 0.2

VERDICT_RECORD = "record"
VERDICT_ASK = "ask"
VERDICT_APPLY = "apply"
VERDICT_QUIET = "quiet"
VERDICT_FAILED_RULE = "failed-rule"
VERDICT_FIXED_ELSEWHERE = "fixed-elsewhere"

@dataclass(frozen=True)
class Seen:
    session: str             # the session's identity, as session_identity() gives it
    recorded_at: datetime
    context: Context
    observation: Observation

@dataclass(frozen=True)
class PatternCount:
    key: str                 # the surviving key after aliases
    merged: tuple[str, ...]  # every key counted under it, sorted
    definition: str | None   # None where the pattern file is unreadable
    is_not: str | None
    sessions: int
    last_seen: datetime | None
    verdict: str
    declined_at: datetime | None
    fix: Fix | None          # the fix a failed-rule or fixed-elsewhere verdict rests on
    observed_now: bool       # the current session observed it
    seen: tuple[Seen, ...]

def session_identity(records: Sequence[SessionRecord]) -> dict[int, str]
def canonical(aliases: Sequence[Alias]) -> tuple[dict[str, str], tuple[tuple[str, ...], ...]]
def count(ledger: Ledger, current: SessionRecord | None) -> tuple[PatternCount, ...]
def notices(ledger: Ledger) -> tuple[str, ...]
```

`session_identity` maps each record's index to a session name. Records whose `session_id` is not `UNKNOWN` share a session where `(harness, session_id)` match. The rest are grouped by `(host, project)` in time order, a record joining the session of the record before it where the gap is at most `SESSION_GAP`.

`canonical` returns a map from every key to its surviving key, and the cycles it found. A chain `a → b → c` resolves to `c`. Every key in a cycle resolves to the cycle's alphabetically first key.

`count` gives one `PatternCount` per surviving key, sorted by key, including a registered pattern nobody has observed (`sessions == 0`, `VERDICT_RECORD`). `current` is the session asking, as a draft record that is not in the ledger yet, or `None` for a plain listing. `count` treats it as one more session, the newest, so that "the current one included" holds before the record is written. Where the ledger already holds records with `current`'s session identity, `current` joins that session. The verdict is the first rule that applies, in this order:

1. **Quiet.** The pattern has a `declined` observation, and fewer than `QUIET_SESSIONS` sessions later than the newest refusal have seen it.
2. **Failed rule.** Any observation has `covered` set and is in the newest session that saw the pattern. Or: the pattern has a `fixed` observation, a later session saw it again, and the fix applied to that later session. "The fix" here and in rule 3 is the pattern's newest `fixed` observation alone, so a rule that was rewritten and has held since stops being reported. A `project` fix applies where the projects match. A `user` fix applies where `harness` and `cloud` both match.
3. **Fixed elsewhere.** A `fixed` observation, a later session that saw it again, and no fix that applied to that session.
4. **Ask**, where the pattern was ever declined (rule 1 no longer holding): a declined pattern is never applied automatically.
5. Where the ledger holds any `Unreadable`, a verdict that would be **apply** is **ask**: ADR 048's rule for an older tool. `record` stays `record`.
6. **Apply** at `APPLY_SESSIONS` sessions or more, **ask** at `ASK_SESSIONS`, otherwise **record**.

A second observation inside the session that made the fix never counts as "later".

`notices` returns one line for each that holds: more than `REGISTRY_REVISIT_SIZE` patterns; aliases numbering more than `ALIAS_REVISIT_SHARE` of the pattern files; each alias cycle; any `Unreadable` whose `format` exceeds `FORMAT`, saying this plugin is the older side and listing the names; and any other `Unreadable`, saying the file is damaged and naming it. Each of the first two lines ends by naming ADR 048's revisit condition in words.

- [ ] **Step 1: Write the failing tests**

Build records with a helper `record(at, session_id, observations, **context)` in a fixture base `CountsTestCase`.

`SessionGroupingTests`:
- two records with one `session_id` are one session
- the same `session_id` under two harness names is two sessions
- with `session_id` `UNKNOWN`: records at 09:00 and 14:00 on one host and project are one session; 09:00 and 15:01 are two; 09:00, 14:00 and 19:00 are one, since the window chains
- the same times on two hosts are two sessions

`CanonicalTests`: a chain resolves to its end; a two-key cycle resolves both keys to the alphabetically first and reports the cycle; no aliases gives an identity map.

`VerdictTests`, one test per line:
- one session: `record`
- two sessions: `ask`; three: `apply`
- ten observations in one session: `sessions == 1`, `record`
- a pattern and its alias, each seen in one session: one `PatternCount`, `sessions == 2`, both keys in `merged`
- declined, then seen in two later sessions: `quiet`, `declined_at` set
- declined, then seen in three later sessions: `ask`, never `apply`
- a `covered` observation in the newest session: `failed-rule`
- a project fix, then the same project sees it in a later session: `failed-rule`, `fix` set
- a project fix, then another project sees it: `fixed-elsewhere`
- a user fix on local Claude Code, then a cloud Claude Code session sees it: `fixed-elsewhere`
- a user fix on local Claude Code, then a local Claude Code session in another project sees it: `failed-rule`
- a fix and a second observation in the same session, and nothing later: not a failed rule
- a failed rule on a pattern with three sessions is still `failed-rule`, not `apply`
- a registered pattern never observed appears with `sessions == 0`
- one earlier session plus `current` observing the pattern: `ask`, `observed_now` true
- an earlier project fix plus `current` in that project observing it: `failed-rule`
- a `covered` observation in `current` alone: `failed-rule`
- a pattern in the ledger that `current` does not observe: `observed_now` false
- `current` sharing a session identity with a ledger record: `sessions == 1`
- fix, recurrence, second fix, and nothing later: not `failed-rule`

`OlderToolTests`: with one `Unreadable` in the ledger, a pattern seen in three sessions is `ask` and a pattern seen in one stays `record`; an unreadable pattern file whose key a session record cites appears with `definition is None`; `notices` holds the older-side line naming the key.

`NoticesTests`: 301 patterns gives the registry line and 300 does not; 3 aliases against 10 patterns gives the alias line and 2 does not; a clean ledger gives no notices.

- [ ] **Step 2: Run and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_counts.py -q`
Expected: `No module named 'counts'`.

- [ ] **Step 3: Implement `counts.py`**

- [ ] **Step 4: Run the tests and the linters**

Run: `uv run --directory skills/reflection pytest -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check .`
Expected: all pass.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 5: The Git store

**Files:**
- Modify: `skills/reflection/store.py`, `skills/reflection/tests/test_store.py`

**Interfaces:**
- Consumes: Task 1's `Location`, `NoLedger`, `REASON_UNREACHABLE`; Task 3's functions
- Produces:

```python
PUSH_ATTEMPTS = 3
COMMIT_MESSAGE = "Record reflection ledger entries"
COMMIT_NAME = "phx reflection"
COMMIT_EMAIL = "noreply@phx.invalid"
SLOW_SYNC_SECONDS = 10.0
GIT_TIMEOUT_SECONDS = 120

class Ignored(Exception):
    """A .gitignore in the ledger repository ignores a ledger file. `rule` is `git check-ignore -v`'s line."""
    rule: str

class NotPushed(Exception):
    """Every push attempt was rejected. `detail` is git's last message."""
    detail: str

@dataclass(frozen=True)
class Synced:
    ledger: Ledger
    seconds: float
    delivered: tuple[str, ...]   # pending file names this sync pushed and then removed

def git_env(env: Mapping[str, str]) -> dict[str, str]
def sync_read(location: Location, pending: Path | None, env: Mapping[str, str], clock: Callable[[], float]) -> Synced
def sync_write(location: Location, write: Callable[[Path], Path], env: Mapping[str, str], clock: Callable[[], float]) -> Synced
```

Both make a clone with `git clone --depth 1 --no-tags [--branch <branch>] <repository> <temporary directory>` and delete the temporary directory in a `finally`. A clone that fails raises `NoLedger(REASON_UNREACHABLE)`.

`sync_read` clones, copies every file under `pending` that the clone lacks into the clone's ledger directory, and if it copied any, commits and pushes them, removing from `pending` each file the push delivered. A push failure during `sync_read` is not an error: the files stay pending. It returns `store.read(clone_ledger, pending)`.

`sync_write` clones, calls `write(clone_ledger)`, which creates one file and may raise `KeyTaken`, then runs `git check-ignore -v -- <the new file>`. Where that names a rule it raises `Ignored` and stages nothing. Otherwise it stages that one file with `git add -- <the new file>`, never `-f`. It commits with `-c user.name=… -c user.email=…` `-c commit.gpgsign=false` and `COMMIT_MESSAGE`, and pushes with `git push origin HEAD:refs/heads/<the clone's current branch>`, so the user's `push.default` plays no part. Any non-zero push counts as rejected. Where the push is rejected it starts again from a new clone, calling `write` again, `PUSH_ATTEMPTS` times in all, then raises `NotPushed`. `KeyTaken` raised on a retry propagates: another machine registered the key meanwhile.

Every `git` call runs with `env=git_env(env)`, `timeout=GIT_TIMEOUT_SECONDS`, and `cwd` set to the clone, except `git clone` itself, which runs in the temporary directory's parent. `git_env` is the rule in Global Constraints. `Synced.seconds` is measured with `clock`, which `ledger.py` passes as `time.monotonic`. No function here takes or reads the session's own checkout.

Edge cases, each decided here:

- A clone fails for any reason, a named branch that does not exist included: `NoLedger(REASON_UNREACHABLE)`, with git's message as the exception's text.
- A repository with no commits clones with exit 0, so after each clone run `git rev-parse --verify HEAD` in it, and treat a failure the same way. `UnreachableTests` covers an empty bare repository. The README says the ledger repository needs one commit.
- `sync_read` makes one push attempt for pending files and never retries. A pending file that `git check-ignore` matches stays pending, and `sync_read` raises `Ignored`.
- `sync_write` does not touch the pending directory.
- `sync_read` with `pending=None` reads the clone alone.

- [ ] **Step 1: Write the failing tests**

Add a fixture base to `tests/test_store.py`:

```python
class GitTestCase(unittest.TestCase):
    """A bare repository in a temp directory, with one commit on `main`, standing in for the remote."""
```

`setUp` runs `git init --bare -b main`, clones it, commits a `README.md`, pushes, and exposes `self.location` (kind `"git"`, `repository=bare.as_uri()`, `branch=None`, `path="reflection-ledger"`) and `self.pending`. A helper `remote_files()` returns the sorted paths in the bare repository's `main` from `git ls-tree -r --name-only main`. Skip the class with `unittest.skipUnless(shutil.which("git"), …)`.

`self.env` holds `PATH` from the process, `GIT_CONFIG_GLOBAL=os.devnull` and `GIT_CONFIG_SYSTEM=os.devnull`, and every fixture commit passes `-c user.name=… -c user.email=…`, as `skills/mutation-testing/tests/test_mutate.py` does. A CI runner has no Git identity. The fixture uses a `file://` URL because Git ignores `--depth` for a plain path.

`SyncWriteTests`:
- writing a session record puts `reflection-ledger/sessions/<name>.json` in `remote_files()`, and nothing else new
- the commit's subject is `COMMIT_MESSAGE` and it touches only paths under `reflection-ledger/`
- two writes give two files, and the temporary clone directories are gone afterwards
- a `branch="ledger"` location whose branch exists is written to that branch, and `main` is unchanged
- registering one key twice raises `KeyTaken` the second time, carrying the remote's text
- the clone a write makes is shallow: have `write` record `git rev-parse --is-shallow-repository` from inside the clone, and assert `true`
- with `GIT_DIR` set in `env` to another repository's `.git`, the write still lands in the bare repository and the other repository's `HEAD` is unchanged
- `Synced.seconds` is the difference between two readings of an injected `clock`

`GitIgnoredTests`: with a `.gitignore` of `*` and `!README.md` committed to the remote, `sync_write` raises `Ignored`, `rule` names `.gitignore`, and `remote_files()` is unchanged.

`PushRejectedTests`: install a `pre-receive` hook in the bare repository that exits 1. `sync_write` raises `NotPushed`, and the hook's log shows exactly `PUSH_ATTEMPTS` attempts (have the hook append a line to a file).

`UnreachableTests`: a `repository` path that does not exist raises `NoLedger` with `REASON_UNREACHABLE` from both functions.

`PendingTests`:
- a session file placed under `pending/sessions/` is in `remote_files()` after `sync_read`, is gone from `pending`, and is named in `delivered`
- with the rejecting hook installed, `sync_read` still returns a ledger that includes the pending record, and the file stays pending
- a pending file the remote already holds is removed from `pending` and nothing is committed

- [ ] **Step 2: Run and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_store.py -q`
Expected: the new classes fail with `AttributeError` or `ImportError` on `sync_write`.

- [ ] **Step 3: Implement the Git half of `store.py`**

- [ ] **Step 4: Run the tests and the linters**

Run: `uv run --directory skills/reflection pytest -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check .`
Expected: all pass.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 6: `ledger.py`, the command line

**Files:**
- Create: `skills/reflection/ledger.py`, `skills/reflection/tests/test_ledger.py`

**Interfaces:**
- Consumes: everything above
- Produces: `def main(argv: Sequence[str], env: Mapping[str, str], cwd: Path, skill_dir: Path, clock: Callable[[], float]) -> int`, called from the `__main__` line as `sys.exit(main(sys.argv[1:], os.environ, Path.cwd(), SKILL_DIR, time.monotonic))` with `SKILL_DIR = Path(__file__).resolve().parent`.

Exit codes, as constants `EXIT_OK = 0`, `EXIT_FAILED = 2`, `EXIT_USAGE = 3`, `EXIT_NO_LEDGER = 4`:

| Code | Meaning |
|------|---------|
| 0 | Done. For `record`, also when the record is held pending: the output says so. |
| 2 | The run failed: `Ignored`, an unexpected Git error, an unreadable configuration file. |
| 3 | A bad argument or a refused input: an unregistered key, an invalid observation, a taken key, a registration by an older tool. |
| 4 | No ledger: any `NoLedger`. The skill reflects on the current session alone. |

Every command prints one JSON object to standard output, whatever its exit code. On a non-zero exit the object is `{"error": "<one line>", "reason": "<a REASON_ constant, or null>"}`, and the same line goes to standard error. Commands:

| Command | Does |
|---------|------|
| `status` | Prints the location (`kind`, `source`, the directory or repository, branch, path), `cloud`, the count of pending files, and `notices`. |
| `patterns` | Reads the ledger and prints `patterns` (each `PatternCount` without `seen`), `unreadable`, `delivered` and `notices`. |
| `counts --file PATH` | As `patterns`, counting the draft observations in `PATH` as the current session. Each pattern carries `observed_now`, and `seen` where its verdict is not `record`. Writes nothing. Refuses an unregistered key as `record` does. |
| `register KEY --definition TEXT --is-not TEXT --why-new TEXT` | Writes a pattern file. |
| `alias RETIRED --to KEY` | Writes an alias file. |
| `record --file PATH [--harness-version V] [--provider P] [--model M] [--variant V] [--harness H]` | Writes one session record from the JSON list of observations in `PATH`. An empty list is valid and records an empty reflection. |
| `configure (--directory PATH \| --repository URL [--branch B] [--path P] \| --default)` | Writes or removes the configuration file. |

Rules that span commands:

- A Git location reads through `sync_read` and writes through `sync_write`. A directory location uses `store.read(directory)` and the `write_*` functions directly.
- `record` refuses an observation whose key is neither a pattern nor an alias in the ledger it has just read, with exit 3 and the unregistered keys listed.
- `record` after `NotPushed` writes the record under `location.pending_directory(location)` and exits 0 with `"pushed": false`. Where the session is a cloud session it adds `"lost_with_container": true`. Where there is no `state` directory it exits 2.
- `register` and `alias` after `NotPushed` exit 2 and write nothing: a registration that cannot be pushed fails.
- `register` and `alias` exit 3 where the ledger holds any `Unreadable` in `patterns/` or `aliases/`, naming them and saying this plugin is older than the one that wrote them.
- `register` on a taken key exits 3 and prints the existing definition.
- A sync slower than `SLOW_SYNC_SECONDS` adds a notice naming ADR 048's revisit condition in words.
- The project tag comes from `git -C <cwd> remote get-url origin`, reduced to `owner/name` with any credentials, host and `.git` suffix removed. Where that fails, it is the name of the directory `git -C <cwd> rev-parse --path-format=absolute --git-common-dir` gives, less its `.git` component. Where `cwd` is not a repository it is `UNKNOWN`. Where `git` is not found, it is `UNKNOWN` too. These are the only Git commands run in `cwd`, and both only read.
- The plugin version is read from `skill_dir.parents[1] / ".claude-plugin" / "plugin.json"`, and is `UNKNOWN` where that file is absent.
- The host tag is `socket.gethostname()`, taken in `main` and passed down.
- The session file's token is `secrets.token_hex(4)`.

- [ ] **Step 1: Write the failing tests**

A fixture base `LedgerTestCase` gives a temporary `HOME`, an environment mapping holding `HOME`, the process's `PATH`, and `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` set to `os.devnull`, a temporary `cwd` that is not a repository, and `run(*argv, env=None)` returning `(exit_code, parsed_stdout, stderr)` by calling `main` under `contextlib.redirect_stdout` and `redirect_stderr`.

`AnchorTests`, as `.agents/rules/testing.md` requires for a module shipped under `skills/`: after a `chdir` into a temp directory `SKILL_DIR` is absolute and outside it; with no `chdir`, `SKILL_DIR / "SKILL.md"` and `SKILL_DIR / "location.py"` exist.

`RecordTests` (directory ledger at the default):
- the untouched fixture passes: `register` then `record` of one valid observation exits 0 and `counts` shows `sessions == 1`
- `record` with an unregistered key exits 3, names the key, and writes no session file
- `record` with an empty list exits 0 and writes one session file
- `record --model m` stores `model == "m"`; with `PI_SESSION_ID` and `PI_MODEL=x` in the environment it stores `x`
- two `record` runs with one `CLAUDE_CODE_SESSION_ID` give two files and `sessions == 1`
- a key that is an alias is accepted

`RegisterTests`: a taken key exits 3 and prints the existing definition; an invalid key exits 3; a missing `--why-new` exits 3.

`RegisterOlderToolTests`: with `patterns/newer.json` at format 2 in the ledger, `register` exits 3 and its error names `newer`; `record` against a readable key still exits 0.

`RecordCloudTests`: with `CLAUDE_CODE_REMOTE=true` and nothing else, `record`, `patterns` and `status` exit 4, standard error says a cloud session needs a Git location and names `PHX_REFLECTION_LEDGER_REPO`, and the temporary `HOME` holds no file afterwards.

`NoHomeTests`: with an empty environment every command exits 4, `configure` included, and prints `"reason": "no-home"`. With only `PHX_REFLECTION_LEDGER_DIR` set, `register` and `patterns` exit 0.

`ConfigureTests`: `configure --directory /abs` then `status` shows `source == "configuration"`; `configure --default` removes it; a relative `--directory` exits 3; `configure` with no `HOME` exits 4.

`BadConfigurationTests`: a relative `PHX_REFLECTION_LEDGER_DIR` exits 3; a `config.json` that is not JSON exits 2; a `config.json` at format 2 exits 4 and its error says this plugin is older than the one that wrote it.

`CountsCommandTests`: with one earlier session recorded, `counts --file` holding the same key reports `ask` and `observed_now` true, and the ledger holds no new file afterwards.

`SlowSyncTests`: with `main` given a clock that advances 11 seconds per sync, `patterns` against a Git location carries the slow-sync notice; at 9 seconds it does not. `main` takes `clock: Callable[[], float]` as a fifth argument for this.

`GitCommandTests` (reusing `GitTestCase` from `tests/test_store.py`, with `PHX_REFLECTION_LEDGER_REPO` set to the bare repository): `register` then `record` then `counts` round-trips; with the rejecting hook, `register` exits 2 and writes nothing under `pending/`, while `record` of an observation whose key was registered before the hook was installed exits 0 with `"pushed": false` and one file under `pending_directory(location) / "sessions"`; the next `patterns` run, with the hook removed, reports that file delivered.

`ProjectTagTests`: in a repository whose `origin` is `https://user:token@github.com/acme/app.git`, the recorded project is `acme/app` and the stored record holds neither `token` nor `github.com`; with no remote, it is the work tree's directory name.
It also asserts the session's checkout is untouched by a `record` run: `git rev-parse HEAD`, `git status --porcelain` and the index file's bytes are the same before and after. `GitCommandTests` asserts `"lost_with_container": true` where `CLAUDE_CODE_REMOTE=true` and the push is rejected.

- [ ] **Step 2: Run and see them fail**

Run: `uv run --directory skills/reflection pytest tests/test_ledger.py -q`
Expected: `No module named 'ledger'`.

- [ ] **Step 3: Implement `ledger.py`**

Use `argparse` with subparsers, and map an `argparse` error to exit 3 by overriding `ArgumentParser.error`.

- [ ] **Step 4: Run every check the pull request will run**

Run:

```bash
uv run --directory skills/reflection pytest -q && uv run --directory skills/reflection ruff check . && uv run --directory skills/reflection black --check . && uv run python -m scripts.ci.validate_manifests && python3 skills/reflection/ledger.py status; echo "status exit $?"
```

Expected: the first four pass. In this cloud session the last prints the cloud-session error and `status exit 4`; in a local session it prints the default location and `status exit 0`.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 7: Move the citations of ADR 044, and write the README note

**Files:**
- Modify: `scripts/ci/validate_manifests.py` (two comments), `skills/writing-adrs/adr.sh`, `skills/writing-adrs/hook.py`, `skills/writing-adrs/sync.sh` (one comment each), `docs/adr/046-*.md`, `docs/backlog/write-skill-text-that-reads-the-same-on-every-harness.md`, `docs/adr/031-*.md`, `README.md`

`CHANGELOG.md` is not touched: its entries stay as released.

- [ ] **Step 1: Move each citation**

Change these, and no others. In ADR 046 and the backlog item, add ADR 049's link definition beside ADR 044's and keep both, in alphabetical order.

| Where | Change |
|-------|--------|
| `scripts/ci/validate_manifests.py`, both comments | `ADR 044` becomes `ADR 049` |
| `skills/writing-adrs/adr.sh`, `hook.py`, `sync.sh`, one comment each | `ADR 044` becomes `ADR 049` |
| ADR 046, "because [ADR 044][] has an agent on OpenCode find" | `[ADR 049][]` |
| ADR 046, "ADR 044 stands." | "ADR 049, which restates ADR 044, stands." |
| The backlog item, "[ADR 044][] has it use the bare name" | `[ADR 049][]` |

Leave these as they are, since each narrates what happened on its date: "Amended by [ADR 044][]" in ADRs 034 and 042; ADR 045's "groundwork ([ADR 044][])"; ADR 046's "The fixed sentence from ADR 044 gains a clause", which sits in a rejected option; and the backlog item's "[ADR 044][] decided the spelling".

Run: `rg -n 'ADR 044' -g '!docs/adr/044-*' -g '!docs/adr/049-*' -g '!CHANGELOG.md' -g '!docs/superpowers/**' .`
Expected: only the lines the paragraph above says to leave, and each `[ADR 044]:` link definition.

- [ ] **Step 2: Add `skills/reflection/` to ADR 031**

Add `skills/reflection/` to ADR 031's `scope`, in order, and change "each of the three tool-shipping skills" in its summary to "each tool-shipping skill". Add nothing else to its body.

- [ ] **Step 3: Write the README note**

Add `#### reflection` under "Notes on specific skills", between `nz-english` and `technical-writing`, written with `phx:technical-writing`. It says, in this order:

- what the ledger is for, in two sentences
- that by default it is private and sits under `${XDG_DATA_HOME:-$HOME/.local/share}/phx/reflection`
- how to move it, framed as the `nz-english` note frames its command, as something to ask the agent to run so that `${CLAUDE_SKILL_DIR}` resolves: the two commands `python3 "${CLAUDE_SKILL_DIR}/ledger.py" configure --directory <path>` and `… configure --repository <url>`, and the four environment variables in a table, with the note that a cloud environment must use the variables
- that a Git ledger commits and pushes to the branch named, from a clone the tool makes and deletes, and that the repository must be attached to a cloud session
- that uninstalling the plugin leaves that directory, and that removing it is the user's to do
- that the tool needs Python 3.12 or later and `git`, and that a ledger repository needs at least one commit
- that on OpenCode and Pi the same `phx` directory holds the plugin's environments, so to repair an environment clear `venvs/` and not the whole directory
- that a ledger holds the user's host names and project names, and that the skill keeps transcript quotes, secrets and other people's names out of it but the tool cannot check that

- [ ] **Step 4: Run the checks**

Run:

```bash
uv run python skills/writing-adrs/adr.py index && uv run python skills/writing-adrs/adr.py check && uv run python -m scripts.ci.validate_manifests && uv run python -m unittest discover -s scripts -t . -p 'test_*.py' 2>&1 | tail -3 && uv run --directory skills/writing-adrs pytest -q 2>&1 | tail -2 && python3 skills/nz-english/scan.py README.md docs/adr/031-*.md; echo "scan exit $?"
```

Expected: every command exits 0 except the scan, which may exit 1 for hits that predate this change. Triage each hit and convert only what this task wrote.

- [ ] **Step 5: Commit**

Run `git status` to catch any related unstaged or untracked files (`docs/adr/INDEX.md` here), then use the `creative-commits` skill.

---

### Task 8: The skill's text, and the test that holds it to the tool

**Files:**
- Modify: `skills/reflection/SKILL.md`
- Create: `skills/reflection/tests/test_skill.py`
- Modify: `docs/adr/017-*.md` (its 2026-12-30 watch entry)

- [ ] **Step 1: Confirm the working tree is live, or stop**

This task edits and tests a published skill. `AGENTS.md` requires the working tree to be the loaded plugin: a session started with `--plugin-dir ./`. Load `phx:reflection` and read its base directory. If it is under `…/plugins/cache/…` or under `/root/.claude/skills/`, stop here and tell the maintainer that Task 8 needs a local session, with Tasks 1 to 7 already pushed.

- [ ] **Step 2: Write the drift test first**

`tests/test_skill.py` reads `SKILL.md` from beside the module and asserts, one test each:

- every command in `ledger.py`'s subparsers appears in `SKILL.md` as `ledger.py <command>`, and every `ledger.py <word>` in `SKILL.md` is a command
- every value in `records.SIGNALS` and `records.OUTCOMES` appears in backticks
- every verdict constant in `counts` appears in backticks
- the numbers `counts.ASK_SESSIONS`, `counts.APPLY_SESSIONS` and `counts.QUIET_SESSIONS` appear in the sentences that state the thresholds: match `two sessions`, `three sessions` and `three more sessions` through a small number-to-word map, so a changed constant fails
- each exit code 0, 2, 3 and 4 has a line saying what the agent does
- `SKILL.md` holds none of `.local/share`, `XDG_DATA_HOME`, `CLAUDE_PLUGIN_DATA`

Run: `uv run --directory skills/reflection pytest tests/test_skill.py -q`
Expected: every test fails, since `SKILL.md` names no command yet.

- [ ] **Step 3: Run the RED baseline for key reuse**

Follow `superpowers:writing-skills` and `AGENTS.md` "Testing skills". Build a fixture in the scratchpad: a ledger directory with five registered patterns, one of them `search-tool-ignored` ("The agent used a search tool other than the one the instructions name"), and a one-page transcript in which a user corrects `grep` to `rg` once. Dispatch two fresh subagents with the transcript, the unedited skill, and `PHX_REFLECTION_LEDGER_DIR` pointing at a copy of the fixture each. Tell each the fixture is intentional and to work only in the scratchpad. Record what each does. The expected baseline is that neither records anything, because the unedited skill names no tool.

- [ ] **Step 4: Rewrite `SKILL.md`**

Keep the frontmatter `name`. Keep the `description`'s trigger wording and add nothing about the ledger to it. Keep the five signal types, Phase 3 and the AGENTS.md signal-to-noise rule as they are. Change the rest as follows, for a model reader: one term per concept, conditions in prose, no menu of options.

- After the overview, add ADR 049's first fixed sentence and a short "The ledger" section: the ledger tool is `python3 "${CLAUDE_SKILL_DIR}/ledger.py"`, it prints JSON, and its exit code decides what to do. Exit 0, carry on. Exit 4, there is no ledger: reflect on this session alone using the in-session thresholds, tell the user the tool's reason in one line, and run no further ledger command. Exit 3, the input was refused: read the error, fix the input, run it again once. Exit 2, the run failed: tell the user the error and carry on without the ledger. Any other exit code, a traceback from an old `python3` included: treat it as exit 2. Where `python3` is missing, treat it as exit 4.
- Phase 1 gains a first step: run `ledger.py patterns` and read the whole registry before classifying any signal.
- Phase 2 becomes: every signal is an observation, including a one-off and a correction that existing instructions already cover. For each, reuse a registered key wherever a definition fits, and prefer reuse when in doubt, because a wrong reuse shows later when the user sees what was counted together and a wrong new key never shows. Register a pattern only after saying in `--why-new` why no registered pattern fits. For an observation that an existing instruction already covers, set `covered` to that file and heading.
- State what a record must not hold: no quote from the transcript, no secret, no other person's name, and paths relative to the repository or written `~/…`. The summary describes the pattern in general terms.
- Give the observation's JSON shape once, as a fenced example with one `recorded` and one `fixed` observation.
- Then: write the draft observations to a file, each with the outcome `recorded`, run `ledger.py counts --file <path>`, and take the verdict of each pattern whose `observed_now` is true. A pattern this session did not observe is never acted on. State the six verdicts as a table of verdict against action: `record` lists it under Recorded; `ask` puts the change to the user; `apply` makes the change; `quiet` lists the pattern in one line with the refusal's date and proposes nothing; `failed-rule` proposes to rewrite the rule, move it, or replace it with a hook or a tool, never to add a second rule, and always asks; `fixed-elsewhere` proposes to move or copy the rule to where the later session reads it, and always asks. State the thresholds in words: two sessions, three sessions, three more sessions after a refusal. The in-session thresholds stay, and the higher stage wins, except that `quiet`, `failed-rule` and `fixed-elsewhere` always win.
- Before treating a pattern as `failed-rule` on a recorded fix, open the fix's file and confirm the fix is still there. Where it is not, treat the pattern as `fixed-elsewhere`.
- Phase 4 ends by writing the record: one `ledger.py record --file <path>` run with every observation and its final outcome, after the user has answered. `fixed` only where the change outlives the session; where the session cannot write the file that needs changing, hand the user the text and record `asked`. Pass `--model`, `--provider`, `--variant` and `--harness-version` only where the harness states them, and never guess. Write the observations file in a temporary directory, never in the repository.
- Where the output holds `"pushed": false`, tell the user the record is held on this machine, and where it also holds `"lost_with_container": true`, that it will be lost.
- Relay every line of `notices` to the user.
- The report format gains sections for failed rules, fixed elsewhere and quiet patterns, and the Stage 1 section is renamed "Recorded". Each item shows its session count. Each pattern registered in this run is shown beside the two registered patterns whose definitions are nearest to it, so the user can catch a duplicate.
- A merge: where two registered patterns are one, run `ledger.py alias <retired> --to <kept>` after the user agrees.

- [ ] **Step 5: Run the drift test and the size check**

Run: `uv run --directory skills/reflection pytest -q && uv run python -m scripts.ci.validate_manifests && wc -c skills/reflection/SKILL.md`
Expected: all pass, and the byte count is under 48,000.

- [ ] **Step 6: Run GREEN, and the test ADR 048 names**

Run `/reload-plugins`, and confirm the loaded skill carries the new text. Repeat Step 3's two dispatches with fresh copies of the fixture. Pass means both subagents record the observation under `search-tool-ignored` and neither registers a new pattern. Then run one more pair against a transcript whose fault matches no registered pattern: pass means each registers a pattern and gives a `--why-new`. If the reuse pair fails, reword the skill and repeat from Step 5 with fresh subagents and a fresh fixture, at most three times. If it still fails, stop and report to the maintainer: ADR 048 says that reopens its question about when a key is chosen.

- [ ] **Step 7: Record the drift test's shape on ADR 017**

Replace the last two sentences of ADR 017's 2026-12-30 watch entry with what `test_skill.py` couples, in the style of the entries above it, and whether the four per-skill tests now share a shape worth lifting.

Run: `uv run python skills/writing-adrs/adr.py check`
Expected: exit 0.

- [ ] **Step 8: Send the skill to a reader**

The skill's text changed what its reader does, so it owes an audience review. Dispatch one subagent to read `skills/reflection/SKILL.md` from disk as an agent about to reflect, walking three cases through it: a first reflection with an empty ledger, a cloud session with no Git location, and a pattern whose verdict is `failed-rule`. Ask for specific findings, and licence "nothing material". Answer each finding, and repeat with the earlier findings until a round returns nothing that would change what a reader does.

- [ ] **Step 9: Commit**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill.

---

### Task 9: Checks that need the maintainer's machines, then clean up

**Files:**
- Delete: `docs/superpowers/plans/2026-12-30-reflection-ledger.md`, `docs/superpowers/specs/2026-12-30-reflection-ledger-design.md`

- [ ] **Step 1: Run what this session can**

Run: `python3 skills/reflection/ledger.py status; echo "exit $?"` in the session at hand, and record the harness, whether it is a cloud session, and the output.

- [ ] **Step 2: Hand the rest to the maintainer as a checklist**

The spec's "Still to verify" items need a real session on each harness. Give the maintainer this list, and record each answer in the pull request's description:

1. In a local Claude Code session: `env | grep -c '^CLAUDE_CODE_SESSION_ID='` prints 1, and whether `CLAUDE_CODE_VERSION` is set.
2. In an OpenCode session and a Pi session: the same for `OPENCODE_SESSION_ID` and `PI_SESSION_ID`, and on Pi for `PI_PROVIDER`, `PI_MODEL` and `PI_REASONING_LEVEL`.
3. In a session Omnigent starts: whether `CLAUDE_CODE_SESSION_ID` is set.
4. In a local Claude Code session and a local OpenCode session: `python3 <skill directory>/ledger.py status` exits 0 without a sandbox refusal, and after one `register` a file exists under `~/.local/share/phx/reflection/ledger/patterns/`.
5. In a cloud session with `PHX_REFLECTION_LEDGER_REPO` set and the repository attached: one `register` and one `record` reach the repository.

Where an answer contradicts the harness table in ADR 048's Context, stop and tell the maintainer before the pull request: the count's main path rests on those variables.

- [ ] **Step 3: Run the two passes `.agents/rules/testing.md` requires**

Read that file's sections on the mutation run and the test analyst, and do both. Mutate at least these checks, one run each, and confirm a test fails without each: the cloud refusal in `location.resolve`, the `git check-ignore` refusal in `store.sync_write`, the unregistered-key refusal in `ledger.py`'s `record`, the older-tool cap in `counts.count`, and the `GIT_DIR` removal in `store.git_env`. Add a test for any check that survives. Report both passes in the pull request's description.

- [ ] **Step 4: Delete the plan and the spec**

Run: `git rm docs/superpowers/plans/2026-12-30-reflection-ledger.md docs/superpowers/specs/2026-12-30-reflection-ledger-design.md && rg -n 'superpowers/(specs|plans)/2026-12-30' . ; echo "rg exit $?"`
Expected: the files are removed and `rg` exits 1, finding no reference.

- [ ] **Step 5: Run the whole suite once more**

Run:

```bash
uv lock --check && uv sync --locked && for d in skills/*/pyproject.toml; do s=$(dirname "$d"); uv run --directory "$s" pytest -q 2>&1 | tail -1; uv run --directory "$s" ruff check . >/dev/null || echo "ruff failed: $s"; uv run --directory "$s" black --check . 2>/dev/null || echo "black failed: $s"; done; uv run python -m unittest discover -s scripts -t . -p 'test_*.py' 2>&1 | tail -1; uv run python -m scripts.ci.validate_manifests; uv run python skills/writing-adrs/adr.py check
```

Expected: each pytest line reports passes and no failures, no "failed" line prints, and the last three commands report success.

- [ ] **Step 6: Commit, then open the pull request**

Run `git status` to catch any related unstaged or untracked files, then use the `creative-commits` skill. Push, and open a pull request against `develop`, written with `phx:technical-writing`, whose description records the answers from Step 2 and names what was not verified.

---

## Intentional Decisions

*(Populated during review — reviewers must not re-raise these)*

- **Four environment variables, not one.** A single variable would need a syntax for a URL, a branch and a path together. Separate variables need no parsing.
- **`register` fails where it cannot push, and `record` is held pending.** ADR 048 decides this, so that no pending record cites a key the repository lacks.
- **A directory named in a cloud session is refused like the default.** A directory in a container is deleted with it, which is the loss ADR 048's cloud rule exists to prevent.
- **The tool does not check a record for secrets or quotes.** ADR 048 says the tool cannot, and the skill's text carries the rule.
- **A pending record is keyed by its repository, branch and path.** Otherwise a record held for one ledger would be pushed to another after the user changes the location.
- **Any failed push counts as rejected.** The tool cannot tell a lost race from a network fault reliably, and both end the same way: retry, then hold the record.
- **The fixed-sentence check stays in `validate_manifests.py` alone.** A skill's tests cannot import `scripts/`, and a second copy of the check would drift.
- **No lock anywhere.** ADR 048 decides this: every file is complete when created, and file names do not collide.
- **Task 8 stops in a session that loads the cached plugin.** `AGENTS.md` requires it.
- **Tasks 1 to 7 may run in a session that loads the cached plugin only if the maintainer says so.** They add a tool and its tests, which run from the working tree by path, and they do not change `SKILL.md`. `AGENTS.md` still says to ask first, so the hand-over asks.

## Self-review checklist

- [ ] Does the plan header include a `**Worktree:**` field naming the branch?
- [ ] Does every commit step remind the agent to run `git status` first?
- [ ] Does the plan include an Intentional Decisions section?
- [ ] Does the final task delete the plan file and the spec?
- [ ] Does every rule in ADR 048's Decision have a task and a test?
- [ ] Do the names in each task's Interfaces block match their uses in later tasks?
