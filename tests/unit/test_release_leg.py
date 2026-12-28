"""The release leg: one switch, and every job behind its gate.

Releases are cut on GitLab.com (``.gitlab-ci.yml``), which runs only while
the project's ``RELEASE_LEG`` variable is ``on``.  GitHub holds a mirror of
the repository: the workflows there run tests and scans, and none of them can
publish.  What this module holds:

* no GitHub workflow holds a publishing permission or reads a secret that
  publishes, so a mirror that runs its workflows publishes nothing;
* the GitLab pipeline runs for nothing but a release tag with the switch on,
  and every job in it waits for its own gate;
* that gate states its own time limit, and prints the one that holds;
* no job has a name GitLab reads at the top level as a keyword, which makes
  the whole file invalid;
* the GitLab pipeline asks GitHub nothing and signs nothing GitHub built;
* a buildx builder is made on a docker context the job made first, since
  buildx makes none from the TLS settings in the environment alone;
* no entry of a job's script leaves the shell in a directory the next entry
  then starts in, since every entry of a job runs in one shell;
* the pipeline's Python image is the Dockerfile's base; the demo bundle
  uploads, links and sums the same files; and it fills every value the
  whitepaper leaves for the build;
* the Python base image's line, and the lines above it up to
  ``variables:``, stay in the one shape the release gate reads;
* every document that prints the signer identity of the releases made on
  GitHub (up to 0.7.7, and the demo bundles of that time) prints the GitLab
  one beside it, exactly, and the placeholder the GitLab project path
  replaced is named only where a check refuses it.

Each check is a function over the parsed text, and each is handed a text with
the defect it is for and has to fail (the ``*_fails_*`` tests).

The structure IS the behaviour here: the pipeline runs only on a release
tag, so nothing in PR CI can execute it (see
``test_docker_publish_signing_window.py`` for the same argument).
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS = _ROOT / ".github" / "workflows"
_GITLAB = _ROOT / ".gitlab-ci.yml"

#: Write permissions that publish something outside the repository's own
#: issues and code-scanning alerts.
PUBLISHING_PERMISSIONS = {"attestations", "contents", "id-token", "packages", "pages"}
#: The secrets a GitHub workflow may read.  Neither publishes: the PII
#: guard's list of tokens, and the token every workflow is given.
READABLE_SECRETS = {"GITHUB_TOKEN", "PII_GUARD_TOKENS"}

PLACEHOLDER = "GITLAB_NAMESPACE"
#: Every tracked file that names the GitLab namespace placeholder.  The
#: project's GitLab.com group exists and every document prints its path, so
#: what names the placeholder is the landing page's publish check, which
#: fails a page that prints it again -- and this module.
PLACEHOLDER_FILES = {
    ".gitlab-ci.yml",
    "tests/unit/test_release_leg.py",
}

_GITHUB_ISSUER = "https://token.actions.githubusercontent.com"
_GITLAB_ISSUER = "https://gitlab.com"


def _yaml(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _text(rel: str) -> str:
    return (_ROOT / rel).read_text(encoding="utf-8")


def _items(value) -> list[str]:
    """A GitLab script, flattened: an anchor puts a list inside the list."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    out: list[str] = []
    for item in value:
        out.extend(_items(item))
    return out


# ── GitHub holds a mirror: nothing there can publish ─────────────────────────
#
# The repository is mirrored to GitHub, and releases are not cut there.  A
# mirror whose workflows ran would run every file below, so none of them may
# hold what publishes: a write permission outside issues and code scanning,
# or a secret other than the two listed.  A workflow with no permissions at
# its top takes the repository's default, which can be write, so it names
# its own.


def publishing_permissions(doc: dict) -> set[str]:
    """The publishing permissions a workflow grants, at its top or in a job."""
    blocks = [doc.get("permissions")]
    blocks += [job.get("permissions") for job in (doc.get("jobs") or {}).values()
               if isinstance(job, dict)]
    granted: set[str] = set()
    for block in blocks:
        if block == "write-all":
            return set(PUBLISHING_PERMISSIONS)
        if isinstance(block, dict):
            granted |= {k for k, v in block.items() if v == "write"}
    return granted & PUBLISHING_PERMISSIONS


def secrets_read(text: str) -> set[str]:
    """The secrets a workflow names, and ``*`` for a form that names none
    (an index, the whole map, every secret handed to a called workflow)."""
    found = set(re.findall(r"\bsecrets\.([A-Za-z0-9_]+)", text))
    if re.search(r"\bsecrets\s*\[|toJSON\(\s*secrets\s*\)|secrets:\s*inherit", text):
        found.add("*")
    return found


def publishing_problems(text: str) -> list[str]:
    doc = yaml.safe_load(text)
    problems = []
    if doc.get("permissions") is None:
        problems.append("no permissions at its top, so the repository's default applies")
    granted = publishing_permissions(doc)
    if granted:
        problems.append(f"grants {sorted(granted)}")
    extra = secrets_read(text) - READABLE_SECRETS
    if extra:
        problems.append(f"reads {sorted(extra)}")
    return problems


_GITHUB_WORKFLOWS = sorted(path.name for path in _WORKFLOWS.glob("*.y*ml"))


def test_the_mirror_has_workflows_to_check() -> None:
    assert "ci.yml" in _GITHUB_WORKFLOWS, _GITHUB_WORKFLOWS


@pytest.mark.parametrize("name", _GITHUB_WORKFLOWS)
def test_no_github_workflow_can_publish(name: str) -> None:
    assert publishing_problems(_text(f".github/workflows/{name}")) == [], name


def test_the_publishing_check_fails_on_each_defect() -> None:
    good = ("permissions:\n  contents: read\njobs:\n  a:\n    steps:\n"
            "      - run: echo ${{ secrets.PII_GUARD_TOKENS }}\n")
    assert publishing_problems(good) == []
    assert publishing_problems(good.replace("contents: read", "issues: write")) == []
    assert publishing_problems("jobs:\n  a: {}\n") == [
        "no permissions at its top, so the repository's default applies"]
    assert publishing_problems(good.replace("contents: read", "contents: write")) == [
        "grants ['contents']"]
    assert publishing_problems(good + "  b:\n    permissions:\n      packages: write\n") == [
        "grants ['packages']"]
    assert publishing_problems("permissions: write-all\njobs: {}\n") == [
        f"grants {sorted(PUBLISHING_PERMISSIONS)}"]
    assert publishing_problems(good.replace("PII_GUARD_TOKENS", "DOCKERHUB_TOKEN")) == [
        "reads ['DOCKERHUB_TOKEN']"]
    assert publishing_problems(good.replace("secrets.PII_GUARD_TOKENS", "toJSON(secrets)")) == [
        "reads ['*']"]
    assert publishing_problems(good + "  c:\n    uses: ./x.yml\n    secrets: inherit\n") == [
        "reads ['*']"]


# ── The GitLab pipeline: when it runs ────────────────────────────────────────

_PRODUCT_TAGS = ["v0.7.8", "v1.2.3-rc1", "v0.1.0-rc5", "v10.20.30"]
_DEMO_TAGS = ["demo-v0.1.10", "demo-v1.0.0"]
_NOT_RELEASES = [
    "v1.2", "1.2.3", "v1.2.3-", "v1.2.3/x", "vX.Y.Z", "main", "demo-v0.1",
    "demo-v0.1.0-rc1", "xv1.2.3", "v1.2.3\n", "demo-v1.0.0 ", "",
]


def _outside_parentheses(condition: str) -> str:
    """The condition with regex literals and parenthesised groups taken out."""
    condition = re.sub(r"=~\s*/(?:[^/\\]|\\.)*/", "=~ R", condition)
    while True:
        shorter = re.sub(r"\([^()]*\)", "G", condition)
        if shorter == condition:
            return condition
        condition = shorter


def workflow_rule_problems(rules: list) -> list[str]:
    problems = []
    if not rules or rules[-1] != {"when": "never"}:
        problems.append("the last rule is not a bare `when: never`")
    for rule in rules[:-1]:
        condition = rule.get("if", "")
        if set(rule) != {"if"}:
            problems.append(f"a rule carries more than `if`: {sorted(rule)}")
        top = _outside_parentheses(condition)
        if not top.startswith('$RELEASE_LEG == "on" && '):
            problems.append(f"a rule does not begin with the switch: {condition}")
        if "||" in top:
            problems.append(f"a rule has `||` outside parentheses: {condition}")
        if "$CI_COMMIT_TAG =~" not in condition:
            problems.append(f"a rule does not require a tag: {condition}")
    return problems


def _tag_patterns(rules: list) -> list[str]:
    found = []
    for rule in rules[:-1]:
        found += re.findall(r"\$CI_COMMIT_TAG =~ /((?:[^/\\]|\\.)*)/", rule.get("if", ""))
    return found


def _fires(patterns: list[str], tag: str) -> int:
    # RE2 (GitLab) and Python agree on these patterns: anchors, classes,
    # counted groups.  `$` is written `\Z` for Python, which would otherwise
    # match before a final newline.
    return sum(1 for p in patterns if re.search(p.replace("$", r"\Z"), tag))


def test_the_pipeline_runs_for_a_release_tag_with_the_switch_on_and_nothing_else() -> None:
    rules = _yaml(_GITLAB)["workflow"]["rules"]
    assert workflow_rule_problems(rules) == []
    patterns = _tag_patterns(rules)
    for tag in _PRODUCT_TAGS + _DEMO_TAGS:
        assert _fires(patterns, tag) == 1, tag
    for tag in _NOT_RELEASES:
        assert _fires(patterns, tag) == 0, repr(tag)


def test_the_gate_checks_the_tag_again_with_the_same_patterns() -> None:
    """A rule edited in `workflow:` cannot widen what a job publishes."""
    doc = _yaml(_GITLAB)
    gate = " ".join(_items(doc["gate"]["script"]))
    for pattern in _tag_patterns(doc["workflow"]["rules"]):
        assert f'"$CI_COMMIT_TAG" =~ {pattern} ]]' in gate, pattern


def test_the_rule_check_fails_on_each_defect() -> None:
    good = [{"if": '$RELEASE_LEG == "on" && ($A == "x" || $B == "y") && $CI_COMMIT_TAG =~ /^v1$/'},
            {"when": "never"}]
    assert workflow_rule_problems(good) == []
    cases = {
        "the last rule": good[:1],
        "begin with the switch": [{"if": '$CI_COMMIT_TAG =~ /^v1$/'}, {"when": "never"}],
        "outside parentheses": [
            {"if": '$RELEASE_LEG == "on" && $CI_COMMIT_TAG =~ /^v1$/ || $X == "1"'},
            {"when": "never"}],
        "require a tag": [{"if": '$RELEASE_LEG == "on" && $X == "1"'}, {"when": "never"}],
        "more than": [{"if": good[0]["if"], "when": "manual"}, {"when": "never"}],
    }
    for expected, rules in cases.items():
        assert any(expected in p for p in workflow_rule_problems(rules)), expected
    # A `|` inside a regex literal is not the operator.
    assert workflow_rule_problems(
        [{"if": '$RELEASE_LEG == "on" && $CI_COMMIT_TAG =~ /^(a||b)$/'}, {"when": "never"}]) == []


# ── The GitLab pipeline: every job behind its own gate ───────────────────────

#: The top-level keys GitLab reads as keywords, never as jobs: its five global
#: keywords and the five deprecated global defaults, which its job-name
#: limitations list as names a job cannot have.  A job given one of them is
#: not a job: GitLab validates it as that keyword, the whole file is invalid,
#: and every pipeline fails at creation with no job in it -- a job named
#: `image` did exactly that, the first time the file reached GitLab.com.
_NOT_A_JOB_NAME = {"default", "include", "stages", "variables", "workflow",
                   "image", "services", "cache", "before_script", "after_script"}
#: What makes a top-level mapping a job (or meant as one).  Not `rules`:
#: `workflow` has rules of its own.
_JOB_KEYS = {"script", "run", "trigger", "extends", "needs", "stage"}
_RESERVED = _NOT_A_JOB_NAME


def _jobs(doc: dict) -> dict:
    return {
        name: job for name, job in doc.items()
        if isinstance(job, dict) and not name.startswith(".") and name not in _RESERVED
    }


def jobs_not_behind_the_gate(doc: dict) -> list[str]:
    jobs = _jobs(doc)

    def needs(job: dict) -> list[str] | None:
        if "needs" not in job:
            return None
        return [n if isinstance(n, str) else n["job"] for n in job["needs"]]

    behind: set[str] = {"gate"}
    changed = True
    while changed:
        changed = False
        for name, job in jobs.items():
            if name in behind:
                continue
            listed = needs(job)
            if listed and any(n in behind for n in listed):
                behind.add(name)
                changed = True
    problems = sorted(set(jobs) - behind - {"approve"})
    if "gate" not in jobs or needs(jobs["gate"]) != ["approve"]:
        problems.insert(0, "gate (missing, or it does not wait for approve alone)")
    if "approve" not in jobs or jobs["approve"].get("needs") != []:
        problems.insert(0, "approve (missing, or it waits for something)")
    return problems


def test_every_gitlab_job_waits_for_the_gate() -> None:
    assert jobs_not_behind_the_gate(_yaml(_GITLAB)) == []


def test_the_gate_check_fails_on_each_defect() -> None:
    good = {"approve": {"needs": [], "script": "x"},
            "gate": {"needs": [{"job": "approve", "artifacts": False}], "script": "x"},
            "a": {"needs": ["gate"]},
            "b": {"needs": [{"job": "a", "artifacts": True}]}}
    assert jobs_not_behind_the_gate(good) == []
    # Waiting for the click is not waiting for the gate.
    assert jobs_not_behind_the_gate({**good, "c": {"needs": ["approve"]}}) == ["c"]
    assert jobs_not_behind_the_gate({**good, "gate": {"needs": [], "script": "x"}})[0] \
        .startswith("gate")
    assert jobs_not_behind_the_gate({**good, "approve": {"needs": ["a"], "script": "x"}})[0] \
        .startswith("approve")
    assert jobs_not_behind_the_gate({**good, "c": {"script": "x"}}) == ["c"]
    assert jobs_not_behind_the_gate({**good, "c": {"needs": []}}) == ["c"]
    assert jobs_not_behind_the_gate({**good, "c": {"needs": ["d"]}, "d": {"needs": ["c"]}}) \
        == ["c", "d"]
    assert any(p.startswith("gate") for p in jobs_not_behind_the_gate({"a": {"needs": ["gate"]}}))


def gate_limit_problems(doc: dict) -> list[str]:
    """What would leave the gate's time limit to a setting nobody reads here.

    The gate runs the whole unit tier, so it is the longest job, and the
    project's own limit is not in this file.  The limit it states is hours
    written out: GitLab takes no variable there.  The runner's maximum can
    still lower it, so the log's first line says which one holds.
    """
    gate = _jobs(doc).get("gate", {})
    problems = []
    if not re.fullmatch(r"[2-9]h", str(gate.get("timeout", ""))):
        problems.append("no limit of two hours or more")
    first = (_items(gate.get("script")) or [""])[0]
    if not (first.startswith("echo ") and "${CI_JOB_TIMEOUT:-" in first):
        problems.append("the first line does not print the limit")
    return problems


def test_the_gate_states_its_time_limit() -> None:
    assert gate_limit_problems(_yaml(_GITLAB)) == []


def test_the_time_limit_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    gate = doc["gate"]
    unlimited = {key: value for key, value in gate.items() if key != "timeout"}
    assert gate_limit_problems({**doc, "gate": unlimited}) == ["no limit of two hours or more"]
    for limit in ("1h", "60m", 3600, "$GATE_LIMIT"):
        assert gate_limit_problems({**doc, "gate": {**gate, "timeout": limit}}) \
            == ["no limit of two hours or more"], limit
    silent = {**gate, "script": gate["script"][1:]}
    assert gate_limit_problems({**doc, "gate": silent}) \
        == ["the first line does not print the limit"]


def approve_job_problems(doc: dict) -> list[str]:
    """What would let a release pipeline run, or run something, before the click."""
    job = _jobs(doc).get("approve")
    if job is None:
        return ["no approve job"]
    wanted = {"stage": "approve", "when": "manual", "allow_failure": False, "needs": [],
              "before_script": [], "after_script": [], "script": ["true"],
              "image": "$PYTHON_IMAGE", "inherit": {"default": ["tags"]},
              "variables": {"GIT_STRATEGY": "none"}}
    problems = [key for key, value in wanted.items() if key not in job or job[key] != value]
    problems += sorted(set(job) - set(wanted))
    if (doc.get("stages") or [None])[0] != "approve":
        problems.append("approve is not the first stage")
    return problems


def test_a_release_waits_for_one_approval() -> None:
    assert approve_job_problems(_yaml(_GITLAB)) == []


@pytest.mark.parametrize(("key", "value"), [
    ("stage", "gate"), ("when", "on_success"), ("allow_failure", True),
    ("needs", ["gate"]), ("before_script", ["x"]), ("after_script", ["x"]),
    ("script", ["python3 tools/x.py"]), ("image", "alpine:3"),
    ("inherit", {"default": True}), ("variables", {}),
    ("rules", [{"when": "always"}]), ("extends", ".docker"), ("services", ["x"]),
    ("artifacts", {"paths": ["x"]}), ("id_tokens", {"X": {"aud": "x"}}),
])
def test_the_approval_check_fails_on_each_defect(key: str, value: object) -> None:
    doc = _yaml(_GITLAB)
    broken = {**doc, "approve": {**doc["approve"], key: value}}
    assert key in approve_job_problems(broken)


def test_the_approval_check_fails_without_the_job_or_its_stage() -> None:
    doc = _yaml(_GITLAB)
    assert approve_job_problems({k: v for k, v in doc.items() if k != "approve"}) \
        == ["no approve job"]
    moved = {**doc, "stages": [*doc["stages"][1:], "approve"]}
    assert approve_job_problems(moved) == ["approve is not the first stage"]


def keyword_named_jobs(doc: dict) -> list[str]:
    """Top-level keys that are written as jobs but are names GitLab reads as keywords."""
    return sorted(
        str(name) for name, value in doc.items()
        if (not isinstance(name, str) or name in _NOT_A_JOB_NAME)
        and isinstance(value, dict) and set(value) & _JOB_KEYS
    )


def test_no_gitlab_job_is_named_after_a_keyword() -> None:
    assert keyword_named_jobs(_yaml(_GITLAB)) == []


@pytest.mark.parametrize("name", sorted(_NOT_A_JOB_NAME))
def test_the_keyword_name_check_fails_on_each_defect(name: str) -> None:
    good = {"default": {"tags": ["netcanon-release"]}, "variables": {"A": "1"},
            "stages": ["build"], "gate": {"needs": [], "script": ["true"]}}
    assert keyword_named_jobs(good) == []
    job = {"extends": [".docker"], "needs": ["gate"], "script": ["true"]}
    assert keyword_named_jobs({**good, name: job}) == [name]
    # YAML reads `true:` / `false:` / `nil`-like keys as values, not names.
    assert keyword_named_jobs({**good, True: {"script": ["true"]}}) == ["True"]


# ── The GitLab pipeline: it asks GitHub nothing ──────────────────────────────

#: Strings that would mean the GitLab leg depends on GitHub's state or
#: artifacts: its API, its CLI, this project's GitHub repository or GHCR
#: namespace, or the GitHub OIDC issuer.  A fetch from any GitHub host -- a
#: third-party release binary, a ghcr.io image -- is checked apart, below
#: (`github_fetches`).
_GITHUB_COUPLING = (
    "gh api", "gh release", "gh run", "api.github.com", "github.com/netcanon",
    "ghcr.io/netcanon", "token.actions.githubusercontent.com", "GITHUB_TOKEN",
)


def github_coupling(text: str) -> list[str]:
    return [s for s in _GITHUB_COUPLING if s in text]


def test_the_gitlab_leg_asks_github_nothing() -> None:
    assert github_coupling(_GITLAB.read_text(encoding="utf-8")) == []


def test_the_coupling_check_fails_on_each_defect() -> None:
    assert github_coupling("curl https://github.com/sigstore/cosign/releases") == []
    for s in _GITHUB_COUPLING:
        assert github_coupling(f"x {s} y") == [s]


# ── The GitLab pipeline: needs nothing from GitHub ───────────────────────────

#: What the leg still fetches from a GitHub host, and why.  Compared for
#: EQUALITY: a new fetch fails until it is listed, and closing this one fails
#: until it is taken out.
KNOWN_GITHUB_FETCHES = {
    "ghcr.io/tecnativa/docker-socket-proxy": (
        "the demo bundle copies the linux/amd64 image of the socket proxy "
        "it pins into this project's registry, digest for "
        "digest, before the bundle is signed; the copy reads ghcr.io, and "
        "the demo host pulls the copy"
    ),
}

_GITHUB_URL = re.compile(
    r"https?://((?:[\w-]+\.)*(?:github\.com|githubusercontent\.com))((?:/[\w.-]+){0,2})"
)
_GHCR = re.compile(r"\bghcr\.io/([\w.-]+/[\w.-]+)")


def _strings(node) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in (*_strings(k), *_strings(v))]
    if isinstance(node, list):
        return [s for v in node for s in _strings(v)]
    return []


def github_fetches(doc: dict) -> set[str]:
    """Every GitHub-hosted place the pipeline names.  YAML comments are not
    read; a comment inside a script is, and is a place to say it in words."""
    found = set()
    for s in _strings(doc):
        found |= {m.group(1) + m.group(2) for m in _GITHUB_URL.finditer(s)}
        found |= {"ghcr.io/" + m.group(1) for m in _GHCR.finditer(s)}
    return found


def test_the_gitlab_leg_fetches_nothing_from_github_but_what_is_listed() -> None:
    assert github_fetches(_yaml(_GITLAB)) == set(KNOWN_GITHUB_FETCHES)


def test_the_github_fetch_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    for line, expected in (
        ("curl -o x https://github.com/sigstore/cosign/releases/download/v1/x",
         "github.com/sigstore/cosign"),
        ("curl -o x https://objects.githubusercontent.com/a/b", "objects.githubusercontent.com/a/b"),
        ("docker pull ghcr.io/acme/tool:1", "ghcr.io/acme/tool"),
    ):
        fetching = {**doc, "x": {"needs": ["gate"], "script": [line]}}
        assert github_fetches(fetching) - github_fetches(doc) == {expected}


# ── The GitLab pipeline: fails closed ────────────────────────────────────────


def signing_pin_problems(doc: dict) -> list[str]:
    problems = []
    anchor = " ".join(_items(doc[".install-signing-tools"]))
    loop = re.search(r"for pin in ([A-Z0-9_ ]+); do", anchor)
    pins = {k for k in doc["variables"] if k.startswith(("COSIGN_", "SYFT_"))}
    if not loop or set(loop.group(1).split()) != pins:
        problems.append(f"the empty-pin check does not cover exactly {sorted(pins)}")
    downloads = len(re.findall(r"\bcurl\s+-", anchor))
    if downloads != anchor.count("sha256sum -c"):
        problems.append("a download is not checked against a checksum")
    if "/packages/generic" not in anchor or anchor.count('"${tools}/') != downloads:
        problems.append("a signing tool is not read from the project's package registry")
    for name, job in _jobs(doc).items():
        script = " ".join(_items(job.get("script")))
        if re.search(r"\b(cosign|syft) ", script):
            before = " ".join(_items(job.get("before_script")))
            if "cosign-linux-amd64" not in before:
                problems.append(f"{name} signs without installing the pinned tools first")
    return problems


def test_the_signing_tools_are_pinned_or_nothing_signs() -> None:
    assert signing_pin_problems(_yaml(_GITLAB)) == []


def test_the_pin_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    widened = {**doc, "variables": {**doc["variables"], "COSIGN_EXTRA": ""}}
    assert any("does not cover" in p for p in signing_pin_problems(widened))
    unchecked = {**doc, ".install-signing-tools": [
        *_items(doc[".install-signing-tools"]), "curl -o x https://example.invalid/x"]}
    assert any("checksum" in p for p in signing_pin_problems(unchecked))
    bare = {**doc, "x": {"needs": ["gate"], "script": ["cosign sign y"]}}
    assert any("x signs" in p for p in signing_pin_problems(bare))
    elsewhere = {**doc, ".install-signing-tools": [
        *_items(doc[".install-signing-tools"]),
        "curl -o y https://example.invalid/y", "sha256sum -c y.sha256"]}
    assert any("package registry" in p for p in signing_pin_problems(elsewhere))


_DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


def _blocks(doc: dict) -> dict:
    """Jobs and templates alike: a template's image is a job's image."""
    return {
        name: block for name, block in doc.items()
        if isinstance(block, dict) and name not in _RESERVED
    }


def image_pin_problems(doc: dict) -> list[str]:
    """Every image a job runs in, or beside, is pinned by digest -- except
    the ones this pipeline builds itself."""
    variables = doc["variables"]
    problems = []
    refs = []
    for name, block in _blocks(doc).items():
        image = block.get("image")
        if isinstance(image, dict):
            image = image.get("name")
        if image:
            refs.append((name, image))
        for service in block.get("services") or []:
            refs.append((name, service.get("name") if isinstance(service, dict) else service))
    for where, ref in refs:
        m = re.fullmatch(r"\$\{?([A-Z0-9_]+)\}?", str(ref))
        value = str(variables.get(m.group(1), "")) if m else str(ref)
        if value.startswith("$CI_REGISTRY_IMAGE"):
            continue
        if not _DIGEST.search(value):
            problems.append(f"{where}: {ref} is not pinned by digest")
    if variables.get("TRIVY_IMAGE") and not _DIGEST.search(variables["TRIVY_IMAGE"]):
        problems.append("TRIVY_IMAGE is not pinned by digest")
    return problems


def test_every_image_is_pinned_by_digest() -> None:
    assert image_pin_problems(_yaml(_GITLAB)) == []


def test_the_image_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    tagged = {**doc, "variables": {**doc["variables"], "DOCKER_IMAGE": "docker:29.9.3"}}
    assert any("DOCKER_IMAGE" in p for p in image_pin_problems(tagged))
    literal = {**doc, "x": {"needs": ["gate"], "image": "alpine:3", "script": ["true"]}}
    assert any(p.startswith("x:") for p in image_pin_problems(literal))
    service = {**doc, "x": {"needs": ["gate"], "image": "$PYTHON_IMAGE",
                            "services": [{"name": "redis:7"}], "script": ["true"]}}
    assert any("redis:7" in p for p in image_pin_problems(service))
    trivy = {**doc, "variables": {**doc["variables"], "TRIVY_IMAGE": "aquasec/trivy:0.1"}}
    assert any("TRIVY_IMAGE" in p for p in image_pin_problems(trivy))


# ── A builder is made on a context ───────────────────────────────────────────

# `docker buildx create` options that take a value: the word after one is
# not the endpoint.
_BUILDX_VALUE_OPTIONS = {
    "--name", "--driver", "--driver-opt", "--platform", "--buildkitd-flags",
    "--buildkitd-config", "--config", "--node",
}


def _script_lines(block: dict) -> list[str]:
    lines = []
    for item in _items(block.get("before_script")) + _items(block.get("script")):
        lines.extend(line.strip() for line in item.splitlines())
    return lines


def _buildx_endpoint(line: str) -> str | None:
    words = line.split()[3:]
    i = 0
    while i < len(words):
        if words[i] in _BUILDX_VALUE_OPTIONS:
            i += 2
        elif words[i].startswith("-"):
            i += 1
        else:
            return words[i]
    return None


def builder_problems(doc: dict) -> list[str]:
    """Each ``docker buildx create`` names, as its endpoint, a context the
    same job made before it.  Under ``.docker`` the CLI reaches the dind
    service over TLS from the environment, and buildx makes no builder from
    that: "could not create a builder instance with TLS data loaded from
    environment" -- the v0.8.0-rc1 image job, which published no image."""
    problems = []
    for name, block in _blocks(doc).items():
        made: set[str] = set()
        for line in _script_lines(block):
            context = re.match(r"docker context create\s+([\w.-]+)", line)
            if context:
                made.add(context.group(1))
            elif re.match(r"docker buildx create\b", line):
                endpoint = _buildx_endpoint(line)
                if endpoint is None:
                    problems.append(f"{name}: buildx create names no context")
                elif endpoint not in made:
                    problems.append(f"{name}: context {endpoint} is not made before it")
    return problems


def test_every_builder_is_made_on_a_context() -> None:
    doc = _yaml(_GITLAB)
    assert builder_problems(doc) == []
    assert sum(
        line.startswith("docker buildx create")
        for block in _blocks(doc).values() for line in _script_lines(block)
    ) == 2, "a buildx create the check did not see"


def test_the_builder_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    bare = {**doc, "x": {"needs": ["gate"], "script": [
        "docker buildx create --use --driver docker-container --name release"]}}
    assert "x: buildx create names no context" in builder_problems(bare)
    unmade = {**doc, "x": {"needs": ["gate"], "script": [
        "docker buildx create --use --name release release-tls"]}}
    assert "x: context release-tls is not made before it" in builder_problems(unmade)
    late = {**doc, "x": {"needs": ["gate"], "script": [
        "docker buildx create --use --name release release-tls",
        "docker context create release-tls"]}}
    assert "x: context release-tls is not made before it" in builder_problems(late)
    block = {**doc, "x": {"needs": ["gate"], "script": [
        "docker context create c\ndocker buildx create --name b --use c"]}}
    assert not any(p.startswith("x:") for p in builder_problems(block))


# ── No entry leaves the next one in another directory ────────────────────────

# GitLab runs a job's before_script and script, every entry of both, in ONE
# shell, so the directory one entry goes into is where the next one starts.
# The demo bundle's self-check went into bundle/ to verify the signature, and
# the upload after it looked for bundle/bundle/demo.env: demo-v0.1.11
# published its images and no bundle.  So a change of directory that is not
# in a job's last entry begins a subshell opened on its line,
# ``( cd <dir> && ... )``, which the shell leaves again.  Stricter than it has
# to be, perhaps; it is the shape this file writes.

_DIRECTORY_CHANGE = re.compile(r"(?<![\w./$-])(?:cd|pushd|popd)(?![\w./-])")
#: What may stand before a command on its line.
_COMMAND_POSITION = re.compile(r"(?:^|[;&|{]|\b(?:then|do|else))$")


def _effective(doc: dict, block: dict, key: str, seen: frozenset = frozenset()):
    """A job's own key, or the one it extends (the last template named wins)."""
    if key in block:
        return block[key]
    parents = block.get("extends") or []
    for parent in reversed([parents] if isinstance(parents, str) else parents):
        if parent in seen or not isinstance(doc.get(parent), dict):
            continue
        value = _effective(doc, doc[parent], key, seen | {parent})
        if value is not None:
            return value
    return None


def directory_leaks(doc: dict) -> list[str]:
    """Each line, in a job's entries but its last, that changes the shell's
    directory outside a subshell begun on that line."""
    default = doc.get("default") if isinstance(doc.get("default"), dict) else {}
    problems = []
    for name, job in _jobs(doc).items():
        before = _effective(doc, job, "before_script")
        if before is None:
            before = default.get("before_script")
        entries = _items(before) + _items(_effective(doc, job, "script"))
        for k, entry in enumerate(entries[:-1], start=1):
            for line in entry.splitlines():
                text = line.strip()
                if text.startswith("#"):
                    continue
                for m in _DIRECTORY_CHANGE.finditer(text):
                    ahead = text[: m.start()].rstrip()
                    if _COMMAND_POSITION.search(ahead) and not ahead.endswith("("):
                        problems.append(f"{name}: entry {k} of {len(entries)}: {text}")
                        break
    return problems


def test_no_entry_leaves_the_next_in_another_directory() -> None:
    assert directory_leaks(_yaml(_GITLAB)) == []


_LEAVES_A_DIRECTORY = (
    "cd bundle",
    "  cd bundle",
    "cd",
    "pushd bundle",
    "popd",
    "true && cd bundle",
    "true; cd bundle",
    "true || cd bundle",
    "if true; then cd bundle; fi",
    "for d in a; do cd $d; done",
    "{ cd bundle; }",
)
_STAYS_PUT = (
    "( cd bundle && sha256sum -c SHA256SUMS )",
    "(cd bundle && true)",
    'here="$(cd bundle && pwd)"',
    "# cd bundle",
    'echo "now cd bundle"',
    "abcd bundle",
    "make cd-check",
    "ls ./cd",
    "echo $cd",
)


@pytest.mark.parametrize("line", _LEAVES_A_DIRECTORY)
def test_the_directory_check_fails_on_each_defect(line: str) -> None:
    job = {"needs": ["gate"], "script": ["set -eu\n" + line, "true"]}
    assert directory_leaks({"x": job}) == [f"x: entry 1 of 2: {line.strip()}"]
    # The same line in the before_script, in a template the job extends, and
    # in the default before_script.
    assert directory_leaks({"x": {"needs": ["gate"], "before_script": [line],
                                  "script": ["true"]}})
    assert directory_leaks({".t": {"script": [line, "true"]},
                            "x": {"extends": [".t"], "needs": ["gate"]}})
    assert directory_leaks({"default": {"before_script": [line]},
                            "x": {"needs": ["gate"], "script": ["true"]}})


@pytest.mark.parametrize("line", _STAYS_PUT)
def test_the_directory_check_passes_each_shape_it_allows(line: str) -> None:
    assert directory_leaks({"x": {"needs": ["gate"], "script": [line, "true"]}}) == []


def test_the_directory_check_lets_the_last_entry_move() -> None:
    assert directory_leaks({"x": {"needs": ["gate"], "script": ["true", "cd roundtrip"]}}) == []
    # A job's own script replaces the one it extends.
    assert directory_leaks({".t": {"script": ["cd a", "true"]},
                            "x": {"extends": ".t", "needs": ["gate"], "script": ["true"]}}) == []


def _curl_lines(doc: dict) -> dict[str, list[str]]:
    """Each curl command of each job, its continued lines joined."""
    out = {}
    sources = {**_blocks(doc), ".install-signing-tools": {"script": doc[".install-signing-tools"]}}
    for name, block in sources.items():
        text = "\n".join(_items(block.get("before_script")) + _items(block.get("script")))
        joined = re.sub(r"\\\n[ \t]*", " ", text)
        out[name] = [line.strip() for line in joined.splitlines() if re.search(r"\bcurl\s", line)]
    return out


def package_download_problems(doc: dict) -> tuple[list[str], int]:
    """A download from the package registry follows a redirect (object
    storage) and sends the job token as HTTP Basic, which curl does not hand
    on to the host it is redirected to; a JOB-TOKEN header it would."""
    problems, downloads = [], set()
    curls = _curl_lines(doc)
    anchor = set(curls[".install-signing-tools"])
    for name, lines in curls.items():
        for line in lines:
            follows = re.search(r"--location\b|\s-L\b", line)
            if follows and "JOB-TOKEN" in line:
                problems.append(f"{name}: a redirect is followed with the job token in a header")
            if "--upload-file" in line or not re.search(r'"\$\{(pkg|tools)\}/', line):
                continue
            # The anchor's lines are in every job that uses it: count each once.
            downloads.add(("anchor", line) if line in anchor else (name, line))
            if not follows:
                problems.append(f"{name}: a package download does not follow a redirect")
            if '--user "gitlab-ci-token:${CI_JOB_TOKEN}"' not in line:
                problems.append(f"{name}: a package download does not send the job token as HTTP Basic")
    return problems, len(downloads)


def test_package_downloads_follow_redirects_without_handing_on_the_token() -> None:
    problems, downloads = package_download_problems(_yaml(_GITLAB))
    assert problems == []
    # cosign, syft, the product's read-back and the demo bundle's.
    assert downloads == 4


def test_the_download_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    for line, expected in (
        ('curl --location --header "JOB-TOKEN: ${CI_JOB_TOKEN}" -o y "${pkg}/y"', "in a header"),
        ('curl --user "gitlab-ci-token:${CI_JOB_TOKEN}" -o y "${pkg}/y"', "does not follow"),
        ('curl --location -o y "${tools}/y"', "as HTTP Basic"),
    ):
        broken = {**doc, "x": {"needs": ["gate"], "script": [line]}}
        problems, _ = package_download_problems(broken)
        assert any(p.startswith("x:") and expected in p for p in problems), (line, problems)


def windows_python_problems(doc: dict) -> list[str]:
    job = doc[".build-msi"]
    variables = job.get("variables") or {}
    script = "\n".join(_items(job.get("script")))
    version = str(variables.get("PYTHON_NUGET_VERSION", ""))
    problems = []
    if re.search(r"\bchoco\b", script):
        problems.append("Python comes from Chocolatey, whose version floats")
    if not re.fullmatch(r"3\.\d+\.\d+", version):
        problems.append("PYTHON_NUGET_VERSION is not one exact version")
    if not re.fullmatch(r"[0-9a-f]{128}", str(variables.get("PYTHON_NUGET_SHA512", ""))):
        problems.append("PYTHON_NUGET_SHA512 is not a SHA-512")
    check = script.find("$env:PYTHON_NUGET_SHA512")
    if "Get-FileHash -Algorithm SHA512" not in script or check < 0:
        problems.append("the download is not checked against the pin")
    elif not 0 <= check < script.find("Expand-Archive"):
        problems.append("the download is unpacked before it is checked")
    return problems


def test_the_windows_python_is_pinned_and_checked() -> None:
    assert windows_python_problems(_yaml(_GITLAB)) == []


def test_the_windows_python_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    job = doc[".build-msi"]

    def with_job(**changes) -> dict:
        return {**doc, ".build-msi": {**job, **changes}}

    def with_variable(name: str, value: str) -> dict:
        return with_job(variables={**job["variables"], name: value})

    script = _items(job["script"])
    choco = with_job(script=["choco install python313 -y", *script])
    assert any("Chocolatey" in p for p in windows_python_problems(choco))
    assert any("exact" in p for p in windows_python_problems(with_variable("PYTHON_NUGET_VERSION", "3.13")))
    assert any("SHA-512" in p for p in windows_python_problems(with_variable("PYTHON_NUGET_SHA512", "ab")))
    unchecked = with_job(script=[s for s in script if "Get-FileHash" not in s])
    assert any("not checked" in p for p in windows_python_problems(unchecked))
    unpacked = with_job(script=['Expand-Archive -Path "$py.zip" -DestinationPath $py', *script])
    assert any("before it is checked" in p for p in windows_python_problems(unpacked))


# ── The GitLab pipeline: its own runner, and the MSI parked ──────────────────

_RELEASE_RUNNER = "netcanon-release"


def _own_tags(doc: dict, name: str, seen: frozenset = frozenset()) -> list[str] | None:
    """A job's tags: its own, else those of the last template it extends that has any."""
    job = doc.get(name)
    if not isinstance(job, dict) or name in seen:
        return None
    if "tags" in job:
        return [str(t) for t in job["tags"] or []]
    parents = job.get("extends") or []
    for parent in reversed([parents] if isinstance(parents, str) else parents):
        tags = _own_tags(doc, parent, seen | {name})
        if tags is not None:
            return tags
    return None


def jobs_off_the_release_runner(doc: dict) -> list[str]:
    """Every job runs on the dedicated release runner, and none on a GitLab-hosted one.

    A hosted runner's tag begins ``saas-``.  Parked jobs and templates are read
    for it too: one there would spend the group's compute minutes the day the
    job is brought back.
    """
    default = [str(t) for t in ((doc.get("default") or {}).get("tags") or [])]
    problems = []
    for name, job in doc.items():
        if not isinstance(job, dict) or name in _RESERVED:
            continue
        tags = _own_tags(doc, name)
        if tags is None:
            tags = default
        if any(t.startswith("saas-") for t in tags):
            problems.append(f"{name}: a GitLab-hosted runner ({', '.join(tags)})")
        elif not name.startswith(".") and _RELEASE_RUNNER not in tags:
            problems.append(f"{name}: not on the {_RELEASE_RUNNER} runner")
    return problems


def test_every_gitlab_job_runs_on_the_release_runner() -> None:
    assert jobs_off_the_release_runner(_yaml(_GITLAB)) == []


def test_the_runner_check_fails_on_each_defect() -> None:
    good = {"default": {"tags": ["netcanon-release"]}, ".t": {"image": "x"},
            "a": {"script": "x"}, "b": {"extends": ".t", "script": "x"}}
    assert jobs_off_the_release_runner(good) == []
    assert jobs_off_the_release_runner({**good, "default": {}}) == [
        "a: not on the netcanon-release runner", "b: not on the netcanon-release runner"]
    hosted = {**good, "a": {"script": "x", "tags": ["saas-linux-small-amd64"]}}
    assert jobs_off_the_release_runner(hosted) == [
        "a: a GitLab-hosted runner (saas-linux-small-amd64)"]
    inherited = {**good, ".t": {"tags": ["saas-linux-small-amd64"]}}
    assert jobs_off_the_release_runner(inherited) == [
        ".t: a GitLab-hosted runner (saas-linux-small-amd64)",
        "b: a GitLab-hosted runner (saas-linux-small-amd64)"]
    parked = {**good, ".m": {"tags": ["saas-windows-medium-amd64"]}}
    assert jobs_off_the_release_runner(parked) == [
        ".m: a GitLab-hosted runner (saas-windows-medium-amd64)"]
    other = {**good, "a": {"script": "x", "tags": ["some-other-runner"]}}
    assert jobs_off_the_release_runner(other) == ["a: not on the netcanon-release runner"]


def msi_problems(doc: dict) -> list[str]:
    """The MSI is parked: no job that runs builds it, waits for its build or ships it."""
    problems = []
    if ".build-msi" not in doc:
        problems.append(".build-msi is gone (its pins and checks wait there)")
    for name, job in _jobs(doc).items():
        listed = [n if isinstance(n, str) else n.get("job") for n in job.get("needs") or []]
        if "build-msi" in listed or ".build-msi" in listed:
            problems.append(f"{name} needs the MSI build")
        parents = job.get("extends") or []
        text = json.dumps(job)
        if "bdist_msi" in text or ".build-msi" in ([parents] if isinstance(parents, str) else parents):
            problems.append(f"{name} builds an MSI")
        if "MSI_FILE" in text:
            problems.append(f"{name} ships an MSI")
    return problems


def test_the_msi_is_parked() -> None:
    assert msi_problems(_yaml(_GITLAB)) == []


def test_the_parked_msi_check_fails_on_each_defect() -> None:
    good = {".build-msi": {"script": ["python setup_desktop.py bdist_msi"]},
            "pypi": {"needs": [{"job": "build-dist", "artifacts": True}], "script": ["x"]}}
    assert msi_problems(good) == []
    assert msi_problems({"pypi": good["pypi"]}) == [
        ".build-msi is gone (its pins and checks wait there)"]
    back = {**good, "build-msi": {"script": ["python setup_desktop.py bdist_msi"]}}
    assert msi_problems(back) == ["build-msi builds an MSI"]
    waits = {**good, "pypi": {"needs": ["build-msi"], "script": ["x"]}}
    assert msi_problems(waits) == ["pypi needs the MSI build"]
    ships = {**good, "assets": {"script": ['files="${WHEEL_FILE} ${MSI_FILE}"']}}
    assert msi_problems(ships) == ["assets ships an MSI"]
    extends = {**good, "m": {"extends": ".build-msi"}}
    assert msi_problems(extends) == ["m builds an MSI"]


def test_the_gate_runs_every_layer_of_the_pii_guard_or_stops() -> None:
    gate = " ".join(_items(_yaml(_GITLAB)["gate"]["script"]))
    assert 'if [ -z "${PII_GUARD_TOKENS_B64:-}" ]; then' in gate
    for mode in ("--self-test", "--tree", "--range"):
        assert f".github/scripts/pii_guard.py {mode}" in gate, mode
    # The same tracked-directory check as the development guard.
    assert "git ls-files -- docs/codebase-review 'docs/reviews/2026-06-19-run3-verification'" \
        in gate
    assert "git ls-files -- docs/codebase-review 'docs/reviews/2026-06-19-run3-verification'" \
        in _text(".github/workflows/pii-guard.yml")


# ── The pipeline's Python is the Dockerfile's ────────────────────────────────


def dockerfile_base(text: str) -> set[str]:
    return set(re.findall(r"^FROM\s+(\S+)", text, re.MULTILINE))


def test_the_gitlab_python_image_is_the_dockerfiles_base() -> None:
    bases = dockerfile_base(_text("Dockerfile"))
    assert bases == {_yaml(_GITLAB)["variables"]["PYTHON_IMAGE"]}
    assert dockerfile_base("FROM a@sha256:1 AS b\nFROM c\n") == {"a@sha256:1", "c"}


# ── The base image's line stays in the shape the gate reads ──────────────────

# The release gate reads the PYTHON_IMAGE line when a base-image update
# reaches it, and the lines above it up to the top-level key, to find the
# block the line is in.  What it cannot read there it refuses, and the update
# then waits: a comment that holds a character outside printable ASCII (an
# em dash, say) is enough.  So the line, and every line from ``variables:``
# down to it, stay in one shape, and an edit that breaks it fails here.

_PYTHON_IMAGE_LINE = re.compile(
    r"( +)PYTHON_IMAGE: ([\"'])[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9_][A-Za-z0-9._-]*"
    r"@sha256:[0-9a-f]{64}\2 *"
)
#: A key beside it whose value is all on its own line: quoted, or one word.
#: Stricter than it has to be, perhaps; it is the shape this file writes.
_ONE_LINE_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*: (?:\"[^\"]*\"|'[^']*'|[A-Za-z0-9._/:@$-]+) *")


def _lines(text: str) -> list[str]:
    """Each line without its line break, the CR before the LF included (a
    Windows checkout has one), and nothing else taken off."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def python_image_line_problems(text: str) -> list[str]:
    """``PYTHON_IMAGE`` is defined on one line, indented, as one quoted
    ``<image>:<tag>@sha256:<64 hex>``, under the top-level ``variables:``;
    and each line from there down to it is printable ASCII and is blank, an
    indented comment, or a key beside it whose value is all on its line."""
    lines = _lines(text)
    found = [i for i, line in enumerate(lines) if re.match(r" *PYTHON_IMAGE *:", line)]
    if len(found) != 1:
        return [f"PYTHON_IMAGE is defined on {len(found)} lines, not one"]
    [at] = found
    m = _PYTHON_IMAGE_LINE.fullmatch(lines[at])
    if not m:
        return [f'line {at + 1}: not an indented PYTHON_IMAGE: "<image>:<tag>@sha256:<64 hex>"']
    indent = m.group(1)
    for i in range(at - 1, -1, -1):
        line = lines[i]
        if any(not " " <= c <= "~" for c in line):
            return [f"line {i + 1}: a character outside printable ASCII"]
        if line.rstrip(" ") == "variables:":
            return []
        body = line.lstrip(" ")
        if not body or (body.startswith("#") and body != line):
            continue
        if line == indent + body and _ONE_LINE_KEY.fullmatch(body):
            continue
        return [f"line {i + 1}: not blank, an indented comment or a key whose value is on its line"]
    return ["PYTHON_IMAGE is not under the top-level variables:"]


def test_the_python_image_line_is_in_the_shape_the_gate_reads() -> None:
    assert python_image_line_problems(_GITLAB.read_bytes().decode("utf-8")) == []


def _with(above: list[str], change) -> str:
    """The pipeline file with ``above`` put above the PYTHON_IMAGE line and
    the line itself replaced by what ``change`` makes of it."""
    lines = _lines(_GITLAB.read_bytes().decode("utf-8"))
    [at] = [i for i, line in enumerate(lines) if line.startswith("  PYTHON_IMAGE: ")]
    lines[at : at + 1] = above + (change(lines[at]) if change else [lines[at]])
    return "\n".join(lines)


def _key(line: str) -> str:
    return line.partition(": ")[0]


def _value(line: str) -> str:
    return line.partition(": ")[2]


#: id: (lines put above it, what becomes of the line, what the check says)
_BREAKS_THE_SHAPE = {
    "an em dash in a comment": (["  # the base \u2014 and its digest"], None, "printable ASCII"),
    "a tab": (["\t# the base and its digest"], None, "printable ASCII"),
    "a CR inside a line": (["  # the base\rand its digest"], None, "printable ASCII"),
    "a comment at column 0": (["# the base and its digest"], None, "not blank"),
    "under another top-level key": (["default:"], None, "not blank"),
    "a value on two lines above it": (["  NOTE: >-", "    on two lines"], None, "not blank"),
    "a key at another indent above it": (['    NOTE: "a value"'], None, "not blank"),
    "the value on the next line": ([], lambda s: [_key(s) + ":", "    " + _value(s)], "not an indented"),
    "a folded value": ([], lambda s: [_key(s) + ": >-", "    " + _value(s).strip("\"'")], "not an indented"),
    "unquoted": ([], lambda s: [_key(s) + ": " + _value(s).strip("\"'")], "not an indented"),
    "a quote not closed": ([], lambda s: [s.rstrip(" ")[:-1]], "not an indented"),
    "quotes that differ": ([], lambda s: [s.rstrip(" ")[:-1] + "'"], "not an indented"),
    "at column 0": ([], lambda s: [s.lstrip(" ")], "not an indented"),
    "no tag": ([], lambda s: [s.partition("@")[0].rpartition(":")[0] + "@" + s.partition("@")[2]], "not an indented"),
    "63 hex digits": ([], lambda s: [re.sub(r"[0-9a-f](?=[\"'] *$)", "", s)], "not an indented"),
    "defined twice": ([], lambda s: [s, s], "defined on 2 lines"),
}
#: id: (lines put above it, what becomes of the line)
_KEEPS_THE_SHAPE = {
    "single quotes": ([], lambda s: [s.replace('"', "'")]),
    "a blank line and a quoted key above it": (["", '  OTHER: "a value"'], None),
    "a new tag and digest": (
        [],
        lambda s: [re.sub(r":[^:@]+@sha256:[0-9a-f]{64}", ":3.15.0-slim-bookworm@sha256:" + "a" * 64, s)],
    ),
}


@pytest.mark.parametrize(("above", "change", "said"), list(_BREAKS_THE_SHAPE.values()), ids=list(_BREAKS_THE_SHAPE))
def test_the_python_image_line_check_fails_on_each_defect(above, change, said) -> None:
    problems = python_image_line_problems(_with(above, change))
    assert problems and said in problems[0], problems


@pytest.mark.parametrize(("above", "change"), list(_KEEPS_THE_SHAPE.values()), ids=list(_KEEPS_THE_SHAPE))
def test_the_python_image_line_check_passes_each_shape_it_allows(above, change) -> None:
    text = _with(above, change)
    assert text != _GITLAB.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert python_image_line_problems(text) == []


def _pages_check_gitlab() -> str:
    [run] = [s for s in _items(_yaml(_GITLAB)["site-check"]["script"]) if "f=site/index.html" in s]
    return run


def test_the_landing_page_check_refuses_the_placeholder() -> None:
    assert f"grep -qF '{PLACEHOLDER}' \"$f\"" in _pages_check_gitlab()


def pages_deployers(doc: dict) -> list[str]:
    """Jobs that would deploy GitLab Pages for this project: one named
    ``pages``, or one that says ``pages:`` itself.  netcanon.net is served
    from the netcanon/site project; a deploy here makes a second copy of
    the page at another address, which nothing names."""
    return sorted(
        name for name, job in _jobs(doc).items() if name == "pages" or "pages" in job
    )


def test_no_gitlab_job_deploys_pages_for_this_project() -> None:
    assert pages_deployers(_yaml(_GITLAB)) == []


def test_the_pages_check_fails_on_each_defect() -> None:
    good = {"site-check": {"needs": ["gate"], "script": ["true"]}}
    assert pages_deployers(good) == []
    assert pages_deployers({**good, "pages": {"script": ["true"]}}) == ["pages"]
    assert pages_deployers({**good, "site": {"script": ["true"], "pages": True}}) == ["site"]


def early_exits(doc: dict) -> list[str]:
    """Lines that end a job's shell before the lines after them run.

    GitLab writes a job's ``before_script`` and ``script`` items into ONE
    shell, so an ``exit`` in column 0 of an item ends the job there, with
    whatever code it gives -- ``exit 0`` included -- and nothing after it
    runs.  A GitHub step is a shell of its own, which is why the landing
    page's check could end ``exit \"$fail\"`` there.  On this leg the copy
    into ``public/`` after it never ran, the job said it succeeded, and
    v0.8.0-rc3's pipeline failed on GitLab's own ``pages:deploy`` after
    every package and image was out.  An ``exit`` inside a block (indented)
    or after ``||`` is a decision, and is not read here; nor is a script a
    job takes from ``default:``.
    """
    found = []
    for name, job in _jobs(doc).items():
        lines = [
            line for item in _items(job.get("before_script")) + _items(job.get("script"))
            for line in item.splitlines() if line.strip()
        ]
        found += [f"{name}: {line.strip()}" for line in lines[:-1] if re.match(r"exit\b", line)]
    return sorted(found)


def test_no_gitlab_script_ends_before_its_last_line() -> None:
    assert early_exits(_yaml(_GITLAB)) == []


def test_the_early_exit_check_fails_on_each_defect() -> None:
    good = {"a": {"script": [
        'fail=0\nif [ "$fail" -ne 0 ]; then\n  exit 1\nfi',
        "cp -r site public",
        'test -f x || exit 1\nexit "$fail"',
    ]}}
    assert early_exits(good) == []
    # v0.8.0-rc3's: the check's last line ends the shell, the copy never runs.
    rc3 = {"pages": {"script": ['fail=0\nexit "$fail"', "rm -rf public && cp -r site public"]}}
    assert early_exits(rc3) == ['pages: exit "$fail"']
    assert early_exits({"a": {"script": ["exit 0", "true"]}}) == ["a: exit 0"]
    assert early_exits({"a": {"before_script": ["exit 0"], "script": ["true"]}}) == ["a: exit 0"]
    assert early_exits({"a": {"script": ["true\nexit 1\necho never"]}}) == ["a: exit 1"]


def _summed(text: str) -> list[str]:
    block = re.search(r"sha256sum \\\n((?:[ \t]+\S+ \\\n)+)[ \t]+> SHA256SUMS",
                      text.replace("\r\n", "\n"))
    assert block
    return [line.strip().rstrip("\\").strip() for line in block.group(1).splitlines()]


#: The two files of a bundle that SHA256SUMS cannot list: itself, and the
#: signature over it.
_SELF_COVERING = ["SHA256SUMS", "SHA256SUMS.cosign.bundle"]


def demo_bundle_files(doc: dict) -> tuple[list[str], list[str], list[str]]:
    """What ``demo-bundle`` uploads, what ``release-demo`` links, and what
    SHA256SUMS lists, each sorted."""
    script = "\n".join(_items(doc["demo-bundle"]["script"]))
    [loop] = re.findall(r"for f in ([^;]+); do", script)
    linked = [a["name"] for a in doc["release-demo"]["release"]["assets"]["links"]]
    return sorted(loop.split()), sorted(linked), sorted(_summed(script))


def test_the_demo_bundle_uploads_links_and_sums_the_same_files() -> None:
    """A file uploaded and not linked is published where nobody finds it; a
    file linked and not uploaded is a release whose link answers 404; and a
    file not in SHA256SUMS is published unverifiable, since the signature
    vouches for the manifest and the manifest for what it lists."""
    uploaded, linked, summed = demo_bundle_files(_yaml(_GITLAB))
    assert "demo.env" in uploaded
    assert uploaded == linked
    assert uploaded == sorted([*summed, *_SELF_COVERING])


def test_the_bundle_file_check_sees_each_defect() -> None:
    doc = _yaml(_GITLAB)
    release = doc["release-demo"]
    links = release["release"]["assets"]["links"]
    unlinked = {**doc, "release-demo": {
        **release, "release": {**release["release"], "assets": {"links": links[1:]}}}}
    uploaded, linked, _ = demo_bundle_files(unlinked)
    assert uploaded != linked
    # The block's own indentation is not in the parsed script.
    unsummed = _bundle_with(doc, "    index.html \\\n", "")
    uploaded, _, summed = demo_bundle_files(unsummed)
    assert "index.html" not in summed and "index.html" in uploaded


def _emitted_values(text: str) -> set[str]:
    return set(re.findall(r'^\s*"([A-Z0-9_]+)": ', text, re.MULTILINE))


def test_the_bundle_fills_every_value_the_whitepaper_leaves_for_the_build() -> None:
    placeholders = set(re.findall(r"<([A-Z0-9_]{4,})>", _text("docs/DEMO_WHITEPAPER.md")))
    for_the_build = placeholders - {"DEPLOY_DATE"}
    assert "NETCANON_IMAGE_REF" in for_the_build
    gitlab = _emitted_values("\n".join(_items(_yaml(_GITLAB)["demo-bundle"]["script"])))
    assert for_the_build <= gitlab, sorted(for_the_build - gitlab)



# ── The demo host pulls only from this project's registry ────────────────────

#: The images this pipeline builds; every other image the bundle pins is a
#: copy, and has to be made here.
_BUILT_HERE = {"CI_REGISTRY_IMAGE", "DEMO_WARDEN_IMAGE", "DEMO_SHIM_IMAGE"}
_PIN = re.compile(r"^\s*([A-Z0-9_]+_IMAGE)=(\S+)$", re.MULTILINE)
_COPY_CALL = re.compile(r'^\s*copy_by_digest "\$[A-Z0-9_]+" "\$([a-z_]+)" "\$([A-Z0-9_]+)"$',
                        re.MULTILINE)
_ONE_PLATFORM = 'select(.platform.os == "linux" and .platform.architecture == "amd64")'
_REF_VALUE = re.compile(r'^\s*"[A-Z0-9_]+_IMAGE_REF": "\$\{([A-Z0-9_]+)\}",?$', re.MULTILINE)


def bundle_image_problems(doc: dict) -> list[str]:
    """Each image ``demo.env`` pins is in this project's registry at a
    digest; each one the pipeline does not build is copied there by a step
    that reads the copy back and holds it to the upstream digest; and the
    whitepaper names the same references ``demo.env`` pins.  A copy is of
    one upstream image, linux/amd64, at that image's own digest: a copy of
    the whole caddy:2 index would move two Windows images of over 2 GB."""
    job = doc["demo-bundle"]
    variables = {**doc["variables"], **(job.get("variables") or {})}
    script = "\n".join(_items(job["script"]))
    calls = _COPY_CALL.findall(script)
    copied = {dst for _, dst in calls}
    problems = []
    for digest, _ in calls:
        if not re.search(rf'^\s*{digest}="\$\(amd64_of "', script, re.MULTILINE):
            problems.append(f"{digest} is not one platform's image")
    one = re.search(r"amd64_of\(\) \{\n(.*?)\n\s*\}", script, re.DOTALL)
    if calls and not (one and _ONE_PLATFORM in one.group(1) and "length == 1" in one.group(1)):
        problems.append("amd64_of does not take the one linux/amd64 image")
    for var in sorted(copied):
        if not str(variables.get(var, "")).startswith("$CI_REGISTRY_IMAGE/third-party/"):
            problems.append(f"{var} copies outside third-party/: {variables.get(var)}")
    pinned = set()
    pins = _PIN.findall(script)
    if not pins:
        problems.append("demo.env pins no image")
    for key, value in pins:
        m = re.fullmatch(r"\$\{([A-Z0-9_]+)\}@\$\{[A-Z0-9_]+\}", value)
        if not m:
            problems.append(f"{key} is not a reference at a digest: {value}")
            continue
        var = m.group(1)
        pinned.add(var)
        ref = "$CI_REGISTRY_IMAGE" if var == "CI_REGISTRY_IMAGE" else str(variables.get(var, ""))
        if not ref.startswith("$CI_REGISTRY_IMAGE"):
            problems.append(f"{key} is pulled from {ref or var}, not this project's registry")
        elif var not in _BUILT_HERE and var not in copied:
            problems.append(f"{key}: nothing copies {var}")
    body = re.search(r"copy_by_digest\(\) \{\n(.*?)\n\s*\}", script, re.DOTALL)
    if copied and not (body and "imagetools inspect" in body.group(1)
                       and '[ "$copied" = "$2" ]' in body.group(1) and "exit 1" in body.group(1)):
        problems.append("a copy is not read back and held to its digest")
    if copied and not (body and "--prefer-index=false" in body.group(1)):
        problems.append("a copy wraps its image in a new index")
    named = set(_REF_VALUE.findall(script)) - {"CI_REGISTRY_IMAGE"}
    for var in sorted(named - pinned):
        problems.append(f"the whitepaper names {var}, which demo.env does not pin")
    return problems


def test_the_demo_host_pulls_only_from_this_projects_registry() -> None:
    doc = _yaml(_GITLAB)
    assert bundle_image_problems(doc) == []
    script = "\n".join(_items(doc["demo-bundle"]["script"]))
    assert len(_COPY_CALL.findall(script)) == 2, "a copy the check did not see"


def _bundle_with(doc: dict, old: str, new: str, variables: dict | None = None) -> dict:
    job = dict(doc["demo-bundle"])
    items = _items(job["script"])
    assert sum(old in item for item in items) == 1, old
    job["script"] = [item.replace(old, new) for item in items]
    if variables:
        job["variables"] = {**job["variables"], **variables}
    return {**doc, "demo-bundle": job}


def test_the_registry_check_fails_on_each_defect() -> None:
    doc = _yaml(_GITLAB)
    upstream = _bundle_with(doc, "CADDY_IMAGE=${CADDY_COPY}@", "CADDY_IMAGE=${CADDY_COPY}@",
                            {"CADDY_COPY": "docker.io/library/caddy"})
    assert "CADDY_IMAGE is pulled from docker.io/library/caddy, not this project's registry" \
        in bundle_image_problems(upstream)
    literal = _bundle_with(doc, "CADDY_IMAGE=${CADDY_COPY}@",
                           "CADDY_IMAGE=docker.io/library/caddy@")
    assert any(p.startswith("CADDY_IMAGE is not a reference at a digest")
               for p in bundle_image_problems(literal))
    uncopied = _bundle_with(doc, 'copy_by_digest "$CADDY_TAG" "$caddy_digest" "$CADDY_COPY"', "true")
    assert "CADDY_IMAGE: nothing copies CADDY_COPY" in bundle_image_problems(uncopied)
    unchecked = _bundle_with(doc, '[ "$copied" = "$2" ]', "true")
    assert "a copy is not read back and held to its digest" in bundle_image_problems(unchecked)
    over_ours = _bundle_with(doc, "CADDY_IMAGE=${CADDY_COPY}@", "CADDY_IMAGE=${CADDY_COPY}@",
                             {"CADDY_COPY": "$CI_REGISTRY_IMAGE"})
    assert "CADDY_COPY copies outside third-party/: $CI_REGISTRY_IMAGE" \
        in bundle_image_problems(over_ours)
    whole = _bundle_with(doc, 'caddy_digest="$(amd64_of "$CADDY_TAG")"',
                         'caddy_digest="$(docker buildx imagetools inspect "$CADDY_TAG")"')
    assert "caddy_digest is not one platform's image" in bundle_image_problems(whole)
    any_platform = _bundle_with(doc, _ONE_PLATFORM, "select(.platform.os == \"linux\")")
    assert "amd64_of does not take the one linux/amd64 image" in bundle_image_problems(any_platform)
    wrapped = _bundle_with(doc, "create --prefer-index=false --tag", "create --tag")
    assert "a copy wraps its image in a new index" in bundle_image_problems(wrapped)
    elsewhere = _bundle_with(doc, '"CADDY_IMAGE_REF": "${CADDY_COPY}"',
                             '"CADDY_IMAGE_REF": "${CADDY_TAG}"')
    assert "the whitepaper names CADDY_TAG, which demo.env does not pin" \
        in bundle_image_problems(elsewhere)


# ── The documents print both identities ──────────────────────────────────────

_VERB = re.compile(r"cosign (verify-blob|verify-attestation|verify)\b")
_ISSUER = re.compile(r"--certificate-oidc-issuer[ =](https://[A-Za-z0-9./-]+)")
_IDENTITY = re.compile(r"--certificate-identity(-regexp)?[ =]['\"]?([^'\"\s]+)")
#: The GitLab identity as each document spells it: the project's path or the
#: Makefile's variable, then the pipeline file at a tag.
_GITLAB_IDENTITY = re.compile(
    r"https://gitlab\.com/(?:netcanon/netcanon"
    r"|\$\(GITLAB_REPO\))//\.gitlab-ci\.yml@refs/tags/\S+$"
)
_DOCUMENTS = ("SECURITY.md", "deploy/VERIFY.md", "deploy/Makefile", "site/index.html")


def verify_commands(text: str) -> list[tuple[str, str, str, bool]]:
    """(verb, issuer, identity, is_regexp) of each cosign verify command."""
    starts = list(_VERB.finditer(text))
    out = []
    for i, m in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(text)
        segment = text[m.end():min(end, m.end() + 700)]
        issuer = _ISSUER.search(segment)
        identity = _IDENTITY.search(segment)
        if not issuer or not identity or identity.start() > issuer.start():
            continue  # a mention in prose, not a command
        out.append((m.group(1), issuer.group(1), identity.group(2), bool(identity.group(1))))
    return out


def twin_problems(text: str) -> list[str]:
    problems = []
    commands = verify_commands(text)
    for verb in {c[0] for c in commands}:
        github = [c for c in commands if c[0] == verb and c[1] == _GITHUB_ISSUER]
        gitlab = [c for c in commands if c[0] == verb and c[1] == _GITLAB_ISSUER]
        if len(github) != len(gitlab):
            problems.append(f"cosign {verb}: {len(github)} GitHub, {len(gitlab)} GitLab")
    for _verb, issuer, identity, regexp in commands:
        if issuer not in (_GITHUB_ISSUER, _GITLAB_ISSUER):
            problems.append(f"an unknown issuer: {issuer}")
        if issuer == _GITLAB_ISSUER:
            if regexp:
                problems.append("a GitLab identity given as a regexp")
            if not _GITLAB_IDENTITY.match(identity):
                problems.append(f"a GitLab identity of another shape: {identity}")
    return problems


@pytest.mark.parametrize("rel", _DOCUMENTS)
def test_each_document_prints_the_gitlab_identity_beside_the_github_one(rel: str) -> None:
    text = _text(rel)
    assert any(c[1] == _GITLAB_ISSUER for c in verify_commands(text)), rel
    assert twin_problems(text) == [], rel


def test_the_twin_check_fails_on_each_defect() -> None:
    gh = ("cosign verify x \\\n --certificate-identity 'https://github.com/a/b/.github/"
          "workflows/w.yml@refs/tags/v1' \\\n --certificate-oidc-issuer " + _GITHUB_ISSUER + "\n")
    gl = ("cosign verify y \\\n --certificate-identity 'https://gitlab.com/netcanon"
          "/netcanon//.gitlab-ci.yml@refs/tags/v1' \\\n --certificate-oidc-issuer "
          + _GITLAB_ISSUER + "\n")
    assert twin_problems(gh + gl) == []
    assert twin_problems(gh + gl + "\nSee `cosign verify-attestation`.\n") == []
    assert any("1 GitHub, 0 GitLab" in p for p in twin_problems(gh))
    assert any("regexp" in p for p in twin_problems(
        gh + gl.replace("--certificate-identity ", "--certificate-identity-regexp ")))
    assert any("another shape" in p for p in twin_problems(
        gh + gl.replace("//.gitlab-ci.yml", "/.gitlab-ci.yml")))
    assert any("another shape" in p for p in twin_problems(
        gh + gl.replace("gitlab.com/netcanon/netcanon", "gitlab.com/someone/netcanon")))


def gitlab_self_verify_problems(text: str) -> list[str]:
    """The pipeline verifies what it signed against the identity the documents print."""
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    allowed = {
        '"https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/${CI_COMMIT_TAG}"',
        '"https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/${pinned}"',
        '"$identity"',
    }
    problems = []
    if "--certificate-identity-regexp" in code:
        problems.append("a regexp identity")
    identities = re.findall(r"--certificate-identity (\S+)", code)
    if not identities:
        problems.append("nothing is verified")
    problems += [f"identity {i}" for i in identities if i not in allowed]
    if '"$identity"' in identities and \
            'identity="https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/' \
            '${CI_COMMIT_TAG}"' not in code:
        problems.append("$identity is not the pipeline file at the tag")
    issuers = re.findall(r"--certificate-oidc-issuer (\S+)", code)
    problems += [f"issuer {i}" for i in issuers if i != _GITLAB_ISSUER]
    if len(issuers) != len(identities):
        problems.append("an identity without an issuer")
    return problems


def test_the_gitlab_leg_verifies_against_the_documented_identity() -> None:
    assert gitlab_self_verify_problems(_GITLAB.read_text(encoding="utf-8")) == []


def test_the_self_verify_check_fails_on_each_defect() -> None:
    good = ('cosign verify x --certificate-identity '
            '"https://gitlab.com/netcanon/netcanon//.gitlab-ci.yml@refs/tags/${CI_COMMIT_TAG}" '
            '--certificate-oidc-issuer https://gitlab.com\n')
    assert gitlab_self_verify_problems(good) == []
    # A pipeline that verifies against wherever it runs verifies against itself:
    # a fork or a mirror would pass its own check with a signature the documents
    # reject.
    assert gitlab_self_verify_problems(good.replace("netcanon/netcanon", "${CI_PROJECT_PATH}"))
    assert gitlab_self_verify_problems(
        good.replace("https://gitlab.com/netcanon", "${CI_SERVER_URL}/netcanon"))
    assert gitlab_self_verify_problems(good.replace("netcanon/netcanon", "someone/netcanon"))
    assert gitlab_self_verify_problems(good.replace("https://gitlab.com\n", "https://x\n"))
    assert gitlab_self_verify_problems(good.replace("identity ", "identity-regexp "))
    assert gitlab_self_verify_problems("# " + good) == ["nothing is verified"]
    assert gitlab_self_verify_problems(
        'identity="https://x"\ncosign verify x --certificate-identity "$identity" '
        "--certificate-oidc-issuer https://gitlab.com\n")


# ── The placeholder ──────────────────────────────────────────────────────────


def _tracked_files() -> list[str]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=_ROOT, capture_output=True, check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return [p for p in out.decode("utf-8").split("\0") if p]


def test_the_placeholder_is_in_the_files_that_are_listed_and_no_others() -> None:
    tracked = _tracked_files()
    # This module and .gitlab-ci.yml may be new in the working tree.
    candidates = set(tracked) | {".gitlab-ci.yml", "tests/unit/test_release_leg.py"}
    holding = set()
    for rel in candidates:
        path = _ROOT / rel
        if not path.is_file():
            continue
        try:
            if PLACEHOLDER in path.read_text(encoding="utf-8"):
                holding.add(rel)
        except UnicodeDecodeError:
            continue
    assert holding == PLACEHOLDER_FILES, (
        f"in: {sorted(holding - PLACEHOLDER_FILES)}; "
        f"listed but absent: {sorted(PLACEHOLDER_FILES - holding)}"
    )
