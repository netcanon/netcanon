"""VRRP on IOS-XE over NETCONF: what is read, what is written, and what
is said.

Up to 0.8.1 the NETCONF codec neither read nor wrote a VRRP group: a
document's groups were in no output, and a NETCONF output had none of
the source's.  OpenConfig models VRRP under the address it serves
(``openconfig-if-ip``, ``address/vrrp/vrrp-group``, revision
2026-10-05): ``virtual-router-id`` 1-255, ``virtual-address``,
``priority`` 1-254, ``preempt``, ``preempt-delay``, ``accept-mode``,
``advertisement-interval`` 1-4095 centiseconds, and
``interface-tracking`` with ``track-interface`` and
``priority-decrement``.  Cisco's IOS-XE deviations mark ``accept-mode``
not supported and leave the rest.

Now a group is read from each address, IPv4 and IPv6 merged by id as
the IOS-XE CLI states one group of both families, and written under
the address whose subnet holds its first virtual address.  A leaf the
tree has no field for, at a value that does something, is counted in a
row that shows no value; a number out of its YANG range is refused.
OpenConfig holds one ``priority-decrement`` a group and the tree one a
tracked interface: it is read onto each interface the group tracks,
and written where they share one.  What the target cannot be told -- a
group of another protocol, an id, priority or interval out of range,
decrements its tracked interfaces do not share, a description, a key,
a MAC -- is left out under a ``review:`` comment that names the group
and never a value, and the job says it.

The documents are typed by hand, with what each states; an output is
read as text by a reader of the test's own as well as by the parser.
"""

from __future__ import annotations

import re
from xml.etree import ElementTree as ET

import pytest

from netcanon.migration._said import said_while_rendering
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

IF = "http://openconfig.net/yang/interfaces"
IP = "http://openconfig.net/yang/interfaces/ip"


def _address(ip: str, prefix: int, vrrp: str = "") -> str:
    return (
        f"<address><ip>{ip}</ip><config><ip>{ip}</ip>"
        f"<prefix-length>{prefix}</prefix-length></config>{vrrp}</address>"
    )


def _group(gid: str, *config: str, tracking: str = "") -> str:
    return (
        f"<vrrp><vrrp-group><virtual-router-id>{gid}</virtual-router-id>"
        f"<config><virtual-router-id>{gid}</virtual-router-id>{''.join(config)}"
        f"</config>{tracking}</vrrp-group></vrrp>"
    )


def _doc(v4: str = "", v6: str = "") -> str:
    """A ``<get-config>`` reply of one interface, ``GigabitEthernet1``,
    whose subinterface 0 holds the IPv4 addresses *v4* and the IPv6
    addresses *v6*."""
    families = ""
    if v4:
        families += f'<ipv4 xmlns="{IP}"><addresses>{v4}</addresses></ipv4>'
    if v6:
        families += f'<ipv6 xmlns="{IP}"><addresses>{v6}</addresses></ipv6>'
    return (
        '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">'
        f'<interfaces xmlns="{IF}"><interface><name>GigabitEthernet1</name>'
        "<config><name>GigabitEthernet1</name></config>"
        "<subinterfaces><subinterface><index>0</index>"
        f"{families}</subinterface></subinterfaces></interface></interfaces>"
        "</data>\n"
    )


#: A document whose groups use every leaf the codec reads.
DOC = _doc(
    v4=_address(
        "10.0.0.2", 24,
        _group(
            "10",
            "<virtual-address>10.0.0.1</virtual-address>",
            "<priority>110</priority>",
            "<preempt>false</preempt>",
            "<advertisement-interval>250</advertisement-interval>",
            tracking=(
                "<interface-tracking><config>"
                "<track-interface>GigabitEthernet2</track-interface>"
                "<priority-decrement>20</priority-decrement>"
                "</config></interface-tracking>"
            ),
        ),
    )
    + _address(
        "10.1.0.2", 24,
        _group("20", "<virtual-address>10.1.0.1</virtual-address>"),
    ),
    v6=_address(
        "2001:db8::2", 64,
        _group("10", "<virtual-address>2001:db8::1</virtual-address>"),
    ),
)

#: What :data:`DOC` states, group by group.  The interval is 250
#: centiseconds, which is 2.5 seconds: the tree holds whole seconds,
#: and the nearest is 3.  Group 20 states nothing but its address, and
#: has OpenConfig's defaults.
DOC_STATES = [
    {
        "group_id": 10, "mode": "vrrp", "virtual_ips": ["10.0.0.1"],
        "virtual_ipv6s": ["2001:db8::1"], "priority": 110, "preempt": False,
        "advertisement_interval": 3, "track_interfaces": ["GigabitEthernet2"],
        "track_decrements": {"GigabitEthernet2": 20},
    },
    {
        "group_id": 20, "mode": "vrrp", "virtual_ips": ["10.1.0.1"],
        "virtual_ipv6s": [], "priority": 100, "preempt": True,
        "advertisement_interval": 1, "track_interfaces": [],
        "track_decrements": {},
    },
]


def _groups(tree: CanonicalIntent) -> list[dict]:
    keys = DOC_STATES[0].keys()
    return [
        {key: getattr(group, key) for key in keys}
        for iface in tree.interfaces
        for group in iface.vrrp_groups
    ]


def _written(text: str) -> dict[str, list[dict[str, list[str]]]]:
    """Each address of a NETCONF output, by its ``ip``, with the
    ``config`` leaves of each VRRP group under it -- read by the test's
    own walk of the XML, not by the codec's parser."""
    root = ET.fromstring(text)
    found: dict[str, list[dict[str, list[str]]]] = {}
    for address in root.iter(f"{{{IP}}}address"):
        ip = address.findtext(f"{{{IP}}}ip")
        groups = []
        for group in address.iter(f"{{{IP}}}vrrp-group"):
            leaves: dict[str, list[str]] = {}
            for leaf in group.iter():
                if len(leaf) == 0 and leaf.text and leaf.text.strip():
                    name = leaf.tag.split("}", 1)[1]
                    leaves.setdefault(name, []).append(leaf.text.strip())
            groups.append(leaves)
        found[ip] = groups
    return found


def _comments(text: str) -> list[str]:
    return [
        line.strip()[4:-3].strip()
        for line in text.splitlines()
        if line.strip().startswith("<!-- review:")
    ]


# --- read ------------------------------------------------------------------


def test_a_group_is_read_from_each_address_and_merged_by_id() -> None:
    tree = get_codec("cisco_iosxe").parse(DOC)
    assert _groups(tree) == DOC_STATES
    assert not [r for r in tree.dropped_tier3_sections if "vrrp" in r]


@pytest.mark.parametrize(
    ("leaf", "where"),
    [
        ("<preempt-delay>30</preempt-delay>", "config"),
        ("<accept-mode>true</accept-mode>", "config"),
        ("<virtual-link-local>fe80::1</virtual-link-local>", "config"),
        ("<virtual-address>not-an-address</virtual-address>", "config"),
        ("<priority-decrement>20</priority-decrement>", "tracking"),
    ],
)
def test_a_leaf_the_tree_does_not_hold_is_counted(leaf: str, where: str) -> None:
    if where == "config":
        vrrp = _group("20", "<virtual-address>10.1.0.1</virtual-address>", leaf)
    else:
        vrrp = _group(
            "20", "<virtual-address>10.1.0.1</virtual-address>",
            tracking=f"<interface-tracking><config>{leaf}</config></interface-tracking>",
        )
    tree = get_codec("cisco_iosxe").parse(_doc(v4=_address("10.1.0.2", 24, vrrp)))
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("interfaces vrrp:")]
    assert rows == [
        "interfaces vrrp: 1 VRRP group(s) with a preempt-delay, accept-mode, "
        "priority-decrement, virtual address or other setting this codec "
        "does not read; not translated"
    ]
    # The row shows no value of the leaf.
    assert "fe80" not in rows[0] and "not-an-address" not in rows[0]
    # The group itself is read; an address that is not one is not.
    assert [g.virtual_ips for i in tree.interfaces for g in i.vrrp_groups] == [["10.1.0.1"]]


_ROW = (
    "interfaces vrrp: 1 VRRP group(s) with a preempt-delay, accept-mode, "
    "priority-decrement, virtual address or other setting this codec "
    "does not read; not translated"
)


def _tracking(*leaves: str) -> str:
    return f"<interface-tracking><config>{''.join(leaves)}</config></interface-tracking>"


@pytest.mark.parametrize(
    "decrement",
    ["", "<priority-decrement>0</priority-decrement>"],
    ids=["OpenConfig's default", "stated"],
)
def test_a_tracking_at_a_decrement_of_0_is_counted(decrement: str) -> None:
    """A decrement of 0 lowers no priority, and the tree holds 1-255: the
    interface is tracked with no decrement, which a target writes as its
    own default, and the group is counted in the row."""
    vrrp = _group(
        "20", "<virtual-address>10.1.0.1</virtual-address>",
        tracking=_tracking("<track-interface>GigabitEthernet2</track-interface>", decrement),
    )
    tree = get_codec("cisco_iosxe").parse(_doc(v4=_address("10.1.0.2", 24, vrrp)))
    assert [r for r in tree.dropped_tier3_sections if r.startswith("interfaces vrrp:")] == [_ROW]
    assert [
        (g.track_interfaces, g.track_decrements) for i in tree.interfaces for g in i.vrrp_groups
    ] == [(["GigabitEthernet2"], {})]


def test_the_first_entry_of_an_id_gives_an_interface_its_decrement() -> None:
    """One group of both families is two entries, each with its own
    tracking.  An interface the second gives another decrement keeps
    the first's, and the second is counted; an interface only the
    second tracks takes its decrement."""
    def entry(vip: str, name: str, decrement: int) -> str:
        return _group(
            "10", f"<virtual-address>{vip}</virtual-address>",
            tracking=_tracking(
                f"<track-interface>{name}</track-interface>",
                f"<priority-decrement>{decrement}</priority-decrement>",
            ),
        )

    codec = get_codec("cisco_iosxe")
    tree = codec.parse(_doc(
        v4=_address("10.0.0.2", 24, entry("10.0.0.1", "GigabitEthernet2", 20)),
        v6=_address("2001:db8::2", 64, entry("2001:db8::1", "GigabitEthernet2", 30)),
    ))
    assert [g.track_decrements for i in tree.interfaces for g in i.vrrp_groups] == [
        {"GigabitEthernet2": 20},
    ]
    assert [r for r in tree.dropped_tier3_sections if r.startswith("interfaces vrrp:")] == [_ROW]

    tree = codec.parse(_doc(
        v4=_address("10.0.0.2", 24, entry("10.0.0.1", "GigabitEthernet2", 20)),
        v6=_address("2001:db8::2", 64, entry("2001:db8::1", "GigabitEthernet3", 30)),
    ))
    assert [g.track_decrements for i in tree.interfaces for g in i.vrrp_groups] == [
        {"GigabitEthernet2": 20, "GigabitEthernet3": 30},
    ]
    assert not [r for r in tree.dropped_tier3_sections if "vrrp" in r]


@pytest.mark.parametrize(
    "leaf",
    [
        "<preempt-delay>0</preempt-delay>",
        "<accept-mode>false</accept-mode>",
    ],
)
def test_a_leaf_at_its_default_is_not_counted(leaf: str) -> None:
    vrrp = _group("20", "<virtual-address>10.1.0.1</virtual-address>", leaf)
    tree = get_codec("cisco_iosxe").parse(_doc(v4=_address("10.1.0.2", 24, vrrp)))
    assert not [r for r in tree.dropped_tier3_sections if "vrrp" in r]


@pytest.mark.parametrize(
    "config",
    [
        "<virtual-router-id>0</virtual-router-id>",
        "<virtual-router-id>256</virtual-router-id>",
        "<virtual-router-id>ten</virtual-router-id>",
        # Arabic-Indic digits, which int() would read as 10.
        "<virtual-router-id>\u0661\u0660</virtual-router-id>",
        "<priority>0</priority>",
        "<priority>255</priority>",
        "<advertisement-interval>0</advertisement-interval>",
        "<advertisement-interval>4096</advertisement-interval>",
        "<advertisement-interval>99999999999999999999</advertisement-interval>",
        "<preempt>yes</preempt>",
        "<accept-mode>1</accept-mode>",
        "<preempt-delay>3601</preempt-delay>",
    ],
)
def test_a_value_no_device_prints_is_refused(config: str) -> None:
    vrrp = (
        "<vrrp><vrrp-group><virtual-router-id>10</virtual-router-id>"
        f"<config>{config}<virtual-address>10.0.0.1</virtual-address></config>"
        "</vrrp-group></vrrp>"
    )
    with pytest.raises(ParseError, match="VRRP"):
        get_codec("cisco_iosxe").parse(_doc(v4=_address("10.0.0.2", 24, vrrp)))


def test_a_group_with_no_id_is_refused() -> None:
    vrrp = (
        "<vrrp><vrrp-group><config><virtual-address>10.0.0.1</virtual-address>"
        "</config></vrrp-group></vrrp>"
    )
    with pytest.raises(ParseError, match="virtual-router-id"):
        get_codec("cisco_iosxe").parse(_doc(v4=_address("10.0.0.2", 24, vrrp)))


def test_the_list_key_stands_for_an_id_the_config_leaves_out() -> None:
    vrrp = (
        "<vrrp><vrrp-group><virtual-router-id>7</virtual-router-id>"
        "<config><virtual-address>10.0.0.1</virtual-address></config>"
        "</vrrp-group></vrrp>"
    )
    tree = get_codec("cisco_iosxe").parse(_doc(v4=_address("10.0.0.2", 24, vrrp)))
    assert [g.group_id for i in tree.interfaces for g in i.vrrp_groups] == [7]


# --- write -----------------------------------------------------------------


def test_a_group_is_written_under_the_address_that_serves_it() -> None:
    codec = get_codec("cisco_iosxe")
    with said_while_rendering() as said:
        text = codec.render(codec.parse(DOC))
    assert _written(text) == {
        "10.0.0.2": [{
            "virtual-router-id": ["10", "10"],
            "virtual-address": ["10.0.0.1"],
            "priority": ["110"],
            "preempt": ["false"],
            "advertisement-interval": ["300"],
            "track-interface": ["GigabitEthernet2"],
            "priority-decrement": ["20"],
        }],
        "10.1.0.2": [{
            "virtual-router-id": ["20", "20"],
            "virtual-address": ["10.1.0.1"],
            "priority": ["100"],
            "preempt": ["true"],
            "advertisement-interval": ["100"],
        }],
        "2001:db8::2": [{
            "virtual-router-id": ["10", "10"],
            "virtual-address": ["2001:db8::1"],
            "priority": ["110"],
            "preempt": ["false"],
            "advertisement-interval": ["300"],
            "track-interface": ["GigabitEthernet2"],
            "priority-decrement": ["20"],
        }],
    }
    assert "accept-mode" not in text
    # The tracking is written with its decrement, and nothing is said.
    assert _comments(text) == [] and said == []
    # And it reads back as it was read, the interval now whole.
    assert _groups(codec.parse(text)) == DOC_STATES


def _tree(*groups: CanonicalVRRPGroup, v6: bool = True) -> CanonicalIntent:
    iface = CanonicalInterface(
        name="GigabitEthernet1",
        ipv4_addresses=[CanonicalIPv4Address(ip="10.0.0.2", prefix_length=24)],
        ipv6_addresses=(
            [CanonicalIPv6Address(ip="2001:db8::2", prefix_length=64)] if v6 else []
        ),
        vrrp_groups=list(groups),
    )
    return CanonicalIntent(interfaces=[iface])


#: Each group the target cannot be told whole, with the comment line
#: the output carries for it, typed by hand.  None of them holds a
#: value of a description, a key or a MAC.
SAID: list[tuple[str, CanonicalVRRPGroup, list[str], bool]] = [
    (
        "hsrp",
        CanonicalVRRPGroup(group_id=40, mode="hsrp", virtual_ips=["10.0.0.40"]),
        ["review: hsrp group 40 is not written: the OpenConfig model this "
         "codec writes has VRRP only"],
        False,
    ),
    (
        "carp",
        CanonicalVRRPGroup(group_id=41, mode="carp", virtual_ips=["10.0.0.41"]),
        ["review: carp group 41 is not written: the OpenConfig model this "
         "codec writes has VRRP only"],
        False,
    ),
    (
        "id out of range",
        CanonicalVRRPGroup(group_id=300, virtual_ips=["10.0.0.30"]),
        ["review: VRRP group 300 is not written: a VRRP group id is 1-255"],
        False,
    ),
    (
        "id 0",
        CanonicalVRRPGroup(group_id=0, virtual_ips=["10.0.0.30"]),
        ["review: VRRP group 0 is not written: a VRRP group id is 1-255"],
        False,
    ),
    (
        "no virtual address",
        CanonicalVRRPGroup(group_id=5),
        ["review: VRRP group 5 is not written: it has no virtual address"],
        False,
    ),
    (
        "owner priority",
        CanonicalVRRPGroup(group_id=6, virtual_ips=["10.0.0.6"], priority=255),
        ["review: VRRP group 6: priority 255 is not written (OpenConfig's "
         "range is 1-254), so the device's default applies"],
        True,
    ),
    (
        "priority 0",
        CanonicalVRRPGroup(group_id=6, virtual_ips=["10.0.0.6"], priority=0),
        ["review: VRRP group 6: priority 0 is not written (OpenConfig's "
         "range is 1-254), so the device's default applies"],
        True,
    ),
    (
        "long interval",
        CanonicalVRRPGroup(group_id=7, virtual_ips=["10.0.0.7"], advertisement_interval=41),
        ["review: VRRP group 7: an advertisement interval of 41 seconds is "
         "not written (OpenConfig's range is 1-4095 centiseconds)"],
        True,
    ),
    (
        "description, key and MAC",
        CanonicalVRRPGroup(
            group_id=8, virtual_ips=["10.0.0.8"],
            description="core -- gw --> <!-- x",
            authentication="text:fakeVrrpKey",
            virtual_mac="00:00:5e:00:01:08",
        ),
        ["review: VRRP group 8: its description, authentication, virtual MAC "
         "is not written (OpenConfig's VRRP config has no leaf for it)"],
        True,
    ),
    (
        "a tracked interface with no decrement",
        CanonicalVRRPGroup(
            group_id=11, virtual_ips=["10.0.0.11"],
            track_interfaces=["GigabitEthernet2", "GigabitEthernet3"],
            track_decrements={"GigabitEthernet2": 20},
        ),
        ["review: VRRP group 11: its tracked interfaces are written with no "
         "priority-decrement (no decrement is held for one of them, and "
         "OpenConfig's default of 0 changes no priority); set it on the device"],
        True,
    ),
    (
        "decrements that differ",
        CanonicalVRRPGroup(
            group_id=12, virtual_ips=["10.0.0.12"],
            track_interfaces=["GigabitEthernet2", "GigabitEthernet3"],
            track_decrements={"GigabitEthernet2": 20, "GigabitEthernet3": 30},
        ),
        ["review: VRRP group 12: its tracked interfaces are written with no "
         "priority-decrement (OpenConfig holds one decrement a group, and "
         "theirs differ, and OpenConfig's default of 0 changes no priority); "
         "set it on the device"],
        True,
    ),
    (
        "decrement 255",
        CanonicalVRRPGroup(
            group_id=13, virtual_ips=["10.0.0.13"],
            track_interfaces=["GigabitEthernet2"],
            track_decrements={"GigabitEthernet2": 255},
        ),
        ["review: VRRP group 13: its tracked interfaces are written with no "
         "priority-decrement (the decrement is outside OpenConfig's 0-254, "
         "and OpenConfig's default of 0 changes no priority); set it on the "
         "device"],
        True,
    ),
    (
        "IPv6 with no IPv6 address",
        CanonicalVRRPGroup(group_id=9, virtual_ips=["10.0.0.9"], virtual_ipv6s=["2001:db8::9"]),
        ["review: VRRP group 9: its IPv6 virtual addresses are not written, "
         "as the interface has no IPv6 address for them to sit under"],
        True,
    ),
]


@pytest.mark.parametrize(
    ("name", "group", "lines", "written"), SAID, ids=[s[0] for s in SAID],
)
def test_what_is_not_written_is_said(
    name: str, group: CanonicalVRRPGroup, lines: list[str], written: bool,
) -> None:
    codec = get_codec("cisco_iosxe")
    with said_while_rendering() as said:
        text = codec.render(_tree(group, v6=name != "IPv6 with no IPv6 address"))
    assert _comments(text) == lines
    assert len(said) == len(lines)
    groups = [g for gs in _written(text).values() for g in gs]
    assert bool(groups) is written
    for value in ("fakeVrrpKey", "00:00:5e:00:01:08", "core", "10.0.0.40", "10.0.0.41"):
        assert value not in text
    if written:
        leaves = groups[0]
        assert leaves["virtual-router-id"] == [str(group.group_id)] * 2
        assert "priority" not in leaves or 1 <= int(leaves["priority"][0]) <= 254
        assert all(1 <= int(v) <= 4095 for v in leaves.get("advertisement-interval", []))
        assert "priority-decrement" not in leaves
        assert leaves.get("track-interface", []) == group.track_interfaces


def test_a_virtual_address_in_no_subnet_goes_under_the_primary() -> None:
    iface = CanonicalInterface(
        name="GigabitEthernet1",
        ipv4_addresses=[
            CanonicalIPv4Address(ip="10.9.0.2", prefix_length=24, is_secondary=True),
            CanonicalIPv4Address(ip="10.0.0.2", prefix_length=24),
        ],
        vrrp_groups=[CanonicalVRRPGroup(group_id=3, virtual_ips=["192.0.2.1"])],
    )
    text = get_codec("cisco_iosxe").render(CanonicalIntent(interfaces=[iface]))
    assert [ip for ip, groups in _written(text).items() if groups] == ["10.0.0.2"]


# --- through the pipeline ----------------------------------------------------

#: An IOS-XE CLI interface with VRRP of both families, a group on a
#: secondary subnet, and an HSRP group.
CLI = """hostname r1
interface GigabitEthernet1
 ip address 10.0.0.2 255.255.255.0
 ip address 10.1.0.2 255.255.255.0 secondary
 ipv6 address 2001:db8::2/64
 vrrp 10 ip 10.0.0.1
 vrrp 10 ipv6 2001:db8::1
 vrrp 10 priority 110
 vrrp 10 timers advertise 3
 vrrp 20 ip 10.1.0.1
 no vrrp 20 preempt
 standby 40 ip 10.0.0.40
!
"""


def test_a_cli_job_onto_netconf_writes_vrrp_and_says_hsrp() -> None:
    source = get_codec("cisco_iosxe_cli")
    tree = source.parse(CLI)
    assert sorted(
        (g.mode, g.group_id) for i in tree.interfaces for g in i.vrrp_groups
    ) == [("hsrp", 40), ("vrrp", 10), ("vrrp", 20)]
    job = run_plan(source, get_codec("cisco_iosxe"), CLI)
    assert job.status == MigrationJobStatus.partial
    text = job.rendered or ""
    written = _written(text)
    assert [g["virtual-address"] for g in written["10.0.0.2"]] == [["10.0.0.1"]]
    assert [g["virtual-address"] for g in written["10.1.0.2"]] == [["10.1.0.1"]]
    assert [g["virtual-address"] for g in written["2001:db8::2"]] == [["2001:db8::1"]]
    assert written["10.1.0.2"][0]["preempt"] == ["false"]
    assert written["10.0.0.2"][0]["advertisement-interval"] == ["300"]
    assert "10.0.0.40" not in text
    assert _comments(text) == [
        "review: hsrp group 40 is not written: the OpenConfig model this "
        "codec writes has VRRP only"
    ]
    assert any(
        w.startswith("Review: interface GigabitEthernet1 -- hsrp group 40")
        for w in job.warnings
    )


#: The line each target that holds a tracked interface's decrement
#: writes for :data:`DOC`'s group 10, typed by hand.
DECREMENT_WRITTEN = {
    "cisco_iosxe_cli": re.compile(r"^ vrrp 10 track \d+ decrement 20$", re.MULTILINE),
    "arista_eos": re.compile(
        r"^track TRACK1 interface GigabitEthernet2 line-protocol$(?:.*\n)+?"
        r"   vrrp 10 tracked-object TRACK1 decrement 20$",
        re.MULTILINE,
    ),
    "juniper_junos": re.compile(
        r"^set interfaces GigabitEthernet1 unit 0 family inet address 10\.0\.0\.2/24 "
        r"vrrp-group 10 track interface GigabitEthernet2 priority-cost 20$",
        re.MULTILINE,
    ),
}


@pytest.mark.parametrize("target", sorted(DECREMENT_WRITTEN))
def test_a_netconf_decrement_reaches_the_targets_that_hold_one(target: str) -> None:
    job = run_plan(get_codec("cisco_iosxe"), get_codec(target), DOC)
    assert DECREMENT_WRITTEN[target].search(job.rendered or ""), job.rendered


def test_a_cli_decrement_is_written_over_netconf() -> None:
    cli = CLI.replace(
        "interface GigabitEthernet1\n",
        "track 1 interface GigabitEthernet2 line-protocol\n!\ninterface GigabitEthernet1\n",
    ).replace(" vrrp 20 ip", " vrrp 10 track 1 decrement 20\n vrrp 20 ip")
    job = run_plan(get_codec("cisco_iosxe_cli"), get_codec("cisco_iosxe"), cli)
    written = _written(job.rendered or "")
    for ip in ("10.0.0.2", "2001:db8::2"):
        assert written[ip][0]["track-interface"] == ["GigabitEthernet2"], ip
        assert written[ip][0]["priority-decrement"] == ["20"], ip
    # Only the HSRP group is said.
    assert len(_comments(job.rendered or "")) == 1


def test_a_netconf_job_onto_the_cli_keeps_its_groups() -> None:
    job = run_plan(get_codec("cisco_iosxe"), get_codec("cisco_iosxe_cli"), DOC)
    text = job.rendered or ""
    for line in (
        "vrrp 10 ip 10.0.0.1",
        "vrrp 10 priority 110",
        "no vrrp 10 preempt",
        "vrrp 20 ip 10.1.0.1",
    ):
        assert f" {line}\n" in text, line
    # The CLI has an IPv6 group in version 3 alone, whose primary address
    # is link-local, and the document states none.
    assert [line for line in text.splitlines() if "2001:db8::1 " in line] == [
        " ! review: vrrp 10: the IPv6 virtual address 2001:db8::1 is not "
        "written: an IPv6 group of IOS-XE needs a link-local virtual address, "
        "and the source states none",
    ]
    assert job.status == MigrationJobStatus.partial
