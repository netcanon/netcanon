"""The gating image scan in ``ci.yml`` installs Trivy itself, from the server it runs on.

``aquasecurity/trivy-action`` installs Trivy through ``aquasecurity/setup-trivy``,
whose install step checks out ``aquasecurity/trivy`` from ``https://github.com``
unless given another server, and trivy-action passes none through.  On a forge
that checkout went to github.com carrying the forge's own job token, and the
scan never ran.  So the smoke job calls setup-trivy itself with
``github-server-url: ${{ github.server_url }}`` -- https://github.com on GitHub,
the forge on a forge -- and tells trivy-action to skip its own setup.

Calling setup-trivy directly loses trivy-action's defaults, and setup-trivy's
own default version is ``latest``: a gate whose scanner floats to whatever was
released last is not the gate that was reviewed.  So the step must state a
version, and the check fails for ``latest`` or none.

setup-trivy's cache steps use ``actions/cache``, which a forge with no cache
service need not have, and a step that cannot be fetched fails the job.  So
``cache`` follows ``vars.NETCANON_TRIVY_CACHE``, ``true`` when unset, as on
GitHub, and such a forge sets it to ``false``.  The check fails for a
``cache`` written in place, which would hold one of the two servers to the
other's answer.

The scan itself fetches Trivy's vulnerability database, and a public registry
that is asked too often refuses, which failed the job.  Trivy tries the places
in ``TRIVY_DB_REPOSITORY`` in order, so the scan step fills it from
``vars.NETCANON_TRIVY_DB_REPOSITORY``, and a forge adds a copy of its own there.
Unset, the variable is an empty string, and whether Trivy reads an empty list
as its own is not something this gate should rest on: the step names Trivy's
own list instead.  The list holds public registries alone; an address of
somebody's own network has no place in this file.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

_CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
_SETUP = "aquasecurity/setup-trivy"
_SCAN = "aquasecurity/trivy-action"
_SERVER = "${{ github.server_url }}"
_CACHE = "${{ vars.NETCANON_TRIVY_CACHE || 'true' }}"
#: Trivy v0.70.0's own list.  Read it again when the version is bumped.
_OWN_DATABASES = "mirror.gcr.io/aquasec/trivy-db:2,ghcr.io/aquasecurity/trivy-db:2"
_DATABASES = f"${{{{ vars.NETCANON_TRIVY_DB_REPOSITORY || '{_OWN_DATABASES}' }}}}"
_PINNED = re.compile(r"@[0-9a-f]{40}$")
_VERSION = re.compile(r"^v\d+\.\d+\.\d+$")


def _action(step: dict) -> str:
    return str(step.get("uses", "")).split("@")[0]


def setup_problems(job: dict) -> list[str]:
    """What is wrong with how this job installs the Trivy its scan runs."""
    steps = job.get("steps") or []
    scans = [i for i, s in enumerate(steps) if _action(s) == _SCAN]
    if not scans:
        return ["no trivy-action step"]
    setups = [i for i, s in enumerate(steps) if _action(s) == _SETUP]
    problems = []
    if not setups:
        problems.append("no setup-trivy step")
    for i in scans:
        if str((steps[i].get("with") or {}).get("skip-setup-trivy")).lower() != "true":
            problems.append(f"step {i}: trivy-action installs Trivy itself")
        databases = (steps[i].get("env") or {}).get("TRIVY_DB_REPOSITORY")
        if databases != _DATABASES:
            problems.append(f"step {i}: TRIVY_DB_REPOSITORY is {databases!r}")
        if not any(j < i for j in setups):
            problems.append(f"step {i}: no setup-trivy step before it")
    for j in setups:
        step = steps[j]
        given = step.get("with") or {}
        if not _PINNED.search(str(step.get("uses", ""))):
            problems.append(f"step {j}: setup-trivy is not pinned to a commit")
        if given.get("github-server-url") != _SERVER:
            problems.append(f"step {j}: github-server-url is {given.get('github-server-url')!r}")
        if given.get("cache") != _CACHE:
            problems.append(f"step {j}: cache is {given.get('cache')!r}")
        if not _VERSION.match(str(given.get("version", ""))):
            problems.append(f"step {j}: version is {given.get('version')!r}")
    return problems


def test_the_smoke_job_installs_trivy_from_its_own_server() -> None:
    doc = yaml.safe_load(_CI.read_text(encoding="utf-8"))
    assert setup_problems(doc["jobs"]["docker-build-smoke"]) == []


def test_no_other_ci_job_runs_trivy_action() -> None:
    doc = yaml.safe_load(_CI.read_text(encoding="utf-8"))
    found = sorted(
        name
        for name, job in doc["jobs"].items()
        if any(_action(s) in (_SCAN, _SETUP) for s in job.get("steps") or [])
    )
    assert found == ["docker-build-smoke"]


def test_the_check_fails_on_each_defect() -> None:
    setup = {
        "uses": f"{_SETUP}@{'a' * 40}",
        "with": {"version": "v0.70.0", "cache": _CACHE, "github-server-url": _SERVER},
    }
    scan = {"uses": f"{_SCAN}@{'b' * 40}", "env": {"TRIVY_DB_REPOSITORY": _DATABASES},
            "with": {"skip-setup-trivy": True, "image-ref": "x"}}
    assert setup_problems({"steps": [setup, scan]}) == []

    def with_setup(**given: object) -> dict:
        return {"steps": [{**setup, "with": {**setup["with"], **given}}, scan]}

    assert setup_problems({"steps": [scan]}) == [
        "no setup-trivy step", "step 0: no setup-trivy step before it"]
    assert setup_problems({"steps": [scan, setup]}) == ["step 0: no setup-trivy step before it"]
    assert setup_problems({"steps": [setup, {**scan, "with": {"image-ref": "x"}}]}) == [
        "step 1: trivy-action installs Trivy itself"]
    assert setup_problems({"steps": [{**setup, "uses": f"{_SETUP}@v0.2.6"}, scan]}) == [
        "step 0: setup-trivy is not pinned to a commit"]
    assert setup_problems(with_setup(**{"github-server-url": "https://github.com"})) == [
        "step 0: github-server-url is 'https://github.com'"]
    assert setup_problems(with_setup(version="latest")) == ["step 0: version is 'latest'"]
    assert setup_problems(with_setup(cache=True)) == ["step 0: cache is True"]
    assert setup_problems(with_setup(cache="false")) == ["step 0: cache is 'false'"]
    no_version = {"steps": [{**setup, "with": {"github-server-url": _SERVER, "cache": _CACHE}}, scan]}
    assert setup_problems(no_version) == ["step 0: version is None"]
    assert setup_problems({"steps": [setup]}) == ["no trivy-action step"]
    # The variable alone hands Trivy an empty string where it is unset.
    alone = "${{ vars.NETCANON_TRIVY_DB_REPOSITORY }}"
    for env, said in ((None, None), ({}, None), ({"TRIVY_DB_REPOSITORY": alone}, alone),
                      ({"TRIVY_DB_REPOSITORY": _OWN_DATABASES}, _OWN_DATABASES)):
        assert setup_problems({"steps": [setup, {**scan, "env": env}]}) == [
            f"step 1: TRIVY_DB_REPOSITORY is {said!r}"]
