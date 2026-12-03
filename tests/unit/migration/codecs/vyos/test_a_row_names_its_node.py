"""A VyOS Tier-3 row names the node it stands for, by its place in the tree.

The VyOS detector of Tier-3 sections was a list of patterns run over the
text, each taking a word at the start of a line at any depth:
``nat``, ``nat66``, ``firewall``, ``policy`` and ``vpn`` with any
indentation, and ``bgp``, ``ospf``, ``ospfv3``, ``rip`` and ``isis``
with some.  So the ``policy`` node of ``qos`` -- a traffic policy -- was
given the row of the top-level ``policy`` node (route maps, prefix
lists), and was in no row of its own; a ``redistribute bgp`` under
``protocols ospf`` was a row for a BGP the config did not run; the
``nat-traversal`` setting of ``vpn ipsec`` was a ``nat`` row; and a
``protocols { bgp { ... } }`` written with no indentation was no
``bgp`` row.

Now a node is a section by its place, which the parser's walk knows
from the braces whatever the indentation
(``_tier3_detection.vyos_section_row``): five words are sections at the
top, and the routing protocols are sections under ``protocols`` -- at
the top, or in a VRF.  Those are typed here with the reason each may be
deeper than the top, and held to the module's tables; every other node
with such a word is the parser's row for the node it is in
(``qos policy``), or in a node that has one.

The committed VyOS inputs give the rows they gave, but one: the
``policy`` node of ``qos`` in ``houdev_vyos_dhcpv6_pd_client.conf`` is
``qos policy`` now, not ``policy`` (the CHANGELOG says so).
"""

from __future__ import annotations

import pytest

from netcanon.migration import _tier3_detection as t3
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import parse as vp
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

#: The sections at the top: each is a node at the top of a VyOS
#: configuration and nowhere else, and is held to the top.
AT_THE_TOP = ("nat", "nat66", "firewall", "policy", "vpn")

#: The sections that may be deeper than the top, and why: a routing
#: protocol is a node under ``protocols``, which VyOS has at the top and
#: in a VRF (``set vrf name <name> protocols ...``, VyOS, "VRF").  It is
#: held to those two places.
DEEPER = dict.fromkeys(
    ("bgp", "ospf", "ospfv3", "rip", "isis"),
    "a node under protocols, at the top or in a VRF",
)
UNDER_PROTOCOLS = tuple(DEEPER)

#: Nodes a section's word is met under that are no place of a section.
ELSEWHERE = (
    ("qos",), ("service",), ("system",), ("interfaces", "ethernet"),
    ("interfaces", "ethernet", "ip"), ("vrf", "name"), ("vpn", "ipsec"),
    ("protocols", "ospf", "redistribute"), ("protocols", "bgp", "address-family"),
    ("policy",), ("firewall",),
)


def _rows(text: str) -> list[str]:
    return get_codec("vyos").parse(text).dropped_tier3_sections


def _sections(rows: list[str]) -> list[str]:
    """The rows of *rows* that are a section's."""
    return [row for row in rows if row in (*AT_THE_TOP, *UNDER_PROTOCOLS)]


# ---------------------------------------------------------------------------
# Each section is held to its place
# ---------------------------------------------------------------------------


def test_the_tables_are_typed_here() -> None:
    """The module's sections are the ones typed here, in the order their
    rows come."""
    assert t3.VYOS_SECTIONS_AT_THE_TOP == AT_THE_TOP
    assert t3.VYOS_SECTIONS_UNDER_PROTOCOLS == UNDER_PROTOCOLS


@pytest.mark.parametrize("word", AT_THE_TOP)
def test_a_section_at_the_top_is_held_to_the_top(word: str) -> None:
    """A section at the top is its row there, and under any node is no
    section: the same word further in is another node."""
    assert t3.vyos_section_row((word,)) == word
    for above in (*ELSEWHERE, ("protocols",), ("vrf", "name", "protocols")):
        assert t3.vyos_section_row((*above, word)) is None, above


@pytest.mark.parametrize("word", UNDER_PROTOCOLS)
def test_a_protocol_is_held_to_protocols(word: str) -> None:
    """A routing protocol is its row under ``protocols`` at the top and
    in a VRF (the reason it may be deeper than the top), and nowhere
    else: not at the top, and not as a setting of another node."""
    assert DEEPER[word]
    assert t3.vyos_section_row(("protocols", word)) == word
    assert t3.vyos_section_row(("vrf", "name", "protocols", word)) == word
    assert t3.vyos_section_row((word,)) is None
    for above in ELSEWHERE:
        assert t3.vyos_section_row((*above, word)) is None, above


def test_no_section_is_deeper_than_a_vrfs_protocol() -> None:
    """A caller need ask of no node deeper than ``VYOS_SECTION_DEPTH``."""
    deepest = ("vrf", "name", "protocols", "bgp")
    assert len(deepest) == t3.VYOS_SECTION_DEPTH
    for word in (*AT_THE_TOP, *UNDER_PROTOCOLS):
        assert t3.vyos_section_row(("a", "vrf", "name", "protocols", word)) is None


# ---------------------------------------------------------------------------
# The parser gives each node its row
# ---------------------------------------------------------------------------


QOS_POLICY = "\n".join((
    "qos {",
    "    policy {",
    "        shaper fakeShaper {",
    "            bandwidth 10mbit",
    "        }",
    "    }",
    "}",
    "",
))


def test_the_policy_of_qos_is_the_row_of_qos() -> None:
    """The ``policy`` node of ``qos`` is a traffic policy: its row is
    ``qos policy``, and the top-level ``policy`` section has none."""
    assert _rows(QOS_POLICY) == ["qos policy"]


def test_the_policy_at_the_top_is_its_section() -> None:
    assert _rows("policy {\n    route-map fakeMap {\n    }\n}\n") == ["policy"]


@pytest.mark.parametrize("word", AT_THE_TOP)
def test_a_top_word_in_another_node_is_that_nodes_row(word: str) -> None:
    """Under a node the parser knows, in the top two levels, the word is
    a path of that node; deeper, it is in that node's row."""
    assert _rows(f"service {{\n    {word} {{\n    }}\n}}\n") == [f"service {word}"]
    assert _rows(f"service {{\n    ssh {{\n        {word} {{\n        }}\n    }}\n}}\n") == [
        "service ssh",
    ]


@pytest.mark.parametrize("word", UNDER_PROTOCOLS)
def test_a_protocol_redistributed_is_no_section(word: str) -> None:
    """``redistribute <protocol>`` under another protocol is a setting of
    that protocol, not a protocol the config runs."""
    other = "isis" if word != "isis" else "ospf"
    text = (
        f"protocols {{\n    {other} {{\n        redistribute {{\n"
        f"            {word} {{\n            }}\n        }}\n    }}\n}}\n"
    )
    assert _sections(_rows(text)) == [other]


@pytest.mark.parametrize("word", UNDER_PROTOCOLS)
def test_a_protocol_of_a_vrf_is_its_section(word: str) -> None:
    text = (
        "vrf {\n    name fakeRed {\n        table 100\n        protocols {\n"
        f"            {word} {{\n            }}\n        }}\n    }}\n}}\n"
    )
    assert _sections(_rows(text)) == [word]


def test_nat_traversal_is_no_nat() -> None:
    """A setting of ``vpn ipsec`` whose word begins ``nat-`` is no
    ``nat`` section."""
    assert _rows("vpn {\n    ipsec {\n        nat-traversal enable\n    }\n}\n") == ["vpn"]


#: A config with a section of each kind, a node of ``qos`` and a
#: redistributed protocol, and its rows typed by hand: the sections in
#: the order of their tables, whatever order the text has them in, then
#: the parser's own.
MIXED = "\n".join((
    "protocols {",
    "    ospf {",
    "        redistribute {",
    "            bgp {",
    "            }",
    "        }",
    "    }",
    "}",
    "qos {",
    "    policy {",
    "        shaper fakeShaper {",
    "        }",
    "    }",
    "}",
    "vpn {",
    "    ipsec {",
    "        nat-traversal enable",
    "    }",
    "}",
    "nat {",
    "    source {",
    "    }",
    "}",
    "",
))
MIXED_ROWS = ["nat", "vpn", "ospf", "qos policy"]


def test_a_mixed_config_gives_its_rows_by_hand() -> None:
    assert _rows(MIXED) == MIXED_ROWS


@pytest.mark.parametrize(
    "indent", ["", "\t", "  ", "        "], ids=["none", "tab", "two", "eight"],
)
def test_the_indentation_does_not_name_a_node(indent: str) -> None:
    """The braces say where a node is: written with no indentation, with
    tabs, or with another width, the rows are the same."""
    text = "\n".join(
        indent * ((len(line) - len(line.lstrip(" "))) // 4) + line.lstrip(" ")
        for line in MIXED.splitlines()
    )
    assert _rows(text) == MIXED_ROWS


def test_the_set_form_gives_the_same_rows() -> None:
    text = "\n".join((
        "set protocols ospf redistribute bgp",
        "set qos policy shaper fakeShaper bandwidth '10mbit'",
        "set vpn ipsec nat-traversal 'enable'",
        "set nat source rule 10 outbound-interface name 'eth0'",
        "set vrf name fakeRed table '100'",
        "set vrf name fakeRed protocols rip network '192.0.2.0/24'",
        "",
    ))
    assert _rows(text) == ["nat", "vpn", "ospf", "rip", "qos policy"]


# ---------------------------------------------------------------------------
# The committed inputs
# ---------------------------------------------------------------------------


#: The sections of each committed VyOS input, read by hand, in the order
#: of the tables; an input not listed has none.  ``houdev``'s ``qos``
#: node holds a ``policy`` node, which is no section.
SECTIONS_BY_HAND = {
    "houdev_vyos_dhcpv6_pd_client.conf": ["nat", "firewall"],
    "pc5-round1-border.conf": ["ospf"],
    "pc5-round1-core.conf": ["ospf"],
    "pc5-round3b-routera.conf": ["bgp"],
    "pc5-round3b-routerb.conf": ["bgp"],
    "pc5-round3b-routerd.conf": ["bgp"],
    "pc5-round3b-routere.conf": ["bgp"],
    "scottlaird-vyos-parser.conf": ["firewall"],
}

VYOS_CAPTURES = [path for codec, _, path in CAPTURES if codec == "vyos"]


def _by_place(text: str) -> list[str]:
    """The sections of curly-brace *text*, read here: a node is a line
    that ends in ``{`` and ends at the ``}`` that matches it, and a
    section is one of the five at the top, or a protocol whose node is
    under ``protocols`` at the top or in a VRF."""
    found: list[str] = []
    path: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("//", "/*")):
            continue
        if line == "}":
            path.pop()
            continue
        if not line.endswith("{"):
            continue
        word = line.split()[0]
        if (not path and word in AT_THE_TOP) or (
            word in DEEPER and path in (["protocols"], ["vrf", "name", "protocols"])
        ):
            found.append(word)
        path.append(word)
    order = [*AT_THE_TOP, *UNDER_PROTOCOLS]
    return sorted(dict.fromkeys(found), key=order.index)


def test_the_table_has_every_committed_input() -> None:
    assert VYOS_CAPTURES
    assert set(SECTIONS_BY_HAND) <= {path.name for path in VYOS_CAPTURES}


@pytest.mark.parametrize("path", VYOS_CAPTURES, ids=[path.name for path in VYOS_CAPTURES])
def test_a_committed_input_gives_the_sections_by_hand(path: object) -> None:
    """Read here and by the parser, each committed input has the sections
    the hand found."""
    text = path.read_text(encoding="utf-8")
    hand = SECTIONS_BY_HAND.get(path.name, [])
    assert _by_place(vp._setform_to_brace(text)) == hand
    assert _sections(_rows(text)) == hand


def test_the_policy_of_qos_in_a_committed_input_is_its_row() -> None:
    """The one committed input that changed: its ``qos policy`` node."""
    (path,) = [p for p in VYOS_CAPTURES if p.name == "houdev_vyos_dhcpv6_pd_client.conf"]
    rows = _rows(path.read_text(encoding="utf-8"))
    assert "qos policy" in rows
    assert "policy" not in rows


# ---------------------------------------------------------------------------
# The checks can fail
# ---------------------------------------------------------------------------


def _by_word(path: object) -> str | None:
    """A section by its word alone, at any depth: the old reading."""
    word = list(path)[-1]
    return word if word in (*AT_THE_TOP, *UNDER_PROTOCOLS) else None


def test_the_checks_fail_for_a_section_read_by_its_word(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were a section read by its word wherever it is, the ``qos policy``
    node, a redistributed protocol and the committed input that has one
    would each fail their checks."""
    monkeypatch.setattr(vp, "vyos_section_row", _by_word)
    with pytest.raises(AssertionError):
        test_the_policy_of_qos_is_the_row_of_qos()
    with pytest.raises(AssertionError):
        test_a_protocol_redistributed_is_no_section("bgp")
    (houdev,) = [p for p in VYOS_CAPTURES if p.name == "houdev_vyos_dhcpv6_pd_client.conf"]
    with pytest.raises(AssertionError):
        test_a_committed_input_gives_the_sections_by_hand(houdev)


def test_the_check_fails_for_a_protocol_held_to_the_top(monkeypatch: pytest.MonkeyPatch) -> None:
    """Were a protocol a section only at the top, a VRF's would be lost."""
    monkeypatch.setattr(
        vp, "vyos_section_row",
        lambda path: path[0] if len(path) == 1 and path[0] in AT_THE_TOP else None,
    )
    with pytest.raises(AssertionError):
        test_a_protocol_of_a_vrf_is_its_section("bgp")
