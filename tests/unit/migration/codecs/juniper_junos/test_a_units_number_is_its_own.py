"""A Junos routed unit is its VLAN's, whatever the unit's number.

``set vlans tenant l3-interface irb.5`` makes unit 5 the interface of
the VLAN ``tenant``.  The number of the unit is the operator's to pick:
Juniper calls it arbitrary, and one that matches the VLAN's a
convention.  Up to 0.8.2 the parser took the unit's number for the
VLAN's: with ``vlan-id 101`` the address of ``irb.5`` was VLAN 5's on
every target -- a second VLAN, number 5, of the same name -- in a job
that could say ``completed``.  Every committed input numbers its units
as its VLANs, so no check that reads those could show it.

Every text here is written by hand, and what each target is given is
read as TEXT, in its own form, beside the target's own parser.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

ADDRESS = "192.0.2.1"
JUNOS = get_codec("juniper_junos")

#: VLAN 101, whose interface is unit 5.
UNIT_5 = """\
set system host-name leaf1
set vlans tenant vlan-id 101
set vlans tenant l3-interface irb.5
set interfaces irb unit 5 family inet address 192.0.2.1/24
"""

#: The same unit with more than a VLAN record holds.
MORE = 'set interfaces irb unit 5 description "tenant gateway"\n'


def _run(target: str, text: str) -> MigrationJob:
    return run_plan_with_checked_names(JUNOS, get_codec(target), text, port_rename_map={})


def _on(tree: CanonicalIntent, address: str) -> list[str]:
    """Where *tree* holds *address*: ``vlan <id>`` or an interface."""
    return [
        *(f"vlan {v.id}" for v in tree.vlans if any(a.ip == address for a in v.ipv4_addresses)),
        *(i.name for i in tree.interfaces if any(a.ip == address for a in i.ipv4_addresses)),
    ]


# ---------------------------------------------------------------------------
# The tree
# ---------------------------------------------------------------------------


def test_the_address_is_the_vlans() -> None:
    tree = JUNOS.parse(UNIT_5)
    assert [(v.id, v.name) for v in tree.vlans] == [(101, "tenant")]
    assert _on(tree, ADDRESS) == ["vlan 101"]
    assert tree.interfaces == []
    (row,) = tree.dropped_tier3_sections
    assert row.startswith("interfaces irb.5 -> irb.101: a routed unit goes by the number of the VLAN")


def test_a_unit_that_states_more_is_an_interface_of_the_vlans_number() -> None:
    tree = JUNOS.parse(UNIT_5 + MORE)
    assert [(v.id, v.name) for v in tree.vlans] == [(101, "tenant")]
    assert _on(tree, ADDRESS) == ["irb.101"]
    assert [i.description for i in tree.interfaces] == ["tenant gateway"]


@pytest.mark.parametrize("more", ["", MORE], ids=["folded", "a-record-of-its-own"])
def test_a_unit_of_its_vlans_number_is_as_it_was(more: str) -> None:
    """No row, and the tree of the unit numbered as its VLAN is the tree
    of the one that is not, but for that row."""
    same = JUNOS.parse((UNIT_5 + more).replace("irb.5", "irb.101").replace("unit 5", "unit 101"))
    assert same.dropped_tier3_sections == []
    other = JUNOS.parse(UNIT_5 + more)
    other.dropped_tier3_sections = []
    assert other == same


def test_the_order_of_the_lines_does_not_matter() -> None:
    lines = (UNIT_5 + MORE).splitlines(keepends=True)
    assert JUNOS.parse("".join(reversed(lines))) == JUNOS.parse(UNIT_5 + MORE)


def test_the_form_with_braces_is_read_the_same() -> None:
    text = """\
system {
    host-name leaf1;
}
interfaces {
    irb {
        unit 5 {
            description "tenant gateway";
            family inet {
                address 192.0.2.1/24;
            }
        }
    }
}
vlans {
    tenant {
        vlan-id 101;
        l3-interface irb.5;
    }
}
"""
    assert JUNOS.parse(text) == JUNOS.parse(UNIT_5 + MORE)


def test_two_units_that_change_places() -> None:
    tree = JUNOS.parse(
        "set vlans a vlan-id 10\nset vlans a l3-interface irb.20\n"
        "set vlans b vlan-id 20\nset vlans b l3-interface irb.10\n"
        "set interfaces irb unit 20 family inet address 192.0.2.1/25\n"
        "set interfaces irb unit 20 description fakeA\n"
        "set interfaces irb unit 10 family inet address 192.0.2.129/25\n"
        "set interfaces irb unit 10 description fakeB\n",
    )
    assert _on(tree, "192.0.2.1") == ["irb.10"]
    assert _on(tree, "192.0.2.129") == ["irb.20"]
    assert [(i.name, i.description) for i in tree.interfaces] == [("irb.10", "fakeA"), ("irb.20", "fakeB")]


def test_what_names_the_unit_goes_with_it() -> None:
    """A routing instance, a route's next hop, a tracked interface with
    its cost, a DHCP group: each names VLAN 101's interface after it."""
    tree = JUNOS.parse(UNIT_5 + MORE + """\
set routing-instances fakeVrf instance-type vrf
set routing-instances fakeVrf interface irb.5
set routing-options static route 203.0.113.0/24 next-hop irb.5
set interfaces ge-0/0/1 unit 0 family inet address 198.51.100.2/24 vrrp-group 1 virtual-address 198.51.100.1
set interfaces ge-0/0/1 unit 0 family inet address 198.51.100.2/24 vrrp-group 1 track interface irb.5 priority-cost 20
set access address-assignment pool fakePool family inet network 192.0.2.0/24
set access address-assignment pool fakePool family inet range r low 192.0.2.100
set access address-assignment pool fakePool family inet range r high 192.0.2.150
set system services dhcp-local-server group fakePool interface irb.5
""")
    unit = next(i for i in tree.interfaces if i.name == "irb.101")
    assert unit.vrf == "fakeVrf"
    (route,) = tree.static_routes
    assert "irb.101" in (route.interface, route.gateway)
    (group,) = next(i for i in tree.interfaces if i.name == "ge-0/0/1").vrrp_groups
    assert (group.track_interfaces, group.track_decrements) == (["irb.101"], {"irb.101": 20})
    (pool,) = tree.dhcp_servers
    assert pool.interface == "irb.101"
    assert "irb.5" not in tree.model_dump_json(exclude={"dropped_tier3_sections"})


def test_a_groups_body_has_the_units_number_too() -> None:
    """A group's body is written back, and with the unit's own number in it
    the address would be on two units."""
    text = "".join(
        f"set groups fakeGroup {line[len('set '):]}\n" for line in UNIT_5.splitlines()
    ) + "set apply-groups fakeGroup\n"
    tree = JUNOS.parse(text)
    assert _on(tree, ADDRESS) == ["vlan 101"]
    output = JUNOS.render(tree)
    assert {line for line in output.splitlines() if ADDRESS in line} == {
        f"set interfaces irb unit 101 family inet address {ADDRESS}/24",
        f"set groups fakeGroup interfaces irb unit 101 family inet address {ADDRESS}/24",
    }
    assert "irb.5" not in output
    assert "unit 5 " not in output


def test_unit_0_is_a_unit_too() -> None:
    """The tree holds it as the device's own record, ``irb``."""
    text = (UNIT_5 + MORE).replace("irb.5", "irb.0").replace("unit 5", "unit 0")
    tree = JUNOS.parse(text)
    assert _on(tree, ADDRESS) == ["irb.101"]
    assert [i.name for i in tree.interfaces] == ["irb.101"]


@pytest.mark.parametrize("unit", [0, 5000, 16384])
@pytest.mark.parametrize("number", ["", "set vlans fakeV vlan-id none\n"], ids=["not-stated", "none"])
def test_a_unit_that_is_no_vlans_number_makes_no_vlan(unit: int, number: str) -> None:
    """A VLAN with no number took the number of the unit it names, and
    one of 0 or above 4094 failed the whole config."""
    tree = JUNOS.parse(
        f"set system host-name leaf1\n{number}set vlans fakeV l3-interface irb.{unit}\n"
        f"set interfaces irb unit {unit} family inet address 192.0.2.1/24\n",
    )
    assert tree.hostname == "leaf1"
    assert tree.vlans == []
    assert [row for row in tree.dropped_tier3_sections if row.startswith("vlans fakeV: no number")]


# ---------------------------------------------------------------------------
# A number that is taken
# ---------------------------------------------------------------------------

LEFT_OUT = ": the unit has the number of a VLAN whose `l3-interface` is another unit"
HOLDS = "the job is partial for this"


def test_a_unit_in_no_vlan_gives_the_number_up() -> None:
    """Unit 101 is in no VLAN, so it carries no frame; VLAN 101's
    interface is unit 5.  Unit 101 is left out and said, with the route
    through it, and its address is on nothing."""
    tree = JUNOS.parse(
        UNIT_5 + MORE
        + "set interfaces irb unit 101 family inet address 198.51.100.1/24\n"
        "set routing-options static route 203.0.113.0/24 next-hop irb.101\n",
    )
    assert _on(tree, ADDRESS) == ["irb.101"]
    assert _on(tree, "198.51.100.1") == []
    assert tree.static_routes == []
    (row,) = [r for r in tree.dropped_tier3_sections if r.startswith("interfaces irb.101" + LEFT_OUT)]
    assert not row.endswith(HOLDS)


def test_a_vlan_with_no_number_takes_no_other_vlans() -> None:
    """``overlay`` has no number and names unit 101; VLAN 101 is
    another VLAN, and the address was put on it."""
    tree = JUNOS.parse(
        "set vlans tenant vlan-id 101\nset vlans overlay vlan-id none\n"
        "set vlans overlay l3-interface irb.101\n"
        "set interfaces irb unit 101 family inet address 192.0.2.1/24\n",
    )
    assert _on(tree, ADDRESS) == []
    assert [(v.id, v.name) for v in tree.vlans] == [(101, "tenant")]
    rows = tree.dropped_tier3_sections
    (row,) = [r for r in rows if r.startswith("interfaces irb.101" + LEFT_OUT)]
    assert row.endswith(HOLDS)
    assert [row for row in rows if row.startswith("vlans overlay: no number")]


def test_two_vlans_of_one_number() -> None:
    """The tree has one VLAN 101, with the first one's unit; the other
    unit's address is missing, so its row holds the job."""
    tree = JUNOS.parse(
        UNIT_5 + "set vlans second vlan-id 101\nset vlans second l3-interface irb.6\n"
        "set interfaces irb unit 6 family inet address 198.51.100.1/24\n",
    )
    assert _on(tree, ADDRESS) == ["vlan 101"]
    assert _on(tree, "198.51.100.1") == []
    (row,) = [r for r in tree.dropped_tier3_sections if r.startswith("interfaces irb.6: ")]
    assert "the unit's VLAN has the number of another VLAN" in row
    assert row.endswith(HOLDS)


def test_a_unit_no_vlan_names_keeps_its_number() -> None:
    """Where nothing takes it, as before."""
    tree = JUNOS.parse(UNIT_5 + "set interfaces irb unit 7 family inet address 198.51.100.1/24\n")
    assert _on(tree, "198.51.100.1") == ["irb.7"]


def test_many_units_are_one_row() -> None:
    text = "".join(
        f"set vlans v{n} vlan-id {n}\nset vlans v{n} l3-interface irb.{n + 2000}\n"
        f"set interfaces irb unit {n + 2000} family inet address 10.{n // 200}.{n % 200}.1/24\n"
        for n in range(1, 401)
    )
    tree = JUNOS.parse(text)
    assert len(tree.vlans) == 400
    assert all(len(v.ipv4_addresses) == 1 for v in tree.vlans)
    (row,) = tree.dropped_tier3_sections
    assert row.startswith("interfaces irb.2001 -> irb.1, ") and " more: " in row
    assert len(row) < 400


# ---------------------------------------------------------------------------
# The older grammar's ``vlan.<unit>``
# ---------------------------------------------------------------------------

OLDER = (UNIT_5 + MORE).replace("irb", "vlan")


def test_the_older_device_goes_by_its_vlan_too() -> None:
    """``set vlans <name> l3-interface vlan.<unit>``, the form before
    ``irb``: read by nothing, so the interface went by its unit."""
    tree = JUNOS.parse(OLDER)
    assert _on(tree, ADDRESS) == ["vlan.101"]
    output = JUNOS.render(tree).splitlines()
    assert "set vlans tenant l3-interface vlan.101" in output
    assert "set interfaces vlan unit 101 family inet address 192.0.2.1/24" in output
    again = JUNOS.parse("\n".join(output) + "\n")
    assert _on(again, ADDRESS) == ["vlan.101"]
    assert again.dropped_tier3_sections == []


# ---------------------------------------------------------------------------
# Every target
# ---------------------------------------------------------------------------

#: The line that opens VLAN 101's interface, by target, as its platform
#: prints it.  A target that is not here has no such line that says the
#: VLAN: the address is asked of its parser alone.
OPENS: dict[str, str] = {
    "arista_eos": "interface Vlan101",
    "aruba_aoscx": "interface vlan 101",
    "aruba_aoss": "vlan 101",
    "cisco_iosxe_cli": "interface Vlan101",
    "cisco_nxos": "interface Vlan101",
    "dell_os10": "interface vlan101",
    "juniper_junos": "set vlans tenant l3-interface irb.101",
}


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("text", [UNIT_5, UNIT_5 + MORE, OLDER], ids=["folded", "more", "older-device"])
def test_each_target_has_the_address_on_vlan_101(target: str, text: str) -> None:
    """The output has the address, on VLAN 101's interface, and VLAN 5
    in no line."""
    job = _run(target, text)
    output = job.rendered or ""
    commands = [
        line for line in output.splitlines() if not line.lstrip().startswith(("!", "/*"))
    ]
    if not any(ADDRESS in line for line in commands):
        # Only a target with no form for a VLAN's interface leaves it out;
        # IOS XR and VyOS name it, and its VLAN, in a comment line.
        assert target not in OPENS, output
        assert "vlan 5:" not in output and "VLAN 5;" not in output
        return
    assert "Vlan5" not in output and "vlan5" not in output and "irb.5" not in output
    opens = OPENS.get(target)
    if opens is not None:
        if text == OLDER and target == "juniper_junos":
            opens = opens.replace("irb", "vlan")
        assert opens in [line.strip() for line in output.splitlines()], output
    tree = get_codec(target).parse(output)
    assert not [v.id for v in tree.vlans if v.id == 5]
    where = _on(tree, ADDRESS)
    assert where, output
    assert not [w for w in where if w.rstrip().endswith((" 5", ".5"))], where


def test_the_check_sees_the_defect(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the pass taken out, the address is VLAN 5's again."""
    from netcanon.migration.codecs.juniper_junos import parse as jp

    monkeypatch.setattr(jp, "_units_by_their_vlans_number", lambda *_args: [])
    tree = JUNOS.parse(UNIT_5)
    assert _on(tree, ADDRESS) == ["vlan 5"]
    assert "interface Vlan5" in (_run("arista_eos", UNIT_5).rendered or "")
