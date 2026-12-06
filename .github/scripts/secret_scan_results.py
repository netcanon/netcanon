"""Read what trufflehog wrote, and say whether the scan ran and found nothing.

Usage::

    secret_scan_results.py RESULTS LOG [--expect-findings]

``secret-scan.yml`` runs trufflehog with ``--json``: it writes one JSON object
a line to standard output for each secret it finds, and its log to standard
error.  The two files are those.

A scan passes when its log says it finished and its results hold no line at
all.  A line that does not read as a finding is counted as one: the job fails
closed on output it cannot read.  A log that does not say the scan finished
fails too, so that a scan that checked nothing is not a scan that passed.

Each finding is printed as its commit, file, line and detector, never the
matched text, so the job's log does not republish what it caught.

With ``--expect-findings`` (the self-test, over a repository the job plants a
secret in) it passes only where the scan finished and found at least one.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

#: What trufflehog's log says when a scan has run to its end.
FINISHED = "finished scanning"

#: The most findings printed; the count is always printed whole.
SHOWN = 50


def findings(lines: list[str]) -> list[str]:
    """One description for each line of *lines* that is not blank.

    A line that reads as a trufflehog result is described by its commit,
    file, line and detector; any other line is described as such, and is a
    finding all the same.
    """
    found: list[str] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            found.append("a line that is not JSON")
            continue
        if not isinstance(record, dict):
            found.append("a line that is not a finding")
            continue
        source = record.get("SourceMetadata")
        data = source.get("Data") if isinstance(source, dict) else None
        git = data.get("Git") if isinstance(data, dict) else None
        git = git if isinstance(git, dict) else {}
        found.append(
            f"{str(git.get('commit', '?'))[:12]} "
            f"{str(git.get('file', '?'))[:200]}:{str(git.get('line', '?'))[:12]} "
            f"{str(record.get('DetectorName', '?'))[:60]}"
        )
    return found


def finished(log: str) -> bool:
    """Whether the log says the scan ran to its end."""
    return FINISHED in log


def verdict(results: str, log: str, *, expect_findings: bool) -> tuple[bool, list[str]]:
    """Whether the scan passes, and the lines to print about it."""
    found = findings(results.splitlines())
    lines = [f"  {item}" for item in found[:SHOWN]]
    if len(found) > SHOWN:
        lines.append(f"  ... and {len(found) - SHOWN} more")
    if not finished(log):
        return False, [f"the scan's log does not say {FINISHED!r}: it did not run to its end"]
    if expect_findings:
        if found:
            return True, [f"self-test: the planted secret was found ({len(found)} finding(s))"]
        return False, ["self-test: the scan found nothing in a repository with a planted secret"]
    if found:
        return False, [f"{len(found)} finding(s) (commit, file:line, detector):", *lines]
    return True, ["no finding"]


def main(argv: list[str]) -> int:
    args = [arg for arg in argv if arg != "--expect-findings"]
    if len(args) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    results, log = (Path(arg).read_text(encoding="utf-8", errors="replace") for arg in args)
    passed, lines = verdict(results, log, expect_findings="--expect-findings" in argv)
    for line in lines:
        print(line)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
