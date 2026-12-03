"""A FortiOS block that nothing translates is a row, and the
configuration of a FortiGate with VDOMs is refused in words.

The FortiOS parser reads a text as ``config`` blocks, and reads a
handful of them: the hostname and the time zone, DNS and NTP servers,
the interfaces, SNMP, administrators, RADIUS servers, the static routes
and the DHCP server.  The detector of Tier-3 sections gave a row to
firewall policies, addresses and services, VIPs, VPNs, the UTM
profiles and the router's policies and route maps.  Every other block
was in no output and no row: a FortiGate's zones, its IPv6 addresses,
its SD-WAN, its settings, logging and replacement messages, in jobs
that said ``completed``; and a statement in no block was dropped with
nothing said.

Now each block at the top that no reader takes is a row
(``_tier3_detection.unread_block_rows``): ``config`` and its path up to
the first word that is no keyword, never a value.  The statements in
no block -- or in a block whose path begins with a word no committed
FortiOS input begins one with -- are counted in one row that shows
none of their text.

And a FortiGate with virtual domains prints its configuration inside
two blocks of its own, ``config global`` and ``config vdom`` (Fortinet's
Administration Guide, "Multi-VDOM configuration examples"), which this
parser was not written for: read as blocks it does not know, such a
configuration was an empty one.  It is refused in a sentence that names
a line and quotes nothing of the text.

The check reads the text with a list of the paths the parser reads and
a reading of where a block ends, both typed here, and holds the rows to
it: each block the list does not read is said by a row, each row says
such a block, and the statements in no block are counted.  It is handed
the parser with the rows taken out, with a row for a block that is
read, with every first word taken for a keyword and with the
statements in no block left uncounted, and has to fail.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, is_no_command_row
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.fortigate_cli import parse as fg_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The paths of the blocks at the top that the parser reads, typed from
#: its readers: such a block is no row of this kind.  What it does not
#: take from inside one is said by other rows, or not reached.
READ = frozenset({
    "system global",
    "system dns",
    "system ntp",
    "system interface",
    "system snmp sysinfo",
    "system snmp community",
    "system snmp user",
    "system admin",
    "user radius",
    "router static",
    "router static6",
    "system dhcp server",
})

#: The words the paths of the blocks at the top of the committed
#: FortiOS inputs begin with (``test_the_top_words_are_the_committed_inputs``).
TOP = frozenset({
    "alertemail", "antivirus", "application", "authentication", "automation",
    "casb", "dlp", "dnsfilter", "dpdk", "emailfilter", "endpoint-control",
    "extension-controller", "file-filter", "firewall", "ftp-proxy", "icap",
    "ips", "log", "report", "router", "sctp-filter", "ssh-filter",
    "switch-controller", "system", "telemetry-controller", "user",
    "videofilter", "virtual-patch", "voip", "vpn", "waf", "wanopt",
    "web-proxy", "webfilter", "wireless-controller",
})

#: The row that counts the statements in no block, in its two forms.
ONE_UNKNOWN = "a statement in no config block this parser knows (line {first})"
MANY_UNKNOWN = (
    "{count} statements in no config block this parser knows "
    "(the first is line {first})"
)

#: A row of this kind: ``config`` and the words of a path, cut after a
#: word that names a secret.  A row of the DHCP pools or the interfaces
#: begins with ``config`` too, and goes on past a colon.
_A_BLOCK_ROW = re.compile(r"\Aconfig(?: [A-Za-z0-9][A-Za-z0-9_+-]*)+(?: \.\.\.)?\Z")
#: The row that counts the blocks past the ones shown.
_A_MORE_ROW = re.compile(r"\A\([1-9][0-9]* more config blocks not read; not listed\)\Z")
#: A keyword of a path, as this test reads one.
_A_PATH_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+-]*")

FORTIOS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "fortigate_cli"]

CONFIG = "\n".join((
    "#config-version=FGT60F-7.2.8-FW-build1639-240313:opmode=0:vdom=0:user=admin",  # 1
    "#conf_file_ver=1",
    "#buildno=1639",
    "config system global",
    '    set hostname "edge1"',  # 5
    "end",
    "config system zone",
    '    edit "fakeZone"',
    '        set interface "port2"',
    "    next",  # 10
    "end",
    "config system interface",
    '    edit "port1"',
    "        set ip 192.0.2.1 255.255.255.0",
    '        set alias "LAN"',  # 15
    "    next",
    "end",
    "config firewall address6",
    '    edit "fakeHost6"',
    "        set ip6 2001:db8::1/128",  # 20
    "    next",
    "end",
    "config vpn ipsec phase1-interface",
    '    edit "fakeTunnel"',
    "        set psksecret ENC fakePskSecret==",  # 25
    "    next",
    "end",
    'config system replacemsg admin "pre_admin-disclaimer-text"',
    '    set buffer "fakeMessageText',
    'and its second line"',  # 30
    "end",
    "config lorem ipsum",
    "    set dolor fakeDolor",
    "end",
    "set stray fakeStray",  # 35
    "config system zone",
    "end",
    "config firewall service custom",
    '    edit "fakeService"',
    "    next",  # 40
    "end",
    "config router static",
    "    edit 1",
    "        set gateway 192.0.2.254",
    '        set device "port1"',  # 45
    "    next",
    "end",
    "",
))

#: CONFIG's rows, typed by hand.  First the detector's, from the text,
#: in the order of its patterns (addresses and services, then VPN);
#: then the parser's, for the blocks nothing reads in the order they
#: come, each once -- the VPN and service blocks given the detector's
#: rows, kept once; the replacement message cut before its quoted name
#: -- and last the three statements in no block it knows: ``config
#: lorem ipsum`` and its line, whose first word is no keyword's, and
#: the stray ``set``.
CONFIG_ROWS = [
    "config firewall service",
    "config vpn ipsec",
    "config system zone",
    "config firewall address6",
    "config system replacemsg admin",
    MANY_UNKNOWN.format(count=3, first=32),
]

#: How many distinct rows of this kind the committed FortiOS inputs
#: give together, the detector's among them.  It moves when a block is
#: read, or an input is added.
COMMITTED_BLOCK_ROWS = 271


def _statements(text: str) -> Iterator[tuple[int, str]]:
    """Each statement of *text* -- its first line, stripped -- with the
    number of that line; a comment, an empty line and the lines a quoted
    value carries on to passed over.

    A quote a backslash escapes is no quote, and a line with an odd
    number of the others opens a value, or ends the one that is open.
    """
    in_value = False
    for number, line in enumerate(text.splitlines(), start=1):
        odd = re.sub(r"\\.", "", line).count('"') % 2 == 1
        if in_value:
            in_value = not odd
            continue
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        in_value = odd
        yield number, stripped


def _words(path: str) -> list[str]:
    """The keywords a path begins with."""
    words: list[str] = []
    for word in path.split():
        if not _A_PATH_WORD.fullmatch(word):
            break
        words.append(word)
    return words


def _by_hand(text: str) -> tuple[list[str], list[int]]:
    """Each block at the top of *text* that is not read and whose path
    begins with a word of TOP, as ``config`` and its keywords, in the
    order first met, each once; and the numbers of the lines of the
    statements in no block, or in a block whose path begins with
    another word.  A block ends at the ``end`` that matches its
    ``config``."""
    unread: dict[str, None] = {}
    nowhere: list[int] = []
    depth = 0
    counted = False
    for number, statement in _statements(text):
        word = statement.split()[0]
        if depth == 0:
            if word == "config":
                path = statement.split(None, 1)[1] if " " in statement else ""
                depth = 1
                words = _words(path)
                counted = not words or words[0] not in TOP
                if counted:
                    nowhere.append(number)
                elif path not in READ:
                    unread["config " + " ".join(words)] = None
            elif word not in ("end", "next"):
                nowhere.append(number)
            continue
        if word == "config":
            depth += 1
        elif word == "end":
            depth -= 1
            continue
        if counted and word != "next":
            nowhere.append(number)
    return list(unread), nowhere


def _says(row: str, block: str) -> bool:
    """Whether *row* names *block*: its words begin the block's."""
    shown = row.removesuffix(" ...").split()
    return block.split()[: len(shown)] == shown


def _check_every_unread_block_is_said(text: str) -> list[str]:
    """Each block nothing reads is said by a row of its kind, each such
    row says one, and the statements in no block are counted.  Returns
    the rows of this kind.

    Past ``LEFT_OUT_ROWS_SHOWN`` rows the rest are counted in one row.
    A block is in the row that names it in the fewest words (a
    detector's row names a family, ``config vpn ipsec``), unless that
    row is another block's own; a block no row names is a row of its
    own, not shown.  Those are counted, and every block that is not
    said is among them."""
    tree = get_codec("fortigate_cli").parse(text)
    rows = [row for row in tree.dropped_tier3_sections if _A_BLOCK_ROW.match(row)]
    unread, nowhere = _by_hand(text)
    for row in rows:
        assert any(_says(row, block) for block in unread), row
    groups: dict[str, None] = {}
    unsaid = []
    for block in unread:
        saying = [row for row in rows if _says(row, block) and (row == block or row not in unread)]
        groups[min(saying, key=len) if saying else block] = None
        if not saying:
            unsaid.append(block)
    more = [row for row in tree.dropped_tier3_sections if _A_MORE_ROW.match(row)]
    if len(groups) > LEFT_OUT_ROWS_SHOWN:
        counted = len(groups) - LEFT_OUT_ROWS_SHOWN
        assert more == [f"({counted} more config blocks not read; not listed)"]
        assert len(unsaid) <= counted, unsaid
    else:
        assert not more, more
        assert not unsaid, unsaid
    expected = []
    if len(nowhere) == 1:
        expected = [ONE_UNKNOWN.format(first=nowhere[0])]
    elif nowhere:
        expected = [MANY_UNKNOWN.format(count=len(nowhere), first=nowhere[0])]
    assert [row for row in tree.dropped_tier3_sections if is_no_command_row(row)] == expected
    return rows


def test_each_block_nothing_reads_is_a_row() -> None:
    """CONFIG's rows are the blocks nothing reads and the statements in
    no block counted; and what its blocks that are read state is in the
    tree."""
    tree = get_codec("fortigate_cli").parse(CONFIG)
    assert tree.dropped_tier3_sections == CONFIG_ROWS
    _check_every_unread_block_is_said(CONFIG)
    assert tree.hostname == "edge1"
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert [(a.ip, a.prefix_length) for a in by_name["port1"].ipv4_addresses] == [("192.0.2.1", 24)]
    assert [route.destination for route in tree.static_routes] == ["0.0.0.0/0"]


def test_a_row_shows_no_value() -> None:
    """A row is a block's path: a name, a key or a message in the block
    is not in it, nor any word of a statement in no block."""
    rows = get_codec("fortigate_cli").parse(CONFIG).dropped_tier3_sections
    assert not [row for row in rows if "fake" in row.lower() or "lorem" in row], rows


def test_a_next_with_no_edit_open_closes_nothing() -> None:
    """A ``next`` in a block with no ``edit`` open in it closes nothing:
    it is counted where it is, and the block is read to its ``end``
    (``test_where_a_block_ends``).  Up to that change the block was
    ended there and given to no reader, the interface in it in no tree.
    The check's reader does not count such a line, so this text is not
    handed to the check."""
    text = "\n".join((
        "config system interface",
        '    edit "port1"',
        "        set ip 192.0.2.1 255.255.255.0",
        "    next",
        "next",
        "set fakeAfter x",
        "end",
        "",
    ))
    tree = get_codec("fortigate_cli").parse(text)
    assert [iface.name for iface in tree.interfaces] == ["port1"]
    assert tree.dropped_tier3_sections == [
        "a next or end line that closes nothing open (line 5)",
    ]


def test_an_edit_in_no_block_takes_no_block_after_it() -> None:
    """An ``edit`` at the top opens nothing: the block after it is read
    as a block at the top, and the ``edit`` and its line are counted."""
    text = "\n".join((
        'edit "fakeStray"',
        "    set fakeSetting x",
        "config system interface",
        '    edit "port1"',
        "        set ip 192.0.2.1 255.255.255.0",
        "    next",
        "end",
        "",
    ))
    tree = get_codec("fortigate_cli").parse(text)
    assert [iface.name for iface in tree.interfaces] == ["port1"]
    assert tree.dropped_tier3_sections == [MANY_UNKNOWN.format(count=2, first=1)]


def test_the_committed_inputs_give_their_rows() -> None:
    """Over the committed FortiOS inputs each block nothing reads is a
    row and each row a block nothing reads, and the rows of this kind
    number what is counted here."""
    assert FORTIOS_CAPTURES
    found: set[str] = set()
    for path in FORTIOS_CAPTURES:
        found.update(_check_every_unread_block_is_said(path.read_text(encoding="utf-8")))
    assert len(found) == COMMITTED_BLOCK_ROWS


def test_the_top_words_are_the_committed_inputs() -> None:
    """The words typed in TOP are the first words of the paths of the
    blocks at the top of the committed inputs, read here, and no
    other; and the parser's list is the same."""
    words: set[str] = set()
    for path in FORTIOS_CAPTURES:
        depth = 0
        for _number, statement in _statements(path.read_text(encoding="utf-8")):
            word = statement.split()[0]
            if word == "config":
                if depth == 0:
                    words.add(statement.split()[1])
                depth += 1
            elif word == "end":
                depth -= 1
    assert words == TOP
    assert fg_parse._TOP_WORDS == TOP


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` blocks one row counts the rest, and
    any number of statements in no block is one row."""
    def letters(n: int) -> str:
        return "".join(chr(ord("a") + int(d)) for d in str(n))

    kinds = LEFT_OUT_ROWS_SHOWN + 100
    text = "".join(f"config system kind{letters(n)}\nend\n" for n in range(kinds))
    text += "set fakeStray x\n" * 1000
    rows = get_codec("fortigate_cli").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 2
    assert rows[LEFT_OUT_ROWS_SHOWN] == "(100 more config blocks not read; not listed)"
    assert rows[-1] == MANY_UNKNOWN.format(count=1000, first=2 * kinds + 1)


def test_a_job_says_the_rows() -> None:
    """A job from FortiOS says them, and what those blocks hold is in
    no output."""
    job = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("juniper_junos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    for row in CONFIG_ROWS:
        assert row in job.dropped_tier3_sections, row
    for value in (
        "fakeZone", "fakeHost6", "fakeTunnel", "fakePskSecret", "fakeMessageText",
        "fakeDolor", "fakeStray", "fakeService",
    ):
        assert value not in job.rendered, value


def test_a_text_that_is_no_config_is_still_said_to_be_none() -> None:
    """Text that is no config, given as FortiOS, has the row that counts
    its statements and nothing else, and its job is ``partial``: the row
    is no sign that the text was a config.  A block's row is."""
    garbage = "lorem ipsum dolor\nconfig sit amet\nend\n"
    job = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("juniper_junos"), garbage, port_rename_map={},
    )
    assert job.dropped_tier3_sections == [MANY_UNKNOWN.format(count=2, first=1)]
    assert job.status is MigrationJobStatus.partial
    known = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("juniper_junos"),
        'config system zone\n    edit "fakeZone"\n    next\nend\n', port_rename_map={},
    )
    assert known.dropped_tier3_sections == ["config system zone"]
    assert known.status is MigrationJobStatus.completed


# ---------------------------------------------------------------------------
# A FortiGate with VDOMs
# ---------------------------------------------------------------------------

#: The configuration of a FortiGate with two VDOMs, laid out as
#: Fortinet's Administration Guide shows one: the VDOMs named in a
#: ``config vdom`` block, the global settings -- the interfaces among
#: them -- under ``config global``, and each VDOM's tables under
#: ``config vdom`` and an ``edit`` of its name.
WITH_VDOMS = "\n".join((
    "#config-version=FGT60F-7.2.8-FW-build1639-240313:opmode=0:vdom=1:user=admin",  # 1
    "#conf_file_ver=1",
    "#buildno=1639",
    "#global_vdom=1",
    "config vdom",  # 5
    "edit root",
    "next",
    "edit fakeVdomTwo",
    "next",
    "end",  # 10
    "config global",
    "config system global",
    '    set hostname "fakeVdomHost"',
    "end",
    "config system interface",  # 15
    '    edit "port1"',
    '        set vdom "fakeVdomTwo"',
    "        set ip 192.0.2.1 255.255.255.0",
    "    next",
    "end",  # 20
    "end",
    "config vdom",
    "edit fakeVdomTwo",
    "config router static",
    "    edit 1",  # 25
    "        set gateway 192.0.2.254",
    '        set device "port1"',
    "    next",
    "end",
    "next",  # 30
    "end",
    "",
))


def test_a_config_with_vdoms_is_refused_in_words() -> None:
    """Refused, naming the line of the first block only such a
    configuration has, and quoting nothing of the text."""
    with pytest.raises(ParseError) as raised:
        get_codec("fortigate_cli").parse(WITH_VDOMS)
    message = str(raised.value)
    assert "line 5 opens `config vdom`" in message
    assert "fake" not in message.lower()
    assert raised.value.snippet == ""


@pytest.mark.parametrize("header", ["config global", "CONFIG VDOM", "config Global"])
def test_either_block_is_refused_in_any_letter_case(header: str) -> None:
    text = f"config system interface\nend\n{header}\nend\n"
    with pytest.raises(ParseError) as raised:
        get_codec("fortigate_cli").parse(text)
    assert f"line 3 opens `{header.lower()}`" in str(raised.value)


def test_a_job_of_a_config_with_vdoms_fails_in_words() -> None:
    """The job fails with the sentence, and writes nothing."""
    job = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("juniper_junos"), WITH_VDOMS, port_rename_map={},
    )
    assert job.status is MigrationJobStatus.failed
    assert "virtual domains (VDOMs)" in (job.error or "")
    assert "fake" not in (job.error or "").lower()
    assert not job.rendered


def test_read_without_the_refusal_a_config_with_vdoms_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the refusal, the text with VDOMs is read as an empty
    configuration: what the refusal says of it."""
    monkeypatch.setattr(fg_parse, "_refuse_vdoms", lambda blocks: None)
    tree = get_codec("fortigate_cli").parse(WITH_VDOMS)
    assert tree.interfaces == []
    assert tree.static_routes == []
    assert tree.hostname in ("", None)


# ---------------------------------------------------------------------------
# The check can fail
# ---------------------------------------------------------------------------


def test_the_check_fails_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rows taken out, the check fails."""
    monkeypatch.setattr(fg_parse, "unread_block_rows", lambda paths, **counts: [])
    with pytest.raises(AssertionError):
        _check_every_unread_block_is_said(CONFIG)


def test_the_check_fails_for_a_row_of_a_block_that_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row for a block a reader takes says no block nothing reads:
    the check fails."""
    real = fg_parse.unread_block_rows
    monkeypatch.setattr(
        fg_parse, "unread_block_rows",
        lambda paths, **counts: real([["system", "interface"], *paths], **counts),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_block_is_said(CONFIG)


def test_the_check_fails_for_every_word_a_keyword(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were every first word taken for a keyword, ``config lorem ipsum``
    would be a row nothing names: the check fails."""
    monkeypatch.setattr(fg_parse, "_TOP_WORDS", frozenset({*fg_parse._TOP_WORDS, "lorem"}))
    with pytest.raises(AssertionError):
        _check_every_unread_block_is_said(CONFIG)


def test_the_check_fails_for_statements_left_uncounted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With the statements in no block left uncounted, the check
    fails."""
    real = fg_parse._read_blocks
    monkeypatch.setattr(fg_parse, "_read_blocks", lambda raw: real(raw)._replace(in_no_block=0))
    with pytest.raises(AssertionError):
        _check_every_unread_block_is_said(CONFIG)
