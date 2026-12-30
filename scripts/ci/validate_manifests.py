"""Validate the plugin manifests and skill frontmatter.

Run manually from the repo root: uv run python -m scripts.ci.validate_manifests
Run automatically by .github/workflows/pr.yml on every pull request.

Imports only what `scripts/pyproject.toml` declares (ADR 035), PyYAML among it, via
the frontmatter parser. That parser is imported from scripts.frontmatter rather than
adapted, so this and the ADR index cannot disagree on the same input (ADR 035).
"""

import json
import re
import sys
import tomllib
from pathlib import Path

from scripts.ci.versions import RE_VERSION
from scripts.frontmatter import parse_frontmatter

# Every path constant below stays repo-relative and is joined to a `repo_root` at the
# call that touches the filesystem, so error messages name a repo-relative path rather
# than a temp directory or a CI container path. `REPO_ROOT` is read only on the
# `__main__` line (ADR 027): no default path resolves against the caller's tree, and a
# test that omits its fixture root fails rather than reading the real repository.
REPO_ROOT = Path(__file__).resolve().parents[2]

HOOKS_FILE = Path("hooks/hooks.json")
MARKETPLACE_FILE = Path(".claude-plugin/marketplace.json")
PLUGIN_FILE = Path(".claude-plugin/plugin.json")

# What every plugin entry's `source` must be, pinning distribution to the release
# branch rather than to whichever branch happens to be the repo default (ADR 010).
# Compared for equality, so an extra key is rejected too — including a `sha` commit
# pin, which ADR 010 weighed and rejected because it needs editing every release.
# A pin whose only defence is that someone reads it should fail closed.
EXPECTED_SOURCE = {
    "ref": "main",
    "repo": "todofixthis/phx-claude-siat",
    "source": "github",
}
# What every hooks.json entry must run and how (ADR 022): the writing-adrs hook
# script, invoked as a shell command — the only shape the file ships today. Each
# entry's command is a shell guard plus this exact invocation, so the check below
# requires the command to *end* with it rather than merely contain it — an
# unbounded substring match would let `<invocation>; rm -rf ~` through unnoticed.
# `$p` is the synced venv's python the guard resolves; ADR 034 forbids running the
# hook from bare `python3` or through `uv run`.
HOOK_SCRIPT = "skills/writing-adrs/hook.py"
HOOK_INVOCATION = f'"$p" "${{CLAUDE_PLUGIN_ROOT}}/{HOOK_SCRIPT}"'
HOOK_TYPE = "command"
PYPROJECT_FILENAME = "pyproject.toml"

# What OpenCode reads to install the plugin (ADR 041): the package manifest, and the
# module its `exports` names. A new harness gets the same treatment.
PACKAGE_FILE = Path("package.json")
OPENCODE_MODULE = Path(".opencode/plugins/phx.js")
README_FILE = Path("README.md")

# The commands the README gives for installing from Git, with how each spells the ref. With
# none, a harness installs the repository's default branch, which is `develop` (ADR 010).
INSTALL_REFS = {"opencode plugin add": "#main", "pi install": "@main"}

# The fields of package.json that would have a user's machine install or run more.
UNWANTED_PACKAGE_FIELDS = ("dependencies", "optionalDependencies", "scripts")
SKILL_FILENAME = "SKILL.md"
SKILL_ROOTS = (Path("skills"), Path(".agents/skills"))
WORKFLOW_FILE = Path(".github/workflows/pr.yml")
WORKSPACE_FILE = Path(PYPROJECT_FILENAME)

# How the workflow's `python` job finds the skills it checks. A skill this glob matches
# needs no mention of its own in the workflow.
DISCOVERY_ROOT = SKILL_ROOTS[0]
DISCOVERY_GLOB = f"{DISCOVERY_ROOT.as_posix()}/*/{PYPROJECT_FILENAME}"

# What a published skill's text must carry so it reads the same on a harness that
# substitutes nothing (ADR 044). The sentences are fixed word for word, and compared with
# whitespace collapsed, so a skill may wrap them to its own line length.
PUBLISHED_SKILL_ROOT = Path("skills")
SKILL_DIR_VARIABLE = "CLAUDE_SKILL_DIR"
SKILL_DIR_SENTENCE = (
    "This skill's directory is `${CLAUDE_SKILL_DIR}`. If that shows a variable's name and "
    "not a path, your harness has not filled it in: wherever the name appears below, use "
    "the directory your harness reported for this skill, the one holding this `SKILL.md`."
)
SKILL_NAME_SENTENCE = (
    "A skill named `plugin:skill` here is loaded by that name where skills carry a plugin "
    "prefix, and by the part after the colon where they do not."
)
# The plugins whose skills a skill here may name. A bare `word:word` is too common in
# prose to treat as a skill's name (`path:line`), so the prefixes are listed.
SKILL_PLUGINS = ("phx", "superpowers")
RE_CLAUDE_VARIABLE = re.compile(r"\$\{?(CLAUDE_[A-Z_]+)")
RE_PREFIXED_SKILL = re.compile(rf"\b(?:{'|'.join(SKILL_PLUGINS)}):[a-z][a-z0-9-]*")
RE_WHITESPACE = re.compile(r"\s+")

# The most a published SKILL.md may hold (ADR 046). OpenCode and Pi show 51,200 bytes of
# a longer one, and OpenCode counts the header, directory and file list it adds around the skill.
MAX_SKILL_BYTES = 48_000

# Files whose presence means a skill ships tooling something has to run.
TOOLING_MARKERS = ("package.json", PYPROJECT_FILENAME)

RE_FRONTMATTER = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)


def load_json(path: Path, repo_root: Path, errors: list) -> dict | None:
    """Read and parse a JSON manifest, recording an error if it is unusable.

    `path` is repo-relative and names the file in every message; `repo_root` locates it.

    Well-formed JSON of the wrong shape is rejected here rather than left to the
    caller: a manifest holding a list or a string parses cleanly, and every caller
    then reaches for `.get`, so without this the run ends in a traceback instead of
    a message naming the file.
    """
    target = repo_root / path
    if not target.exists():
        errors.append(f"{path} is missing")
        return None
    try:
        content = json.loads(target.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        errors.append(f"{path} is not valid JSON: {exc}")
        return None
    if not isinstance(content, dict):
        errors.append(f"{path} must hold a JSON object, not {type(content).__name__}")
        return None
    return content


def check_plugin(plugin_manifest: dict | None, errors: list) -> None:
    """The plugin manifest must carry a name and a releasable version.

    The name is what an install resolves, and it is also what the marketplace check
    compares its entry against — unvalidated here, a missing name would silently
    disable that comparison rather than failing.
    """
    if plugin_manifest is None:
        return

    if not plugin_manifest.get("name"):
        errors.append(f"{PLUGIN_FILE} has no name")

    version = plugin_manifest.get("version")
    if version is None:
        errors.append(f"{PLUGIN_FILE} has no version")
    elif not isinstance(version, str) or not RE_VERSION.match(version):
        errors.append(
            f"{PLUGIN_FILE} version {version!r} is not releasable: this project "
            "releases X.Y.Z only from main, and a pre-release's version is never committed to "
            "a branch (see docs/adr/045)"
        )


def check_marketplace(plugin_manifest: dict | None, repo_root: Path, errors: list) -> None:
    """The catalogue lists this plugin alone, versionless, pinned to the release ref.

    The version resolves plugin.json -> marketplace entry -> SHA, so duplicating it
    in the entry breaks single-source-of-truth (ADR 001). The `source` pin is what
    makes `main` the branch users install (ADR 010); dropped or repointed, the entry
    silently falls back to the repo's default branch, which is `develop`. That fails
    nowhere else — installs just start serving integration — so it is asserted here
    rather than left to review, the same reasoning ADR 006 applied to skill tooling.

    A second entry fails rather than passing as a catalogue that grew: distributing
    another plugin from here is an architectural change, and this check failing is
    what tells whoever added the entry that ADR 012 wants the decision recorded.

    Each condition is checked independently: an entry that breaks two invariants
    should report both, rather than revealing the second only once the first is fixed.
    """
    marketplace = load_json(MARKETPLACE_FILE, repo_root, errors)
    if marketplace is None:
        return

    plugins = marketplace.get("plugins")
    if not isinstance(plugins, list):
        errors.append(f"{MARKETPLACE_FILE} has no plugins list")
        return
    # An empty list is well-formed and advertises nothing, so the catalogue would
    # serve no plugin at all while every other check passed.
    if not plugins:
        errors.append(f"{MARKETPLACE_FILE} lists no plugins")
        return
    if len(plugins) > 1:
        errors.append(
            f"{MARKETPLACE_FILE} lists {len(plugins)} entries; this catalogue advertises "
            f"the one plugin {PLUGIN_FILE} declares and nothing else. Remove the "
            "duplicate, or — if the second plugin is deliberate — reopen docs/adr/001 "
            "and relax this check, which is the decision docs/adr/012 asks for"
        )

    names = []
    for entry in plugins:
        if not isinstance(entry, dict):
            errors.append(f"{MARKETPLACE_FILE} plugin entry {entry!r} is not an object")
            continue

        name = entry.get("name")
        names.append(name)
        if "version" in entry:
            errors.append(
                f"{MARKETPLACE_FILE} plugin entry {name} carries a version; "
                f"the version belongs only in {PLUGIN_FILE} (see docs/adr/001)"
            )
        if entry.get("source") != EXPECTED_SOURCE:
            errors.append(
                f"{MARKETPLACE_FILE} plugin entry {name} has source "
                f"{entry.get('source')!r}; it must be {EXPECTED_SOURCE!r} so installs "
                f"track the release branch, not the repo default (see docs/adr/010)"
            )

    plugin_name = plugin_manifest.get("name") if plugin_manifest else None
    if plugin_name and plugin_name not in names:
        errors.append(
            f"{MARKETPLACE_FILE} lists no entry named {plugin_name!r}, which is what "
            f"{PLUGIN_FILE} calls the plugin; installs resolve by name. Entries: {names!r}"
        )


def check_package(plugin_manifest: dict | None, repo_root: Path, errors: list) -> None:
    """package.json must describe the plugin plugin.json does, and nothing more (ADR 041).

    It is written by hand, so its name and description can drift from the manifest's. It
    carries no version, which lives in plugin.json alone (ADR 001), and no dependencies:
    a harness installs those on every user's machine at each install and update.
    """
    package = load_json(PACKAGE_FILE, repo_root, errors)
    if not (repo_root / OPENCODE_MODULE).is_file():
        errors.append(f"{OPENCODE_MODULE} is missing; OpenCode loads the plugin from it")
    if package is None:
        return

    for field in ("name", "description") if plugin_manifest else ():
        if package.get(field) != plugin_manifest.get(field):
            errors.append(
                f"{PACKAGE_FILE} has {field} {package.get(field)!r}, but {PLUGIN_FILE} has "
                f"{plugin_manifest.get(field)!r}; they must match (see docs/adr/041)"
            )
    if "version" in package:
        errors.append(
            f"{PACKAGE_FILE} carries a version; the version belongs only in {PLUGIN_FILE} "
            "(see docs/adr/001)"
        )
    for field in UNWANTED_PACKAGE_FIELDS:
        if field in package:
            errors.append(
                f"{PACKAGE_FILE} has {field}, which every user's machine would install or run; "
                "put development tools in scripts/adapters/package.json (see docs/adr/041)"
            )
    expected = f"./{OPENCODE_MODULE.as_posix()}"
    if package.get("exports") != expected:
        errors.append(
            f"{PACKAGE_FILE} exports {package.get('exports')!r}; it must export {expected!r}, "
            "which is how OpenCode finds the plugin (see docs/adr/041)"
        )


def check_install_commands(repo_root: Path, errors: list) -> None:
    """Every Git install command in the README must name `main` (ADR 010, ADR 041)."""
    readme = repo_root / README_FILE
    if not readme.is_file():
        errors.append(f"{README_FILE} is missing")
        return
    text = readme.read_text(encoding="utf-8")
    for command, ref in INSTALL_REFS.items():
        sources = re.findall(rf"^\s*{re.escape(command)}\s+(\S+)", text, re.MULTILINE)
        if not sources:
            errors.append(f"{README_FILE} has no `{command}` command (see docs/adr/041)")
        for source in sources:
            if not source.endswith(ref):
                errors.append(
                    f"{README_FILE} runs `{command} {source}`, which does not end in {ref}, so "
                    "users would get the unreleased develop branch (see docs/adr/041)"
                )


def check_hooks(repo_root: Path, errors: list) -> None:
    """Every hooks.json entry must run the writing-adrs hook, and nothing else.

    ADR 022 ships this file to every consumer with no opt-in: a malformed entry —
    the wrong `type`, or a `command` that stopped naming the hook script — breaks
    the hooked event for everyone on their next plugin update, with nothing else
    in CI to catch it before the merge to main.

    Each level is checked independently, same as `check_marketplace`: a hand-edit
    that breaks the shape (an event that is not a list, a block with no `hooks`
    list) is reported and skipped rather than reaching a subscript that crashes
    the run, and an entry breaking both `type` and `command` reports both.
    """
    hooks_manifest = load_json(HOOKS_FILE, repo_root, errors)
    if hooks_manifest is None:
        return

    events = hooks_manifest.get("hooks")
    if not isinstance(events, dict):
        errors.append(f"{HOOKS_FILE} has no hooks object")
        return

    for event, blocks in events.items():
        if not isinstance(blocks, list):
            errors.append(f"{HOOKS_FILE} {event} is not a list of hook blocks")
            continue

        for block in blocks:
            if not isinstance(block, dict):
                errors.append(f"{HOOKS_FILE} {event} block {block!r} is not an object")
                continue

            entries = block.get("hooks")
            if not isinstance(entries, list):
                errors.append(f"{HOOKS_FILE} {event} block has no hooks list")
                continue

            for entry in entries:
                if not isinstance(entry, dict):
                    errors.append(f"{HOOKS_FILE} {event} hook entry {entry!r} is not an object")
                    continue

                if entry.get("type") != HOOK_TYPE:
                    errors.append(
                        f"{HOOKS_FILE} {event} hook entry has type {entry.get('type')!r}; "
                        f"every entry must be {HOOK_TYPE!r} (see docs/adr/022)"
                    )

                command = entry.get("command")
                if not isinstance(command, str) or not command.endswith(HOOK_INVOCATION):
                    errors.append(
                        f"{HOOKS_FILE} {event} hook entry command {command!r} does not "
                        f"end with {HOOK_INVOCATION!r}; every entry must end with that "
                        "exact invocation, so nothing can run after it (see docs/adr/022)"
                    )


def skill_dirs(root: Path, repo_root: Path) -> list[Path]:
    """Return the skill directories under `root`, repo-relative and sorted.

    `iterdir` on the joined root yields absolute paths, which would reach both the error
    messages and the workflow substring match downstream — where the workflow names skills
    repo-relative, so every comparison would miss. Rebuilding from the name keeps the
    repo-relative form the only one that leaves this function.
    """
    return sorted(root / d.name for d in (repo_root / root).iterdir() if d.is_dir())


def check_skills(repo_root: Path, errors: list) -> None:
    """Every skill must declare a name matching its directory, plus a description."""
    for root in SKILL_ROOTS:
        if not (repo_root / root).is_dir():
            errors.append(f"{root} is missing")
            continue

        for skill_dir in skill_dirs(root, repo_root):
            path = skill_dir / SKILL_FILENAME
            if not (repo_root / path).exists():
                errors.append(f"{path} is missing")
                continue

            match = RE_FRONTMATTER.match((repo_root / path).read_text(encoding="utf-8"))
            if not match:
                errors.append(f"{path} has no frontmatter block")
                continue

            fields, problems = parse_frontmatter(match.group(1))
            errors.extend(f"{path} {problem}" for problem in problems)
            name = fields.get("name", "")
            if not name:
                errors.append(f"{path} has no name")
            elif name != skill_dir.name:
                errors.append(f"{path} name {name!r} does not match its directory")
            if not fields.get("description"):
                errors.append(f"{path} has no description")


def check_skill_text(repo_root: Path, errors: list) -> None:
    """A published skill's text must read the same where no harness rewrites it (ADR 044).

    OpenCode and Pi substitute no variable and resolve no plugin prefix, so a skill names
    its own directory and another skill each in one spelling, beside the sentence that
    says what an agent does where the harness has done nothing. Any other `CLAUDE_`
    variable has no such sentence, and no meaning outside Claude Code.
    """
    root = PUBLISHED_SKILL_ROOT
    if not (repo_root / root).is_dir():
        return
    for skill_dir in skill_dirs(root, repo_root):
        path = skill_dir / SKILL_FILENAME
        if not (repo_root / path).exists():
            continue
        text = RE_WHITESPACE.sub(" ", (repo_root / path).read_text(encoding="utf-8"))
        variables = set(RE_CLAUDE_VARIABLE.findall(text))
        for variable in sorted(variables - {SKILL_DIR_VARIABLE}):
            errors.append(
                f"{path} names ${{{variable}}}, which only Claude Code substitutes; "
                f"only ${{{SKILL_DIR_VARIABLE}}} may appear in a skill's text"
            )
        if SKILL_DIR_VARIABLE in variables and SKILL_DIR_SENTENCE not in text:
            errors.append(
                f"{path} uses ${{{SKILL_DIR_VARIABLE}}} without the sentence saying what it "
                f"stands for where no harness fills it in: {SKILL_DIR_SENTENCE!r}"
            )
        if RE_PREFIXED_SKILL.search(text) and SKILL_NAME_SENTENCE not in text:
            errors.append(
                f"{path} names a plugin's skill without the sentence saying how the name "
                f"reads where skills carry no prefix: {SKILL_NAME_SENTENCE!r}"
            )


def check_skill_size(repo_root: Path, errors: list) -> None:
    """A published SKILL.md must fit in what every harness shows an agent (ADR 046)."""
    root = PUBLISHED_SKILL_ROOT
    if not (repo_root / root).is_dir():
        return
    for skill_dir in skill_dirs(root, repo_root):
        path = skill_dir / SKILL_FILENAME
        if not (repo_root / path).exists():
            continue
        size = (repo_root / path).stat().st_size
        if size > MAX_SKILL_BYTES:
            errors.append(
                f"{path} is {size} bytes, over the {MAX_SKILL_BYTES} a published skill may "
                "hold: OpenCode and Pi drop part of a longer one. Move a section only "
                "some tasks need into a file beside it, and say when to read that file "
                "(see docs/adr/046)"
            )


def declared_tools(skill_dir: Path, repo_root: Path, errors: list) -> list:
    """Return the tool names a skill declares in [tool.autohooks], if any.

    `autohooks.plugins.black` names the tool `black`. Skills declaring tooling any
    other way return nothing — see docs/adr/006.

    The shape is checked rather than assumed, because every malformed form fails
    open: a bare string iterates into single characters, a table iterates into its
    keys, and a trailing dot trims to the empty string — which is a substring of any
    workflow, so the mirror check downstream passes having verified nothing.
    """
    path = skill_dir / PYPROJECT_FILENAME
    if not (repo_root / path).exists():
        return []

    try:
        with (repo_root / path).open("rb") as handle:
            config = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        errors.append(f"{path} is not valid TOML: {exc}")
        return []

    # Absent means the skill declares no hooks, which is fine. Present but the wrong
    # type is a declaration nobody can read, and returning [] for it would report the
    # mirror intact having checked nothing.
    tool = config.get("tool")
    if tool is None:
        return []
    if not isinstance(tool, dict):
        errors.append(f"{path} [tool] is not a table (see docs/adr/006)")
        return []

    autohooks = tool.get("autohooks")
    if autohooks is None:
        return []
    if not isinstance(autohooks, dict):
        errors.append(f"{path} [tool.autohooks] is not a table (see docs/adr/006)")
        return []

    plugins = autohooks.get("pre-commit")
    if plugins is None:
        return []

    names = (
        [plugin.rsplit(".", 1)[-1] for plugin in plugins]
        if isinstance(plugins, list) and all(isinstance(p, str) for p in plugins)
        else None
    )
    if names is None or not all(names):
        errors.append(
            f"{path} [tool.autohooks] pre-commit must be a list of plugin names, each "
            f"ending in the tool it runs; got {plugins!r} (see docs/adr/006)"
        )
        return []
    return names


def workspace_members(repo_root: Path, errors: list) -> set[str] | None:
    """Return the uv workspace members the root pyproject.toml lists, or None if unreadable.

    None rather than an empty set, so a caller cannot take a file it could not read for a
    workspace with no members and report every skill as missing from it.
    """
    if not (repo_root / WORKSPACE_FILE).exists():
        errors.append(f"{WORKSPACE_FILE} is missing")
        return None

    try:
        with (repo_root / WORKSPACE_FILE).open("rb") as handle:
            config = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        errors.append(f"{WORKSPACE_FILE} is not valid TOML: {exc}")
        return None

    try:
        members = config["tool"]["uv"]["workspace"]["members"]
    except (KeyError, TypeError):
        members = None
    if not isinstance(members, list) or not all(isinstance(m, str) for m in members):
        errors.append(
            f"{WORKSPACE_FILE} [tool.uv.workspace] members must be a list of paths "
            "(see docs/adr/031)"
        )
        return None
    return set(members)


def check_skill_tooling(repo_root: Path, errors: list) -> None:
    """A skill's declared tooling must be gated by the PR workflow — see docs/adr/006.

    Two halves: a skill nothing gates at all, and a gated skill whose declaration grew a
    tool its job never runs. The second is a substring match over the whole workflow, so
    a tool named only in a comment satisfies it.

    The workflow finds a skill under `skills/` by its pyproject.toml, so for those the
    first half checks that the workflow still holds that glob and that the skill is a
    uv workspace member, without which the job cannot resolve it. Any other tooled
    skill must be named in the workflow, since nothing finds it.
    """
    if not (repo_root / WORKFLOW_FILE).exists():
        errors.append(f"{WORKFLOW_FILE} is missing")
        return

    workflow = (repo_root / WORKFLOW_FILE).read_text(encoding="utf-8")
    # Read once, and only when a skill needs it, so a repo with no such skill needs no
    # workspace file.
    members: set[str] | None = None
    members_read = False
    for root in SKILL_ROOTS:
        if not (repo_root / root).is_dir():
            continue

        for skill_dir in skill_dirs(root, repo_root):
            markers = [m for m in TOOLING_MARKERS if (repo_root / skill_dir / m).exists()]
            if not markers:
                continue

            # The glob finds a skill by its pyproject.toml only, so one that also ships
            # another marker is still named, or nothing runs that marker's tooling.
            found = root == DISCOVERY_ROOT and PYPROJECT_FILENAME in markers
            named = skill_dir.as_posix() in workflow
            if found:
                if DISCOVERY_GLOB not in workflow:
                    errors.append(
                        f"{skill_dir} ships tooling ({', '.join(markers)}) but "
                        f"{WORKFLOW_FILE} no longer finds skills by {DISCOVERY_GLOB}; "
                        "restore that loop (see docs/adr/006)"
                    )
                    continue
                if not members_read:
                    members = workspace_members(repo_root, errors)
                    members_read = True
                if members is not None and skill_dir.as_posix() not in members:
                    errors.append(
                        f"{skill_dir} ships a {PYPROJECT_FILENAME} but is not a member of "
                        f"the uv workspace in {WORKSPACE_FILE}; add it to "
                        "[tool.uv.workspace] members (see docs/adr/031)"
                    )
                    continue
            if not named and (not found or markers != [PYPROJECT_FILENAME]):
                errors.append(
                    f"{skill_dir} ships tooling ({', '.join(markers)}) but nothing in "
                    f"{WORKFLOW_FILE} references it; add a check for it (see docs/adr/006)"
                )
                continue

            for tool in declared_tools(skill_dir, repo_root, errors):
                if tool not in workflow:
                    errors.append(
                        f"{skill_dir} declares {tool} but {WORKFLOW_FILE} never runs it; "
                        f"the workflow mirrors the declaration (see docs/adr/006)"
                    )


def validate(repo_root: Path) -> int:
    """Validate every manifest invariant. Return 0 on success, 1 on error."""
    errors: list = []
    # Loaded once and shared, so a missing manifest is reported once and the
    # marketplace check can compare names against it.
    plugin = load_json(PLUGIN_FILE, repo_root, errors)
    check_plugin(plugin, errors)
    check_marketplace(plugin, repo_root, errors)
    check_package(plugin, repo_root, errors)
    check_install_commands(repo_root, errors)
    check_hooks(repo_root, errors)
    check_skills(repo_root, errors)
    check_skill_text(repo_root, errors)
    check_skill_size(repo_root, errors)
    check_skill_tooling(repo_root, errors)

    for error in errors:
        print(f"Error: {error}", file=sys.stderr)
    if errors:
        print("Fix the errors above before committing.", file=sys.stderr)
        return 1

    print("Manifests and skill frontmatter are valid")
    return 0


if __name__ == "__main__":
    sys.exit(validate(REPO_ROOT))
