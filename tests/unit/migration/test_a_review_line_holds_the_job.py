"""A review line a renderer writes for a loss holds the job ``partial``,
and the job says it.

A renderer writes a ``review:`` line where it leaves a record out, or
writes it otherwise than the tree holds it, for a reason of the
target's own: a VRRP group of a protocol the target does not run, a
VLAN FortiOS can give no parent, a trunk of every VLAN on OS10, an
SNMP trap host with no community to send its traps with.  The
validation report is made from the tree before the renderer decides,
so it listed none of these, and a job whose only loss was such a line
said ``completed``.  Each such line is made through
:func:`netcanon.migration._said.review`, which adds a warning of the
job that restates it (``Review: <where> -- <why>.``), and the job is
``partial``.

Every line of an output that says ``review`` is one of:

* a line a warning restates: the job is ``partial``, and each such
  warning has its line;
* a DOUBT, which writes what the source holds and asks for a check on
  the device: no warning restates it, and it does not hold the job;
* a line a target says through another channel (a credential, an
  account, a DHCP pool, a bond, the AOS-S management plane and VLAN
  interfaces, a name two source names collide on): the job is
  ``partial``.

The words of the last two are typed here, from what each line says.  A
line that is none of them fails: a renderer that writes a line for a
loss and does not say it.

The guard reads the output and the job, and asks the renderer nothing.
It reads every committed input onto every public codec with no port
map, and synthetic trees that reach the lines no input reaches.  Where
the warnings are made it records which call made each, so that every
call of ``review`` or ``review_line`` in the product -- found by
reading the source -- is reached by one of them.  The lines of
:mod:`netcanon.migration._one_value` are held by their own guard,
``test_a_value_said_holds_the_job.py``, which builds a tree for each.
"""
from __future__ import annotations

import ast
import functools
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest

from netcanon.migration import _said
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.models.migration import MigrationJobStatus
from netcanon.services import migration_pipeline
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names
from tests.unit.migration.test_a_custom_role_is_said import DEFINES as _ROLES_DEFINED_BY
from tests.unit.migration.test_a_custom_role_is_said import FORMS as _ROLE_FORMS

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "tests" / "fixtures"
PUBLIC = list_public_codecs()
_NOT_A_CAPTURE = {".md", ".json", ".yaml", ".yml", ".py"}
PARTIAL = MigrationJobStatus.partial

#: The words of a review line that writes what the source holds and
#: asks for a check on the device, or says what to do when it is edited
#: there: no warning restates it, and it does not hold the job.
_DOUBTS = (
    # A VLAN device name OPNsense runs as written and whose form
    # refuses it when the VLAN is saved again.
    "OPNsense's VLAN form refuses the device name",
    # A value written as it stands where no page says its place reads
    # to the end of the line (``_one_value``); and a second host line
    # for one address, sent another community, where no page says
    # whether it adds a receiver (EOS, NX-OS, OS10).  Also the AOS-CX
    # line that closes the built-in community, which a release before
    # 10.10 refuses.
    "check it on the device",
    # A trunk's untagged VLAN, written as the tree holds it, where the
    # vendor's pages disagree on what the switch does with it (OS10)
    # or the line says what it does (AOS-S).  Not the IOS-XE or NX-OS
    # trunk that carries no VLAN untagged: that output cannot say so,
    # and the line is a loss.
    "Dell's pages disagree",
    "so no untagged line is written for this port",
    # A Junos unit with no tag beside tagged ones.
    "not established that a unit with no tag commits there",
    # A Junos family MTU and the media MTU it needs.
    "needs a media MTU on",
    # An IOS-XE DHCP pool in a VRF.
    "check that this release takes the vrf form",
    # An OPNsense zone whose maximum lease is its lease, which the
    # zone's page refuses when the zone is saved again.
    "OPNsense's DHCP page will not save a maximum lease time",
)

#: The words of a review line a target says through another channel --
#: ``render_warnings``, the validation report, the check of the names
#: two source names share: the job is ``partial``.
_SAID_ELSEWHERE = (
    # A credential the target cannot carry, and an account.
    "hash from source vendor cannot be re-used on",
    "no password for this account",
    "checks its login",
    "USM key",
    "shared secret",
    "below an administrator",
    "the source holds this password as typed",
    "a hashed password line",
    "AOS-S keeps one manager account",
    # A DHCP pool.
    "the source states no range for",
    "the source serves this pool on",
    "the source serves this subnet on",
    "names no interface",
    "is not written: EOS states a domain",
    # A bond the target makes no aggregate of.
    "is a bond in the source that needs no aggregate",
    # The AOS-S management plane, VLAN interfaces and loopbacks.
    "a time server of the source",
    "a syslog server of the source",
    "a DNS resolver of the source",
    "is a unit of",
    "stands for VLAN",
    "matches two",
    "is disabled, and an AOS-S VLAN cannot be",
    "which the config also has as a VLAN",
    "an AOS-S loopback",
    # An address AOS-CX takes on no port that has sub-interfaces.
    "beside its sub-interfaces",
    # A name two source names share.
    "collides — kept first occurrence",
    "duplicate dropped -- review source names for unique mapping",
    # A port FortiOS puts VLANs on that the source does not tag them on: a
    # row of the job names the port and the VLANs.
    "choose the port that goes to the switch",
    # A RouterOS tunnel written with no destination: one the tree
    # states that the line cannot hold is a review line of its own.
    "tunnel endpoint placeholder",
)


def _flat(text: str) -> str:
    """*text* with no white space: a comment form can space a marker
    (an XML comment holds no ``--``, a VyOS one no ``*/``)."""
    return re.sub(r"\s+", "", text)


def _why(warning: str) -> str:
    """The words a ``Review:`` warning restates, after its place."""
    body = warning.removeprefix("Review: ").removesuffix(".")
    return body.split(" -- ", 1)[1] if " -- " in body else body


def _problems(job: Any) -> list[str]:
    """What is wrong between the review lines of *job*'s output and its
    warnings and status, a sentence each."""
    lines = [line.strip() for line in (job.rendered or "").splitlines() if "review" in line]
    warnings = [w for w in job.warnings if w.startswith("Review: ")]
    whys = [_flat(_why(w)) for w in warnings]
    used = [False] * len(warnings)
    held = job.status is PARTIAL
    problems: list[str] = []
    for line in lines:
        flat = _flat(line)
        said = next((n for n, why in enumerate(whys) if not used[n] and why in flat), None)
        if said is not None:
            used[said] = True
        if any(words in line for words in _DOUBTS):
            if said is not None:
                problems.append(f"a doubt said as a loss: {line[:100]}")
        elif said is not None:
            if not held:
                problems.append(f"a line said, in a job {job.status.value}: {line[:100]}")
        elif any(words in line for words in _SAID_ELSEWHERE):
            if not held:
                problems.append(f"a line said elsewhere, in a job {job.status.value}: {line[:100]}")
        else:
            problems.append(f"a review line no warning restates: {line[:100]}")
    problems += [
        f"a warning with no line: {warnings[n][:100]}"
        for n in range(len(warnings)) if not used[n]
    ]
    return problems


# ---------------------------------------------------------------------------
# Where the warnings are made
# ---------------------------------------------------------------------------


def _relative(filename: str) -> str:
    return Path(filename).resolve().relative_to(ROOT).as_posix()


class _Recorder(list):
    """The warnings of a render, and for each the call that made it:
    the first frame outside ``_said.py`` (``review_line`` calls
    ``review``)."""

    def __init__(self, reached: Counter[tuple[str, int]]) -> None:
        super().__init__()
        self._reached = reached

    def append(self, item: str) -> None:
        frame = sys._getframe(1)
        while frame is not None and Path(frame.f_code.co_filename).name == "_said.py":
            frame = frame.f_back
        assert frame is not None
        self._reached[(_relative(frame.f_code.co_filename), frame.f_lineno)] += 1
        super().append(item)


@contextmanager
def _recording(reached: Counter[tuple[str, int]]) -> Iterator[None]:
    """Every job run in the block records, in *reached*, which call
    made each of its warnings."""

    @contextmanager
    def said_while_rendering() -> Iterator[list[str]]:
        said = _Recorder(reached)
        token = _said._SAID.set(said)
        try:
            yield said
        finally:
            _said._SAID.reset(token)

    with mock.patch.object(migration_pipeline, "said_while_rendering", said_while_rendering):
        yield


def _sites() -> set[tuple[str, int]]:
    """Every call of ``review`` or ``review_line`` in the product, and
    of ``with_what_was_left_out``, which writes the line of what the
    port translator left out, by file and line, read from the source:
    a call of a name a module imports from ``_said``, under whatever
    name it imports it."""
    found: set[tuple[str, int]] = set()
    for path in sorted((ROOT / "netcanon").rglob("*.py")):
        if path.name == "_said.py":
            continue
        module = ast.parse(path.read_text(encoding="utf-8"))
        names = {
            alias.asname or alias.name
            for node in ast.walk(module)
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("_said")
            for alias in node.names
            if alias.name in ("review", "review_line", "with_what_was_left_out")
        }
        found |= {
            (_relative(str(path)), node.lineno)
            for node in ast.walk(module)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name) and node.func.id in names
        }
    return found


# ---------------------------------------------------------------------------
# What is read
# ---------------------------------------------------------------------------


def _captures() -> list[tuple[str, Path]]:
    """(codec, path) for every committed input of a public codec."""
    found: list[tuple[str, Path]] = []
    for root in ("real", "synthetic", "iosxe", "opnsense"):
        for path in sorted(p for p in (FIXTURES / root).rglob("*") if p.is_file()):
            if path.suffix.lower() in _NOT_A_CAPTURE:
                continue
            parts = path.relative_to(FIXTURES).parts
            label = parts[1] if root in ("real", "synthetic") else {"iosxe": "cisco_iosxe"}.get(root, root)
            codec = DIR_TO_CODEC_NAME.get(label, label)
            if label == "cisco_iosxe" and path.suffix.lower() == ".xml":
                codec = "cisco_iosxe"
            if codec in PUBLIC:
                found.append((codec, path))
    return found


def _address(ip: str, length: int) -> CanonicalIPv4Address:
    return CanonicalIPv4Address(ip=ip, prefix_length=length)


def _each_kind() -> CanonicalIntent:
    """A tree that reaches the review lines no committed input reaches:
    a VRRP group with two addresses, three tracked interfaces (one of
    them a name of two words, which no IOS-XE track object takes, and
    one tracked by a decrement of 255, past what Junos and EOS take)
    and an authentication that names no scheme; HSRP groups (one with a key no
    target takes as typed and a description, one with nothing at all);
    an EoIP tunnel and a tunnel of no kind, which a target that takes
    a tunnel with no mode line for GRE, or writes one as GRE, says;
    a DHCPv6 client of OPNsense's own (``track6``) on a
    port and on a unit; a trunk that allows no VLAN; ports a VLAN names
    (one routed); routed sub-interfaces whose names give no port, one
    of them riding on a port the output does not have, and one whose
    unit is not its tag; a VLAN named as another's id; a static route
    of distance 255; resolvers past three and one that is not an
    address; a time server that is the unspecified address; and a
    domain that is not a domain name."""
    return CanonicalIntent(
        hostname="s1",
        interfaces=[
            CanonicalInterface(
                name="Vlan10", ipv4_addresses=[_address("192.0.2.3", 26)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=1, virtual_ips=["192.0.2.1", "192.0.2.2"],
                    authentication="zzblob",
                    track_interfaces=["Ethernet3", "Ethernet4", "uplink port"],
                    track_decrements={"Ethernet3": 255},
                    mode="vrrp",
                )],
            ),
            CanonicalInterface(
                name="Ethernet2", ipv4_addresses=[_address("192.0.2.66", 26)],
                dhcp_client_v6="track6",
                vrrp_groups=[
                    CanonicalVRRPGroup(
                        group_id=2, virtual_ips=["192.0.2.65"], authentication="sha:zz",
                        description="first", mode="hsrp",
                    ),
                    CanonicalVRRPGroup(group_id=3, mode="hsrp", preempt=False),
                ],
            ),
            CanonicalInterface(
                name="Tunnel1", tunnel_type="eoip", interface_type="ianaift:tunnel",
                ipv4_addresses=[_address("192.0.2.129", 30)],
            ),
            CanonicalInterface(
                name="Tunnel2", interface_type="ianaift:tunnel",
                ipv4_addresses=[_address("192.0.2.137", 30)],
            ),
            CanonicalInterface(name="Ethernet5", switchport_mode="trunk", trunk_allowed_vlans=[]),
            CanonicalInterface(name="1/1/5", switchport_mode="trunk", trunk_allowed_vlans=[]),
            CanonicalInterface(name="igb3"),
            CanonicalInterface(name="igb4"),
            CanonicalInterface(name="igb5", switchport_mode="routed"),
            CanonicalInterface(
                name="subA", dot1q_vlan=200, ipv4_addresses=[_address("192.0.2.133", 30)],
            ),
            CanonicalInterface(
                name="subB", dot1q_vlan=300, vlan_parent="zzport9",
                ipv4_addresses=[_address("192.0.2.137", 30)],
            ),
            CanonicalInterface(
                name="eth1.100", dot1q_vlan=201, dhcp_client_v6="track6",
                ipv4_addresses=[_address("192.0.2.141", 30)],
            ),
        ],
        vlans=[
            CanonicalVlan(id=1, untagged_ports=["igb4"]),
            CanonicalVlan(id=10, name="ten", tagged_ports=["igb3", "igb5"]),
            CanonicalVlan(id=30, name="31"),
        ],
        static_routes=[
            CanonicalStaticRoute(destination="198.51.100.0/24", gateway="192.0.2.70", metric=255),
        ],
        dns_servers=["192.0.2.53", "resolver.invalid", "198.51.100.53", "203.0.113.53", "192.0.2.54"],
        ntp_servers=["0.0.0.0"],
        domain="lab_example.net",
    )


def _a_vlan_alone() -> CanonicalIntent:
    """A VLAN and no interface: nothing of the output can carry it."""
    return CanonicalIntent(hostname="s2", vlans=[CanonicalVlan(id=10, name="ten")])


def _a_trap_host_alone() -> CanonicalIntent:
    """A trap host and no community to send its traps with: no target
    is given one."""
    return CanonicalIntent(
        hostname="s3", snmp=CanonicalSNMP(trap_hosts=["192.0.2.20"]),
    )


def _a_trap_host_by_its_name() -> CanonicalIntent:
    """A trap host named by a DNS name, with a community: VyOS takes an
    address for a trap target, and no committed input names a host so."""
    return CanonicalIntent(
        hostname="s5",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community="fakeCommA")],
            trap_hosts=["traps.example.net"],
        ),
    )


def _trap_hosts_of_their_own() -> CanonicalIntent:
    """Trap hosts sent the first community, another of the device's, and
    one the device does not have, and an address sent two: a target
    with one community for every trap host (RouterOS, OPNsense) cannot
    send the second its own, nor a VyOS trap target or an IOS-XE host
    line one address two, and no committed input sends two hosts two
    communities onto those."""
    return CanonicalIntent(
        hostname="s6",
        snmp=CanonicalSNMP(
            communities=[
                CanonicalSNMPCommunity(community="fakeCommA"),
                CanonicalSNMPCommunity(community="fakeCommB"),
            ],
            trap_hosts=[
                CanonicalSNMPTrapHost(address="192.0.2.21"),
                CanonicalSNMPTrapHost(address="192.0.2.22", community="fakeCommB"),
                CanonicalSNMPTrapHost(address="192.0.2.23", community="fakeTrapOnly"),
                CanonicalSNMPTrapHost(address="192.0.2.21", community="fakeCommB"),
            ],
        ),
    )


def _a_switched_port_with_an_address() -> CanonicalIntent:
    """A port that switches and holds an address, under a name AOS-CX
    reads as a port: two committed inputs have such an interface, and
    only an entry of the port map gives it such a name."""
    return CanonicalIntent(
        hostname="s4",
        interfaces=[
            CanonicalInterface(
                name="1/1/6", switchport_mode="access", access_vlan=10,
                ipv4_addresses=[_address("192.0.2.150", 30)],
            ),
        ],
        vlans=[CanonicalVlan(id=10, name="ten", untagged_ports=["1/1/6"])],
    )


def _ipv6_clients() -> CanonicalIntent:
    """A VLAN interface and a port that take an IPv6 address from the
    network and state a global one too: OS10 and AOS-S are written the
    address, and a line that asks for a choice.  And a port that listens
    to a router alone: on OS10 its line sets the port to host mode.  And
    a management port that is shut down, which AOS-S has in service, with
    a client and an address, neither of which AOS-S is written."""
    static = CanonicalIPv6Address(ip="2001:db8:20::1", prefix_length=64)
    return CanonicalIntent(
        hostname="s60",
        interfaces=[
            CanonicalInterface(
                name="Vlan20", interface_type="l3ipvlan", dhcp_client_v6="dhcp6",
                ipv6_addresses=[static],
            ),
            CanonicalInterface(
                name="1/1/7", dhcp_client_v6="slaac", ipv6_addresses=[static],
            ),
            CanonicalInterface(name="1/1/8", dhcp_client_v6="slaac"),
            CanonicalInterface(
                name="oobm", enabled=False, dhcp_client_v6="dhcp6", ipv6_addresses=[static],
            ),
        ],
        vlans=[CanonicalVlan(id=20, name="twenty")],
    )


def _an_interface_in_two_vrfs() -> CanonicalIntent:
    """A VLAN interface whose two stanzas state a VRF each: NX-OS is
    written none of them."""
    return CanonicalIntent(
        hostname="s61",
        interfaces=[
            CanonicalInterface(
                name="Vlan20", interface_type="l3ipvlan", vrf="RED",
                ipv4_addresses=[CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24)],
            ),
            CanonicalInterface(name="Vlan20", interface_type="l3ipvlan", vrf="BLUE"),
        ],
        vlans=[CanonicalVlan(id=20, name="twenty")],
    )


def _a_sub_interface_of_a_switched_port() -> CanonicalIntent:
    """A trunk that has a routed sub-interface as well, as Junos can
    state of one port: a port of EOS and of NX-OS is one of the two."""
    return CanonicalIntent(
        hostname="s31",
        interfaces=[
            CanonicalInterface(
                name="Ethernet1/1", switchport_mode="trunk", trunk_allowed_vlans=[10],
            ),
            CanonicalInterface(
                name="Ethernet1/1.100", dot1q_vlan=100,
                ipv4_addresses=[_address("192.0.2.1", 24)],
            ),
        ],
        vlans=[CanonicalVlan(id=10, name="ten", tagged_ports=["Ethernet1/1"])],
    )


def _ports_in_modes_a_target_writes_no_line_for() -> CanonicalIntent:
    """A Q-in-Q port and a port that negotiates whether it is a trunk:
    a target that has no such mode writes a review line for each
    (``mode_not_written_review``).  No committed input has either."""
    return CanonicalIntent(
        hostname="s5",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet1/0/5", switchport_mode="dot1q-tunnel",
                access_vlan=100,
            ),
            CanonicalInterface(
                name="GigabitEthernet1/0/6", switchport_mode="dynamic auto",
                access_vlan=10,
            ),
        ],
        vlans=[CanonicalVlan(id=10, name="ten"), CanonicalVlan(id=100, name="outer")],
    )


def _a_routed_port_with_no_address() -> CanonicalIntent:
    """A port in no VLAN, under a name AOS-S reads as a port: AOS-S has
    no form for that."""
    port = CanonicalInterface(name="5", enabled=True)
    port._no_switchport = True
    return CanonicalIntent(hostname="s32", interfaces=[port])


def _a_v3_user_of_protocols_a_target_lacks() -> CanonicalIntent:
    """An SNMPv3 user of SHA-224 and 3DES whose keys are passphrases:
    RouterOS, OS10 and AOS-S have neither protocol, AOS-CX, FortiOS and
    NX-OS have no 3DES, IOS-XE has no SHA-224, and no committed input
    sends such a user onto any of them.  And a user of SHA-1 and AES-192,
    which Junos has not."""
    return CanonicalIntent(
        hostname="s7",
        snmp=CanonicalSNMP(v3_users=[
            CanonicalSNMPv3User(
                name="fakeV3User",
                auth_protocol="sha224", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="3des", priv_passphrase="fakePrivPass", priv_kind="plaintext",
            ),
            CanonicalSNMPv3User(
                name="fakeV3Aes192",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="aes192", priv_passphrase="fakePrivPass", priv_kind="plaintext",
            ),
        ]),
    )


def _v3_users_not_whole() -> CanonicalIntent:
    """SNMPv3 users AOS-CX cannot write whole: one with no
    authentication, one with a privacy protocol and no key for it, and
    one with a privacy key and no protocol.  No committed input sends
    such a user onto AOS-CX."""
    return CanonicalIntent(
        hostname="s8",
        snmp=CanonicalSNMP(v3_users=[
            CanonicalSNMPv3User(name="fakeNoAuth"),
            CanonicalSNMPv3User(
                name="fakeNoPrivKey",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="aes",
            ),
            CanonicalSNMPv3User(
                name="fakeNoPrivProto",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_passphrase="fakePrivPass", priv_kind="plaintext",
            ),
        ]),
    )


def _a_v3_user_in_a_group_named_as_a_role() -> CanonicalIntent:
    """An SNMPv3 user in a group named as a role NX-OS has built in,
    whose grant the source does not state: NX-OS would give the user
    the role's access, and says the user in its place; the others write
    it into a group the output does not declare, and say so.  No
    committed input sends such a user onto NX-OS."""
    return CanonicalIntent(
        hostname="s12",
        snmp=CanonicalSNMP(v3_users=[CanonicalSNMPv3User(
            name="fakeRoleUser", group="network-admin",
            auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol="aes", priv_passphrase="fakePrivPass", priv_kind="plaintext",
        )]),
    )


def _a_v3_group_of_two_grants() -> CanonicalIntent:
    """Two SNMPv3 users of one group whose grants differ: one at the
    privacy level that reads and writes, and one at the authentication
    level whose grant the source does not state.  The group is declared
    at no level the second meets, so the first meets no entry of it
    where groups are keyed by level, and says so (VyOS writes no user
    without privacy, and says each in its place).  No committed input
    holds a group whose users' grants differ."""
    return CanonicalIntent(
        hostname="s13",
        snmp=CanonicalSNMP(v3_users=[
            CanonicalSNMPv3User(
                name="fakeWriter", group="fakeShared", group_access="read-write",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="aes", priv_passphrase="fakePrivPass", priv_kind="plaintext",
            ),
            CanonicalSNMPv3User(
                name="fakeUnstated", group="fakeShared",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            ),
            CanonicalSNMPv3User(
                name="fakeAuthWriter", group="fakeShared", group_access="read-write",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            ),
        ]),
    )


def _v3_trap_hosts() -> CanonicalIntent:
    """Trap hosts sent SNMPv3 notifications: one as a user the tree
    holds, and one as a user it does not, which no target writes; no
    committed input names a user a host is sent as that it states
    nowhere.  And two more of the user the tree holds, which a target
    that sends a user's notifications at the user's own level, or to
    an IPv4 address only, says (FortiOS): one at another level, and an
    IPv6 one."""
    return CanonicalIntent(
        hostname="s9",
        snmp=CanonicalSNMP(
            v3_users=[CanonicalSNMPv3User(
                name="fakeV3User",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="aes", priv_passphrase="fakePrivPass", priv_kind="plaintext",
            )],
            trap_hosts=[
                CanonicalSNMPTrapHost(
                    address="192.0.2.24", v3_user="fakeV3User", security_level="priv",
                ),
                CanonicalSNMPTrapHost(
                    address="192.0.2.25", v3_user="fakeAbsent", security_level="auth",
                ),
                CanonicalSNMPTrapHost(
                    address="192.0.2.26", v3_user="fakeV3User", security_level="auth",
                ),
                CanonicalSNMPTrapHost(
                    address="2001:db8::27", v3_user="fakeV3User", security_level="priv",
                ),
            ],
        ),
    )


def _v3_trap_hosts_of_two_users() -> CanonicalIntent:
    """Trap hosts sent SNMPv3 notifications as two users, and one that
    is a name: a target that sends every trap host as one record
    (RouterOS) writes the first user's hosts and says the second's, and
    takes an IP address only for a host."""
    users = [
        CanonicalSNMPv3User(
            name=name,
            auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol="aes", priv_passphrase="fakePrivPass", priv_kind="plaintext",
        )
        for name in ("fakeV3User", "fakeOther")
    ]
    return CanonicalIntent(
        hostname="s10",
        snmp=CanonicalSNMP(
            v3_users=users,
            trap_hosts=[
                CanonicalSNMPTrapHost(
                    address="192.0.2.30", v3_user="fakeV3User", security_level="priv",
                ),
                CanonicalSNMPTrapHost(
                    address="192.0.2.31", v3_user="fakeOther", security_level="priv",
                ),
                CanonicalSNMPTrapHost(
                    address="nms.example.net", v3_user="fakeV3User", security_level="priv",
                ),
            ],
        ),
    )


def _v3_trap_hosts_beside_v2c_ones() -> CanonicalIntent:
    """A trap host sent SNMPv3 notifications beside one sent v2c traps:
    a target that sends every trap host one version (RouterOS) writes
    the v2c host and says the other."""
    return CanonicalIntent(
        hostname="s11",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community="fakeCommA")],
            v3_users=[CanonicalSNMPv3User(
                name="fakeV3User",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
                priv_protocol="aes", priv_passphrase="fakePrivPass", priv_kind="plaintext",
            )],
            trap_hosts=[
                CanonicalSNMPTrapHost(address="192.0.2.32"),
                CanonicalSNMPTrapHost(
                    address="192.0.2.33", v3_user="fakeV3User", security_level="priv",
                ),
            ],
        ),
    )


def _a_v3_trap_host_above_its_users_level() -> CanonicalIntent:
    """A trap host sent SNMPv3 notifications at ``priv`` as a user of
    authentication alone: a target that writes the host's level beside
    the user (AOS-S) says it; no committed input holds one."""
    return CanonicalIntent(
        hostname="s12",
        snmp=CanonicalSNMP(
            v3_users=[CanonicalSNMPv3User(
                name="fakeNoPriv",
                auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            )],
            trap_hosts=[
                CanonicalSNMPTrapHost(
                    address="192.0.2.34", v3_user="fakeNoPriv", security_level="priv",
                ),
            ],
        ),
    )


def _more_trap_hosts_than_a_switch_takes() -> CanonicalIntent:
    """Thirty-one trap hosts sent one community: a target that takes at
    most thirty (AOS-CX) says the last; no committed input holds one."""
    return CanonicalIntent(
        hostname="s13",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community="fakeCommA")],
            trap_hosts=[CanonicalSNMPTrapHost(address=f"192.0.2.{n}") for n in range(100, 131)],
        ),
    )


def _a_route_that_discards_beside_a_next_hop() -> CanonicalIntent:
    """A route that discards beside a next hop of the same destination,
    which Junos leaves out under a review line; no committed input holds
    one."""
    return CanonicalIntent(
        hostname="s10",
        static_routes=[
            CanonicalStaticRoute(destination="10.89.0.0/16", gateway="10.7.7.9"),
            CanonicalStaticRoute(destination="10.89.0.0/16", interface="Null0", metric=250),
        ],
    )


def _a_second_route_by_one_next_hop() -> CanonicalIntent:
    """Two routes to one destination by one next hop at two distances,
    the second of which VyOS leaves out under a review line (it holds
    one such next hop a route); no committed input holds one."""
    return CanonicalIntent(
        hostname="s11",
        static_routes=[
            CanonicalStaticRoute(destination="10.91.0.0/16", gateway="10.7.7.9"),
            CanonicalStaticRoute(destination="10.91.0.0/16", gateway="10.7.7.9", metric=200),
        ],
    )


def _a_unit_of_two_tags_alone() -> CanonicalIntent:
    """A routed sub-interface of two 802.1Q tags whose name gives no
    port, and no other interface: FortiOS writes a unit of two tags on
    the VLAN interface of its port and outer tag, and here has no port
    to write it on (no committed input holds such a unit)."""
    return CanonicalIntent(
        hostname="s12",
        interfaces=[
            CanonicalInterface(
                name="customer", dot1q_vlan=2234, dot1q_inner_vlan=15,
                ipv4_addresses=[_address("192.0.2.145", 30)],
            ),
        ],
    )


def _a_loopback_left_out_for_a_port() -> CanonicalIntent:
    """A tree the port translator took a loopback out of, since a port
    has its name in the output; no committed input holds one."""
    tree = CanonicalIntent(hostname="s14b")
    tree._left_out.append(
        ("loopback ether9", "left out: port9 of the source has this name here")
    )
    return tree


def _a_tunnel_to_a_host_name() -> CanonicalIntent:
    """A GRE tunnel whose destination is a host name, which IOS-XE takes
    and EOS writes no form of, under a review line; no committed input
    holds one."""
    return CanonicalIntent(
        hostname="s14",
        interfaces=[
            CanonicalInterface(
                name="Tunnel1", tunnel_type="gre",
                interface_type="ianaift:tunnel",
                tunnel_source_address="192.0.2.150",
                tunnel_destination="vpn.example.test",
                ipv4_addresses=[_address("192.0.2.153", 30)],
            ),
        ],
    )


def _a_tunnel_from_an_ipv6_address() -> CanonicalIntent:
    """A GRE tunnel whose source is an IPv6 address, which IOS XR
    writes no form of (it writes an interface or an IPv4 address),
    under a review line; no committed input holds one."""
    return CanonicalIntent(
        hostname="s15",
        interfaces=[
            CanonicalInterface(
                name="Tunnel2", tunnel_type="gre",
                interface_type="ianaift:tunnel",
                tunnel_source_address="2001:db8::150",
                tunnel_destination="198.51.100.150",
                ipv4_addresses=[_address("192.0.2.157", 30)],
            ),
        ],
    )


def _a_tunnel_to_an_ipv6_address() -> CanonicalIntent:
    """A GRE tunnel whose destination is an IPv6 address, which NX-OS
    writes no form of (it writes an IPv4 address or a host name), under
    a review line; no committed input holds one."""
    return CanonicalIntent(
        hostname="s16",
        interfaces=[
            CanonicalInterface(
                name="Tunnel3", tunnel_type="gre",
                interface_type="ianaift:tunnel",
                tunnel_source_address="192.0.2.160",
                tunnel_destination="2001:db8::161",
                ipv4_addresses=[_address("192.0.2.165", 30)],
            ),
        ],
    )


def _a_junos_tunnel_from_an_interface_to_a_host_name() -> CanonicalIntent:
    """A GRE tunnel named as Junos names one, whose source is an
    interface and whose destination a host name: Junos is written
    neither (it writes a source address and a destination address),
    each under a review line; no committed input holds one."""
    return CanonicalIntent(
        hostname="s17",
        interfaces=[
            CanonicalInterface(
                name="gr-0/0/0", tunnel_type="gre",
                tunnel_source_interface="lo0",
                tunnel_destination="vpn.example.test",
                ipv4_addresses=[_address("192.0.2.169", 30)],
            ),
        ],
    )


def _a_vyos_tunnel_of_no_kind_from_an_interface_to_a_host_name() -> CanonicalIntent:
    """A tunnel named as VyOS names one, of no stated kind, whose
    source is an interface and whose destination a host name: VyOS is
    written none of the three (it takes an encapsulation, a source
    address and a remote address), each under a review line; no
    committed input holds one."""
    return CanonicalIntent(
        hostname="s18",
        interfaces=[
            CanonicalInterface(
                name="tun7", interface_type="ianaift:tunnel",
                tunnel_source_interface="lo",
                tunnel_destination="vpn.example.test",
                ipv4_addresses=[_address("192.0.2.173", 30)],
            ),
        ],
    )


def _ipv6_vrrp_groups_junos_cannot_write_whole() -> CanonicalIntent:
    """IPv6 VRRP groups, which Junos writes as a ``vrrp-inet6-group``
    less what such a group does not hold (a second link-local virtual
    address, an interval past 40 seconds, an authentication), and a
    group on an interface with no IPv6 address; no committed input
    holds one."""
    return CanonicalIntent(
        hostname="s18",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet3",
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:3::2", prefix_length=64)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=3, virtual_ipv6s=["2001:db8:3::1", "fe80::3", "fe80::4"],
                    advertisement_interval=60, authentication="md5:fakeKey",
                )],
            ),
            CanonicalInterface(
                name="GigabitEthernet4",
                ipv4_addresses=[_address("192.0.2.4", 24)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=4, virtual_ips=["192.0.2.1"], virtual_ipv6s=["2001:db8:4::1"],
                )],
            ),
        ],
    )


def _zone_keys_opnsense_cannot_keep() -> CanonicalIntent:
    """Zones that state an OPNsense key the renderer cannot write them
    under: one an earlier zone holds, and one no element can have; no
    committed input holds either."""
    return CanonicalIntent(
        hostname="s19",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet5", zone_key="lan",
                ipv4_addresses=[_address("192.0.2.5", 24)],
            ),
            CanonicalInterface(
                name="GigabitEthernet6", zone_key="lan",
                ipv4_addresses=[_address("198.51.100.6", 24)],
            ),
            CanonicalInterface(
                name="GigabitEthernet7", zone_key="a b",
                ipv4_addresses=[_address("203.0.113.7", 24)],
            ),
        ],
    )


def _two_gateway_macs_on_one_interface() -> CanonicalIntent:
    """Two virtual gateways on one interface, each with a MAC of its
    own: AOS-CX holds one active-gateway MAC an interface, so the
    second is a review line; no committed input holds two."""
    return CanonicalIntent(
        hostname="s20",
        interfaces=[
            CanonicalInterface(
                name="Vlan10",
                ipv4_addresses=[
                    CanonicalIPv4Address(
                        ip="192.0.2.2", prefix_length=24,
                        virtual_gateway_address="192.0.2.1",
                        virtual_gateway_mac="02:00:00:00:00:0a",
                    ),
                    CanonicalIPv4Address(
                        ip="198.51.100.2", prefix_length=24, is_secondary=True,
                        virtual_gateway_address="198.51.100.1",
                        virtual_gateway_mac="02:00:00:00:00:0b",
                    ),
                ],
            ),
        ],
    )


def _anycast_gateways_a_switch_cannot_place() -> CanonicalIntent:
    """Anycast gateways, each the interface's own address, that IOS-XE
    or Junos writes with a comment line for the operator: one with no
    MAC, one interface with two gateways and two MACs, one on a port,
    and no VLAN of them in a VNI; no committed input holds the first
    three."""
    def gateway(ip: str, mac: str = "") -> CanonicalIPv4Address:
        return CanonicalIPv4Address(
            ip=ip, prefix_length=24, virtual_gateway_address=ip, virtual_gateway_mac=mac,
        )
    return CanonicalIntent(
        hostname="s21",
        interfaces=[
            CanonicalInterface(name="Vlan10", ipv4_addresses=[gateway("192.0.2.1")]),
            CanonicalInterface(
                name="Vlan20",
                ipv4_addresses=[
                    gateway("198.51.100.1", "02:00:00:00:00:0a"),
                    gateway("203.0.113.1", "02:00:00:00:00:0b"),
                ],
            ),
            CanonicalInterface(
                name="Ethernet1",
                ipv4_addresses=[gateway("192.0.2.129", "02:00:00:00:00:0a")],
            ),
        ],
    )


def _fhrp_groups_a_target_writes_no_line_for() -> CanonicalIntent:
    """VRRP, HSRP and CARP groups that some targets write no line for:
    a group of each mode on a routed port, with IPv6 virtual addresses
    and a CARP group of three, a VRRP group with an IPv6 virtual
    address on a VLAN interface, and one on a port with no IPv4
    address; no committed input holds each."""
    return CanonicalIntent(
        hostname="s21",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet5",
                ipv4_addresses=[_address("192.0.2.5", 24)],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:5::2", prefix_length=64)],
                vrrp_groups=[
                    CanonicalVRRPGroup(
                        group_id=5, virtual_ips=["192.0.2.1"],
                        virtual_ipv6s=["2001:db8:5::1"],
                    ),
                    CanonicalVRRPGroup(group_id=6, mode="hsrp", virtual_ips=["192.0.2.6"]),
                    CanonicalVRRPGroup(
                        group_id=7, mode="carp", virtual_ips=["192.0.2.7", "192.0.2.8"],
                        virtual_ipv6s=["2001:db8:5::7"],
                    ),
                ],
            ),
            CanonicalInterface(
                name="Vlan10",
                ipv4_addresses=[_address("198.51.100.2", 24)],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:10::2", prefix_length=64)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=10, virtual_ips=["198.51.100.1"],
                    virtual_ipv6s=["2001:db8:10::1"],
                )],
            ),
            CanonicalInterface(
                name="GigabitEthernet6",
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:6::2", prefix_length=64)],
                vrrp_groups=[CanonicalVRRPGroup(group_id=8, virtual_ips=["192.0.2.9"])],
            ),
        ],
        vlans=[CanonicalVlan(id=10, name="users")],
    )


def _dhcp_clients_a_target_writes_no_line_for() -> CanonicalIntent:
    """A DHCP client beside a static address, in a VLAN's interface, on
    a sub-interface and in AOS-S ``oobm``, and one on a port: a target
    that takes one of the two writes the static address and says the
    client (Junos in two places, a unit's and a port's), AOS-S says the
    port's, and NX-OS says those of ``oobm`` and the port, which are
    interfaces of no kind it takes a client on.  And one on a tunnel,
    which RouterOS says: its client is for an Ethernet-like interface.
    No committed input holds any of them."""
    return CanonicalIntent(
        hostname="s22",
        interfaces=[
            CanonicalInterface(
                name="Vlan20", dhcp_client=True,
                ipv4_addresses=[_address("192.0.2.20", 24)],
            ),
            CanonicalInterface(
                name="oobm", dhcp_client=True,
                ipv4_addresses=[_address("192.0.2.30", 24)],
            ),
            CanonicalInterface(name="1", dhcp_client=True),
            CanonicalInterface(
                name="ge-0/0/1.5", dot1q_vlan=5, dhcp_client=True,
                ipv4_addresses=[_address("192.0.2.40", 24)],
            ),
            CanonicalInterface(
                name="Tunnel1", interface_type="ianaift:tunnel", tunnel_type="gre",
                dhcp_client=True,
            ),
        ],
        vlans=[CanonicalVlan(id=20, name="v20")],
    )


def _an_iosxr_management_port_with_both() -> CanonicalIntent:
    """A DHCP client of each family beside a static address on the
    management port of IOS XR, which takes one of the two."""
    return CanonicalIntent(
        hostname="s61",
        interfaces=[CanonicalInterface(
            name="MgmtEth0/RP0/CPU0/0", dhcp_client=True, dhcp_client_v6="dhcp6",
            ipv4_addresses=[_address("192.0.2.50", 24)],
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:50::1", prefix_length=64)],
        )],
    )


def _vrrp_groups_eos_cannot_write_whole() -> CanonicalIntent:
    """VRRP groups with what no EOS statement takes: a number past 255;
    a priority of 255, a description past 80 characters, an interval
    past 255 seconds, a MAC and a key type with no key; and a tracked
    interface with no decrement, one whose name is two words and one
    whose decrement is past 254."""
    return CanonicalIntent(
        source_vendor="cisco_iosxe_cli", source_format="cli-iosxe-xe",
        hostname="r1",
        interfaces=[CanonicalInterface(
            name="Ethernet1", interface_type="ianaift:ethernetCsmacd",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(
                    group_id=1, mode="vrrp", virtual_ips=["192.0.2.1"],
                    priority=255, description="d" * 81,
                    advertisement_interval=300,
                    virtual_mac="00:00:5e:00:01:01", authentication="md5:",
                    track_interfaces=["Ethernet2", "a port", "Ethernet3"],
                    track_decrements={"a port": 10, "Ethernet3": 255},
                ),
                CanonicalVRRPGroup(
                    group_id=300, mode="vrrp", virtual_ips=["192.0.2.3"],
                ),
            ],
        )],
    )


def _vrrp_groups_aos_s_cannot_write_whole() -> CanonicalIntent:
    """VRRP groups of a VLAN with what AOS-S does not take: the owner's
    priority with an address that is not the VLAN's own, an interval
    past 40 seconds, a key and an IPv6 address; and a group with no IPv4
    address."""
    return CanonicalIntent(
        source_vendor="cisco_iosxe_cli", source_format="cli-iosxe-xe",
        hostname="r1",
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[CanonicalInterface(
            name="Vlan30", interface_type="ianaift:l3ipvlan",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(
                    group_id=1, mode="vrrp", virtual_ips=["192.0.2.1"],
                    virtual_ipv6s=["2001:db8::1"], priority=255,
                    advertisement_interval=60, authentication="md5:fakeKey",
                ),
                CanonicalVRRPGroup(group_id=2, mode="vrrp"),
            ],
        )],
    )


def _a_vrrp_key_longer_than_junos_takes() -> CanonicalIntent:
    """A key of twenty characters for a digest, which Cisco takes (up to
    64) and Juniper does not (16)."""
    return CanonicalIntent(
        hostname="r1",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/1",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=1, mode="vrrp", virtual_ips=["192.0.2.1"],
                authentication="md5:" + "k" * 20,
            )],
        )],
    )


def _a_vrrp_group_nxos_holds_in_part() -> CanonicalIntent:
    """A VRRP group of version 2 that NX-OS writes in its ``vrrp`` form,
    with a priority of 255 and an interval of 300 seconds, which that
    form does not take (1 to 254, and 1 to 255).  The other group that
    has them is written as HSRP there, its interface having a group
    numbered past 255."""
    return CanonicalIntent(
        hostname="r1",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/1",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=1, mode="vrrp", vrrp_version=2, virtual_ips=["192.0.2.1"],
                priority=255, advertisement_interval=300,
            )],
        )],
    )


def _vrrp_groups_of_version_2_beside_one_of_3() -> CanonicalIntent:
    """Two VRRP groups whose source states version 2 and one that states
    version 3.  NX-OS, OS10 and Junos run one version for the device,
    the one most groups state, and say so in the group of the other:
    here the one of version 3, written in NX-OS's ``vrrp`` form and on
    a Junos output with no ``version-3``."""
    return CanonicalIntent(
        hostname="s33",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/33",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(group_id=33, mode="vrrp", virtual_ips=["192.0.2.33"], vrrp_version=2),
                CanonicalVRRPGroup(group_id=34, mode="vrrp", virtual_ips=["192.0.2.34"], vrrp_version=2),
                CanonicalVRRPGroup(group_id=35, mode="vrrp", virtual_ips=["192.0.2.35"], vrrp_version=3),
            ],
        )],
    )


def _a_vrrp_group_of_version_3_nxos_holds_in_part() -> CanonicalIntent:
    """A VRRP group of version 3 that NX-OS writes in its ``vrrpv3``
    form, with a priority of 255 and an interval of 300 seconds, which
    that form does not take (1 to 254, and 100 to 40950 milliseconds),
    and beside it a group whose source states no version, which NX-OS
    writes in the switch's version, 3."""
    return CanonicalIntent(
        hostname="r36",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/36",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(
                    group_id=36, mode="vrrp", vrrp_version=3, virtual_ips=["192.0.2.36"],
                    priority=255, advertisement_interval=300,
                ),
                CanonicalVRRPGroup(group_id=37, mode="vrrp", virtual_ips=["192.0.2.37"]),
            ],
        )],
    )


def _vrrp_groups_of_two_versions() -> CanonicalIntent:
    """VRRP groups whose source states version 3 for two and version 2
    for one, a key on one of version 3.  OS10 and Junos have one version
    for the device, and say so in the group of the other; RouterOS and
    the IOS-XE CLI do not write a group of version 3 with a key, nor
    Junos and EOS the key, version 3 having no authentication.  No
    committed input holds a key beside version 3, or groups of two
    versions."""
    return CanonicalIntent(
        hostname="s30",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/30",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(
                    group_id=30, mode="vrrp", virtual_ips=["192.0.2.30"],
                    vrrp_version=3, authentication="plain:fakeKey",
                ),
                CanonicalVRRPGroup(
                    group_id=31, mode="vrrp", virtual_ips=["192.0.2.31"],
                    vrrp_version=3,
                ),
                CanonicalVRRPGroup(
                    group_id=32, mode="vrrp", virtual_ips=["192.0.2.32"],
                    vrrp_version=2,
                ),
            ],
        )],
    )


def _a_vrrp_group_of_no_version_beside_one_of_3() -> CanonicalIntent:
    """A VRRP group whose source states version 3 and one that states
    none.  Junos turns version 3 on for every group of the device, so
    the group that states none runs it too, and says so; NX-OS and OS10
    say so likewise."""
    return CanonicalIntent(
        hostname="s36",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/36",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            vrrp_groups=[
                CanonicalVRRPGroup(group_id=36, mode="vrrp", virtual_ips=["192.0.2.36"], vrrp_version=3),
                CanonicalVRRPGroup(group_id=37, mode="vrrp", virtual_ips=["192.0.2.37"]),
            ],
        )],
    )


def _an_ipv6_vrrp_group_of_a_version() -> CanonicalIntent:
    """A VRRP group of IPv6 alone whose source states version 3.
    FortiOS writes ``set version`` in ``config vrrp`` alone, and says so
    in the group of ``config vrrp6``.  No committed input holds a group
    of IPv6 alone with a version."""
    return CanonicalIntent(
        hostname="s33",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/33",
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:33::2", prefix_length=64)],
            vrrp_groups=[CanonicalVRRPGroup(
                group_id=33, mode="vrrp", virtual_ipv6s=["2001:db8:33::1"],
                vrrp_version=3,
            )],
        )],
    )


def _ipv6_vrrp_groups_a_target_writes_part_of() -> CanonicalIntent:
    """An IPv6 VRRP group with two virtual addresses, and one with a
    link-local address alone.  FortiOS has one ``vrip6`` for a group and
    one ``vrip6_link_local`` for an interface.  No committed input holds
    either."""
    return CanonicalIntent(
        hostname="s24",
        interfaces=[
            CanonicalInterface(
                name="Ethernet1/1",
                ipv6_addresses=[
                    CanonicalIPv6Address(ip="2001:db8:1::1", prefix_length=64),
                ],
                vrrp_groups=[
                    CanonicalVRRPGroup(
                        group_id=1, mode="vrrp",
                        virtual_ipv6s=["2001:db8:1::fe", "2001:db8:1::fd"],
                    ),
                    CanonicalVRRPGroup(
                        group_id=2, mode="vrrp", virtual_ipv6s=["fe80::fe"],
                    ),
                ],
            ),
        ],
    )


def _vrrp_groups_ios_xe_cannot_write_in_version_3() -> CanonicalIntent:
    """Beside an IPv6 group with a link-local address, which makes every
    VRRP group of an IOS-XE output one of version 3: a group with no
    virtual address, and one that tracks a name no track object can
    hold.  No committed input holds them."""
    return CanonicalIntent(
        hostname="s26",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet7",
                ipv4_addresses=[_address("192.0.2.7", 24)],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:7::2", prefix_length=64)],
                vrrp_groups=[
                    CanonicalVRRPGroup(
                        group_id=1, virtual_ipv6s=["fe80::1", "2001:db8:7::1"],
                        track_interfaces=["my port"],
                    ),
                    CanonicalVRRPGroup(group_id=2, priority=110),
                ],
            ),
        ],
    )


def _dhcpv6_clients_a_target_writes_no_line_for() -> CanonicalIntent:
    """A DHCPv6 client beside an address, one beside a link-local
    address, and an interface that takes its IPv6 address by 6rd.
    FortiOS writes the address and says the client, writes the client
    and says the link-local address, and says the third.  No committed
    input holds any of them."""
    return CanonicalIntent(
        hostname="s23",
        interfaces=[
            CanonicalInterface(
                name="Ethernet1/1", dhcp_client_v6="dhcp6",
                ipv6_addresses=[
                    CanonicalIPv6Address(ip="2001:db8:1::1", prefix_length=64),
                ],
            ),
            CanonicalInterface(
                name="Ethernet1/2", dhcp_client_v6="dhcp6",
                ipv6_addresses=[
                    CanonicalIPv6Address(ip="fe80::1", prefix_length=64),
                ],
            ),
            CanonicalInterface(name="Ethernet1/3", dhcp_client_v6="6rd"),
        ],
    )


def _two_vrfs_of_one_l3_vni() -> CanonicalIntent:
    """Two VRFs given one L3 VNI: an AOS-CX ``vni`` sub-block is one
    VNI, so AOS-CX writes the first and says the second.  No committed
    input gives two VRFs one L3 VNI."""
    return CanonicalIntent(
        hostname="s23",
        routing_instances=[
            CanonicalRoutingInstance(name="blue", l3_vni=50001),
            CanonicalRoutingInstance(name="red", l3_vni=50001),
        ],
    )


def _a_flood_peer_of_ipv6() -> CanonicalIntent:
    """An L2 VNI whose flood list holds an IPv4 and an IPv6 peer:
    AOS-CX ``vtep-peer`` takes an IPv4 address, so it writes the first
    and says the second.  No committed input floods to an IPv6 peer."""
    return CanonicalIntent(
        hostname="s24",
        vlans=[CanonicalVlan(id=30, name="v30")],
        vxlan_vnis=[CanonicalVxlan(
            vlan_id=30, vni=10030, source_address="192.0.2.1",
            flood_list=["192.0.2.2", "2001:db8::2"],
        )],
    )


def _a_vrfs_vni_with_a_group() -> CanonicalIntent:
    """A VLAN's VNI with a multicast group that is a VRF's L3 VNI as
    well: NX-OS and IOS-XE write the VRF's line and say the group.  No
    committed input gives an L3 VNI a group."""
    return CanonicalIntent(
        hostname="s27",
        vlans=[CanonicalVlan(id=30, name="v30")],
        routing_instances=[CanonicalRoutingInstance(name="blue", l3_vni=10030)],
        vxlan_vnis=[CanonicalVxlan(vlan_id=30, vni=10030, mcast_group="239.1.1.30")],
    )


def _an_mtu_past_a_targets_largest() -> CanonicalIntent:
    """A port, a VLAN interface and a loopback of 9216 bytes: AOS-CX
    takes 9198 and EOS 9214.  The committed inputs have ports alone."""
    return CanonicalIntent(
        hostname="s25",
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[
            CanonicalInterface(name="GigabitEthernet1/0/1", mtu=9216),
            CanonicalInterface(name="Vlan30", mtu=9216),
            CanonicalInterface(name="Loopback0", mtu=9216),
        ],
    )


def _a_link_local_address_of_another_length() -> CanonicalIntent:
    """A port, a VLAN interface and a loopback with a link-local address
    of 126 bits: NX-OS, IOS XR and AOS-S take one with no prefix length.
    One committed input has such an address, on a sub-interface."""
    address = CanonicalIPv6Address(ip="fe80::1", prefix_length=126, scope="link-local")
    return CanonicalIntent(
        hostname="s26",
        vlans=[CanonicalVlan(id=30, name="v30")],
        interfaces=[
            CanonicalInterface(name=name, ipv6_addresses=[address.model_copy()])
            for name in ("GigabitEthernet1/0/1", "Vlan30", "Loopback0")
        ],
    )


def _a_lag_under_its_sources_name() -> CanonicalIntent:
    """A LAG with an address, under a name that is no bundle's on Junos:
    an entry of the port map that keeps the name makes one."""
    return CanonicalIntent(
        hostname="s27",
        lags=[CanonicalLAG(name="uplink", members=["GigabitEthernet1/0/1"])],
        interfaces=[
            CanonicalInterface(name="GigabitEthernet1/0/1", lag_member_of="uplink"),
            CanonicalInterface(name="uplink", ipv4_addresses=[_address("192.0.2.1", 24)]),
        ],
    )


def _more_lags_than_aos_s_has_trunks() -> CanonicalIntent:
    """AOS-S has 144 trunks at most: the last LAG has none."""
    return CanonicalIntent(
        hostname="s29",
        lags=[
            CanonicalLAG(name=f"Port-channel{n}", members=[f"GigabitEthernet1/0/{n}"])
            for n in range(1, 146)
        ],
        interfaces=[
            CanonicalInterface(name=f"GigabitEthernet1/0/{n}", lag_member_of=f"Port-channel{n}")
            for n in range(1, 146)
        ],
    )


def _an_address_on_a_catalyst_that_routes_on_vlans_only() -> CanonicalIntent:
    """The declared target is a 2960-X: no job here declares a device,
    so its note is on the tree."""
    tree = CanonicalIntent(
        hostname="s30",
        interfaces=[CanonicalInterface(
            name="GigabitEthernet1/0/1", ipv4_addresses=[_address("192.0.2.1", 24)],
        )],
    )
    tree._ports_of_target = {"gigabitethernet1/0/1": "WS-C2960X-24TD-L"}
    return tree


def _vlan_interfaces_under_other_names() -> CanonicalIntent:
    """The interface of VLAN 10 called ``users``, which Junos and OS10
    have no VLAN interface of that name for, and one that is a VLAN's by
    its type alone, which RouterOS writes no ``/interface vlan`` for: an
    entry of the port map makes either, and no committed config has
    one."""
    users = CanonicalInterface(
        name="users", interface_type="ianaift:l3ipvlan",
        ipv4_addresses=[_address("192.0.2.1", 24)],
    )
    users._of_vlan = 10
    return CanonicalIntent(
        hostname="s1",
        vlans=[CanonicalVlan(id=10, name="staff", ipv4_addresses=[_address("192.0.2.1", 24)])],
        interfaces=[users, CanonicalInterface(
            name="guests", interface_type="ianaift:l3ipvlan",
            ipv4_addresses=[_address("198.51.100.1", 24)],
        )],
    )


def _a_pool_its_group_states_more_of() -> CanonicalIntent:
    """A Junos group states a DHCP pool and an option of it that is not
    read; the config states the pool's router outside the group, so the
    pool is written there and the group's lines for it go."""
    pool = "access address-assignment pool P family inet"
    return get_codec("juniper_junos").parse(
        f"set groups G {pool} network 192.0.2.0/24\n"
        f"set groups G {pool} dhcp-attributes boot-file pxe.0\n"
        "set apply-groups G\n"
        f"set {pool} dhcp-attributes router 192.0.2.1\n",
    )


def _an_account_in_a_role_its_config_defines(codec: str) -> Callable[[], CanonicalIntent]:
    """The tree of a config of *codec* that defines the role of its
    account: onto its own platform the account names a role no output
    defines.  Of the committed inputs only a FortiGate's has one."""
    return lambda: get_codec(codec).parse(_ROLE_FORMS[codec][0])


def _vlans_of_one_name() -> CanonicalIntent:
    """More names of two VLANs each than the Junos output has a line for,
    and a VLAN named as the one a Junos switch makes itself."""
    return CanonicalIntent(hostname="s1", vlans=[
        CanonicalVlan(id=20, name="default"),
        *(CanonicalVlan(id=vid, name=f"n{vid // 2}") for vid in range(100, 504)),
    ])


def _a_vlan_out_of_service() -> CanonicalIntent:
    """VLAN 1 is, which no target but the source's own is known to take."""
    tree = CanonicalIntent(hostname="s1", vlans=[CanonicalVlan(id=1, name="")])
    tree.vlans[0]._shut = True
    return tree


def _a_switched_port_of_a_mac_vrf() -> CanonicalIntent:
    return CanonicalIntent(
        hostname="s1", source_vendor="juniper_junos",
        interfaces=[CanonicalInterface(
            name="ge-0/0/5", vrf="FABRIC", switchport_mode="access", access_vlan=20,
        )],
        vlans=[CanonicalVlan(id=20, name="V20")],
        routing_instances=[CanonicalRoutingInstance(name="FABRIC", instance_type="mac-vrf")],
    )


def _a_management_vrf_of_two_routes() -> CanonicalIntent:
    # AOS-CX has one route for its management port, ``default-gateway``.
    return CanonicalIntent(
        hostname="h1",
        interfaces=[CanonicalInterface(
            name="mgmt", vrf="mgmt",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.5", prefix_length=24)],
        )],
        routing_instances=[CanonicalRoutingInstance(name="mgmt")],
        static_routes=[
            CanonicalStaticRoute(destination="0.0.0.0/0", gateway="192.0.2.1", vrf="mgmt"),
            CanonicalStaticRoute(destination="198.51.100.0/24", gateway="192.0.2.9", vrf="mgmt"),
        ],
    )


def _a_management_port_stated_in_the_global_table() -> CanonicalIntent:
    port = CanonicalInterface(
        name="mgmt0", ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.5", prefix_length=24)],
    )
    port._named_global = True
    return CanonicalIntent(hostname="h1", interfaces=[port])


_TREES: dict[str, Callable[[], CanonicalIntent]] = {
    "a management port stated in the global table": (
        _a_management_port_stated_in_the_global_table
    ),
    "a management VRF of two routes": _a_management_vrf_of_two_routes,
    "a switched port of a MAC-VRF": _a_switched_port_of_a_mac_vrf,
    "a VLAN out of service": _a_vlan_out_of_service,
    "an IOS XR management port with both": _an_iosxr_management_port_with_both,
    "VLANs of one name": _vlans_of_one_name,
    "VLAN interfaces under other names": _vlan_interfaces_under_other_names,
    "each kind": _each_kind,
    "a VLAN alone": _a_vlan_alone,
    "a trap host alone": _a_trap_host_alone,
    "a sub-interface of a switched port": _a_sub_interface_of_a_switched_port,
    "a trap host by its name": _a_trap_host_by_its_name,
    "trap hosts of their own": _trap_hosts_of_their_own,
    "a switched port with an address": _a_switched_port_with_an_address,
    "IPv6 clients": _ipv6_clients,
    "an interface in two VRFs": _an_interface_in_two_vrfs,
    "ports in modes a target writes no line for": (
        _ports_in_modes_a_target_writes_no_line_for
    ),
    "a v3 user of protocols a target lacks": _a_v3_user_of_protocols_a_target_lacks,
    "v3 users not whole": _v3_users_not_whole,
    "a v3 user in a group named as a role": _a_v3_user_in_a_group_named_as_a_role,
    "a v3 group of two grants": _a_v3_group_of_two_grants,
    "v3 trap hosts": _v3_trap_hosts,
    "v3 trap hosts of two users": _v3_trap_hosts_of_two_users,
    "v3 trap hosts beside v2c ones": _v3_trap_hosts_beside_v2c_ones,
    "a v3 trap host above its user's level": _a_v3_trap_host_above_its_users_level,
    "more trap hosts than a switch takes": _more_trap_hosts_than_a_switch_takes,
    "a route that discards beside a next hop": _a_route_that_discards_beside_a_next_hop,
    "a second route by one next hop": _a_second_route_by_one_next_hop,
    "a unit of two tags alone": _a_unit_of_two_tags_alone,
    "a loopback left out for a port": _a_loopback_left_out_for_a_port,
    "a tunnel to a host name": _a_tunnel_to_a_host_name,
    "a tunnel from an IPv6 address": _a_tunnel_from_an_ipv6_address,
    "a tunnel to an IPv6 address": _a_tunnel_to_an_ipv6_address,
    "a Junos tunnel from an interface to a host name": (
        _a_junos_tunnel_from_an_interface_to_a_host_name
    ),
    "a VyOS tunnel of no kind from an interface to a host name": (
        _a_vyos_tunnel_of_no_kind_from_an_interface_to_a_host_name
    ),
    "IPv6 VRRP groups Junos cannot write whole": (
        _ipv6_vrrp_groups_junos_cannot_write_whole
    ),
    "VRRP groups EOS cannot write whole": _vrrp_groups_eos_cannot_write_whole,
    "VRRP groups AOS-S cannot write whole": _vrrp_groups_aos_s_cannot_write_whole,
    "a VRRP key longer than Junos takes": _a_vrrp_key_longer_than_junos_takes,
    "a VRRP group NX-OS holds in part": _a_vrrp_group_nxos_holds_in_part,
    "VRRP groups of two versions": _vrrp_groups_of_two_versions,
    "VRRP groups of version 2 beside one of 3": _vrrp_groups_of_version_2_beside_one_of_3,
    "a VRRP group of no version beside one of 3": _a_vrrp_group_of_no_version_beside_one_of_3,
    "a VRRP group of version 3 NX-OS holds in part": _a_vrrp_group_of_version_3_nxos_holds_in_part,
    "an IPv6 VRRP group of a version": _an_ipv6_vrrp_group_of_a_version,
    "zone keys OPNsense cannot keep": _zone_keys_opnsense_cannot_keep,
    "two gateway MACs on one interface": _two_gateway_macs_on_one_interface,
    "anycast gateways a switch cannot place": _anycast_gateways_a_switch_cannot_place,
    "FHRP groups a target writes no line for": (
        _fhrp_groups_a_target_writes_no_line_for
    ),
    "DHCP clients a target writes no line for": (
        _dhcp_clients_a_target_writes_no_line_for
    ),
    "IPv6 VRRP groups a target writes part of": (
        _ipv6_vrrp_groups_a_target_writes_part_of
    ),
    "VRRP groups IOS-XE cannot write in version 3": (
        _vrrp_groups_ios_xe_cannot_write_in_version_3
    ),
    "DHCPv6 clients a target writes no line for": (
        _dhcpv6_clients_a_target_writes_no_line_for
    ),
    "two VRFs of one L3 VNI": _two_vrfs_of_one_l3_vni,
    "a flood peer of IPv6": _a_flood_peer_of_ipv6,
    "a routed port with no address": _a_routed_port_with_no_address,
    "a VRF's VNI with a group": _a_vrfs_vni_with_a_group,
    "an MTU past a target's largest": _an_mtu_past_a_targets_largest,
    "a link-local address of another length": _a_link_local_address_of_another_length,
    "a LAG under its source's name": _a_lag_under_its_sources_name,
    "more LAGs than AOS-S has trunks": _more_lags_than_aos_s_has_trunks,
    "a pool its group states more of": _a_pool_its_group_states_more_of,
    "an address on a Catalyst that routes on VLANs only": (
        _an_address_on_a_catalyst_that_routes_on_vlans_only
    ),
    **{
        f"an account in a role its {codec} config defines": (
            _an_account_in_a_role_its_config_defines(codec)
        )
        for codec in _ROLES_DEFINED_BY
    },
}


class _Gives:
    """A source that gives *tree* for any text, and is otherwise the
    codec it stands in front of."""

    def __init__(self, codec: Any, tree: CanonicalIntent) -> None:
        self._codec = codec
        self._tree = tree

    def __getattr__(self, name: str) -> Any:
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


@functools.cache
def _sweep() -> SimpleNamespace:
    """Every committed input and every tree onto every public codec,
    with no port map: what is wrong in each job, how many lines each
    says, and which calls made the warnings."""
    reached: Counter[tuple[str, int]] = Counter()
    inputs: list[str] = []
    trees: list[str] = []
    said = 0
    with _recording(reached):
        for codec, path in _captures():
            text = path.read_text(encoding="utf-8", errors="replace")
            for target in PUBLIC:
                job = run_plan_with_checked_names(
                    get_codec(codec), get_codec(target), text, port_rename_map={},
                )
                where = f"{path.relative_to(FIXTURES).as_posix()} -> {target}"
                inputs += [f"{where}: {problem}" for problem in _problems(job)]
                said += sum(w.startswith("Review: ") for w in job.warnings)
        for name, build in _TREES.items():
            for target in PUBLIC:
                job = run_plan(_Gives(get_codec("cisco_iosxe_cli"), build()), get_codec(target), "x\n")
                trees += [f"{name} -> {target}: {problem}" for problem in _problems(job)]
    return SimpleNamespace(inputs=inputs, trees=trees, said=said, reached=reached)


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------


def test_every_review_line_of_the_inputs_is_said_doubted_or_said_elsewhere() -> None:
    sweep = _sweep()
    assert sweep.inputs == []
    # A sweep that reads no line passes the line above.
    assert sweep.said > 0


def test_every_review_line_of_the_trees_is_said_doubted_or_said_elsewhere() -> None:
    assert _sweep().trees == []


def test_every_call_that_makes_a_review_line_is_reached() -> None:
    """Completeness by experiment, not by a list: a call no input and
    no tree reaches is a line nothing above has read."""
    sites = _sites()
    reached = set(_sweep().reached)
    # The recorder and the reading of the source agree on what a call
    # is: none was reached that the reading did not find.
    assert reached - sites == set()
    own = {site for site in sites if not site[0].endswith("/_one_value.py")}
    assert sorted(own - reached) == []
    # A reading that finds nothing passes the line above.
    assert len(own) > 1


# ---------------------------------------------------------------------------
# Each check, handed what it is for
# ---------------------------------------------------------------------------


def _job(rendered: str, warnings: list[str], status: MigrationJobStatus = PARTIAL) -> Any:
    return SimpleNamespace(rendered=rendered, warnings=warnings, status=status)


_LINE = "        # review: VLAN 10 has no parent -- set the port it rides on"
_SAID = "Review: interface vlan10 -- VLAN 10 has no parent -- set the port it rides on."


class TestEachCheckFails:
    def test_a_line_and_its_warning_pass(self) -> None:
        assert _problems(_job(_LINE, [_SAID])) == []

    def test_a_line_no_warning_restates(self) -> None:
        assert _problems(_job(_LINE, [])) == [
            "a review line no warning restates: " + _LINE.strip(),
        ]

    def test_a_warning_with_no_line(self) -> None:
        assert _problems(_job("hostname s1", [_SAID])) == ["a warning with no line: " + _SAID]

    def test_two_lines_and_one_warning(self) -> None:
        problems = _problems(_job(f"{_LINE}\n{_LINE}", [_SAID]))
        assert problems == ["a review line no warning restates: " + _LINE.strip()]

    def test_a_line_said_in_a_job_that_says_completed(self) -> None:
        problems = _problems(_job(_LINE, [_SAID], MigrationJobStatus.completed))
        assert problems == ["a line said, in a job completed: " + _LINE.strip()]

    def test_a_doubt_said_as_a_loss(self) -> None:
        line = "! review: it is written as it stands, check it on the device"
        assert _problems(_job(line, [])) == []
        assert _problems(_job(line, [], MigrationJobStatus.completed)) == []
        problems = _problems(_job(line, ["Review: it is written as it stands, check it on the device."]))
        assert problems == ["a doubt said as a loss: " + line]

    def test_a_line_said_elsewhere_in_a_job_that_says_completed(self) -> None:
        line = "! review: sha512 hash from source vendor cannot be re-used on Cisco IOS-XE"
        assert _problems(_job(line, [])) == []
        assert _problems(_job(line, [], MigrationJobStatus.completed)) == [
            "a line said elsewhere, in a job completed: " + line,
        ]

    def test_a_comment_that_spaces_its_marker(self) -> None:
        """An XML comment holds no ``--``: the line is ``- -``."""
        line = "<!-- review: VLAN 10 has no parent - - set the port it rides on -->"
        assert _problems(_job(line, [_SAID])) == []

    def test_a_render_that_does_not_say_its_line(self) -> None:
        """A real render whose warnings are not collected: its line is
        found with no warning."""
        target = get_codec("fortigate_cli")
        with mock.patch.object(migration_pipeline, "said_while_rendering", _not_collected):
            job = run_plan(_Gives(get_codec("cisco_iosxe_cli"), _a_vlan_alone()), target, "x\n")
        problems = _problems(job)
        assert problems and all("no warning restates" in p for p in problems), problems

    def test_the_recorder_names_the_call(self) -> None:
        reached: Counter[tuple[str, int]] = Counter()
        with _recording(reached):
            run_plan(_Gives(get_codec("cisco_iosxe_cli"), _a_vlan_alone()), get_codec("fortigate_cli"), "x\n")
        assert reached
        assert {path for path, _line in reached} == {
            "netcanon/migration/codecs/fortigate_cli/render.py",
        }
        assert set(reached) <= _sites()


@contextmanager
def _not_collected() -> Iterator[list[str]]:
    """A render whose review lines are made with no job to say them in."""
    yield []
