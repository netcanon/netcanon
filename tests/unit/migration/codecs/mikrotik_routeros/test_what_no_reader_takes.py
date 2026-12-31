"""A RouterOS menu that nothing translates is a row, and a command
written with its menu's path is read in that menu.

The RouterOS parser reads a line by the menu it is in, and reads a
handful of menus: the hostname and the clock, DNS and NTP servers, the
interface menus of ports, VLANs, bridges, bonds, GRE, EoIP, IPIP and
VRRP, addresses, routes, SNMP, local users, RADIUS and the DHCP server.
The detector of Tier-3 sections gave a row to the firewall, the
queues, IPsec and three menus of ``/routing`` -- where their path was
written as the usual export writes it.  Every other menu was in no
output and no row: an export's services, its wireless settings, its
bridge ports and VLAN table, PPP, WireGuard, its scripts and
schedulers, in jobs that said ``completed``.

And the parser took the menu a line is in from the last line that was
a menu's path alone.  A line that begins with a path and goes on with
a command (``/system identity set name=R1``, which ``export terse``
prints for every line, and ``/ip/address/add ...``, which RouterOS 7
takes) is that command in that menu, and leaves the current menu where
it was.  The parser read such a line as a line of the menu above it,
or not at all before the first menu, so a terse export's hostname and
users were in no output.

Now each menu that has lines and that no handler reads is a row
(``_tier3_detection.unread_menu_rows``): its path, never a value.  A
line in no menu -- before the first, or one whose path begins with a
word that is no menu RouterOS configurations are seen to write -- is
counted in one row that shows none of its text.

The check reads the text with a list of the menus the parser reads and
a reading of where a menu's path ends, both typed here, and holds the
rows to it: each menu the list does not read is said by a row, each
row says such a menu, and the lines in no menu are counted.  It is
handed the parser with the rows taken out, with a row for a menu that
is read, with a one-line command taken for a path alone and with every
first word taken for a menu, and has to fail.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, is_no_command_row
from netcanon.migration.codecs.mikrotik_routeros import parse as ros_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The menus the parser reads, typed from its handlers: a line of one
#: of them is no row of this kind.  A menu under ``/ip dhcp-server`` is
#: said by the DHCP server's own rows (``test_dhcp_server.py``).
READ = frozenset({
    "/system identity",
    "/system clock",
    "/system ntp client",
    "/system ntp client servers",
    "/ip dns",
    "/interface ethernet",
    "/interface vlan",
    "/interface bridge",
    "/interface bonding",
    "/interface gre",
    "/interface eoip",
    "/interface ipip",
    "/interface vrrp",
    "/ip address",
    "/ipv6 address",
    "/ip route",
    "/ipv6 route",
    "/snmp",
    "/snmp community",
    "/user",
    "/ip dhcp-client",
    "/ip dhcp-server",
    "/ip pool",
    "/radius",
})

#: The commands MikroTik's manual names as common to nearly all menus
#: ("Command Line Interface", General Commands, and ``edit``): a menu's
#: path ends before the first of them.
GENERAL = frozenset({
    "add", "comment", "disable", "edit", "enable", "export", "find", "get",
    "move", "print", "remove", "set",
})

#: The words at the top of RouterOS's tree that the committed inputs
#: write (``test_the_top_words_are_the_committed_inputs``).
TOP = frozenset({
    "caps-man", "certificate", "console", "disk", "interface", "ip", "ipv6",
    "log", "mpls", "port", "ppp", "queue", "radius", "routing", "snmp",
    "system", "tool", "user",
})

#: The row that counts the lines in no menu, in its two forms.
ONE_UNKNOWN = "a line in column 0 that begins with no command this parser knows (line {first})"
MANY_UNKNOWN = (
    "{count} lines in column 0 that begin with no command this parser knows "
    "(the first is line {first})"
)

#: A row of this kind: a menu's path, cut after a word that names a
#: secret.
_A_MENU_ROW = re.compile(r"\A/[a-z0-9-]+(?: [a-z0-9-]+)*(?: \.\.\.)?\Z", re.IGNORECASE)
_A_PATH_WORD = re.compile(r"[a-z0-9][a-z0-9-]*", re.IGNORECASE)

ROUTEROS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "mikrotik_routeros"]

CONFIG = (
    "# 2026-01-01 00:00:00 by RouterOS 7.16\n"  # 1
    "# software id = FAKE-0000\n"
    "/interface bridge\n"
    "add name=bridge1\n"
    "/interface wireless security-profiles\n"  # 5
    "set [ find default=yes ] mode=dynamic-keys wpa2-pre-shared-key=fakeWifiKey\n"
    "/interface ethernet\n"
    "set [ find default-name=ether1 ] comment=uplink\n"
    "/system identity set name=edge1\n"
    "set [ find default-name=ether2 ] comment=downlink\n"  # 10
    "/interface bridge port\n"
    "add bridge=bridge1 interface=ether2\n"
    "/ip/address/add address=192.0.2.1/24 interface=ether1\n"
    "/ip service\n"
    "/ip/firewall/filter/add action=accept chain=input\n"  # 15
    "set telnet disabled=yes\n"
    "/ppp secret\n"
    "add name=fakePppUser password=fakePppPass service=pppoe\n"
    "/container\n"
    "add remote-image=fake/image\n"  # 20
    "/user add group=full name=fakeAdmin\n"
    "/export\n"
    "/ip route\n"
    "add dst-address=0.0.0.0/0 gateway=192.0.2.254\n"
)

#: CONFIG's rows, typed by hand: the menus no handler reads that have
#: lines, in the order their lines come, each once (a firewall menu
#: written with ``/`` is the detector's row as the usual form gives
#: it; ``/ip service``'s line comes after it), then the lines in no
#: menu: ``/container`` and its line, and ``/export``.  First of all
#: the row of the bridge that has a port
#: (``tests/unit/migration/test_a_bridge_is_said.py``).
CONFIG_ROWS = [
    "/interface bridge port bridge1: it connects ether2, which is not translated: "
    "connect them on the target by hand, as the source does; the job is partial for this",
    "filter in use: /ip firewall filter, 1 rule(s) in force (allow rules included); "
    "the job is partial for this",
    "/interface wireless security-profiles",
    "/interface bridge port",
    "/ip firewall filter",
    "/ip service",
    "/ppp secret",
    MANY_UNKNOWN.format(count=3, first=19),
]

#: How many rows of this kind the committed RouterOS inputs give
#: together, counted by hand.  It moves when a menu is read, or an
#: input is added.
COMMITTED_MENU_ROWS = 130


def _logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line of *text* with the lines a ``\\`` at its end carries it
    on to joined on, and the number of the line it begins on."""
    held, first = "", 0
    for number, line in enumerate(text.splitlines(), start=1):
        if not held:
            first = number
        piece = line.lstrip() if held else line
        if piece.rstrip().endswith("\\"):
            held += piece.rstrip()[:-1]
            continue
        yield first, held + piece
        held = ""
    if held:
        yield first, held


def _path_of(line: str) -> tuple[str, bool] | None:
    """The menu a line that begins with ``/`` names (``/ip address``),
    and whether a command follows its path; ``None`` where it names
    none.  The path's words are parted by white space or ``/``, and the
    path ends before a general command or a word no menu has."""
    path: list[str] = []
    for word in re.split(r"[\s/]+", line[1:].strip()):
        if word in GENERAL or not _A_PATH_WORD.fullmatch(word):
            return ("/" + " ".join(path), True) if path else None
        path.append(word)
    return ("/" + " ".join(path), False) if path else None


def _is_read(menu: str) -> bool:
    return menu in READ or menu.startswith("/ip dhcp-server ")


def _by_hand(text: str) -> tuple[dict[str, int], list[int]]:
    """Each menu of *text* that has lines and is not read, with how many,
    in the order met; and the numbers of the lines in no menu."""
    current: str | None = None
    unread: dict[str, int] = {}
    nowhere: list[int] = []
    for number, line in _logical_lines(text):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        menu = current
        if line.startswith("/"):
            named = _path_of(line.rstrip())
            menu = None
            if named is not None and named[0][1:].split()[0] in TOP:
                menu = named[0]
            if named is not None and not named[1]:
                current = menu
                if menu is not None:
                    continue
        if menu is None:
            nowhere.append(number)
        elif not _is_read(menu):
            unread[menu] = unread.get(menu, 0) + 1
    return unread, nowhere


def _says(row: str, menu: str) -> bool:
    """Whether *row* names *menu*: its words begin the menu's."""
    shown = row.removesuffix(" ...").split()
    return menu.split()[: len(shown)] == shown


#: The menus of a VRF.  One that puts an interface in a VRF is said by
#: rows that name the interface (``/ip vrf ether2 (red): ...``), which
#: end so; one that names none, by its bare row.
VRF_MENUS = ("/ip vrf", "/ip route vrf")
VRF_ROW_ENDS = "; the job is partial for this"


def _check_every_unread_menu_is_said(text: str) -> list[str]:
    """Each menu nothing reads is said by a row of its kind -- a menu of
    a VRF by that or by a row that names its interfaces -- each such
    row says one, and the lines in no menu are counted.  Returns the
    rows of this kind."""
    tree = get_codec("mikrotik_routeros").parse(text)
    rows = [row for row in tree.dropped_tier3_sections if _A_MENU_ROW.match(row)]
    unread, nowhere = _by_hand(text)
    for row in rows:
        assert any(_says(row, menu) for menu in unread), row
    for menu in unread:
        named = menu in VRF_MENUS and any(
            row.startswith(f"{menu} ") and row.endswith(VRF_ROW_ENDS)
            for row in tree.dropped_tier3_sections
        )
        assert named or any(_says(row, menu) for row in rows), menu
    expected = []
    if len(nowhere) == 1:
        expected = [ONE_UNKNOWN.format(first=nowhere[0])]
    elif nowhere:
        expected = [MANY_UNKNOWN.format(count=len(nowhere), first=nowhere[0])]
    assert [row for row in tree.dropped_tier3_sections if is_no_command_row(row)] == expected
    return rows


def test_each_menu_nothing_reads_is_a_row() -> None:
    """CONFIG's rows are the menus nothing reads, in the order they
    come, and the lines in no menu counted; and what its lines in a
    menu that is read state is in the tree -- a one-line command read
    in its menu, and the line after it in the menu above."""
    tree = get_codec("mikrotik_routeros").parse(CONFIG)
    assert tree.dropped_tier3_sections == CONFIG_ROWS
    _check_every_unread_menu_is_said(CONFIG)
    assert tree.hostname == "edge1"
    assert [user.name for user in tree.local_users] == ["fakeAdmin"]
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert by_name["ether2"].description == "downlink"
    assert [(a.ip, a.prefix_length) for a in by_name["ether1"].ipv4_addresses] == [("192.0.2.1", 24)]
    assert [route.destination for route in tree.static_routes] == ["0.0.0.0/0"]


def test_a_row_shows_no_value() -> None:
    """A row is a menu's path: a key, a password or a name on its lines
    is not in it, nor any word of a line in no menu."""
    rows = get_codec("mikrotik_routeros").parse(CONFIG).dropped_tier3_sections
    assert not [row for row in rows if "fake" in row.lower() or "=" in row], rows


def test_a_terse_export_is_read() -> None:
    """``export terse`` writes each line with its menu's path; the lines
    are read in their menus, where up to 0.8.2 none was read."""
    terse = (
        "/system identity set name=edge1\n"
        "/user add group=full name=fakeAdmin\n"
        "/ip service set telnet disabled=yes\n"
        "/ip address add address=192.0.2.1/24 interface=ether1\n"
    )
    tree = get_codec("mikrotik_routeros").parse(terse)
    assert tree.hostname == "edge1"
    assert [user.name for user in tree.local_users] == ["fakeAdmin"]
    assert tree.dropped_tier3_sections == ["/ip service"]
    _check_every_unread_menu_is_said(terse)


def _forms(text: str) -> dict[str, str]:
    """*text*, an export, written four other ways: each command with its
    menu's path (``export terse``), the path's words parted by ``/``,
    every other line so and the rest under their menu's path, and with
    a one-line command of another menu after every line of a menu."""
    terse: list[str] = []
    slash: list[str] = []
    mixed: list[str] = []
    between: list[str] = []
    current: str | None = None
    shown: str | None = None
    lines = 0
    for _number, line in _logical_lines(text):
        named = _path_of(line.rstrip()) if line.startswith("/") else None
        if named is not None and not named[1]:
            current = named[0]
            between.append(line)
            continue
        if current is None or line.startswith("/") or not line.strip() or line.lstrip().startswith("#"):
            for form in (terse, slash, mixed, between):
                form.append(line)
            continue
        terse.append(f"{current} {line}")
        slash.append("/".join(current.split()) + "/" + line)
        lines += 1
        if lines % 2:
            mixed.append(f"{current} {line}")
        else:
            if shown != current:
                mixed.append(current)
                shown = current
            mixed.append(line)
        between += [line, "/ip service set telnet disabled=yes"]
    return {
        name: "\n".join(form) + "\n"
        for name, form in (("terse", terse), ("slash", slash), ("mixed", mixed), ("between", between))
    }


_A_LINE_NUMBER = re.compile(r" \((?:the first is )?line \d+\)\Z")


def _rows(tree) -> set[str]:
    return {_A_LINE_NUMBER.sub("", row) for row in tree.dropped_tier3_sections}


@pytest.mark.parametrize("path", ROUTEROS_CAPTURES, ids=lambda path: path.stem[:12])
def test_each_form_of_an_export_is_one_tree(path) -> None:
    """Every committed RouterOS input, written as ``export terse`` does,
    with ``/`` between the path's words, half one way and half the
    other, and with a one-line command after each line: the same tree,
    and the same rows (the last with ``/ip service`` beside them)."""
    text = path.read_text(encoding="utf-8")
    codec = get_codec("mikrotik_routeros")
    usual = codec.parse(text)
    for name, form in _forms(text).items():
        tree = codec.parse(form)
        assert tree.model_dump(exclude={"dropped_tier3_sections"}) == usual.model_dump(
            exclude={"dropped_tier3_sections"},
        ), name
        assert _rows(tree) == _rows(usual) | ({"/ip service"} if name == "between" else set()), name
        _check_every_unread_menu_is_said(form)


def test_the_committed_inputs_give_their_rows() -> None:
    """Over the committed RouterOS inputs each menu nothing reads is a
    row and each row a menu nothing reads, and the rows of this kind
    number what is counted here."""
    assert ROUTEROS_CAPTURES
    found: set[str] = set()
    for path in ROUTEROS_CAPTURES:
        found.update(_check_every_unread_menu_is_said(path.read_text(encoding="utf-8")))
    assert len(found) == COMMITTED_MENU_ROWS


def test_the_top_words_are_the_committed_inputs() -> None:
    """The words typed in TOP are the first words of the menus the
    committed inputs write, read here, and no other."""
    words: set[str] = set()
    for path in ROUTEROS_CAPTURES:
        for _number, line in _logical_lines(path.read_text(encoding="utf-8")):
            named = _path_of(line.rstrip()) if line.startswith("/") else None
            if named is not None:
                words.add(named[0][1:].split()[0])
    assert words == TOP


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` menus one row counts the rest, and
    any number of lines in no menu is one row."""
    def letters(n: int) -> str:
        return "".join(chr(ord("a") + int(d)) for d in str(n))

    kinds = LEFT_OUT_ROWS_SHOWN + 100
    text = "".join(f"/interface kind{letters(n)}\nadd name=x\n" for n in range(kinds))
    text += "/container\n" + "add x\n" * 999
    rows = get_codec("mikrotik_routeros").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 2
    assert rows[LEFT_OUT_ROWS_SHOWN] == "(100 more menus not read; not listed)"
    assert rows[-1] == MANY_UNKNOWN.format(count=1000, first=2 * kinds + 1)


def test_a_job_says_the_rows() -> None:
    """A job from RouterOS says them, and what those menus hold is in
    no output."""
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("juniper_junos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    for row in CONFIG_ROWS:
        assert row in job.dropped_tier3_sections, row
    for value in ("fakeWifiKey", "fakePppPass", "fakePppUser", "fake/image", "telnet"):
        assert value not in job.rendered, value


def test_a_text_that_is_no_config_is_still_said_to_be_none() -> None:
    """Text that is no config, given as RouterOS, has the row that
    counts its lines and nothing else, and its job is ``partial``: the
    row is no sign that the text was a config.  A menu's line is."""
    garbage = "lorem ipsum dolor\n/usr/bin/sit amet\n"
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("juniper_junos"), garbage, port_rename_map={},
    )
    assert job.dropped_tier3_sections == [MANY_UNKNOWN.format(count=2, first=1)]
    assert job.status is MigrationJobStatus.partial
    known = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec("juniper_junos"),
        "/ip service\nset telnet disabled=yes\n", port_rename_map={},
    )
    assert known.dropped_tier3_sections == ["/ip service"]
    assert known.status is MigrationJobStatus.completed


def test_the_check_fails_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rows taken out, the check fails."""
    monkeypatch.setattr(ros_parse, "unread_menu_rows", lambda menus, **counts: [])
    with pytest.raises(AssertionError):
        _check_every_unread_menu_is_said(CONFIG)


def test_the_check_fails_for_a_row_of_a_menu_that_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row for a menu a handler reads says no menu nothing reads: the
    check fails."""
    real = ros_parse.unread_menu_rows
    monkeypatch.setattr(
        ros_parse, "unread_menu_rows", lambda menus, **counts: real(["/ip address", *menus], **counts),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_menu_is_said(CONFIG)


def test_the_check_fails_for_a_command_taken_for_a_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A parser that takes a one-line command for its menu's path alone
    reads the lines after it in that menu (as up to 0.8.2 it read them
    in the menu above): the check fails."""
    real = ros_parse._menu_and_command

    def as_a_path(line: str) -> tuple[str, str] | None:
        named = real(line)
        return None if named is None else (named[0], "")

    monkeypatch.setattr(ros_parse, "_menu_and_command", as_a_path)
    with pytest.raises(AssertionError):
        _check_every_unread_menu_is_said(CONFIG)


def test_the_check_fails_for_every_word_a_menu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were every first word taken for a menu's, ``/container`` would be
    a menu nothing names: the check fails."""
    monkeypatch.setattr(ros_parse, "_TOP_MENUS", frozenset({*ros_parse._TOP_MENUS, "container"}))
    with pytest.raises(AssertionError):
        _check_every_unread_menu_is_said(CONFIG)
