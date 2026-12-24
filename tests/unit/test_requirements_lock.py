"""Consistency guard for ``requirements.lock`` (audit e5b77d7 finding #5).

``requirements.lock`` is the hash-pinned dependency manifest the Docker image
installs with ``pip --require-hashes`` (see Dockerfile + tools/
gen_requirements_lock.sh) so the shipped container's dependency input set is
constrained and integrity-verified rather than re-resolved from pyproject's
ranges at build time.

This guard does NOT re-resolve (that would flake every time an upstream release
lands).  It asserts the committed lock stays *consistent* with the declared
dependencies: every direct dependency in ``pyproject.toml`` is present in the
lock at a version its specifier allows, and every pinned line carries a hash.
So a dep added / removed / range-tightened in pyproject without regenerating the
lock (e.g. a dependency-bot bump that would otherwise silently ship a stale pin)
turns CI red, pointing at ``tools/gen_requirements_lock.sh``.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_PYPROJECT = _ROOT / "pyproject.toml"
_LOCK = _ROOT / "requirements.lock"
_DOCKERFILE = _ROOT / "Dockerfile"
_LOCK_SCRIPT = _ROOT / "tools" / "gen_requirements_lock.sh"
_REQUIREMENTS_IN = _ROOT / "requirements.in"

#: ``python:<tag>@sha256:<64-hex>`` — the base-image digest pin.
_BASE_DIGEST_RE = re.compile(r"python:[^@\s\"']+@sha256:([0-9a-f]{64})")

#: The script's ``BASE=`` tag: ``python:<x.y.z>-slim-<debian release>@``.
_BASE_TAG_RE = re.compile(r"BASE=\"python:(\d+\.\d+\.\d+)-slim-([a-z]+)@sha256:")

#: The glibc each Debian release ships, as a manylinux tag writes it.
#: Debian 12 "bookworm" ships glibc 2.36.
_GLIBC_OF_DEBIAN = {"bookworm": "2_36"}

#: A pinned line: ``name==version \`` (uv strips extras from a pin).
_PIN_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+?)\s*\\?\s*$")


def _direct_deps() -> list[Requirement]:
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    return [Requirement(d) for d in data["project"]["dependencies"]]


def _locked_versions() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in _LOCK.read_text(encoding="utf-8").splitlines():
        m = _PIN_RE.match(line)
        if m:
            out[canonicalize_name(m.group(1))] = m.group(2)
    return out


def test_lock_exists_and_is_hash_pinned() -> None:
    assert _LOCK.is_file(), "requirements.lock missing -- run tools/gen_requirements_lock.sh"
    text = _LOCK.read_text(encoding="utf-8")
    pinned = len(_locked_versions())
    hashes = text.count("--hash=sha256:")
    assert pinned >= len(_direct_deps()), f"lock pins only {pinned} packages -- looks truncated"
    assert hashes >= pinned, (
        f"lock has {hashes} hashes for {pinned} pinned packages -- every pin must carry a "
        "--hash (regenerate with --generate-hashes via tools/gen_requirements_lock.sh)"
    )


def test_every_direct_dependency_is_locked_and_satisfied() -> None:
    locked = _locked_versions()
    problems: list[str] = []
    for req in _direct_deps():
        name = canonicalize_name(req.name)
        if name not in locked:
            problems.append(f"{req.name}: declared in pyproject but absent from requirements.lock")
            continue
        ver = locked[name]
        if not req.specifier.contains(ver, prereleases=True):
            problems.append(f"{req.name}: locked {ver} does not satisfy pyproject specifier '{req.specifier}'")
    assert not problems, (
        "requirements.lock is out of sync with pyproject.toml dependencies "
        "(regenerate with tools/gen_requirements_lock.sh):\n  " + "\n  ".join(problems)
    )


def test_requirements_in_is_pyproject_dependencies() -> None:
    """``requirements.in``, the source the lock is resolved from, is
    pyproject's ``[project.dependencies]``, verbatim and in order.  It is a
    file of its own because the lock's header names it, and Renovate re-runs
    that header's command; the script refuses to lock a stale one, and this
    holds it in CI."""
    lines = [
        ln.strip()
        for ln in _REQUIREMENTS_IN.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    declared = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))["project"]["dependencies"]
    assert lines == declared, (
        "requirements.in is not pyproject.toml's [project.dependencies], verbatim and in order: "
        "copy the list across, then run tools/gen_requirements_lock.sh"
    )


def test_lock_targets_the_runtime_python() -> None:
    """The lock must be resolved for the deploy platform: the CPython minor
    and the glibc of the digest-pinned base image the Dockerfile builds on.
    A lock resolved for another Python or OS carries the wrong wheels and
    would break ``pip --require-hashes`` in the image build.  The header is
    uv's, and its command is the one the script runs, read here from the
    script's ``BASE=`` tag with a table of this test's own."""
    lines = _LOCK.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# This file was autogenerated by uv via the following command:", (
        "requirements.lock does not carry uv's header -- regenerate it with "
        "tools/gen_requirements_lock.sh"
    )
    words = lines[1].lstrip("#").split()
    assert words[:3] == ["uv", "pip", "compile"], f"unexpected command in the header: {lines[1]!r}"

    def option(name: str) -> str | None:
        return words[words.index(name) + 1] if name in words else None

    tag = _BASE_TAG_RE.search(_LOCK_SCRIPT.read_text(encoding="utf-8"))
    assert tag is not None, "no `BASE=\"python:<tag>@sha256:...\"` in gen_requirements_lock.sh"
    version, release = tag.group(1), tag.group(2)
    assert release in _GLIBC_OF_DEBIAN, (
        f"no glibc known for Debian {release!r}: add it here and in gen_requirements_lock.sh"
    )
    want = {
        "--python-version": version.rsplit(".", 1)[0],
        "--python-platform": f"x86_64-manylinux_{_GLIBC_OF_DEBIAN[release]}",
        "--output-file": "requirements.lock",
    }
    got = {name: option(name) for name in want}
    assert got == want, (
        f"the lock was resolved for {got}, not for the base image ({want}) -- "
        "regenerate it with tools/gen_requirements_lock.sh"
    )
    assert "--generate-hashes" in words, "the lock was resolved without --generate-hashes"
    assert "--no-build" in words, (
        "the lock was resolved without --no-build, which lets a package's own code run "
        "to read its metadata"
    )
    assert words[-1] == "requirements.in", "the lock's source is not requirements.in"


def test_lock_script_base_digest_matches_dockerfile() -> None:
    """``tools/gen_requirements_lock.sh``'s ``BASE=`` image digest must equal
    the ``FROM`` digest in the Dockerfile (P9c).  The script comment requires
    keeping them "in lock-step"; a base bump that touches the Dockerfile but not
    the script would resolve the lock for the OLD image's Python (wrong-platform
    wheels), surfacing only as a ``--require-hashes`` failure at the next image
    build.  Renovate moves the two in one branch (renovate.json), and
    test_renovate_policy holds its pattern to this pin; this guards the
    invariant the same greppable way test_requirements_lock does for the lock
    itself."""
    df = _BASE_DIGEST_RE.search(_DOCKERFILE.read_text(encoding="utf-8"))
    sh = _BASE_DIGEST_RE.search(_LOCK_SCRIPT.read_text(encoding="utf-8"))
    assert df is not None, "no `python:...@sha256:` FROM digest found in Dockerfile"
    assert sh is not None, "no `BASE=python:...@sha256:` digest found in gen_requirements_lock.sh"
    assert df.group(1) == sh.group(1), (
        "base-image digest drift: Dockerfile FROM pins sha256:"
        f"{df.group(1)} but tools/gen_requirements_lock.sh BASE= pins sha256:"
        f"{sh.group(1)}.  A base bump updated one but not the other; "
        "sync gen_requirements_lock.sh's BASE= to the Dockerfile and regenerate "
        "the lock for the new image."
    )
