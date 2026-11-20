"""Every CI job asks for its runner through one repository variable.

On a forge whose runners differ in speed, the four-Python test matrix fits its
``timeout-minutes`` on the fast runner and not on the slow one, and which a job
landed on was luck: every job asked for ``ubuntu-latest``.  ``ci.yml`` asks for
``vars.NETCANON_RUNS_ON`` instead, and for ``ubuntu-latest`` when that is unset,
as it is on GitHub.  A job that names its runner itself goes back to luck on the
forge, so this test fails for one.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
_RUNS_ON = "${{ vars.NETCANON_RUNS_ON || 'ubuntu-latest' }}"


def jobs_off_the_variable(doc: dict) -> list[str]:
    """Each job whose ``runs-on`` is not the variable with its GitHub fallback."""
    return [
        f"{name}: runs-on {job.get('runs-on')!r}"
        for name, job in (doc.get("jobs") or {}).items()
        if job.get("runs-on") != _RUNS_ON
    ]


def test_every_ci_job_asks_through_the_variable() -> None:
    doc = yaml.safe_load(_CI.read_text(encoding="utf-8"))
    assert doc.get("jobs"), "ci.yml read no jobs"
    assert jobs_off_the_variable(doc) == []


def test_the_check_fails_on_each_defect() -> None:
    good = {"jobs": {"a": {"runs-on": _RUNS_ON}, "b": {"runs-on": _RUNS_ON}}}
    assert jobs_off_the_variable(good) == []
    direct = {"jobs": {**good["jobs"], "b": {"runs-on": "ubuntu-latest"}}}
    assert jobs_off_the_variable(direct) == ["b: runs-on 'ubuntu-latest'"]
    unset = {"jobs": {**good["jobs"], "b": {}}}
    assert jobs_off_the_variable(unset) == ["b: runs-on None"]
    no_fallback = {"jobs": {**good["jobs"], "a": {"runs-on": "${{ vars.NETCANON_RUNS_ON }}"}}}
    assert jobs_off_the_variable(no_fallback) == ["a: runs-on '${{ vars.NETCANON_RUNS_ON }}'"]
    other = {"jobs": {**good["jobs"], "a": {"runs-on": "${{ vars.OTHER || 'ubuntu-latest' }}"}}}
    assert jobs_off_the_variable(other) == ["a: runs-on \"${{ vars.OTHER || 'ubuntu-latest' }}\""]
