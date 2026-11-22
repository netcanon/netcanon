"""Hold a whole test tier to the skips it is allowed.

A test that skips fails nothing.  So a fixture folder that goes missing
turns the tests that read it into skips, and the run stays green with
less of the product under test.  ``--pin-skips=<tier>`` compares every
skip of a run with :data:`tests.allowed_skips.ALLOWED`, by module and
reason, and fails the run on any difference: a new reason, or a count
that moved either way.

The test job of ``ci.yml`` and the GitLab pipeline pass the option
(``tests/unit/test_skip_pin.py`` holds them to it).  A partial run, or a
run on another platform, skips other things and does not pass it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping

import pytest

from tests.allowed_skips import ALLOWED, ONLY_WITHOUT_GIT

SkipKey = tuple[str, str]

_WHAT_TO_DO = (
    "A test that skips runs nothing.  If a fixture folder is missing, put it "
    "back.  If the skip is meant, change tests/allowed_skips.py in the same commit."
)


def skip_of(report: pytest.TestReport | pytest.CollectReport) -> SkipKey | None:
    """The module and reason of a skip, or ``None`` if *report* is none.

    Args:
        report: A report of a test phase or of a collection.

    Returns:
        ``(module path, reason)``.  An expected failure is no skip.
    """
    if not report.skipped or hasattr(report, "wasxfail"):
        return None
    longrepr = report.longrepr
    reason = longrepr[2] if isinstance(longrepr, tuple) else str(longrepr)
    return report.nodeid.split("::", 1)[0], reason.removeprefix("Skipped: ")


def compare(
    found: Mapping[SkipKey, int],
    allowed: Mapping[SkipKey, int],
    may_be_absent: Collection[SkipKey] = (),
) -> list[str]:
    """Each difference between the skips of a run and those allowed.

    Args:
        found: How many times each skip happened.
        allowed: How many times each is allowed to.
        may_be_absent: Skips that depend on the checkout, which may
            happen fewer times than allowed, and never more.

    Returns:
        One sentence for each difference, in module order.
    """
    problems = []
    for key in sorted(set(found) | set(allowed)):
        have, want = found.get(key, 0), allowed.get(key, 0)
        if have == want or (have < want and key in may_be_absent):
            continue
        module, reason = key
        problems.append(f"{module}: skipped {have} time(s), {want} allowed: {reason}")
    return problems


class _SkipPin:
    """Counts the skips of one run and compares them when it ends."""

    def __init__(self, tier: str) -> None:
        self.tier = tier
        self.found: Counter[SkipKey] = Counter()
        self.problems: list[str] | None = None

    def _see(self, report: pytest.TestReport | pytest.CollectReport) -> None:
        key = skip_of(report)
        if key is not None:
            self.found[key] += 1

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self._see(report)

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        self._see(report)

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        # A run that failed or stopped early has skipped fewer than it
        # would have, and has already said why it failed.
        if exitstatus != pytest.ExitCode.OK or session.config.option.collectonly:
            return
        self.problems = compare(self.found, ALLOWED[self.tier], ONLY_WITHOUT_GIT)
        if self.problems:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED

    def pytest_terminal_summary(self, terminalreporter: pytest.TerminalReporter) -> None:
        total = sum(self.found.values())
        if self.problems is None:
            terminalreporter.write_line(f"skip pin ({self.tier}): not compared, the run did not pass")
        elif self.problems:
            terminalreporter.write_line(f"skip pin ({self.tier}): FAILED, {len(self.problems)} difference(s)")
            for problem in self.problems:
                terminalreporter.write_line(f"  {problem}")
            terminalreporter.write_line(_WHAT_TO_DO)
        else:
            terminalreporter.write_line(f"skip pin ({self.tier}): {total} skips, as allowed")


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--pin-skips",
        choices=sorted(ALLOWED),
        default=None,
        help="fail a whole-tier run whose skips differ from tests/allowed_skips.py",
    )


def pytest_configure(config: pytest.Config) -> None:
    tier = config.getoption("--pin-skips")
    if tier:
        config.pluginmanager.register(_SkipPin(tier), "netcanon-skip-pin")
