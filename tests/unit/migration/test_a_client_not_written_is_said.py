"""An address an interface takes from the network is written on the target,
or the job says that it is not.

An interface with a DHCP client, or whose IPv6 address comes from a
router's advertisements, has no address without it.  Up to 0.9.0 the
AOS-CX, NX-OS, OS10, IOS XR, RouterOS, AOS-S and OpenConfig outputs left
an IPv6 client out, and three of them an IPv4 one too, and the job could
say ``completed``: the validation report listed the path as lossy, and
nothing named the interface.  A port whose only address was such a client
came out switched on NX-OS and OS10.

Held here: each client on each kind of interface, onto every public
codec, looked for in the text of the output by a reader of the test's own;
the rows, typed; and the port that stays routed.  The check is handed a
target that says nothing, and fails.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs._lost_clients import rows_of_clients_left_out
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_BY_HAND = ", which is not translated: set it on the target by hand; the job is partial for this"
_BOTH_BY_HAND = (
    ", neither of which is translated: set them on the target by hand; the job is partial for this"
)
_V4 = "an IPv4 address from a DHCP server"
_V6 = {
    "dhcp6": "an IPv6 address from a DHCP server",
    "slaac": "an IPv6 address from a router's advertisements",
    "track6": "an IPv6 address from the prefix another interface is given",
}

#: What an output writes for a client, by the platform's grammar.
_WRITTEN = {
    "ipv4": re.compile(
        r"ip address dhcp|^\s*ip dhcp$|address dhcp;?$|/ip dhcp-client|set mode dhcp"
        r"|family inet dhcp|<ipaddr>dhcp<", re.MULTILINE,
    ),
    "ipv6": re.compile(
        r"ipv6 address (?:dhcp|autoconfig|auto-config)|^\s*ipv6 dhcp$|address dhcpv6|^\s*autoconf\b"
        r"|set ip6-mode dhcp|set autoconf enable|dhcpv6-client|<ipaddrv6>\w+<", re.MULTILINE,
    ),
}
#: What a comment line says of one that is not written.
_SAID = re.compile(r"DHCP server|dhcp_client_v6=|DHCPv6 server")

_PORTS = {"a port": "GigabitEthernet1/0/5", "the management port": "GigabitEthernet0/0", "a VLAN": "Vlan20"}

_CONFIG = """hostname sw
!
vlan 20
!
interface {name}
{lines}!
interface GigabitEthernet1/0/8
 no switchport
 ip address 192.0.2.1 255.255.255.0
!
end
"""


def _job(target: str, name: str, lines: str, source: str = "cisco_iosxe_cli"):
    text = _CONFIG.format(name=name, lines=lines) if source == "cisco_iosxe_cli" else lines
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if row.endswith((_BY_HAND, _BOTH_BY_HAND))]


def _answered(job, family: str) -> str | None:
    """How the job answers for a client of *family*, or ``None``."""
    if _WRITTEN[family].search(job.rendered):
        return "written"
    if any(_SAID.search(line) for line in job.warnings):
        return "comment"
    word = "IPv4" if family == "ipv4" else "IPv6"
    if any(f"an {word} address" in row for row in _rows(job)):
        return "row"
    if job.port_drops or "Vlan20" in str(job.unresolved_ports):
        return "the interface is dropped"
    return None


_LINES = {
    ("ipv4", "dhcp"): " ip address dhcp\n",
    ("ipv6", "dhcp6"): " ipv6 address dhcp\n",
    ("ipv6", "slaac"): " ipv6 address autoconfig\n",
}


@pytest.mark.parametrize("target", list_public_codecs())
def test_every_client_is_written_or_said(target: str) -> None:
    for kind, name in _PORTS.items():
        for (family, client), line in _LINES.items():
            routed = " no switchport\n" if kind == "a port" else ""
            job = _job(target, name, routed + line)
            answer = _answered(job, family)
            assert answer, f"{client} on {kind}: {job.rendered}"
            if answer != "written":
                assert job.status.value == "partial", (kind, client)
            if answer == "written":
                assert not _rows(job), (kind, client)


def test_the_check_fails_for_a_target_that_says_nothing(monkeypatch) -> None:
    target = get_codec("cisco_nxos")
    monkeypatch.setattr(type(target), "clients_left_out", lambda self, iface: ())
    job = _job("cisco_nxos", _PORTS["a VLAN"], _LINES["ipv6", "slaac"])
    assert _answered(job, "ipv6") is None
    assert job.status.value == "completed"


@pytest.mark.parametrize(("target", "name", "families"), [
    ("aruba_aoscx", "1/1/5", (_V4, _V6["dhcp6"])),
    ("mikrotik_routeros", "ether5", (_V6["dhcp6"],)),
    ("cisco_iosxr", "GigabitEthernet0/1/0/5", (_V4, _V6["dhcp6"])),
    ("cisco_iosxe", "GigabitEthernet1/0/5", (_V4, _V6["dhcp6"])),
])
def test_one_row_for_an_interface(target: str, name: str, families: tuple[str, ...]) -> None:
    job = _job(target, _PORTS["a port"], " no switchport\n ip address dhcp\n ipv6 address dhcp\n")
    by_hand = _BY_HAND if len(families) == 1 else _BOTH_BY_HAND
    assert _rows(job) == [f"interface {name}: takes {' and '.join(families)}{by_hand}"]


def test_a_client_beside_an_address_has_a_row() -> None:
    lines = " no switchport\n ip address 198.51.100.1 255.255.255.0\n"
    assert _job("cisco_nxos", _PORTS["a port"], lines).status.value == "completed"
    job = _job("cisco_nxos", _PORTS["a port"], lines + " ipv6 address autoconfig\n")
    assert _rows(job) == [f"interface Ethernet1/0/5: takes {_V6['slaac']}{_BY_HAND}"]
    assert job.status.value == "partial"
    assert "ip address 198.51.100.1/24" in job.rendered


_MGMT = """hostname sw
vrf definition Mgmt-vrf
!
interface GigabitEthernet0/0
 vrf forwarding Mgmt-vrf
{mgmt}!
interface GigabitEthernet1/0/5
 no switchport
{front}!
end
"""
_MGMT_PORT, _FRONT_PORT = "GigabitEthernet0/0", "GigabitEthernet1/0/5"
_BOTH = " ip address dhcp\n ipv6 address autoconfig\n"


def _stanza(rendered: str, name: str) -> str:
    return re.split(r"^(?:interface|line|!)", rendered.split(f"interface {name}\n", 1)[1], flags=re.MULTILINE)[0]


@pytest.mark.parametrize(("target", "mgmt", "front", "client"), [
    ("cisco_nxos", "mgmt0", "Ethernet1/5", "ip address dhcp"),
    ("dell_os10", "mgmt1/1/1", "ethernet1/1/5", "ip address dhcp"),
    ("aruba_aoscx", "mgmt", "1/1/5", "ip dhcp"),
    ("cisco_iosxr", "MgmtEth0/RP0/CPU0/0", "GigabitEthernet0/0/0/5", "ipv4 address dhcp"),
])
def test_the_management_port_is_the_targets(target: str, mgmt: str, front: str, client: str) -> None:
    """The row, OS10's line on host mode and ``no switchport`` go by the
    port a client is written on, whichever port of the source had it."""
    v6_alone = f"takes {_V6['slaac']}{_BY_HAND}"
    both = f"takes {_V4} and {_V6['slaac']}{_BOTH_BY_HAND}"
    to_front = {_MGMT_PORT: front, _FRONT_PORT: None}
    to_mgmt = {_FRONT_PORT: mgmt, _MGMT_PORT: None}
    for text, port_map, name in (
        (_MGMT.format(mgmt=_BOTH, front=""), {}, mgmt),
        (_MGMT.format(mgmt=_BOTH, front=""), to_front, front),
        (_MGMT.format(mgmt="", front=_BOTH), to_mgmt, mgmt),
    ):
        if target == "dell_os10" and name == mgmt:
            # The VRF OS10 has for its management port: one of another
            # name is said, and holds the job.
            text = text.replace("Mgmt-vrf", "management")
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(target), text, port_rename_map=port_map,
        )
        stanza = _stanza(job.rendered, name)
        is_written = name == mgmt or target not in ("aruba_aoscx", "cisco_iosxr")
        if target == "aruba_aoscx" and not is_written:
            # An AOS-CX port takes the address made from advertisements
            # and no DHCP client.
            both = f"takes {_V4}{_BY_HAND}"
        assert (client in stanza) is is_written, job.rendered
        assert ("no switchport" in stanza) is (name == front and is_written), stanza
        if target == "dell_os10":
            # The management port forwards nothing, so host mode takes
            # nothing from it.
            assert not _rows(job) and " ipv6 address autoconfig\n" in stanza
            assert (_HOST_MODE in stanza) is (name == front)
            assert job.status.value == ("partial" if name == front else "completed"), job.warnings
            continue
        assert _rows(job) == [f"interface {name}: {v6_alone if is_written else both}"]
        assert job.status.value == "partial"


#: What each output says beside a client it writes, or in its place.
_HOST_MODE = "sets the interface to host mode"
_CHOOSE_ONE = "is not written beside it -- choose one"
_WRITES_V6 = {"aruba_aoscx", "aruba_aoss", "dell_os10"}
#: The lines of the client in an NX-OS stanza, in the order Cisco's guide
#: has them.
_NXOS_CLIENT = "  ipv6 address use-link-local-only\n  ipv6 address dhcp\n"


def test_nxos_has_the_client_of_a_port_and_a_vlan() -> None:
    v4 = " ip address 198.51.100.1 255.255.255.0\n"
    for kind, routed in (("a VLAN", ""), ("a port", " no switchport\n")):
        job = _job("cisco_nxos", _PORTS[kind], f"{routed}{v4} ipv6 address dhcp\n")
        # Ahead of every address: the switch clears the static ones it
        # already has when the client is turned on after them.
        assert f"{_NXOS_CLIENT}  ip address 198.51.100.1/24\n" in job.rendered
        assert job.status.value == "completed" and not _rows(job), job.warnings
        back = get_codec("cisco_nxos").parse(job.rendered)
        name = "Vlan20" if kind == "a VLAN" else "Ethernet1/0/5"
        assert [i.dhcp_client_v6 for i in back.interfaces if i.name == name] == ["dhcp6"]
        assert not [row for row in back.dropped_tier3_sections if "ipv6" in row]


@pytest.mark.parametrize("beside", ["global", "link-local"])
@pytest.mark.parametrize("stanzas", ["one", "address first", "client first"])
def test_nxos_has_no_client_beside_an_ipv6_address(beside: str, stanzas: str) -> None:
    """A link-local address counts, unlike on OS10 and AOS-S, and is not to
    be made alike: the client's own first line says that the switch makes
    that address (``use-link-local-only``), and the client clears a static
    one."""
    static = {"global": _STATIC, "link-local": _LOCAL}[beside]
    client = " ipv6 address dhcp\n"
    again = "!\ninterface Vlan20\n"
    lines = {
        "one": static + client,
        "address first": static + again + client,
        "client first": client + again + static,
    }[stanzas]
    job = _job("cisco_nxos", "Vlan20", lines)
    assert job.rendered.count(_CHOOSE_ONE) == 1, job.rendered
    assert "use-link-local-only" not in job.rendered
    assert not re.search(r"^\s*ipv6 address dhcp", job.rendered, re.MULTILINE)
    written = {"global": "  ipv6 address 2001:db8::1/64\n", "link-local": "  ipv6 link-local fe80::1\n"}
    assert job.rendered.count(written[beside]) == 1
    assert job.status.value == "partial" and not _rows(job)


def test_nxos_has_the_client_ahead_of_an_address_of_another_stanza() -> None:
    v4 = " ip address 198.51.100.1 255.255.255.0\n"
    job = _job("cisco_nxos", "Vlan20", f"{v4}!\ninterface Vlan20\n ipv6 address dhcp\n")
    assert job.rendered.count("ipv6 address dhcp") == 1
    assert f"{_NXOS_CLIENT}  ip address 198.51.100.1/24\n" in job.rendered


_VRF, _SECOND = " vrf forwarding RED\n", "!\ninterface GigabitEthernet1/0/5\n"
_ADDRESS = " ip address 198.51.100.1 255.255.255.0\n"


@pytest.mark.parametrize(("first", "second", "written"), [
    (" description a\n", f"{_VRF} ipv6 address dhcp\n", _NXOS_CLIENT),
    (" no switchport\n ipv6 address dhcp\n", _VRF, _NXOS_CLIENT),
    (f" no switchport\n{_ADDRESS}", _VRF, "  ip address 198.51.100.1/24\n"),
    # Nothing in the first stanza says that the port is routed.
    (" description a\n", _VRF + _ADDRESS, ""),
    (f" no switchport\n{_ADDRESS}", f"{_VRF} ipv6 address dhcp\n", _NXOS_CLIENT + "  ip address 198.51.100.1/24\n"),
])
def test_nxos_has_the_vrf_ahead_of_every_address(first: str, second: str, written: str) -> None:
    """``vrf member`` clears what the interface has by then, so it is in
    the first stanza, on a port that is routed there, and in no later one."""
    job = _job("cisco_nxos", "GigabitEthernet1/0/5", first + _SECOND + second)
    assert job.rendered.count("vrf member RED") == 1
    assert f"  no switchport\n  vrf member RED\n{written}" in job.rendered, job.rendered
    assert not _rows(job) and not [said for said in job.warnings if "VRF" in said]


def _on_one_name(*stanzas: str):
    """Each of *stanzas* is a port of its own, and a port map gives all of
    them one name: an NX-OS output with several stanzas of that name."""
    names = [f"GigabitEthernet1/0/{5 + at}" for at in range(len(stanzas))]
    text = "hostname sw\n!\nvlan 20\n!\n" + "".join(
        f"interface {name}\n{lines}!\n" for name, lines in zip(names, stanzas, strict=True)
    ) + "end\n"
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("cisco_nxos"), text,
        port_rename_map=dict.fromkeys(names, "Ethernet1/0/5"),
    )


@pytest.mark.parametrize("ahead", [(), (" description a\n",)])
@pytest.mark.parametrize("switched", [
    " switchport mode access\n switchport access vlan 20\n",
    " switchport mode trunk\n switchport trunk allowed vlan 20\n",
])
@pytest.mark.parametrize(("lines", "written"), [
    (_ADDRESS, "  ip address 198.51.100.1/24\n"),
    (" ipv6 address dhcp\n", _NXOS_CLIENT),
    ("", ""),
])
def test_nxos_has_no_vrf_on_a_switched_stanza(ahead: tuple[str, ...], switched: str, lines: str, written: str) -> None:
    """A switched port refuses ``vrf member``, and a port that is made one
    keeps no VRF: it is in the first stanza after that."""
    job = _on_one_name(*ahead, switched, _VRF + lines)
    assert job.rendered.count("vrf member RED") == 1
    assert job.rendered.count("interface Ethernet1/0/5\n") == len(ahead) + 2
    last = job.rendered.rindex("interface Ethernet1/0/5\n")
    assert f"  no switchport\n  vrf member RED\n{written}" in job.rendered[last:], job.rendered


def test_nxos_has_the_vrf_ahead_of_the_addresses_after_a_switched_stanza() -> None:
    job = _on_one_name(" switchport mode access\n", _ADDRESS, _VRF)
    assert job.rendered.count("vrf member RED") == 1
    assert "  no switchport\n  vrf member RED\n  ip address 198.51.100.1/24\n" in job.rendered


def test_nxos_leaves_a_port_that_is_switched_in_every_stanza_as_it_was() -> None:
    switched = " switchport mode access\n switchport access vlan 20\n"
    job = _on_one_name(switched, f"{switched}{_VRF} ipv6 address dhcp\n")
    assert job.rendered.count("vrf member RED") == 1
    assert job.rendered.count(_NXOS_CLIENT) == 1


@pytest.mark.parametrize("client", ["", " ipv6 address dhcp\n"])
def test_nxos_picks_none_of_two_vrfs(client: str) -> None:
    other = _VRF.replace("RED", "BLUE")
    job = _on_one_name(f" no switchport\n{_VRF}{_ADDRESS}", f"{other}{client}")
    assert "vrf member" not in job.rendered.replace("no `vrf member`", "")
    assert job.rendered.count("more than one VRF for this interface (RED, BLUE)") == 1
    assert "  ip address 198.51.100.1/24\n" in job.rendered
    assert [said for said in job.warnings if "more than one VRF" in said]
    assert job.status.value == "partial"


def test_nxos_has_no_client_on_another_kind_of_interface() -> None:
    for name, routed in (
        ("Port-channel5", " no switchport\n"), ("GigabitEthernet1/0/5.20", " encapsulation dot1Q 20\n"),
    ):
        job = _job("cisco_nxos", name, f"{routed} ipv6 address dhcp\n")
        assert job.rendered.count("so `ipv6 address dhcp` is not written here") == 1, job.rendered
        assert not re.search(r"^\s*ipv6 address", job.rendered, re.MULTILINE)
        assert job.status.value == "partial" and not _rows(job)


def test_nxos_has_ten_ipv6_clients_beside_ten_ipv4_ones() -> None:
    def job_of(count: int):
        lines = " no switchport\n ip address dhcp\n ipv6 address dhcp\n"
        return _job("cisco_nxos", "GigabitEthernet2/0/1", lines + "".join(
            f"!\ninterface GigabitEthernet2/0/{n}\n{lines}" for n in range(2, count + 1)
        ))

    ten = job_of(10)
    assert ten.rendered.count(_NXOS_CLIENT) == ten.rendered.count("\n  ip address dhcp\n") == 10
    assert ten.status.value == "completed"
    eleven = job_of(11)
    assert eleven.rendered.count(_NXOS_CLIENT) == 10
    assert eleven.rendered.count("takes at most 10 IPv6 DHCP clients") == 1
    last = eleven.rendered.split("interface Ethernet2/0/11\n", 1)[1]
    assert "takes at most 10 IPv6 DHCP clients" in last and "ipv6 address dhcp\n" not in last
    assert eleven.status.value == "partial"


def test_nxos_counts_no_client_it_does_not_write() -> None:
    """Neither one beside a static address nor one on a port-channel takes
    a place of the ten, though its stanza stands ahead of the last port's."""
    ports = [f"Ethernet{n}" for n in range(1, 10)] + ["Port-Channel5", "Management1"]
    text = f"hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n{_STATIC} ipv6 address dhcp\n!\n" + "".join(
        f"interface {name}\n" + " no switchport\n" * (name[0] != "M") + " ipv6 address dhcp\n!\n" for name in ports
    ) + "end\n"
    job = _job("cisco_nxos", "", text, source="arista_eos")
    order = [job.rendered.index(f"interface {name}\n") for name in ("Vlan20", "port-channel5", "mgmt0")]
    assert order == sorted(order)
    assert job.rendered.count(_NXOS_CLIENT) == 10, job.rendered
    assert _NXOS_CLIENT in job.rendered[order[2]:]
    assert "takes at most 10 IPv6 DHCP clients" not in job.rendered


def test_nxos_has_the_client_of_a_second_record_in_the_first_stanza() -> None:
    """The FortiOS parser puts a client on the record of its own ``edit``."""
    text = (
        'config system interface\nedit "port1"\nset ip 198.51.100.1 255.255.255.0\nnext\n'
        f'edit "port1"\n{_FORTIOS_CLIENT}next\nend\n'
    )
    job = _job("cisco_nxos", "", text, source="fortigate_cli")
    assert job.rendered.count("ipv6 address dhcp") == 1, job.rendered
    assert f"{_NXOS_CLIENT}  ip address 198.51.100.1/24\n" in job.rendered


def test_nxos_has_the_client_of_the_management_port() -> None:
    text = "hostname sw\n!\ninterface Management1\n ipv6 address dhcp\n!\nend\n"
    job = _job("cisco_nxos", "", text, source="arista_eos")
    assert f"interface mgmt0\n  no shutdown\n{_NXOS_CLIENT}" in job.rendered, job.rendered
    assert not _rows(job)

_TWO_VLANS = """hostname sw
!
vlan 10
!
vlan 20
!
interface Vlan10
{ten}!
interface Vlan20
{twenty}!
end
"""


def _mapped(target: str, ten: str, twenty: str, vlan_map: dict[int, int | None]):
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), _TWO_VLANS.format(ten=ten, twenty=twenty),
        port_rename_map={}, vlan_rename_map=vlan_map,
    )


@pytest.mark.parametrize("target", ["aruba_aoscx", "aruba_aoss", "cisco_nxos", "dell_os10"])
def test_two_vlans_made_one(target: str) -> None:
    fixed, fixed_v6 = " ip address 192.0.2.1 255.255.255.0\n", " ipv6 address 2001:db8::1/64\n"
    client, client_v6 = " ip address dhcp\n", " ipv6 address autoconfig\n"

    # IPv4: the merge keeps the address of VLAN 20 and its own row names
    # the one it lost.
    job = _mapped(target, client, fixed, {10: 20})
    assert "192.0.2.1/24" in job.rendered and not _WRITTEN["ipv4"].search(job.rendered)
    assert not _rows(job)
    assert sum("its address from DHCP" in row for row in job.dropped_tier3_sections) == 1
    assert job.status.value == "partial"

    job = _mapped(target, fixed, client, {10: 20})
    assert "192.0.2.1" not in job.rendered
    assert sum("its IPv4 addresses" in row for row in job.dropped_tier3_sections) == 1
    assert len(_rows(job)) == (0 if _WRITTEN["ipv4"].search(job.rendered) else 1)

    # IPv6: an interface can have both, so the merge keeps the two, and
    # the client is the one that is not written.
    for ten, twenty in ((client_v6, fixed_v6), (fixed_v6, client_v6)):
        job = _mapped(target, ten, twenty, {10: 20})
        assert "2001:db8::1/64" in job.rendered and job.status.value == "partial"
        if target in _WRITES_V6:
            assert not _rows(job)
            assert job.rendered.count(_CHOOSE_ONE) == 1
            assert not re.search(r"^\s*ipv6 address autoconfig", job.rendered, re.MULTILINE)
            continue
        assert len(_rows(job)) == 1 and _V6["slaac"] in _rows(job)[0]
        assert "20: takes" in _rows(job)[0]


@pytest.mark.parametrize("target", ["aruba_aoscx", "aruba_aoss", "cisco_nxos", "dell_os10"])
def test_a_vlan_the_operator_drops_has_no_row(target: str) -> None:
    kept = _mapped(target, " ipv6 address autoconfig\n", "", {})
    assert len(_rows(kept)) == (0 if target in _WRITES_V6 else 1)
    assert ("ipv6 address autoconfig" in kept.rendered) is (target in _WRITES_V6)
    job = _mapped(target, " ipv6 address autoconfig\n", "", {10: None})
    assert not _rows(job) and job.status.value == "completed"


def test_aoss_says_each_family_once() -> None:
    job = _job("aruba_aoss", _PORTS["a port"], " no switchport\n" + _BOTH)
    assert job.rendered.count("the source takes an address for this interface from a DHCP server") == 1
    assert job.rendered.count("an IPv6 address for this interface from a router's advertisements") == 1
    assert not _rows(job) and job.status.value == "partial"


_STATIC, _LOCAL = " ipv6 address 2001:db8::1/64\n", " ipv6 address fe80::1 link-local\n"


@pytest.mark.parametrize(("line", "aoss", "os10"), [
    (" ipv6 address dhcp\n", "   ipv6 address dhcp full\n", " ipv6 address dhcp\n"),
    (" ipv6 address autoconfig\n", "   ipv6 address autoconfig\n", " ipv6 address autoconfig\n"),
])
def test_an_ipv6_client_of_a_vlan(line: str, aoss: str, os10: str) -> None:
    """Written with no address or a link-local one beside it; beside a
    global one the comment line stands in its place and holds the job."""
    slaac = "autoconfig" in line
    for target, form in (("aruba_aoss", aoss), ("dell_os10", os10)):
        for beside, written in (("", True), (_LOCAL, True), (_STATIC, False)):
            job = _mapped(target, line + beside, "", {})
            assert (form in job.rendered) is written, job.rendered
            assert (_CHOOSE_ONE in job.rendered) is not written
            host_mode = written and slaac and target == "dell_os10"
            assert (_HOST_MODE in job.rendered) is host_mode
            assert job.status.value == ("completed" if written and not host_mode else "partial")
            assert not _rows(job)
            read = [i for i in get_codec(target).parse(job.rendered).interfaces if i.dhcp_client_v6]
            assert [i.dhcp_client_v6 for i in read] == (
                ["slaac" if slaac else "dhcp6"] if written else []
            )


@pytest.mark.parametrize("target", ["aruba_aoss", "dell_os10"])
@pytest.mark.parametrize(("first", "second"), [
    (_STATIC, " ipv6 address dhcp\n"), (" ipv6 address dhcp\n", _STATIC),
])
def test_a_client_and_an_address_in_two_stanzas(target: str, first: str, second: str) -> None:
    text = f"hostname sw\nvlan 20\n!\ninterface Vlan20\n{first}!\ninterface Vlan20\n{second}!\nend\n"
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered.count("ipv6 address 2001:db8::1/64") == 1, job.rendered
    assert job.rendered.count(_CHOOSE_ONE) == 1
    assert not re.search(r"^\s*ipv6 address dhcp", job.rendered, re.MULTILINE)
    assert job.status.value == "partial"


_FORTIOS_CLIENT = "config ipv6\nset ip6-mode dhcp\nend\n"
_FORTIOS_STATIC = "config ipv6\nset ip6-address 2001:db8::1/64\nend\n"
_FORTIOS_VLAN = 'set interface "port1"\nset vlanid 20\n'


@pytest.mark.parametrize("target", ["aruba_aoss", "cisco_nxos", "dell_os10"])
@pytest.mark.parametrize("name", ["port1", "users"])
@pytest.mark.parametrize(("first", "second"), [
    (_FORTIOS_CLIENT, _FORTIOS_STATIC), (_FORTIOS_STATIC, _FORTIOS_CLIENT),
])
def test_a_client_on_one_record_and_an_address_on_the_other(
    target: str, name: str, first: str, second: str,
) -> None:
    """The FortiOS parser makes a record of each ``edit``, and the client is
    on one of them only."""
    vlan = _FORTIOS_VLAN if name == "users" else ""
    text = (
        f'config system interface\nedit "{name}"\n{vlan}{first}next\n'
        f'edit "{name}"\n{vlan}{second}next\nend\n'
    )
    job = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), text, port_rename_map={},
    )
    assert len(re.findall(r"review: the source takes an (?:IPv6 )?address", job.rendered)) == 1, job.rendered
    assert not re.search(r"^\s*ipv6 address dhcp", job.rendered, re.MULTILINE)
    assert job.status.value == "partial"


@pytest.mark.parametrize(("source", "text"), [
    # A port its VLAN's `untagged` line names, with nothing else to write.
    ("cisco_iosxe_cli", (
        "hostname sw\nvlan 10\n!\ninterface GigabitEthernet1/0/1\n switchport mode access\n"
        " switchport access vlan 10\n ipv6 address dhcp\n!\nend\n"
    )),
    # A name AOS-S has no port for.
    ("opnsense", (
        '<?xml version="1.0"?>\n<opnsense><system><hostname>sw</hostname></system><interfaces><wan>'
        "<if>igc0</if><enable>1</enable><ipaddrv6>dhcp6</ipaddrv6></wan></interfaces></opnsense>\n"
    )),
])
def test_aoss_says_a_client_off_a_vlan(source: str, text: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), text, port_rename_map={},
    )
    assert job.rendered.count("the source takes an IPv6 address for this interface from a DHCP server") == 1
    assert job.status.value == "partial"


def test_aoss_has_the_client_of_a_vlan_interface_no_vlan_names() -> None:
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("aruba_aoss"),
        "set system host-name sw\n"
        "set interfaces irb unit 21 family inet6 dhcpv6-client client-type stateful\n",
        port_rename_map={},
    )
    assert re.search(r"^vlan 21\n   ipv6 address dhcp full\n   exit$", job.rendered, re.MULTILINE), job.rendered
    assert job.status.value == "completed"


def test_aoss_has_the_ipv6_addresses_of_every_stanza() -> None:
    text = (
        "hostname sw\nvlan 20\n!\ninterface Vlan20\n ipv6 address 2001:db8::1/64\n!\n"
        "interface Vlan20\n ipv6 address 2001:db8:1::1/64\n ipv6 address 2001:db8::1/64\n!\n"
        "interface Vlan20\n description users\n!\nend\n"
    )
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("aruba_aoss"), text, port_rename_map={},
    )
    assert re.findall(r"^ +ipv6 address (.+)$", job.rendered, re.MULTILINE) == [
        "2001:db8::1/64", "2001:db8:1::1/64",
    ]


def test_os10_to_os10_says_nothing_of_host_mode() -> None:
    text = "hostname sw\ninterface ethernet1/1/5\n no shutdown\n no switchport\n ipv6 address autoconfig\n!\n"
    job = _job("dell_os10", "", text, source="dell_os10")
    assert " ipv6 address autoconfig\n" in job.rendered and _HOST_MODE not in job.rendered
    assert job.status.value == "completed", job.warnings


def _on_aoss_without_the_front_port(text: str):
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("aruba_aoss"), text,
        port_rename_map={_FRONT_PORT: None},
    )


@pytest.mark.parametrize(("name", "client"), [
    ("oobm", "autoconfig"), ("loopback3", "autoconfig"), ("loopback3", "dhcp"),
])
def test_aoss_has_a_row_where_no_form_is_known(name: str, client: str) -> None:
    line = f" ipv6 address {client}\n"
    text = _MGMT.format(mgmt=line if name == "oobm" else "", front="")
    if name != "oobm":
        text = text.replace("end\n", f"interface Loopback3\n{line}!\nend\n")
    job = _on_aoss_without_the_front_port(text)
    assert [row.split(": takes an IPv6", 1)[0] for row in _rows(job)] == [f"interface {name}"]
    assert f"ipv6 address {client}" not in job.rendered
    assert job.status.value == "partial"


def test_aoss_has_the_dhcpv6_client_of_the_management_port() -> None:
    def job_of(lines: str):
        text = f"hostname sw\n!\ninterface Management1\n{lines}!\nend\n"
        return _job("aruba_aoss", "", text, source="arista_eos")

    client = " ipv6 address dhcp\n"
    job = job_of(client)
    assert "\noobm\n   ipv6 address dhcp full\n   exit\n" in job.rendered
    assert not _rows(job)
    assert job.status.value == "completed", job.warnings
    beside = job_of(client + _STATIC)
    assert "\n   ipv6 address dhcp full" not in beside.rendered
    assert not _rows(beside) and beside.status.value == "partial"
    # The static address is a comment line in `oobm`, so the line for the
    # client does not call it written.
    oobm = beside.rendered.split("\noobm\n", 1)[1].split("\n   exit\n", 1)[0].splitlines()
    assert all(line.startswith("   ; ") for line in oobm), oobm
    assert sum("neither is written" in line for line in oobm) == 1
    assert "written here" not in " ".join([*oobm, *beside.warnings])
    # A link-local address is no address to choose from.
    assert "\n   ipv6 address dhcp full\n" in job_of(client + _LOCAL).rendered


@pytest.mark.parametrize("target", ["aruba_aoss", "dell_os10"])
def test_an_address_from_a_delegated_prefix_has_a_row(target: str) -> None:
    text = (
        '<?xml version="1.0"?>\n<opnsense><system><hostname>sw</hostname></system>'
        "<interfaces><lan><if>em1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet>"
        "<ipaddrv6>track6</ipaddrv6></lan></interfaces></opnsense>\n"
    )
    job = _job(target, "", text, source="opnsense")
    assert [_V6["track6"] in row for row in _rows(job)] == [True], job.rendered
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "dell_os10", "fortigate_cli", "opnsense", "vyos"])
def test_a_target_that_writes_both_has_no_row(target: str) -> None:
    text = (
        "hostname sw\n!\ninterface GigabitEthernet1/0/5\n no switchport\n"
        " ip address dhcp\n ipv6 address dhcp\n!\nend\n"
    )
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text, port_rename_map={},
    )
    read = [i for i in get_codec(target).parse(job.rendered).interfaces if i.dhcp_client]
    assert [i.dhcp_client_v6 for i in read] == ["dhcp6"], job.rendered
    assert not _rows(job)
    assert job.status.value == "completed", (job.warnings, job.dropped_tier3_sections)


def test_the_kinds_of_ipv6_client_and_the_most_rows() -> None:
    def rows(*interfaces: CanonicalInterface) -> list[str]:
        return rows_of_clients_left_out(interfaces, lambda iface: ("ipv4", "ipv6"))

    assert rows(CanonicalInterface(name="em1", dhcp_client_v6="track6")) == [
        f"interface em1: takes {_V6['track6']}{_BY_HAND}"
    ]
    # A value this module does not know is not shown.
    assert rows(CanonicalInterface(name="em1", dhcp_client_v6="secret")) == [
        f"interface em1: takes an IPv6 address from the network{_BY_HAND}"
    ]
    # Two records of one name are one interface.
    assert rows(
        CanonicalInterface(name="em1", dhcp_client=True),
        CanonicalInterface(name="em1", dhcp_client_v6="slaac"),
        CanonicalInterface(name="em2"),
    ) == [f"interface em1: takes {_V4} and {_V6['slaac']}{_BOTH_BY_HAND}"]
    # A name is one line of a few characters.
    assert rows(CanonicalInterface(name="a \t'b' " + "c" * 60, dhcp_client=True)) == [
        f"interface a 'b' {'c' * 33}…: takes {_V4}{_BY_HAND}"
    ]
    many = rows(*(CanonicalInterface(name=f"em{n}", dhcp_client=True) for n in range(203)))
    assert len(many) == 201
    assert many[-1] == (
        "interface ...: 3 more interfaces that take an address from the network; not listed; "
        "the job is partial for this"
    )


_JUNOS = "set system host-name sw\nset interfaces ge-0/0/5 unit 0 family inet6 dhcpv6-client client-type {}\n"


@pytest.mark.parametrize("client", ["stateful", "autoconfig"])
@pytest.mark.parametrize(("target", "port"), [("cisco_nxos", "Ethernet0/0/5"), ("dell_os10", "ethernet1/1/5")])
def test_a_port_with_only_an_ipv6_client_is_routed(client: str, target: str, port: str) -> None:
    job = _job(target, "", _JUNOS.format(client), source="juniper_junos")
    stanza = job.rendered.split(f"interface {port}\n", 1)[1].split("interface ", 1)[0]
    assert "no switchport" in stanza, job.rendered
    is_whole = client == "stateful"
    assert job.status.value == ("completed" if is_whole else "partial")


def test_on_aoss_such_a_port_is_said_to_be_in_the_default_vlan() -> None:
    job = _job("aruba_aoss", "", _JUNOS.format("autoconfig"), source="juniper_junos")
    assert job.rendered.count("the source says that this port is routed, in no VLAN") == 1
    assert job.rendered.count("AOS-S takes one in a VLAN (`ipv6 address autoconfig`)") == 1
    assert not _rows(job)


class _Gives:
    """A source codec whose parse gives *tree*."""

    def __init__(self, tree: CanonicalIntent) -> None:
        self._codec = get_codec("juniper_junos")
        self._tree = tree

    def __getattr__(self, name: str):
        return getattr(self._codec, name)

    def parse(self, raw: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


@pytest.mark.parametrize(("iface", "vlan"), [
    (CanonicalInterface(name="irb.20", dhcp_client=True), False),
    (CanonicalInterface(name="ge-0/0/7.20", dhcp_client=True), False),
    (CanonicalInterface(
        name="irb.20", dhcp_client=True,
        ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
    ), True),
], ids=["a name AOS-S has not", "a unit with no tag", "beside an address taken from it"])
def test_aoss_leaves_no_client_out_in_silence(iface: CanonicalInterface, vlan: bool) -> None:
    tree = CanonicalIntent(hostname="sw", source_vendor="juniper_junos", interfaces=[iface])
    if vlan:
        tree.vlans = [{"id": 20, "name": "V20"}]
        tree = CanonicalIntent.model_validate(tree.model_dump())
    job = run_plan_with_checked_names(
        _Gives(tree), get_codec("aruba_aoss"), "x", port_rename_map={},
    )
    assert "dhcp-bootp" in job.rendered or "not written" in job.rendered, job.rendered
    assert "review: " in job.rendered and job.status.value == "partial"


#: What AOS-S says of a VLAN interface that is down and holds something.
_DOWN = "is disabled, and an AOS-S VLAN cannot be; not written"


@pytest.mark.parametrize("unit", ["irb", "vlan"])
@pytest.mark.parametrize("beside", ["", "description uplink", "vlans"])
def test_a_junos_vlan_unit_no_vlan_names_keeps_its_client_on_aoss(
    unit: str, beside: str,
) -> None:
    """The VLAN of such a unit is made for a static address, and up to
    0.9.0 was not for a client: the output held nothing of it."""
    text = f"set system host-name sw\nset interfaces {unit} unit 21 family inet dhcp\n"
    if beside == "vlans":
        text += "set vlans V30 vlan-id 30\n"
    elif beside:
        text += f"set interfaces {unit} unit 21 {beside}\n"
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("aruba_aoss"), text, port_rename_map={},
    )
    assert "vlan 21\n   ip address dhcp-bootp\n   exit\n" in job.rendered, job.rendered
    assert job.status.value == "completed", (job.warnings, job.dropped_tier3_sections)


_DOWN_SOURCES = {
    "irb.21": ("juniper_junos", (
        "set system host-name sw\nset interfaces irb unit 21 disable\n"
        "set interfaces irb unit 21 family inet dhcp\n"
    )),
    "vlan.21": ("juniper_junos", (
        "set system host-name sw\nset interfaces vlan unit 21 disable\n"
        "set interfaces vlan unit 21 family inet dhcp\n"
    )),
    "Vlan21": ("cisco_iosxe_cli", (
        "hostname sw\n!\ninterface Vlan21\n ip address dhcp\n shutdown\n!\nend\n"
    )),
}


@pytest.mark.parametrize("name", _DOWN_SOURCES)
def test_a_vlan_interface_that_is_down_is_no_client_on_aoss(name: str) -> None:
    """Up to 0.9.0 IOS-XE's was written as a client that is up, and the
    two of Junos were lost with no word.  One with a static address was
    refused already."""
    source, text = _DOWN_SOURCES[name]
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), text, port_rename_map={},
    )
    assert "dhcp-bootp" not in job.rendered, job.rendered
    assert job.warnings == [f"interface {name} {_DOWN}"]
    assert f"; review: interface {name} {_DOWN}" in job.rendered
    assert job.status.value == "partial"
