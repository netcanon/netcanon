"""A warning is not a status: port names, with no devices declared.

The terminal status of a job was decided by the validation report and
by "the input parsed to nothing".  What the port translator did reached
the job as warning lines only.  So a job said ``completed`` in which
two source names ended on one name of the output -- the config of two
interfaces written as one --, in which a name was dropped because the
target has none for it, or in which a name the translator could not
read was written into another vendor's config as the source config has
it.  A check that refuses the first two was made only where devices
are declared (``run_plan_with_models``), and only for hardware ports.

``run_plan_with_checked_names`` is what every plan endpoint runs when
none are: ``run_plan_with_overrides``, and then a look at the finished
run.  Three things are read here.

* **The condition**, branch by branch, on small configs.
* **Every committed capture onto every public codec**, with an empty
  port map: how many jobs move from ``completed`` to ``partial`` is
  pinned by source codec and by reason, no job moves any other way,
  none moves between two configs of one codec, and nothing but the
  status, its sentence, the three fields and the lines that say what
  went with a dropped name differs from what
  ``run_plan_with_overrides`` returns.
* **The rendered output** of every job that is still ``completed``,
  read back with the target's own parser (``read_back``): no interface
  of the output carries the addresses of two source interfaces, no
  port of the output carries interfaces of two source ports (a unit
  of one beside the other), no interface of the source that has an
  address is missing from it, and the translator's own warnings name
  no interface it left under a foreign name.  That oracle asks nothing of the function it
  guards, nor of the list of names that function groups: it works
  from addresses, which the translator does not touch, from the
  source config parsed again, from the warning lines, and -- for
  which names left as they were are the target's own -- from the
  text and a table typed here by hand.  It sees
  what an address shows and no more -- two access ports on one name,
  with no address on either, are outside it, and are what the
  condition's own tests are for.
"""

from __future__ import annotations

import inspect
import re
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration.canonical.intent import (
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.canonical.port_names import (
    PortIdentity,
    collect_hardware_port_names,
    collect_port_names,
    names_a_target,
)
from netcanon.migration.codecs.aruba_aoss.codec import ArubaAOSSCodec
from netcanon.migration.codecs.base import CodecBase, RenderError
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import inventory_from_profile
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.migration.port_mapping import what_went_lines
from netcanon.migration.target_profiles import load_profiles_dir
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services import migration_pipeline
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_models,
    run_plan_with_overrides,
)
from tests.unit.migration.test_a_vrrp_key_is_carried_as_typed import VERSION_SAID

pytestmark = pytest.mark.unit

COMPLETED = MigrationJobStatus.completed
PARTIAL = MigrationJobStatus.partial
FAILED = MigrationJobStatus.failed

#: How the sentence a job's ``error`` carries begins.
NOT_SETTLED = "Port names are not settled: "


def _checked(
    source_name: str, target_name: str, text: str,
    port_map: dict[str, str | None] | None = None, **more,
) -> MigrationJob:
    """The job ``POST /plan`` runs for a request that declares no
    devices: an absent port map is ``{}`` there."""
    return run_plan_with_checked_names(
        get_codec(source_name), get_codec(target_name), text,
        port_rename_map={} if port_map is None else port_map, **more,
    )


def _unchecked(
    source_name: str, target_name: str, text: str,
    port_map: dict[str, str | None] | None = None,
) -> MigrationJob:
    return run_plan_with_overrides(
        get_codec(source_name), get_codec(target_name), text,
        port_rename_map={} if port_map is None else port_map,
    )


def _what_went(job: MigrationJob) -> list[str]:
    """The lines the check adds for what went with a dropped name,
    from the translator's record: none where nothing rendered.  What
    the record holds is held to the tree it was read from in
    ``test_what_goes_with_a_dropped_name.py``."""
    if job.rendered is None or job._taken_with_drops is None:
        return []
    return what_went_lines(
        "port_rename", dropped="interface", **job._taken_with_drops.model_dump(),
    )


def _rest(job: MigrationJob, *, checked: bool = False) -> dict:
    """Everything of a job but what the check may change, and what
    differs between any two runs.

    A *checked* job is one of the check, whose warnings end in the
    lines it adds for what went with a dropped name: they are asserted
    to be there, last, and then taken out."""
    data = job.model_dump(mode="json")
    for key in (
        "id", "created_at", "completed_at", "status", "error",
        "fused_ports", "unresolved_ports", "untranslated_ports",
        "unbound_ports",
    ):
        data.pop(key)
    if checked:
        added = _what_went(job)
        kept = len(data["warnings"]) - len(added)
        assert data["warnings"][kept:] == added
        del data["warnings"][kept:]
    return data


# ---------------------------------------------------------------------------
# The read-back: the rendered output, parsed again with the target's parser
# ---------------------------------------------------------------------------

#: How many times the read-back has been asked, so that a test which
#: is meant to ask it can show that it did.
_READ_BACKS = {"asked": 0}


def _addresses(iface) -> list[str]:
    return [a.ip for a in iface.ipv4_addresses] + [a.ip for a in iface.ipv6_addresses]


def _configured(tree) -> set[str]:
    """The names *tree* configures something under: an interface, a
    LAG, a member of a LAG, a port in a VLAN's lists.  Written out
    here so that the oracle does not take the translator's word for
    which names those are.  A name the config only refers to is
    :func:`_referred_to`."""
    names: set[str] = set()
    for iface in tree.interfaces:
        names.add(iface.name)
        if iface.lag_member_of:
            names.add(iface.lag_member_of)
    for vlan in tree.vlans:
        names.update(vlan.tagged_ports)
        names.update(vlan.untagged_ports)
    for lag in tree.lags:
        names.add(lag.name)
        names.update(lag.members)
    return names


def _referred_to(tree) -> set[str]:
    """The names *tree* REFERS to an interface by: a static route's
    interface (a route that discards names none), a DHCP pool's, a
    VRRP group's tracked interfaces, a VTEP's source, the parent a
    VLAN interface rides on, the interface a tunnel leaves from.
    Written out here, as :func:`_configured` is.  Up to 0.8.2 a name
    in one of these places that the translator could not read held
    no job: ``ip route ... Serial5/0:2`` from IOS-XE was a route out
    of ``Serial5/0:2`` on EOS, in a job that said ``completed``."""
    names: set[str] = set()
    for route in tree.static_routes:
        if route.interface and not route.discards:
            names.add(route.interface)
    for pool in tree.dhcp_servers:
        if pool.interface:
            names.add(pool.interface)
    for iface in tree.interfaces:
        for group in iface.vrrp_groups:
            names.update(group.track_interfaces)
        if iface.vlan_parent:
            names.add(iface.vlan_parent)
        if iface.tunnel_source_interface:
            names.add(iface.tunnel_source_interface)
    for vtep in tree.vxlan_vnis:
        if vtep.source_interface:
            names.add(vtep.source_interface)
    return names


#: The types of a VLAN's own interface, which rides on no port.
_VLAN_INTERFACE_TYPES = ("ianaift:l3ipvlan", "ianaift:l2vlan")


def _rides_on(iface) -> str:
    """The port *iface* rides on, read here by hand: a VLAN's own
    interface rides on none and is its own; a sub-interface whose
    config states its port rides on that port; one named
    ``<port>.<digits>`` on the port; anything else is a port of its
    own."""
    if iface.interface_type in _VLAN_INTERFACE_TYPES:
        return iface.name
    if iface.dot1q_vlan is not None and iface.vlan_parent and iface.vlan_parent != iface.name:
        return iface.vlan_parent
    port, dot, unit = iface.name.rpartition(".")
    return port if dot and port and unit.isdigit() else iface.name


def _in_text(ip: str, text: str) -> bool:
    """*ip* stands in *text* as an address of its own, not as the
    front of a longer one."""
    return re.search(r"(?<![\w.:])" + re.escape(ip) + r"(?![\w:]|\.\d)", text) is not None


#: Codec pairs of ONE platform, typed here by hand: IOS-XE as CLI
#: text and over NETCONF.  A name of one is a name of the other.
_ONE_PLATFORM = ({"cisco_iosxe", "cisco_iosxe_cli"},)

#: Platforms on which an operator chooses interface names as free
#: text, typed here by hand.
_FREE_TEXT = {"fortigate_cli", "mikrotik_routeros"}

#: The line that opens a VLAN's interface in the output of each
#: target that calls it ``Vlan<id>``, typed here by hand from what
#: the platforms print, so that the oracle does not put to a codec
#: the question the pipeline puts to it.
_OPENS_A_VLAN_INTERFACE = {
    "arista_eos": "interface {name}",
    "cisco_iosxe_cli": "interface {name}",
    "cisco_nxos": "interface {name}",
    "cisco_iosxe": "<name>{name}</name>",
}


def _left_by_the_translator(tree, job: MigrationJob) -> list[str]:
    """The names *tree* configures something under, or refers to an
    interface by, that the translator's own warning says it could not
    classify and left as they were, sorted -- and each sub-interface
    of such a name (a
    tag and the port it rides on, typed as a port or a LAG is, not
    as a VLAN interface): it goes where its port goes, which is
    nowhere, and the warning names the port alone."""
    def warned(name: str) -> bool:
        return any(
            line.endswith(f"could not classify port name {name!r}; left verbatim")
            for line in job.warnings
        )

    left = {name for name in _configured(tree) | _referred_to(tree) if warned(name)}
    for iface in tree.interfaces:
        if (
            iface.dot1q_vlan is not None and iface.vlan_parent
            and iface.vlan_parent != iface.name
            and iface.interface_type not in ("ianaift:l3ipvlan", "ianaift:l2vlan")
            and warned(iface.vlan_parent)
        ):
            left.add(iface.name)
    return sorted(left)


def _right_as_it_stands(
    name: str, tree, source: CodecBase, target: CodecBase, rendered: str,
) -> bool:
    """The oracle's own answer to whether *name*, left as the source
    config has it, is no foreign name in *rendered*.

    Between two codecs of one platform it is the platform's own.
    Otherwise one case is known here, and it is read from the text:
    a VLAN's interface -- the source parser typed it so, the name is
    ``Vlan`` and the id of a VLAN the source config has, and the
    source is no platform where a name is free text -- on a target
    that opens that interface with that very name."""
    if {source.name, target.name} in _ONE_PLATFORM:
        return True
    opens = _OPENS_A_VLAN_INTERFACE.get(target.name)
    if opens is None or source.name in _FREE_TEXT:
        return False
    types = {iface.interface_type for iface in tree.interfaces if iface.name == name}
    if types != {"ianaift:l3ipvlan"} or name not in {f"Vlan{vlan.id}" for vlan in tree.vlans}:
        return False
    return opens.format(name=name) in {row.strip() for row in rendered.splitlines()}


def read_back(
    source: CodecBase, target: CodecBase, text: str, job: MigrationJob,
    port_map: dict[str, str | None],
) -> list[str]:
    """What the rendered output of *job* shows that a job called
    ``completed`` must not, as complaints; ``[]`` when it shows none.

    * An interface of the output that carries addresses of two
      source interfaces: two interfaces were written as one.
    * A port of the output that interfaces of two source ports ride
      on (:func:`_rides_on`, on both sides), each interface holding
      the addresses of one, and one of them a UNIT of its source port:
      a unit of port 1 on the port port 0 is written as -- port 1's
      VLAN on port 0, though the unit has a name of its own.  Two
      interfaces that are units of no source port may ride on one port
      of the output: that is how a target writes them (an IOS XR
      ``Loopback0`` and ``Loopback123`` are ``lo0.0`` and ``lo0.123``
      on Junos).  (An interface that holds the addresses of two is
      said by the rule above, and not again here.)
    * An interface of the source that has an address and is not in
      the output -- a hardware port, a loopback, a tunnel, a hardware
      switch: any -- unless the job lists it in ``port_drops`` and an
      entry of *port_map* decided it (its own, or one that dropped
      the port it is a unit of).
    * A name the source config configures something under, or
      refers to an interface by, that the translator's own warning
      says it could not classify and left as it was -- unless the
      name is the target's own as it stands
      (:func:`_right_as_it_stands`).  (The warning is there only
      while no entry decided the name: one that has an entry is
      never classified.)

    An address counts only where one source interface holds it.  An
    interface is in the output when the target's parser gives back
    one with its address -- or, failing that, when the address
    stands in the text: a target's own form need not read back as an
    interface (the AOS-S ``oobm`` block, a VLAN's address in its
    VLAN stanza), and a check that allowed for that in no branch
    would report an interface that is there.
    """
    _READ_BACKS["asked"] += 1
    before = source.parse(text)
    after = target.parse(job.rendered)
    holders: dict[str, list[str]] = {}
    for iface in before.interfaces:
        for ip in _addresses(iface):
            holders.setdefault(ip, []).append(iface.name)
    # An address says which interface it came from only where one
    # source interface holds it: the same address in two routing
    # instances is nobody's.
    owner = {ip: names[0] for ip, names in holders.items() if len(names) == 1}

    port_of = {iface.name: _rides_on(iface) for iface in before.interfaces}
    complaints: list[str] = []
    riders: dict[str, set[str]] = {}
    with_a_unit: set[str] = set()
    for iface in after.interfaces:
        sources = sorted({owner[ip] for ip in _addresses(iface) if ip in owner})
        if len(sources) > 1:
            complaints.append(
                f"{iface.name!r} in the output carries the addresses of {sources}"
            )
        elif sources:
            on = _rides_on(iface)
            riders.setdefault(on, set()).add(port_of[sources[0]])
            if port_of[sources[0]] != sources[0]:
                with_a_unit.add(on)
    for port, ports in sorted(riders.items()):
        if len(ports) > 1 and port in with_a_unit:
            complaints.append(
                f"{port!r} in the output carries interfaces of the ports {sorted(ports)}"
            )

    read = {ip for iface in after.interfaces for ip in _addresses(iface)}
    dropped_by_entry = {name for name, to in port_map.items() if to is None}
    for iface in before.interfaces:
        mine = [ip for ip in _addresses(iface) if owner.get(ip) == iface.name]
        if not mine:
            continue
        if read.intersection(mine) or any(_in_text(ip, job.rendered) for ip in mine):
            continue
        port = iface.name.rpartition(".")[0]
        decided = iface.name in port_map or port in dropped_by_entry
        if not (iface.name in job.port_drops and decided):
            complaints.append(
                f"{iface.name!r} has an address and is not in the output, "
                f"and no entry of the port map decided it"
            )

    for name in _left_by_the_translator(before, job):
        if not _right_as_it_stands(name, before, source, target, job.rendered):
            complaints.append(
                f"{name!r} was left as the source config has it, and no "
                f"entry of the port map decided it"
            )
    return complaints


# ---------------------------------------------------------------------------
# Small configs, one per branch
# ---------------------------------------------------------------------------

#: A stacked AOS-S switch: ``1/1`` is an access port and ``1/A1`` a
#: port of the uplink module.  No other vendor's names have a letter
#: slot, so both are written ``Ethernet1`` on EOS.  (No address on
#: the VLAN: its interface is a name of its own, and has a test of
#: its own below.)
_AOSS_TWO_PORTS = """; JL322A Configuration Editor; Created on release #WC.16.11.0001
hostname "sw"
module 1 type jl322a
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/1-1/2,1/A1
   exit
"""

#: A Junos router: a port, the loopback, and a VTEP whose source names
#: the loopback as Junos does, by its unit (which the tree keeps in the
#: device's record, ``lo0``).
_JUNOS = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
    "set interfaces lo0 unit 0 family inet address 192.0.2.1/32",
    "set switch-options vtep-source-interface lo0.0",
    "set vlans VLAN100 vlan-id 100",
    "set vlans VLAN100 vxlan vni 10100",
    "",
])
#: ... and a statement that refers to the loopback as ``lo0.0``, by the
#: name the tree keeps: a VRRP group that tracks it.  (The VTEP line
#: above was this example, and its source is the device's record now:
#: ``lo0.0`` there is ``lo0`` in the tree.)
_JUNOS_UNIT_0 = _JUNOS + "\n".join([
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 "
    "vrrp-group 1 virtual-address 10.1.0.254",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24 "
    "vrrp-group 1 track interface lo0.0 priority-cost 10",
    "",
])
#: ... and an ``irb`` and a ``vlan`` unit of one VLAN beside it (the
#: two Junos grammars' names for a VLAN interface): every target that
#: has a VLAN interface names both after the VLAN.  (A unit of ``lo0``
#: was this example, and is a loopback of its own now: ``lo0.2`` is
#: ``Loopback2``.)
_JUNOS_TWO_VLAN_INTERFACES = _JUNOS + "\n".join([
    "set interfaces irb unit 100 family inet address 192.0.2.65/26",
    "set interfaces vlan unit 100 family inet address 192.0.2.2/32",
    "",
])
#: ... and a port of a second FPC, which a target that numbers its
#: ports in one run names as the first one's.
_JUNOS_TWO_FPCS = _JUNOS + "set interfaces ge-1/0/1 unit 0 family inet address 10.2.0.1/24\n"

#: Two aggregates numbered from 0, which IOS numbers from 1.
_JUNOS_TWO_LAGS = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 ether-options 802.3ad ae0",
    "set interfaces ge-0/0/2 ether-options 802.3ad ae1",
    "set interfaces ae0 unit 0 family inet address 10.0.0.1/24",
    "set interfaces ae1 unit 0 family inet address 10.0.1.1/24",
    "",
])

#: A port, the loopback, two VLAN interfaces of one VLAN, and the
#: management port, which IOS-XE has no name for.
_JUNOS_BOTH = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
    "set interfaces lo0 unit 0 family inet address 192.0.2.1/32",
    "set interfaces irb unit 100 family inet address 192.0.2.65/26",
    "set interfaces vlan unit 100 family inet address 192.0.2.2/32",
    "set interfaces fxp0 unit 0 family inet address 198.51.100.9/24",
    "",
])

#: An NX-OS switch with its management port.
_NXOS_MGMT = "\n".join([
    "!Command: show running-config", "version 9.3(11) Bios:version", "hostname r1", "",
    "interface Ethernet1/1", "  no switchport", "  ip address 10.1.0.1/24", "",
    "interface mgmt0", "  vrf member management", "  ip address 192.0.2.9/24", "",
])

#: ... and one whose ports AOS-S has no name for, one with a unit.
_NXOS_UNIT = "\n".join([
    "!Command: show running-config", "version 9.3(11) Bios:version", "hostname r1", "",
    "interface Ethernet1/1", "  description PARENT", "  no switchport", "",
    "interface Ethernet1/1.54", "  encapsulation dot1q 300", "  ip address 10.54.0.1/24", "",
    "interface Ethernet1/2", "  no switchport", "  ip address 10.2.0.1/24", "",
])

#: An access port and the VLAN interface of its VLAN.
_IOS_SVI = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "vlan 10", " name users", "!",
    "interface GigabitEthernet1/0/1", " switchport mode access",
    " switchport access vlan 10", "!",
    "interface Vlan10", " ip address 10.10.0.1 255.255.255.0", "!", "end", "",
])

#: Two routed ports, and a route that names the first in lower case.
_IOS_TWO_SPELLINGS = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "interface GigabitEthernet1/0/1", " ip address 10.1.0.1 255.255.255.0", "!",
    "interface GigabitEthernet1/0/2", " ip address 10.2.0.1 255.255.255.0", "!",
    "ip route 10.9.0.0 255.255.0.0 gigabitethernet1/0/1", "!",
    "end", "",
])

#: A VyOS port with a ``vif 0``.  It was unit 0 with a stanza of its
#: own; 0 is no VLAN id, and the block is left out.
_VYOS_VIF_0 = "\n".join([
    "interfaces {", "    ethernet eth1 {", "        address 10.1.0.1/24",
    "        vif 0 {", "            address 10.54.0.1/24", "        }", "    }",
    "    ethernet eth2 {", "        address 10.2.0.1/24", "    }", "}",
    "system {", "    host-name r1", "}",
    '// vyos-config-version: "system@27:interfaces@29"', "",
])


#: Two routed ports of an EOS switch.
_EOS_TWO_PORTS = "\n".join([
    "! device: sw (DCS-7050SX-64, EOS-4.26.0F)", "hostname sw", "!",
    "interface Ethernet1", "   no switchport", "   ip address 10.1.0.1/24", "!",
    "interface Ethernet2", "   no switchport", "   ip address 10.2.0.1/24", "!",
    "end", "",
])

#: A Junos port, and a line that refers to unit 0 of ANOTHER port --
#: one the config has no interface for.
_JUNOS_STRAY_UNIT = "\n".join([
    "set system host-name r1",
    "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
    "set system services dhcp-local-server group g1 interface ge-0/0/0.0",
    "set access address-assignment pool g1 family inet network 10.0.0.0/24",
    "",
])

#: RouterOS, where an operator names interfaces and letter case tells
#: two of them apart: ``WAN`` and ``wan`` are two ports.
_ROUTEROS_TWO_CASES = "\n".join([
    "# by RouterOS 7.13",
    "/interface ethernet",
    "set [ find default-name=ether1 ] name=WAN",
    "set [ find default-name=ether2 ] name=wan",
    "/ip address",
    "add address=10.1.0.1/24 interface=WAN",
    "add address=10.2.0.1/24 interface=wan",
    "",
])

#: FortiOS, where letter case is part of a name too: a port, and the
#: management port, which IOS-XE has no name for.
_FORTIOS_MGMT = "\n".join([
    "#config-version=FGT60F-7.2.5-FW-build1517-230606:opmode=0:vdom=0",
    "config system interface",
    '    edit "port1"', "        set ip 10.1.0.1 255.255.255.0", "    next",
    '    edit "mgmt"', "        set ip 192.0.2.9 255.255.255.0", "    next",
    "end", "",
])

#: A FortiGate whose LAN address is on its hardware switch: a logical
#: name no other vendor has a form for.
_FORTIOS_HARD_SWITCH = "\n".join([
    "#config-version=FGT60F-7.2.5-FW-build1517-230606:opmode=0:vdom=0",
    "config system interface",
    '    edit "wan1"', "        set ip 198.51.100.2 255.255.255.252", "    next",
    '    edit "internal"', "        set ip 192.168.1.99 255.255.255.0",
    "        set type hard-switch", "    next",
    "end", "",
])

#: A Catalyst port, and the port of a virtual router: ``GigabitEthernet1``
#: has no slot, and the IOS-XE classifier does not read it.  A route
#: to ``Null0`` beside them: a name in a place a port name goes that
#: is no interface of the config.
_IOS_UNREAD = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "interface GigabitEthernet1/0/1", " ip address 10.1.0.1 255.255.255.0", "!",
    "interface GigabitEthernet1", " ip address 10.2.0.1 255.255.255.0", "!",
    "ip route 10.50.0.0 255.255.0.0 Null0", "!",
    "end", "",
])

#: An AOS-S switch whose VLAN has an address.  Its parser carries the
#: address on an interface it names ``Vlan20``, which its classifier
#: reads as VLAN 20's interface (and, up to 0.8.2, did not read).
_AOSS_VLAN_ADDRESS = """; JL322A Configuration Editor; Created on release #WC.16.11.0001
hostname "sw"
module 1 type jl322a
vlan 1
   name "DEFAULT_VLAN"
   untagged 1/1-1/2
   exit
vlan 20
   name "users"
   tagged 1/2
   ip address 10.0.20.1 255.255.255.0
   exit
"""


# ---------------------------------------------------------------------------
# 1. Two source names on one name of the output
# ---------------------------------------------------------------------------


_XR_P0, _XR_P1 = "GigabitEthernet0/0/0/0", "GigabitEthernet0/0/0/1"

#: An IOS XR port 0 with an address, and a unit of port 1 that has no
#: line for its port.  IOS XR counts ports from 0; a target that counts
#: from 1 writes ports 0 and 1 of a card as one port, and the unit of
#: port 1 on it.
_IOSXR_UNIT_OF_PORT_1 = "\n".join([
    "hostname r1",
    f"interface {_XR_P0}", " ipv4 address 10.1.0.1 255.255.255.0", "!",
    f"interface {_XR_P1}.100",
    " ipv4 address 10.1.100.1 255.255.255.0", " encapsulation dot1q 100", "!",
    "end", "",
])

#: Units of ports 0 and 1, and no line for either port.
_IOSXR_UNITS_OF_TWO_PORTS = "\n".join([
    "hostname r1",
    f"interface {_XR_P0}.100",
    " ipv4 address 10.1.100.1 255.255.255.0", " encapsulation dot1q 100", "!",
    f"interface {_XR_P1}.200",
    " ipv4 address 10.1.200.1 255.255.255.0", " encapsulation dot1q 200", "!",
    "end", "",
])

#: Two units of port 0, and no line for it: one port.
_IOSXR_UNITS_OF_ONE_PORT = _IOSXR_UNITS_OF_TWO_PORTS.replace(
    f"interface {_XR_P1}.200", f"interface {_XR_P0}.200",
)


class TestTwoNamesOnOneName:
    def test_two_hardware_ports(self) -> None:
        job = _checked("aruba_aoss", "arista_eos", _AOSS_TWO_PORTS)
        assert job.status == PARTIAL
        assert job.fused_ports == {"Ethernet1": ["1/1", "1/A1"]}
        assert job.unresolved_ports == []
        # The job the translator's warning used to be all there was of.
        assert _unchecked("aruba_aoss", "arista_eos", _AOSS_TWO_PORTS).status == COMPLETED

    def test_a_port_and_a_logical_name(self) -> None:
        """Whoever decided it: here an entry puts the VLAN interface
        on the name the translator gives the access port."""
        job = _checked(
            "cisco_iosxe_cli", "arista_eos", _IOS_SVI, {"Vlan10": "Ethernet1"},
        )
        assert job.status == PARTIAL
        assert job.fused_ports == {"Ethernet1": ["GigabitEthernet1/0/1", "Vlan10"]}

    @pytest.mark.parametrize(
        ("text", "target_name", "expected"),
        [
            (
                _JUNOS_TWO_VLAN_INTERFACES, "arista_eos",
                {"Vlan100": ["irb.100", "vlan.100"]},
            ),
            (_JUNOS_TWO_LAGS, "cisco_iosxe_cli", {"Port-channel1": ["ae0", "ae1"]}),
        ],
        ids=["two VLAN interfaces", "two aggregates"],
    )
    def test_two_logical_names(self, text: str, target_name: str, expected: dict) -> None:
        """With no device declared there is no pairing whose ports
        alone need protecting: two VLAN interfaces on one are two
        interfaces written as one, and no hardware port is in it."""
        job = _checked("juniper_junos", target_name, text)
        assert job.fused_ports == expected
        assert not set(job.source_ports).intersection(*expected.values())
        assert job.status == PARTIAL
        assert _unchecked("juniper_junos", target_name, text).status == COMPLETED

    def test_it_is_cleared_by_a_name_of_its_own(self) -> None:
        job = _checked("aruba_aoss", "arista_eos", _AOSS_TWO_PORTS, {"1/A1": "Ethernet49"})
        assert (job.status, job.fused_ports, job.error) == (COMPLETED, {}, None)

    def test_it_is_cleared_by_dropping_one(self) -> None:
        job = _checked("aruba_aoss", "arista_eos", _AOSS_TWO_PORTS, {"1/A1": None})
        assert (job.status, job.fused_ports, job.unresolved_ports) == (COMPLETED, {}, [])
        assert job.port_drops == ["1/A1"]

    def test_a_dropped_name_frees_its_name(self) -> None:
        """A name that was dropped reached no name, so it shares
        none: the port sent to where it stood has that name to
        itself."""
        entries: dict[str, str | None] = {"Ethernet1": None, "Ethernet2": "Ethernet1"}
        job = _checked("arista_eos", "arista_eos", _EOS_TWO_PORTS, entries)
        assert job.port_drops == ["Ethernet1"]
        assert job.port_renames == {"Ethernet2": "Ethernet1"}
        assert (job.status, job.fused_ports, job.error) == (COMPLETED, {}, None)
        assert read_back(
            get_codec("arista_eos"), get_codec("arista_eos"), _EOS_TWO_PORTS, job, entries,
        ) == []

    def test_two_entries_on_one_name_are_said(self) -> None:
        """An operator who sends two ports to one name on purpose has
        still written two interfaces as one, and the job says so --
        as it does where devices are declared
        (``port_mapping_plan.fused``, whoever decided it)."""
        job = _checked(
            "aruba_aoss", "arista_eos", _AOSS_TWO_PORTS,
            {"1/A1": "Ethernet7", "1/2": "Ethernet7"},
        )
        assert job.status == PARTIAL
        assert job.fused_ports == {"Ethernet7": ["1/2", "1/A1"]}

    def test_names_compare_as_the_target_does(self) -> None:
        """``Trk1`` and ``trk1`` are one port on AOS-S and on EOS;
        ``DMZ`` and ``dmz`` are two interfaces on FortiOS, where an
        operator chooses the names."""
        entries = {"GigabitEthernet1/0/1": "Trk1", "GigabitEthernet1/0/2": "trk1"}
        job = _checked("cisco_iosxe_cli", "aruba_aoss", _IOS_TWO_SPELLINGS, entries)
        assert job.fused_ports == {
            "Trk1": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"],
        }
        entries = {"GigabitEthernet1/0/1": "DMZ", "GigabitEthernet1/0/2": "dmz"}
        job = _checked(
            "cisco_iosxe_cli", "fortigate_cli", _IOS_TWO_SPELLINGS, entries, force=True,
        )
        assert job.fused_ports == {}

    def test_two_spellings_of_one_source_are_one(self) -> None:
        """IOS names have no letter case: the route's
        ``gigabitethernet1/0/1`` is the port, not a second one."""
        job = _checked("cisco_iosxe_cli", "arista_eos", _IOS_TWO_SPELLINGS)
        assert job.port_renames["gigabitethernet1/0/1"] == "Ethernet1"
        assert job.port_renames["GigabitEthernet1/0/1"] == "Ethernet1"
        assert (job.status, job.fused_ports) == (COMPLETED, {})


#: Two routed ports of a Catalyst, and nothing else that names either.
_IOS_TWO_ROUTED = "\n".join([
    "!", "version 17.9", "hostname r1", "!",
    "interface GigabitEthernet1/0/1", " no switchport", " ip address 10.1.0.1 255.255.255.0", "!",
    "interface GigabitEthernet1/0/2", " no switchport", " ip address 10.2.0.1 255.255.255.0", "!",
    "end", "",
])

_PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")

#: Names that are two strings and one interface to the target's own
#: reader: unit 0 of a Junos port is where Junos writes the port's
#: address, and EOS reads ``Ethernet 1`` as ``Ethernet1``.  Each row:
#: source, target, config, then for each path (no devices, both
#: devices) the entry that sends the second port onto the first and
#: the group the job lists; last, the two devices.  The paths differ
#: where the first port goes: the translator sends ``GigabitEthernet1/0/1``
#: to ``ge-1/0/1``, and the pairing to the EX4300's first port.
_ONE_TO_THE_TARGET = {
    "unit 0 of a Junos port": (
        "cisco_iosxe_cli", "juniper_junos", _IOS_TWO_ROUTED,
        (
            {"GigabitEthernet1/0/2": "ge-1/0/1.0"},
            {"ge-1/0/1": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]},
        ),
        (
            {"GigabitEthernet1/0/2": "ge-0/0/0.0"},
            {"ge-0/0/0": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]},
        ),
        ("cisco_iosxe/C9300-24P", "juniper_junos/EX4300-48T"),
    ),
    "a space in an EOS name": (
        "cisco_iosxe_cli", "arista_eos", _IOS_TWO_ROUTED,
        (
            {"GigabitEthernet1/0/2": "Ethernet 1"},
            {"Ethernet1": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]},
        ),
        (
            {"GigabitEthernet1/0/2": "Ethernet 1"},
            {"Ethernet1": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"]},
        ),
        ("cisco_iosxe/C9300-24P", "arista_eos/DCS-7050SX-64"),
    ),
    "a space, EOS onto EOS": (
        "arista_eos", "arista_eos", _EOS_TWO_PORTS,
        ({"Ethernet2": "Ethernet 1"}, {"Ethernet1": ["Ethernet1", "Ethernet2"]}),
        ({"Ethernet2": "Ethernet 1"}, {"Ethernet1": ["Ethernet1", "Ethernet2"]}),
        ("arista_eos/DCS-7050SX-64", "arista_eos/DCS-7050SX-64"),
    ),
}


def _with_devices(case: str) -> MigrationJob:
    source, target, text, _, (entry, _), (theirs, ours) = _ONE_TO_THE_TARGET[case]
    return run_plan_with_models(
        get_codec(source), get_codec(target), text,
        inventory_from_profile(_PROFILES[theirs]),
        inventory_from_profile(_PROFILES[ours]),
        port_rename_map=entry,
    )


class TestTwoNamesTheTargetReadsAsOne:
    """Two names of the output that differ as strings, and that the
    target reads as one interface.  The names were compared as each
    platform compares them -- letter case and the space around a name
    -- and an entry that sent a second port to ``ge-0/0/0.0`` or to
    ``Ethernet 1`` wrote two interfaces as one in a job that said
    ``completed``, ``fused_ports`` empty.  What finds it is the output
    read back with the target's parser: an interface that holds the
    addresses of two names of the tree that was rendered."""

    @pytest.mark.parametrize("case", sorted(_ONE_TO_THE_TARGET))
    def test_no_devices_declared(self, case: str) -> None:
        source, target, text, (entry, group), _, _ = _ONE_TO_THE_TARGET[case]
        job = _checked(source, target, text, entry)
        assert job.status == PARTIAL
        assert job.fused_ports == group
        assert job.error.startswith(NOT_SETTLED)
        assert read_back(get_codec(source), get_codec(target), text, job, entry) != []

    @pytest.mark.parametrize("case", sorted(_ONE_TO_THE_TARGET))
    def test_both_devices_declared(self, case: str) -> None:
        _, (_, group), _ = _ONE_TO_THE_TARGET[case][3:]
        job = _with_devices(case)
        assert job.status == PARTIAL
        assert job.fused_ports == group

    @pytest.mark.parametrize("case", sorted(_ONE_TO_THE_TARGET))
    def test_the_read_back_is_what_holds_it(self, case: str, monkeypatch) -> None:
        """Handed a read-back that finds nothing, each of these jobs
        says ``completed``: no other check sees them."""
        monkeypatch.setattr(migration_pipeline, "_fused_in_the_output", lambda *a, **k: {})
        source, target, text, (entry, _), _, _ = _ONE_TO_THE_TARGET[case]
        assert _checked(source, target, text, entry).status == COMPLETED
        assert _with_devices(case).status == COMPLETED

    def test_a_name_of_its_own_settles_it(self) -> None:
        job = _checked(
            "cisco_iosxe_cli", "arista_eos", _IOS_TWO_ROUTED,
            {"GigabitEthernet1/0/2": "Ethernet 7"},
        )
        assert (job.status, job.fused_ports, job.error) == (COMPLETED, {}, None)

    def test_one_group_is_said_once(self) -> None:
        """Where the names compare as one as well (``ETHERNET1`` and
        ``Ethernet1`` on EOS), the group is the one the names give, not
        a second from the read-back."""
        job = _checked(
            "cisco_iosxe_cli", "arista_eos", _IOS_TWO_ROUTED,
            {"GigabitEthernet1/0/2": "ETHERNET1"},
        )
        assert job.fused_ports == {
            "Ethernet1": ["GigabitEthernet1/0/1", "GigabitEthernet1/0/2"],
        }

    def test_an_abbreviation_is_not_seen(self) -> None:
        """Open, and in the known limitations: IOS-XE takes ``Gi0/1``
        for ``GigabitEthernet0/1`` and its parser keeps the two apart,
        so the read-back finds two interfaces, one address each.  The
        change that mends it moves this pin."""
        job = _checked(
            "arista_eos", "cisco_iosxe_cli", _EOS_TWO_PORTS, {"Ethernet2": "Gi0/1"},
        )
        assert job.port_renames == {"Ethernet1": "GigabitEthernet0/1", "Ethernet2": "Gi0/1"}
        assert (job.status, job.fused_ports) == (COMPLETED, {})

    def test_two_cases_of_one_aoss_port_are_one_port(self) -> None:
        """The other way round: AOS-S writes ``1/A1`` and ``1/a1`` for
        one port, and an entry for one is the other's, so both end on
        one name and that is one interface, not two."""
        text = _AOSS_TWO_PORTS + 'interface 1/a1\n   name "uplink"\n   exit\n'
        job = _checked("aruba_aoss", "arista_eos", text, {"1/A1": "Ethernet49"})
        assert {k: v for k, v in job.port_renames.items() if k.casefold() == "1/a1"} == {
            "1/A1": "Ethernet49", "1/a1": "Ethernet49",
        }
        assert (job.status, job.fused_ports) == (COMPLETED, {})


class TestTheReadBackHelpers:
    """The pieces of the read-back, each on a job built by hand."""

    def test_an_address_two_names_hold_is_nobodys(self) -> None:
        owned = migration_pipeline._owned_addresses(
            {"Ethernet1": {"10.1.0.1"}, "ETHERNET1": {"10.9.0.1"}, "Ethernet2": {"10.1.0.1", "10.2.0.1"}},
            fold_target=True,
        )
        assert owned == {"10.9.0.1": "ethernet1", "10.2.0.1": "ethernet2"}

    def test_addresses_are_written_one_way(self) -> None:
        iface = SimpleNamespace(
            ipv4_addresses=[SimpleNamespace(ip="10.1.0.1")],
            ipv6_addresses=[SimpleNamespace(ip="2001:DB8:0::1"), SimpleNamespace(ip=" ")],
        )
        assert migration_pipeline._addresses_of(iface) == {"10.1.0.1", "2001:db8::1"}

    def test_a_group_already_held_is_not_added(self) -> None:
        fused = {"Ethernet1": ["a", "b"]}
        found = {"Ethernet1": ["a", "b"], "Ethernet3": ["c", "d"], "Ethernet5": ["e", "f"]}
        covered = {"x": ["e", "f", "g"]}
        assert migration_pipeline._with_groups(fused, found, covered) == {
            "Ethernet1": ["a", "b"], "Ethernet3": ["c", "d"],
        }

    def test_a_group_under_a_name_already_listed_joins_it(self) -> None:
        fused = {"Ethernet1": ["a", "b"]}
        assert migration_pipeline._with_groups(fused, {"Ethernet1": ["b", "c"]}) == {
            "Ethernet1": ["a", "b", "c"],
        }

    def test_an_output_that_cannot_be_read_is_said(self) -> None:
        job = MigrationJob(source_codec="arista_eos", target_codec="arista_eos")
        found = migration_pipeline._fused_in_the_output(
            job, get_codec("arista_eos"), {"Ethernet1": {"10.1.0.1"}, "Ethernet2": {"10.2.0.1"}},
            fold_source=True, fold_target=True, read=None,
        )
        assert found == {}
        assert [w for w in job.warnings if "could not be read back" in w]

    def test_nothing_is_read_where_one_name_holds_the_addresses(self) -> None:
        """One owner cannot be two interfaces: the output is not
        parsed (``read`` would be used, and is a value no parser
        gives)."""
        job = MigrationJob(source_codec="arista_eos", target_codec="arista_eos")
        found = migration_pipeline._fused_in_the_output(
            job, get_codec("arista_eos"), {"Ethernet1": {"10.1.0.1", "10.2.0.1"}},
            fold_source=True, fold_target=True, read=object(),
        )
        assert (found, job.warnings) == ({}, [])


class TestAUnitIsOnItsPort:
    """A unit is on its port, whether or not the config has a line
    for the port.  The translator writes a unit of port 1 as a unit of
    the name it gives port 1 -- on a target that counts ports from 1,
    the name it gives port 0 as well -- and the job said ``completed``
    with port 1's VLAN on port 0: no name of the config was port 1's,
    so no two names of the config shared one."""

    @pytest.mark.parametrize(
        ("target_name", "on"),
        [
            ("arista_eos", "Ethernet1"),
            ("aruba_aoscx", "1/1/1"),
            ("aruba_aoss", "1/1"),
            ("dell_os10", "ethernet1/1/1"),
            ("fortigate_cli", "port1"),
            ("mikrotik_routeros", "ether1"),
        ],
    )
    def test_onto_a_target_that_counts_from_1(self, target_name: str, on: str) -> None:
        job = _checked("cisco_iosxr", target_name, _IOSXR_UNIT_OF_PORT_1)
        assert job.status == PARTIAL
        assert job.fused_ports == {on: [_XR_P0, _XR_P1]}
        assert "both devices" in job.error

    @pytest.mark.parametrize(
        "target_name", ["cisco_iosxe_cli", "cisco_nxos", "juniper_junos", "opnsense"],
    )
    def test_onto_a_target_that_counts_from_0(self, target_name: str) -> None:
        job = _checked("cisco_iosxr", target_name, _IOSXR_UNIT_OF_PORT_1)
        assert (job.status, job.fused_ports) == (COMPLETED, {})

    @pytest.mark.parametrize(
        "entries",
        [{_XR_P1: "Ethernet2"}, {f"{_XR_P1}.100": "Ethernet2.100"}],
        ids=["the port", "the unit"],
    )
    def test_an_entry_settles_it(self, entries: dict[str, str]) -> None:
        """An entry for the port the config has no line for, or for
        its unit, puts the unit on a port of its own."""
        job = _checked("cisco_iosxr", "arista_eos", _IOSXR_UNIT_OF_PORT_1, entries)
        assert (job.status, job.fused_ports, job.error) == (COMPLETED, {}, None)
        assert job.port_renames[f"{_XR_P1}.100"] == "Ethernet2.100"

    def test_units_of_two_ports_with_no_lines(self) -> None:
        job = _checked("cisco_iosxr", "arista_eos", _IOSXR_UNITS_OF_TWO_PORTS)
        assert job.status == PARTIAL
        assert job.fused_ports == {"Ethernet1": [_XR_P0, _XR_P1]}
        assert _unchecked("cisco_iosxr", "arista_eos", _IOSXR_UNITS_OF_TWO_PORTS).status == (
            COMPLETED
        )

    def test_units_of_one_port_are_on_one_port(self) -> None:
        job = _checked("cisco_iosxr", "arista_eos", _IOSXR_UNITS_OF_ONE_PORT)
        assert (job.status, job.fused_ports) == (COMPLETED, {})

    def test_it_is_the_check_that_says_so(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Without the ports its units imply, the job says
        ``completed``: the check is what holds it."""
        monkeypatch.setattr(migration_pipeline, "_ports_units_are_on", lambda *a, **k: {})
        job = _checked("cisco_iosxr", "arista_eos", _IOSXR_UNIT_OF_PORT_1)
        assert (job.status, job.fused_ports) == (COMPLETED, {})

    def test_the_ports_its_units_imply(self) -> None:
        implied = migration_pipeline._ports_units_are_on
        renames = {_XR_P0: "Ethernet1", f"{_XR_P1}.100": "Ethernet1.100"}
        assert implied([_XR_P0, f"{_XR_P1}.100"], renames, [], False) == {_XR_P1: "Ethernet1"}
        # A port the config names is not implied by its unit.
        assert implied([_XR_P1, f"{_XR_P1}.100"], renames, [], False) == {}
        # Nor by a unit that was dropped.
        assert implied([f"{_XR_P1}.100"], renames, [f"{_XR_P1}.100"], False) == {}
        # A unit 0 written as its port names no port of the output.
        assert implied(["ge-0/0/1.0"], {"ge-0/0/1.0": "Ethernet1"}, [], False) == {}
        # The port is the one the config states, where it states one:
        # an OPNsense ``vlan0.10`` whose ``<if>`` is ``igb0`` is on
        # ``igb0``, which the config names.
        renames = {"igb0": "Ethernet1", "vlan0.10": "Ethernet1.10"}
        assert implied(["igb0", "vlan0.10"], renames, [], False, {"vlan0.10": "igb0"}) == {}
        assert implied(["igb0", "vlan0.10"], renames, [], False) == {"vlan0": "Ethernet1"}
        # Given the source codec, only a port of a kind that carries
        # units: a Junos ``irb.100`` is a VLAN interface, on OPNsense
        # ``vlan0.100``, and ``vlan0`` is no port.
        junos = get_codec("juniper_junos")
        renames = {"irb.100": "vlan0.100", "ge-0/0/1.7": "igb1.7"}
        assert implied(["irb.100", "ge-0/0/1.7"], renames, [], False, source=junos) == {
            "ge-0/0/1": "igb1",
        }
        assert implied(["irb.100"], renames, [], False) == {"irb": "vlan0"}
        # Names compare as the source's do.
        names = ["GigabitEthernet1/0/1", "gigabitethernet1/0/1.10"]
        renames = {"gigabitethernet1/0/1.10": "Ethernet1.10"}
        assert implied(names, renames, [], True) == {}
        assert implied(names, renames, [], False) == {"gigabitethernet1/0/1": "Ethernet1"}


# ---------------------------------------------------------------------------
# 2. What is not a second interface
# ---------------------------------------------------------------------------


class TestWhatIsNotASecondInterface:
    # (AOS-CX was the third target: it tracks no interface, and the job
    # is `partial` for that before a name is checked.)
    @pytest.mark.parametrize("target_name", ["arista_eos", "cisco_nxos", "cisco_iosxe_cli"])
    def test_unit_0_beside_its_interface(self, target_name: str) -> None:
        """Junos refers to ``lo0`` as ``lo0.0``.  Both names end on
        the target's loopback, and they are one interface.  (The VRRP
        group that tracks ``lo0.0`` states no version, which NX-OS
        says in a comment line of the group, and the job there is held
        for that and for nothing else.)"""
        job = _checked("juniper_junos", target_name, _JUNOS_UNIT_0)
        assert job.port_renames["lo0.0"] == job.port_renames["lo0"]
        assert job.fused_ports == {} and NOT_SETTLED not in (job.error or "")
        reviews = [w for w in job.warnings if w.startswith("Review:")]
        if target_name in VERSION_SAID:
            assert len(reviews) == 1, reviews
            assert VERSION_SAID[target_name] in reviews[0], reviews
            assert job.status == PARTIAL
        else:
            assert (reviews, job.status, job.error) == ([], COMPLETED, None)

    def test_another_unit_is_a_second_interface(self) -> None:
        """``lo0.2`` is the loopback of a routing instance.  Put on
        ``Loopback0`` beside ``lo0`` by an entry, it is two interfaces
        in one -- and the reference ``lo0.0`` is still not a third."""
        text = _JUNOS_UNIT_0 + "set interfaces lo0 unit 2 family inet address 192.0.2.2/32\n"
        job = _checked("juniper_junos", "arista_eos", text, {"lo0.2": "Loopback0"})
        assert job.port_renames["lo0.0"] == "Loopback0"
        assert job.fused_ports == {"Loopback0": ["lo0", "lo0.2"]}
        assert job.status == PARTIAL

    def test_unit_0_with_a_stanza_of_its_own(self) -> None:
        """A name that is unit 0 of its port, where the tree that is
        rendered holds two interfaces under the one name, is a second
        interface: both are listed.  With one interface under it, it
        is a second way of writing the port."""
        job = MigrationJob(
            source_codec="vyos", target_codec="arista_eos",
            source_ports=["eth1"], source_other_names=["eth1.0"],
            port_renames={"eth1": "Ethernet1", "eth1.0": "Ethernet1"},
        )
        listed = migration_pipeline._shared_final_names(
            job, Counter({"Ethernet1": 2}), False, False,
        )
        assert listed == {"Ethernet1": ["eth1", "eth1.0"]}
        listed = migration_pipeline._shared_final_names(
            job, Counter({"Ethernet1": 1}), False, False,
        )
        assert listed == {}

    def test_a_vif_0_is_no_unit(self) -> None:
        """A VyOS ``vif 0`` made such a pair from a parse: VLAN 0 is
        no 802.1Q VLAN id, and the block is left out and said.  One
        interface is under the name, and nothing is listed."""
        job = _checked("vyos", "arista_eos", _VYOS_VIF_0)
        assert (job.status, job.fused_ports) == (COMPLETED, {})
        assert "eth1.0" not in job.port_renames
        assert "10.54.0.1" not in job.rendered
        assert job.rendered.count("\ninterface Ethernet1\n") == 1
        assert job.dropped_tier3_sections == [
            "interfaces ethernet eth1: vif 0 -- not one 802.1Q tag and "
            "at most one inner tag, so the sub-interface is not translated"
        ]

    def test_unit_0_of_a_port_that_is_not_there(self) -> None:
        """Unit 0 is set aside beside ITS interface.  Here a line
        refers to ``ge-0/0/0.0`` and the config has no ``ge-0/0/0``:
        the tree holds the reference as that port (unit 0 is the
        device's record), FortiOS numbers its ports from 1, the
        reference lands on the name ``ge-0/0/1`` is given, and that is
        two names on one -- the unit 0 of some other port is not
        ``ge-0/0/1`` written another way."""
        job = _checked("juniper_junos", "fortigate_cli", _JUNOS_STRAY_UNIT, force=True)
        assert job.port_renames == {"ge-0/0/1": "port1", "ge-0/0/0": "port1"}
        assert job.fused_ports == {"port1": ["ge-0/0/1", "ge-0/0/0"]}
        assert job.status == PARTIAL

    def test_what_is_counted_is_what_is_rendered(self) -> None:
        """A caller's transforms run before the count.  One that puts
        a second interface under the loopback's name makes the
        reference ``lo0.0`` a second interface, where without the
        transform it is a second way of writing ``lo0`` and no more."""
        def with_a_second_loopback(tree):
            tree.interfaces.append(CanonicalInterface(
                name="Loopback0", interface_type="ianaift:softwareLoopback",
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.54", prefix_length=32)],
            ))
            return tree

        job = _checked(
            "juniper_junos", "arista_eos", _JUNOS_UNIT_0, transforms=[with_a_second_loopback],
        )
        assert job.rendered.count("\ninterface Loopback0\n") == 2
        assert job.port_renames["lo0.0"] == job.port_renames["lo0"] == "Loopback0"
        # In the order the config names them: the track, under
        # ``ge-0/0/1``, before the loopback's own stanza.
        assert job.fused_ports == {"Loopback0": ["lo0.0", "lo0"]}
        assert job.status == PARTIAL
        assert _checked("juniper_junos", "arista_eos", _JUNOS_UNIT_0).fused_ports == {}

    def test_no_more_are_set_aside_than_missing(self) -> None:
        """Four names on one name, three interfaces under it in the
        tree that is rendered: one of the four is a second way of
        writing an interface, and exactly one unit 0 is set aside.
        The other is listed -- it is an interface the output has."""
        job = MigrationJob(
            source_codec="juniper_junos", target_codec="arista_eos",
            source_ports=["a", "b"], source_other_names=["a.0", "b.0"],
            port_renames={"a": "x", "a.0": "x", "b": "x", "b.0": "x"},
        )
        listed = migration_pipeline._shared_final_names(job, Counter({"x": 3}), True, True)
        assert listed == {"x": ["a", "b", "b.0"]}
        # Two interfaces under it: both units are a second spelling.
        listed = migration_pipeline._shared_final_names(job, Counter({"x": 2}), True, True)
        assert listed == {"x": ["a", "b"]}

    def test_a_vlan_interface_the_target_absorbs(self) -> None:
        """AOS-S writes a VLAN's address in the VLAN's own stanza and
        has no interface name for it.  The translator leaves the name
        as it is and drops nothing; nothing shares the name, and the
        address is in the output.  Left by design and not for want of
        a name: it is not among the names left as they were either."""
        job = _checked("cisco_iosxe_cli", "aruba_aoss", _IOS_SVI)
        assert "Vlan10" not in job.port_renames and "Vlan10" not in job.port_drops
        assert "   ip address 10.10.0.1/24\n" in job.rendered
        assert (job.status, job.fused_ports, job.unresolved_ports) == (COMPLETED, {}, [])
        assert job.untranslated_ports == []


# ---------------------------------------------------------------------------
# 3. A name the translator dropped
# ---------------------------------------------------------------------------


class TestADroppedPort:
    def test_one_nobody_decided(self) -> None:
        job = _checked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT)
        assert job.port_drops == ["mgmt0"]
        assert job.unresolved_ports == ["mgmt0"] and job.fused_ports == {}
        assert job.status == PARTIAL
        assert "192.0.2.9" not in job.rendered
        assert _unchecked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT).status == COMPLETED

    @pytest.mark.parametrize(
        "entry", [None, "GigabitEthernet0/0"], ids=["dropped", "given a name"],
    )
    def test_an_entry_decides_it(self, entry: str | None) -> None:
        """``None`` is the operator saying the port is to go; a name
        puts it in the output."""
        job = _checked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT, {"mgmt0": entry})
        assert (job.status, job.unresolved_ports, job.error) == (COMPLETED, [], None)
        assert ("192.0.2.9" in job.rendered) is (entry is not None)

    def test_an_entry_for_another_port_does_not(self) -> None:
        job = _checked(
            "cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT, {"Ethernet1/1": "GigabitEthernet9"},
        )
        assert (job.status, job.unresolved_ports) == (PARTIAL, ["mgmt0"])

    def test_a_key_in_another_letter_case(self) -> None:
        """NX-OS names have no letter case, and the translator takes
        ``MGMT0`` for the port the config calls ``mgmt0``.  So does
        the check: the port was decided."""
        job = _checked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT, {"MGMT0": None})
        assert job.port_drops == ["mgmt0"]
        assert (job.status, job.unresolved_ports) == (COMPLETED, [])

    def test_a_unit_is_listed_with_its_port(self) -> None:
        """AOS-S has no name for ``Ethernet1/1``.  The port goes, its
        unit goes with it, and each is an interface the output does
        not have."""
        job = _checked("cisco_nxos", "aruba_aoss", _NXOS_UNIT)
        assert job.unresolved_ports == ["Ethernet1/1", "Ethernet1/1.54", "Ethernet1/2"]
        assert job.unresolved_ports == job.port_drops
        assert job.status == PARTIAL

    @pytest.mark.parametrize("key", ["Ethernet1/1", "ethernet1/1"])
    def test_dropping_a_port_decides_its_units(self, key: str) -> None:
        """A unit goes where its port goes.  The entry that drops the
        port is the decision for the unit too: asking for a second
        one would contradict the rule that took it."""
        job = _checked(
            "cisco_nxos", "aruba_aoss", _NXOS_UNIT, {key: None, "Ethernet1/2": None},
        )
        assert "Ethernet1/1.54" in job.port_drops
        assert (job.status, job.unresolved_ports, job.error) == (COMPLETED, [], None)

    def test_naming_a_port_leaves_its_unit(self) -> None:
        """Only an entry that DROPS a port decides its units.  Junos
        ``fxp0`` given a name is in the output; its unit 5 is a unit
        of a management port, which no rule sends after its port,
        and IOS-XE has no name for it: dropped, and nobody said so."""
        text = _JUNOS_BOTH + "set interfaces fxp0 unit 5 family inet address 198.51.100.9/24\n"
        named = _checked(
            "juniper_junos", "cisco_iosxe_cli", text,
            {"fxp0": "GigabitEthernet0/0", "vlan.100": "Loopback2"},
        )
        assert named.port_drops == ["fxp0.5"]
        assert (named.status, named.unresolved_ports) == (PARTIAL, ["fxp0.5"])
        dropped = _checked(
            "juniper_junos", "cisco_iosxe_cli", text, {"fxp0": None, "vlan.100": "Loopback2"},
        )
        assert dropped.port_drops == ["fxp0", "fxp0.5"]
        assert (dropped.status, dropped.unresolved_ports) == (COMPLETED, [])

    def test_a_logical_name_is_listed_too(self) -> None:
        """A tunnel AOS-S has no form for is dropped, and what was
        configured on it is not in the output.  That it is no
        hardware port changes nothing of that: the job says so, and
        an entry decides it -- as for a port."""
        text = _IOS_SVI.replace(
            "end\n", "interface Tunnel7\n ip address 10.77.0.1 255.255.255.0\n!\nend\n",
        )
        source, target = get_codec("cisco_iosxe_cli"), get_codec("aruba_aoss")
        job = _checked("cisco_iosxe_cli", "aruba_aoss", text)
        assert job.port_drops == ["Tunnel7"] and "Tunnel7" not in job.source_ports
        assert (job.status, job.unresolved_ports) == (PARTIAL, ["Tunnel7"])
        assert "10.77.0.1" not in job.rendered
        # The read-back asks after every interface with an address.
        assert read_back(source, target, text, _unchecked("cisco_iosxe_cli", "aruba_aoss", text), {}) == [
            "'Tunnel7' has an address and is not in the output, and no entry "
            "of the port map decided it"
        ]
        entries: dict[str, str | None] = {"Tunnel7": None}
        job = _checked("cisco_iosxe_cli", "aruba_aoss", text, entries)
        assert (job.status, job.unresolved_ports, job.error) == (COMPLETED, [], None)
        assert read_back(source, target, text, job, entries) == []

    def test_a_hardware_switch_with_an_address(self) -> None:
        """A FortiGate ``internal`` hardware switch is no port of any
        other vendor: it is dropped, and the LAN address with it."""
        job = _checked("fortigate_cli", "cisco_iosxe_cli", _FORTIOS_HARD_SWITCH, force=True)
        assert job.source_ports == ["wan1"] and job.source_other_names == ["internal"]
        assert job.port_drops == ["internal"] and "192.168.1.99" not in job.rendered
        assert (job.status, job.unresolved_ports) == (PARTIAL, ["internal"])
        assert job.error == (
            "Port names are not settled: 1 other name(s) the target has no "
            "form for (such as a loopback, a tunnel or a hardware switch) "
            "were dropped from the output. An entry in port_rename_map "
            "settles each: a target name for a dropped name, or null to "
            "say it is to go."
        )
        named = _checked(
            "fortigate_cli", "cisco_iosxe_cli", _FORTIOS_HARD_SWITCH,
            {"internal": "Vlan1"}, force=True,
        )
        assert (named.status, named.unresolved_ports) == (COMPLETED, [])
        assert "192.168.1.99" in named.rendered

    def test_a_blank_target_decides_nothing(self) -> None:
        """``""`` is not a name and not a way to drop.  The HTTP API
        refuses it; a caller that reaches the pipeline another way
        has the entry set aside and said, the port is dropped as it
        was going to be, and nobody decided that."""
        for blank in ("", "   ", "\u200b", "\x00", "\ufeff\u2060"):
            job = _checked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT, {"mgmt0": blank})
            assert (job.status, job.unresolved_ports) == (PARTIAL, ["mgmt0"])
            assert "interface \n" not in job.rendered and "192.0.2.9" not in job.rendered
            assert job.rendered.count("\ninterface ") == 1, repr(blank)
            assert job.warnings.count(
                "port_rename: the entry for 'mgmt0' has no target name (it is "
                "empty or blank); entry skipped \u2014 to drop the port, map it to null"
            ) == 1
        assert names_a_target("") is False and names_a_target(" ") is False
        assert names_a_target("\u200b") is False and names_a_target("\x00") is False
        assert names_a_target(None) is True and names_a_target("x") is True


# ---------------------------------------------------------------------------
# 3b. A source whose names have letter case
# ---------------------------------------------------------------------------


class TestASourceWhoseNamesHaveLetterCase:
    """On RouterOS and FortiOS an operator chooses the names, and
    ``WAN`` and ``wan`` are two interfaces."""

    def test_two_cases_are_two_sources(self) -> None:
        """Sent to one name they are two on one -- not one source
        written two ways, which is what the pair would be from a
        platform whose names have no letter case."""
        job = _checked(
            "mikrotik_routeros", "arista_eos", _ROUTEROS_TWO_CASES,
            {"WAN": "Ethernet1", "wan": "Ethernet1"}, force=True,
        )
        assert job.fused_ports == {"Ethernet1": ["WAN", "wan"]}
        assert job.status == PARTIAL
        job = _checked(
            "mikrotik_routeros", "arista_eos", _ROUTEROS_TWO_CASES,
            {"WAN": "Ethernet1", "wan": "Ethernet2"}, force=True,
        )
        assert (job.status, job.fused_ports, job.error) == (COMPLETED, {}, None)

    def test_left_alone_one_where_case_is_none(self) -> None:
        """Neither name is one the RouterOS classifier reads, so both
        stay.  EOS reads the two as one interface; FortiOS, where
        case is part of a name, as two."""
        job = _checked("mikrotik_routeros", "arista_eos", _ROUTEROS_TWO_CASES, force=True)
        assert job.fused_ports == {"WAN": ["WAN", "wan"]}
        assert job.untranslated_ports == ["WAN", "wan"]
        job = _checked("mikrotik_routeros", "fortigate_cli", _ROUTEROS_TWO_CASES, force=True)
        assert job.fused_ports == {}
        assert job.untranslated_ports == ["WAN", "wan"]

    def test_another_case_is_another_name(self) -> None:
        """``MGMT`` is not the FortiOS port ``mgmt``.  The translator
        sets the entry aside and says so, and the check does not take
        it for a decision about ``mgmt`` either."""
        job = _checked(
            "fortigate_cli", "cisco_iosxe_cli", _FORTIOS_MGMT, {"MGMT": None}, force=True,
        )
        assert (
            "port_rename: source port 'MGMT' does not exist in the parsed "
            "config; entry ignored"
        ) in job.warnings
        assert job.port_drops == ["mgmt"]
        assert (job.status, job.unresolved_ports) == (PARTIAL, ["mgmt"])
        job = _checked(
            "fortigate_cli", "cisco_iosxe_cli", _FORTIOS_MGMT, {"mgmt": None}, force=True,
        )
        assert (job.status, job.unresolved_ports) == (COMPLETED, [])


# ---------------------------------------------------------------------------
# 3c. A name the translator could not read, left as the source has it
# ---------------------------------------------------------------------------


class TestANameLeftAsItWas:
    def test_one_the_translator_could_not_read(self) -> None:
        """An IOS name in an EOS config, in a job that said
        ``completed``."""
        source, target = get_codec("cisco_iosxe_cli"), get_codec("arista_eos")
        before = _unchecked("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD)
        assert before.status == COMPLETED
        assert "interface GigabitEthernet1\n" in before.rendered
        assert read_back(source, target, _IOS_UNREAD, before, {}) == [
            "'GigabitEthernet1' was left as the source config has it, and no "
            "entry of the port map decided it"
        ]
        job = _checked("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD)
        assert job.untranslated_ports == ["GigabitEthernet1"]
        assert (job.fused_ports, job.unresolved_ports, job.port_drops) == ({}, [], [])
        assert job.status == PARTIAL
        # One list a client reads; what the pipeline handed it on by
        # is no field of the job.
        assert not [key for key in job.model_dump() if key.startswith("_")]
        assert job.error == (
            "Port names are not settled: 1 name(s) could not be read as any "
            "kind of port: whatever the output has of them is under the name "
            "the source config has for them, which the target may not "
            "accept. An entry in "
            "port_rename_map settles each: for a name left as it was, the "
            "name it is to have on the target (its own, if that is right "
            "there) or null. Or declare both devices, to pair ports by "
            "position."
        )
        assert job.rendered == before.rendered

    @pytest.mark.parametrize(
        "entry", ["Ethernet7", "GigabitEthernet1", None],
        ids=["given a name", "kept as it is", "dropped"],
    )
    def test_an_entry_decides_it(self, entry: str | None) -> None:
        """Another name, ``None`` -- or the name ITSELF, which is how
        an operator says it is right on the target as it stands."""
        entries: dict[str, str | None] = {"GigabitEthernet1": entry}
        job = _checked("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD, entries)
        assert (job.status, job.untranslated_ports, job.error) == (COMPLETED, [], None)
        assert ("10.2.0.1" in job.rendered) is (entry is not None)
        if entry is not None:
            assert f"interface {entry}\n" in job.rendered
        assert read_back(
            get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), _IOS_UNREAD, job, entries,
        ) == []

    def test_a_key_in_another_letter_case(self) -> None:
        """IOS names have no letter case: the entry is for the port
        the config calls ``GigabitEthernet1``."""
        job = _checked(
            "cisco_iosxe_cli", "arista_eos", _IOS_UNREAD, {"gigabitethernet1": "Ethernet7"},
        )
        assert job.port_renames["GigabitEthernet1"] == "Ethernet7"
        assert (job.status, job.untranslated_ports) == (COMPLETED, [])

    def test_they_are_listed_in_the_order_met(self) -> None:
        """As the translator met them, which is the order the config
        has them in -- the order of the rows a client shows them
        beside -- and not sorted."""
        text = "\n".join([
            "!", "version 17.9", "hostname r1", "!",
            "interface GigabitEthernet3", " ip address 10.3.0.1 255.255.255.0", "!",
            "interface GigabitEthernet1", " ip address 10.1.0.1 255.255.255.0", "!",
            "interface GigabitEthernet2", " ip address 10.2.0.1 255.255.255.0", "!",
            "end", "",
        ])
        job = _checked("cisco_iosxe_cli", "arista_eos", text)
        assert job.untranslated_ports == [
            "GigabitEthernet3", "GigabitEthernet1", "GigabitEthernet2",
        ]
        assert job.untranslated_ports != sorted(job.untranslated_ports)

    _ROUTE_OUT_OF_AN_UNREAD_NAME = _IOS_UNREAD.replace(
        "interface GigabitEthernet1\n ip address 10.2.0.1 255.255.255.0\n!\n", "",
    ).replace(
        "ip route 10.50.0.0 255.255.0.0 Null0\n",
        "ip route 10.50.0.0 255.255.0.0 Null0\nip route 10.60.0.0 255.255.0.0 GigabitEthernet1\n",
    )

    def test_a_reference_is_listed(self) -> None:
        """A route out of ``GigabitEthernet1``, which the config has no
        stanza for.  The translator cannot read the name and leaves it,
        and EOS is given a route out of an interface it does not have.
        Up to 0.8.2 the job said ``completed``: a name the config only
        refers to held no job, because what such a place held was not
        always an interface (``Null0``, the keyword ``dhcp``, a track
        object's number, a VTEP's address), and each of those is read
        as what it is now."""
        text = self._ROUTE_OUT_OF_AN_UNREAD_NAME
        job = _checked("cisco_iosxe_cli", "arista_eos", text)
        assert (
            "cisco_iosxe_cli: could not classify port name 'GigabitEthernet1'; left verbatim"
        ) in job.warnings
        assert "ip route 10.60.0.0/16 GigabitEthernet1" in job.rendered
        assert (job.status, job.untranslated_ports) == (PARTIAL, ["GigabitEthernet1"])
        assert job.error.startswith(NOT_SETTLED)
        assert "1 name(s) could not be read as any kind of port" in job.error

    @pytest.mark.parametrize(
        ("entry", "line"),
        [
            # The name is right on the target as it stands.
            ("GigabitEthernet1", "ip route 10.60.0.0/16 GigabitEthernet1"),
            # Another name.
            ("Ethernet7", "ip route 10.60.0.0/16 Ethernet7"),
            # It is to go, and the route with it.
            (None, None),
        ],
    )
    def test_an_entry_settles_a_reference(self, entry: str | None, line: str | None) -> None:
        text = self._ROUTE_OUT_OF_AN_UNREAD_NAME
        job = _checked("cisco_iosxe_cli", "arista_eos", text, {"GigabitEthernet1": entry})
        assert (job.status, job.untranslated_ports) == (COMPLETED, [])
        routes = [row.strip() for row in job.rendered.splitlines() if "10.60.0.0" in row]
        assert routes == ([line] if line else [])

    def test_a_reference_between_two_codecs_of_one_platform(self) -> None:
        """IOS-XE as CLI text and over NETCONF: the name is the
        platform's own, and is not listed."""
        text = self._ROUTE_OUT_OF_AN_UNREAD_NAME
        job = _checked("cisco_iosxe_cli", "cisco_iosxe", text)
        assert job.untranslated_ports == []
        assert NOT_SETTLED not in (job.error or "")

    @pytest.mark.parametrize("target", list_public_codecs())
    def test_the_route_that_discards_is_no_name(self, target: str) -> None:
        """``Null0`` in a route is the tree's word for the route that
        discards, which each target writes in its own form: the
        translator is not asked to read it, and says nothing of it.  Up
        to 0.8.2 every job with such a route warned that ``Null0`` was
        left as it was."""
        text = _IOS_UNREAD.replace(
            "interface GigabitEthernet1\n ip address 10.2.0.1 255.255.255.0\n!\n", "",
        )
        job = _checked("cisco_iosxe_cli", target, text)
        assert not [w for w in job.warnings if "null0" in w.lower()], target
        assert "Null0" not in job.port_renames, target
        back = get_codec(target).parse(job.rendered or "")
        # One target writes no static route at all, and the job says so
        # (test_a_route_that_discards).
        written = [] if target == "cisco_iosxe" else ["10.50.0.0/16"]
        assert [r.destination for r in back.static_routes if r.discards] == written, target

    def test_the_check_fails_with_the_sweep_of_0_8_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put back as it was up to 0.8.2, the sweep hands the translator
        the route that discards, and the warning is back."""
        from netcanon.migration.canonical import port_names

        real = port_names._swept_names

        def swept_as_in_0_8_1(intent):
            yield from real(intent)
            yield from (r.interface for r in intent.static_routes if r.discards)

        monkeypatch.setattr(port_names, "_swept_names", swept_as_in_0_8_1)
        text = _IOS_UNREAD.replace(
            "interface GigabitEthernet1\n ip address 10.2.0.1 255.255.255.0\n!\n", "",
        )
        job = _checked("cisco_iosxe_cli", "arista_eos", text)
        assert [w for w in job.warnings if "null0" in w.lower()]

    @pytest.mark.usefixtures("aoss_leaves_vlan_names")
    def test_a_logical_name_counts_too(self) -> None:
        """An AOS-S VLAN's address is carried on an interface its
        parser names ``Vlan20``, which its classifier did not read up
        to 0.8.2.  On Junos that was an interface named ``Vlan20``."""
        job = _checked("aruba_aoss", "juniper_junos", _AOSS_VLAN_ADDRESS)
        assert "Vlan20" not in job.source_ports and "Vlan20" in job.source_other_names
        assert (
            "set interfaces Vlan20 unit 0 family inet address 10.0.20.1/24"
        ) in job.rendered
        assert job.untranslated_ports == ["Vlan20"]
        assert job.status == PARTIAL
        # No hardware port among them: a pair of devices decides nothing.
        assert "devices" not in job.error.partition(NOT_SETTLED)[2]

    def test_one_codec_lists_nothing(self) -> None:
        """No name is classified there: each stands, valid by
        construction, and nothing but an entry changes one."""
        job = _checked("cisco_iosxe_cli", "cisco_iosxe_cli", _IOS_UNREAD)
        assert "interface GigabitEthernet1\n" in job.rendered
        assert not [line for line in job.warnings if "classify" in line]
        assert (job.status, job.error) == (COMPLETED, None)
        assert (job.fused_ports, job.unresolved_ports, job.untranslated_ports) == ({}, [], [])


# ---------------------------------------------------------------------------
# 3d. A name left as it was that is the target's own
# ---------------------------------------------------------------------------

#: An old IOS router.  ``Ethernet1`` is a 10 Mb/s port, which the
#: IOS-XE classifier does not read -- and EOS calls a port that.
#: (``Ethernet0`` is no longer one: EOS counts its ports from 1.)
_IOS_ETHERNET_1 = "\n".join([
    "!", "version 15.2", "hostname r1", "!",
    "interface Ethernet1", " ip address 10.2.0.1 255.255.255.0", "!",
    "end", "",
])

#: RouterOS, where an operator names a VLAN's interface.  This one is
#: called ``vlan100`` and carries VLAN 20.
_ROUTEROS_VLAN_NAME = "\n".join([
    "# by RouterOS 7.13",
    "/interface bridge", "add name=bridge1",
    "/interface vlan",
    "add interface=bridge1 name=vlan100 vlan-id=20",
    "/ip address",
    "add address=10.0.20.1/24 interface=vlan100",
    "",
])

#: The AOS-S switch above, with a stanza for port ``1/1``.
_AOSS_VLAN_AND_PORT = _AOSS_VLAN_ADDRESS.replace(
    "vlan 1\n", 'interface 1/1\n   name "desk"\n   exit\nvlan 1\n',
)

_LEFT_VLAN20 = "aruba_aoss: could not classify port name 'Vlan20'; left verbatim"


@pytest.fixture
def aoss_leaves_vlan_names(monkeypatch):
    """The AOS-S classifier as it was up to 0.8.2, when it did not
    read ``Vlan<id>``, the name its parser gives a VLAN's interface.
    It reads it now, and no committed source leaves a name of its
    parser's own making that another platform writes itself; the
    rule is for such a name all the same, and this source makes one."""
    read = ArubaAOSSCodec.classify_port_name

    def unread(self, name: str) -> PortIdentity:
        if re.fullmatch(r"(?i)vlan[0-9]+", name.strip()):
            return PortIdentity(kind="unknown", original=name)
        return read(self, name)

    monkeypatch.setattr(ArubaAOSSCodec, "classify_port_name", unread)


@pytest.mark.usefixtures("aoss_leaves_vlan_names")
class TestANameTheTargetWritesItself:
    """Not every name the translator left is a foreign name on the
    target.  An AOS-S VLAN's address is carried on an interface the
    AOS-S parser names ``Vlan20``; up to 0.8.2 its classifier did not
    read that name (the fixture puts that classifier back), the
    translator left it -- and on EOS, IOS-XE and NX-OS that is
    exactly what the interface is called."""

    @pytest.mark.parametrize(
        ("target_name", "line"),
        [
            ("arista_eos", "interface Vlan20\n"),
            ("cisco_iosxe_cli", "interface Vlan20\n"),
            ("cisco_nxos", "interface Vlan20\n"),
            ("cisco_iosxe", "<name>Vlan20</name>"),
        ],
    )
    def test_a_vlan_interface_called_that(
        self, target_name: str, line: str,
    ) -> None:
        source, target = get_codec("aruba_aoss"), get_codec(target_name)
        before = _unchecked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS)
        job = _checked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS)
        # The translator says what it did, as it always has ...
        assert _LEFT_VLAN20 in job.warnings
        assert line in job.rendered and "10.0.20.1" in job.rendered
        # ... and nothing is under a foreign name: the job is what
        # it was before the status looked at the names.
        assert job.untranslated_ports == []
        assert (job.status, job.error) == (before.status, before.error)
        assert NOT_SETTLED not in (job.error or "")
        if target_name != "cisco_iosxe":
            # (Over NETCONF the job is ``partial`` for its validation.)
            assert job.status == COMPLETED
            assert read_back(source, target, _AOSS_VLAN_ADDRESS, job, {}) == []

    @pytest.mark.parametrize(
        "target_name",
        [
            "aruba_aoscx", "cisco_iosxr", "dell_os10", "fortigate_cli",
            "juniper_junos", "mikrotik_routeros", "opnsense", "vyos",
        ],
    )
    def test_and_where_it_is_called_otherwise(self, target_name: str) -> None:
        """``interface vlan 20`` on AOS-CX, ``irb.20`` on Junos,
        ``vlan20`` on OS10: on every other target the same name is
        the source's, and the job is held for it."""
        job = _checked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS, force=True)
        assert _LEFT_VLAN20 in job.warnings and "Vlan20" in job.rendered
        assert job.untranslated_ports == ["Vlan20"]
        assert job.status == PARTIAL and NOT_SETTLED in job.error

    def test_a_spelling_read_and_not_written(self) -> None:
        """OS10 reads ``Vlan20`` as a VLAN's interface and prints
        ``vlan20``.  A classifier is lenient about what it reads;
        only the spelling a target writes itself is known to be its
        own, and nothing here shows OS10 takes the other."""
        os10 = get_codec("dell_os10")
        read = os10.classify_port_name("Vlan20")
        assert (read.kind, os10.format_port_identity(read)) == ("svi", "vlan20")
        job = _checked("aruba_aoss", "dell_os10", _AOSS_VLAN_ADDRESS)
        assert "interface Vlan20\n" in job.rendered
        assert job.untranslated_ports == ["Vlan20"]

    def test_two_codecs_of_one_platform(self) -> None:
        """IOS-XE as CLI text and over NETCONF: a name the CLI
        classifier does not read is still a name of IOS-XE."""
        job = _checked("cisco_iosxe_cli", "cisco_iosxe", _IOS_UNREAD)
        assert (
            "cisco_iosxe_cli: could not classify port name 'GigabitEthernet1'; "
            "left verbatim"
        ) in job.warnings
        assert "<name>GigabitEthernet1</name>" in job.rendered
        assert job.untranslated_ports == []
        assert NOT_SETTLED not in (job.error or "")
        before = _unchecked("cisco_iosxe_cli", "cisco_iosxe", _IOS_UNREAD)
        assert (job.status, job.error) == (before.status, before.error)
        # On another platform the same name is listed.
        other = _checked("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD)
        assert other.untranslated_ports == ["GigabitEthernet1"]

    def test_which_codecs_are_one_platform(self) -> None:
        """A codec states its platform as the id of a file under
        ``netcanon/migration/vendors/``.  Exactly one pair of the
        public codecs shares one; a codec given another's id by
        mistake would have every name it leaves pass unlisted."""
        from netcanon.migration.vendors import load_vendors

        names = list_public_codecs()
        vendors = load_vendors()
        assert all(get_codec(name).capabilities.vendor_id in vendors for name in names)
        pairs = {
            frozenset((a, b)) for a in names for b in names
            if a != b and migration_pipeline._one_platform(get_codec(a), get_codec(b))
        }
        assert pairs == {frozenset(("cisco_iosxe", "cisco_iosxe_cli"))}
        # Asked either way round; and one codec is one platform.
        assert all(
            migration_pipeline._one_platform(get_codec(name), get_codec(name))
            for name in names
        )
        # Two codecs that state no platform are not thereby one.
        nameless = SimpleNamespace(capabilities=SimpleNamespace(vendor_id=""))
        assert not migration_pipeline._one_platform(nameless, nameless)
        assert not migration_pipeline._one_platform(SimpleNamespace(), SimpleNamespace())

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("interface_type", "ianaift:softwareLoopback"),
            ("interface_type", "ianaift:ethernetCsmacd"),
            ("interface_type", ""),
            ("kind", "mgmt"),
        ],
        ids=["a loopback", "a hardware port", "nothing said", "marked from context"],
    )
    def test_only_as_what_the_source_says_it_is(self, field: str, value: str) -> None:
        """EOS reads ``Vlan20`` as a VLAN's interface.  Where the
        tree that is rendered says the interface under that name is
        something else, the target's reading of the name says
        nothing about it, and the name is listed."""
        def as_something_else(tree):
            for iface in tree.interfaces:
                if iface.name == "Vlan20":
                    setattr(iface, field, value)
            return tree

        job = _checked(
            "aruba_aoss", "arista_eos", _AOSS_VLAN_ADDRESS, transforms=[as_something_else],
        )
        assert "interface Vlan20\n" in job.rendered
        assert job.untranslated_ports == ["Vlan20"] and job.status == PARTIAL

    def test_never_a_hardware_port(self) -> None:
        """``Ethernet1`` of an IOS router, which EOS reads as a port
        and writes back as it is.  Which port of another device a
        port is, is what a declared device answers; no reading of a
        name does."""
        eos = get_codec("arista_eos")
        read = eos.classify_port_name("Ethernet1")
        assert (read.kind, eos.format_port_identity(read)) == ("physical", "Ethernet1")
        job = _checked("cisco_iosxe_cli", "arista_eos", _IOS_ETHERNET_1)
        assert "interface Ethernet1\n" in job.rendered
        assert job.source_ports == ["Ethernet1"]
        assert job.untranslated_ports == ["Ethernet1"] and job.status == PARTIAL

    def test_never_from_free_text_names(self) -> None:
        """A RouterOS VLAN interface called ``vlan100`` that carries
        VLAN 20.  On OS10 ``interface vlan100`` IS the interface of
        VLAN 100, and the address of VLAN 20 is written under it."""
        os10 = get_codec("dell_os10")
        read = os10.classify_port_name("vlan100")
        assert (read.kind, os10.format_port_identity(read)) == ("svi", "vlan100")
        job = _checked("mikrotik_routeros", "dell_os10", _ROUTEROS_VLAN_NAME, force=True)
        assert "interface vlan100\n" in job.rendered and "10.0.20.1" in job.rendered
        assert "vlan100" in job.untranslated_ports

    @pytest.mark.parametrize("reverse", [False, True], ids=["port first", "port last"])
    def test_two_interfaces_under_the_name(self, reverse: bool) -> None:
        """An entry sends a port onto ``Vlan20``, the name the VLAN's
        interface kept.  The port has the name, whichever the tree
        holds first; the VLAN's interface is left out and listed, and a
        comment line says what it held."""
        def order(tree):
            tree.interfaces.sort(key=lambda iface: iface.interface_type, reverse=reverse)
            return tree

        job = _checked(
            "aruba_aoss", "arista_eos", _AOSS_VLAN_AND_PORT, {"1/1": "Vlan20"},
            transforms=[order],
        )
        assert job.fused_ports == {} and job.untranslated_ports == []
        assert job.unresolved_ports == ["Vlan20"] and job.status == PARTIAL
        assert job.rendered.count("interface Vlan20\n") == 1
        (said,) = [line for line in job.rendered.splitlines() if "10.0.20.1" in line]
        assert said.startswith("! VLAN interface Vlan20 -- review: left out: 1/1 of the source ")

    @pytest.mark.parametrize(
        ("name", "kinds", "source_name", "target_name", "written", "own"),
        [
            ("Vlan10", {"svi"}, "aruba_aoss", "arista_eos", "Vlan10", True),
            ("Loopback0", {"loopback"}, "aruba_aoss", "arista_eos", "Loopback0", True),
            ("Port-Channel1", {"lag"}, "aruba_aoss", "arista_eos", "Port-Channel1", True),
            ("Tunnel1", {"tunnel"}, "aruba_aoss", "arista_eos", "Tunnel1", True),
            ("vlan10", {"svi"}, "aruba_aoss", "dell_os10", "vlan10", True),
            ("loopback0", {"loopback"}, "aruba_aoss", "cisco_nxos", "loopback0", True),
            # Read as another kind than the source config gave.
            ("Loopback0", {"svi"}, "aruba_aoss", "arista_eos", "Loopback0", False),
            # Read, and written another way.
            ("vlan10", {"svi"}, "aruba_aoss", "arista_eos", "Vlan10", False),
            ("Port-channel1", {"lag"}, "aruba_aoss", "arista_eos", "Port-Channel1", False),
            ("Vlan10", {"svi"}, "aruba_aoss", "dell_os10", "vlan10", False),
            # A hardware port, however the target reads it.
            ("Ethernet1", {"physical"}, "cisco_iosxe_cli", "arista_eos", "Ethernet1", False),
            ("mgmt0", {"mgmt"}, "aruba_aoss", "cisco_nxos", "mgmt0", False),
            # Two things under the name, or nothing.
            ("Vlan10", {"svi", "loopback"}, "aruba_aoss", "arista_eos", "Vlan10", False),
            ("Vlan10", {"svi", ""}, "aruba_aoss", "arista_eos", "Vlan10", False),
            ("Vlan10", set(), "aruba_aoss", "arista_eos", "Vlan10", False),
            # A unit of another name: OPNsense reads any ``<name>.<n>``.
            ("agg1.100", {"svi"}, "vyos", "opnsense", "agg1.100", False),
            # A target whose names are free text.
            ("lo", {"loopback"}, "vyos", "mikrotik_routeros", "lo", False),
            ("loopback0", {"loopback"}, "cisco_nxos", "fortigate_cli", "loopback0", False),
            # A source whose names are.
            ("loopback0", {"loopback"}, "mikrotik_routeros", "cisco_nxos", "loopback0", False),
        ],
    )
    def test_the_rule_line_by_line(
        self, name: str, kinds: set[str], source_name: str, target_name: str,
        written: str, own: bool,
    ) -> None:
        """*written* is what the target writes its reading of the
        name back as.  Every row is a name its target reads; all but
        the three "written another way" are written back as they
        are, so what refuses a row is the one thing it is there
        for."""
        source, target = get_codec(source_name), get_codec(target_name)
        assert target.format_port_identity(target.classify_port_name(name)) == written
        assert migration_pipeline._the_targets_own(name, kinds, source, target) is own

    def test_a_classifier_that_raises(self, monkeypatch) -> None:
        """A per-vendor classifier, on a string from a pasted config.
        One that fails on it has not read it; the name is listed and
        the job is not failed for it."""
        target = get_codec("arista_eos")

        def fail(_name):
            raise ValueError("no")

        assert migration_pipeline._the_targets_own(
            "Vlan20", {"svi"}, get_codec("aruba_aoss"), target,
        )
        monkeypatch.setattr(target, "classify_port_name", fail)
        assert not migration_pipeline._the_targets_own(
            "Vlan20", {"svi"}, get_codec("aruba_aoss"), target,
        )


class TestAnAossVlanInterface:
    """The AOS-S classifier reads ``Vlan<id>``, the name its parser
    gives a VLAN's interface, as that VLAN's interface.  Up to 0.8.2
    it did not, and onto every target but the four that call the
    interface that, the name was written as it stands --
    ``set interfaces Vlan20`` on Junos, ``interface Vlan20`` on
    OS10 -- and the job held for it."""

    @pytest.mark.parametrize(
        ("target_name", "line"),
        [
            ("arista_eos", "interface Vlan20\n"),
            ("aruba_aoscx", "interface vlan 20\n"),
            ("dell_os10", "interface vlan20\n"),
            ("juniper_junos", "set interfaces irb unit 20 family inet address 10.0.20.1/24\n"),
        ],
    )
    def test_written_as_the_target_names_it(self, target_name: str, line: str) -> None:
        source, target = get_codec("aruba_aoss"), get_codec(target_name)
        job = _checked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS)
        assert line in job.rendered and "10.0.20.1" in job.rendered
        assert _LEFT_VLAN20 not in job.warnings
        assert job.untranslated_ports == [] and job.unresolved_ports == []
        assert job.status == COMPLETED
        assert read_back(source, target, _AOSS_VLAN_ADDRESS, job, {}) == []

    @pytest.mark.parametrize("target_name", ["cisco_iosxr", "vyos"])
    def test_listed_where_the_target_has_no_name_for_it(self, target_name: str) -> None:
        """IOS XR and VyOS write no VLAN's interface: the name is
        dropped, not written as the source has it, and the job is
        held for it.  IOS XR gives the address in a comment line."""
        job = _checked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS, force=True)
        assert "Vlan20" not in job.rendered
        assert [
            line[:27] for line in job.rendered.splitlines() if "10.0.20.1" in line
        ] == (["! review: vlan 20: 10.0.20."] if target_name == "cisco_iosxr" else [])
        assert job.unresolved_ports == ["Vlan20"] and job.untranslated_ports == []
        assert job.status == PARTIAL and NOT_SETTLED in job.error

    @pytest.mark.parametrize(
        ("name", "read"),
        [
            ("Vlan20", ("svi", 20)), ("vlan4094", ("svi", 4094)),
            ("Vlan0", ("unknown", None)), ("Vlan4095", ("unknown", None)),
            ("Vlan20.1", ("unknown", None)), ("Vlan 20", ("unknown", None)),
        ],
    )
    def test_what_the_classifier_reads(self, name: str, read: tuple) -> None:
        """A VLAN id is 1 to 4094; no other name is read as one."""
        identity = get_codec("aruba_aoss").classify_port_name(name)
        assert (identity.kind, identity.index) == read


# ---------------------------------------------------------------------------
# 4. The status, the sentence and the fields
# ---------------------------------------------------------------------------

#: What the sentence says of each kind, and what it says settles it.
_SAID = {
    "fused": (
        "1 name(s) in the output received more than one source name, so the "
        "config of two interfaces is written as one. "
    ),
    "ports": "2 port(s) the target has no name for were dropped from the output. ",
    "others": (
        "1 other name(s) the target has no form for (such as a loopback, a "
        "tunnel or a hardware switch) were dropped from the output. "
    ),
    "left": (
        "1 name(s) could not be read as any kind of port: whatever the "
        "output has of them is under the name the source config has for "
        "them, which the target may not accept. "
    ),
}
_SETTLED_BY = {
    "fused": "a name of its own, or null, for all but one of the names that share one",
    "dropped": "a target name for a dropped name, or null to say it is to go",
    "left": (
        "for a name left as it was, the name it is to have on the target "
        "(its own, if that is right there) or null"
    ),
}
_OR_DEVICES = " Or declare both devices, to pair ports by position."
_DEVICES_FOR_SOME = (
    " Declaring both devices pairs the hardware ports among these by "
    "position; the other names need an entry either way."
)


class TestWhatTheJobSays:
    def test_both_in_one_job(self) -> None:
        job = _checked("juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH)
        assert job.fused_ports == {"Vlan100": ["irb.100", "vlan.100"]}
        assert job.unresolved_ports == ["fxp0"]
        assert job.untranslated_ports == []
        assert job.status == PARTIAL
        assert job.error == (
            "Port names are not settled: 1 name(s) in the output received "
            "more than one source name, so the config of two interfaces is "
            "written as one. 1 port(s) the target has no name for were "
            "dropped from the output. An entry in port_rename_map settles "
            "each: a name of its own, or null, for all but one of the names "
            "that share one; a target name for a dropped name, or null to "
            "say it is to go. Declaring both devices pairs the hardware "
            "ports among these by position; the other names need an entry "
            "either way."
        )

    def test_an_entry_for_each_settles_it(self) -> None:
        job = _checked(
            "juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH,
            {"vlan.100": "Loopback2", "fxp0": None},
        )
        assert (job.status, job.error) == (COMPLETED, None)
        assert (job.fused_ports, job.unresolved_ports) == ({}, [])
        assert read_back(
            get_codec("juniper_junos"), get_codec("cisco_iosxe_cli"), _JUNOS_BOTH, job,
            {"vlan.100": "Loopback2", "fxp0": None},
        ) == []

    @pytest.mark.parametrize(
        ("fused", "dropped", "left", "hardware", "said", "settled_by", "devices"),
        [
            ({"a": ["x", "y"]}, [], [], ["x"], ["fused"], ["fused"], _OR_DEVICES),
            ({"a": ["x", "y"]}, [], [], [], ["fused"], ["fused"], ""),
            ({}, ["p", "q"], [], ["p", "q"], ["ports"], ["dropped"], _OR_DEVICES),
            ({}, ["t"], [], [], ["others"], ["dropped"], ""),
            ({}, [], ["g"], ["g"], ["left"], ["left"], _OR_DEVICES),
            ({}, [], ["v"], [], ["left"], ["left"], ""),
            (
                {"a": ["x", "y"]}, ["p", "q", "t"], ["g"], ["p", "q"],
                ["fused", "ports", "others", "left"], ["fused", "dropped", "left"],
                _DEVICES_FOR_SOME,
            ),
        ],
        ids=[
            "shared, with a port", "shared, logical names only", "ports dropped",
            "a logical name dropped", "a port left as it was",
            "a logical name left as it was", "all of them",
        ],
    )
    def test_the_sentence_names_each_kind(
        self, fused: dict, dropped: list[str], left: list[str], hardware: list[str],
        said: list[str], settled_by: list[str], devices: str,
    ) -> None:
        """Declaring both devices is offered only where a hardware
        port is among what is listed: the pairing is of hardware
        ports, and a job with both devices declared does not hold
        for two loopbacks on one or for a tunnel dropped.  Sent there
        for those, an operator would get ``completed`` for the same
        output."""
        assert migration_pipeline._names_message(fused, dropped, left, hardware) == (
            NOT_SETTLED + "".join(_SAID[kind] for kind in said)
            + "An entry in port_rename_map settles each: "
            + "; ".join(_SETTLED_BY[kind] for kind in settled_by) + "." + devices
        )

    @pytest.mark.parametrize(
        ("dropped", "left"), [(["p", "t"], []), (["p"], ["v"])],
        ids=["beside a tunnel dropped", "beside a VLAN interface left"],
    )
    def test_devices_decide_the_port_and_no_more(
        self, dropped: list[str], left: list[str],
    ) -> None:
        """A port that was dropped, and one other name that is no
        port.  The devices decide the port; the sentence says the
        other name needs an entry either way -- and does not, where
        that name is a port as well."""
        said = migration_pipeline._names_message({}, dropped, left, ["p"])
        assert said.endswith(_DEVICES_FOR_SOME)
        said = migration_pipeline._names_message({}, dropped, left, ["p", "t", "v"])
        assert said.endswith(_OR_DEVICES) and _DEVICES_FOR_SOME not in said

    @pytest.mark.parametrize("hardware", [["x", "p", "g"], []], ids=["ports", "no ports"])
    def test_no_device_is_offered_where_none_can_be_declared(
        self, hardware: list[str],
    ) -> None:
        """An offer needs something to choose: for a vendor nobody
        has described a device of, the sentence ends with the
        entries."""
        said = migration_pipeline._names_message(
            {"a": ["x", "y"]}, ["p", "t"], ["g"], hardware, devices_known=False,
        )
        assert said.endswith(
            "An entry in port_rename_map settles each: "
            + "; ".join(_SETTLED_BY[kind] for kind in ("fused", "dropped", "left")) + "."
        )
        assert "devices" not in said

    def test_the_job_offers_none_where_none_can_be_declared(self) -> None:
        offered = _checked("juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH)
        job = migration_pipeline.run_plan_with_checked_names(
            get_codec("juniper_junos"), get_codec("cisco_iosxe_cli"), _JUNOS_BOTH,
            port_rename_map={}, devices_known=False,
        )
        assert (job.status, job.fused_ports, job.unresolved_ports) == (
            offered.status, offered.fused_ports, offered.unresolved_ports,
        )
        assert offered.error.endswith(_DEVICES_FOR_SOME)
        assert job.error == offered.error[: -len(_DEVICES_FOR_SOME)]

    def test_nothing_unsettled_says_nothing(self) -> None:
        assert migration_pipeline._names_message({}, [], [], ["x"]) == ""

    def test_devices_are_not_offered_for_these(self) -> None:
        """Two VLAN interfaces on one.  With both devices declared
        the same output is ``completed``: the pairing is of hardware
        ports and asks nothing of these.  So the sentence here does
        not offer it."""
        job = _checked("juniper_junos", "arista_eos", _JUNOS_TWO_VLAN_INTERFACES)
        assert job.fused_ports == {"Vlan100": ["irb.100", "vlan.100"]}
        assert not set(job.source_ports).intersection(job.fused_ports["Vlan100"])
        assert job.error == (
            NOT_SETTLED + _SAID["fused"] + "An entry in port_rename_map "
            "settles each: " + _SETTLED_BY["fused"] + "."
        )

    def test_already_partial_keeps_its_first(self) -> None:
        """VyOS cannot carry the VXLAN of this config, so the job is
        ``partial`` for the validation report.  The sentence about
        the names is added after that one, not put in its place."""
        before = _unchecked("juniper_junos", "vyos", _JUNOS_TWO_FPCS)
        assert before.status == PARTIAL and before.error
        job = _checked("juniper_junos", "vyos", _JUNOS_TWO_FPCS)
        assert job.status == PARTIAL
        assert job.fused_ports == {"eth1": ["ge-0/0/1", "ge-1/0/1"]}
        first, _, second = job.error.partition(" " + NOT_SETTLED)
        assert first == before.error
        assert second.startswith("1 name(s) in the output received more than one")

    def test_a_failed_job_is_untouched(self) -> None:
        before = _unchecked("juniper_junos", "cisco_iosxe_cli", "")
        job = _checked("juniper_junos", "cisco_iosxe_cli", "")
        assert job.status == FAILED and job.rendered is None
        assert job.error == before.error
        assert (job.fused_ports, job.unresolved_ports, job.untranslated_ports) == ({}, [], [])
        assert _rest(job, checked=True) == _rest(before)

    def test_a_job_that_did_not_render(self, monkeypatch) -> None:
        """The translator ran, and dropped a port, before the render
        failed.  There is no output for two names to share or a port
        to be missing from: the failure is the whole of what the job
        says."""
        target = get_codec("cisco_iosxe_cli")

        def refuse(_tree):
            raise RenderError("no")

        monkeypatch.setattr(target, "render", refuse)
        job = run_plan_with_checked_names(
            get_codec("cisco_nxos"), target, _NXOS_MGMT, port_rename_map={},
        )
        assert job.status == FAILED and job.rendered is None
        assert job.error == "render failed: no"
        assert job.port_drops == ["mgmt0"]
        assert (job.fused_ports, job.unresolved_ports) == ({}, [])
        # Nor a name left as it was: there is no output for it to be in.
        target = get_codec("arista_eos")
        monkeypatch.setattr(target, "render", refuse)
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), target, _IOS_UNREAD, port_rename_map={},
        )
        assert job.status == FAILED and job.rendered is None
        assert job.untranslated_ports == []

    @pytest.mark.parametrize(
        ("source_name", "target_name", "text"),
        [
            ("juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH),
            ("aruba_aoss", "arista_eos", _AOSS_TWO_PORTS),
            ("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD),
        ],
        ids=["junos", "aoss", "ios"],
    )
    def test_no_port_map_translates_nothing(
        self, source_name: str, target_name: str, text: str,
    ) -> None:
        """``None`` is the translator not run at all: no name changes,
        so no two can have ended on one and none was dropped."""
        source, target = get_codec(source_name), get_codec(target_name)
        before = run_plan_with_overrides(source, target, text, port_rename_map=None)
        job = run_plan_with_checked_names(source, target, text, port_rename_map=None)
        assert (job.port_renames, job.port_drops) == ({}, [])
        assert (job.fused_ports, job.unresolved_ports, job.untranslated_ports) == ({}, [], [])
        assert (job.status, job.error) == (before.status, before.error)
        assert _rest(job, checked=True) == _rest(before)
        # With the translator run, the same config is not settled.
        assert _checked(source_name, target_name, text).status == PARTIAL

    def test_nothing_else_of_the_job_moves(self) -> None:
        """Nothing is renamed or dropped by the check: the output is
        the one ``run_plan_with_overrides`` rendered."""
        before = _unchecked("juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH)
        job = _checked("juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH)
        assert job.rendered == before.rendered
        assert _rest(job, checked=True) == _rest(before)

    def test_a_callers_transform_still_runs(self) -> None:
        def rename_host(tree):
            tree.hostname = "renamed"
            return tree

        job = _checked(
            "juniper_junos", "cisco_iosxe_cli", _JUNOS_BOTH, transforms=[rename_host],
        )
        assert "hostname renamed" in job.rendered
        assert job.fused_ports == {"Vlan100": ["irb.100", "vlan.100"]}

    def test_it_takes_what_the_frozen_one_takes(self) -> None:
        """Every handler's arguments fit both: the helper that
        dispatches them passes the same keywords to either.  One is
        this function's own, which only its sentence reads and which
        the helper passes itself: whether a device can be declared
        of either side's vendor."""
        ours = dict(inspect.signature(run_plan_with_checked_names).parameters)
        theirs = inspect.signature(run_plan_with_overrides).parameters
        own = ours.pop("devices_known")
        assert (own.kind, own.default) == (inspect.Parameter.KEYWORD_ONLY, True)
        assert [(p.name, p.kind, p.default) for p in ours.values()] == [
            (p.name, p.kind, p.default) for p in theirs.values()
        ]


# ---------------------------------------------------------------------------
# 5. The oracle is handed the defect it is for
# ---------------------------------------------------------------------------


class TestTheReadBackItself:
    """A check nobody has seen fail is not known to check anything.
    Each job here is one the pipeline called ``completed`` before the
    status looked at the names."""

    def test_two_interfaces_written_as_one(self) -> None:
        job = _unchecked("juniper_junos", "arista_eos", _JUNOS_TWO_VLAN_INTERFACES)
        assert job.status == COMPLETED
        assert read_back(
            get_codec("juniper_junos"), get_codec("arista_eos"),
            _JUNOS_TWO_VLAN_INTERFACES, job, {},
        ) == ["'Vlan100' in the output carries the addresses of ['irb.100', 'vlan.100']"]

    def test_a_unit_on_another_ports_port(self) -> None:
        job = _unchecked("cisco_iosxr", "arista_eos", _IOSXR_UNIT_OF_PORT_1)
        assert job.status == COMPLETED
        assert read_back(
            get_codec("cisco_iosxr"), get_codec("arista_eos"), _IOSXR_UNIT_OF_PORT_1, job, {},
        ) == [f"'Ethernet1' in the output carries interfaces of the ports {[_XR_P0, _XR_P1]}"]

    def test_interfaces_that_are_on_one_port_by_their_config_are_fine(self) -> None:
        """Two units of one port, and a RouterOS VLAN interface that
        rides on the port whose own address is beside it: each pair
        rides on one source port."""
        job = _unchecked("cisco_iosxr", "arista_eos", _IOSXR_UNITS_OF_ONE_PORT)
        assert read_back(
            get_codec("cisco_iosxr"), get_codec("arista_eos"), _IOSXR_UNITS_OF_ONE_PORT,
            job, {},
        ) == []
        text = "\n".join([
            "/interface vlan", "add interface=ether3 name=gn-mgmt vlan-id=11",
            "/ip address", "add address=10.1.3.1/24 interface=ether3",
            "add address=10.1.11.1/24 interface=gn-mgmt", "",
        ])
        job = _unchecked("mikrotik_routeros", "arista_eos", text)
        assert job.port_renames["gn-mgmt"] == "Ethernet3.11"
        assert read_back(
            get_codec("mikrotik_routeros"), get_codec("arista_eos"), text, job, {},
        ) == []

    def test_two_interfaces_on_one_port_of_the_output_by_its_own_form(self) -> None:
        """Junos writes a loopback as a unit of ``lo0``: two IOS XR
        loopbacks, the second sent to ``lo0.123``, are two interfaces
        on one port of the output, and neither is a unit of a port of
        the source."""
        text = "\n".join([
            "hostname r1",
            "interface Loopback0", " ipv4 address 10.255.0.1 255.255.255.255", "!",
            "interface Loopback123", " ipv4 address 10.255.0.123 255.255.255.255", "!",
            "end", "",
        ])
        entries = {"Loopback123": "lo0.123"}
        job = _unchecked("cisco_iosxr", "juniper_junos", text, entries)
        assert "set interfaces lo0 unit 123 family inet address 10.255.0.123/32" in job.rendered
        assert read_back(
            get_codec("cisco_iosxr"), get_codec("juniper_junos"), text, job, entries,
        ) == []

    def test_a_port_that_is_not_in_the_output(self) -> None:
        job = _unchecked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT)
        assert job.status == COMPLETED
        assert read_back(
            get_codec("cisco_nxos"), get_codec("cisco_iosxe_cli"), _NXOS_MGMT, job, {},
        ) == [
            "'mgmt0' has an address and is not in the output, and no entry "
            "of the port map decided it"
        ]

    def test_a_port_an_entry_dropped_is_fine(self) -> None:
        entries: dict[str, str | None] = {"mgmt0": None}
        job = _unchecked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT, entries)
        assert read_back(
            get_codec("cisco_nxos"), get_codec("cisco_iosxe_cli"), _NXOS_MGMT, job, entries,
        ) == []

    def test_a_drop_the_job_does_not_list_is_one(self) -> None:
        """An entry alone is not enough: the job has to say the port
        went."""
        job = _unchecked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT)
        job.port_drops = []
        assert read_back(
            get_codec("cisco_nxos"), get_codec("cisco_iosxe_cli"), _NXOS_MGMT, job,
            {"mgmt0": None},
        ) != []

    def test_a_port_found_only_in_the_text(self) -> None:
        """AOS-S writes a management port in its ``oobm`` block, which
        its parser gives back as no interface.  The port is in the
        output, and the oracle looks at the text before saying it is
        not."""
        source, target = get_codec("cisco_nxos"), get_codec("aruba_aoss")
        text = _NXOS_MGMT.replace(
            "interface Ethernet1/1\n  no switchport\n  ip address 10.1.0.1/24\n\n", "",
        )
        job = _unchecked("cisco_nxos", "aruba_aoss", text)
        assert job.port_renames == {"mgmt0": "oobm"}
        assert "192.0.2.9" in job.rendered
        assert not [
            iface for iface in target.parse(job.rendered).interfaces
            if "192.0.2.9" in _addresses(iface)
        ]
        assert read_back(source, target, text, job, {}) == []

    def test_an_address_of_either_family_counts(self) -> None:
        """Interfaces that have only IPv6 addresses: two VLAN
        interfaces written as one, and a port that is not in the
        output."""
        text = "\n".join([
            "set system host-name r1",
            "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
            "set interfaces irb unit 100 family inet6 address 2001:db8::1/64",
            "set interfaces vlan unit 100 family inet6 address 2001:db8:1::1/64",
            "",
        ])
        job = _unchecked("juniper_junos", "arista_eos", text)
        assert job.status == COMPLETED
        assert read_back(
            get_codec("juniper_junos"), get_codec("arista_eos"), text, job, {},
        ) == ["'Vlan100' in the output carries the addresses of ['irb.100', 'vlan.100']"]

        text = _NXOS_MGMT.replace("ip address 192.0.2.9/24", "ipv6 address 2001:db8:9::9/64")
        job = _unchecked("cisco_nxos", "cisco_iosxe_cli", text)
        assert job.status == COMPLETED and "2001:db8:9::9" not in job.rendered
        assert read_back(
            get_codec("cisco_nxos"), get_codec("cisco_iosxe_cli"), text, job, {},
        ) == [
            "'mgmt0' has an address and is not in the output, and no entry "
            "of the port map decided it"
        ]

    def test_a_logical_interface_counts(self) -> None:
        """A FortiGate hardware switch with the LAN address.  Its
        classifier does not call it a port, and a read-back that
        asked only after ports would agree with the condition that
        nothing was lost."""
        job = run_plan_with_overrides(
            get_codec("fortigate_cli"), get_codec("cisco_iosxe_cli"),
            _FORTIOS_HARD_SWITCH, port_rename_map={}, force=True,
        )
        assert job.status == COMPLETED and "192.168.1.99" not in job.rendered
        assert read_back(
            get_codec("fortigate_cli"), get_codec("cisco_iosxe_cli"),
            _FORTIOS_HARD_SWITCH, job, {},
        ) == [
            "'internal' has an address and is not in the output, and no entry "
            "of the port map decided it"
        ]

    def test_an_entry_for_a_left_name_is_fine(self) -> None:
        """The warning is there only while nobody decided the name;
        with an entry the translator never asks the classifier."""
        entries: dict[str, str | None] = {"GigabitEthernet1": "GigabitEthernet1"}
        job = _unchecked("cisco_iosxe_cli", "arista_eos", _IOS_UNREAD, entries)
        assert "interface GigabitEthernet1\n" in job.rendered
        assert read_back(
            get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), _IOS_UNREAD, job, entries,
        ) == []

    @pytest.mark.usefixtures("aoss_leaves_vlan_names")
    def test_a_name_left_that_is_the_targets_own(self) -> None:
        """An AOS-S VLAN's interface on EOS is called what the AOS-S
        parser calls it, and the oracle reads that from the text.
        Where the text opens the interface another way, or the target
        is not one the oracle has a line for, the name is a foreign
        one.  The oracle does not ask the job's status: on Junos, which
        reads ``Vlan20`` as no VLAN interface, the job says so itself
        in a comment line, which holds it, and the oracle says what it
        says of the same output."""
        source = get_codec("aruba_aoss")
        complaint = [
            "'Vlan20' was left as the source config has it, and no entry "
            "of the port map decided it"
        ]
        for target_name, status, said in [
            ("arista_eos", COMPLETED, []), ("cisco_nxos", COMPLETED, []),
            ("dell_os10", COMPLETED, complaint),
            ("juniper_junos", PARTIAL, complaint),
        ]:
            job = _unchecked("aruba_aoss", target_name, _AOSS_VLAN_ADDRESS)
            assert job.status == status and "Vlan20" in job.rendered, target_name
            assert (status == PARTIAL) == (
                "named Vlan20 here, which Junos reads as no VLAN interface" in job.rendered
            ), target_name
            assert read_back(
                source, get_codec(target_name), _AOSS_VLAN_ADDRESS, job, {},
            ) == said, target_name
        # The line has to be in the output, and be the whole name.
        job = _unchecked("aruba_aoss", "arista_eos", _AOSS_VLAN_ADDRESS)
        job.rendered = job.rendered.replace("interface Vlan20\n", "interface Vlan200\n")
        assert read_back(
            source, get_codec("arista_eos"), _AOSS_VLAN_ADDRESS, job, {},
        ) == complaint

    def test_what_the_oracle_takes_for_right(self) -> None:
        """Its own table, row by row: one platform; a VLAN's
        interface where the target opens one with that name; and
        nothing else -- not another kind of interface, not a VLAN the
        source config does not have, not a name from a platform where
        names are free text."""
        aoss, eos = get_codec("aruba_aoss"), get_codec("arista_eos")
        tree = aoss.parse(_AOSS_VLAN_ADDRESS)
        text = "interface Vlan20\n   ip address 10.0.20.1/24\n"
        assert _right_as_it_stands("Vlan20", tree, aoss, eos, text)
        assert not _right_as_it_stands("Vlan20", tree, aoss, eos, "interface Vlan200\n")
        assert not _right_as_it_stands("Vlan20", tree, aoss, get_codec("dell_os10"), text)
        assert not _right_as_it_stands(
            "Vlan20", tree, get_codec("mikrotik_routeros"), eos, text,
        )
        # ... nor the interface of a VLAN the source config lacks,
        tree.vlans = [vlan for vlan in tree.vlans if vlan.id != 20]
        assert not _right_as_it_stands("Vlan20", tree, aoss, eos, text)
        # nor one the source parser read as something else.
        tree = aoss.parse(_AOSS_VLAN_ADDRESS)
        (svi,) = [iface for iface in tree.interfaces if iface.name == "Vlan20"]
        svi.interface_type = "ianaift:softwareLoopback"
        assert not _right_as_it_stands("Vlan20", tree, aoss, eos, text)
        ios = get_codec("cisco_iosxe_cli")
        tree = ios.parse(_IOS_UNREAD)
        assert _right_as_it_stands("GigabitEthernet1", tree, ios, get_codec("cisco_iosxe"), "")
        assert not _right_as_it_stands("GigabitEthernet1", tree, ios, eos, "")

    def test_it_says_how_often_it_was_asked(self) -> None:
        """What lets the test over the captures show that it asked."""
        asked = _READ_BACKS["asked"]
        job = _unchecked("cisco_nxos", "cisco_iosxe_cli", _NXOS_MGMT)
        read_back(get_codec("cisco_nxos"), get_codec("cisco_iosxe_cli"), _NXOS_MGMT, job, {})
        assert _READ_BACKS["asked"] == asked + 1

    def test_an_address_two_hold_is_nobodys(self) -> None:
        """The same address on two source interfaces (one in each of
        two routing instances) says nothing about where an interface
        of the output came from, and is left out: taken for the first
        interface that holds it, it would make the second look like
        two interfaces in one."""
        text = "\n".join([
            "set system host-name r1",
            "set interfaces ge-0/0/1 unit 0 family inet address 10.0.0.1/24",
            "set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24",
            "set interfaces ge-0/0/2 unit 0 family inet address 10.0.0.1/24",
            "set interfaces ge-0/0/2 unit 0 family inet address 10.2.0.1/24",
            "",
        ])
        source, target = get_codec("juniper_junos"), get_codec("arista_eos")
        job = _checked("juniper_junos", "arista_eos", text)
        assert job.status == COMPLETED
        assert [
            [address.ip for address in iface.ipv4_addresses]
            for iface in target.parse(job.rendered).interfaces
        ] == [["10.0.0.1", "10.1.0.1"], ["10.0.0.1", "10.2.0.1"]]
        assert read_back(source, target, text, job, {}) == []

    @pytest.mark.parametrize(
        ("ip", "text", "found"),
        [
            ("10.1.0.1", "ip address 10.1.0.1 255.255.255.0", True),
            ("10.1.0.1", "address 10.1.0.1/24", True),
            ("10.1.0.1", "ip address 10.1.0.10 255.255.255.0", False),
            ("0.1.0.1", "ip address 10.1.0.1 255.255.255.0", False),
            ("2001:db8::1", "address 2001:db8::1/64", True),
            ("2001:db8::1", "address 2001:db8::10/64", False),
        ],
    )
    def test_an_address_inside_another_is_not_it(
        self, ip: str, text: str, found: bool,
    ) -> None:
        assert _in_text(ip, text) is found


# ---------------------------------------------------------------------------
# 6. Every committed capture onto every public codec
# ---------------------------------------------------------------------------

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
#: The native capture extensions (the filter the real-capture test and
#: the mesh tool use).
_SUFFIXES = {".txt", ".cfg", ".xml", ".conf", ".rsc", ".set"}


def _captures() -> dict[str, list[Path]]:
    """Every committed capture, by its source codec."""
    found: dict[str, list[Path]] = {}
    for directory in sorted((FIXTURES / "real").iterdir()):
        codec = DIR_TO_CODEC_NAME.get(directory.name)
        if codec is None or not directory.is_dir():
            continue
        paths = [
            path for path in sorted(directory.iterdir())
            if path.is_file() and path.suffix.lower() in _SUFFIXES
        ]
        if paths:
            found.setdefault(codec, []).extend(paths)
    return found


CAPTURES = _captures()


def without_bridge_ports(text: str) -> str:
    """*text*, a RouterOS export, without its lines of ``/interface
    bridge port``.

    A bridge with a port holds the job by a row of its own, on every
    target (``test_a_bridge_is_said.py``), and nearly every RouterOS
    input has one.  Read whole, no job of such an input would be
    ``completed``, and nothing here would be asked of its names.  The
    lines say nothing of a name and change no output, which that module
    holds as well.
    """
    kept, inside = [], False
    for line in text.splitlines(keepends=True):
        if line.startswith("/"):
            inside = line.startswith("/interface bridge port")
        if not inside:
            kept.append(line)
    return "".join(kept)


def without_filter_rules(text: str) -> str:
    """*text*, an OPNsense config, without its ``<filter>``.

    A rule in force holds the job on every target
    (``test_a_filter_in_force_holds_the_job.py``), and each OPNsense
    input one of whose jobs is otherwise ``completed`` has one.  Read
    whole, no output of an OPNsense config would be read back here.
    """
    return re.sub(r"<filter>.*?</filter>", "", text, flags=re.DOTALL)


#: Jobs that were ``completed`` and are ``partial``, with an empty port
#: map, by source codec and by reason.  The columns, in order: a name
#: of the output shared by source names one of which is a hardware
#: port; shared by logical names only; a hardware port dropped; a
#: logical name dropped; a name left as the source config has it;
#: more than one of those; a port the output does not find by its
#: hardware, on a target that finds a port so (``unbound_ports``).
#: Measured, and pinned: a capture added to the corpus, or a change to
#: a classifier or a formatter, moves a number here and says which.
_MOVES: dict[str, tuple[int, int, int, int, int, int, int]] = {
    # From (0, 0, 9, 1, 0, 0): the 7060CX-32S and 7050SX3-48YC8
    # captures name their QSFP ports by the first lane
    # (`Ethernet5/1`), which the classifier reads as a breakout lane
    # and nine targets have no name for.  Every target but the two
    # IOS-XE codecs and RouterOS lists the 7060CX's, and NX-OS and
    # Junos the 7050SX3's uplinks; and IOS-XE CLI, which has no name
    # for `Management1`, lists it from each (+10: seven jobs of the
    # 7060CX, the other three were `partial` already, and three
    # more).  Onto IOS-XR the 7060CX's `Vlan1` and onto Junos the
    # 7050SX3's VTEP source `Loopback1` go as well (+2 several).
    # And from (0, 0, 19, 1, 0, 2): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it one
    # job that was `partial` for those alone before any name was checked
    # passes the validation report and lists its names (+1 a hardware
    # port dropped).
    # And from (0, 0, 20, 1, 0, 2): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-4 a hardware port dropped: onto IOS-XE CLI, NX-OS, OS10 and Junos).
    # And from (0, 0, 16, 1, 0, 2): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-13).
    # And from (0, 0, 4, 0, 0, 2): onto Junos a VTEP with no source
    # interface is a comment line that holds the job, so the 7050SX3's
    # job, whose VTEP source `Loopback1` Junos has no name for, is
    # `partial` before a name is checked (-1 several).
    # And from (0, 0, 4, 0, 0, 1): IOS-XR's output has no DHCP client, and
    # the one input with a client is `partial` for the row that names it
    # before a name is checked (-1 several).
    # And back, from (0, 0, 4, 0, 0, 0): IOS-XR's output has the client of
    # its management port, so that input's job is held by its names alone:
    # the lanes and the `Vlan1` IOS-XR has no name for (+1 several).
    # And from (0, 0, 4, 0, 0, 1): the 7060CX-32S's `Vlan1` is on no trunk,
    # and onto OPNsense its job is `partial` for the row that names the
    # port the VLAN was put on before a name is checked (-1 a hardware
    # port dropped).
    "arista_eos": (0, 0, 3, 0, 0, 1, 0),
    # From (0, 0, 6, 0, 0, 0): onto Junos the global table has one
    # loopback, unit 0 of lo0.  The two arch3 leafs have `loopback 0`
    # and `loopback 1` there; `loopback 1` was written `lo1`, an
    # interface Junos does not have, and is dropped and listed (+2).
    # And from (0, 0, 6, 2, 0, 0): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-7).
    # And from (0, 0, 1, 0, 0, 0): a job whose target writes a review line for a
    # record it leaves out, or writes otherwise, is `partial` for that
    # before a name is checked (-1).
    "aruba_aoscx": (0, 0, 0, 0, 0, 0, 0),
    # From (8, 0, 0, 0, 6, 0): an AOS-S stanza ends at its `exit`, not
    # at a line in column 0.  The KB.15.15 capture, every line at
    # column 0, had been read as three empty VLANs; its 48 letter-slot
    # ports and `Vlan2` / `Vlan3` are now in the output as the source
    # names them, onto EOS, AOS-CX, IOS-XE CLI, NX-OS, OS10 and Junos
    # (+6 left as the source has it).  The template render's three
    # VLAN addresses are read: onto Junos its `Vlan<N>` names are left
    # as well, beside its fused uplink (-1 fused, +1 several).  The
    # DHCP-server capture's three pools are read: onto AOS-CX and OS10,
    # which write no pool, its job is `partial` for them before a name
    # is looked at (-2 left as the source has it).
    # And from (7, 0, 0, 0, 10, 1): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 2
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+1 a name
    # left as the source has it, +1 several).
    # And from (7, 0, 0, 0, 11, 2): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-4 left as the source has it: two onto OS10, two onto Junos).
    # And from (7, 0, 0, 0, 7, 2): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-9).
    # And from (0, 0, 0, 0, 7, 0): the classifier reads `Vlan<id>` as a
    # VLAN's interface, and onto Junos the DHCP-server capture's four
    # VLAN interfaces are `irb.<id>`: the job is `completed` (-1 left
    # as the source has it).
    "aruba_aoss": (0, 0, 0, 0, 6, 0, 0),
    # From (10, 0, 0, 0, 3, 20): the IOSv capture whose every line is
    # at column 0 is refused by the IOS-XE CLI parser now, and is no
    # longer among the captures (it is under `refused/`); two of its
    # jobs had a name shared with a hardware port.  And from (8, 0, 0,
    # 0, 3, 20): onto AOS-S, the umbrella capture's routes out `dhcp`
    # are left out under a review line, AOS-S having no such next hop,
    # and the job is `partial` for them before any name is checked.
    # And the EVPN leaf's `Loopback2`, the VTEP source beside
    # `Loopback0`, was `lo2` onto Junos (+1 logical name dropped).
    # And from (8, 0, 0, 1, 3, 19): AOS-CX, OS10 and EOS count a
    # port from 1, and a port 0 is written as port 1 there, so a port
    # 0 beside port 1 of the same module is two ports on one name
    # (+4).  The old IOS router's `Ethernet0`, left as the source has
    # it, had shared its name onto EOS with a port written `Ethernet0`,
    # and is now only left (-1 several, +1 left).  And from (12, 0, 0,
    # 1, 4, 18): a tunnel's two ends are read, and only IOS-XE writes
    # them, so the batfish interface capture onto EOS (-1 left) and the
    # umbrella capture onto EOS, FortiOS and RouterOS (-3 several) are
    # `partial` for the tunnel paths before any name is checked.
    # And from (12, 0, 0, 1, 3, 15): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 3
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+1 a name
    # shared with a hardware port, +1 a name left as the source has it,
    # +1 several).
    # And from (13, 0, 0, 1, 4, 16): AOS-S reads and writes the domain and the syslog
    # servers now, and onto it one job that was `partial` for those alone
    # before any name was checked passes the validation report and
    # lists its names (+1 a name shared with a hardware port).
    # And from (14, 0, 0, 1, 4, 16): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-17).
    # And from (8, 0, 0, 0, 3, 7): a job whose target writes a review line for a
    # record it leaves out, or writes otherwise, is `partial` for that
    # before a name is checked (-2).
    # And from (7, 0, 0, 0, 3, 6): onto Junos a member link is written
    # with no unit, and the batfish interface capture's member that
    # holds an address is a review line, so the job is `partial` for it
    # before a name is checked (-1 several).
    # And from (7, 0, 0, 0, 3, 5): a name the config only refers to,
    # left as the source has it, is listed as a name it configures is.
    # The batfish route capture's routes out `Serial5/0:2`,
    # `POS5/3:10`, `Dialer2` and the rest, which it has no stanza
    # for, were written as they stand onto EOS, AOS-CX, IOS XR, NX-OS,
    # OS10, FortiOS, RouterOS and VyOS (+8 a name left as the source
    # has it).
    # And from (7, 0, 0, 0, 11, 5, 0): EOS writes a tunnel's ends, so
    # the Umbrella SIG capture's job onto EOS is no longer `partial`
    # for the ends it listed unsupported; it is `partial` for
    # `GigabitEthernet1`, the source of its tunnels, which the
    # translator leaves as the source has it (+1 a name left).
    # And from (7, 0, 0, 0, 12, 5, 0): AOS-S says a VRRP group on an
    # interface that is not a VLAN's, so the batfish VRRP capture's job
    # onto AOS-S is `partial` for that before a name is checked (-1 a
    # name shared with a hardware port).
    # And from (6, 0, 0, 0, 12, 5, 0): onto EOS a tunnel the tree holds
    # no kind for is written under a review line, so the batfish
    # interface capture's job onto EOS is `partial` for its `Tunnel0`
    # before a name is checked (-1 a name left as the source has it).
    # And from (6, 0, 0, 0, 11, 5, 0): AOS-S holds no address on a port,
    # and writes one under a review line, so the batfish interface
    # capture's job onto AOS-S is `partial` for that before a name is
    # checked (-1 several).
    # And from (6, 0, 0, 0, 11, 4, 0): a type 5 secret is read by the
    # crypt id of its payload, and OS10 takes an MD5 crypt, so the
    # racc CSR1000v capture's job onto OS10 writes the account it left
    # out under a review line.  `partial` for that alone before a name
    # was checked, it passes the validation report and lists the names
    # it leaves as the source has them: still `partial`, for its names
    # (+1 a name left as the source has it).
    # And from (6, 0, 0, 0, 12, 4, 0): a port that borrows its address
    # (`ip unnumbered`) is a row that holds the job, so the batfish
    # interface capture's jobs onto AOS-CX and NX-OS and the racc CSR1
    # capture's onto IOS-XR are `partial` before a name is checked.
    # Their names are listed as before (-3 several).
    # And from (6, 0, 0, 0, 12, 1, 0): a static route that is left out
    # is a row that holds the job, so the jobs of the batfish route
    # capture and of the racc CSR1 capture are `partial` before a name
    # is checked.  Their names are listed as before (-8 left as the
    # source has it).
    "cisco_iosxe_cli": (6, 0, 0, 0, 4, 1, 0),
    # From (4, 0, 13, 0, 1, 2): batfish_ibgp_rr has two loopbacks in
    # the global table; onto Junos `Loopback123` was `lo123` (+1).
    # And onto RouterOS a sub-interface is a VLAN interface on its
    # port, and `/interfaces/interface/dot1q-vlan` is lossy where it
    # was unsupported.  The CST capture's job was `partial` for the
    # matrix alone; it is `partial` for its names now,
    # `MgmtEth0/RP0/CPU0/0` and `BVI500` together (+1 several).
    # And onto FortiOS a routed sub-interface is a VLAN interface on
    # its port with its own tag, and the same path is lossy there.
    # The PA3 design capture onto FortiOS had been `partial` for
    # that path alone; the validation report passes it now, and its
    # two TenGigE ports on `port1` and its `BVI500`, left as the
    # source has it, hold it (+1 several).
    # And from (4, 0, 13, 1, 1, 4): AOS-CX, OS10 and EOS count a
    # port from 1, and port 0 is written as port 1 there
    # (`GigabitEthernet0/0/0/0` is `1/1/1`, `ethernet1/1/1`,
    # `Ethernet1`, as `GigabitEthernet0/0/0/1` is): port 0 beside port
    # 1 of one card is two ports on one name (+14).
    # And from (18, 0, 13, 1, 1, 4): RouterOS counts a port from 1,
    # and port 0 is written as port 1 there as well
    # (`GigabitEthernet0/0/0/0` is `ether1`, `TenGigE0/0/0/0`
    # `sfp-sfpplus1`): the one job onto RouterOS that was `completed`
    # lists a port 0 and a port 1 on one name (+1).
    # And from (19, 0, 13, 1, 1, 4): VyOS writes a route of a VRF in
    # its VRF, and `/routing/static-route/vrf` is supported there.
    # Onto VyOS the job of a capture whose routes are in a VRF had
    # been `partial` for that path alone; the validation report
    # passes it now, and its management port, which VyOS has no
    # name for, holds it (+1 hardware port dropped).
    # And from (19, 0, 14, 1, 1, 4): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 5
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+5 a name
    # shared with a hardware port).
    # And from (24, 0, 14, 1, 1, 4): AOS-S reads and writes the domain and the syslog
    # servers now, and onto it one job that was `partial` for those alone
    # before any name was checked passes the validation report and
    # lists its names (+1 several).
    # And from (24, 0, 14, 1, 1, 5): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-19).
    # And from (14, 0, 11, 1, 0, 0): a route to `Null0` is the route
    # that discards, which Junos writes as `discard`, where it had been
    # a route out an interface, unsupported there.  Onto Junos the job
    # of the border router of the iBGP design, `partial` for that path
    # alone, passes the validation report, and its loopbacks, which the
    # Junos output has no name for, hold it (+1 a logical name dropped).
    # And from (14, 0, 11, 2, 0, 0, 0): AOS-S holds no address on a port,
    # and writes one under a review line, so the job of the XRd IS-IS
    # router onto AOS-S is `partial` for that before a name is checked
    # (-1 a name shared with a hardware port).
    # And from (13, 0, 11, 2, 0, 0, 0): AOS-CX reads and writes a VRF's
    # RD and route-targets now, and onto it the jobs of the XRd SR and
    # SRv6 routers, `partial` for those alone before any name was
    # checked, pass the validation report and list their names (+2 a
    # name shared with a hardware port).
    # And from (15, 0, 11, 2, 0, 0, 0): onto EOS the route-targets of a
    # VRF of a source with no VXLAN are under a review line, since they
    # may be those of an MPLS VPN.  The jobs of the two eBGP border
    # routers and of the XRd SR and SRv6 routers are `partial` for that
    # before a name is checked (-4 a name shared with a hardware port).
    # And from (11, 0, 11, 2, 0, 0, 0): a type 5 or type 10 secret is
    # read by the crypt id of its payload, and OS10 takes both crypts,
    # so the jobs of the border router and of the route reflector of
    # the iBGP design onto OS10 write the accounts they left out under
    # review lines.  `partial` for those alone before a name was
    # checked, they pass the validation report and list their names:
    # still `partial`, for their names (+2 a name shared with a
    # hardware port).
    "cisco_iosxr": (13, 0, 11, 2, 0, 0, 0),
    # And from (0, 0, 11, 0, 0, 0): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-9).
    # And from (0, 0, 2, 0, 0, 0): a job whose target writes a review line for a
    # record it leaves out, or writes otherwise, is `partial` for that
    # before a name is checked (-2).
    "cisco_nxos": (0, 0, 0, 0, 0, 0, 0),
    # From (0, 0, 14, 0, 0, 0): a job whose target writes a name as one
    # word, since it does not read it as one, is `partial` for that
    # before a name is checked (-2).
    # And from (0, 0, 12, 0, 0, 0): an `interface range` of Ethernet
    # ports is read as each port it names.  Onto AOS-S, which has no
    # name for an OS10 port, the jobs of the two S5212F Universal inputs
    # had no port to drop; they drop the ports their ranges name now,
    # and list them (+2 a hardware port dropped).  The Advanced inputs'
    # jobs there listed a port already, and list the range's ports too.
    # And from (0, 0, 14, 0, 0, 0, 0): onto NX-OS, the jobs of the two
    # azsupport TOR inputs are `partial` before a name is checked, for
    # the review line NX-OS writes for each of their eight `vrrp-group`
    # stanzas, written as HSRP (-2 a hardware port dropped).  And back
    # from (0, 0, 12, 0, 0, 0, 0): NX-OS writes each of those groups in
    # its vrrpv3 form, under no review line, so the two jobs are
    # `partial` for their names alone (+2 a hardware port dropped).
    # And from (0, 0, 14, 0, 0, 0, 0): the management port of five inputs
    # takes an IPv6 address from a router's advertisements, which is read
    # now.  AOS-S is not written it, and the row that says so holds those
    # jobs onto AOS-S before a name is checked (-5 a hardware port
    # dropped).
    # And from (0, 0, 9, 0, 0, 0, 0): the job of an input with an ACL on
    # two VLANs is `partial` for the filters it loses before a name is
    # checked (-1).
    "dell_os10": (0, 0, 8, 0, 0, 0, 0),
    # From (0, 0, 0, 0, 0, 11): AOS-S writes a DHCP pool, and
    # `/dhcp-servers/pool` is supported there.  Onto AOS-S the job of
    # a capture with one pool had been `partial` for that path alone;
    # the validation report passes it now, and the names it listed
    # before, unchanged, hold it (+1 several).  Then (0, 0, 0, 0, 0, 12):
    # a FortiOS route printed with no `set dst` is read as the default
    # route it is, and a blackhole route is left out.  Onto AOS-S and
    # Junos the job of the capture with such a default route is
    # `partial` for the route's interface in the validation report as
    # well, and no longer counts (-2 several); onto OPNsense the job of
    # the capture whose only routes were blackholes has no route to
    # report, and the names hold it alone (+1 several).
    # And from (0, 0, 0, 0, 0, 11): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-5 several: three onto IOS-XE CLI, one onto EOS, one onto OPNsense).
    # And from (0, 0, 0, 0, 0, 6): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-6).
    "fortigate_cli": (0, 0, 0, 0, 0, 0, 0),
    # From (0, 0, 7, 0, 5, 7): no record is made for a bare `irb`
    # or `st0` that no line configures, so it is no longer a name
    # left.  Two jobs of batfish_evpntype5 (onto EOS and NX-OS)
    # listed nothing else and are `completed`; three that listed it
    # beside a dropped port now list the port alone.
    #
    # From (0, 0, 8, 0, 3, 6): a unit of lo0 is a loopback of its own
    # (`lo0.2` is `Loopback2`), so the two captures whose routing
    # instances each have one no longer put them on one loopback, and
    # list only the names left as they were (-2 several, +2 left).
    # And onto VyOS a sub-interface is named by its tag and
    # `/interfaces/interface/dot1q-vlan` is lossy where it was
    # unsupported: the EVPN leaf onto VyOS had been `partial` for
    # that path alone; its `fxp0`, which VyOS has no name for,
    # holds it (+1 hardware port dropped).
    # And from (0, 0, 9, 0, 5, 4): AOS-CX, OS10 and EOS count a
    # port and a LAG from 1, and a port 0 and `ae0` are written as 1
    # there (`ge-0/0/0` is `1/1/1`, `ethernet1/1/1`, `Ethernet1`, as
    # `ge-0/0/1` is).  `ge-0/0/0` beside `ge-0/0/1`,
    # or `ae0` beside `ae1`, is two names on one (+4), and three jobs
    # that listed a name left as the source has it list one such pair
    # as well (-3 left, +3 several).
    # And from (4, 0, 9, 0, 2, 7): VyOS writes a route of a VRF in
    # its VRF, and `/routing/static-route/vrf` is supported there.
    # Onto VyOS the job of a capture whose routes are in a routing
    # instance had been `partial` for that path alone; the
    # validation report passes it now, and its management port,
    # which VyOS has no name for, holds it (+1 hardware port
    # dropped).
    # And from (4, 0, 10, 0, 2, 7): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 3
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+1 a name
    # shared with a hardware port, +2 several).
    # And from (5, 0, 10, 0, 2, 9): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-1 several, onto EOS).
    # And from (5, 0, 10, 0, 2, 8): AOS-S reads and writes the domain and the syslog
    # servers now, and onto it two jobs that were `partial` for those alone
    # before any name was checked pass the validation report and
    # list their names (+1 a name shared with a hardware port, +1 several).
    # And from (6, 0, 10, 0, 2, 9): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-8).
    # And from (5, 0, 8, 0, 0, 6): a job whose target writes a review line for a
    # record it leaves out, or writes otherwise, is `partial` for that
    # before a name is checked (-1).
    # And from (5, 0, 8, 0, 0, 5): Junos reads the time zone, and a
    # target that does not write one declares `/system/timezone`
    # unsupported: onto EOS, IOS-XE CLI and OS10 the job of a capture
    # that states a zone is `partial` for that before a name is checked
    # (-2 a name shared with a hardware port, -1 a hardware port
    # dropped).
    # And from (3, 0, 7, 0, 0, 5): EOS reads and writes the time zone
    # now, and onto it the job of the EX4550 input, `partial` for its
    # zone alone before any name was checked, passes the validation
    # report and lists its names (+1 a name shared with a hardware port).
    # And from (4, 0, 7, 0, 0, 5): OS10 reads and writes the time zone
    # now, and onto it the same job passes the validation report and
    # lists its names (+1 a name shared with a hardware port).
    # And from (5, 0, 7, 0, 0, 5, 0): AOS-CX reads and writes a VRF's
    # RD, its route-targets and its L3 VNI now, and onto it the job of
    # the EVPN leaf with DHCPv6, `partial` for those alone before any
    # name was checked, passes the validation report and lists its
    # names (+1 a name shared with a hardware port).
    # And from (6, 0, 7, 0, 0, 5, 0): onto EOS the route-targets of a
    # VRF of a source with no VXLAN are under a review line, and the
    # jobs of the L3VPN PE and of the EVPN leaf with DHCPv6 are
    # `partial` for that before a name is checked (-2 a name shared
    # with a hardware port).
    # And from (4, 0, 7, 0, 0, 5, 0): onto EOS an MTU past 9214 is
    # written as 9214 under a review line, and the job of the QFX10002
    # input, one of whose split ports states 9216, is
    # `partial` for that before a name is checked (-1 several).
    # And from (4, 0, 7, 0, 0, 4, 0): the AOS-CX output leaves out a client
    # of a port, and the one job that lists a shared name beside it is
    # `partial` for the row before a name is checked (-1 a name shared
    # with a hardware port).
    # And from (3, 0, 7, 0, 0, 4, 0): `set system management-instance` puts
    # the management port in `mgmt_junos`, and onto OS10, which has a VRF of
    # its own for that port, the job of the input with that line is
    # `partial` for the comment on it before a name is checked (-1 a name
    # shared with a hardware port).
    # And from (2, 0, 7, 0, 0, 4, 0): a login server that no output has
    # holds the job, so the job onto IOS-XE CLI of the input with `set
    # access radius-server` is `partial` for that before a name is checked
    # (-1 several).
    # And from (2, 0, 7, 0, 0, 3, 0): `vme` is read as a management port, so
    # it is no name left as the source has it.  The Virtual Chassis input
    # listed it beside its shared names; onto EOS (hardware ports) and NX-OS
    # (its two LAGs) the shared names are what is left (-2 several, +1 in
    # each of the first two columns).  Onto IOS-XE CLI it is a port dropped
    # now, still beside a shared name.
    "juniper_junos": (3, 1, 7, 0, 0, 1, 0),
    # From (0, 0, 0, 0, 21, 7): a RouterOS line broken anywhere and
    # continued is read whole, so the CRS310 capture's ports are
    # called by the names the operator gave them (`Desktop`,
    # `Access Point`).  No classifier reads such a name, so each is
    # left as the source has it and listed; and `ether1` and
    # `sfp-sfpplus1`, which the translator had put on one target
    # port, are not in the config to be put there.  Three jobs that
    # listed both now list the names alone.  And from (0, 0, 0, 0,
    # 24, 4): the capture's `bridge` is RouterOS's own, and no
    # other vendor has a form for it; onto AOS-CX, IOS-XE CLI, NX-OS
    # and OS10 it had been a loopback or a `VirtualPortGroup0`, and
    # is dropped and listed beside the names left (4 jobs, 4 -> 5).
    # And from (0, 0, 0, 0, 20, 8): AOS-S writes a DHCP pool, and
    # `/dhcp-servers/pool` is supported there.  Onto AOS-S the job of
    # a capture with one pool had been `partial` for that path alone;
    # the validation report passes it now, and the two names it left
    # as the source has them, listed before as well, hold it (+1 left).
    # And from (0, 0, 0, 0, 21, 8): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-1 left as the source has it, onto AOS-S).
    # And from (0, 0, 0, 0, 20, 8): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-12).
    # And from (0, 0, 0, 0, 16, 0): OPNsense reads and writes its time
    # servers, and `/system/ntp-server` is supported there.  Onto
    # OPNsense the job of a capture with time servers had been
    # `partial` for that path alone; the validation report passes it
    # now, and the two names it left as the source has them, listed
    # before as well, hold it (+1 left).
    # And from (0, 0, 0, 0, 17, 0): RouterOS reads the time zone, and a
    # target that does not write one declares `/system/timezone`
    # unsupported: onto EOS and IOS-XE CLI the job of a capture that
    # states a zone is `partial` for that before a name is checked (-2
    # left as the source has it).
    # And from (0, 0, 0, 0, 15, 0): RouterOS reads a command written
    # with its menu's path, and a committed script's one account carries
    # its password on its `add` line, as typed.  Junos and OPNsense take
    # a password only as a hash, so onto each the account is a comment
    # line in its place, and the job is `partial` for that before a name
    # is checked (-2 left as the source has it).
    # And from (0, 0, 0, 0, 13, 0): a RouterOS SNMP record is a v3 user
    # by its `security` level, and each committed export's default
    # community, read until then as a v3 user with no key, is a
    # community.  Onto FortiOS, Junos and OPNsense the jobs of those two
    # exports had been `partial` for that keyless user alone; the
    # validation report passes them now, and the names they leave as
    # the source has them hold them (+3 left, on one export; +3 several,
    # on the other).
    # And from (0, 0, 0, 0, 4, 3): EOS reads and writes the time zone
    # now, and onto it the jobs of two scripts, `partial` for their zone
    # alone before any name was checked, pass the validation report and
    # list their names (+1 left as the source has it, +1 several).
    # And from (0, 0, 0, 0, 5, 4): OS10 reads and writes the time zone
    # now, and onto it the job of the CRS310 script passes the
    # validation report and lists its names (+1 several).
    # And from (0, 0, 0, 0, 5, 5): AOS-CX reads and writes the time
    # zone now, and onto it the same job passes the validation report
    # and lists its names (+1 several).
    # And from (0, 0, 0, 0, 5, 6): IOS XR reads and writes the time
    # zone now, and onto it the same job passes the validation report
    # and lists its names (+1 several).
    # And from (0, 0, 0, 0, 5, 7): onto FortiOS and OPNsense one export's
    # VLANs are on a port its config does not tag them on, and the two
    # jobs are `partial` for the row that names it before a name is
    # checked (-2 several).
    # And from (0, 0, 0, 0, 5, 5, 0): two exports have rules in `/ip
    # firewall filter`, and their jobs are `partial` for the filters they
    # lose before a name is checked (-5 left as the source has it).
    "mikrotik_routeros": (0, 0, 0, 0, 0, 5, 0),
    # From (4, 0, 0, 0, 23, 1): a VLAN device on a port is a
    # sub-interface of it, so the supergate capture's five devices on
    # `ixl0` are `TenGigE0/0/0/0.10` and the like onto IOS-XR, and
    # `vif 10` under `eth0` onto VyOS, where each was a name the
    # target had none for.  Onto IOS-XR the job lists `igc0` alone
    # (-1 several, +1 left); onto VyOS it had been `partial` for its
    # VLANs, the validation report passes it now, and `igc0`, left as
    # the source has it, holds it (+1 left).
    # And from (4, 0, 0, 0, 25, 0): AOS-CX, OS10 and EOS count a port
    # from 1, and port 0 is written as port 1 there (`igb0` is
    # `1/1/1`, `ethernet1/1/1`, `Ethernet1`), beside port 1 (+5).
    # And from (9, 0, 0, 0, 25, 0): RouterOS counts a port from 1, and
    # a port 0 is written as port 1 there (`igb0` is `ether1`): the one
    # job onto RouterOS that was `completed` lists it beside port 1
    # (+1).
    # And from (10, 0, 0, 0, 25, 0): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 2
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+2 a name
    # left as the source has it).
    # And from (10, 0, 0, 0, 27, 0): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-4 left as the source
    # has it: onto EOS, IOS-XE CLI, FortiOS and Junos).
    # And from (10, 0, 0, 0, 23, 0): AOS-S reads and writes the domain and the syslog
    # servers now, and onto it two jobs that were `partial` for those alone
    # before any name was checked pass the validation report and
    # list their names (+2 a name left as the source has it).
    # And from (10, 0, 0, 0, 25, 0): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-27).
    # And from (8, 0, 0, 0, 0, 0): a job whose target writes a review line for a
    # record it leaves out, or writes otherwise, is `partial` for that
    # before a name is checked (-2).
    # And from (6, 0, 0, 0, 0, 0): AOS-S writes a DHCP client in a VLAN
    # or in oobm, and a review line for one on a port; onto AOS-S the
    # service test config, whose WAN port is a client, is `partial`
    # for that line before a name is checked (-1).
    # And from (5, 0, 0, 0, 0, 0, 0): EOS has no DHCPv6 client, and the
    # same config's WAN port is one: onto EOS it is a review line now,
    # which holds the job before a name is checked (-1).
    # And from (4, 0, 0, 0, 0, 0, 0): onto AOS-CX, OS10 and RouterOS a row
    # names the DHCPv6 client of the same config's WAN port, and holds
    # the job before a name is checked (-3).
    # And from (1, 0, 0, 0, 0, 0, 0): OS10 is written that client, so
    # onto it the job is held for its names again (+1).
    # Each input is read without its `<filter>` (`without_filter_rules`).
    "opnsense": (2, 0, 0, 0, 0, 0, 0),
    # From (17, 0, 0, 0, 0, 0): EOS counts a port from 1, and `eth0`
    # is written `Ethernet1` there, as `eth1` is: two ports on one name
    # (+9).  Onto AOS-CX and OS10 the same pair is on one name, in jobs
    # that were `partial` already.
    # And from (26, 0, 0, 0, 0, 0): RouterOS counts a port from 1, and
    # `eth0` is written `ether1` there, as `eth1` is (+8).
    # And from (34, 0, 0, 0, 0, 0): OS10 reads and writes the domain,
    # the resolvers and the NTP and syslog servers now, and onto it 9
    # jobs that were `partial` for those alone before any name was
    # checked pass the validation report and list their names (+9 a name
    # shared with a hardware port).
    # And from (43, 0, 0, 0, 0, 0): a job whose target leaves a record out is
    # `partial` for that before a name is checked (-5 a name shared with
    # a hardware port: onto EOS, AOS-S, OS10, FortiOS and RouterOS).
    # And from (38, 0, 0, 0, 0, 0): AOS-S takes a time server by its
    # address only (`sntp server priority <1-3> <ip-addr>`), and the
    # VyOS captures name theirs by host name: onto AOS-S each job is
    # `partial` for that before a name is checked, under a review line
    # (-7 a name shared with a hardware port).
    # And from (31, 0, 0, 0, 0, 0): a job whose target refuses a credential
    # (a password, an SNMPv3 key, a RADIUS secret) is `partial` for
    # that before a name is checked (-15).
    # And from (16, 0, 0, 0, 0, 0): VyOS reads the time zone, and a
    # target that does not write one declares `/system/timezone`
    # unsupported: onto EOS and OS10 the job of a capture that states a
    # zone is `partial` for that before a name is checked (-2 a name
    # shared with a hardware port).
    # And from (14, 0, 0, 0, 0, 0): EOS reads and writes the time zone
    # now, and onto it the job of one input, `partial` for its zone
    # alone before any name was checked, passes the validation report
    # and lists its names (+1 a name shared with a hardware port).
    # And from (15, 0, 0, 0, 0, 0): OS10 reads and writes the time zone
    # now, and onto it the same job passes the validation report and
    # lists its names (+1 a name shared with a hardware port).
    # And from (16, 0, 0, 0, 0, 0, 0): one input has rules in `firewall
    # ipv4 forward filter`, and its jobs are `partial` for the filters
    # they lose before a name is checked (-2).
    "vyos": (14, 0, 0, 0, 0, 0, 0),
}

#: Names the translator left as the source config has them that a
#: job does NOT list, because they are the target's own as they
#: stand: counted over every job (jobs x names), by source codec and
#: target codec.  Every name of IOS-XE between its two codecs.  (Up
#: to 0.8.2 an AOS-S VLAN's interface, ``Vlan<id>``, stood on the
#: four targets that call it that, 22 times on each; its classifier reads
#: it now, and the translator moves it to each target's own name.)
#: A number that moves, or a pair that appears, is
#: a name that left the list: read the output line it is on before
#: changing this table.
_STANDS: dict[str, dict[str, int]] = {
    # 18, from 19: `ethernet` of batfish_cisco_interface.txt was one
    # of them while `interface ethernet 1/11` was read as that word.
    # Read as `ethernet1/11` and `ethernet1/12` the two are ports the
    # classifier reads, and are renamed (`FastEthernet1/11`) between
    # the two codecs as every `Ethernet<slot>/<port>` already is.
    # 17, from 18: `Null0`, of the committed input with an empty
    # `interface Null0` stanza, was `<name>Null0</name>` in the
    # NETCONF output.  The null interface is no interface of the tree
    # now, and the device has it whatever its config says.
    # 23, from 17: the six names the batfish route capture's routes go
    # out of, which it has no stanza for, are read now that a name the
    # config only refers to is.  Between the two codecs of IOS-XE each
    # is the platform's own; the NETCONF output has no line with any of
    # them, that codec rendering no static route.
    "cisco_iosxe_cli": {"cisco_iosxe": 23},
}


def _reason(job: MigrationJob) -> int:
    """The column of :data:`_MOVES` a job that lists names counts in."""
    hardware = set(job.source_ports)
    kinds: list[int] = []
    if job.fused_ports:
        with_a_port = any(hardware.intersection(names) for names in job.fused_ports.values())
        kinds.append(0 if with_a_port else 1)
    if hardware.intersection(job.unresolved_ports):
        kinds.append(2)
    if set(job.unresolved_ports) - hardware:
        kinds.append(3)
    if job.untranslated_ports:
        kinds.append(4)
    if job.unbound_ports:
        kinds.append(6)
    return kinds[0] if len(kinds) == 1 else 5


def _a_port_is_among(job: MigrationJob) -> bool:
    """A hardware port is among what *job* lists: what a pair of
    declared devices would have something to decide about.  Not
    two sub-interfaces of one port on one name (onto VyOS, two units
    with one tag): each goes where its port goes, and a pairing
    sends both to one port."""
    hardware = set(job.source_ports)
    listed = [*job.unresolved_ports, *job.untranslated_ports]
    for names in job.fused_ports.values():
        on = [re.sub(r"\.[0-9]+$", "", name) for name in names]
        if len(set(on)) == len(on):
            listed.extend(names)
    return bool(hardware.intersection(listed))


#: Names that are no hardware port and came out as one, by source and
#: target.  All ten are FALSE ALARMS: an OPNsense VLAN that follows its
#: parent port is right on ``<port>.<vlan>``.  This empties when the
#: check leaves out a VLAN interface that is on its parent's port.
_ON_A_PORTS_NAME: dict[str, dict[str, dict[str, str]]] = {
    "opnsense": {
        target: {f"vlan0.{vlan}": f"{port}.{vlan}" for vlan in (10, 11, 20, 100, 150)}
        for target, port in (("juniper_junos", "xe-0/0/0"), ("vyos", "eth0"))
    },
}

#: Source codecs no committed input of which makes a `completed` job
#: onto any public codec, so that the read-back below has nothing of
#: theirs to read, with the reason.  Compared for equality: a job of
#: such a source that is `completed` again fails until it is taken out.
_NONE_COMPLETED = {
    "fortigate_cli": (
        "onto FortiOS itself an input with a tunnel interface is `partial` "
        "for the review line beside it (FortiOS makes the interface from a "
        "VPN entry the output does not have), and every other job is "
        "`partial` for another reason"
    ),
}


class TestEveryCommittedCapture:
    def test_every_source_codec_is_pinned(self) -> None:
        """So that a codec's captures cannot go unread."""
        assert set(_MOVES) == set(CAPTURES)
        assert set(_NONE_COMPLETED) <= set(_MOVES)

    def test_the_totals(self) -> None:
        """What the documents say moved, kept true by the table."""
        by_reason = [sum(row[i] for row in _MOVES.values()) for i in range(7)]
        # From [41, 0, 36, 2, 22, 16, 0] and 117: -2 at index 2, the OS10
        # row (its two azsupport TOR jobs onto NX-OS, held by their HSRP
        # lines).  And back, +2 at index 2: those groups are written in
        # NX-OS's vrrpv3 form, and the jobs are held by their names alone.
        # And from [41, 0, 36, 2, 22, 16, 0] and 117: +2 at index 0 and +1
        # at index 4, three jobs onto OS10 that wrote a Cisco type 5 or 10
        # account they had left out, and are held by their names alone.
        # And from [43, 0, 36, 2, 23, 16, 0] and 120: -3 at index 5, the
        # IOS-XE CLI jobs held by a port that borrows its address.
        # And from [43, 0, 36, 2, 23, 13, 0] and 117: -4 at index 0 and -1
        # at index 5, five jobs held by a client the target does not write.
        # And from [39, 0, 36, 2, 23, 12, 0] and 112: -5 at index 2, five
        # OS10 jobs held the same way, now that their IPv6 client is read.
        # And from [39, 0, 31, 2, 23, 12, 0] and 107: +1 at index 0, the
        # job of an OPNsense config onto OS10, which is written the client.
        # And from [40, 0, 31, 2, 23, 12, 0] and 108: +1 at index 5, the job
        # of an EOS config onto IOS-XR, which is written the client.
        # And from [40, 0, 31, 2, 23, 13, 0] and 109: -1 at index 0, the job
        # of a Junos config onto OS10, held for its management port's VRF.
        # And from [39, 0, 31, 2, 23, 13, 0] and 108: -1 at index 5, the job
        # of a Junos config onto IOS-XE CLI, held for its RADIUS servers.
        # And from [39, 0, 31, 2, 23, 12, 0], with the sum as it was: a
        # Junos `vme` is no name left as the source has it (its row above).
        # And from [40, 1, 31, 2, 23, 10, 0] and 107: -1 at index 2 and -2
        # at index 5, three jobs onto FortiOS and OPNsense held for a VLAN
        # on a port the source does not tag it on.
        # And from [40, 1, 30, 2, 23, 8, 0] and 104: -8 at index 4, eight
        # IOS-XE CLI jobs held for static routes that are left out.
        # And from [40, 1, 30, 2, 15, 8, 0] and 96: -2 at index 0, -1 at
        # index 2 and -5 at index 4, eight jobs of VyOS, OS10 and RouterOS
        # inputs held for a filter in force.
        assert by_reason == [38, 1, 29, 2, 10, 8, 0]
        assert sum(by_reason) == 88
        assert sum(sum(row.values()) for row in _STANDS.values()) == 23

    @pytest.mark.parametrize("codec_name", sorted(_MOVES))
    def test_what_moves_and_what_is_read_back(self, codec_name: str) -> None:
        source = get_codec(codec_name)
        moved = [0, 0, 0, 0, 0, 0, 0]
        stands: Counter[str] = Counter()
        landed: dict[str, dict[str, str]] = {}
        still_completed = 0
        asked = _READ_BACKS["asked"]
        for path in CAPTURES[codec_name]:
            text = path.read_text(encoding="utf-8", errors="replace")
            if codec_name == "mikrotik_routeros":
                text = without_bridge_ports(text)
            if codec_name == "opnsense":
                text = without_filter_rules(text)
            tree = source.parse(text)
            every = collect_port_names(tree)
            hardware = collect_hardware_port_names(tree, classify=source.classify_port_name)
            for target_name in list_public_codecs():
                target = get_codec(target_name)
                where = f"{path.parent.name}/{path.name} -> {target_name}"
                before = run_plan_with_overrides(source, target, text, port_rename_map={})
                job = run_plan_with_checked_names(source, target, text, port_rename_map={})
                # Nothing but the status, its sentence and the fields
                # -- and what went with a name dropped, said last.
                assert _rest(job, checked=True) == _rest(before), where
                assert job.rendered == before.rendered, where
                said = bool(
                    job.fused_ports or job.unresolved_ports or job.untranslated_ports
                    or job.unbound_ports
                )
                if codec_name == target_name:
                    # One codec on both sides and no entry: no name is
                    # classified, moved or dropped, and nothing is listed.
                    assert not said and job.status == before.status, where
                if before.status == COMPLETED:
                    assert job.status == (PARTIAL if said else COMPLETED), where
                else:
                    # No job moves the other way, and none to or from failed.
                    assert job.status == before.status, where
                if said:
                    assert job.rendered is not None, where
                    assert NOT_SETTLED in job.error, where
                    if before.error:
                        assert job.error.startswith(before.error + " " + NOT_SETTLED), where
                    # A pair of devices is offered where it would have
                    # a hardware port to decide, and nowhere else.
                    ours = job.error.partition(NOT_SETTLED)[2]
                    assert ("both devices" in ours) is _a_port_is_among(job), where
                else:
                    assert job.error == before.error, where
                # A name the translator left is listed, or is the
                # target's own as it stands -- whatever the status,
                # and by the oracle's own reading of the output.
                left = _left_by_the_translator(tree, job)
                assert set(job.untranslated_ports) <= set(left), where
                for name in left:
                    if name not in job.untranslated_ports:
                        assert _right_as_it_stands(
                            name, tree, source, target, job.rendered,
                        ), f"{where}: {name}"
                        stands[target_name] += 1
                # A loopback, a VLAN or another name that is no port, on
                # a name that reads as one: the check the job makes with
                # two devices declared, asked here of every input.
                if codec_name != target_name and (on_a_port := (
                    migration_pipeline._unlisted_landings(
                        every, hardware, {}, job, source, target, [], True,
                    )
                )):
                    landed.setdefault(target_name, {}).update(on_a_port)
                if job.status == COMPLETED:
                    still_completed += 1
                    assert read_back(source, target, text, job, {}) == [], where
                if before.status == COMPLETED and said:
                    moved[_reason(job)] += 1
        assert tuple(moved) == _MOVES[codec_name]
        assert dict(stands) == _STANDS.get(codec_name, {})
        assert landed == _ON_A_PORTS_NAME.get(codec_name, {})
        # Every job still called completed was read back, and there
        # are some: a loop that reads none back passes every line above.
        # A source none of whose jobs is completed is named, with why.
        assert (still_completed > 0) is (codec_name not in _NONE_COMPLETED)
        assert _READ_BACKS["asked"] - asked == still_completed
