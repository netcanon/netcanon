"""A Junos trap group or a VyOS trap target that sends its traps elsewhere is no host of the global table.

A Junos trap group says where its targets are sent: ``destination-port``
("SNMP trap receiver port number"), ``routing-instance`` ("Routing
instance for trap destination") and ``logical-system`` (the
``junos-conf-snmp`` YANG module of 21.4R1).  A VyOS ``trap-target``
states a ``port``, 162 by default (vyos-1x ``service_snmp.xml.in``).
The tree holds a trap host as an address and a community, and every
renderer writes one in the target's global table, to port 162.  Both
parsers read past those statements, so a host the source sends to
another port, in a routing instance or for a logical system was written
onto every target where its traps reach nothing, in a job that said
nothing.  Such a host is now left out, and a row counts it -- never an
address, nor a group's name.  A group's lines come in any order, so the
Junos parser decides after the last line.

The forms are typed by hand, with the hosts each states.  A config of
each grammar with one host in the global table and one sent elsewhere
goes onto every public codec, and the hosts' addresses are looked for in
the OUTPUT as text.  Each check is handed the parser with the rule taken
out, and fails.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.codecs.vyos import parse as vyos_parse
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

HERE = "192.0.2.61"
THERE = "192.0.2.62"

JUNOS_ROW = "snmp trap-group: 1 trap host(s) of a group"
VYOS_ROW = "service snmp trap-target: 1 trap target(s) sent to a port other than 162"

#: The statements of a Junos trap group ``fakeGroup`` after ``set snmp
#: trap-group fakeGroup``, in the order given, and whether its target
#: is a host of the tree.  Typed by hand.
JUNOS_GROUPS: list[tuple[list[str], bool]] = [
    ([f"targets {HERE}"], True),
    ([f"targets {HERE}", "destination-port 162"], True),
    ([f"targets {HERE}", "version v2"], True),
    ([f"targets {HERE}", "categories link"], True),
    ([f"targets {HERE}", "destination-port 1162"], False),
    (["destination-port 1162", f"targets {HERE}"], False),
    ([f"targets {HERE}", "routing-instance mgmt_junos"], False),
    (["routing-instance fakeVrf", f"targets {HERE}"], False),
    ([f"targets {HERE}", "logical-system fakeLs"], False),
]


def _junos(statements: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    text = "set system host-name r1\n" + "".join(
        f"set snmp trap-group fakeGroup {s}\n" for s in statements
    )
    tree = get_codec("juniper_junos").parse(text)
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    return [(h.address, h.community) for h in hosts], tree.dropped_tier3_sections


@pytest.mark.parametrize(
    ("statements", "read"), JUNOS_GROUPS, ids=[" + ".join(x[0]) for x in JUNOS_GROUPS],
)
def test_a_junos_group_s_host_is_read_only_in_the_global_table(
    statements: list[str], read: bool,
) -> None:
    hosts, rows = _junos(statements)
    if read:
        assert hosts == [(HERE, "fakeGroup")]
        assert not [r for r in rows if r.startswith("snmp trap-group")]
        return
    assert hosts == []
    assert [r for r in rows if r.startswith("snmp trap-group")] == [
        r for r in rows if r.startswith(JUNOS_ROW)
    ]
    assert len([r for r in rows if r.startswith(JUNOS_ROW)]) == 1


def test_a_junos_group_in_braces_is_read_the_same_way() -> None:
    text = (
        "system {\n    host-name r1;\n}\n"
        "snmp {\n"
        "    trap-group fakeGroup {\n"
        "        destination-port 1162;\n"
        "        targets {\n"
        f"            {HERE};\n"
        "        }\n"
        "    }\n"
        "    trap-group fakeOther {\n"
        "        targets {\n"
        f"            {THERE};\n"
        "        }\n"
        "    }\n"
        "}\n"
    )
    tree = get_codec("juniper_junos").parse(text)
    assert tree.snmp is not None
    assert [(h.address, h.community) for h in tree.snmp.trap_hosts] == [(THERE, "fakeOther")]
    assert any(r.startswith(JUNOS_ROW) for r in tree.dropped_tier3_sections)


def test_one_group_elsewhere_leaves_the_other_group_whole() -> None:
    text = (
        "set system host-name r1\n"
        f"set snmp trap-group fakeGroup targets {HERE}\n"
        f"set snmp trap-group fakeAway targets {THERE}\n"
        "set snmp trap-group fakeAway routing-instance mgmt_junos\n"
    )
    tree = get_codec("juniper_junos").parse(text)
    assert tree.snmp is not None
    assert [(h.address, h.community) for h in tree.snmp.trap_hosts] == [(HERE, "fakeGroup")]
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("snmp trap-group")]
    assert len(rows) == 1 and rows[0].startswith(JUNOS_ROW)
    # A row counts; it names no address and no group.
    assert THERE not in rows[0] and "fakeAway" not in rows[0]


def test_the_junos_check_fails_without_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        junos_parse, "_trap_hosts_of_the_global_table", lambda intent, found: [],
    )
    hosts, _ = _junos([f"targets {HERE}", "destination-port 1162"])
    assert hosts == [(HERE, "fakeGroup")]


#: A VyOS ``trap-target``'s statements, in the set form and in braces,
#: and whether it is a host of the tree.  Typed by hand.
VYOS_TARGETS: list[tuple[list[str], bool]] = [
    (["community 'fakeComm'"], True),
    (["community 'fakeComm'", "port '162'"], True),
    (["community 'fakeComm'", "port '1162'"], False),
    (["port '1162'", "community 'fakeComm'"], False),
]


def _vyos(statements: list[str], form: str) -> tuple[list[str], list[str]]:
    if form == "set":
        text = "set system host-name 'r1'\n" + "".join(
            f"set service snmp trap-target {HERE} {s}\n" for s in statements
        )
    else:
        body = "".join(f"            {s.replace(chr(39), '')}\n" for s in statements)
        text = (
            "service {\n    snmp {\n"
            f"        trap-target {HERE} {{\n{body}        }}\n"
            "    }\n}\nsystem {\n    host-name r1\n}\n"
        )
    tree = get_codec("vyos").parse(text)
    hosts = tree.snmp.trap_hosts if tree.snmp else []
    return [h.address for h in hosts], tree.dropped_tier3_sections


@pytest.mark.parametrize("form", ["set", "braces"])
@pytest.mark.parametrize(
    ("statements", "read"), VYOS_TARGETS, ids=[" + ".join(x[0]) for x in VYOS_TARGETS],
)
def test_a_vyos_target_is_read_only_on_port_162(
    statements: list[str], read: bool, form: str,
) -> None:
    hosts, rows = _vyos(statements, form)
    if read:
        assert hosts == [HERE]
        assert not [r for r in rows if r.startswith("service snmp trap-target")]
        return
    assert hosts == []
    assert [r for r in rows if r.startswith("service snmp trap-target")] == [
        r for r in rows if r.startswith(VYOS_ROW)
    ]
    assert len([r for r in rows if r.startswith(VYOS_ROW)]) == 1


def test_the_vyos_check_fails_without_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    # With 1162 taken for the port every output writes, the rule leaves
    # nothing out.
    monkeypatch.setattr(vyos_parse, "TRAP_PORT", "1162")
    hosts, _ = _vyos(["community 'fakeComm'", "port '1162'"], "set")
    assert hosts == [HERE]


# --- onto every public codec ----------------------------------------------

SOURCES: dict[str, tuple[str, str]] = {
    "Junos": ("juniper_junos", (
        "set system host-name r1\n"
        "set snmp community fakeComm authorization read-only\n"
        f"set snmp trap-group fakeComm targets {HERE}\n"
        f"set snmp trap-group fakeAway targets {THERE}\n"
        "set snmp trap-group fakeAway destination-port 1162\n"
    )),
    "VyOS": ("vyos", (
        "set system host-name 'r1'\n"
        "set service snmp community fakeComm authorization 'ro'\n"
        f"set service snmp trap-target {HERE} community 'fakeComm'\n"
        f"set service snmp trap-target {THERE} community 'fakeComm'\n"
        f"set service snmp trap-target {THERE} port '1162'\n"
    )),
}

PUBLIC = sorted(list_public_codecs())

#: The targets that write no trap host at all: the host in the global
#: table is in no line of theirs either.
WRITE_NO_HOST = frozenset({"cisco_iosxe", "cisco_iosxr"})


def _naming(out: str, address: str) -> list[str]:
    pattern = re.compile(rf"(?<![\d.]){re.escape(address)}(?![\d.])")
    return [ln for ln in out.splitlines() if pattern.search(ln)]


def _problems(source: str, target: str) -> list[str]:
    codec, text = SOURCES[source]
    job = run_plan(get_codec(codec), get_codec(target), text)
    assert job.rendered is not None, job.error
    problems = []
    if _naming(job.rendered, THERE):
        problems.append(f"{THERE} is in the output")
    if target not in WRITE_NO_HOST and not _naming(job.rendered, HERE):
        problems.append(f"{HERE} is not in the output")
    return problems


@pytest.mark.parametrize("target", PUBLIC)
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_host_sent_elsewhere_is_in_no_output(source: str, target: str) -> None:
    assert _problems(source, target) == []


@pytest.mark.parametrize("target", ["arista_eos", "juniper_junos", "vyos"])
def test_the_output_check_fails_without_either_rule(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        junos_parse, "_trap_hosts_of_the_global_table", lambda intent, found: [],
    )
    monkeypatch.setattr(vyos_parse, "TRAP_PORT", "1162")
    assert _problems("Junos", target) == [f"{THERE} is in the output"]
    assert _problems("VyOS", target) == [f"{THERE} is in the output"]
