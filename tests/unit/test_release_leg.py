"""Two release legs, one switch each, and each leg its own gate.

A tag can publish from GitHub (the ``*-publish.yml`` workflows and
``pages.yml``) or from GitLab.com (``.gitlab-ci.yml``).  Each runs only while
its forge's ``RELEASE_LEG`` variable is ``on``, so a tag mirrored to both
forges publishes from the one whose switch is set.  What this module holds:

* every job of every GitHub workflow that can publish carries the switch, and
  a workflow that gains a publishing permission is one of them;
* the GitLab pipeline runs for nothing but a release tag with the switch on,
  and every job in it waits for its own gate;
* the GitLab pipeline asks GitHub nothing and signs nothing GitHub built;
* what the GitLab leg shares with the GitHub one is the same text in both
  (the Python base image, the landing page's check, the bundle's files and
  the whitepaper's values), so neither drifts from the other unseen;
* every document that prints the GitHub signer identity prints the GitLab
  one beside it, exactly, and the placeholder for the GitLab project path is
  in a known set of files.

Each check is a function over the parsed text, and each is handed a text with
the defect it is for and has to fail (the ``*_fails_*`` tests).

The structure IS the behaviour here: these workflows run only on a release
tag, so nothing in PR CI can execute them (see
``test_docker_publish_signing_window.py`` for the same argument).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOWS = _ROOT / ".github" / "workflows"
_GITLAB = _ROOT / ".gitlab-ci.yml"

GUARD = "vars.RELEASE_LEG == 'on'"
GATED_WORKFLOWS = (
    "demo-publish.yml",
    "desktop-msi-publish.yml",
    "docker-publish.yml",
    "pages.yml",
    "pypi-publish.yml",
)
#: Write permissions that publish something outside the repository's own
#: issues and code-scanning alerts.
PUBLISHING_PERMISSIONS = {"attestations", "contents", "id-token", "packages", "pages"}

PLACEHOLDER = "GITLAB_NAMESPACE"
#: Every tracked file that prints the GitLab namespace placeholder.  When the
#: GitLab.com project exists, the placeholder is replaced in each, and this
#: set becomes the one file that names it: this module.
PLACEHOLDER_FILES = {
    ".github/workflows/pages.yml",
    ".gitlab-ci.yml",
    "CHANGELOG.md",
    "SECURITY.md",
    "deploy/Makefile",
    "deploy/VERIFY.md",
    "docs/IDENTITY.md",
    "site/index.html",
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


# ── The GitHub switch ────────────────────────────────────────────────────────


def jobs_without_the_switch(doc: dict) -> list[str]:
    return sorted(
        name for name, job in (doc.get("jobs") or {}).items()
        if not isinstance(job, dict) or job.get("if") != GUARD
    )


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


@pytest.mark.parametrize("name", GATED_WORKFLOWS)
def test_every_github_publishing_job_waits_for_the_switch(name: str) -> None:
    assert jobs_without_the_switch(_yaml(_WORKFLOWS / name)) == [], (
        f"{name}: each job needs `if: {GUARD}` (see AGENTS.md, Cutting a new release)"
    )


def test_every_workflow_that_can_publish_is_gated() -> None:
    can_publish = {
        path.name for path in _WORKFLOWS.glob("*.yml")
        if publishing_permissions(_yaml(path))
    }
    assert can_publish == set(GATED_WORKFLOWS), (
        f"workflows with a publishing permission: {sorted(can_publish)}; "
        f"gated: {sorted(GATED_WORKFLOWS)}"
    )


def test_the_switch_check_fails_on_each_defect() -> None:
    good = {"jobs": {"a": {"if": GUARD}, "b": {"if": GUARD}}}
    assert jobs_without_the_switch(good) == []
    assert jobs_without_the_switch({"jobs": {"a": {"if": GUARD}, "b": {}}}) == ["b"]
    assert jobs_without_the_switch(
        {"jobs": {"a": {"if": f"{GUARD} || github.event_name == 'push'"}}}) == ["a"]
    assert publishing_permissions({"permissions": {"contents": "read"}}) == set()
    assert publishing_permissions(
        {"jobs": {"a": {"permissions": {"packages": "write"}}}}) == {"packages"}
    assert publishing_permissions({"permissions": "write-all"}) == PUBLISHING_PERMISSIONS
    assert publishing_permissions({"permissions": {"issues": "write"}}) == set()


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

_RESERVED = {"default", "include", "stages", "variables", "workflow"}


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
    problems = sorted(set(jobs) - behind)
    if "gate" not in jobs or jobs["gate"].get("needs") != []:
        problems.insert(0, "gate (missing, or it waits for something)")
    return problems


def test_every_gitlab_job_waits_for_the_gate() -> None:
    assert jobs_not_behind_the_gate(_yaml(_GITLAB)) == []


def test_the_gate_check_fails_on_each_defect() -> None:
    good = {"gate": {"needs": [], "script": "x"}, "a": {"needs": ["gate"]},
            "b": {"needs": [{"job": "a", "artifacts": True}]}}
    assert jobs_not_behind_the_gate(good) == []
    assert jobs_not_behind_the_gate({**good, "c": {"script": "x"}}) == ["c"]
    assert jobs_not_behind_the_gate({**good, "c": {"needs": []}}) == ["c"]
    assert jobs_not_behind_the_gate({**good, "c": {"needs": ["d"]}, "d": {"needs": ["c"]}}) \
        == ["c", "d"]
    assert jobs_not_behind_the_gate({"a": {"needs": ["gate"]}})[0].startswith("gate")


# ── The GitLab pipeline: it asks GitHub nothing ──────────────────────────────

#: Strings that would mean the GitLab leg depends on GitHub's state or
#: artifacts: its API, its CLI, this project's GitHub repository or GHCR
#: namespace, or the GitHub OIDC issuer.  Release binaries of third-party
#: tools from github.com are a network fetch, not a dependency on GitHub's
#: view of this project, and are not listed here.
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


# ── The GitLab pipeline: fails closed ────────────────────────────────────────


def signing_pin_problems(doc: dict) -> list[str]:
    problems = []
    anchor = " ".join(_items(doc[".install-signing-tools"]))
    loop = re.search(r"for pin in ([A-Z0-9_ ]+); do", anchor)
    pins = {k for k in doc["variables"] if k.startswith(("COSIGN_", "SYFT_"))}
    if not loop or set(loop.group(1).split()) != pins:
        problems.append(f"the empty-pin check does not cover exactly {sorted(pins)}")
    if len(re.findall(r"\bcurl\s+-", anchor)) != anchor.count("sha256sum -c"):
        problems.append("a download is not checked against a checksum")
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


# ── What the two legs share is the same text ─────────────────────────────────


def dockerfile_base(text: str) -> set[str]:
    return set(re.findall(r"^FROM\s+(\S+)", text, re.MULTILINE))


def test_the_gitlab_python_image_is_the_dockerfiles_base() -> None:
    bases = dockerfile_base(_text("Dockerfile"))
    assert bases == {_yaml(_GITLAB)["variables"]["PYTHON_IMAGE"]}
    assert dockerfile_base("FROM a@sha256:1 AS b\nFROM c\n") == {"a@sha256:1", "c"}


def _pages_check_github() -> str:
    steps = _yaml(_WORKFLOWS / "pages.yml")["jobs"]["check"]["steps"]
    [run] = [s["run"] for s in steps if "f=site/index.html" in s.get("run", "")]
    return run


def _pages_check_gitlab() -> str:
    [run] = [s for s in _items(_yaml(_GITLAB)["pages"]["script"]) if "f=site/index.html" in s]
    return run


def test_the_landing_page_is_checked_alike_on_both_legs() -> None:
    github, gitlab = _pages_check_github(), _pages_check_gitlab()
    assert github == gitlab
    assert f"grep -qF '{PLACEHOLDER}' \"$f\"" in github


def _github_bundle_files() -> list[str]:
    text = _text(".github/workflows/demo-publish.yml")
    block = re.search(r"files: \|\n((?:\s+bundle/\S+\n)+)", text.replace("\r\n", "\n"))
    assert block
    return [line.strip().removeprefix("bundle/") for line in block.group(1).splitlines()]


def _summed(text: str) -> list[str]:
    block = re.search(r"sha256sum \\\n((?:[ \t]+\S+ \\\n)+)[ \t]+> SHA256SUMS",
                      text.replace("\r\n", "\n"))
    assert block
    return [line.strip().rstrip("\\").strip() for line in block.group(1).splitlines()]


def test_the_demo_bundle_is_the_same_files_on_both_legs() -> None:
    doc = _yaml(_GITLAB)
    script = "\n".join(_items(doc["demo-bundle"]["script"]))
    [loop] = re.findall(r"for f in ([^;]+); do", script)
    uploaded = loop.split()
    linked = [a["name"] for a in doc["release-demo"]["release"]["assets"]["links"]]
    github = _github_bundle_files()
    assert sorted(uploaded) == sorted(linked) == sorted(github)
    assert _summed(script) == _summed(_text(".github/workflows/demo-publish.yml"))
    assert sorted([*_summed(script), "SHA256SUMS", "SHA256SUMS.cosign.bundle"]) == sorted(github)


def _emitted_values(text: str) -> set[str]:
    return set(re.findall(r'^\s*"([A-Z0-9_]+)": ', text, re.MULTILINE))


def test_both_legs_fill_every_value_the_whitepaper_leaves_for_the_build() -> None:
    placeholders = set(re.findall(r"<([A-Z0-9_]{4,})>", _text("docs/DEMO_WHITEPAPER.md")))
    for_the_build = placeholders - {"DEPLOY_DATE"}
    assert "NETCANON_IMAGE_REF" in for_the_build
    github = _emitted_values(_text(".github/workflows/demo-publish.yml"))
    gitlab = _emitted_values("\n".join(_items(_yaml(_GITLAB)["demo-bundle"]["script"])))
    assert for_the_build <= github, sorted(for_the_build - github)
    assert for_the_build <= gitlab, sorted(for_the_build - gitlab)
    assert github == gitlab


# ── The documents print both identities ──────────────────────────────────────

_VERB = re.compile(r"cosign (verify-blob|verify-attestation|verify)\b")
_ISSUER = re.compile(r"--certificate-oidc-issuer[ =](https://[A-Za-z0-9./-]+)")
_IDENTITY = re.compile(r"--certificate-identity(-regexp)?[ =]['\"]?([^'\"\s]+)")
#: The GitLab identity as each document spells it: the placeholder (escaped
#: in HTML) or the Makefile's variable, then the pipeline file at a tag.
_GITLAB_IDENTITY = re.compile(
    r"https://gitlab\.com/(?:<GITLAB_NAMESPACE>/netcanon|&lt;GITLAB_NAMESPACE&gt;/netcanon"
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
    gl = ("cosign verify y \\\n --certificate-identity 'https://gitlab.com/<GITLAB_NAMESPACE>"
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
        gh + gl.replace("<GITLAB_NAMESPACE>/netcanon", "someone/netcanon")))


def gitlab_self_verify_problems(text: str) -> list[str]:
    """The pipeline verifies what it signed against the identity the documents print."""
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    allowed = {
        '"https://gitlab.com/${CI_PROJECT_PATH}//.gitlab-ci.yml@refs/tags/${CI_COMMIT_TAG}"',
        '"https://gitlab.com/${CI_PROJECT_PATH}//.gitlab-ci.yml@refs/tags/${pinned}"',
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
            'identity="https://gitlab.com/${CI_PROJECT_PATH}//.gitlab-ci.yml@refs/tags/' \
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
            '"https://gitlab.com/${CI_PROJECT_PATH}//.gitlab-ci.yml@refs/tags/${CI_COMMIT_TAG}" '
            '--certificate-oidc-issuer https://gitlab.com\n')
    assert gitlab_self_verify_problems(good) == []
    assert gitlab_self_verify_problems(good.replace("${CI_PROJECT_PATH}", "${CI_SERVER_URL}"))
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
