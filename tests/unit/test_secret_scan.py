"""The secret scan mirrors the release gate's, and its reader fails closed.

``.github/workflows/secret-scan.yml`` runs, on every pull request, the scan
the forge's release gate runs before it promotes a commit: trufflehog, the
same release pinned by digest, over the commits not yet released, refusing
any result.  These tests hold the workflow to that form (the image, the
arguments, the base read from ``release`` and nothing else) and the reader of
its output (``.github/scripts/secret_scan_results.py``) to failing closed: a
line it cannot read is a finding, a log that does not say the scan finished
is a failure, a self-test that finds nothing is a failure, and a finding is
printed without the matched text.

No text in this module is shaped like a credential: the scan reads this
file too.
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
from pathlib import Path

import yaml

_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW = _ROOT / ".github" / "workflows" / "secret-scan.yml"
_READER = _ROOT / ".github" / "scripts" / "secret_scan_results.py"

_spec = importlib.util.spec_from_file_location("secret_scan_results", _READER)
assert _spec and _spec.loader
reader = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(reader)

_FINISHED_LOG = '{"level":"info-0","logger":"trufflehog","msg":"finished scanning","chunks":3}\n'


def _result(**git: object) -> str:
    """A line as trufflehog writes it for a finding; the matched text is a
    marker this test looks for in what is printed."""
    return json.dumps({
        "SourceMetadata": {"Data": {"Git": git}},
        "DetectorName": "Postgres",
        "Verified": False,
        "Raw": "MATCHED-TEXT-MARKER",
        "Redacted": "MATCHED-TEXT-MARKER",
    })


def _steps() -> list[dict]:
    doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    return doc["jobs"]["trufflehog"]["steps"]


def _script() -> str:
    return "\n".join(str(step.get("run", "")) for step in _steps())


# ---------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------


def test_no_result_and_a_finished_log_passes() -> None:
    assert reader.verdict("", _FINISHED_LOG, expect_findings=False) == (True, ["no finding"])


def test_a_finding_fails_and_is_printed_without_its_text() -> None:
    line = _result(commit="0123456789abcdef0123", file="tests/x.py", line=7)
    passed, lines = reader.verdict(line + "\n", _FINISHED_LOG, expect_findings=False)
    assert not passed
    assert lines == ["1 finding(s) (commit, file:line, detector):", "  0123456789ab tests/x.py:7 Postgres"]
    assert "MATCHED-TEXT-MARKER" not in "\n".join(lines)


def test_a_line_that_is_not_a_finding_is_counted_as_one() -> None:
    for text in ("not json at all", "[1, 2]", '"a string"'):
        passed, lines = reader.verdict(text + "\n", _FINISHED_LOG, expect_findings=False)
        assert not passed, text
        assert lines[0] == "1 finding(s) (commit, file:line, detector):"


def test_a_scan_that_did_not_finish_fails_whatever_it_found() -> None:
    for results in ("", _result(commit="ab", file="f", line=1)):
        for expect in (False, True):
            passed, lines = reader.verdict(results, "trufflehog: error\n", expect_findings=expect)
            assert not passed
            assert "did not run to its end" in lines[0]


def test_the_self_test_needs_a_finding() -> None:
    line = _result(commit="ab", file="settings.env", line=1)
    assert reader.verdict(line, _FINISHED_LOG, expect_findings=True)[0]
    assert not reader.verdict("", _FINISHED_LOG, expect_findings=True)[0]


def test_past_the_bound_the_rest_are_counted() -> None:
    many = "\n".join(_result(commit=f"{n:04x}", file="f", line=n) for n in range(reader.SHOWN + 5))
    passed, lines = reader.verdict(many, _FINISHED_LOG, expect_findings=False)
    assert not passed
    assert lines[0] == f"{reader.SHOWN + 5} finding(s) (commit, file:line, detector):"
    assert lines[-1] == "  ... and 5 more"
    assert len(lines) == reader.SHOWN + 2


def test_main_reads_its_two_files(tmp_path: Path) -> None:
    results, log = tmp_path / "r.jsonl", tmp_path / "r.log"
    results.write_text("", encoding="utf-8")
    log.write_text(_FINISHED_LOG, encoding="utf-8")
    assert reader.main([str(results), str(log)]) == 0
    assert reader.main([str(results), str(log), "--expect-findings"]) == 1
    assert reader.main([str(results)]) == 2


# ---------------------------------------------------------------------------
# The workflow
# ---------------------------------------------------------------------------


def test_the_image_is_the_gates_release_by_digest() -> None:
    doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    image = doc["env"]["TRUFFLEHOG_IMAGE"]
    assert re.fullmatch(r"trufflesecurity/trufflehog:3\.82\.13@sha256:[0-9a-f]{64}", image), image


def test_the_scan_has_the_gates_arguments() -> None:
    script = _script()
    for argument in ("trufflehog git file://", "--since-commit", "--branch", "--json", "--no-verification"):
        assert argument in script, argument
    assert "--only-verified" not in script
    assert "--network none" in script


def test_the_base_is_read_from_release_and_nothing_else() -> None:
    script = _script()
    assert "refs/remotes/origin/release^{commit}" in script
    assert 'git merge-base "$release" "$HEAD_SHA"' in script
    text = _WORKFLOW.read_text(encoding="utf-8")
    assert "pull_request.base" not in text
    assert "github.event.before" not in text


def test_the_scan_refuses_ends_its_clone_does_not_hold() -> None:
    """trufflehog given a ``--since-commit`` its clone does not hold
    scans nothing and exits 0, so the container checks both ends, and
    that the base is an ancestor of the head, before it runs it."""
    script = _script()
    run = script.index("exec trufflehog")
    for check in (
        'cat-file -e "$2^{commit}"',
        'cat-file -e "$1^{commit}"',
        'merge-base --is-ancestor "$1" "$2"',
    ):
        assert check in script, check
        assert script.index(check) < run, check
    assert script.count("exit 3; }") == 3


def test_a_base_the_clone_does_not_hold_must_fail() -> None:
    """The second self-test scans the throw-away repository from a base
    it does not hold, and the job fails if that scan passes."""
    script = _script()
    no_base = script.index('scan "$canary" "$HEAD_SHA"')
    assert script.index("--expect-findings") < no_base < script.index('scan . "$base"')
    after = script[no_base:]
    assert 'if [ "$rc" -ne 3 ]' in after
    assert 'grep -q "the base is not in the scanned clone" "$scratch/canary-no-base.log"' in after


def test_the_self_test_comes_before_the_scan_and_both_are_read() -> None:
    script = _script()
    self_test = script.index("--expect-findings")
    scan = script.index('scan . "$base"')
    assert self_test < scan
    assert script.count("secret_scan_results.py") == 2


def test_the_job_reads_and_writes_nothing_else() -> None:
    doc = yaml.safe_load(_WORKFLOW.read_text(encoding="utf-8"))
    assert doc["permissions"] == {"contents": "read"}
    assert "permissions" not in doc["jobs"]["trufflehog"]
    checkout = _steps()[0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert checkout["with"] == {"persist-credentials": False, "fetch-depth": 0}


# ---------------------------------------------------------------------------
# What the scan is told not to report
# ---------------------------------------------------------------------------

# trufflehog does not report a line that carries its ignore marker, so the
# marker is spelled here in two pieces: no line of this module carries it.
_IGNORE_MARKER = "trufflehog" + ":ignore"

# Every line that carries it, by file and the key the line sets.  An image
# name of 20 characters, this close after the registry's host name, reads to
# trufflehog's GitLab detector as a token; nothing else is kept from the scan.
_IGNORED_LINES = {
    ("deploy/demo.env.example", "WARDEN_IMAGE"),
    ("deploy/demo.env.example", "WARDEN_SHIM_IMAGE"),
}


def test_the_ignore_marker_is_on_the_lines_that_need_it_and_no_others() -> None:
    """A marker on any other line fails, and so does one on these lines
    once a line holds more than a placeholder: an image path and a digest
    still to be written.  Read from every tracked file; a checkout this
    cannot list fails, since a guard that read nothing would pass."""
    listed = subprocess.run(
        ["git", "ls-files", "-z"], cwd=_ROOT, capture_output=True, check=True,
    ).stdout
    tracked = [p for p in listed.decode("utf-8").split("\0") if p]
    assert "deploy/demo.env.example" in tracked
    marked: set[tuple[str, str]] = set()
    for rel in tracked:
        path = _ROOT / rel
        if not path.is_file():
            continue
        data = path.read_bytes()
        if _IGNORE_MARKER.encode() not in data:
            continue
        for line in data.decode("utf-8", errors="replace").splitlines():
            if _IGNORE_MARKER not in line:
                continue
            placeholder = re.fullmatch(
                r"([A-Z_]+)=[a-z0-9./-]+@sha256:REPLACE[ \t]+# " + re.escape(_IGNORE_MARKER),
                line.strip(),
            )
            marked.add((rel, placeholder.group(1) if placeholder else line.strip()))
    assert marked == _IGNORED_LINES
