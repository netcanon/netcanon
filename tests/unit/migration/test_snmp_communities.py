"""A device's SNMP communities reach the output, each with its access.

Up to 0.8.2 the canonical tree held ONE community string.  Every parser
kept one (the last a line set, or the first), so a device with a
read-only and a read-write community came out with one of them, and the
read-write one came out read-only; a community restricted to an ACL or
a MIB view came out open to every host.  The tree now holds a list of
records (:class:`CanonicalSNMPCommunity`), each a string and whether it
may write, and a community whose source restricts it (an ACL, a view, a
list of clients, a custom group) is left out with a row saying so, as
is one the source holds disabled.  FortiOS is the exception, and so is
RouterOS where its list is one network: a community there answers only
the hosts it lists, and that list is in the tree (``clients``), so such
a community is read, and left out by a target with no form for the list
(``test_a_community_only_its_hosts_query.py``).

What each source means is written out by hand here, from the vendors'
own grammar, and each output is read back with the target's parser and
searched as text:

* each source of several communities parses to the records written
  beside it, and a restricted community to no record and a row;
* every public codec, as a target, carries what ``CARRIES`` says it
  carries — compared for equality over the public codecs, so a new
  codec fails until it is listed;
* no output, onto any target, holds the string of a community the
  source restricted;
* the walk names the two facts a target may not carry
  (``/snmp/community/read-write``, ``/snmp/community/more-than-one``),
  and each target's matrix classifies them as what it carries.
"""
from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
)
from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs.registry import get_codec, list_public_codecs

pytestmark = pytest.mark.unit

#: Source -> (text, the records it states, a word of each row expected).
#: The ``fakeX`` strings are restricted or not in force, and must not
#: reach a record or an output.
SOURCES: dict[str, tuple[str, list[tuple[str, bool]], list[str]]] = {
    # IOS-XE: an access word; none is RO; a number after it is an ACL.
    "cisco_iosxe_cli": (
        "hostname r1\n"
        "snmp-server community fakeRO RO\n"
        "snmp-server community fakeRW RW\n"
        "snmp-server community fakeACL RO 10\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # IOS-XE NETCONF, Cisco-IOS-XE-snmp: a ``community-config`` entry
    # with ``permission`` ro / rw (none is ro), the deprecated
    # ``community`` list with an ``RW`` leaf; a view or an access list
    # restricts, and an ``encryption`` other than 0 is the device's
    # encryption of the string.
    "cisco_iosxe": (
        '<data xmlns="urn:ietf:params:xml:ns:netconf:base:1.0">\n'
        '<interfaces xmlns="http://openconfig.net/yang/interfaces">'
        "<interface><name>GigabitEthernet1</name>"
        "<config><name>GigabitEthernet1</name></config></interface></interfaces>\n"
        '<native xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-native"><snmp-server>\n'
        '<community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeRO</name></community-config>\n"
        '<community xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeRW</name><RW/></community>\n"
        '<community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeView</name><permission>ro</permission><view>v1</view></community-config>\n"
        '<community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeACL</name><access-list-name>fakeAclName</access-list-name>"
        "</community-config>\n"
        '<community-config xmlns="http://cisco.com/ns/yang/Cisco-IOS-XE-snmp">'
        "<name>fakeBare</name><encryption>7</encryption></community-config>\n"
        "</snmp-server></native>\n"
        "</data>\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted", "encrypted"],
    ),
    # IOS XR: RO / RW, none is RO, an owner is no restriction; a view
    # or an access list restricts, and a community printed
    # ``encrypted`` is the router's encryption of it.
    "cisco_iosxr": (
        "hostname r1\n"
        "snmp-server community fakeRO\n"
        "snmp-server community fakeRW RW SystemOwner\n"
        "snmp-server community fakeView view v1 RO\n"
        "snmp-server community fakeACL RO fakeAclName\n"
        "snmp-server community encrypted fakeBare RO\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted", "encrypted"],
    ),
    # EOS: ro / rw; a view restricts.
    "arista_eos": (
        "hostname r1\n"
        "snmp-server community fakeRO ro\n"
        "snmp-server community fakeRW rw\n"
        "snmp-server community fakeView view v1 ro\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # NX-OS: the group decides; network-admin writes, network-operator
    # reads; an ACL restricts.
    "cisco_nxos": (
        "hostname r1\n"
        "snmp-server community fakeRO group network-operator\n"
        "snmp-server community fakeRW group network-admin\n"
        "snmp-server community fakeACL use-ipv4acl X\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # OS10: the access word is required; a bare line is not read.
    "dell_os10": (
        "hostname r1\n"
        "snmp-server community fakeRO ro\n"
        "snmp-server community fakeRW rw\n"
        "snmp-server community fakeBare\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["no access stated"],
    ),
    # AOS-CX: read-only unless the block says access-level rw; a view
    # restricts.
    "aruba_aoscx": (
        "hostname r1\n"
        "snmp-server vrf default\n"
        "snmp-server community fakeRO\n"
        "snmp-server community fakeRW\n"
        "    access-level rw\n"
        "snmp-server community fakeView\n"
        "    view v1\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # AOS-S: restricted (the default) reads, unrestricted writes;
    # operator and manager name a MIB view, which is not carried.
    "aruba_aoss": (
        'hostname "r1"\n'
        'snmp-server community "fakeRO" operator\n'
        'snmp-server community "fakeRW" manager unrestricted\n',
        [("fakeRO", False), ("fakeRW", True)],
        [],
    ),
    # Junos: authorization read-only / read-write; a list of clients is
    # read where an entry restricts every other host
    # (`test_a_community_only_its_hosts_query.py`), and one with no such
    # entry is not.
    "juniper_junos": (
        "set system host-name r1\n"
        "set snmp community fakeRO authorization read-only\n"
        "set snmp community fakeRW authorization read-write\n"
        "set snmp community fakeCl clients 10.0.0.0/8\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # VyOS: authorization ro / rw; a community's networks are read
    # (`test_a_community_only_its_hosts_query.py`), and a client with no
    # network, which answers every host from VyOS 1.4, is not.
    "vyos": (
        "set system host-name r1\n"
        "set service snmp community fakeRO authorization ro\n"
        "set service snmp community fakeRW authorization rw\n"
        "set service snmp community fakeNet client 10.0.0.9\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted"],
    ),
    # RouterOS: write-access=yes writes; addresses restrict, and one
    # network there is read (`test_a_community_only_its_hosts_query.py`),
    # two are not; a disabled community is not in force.
    "mikrotik_routeros": (
        "/system identity\nset name=r1\n"
        "/snmp\nset enabled=yes\n"
        "/snmp community\n"
        "set [ find default=yes ] name=fakeRO\n"
        "add name=fakeRW write-access=yes\n"
        "add name=fakeAddr addresses=10.0.0.0/8,192.168.0.0/16\n"
        "add name=fakeOff disabled=yes\n",
        [("fakeRO", False), ("fakeRW", True)],
        ["restricted", "disabled"],
    ),
    # FortiOS: no write access at all; a community with status disable
    # is not in force.  A community answers only the hosts it lists, so
    # each lists the whole address space here, which any manager is
    # within; one that lists less is carried with its list
    # (``test_a_community_only_its_hosts_query.py``).
    "fortigate_cli": (
        "config system global\n"
        '    set hostname "r1"\n'
        "end\n"
        "config system snmp sysinfo\n    set status enable\nend\n"
        "config system snmp community\n"
        "    edit 1\n"
        '        set name "fakeRO"\n'
        "        config hosts\n"
        "            edit 1\n"
        '                set ip "0.0.0.0 0.0.0.0"\n'
        "            next\n"
        "        end\n"
        "    next\n"
        "    edit 2\n"
        '        set name "fakeTwo"\n'
        "        config hosts\n"
        "            edit 1\n"
        '                set ip "0.0.0.0 0.0.0.0"\n'
        "            next\n"
        "        end\n"
        "    next\n"
        "    edit 3\n"
        '        set name "fakeOff"\n'
        "        set status disable\n"
        "    next\n"
        "end\n",
        [("fakeRO", False), ("fakeTwo", False)],
        ["disabled"],
    ),
}

#: Not to be in any record or output.
_LEFT_OUT = ("fakeACL", "fakeView", "fakeBare", "fakeCl", "fakeNet", "fakeAddr", "fakeOff")

#: Target -> what it carries of a read-only and a read-write community:
#: "both" (each with its access), "read-only" (both, neither writing),
#: "first" (the first only), "none".
CARRIES = {
    "arista_eos": "both",
    "aruba_aoscx": "both",
    "aruba_aoss": "both",
    "cisco_iosxe": "both",
    "cisco_iosxe_cli": "both",
    "cisco_iosxr": "both",
    "cisco_nxos": "both",
    "dell_os10": "both",
    "fortigate_cli": "read-only",
    "juniper_junos": "both",
    "mikrotik_routeros": "both",
    "opnsense": "first",
    "vyos": "both",
}

#: What each carry means for the two paths, as the matrix should say.
_CLASSES = {
    "both": ("supported", "supported"),
    "read-only": ("lossy", "supported"),
    "first": ("lossy", "unsupported"),
    "none": ("unsupported", "unsupported"),
}


def _records(tree: CanonicalIntent) -> list[tuple[str, bool]]:
    if tree.snmp is None:
        return []
    return [(c.community, c.read_write) for c in tree.snmp.communities]


def _expected(target: str, records: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    carry = CARRIES[target]
    if carry == "both":
        return records
    if carry == "read-only":
        return [(name, False) for name, _ in records]
    if carry == "first":
        return [(records[0][0], False)] if records else []
    return []


def test_every_public_codec_says_what_it_carries() -> None:
    assert sorted(CARRIES) == sorted(list_public_codecs())


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_each_source_reads_its_communities(source: str) -> None:
    text, records, rows = SOURCES[source]
    tree = get_codec(source).parse(text)
    assert _records(tree) == records
    said = [r for r in tree.dropped_tier3_sections if "communit" in r]
    for word in rows:
        assert any(word in r for r in said), (word, said)
    # A row counts what it left out; it never quotes a community.
    for row in said:
        assert not any(name in row for name in _LEFT_OUT), row
        assert not any(name in row for name, _ in records), row


@pytest.mark.parametrize("target", sorted(CARRIES))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_each_target_carries_what_it_says(source: str, target: str) -> None:
    tree = get_codec(source).parse(SOURCES[source][0])
    codec = get_codec(target)
    out = codec.render(tree)
    text = out if isinstance(out, str) else str(out)
    for name in _LEFT_OUT:
        assert name not in text, (name, target)
    assert _records(codec.parse(text)) == _expected(target, _records(tree))


def test_the_walk_names_what_a_target_may_not_carry() -> None:
    one = CanonicalIntent(snmp=CanonicalSNMP(communities=[CanonicalSNMPCommunity(community="a")]))
    two = CanonicalIntent(snmp=CanonicalSNMP(communities=[
        CanonicalSNMPCommunity(community="a"),
        CanonicalSNMPCommunity(community="b", read_write=True),
    ]))
    assert [p for p in _walk_canonical(one) if p.startswith("/snmp/community")] == [
        "/snmp/community",
    ]
    assert sorted(p for p in _walk_canonical(two) if p.startswith("/snmp/community")) == [
        "/snmp/community",
        "/snmp/community",
        "/snmp/community/more-than-one",
        "/snmp/community/read-write",
    ]


@pytest.mark.parametrize("target", sorted(CARRIES))
def test_each_matrix_says_what_its_target_carries(target: str) -> None:
    caps = get_codec(target).capabilities
    read_write, more = _CLASSES[CARRIES[target]]
    assert caps.classify("/snmp/community/read-write") == read_write
    assert caps.classify("/snmp/community/more-than-one") == more


def test_the_refusal_of_the_old_shape_quotes_no_value() -> None:
    """A caller that still passes one string hears it, and the message
    holds no community."""
    with pytest.raises(TypeError) as caught:
        CanonicalSNMP(community="zzSECRETzz")  # type: ignore[call-arg]
    assert "zzSECRETzz" not in str(caught.value)
