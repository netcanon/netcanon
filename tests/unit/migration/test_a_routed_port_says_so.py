"""A port that is routed says so, on a target whose ports are switched
until the config says otherwise (EOS, NX-OS).

Up to 0.8.2 a port that only carried sub-interfaces was written as a
switched port on both, and on EOS so was a port channel with an address
and a port with only an IPv6 one: the addresses did nothing on the
switch, in jobs that said ``completed``.  Each case is read from the
text of the output, and its addresses with the target's own parser.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_TARGETS = ("arista_eos", "cisco_nxos")
_LINE = "no switchport"


def _job(source: str, target: str, text: str, ports: dict | None = None):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _stanzas(output: str) -> dict[str, list[str]]:
    """The lines of each interface of an EOS or NX-OS text.  Two stanzas
    of one name fail here: no case has any."""
    found: dict[str, list[str]] = {}
    lines = None
    for line in output.splitlines():
        if line.startswith("interface "):
            name = line.removeprefix("interface ")
            assert name not in found, f"{name} is written twice"
            lines = found[name] = []
        elif line.startswith(" ") and lines is not None:
            lines.append(line.strip())
        else:
            lines = None
    return found


def _addresses(target: str, output: str) -> dict[str, list[str]]:
    return {
        iface.name: [a.ip for a in (*iface.ipv4_addresses, *iface.ipv6_addresses)]
        for iface in get_codec(target).parse(output).interfaces
        if iface.ipv4_addresses or iface.ipv6_addresses
    }


#: A port with nothing but a sub-interface on it, from three platforms.
_PARENT = {
    "arista_eos": (
        "hostname r1\n!\ninterface Ethernet2\n   no switchport\n!\n"
        "interface Ethernet2.100\n   encapsulation dot1q vlan 200\n"
        "   ip address 192.0.2.1/24\n!\n"
    ),
    "cisco_iosxe_cli": (
        "hostname r1\n!\ninterface GigabitEthernet0/2\n no ip address\n!\n"
        "interface GigabitEthernet0/2.100\n encapsulation dot1Q 200\n"
        " ip address 192.0.2.1 255.255.255.0\n!\n"
    ),
    "juniper_junos": (
        "set system host-name r1\n"
        "set interfaces ge-0/0/2 vlan-tagging\n"
        "set interfaces ge-0/0/2 unit 100 vlan-id 200\n"
        "set interfaces ge-0/0/2 unit 100 family inet address 192.0.2.1/24\n"
    ),
}

_NAME = {
    ("arista_eos", "arista_eos"): "Ethernet2",
    ("cisco_iosxe_cli", "arista_eos"): "Ethernet2",
    ("juniper_junos", "arista_eos"): "Ethernet2",
    ("arista_eos", "cisco_nxos"): "Ethernet0/2",
    ("cisco_iosxe_cli", "cisco_nxos"): "Ethernet0/2",
    ("juniper_junos", "cisco_nxos"): "Ethernet0/0/2",
}


class TestThePortUnderASubInterface:
    @pytest.mark.parametrize("source", _PARENT)
    @pytest.mark.parametrize("target", _TARGETS)
    def test_it_is_written_as_a_routed_port(self, source, target):
        job = _job(source, target, _PARENT[source])
        name = _NAME[source, target]
        assert _LINE in _stanzas(job.rendered)[name]
        assert _addresses(target, job.rendered) == {f"{name}.100": ["192.0.2.1"]}

    @pytest.mark.parametrize("target", _TARGETS)
    def test_a_port_that_is_shut_stays_shut(self, target):
        text = _PARENT["arista_eos"].replace(
            "   no switchport\n", "   shutdown\n   no switchport\n",
        )
        port = _stanzas(_job("arista_eos", target, text).rendered)[
            _NAME["arista_eos", target]
        ]
        assert "shutdown" in port
        assert "no shutdown" not in port
        assert _LINE in port

    @pytest.mark.parametrize(("target", "group", "member", "of_the_member"), [
        ("arista_eos", "Port-Channel7", "Ethernet5", []),
        # NX-OS wants the members of a routed group routed, with the
        # line ahead of the one that puts them in the group.
        ("cisco_nxos", "port-channel7", "Ethernet0/5", [_LINE]),
    ])
    def test_the_line_of_a_group_and_of_its_members(
        self, target, group, member, of_the_member,
    ):
        text = (
            "hostname r1\n!\ninterface Ethernet5\n   channel-group 7 mode active\n!\n"
            "interface Port-Channel7\n   no switchport\n!\n"
            "interface Port-Channel7.10\n   encapsulation dot1q vlan 10\n"
            "   ip address 192.0.2.1/24\n!\n"
        )
        found = _stanzas(_job("arista_eos", target, text).rendered)
        assert _LINE in found[group]
        in_the_group = "channel-group 7 mode active"
        assert [
            line for line in found[member] if line in (_LINE, in_the_group)
        ] == [*of_the_member, in_the_group]


#: The same, in a text that has no stanza of the port.
_NO_STANZA = _PARENT["cisco_iosxe_cli"].replace(
    "interface GigabitEthernet0/2\n no ip address\n!\n", "",
)


class TestAPortOnlyItsSubInterfacesName:
    @pytest.mark.parametrize("target", _TARGETS)
    def test_it_is_given_a_stanza_ahead_of_them(self, target):
        rendered = _job("cisco_iosxe_cli", target, _NO_STANZA).rendered
        name = _NAME["cisco_iosxe_cli", target]
        assert list(_stanzas(rendered)) == [name, f"{name}.100"]
        assert _LINE in _stanzas(rendered)[name]
        # And it is up: its sub-interfaces are down with it.
        assert "shutdown" not in _stanzas(rendered)[name]
        if target == "cisco_nxos":
            assert "no shutdown" in _stanzas(rendered)[name]

    @pytest.mark.parametrize(("target", "other"), [
        ("arista_eos", "Ethernet9"), ("cisco_nxos", "Ethernet1/9"),
    ])
    def test_a_port_map_reaches_it(self, target, other):
        job = _job(
            "cisco_iosxe_cli", target, _NO_STANZA, {"GigabitEthernet0/2": other},
        )
        found = _stanzas(job.rendered)
        assert list(found) == [other, f"{other}.100"]
        assert _LINE in found[other]

    @pytest.mark.parametrize("target", _TARGETS)
    def test_a_tunnels_unit_makes_no_port(self, target):
        text = (
            "set system host-name r1\n"
            "set interfaces st0 unit 1 family inet address 192.0.2.1/30\n"
        )
        rendered = _job("juniper_junos", target, text).rendered
        assert "interface st0\n" not in rendered

    def test_a_unit_nxos_leaves_out_makes_no_port(self):
        """A unit of two tags has no form there and is a comment."""
        text = _NO_STANZA.replace("dot1Q 200", "dot1Q 200 second-dot1q 30")
        assert _stanzas(_job("cisco_iosxe_cli", "cisco_nxos", text).rendered) == {}
        assert list(_stanzas(
            _job("cisco_iosxe_cli", "arista_eos", text).rendered,
        )) == ["Ethernet2", "Ethernet2.100"]


class TestAnAddressOnEos:
    """The two forms EOS alone was not given the line for; NX-OS was."""

    @pytest.mark.parametrize("target", _TARGETS)
    @pytest.mark.parametrize(("stanza", "address"), [
        ("Port-Channel1\n   no switchport\n   ip address 192.0.2.1/24", "192.0.2.1"),
        ("Port-Channel1\n   no switchport\n   ipv6 address 2001:db8::1/64", "2001:db8::1"),
        ("Ethernet3\n   no switchport\n   ipv6 address 2001:db8::1/64", "2001:db8::1"),
        ("Ethernet3\n   no switchport\n   ip address 192.0.2.1/24", "192.0.2.1"),
    ])
    def test_its_port_is_routed(self, target, stanza, address):
        job = _job("arista_eos", target, f"hostname r1\n!\ninterface {stanza}\n!\n")
        ((name, lines),) = _stanzas(job.rendered).items()
        assert lines.count(_LINE) == 1
        assert _addresses(target, job.rendered) == {name: [address]}

    def test_an_ipv6_address_the_network_gives(self):
        text = "hostname r1\n!\ninterface Ethernet3\n   no switchport\n   ipv6 address auto-config\n!\n"
        assert _LINE in _stanzas(_job("arista_eos", "arista_eos", text).rendered)["Ethernet3"]


#: Interfaces that are never switched, each with an address, and one
#: with a sub-interface's form of name.
_NEVER = (
    "hostname r1\n!\nvlan 10\n!\n"
    "interface Loopback0\n   ip address 192.0.2.1/32\n!\n"
    "interface Management1\n   ip address 192.0.2.9/29\n!\n"
    "interface Tunnel1\n   ip address 192.0.2.17/30\n   tunnel mode gre\n"
    "   tunnel source 192.0.2.1\n   tunnel destination 198.51.100.1\n!\n"
    "interface Vlan10\n   ip address 192.0.2.33/29\n!\n"
    "interface Vxlan1\n   vxlan source-interface Loopback0\n   vxlan udp-port 4789\n"
    "   vxlan vlan 10 vni 10010\n!\n"
)

_NEVER_NXOS = (
    "hostname r1\nfeature tunnel\nfeature interface-vlan\nvlan 10\n"
    "interface Vlan10\n  ip address 192.0.2.33/29\n"
    "interface mgmt0\n  vrf member management\n  ip address 192.0.2.9/29\n"
    "interface loopback0\n  ip address 192.0.2.1/32\n"
    "interface Tunnel1\n  ip address 192.0.2.17/30\n  tunnel mode gre ip\n"
    "  tunnel source loopback0\n  tunnel destination 198.51.100.1\n"
)


class TestWhatIsNeverSwitched:
    @pytest.mark.parametrize(("source", "target", "names"), [
        ("arista_eos", "arista_eos", {"management1", "loopback0", "tunnel1", "vlan10"}),
        ("arista_eos", "cisco_nxos", {"mgmt0", "loopback0", "vlan10"}),
        ("cisco_nxos", "cisco_nxos", {"mgmt0", "loopback0", "tunnel1", "vlan10"}),
    ])
    def test_it_is_not_given_the_line(self, source, target, names):
        text = _NEVER if source == "arista_eos" else _NEVER_NXOS
        job = _job(source, target, text)
        assert names <= {name.lower() for name in _stanzas(job.rendered)}
        assert _LINE not in job.rendered

    def test_vxlan_is_in_the_eos_output(self):
        assert "interface Vxlan1\n" in _job("arista_eos", "arista_eos", _NEVER).rendered

    def test_a_port_with_nothing_on_it_is_left_as_it_is(self):
        """Whether such a port was routed on the source is not in the
        tree, and no line is written on a guess."""
        text = "hostname r1\n!\ninterface Ethernet3\n   description spare\n!\n"
        for target in _TARGETS:
            assert _LINE not in _job("arista_eos", target, text).rendered


class TestAPortInASwitchportMode:
    def test_an_address_beside_the_mode_changes_nothing(self):
        """The port channel keeps its mode and is given no line, as up
        to 0.8.2: which of the two stands is not decided here."""
        text = (
            "hostname r1\n!\nvlan 10\n!\ninterface Port-Channel1\n"
            "   switchport mode trunk\n   switchport trunk allowed vlan 10\n"
            "   ip address 192.0.2.1/24\n!\n"
        )
        for target, name in zip(_TARGETS, ("Port-Channel1", "port-channel1"), strict=True):
            lines = _stanzas(_job("arista_eos", target, text).rendered)[name]
            assert "switchport mode trunk" in lines
            assert _LINE not in lines

    @pytest.mark.parametrize(("target", "name"), [
        ("arista_eos", "Ethernet1"), ("cisco_nxos", "Ethernet0/0/1"),
    ])
    def test_a_trunk_with_a_routed_unit_keeps_its_trunk_and_says_so(self, target, name):
        job = _job("juniper_junos", target, (
            "set system host-name r1\n"
            "set vlans USERS vlan-id 10\n"
            "set interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk\n"
            "set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members USERS\n"
            "set interfaces ge-0/0/1 unit 100 vlan-id 100\n"
            "set interfaces ge-0/0/1 unit 100 family inet address 192.0.2.1/24\n"
        ))
        found = _stanzas(job.rendered)
        assert "switchport mode trunk" in found[name]
        assert _LINE not in found[name]
        (said,) = [x for x in found[f"{name}.100"] if x.startswith("! review:")]
        assert f"{name} is written as a switched port (mode trunk)" in said
        assert job.status.value == "partial"
        assert any(f"interface {name}.100" in w for w in job.warnings)
