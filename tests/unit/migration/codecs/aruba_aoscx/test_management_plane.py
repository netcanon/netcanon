"""The AOS-CX domain, DNS resolvers and NTP servers are read and written.

Up to 0.7.7 the AOS-CX codec read none of them and wrote none: an
``ntp server``, an ``ip dns server-address`` and an ``ip dns
domain-name`` line were rows of what no reader takes, and a migration
onto AOS-CX lost every domain, resolver and time server, the matrix
saying so.  The forms are HPE's (the command reference pages cited in
``aruba_aoscx/management_plane.py``):

    ip dns domain-name <name> [vrf <name>]
    ip dns server-address <address> [vrf <name>]
    ntp server <address or name> [key N] [minpoll N] [maxpoll N]
        [burst | iburst] [prefer] [version N]
    ntp vrf <name>
    ntp enable

Every form, the outcome the tree has for it and the rows are typed here
by hand, and the output is read by a reader of the test's own (the
text), beside the parser.  Each check is handed the defect it is for.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration._said import said_while_rendering
from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.aruba_aoscx import management_plane as cx_plane
from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.aruba_aoscx import render as cx_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_CX = get_codec("aruba_aoscx")

HEAD = "hostname leaf1\n"

#: An interface, so that a job has something of its own to carry.
PORT = "interface 1/1/1\n    no shutdown\n    ip address 198.51.100.1/24\n"

PLANE = HEAD + (
    "ntp server 192.0.2.123 iburst\n"
    "ntp server time.example.org prefer\n"
    "ntp server 2001:db8::123\n"
    "ntp enable\n"
    "ip dns domain-name example.net\n"
    "ip dns server-address 192.0.2.53\n"
    "ip dns server-address 2001:db8::53\n"
)

#: What the tree holds for :data:`PLANE`, typed by hand.
PLANE_READ = {
    "domain": "example.net",
    "dns_servers": ["192.0.2.53", "2001:db8::53"],
    "ntp_servers": ["192.0.2.123", "time.example.org", "2001:db8::123"],
}

#: The rows a time server's options give, typed by hand: the tree holds
#: no key and no preference, and the job says how many servers had one.
KEY_ROW = (
    "ntp server: {n} server(s) authenticated with a key (key <n>): the tree has "
    "no form for a server's key; not translated"
)
PREFER_ROW = (
    "ntp server: {n} server(s) marked prefer: the tree has no form for a "
    "preferred server; not translated"
)

#: The rows of :data:`PLANE`.
PLANE_ROWS = [PREFER_ROW.format(n=1)]

_EMPTY = {"domain": None, "dns_servers": [], "ntp_servers": []}


def _plane(tree: CanonicalIntent) -> dict:
    return {
        "domain": tree.domain or None,
        "dns_servers": list(tree.dns_servers),
        "ntp_servers": list(tree.ntp_servers),
    }


def _check_read(text: str, expected: dict, rows: list[str]) -> None:
    """The tree of *text* holds *expected*, and its rows are *rows*;
    a row names no value of the plane."""
    tree = _CX.parse(text)
    assert _plane(tree) == {**_EMPTY, **expected}
    assert tree.dropped_tier3_sections == rows
    for row in tree.dropped_tier3_sections:
        assert not re.search(r"[0-9]+\.[0-9]+\.[0-9]+|example|::|mgmt", row), row


# ---------------------------------------------------------------------------
# What is read
# ---------------------------------------------------------------------------


def test_the_plane_is_read() -> None:
    _check_read(PLANE, PLANE_READ, PLANE_ROWS)


def test_the_check_fails_when_nothing_is_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cx_parse, "read_management_plane", lambda raw: cx_plane.Read())
    with pytest.raises(AssertionError):
        _check_read(PLANE, PLANE_READ, PLANE_ROWS)


#: ``ntp server`` lines, whether the tree holds the server, and the rows:
#: HPE's options in any order, each once, are read, a key and ``prefer``
#: said in a row; any other tail, a second burst, an option without its
#: number and a word that is no address and no host name are not read,
#: and keep their row.
NTP_TAILS = [
    (
        "ntp server 192.0.2.1 key 1 minpoll 4 maxpoll 6 iburst prefer version 4", True,
        [KEY_ROW.format(n=1), PREFER_ROW.format(n=1)],
    ),
    ("ntp server 192.0.2.1 version 3 burst", True, []),
    ("ntp server 192.0.2.1 iburst", True, []),
    ("NTP SERVER 192.0.2.1 PREFER", True, [PREFER_ROW.format(n=1)]),
    ("ntp server 192.0.2.1 key 7", True, [KEY_ROW.format(n=1)]),
    ("ntp server 192.0.2.1 burst iburst", False, ["ntp server"]),
    ("ntp server 192.0.2.1 prefer prefer", False, ["ntp server"]),
    ("ntp server 192.0.2.1 key", False, ["ntp server"]),
    ("ntp server 192.0.2.1 key one", False, ["ntp server"]),
    ("ntp server 192.0.2.1 vrf mgmt", False, ["ntp server"]),
    ("ntp server 192.0.2.1 bogus", False, ["ntp server"]),
    ("ntp server 1.2.3", False, ["ntp server"]),
    ("ntp server fe80::1%vlan10", False, ["ntp server"]),
    ("ntp server", False, ["ntp server"]),
]


@pytest.mark.parametrize(("line", "read", "rows"), NTP_TAILS, ids=[t[0] for t in NTP_TAILS])
def test_a_time_server_is_read_by_its_form(line: str, read: bool, rows: list[str]) -> None:
    text = HEAD + line + "\nntp enable\n"
    _check_read(text, {"ntp_servers": ["192.0.2.1"]} if read else {}, rows)


def test_servers_with_a_key_or_prefer_are_counted_once_each() -> None:
    text = HEAD + (
        "ntp server 192.0.2.1 key 1 prefer\n"
        "ntp server 192.0.2.2 key 2\n"
        "ntp server 192.0.2.2 key 2\n"
        "ntp server 192.0.2.3\n"
        "ntp enable\n"
    )
    _check_read(
        text, {"ntp_servers": ["192.0.2.1", "192.0.2.2", "192.0.2.3"]},
        [KEY_ROW.format(n=2), PREFER_ROW.format(n=1)],
    )


def test_the_check_fails_for_a_parser_that_says_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cx_plane, "_NOT_CARRIED", {})
    with pytest.raises(AssertionError):
        _check_read(HEAD + "ntp server 192.0.2.1 key 7\nntp enable\n",
                    {"ntp_servers": ["192.0.2.1"]}, [KEY_ROW.format(n=1)])


def test_a_time_server_of_a_client_that_is_not_enabled_is_left_out_and_said() -> None:
    """The client is disabled by default: with no ``ntp enable`` the
    servers are statements the switch holds and does not poll."""
    text = HEAD + "ntp server 192.0.2.1\nntp server 192.0.2.2 iburst\n"
    tree = _CX.parse(text)
    assert tree.ntp_servers == []
    [row] = tree.dropped_tier3_sections
    assert row.startswith("disabled: ntp server (") and row.endswith("; 2 statements)")
    assert is_left_out_row(row)


def test_a_time_server_of_a_client_in_another_vrf_is_left_out_and_counted() -> None:
    text = HEAD + "ntp server 192.0.2.1\nntp server 192.0.2.2\nntp enable\nntp vrf mgmt\n"
    _check_read(text, {}, [
        "ntp server: 2 server(s) reached in a VRF other than the global table "
        "(ntp vrf <name>): the tree has no form for a server's VRF; not translated",
    ])


def test_the_default_vrf_named_is_the_global_table() -> None:
    text = (
        HEAD + "ntp server 192.0.2.1\nntp vrf default\nntp enable\n"
        "ip dns server-address 192.0.2.53 vrf default\n"
        "ip dns domain-name example.net vrf default\n"
    )
    _check_read(text, {
        "ntp_servers": ["192.0.2.1"], "dns_servers": ["192.0.2.53"], "domain": "example.net",
    }, [])


def test_a_resolver_of_another_vrf_is_left_out_and_counted() -> None:
    text = (
        HEAD + "ip dns server-address 192.0.2.53\n"
        "ip dns server-address 192.0.2.54 vrf mgmt\n"
        "ip dns server-address 192.0.2.55 vrf mgmt\n"
    )
    _check_read(text, {"dns_servers": ["192.0.2.53"]}, [
        "ip dns server-address: 2 server(s) reached in a VRF other than the global "
        "table (ip dns server-address <address> vrf <name>): the tree has no form "
        "for a server's VRF; not translated",
    ])


@pytest.mark.parametrize("line", [
    "ip dns server-address ns.example.net",
    "ip dns server-address 192.0.2.53 vrf",
    "ip dns server-address 192.0.2.53 priority 1",
    "ip dns domain-name example.net vrf mgmt",
    "ip dns domain-name example.net extra",
    "ip dns domain-name exa_mple.net",
    "ip dns host h1 192.0.2.9",
])
def test_a_dns_line_of_another_form_is_not_read_and_keeps_its_row(line: str) -> None:
    _check_read(HEAD + line + "\n", {}, ["ip dns"])


def test_a_domain_a_domain_list_overrides_is_not_read() -> None:
    """HPE: with a domain list, the domain name is ignored."""
    text = HEAD + "ip dns domain-name example.net\nip dns domain-list example.org\n"
    _check_read(text, {}, ["ip dns"])
    elsewhere = HEAD + "ip dns domain-name example.net\nip dns domain-list example.org vrf mgmt\n"
    _check_read(elsewhere, {"domain": "example.net"}, ["ip dns"])


def test_of_two_domains_the_last_is_kept() -> None:
    text = HEAD + "ip dns domain-name example.net\nip dns domain-name example.com\n"
    _check_read(text, {"domain": "example.com"}, [])


def test_a_server_named_twice_is_one_server() -> None:
    text = HEAD + (
        "ntp server 192.0.2.1\nntp server 192.0.2.1 prefer\nntp enable\n"
        "ip dns server-address 192.0.2.53\nip dns server-address 192.0.2.53\n"
    )
    _check_read(
        text, {"ntp_servers": ["192.0.2.1"], "dns_servers": ["192.0.2.53"]},
        [PREFER_ROW.format(n=1)],
    )


def test_an_indented_line_is_not_read() -> None:
    text = HEAD + "vrf blue\n    ntp server 192.0.2.1\n    ntp enable\n"
    assert _CX.parse(text).ntp_servers == []


# ---------------------------------------------------------------------------
# What is written
# ---------------------------------------------------------------------------

_WRITTEN = re.compile(
    r"^(?:ip dns domain-name (?P<domain>\S+)"
    r"|ip dns server-address (?P<dns>\S+)"
    r"|ntp server (?P<ntp>\S+)"
    r"|(?P<enable>ntp enable))$",
    re.MULTILINE,
)


def _written(text: str) -> dict:
    """The plane an AOS-CX output states, read from its text: a time
    server only where the client is enabled (HPE: disabled by default)."""
    found: dict = {"domain": None, "dns_servers": [], "ntp_servers": []}
    enabled = False
    for m in _WRITTEN.finditer(text):
        if m["domain"]:
            found["domain"] = m["domain"]
        elif m["dns"]:
            found["dns_servers"].append(m["dns"])
        elif m["ntp"]:
            found["ntp_servers"].append(m["ntp"])
        else:
            enabled = True
    if not enabled:
        found["ntp_servers"] = []
    assert not re.search(r"^ntp vrf|^ip dns .* vrf ", text, re.MULTILINE), text
    return found


def _check_written(tree: CanonicalIntent) -> None:
    out = _CX.render(tree)
    assert _written(out) == _plane(tree)
    assert _plane(_CX.parse(out)) == _plane(tree)


def test_a_round_trip_keeps_the_plane() -> None:
    tree = _CX.parse(PLANE + PORT)
    assert _plane(tree) == PLANE_READ
    _check_written(tree)


def test_the_check_fails_when_nothing_is_written(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cx_render, "management_lines", lambda *args: [])
    with pytest.raises(AssertionError):
        _check_written(_CX.parse(PLANE))


def test_the_check_fails_for_servers_with_no_client(monkeypatch: pytest.MonkeyPatch) -> None:
    real = cx_plane.management_lines

    def no_enable(*args):
        return [line for line in real(*args) if line != "ntp enable"]

    monkeypatch.setattr(cx_render, "management_lines", no_enable)
    with pytest.raises(AssertionError):
        _check_written(_CX.parse(PLANE))


def test_the_plane_sits_after_snmp_and_before_the_vrfs() -> None:
    out = _CX.render(_CX.parse(
        PLANE + "snmp-server vrf default\nsnmp-server community fakeCommunity\nvrf blue\n"
        + PORT,
    )).splitlines()
    plane = [n for n, line in enumerate(out) if _WRITTEN.match(line)]
    assert plane == list(range(plane[0], plane[0] + len(plane)))
    snmp = max(n for n, line in enumerate(out) if line.startswith("snmp-server "))
    vrf = out.index("vrf blue")
    assert snmp < plane[0] and plane[-1] < vrf


#: Sources in their own grammar, typed by hand, each stating the plane
#: of :data:`FROM_ELSEWHERE`.
SOURCES = {
    "juniper_junos": (
        "set system host-name r1\n"
        "set system domain-name example.net\n"
        "set system name-server 192.0.2.53\n"
        "set system ntp server 192.0.2.123\n"
    ),
    "cisco_nxos": (
        "hostname n1\n"
        "ip domain-name example.net\n"
        "ip name-server 192.0.2.53\n"
        "ntp server 192.0.2.123\n"
    ),
    "arista_eos": (
        "hostname a1\n"
        "dns domain example.net\n"
        "ip name-server 192.0.2.53\n"
        "ntp server 192.0.2.123\n"
    ),
}
FROM_ELSEWHERE = {
    "domain": "example.net",
    "dns_servers": ["192.0.2.53"],
    "ntp_servers": ["192.0.2.123"],
}


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_another_platforms_plane_reaches_the_output(source: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), _CX, SOURCES[source], port_rename_map={},
    )
    assert job.rendered, job.error
    assert _written(job.rendered) == FROM_ELSEWHERE


#: A tree with more than AOS-CX is given: seven resolvers, one of them
#: a name, and ten time servers, one of them the unspecified address.
LEFT_OUT = CanonicalIntent(
    hostname="x1",
    dns_servers=[f"198.51.100.{n}" for n in range(1, 7)] + ["ns.example.net", "198.51.100.7"],
    ntp_servers=[f"203.0.113.{n}" for n in range(1, 9)] + ["::", "203.0.113.9"],
)

#: What AOS-CX is given of :data:`LEFT_OUT`: the first six resolvers
#: that are addresses and the first eight time servers it takes.
LEFT_OUT_WRITTEN = {
    "domain": None,
    "dns_servers": [f"198.51.100.{n}" for n in range(1, 7)],
    "ntp_servers": [f"203.0.113.{n}" for n in range(1, 9)],
}


def _check_left_out(tree: CanonicalIntent) -> None:
    """What AOS-CX is not given is not in the output, a review line
    stands for each, and each is said as the job's warning."""
    with said_while_rendering() as said:
        out = _CX.render(tree)
    assert _written(out) == LEFT_OUT_WRITTEN
    reviews = [line for line in out.splitlines() if line.startswith("! review: ")]
    assert len(reviews) == 4, reviews
    assert len(said) == 4, said
    for value in ("ns.example.net", "198.51.100.7", "::", "203.0.113.9"):
        assert value not in out, value


def test_what_aoscx_cannot_be_given_is_left_out_and_said() -> None:
    _check_left_out(LEFT_OUT)


def test_the_check_fails_for_a_renderer_that_writes_every_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cx_plane, "MOST_RESOLVERS", 100)
    with pytest.raises(AssertionError):
        _check_left_out(LEFT_OUT)


def test_the_check_fails_for_a_renderer_that_writes_every_time_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cx_plane, "MOST_TIME_SERVERS", 100)
    with pytest.raises(AssertionError):
        _check_left_out(LEFT_OUT)


def test_a_job_whose_target_is_not_given_a_resolver_is_partial() -> None:
    """A seventh resolver is a record AOS-CX leaves out: the job says so."""
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), _CX,
        "hostname a1\n" + "".join(f"ip name-server 198.51.100.{n}\n" for n in range(1, 8)),
        port_rename_map={},
    )
    assert job.status == "partial"
    assert job.error.startswith("The target left out 1 record(s)")
    assert any("after the sixth" in w for w in job.warnings)


# ---------------------------------------------------------------------------
# Onto every target
# ---------------------------------------------------------------------------

_PATHS = {
    "/system/domain": ["example.net"],
    "/system/dns-server": ["192.0.2.53", "2001:db8::53"],
    "/system/ntp-server": ["192.0.2.123", "time.example.org", "2001:db8::123"],
}

#: Values of a supported path that a target cannot be given, which it
#: leaves out and says: AOS-S takes a time server by its address, never
#: by a name.  Compared for equality with what is measured.
_SAID_NOT_TAKEN = {
    "aruba_aoss": {("/system/ntp-server", "time.example.org")},
}


@pytest.mark.parametrize("target", list_public_codecs())
def test_what_a_target_says_it_takes_is_in_its_output(target: str) -> None:
    """From AOS-CX onto every public codec, each value of a path the
    target's matrix calls supported is in the output's text, or is one
    the target says it cannot be given."""
    codec = get_codec(target)
    job = run_plan_with_checked_names(_CX, codec, PLANE + PORT, port_rename_map={})
    assert job.rendered, job.error
    missing = {
        (path, value)
        for path, values in _PATHS.items()
        if codec.capabilities.classify(path) == "supported"
        for value in values
        if value not in job.rendered
    }
    said = _SAID_NOT_TAKEN.get(target, set())
    assert missing == said, target
    if said:
        assert job.status == "partial", job.status
