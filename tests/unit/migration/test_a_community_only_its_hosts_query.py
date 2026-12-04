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
address space), the FortiOS renderer writes the table back, and every
other target -- none has a form for the list yet -- is handed the tree
without such a community, at the boundary every ``render`` crosses, and
the job says each one it left out.

What each piece of text means is written out here by hand:

* the FortiOS parser, over each shape of host entry;
* a FortiOS source of a community open to every host, one that lists
  its hosts and one that lists none, onto every public codec: the
  communities each output STATES, read as text by a reader of this
  module for each grammar and with the target's own parser, compared
  for equality with a table typed by hand; the FortiOS output's host
  entries, read as text; the job's warnings and status;
* each check, handed the defect it is for, and the gate taken out.
"""
from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._snmp_clients import PATH
from netcanon.migration.codecs import base as codec_base
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

OPEN, LISTED, NONE = "fakeOpen", "fakeListed", "fakeNone"

#: The networks LISTED may be queried from, in address order.
LISTED_CLIENTS = ["192.0.2.20/32", "192.0.2.30/32", "198.51.100.0/24"]

SOURCE = (
    "config system global\n"
    '    set hostname "r1"\n'
    "end\n"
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
    "end\n"
)

#: The communities each public codec's output states, typed by hand: a
#: target with no form for the list states the open community alone (or
#: none, where it writes no community).
STATES: dict[str, list[str]] = {
    "arista_eos": [OPEN],
    "aruba_aoscx": [OPEN],
    "aruba_aoss": [OPEN],
    "cisco_iosxe": [],
    "cisco_iosxe_cli": [OPEN],
    "cisco_iosxr": [],
    "cisco_nxos": [OPEN],
    "dell_os10": [OPEN],
    "fortigate_cli": [OPEN, LISTED, NONE],
    "juniper_junos": [OPEN],
    "mikrotik_routeros": [OPEN],
    "opnsense": [OPEN],
    "vyos": [OPEN],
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
]

_COMMENT = ("!", "#", "//", "<!--", "/*")
_CISCO_STYLE = {
    "arista_eos", "aruba_aoscx", "cisco_iosxe_cli", "cisco_nxos", "dell_os10",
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
        found = [m.group(1) for ln in lines if (m := re.match(r"set snmp community (\S+)", ln))]
    elif target == "vyos":
        # A community is a block; a trap target's ``community`` is not.
        found = [m.group(1) for ln in lines if (m := re.fullmatch(r"community (\S+) \{", ln))]
    elif target == "opnsense":
        found = [m.group(1) for ln in lines if (m := re.fullmatch(r"<rocommunity>([^<]*)</rocommunity>", ln))]
    elif target == "mikrotik_routeros":
        section = ""
        for ln in lines:
            if ln.startswith("/"):
                section = ln
            elif section == "/snmp community" and (
                m := re.match(r"(?:set \[ find default=yes \]|add)\s.*?(?<!\S)name=(\S+)", ln)
            ):
                found.append(m.group(1))
    elif target == "fortigate_cli":
        found = [record for record, *_ in _fortios_records(text)]
    return found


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
    said = [w for w in job.warnings if w.startswith("SNMP community ")]
    if any(name in w for w in job.warnings for name in (OPEN, LISTED, NONE)):
        problems.append("a warning quotes a community")
    if target == "fortigate_cli":
        entries = [
            (record, *entry) for record, hosts in _fortios_records(text) for entry in hosts
        ]
        if entries != FORTIOS_ENTRIES:
            problems.append(f"the host entries are {entries}")
        clients = [c.clients for c in back.communities] if back else []
        if clients != [None, LISTED_CLIENTS, []]:
            problems.append(f"the lists read back are {clients}")
        if said:
            problems.append("a community said to be left out on the target that writes it")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"the list written whole, in a job {job.status.value}")
    else:
        heads = [w.split(":", 1)[0] for w in said]
        if heads != ["SNMP community 2", "SNMP community 3"]:
            problems.append(f"the job says {heads}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"two communities left out, in a job {job.status.value}")
    return problems


def _job(target: str, source: str = SOURCE) -> Any:
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), source, port_rename_map={},
    )


def test_every_public_codec_is_in_the_table() -> None:
    assert set(STATES) == set(list_public_codecs())


def test_the_source_holds_what_is_typed() -> None:
    snmp = get_codec("fortigate_cli").parse(SOURCE).snmp
    assert [(c.community, c.clients) for c in snmp.communities] == [
        (OPEN, None), (LISTED, LISTED_CLIENTS), (NONE, []),
    ]
    assert [(h.address, snmp.community_of(h)) for h in snmp.trap_hosts] == [
        ("192.0.2.10", OPEN), ("192.0.2.20", LISTED),
    ]


@pytest.mark.parametrize("target", sorted(STATES))
def test_onto_each_target(target: str) -> None:
    assert _problems(target, _job(target)) == []


@pytest.mark.parametrize("target", sorted(STATES))
def test_each_matrix_says_whether_it_writes_the_list(target: str) -> None:
    codec = get_codec(target)
    writes = target == "fortigate_cli"
    assert codec.writes_snmp_clients is writes
    assert codec.capabilities.classify(PATH) == ("supported" if writes else "unsupported")


def _fortios(entries: list[tuple[str, str | None]] | None, v6: int = 0) -> str:
    """A FortiOS community ``fakeC`` with *entries* (``set ip`` value,
    ``host-type`` or ``None``) and *v6* IPv6 hosts."""
    lines = [
        "config system global", '    set hostname "r1"', "end",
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


class TestEachCheckFails:
    """Each check, handed a job with the defect it is for."""

    def test_a_listed_community_written_open(self) -> None:
        job = _job("arista_eos")
        text = job.rendered + f"\nsnmp-server community {LISTED} ro\n"
        assert _problems("arista_eos", job.model_copy(update={"rendered": text}))

    def test_a_community_left_out_and_not_said(self) -> None:
        job = _job("juniper_junos")
        quiet = [w for w in job.warnings if not w.startswith("SNMP community ")]
        assert _problems("juniper_junos", job.model_copy(update={"warnings": quiet}))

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

    def test_the_gate_taken_out(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(codec_base, "without_restricted_communities", lambda tree: tree)
        assert _problems("arista_eos", _job("arista_eos"))

    def test_the_list_not_written_where_it_can_be(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(type(get_codec("fortigate_cli")), "writes_snmp_clients", False)
        assert _problems("fortigate_cli", _job("fortigate_cli"))
