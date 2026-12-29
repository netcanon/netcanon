"""A port that states a switchport mode or a VLAN and an address.

A port is switched or routed.  A config typed or merged by hand can state
both on one, and each target wrote what it could of the two, in jobs that
said `completed`.  Such a port has one row, which names it and what it
states, and the job is `partial`; the row says nothing about which of the
two holds, since the config does not.

The other half matters as much: no row where a platform has both side by
side on purpose, or where the port states one of them.

See also: `test_a_routed_port_keeps_no_vlan.py` is about a port that says
`no switchport`; `test_a_client_not_written_is_said.py` has the row this
one is modelled on.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, holds_the_job
from netcanon.migration.canonical.intent import CanonicalInterface, CanonicalRoutingInstance
from netcanon.migration.codecs._both_layers import (
    LEFT_OUT,
    STATED_BY_THE_PORT,
    note_what_is_no_port,
    rows_of_ports_in_both_layers,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_SAID = "a port is switched or routed"

#: A port of each source, a line that makes it an access port of VLAN 20,
#: and its address line.
_CLI = {
    "arista_eos": ("Ethernet5", " switchport access vlan 20", " ip address 192.0.2.1/24"),
    "aruba_aoscx": ("1/1/5", " no shutdown\n vlan access 20", " ip address 192.0.2.1/24"),
    "cisco_iosxe_cli": (
        "GigabitEthernet1/0/5", " switchport mode access\n switchport access vlan 20",
        " ip address 192.0.2.1 255.255.255.0",
    ),
    "cisco_nxos": (
        "Ethernet1/5", " switchport\n switchport mode access\n switchport access vlan 20",
        " ip address 192.0.2.1/24",
    ),
    "dell_os10": ("ethernet1/1/5", " switchport mode access\n switchport access vlan 20", " ip address 192.0.2.1/24"),
}


def _text(source: str, name: str, *lines: str) -> str:
    vlan = "interface vlan20\n no shutdown" if source == "dell_os10" else "vlan 20\n name V20"
    stated = "".join(f"{line}\n" for line in lines)
    return f"hostname s1\n!\n{vlan}\n!\ninterface {name}\n{stated}!\n"


def _job(source: str, target: str, text: str, ports: dict | None = None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _rows(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if _SAID in row]


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("source", sorted(_CLI))
def test_a_port_that_states_both_holds_the_job(source: str, target: str) -> None:
    name, switched, routed = _CLI[source]
    job = _job(source, target, _text(source, name, switched, routed))
    if name in job.port_drops:
        # The target has no name for it: neither of the two is written.
        assert "192.0.2.1" not in job.rendered
        assert _rows(job) == []
        return
    [row] = _rows(job)
    assert "states a switchport mode and an IPv4 address" in row
    assert holds_the_job(row)
    assert job.status.value == "partial"
    assert (
        "The source sets a port up both as a switched and as a routed port; "
        "1 row(s) of what was not translated name each."
    ) in job.error


def test_few_of_those_jobs_drop_the_port() -> None:
    """The case above asks nothing of a port the target has no name for."""
    dropped = {
        (source, target)
        for source, (name, *lines) in _CLI.items()
        for target in list_public_codecs()
        if name in _job(source, target, _text(source, name, *lines)).port_drops
    }
    assert dropped == {
        ("aruba_aoscx", "aruba_aoss"), ("cisco_nxos", "aruba_aoss"), ("dell_os10", "aruba_aoss"),
    }


@pytest.mark.parametrize("source", sorted(_CLI))
def test_a_port_that_states_one_of_them_has_no_row(source: str) -> None:
    name, switched, routed = _CLI[source]
    for lines in ((switched,), (routed,)):
        job = _job(source, "arista_eos", _text(source, name, *lines))
        assert _rows(job) == []
        assert job.status.value == "completed"


@pytest.mark.parametrize(("lines", "said"), [
    (" switchport trunk allowed vlan 10\n ip address 192.0.2.1 255.255.255.0", "a list of VLANs and an IPv4 address"),
    (" switchport voice vlan 30\n ip address 192.0.2.1 255.255.255.0", "a voice VLAN and an IPv4 address"),
    (" switchport mode trunk\n ipv6 address 2001:db8::1/64", "a switchport mode and an IPv6 address"),
    (" switchport mode access\n ip address dhcp", "a switchport mode and an IPv4 address"),
    (" switchport mode access\n ipv6 address dhcp", "a switchport mode and an IPv6 address"),
    (" vrf forwarding RED\n switchport mode access", "a switchport mode and a VRF"),
])
def test_the_row_names_what_is_stated(lines: str, said: str) -> None:
    [row] = _rows(_job("cisco_iosxe_cli", "arista_eos", _text("cisco_iosxe_cli", "GigabitEthernet1/0/5", lines)))
    assert row.startswith(f"interface Ethernet5: states {said}; ")


def test_a_lag_is_a_port_too() -> None:
    lines = (" switchport mode trunk", " ip address 192.0.2.1 255.255.255.0")
    [row] = _rows(_job("cisco_iosxe_cli", "arista_eos", _text("cisco_iosxe_cli", "Port-channel5", *lines)))
    assert row.startswith("interface Port-Channel5: ")


@pytest.mark.parametrize("name", ["Vlan20", "Loopback0", "Tunnel0", "GigabitEthernet0/0"])
def test_an_interface_that_is_no_port_has_no_row(name: str) -> None:
    """A switchport line there is not acted on, and the address is what the
    interface is for."""
    lines = [" switchport mode access", " ip address 192.0.2.1 255.255.255.0"]
    if name == "GigabitEthernet0/0":
        lines.insert(0, " vrf forwarding Mgmt-vrf")
    text = _text("cisco_iosxe_cli", name, *lines)
    [iface] = [i for i in get_codec("cisco_iosxe_cli").parse(text).interfaces if i.name == name]
    assert iface.switchport_mode == "access"
    for target in list_public_codecs():
        assert _rows(_job("cisco_iosxe_cli", target, text)) == []


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_management_port_by_the_name_the_target_gives_it(target: str) -> None:
    """The AOS-S classifier does not read `oobm`, nor OPNsense's its zone:
    what the interface is, is asked by the name the source has for it."""
    text = _text("cisco_nxos", "mgmt0", " switchport mode access", " ip address 192.0.2.1/24")
    [iface] = [i for i in get_codec("cisco_nxos").parse(text).interfaces if i.name == "mgmt0"]
    assert iface.switchport_mode == "access"
    assert _rows(_job("cisco_nxos", target, text)) == []
    assert _rows(_job("cisco_nxos", target, text, {"mgmt0": "uplink"})) == []


@pytest.mark.parametrize(("source", "text"), [
    ("cisco_iosxe_cli", _text(
        "cisco_iosxe_cli", "GigabitEthernet1/0/5.20", " encapsulation dot1Q 20",
        " ip address 192.0.2.1 255.255.255.0",
    )),
    ("cisco_iosxe_cli", _text(
        "cisco_iosxe_cli", "GigabitEthernet1/0/5", " no switchport", " switchport mode access",
        " switchport access vlan 20", " ip address 192.0.2.1 255.255.255.0",
    )),
    ("juniper_junos", (
        "set system host-name s1\nset vlans V20 vlan-id 20\n"
        "set interfaces ge-0/0/5 flexible-vlan-tagging\n"
        "set interfaces ge-0/0/5 unit 0 family ethernet-switching vlan members V20\n"
        "set interfaces ge-0/0/5 unit 30 vlan-id 30\n"
        "set interfaces ge-0/0/5 unit 30 family inet address 192.0.2.1/24\n"
    )),
    ("juniper_junos", (
        "set system host-name s1\nset vlans V20 vlan-id 20\nset vlans V20 l3-interface irb.20\n"
        "set interfaces ge-0/0/5 unit 0 family ethernet-switching vlan members V20\n"
        "set interfaces irb unit 20 family inet address 192.0.2.1/24\n"
    )),
], ids=["tagged sub-interface", "no switchport", "two units", "irb"])
def test_a_port_and_a_part_of_it_are_two_interfaces(source: str, text: str) -> None:
    assert get_codec(source).parse(text).interfaces
    assert _rows(_job(source, "arista_eos", text)) == []


def test_one_unit_of_a_junos_port_with_both_families() -> None:
    [row] = _rows(_job("juniper_junos", "arista_eos", (
        "set system host-name s1\nset vlans V20 vlan-id 20\n"
        "set interfaces ge-0/0/5 unit 0 family ethernet-switching vlan members V20\n"
        "set interfaces ge-0/0/5 unit 0 family inet address 192.0.2.1/24\n"
    )))
    assert "states a switchport mode and an IPv4 address" in row


def _in_an_instance(kind: str, *more: str) -> str:
    return "".join(f"set {line}\n" for line in (
        "system host-name s1", "vlans V20 vlan-id 20",
        "interfaces ge-0/0/5 unit 0 family ethernet-switching vlan members V20",
        f"routing-instances R instance-type {kind}", "routing-instances R interface ge-0/0/5.0", *more,
    ))


_LAYER_TWO = ["mac-vrf", "virtual-switch", "evpn", "l2vpn", "vpls"]


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
@pytest.mark.parametrize("kind", _LAYER_TWO)
def test_a_layer_two_instance_is_no_vrf(kind: str, target: str) -> None:
    text = _in_an_instance(kind)
    [port] = [i for i in get_codec("juniper_junos").parse(text).interfaces if i.switchport_mode]
    assert port.vrf == "R"
    job = _job("juniper_junos", target, text)
    assert _rows(job) == []
    if target == "juniper_junos":
        assert job.status.value == "completed"


@pytest.mark.parametrize("kind", ["vrf", "virtual-router", '""'])
def test_a_routing_table_of_its_own_is_one(kind: str) -> None:
    [row] = _rows(_job("juniper_junos", "arista_eos", _in_an_instance(kind)))
    assert "states a switchport mode and a VRF; " in row


@pytest.mark.parametrize("kind", _LAYER_TWO)
def test_an_address_counts_whatever_the_instance(kind: str) -> None:
    text = _in_an_instance(kind, "interfaces ge-0/0/5 unit 0 family inet address 192.0.2.1/24")
    [row] = _rows(_job("juniper_junos", "arista_eos", text))
    assert "states a switchport mode and an IPv4 address; " in row


def test_a_vrf_of_the_same_name_as_a_layer_two_instance() -> None:
    port = CanonicalInterface(name="Ethernet5", access_vlan=20, vrf="R")
    both = [CanonicalRoutingInstance(name="R", instance_type=kind) for kind in ("vrf", "mac-vrf")]
    assert rows_of_ports_in_both_layers([port], both[1:], "arista_eos") == []
    for instances in (both, both[::-1], []):
        assert len(rows_of_ports_in_both_layers([port], instances, "arista_eos")) == 1


#: A port with a VLAN and an address where the platform has both at once,
#: or where what the device does has not been read.
_NO_ROW = {
    "aruba_aoss": (
        'hostname "s1"\nvlan 20\n   name "V20"\n   untagged 5\n   exit\n'
        "interface 5\n   routing\n   ip address 192.0.2.1 255.255.255.0\n   exit\n"
    ),
    "cisco_iosxr": (
        "hostname s1\n!\ninterface GigabitEthernet0/0/0/5\n ipv4 address 192.0.2.1 255.255.255.0\n!\n"
        "interface GigabitEthernet0/0/0/5.20\n encapsulation dot1q 20\n ipv4 address 198.51.100.1 255.255.255.0\n!\n"
    ),
    "fortigate_cli": (
        'config system global\n    set hostname "s1"\nend\nconfig system interface\n'
        '    edit "port5"\n        set ip 192.0.2.1 255.255.255.0\n    next\n'
        '    edit "v20"\n        set ip 198.51.100.1 255.255.255.0\n        set interface "port5"\n'
        "        set vlanid 20\n    next\nend\n"
    ),
    "mikrotik_routeros": (
        "/interface bridge\nadd name=br1 vlan-filtering=yes\n"
        "/interface bridge port\nadd bridge=br1 interface=ether5 pvid=20\n"
        "/interface bridge vlan\nadd bridge=br1 untagged=ether5 vlan-ids=20\n"
        "/ip address\nadd address=192.0.2.1/24 interface=ether5\n"
    ),
    "opnsense": (
        "<opnsense><system><hostname>s1</hostname></system><interfaces>"
        "<lan><if>igb1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>"
        "<opt1><if>igb1_vlan20</if><enable>1</enable><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1>"
        "</interfaces><vlans><vlan><if>igb1</if><tag>20</tag><vlanif>igb1_vlan20</vlanif></vlan></vlans></opnsense>"
    ),
    "vyos": (
        "interfaces {\n    bridge br0 {\n        enable-vlan\n        member {\n            interface eth5 {\n"
        "                native-vlan 20\n            }\n        }\n    }\n"
        "    ethernet eth5 {\n        address 192.0.2.1/24\n    }\n}\nsystem {\n    host-name s1\n}\n"
    ),
}


@pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos", "juniper_junos"])
@pytest.mark.parametrize("source", sorted(_NO_ROW))
def test_a_source_that_is_left_out_has_no_row(source: str, target: str) -> None:
    job = _job(source, target, _NO_ROW[source])
    assert "192.0.2.1" in job.rendered
    assert _rows(job) == []


def test_every_source_is_in_the_table_or_left_out_with_its_reason() -> None:
    assert set(LEFT_OUT) | STATED_BY_THE_PORT == set(list_public_codecs())
    assert set(LEFT_OUT) & STATED_BY_THE_PORT == set()
    assert all(LEFT_OUT.values())
    # Each has a case above; the NETCONF parser reads no switched port.
    assert set(_CLI) | {"juniper_junos"} == STATED_BY_THE_PORT
    assert set(_NO_ROW) | {"cisco_iosxe"} == set(LEFT_OUT)


def _row_of(kind: str = "physical", **stated: object) -> list[str]:
    iface = CanonicalInterface(name="Ethernet5", **stated)
    note_what_is_no_port([iface], lambda name: kind)
    return rows_of_ports_in_both_layers([iface], [], "arista_eos")


@pytest.mark.parametrize(("stated", "words"), [
    ({"switchport_mode": "access", "access_vlan": 20}, "a switchport mode"),
    ({"access_vlan": 20}, "an access VLAN"),
    ({"trunk_allowed_vlans": [20]}, "a list of VLANs"),
    ({"trunk_native_vlan": 20}, "a native VLAN"),
    ({"voice_vlan": 20}, "a voice VLAN"),
])
def test_each_statement_of_a_switched_port_counts_alone(stated: dict, words: str) -> None:
    [row] = _row_of(vrf="RED", **stated)
    assert row.startswith(f"interface Ethernet5: states {words} and a VRF; ")
    assert _row_of(**stated) == []


@pytest.mark.parametrize("kind", ["svi", "loopback", "mgmt", "tunnel", "vtep"])
def test_each_kind_that_is_no_port(kind: str) -> None:
    assert _row_of(kind, vrf="RED", access_vlan=20) == []


def test_only_a_name_that_matters_is_put_to_the_classifier() -> None:
    asked: list[str] = []

    def kind_of(name: str) -> str:
        asked.append(name)
        return "physical"

    note_what_is_no_port([
        CanonicalInterface(name="Ethernet1", access_vlan=20),
        CanonicalInterface(name="Ethernet2", vrf="RED"),
        CanonicalInterface(name="Ethernet3", access_vlan=20, vrf="RED"),
    ], kind_of)
    assert asked == ["Ethernet3"]


@pytest.mark.parametrize("kind", ["physical", "breakout", "hw_aggregate", "lag", "unknown"])
def test_each_kind_that_is_one(kind: str) -> None:
    assert len(_row_of(kind, vrf="RED", access_vlan=20)) == 1


def test_a_port_that_is_settled_has_no_row() -> None:
    routed = CanonicalInterface(name="Ethernet5", vrf="RED", access_vlan=20)
    routed._no_switchport = True
    tagged = CanonicalInterface(name="Ethernet6", vrf="RED", access_vlan=20, dot1q_vlan=20)
    assert rows_of_ports_in_both_layers([routed, tagged], [], "arista_eos") == []


def test_a_job_with_both_kinds_of_row_says_both_with_its_own_count() -> None:
    """Two ports that borrow an address the output does not hold, and one
    that is set up as both."""
    borrows = "".join(
        f"interface GigabitEthernet1/0/{n}\n no switchport\n ip unnumbered Loopback0\n!\n" for n in (7, 8)
    )
    job = _job("cisco_iosxe_cli", "arista_eos", _text("cisco_iosxe_cli", *_CLI["cisco_iosxe_cli"]) + borrows)
    assert len([row for row in job.dropped_tier3_sections if holds_the_job(row)]) == 3
    assert "The output does not hold every interface, or every interface's addresses" in job.error
    assert "; 2 row(s) of what was not translated say which interfaces, and why." in job.error
    assert "; 1 row(s) of what was not translated name each." in job.error


def test_a_map_that_drops_the_port_settles_it() -> None:
    name, switched, routed = _CLI["cisco_iosxe_cli"]
    text = _text("cisco_iosxe_cli", name, switched, routed)
    job = _job("cisco_iosxe_cli", "arista_eos", text, {name: None})
    assert _rows(job) == []
    assert job.status.value == "completed"


def test_the_job_does_not_say_an_address_is_missing() -> None:
    """The output has the port and its address: the sentence about rows of
    interfaces the output does not hold is not for this one."""
    job = _job("cisco_iosxe_cli", "arista_eos", _text("cisco_iosxe_cli", *_CLI["cisco_iosxe_cli"]))
    assert "192.0.2.1/24" in job.rendered
    assert "The output does not hold" not in job.error


@pytest.mark.parametrize("lines", [
    " switchport mode access\n",
    " switchport mode trunk\n channel-group 5 mode active\n",
    " switchport mode dynamic auto\n",
])
def test_a_second_stanza_and_a_lag_member_are_the_port(lines: str) -> None:
    name = "GigabitEthernet1/0/5"
    text = _text("cisco_iosxe_cli", name, lines.rstrip()) + f"interface {name}\n{_CLI['cisco_iosxe_cli'][2]}\n!\n"
    [row] = _rows(_job("cisco_iosxe_cli", "arista_eos", text))
    assert row.startswith("interface Ethernet5: ")


def test_the_last_word_on_the_layer_counts() -> None:
    _, vlan, address = _CLI["arista_eos"]
    routed = _text("arista_eos", "Ethernet5", vlan, " no switchport", address)
    switched = _text("arista_eos", "Ethernet5", " no switchport", " switchport", vlan, address)
    assert _rows(_job("arista_eos", "cisco_nxos", routed)) == []
    assert len(_rows(_job("arista_eos", "cisco_nxos", switched))) == 1


def test_the_list_of_rows_is_bounded() -> None:
    ports = [
        CanonicalInterface(name=f"Ethernet{n}", switchport_mode="access", vrf="RED")
        for n in range(1, LEFT_OUT_ROWS_SHOWN + 4)
    ]
    rows = rows_of_ports_in_both_layers([*ports, *ports], [], "arista_eos")
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[-1].startswith("interface ...: 3 more ports ")
    assert all(holds_the_job(row) for row in rows)
