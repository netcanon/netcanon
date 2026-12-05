"""A VLAN interface whose parent the target has no form for is said.

RouterOS, FortiOS and OPNsense state the interface a VLAN interface
rides on, and keep it as ``CanonicalInterface.vlan_parent``.  On a port
such an interface is a sub-interface, whose name carries the port.  On a
bridge, a zone or another VLAN interface it is a VLAN interface like a
switch's, and no other renderer writes its parent: where no port of the
tree carries its VLAN either, the output has it on no port at all.  On
the plan endpoints such a job was ``partial`` only for the parent's
name, which the port-name translator could not read or place; through
``run_plan`` alone, which runs no translator, it said ``completed``.

The pipeline now says each such parent in a warning, and the job is
``partial`` (``netcanon/migration/_vlan_parents.py``); where the
port-name translator has no name for the parent on the target, it
drops it, and the job is ``partial`` with the parent listed in
``unresolved_ports`` instead -- and where it has no name for the VLAN
interface itself (an OPNsense ``vlan0.10`` onto IOS XR or VyOS), the
interface is listed whole.  Each parent is said, one of those ways, and
the warning at most once.  Three readings:
the job of each source onto every target; the output, read back with
the target's own parser, for a port that carries the VLAN (the warning
says there is none) and for a parent (``writes_vlan_parent`` says which
targets keep one); and the rule itself on trees built by hand, each with
a port that carries the VLAN in one of the ways a tree can say so.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration._vlan_parents import vlan_parents_lost
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalVlan,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names

PUBLIC = sorted(list_public_codecs())
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

#: The words of the warning, whatever the names in it.
_SAID = "no port of the output carries their VLAN"

ROUTEROS = """/interface bridge
add name=bridge1
/interface vlan
add interface=bridge1 name=vlan100 vlan-id=100
add interface=bridge1 name=vlan200 vlan-id=200
/interface bridge port
add bridge=bridge1 interface=ether2
/ip address
add address=192.0.2.1/24 interface=vlan100
add address=198.51.100.1/24 interface=vlan200
"""

OPNSENSE = """<opnsense>
<interfaces>
<lan><if>igb0</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>
<opt1><if>vlan0.10</if><enable>1</enable><descr>USERS</descr><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1>
</interfaces>
<bridges><bridged><bridgeif>bridge0</bridgeif><members>lan</members></bridged></bridges>
<vlans><vlan><if>bridge0</if><tag>10</tag><vlanif>vlan0.10</vlanif><descr>users</descr></vlan></vlans>
</opnsense>
"""

FORTIOS = """config system interface
    edit "internal"
        set vdom "root"
        set type hard-switch
    next
    edit "vlan10"
        set vdom "root"
        set ip 192.0.2.1 255.255.255.0
        set interface "internal"
        set vlanid 10
    next
end
"""

#: Each source, the parent of its VLAN interfaces, those interfaces and
#: their VLANs.
SOURCES = {
    "mikrotik_routeros": (ROUTEROS, "bridge1", ("vlan100", "vlan200"), {100, 200}),
    "opnsense": (OPNSENSE, "bridge0", ("vlan0.10",), {10}),
    "fortigate_cli": (FORTIOS, "internal", ("vlan10",), {10}),
}


def _job(source: str, target: str):
    text = SOURCES[source][0]
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _warned(job, parent: str) -> int:
    """How many warnings of the rule *job* holds for *parent*."""
    return sum(1 for w in job.warnings if _SAID in w and f" on {parent} (" in w)


def _said_of(job, parent: str, riders) -> bool:
    """Whether *job* says that *parent* is lost: in a warning of the
    rule, with the parent listed as a name the target has no form for,
    or with every VLAN interface on it listed so."""
    listed = set(job.unresolved_ports or [])
    return bool(_warned(job, parent)) or parent in listed or set(riders) <= listed


def _carried(tree) -> set[int]:
    """The VLANs a port of *tree* carries, by every field that says so."""
    out: set[int] = set()
    for vlan in tree.vlans:
        if vlan.tagged_ports or vlan.untagged_ports:
            out.add(vlan.id)
    for iface in tree.interfaces:
        if iface.access_vlan is not None:
            out.add(iface.access_vlan)
        if iface.trunk_native_vlan is not None:
            out.add(iface.trunk_native_vlan)
        out.update(iface.trunk_allowed_vlans)
    return out


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize("target", PUBLIC)
def test_each_target_says_a_parent_it_has_no_form_for(source: str, target: str) -> None:
    job = _job(source, target)
    _, parent, riders, vlans = SOURCES[source]
    if get_codec(target).writes_vlan_parent:
        assert [w for w in job.warnings if _SAID in w] == []
        return
    assert _said_of(job, parent, riders), (job.warnings, job.unresolved_ports)
    assert _warned(job, parent) <= 1
    assert job.status.value != "completed"
    # What the warning says of the output is so: no port of it, read
    # back with the target's own parser, carries those VLANs.
    back = get_codec(target).parse(job.rendered)
    assert not _carried(back) & vlans


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize(
    "target", [t for t in PUBLIC if not get_codec(t).writes_vlan_parent],
)
def test_the_bare_pipeline_says_it_too(source: str, target: str) -> None:
    """Through ``run_plan``, which runs no port-name translator, the
    parent is in the tree the target is handed, and only the rule says
    it: such a job said ``completed`` before."""
    text, parent, _, _ = SOURCES[source]
    job = run_plan(get_codec(source), get_codec(target), text)
    assert _warned(job, parent) == 1, job.warnings
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", PUBLIC)
def test_the_flag_is_what_the_output_gives_back(target: str) -> None:
    """A target that says it writes a parent gives one back to its own
    parser, and one that says it does not, none."""
    job = _job("mikrotik_routeros", target)
    back = get_codec(target).parse(job.rendered)
    on_a_parent = [
        iface.name for iface in back.interfaces
        if iface.vlan_parent and iface.vlan_parent != iface.name and iface.dot1q_vlan is None
    ]
    assert bool(on_a_parent) == get_codec(target).writes_vlan_parent, on_a_parent


def _tree(*others: CanonicalInterface, vlan: CanonicalVlan | None = None) -> CanonicalIntent:
    rider = CanonicalInterface(
        name="vlan100", interface_type="ianaift:l3ipvlan", vlan_parent="bridge1",
    )
    return CanonicalIntent(
        interfaces=[rider, *others],
        vlans=[vlan or CanonicalVlan(id=100, name="vlan100")],
    )


class TestTheRule:
    target = get_codec("cisco_iosxe_cli")

    def test_a_vlan_no_port_carries_is_said(self) -> None:
        (said,) = vlan_parents_lost(_tree(), self.target)
        assert "on bridge1" in said and "vlan100" in said

    @pytest.mark.parametrize(
        "port",
        [
            CanonicalInterface(name="GigabitEthernet1/0/1", access_vlan=100),
            CanonicalInterface(name="GigabitEthernet1/0/2", trunk_allowed_vlans=[1, 100]),
            CanonicalInterface(name="GigabitEthernet1/0/3", trunk_native_vlan=100),
        ],
        ids=["access", "trunk", "native"],
    )
    def test_a_port_that_carries_the_vlan_says_where_it_goes(self, port) -> None:
        assert vlan_parents_lost(_tree(port), self.target) == []

    def test_a_member_of_the_vlan_says_where_it_goes(self) -> None:
        vlan = CanonicalVlan(id=100, name="vlan100", tagged_ports=["GigabitEthernet1/0/4"])
        assert vlan_parents_lost(_tree(vlan=vlan), self.target) == []

    def test_a_port_of_another_vlan_does_not(self) -> None:
        port = CanonicalInterface(name="GigabitEthernet1/0/1", access_vlan=200)
        assert len(vlan_parents_lost(_tree(port), self.target)) == 1

    def test_a_sub_interface_carries_its_port_in_its_name(self) -> None:
        sub = CanonicalInterface(
            name="ether2.100", interface_type="ianaift:l3ipvlan",
            vlan_parent="ether2", dot1q_vlan=100,
        )
        assert vlan_parents_lost(CanonicalIntent(interfaces=[sub]), self.target) == []

    def test_a_target_that_writes_the_parent_says_nothing(self) -> None:
        assert vlan_parents_lost(_tree(), get_codec("mikrotik_routeros")) == []

    def test_one_warning_a_parent(self) -> None:
        many = [
            CanonicalInterface(
                name=f"vlan{n}", interface_type="ianaift:l3ipvlan", vlan_parent="bridge1",
            )
            for n in range(101, 120)
        ]
        tree = _tree(*many)
        (said,) = vlan_parents_lost(tree, self.target)
        assert "20 VLAN interface(s) on bridge1" in said and "more" in said


def _committed() -> list[tuple[str, Path]]:
    found = []
    for top in ("real", "synthetic"):
        for path in sorted(p for p in (FIXTURES / top).rglob("*") if p.is_file()):
            label = path.relative_to(FIXTURES).parts[1]
            codec = DIR_TO_CODEC_NAME.get(label, label)
            if codec in SOURCES and path.suffix.lower() not in {
                ".md", ".json", ".yaml", ".yml", ".py",
            }:
                found.append((codec, path))
    return found


COMMITTED = _committed()


@pytest.mark.parametrize(
    ("codec", "path"), COMMITTED, ids=[p.relative_to(FIXTURES).as_posix() for _, p in COMMITTED],
)
def test_every_committed_input_says_each_parent_it_loses(codec: str, path: Path) -> None:
    """Onto Junos and IOS-XE, which write no parent: a job whose source
    holds a VLAN interface on a parent with no port in its VLAN says so,
    once for each parent."""
    text = path.read_text(encoding="utf-8", errors="replace")
    tree = get_codec(codec).parse(text)
    carried = _carried(tree)
    vlan_named = {vlan.name: vlan.id for vlan in tree.vlans}
    lost: dict[str, list[str]] = {}
    for iface in tree.interfaces:
        if (
            iface.vlan_parent and iface.vlan_parent != iface.name
            and iface.dot1q_vlan is None and iface.interface_type == "ianaift:l3ipvlan"
            and vlan_named.get(iface.name) not in carried
        ):
            lost.setdefault(iface.vlan_parent, []).append(iface.name)
    for target in ("juniper_junos", "cisco_iosxe_cli"):
        job = run_plan_with_checked_names(
            get_codec(codec), get_codec(target), text, port_rename_map={},
        )
        assert all(_said_of(job, parent, riders) for parent, riders in lost.items())
        assert all(_warned(job, parent) <= 1 for parent in lost)
        assert sum(1 for w in job.warnings if _SAID in w) <= len(lost)
        if lost:
            assert job.status.value != "completed"


def test_the_committed_inputs_hold_the_shape() -> None:
    """At least one committed input holds a parent that is lost, or
    the test above checks nothing."""
    assert any(
        iface.vlan_parent and iface.dot1q_vlan is None
        and iface.interface_type == "ianaift:l3ipvlan"
        for codec, path in COMMITTED
        for iface in get_codec(codec).parse(
            path.read_text(encoding="utf-8", errors="replace")
        ).interfaces
    )
