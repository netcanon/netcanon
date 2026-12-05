"""A VyOS SNMP agent bound to a VRF answers and sends only in it.

``service snmp vrf <name>`` ("VRF instance name", vyos-1x
``service_snmp.xml.in``) binds the whole agent: vyos-1x starts snmpd
under ``ip vrf exec <name>`` (``data/templates/snmp/override.conf.j2``),
so every community and SNMPv3 user is answered, and every trap target
sent, in that VRF only.  The tree holds no agent's VRF, and every
renderer answers a community or a user, and sends a trap, in the
target's global table.  The parser passed over the binding with no row,
so each was written onto every target where the source answers and
sends nothing, in a job that said ``completed``.

Now, under a binding to a VRF other than ``default`` (which vyos-1x's
``verify_vrf`` passes over as the default VRF), no community, SNMPv3
user or trap target is read, and a row counts each, never a name, an
address or the VRF; the location and contact are read as before.

The forms are typed by hand, with what each states.  A config with the
binding goes onto every public codec, and the host's address, the
community and the user are looked for in the OUTPUT as text; the same
config bound to ``default`` is the control, where each is written.  The
checks are handed the parser with the rule taken out, and fail.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.codecs.vyos import parse as vyos_parse
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

HERE = "192.0.2.71"
V3_HERE = "192.0.2.72"
COMMUNITY = "fakeVrfComm"
USER = "fakeVrfUser"

COMMUNITY_ROW = "service snmp community: 1 community(ies) answered only in the VRF"
AGENT_ROW = "service snmp vrf: 2 trap target(s) and 1 SNMPv3 user(s)"


def _set_text(vrf: str | None) -> str:
    lines = [
        "set system host-name 'r1'",
        f"set service snmp community {COMMUNITY} authorization 'ro'",
        "set service snmp location 'fakeLocation'",
        f"set service snmp trap-target {HERE} community '{COMMUNITY}'",
        f"set service snmp v3 user {USER} group 'fakeGroup'",
        f"set service snmp v3 user {USER} auth plaintext-password 'fakeAuthPass'",
        f"set service snmp v3 user {USER} auth type 'sha'",
        f"set service snmp v3 user {USER} privacy plaintext-password 'fakePrivPass'",
        f"set service snmp v3 user {USER} privacy type 'aes'",
        f"set service snmp v3 trap-target {V3_HERE} auth plaintext-password 'fakeAuthPass'",
        f"set service snmp v3 trap-target {V3_HERE} auth type 'sha'",
        f"set service snmp v3 trap-target {V3_HERE} privacy plaintext-password 'fakePrivPass'",
        f"set service snmp v3 trap-target {V3_HERE} privacy type 'aes'",
        f"set service snmp v3 trap-target {V3_HERE} type 'trap'",
        f"set service snmp v3 trap-target {V3_HERE} user '{USER}'",
    ]
    if vrf is not None:
        # The binding may come first: the parser decides after the last line.
        lines.insert(1, f"set service snmp vrf '{vrf}'")
    return "\n".join(lines) + "\n"


def _brace_text(vrf: str | None) -> str:
    binding = f"        vrf {vrf}\n" if vrf is not None else ""
    return (
        "service {\n"
        "    snmp {\n"
        f"        community {COMMUNITY} {{\n"
        "            authorization ro\n"
        "        }\n"
        "        location fakeLocation\n"
        f"        trap-target {HERE} {{\n"
        f"            community {COMMUNITY}\n"
        "        }\n"
        "        v3 {\n"
        f"            trap-target {V3_HERE} {{\n"
        "                auth {\n"
        "                    plaintext-password fakeAuthPass\n"
        "                    type sha\n"
        "                }\n"
        "                privacy {\n"
        "                    plaintext-password fakePrivPass\n"
        "                    type aes\n"
        "                }\n"
        "                type trap\n"
        f"                user {USER}\n"
        "            }\n"
        f"            user {USER} {{\n"
        "                auth {\n"
        "                    plaintext-password fakeAuthPass\n"
        "                    type sha\n"
        "                }\n"
        "                group fakeGroup\n"
        "                privacy {\n"
        "                    plaintext-password fakePrivPass\n"
        "                    type aes\n"
        "                }\n"
        "            }\n"
        "        }\n"
        f"{binding}"
        "    }\n"
        "}\n"
        "system {\n"
        "    host-name r1\n"
        "}\n"
    )


#: The binding a config states (``None``: none), and whether the agent's
#: communities, users and trap targets are read.  Typed by hand.
BINDINGS: list[tuple[str | None, bool]] = [
    (None, True),
    ("default", True),
    ("MGMT", False),
    ("fakeVrf-2", False),
]

_FORMS = {"set": _set_text, "braces": _brace_text}


def _parse(form: str, vrf: str | None):
    return get_codec("vyos").parse(_FORMS[form](vrf))


@pytest.mark.parametrize("form", sorted(_FORMS))
@pytest.mark.parametrize(("vrf", "read"), BINDINGS, ids=[str(b[0]) for b in BINDINGS])
def test_the_parser_reads_an_agent_only_in_the_global_table(
    form: str, vrf: str | None, read: bool,
) -> None:
    tree = _parse(form, vrf)
    assert tree.snmp is not None
    snmp = tree.snmp
    assert snmp.location == "fakeLocation"
    rows = tree.dropped_tier3_sections
    if read:
        assert [c.community for c in snmp.communities] == [COMMUNITY]
        assert sorted(h.address for h in snmp.trap_hosts) == [HERE, V3_HERE]
        assert [u.name for u in snmp.v3_users] == [USER]
        assert not [r for r in rows if r.startswith(("service snmp community", "service snmp vrf"))]
        return
    assert (snmp.communities, snmp.trap_hosts, snmp.v3_users) == ([], [], [])
    assert len([r for r in rows if r.startswith(COMMUNITY_ROW)]) == 1
    assert len([r for r in rows if r.startswith(AGENT_ROW)]) == 1


def test_a_row_names_nothing_of_the_config() -> None:
    tree = _parse("set", "MGMT")
    said = [r for r in tree.dropped_tier3_sections if r.startswith("service snmp")]
    assert said
    for row in said:
        for word in (HERE, V3_HERE, COMMUNITY, USER, "MGMT"):
            assert word not in row


def test_a_community_left_out_already_keeps_its_reason() -> None:
    """A community restricted to a view is counted as restricted; the
    one with a network (a list the tree holds) is counted as the VRF's."""
    text = _set_text("MGMT") + (
        f"set service snmp community {COMMUNITY} network '192.0.2.0/24'\n"
        "set service snmp community fakeOther authorization 'ro'\n"
        "set service snmp community fakeOther view 'fakeView'\n"
    )
    rows = get_codec("vyos").parse(text).dropped_tier3_sections
    community_rows = sorted(r for r in rows if r.startswith("service snmp community"))
    assert len(community_rows) == 2
    assert community_rows[0].startswith(
        "service snmp community: 1 community(ies) answered only in the VRF"
    )
    assert community_rows[1].startswith(
        "service snmp community: 1 community(ies) restricted to an ACL, a view"
    )


def test_the_parse_check_fails_without_the_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(vyos_parse, "_agent_elsewhere", lambda vrf: False)
    tree = _parse("set", "MGMT")
    assert tree.snmp is not None
    assert [c.community for c in tree.snmp.communities] == [COMMUNITY]
    assert len(tree.snmp.trap_hosts) == 2


# --- onto every public codec ----------------------------------------------

PUBLIC = sorted(list_public_codecs())


def _naming(out: str, word: str) -> bool:
    pattern = re.compile(rf"(?<![\w.]){re.escape(word)}(?![\w.])")
    return pattern.search(out) is not None


def _rendered(target: str, vrf: str) -> str:
    job = run_plan(get_codec("vyos"), get_codec(target), _set_text(vrf))
    assert job.rendered is not None, job.error
    return job.rendered


def _problems(target: str) -> list[str]:
    out = _rendered(target, "MGMT")
    return [f"{word} is in the output" for word in (HERE, V3_HERE, COMMUNITY, USER)
            if _naming(out, word)]


@pytest.mark.parametrize("target", PUBLIC)
def test_nothing_the_agent_answers_or_sends_is_in_an_output(target: str) -> None:
    assert _problems(target) == []


#: The targets that write no trap host at all.
WRITE_NO_HOST = frozenset({"cisco_iosxe", "cisco_iosxr"})


@pytest.mark.parametrize("target", sorted(set(PUBLIC) - WRITE_NO_HOST))
def test_the_control_writes_the_host(target: str) -> None:
    """Bound to ``default``, the v1/v2c host is in the output: the check
    above looks where a host would be."""
    assert _naming(_rendered(target, "default"), HERE)


def test_the_control_writes_the_community_and_the_user_somewhere() -> None:
    written = {
        word: [t for t in PUBLIC if _naming(_rendered(t, "default"), word)]
        for word in (COMMUNITY, USER)
    }
    assert all(len(targets) >= 3 for targets in written.values()), written


@pytest.mark.parametrize("target", ["arista_eos", "juniper_junos", "vyos"])
def test_the_output_check_fails_without_the_rule(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(vyos_parse, "_agent_elsewhere", lambda vrf: False)
    assert f"{HERE} is in the output" in _problems(target)
    assert f"{COMMUNITY} is in the output" in _problems(target)
