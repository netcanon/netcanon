"""The zizmor scan's online audits and SARIF upload follow repository variables.

``zizmorcore/zizmor-action`` asks github.com's API about each action it reads
(its online audits), with the job's own token, and uploads its SARIF to
GitHub's code scanning (``advanced-security``).  On a forge the job's token is
the forge's, which github.com refuses, and the forge has no code scanning: the
scan failed there before it reported anything.  So ``online-audits`` and
``advanced-security`` follow ``vars.NETCANON_ZIZMOR_ONLINE`` and
``vars.NETCANON_ZIZMOR_ADVANCED_SECURITY``, ``true`` when unset, as on GitHub,
and such a forge sets them to ``false``.

The action hands its ``token`` to zizmor whether or not the online audits run,
and the input's default is the job's own token.  So the job gives it that token
on github.com only, and elsewhere a word that is no token.

``online-audits: false`` does not stop zizmor's requests: with any token in its
environment it asked github.com for the commit of each action pinned by tag,
and logged that it could not list the branches.  ``ZIZMOR_OFFLINE`` does, so the
job sets it wherever the variable turns the online audits off.

The check fails for an input written in place, or left out: ``false`` would
turn GitHub's online audits or its upload off with nothing to say so, and
``true`` or the action's default would hold the forge to GitHub's answer.  A
``token`` left out would hand zizmor the forge's token.

The action takes zizmor's wheel with ``python3 -m pip``, and the Python a runner
has of its own need not have pip, so a Python is set up before it.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_ACTION = "zizmorcore/zizmor-action"
_PYTHON = "actions/setup-python"
_EXPECTED = {
    "token": "${{ github.server_url == 'https://github.com' && github.token || 'none' }}",
    "online-audits": "${{ vars.NETCANON_ZIZMOR_ONLINE || 'true' }}",
    "advanced-security": "${{ vars.NETCANON_ZIZMOR_ADVANCED_SECURITY || 'true' }}",
}

_OFFLINE = "${{ vars.NETCANON_ZIZMOR_ONLINE == 'false' }}"


def _action(step: dict) -> str:
    return str(step.get("uses", "")).split("@")[0]


def input_problems(doc: dict) -> list[str]:
    """What is wrong with the way this workflow runs zizmor-action."""
    problems = []
    found = 0
    for name, job in (doc.get("jobs") or {}).items():
        python = False
        for i, step in enumerate(job.get("steps") or []):
            python = python or _action(step) == _PYTHON
            if _action(step) != _ACTION:
                continue
            found += 1
            if not python:
                problems.append(f"{name} step {i}: no {_PYTHON} before it")
            offline = (job.get("env") or {}).get("ZIZMOR_OFFLINE")
            if offline != _OFFLINE:
                problems.append(f"{name}: ZIZMOR_OFFLINE is {offline!r}")
            given = step.get("with") or {}
            for key, want in _EXPECTED.items():
                if given.get(key) != want:
                    problems.append(f"{name} step {i}: {key} is {given.get(key)!r}")
    if not found:
        problems.append("no zizmor-action step")
    return problems


def test_the_scan_follows_the_variables() -> None:
    doc = yaml.safe_load((_WORKFLOWS / "zizmor.yml").read_text(encoding="utf-8"))
    assert input_problems(doc) == []


def test_no_other_workflow_runs_zizmor_action() -> None:
    found = sorted(
        path.name
        for path in _WORKFLOWS.iterdir()
        if path.suffix in (".yml", ".yaml") and _ACTION in path.read_text(encoding="utf-8")
    )
    assert found == ["zizmor.yml"]


def test_the_check_fails_on_each_defect() -> None:
    good = {"uses": f"{_ACTION}@{'a' * 40}", "with": {"min-severity": "medium", **_EXPECTED}}

    python = {"uses": f"{_PYTHON}@v7.1.0"}
    env = {"ZIZMOR_OFFLINE": _OFFLINE}

    def doc(*steps: dict) -> dict:
        return {"jobs": {"zizmor": {"env": env, "steps": [python, *steps]}}}

    def given(**inputs: object) -> dict:
        return doc({**good, "with": {**good["with"], **inputs}})

    assert input_problems(doc(good)) == []
    assert input_problems(doc()) == ["no zizmor-action step"]
    assert input_problems(doc({"uses": f"actions/checkout@{'b' * 40}"})) == ["no zizmor-action step"]
    assert input_problems(given(**{"online-audits": False})) == [
        "zizmor step 1: online-audits is False"]
    assert input_problems(given(**{"online-audits": "true"})) == [
        "zizmor step 1: online-audits is 'true'"]
    assert input_problems(given(**{"advanced-security": "false"})) == [
        "zizmor step 1: advanced-security is 'false'"]
    bare = {"uses": good["uses"], "with": {"min-severity": "medium"}}
    assert input_problems(doc(bare)) == [
        "zizmor step 1: token is None",
        "zizmor step 1: online-audits is None",
        "zizmor step 1: advanced-security is None",
    ]
    assert input_problems(given(token="${{ github.token }}")) == [
        "zizmor step 1: token is '${{ github.token }}'"]
    for steps in ([good], [good, python]):
        assert input_problems({"jobs": {"zizmor": {"env": env, "steps": steps}}}) == [
            "zizmor step 0: no actions/setup-python before it"]
    for wrong in ({}, {"ZIZMOR_OFFLINE": "${{ vars.NETCANON_ZIZMOR_ONLINE }}"}):
        assert input_problems({"jobs": {"zizmor": {"env": wrong, "steps": [python, good]}}}) == [
            f"zizmor: ZIZMOR_OFFLINE is {wrong.get('ZIZMOR_OFFLINE')!r}"]
