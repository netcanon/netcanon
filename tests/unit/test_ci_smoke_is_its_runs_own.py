"""The Docker smoke job's container, image tag and host port are its run's own.

A runner takes more than one job at a time.  The smoke job once named
its container ``smoke`` and published it on host port 8000: a run
cancelled mid-job left that container behind (its clean-up step never
ran), and the next run on the same runner failed with "the container
name is already in use".  Removing a fixed name before ``docker run``
would only move the failure: it kills the container of a run going on
beside it.  So the name and the image tag carry the run's id and
attempt, the host port is one Docker picks on the loopback, and the
clean-up removes both, whatever happened before it.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_CI = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"

_RUN_ID = "${{ github.run_id }}-${{ github.run_attempt }}"


def problems(job: dict) -> list[str]:
    """What in *job* is shared with another run of it on the same runner."""
    found: list[str] = []
    env = job.get("env") or {}
    name, image = env.get("SMOKE_NAME", ""), env.get("SMOKE_IMAGE", "")
    if not name.endswith(_RUN_ID):
        found.append(f"SMOKE_NAME {name!r} is not the run's own")
    if not image.endswith(_RUN_ID):
        found.append(f"SMOKE_IMAGE {image!r} is not the run's own")
    steps = job.get("steps") or []
    text = "\n".join(str(s.get("run", "")) for s in steps)
    for line in text.splitlines():
        if re.search(r"\bdocker (run|build|logs|rm|rmi|port)\b", line):
            if re.search(r"--name\s+(?!\"\$SMOKE_NAME\")", line):
                found.append(f"a container named otherwise: {line.strip()}")
            if re.search(r"-t\s+(?!\"\$SMOKE_IMAGE\")", line):
                found.append(f"an image tagged otherwise: {line.strip()}")
        if re.search(r"-p\s+(\S+:)?\d+:\d+", line):
            found.append(f"a fixed host port: {line.strip()}")
        if re.search(r"127\.0\.0\.1:\d", line) or re.search(r"localhost:\d", line):
            found.append(f"a fixed port in a request: {line.strip()}")
    for step in steps:
        with_ = step.get("with") or {}
        ref = with_.get("image-ref")
        if ref is not None and ref != "${{ env.SMOKE_IMAGE }}":
            found.append(f"a scan of another image: {ref}")
    clean = [s for s in steps if s.get("name") == "Clean up"]
    if not clean or clean[-1] is not steps[-1]:
        found.append("the clean-up is not the last step")
    else:
        step = clean[-1]
        run = str(step.get("run", ""))
        if step.get("if") != "always()":
            found.append("the clean-up does not always run")
        if 'docker rm -f "$SMOKE_NAME"' not in run:
            found.append("the clean-up leaves the container")
        if 'docker rmi -f "$SMOKE_IMAGE"' not in run:
            found.append("the clean-up leaves the image")
    return found


def _smoke_job() -> dict:
    return yaml.safe_load(_CI.read_text(encoding="utf-8"))["jobs"]["docker-build-smoke"]


def test_the_smoke_job_shares_nothing_with_another_run() -> None:
    assert problems(_smoke_job()) == []


def test_the_check_fails_on_each_defect() -> None:
    """Each shape the job once had, or could drift to, is found."""
    good = _smoke_job()
    assert problems(good) == []

    def with_run(old: str, new: str) -> dict:
        steps = []
        hit = 0
        for step in good["steps"]:
            run = step.get("run")
            if isinstance(run, str) and old in run:
                hit += 1
                step = {**step, "run": run.replace(old, new)}
            steps.append(step)
        assert hit, old
        return {**good, "steps": steps}

    fixed_env = {**good, "env": {"SMOKE_NAME": "smoke", "SMOKE_IMAGE": "netcanon-smoke:pr"}}
    assert len(problems(fixed_env)) == 2
    assert problems(with_run('--name "$SMOKE_NAME"', "--name smoke"))
    assert problems(with_run('-t "$SMOKE_IMAGE"', "-t netcanon-smoke:pr"))
    assert problems(with_run("-p 127.0.0.1::8000", "-p 8000:8000"))
    assert problems(with_run("-p 127.0.0.1::8000", "-p 127.0.0.1:8000:8000"))
    assert problems(with_run('"${base}/health"', "http://127.0.0.1:8000/health"))
    assert problems(with_run('docker rmi -f "$SMOKE_IMAGE" || true', "true"))
    assert problems(with_run('docker rm -f "$SMOKE_NAME" || true', "docker rm -f smoke || true"))

    scan = [
        {**s, "with": {**s["with"], "image-ref": "netcanon-smoke:pr"}}
        if (s.get("with") or {}).get("image-ref") else s
        for s in good["steps"]
    ]
    assert problems({**good, "steps": scan})

    not_always = [
        {k: v for k, v in s.items() if k != "if"} if s.get("name") == "Clean up" else s
        for s in good["steps"]
    ]
    assert problems({**good, "steps": not_always}) == ["the clean-up does not always run"]
