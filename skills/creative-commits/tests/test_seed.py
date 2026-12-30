"""Tests for `seed.py`, entry-point level throughout — the module exposes only
`main() -> None`, so every case reaches it directly rather than a lower unit.

`EmojiSelectionTests` covers a successful git log and how `main()` picks and reports a
seed against it; `GitFailureTests` covers the two ways running or reading git can fail.
"""

import contextlib
import io
import unittest
from unittest.mock import MagicMock, patch

from seed import main


def _git_result(stdout: str, returncode: int = 0, stderr: str = "") -> MagicMock:
    """Build a subprocess.CompletedProcess-shaped mock for `subprocess.run`."""
    result = MagicMock()
    result.returncode = returncode
    result.stdout = stdout
    result.stderr = stderr
    return result


class EmojiSelectionTests(unittest.TestCase):
    """A successful git log; which emoji `main()` picks and how it reports the pick."""

    def test_normal_case(self):
        """Two emoji in recent commits; seed differs from both — exact output format."""
        out = io.StringIO()
        with (
            patch(
                "subprocess.run",
                return_value=_git_result("abc Fix bug 🧱\ndef Add feature 🌉\n"),
            ),
            patch("random.choice", return_value="🌊"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🧱 🌉\n")

    def test_retry_logic(self):
        """random.choice returns an off-limits emoji twice, then a clean pick third try."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Fix bug 🧱\n")),
            patch("random.choice", side_effect=["🧱", "🧱", "🌊"]),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🧱\n")

    def test_give_up_case(self):
        """All 3 attempts return an off-limits emoji — last pick is used as the seed anyway."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Fix bug 🧱\n")),
            patch("random.choice", return_value="🧱"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🧱  off-limits: 🧱\n")

    def test_new_repo(self):
        """No commits in git log — off-limits is absent from output entirely."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("")),
            patch("random.choice", return_value="🌊"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊\n")

    def test_multi_code_point_emoji_stay_whole(self):
        """Each emoji built from several code points is off-limits whole, never in parts."""
        # In turn: joined with a skin tone, joined pair, flag, keycap, skin tone unjoined
        used = ["🤽🏿‍♂️", "👩🏻‍🤝‍👩🏾", "🇳🇿", "1️⃣", "👋🏽"]
        log = "".join(f"abc Fix bug {emoji}\n" for emoji in used)
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result(log)),
            patch("random.choice", return_value="🌊"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), f"seed: 🌊  off-limits: {' '.join(used)}\n")

    def test_retries_a_joined_emoji_already_used(self):
        """A joined emoji in recent commits is off-limits as a pick, so main() retries."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Fix bug 🤽🏿‍♂️\n")),
            patch("random.choice", side_effect=["🤽🏿‍♂️", "🌊"]),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🤽🏿‍♂️\n")

    def test_lone_skin_tone_is_listed_without_the_space_before_it(self):
        """A skin tone alone joins the space before it, which must not reach the list."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Fix bug 🏿\n")),
            patch("random.choice", side_effect=["🏿", "🌊"]),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🏿\n")

    def test_every_spelling_rules_out_the_full_one(self):
        """An emoji used without U+FE0F is listed once, in the full spelling a pick has."""
        # In turn: bare, joined with no U+FE0F, joined with one of two, bare keycap, repeat
        used = ["🗺", "🤽🏿‍♂", "👁️‍🗨", "1⃣", "🗺️"]
        log = "".join(f"abc Fix bug {char}\n" for char in used)
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result(log)),
            patch("random.choice", side_effect=["🗺️", "👁️‍🗨️", "🌊"]),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🗺️ 🤽🏿‍♂️ 👁️‍🗨️ 1️⃣\n")

    def test_plain_text_is_not_off_limits(self):
        """Letters, digits and `#` are not emoji, so none is reported as used."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Fix bug in #150 🧱\n")),
            patch("random.choice", return_value="🌊"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: 🧱\n")

    def test_text_symbol_rules_out_its_emoji(self):
        """A text-style © is spelled as a bare ©️ is, so it counts as that emoji."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("abc Update © year\n")),
            patch("random.choice", return_value="🌊"),
            contextlib.redirect_stdout(out),
        ):
            main()

        self.assertEqual(out.getvalue(), "seed: 🌊  off-limits: ©️\n")

    def test_draws_only_fully_qualified_emoji(self):
        """Only the full spelling of an emoji can be the seed, never a bare or partial one."""
        out = io.StringIO()
        with (
            patch("subprocess.run", return_value=_git_result("")),
            patch("random.choice", return_value="🌊") as choice,
            contextlib.redirect_stdout(out),
        ):
            main()

        pool = choice.call_args.args[0]
        # In turn: fully qualified, joined, then bare, minimally qualified, lone skin tone
        candidates = ["🗺️", "🤽🏿‍♂️", "🗺", "🤽🏿‍♂", "🏿"]
        self.assertEqual([c for c in candidates if c in pool], ["🗺️", "🤽🏿‍♂️"])


class GitFailureTests(unittest.TestCase):
    """The two ways running or reading git can fail, and what each prints to stderr."""

    def test_git_nonzero_exit(self):
        """git exits non-zero — main() exits non-zero, reporting git's own stderr."""
        err = io.StringIO()
        with (
            patch(
                "subprocess.run",
                return_value=_git_result("", returncode=128, stderr="not a git repository"),
            ),
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            main()

        self.assertNotEqual(ctx.exception.code, 0)
        self.assertEqual(err.getvalue(), "git log failed: not a git repository\n")

    def test_git_subprocess_raises(self):
        """subprocess.run raises OSError (git not on PATH) — main() reports that failure."""
        err = io.StringIO()
        with (
            patch("subprocess.run", side_effect=OSError("git not found")),
            contextlib.redirect_stderr(err),
            self.assertRaises(SystemExit) as ctx,
        ):
            main()

        self.assertNotEqual(ctx.exception.code, 0)
        self.assertEqual(err.getvalue(), "Failed to run git: git not found\n")
