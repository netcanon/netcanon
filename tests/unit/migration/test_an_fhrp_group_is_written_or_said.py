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
shape of virtual addresses, on a routed port, on a VLAN interface and on
one whose config states the port the VLAN is on, and sends it onto every
public codec.  Beside each it sends the same
tree with no group: a cell whose tree is not ``completed`` without the
group cannot show that the group holds it, and such cells are pinned
by name.  It reads the OUTPUT for each virtual address, by a reader of
its own: a line that is not a comment line, in any target's grammar.
It asks the renderer nothing.  What it does not see: a virtual address
written on a line of the wrong meaning.

A group written as ANOTHER protocol is read the same way.  NX-OS writes
as HSRP every group its ``vrrp`` and ``vrrpv3`` forms do not hold, and
OS10 every group as VRRP; HSRP, VRRP and CARP do not peer.  Up to 0.8.2 NX-OS
wrote every group as HSRP, and both wrote such a group with nothing to
say so: the capability matrix declares the group's mode lossy, which a job
whose only loss it was did not show (an OS10 config onto NX-OS, its
port names settled, said ``completed`` with each of its VRRP groups
written as HSRP).  For each target that writes a group of another
protocol under a line of its own, found by a pattern typed here, the
output has a comment line that names the group's protocol and the one
it is written as, a warning of the job says it, and the job is not
``completed``.  The committed inputs that hold such groups are held to
the same, onto each of those targets.
"""
from __future__ import annotations

import functools
import re
from pathlib import Path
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
from netcanon.migration.codecs.cisco_nxos import render as nxos_render
from netcanon.migration.codecs.dell_os10 import render as os10_render
from netcanon.migration.codecs.juniper_junos import render as junos_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()
COMPLETED = MigrationJobStatus.completed

_PORT = "GigabitEthernet1/0/1"

#: Where each kind of interface is, by its IOS-XE name, whether the tree
#: declares its VLAN, and the port the VLAN interface states as its
#: parent.  Where none is stated and no port carries the VLAN, a target
#: that makes a VLAN interface on a port has to choose the port, and
#: OPNsense's and FortiOS's jobs are held for that choice: the third
#: kind is the one on which their groups are watched.
_KINDS = {
    "routed": (_PORT, False, ""),
    "vlan": ("Vlan10", True, ""),
    "vlan on a port": ("Vlan10", True, _PORT),
}

#: A group's id in each mode.
_MODES = {"vrrp": 10, "hsrp": 20, "carp": 30}

#: How many IPv4 and IPv6 virtual addresses a group has.
_SHAPES = {"one v4": (1, 0), "two v4": (2, 0), "v4 and v6": (1, 1), "v6 alone": (0, 1)}

_V4 = ("10.0.1.1", "10.0.1.3")
_V6 = ("2001:db8:1::1",)

#: The cells whose tree is not ``completed`` WITHOUT the group, by
#: target and kind, typed by hand: a VLAN interface IOS-XE over
#: NETCONF, IOS XR and VyOS have no form for (a name left as it was),
#: and one with no port of its VLAN onto FortiOS and OPNsense, which
#: choose the port.  The guard can read the output there, but not the
#: status.  And a routed port onto AOS-S, which
#: holds no address on a port: the address is written under a review
#: line, which holds the job.
_HELD_WITHOUT_THE_GROUP = {
    ("aruba_aoss", "routed"),
    ("cisco_iosxe", "vlan"),
    ("cisco_iosxe", "vlan on a port"),
    ("cisco_iosxr", "vlan"),
    ("cisco_iosxr", "vlan on a port"),
    ("fortigate_cli", "vlan"),
    ("opnsense", "vlan"),
    ("vyos", "vlan"),
    ("vyos", "vlan on a port"),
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
    *group* on it, and the port its VLAN is on where the kind states
    one.  No hostname: IOS-XE over NETCONF writes none, and a tree with
    one is not ``completed`` there."""
    name, declared, parent = _KINDS[kind]
    port = [CanonicalInterface(name=parent)] if parent else []
    return CanonicalIntent(
        interfaces=[CanonicalInterface(
            name=name,
            ipv4_addresses=[CanonicalIPv4Address(ip="10.0.1.2", prefix_length=24)],
            ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:1::2", prefix_length=64)],
            vrrp_groups=[group] if group else [],
            vlan_parent=parent or None,
        ), *port],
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


# ---------------------------------------------------------------------------
# A group written as another protocol
# ---------------------------------------------------------------------------

#: The targets that write a group of a protocol they have no form for
#: as one of their own, with that protocol and the line that opens such
#: a group, typed here from each target's grammar: NX-OS ``hsrp <id>``
#: under the interface, OS10 ``vrrp-group <id>``.  Every other public
#: codec writes a group of a protocol it has no form for as nothing (the
#: checks above).
_WRITES_GROUPS_AS = {
    "cisco_nxos": ("hsrp", re.compile(r"^\s*hsrp (\d+)\s*$")),
    "dell_os10": ("vrrp", re.compile(r"^\s*vrrp-group (\d+)\s*$")),
}

#: The modes each of those targets also has a form of its own for, for a
#: group of ``_another``'s shape (one IPv4 virtual address, a number
#: below 256, no version stated), typed from the vendor's guide:
#: NX-OS's ``vrrp`` group (Cisco's Nexus 9000 Unicast Routing guide,
#: Release 10.6(x), "Configure VRRP") and its ``vrrpv3`` group
#: ("Configure VRRPv3").
_ALSO_WRITES: dict[str, set[str]] = {"cisco_nxos": {"vrrp"}, "dell_os10": set()}


def _nxos_vrrp_form(group: CanonicalVRRPGroup) -> bool:
    """Whether NX-OS's ``vrrp`` or ``vrrpv3 <N> address-family ipv4``
    group holds *group*, typed from the guide: a VRRP group of either
    version (or of none stated), with no IPv6 virtual address, numbered
    from 1 to 255."""
    return (
        (group.mode or "vrrp") == "vrrp" and group.vrrp_version in (None, 2, 3)
        and not group.virtual_ipv6s and 1 <= group.group_id <= 255
    )


def _nxos_switch_version(interfaces: list[list[CanonicalVRRPGroup]]) -> int:
    """The VRRP version NX-OS is written to for *interfaces* (each
    interface's groups), typed from the rule: "When VRRPv3 is in use,
    VRRPv2 is unavailable" (10.6(x)), so one version for the switch --
    the one most groups NX-OS writes in a VRRP form state, 3 on a tie,
    2 where none states one."""
    stated = [
        g.vrrp_version for groups in interfaces if all(_nxos_vrrp_form(g) for g in groups)
        for g in groups if g.vrrp_version is not None
    ]
    twos, threes = stated.count(2), stated.count(3)
    return 3 if threes and threes >= twos else 2


def _written_as_another(target: str, interfaces: list[list[CanonicalVRRPGroup]]) -> list[str]:
    """The modes of the groups of *interfaces* (each interface's groups)
    that *target* writes as a group of its own protocol, one entry a
    group.  NX-OS takes one first-hop protocol on an interface ("Do not
    configure more than one first-hop redundancy protocol on the same
    interface"), so a VRRP group its ``vrrp`` form holds is written as
    HSRP too where another group of its interface is HSRP."""
    protocol = _WRITES_GROUPS_AS[target][0]
    found: list[str] = []
    for groups in interfaces:
        if target == "cisco_nxos" and all(_nxos_vrrp_form(g) for g in groups):
            continue
        found += [g.mode or "vrrp" for g in groups if (g.mode or "vrrp") != protocol]
    return found


#: The renderer module of each, for the checks handed a renderer that
#: says nothing.
_RENDERER = {"cisco_nxos": nxos_render, "dell_os10": os10_render}

#: An OS10 input whose VRRP groups onto NX-OS were the only loss of the
#: job once its port names are settled.
_SETTLED = (
    Path(__file__).resolve().parents[2]
    / "fixtures" / "real" / "dell_os10" / "azsupport_TOR1_Sample.cfg"
)


def _says(source: str, target: str) -> re.Pattern[str]:
    """The words that say a *source* group is written as a *target* one
    (``a VRRP group is written as an HSRP group``)."""
    return re.compile(rf"\b{source.upper()} group is written as an? {target.upper()} group\b")


def _opened_as_another(target: str, rendered: str) -> list[str]:
    """The modes of the groups of ``_MODES`` that *rendered* opens under
    *target*'s own protocol where they are of another.  The ids of
    ``_MODES`` differ, so the id on the line says which group it is."""
    protocol, opens = _WRITES_GROUPS_AS[target]
    mode_of = {str(gid): mode for mode, gid in _MODES.items()}
    return [
        mode_of[m.group(1)]
        for m in map(opens.match, rendered.splitlines())
        if m and mode_of.get(m.group(1), protocol) != protocol
    ]


def _unsaid(job: Any, target: str, modes: list[str]) -> list[str]:
    """What is not said of the groups of *modes* (one entry a group),
    each written as *target*'s protocol: a comment line of the output
    and a warning of the job for each group, in words that name both
    protocols, and the job not ``completed``."""
    protocol = _WRITES_GROUPS_AS[target][0]
    lines = [
        line for line in (job.rendered or "").splitlines()
        if line.strip().startswith(_COMMENT) and "review" in line
    ]
    problems: list[str] = []
    for mode in sorted(set(modes)):
        words = _says(mode, protocol)
        want = modes.count(mode)
        said = sum(bool(words.search(line)) for line in lines)
        warned = sum(bool(words.search(warning)) for warning in job.warnings)
        if said != want:
            problems.append(f"{mode}: {said} comment line(s) for {want} group(s)")
        if warned != want:
            problems.append(f"{mode}: {warned} warning(s) for {want} group(s)")
    if modes and job.status is COMPLETED:
        problems.append("the job says completed")
    return problems


@functools.cache
def _another() -> dict[tuple[str, str, str], tuple[list[str], list[str]]]:
    """``{(target, kind, mode): (opened as another, unsaid)}``: one group
    of each mode, with one IPv4 virtual address, onto each target of
    ``_WRITES_GROUPS_AS``."""
    found: dict[tuple[str, str, str], tuple[list[str], list[str]]] = {}
    for target in _WRITES_GROUPS_AS:
        for kind in _KINDS:
            for mode in _MODES:
                job = _run(target, _tree(kind, _group(mode, "one v4")))
                another = _opened_as_another(target, job.rendered or "")
                found[(target, kind, mode)] = (another, _unsaid(job, target, another))
    return found


#: A word every grammar of the codecs opens a first-hop group with
#: (``vrrp``, ``vrrp-group``, ``hsrp``, OPNsense ``<mode>carp``, IOS
#: ``standby``).  An input whose text has none is not parsed.
_NAMES_A_GROUP = re.compile(r"(?i)vrrp|hsrp|carp|standby")


@functools.cache
def _inputs_with_groups() -> list[tuple[str, str, str, list[list[CanonicalVRRPGroup]]]]:
    """``(name, codec, text, groups)`` of every committed input whose
    tree holds a group, *groups* those of each interface that has one."""
    found: list[tuple[str, str, str, list[list[CanonicalVRRPGroup]]]] = []
    for codec, path in _captures():
        text = path.read_text(encoding="utf-8", errors="replace")
        if not _NAMES_A_GROUP.search(text):
            continue
        try:
            tree = get_codec(codec).parse(text)
        except Exception:  # an input another guard refuses
            continue
        groups = [iface.vrrp_groups for iface in tree.interfaces if iface.vrrp_groups]
        if groups:
            found.append((path.name, codec, text, groups))
    return found


def test_each_target_writes_a_group_of_another_protocol_as_its_own() -> None:
    """The reader finds every group of another protocol and none of the
    target's own: the tables say what the targets do."""
    measured = {cell for cell, (another, _) in _another().items() if another}
    expected = {
        (target, kind, mode)
        for target, (protocol, _) in _WRITES_GROUPS_AS.items()
        for kind in _KINDS
        for mode in _MODES
        if mode != protocol and mode not in _ALSO_WRITES[target]
    }
    assert measured == expected


def test_nxos_writes_a_vrrp_group_in_its_own_form() -> None:
    """Up to 0.8.2 NX-OS wrote every group as HSRP."""
    for kind in _KINDS:
        job = _run("cisco_nxos", _tree(kind, _group("vrrp", "one v4")))
        lines = (job.rendered or "").splitlines()
        assert "  vrrp 10" in lines and "    address 10.0.1.1" in lines, job.rendered
        assert not [line for line in lines if line.strip().startswith("hsrp")]


def test_a_group_written_as_another_protocol_is_said() -> None:
    problems = [
        f"{mode} on {kind} -> {target}: {problem}"
        for (target, kind, mode), (_, unsaid) in _another().items()
        for problem in unsaid
    ]
    assert problems == []


def test_the_committed_inputs_say_each_such_group() -> None:
    """Every committed input with a group that a target of the table
    writes as its own protocol, onto that target, with no port map; and
    every VRRP group NX-OS's VRRP forms hold, on an interface whose
    groups they all hold, is opened by a line of its number in the form
    of the switch's version: ``vrrp <N>`` or ``vrrpv3 <N>
    address-family ipv4``."""
    problems: list[str] = []
    reached: set[tuple[str, str]] = set()
    native: set[tuple[str, str]] = set()
    for name, codec, text, groups in _inputs_with_groups():
        for target in _WRITES_GROUPS_AS:
            other = _written_as_another(target, groups)
            own = [
                g.group_id for gs in groups if target == "cisco_nxos" and codec != target
                and all(_nxos_vrrp_form(g) for g in gs) for g in gs
            ]
            if not (other or own) or codec == target:
                continue
            job = run_plan_with_checked_names(
                get_codec(codec), get_codec(target), text, port_rename_map={},
            )
            if other:
                reached.add((codec, target))
                problems += [f"{name} -> {target}: {problem}" for problem in _unsaid(job, target, other)]
            if own:
                native.add((codec, target))
                opens = (
                    r"(?m)^  vrrpv3 (\d+) address-family ipv4$"
                    if _nxos_switch_version(groups) == 3 else r"(?m)^  vrrp (\d+)$"
                )
                opened = re.findall(opens, job.rendered or "")
                if sorted(opened) != sorted(map(str, own)):
                    problems.append(f"{name} -> {target}: vrrp groups {opened}, not {own}")
    assert problems == []
    # The OS10 groups onto NX-OS are each of a form NX-OS has: none is
    # written as HSRP since the vrrpv3 form is written.
    assert {
        ("opnsense", "cisco_nxos"),
        ("cisco_nxos", "dell_os10"),
        ("opnsense", "dell_os10"),
    } <= reached
    assert {("cisco_iosxe_cli", "cisco_nxos"), ("dell_os10", "cisco_nxos")} <= native


def test_an_input_whose_names_are_settled_completes_with_its_groups_native(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OS10 TOR1 onto NX-OS, with a port map that settles every name the
    first job lists: up to 0.8.2 that job said ``completed`` with each of
    its VRRP groups written as HSRP, and then each group was said, as
    HSRP, and held the job.  Its groups state version 3, and each is now
    opened by a ``vrrpv3`` line of its own, under no comment line, and
    the job completes.  The groups would hold it were they written as
    HSRP: with the ``vrrpv3`` form taken out, each is said and the job
    is not ``completed``."""
    source, target = get_codec("dell_os10"), get_codec("cisco_nxos")
    text = _SETTLED.read_text(encoding="utf-8")
    groups = [group for iface in source.parse(text).interfaces for group in iface.vrrp_groups]
    first = run_plan_with_checked_names(source, target, text, port_rename_map={})
    settle: dict[str, str | None] = dict.fromkeys([*first.unresolved_ports, *first.untranslated_ports])
    job = run_plan_with_checked_names(source, target, text, port_rename_map=settle)
    assert groups and settle and {g.vrrp_version for g in groups} == {3}
    assert not (job.fused_ports or job.unresolved_ports or job.untranslated_ports)
    opened = re.findall(r"(?m)^  vrrpv3 (\d+) address-family ipv4$", job.rendered or "")
    assert sorted(opened) == sorted(str(g.group_id) for g in groups)
    assert not re.search(r"(?m)^\s*hsrp \d", job.rendered or "")
    assert not [w for w in job.warnings if w.startswith("Review:")]
    assert job.status is COMPLETED
    monkeypatch.setattr(nxos_render, "_writes_vrrp", lambda iface, version: False)
    as_hsrp = run_plan_with_checked_names(source, target, text, port_rename_map=settle)
    assert _unsaid(as_hsrp, "cisco_nxos", [g.mode for g in groups]) == []
    assert as_hsrp.status is not COMPLETED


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

    @pytest.mark.parametrize("target", sorted(_WRITES_GROUPS_AS))
    def test_a_group_written_as_another_and_not_said_is_found(
        self, target: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With *target*'s line taken out, a group of another protocol is
        written as the target's in a completed job that says nothing,
        and the check finds each part of it."""
        monkeypatch.setattr(_RENDERER[target], "written_as_another_protocol", lambda *a: "")
        protocol = _WRITES_GROUPS_AS[target][0]
        for mode in (m for m in _MODES if m != protocol and m not in _ALSO_WRITES[target]):
            job = _run(target, _tree("routed", _group(mode, "one v4")))
            another = _opened_as_another(target, job.rendered or "")
            assert another == [mode]
            assert _unsaid(job, target, another) == [
                f"{mode}: 0 comment line(s) for 1 group(s)",
                f"{mode}: 0 warning(s) for 1 group(s)",
                "the job says completed",
            ]

    def test_words_for_another_protocol_do_not_pass(self) -> None:
        """The words name the group's own protocol: a line for a CARP
        group does not say a VRRP group's."""
        words = "a CARP group is written as an HSRP group"
        job = type("Job", (), {
            "status": MigrationJobStatus.partial,
            "rendered": f"    ! review: {words}\n",
            "warnings": [f"Review: x -- {words}."],
        })()
        assert _unsaid(job, "cisco_nxos", ["vrrp"]) == [
            "vrrp: 0 comment line(s) for 1 group(s)",
            "vrrp: 0 warning(s) for 1 group(s)",
        ]

    def test_words_on_a_line_that_is_no_comment_do_not_pass(self) -> None:
        words = "a VRRP group is written as an HSRP group"
        job = type("Job", (), {
            "status": MigrationJobStatus.partial,
            "rendered": f"    description review: {words}\n",
            "warnings": [f"Review: x -- {words}."],
        })()
        assert _unsaid(job, "cisco_nxos", ["vrrp"]) == ["vrrp: 0 comment line(s) for 1 group(s)"]

    def test_a_line_for_one_of_two_groups_does_not_pass(self) -> None:
        words = "an HSRP group is written as a VRRP group"
        job = type("Job", (), {
            "status": MigrationJobStatus.partial,
            "rendered": f"  ! review: {words}\n",
            "warnings": [f"Review: x -- {words}.", f"Review: y -- {words}."],
        })()
        assert _unsaid(job, "dell_os10", ["hsrp", "hsrp"]) == ["hsrp: 1 comment line(s) for 2 group(s)"]
