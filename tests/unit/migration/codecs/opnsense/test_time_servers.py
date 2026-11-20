"""OPNsense ``<system><timeservers>``: the time servers ntpd polls.

OPNsense keeps its time servers in one setting, joined by one space
(``src/www/services_ntpd.php``: ``implode(' ', ...)``), and writes each
word into ntpd's configuration as ``server`` or ``pool``
(``src/etc/inc/plugins.inc.d/ntpd.inc``: ``explode(' ', ...)``); the
options under ``<ntpd>`` are lists of the servers they are for, matched
by their exact text.  The parser read none of it and the renderer wrote
none: the servers of every committed OPNsense input that states any
were in no output, no row said so, and a time server of any other
source was dropped onto OPNsense.

Each form below is typed by hand with the servers and rows it makes.
The output of every committed input onto OPNsense is read twice, with
OPNsense's parser and as text by a reader of the test's own, and the
servers of an OPNsense source are read back from every target.
"""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path

import pytest

from netcanon.migration._said import said_while_rendering
from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_OPN = get_codec("opnsense")
_PUBLIC = list_public_codecs()
_REAL = Path(__file__).resolve().parents[4] / "fixtures" / "real"
_NOT_A_CAPTURE = {".md", ".json", ".yaml", ".yml", ".py"}

_HERE = "<system><timeservers>: "


def _unread(n: int) -> str:
    return (
        f"{_HERE}{n} word(s) that are neither an address another device can be "
        f"given nor a host name; not translated"
    )


def _noselect(n: int) -> str:
    return (
        f"{_HERE}{n} server(s) marked noselect in <ntpd>, which the source polls "
        f"and takes no time from: the tree has no form for such a server; not "
        f"translated"
    )


def _prefer(n: int) -> str:
    return (
        f"{_HERE}{n} server(s) marked prefer in <ntpd>: the tree has no form for "
        f"a preferred server; not translated"
    )


def _pool(n: int) -> str:
    return (
        f"{_HERE}{n} server(s) the source runs as a pool (named in <ntpd><ispool>, "
        f"or a name under pool.ntp.org), many servers to a name: the tree has no "
        f"form for a pool, and each is translated as one server of that name"
    )


def _settings(named: str) -> str:
    return f"<ntpd>: the NTP service's own settings ({named}); not translated"


T1, T2 = "time1.example.net", "time2.example.net"
P0, P1 = "0.opnsense.pool.ntp.org", "1.opnsense.pool.ntp.org"
IP = "192.0.2.123"

#: (the text of ``<timeservers>``, or ``None`` for no element; the
#: children of ``<ntpd>``, or ``None`` for no element; the servers of
#: the tree; its rows).
FORMS = [
    (f"{IP} {T1}", None, [IP, T1], []),
    (f"{P0} {P1}", None, [P0, P1], [_pool(2)]),
    (f"{T1} {T2}", f"<ispool>{T2}</ispool>", [T1, T2], [_pool(1)]),
    (f"{P0}", f"<ispool>{P0}</ispool>", [P0], [_pool(1)]),
    (f"{T1} {T2}", f"<prefer>{T1}</prefer>", [T1, T2], [_prefer(1)]),
    (f"{T1} {T2}", f"<noselect>{T2}</noselect>", [T1], [_noselect(1)]),
    # A server left out is not also said to be preferred.
    (f"{T1} {T2}", f"<noselect>{T1}</noselect><prefer>{T1}</prefer>", [T2], [_noselect(1)]),
    # ``iburst`` is a way of polling, which the tree does not hold.
    (T1, f"<iburst>{T1}</iburst>", [T1], []),
    # An option is matched to a server by its exact text.
    (T1, "<prefer>TIME1.example.net</prefer>", [T1], []),
    (f"{T1}  {IP}", None, [T1, IP], []),
    (f"{T1} {T1}", None, [T1], []),
    (f"bad_name fe80::1%em0 0.0.0.0 1.2.3 {T1}", None, [T1], [_unread(4)]),
    ("", None, [], []),
    (None, f"<prefer>{T1}</prefer>", [], []),
    (
        T1, "<interface>lan,opt1</interface><orphan>12</orphan><statsgraph/>",
        [T1], [_settings("<interface>, <orphan>")],
    ),
    (
        T1, "".join(f"<s{n}>1</s{n}>" for n in range(6)),
        [T1], [_settings("<s0>, <s1>, <s2>, <s3>, and 2 more")],
    ),
    (
        f"{T2} {P0} {IP}",
        f"<prefer>{P0}</prefer><noselect>{IP}</noselect><orphan>9</orphan>",
        [T2, P0], [_noselect(1), _prefer(1), _pool(1), _settings("<orphan>")],
    ),
]


def _document(servers: str | None, ntpd: str | None) -> str:
    system = "<hostname>fw</hostname>" + (
        "" if servers is None else f"<timeservers>{servers}</timeservers>"
    )
    return (
        f"<opnsense><system>{system}</system>"
        + ("" if ntpd is None else f"<ntpd>{ntpd}</ntpd>")
        + "</opnsense>"
    )


def _check(servers: str | None, ntpd: str | None, expected: list[str], rows: list[str]) -> None:
    tree = _OPN.parse(_document(servers, ntpd))
    assert tree.ntp_servers == expected
    assert tree.dropped_tier3_sections == rows


@pytest.mark.parametrize(
    ("servers", "ntpd", "expected", "rows"), FORMS,
    ids=[f"{f[0]!r}-{f[1]!r}"[:70] for f in FORMS],
)
def test_each_form_makes_the_servers_and_rows_typed_beside_it(
    servers, ntpd, expected, rows,
) -> None:
    _check(servers, ntpd, expected, rows)


# ---------------------------------------------------------------------------
# The renderer
# ---------------------------------------------------------------------------


def test_the_renderer_writes_the_servers_joined_by_one_space() -> None:
    out = _OPN.render(CanonicalIntent(hostname="fw", ntp_servers=[IP, T1, P0]))
    assert f"<timeservers>{IP} {T1} {P0}</timeservers>" in out
    assert _OPN.parse(out).ntp_servers == [IP, T1, P0]


def test_no_element_where_there_is_no_server() -> None:
    assert "timeservers" not in _OPN.render(CanonicalIntent(hostname="fw"))


def test_a_server_opnsense_cannot_be_given_is_a_review_line_and_a_warning() -> None:
    """A server with a space would be cut in two by ``explode``, and
    ntpd takes no unspecified or scoped address: each is left out under
    a review comment that the job's warnings say."""
    with said_while_rendering() as said:
        out = _OPN.render(CanonicalIntent(
            hostname="fw", ntp_servers=["time 1", "0.0.0.0", "fe80::1%em0", T1],
        ))
    lines = [line for line in out.splitlines() if "review:" in line]
    assert len(lines) == 3
    assert all("a time server of the source is not written" in line for line in lines)
    assert said == [
        "Review: a time server of the source is not written: it is no address or "
        "host name OPNsense can be given there.",
    ] * 3
    assert f"<timeservers>{T1}</timeservers>" in out
    assert _OPN.parse(out).ntp_servers == [T1]


# ---------------------------------------------------------------------------
# Every committed input onto OPNsense, read twice
# ---------------------------------------------------------------------------


_A_NAME = re.compile(r"(?=[^ ]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9.-]{0,252}")


def _opnsense_takes(server: str) -> bool:
    """What OPNsense is given as a time server, by the test's own
    reading: an address with no scope that is not the unspecified one,
    or a word of ASCII letters, digits, ``-`` and ``.`` that begins with
    a letter or a digit and holds a letter."""
    try:
        address = ipaddress.ip_address(server)
    except ValueError:
        return bool(_A_NAME.fullmatch(server))
    return "%" not in server and not address.is_unspecified


_ELEMENT = re.compile(r"<timeservers>([^<]*)</timeservers>")


def _inputs() -> list[tuple[str, Path]]:
    """(codec, path) for every committed capture of a public codec, its
    folder named as ``fixture_dirs`` maps it (``cisco_iosxe`` holds the
    CLI captures, and its ``.xml`` files are NETCONF)."""
    found = []
    for folder in sorted(p for p in _REAL.iterdir() if p.is_dir()):
        for path in sorted(p for p in folder.rglob("*") if p.is_file()):
            if path.suffix.lower() in _NOT_A_CAPTURE:
                continue
            codec = DIR_TO_CODEC_NAME.get(folder.name, folder.name)
            if folder.name == "cisco_iosxe" and path.suffix.lower() == ".xml":
                codec = "cisco_iosxe"
            if codec in _PUBLIC:
                found.append((codec, path))
    return found


def _onto_opnsense(codec: str, path: Path) -> int:
    """How many time servers the input's tree holds that OPNsense is
    given; asserts that the output holds those, in order, read with
    OPNsense's parser and as text."""
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = get_codec(codec).parse(text)
    except ParseError:
        return 0
    expected = [server for server in dict.fromkeys(tree.ntp_servers) if _opnsense_takes(server)]
    job = run_plan_with_checked_names(get_codec(codec), _OPN, text, port_rename_map={})
    assert job.rendered, (path.name, job.error)
    assert _OPN.parse(job.rendered).ntp_servers == expected, path.name
    written = [word for found in _ELEMENT.findall(job.rendered) for word in found.split(" ")]
    assert written == expected, path.name
    return len(expected)


def test_every_committed_input_onto_opnsense_keeps_its_time_servers() -> None:
    servers = sum(_onto_opnsense(codec, path) for codec, path in _inputs())
    # A sweep that finds no server passes every line above.
    assert servers > 0


def test_the_check_fails_for_a_renderer_that_writes_no_server(monkeypatch) -> None:
    from netcanon.migration.codecs.opnsense import render

    with_servers = [
        (codec, path) for codec, path in _inputs() if codec == "vyos"
        and get_codec(codec).parse(path.read_text(encoding="utf-8")).ntp_servers
    ]
    assert with_servers
    monkeypatch.setattr(render, "write_time_servers", lambda sys_el, servers: None)
    with pytest.raises(AssertionError):
        _onto_opnsense(*with_servers[0])


def test_the_check_fails_for_a_parser_that_reads_no_server(monkeypatch) -> None:
    from netcanon.migration.codecs.opnsense import parse
    from netcanon.migration.codecs.opnsense.time_servers import Read

    monkeypatch.setattr(parse, "read_time_servers", lambda root: Read())
    with pytest.raises(AssertionError):
        _check(*FORMS[0])


# ---------------------------------------------------------------------------
# An OPNsense source onto every target
# ---------------------------------------------------------------------------


#: Public codecs that render no time server (declared in the matrix),
#: and those that take one by its address only, typed by hand.
_NO_NTP = {"cisco_iosxe"}
_ADDRESS_ONLY = {"aruba_aoss"}


@pytest.mark.parametrize("target", _PUBLIC)
def test_the_servers_of_an_opnsense_source_reach_every_target(target: str) -> None:
    job = run_plan_with_checked_names(
        _OPN, get_codec(target), _document(f"{IP} {T1}", None), port_rename_map={},
    )
    assert job.rendered, job.error
    expected = (
        [] if target in _NO_NTP else [IP] if target in _ADDRESS_ONLY else [IP, T1]
    )
    assert get_codec(target).parse(job.rendered).ntp_servers == expected
    for server in expected:
        assert re.search(rf"(?<![\w.-]){re.escape(server)}(?![\w.-])", job.rendered)
