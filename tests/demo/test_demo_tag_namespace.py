"""The `demo-v*` tag namespace must stay disjoint from the product release train.

The whole demo release design rests on one property: a `demo-vX.Y.Z` tag runs
the demo's jobs of the release pipeline (`.gitlab-ci.yml`) and **nothing
else**.  If a demo tag ran a product job it would publish a wheel to PyPI or
move the image's `:latest`; if it matched the changelog's tag regex it would
demand a CHANGELOG section that will never exist.  Both were verified by hand
during design ("`demo-` does not begin with `v`"), which makes them exactly
the kind of incidental property that rots.

Which tags start a pipeline at all is the pipeline's `workflow: rules`
(`tests/unit/test_release_leg.py` holds those).  Which jobs a tag then runs is
each job's `rules:`, its own or those of the last template it extends that
has any (`.product`, `.demo`).  This module reads the second, and types out
by hand which jobs each kind of tag runs, so that a new job fails here until
someone has said which tags run it.
"""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
PIPELINE = REPO_ROOT / ".gitlab-ci.yml"

# Representative demo tags, including the ones a slip of the finger produces.
DEMO_TAGS = ["demo-v0.1.0", "demo-v1.0.0", "demo-v1.2.3", "demo-v10.20.30"]
PRODUCT_TAGS = ["v0.8.1", "v1.2.3-rc1", "v10.20.30"]
# Shapes that start no pipeline, though each begins like a demo tag.  A
# pre-release suffix is among them: the signer identity a demo bundle is
# verified against names the tag exactly.
MALFORMED_DEMO_TAGS = [
    "demo-v1",          # the old integers-only shape
    "demo-v1.0",        # two components
    "demo-v1.2.3.4",    # four
    "demo-v1.2.3-rc1",  # pre-release suffix
    "demo-vfoo",
    "demo-v",
    "demo-v01a",
]

#: The jobs every release tag runs, and the jobs only one kind of tag runs,
#: typed by hand.  A product job may also be left out of a tag by a
#: condition of its own (a stable tag only, a token that is set), so a
#: product tag runs a SUBSET of the product jobs; a demo tag runs all of the
#: demo jobs.
EVERY_TAG = {"approve", "gate"}
PRODUCT_JOBS = {
    "build-dist", "pypi", "product-image", "image-dockerhub", "dockerhub-overview",
    "product-assets", "release-product", "site-check", "printed-commands",
    "scan-image",
}
DEMO_JOBS = {"demo-images", "demo-bundle", "release-demo", "scan-demo-images"}

_JOB_KEYS = {"script", "run", "trigger", "extends", "needs", "stage"}
_TAG_CONDITION = re.compile(r"\$CI_COMMIT_TAG =~ /((?:[^/\\]|\\.)*)/")


def pipeline() -> dict:
    return yaml.safe_load(PIPELINE.read_text(encoding="utf-8"))


def jobs(doc: dict) -> dict:
    return {
        name: job for name, job in doc.items()
        if isinstance(job, dict) and not name.startswith(".") and _JOB_KEYS & set(job)
    }


def job_rules(doc: dict, name: str) -> list | None:
    """A job's rules: its own, else those of the last template it extends
    that has any; None when neither has rules (the job runs for every
    pipeline)."""
    job = doc.get(name) or {}
    if "rules" in job:
        return job["rules"]
    parents = job.get("extends") or []
    for parent in reversed([parents] if isinstance(parents, str) else parents):
        found = job_rules(doc, parent)
        if found is not None:
            return found
    return None


def _matches(pattern: str, tag: str) -> bool:
    # RE2 (GitLab) and Python agree on these patterns; `$` is written `\Z`
    # for Python, which would otherwise match before a final newline.
    return re.search(pattern.replace("$", r"\Z"), tag) is not None


def runs(doc: dict, name: str, tag: str) -> bool:
    """Whether a tag can run the job.  Rules are read in order and the first
    that matches decides; a condition on anything but the tag is taken to
    hold, so the answer errs towards "it runs".  A rule with `||` is not
    read: it fails the check rather than be guessed at."""
    rules = job_rules(doc, name)
    if rules is None:
        return True
    for rule in rules:
        condition = str(rule.get("if", ""))
        if "||" in condition:
            raise AssertionError(f"{name}: a rule with `||` is not read here: {condition}")
        if all(_matches(p, tag) for p in _TAG_CONDITION.findall(condition)):
            return rule.get("when") != "never"
    return False


def jobs_run(doc: dict, tag: str) -> set[str]:
    return {name for name in jobs(doc) if runs(doc, name, tag)}


def workflow_patterns(doc: dict) -> list[str]:
    found = []
    for rule in doc["workflow"]["rules"]:
        found += _TAG_CONDITION.findall(str(rule.get("if", "")))
    return found


# ── Which jobs a tag runs ────────────────────────────────────────────────────
def test_every_job_is_written_out_for_one_kind_of_tag():
    every = set(jobs(pipeline()))
    assert every == EVERY_TAG | PRODUCT_JOBS | DEMO_JOBS, (
        f"jobs not written out here: {sorted(every - EVERY_TAG - PRODUCT_JOBS - DEMO_JOBS)}; "
        f"written out and gone: {sorted((EVERY_TAG | PRODUCT_JOBS | DEMO_JOBS) - every)}"
    )
    assert not (EVERY_TAG & PRODUCT_JOBS or EVERY_TAG & DEMO_JOBS or PRODUCT_JOBS & DEMO_JOBS)


@pytest.mark.parametrize("tag", DEMO_TAGS + MALFORMED_DEMO_TAGS)
def test_a_demo_tag_runs_no_product_job(tag):
    """A demo tag must not push a wheel, an image or a release of the product."""
    product = jobs_run(pipeline(), tag) & PRODUCT_JOBS
    assert not product, f"demo tag {tag!r} runs {sorted(product)}"


@pytest.mark.parametrize("tag", DEMO_TAGS)
def test_a_demo_tag_runs_the_demo_jobs(tag):
    assert jobs_run(pipeline(), tag) == EVERY_TAG | DEMO_JOBS


@pytest.mark.parametrize("tag", PRODUCT_TAGS)
def test_a_product_tag_runs_no_demo_job(tag):
    ran = jobs_run(pipeline(), tag)
    assert ran >= EVERY_TAG
    assert ran <= EVERY_TAG | PRODUCT_JOBS, sorted(ran - EVERY_TAG - PRODUCT_JOBS)


@pytest.mark.parametrize("tag", MALFORMED_DEMO_TAGS)
def test_a_malformed_demo_tag_starts_no_pipeline(tag):
    assert not any(_matches(p, tag) for p in workflow_patterns(pipeline())), tag


def test_the_demo_namespace_does_not_begin_with_v():
    """The design criterion, asserted directly: every product pattern starts
    with `v`, and the demo's with `demo-v`, so the two are disjoint by
    construction."""
    doc = pipeline()
    patterns = workflow_patterns(doc)
    for name in jobs(doc):
        for rule in job_rules(doc, name) or []:
            patterns += _TAG_CONDITION.findall(str(rule.get("if", "")))
    assert patterns
    for pattern in patterns:
        assert pattern.startswith(("^v", "^demo-v")), pattern


def test_the_job_reading_fails_on_each_defect():
    doc = {
        ".product": {"rules": [{"if": "$CI_COMMIT_TAG =~ /^v[0-9]/"}]},
        "gate": {"script": ["true"]},
        "pypi": {"extends": ".product", "script": ["true"]},
        "stable": {"script": ["true"], "rules": [
            {"if": "$CI_COMMIT_TAG =~ /^v[0-9]+\\.[0-9]+\\.[0-9]+$/ && $TOKEN"}]},
    }
    assert jobs_run(doc, "v1.2.3") == {"gate", "pypi", "stable"}
    assert jobs_run(doc, "v1.2.3-rc1") == {"gate", "pypi"}
    assert jobs_run(doc, "demo-v1.2.3") == {"gate"}
    wide = {**doc, ".product": {"rules": [{"if": "$CI_COMMIT_TAG =~ /v[0-9]/"}]}}
    assert "pypi" in jobs_run(wide, "demo-v1.2.3")
    own = {**doc, "pypi": {**doc["pypi"], "rules": [{"if": "$CI_PIPELINE_SOURCE == 'push'"}]}}
    assert "pypi" in jobs_run(own, "demo-v1.2.3")
    never = {**doc, "pypi": {**doc["pypi"], "rules": [
        {"if": "$CI_COMMIT_TAG =~ /^demo-/", "when": "never"}, {"when": "on_success"}]}}
    assert "pypi" not in jobs_run(never, "demo-v1.2.3")
    assert "pypi" in jobs_run(never, "v1.2.3")
    either = {**doc, "pypi": {**doc["pypi"], "rules": [{"if": "$A || $B"}]}}
    with pytest.raises(AssertionError, match="not read here"):
        jobs_run(either, "v1.2.3")


# ── Disjointness from the changelog obligation ───────────────────────────────
def test_demo_tags_are_exempt_from_the_changelog_release_regex():
    """`tests/unit/test_changelog.py` asserts every stable tag has a CHANGELOG
    section. Demo tags have no changelog entry by design, so they must not match
    its `_STABLE_TAG` regex — nor the `git tag --list v*` filter that feeds it.
    """
    from tests.unit import test_changelog

    for tag in DEMO_TAGS + MALFORMED_DEMO_TAGS:
        assert not test_changelog._STABLE_TAG.match(tag), (
            f"demo tag {tag!r} matches the changelog stable-tag regex and would "
            "demand a CHANGELOG section that will never exist"
        )
        assert not fnmatch.fnmatch(tag, "v*"), f"{tag!r} would be listed by `git tag --list v*`"


# ── The demo images ──────────────────────────────────────────────────────────
def _script(job: dict) -> str:
    def flat(value) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [value]
        return [s for item in value for s in flat(item)]

    return "\n".join(flat(job.get("before_script")) + flat(job.get("script")))


def test_no_signature_is_verified_against_a_regexp_identity():
    """A `--certificate-identity-regexp` ending in `@refs/tags/demo-v` would
    accept a signature minted by ANY demo tag's run: one version's signature
    passed off as another's."""
    doc = pipeline()
    scripts = [_script(job) for job in jobs(doc).values()]
    assert not any("--certificate-identity-regexp" in s for s in scripts)
    demo = [_script(doc[name]) for name in sorted(DEMO_JOBS)]
    assert any("--certificate-identity " in s for s in demo), (
        "expected at least one exact pinned signer identity in the demo's jobs"
    )


def test_the_demo_images_are_pushed_under_their_tag_alone():
    """Both demo images are trusted components consumed by digest; a floating
    `:latest` on them is exactly what the digest pin exists to avoid."""
    script = _script(pipeline()["demo-images"])
    tags = re.findall(r"(?:-t|--tag)[ =]\"?(\S+?)\"?(?:\s|$)", script)
    assert len(tags) == 2, tags
    for tag in tags:
        assert tag.endswith(":${CI_COMMIT_TAG}"), tag
    assert ":latest" not in script


def test_the_demo_images_use_no_shared_build_cache():
    """A writable cross-run cache could launder a poisoned layer into an image
    the job then signs and attests."""
    script = _script(pipeline()["demo-images"])
    for flag in ("--cache-from", "--cache-to"):
        assert flag not in script, flag
