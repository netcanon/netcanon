"""Nothing failable may sit between publishing an artifact and signing it.

A publishing job pushes its tags -- ``:latest`` included -- and from that
instant until ``cosign sign`` runs the registry serves an image nobody has
signed.  A step in that window that can fail turns a transient outage into a
*permanently* published unsigned tag: the job aborts, and the tag stays moved.

The rule was learned on the GitHub release leg, whose image workflow once
held three such steps in the window -- the Trivy scan, the SARIF upload
(``if: always()`` with no ``continue-on-error``, so its own failure killed the
job) and the cosign install itself -- so that a Code Scanning outage alone was
enough to ship an unsigned release.  The guard then named one workflow, and
the demo's workflow drifted into all three violations with nothing checking
it.  That is why each publishing job is a case here, and why a job that
pushes and is not a case fails (``test_every_gitlab_job_that_pushes_is_a_case``).

Releases are cut on GitLab.com (``.gitlab-ci.yml``).  GitHub holds a mirror
of the repository and runs no workflow that can publish
(``tests/unit/test_release_leg.py`` holds that), so the GitLab jobs are the
whole of what this module reads.

Known residual, deliberately not asserted away: ``demo-images`` pushes two
images before signing either, so a failure of the *second* push leaves the
*first* published unsigned.  That window holds only essential work (the other
push), and the job can be retried for the same tag, which pushes and signs
both, so the exposure is transient rather than permanent.  The window is therefore measured from the LAST push -- the
invariant is "nothing incidental in the window", not "one push per job".

Why this asserts on the pipeline's shape: the hazard is defined entirely by
the order of a job's script items and by how a failure propagates, both of
which are properties of the pipeline file, and these jobs run only on a
release tag, so nothing in PR CI can execute them.  Ordering is checked
against the parsed document rather than the raw text, so reformatting or a
comment edit cannot make it pass vacuously.  Deliberately in ``tests/unit``,
which every leg of CI runs.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_SIGN_MARKER = "cosign sign"
_SCAN_MARKERS = ("trivy", "sarif")


# ── The GitLab.com release leg ───────────────────────────────────────────────
#
# A GitLab job has no named steps: its `before_script` runs first, then each
# item of `script` in turn, and a failing item ends the job.  So the window is
# measured in script ITEMS: the signing tools are installed in
# `before_script`, the item that signs is the one right after the last item
# that pushes, and scanning lives in separate jobs that are
# `allow_failure: true`.

_GITLAB = _ROOT / ".gitlab-ci.yml"
_PUSH_MARKER = "--push"
_GITLAB_INSTALL_MARKER = "cosign-linux-amd64"
_GITLAB_VERIFY_MARKER = "cosign verify "


@dataclass(frozen=True)
class _GitLabCase:
    job: str
    pushes: int


_GITLAB_CASES = {
    "product-image": _GitLabCase(job="product-image", pushes=1),
    "demo-images": _GitLabCase(job="demo-images", pushes=2),
}


def _gitlab_doc() -> dict:
    return yaml.safe_load(_GITLAB.read_text(encoding="utf-8"))


def _items(value) -> list[str]:
    """A script, flattened: an anchor puts a list inside the list."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    out: list[str] = []
    for item in value:
        out.extend(_items(item))
    return out


def gitlab_window_problems(job: dict, pushes: int) -> list[str]:
    """What is wrong with one publishing job's signing window ([] if nothing)."""
    problems = []
    before = _items(job.get("before_script"))
    script = _items(job.get("script"))
    if not any(_GITLAB_INSTALL_MARKER in item for item in before):
        problems.append("cosign is not installed in before_script")
    if any(_PUSH_MARKER in item for item in before):
        problems.append("before_script pushes")
    push = [i for i, item in enumerate(script) if _PUSH_MARKER in item]
    sign = [i for i, item in enumerate(script) if _SIGN_MARKER + " " in item]
    verify = [i for i, item in enumerate(script) if _GITLAB_VERIFY_MARKER in item]
    if len(push) != pushes:
        problems.append(f"{len(push)} item(s) push, expected {pushes}")
    if not sign:
        problems.append("no item signs")
    if push and sign:
        if sign[0] != push[-1] + 1:
            problems.append(
                f"the first signing item is #{sign[0]}, the last push #{push[-1]}: "
                f"something sits between them"
            )
        if push != list(range(push[0], push[0] + len(push))):
            problems.append("the pushes are not consecutive")
    if not verify or (sign and verify[0] < sign[0]):
        problems.append("the signature is not verified after it is made")
    if any(m in item.lower() for item in before + script for m in _SCAN_MARKERS):
        problems.append("the publishing job scans; a scan belongs in its own job")
    return problems


def gitlab_scan_problems(doc: dict) -> list[str]:
    """Every job that scans can fail without failing the release."""
    problems = []
    for name, job in doc.items():
        if not isinstance(job, dict) or name.startswith("."):
            continue
        text = " ".join(_items(job.get("script")) + _items(job.get("before_script")))
        if "trivy" in text.lower():
            if job.get("allow_failure") is not True:
                problems.append(f"{name} scans but is not allow_failure: true")
            if _SIGN_MARKER in text or _PUSH_MARKER in text:
                problems.append(f"{name} scans and also publishes")
    return problems


@pytest.mark.parametrize("case_id", sorted(_GITLAB_CASES))
def test_the_gitlab_signing_window_holds_nothing_failable(case_id: str) -> None:
    case = _GITLAB_CASES[case_id]
    job = _gitlab_doc()[case.job]
    assert gitlab_window_problems(job, case.pushes) == [], (
        f".gitlab-ci.yml:{case.job} — see the module docstring and AGENTS.md "
        f"on the signing window"
    )


def test_the_gitlab_scans_cannot_fail_the_release() -> None:
    assert gitlab_scan_problems(_gitlab_doc()) == []


def test_every_gitlab_job_that_pushes_is_a_case() -> None:
    """A new publishing job is checked from the commit that adds it."""
    doc = _gitlab_doc()
    pushing = {
        name for name, job in doc.items()
        if isinstance(job, dict) and not name.startswith(".")
        and any(_PUSH_MARKER in item for item in _items(job.get("script")))
    }
    assert pushing == {c.job for c in _GITLAB_CASES.values()}, (
        f"jobs that push: {sorted(pushing)} — add each to _GITLAB_CASES"
    )


_GOOD_JOB = {
    "before_script": [["install cosign-linux-amd64"], "docker login"],
    "script": ["tags", "docker buildx build --push .", "cosign sign --yes x", "cosign verify x"],
}


@pytest.mark.parametrize(("change", "expected"), [
    ({"before_script": ["docker login"]}, "cosign is not installed"),
    ({"script": ["docker buildx build --push .", "jq .", "cosign sign --yes x",
                 "cosign verify x"]}, "something sits between them"),
    ({"script": ["docker buildx build --push .", "cosign sign --yes x"]}, "not verified"),
    ({"script": ["docker buildx build --push .", "cosign verify x", "cosign sign --yes x"]},
     "something sits between them"),
    ({"script": ["docker buildx build --push .", "cosign sign --yes x", "cosign verify x",
                 "trivy image x"]}, "scans"),
    ({"before_script": ["cosign-linux-amd64", "docker buildx build --push ."]},
     "before_script pushes"),
])
def test_the_gitlab_window_check_fails_on_each_defect(change: dict, expected: str) -> None:
    assert gitlab_window_problems(_GOOD_JOB, 1) == []
    problems = gitlab_window_problems({**_GOOD_JOB, **change}, 1)
    assert any(expected in p for p in problems), problems


def test_the_gitlab_scan_check_fails_on_each_defect() -> None:
    assert gitlab_scan_problems({"s": {"script": ["trivy x"], "allow_failure": True}}) == []
    assert gitlab_scan_problems({"s": {"script": ["trivy x"]}})
    assert gitlab_scan_problems(
        {"s": {"script": ["trivy x", "cosign sign y"], "allow_failure": True}})


# A copy of the image to another registry (the Docker Hub mirror) is not
# signed there.  What keeps it out of the signing window is
# what it copies and when: the digest `product-image` signed and verified,
# from a job that waits for `product-image`, with the copy's digest compared
# afterwards.
_COPY_MARKER = "imagetools create"
_SIGNED_DIGEST = '"${CI_REGISTRY_IMAGE}@${IMAGE_DIGEST}"'
# A copy INTO this project's registry of an image it does not build -- the
# demo stack's socket proxy and Caddy, by `demo-bundle` -- is no copy of a
# release: nothing of ours is in it and nothing here signs it.  It is told
# apart by its one line, and `bundle_image_problems` in test_release_leg.py
# holds it to the upstream digest and to `third-party/`.  Any other form of
# copy is held to the rules below.
_THIRD_PARTY_COPY = ('docker buildx imagetools create --prefer-index=false '
                     '--tag "$3:${1##*:}" "${1%:*}@$2"')


def gitlab_copy_problems(doc: dict) -> list[str]:
    """What is wrong with each job that copies an image elsewhere ([] if nothing)."""
    problems = []
    for name, job in doc.items():
        if not isinstance(job, dict) or name.startswith("."):
            continue
        lines = [ln.strip() for item in _items(job.get("script")) + _items(job.get("before_script"))
                 for ln in item.splitlines()]
        copies = [i for i, ln in enumerate(lines) if _COPY_MARKER in ln and ln != _THIRD_PARTY_COPY]
        if not copies:
            continue
        needs = [n.get("job") if isinstance(n, dict) else n for n in job.get("needs") or []]
        if "product-image" not in needs:
            problems.append(f"{name} copies without waiting for `product-image`")
        for i in copies:
            if not lines[i].endswith(_SIGNED_DIGEST):
                problems.append(f"{name} copies something other than the signed digest")
            if not any("imagetools inspect" in ln for ln in lines[i + 1:]) or \
                    not any('!= "$IMAGE_DIGEST"' in ln for ln in lines[i + 1:]):
                problems.append(f"{name} does not compare the copy's digest with the signed one")
        if _SIGN_MARKER + " " in " ".join(lines):
            problems.append(f"{name} copies and signs: a signature belongs to `product-image`")
    return problems


def test_a_gitlab_copy_is_of_the_signed_digest() -> None:
    doc = _gitlab_doc()
    assert "image-dockerhub" in doc
    assert gitlab_copy_problems(doc) == []


_GOOD_COPY = {
    "needs": [{"job": "product-image", "artifacts": True}],
    "script": [
        'for t in a; do\n'
        'docker buildx imagetools create --tag "d:$t" "${CI_REGISTRY_IMAGE}@${IMAGE_DIGEST}"\n'
        'copied="$(docker buildx imagetools inspect "d:$t" --format x | jq -r .digest)"\n'
        'if [ "$copied" != "$IMAGE_DIGEST" ]; then exit 1; fi\ndone'],
}


@pytest.mark.parametrize(("change", "expected"), [
    ({"needs": [{"job": "build-dist"}]}, "without waiting"),
    ({"needs": None}, "without waiting"),
    ({"script": [_GOOD_COPY["script"][0].replace(
        '"${CI_REGISTRY_IMAGE}@${IMAGE_DIGEST}"', '"${CI_REGISTRY_IMAGE}:latest"')]},
     "other than the signed digest"),
    ({"script": [_GOOD_COPY["script"][0].split("copied=")[0]]}, "does not compare"),
    ({"script": [_GOOD_COPY["script"][0] + "\ncosign sign --yes d"]}, "copies and signs"),
])
def test_the_gitlab_copy_check_fails_on_each_defect(change: dict, expected: str) -> None:
    assert gitlab_copy_problems({"c": _GOOD_COPY}) == []
    problems = gitlab_copy_problems({"c": {**_GOOD_COPY, **change}})
    assert any(expected in p for p in problems), problems


def test_a_third_party_copy_is_told_apart_by_its_one_line() -> None:
    script = "\n".join(_items(_gitlab_doc()["demo-bundle"]["script"]))
    assert _THIRD_PARTY_COPY in [ln.strip() for ln in script.splitlines()]
    job = {"needs": ["demo-images"], "script": [_THIRD_PARTY_COPY]}
    assert gitlab_copy_problems({"c": job}) == []
    loose = {"needs": ["demo-images"], "script": [_THIRD_PARTY_COPY.replace("@$2", ":latest")]}
    assert any("without waiting" in p for p in gitlab_copy_problems({"c": loose}))
