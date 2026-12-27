"""A VyOS node that nothing translates is a row, and so is a line in no
node.

The VyOS parser reads a text as nodes in curly braces (a ``set`` form
is converted to them first), and reads a handful of them: the host
name, the time zone, the domain and name servers, the users, NTP, SNMP,
the Ethernet, loopback, dummy, bonding, tunnel and VXLAN interfaces, the
static routes and the VRFs.  The detector of Tier-3 sections gave a row to NAT,
the firewall, policy, VPN and the routing protocols.  Every other node
was in no output and no row -- SSH, the DHCP server, DNS forwarding,
syslog, a bridge, a WireGuard tunnel, QoS, high availability -- in jobs
that said ``completed``; and a line in no node was dropped with nothing
said.

Now each node in the top two levels that no reader takes is a row
(``_tier3_detection.unread_node_rows``): its path, two words at most
(``service ssh``), never a name or a value under it.  The lines in no
node -- at the top, or in a node whose word no committed VyOS input and
no ``set`` line of VyOS's configuration guide begins with -- are counted
in one row that shows none of their text; for a ``set`` form, by the
lines as they were written.

The check reads the text with a list of the paths the parser reads,
the Tier-3 sections by their place in the tree and a reading of where
a node ends, all typed here, and holds the rows to it: each path that list
does not read is said by a row, each row says such a path, and the
lines in no node are counted.  It is handed the parser with the rows
taken out, with a row for a path that is read, with every word at the
top taken for a node's and with the lines in no node left uncounted,
and has to fail.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, is_no_command_row
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import parse as vp
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The paths in the top two levels that a reader of the parser takes,
#: typed from its readers: such a path is no row of this kind.  What a
#: node of one holds that is not read is said by other rows, or not
#: reached.
READ = frozenset({
    ("system", "host-name"),
    ("system", "time-zone"),
    ("system", "domain-name"),
    ("system", "name-server"),
    ("system", "login"),
    ("system", "ntp"),
    ("service", "snmp"),
    ("service", "ntp"),
    ("interfaces", "ethernet"),
    ("interfaces", "loopback"),
    ("interfaces", "dummy"),
    ("interfaces", "bonding"),
    ("interfaces", "vxlan"),
    ("protocols", "static"),
    ("vrf", "name"),
})

#: The Tier-3 sections, typed here: a node at the top whose word is one
#: of the first set, and a node under ``protocols`` whose word is one of
#: the second.  Such a node has its section's row, and none of this
#: kind.  The same word anywhere else is another node (``qos policy``),
#: and has a row of this kind where it is in the top two levels
#: (``test_a_row_names_its_node.py`` holds the sections themselves).
DETECTORS_AT_THE_TOP = frozenset({"nat", "nat66", "firewall", "policy", "vpn"})
PROTOCOLS = frozenset({"bgp", "ospf", "ospfv3", "rip", "isis"})

#: The words of the nodes at the top of the committed VyOS inputs
#: (``test_the_roots_are_the_committed_inputs_and_the_guide``).
COMMITTED_ROOTS = frozenset({
    "firewall", "interfaces", "nat", "protocols", "qos", "service", "system", "vrf",
})
#: The words a ``set`` line of VyOS's own configuration guide begins
#: with, beside those: ``container``, ``high-availability``, ``nat64``,
#: ``nat66``, ``pki``, ``policy`` and ``traffic-policy`` (the rolling
#: release), ``load-balancing`` and ``zone-policy`` (1.3).
GUIDE_ROOTS = frozenset({
    "container", "high-availability", "load-balancing", "nat64", "nat66", "pki",
    "policy", "traffic-policy", "zone-policy",
})
ROOTS = COMMITTED_ROOTS | GUIDE_ROOTS

#: The row that counts the lines in no node, in its two forms.
ONE_UNKNOWN = "a line in no configuration node this parser knows (line {first})"
MANY_UNKNOWN = (
    "{count} lines in no configuration node this parser knows "
    "(the first is line {first})"
)

#: A word of a path as a row shows it, as this test reads one.
_A_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_+-]{0,63}")
#: A row of this kind: the word of a node at the top that is no Tier-3
#: section (``nat`` and ``policy`` are sections' rows) and at most one
#: more word.
_A_NODE_ROW = re.compile(
    r"\A(?:"
    + "|".join(sorted(map(re.escape, ROOTS - DETECTORS_AT_THE_TOP), key=len, reverse=True))
    + r")(?: [A-Za-z0-9][A-Za-z0-9_+-]*)?\Z"
)
#: The row that counts the nodes past the ones shown.
_A_MORE_ROW = re.compile(r"\A\([1-9][0-9]* more configuration nodes not read; not listed\)\Z")

VYOS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "vyos"]

CONFIG = "\n".join((
    "interfaces {",  # 1
    "    ethernet eth0 {",
    "        address 192.0.2.1/24",
    "        description fakeUplink",
    "    }",  # 5
    "    bridge br0 {",
    "        member {",
    "            interface eth1 {",
    "            }",
    "        }",  # 10
    "    }",
    "    wireguard wg0 {",
    "        private-key fakePrivateKeyValue=",
    "    }",
    "}",  # 15
    "nat {",
    "    source {",
    "        rule 10 {",
    "            outbound-interface {",
    "                name eth0",  # 20
    "            }",
    "        }",
    "    }",
    "}",
    "protocols {",  # 25
    "    bgp {",
    "        system-as 65000",
    "    }",
    "    static {",
    "        route 0.0.0.0/0 {",  # 30
    "            next-hop 192.0.2.254 {",
    "            }",
    "        }",
    "    }",
    "    bfd {",  # 35
    "        peer 192.0.2.9 {",
    "        }",
    "    }",
    "}",
    "service {",  # 40
    "    dhcp-server {",
    "        shared-network-name fakeNetwork {",
    "        }",
    "    }",
    "    ssh {",  # 45
    "        port 22",
    "    }",
    "    fake.word {",
    "    }",
    "}",  # 50
    "system {",
    "    host-name edge1",
    "    syslog {",
    "        global {",
    "            facility all {",  # 55
    "                level info",
    "            }",
    "        }",
    "    }",
    "}",  # 60
    "high-availability {",
    "    vrrp {",
    "        group fakeGroup {",
    "        }",
    "    }",  # 65
    "}",
    "qos {",
    "    policy {",
    "        shaper fakeShaper {",
    "        }",  # 70
    "    }",
    "    interface eth0 {",
    "        egress fakeShaper",
    "    }",
    "}",  # 75
    "vpn {",
    "    ipsec {",
    "        interface eth0",
    "    }",
    "}",  # 80
    "vrf {",
    "    bind-to-all",
    "}",
    "lorem {",
    "    ipsum fakeIpsum",  # 85
    "}",
    "vyos@vyos:~$ fakePrompt",
    "// Warning: Do not remove the following line.",
    "",
))

#: The row of CONFIG's bridge, which names it and its port
#: (``tests/unit/migration/test_a_bridge_is_said.py``).
BRIDGE_ROW = (
    "interfaces bridge br0: it connects eth1, which is not translated: "
    "connect them on the target by hand, as the source does; the job is partial for this"
)

#: CONFIG's rows, typed by hand.  First the sections', in the order of
#: their tables (``nat`` and ``vpn`` at the top, then ``bgp`` under
#: ``protocols``) and the bridge's; then the parser's, for the paths nothing reads in the
#: order they come, ``service`` alone for a word that is not shown, and
#: ``qos policy`` for the ``policy`` node of ``qos``, which is no
#: section; and last the three lines in no node it knows: ``lorem`` and
#: its line, whose word is no node's, and the prompt.
CONFIG_ROWS = [
    "nat",
    "vpn",
    "bgp",
    BRIDGE_ROW,
    "interfaces bridge",
    "interfaces wireguard",
    "protocols bfd",
    "service dhcp-server",
    "service ssh",
    "service",
    "system syslog",
    "high-availability vrrp",
    "qos policy",
    "qos interface",
    "vrf bind-to-all",
    MANY_UNKNOWN.format(count=3, first=84),
]

#: CONFIG as ``show configuration commands`` prints it, typed by hand,
#: with the same stray lines at its end.
SET_CONFIG = "\n".join((
    "set interfaces ethernet eth0 address '192.0.2.1/24'",  # 1
    "set interfaces ethernet eth0 description 'fakeUplink'",
    "set interfaces bridge br0 member interface eth1",
    "set interfaces wireguard wg0 private-key 'fakePrivateKeyValue='",
    "set nat source rule 10 outbound-interface name 'eth0'",  # 5
    "set protocols bgp system-as '65000'",
    "set protocols static route 0.0.0.0/0 next-hop 192.0.2.254",
    "set protocols bfd peer 192.0.2.9",
    "set service dhcp-server shared-network-name fakeNetwork",
    "set service ssh port '22'",  # 10
    "set service fake.word",
    "set system host-name 'edge1'",
    "set system syslog global facility all level 'info'",
    "set high-availability vrrp group fakeGroup",
    "set qos policy shaper fakeShaper",  # 15
    "set qos interface eth0 egress 'fakeShaper'",
    "set vpn ipsec interface 'eth0'",
    "set vrf bind-to-all",
    "set lorem ipsum 'fakeIpsum'",
    "vyos@vyos:~$ fakePrompt",  # 20
    "",
))

#: How many distinct rows of this kind the committed VyOS inputs give
#: together.  It moves when a path is read, or an input is added; it
#: moved from 14 when ``qos policy`` was no longer taken for the
#: ``policy`` section.
COMMITTED_NODE_ROWS = 15


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """Each line of curly-brace *text* that is not empty and is no
    comment, stripped, with its number."""
    for number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if stripped and not stripped.startswith(("//", "/*", "*")):
            yield number, stripped


def _by_hand(text: str) -> tuple[list[str], list[int]]:
    """Each path in the top two levels of curly-brace *text* that is not
    read and is no section, under a node whose word is one of ROOTS and
    that is no section, as its words -- the word of the root alone where the
    second is of another shape -- in the order first met, each once; and
    the numbers of the lines in no node, or in a node at the top whose
    word is not one of ROOTS.  A node opens at a line that ends in
    ``{`` and ends at the ``}`` that matches it; a line that ends in
    ``{ }`` opens one and ends it."""
    unread: dict[str, None] = {}
    nowhere: list[int] = []
    depth = 0
    root = kind = ""
    for number, line in _lines(text):
        if line == "}":
            depth -= 1
            continue
        once = line.endswith("}") and line[:-1].rstrip().endswith("{")
        opens = once or line.endswith("{")
        word = line.split()[0]
        if depth == 0:
            if not opens:
                nowhere.append(number)
                continue
            root = word
            if word in DETECTORS_AT_THE_TOP:
                kind = "detector's"
            elif word in ROOTS:
                kind = "known"
            else:
                kind = "unknown"
        elif (
            depth == 1 and kind == "known"
            and (root, word) not in READ
            and not (root == "protocols" and word in PROTOCOLS)
        ):
            unread[f"{root} {word}" if _A_WORD.fullmatch(word) else root] = None
        if kind == "unknown":
            nowhere.append(number)
        if opens and not once:
            depth += 1
    return list(unread), nowhere


def _check_every_unread_path_is_said(
    text: str, nowhere: list[int] | None = None,
) -> list[str]:
    """Each path nothing reads is said by a row of its kind, in the order
    met, each row says one, and the lines in no node are counted -- by
    the line numbers *nowhere* where they are given (a ``set`` form's,
    as written).  Past ``LEFT_OUT_ROWS_SHOWN`` rows the rest are counted
    in one row.  Returns the rows of this kind."""
    tree = get_codec("vyos").parse(text)
    brace = vp._setform_to_brace(text)
    unread, counted_lines = _by_hand(brace)
    if nowhere is not None:
        counted_lines = nowhere
    rows = [
        row for row in tree.dropped_tier3_sections
        if _A_NODE_ROW.match(row) or _A_MORE_ROW.match(row)
    ]
    expected = list(unread)
    if len(expected) > LEFT_OUT_ROWS_SHOWN:
        unlisted = len(expected) - LEFT_OUT_ROWS_SHOWN
        expected[LEFT_OUT_ROWS_SHOWN:] = [
            f"({unlisted} more configuration nodes not read; not listed)"
        ]
    assert rows == expected
    counted = []
    if len(counted_lines) == 1:
        counted = [ONE_UNKNOWN.format(first=counted_lines[0])]
    elif counted_lines:
        counted = [MANY_UNKNOWN.format(count=len(counted_lines), first=counted_lines[0])]
    assert [row for row in tree.dropped_tier3_sections if is_no_command_row(row)] == counted
    return [row for row in rows if _A_NODE_ROW.match(row)]


def test_each_node_nothing_reads_is_a_row() -> None:
    """CONFIG's rows are the sections', the paths nothing reads and the
    lines in no node counted; and what its nodes that are read state is
    in the tree."""
    tree = get_codec("vyos").parse(CONFIG)
    assert tree.dropped_tier3_sections == CONFIG_ROWS
    _check_every_unread_path_is_said(CONFIG)
    assert tree.hostname == "edge1"
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert [(a.ip, a.prefix_length) for a in by_name["eth0"].ipv4_addresses] == [("192.0.2.1", 24)]
    assert [route.destination for route in tree.static_routes] == ["0.0.0.0/0"]


def test_a_row_shows_no_value() -> None:
    """A row is a path: a name, a key or a value under it is not in it,
    nor any word of a line in no node.  The bridge's own row names the
    bridge and its port, and is compared whole above."""
    rows = get_codec("vyos").parse(CONFIG).dropped_tier3_sections
    assert not [
        row for row in rows if row != BRIDGE_ROW
        if "fake" in row.lower() or "lorem" in row or "br0" in row or "wg0" in row
    ], rows


def test_the_set_form_gives_the_same_rows() -> None:
    """The ``set`` form of CONFIG gives its rows, and counts the lines in
    no node by the lines as they were written: the ``set`` line of
    ``lorem`` and the prompt, 19 and 20."""
    tree = get_codec("vyos").parse(SET_CONFIG)
    assert tree.dropped_tier3_sections == [
        *CONFIG_ROWS[:-1], MANY_UNKNOWN.format(count=2, first=19),
    ]
    _check_every_unread_path_is_said(SET_CONFIG, nowhere=[19, 20])
    assert tree.hostname == "edge1"


def test_a_vrf_setting_at_the_top_is_in_the_vrf_node() -> None:
    """``set vrf bind-to-all`` is a setting of the ``vrf`` node at the
    top, which VyOS prints ``vrf { bind-to-all }``.  Read as an
    interface's binding, it was a line at the top, in no node.  The
    binding itself is read as it was."""
    brace = vp._setform_to_brace("set vrf bind-to-all\n")
    assert [line.strip() for line in brace.splitlines()] == ["vrf {", "bind-to-all", "}"]
    tree = get_codec("vyos").parse("\n".join((
        "set vrf bind-to-all",
        "set vrf name fakeRed table '100'",
        "set interfaces ethernet eth0 vrf 'fakeRed'",
        "set interfaces ethernet eth0 address '192.0.2.1/24'",
        "",
    )))
    assert tree.dropped_tier3_sections == ["vrf bind-to-all"]
    by_name = {iface.name: iface for iface in tree.interfaces}
    assert by_name["eth0"].vrf == "fakeRed"


def test_the_committed_inputs_give_their_rows() -> None:
    """Over the committed VyOS inputs each path nothing reads is a row
    and each row a path nothing reads, and the rows of this kind number
    what is counted here."""
    assert VYOS_CAPTURES
    found: set[str] = set()
    for path in VYOS_CAPTURES:
        found.update(_check_every_unread_path_is_said(path.read_text(encoding="utf-8")))
    assert len(found) == COMMITTED_NODE_ROWS


def test_the_roots_are_the_committed_inputs_and_the_guide() -> None:
    """The words typed in COMMITTED_ROOTS are the words of the nodes at
    the top of the committed inputs, read here, and no other; and the
    parser's list is those and the guide's."""
    words: set[str] = set()
    for path in VYOS_CAPTURES:
        depth = 0
        for _number, line in _lines(vp._setform_to_brace(path.read_text(encoding="utf-8"))):
            if line == "}":
                depth -= 1
            elif line.endswith("{"):
                if depth == 0:
                    words.add(line.split()[0])
                depth += 1
    assert words == COMMITTED_ROOTS
    assert vp._ROOTS == ROOTS


def test_the_rows_are_bounded() -> None:
    """Past ``LEFT_OUT_ROWS_SHOWN`` paths one row counts the rest, and any
    number of lines in no node is one row."""
    def letters(n: int) -> str:
        return "".join(chr(ord("a") + int(d)) for d in str(n))

    kinds = LEFT_OUT_ROWS_SHOWN + 100
    text = "service {\n"
    text += "".join(f"    kind{letters(n)} {{\n    }}\n" for n in range(kinds))
    text += "}\n" + "fakeStray x\n" * 1000
    rows = get_codec("vyos").parse(text).dropped_tier3_sections
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 2
    assert rows[LEFT_OUT_ROWS_SHOWN] == "(100 more configuration nodes not read; not listed)"
    assert rows[-1] == MANY_UNKNOWN.format(count=1000, first=2 * kinds + 3)


def test_a_job_says_the_rows() -> None:
    """A job from VyOS says them, and what those nodes hold is in no
    output."""
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("juniper_junos"), CONFIG, port_rename_map={},
    )
    assert job.rendered, job.error
    for row in CONFIG_ROWS:
        assert row in job.dropped_tier3_sections, row
    for value in (
        "fakePrivateKeyValue", "fakeNetwork", "fakeGroup", "fakeShaper", "fakeIpsum",
        "fakePrompt", "fake.word",
    ):
        assert value not in job.rendered, value


def test_a_text_that_is_no_config_is_still_said_to_be_none() -> None:
    """Text that is no config, given as VyOS, has the row that counts its
    lines and nothing else, and its job is ``partial``: the row is no
    sign that the text was a config.  A node's row is."""
    garbage = "lorem ipsum dolor\nsit {\n    amet\n}\n"
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("juniper_junos"), garbage, port_rename_map={},
    )
    assert job.dropped_tier3_sections == [MANY_UNKNOWN.format(count=3, first=1)]
    assert job.status is MigrationJobStatus.partial
    known = run_plan_with_checked_names(
        get_codec("vyos"), get_codec("juniper_junos"),
        "service {\n    ssh {\n        port 22\n    }\n}\n", port_rename_map={},
    )
    assert known.dropped_tier3_sections == ["service ssh"]
    assert known.status is MigrationJobStatus.completed


def test_the_codec_reads_with_the_parser() -> None:
    """The codec's parse is the parser's: the sections' rows are put in
    by the parser, once, and the codec adds none."""
    assert get_codec("vyos").parse(CONFIG).dropped_tier3_sections == (
        vp.parse_intent(CONFIG).dropped_tier3_sections
    )


# ---------------------------------------------------------------------------
# The check can fail
# ---------------------------------------------------------------------------


def test_the_check_fails_without_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the rows taken out, the check fails."""
    monkeypatch.setattr(vp, "unread_node_rows", lambda paths, **counts: [])
    with pytest.raises(AssertionError):
        _check_every_unread_path_is_said(CONFIG)


def test_the_check_fails_for_a_row_of_a_path_that_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row for a path a reader takes says no path nothing reads: the
    check fails."""
    real = vp.unread_node_rows
    monkeypatch.setattr(
        vp, "unread_node_rows",
        lambda paths, **counts: real([("system", "login"), *paths], **counts),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_path_is_said(CONFIG)


def test_the_check_fails_for_every_word_a_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were every word at the top taken for a node's, ``lorem`` would not
    be counted: the check fails."""
    monkeypatch.setattr(vp, "_ROOTS", frozenset({*vp._ROOTS, "lorem"}))
    with pytest.raises(AssertionError):
        _check_every_unread_path_is_said(CONFIG)


def test_the_check_fails_for_lines_left_uncounted(monkeypatch: pytest.MonkeyPatch) -> None:
    """With the lines in no node left uncounted, the check fails."""
    real = vp.unread_node_rows
    monkeypatch.setattr(
        vp, "unread_node_rows",
        lambda paths, **counts: real(paths, in_no_node=0, first_in_no_node=0),
    )
    with pytest.raises(AssertionError):
        _check_every_unread_path_is_said(CONFIG)
