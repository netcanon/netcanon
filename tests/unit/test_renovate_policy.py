"""The dependency bot's policy is the one SECURITY.md describes.

Renovate replaced Dependabot when development moved to the forge, and
``renovate.json`` carries over the policy ``.github/dependabot.yml`` held.  A
bare ``config:recommended`` would not have: it has no cooldown, opens a PR at
any time, and reads more than Dependabot did (a workflow's runner label, a
setup action's ``python-version``, the Dockerfile's ``# syntax=`` line, every
file of the demo).  SECURITY.md ("Renovate cooldown") states what the config
promises; this module holds the config to it.

What it does not prove: that Renovate reads the config the way the schema
says.  The config was checked against Renovate's published schema, and the
forge's Renovate reports what it found on the Dependency Dashboard.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_CONFIG = _ROOT / "renovate.json"
_DOCKERFILE = _ROOT / "Dockerfile"
_SKIP = {"node_modules", "__pycache__", "venv", "local", "build", "dist"}

#: What Dependabot watched, by the Renovate manager that reads it, and the
#: custom manager that moves the Python pins tests hold equal to the
#: Dockerfile's.  ``pyproject.toml`` is read by the ``poetry`` manager: the
#: ``pep621`` one does not accept this file, so pinning ``pep621`` here would
#: leave the Python dependencies unwatched with nothing reporting it.
_MANAGERS = {"poetry", "github-actions", "dockerfile", "pip_requirements", "custom.regex"}

#: A manager that reads more than Dependabot did is turned off whole, then
#: turned on for these dependency types only.
_ONLY = {
    "github-actions": {"action", "workflow"},
    "dockerfile": {"stage", "final"},
}

#: A manager turned off whole, then turned on for these files only.  The
#: demo warden's requirements are the one pip requirements file Renovate
#: reads; Dependabot read none.
_ONLY_FILES = {
    "pip_requirements": {"demo/warden/requirements.txt"},
}

#: Renovate's own default pattern for the files ``pip_requirements`` reads.
#: A file named in ``_ONLY_FILES`` that this does not match is read by
#: nothing, with nothing saying so.
_PIP_REQUIREMENTS_DEFAULT = re.compile(r"(^|/)[\w-]*requirements([-._]\w+)?\.(txt|pip)$")

#: Keys that would weaken the cooldown, or merge without review, for whatever a
#: rule matches.  The cooldown is set once, at the top, for everything.
_NOT_IN_A_RULE = {
    "minimumReleaseAge",
    "minimumReleaseAgeBehaviour",
    "internalChecksFilter",
    "automerge",
    "platformAutomerge",
}


def _config() -> dict:
    return json.loads(_CONFIG.read_text(encoding="utf-8"))


def test_one_bot() -> None:
    assert _CONFIG.is_file()
    assert not (_ROOT / ".github" / "dependabot.yml").exists(), (
        "a Dependabot config is back beside renovate.json: two bots with two "
        "policies, and SECURITY.md describes one"
    )


def test_the_cooldown() -> None:
    cfg = _config()
    assert cfg["minimumReleaseAge"] == "7 days"
    # Strict: a release still inside the 7 days gets no branch at all, rather
    # than a PR for the newest version marked pending.
    assert cfg["internalChecksFilter"] == "strict"
    # Stated, not left to a default a fleet-wide setting could change: a
    # release with no timestamp is held, never raised early.
    assert cfg["minimumReleaseAgeBehaviour"] == "timestamp-required"
    assert not cfg.get("automerge", False)


@pytest.mark.parametrize("where", ["packageRules", "customManagers"])
def test_no_rule_weakens_it(where: str) -> None:
    for i, rule in enumerate(_config().get(where, [])):
        found = _NOT_IN_A_RULE & set(rule)
        assert not found, f"{where}[{i}] sets {sorted(found)}"


def test_the_managers_are_pinned() -> None:
    assert set(_config()["enabledManagers"]) == _MANAGERS


@pytest.mark.parametrize("manager", sorted(_ONLY))
def test_a_wide_manager_is_off_but_for_what_dependabot_read(manager: str) -> None:
    rules = [r for r in _config()["packageRules"] if r.get("matchManagers") == [manager]]
    switches = [r for r in rules if "enabled" in r]
    off = switches[0]
    assert off["enabled"] is False
    assert set(off) <= {"description", "matchManagers", "enabled"}, (
        f"the rule that turns {manager} off must match nothing else, or it "
        f"leaves the rest of the manager on"
    )
    ons = [r for r in switches[1:] if r["enabled"]]
    assert ons, f"{manager} is never turned back on"
    for rule in ons:
        assert set(rule.get("matchDepTypes", [])) == _ONLY[manager]


@pytest.mark.parametrize("manager", sorted(_ONLY_FILES))
def test_a_manager_for_one_file_is_off_but_for_that_file(manager: str) -> None:
    rules = [r for r in _config()["packageRules"] if r.get("matchManagers") == [manager]]
    switches = [r for r in rules if "enabled" in r]
    assert switches, f"{manager} is never turned off, so it reads every file it matches"
    off = switches[0]
    assert off["enabled"] is False
    assert set(off) <= {"description", "matchManagers", "enabled"}
    ons = [r for r in switches[1:] if r["enabled"]]
    assert ons, f"{manager} is never turned back on"
    for rule in ons:
        assert set(rule.get("matchFileNames", [])) == _ONLY_FILES[manager]
    for name in _ONLY_FILES[manager]:
        assert (_ROOT / name).is_file(), f"{name} is gone: the rule reads nothing"
        assert _PIP_REQUIREMENTS_DEFAULT.search(name), name


def test_the_warden_bumps_come_as_one_pr() -> None:
    """Every update of the warden's pins lands in one weekly PR, a major
    one included: each PR is a full CI run on the shared runners, and the
    first pass over four pins is not to open a PR for each."""
    rules = [
        r for r in _config()["packageRules"]
        if r.get("matchManagers") == ["pip_requirements"] and r.get("enabled")
    ]
    assert rules
    for rule in rules:
        assert rule.get("groupName") == "demo-warden"
        assert rule.get("separateMajorMinor") is False
        assert rule.get("schedule") == ["* * * * 1"]


def test_the_warden_pins_are_exact() -> None:
    """Renovate moves an exact pin to the new version; a range it would
    widen or leave, and the warden image would install whatever the range
    let in on the day it was built."""
    lines = [
        ln.strip() for ln in (_ROOT / "demo/warden/requirements.txt").read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.lstrip().startswith("#")
    ]
    assert lines
    for ln in lines:
        assert re.fullmatch(r"[A-Za-z0-9._-]+(\[[A-Za-z0-9,._-]+\])?==[0-9][A-Za-z0-9.]*", ln), ln


def _tree() -> list[Path]:
    """The repository's files, without a checkout's own clutter (a virtualenv,
    caches, git's directory) -- which Renovate does not see either."""
    out = []
    for top, dirs, files in os.walk(_ROOT):
        dirs[:] = [d for d in dirs if d not in _SKIP and (not d.startswith(".") or d == ".github")]
        out += [Path(top) / f for f in files]
    return out


def _from_image() -> str:
    images = set(re.findall(r"^FROM\s+(\S+)", _DOCKERFILE.read_text(encoding="utf-8"), re.MULTILINE))
    assert len(images) == 1, images
    return images.pop()


def test_the_pins_held_to_the_dockerfile_are_ones_it_reads() -> None:
    """Each custom pattern finds exactly the pin it is for, in each file it
    names, and that pin is the Dockerfile's base -- same name, same value, so
    Renovate puts the two in one branch and the tests that hold them equal
    stay green.  A pattern that matched nothing would leave the pin to be
    moved by hand with nothing saying so."""
    expected = _from_image()
    managers = _config()["customManagers"]
    assert managers
    for cm in managers:
        files = [
            p for p in _tree()
            if any(re.search(pat.strip("/"), p.relative_to(_ROOT).as_posix())
                   for pat in cm["managerFilePatterns"])
        ]
        assert files, cm["managerFilePatterns"]
        for pattern in cm["matchStrings"]:
            # Renovate's (?<name>...) is Python's (?P<name>...).
            compiled = re.compile(re.sub(r"\(\?<(?=[A-Za-z])", "(?P<", pattern))
            for f in files:
                hits = list(compiled.finditer(f.read_text(encoding="utf-8")))
                assert len(hits) == 1, (f.name, len(hits))
                h = hits[0]
                assert f"{h['depName']}:{h['currentValue']}@{h['currentDigest']}" == expected, f.name
