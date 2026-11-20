"""Every job a pull request runs asks for its runner through a repository variable.

On a forge whose runners differ, the four-Python test matrix fits its
``timeout-minutes`` on the fast runner and not on the slow one, and a job that
runs Docker works only on a runner that exposes it; with every job asking for
``ubuntu-latest``, which runner a job got was luck.  So each job of ``ci.yml``
and ``zizmor.yml`` asks for ``vars.NETCANON_RUNS_ON``, or, if it runs Docker,
``vars.NETCANON_DOCKER_RUNS_ON``, each falling back to ``ubuntu-latest`` when
unset, as on GitHub.  A job that names its runner itself goes back to luck on
the forge, and a job that runs Docker under the general variable is sent where
Docker is not; this test fails for either.

Whether a job runs Docker is read from the job, not from a list: a ``docker``
command in its steps, or an action that runs one (``_RUNS_DOCKER``).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_FILES = ("ci.yml", "zizmor.yml")
_GENERAL = """${{ fromJSON(vars.NETCANON_RUNS_ON || '"ubuntu-latest"') }}"""
_DOCKER = """${{ fromJSON(vars.NETCANON_DOCKER_RUNS_ON || '"ubuntu-latest"') }}"""
# Actions that start a container of their own on the runner's Docker.
_RUNS_DOCKER = {"zizmorcore/zizmor-action"}
_DOCKER_COMMAND = re.compile(r"\bdocker (?:build|buildx|run|image|compose|load|save)\b")


def runs_docker(job: dict) -> bool:
    steps = job.get("steps") or []
    if any(str(s.get("uses", "")).split("@")[0] in _RUNS_DOCKER for s in steps):
        return True
    return bool(_DOCKER_COMMAND.search(json.dumps(job)))


def jobs_off_their_runner(doc: dict) -> list[str]:
    """Each job whose ``runs-on`` is not the variable its work needs."""
    problems = []
    for name, job in (doc.get("jobs") or {}).items():
        want, which = (_DOCKER, "NETCANON_DOCKER_RUNS_ON") if runs_docker(job) else (
            _GENERAL, "NETCANON_RUNS_ON")
        if job.get("runs-on") != want:
            problems.append(f"{name}: runs-on {job.get('runs-on')!r}, not {which}")
    return problems


@pytest.mark.parametrize("name", _FILES)
def test_every_job_asks_through_its_variable(name: str) -> None:
    doc = yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))
    assert doc.get("jobs"), f"{name} read no jobs"
    assert jobs_off_their_runner(doc) == []


def test_the_jobs_that_run_docker_are_found() -> None:
    found = {
        (name, job)
        for name in _FILES
        for job, body in yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"].items()
        if runs_docker(body)
    }
    assert found == {("ci.yml", "docker-build-smoke"), ("zizmor.yml", "zizmor")}


def test_the_check_fails_on_each_defect() -> None:
    plain = {"runs-on": _GENERAL, "steps": [{"run": "pytest"}]}
    docker = {"runs-on": _DOCKER, "steps": [{"run": "docker build -t x ."}]}
    good = {"jobs": {"a": plain, "d": docker}}
    assert jobs_off_their_runner(good) == []

    def changed(job: str, runs_on: object) -> dict:
        return {"jobs": {**good["jobs"], job: {**good["jobs"][job], "runs-on": runs_on}}}

    assert jobs_off_their_runner(changed("a", "ubuntu-latest")) == [
        "a: runs-on 'ubuntu-latest', not NETCANON_RUNS_ON"]
    assert jobs_off_their_runner(changed("a", None)) == ["a: runs-on None, not NETCANON_RUNS_ON"]
    old = "${{ vars.NETCANON_RUNS_ON || 'ubuntu-latest' }}"
    assert jobs_off_their_runner(changed("a", old)) == [
        f"a: runs-on {old!r}, not NETCANON_RUNS_ON"]
    assert jobs_off_their_runner(changed("a", _DOCKER)) == [
        f"a: runs-on {_DOCKER!r}, not NETCANON_RUNS_ON"]
    assert jobs_off_their_runner(changed("d", _GENERAL)) == [
        f"d: runs-on {_GENERAL!r}, not NETCANON_DOCKER_RUNS_ON"]
    action = {"jobs": {"z": {"runs-on": _GENERAL,
                             "steps": [{"uses": "zizmorcore/zizmor-action@abc"}]}}}
    assert jobs_off_their_runner(action) == [
        f"z: runs-on {_GENERAL!r}, not NETCANON_DOCKER_RUNS_ON"]
