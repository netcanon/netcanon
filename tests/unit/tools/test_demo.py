"""Unit tests for the ``netcanon demo`` CLI and the ``netcanon.tools.demo`` module.

Regression guard for finding R-02 / CF-02 (2026-06-06 review): the demo
must ship inside the package so ``netcanon demo`` works from a bare
``pip install`` / the Docker image (the README hero command) — not only
``python tools/demo.py`` from a source checkout.  The repo-root
``tools/demo.py`` is retained as a thin shim and must keep re-exporting
the package entry point.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

from netcanon.cli import main as cli_main
from netcanon.tools.demo import SCENARIOS
from netcanon.tools.demo import main as demo_main

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]


class TestDemoModule:
    def test_list_returns_zero_and_shows_every_pair(self, capsys):
        assert demo_main(["--list"]) == 0
        out = capsys.readouterr().out
        for key in SCENARIOS:
            assert f"--pair {key}" in out

    def test_default_pair_translates_to_junos(self, capsys):
        # No args → default cisco__junos scenario.  Proves the
        # rename-aware pipeline ran end-to-end: the Cisco hostname becomes
        # Junos set-form AND the Cisco port name is translated to native
        # Junos form (ge-1/0/1), not left verbatim.
        assert demo_main([]) == 0
        out = capsys.readouterr().out
        assert "set system host-name access-sw-01" in out
        assert "set interfaces ge-1/0/1" in out

    @pytest.mark.parametrize("pair", sorted(SCENARIOS))
    def test_every_scenario_runs_clean(self, pair, capsys):
        assert demo_main(["--pair", pair]) == 0
        out = capsys.readouterr().out
        assert "OUTPUT" in out
        assert "FAILED" not in out

    #: What the plan endpoints call each scenario, the names they
    #: list as left under their source name, and the names the
    #: translator itself says it could not read and left.  The demo
    #: runs the rename-aware pipeline and takes its status; the
    #: endpoints run the same and then read the run for port names
    #: it left unsettled.
    _SERVED = {
        "cisco__junos": ("completed", [], []),
        # Its firewall policy is in no output, and is there to show that:
        # ``partial`` for it, and for nothing else.  (``completed`` up to
        # 0.9.0, when a lost filter held no job.)
        "fortigate__mikrotik": ("partial", [], []),
        # An AOS-S VLAN's address is carried on an interface its
        # parser names ``VlanN``, which its classifier reads as the
        # VLAN's interface: EOS writes its own name for it, ``VlanN``,
        # and nothing is left.  (Up to 0.8.2 the classifier did not
        # read it, and the demo listed both names under its advisories.)
        "aruba__arista": ("completed", [], []),
        # Every NX-OS name the leaf has (``Ethernet1/49``, ``Vlan10``,
        # ``port-channel10``) has an OS10 name.  (``opnsense__junos``,
        # the scenario this one replaced, left ``igc0`` and ``igc1``,
        # and the API called it ``partial``.)
        "nxos__os10": ("completed", [], []),
    }

    def test_every_scenario_is_pinned(self):
        assert set(self._SERVED) == set(SCENARIOS)

    @pytest.mark.parametrize("pair", sorted(SCENARIOS))
    def test_what_the_api_calls_each(self, pair, capsys):
        """One output, two statuses where a name was left under a
        name the target does not have: the demo lists every name
        the translator left under its advisories and goes on, the
        endpoints hold the job until an entry of the port map
        decides each that is a foreign name there.  No scenario has
        two names on one name or a name dropped.  A scenario is
        ``completed`` on both, or ``partial`` on both for the filters
        it says it loses."""
        from netcanon.migration.codecs.registry import get_codec
        from netcanon.services.migration_pipeline import (
            run_plan_with_checked_names,
            run_plan_with_rename,
        )

        scenario = SCENARIOS[pair]
        status, listed, left = self._SERVED[pair]
        source = get_codec(scenario.source_codec)
        target = get_codec(scenario.target_codec)
        shown = run_plan_with_rename(source, target, scenario.source_text, port_rename_map={})
        served = run_plan_with_checked_names(
            source, target, scenario.source_text, port_rename_map={},
        )
        assert shown.status.value == ("partial" if scenario.lost_filters else "completed")
        assert served.rendered == shown.rendered
        assert (served.fused_ports, served.unresolved_ports) == ({}, [])
        assert served.untranslated_ports == listed
        assert served.status.value == status
        assert (status == "partial") is bool(listed or scenario.lost_filters)
        # What the translator left -- all the endpoints can hold a
        # job for -- the demo prints.
        assert demo_main(["--pair", pair]) == 0
        out = capsys.readouterr().out
        for name in left:
            assert f"could not classify port name {name!r}; left verbatim" in out
        # And keeping each name as it is, is what settles it there.
        kept = run_plan_with_checked_names(
            source, target, scenario.source_text,
            port_rename_map={name: name for name in listed},
        )
        assert kept.status == shown.status
        assert kept.rendered == shown.rendered

    def test_partial_job_exits_nonzero(self, capsys, monkeypatch):
        """API-5 (2026-07-03 review): the demo keyed success off the enum's
        repr suffix (``endswith('failed')``), so a *partial* job printed the
        full success flow and exited 0. It must now treat only ``completed``
        as success — a partial job prints a PARTIAL section and returns
        non-zero."""
        from types import SimpleNamespace

        import netcanon.tools.demo as demo_mod
        from netcanon.models.migration import MigrationJobStatus

        monkeypatch.setattr(
            demo_mod, "run_plan_with_rename",
            lambda *a, **k: SimpleNamespace(
                status=MigrationJobStatus.partial, error=None,
            ),
        )
        rc = demo_main(["--pair", "cisco__junos"])
        out = capsys.readouterr().out
        assert rc == 1
        assert "PARTIAL" in out
        assert "OUTPUT" not in out

    def test_a_scenario_partial_on_purpose_is_printed_with_its_reason(self, capsys):
        """The output, the row and the job's own sentence, and success."""
        assert demo_main(["--pair", "fortigate__mikrotik"]) == 0
        out = capsys.readouterr().out
        for text in (
            "OUTPUT (mikrotik_routeros)", "set name=branch-fw-01", "  - config firewall policy\n",
            *SCENARIOS["fortigate__mikrotik"].lost_filters, "This job is `partial`, on purpose",
            "The source has packet filters in force that the output does not",
        ):
            assert text in out, text

    def _ends(self, monkeypatch, capsys, text: str, **changes: object) -> tuple[int, str]:
        """The FortiGate scenario with *text* for its config."""
        from dataclasses import replace

        import netcanon.tools.demo as demo_mod

        scenario = replace(SCENARIOS["fortigate__mikrotik"], source_text=text, **changes)
        monkeypatch.setitem(demo_mod.SCENARIOS, "fortigate__mikrotik", scenario)
        return demo_main(["--pair", "fortigate__mikrotik"]), capsys.readouterr().out

    def test_a_scenario_partial_on_purpose_that_completes_has_failed(self, capsys, monkeypatch):
        text = SCENARIOS["fortigate__mikrotik"].source_text
        rc, out = self._ends(monkeypatch, capsys, text[:text.index("config firewall policy")])
        assert rc == 1
        assert "NOT AS THIS SCENARIO IS MEANT TO END" in out and "OUTPUT" not in out

    @pytest.mark.parametrize("more", [
        # A filter it does not name; an interface's addresses left out; and
        # a loss only the validation report says.
        "config firewall local-in-policy\n    edit 1\n        set action deny\n    next\nend\n",
        'config router static\n    edit 1\n        set dst 198.51.100.0 255.255.255.0\n'
        '        set sdwan-zone "Z"\n    next\nend\n',
        'config system interface\n    edit "lag1"\n        set vrf 5\n'
        "        set ip 192.0.2.1 255.255.255.0\n    next\nend\n",
    ])
    def test_a_second_reason_is_not_the_one_it_is_meant_for(self, more, capsys, monkeypatch):
        rc, out = self._ends(monkeypatch, capsys, SCENARIOS["fortigate__mikrotik"].source_text + more)
        assert rc == 1
        assert "PARTIAL" in out and "OUTPUT" not in out
        assert "meant to be partial for these rows and nothing else" in out

    def test_another_filter_than_the_one_it_names_is_another_reason(self, capsys, monkeypatch):
        text = SCENARIOS["fortigate__mikrotik"].source_text
        rc, out = self._ends(monkeypatch, capsys, text.replace("firewall policy", "firewall policy6"))
        assert rc == 1 and "PARTIAL" in out

    def test_a_loss_only_the_validation_report_says_is_another_reason(self, monkeypatch):
        """A job that has the scenario's rows and sentence and a report
        that blocks is not the one it is meant to be."""
        import netcanon.tools.demo as demo_mod
        from netcanon.migration.codecs.registry import get_codec
        from netcanon.services.migration_pipeline import run_plan_with_rename

        scenario = SCENARIOS["fortigate__mikrotik"]
        job = run_plan_with_rename(
            get_codec(scenario.source_codec), get_codec(scenario.target_codec),
            scenario.source_text, port_rename_map={},
        )
        assert demo_mod._is_as_meant(scenario, job)
        job.validation.severity = "block"
        assert not demo_mod._is_as_meant(scenario, job)


class TestDemoViaCLI:
    """``netcanon demo …`` must delegate to the same module (the shipped path)."""

    def test_cli_demo_list(self, capsys):
        assert cli_main(["demo", "--list"]) == 0
        assert "Available demo scenarios" in capsys.readouterr().out

    def test_cli_demo_pair(self, capsys):
        assert cli_main(["demo", "--pair", "aruba__arista"]) == 0
        assert "Aruba AOS-S -> Arista EOS" in capsys.readouterr().out


class TestRootShim:
    """The repo-root ``tools/demo.py`` shim stays valid and re-exports ``main``."""

    def test_shim_reexports_package_main(self):
        shim_path = REPO_ROOT / "tools" / "demo.py"
        assert shim_path.is_file()
        spec = importlib.util.spec_from_file_location("_demo_shim_under_test", shim_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # The shim must expose the *same* callable the package ships.
        assert module.main is demo_main


# ---------------------------------------------------------------------------
# The landing page prints two hero panes and says, above each, "This pane is
# the unedited output of" a `netcanon demo` command.  A demo scenario or a
# codec can change what that command prints in a PR that never opens
# site/index.html.  Here each pane is held to the demo's own printout, from
# the source tree: its input, its output, its advisories and its Tier-3
# list, each a section of the printout, whole.  A pane leaves out the
# scenario's description, the interface-name translations and the closing
# lines, and leaves out nothing of a section it shows.  Whether the released
# image prints the same is the release leg's to ask, once the image is out
# (the ``printed-commands`` job; tests/unit/test_printed_commands_job.py).
# ---------------------------------------------------------------------------

#: The two hero pairs, typed by hand: the contributor rules' row on the
#: landing page names the same two.
_HERO_PAIRS = ("cisco__junos", "aruba__arista")

_SITE = REPO_ROOT / "site" / "index.html"
# The reading of the page and of the printout is tools/landing_panes.py's:
# the release leg asks the same question of the published image with it.
_spec = importlib.util.spec_from_file_location("landing_panes", REPO_ROOT / "tools" / "landing_panes.py")
landing = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(landing)

_RULE, _CLAIM, _ADVISORIES = landing.RULE, landing.CLAIM, landing.ADVISORIES
_sections, _panes, _disagreements = landing.sections, landing.panes, landing.disagreements


def _printout(pair: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert demo_main(["--pair", pair]) == 0
    return capsys.readouterr().out


class TestTheLandingPagePanes:
    """Each hero pane of ``site/index.html`` is what ``netcanon demo``
    prints for its pair: the page says it is unedited."""

    def test_the_page_has_a_pane_for_each_hero_pair_and_no_other(self):
        page = _SITE.read_text(encoding="utf-8")
        assert sorted(_panes(page)) == sorted(_HERO_PAIRS)
        assert page.count(_CLAIM) == len(_HERO_PAIRS)

    @pytest.mark.parametrize("pair", _HERO_PAIRS)
    def test_each_command_under_a_pane_names_its_pair(self, pair):
        pane = _panes(_SITE.read_text(encoding="utf-8"))[pair]
        assert pane["commands"]
        assert [c.split()[-3:] for c in pane["commands"]] == [["demo", "--pair", pair]] * len(pane["commands"])

    @pytest.mark.parametrize("pair", _HERO_PAIRS)
    def test_each_pane_is_the_demos_printout(self, pair, capsys):
        pane = _panes(_SITE.read_text(encoding="utf-8"))[pair]
        assert _disagreements(pane, _printout(pair, capsys)) == []

    #: A page with each defect the check is for, made from the page as
    #: it is: the pane it is in, the text taken, the text put in its place.
    _DEFECTS = {
        "an output line left out": ("cisco__junos", "set system host-name access-sw-01\n", ""),
        # The Aruba pane's output names the same host: the Cisco input's first line.
        "an input line changed": ("cisco__junos", "<code>hostname access-sw-01\n", "<code>hostname access-sw-02\n"),
        "a Tier-3 item left out": ("cisco__junos", "<br>\n        &nbsp;&nbsp;- ip nat inside", " ip nat inside"),
        "a label naming another codec": ("cisco__junos", "OUTPUT (juniper_junos)", "OUTPUT (juniper_junos_xml)"),
        # Each pane says it once, and the first is this pane's.
        "the claim taken out": ("cisco__junos", _CLAIM, "This pane is the output of:"),
        # Each pane has one, and the first is this pane's.
        "an advisory put in": (
            "cisco__junos",
            '<div class="repro">',
            '<p class="advisory"><strong>Advisories</strong><br>- x</p><div class="repro">',
        ),
    }

    @pytest.mark.parametrize("defect", sorted(_DEFECTS))
    def test_the_check_sees_each_defect(self, defect, capsys):
        page = _SITE.read_text(encoding="utf-8")
        pair, taken, put = self._DEFECTS[defect]
        assert page.count(taken) == 1 or defect in ("the claim taken out", "an advisory put in"), (
            f"the page holds {taken!r} {page.count(taken)} times: choose another"
        )
        broken = page.replace(taken, put, 1)
        assert broken != page
        pane = _panes(broken)[pair]
        assert _disagreements(pane, _printout(pair, capsys)) != []

    #: A pane's advisories against a printout that has some: what the
    #: pane shows (``None`` for no paragraph) and what the demo prints.
    #: No pane shows one now -- the FortiGate pane's two said a routed
    #: port was a hardware-switch member, by its name alone, and went
    #: with that advisory, and FortiGate is no longer a hero pair --
    #: so the printout is the side given them.
    _ADVISED = {
        "the advisories left out": (None, "one"),
        "an advisory changed": ("one", "another"),
        "as printed": ("one", "one"),
    }

    @pytest.mark.parametrize("case", sorted(_ADVISED))
    def test_the_check_reads_the_advisories(self, case, capsys):
        shown, printed = self._ADVISED[case]
        pair = "aruba__arista"
        printout = _printout(pair, capsys)
        assert _ADVISORIES not in _sections(printout)
        printout += f"{_RULE}\n{_ADVISORIES}\n{_RULE}\n  - {printed}\n"
        page = _SITE.read_text(encoding="utf-8")
        if shown is not None:
            head, _, pane = page.partition('<div class="pane pane-aa">')
            paragraph = f'<p class="advisory"><strong>{_ADVISORIES}</strong><br>- {shown}</p>'
            pane = pane.replace('<div class="repro">', paragraph + '<div class="repro">', 1)
            page = head + '<div class="pane pane-aa">' + pane
        problems = _disagreements(_panes(page)[pair], printout)
        assert (problems == []) == (shown == printed), problems


# ---------------------------------------------------------------------------
# README.md pastes a Cisco config "into the browser migrate page" and says
# "Get this:" over Junos lines.  The migrate page posts to a plan endpoint,
# which runs ``run_plan_with_checked_names``: the example is held to what that
# gives, whole, and to a job that says ``completed``.
# ---------------------------------------------------------------------------

_README = REPO_ROOT / "README.md"
_PASTE_HERE = "into the browser migrate page:"


def _readme_example(readme: str) -> tuple[str, str, str]:
    """The pasted config, the words between, and the lines shown for it."""
    after = readme.split(_PASTE_HERE, 1)[1]
    pasted, between, shown = re.match(r"\s*```\n(.*?)```(.*?)```\n(.*?)```", after, re.S).groups()
    return pasted, between, shown


def _readme_disagrees(readme: str) -> list[str]:
    from netcanon.migration.codecs.registry import get_codec
    from netcanon.services.migration_pipeline import run_plan_with_checked_names

    pasted, between, shown = _readme_example(readme)
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("juniper_junos"), pasted, port_rename_map={},
    )
    problems = []
    if between.strip() != "Get this:":
        problems.append(f"the words between are {between.strip()!r}")
    if job.status.value != "completed":
        problems.append(f"the job says {job.status.value}")
    if (job.rendered or "").strip() != shown.strip():
        problems.append("the lines shown are not what the plan endpoint gives")
    return problems


class TestTheReadmeExample:
    """README.md's pasted config and "Get this:" are a job of the migrate page."""

    def test_the_lines_shown_are_what_the_migrate_page_gives(self):
        assert _readme_disagrees(_README.read_text(encoding="utf-8")) == []

    _DEFECTS = {
        "a line shown changed": ("set vlans DATA vlan-id 10\n", "set vlans DATA vlan-id 20\n"),
        "a line shown left out": ("set snmp community public authorization read-only\n", ""),
        "a pasted line changed": (" switchport access vlan 10\n", " switchport access vlan 30\n"),
        "the words between changed": ("Get this:", "Get something like this:"),
    }

    @pytest.mark.parametrize("defect", sorted(_DEFECTS))
    def test_the_check_sees_each_defect(self, defect):
        readme = _README.read_text(encoding="utf-8")
        taken, put = self._DEFECTS[defect]
        assert readme.count(taken) == 1, f"README.md holds {taken!r} {readme.count(taken)} times: choose another"
        assert _readme_disagrees(readme.replace(taken, put)) != []


# ---------------------------------------------------------------------------
# Each walkthrough under docs/walkthroughs/ is paired with one demo scenario
# and shows what it prints.  A block under "Actual demo output:" is a run of
# the printout as printed; any other block that is not a shell command is an
# excerpt of it: its lines in the printout's order, all from one section, a
# line that begins "..." standing for lines left out.  An excerpt may leave a
# line out without saying so; it may not change, move or add one.  The prose
# around a block is not read.
# ---------------------------------------------------------------------------

_WALKTHROUGHS = REPO_ROOT / "docs" / "walkthroughs"
_AS_PRINTED = "Actual demo output:"
_LEFT_OUT = "..."


def _walkthrough_pairs(doc: str) -> set[str]:
    return set(re.findall(r"demo(?:\.py)? --pair (\S+)", doc))


def _walkthrough_blocks(doc: str) -> list[tuple[bool, list[str]]]:
    """Each block of *doc* that is not a shell command: whether the line
    before it says it is the printout as printed, and its lines."""
    blocks = []
    for match in re.finditer(r"^```([a-z]*)\n(.*?)^```", doc, re.S | re.M):
        if not match.group(1):
            as_printed = doc[: match.start()].rstrip().endswith(_AS_PRINTED)
            blocks.append((as_printed, [line.rstrip() for line in match.group(2).splitlines()]))
    return blocks


def _is_a_run(lines: list[str], within: list[str]) -> bool:
    return any(within[at : at + len(lines)] == lines for at in range(len(within) - len(lines) + 1))


def _in_order(lines: list[str], within: list[str]) -> bool:
    remaining = iter(within)
    return all(any(line == other for other in remaining) for line in lines)


def _walkthrough_disagrees(doc: str, printout: str) -> list[str]:
    """Where a block of *doc* is not the demo's *printout*: each a sentence."""
    printed = [line.rstrip() for line in printout.splitlines()]
    sections = [[line.rstrip() for line in body.splitlines()] for body in _sections(printout).values()]
    problems = []
    for number, (as_printed, lines) in enumerate(_walkthrough_blocks(doc), 1):
        if as_printed:
            if not lines or not _is_a_run(lines, printed):
                problems.append(f"block {number} is not a run of the printout as printed")
            continue
        kept = [line for line in lines if not line.startswith(_LEFT_OUT)]
        if not kept or not any(_in_order(kept, section) for section in sections):
            problems.append(f"block {number} is not an excerpt of one section of the printout")
    return problems


_WALKTHROUGH_DOCS = sorted(path.name for path in _WALKTHROUGHS.glob("*.md") if path.name != "README.md")


class TestTheWalkthroughExcerpts:
    """What a walkthrough shows of its scenario is what the demo prints."""

    def test_there_are_walkthroughs(self):
        assert _WALKTHROUGH_DOCS

    @pytest.mark.parametrize("name", _WALKTHROUGH_DOCS)
    def test_each_names_one_scenario(self, name):
        pairs = _walkthrough_pairs((_WALKTHROUGHS / name).read_text(encoding="utf-8"))
        assert len(pairs) == 1, pairs
        assert pairs <= set(SCENARIOS)

    @pytest.mark.parametrize("name", _WALKTHROUGH_DOCS)
    def test_each_block_is_the_printout(self, name, capsys):
        doc = (_WALKTHROUGHS / name).read_text(encoding="utf-8")
        (pair,) = _walkthrough_pairs(doc)
        assert _walkthrough_disagrees(doc, _printout(pair, capsys)) == []

    _DEFECTS = {
        "a port name of an earlier release": ("aruba_to_arista.md", "interface Ethernet1\n", "interface 1\n"),
        "an excerpt in the source's form": ("aruba_to_arista.md", "   name USERS\n", '   name "USERS"\n'),
        "an excerpt that runs into the next section": (
            "aruba_to_arista.md",
            "... (Ethernet3 to Ethernet20 the same)\n",
            "... (Ethernet3 to Ethernet20 the same)\n  1 -> Ethernet1\n",
        ),
        "an excerpt line changed": (
            "cisco_nxos_to_dell_os10.md", " switchport access vlan 10\n", " switchport access vlan 30\n",
        ),
        "two lines of an excerpt swapped": (
            "cisco_nxos_to_dell_os10.md",
            "  switchport mode trunk\n  switchport trunk native vlan 10\n",
            "  switchport trunk native vlan 10\n  switchport mode trunk\n",
        ),
        "a line taken out of the printout as printed": (
            "cisco_iosxe_to_junos.md", _RULE + "\nOUTPUT (juniper_junos)\n", "OUTPUT (juniper_junos)\n",
        ),
        "a line put into the printout as printed": (
            "cisco_iosxe_to_junos.md",
            "set vlans DATA vlan-id 10\n",
            "set vlans DATA vlan-id 10\nset vlans DATA description DATA\n",
        ),
        "the walkthrough paired with another scenario": (
            "cisco_iosxe_to_junos.md", "--pair cisco__junos", "--pair aruba__arista",
        ),
    }

    @pytest.mark.parametrize("defect", sorted(_DEFECTS))
    def test_the_check_sees_each_defect(self, defect, capsys):
        name, taken, put = self._DEFECTS[defect]
        doc = (_WALKTHROUGHS / name).read_text(encoding="utf-8")
        assert doc.count(taken) == 1, f"{name} holds {taken!r} {doc.count(taken)} times: choose another"
        broken = doc.replace(taken, put)
        (pair,) = _walkthrough_pairs(broken)
        assert _walkthrough_disagrees(broken, _printout(pair, capsys)) != []
