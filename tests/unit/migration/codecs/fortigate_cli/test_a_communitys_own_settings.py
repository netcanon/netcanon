"""A FortiOS community's own settings decide whether its hosts are trap hosts and who may query it.

A ``config system snmp community`` record states, beside its hosts,
whether it answers queries and sends traps, per version, and on which
port: ``query-v1-status`` and ``query-v2c-status`` with
``query-v1-port`` and ``query-v2c-port`` (``enable`` and 161 by
default), ``trap-v1-status`` and ``trap-v2c-status`` with
``trap-v1-rport`` and ``trap-v2c-rport`` (``enable`` and 162).  FortiOS
7.2 adds ``mib-view``, "SNMP access control MIB view"; 7.6 gives a host
entry ``interface-select-method`` (``auto`` by default, ``sdwan`` or
``specify``) with ``interface``, and 7.6.1 ``vrf-select``, "VRF ID used
for connection to server", 0 by default -- Fortinet, FortiOS 7.6.4 CLI
reference, ``config system snmp community``.

The tree holds a trap host as an address and a community, and a
community's ``clients``.  Every renderer writes a host in the global
table, to port 162, and answers a community on port 161.  Up to 0.8.2
the parser read none of those statements: a host of a community whose
traps are off, go to another port, or go through an interface or a VRF
the host states, was written onto every target as a trap host, and a
community restricted to a view, or that answers no query on 161, as
one its hosts may query -- in jobs that said nothing.

Every form below is typed by hand, with what it states.  A source of
each kind of host goes onto every public codec, and the hosts'
addresses are looked for in the OUTPUT as text; a community that
answers no query is rendered as a community no host may query is.  Each
check is handed the parser with the rule taken out, and fails.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration.codecs.fortigate_cli import parse as forti_parse
from netcanon.migration.codecs.fortigate_cli.snmp_notify import SENT
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

TRAP = "192.0.2.1"
QUERY = "192.0.2.2"

#: A host entry: its ``set ip`` value, its ``host-type``, and the other
#: settings it states.
Entry = tuple[str, str, list[str]]


def _text(settings: list[str], entries: list[Entry], name: str = "fakeC") -> str:
    """A FortiOS community *name* whose record states *settings* and
    holds *entries*."""
    return "\n".join([
        "config system global", '    set hostname "r1"', "end",
        "config system snmp sysinfo", "    set status enable", "end",
        *_record(1, name, settings, entries),
    ]) + "\n"


def _record(number: int, name: str, settings: list[str], entries: list[Entry]) -> list[str]:
    lines = [
        "config system snmp community",
        f"    edit {number}",
        f'        set name "{name}"',
        *(f"        set {s}" for s in settings),
        "        config hosts",
    ]
    for at, (ip, kind, host) in enumerate(entries, start=1):
        lines += [
            f"            edit {at}",
            f'                set ip "{ip} 255.255.255.255"'
            if ip != "every" else '                set ip "0.0.0.0 0.0.0.0"',
            f"                set host-type {kind}",
            *(f"                set {s}" for s in host),
            "            next",
        ]
    return [*lines, "        end", "    next", "end"]


def _hosts(host: list[str] | None = None) -> list[Entry]:
    """A trap host stating *host*, and a host that may query."""
    return [(TRAP, "trap", host or []), (QUERY, "query", [])]


#: id -> (the record's settings, its host entries, the community's
#: list or ``"left out"``, its trap hosts, a word of the one row
#: expected or ``None``).
FORMS: dict[str, tuple[list[str], list[Entry], Any, list[str], str | None]] = {
    "nothing stated": ([], _hosts(), [f"{QUERY}/32"], [TRAP], None),
    "the defaults stated": (
        ["trap-v1-status enable", "trap-v2c-status enable", "trap-v1-rport 162",
         "trap-v2c-rport 162", "query-v1-status enable", "query-v2c-status enable",
         "query-v1-port 161", "query-v2c-port 161"],
        _hosts(), [f"{QUERY}/32"], [TRAP], None,
    ),
    "v1 traps off": (["trap-v1-status disable"], _hosts(), [f"{QUERY}/32"], [TRAP], None),
    "v2c traps off": (["trap-v2c-status disable"], _hosts(), [f"{QUERY}/32"], [TRAP], None),
    # The port of a version that is not sent sends nothing.
    "v1 off, and its port another": (
        ["trap-v1-status disable", "trap-v1-rport 1162"],
        _hosts(), [f"{QUERY}/32"], [TRAP], None,
    ),
    "v1 queries off": (["query-v1-status disable"], _hosts(), [f"{QUERY}/32"], [TRAP], None),
    "v2c queried on another port, v1 on 161": (
        ["query-v2c-port 1161"], _hosts(), [f"{QUERY}/32"], [TRAP], None,
    ),
    "an empty MIB view": (["mib-view ''"], _hosts(), [f"{QUERY}/32"], [TRAP], None),
    "the interface chosen by routing": (
        [], _hosts(["interface-select-method auto", "vrf-select 0"]),
        [f"{QUERY}/32"], [TRAP], None,
    ),
    "the interface chosen by SD-WAN": (
        [], _hosts(["interface-select-method sdwan"]), [f"{QUERY}/32"], [TRAP], None,
    ),
    # Not sent as the tree holds a host.
    "traps off": (
        ["trap-v1-status disable", "trap-v2c-status disable"],
        _hosts(), [f"{QUERY}/32"], [], "both disabled",
    ),
    "v2c traps to another port": (
        ["trap-v2c-rport 1162"], _hosts(), [f"{QUERY}/32"], [], "port other than 162",
    ),
    "v1 traps to another port": (
        ["trap-v1-rport 1162"], _hosts(), [f"{QUERY}/32"], [], "port other than 162",
    ),
    "an interface stated": (
        [], _hosts(["interface-select-method specify", 'interface "port2"']),
        [f"{QUERY}/32"], [], "outgoing interface or a VRF",
    ),
    "a VRF stated": (
        [], _hosts(["vrf-select 3"]), [f"{QUERY}/32"], [], "outgoing interface or a VRF",
    ),
    # Answered by no host on port 161.
    "queries off": (
        ["query-v1-status disable", "query-v2c-status disable"],
        _hosts(), [], [TRAP], "answer no query",
    ),
    "queried on another port": (
        ["query-v1-port 1161", "query-v2c-port 1161"],
        _hosts(), [], [TRAP], "answer no query",
    ),
    "v1 off, v2c on another port": (
        ["query-v1-status disable", "query-v2c-port 1161"],
        _hosts(), [], [TRAP], "answer no query",
    ),
    # Restricted as a view restricts a community on every platform.
    "a MIB view": (['mib-view "fakeView"'], _hosts(), "left out", [], "restricted"),
}


#: How the row for the interfaces a FortiGate answers SNMP on begins.
ANSWERED_ON = "config system interface / set allowaccess: "


def _read(text: str) -> tuple[Any, list[str], list[str]]:
    """The community's list (or ``"left out"``), its trap hosts, and the
    rows of the parse that name SNMP."""
    tree = get_codec("fortigate_cli").parse(text)
    communities = tree.snmp.communities if tree.snmp else []
    clients: Any = "left out"
    if communities:
        assert [c.community for c in communities] == ["fakeC"]
        clients = communities[0].clients
    hosts = [h.address for h in (tree.snmp.trap_hosts if tree.snmp else [])]
    rows = [r for r in tree.dropped_tier3_sections if "snmp" in r]
    # The interfaces that answer SNMP have a row of their own, where a
    # community is read.
    of_the_interfaces = [r for r in rows if r.startswith(ANSWERED_ON)]
    assert len(of_the_interfaces) == bool(communities), rows
    return clients, hosts, [r for r in rows if r not in of_the_interfaces]


@pytest.mark.parametrize("case", sorted(FORMS))
def test_the_parser_reads_each_form(case: str) -> None:
    settings, entries, clients, hosts, row = FORMS[case]
    got_clients, got_hosts, rows = _read(_text(settings, entries))
    assert (got_clients, got_hosts) == (clients, hosts)
    if row is None:
        assert rows == []
    else:
        assert len(rows) == 1 and row in rows[0], rows
        assert "fakeC" not in rows[0] and TRAP not in rows[0]


def test_a_row_counts_each_host() -> None:
    entries: list[Entry] = [
        ("192.0.2.11", "trap", ["vrf-select 3"]),
        ("192.0.2.12", "any", ["interface-select-method specify", 'interface "port2"']),
        (TRAP, "trap", []),
    ]
    _, hosts, rows = _read(_text([], entries))
    assert hosts == [TRAP]
    assert [r.split(":", 1)[1].split(" trap host")[0] for r in rows] == [" 2"]


def test_the_check_fails_without_each_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forti_parse, "community_traps", lambda settings: SENT)
    monkeypatch.setattr(forti_parse, "reached_another_way", lambda settings: False)
    monkeypatch.setattr(forti_parse, "community_answers", lambda settings: True)
    monkeypatch.setattr(forti_parse, "_community_set_aside", lambda edit: "")
    for case in ("traps off", "v2c traps to another port", "a VRF stated",
                 "queries off", "a MIB view"):
        settings, entries, clients, hosts, _ = FORMS[case]
        assert _read(_text(settings, entries))[:2] != (clients, hosts), case


# --- onto every public codec ----------------------------------------------

HERE = "192.0.2.61"
#: A host of each kind that is sent its traps elsewhere, by address.
THERE = {
    "192.0.2.62": "a VRF stated",
    "192.0.2.63": "an interface stated",
    "192.0.2.64": "traps to another port",
    "192.0.2.65": "traps off",
}

SOURCE = "\n".join([
    "config system global", '    set hostname "r1"', "end",
    "config system snmp sysinfo", "    set status enable", "end",
    *_record(1, "fakeComm", [], [
        ("every", "query", []),
        (HERE, "trap", []),
        ("192.0.2.62", "trap", ["vrf-select 3"]),
        ("192.0.2.63", "trap", ["interface-select-method specify", 'interface "port2"']),
    ])[:-1],
    *_record(2, "fakeAway", ["trap-v2c-rport 1162"], [
        ("every", "query", []), ("192.0.2.64", "trap", []),
    ])[1:-1],
    *_record(3, "fakeQuiet", ["trap-v1-status disable", "trap-v2c-status disable"], [
        ("every", "query", []), ("192.0.2.65", "trap", []),
    ])[1:],
]) + "\n"

PUBLIC = sorted(list_public_codecs())

#: The targets that write no trap host at all: the host in the global
#: table is in no line of theirs either.
WRITE_NO_HOST = frozenset({"cisco_iosxe"})


def _naming(out: str, address: str) -> list[str]:
    pattern = re.compile(rf"(?<![\d.]){re.escape(address)}(?![\d.])")
    return [ln for ln in out.splitlines() if pattern.search(ln)]


def _problems(target: str) -> list[str]:
    job = run_plan(get_codec("fortigate_cli"), get_codec(target), SOURCE)
    assert job.rendered is not None, job.error
    problems = [
        f"{address} ({kind}) is in the output"
        for address, kind in THERE.items() if _naming(job.rendered, address)
    ]
    if target not in WRITE_NO_HOST and not _naming(job.rendered, HERE):
        problems.append(f"{HERE} is not in the output")
    return problems


def test_the_source_holds_what_is_typed() -> None:
    tree = get_codec("fortigate_cli").parse(SOURCE)
    assert [c.community for c in tree.snmp.communities] == ["fakeComm", "fakeAway", "fakeQuiet"]
    assert [h.address for h in tree.snmp.trap_hosts] == [HERE]


@pytest.mark.parametrize("target", PUBLIC)
def test_a_host_sent_elsewhere_is_in_no_output(target: str) -> None:
    assert _problems(target) == []


@pytest.mark.parametrize("target", ["arista_eos", "fortigate_cli", "juniper_junos", "vyos"])
def test_the_output_check_fails_without_the_rules(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(forti_parse, "community_traps", lambda settings: SENT)
    monkeypatch.setattr(forti_parse, "reached_another_way", lambda settings: False)
    assert sorted(_problems(target)) == sorted(
        f"{address} ({kind}) is in the output" for address, kind in THERE.items()
    )


#: A community that answers no query, and one that lists no host that
#: may query it: the tree holds both as a community no host may query.
DEAF = _text(["query-v1-status disable", "query-v2c-status disable"],
             [("every", "query", []), (TRAP, "trap", [])])
NO_QUERY_HOST = _text([], [(TRAP, "trap", [])])


def _rendered(target: str, text: str) -> str:
    job = run_plan(get_codec("fortigate_cli"), get_codec(target), text)
    assert job.rendered is not None, job.error
    return job.rendered


@pytest.mark.parametrize("target", PUBLIC)
def test_a_community_that_answers_no_query_is_one_no_host_may_query(target: str) -> None:
    assert _rendered(target, DEAF) == _rendered(target, NO_QUERY_HOST)


@pytest.mark.parametrize("target", ["arista_eos", "fortigate_cli", "vyos"])
def test_the_query_check_fails_without_the_rule(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(forti_parse, "community_answers", lambda settings: True)
    assert _rendered(target, DEAF) != _rendered(target, NO_QUERY_HOST)
