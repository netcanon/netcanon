"""Nothing failable may sit between publishing an artifact and signing it.

``docker-publish.yml`` pushes every tag — ``:latest`` included — in its
``Build and push`` step.  From that instant until ``cosign sign`` runs, GHCR is
serving an image nobody has signed.  A step in that window that can fail turns
a transient outage into a *permanently* published unsigned ``:latest``: the job
aborts, and the tag stays moved.

The window used to hold three such steps — the Trivy scan, the SARIF upload
(``if: always()`` but no ``continue-on-error``, so its own failure killed the
job), and the cosign install itself.  A GitHub Code Scanning outage was
therefore sufficient to ship an unsigned release.

**This guard covers ``demo-publish.yml`` too, since #446's review found the
same shape there.**  The rule in AGENTS.md is stated generally, but the guard
that enforced it named exactly one workflow, so ``demo-publish.yml`` was never
checked and had drifted into all three violations: the cosign install sat
*after* both image pushes, the SARIF upload was ``if: always()`` with no
``continue-on-error``, and signature verification sat *behind* the scanning
steps that could abort the job.  That workflow signs the demo warden and
authz-shim — Trusted Computing Base components — so it is the more sensitive
of the two, not the less.

Known residual, deliberately not asserted away: ``demo-publish``'s
``warden-image`` job pushes two images before signing either, so a failure of
the *second* push leaves the *first* published unsigned.  That window contains
only essential work (the other push), not incidental steps, and unlike
``:latest`` a demo tag is re-pushable, so the exposure is transient rather than
permanent.  ``test_signing_immediately_follows_the_push`` therefore measures
from the LAST push — the invariant is "nothing incidental in the window", not
"exactly one push per job".

Why this asserts on YAML shape, when ``tests/demo/test_msi_publish_gate.py``
argues that asserting "the gate step exists" proves only that the YAML has a
step and not that it works: that objection is about using structure as a
*proxy* for behaviour.  Here the structure IS the behaviour under test.  The
hazard is defined entirely by step ordering and failure propagation, both of
which are properties of the workflow file — there is no runtime artefact to
inspect instead, and these workflows only ever run on a version tag, so nothing
in PR CI can execute them.  Ordering is therefore checked directly, and checked
against the parsed document rather than the raw text so that reformatting,
re-indentation or comment edits cannot make it pass vacuously.

Deliberately in ``tests/unit`` and not ``tests/demo``: when this guard was
written ``tests/demo`` ran only inside ``demo-publish.yml``, so a guard placed
there would not have gated a single pull request — nor caught this drift,
since it would only have run at the moment it was already too late.  CI now
runs ``tests/demo`` in one leg of its Tests job as well; the guard stays where
every leg reads it.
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
_INSTALL_MARKER = "cosign-installer"


@dataclass(frozen=True)
class _Case:
    workflow: str
    job: str
    push_steps: tuple[str, ...]
    verify_marker: str


_CASES = {
    "docker-publish": _Case(
        workflow="docker-publish.yml",
        job="build-and-publish",
        push_steps=("Build and push",),
        verify_marker="verify signature",
    ),
    "demo-publish": _Case(
        workflow="demo-publish.yml",
        job="warden-image",
        push_steps=("Build + push warden", "Build + push authz-shim"),
        verify_marker="verify both signatures",
    ),
}

_IDS = sorted(_CASES)


def _steps(case: _Case) -> list[dict]:
    path = _ROOT / ".github" / "workflows" / case.workflow
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    return doc["jobs"][case.job]["steps"]


def _index_of_name(steps: list[dict], name: str, case: _Case) -> int:
    for i, step in enumerate(steps):
        if step.get("name") == name:
            return i
    raise AssertionError(
        f"no step named {name!r} in {case.workflow}:{case.job} — if it was "
        f"renamed, update this guard rather than deleting it"
    )


def _index_of_sign(steps: list[dict], case: _Case) -> int:
    for i, step in enumerate(steps):
        if _SIGN_MARKER in str(step.get("run", "")):
            return i
    raise AssertionError(
        f"no step in {case.workflow}:{case.job} runs {_SIGN_MARKER!r} — the "
        f"publish path no longer signs the artifact it pushes"
    )


@pytest.mark.parametrize("case_id", _IDS)
def test_signing_tooling_is_installed_before_the_push(case_id: str) -> None:
    """cosign is on the runner BEFORE anything is published.

    Installing it afterwards puts a network-dependent download inside the
    unsigned window: if the install fails, the artifact is already public and
    can never be signed by that run.  This is the assertion `demo-publish.yml`
    failed — its cosign install sat after both image pushes.
    """
    case = _CASES[case_id]
    steps = _steps(case)
    install = next(
        (i for i, s in enumerate(steps) if _INSTALL_MARKER in str(s.get("uses", ""))),
        None,
    )
    assert install is not None, (
        f"{case.workflow}:{case.job} never installs cosign, yet signs — the "
        f"signing step must be relying on a preinstalled binary that is not "
        f"guaranteed"
    )
    first_push = min(_index_of_name(steps, n, case) for n in case.push_steps)
    assert install < first_push, (
        f"cosign is installed at step {install} but the first push is at step "
        f"{first_push} in {case.workflow}:{case.job} — a failed install then "
        f"leaves a published, permanently unsigned artifact.  Hoist the "
        f"install above the push."
    )


@pytest.mark.parametrize("case_id", _IDS)
def test_signing_immediately_follows_the_push(case_id: str) -> None:
    """Zero incidental steps between publishing and signing.

    Measured from the LAST push, so a job that batches several pushes is
    allowed — see the module docstring on that residual.  Every other step in
    between is one more way to end up with a published, unsigned artifact.
    """
    case = _CASES[case_id]
    steps = _steps(case)
    last_push = max(_index_of_name(steps, n, case) for n in case.push_steps)
    sign = _index_of_sign(steps, case)
    assert sign > last_push, (
        f"{_SIGN_MARKER!r} runs at step {sign} but the last push is at step "
        f"{last_push} in {case.workflow}:{case.job} — signing must follow the "
        f"push, not precede it"
    )
    between = [str(s.get("name")) for s in steps[last_push + 1:sign]]
    assert not between, (
        f"{len(between)} step(s) sit between the push and the signature in "
        f"{case.workflow}:{case.job}, so a failure in any of them leaves the "
        f"registry serving an unsigned artifact with the tag already moved: "
        f"{between}.  Move them after the signing chain (prerequisite tooling "
        f"like the cosign install belongs BEFORE the push)."
    )


@pytest.mark.parametrize("case_id", _IDS)
def test_image_scanning_runs_after_the_image_is_signed(case_id: str) -> None:
    """Trivy and its SARIF upload are reporting, not gating.

    They scan an artifact that is already published, so running them before
    the signature buys nothing and costs the release its signature when Code
    Scanning has a bad day.
    """
    case = _CASES[case_id]
    steps = _steps(case)
    sign = _index_of_sign(steps, case)
    offenders = [
        (i, str(s.get("name")))
        for i, s in enumerate(steps[:sign])
        if any(m in str(s.get("name", "")).lower() for m in _SCAN_MARKERS)
    ]
    assert not offenders, (
        f"image-scanning step(s) run before the signature at step {sign} in "
        f"{case.workflow}:{case.job}: {offenders}.  Scanning is informational "
        f"(the Trivy step sets `exit-code: 0`); it must not be able to abort "
        f"the job while the pushed tags are unsigned."
    )


@pytest.mark.parametrize("case_id", _IDS)
def test_sarif_upload_cannot_fail_the_publish(case_id: str) -> None:
    """The SARIF upload is explicitly non-fatal.

    ``if: always()`` only guarantees the step RUNS after an earlier failure —
    it does nothing about the step failing on its own, which is exactly what a
    Code Scanning outage looks like.  ``continue-on-error`` is the property
    that keeps a reporting hiccup from failing a release.
    """
    case = _CASES[case_id]
    for step in _steps(case):
        if "sarif" in str(step.get("name", "")).lower():
            assert step.get("continue-on-error") is True, (
                f"step {step.get('name')!r} in {case.workflow}:{case.job} "
                f"uploads scan results but is not `continue-on-error: true` — "
                f"a Code Scanning outage would fail the publish job.  "
                f"`if: always()` does NOT cover this; it governs whether the "
                f"step runs, not whether its own failure propagates."
            )
            return
    raise AssertionError(
        f"no SARIF upload step found to check in {case.workflow}:{case.job}"
    )


@pytest.mark.parametrize("case_id", _IDS)
def test_the_signature_is_verified_before_scanning_reports(case_id: str) -> None:
    """The post-publish signature smoke test stays inside the trusted chain.

    It is the step that proves the signature is real; ordering it after the
    scanning steps would let a scan failure skip verification entirely.
    """
    case = _CASES[case_id]
    steps = _steps(case)
    verify = next(
        (i for i, s in enumerate(steps)
         if case.verify_marker in str(s.get("name", "")).lower()),
        None,
    )
    assert verify is not None, (
        f"the post-publish signature smoke test is gone from "
        f"{case.workflow}:{case.job} (looked for {case.verify_marker!r})"
    )
    scans = [
        i for i, s in enumerate(steps)
        if any(m in str(s.get("name", "")).lower() for m in _SCAN_MARKERS)
    ]
    assert all(verify < i for i in scans), (
        f"signature verification is at step {verify} but scanning runs at "
        f"{scans} in {case.workflow}:{case.job} — verification must not sit "
        f"behind a step that can abort."
    )


# ── The GitLab.com release leg ───────────────────────────────────────────────
#
# The same rule, on `.gitlab-ci.yml`.  A GitLab job has no named steps: its
# `before_script` runs first, then each item of `script` in turn, and a
# failing item ends the job.  So the window is measured in script ITEMS: the
# signing tools are installed in `before_script`, the item that signs is the
# one right after the last item that pushes, and scanning lives in separate
# jobs that are `allow_failure: true`.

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
# signed there, on either leg.  What keeps it out of the signing window is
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
