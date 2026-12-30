"""
What stands behind the next hop of a static route line, on NX-OS, EOS and IOS XR.

Up to 0.9.0 an NX-OS preference behind ``name`` or ``tag`` was lost, so a
backup route became the equal of the route it stands behind, and on IOS XR
the number after ``metric`` or ``vrflabel`` was the distance and the word
itself could be the route's interface.  On EOS the distance behind ``label
<n>`` was lost, and ``Nexthop-Group`` was an interface.  All of it in jobs
that could say ``completed``.

The first test builds each line from fields it chose itself, in an order the
vendor's page allows, and asks the parser for those fields back: it has no
part in how the parser reads a line.
"""

from __future__ import annotations

import random

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HOLDS = "; the job is partial for this"


def _nxos(lines: list[str], vrf: str = "") -> str:
    """An NX-OS config with *lines* at the top level, or in *vrf*."""
    inside = "".join(f"  {line}\n" for line in lines) if vrf else ""
    after = "" if vrf else "".join(f"{line}\n" for line in lines)
    return (
        f"hostname n1\nvrf context {vrf or 'R'}\n  rd 1:1\n{inside}"
        "interface Ethernet1/2\n  no switchport\n  ip address 192.0.2.3/24\n  no shutdown\n"
        f"{after}"
    )


def _eos(lines: list[str], vrf: str = "") -> str:
    """An EOS config with *lines*, each from the destination on, as the
    routes of the global table or of *vrf*."""
    where = f"vrf {vrf} " if vrf else ""
    routes = "".join(
        f"{'ipv6' if ':' in line.split()[0] else 'ip'} route {where}{line}\n" for line in lines
    )
    declared = f"vrf instance {vrf}\n!\n" if vrf else ""
    return (
        f"hostname e1\n!\n{declared}interface Ethernet2\n   no switchport\n   ip address 192.0.2.3/24\n!\n"
        f"{routes}!\nip routing\n!\nend\n"
    )


def _iosxr(lines: list[str], vrf: str = "", family: str = "ipv4") -> str:
    """An IOS XR config with *lines* below ``router static``."""
    pad = " " if vrf else ""
    head = f" vrf {vrf}\n" if vrf else ""
    tail = " !\n" if vrf else ""
    inside = "".join(f"{pad}  {line}\n" for line in lines)
    return (
        "hostname x1\ninterface GigabitEthernet0/0/0/1\n ipv4 address 192.0.2.3 255.255.255.0\n!\n"
        f"router static\n{head}{pad} address-family {family} unicast\n{inside}{pad} !\n{tail}!\nend\n"
    )


def _job(source: str, text: str, target: str = "arista_eos") -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _rows(source: str, text: str) -> list[str]:
    """The rows of static routing, of the parse alone."""
    head = "router static: " if source == "cisco_iosxr" else "ip route: "
    return [r for r in get_codec(source).parse(text).dropped_tier3_sections if r.startswith(head)]


# ---------------------------------------------------------------------------
# A line made of fields gives those fields back
# ---------------------------------------------------------------------------

_INTERFACES = {
    "cisco_nxos": ["Ethernet1/2", "ethernet 2/1", "Vlan10", "vlan 20", "port-channel 7", "null 0"],
    "arista_eos": ["Ethernet5", "Ethernet 5", "Ethernet5/1.100", "Vlan10", "Port-Channel 7", "Null0", "Management1"],
    "cisco_iosxr": ["GigabitEthernet0/0/0/1", "Bundle-Ether 10", "BVI5", "Null 0", "tunnel-ip7"],
}


def _made(source: str, family: int, rng: random.Random, n: int) -> tuple[str, tuple]:
    """One line below the destination's keyword, and what it states:
    ``(destination, gateway, interface, distance)`` and the options that
    get a row."""
    wide = family == 6
    prefix = f"2001:db8:{n:x}::/48" if wide else f"10.{n // 256}.{n % 256}.0/24"
    hop = f"2001:db8::{rng.randrange(1, 99)}" if wide else f"192.0.2.{rng.randrange(1, 99)}"
    form = rng.choice(["address", "interface", "both"])
    interface = "" if form == "address" else rng.choice(_INTERFACES[source])
    gateway = "" if form == "interface" else hop
    words = [prefix, *[w for w in (interface, gateway) if w]]
    distance = rng.choice([0, 0, 1, 77, 200, 254])

    def maybe(word: str, value: str) -> list[str]:
        if rng.random() < 0.6:
            return []
        used.append(word)
        return [f"{word} {value}".strip()]

    used: list[str] = []
    number = lambda: str(rng.randrange(1, 500))  # noqa: E731
    text = lambda: rng.choice(["LAB", "7", "metric9", "to-core", "vrf-b"])  # noqa: E731
    stated = [str(distance)] if distance else []
    if source == "cisco_nxos":
        before = [*maybe("name", text()), *maybe("tag", number())]
        # Its command reference has the preference ahead of them as well.
        words += [*before, *stated] if rng.random() < 0.7 else [*stated, *before]
        words += maybe("track", number())
    elif source == "arista_eos":
        words += maybe("label", number())
        before = [*maybe("tag", number()), *maybe("name", text())]
        words += [*stated, *before] if rng.random() < 0.7 else [*before, *stated]
        words += maybe("track", rng.choice(["bfd", number()]))
    else:
        words += [*maybe("track", text()), *maybe("tunnel-id", number()), *maybe("vrflabel", number())]
        words += [*stated, *maybe("metric", number())]
        words += [*maybe("description", text()), *maybe("tag", number()), *maybe("permanent", "")]
    said = {"track", "tunnel-id", "vrflabel", "metric", "label"} & set(used)
    return " ".join(words), ((prefix, gateway, interface.replace(" ", ""), distance), said)


@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize("family", [4, 6])
@pytest.mark.parametrize("source", ["cisco_nxos", "cisco_iosxr", "arista_eos"])
def test_a_line_gives_back_what_it_was_made_of(source: str, family: int, vrf: str) -> None:
    rng = random.Random(f"{source} {family} {vrf}")
    made = [_made(source, family, rng, n) for n in range(1500)]
    if source == "cisco_nxos":
        head = "ip route" if family == 4 else "ipv6 route"
        text = _nxos([f"{head} {line}" for line, _ in made], vrf)
    elif source == "arista_eos":
        text = _eos([line for line, _ in made], vrf)
    else:
        text = _iosxr([line for line, _ in made], vrf, f"ipv{family}")
    read = get_codec(source).parse(text).static_routes
    assert [(r.destination, r.gateway, r.interface, r.metric, r.vrf) for r in read] == [
        (*fields, vrf) for _, (fields, _) in made
    ]
    rows = _rows(source, text)
    for word in ("track", "tunnel-id", "vrflabel", "metric", "label"):
        count = sum(word in said for _, (_, said) in made)
        assert [r for r in rows if f"route(s) with {word}: " in r] == [
            r for r in rows if f": {count} route(s) with {word}: " in r
        ]
        assert any(f"route(s) with {word}: " in r for r in rows) == bool(count), word
    assert not any("not read" in r for r in rows)
    # The draw held every kind of line it is meant to hold.
    assert {d for _, ((_, _, _, d), _) in made} == {0, 1, 77, 200, 254}
    assert {(bool(g), bool(i)) for _, ((_, g, i, _), _) in made} == {
        (True, False), (False, True), (True, True),
    }


# ---------------------------------------------------------------------------
# The distance: what is one, and what is none
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize(("words", "distance"), [
    ("200", 200), ("name B 200", 200), ("tag 5 200", 200), ("name B tag 5 200", 200),
    ("200 name B", 200), ("200 tag 5", 200),
    # A number that belongs to a word before it.
    ("tag 5", 0), ("name 7", 0), ("track 1", 0), ("name 7 tag 5 track 1", 0),
])
def test_an_nxos_preference_is_the_number_with_no_word(words: str, distance: int, vrf: str) -> None:
    for line in (
        f"ip route 10.9.0.0/16 192.0.2.1 {words}",
        f"ipv6 route 2001:db8:9::/48 2001:db8::1 {words}",
    ):
        [route] = get_codec("cisco_nxos").parse(_nxos([line], vrf)).static_routes
        assert (route.metric, route.interface, route.vrf) == (distance, "", vrf), line


@pytest.mark.parametrize("target", [
    "arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "dell_os10",
    "juniper_junos", "vyos",
])
def test_an_nxos_backup_route_stays_behind(target: str) -> None:
    """The output, read again: the second route has its distance."""
    lines = ["ip route 10.9.0.0/16 192.0.2.1", "ip route 10.9.0.0/16 192.0.2.2 name BACKUP tag 5 200"]
    job = _job("cisco_nxos", _nxos(lines), target)
    again = get_codec(target).parse(job.rendered).static_routes
    assert {r.gateway: r.metric for r in again}["192.0.2.2"] == 200


@pytest.mark.parametrize("target", [
    "arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "dell_os10", "vyos",
])
def test_an_iosxr_metric_and_label_are_no_distance(target: str) -> None:
    lines = [
        "10.1.0.0/16 192.0.2.1 200 metric 10",
        "10.2.0.0/16 192.0.2.1 vrflabel 124",
        "10.3.0.0/16 GigabitEthernet0/0/0/1 192.0.2.1 vrflabel 124 210",
    ]
    job = _job("cisco_iosxr", _iosxr(lines), target)
    again = {r.destination: r for r in get_codec(target).parse(job.rendered).static_routes}
    assert again["10.1.0.0/16"].metric == 200
    assert again["10.2.0.0/16"].metric in (0, 1)
    assert again["10.3.0.0/16"].metric == 210
    assert not {"metric", "vrflabel"} & {r.interface for r in again.values()}
    assert not any(word in job.rendered for word in ("metric", "vrflabel", " 124"))
    assert job.status.value == "partial"


# ---------------------------------------------------------------------------
# A word that is not known, and a line that is not read
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("source", ["cisco_nxos", "cisco_iosxr"])
def test_a_number_after_an_unknown_word_is_no_distance(source: str) -> None:
    lines = ["10.1.0.0/16 192.0.2.1 newword 200", "10.2.0.0/16 192.0.2.1 90 newword tag 5"]
    if source == "cisco_nxos":
        text = _nxos([f"ip route {line}" for line in lines])
    else:
        text = _iosxr(lines)
    routes = get_codec(source).parse(text).static_routes
    assert [(r.gateway, r.interface, r.metric) for r in routes] == [
        ("192.0.2.1", "", 0), ("192.0.2.1", "", 90),
    ]
    [row] = _rows(source, text)
    assert ": 2 route(s) with words after the next hop that are not read: " in row
    assert row.endswith(_HOLDS)
    assert "newword" not in row


@pytest.mark.parametrize(("source", "words", "distance"), [
    # The words the page has behind the distance: a number after them is
    # not it, and nor is a second number.
    ("cisco_nxos", "track 1 200", 0), ("cisco_nxos", "90 tag 5 200", 90),
    ("cisco_iosxr", "metric 10 200", 0), ("cisco_iosxr", "tag 5 200", 0),
    ("cisco_iosxr", "permanent 200", 0), ("cisco_iosxr", "90 metric 10 200", 90),
    # A word with no value at the end of the line.
    ("cisco_nxos", "90 tag", 90), ("cisco_iosxr", "90 metric", 90),
])
def test_a_number_out_of_its_place_is_not_read(source: str, words: str, distance: int) -> None:
    line = f"10.9.0.0/16 192.0.2.1 {words}"
    text = _nxos([f"ip route {line}"]) if source == "cisco_nxos" else _iosxr([line])
    [route] = get_codec(source).parse(text).static_routes
    assert (route.gateway, route.interface, route.metric) == ("192.0.2.1", "", distance)
    assert _rows(source, text)[-1].endswith(_HOLDS)
    assert ": 1 route(s) with words after the next hop that are not read: " in _rows(source, text)[-1]


@pytest.mark.parametrize(("words", "interface"), [
    ("Ethernet1/2 200", "Ethernet1/2"), ("vlan 10 name B 200", "vlan10"), ("port-channel 7 200", "port-channel7"),
])
def test_an_nxos_interface_may_stand_after_the_address(words: str, interface: str) -> None:
    for line in (
        f"ip route 10.9.0.0/16 192.0.2.1 {words}", f"ipv6 route fd00:9::/48 fe80::1 {words}",
    ):
        text = _nxos([line])
        [route] = get_codec("cisco_nxos").parse(text).static_routes
        assert (route.interface, route.metric) == (interface, 200), line
        assert _rows("cisco_nxos", text) == []


@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize("line", [
    "10.9.0.0/16", "10.9.0.0/16 dhcp", "10.9.0.0/16 track 5", "10.9.0.0/16 dhcp 192.0.2.1",
    "10.9.0.0/16 200", "10.9.0.0/33 192.0.2.1", "10.9.0.0 255.0.255.0 192.0.2.1",
    "10.9.0.0/16 2001:db8::1", "2001:db8::/48 2001:db8::1", "2001:db8::/48 null 0",
])
@pytest.mark.parametrize("source", ["cisco_nxos", "cisco_iosxr"])
def test_a_route_line_that_is_not_read_is_counted(source: str, line: str, vrf: str) -> None:
    text = _nxos([f"ip route {line}"], vrf) if source == "cisco_nxos" else _iosxr([line], vrf)
    assert get_codec(source).parse(text).static_routes == []
    [row] = _rows(source, text)
    where = f"VRF {vrf}" if vrf else "the global table"
    assert f": 1 route(s) in {where} whose line is not read" in row
    assert row.endswith(_HOLDS)
    assert "10.9" not in row and "2001" not in row and "192.0" not in row
    assert _job(source, text).status.value == "partial"


@pytest.mark.parametrize("behind", ["", " vni 5", " 40"])
@pytest.mark.parametrize("dest,address", [
    ("2001:db8:5::/48", "192.0.2.77"),
    ("198.51.100.0/24", "2001:db8::77"),
    ("2001:db8:5::/48", "2001:db8::77"),
    ("198.51.100.0/24", "192.0.2.77"),
])
@pytest.mark.parametrize("word", ["vtep", "foo"])
@pytest.mark.parametrize("source", ["arista_eos", "cisco_nxos", "cisco_iosxr"])
def test_an_address_behind_a_word_is_no_interface_number(
    source: str, word: str, dest: str, address: str, behind: str,
) -> None:
    """An address of the other family was taken for the number of an
    interface called after the word (``vtep192.0.2.77``), and the route
    went out of it in a job that said nothing."""
    line = f"{dest} {word} {address}{behind}"
    if source == "arista_eos":
        text = _eos([line])
    elif source == "cisco_nxos":
        text = _nxos([f"{'ipv6' if ':' in dest else 'ip'} route {line}"])
    else:
        text = _iosxr([line], family="ipv6" if ":" in dest else "ipv4")
    routes = get_codec(source).parse(text).static_routes
    assert [r.interface for r in routes if r.interface] == []
    assert not [r for r in routes if r.gateway != address]
    (row,) = _rows(source, text)
    assert row.endswith(_HOLDS)


def test_the_row_names_a_few_vrfs_and_counts_the_rest() -> None:
    stanzas = "".join(f"vrf context V{n}\n  ip route 10.9.0.0/16\n" for n in range(9))
    [row] = _rows("cisco_nxos", f"hostname n1\n{stanzas}")
    assert "9 route(s) in VRF V0, VRF V1, VRF V2 and 6 more " in row


@pytest.mark.parametrize("word", ["metric", "vrflabel", "tunnel-id", "tag", "description"])
def test_an_iosxr_option_is_no_interface(word: str) -> None:
    """With no next hop ahead of it either: the word and its number were
    joined to an interface's name."""
    text = _iosxr([f"10.9.0.0/16 {word} 5"])
    assert get_codec("cisco_iosxr").parse(text).static_routes == []
    assert len(_rows("cisco_iosxr", text)) == 1


@pytest.mark.parametrize("source", ["cisco_nxos", "cisco_iosxr"])
def test_a_dotted_mask_is_a_length(source: str) -> None:
    line = "10.9.0.0 255.255.0.0 192.0.2.1 200"
    text = _nxos([f"ip route {line}"]) if source == "cisco_nxos" else _iosxr([line])
    [route] = get_codec(source).parse(text).static_routes
    assert (route.destination, route.gateway, route.metric) == ("10.9.0.0/16", "192.0.2.1", 200)
    assert _rows(source, text) == []


def test_a_setting_is_no_route_and_holds_nothing() -> None:
    """``ip route static bfd`` and ``maximum path`` say how routes behave:
    a row, and the job stays as it was."""
    texts = {
        "cisco_nxos": _nxos(["ip route static bfd Ethernet1/2 192.0.2.1"], "R"),
        "cisco_iosxr": _iosxr(["maximum path ipv4 4"]),
    }
    for source, text in texts.items():
        assert get_codec(source).parse(text).static_routes == []
        [row] = _rows(source, text)
        assert ": 1 line(s) with a setting of static routing or a route that is not unicast: " in row
        assert _job(source, text).status.value == "completed"


def test_an_nxos_setting_at_the_top_is_a_line_nobody_reads() -> None:
    """Not a route that was left out: the row says the command."""
    tree = get_codec("cisco_nxos").parse(_nxos(["ip route static bfd Ethernet1/2 192.0.2.1"]))
    assert tree.static_routes == []
    [row] = [r for r in tree.dropped_tier3_sections if "ip route" in r]
    assert not row.endswith(_HOLDS)
    assert "192.0.2.1" not in row


def test_a_multicast_family_is_not_the_unicast_one() -> None:
    """Its routes are counted as what they are, its end closes it and not
    the VRF it is in, and the unicast routes after it are read."""
    text = _iosxr(["10.1.0.0/16 192.0.2.1"], "R").replace(
        "  address-family ipv4 unicast\n",
        "  address-family ipv4 multicast\n   10.2.0.0/16 192.0.2.1\n  !\n  address-family ipv4 unicast\n",
    )
    assert "multicast" in text
    routes = get_codec("cisco_iosxr").parse(text).static_routes
    assert [(r.destination, r.vrf) for r in routes] == [("10.1.0.0/16", "R")]
    [row] = _rows("cisco_iosxr", text)
    assert ": 1 line(s) with a setting of static routing or a route that is not unicast: " in row


def test_a_description_is_text_to_the_end_of_the_line() -> None:
    lines = [
        "10.1.0.0/16 192.0.2.1 200 description to the core metric 5 vrf B",
        "10.2.0.0/16 192.0.2.1 description vrf B",
        "10.3.0.0/16 192.0.2.1 description LAB tag 5",
    ]
    text = _iosxr(lines)
    assert [r.metric for r in get_codec("cisco_iosxr").parse(text).static_routes] == [200, 0, 0]
    assert _rows("cisco_iosxr", text) == []
    # A text of one word, and options behind it.
    [row] = _rows("cisco_iosxr", _iosxr(["10.1.0.0/16 192.0.2.1 description LAB metric 5"]))
    assert ": 1 route(s) with metric: " in row


@pytest.mark.parametrize(("line", "kept"), [
    ("10.9.0.0/16 vrf R 192.0.2.1", True), ("10.9.0.0/16 vrf B 192.0.2.1", False),
    ("10.9.0.0 255.255.0.0 vrf B 192.0.2.1", False), ("10.9.0.0/16 vrf default 192.0.2.1", False),
])
def test_an_iosxr_next_hop_in_another_vrf_is_left_out(line: str, kept: bool) -> None:
    text = _iosxr([line], "R")
    assert bool(get_codec("cisco_iosxr").parse(text).static_routes) is kept
    assert any("in another VRF" in row for row in _rows("cisco_iosxr", text)) is not kept


@pytest.mark.parametrize(("vrf", "named", "kept"), [
    ("", "default", True), ("R", "R", True), ("", "B", False), ("R", "B", False), ("R", "default", False),
])
def test_an_nxos_next_hop_in_another_vrf_is_left_out(vrf: str, named: str, kept: bool) -> None:
    text = _nxos([f"ip route 10.9.0.0/16 192.0.2.1 vrf {named} name B 200"], vrf)
    routes = get_codec("cisco_nxos").parse(text).static_routes
    assert [(r.gateway, r.metric, r.vrf) for r in routes] == ([("192.0.2.1", 200, vrf)] if kept else [])
    assert any("in another VRF" in row for row in _rows("cisco_nxos", text)) is not kept


def test_an_nxos_next_hop_in_another_vrf_is_left_out_behind_an_unknown_word() -> None:
    text = _nxos(["ip route 10.9.0.0/16 192.0.2.1 newword 3 vrf B"], "R")
    assert get_codec("cisco_nxos").parse(text).static_routes == []
    assert any("in another VRF" in row for row in _rows("cisco_nxos", text))


@pytest.mark.parametrize("word", ["track 1", "newword 200"])
def test_the_same_route_without_the_word_is_completed(word: str) -> None:
    line = "ip route 10.9.0.0/16 192.0.2.1"
    assert _job("cisco_nxos", _nxos([line])).status.value == "completed"
    assert _job("cisco_nxos", _nxos([f"{line} {word}"])).status.value == "partial"


# ---------------------------------------------------------------------------
# EOS: next hops of other kinds, and what stands behind one
# ---------------------------------------------------------------------------

_EOS_NEXT_HOPS = (
    # (the words of the next hop, (gateway, interface) or None, the row)
    ("192.0.2.1", ("192.0.2.1", ""), None),
    ("Ethernet5", ("", "Ethernet5"), None),
    ("Ethernet 5 192.0.2.1", ("192.0.2.1", "Ethernet5"), None),
    ("Nexthop-Group NHG1", None, "group"),
    ("nexthop-group 7", None, "group"),
    ("vtep 192.0.2.7 vni 5", None, "unread"),
)
_EOS_ROWS = {
    "group": " route(s) to a next-hop group: ",
    "unread": " whose line is not read, ",
    "elsewhere": " route(s) whose next hop is in another VRF ",
}


@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize("family", [4, 6])
def test_an_eos_next_hop_of_any_kind_is_read_or_counted(family: int, vrf: str) -> None:
    """Lines of every kind in one config, drawn: what is read is what was
    written, and each of the others is in the count of its own row."""
    rng = random.Random(f"eos {family} {vrf}")
    lines: list[str] = []
    expected: list[tuple] = []
    counts = dict.fromkeys(_EOS_ROWS, 0)
    for n in range(1200):
        prefix = f"2001:db8:{n:x}::/48" if family == 6 else f"10.{n // 256}.{n % 256}.0/24"
        words, read, row = rng.choice(_EOS_NEXT_HOPS)
        if family == 6:
            # A link-local next hop, with the interface it is on.
            words = words.replace("192.0.2.", "fe80::")
            read = read and (read[0].replace("192.0.2.", "fe80::"), read[1])
        ahead = rng.choice(["", "", f"egress-vrf {vrf or 'default'} ", "egress-vrf B "])
        distance = rng.choice([0, 1, 200])
        lines.append(f"{prefix} {ahead}{words}" + (f" {distance}" if distance else ""))
        if ahead == "egress-vrf B " and row != "unread":
            counts["elsewhere"] += 1
        elif row:
            counts[row] += 1
        else:
            expected.append((prefix, *read, distance, vrf))
    text = _eos(lines, vrf)
    routes = get_codec("arista_eos").parse(text).static_routes
    assert [(r.destination, r.gateway, r.interface, r.metric, r.vrf) for r in routes] == expected
    rows = _rows("arista_eos", text)
    assert all(counts.values()) and len(rows) == len(counts), rows
    for kind, words in _EOS_ROWS.items():
        [row] = [r for r in rows if words in r]
        assert row.startswith(f"ip route: {counts[kind]} route(s)"), (kind, row)
        assert row.endswith(_HOLDS) is (kind != "elsewhere")
        assert "NHG1" not in row and "192.0.2" not in row and "fe80" not in row


@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize(("words", "distance", "row"), [
    ("200", 200, None), ("200 name B", 200, None), ("name B 200", 200, None), ("tag 5 200", 200, None),
    ("tag 5", 0, None), ("name 7", 0, None),
    ("label 17 33", 33, "label"), ("label 17", 0, "label"), ("33 label 17", 33, "label"),
    ("track bfd", 0, "track"), ("200 track 5", 200, "track"),
    ("metric 5", 0, "words after the next hop"), ("200 metric 5", 200, "words after the next hop"),
    ("track 5 200", 0, "words after the next hop"),
])
def test_an_eos_distance_is_the_number_with_no_word(
    words: str, distance: int, row: str | None, vrf: str,
) -> None:
    for line in (f"10.9.0.0/16 192.0.2.1 {words}", f"2001:db8:9::/48 Ethernet2 fe80::1 {words}"):
        text = _eos([line], vrf)
        [route] = get_codec("arista_eos").parse(text).static_routes
        assert (route.metric, route.vrf) == (distance, vrf), line
        rows = _rows("arista_eos", text)
        assert bool(rows) is bool(row), rows
        assert not row or (row in rows[-1] and all(r.endswith(_HOLDS) for r in rows))


@pytest.mark.parametrize("target", [
    "arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "dell_os10",
    "fortigate_cli", "juniper_junos", "mikrotik_routeros", "vyos",
])
@pytest.mark.parametrize(("words", "distance", "gone"), [
    ("192.0.2.1 label 17 33", 33, "label"), ("Nexthop-Group NHG1", None, "nexthop"),
    ("vtep 192.0.2.7 vni 5", None, "vtep"),
])
def test_an_eos_route_the_tree_cannot_hold_whole_holds_the_job(
    words: str, distance: int | None, gone: str, target: str,
) -> None:
    """Onto each target a plain route is `completed` on: the job is
    `partial`, the word is nowhere in the output, and the route has its
    distance or is not there."""
    assert _job("arista_eos", _eos(["10.9.0.0/16 192.0.2.1"]), target).status.value == "completed"
    job = _job("arista_eos", _eos([f"10.9.0.0/16 {words}"]), target)
    assert job.status.value == "partial"
    assert gone not in job.rendered.lower()
    again = get_codec(target).parse(job.rendered).static_routes
    assert [r.metric for r in again if r.destination == "10.9.0.0/16"] == (
        [] if distance is None else [distance]
    )


@pytest.mark.parametrize("vrf", ["", "R"])
@pytest.mark.parametrize("line", [
    "10.9.0.0/16", "10.9.0.0/16 dhcp", "10.9.0.0/16 vtep vxlan 5", "10.9.0.0/33 192.0.2.1",
    "10.9.0.0 255.0.255.0 192.0.2.1", "10.9.0.0/16 2001:db8::1", "2001:db8::/48 192.0.2.1",
])
def test_an_eos_route_that_is_not_read_is_counted(line: str, vrf: str) -> None:
    text = _eos([line], vrf)
    assert get_codec("arista_eos").parse(text).static_routes == []
    [row] = _rows("arista_eos", text)
    where = f"VRF {vrf}" if vrf else "the global table"
    assert f": 1 route(s) in {where} whose line is not read" in row and row.endswith(_HOLDS)
    assert _job("arista_eos", text).status.value == "partial"


def test_an_eos_line_that_is_no_route_is_a_line_nobody_reads() -> None:
    """A setting, a VRF with nothing behind it, and a line inside a
    stanza make no route and no row of routes."""
    for line in ("ip route static bfd Ethernet2 192.0.2.1", "ip route vrf R", "ip route vrf", "ip route"):
        tree = get_codec("arista_eos").parse(_eos([]).replace("ip routing\n", f"{line}\n!\nip routing\n"))
        assert tree.static_routes == []
        [row] = [r for r in tree.dropped_tier3_sections if "ip route" in r]
        assert not row.startswith("ip route: ") and not row.endswith(_HOLDS), line
    inside = _eos([]).replace("   no switchport\n", "   no switchport\n   ip route 10.9.0.0/16 192.0.2.1\n")
    assert get_codec("arista_eos").parse(inside).static_routes == []


@pytest.mark.parametrize("vrf", ["", "R"])
def test_an_eos_route_that_is_read_is_no_line_nobody_reads(vrf: str) -> None:
    """Nor is a line of another command one of routes: ``ip name-server``
    has an address where a route has its destination."""
    text = _eos(["10.9.0.0/16 192.0.2.1", "2001:db8:9::/48 2001:db8::1"], vrf).replace(
        "ip routing\n", "ip name-server 192.0.2.53\n!\nip routing\n",
    )
    tree = get_codec("arista_eos").parse(text)
    assert [r.destination for r in tree.static_routes] == ["10.9.0.0/16", "2001:db8:9::/48"]
    assert tree.dns_servers == ["192.0.2.53"]
    assert not [r for r in tree.dropped_tier3_sections if " route" in r]


def test_an_eos_dotted_mask_is_a_length() -> None:
    text = _eos(["10.9.0.0 255.255.0.0 192.0.2.1 200"])
    [route] = get_codec("arista_eos").parse(text).static_routes
    assert (route.destination, route.gateway, route.metric) == ("10.9.0.0/16", "192.0.2.1", 200)
    assert _rows("arista_eos", text) == []
