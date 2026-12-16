"""Supply-chain checks on a dependency update, for the dependency-supply-chain-check skill.

Five subcommands, each named for the ecosystem it covers, and each of which reports and
changes nothing:

- ``actions-digests``: every GitHub Action pinned to a commit digest in the files named
  must match the upstream tag its version comment names, read with ``git ls-remote``.
- ``npm-provenance``: an npm release must carry SLSA provenance for its own tarball,
  built from the expected repository and workflow.
- ``npm-diff``: what changed between two published npm tarballs, with install-time
  scripts called out and changes that only bump the version number set aside.
- ``pypi-provenance``: every file of a PyPI release must carry an attestation for its own
  digest, published from the expected repository and workflow.
- ``pypi-diff``: what changed between two PyPI releases, sdist to sdist and wheel to
  wheel, with code that runs on build or at Python start called out.

No other ecosystem has a subcommand, so there is no run that could pass one by default.

Standard library only, so the skill runs it as ``python3 check.py`` with nothing to
install. It acts on the caller's tree (ADR 024) and needs no root to do it:
``actions-digests`` reads each path exactly as given, relative to the working directory,
and the tool reads nothing else on disk, its own directory included. Network access goes
to registry.npmjs.org and pypi.org over HTTPS and to github.com through ``git ls-remote``.

The tool reads a provenance statement and ties it to the file by digest. It does not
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
import platform
import re
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import NoReturn

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_FAILED = 2
EXIT_USAGE = 3

REGISTRY = "https://registry.npmjs.org"
REGISTRY_HOST = "registry.npmjs.org"
PYPI = "https://pypi.org"
PYPI_FILES_HOST = "files.pythonhosted.org"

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

# A project name as PEP 508 allows it.
PYPI_NAME_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")
# The runs of separators PEP 503 folds into one hyphen.
PYPI_SEPARATORS_RE = re.compile(r"[-_.]+")

# Wheel files Python runs at every interpreter start once installed, wherever the wheel
# puts them on `sys.path`: its root, or its `.data/purelib` or `.data/platlib` directory.
STARTUP_FILE_RE = re.compile(
    r"^(?:[^/]+\.data/(?:purelib|platlib)/)?(?:[^/]+\.pth|sitecustomize\.py|usercustomize\.py)$"
)
# A wheel platform tag's family, version and architecture, as `manylinux_2_28_x86_64`.
PLATFORM_TAG_RE = re.compile(
    r"^(?P<family>manylinux|musllinux|macosx)_(?P<major>\d+)_(?P<minor>\d+)_(?P<arch>\w+)$"
)
# The versions of glibc the legacy manylinux tags stand for (PEP 600).
LEGACY_MANYLINUX = {"manylinux1": (2, 5), "manylinux2010": (2, 12), "manylinux2014": (2, 17)}
# The macOS architectures a wheel's architecture covers, beyond its own.
MACOS_ARCHES = {"universal2": {"arm64", "x86_64"}, "intel": {"x86_64"}}
# `platform.machine()` names that wheel tags spell differently.
MACHINES = {"amd64": "x86_64", "arm64": "aarch64"}

# A wheel's `.dist-info` or `.data` directory, whose name carries the version.
WHEEL_DIR_RE = re.compile(r"^(?P<name>[^/]+)-[^-/]+\.(?P<kind>dist-info|data)(?P<rest>/.*)$")
# The `[build-system]` table of a `pyproject.toml`, up to the next table.
BUILD_SYSTEM_RE = re.compile(
    r"^\[build-system\][^\n]*\n(?P<body>(?:(?!\[).*\n?)*)", re.MULTILINE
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


class NotFound(CheckError):
    """The server answered 404: what was asked for does not exist."""


class UsageError(Exception):
    """The arguments name something the tool cannot check."""


# ---------------------------------------------------------------------------- network


def fetch_json(url: str) -> dict:
    """GET `url` and parse its JSON body."""
    try:
        with urllib.request.urlopen(url, timeout=NETWORK_TIMEOUT) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            raise NotFound(f"no such URL {url}") from exc
        raise CheckError(f"could not read {url}: {exc}") from exc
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
    """What one release's provenance claims, read from its statement or attestations."""

    repository: str | None = None
    workflow: str | None = None
    environment: str | None = None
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


def require_source(expected_repo: str | None, previous: str | None) -> None:
    """Refuse a provenance run with nothing to compare the release against."""
    if expected_repo is None and previous is None:
        raise UsageError("give --repo, --previous, or both, so there is a source to compare")


def compare_sources(
    label: str,
    subject: str,
    version: str,
    previous: str | None,
    current: Provenance,
    before: Provenance | None,
    expected_repo: str | None,
    expected_workflow: str | None,
) -> int:
    """Report `current` against `before` and the expected source, returning the exit code.

    `label` names the release as its ecosystem writes it and `subject` says what its
    provenance covers, so npm and PyPI share one comparison.
    """
    findings = list(current.findings)
    if before is not None:
        # A gap in the old release's provenance says nothing against the new one.
        for finding in before.findings:
            print(f"⚠️ {finding}")

    # Many packages never publish provenance. Its absence is a finding when a source was
    # named to compare against, or when the previous release had it.
    absent = current.repository is None and not current.findings
    if absent and (expected_repo is not None or (before and before.repository)):
        findings.append(f"{label} carries no provenance")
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
        print(f"✅ {label}'s provenance is for its own {subject}{against}")
    return EXIT_FINDINGS if findings else EXIT_CLEAN


def run_provenance(
    spec: str,
    expected_repo: str | None,
    expected_workflow: str | None,
    previous: str | None,
    get_json: FetchJson,
) -> int:
    """Check one npm release's provenance against the expected source, or the previous one's."""
    name, version = split_spec(spec)
    require_source(expected_repo, previous)

    current = read_provenance(name, version, get_json)
    for line in describe(name, version, current):
        print(line)
    before = None
    if previous is not None:
        before = read_provenance(name, previous, get_json)
        for line in describe(name, previous, before):
            print(line)
    return compare_sources(
        f"{name}@{version}",
        "tarball",
        version,
        previous,
        current,
        before,
        expected_repo,
        expected_workflow,
    )


# ----------------------------------------------------------------------------- PyPI


def split_pypi_spec(spec: str) -> tuple[str, str]:
    """`name==version` as its two parts."""
    name, equals, version = spec.partition("==")
    if not equals or not PYPI_NAME_RE.match(name) or not version or "=" in version:
        raise UsageError(f"{spec!r} is not NAME==VERSION")
    return name, version


def pypi_project(name: str) -> str:
    """`name` normalised as PEP 503 does, for a URL."""
    return PYPI_SEPARATORS_RE.sub("-", name).lower()


def pypi_release_url(name: str, version: str) -> str:
    """PyPI's JSON API URL for one release, which lists its files."""
    return f"{PYPI}/pypi/{pypi_project(name)}/{urllib.parse.quote(version)}/json"


def pypi_provenance_url(name: str, version: str, filename: str) -> str:
    """PyPI's integrity API URL for one file's attestations (PEP 740)."""
    quoted = "/".join(urllib.parse.quote(part, safe="") for part in (version, filename))
    return f"{PYPI}/integrity/{pypi_project(name)}/{quoted}/provenance"


def attested_files(provenance: dict) -> set[tuple[str, str]]:
    """Every (filename, sha256) a file's attestations name as their subject."""
    subjects = set()
    for bundle in provenance["attestation_bundles"]:
        for attestation in bundle["attestations"]:
            statement = json.loads(
                base64.b64decode(attestation["envelope"]["statement"], validate=True)
            )
            for subject in statement["subject"]:
                subjects.add((subject["name"], subject["digest"].get("sha256")))
    return subjects


def publishers(provenance: dict) -> set[tuple[str | None, str | None, str | None, str | None]]:
    """Every (kind, repository, workflow, environment) a file's attestations name."""
    found = set()
    for bundle in provenance["attestation_bundles"]:
        publisher = bundle["publisher"]
        # GitHub names its workflow `workflow`, GitLab `workflow_filepath`; Google has
        # no repository, only the service account that published.
        found.add(
            (
                publisher.get("kind"),
                normalise_repo(publisher.get("repository") or publisher.get("email")),
                publisher.get("workflow") or publisher.get("workflow_filepath"),
                publisher.get("environment"),
            )
        )
    return found


def read_pypi_provenance(name: str, version: str, get_json: FetchJson) -> Provenance:
    """Read every file of `name==version`'s attestations, recording a finding for each gap."""
    label = f"{name}=={version}"
    files = get_json(pypi_release_url(name, version))["urls"]
    if not files:
        raise CheckError(f"{label} has no files on PyPI")
    result = Provenance()
    unattested = []
    sources = set()
    try:
        for file in files:
            filename = file["filename"]
            try:
                provenance = get_json(pypi_provenance_url(name, version, filename))
            except NotFound:
                unattested.append(filename)
                continue
            if not provenance["attestation_bundles"]:
                unattested.append(filename)
                continue
            if (filename, file["digests"]["sha256"]) not in attested_files(provenance):
                result.findings.append(f"{filename}'s attestation is for another file")
            sources |= publishers(provenance)
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CheckError(f"could not read the provenance of {label}: {exc!r}") from exc

    if not sources:
        # Whether no attestations is a finding depends on the comparison; the caller decides.
        return result
    if unattested:
        result.findings.append(
            f"{label} has unattested files beside attested ones: {', '.join(unattested)}"
        )
    if len(sources) > 1:
        named = "; ".join(
            " ".join(str(part) for part in source[:3]) for source in sorted(sources, key=str)
        )
        result.findings.append(f"{label}'s files came from more than one publisher: {named}")
    kind, result.repository, result.workflow, result.environment = min(sources, key=str)
    result.builder = kind
    return result


def describe_pypi(label: str, provenance: Provenance) -> list[str]:
    """The report lines for one PyPI release's attestations."""
    if provenance.repository is None:
        return [f"{label}: no attestations"]
    return [
        f"{label}: published by trusted publishing from {provenance.builder}",
        f"  repository {provenance.repository}, workflow {provenance.workflow}",
        f"  environment {provenance.environment or 'none'}",
    ]


def run_pypi_provenance(
    spec: str,
    expected_repo: str | None,
    expected_workflow: str | None,
    previous: str | None,
    get_json: FetchJson,
) -> int:
    """Check one PyPI release's attestations against the expected source, or the previous one's.

    PyPI accepts attestations only through trusted publishing, so an attested release is
    a trusted-published one and the trusted-publishing comparison npm needs has no PyPI
    counterpart: losing it is losing the attestations, which `compare_sources` reports.
    """
    name, version = split_pypi_spec(spec)
    require_source(expected_repo, previous)

    current = read_pypi_provenance(name, version, get_json)
    for line in describe_pypi(f"{name}=={version}", current):
        print(line)
    before = None
    if previous is not None:
        before = read_pypi_provenance(name, previous, get_json)
        for line in describe_pypi(f"{name}=={previous}", before):
            print(line)
    return compare_sources(
        f"{name}=={version}",
        "files",
        version,
        previous,
        current,
        before,
        expected_repo,
        expected_workflow,
    )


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


@dataclass
class Changes:
    """How two versions of one package's files differ, sorted into what a reviewer reads."""

    added: list[str]
    removed: list[str]
    version_only: list[str]
    binary: list[str]
    changed: list[tuple[str, str, str]]

    def any(self) -> bool:
        """Whether anything changed beyond the version number."""
        return bool(self.added or self.removed or self.binary or self.changed)

    def report(self) -> list[str]:
        """The file lists, each titled and cut at MAX_LISTED_FILES."""
        return (
            listed("Added", self.added)
            + listed("Removed", self.removed)
            + listed("Changed in the version number only", self.version_only)
            + listed("Binary files changed", self.binary)
            + listed("Changed", [path for path, _, _ in self.changed])
        )

    def diff(self, before_prefix: str, after_prefix: str) -> list[str]:
        """A unified diff of every changed text file."""
        lines = []
        for path, before_text, after_text in self.changed:
            lines += difflib.unified_diff(
                before_text.splitlines(),
                after_text.splitlines(),
                f"{before_prefix}/{path}",
                f"{after_prefix}/{path}",
                lineterm="",
            )
        return lines


def compare_files(
    old: str, new: str, old_files: dict[str, bytes], new_files: dict[str, bytes]
) -> Changes:
    """Sort the differences between two versions' files, setting version bumps aside."""
    changes = Changes(
        added=sorted(new_files.keys() - old_files.keys()),
        removed=sorted(old_files.keys() - new_files.keys()),
        version_only=[],
        binary=[],
        changed=[],
    )
    for path in sorted(old_files.keys() & new_files.keys()):
        before, after = old_files[path], new_files[path]
        if before == after:
            continue
        before_text, after_text = as_text(before), as_text(after)
        if before_text is None or after_text is None:
            changes.binary.append(path)
        elif version_only_change(path, before_text, after_text, old, new):
            changes.version_only.append(path)
        else:
            changes.changed.append((path, before_text, after_text))
    return changes


def print_diff(diff: list[str], max_lines: int) -> None:
    """Print `diff` up to `max_lines`, then count what was left out."""
    for line in diff[:max_lines]:
        print(line)
    if len(diff) > max_lines:
        print(
            f"⏭️ diff cut at --max-lines {max_lines}; {len(diff) - max_lines} more lines unshown"
        )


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

    changes = compare_files(old, new, old_files, new_files)
    print(f"{name} {old} → {new}: {len(old_files)} → {len(new_files)} files")
    for line in changes.report():
        print(line)
    print_diff(changes.diff(old, new), max_lines)

    for finding in findings:
        print(f"❌ {finding}")
    if findings or changes.any():
        return EXIT_FINDINGS
    print("✅ every change is the version number")
    return EXIT_CLEAN


# ------------------------------------------------------------------------ PyPI diff


@dataclass
class Artefact:
    """One file of a PyPI release: its sdist, or one of its wheels."""

    filename: str
    sha256: str
    url: str


@dataclass(frozen=True)
class Target:
    """The environment a wheel is picked for: a CPython version and a platform tag."""

    python: tuple[int, int]
    platform: str

    def __str__(self) -> str:
        return f"Python {self.python[0]}.{self.python[1]} on {self.platform}"


def detect_platform(
    system: str | None = None,
    machine: str | None = None,
    libc: str | None = None,
    mac_version: str | None = None,
) -> str:
    """The wheel platform tag of the machine the tool runs on.

    Each argument stands in for what the environment reports, so a test can give any
    machine; left out, it is read from the environment.
    """
    system = sys.platform if system is None else system
    machine = (platform.machine() if machine is None else machine).lower()
    if system.startswith("linux"):
        if libc is None:
            try:
                libc = os.confstr("CS_GNU_LIBC_VERSION") or ""
            except (OSError, ValueError):
                # musl and other C libraries have no such name.
                libc = ""
        name, _, version = libc.partition(" ")
        major, _, minor = version.partition(".")
        if name != "glibc" or not major.isdigit() or not minor.split(".")[0].isdigit():
            raise UsageError("could not detect this machine's glibc; give --platform")
        arch = MACHINES.get(machine, machine)
        return f"manylinux_{major}_{minor.split('.')[0]}_{arch}"
    if system == "darwin":
        version = platform.mac_ver()[0] if mac_version is None else mac_version
        major, _, minor = version.partition(".")
        minor = minor.split(".")[0] or "0"
        if not major.isdigit() or not minor.isdigit():
            raise UsageError("could not detect this Mac's macOS version; give --platform")
        return f"macosx_{major}_{minor}_{machine}"
    if system == "win32":
        return {"amd64": "win_amd64", "x86_64": "win_amd64", "arm64": "win_arm64"}.get(
            machine, "win32"
        )
    raise UsageError(f"could not detect a wheel platform for {system}; give --platform")


def parse_platform(tag: str) -> tuple[str, tuple[int, int], str] | None:
    """A platform tag as (family, version, architecture), or None for one with no version.

    A Windows tag, or a bare `linux_x86_64`, has no version to compare and only matches
    itself.
    """
    for legacy, version in LEGACY_MANYLINUX.items():
        if tag.startswith(f"{legacy}_"):
            return "manylinux", version, tag.removeprefix(f"{legacy}_")
    match = PLATFORM_TAG_RE.match(tag)
    if not match:
        return None
    return match["family"], (int(match["major"]), int(match["minor"])), match["arch"]


def platform_fit(tag: str, target: str) -> tuple[int, int] | None:
    """How well one wheel platform tag fits `target`: None where it doesn't fit at all.

    A fitting tag ranks by the version it needs, so the newest glibc or macOS that the
    target still meets wins, as pip picks it.
    """
    if tag == "any":
        return (0, 0)
    if tag == target:
        return parse_platform(tag)[1] if parse_platform(tag) else (0, 0)
    wheel, wanted = parse_platform(tag), parse_platform(target)
    if wheel is None or wanted is None or wheel[0] != wanted[0] or wheel[1] > wanted[1]:
        return None
    if wheel[2] != wanted[2] and wanted[2] not in MACOS_ARCHES.get(wheel[2], set()):
        return None
    return wheel[1]


def interpreter_fit(python: str, abi: str, target: tuple[int, int]) -> tuple[int, int] | None:
    """How well one wheel's Python and ABI tags fit a CPython version: None where they don't.

    A wheel built for this exact CPython beats one using the stable ABI (`abi3`), which
    beats a pure-Python one; within each, the newest Python it needs wins, then the newest
    platform, much as pip orders them.
    """
    major, minor = target
    match = re.fullmatch(r"(?P<impl>cp|py)(?P<major>\d)(?P<minor>\d*)", python)
    if not match or int(match["major"]) != major:
        return None
    needs = int(match["minor"] or 0)
    if needs > minor:
        return None
    if abi == f"cp{major}{minor}" and match["impl"] == "cp" and needs == minor:
        return (3, needs)
    if abi == "abi3" and match["impl"] == "cp":
        return (2, needs)
    if abi == "none":
        return (1, needs)
    return None


def wheel_fit(filename: str, target: Target) -> tuple | None:
    """How well a wheel fits `target`, from its compressed tag sets: None where it can't.

    A wheel name ends in Python, ABI and platform tags, each of which may list several
    with dots, as in `py2.py3-none-any`; the wheel fits if any combination does.
    """
    python_tags, abi_tags, platform_tags = (
        part.split(".") for part in filename.removesuffix(".whl").split("-")[-3:]
    )
    best = None
    for python in python_tags:
        for abi in abi_tags:
            interpreter = interpreter_fit(python, abi, target.python)
            if interpreter is None:
                continue
            for tag in platform_tags:
                # pip pairs `any` only with no ABI: a built extension needs a platform.
                if tag == "any" and abi != "none":
                    continue
                fit = platform_fit(tag, target.platform)
                if fit is not None:
                    rank = (interpreter[0], tag != "any", interpreter[1], fit)
                    best = rank if best is None or rank > best else best
    return best


def pypi_artefacts(
    name: str, version: str, target: Target, get_json: FetchJson
) -> dict[str, Artefact]:
    """A release's sdist and the one wheel pip would pick for `target`, each where it has one.

    Every other wheel is left alone: it is never installed here, so its downloads and its
    changes are noise.
    """
    files = get_json(pypi_release_url(name, version))["urls"]
    if not files:
        raise CheckError(f"{name}=={version} has no files on PyPI")
    artefacts: dict[str, Artefact] = {}
    best = None
    for file in files:
        artefact = Artefact(file["filename"], file["digests"]["sha256"], file["url"])
        if not artefact.filename.endswith(".whl"):
            artefacts["sdist"] = artefact
            continue
        fit = wheel_fit(artefact.filename, target)
        if fit is not None and (best is None or fit > best):
            best = fit
            artefacts["wheel"] = artefact
    if not artefacts:
        raise CheckError(f"{name}=={version} has no sdist and no wheel for {target}")
    return artefacts


def files_url(url: str) -> str:
    """`url`, once it is confirmed to be an HTTPS address on PyPI's file host."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != PYPI_FILES_HOST:
        raise CheckError(f"{url} is not on {PYPI_FILES_HOST}")
    return url


def unpack(filename: str, body: bytes) -> dict[str, bytes]:
    """An sdist's or wheel's files keyed by a path that leaves out the version.

    An sdist sits under one `NAME-VERSION/` directory, which is dropped. A wheel's
    `.dist-info` and `.data` directories lose their version, and its `RECORD`, which only
    lists every other file's hash, is left out, so a changed file is reported once.
    """
    files = {}
    if filename.endswith((".whl", ".zip")):
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            for info in archive.infolist():
                if not info.is_dir():
                    files[info.filename] = archive.read(info)
    else:
        with tarfile.open(fileobj=io.BytesIO(body), mode="r:*") as archive:
            for member in archive.getmembers():
                if member.isfile():
                    handle = archive.extractfile(member)
                    files[member.name] = handle.read() if handle else b""
    if not filename.endswith(".whl"):
        return {path.partition("/")[2] or path: content for path, content in files.items()}
    unpacked = {}
    for path, content in files.items():
        match = WHEEL_DIR_RE.match(path)
        if match:
            path = f"{match['name']}.{match['kind']}{match['rest']}"
            if match["kind"] == "dist-info" and match["rest"] == "/RECORD":
                continue
        unpacked[path] = content
    return unpacked


def download(
    label: str, artefact: Artefact, get_bytes: FetchBytes, max_bytes: int
) -> tuple[dict[str, bytes], bool]:
    """An artefact's files, and whether its download matched PyPI's sha256."""
    body = get_bytes(files_url(artefact.url), max_bytes)
    matched = hashlib.sha256(body).hexdigest() == artefact.sha256
    try:
        return unpack(artefact.filename, body), matched
    except (tarfile.TarError, zipfile.BadZipFile, gzip.BadGzipFile, EOFError, OSError) as exc:
        raise CheckError(f"could not read {artefact.filename} of {label}: {exc}") from exc


def build_system(files: dict[str, bytes]) -> str | None:
    """The `[build-system]` table of an sdist's `pyproject.toml`, as text, or None."""
    text = as_text(files.get("pyproject.toml", b"")) or ""
    match = BUILD_SYSTEM_RE.search(text)
    return match["body"].strip() if match else None


def install_time_code(
    key: str, old_files: dict[str, bytes], new_files: dict[str, bytes]
) -> list[str]:
    """Findings for code that installing the artefact runs, where it is new or changed.

    An sdist runs its build backend, and `setup.py` with setuptools, whenever pip builds
    it. A wheel runs nothing on install, but a `.pth` file or a `sitecustomize` it ships
    runs at every Python start afterwards.
    """
    findings = []
    if key == "sdist":
        if new_files.get("setup.py") is not None and new_files["setup.py"] != old_files.get(
            "setup.py"
        ):
            findings.append("sdist: build script setup.py is new or changed")
        before, after = build_system(old_files), build_system(new_files)
        if after != before:
            # With no `[build-system]`, pip builds with setuptools and runs `setup.py`.
            table = "; ".join(
                line.strip() for line in (after or "").splitlines() if line.strip()
            )
            findings.append(
                f"sdist: build backend is new or changed: {table or 'none, so setuptools'}"
            )
        return findings
    for path in sorted(new_files):
        if STARTUP_FILE_RE.match(path) and new_files[path] != old_files.get(path):
            findings.append(f"{key}: start-up file {path} is new or changed")
    return findings


def run_pypi_diff(
    name: str,
    old: str,
    new: str,
    target: Target,
    get_json: FetchJson,
    get_bytes: FetchBytes,
    max_bytes: int,
    max_lines: int,
) -> int:
    """Report what changed between two PyPI releases of `name`, as `target` installs them.

    That is the sdist, which pip builds where no wheel fits, and the wheel pip would pick.
    """
    labels = {old: f"{name}=={old}", new: f"{name}=={new}"}
    old_artefacts = pypi_artefacts(name, old, target, get_json)
    new_artefacts = pypi_artefacts(name, new, target, get_json)
    findings = []
    diff = []
    changed = False

    print(f"{name} {old} → {new} for {target}")
    if "wheel" not in old_artefacts and "wheel" not in new_artefacts:
        print(f"⚠️ no wheel of either release fits {target}, so pip builds the sdist")
    for key in ("sdist", "wheel"):
        if key not in old_artefacts and key not in new_artefacts:
            continue
        before, after = old_artefacts.get(key), new_artefacts.get(key)
        files = {old: {}, new: {}}
        for version, artefact in ((old, before), (new, after)):
            if artefact is None:
                continue
            files[version], matched = download(labels[version], artefact, get_bytes, max_bytes)
            if not matched:
                findings.append(f"{artefact.filename} does not match PyPI's sha256")
        # A file with no counterpart is compared with nothing, so its build and start-up
        # code still surfaces.
        findings += install_time_code(key, files[old], files[new])
        names = (
            f"{before.filename if before else 'none'} → {after.filename if after else 'none'}"
        )
        if before is None or after is None:
            changed = True
            print(f"{key}: {names}")
            continue
        changes = compare_files(old, new, files[old], files[new])
        changed = changed or changes.any()
        print(f"{key}: {names}, {len(files[old])} → {len(files[new])} files")
        for line in changes.report():
            print(f"  {line}")
        diff += changes.diff(f"{old}/{key}", f"{new}/{key}")
    print_diff(diff, max_lines)

    for finding in findings:
        print(f"❌ {finding}")
    if findings or changed:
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


def python_version(text: str) -> tuple[int, int]:
    """An argument naming a CPython version as MAJOR.MINOR."""
    major, _, minor = text.partition(".")
    if not major.isdigit() or not minor.isdigit():
        raise ValueError(text)
    return int(major), int(minor)


def build_parser() -> Parser:
    """The command line: one subcommand per check."""
    parser = Parser(prog="check.py", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True, parser_class=Parser)

    digests = commands.add_parser(
        "actions-digests", help="check GitHub Action digests against their tags"
    )
    digests.add_argument("paths", nargs="+", help="workflow or action files to read")

    add_provenance(commands, "npm-provenance", "an npm", "NAME@VERSION")

    diff = commands.add_parser("npm-diff", help="diff two published npm tarballs")
    diff.add_argument("name", help="the npm package name")
    diff.add_argument("old", help="the version being replaced")
    diff.add_argument("new", help="the version replacing it")
    diff.add_argument("--max-bytes", type=positive, default=DEFAULT_MAX_BYTES)
    diff.add_argument("--max-lines", type=non_negative, default=DEFAULT_MAX_LINES)

    add_provenance(commands, "pypi-provenance", "a PyPI", "NAME==VERSION")

    pypi_diff = commands.add_parser("pypi-diff", help="diff two PyPI releases' files")
    pypi_diff.add_argument("name", help="the PyPI project name")
    pypi_diff.add_argument("old", help="the version being replaced")
    pypi_diff.add_argument("new", help="the version replacing it")
    pypi_diff.add_argument("--max-bytes", type=positive, default=DEFAULT_MAX_BYTES)
    pypi_diff.add_argument("--max-lines", type=non_negative, default=DEFAULT_MAX_LINES)
    pypi_diff.add_argument(
        "--python", type=python_version, help="the CPython to pick a wheel for, as 3.13"
    )
    pypi_diff.add_argument(
        "--platform", help="the wheel platform tag to pick for, as manylinux_2_28_x86_64"
    )
    return parser


def add_provenance(
    commands: argparse._SubParsersAction, command: str, ecosystem: str, spec: str
) -> None:
    """Add one ecosystem's provenance subcommand, whose options every ecosystem shares."""
    provenance = commands.add_parser(command, help=f"check {ecosystem} release's provenance")
    provenance.add_argument("spec", help=spec)
    provenance.add_argument("--previous", help="a prior version whose source it should share")
    provenance.add_argument("--repo", help="the expected source repository, OWNER/REPO")
    provenance.add_argument("--workflow", help="the expected workflow in that repository")


def main(
    argv: list[str],
    get_json: FetchJson = fetch_json,
    get_bytes: FetchBytes = fetch_bytes,
    lookup: LsRemote = ls_remote,
) -> int:
    """Run one check and return its exit code."""
    args = build_parser().parse_args(argv)
    try:
        if args.command == "actions-digests":
            return run_digests(args.paths, lookup)
        if args.command == "npm-provenance":
            return run_provenance(args.spec, args.repo, args.workflow, args.previous, get_json)
        if args.command == "pypi-provenance":
            return run_pypi_provenance(
                args.spec, args.repo, args.workflow, args.previous, get_json
            )
        if args.command == "pypi-diff":
            target = Target(
                args.python or sys.version_info[:2], args.platform or detect_platform()
            )
            return run_pypi_diff(
                args.name,
                args.old,
                args.new,
                target,
                get_json,
                get_bytes,
                args.max_bytes,
                args.max_lines,
            )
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
