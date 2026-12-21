"""An SNMP trap host is never given a community the source did not give it.

A host line names the community its traps are sent with -- a
"password-like community string" in Cisco's words -- and the tree sends
every host the source's first community.  Up to 0.7.7 a tree with trap hosts
and no community was written ``public`` onto EOS, IOS-XE CLI, NX-OS and
OS10 (under a review line) and onto AOS-S (with none), and onto FortiOS
as a ``public`` community record, which by default lets its hosts query
the device with it; and Junos put every host, community or none, in a
trap group called ``targets`` -- the name Junos sends as the community.
And the EOS, IOS-XE CLI, NX-OS and OS10 parsers read a host that sends
SNMPv3 notifications as a v1 / v2c one, so an OS10 ``traps version 3
priv <user>`` host came back from OS10 itself as ``traps version 2c
public``.  RouterOS's ``trap-target`` hosts under ``trap-version=3``,
sent their traps as the v3 user ``trap-community`` names, were read the
same way, and sent the tree's first community on every target; they are
read as sent SNMPv3 notifications as that user now
(``test_a_v3_trap_host_names_its_user.py``).

Every public codec is a target here, and its output is read as text, by
a reader typed below for each grammar: where each host is written (a line
in force, a review line, nowhere), compared for EQUALITY with a table
typed by hand, so that a target that changes its way fails until the
table is changed too; no word ``public`` and no trap group ``targets``;
with a community, every line in force that names a host sends it.  Each
reader is handed the defect it is for.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs

pytestmark = pytest.mark.unit

HOSTS = ("192.0.2.20", "192.0.2.21")

#: The comment marker of each target that writes a review line for a host.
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
    "vyos": "/*",
}

#: Every comment marker a target writes a line about a host behind:
#: RouterOS, whose host lines in force hold no community, and OPNsense,
#: which writes no host, too, so that :data:`COMMENT` leaves them out.
ANY_COMMENT = {**COMMENT, "mikrotik_routeros": "#", "opnsense": "<!--"}

#: What a review line says before its reason, in each target's comment:
#: an XML comment holds no ``--`` (XML 1.0), and the NETCONF output
#: writes it ``- -``.
_REVIEW = {"cisco_iosxe": " - - review: "}

#: Where each target writes a trap host when the tree holds no community,
#: typed by hand.  ``review``: a review line, nothing in force (the target's
#: host line takes a community).  ``bare``: a line in force with no
#: community -- the host is a trap target of its own, and the device's own
#: setting says what its traps are sent with (RouterOS ``trap-community``).
#: ``comment``: an XML comment, on a target that writes no trap host at
#: all (OPNsense).
WITH_NO_COMMUNITY = {
    "arista_eos": "review",
    "aruba_aoscx": "review",
    "aruba_aoss": "review",
    "cisco_iosxe": "review",
    "cisco_iosxe_cli": "review",
    "cisco_iosxr": "review",
    "cisco_nxos": "review",
    "dell_os10": "review",
    "fortigate_cli": "review",
    "juniper_junos": "review",
    "mikrotik_routeros": "bare",
    "opnsense": "comment",
    "vyos": "review",
}

#: Words a renderer would have had to make up: the community every
#: scanner tries first, and Junos's old trap group.
_INVENTED = re.compile(r"\bpublic\b|trap-group[ \t]+targets\b", re.IGNORECASE)


def _naming(out: str, host: str) -> list[str]:
    """The lines of *out* that name *host*, an address that is not part
    of a longer one."""
    pattern = re.compile(rf"(?<![\d.]){re.escape(host)}(?![\d.])")
    return [ln.strip() for ln in out.splitlines() if pattern.search(ln)]


def _how_written(codec: str, out: str, host: str) -> str:
    """``none``, ``bare``/``in force``, ``review`` or ``comment``: how
    *out* writes *host*, read from its text."""
    lines = _naming(out, host)
    if not lines:
        return "none"
    marker = ANY_COMMENT.get(codec)
    in_force = [ln for ln in lines if not (marker and ln.startswith(marker))]
    if in_force:
        return "bare" if codec not in COMMENT else "in force"
    if all(_REVIEW.get(codec, " -- review: ") in ln for ln in lines):
        return "review"
    return "comment"


def _vyos_block(out: str, host: str) -> list[str]:
    """The statements of the VyOS ``trap-target <host> { ... }`` block in
    *out*, read from its text: the lines up to the brace that closes it."""
    lines = [ln.strip() for ln in out.splitlines()]
    opens = [i for i, ln in enumerate(lines) if ln == f"trap-target {host} {{"]
    assert len(opens) == 1, (host, opens)
    body = []
    for line in lines[opens[0] + 1:]:
        if line == "}":
            return body
        body.append(line)
    raise AssertionError(f"trap-target {host}: no closing brace")


def _tree(community: str = "") -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="cisco_iosxe_cli",
        hostname="r1",
        snmp=CanonicalSNMP(
            communities=(
                [CanonicalSNMPCommunity(community=community)] if community else []
            ),
            location="lab",
            trap_hosts=list(HOSTS),
        ),
    )


def test_the_table_names_every_public_codec() -> None:
    assert set(WITH_NO_COMMUNITY) == set(list_public_codecs())


def test_with_no_community_each_host_is_written_as_the_table_says() -> None:
    measured = {}
    for name in list_public_codecs():
        out = get_codec(name).render(_tree())
        ways = {_how_written(name, out, host) for host in HOSTS}
        assert len(ways) == 1, (name, ways)
        measured[name] = ways.pop()
    assert measured == WITH_NO_COMMUNITY


@pytest.mark.parametrize("name", sorted(WITH_NO_COMMUNITY))
def test_no_community_is_made_up(name: str) -> None:
    out = get_codec(name).render(_tree())
    made_up = [ln.strip() for ln in out.splitlines() if _INVENTED.search(ln)]
    assert not made_up, (name, made_up)


@pytest.mark.parametrize("name", sorted(COMMENT))
def test_with_a_community_each_host_is_sent_it(name: str) -> None:
    """Every line in force that names a host holds the tree's community
    -- on FortiOS, the host is in the record that has its name; on VyOS,
    the host's block holds it on the line after the one that names it."""
    out = get_codec(name).render(_tree("fakeCommA"))
    assert not [ln for ln in out.splitlines() if _INVENTED.search(ln)], name
    for host in HOSTS:
        assert _how_written(name, out, host) == "in force", (name, host)
        if name == "fortigate_cli":
            assert 'set name "fakeCommA"' in out
            continue
        if name == "vyos":
            assert _vyos_block(out, host) == ["community fakeCommA"], (name, host)
            continue
        if name == "cisco_iosxe":
            # The host's ``ip-community`` entry, its keys on lines of
            # their own: read as one text.
            joined = "".join(ln.strip() for ln in out.splitlines())
            assert (
                f"<ip-community><ip-address>{host}</ip-address>"
                "<community-or-user>fakeCommA</community-or-user>"
            ) in joined, (name, host)
            continue
        for line in _naming(out, host):
            assert "fakeCommA" in line, (name, line)


#: An SNMPv3 notification host and a v2c one, in each grammar that has a
#: host line naming its version.
V3_HOST = {
    "arista_eos": (
        "snmp-server host 192.0.2.20 version 3 priv fakeUser\n"
        "snmp-server host 192.0.2.21 version 2c fakeCommB\n"
    ),
    "cisco_iosxe_cli": (
        "snmp-server host 192.0.2.20 version 3 priv fakeUser\n"
        "snmp-server host 192.0.2.21 version 2c fakeCommB\n"
    ),
    "cisco_nxos": (
        "snmp-server host 192.0.2.20 traps version 3 priv fakeUser\n"
        "snmp-server host 192.0.2.21 traps version 2c fakeCommB\n"
    ),
    "dell_os10": (
        "snmp-server host 192.0.2.20 traps version 3 priv fakeUser\n"
        "snmp-server host 192.0.2.21 traps version 2c fakeCommB\n"
    ),
}


def _in_force(codec: str, out: str, host: str) -> list[str]:
    """The lines of *out* that name *host* and are not comments."""
    marker = ANY_COMMENT.get(codec)
    return [
        ln for ln in _naming(out, host) if not (marker and ln.startswith(marker))
    ]


@pytest.mark.parametrize("source", sorted(V3_HOST))
def test_a_v3_host_is_no_v2c_host(source: str) -> None:
    """It names a user where the community goes: it is read as a host
    sent SNMPv3 notifications as that user, with no community, and is
    no row (up to 0.8.1 it was a row, and before that a v2c host)."""
    tree = get_codec(source).parse("hostname r1\n" + V3_HOST[source])
    assert tree.snmp is not None
    assert [
        (h.address, h.community, h.v3_user, h.security_level)
        for h in tree.snmp.trap_hosts
    ] == [
        ("192.0.2.20", "", "fakeUser", "priv"),
        ("192.0.2.21", "fakeCommB", "", ""),
    ]
    assert "snmp-server host" not in tree.dropped_tier3_sections


@pytest.mark.parametrize("source", sorted(V3_HOST))
def test_a_v3_host_whose_user_is_not_stated_is_in_force_on_no_target(
    source: str,
) -> None:
    """The source states no user ``fakeUser``: no target writes a host
    sent notifications as a user it does not write, nor sends the host
    a community."""
    tree = get_codec(source).parse("hostname r1\n" + V3_HOST[source])
    for name in list_public_codecs():
        out = get_codec(name).render(tree)
        assert not _in_force(name, out, "192.0.2.20"), (source, name)


def test_a_line_of_an_nxos_host_of_its_own_is_no_host() -> None:
    """NX-OS prints a host's VRF and source interface on lines of their
    own: no second host, and no first one for a v3 host.  (A host that a
    use-vrf line sends in another VRF is not read at all:
    test_a_trap_host_in_another_vrf.py.)"""
    nxos = get_codec("cisco_nxos")
    tree = nxos.parse(
        "hostname n1\n"
        "snmp-server host 192.0.2.20 traps version 2c fakeCommA\n"
        "snmp-server host 192.0.2.20 use-vrf default\n"
        "snmp-server host 192.0.2.20 source-interface mgmt0\n"
        "snmp-server host 192.0.2.21 traps version 3 priv fakeUser\n"
        "snmp-server host 192.0.2.21 use-vrf default\n"
    )
    assert tree.snmp is not None
    assert [(h.address, h.v3_user) for h in tree.snmp.trap_hosts] == [
        ("192.0.2.20", ""), ("192.0.2.21", "fakeUser"),
    ]
    assert "snmp-server host" in tree.dropped_tier3_sections


def _routeros_v3(version: str) -> str:
    """A RouterOS export with a v2c community, a v3 user, and two trap
    hosts sent their traps as the user under ``trap-version=<version>``
    (MikroTik, SNMP: under version 3 the record ``trap-community`` names
    is used for its security settings)."""
    return (
        "/snmp community\n"
        "set [ find default=yes ] name=fakeCommA\n"
        "add authentication-protocol=SHA1 name=fakeUser security=authorized\n"
        "/snmp\n"
        f"set enabled=yes trap-community=fakeUser trap-target={HOSTS[0]},{HOSTS[1]} "
        f"trap-version={version}\n"
        "/system identity\n"
        "set name=r1\n"
    )


def test_routeros_v3_trap_hosts_are_no_v2c_hosts() -> None:
    """Read as v2c hosts, they were sent ``fakeCommA``, which their
    receivers were never given: they are read as sent SNMPv3
    notifications as the user, sent no community, with no row."""
    tree = get_codec("mikrotik_routeros").parse(_routeros_v3("3"))
    assert tree.snmp is not None
    assert [
        (h.address, tree.snmp.community_of(h), h.v3_user, h.security_level)
        for h in tree.snmp.trap_hosts
    ] == [(HOSTS[0], "", "fakeUser", "auth"), (HOSTS[1], "", "fakeUser", "auth")]
    assert not [r for r in tree.dropped_tier3_sections if r.startswith("/snmp trap-version=3")]
    # The user itself is read as any v3 user is.
    assert [u.name for u in tree.snmp.v3_users] == ["fakeUser"]


def test_a_routeros_v3_trap_host_is_sent_the_community_on_no_target() -> None:
    """Wherever a target writes such a host in force, the line sends no
    community of the source: a v3 host's line names its user."""
    tree = get_codec("mikrotik_routeros").parse(_routeros_v3("3"))
    for name in list_public_codecs():
        out = get_codec(name).render(tree)
        marker = COMMENT.get(name)
        for host in HOSTS:
            in_force = [
                ln for ln in _naming(out, host)
                if not (marker and ln.startswith(marker))
            ]
            assert not [ln for ln in in_force if "fakeCommA" in ln], (name, host)


@pytest.mark.parametrize("version", ["2", "3"])
def test_routeros_trap_settings_are_the_routers_in_any_section(version: str) -> None:
    """The router has one ``trap-target``, ``trap-community`` and
    ``trap-version``, and a config may state each in a ``/snmp`` section
    of its own (this codec's renderer writes ``trap-community`` after
    the communities): each applies to the hosts of every section."""
    text = (
        "/snmp\n"
        f"set enabled=yes trap-target={HOSTS[0]},{HOSTS[1]}\n"
        "/snmp community\n"
        "set [ find default=yes ] name=fakeCommA\n"
        "add name=fakeCommB\n"
        "/snmp\n"
        f"set trap-community=fakeCommB trap-version={version}\n"
    )
    tree = get_codec("mikrotik_routeros").parse(text)
    assert tree.snmp is not None
    if version == "3":
        assert tree.snmp.trap_hosts == []
        assert [r for r in tree.dropped_tier3_sections if r.startswith("/snmp trap-version=3")]
    else:
        assert [(h.address, h.community) for h in tree.snmp.trap_hosts] == [
            (HOSTS[0], "fakeCommB"), (HOSTS[1], "fakeCommB"),
        ]


def test_routeros_v2c_trap_hosts_are_still_read() -> None:
    """The same export under ``trap-version=2`` reads both hosts, with
    no row: the test above is not passed by reading no hosts at all."""
    tree = get_codec("mikrotik_routeros").parse(_routeros_v3("2"))
    assert tree.snmp is not None
    assert [h.address for h in tree.snmp.trap_hosts] == list(HOSTS)
    assert not [r for r in tree.dropped_tier3_sections if r.startswith("/snmp trap")]


# --- each reader, handed the defect it is for ------------------------------


def test_the_readers_see_an_invented_community() -> None:
    old = (
        "snmp-server host 192.0.2.20 version 2c public\n"
        "! snmp-server host 192.0.2.20 -- review: the source carried no SNMP "
        "community, so `public` was synthesised\n"
    )
    assert _how_written("arista_eos", old, "192.0.2.20") == "in force"
    assert _INVENTED.search(old)
    assert _INVENTED.search("set snmp trap-group targets targets 192.0.2.20")
    assert _INVENTED.search('        set name "public"')


def test_the_readers_tell_the_ways_apart() -> None:
    said = "! snmp-server host 192.0.2.20 -- review: give it a community\n"
    assert _how_written("arista_eos", said, "192.0.2.20") == "review"
    assert _how_written("arista_eos", "! 192.0.2.20\n", "192.0.2.20") == "comment"
    assert _how_written("arista_eos", "hostname r1\n", "192.0.2.20") == "none"
    assert _how_written("opnsense", "<traphost>192.0.2.20</traphost>\n",
                        "192.0.2.20") == "bare"
    # An address is not found inside a longer one.
    assert _how_written("arista_eos", "ip route 192.0.2.200/32\n",
                        "192.0.2.20") == "none"


def test_the_vyos_readers_see_a_block_without_its_community() -> None:
    bare = (
        "service {\n    snmp {\n        trap-target 192.0.2.20 {\n"
        "            port 162\n        }\n    }\n}\n"
    )
    assert _how_written("vyos", bare, "192.0.2.20") == "in force"
    assert _vyos_block(bare, "192.0.2.20") == ["port 162"]
    said = "        /* service snmp trap-target 192.0.2.20 -- review: give it one */\n"
    assert _how_written("vyos", said, "192.0.2.20") == "review"
    with pytest.raises(AssertionError):
        _vyos_block(said, "192.0.2.20")
