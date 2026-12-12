"""Tests for `check.py`: the four checks, the network helpers, and the exit codes.

Unit classes call one function directly with a fake registry or a fake `git ls-remote`,
so no test reaches the network. `MainTests` reaches the whole tool through its entry
point and covers what emerges from the composition, chiefly which exit code a run
produces. `SkillDocTests` holds `SKILL.md` to the code, per ADR 017.

The module acts on the caller's tree (ADR 024) and resolves no root: it reads each path
exactly as given. So there is no anchor to test, and `ScriptEntryPointTests` asserts
instead that a path is read as given and never against the module's own directory.
"""

import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import unittest
import unittest.mock
import urllib.error
import zipfile
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

import check

OWN_DIR = Path(__file__).resolve().parents[1]

OLD_SHA = "1" * 40
NEW_SHA = "2" * 40
TAG_OBJECT = "3" * 40
COMMIT = "4" * 40
OTHER_COMMIT = "5" * 40
BUILDER = "https://github.com/actions/runner/github-hosted"
WORKFLOW = ".github/workflows/release.yml"
PYPI_PUBLISHER = {
    "environment": "pypi",
    "kind": "GitHub",
    "repository": "Owner/Demo",
    "workflow": "release.yml",
}
BUILD_SYSTEM = '[build-system]\nrequires = ["hatchling"]\nbuild-backend = "hatchling.build"\n'
PYPI_FILES = {"demo-1.0.1-py3-none-any.whl": b"wheel", "demo-1.0.1.tar.gz": b"sdist"}
PYPI_OLD_FILES = {
    "demo-1.0.0-py3-none-any.whl": b"old wheel",
    "demo-1.0.0.tar.gz": b"old sdist",
}


def run(function: Callable[..., int], *args: object) -> tuple[int, str]:
    """Call `function` and return its result with everything it printed."""
    output = io.StringIO()
    with redirect_stdout(output):
        code = function(*args)
    return code, output.getvalue()


def pack(files: dict[str, str | bytes], prefix: str = "package/", mtime: int = 0) -> bytes:
    """A gzipped tarball holding `files` under `prefix`, as npm publishes one."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, content in sorted(files.items()):
            data = content.encode("utf-8") if isinstance(content, str) else content
            info = tarfile.TarInfo(f"{prefix}{path}")
            info.mtime = mtime
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def statement(repo: str, workflow: str, sha512: str) -> dict:
    """An SLSA v1 provenance statement whose second subject is a tarball of `sha512`.

    The first subject and the second resolved dependency are decoys, so a reader that
    takes only the first subject, or the last commit, gets the wrong answer.
    """
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "predicate": {
            "buildDefinition": {
                "externalParameters": {
                    "workflow": {
                        "path": workflow,
                        "ref": "refs/tags/v1.0.1",
                        "repository": f"https://github.com/{repo}",
                    }
                },
                "resolvedDependencies": [
                    {"digest": {"gitCommit": COMMIT}, "uri": f"git+https://github.com/{repo}"},
                    {
                        "digest": {"gitCommit": OTHER_COMMIT},
                        "uri": "git+https://github.com/x/y",
                    },
                ],
            },
            "runDetails": {"builder": {"id": BUILDER}},
        },
        "predicateType": "https://slsa.dev/provenance/v1",
        "subject": [
            {"digest": {"sha512": "0" * 128}, "name": "pkg:npm/decoy@1.0.0"},
            {"digest": {"sha512": sha512}, "name": "pkg:npm/demo@1.0.1"},
        ],
    }


def wheel(files: dict[str, str | bytes]) -> bytes:
    """A wheel holding `files`, as a zip archive with a directory entry to skip."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("demo/", "")
        for path, content in sorted(files.items()):
            archive.writestr(path, content)
    return buffer.getvalue()


def release(
    version: str, sdist: dict[str, str] | None = None, wheel_files: dict[str, str] | None = None
) -> dict:
    """An sdist and a pure-Python wheel of demo `version`, sharing a module.

    `sdist` and `wheel_files` add to or replace the files each holds.
    """
    sdist_files = {
        "PKG-INFO": f"Name: demo\nVersion: {version}\n",
        "demo/__init__.py": "VALUE = 1\n",
        "pyproject.toml": BUILD_SYSTEM,
    } | (sdist or {})
    in_wheel = {
        f"demo-{version}.dist-info/METADATA": f"Name: demo\nVersion: {version}\n",
        f"demo-{version}.dist-info/RECORD": f"demo/__init__.py,sha256={version},10\n",
        "demo/__init__.py": "VALUE = 1\n",
    } | (wheel_files or {})
    return {
        f"demo-{version}-py3-none-any.whl": wheel(in_wheel),
        f"demo-{version}.tar.gz": pack(sdist_files, prefix=f"demo-{version}/"),
    }


class FakeRegistry:
    """The npm registry's answers for releases a test adds, keyed by URL."""

    def __init__(self) -> None:
        self.json: dict[str, dict] = {}
        self.bytes: dict[str, bytes] = {}

    def add(
        self,
        name: str,
        version: str,
        files: dict[str, str | bytes],
        repo: str | None = "owner/demo",
        workflow: str = WORKFLOW,
        trusted: bool = True,
        signed_for: bytes | None = None,
    ) -> bytes:
        """Publish a release; `repo=None` publishes it with no provenance.

        `signed_for` puts another tarball's digest in the provenance, as provenance
        copied from a different release would carry.
        """
        body = pack(files)
        digest = hashlib.sha512(body)
        tarball = f"{check.REGISTRY}/{name}/-/{name}-{version}.tgz"
        dist = {
            "integrity": "sha512-" + base64.b64encode(digest.digest()).decode(),
            "tarball": tarball,
        }
        if repo is not None:
            subject = (
                hashlib.sha512(signed_for).hexdigest() if signed_for else digest.hexdigest()
            )
            dist["attestations"] = {"url": f"{check.REGISTRY}/-/npm/v1/attestations/{version}"}
            payload = json.dumps(statement(repo, workflow, subject)).encode()
            self.json[dist["attestations"]["url"]] = {
                "attestations": [
                    {
                        "bundle": {"dsseEnvelope": {"payload": "e30="}},
                        "predicateType": "https://github.com/npm/attestation/tree/main/specs/publish/v0.1",
                    },
                    {
                        "bundle": {
                            "dsseEnvelope": {"payload": base64.b64encode(payload).decode()}
                        },
                        "predicateType": "https://slsa.dev/provenance/v1",
                    },
                ]
            }
        user = (
            {"name": "demo", "trustedPublisher": {"id": "github"}}
            if trusted
            else {"name": "demo"}
        )
        self.json[check.version_url(name, version)] = {"_npmUser": user, "dist": dist}
        self.bytes[tarball] = body
        return body

    def add_pypi(
        self,
        name: str,
        version: str,
        files: dict[str, bytes],
        publisher: dict | None = PYPI_PUBLISHER,
        unattested: tuple[str, ...] = (),
        signed_for: dict[str, bytes] | None = None,
    ) -> None:
        """Publish a PyPI release whose files carry attestations from `publisher`.

        `publisher=None` publishes every file with none, and `unattested` leaves out the
        files it names. `signed_for` gives a file another file's digest in its statement,
        as an attestation copied from a different file would carry.
        """
        urls = []
        for filename, body in files.items():
            digest = hashlib.sha256(body).hexdigest()
            url = f"https://{check.PYPI_FILES_HOST}/packages/{filename}"
            urls.append({"digests": {"sha256": digest}, "filename": filename, "url": url})
            self.bytes[url] = body
            if publisher is None or filename in unattested:
                continue
            signed = hashlib.sha256((signed_for or {}).get(filename, body)).hexdigest()
            statement_ = {
                "_type": "https://in-toto.io/Statement/v1",
                "predicate": None,
                "predicateType": "https://docs.pypi.org/attestations/publish/v1",
                "subject": [
                    {"digest": {"sha256": "0" * 64}, "name": "decoy-1.0.0.tar.gz"},
                    {"digest": {"sha256": signed}, "name": filename},
                ],
            }
            encoded = base64.b64encode(json.dumps(statement_).encode()).decode()
            self.json[check.pypi_provenance_url(name, version, filename)] = {
                "attestation_bundles": [
                    {
                        "attestations": [{"envelope": {"statement": encoded}}],
                        "publisher": publisher,
                    }
                ],
                "version": 1,
            }
        self.json[check.pypi_release_url(name, version)] = {"urls": urls}

    def attestations(self, name: str, version: str) -> dict:
        """The attestation bundle served for a release, for a test to break."""
        return self.json[
            self.json[check.version_url(name, version)]["dist"]["attestations"]["url"]
        ]

    def replace_tarball(self, name: str, version: str, body: bytes) -> None:
        """Serve `body` as a release's tarball without changing its recorded digest."""
        self.bytes[self.json[check.version_url(name, version)]["dist"]["tarball"]] = body

    def get_json(self, url: str) -> dict:
        """The JSON answer for `url`, failing as a 404 would for one it lacks."""
        if url not in self.json:
            raise check.NotFound(f"no such URL {url}")
        return self.json[url]

    def get_bytes(self, url: str, max_bytes: int) -> bytes:
        """The body served at `url`, failing as the network would for one it lacks."""
        if url not in self.bytes:
            raise check.CheckError(f"no such URL {url}")
        return self.bytes[url]


def fake_ls_remote(
    tags: dict[tuple[str, str], dict[str, str]], calls: list | None = None
) -> check.LsRemote:
    """A `git ls-remote` stand-in answering from `tags`, recording each call in `calls`."""

    def lookup(repo: str, tag: str) -> dict[str, str]:
        if calls is not None:
            calls.append((repo, tag))
        return tags.get((repo, tag), {})

    return lookup


class TempDirTestCase(unittest.TestCase):
    """A temporary directory living for one test."""

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.root = Path(self._tmp.name).resolve()

    def tearDown(self) -> None:
        self._tmp.cleanup()


class VersionUrlTests(unittest.TestCase):
    """Unit: `version_url`, the registry address of one version's metadata."""

    def test_escapes_a_scoped_name(self):
        """A scoped name keeps its `@` and escapes its `/`, as the registry expects."""
        self.assertEqual(
            check.version_url("@scope/pkg", "1.0.0"),
            "https://registry.npmjs.org/@scope%2Fpkg/1.0.0",
        )


class SplitSpecTests(unittest.TestCase):
    """Unit: `split_spec`, `NAME@VERSION` into its parts."""

    def test_splits_a_scoped_spec(self):
        """A scoped name keeps its leading `@`; the version is after the last one."""
        self.assertEqual(check.split_spec("@scope/pkg@1.2.3"), ("@scope/pkg", "1.2.3"))

    def test_refuses_a_scoped_name_with_no_version(self):
        """`@scope/pkg` alone splits at its own `@` and leaves no name."""
        with self.assertRaises(check.UsageError):
            check.split_spec("@scope/pkg")

    def test_refuses_a_scope_with_no_package(self):
        """`@scope@1.0` names a scope, not a package."""
        with self.assertRaises(check.UsageError):
            check.split_spec("@scope@1.0")

    def test_refuses_an_empty_version(self):
        """`name@` gives no version."""
        with self.assertRaises(check.UsageError):
            check.split_spec("name@")


class IntegrityHexTests(unittest.TestCase):
    """Unit: `integrity_hex`, the registry's sha512 for a tarball."""

    def test_refuses_an_integrity_that_is_not_sha512(self):
        """An older sha1 integrity gives nothing to compare provenance with."""
        with self.assertRaisesRegex(check.CheckError, "no sha512 integrity"):
            check.integrity_hex({"dist": {"integrity": "sha1-AAAA"}})

    def test_refuses_an_integrity_that_is_not_base64(self):
        """A malformed value fails the check rather than crashing it."""
        with self.assertRaisesRegex(check.CheckError, "is not base64"):
            # Lenient decoding would drop the `*` and read the rest as valid.
            check.integrity_hex({"dist": {"integrity": "sha512-QUFB*QUFB"}})


class RegistryUrlTests(unittest.TestCase):
    """Unit: `registry_url`, refusing an address off the npm registry."""

    def test_refuses_another_host(self):
        """A host that only starts with the registry's name is refused."""
        with self.assertRaisesRegex(check.CheckError, f"is not on {check.REGISTRY_HOST}"):
            check.registry_url("https://registry.npmjs.org.example.com/pkg.tgz")

    def test_refuses_plain_http(self):
        """The registry's own host over plain HTTP is refused too."""
        with self.assertRaisesRegex(check.CheckError, f"is not on {check.REGISTRY_HOST}"):
            check.registry_url("http://registry.npmjs.org/pkg.tgz")


class NormaliseRepoTests(unittest.TestCase):
    """Unit: `normalise_repo`, one repository however a URL spells it."""

    def test_reduces_every_form_to_owner_and_repo(self):
        """Each form a GitHub repository takes comes out as `owner/repo`."""
        forms = [
            "Owner/Repo",
            "https://github.com/Owner/Repo",
            "git+https://GitHub.com/Owner/Repo.git/",
            "git+ssh://git@github.com/Owner/Repo.git",
            "git@github.com:Owner/Repo.git",
            "github:Owner/Repo",
        ]
        self.assertEqual(
            [check.normalise_repo(form) for form in forms], ["owner/repo"] * len(forms)
        )


class FetchBytesTests(TempDirTestCase):
    """Unit: `fetch_bytes`, against local `file:` URLs."""

    def url(self, content: bytes) -> str:
        path = self.root / "body"
        path.write_bytes(content)
        return path.as_uri()

    def test_refuses_a_body_over_the_limit(self):
        """A body one byte over `max_bytes` is refused rather than read."""
        with self.assertRaisesRegex(check.CheckError, "larger than 4 bytes"):
            check.fetch_bytes(self.url(b"12345"), 4)

    def test_reads_a_body_at_the_limit(self):
        """A body exactly `max_bytes` long is read whole."""
        self.assertEqual(check.fetch_bytes(self.url(b"1234"), 4), b"1234")


class FetchJsonTests(TempDirTestCase):
    """Unit: `fetch_json`, against a local `file:` URL."""

    def test_refuses_a_body_that_is_not_json(self):
        """A body that does not parse stops the check."""
        path = self.root / "body"
        path.write_bytes(b"<html>")
        with self.assertRaisesRegex(check.CheckError, "could not read"):
            check.fetch_json(path.as_uri())

    def http_error(self, code: int) -> Exception:
        """What `fetch_json` raises when the server answers `code`."""
        error = urllib.error.HTTPError("https://pypi.org/x", code, "status", {}, None)
        with (
            unittest.mock.patch("urllib.request.urlopen", side_effect=error),
            self.assertRaises(check.CheckError) as raised,
        ):
            check.fetch_json("https://pypi.org/x")
        return raised.exception

    def test_tells_a_404_apart(self):
        """A 404 raises `NotFound`, which a caller can take to mean "there is none"."""
        error = self.http_error(404)
        self.assertEqual(
            (type(error), str(error)), (check.NotFound, "no such URL https://pypi.org/x")
        )

    def test_fails_any_other_http_error(self):
        """A 500 stops the check as a failure, never as a missing document."""
        self.assertEqual(type(self.http_error(500)), check.CheckError)


class ParseLsRemoteTests(unittest.TestCase):
    """Unit: `parse_ls_remote`, reading `git ls-remote` output."""

    def test_maps_each_ref_to_its_object(self):
        """An annotated tag's two lines map to the tag object and the peeled commit."""
        output = f"{TAG_OBJECT}\trefs/tags/v1\n{COMMIT}\trefs/tags/v1^{{}}\n"
        self.assertEqual(
            check.parse_ls_remote(output),
            {"refs/tags/v1": TAG_OBJECT, "refs/tags/v1^{}": COMMIT},
        )


class LsRemoteTests(unittest.TestCase):
    """Unit: `ls_remote`, with `subprocess.run` replaced so nothing reaches github.com."""

    def call(
        self, returncode: int, stdout: str = "", stderr: str = ""
    ) -> tuple[object, unittest.mock._Call, str | None]:
        """Run `ls_remote` once; return its result, the call it made, and the prompt setting.

        The setting is read inside the patch, since the call holds `os.environ` itself when
        the code passes it through, and the patch restores the real one on exit.
        """
        completed = subprocess.CompletedProcess([], returncode, stdout, stderr)
        # The developer's own environment may already set the variable under test.
        environ = {k: v for k, v in os.environ.items() if k != "GIT_TERMINAL_PROMPT"}
        with (
            unittest.mock.patch.dict(os.environ, environ, clear=True),
            unittest.mock.patch("check.subprocess.run", return_value=completed) as fake,
        ):
            try:
                result = check.ls_remote("owner/action", "v1")
            except check.CheckError as exc:
                result = exc
            prompt = fake.call_args.kwargs["env"].get("GIT_TERMINAL_PROMPT")
        return result, fake.call_args, prompt

    def test_asks_for_the_tag_and_its_peeled_form_without_prompting(self):
        """It asks for both refs, cannot prompt, and returns the parsed refs."""
        result, call, prompt = self.call(0, f"{COMMIT}\trefs/tags/v1\n")
        self.assertEqual(
            (
                result,
                call.args[0],
                prompt,
                call.kwargs["stdin"],
            ),
            (
                {"refs/tags/v1": COMMIT},
                [
                    "git",
                    "ls-remote",
                    "https://github.com/owner/action",
                    "refs/tags/v1",
                    "refs/tags/v1^{}",
                ],
                "0",
                subprocess.DEVNULL,
            ),
        )

    def test_fails_when_git_does(self):
        """A non-zero exit fails the check with git's own message."""
        result, _, _ = self.call(128, stderr="fatal: repository not found\n")
        self.assertEqual(
            str(result),
            "git ls-remote https://github.com/owner/action failed: fatal: repository not found",
        )


class FindPinsTests(unittest.TestCase):
    """Unit: `find_pins`, reading `uses:` lines out of a workflow."""

    def test_reads_every_remote_pin(self):
        """Two pins, one with a `tag=` comment and one a subpath, both read in full."""
        text = (
            "steps:\n"
            f"  - uses: actions/checkout@{OLD_SHA} # v4.2.0\n"
            f"  - uses: github/codeql-action/init@{NEW_SHA} # tag=v3.1.0\n"
        )
        self.assertEqual(
            check.find_pins("ci.yml", text),
            [
                check.Pin("ci.yml", 2, "actions/checkout", OLD_SHA, "v4.2.0"),
                check.Pin("ci.yml", 3, "github/codeql-action", NEW_SHA, "v3.1.0"),
            ],
        )

    def test_skips_local_and_docker_actions(self):
        """Local and Docker actions name no upstream tag, so they are not pins."""
        text = "  - uses: ./.github/actions/setup\n  - uses: docker://alpine:3.20\n"
        self.assertEqual(check.find_pins("ci.yml", text), [])

    def test_reads_a_pin_with_no_comment(self):
        """A pin without a version comment is still found, with no comment recorded."""
        text = f"    uses: 'actions/setup-node@{OLD_SHA}'\n"
        self.assertEqual(
            check.find_pins("action.yml", text),
            [check.Pin("action.yml", 1, "actions/setup-node", OLD_SHA, None)],
        )


class TagCommitTests(unittest.TestCase):
    """Unit: `tag_commit`, choosing the commit an annotated or lightweight tag names."""

    def test_prefers_the_peeled_commit(self):
        """An annotated tag names a tag object; only its peeled line names the commit."""
        refs = {"refs/tags/v1": TAG_OBJECT, "refs/tags/v1^{}": COMMIT}
        self.assertEqual(check.tag_commit(refs, "v1"), COMMIT)

    def test_falls_back_to_a_lightweight_tag(self):
        """A lightweight tag has no peeled line and names the commit itself."""
        self.assertEqual(check.tag_commit({"refs/tags/v1": COMMIT}, "v1"), COMMIT)


class CheckPinTests(unittest.TestCase):
    """Unit: `check_pin`, one pin against what upstream says its tag points at."""

    def pin(self, ref: str = OLD_SHA, comment: str | None = "v1") -> check.Pin:
        return check.Pin("ci.yml", 7, "owner/action", ref, comment)

    def test_passes_a_matching_pin(self):
        """A digest equal to the tag's peeled commit passes."""
        lookup = fake_ls_remote(
            {("owner/action", "v1"): {"refs/tags/v1": TAG_OBJECT, "refs/tags/v1^{}": OLD_SHA}}
        )
        self.assertEqual(
            check.check_pin(self.pin(), lookup),
            (True, "✅ ci.yml:7 owner/action v1: 111111111111 matches the tag"),
        )

    def test_fails_a_moved_tag(self):
        """A digest the tag no longer points at fails, naming both commits."""
        lookup = fake_ls_remote({("owner/action", "v1"): {"refs/tags/v1": NEW_SHA}})
        self.assertEqual(
            check.check_pin(self.pin(), lookup),
            (
                False,
                "❌ ci.yml:7 owner/action v1: pinned 111111111111, but the tag points at 222222222222",
            ),
        )

    def test_fails_a_missing_tag(self):
        """A tag upstream does not have fails."""
        self.assertEqual(
            check.check_pin(self.pin(), fake_ls_remote({})),
            (False, "❌ ci.yml:7 owner/action v1: no such tag upstream"),
        )

    def test_fails_a_pin_with_no_comment(self):
        """With no version comment there is no tag to check against, and it fails."""
        self.assertEqual(
            check.check_pin(self.pin(comment=None), fake_ls_remote({})),
            (
                False,
                "❌ ci.yml:7 owner/action@111111111111: no version comment to check it against",
            ),
        )

    def test_fails_a_tag_ref_without_asking_upstream(self):
        """A ref that is a tag, not a digest, fails, and upstream is never asked."""
        calls = []
        result = check.check_pin(self.pin(ref="v1"), fake_ls_remote({}, calls))
        self.assertEqual(
            (result, calls),
            ((False, "❌ ci.yml:7 owner/action@v1: not pinned to a commit digest"), []),
        )


class RunDigestsTests(TempDirTestCase):
    """Unit: `run_digests` over real files in a temporary directory."""

    def write(self, name: str, text: str) -> str:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_passes_two_files_of_matching_pins(self):
        """Every pin in two files matches, so it exits clean and says so."""
        first = self.write("a.yml", f"- uses: owner/one@{OLD_SHA} # v1\n")
        second = self.write("b.yml", f"- uses: owner/two@{NEW_SHA} # v2\n")
        lookup = fake_ls_remote(
            {
                ("owner/one", "v1"): {"refs/tags/v1": OLD_SHA},
                ("owner/two", "v2"): {"refs/tags/v2": NEW_SHA},
            }
        )
        self.assertEqual(
            run(check.run_digests, [first, second], lookup),
            (
                check.EXIT_CLEAN,
                (
                    f"✅ {first}:1 owner/one v1: 111111111111 matches the tag\n"
                    f"✅ {second}:1 owner/two v2: 222222222222 matches the tag\n"
                    "2 of 2 pins match their tags\n"
                ),
            ),
        )

    def test_reports_findings_after_a_passing_pin(self):
        """A failing pin after a passing one is still checked, and the count says one."""
        path = self.write(
            "ci.yml",
            f"- uses: owner/one@{OLD_SHA} # v1\n- uses: owner/two@{OLD_SHA} # v2\n",
        )
        lookup = fake_ls_remote(
            {
                ("owner/one", "v1"): {"refs/tags/v1": OLD_SHA},
                ("owner/two", "v2"): {"refs/tags/v2": NEW_SHA},
            }
        )
        self.assertEqual(
            run(check.run_digests, [path], lookup),
            (
                check.EXIT_FINDINGS,
                (
                    f"✅ {path}:1 owner/one v1: 111111111111 matches the tag\n"
                    f"❌ {path}:2 owner/two v2: pinned 111111111111, but the tag points at "
                    "222222222222\n"
                    "1 of 2 pins match their tags\n"
                ),
            ),
        )

    def test_asks_upstream_once_per_repository_and_tag(self):
        """Two pins of one tag cost one lookup; a second tag of that repository costs one more."""
        path = self.write(
            "ci.yml",
            f"- uses: owner/one@{OLD_SHA} # v1\n"
            f"- uses: owner/one@{OLD_SHA} # v1\n"
            f"- uses: owner/one@{NEW_SHA} # v2\n",
        )
        calls = []
        lookup = fake_ls_remote(
            {
                ("owner/one", "v1"): {"refs/tags/v1": OLD_SHA},
                ("owner/one", "v2"): {"refs/tags/v2": NEW_SHA},
            },
            calls,
        )
        code, output = run(check.run_digests, [path], lookup)
        self.assertEqual(
            (code, output.splitlines()[-1], calls),
            (
                check.EXIT_CLEAN,
                "3 of 3 pins match their tags",
                [("owner/one", "v1"), ("owner/one", "v2")],
            ),
        )

    def test_says_when_there_are_no_pins(self):
        """A file with no pins passes, saying it found none rather than nothing."""
        path = self.write("ci.yml", "on: push\n")
        self.assertEqual(
            run(check.run_digests, [path], fake_ls_remote({})),
            (check.EXIT_CLEAN, "⏭️ no action pins found in 1 file(s)\n"),
        )

    def test_fails_a_missing_file(self):
        """A path that is not there stops the run rather than passing it."""
        with self.assertRaisesRegex(check.CheckError, "could not read"):
            run(check.run_digests, [str(self.root / "missing.yml")], fake_ls_remote({}))


class RunProvenanceTests(unittest.TestCase):
    """Unit: `run_provenance` against a fake registry."""

    def setUp(self) -> None:
        self.registry = FakeRegistry()

    def provenance(
        self,
        spec: str,
        repo: str | None = None,
        workflow: str | None = None,
        previous: str | None = None,
    ) -> tuple[int, str]:
        return run(check.run_provenance, spec, repo, workflow, previous, self.registry.get_json)

    def described(self, version: str, publisher: str = "trusted publishing") -> str:
        """The lines `describe` prints for a release the fake registry published."""
        return (
            f"demo@{version}: published by {publisher}\n"
            f"  repository owner/demo, workflow {WORKFLOW}\n"
            f"  ref refs/tags/v1.0.1, commit {COMMIT}\n"
            f"  builder {BUILDER}\n"
        )

    def test_passes_a_release_matching_the_previous_one(self):
        """Same repository, workflow and publisher as before: clean, with both described."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1")
                + self.described("1.0.0")
                + "✅ demo@1.0.1's provenance is for its own tarball and matches 1.0.0's source\n",
            ),
        )

    def test_passes_against_an_expected_source(self):
        """`--repo` and `--workflow` alone give a source to compare, case aside."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"}, trusted=False)
        self.assertEqual(
            self.provenance("demo@1.0.1", repo="Owner/Demo", workflow=WORKFLOW),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1", publisher="a token")
                + "✅ demo@1.0.1's provenance is for its own tarball and matches --repo and "
                "--workflow\n",
            ),
        )

    def test_reports_every_change_from_the_previous_release(self):
        """Repository, workflow and publisher all changed: one finding each."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add(
            "demo",
            "1.0.1",
            {"index.js": "b"},
            repo="stranger/demo",
            workflow="x.yml",
            trusted=False,
        )
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_FINDINGS,
                (
                    "demo@1.0.1: published by a token\n"
                    "  repository stranger/demo, workflow x.yml\n"
                    f"  ref refs/tags/v1.0.1, commit {COMMIT}\n"
                    f"  builder {BUILDER}\n"
                )
                + self.described("1.0.0")
                + (
                    "❌ repository changed from owner/demo to stranger/demo\n"
                    f"❌ workflow changed from {WORKFLOW} to x.yml\n"
                    "❌ 1.0.0 used trusted publishing and 1.0.1 does not\n"
                ),
            ),
        )

    def test_reports_a_source_other_than_expected(self):
        """Provenance from another repository and workflow than `--repo` and `--workflow`."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        self.assertEqual(
            self.provenance("demo@1.0.1", repo="owner/other", workflow="publish.yml"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + (
                    "❌ built from owner/demo, not owner/other\n"
                    f"❌ built by {WORKFLOW}, not publish.yml\n"
                ),
            ),
        )

    def test_reports_provenance_for_another_tarball(self):
        """A statement whose subjects are other tarballs does not vouch for this one."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"}, signed_for=b"another tarball")
        self.assertEqual(
            self.provenance("demo@1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1") + "❌ demo@1.0.1's provenance is for another tarball\n",
            ),
        )

    def test_warns_about_the_previous_release_without_failing_this_one(self):
        """A gap in the old release's provenance is a warning, not a finding on the new one."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"}, signed_for=b"another tarball")
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1")
                + self.described("1.0.0")
                + "⚠️ demo@1.0.0's provenance is for another tarball\n"
                + "✅ demo@1.0.1's provenance is for its own tarball and matches 1.0.0's source\n",
            ),
        )

    def test_reports_a_release_with_no_provenance(self):
        """No provenance after a release that had it: one finding, not one per missing field."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add("demo", "1.0.1", {"index.js": "b"}, repo=None, trusted=False)
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_FINDINGS,
                "demo@1.0.1: no SLSA provenance\n"
                + self.described("1.0.0")
                + (
                    "❌ demo@1.0.1 carries no provenance\n"
                    "❌ 1.0.0 used trusted publishing and 1.0.1 does not\n"
                ),
            ),
        )

    def test_reports_no_provenance_against_a_named_source(self):
        """With `--repo` named, a release with no provenance has nothing to match it."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"}, repo=None)
        self.assertEqual(
            self.provenance("demo@1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                "demo@1.0.1: no SLSA provenance\n❌ demo@1.0.1 carries no provenance\n",
            ),
        )

    def test_warns_when_neither_release_has_provenance(self):
        """Two releases without provenance leave nothing to compare: a warning, not a finding."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"}, repo=None, trusted=False)
        self.registry.add("demo", "1.0.1", {"index.js": "b"}, repo=None, trusted=False)
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                (
                    "demo@1.0.1: no SLSA provenance\n"
                    "demo@1.0.0: no SLSA provenance\n"
                    "⚠️ neither 1.0.1 nor 1.0.0 carries provenance, so there is none to compare\n"
                ),
            ),
        )

    def test_says_when_the_previous_release_gives_no_source_to_compare(self):
        """New provenance after none: it matches its tarball, and its source goes unchecked."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"}, repo=None, trusted=False)
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        self.assertEqual(
            self.provenance("demo@1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1")
                + "demo@1.0.0: no SLSA provenance\n"
                + "⚠️ 1.0.0 carries no provenance, so 1.0.1's source is not compared with it\n"
                + "✅ demo@1.0.1's provenance is for its own tarball\n",
            ),
        )

    def test_reports_attestations_without_slsa_provenance(self):
        """Attestations with no SLSA statement among them name no source."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        del self.registry.attestations("demo", "1.0.1")["attestations"][1]
        self.assertEqual(
            self.provenance("demo@1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                (
                    "demo@1.0.1: no SLSA provenance\n"
                    "❌ demo@1.0.1 has attestations but no SLSA provenance\n"
                ),
            ),
        )

    def test_fails_a_malformed_statement(self):
        """A statement that is not base64 fails the check rather than crashing it."""
        self.registry.add("demo", "1.0.1", {"index.js": "b"})
        attestation = self.registry.attestations("demo", "1.0.1")["attestations"][1]
        attestation["bundle"]["dsseEnvelope"]["payload"] = "not*base64"
        with self.assertRaisesRegex(check.CheckError, "could not read the provenance"):
            self.provenance("demo@1.0.1", repo="owner/demo")

    def test_refuses_a_run_with_nothing_to_compare(self):
        """Neither `--repo` nor `--previous` leaves no expected source: a usage error."""
        with self.assertRaises(check.UsageError):
            self.provenance("demo@1.0.1")


class SplitPypiSpecTests(unittest.TestCase):
    """Unit: `split_pypi_spec`, reading `NAME==VERSION`."""

    def test_splits_a_spec(self):
        """Name and version come apart at the `==`, the name's punctuation kept."""
        self.assertEqual(check.split_pypi_spec("Demo_Pkg.x==1.0.1"), ("Demo_Pkg.x", "1.0.1"))

    def test_refuses_what_is_not_a_spec(self):
        """No `==`, no name, no version, a third `=`, or a name PEP 508 forbids is usage."""
        for spec in ("demo", "demo@1.0.1", "==1.0.1", "demo==", "demo===1.0.1", "-demo==1"):
            with self.subTest(spec=spec), self.assertRaises(check.UsageError):
                check.split_pypi_spec(spec)


class PypiUrlTests(unittest.TestCase):
    """Unit: the PyPI URLs, built from a normalised name and quoted parts."""

    def test_normalises_the_project_name(self):
        """Every run of `-`, `_` and `.` becomes one hyphen, in lower case (PEP 503)."""
        self.assertEqual(
            check.pypi_release_url("Demo__Pkg.x", "1.0.1"),
            "https://pypi.org/pypi/demo-pkg-x/1.0.1/json",
        )

    def test_quotes_each_part_of_a_provenance_url(self):
        """A `/` in a filename can't move the request to another path."""
        self.assertEqual(
            check.pypi_provenance_url("demo", "1.0.1", "../x.tar.gz"),
            "https://pypi.org/integrity/demo/1.0.1/..%2Fx.tar.gz/provenance",
        )


class RunPypiProvenanceTests(unittest.TestCase):
    """Unit: `run_pypi_provenance` against a fake PyPI."""

    def setUp(self) -> None:
        self.registry = FakeRegistry()

    def provenance(
        self,
        spec: str,
        repo: str | None = None,
        workflow: str | None = None,
        previous: str | None = None,
    ) -> tuple[int, str]:
        return run(
            check.run_pypi_provenance, spec, repo, workflow, previous, self.registry.get_json
        )

    def described(
        self,
        version: str,
        repo: str = "owner/demo",
        workflow: str = "release.yml",
        environment: str = "pypi",
        kind: str = "GitHub",
    ) -> str:
        """The lines `describe_pypi` prints for a release with attestations."""
        return (
            f"demo=={version}: published by trusted publishing from {kind}\n"
            f"  repository {repo}, workflow {workflow}\n"
            f"  environment {environment}\n"
        )

    def test_passes_a_release_matching_the_previous_one(self):
        """Every file attested from the same source as before: clean, with both described."""
        self.registry.add_pypi("demo", "1.0.0", PYPI_OLD_FILES)
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES)
        self.assertEqual(
            self.provenance("demo==1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1")
                + self.described("1.0.0")
                + "✅ demo==1.0.1's provenance is for its own files and matches 1.0.0's source\n",
            ),
        )

    def test_passes_against_an_expected_source(self):
        """`--repo` and `--workflow` alone give a source to compare, case aside."""
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES)
        self.assertEqual(
            self.provenance(
                "demo==1.0.1", repo="https://github.com/OWNER/demo", workflow="release.yml"
            ),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1")
                + "✅ demo==1.0.1's provenance is for its own files and matches --repo and "
                "--workflow\n",
            ),
        )

    def test_reports_a_changed_source(self):
        """Repository and workflow both changed from the previous release: one finding each."""
        self.registry.add_pypi("demo", "1.0.0", PYPI_OLD_FILES)
        stranger = PYPI_PUBLISHER | {"repository": "stranger/demo", "workflow": "x.yml"}
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=stranger)
        self.assertEqual(
            self.provenance("demo==1.0.1", previous="1.0.0"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1", repo="stranger/demo", workflow="x.yml")
                + self.described("1.0.0")
                + "❌ repository changed from owner/demo to stranger/demo\n"
                "❌ workflow changed from release.yml to x.yml\n",
            ),
        )

    def test_reports_a_source_other_than_the_expected_one(self):
        """A repository and workflow other than `--repo` and `--workflow`: one finding each."""
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES)
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="other/demo", workflow="publish.yml"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1") + "❌ built from owner/demo, not other/demo\n"
                "❌ built by release.yml, not publish.yml\n",
            ),
        )

    def test_reports_an_attestation_for_another_file(self):
        """A file whose statement names another file's digest, as a copied one would."""
        self.registry.add_pypi(
            "demo", "1.0.1", PYPI_FILES, signed_for={"demo-1.0.1.tar.gz": b"other"}
        )
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + "❌ demo-1.0.1.tar.gz's attestation is for another file\n",
            ),
        )

    def test_reports_an_unattested_file_beside_attested_ones(self):
        """A release whose wheel is attested and whose sdist is not."""
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, unattested=("demo-1.0.1.tar.gz",))
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + "❌ demo==1.0.1 has unattested files beside attested ones: "
                "demo-1.0.1.tar.gz\n",
            ),
        )

    def test_counts_an_empty_bundle_list_as_unattested(self):
        """PyPI answering with no bundles for a file is the same as no attestations."""
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES)
        url = check.pypi_provenance_url("demo", "1.0.1", "demo-1.0.1.tar.gz")
        self.registry.json[url]["attestation_bundles"] = []
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + "❌ demo==1.0.1 has unattested files beside attested ones: "
                "demo-1.0.1.tar.gz\n",
            ),
        )

    def test_reports_an_attestation_naming_another_file(self):
        """The right digest under another file's name is still not this file's attestation."""
        self.registry.add_pypi("demo", "1.0.1", {"demo-1.0.1.tar.gz": b"sdist"})
        url = check.pypi_provenance_url("demo", "1.0.1", "demo-1.0.1.tar.gz")
        envelope = self.registry.json[url]["attestation_bundles"][0]["attestations"][0][
            "envelope"
        ]
        renamed = base64.b64decode(envelope["statement"]).replace(
            b'"demo-1.0.1.tar.gz"', b'"evil-1.0.1.tar.gz"'
        )
        envelope["statement"] = base64.b64encode(renamed).decode()
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + "❌ demo-1.0.1.tar.gz's attestation is for another file\n",
            ),
        )

    def test_reports_files_from_more_than_one_publisher(self):
        """Two files of one release published from different repositories."""
        self.registry.add_pypi("demo", "1.0.1", {"demo-1.0.1.tar.gz": b"sdist"})
        sdist = self.registry.json[
            check.pypi_provenance_url("demo", "1.0.1", "demo-1.0.1.tar.gz")
        ]
        self.registry.add_pypi(
            "demo",
            "1.0.1",
            {"demo-1.0.1-py3-none-any.whl": b"wheel", "demo-1.0.1.tar.gz": b"sdist"},
            publisher=PYPI_PUBLISHER | {"repository": "stranger/demo"},
        )
        self.registry.json[check.pypi_provenance_url("demo", "1.0.1", "demo-1.0.1.tar.gz")] = (
            sdist
        )
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                self.described("1.0.1")
                + "❌ demo==1.0.1's files came from more than one publisher: "
                "GitHub owner/demo release.yml; GitHub stranger/demo release.yml\n",
            ),
        )

    def test_reports_a_release_with_no_attestations_against_a_source(self):
        """With `--repo` named, a release with no attestations is a finding."""
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=None)
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="owner/demo"),
            (
                check.EXIT_FINDINGS,
                "demo==1.0.1: no attestations\n❌ demo==1.0.1 carries no provenance\n",
            ),
        )

    def test_reports_attestations_dropped_since_the_previous_release(self):
        """The previous release was attested and this one is not: the hijack signal."""
        self.registry.add_pypi("demo", "1.0.0", PYPI_OLD_FILES)
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=None)
        self.assertEqual(
            self.provenance("demo==1.0.1", previous="1.0.0"),
            (
                check.EXIT_FINDINGS,
                "demo==1.0.1: no attestations\n"
                + self.described("1.0.0")
                + "❌ demo==1.0.1 carries no provenance\n",
            ),
        )

    def test_warns_when_neither_release_is_attested(self):
        """No attestations on either side: a ⚠️ and a clean exit, as with npm."""
        self.registry.add_pypi("demo", "1.0.0", PYPI_OLD_FILES, publisher=None)
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=None)
        self.assertEqual(
            self.provenance("demo==1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                (
                    "demo==1.0.1: no attestations\ndemo==1.0.0: no attestations\n"
                    "⚠️ neither 1.0.1 nor 1.0.0 carries provenance, so there is none to compare\n"
                ),
            ),
        )

    def test_warns_when_only_the_new_release_is_attested(self):
        """A release that gained attestations is not compared with one that had none."""
        self.registry.add_pypi("demo", "1.0.0", PYPI_OLD_FILES, publisher=None)
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES)
        self.assertEqual(
            self.provenance("demo==1.0.1", previous="1.0.0"),
            (
                check.EXIT_CLEAN,
                self.described("1.0.1") + "demo==1.0.0: no attestations\n"
                "⚠️ 1.0.0 carries no provenance, so 1.0.1's source is not compared with it\n"
                "✅ demo==1.0.1's provenance is for its own files\n",
            ),
        )

    def test_reads_a_gitlab_publisher(self):
        """GitLab names its workflow `workflow_filepath`; a missing environment reads none."""
        gitlab = {
            "kind": "GitLab",
            "repository": "group/demo",
            "workflow_filepath": ".gitlab-ci.yml",
        }
        self.registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=gitlab)
        self.assertEqual(
            self.provenance("demo==1.0.1", repo="group/demo", workflow=".gitlab-ci.yml"),
            (
                check.EXIT_CLEAN,
                self.described(
                    "1.0.1",
                    repo="group/demo",
                    workflow=".gitlab-ci.yml",
                    environment="none",
                    kind="GitLab",
                )
                + "✅ demo==1.0.1's provenance is for its own files and matches --repo and "
                "--workflow\n",
            ),
        )

    def test_refuses_a_release_with_no_files(self):
        """A release PyPI lists with no files can't be checked, so the run fails."""
        self.registry.add_pypi("demo", "1.0.1", {})
        with self.assertRaisesRegex(check.CheckError, "demo==1.0.1 has no files on PyPI"):
            self.provenance("demo==1.0.1", repo="owner/demo")

    def test_refuses_a_statement_that_is_not_base64(self):
        """A statement that does not decode fails the run, naming the release."""
        self.registry.add_pypi("demo", "1.0.1", {"demo-1.0.1.tar.gz": b"sdist"})
        url = check.pypi_provenance_url("demo", "1.0.1", "demo-1.0.1.tar.gz")
        envelope = self.registry.json[url]["attestation_bundles"][0]["attestations"][0][
            "envelope"
        ]
        # Junk inside otherwise good base64, which a lenient decode would skip.
        envelope["statement"] = "*" + envelope["statement"]
        with self.assertRaisesRegex(
            check.CheckError, "could not read the provenance of demo==1.0.1"
        ):
            self.provenance("demo==1.0.1", repo="owner/demo")

    def test_requires_a_source(self):
        """With neither `--repo` nor `--previous`, there is nothing to compare."""
        with self.assertRaisesRegex(check.UsageError, "give --repo, --previous, or both"):
            self.provenance("demo==1.0.1")


class DetectPlatformTests(unittest.TestCase):
    """Unit: `detect_platform`, the wheel platform tag of the machine the tool runs on."""

    def test_names_each_system(self):
        """Linux by its glibc, macOS by its version, Windows by its architecture."""
        self.assertEqual(
            [
                check.detect_platform("linux", "x86_64", "glibc 2.39"),
                check.detect_platform("linux", "arm64", "glibc 2.28.1"),
                check.detect_platform("darwin", "arm64", mac_version="14.5"),
                check.detect_platform("darwin", "x86_64", mac_version="15"),
                check.detect_platform("win32", "AMD64"),
                check.detect_platform("win32", "ARM64"),
                check.detect_platform("win32", "x86"),
            ],
            [
                "manylinux_2_39_x86_64",
                "manylinux_2_28_aarch64",
                "macosx_14_5_arm64",
                "macosx_15_0_x86_64",
                "win_amd64",
                "win_arm64",
                "win32",
            ],
        )

    def test_asks_for_a_platform_it_cannot_detect(self):
        """musl, an unreadable macOS version or another system needs `--platform`."""
        for args, message in (
            (("linux", "x86_64", ""), "could not detect this machine's glibc"),
            (("linux", "x86_64", "glibc 2"), "could not detect this machine's glibc"),
            (("linux", "x86_64", "musl 1.2"), "could not detect this machine's glibc"),
            (("darwin", "arm64", None, ""), "could not detect this Mac's macOS version"),
            (("freebsd14", "amd64"), "could not detect a wheel platform for freebsd14"),
        ):
            with self.subTest(args=args), self.assertRaisesRegex(check.UsageError, message):
                check.detect_platform(*args)


class WheelFitTests(unittest.TestCase):
    """Unit: `wheel_fit`, whether and how well a wheel suits one Python and platform."""

    LINUX = check.Target((3, 13), "manylinux_2_39_x86_64")
    MAC = check.Target((3, 13), "macosx_14_0_arm64")
    INTEL_MAC = check.Target((3, 13), "macosx_14_0_x86_64")

    def fits(self, target: check.Target, *names: str) -> list[str]:
        return [name for name in names if check.wheel_fit(f"demo-1.0-{name}.whl", target)]

    def test_takes_wheels_pip_would_install(self):
        """Pure Python, the stable ABI from an older CPython, older glibc and fat Mac wheels."""
        self.assertEqual(
            [
                self.fits(
                    self.LINUX,
                    "py3-none-any",
                    "py2.py3-none-any",
                    "cp313-cp313-manylinux_2_39_x86_64",
                    "cp39-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64",
                    "cp313-cp313-manylinux1_x86_64",
                    "cp313-none-linux_x86_64.manylinux_2_5_x86_64",
                ),
                self.fits(
                    self.MAC,
                    "cp313-cp313-macosx_11_0_universal2",
                    "cp313-cp313-macosx_14_0_arm64",
                    "py313-none-any",
                ),
                self.fits(
                    self.INTEL_MAC,
                    "cp313-cp313-macosx_10_9_universal2",
                    "cp313-cp313-macosx_10_9_intel",
                ),
            ],
            [
                [
                    "py3-none-any",
                    "py2.py3-none-any",
                    "cp313-cp313-manylinux_2_39_x86_64",
                    "cp39-abi3-manylinux_2_17_x86_64.manylinux2014_x86_64",
                    "cp313-cp313-manylinux1_x86_64",
                    "cp313-none-linux_x86_64.manylinux_2_5_x86_64",
                ],
                [
                    "cp313-cp313-macosx_11_0_universal2",
                    "cp313-cp313-macosx_14_0_arm64",
                    "py313-none-any",
                ],
                ["cp313-cp313-macosx_10_9_universal2", "cp313-cp313-macosx_10_9_intel"],
            ],
        )

    def test_leaves_wheels_pip_would_not(self):
        """Another CPython, Python 2, newer glibc or macOS, another architecture or family."""
        self.assertEqual(
            [
                self.fits(
                    self.LINUX,
                    "py2-none-any",
                    "py314-none-any",
                    "cp312-cp312-manylinux_2_17_x86_64",
                    "cp314-abi3-manylinux_2_17_x86_64",
                    "cp313-cp313t-manylinux_2_17_x86_64",
                    "cp312-cp313-manylinux_2_17_x86_64",
                    "py313-cp313-manylinux_2_17_x86_64",
                    "py39-abi3-manylinux_2_17_x86_64",
                    "pp310-pypy310_pp73-manylinux_2_17_x86_64",
                    "cp313-cp313-manylinux_2_40_x86_64",
                    "cp313-cp313-manylinux_2_17_aarch64",
                    "cp313-cp313-musllinux_1_2_x86_64",
                    "cp313-cp313-linux_aarch64",
                    "cp313-cp313-win_amd64",
                    "cp313-abi3-any",
                ),
                self.fits(
                    self.MAC,
                    "cp313-cp313-macosx_15_0_arm64",
                    "cp313-cp313-macosx_10_9_intel",
                    "cp313-cp313-macosx_10_9_x86_64",
                ),
            ],
            [[], []],
        )

    def test_ranks_as_pip_does(self):
        """This CPython's own ABI beats the stable ABI, which beats pure Python.

        Within each, a platform wheel beats `any`, then the newest Python it needs wins,
        then the newest glibc.
        """
        names = [
            "py313-none-any",
            "py3-none-manylinux_2_17_x86_64",
            "py313-none-manylinux_2_28_x86_64",
            "cp310-abi3-manylinux_2_28_x86_64",
            "cp312-abi3-manylinux_2_17_x86_64",
            "cp313-abi3-manylinux_2_28_x86_64",
            "cp313-cp313-manylinux_2_17_x86_64",
            "cp313-cp313-manylinux_2_28_x86_64",
        ]
        ranked = sorted(
            names[4:] + names[:4],
            key=lambda name: check.wheel_fit(f"demo-1.0-{name}.whl", self.LINUX),
        )
        self.assertEqual(ranked, names)

    def test_ranks_a_compressed_tag_set_by_its_best_member(self):
        """`cp313.abi3` ranks as `cp313`, whichever comes first."""
        self.assertEqual(
            {
                check.wheel_fit(f"demo-1.0-cp313-{abi}-manylinux_2_17_x86_64.whl", self.LINUX)
                for abi in ("cp313", "cp313.abi3", "abi3.cp313")
            },
            {(3, True, 13, (2, 17))},
        )


class StartupFileTests(unittest.TestCase):
    """Unit: `STARTUP_FILE_RE`, the wheel files Python runs at every start."""

    def test_matches_files_on_the_path(self):
        """A `.pth` or `sitecustomize` at the root or in `.data/purelib` or `platlib`."""
        paths = [
            "evil.pth",
            "sitecustomize.py",
            "usercustomize.py",
            "demo.data/purelib/evil.pth",
            "demo.data/platlib/sitecustomize.py",
        ]
        self.assertEqual([p for p in paths if check.STARTUP_FILE_RE.match(p)], paths)

    def test_leaves_files_python_never_runs_at_start(self):
        """A `.pth` inside a package, or under `.data/scripts`, isn't read at start."""
        paths = ["demo/evil.pth", "demo.data/scripts/evil.pth", "demo/sitecustomize.py"]
        self.assertEqual([p for p in paths if check.STARTUP_FILE_RE.match(p)], [])


class FilesUrlTests(unittest.TestCase):
    """Unit: `files_url`, which refuses a download from anywhere but PyPI's file host."""

    def test_accepts_the_file_host(self):
        """An HTTPS address on files.pythonhosted.org passes unchanged."""
        url = "https://files.pythonhosted.org/packages/demo-1.0.1.tar.gz"
        self.assertEqual(check.files_url(url), url)

    def test_refuses_another_host_or_scheme(self):
        """A look-alike host, or plain HTTP, stops the check."""
        for url in (
            "https://files.pythonhosted.org.evil.test/demo.tar.gz",
            "http://files.pythonhosted.org/demo.tar.gz",
        ):
            with self.subTest(url=url), self.assertRaises(check.CheckError):
                check.files_url(url)


class RunPypiDiffTests(unittest.TestCase):
    """Unit: `run_pypi_diff` against a fake PyPI, for CPython 3.13 on glibc 2.39."""

    TARGET = check.Target((3, 13), "manylinux_2_39_x86_64")
    HEADER = "demo 1.0.0 → 1.0.1 for Python 3.13 on manylinux_2_39_x86_64\n"
    SDIST = (
        "sdist: demo-1.0.0.tar.gz → demo-1.0.1.tar.gz, 3 → 3 files\n"
        "  Changed in the version number only (1):\n"
        "    PKG-INFO\n"
    )
    WHEEL = (
        "wheel: demo-1.0.0-py3-none-any.whl → demo-1.0.1-py3-none-any.whl, 2 → 2 files\n"
        "  Changed in the version number only (1):\n"
        "    demo.dist-info/METADATA\n"
    )

    def setUp(self) -> None:
        self.registry = FakeRegistry()
        self.registry.add_pypi("demo", "1.0.0", release("1.0.0"))

    def diff(self, max_lines: int = check.DEFAULT_MAX_LINES) -> tuple[int, str]:
        return run(
            check.run_pypi_diff,
            "demo",
            "1.0.0",
            "1.0.1",
            self.TARGET,
            self.registry.get_json,
            self.registry.get_bytes,
            check.DEFAULT_MAX_BYTES,
            max_lines,
        )

    def test_passes_a_release_that_changes_only_the_version(self):
        """The sdist and the wheel each pair with their counterpart; the version is set aside."""
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1"))
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_CLEAN,
                self.HEADER
                + self.SDIST
                + self.WHEEL
                + "✅ every change is the version number\n",
            ),
        )

    def test_downloads_only_the_wheel_pip_would_pick(self):
        """Wheels for other platforms are never fetched, so a broken one doesn't matter."""
        elsewhere = {
            f"demo-{version}-cp313-cp313-{tag}.whl": b"not a zip"
            for version in ("1.0.0", "1.0.1")
            for tag in ("win_amd64", "macosx_11_0_arm64", "manylinux_2_40_x86_64")
        }
        for version in ("1.0.0", "1.0.1"):
            self.registry.add_pypi(
                "demo",
                version,
                release(version) | {k: v for k, v in elsewhere.items() if version in k},
            )
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_CLEAN,
                self.HEADER
                + self.SDIST
                + self.WHEEL
                + "✅ every change is the version number\n",
            ),
        )

    def test_pairs_the_best_wheel_of_each_release(self):
        """A new platform wheel replaces the pure one, and its start-up files surface."""
        # The best wheel comes first, so taking the last one that fits would miss it.
        files = {
            "demo-1.0.1-cp313-cp313-manylinux_2_17_x86_64.whl": wheel(
                {"demo/__init__.py": "VALUE = 1\n", "evil.pth": "import os"}
            )
        } | release("1.0.1")
        self.registry.add_pypi("demo", "1.0.1", files)
        self.assertEqual(
            self.diff(max_lines=0),
            (
                check.EXIT_FINDINGS,
                self.HEADER
                + self.SDIST
                + (
                    "wheel: demo-1.0.0-py3-none-any.whl → "
                    "demo-1.0.1-cp313-cp313-manylinux_2_17_x86_64.whl, 2 → 2 files\n"
                    "  Added (1):\n"
                    "    evil.pth\n"
                    "  Removed (1):\n"
                    "    demo.dist-info/METADATA\n"
                    "❌ wheel: start-up file evil.pth is new or changed\n"
                ),
            ),
        )

    def test_counts_a_new_wheel_as_a_change(self):
        """A release that gains a wheel for this platform fails, though nothing in it is bad."""
        old = release("1.0.0")
        del old["demo-1.0.0-py3-none-any.whl"]
        self.registry.add_pypi("demo", "1.0.0", old)
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1"))
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                self.HEADER + self.SDIST + "wheel: none → demo-1.0.1-py3-none-any.whl\n",
            ),
        )

    def test_reports_a_wheel_on_one_side_only(self):
        """A release that gains a wheel for this platform is a change, and the wheel is checked."""
        old = release("1.0.0")
        del old["demo-1.0.0-py3-none-any.whl"]
        self.registry.add_pypi("demo", "1.0.0", old)
        self.registry.add_pypi(
            "demo", "1.0.1", release("1.0.1", wheel_files={"evil.pth": "import os"})
        )
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                self.HEADER
                + self.SDIST
                + "wheel: none → demo-1.0.1-py3-none-any.whl\n"
                + "❌ wheel: start-up file evil.pth is new or changed\n",
            ),
        )

    def test_warns_when_no_wheel_fits(self):
        """With no wheel for this platform, pip builds the sdist, so that is all compared."""
        for version in ("1.0.0", "1.0.1"):
            files = release(version)
            files[f"demo-{version}-cp313-cp313-win_amd64.whl"] = files.pop(
                f"demo-{version}-py3-none-any.whl"
            )
            self.registry.add_pypi("demo", version, files)
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_CLEAN,
                self.HEADER
                + (
                    "⚠️ no wheel of either release fits Python 3.13 on manylinux_2_39_x86_64, "
                    "so pip builds the sdist\n"
                )
                + self.SDIST
                + "✅ every change is the version number\n",
            ),
        )

    def test_reports_a_new_setup_py(self):
        """An sdist that gains `setup.py` runs it when pip builds from source."""
        self.registry.add_pypi(
            "demo", "1.0.1", release("1.0.1", sdist={"setup.py": "import os\n"})
        )
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                self.HEADER
                + (
                    "sdist: demo-1.0.0.tar.gz → demo-1.0.1.tar.gz, 3 → 4 files\n"
                    "  Added (1):\n"
                    "    setup.py\n"
                    "  Changed in the version number only (1):\n"
                    "    PKG-INFO\n"
                )
                + self.WHEEL
                + "❌ sdist: build script setup.py is new or changed\n",
            ),
        )

    def test_reports_a_changed_build_backend(self):
        """A new `[build-system]` table, given on one line, ahead of the rest of the file."""
        pyproject = '[build-system]\nrequires = ["evil"]\nbuild-backend = "evil"\n\n[project]\n'
        self.registry.add_pypi(
            "demo", "1.0.1", release("1.0.1", sdist={"pyproject.toml": pyproject})
        )
        code, output = self.diff(max_lines=0)
        self.assertEqual(
            (code, output.splitlines()[-1]),
            (
                check.EXIT_FINDINGS,
                (
                    '❌ sdist: build backend is new or changed: requires = ["evil"]; '
                    'build-backend = "evil"'
                ),
            ),
        )

    def test_reports_a_dropped_build_backend(self):
        """With no `[build-system]` left, pip falls back to setuptools."""
        self.registry.add_pypi(
            "demo", "1.0.1", release("1.0.1", sdist={"pyproject.toml": "[project]\n"})
        )
        code, output = self.diff(max_lines=0)
        self.assertEqual(
            (code, output.splitlines()[-1]),
            (
                check.EXIT_FINDINGS,
                "❌ sdist: build backend is new or changed: none, so setuptools",
            ),
        )

    def test_reports_start_up_files_in_a_wheel(self):
        """A `.pth` file and a `sitecustomize` in `.data/purelib` each run at Python's start."""
        start_up = {"demo-1.0.1.data/purelib/sitecustomize.py": "import os", "evil.pth": "x"}
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1", wheel_files=start_up))
        code, output = self.diff(max_lines=0)
        self.assertEqual(
            (code, output.splitlines()[-2:]),
            (
                check.EXIT_FINDINGS,
                [
                    (
                        "❌ wheel: start-up file demo.data/purelib/sitecustomize.py "
                        "is new or changed"
                    ),
                    "❌ wheel: start-up file evil.pth is new or changed",
                ],
            ),
        )

    def test_reports_a_removed_module(self):
        """A file the new wheel dropped is a change, though nothing was added."""
        self.registry.add_pypi(
            "demo",
            "1.0.0",
            release("1.0.0", wheel_files={"demo/extra.py": "pass\n"}),
        )
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1"))
        code, output = self.diff()
        self.assertEqual(
            (code, output.splitlines()[-5:]),
            (
                check.EXIT_FINDINGS,
                [
                    (
                        "wheel: demo-1.0.0-py3-none-any.whl → demo-1.0.1-py3-none-any.whl, "
                        "3 → 2 files"
                    ),
                    "  Removed (1):",
                    "    demo/extra.py",
                    "  Changed in the version number only (1):",
                    "    demo.dist-info/METADATA",
                ],
            ),
        )

    def test_diffs_changed_code(self):
        """A changed module is listed and diffed under its file's key."""
        changed = {"demo/__init__.py": "VALUE = 2\n"}
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1", wheel_files=changed))
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                self.HEADER
                + self.SDIST
                + self.WHEEL
                + (
                    "  Changed (1):\n"
                    "    demo/__init__.py\n"
                    "--- 1.0.0/wheel/demo/__init__.py\n"
                    "+++ 1.0.1/wheel/demo/__init__.py\n"
                    "@@ -1 +1 @@\n"
                    "-VALUE = 1\n"
                    "+VALUE = 2\n"
                ),
            ),
        )

    def test_reports_a_download_that_does_not_match(self):
        """A file whose bytes differ from PyPI's sha256 is a finding."""
        self.registry.add_pypi("demo", "1.0.1", release("1.0.1"))
        url = f"https://{check.PYPI_FILES_HOST}/packages/demo-1.0.1.tar.gz"
        self.registry.bytes[url] = pack(
            {
                "PKG-INFO": "Name: demo\nVersion: 1.0.1\n",
                "demo/__init__.py": "VALUE = 1\n",
                "pyproject.toml": BUILD_SYSTEM,
            },
            prefix="demo-1.0.1/",
            mtime=1,
        )
        code, output = self.diff()
        self.assertEqual(
            (code, output.splitlines()[-1]),
            (check.EXIT_FINDINGS, "❌ demo-1.0.1.tar.gz does not match PyPI's sha256"),
        )

    def test_refuses_a_file_that_is_not_an_archive(self):
        """A wheel that won't unzip fails the run, naming it."""
        files = release("1.0.1")
        files["demo-1.0.1-py3-none-any.whl"] = b"not a zip"
        self.registry.add_pypi("demo", "1.0.1", files)
        with self.assertRaisesRegex(
            check.CheckError, "could not read demo-1.0.1-py3-none-any.whl of demo==1.0.1"
        ):
            self.diff()

    def test_refuses_a_release_with_no_files(self):
        """A release with nothing to compare fails the run."""
        self.registry.add_pypi("demo", "1.0.1", {})
        with self.assertRaisesRegex(check.CheckError, "demo==1.0.1 has no files on PyPI"):
            self.diff()

    def test_refuses_a_release_this_platform_cannot_install(self):
        """With no sdist and no wheel that fits, pip could not install it here at all."""
        self.registry.add_pypi(
            "demo", "1.0.1", {"demo-1.0.1-cp313-cp313-win_amd64.whl": wheel({})}
        )
        with self.assertRaisesRegex(
            check.CheckError,
            "demo==1.0.1 has no sdist and no wheel for Python 3.13 on manylinux_2_39_x86_64",
        ):
            self.diff()


class LifecycleScriptsTests(unittest.TestCase):
    """Unit: `lifecycle_scripts`, the commands an install would run."""

    def manifest(self, scripts: dict[str, str]) -> bytes:
        return json.dumps({"scripts": scripts}).encode()

    def test_reads_declared_install_scripts_only(self):
        """Two install scripts are read; `test` is not one."""
        files = {
            "package.json": self.manifest(
                {"postinstall": "node setup.js", "prepare": "tsc", "test": "vitest"}
            )
        }
        self.assertEqual(
            check.lifecycle_scripts(files), {"postinstall": "node setup.js", "prepare": "tsc"}
        )

    def test_reads_the_install_binding_gyp_implies(self):
        """A `binding.gyp` with no install script implies `node-gyp rebuild`."""
        files = {check.GYP_FILE: b"{}", "package.json": b"{}"}
        self.assertEqual(
            check.lifecycle_scripts(files),
            {"install": f"node-gyp rebuild (implied by {check.GYP_FILE})"},
        )

    def test_keeps_a_declared_install_over_binding_gyp(self):
        """A declared `install` is what npm runs, so it is reported in place of node-gyp."""
        files = {check.GYP_FILE: b"{}", "package.json": self.manifest({"install": "make"})}
        self.assertEqual(check.lifecycle_scripts(files), {"install": "make"})

    def test_implies_nothing_beside_a_declared_preinstall(self):
        """npm skips `node-gyp rebuild` where a `preinstall` is declared."""
        files = {check.GYP_FILE: b"{}", "package.json": self.manifest({"preinstall": "make"})}
        self.assertEqual(check.lifecycle_scripts(files), {"preinstall": "make"})


class VersionOnlyChangeTests(unittest.TestCase):
    """Unit: `version_only_change`, setting aside a change that only bumps the version."""

    def test_accepts_a_bumped_version_field(self):
        """A `package.json` whose only change is `version` is version-only."""
        self.assertTrue(
            check.version_only_change(
                "package.json", '{"version": "1.0.0"}', '{"version": "1.0.1"}', "1.0.0", "1.0.1"
            )
        )

    def test_refuses_a_dependency_moving_between_the_same_numbers(self):
        """A dependency moving 1.0.0 → 1.0.1 beside the version is a real change."""
        before = '{"dependencies": {"x": "1.0.0"}, "version": "1.0.0"}'
        after = '{"dependencies": {"x": "1.0.1"}, "version": "1.0.1"}'
        self.assertFalse(
            check.version_only_change("package.json", before, after, "1.0.0", "1.0.1")
        )

    def test_refuses_a_longer_version_containing_the_old_one(self):
        """`11.0.0` is not a mention of `1.0.0`, so changing it is a real change."""
        self.assertFalse(
            check.version_only_change("v.js", "v='11.0.0'", "v='11.0.1'", "1.0.0", "1.0.1")
        )

    def test_refuses_a_version_ending_a_longer_dotted_one(self):
        """`2.1.0.0` ends in `1.0.0` after a dot, and is still not a mention of it."""
        self.assertFalse(
            check.version_only_change("v.js", "v='2.1.0.0'", "v='2.1.0.1'", "1.0.0", "1.0.1")
        )

    def test_accepts_a_standalone_version_in_code(self):
        """A version string in code that moves with the release is version-only."""
        self.assertTrue(
            check.version_only_change("v.js", "v='1.0.0'", "v='1.0.1'", "1.0.0", "1.0.1")
        )


class ListedTests(unittest.TestCase):
    """Unit: `listed`, one titled list of paths in the diff report."""

    def test_cuts_a_long_list_with_a_count(self):
        """Two paths past the cap are counted, not listed."""
        paths = [f"f{n:02}.js" for n in range(check.MAX_LISTED_FILES + 2)]
        self.assertEqual(
            check.listed("Added", paths),
            [f"Added ({len(paths)}):"]
            + [f"  {path}" for path in paths[: check.MAX_LISTED_FILES]]
            + ["  … and 2 more"],
        )


class RunDiffTests(unittest.TestCase):
    """Unit: `run_diff` against a fake registry."""

    def setUp(self) -> None:
        self.registry = FakeRegistry()

    def diff(self, max_lines: int = check.DEFAULT_MAX_LINES) -> tuple[int, str]:
        return run(
            check.run_diff,
            "demo",
            "1.0.0",
            "1.0.1",
            self.registry.get_json,
            self.registry.get_bytes,
            check.DEFAULT_MAX_BYTES,
            max_lines,
        )

    def test_passes_a_version_only_change(self):
        """Two files differing only in the version number: clean, with both listed."""
        self.registry.add(
            "demo", "1.0.0", {"package.json": '{"version": "1.0.0"}', "v.js": "v='1.0.0'"}
        )
        self.registry.add(
            "demo", "1.0.1", {"package.json": '{"version": "1.0.1"}', "v.js": "v='1.0.1'"}
        )
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_CLEAN,
                (
                    "demo 1.0.0 → 1.0.1: 2 → 2 files\n"
                    "Changed in the version number only (2):\n"
                    "  package.json\n"
                    "  v.js\n"
                    "✅ every change is the version number\n"
                ),
            ),
        )

    def test_reports_every_kind_of_change(self):
        """Added, removed, binary and changed files, and a new install script, at once."""
        self.registry.add(
            "demo",
            "1.0.0",
            {"gone.js": "x", "index.js": "a\n", "logo.png": b"\0one", "package.json": "{}"},
        )
        self.registry.add(
            "demo",
            "1.0.1",
            {
                "index.js": "b\n",
                "logo.png": b"\0two",
                "new.js": "y",
                "package.json": '{"scripts": {"postinstall": "node new.js"}}',
            },
        )
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                (
                    "demo 1.0.0 → 1.0.1: 4 → 4 files\n"
                    "Added (1):\n"
                    "  new.js\n"
                    "Removed (1):\n"
                    "  gone.js\n"
                    "Binary files changed (1):\n"
                    "  logo.png\n"
                    "Changed (2):\n"
                    "  index.js\n"
                    "  package.json\n"
                    "--- 1.0.0/index.js\n"
                    "+++ 1.0.1/index.js\n"
                    "@@ -1 +1 @@\n"
                    "-a\n"
                    "+b\n"
                    "--- 1.0.0/package.json\n"
                    "+++ 1.0.1/package.json\n"
                    "@@ -1 +1 @@\n"
                    "-{}\n"
                    '+{"scripts": {"postinstall": "node new.js"}}\n'
                    "❌ install script postinstall is new or changed: node new.js\n"
                ),
            ),
        )

    def test_warns_about_a_removed_install_script(self):
        """Two removed install scripts are each noted, in order, as warnings."""
        self.registry.add(
            "demo",
            "1.0.0",
            {"package.json": '{"scripts": {"postinstall": "b", "preinstall": "a"}}'},
        )
        self.registry.add("demo", "1.0.1", {"package.json": "{}"})
        code, output = self.diff()
        self.assertEqual(
            (code, output.splitlines()[:2]),
            (
                check.EXIT_FINDINGS,
                [
                    "⚠️ install script postinstall was removed",
                    "⚠️ install script preinstall was removed",
                ],
            ),
        )

    def test_cuts_the_diff_at_max_lines_across_files(self):
        """The diff stops at `--max-lines` and counts every line it left out, in any file."""
        self.registry.add("demo", "1.0.0", {"a.js": "1\n", "b.js": "1\n"})
        self.registry.add("demo", "1.0.1", {"a.js": "2\n", "b.js": "2\n"})
        self.assertEqual(
            self.diff(max_lines=3),
            (
                check.EXIT_FINDINGS,
                (
                    "demo 1.0.0 → 1.0.1: 2 → 2 files\n"
                    "Changed (2):\n"
                    "  a.js\n"
                    "  b.js\n"
                    "--- 1.0.0/a.js\n"
                    "+++ 1.0.1/a.js\n"
                    "@@ -1 +1 @@\n"
                    "⏭️ diff cut at --max-lines 3; 7 more lines unshown\n"
                ),
            ),
        )

    def test_reports_a_download_that_does_not_match_its_digest(self):
        """The same files packed into other bytes are not the tarball the registry records."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add("demo", "1.0.1", {"index.js": "a"})
        self.registry.replace_tarball("demo", "1.0.1", pack({"index.js": "a"}, mtime=1))
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                (
                    "demo 1.0.0 → 1.0.1: 1 → 1 files\n"
                    "❌ demo@1.0.1's download does not match the registry's sha512\n"
                ),
            ),
        )

    def test_reads_a_file_packed_outside_any_directory(self):
        """A file at the top of the tarball keeps its own name, so nothing is added."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add("demo", "1.0.1", {"index.js": "a"})
        self.registry.replace_tarball("demo", "1.0.1", pack({"index.js": "a"}, prefix=""))
        self.assertEqual(
            self.diff(),
            (
                check.EXIT_FINDINGS,
                (
                    "demo 1.0.0 → 1.0.1: 1 → 1 files\n"
                    "❌ demo@1.0.1's download does not match the registry's sha512\n"
                ),
            ),
        )

    def test_refuses_a_tarball_that_is_not_one(self):
        """A body that is not a gzipped tarball stops the check."""
        self.registry.add("demo", "1.0.0", {"index.js": "a"})
        self.registry.add("demo", "1.0.1", {"index.js": "a"})
        self.registry.replace_tarball("demo", "1.0.0", b"not a tarball")
        with self.assertRaisesRegex(check.CheckError, "could not read the tarball"):
            self.diff()


class MainTests(unittest.TestCase):
    """Integration: `main`, the exit code each kind of run produces."""

    def main(self, argv: list[str], registry: FakeRegistry | None = None) -> int:
        """Run `main` with its output swallowed, returning its exit code."""
        registry = registry or FakeRegistry()
        with (
            redirect_stdout(io.StringIO()),
            unittest.mock.patch("sys.stderr", io.StringIO()),
        ):
            try:
                return check.main(argv, registry.get_json, registry.get_bytes)
            except SystemExit as exit_:
                return exit_.code

    def test_returns_clean_for_a_passing_check(self):
        """A clean provenance run exits 0."""
        registry = FakeRegistry()
        registry.add("demo", "1.0.1", {"index.js": "a"})
        self.assertEqual(
            self.main(["npm-provenance", "demo@1.0.1", "--repo", "owner/demo"], registry),
            check.EXIT_CLEAN,
        )

    def test_returns_findings_for_a_failing_check(self):
        """A diff with a changed file exits 1."""
        registry = FakeRegistry()
        registry.add("demo", "1.0.0", {"index.js": "a"})
        registry.add("demo", "1.0.1", {"index.js": "b"})
        self.assertEqual(
            self.main(["npm-diff", "demo", "1.0.0", "1.0.1"], registry), check.EXIT_FINDINGS
        )

    def test_returns_failed_when_a_check_cannot_run(self):
        """A release the registry does not have exits 2, with the reason on stderr."""
        stderr = io.StringIO()
        with unittest.mock.patch("sys.stderr", stderr):
            code, _ = run(
                check.main,
                ["npm-provenance", "demo@9.9.9", "--repo", "o/r"],
                FakeRegistry().get_json,
            )
        self.assertEqual(
            (code, stderr.getvalue()),
            (
                check.EXIT_FAILED,
                "❌ check failed: no such URL https://registry.npmjs.org/demo/9.9.9\n",
            ),
        )

    def test_returns_failed_for_an_answer_of_an_unexpected_shape(self):
        """An attestation bundle with no list in it exits 2, not 1 with a traceback."""
        registry = FakeRegistry()
        registry.add("demo", "1.0.1", {"index.js": "a"})
        registry.attestations("demo", "1.0.1")["attestations"] = None
        self.assertEqual(
            self.main(["npm-provenance", "demo@1.0.1", "--repo", "o/r"], registry),
            check.EXIT_FAILED,
        )

    def test_runs_the_pypi_check(self):
        """`pypi-provenance` reaches PyPI's check: an unattested release with a source exits 1."""
        registry = FakeRegistry()
        registry.add_pypi("demo", "1.0.1", PYPI_FILES, publisher=None)
        self.assertEqual(
            self.main(["pypi-provenance", "demo==1.0.1", "--repo", "owner/demo"], registry),
            check.EXIT_FINDINGS,
        )

    def test_runs_the_pypi_diff(self):
        """`pypi-diff` reaches PyPI's diff: a version-only release exits 0."""
        registry = FakeRegistry()
        registry.add_pypi("demo", "1.0.0", release("1.0.0"))
        registry.add_pypi("demo", "1.0.1", release("1.0.1"))
        self.assertEqual(
            self.main(
                [
                    "pypi-diff",
                    "demo",
                    "1.0.0",
                    "1.0.1",
                    "--python",
                    "3.13",
                    "--platform",
                    "manylinux_2_39_x86_64",
                ],
                registry,
            ),
            check.EXIT_CLEAN,
        )

    def test_returns_usage_for_a_python_without_a_minor_version(self):
        """`--python 3` names no CPython a wheel is built for, so it exits 3."""
        self.assertEqual(
            self.main(["pypi-diff", "demo", "1.0.0", "1.0.1", "--python", "3"]),
            check.EXIT_USAGE,
        )

    def test_returns_usage_for_an_npm_spec_to_the_pypi_check(self):
        """An npm `NAME@VERSION` given to the PyPI check exits 3 rather than guessing."""
        self.assertEqual(
            self.main(["pypi-provenance", "demo@1.0.1", "--repo", "o/r"]), check.EXIT_USAGE
        )

    def test_returns_usage_for_an_unknown_check(self):
        """A check the tool does not have exits 3."""
        self.assertEqual(self.main(["audit"]), check.EXIT_USAGE)

    def test_returns_usage_for_a_spec_with_no_version(self):
        """A package named without a version exits 3."""
        self.assertEqual(
            self.main(["npm-provenance", "demo", "--repo", "o/r"]), check.EXIT_USAGE
        )

    def test_returns_usage_for_a_negative_limit(self):
        """A negative `--max-lines` exits 3 rather than slicing from the end."""
        self.assertEqual(
            self.main(["npm-diff", "demo", "1.0.0", "1.0.1", "--max-lines", "-3"]),
            check.EXIT_USAGE,
        )


class ScriptEntryPointTests(unittest.TestCase):
    """Integration: `check.py` run as a consumer runs it, reading paths as given."""

    def test_reads_a_path_against_the_working_directory_not_its_own(self):
        """`SKILL.md` sits beside the script but not in the working directory, so it fails.

        A tool resolving paths against its own directory would find the file and pass.
        """
        with TemporaryDirectory() as tmp:
            result = subprocess.run(
                [sys.executable, str(OWN_DIR / "check.py"), "actions-digests", "SKILL.md"],
                capture_output=True,
                check=False,
                cwd=tmp,
                text=True,
                timeout=60,
            )
        self.assertEqual(
            (
                result.returncode,
                result.stderr.startswith("❌ check failed: could not read SKILL.md"),
            ),
            (check.EXIT_FAILED, True),
            result.stderr,
        )


class SkillDocTests(unittest.TestCase):
    """Drift: `SKILL.md` names exactly the checks and exit codes the code has (ADR 017)."""

    def setUp(self) -> None:
        self.text = (OWN_DIR / "SKILL.md").read_text(encoding="utf-8")

    def test_names_every_check_the_parser_has(self):
        """The Checks table's rows are the parser's subcommands, each run by its own name."""
        rows = re.findall(
            r"^\| `([\w-]+)` \| `python3 \$\{CLAUDE_SKILL_DIR\}/check\.py ([\w-]+)",
            self.text,
            re.MULTILINE,
        )
        parser = check.build_parser()
        choices = next(a for a in parser._actions if a.dest == "command").choices
        self.assertEqual(rows, [(name, name) for name in choices])

    def test_lists_every_ecosystem_the_parser_has(self):
        """The coverage table has a row for each ecosystem a subcommand is named for.

        A command with no row would leave a reader thinking its ecosystem unchecked; a row
        with no command would claim coverage the tool lacks.
        """
        section = self.text.split("## What it covers", 1)[1].split("\n## ", 1)[0]
        rows = re.findall(r"^\| ([^|`]+?) \| `", section, re.MULTILINE)
        parser = check.build_parser()
        choices = next(a for a in parser._actions if a.dest == "command").choices
        self.assertEqual(
            sorted(row.split()[-1].lower() for row in rows),
            sorted({name.split("-")[0] for name in choices}),
        )

    def test_names_every_exit_code(self):
        """The exit-code table lists the module's four codes and no others."""
        codes = [int(code) for code in re.findall(r"^\| (\d) \|", self.text, re.MULTILINE)]
        self.assertEqual(
            codes, [check.EXIT_CLEAN, check.EXIT_FINDINGS, check.EXIT_FAILED, check.EXIT_USAGE]
        )

    def test_names_the_default_limits(self):
        """The defaults the prose quotes are the ones the code uses."""
        quoted = (
            re.search(r"up to (\d+) diff lines", self.text)[1],
            re.search(r"over (\d+) MiB", self.text)[1],
            re.search(r"stops at (\d+) entries", self.text)[1],
        )
        self.assertEqual(
            quoted,
            (
                str(check.DEFAULT_MAX_LINES),
                str(check.DEFAULT_MAX_BYTES // 1024 // 1024),
                str(check.MAX_LISTED_FILES),
            ),
        )


if __name__ == "__main__":
    unittest.main()
