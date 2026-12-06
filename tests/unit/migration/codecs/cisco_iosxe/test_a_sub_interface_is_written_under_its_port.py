"""A sub-interface is written under its port, with its tag; an MTU is carried.

The IOS-XE NETCONF parser reads a sub-interface whose index is not 0 as
an interface of its own, ``<port>.<index>``, with its 802.1Q tag
(``dot1q_vlan``).  The renderer wrote such an interface as a top-level
OpenConfig interface of that name, with no tag, so a routed
sub-interface from any source came out as an interface no IOS-XE device
has; and an interface's ``<config><mtu>`` was read and not carried into
the tree.  Now a sub-interface goes under its port's ``<subinterfaces>``
with its index, its description and ``enabled``, its tag
(``openconfig-vlan`` ``<vlan><config><vlan-id>``) and its addresses; and
the MTU is read and written as the payload.

What OpenConfig has no form for is a comment line, and the job says it:
a sub-interface of two tags (Q-in-Q) is left out, and an MTU of a
sub-interface is not written.  A unit whose port is neither an
interface of the tree nor a port goes under its own name, as the CLI
codec writes it: an element for that port would be an interface the
config configures nothing under.

The output is read here with ElementTree, by paths written in this
module, and not only with the codec's own parser.
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_IF = "{http://openconfig.net/yang/interfaces}"
_IP = "{http://openconfig.net/yang/interfaces/ip}"
_VLAN = "{http://openconfig.net/yang/vlan}"

NETCONF = get_codec("cisco_iosxe")

# No hostname in the inputs: this codec writes none, and a job would
# be ``partial`` for that alone.

_IOSXE = (
    "interface GigabitEthernet1\n"
    " mtu 9000\n"
    " ip address 192.0.2.1 255.255.255.0\n"
    "!\n"
    "interface GigabitEthernet2\n"
    " description uplink\n"
    " no ip address\n"
    "!\n"
    "interface GigabitEthernet2.10\n"
    " description unit ten\n"
    " encapsulation dot1Q 10\n"
    " ip address 198.51.100.1 255.255.255.0\n"
    "!\n"
    "interface GigabitEthernet3.20\n"
    " encapsulation dot1Q 20\n"
    " ip address 203.0.113.1 255.255.255.0\n"
    " shutdown\n"
    "!\n"
)


def _job(source: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), NETCONF, text, port_rename_map={},
    )


def _interfaces(rendered: str) -> dict[str, ET.Element]:
    root = ET.fromstring(rendered)
    return {
        el.findtext(f"{_IF}name"): el
        for el in root.iter(f"{_IF}interface")
    }


def _subinterface(port: ET.Element, index: int) -> ET.Element:
    found = [
        si for si in port.iter(f"{_IF}subinterface")
        if si.findtext(f"{_IF}index") == str(index)
    ]
    assert len(found) == 1, f"{len(found)} sub-interfaces of index {index}"
    return found[0]


def _addresses(si: ET.Element) -> list[str]:
    return [a.findtext(f"{_IP}ip") for a in si.iter(f"{_IP}address")]


def test_a_sub_interface_is_under_its_port_with_its_tag() -> None:
    job = _job("cisco_iosxe_cli", _IOSXE)
    assert job.status == MigrationJobStatus.completed, job.warnings
    interfaces = _interfaces(job.rendered)
    assert "GigabitEthernet2.10" not in interfaces
    assert "GigabitEthernet3.20" not in interfaces
    unit = _subinterface(interfaces["GigabitEthernet2"], 10)
    assert unit.findtext(f"{_VLAN}vlan/{_VLAN}config/{_VLAN}vlan-id") == "10"
    assert unit.findtext(f"{_IF}config/{_IF}description") == "unit ten"
    assert unit.findtext(f"{_IF}config/{_IF}enabled") == "true"
    assert _addresses(unit) == ["198.51.100.1"]


def test_a_port_the_tree_has_no_record_of_is_written_for_its_unit() -> None:
    interfaces = _interfaces(_job("cisco_iosxe_cli", _IOSXE).rendered)
    unit = _subinterface(interfaces["GigabitEthernet3"], 20)
    assert unit.findtext(f"{_VLAN}vlan/{_VLAN}config/{_VLAN}vlan-id") == "20"
    assert unit.findtext(f"{_IF}config/{_IF}enabled") == "false"
    assert _addresses(unit) == ["203.0.113.1"]


def test_the_mtu_is_written_as_it_is_counted() -> None:
    interfaces = _interfaces(_job("cisco_iosxe_cli", _IOSXE).rendered)
    assert interfaces["GigabitEthernet1"].findtext(f"{_IF}config/{_IF}mtu") == "9000"
    assert interfaces["GigabitEthernet2"].findtext(f"{_IF}config/{_IF}mtu") is None


def test_the_output_reads_back() -> None:
    tree = NETCONF.parse(_job("cisco_iosxe_cli", _IOSXE).rendered)
    by_name = {i.name: i for i in tree.interfaces}
    assert by_name["GigabitEthernet1"].mtu == 9000
    unit = by_name["GigabitEthernet2.10"]
    assert (unit.dot1q_vlan, unit.description, unit.enabled) == (10, "unit ten", True)
    assert [a.ip for a in unit.ipv4_addresses] == ["198.51.100.1"]
    other = by_name["GigabitEthernet3.20"]
    assert (other.dot1q_vlan, other.enabled) == (20, False)
    assert tree.dropped_tier3_sections == []


def test_a_sub_interface_has_its_ports_type() -> None:
    """OpenConfig holds a type for an interface and not for a
    sub-interface: read back, a sub-interface has its port's, as the
    CLI parser gives it from the port's name."""
    job = _job("cisco_iosxe_cli", _IOSXE)
    back = {i.name: i.interface_type for i in NETCONF.parse(job.rendered).interfaces}
    source = {
        i.name: i.interface_type
        for i in get_codec("cisco_iosxe_cli").parse(_IOSXE).interfaces
    }
    assert back["GigabitEthernet2.10"] == back["GigabitEthernet2"] == "ianaift:ethernetCsmacd"
    assert source["GigabitEthernet2.10"] == "ianaift:ethernetCsmacd"


def test_two_tags_are_said_and_hold_the_job() -> None:
    text = (
        "interface GigabitEthernet2.10\n"
        " encapsulation dot1Q 10 second-dot1q 20\n"
        " ip address 198.51.100.1 255.255.255.0\n"
        "!\n"
    )
    job = _job("cisco_iosxe_cli", text)
    assert job.status == MigrationJobStatus.partial
    port = _interfaces(job.rendered)["GigabitEthernet2"]
    assert list(port.iter(f"{_IF}subinterface")) == []
    assert "198.51.100.1" not in job.rendered
    assert "review:" in job.rendered
    assert "matches two 802.1Q tags here (10, then 20)" in job.rendered


def test_a_sub_interfaces_mtu_is_said() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(
            name="GigabitEthernet2.10", dot1q_vlan=10, mtu=1500,
            ipv4_addresses=[CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24)],
        ),
    ])
    rendered = NETCONF.render(tree)
    unit = _subinterface(_interfaces(rendered)["GigabitEthernet2"], 10)
    assert unit.find(f"{_IF}config/{_IF}mtu") is None
    assert "its MTU 1500 is not written" in rendered


def test_a_unit_of_a_name_that_is_no_port_is_not_given_one() -> None:
    """``st0`` is no interface of the tree and no port: the unit is
    written under its own name, its tag said, and no ``st0`` is made."""
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(
            name="st0.1", dot1q_vlan=7,
            ipv4_addresses=[CanonicalIPv4Address(ip="198.51.100.9", prefix_length=30)],
        ),
    ])
    rendered = NETCONF.render(tree)
    assert sorted(_interfaces(rendered)) == ["st0.1"]
    assert "802.1Q tag 7 is not written" in rendered
    assert [i.name for i in NETCONF.parse(rendered).interfaces] == ["st0.1"]


def test_a_tag_on_a_name_that_is_no_sub_interface_is_said() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(name="GigabitEthernet2.0", dot1q_vlan=5),
    ])
    rendered = NETCONF.render(tree)
    assert "GigabitEthernet2.0" in _interfaces(rendered)
    assert "802.1Q tag 5 is not written" in rendered


_PORT_ZERO = """<interfaces xmlns="http://openconfig.net/yang/interfaces">
  <interface>
    <name>GigabitEthernet2</name>
    <config><name>GigabitEthernet2</name>{own}</config>
    <subinterfaces>
      <subinterface>
        <index>0</index>
        <config><index>0</index><description>{zero}</description><enabled>false</enabled></config>
      </subinterface>
    </subinterfaces>
  </interface>
</interfaces>
"""


def test_sub_interface_zero_is_the_port() -> None:
    """IOS-XE's sub-interface 0 is the port: its description is the
    port's where the port states none, and ``enabled false`` there
    shuts the port."""
    tree = NETCONF.parse(_PORT_ZERO.format(own="", zero="to the core"))
    (port,) = tree.interfaces
    assert (port.description, port.enabled) == ("to the core", False)
    assert tree.dropped_tier3_sections == []


def test_a_second_description_of_the_port_has_a_row() -> None:
    own = "<description>uplink</description>"
    tree = NETCONF.parse(_PORT_ZERO.format(own=own, zero="to the core"))
    assert tree.interfaces[0].description == "uplink"
    assert tree.dropped_tier3_sections == [
        "<interfaces><interface><subinterfaces><subinterface><config><description>",
    ]
    same = NETCONF.parse(_PORT_ZERO.format(own=own, zero="uplink"))
    assert same.dropped_tier3_sections == []
