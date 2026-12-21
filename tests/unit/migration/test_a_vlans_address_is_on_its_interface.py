"""A VLAN's address is written on RouterOS, OPNsense and IOS-XE NETCONF.

A Junos VLAN whose routed interface is an `irb` unit keeps the address
on the VLAN's record, and the tree has no interface for the unit.  Four
targets made one (`test_a_vlan_records_address_is_written.py`).  RouterOS,
OPNsense and the IOS-XE NETCONF codec wrote the VLAN and not its address
(NETCONF writes no VLAN either): with no switch port in the config, a
job onto RouterOS or OPNsense said `completed`, and the same VLAN from
AOS-S or IOS-XE, whose trees have the interface, came out whole.

Each output is read here by a reader of its own: which VLAN id has which
addresses, from the lines that define the VLAN's interface and the lines
that give it an address.  The two targets that write such an address on
no interface are named, and the list is compared with what is measured:
IOS XR gives it in a comment line that holds the job, VyOS declares the
path unsupported.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

import netcanon.migration.canonical.transforms as transforms
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures as committed_inputs

pytestmark = pytest.mark.unit

_REPO = Path(__file__).resolve().parents[3]
_JUNOS_IRB = _REPO / "tests/fixtures/real/junos/saidvandeklundert_snmpv3_junos172.set"

_JUNOS = """\
set system host-name r1
set interfaces irb unit 10 family inet address 192.0.2.1/24
set vlans USERS vlan-id 10
set vlans USERS l3-interface irb.10
"""
_AOSS = """\
; J9773A Configuration Editor; Created on release #YA.16.04.0008
hostname "sw1"
vlan 10
   name "USERS"
   ip address 192.0.2.1 255.255.255.0
   exit
"""
_IOSXE = """\
hostname r1
vlan 10
 name USERS
!
interface Vlan10
 ip address 192.0.2.1 255.255.255.0
!
end
"""

#: The targets that write a VLAN's address on no interface: IOS XR and
#: VyOS have no VLAN interface without a port or a bridge that the source
#: does not state.
_WRITTEN_NOWHERE = {"cisco_iosxr", "vyos"}


def _routeros(text: str) -> dict[int, list[str]]:
    """`/interface vlan` gives a name its tag, `/ip address` its addresses."""
    tag_of: dict[str, int] = {}
    held: dict[int, list[str]] = {}
    section = ""
    for line in text.splitlines():
        if line.startswith("/"):
            section = line.strip()
        elif section == "/interface vlan" and (m := re.search(r" name=(\S+) vlan-id=(\d+)", line)):
            tag_of[m.group(1)] = int(m.group(2))
        elif section == "/ip address":
            m = re.match(r"add address=(\S+) interface=(\S+)$", line)
            if m and m.group(2) in tag_of:
                held.setdefault(tag_of[m.group(2)], []).append(m.group(1))
    return held


def _opnsense(text: str) -> dict[int, list[str]]:
    """A zone's <if> names a device, and the <vlan> of that <vlanif> its tag."""
    root = ET.fromstring(text)
    tag_of = {v.findtext("vlanif"): int(v.findtext("tag") or 0) for v in root.iter("vlan")}
    held: dict[int, list[str]] = {}
    for zone in root.find("interfaces") or []:
        device = zone.findtext("if")
        if device in tag_of and zone.findtext("ipaddr"):
            held.setdefault(tag_of[device], []).append(
                f"{zone.findtext('ipaddr')}/{zone.findtext('subnet')}"
            )
    return held


def _netconf(text: str) -> dict[int, list[str]]:
    """`Vlan<N>`, and each address under it."""
    oc = "{http://openconfig.net/yang/interfaces}"
    ip = "{http://openconfig.net/yang/interfaces/ip}"
    held: dict[int, list[str]] = {}
    for iface in ET.fromstring(text).iter(f"{oc}interface"):
        m = re.fullmatch(r"Vlan(\d+)", iface.findtext(f"{oc}name") or "")
        for config in iface.iter(f"{ip}config"):
            if m and config.find(f"{ip}prefix-length") is not None:
                held.setdefault(int(m.group(1)), []).append(
                    f"{config.findtext(f'{ip}ip')}/{config.findtext(f'{ip}prefix-length')}"
                )
    return held


_READ: dict[str, Callable[[str], dict[int, list[str]]]] = {
    "mikrotik_routeros": _routeros,
    "opnsense": _opnsense,
    "cisco_iosxe": _netconf,
}
_TARGETS = sorted(_READ)


def _job(source: str, target: str, text: str, ports: dict[str, str | None] | None = None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports or {},
    )


def _unsupported(job: MigrationJob) -> set[str]:
    assert job.validation is not None
    return {p.path for p in job.validation.unsupported_paths}


@pytest.mark.parametrize("target", _TARGETS)
def test_the_address_is_on_the_vlans_interface(target: str) -> None:
    job = _job("juniper_junos", target, _JUNOS)
    assert _READ[target](job.rendered) == {10: ["192.0.2.1/24"]}


@pytest.mark.parametrize("target", _TARGETS)
def test_the_committed_config_of_that_form(target: str) -> None:
    text = _JUNOS_IRB.read_text(encoding="utf-8")
    assert _READ[target](_job("juniper_junos", target, text).rendered) == {698: ["10.200.1.1/22"]}


@pytest.mark.parametrize(
    ("source", "text"),
    [("juniper_junos", _JUNOS), ("aruba_aoss", _AOSS), ("cisco_iosxe_cli", _IOSXE)],
)
@pytest.mark.parametrize("target", _TARGETS)
def test_three_sources_say_one_thing(target: str, source: str, text: str) -> None:
    """The tree of the last two has the interface, under the target's own
    name for it when it reaches the renderer; no second one is made."""
    assert _READ[target](_job(source, target, text).rendered) == {10: ["192.0.2.1/24"]}
    assert _job(source, target, text).rendered.count("192.0.2.1") == (2 if target == "cisco_iosxe" else 1)


@pytest.mark.parametrize("target", _TARGETS)
def test_two_addresses(target: str) -> None:
    """Junos's own primary comes first.  An OPNsense zone holds one
    address, and the job is held for the other."""
    more = _JUNOS + "set interfaces irb unit 10 family inet address 198.51.100.1/24\n"
    job = _job("juniper_junos", target, more)
    if target == "opnsense":
        assert _READ[target](job.rendered) == {10: ["192.0.2.1/24"]}
        assert "/vlans/vlan/ipv4/address/secondary-ip" in _unsupported(job)
        assert job.status.value == "partial"
    else:
        assert _READ[target](job.rendered) == {10: ["192.0.2.1/24", "198.51.100.1/24"]}
        assert "/vlans/vlan/ipv4/address/secondary-ip" not in _unsupported(job)


@pytest.mark.parametrize("target", _TARGETS)
def test_a_gateway_beside_it_holds_the_job(target: str) -> None:
    """None of the three writes an anycast gateway.  Declared lossy with
    the address, it was lost in a `completed` job."""
    more = _JUNOS.replace("192.0.2.1/24\n", "192.0.2.1/24 virtual-gateway-address 192.0.2.254\n")
    job = _job("juniper_junos", target, more)
    assert _READ[target](job.rendered) == {10: ["192.0.2.1/24"]}
    assert "192.0.2.254" not in job.rendered
    assert "/vlans/vlan/ipv4/address/virtual-gateway-address" in _unsupported(job)
    assert job.status.value == "partial"


def test_a_dhcp_pool_is_on_an_interface_the_output_has() -> None:
    """The pool of an `irb` unit was written on `vlan10`, which had no
    address (RouterOS), and in a zone the output did not have (OPNsense)."""
    text = _JUNOS + """\
set system services dhcp-local-server group g interface irb.10
set access address-assignment pool P family inet network 192.0.2.0/24
set access address-assignment pool P family inet range r low 192.0.2.50
set access address-assignment pool P family inet range r high 192.0.2.99
"""
    routeros = _job("juniper_junos", "mikrotik_routeros", text).rendered
    assert "add address=192.0.2.1/24 interface=vlan10" in routeros
    assert re.search(r"^add address-pool=\S+ disabled=no interface=vlan10 ", routeros, re.MULTILINE)
    root = ET.fromstring(_job("juniper_junos", "opnsense", text).rendered)
    (zone,) = [z.tag for z in root.find("interfaces") or [] if z.findtext("ipaddr") == "192.0.2.1"]
    assert root.find(f"dhcpd/{zone}/range/from") is not None


@pytest.mark.parametrize("name", ["USERS", "bridge9"])
@pytest.mark.parametrize("target", _TARGETS)
def test_an_interface_an_entry_named_is_the_vlans(target: str, name: str) -> None:
    """An entry may give the VLAN's interface a name that says no VLAN: it
    is known by its address, and no second one is made beside it."""
    rendered = _job("cisco_iosxe_cli", target, _IOSXE, {"Vlan10": name}).rendered
    assert rendered.count("192.0.2.1") == (2 if target == "cisco_iosxe" else 1)
    assert name in rendered


def _configuration(text: str) -> str:
    """*text* without its comment lines."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith(("!", "#", ";", "*")))


def _with_no_place(source: str, text: str) -> set[str]:
    return {
        t for t in list_public_codecs()
        if "192.0.2.1" not in _configuration(_job(source, t, text).rendered)
    }


def test_the_targets_that_write_it_nowhere_are_the_ones_named() -> None:
    assert _with_no_place("juniper_junos", _JUNOS) == _WRITTEN_NOWHERE
    for target in _WRITTEN_NOWHERE:
        validation = _job("juniper_junos", target, _JUNOS).validation
        assert validation is not None
        said = {p.path for p in (*validation.lossy_paths, *validation.unsupported_paths)}
        assert "/vlans/vlan/ipv4/address/ip" in said


_XR_LINE = "! review: vlan 10: 192.0.2.1/24 is on no interface of this output: "


@pytest.mark.parametrize(
    ("source", "text"),
    [("juniper_junos", _JUNOS), ("aruba_aoss", _AOSS), ("cisco_iosxe_cli", _IOSXE)],
)
def test_ios_xr_gives_it_in_a_line_that_holds_the_job(source: str, text: str) -> None:
    job = _job(source, "cisco_iosxr", text)
    assert [line for line in job.rendered.splitlines() if "192.0.2.1" in line] == [
        _XR_LINE + "IOS XR routes a VLAN on a BVI, in a bridge domain with the VLAN's "
        "ports, and neither is made here; add both by hand",
    ]
    assert job.status.value == "partial"
    assert any("192.0.2.1/24" in w for w in job.warnings)


def test_an_entry_that_drops_the_interface_settles_that_line() -> None:
    job = _job("cisco_iosxe_cli", "cisco_iosxr", _IOSXE, {"Vlan10": None})
    assert "192.0.2.1" not in job.rendered
    assert job.status.value == "completed"


def test_ios_xr_says_nothing_of_a_vlan_with_no_address() -> None:
    text = _JUNOS.replace("set interfaces irb unit 10 family inet address 192.0.2.1/24\n", "")
    assert "is on no interface" not in _job("juniper_junos", "cisco_iosxr", text).rendered


@pytest.mark.parametrize("target", _TARGETS)
def test_the_tree_is_not_changed(target: str) -> None:
    """One tree is rendered for every target, by the audit."""
    tree = get_codec("juniper_junos").parse(_JUNOS)
    before = tree.model_dump()
    get_codec(target).render(tree)
    assert tree.model_dump() == before


def test_a_vlan_interface_is_known_by_its_address() -> None:
    """A VLAN interface whose name says no VLAN holds the VLAN's address:
    none is made.  A port that holds the same address is not the VLAN's."""
    tree = get_codec("juniper_junos").parse(_JUNOS)
    address = tree.vlans[0].ipv4_addresses
    (made,) = transforms.with_vlan_interfaces(tree, "vlan{}".format).interfaces
    assert (made.name, made.interface_type) == ("vlan10", "ianaift:l3ipvlan")
    for kind, count in (
        ("ianaift:l3ipvlan", 1), ("ianaift:l2vlan", 1), ("ianaift:ethernetCsmacd", 2),
    ):
        named = tree.model_copy(update={"interfaces": [
            CanonicalInterface(name="vlan0.10", interface_type=kind, ipv4_addresses=address),
        ]})
        assert len(transforms.with_vlan_interfaces(named).interfaces) == count, kind
        if count == 1:
            assert transforms.with_vlan_interfaces(named) is named


def _more_than_once(target: str) -> list[str]:
    """The addresses the output of a committed input has on more
    interfaces than its source has them on."""
    more = []
    asked = 0
    for source, path in committed_inputs():
        text = path.read_text(encoding="utf-8", errors="replace")
        before = _addresses(get_codec(source).parse(text))
        after = _addresses(get_codec(target).parse(_job(source, target, text).rendered or "<x/>"))
        asked += len(after)
        more += [
            f"{path.name} -> {target}: {a}" for a, count in after.items()
            if count > max(1, before[a])
        ]
    assert asked > 100, "the outputs were not read back"
    return more


def _addresses(tree: CanonicalIntent) -> Counter[str]:
    return Counter(f"{a.ip}/{a.prefix_length}" for i in tree.interfaces for a in i.ipv4_addresses)


@pytest.mark.parametrize("target", _TARGETS)
def test_no_address_is_written_twice(target: str) -> None:
    """A VLAN interface of a NETCONF config states another type than the
    parsers give one, and has a name on OPNsense that says no VLAN: it
    got a second zone (caught before release)."""
    assert _more_than_once(target) == []


def test_that_check_sees_a_second_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transforms, "vlans_with_an_interface", lambda intent: frozenset())
    assert any("kitchen_sink.xml -> opnsense" in m for m in _more_than_once("opnsense"))


@pytest.mark.parametrize("target", _TARGETS)
def test_the_check_sees_an_address_not_written(target: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transforms, "synthesize_svis_from_vlan_l3", lambda intent, name=None: [])
    assert _READ[target](_job("juniper_junos", target, _JUNOS).rendered) == {}
    assert target in _with_no_place("juniper_junos", _JUNOS)
