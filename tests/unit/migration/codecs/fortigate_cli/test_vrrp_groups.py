"""A FortiOS VRRP group is in the table of its family.

Fortinet, "Adding IPv4 and IPv6 virtual routers to an interface": an IPv4
group is an entry of ``config vrrp`` in the interface's edit; an IPv6
group is an entry of ``config vrrp6`` in the edit's ``config ipv6``,
beside ``set vrip6_link_local``, the virtual link-local address of them
all.  Up to 0.8.1 the renderer wrote ``set vrip6`` in ``config vrrp``,
which has no such setting, and the parser read nothing of ``config
vrrp6``; the read-back of one by the other agreed.

So where a line is, is read here from the text by :func:`_placed`, a
reader that knows ``config``, ``edit``, ``next`` and ``end`` and nothing
of the codec, and what the parser reads is typed as Fortinet prints it.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.fortigate_cli.codec import FortiGateCLICodec
from netcanon.migration.codecs.fortigate_cli.vrrp import in_milliseconds
from netcanon.migration.codecs.registry import get_codec

_CODEC = FortiGateCLICodec()

#: The address of the documentation range each family's groups take.
_ONE, _TWO = "2001:db8:1::12", "2001:db8:1::13"
_SHARED, _OTHER = "fe80::12", "fe80::13"


def _tree(*groups: CanonicalVRRPGroup, **fields: object) -> CanonicalIntent:
    return CanonicalIntent(interfaces=[CanonicalInterface(
        name="port1", vrrp_groups=list(groups), **fields,  # type: ignore[arg-type]
    )])


def _group(vrid: int = 7, **fields: object) -> CanonicalVRRPGroup:
    return CanonicalVRRPGroup(group_id=vrid, **fields)  # type: ignore[arg-type]


def _placed(text: str) -> list[tuple[str, str]]:
    """Each statement of ``port1`` in ``config system interface``, with
    the path of tables and entries it is in inside that edit."""
    stack: list[str] = []
    found: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if stack[:2] == ["system interface", 'edit "port1"'] and line != "next":
            found.append(("/".join(stack[2:]), line))
        if line.startswith("config "):
            stack.append(line[len("config "):])
        elif line.startswith("edit "):
            stack.append(line)
        elif line in ("next", "end"):
            stack.pop()
    assert stack == [], f"a table or an entry is not closed: {stack}"
    return found


def _about_vrrp(text: str) -> list[tuple[str, str]]:
    return [
        (where, line) for where, line in _placed(text)
        if "vrrp" in where or "vrip" in line or "vrrp" in line
    ]


def _said(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if "# review:" in line]


def _export(vrrp: str = "", ipv6: str = "", header: str = "") -> str:
    """An interface as FortiOS prints it, with the statements given."""
    return (
        header
        + "config system interface\n"
        '    edit "port1"\n'
        '        set vdom "root"\n'
        "        set ip 198.51.100.1 255.255.255.0\n"
        + (f"        config vrrp\n{vrrp}        end\n" if vrrp else "")
        + (f"        config ipv6\n{ipv6}        end\n" if ipv6 else "")
        + "    next\n"
        "end\n"
    )


def _entry(vrid: int | str, *settings: str) -> str:
    return (
        f"            edit {vrid}\n"
        + "".join(f"                {line}\n" for line in settings)
        + "            next\n"
    )


def _ipv6(*entries: str, shared: str = "::") -> str:
    return (
        "            set ip6-address 2001:db8:1::1/64\n"
        f"            set vrip6_link_local {shared}\n"
        "            config vrrp6\n" + "".join(entries) + "            end\n"
    )


def _read(text: str) -> tuple[list[CanonicalVRRPGroup], list[str]]:
    tree = _CODEC.parse(text)
    (port,) = tree.interfaces
    return port.vrrp_groups, tree.dropped_tier3_sections


# --- what is written, and where ----------------------------------------------


def test_an_ipv6_group_is_in_config_vrrp6() -> None:
    text = _CODEC.render(_tree(
        _group(virtual_ipv6s=[_ONE, _SHARED], priority=110, preempt=False),
        ipv6_addresses=[CanonicalIPv6Address(ip="2001:db8:1::1", prefix_length=64)],
    ))
    assert _about_vrrp(text) == [
        ("ipv6", f"set vrip6_link_local {_SHARED}"),
        ("ipv6", "config vrrp6"),
        ("ipv6/vrrp6", "edit 7"),
        ("ipv6/vrrp6/edit 7", f"set vrip6 {_ONE}"),
        ("ipv6/vrrp6/edit 7", "set priority 110"),
        ("ipv6/vrrp6/edit 7", "set preempt disable"),
        ("ipv6/vrrp6/edit 7", "set status enable"),
        ("ipv6/vrrp6", "end"),
    ]
    assert _said(text) == []


def test_a_setting_comes_before_the_tables_of_config_ipv6() -> None:
    """An export prints a table's settings first and the tables in it
    after them."""
    text = _CODEC.render(_tree(
        _group(virtual_ipv6s=[_ONE, _SHARED]),
        ipv6_addresses=[
            CanonicalIPv6Address(ip=f"2001:db8:{n}::1", prefix_length=64)
            for n in (1, 2)
        ],
    ))
    assert [line for where, line in _placed(text) if where == "ipv6"] == [
        "set ip6-address 2001:db8:1::1/64",
        f"set vrip6_link_local {_SHARED}",
        "config ip6-extra-addr",
        "config vrrp6",
        "end",
    ]


def test_a_group_of_both_families_is_an_entry_of_each_table() -> None:
    text = _CODEC.render(_tree(_group(
        virtual_ips=["198.51.100.254"], virtual_ipv6s=[_ONE],
        priority=110, authentication="plain:key", track_interfaces=["port2"],
    )))
    placed = _about_vrrp(text)
    assert [line for where, line in placed if where == "vrrp/edit 7"] == [
        "set vrip 198.51.100.254", "set priority 110",
        "set status enable",
    ]
    assert [line for where, line in placed if where == "ipv6/vrrp6/edit 7"] == [
        f"set vrip6 {_ONE}", "set priority 110", "set status enable",
    ]
    key, tracked = _said(text)
    assert "no setting for a VRRP authentication key" in key
    assert "port2" in tracked


def test_an_ipv6_group_makes_no_ipv4_table() -> None:
    placed = _placed(_CODEC.render(_tree(_group(virtual_ipv6s=[_ONE]))))
    assert ("", "config vrrp") not in placed
    assert ("ipv6", "config vrrp6") in placed


def test_an_ipv4_group_makes_no_ipv6_table() -> None:
    placed = _placed(_CODEC.render(_tree(_group(virtual_ips=["198.51.100.254"]))))
    assert ("", "config vrrp") in placed
    assert ("", "config ipv6") not in placed


@pytest.mark.parametrize(("groups", "written", "not_written"), [
    # A second address of a group.
    ([_group(virtual_ipv6s=[_ONE, _TWO])], [_ONE], [_TWO]),
    # A second link-local address of a group, and of another group.
    ([_group(virtual_ipv6s=[_ONE, _SHARED, _OTHER])], [_ONE, _SHARED], [_OTHER]),
    (
        [_group(7, virtual_ipv6s=[_ONE, _SHARED]), _group(8, virtual_ipv6s=[_TWO, _OTHER])],
        [_ONE, _SHARED, _TWO], [_OTHER],
    ),
    # A group with a link-local address alone.
    ([_group(virtual_ipv6s=[_SHARED])], [], [_SHARED]),
])
def test_an_address_with_no_place_is_said(
    groups: list[CanonicalVRRPGroup], written: list[str], not_written: list[str],
) -> None:
    text = _CODEC.render(_tree(*groups))
    in_lines = [line.rsplit(" ", 1)[1] for _, line in _placed(text) if "vrip6" in line]
    assert sorted(in_lines) == sorted(written)
    (said,) = _said(text)
    for address in not_written:
        assert address in said


def test_one_link_local_address_of_two_groups_is_said_by_neither() -> None:
    text = _CODEC.render(_tree(
        _group(7, virtual_ipv6s=[_ONE, _SHARED]), _group(8, virtual_ipv6s=[_TWO, _SHARED]),
    ))
    assert _said(text) == []
    assert text.count("vrip6_link_local") == 1


@pytest.mark.parametrize(("field", "value", "word"), [
    ("track_interfaces", ["port2"], "port2"),
    ("authentication", "plain:key", "authentication"),
])
def test_what_an_ipv6_group_loses_is_said(field: str, value: object, word: str) -> None:
    (said,) = _said(_CODEC.render(_tree(_group(virtual_ipv6s=[_ONE], **{field: value}))))
    assert word in said
    assert "key" not in said.split()


def test_a_group_of_another_protocol_is_said_once() -> None:
    text = _CODEC.render(_tree(_group(
        mode="hsrp", virtual_ips=["198.51.100.254"], virtual_ipv6s=[_ONE],
    )))
    (said,) = _said(text)
    assert "hsrp" in said
    assert [line for _, line in _placed(text) if "vrip" in line] == []


# --- what is read --------------------------------------------------------------


def test_what_fortinet_prints_is_read() -> None:
    groups, rows = _read(_export(
        vrrp=_entry(200, "set vrip 198.51.100.254", "set priority 255"),
        ipv6=_ipv6(
            _entry(220, f"set vrip6 {_ONE}", "set priority 255"), shared=_SHARED,
        ),
    ))
    assert [
        (g.group_id, g.virtual_ips, g.virtual_ipv6s, g.priority) for g in groups
    ] == [
        (200, ["198.51.100.254"], [], 255),
        (220, [], [_ONE, _SHARED], 255),
    ]
    assert rows == []


def test_the_two_entries_of_one_id_are_one_group() -> None:
    groups, rows = _read(_export(
        vrrp=_entry(7, "set vrip 198.51.100.254", "set priority 110"),
        ipv6=_ipv6(_entry(7, f"set vrip6 {_ONE}", "set priority 110")),
    ))
    (group,) = groups
    assert (group.virtual_ips, group.virtual_ipv6s) == (["198.51.100.254"], [_ONE])
    assert rows == []


@pytest.mark.parametrize("other", [
    "set priority 90", "set preempt disable", "set adv-interval 3",
])
def test_two_entries_that_differ_are_the_ipv4_ones_and_a_row(other: str) -> None:
    groups, rows = _read(_export(
        vrrp=_entry(7, "set vrip 198.51.100.254"),
        ipv6=_ipv6(_entry(7, f"set vrip6 {_ONE}", other)),
    ))
    (group,) = groups
    assert (group.priority, group.preempt, group.advertisement_interval) == (100, True, 1)
    (row,) = rows
    assert "port1 vrrp6 7" in row


def test_no_virtual_address_is_not_one() -> None:
    """An export prints ``set vrip6_link_local ::`` on every interface
    that has none."""
    groups, rows = _read(_export(
        ipv6=_ipv6(_entry(7, f"set vrip6 {_ONE}"), _entry(8, "set vrip6 ::")),
    ))
    assert [(g.group_id, g.virtual_ipv6s) for g in groups] == [(7, [_ONE])]
    assert rows == []


def test_a_link_local_address_of_no_group_makes_none() -> None:
    text = _export(ipv6=f"            set vrip6_link_local {_SHARED}\n")
    assert _read(text) == ([], [])


@pytest.mark.parametrize("vrid", ["0", "256", "x", "9" * 4000])
def test_an_id_that_is_none_is_no_group(vrid: str) -> None:
    groups, _ = _read(_export(
        vrrp=_entry(vrid, "set vrip 198.51.100.254"),
        ipv6=_ipv6(_entry(vrid, f"set vrip6 {_ONE}")),
    ))
    assert groups == []


@pytest.mark.parametrize(("four", "expected"), [
    ("set vrip 198.51.100.254", ["198.51.100.254"]), ("", []),
])
def test_the_form_earlier_releases_wrote_is_read(four: str, expected: list[str]) -> None:
    lines = [line for line in (four, f"set vrip6 {_ONE}", "set version 3") if line]
    groups, rows = _read(_export(vrrp=_entry(7, *lines)))
    (group,) = groups
    assert (group.virtual_ips, group.virtual_ipv6s) == (expected, [_ONE])
    assert rows == []


def test_an_entry_that_is_not_in_force_is_left_out() -> None:
    groups, rows = _read(_export(
        vrrp=_entry(7, "set vrip 198.51.100.254", "set status disable")
        + _entry(8, "set vrip 198.51.100.253", "set status enable"),
        ipv6=_ipv6(_entry(9, f"set vrip6 {_ONE}", "set status disable")),
    ))
    assert [g.group_id for g in groups] == [8]
    assert len(rows) == 2
    assert all(is_left_out_row(row) for row in rows)
    assert "interface port1 vrrp 7" in rows[0]
    assert "interface port1 vrrp6 9" in rows[1]


def test_a_watched_destination_of_either_table_is_a_row() -> None:
    _, rows = _read(_export(
        vrrp=_entry(7, "set vrip 198.51.100.254", "set vrdst 203.0.113.9"),
        ipv6=_ipv6(_entry(7, f"set vrip6 {_ONE}", "set vrdst6 2001:db8:9::9")),
    ))
    assert ["set vrdst," in rows[0], "set vrdst6," in rows[1]] == [True, True]
    assert not any("203.0.113.9" in row or "2001:db8:9::9" in row for row in rows)


# --- the interval: seconds, and milliseconds from 7.6.0 ------------------------


@pytest.mark.parametrize(("release", "expected"), [
    ("", False), ("5.6.2", False), ("7.4.8", False), ("7.5.0", False),
    ("7.6.0", True), ("7.6.4", True), ("7.10.1", True), ("8.0.0", True),
    ("10.0.0", True), ("7", False), ("x.y", False),
])
def test_which_releases_keep_milliseconds(release: str, expected: bool) -> None:
    assert in_milliseconds(release) is expected


def _header(release: str) -> str:
    return (
        f"#config-version=FGT60F-{release}-FW-build0001-250101:opmode=0:vdom=0:"
        "user=admin\n" if release else ""
    )


@pytest.mark.parametrize(("release", "stated", "seconds", "rows"), [
    ("7.4.1", "3", 3, 0),
    ("7.4.1", "255", 255, 0),
    ("7.6.1", "1000", 1, 0),
    ("7.6.1", "3000", 3, 0),
    ("7.6.1", "250", 1, 1),
    ("7.6.1", "1500", 2, 1),
    # Past 255 it is milliseconds, whatever the export states.
    ("", "2000", 2, 0),
    ("7.4.1", "2000", 2, 0),
    ("", "3", 3, 0),
    # A number FortiOS does not print is its default.
    ("7.6.1", "x", 1, 0),
    ("7.4.1", "0", 1, 0),
    ("7.6.1", "9" * 4000, 255, 1),
])
def test_the_interval_is_read_in_the_releases_unit(
    release: str, stated: str, seconds: int, rows: int,
) -> None:
    text = _export(
        vrrp=_entry(7, "set vrip 198.51.100.254", f"set adv-interval {stated}"),
        ipv6=_ipv6(_entry(8, f"set vrip6 {_ONE}", f"set adv-interval {stated}")),
        header=_header(release),
    )
    groups, said = _read(text)
    assert [g.advertisement_interval for g in groups] == [seconds, seconds]
    assert len(said) == rows


@pytest.mark.parametrize(("release", "stated"), [("7.4.1", "3"), ("7.6.1", "3000")])
def test_an_interval_goes_back_as_it_came(release: str, stated: str) -> None:
    text = _export(
        vrrp=_entry(7, "set vrip 198.51.100.254", f"set adv-interval {stated}"),
        ipv6=_ipv6(_entry(8, f"set vrip6 {_ONE}", f"set adv-interval {stated}")),
        header=_header(release),
    )
    placed = _placed(_CODEC.render(_CODEC.parse(text)))
    assert [line for _, line in placed if "adv-interval" in line] == [
        f"set adv-interval {stated}",
    ] * 2


def test_another_platforms_interval_is_seconds() -> None:
    tree = _tree(_group(virtual_ips=["198.51.100.254"], advertisement_interval=3))
    tree.source_vendor, tree.source_version = "cisco_iosxe", "17.9.1"
    assert "set adv-interval 3\n" in _CODEC.render(tree)


# --- both ways -----------------------------------------------------------------


def test_what_is_written_is_read_back() -> None:
    before = [
        _group(7, virtual_ips=["198.51.100.254"], virtual_ipv6s=[_ONE, _SHARED]),
        _group(8, virtual_ipv6s=[_TWO, _SHARED], priority=90, preempt=False),
        _group(9, virtual_ips=["198.51.100.253"], advertisement_interval=5),
    ]
    (port,) = _CODEC.parse(_CODEC.render(_tree(*before))).interfaces
    by_id = {group.group_id: group for group in port.vrrp_groups}
    assert by_id == {group.group_id: group for group in before}


def test_a_junos_group_of_ipv6_is_an_entry_of_config_vrrp6() -> None:
    source = (
        "set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8:1::1/64 "
        f"vrrp-inet6-group 7 virtual-inet6-address {_ONE}\n"
        "set interfaces ge-0/0/1 unit 0 family inet6 address 2001:db8:1::1/64 "
        f"vrrp-inet6-group 7 virtual-link-local-address {_SHARED}\n"
    )
    tree = get_codec("juniper_junos").parse(source)
    tree.interfaces[0].name = "port1"
    lines = [line for _, line in _about_vrrp(_CODEC.render(tree)) if "vrip" in line]
    assert lines == [f"set vrip6_link_local {_SHARED}", f"set vrip6 {_ONE}"]
