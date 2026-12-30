"""Tests for validate_manifests.py.

`unittest` rather than pytest, so the suite needs no dependency beyond the declared ones
(ADR 035). Run from the repo root:

    uv run python -m unittest discover -s scripts -t . -p 'test_*.py'

The subject joins every path constant to a `repo_root` its checks require (ADR 027), so
these tests pass the fixture root and never `chdir`. Nothing here can fall back to the
real repository: the checks carry no default, so omitting the root is a `TypeError`
rather than a test that passes against the wrong tree. The only test that changes
directory is the one asserting a `chdir` *cannot* redirect the anchor, and it reads the
constant rather than calling the subject.

Each test starts from a fixture that validates clean and breaks exactly one thing,
so a single reported error is meaningful. `test_pristine_fixture_is_valid` is what
makes that true.
"""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

from scripts.ci import validate_manifests as vm

HOOK_COMMAND = vm.HOOK_INVOCATION
PLUGIN_NAME = "example"
PLUGIN = {"name": PLUGIN_NAME, "description": "What it does"}
SKILL_FRONTMATTER = "---\nname: {name}\ndescription: Does a thing.\n---\n\n# Skill\n"
WORKFLOW = f"jobs:\n  python:\n    # finds {vm.DISCOVERY_GLOB} and runs black\n    steps: []\n"
README = """\
```bash
opencode plugin add github:owner/repo#main
pi install git:github.com/owner/repo@main
```
"""


class ManifestTestCase(unittest.TestCase):
    """A temp directory holding a repo skeleton that validates clean."""

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)

        self.write_plugin_manifest()
        self.write_marketplace()
        self.write_package()
        self.write(vm.OPENCODE_MODULE, "export default {};\n")
        self.write(vm.README_FILE, README)
        self.write_hooks()
        for root in vm.SKILL_ROOTS:
            self.write_skill(root / "plain")
        self.write(vm.WORKFLOW_FILE, WORKFLOW)

    def write(self, path: str | Path, content: str) -> Path:
        """Create a file in the fixture, making its parents as needed."""
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target

    def write_plugin_manifest(self, **overrides) -> None:
        """Write .claude-plugin/plugin.json, with any field overridden."""
        manifest = {"name": PLUGIN_NAME, "version": "1.2.3"} | overrides
        self.write(vm.PLUGIN_FILE, json.dumps(manifest))

    def write_package(self, **overrides) -> None:
        """Write package.json to match plugin.json, with any field overridden."""
        package = {"name": PLUGIN_NAME, "exports": f"./{vm.OPENCODE_MODULE}"} | overrides
        self.write(vm.PACKAGE_FILE, json.dumps(package))

    def write_marketplace(self, *entries) -> None:
        """Write .claude-plugin/marketplace.json, defaulting to one valid entry."""
        if not entries:
            entries = ({"name": PLUGIN_NAME, "source": dict(vm.EXPECTED_SOURCE)},)
        self.write(vm.MARKETPLACE_FILE, json.dumps({"plugins": list(entries)}))

    def write_hooks(self, command: str | None = None, type_: str | None = None) -> None:
        """Write hooks/hooks.json with one event and one hook entry, valid by default."""
        entry = {
            "type": type_ if type_ is not None else vm.HOOK_TYPE,
            "command": command if command is not None else HOOK_COMMAND,
        }
        manifest = {"hooks": {"SessionStart": [{"hooks": [entry]}]}}
        self.write(vm.HOOKS_FILE, json.dumps(manifest))

    def write_skill(
        self, path: str | Path, name: str | None = None, body: str | None = None
    ) -> None:
        """Write a SKILL.md whose declared name matches its directory by default."""
        directory = Path(path)
        content = (
            body
            if body is not None
            else SKILL_FRONTMATTER.format(name=name if name is not None else directory.name)
        )
        self.write(directory / vm.SKILL_FILENAME, content)

    def write_workspace(self, *members: str) -> None:
        """Write the root pyproject.toml as a uv workspace with these members."""
        listed = ", ".join(json.dumps(member) for member in members)
        self.write(vm.WORKSPACE_FILE, f"[tool.uv.workspace]\nmembers = [{listed}]\n")

    def errors_from(self, check: Callable, *args) -> list:
        """Run one check in isolation and return the errors it recorded."""
        errors: list = []
        check(*args, errors)
        return errors

    def run_validate(self) -> tuple[int, str, str]:
        """Run validate() over the fixture, returning its exit code with both streams."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vm.validate(self.root)
        return code, out.getvalue(), err.getvalue()


class LoadJsonTests(ManifestTestCase):
    """Unit tests for ``load_json()``."""

    def test_reports_a_missing_file(self):
        """A manifest that does not exist is named rather than crashing on open."""
        errors: list = []
        self.assertIsNone(vm.load_json(Path("nope.json"), self.root, errors))
        self.assertEqual(errors, ["nope.json is missing"])

    def test_reports_malformed_json(self):
        """A syntax error is attributed to the file that holds it."""
        errors: list = []
        self.write("bad.json", "{oops")
        self.assertIsNone(vm.load_json(Path("bad.json"), self.root, errors))
        self.assertIn("bad.json is not valid JSON", errors[0])

    def test_rejects_json_that_is_not_an_object(self):
        """Well-formed JSON of the wrong shape must not reach a caller's `.get`."""
        for payload in ("[1, 2, 3]", '"a string"', "42"):
            with self.subTest(payload=payload):
                errors: list = []
                self.write("odd.json", payload)
                self.assertIsNone(vm.load_json(Path("odd.json"), self.root, errors))
                self.assertIn("must hold a JSON object", errors[0])


class CheckPluginTests(ManifestTestCase):
    """Unit tests for ``check_plugin()``."""

    def check(self) -> list:
        """Load the fixture's plugin manifest and run the plugin check over it."""
        errors: list = []
        vm.check_plugin(vm.load_json(vm.PLUGIN_FILE, self.root, errors), errors)
        return errors

    def test_reports_a_missing_version(self):
        """The plugin manifest is the single source of the version, so it must carry one."""
        self.write(vm.PLUGIN_FILE, json.dumps({"name": PLUGIN_NAME}))
        self.assertEqual(self.check(), [f"{vm.PLUGIN_FILE} has no version"])

    def test_rejects_a_version_that_is_not_a_string(self):
        """A JSON number is a realistic hand-edit and must not reach the regex."""
        self.write(vm.PLUGIN_FILE, json.dumps({"name": PLUGIN_NAME, "version": 1.0}))
        self.assertIn("is not releasable", self.check()[0])

    def test_reports_a_missing_name(self):
        """The name an install resolves must exist, and the marketplace check relies on it."""
        self.write(vm.PLUGIN_FILE, json.dumps({"version": "1.2.3"}))
        self.assertIn(f"{vm.PLUGIN_FILE} has no name", self.check())

    def test_rejects_a_pre_release_version(self):
        """Only X.Y.Z can be published, so a suffix fails here rather than after the merge."""
        self.write_plugin_manifest(version="1.2.3-rc.1")
        error = self.check()[0]
        self.assertIn("'1.2.3-rc.1'", error)
        self.assertIn("docs/adr/045", error)


class CheckMarketplaceTests(ManifestTestCase):
    """Unit tests for ``check_marketplace()``."""

    def check(self) -> list:
        """Run the marketplace check against the fixture's two manifests."""
        errors: list = []
        vm.check_marketplace(vm.load_json(vm.PLUGIN_FILE, self.root, errors), self.root, errors)
        return errors

    def test_rejects_an_entry_carrying_a_version(self):
        """Duplicating the version in the entry breaks single-source-of-truth."""
        self.write_marketplace(
            {"name": PLUGIN_NAME, "version": "1.2.3", "source": dict(vm.EXPECTED_SOURCE)}
        )
        error = next(e for e in self.check() if "carries a version" in e)
        self.assertIn("docs/adr/001", error)

    def test_rejects_the_pre_pin_relative_source(self):
        """`./` is what the entry held before ADR 010; it must never come back."""
        self.write_marketplace({"name": PLUGIN_NAME, "source": "./"})
        error = self.check()[0]
        self.assertIn("'./'", error)
        self.assertIn("docs/adr/010", error)

    def test_accepts_source_keys_in_any_order(self):
        """The pin is compared as a mapping, so key order in the file is irrelevant."""
        source = dict(reversed(list(vm.EXPECTED_SOURCE.items())))
        self.write(
            vm.MARKETPLACE_FILE,
            json.dumps({"plugins": [{"name": PLUGIN_NAME, "source": source}]}),
        )
        self.assertEqual(self.check(), [])

    def test_rejects_an_extra_key_in_the_source(self):
        """A `sha` commit pin is refused by design: ADR 010 rejected per-release edits."""
        self.write_marketplace(
            {"name": PLUGIN_NAME, "source": dict(vm.EXPECTED_SOURCE, sha="a" * 40)}
        )
        self.assertIn("docs/adr/010", self.check()[0])

    def test_reports_every_broken_invariant_on_one_entry(self):
        """Two faults must surface together, not one per run."""
        self.write_marketplace({"name": "wrong", "version": "1.2.3", "source": "./"})
        errors = self.check()
        self.assertEqual(len(errors), 3, errors)

    def test_rejects_a_name_that_disagrees_with_the_plugin_manifest(self):
        """Installs resolve by name, so a mismatch breaks them while every other field is fine."""
        self.write_marketplace({"name": "other", "source": dict(vm.EXPECTED_SOURCE)})
        error = self.check()[0]
        self.assertIn("'other'", error)
        self.assertIn(f"'{PLUGIN_NAME}'", error)

    def test_rejects_a_second_entry_alongside_the_plugin(self):
        """Distributing another plugin from here is a decision, and this is where it surfaces."""
        self.write_marketplace(
            {"name": PLUGIN_NAME, "source": dict(vm.EXPECTED_SOURCE)},
            {"name": "other-plugin", "source": dict(vm.EXPECTED_SOURCE)},
        )
        error = self.check()[0]
        self.assertIn("lists 2 entries", error)
        self.assertIn("Remove the duplicate", error)
        self.assertIn("docs/adr/012", error)

    def test_rejects_a_catalogue_that_never_names_the_plugin(self):
        """Installs resolve by name, so some entry has to carry the plugin's own."""
        self.write_marketplace({"name": "other", "source": dict(vm.EXPECTED_SOURCE)})
        error = self.check()[0]
        self.assertIn(f"lists no entry named '{PLUGIN_NAME}'", error)

    def test_rejects_an_entry_that_is_not_an_object(self):
        """A malformed entry is named rather than crashing the run."""
        self.write_marketplace("just a string")
        self.assertIn("is not an object", self.check()[0])

    def test_rejects_a_missing_or_malformed_plugins_list(self):
        """Without a list of plugins there is no catalogue to check."""
        for payload in ({}, {"plugins": {"name": PLUGIN_NAME}}):
            with self.subTest(payload=payload):
                self.write(vm.MARKETPLACE_FILE, json.dumps(payload))
                self.assertIn("has no plugins list", self.check()[0])

    def test_rejects_an_empty_plugins_list(self):
        """An empty catalogue is well-formed and advertises nothing."""
        self.write(vm.MARKETPLACE_FILE, json.dumps({"plugins": []}))
        self.assertEqual(self.check(), [f"{vm.MARKETPLACE_FILE} lists no plugins"])


class CheckPackageTests(ManifestTestCase):
    """Unit tests for ``check_package()``."""

    def check(self, **overrides) -> list:
        """Run the check over a package.json that matches PLUGIN but for `overrides`."""
        self.write_package(**{"description": PLUGIN["description"]} | overrides)
        return self.errors_from(vm.check_package, PLUGIN, self.root)

    def test_accepts_a_package_that_matches_the_plugin(self):
        """The fixture the other tests break is itself accepted."""
        self.assertEqual(self.check(), [])

    def test_reports_each_field_that_drifted(self):
        """The name and the description are each held to plugin.json's."""
        for field in ("name", "description"):
            with self.subTest(field=field):
                (error,) = self.check(**{field: "other"})
                self.assertIn(f"has {field} 'other'", error)

    def test_reports_a_version(self):
        """A version here would be a second one to keep in step with plugin.json's."""
        (error,) = self.check(version="1.2.3")
        self.assertIn("carries a version", error)

    def test_reports_each_field_that_would_reach_a_users_machine(self):
        """Whatever these hold would be installed or run on every user's machine."""
        for field in vm.UNWANTED_PACKAGE_FIELDS:
            with self.subTest(field=field):
                (error,) = self.check(**{field: {"prepare": "1.0.0"}})
                self.assertIn(f"has {field},", error)

    def test_reports_an_export_that_is_not_the_module(self):
        """OpenCode loads what `exports` names, so another path loads no plugin."""
        (error,) = self.check(exports="./index.js")
        self.assertIn("exports './index.js'", error)

    def test_reports_a_missing_module(self):
        """A renamed or deleted module leaves OpenCode nothing to load."""
        (self.root / vm.OPENCODE_MODULE).unlink()
        (error,) = self.check()
        self.assertIn(f"{vm.OPENCODE_MODULE} is missing", error)


class CheckInstallCommandsTests(ManifestTestCase):
    """Unit tests for ``check_install_commands()``."""

    def check(self, readme: str) -> list:
        """Run the check over a README with this text."""
        self.write(vm.README_FILE, readme)
        return self.errors_from(vm.check_install_commands, self.root)

    def test_accepts_commands_that_name_main(self):
        """Each harness spells the ref its own way."""
        self.assertEqual(self.check(README), [])

    def test_reports_each_command_that_names_another_ref_or_none(self):
        """Every command is checked, against the spelling its own harness uses."""
        bad = (
            "opencode plugin add github:a/b",
            "opencode plugin add github:a/b@main",
            "pi install git:github.com/a/b@develop",
        )
        errors = self.check(README + "\n".join(bad) + "\n")
        self.assertEqual(len(errors), len(bad))
        for command, error in zip(bad, errors, strict=True):
            self.assertIn(f"`{command}`", error)

    def test_reports_each_harness_with_no_command(self):
        """A reworded README must not leave the check with nothing to look at."""
        errors = self.check("Install it.\n")
        self.assertEqual(len(errors), len(vm.INSTALL_REFS))
        for command, error in zip(vm.INSTALL_REFS, errors, strict=True):
            self.assertIn(f"has no `{command}` command", error)

    def test_reports_a_missing_readme(self):
        """A missing file is reported instead of ending the run in a traceback."""
        (self.root / vm.README_FILE).unlink()
        (error,) = self.errors_from(vm.check_install_commands, self.root)
        self.assertIn("is missing", error)


class CheckHooksTests(ManifestTestCase):
    """Unit tests for ``check_hooks()``."""

    def check(self) -> list:
        """Run the hooks check over the fixture's hooks manifest."""
        return self.errors_from(vm.check_hooks, self.root)

    def test_accepts_the_fixture(self):
        """The default fixture must validate clean, or every other case here is meaningless."""
        self.assertEqual(self.check(), [])

    def test_accepts_the_shipped_hooks_manifest(self):
        """The real hooks.json ends every command with the invocation the fixture uses."""
        self.assertEqual(self.errors_from(vm.check_hooks, vm.REPO_ROOT), [])

    def test_rejects_a_command_that_does_not_name_the_hook_script(self):
        """A command that stopped naming the script breaks the hook silently for consumers."""
        self.write_hooks(command="echo hi")
        error = self.check()[0]
        self.assertIn("'echo hi'", error)
        self.assertIn(vm.HOOK_SCRIPT, error)

    def test_rejects_a_command_with_text_appended_after_the_invocation(self):
        """A command must end with the invocation, or trailing shell text runs unnoticed."""
        self.write_hooks(command=f"{HOOK_COMMAND}; rm -rf ~")
        error = self.check()[0]
        self.assertIn(vm.HOOK_INVOCATION, error)

    def test_rejects_a_type_that_is_not_command(self):
        """Every entry must run as a shell command, not any other hook type."""
        self.write_hooks(type_="prompt")
        error = self.check()[0]
        self.assertIn("'prompt'", error)
        self.assertIn(vm.HOOK_TYPE, error)

    def test_reports_both_faults_on_one_entry(self):
        """A malformed type and a malformed command must both surface, not just the first."""
        self.write_hooks(command="echo hi", type_="prompt")
        self.assertEqual(len(self.check()), 2, self.check())

    def test_rejects_a_missing_hooks_object(self):
        """Without the top-level `hooks` object there is nothing to walk."""
        self.write(vm.HOOKS_FILE, json.dumps({}))
        self.assertIn(f"{vm.HOOKS_FILE} has no hooks object", self.check())

    def test_rejects_an_event_that_is_not_a_list(self):
        """A hand-edit that turns an event's blocks into a single object must not crash the run."""
        self.write(vm.HOOKS_FILE, json.dumps({"hooks": {"Stop": {"hooks": []}}}))
        self.assertIn(f"{vm.HOOKS_FILE} Stop is not a list of hook blocks", self.check())

    def test_rejects_a_block_that_is_not_an_object(self):
        """A block that is not an object has no `hooks` list to look for."""
        self.write(vm.HOOKS_FILE, json.dumps({"hooks": {"Stop": ["nope"]}}))
        self.assertIn(f"{vm.HOOKS_FILE} Stop block 'nope' is not an object", self.check())

    def test_rejects_a_block_without_a_hooks_list(self):
        """A block missing its own `hooks` list declares no command to run."""
        self.write(vm.HOOKS_FILE, json.dumps({"hooks": {"Stop": [{"matcher": "*"}]}}))
        self.assertIn(f"{vm.HOOKS_FILE} Stop block has no hooks list", self.check())

    def test_rejects_an_entry_that_is_not_an_object(self):
        """A malformed entry is named rather than crashing the run on a missing `.get`."""
        self.write(vm.HOOKS_FILE, json.dumps({"hooks": {"Stop": [{"hooks": ["nope"]}]}}))
        self.assertIn("is not an object", self.check()[0])


class CheckSkillTextTests(ManifestTestCase):
    """Unit tests for ``check_skill_text()``."""

    SKILL = vm.PUBLISHED_SKILL_ROOT / "neutral"

    def check(self, body: str) -> list:
        """Run the text check over one published skill whose text ends with `body`."""
        self.write_skill(self.SKILL, body=SKILL_FRONTMATTER.format(name="neutral") + body)
        return self.errors_from(vm.check_skill_text, self.root)

    def test_accepts_text_that_uses_neither_spelling(self):
        """A skill naming no variable and no other skill needs neither sentence."""
        self.assertEqual(self.check("Run `ls`.\n"), [])

    def test_accepts_the_skill_directory_beside_its_sentence(self):
        """The variable may appear once the sentence says what it stands for."""
        body = f"{vm.SKILL_DIR_SENTENCE}\n\nRun `python3 ${{CLAUDE_SKILL_DIR}}/tool.py`.\n"
        self.assertEqual(self.check(body), [])

    def test_accepts_a_sentence_wrapped_across_lines(self):
        """A skill wraps the sentence to its own line length without failing the match."""
        wrapped = vm.SKILL_DIR_SENTENCE.replace(" and not ", " and\nnot ")
        self.assertNotEqual(wrapped, vm.SKILL_DIR_SENTENCE)
        self.assertEqual(self.check(f"{wrapped}\n\n`${{CLAUDE_SKILL_DIR}}/tool.py`\n"), [])

    def test_reports_the_skill_directory_without_its_sentence(self):
        """Without the sentence an agent on another harness runs a path under `/`."""
        (error,) = self.check("Run `python3 ${CLAUDE_SKILL_DIR}/tool.py`.\n")
        self.assertIn("uses ${CLAUDE_SKILL_DIR} without the sentence", error)

    def test_reports_a_reworded_sentence(self):
        """The sentence is fixed word for word, so a paraphrase does not count."""
        reworded = vm.SKILL_DIR_SENTENCE.replace("has not filled it in", "left it alone")
        (error,) = self.check(f"{reworded}\n\n`${{CLAUDE_SKILL_DIR}}/tool.py`\n")
        self.assertIn("without the sentence", error)

    def test_reports_any_other_claude_variable(self):
        """Only the skill's directory has a fallback; any other variable means nothing elsewhere."""
        for spelling in ("${CLAUDE_PLUGIN_DATA}", "$CLAUDE_PLUGIN_ROOT"):
            with self.subTest(spelling=spelling):
                (error,) = self.check(f"Run `tool {spelling}`.\n")
                self.assertIn("which only Claude Code substitutes", error)

    def test_accepts_a_prefixed_skill_beside_its_sentence(self):
        """Another skill may be named once the sentence says how the name reads elsewhere."""
        body = f"{vm.SKILL_NAME_SENTENCE}\n\nThen use `phx:nz-english`.\n"
        self.assertEqual(self.check(body), [])

    def test_reports_a_prefixed_skill_without_its_sentence(self):
        """Each plugin whose skills are named here is caught, sentence missing."""
        for plugin in vm.SKILL_PLUGINS:
            with self.subTest(plugin=plugin):
                (error,) = self.check(f"Then use `{plugin}:some-skill`.\n")
                self.assertIn("names a plugin's skill without the sentence", error)

    def test_ignores_a_colon_pair_that_names_no_plugin(self):
        """`path:line` and its like are prose, not a skill's name."""
        self.assertEqual(self.check("Report each hit as `path:line`.\n"), [])

    def test_ignores_project_local_skills(self):
        """A skill that ships nowhere is read only in Claude Code, and is left alone."""
        local = vm.SKILL_ROOTS[1] / "local"
        self.write_skill(
            local, body=SKILL_FRONTMATTER.format(name="local") + "${CLAUDE_PLUGIN_DATA}\n"
        )
        self.assertEqual(self.errors_from(vm.check_skill_text, self.root), [])


class CheckSkillSizeTests(ManifestTestCase):
    """Unit tests for ``check_skill_size()``."""

    def write_sized(self, path: Path, size: int, filler: str = "x") -> None:
        """Write a valid SKILL.md of exactly `size` bytes, padded with `filler`."""
        head = SKILL_FRONTMATTER.format(name=path.name)
        room = size - len(head.encode())
        count, rest = divmod(room, len(filler.encode()))
        self.write_skill(path, body=head + filler * count + "x" * rest)
        self.assertEqual((self.root / path / vm.SKILL_FILENAME).stat().st_size, size)

    def check(self) -> list:
        """Run the size check over the fixture."""
        return self.errors_from(vm.check_skill_size, self.root)

    def test_accepts_a_skill_at_the_limit(self):
        """The limit itself is allowed."""
        self.write_sized(vm.PUBLISHED_SKILL_ROOT / "full", vm.MAX_SKILL_BYTES)
        self.assertEqual(self.check(), [])

    def test_reports_each_skill_over_the_limit(self):
        """One byte over fails, and every skill that is over is named with its size."""
        for name in ("first", "second"):
            self.write_sized(vm.PUBLISHED_SKILL_ROOT / name, vm.MAX_SKILL_BYTES + 1)
        errors = self.check()
        self.assertEqual(len(errors), 2)
        for name, error in zip(("first", "second"), errors, strict=True):
            path = vm.PUBLISHED_SKILL_ROOT / name / vm.SKILL_FILENAME
            self.assertIn(f"{path} is {vm.MAX_SKILL_BYTES + 1} bytes", error)

    def test_counts_bytes_rather_than_characters(self):
        """Harnesses cap bytes, so text under the limit in characters can still be over."""
        path = vm.PUBLISHED_SKILL_ROOT / "accented"
        self.write_sized(path, vm.MAX_SKILL_BYTES + 1, filler="ā")
        text = (self.root / path / vm.SKILL_FILENAME).read_text(encoding="utf-8")
        self.assertLess(len(text), vm.MAX_SKILL_BYTES)
        self.assertEqual(len(self.check()), 1)

    def test_ignores_project_local_skills(self):
        """A skill that ships nowhere reaches only maintainers, and is left alone."""
        self.write_sized(vm.SKILL_ROOTS[1] / "local", vm.MAX_SKILL_BYTES + 1)
        self.assertEqual(self.check(), [])


class CheckSkillsTests(ManifestTestCase):
    """Unit tests for ``check_skills()``."""

    def check(self) -> list:
        """Run the skill check over the fixture's skill roots."""
        return self.errors_from(vm.check_skills, self.root)

    def test_reports_a_directory_with_no_skill_file(self):
        """Every directory under a skill root is a skill and must declare itself."""
        empty = vm.SKILL_ROOTS[0] / "empty"
        (self.root / empty).mkdir()
        self.assertIn(f"{empty / vm.SKILL_FILENAME} is missing", self.check())

    def test_reports_a_skill_file_with_no_frontmatter(self):
        """Frontmatter is where the name and description live; without it there is nothing to check."""
        bare = vm.SKILL_ROOTS[0] / "bare"
        self.write_skill(bare, body="# Just a heading\n")
        self.assertIn(f"{bare / vm.SKILL_FILENAME} has no frontmatter block", self.check())

    def test_rejects_a_name_that_does_not_match_the_directory(self):
        """The invocation name comes from the directory, so a mismatch renames the skill silently."""
        self.write_skill("skills/actual", name="declared")
        error = next(e for e in self.check() if "does not match" in e)
        self.assertIn("'declared'", error)

    def test_reports_a_missing_name(self):
        """The name is what the skill is invoked as, so frontmatter has to declare it."""
        self.write_skill("skills/thin", body="---\ndescription: A thing.\n---\n\n# Skill\n")
        self.assertIn(f"skills/thin/{vm.SKILL_FILENAME} has no name", self.check())

    def test_reports_an_empty_description(self):
        """A key present with nothing after it is as absent as a missing key."""
        self.write_skill("skills/thin", body="---\nname: thin\ndescription:\n---\n\n# Skill\n")
        self.assertIn(f"skills/thin/{vm.SKILL_FILENAME} has no description", self.check())

    def test_surfaces_parser_problems_against_the_file(self):
        """A frontmatter problem must name the file it came from, not float free."""
        self.write_skill(
            "skills/wrapped",
            body="---\nname: wrapped\ndescription: A long one\n  and its remainder\n---\n\n# Skill\n",
        )
        self.assertIn(
            "skills/wrapped/SKILL.md continued onto another line; wrap it onto one: "
            "'and its remainder'",
            self.check(),
        )

    def test_reports_a_missing_skill_root(self):
        """A vanished root is an error, not zero skills to check."""
        root = vm.SKILL_ROOTS[-1]
        shutil.rmtree(self.root / root)
        self.assertIn(f"{root} is missing", self.check())

    def test_checks_both_skill_roots(self):
        """A broken project-local skill must fail as loudly as a published one."""
        local = vm.SKILL_ROOTS[-1] / "local"
        self.write_skill(local, name="wrong")
        self.assertTrue(any(str(local) in error for error in self.check()), self.check())


class DeclaredToolsTests(ManifestTestCase):
    """Unit tests for ``declared_tools()``."""

    def tools(self, toml: str | None) -> tuple[list, list]:
        """Write a skill's pyproject (or none) and return its tools and errors."""
        skill = self.root / "skills" / "tooled"
        skill.mkdir(parents=True, exist_ok=True)
        if toml is not None:
            (skill / vm.PYPROJECT_FILENAME).write_text(toml, encoding="utf-8")
        errors: list = []
        return vm.declared_tools(Path("skills/tooled"), self.root, errors), errors

    def test_returns_nothing_without_a_pyproject(self):
        """Most skills ship no tooling, and that is not an error."""
        self.assertEqual(self.tools(None), ([], []))

    def test_returns_nothing_without_an_autohooks_table(self):
        """A pyproject that declares no hooks declares no tools."""
        self.assertEqual(self.tools('[project]\nname = "x"\n'), ([], []))

    def test_reports_invalid_toml(self):
        """A pyproject that cannot be read is an error, not an empty declaration."""
        tools, errors = self.tools("[tool.autohooks\n")
        self.assertEqual(tools, [])
        self.assertIn("is not valid TOML", errors[0])

    def test_trims_each_plugin_path_to_its_tool(self):
        """`autohooks.plugins.black` runs `black`; a bare name is already the tool."""
        tools, errors = self.tools(
            '[tool.autohooks]\npre-commit = ["autohooks.plugins.black", "ruff"]\n'
        )
        self.assertEqual((tools, errors), (["black", "ruff"], []))

    def test_reports_a_wrongly_typed_autohooks_table(self):
        """A declaration nobody can read must error, not return no tools at all."""
        for label, toml in {
            "autohooks a list": '[tool]\nautohooks = ["autohooks.plugins.mypy"]\n',
            "tool a string": 'tool = "x"\n',
        }.items():
            with self.subTest(shape=label):
                tools, errors = self.tools(toml)
                self.assertEqual(tools, [])
                self.assertTrue(errors, "a malformed table must not pass silently")

    def test_rejects_declarations_that_are_not_a_list_of_names(self):
        """Every malformed shape otherwise fails open, verifying nothing downstream."""
        shapes = {
            "bare string": '[tool.autohooks]\npre-commit = "autohooks.plugins.black"\n',
            "list of numbers": "[tool.autohooks]\npre-commit = [1, 2]\n",
            "table": "[tool.autohooks.pre-commit]\nblack = true\n",
            "trailing dot": '[tool.autohooks]\npre-commit = ["black."]\n',
        }
        for label, toml in shapes.items():
            with self.subTest(shape=label):
                tools, errors = self.tools(toml)
                self.assertEqual(tools, [])
                self.assertIn("must be a list of plugin names", errors[0])


class CheckSkillToolingTests(ManifestTestCase):
    """Unit tests for ``check_skill_tooling()``."""

    def check(self) -> list:
        """Run the tooling-mirror check over the fixture."""
        return self.errors_from(vm.check_skill_tooling, self.root)

    def test_ignores_skills_that_ship_no_tooling(self):
        """The fixture's plain skills must not trip a check about tooling they lack."""
        self.assertEqual(self.check(), [])

    def write_tooled_skill(self, path: str, pyproject: str = "[project]\nname = 'x'\n") -> None:
        """Write a skill that ships a pyproject.toml."""
        self.write_skill(path)
        self.write(f"{path}/{vm.PYPROJECT_FILENAME}", pyproject)

    def test_accepts_a_workspace_member_the_workflow_finds(self):
        """The workflow names no skill, so a member it finds by the glob is gated."""
        self.write_tooled_skill("skills/found")
        self.write_workspace("scripts", "skills/found")
        self.assertEqual(self.check(), [])

    def test_reports_a_tooled_skill_missing_from_the_workspace(self):
        """The job finds it but cannot resolve it: the one list still kept by hand."""
        self.write_tooled_skill("skills/unlisted")
        self.write_workspace("scripts")
        errors = self.check()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn("skills/unlisted", errors[0])
        self.assertIn(f"not a member of the uv workspace in {vm.WORKSPACE_FILE}", errors[0])

    def test_reports_a_tooled_skill_where_the_workflow_dropped_the_glob(self):
        """A skill CI does not gate is the drift ADR 006 exists to catch."""
        self.write_tooled_skill("skills/ungated")
        self.write_workspace("skills/ungated")
        self.write(vm.WORKFLOW_FILE, "jobs:\n  python:\n    steps: []\n")
        errors = self.check()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(f"no longer finds skills by {vm.DISCOVERY_GLOB}", errors[0])

    def test_reports_an_unreadable_workspace_once(self):
        """Two skills and no workspace file is one fault, not one for each skill."""
        self.write_tooled_skill("skills/one")
        self.write_tooled_skill("skills/two")
        self.assertEqual(self.check(), [f"{vm.WORKSPACE_FILE} is missing"])

    def test_reports_workspace_members_of_the_wrong_shape(self):
        """A members value nobody can read must error, not pass every skill."""
        self.write_tooled_skill("skills/one")
        shapes = {
            "a string": '[tool.uv.workspace]\nmembers = "skills/one"\n',
            "absent": "[tool.uv]\n",
            "a list holding a number": '[tool.uv.workspace]\nmembers = ["skills/one", 1]\n',
        }
        for label, toml in shapes.items():
            with self.subTest(shape=label):
                self.write(vm.WORKSPACE_FILE, toml)
                errors = self.check()
                self.assertEqual(len(errors), 1, errors)
                self.assertIn("members must be a list of paths", errors[0])

    def test_reports_a_workspace_file_that_is_not_toml(self):
        """A file nobody can parse is reported as that, not as a missing member."""
        self.write_tooled_skill("skills/one")
        self.write(vm.WORKSPACE_FILE, "[tool.uv\n")
        errors = self.check()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(f"{vm.WORKSPACE_FILE} is not valid TOML", errors[0])

    def test_a_project_local_skill_must_still_be_named(self):
        """The glob covers skills/ only, so nothing finds a tooled skill elsewhere."""
        local = vm.SKILL_ROOTS[1] / "local"
        self.write_tooled_skill(local.as_posix())
        error = next(e for e in self.check() if local.as_posix() in e)
        self.assertIn(f"nothing in {vm.WORKFLOW_FILE} references it", error)

    def test_a_found_skill_that_also_ships_a_package_json_must_be_named(self):
        """The glob runs the Python tooling only, so the Node half needs a job of its own."""
        self.write_tooled_skill("skills/both")
        self.write(f"skills/both/{vm.TOOLING_MARKERS[0]}", "{}")
        self.write_workspace("skills/both")
        errors = self.check()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(f"nothing in {vm.WORKFLOW_FILE} references it", errors[0])

    def test_counts_a_package_json_as_tooling(self):
        """Both markers mean the skill ships something a job has to run."""
        self.write_skill("skills/noded")
        self.write(f"skills/noded/{vm.TOOLING_MARKERS[0]}", "{}")
        error = next(e for e in self.check() if "skills/noded" in e)
        self.assertIn(f"nothing in {vm.WORKFLOW_FILE} references it", error)

    def test_reports_a_declared_tool_the_workflow_never_runs(self):
        """The second half of the mirror: a gated skill whose declaration outgrew its job."""
        self.write_tooled_skill(
            "skills/example-tooling",
            '[tool.autohooks]\npre-commit = ["autohooks.plugins.mypy"]\n',
        )
        self.write_workspace("skills/example-tooling")
        errors = self.check()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(f"declares mypy but {vm.WORKFLOW_FILE} never runs it", errors[0])

    def test_a_tool_named_only_in_a_comment_satisfies_the_check(self):
        """ADR 006 accepted this blindness knowingly; pinning it makes any change deliberate."""
        self.write_tooled_skill(
            "skills/example-tooling",
            '[tool.autohooks]\npre-commit = ["autohooks.plugins.black"]\n',
        )
        self.write_workspace("skills/example-tooling")
        self.assertEqual(self.check(), [])

    def test_reports_a_missing_workflow(self):
        """Without the workflow there is nothing to mirror against."""
        (self.root / vm.WORKFLOW_FILE).unlink()
        self.assertEqual(self.check(), [f"{vm.WORKFLOW_FILE} is missing"])


class ValidateTests(ManifestTestCase):
    """Integration tests: every check runs, and one run reports all of them."""

    def test_pristine_fixture_is_valid(self):
        """The fixture every other test mutates must itself pass, or nothing else means anything."""
        code, out, err = self.run_validate()
        self.assertEqual((code, err), (0, ""))
        self.assertIn("Manifests and skill frontmatter are valid", out)

    def test_reports_a_single_failure_and_exits_non_zero(self):
        """One broken invariant fails the run, with the error and the trailer on stderr."""
        self.write_plugin_manifest(version="nope")
        code, _, err = self.run_validate()
        self.assertEqual(code, 1)
        self.assertIn("is not releasable", err)
        self.assertIn("Fix the errors above before committing.", err)

    def test_reports_failures_from_every_check_in_one_run(self):
        """No check short-circuits the rest, so one run lists everything to fix."""
        self.write_plugin_manifest(version="nope")
        self.write_marketplace({"name": PLUGIN_NAME, "source": "./"})
        self.write_skill("skills/mismatched", name="other")
        self.write_package(version="1.2.3")
        self.write(vm.README_FILE, "")
        code, _, err = self.run_validate()
        self.assertEqual(code, 1)
        self.assertIn("is not releasable", err)
        self.assertIn("docs/adr/010", err)
        self.assertIn("does not match", err)
        self.assertIn("carries a version", err)
        self.assertIn("has no `pi install` command", err)

    def test_reports_a_directory_with_no_skill_file_without_crashing(self):
        """A directory left behind by another branch is reported, and stops no other check."""
        leftover = vm.PUBLISHED_SKILL_ROOT / "leftover"
        (self.root / leftover).mkdir()
        code, _, err = self.run_validate()
        self.assertEqual(code, 1)
        self.assertIn(f"{leftover / vm.SKILL_FILENAME} is missing", err)

    def test_fails_on_a_published_skill_over_the_size_limit(self):
        """The size check runs as part of the whole, and fails it."""
        path = vm.PUBLISHED_SKILL_ROOT / "long"
        body = SKILL_FRONTMATTER.format(name=path.name) + "x" * vm.MAX_SKILL_BYTES
        self.write_skill(path, body=body)
        code, _, err = self.run_validate()
        self.assertEqual(code, 1)
        self.assertIn(f"over the {vm.MAX_SKILL_BYTES} a published skill may hold", err)


class RepoRootTests(unittest.TestCase):
    """Unit tests for ``REPO_ROOT``: the one path the module resolves for itself."""

    def test_chdir_cannot_redirect_the_anchor(self):
        """The anchor names the tree the module ships in, wherever the caller stands."""
        with tempfile.TemporaryDirectory() as directory, contextlib.chdir(directory):
            self.assertTrue(vm.REPO_ROOT.is_absolute())
            self.assertFalse(vm.REPO_ROOT.is_relative_to(directory))

    def test_root_is_this_repository(self):
        """The anchor has to reach the real repo, not merely some absolute directory."""
        self.assertTrue(Path(__file__).resolve().is_relative_to(vm.REPO_ROOT))
        self.assertTrue((vm.REPO_ROOT / vm.PLUGIN_FILE).is_file())


if __name__ == "__main__":
    unittest.main()
