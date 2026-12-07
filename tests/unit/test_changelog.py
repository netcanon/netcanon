"""Guard tests for ``CHANGELOG.md`` integrity.

Motivated by the v0.2.0 → v0.3.0 cut, where a CHANGELOG edit silently deleted
the ``## [0.2.0]`` section header (restored in #111).  Nothing caught it
because there was no changelog test — the lesson was "eyeball the version
headers when cutting", which is exactly the kind of manual check a test should
replace.  These guards assert:

* an ``## [Unreleased]`` section exists (a home for new entries + the anchor
  the release cut renames),
* released-version headers are unique and strictly descending (newest first),
  and each carries a ``- YYYY-MM-DD`` date — except the single oldest
  (genesis) entry, which may use the ``— initial release`` form, and
* **every stable ``vX.Y.Z`` release tag has a matching ``## [X.Y.Z]``
  section** — the direct guard against a dropped header.  The test jobs
  of both pipelines (``ci.yml`` and the GitLab release leg) fetch the
  whole history and its tags, so on any CI a checkout with no tag fails
  it; elsewhere it skips where git/tags are unavailable (e.g. a source
  tarball).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_REPO_ROOT = Path(__file__).resolve().parents[2]
_CHANGELOG = _REPO_ROOT / "CHANGELOG.md"

# Any released-version header: `## [X.Y.Z]` (ignores `## [Unreleased]`).
_ANY_VERSION = re.compile(r"^## \[(\d+)\.(\d+)\.(\d+)\]", re.MULTILINE)
# A dated released header: `## [X.Y.Z] - YYYY-MM-DD`.
_DATED_VERSION = re.compile(
    r"^## \[(\d+)\.(\d+)\.(\d+)\] - \d{4}-\d{2}-\d{2}\s*$", re.MULTILINE
)
_STABLE_TAG = re.compile(r"^v(\d+\.\d+\.\d+)$")


def _changelog_text() -> str:
    # read_text uses universal newlines, so a CRLF file is normalised to \n
    # and the ^/$ MULTILINE anchors behave regardless of the on-disk endings.
    return _CHANGELOG.read_text(encoding="utf-8")


def _versions(pattern: re.Pattern[str]) -> list[tuple[int, int, int]]:
    return [(int(a), int(b), int(c)) for a, b, c in pattern.findall(_changelog_text())]


def test_changelog_exists() -> None:
    assert _CHANGELOG.is_file()


def test_unreleased_section_present() -> None:
    """`## [Unreleased]` must exist — new entries land there and the release
    cut renames it to the new version."""
    assert re.search(r"^## \[Unreleased\]\s*$", _changelog_text(), re.MULTILINE), (
        "CHANGELOG.md is missing its `## [Unreleased]` section header"
    )


def test_released_headers_unique_and_descending() -> None:
    """Released-version headers are unique and strictly descending (newest
    first) — catches duplicate or out-of-order sections."""
    versions = _versions(_ANY_VERSION)
    assert versions, "no `## [X.Y.Z]` release headers found in CHANGELOG"
    assert len(versions) == len(set(versions)), (
        f"duplicate version header(s) in CHANGELOG: {versions}"
    )
    assert versions == sorted(versions, reverse=True), (
        f"CHANGELOG version headers must be strictly descending (newest first); got {versions}"
    )


def test_released_headers_are_dated_except_genesis() -> None:
    """Every released header carries a `- YYYY-MM-DD` date, except the single
    oldest (genesis) entry, which may use the `— initial release` form."""
    all_versions = _versions(_ANY_VERSION)
    dated = set(_versions(_DATED_VERSION))
    undated = [v for v in all_versions if v not in dated]
    assert len(undated) <= 1, (
        f"release header(s) missing a `- YYYY-MM-DD` date: "
        f"{['.'.join(map(str, v)) for v in undated]}"
    )
    if undated:
        assert undated[0] == min(all_versions), (
            "only the oldest (genesis) release header may omit a date; "
            f"undated header {'.'.join(map(str, undated[0]))} is not the oldest"
        )


def _git_stable_tags() -> list[str] | None:
    try:
        result = subprocess.run(
            ["git", "tag", "--list", "v*"],
            cwd=_REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    tags = [m.group(1) for line in result.stdout.splitlines() if (m := _STABLE_TAG.match(line.strip()))]
    return tags


def _on_ci() -> bool:
    """Whether this run is on CI: GitHub Actions and the forge's runner
    set ``GITHUB_ACTIONS``, GitLab sets ``GITLAB_CI``, and each of them
    (and most others) sets ``CI``."""
    return (
        os.environ.get("GITHUB_ACTIONS") == "true"
        or os.environ.get("GITLAB_CI") == "true"
        or os.environ.get("CI", "").lower() in ("true", "1")
    )


def test_every_release_tag_has_changelog_entry() -> None:
    """The regression guard: each stable `vX.Y.Z` release tag must have a
    matching `## [X.Y.Z]` CHANGELOG section.  This is exactly what the dropped
    `[0.2.0]` header (restored in #111) violated.  Skips where git/tags are
    unavailable; the CI test job fetches full history + tags."""
    tags = _git_stable_tags()
    if not tags:
        # In CI the test job checks out with fetch-depth: 0 (GIT_DEPTH "0" on
        # the GitLab leg: full history + tags), so a tag-less checkout THERE
        # means that fetch regressed and the release guard is silently
        # disarmed — setuptools_scm would then guess a `.devN` version and
        # nothing else goes red.  Fail loudly on any CI rather than skip (P7):
        # while it asked for GitHub Actions alone, the GitLab leg's own gate
        # would have skipped it.  The skip stays for legitimate tarball /
        # shallow local checkouts.
        if _on_ci():
            pytest.fail(
                "no git tags visible in CI — the test checkout lost its "
                "full-history+tags fetch (fetch-depth: 0). The tag↔CHANGELOG "
                "release guard is silently disarmed; restore the deep fetch."
            )
        pytest.skip("no git tags available (shallow / tarball checkout) — tag↔changelog check skipped")
    headers = {".".join(map(str, v)) for v in _versions(_ANY_VERSION)}
    missing = sorted(t for t in tags if t not in headers)
    assert not missing, (
        f"release tag(s) with no `## [X.Y.Z]` CHANGELOG section: {missing}. "
        "A header was likely dropped — restore it (see the #111 [0.2.0] restore)."
    )


class TestOnCi:
    """The check above fails, rather than skips, on every CI."""

    _NAMES = ("CI", "GITHUB_ACTIONS", "GITLAB_CI")

    def _only(self, monkeypatch: pytest.MonkeyPatch, **env: str) -> None:
        for name in self._NAMES:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)

    @pytest.mark.parametrize(
        "env",
        [{"GITHUB_ACTIONS": "true"}, {"GITLAB_CI": "true"}, {"CI": "true"}, {"CI": "1"}],
    )
    def test_each_ci_is_ci(self, monkeypatch: pytest.MonkeyPatch, env: dict[str, str]) -> None:
        self._only(monkeypatch, **env)
        assert _on_ci()

    def test_no_ci_is_not(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._only(monkeypatch)
        assert not _on_ci()

    def test_on_gitlab_a_checkout_with_no_tag_fails(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._only(monkeypatch, GITLAB_CI="true", CI="true")
        monkeypatch.setattr(sys.modules[__name__], "_git_stable_tags", list)
        with pytest.raises(pytest.fail.Exception, match="no git tags visible in CI"):
            test_every_release_tag_has_changelog_entry()

    def test_off_ci_a_checkout_with_no_tag_skips(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._only(monkeypatch)
        monkeypatch.setattr(sys.modules[__name__], "_git_stable_tags", lambda: None)
        with pytest.raises(pytest.skip.Exception):
            test_every_release_tag_has_changelog_entry()


def _extended(pipeline: dict, job: dict) -> list[dict]:
    """*job* and every template it extends, nearest first."""
    chain, pending = [], [job]
    while pending:
        current = pending.pop(0)
        chain.append(current)
        extends = current.get("extends") or []
        for name in [extends] if isinstance(extends, str) else extends:
            pending.append(pipeline[name])
    return chain


def test_the_gitlab_jobs_that_run_the_unit_tier_fetch_the_whole_history() -> None:
    """The check above can fail on the GitLab leg only because that leg
    fetches every commit, and with them the tags (``GIT_DEPTH: "0"``):
    a job that ran the unit tier on a shallow or absent checkout would
    fail it there, so none may."""
    pipeline = yaml.safe_load((_REPO_ROOT / ".gitlab-ci.yml").read_text(encoding="utf-8"))
    assert str(pipeline["variables"]["GIT_DEPTH"]) == "0"
    runners = [
        name for name, job in pipeline.items()
        if isinstance(job, dict)
        and any("pytest tests/unit" in str(line) for line in job.get("script") or [])
    ]
    assert runners, "no GitLab job runs the unit tier"
    for name in runners:
        for part in _extended(pipeline, pipeline[name]):
            variables = part.get("variables") or {}
            assert str(variables.get("GIT_DEPTH", "0")) == "0", name
            assert variables.get("GIT_STRATEGY", "fetch") != "none", name
