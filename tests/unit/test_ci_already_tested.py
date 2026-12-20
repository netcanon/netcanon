"""A push to main does not test again what its pull request's run tested.

``tools/ci_already_tested.py`` decides, in the ``already-tested`` job of
``.github/workflows/ci.yml``, whether the test matrix, E2E and the desktop
tests run on a push.  What can go wrong is one-sided: a check that says
"tested" when it is not lets a commit into ``main`` that nothing tested.  So
every test here is of the side that must not happen -- an answer that is
not all green, not for this commit, not the expected shape, or not there at
all says ``tested=false`` -- and of the workflow's half: the jobs that wait
for the check are the jobs whose statuses it reads, they run if it fails,
and the check can write nothing.
"""

from __future__ import annotations

import importlib.util
import io
import json
import re
import sys
import urllib.error
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_PATH = _ROOT / "tools" / "ci_already_tested.py"
_spec = importlib.util.spec_from_file_location("ci_already_tested", _PATH)
assert _spec is not None and _spec.loader is not None
tool = importlib.util.module_from_spec(_spec)
sys.modules["ci_already_tested"] = tool
_spec.loader.exec_module(tool)

SHA = "0123456789abcdef0123456789abcdef01234567"
OTHER = "fedcba9876543210fedcba9876543210fedcba98"
RUN = "/owner/repo/actions/runs/58/jobs/2"
#: A stand-in for the run's token, which no line may print.
TOKEN = "zzzzzzzzzzzzzzzzzzzz"

#: The heavy jobs: the jobs that wait for the check.
HEAVY_JOBS = ("unit", "integration", "e2e", "desktop")


def _ci() -> dict:
    return yaml.safe_load((_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))


def _green(context: str, state: str = "success") -> dict:
    return {"context": context, "status": state, "target_url": f"https://forge.example{RUN}"}


def _answer(statuses: list[dict], sha: str = SHA) -> dict:
    return {"sha": sha, "state": "success", "statuses": statuses}


def _all_green() -> list[dict]:
    return [_green(context) for context in tool.HEAVY_CONTEXTS]


class TestTheAnswer:
    def test_every_heavy_status_green_on_this_commit_is_tested(self):
        ok, paths = tool.tested(_answer(_all_green()), SHA)
        assert ok
        assert paths == [RUN]

    def test_the_run_is_named_without_the_host(self):
        _, paths = tool.tested(_answer(_all_green()), SHA)
        assert all("forge.example" not in path for path in paths)

    @pytest.mark.parametrize("missing", range(6))
    def test_a_status_missing_is_not_tested(self, missing):
        statuses = _all_green()
        del statuses[missing]
        assert tool.tested(_answer(statuses), SHA)[0] is False

    @pytest.mark.parametrize("state", ["pending", "failure", "error", "warning", "skipped", "", None])
    @pytest.mark.parametrize("which", range(6))
    def test_a_status_that_is_not_green_is_not_tested(self, which, state):
        statuses = _all_green()
        statuses[which] = _green(tool.HEAVY_CONTEXTS[which], state)
        assert tool.tested(_answer(statuses), SHA)[0] is False

    def test_a_green_entry_does_not_hide_a_red_one(self):
        statuses = _all_green()
        statuses.append(_green(tool.HEAVY_CONTEXTS[0], "failure"))
        assert tool.tested(_answer(statuses), SHA)[0] is False
        statuses.insert(0, _green(tool.HEAVY_CONTEXTS[1], "pending"))
        assert tool.tested(_answer(statuses), SHA)[0] is False

    def test_the_push_runs_own_statuses_do_not_count(self):
        """A push run's statuses are not the pull request's run."""
        statuses = [_green(context.replace("(pull_request)", "(push)")) for context in tool.HEAVY_CONTEXTS]
        assert tool.tested(_answer(statuses), SHA)[0] is False

    def test_an_answer_for_another_commit_is_not_tested(self):
        assert tool.tested(_answer(_all_green(), sha=OTHER), SHA)[0] is False
        assert tool.tested(_answer(_all_green(), sha=SHA), "")[0] is False

    @pytest.mark.parametrize(
        "answer",
        [None, [], "success", 1, {}, {"sha": SHA}, {"sha": SHA, "statuses": None},
         {"sha": SHA, "statuses": "success"}, {"sha": SHA, "statuses": [None, 1, "x"]},
         {"sha": SHA, "statuses": [{"context": None, "status": "success"}]}],
    )
    def test_an_answer_of_another_shape_is_not_tested(self, answer):
        assert tool.tested(answer, SHA)[0] is False

    def test_the_combined_state_alone_is_not_trusted(self):
        assert tool.tested({"sha": SHA, "state": "success", "statuses": []}, SHA)[0] is False


class _Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _env(**over: str) -> dict[str, str]:
    env = {
        "GITHUB_API_URL": "https://forge.example/api/v1",
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_SHA": SHA,
        "CI_STATUS_TOKEN": TOKEN,
    }
    env.update(over)
    return {k: v for k, v in env.items() if v}


class TestTheRun:
    @pytest.mark.parametrize("name", ["GITHUB_API_URL", "GITHUB_REPOSITORY", "GITHUB_SHA", "CI_STATUS_TOKEN"])
    def test_a_value_not_set_tests_in_full(self, name, monkeypatch):
        def never(*a, **k):
            raise AssertionError("asked the forge without everything it needs")

        monkeypatch.setattr(tool.urllib.request, "urlopen", never)
        ok, lines = tool.decide(_env(**{name: ""}))
        assert ok is False
        assert name in lines[0]

    @pytest.mark.parametrize(
        "error",
        [urllib.error.HTTPError("u", 403, "Forbidden", None, None),
         urllib.error.HTTPError("u", 404, "Not Found", None, None),
         urllib.error.URLError("no route"), TimeoutError(), OSError(), ValueError(TOKEN)],
    )
    def test_an_error_tests_in_full_and_prints_no_token(self, error, monkeypatch):
        def fail(*a, **k):
            raise error

        monkeypatch.setattr(tool.urllib.request, "urlopen", fail)
        ok, lines = tool.decide(_env())
        assert ok is False
        assert TOKEN not in "\n".join(lines)

    @pytest.mark.parametrize("body", [b"", b"not json", b"[]", b"null", json.dumps({"sha": SHA}).encode()])
    def test_a_reply_that_is_not_the_answer_tests_in_full(self, body, monkeypatch):
        monkeypatch.setattr(tool.urllib.request, "urlopen", lambda *a, **k: _Reply(body))
        assert tool.decide(_env())[0] is False

    def test_it_asks_this_repository_about_this_commit(self, monkeypatch):
        asked = []

        def answer(request, timeout):
            asked.append((request.full_url, request.get_header("Authorization"), timeout))
            return _Reply(json.dumps(_answer(_all_green())).encode())

        monkeypatch.setattr(tool.urllib.request, "urlopen", answer)
        ok, lines = tool.decide(_env())
        assert ok is True
        (url, auth, timeout), = asked
        assert url == f"https://forge.example/api/v1/repos/owner/repo/commits/{SHA}/status?limit=50"
        assert auth == f"token {TOKEN}"
        assert timeout == tool.TIMEOUT
        assert any(RUN in line for line in lines)
        assert TOKEN not in "\n".join(lines)

    def test_main_writes_false_when_anything_fails(self, monkeypatch, tmp_path, capsys):
        out = tmp_path / "output"
        summary = tmp_path / "summary"
        for name in ("GITHUB_API_URL", "GITHUB_REPOSITORY", "GITHUB_SHA", "CI_STATUS_TOKEN"):
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
        assert tool.main() == 0
        assert out.read_text(encoding="utf-8") == "tested=false\n"
        assert "testing in full" in summary.read_text(encoding="utf-8")

    def test_main_writes_false_when_the_check_itself_breaks(self, monkeypatch, tmp_path):
        out = tmp_path / "output"
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

        def broken(environ):
            raise RuntimeError("a bug in the check")

        monkeypatch.setattr(tool, "decide", broken)
        assert tool.main() == 0
        assert out.read_text(encoding="utf-8") == "tested=false\n"

    def test_main_writes_true_only_with_every_status_green(self, monkeypatch, tmp_path):
        out = tmp_path / "output"
        for name, value in _env().items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("GITHUB_OUTPUT", str(out))
        monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
        monkeypatch.setattr(
            tool.urllib.request, "urlopen", lambda *a, **k: _Reply(json.dumps(_answer(_all_green())).encode())
        )
        assert tool.main() == 0
        assert out.read_text(encoding="utf-8") == "tested=true\n"


class TestTheWorkflow:
    def test_the_contexts_are_the_heavy_jobs_statuses(self):
        """A renamed job, or a Python added to the matrix, is a status the
        check would never find -- which tests in full, and frees nothing."""
        ci = _ci()
        expected = set()
        for key in HEAVY_JOBS:
            job = ci["jobs"][key]
            versions = (job.get("strategy") or {}).get("matrix", {}).get("python-version") or [None]
            for version in versions:
                name = re.sub(r"\$\{\{\s*matrix\.python-version\s*\}\}", str(version), job["name"])
                expected.add(f"{ci['name']} / {name} (pull_request)")
        assert set(tool.HEAVY_CONTEXTS) == expected
        assert len(tool.HEAVY_CONTEXTS) == len(expected)

    def test_the_heavy_jobs_wait_for_the_check_and_run_if_it_fails(self):
        jobs = _ci()["jobs"]
        waiting = {key for key, job in jobs.items() if "already-tested" in (job.get("needs") or [])
                   or job.get("needs") == "already-tested"}
        assert waiting == set(HEAVY_JOBS)
        for key in HEAVY_JOBS:
            condition = jobs[key]["if"]
            assert "!cancelled()" in condition, key
            assert "needs.already-tested.outputs.tested != 'true'" in condition, key

    def test_the_check_cannot_fail_the_run_or_write(self):
        job = _ci()["jobs"]["already-tested"]
        assert job["permissions"] == {"contents": "read", "statuses": "read"}
        assert job["outputs"] == {"tested": "${{ steps.seen.outputs.tested }}"}
        for step in job["steps"]:
            assert step.get("continue-on-error") is True, step
            assert step.get("if") == "github.event_name == 'push'", step
        (seen,) = [step for step in job["steps"] if step.get("id") == "seen"]
        assert seen["run"] == "python tools/ci_already_tested.py"
        assert seen["env"] == {"CI_STATUS_TOKEN": "${{ secrets.GITHUB_TOKEN }}"}

    def test_the_jobs_it_cannot_switch_off_do_not_wait_for_it(self):
        jobs = _ci()["jobs"]
        for key in ("lint", "build-distribution", "docker-build-smoke"):
            assert "needs" not in jobs[key], key
            assert "already-tested" not in str(jobs[key].get("if", "")), key
