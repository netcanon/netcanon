"""Unit tests for the ``netcanon demo`` CLI and the ``netcanon.tools.demo`` module.

Regression guard for finding R-02 / CF-02 (2026-06-06 review): the demo
must ship inside the package so ``netcanon demo`` works from a bare
``pip install`` / the Docker image (the README hero command) — not only
``python tools/demo.py`` from a source checkout.  The repo-root
``tools/demo.py`` is retained as a thin shim and must keep re-exporting
the package entry point.
"""

from __future__ import annotations

import html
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
        "fortigate__mikrotik": ("completed", [], []),
        # An AOS-S VLAN's address is carried on an interface its
        # parser names ``VlanN``, which its classifier reads as the
        # VLAN's interface: EOS writes its own name for it, ``VlanN``,
        # and nothing is left.  (Up to 0.8.1 the classifier did not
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
        two names on one name or a name dropped.  Every scenario
        is ``completed`` on both."""
        from netcanon.migration.codecs.registry import get_codec
        from netcanon.models.migration import MigrationJobStatus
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
        assert shown.status == MigrationJobStatus.completed
        assert served.rendered == shown.rendered
        assert (served.fused_ports, served.unresolved_ports) == ({}, [])
        assert served.untranslated_ports == listed
        assert served.status.value == status
        assert (status == "partial") is bool(listed)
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
        assert kept.status == MigrationJobStatus.completed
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
# lines, and leaves out nothing of a section it shows.  What this does not
# see: whether the released image prints the same (the page's command
# runs the image).
# ---------------------------------------------------------------------------

#: The two hero pairs, typed by hand: the contributor rules' row on the
#: landing page names the same two.
_HERO_PAIRS = ("cisco__junos", "fortigate__mikrotik")

_SITE = REPO_ROOT / "site" / "index.html"
_RULE = "=" * 72
_CLAIM = "This pane is the unedited output of:"
_TIER3 = "Tier-3 sections detected but NOT translated"
_ADVISORIES = "Advisories"


def _sections(printout: str) -> dict[str, str]:
    """The demo's printout cut at its rules: each title, and the lines
    under it up to the next rule, without the blank lines it ends with."""
    lines = printout.splitlines()
    sections: dict[str, str] = {}
    at = 0
    while at + 2 < len(lines):
        if lines[at] == _RULE and lines[at + 2] == _RULE:
            end = at + 3
            while end < len(lines) and lines[end] != _RULE:
                end += 1
            sections[lines[at + 1]] = "\n".join(lines[at + 3 : end]).rstrip()
            at = end
        else:
            at += 1
    return sections


def _text(fragment: str) -> str:
    """What a reader sees of a piece of the page: no tags, no entities."""
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).replace("\xa0", " ")


def _panes(page: str) -> dict[str, dict[str, object]]:
    """Each hero pane of *page*, by the pair its printed command names."""
    panes: dict[str, dict[str, object]] = {}
    for chunk in page.split('<div class="pane pane-')[1:]:
        shown, _, rest = chunk.partition('<div class="repro">')
        repro = rest.partition("</div>")[0]
        commands = [_text(c) for c in re.findall(r"<code>(.*?)</code>", repro, re.S)]
        pairs = {m.group(1) for c in commands for m in [re.search(r"demo --pair (\S+)$", c.strip())] if m}
        banner = re.search(r'<div class="banner"><strong>(.*?)</strong>(.*?)</div>', shown, re.S)
        advisory = re.search(r'<p class="advisory"><strong>(.*?)</strong>(.*?)</p>', shown, re.S)
        panes[",".join(sorted(pairs))] = {
            "labels": [_text(label) for label in re.findall(r'<p class="pane-label">(.*?)</p>', shown, re.S)],
            "blocks": [_text(b) for b in re.findall(r"<pre><code>(.*?)</code></pre>", shown, re.S)],
            "banner": None if banner is None else _text(banner.group(1)),
            "items": _listed(None if banner is None else banner.group(2)),
            "advisory": None if advisory is None else _text(advisory.group(1)),
            "advisories": _listed(None if advisory is None else advisory.group(2)),
            "claim": _CLAIM in _text(repro),
            "commands": commands,
        }
    return panes


def _listed(fragment: str | None) -> list[str]:
    """The entries of a list the page writes one to a line, each after
    ``- `` and a ``<br>``."""
    if fragment is None:
        return []
    entries = (_text(entry).strip() for entry in fragment.split("<br>"))
    return [entry.removeprefix("- ") for entry in entries if entry]


def _printed(sections: dict[str, str], title: str) -> list[str]:
    """The entries of a section the demo prints one to a line."""
    return [line.strip().removeprefix("- ") for line in sections.get(title, "").splitlines()]


def _printout(pair: str, capsys: pytest.CaptureFixture[str]) -> str:
    assert demo_main(["--pair", pair]) == 0
    return capsys.readouterr().out


def _disagreements(pane: dict[str, object], printout: str) -> list[str]:
    """Where *pane* is not the demo's *printout*: each a sentence."""
    sections = _sections(printout)
    shown = [title for title in sections if title.startswith(("INPUT (", "OUTPUT ("))]
    problems = []
    if pane["labels"] != shown:
        problems.append(f"labels {pane['labels']} are not the printout's {shown}")
    for label, block in zip(pane["labels"], pane["blocks"], strict=False):
        if label in sections and block != sections[label]:
            problems.append(f"the block under {label!r} is not that section of the printout")
    if len(pane["blocks"]) != len(pane["labels"]):
        problems.append(f"{len(pane['blocks'])} blocks under {len(pane['labels'])} labels")
    for title, heading, entries in ((_TIER3, "banner", "items"), (_ADVISORIES, "advisory", "advisories")):
        printed = _printed(sections, title)
        if pane[heading] != (title if printed else None) or pane[entries] != printed:
            problems.append(f"the {heading} {pane[heading]!r} {pane[entries]} is not the printout's {printed}")
    if not pane["claim"]:
        problems.append("the pane does not say it is the unedited output")
    return problems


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
        "an input line changed": ("cisco__junos", "hostname access-sw-01", "hostname access-sw-02"),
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
        "an advisory changed": ("fortigate__mikrotik", "port 'internal2'", "port 'internal3'"),
        "the advisories left out": ("fortigate__mikrotik", '<p class="advisory">', '<p class="note">'),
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
