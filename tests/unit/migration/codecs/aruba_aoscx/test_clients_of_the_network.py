"""An AOS-CX interface that takes its address from the network.

HPE's pages give ``ip dhcp`` and ``ipv6 dhcp`` under a VLAN interface, each
on one VLAN at a time (10.13 and 10.16), and ``ipv6 address autoconfig``
under a VLAN interface and a port, at most 15 of them (10.10).  Up to 0.9.0
the output had ``ip dhcp`` on the management port and nothing else, and
``ip dhcp`` and ``ipv6 dhcp`` of a VLAN interface were not read.

Each expected stanza is typed here, line by line.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_V4, _DHCP, _AUTO = " ip address dhcp\n", " ipv6 address dhcp\n", " ipv6 address autoconfig\n"
_STATIC_V4 = " ip address 198.51.100.1 255.255.255.0\n"
_STATIC_V6 = " ipv6 address 2001:db8::1/64\n"
_LOCAL = " ipv6 address fe80::1 link-local\n"
_ROUTED = " no switchport\n"
_DHCPV6_LINES = ["ipv6 address link-local", "ipv6 dhcp"]


def _job(*stanzas: tuple[str, str], target: str = "aruba_aoscx", port_map: dict[str, str | None] | None = None):
    text = "hostname sw\n!\nvlan 10,20,30\n!\n" + "".join(
        f"interface {name}\n{lines}!\n" for name, lines in stanzas
    )
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text + "end\n",
        port_rename_map=port_map or {},
    )


def _stanzas(rendered: str, name: str) -> list[list[str]]:
    """The lines of each stanza of *name*, a comment line cut to what it
    says is not written."""
    found = []
    for part in rendered.split(f"\ninterface {name}\n")[1:]:
        lines = []
        for line in part.splitlines():
            if not line.startswith("    "):
                break
            lines.append(line.strip())
        found.append(lines)
    return found


def _is_said(line: str, form: str, why: str) -> bool:
    return line.startswith("! review: ") and f"`{form}` is not written" in line and why in line


@pytest.mark.parametrize(("lines", "written"), [
    (_V4, ["ip dhcp"]),
    (_DHCP, _DHCPV6_LINES),
    (_AUTO, ["ipv6 address autoconfig"]),
    (_V4 + _DHCP, ["ip dhcp", *_DHCPV6_LINES]),
    (_V4 + _AUTO, ["ip dhcp", "ipv6 address autoconfig"]),
    (_STATIC_V4 + _AUTO, ["ipv6 address autoconfig", "ip address 198.51.100.1/24"]),
    (_V4 + _STATIC_V6, ["ip dhcp", "ipv6 address 2001:db8::1/64"]),
    # The client wants a link-local address, and this one is.
    (_DHCP + _LOCAL, ["ipv6 dhcp", "ipv6 address link-local fe80::1/64"]),
])
def test_a_vlan_interface_has_the_client(lines: str, written: list[str]) -> None:
    job = _job(("Vlan20", lines))
    assert _stanzas(job.rendered, "vlan 20") == [["no shutdown", *written]]
    assert job.status.value == "completed", job.warnings
    # And the output, read again, says what the source says.
    source = _the(get_codec("cisco_iosxe_cli").parse(f"interface Vlan20\n{lines}!\nend\n"), "Vlan20")
    again = _the(get_codec("aruba_aoscx").parse(job.rendered), "vlan 20")
    assert (again.dhcp_client, again.dhcp_client_v6) == (source.dhcp_client, source.dhcp_client_v6)


def _the(tree: CanonicalIntent, name: str) -> CanonicalInterface:
    (iface,) = [i for i in tree.interfaces if i.name == name]
    return iface


@pytest.mark.parametrize(("client", "static", "form"), [
    (_V4, _STATIC_V4, "ip dhcp"),
    (_DHCP, _STATIC_V6, "ipv6 dhcp"),
    (_AUTO, _STATIC_V6, "ipv6 address autoconfig"),
    # HPE: an address behind `link-local` turns the making of one off.
    (_AUTO, _LOCAL, "ipv6 address autoconfig"),
])
@pytest.mark.parametrize("apart", [False, True])
@pytest.mark.parametrize("client_first", [False, True])
def test_no_client_beside_a_static_address(
    client: str, static: str, form: str, apart: bool, client_first: bool,
) -> None:
    first, second = (client, static) if client_first else (static, client)
    stanzas = [("Vlan20", first), ("Vlan20", second)] if apart else [("Vlan20", first + second)]
    job = _job(*stanzas)
    lines = [line for stanza in _stanzas(job.rendered, "vlan 20") for line in stanza]
    said = [line for line in lines if _is_said(line, form, "choose one")]
    assert len(said) == 1 and form not in lines, job.rendered
    assert sum("address" in line and not line.startswith("!") for line in lines) == 1
    assert job.status.value == "partial"
    # The next VLAN can be the client that this one is not.
    job = _job(*stanzas, ("Vlan30", client))
    assert form in _stanzas(job.rendered, "vlan 30")[0]


@pytest.mark.parametrize(("client", "form", "release"), [
    (_V4, "ip dhcp", "AOS-CX 10.13"), (_DHCP, "ipv6 dhcp", "AOS-CX 10.16"),
])
def test_the_first_vlan_of_the_output_has_the_client(client: str, form: str, release: str) -> None:
    job = _job(("Vlan30", client), ("Vlan20", client), ("Vlan10", client))
    assert form in _stanzas(job.rendered, "vlan 10")[0]
    for name in ("vlan 20", "vlan 30"):
        (lines,) = _stanzas(job.rendered, name)
        assert len(lines) == 2 and _is_said(lines[1], form, "vlan 10 has it here"), lines
        assert release in lines[1]
    assert job.status.value == "partial"
    # One stanza more of the VLAN that has it is not another VLAN.
    job = _job(("Vlan10", client), ("Vlan10", " description a\n" + client))
    assert job.rendered.count(f"    {form}\n") == 1 and "review:" not in job.rendered
    assert job.status.value == "completed", job.warnings


_DOWN = " shutdown\n"


@pytest.mark.parametrize(("client", "form"), [(_V4, "ip dhcp"), (_DHCP, "ipv6 dhcp")])
def test_an_interface_that_is_shut_down_goes_last(client: str, form: str) -> None:
    """Its client asks for nothing, and one that is up would have none."""
    job = _job(("Vlan10", _DOWN + client), ("Vlan20", client), ("Vlan30", client))
    assert form in _stanzas(job.rendered, "vlan 20")[0]
    for name in ("vlan 10", "vlan 30"):
        (lines,) = _stanzas(job.rendered, name)
        assert len(lines) == 2 and _is_said(lines[1], form, "vlan 20 has it here"), lines
    assert job.status.value == "partial"
    # Where each is shut down the first has it, as where each is up.
    job = _job(("Vlan10", _DOWN + client), ("Vlan20", _DOWN + client))
    assert _stanzas(job.rendered, "vlan 10")[0][0] == "shutdown"
    assert form in _stanzas(job.rendered, "vlan 10")[0]
    assert _is_said(_stanzas(job.rendered, "vlan 20")[0][1], form, "vlan 10 has it here")


@pytest.mark.parametrize(("client", "static", "form"), [
    (_V4, _STATIC_V4, "ip dhcp"), (_DHCP, _STATIC_V6, "ipv6 dhcp"),
])
def test_one_with_an_address_takes_no_place(client: str, static: str, form: str) -> None:
    """It is written without the client, so it is not the one that has it."""
    job = _job(("Vlan10", client + static), ("Vlan20", _DOWN + client), ("Vlan30", _DOWN + client))
    assert form in _stanzas(job.rendered, "vlan 20")[0]
    assert _is_said(_stanzas(job.rendered, "vlan 30")[0][1], form, "vlan 20 has it here")


@pytest.mark.parametrize(("name", "lines"), [
    # A port has no `ipv6 dhcp`, and neither has a VLAN interface that is
    # written as a switched port.
    ("GigabitEthernet1/0/5", _ROUTED + _DHCP),
    ("Vlan10", " switchport mode access\n" + _DHCP),
])
def test_one_that_is_written_no_client_takes_no_place(name: str, lines: str) -> None:
    job = _job((name, lines), ("Vlan20", _DOWN + _DHCP))
    assert _stanzas(job.rendered, "vlan 20") == [["shutdown", *_DHCPV6_LINES]]


@pytest.mark.parametrize(("client", "form"), [(_V4, "ip dhcp"), (_DHCP, "ipv6 dhcp")])
def test_a_name_in_capitals_is_the_same_interface(client: str, form: str) -> None:
    text = f"hostname sw\nvlan 10,20\n!\ninterface Vlan10\n shutdown\n{client}!\ninterface Vlan20\n{client}!\nend\n"
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("aruba_aoscx"), text,
        port_rename_map={"Vlan10": "VLAN 10", "Vlan20": "VLAN 20"},
    )
    assert form in _stanzas(job.rendered, "VLAN 20")[0]
    assert _is_said(_stanzas(job.rendered, "VLAN 10")[0][1], form, "VLAN 20 has it here")


def test_a_client_in_the_stanza_that_is_not_shut_is_shut_all_the_same() -> None:
    job = _job(("Vlan10", _DOWN), ("Vlan10", _V4), ("Vlan20", _V4))
    assert "ip dhcp" in _stanzas(job.rendered, "vlan 20")[0]


def test_the_two_families_are_counted_apart() -> None:
    job = _job(("Vlan10", _V4), ("Vlan20", _DHCP), ("GigabitEthernet1/0/5", _ROUTED + _AUTO))
    assert _stanzas(job.rendered, "vlan 10") == [["no shutdown", "ip dhcp"]]
    assert _stanzas(job.rendered, "vlan 20") == [["no shutdown", *_DHCPV6_LINES]]
    assert _stanzas(job.rendered, "1/1/5") == [["no shutdown", "ipv6 address autoconfig"]]
    assert job.status.value == "completed", job.warnings


@pytest.mark.parametrize("count", [15, 16])
def test_fifteen_addresses_from_advertisements(count: int) -> None:
    # One beside an address takes no place among them.
    beside = ("Vlan10", _AUTO + _STATIC_V6)
    ports = [(f"GigabitEthernet1/0/{n}", _ROUTED + _AUTO) for n in range(1, count + 1)]
    job = _job(beside, *ports)
    assert job.rendered.count("\n    ipv6 address autoconfig\n") == 15
    said = [line for line in job.rendered.splitlines() if "at most 15 such" in line]
    assert len(said) == count - 15
    if said:
        assert _stanzas(job.rendered, "1/1/16")[0][1:] == [said[0].strip()]


@pytest.mark.parametrize(("extra", "why"), [
    ([("GigabitEthernet1/0/5", " switchport mode access\n switchport access vlan 20\n" + _AUTO)],
     "written as a switched one"),
    ([("GigabitEthernet1/0/5", _ROUTED + " channel-group 5 mode active\n" + _AUTO), ("Port-channel5", _ROUTED)],
     "a member of a LAG"),
    # The LAG is stated in another stanza of the port.
    ([("GigabitEthernet1/0/5", _ROUTED + _AUTO),
      ("GigabitEthernet1/0/5", " channel-group 5 mode active\n"), ("Port-channel5", _ROUTED)],
     "a member of a LAG"),
    ([("GigabitEthernet1/0/5", _ROUTED + _AUTO),
      ("GigabitEthernet1/0/5.20", " encapsulation dot1Q 20\n" + _STATIC_V4)],
     "a port that has sub-interfaces"),
])
def test_a_port_that_takes_no_address_has_no_client(extra: list[tuple[str, str]], why: str) -> None:
    job = _job(*extra)
    lines = [line for stanza in _stanzas(job.rendered, "1/1/5") for line in stanza]
    assert "ipv6 address autoconfig" not in lines
    assert sum(_is_said(line, "ipv6 address autoconfig", why) for line in lines) == 1, lines
    assert job.status.value == "partial"


def test_a_port_with_a_switched_stanza_first_has_the_client_in_the_other() -> None:
    """Two stanzas of one name in the output, as a port map makes them."""
    names = ("GigabitEthernet1/0/5", "GigabitEthernet1/0/6")
    job = _job(
        (names[0], " switchport mode access\n switchport access vlan 20\n"), (names[1], _AUTO),
        port_map=dict.fromkeys(names, "1/1/5"),
    )
    switched, routed = _stanzas(job.rendered, "1/1/5")
    assert "no routing" in switched and not [line for line in switched if "autoconfig" in line]
    assert routed == ["no shutdown", "ipv6 address autoconfig"]


@pytest.mark.parametrize(("name", "lines", "says"), [
    ("GigabitEthernet1/0/5", _ROUTED + _V4, "an IPv4 address from a DHCP server"),
    ("GigabitEthernet1/0/5", _ROUTED + _DHCP, "an IPv6 address from a DHCP server"),
    ("Port-channel5", _ROUTED + _AUTO, "an IPv6 address from a router's advertisements"),
    ("GigabitEthernet1/0/5.20", " encapsulation dot1Q 20\n" + _AUTO,
     "an IPv6 address from a router's advertisements"),
])
def test_another_interface_has_a_row(name: str, lines: str, says: str) -> None:
    job = _job((name, lines))
    rows = [row for row in job.dropped_tier3_sections if f"takes {says}, which is not translated" in row]
    assert len(rows) == 1 and job.status.value == "partial"
    assert not re.search(r"^ +ip(?:v6)? (?:dhcp|address)", job.rendered, re.MULTILINE), job.rendered


_AOSCX = """!Version ArubaOS-CX FL.10.17.1000
hostname sw
vlan 1,10,20
interface vlan 10
    ip dhcp
    ipv6 address link-local
    ipv6 dhcp
interface vlan 20
    {twenty}
"""


def _aoscx(twenty: str, target: str = "aruba_aoscx"):
    return run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec(target), _AOSCX.format(twenty=twenty.replace("\n", "\n    ")),
        port_rename_map={},
    )


def test_a_config_from_aoscx_is_written_as_it_was() -> None:
    """10.17 takes both on several VLANs, and the switch that printed them
    has them."""
    job = _aoscx("ip dhcp\nipv6 dhcp")
    assert _stanzas(job.rendered, "vlan 10") == [["no shutdown", "ip dhcp", *_DHCPV6_LINES]]
    assert _stanzas(job.rendered, "vlan 20") == [["no shutdown", "ip dhcp", *_DHCPV6_LINES]]
    assert job.status.value == "completed", job.warnings
    job = _aoscx("ipv6 address autoconfig\nipv6 address link-local fe80::1/64")
    assert _stanzas(job.rendered, "vlan 20") == [
        ["no shutdown", "ipv6 address autoconfig", "ipv6 address link-local fe80::1/64"],
    ]
    assert job.status.value == "completed", job.warnings
    job = _aoscx("ipv6 address autoconfig\nipv6 address 2001:db8::1/64")
    assert _stanzas(job.rendered, "vlan 20") == [
        ["no shutdown", "ipv6 address autoconfig", "ipv6 address 2001:db8::1/64"],
    ]
    assert job.status.value == "completed", job.warnings


def test_aoscx_keeps_more_than_fifteen_of_its_own() -> None:
    text = "hostname sw\n" + "".join(
        f"interface 1/1/{n}\n    no shutdown\n    ipv6 address autoconfig\n" for n in range(1, 17)
    )
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec("aruba_aoscx"), text, port_rename_map={},
    )
    assert job.rendered.count("\n    ipv6 address autoconfig\n") == 16
    assert job.status.value == "completed", job.warnings


@pytest.mark.parametrize(("lines", "form"), [
    ("ip dhcp\nip address 198.51.100.1/24", "ip dhcp"),
    ("ipv6 dhcp\nipv6 address 2001:db8::1/64", "ipv6 dhcp"),
])
def test_aoscx_has_no_dhcp_client_beside_an_address_of_its_own(lines: str, form: str) -> None:
    job = _aoscx(lines)
    (written,) = _stanzas(job.rendered, "vlan 20")
    assert form not in written and sum(_is_said(line, form, "choose one") for line in written) == 1
    assert job.status.value == "partial"


@pytest.mark.parametrize(("lines", "clients"), [
    ("ip dhcp", (True, "")),
    ("IP DHCP", (True, "")),
    ("ip dhcp\nno ip dhcp", (False, "")),
    ("no ip dhcp\nip dhcp", (True, "")),
    ("ipv6 dhcp", (False, "dhcp6")),
    ("ipv6 dhcp\nno ipv6 dhcp", (False, "")),
    ("ipv6 dhcp\nipv6 address autoconfig\nno ipv6 dhcp", (False, "slaac")),
    ("ip dhcp snooping\nipv6 dhcp relay", (False, "")),
])
def test_the_clients_of_a_vlan_interface_are_read(lines: str, clients: tuple[bool, str]) -> None:
    text = _AOSCX.format(twenty=lines.replace("\n", "\n    "))
    iface = _the(get_codec("aruba_aoscx").parse(text), "vlan 20")
    assert (iface.dhcp_client, iface.dhcp_client_v6) == clients


def test_the_clients_reach_another_platform() -> None:
    job = _aoscx("ip dhcp\nipv6 address autoconfig", "cisco_iosxe_cli")
    ten = job.rendered.split("\ninterface Vlan10\n")[1].split("!")[0]
    twenty = job.rendered.split("\ninterface Vlan20\n")[1].split("!")[0]
    assert " ip address dhcp\n" in ten and " ipv6 address dhcp\n" in ten
    assert " ip address dhcp\n" in twenty and " ipv6 address autoconfig\n" in twenty


@pytest.mark.parametrize(("lines", "rows"), [
    ("ipv6 address link-local", 1),
    ("ipv6 address link-local\nno ipv6 address link-local", 0),
    ("no ipv6 address link-local", 0),
    ("ipv6 address link-local\nno ipv6 enable", 1),
    ("ipv6 address link-local\nipv6 dhcp", 0),
    ("ipv6 address link-local\nipv6 address 2001:db8::1/64", 0),
])
def test_a_link_local_address_the_switch_makes_is_named(lines: str, rows: int) -> None:
    job = _aoscx(lines, "cisco_iosxe_cli")
    named = [row for row in job.dropped_tier3_sections if "ipv6 address link-local -- IPv6 runs on the" in row]
    assert len(named) == rows
    assert job.status.value == ("partial" if rows else "completed"), job.warnings


@pytest.mark.parametrize("line", ["ip dhcp", "no ip dhcp"])
def test_a_port_keeps_its_row(line: str) -> None:
    text = f"hostname sw\ninterface 1/1/5\n    no shutdown\n    {line}\n"
    tree = get_codec("aruba_aoscx").parse(text)
    named = [row for row in tree.dropped_tier3_sections if "(1/1/5) is not read" in row]
    assert len(named) == (line == "ip dhcp") and not _the(tree, "1/1/5").dhcp_client


@pytest.mark.parametrize("target", ["aruba_aoscx", "arista_eos", "juniper_junos"])
@pytest.mark.parametrize(("header", "line"), [
    ("interface 1/1/5", "ip dhcp"),
    ("interface lag 5", "ip dhcp"),
    ("interface loopback 5", "ip dhcp"),
    ("interface 1/1/5", "ip static 198.51.100.10/24"),
])
def test_an_address_not_read_holds_the_job(header: str, line: str, target: str) -> None:
    """The switch gives the interface an address, and the output does not."""
    def job(*lines: str):
        body = "".join(f"    {each}\n" for each in lines)
        return run_plan_with_checked_names(
            get_codec("aruba_aoscx"), get_codec(target), f"hostname sw\n{header}\n{body}",
            port_rename_map={},
        )
    assert job("no shutdown").status.value == "completed"
    held = job("no shutdown", line)
    assert held.status.value == "partial"
    assert [row.endswith("the job is partial for this") for row in held.dropped_tier3_sections] == [True]
    if line == "ip dhcp":
        # The later statement holds, in either order and in another stanza.
        assert job(line, "no ip dhcp").status.value == "completed"
        assert job(line, "exit\n" + header, "no ip dhcp").status.value == "completed"
        assert job("no ip dhcp", line).status.value == "partial"


def test_the_management_port_is_read_and_written_as_before() -> None:
    text = "hostname sw\ninterface mgmt\n    no shutdown\n    ip dhcp\n"
    assert _the(get_codec("aruba_aoscx").parse(text), "mgmt").dhcp_client
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec("aruba_aoscx"), text + "interface vlan 10\n    ip dhcp\n",
        port_rename_map={},
    )
    assert _stanzas(job.rendered, "mgmt") == [["no shutdown", "ip dhcp"]]
    # From another vendor too the port takes no VLAN's place.
    job = _job(("Vlan10", _V4), ("GigabitEthernet0/0", _V4))
    assert "ip dhcp" in _stanzas(job.rendered, "vlan 10")[0]


def test_a_client_aoscx_has_no_line_for_has_a_row() -> None:
    iface = CanonicalInterface(name="vlan 20", dhcp_client_v6="track6")
    assert get_codec("aruba_aoscx").clients_left_out(iface) == ("ipv6",)
    rendered = get_codec("aruba_aoscx").render(CanonicalIntent(hostname="sw", interfaces=[iface]))
    assert _stanzas(rendered, "vlan 20") == [["no shutdown"]]
