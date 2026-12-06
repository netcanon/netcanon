"""An AOS-S VRRP group runs only on a switch that enables VRRP.

HPE's AOS-S 16.08 Multicast and Routing Guide enables VRRP on each
router with ``router vrrp ipv4 enable`` before a VLAN's ``vrrp vrid``,
a 16.11 printout holds it as the context ``router vrrp`` / ``ipv4
enable`` / ``exit``, and ``router vrrp`` alone does not run VRRP (a
report from a 15.17 switch on HPE's community).  The parser read none
of it: a group of a switch that runs no VRRP was translated as running
onto every target.  And the renderer wrote ``router vrrp`` alone, so no
group of an AOS-S output ran.  Both in jobs that said ``completed``.

Held here: each form of the context, read; a group of a switch that
does not run VRRP for IPv4 left out, in a left-out row, onto every
public codec; the AOS-S output read by a reader of its own and by the
parser.  Each check is handed the defect it is for, and fails.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.aruba_aoss import parse as aoss_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSS = "aruba_aoss"

_VLAN = (
    'vlan 10\n   name "v10"\n   untagged 1\n   ip address 192.0.2.2 255.255.255.0\n'
    "   vrrp vrid 1\n      virtual-ip-address 192.0.2.1\n      priority 200\n"
    "      enable\n      exit\n   exit\n"
)

#: Each form of the switch's VRRP context, and whether the switch runs
#: the group, typed by hand.
FORMS = {
    "printed": ('hostname "sw"\nrouter vrrp\n   ipv4 enable\n   exit\n' + _VLAN, True),
    "one line": ('hostname "sw"\nrouter vrrp ipv4 enable\n' + _VLAN, True),
    "after the vlan": ('hostname "sw"\n' + _VLAN + "router vrrp\n   ipv4 enable\n   exit\n", True),
    "no indentation": (
        'hostname "sw"\nrouter vrrp\nipv4 enable\nexit\n'
        + "\n".join(line.strip() for line in _VLAN.splitlines()) + "\n",
        True,
    ),
    "no exit": ('hostname "sw"\nrouter vrrp\n   ipv4 enable\n' + _VLAN, True),
    "alone": ('hostname "sw"\nrouter vrrp\n' + _VLAN, False),
    "empty": ('hostname "sw"\nrouter vrrp\n   exit\n' + _VLAN, False),
    "none": ('hostname "sw"\n' + _VLAN, False),
    "ipv6 only": ('hostname "sw"\nrouter vrrp\n   ipv6 enable\n   exit\n' + _VLAN, False),
    "taken back": (
        'hostname "sw"\nrouter vrrp\n   ipv4 enable\n   no ipv4 enable\n   exit\n' + _VLAN,
        False,
    ),
}

_GROUP = "vlan 10 vrrp vrid 1"


def _check_form(name: str) -> None:
    text, runs = FORMS[name]
    tree = get_codec(AOSS).parse(text)
    groups = [(i.name, g.group_id) for i in tree.interfaces for g in i.vrrp_groups]
    rows = [str(row) for row in tree.dropped_tier3_sections]
    left_out = [row for row in rows if is_left_out_row(row) and _GROUP in row]
    # The VLAN keeps its address either way.
    assert [i.name for i in tree.interfaces if i.ipv4_addresses] == ["Vlan10"], name
    if runs:
        assert groups == [("Vlan10", 1)], name
        assert not left_out, name
    else:
        assert groups == [], name
        assert len(left_out) == 1 and "ipv4 enable" in left_out[0], name
        # Not said as translated as well.
        assert not any("translated as running" in row for row in rows), name


@pytest.mark.parametrize("name", sorted(FORMS))
def test_each_form(name: str) -> None:
    _check_form(name)


def test_the_form_check_fails_without_the_read(monkeypatch) -> None:
    monkeypatch.setattr(aoss_parse, "_VRRP_IPV4_ENABLE_RE", re.compile(r"(?!)"))
    with pytest.raises(AssertionError):
        _check_form("printed")


def test_the_form_check_fails_where_every_group_is_kept(monkeypatch) -> None:
    class Always(aoss_parse._RouterVrrp):
        def __init__(self, lines: list[str]) -> None:
            super().__init__(lines)
            self.on = True

    monkeypatch.setattr(aoss_parse, "_RouterVrrp", Always)
    with pytest.raises(AssertionError):
        _check_form("alone")


def test_what_else_the_context_states_is_said() -> None:
    """``nonstop`` and ``ipv6 enable`` are settings the tree does not
    hold: a row each, by its words, with no value."""
    tree = get_codec(AOSS).parse(
        'hostname "sw"\nrouter vrrp\n   ipv4 enable\n   ipv6 enable\n   nonstop\n'
        "   virtual-ip-ping\n   exit\n" + _VLAN,
    )
    rows = [str(row) for row in tree.dropped_tier3_sections if str(row).startswith("router vrrp")]
    assert [row.split(":")[0] for row in rows] == [
        "router vrrp ... ipv6", "router vrrp ... nonstop", "router vrrp ... virtual-ip-ping",
    ]
    assert [(i.name, len(i.vrrp_groups)) for i in tree.interfaces if i.vrrp_groups] == [("Vlan10", 1)]


# ---------------------------------------------------------------------------
# A switch that runs no VRRP, onto every public codec
# ---------------------------------------------------------------------------


def _check_onto(target: str, text: str) -> None:
    job = run_plan_with_checked_names(get_codec(AOSS), get_codec(target), text, port_rename_map={})
    assert job.rendered, target
    # The virtual address is in no output: no target backs it up.
    assert not re.search(r"(?<![\d.])192\.0\.2\.1(?!\d)", job.rendered), target
    assert any(is_left_out_row(str(row)) and _GROUP in str(row) for row in job.dropped_tier3_sections), target


@pytest.mark.parametrize("target", list_public_codecs())
def test_onto_every_codec_the_group_is_left_out(target: str) -> None:
    _check_onto(target, FORMS["alone"][0])


def test_the_target_check_fails_where_the_group_is_kept() -> None:
    # The same group on a switch that runs VRRP reaches EOS.
    with pytest.raises(AssertionError):
        _check_onto("arista_eos", FORMS["printed"][0])


# ---------------------------------------------------------------------------
# The AOS-S output enables what it writes
# ---------------------------------------------------------------------------

#: A VRRP group in each of three grammars.
SOURCES = {
    "aruba_aoss": FORMS["printed"][0],
    "cisco_iosxe_cli": (
        "hostname r\ninterface Vlan10\n ip address 192.0.2.2 255.255.255.0\n"
        " vrrp 1 ip 192.0.2.1\n vrrp 1 priority 200\n!\n"
    ),
    "arista_eos": (
        "hostname r\n!\nvlan 10\n!\ninterface Vlan10\n   ip address 192.0.2.2/24\n"
        "   vrrp 1 ipv4 192.0.2.1\n   vrrp 1 priority-level 200\n!\nend\n"
    ),
}


def _check_output(text: str) -> None:
    """A reader of the output's text of its own: the context
    ``router vrrp`` in column 0, ``ipv4 enable`` in its body before its
    ``exit``, ahead of the first ``vrrp vrid``; and the parser reads the
    group back."""
    lines = text.splitlines()
    assert "router vrrp" in lines
    at = lines.index("router vrrp")
    body = []
    for line in lines[at + 1:]:
        if line.strip() == "exit" or not line[:1].isspace():
            break
        body.append(line.strip())
    assert "ipv4 enable" in body
    first = next(n for n, line in enumerate(lines) if line.strip().startswith("vrrp vrid"))
    assert at < first
    tree = get_codec(AOSS).parse(text)
    assert [(g.group_id, g.virtual_ips) for i in tree.interfaces for g in i.vrrp_groups] == [
        (1, ["192.0.2.1"]),
    ]


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_onto_aoss_the_switch_runs_the_group(source: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(AOSS), SOURCES[source], port_rename_map={},
    )
    _check_output(job.rendered)


def test_the_output_check_fails_on_router_vrrp_alone() -> None:
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(AOSS), SOURCES["cisco_iosxe_cli"], port_rename_map={},
    )
    without = job.rendered.replace("router vrrp\n   ipv4 enable\n   exit\n", "router vrrp\n")
    assert without != job.rendered
    with pytest.raises(AssertionError):
        _check_output(without)
