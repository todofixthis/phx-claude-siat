"""Supply-chain checks on a dependency update, for the dependency-supply-chain-check skill.

Three subcommands, each of which reports and changes nothing:

- ``digests``: every action pinned to a commit digest in the files named must match the
  upstream tag its version comment names, read with ``git ls-remote``.
- ``provenance``: an npm release must carry SLSA provenance for its own tarball, built
  from the expected repository and workflow.
- ``diff``: what changed between two published npm tarballs, with install-time scripts
  called out and changes that only bump the version number set aside.

Standard library only, so the skill runs it as ``python3 check.py`` with nothing to
install. It acts on the caller's tree (ADR 024) and needs no root to do it: ``digests``
reads each path exactly as given, relative to the working directory, and the tool reads
nothing else on disk, its own directory included. Network
access goes to registry.npmjs.org over HTTPS and to github.com through ``git ls-remote``.

The tool reads a provenance statement and ties it to the tarball by digest. It does not
verify the statement's Sigstore signature, which needs a library this tool would have to
install; ``npm audit signatures`` does that in a project with the package installed.
"""

import argparse
import base64
import difflib
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NoReturn

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_FAILED = 2
EXIT_USAGE = 3

REGISTRY = "https://registry.npmjs.org"
REGISTRY_HOST = "registry.npmjs.org"

# The scripts npm runs on install, plus `prepare`, which it runs for a git dependency.
LIFECYCLE_SCRIPTS = ("preinstall", "install", "postinstall", "prepare")
# A package shipping this file gets an implicit `node-gyp rebuild` install script.
GYP_FILE = "binding.gyp"

DEFAULT_MAX_BYTES = 100 * 1024 * 1024
DEFAULT_MAX_LINES = 400
# Caps each file list in the diff report, so a package of thousands of files stays readable.
MAX_LISTED_FILES = 50

NETWORK_TIMEOUT = 60

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
USES_RE = re.compile(
    r"""^\s*(?:-\s*)?uses:\s*['"]?(?P<repo>[\w.-]+/[\w.-]+)(?P<subpath>/[^@\s'"]*)?"""
    r"""@(?P<ref>[^\s'"#]+)['"]?(?:\s+#\s*(?:tag=)?(?P<comment>\S+))?"""
)

# The forms a GitHub repository takes in a URL or a package.json `repository` field.
GITHUB_PREFIX_RE = re.compile(
    r"^(?:(?:git\+)?(?:https?|ssh|git)://(?:git@)?github\.com[/:]|git@github\.com:|github:)",
    re.IGNORECASE,
)

FetchJson = Callable[[str], dict]
FetchBytes = Callable[[str, int], bytes]
LsRemote = Callable[[str, str], dict[str, str]]


class CheckError(Exception):
    """A check could not run: the network, git or the registry failed it."""


class UsageError(Exception):
    """The arguments name something the tool cannot check."""


# ---------------------------------------------------------------------------- network


def fetch_json(url: str) -> dict:
    """GET `url` and parse its JSON body."""
    try:
        with urllib.request.urlopen(url, timeout=NETWORK_TIMEOUT) as response:
            return json.load(response)
    except (OSError, ValueError) as exc:
        raise CheckError(f"could not read {url}: {exc}") from exc


def fetch_bytes(url: str, max_bytes: int) -> bytes:
    """GET `url`, refusing a body larger than `max_bytes`."""
    try:
        with urllib.request.urlopen(url, timeout=NETWORK_TIMEOUT) as response:
            body = response.read(max_bytes + 1)
    except OSError as exc:
        raise CheckError(f"could not download {url}: {exc}") from exc
    if len(body) > max_bytes:
        raise CheckError(
            f"{url} is larger than {max_bytes} bytes; raise --max-bytes or inspect it by hand"
        )
    return body


def ls_remote(repo: str, tag: str) -> dict[str, str]:
    """Map each matching ref name to its object, from `git ls-remote` on github.com.

    Both the tag and its peeled form are asked for, since an annotated tag names a tag
    object and only the peeled line names the commit.
    """
    url = f"https://github.com/{repo}"
    command = ["git", "ls-remote", url, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}"]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            # A non-zero exit is reported below with git's own message
            check=False,
            # A missing or private repository must fail, not prompt for credentials.
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            text=True,
            timeout=NETWORK_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CheckError(f"git ls-remote {url} failed: {exc}") from exc
    if result.returncode != 0:
        raise CheckError(f"git ls-remote {url} failed: {result.stderr.strip()}")
    return parse_ls_remote(result.stdout)


def parse_ls_remote(output: str) -> dict[str, str]:
    """Map each ref name in `git ls-remote` output to the object it names."""
    refs = {}
    for line in output.splitlines():
        sha, _, name = line.partition("\t")
        refs[name] = sha
    return refs


# ---------------------------------------------------------------------------- digests


@dataclass(frozen=True)
class Pin:
    """One `uses:` line: where it is, the action's repository, its ref and its comment."""

    path: str
    line: int
    repo: str
    ref: str
    comment: str | None


def find_pins(path: str, text: str) -> list[Pin]:
    """Every remote action `uses:` line in `text`, local and Docker actions excepted."""
    pins = []
    for number, line in enumerate(text.splitlines(), start=1):
        match = USES_RE.match(line)
        if match:
            pins.append(
                Pin(path, number, match["repo"], match["ref"], match["comment"] or None)
            )
    return pins


def tag_commit(refs: dict[str, str], tag: str) -> str | None:
    """The commit `tag` names: its peeled object where there is one, else the tag itself."""
    return refs.get(f"refs/tags/{tag}^{{}}") or refs.get(f"refs/tags/{tag}")


def check_pin(pin: Pin, lookup: LsRemote) -> tuple[bool, str]:
    """Whether `pin` passes, and the line reporting it."""
    where = f"{pin.path}:{pin.line} {pin.repo}"
    if not SHA_RE.match(pin.ref):
        return False, f"❌ {where}@{pin.ref}: not pinned to a commit digest"
    if pin.comment is None:
        return False, f"❌ {where}@{pin.ref[:12]}: no version comment to check it against"
    commit = tag_commit(lookup(pin.repo, pin.comment), pin.comment)
    if commit is None:
        return False, f"❌ {where} {pin.comment}: no such tag upstream"
    if commit != pin.ref:
        return False, (
            f"❌ {where} {pin.comment}: pinned {pin.ref[:12]}, but the tag points at {commit[:12]}"
        )
    return True, f"✅ {where} {pin.comment}: {pin.ref[:12]} matches the tag"


def run_digests(paths: list[str], lookup: LsRemote) -> int:
    """Check every action pin in `paths`, printing one line per pin."""
    pins = []
    for path in paths:
        try:
            with open(path, encoding="utf-8") as handle:
                pins.extend(find_pins(path, handle.read()))
        except (OSError, UnicodeDecodeError) as exc:
            raise CheckError(f"could not read {path}: {exc}") from exc
    if not pins:
        print(f"⏭️ no action pins found in {len(paths)} file(s)")
        return EXIT_CLEAN

    cache: dict[tuple[str, str], dict[str, str]] = {}

    def cached(repo: str, tag: str) -> dict[str, str]:
        if (repo, tag) not in cache:
            cache[(repo, tag)] = lookup(repo, tag)
        return cache[(repo, tag)]

    failures = 0
    for pin in pins:
        passed, line = check_pin(pin, cached)
        failures += not passed
        print(line)
    print(f"{len(pins) - failures} of {len(pins)} pins match their tags")
    return EXIT_FINDINGS if failures else EXIT_CLEAN


# ------------------------------------------------------------------------- registry


def split_spec(spec: str) -> tuple[str, str]:
    """`name@version` as its two parts, a scoped name's leading `@` kept."""
    name, at, version = spec.rpartition("@")
    scoped_without_slash = name.startswith("@") and "/" not in name
    if not at or not name or not version or scoped_without_slash:
        raise UsageError(f"{spec!r} is not NAME@VERSION")
    return name, version


def version_url(name: str, version: str) -> str:
    """The registry URL of one version's metadata."""
    return f"{REGISTRY}/{urllib.parse.quote(name, safe='@')}/{urllib.parse.quote(version)}"


def integrity_hex(manifest: dict) -> str:
    """The sha512 digest the registry records for a version's tarball, as hex."""
    integrity = manifest.get("dist", {}).get("integrity", "")
    algorithm, _, digest = integrity.partition("-")
    if algorithm != "sha512" or not digest:
        raise CheckError(f"the registry gives no sha512 integrity, only {integrity!r}")
    try:
        return base64.b64decode(digest, validate=True).hex()
    except ValueError as exc:
        raise CheckError(f"the registry's integrity {integrity!r} is not base64") from exc


def registry_url(url: str) -> str:
    """`url`, once it is confirmed to be an HTTPS address on the npm registry."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != REGISTRY_HOST:
        raise CheckError(f"{url} is not on {REGISTRY_HOST}")
    return url


# ---------------------------------------------------------------------- provenance


@dataclass
class Provenance:
    """What one release's provenance claims, read from its SLSA statement."""

    repository: str | None = None
    workflow: str | None = None
    ref: str | None = None
    commit: str | None = None
    builder: str | None = None
    trusted_publisher: bool = False
    subject_matches: bool = False
    findings: list[str] = field(default_factory=list)


def normalise_repo(url: str | None) -> str | None:
    """`owner/repo` in lower case from a GitHub URL or an `owner/repo` string."""
    if not url:
        return None
    text = re.sub(GITHUB_PREFIX_RE, "", url.strip())
    return text.strip("/").removesuffix(".git").lower()


def slsa_statement(bundle: dict) -> dict | None:
    """The SLSA statement among a release's attestations, or None where it has none."""
    for attestation in bundle["attestations"]:
        if attestation["predicateType"].startswith("https://slsa.dev/provenance/"):
            payload = attestation["bundle"]["dsseEnvelope"]["payload"]
            return json.loads(base64.b64decode(payload, validate=True))
    return None


def read_provenance(name: str, version: str, get_json: FetchJson) -> Provenance:
    """Read `name@version`'s SLSA provenance, recording a finding for each gap in it."""
    manifest = get_json(version_url(name, version))
    result = Provenance(
        trusted_publisher=bool(manifest.get("_npmUser", {}).get("trustedPublisher"))
    )
    attestations = manifest.get("dist", {}).get("attestations")
    if not attestations:
        # Whether a missing statement is a finding depends on the comparison; the caller decides.
        return result
    try:
        statement = slsa_statement(get_json(registry_url(attestations["url"])))
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CheckError(f"could not read the provenance of {name}@{version}: {exc!r}") from exc
    if statement is None:
        result.findings.append(f"{name}@{version} has attestations but no SLSA provenance")
        return result

    expected = integrity_hex(manifest)
    digests = [s.get("digest", {}).get("sha512") for s in statement.get("subject", [])]
    result.subject_matches = expected in digests
    if not result.subject_matches:
        result.findings.append(f"{name}@{version}'s provenance is for another tarball")

    definition = statement.get("predicate", {}).get("buildDefinition", {})
    workflow = definition.get("externalParameters", {}).get("workflow", {})
    result.repository = normalise_repo(workflow.get("repository"))
    result.workflow = workflow.get("path")
    result.ref = workflow.get("ref")
    for dependency in definition.get("resolvedDependencies", []):
        commit = dependency.get("digest", {}).get("gitCommit")
        if commit:
            result.commit = commit
            break
    builder = statement.get("predicate", {}).get("runDetails", {}).get("builder", {})
    result.builder = builder.get("id")
    return result


def describe(name: str, version: str, provenance: Provenance) -> list[str]:
    """The report lines for one release's provenance."""
    if provenance.repository is None:
        return [f"{name}@{version}: no SLSA provenance"]
    publisher = "trusted publishing" if provenance.trusted_publisher else "a token"
    return [
        f"{name}@{version}: published by {publisher}",
        f"  repository {provenance.repository}, workflow {provenance.workflow}",
        f"  ref {provenance.ref}, commit {provenance.commit}",
        f"  builder {provenance.builder}",
    ]


def run_provenance(
    spec: str,
    expected_repo: str | None,
    expected_workflow: str | None,
    previous: str | None,
    get_json: FetchJson,
) -> int:
    """Check one release's provenance against the expected source, or the previous release's."""
    name, version = split_spec(spec)
    if expected_repo is None and previous is None:
        raise UsageError("give --repo, --previous, or both, so there is a source to compare")

    current = read_provenance(name, version, get_json)
    for line in describe(name, version, current):
        print(line)
    findings = list(current.findings)
    before = None
    if previous is not None:
        before = read_provenance(name, previous, get_json)
        for line in describe(name, previous, before):
            print(line)
        # A gap in the old release's provenance says nothing against the new one.
        for finding in before.findings:
            print(f"⚠️ {finding}")

    # Many packages never publish provenance. Its absence is a finding when a source was
    # named to compare against, or when the previous release had it.
    absent = current.repository is None and not current.findings
    if absent and (expected_repo is not None or (before and before.repository)):
        findings.append(f"{name}@{version} carries no provenance")
    elif absent:
        print(
            f"⚠️ neither {version} nor {previous} carries provenance, so there is none to compare"
        )

    compared = []
    if before is not None and current.repository is not None:
        if before.repository is None:
            print(
                f"⚠️ {previous} carries no provenance, so {version}'s source is not compared with it"
            )
        else:
            compared.append(f"{previous}'s source")
            if current.repository != before.repository:
                findings.append(
                    f"repository changed from {before.repository} to {current.repository}"
                )
            if current.workflow != before.workflow:
                findings.append(
                    f"workflow changed from {before.workflow} to {current.workflow}"
                )
    if before is not None and before.trusted_publisher and not current.trusted_publisher:
        findings.append(f"{previous} used trusted publishing and {version} does not")

    if current.repository and expected_repo:
        compared.append("--repo")
        if current.repository != normalise_repo(expected_repo):
            findings.append(
                f"built from {current.repository}, not {normalise_repo(expected_repo)}"
            )
    if current.repository and expected_workflow:
        compared.append("--workflow")
        if current.workflow != expected_workflow:
            findings.append(f"built by {current.workflow}, not {expected_workflow}")

    for finding in findings:
        print(f"❌ {finding}")
    if not findings and not absent:
        against = f" and matches {' and '.join(compared)}" if compared else ""
        print(f"✅ {name}@{version}'s provenance is for its own tarball{against}")
    return EXIT_FINDINGS if findings else EXIT_CLEAN


# ---------------------------------------------------------------------------- diff


def tarball(
    name: str, version: str, get_json: FetchJson, get_bytes: FetchBytes, max_bytes: int
) -> tuple[dict[str, bytes], bool]:
    """A release's files keyed by path inside the package, and whether it matched the registry's sha512."""
    manifest = get_json(version_url(name, version))
    url = registry_url(manifest.get("dist", {}).get("tarball", ""))
    body = get_bytes(url, max_bytes)
    matched = hashlib.sha512(body).hexdigest() == integrity_hex(manifest)
    files = {}
    try:
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:gz") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                # npm packs everything under one top-level directory, usually `package/`.
                _, _, inner = member.name.partition("/")
                handle = archive.extractfile(member)
                files[inner or member.name] = handle.read() if handle else b""
    except (tarfile.TarError, gzip.BadGzipFile, EOFError) as exc:
        raise CheckError(f"could not read the tarball for {name}@{version}: {exc}") from exc
    return files, matched


def as_text(content: bytes) -> str | None:
    """`content` decoded as UTF-8, or None where it is binary."""
    if b"\0" in content:
        return None
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def lifecycle_scripts(files: dict[str, bytes]) -> dict[str, str]:
    """The install scripts a release runs, `binding.gyp`'s implicit one included."""
    scripts = {}
    try:
        manifest = json.loads(files.get("package.json", b"{}"))
    except ValueError:
        manifest = {}
    declared = manifest.get("scripts", {}) if isinstance(manifest, dict) else {}
    for name in LIFECYCLE_SCRIPTS:
        if isinstance(declared, dict) and name in declared:
            scripts[name] = str(declared[name])
    # npm runs `node-gyp rebuild` only where the package declares neither of these itself.
    if GYP_FILE in files and "install" not in scripts and "preinstall" not in scripts:
        scripts["install"] = f"node-gyp rebuild (implied by {GYP_FILE})"
    return scripts


def version_only_change(path: str, before: str, after: str, old: str, new: str) -> bool:
    """Whether the only change from `before` to `after` is `old` becoming `new`.

    `package.json` is compared as data with its `version` field set aside, so a dependency
    that happens to move between the same two numbers is still a change. Elsewhere `old`
    must stand alone, so `11.0.0` does not count as a mention of `1.0.0`.
    """
    if path == "package.json":
        try:
            before_data, after_data = json.loads(before), json.loads(after)
        except ValueError:
            return False
        if not isinstance(before_data, dict) or not isinstance(after_data, dict):
            return False
        before_data.pop("version", None)
        after_data.pop("version", None)
        return before_data == after_data
    standalone = re.compile(rf"(?<![\w.]){re.escape(old)}(?![\w.])")
    return standalone.sub(new, before) == after


def listed(title: str, paths: list[str]) -> list[str]:
    """A titled list of paths, cut at MAX_LISTED_FILES with a count of the rest."""
    if not paths:
        return []
    lines = [f"{title} ({len(paths)}):"]
    lines += [f"  {path}" for path in paths[:MAX_LISTED_FILES]]
    if len(paths) > MAX_LISTED_FILES:
        lines.append(f"  … and {len(paths) - MAX_LISTED_FILES} more")
    return lines


def run_diff(
    name: str,
    old: str,
    new: str,
    get_json: FetchJson,
    get_bytes: FetchBytes,
    max_bytes: int,
    max_lines: int,
) -> int:
    """Report what changed between two published tarballs of `name`."""
    old_files, old_matched = tarball(name, old, get_json, get_bytes, max_bytes)
    new_files, new_matched = tarball(name, new, get_json, get_bytes, max_bytes)
    findings = []
    for version, matched in ((old, old_matched), (new, new_matched)):
        if not matched:
            findings.append(f"{name}@{version}'s download does not match the registry's sha512")

    old_scripts = lifecycle_scripts(old_files)
    new_scripts = lifecycle_scripts(new_files)
    for script, command in new_scripts.items():
        if old_scripts.get(script) != command:
            findings.append(f"install script {script} is new or changed: {command}")
    for script in sorted(old_scripts.keys() - new_scripts.keys()):
        print(f"⚠️ install script {script} was removed")

    added = sorted(new_files.keys() - old_files.keys())
    removed = sorted(old_files.keys() - new_files.keys())
    version_only, binary, changed = [], [], []
    for path in sorted(old_files.keys() & new_files.keys()):
        before, after = old_files[path], new_files[path]
        if before == after:
            continue
        before_text, after_text = as_text(before), as_text(after)
        if before_text is None or after_text is None:
            binary.append(path)
        elif version_only_change(path, before_text, after_text, old, new):
            version_only.append(path)
        else:
            changed.append((path, before_text, after_text))

    print(f"{name} {old} → {new}: {len(old_files)} → {len(new_files)} files")
    for line in (
        listed("Added", added)
        + listed("Removed", removed)
        + listed("Changed in the version number only", version_only)
        + listed("Binary files changed", binary)
        + listed("Changed", [path for path, _, _ in changed])
    ):
        print(line)

    diff = []
    for path, before_text, after_text in changed:
        diff += difflib.unified_diff(
            before_text.splitlines(),
            after_text.splitlines(),
            f"{old}/{path}",
            f"{new}/{path}",
            lineterm="",
        )
    for line in diff[:max_lines]:
        print(line)
    if len(diff) > max_lines:
        print(
            f"⏭️ diff cut at --max-lines {max_lines}; {len(diff) - max_lines} more lines unshown"
        )

    for finding in findings:
        print(f"❌ {finding}")
    if findings or added or removed or binary or changed:
        return EXIT_FINDINGS
    print("✅ every change is the version number")
    return EXIT_CLEAN


# ---------------------------------------------------------------------------- CLI


class Parser(argparse.ArgumentParser):
    """An argument parser whose usage errors exit EXIT_USAGE, not argparse's 2."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        sys.exit(EXIT_USAGE)


def non_negative(text: str) -> int:
    """An argument that must be a whole number, 0 or more."""
    value = int(text)
    if value < 0:
        raise ValueError(text)
    return value


def positive(text: str) -> int:
    """An argument that must be a whole number, 1 or more."""
    value = int(text)
    if value < 1:
        raise ValueError(text)
    return value


def build_parser() -> Parser:
    """The command line: one subcommand per check."""
    parser = Parser(prog="check.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    digests = commands.add_parser("digests", help="check action digests against their tags")
    digests.add_argument("paths", nargs="+", help="workflow or action files to read")

    provenance = commands.add_parser("provenance", help="check an npm release's provenance")
    provenance.add_argument("spec", help="NAME@VERSION")
    provenance.add_argument("--previous", help="a prior version whose source it should share")
    provenance.add_argument("--repo", help="the expected source repository, OWNER/REPO")
    provenance.add_argument("--workflow", help="the expected workflow path in that repository")

    diff = commands.add_parser("diff", help="diff two published npm tarballs")
    diff.add_argument("name", help="the npm package name")
    diff.add_argument("old", help="the version being replaced")
    diff.add_argument("new", help="the version replacing it")
    diff.add_argument("--max-bytes", type=positive, default=DEFAULT_MAX_BYTES)
    diff.add_argument("--max-lines", type=non_negative, default=DEFAULT_MAX_LINES)
    return parser


def main(
    argv: list[str],
    get_json: FetchJson = fetch_json,
    get_bytes: FetchBytes = fetch_bytes,
    lookup: LsRemote = ls_remote,
) -> int:
    """Run one check and return its exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "digests":
            return run_digests(args.paths, lookup)
        if args.command == "provenance":
            return run_provenance(args.spec, args.repo, args.workflow, args.previous, get_json)
        return run_diff(
            args.name, args.old, args.new, get_json, get_bytes, args.max_bytes, args.max_lines
        )
    except UsageError as exc:
        print(f"check.py: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except CheckError as exc:
        print(f"❌ check failed: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        # A registry answer of an unexpected shape fails the run: exiting 1 with a
        # traceback would pass it off as findings.
        print(f"❌ check failed unexpectedly: {exc!r}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
