"""An anycast gateway written as a switch's own address is said.

An anycast gateway is one address on every switch of a fabric: Arista
``ip address virtual``, an NX-OS SVI under ``fabric forwarding mode
anycast-gateway``, held in the tree as ``ip == virtual_gateway_address``.
A target the output writes no anycast form for gets the address as an
address of the interface: the switch's own, so two switches given the
output hold the same address.  Up to 0.8.2 eight renderers wrote it so
and said nothing, in jobs whose validation result listed the gateway as lost
-- which is not what the output did with the address.  Each now writes a
comment line beside it (``.._helpers.anycast_said``), which a warning of
the job restates.

The guard reads the output and the job, and asks the renderer nothing:
every committed input whose tree holds such an address, a config of each
form typed here and trees of the shapes no input has (an IPv6 gateway, a
routed port, a loopback, a VLAN's own address), onto every public codec.
Each output is read back with the target's parser.  An address read back
as an address whose gateway is not itself was written as the switch's
own: the output has a comment line that names it, a warning of the job
says it, and the job is ``partial``.  The targets that write some address
so are compared for equality with a table typed here; those whose
output writes a form for it, or says it in words of its own, are named
with which.
"""
from __future__ import annotations

import functools
import ipaddress
from typing import Any
from unittest import mock

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures, _Gives

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()

#: The targets that write no anycast form and write the address as an
#: address of the interface, with a comment line that says so.
WRITES_IT_AS_ITS_OWN = frozenset({
    "aruba_aoss",
    "cisco_iosxe",
    "cisco_iosxr",
    "dell_os10",
    "fortigate_cli",
    "mikrotik_routeros",
    "opnsense",
    "vyos",
})

#: The targets an address is read back from as the switch's own where
#: the output writes a form for it or says it in words of its own, with
#: which.
WRITTEN_OR_SAID_OTHERWISE = {
    "aruba_aoscx": (
        "writes `active-gateway ip` beside each address; its parser puts "
        "the last such line of an interface on the interface's first "
        "address, so with two the first is read back with the second's "
        "gateway and the second with none -- still open"
    ),
    "cisco_iosxe_cli": (
        "writes `mac-address`, and a review line of its own where the "
        "source states no MAC or the interface's VLAN no VNI; its parser "
        "reads a gateway back only with both"
    ),
    "cisco_nxos": (
        "writes `fabric forwarding mode anycast-gateway` once for the "
        "interface; its parser marks the IPv4 addresses only"
    ),
    "juniper_junos": (
        "writes `mac` on an IRB unit, and a review line of its own where "
        "the source states no MAC, the unit's VLAN no VNI, or the address "
        "is on a port that is no IRB unit"
    ),
}

#: Configs of each form, typed here (documentation addresses).
FORMS = {
    "arista_eos": (
        "hostname leaf1\n"
        "!\n"
        "vlan 10\n"
        "   name TENANT\n"
        "!\n"
        "interface Vlan10\n"
        "   ip address virtual 192.0.2.1/24\n"
        "!\n"
    ),
    "cisco_nxos": (
        "hostname leaf1\n"
        "feature interface-vlan\n"
        "feature fabric forwarding\n"
        "fabric forwarding anycast-gateway-mac 0000.2222.3333\n"
        "vlan 10\n"
        "  name TENANT\n"
        "interface Vlan10\n"
        "  no shutdown\n"
        "  ip address 192.0.2.1/24\n"
        "  fabric forwarding mode anycast-gateway\n"
    ),
}


def _own(ip: str, length: int, family: int = 4) -> Any:
    if family == 6:
        return CanonicalIPv6Address(ip=ip, prefix_length=length, virtual_gateway_address=ip)
    return CanonicalIPv4Address(ip=ip, prefix_length=length, virtual_gateway_address=ip)


def _shapes() -> CanonicalIntent:
    """An IPv6 gateway, a routed port, a loopback and a VLAN's own
    address, each its own anycast gateway: shapes no input has."""
    return CanonicalIntent(
        hostname="leaf1",
        vlans=[
            CanonicalVlan(id=10, name="TEN"),
            CanonicalVlan(id=20, name="TWENTY", ipv4_addresses=[_own("192.0.2.129", 25)]),
        ],
        interfaces=[
            CanonicalInterface(
                name="Vlan10",
                ipv4_addresses=[_own("192.0.2.1", 25)],
                ipv6_addresses=[_own("2001:db8:10::1", 64, 6)],
            ),
            CanonicalInterface(
                name="GigabitEthernet0/1", ipv4_addresses=[_own("198.51.100.1", 24)],
            ),
            CanonicalInterface(name="Loopback0", ipv4_addresses=[_own("203.0.113.1", 32)]),
        ],
    )


def _key(ip: str) -> str:
    try:
        return ipaddress.ip_address(ip).compressed
    except ValueError:
        return ip


def _gateways(tree: CanonicalIntent) -> dict[str, str]:
    """``{ip: "ip/len"}`` of every address of *tree* that is its own
    anycast gateway."""
    found: dict[str, str] = {}
    for record in [*tree.interfaces, *tree.vlans]:
        for address in [*record.ipv4_addresses, *getattr(record, "ipv6_addresses", [])]:
            if address.ip and address.virtual_gateway_address == address.ip:
                found[_key(address.ip)] = f"{address.ip}/{address.prefix_length}"
    return found


def _written_as_its_own(job: Any, target: str, gateways: dict[str, str]) -> list[str]:
    """The gateways the rendered output of *job* holds as an address
    whose gateway is not itself, read back with *target*'s parser."""
    back = get_codec(target).parse(job.rendered or "")
    own: list[str] = []
    for record in [*back.interfaces, *back.vlans]:
        for address in [*record.ipv4_addresses, *getattr(record, "ipv6_addresses", [])]:
            key = _key(address.ip)
            if key in gateways and _key(address.virtual_gateway_address) != key:
                own.append(gateways[key])
    return sorted(set(own))


def _problems(job: Any, own: list[str]) -> list[str]:
    """What is not said of each of *own* in *job*: a line of the output
    that says ``review`` and names it, a warning that names it, and the
    job ``partial``."""
    problems: list[str] = []
    lines = (job.rendered or "").splitlines()
    for address in own:
        words = f"{address} is an anycast gateway"
        if not any("review" in line and words in line for line in lines):
            problems.append(f"{address}: no comment line says it")
        if not any(words in warning for warning in job.warnings):
            problems.append(f"{address}: no warning says it")
    if own and job.status != MigrationJobStatus.partial:
        problems.append(f"the job says {job.status.value}")
    return problems


@functools.cache
def _inputs() -> list[tuple[str, str, str]]:
    """``(label, codec, text)`` of every committed input whose tree holds
    an address that is its own anycast gateway."""
    found: list[tuple[str, str, str]] = []
    for codec, path in _captures():
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = get_codec(codec).parse(text)
        except Exception:  # an input another guard refuses
            continue
        if _gateways(tree):
            found.append((path.name, codec, text))
    return found


@functools.cache
def _sweep() -> dict[tuple[str, str], tuple[Any, list[str]]]:
    """``{(source, target): (job, own)}`` over every source onto every
    public codec."""
    jobs: dict[tuple[str, str], tuple[Any, list[str]]] = {}
    sources = [*_inputs(), *((f"typed {c}", c, text) for c, text in FORMS.items())]
    for label, codec, text in sources:
        gateways = _gateways(get_codec(codec).parse(text))
        for target in PUBLIC:
            job = run_plan_with_checked_names(
                get_codec(codec), get_codec(target), text, port_rename_map={},
            )
            jobs[(label, target)] = (job, _written_as_its_own(job, target, gateways))
    tree = _shapes()
    gateways = _gateways(tree)
    for target in PUBLIC:
        job = run_plan(_Gives(get_codec("cisco_iosxe_cli"), tree), get_codec(target), "x\n")
        jobs[("typed shapes", target)] = (job, _written_as_its_own(job, target, gateways))
    return jobs


def test_the_committed_inputs_hold_such_gateways() -> None:
    """The sweep reads inputs of both forms: the guard is not empty."""
    codecs = {codec for _, codec, _ in _inputs()}
    assert {"arista_eos", "cisco_nxos"} <= codecs


def test_the_targets_that_write_it_as_its_own_are_the_table() -> None:
    measured = {target for (_, target), (_, own) in _sweep().items() if own}
    assert measured == WRITES_IT_AS_ITS_OWN | set(WRITTEN_OR_SAID_OTHERWISE)


def test_each_gateway_written_as_its_own_is_said() -> None:
    problems = [
        f"{label} -> {target}: {problem}"
        for (label, target), (job, own) in _sweep().items()
        if target in WRITES_IT_AS_ITS_OWN
        for problem in _problems(job, own)
    ]
    assert not problems, "\n".join(problems)


def test_every_shape_is_written_as_its_own_somewhere() -> None:
    """Each typed shape reaches the check on some target: the tree is
    read, and a shape that every target dropped would check nothing."""
    reached: set[str] = set()
    for (label, _), (_, own) in _sweep().items():
        if label == "typed shapes":
            reached.update(own)
    assert reached == set(_gateways(_shapes()).values())


_HELPERS = "netcanon.migration.codecs._helpers"
_IOSXE = "netcanon.migration.codecs.cisco_iosxe.codec"


class TestTheCheckFails:
    """The check is handed outputs with the defect it is for."""

    def test_without_the_lines(self) -> None:
        tree = _shapes()
        gateways = _gateways(tree)
        silent: set[str] = set()
        with (
            mock.patch(f"{_HELPERS}.anycast_written_as_its_own", lambda address: ""),
            mock.patch(f"{_IOSXE}.anycast_written_as_its_own", lambda address: ""),
        ):
            for target in sorted(WRITES_IT_AS_ITS_OWN):
                job = run_plan(
                    _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec(target), "x\n",
                )
                own = _written_as_its_own(job, target, gateways)
                if own and _problems(job, own):
                    silent.add(target)
        assert silent == WRITES_IT_AS_ITS_OWN

    def test_a_warning_with_no_line(self) -> None:
        job = mock.Mock(
            rendered="interface vlan10\n ip address 192.0.2.1/24\n",
            warnings=["Review: x -- 192.0.2.1/24 is an anycast gateway, the same."],
            status=MigrationJobStatus.partial,
        )
        assert _problems(job, ["192.0.2.1/24"]) == ["192.0.2.1/24: no comment line says it"]

    def test_a_line_in_a_job_that_says_completed(self) -> None:
        words = "192.0.2.1/24 is an anycast gateway, the same"
        job = mock.Mock(
            rendered=f" ! review: {words}\n",
            warnings=[f"Review: x -- {words}."],
            status=MigrationJobStatus.completed,
        )
        assert _problems(job, ["192.0.2.1/24"]) == ["the job says completed"]
