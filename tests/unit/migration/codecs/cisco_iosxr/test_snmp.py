"""SNMP on IOS XR: what is read, what is left out and said, and what is
written.

Up to 0.8.1 the codec neither read nor wrote SNMP: an IOS XR config's
communities, location, contact and trap hosts were in no output, and an
IOS XR output had none of the source's.  Now a community (``RO``, the
default, or ``RW``), the location, the contact and a v1/v2c host whose
line states ``udp-port 162`` are read, and written back the same way.

A host whose line names no UDP port is not read: Cisco's IOS XR command
reference says "The default UDP port is 161", and the tree holds no
host's port, every output writing a host to port 162.  Nor is a host
sent to another port, one whose community is printed ``encrypted``, or
one sent SNMPv3 notifications (no SNMPv3 user is read).  A community
restricted to a view or an ACL, or printed ``encrypted``, is left out.
Each is counted in a row that shows no value.

The forms are typed by hand, each with what it states.  A config with
every form goes onto every public codec, and the addresses and the
communities left out are looked for in the OUTPUT as text, beside the
host and the communities that are read; an IOS XR output is read as
text by a reader of the test's own.  The checks are handed the parser
with each rule taken out, and fail.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs._helpers import host_line_trap_host
from netcanon.migration.codecs.cisco_iosxr import snmp as xr_snmp
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

READ_HOST = "192.0.2.101"

#: Each community line, and what it states: ``(community, read-write)``
#: where it is read, or ``None`` where it is left out.  Typed by hand.
COMMUNITY_LINES: list[tuple[str, tuple[str, bool] | None]] = [
    ("snmp-server community fakeRoDefault", ("fakeRoDefault", False)),
    ("snmp-server community fakeRo RO", ("fakeRo", False)),
    ("snmp-server community fakeRoLower ro", ("fakeRoLower", False)),
    ("snmp-server community fakeRw RW", ("fakeRw", True)),
    ("snmp-server community fakeOwner RW SystemOwner", ("fakeOwner", True)),
    ("snmp-server community fakeSdr RO SDROwner", ("fakeSdr", False)),
    ("snmp-server community clear fakeClear RO", ("fakeClear", False)),
    ("snmp-server community fakeView view fakeViewName RO", None),
    ("snmp-server community fakeAcl RO fakeAclName", None),
    ("snmp-server community fakeV4 RO ipv4 fakeAclName", None),
    ("snmp-server community encrypted fakeEncrypted RO", None),
]

#: Each host line, and whether it is read.  Typed by hand.
HOST_LINES: list[tuple[str, bool]] = [
    (f"snmp-server host {READ_HOST} traps version 2c fakeRo udp-port 162", True),
    ("snmp-server host 192.0.2.102 traps version 2c fakeRo", False),
    ("snmp-server host 192.0.2.103 version 2c fakeRo", False),
    ("snmp-server host 192.0.2.104 traps version 2c fakeRo udp-port 2000", False),
    ("snmp-server host 192.0.2.105 traps version 3 priv fakeUser udp-port 162", False),
    ("snmp-server host 192.0.2.106 encrypted traps version 2c fakeBlob udp-port 162", False),
]

LEFT_OUT_HOSTS = [line.split()[2] for line, read in HOST_LINES if not read]
#: The communities of :data:`COMMUNITY_LINES` that are left out.
LEFT_OUT_COMMUNITIES = ["fakeView", "fakeAcl", "fakeV4", "fakeEncrypted"]


def _config() -> str:
    lines = ["hostname r1"]
    lines += [line for line, _ in COMMUNITY_LINES]
    lines += ["snmp-server location fakeLocation", "snmp-server contact fakeContact"]
    lines += [line for line, _ in HOST_LINES]
    lines += [
        "snmp-server vrf fakeVrf",
        " host 192.0.2.107 traps version 2c fakeRo udp-port 162",
        "!",
        "end",
    ]
    return "\n".join(lines) + "\n"


def _parse(text: str | None = None):
    return get_codec("cisco_iosxr").parse(text if text is not None else _config())


@pytest.mark.parametrize(("line", "state"), COMMUNITY_LINES, ids=[c[0] for c in COMMUNITY_LINES])
def test_each_community_line_states_what_it_says(
    line: str, state: tuple[str, bool] | None,
) -> None:
    tree = _parse(f"hostname r1\n{line}\n")
    assert tree.snmp is not None
    got = [(c.community, c.read_write) for c in tree.snmp.communities]
    if state is None:
        assert got == []
        assert len([r for r in tree.dropped_tier3_sections
                    if r.startswith("snmp-server community: 1 community(ies)")]) == 1
    else:
        assert got == [state]


@pytest.mark.parametrize(("line", "read"), HOST_LINES, ids=[h[0].split()[2] for h in HOST_LINES])
def test_each_host_line_is_read_or_said(line: str, read: bool) -> None:
    tree = _parse(f"hostname r1\nsnmp-server community fakeRo RO\n{line}\n")
    assert tree.snmp is not None
    hosts = [h.address for h in tree.snmp.trap_hosts]
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("snmp-server host: 1 host(s)")]
    if read:
        assert hosts == [line.split()[2]]
        assert rows == []
    else:
        assert hosts == []
        assert len(rows) == 1


def test_the_whole_config() -> None:
    tree = _parse()
    snmp = tree.snmp
    assert snmp is not None
    assert snmp.location == "fakeLocation"
    assert snmp.contact == "fakeContact"
    assert [h.address for h in snmp.trap_hosts] == [READ_HOST]
    assert snmp.community_of(snmp.trap_hosts[0]) == "fakeRo"
    rows = tree.dropped_tier3_sections
    # The host under ``snmp-server vrf`` is said by the row of the
    # stanza's header, as every unread line in column 0 is.
    assert any(r.startswith("snmp-server vrf") for r in rows)


def test_no_row_shows_a_value() -> None:
    rows = [r for r in _parse().dropped_tier3_sections if r.startswith("snmp-server")]
    assert rows
    for row in rows:
        for word in (*LEFT_OUT_HOSTS, *LEFT_OUT_COMMUNITIES, "fakeRo", "fakeUser", "fakeBlob"):
            assert word not in row


# --- the output, read as text ------------------------------------------------

#: An IOS XR host line as the renderer writes it, read by the test.
_XR_HOST = re.compile(
    r"^snmp-server host (\S+) traps version 2c (\S+) udp-port 162$", re.MULTILINE,
)
_XR_COMMUNITY = re.compile(r"^snmp-server community (\S+) (RO|RW)$", re.MULTILINE)


def test_an_iosxr_output_writes_what_was_read() -> None:
    out = get_codec("cisco_iosxr").render(_parse())
    assert _XR_HOST.findall(out) == [(READ_HOST, "fakeRo")]
    assert sorted(_XR_COMMUNITY.findall(out)) == sorted([
        (name, "RW" if rw else "RO")
        for _, state in COMMUNITY_LINES if state is not None
        for name, rw in [state]
    ])
    assert "snmp-server location fakeLocation" in out.splitlines()
    assert "snmp-server contact fakeContact" in out.splitlines()


def _naming(out: str, word: str) -> bool:
    return re.search(rf"(?<![\w.]){re.escape(word)}(?![\w.])", out) is not None


PUBLIC = sorted(list_public_codecs())

#: The targets that write no trap host at all.
WRITE_NO_HOST = frozenset({"cisco_iosxe"})


def _problems(target: str) -> list[str]:
    job = run_plan(get_codec("cisco_iosxr"), get_codec(target), _config())
    assert job.rendered is not None, job.error
    out = job.rendered
    found = [f"{w} is in the output" for w in (*LEFT_OUT_HOSTS, *LEFT_OUT_COMMUNITIES)
             if _naming(out, w)]
    if target not in WRITE_NO_HOST and not _naming(out, READ_HOST):
        found.append("the host that is read is not in the output")
    return found


@pytest.mark.parametrize("target", PUBLIC)
def test_onto_every_codec(target: str) -> None:
    assert _problems(target) == []


@pytest.mark.parametrize("source", ["cisco_iosxe_cli", "arista_eos", "cisco_nxos"])
def test_a_host_onto_iosxr_is_written_to_port_162(source: str) -> None:
    text = {
        "cisco_iosxe_cli": "hostname r1\nsnmp-server community fakeA RO\n"
                           "snmp-server host 192.0.2.111 version 2c fakeA\n",
        "arista_eos": "hostname r1\nsnmp-server community fakeA ro\n"
                      "snmp-server host 192.0.2.111 version 2c fakeA\n",
        "cisco_nxos": "hostname r1\nsnmp-server community fakeA group network-operator\n"
                      "snmp-server host 192.0.2.111 traps version 2c fakeA\n",
    }[source]
    job = run_plan(get_codec(source), get_codec("cisco_iosxr"), text)
    assert job.rendered is not None, job.error
    assert _XR_HOST.findall(job.rendered) == [("192.0.2.111", "fakeA")]
    back = get_codec("cisco_iosxr").parse(job.rendered)
    assert back.snmp is not None
    assert [h.address for h in back.snmp.trap_hosts] == ["192.0.2.111"]


def test_a_v3_host_onto_iosxr_is_a_comment() -> None:
    text = (
        "hostname r1\nsnmp-server group fakeGroup v3 priv\n"
        "snmp-server user fakeUser fakeGroup v3 auth sha fakeAuthPass priv aes 128 fakePrivPass\n"
        "snmp-server host 192.0.2.112 version 3 priv fakeUser\n"
    )
    job = run_plan(get_codec("cisco_iosxe_cli"), get_codec("cisco_iosxr"), text)
    assert job.rendered is not None, job.error
    host_lines = [ln for ln in job.rendered.splitlines() if "192.0.2.112" in ln]
    assert host_lines and all(ln.startswith("!") for ln in host_lines)


# --- each check, handed the parser with its rule taken out --------------------


def test_the_checks_fail_without_the_port_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def _any_port(words: list[str]):
        rest = [w for w in words[1:] if w.lower() not in ("clear",)]
        return host_line_trap_host(words[0], " ".join(rest)), ""

    monkeypatch.setattr(xr_snmp, "_host", _any_port)
    assert "192.0.2.102 is in the output" in _problems("arista_eos")


def test_the_checks_fail_without_the_community_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    def _every_community(communities, words):
        communities.state(words[1] if words[0].lower() in ("clear", "encrypted") else words[0], False)

    monkeypatch.setattr(xr_snmp, "_state_community", _every_community)
    found = _problems("juniper_junos")
    assert "fakeView is in the output" in found
    assert "fakeEncrypted is in the output" in found
