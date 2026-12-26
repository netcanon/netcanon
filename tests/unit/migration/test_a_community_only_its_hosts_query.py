"""A FortiOS SNMP community answers only the hosts it lists, onto every target.

A FortiOS community record's ``config hosts`` table is two lists in one,
by each entry's ``host-type`` (Fortinet, ``config system snmp
community``; ``any`` where none is set): the managers that may query
the community -- one has to be within an entry's address or range
(Fortinet, "SNMP access to FortiGate"), and an entry of ``trap`` is not
answered -- and the hosts its traps go to ("No traps will be sent when
IP type is subnet").  Up to this module the parser read every entry as
a trap host and nothing else, and every target wrote the community with
no list: open to every host, in a job that said ``completed``.

The parser now reads who may query into
``CanonicalSNMPCommunity.clients`` (``None`` where an entry is the whole
address space), the FortiOS renderer writes the table back, RouterOS
writes a list of ONE IPv4 network as the community's ``addresses`` and
reads it back, VyOS writes any list that is not empty as the
community's ``network`` entries and reads them back, and every other
target, and RouterOS or VyOS for any other list, is handed the tree
without such a community, at the boundary every ``render`` crosses, and
the job says each one it left out.

What each piece of text means is written out here by hand:

* the FortiOS parser, over each shape of host entry, the RouterOS
  parser over each shape of ``addresses``, and the VyOS parser over
  each shape of ``network`` and ``client``, in both of its forms;
* a FortiOS source of a community open to every host, one that lists
  its hosts, one that lists none and one that lists one network, onto
  every public codec: the communities each output STATES, read as text
  by a reader of this module for each grammar and with the target's own
  parser, compared for equality with a table typed by hand; the FortiOS
  output's host entries, the RouterOS output's ``addresses`` and the
  VyOS output's ``network`` and ``client`` entries, read as text; the
  lists the target's parser reads back; the job's warnings and status;
* a RouterOS source of a community restricted to one network, and VyOS
  sources of a list of several networks and of an IPv6 one, onto every
  public codec;
* which lists each codec says it writes, against its matrix;
* each check, handed the defect it is for, and the gate taken out.
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._snmp_clients import IPV6, PATH, SEVERAL, restricted_communities_said
from netcanon.migration._snmp_clients import NONE as PATH_NONE
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
)
from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs import base as codec_base
from netcanon.migration.codecs._helpers import Communities
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

OPEN, LISTED, NONE, ONE = "fakeOpen", "fakeListed", "fakeNone", "fakeOne"

#: The networks LISTED may be queried from, in address order.
LISTED_CLIENTS = ["192.0.2.20/32", "192.0.2.30/32", "198.51.100.0/24"]

#: The one network ONE may be queried from.
ONE_CLIENTS = ["192.0.2.40/32"]

#: Each community's list, as the source states it.
CLIENTS: dict[str, list[str] | None] = {
    OPEN: None, LISTED: LISTED_CLIENTS, NONE: [], ONE: ONE_CLIENTS,
}

SOURCE = (
    "config system global\n"
    '    set hostname "r1"\n'
    "end\n"
    "config system snmp sysinfo\n    set status enable\nend\n"
    "config system snmp community\n"
    "    edit 1\n"
    f'        set name "{OPEN}"\n'
    "        config hosts\n"
    "            edit 1\n"
    '                set ip "0.0.0.0 0.0.0.0"\n'
    "                set host-type query\n"
    "            next\n"
    "            edit 2\n"
    '                set ip "192.0.2.10 255.255.255.255"\n'
    "                set host-type trap\n"
    "            next\n"
    "        end\n"
    "    next\n"
    "    edit 2\n"
    f'        set name "{LISTED}"\n'
    "        config hosts\n"
    "            edit 1\n"
    '                set ip "198.51.100.0 255.255.255.0"\n'
    "            next\n"
    "            edit 2\n"
    '                set ip "192.0.2.20 255.255.255.255"\n'
    "            next\n"
    "            edit 3\n"
    '                set ip "192.0.2.30 255.255.255.255"\n'
    "                set host-type query\n"
    "            next\n"
    "        end\n"
    "    next\n"
    "    edit 3\n"
    f'        set name "{NONE}"\n'
    "    next\n"
    "    edit 4\n"
    f'        set name "{ONE}"\n'
    "        config hosts\n"
    "            edit 1\n"
    '                set ip "192.0.2.40 255.255.255.255"\n'
    "                set host-type query\n"
    "            next\n"
    "        end\n"
    "    next\n"
    "end\n"
)

#: The communities each public codec's output states, typed by hand: a
#: target with no form for the list states the open community alone;
#: RouterOS states the one whose list is one network as well, VyOS every
#: one whose list is not empty, and Junos every one.
STATES: dict[str, list[str]] = {
    "arista_eos": [OPEN],
    "aruba_aoscx": [OPEN],
    "aruba_aoss": [OPEN],
    "cisco_iosxe": [OPEN],
    "cisco_iosxe_cli": [OPEN],
    "cisco_iosxr": [OPEN],
    "cisco_nxos": [OPEN],
    "dell_os10": [OPEN],
    "fortigate_cli": [OPEN, LISTED, NONE, ONE],
    "juniper_junos": [OPEN, LISTED, NONE, ONE],
    "mikrotik_routeros": [OPEN, ONE],
    "opnsense": [OPEN],
    "vyos": [OPEN, LISTED, ONE],
}

#: The communities each job says it left out, by number, typed by hand.
LEFT_OUT: dict[str, list[int]] = {
    **{target: [2, 3, 4] for target in STATES},
    "fortigate_cli": [],
    "juniper_junos": [],
    "mikrotik_routeros": [2, 3],
    "vyos": [3],
}

#: The FortiOS output's host entries: (record, address, mask,
#: host-type), typed by hand.  The open community is answered from the
#: whole address space, and its trap host may query as anyone may.
FORTIOS_ENTRIES = [
    (OPEN, "192.0.2.10", "255.255.255.255", "any"),
    (OPEN, "0.0.0.0", "0.0.0.0", "query"),
    (LISTED, "192.0.2.20", "255.255.255.255", "any"),
    (LISTED, "192.0.2.30", "255.255.255.255", "query"),
    (LISTED, "198.51.100.0", "255.255.255.0", "query"),
    (ONE, "192.0.2.40", "255.255.255.255", "query"),
]

#: Each community the RouterOS output states, in order, with its
#: ``addresses``, typed by hand (``None``: none written, which is every
#: address).
ROUTEROS_ADDRESSES: list[tuple[str, str | None]] = [(OPEN, None), (ONE, "192.0.2.40/32")]

#: Each community block the VyOS output states, in order, with its
#: ``network`` and ``client`` lines as (word, value), typed by hand.  A
#: host is a ``network`` too: from VyOS 1.4 a community with a ``client``
#: and no ``network`` answers every host.
VYOS_ENTRIES: list[tuple[str, list[tuple[str, str]]]] = [
    (OPEN, []),
    (LISTED, [
        ("network", "192.0.2.20/32"),
        ("network", "192.0.2.30/32"),
        ("network", "198.51.100.0/24"),
    ]),
    (ONE, [("network", "192.0.2.40/32")]),
]

#: Each community the Junos output states, in order, with its
#: ``clients`` entries as (address, ``"restrict"`` or ``""``), typed by
#: hand.  A list is closed by ``default restrict``, which refuses every
#: client not granted, IPv6 managers among them; the IPv4 space alone
#: (``0.0.0.0/0 restrict``) would not say so.
JUNOS_CLIENTS: list[tuple[str, list[tuple[str, str]]]] = [
    (OPEN, []),
    (LISTED, [
        ("192.0.2.20/32", ""),
        ("192.0.2.30/32", ""),
        ("198.51.100.0/24", ""),
        ("default", "restrict"),
    ]),
    (NONE, [("default", "restrict")]),
    (ONE, [("192.0.2.40/32", ""), ("default", "restrict")]),
]

_COMMENT = ("!", "#", "//", "<!--", "/*")
_CISCO_STYLE = {
    "arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos", "dell_os10",
}


def _lines(text: str) -> list[str]:
    return [
        line.strip() for line in text.splitlines()
        if line.strip() and not line.strip().startswith(_COMMENT)
    ]


def _stated(target: str, text: str) -> list[str]:
    """The communities *text* states, in order, read by this module in
    each target's grammar and not by the codec."""
    lines = _lines(text)
    found: list[str] = []
    if target in _CISCO_STYLE:
        found = [m.group(1) for ln in lines if (m := re.match(r"snmp-server community (\S+)", ln))]
    elif target == "aruba_aoss":
        found = [m.group(1) for ln in lines if (m := re.match(r'snmp-server community "([^"]*)"', ln))]
    elif target == "juniper_junos":
        found = [
            m.group(1) for ln in lines
            if (m := re.fullmatch(r"set snmp community (\S+) authorization \S+", ln))
        ]
    elif target == "vyos":
        found = [name for name, _ in _vyos_entries(text)]
    elif target == "opnsense":
        found = [m.group(1) for ln in lines if (m := re.fullmatch(r"<community>([^<]*)</community>", ln))]
    elif target == "cisco_iosxe":
        # An XML output, read as one text: each ``community-config``
        # entry of the native ``snmp-server``, by its ``name`` key.
        found = re.findall(
            r"<community-config(?: [^>]*)?><name>([^<]*)</name>", "".join(lines),
        )
    elif target == "mikrotik_routeros":
        found = [name for name, _ in _routeros_addresses(text)]
    elif target == "fortigate_cli":
        found = [record for record, *_ in _fortios_records(text)]
    return found


def _routeros_addresses(text: str) -> list[tuple[str, str | None]]:
    """Each community a RouterOS *text* states, in order, with its
    ``addresses`` (``None`` where the line has none); a community stated
    twice is listed twice."""
    out: list[tuple[str, str | None]] = []
    section = ""
    for ln in _lines(text):
        if ln.startswith("/"):
            section = ln
        elif section == "/snmp community" and (
            m := re.match(r"(?:set \[ find default=yes \]|add)\s.*?(?<!\S)name=(\S+)", ln)
        ):
            addresses = re.search(r"(?<!\S)addresses=(\S+)", ln)
            out.append((m.group(1), addresses.group(1) if addresses else None))
    return out


def _vyos_entries(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Each community block of a VyOS *text*, in order, with its
    ``network`` and ``client`` lines as (word, value).  A community is
    a block; a trap target's ``community`` is a line, and is not one."""
    out: list[tuple[str, list[tuple[str, str]]]] = []
    inside = False
    for ln in _lines(text):
        if m := re.fullmatch(r"community (\S+) \{", ln):
            out.append((m.group(1), []))
            inside = True
        elif inside and ln == "}":
            inside = False
        elif inside and (m := re.fullmatch(r"(network|client) (\S+)", ln)):
            out[-1][1].append((m.group(1), m.group(2)))
    return out


def _junos_clients(text: str) -> list[tuple[str, list[tuple[str, str]]]]:
    """Each community a Junos *text* states, in the order first stated,
    with its ``clients`` entries as (address, ``"restrict"`` or ``""``)."""
    out: dict[str, list[tuple[str, str]]] = {}
    for ln in _lines(text):
        if m := re.fullmatch(r"set snmp community (\S+) authorization \S+", ln):
            out.setdefault(m.group(1), [])
        elif m := re.fullmatch(r"set snmp community (\S+) clients (\S+)(?: (restrict))?", ln):
            out.setdefault(m.group(1), []).append((m.group(2), m.group(3) or ""))
    return list(out.items())


def _fortios_records(text: str) -> list[tuple[str, list[tuple[str, str, str]]]]:
    """Each community record of a FortiOS *text*: its name and its
    ``config hosts`` entries, (address, mask, host-type)."""
    records: list[tuple[str, list[tuple[str, str, str]]]] = []
    inside = in_hosts = False
    entry: dict[str, str] = {}
    for ln in _lines(text):
        if ln == "config system snmp community":
            inside = True
        elif not inside:
            continue
        elif ln == "config hosts":
            in_hosts = True
        elif in_hosts and ln == "end":
            in_hosts = False
        elif in_hosts and ln.startswith("edit "):
            entry = {}
        elif in_hosts and (m := re.fullmatch(r'set ip "?(\S+) (\S+?)"?', ln)):
            entry["ip"], entry["mask"] = m.group(1), m.group(2)
        elif in_hosts and (m := re.fullmatch(r"set host-type (\S+)", ln)):
            entry["type"] = m.group(1)
        elif in_hosts and ln == "next":
            records[-1][1].append((entry["ip"], entry["mask"], entry.get("type", "any")))
        elif (m := re.fullmatch(r'set name "([^"]*)"', ln)):
            records.append((m.group(1), []))
        elif ln == "end" and not in_hosts:
            inside = False
    return records


def _problems(target: str, job: Any) -> list[str]:
    """What is wrong with *job* against the tables above, a sentence each."""
    text = job.rendered or ""
    want = STATES[target]
    problems: list[str] = []
    if _stated(target, text) != want:
        problems.append(f"the text states {_stated(target, text)}, not {want}")
    back = get_codec(target).parse(text).snmp
    read = [c.community for c in back.communities] if back else []
    if read != want:
        problems.append(f"the parser reads back {read}")
    clients = [c.clients for c in back.communities] if back else []
    if clients != [CLIENTS[name] for name in want]:
        problems.append(f"the lists read back are {clients}")
    said = [w for w in job.warnings if w.startswith("SNMP community ")]
    if any(name in w for w in job.warnings for name in CLIENTS):
        problems.append("a warning quotes a community")
    if target == "fortigate_cli":
        entries = [
            (record, *entry) for record, hosts in _fortios_records(text) for entry in hosts
        ]
        if entries != FORTIOS_ENTRIES:
            problems.append(f"the host entries are {entries}")
    if target == "mikrotik_routeros" and _routeros_addresses(text) != ROUTEROS_ADDRESSES:
        problems.append(f"the addresses written are {_routeros_addresses(text)}")
    if target == "vyos" and _vyos_entries(text) != VYOS_ENTRIES:
        problems.append(f"the entries written are {_vyos_entries(text)}")
    if target == "juniper_junos" and _junos_clients(text) != JUNOS_CLIENTS:
        problems.append(f"the clients written are {_junos_clients(text)}")
    heads = [w.split(":", 1)[0] for w in said]
    if heads != [f"SNMP community {n}" for n in LEFT_OUT[target]]:
        problems.append(f"the job says {heads}")
    status = MigrationJobStatus.partial if LEFT_OUT[target] else MigrationJobStatus.completed
    if job.status is not status:
        problems.append(f"{len(LEFT_OUT[target])} communities left out, in a job {job.status.value}")
    return problems


def _job(target: str, source: str = SOURCE) -> Any:
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), source, port_rename_map={},
    )


def test_every_public_codec_is_in_the_table() -> None:
    assert set(STATES) == set(list_public_codecs())


def test_the_source_holds_what_is_typed() -> None:
    snmp = get_codec("fortigate_cli").parse(SOURCE).snmp
    assert [(c.community, c.clients) for c in snmp.communities] == list(CLIENTS.items())
    assert [(h.address, snmp.community_of(h)) for h in snmp.trap_hosts] == [
        ("192.0.2.10", OPEN), ("192.0.2.20", LISTED),
    ]


@pytest.mark.parametrize("target", sorted(STATES))
def test_onto_each_target(target: str) -> None:
    assert _problems(target, _job(target)) == []


#: The lists each codec writes, by shape, typed by hand: a list of one
#: IPv4 network, of several, an empty one (no host may query) and one of
#: an IPv6 network.
WRITES: dict[str, set[str]] = {
    **{target: set() for target in STATES},
    "fortigate_cli": {"one", "several", "none"},
    "juniper_junos": {"one", "several", "none", "ipv6"},
    "mikrotik_routeros": {"one"},
    "vyos": {"one", "several", "ipv6"},
}

_SHAPES = {
    "one": (["192.0.2.0/24"], PATH),
    "several": (["192.0.2.0/24", "198.51.100.0/24"], SEVERAL),
    "none": ([], PATH_NONE),
    "ipv6": (["2001:db8::/32"], IPV6),
}


@pytest.mark.parametrize("target", sorted(STATES))
def test_each_codec_says_which_lists_it_writes(target: str) -> None:
    """The codec's answer and its matrix's, for each shape of list: the
    walk names :data:`PATH` for every list, and a path of its own for
    a list of several, for an empty one and for one that holds an IPv6
    network."""
    codec = get_codec(target)
    for shape, (clients, path) in _SHAPES.items():
        writes = shape in WRITES[target]
        assert codec.writes_snmp_clients_of(list(clients)) is writes, shape
        assert codec.capabilities.classify(path) == ("supported" if writes else "unsupported"), shape


def test_the_walk_names_each_shape_of_list() -> None:
    def walked(clients: list[str] | None) -> list[str]:
        tree = CanonicalIntent(snmp=CanonicalSNMP(communities=[
            CanonicalSNMPCommunity(community="fakeC", clients=clients),
        ]))
        return sorted(p for p in _walk_canonical(tree) if p.startswith(PATH))

    assert walked(None) == []
    assert walked(_SHAPES["one"][0]) == [PATH]
    assert walked(_SHAPES["several"][0]) == [PATH, SEVERAL]
    assert walked([]) == [PATH, PATH_NONE]
    assert walked(_SHAPES["ipv6"][0]) == [PATH, IPV6]
    assert walked(["192.0.2.0/24", "2001:db8::/32"]) == [PATH, IPV6, SEVERAL]


def test_fortios_leaves_out_a_list_it_cannot_write() -> None:
    """FortiOS writes IPv4 entries only: a list that holds an IPv6
    network is left out, and said, rather than written as a record no
    host may query."""
    codec = get_codec("fortigate_cli")
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(communities=[
        CanonicalSNMPCommunity(community="fakeSix", clients=["2001:db8::/32"]),
    ]))
    assert codec.writes_snmp_clients_of(["2001:db8::/32"]) is False
    assert "fakeSix" not in codec.render(tree)
    said = restricted_communities_said(tree, codec.writes_snmp_clients_of)
    assert [w.split(":", 1)[0] for w in said] == ["SNMP community 1"]


def _fortios(entries: list[tuple[str, str | None]] | None, v6: int = 0) -> str:
    """A FortiOS community ``fakeC`` with *entries* (``set ip`` value,
    ``host-type`` or ``None``) and *v6* IPv6 hosts."""
    lines = [
        "config system global", '    set hostname "r1"', "end",
        "config system snmp sysinfo", "    set status enable", "end",
        "config system snmp community", "    edit 1", '        set name "fakeC"',
    ]
    if entries is not None:
        lines.append("        config hosts")
        for number, (ip, kind) in enumerate(entries, start=1):
            lines += [f"            edit {number}", f"                set ip {ip}"]
            if kind:
                lines.append(f"                set host-type {kind}")
            lines.append("            next")
        lines.append("        end")
    if v6:
        lines.append("        config hosts6")
        for number in range(1, v6 + 1):
            lines += [
                f"            edit {number}",
                f"                set ipv6 2001:db8::{number}/128",
                "            next",
            ]
        lines.append("        end")
    lines += ["    next", "end"]
    return "\n".join(lines) + "\n"


_HOST = '"192.0.2.1 255.255.255.255"'
_NET = '"198.51.100.0 255.255.255.0"'
_EVERY = '"0.0.0.0 0.0.0.0"'

#: id -> (entries, IPv6 hosts, the community's list or ``"left out"``,
#: its trap hosts, a word of the row expected or ``None``).
PARSES: dict[str, tuple[Any, int, Any, list[str], str | None]] = {
    "no table": (None, 0, [], [], None),
    "any": ([(_HOST, None)], 0, ["192.0.2.1/32"], ["192.0.2.1"], None),
    "any, written": ([(_HOST, "any")], 0, ["192.0.2.1/32"], ["192.0.2.1"], None),
    "query": ([(_HOST, "query")], 0, ["192.0.2.1/32"], [], None),
    "trap": ([(_HOST, "trap")], 0, [], ["192.0.2.1"], None),
    "unquoted": ([("192.0.2.1 255.255.255.255", None)], 0, ["192.0.2.1/32"], ["192.0.2.1"], None),
    "a subnet": ([(_NET, None)], 0, ["198.51.100.0/24"], [], None),
    "a subnet with host bits": (
        [('"198.51.100.7 255.255.255.0"', "query")], 0, ["198.51.100.0/24"], [], None,
    ),
    "a subnet for traps": ([(_NET, "trap")], 0, [], [], "subnet"),
    "every host": ([(_EVERY, "query")], 0, None, [], None),
    "every host and a trap host": (
        [(_EVERY, None), (_HOST, "trap")], 0, None, ["192.0.2.1"], None,
    ),
    "in address order, once each": (
        [('"192.0.2.9 255.255.255.255"', "query"), (_HOST, "query"),
         ('"192.0.2.9 255.255.255.255"', "query")],
        0, ["192.0.2.1/32", "192.0.2.9/32"], [], None,
    ),
    "not an address": ([('"nms 255.255.255.255"', "query")], 0, "left out", [], "host entry"),
    "three words": ([('"192.0.2.1 255.255.255.255 x"', None)], 0, "left out", [], "host entry"),
    "a host-type it does not know": ([(_HOST, "everyone")], 0, "left out", [], "host entry"),
    "IPv6 hosts": ([(_HOST, "query")], 2, ["192.0.2.1/32"], [], "IPv6"),
}


@pytest.mark.parametrize("case", sorted(PARSES))
def test_the_fortios_parser_reads_each_entry(case: str) -> None:
    entries, v6, clients, trap_hosts, row = PARSES[case]
    tree = get_codec("fortigate_cli").parse(_fortios(entries, v6))
    communities = tree.snmp.communities if tree.snmp else []
    if clients == "left out":
        assert communities == []
    else:
        assert [(c.community, c.clients) for c in communities] == [("fakeC", clients)]
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    assert [(h.address, tree.snmp.community_of(h)) for h in hosts] == [
        (address, "fakeC") for address in trap_hosts
    ]
    rows = [r for r in tree.dropped_tier3_sections if "snmp" in r]
    # The interfaces that answer SNMP have a row of their own, where a
    # community is read.
    answered_on = "config system interface / set allowaccess: "
    of_the_interfaces = [r for r in rows if r.startswith(answered_on)]
    assert len(of_the_interfaces) == bool(communities), rows
    rows = [r for r in rows if r not in of_the_interfaces]
    if row is None:
        assert rows == []
    else:
        assert len(rows) == 1 and row in rows[0], rows
        assert "fakeC" not in rows[0]


def test_a_disabled_community_is_still_not_read() -> None:
    text = _fortios([(_HOST, None)]).replace(
        '        set name "fakeC"\n', '        set name "fakeC"\n        set status disable\n',
    )
    tree = get_codec("fortigate_cli").parse(text)
    assert tree.snmp.communities == [] and tree.snmp.trap_hosts == []
    assert any("disabled" in r for r in tree.dropped_tier3_sections)


#: A RouterOS ``addresses`` value -> the community's list, or "left out"
#: (with a row that says it is restricted).  ``None`` is every host.
ROUTEROS_PARSES: dict[str, list[str] | str | None] = {
    "192.0.2.0/24": ["192.0.2.0/24"],
    "192.0.2.7/24": ["192.0.2.0/24"],
    "192.0.2.5": ["192.0.2.5/32"],
    "192.0.2.5/32": ["192.0.2.5/32"],
    '"192.0.2.0/24"': ["192.0.2.0/24"],
    "0.0.0.0/0": None,
    "::/0": None,
    "0.0.0.0/0,::/0": None,
    "192.0.2.0/24,198.51.100.0/24": "left out",
    "192.0.2.0/24,0.0.0.0/0": "left out",
    "2001:db8::/32": "left out",
    "nms": "left out",
}


def _routeros(addresses: str | None) -> str:
    where = f" addresses={addresses}" if addresses is not None else ""
    return (
        "/system identity\nset name=r1\n"
        "/snmp\nset enabled=yes\n"
        "/snmp community\n"
        "set [ find default=yes ] name=fakeRO\n"
        f"add name=fakeC{where}\n"
    )


@pytest.mark.parametrize("addresses", sorted(ROUTEROS_PARSES))
def test_the_routeros_parser_reads_each_addresses(addresses: str) -> None:
    want = ROUTEROS_PARSES[addresses]
    tree = get_codec("mikrotik_routeros").parse(_routeros(addresses))
    records = [(c.community, c.clients) for c in tree.snmp.communities]
    rows = [r for r in tree.dropped_tier3_sections if "communit" in r]
    if want == "left out":
        assert records == [("fakeRO", None)]
        assert len(rows) == 1 and "restricted" in rows[0], rows
        assert "fakeC" not in rows[0]
    else:
        assert records == [("fakeRO", None), ("fakeC", want)]
        assert rows == []


def test_a_routeros_community_with_no_addresses_is_open() -> None:
    tree = get_codec("mikrotik_routeros").parse(_routeros(None))
    assert [(c.community, c.clients) for c in tree.snmp.communities] == [
        ("fakeRO", None), ("fakeC", None),
    ]


@pytest.mark.parametrize("target", sorted(STATES))
def test_a_routeros_list_of_one_onto_each_target(target: str) -> None:
    """A RouterOS community restricted to one network reaches each
    target that writes such a list, with its list, and is left out and
    said on every other."""
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target),
        _routeros("192.0.2.0/24"), port_rename_map={},
    )
    writes = "one" in WRITES[target]
    want = (["fakeRO", "fakeC"] if writes else ["fakeRO"]) if STATES[target] else []
    text = job.rendered or ""
    assert _stated(target, text) == want
    back = get_codec(target).parse(text).snmp
    lists = [(c.community, c.clients) for c in back.communities] if back else []
    assert lists == [(name, ["192.0.2.0/24"] if name == "fakeC" else None) for name in want]
    said = [w.split(":", 1)[0] for w in job.warnings if w.startswith("SNMP community ")]
    assert said == ([] if writes else ["SNMP community 2"])
    assert job.status is (MigrationJobStatus.completed if writes else MigrationJobStatus.partial)
    assert not any("fakeC" in w for w in job.warnings)


#: A VyOS community's ``network`` and ``client`` lines (word, value) ->
#: its list, or "left out" (with a row that says it is restricted).
#: ``None`` is every host.  The community answers a manager in any
#: entry; a ``client`` with no ``network`` answers every host from VyOS
#: 1.4, and is not read.
VYOS_PARSES: dict[str, tuple[list[tuple[str, str]], list[str] | str | None]] = {
    "none": ([], None),
    "a network": ([("network", "192.0.2.0/24")], ["192.0.2.0/24"]),
    "host bits": ([("network", "192.0.2.7/24")], ["192.0.2.0/24"]),
    "a network and a client": (
        [("client", "192.0.2.9"), ("network", "198.51.100.0/24")],
        ["192.0.2.9/32", "198.51.100.0/24"],
    ),
    "IPv4 first, in address order, once each": (
        [("network", "2001:db8::/32"), ("network", "198.51.100.0/24"),
         ("client", "192.0.2.9"), ("network", "198.51.100.0/24")],
        ["192.0.2.9/32", "198.51.100.0/24", "2001:db8::/32"],
    ),
    "an IPv6 client": (
        [("client", "2001:db8::9"), ("network", "192.0.2.0/24")],
        ["192.0.2.0/24", "2001:db8::9/128"],
    ),
    "every host": ([("network", "0.0.0.0/0"), ("network", "::/0")], None),
    "every IPv4 host": ([("network", "0.0.0.0/0")], ["0.0.0.0/0"]),
    "a client alone": ([("client", "192.0.2.9")], "left out"),
    "not a network": ([("network", "nms")], "left out"),
}


def _vyos(entries: list[tuple[str, str]], form: str) -> str:
    """A VyOS config of a community ``fakeRO`` and a community
    ``fakeC`` with *entries*, in *form* (``set`` or ``brace``)."""
    if form == "set":
        return "".join([
            "set system host-name r1\n",
            "set service snmp community fakeRO authorization 'ro'\n",
            "set service snmp community fakeC authorization 'ro'\n",
            *(f"set service snmp community fakeC {word} '{value}'\n" for word, value in entries),
        ])
    return "".join([
        "system {\n    host-name r1\n}\nservice {\n    snmp {\n",
        "        community fakeRO {\n            authorization ro\n        }\n",
        "        community fakeC {\n            authorization ro\n",
        *(f"            {word} {value}\n" for word, value in entries),
        "        }\n    }\n}\n",
    ])


@pytest.mark.parametrize("form", ["set", "brace"])
@pytest.mark.parametrize("case", sorted(VYOS_PARSES))
def test_the_vyos_parser_reads_each_entry(case: str, form: str) -> None:
    entries, want = VYOS_PARSES[case]
    tree = get_codec("vyos").parse(_vyos(entries, form))
    records = [(c.community, c.clients) for c in tree.snmp.communities]
    rows = [r for r in tree.dropped_tier3_sections if "communit" in r]
    if want == "left out":
        assert records == [("fakeRO", None)]
        assert len(rows) == 1 and "restricted" in rows[0], rows
        assert "fakeC" not in rows[0]
    else:
        assert records == [("fakeRO", None), ("fakeC", want)]
        assert rows == []


#: The list of each VyOS source sent onto every target, by the shape
#: it is in :data:`WRITES`.
VYOS_LISTS = {
    "several": ["192.0.2.0/24", "198.51.100.0/24"],
    "ipv6": ["2001:db8::/32"],
}


@pytest.mark.parametrize("shape", sorted(VYOS_LISTS))
@pytest.mark.parametrize("target", sorted(STATES))
def test_a_vyos_list_onto_each_target(target: str, shape: str) -> None:
    """A VyOS community restricted to several networks, or to an IPv6
    one, reaches each target that writes such a list, with its list,
    and is left out and said on every other."""
    networks = VYOS_LISTS[shape]
    job = run_plan_with_checked_names(
        get_codec("vyos"), get_codec(target),
        _vyos([("network", n) for n in networks], "set"), port_rename_map={},
    )
    writes = shape in WRITES[target]
    want = (["fakeRO", "fakeC"] if writes else ["fakeRO"]) if STATES[target] else []
    text = job.rendered or ""
    assert _stated(target, text) == want
    back = get_codec(target).parse(text).snmp
    lists = [(c.community, c.clients) for c in back.communities] if back else []
    assert lists == [(name, networks if name == "fakeC" else None) for name in want]
    said = [w.split(":", 1)[0] for w in job.warnings if w.startswith("SNMP community ")]
    assert said == ([] if writes else ["SNMP community 2"])
    assert job.status is (MigrationJobStatus.completed if writes else MigrationJobStatus.partial)
    assert not any("fakeC" in w for w in job.warnings)


#: A Junos community's ``clients`` entries (address, ``"restrict"`` or
#: ``""``) -> its list, or "left out" (with a row that says it is
#: restricted).  ``None`` is every host.  With no ``clients`` every
#: client may use the community; the entries that grant are its list
#: where an entry refuses every other host (``default``, ``0/0`` or
#: ``0.0.0.0/0`` with ``restrict``); a list that grants and is not
#: closed, or that restricts a narrower network, says what it does to a
#: host in a way Juniper does not state, and is not read.
JUNOS_PARSES: dict[str, tuple[list[tuple[str, str]], list[str] | str | None]] = {
    "no clients": ([], None),
    "closed by default": (
        [("192.0.2.0/24", ""), ("default", "restrict")], ["192.0.2.0/24"],
    ),
    "closed by the IPv4 space": (
        [("192.0.2.0/24", ""), ("0.0.0.0/0", "restrict")], ["192.0.2.0/24"],
    ),
    "closed by 0/0": ([("192.0.2.0/24", ""), ("0/0", "restrict")], ["192.0.2.0/24"]),
    "closed first": ([("default", "restrict"), ("192.0.2.0/24", "")], ["192.0.2.0/24"]),
    "a host": ([("192.0.2.9", ""), ("default", "restrict")], ["192.0.2.9/32"]),
    "host bits": ([("192.0.2.7/24", ""), ("default", "restrict")], ["192.0.2.0/24"]),
    "IPv4 first, in address order, once each": (
        [("2001:db8::/32", ""), ("198.51.100.0/24", ""), ("192.0.2.9", ""),
         ("198.51.100.0/24", ""), ("default", "restrict")],
        ["192.0.2.9/32", "198.51.100.0/24", "2001:db8::/32"],
    ),
    "none granted": ([("default", "restrict")], []),
    "every host": (
        [("0.0.0.0/0", ""), ("::/0", ""), ("default", "restrict")], None,
    ),
    "not closed": ([("192.0.2.0/24", "")], "left out"),
    "a narrower network restricted": (
        [("192.0.2.0/24", ""), ("192.0.2.128/25", "restrict"), ("default", "restrict")],
        "left out",
    ),
    "not an address": ([("nms", ""), ("default", "restrict")], "left out"),
}


def _junos(entries: list[tuple[str, str]], form: str) -> str:
    """A Junos config of a community ``fakeRO`` and a community
    ``fakeC`` with *entries*, in *form* (``set``, or ``brace`` as the
    device prints it)."""
    if form == "set":
        return "".join([
            "set system host-name r1\n",
            "set snmp community fakeRO authorization read-only\n",
            "set snmp community fakeC authorization read-only\n",
            *(
                f"set snmp community fakeC clients {address}{' ' + word if word else ''}\n"
                for address, word in entries
            ),
        ])
    block = [
        "        clients {\n",
        *(f"            {address}{' ' + word if word else ''};\n" for address, word in entries),
        "        }\n",
    ] if entries else []
    return "".join([
        "system {\n    host-name r1;\n}\nsnmp {\n",
        "    community fakeRO {\n        authorization read-only;\n    }\n",
        "    community fakeC {\n        authorization read-only;\n",
        *block,
        "    }\n}\n",
    ])


@pytest.mark.parametrize("form", ["set", "brace"])
@pytest.mark.parametrize("case", sorted(JUNOS_PARSES))
def test_the_junos_parser_reads_each_entry(case: str, form: str) -> None:
    entries, want = JUNOS_PARSES[case]
    tree = get_codec("juniper_junos").parse(_junos(entries, form))
    records = [(c.community, c.clients) for c in tree.snmp.communities]
    rows = [r for r in tree.dropped_tier3_sections if "communit" in r]
    if want == "left out":
        assert records == [("fakeRO", None)]
        assert len(rows) == 1 and "restricted" in rows[0], rows
        assert "fakeC" not in rows[0]
    else:
        assert records == [("fakeRO", None), ("fakeC", want)]
        assert rows == []


#: The list of each Junos source sent onto every target, by the shape
#: it is in :data:`WRITES`.
JUNOS_LISTS = {
    "one": ["192.0.2.0/24"],
    "several": ["192.0.2.0/24", "198.51.100.0/24"],
    "none": [],
    "ipv6": ["2001:db8::/32"],
}


@pytest.mark.parametrize("shape", sorted(JUNOS_LISTS))
@pytest.mark.parametrize("target", sorted(STATES))
def test_a_junos_list_onto_each_target(target: str, shape: str) -> None:
    """A Junos community restricted to a list of each shape reaches each
    target that writes such a list, with its list, and is left out and
    said on every other."""
    networks = JUNOS_LISTS[shape]
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target),
        _junos([*((n, "") for n in networks), ("default", "restrict")], "set"),
        port_rename_map={},
    )
    writes = shape in WRITES[target]
    want = (["fakeRO", "fakeC"] if writes else ["fakeRO"]) if STATES[target] else []
    text = job.rendered or ""
    assert _stated(target, text) == want
    back = get_codec(target).parse(text).snmp
    lists = [(c.community, c.clients) for c in back.communities] if back else []
    assert lists == [(name, networks if name == "fakeC" else None) for name in want]
    said = [w.split(":", 1)[0] for w in job.warnings if w.startswith("SNMP community ")]
    assert said == ([] if writes else ["SNMP community 2"])
    assert job.status is (MigrationJobStatus.completed if writes else MigrationJobStatus.partial)
    assert not any("fakeC" in w for w in job.warnings)


def test_the_last_statement_of_a_list_decides() -> None:
    """A later statement that states a list, every host included,
    decides; one that states none leaves the list as it is."""
    communities = Communities(default=False)
    communities.state("fakeC", clients=["192.0.2.0/24"])
    communities.state("fakeC", access=True)
    assert [(c.community, c.read_write, c.clients) for c in communities.read()] == [
        ("fakeC", True, ["192.0.2.0/24"]),
    ]
    communities.state("fakeC", clients=None)
    assert [c.clients for c in communities.read()] == [None]
    communities.state("fakeC", clients=["198.51.100.0/24"])
    communities.state("fakeC", why="restricted", clients=None)
    assert communities.read() == []


class TestEachCheckFails:
    """Each check, handed a job with the defect it is for."""

    def test_a_listed_community_written_open(self) -> None:
        job = _job("arista_eos")
        text = job.rendered + f"\nsnmp-server community {LISTED} ro\n"
        assert _problems("arista_eos", job.model_copy(update={"rendered": text}))

    def test_a_community_left_out_and_not_said(self) -> None:
        job = _job("arista_eos")
        quiet = [w for w in job.warnings if not w.startswith("SNMP community ")]
        assert quiet != job.warnings
        assert _problems("arista_eos", job.model_copy(update={"warnings": quiet}))

    def test_a_community_left_out_in_a_completed_job(self) -> None:
        job = _job("vyos")
        done = job.model_copy(update={"status": MigrationJobStatus.completed})
        assert _problems("vyos", done)

    def test_a_warning_that_quotes_the_community(self) -> None:
        job = _job("cisco_nxos")
        warnings = [w.replace("SNMP community 2", f"SNMP community 2 ({LISTED})") for w in job.warnings]
        assert _problems("cisco_nxos", job.model_copy(update={"warnings": warnings}))

    def test_a_fortios_entry_opened_to_every_host(self) -> None:
        job = _job("fortigate_cli")
        text = job.rendered.replace('"198.51.100.0 255.255.255.0"', '"0.0.0.0 0.0.0.0"')
        assert text != job.rendered
        assert _problems("fortigate_cli", job.model_copy(update={"rendered": text}))

    def test_a_query_entry_written_as_any(self) -> None:
        job = _job("fortigate_cli")
        lines = job.rendered.splitlines()
        at = next(n for n, ln in enumerate(lines) if '"192.0.2.30 255.255.255.255"' in ln)
        assert lines[at + 1].strip() == "set host-type query"
        text = "\n".join(lines[: at + 1] + lines[at + 2:])
        assert _problems("fortigate_cli", job.model_copy(update={"rendered": text}))

    def test_a_routeros_community_written_open(self) -> None:
        job = _job("mikrotik_routeros")
        text = job.rendered.replace(" addresses=192.0.2.40/32", "")
        assert text != job.rendered
        assert _problems("mikrotik_routeros", job.model_copy(update={"rendered": text}))

    def test_a_routeros_community_written_twice(self) -> None:
        job = _job("mikrotik_routeros")
        line = next(ln for ln in job.rendered.splitlines() if f"name={ONE}" in ln)
        text = job.rendered.replace(line, f"{line}\n{line}")
        assert _problems("mikrotik_routeros", job.model_copy(update={"rendered": text}))

    def test_a_routeros_list_of_several_written_as_one(self) -> None:
        job = _job("mikrotik_routeros")
        text = job.rendered.replace(
            "\n/snmp community\n",
            f"\n/snmp community\nadd name={LISTED} addresses=192.0.2.20/32\n",
        )
        assert text != job.rendered
        assert _problems("mikrotik_routeros", job.model_copy(update={"rendered": text}))

    def test_a_vyos_community_written_open(self) -> None:
        job = _job("vyos")
        text = "\n".join(ln for ln in job.rendered.splitlines() if "network 192.0.2" not in ln)
        assert text != job.rendered
        assert _problems("vyos", job.model_copy(update={"rendered": text}))

    def test_a_vyos_network_left_out(self) -> None:
        job = _job("vyos")
        text = job.rendered.replace("            network 198.51.100.0/24\n", "")
        assert text != job.rendered
        assert _problems("vyos", job.model_copy(update={"rendered": text}))

    def test_a_vyos_host_written_as_a_client(self) -> None:
        job = _job("vyos")
        text = job.rendered.replace("network 192.0.2.40/32", "client 192.0.2.40")
        assert text != job.rendered
        assert _problems("vyos", job.model_copy(update={"rendered": text}))

    def test_a_junos_community_written_open(self) -> None:
        job = _job("juniper_junos")
        text = "\n".join(
            ln for ln in job.rendered.splitlines() if not ln.endswith(" clients default restrict")
        )
        assert text != job.rendered
        assert _problems("juniper_junos", job.model_copy(update={"rendered": text}))

    def test_a_junos_client_left_out(self) -> None:
        job = _job("juniper_junos")
        text = job.rendered.replace(f"set snmp community {LISTED} clients 198.51.100.0/24\n", "")
        assert text != job.rendered
        assert _problems("juniper_junos", job.model_copy(update={"rendered": text}))

    def test_a_junos_list_closed_for_ipv4_alone(self) -> None:
        """Closed by the IPv4 space, the list the parser reads back is
        the same: only the text shows that an IPv6 manager is no longer
        said to be refused."""
        job = _job("juniper_junos")
        text = job.rendered.replace(" clients default restrict", " clients 0.0.0.0/0 restrict")
        assert text != job.rendered
        assert _problems("juniper_junos", job.model_copy(update={"rendered": text}))

    @pytest.mark.parametrize("target", ["arista_eos", "mikrotik_routeros", "vyos"])
    def test_the_gate_taken_out(self, target: str, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            codec_base, "without_restricted_communities", lambda tree, *_args: tree,
        )
        assert _problems(target, _job(target))

    @pytest.mark.parametrize(
        "target", ["fortigate_cli", "juniper_junos", "mikrotik_routeros", "vyos"],
    )
    def test_the_list_not_written_where_it_can_be(
        self, target: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            type(get_codec(target)), "writes_snmp_clients_of", lambda _self, _clients: False,
        )
        assert _problems(target, _job(target))
