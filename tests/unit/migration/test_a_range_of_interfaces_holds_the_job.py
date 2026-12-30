"""A header that names more than one interface, with lines under it,
holds the job.

``interface range Ethernet1/5-8`` with ``shutdown`` under it states a
fact of four ports.  No parser but Dell OS10's reads one, and up to
0.9.0 the header was a row of what was not translated in a job that
could say ``completed``: a port with a stanza of its own was in the
output without the lines the range gives it, up where the source has it
shut.  Three parsers read such a header for ONE interface where the
range stands in the place of a name: IOS-XE and IOS XR ``interface
GigabitEthernet1/0/1 - 2`` was port 1 alone, AOS-CX ``interface lag
1-2`` LAG 1 and ``interface vlan 10,12`` VLAN 10.

The headers and the names here are typed by hand.  Whether IOS-XE, IOS
XR and AOS-CX take a range with no ``range`` in front of it is not
established; the text names several interfaces all the same.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

COMPLETED, PARTIAL = MigrationJobStatus.completed, MigrationJobStatus.partial

#: A config of one routed port in each grammar, ahead of the stanza a
#: test puts under it, and the port's name.
_PORT = {
    "arista_eos": (
        "hostname s1\n!\ninterface Ethernet5\n   no switchport\n   ip address 192.0.2.1/24\n!\n",
        "Ethernet5",
    ),
    "aruba_aoscx": (
        "!Version ArubaOS-CX FL.10.07\nhostname s1\ninterface 1/1/5\n    no shutdown\n    ip address 192.0.2.1/24\n",
        "1/1/5",
    ),
    "cisco_iosxe_cli": (
        "hostname s1\n!\ninterface GigabitEthernet1/0/5\n ip address 192.0.2.1 255.255.255.0\n!\n",
        "GigabitEthernet1/0/5",
    ),
    "cisco_iosxr": (
        "!! IOS XR Configuration 7.5.2\nhostname s1\n"
        "interface GigabitEthernet0/0/0/5\n ipv4 address 192.0.2.1 255.255.255.0\n!\n",
        "GigabitEthernet0/0/0/5",
    ),
    "cisco_nxos": (
        "!Command: show running-config\nhostname s1\n\n"
        "interface Ethernet1/5\n  no switchport\n  ip address 192.0.2.1/24\n  no shutdown\n\n",
        "Ethernet1/5",
    ),
    "dell_os10": (
        "hostname s1\n!\ninterface ethernet1/1/5\n no shutdown\n no switchport\n ip address 192.0.2.1/24\n!\n",
        "ethernet1/1/5",
    ),
}
SOURCES = sorted(_PORT)

#: The headers of each grammar that name several interfaces.  (An OS10
#: ``interface range`` of Ethernet ports is read port by port:
#: ``codecs/dell_os10/test_interface_range.py``.)
_SEVERAL = {
    "arista_eos": [
        "interface Ethernet5-6", "interface Ethernet 5 - 6", "interface Ethernet5,7",
        "interface Ethernet5 , 7", "interface range Ethernet5-6", "interface Vlan10-12", "interface Port-Channel1-2",
    ],
    "aruba_aoscx": [
        "interface 1/1/5-1/1/6", "interface 1/1/5 - 1/1/6", "interface 1/1/5,1/1/7", "interface 1/1/5 , 1/1/7",
        "interface range 1/1/5-1/1/6", "interface lag 1-2", "interface lag 1,3", "interface vlan 10-12",
        "interface vlan 10,12", "interface vlan10-12",
    ],
    "cisco_iosxe_cli": [
        "interface GigabitEthernet1/0/5-6", "interface GigabitEthernet1/0/5 - 6",
        "interface GigabitEthernet1/0/5,GigabitEthernet1/0/7", "interface GigabitEthernet1/0/5 , GigabitEthernet1/0/7",
        "interface GigabitEthernet 1/0/5 - 6", "interface range GigabitEthernet1/0/5 - 6",
        "interface vlan 10-12", "interface Vlan10,12", "interface Port-channel1-2",
    ],
    "cisco_iosxr": [
        "interface GigabitEthernet0/0/0/5-6", "interface GigabitEthernet0/0/0/5 - 6",
        "interface GigabitEthernet0/0/0/5,GigabitEthernet0/0/0/7", "interface range GigabitEthernet0/0/0/5 - 6",
        "interface Bundle-Ether1-2", "interface Bundle-Ether 1 - 2",
    ],
    "cisco_nxos": [
        "interface Ethernet1/5-6", "interface Ethernet1/5 - 6", "interface Ethernet1/5,Ethernet1/7",
        "interface Ethernet1/5 , Ethernet1/7", "interface range Ethernet1/5-6", "interface vlan 10-12",
        "interface port-channel1-2",
    ],
    "dell_os10": [
        "interface ethernet1/1/5-1/1/6", "interface ethernet 1/1/5 - 1/1/6", "interface ethernet1/1/5,1/1/7",
        "interface range port-channel 1-2", "interface range vlan 10-12", "interface vlan 10-12",
    ],
}
_HEADERS = [(source, header) for source in SOURCES for header in _SEVERAL[source]]

#: Names of ONE interface with a hyphen, a comma or a number after them,
#: and the name the parser gives each.
_ONE = [
    ("aruba_aoscx", "interface lag 1 multi-chassis", "lag 1"),
    ("aruba_aoscx", "interface 1/1/6", "1/1/6"),
    ("aruba_aoscx", "interface 1/1/6 ! was 1-2, 4", "1/1/6"),
    ("aruba_aoscx", "interface 1/1/1:1", "1/1/1:1"),
    ("aruba_aoscx", "interface vlan 10", "vlan 10"),
    ("cisco_iosxe_cli", "interface Port-channel1", "Port-channel1"),
    ("cisco_iosxe_cli", "interface port-channel 1", "port-channel1"),
    ("cisco_iosxe_cli", "interface mgmt-0", "mgmt-0"),
    ("cisco_iosxe_cli", "interface GigabitEthernet0/0/0.100 point-to-point", "GigabitEthernet0/0/0.100"),
    ("cisco_iosxe_cli", "interface Tunnel1 multipoint", "Tunnel1"),
    ("cisco_iosxr", "interface Bundle-Ether1", "Bundle-Ether1"),
    ("cisco_iosxr", "interface Bundle-Ether 1", "Bundle-Ether1"),
    ("cisco_iosxr", "interface tunnel-te1", "tunnel-te1"),
    ("cisco_iosxr", "interface tunnel-ip 1", "tunnel-ip1"),
    ("cisco_nxos", "interface port-channel1", "port-channel1"),
    ("arista_eos", "interface Port-Channel1", "Port-Channel1"),
    ("dell_os10", "interface port-channel1", "port-channel1"),
]


def _row(header: str, lines: int) -> str:
    return (
        f"{header}: names more than one interface; {lines} line(s) under it are not in the "
        "output; the job is partial for this"
    )


def _job(source: str, *stanzas: str) -> MigrationJob:
    """The job of the source's one port and the *stanzas* after it, onto
    a target that writes such a port with nothing to say."""
    target = "cisco_nxos" if source == "arista_eos" else "arista_eos"
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), _PORT[source][0] + "".join(f"{s}\n!\n" for s in stanzas),
        port_rename_map={},
    )


def _rows(job: MigrationJob) -> list[str]:
    return [row for row in job.dropped_tier3_sections if row.startswith("interface")]


@pytest.mark.parametrize("source", SOURCES)
def test_the_config_alone_is_completed(source: str) -> None:
    """What every test below puts a stanza beside."""
    job = _job(source)
    assert job.status == COMPLETED, job.error
    assert _rows(job) == []


@pytest.mark.parametrize(("source", "header"), _HEADERS)
class TestAHeaderOfSeveral:
    def test_lines_under_it_hold_the_job(self, source: str, header: str) -> None:
        """One row with the header and the number of lines, a line no
        parser knows among them; nothing of the lines in a record, in
        the output or in the job."""
        job = _job(source, f"{header}\n shutdown\n description typed-under-it\n no-such-command typed-under-it")
        assert job.status == PARTIAL
        assert _rows(job) == [_row(header, 3)]
        assert "typed-under-it" not in job.model_dump_json()
        name = _PORT[source][1]
        tree = get_codec(source).parse(_PORT[source][0] + f"{header}\n shutdown\n!\n")
        assert [(iface.name, iface.enabled) for iface in tree.interfaces] == [(name, True)]
        assert tree.lags == []

    def test_nothing_under_it_holds_nothing(self, source: str, header: str) -> None:
        """An empty stanza, or one with a comment and its ``exit``: the
        output lacks nothing of it, and the row is the header."""
        for body in ("", "\n ! typed by hand\n !\n\n exit", "\n Exit"):
            job = _job(source, header + body)
            assert job.status == COMPLETED, (body, job.error)
            assert _rows(job) == [header]


@pytest.mark.parametrize("source", SOURCES)
def test_a_header_met_twice_is_one_row(source: str) -> None:
    header = _SEVERAL[source][0]
    job = _job(source, f"{header}\n shutdown", header, f"{header}\n mtu 9000\n description d")
    assert _rows(job) == [_row(header, 3)]


@pytest.mark.parametrize(("source", "header", "name"), _ONE)
def test_a_header_of_one_is_read(source: str, header: str, name: str) -> None:
    """A hyphen a letter stands beside is in a name, and words after a
    name are not a list of names."""
    tree = get_codec(source).parse(_PORT[source][0] + f"{header}\n description kept\n!\n")
    assert [iface.name for iface in tree.interfaces if iface.description == "kept"] == [name]
    assert not [row for row in tree.dropped_tier3_sections if "more than one" in row]


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "cisco_iosxr"])
def test_a_stanza_held_for_absent_hardware_is_no_range(source: str) -> None:
    """Its row says that the source does not run it, whatever its header
    names."""
    job = _job(source, "interface preconfigure GigabitEthernet0/0/0/5-6\n shutdown")
    assert job.status == COMPLETED
    assert [row for row in job.dropped_tier3_sections if row.startswith("preconfigure: ")]


@pytest.mark.parametrize("source", [name for name in SOURCES if name != "dell_os10"])
def test_a_breakout_line_is_no_range(source: str) -> None:
    """OS10's line, in the text of another platform: it names one port
    and its lanes, so its row is the header, whatever stands under it.
    (OS10's own row: ``codecs/dell_os10``.)"""
    header = "interface breakout 1/1/49 map 100g-1x"
    job = _job(source, f"{header}\n description d")
    assert job.status == COMPLETED, job.error
    assert _rows(job) == [header]


# ---------------------------------------------------------------------------
# A ``shutdown`` of a submode is not the port's
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("body", "up"),
    [
        (" service instance 10 ethernet\n  encapsulation dot1q 10\n  shutdown\n", True),
        (" shutdown\n service instance 10 ethernet\n  encapsulation dot1q 10\n  no shutdown\n", False),
        (" service instance 10 ethernet\n  encapsulation dot1q 10\n  shutdown\n shutdown\n", False),
        (" shutdown\n", False),
        (" shutdown\n description d\n no shutdown\n", True),
    ],
)
def test_the_ports_own_shutdown_is_read(body: str, up: bool) -> None:
    """IOS-XE: a line deeper than the stanza's first is a submode's."""
    tree = get_codec("cisco_iosxe_cli").parse(
        f"hostname s1\n!\ninterface GigabitEthernet1/0/5\n{body}!\nend\n",
    )
    assert [iface.enabled for iface in tree.interfaces] == [up]
