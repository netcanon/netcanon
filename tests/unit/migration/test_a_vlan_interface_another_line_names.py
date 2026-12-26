"""A Junos VLAN's interface that another statement names keeps a record
of its own, so that the statement and the interface have one name in the
output, with a VLAN map and without.

An ``irb.N`` with an address and nothing else is held on its VLAN's
record.  A static route, a DHCP group, a VTEP or a VRRP group that names
the unit then named an interface the tree did not have: nothing gave the
name the target's form, and nothing moved it with the VLAN.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_JUNOS = "juniper_junos"
_TARGETS = sorted(c if isinstance(c, str) else c.name for c in list_public_codecs())
_ITS = "198.51.100.1"

_UNIT = (
    "set vlans users vlan-id 20\n"
    "set vlans users l3-interface irb.20\n"
    f"set interfaces irb unit 20 family inet address {_ITS}/24\n"
)
_ROUTE = "set routing-options static route 192.0.2.0/24 next-hop irb.20\n"
_IN_AN_INSTANCE = (
    "set routing-instances R instance-type virtual-router\n"
    "set routing-instances R routing-options static route 192.0.2.0/24 next-hop irb.20\n"
)
_IN_A_GROUP = f"{_ROUTE.replace('set ', 'set groups G ')}set apply-groups G\n"
_DHCP = (
    "set system services dhcp-local-server group g interface irb.20\n"
    "set access address-assignment pool g family inet network 198.51.100.0/24\n"
    "set access address-assignment pool g family inet range r low 198.51.100.10\n"
    "set access address-assignment pool g family inet range r high 198.51.100.20\n"
)
_ON_A_PORT = "set interfaces ge-0/0/1 unit 0 family inet address 203.0.113.2/24"
_TRACKED = (
    f"{_ON_A_PORT} vrrp-group 1 virtual-address 203.0.113.1\n"
    f"{_ON_A_PORT} vrrp-group 1 track interface irb.20 priority-cost 20\n"
)
_VTEP = (
    "set vlans users vxlan vni 10020\n"
    "set switch-options vtep-source-interface irb.20\n"
)

#: Each statement that names the unit, ahead of it and after it.
_USES = {
    "route": _UNIT + _ROUTE,
    "route-first": _ROUTE + _UNIT,
    "route-in-an-instance": _UNIT + _IN_AN_INSTANCE,
    "instance-first": _IN_AN_INSTANCE + _UNIT,
    "route-in-a-group": _UNIT + _IN_A_GROUP,
    "group-first": _IN_A_GROUP + _UNIT,
    "dhcp": _UNIT + _DHCP,
    "dhcp-first": _DHCP + _UNIT,
    "tracked": _UNIT + _TRACKED,
    "tracked-first": _TRACKED + _UNIT,
    "vtep": _UNIT + _VTEP,
    "vtep-first": _VTEP + _UNIT,
}

#: The line each target that holds the route writes for it, typed by hand.
_ROUTE_LINE = {
    "arista_eos": "ip route 192.0.2.0/24 Vlan{n}",
    "aruba_aoscx": "ip route 192.0.2.0/24 vlan {n}",
    "aruba_aoss": "ip route 192.0.2.0/24 vlan {n}",
    "cisco_iosxe_cli": "ip route 192.0.2.0 255.255.255.0 Vlan{n}",
    "cisco_nxos": "ip route 192.0.2.0/24 Vlan{n}",
    "dell_os10": "ip route 192.0.2.0/24 interface vlan {n}",
    "fortigate_cli": 'set device "vlan{n}"',
    "juniper_junos": "set routing-options static route 192.0.2.0/24 next-hop irb.{n}",
    "mikrotik_routeros": "add dst-address=192.0.2.0/24 gateway=vlan{n}",
}
#: No name for a VLAN's interface.
_NO_NAME = {"cisco_iosxr", "vyos"}


def _job(
    target: str, text: str, vlans: dict[int, int | None] | None = None,
) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(_JUNOS), get_codec(target), text,
        port_rename_map={}, vlan_rename_map=vlans,
    )


def _holders(job: MigrationJob, target: str, address: str = _ITS) -> list[str]:
    return [
        iface.name for iface in get_codec(target).parse(job.rendered).interfaces
        for a in iface.ipv4_addresses if a.ip == address
    ]


def test_every_target_is_in_one_of_the_two_tables_or_named() -> None:
    # OPNsense says a route out of an interface in a comment, and the
    # NETCONF codec writes no route.
    assert set(_TARGETS) == set(_ROUTE_LINE) | _NO_NAME | {"opnsense", "cisco_iosxe"}


@pytest.mark.parametrize("use", _USES)
def test_the_tree_has_a_record_for_the_name(use: str) -> None:
    tree = get_codec(_JUNOS).parse(_USES[use])
    [record] = [iface for iface in tree.interfaces if iface.name == "irb.20"]
    assert [a.ip for a in record.ipv4_addresses] == [_ITS]


def test_a_unit_nothing_names_is_held_on_its_vlan() -> None:
    for more in ("", _ROUTE.replace("irb.20", "198.51.100.9")):
        tree = get_codec(_JUNOS).parse(_UNIT + more)
        assert [iface.name for iface in tree.interfaces] == []
        assert [a.ip for a in tree.vlans[0].ipv4_addresses] == [_ITS]


@pytest.mark.parametrize("vlans", [None, {20: 40}], ids=["no-map", "map"])
@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("use", _USES)
def test_the_address_is_there_once_and_no_old_name_is(
    use: str, target: str, vlans: dict[int, int | None] | None,
) -> None:
    job = _job(target, _USES[use], vlans)
    if target in _NO_NAME:
        assert _holders(job, target) == []
        [said] = [line for line in job.rendered.splitlines() if _ITS in line]
        assert "VLAN interface irb.20 " in said and "left out: " in said
        assert job.status is MigrationJobStatus.partial
        return
    [holder] = _holders(job, target)
    assert holder.endswith("20" if vlans is None else "40")
    if target != _JUNOS:
        assert "irb." not in job.rendered
    elif vlans:
        assert "irb.20" not in job.rendered and "unit 20" not in job.rendered


@pytest.mark.parametrize("vlans", [None, {20: 40}], ids=["no-map", "map"])
@pytest.mark.parametrize("target", _ROUTE_LINE)
@pytest.mark.parametrize("use", ["route", "route-first", "route-in-a-group", "group-first"])
def test_the_route_names_the_interface_the_output_has(
    use: str, target: str, vlans: dict[int, int | None] | None,
) -> None:
    job = _job(target, _USES[use], vlans)
    line = _ROUTE_LINE[target].format(n=40 if vlans else 20)
    assert [x.strip() for x in job.rendered.splitlines()].count(line) == 1, job.rendered


@pytest.mark.parametrize("target", sorted(_NO_NAME))
def test_a_target_with_no_name_for_it_says_the_route(target: str) -> None:
    job = _job(target, _USES["route"])
    assert not any(
        "192.0.2.0/24" in line for line in job.rendered.splitlines()
        if "review" not in line
    )
    assert any("192.0.2.0/24" in line for line in job.warnings)


def test_aoss_says_a_route_out_of_an_interface_as_its_matrix_does() -> None:
    """The line was right before, in a job that said nothing: the route
    named an interface no record had, so the path was not seen."""
    job = _job("aruba_aoss", _USES["route"])
    assert job.status is MigrationJobStatus.partial
    assert "/routing/static-route/interface" in [
        p.path for p in (*job.validation.unsupported_paths, *job.validation.lossy_paths)
    ]


@pytest.mark.parametrize("target", ["arista_eos", "cisco_iosxe_cli", "aruba_aoss"])
def test_a_pool_moves_with_its_interface(target: str) -> None:
    """With a map the output had a comment line instead of the pool's
    interface, since the pool was on the old number."""
    job = _job(target, _USES["dhcp"], {20: 40})
    assert job.status is MigrationJobStatus.completed
    assert "review" not in job.rendered


# --- What else can happen to the VLAN ---------------------------------------


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("use", ["route", "dhcp", "tracked"])
def test_a_dropped_vlan_takes_its_interface_and_says_so(use: str, target: str) -> None:
    job = _job(target, _USES[use], {20: None})
    assert _ITS not in job.rendered and "irb.20" not in job.rendered
    [said] = [line for line in job.warnings if _ITS in line]
    assert said.startswith("vlan_rename: SVI interface ")
    assert said.endswith(f" removed because VLAN 20 was dropped, and with it {_ITS}/24")


@pytest.mark.parametrize("target", [t for t in _TARGETS if t not in _NO_NAME])
def test_two_vlans_made_one_keep_both_addresses(target: str) -> None:
    other = _UNIT.replace("20", "30").replace("users", "lab").replace(_ITS, "203.0.113.9")
    job = _job(target, _USES["route"] + other, {20: 30})
    [there] = set(_holders(job, target, "203.0.113.9"))
    assert there.endswith("30") and "irb.20" not in job.rendered
    if target == "opnsense":
        # A zone has one IPv4 address, and the report says so.
        assert _holders(job, target) == []
        assert any("secondary-ip" in p.path for p in job.validation.unsupported_paths)
    else:
        assert set(_holders(job, target)) == {there}


def test_a_unit_with_another_number_goes_by_its_vlans() -> None:
    text = (
        "set vlans users vlan-id 101\nset vlans users l3-interface irb.5\n"
        f"set interfaces irb unit 5 family inet address {_ITS}/24\n"
        + _ROUTE.replace("irb.20", "irb.5")
    )
    for vlans, number in ((None, 101), ({101: 40}, 40)):
        job = _job("cisco_nxos", text, vlans)
        assert _holders(job, "cisco_nxos") == [f"Vlan{number}"]
        assert f"ip route 192.0.2.0/24 Vlan{number}\n" in job.rendered


# --- The older device, ``vlan.<N>`` -----------------------------------------


def _older(text: str) -> str:
    return text.replace("irb.", "vlan.").replace("interfaces irb ", "interfaces vlan ")


@pytest.mark.parametrize("use", ["route", "route-first", "dhcp", "tracked", "vtep"])
def test_a_vlan_and_its_older_unit_have_one_number(use: str) -> None:
    job = _job(_JUNOS, _older(_USES[use]), {20: 40})
    lines = job.rendered.splitlines()
    assert "set vlans users vlan-id 40" in lines
    assert "set vlans users l3-interface vlan.40" in lines
    assert f"set interfaces vlan unit 40 family inet address {_ITS}/24" in lines
    assert "vlan.20" not in job.rendered and "vlan unit 20" not in job.rendered


def test_two_older_units_swap() -> None:
    other = _UNIT.replace("20", "30").replace("users", "lab").replace(_ITS, "203.0.113.9")
    lines = _job(_JUNOS, _older(_USES["route"] + other), {20: 30, 30: 20}).rendered.splitlines()
    for line in (
        "set vlans users l3-interface vlan.30", "set vlans lab l3-interface vlan.20",
        f"set interfaces vlan unit 30 family inet address {_ITS}/24",
        "set interfaces vlan unit 20 family inet address 203.0.113.9/24",
        "set routing-options static route 192.0.2.0/24 next-hop vlan.30",
    ):
        assert line in lines, line


def test_a_dropped_vlan_takes_its_older_unit_and_the_route() -> None:
    job = _job(_JUNOS, _older(_USES["route"]), {20: None})
    assert _ITS not in job.rendered and "192.0.2.0/24" not in job.rendered
    assert any("'vlan.20' removed" in line and _ITS in line for line in job.warnings)
    assert job.status is MigrationJobStatus.partial


def test_two_older_vlans_made_one_have_one_unit() -> None:
    other = _UNIT.replace("20", "30").replace("users", "lab").replace(_ITS, "203.0.113.9")
    job = _job(_JUNOS, _older(_USES["route"] + other), {20: 30})
    assert set(_holders(job, _JUNOS)) == set(_holders(job, _JUNOS, "203.0.113.9")) == {"vlan.30"}
    assert "vlan.20" not in job.rendered


# --- FortiOS states whether an interface is up ------------------------------


@pytest.mark.parametrize(("more", "status"), [("", "up"), ("disable", "down")])
def test_a_unit_that_is_off_does_not_come_out_up(more: str, status: str) -> None:
    off = f"set interfaces irb unit 20 {more}\n" if more else ""
    job = _job("fortigate_cli", _USES["route"] + off, {20: 40})
    _before, stanza = job.rendered.split('edit "vlan40"\n', 1)
    stanza = stanza.split("next\n", 1)[0]
    assert f"set status {status}\n" in stanza and stanza.count("set status ") == 1
