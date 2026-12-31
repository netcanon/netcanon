"""Every job a pull request runs asks for its runner through a repository variable.

On a forge whose runners differ, the four-Python test matrix fits its
``timeout-minutes`` on the fast runner and not on the slow one, and a job that
runs Docker works only on a runner that exposes it; with every job asking for
``ubuntu-latest``, which runner a job got was luck.  So each job of ``ci.yml``,
``zizmor.yml``, ``pii-guard.yml`` and ``secret-scan.yml`` asks for
``vars.NETCANON_RUNS_ON``, or, if
it runs Docker, ``vars.NETCANON_DOCKER_RUNS_ON``, or, if it is one of the short
jobs a small runner takes (``_LIGHT_JOBS``), ``vars.NETCANON_LIGHT_RUNS_ON`` and
then ``vars.NETCANON_RUNS_ON``; each falls back to ``ubuntu-latest`` when unset,
as on GitHub.  A job that names its runner itself goes back to luck on the
forge, a job that runs Docker under another variable is sent where Docker is
not, and the test matrix under the light variable would not fit its time on
the small runner; this test fails for each.

Whether a job runs Docker is read from the job, not from a list: a ``docker``
command in its steps, or an action that runs one (``_RUNS_DOCKER``).  Which jobs
are short is a choice, so it is a table, and the table is held to the jobs that
exist.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_FILES = ("ci.yml", "zizmor.yml", "pii-guard.yml", "secret-scan.yml")
_GENERAL = """${{ fromJSON(vars.NETCANON_RUNS_ON || '"ubuntu-latest"') }}"""
_DOCKER = """${{ fromJSON(vars.NETCANON_DOCKER_RUNS_ON || '"ubuntu-latest"') }}"""
_LIGHT = (
    """${{ fromJSON(vars.NETCANON_LIGHT_RUNS_ON || vars.NETCANON_RUNS_ON"""
    """ || '"ubuntu-latest"') }}"""
)
# The short jobs: lint, the sdist and wheel build, the check whether a
# push's commit was already tested, the PII scan, the workflow scan.  The test
# matrix, E2E and the desktop tests (which install Qt) stay on the general
# variable.
_LIGHT_JOBS = {
    ("ci.yml", "lint"),
    ("ci.yml", "already-tested"),
    ("ci.yml", "build-distribution"),
    ("pii-guard.yml", "scan-tracked-files"),
    ("zizmor.yml", "zizmor"),
}
# Actions that start a container of their own on the runner's Docker.  None
# does today; zizmor-action did at v0.6.4.
_RUNS_DOCKER: set[str] = set()
_DOCKER_COMMAND = re.compile(r"\bdocker (?:build|buildx|run|image|compose|load|save)\b")


def runs_docker(job: dict) -> bool:
    steps = job.get("steps") or []
    if any(str(s.get("uses", "")).split("@")[0] in _RUNS_DOCKER for s in steps):
        return True
    return bool(_DOCKER_COMMAND.search(json.dumps(job)))


def jobs_off_their_runner(doc: dict, light: frozenset[str] = frozenset()) -> list[str]:
    """Each job whose ``runs-on`` is not the variable its work needs.

    Args:
        doc: a workflow, as YAML reads it.
        light: the names of its jobs that are short (``_LIGHT_JOBS``).  A job
            that runs Docker needs the Docker runner whether or not it is listed.
    """
    problems = []
    for name, job in (doc.get("jobs") or {}).items():
        if runs_docker(job):
            want, which = _DOCKER, "NETCANON_DOCKER_RUNS_ON"
        elif name in light:
            want, which = _LIGHT, "NETCANON_LIGHT_RUNS_ON"
        else:
            want, which = _GENERAL, "NETCANON_RUNS_ON"
        if job.get("runs-on") != want:
            problems.append(f"{name}: runs-on {job.get('runs-on')!r}, not {which}")
    return problems


@pytest.mark.parametrize("name", _FILES)
def test_every_job_asks_through_its_variable(name: str) -> None:
    doc = yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))
    assert doc.get("jobs"), f"{name} read no jobs"
    light = frozenset(job for file, job in _LIGHT_JOBS if file == name)
    assert jobs_off_their_runner(doc, light) == []


def test_the_light_jobs_are_jobs() -> None:
    """A renamed job would leave its row naming nothing, and itself unrouted."""
    jobs = {
        (name, job)
        for name in _FILES
        for job in yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"]
    }
    assert not _LIGHT_JOBS - jobs, sorted(_LIGHT_JOBS - jobs)
    assert not {("ci.yml", "unit"), ("ci.yml", "integration"), ("ci.yml", "e2e")} & _LIGHT_JOBS


def test_the_jobs_that_run_docker_are_found() -> None:
    found = {
        (name, job)
        for name in _FILES
        for job, body in yaml.safe_load((_WORKFLOWS / name).read_text(encoding="utf-8"))["jobs"].items()
        if runs_docker(body)
    }
    assert found == {
        ("ci.yml", "docker-build-smoke"),
        ("secret-scan.yml", "trufflehog"),
    }


def test_the_check_fails_on_each_defect(monkeypatch: pytest.MonkeyPatch) -> None:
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
                             "steps": [{"uses": "example/runs-a-container@abc"}]}}}
    assert jobs_off_their_runner(action) == []
    monkeypatch.setitem(globals(), "_RUNS_DOCKER", {"example/runs-a-container"})
    assert jobs_off_their_runner(action) == [
        f"z: runs-on {_GENERAL!r}, not NETCANON_DOCKER_RUNS_ON"]

    short = {"jobs": {"a": {**plain, "runs-on": _LIGHT}}}
    assert jobs_off_their_runner(short, frozenset({"a"})) == []
    # A short job left on the general variable, or a long one sent to the
    # small runner.
    assert jobs_off_their_runner(good, frozenset({"a"})) == [
        f"a: runs-on {_GENERAL!r}, not NETCANON_LIGHT_RUNS_ON"]
    assert jobs_off_their_runner(short) == [
        f"a: runs-on {_LIGHT!r}, not NETCANON_RUNS_ON"]
    # Unset, the light variable must fall back to the general one, not
    # straight to `ubuntu-latest`.
    skips = "${{ fromJSON(vars.NETCANON_LIGHT_RUNS_ON || '\"ubuntu-latest\"') }}"
    assert jobs_off_their_runner(changed("a", skips), frozenset({"a"})) == [
        f"a: runs-on {skips!r}, not NETCANON_LIGHT_RUNS_ON"]
    # A listed job that runs Docker still needs the Docker runner.
    assert jobs_off_their_runner(
        {"jobs": {"d": {**docker, "runs-on": _LIGHT}}}, frozenset({"d"})) == [
        f"d: runs-on {_LIGHT!r}, not NETCANON_DOCKER_RUNS_ON"]
