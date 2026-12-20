"""Has a pull request's run of CI already tested this commit green?

Run by the ``already-tested`` job of ``.github/workflows/ci.yml`` on a
push.  The forge merges a pull request by fast-forward only, so the
commit a push to ``main`` brings is the commit the pull request's run
already tested, and testing it again held the runner every other pull
request was waiting for.  So the unit and integration matrices, E2E
and the desktop tests wait for that job, and run unless this script says
``tested=true``.

It says ``tested=true`` only where it can show it: every one of
``HEAVY_CONTEXTS`` is ``success`` on exactly this commit, in the
repository the run is in.  Anything else -- a status missing, pending
or failed, a commit the answer is not for, an answer that is not the
expected shape, no token, no address, an error of any kind -- says
``tested=false``, and the job runs in full.  A repository the commit
was never tested in (the public one, which takes no pull requests)
has no such status, so a push there is always tested.

What it prints names the pull request's run it relied on (the path of
the status's link, without the host), so a run whose tests were not
run says where they ran; and it writes the same lines to the job's
summary where the runner gives one.  It prints nothing of the token.

Usage (the job's step): ``python tools/ci_already_tested.py``, with
``GITHUB_API_URL``, ``GITHUB_REPOSITORY``, ``GITHUB_SHA`` and
``GITHUB_OUTPUT`` set by the runner and ``CI_STATUS_TOKEN`` set by the
step to the run's own token.  Guarded by
``tests/unit/test_ci_already_tested.py``.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from urllib.parse import urlsplit

#: The statuses a pull request's run of ci.yml posts for the jobs that
#: take a fast runner for many minutes.  The test pins this set to the
#: job names in ci.yml, so a renamed job makes the set stale -- and a
#: stale name is a status that is never found, which tests in full.
HEAVY_CONTEXTS = (
    "CI / Unit (Python 3.11) (pull_request)",
    "CI / Unit (Python 3.12) (pull_request)",
    "CI / Unit (Python 3.13) (pull_request)",
    "CI / Unit (Python 3.14) (pull_request)",
    "CI / Integration (Python 3.11) (pull_request)",
    "CI / Integration (Python 3.12) (pull_request)",
    "CI / Integration (Python 3.13) (pull_request)",
    "CI / Integration (Python 3.14) (pull_request)",
    "CI / E2E (Playwright) (pull_request)",
    "CI / Desktop (PySide6) (pull_request)",
)

#: Seconds to wait for the forge's answer before testing in full.
TIMEOUT = 15


def tested(answer: object, sha: str) -> tuple[bool, list[str]]:
    """Whether *answer* (the forge's combined status of a commit) shows
    every heavy context green on *sha*, and the runs it names.

    Returns:
        ``(True, paths)`` only where every context of ``HEAVY_CONTEXTS``
        is present with the state ``success`` and the answer is for
        *sha*; ``paths`` are the distinct paths of the statuses' links.
        Otherwise ``(False, [why])``.  A context the answer gives more
        than once is green only if every entry for it is.
    """
    if not isinstance(answer, dict):
        return False, ["the answer is not an object"]
    if not sha or answer.get("sha") != sha:
        return False, ["the answer is not for this commit"]
    statuses = answer.get("statuses")
    if not isinstance(statuses, list):
        return False, ["the answer holds no list of statuses"]
    # Every entry the answer gives for a context, so that one that is
    # not green is never hidden behind one that is.
    seen: dict[str, list[dict]] = {}
    for status in statuses:
        if isinstance(status, dict) and isinstance(status.get("context"), str):
            seen.setdefault(status["context"], []).append(status)
    paths: list[str] = []
    for context in HEAVY_CONTEXTS:
        if context not in seen:
            return False, [f"no status {context!r}"]
        for status in seen[context]:
            state = status.get("status", status.get("state"))
            if state != "success":
                return False, [f"{context!r} is {state!r}"]
            link = status.get("target_url")
            path = urlsplit(link).path if isinstance(link, str) else ""
            if path and path not in paths:
                paths.append(path)
    return True, paths


def fetch(api: str, repository: str, sha: str, token: str) -> object:
    """The forge's combined status of *sha*, as JSON."""
    request = urllib.request.Request(
        f"{api.rstrip('/')}/repos/{repository}/commits/{sha}/status?limit=50",
        headers={"Authorization": f"token {token}", "Accept": "application/json"},
    )
    # The address is the runner's own API, from the runner's environment.
    with urllib.request.urlopen(request, timeout=TIMEOUT) as reply:
        return json.loads(reply.read().decode("utf-8"))


def decide(environ: dict[str, str]) -> tuple[bool, list[str]]:
    """``(tested, lines to print)`` for the run *environ* describes."""
    api = environ.get("GITHUB_API_URL", "")
    repository = environ.get("GITHUB_REPOSITORY", "")
    sha = environ.get("GITHUB_SHA", "")
    token = environ.get("CI_STATUS_TOKEN", "")
    missing = [name for name, value in (
        ("GITHUB_API_URL", api), ("GITHUB_REPOSITORY", repository),
        ("GITHUB_SHA", sha), ("CI_STATUS_TOKEN", token)) if not value]
    if missing:
        return False, [f"not set: {', '.join(missing)}; testing in full"]
    try:
        answer = fetch(api, repository, sha, token)
    except Exception as error:  # any failure tests in full
        return False, [f"could not read the commit's statuses ({type(error).__name__}); testing in full"]
    ok, notes = tested(answer, sha)
    if not ok:
        return False, [f"not tested green by a pull request's run: {notes[0]}; testing in full"]
    lines = [f"{sha[:12]} was tested green by its pull request's run; its tests are not run again"]
    lines += [f"  run: {path}" for path in notes]
    return True, lines


def main() -> int:
    try:
        result, lines = decide(dict(os.environ))
    except Exception as error:  # any failure tests in full
        result, lines = False, [f"the check failed ({type(error).__name__}); testing in full"]
    for line in lines:
        print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as handle:
                handle.write("".join(f"{line}\n" for line in lines))
        except OSError:
            pass  # the summary is for reading; the answer is the output
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"tested={'true' if result else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
