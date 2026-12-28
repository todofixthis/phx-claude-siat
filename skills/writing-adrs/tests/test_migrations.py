"""Tests for the migration playbooks: every retired ADR shape names the one to follow.

The fixture corpora under `tests/fixtures/corpora/` are read in place and never written.
`adr.py` acts on the caller's tree (ADR 024), so each test passes a fixture root and none
changes directory; the one path the module anchors to itself is `MIGRATIONS_DIR`, a
directory it ships with (ADR 027), which `MigrationsDirTests` covers.
"""

import contextlib
import io
import os
import re
import shutil
import tempfile
import tomllib
import unittest
from collections import Counter
from pathlib import Path

import adr
import frontmatter
from adr import (
    MIGRATIONS_DIR,
    PLAYBOOK_3_0_0,
    PLAYBOOK_4_0_0,
    PLAYBOOK_6_0_0,
    PLAYBOOK_8_0_0,
    PLAYBOOK_9_0_0,
    PLAYBOOKS,
    RENUMBERING_SECTION,
    REVISIT_DISCHARGED_BY_FIELD,
    SCOPE_FIELD,
    TAGS_FIELD,
    inspect,
    parse_adr,
)

SKILL_DIR = Path(__file__).resolve().parents[1]
SKILL = SKILL_DIR / "SKILL.md"
PYPROJECT = SKILL_DIR / "pyproject.toml"
CORPORA = Path(__file__).resolve().parent / "fixtures" / "corpora"
CURRENT_CORPUS = "current"

# How many problems in each retired corpus name each playbook. A count, not a set: a file
# holding `tags` draws two problems naming one playbook, so a set would not notice either
# rule being deleted.
EXPECTED = {
    "before-3.0.0": {PLAYBOOK_3_0_0: 4, PLAYBOOK_4_0_0: 6},
    "before-4.0.0": {PLAYBOOK_4_0_0: 4},
    "before-5.1.0": {RENUMBERING_SECTION: 1},
    "before-6.0.0": {PLAYBOOK_6_0_0: 1, PLAYBOOK_9_0_0: 3},
    "before-8.0.0": {PLAYBOOK_8_0_0: 1},
    "before-9.0.0": {PLAYBOOK_9_0_0: 1},
}

RE_PLAYBOOK_PATH = re.compile(rf"{re.escape(str(MIGRATIONS_DIR))}/([0-9.]+\.md)")


def document(*lines: str) -> str:
    """An ADR whose frontmatter is exactly `lines`."""
    return "---\n" + "\n".join(lines) + "\n---\n\n# 001: Do the thing\n\nBody.\n"


def problems_of(*lines: str) -> list[str]:
    """The problems `parse_adr()` reports for an ADR with this frontmatter."""
    return parse_adr(document(*lines))[3]


def named(text: str) -> Counter:
    """Count each playbook, and the Renumbering section, that `text` names."""
    counts = Counter(RE_PLAYBOOK_PATH.findall(text))
    counts[RENUMBERING_SECTION] = text.count(RENUMBERING_SECTION)
    return +counts


class MigrationsDirTests(unittest.TestCase):
    """Unit tests for the `MIGRATIONS_DIR` anchor."""

    def test_a_moved_working_directory_cannot_redirect_it(self):
        """The anchor is absolute and outside a working directory the test moves to."""
        before = Path.cwd()
        with tempfile.TemporaryDirectory() as directory:
            os.chdir(directory)
            try:
                self.assertTrue(MIGRATIONS_DIR.is_absolute())
                self.assertFalse(MIGRATIONS_DIR.is_relative_to(Path(directory).resolve()))
            finally:
                os.chdir(before)

    def test_it_names_the_playbooks_the_skill_bundles(self):
        """Every playbook the tool can name is a file in the directory, and no other is."""
        bundled = sorted(path.name for path in MIGRATIONS_DIR.glob("*.md"))
        self.assertEqual(bundled, sorted(PLAYBOOKS))

    def test_it_sits_beside_the_tool(self):
        """The directory is a sibling of `adr.py`, where the wheel also puts it."""
        self.assertEqual(MIGRATIONS_DIR.parent, Path(adr.__file__).resolve().parent)


class RetiredShapeTests(unittest.TestCase):
    """Unit tests for `parse_adr()`: each retired shape names its playbook, alone."""

    VALID = ("status: Accepted", "date: 2026-08-01", "scope: []", "summary: A summary.")

    def assert_names(self, problems: list[str], playbook: str, count: int = 1) -> None:
        """Assert the problems name `playbook` `count` times and nothing else."""
        self.assertEqual(named("; ".join(problems)), Counter({playbook: count}), problems)

    def test_the_valid_document_draws_no_problem(self):
        """The frontmatter every case below breaks passes untouched."""
        self.assertEqual(problems_of(*self.VALID), [])

    def test_deprecated_status_names_3_0_0(self):
        """`status: Deprecated` says the status was retired and names the 3.0.0 playbook."""
        problems = problems_of("status: Deprecated", *self.VALID[1:])
        self.assertEqual(len(problems), 1)
        self.assertIn("has status 'Deprecated', which 3.0.0 retired", problems[0])
        self.assert_names(problems, PLAYBOOK_3_0_0)

    def test_a_wrapped_value_names_3_0_0(self):
        """A value continued onto a second line names the 3.0.0 playbook."""
        problems = problems_of(*self.VALID[:3], "summary: A summary", "  and its remainder.")
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.CONTINUED, problems[0])
        self.assert_names(problems, PLAYBOOK_3_0_0)

    def test_a_block_scalar_names_3_0_0(self):
        """A `>` block scalar names the 3.0.0 playbook."""
        problems = problems_of(*self.VALID[:3], "summary: >")
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.BLOCK_SCALAR, problems[0])
        self.assert_names(problems, PLAYBOOK_3_0_0)

    def test_tags_beside_scope_names_4_0_0(self):
        """`tags` is rejected, and names the 4.0.0 playbook, even where `scope` is present."""
        problems = problems_of(*self.VALID, f"{TAGS_FIELD}: [tooling]")
        self.assertEqual(len(problems), 1)
        self.assertIn(f"declares `{TAGS_FIELD}`", problems[0])
        self.assert_names(problems, PLAYBOOK_4_0_0)

    def test_a_missing_scope_names_4_0_0(self):
        """An ADR with no `scope` names the 4.0.0 playbook, which authors one."""
        problems = problems_of(*self.VALID[:2], self.VALID[3])
        self.assertEqual(len(problems), 1)
        self.assertIn(f"declares no `{SCOPE_FIELD}`", problems[0])
        self.assert_names(problems, PLAYBOOK_4_0_0)

    def test_a_scalar_discharge_names_6_0_0(self):
        """A scalar `revisit-discharged-by` names the 6.0.0 playbook."""
        problems = problems_of(*self.VALID, f"{REVISIT_DISCHARGED_BY_FIELD}: 2")
        self.assertEqual(len(problems), 1)
        self.assertIn(f"declares `{REVISIT_DISCHARGED_BY_FIELD}` as a scalar", problems[0])
        self.assert_names(problems, PLAYBOOK_6_0_0)

    def test_a_value_yaml_cannot_read_names_9_0_0(self):
        """A value holding `: ` unquoted names the 9.0.0 playbook."""
        problems = problems_of(*self.VALID[:3], "summary: Use mypy: not ty.")
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.NOT_VALID_YAML, problems[0])
        self.assert_names(problems, PLAYBOOK_9_0_0)

    def test_a_value_yaml_would_cut_short_names_9_0_0(self):
        """A value holding ` #` unquoted, which YAML drops, names the 9.0.0 playbook."""
        problems = problems_of(*self.VALID[:3], "summary: Close the gap issue #12 left.")
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.YAML_DROPS, problems[0])
        self.assert_names(problems, PLAYBOOK_9_0_0)

    def test_an_unquoted_brace_in_scope_names_9_0_0(self):
        """A `scope` entry holding braces unquoted names the 9.0.0 playbook."""
        problems = problems_of(
            "status: Accepted", "date: 2026-08-01", "scope: [t/{{ a }}/]", "summary: A summary."
        )
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.NOT_VALID_YAML, problems[0])
        self.assert_names(problems, PLAYBOOK_9_0_0)

    def test_every_value_6_0_0_and_9_0_0_retired_names_9_0_0(self):
        """Each unquoted value those releases began to reject names the 9.0.0 playbook."""
        for line in (
            "summary: Do this:",
            'summary: "Do nothing" wins',
            "summary: [x] first",
            "summary: {x}",
            "summary: *x first",
            "summary: &x first",
            "summary: !x first",
            "summary: @x first",
            "summary: %x first",
            "summary: `x` first",
            "summary: x\t#c",
            "scope: [a,,b]",
            "scope: [a}]",
            "scope: [[id]]",
        ):
            with self.subTest(line=line):
                fields = [f for f in self.VALID if f.split(":")[0] != line.split(":")[0]]
                problems = problems_of(*fields, line)
                self.assertEqual(len(problems), 1, problems)
                self.assert_names(problems, PLAYBOOK_9_0_0)

    def test_every_block_scalar_indicator_names_3_0_0(self):
        """`|`, and either indicator with a chomping mark, names the 3.0.0 playbook."""
        for indicator in ("|", ">-", "|+"):
            with self.subTest(indicator=indicator):
                problems = problems_of(*self.VALID[:3], f"summary: {indicator}")
                self.assertEqual(len(problems), 1, problems)
                self.assert_names(problems, PLAYBOOK_3_0_0)

    def test_an_unindented_wrap_names_3_0_0(self):
        """A value continued with no indent reads as a key holding spaces, and names 3.0.0."""
        problems = problems_of(*self.VALID, "and its remainder: here")
        self.assertEqual(len(problems), 1)
        self.assertIn(frontmatter.WRAPPED_KEY, problems[0])
        self.assert_names(problems, PLAYBOOK_3_0_0)


class OrdinaryFaultTests(unittest.TestCase):
    """Unit tests for `parse_adr()`: a fault no release ever accepted names no playbook."""

    def assert_names_nothing(self, problems: list[str]) -> None:
        """Assert there is a problem and that none names a playbook."""
        self.assertTrue(problems)
        self.assertEqual(named("; ".join(problems)), Counter(), problems)

    def test_an_unknown_status_names_none(self):
        """A status the skill never offered keeps the plain message."""
        problems = problems_of(
            "status: Proposed", "date: 2026-08-01", "scope: []", "summary: A summary."
        )
        self.assertEqual(
            problems, ["has status 'Proposed'; expected one of Accepted, Archived, Superseded"]
        )

    def test_a_status_missing_its_field_names_none(self):
        """`Archived` without `archived-because` was never a valid shape."""
        self.assert_names_nothing(
            problems_of(
                "status: Archived", "date: 2026-08-01", "scope: []", "summary: A summary."
            )
        )

    def test_an_empty_discharge_list_names_none(self):
        """An empty `revisit-discharged-by` list was never a valid shape."""
        self.assert_names_nothing(
            problems_of(
                "status: Accepted",
                "date: 2026-08-01",
                "scope: []",
                "summary: A summary.",
                f"{REVISIT_DISCHARGED_BY_FIELD}: []",
            )
        )

    def test_a_status_written_as_a_list_names_none(self):
        """A list where the status belongs is reported, and is no retired status."""
        problems = problems_of(
            "status: [Deprecated]", "date: 2026-08-01", "scope: []", "summary: A summary."
        )
        self.assertEqual(len(problems), 1)
        self.assert_names_nothing(problems)

    def test_a_wording_the_document_echoes_names_none(self):
        """A line that merely holds a parser wording is not the shape that wording marks."""
        self.assert_names_nothing(
            problems_of(
                "status: Accepted",
                "date: 2026-08-01",
                "scope: []",
                "summary: A summary.",
                f"this {frontmatter.NOT_VALID_YAML}",
            )
        )

    def test_other_faults_name_none(self):
        """Faults no release accepted keep their plain messages."""
        valid = ("status: Accepted", "date: 2026-08-01", "scope: []", "summary: A summary.")
        for lines in (
            (*valid[:2], "scope: src/", valid[3]),
            (*valid, f"{REVISIT_DISCHARGED_BY_FIELD}: [x]"),
            (*valid, "superseded-by: 2"),
            (*valid, "summary: A second summary."),
        ):
            with self.subTest(lines=lines):
                self.assert_names_nothing(problems_of(*lines))

    def test_a_missing_title_names_none(self):
        """A document with no level-one heading names no playbook."""
        content = (
            "---\nstatus: Accepted\ndate: 2026-08-01\nscope: []\nsummary: S.\n---\n\nBody.\n"
        )
        self.assert_names_nothing(parse_adr(content)[3])


class HandWrittenIndexTests(unittest.TestCase):
    """Integration tests for `reconcile()`: only an index a person wrote names 6.0.0."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / adr.ADR_DIR).mkdir(parents=True)
        (self.root / adr.ADR_DIR / "001-do-the-thing.md").write_text(
            document(*RetiredShapeTests.VALID), encoding="utf-8"
        )
        self.index = self.root / adr.ADR_DIR / adr.INDEX_FILENAME

    def stale(self) -> str:
        """The one finding `reconcile()` reports without writing."""
        (finding,) = adr.reconcile(self.root, write=False)
        return finding.message

    def test_a_current_index_draws_no_finding(self):
        """The corpus every case below breaks passes once its index is generated."""
        adr.reconcile(self.root, write=True)
        self.assertEqual(adr.reconcile(self.root, write=False), [])

    def test_a_hand_written_index_names_6_0_0(self):
        """An index without the generated header names the 6.0.0 playbook."""
        self.index.write_text("# Decisions\n\n- 001: Do the thing\n", encoding="utf-8")
        self.assertEqual(named(self.stale()), Counter({PLAYBOOK_6_0_0: 1}))

    def test_a_stale_generated_index_names_none(self):
        """A generated index that fell behind is an ordinary fault."""
        adr.reconcile(self.root, write=True)
        self.index.write_text(
            self.index.read_text(encoding="utf-8") + "extra\n", encoding="utf-8"
        )
        self.assertEqual(named(self.stale()), Counter())

    def test_a_missing_index_names_none(self):
        """A corpus with no index yet is an ordinary fault."""
        self.assertEqual(named(self.stale()), Counter())


class RetiredCorpusTests(unittest.TestCase):
    """Integration tests: a corpus valid at an earlier release names a playbook throughout."""

    def messages(self, corpus: str) -> list[str]:
        """Every finding's message for a fixture corpus."""
        _, findings = inspect(CORPORA / corpus)
        return [finding.message for finding in findings]

    def test_every_retired_corpus_is_expected(self):
        """Each fixture corpus but the current one has an entry in `EXPECTED`, and no other."""
        on_disk = {path.name for path in CORPORA.iterdir() if path.is_dir()}
        self.assertEqual(on_disk - {CURRENT_CORPUS}, set(EXPECTED))

    def test_every_problem_in_every_file_names_a_playbook(self):
        """No problem in a retired ADR rides on the playbook a problem beside it names."""
        for corpus in EXPECTED:
            for path in sorted((CORPORA / corpus / adr.ADR_DIR).glob("[0-9]*.md")):
                for problem in parse_adr(adr.read_document(path))[3]:
                    with self.subTest(corpus=corpus, file=path.name, problem=problem):
                        self.assertTrue(named(problem))

    def test_every_finding_names_a_playbook(self):
        """No finding in a retired corpus is left without a playbook or the section."""
        for corpus in EXPECTED:
            messages = self.messages(corpus)
            self.assertTrue(messages, corpus)
            for message in messages:
                with self.subTest(corpus=corpus, message=message):
                    self.assertTrue(named(message))

    def test_each_corpus_names_the_playbooks_expected(self):
        """Each corpus names exactly the playbooks its shapes call for, as often as expected."""
        for corpus, expected in EXPECTED.items():
            with self.subTest(corpus=corpus):
                counts = named("; ".join(self.messages(corpus)))
                self.assertEqual(counts, Counter(expected))

    def test_every_named_playbook_exists(self):
        """A path a finding prints is a file on disk."""
        for corpus in EXPECTED:
            for message in self.messages(corpus):
                for name in RE_PLAYBOOK_PATH.findall(message):
                    with self.subTest(corpus=corpus, playbook=name):
                        self.assertTrue((MIGRATIONS_DIR / name).is_file())


class RefusalTests(unittest.TestCase):
    """Integration tests for `main()`: what a person reads in a retired corpus."""

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "corpus"
        shutil.copytree(CORPORA / "before-4.0.0", self.root)
        self.playbook = str(MIGRATIONS_DIR / PLAYBOOK_4_0_0)

    def run_main(self, *argv: str) -> tuple[int, str]:
        """Run the entry point on the copied corpus; return its exit code and stderr."""
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            code = adr.main(["--repo-root", str(self.root), *argv], self.root)
        return code, err.getvalue()

    def test_check_prints_the_playbook(self):
        """`check` exits 1 and its stderr gives the playbook's path."""
        code, err = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn(self.playbook, err)

    def test_new_refuses_with_the_playbook(self):
        """`new` refuses in a retired corpus, and the refusal gives the playbook's path."""
        code, err = self.run_main("new", "Do another thing", "--summary", "S.", "--no-scope")
        self.assertEqual(code, 1)
        self.assertIn(self.playbook, err)


class CurrentCorpusTests(unittest.TestCase):
    """Integration tests: the corpus of accepted forms draws no finding.

    ADR 045: a release that retires a form is caught here only where this corpus holds
    the form, so add each form the tool newly accepts.
    """

    def test_the_current_corpus_passes(self):
        """A release that rejects a form this corpus holds fails here (ADR 045)."""
        findings = adr.reconcile(CORPORA / CURRENT_CORPUS, write=False)
        self.assertEqual([finding.message for finding in findings], [])

    def test_the_index_lists_every_adr_in_force(self):
        """No ADR the corpus holds is dropped on the way to the index."""
        index = (CORPORA / CURRENT_CORPUS / adr.ADR_DIR / adr.INDEX_FILENAME).read_text(
            encoding="utf-8"
        )
        for path in sorted((CORPORA / CURRENT_CORPUS / adr.ADR_DIR).glob("[0-9]*.md")):
            status = parse_adr(adr.read_document(path))[0]["status"]
            with self.subTest(file=path.name):
                self.assertEqual(path.name in index, status not in adr.HIDDEN_STATUSES)

    def test_it_holds_every_status(self):
        """The corpus has an ADR in each status the tool accepts."""
        paths = sorted((CORPORA / CURRENT_CORPUS / adr.ADR_DIR).glob("[0-9]*.md"))
        statuses = {parse_adr(adr.read_document(path))[0]["status"] for path in paths}
        self.assertEqual(statuses, set(adr.STATUSES))


class ShippedPlaybookTests(unittest.TestCase):
    """Drift tests: each playbook is linked from the skill and shipped in the wheel."""

    def test_the_skill_links_every_playbook(self):
        """`SKILL.md` names each playbook by its path under the skill's directory."""
        text = SKILL.read_text(encoding="utf-8")
        for name in PLAYBOOKS:
            with self.subTest(playbook=name):
                self.assertIn(f"${{CLAUDE_SKILL_DIR}}/{MIGRATIONS_DIR.name}/{name}", text)

    def test_the_skill_has_the_section_findings_name(self):
        """The section a shared-number or gap finding names is a heading in `SKILL.md`."""
        heading = re.search(r'"([^"]+)"', RENUMBERING_SECTION).group(1)
        self.assertIn(f"\n## {heading}\n", SKILL.read_text(encoding="utf-8"))

    def test_the_wheel_includes_the_playbooks(self):
        """The wheel's build config includes the directory the findings point into."""
        with PYPROJECT.open("rb") as handle:
            project = tomllib.load(handle)
        included = project["tool"]["hatch"]["build"]["targets"]["wheel"]["only-include"]
        self.assertIn(MIGRATIONS_DIR.name, included)
