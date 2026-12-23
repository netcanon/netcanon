"""An OPNsense ``<vlan>`` with no ``<vlanif>`` is said: its parent is not translated.

OPNsense makes the device a ``<vlan>`` names in ``<vlanif>``; a
``<vlan>`` that names none is a VLAN with nothing on it, and the parser
keeps it so, without the port its ``<if>`` names.  A target that writes
such a VLAN as an interface gives it a parent and a name of its own --
FortiOS ``edit "vlan20"`` on the port it chose, RouterOS
``name=vlan20`` on a bridge, OPNsense the device of a port it chose --
and nothing in the output or the job said that the parent the source
states was not the one written.

The parser now says it, in one row that names the VLAN and the ``<if>``
it states, so the job carries it onto every target.  A ``<vlan>`` that
names its device is as it was: on the port its ``<if>`` names, and no
row.  The rows and lines it is held to are typed here.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_ROW = (
    "<vlans><vlan> with no <vlanif> (VLAN 20, on igb2): OPNsense makes no "
    "device for it -- the VLAN is kept with nothing on it, and its parent "
    "is not translated"
)


def _config(device: str = "", parent: str = "igb2") -> str:
    vlanif = f"<vlanif>{device}</vlanif>" if device else ""
    on = f"<if>{parent}</if>" if parent else ""
    return f"""<?xml version="1.0"?>
<opnsense>
  <system><hostname>fw</hostname></system>
  <interfaces>
    <wan><if>igb0</if><descr>WAN</descr><enable>1</enable><ipaddr>203.0.113.2</ipaddr><subnet>30</subnet></wan>
    <lan><if>igb1</if><descr>LAN</descr><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>26</subnet></lan>
    <opt1><if>igb2</if><descr>DMZ</descr><enable>1</enable><ipaddr>192.0.2.65</ipaddr><subnet>26</subnet></opt1>
  </interfaces>
  <vlans version="1.0.0">
    <vlan uuid="fakeuuid-0001">{on}<tag>20</tag><pcp>0</pcp><proto/><descr>Guest</descr>{vlanif}</vlan>
  </vlans>
</opnsense>
"""


def _job(target: str, text: str):
    return run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), text, port_rename_map={},
    )


def _rows_of_the_vlan(rows: list[str]) -> list[str]:
    return [row for row in rows if row.startswith("<vlans><vlan>")]


class TestTheParser:
    def test_the_vlan_is_kept_and_its_parent_is_said(self) -> None:
        tree = get_codec("opnsense").parse(_config())
        assert [(v.id, v.description) for v in tree.vlans] == [(20, "Guest")]
        assert sorted(i.name for i in tree.interfaces) == ["igb0", "igb1", "igb2"]
        assert not any(i.vlan_parent for i in tree.interfaces)
        assert _rows_of_the_vlan(tree.dropped_tier3_sections) == [_ROW]

    def test_a_vlan_that_states_no_parent_says_so(self) -> None:
        tree = get_codec("opnsense").parse(_config(parent=""))
        assert _rows_of_the_vlan(tree.dropped_tier3_sections) == [
            "<vlans><vlan> with no <vlanif> (VLAN 20, on no <if>): OPNsense "
            "makes no device for it -- the VLAN is kept with nothing on it, "
            "and its parent is not translated"
        ]

    def test_the_row_is_a_section_not_a_statement_left_out(self) -> None:
        """The VLAN is in the tree; what is not translated is its parent.

        A left-out row says a statement was left out, and a text that
        is all such rows is not ``completed``: this one is neither.
        """
        assert not is_left_out_row(_ROW)

    def test_a_vlan_that_names_its_device_has_no_row(self) -> None:
        tree = get_codec("opnsense").parse(_config(device="vlan01"))
        assert _rows_of_the_vlan(tree.dropped_tier3_sections) == []
        assert {i.name: i.vlan_parent for i in tree.interfaces}["vlan01"] == "igb2"


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_every_job_carries_the_row(target: str) -> None:
    job = _job(target, _config())
    assert _rows_of_the_vlan(job.dropped_tier3_sections) == [_ROW]


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_no_job_of_a_vlan_that_names_its_device_carries_it(target: str) -> None:
    job = _job(target, _config(device="vlan01"))
    assert _rows_of_the_vlan(job.dropped_tier3_sections) == []


class TestFortiOSAndRouterOS:
    """The two targets that write the VLAN under a name of their own."""

    def test_fortios_writes_the_vlan_and_the_job_says_its_parent(self) -> None:
        job = _job("fortigate_cli", _config())
        assert any(line.strip() == "set vlanid 20" for line in job.rendered.splitlines())
        assert _rows_of_the_vlan(job.dropped_tier3_sections) == [_ROW]

    def test_routeros_writes_the_vlan_and_the_job_says_its_parent(self) -> None:
        job = _job("mikrotik_routeros", _config())
        assert any(
            line.startswith("add ") and "vlan-id=20" in line.split()
            for line in job.rendered.splitlines()
        )
        assert _rows_of_the_vlan(job.dropped_tier3_sections) == [_ROW]

    def test_fortios_writes_a_named_device_on_the_port_its_if_names(self) -> None:
        lines = [line.strip() for line in _job("fortigate_cli", _config(device="vlan01")).rendered.splitlines()]
        at = lines.index('edit "port2.20"')
        assert lines[at:at + 6] == [
            'edit "port2.20"', 'set alias "Guest"', "set type vlan",
            "set vlanid 20", 'set interface "port2"', "set status up",
        ]

    def test_routeros_writes_a_named_device_on_the_port_its_if_names(self) -> None:
        lines = _job("mikrotik_routeros", _config(device="vlan01")).rendered.splitlines()
        assert 'add comment="Guest" interface=ether2 name=ether2.20 vlan-id=20' in lines
