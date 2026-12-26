"""A VLAN that a map drops takes its routed sub-interface with it.

``{20: null}`` drops VLAN 20 and, since long, the VLAN's interface.  A
sub-interface with tag 20 stayed and lost its tag: IOS-XE, EOS and NX-OS
were given one with an address and no encapsulation line, VyOS ``vif 20``
and FortiOS ``set vlanid 20``, which carry VLAN 20 still, in jobs that
could say ``completed``.

It goes now, and the job stays ``completed``: the operator asked for it.
So everything that goes with it has to be named, since the output cannot
show what is not in it -- a line of each kind the model holds is here --
and what is another VLAN's has to stay.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from netcanon.migration.canonical.vlan_names import VlanRenameResult, translate_vlan_ids
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_overrides,
)

_TARGETS = tuple(sorted(list_public_codecs()))

#: Each source states 192.0.2.1/24 on tag 20 and 198.51.100.1/24 on tag 30
#: of one port, and no more.
_SOURCES = {
    "cisco_iosxe_cli": (
        "hostname r1\n!\ninterface GigabitEthernet0/0/1\n no ip address\n!\n"
        "interface GigabitEthernet0/0/1.20\n encapsulation dot1Q 20\n"
        " ip address 192.0.2.1 255.255.255.0\n!\n"
        "interface GigabitEthernet0/0/1.30\n encapsulation dot1Q 30\n"
        " ip address 198.51.100.1 255.255.255.0\n!\nend\n"
    ),
    "juniper_junos": (
        "set interfaces ge-0/0/1 vlan-tagging\n"
        "set interfaces ge-0/0/1 unit 20 vlan-id 20\n"
        "set interfaces ge-0/0/1 unit 20 family inet address 192.0.2.1/24\n"
        "set interfaces ge-0/0/1 unit 30 vlan-id 30\n"
        "set interfaces ge-0/0/1 unit 30 family inet address 198.51.100.1/24\n"
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n        set type physical\n    next\n'
        '    edit "users"\n        set ip 192.0.2.1 255.255.255.0\n'
        '        set interface "port1"\n        set vlanid 20\n    next\n'
        '    edit "guests"\n        set ip 198.51.100.1 255.255.255.0\n'
        '        set interface "port1"\n        set vlanid 30\n    next\nend\n'
    ),
    "mikrotik_routeros": (
        "/interface vlan\nadd interface=ether1 name=users vlan-id=20\n"
        "add interface=ether1 name=guests vlan-id=30\n"
        "/ip address\nadd address=192.0.2.1/24 interface=users\n"
        "add address=198.51.100.1/24 interface=guests\n"
    ),
}

#: A line of an output that carries VLAN 20, in the words of each target
#: that has any.  Typed by hand; AOS-S has its ``vlan`` stanza.
_CARRIES_20 = re.compile(
    r"(?mi)^\s*(?:encapsulation (?:dot1q )?(?:vlan )?20\b|vif 20\b|set vlanid 20\b"
    r"|set interfaces \S+ unit \d+ vlan-id 20\b|vlan 20\b|add .*\bvlan-id=20\b"
    r"|<tag>20</tag>|<oc-vlan:vlan-id>20<|\S*interface \S+\.20\b|.*dot1q\b.*\b20\b)"
)


def _run(
    source: str, target: str, text: str, vlans: dict[int, int | None],
    ports: dict[str, str | None] | None = None,
) -> MigrationJob:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text,
        port_rename_map=ports or {}, vlan_rename_map=vlans,
    )
    assert job.rendered, job.error
    return job


@pytest.mark.parametrize("target", _TARGETS)
@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_it_is_not_in_the_output(source: str, target: str) -> None:
    before = _run(source, target, _SOURCES[source], {})
    assert "192.0.2.1" in before.rendered
    assert _CARRIES_20.search(before.rendered), before.rendered

    job = _run(source, target, _SOURCES[source], {20: None})
    assert "192.0.2.1" not in job.rendered
    assert not _CARRIES_20.search(job.rendered), job.rendered
    assert "198.51.100.1" in job.rendered
    said = [w for w in job.warnings if "because VLAN 20 was dropped" in w]
    assert len(said) == 1
    assert "removed" in said[0]
    assert "192.0.2.1/24" in said[0]
    # The drop itself holds nothing: a target that holds the job for
    # another reason held it before.
    if before.status is MigrationJobStatus.completed:
        assert job.status is MigrationJobStatus.completed


def _tree() -> CanonicalIntent:
    """A port with a sub-interface of VLAN 20 that everything a config can
    refer to one with refers to, and one of VLAN 30 that nothing does."""
    return CanonicalIntent(
        vlans=[CanonicalVlan(id=20), CanonicalVlan(id=30)],
        interfaces=[
            CanonicalInterface(name="Ethernet1"),
            CanonicalInterface(
                name="Ethernet1.20", dot1q_vlan=20,
                ipv4_addresses=[
                    CanonicalIPv4Address(
                        ip="192.0.2.1", prefix_length=24, virtual_gateway_address="192.0.2.3",
                    ),
                    CanonicalIPv4Address(ip="192.0.2.129", prefix_length=25, is_secondary=True),
                ],
                ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:20::1", prefix_length=64)],
                vrrp_groups=[CanonicalVRRPGroup(group_id=5, virtual_ips=["192.0.2.254"])],
            ),
            CanonicalInterface(
                name="Ethernet1.30", dot1q_vlan=30,
                ipv4_addresses=[CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=6, virtual_ips=["198.51.100.254"], track_interfaces=["Ethernet1.20"],
                )],
            ),
            CanonicalInterface(
                name="Tunnel1", tunnel_source_interface="Ethernet1.20",
                tunnel_destination="203.0.113.9",
            ),
        ],
        static_routes=[
            CanonicalStaticRoute(destination="203.0.113.0/25", interface="Ethernet1.20"),
            CanonicalStaticRoute(destination="203.0.113.128/25", gateway="192.0.2.7"),
            CanonicalStaticRoute(destination="0.0.0.0/0", gateway="198.51.100.9"),
        ],
        dhcp_servers=[CanonicalDHCPPool(interface="Ethernet1.20", network="192.0.2.0/24")],
        vxlan_vnis=[CanonicalVxlan(vlan_id=30, vni=10030, source_interface="Ethernet1.20")],
    )


@pytest.mark.parametrize("line, names", [
    ("sub-interface 'Ethernet1.20' removed because VLAN 20 was dropped", [
        "192.0.2.1/24", "virtual gateway 192.0.2.3", "192.0.2.129/25", "2001:db8:20::1/64",
        "VRRP group 5 (192.0.2.254)",
    ]),
    ("static route(s) that named a dropped VLAN's interface", ["203.0.113.0/25"]),
    ("static route(s) are not removed", ["203.0.113.128/25", "192.0.2.7"]),
    ("DHCP pool(s) bound to a dropped", ["192.0.2.0/24"]),
    ("VRRP track entry", ["Ethernet1.30"]),
    ("VXLAN source interface was dropped", ["Ethernet1.20"]),
    ("tunnel(s) left from a dropped", ["Tunnel1"]),
], ids=["itself", "route", "next hop", "pool", "tracked", "vtep", "tunnel"])
def test_everything_that_goes_with_it_is_named(line: str, names: list[str]) -> None:
    job = _job_of(_tree(), {20: None})
    said = [w for w in job.warnings if line in w]
    assert len(said) == 1, job.warnings
    for name in names:
        assert name in said[0]


def _job_of(tree: CanonicalIntent, vlans: dict[int, int | None]) -> MigrationJob:
    """The job for *tree*: what the parser of a source read."""

    source = get_codec("arista_eos")

    class _Reads(type(source)):  # type: ignore[misc]
        def parse(self, raw: str) -> CanonicalIntent:
            return tree

    return run_plan_with_overrides(
        _Reads(), get_codec("arista_eos"), "hostname r1\n", vlan_rename_map=vlans,
    )


def test_nothing_refers_to_it_afterwards() -> None:
    tree = _tree()
    result = translate_vlan_ids(tree, rename_map={20: None})
    assert result.gone == {"Ethernet1.20": 20}
    assert result.interfaces == {"Ethernet1.20": None}
    assert "Ethernet1.20" not in tree.model_dump_json()
    assert [i.name for i in tree.interfaces] == ["Ethernet1", "Ethernet1.30", "Tunnel1"]


def test_the_vrf_says_which_of_two_with_one_address_went() -> None:
    tree = CanonicalIntent(interfaces=[
        CanonicalInterface(
            name=f"Ethernet{port}.{tag}", dot1q_vlan=tag, vrf=vrf,
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
        )
        for port, tag, vrf in ((1, 20, "RED"), (2, 20, ""), (3, 30, "BLUE"))
    ])
    assert translate_vlan_ids(tree, rename_map={20: None}).warnings[:2] == [
        "vlan_rename: sub-interface 'Ethernet1.20' of VRF RED removed because "
        "VLAN 20 was dropped, and with it 192.0.2.1/24",
        "vlan_rename: sub-interface 'Ethernet2.20' removed because VLAN 20 was "
        "dropped, and with it 192.0.2.1/24",
    ]


def test_many_things_are_counted() -> None:
    tree = CanonicalIntent(interfaces=[CanonicalInterface(
        name="Ethernet1.20", dot1q_vlan=20,
        ipv4_addresses=[
            CanonicalIPv4Address(ip=f"10.0.{n}.1", prefix_length=24, is_secondary=n > 0)
            for n in range(60)
        ],
    )])
    (said,) = translate_vlan_ids(tree, rename_map={20: None}).warnings
    assert said.endswith("10.0.7.1/24 and 52 more")


def _of(*interfaces: CanonicalInterface) -> CanonicalIntent:
    return CanonicalIntent(
        vlans=[CanonicalVlan(id=20), CanonicalVlan(id=30)], interfaces=list(interfaces),
    )


@pytest.mark.parametrize("tag, inner", [(99, None), (99, 20), (None, None)], ids=[
    "another tag", "an inner tag", "no tag stated",
])
def test_what_is_not_of_the_vlan_stays(tag: int | None, inner: int | None) -> None:
    """The tag says which VLAN a sub-interface is of, not its name; and the
    inner tag of two is a customer's."""
    tree = _of(CanonicalInterface(name="Ethernet1.20", dot1q_vlan=tag, dot1q_inner_vlan=inner))
    result = translate_vlan_ids(tree, rename_map={20: None})
    assert [(i.name, i.dot1q_vlan, i.dot1q_inner_vlan) for i in tree.interfaces] == [
        ("Ethernet1.20", tag, inner),
    ]
    assert not result.gone


def test_one_of_two_tags_goes_by_the_outer_one() -> None:
    tree = _of(CanonicalInterface(name="Ethernet1.5", dot1q_vlan=20, dot1q_inner_vlan=99))
    assert translate_vlan_ids(tree, rename_map={20: None}).gone == {"Ethernet1.5": 20}
    assert not tree.interfaces


@pytest.mark.parametrize("named_by_tag", [False, True])
def test_one_the_map_moves_onto_a_dropped_id_stays(named_by_tag: bool) -> None:
    """All the entries of a map are one change: VLAN 20 becomes 30, and it
    is the old VLAN 30 that is dropped."""
    tree = _of(
        CanonicalInterface(name="Ethernet1.20", dot1q_vlan=20),
        CanonicalInterface(name="Ethernet1.30", dot1q_vlan=30),
    )
    result = translate_vlan_ids(tree, rename_map={20: 30, 30: None}, named_by_tag=named_by_tag)
    assert result.gone == {"Ethernet1.30": 30}
    assert [(i.name, i.dot1q_vlan) for i in tree.interfaces] == [
        ("Ethernet1.30" if named_by_tag else "Ethernet1.20", 30),
    ]


def test_the_untagged_traffic_of_its_port_is_said() -> None:
    text = _SOURCES["cisco_iosxe_cli"]
    native = text.replace("encapsulation dot1Q 20", "encapsulation dot1Q 20 native")
    for config, times in ((text, 0), (native, 1)):
        job = _run("cisco_iosxe_cli", "cisco_iosxe_cli", config, {20: None})
        said = [w for w in job.warnings if "UNTAGGED traffic" in w]
        assert len(said) == times
        assert "192.0.2.1" not in job.rendered


def test_an_entry_of_the_port_map_for_it_is_said_not_to_be_used() -> None:
    for vlans, times in (({}, 0), ({30: None}, 0), ({20: None}, 1)):
        job = _run("cisco_iosxe_cli", "arista_eos", _SOURCES["cisco_iosxe_cli"], vlans, {
            "GigabitEthernet0/0/1.20": "Ethernet7.20",
        })
        said = [w for w in job.warnings if "was not used" in w]
        assert len(said) == times
        for line in said:
            assert "GigabitEthernet0/0/1.20 -> Ethernet7.20" in line
            assert "VLAN 20" in line
        assert ("Ethernet7.20" in job.rendered) == (not times)
        assert not job.unshown_entries


def test_an_entry_that_drops_it_too_is_not_said() -> None:
    job = _run("cisco_iosxe_cli", "arista_eos", _SOURCES["cisco_iosxe_cli"], {20: None}, {
        "GigabitEthernet0/0/1.20": None,
    })
    assert not [w for w in job.warnings if "was not used" in w]


def test_an_interface_that_is_an_address_alone_is_named() -> None:
    """A Junos ``irb`` unit with an address and nothing else is on its
    VLAN's record when a config is read, and went without a word."""
    text = (
        "set vlans a vlan-id 20\nset vlans a l3-interface irb.20\n"
        "set interfaces irb unit 20 family inet address 192.0.2.1/24\n"
        "set routing-options static route 203.0.113.0/24 next-hop 192.0.2.7\n"
    )
    for target in _TARGETS:
        job = _run("juniper_junos", target, text, {20: None})
        assert "192.0.2.1" not in job.rendered
        assert [w for w in job.warnings if "VLAN 20 was dropped, and with it 192.0.2.1/24" in w]
        assert [w for w in job.warnings if "are not removed" in w and "203.0.113.0/24" in w]


@pytest.mark.parametrize("vlans, stays", [({20: None}, None), ({20: 40}, 40)])
def test_a_group_does_not_bring_it_back(vlans: dict[int, int | None], stays: int | None) -> None:
    """No VLAN has a record here, only the sub-interface a tag.  The body
    of the group was written again as it stood, VLAN 20 in it."""
    text = (
        "set groups G interfaces ge-0/0/1 unit 20 vlan-id 20\n"
        "set groups G interfaces ge-0/0/1 unit 20 family inet address 192.0.2.1/24\n"
        "set apply-groups G\nset interfaces ge-0/0/1 vlan-tagging\n"
    )
    junos = get_codec("juniper_junos")
    job = run_plan_with_overrides(junos, junos, text, vlan_rename_map=vlans)
    assert "vlan-id 20" not in job.rendered
    assert ("192.0.2.1" in job.rendered) == (stays is not None)
    if stays:
        assert f"vlan-id {stays}" in job.rendered


@pytest.mark.parametrize("new", [None, 40])
def test_a_group_that_does_not_name_the_tag_stands(new: int | None) -> None:
    """It says nothing of the VLAN, and may say what the tree does not."""
    text = (
        "set groups G system backup-router 198.51.100.1\n"
        "set groups G system host-name r1\nset apply-groups G\n"
        "set interfaces ge-0/0/1 vlan-tagging\n"
        "set interfaces ge-0/0/1 unit 20 vlan-id 20\n"
        "set interfaces ge-0/0/1 unit 20 family inet address 192.0.2.1/24\n"
    )
    junos = get_codec("juniper_junos")
    job = run_plan_with_overrides(junos, junos, text, vlan_rename_map={20: new})
    assert "set groups G system backup-router 198.51.100.1" in job.rendered
    assert "vlan-id 20" not in job.rendered


def test_the_result_a_transform_fills_has_every_field() -> None:
    """The transform copies its outcome field by field into the result the
    pipeline reads; one left out is lost without an error."""
    from netcanon.migration.canonical.vlan_names import build_vlan_rename_transform

    transform, result = build_vlan_rename_transform({20: None})
    outcome = translate_vlan_ids(_tree(), rename_map={20: None})
    transform(_tree())
    assert result == outcome
    filled = {n for n in VlanRenameResult.model_fields if getattr(outcome, n)}
    assert {"gone", "interfaces", "dropped", "warnings"} <= filled
