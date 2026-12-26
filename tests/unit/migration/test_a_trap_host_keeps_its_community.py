"""An SNMP trap host is sent its traps with the community its source names.

A host line names the community the host's traps are sent with: the
community word of a Cisco-style ``snmp-server host`` line, ``community``
on an AOS-S or AOS-CX host line or in a VyOS ``trap-target``, the name of the
Junos trap group (Junos sends the group's name as the community), the
FortiOS community record a host is under, RouterOS ``trap-community``.
Up to 0.8.2 the tree held a host as an address and nothing else, and
every target sent every host the device's FIRST community: a string the
host's receiver was not given, and a read credential sent to a host the
source had only sent traps.  And a host's community is often none of
the device's communities -- a Junos trap group is named for the traps,
not for a community -- which three targets cannot write as a host's
alone: IOS inserts a host line's unknown community as a community of
its own (Cisco documents it), and a FortiOS or RouterOS community record
answers queries.  Those hosts are review lines there, and the community
is written nowhere on them.

Every source grammar that names a host's community is typed below, with
what each host is sent written beside it by hand.  Every public codec is
a target, and its output is read as TEXT, by a reader typed here for each
grammar (never the codec's parser, which would agree with its own
renderer), and compared for EQUALITY with a table typed by hand.  Each
reader, and the table itself, is handed the defect it is for.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

PUBLIC = sorted(list_public_codecs())

FIRST = "fakeFirst"
SECOND = "fakeSecond"
TRAP_ONLY = "fakeTrapOnly"

#: A host sent the first community, one sent the second, one sent a
#: community the device does not have.
HOSTS = ("192.0.2.31", "192.0.2.32", "192.0.2.33")

#: How each target writes each of :data:`HOSTS`, typed by hand.  A
#: community: a line in force sends the host its traps with it.
#: ``review``: a review line, nothing in force.  ``none``: no line names
#: the host (the codec writes no trap host, and declares the loss).
WRITTEN: dict[str, tuple[str, str, str]] = {
    "arista_eos": (FIRST, SECOND, TRAP_ONLY),
    "aruba_aoscx": (FIRST, SECOND, TRAP_ONLY),
    "aruba_aoss": (FIRST, SECOND, TRAP_ONLY),
    "cisco_iosxe": (FIRST, SECOND, "review"),
    "cisco_iosxe_cli": (FIRST, SECOND, "review"),
    "cisco_iosxr": (FIRST, SECOND, "review"),
    "cisco_nxos": (FIRST, SECOND, TRAP_ONLY),
    "dell_os10": (FIRST, SECOND, TRAP_ONLY),
    "fortigate_cli": (FIRST, SECOND, "review"),
    "juniper_junos": (FIRST, SECOND, TRAP_ONLY),
    # RouterOS sends every host ONE community: the first host's.
    "mikrotik_routeros": (FIRST, "review", "review"),
    # OPNsense's SNMP plugin has no setting for a trap host.
    "opnsense": ("review", "review", "review"),
    "vyos": (FIRST, SECOND, TRAP_ONLY),
}

#: The column of :data:`WRITTEN` for a host sent each community.
_COLUMN = {FIRST: 0, SECOND: 1, TRAP_ONLY: 2}

#: The comment marker of each target that writes a comment line.
COMMENT = {
    "arista_eos": "!",
    "aruba_aoscx": "!",
    "cisco_iosxe_cli": "!",
    "cisco_iosxr": "!",
    "cisco_nxos": "!",
    "dell_os10": "!",
    "aruba_aoss": ";",
    "cisco_iosxe": "<!--",
    "fortigate_cli": "#",
    "juniper_junos": "#",
    "mikrotik_routeros": "#",
    "opnsense": "<!--",
    "vyos": "/*",
}

_CISCO_STYLE = {"arista_eos", "cisco_iosxe_cli", "cisco_nxos", "dell_os10"}

#: How each grammar states a community the device ANSWERS queries with,
#: typed by hand (``{c}`` is the community).  The IOS-XE NETCONF output
#: is read as one text, its lines joined (:func:`_joined`).
_ANSWERS: dict[str, str] = {
    "arista_eos": r"^snmp-server community {c}(?!\S)",
    "aruba_aoscx": r"^snmp-server community {c}(?!\S)",
    "aruba_aoss": r'^snmp-server community "{c}"',
    # A ``community-config`` entry of the native ``snmp-server``.
    "cisco_iosxe": r"<community-config(?: [^>]*)?><name>{c}</name>",
    "cisco_iosxe_cli": r"^snmp-server community {c}(?!\S)",
    "cisco_iosxr": r"^snmp-server community {c}(?!\S)",
    "cisco_nxos": r"^snmp-server community {c}(?!\S)",
    "dell_os10": r"^snmp-server community {c}(?!\S)",
    "fortigate_cli": r'^set name "{c}"$',
    "juniper_junos": r"^set snmp community {c}(?!\S)",
    "mikrotik_routeros": r"(?<!\S)name={c}(?!\S)",
    "opnsense": r"<(?:ro)?community>{c}</(?:ro)?community>",
    # A community node opens a block; a trap target's community is a leaf.
    "vyos": r"^community {c} \{{$",
}


# ---------------------------------------------------------------------------
# The readers
# ---------------------------------------------------------------------------


def _lines(out: str) -> list[str]:
    return [ln.strip() for ln in out.splitlines()]


def _naming(out: str, host: str) -> list[str]:
    """The lines of *out* that name *host*, an address that is not part
    of a longer one."""
    pattern = re.compile(rf"(?<![\d.]){re.escape(host)}(?![\d.])")
    return [ln for ln in _lines(out) if pattern.search(ln)]


def _is_comment(codec: str, line: str) -> bool:
    marker = COMMENT.get(codec)
    return bool(marker) and line.startswith(marker)


def _agent_on(codec: str, out: str) -> bool:
    """Whether the SNMP agent *out* configures answers and sends in the
    global table.  An AOS-CX switch enables it on no VRF until
    ``snmp-server vrf <name>`` names one (HPE, AOS-CX SNMP/MIB Guide,
    "Configuring SNMP", as its text is indexed), and ``default`` is the
    global table; every other grammar here runs it there unless told."""
    if codec != "aruba_aoscx":
        return True
    return any(
        ln.split() == ["snmp-server", "vrf", "default"]
        for ln in _lines(out) if not _is_comment(codec, ln)
    )


def _joined(codec: str, out: str) -> str:
    """The lines of *out* that are not comments, stripped and joined: an
    XML output read as one text, whatever its line breaks."""
    return "".join(ln for ln in _lines(out) if not _is_comment(codec, ln))


#: The IOS-XE NETCONF ``host-config`` entry that sends a host its
#: traps: Cisco-IOS-XE-snmp's ``ip-community`` list (keys ``ip-address``
#: and ``community-or-user``; the port is the default, 162), or
#: ``ip-community-port`` with ``udp-port`` 162.
_NETCONF_HOST = (
    r"<(ip-community(?:-port)?)><ip-address>{a}</ip-address>"
    r"<community-or-user>([^<]*)</community-or-user>"
    r"(?:<udp-port>162</udp-port>)?(?:<version>(?:1|2c)</version>)?</\1>"
)


def _vyos_block(out: str, host: str) -> list[str] | None:
    """The statements of the VyOS ``trap-target <host> { ... }`` block,
    or ``None`` where there is no such block."""
    lines = _lines(out)
    opens = [i for i, ln in enumerate(lines) if ln == f"trap-target {host} {{"]
    if not opens:
        return None
    assert len(opens) == 1, (host, opens)
    body = []
    for line in lines[opens[0] + 1:]:
        if line == "}":
            return body
        body.append(line)
    raise AssertionError(f"trap-target {host}: no closing brace")


#: The line that sends a host its traps, in each grammar that writes
#: a host on one line whose community is a word of its own, typed by
#: hand (``{a}`` is the address).
_HOST_LINE = {
    # ``snmp-server host <address> {trap | inform} version {v1 | v2c}
    # community <string> [port <n>] [vrf <name>]``.
    "aruba_aoscx": (
        r"snmp-server host {a} (?:trap|inform) version v(?:1|2c) "
        r"community (\S+)(?: port \d+)?(?: vrf \S+)?"
    ),
    # ``snmp-server host <address> [clear] [traps | informs]
    # [version {1 | 2c}] <community> udp-port <port>``: a line sends
    # traps to port 162 only where it says so, Cisco's IOS XR
    # reference giving 161 as the default.
    "cisco_iosxr": (
        r"snmp-server host {a} (?:clear )?(?:traps |informs )?"
        r"(?:version (?:1|2c) )?(\S+) udp-port 162"
    ),
    "juniper_junos": r"set snmp trap-group (\S+) targets {a}",
}


def _sent_with(codec: str, out: str, host: str) -> str | None:
    """The community *out* sends *host* its traps with, read from its
    text in *codec*'s grammar, or ``None`` where no line in force that
    this reader knows names the host, or none that is sent anything."""
    if not _agent_on(codec, out):
        return None
    a = re.escape(host)
    lines = [ln for ln in _lines(out) if not _is_comment(codec, ln)]
    found: list[str] = []
    if codec in _CISCO_STYLE:
        for line in lines:
            m = re.match(rf"snmp-server host {a} (?:.* )?version 2c (\S+)", line)
            if m:
                found.append(m.group(1))
    elif codec in _HOST_LINE:
        sends = re.compile(_HOST_LINE[codec].replace("{a}", a))
        found = [m.group(1) for line in lines if (m := sends.fullmatch(line))]
    elif codec == "cisco_iosxe":
        joined = _joined(codec, out)
        found = [m.group(2) for m in re.finditer(_NETCONF_HOST.replace("{a}", a), joined)]
    elif codec == "aruba_aoss":
        for line in lines:
            m = re.match(rf'snmp-server host {a} community "([^"]*)"', line)
            if m:
                found.append(m.group(1))
    elif codec == "vyos":
        block = _vyos_block(out, host)
        if block is not None:
            # A trap target with no community of its own is sent none.
            found.append(next(
                (ln.split(None, 1)[1] for ln in block if ln.startswith("community ")),
                "",
            ))
    elif codec == "fortigate_cli":
        # A host is under the record whose ``set name`` comes before it.
        name = None
        inside = False
        for line in lines:
            if line == "config system snmp community":
                inside = True
            elif inside and (m := re.fullmatch(r'set name "([^"]*)"', line)):
                name = m.group(1)
            elif inside and re.match(rf'set ip "?{a}(?![\d.])', line):
                found.append(name or "")
    elif codec == "mikrotik_routeros":
        # Every host is sent the record ``trap-community`` names, by
        # default the default record (``public`` unless renamed).
        if any(re.search(rf"(?<!\S)trap-target=\S*(?<![\d.]){a}(?![\d.])", ln)
               for ln in lines):
            named = [m.group(1) for ln in lines
                     for m in [re.search(r"(?<!\S)trap-community=(\S+)", ln)] if m]
            default = [m.group(1) for ln in lines
                       for m in [re.match(r"set \[ find default=yes \] name=(\S+)", ln)] if m]
            found.append(named[-1] if named else default[-1] if default else "public")
    elif codec == "opnsense" and f"<traphost>{host}</traphost>" in lines:
        found.append(next(
            (m.group(1) for ln in lines
             for m in [re.fullmatch(r"<rocommunity>([^<]*)</rocommunity>", ln)] if m),
            "",
        ))
    assert len(found) <= 1, (codec, host, found)
    return found[0] if found else None


def _how(codec: str, out: str, host: str) -> str:
    """How *out* writes *host*: the community a line in force sends it,
    ``review``, ``none``, or -- what no row of the table says --
    ``comment`` (a comment that is not a review line), ``off`` (a line
    of an agent that is enabled nowhere, :func:`_agent_on`) or
    ``unread`` (a line in force this reader does not know)."""
    sent = _sent_with(codec, out, host)
    if sent is not None:
        return sent
    lines = _naming(out, host)
    if not lines:
        return "none"
    if not all(_is_comment(codec, ln) for ln in lines):
        return "unread" if _agent_on(codec, out) else "off"
    if all("review:" in ln for ln in lines):
        return "review"
    return "comment"


def _answers(codec: str, out: str, community: str) -> bool:
    """Whether *out* makes *community* one the device answers queries
    with, read from its text."""
    if not _agent_on(codec, out):
        return False
    compiled = re.compile(_ANSWERS[codec].format(c=re.escape(community)))
    if codec == "cisco_iosxe":
        return compiled.search(_joined(codec, out)) is not None
    return any(compiled.search(ln) for ln in _lines(out) if not _is_comment(codec, ln))


# ---------------------------------------------------------------------------
# Every target
# ---------------------------------------------------------------------------


def _tree() -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="cisco_iosxe_cli",
        hostname="r1",
        snmp=CanonicalSNMP(
            communities=[
                CanonicalSNMPCommunity(community=FIRST),
                CanonicalSNMPCommunity(community=SECOND),
            ],
            trap_hosts=[
                CanonicalSNMPTrapHost(address=HOSTS[0]),
                CanonicalSNMPTrapHost(address=HOSTS[1], community=SECOND),
                CanonicalSNMPTrapHost(address=HOSTS[2], community=TRAP_ONLY),
            ],
        ),
    )


def _written(target: str, tree: CanonicalIntent) -> tuple[str, ...]:
    out = get_codec(target).render(tree)
    return tuple(_how(target, out, host) for host in HOSTS)


def test_the_tables_name_every_public_codec() -> None:
    assert set(WRITTEN) == set(PUBLIC)
    assert set(_ANSWERS) == set(PUBLIC)


@pytest.mark.parametrize("target", PUBLIC)
def test_each_host_is_written_as_the_table_says(target: str) -> None:
    assert _written(target, _tree()) == WRITTEN[target]


@pytest.mark.parametrize("target", PUBLIC)
def test_no_target_answers_with_a_community_it_was_only_sent(target: str) -> None:
    """A community the source only SENDS is never one the target answers
    queries with; and where the host is not written in force, the
    community is in no line of the output at all."""
    out = get_codec(target).render(_tree())
    assert not _answers(target, out, TRAP_ONLY)
    if WRITTEN[target][2] != TRAP_ONLY:
        assert TRAP_ONLY not in out


@pytest.mark.parametrize(("second", "said"), [(SECOND, True), ("", False)])
def test_a_vyos_trap_target_is_one_address(second: str, said: bool) -> None:
    """A VyOS trap target is keyed by its address and holds one
    community: an address a source sends its traps with two is one
    target, sent the first, and the other host is a review line, said
    once however many lines send it; the same host twice is one target
    and nothing to say."""
    tree = _tree()
    tree.snmp.trap_hosts = [
        CanonicalSNMPTrapHost(address=HOSTS[0]),
        CanonicalSNMPTrapHost(address=HOSTS[0], community=second),
        CanonicalSNMPTrapHost(address=HOSTS[0], community=second),
    ]
    out = get_codec("vyos").render(tree)
    assert _vyos_block(out, HOSTS[0]) == [f"community {FIRST}"]
    comments = [ln for ln in _naming(out, HOSTS[0]) if _is_comment("vyos", ln)]
    assert len(comments) == (1 if said else 0)
    assert all("review:" in ln and SECOND not in ln for ln in comments)


def test_the_tree_as_it_was_fails_the_table() -> None:
    """Every host sent the first community, as the tree held them up to
    0.8.2: every target that writes the three hosts apart fails the
    table."""
    differs = set()
    for target in PUBLIC:
        tree = _tree()
        for host in tree.snmp.trap_hosts:
            host.community = ""
        if _written(target, tree) != WRITTEN[target]:
            differs.add(target)
    assert differs == {t for t in PUBLIC if len(set(WRITTEN[t])) > 1}
    assert differs == set(PUBLIC) - {"opnsense"}


# ---------------------------------------------------------------------------
# Each reader, handed what it is for
# ---------------------------------------------------------------------------

#: The line that enables an AOS-CX agent on the global table
#: (:func:`_agent_on`).
_CX_ON = "snmp-server vrf default\n"

_FORTIOS_UNDER_FIRST = (
    "config system snmp sysinfo\n    set status enable\nend\n"
    "config system snmp community\n"
    "    edit 1\n"
    '        set name "fakeFirst"\n'
    "        config hosts\n"
    "            edit 1\n"
    '                set ip "192.0.2.32 255.255.255.255"\n'
    "            next\n"
    "        end\n"
    "    next\n"
    "end\n"
)


@pytest.mark.parametrize(("codec", "text", "expected"), [
    ("arista_eos", "snmp-server host 192.0.2.32 vrf X version 2c fakeFirst udp-port 1\n", FIRST),
    ("cisco_iosxe_cli", "snmp-server host 192.0.2.32 version 2c fakeFirst\n", FIRST),
    ("cisco_nxos", "snmp-server host 192.0.2.32 traps version 2c fakeFirst\n", FIRST),
    ("dell_os10", "snmp-server host 192.0.2.32 traps version 2c fakeFirst\n", FIRST),
    ("aruba_aoss", 'snmp-server host 192.0.2.32 community "fakeFirst"\n', FIRST),
    ("aruba_aoscx", _CX_ON + "snmp-server host 192.0.2.32 trap version v2c community fakeFirst\n",
     FIRST),
    ("aruba_aoscx",
     _CX_ON + "snmp-server host 192.0.2.32 inform version v2c community fakeFirst port 1 vrf X\n",
     FIRST),
    ("aruba_aoscx", _CX_ON + "snmp-server host 192.0.2.32 trap version v3 user fakeFirst\n",
     "unread"),
    ("aruba_aoscx", "snmp-server host 192.0.2.32 trap version v2c community fakeFirst\n", "off"),
    ("aruba_aoscx",
     "snmp-server vrf mgmt\nsnmp-server host 192.0.2.32 trap version v2c community fakeFirst\n",
     "off"),
    ("aruba_aoscx", "! snmp-server host 192.0.2.32 -- review: why\n", "review"),
    ("juniper_junos", "set snmp trap-group fakeFirst targets 192.0.2.32\n", FIRST),
    ("vyos", "trap-target 192.0.2.32 {\n    community fakeFirst\n}\n", FIRST),
    ("vyos", "trap-target 192.0.2.32 {\n}\n", ""),
    ("fortigate_cli", _FORTIOS_UNDER_FIRST, FIRST),
    ("mikrotik_routeros",
     "/snmp\nset enabled=yes trap-target=192.0.2.32\n"
     "/snmp community\nset [ find default=yes ] name=fakeFirst\n", FIRST),
    ("mikrotik_routeros", "/snmp\nset enabled=yes trap-target=192.0.2.32\n", "public"),
    ("mikrotik_routeros",
     "/snmp\nset enabled=yes trap-target=192.0.2.31,192.0.2.32\n"
     "/snmp community\nadd name=fakeSecond\n/snmp\nset trap-community=fakeSecond\n", SECOND),
    ("opnsense", "<rocommunity>fakeFirst</rocommunity>\n<traphost>192.0.2.32</traphost>\n", FIRST),
    ("cisco_iosxe",
     "<host-config>\n  <ip-community>\n    <ip-address>192.0.2.32</ip-address>\n"
     "    <community-or-user>fakeFirst</community-or-user>\n    <version>2c</version>\n"
     "  </ip-community>\n</host-config>\n", FIRST),
    ("cisco_iosxe",
     "<ip-community-port><ip-address>192.0.2.32</ip-address>"
     "<community-or-user>fakeFirst</community-or-user><udp-port>162</udp-port>"
     "</ip-community-port>\n", FIRST),
    ("cisco_iosxe", "<!-- snmp-server host 192.0.2.32 - - review: why -->\n", "review"),
    # A longer address is another host.
    ("arista_eos", "snmp-server host 192.0.2.320 version 2c fakeFirst\n", "none"),
    # A comment is no line in force; a review line is told from it.
    ("cisco_iosxe_cli", "! snmp-server host 192.0.2.32 -- review: why\n", "review"),
    ("cisco_iosxe_cli", "! snmp-server host 192.0.2.32 version 2c fakeFirst\n", "comment"),
    ("mikrotik_routeros", "# /snmp trap-target 192.0.2.32 -- review: why\n", "review"),
    ("opnsense", "<!-- review: snmp trap host 192.0.2.32: why -->\n", "review"),
    # A host sent to another port, or in a VRF, is no host this reader
    # passes.
    ("cisco_iosxe",
     "<ip-community-port><ip-address>192.0.2.32</ip-address>"
     "<community-or-user>fakeFirst</community-or-user><udp-port>2000</udp-port>"
     "</ip-community-port>\n", "unread"),
    ("cisco_iosxe",
     "<ip-vrf-community><ip-address>192.0.2.32</ip-address><vrf>X</vrf>"
     "<community-or-user>fakeFirst</community-or-user></ip-vrf-community>\n", "unread"),
    # A line in force no reader knows is not passed as anything.
    ("cisco_iosxe_cli", "snmp-server host 192.0.2.32 fakeFirst\n", "unread"),
    ("juniper_junos", "set snmp trap-group fakeFirst targets 192.0.2.32 port 1\n", "unread"),
])
def test_each_reader_reads_what_it_is_handed(codec: str, text: str, expected: str) -> None:
    assert _how(codec, text, "192.0.2.32") == expected


@pytest.mark.parametrize(("codec", "answers", "sends"), [
    ("arista_eos", "snmp-server community fakeTrapOnly ro",
     "snmp-server host 192.0.2.33 version 2c fakeTrapOnly"),
    ("aruba_aoscx", _CX_ON + "snmp-server community fakeTrapOnly",
     _CX_ON + "snmp-server host 192.0.2.33 trap version v2c community fakeTrapOnly"),
    ("aruba_aoss", 'snmp-server community "fakeTrapOnly" Operator',
     'snmp-server host 192.0.2.33 community "fakeTrapOnly"'),
    ("cisco_iosxe",
     "<community-config xmlns=\"x\">\n  <name>fakeTrapOnly</name>\n"
     "  <permission>ro</permission>\n</community-config>",
     "<ip-community>\n  <ip-address>192.0.2.33</ip-address>\n"
     "  <community-or-user>fakeTrapOnly</community-or-user>\n</ip-community>"),
    ("cisco_iosxe_cli", "snmp-server community fakeTrapOnly RO",
     "snmp-server host 192.0.2.33 version 2c fakeTrapOnly"),
    ("cisco_iosxr", "snmp-server community fakeTrapOnly RO",
     "snmp-server host 192.0.2.33 traps version 2c fakeTrapOnly udp-port 162"),
    ("cisco_nxos", "snmp-server community fakeTrapOnly group network-operator",
     "snmp-server host 192.0.2.33 traps version 2c fakeTrapOnly"),
    ("dell_os10", "snmp-server community fakeTrapOnly ro",
     "snmp-server host 192.0.2.33 traps version 2c fakeTrapOnly"),
    ("fortigate_cli", '        set name "fakeTrapOnly"', ""),
    ("juniper_junos", "set snmp community fakeTrapOnly authorization read-only",
     "set snmp trap-group fakeTrapOnly targets 192.0.2.33"),
    ("mikrotik_routeros", "add name=fakeTrapOnly", "set trap-community=fakeTrapOnly"),
    ("opnsense", "<rocommunity>fakeTrapOnly</rocommunity>", ""),
    ("vyos", "community fakeTrapOnly {", "trap-target 192.0.2.33 {\ncommunity fakeTrapOnly\n}"),
])
def test_the_answers_reader_tells_a_community_from_a_host_sent_it(
    codec: str, answers: str, sends: str,
) -> None:
    assert _answers(codec, answers + "\n", TRAP_ONLY)
    if sends:
        assert not _answers(codec, sends + "\n", TRAP_ONLY)
    marker = COMMENT.get(codec)
    if marker:
        # A comment line answers nothing.
        assert not _answers(codec, f"{marker} {answers.strip()}\n", TRAP_ONLY)


# ---------------------------------------------------------------------------
# Every source grammar that names a host's community
# ---------------------------------------------------------------------------

#: A source text in each grammar, and what each of its hosts is sent,
#: typed by hand from the vendor's grammar for the line.
SOURCES: dict[str, tuple[str, str, list[tuple[str, str]]]] = {
    "IOS-XE": ("cisco_iosxe_cli", (
        "hostname r1\n"
        "!\n"
        "snmp-server community fakeFirst RO\n"
        "snmp-server community fakeSecond RO\n"
        "snmp-server host 192.0.2.41 version 2c fakeFirst\n"
        "snmp-server host 192.0.2.42 fakeSecond\n"
        "snmp-server host 192.0.2.43 traps version 2c fakeSecond\n"
        "snmp-server host 192.0.2.44 version 2c fakeSecond udp-port 162\n"
        "!\n"
        "end\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND),
        ("192.0.2.43", SECOND), ("192.0.2.44", SECOND)]),
    # Cisco's IOS XR reference, ``snmp-server host``: ``[clear |
    # encrypted] [traps | informs] [version {1 | 2c | 3 ...}]
    # <community> [udp-port <port>]``.  A host is read where its line
    # states port 162, the reference giving 161 as the default.
    "IOS XR": ("cisco_iosxr", (
        "hostname r1\n"
        "snmp-server community fakeFirst RO\n"
        "snmp-server community fakeSecond RO\n"
        "snmp-server host 192.0.2.41 traps version 2c fakeFirst udp-port 162\n"
        "snmp-server host 192.0.2.42 traps version 2c fakeSecond udp-port 162\n"
        "snmp-server host 192.0.2.43 clear traps version 1 fakeTrapOnly udp-port 162\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "EOS": ("arista_eos", (
        "hostname r1\n"
        "snmp-server community fakeFirst ro\n"
        "snmp-server community fakeSecond ro\n"
        "snmp-server host 192.0.2.41 version 2c fakeFirst\n"
        "snmp-server host 192.0.2.42 vrf default version 2c fakeSecond\n"
        "snmp-server host 192.0.2.43 traps version 2c fakeTrapOnly\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "NX-OS": ("cisco_nxos", (
        "hostname r1\n"
        "snmp-server community fakeFirst group network-operator\n"
        "snmp-server community fakeSecond group network-operator\n"
        "snmp-server host 192.0.2.41 traps version 2c fakeFirst\n"
        "snmp-server host 192.0.2.42 traps version 2c fakeSecond\n"
        "snmp-server host 192.0.2.43 traps version 2c fakeTrapOnly udp-port 162\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "OS10": ("dell_os10", (
        "hostname r1\n"
        "snmp-server community fakeFirst ro\n"
        "snmp-server community fakeSecond ro\n"
        "snmp-server host 192.0.2.41 traps version 2c fakeFirst\n"
        "snmp-server host 192.0.2.42 traps version 2c fakeSecond udp-port 162\n"
        "snmp-server host 192.0.2.43 traps version 2c fakeTrapOnly\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "AOS-S": ("aruba_aoss", (
        'hostname "r1"\n'
        'snmp-server community "fakeFirst" Operator\n'
        'snmp-server community "fakeSecond" Operator\n'
        'snmp-server host 192.0.2.41 community "fakeFirst"\n'
        'snmp-server host 192.0.2.42 community "fakeSecond" trap-level critical\n'
        'snmp-server host 192.0.2.43 "fakeTrapOnly"\n'
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    # HPE's AOS-CX SNMP/MIB Guide, ``snmp-server host`` (as its text is
    # indexed): ``{trap | inform} version {v1 | v2c} [community <s>]
    # [port <n>] [vrf <name>]``.  A host line with a port or a VRF is not
    # read (a row): the tree holds neither.
    "AOS-CX": ("aruba_aoscx", (
        "hostname r1\n"
        "snmp-server vrf default\n"
        "snmp-server community fakeFirst\n"
        "snmp-server community fakeSecond\n"
        "snmp-server host 192.0.2.41 trap version v2c community fakeFirst\n"
        "snmp-server host 192.0.2.42 trap version v2c community fakeSecond\n"
        "snmp-server host 192.0.2.43 trap version v1 community fakeTrapOnly\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "Junos": ("juniper_junos", (
        "set system host-name r1\n"
        "set snmp community fakeFirst authorization read-only\n"
        "set snmp community fakeSecond authorization read-only\n"
        "set snmp trap-group fakeFirst targets 192.0.2.41\n"
        "set snmp trap-group fakeSecond targets 192.0.2.42\n"
        "set snmp trap-group fakeTrapOnly targets 192.0.2.43\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "VyOS set": ("vyos", (
        "set system host-name 'r1'\n"
        "set service snmp community fakeFirst authorization 'ro'\n"
        "set service snmp community fakeSecond authorization 'ro'\n"
        "set service snmp trap-target 192.0.2.41\n"
        "set service snmp trap-target 192.0.2.42 community 'fakeSecond'\n"
        "set service snmp trap-target 192.0.2.43 community 'fakeTrapOnly'\n"
        "set service snmp trap-target 192.0.2.43 port '162'\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    "VyOS braces": ("vyos", (
        "service {\n"
        "    snmp {\n"
        "        community fakeFirst {\n"
        "            authorization ro\n"
        "        }\n"
        "        community fakeSecond {\n"
        "            authorization ro\n"
        "        }\n"
        "        trap-target 192.0.2.41 {\n"
        "        }\n"
        "        trap-target 192.0.2.42 {\n"
        "            community fakeSecond\n"
        "        }\n"
        "        trap-target 192.0.2.43 {\n"
        "            community fakeTrapOnly\n"
        "            port 162\n"
        "        }\n"
        "    }\n"
        "}\n"
        "system {\n"
        "    host-name r1\n"
        "}\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    # A FortiOS record answers only the hosts it lists: each lists the
    # whole address space for queries, and its host for traps alone, so
    # that neither community is restricted (a restricted one is left out
    # where a target has no form for its list:
    # ``test_a_community_only_its_hosts_query.py``).
    "FortiOS": ("fortigate_cli", (
        "config system global\n"
        '    set hostname "r1"\n'
        "end\n"
        "config system snmp sysinfo\n    set status enable\nend\n"
        "config system snmp community\n"
        "    edit 1\n"
        '        set name "fakeFirst"\n'
        "        config hosts\n"
        "            edit 1\n"
        "                set ip 0.0.0.0 0.0.0.0\n"
        "                set host-type query\n"
        "            next\n"
        "            edit 2\n"
        "                set ip 192.0.2.41 255.255.255.255\n"
        "                set host-type trap\n"
        "            next\n"
        "        end\n"
        "    next\n"
        "    edit 2\n"
        '        set name "fakeSecond"\n'
        "        config hosts\n"
        "            edit 1\n"
        "                set ip 0.0.0.0 0.0.0.0\n"
        "                set host-type query\n"
        "            next\n"
        "            edit 2\n"
        "                set ip 192.0.2.42 255.255.255.255\n"
        "                set host-type trap\n"
        "            next\n"
        "        end\n"
        "    next\n"
        "end\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND)]),
    # RouterOS sends every host the one record trap-community names.
    "RouterOS": ("mikrotik_routeros", (
        "/snmp community\n"
        "set [ find default=yes ] name=fakeFirst\n"
        "add name=fakeSecond\n"
        "/snmp\n"
        "set enabled=yes trap-community=fakeSecond trap-target=192.0.2.42,192.0.2.43\n"
        "/system identity\n"
        "set name=r1\n"
    ), [("192.0.2.42", SECOND), ("192.0.2.43", SECOND)]),
    # Cisco-IOS-XE-snmp (17.9, 17.12): ``host-config``'s ``ip-community``
    # (the default port) and ``ip-community-port`` (``udp-port`` 162),
    # and the older ``host`` list, which both releases mark deprecated.
    "IOS-XE NETCONF": ("cisco_iosxe", (
        '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">\n'
        '  <interfaces xmlns="http://openconfig.net/yang/interfaces">\n'
        "    <interface><name>GigabitEthernet1</name>"
        "<config><name>GigabitEthernet1</name></config></interface>\n"
        "  </interfaces>\n"
        '  <native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native">\n'
        "    <snmp-server>\n"
        '      <community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeFirst</name></community-config>\n"
        '      <community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeSecond</name><permission>ro</permission></community-config>\n"
        '      <host-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">\n'
        "        <ip-community><ip-address>192.0.2.41</ip-address>"
        "<community-or-user>fakeFirst</community-or-user><version>2c</version>"
        "</ip-community>\n"
        "        <ip-community-port><ip-address>192.0.2.42</ip-address>"
        "<community-or-user>fakeSecond</community-or-user><udp-port>162</udp-port>"
        "<version>2c</version></ip-community-port>\n"
        "      </host-config>\n"
        '      <host xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<ip-address>192.0.2.43</ip-address>"
        "<community-or-user>fakeTrapOnly</community-or-user></host>\n"
        "    </snmp-server>\n"
        "  </native>\n"
        "</data>\n"
    ), [("192.0.2.41", FIRST), ("192.0.2.42", SECOND), ("192.0.2.43", TRAP_ONLY)]),
    # OPNsense before 19.1 names no community for a trap host: it is
    # sent the one community there is.
    "OPNsense": ("opnsense", (
        '<?xml version="1.0"?>\n'
        "<opnsense>\n"
        "  <system><hostname>r1</hostname></system>\n"
        "  <snmpd>\n"
        "    <enable/>\n"
        "    <rocommunity>fakeFirst</rocommunity>\n"
        "    <traphost>192.0.2.41</traphost>\n"
        "  </snmpd>\n"
        "</opnsense>\n"
    ), [("192.0.2.41", FIRST)]),
}

#: Sources whose grammar cannot send a host a community of its own,
#: and why.
_NO_HOST_OF_ITS_OWN = {"OPNsense": "its snmpd holds one community"}


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_each_source_reads_each_hosts_community(source: str) -> None:
    codec, text, expected = SOURCES[source]
    snmp = get_codec(codec).parse(text).snmp
    assert snmp is not None
    assert [(h.address, snmp.community_of(h)) for h in snmp.trap_hosts] == expected


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_host_sent_the_first_community_names_none_of_its_own(source: str) -> None:
    """One statement, one value: a host line that names the first
    community says what a line that names none says, and the tree holds
    it the one way, whichever the source wrote."""
    codec, text, _ = SOURCES[source]
    snmp = get_codec(codec).parse(text).snmp
    assert snmp is not None
    assert all(h.community != snmp.trap_community for h in snmp.trap_hosts)


def test_each_source_has_a_host_of_its_own() -> None:
    """A source whose hosts are all sent the first community passes the
    reading above on the tree as it was: each is handed a host that is
    not, unless its grammar cannot say so."""
    plain = {
        name for name, (_, _, expected) in SOURCES.items()
        if all(community == FIRST for _, community in expected)
    }
    assert plain == set(_NO_HOST_OF_ITS_OWN)


def _expected(target: str, first_host_sent: str, community: str) -> str:
    """How *target* writes a host sent *community*, where the first host
    is sent *first_host_sent*: the table's cell, except that RouterOS's
    one community is the first host's where that is the device's own."""
    if (
        target == "mikrotik_routeros"
        and community == first_host_sent
        and community != TRAP_ONLY
    ):
        return community
    return WRITTEN[target][_COLUMN[community]]


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_from_each_source_onto_each_target(source: str, target: str) -> None:
    codec, text, expected = SOURCES[source]
    job = run_plan(get_codec(codec), get_codec(target), text)
    assert job.rendered is not None, job.error
    first_host_sent = expected[0][1]
    got = [(host, _how(target, job.rendered, host)) for host, _ in expected]
    want = [(host, _expected(target, first_host_sent, c)) for host, c in expected]
    assert got == want
