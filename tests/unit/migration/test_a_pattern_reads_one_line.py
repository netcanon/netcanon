"""A pattern applied to a whole config reads one line of it.

A parser that applies a pattern to the whole text under ``re.MULTILINE``
anchors it at each line with ``^`` -- and ``\\s`` matches a line break,
so white space written ``\\s`` went on to the next line.  A word with
nothing after it on its line took the first word of the NEXT line for
its value, and the line after it was read twice, once as itself and
once as the value: a bare ``hostname`` named the device after the line
that followed it, an NX-OS ``snmp-server user`` line with no ``auth``
took its key from the line after it, an EOS ``ip route`` took a gateway
or a distance from the next line, and an EOS ``snmp-server community``
line with no ``ro``/``rw`` took the ``ro`` of a ``router bgp`` line and
was then said by nothing.  White space in such a pattern is
``[^\\S\\n]``: white space on the line.  (The parsers' own words for it:
"the plain ``\\s`` form bleeds across line boundaries", the EOS
``username`` reader, whose trailing group took the next line's
``username``.)

Reached: every pattern the product holds that the cost check finds
(:func:`tests.unit.test_untrusted_text_cost._every_regex` -- source
literals, compiled patterns and pattern-shaped strings a module or a
class keeps) under ``netcanon/migration``, that is compiled or applied
with ``re.MULTILINE`` (a kept string, whose flags are not known there,
as the worst case).  For each, one text per combination of its
alternatives (``_flat``), with a line break put in, or put for a
character, at each place of it: a match that starts on the first line
and goes on to something that is not white space on the next has read
two lines, however the text was built.

Not reached: a pattern assembled at call time that nothing keeps; a
pattern applied to a whole text WITHOUT ``re.MULTILINE`` (``^`` is then
the start of the text; the readers of XML that do so span lines on
purpose); an alternative past the first eight combinations of a
pattern; and the shipped device definitions, whose probe patterns the
collectors apply to what a device prints in answer to a probe command,
not to a config.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from re import _parser as sre_parser
from typing import Any

import pytest

from netcanon.migration.canonical.intent import CanonicalSNMP, CanonicalSNMPCommunity
from netcanon.migration.codecs.registry import get_codec
from tests.unit.test_untrusted_text_cost import _every_regex, _flat, _sample

#: Patterns that read more than one line ON PURPOSE, each with why.
#: Keyed by the pattern.  An entry that does not read past its line
#: fails the test below, so this cannot go stale.
SPANS_LINES: dict[str, str] = {}


def _reads_past_its_line(pattern: str, flags: int) -> str | None:
    """A text on which *pattern* matches from its first line on to
    something that is not white space on a later one, or ``None``.  A
    kept string that is no pattern (``_every_regex`` takes any string a
    module keeps that reads like one) is ``None``."""
    try:
        compiled = re.compile(pattern, flags)
    except re.error:
        return None
    for nodes in _flat(sre_parser.parse(pattern, flags)):
        sample = _sample(nodes)
        if "\n" in sample or not compiled.match(sample):
            continue
        for at in range(1, len(sample) + 1):
            for text in (sample[:at] + "\n" + sample[at:], sample[:at] + "\n" + sample[at + 1 :]):
                found = compiled.match(text)
                if found and found.end() > at + 1 and text[at + 1 : found.end()].strip():
                    return text
    return None


def _config_patterns() -> dict[tuple[str, int], str]:
    return {
        (pattern, flags): where
        for (pattern, flags), where in _every_regex().items()
        if flags & re.MULTILINE and where.startswith(("netcanon/migration/", "netcanon.migration."))
    }


class TestEveryPatternReadsOneLine:
    def test_none_reads_past_its_line(self) -> None:
        found = _config_patterns()
        # The sources have to have been read at all.
        assert len(found) > 200
        assert any(where.startswith("netcanon/migration/_tier3_detection.py") for where in found.values())
        assert any(where.endswith("/parse.py") or ".parse." in where for where in found.values())
        crossing = {}
        for (pattern, flags), where in sorted(found.items(), key=lambda item: item[1]):
            text = _reads_past_its_line(pattern, flags)
            if text is not None and pattern not in SPANS_LINES:
                crossing[where] = (pattern, text)
        assert not crossing, (
            "white space in a pattern applied to a whole text is white space on the line, "
            "`[^\\S\\n]`, not `\\s`:\n"
            + "\n".join(f"  {where}: {pattern!r} reads on in {text!r}" for where, (pattern, text) in crossing.items())
        )

    def test_a_pattern_said_to_span_lines_does(self) -> None:
        held = dict(_config_patterns())
        for pattern in SPANS_LINES:
            assert pattern in held, pattern
            assert _reads_past_its_line(pattern, held[pattern]) is not None, pattern

    @pytest.mark.parametrize(
        ("pattern", "reads_on"),
        [
            (r"^hostname\s+(\S+)", True),
            (r"^hostname[^\S\n]+(\S+)", False),
            (r"^snmp-server location\s+(.+)$", True),
            (r"^snmp-server location[^\S\n]+(.+)$", False),
            # A trailing optional group, as the EOS route reader had it.
            (r"^ip route[^\S\n]+(\S+)[^\S\n]+(\S+)(?:\s+(\d+))?", True),
            (r"^ip route[^\S\n]+(\S+)[^\S\n]+(\S+)(?:[^\S\n]+(\d+))?", False),
            # Only the second alternative reads on.
            (r"^a[^\S\n]+b|^c\s+d", True),
            # A white space that may be none.
            (r"^!\s*Version", True),
            (r"^![^\S\n]*Version", False),
            # Trailing white space up to the end of a line is no value.
            (r"^end[^\S\n]*\s*$", False),
            # A class that names the line break, on purpose.
            (r"^vlan[^\S\n]+\d+[\s\S]{0,40}?untagged", True),
        ],
    )
    def test_the_check_sees_a_pattern_that_reads_on(self, pattern: str, reads_on: bool) -> None:
        assert (_reads_past_its_line(pattern, re.MULTILINE) is not None) is reads_on


def _snmp(tree: Any) -> object:
    return tree.snmp


def _routes(tree: Any) -> list[tuple[str, str, str, int]]:
    return [(r.destination, r.gateway, r.interface, r.metric) for r in tree.static_routes]


#: A word with nothing after it on its line, in each parser that reads
#: the whole text with such a pattern, typed by hand: the codec, the
#: text, what the tree holds of it, that value, and the rows the job has
#: to say (the line left unread, and the line after it as itself).  Up
#: to this change each line 2 was the value of line 1.
FORMS: list[tuple[str, str, Callable[[Any], object], object, list[str]]] = [
    ("arista_eos", "hostname\nspine1\n", lambda t: t.hostname, "", ["hostname"]),
    ("arista_eos", "dns domain\nexample\n", lambda t: t.domain, "", ["dns domain"]),
    ("arista_eos", "logging\nhost 192.0.2.5\n", lambda t: t.syslog_servers, [], ["logging"]),
    ("arista_eos", "snmp-server community\nzzword ro\n", _snmp, None, ["snmp-server community"]),
    # A community line that states no access is read-only on EOS; the
    # words of the next line, taken for the rest of it, would have been
    # a restriction, and the community left out.
    (
        "arista_eos",
        "snmp-server community public\nrouter bgp 65000\n",
        _snmp,
        CanonicalSNMP(communities=[CanonicalSNMPCommunity(community="public")]),
        ["router bgp"],
    ),
    ("arista_eos", "snmp-server location\nzzword more\n", _snmp, None, ["snmp-server location"]),
    ("arista_eos", "snmp-server contact\nzzword more\n", _snmp, None, ["snmp-server contact"]),
    ("arista_eos", "snmp-server host\n192.0.2.9 version 2c zzword\n", _snmp, None, ["snmp-server host"]),
    (
        "arista_eos",
        "ip route 10.0.0.0/8\n192.0.2.1\n",
        _routes,
        [],
        [
            "ip route: 1 route(s) in the global table whose line is not read, for its destination or "
            "its next hop: not in the output; the job is partial for this",
        ],
    ),
    (
        "arista_eos",
        "ip route 10.0.0.0/8 Ethernet1\n192.0.2.1\n",
        _routes,
        [("10.0.0.0/8", "", "Ethernet1", 0)],
        [],
    ),
    (
        "arista_eos",
        "ip route 10.0.0.0/8 192.0.2.1\n200\n",
        _routes,
        [("10.0.0.0/8", "192.0.2.1", "", 0)],
        [],
    ),
    (
        "arista_eos",
        "ipv6 route 2001:db8::/48 Ethernet1\n2001:db8::1\n",
        _routes,
        [("2001:db8::/48", "", "Ethernet1", 0)],
        [],
    ),
    (
        "arista_eos",
        "ip virtual-router mac-address\n00aa.00bb.00cc\n",
        lambda t: t.anycast_gateway_mac,
        "",
        ["ip virtual-router"],
    ),
    (
        "aruba_aoscx",
        "interface vlan10\n    active-gateway ip mac\n    00:00:5e:00:01:01\n",
        lambda t: t.anycast_gateway_mac,
        "",
        [],
    ),
    ("cisco_nxos", "version\n9.3(8)\n", lambda t: t.source_version, "", ["version"]),
    ("cisco_nxos", "ip domain-name\nexample\n", lambda t: t.domain, "", ["ip domain-name"]),
    ("cisco_nxos", "logging\nserver 192.0.2.5\n", lambda t: t.syslog_servers, [], ["logging"]),
    (
        "cisco_nxos",
        "snmp-server community\nfeature bgp\n",
        _snmp,
        None,
        ["snmp-server community", "feature bgp"],
    ),
    ("cisco_nxos", "snmp-server location\nzzword more\n", _snmp, None, ["snmp-server location"]),
    ("cisco_nxos", "snmp-server contact\nzzword more\n", _snmp, None, ["snmp-server contact"]),
    ("cisco_nxos", "snmp-server host\n192.0.2.9 traps version 2c zzword\n", _snmp, None, ["snmp-server host"]),
    (
        "cisco_nxos",
        "snmp-server user bob network-admin\nauth md5 0xfakekey localizedkey\n",
        _snmp,
        None,
        ["snmp-server user"],
    ),
    (
        "cisco_nxos",
        "fabric forwarding anycast-gateway-mac\n0000.2222.3333\n",
        lambda t: t.anycast_gateway_mac,
        "",
        ["fabric forwarding"],
    ),
    ("dell_os10", "hostname\nleaf1\n", lambda t: t.hostname, "", ["hostname"]),
    ("dell_os10", "! Version\n10.5.2.0\n", lambda t: t.source_version, "", []),
    ("dell_os10", "ip vrf\nzzred\n", lambda t: [r.name for r in t.routing_instances], [], ["ip vrf"]),
    ("dell_os10", "snmp-server community\nzzword ro\n", _snmp, None, ["snmp-server community"]),
    ("dell_os10", "snmp-server location\nzzword more\n", _snmp, None, ["snmp-server location"]),
    ("dell_os10", "snmp-server contact\nzzword more\n", _snmp, None, ["snmp-server contact"]),
    ("dell_os10", "snmp-server host\n192.0.2.9 traps version 2c zzword\n", _snmp, None, ["snmp-server host"]),
    ("juniper_junos", "set version\n21.4R1\n", lambda t: t.source_version, "", []),
    ("mikrotik_routeros", "# by RouterOS\n7.1\n", lambda t: t.source_version, "", []),
    ("vyos", "// Release version:\n1.4.0\n", lambda t: t.source_version, "", []),
]


@pytest.mark.parametrize(
    ("codec", "text", "read", "value", "said"),
    FORMS,
    ids=[f"{codec}-{text.split(chr(10))[0]}" for codec, text, *_ in FORMS],
)
def test_a_value_is_not_taken_from_the_next_line(
    codec: str, text: str, read: Callable[[Any], object], value: object, said: list[str]
) -> None:
    tree = get_codec(codec).parse(text)
    assert read(tree) == value
    for row in said:
        assert row in tree.dropped_tier3_sections, (row, tree.dropped_tier3_sections)
