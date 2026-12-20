"""A run of a whole tier fails when its skips are not the ones allowed.

See ``tests/skip_pin.py``.  The hooks are run for real, in a pytest of
their own, on a small test file, since a check nobody has seen fail is
not known to check anything.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from tests.allowed_skips import ALLOWED, ONLY_WITHOUT_GIT
from tests.skip_pin import compare

REPO = Path(__file__).resolve().parents[2]

KEY = ("tests/unit/test_x.py", "a reason")
OTHER = ("tests/unit/test_y.py", "another reason")

#: The files whose whole-tier runs carry the pin.
PINNED_CI_FILES = (".gitlab-ci.yml", ".github/workflows/ci.yml")


@pytest.mark.parametrize(
    ("found", "allowed", "may_be_absent", "differences"),
    [
        ({KEY: 2}, {KEY: 2}, (), 0),
        ({}, {}, (), 0),
        ({KEY: 2, OTHER: 1}, {KEY: 2}, (), 1),
        ({KEY: 3}, {KEY: 2}, (), 1),
        ({KEY: 1}, {KEY: 2}, (), 1),
        ({}, {KEY: 2}, (), 1),
        ({}, {KEY: 2}, (KEY,), 0),
        ({KEY: 1}, {KEY: 2}, (KEY,), 0),
        ({KEY: 3}, {KEY: 2}, (KEY,), 1),
    ],
    ids=[
        "as allowed", "none and none", "a new reason", "one more", "one fewer", "gone",
        "absent where it may be", "fewer where it may be", "more where it may be fewer",
    ],
)
def test_compare(found, allowed, may_be_absent, differences: int) -> None:
    assert len(compare(found, allowed, may_be_absent)) == differences


def test_a_difference_names_the_module_the_counts_and_the_reason() -> None:
    assert compare({KEY: 3}, {KEY: 2}) == ["tests/unit/test_x.py: skipped 3 time(s), 2 allowed: a reason"]


def _run(tmp_path: Path, body: str, *options: str) -> subprocess.CompletedProcess[str]:
    (tmp_path / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    (tmp_path / "test_sample.py").write_text("import pytest\n\n" + body, encoding="utf-8")
    return subprocess.run(
        [
            sys.executable, "-m", "pytest", "-c", str(tmp_path / "pytest.ini"), f"--rootdir={tmp_path}",
            "-p", "no:cacheprovider", *options, str(tmp_path / "test_sample.py"),
        ],
        cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
    )


def test_a_skip_nobody_allowed_fails_the_run(tmp_path: Path) -> None:
    """What a missing fixture folder looks like to a test that skips."""
    body = 'def test_it():\n    pytest.skip("no corpus here")\n'
    pinned = _run(tmp_path, body, "-p", "tests.skip_pin", "--pin-skips=unit")
    assert pinned.returncode == pytest.ExitCode.TESTS_FAILED, pinned.stdout
    assert "skip pin (unit): FAILED" in pinned.stdout
    assert "test_sample.py: skipped 1 time(s), 0 allowed: no corpus here" in pinned.stdout
    # And it is the option that does it.
    assert _run(tmp_path, body).returncode == pytest.ExitCode.OK


def test_a_failed_run_is_not_compared(tmp_path: Path) -> None:
    pinned = _run(tmp_path, "def test_it():\n    assert False\n", "-p", "tests.skip_pin", "--pin-skips=unit")
    assert pinned.returncode == pytest.ExitCode.TESTS_FAILED
    assert "skip pin (unit): not compared" in pinned.stdout


def test_an_empty_parameter_set_fails_collection(tmp_path: Path) -> None:
    """A parametrised test over a glob that finds nothing used to skip."""
    settings = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    mark = settings["tool"]["pytest"]["ini_options"]["empty_parameter_set_mark"]
    assert mark == "fail_at_collect"
    body = '@pytest.mark.parametrize("name", [])\ndef test_it(name):\n    pass\n'
    run = _run(tmp_path, body, "-o", f"empty_parameter_set_mark={mark}")
    assert run.returncode != pytest.ExitCode.OK
    assert "Empty parameter set" in run.stdout


@pytest.mark.parametrize("name", PINNED_CI_FILES)
def test_ci_runs_each_tier_quiet_once(name: str) -> None:
    """pyproject's ``addopts`` holds ``-q``.  A step that passes another
    runs at ``-qq``, where pytest prints no line that counts what
    passed, failed and skipped: the line a reader of the log looks for,
    beside the skip pin's own."""
    addopts = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["pytest"]["ini_options"]
    assert addopts["addopts"].split().count("-q") == 1
    runs = re.findall(r"pytest tests/\S*([^\r\n]*)", (REPO / name).read_text(encoding="utf-8"))
    assert runs, name
    for options in runs:
        assert not {"-q", "-qq", "--quiet"} & set(options.split()), (name, options.strip())


@pytest.mark.parametrize("name", PINNED_CI_FILES)
def test_ci_pins_the_skips_of_each_whole_tier_run(name: str) -> None:
    runs = re.findall(r"pytest tests/(unit|integration)\b([^\r\n]*)", (REPO / name).read_text(encoding="utf-8"))
    assert runs, name
    for tier, options in runs:
        assert f"--pin-skips={tier}" in options, (name, tier)


def test_each_allowed_skip_names_a_module_that_is_there() -> None:
    for tier, table in ALLOWED.items():
        for (module, reason), count in table.items():
            assert module.startswith(f"tests/{tier}/"), module
            assert (REPO / module).is_file(), module
            assert reason.strip(), module
            assert count > 0, (module, reason)


def test_a_skip_that_depends_on_the_checkout_is_in_the_table() -> None:
    assert set(ONLY_WITHOUT_GIT) <= set(ALLOWED["unit"])
