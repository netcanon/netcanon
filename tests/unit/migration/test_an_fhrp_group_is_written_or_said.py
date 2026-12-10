"""Each virtual address of a VRRP, HSRP or CARP group is on a line of
the output, or the job is not ``completed``.

A renderer that has no form for a group, or for some of its virtual
addresses, left it out, and five of them wrote nothing in its place:
Junos an HSRP or CARP group, AOS-S any group of an interface that is
not a VLAN's and a group's IPv6 virtual addresses, NX-OS and OS10 a
group's IPv6 virtual addresses, OPNsense a VRRP or HSRP group and each
virtual address of a CARP group after its first.  The validation
report is made from the tree before the renderer decides, so a job
whose only loss was such a group said ``completed``.  Each now writes a
review line made through :func:`netcanon.migration._said.review`, which
holds the job ``partial`` (``test_a_review_line_holds_the_job.py``).

The guard puts one group on one interface, in each mode and with each
shape of virtual addresses, on a routed port and on a VLAN interface,
and sends it onto every public codec.  Beside each it sends the same
tree with no group: a cell whose tree is not ``completed`` without the
group cannot show that the group holds it, and such cells are pinned
by name.  It reads the OUTPUT for each virtual address, by a reader of
its own: a line that is not a comment line, in any target's grammar.
It asks the renderer nothing.  What it does not see: a virtual address
written on a line of the wrong meaning, and a protocol written as
another (HSRP as VRRP on NX-OS and OS10), which the capability matrix
declares lossy.
"""
from __future__ import annotations

import functools
from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.juniper_junos import render as junos_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()
COMPLETED = MigrationJobStatus.completed

#: Where each kind of interface is, by its IOS-XE name, and whether
#: the tree declares its VLAN.
_KINDS = {"routed": ("GigabitEthernet1/0/1", False), "vlan": ("Vlan10", True)}

#: A group's id in each mode.
_MODES = {"vrrp": 10, "hsrp": 20, "carp": 30}

#: How many IPv4 and IPv6 virtual addresses a group has.
_SHAPES = {"one v4": (1, 0), "two v4": (2, 0), "v4 and v6": (1, 1), "v6 alone": (0, 1)}

_V4 = ("10.0.1.1", "10.0.1.3")
_V6 = ("2001:db8:1::1",)

#: The cells whose tree is not ``completed`` WITHOUT the group, by
#: target and kind, typed by hand: a VLAN interface IOS-XE over
#: NETCONF, IOS XR, VyOS and FortiOS have no form for (a name left as
#: it was, a VLAN with no parent).  The guard can read the output
#: there, but not the status.  And a routed port onto AOS-S, which
#: holds no address on a port: the address is written under a review
#: line, which holds the job.
_HELD_WITHOUT_THE_GROUP = {
    ("aruba_aoss", "routed"),
    ("cisco_iosxe", "vlan"),
    ("cisco_iosxr", "vlan"),
    ("fortigate_cli", "vlan"),
    ("vyos", "vlan"),
}

#: What begins a comment line, in the grammars of the public codecs:
#: ``!`` (IOS-XE, NX-OS, EOS, IOS XR, AOS-CX, OS10), ``#`` (Junos,
#: FortiOS, RouterOS), ``;`` (AOS-S), ``<!--`` (OPNsense), ``/*``
#: (VyOS).
_COMMENT = ("!", "#", ";", "<!--", "/*")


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


def _group(mode: str, shape: str) -> CanonicalVRRPGroup:
    v4, v6 = _SHAPES[shape]
    return CanonicalVRRPGroup(
        group_id=_MODES[mode], mode=mode,
        virtual_ips=list(_V4[:v4]), virtual_ipv6s=list(_V6[:v6]),
    )


def _tree(kind: str, group: CanonicalVRRPGroup | None) -> CanonicalIntent:
    """One interface of *kind* with an IPv4 and an IPv6 address, and
    *group* on it.  No hostname: IOS-XE over NETCONF writes none, and a
    tree with one is not ``completed`` there."""
    name, declared = _KINDS[kind]
    return CanonicalIntent(
        interfaces=[CanonicalInterface(
            name=name,
            ipv4_addresses=[CanonicalIPv4Address(ip="10.0.1.2", prefix_length=24)],
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:1::2", prefix_length=64)],
            vrrp_groups=[group] if group else [],
        )],
        vlans=[CanonicalVlan(id=10, name="users")] if declared else [],
    )


def _run(target: str, tree: CanonicalIntent) -> Any:
    return run_plan_with_checked_names(
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec(target), "x\n",
        port_rename_map={},
    )


def _written(rendered: str, address: str) -> bool:
    """Whether *address* is on a line of *rendered* that is not a
    comment line."""
    return any(
        address in line and not line.strip().startswith(_COMMENT)
        for line in rendered.splitlines()
    )


def _hidden(job: Any, addresses: list[str]) -> list[str]:
    """The addresses of *addresses* that no line of *job*'s output
    writes, where the job says ``completed``: a loss nothing holds."""
    if job.status is not COMPLETED:
        return []
    return [a for a in addresses if not _written(job.rendered or "", a)]


@functools.cache
def _sweep() -> tuple[list[str], set[tuple[str, str]], int]:
    """Every group onto every public codec: what is hidden, which
    cells are held without the group, and how many addresses were
    found written (a reader that finds none passes the first)."""
    hidden: list[str] = []
    held: set[tuple[str, str]] = set()
    written = 0
    for target in PUBLIC:
        for kind in _KINDS:
            if _run(target, _tree(kind, None)).status is not COMPLETED:
                held.add((target, kind))
                continue
            for mode in _MODES:
                for shape in _SHAPES:
                    group = _group(mode, shape)
                    addresses = group.virtual_ips + group.virtual_ipv6s
                    job = _run(target, _tree(kind, group))
                    written += sum(_written(job.rendered or "", a) for a in addresses)
                    hidden += [
                        f"{mode} {shape} on {kind} -> {target}: {a}"
                        for a in _hidden(job, addresses)
                    ]
    return hidden, held, written


def test_no_completed_job_leaves_a_virtual_address_out() -> None:
    hidden, _, written = _sweep()
    assert hidden == []
    assert written > 0


def test_the_cells_held_without_the_group_are_the_ones_named() -> None:
    """A cell held without the group cannot show the group's loss; the
    set is compared for equality, so a target that comes to complete
    the bare tree is read from then on."""
    assert _sweep()[1] == _HELD_WITHOUT_THE_GROUP


class TestTheCheckCanFail:
    """Each check, handed what it is for."""

    def test_a_completed_job_with_an_address_left_out(self) -> None:
        job = type("Job", (), {"status": COMPLETED, "rendered": "interface x\n"})()
        assert _hidden(job, ["10.0.1.1"]) == ["10.0.1.1"]

    def test_an_address_on_a_comment_line_alone(self) -> None:
        for rendered in (
            "! review: 10.0.1.1 is not written\n",
            "# review: 10.0.1.1\n",
            "   ; review: 10.0.1.1\n",
            "  <!-- review: 10.0.1.1 -->\n",
            "/* 10.0.1.1 */\n",
        ):
            job = type("Job", (), {"status": COMPLETED, "rendered": rendered})()
            assert _hidden(job, ["10.0.1.1"]) == ["10.0.1.1"], rendered

    def test_a_written_address_and_a_held_job_pass(self) -> None:
        job = type("Job", (), {"status": COMPLETED, "rendered": "  ip 10.0.1.1\n"})()
        assert _hidden(job, ["10.0.1.1"]) == []
        job.status = MigrationJobStatus.partial
        job.rendered = ""
        assert _hidden(job, ["10.0.1.1"]) == []

    def test_a_renderer_that_says_nothing_is_found(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With the Junos line for a group it has no form for taken
        out, an HSRP group onto Junos is a completed job that leaves
        its address out, and the reader finds it."""
        monkeypatch.setattr(junos_render, "_say_fhrp_left_out", lambda *a: None)
        job = _run("juniper_junos", _tree("routed", _group("hsrp", "one v4")))
        assert _hidden(job, ["10.0.1.1"]) == ["10.0.1.1"]
