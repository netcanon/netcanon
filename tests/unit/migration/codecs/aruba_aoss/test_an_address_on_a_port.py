"""An address on a port or a LAG, written for AOS-S.

AOS-S configures an address in a VLAN's context, on a loopback or on
the OOBM port.  A routed port or a routed LAG of another vendor was
written as ``routing`` and ``ip address`` in the port's stanza -- lines
the switch does not take, and no committed AOS-S capture has an
address in an interface context -- in a job that said ``completed``
with no warning.  The lines are still written, so that the address
stays in front of the operator, and a review line ahead of them names
each address and says where it has to go; the job's warnings say the
same, and the job is ``partial``.  Which VLAN, and the port untagged in
it, is the operator's to choose.  An address on a VLAN interface, a
routed sub-interface or a loopback is written as it was, with no such
line.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
)
from netcanon.migration.codecs.aruba_aoss.codec import ArubaAOSSCodec
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_AOSS = ArubaAOSSCodec()

#: The review line, typed here rather than asked of the renderer.
_SAID = (
    "; review: address {}: AOS-S holds an address in a VLAN, on a "
    "loopback or on the OOBM port, not on this interface -- move it to "
    "the stanza of a VLAN this interface is untagged in"
)

#: A routed port or LAG in each grammar: (source codec, text, the AOS-S
#: stanza it is written as, the address).
_ROUTED: dict[str, tuple[str, str, str, str]] = {
    "an IOS-XE routed port": (
        "cisco_iosxe_cli",
        "hostname r1\ninterface GigabitEthernet1/0/1\n no switchport\n"
        " ip address 10.1.1.1 255.255.255.0\n!\nend\n",
        "interface 1/1", "10.1.1.1/24",
    ),
    "a Junos unit 0": (
        "juniper_junos",
        "set system host-name r1\nset interfaces ge-0/0/1 unit 0 family inet address 10.2.2.1/24\n",
        "interface 1/1", "10.2.2.1/24",
    ),
    "an IOS-XR port": (
        "cisco_iosxr",
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n ipv4 address 10.4.4.1 255.255.255.0\n!\nend\n",
        "interface 1/1", "10.4.4.1/24",
    ),
    "an EOS routed port": (
        "arista_eos",
        "hostname r1\ninterface Ethernet1\n   no switchport\n   ip address 10.5.5.1/24\n!\nend\n",
        "interface 1", "10.5.5.1/24",
    ),
    "a FortiGate aggregate": (
        "fortigate_cli",
        "config system interface\n"
        "    edit \"agg1\"\n"
        "        set vdom \"root\"\n"
        "        set ip 10.3.3.1 255.255.255.0\n"
        "        set type aggregate\n"
        "        set member \"port1\" \"port2\"\n"
        "    next\n"
        "end\n",
        "interface Trk1", "10.3.3.1/24",
    ),
    "AOS-S as this renderer used to write it": (
        "aruba_aoss",
        "hostname \"sw\"\ninterface 5\n   enable\n   routing\n   ip address 10.6.6.1/24\n   exit\n",
        "interface 5", "10.6.6.1/24",
    ),
}


def _job(source: str, text: str) -> MigrationJob:
    return run_plan_with_checked_names(get_codec(source), _AOSS, text, port_rename_map={})


def _stanzas(text: str) -> dict[str, list[str]]:
    """Each ``interface`` and ``vlan`` stanza of an AOS-S text: its
    header, and its lines up to ``exit``, stripped."""
    stanzas: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        if line.startswith(("interface ", "vlan ")):
            current = stanzas.setdefault(line, [])
        elif line.strip() == "exit":
            current = None
        elif current is not None:
            current.append(line.strip())
    return stanzas


def _problems(job: MigrationJob, stanza: str, address: str) -> list[str]:
    """What is wrong with *address* of *stanza* in the output of *job*:
    the stanza has to name it on its review line and still hold its
    address line, the AOS-S parser has to read it back onto one
    interface, the job's warnings have to say it, and the job has to be
    ``partial``."""
    problems: list[str] = []
    out = job.rendered or ""
    body = _stanzas(out).get(stanza)
    if body is None or _SAID.format(address) not in body:
        problems.append(f"{stanza} is {body}")
    if not body or f"ip address {address}" not in body:
        problems.append(f"{stanza} does not hold ip address {address}: {body}")
    ip = address.split("/")[0]
    back = [
        i.name for i in _AOSS.parse(out).interfaces
        if any(a.ip == ip for a in [*i.ipv4_addresses, *i.ipv6_addresses])
    ]
    if len(back) != 1:
        problems.append(f"{ip} is read back onto {back}")
    if not [w for w in job.warnings if f"address {address}: AOS-S holds" in w]:
        problems.append(f"no warning says {address}")
    if job.status != MigrationJobStatus.partial:
        problems.append(f"the job is {job.status.value}")
    return problems


@pytest.mark.parametrize("case", sorted(_ROUTED))
def test_an_address_on_a_port_is_said_and_holds_the_job(case: str) -> None:
    source, text, stanza, address = _ROUTED[case]
    assert _problems(_job(source, text), stanza, address) == []


def test_the_check_sees_the_old_output() -> None:
    """Handed the output as the renderer wrote it before, in a job that
    said ``completed``, the check above fails on the line, the warning
    and the status; and on an output with no address line, on those."""
    old = MigrationJob(
        source_codec="cisco_iosxe_cli", target_codec="aruba_aoss",
        status=MigrationJobStatus.completed,
        rendered="interface 1/1\n   enable\n   routing\n   ip address 10.1.1.1/24\n   exit\n",
    )
    assert len(_problems(old, "interface 1/1", "10.1.1.1/24")) == 3
    dropped = old.model_copy(update={"rendered": "interface 1/1\n   enable\n   exit\n"})
    assert len(_problems(dropped, "interface 1/1", "10.1.1.1/24")) == 5


def test_each_address_of_a_port_is_said_once() -> None:
    """Two IPv4 addresses and two IPv6 ones, link-local among them: a
    review line each, in the order the tree holds them, ahead of the
    lines that write them.  The line of the link-local one has no prefix
    length: AOS-S takes none."""
    port = CanonicalInterface(
        name="7",
        ipv4_addresses=[
            CanonicalIPv4Address(ip="10.7.0.1", prefix_length=24),
            CanonicalIPv4Address(ip="10.7.1.1", prefix_length=24),
        ],
        ipv6_addresses=[
            CanonicalIPv6Address(ip="2001:db8:7::1", prefix_length=64),
            CanonicalIPv6Address(ip="fe80::7", prefix_length=64, scope="link-local"),
        ],
    )
    out = _AOSS.render(CanonicalIntent(hostname="sw", interfaces=[port]))
    assert _stanzas(out)["interface 7"] == [
        "enable",
        _SAID.format("10.7.0.1/24"),
        _SAID.format("10.7.1.1/24"),
        _SAID.format("2001:db8:7::1/64"),
        _SAID.format("fe80::7/64 link-local"),
        "routing",
        "ip address 10.7.0.1/24",
        "ip address 10.7.1.1/24",
        "ipv6 address 2001:db8:7::1/64",
        "ipv6 address fe80::7 link-local",
    ]


def test_a_vlan_interface_and_a_loopback_are_written_as_they_were() -> None:
    """The control: what AOS-S holds an address on keeps it, and a
    config with nothing else is ``completed``."""
    text = (
        "hostname r1\n"
        "vlan 20\n name users\n!\n"
        "interface Vlan20\n ip address 10.20.0.1 255.255.255.0\n!\n"
        "interface Loopback0\n ip address 10.255.0.1 255.255.255.255\n!\n"
        "end\n"
    )
    job = _job("cisco_iosxe_cli", text)
    assert job.status == MigrationJobStatus.completed, job.error
    stanzas = _stanzas(job.rendered or "")
    assert "ip address 10.20.0.1/24" in stanzas["vlan 20"]
    assert stanzas["interface loopback 0"] == ["ip address 10.255.0.1"]
    assert not [w for w in job.warnings if "AOS-S holds an address" in w]


def test_a_routed_sub_interface_is_written_as_its_vlan() -> None:
    """A unit with a tag is the VLAN of its tag, with its address, as
    before: it does not reach the port's stanza."""
    text = (
        "hostname r1\n"
        "interface GigabitEthernet0/0/0/1\n!\n"
        "interface GigabitEthernet0/0/0/1.35\n"
        " encapsulation dot1q 35\n"
        " ipv4 address 10.35.0.1 255.255.255.0\n!\n"
        "end\n"
    )
    stanzas = _stanzas(_job("cisco_iosxr", text).rendered or "")
    assert "ip address 10.35.0.1/24" in stanzas["vlan 35"]
    assert not [h for h, body in stanzas.items() if h.startswith("interface") and any("10.35.0.1" in x for x in body)]
