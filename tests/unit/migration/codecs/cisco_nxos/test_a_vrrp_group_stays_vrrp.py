"""NX-OS writes a VRRP group in its own ``vrrp`` form where that form
holds the group, and reads the form back.

What the form takes is Cisco's, typed here by hand rather than taken
from the renderer (Nexus 9000 NX-OS Unicast Routing Configuration
Guide, Release 10.6(x), "Configure VRRP"; Release 10.1(x) for the group
numbers and the priorities):

* ``vrrp <1-255>`` under the interface, after ``feature vrrp``;
* one virtual IPv4 ``address``; a ``priority`` from 1 to 254; an
  ``advertisement-interval`` from 1 to 255 seconds; ``authentication
  text`` and no other scheme ("no authentication and plain text
  authentication");
* ``no shutdown``: a group "is disabled by default";
* VRRP version 2 -- version 3 is the ``vrrpv3`` form, held in
  ``test_a_vrrpv3_group.py``, and a switch runs one of the two;
* one first-hop redundancy protocol an interface.

Each output is read twice: as text, by the lines of each interface's
block, and back with the NX-OS parser.  Up to 0.8.2 every VRRP group
was written as HSRP, and the parser read no ``vrrp`` block at all.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.cisco_nxos import render as nxos_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_an_fhrp_group_is_written_or_said import _Gives

pytestmark = pytest.mark.unit

NXOS = get_codec("cisco_nxos")
COMPLETED = MigrationJobStatus.completed
PARTIAL = MigrationJobStatus.partial


#: The subnet of interface 1 and of interface 2, both from the ranges kept
#: for documentation (RFC 5737); a third interface has none.
_SUBNETS = ("198.51.100", "203.0.113")


def _group(gid: int = 5, *, n: int = 1, version: int | None = 2, **fields: Any) -> CanonicalVRRPGroup:
    """A VRRP group of interface *n*, with its one virtual address in the
    interface's subnet unless *fields* says otherwise."""
    fields.setdefault("virtual_ips", [f"{_SUBNETS[n - 1]}.1"])
    return CanonicalVRRPGroup(group_id=gid, mode="vrrp", vrrp_version=version, **fields)


def _tree(*interfaces: list[CanonicalVRRPGroup]) -> CanonicalIntent:
    """One routed port for each list of groups, ``Ethernet1/<n>`` with
    ``.2/24`` in the *n*-th of ``_SUBNETS``."""
    return CanonicalIntent(
        hostname="r1",
        interfaces=[
            CanonicalInterface(
                name=f"Ethernet1/{n}",
                ipv4_addresses=[CanonicalIPv4Address(ip=f"{_SUBNETS[n - 1]}.2", prefix_length=24)],
                vrrp_groups=groups,
            )
            for n, groups in enumerate(interfaces, start=1)
        ],
    )


def _run(tree: CanonicalIntent) -> Any:
    return run_plan_with_checked_names(_Gives(NXOS, tree), NXOS, "x\n", port_rename_map={})


def _block(rendered: str, name: str) -> list[str]:
    """The lines of interface *name*'s stanza, its header left out: the
    indented lines after ``interface <name>``."""
    lines = rendered.splitlines()
    start = lines.index(f"interface {name}") + 1
    block = []
    for line in lines[start:]:
        if not line.startswith(" "):
            break
        block.append(line)
    return block


def _opened(block: list[str], protocol: str) -> list[str]:
    """The group numbers *block* opens a group of *protocol* with."""
    return [m.group(1) for line in block if (m := re.fullmatch(rf"  {protocol} (\d+)", line))]


def _reviews(job: Any) -> list[str]:
    return [w for w in job.warnings if w.startswith("Review:")]


def _read_back(job: Any) -> list[tuple[Any, ...]]:
    return [
        (g.group_id, g.mode, g.vrrp_version, g.priority, g.preempt, g.authentication,
         g.advertisement_interval, g.virtual_ips)
        for iface in NXOS.parse(job.rendered).interfaces
        for g in iface.vrrp_groups
    ]


class TestTheForm:
    def test_a_group_is_written_in_ciscos_order_and_read_back(self) -> None:
        job = _run(_tree([_group(priority=120, preempt=False, authentication="plain:k3y",
                                 advertisement_interval=3)]))
        assert job.status is COMPLETED, job.warnings
        assert "feature vrrp" in job.rendered.splitlines()
        assert "hsrp" not in job.rendered
        block = _block(job.rendered, "Ethernet1/1")
        assert block[block.index("  vrrp 5"):] == [
            "  vrrp 5",
            "    priority 120",
            "    no preempt",
            "    authentication text k3y",
            "    advertisement-interval 3",
            "    address 198.51.100.1",
            "    no shutdown",
        ]
        assert _read_back(job) == [(5, "vrrp", 2, 120, False, "plain:k3y", 3, ["198.51.100.1"])]

    def test_a_default_is_not_written(self) -> None:
        job = _run(_tree([_group()]))
        assert job.status is COMPLETED, job.warnings
        block = _block(job.rendered, "Ethernet1/1")
        assert block[block.index("  vrrp 5"):] == ["  vrrp 5", "    address 198.51.100.1", "    no shutdown"]
        assert _read_back(job) == [(5, "vrrp", 2, 100, True, "", 1, ["198.51.100.1"])]


#: What the form does not take, each with the words of the line that
#: says so, and a line that must not be written for it.
_NOT_TAKEN = {
    "a priority of 255": ({"priority": 255}, "priority 255 is not written", r"    priority \d+"),
    "an interval of 300 seconds": (
        {"advertisement_interval": 300}, "advertisement interval of 300 seconds",
        r"    advertisement-interval \d+",
    ),
    "an MD5 key": ({"authentication": "md5:s3cretkey"}, "MD5 key is not written", r"    authentication .*"),
    "a second address": (
        {"virtual_ips": ["198.51.100.1", "198.51.100.3"]}, "after its first", r"    address 198\.51\.100\.3",
    ),
}


class TestWhatTheFormDoesNotTake:
    @pytest.mark.parametrize("case", sorted(_NOT_TAKEN))
    def test_it_is_said_and_not_written(self, case: str) -> None:
        fields, said, unwritten = _NOT_TAKEN[case]
        job = _run(_tree([_group(**fields)]))
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened(block, "vrrp") == ["5"] and _opened(block, "hsrp") == []
        assert not any(re.fullmatch(unwritten, line) for line in block), block
        reviews = _reviews(job)
        assert len(reviews) == 1 and said in reviews[0], reviews
        assert job.status is PARTIAL

    def test_a_key_that_is_not_written_is_in_no_line_and_no_warning(self) -> None:
        job = _run(_tree([_group(authentication="md5:s3cretkey")]))
        assert "s3cretkey" not in job.rendered
        assert not any("s3cretkey" in w for w in job.warnings)


class TestOneProtocolAnInterface:
    def test_a_group_beside_one_of_ipv6_is_written_as_hsrp_with_it(self) -> None:
        """No interface of the output opens a ``vrrp`` group: the group of
        version 2 goes to HSRP with its neighbour, whose IPv6 address the
        ``vrrp`` form does not take, and its line says why.  Up to 0.8.2 a
        neighbour of version 3 did the same; that one is now written in
        the ``vrrpv3`` form."""
        job = _run(_tree([_group(5), _group(6, virtual_ips=[], virtual_ipv6s=["2001:db8::5"])]))
        block = _block(job.rendered, "Ethernet1/1")
        assert _opened(block, "vrrp") == []
        assert _opened(block, "hsrp") == ["5", "6"]
        assert sum(line.startswith("  vrrp ") for line in job.rendered.splitlines()) == 0
        reviews = _reviews(job)
        assert any(
            r.startswith("Review: interface Ethernet1/1, hsrp 5 -- ")
            and "another group of this interface is written as HSRP" in r
            for r in reviews
        ), reviews
        assert job.status is PARTIAL

    def test_the_rule_is_each_interfaces(self) -> None:
        hsrp = CanonicalVRRPGroup(group_id=7, mode="hsrp", virtual_ips=["198.51.100.7"])
        job = _run(_tree([_group(5), hsrp], [_group(9, n=2)]))
        first, second = _block(job.rendered, "Ethernet1/1"), _block(job.rendered, "Ethernet1/2")
        assert (_opened(first, "hsrp"), _opened(first, "vrrp")) == (["5", "7"], [])
        assert (_opened(second, "vrrp"), _opened(second, "hsrp")) == (["9"], [])
        lines = job.rendered.splitlines()
        assert "feature hsrp" in lines and "feature vrrp" in lines


#: An NX-OS interface the config shuts, with a group in force, a group
#: that is shut and a group that states neither; the group in force
#: tracks an object, which is not read.
_TEXT = """hostname r1
feature vrrp
interface Ethernet1/1
  no switchport
  ip address 192.0.2.2/24
  shutdown
  vrrp 1
    address 192.0.2.1
    priority 120
    track 1
    no shutdown
  vrrp 2
    address 192.0.2.3
    shutdown
  vrrp 3
    address 192.0.2.4
"""


class TestTheParser:
    def test_a_group_in_force_is_read_and_the_interface_keeps_its_shutdown(self) -> None:
        tree = NXOS.parse(_TEXT)
        (iface,) = tree.interfaces
        assert iface.enabled is False
        assert [(g.group_id, g.mode, g.vrrp_version, g.priority, g.virtual_ips) for g in iface.vrrp_groups] == [
            (1, "vrrp", 2, 120, ["192.0.2.1"]),
        ]

    def test_a_group_not_in_force_is_left_out_in_a_row_with_no_value(self) -> None:
        rows = [str(r) for r in NXOS.parse(_TEXT).dropped_tier3_sections]
        left_out = [r for r in rows if is_left_out_row(r)]
        assert [("vrrp 2" in r, "vrrp 3" in r) for r in left_out] == [(True, False), (False, True)], rows
        assert not any(address in r for r in rows for address in ("192.0.2.3", "192.0.2.4"))

    def test_a_statement_not_read_is_said(self) -> None:
        rows = [str(r) for r in NXOS.parse(_TEXT).dropped_tier3_sections]
        assert any(r.startswith("vrrp track") for r in rows), rows


class TestTheCheckCanFail:
    def test_the_block_reader_sees_a_group_written_as_hsrp(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(nxos_render, "_writes_vrrp", lambda iface, version: False)
        job = _run(_tree([_group()]))
        block = _block(job.rendered, "Ethernet1/1")
        assert (_opened(block, "vrrp"), _opened(block, "hsrp")) == ([], ["5"])
