"""A VRF is a routing instance on Junos, of the type the device takes.

Two things Junos does otherwise.  Every other platform names the VRF on
the interface (``vrf forwarding RED``); on Junos the instance names the
interface.  The renderer wrote an instance only for a VRF the tree
declares, so an interface of a VRF that is only used -- a part of a
config has the interface and not the definition -- was in no instance,
and its addresses in the global table.

And every other platform has one kind of VRF, where Junos has two.  Of
``instance-type vrf`` Juniper says "You must configure the interface,
route-distinguisher, vrf-import, and vrf-export statements for this
type of routing instance"; of ``virtual-router``, "You do not need to
configure the route-distinguisher, vrf-import, and vrf-export
statements" (``instance-type`` statement).  Every VRF was written
``vrf``, with a distinguisher or without.

A management port is in neither: Junos puts ``em0`` and ``fxp0`` in an
instance of its own (``set system management-instance``) and takes them
in no other.

The output is read as TEXT here, by a reader of this module's own, and
an interface is found by its ADDRESS: the codec's parser gives a VRF a
record whatever its lines say, and a port's name changes on the way.
"""

from __future__ import annotations

import functools
import re
from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalRoutingInstance,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

TARGET = "juniper_junos"


# ---------------------------------------------------------------------------
# Reading the output
# ---------------------------------------------------------------------------

_INSTANCE_LINE = re.compile(r'set routing-instances ("[^"]*"|\S+) (.+)')
_ADDRESS_LINE = re.compile(
    r"set interfaces (\S+) unit (\d+) family inet6? address ([0-9A-Fa-f.:]+/\d+)",
)


class _Output:
    """What a Junos text states of its routing instances."""

    def __init__(self, text: str) -> None:
        #: instance -> what follows its name, a line each, in order
        self.instances: dict[str, list[str]] = {}
        #: address with its length -> the units that have it
        self.units: dict[str, set[str]] = {}
        for line in text.splitlines():
            if m := _INSTANCE_LINE.fullmatch(line.rstrip()):
                self.instances.setdefault(m.group(1).strip('"'), []).append(m.group(2))
            elif m := _ADDRESS_LINE.match(line):
                self.units.setdefault(m.group(3).lower(), set()).add(f"{m.group(1)}.{m.group(2)}")

    def types(self, name: str) -> list[str]:
        return [s.split()[1] for s in self.instances.get(name, []) if s.startswith("instance-type ")]

    def has(self, name: str, statement: str) -> bool:
        return any(s.split()[0] == statement for s in self.instances.get(name, []))

    def members(self, name: str) -> set[str]:
        return {s.split()[1] for s in self.instances.get(name, []) if s.startswith("interface ")}


def _untyped(out: _Output) -> list[str]:
    """Each instance *out* has a line of and does not type once."""
    return [name for name in out.instances if len(out.types(name)) != 1]


def _lacking(out: _Output, warnings: list[str]) -> list[str]:
    """What an ``instance-type vrf`` of *out* has to have, has not, and
    no warning of the job says."""
    lacking = []
    for name in out.instances:
        if out.types(name) != ["vrf"]:
            continue
        for statement in ("route-distinguisher", "vrf-target"):
            if out.has(name, statement):
                continue
            said = any(
                f"routing-instances {name} " in w
                and (statement in w or (statement == "vrf-target" and "route-target" in w))
                for w in warnings
            )
            if not said:
                lacking.append(f"{name}: {statement}")
    return lacking


#: The units Junos takes in no instance an operator names.
_MANAGEMENT = {"em0.0", "fxp0.0"}


def _out_of_its_vrf(bound: set[tuple[str, str]], out: _Output) -> list[str]:
    """Each (VRF, address) of *bound* whose address the output has, on
    units of which none is in that VRF's instance; the address of a
    management port is not asked after."""
    return sorted(
        f"{address} is not in {vrf}" for vrf, address in bound
        if address in out.units
        and not out.units[address] <= _MANAGEMENT
        and not out.units[address] & out.members(vrf)
    )


def _management_ports(
    bound: set[tuple[str, str]], out: _Output, warnings: list[str],
) -> list[str]:
    """What is wrong with the management ports of *out*: one that is in
    an instance, or one in a VRF of the source with no warning."""
    wrong = [
        f"{unit} is in {name}" for name in out.instances
        for unit in sorted(out.members(name) & _MANAGEMENT)
    ]
    for vrf, address in sorted(bound):
        for unit in sorted(out.units.get(address, set()) & _MANAGEMENT):
            port = unit.partition(".")[0]
            if not any(f"interface {port} " in w and f"VRF {vrf} " in w for w in warnings):
                wrong.append(f"{unit} is in {vrf} on the source, and no warning says so")
    return wrong


class TestTheReader:
    """The reader is handed each defect it is for, and finds it."""

    _RIGHT = (
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24\n"
        "set routing-instances RED instance-type virtual-router\n"
        "set routing-instances RED interface ge-0/0/1.0\n"
    )

    def test_a_right_text_has_none(self) -> None:
        out = _Output(self._RIGHT)
        assert _untyped(out) == []
        assert _lacking(out, []) == []
        assert _out_of_its_vrf({("RED", "192.0.2.2/24")}, out) == []

    def test_an_address_in_the_global_table_is_found(self) -> None:
        out = _Output(self._RIGHT.splitlines(keepends=True)[0])
        assert _out_of_its_vrf({("RED", "192.0.2.2/24")}, out) == ["192.0.2.2/24 is not in RED"]

    def test_an_address_in_another_instance_is_found(self) -> None:
        out = _Output(self._RIGHT.replace("RED", "BLUE"))
        assert _out_of_its_vrf({("RED", "192.0.2.2/24")}, out) == ["192.0.2.2/24 is not in RED"]

    def test_a_management_port_in_an_instance_is_found(self) -> None:
        out = _Output(self._RIGHT.replace("ge-0/0/1", "em0"))
        assert _management_ports(set(), out, []) == ["em0.0 is in RED"]

    def test_a_management_port_nothing_is_said_of_is_found(self) -> None:
        out = _Output(self._RIGHT.splitlines()[0].replace("ge-0/0/1", "em0"))
        bound = {("RED", "192.0.2.2/24")}
        assert _out_of_its_vrf(bound, out) == []
        assert _management_ports(bound, out, []) == [
            "em0.0 is in RED on the source, and no warning says so",
        ]
        assert _management_ports(bound, out, ["Review: interface em0 -- in VRF RED on it."]) == []

    def test_an_instance_with_no_type_is_found(self) -> None:
        out = _Output("set routing-instances RED interface ge-0/0/1.0\n")
        assert _untyped(out) == ["RED"]

    def test_a_vrf_with_neither_statement_is_found(self) -> None:
        out = _Output(self._RIGHT.replace("virtual-router", "vrf"))
        assert _lacking(out, []) == ["RED: route-distinguisher", "RED: vrf-target"]
        # A warning about another instance says nothing of this one.
        assert _lacking(out, ["Review: routing-instances REDDER -- a route-distinguisher."]) == [
            "RED: route-distinguisher", "RED: vrf-target",
        ]


# ---------------------------------------------------------------------------
# A VRF from each grammar
# ---------------------------------------------------------------------------

#: The same three interfaces in each grammar that binds one to a VRF:
#: one in ``RED``, which the config defines and says no more of; one in
#: ``USED``, which it does not define; one in no VRF.
_SOURCES = {
    "cisco_iosxe_cli": (
        "hostname r1\n"
        "vrf definition RED\n address-family ipv4\n exit-address-family\n!\n"
        "interface GigabitEthernet1\n vrf forwarding RED\n"
        " ip address 192.0.2.2 255.255.255.0\n!\n"
        "interface GigabitEthernet2\n vrf forwarding USED\n"
        " ip address 198.51.100.2 255.255.255.0\n!\n"
        "interface GigabitEthernet3\n ip address 203.0.113.2 255.255.255.0\n!\n"
    ),
    "cisco_nxos": (
        "hostname n1\n"
        "vrf context RED\n"
        "interface Ethernet1/1\n  no switchport\n  vrf member RED\n"
        "  ip address 192.0.2.2/24\n"
        "interface Ethernet1/2\n  no switchport\n  vrf member USED\n"
        "  ip address 198.51.100.2/24\n"
        "interface Ethernet1/3\n  no switchport\n  ip address 203.0.113.2/24\n"
    ),
    "arista_eos": (
        "hostname e1\n"
        "vrf instance RED\n!\n"
        "interface Ethernet1\n   no switchport\n   vrf RED\n"
        "   ip address 192.0.2.2/24\n!\n"
        "interface Ethernet2\n   no switchport\n   vrf USED\n"
        "   ip address 198.51.100.2/24\n!\n"
        "interface Ethernet3\n   no switchport\n   ip address 203.0.113.2/24\n!\n"
    ),
    "dell_os10": (
        "hostname s1\n"
        "ip vrf RED\n"
        "interface ethernet1/1/1\n no switchport\n ip vrf forwarding RED\n"
        " ip address 192.0.2.2/24\n"
        "interface ethernet1/1/2\n no switchport\n ip vrf forwarding USED\n"
        " ip address 198.51.100.2/24\n"
        "interface ethernet1/1/3\n no switchport\n ip address 203.0.113.2/24\n"
    ),
    "aruba_aoscx": (
        "hostname c1\n"
        "vrf RED\n"
        "interface 1/1/1\n    no shutdown\n    routing\n    vrf attach RED\n"
        "    ip address 192.0.2.2/24\n"
        "interface 1/1/2\n    no shutdown\n    routing\n    vrf attach USED\n"
        "    ip address 198.51.100.2/24\n"
        "interface 1/1/3\n    no shutdown\n    routing\n"
        "    ip address 203.0.113.2/24\n"
    ),
    "vyos": (
        "set system host-name v1\n"
        "set vrf name RED table 100\n"
        "set interfaces ethernet eth1 vrf RED\n"
        "set interfaces ethernet eth1 address 192.0.2.2/24\n"
        "set interfaces ethernet eth2 vrf USED\n"
        "set interfaces ethernet eth2 address 198.51.100.2/24\n"
        "set interfaces ethernet eth3 address 203.0.113.2/24\n"
    ),
    "cisco_iosxr": (
        "hostname x1\n"
        "vrf RED\n!\n"
        "interface GigabitEthernet0/0/0/1\n vrf RED\n"
        " ipv4 address 192.0.2.2 255.255.255.0\n!\n"
        "interface GigabitEthernet0/0/0/2\n vrf USED\n"
        " ipv4 address 198.51.100.2 255.255.255.0\n!\n"
        "interface GigabitEthernet0/0/0/3\n"
        " ipv4 address 203.0.113.2 255.255.255.0\n!\n"
    ),
}


@functools.cache
def _job(source: str, text: str) -> MigrationJob:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(TARGET), text, port_rename_map={},
    )
    assert job.rendered, f"{source} -> {TARGET}: {job.error}"
    return job


class TestFromEachGrammar:
    @pytest.mark.parametrize("source", sorted(_SOURCES))
    def test_each_interface_is_in_its_vrf(self, source: str) -> None:
        job = _job(source, _SOURCES[source])
        out = _Output(job.rendered)
        assert out.types("RED") == ["virtual-router"], source
        assert out.types("USED") == ["virtual-router"], source
        # Each address reached the output, so there is something to check.
        assert out.units["192.0.2.2/24"] == out.members("RED"), source
        assert out.units["198.51.100.2/24"] == out.members("USED"), source
        (third,) = out.units["203.0.113.2/24"]
        assert not any(third in out.members(name) for name in out.instances), source
        assert not [w for w in job.warnings if "routing-instances" in w], source


# ---------------------------------------------------------------------------
# The type, and what a VRF lacks
# ---------------------------------------------------------------------------

_IOSXE = (
    "hostname r1\n"
    "vrf definition FULL\n rd 65000:1\n address-family ipv4\n"
    "  route-target import 65000:1\n  route-target export 65000:1\n"
    " exit-address-family\n!\n"
    "vrf definition RDONLY\n rd 65000:2\n address-family ipv4\n exit-address-family\n!\n"
    "vrf definition RTONLY\n address-family ipv4\n"
    "  route-target import 65000:3\n  route-target export 65000:3\n"
    " exit-address-family\n!\n"
    "vrf definition PLAIN\n description a lite one\n address-family ipv4\n"
    " exit-address-family\n!\n"
    "interface GigabitEthernet1\n vrf forwarding LATER\n"
    " ip address 192.0.2.2 255.255.255.0\n!\n"
    "ip route vrf ROUTED 10.8.0.0 255.255.0.0 192.0.2.1\n"
)


class TestTheType:
    def test_a_vrf_of_a_vpn_is_a_vrf_and_another_a_virtual_router(self) -> None:
        out = _Output(_job("cisco_iosxe_cli", _IOSXE).rendered)
        assert {name: out.types(name) for name in out.instances} == {
            "FULL": ["vrf"],
            "RDONLY": ["vrf"],
            "RTONLY": ["vrf"],
            "PLAIN": ["virtual-router"],
            "LATER": ["virtual-router"],
            "ROUTED": ["virtual-router"],
        }

    def test_the_declared_ones_come_first(self) -> None:
        typed = [
            line.split()[2] for line in _job("cisco_iosxe_cli", _IOSXE).rendered.splitlines()
            if line.startswith("set routing-instances ") and " instance-type " in line
        ]
        assert typed == ["FULL", "RDONLY", "RTONLY", "PLAIN", "LATER", "ROUTED"]

    def test_what_a_vrf_lacks_is_said_and_holds_the_job(self) -> None:
        job = _job("cisco_iosxe_cli", _IOSXE)
        reviews = [line for line in job.rendered.splitlines() if line.startswith("# review: routing instance ")]
        assert [(line.split()[4], "route-distinguisher" in line, "vrf-target" in line) for line in reviews] == [
            ("RDONLY", False, True), ("RTONLY", True, False),
        ]
        assert job.status == MigrationJobStatus.partial
        assert _lacking(_Output(job.rendered), job.warnings) == []

    def test_a_vni_of_its_own_makes_it_a_vrf(self) -> None:
        """An L3 VNI is an EVPN statement (``protocols evpn
        ip-prefix-routes``), so its instance lacks what a ``vrf`` needs."""
        text = (
            "hostname e1\n"
            "vrf instance RED\n!\n"
            "interface Loopback1\n   ip address 192.0.2.9/32\n!\n"
            "interface Vxlan1\n   vxlan source-interface Loopback1\n   vxlan vrf RED vni 50001\n!\n"
        )
        job = _job("arista_eos", text)
        out = _Output(job.rendered)
        assert out.types("RED") == ["vrf"]
        assert out.has("RED", "protocols")
        assert job.status == MigrationJobStatus.partial

    def test_a_config_of_junos_keeps_its_type(self) -> None:
        """Junos can be told to make every distinguisher itself
        (``routing-options route-distinguisher-id``), and its policies
        are not read: what it states is written, and nothing said."""
        text = (
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.2/24\n"
            "set routing-instances RED instance-type vrf\n"
            "set routing-instances RED interface ge-0/0/1.0\n"
            "set routing-instances ELSE routing-options static route 10.8.0.0/16 next-hop 192.0.2.1\n"
        )
        job = _job(TARGET, text)
        out = _Output(job.rendered)
        assert out.types("RED") == ["vrf"]
        assert out.members("RED") == {"ge-0/0/1.0"}
        assert out.types("ELSE") == []
        assert "# review:" not in job.rendered

    def test_a_management_port_is_in_no_named_instance(self) -> None:
        text = (
            "hostname n1\n"
            "vrf context management\n  ip route 0.0.0.0/0 192.0.2.1\n"
            "interface mgmt0\n  vrf member management\n  ip address 192.0.2.2/24\n"
        )
        job = _job("cisco_nxos", text)
        out = _Output(job.rendered)
        assert out.units["192.0.2.2/24"] == {"em0.0"}
        assert out.members("management") == set()
        # The VRF is the source's own, with a route: it is written.
        assert out.types("management") == ["virtual-router"]
        (review,) = [line for line in job.rendered.splitlines() if line.startswith("# review: interface em0 ")]
        assert "mgmt_junos" in review
        assert "set system management-instance" in review
        assert "stub kept" not in job.rendered
        assert job.status == MigrationJobStatus.partial

    @pytest.mark.parametrize("ahead, line", [
        ("", "  vrf member management\n"), ("vrf context management\n", "  vrf member management\n"), ("", ""),
    ])
    def test_a_vrf_that_only_a_management_port_is_in_is_no_instance(self, ahead: str, line: str) -> None:
        job = _job("cisco_nxos", f"hostname n1\n{ahead}interface mgmt0\n{line}  ip address 192.0.2.2/24\n")
        assert _Output(job.rendered).instances == {}
        assert "is in VRF management on the source" in job.rendered
        assert job.status == MigrationJobStatus.partial

    def test_an_instance_a_junos_config_states_is_kept(self) -> None:
        text = (
            "set interfaces fxp0 unit 0 family inet address 192.0.2.2/24\n"
            "set routing-instances OOB instance-type virtual-router\n"
            "set routing-instances OOB interface fxp0.0\n"
        )
        out = _Output(_job(TARGET, text).rendered)
        assert out.types("OOB") == ["virtual-router"]
        assert out.members("OOB") == {"fxp0.0"}

    @pytest.mark.parametrize("more", [
        "vrf context management\n  description core\n",
        "vrf context management\n  rd 65000:1\n",
        "vrf context management\n  vni 5001\n",
        "vrf context management\n  address-family ipv4 unicast\n    route-target import 65000:1\n",
        "vrf context management\n  address-family ipv4 unicast\n    route-target export 65000:1\n",
        "vrf context management\n  ip route 0.0.0.0/0 192.0.2.1\n",
        "interface Ethernet1/1\n  no switchport\n  vrf member management\n  ip address 198.51.100.1/24\n",
    ])
    def test_a_vrf_that_holds_more_is_an_instance(self, more: str) -> None:
        text = (
            f"hostname n1\n{more}"
            "interface mgmt0\n  vrf member management\n  ip address 192.0.2.2/24\n"
        )
        assert set(_Output(_job("cisco_nxos", text).rendered).instances) == {"management"}

    @pytest.mark.parametrize("more", [
        {"routing_instances": [CanonicalRoutingInstance(name="M", instance_type="mac-vrf")]},
        {"evpn_type5_routes": [CanonicalEvpnType5Route(vrf="M", prefix="198.51.100.0/24")]},
    ])
    def test_a_vrf_of_another_kind_is_an_instance(self, more: dict[str, Any]) -> None:
        tree = CanonicalIntent(
            source_vendor="cisco_nxos", interfaces=[CanonicalInterface(name="em0", vrf="M")],
            **{"routing_instances": [CanonicalRoutingInstance(name="M")], **more},
        )
        assert set(_Output(get_codec(TARGET).render(tree)).instances) == {"M"}

    def test_the_output_parses_and_renders_again_as_it_is(self) -> None:
        codec = get_codec(TARGET)
        out = _job("cisco_iosxe_cli", _IOSXE).rendered
        again = codec.render(codec.parse(out))
        assert again == "".join(
            line for line in out.splitlines(keepends=True) if not line.startswith("# review:")
        )


# ---------------------------------------------------------------------------
# Every committed input
# ---------------------------------------------------------------------------


@functools.cache
def _committed(index: int) -> tuple[set[tuple[str, str]], _Output, list[str]]:
    """What a committed input binds to a VRF by address, its Junos
    output, and the warnings of the job; all empty where it is refused."""
    codec, _rel, path = CAPTURES[index]
    text = path.read_text(encoding="utf-8")
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec(TARGET), text, port_rename_map={},
    )
    if not job.rendered:
        return set(), _Output(""), []
    bound = {
        (iface.vrf, f"{addr.ip}/{addr.prefix_length}".lower())
        for iface in get_codec(codec).parse(text).interfaces if iface.vrf
        for addr in (*iface.ipv4_addresses, *iface.ipv6_addresses)
    }
    return bound, _Output(job.rendered), job.warnings


_IDS = [rel for _codec, rel, _path in CAPTURES]


class TestEveryCommittedInput:
    @pytest.mark.parametrize("index", range(len(CAPTURES)), ids=_IDS)
    def test_each_address_is_in_its_vrf(self, index: int) -> None:
        bound, out, _warnings = _committed(index)
        assert _out_of_its_vrf(bound, out) == []

    @pytest.mark.parametrize(
        "index", [i for i, (codec, _rel, _path) in enumerate(CAPTURES) if codec != TARGET],
        ids=[rel for codec, rel, _path in CAPTURES if codec != TARGET],
    )
    def test_no_management_port_is_in_an_instance(self, index: int) -> None:
        assert _management_ports(*_committed(index)) == []

    @pytest.mark.parametrize(
        "index", [i for i, (codec, _rel, _path) in enumerate(CAPTURES) if codec != TARGET],
        ids=[rel for codec, rel, _path in CAPTURES if codec != TARGET],
    )
    def test_each_instance_is_one_the_device_takes(self, index: int) -> None:
        _bound, out, warnings = _committed(index)
        assert _untyped(out) == []
        assert _lacking(out, warnings) == []

    def test_the_checks_read_the_vrfs_of_the_inputs(self) -> None:
        """A reader that finds nothing passes every input."""
        read = [_committed(index) for index in range(len(CAPTURES))]
        assert sum(address in out.units for bound, out, _w in read for _vrf, address in bound) >= 100
        types = [t for _b, out, _w in read for name in out.instances for t in out.types(name)]
        assert types.count("virtual-router") >= 10
        assert types.count("vrf") >= 10
