"""An IPv6 address the device makes itself is in no output, and is
named; and a port whose only address is left out is still routed.

``ipv6 address 2001:db8:5::/64 eui-64`` states a prefix, and the device
makes the last 64 bits from its own hardware address.  Up to 0.9.0 three
parsers read the prefix as the address of the interface, and seven read
nothing and said nothing, in jobs that could say ``completed``.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs._made_addresses import MadeAddresses
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PREFIX = "2001:db8:5::/64"
_HOLDS = "; the job is partial for this"

#: By source: a config with one interface (``{}`` is where its lines go),
#: the interface's name, an address as the platform writes it, and the
#: address the device makes with the end of the row's statement.
_SOURCES = {
    "cisco_iosxe_cli": (
        "version 17.9\nhostname r1\n!\ninterface GigabitEthernet0/0/1\n{}!\nend\n",
        "GigabitEthernet0/0/1", " ipv6 address {}\n", f" ipv6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "arista_eos": (
        "hostname r1\n!\ninterface Ethernet1\n   no switchport\n{}!\nend\n",
        "Ethernet1", "   ipv6 address {}\n", f"   ipv6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "cisco_nxos": (
        "hostname r1\n\ninterface Ethernet1/1\n  no switchport\n{}\n",
        "Ethernet1/1", "  ipv6 address {}\n", f"  ipv6 address {PREFIX} eui64\n", "eui64",
    ),
    "cisco_iosxr": (
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n{}!\nend\n",
        "GigabitEthernet0/0/0/1", " ipv6 address {}\n", f" ipv6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "dell_os10": (
        "hostname r1\n!\ninterface ethernet1/1/1\n no shutdown\n no switchport\n{}!\n",
        "ethernet1/1/1", " ipv6 address {}\n", f" ipv6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "aruba_aoss": (
        'hostname "r1"\nvlan 10\n   name "a"\n   untagged 1\n{}   exit\n',
        "Vlan10", "   ipv6 address {}\n", f"   ipv6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "aruba_aoscx": (
        "hostname r1\ninterface 1/1/1\n    no shutdown\n{}",
        "1/1/1", "    ipv6 address {}\n", f"    ipv6 address {PREFIX} eui64\n", "eui64",
    ),
    "mikrotik_routeros": (
        "/ipv6 address\n{}/system identity\nset name=r1\n",
        "ether1", "add address={} interface=ether1\n",
        f"add address={PREFIX} eui-64=yes interface=ether1\n", "eui-64=yes",
    ),
    "juniper_junos": (
        "set system host-name r1\n{}",
        "ge-0/0/1", "set interfaces ge-0/0/1 unit 0 family inet6 address {}\n",
        f"set interfaces ge-0/0/1 unit 0 family inet6 address {PREFIX} eui-64\n", "eui-64",
    ),
    "vyos": (
        "set system host-name r1\n{}",
        "eth1", "set interfaces ethernet eth1 address {}\n",
        f"set interfaces ethernet eth1 ipv6 address eui64 {PREFIX}\n", "eui64",
    ),
}
#: The targets whose output says of a port that it is routed in a line
#: of its own, whatever the source.
_WITH_LINE = ("arista_eos", "cisco_nxos", "dell_os10")
_COMMENT = ("!", "#", ";", "/*")


def _job(source: str, text: str, target: str = "arista_eos"):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _made(source: str, *, ordinary: bool = False) -> str:
    config, _port, address, made, _word = _SOURCES[source]
    return config.format(made + (address.format("2001:db8:7::1/64") if ordinary else ""))


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "the device makes" in row]


def _lines(job) -> str:
    """The output without its comment lines."""
    return "\n".join(
        line for line in job.rendered.splitlines() if not line.lstrip().startswith(_COMMENT)
    )


def test_every_public_codec_whose_parser_reads_a_cli_is_asked() -> None:
    assert set(list_public_codecs()) - set(_SOURCES) == {
        # Neither has the statement in its form of a config.
        "cisco_iosxe", "fortigate_cli", "opnsense",
    }


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_the_config_with_an_ordinary_address_holds_nothing(source: str) -> None:
    """What the other tests compare with."""
    config, _port, address, _made_line, _word = _SOURCES[source]
    job = _job(source, config.format(address.format("2001:db8:7::1/64")))
    assert (job.status.value, _rows(job)) == ("completed", [])
    assert "2001:db8:7::1/64" in _lines(job)


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_it_is_in_no_output_and_is_named(source: str) -> None:
    port, word = _SOURCES[source][1], _SOURCES[source][4]
    for target in list_public_codecs():
        job = _job(source, _made(source), target)
        assert job.rendered, target
        assert "2001:db8:5" not in _lines(job), target
        assert job.status.value == "partial", target
        (row,) = _rows(job)
        assert row.startswith(f"interface {port}: ipv6 address {PREFIX} {word} -- "), target
        assert row.endswith(_HOLDS), target


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_the_ordinary_address_beside_it_is_translated(source: str) -> None:
    job = _job(source, _made(source, ordinary=True))
    assert "2001:db8:7::1/64" in _lines(job)
    assert "2001:db8:5" not in _lines(job)
    assert len(_rows(job)) == 1


@pytest.mark.parametrize("target", _WITH_LINE)
@pytest.mark.parametrize("source", sorted(set(_SOURCES) - {"aruba_aoss"}))
def test_the_port_stays_routed(source: str, target: str) -> None:
    job = _job(source, _made(source), target)
    assert re.search(r"^\s+no switchport$", job.rendered, re.M)


@pytest.mark.parametrize("source", ["aruba_aoscx", "cisco_iosxr", "juniper_junos", "vyos"])
def test_the_port_is_listed_on_iosxe(source: str) -> None:
    """An IOS-XE output for no declared device has the line on no port:
    a comment line lists the ports that need it on a Catalyst."""
    job = _job(source, _made(source), "cisco_iosxe_cli")
    (port,) = re.findall(r"^interface (\S+)$", job.rendered, re.M)
    (listed,) = [line for line in job.rendered.splitlines() if "no switchport" in line]
    assert listed.startswith("!")
    assert f": {port}." in listed


@pytest.mark.parametrize("lines", [f" ipv6 address {PREFIX} eui-64\n", " ip unnumbered Loopback0\n"])
def test_iosxe_gets_back_the_lines_it_has(lines: str) -> None:
    """A router's port is routed with no line for it, and the router
    does not take one."""
    config = _SOURCES["cisco_iosxe_cli"][0]
    assert "no switchport" not in _job(
        "cisco_iosxe_cli", config.format(lines), "cisco_iosxe_cli").rendered
    stated = _job("cisco_iosxe_cli", config.format(" no switchport\n" + lines), "cisco_iosxe_cli")
    assert re.search(r"^ no switchport$", stated.rendered, re.M)


@pytest.mark.parametrize(("source", "port"), [
    ("arista_eos", "Management1"), ("cisco_nxos", "mgmt0"), ("cisco_iosxr", "MgmtEth0/RP0/CPU0/0"),
    ("dell_os10", "mgmt1/1/1"),
])
@pytest.mark.parametrize("target", _WITH_LINE)
def test_a_management_port_has_no_such_line(source: str, port: str, target: str) -> None:
    text = f"hostname r1\n!\ninterface {port}\n  ipv6 address {PREFIX} eui-64\n!\n"
    job = _job(source, text, target)
    assert _rows(job)
    assert "no switchport" not in job.rendered


@pytest.mark.parametrize("target", _WITH_LINE)
@pytest.mark.parametrize(("source", "lines"), [
    ("cisco_iosxe_cli", " ip unnumbered Loopback0\n"),
    ("cisco_iosxr", " ipv4 unnumbered Loopback0\n"),
    ("juniper_junos", "set interfaces ge-0/0/1 unit 0 family inet unnumbered-address lo0.0\n"),
])
def test_a_port_that_borrows_its_address_stays_routed(source: str, lines: str, target: str) -> None:
    job = _job(source, _SOURCES[source][0].format(lines), target)
    assert re.search(r"^\s+no switchport$", job.rendered, re.M)


@pytest.mark.parametrize("spelling", ["eui-64", "eui64", "EUI-64", "eui-64 tag 5", "tag 5 eui-64"])
@pytest.mark.parametrize("source", [
    "cisco_iosxe_cli", "arista_eos", "cisco_nxos", "cisco_iosxr", "dell_os10", "aruba_aoss",
    "aruba_aoscx",
])
def test_each_spelling_is_read(source: str, spelling: str) -> None:
    tree = get_codec(source).parse(_SOURCES[source][0].format(f"  ipv6 address {PREFIX} {spelling}\n"))
    (row,) = [row for row in tree.dropped_tier3_sections if "the device makes" in row]
    assert f"ipv6 address {PREFIX} eui" in row
    assert not [a for i in tree.interfaces for a in i.ipv6_addresses]


def test_an_access_port_is_not_made_a_routed_one() -> None:
    text = (
        "hostname r1\n!\ninterface Ethernet1\n   switchport access vlan 10\n"
        f"   ipv6 address {PREFIX} eui-64\n!\nend\n"
    )
    job = _job("arista_eos", text)
    assert "no switchport" not in job.rendered
    assert len(_rows(job)) == 1


def test_a_vlan_interface_and_a_loopback_have_no_port_line() -> None:
    text = "version 17.9\nhostname r1\n!\n" + "".join(
        f"interface {name}\n ipv6 address {PREFIX} eui-64\n!\n" for name in ("Vlan20", "Loopback0")
    )
    job = _job("cisco_iosxe_cli", text + "end\n")
    assert "no switchport" not in job.rendered
    assert len(_rows(job)) == 2


class TestLinkLocalOnly:
    """``ipv6 address use-link-local-only`` of NX-OS."""

    TEXT = "hostname r1\n\ninterface Ethernet1/1\n  no switchport\n{}\n"

    def test_it_is_named_and_holds_the_job(self) -> None:
        job = _job("cisco_nxos", self.TEXT.format("  ipv6 address use-link-local-only\n"))
        (row,) = [row for row in job.dropped_tier3_sections if "use-link-local-only" in row]
        assert row.startswith("interface Ethernet1/1: ipv6 address use-link-local-only -- ")
        assert row.endswith(_HOLDS)
        assert job.status.value == "partial"
        assert re.search(r"^\s+no switchport$", job.rendered, re.M)

    def test_ahead_of_a_client_it_has_no_row(self) -> None:
        """NX-OS wants the line there, and the client turns IPv6 on."""
        both = ["  ipv6 address use-link-local-only\n", "  ipv6 address dhcp\n"]
        for lines in (both, both[::-1]):
            job = _job("cisco_nxos", self.TEXT.format("".join(lines)))
            assert not [row for row in job.dropped_tier3_sections if "use-link-local-only" in row]
            [iface] = [i for i in get_codec("cisco_nxos").parse(self.TEXT.format("".join(lines))).interfaces
                       if i.name == "Ethernet1/1"]
            assert iface.dhcp_client_v6 == "dhcp6"
        # The row of an address the switch makes from a prefix stays.
        job = _job("cisco_nxos", self.TEXT.format("".join([*both, "  ipv6 address 2001:db8:7::/64 eui64\n"])))
        (row,) = [row for row in job.dropped_tier3_sections if "interface Ethernet1/1: ipv6" in row]
        assert "2001:db8:7::/64" in row

    def test_the_port_without_it_holds_nothing(self) -> None:
        job = _job("cisco_nxos", self.TEXT.format("  ipv6 address 2001:db8:7::1/64\n"))
        assert job.status.value == "completed"


class TestRouterOS:
    def test_an_address_the_export_has_filled_in_is_left_out_as_stated(self) -> None:
        stated = "2001:db8:5:0:211:22ff:fe33:4455/64"
        job = _job("mikrotik_routeros",
                   f"/ipv6 address\nadd address={stated} eui-64=yes interface=ether1\n/system identity\nset name=r1\n")
        assert "2001:db8:5" not in _lines(job)
        (row,) = _rows(job)
        assert f"ipv6 address {stated} eui-64=yes" in row

    def test_eui_64_no_is_an_ordinary_address(self) -> None:
        job = _job("mikrotik_routeros",
                   "/ipv6 address\nadd address=2001:db8:7::1/64 eui-64=no interface=ether1\n")
        assert (_rows(job), "2001:db8:7::1/64" in _lines(job)) == ([], True)

    def test_one_that_is_disabled_has_the_row_of_a_disabled_address(self) -> None:
        job = _job("mikrotik_routeros",
                   f"/ipv6 address\nadd address={PREFIX} disabled=yes eui-64=yes interface=ether1\n")
        assert _rows(job) == []
        assert [row for row in job.dropped_tier3_sections if "disabled" in row]


class TestJunos:
    UNIT = "set interfaces ge-0/0/1 unit 0 family inet6 address "

    def test_another_line_of_the_same_address_does_not_bring_it_back(self) -> None:
        for lines in ([" eui-64", " preferred"], [" preferred", " eui-64"]):
            text = "".join(f"{self.UNIT}{PREFIX}{end}\n" for end in lines)
            job = _job("juniper_junos", "set system host-name r1\n" + text)
            assert "2001:db8:5" not in _lines(job)
            assert len(_rows(job)) == 1

    def test_the_form_with_braces(self) -> None:
        text = (
            "system {\n    host-name r1;\n}\ninterfaces {\n    ge-0/0/1 {\n        unit 0 {\n"
            f"            family inet6 {{\n                address {PREFIX} {{\n"
            "                    eui-64;\n                }\n            }\n        }\n    }\n}\n"
        )
        job = _job("juniper_junos", text)
        assert "2001:db8:5" not in _lines(job)
        assert len(_rows(job)) == 1

    def test_the_ports_of_a_range_have_a_row_each(self) -> None:
        job = _job("juniper_junos", (
            "set system host-name r1\n"
            "set interfaces interface-range R member ge-0/0/1\n"
            "set interfaces interface-range R member ge-0/0/2\n"
            f"set interfaces interface-range R unit 0 family inet6 address {PREFIX} eui-64\n"
        ))
        assert [row.split(":")[0] for row in _rows(job)] == ["interface ge-0/0/1", "interface ge-0/0/2"]
        assert len(re.findall(r"^\s+no switchport$", job.rendered, re.M)) == 2

    def test_a_unit_that_is_a_vlans_interface(self) -> None:
        job = _job("juniper_junos", (
            "set system host-name r1\nset vlans a vlan-id 10\nset vlans a l3-interface irb.10\n"
            "set interfaces irb unit 10 family inet address 192.0.2.1/24\n"
            f"set interfaces irb unit 10 family inet6 address {PREFIX} eui-64\n"
        ))
        assert "192.0.2.1/24" in job.rendered
        assert "2001:db8:5" not in _lines(job)
        assert [row.split(":")[0] for row in _rows(job)] == ["interface irb.10"]


def test_a_vif_of_vyos_has_a_row_under_its_own_name() -> None:
    job = _job("vyos", (
        "interfaces {\n    ethernet eth1 {\n        vif 10 {\n            ipv6 {\n                address {\n"
        f"                    eui64 {PREFIX}\n                }}\n            }}\n        }}\n    }}\n}}\n"
    ))
    assert [row.split(":")[0] for row in _rows(job)] == ["interface eth1.10"]


def test_a_vrrp_group_beside_it_is_translated() -> None:
    """The group's address is one the config states."""
    job = _job("mikrotik_routeros", (
        "/interface vrrp\nadd interface=ether1 name=vrrp1 v3-protocol=ipv6 version=3 vrid=5\n"
        f"/ipv6 address\nadd address={PREFIX} eui-64=yes interface=ether1\n"
        "add address=2001:db8:5::9/64 interface=vrrp1\n"
    ))
    assert "vrrp 5 ipv6 2001:db8:5::9" in job.rendered
    assert len(_rows(job)) == 1


def test_no_row_shows_a_text_that_is_no_address() -> None:
    made = MadeAddresses()
    assert made.line("Ethernet1", "ipv6 address Zebra7 eui-64")
    (row,) = made.rows()
    assert "zebra7" not in row.lower()
    assert "(an address not shown) eui-64" in row


def test_a_prefix_stated_twice_is_one_row_and_the_rows_are_bounded() -> None:
    made = MadeAddresses()
    for number in range(LEFT_OUT_ROWS_SHOWN + 5):
        for _ in range(2):
            made.line(f"Ethernet{number}", f"ipv6 address {PREFIX} eui-64")
    rows = made.rows()
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[-1] == (
        "interface ...: 5 more IPv6 addresses the device makes itself; not listed" + _HOLDS
    )
