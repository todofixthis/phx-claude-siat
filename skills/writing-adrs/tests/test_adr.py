"""Tests for `adr.py` — parsing, findings, the index, root resolution and the commands.

Unit classes call one function directly; `MainTests` reaches the tool through its entry
point and covers only what emerges from the composition: exit codes, what is left on disk,
which file an error is attributed to.

The module acts on the caller's tree and resolves its root from the path it is given
(the testing rule's caller's-tree stance), so it has no anchor of its own. Every test
passes a fixture root explicitly and never changes the working directory; the
`ResolveRootTests` cover resolution from a nested path, a worktree-shaped tree and a
subdirectory with no managed corpus above it.
"""

import contextlib
import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import yaml

import adr
import frontmatter
from adr import (
    ADR_DIR,
    EMPTY_NOTE,
    HIDDEN_STATUSES,
    INDEX_FILENAME,
    INDEX_HEADER,
    PLAYBOOK_3_0_0,
    PLAYBOOK_4_0_0,
    PLAYBOOK_6_0_0,
    RENUMBERING_SECTION,
    REVISIT_DISCHARGED_BY_FIELD,
    REVISIT_WHEN_FIELD,
    SCOPE_FIELD,
    STATUS_FIELDS,
    SUMMARY_FIELD,
    TABLE_HEADER,
    TAGS_FIELD,
    binding,
    cell,
    inspect,
    is_managed,
    main,
    migrate_by,
    parse_adr,
    reconcile,
    relative_to_root,
    render_index,
    resolve_root,
    resolve_subjects,
    scope_matches,
    scope_problems,
)

SCOPED_FILE = "README.md"

# A trigger short enough to read inside an asserted row, and recognisably a condition.
TRIGGER = "A second plugin joins the marketplace."

ROWS = {
    "001-first.md": (
        f"| [001](001-first.md) | Accepted | Do the thing | {SCOPED_FILE} | A summary. |  |\n"
    ),
    "002-second.md": (
        f"| [002](002-second.md) | Accepted | Do another thing | {SCOPED_FILE} | A summary. |  |\n"
    ),
    "002-supersedes-001.md": (
        f"| [002](002-supersedes-001.md) | Accepted | Do another thing | {SCOPED_FILE} "
        "| A summary. |  |\n"
    ),
}


def adr_text(status: str | None = "Accepted", title: str = "1: Do the thing", **fields) -> str:
    """Build an ADR file body with the given frontmatter and title.

    Passing None for a field omits its line entirely, which is how a test covers a key
    being absent rather than holding the text "None".
    """
    fields = {"status": status} | fields
    lines = ["date: 2026-08-01", f"scope: [{SCOPED_FILE}]", "summary: A summary."]
    for key, value in fields.items():
        lines = [line for line in lines if not line.startswith(f"{key}:")]
        if value is not None:
            lines.append(f"{key}: {value}")
    return "---\n" + "\n".join(lines) + f"\n---\n\n# {title}\n\nBody.\n"


class RepoTestCase(unittest.TestCase):
    """A temp repository with a `docs/adr` inside it, living for the whole test.

    The scoped file sits at the repository root, outside the ADR directory, where it
    would otherwise read as a misfiled document.
    """

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.repo_root = Path(directory).resolve()
        self.adr_dir = self.repo_root / ADR_DIR
        self.adr_dir.mkdir(parents=True)
        (self.repo_root / SCOPED_FILE).write_text("", encoding="utf-8")

    def write(self, name: str, content: str) -> None:
        """Place a file in the ADR directory."""
        (self.adr_dir / name).write_text(content, encoding="utf-8")

    def write_scoped(self, name: str) -> None:
        """Create a path at the repository root for a scope entry to name."""
        target = self.repo_root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")

    def manage_root(self, root: Path) -> None:
        """Write a managed index for any fixture corpus, as `index` would."""
        rows, findings = inspect(root)
        assert not findings, findings
        (root / ADR_DIR / INDEX_FILENAME).write_text(render_index(rows), encoding="utf-8")

    def manage(self) -> None:
        """Manage this repository's corpus, so hooks and resolution treat it as the tool's."""
        self.manage_root(self.repo_root)

    def index(self) -> str:
        """Read the generated index."""
        return (self.adr_dir / INDEX_FILENAME).read_text(encoding="utf-8")

    def run_main(self, *argv: str, cwd: Path | None = None) -> tuple[int, str, str]:
        """Run the entry point against the fixture, returning its exit code with both streams."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(argv), cwd or self.repo_root)
        return code, out.getvalue(), err.getvalue()


class ParseAdrTests(unittest.TestCase):
    """Unit tests for ``parse_adr()``: every rule an ADR document must satisfy."""

    def problems(self, content: str) -> list:
        """Return only the problems parse_adr found in one document."""
        return parse_adr(content)[3]

    def test_returns_no_problems_for_a_valid_adr(self):
        """The fields every other case mutates must themselves parse clean."""
        fields, title, _, problems = parse_adr(adr_text())
        self.assertEqual(problems, [])
        self.assertEqual(title, "Do the thing")
        self.assertEqual(fields["status"], "Accepted")

    def test_reports_a_missing_frontmatter_block(self):
        """A file with no frontmatter is reported, not silently omitted from the index."""
        self.assertEqual(self.problems("# 1: Title\n\nBody.\n"), ["has no frontmatter block"])

    def test_reports_a_missing_title(self):
        """A file with no level-one heading has no title to put in the index."""
        content = "---\nstatus: Accepted\n---\n\nBody with no heading.\n"
        self.assertIn("has no level-one title heading", self.problems(content))

    def test_strips_the_number_prefix_from_the_title(self):
        """The index column carries the title alone; the number is already its own column."""
        _, title, _, _ = parse_adr(adr_text(title="7: Keep repo scripts stdlib-only"))
        self.assertEqual(title, "Keep repo scripts stdlib-only")

    def test_keeps_a_title_that_has_no_number_prefix(self):
        """A title written without a number is left as it stands."""
        _, title, _, _ = parse_adr(adr_text(title="Keep repo scripts stdlib-only"))
        self.assertEqual(title, "Keep repo scripts stdlib-only")

    def test_propagates_frontmatter_problems(self):
        """Problems from the shared parser reach the caller rather than being swallowed."""
        content = "---\nstatus: Accepted\nnonsense\n---\n\n# 1: Title\n\nBody.\n"
        self.assertIn("is not `key: value`: 'nonsense'", self.problems(content))

    def test_reports_a_wrapped_frontmatter_value(self):
        """The truncation the shared parser catches is a problem here too, not a short row."""
        content = (
            "---\nstatus: Accepted\nsummary: Something long\n  and its remainder\n"
            "---\n\n# 1: Title\n\nBody.\n"
        )
        self.assertIn(
            "continued onto another line; wrap it onto one: 'and its remainder'"
            + migrate_by(PLAYBOOK_3_0_0),
            self.problems(content),
        )

    def test_a_horizontal_rule_does_not_extend_the_frontmatter(self):
        """Frontmatter ends at its own closing fence, not at a rule further down."""
        content = "---\nstatus: Accepted\n---\n\n# 1: Title\n\n---\n\nMore body.\n"
        fields, title, _, _ = parse_adr(content)
        self.assertEqual((fields, title), ({"status": "Accepted"}, "Title"))

    def test_the_first_heading_wins(self):
        """A later level-one heading cannot displace the ADR's own title."""
        content = "---\nstatus: Accepted\n---\n\n# 1: Real title\n\n# Later heading\n"
        _, title, _, _ = parse_adr(content)
        self.assertEqual(title, "Real title")

    def test_rejects_an_unrecognised_status(self):
        """A status outside the vocabulary must not reach the index as a literal."""
        problem = self.problems(adr_text(status="Draft"))[0]
        self.assertIn("'Draft'", problem)
        self.assertIn("Accepted, Archived, Superseded", problem)

    def test_rejects_a_status_in_the_wrong_case(self):
        """Matching is exact, so `archived` cannot quietly hide an ADR."""
        self.assertIn("'archived'", self.problems(adr_text(status="archived"))[0])

    def test_rejects_a_missing_status(self):
        """An ADR with no status has no place in the index either way."""
        self.assertIn("None", self.problems(adr_text(status=None))[0])

    def test_requires_the_field_each_status_owns(self):
        """Archived and Superseded each carry a field saying why; neither is optional."""
        for status, field in STATUS_FIELDS.items():
            with self.subTest(status=status):
                self.assertIn(
                    f"is {status} but declares no `{field}`",
                    self.problems(adr_text(status=status)),
                )

    def test_rejects_an_empty_value_for_a_status_field(self):
        """A key present with nothing after it explains as little as no key at all."""
        problems = self.problems(adr_text(status="Archived", **{"archived-because": ""}))
        self.assertIn("is Archived but declares no `archived-because`", problems)

    def test_rejects_a_status_field_its_status_does_not_own(self):
        """A field left behind by a status change would otherwise read as current."""
        problems = self.problems(adr_text(**{"archived-because": "A comment."}))
        self.assertIn(
            "declares `archived-because` but its status is 'Accepted', not Archived", problems
        )

    def test_accepts_a_status_carrying_its_own_field(self):
        """The pairing is required, so the valid combination must pass cleanly."""
        self.assertEqual(
            self.problems(adr_text(status="Superseded", **{"superseded-by": "12"})), []
        )

    def test_accepts_a_revisit_trigger_on_its_own(self):
        """A live trigger is the ordinary case: it needs no discharge until one arrives."""
        self.assertEqual(self.problems(adr_text(**{REVISIT_WHEN_FIELD: TRIGGER})), [])

    def test_accepts_a_discharge_beside_a_condition_still_live(self):
        """One condition spent and one live is the partly-discharged state, and passes."""
        fields = {REVISIT_WHEN_FIELD: TRIGGER, REVISIT_DISCHARGED_BY_FIELD: "[12]"}
        self.assertEqual(self.problems(adr_text(**fields)), [])

    def test_accepts_a_discharge_with_no_condition_left(self):
        """Every condition spent leaves the list alone, which is the wholly-discharged state."""
        self.assertEqual(
            self.problems(adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "[12, 14]"})), []
        )

    def test_rejects_a_scalar_discharge(self):
        """The pre-list form is refused rather than read, so one shape exists in a corpus."""
        self.assertIn(
            f"declares `{REVISIT_DISCHARGED_BY_FIELD}` as a scalar; write it as an inline "
            f"list of the ADRs that spent a condition, e.g. `{REVISIT_DISCHARGED_BY_FIELD}: [12]`"
            + migrate_by(PLAYBOOK_6_0_0),
            self.problems(adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "12"})),
        )

    def test_rejects_an_empty_discharge_list(self):
        """An empty list says nothing was spent, which is what omitting the field says."""
        self.assertIn(
            f"declares `{REVISIT_DISCHARGED_BY_FIELD}` empty; omit it until an ADR spends a "
            "condition",
            self.problems(adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "[]"})),
        )

    def test_rejects_a_discharge_entry_that_is_not_a_number(self):
        """Each entry names an ADR by number, so `renumber` can follow it."""
        self.assertIn(
            f"declares `{REVISIT_DISCHARGED_BY_FIELD}` entry 'ADR 12', which is not an ADR "
            "number",
            self.problems(adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "[ADR 12, 14]"})),
        )

    def test_reports_a_value_yaml_cannot_read(self):
        """A value YAML takes as a nested mapping, or drops after a comment, is reported."""
        with self.subTest(case="mapping"):
            problems = self.problems(adr_text(summary="Use X: not Y"))
            self.assertEqual(len(problems), 1)
            self.assertIn("field summary is not valid YAML", problems[0])
        with self.subTest(case="comment"):
            problems = self.problems(adr_text(summary="Issue #12 closes."))
            self.assertEqual(len(problems), 1)
            self.assertIn("comment", problems[0])

    def test_accepts_prose_with_yaml_indicators_mid_value(self):
        """Backticks, quotes, brackets and lone colons mid-value are ordinary prose and pass."""
        summary = 'Run `pr.yml` on every PR, said "no" to [globs], at 1:2 and foo@bar.'
        self.assertEqual(self.problems(adr_text(summary=summary)), [])

    def test_rejects_the_field_scope_replaced(self):
        """A stale `tags` must fail, or a half-finished migration passes unnoticed."""
        problem = self.problems(adr_text(**{TAGS_FIELD: "[alpha, beta]"}))[0]
        self.assertIn(f"declares `{TAGS_FIELD}`", problem)
        self.assertIn(f"`{SCOPE_FIELD}` replaced", problem)

    def test_rejects_a_missing_scope(self):
        """Required, so that an absent field cannot pass for a decision binding no path."""
        self.assertIn(
            f"declares no `{SCOPE_FIELD}`; list the paths it binds, or `[]` where it binds none"
            + migrate_by(PLAYBOOK_4_0_0),
            self.problems(adr_text(**{SCOPE_FIELD: None})),
        )

    def test_accepts_a_scope_binding_no_path(self):
        """`[]` is the answer for a decision whose subject has no file, not an omission."""
        self.assertEqual(self.problems(adr_text(**{SCOPE_FIELD: "[]"})), [])

    def test_rejects_a_scope_written_as_a_scalar(self):
        """One bare path parses as a string, which would iterate character by character."""
        self.assertIn(
            f"declares `{SCOPE_FIELD}` as a scalar",
            self.problems(adr_text(**{SCOPE_FIELD: "scripts/"}))[0],
        )

    def test_reports_an_unreadable_scope_once(self):
        """A scope YAML cannot read is reported as unreadable, never also as absent."""
        problems = self.problems(adr_text(**{SCOPE_FIELD: "[templates/{{x}}/, a.py]"}))
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(
            problems[0].startswith(f"field {SCOPE_FIELD} is not valid YAML"), problems
        )

    def test_reports_a_block_scalar_scope_once(self):
        """A block-scalar scope is reported as one, never also as absent."""
        problems = self.problems(adr_text(**{SCOPE_FIELD: ">"}))
        self.assertEqual(
            problems,
            [
                f"field {SCOPE_FIELD} uses a block scalar; put it on one line"
                + migrate_by(PLAYBOOK_3_0_0)
            ],
        )

    def test_reports_a_quoted_scope_key_once(self):
        """A quoted `scope` key is reported as quoted, never also as absent."""
        content = adr_text(**{SCOPE_FIELD: None}).replace(
            "---\n", f'---\n"{SCOPE_FIELD}": []\n', 1
        )
        problems = self.problems(content)
        self.assertEqual(
            problems, [f'field "{SCOPE_FIELD}" has a quoted key; write the key unquoted']
        )

    def test_reports_an_unreadable_status_once(self):
        """A status YAML cannot read is reported as unreadable, never also as `None`."""
        problems = self.problems(adr_text(status="Accepted: yes"))
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(problems[0].startswith("field status is not valid YAML"), problems)

    def test_judges_no_status_field_against_an_unreadable_status(self):
        """With the status unreadable, a field it would require or forbid draws no verdict."""
        for field in STATUS_FIELDS.values():
            with self.subTest(field=field):
                problems = self.problems(adr_text(status="a: b", **{field: "Reason."}))
                self.assertEqual(len(problems), 1, problems)
                self.assertTrue(
                    problems[0].startswith("field status is not valid YAML"), problems
                )

    def test_reports_an_unreadable_status_field_once(self):
        """A field the status requires, but YAML cannot read, is not also reported absent."""
        problems = self.problems(
            adr_text(status="Superseded", **{STATUS_FIELDS["Superseded"]: "[12"})
        )
        self.assertEqual(len(problems), 1, problems)
        self.assertTrue(
            problems[0].startswith("field superseded-by is not valid YAML"), problems
        )

    def test_collects_every_problem_in_one_pass(self):
        """One fix must not be the thing that reveals the next."""
        content = "---\nstatus: Draft\nnonsense\n---\n\nNo heading.\n"
        self.assertEqual(len(self.problems(content)), 4)


class ReadDocumentTests(RepoTestCase):
    """Unit tests for ``read_document()``: what an editor on Windows leaves in a file."""

    def test_parses_a_document_carrying_a_byte_order_mark_and_crlf_endings(self):
        """The mark hides the frontmatter fence, so a file carrying one parses as no ADR."""
        self.write("001-first.md", adr.BOM + adr_text().replace("\n", "\r\n"))
        _, title, _, problems = parse_adr(adr.read_document(self.adr_dir / "001-first.md"))
        self.assertEqual((title, problems), ("Do the thing", []))


class ScopeProblemsTests(unittest.TestCase):
    """Unit tests for ``scope_problems()``: the one rule needing the filesystem."""

    def setUp(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(directory)
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "versions.py").write_text("", encoding="utf-8")

    def test_accepts_entries_that_resolve(self):
        """A file and a directory prefix both name something; neither is a problem."""
        self.assertEqual(scope_problems(["scripts/versions.py", "scripts/"], self.root), [])

    def test_reports_an_entry_matching_nothing(self):
        """A path that moved leaves a scope naming code that is no longer there."""
        kind, entry, message = scope_problems(["scripts/gone.py"], self.root)[0]
        self.assertEqual((kind, entry), ("dangling", "scripts/gone.py"))
        self.assertIn("scopes `scripts/gone.py`, which nothing matches", message)

    def test_reports_a_directory_written_without_its_slash(self):
        """Without the slash nothing beneath the directory matches, so it silently binds one path."""
        self.assertEqual(
            scope_problems(["scripts"], self.root),
            [("malformed", "scripts", "scopes `scripts`, a directory; write it as `scripts/`")],
        )

    def test_reports_an_entry_written_as_a_glob(self):
        """A glob is the natural thing to reach for, and 'nothing matches' would misdiagnose it."""
        kind, _, message = scope_problems(["scripts/**/*.py"], self.root)[0]
        self.assertEqual(kind, "malformed")
        self.assertIn("which reads as a glob", message)

    def test_reports_every_bad_entry(self):
        """One scope may hold several paths, and one fix must not reveal the next."""
        self.assertEqual(len(scope_problems(["a.py", "b.py"], self.root)), 2)


class ScopeMatchesTests(unittest.TestCase):
    """Unit tests for ``scope_matches()``."""

    def test_matches_the_file_itself(self):
        """An entry naming one file covers that file."""
        self.assertTrue(scope_matches("scripts/versions.py", "scripts/versions.py"))

    def test_matches_anything_beneath_a_directory(self):
        """A trailing slash is what makes an entry cover a subtree rather than one path."""
        self.assertTrue(scope_matches("scripts/", "scripts/ci/versions.py"))

    def test_does_not_match_a_sibling_sharing_a_prefix(self):
        """`scripts/` must not reach `scripts-old/`, which shares its opening characters."""
        self.assertFalse(scope_matches("scripts/", "scripts-old/versions.py"))

    def test_opens_a_subtree_only_for_an_entry_ending_in_a_slash(self):
        """Bare string prefixing would let `scripts` swallow `scripts-old/`; the slash is the guard."""
        self.assertFalse(scope_matches("scripts", "scripts-old/versions.py"))

    def test_does_not_match_an_unrelated_path(self):
        """The common case: most decisions bind nothing the file in hand touches."""
        self.assertFalse(scope_matches("scripts/", "docs/adr/001-first.md"))


class CellTests(unittest.TestCase):
    """Unit tests for ``cell()``."""

    def test_joins_a_list_with_commas(self):
        """Tags render as one comma-separated cell."""
        self.assertEqual(cell(["ci", "adr"]), "ci, adr")

    def test_escapes_pipes_in_a_scalar(self):
        """An unescaped pipe would silently split the row into extra columns."""
        self.assertEqual(cell("Use mypy | not ty"), "Use mypy \\| not ty")

    def test_escapes_pipes_inside_a_list(self):
        """Escaping happens after joining, so a pipe in one item is caught too."""
        self.assertEqual(cell(["a|b", "c"]), "a\\|b, c")


class RelativeToRootTests(unittest.TestCase):
    """Unit tests for ``relative_to_root()``."""

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_leaves_a_relative_path_alone(self):
        """Scope entries are written repo-relative, so that form is already the answer."""
        self.assertEqual(
            relative_to_root("scripts/ci/versions.py", self.root), "scripts/ci/versions.py"
        )

    def test_converts_an_absolute_path_inside_the_root(self):
        """An editor or an agent hands you an absolute path, which matches no scope entry."""
        absolute = str(self.root / "scripts" / "ci" / "versions.py")
        self.assertEqual(relative_to_root(absolute, self.root), "scripts/ci/versions.py")

    def test_returns_none_for_a_path_outside_the_root(self):
        """A false "nothing binds this" for a file the lookup cannot even see is worse than no answer."""
        self.assertIsNone(relative_to_root("/etc/hosts", self.root))


class IsManagedTests(RepoTestCase):
    """Unit tests for ``is_managed()``: the header line is the whole test."""

    def test_a_missing_index_is_unmanaged(self):
        """A docs/adr with no INDEX.md is not the tool's corpus."""
        self.assertFalse(is_managed(self.repo_root))

    def test_a_hand_written_index_is_unmanaged(self):
        """An index that does not open with the tool's header is somebody else's."""
        (self.adr_dir / INDEX_FILENAME).write_text("# ADR Index\n", encoding="utf-8")
        self.assertFalse(is_managed(self.repo_root))

    def test_a_generated_index_is_managed(self):
        """An index opening with the header line marks the corpus as managed."""
        self.write("001-first.md", adr_text())
        self.manage()
        self.assertTrue(is_managed(self.repo_root))


class ResolveRootTests(RepoTestCase):
    """Unit tests for ``resolve_root()``: the path in hand, then .git, then the start."""

    def test_an_explicit_root_wins(self):
        """--repo-root is taken as given, whatever lies above the path."""
        elsewhere = self.repo_root / "elsewhere"
        elsewhere.mkdir()
        self.assertEqual(resolve_root(self.repo_root / "src", elsewhere), elsewhere)

    def test_finds_the_managed_corpus_above_a_nested_file(self):
        """A file deep in the tree resolves to the managed root above it."""
        self.write("001-first.md", adr_text())
        self.manage()
        nested = self.repo_root / "src" / "pkg" / "mod.py"
        nested.parent.mkdir(parents=True)
        nested.write_text("", encoding="utf-8")
        self.assertEqual(resolve_root(nested), self.repo_root)

    def test_the_innermost_managed_corpus_wins(self):
        """A managed corpus inside another resolves to the inner one for paths beneath it."""
        self.write("001-first.md", adr_text())
        self.manage()
        inner = self.repo_root / "packages" / "app"
        (inner / ADR_DIR).mkdir(parents=True)
        (inner / SCOPED_FILE).write_text("", encoding="utf-8")
        (inner / ADR_DIR / "001-inner.md").write_text(adr_text(), encoding="utf-8")
        rows, _ = inspect(inner)
        (inner / ADR_DIR / INDEX_FILENAME).write_text(render_index(rows), encoding="utf-8")
        self.assertEqual(resolve_root(inner / "src" / "x.py"), inner)
        self.assertEqual(resolve_root(self.repo_root / "other.py"), self.repo_root)

    def test_a_worktree_resolves_to_itself_not_the_checkout_it_sits_in(self):
        """A managed worktree under .worktrees/ is its own root, not the launch directory's."""
        self.write("001-first.md", adr_text())
        self.manage()
        worktree = self.repo_root / ".worktrees" / "feature"
        (worktree / ADR_DIR).mkdir(parents=True)
        (worktree / SCOPED_FILE).write_text("", encoding="utf-8")
        (worktree / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        (worktree / ADR_DIR / "001-first.md").write_text(adr_text(), encoding="utf-8")
        rows, _ = inspect(worktree)
        (worktree / ADR_DIR / INDEX_FILENAME).write_text(render_index(rows), encoding="utf-8")
        self.assertEqual(resolve_root(worktree / "src" / "x.py"), worktree)

    def test_stops_at_the_first_git_directory(self):
        """A submodule with its own .git is its own root even under a managed superproject."""
        self.write("001-first.md", adr_text())
        self.manage()
        submodule = self.repo_root / "vendor" / "lib"
        submodule.mkdir(parents=True)
        (submodule / ".git").write_text("gitdir: elsewhere\n", encoding="utf-8")
        self.assertEqual(resolve_root(submodule / "x.py"), submodule)

    def test_falls_back_to_the_git_root_for_an_unmanaged_tree(self):
        """With no managed corpus above, the nearest .git names the root, so `new` lands there."""
        (self.repo_root / ".git").mkdir()
        deep = self.repo_root / "a" / "b"
        deep.mkdir(parents=True)
        self.assertEqual(resolve_root(deep), self.repo_root)

    def test_falls_back_to_the_start_when_nothing_is_above_it(self):
        """A bare directory with no corpus and no .git resolves to itself."""
        bare = self.repo_root / "bare"
        bare.mkdir()
        self.assertFalse(any((p / ".git").exists() for p in (bare, *bare.parents)))
        self.assertEqual(resolve_root(bare), bare)


class InspectTests(RepoTestCase):
    """Unit tests for ``inspect()``: rows for the index and findings keyed by what must change."""

    def test_a_dangling_scope_entry_is_keyed_by_the_entry(self):
        """A scope naming nothing on disk yields a dangling finding whose value is the entry."""
        self.write("001-first.md", adr_text(scope="[gone/]"))
        _, findings = inspect(self.repo_root)
        self.assertEqual(
            [(f.kind, f.value, f.adr) for f in findings], [("dangling", "gone/", "001")]
        )

    def test_a_malformed_adr_is_keyed_by_its_file(self):
        """A frontmatter fault yields one malformed finding per file, keyed by the filename."""
        self.write("001-first.md", adr_text(status="Bogus"))
        _, findings = inspect(self.repo_root)
        self.assertEqual([(f.kind, f.value) for f in findings], [("malformed", "001-first.md")])

    def test_a_collision_is_keyed_by_the_number(self):
        """Two ADRs sharing a number yield a collision finding keyed by the bare number."""
        self.write("001-first.md", adr_text())
        self.write("1-second.md", adr_text(title="1: Do another thing"))
        _, findings = inspect(self.repo_root)
        self.assertEqual([(f.kind, f.value) for f in findings], [("collision", "1")])

    def test_a_gap_is_keyed_by_the_missing_number(self):
        """A hole between two real files yields a gap finding keyed by the missing number."""
        self.write("001-first.md", adr_text())
        self.write("003-third.md", adr_text(title="3: Third"))
        _, findings = inspect(self.repo_root)
        self.assertEqual([(f.kind, f.value, f.adr) for f in findings], [("gap", "2", None)])

    def test_two_gaps_each_yield_their_own_finding(self):
        """Every number missing between the lowest and highest on disk is reported."""
        self.write("001-first.md", adr_text())
        self.write("004-fourth.md", adr_text(title="4: Fourth"))
        _, findings = inspect(self.repo_root)
        self.assertEqual([(f.kind, f.value) for f in findings], [("gap", "2"), ("gap", "3")])

    def test_a_missing_directory_is_a_finding_not_an_error(self):
        """A root with no docs/adr reports one finding rather than raising."""
        root = self.repo_root / "empty"
        root.mkdir()
        rows, findings = inspect(root)
        self.assertEqual(rows, [])
        self.assertEqual([f.kind for f in findings], ["missing"])

    def test_a_document_with_windows_line_endings_renders_a_clean_row(self):
        """Nothing of a Windows file may reach a cell: it lands in the index and in every row."""
        self.write("001-first.md", adr.BOM + adr_text().replace("\n", "\r\n"))
        rows, _ = inspect(self.repo_root)
        self.assertEqual(
            render_index(rows), f"{INDEX_HEADER}\n{TABLE_HEADER}{ROWS['001-first.md']}"
        )

    def test_leaves_the_scope_of_a_superseded_adr_alone(self):
        """Editing a superseded ADR is forbidden, so checking one could only deadlock the build."""
        fields = {"superseded-by": "12", SCOPE_FIELD: "[scripts/gone.py]"}
        self.write("001-superseded.md", adr_text(status="Superseded", **fields))
        _, findings = inspect(self.repo_root)
        self.assertEqual(findings, [])


class FindingIdentityTests(RepoTestCase):
    """Unit tests for ``Finding.id``: what a hook remembers must survive the file moving.

    A command refuses to renumber while any finding stands, so the move is made by hand
    here; the subject is the key, not the command that renames the file.
    """

    def ids(self) -> list[str]:
        """The identities inspect() reports for the fixture."""
        return [f.id for f in inspect(self.repo_root)[1]]

    def test_a_dangling_entry_keeps_its_id_when_its_adr_is_renumbered(self):
        """Keyed by the entry, so a hook that reported it stays silent once the ADR moves."""
        self.write("001-first.md", adr_text(scope="[gone/]"))
        before = self.ids()
        (self.adr_dir / "001-first.md").unlink()
        self.write("005-first.md", adr_text(title="5: Do the thing", scope="[gone/]"))
        self.assertEqual((before, self.ids()), (["dangling:gone/"], ["dangling:gone/"]))

    def test_a_malformed_file_is_keyed_by_its_name(self):
        """Nothing inside a file that will not parse can key it, so a rename is a new finding."""
        self.write("001-first.md", adr_text(status="Bogus"))
        before = self.ids()
        (self.adr_dir / "001-first.md").rename(self.adr_dir / "005-first.md")
        self.assertEqual(
            (before, self.ids()),
            (["malformed:001-first.md"], ["malformed:005-first.md"]),
        )


class RenderIndexTests(RepoTestCase):
    """Integration tests: the text render_index() produces for a corpus that validates."""

    def write_adrs(self, *names: str) -> None:
        """Place one valid ADR per name, titled to match the row expected for it."""
        for index, name in enumerate(names, start=1):
            title = "Do the thing" if index == 1 else "Do another thing"
            self.write(name, adr_text(title=f"{index}: {title}"))

    def rendered(self) -> str:
        """Run inspect() then render_index() over the fixture, requiring a clean pass."""
        rows, findings = inspect(self.repo_root)
        self.assertEqual(findings, [])
        return render_index(rows)

    def assert_index_lists(self, *names: str) -> None:
        """Assert the whole rendered text, not merely that it contains a row."""
        rows = "".join(ROWS[name] for name in names)
        self.assertEqual(self.rendered(), f"{INDEX_HEADER}\n{TABLE_HEADER}{rows}")

    def test_writes_a_row_for_each_accepted_adr(self):
        """Two ADRs prove the loop covers the directory rather than stopping at the first."""
        self.write_adrs("001-first.md", "002-second.md")
        self.assert_index_lists("001-first.md", "002-second.md")

    def test_excludes_hidden_statuses_but_keeps_their_neighbours(self):
        """A hidden ADR leaves the index while an accepted sibling stays in it."""
        for status in HIDDEN_STATUSES:
            with self.subTest(status=status):
                self.write_adrs("001-first.md")
                self.write(
                    "002-hidden.md",
                    adr_text(
                        status=status,
                        title="2: Do another thing",
                        **{STATUS_FIELDS[status]: "12"},
                    ),
                )
                self.assert_index_lists("001-first.md")

    def test_orders_rows_by_file_number(self):
        """Zero-padded numbers sort as strings, so 009 must precede 010."""
        self.write("010-later.md", adr_text(title="10: Do the thing"))
        self.write("009-earlier.md", adr_text(title="9: Do the thing"))
        rows = [line for line in self.rendered().splitlines() if line.startswith("| [")]
        self.assertEqual([row.split("]")[0] for row in rows], ["| [009", "| [010"])

    def test_orders_a_four_digit_number_after_every_three_digit_one(self):
        """Past 999 the width grows, so `1000` must follow `101` rather than sort between `100` and `101`."""
        for number in (100, 101, 1000):
            self.write(f"{number:03d}-n{number}.md", adr_text(title=f"{number}: Do the thing"))
        rows, _ = inspect(self.repo_root)
        self.assertEqual([row.number for row in rows], ["100", "101", "1000"])

    def test_ignores_the_index_and_dot_files(self):
        """The index must not list itself, and tooling debris is not a misfiled document."""
        self.write_adrs("001-first.md")
        self.write(INDEX_FILENAME, "untouched\n")
        self.write(".DS_Store", "")
        self.assert_index_lists("001-first.md")

    def test_says_so_when_there_are_no_adrs(self):
        """An empty table reads as a truncated file, so the empty state is spelt out."""
        self.assertEqual(self.rendered(), f"{INDEX_HEADER}\n{EMPTY_NOTE}")

    def test_carries_a_revisit_trigger_into_its_own_column(self):
        """The index is where a trigger reaches someone who never opens the ADR."""
        self.write("001-first.md", adr_text(**{REVISIT_WHEN_FIELD: TRIGGER}))
        self.assertEqual(
            self.rendered(),
            f"{INDEX_HEADER}\n{TABLE_HEADER}| [001](001-first.md) | Accepted "
            f"| Do the thing | {SCOPED_FILE} | A summary. | {TRIGGER} |\n",
        )

    def test_leaves_the_revisit_cell_empty_once_every_condition_is_spent(self):
        """A spent trigger stops costing context, there being nothing left to act on."""
        self.write("001-first.md", adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "[12]"}))
        self.assert_index_lists("001-first.md")

    def test_keeps_the_conditions_still_live_in_the_revisit_cell(self):
        """A partly spent trigger still carries what is left of it, whatever was spent."""
        fields = {REVISIT_WHEN_FIELD: TRIGGER, REVISIT_DISCHARGED_BY_FIELD: "[12]"}
        self.write("001-first.md", adr_text(**fields))
        self.assertEqual(
            self.rendered(),
            f"{INDEX_HEADER}\n{TABLE_HEADER}| [001](001-first.md) | Accepted "
            f"| Do the thing | {SCOPED_FILE} | A summary. | {TRIGGER} |\n",
        )

    def test_leaves_the_scope_cell_empty_for_a_decision_binding_no_path(self):
        """An empty cell is a statement — nothing you edit will surface this decision."""
        self.write("001-first.md", adr_text(**{SCOPE_FIELD: "[]"}))
        self.assertEqual(
            self.rendered(),
            f"{INDEX_HEADER}\n{TABLE_HEADER}| [001](001-first.md) | Accepted "
            "| Do the thing |  | A summary. |  |\n",
        )

    def test_lists_every_scope_entry_in_one_cell(self):
        """A decision binding several paths must show all of them, not the first."""
        self.write_scoped("CHANGELOG.md")
        self.write("001-first.md", adr_text(**{SCOPE_FIELD: f"[{SCOPED_FILE}, CHANGELOG.md]"}))
        self.assertIn(f"| {SCOPED_FILE}, CHANGELOG.md |", self.rendered())

    def test_a_number_inside_a_slug_is_not_a_collision(self):
        """Only the filename's leading number identifies an ADR; one in a slug names another."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("002-supersedes-001.md", adr_text(title="2: Do another thing"))
        self.assert_index_lists("001-first.md", "002-supersedes-001.md")

    def test_padding_is_not_a_disagreement_between_heading_and_filename(self):
        """`ADR 1` names one decision however many zeros pad either spelling of it."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.assert_index_lists("001-first.md")

    def test_an_unnumbered_heading_is_left_to_the_existing_rules(self):
        """With no number in the heading there is nothing to disagree with the filename."""
        self.write("001-first.md", adr_text(title="Do the thing"))
        self.assert_index_lists("001-first.md")


class InspectFailureTests(RepoTestCase):
    """Integration tests: what inspect() reports for a corpus with a fault, per fault."""

    def findings(self) -> list[str]:
        """Return the messages inspect() found for the fixture."""
        return [f.message for f in inspect(self.repo_root)[1]]

    def test_rejects_a_file_that_is_not_an_adr(self):
        """The directory holds ADRs and the index only; anything else is misfiled."""
        self.write("001-first.md", adr_text())
        self.write("notes.md", "# Notes\n")
        self.assertIn(f"notes.md is neither an ADR nor {INDEX_FILENAME}", self.findings()[0])

    def test_rejects_an_adr_whose_filename_breaks_the_convention(self):
        """An unnumbered ADR is a real decision that would drop out of the index silently."""
        self.write("keep-scripts-stdlib-only.md", adr_text())
        self.assertIn("rename it NNN-slug.md", self.findings()[0])

    def test_reports_a_directory_sitting_among_the_adrs(self):
        """A directory of assets is misfiled, and "rename it NNN-slug.md" is no instruction for one."""
        self.write("001-first.md", adr_text())
        (self.adr_dir / "images").mkdir()
        self.assertEqual(
            self.findings(), ["images is a directory; move it elsewhere under docs/"]
        )

    def test_reports_a_directory_named_like_an_adr_rather_than_opening_it(self):
        """Read as a file it raises IsADirectoryError, which no finding would ever explain."""
        (self.adr_dir / "009-x.md").mkdir()
        self.assertEqual(
            self.findings(), ["009-x.md is a directory; move it elsewhere under docs/"]
        )

    def test_reports_a_problem_against_the_file_that_holds_it(self):
        """A parse problem names its file, since inspect() reports every file at once."""
        self.write("001-bad.md", adr_text(status="Draft"))
        self.assertIn("001-bad.md has status 'Draft'", self.findings()[0])

    def test_reports_every_bad_file(self):
        """Two broken ADRs produce two findings, so one fix does not reveal the next."""
        self.write("001-bad.md", adr_text(status="Draft"))
        self.write("002-bad.md", adr_text(status="Nope"))
        findings = " ".join(self.findings())
        self.assertIn("001-bad.md", findings)
        self.assertIn("002-bad.md", findings)

    def test_a_valid_sibling_does_not_mask_the_fault(self):
        """A good file's row does not stand in for the finding a bad sibling still owes."""
        self.write("001-first.md", adr_text())
        self.write("002-bad.md", adr_text(status="Draft"))
        self.assertIn("002-bad.md has status 'Draft'", self.findings()[0])

    def test_rejects_a_scope_naming_something_that_is_gone(self):
        """A path that moved must fail here rather than rot unnoticed in the index."""
        self.write("001-first.md", adr_text(scope="[scripts/gone.py]"))
        self.assertIn(
            "001-first.md scopes `scripts/gone.py`, which nothing matches", self.findings()[0]
        )

    def test_checks_the_scope_of_an_archived_adr(self):
        """Archived means out of the index, not out of force; its paths rot the same way."""
        fields = {"archived-because": "A comment.", SCOPE_FIELD: "[scripts/gone.py]"}
        self.write("001-first.md", adr_text(status="Archived", **fields))
        self.assertIn("001-first.md scopes `scripts/gone.py`", self.findings()[0])

    def test_rejects_two_adrs_sharing_a_number(self):
        """Concurrent branches allocate the same number, and every reference is by number."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("001-second.md", adr_text(title="1: Do another thing"))
        self.assertIn(
            "001-second.md shares its number with 001-first.md; renumber whichever number "
            f"nothing cites yet, since a number already cited cannot move (see {RENUMBERING_SECTION})",
            self.findings(),
        )

    def test_every_later_claimant_names_the_first(self):
        """Three on one number is two findings against the original, not a chain of blame."""
        for name in ("001-first.md", "001-second.md", "001-third.md"):
            self.write(name, adr_text(title="1: Do the thing"))
        findings = self.findings()
        self.assertTrue(
            any("001-second.md shares its number with 001-first.md" in f for f in findings)
        )
        self.assertTrue(
            any("001-third.md shares its number with 001-first.md" in f for f in findings)
        )

    def test_a_collision_masks_none_of_the_files_own_problems(self):
        """The collision is a separate finding, not raised in place of the file's own faults."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("001-second.md", adr_text(status="Draft", title="1: Do another thing"))
        findings = self.findings()
        self.assertTrue(any("001-second.md has status 'Draft'" in f for f in findings))
        self.assertTrue(
            any("001-second.md shares its number with 001-first.md" in f for f in findings)
        )

    def test_padding_does_not_hide_a_collision(self):
        """`ADR 1` names one decision however its file spells the number."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("1-second.md", adr_text(title="1: Do another thing"))
        self.assertIn("1-second.md shares its number with 001-first.md", self.findings()[0])

    def test_detects_a_collision_with_an_adr_the_index_hides(self):
        """A hidden ADR leaves the index but keeps its number, so the clash still stands."""
        for status in HIDDEN_STATUSES:
            with self.subTest(status=status):
                self.write(
                    "001-hidden.md",
                    adr_text(
                        status=status, title="1: Do the thing", **{STATUS_FIELDS[status]: "12"}
                    ),
                )
                self.write("001-visible.md", adr_text(title="1: Do another thing"))
                self.assertIn(
                    "001-visible.md shares its number with 001-hidden.md", self.findings()[0]
                )

    def test_rejects_a_heading_numbered_differently_from_its_filename(self):
        """Renumbering is two edits, and the index takes the number and the title from each."""
        self.write("002-second.md", adr_text(title="1: Do another thing"))
        self.assertIn(
            "002-second.md is numbered 002 by its filename and 1 by its heading; make them "
            "agree, since the index takes the number from one and the title from the other",
            self.findings(),
        )


class ReconcileTests(RepoTestCase):
    """Unit tests for ``reconcile()``: staleness is a finding without --write and never with it."""

    def test_reports_a_stale_index_without_write(self):
        """A missing or outdated index is a stale-index finding when not writing."""
        self.write("001-first.md", adr_text())
        findings = reconcile(self.repo_root, write=False)
        self.assertEqual([f.kind for f in findings], ["stale-index"])
        self.assertFalse((self.adr_dir / INDEX_FILENAME).exists())

    def test_writes_the_index_with_write(self):
        """With --write a valid corpus gets its index regenerated and no staleness reported."""
        self.write("001-first.md", adr_text())
        self.assertEqual(reconcile(self.repo_root, write=True), [])
        self.assertTrue(self.index().startswith(INDEX_HEADER))

    def test_does_not_write_while_any_finding_stands(self):
        """A dangling entry stops the write and leaves whatever index was there."""
        self.write("001-first.md", adr_text(scope="[gone/]"))
        (self.adr_dir / INDEX_FILENAME).write_text("untouched\n", encoding="utf-8")
        findings = reconcile(self.repo_root, write=True)
        self.assertEqual([f.kind for f in findings], ["dangling"])
        self.assertEqual(self.index(), "untouched\n")

    def test_is_silent_for_a_clean_current_corpus(self):
        """A valid corpus whose index is current yields no findings either way."""
        self.write("001-first.md", adr_text())
        self.manage()
        self.assertEqual(reconcile(self.repo_root, write=False), [])
        self.assertEqual(reconcile(self.repo_root, write=True), [])


class ResolveSubjectsTests(RepoTestCase):
    """Unit tests for ``resolve_subjects()``: repo-relative subjects, directories slashed.

    Shared by `binding()` here and in `backlog.py`'s own — its catalogue of edge cases
    lives here rather than in either `BindingTests`, which asserts only that one
    representative case propagates.
    """

    def test_matches_a_directory_token_with_or_without_its_slash(self):
        """A directory subject is returned trailing-slashed, with or without one on input."""
        self.write_scoped("scripts/adr/x.py")
        self.assertEqual(resolve_subjects(self.repo_root, ["scripts/adr"]), ["scripts/adr/"])
        self.assertEqual(
            resolve_subjects(self.repo_root, ["scripts/adr/x.py"]), ["scripts/adr/x.py"]
        )

    def test_an_absolute_path_inside_the_root_is_made_relative(self):
        """An absolute path, as a hook receives it, is resolved to its repo-relative form."""
        absolute = str(self.repo_root / SCOPED_FILE)
        self.assertEqual(resolve_subjects(self.repo_root, [absolute]), [SCOPED_FILE])

    def test_a_path_outside_the_root_is_dropped(self):
        """A path under no managed root contributes no subject, rather than raising."""
        self.assertEqual(resolve_subjects(self.repo_root, ["/nowhere/else.py"]), [])

    def test_a_path_through_a_symlink_leaving_the_root_is_dropped(self):
        """The link is inside the root and its target is not, and the answer follows the target.

        Without resolving, the path reads as `linked/x.py` and stays a subject; resolved,
        it is outside the root, where this corpus has no answer to give.
        """
        outside = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        (outside / "x.py").write_text("", encoding="utf-8")
        (self.repo_root / "linked").symlink_to(outside, target_is_directory=True)
        self.assertEqual(
            resolve_subjects(self.repo_root, [str(self.repo_root / "linked" / "x.py")]), []
        )

    def test_matches_any_of_several_paths(self):
        """Every resolvable path becomes its own subject, in order."""
        self.assertEqual(
            resolve_subjects(self.repo_root, ["docs/unrelated.md", SCOPED_FILE]),
            ["docs/unrelated.md", SCOPED_FILE],
        )


class BindingTests(RepoTestCase):
    """Unit tests for ``binding()``: the reverse lookup, Archived included, directories slashed."""

    def test_parses_a_hand_quoted_templated_scope_entry(self):
        """A hand-written quoted `{{ ... }}/` entry parses clean and binds a path under it."""
        entry = "{{ cookiecutter.github_project_name }}/"
        self.write_scoped(f"{entry}README.md")
        text = adr_text(scope=f'["{entry}"]')
        self.assertEqual(parse_adr(text)[3], [])
        self.write("001-first.md", text)
        self.assertEqual(
            [r.number for r in binding(self.repo_root, [f"{entry}README.md"])], ["001"]
        )

    def test_matches_a_directory_token_with_or_without_its_slash(self):
        """`scripts/adr` finds an entry `scripts/adr/`, since a directory token is slashed."""
        self.write_scoped("scripts/adr/x.py")
        self.write("001-first.md", adr_text(scope="[scripts/adr/]"))
        self.assertEqual([r.number for r in binding(self.repo_root, ["scripts/adr"])], ["001"])
        self.assertEqual(
            [r.number for r in binding(self.repo_root, ["scripts/adr/x.py"])], ["001"]
        )

    def test_orders_a_four_digit_number_after_every_three_digit_one(self):
        """The lookup lists decisions by number, so `1000` comes last rather than after `100`."""
        for number in (100, 101, 1000):
            self.write(f"{number:03d}-n{number}.md", adr_text(title=f"{number}: Do the thing"))
        self.assertEqual(
            [r.number for r in binding(self.repo_root, [SCOPED_FILE])], ["100", "101", "1000"]
        )

    def test_reports_an_archived_decision(self):
        """Archived decisions are in force, so the lookup names them."""
        self.write(
            "001-first.md",
            adr_text(status="Archived", **{"archived-because": "A comment names it."}),
        )
        self.assertEqual(
            [r.status for r in binding(self.repo_root, [SCOPED_FILE])], ["Archived"]
        )

    def test_a_path_outside_the_root_binds_nothing(self):
        """A path under no managed root is the answer "nothing binds this", not an error."""
        self.write("001-first.md", adr_text())
        self.assertEqual(binding(self.repo_root, ["/nowhere/else.py"]), [])

    def test_warns_that_an_unreadable_adr_binds_nothing(self):
        """This is the only place the lookup speaks, so a silent gap reads as 'nothing binds it'."""
        self.write("001-bad.md", adr_text(status="Draft"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(binding(self.repo_root, [SCOPED_FILE]), [])
        self.assertIn("001-bad.md could not be read, so it binds nothing here", err.getvalue())

    def test_a_directory_named_like_an_adr_binds_nothing(self):
        """The lookup opens every ADR it sees, and a directory named like one would raise."""
        self.write("001-first.md", adr_text())
        (self.adr_dir / "009-x.md").mkdir()
        self.assertEqual([r.number for r in binding(self.repo_root, [SCOPED_FILE])], ["001"])

    def test_stays_silent_for_a_path_nothing_binds(self):
        """Most files are bound by nothing, so the common case must not cry wolf."""
        self.write("001-first.md", adr_text())
        self.assertEqual(binding(self.repo_root, ["docs/unrelated.md"]), [])

    def test_omits_a_superseded_decision(self):
        """A replaced decision binds nothing, so surfacing it would be noise."""
        self.write(
            "001-superseded.md", adr_text(status="Superseded", **{"superseded-by": "12"})
        )
        self.assertEqual(binding(self.repo_root, [SCOPED_FILE]), [])

    def test_reports_every_decision_binding_the_path(self):
        """Two ADRs can bind one path, and stopping at the first would hide the second."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.assertEqual(len(binding(self.repo_root, [SCOPED_FILE])), 2)

    def test_matches_any_of_several_paths(self):
        """The hook passes every staged path at once, so one match in the set is enough."""
        self.write("001-first.md", adr_text())
        result = binding(self.repo_root, ["docs/unrelated.md", SCOPED_FILE])
        self.assertEqual([r.number for r in result], ["001"])

    def test_warns_of_a_shared_number_and_binds_only_the_first_claimant(self):
        """Two files sharing a number must not render as two decisions (ADR 029)."""
        self.write("001-first.md", adr_text(title="1: Do the thing"))
        self.write("1-second.md", adr_text(title="1: Do another thing"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = binding(self.repo_root, [SCOPED_FILE])
        self.assertEqual([r.filename for r in result], ["001-first.md"])
        self.assertIn("1-second.md shares its number with 001-first.md", err.getvalue())

    def test_warns_of_a_heading_that_disagrees_with_its_filename(self):
        """A mismatch would otherwise name a decision from one file's number and another's title (ADR 029)."""
        self.write("002-second.md", adr_text(title="1: Do another thing"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = binding(self.repo_root, [SCOPED_FILE])
        self.assertEqual(result, [])
        self.assertIn(
            "002-second.md is numbered 002 by its filename and 1 by its heading",
            err.getvalue(),
        )

    def test_a_mismatched_first_claimant_still_hides_a_later_collision(self):
        """A skipped mismatch must still claim its number, or a later file reads as first."""
        self.write("002-first.md", adr_text(title="1: Do the thing"))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = binding(self.repo_root, [SCOPED_FILE])
        self.assertEqual(result, [])
        self.assertIn("002-second.md shares its number with 002-first.md", err.getvalue())

    def test_reports_a_mismatch_and_a_collision_on_the_same_file(self):
        """Both faults are real, so neither may short-circuit the other's warning."""
        self.write("005-a.md", adr_text(title="5: Do the thing"))
        self.write("005-b.md", adr_text(title="9: Do another thing"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            result = binding(self.repo_root, [SCOPED_FILE])
        self.assertEqual([r.filename for r in result], ["005-a.md"])
        self.assertIn(
            "005-b.md is numbered 005 by its filename and 9 by its heading", err.getvalue()
        )
        self.assertIn("005-b.md shares its number with 005-a.md", err.getvalue())


class MainTests(RepoTestCase):
    """Integration tests through the entry point: exit codes and what is left on disk."""

    def test_check_exits_one_on_a_stale_index_and_writes_nothing(self):
        """`check` is CI's gate: a stale index fails it and the tree is untouched."""
        self.write("001-first.md", adr_text())
        code, _, err = self.run_main("check")
        self.assertEqual(code, 1)
        self.assertIn("stale", err)
        self.assertFalse((self.adr_dir / INDEX_FILENAME).exists())

    def test_index_writes_and_exits_zero(self):
        """`index` regenerates and reports the row count."""
        self.write("001-first.md", adr_text())
        code, out, _ = self.run_main("index")
        self.assertEqual(code, 0)
        self.assertIn("(1 entries)", out)

    def test_reconcile_prints_findings_as_json(self):
        """`reconcile` is the hooks' command and speaks JSON."""
        self.write("001-first.md", adr_text(scope="[gone/]"))
        code, out, _ = self.run_main("reconcile")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual([f["kind"] for f in payload["findings"]], ["dangling"])

    def test_for_names_the_decision_binding_a_path(self):
        """`for` prints one line per binding decision with number, status, title and path."""
        self.write("001-first.md", adr_text())
        code, out, _ = self.run_main("for", SCOPED_FILE)
        self.assertEqual(code, 0)
        self.assertEqual(out, "001 (Accepted): Do the thing — docs/adr/001-first.md\n")

    def test_for_resolves_a_relative_path_against_the_working_directory(self):
        """`for` run from a subdirectory reads a relative path as that subdirectory's.

        The scoped path is nested so the two readings differ: passed through unchanged,
        `db/models.py` matches no entry and the command reports nothing. The corpus is
        managed so the root still resolves from a subdirectory.
        """
        self.write_scoped("src/db/models.py")
        self.write("001-first.md", adr_text(scope="[src/db/]"))
        self.manage()
        code, out, _ = self.run_main("for", "db/models.py", cwd=self.repo_root / "src")
        self.assertEqual(code, 0)
        self.assertEqual(out, "001 (Accepted): Do the thing — docs/adr/001-first.md\n")

    def test_repo_root_overrides_the_working_directory(self):
        """--repo-root points every command at the given tree.

        The subject is named absolutely because a relative one would resolve against the
        working directory, which here is deliberately outside the tree.
        """
        self.write("001-first.md", adr_text())
        elsewhere = Path(self.enterContext(tempfile.TemporaryDirectory()))
        code, out, _ = self.run_main(
            "--repo-root",
            str(self.repo_root),
            "for",
            str(self.repo_root / SCOPED_FILE),
            cwd=elsewhere,
        )
        self.assertEqual(code, 0)
        self.assertIn("001", out)


class SlugifyTests(unittest.TestCase):
    """Unit tests for ``slugify()``."""

    def test_lowercases_and_hyphenates(self):
        """Spaces and punctuation collapse to single hyphens; case is lowered."""
        self.assertEqual(
            adr.slugify("Keep repo scripts stdlib-only!"), "keep-repo-scripts-stdlib-only"
        )

    def test_strips_leading_and_trailing_junk(self):
        """A title wrapped in quotes or spaces yields a clean slug."""
        self.assertEqual(adr.slugify("  'Pin the entry' "), "pin-the-entry")


class NewAdrTests(RepoTestCase):
    """Integration tests for ``new_adr()``: the file, the index, and refusal on a bad scope."""

    def test_creates_the_corpus_and_the_first_adr(self):
        """With no docs/adr at all, `new` creates it, the ADR and a managed index."""
        root = self.repo_root / "fresh"
        root.mkdir()
        (root / SCOPED_FILE).write_text("", encoding="utf-8")
        path = adr.new_adr(
            root, "Do the thing", "A summary.", [SCOPED_FILE], None, date(2026, 9, 2)
        )
        self.assertEqual(path, root / ADR_DIR / "001-do-the-thing.md")
        content = path.read_text(encoding="utf-8")
        self.assertTrue(
            content.startswith(
                "---\nstatus: Accepted\ndate: 2026-09-02\nscope: [README.md]\n"
                "summary: A summary.\n---\n\n# 001: Do the thing\n"
            )
        )
        self.assertIn("### Option 2: [Chosen option] (Accepted)", content)
        self.assertTrue(is_managed(root))

    def test_allocates_the_next_number_and_keeps_padding(self):
        """The number is one past the highest on disk, zero-padded to three."""
        self.write("007-x.md", adr_text(title="7: X"))
        path = adr.new_adr(self.repo_root, "Y", "S.", [SCOPED_FILE], None, date(2026, 9, 2))
        self.assertEqual(path.name, "008-y.md")

    def test_writes_revisit_when_and_an_empty_scope(self):
        """--revisit-when lands as a field; --no-scope writes `scope: []`."""
        path = adr.new_adr(self.repo_root, "Z", "S.", [], "A condition.", date(2026, 9, 2))
        content = path.read_text(encoding="utf-8")
        self.assertIn("\nscope: []\n", content)
        self.assertIn("\nrevisit-when: A condition.\n", content)

    def test_refuses_a_scope_naming_nothing_and_writes_nothing(self):
        """A dangling entry at scaffold time is an error, and no file is created."""
        with self.assertRaises(adr.AdrError) as caught:
            adr.new_adr(self.repo_root, "W", "S.", ["gone/"], None, date(2026, 9, 2))
        self.assertIn("gone/", str(caught.exception))
        self.assertEqual(sorted(p.name for p in self.adr_dir.iterdir()), [])

    def refuse(
        self, title: str, summary: str, scope: list[str], revisit_when: str | None = None
    ) -> str:
        """Run `new` expecting a refusal, asserting nothing was written; return the message."""
        with self.assertRaises(adr.AdrError) as caught:
            adr.new_adr(self.repo_root, title, summary, scope, revisit_when, date(2026, 9, 2))
        self.assertEqual(sorted(p.name for p in self.adr_dir.iterdir()), [])
        return str(caught.exception)

    def test_refuses_a_title_that_slugifies_to_nothing(self):
        """A title of punctuation alone would name the file `001-.md`, which nothing catches later."""
        self.assertEqual(
            self.refuse("!!!", "A summary.", [SCOPED_FILE]), "title yields an empty slug"
        )

    def test_refuses_a_summary_holding_a_line_break(self):
        """Written, the second line parses as a wrapped value and the ADR never reaches the index."""
        self.assertEqual(
            self.refuse("W", "A summary.\nAnd more.", [SCOPED_FILE]),
            "summary holds a line break; frontmatter carries a value on one line",
        )

    def test_refuses_a_revisit_trigger_holding_a_line_break(self):
        """The trigger is written as a field like the summary, and breaks the same way."""
        self.assertEqual(
            self.refuse("W", "A summary.", [SCOPED_FILE], "A condition.\nAnd another."),
            "revisit-when holds a line break; frontmatter carries a value on one line",
        )

    def test_refuses_a_carriage_return_as_a_line_break(self):
        """A lone "\\r" is a line ending too; written quoted it would decode into the index row."""
        self.assertEqual(
            self.refuse("W", "A summary.\rAnd more.", [SCOPED_FILE]),
            "summary holds a line break; frontmatter carries a value on one line",
        )

    def test_refuses_a_scope_entry_holding_a_line_break(self):
        """A break inside the list ends the field early, leaving the rest as stray frontmatter."""
        self.assertEqual(
            self.refuse("W", "A summary.", ["a\nb.py"]),
            "scope entry 'a\\nb.py' holds a line break, and the inline list would "
            "split it into entries naming nothing",
        )

    def test_new_quotes_a_summary_yaml_would_misread(self):
        """A summary YAML would misread is written quoted and reads back verbatim."""
        summary = "Use X: not Y #1"
        path = adr.new_adr(self.repo_root, "W", summary, [SCOPED_FILE], None, date(2026, 9, 2))
        content = path.read_text(encoding="utf-8")
        self.assertIn('\nsummary: "Use X: not Y #1"\n', content)
        fields, _, _, problems = parse_adr(content)
        self.assertEqual(fields[SUMMARY_FIELD], summary)
        self.assertEqual(problems, [])

    def test_new_writes_a_templated_scope_entry_for_reads_back(self):
        """A scope entry opening with `{{` is quoted, so `check` and `binding` still read it."""
        entry = "{{ cookiecutter.github_project_name }}/"
        self.write_scoped(f"{entry}README.md")
        adr.new_adr(self.repo_root, "W", "S.", [entry], None, date(2026, 9, 2))
        _, findings = inspect(self.repo_root)
        self.assertEqual(findings, [])
        bound = binding(self.repo_root, [f"{entry}README.md"])
        self.assertEqual([row.number for row in bound], ["001"])

    def test_new_accepts_a_comma_in_a_scope_entry(self):
        """A comma no longer splits the inline list, because the entry is written quoted."""
        self.write_scoped("a, b/README.md")
        path = adr.new_adr(self.repo_root, "W", "S.", ["a, b/"], None, date(2026, 9, 2))
        content = path.read_text(encoding="utf-8")
        self.assertIn('\nscope: ["a, b/"]\n', content)
        fields, _, _, problems = parse_adr(content)
        self.assertEqual(fields[SCOPE_FIELD], ["a, b/"])
        self.assertEqual(problems, [])

    def test_writes_a_summary_holding_a_line_separator_escaped(self):
        """U+2028 would split the field under YAML, so it is written escaped and reads back."""
        summary = "A\u2028b: c"
        path = adr.new_adr(self.repo_root, "W", summary, [SCOPED_FILE], None, date(2026, 9, 2))
        content = path.read_text(encoding="utf-8")
        self.assertNotIn("\u2028", content)
        self.assertEqual(parse_adr(content)[0][SUMMARY_FIELD], summary)

    def test_refuses_before_writing_a_value_the_line_would_not_read_back(self):
        """Whatever the writer fails to make round-trip is caught before the file lands."""
        with mock.patch.object(
            adr, "yaml_value", side_effect=lambda value, in_flow=False: value
        ):
            self.assertIn(
                SUMMARY_FIELD,
                self.refuse("W", "Use X: not Y", [SCOPED_FILE]),
            )

    def test_refuses_to_scaffold_beside_a_malformed_sibling(self):
        """An existing fault is caught before writing, so no new file lands beside it index-less."""
        self.write("001-broken.md", adr_text(status="Bogus"))
        with self.assertRaises(adr.AdrError) as caught:
            adr.new_adr(self.repo_root, "W", "S.", [SCOPED_FILE], None, date(2026, 9, 2))
        self.assertIn("001-broken.md", str(caught.exception))
        self.assertEqual(sorted(p.name for p in self.adr_dir.iterdir()), ["001-broken.md"])

    def test_the_template_carries_no_placeholder_frontmatter(self):
        """The rendered file's frontmatter is complete; the template's comment lines are gone."""
        path = adr.new_adr(self.repo_root, "V", "S.", [SCOPED_FILE], None, date(2026, 9, 2))
        content = path.read_text(encoding="utf-8")
        self.assertNotIn("YYYY-MM-DD", content)
        self.assertNotIn("# plus revisit-when", content)
        _, _, _, problems = adr.parse_adr(content)
        self.assertEqual(problems, [])


class MainNewTests(RepoTestCase):
    """Integration tests for `new` through the entry point."""

    def test_new_prints_the_path_and_regenerates_the_index(self):
        """`new` reports where it wrote and the index carries the row."""
        code, out, _ = self.run_main(
            "new", "Do the thing", "--summary", "A summary.", "--scope", SCOPED_FILE
        )
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), str(self.repo_root / ADR_DIR / "001-do-the-thing.md"))
        self.assertIn("| [001](001-do-the-thing.md) | Accepted | Do the thing |", self.index())

    def test_new_requires_a_scope_decision(self):
        """Neither --scope nor --no-scope is a usage error, exit 2."""
        with self.assertRaises(SystemExit) as caught:
            self.run_main("new", "T", "--summary", "S.")
        self.assertEqual(caught.exception.code, 2)


class YamlValueTests(unittest.TestCase):
    """Unit tests for ``yaml_value()``: plain where it reads back, quoted where it would not."""

    def test_yaml_value_leaves_plain_prose_plain(self):
        """Prose reads back unchanged so is written as given; a comma would split a flow entry."""
        self.assertEqual(adr.yaml_value("Ship it, then measure"), "Ship it, then measure")
        self.assertEqual(adr.yaml_value("a, b/", in_flow=True), '"a, b/"')

    def test_quotes_a_value_with_a_mapping_or_a_comment(self):
        """`: ` and ` #` each change what a reader gets, so each value is quoted."""
        for value in ("Use X: not Y", "Issue #12 closes."):
            with self.subTest(value=value):
                self.assertEqual(adr.yaml_value(value), f'"{value}"')

    def test_quotes_non_ascii_without_escaping_it(self):
        """A value needing quotes keeps its characters, so the file stays readable."""
        self.assertEqual(adr.yaml_value("Ngā: kupu"), '"Ngā: kupu"')


class YamlValueRoundTripTests(unittest.TestCase):
    """Unit tests for ``yaml_value()``: every value reads back verbatim under both loaders."""

    LOADERS = (
        (yaml.CBaseLoader, yaml.BaseLoader) if yaml.__with_libyaml__ else (yaml.BaseLoader,)
    )

    def read_back(self, loader: type, text: str) -> tuple:
        with mock.patch.object(frontmatter, "LOADER", loader):
            return frontmatter.parse_frontmatter(text)

    def assert_round_trips(self, value: str) -> None:
        """The value, written plain-or-quoted, parses back to itself in both positions."""
        for loader in self.LOADERS:
            with self.subTest(value=value, loader=loader.__name__):
                self.assertEqual(
                    self.read_back(loader, f"k: {adr.yaml_value(value)}"), ({"k": value}, [])
                )
                flow = f"k: [{adr.yaml_value(value, in_flow=True)}]"
                self.assertEqual(self.read_back(loader, flow), ({"k": [value]}, []))

    def test_round_trips_a_character_that_breaks_a_line_or_is_not_printable(self):
        """U+2028, U+2029, U+0085 and U+007F are escaped, since YAML rejects or splits on them."""
        for value in ("a\u2028b", "a\u2029b", "a\x85b", "a\x7fb"):
            self.assert_round_trips(value)

    def test_quotes_a_tab_so_either_loader_reads_it(self):
        """A plain tab loads under libyaml but fails the pure-Python loader, so it is quoted."""
        self.assertEqual(adr.yaml_value("a\tb"), '"a\\tb"')
        self.assert_round_trips("a\tb")

    def test_round_trips_values_that_open_or_close_awkwardly(self):
        """Edge whitespace, a leading `#`, an empty string and a leading `- ` survive."""
        for value in (" a", "a ", "#a", "", "- x"):
            self.assert_round_trips(value)

    def test_leaves_values_plain_that_this_reader_does_not_type(self):
        """Decision: the loader resolves no types, so `yes`, `null`, `1e3` and `~` read as text
        and stay plain; quoting them would be noise."""
        for value in ("yes", "null", "1e3", "~"):
            with self.subTest(value=value):
                self.assertEqual(adr.yaml_value(value), value)
                self.assert_round_trips(value)


class SetFieldsTests(unittest.TestCase):
    """Unit tests for ``set_fields()``: replace, append, delete, and leave the body alone."""

    def test_replaces_an_existing_field_in_place(self):
        """A field already present keeps its position and takes the new value."""
        text = adr_text()
        self.assertIn(
            "summary: A summary.\nstatus: Superseded\n---\n",
            adr.set_fields(text, {"status": "Superseded"}),
        )

    def test_appends_a_new_field_at_the_end_of_the_block(self):
        """A field not present is added as the last line before the closing marker."""
        result = adr.set_fields(adr_text(), {"superseded-by": "13"})
        self.assertIn("status: Accepted\nsuperseded-by: 13\n---\n", result)

    def test_deletes_a_field_given_none(self):
        """None removes the line."""
        result = adr.set_fields(adr_text(**{"revisit-when": "X."}), {"revisit-when": None})
        self.assertNotIn("revisit-when", result)

    def test_leaves_the_body_untouched(self):
        """Only the frontmatter changes; the body bytes are identical."""
        text = adr_text() + "\nMore body with status: words in it.\n"
        result = adr.set_fields(text, {"status": "Superseded"})
        self.assertTrue(result.endswith("\nMore body with status: words in it.\n"))

    def test_renders_a_list_as_a_flow_sequence_of_safe_entries(self):
        """A list value is written `[a, "b, c"]`, each entry quoted only where it must be."""
        result = adr.set_fields(adr_text(), {SCOPE_FIELD: ["x/", "a, b/"]})
        self.assertIn('\nscope: [x/, "a, b/"]\n', result)

    def test_replaces_a_block_sequence_field_with_its_items(self):
        """The `- item` lines belong to the key, so replacing the key drops them too."""
        text = adr_text(**{REVISIT_DISCHARGED_BY_FIELD: "\n  - 2\n  - 4"})
        result = adr.set_fields(text, {REVISIT_DISCHARGED_BY_FIELD: ["2", "4", "5"]})
        fields, _, _, problems = parse_adr(result)
        self.assertEqual(problems, [])
        self.assertEqual(fields[REVISIT_DISCHARGED_BY_FIELD], ["2", "4", "5"])
        self.assertNotIn("  - ", result)

    def test_deletes_a_block_sequence_field_with_its_items(self):
        """Deleting the key leaves no orphaned `- item` lines behind."""
        text = adr_text(scope="\n  - a/\n  - b/")
        result = adr.set_fields(text, {SCOPE_FIELD: None})
        fields, _, _, problems = parse_adr(result)
        self.assertNotIn(SCOPE_FIELD, fields)
        self.assertNotIn("  - ", result)
        self.assertEqual([p for p in problems if "continued" in p], [])

    def test_replaces_a_field_written_with_space_before_its_colon(self):
        """The parser accepts `status : Accepted`, so the editor must find that line too."""
        text = adr_text().replace("status: Accepted", "status : Accepted")
        result = adr.set_fields(text, {"status": "Superseded"})
        self.assertEqual(result.count("status"), 1)
        self.assertIn("\nstatus: Superseded\n", result)


class SupersedeTests(RepoTestCase):
    """Integration tests for ``supersede()``."""

    def setUp(self) -> None:
        super().setUp()
        self.write("001-first.md", adr_text())
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()

    def test_sets_status_and_superseded_by_and_regenerates(self):
        """The old ADR gains the pair, and the index drops it."""
        adr.supersede(self.repo_root, 1, 2)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nstatus: Superseded\n", content)
        self.assertIn("\nsuperseded-by: 2\n", content)
        self.assertNotIn("[001]", self.index())

    def test_refuses_an_unknown_number(self):
        """A number nothing on disk carries is an error naming it."""
        with self.assertRaises(adr.AdrError):
            adr.supersede(self.repo_root, 9, 2)

    def test_refuses_while_the_corpus_has_a_fault_and_writes_nothing(self):
        """A fault elsewhere is refused before the field is set, not after it is on disk."""
        self.write("003-third.md", adr_text(title="3: Third", scope="[gone/]"))
        original = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        with self.assertRaises(adr.AdrError):
            adr.supersede(self.repo_root, 1, 2)
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), original)

    def test_clears_archived_because_when_superseding_an_archived_adr(self):
        """Superseded refuses `archived-because`, so the field goes with the status change."""
        self.write(
            "003-third.md",
            adr_text(status="Archived", title="3: Third", **{"archived-because": "A comment."}),
        )
        self.manage()
        adr.supersede(self.repo_root, 3, 2)
        content = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertNotIn("archived-because", content)
        self.assertIn("\nsuperseded-by: 2\n", content)
        self.assertEqual(adr.parse_adr(content)[3], [])


class DischargeTests(RepoTestCase):
    """Integration tests for ``discharge()``."""

    def test_discharge_quotes_a_leaving_condition(self):
        """A `--leaving` condition YAML would misread is written quoted and reads back verbatim."""
        self.write("001-first.md", adr_text(**{REVISIT_WHEN_FIELD: "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        adr.discharge(self.repo_root, 1, 2, leaving="Revisit: when X")
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        fields, _, _, problems = parse_adr(content)
        self.assertEqual(fields[REVISIT_WHEN_FIELD], "Revisit: when X")
        self.assertEqual(problems, [])

    def test_discharge_refuses_before_writing_a_leaving_the_line_would_not_read_back(self):
        """A condition that would not round-trip leaves the ADR exactly as it was."""
        self.write("001-first.md", adr_text(**{REVISIT_WHEN_FIELD: "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        before = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        with (
            mock.patch.object(
                adr, "yaml_value", side_effect=lambda value, in_flow=False: value
            ),
            self.assertRaises(adr.AdrError),
        ):
            adr.discharge(self.repo_root, 1, 2, leaving="Revisit: when X")
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), before)

    def test_discharge_writes_a_leaving_with_a_line_separator_escaped(self):
        """U+2028 in `--leaving` is written escaped and reads back verbatim."""
        self.write("001-first.md", adr_text(**{REVISIT_WHEN_FIELD: "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        leaving = "B fires. C: fires."
        adr.discharge(self.repo_root, 1, 2, leaving=leaving)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertNotIn(" ", content)
        self.assertIn("\\u2028", content)
        self.assertEqual(parse_adr(content)[0][REVISIT_WHEN_FIELD], leaving)

    def test_discharge_through_a_block_sequence_leaves_a_clean_file(self):
        """A discharged-by list written as a block sequence is replaced whole, not half."""
        self.write(
            "001-first.md",
            adr_text(
                **{
                    REVISIT_WHEN_FIELD: "A fires, or B fires.",
                    REVISIT_DISCHARGED_BY_FIELD: "\n  - 3",
                }
            ),
        )
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.write("003-third.md", adr_text(title="3: Do a third thing"))
        self.manage()
        adr.discharge(self.repo_root, 1, 2, leaving="B fires.")
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        fields, _, _, problems = parse_adr(content)
        self.assertEqual(problems, [])
        self.assertEqual(fields[REVISIT_DISCHARGED_BY_FIELD], ["3", "2"])

    def test_records_the_discharge_and_empties_the_revisit_cell(self):
        """Spent wholly, revisit-when goes, the list gains the ADR, and the Revisit cell empties."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A condition."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        adr.discharge(self.repo_root, 1, 2)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nrevisit-discharged-by: [2]\n", content)
        self.assertNotIn("revisit-when", content)
        self.assertIn(
            "| [001](001-first.md) | Accepted | Do the thing | README.md | A summary. |  |",
            self.index(),
        )

    def test_leaving_keeps_the_conditions_still_live_and_appends_the_spender(self):
        """Spent in part, revisit-when becomes what is left and the cell keeps carrying it."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.write("003-third.md", adr_text(title="3: Do a third thing"))
        self.manage()
        adr.discharge(self.repo_root, 1, 2, leaving="B fires.")
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nrevisit-when: B fires.\n", content)
        self.assertIn("\nrevisit-discharged-by: [2]\n", content)
        self.assertIn(
            "| [001](001-first.md) | Accepted | Do the thing | README.md | A summary. | B fires. |",
            self.index(),
        )
        adr.discharge(self.repo_root, 1, 3)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nrevisit-discharged-by: [2, 3]\n", content)
        self.assertNotIn("revisit-when", content)

    def test_refuses_leaving_that_repeats_the_trigger_unchanged(self):
        """`--leaving` equal to the field cut nothing, so no condition was spent."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        original = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        with self.assertRaises(adr.AdrError) as caught:
            adr.discharge(self.repo_root, 1, 2, leaving=" A fires, or B fires. ")
        self.assertIn("unchanged", str(caught.exception))
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), original)

    def test_refuses_leaving_that_is_empty_or_wrapped(self):
        """A blank or multi-line `--leaving` cannot be a one-line frontmatter value."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        for leaving in (" ", "B fires,\nor C fires."):
            with self.subTest(leaving=leaving), self.assertRaises(adr.AdrError):
                adr.discharge(self.repo_root, 1, 2, leaving=leaving)

    def test_refuses_leaving_with_either_line_ending_by_name(self):
        """Both "\\n" and a lone "\\r" are refused as a line break, before anything is written."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A fires, or B fires."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        before = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        for leaving in ("B fires,\nor C fires.", "B fires,\ror C fires."):
            with self.subTest(leaving=leaving):
                with self.assertRaises(adr.AdrError) as caught:
                    adr.discharge(self.repo_root, 1, 2, leaving=leaving)
                self.assertEqual(
                    str(caught.exception),
                    "--leaving holds a line break; frontmatter carries a value on one line",
                )
                self.assertEqual(
                    (self.adr_dir / "001-first.md").read_text(encoding="utf-8"), before
                )

    def test_refuses_an_adr_that_already_spent_a_condition(self):
        """One ADR spends its conditions in one discharge; a second would list it twice."""
        self.write(
            "001-first.md",
            adr_text(**{"revisit-when": "B fires.", "revisit-discharged-by": "[2]"}),
        )
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        with self.assertRaises(adr.AdrError) as caught:
            adr.discharge(self.repo_root, 1, 2)
        self.assertIn("already spent", str(caught.exception))

    def test_refuses_where_there_is_no_trigger_to_spend(self):
        """An ADR with no revisit-when cannot be discharged, and the file is left untouched."""
        self.write("001-first.md", adr_text())
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        original = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        with self.assertRaises(adr.AdrError):
            adr.discharge(self.repo_root, 1, 2)
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), original)

    def test_refuses_while_the_corpus_has_a_fault_and_writes_nothing(self):
        """A fault elsewhere is refused before the discharge is recorded, not after."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A condition."}))
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        self.write("003-third.md", adr_text(title="3: Third", scope="[gone/]"))
        original = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        with self.assertRaises(adr.AdrError):
            adr.discharge(self.repo_root, 1, 2)
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), original)

    def test_refuses_a_superseded_adr(self):
        """A discharge on a Superseded ADR empties a cell nobody reads."""
        self.write(
            "001-first.md",
            adr_text(status="Superseded", **{"superseded-by": "2", "revisit-when": "X."}),
        )
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()
        with self.assertRaises(adr.AdrError):
            adr.discharge(self.repo_root, 1, 2)


class RenumberTests(RepoTestCase):
    """Integration tests for ``renumber()``: file, heading, peers, links, index, and the list."""

    def setUp(self) -> None:
        super().setUp()
        self.write("001-first.md", adr_text())
        self.write(
            "002-second.md",
            adr_text(title="2: Do another thing")
            + "\nSee [ADR 001][] and ADR 001 again.\n\n[ADR 001]: 001-first.md\n",
        )
        self.manage()

    def test_moves_the_file_heading_peer_links_and_index(self):
        """Every reference inside docs/adr follows the number."""
        adr.renumber(self.repo_root, 1, 3)
        self.assertFalse((self.adr_dir / "001-first.md").exists())
        moved = (self.adr_dir / "003-first.md").read_text(encoding="utf-8")
        self.assertIn("\n# 003: Do the thing\n", moved)
        peer = (self.adr_dir / "002-second.md").read_text(encoding="utf-8")
        self.assertIn("See [ADR 003][] and ADR 003 again.", peer)
        self.assertIn("[ADR 003]: 003-first.md", peer)
        self.assertIn("| [003](003-first.md)", self.index())
        self.assertNotIn("001", self.index())

    def test_moves_peer_fields_naming_the_number(self):
        """superseded-by and revisit-discharged-by follow the number as bare integers."""
        self.write(
            "003-third.md",
            adr_text(status="Superseded", title="3: Third", **{"superseded-by": "1"}),
        )
        self.manage()
        adr.renumber(self.repo_root, 1, 4)
        self.assertIn(
            "\nsuperseded-by: 4\n", (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        )

    def test_moves_the_revisit_discharged_by_peer_field(self):
        """The entry naming the old number follows the renumber; its neighbours stay put."""
        self.write(
            "003-third.md",
            adr_text(
                title="3: Third",
                **{"revisit-when": "A condition.", "revisit-discharged-by": "[2, 1]"},
            ),
        )
        self.manage()
        adr.renumber(self.repo_root, 1, 4)
        self.assertIn(
            "\nrevisit-discharged-by: [2, 4]\n",
            (self.adr_dir / "003-third.md").read_text(encoding="utf-8"),
        )

    def test_lists_citations_outside_the_corpus(self):
        """A citation elsewhere in the tree is returned for the agent, not edited."""
        self.write_scoped("src/x.py")
        (self.repo_root / "src" / "x.py").write_text(
            "# ADR 001 forbids this\n", encoding="utf-8"
        )
        _, remaining = adr.renumber(self.repo_root, 1, 3)
        self.assertEqual(remaining, ["src/x.py:1: # ADR 001 forbids this"])
        self.assertIn("ADR 001", (self.repo_root / "src" / "x.py").read_text(encoding="utf-8"))

    def test_omitting_new_appends_one_past_the_current_highest(self):
        """With no target given, the tool moves `old` to `next_number()`'s own choice."""
        resolved, _ = adr.renumber(self.repo_root, 1, None)
        self.assertEqual(resolved, 3)
        self.assertTrue((self.adr_dir / "003-first.md").exists())

    def test_omitting_new_on_the_corpus_max_still_refuses_the_gap_it_would_open(self):
        """Auto-picking gets no exemption: vacating the current max always opens a hole."""
        self.write("003-third.md", adr_text(title="3: Third"))
        self.manage()
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 3, None)
        self.assertTrue((self.adr_dir / "003-third.md").exists())

    def test_refuses_a_target_that_would_open_a_gap(self):
        """Moving onto a number past a hole is refused before any write."""
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, 5)
        self.assertTrue((self.adr_dir / "001-first.md").exists())
        self.assertFalse((self.adr_dir / "005-first.md").exists())

    def test_refuses_a_number_already_claimed(self):
        """Moving onto a number another ADR holds is refused before any write."""
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, 2)
        self.assertTrue((self.adr_dir / "001-first.md").exists())

    def test_refuses_while_the_corpus_has_a_fault_and_moves_nothing(self):
        """A fault elsewhere is refused before the move, which no rerun could undo."""
        self.write("003-third.md", adr_text(title="3: Third", scope="[gone/]"))
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, 5)
        self.assertTrue((self.adr_dir / "001-first.md").exists())

    def test_resolves_a_collision_on_old_by_moving_one_file_past_the_max(self):
        """A pre-existing collision naming `old` is the one fault `renumber` may act through."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        resolved, _ = adr.renumber(self.repo_root, 1, None)
        self.assertEqual(resolved, 3)
        self.assertTrue((self.adr_dir / "001-second.md").exists())
        self.assertTrue((self.adr_dir / "003-first.md").exists())
        _, findings = inspect(self.repo_root)
        self.assertEqual(findings, [])

    def test_a_collision_elsewhere_still_blocks_a_renumber_of_old(self):
        """The collision exemption is scoped to `old` alone; an unrelated one still refuses."""
        self.write("003-third.md", adr_text(title="3: Third"))
        self.write("3-fourth.md", adr_text(title="3: Fourth"))
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, None)
        self.assertTrue((self.adr_dir / "001-first.md").exists())

    def test_a_collision_leaves_an_undecidable_peer_citation_for_the_agent(self):
        """A bare `ADR 1` mention with no definition of its own could name either file."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write("003-third.md", adr_text(title="3: Third") + "\nSee ADR 1 for context.\n")
        _, remaining = adr.renumber(self.repo_root, 1, None)
        peer = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertIn("See ADR 1 for context.", peer)
        self.assertTrue(any("003-third.md" in line and "ADR 1" in line for line in remaining))

    def test_a_collision_reports_a_bare_citation_even_beside_a_settling_link(self):
        """A citation is never guessed safe from a link elsewhere in the same peer."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write(
            "003-third.md",
            adr_text(title="3: Third")
            + "\nSee [ADR 1][] for context.\n\n[ADR 1]: 001-second.md\n",
        )
        _, remaining = adr.renumber(self.repo_root, 1, None)
        peer = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertIn("See [ADR 1][] for context.", peer)
        self.assertTrue(any("003-third.md" in line and "ADR 1" in line for line in remaining))

    def test_a_collisions_slug_anchored_link_target_still_moves_regardless(self):
        """The one part of a citation the tool can trust — path's own slug — still moves."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write(
            "003-third.md",
            adr_text(title="3: Third")
            + "\nSee [ADR 1][] for context.\n\n[ADR 1]: 001-first.md\n",
        )
        _, remaining = adr.renumber(self.repo_root, 1, None)
        peer = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertIn("[ADR 1]: 004-first.md", peer)
        self.assertTrue(
            any(
                "003-third.md" in line and "[ADR 1]: 004-first.md" in line for line in remaining
            )
        )

    def test_renumber_refuses_to_repeat_old_back_as_new(self):
        """`renumber OLD OLD` is a no-op the tool refuses, not a silent self-delete."""
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, 1)
        self.assertTrue((self.adr_dir / "001-first.md").exists())

    def test_a_three_way_collision_refuses_rather_than_resolve_one_pair(self):
        """A number claimed by three files needs a file moved by hand first, not a guess."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write("1-third.md", adr_text(title="1: Do the thing, a third time"))
        with self.assertRaises(adr.AdrError):
            adr.renumber(self.repo_root, 1, None)
        self.assertTrue((self.adr_dir / "001-first.md").exists())

    def test_moves_a_padded_peer_field(self):
        """A hand-authored `superseded-by: 001` names the same ADR as `1` and follows it."""
        self.write(
            "003-third.md",
            adr_text(status="Superseded", title="3: Third", **{"superseded-by": "001"}),
        )
        self.manage()
        adr.renumber(self.repo_root, 1, 4)
        content = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertIn("\nsuperseded-by: 4\n", content)

    def test_a_collision_leaves_an_undecidable_peer_field_for_the_agent(self):
        """`superseded-by: 1` with no citation to anchor it could name either colliding file."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write(
            "003-third.md",
            adr_text(status="Superseded", title="3: Third", **{"superseded-by": "1"}),
        )
        _, remaining = adr.renumber(self.repo_root, 1, None)
        content = (self.adr_dir / "003-third.md").read_text(encoding="utf-8")
        self.assertIn("\nsuperseded-by: 1\n", content)
        self.assertTrue(
            any("003-third.md" in line and "superseded-by" in line for line in remaining)
        )

    def test_an_undecidable_list_valued_field_is_reported_as_written_not_as_repr(self):
        """A reported `revisit-discharged-by: [1, 2]` reads as YAML, not a Python list."""
        self.write("001-second.md", adr_text(title="1: Do the thing, again"))
        self.write(
            "003-third.md",
            adr_text(
                title="3: Third",
                **{"revisit-when": "A condition.", "revisit-discharged-by": "[1, 2]"},
            ),
        )
        _, remaining = adr.renumber(self.repo_root, 1, None)
        self.assertTrue(any("`revisit-discharged-by: [1, 2]`" in line for line in remaining))
        self.assertFalse(any("'1'" in line or "['1'" in line for line in remaining))


class MainEditTests(RepoTestCase):
    """Integration tests for `supersede`, `discharge` and `renumber` through the entry point."""

    def setUp(self) -> None:
        super().setUp()
        self.write("001-first.md", adr_text())
        self.write("002-second.md", adr_text(title="2: Do another thing"))
        self.manage()

    def test_supersede_exits_zero_and_sets_the_pair(self):
        """`supersede 1 --by 2` marks the old ADR superseded and exits 0."""
        code, _, _ = self.run_main("supersede", "1", "--by", "2")
        self.assertEqual(code, 0)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nstatus: Superseded\n", content)
        self.assertIn("\nsuperseded-by: 2\n", content)

    def test_discharge_exits_zero_and_records_the_discharge(self):
        """`discharge 1 --by 2` records the spender when a trigger is present."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A condition."}))
        self.manage()
        code, _, _ = self.run_main("discharge", "1", "--by", "2")
        self.assertEqual(code, 0)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nrevisit-discharged-by: [2]\n", content)

    def test_discharge_leaving_reaches_the_field(self):
        """`--leaving` on the command line becomes the conditions still live."""
        self.write("001-first.md", adr_text(**{"revisit-when": "A fires, or B fires."}))
        self.manage()
        code, _, _ = self.run_main("discharge", "1", "--by", "2", "--leaving", "B fires.")
        self.assertEqual(code, 0)
        content = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        self.assertIn("\nrevisit-when: B fires.\n", content)

    def test_discharge_without_a_trigger_exits_one_and_writes_nothing(self):
        """`discharge` on an ADR with no revisit-when fails and leaves the file untouched."""
        original = (self.adr_dir / "001-first.md").read_text(encoding="utf-8")
        code, _, err = self.run_main("discharge", "1", "--by", "2")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertEqual((self.adr_dir / "001-first.md").read_text(encoding="utf-8"), original)

    def test_renumber_lists_citations_outside_the_corpus(self):
        """`renumber` moves the ADR and prints citations the agent must still move by hand."""
        self.write_scoped("src/x.py")
        (self.repo_root / "src" / "x.py").write_text(
            "# ADR 001 forbids this\n", encoding="utf-8"
        )
        code, out, _ = self.run_main("renumber", "1", "3")
        self.assertEqual(code, 0)
        self.assertEqual(
            out,
            "Citations still name the old number; move each by hand:\n"
            "  src/x.py:1: # ADR 001 forbids this\n",
        )

    def test_renumber_without_new_reports_the_number_it_picked(self):
        """Omitting NEW on the command line still moves the ADR, and says where to."""
        code, out, _ = self.run_main("renumber", "1")
        self.assertEqual(code, 0)
        self.assertEqual(out, "ADR 1 is now 3\n")
        self.assertTrue((self.adr_dir / "003-first.md").exists())

    def test_renumber_onto_a_claimed_number_exits_one_and_writes_nothing(self):
        """`renumber` onto a number another ADR holds fails before any write."""
        code, _, err = self.run_main("renumber", "1", "2")
        self.assertEqual(code, 1)
        self.assertIn("Error:", err)
        self.assertTrue((self.adr_dir / "001-first.md").exists())


if __name__ == "__main__":
    unittest.main()
