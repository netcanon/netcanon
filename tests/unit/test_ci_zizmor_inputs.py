"""The zizmor scan's online audits and SARIF upload follow repository variables.

``zizmorcore/zizmor-action`` asks github.com's API about each action it reads
(its online audits), with the job's own token, and uploads its SARIF to
GitHub's code scanning (``advanced-security``).  On a forge the job's token is
the forge's, which github.com refuses, and the forge has no code scanning: the
scan failed there before it reported anything.  So ``online-audits`` and
``advanced-security`` follow ``vars.NETCANON_ZIZMOR_ONLINE`` and
``vars.NETCANON_ZIZMOR_ADVANCED_SECURITY``, ``true`` when unset, as on GitHub,
and such a forge sets them to ``false``.

The check fails for an input written in place, or left out: ``false`` would
turn GitHub's online audits or its upload off with nothing to say so, and
``true`` or the action's default would hold the forge to GitHub's answer.
"""

from __future__ import annotations

from pathlib import Path

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"
_ACTION = "zizmorcore/zizmor-action"
_EXPECTED = {
    "online-audits": "${{ vars.NETCANON_ZIZMOR_ONLINE || 'true' }}",
    "advanced-security": "${{ vars.NETCANON_ZIZMOR_ADVANCED_SECURITY || 'true' }}",
}


def _action(step: dict) -> str:
    return str(step.get("uses", "")).split("@")[0]


def input_problems(doc: dict) -> list[str]:
    """What is wrong with the inputs this workflow gives zizmor-action."""
    problems = []
    found = 0
    for name, job in (doc.get("jobs") or {}).items():
        for i, step in enumerate(job.get("steps") or []):
            if _action(step) != _ACTION:
                continue
            found += 1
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

    def doc(*steps: dict) -> dict:
        return {"jobs": {"zizmor": {"steps": list(steps)}}}

    def given(**inputs: object) -> dict:
        return doc({**good, "with": {**good["with"], **inputs}})

    assert input_problems(doc(good)) == []
    assert input_problems(doc()) == ["no zizmor-action step"]
    assert input_problems(doc({"uses": f"actions/checkout@{'b' * 40}"})) == ["no zizmor-action step"]
    assert input_problems(given(**{"online-audits": False})) == [
        "zizmor step 0: online-audits is False"]
    assert input_problems(given(**{"online-audits": "true"})) == [
        "zizmor step 0: online-audits is 'true'"]
    assert input_problems(given(**{"advanced-security": "false"})) == [
        "zizmor step 0: advanced-security is 'false'"]
    bare = {"uses": good["uses"], "with": {"min-severity": "medium"}}
    assert input_problems(doc(bare)) == [
        "zizmor step 0: online-audits is None",
        "zizmor step 0: advanced-security is None",
    ]
