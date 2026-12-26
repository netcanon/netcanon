"""A FortiOS SNMPv3 user's ``notify-hosts`` are read where FortiOS sends them traps as the tree holds a host.

FortiOS has no SNMPv3 trap host of its own: a user entry of ``config
system snmp user`` names the managers it sends notifications to, ``set
notify-hosts`` (IPv4) and ``set notify-hosts6`` (IPv6), and sends them
at the user's ``security-level`` (``no-auth-no-priv`` by default), to
port ``trap-rport`` (162 by default), while ``trap-status`` and the
user's ``status`` are ``enable`` (the defaults) -- Fortinet, FortiOS CLI
reference, ``config system snmp user``.  Fortinet's Ansible collection,
generated from the FortiOS schema, types ``notify_hosts`` as a list.
Up to 0.8.2 the parser read no ``notify-hosts`` and gave no row for it:
such a host was in no output with nothing said.

The parser (``snmp_notify.read_notify_hosts``) reads each IPv4 address
as a host sent as the user at its level where FortiOS sends it traps on
port 162; the others are counted in a row, and so is each IPv6 host.
Every form below is typed by hand, with what it states.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.fortigate_cli import snmp_notify
from netcanon.migration.codecs.registry import get_codec

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"
ROW = "config system snmp user / notify-hosts:"
ROW6 = "config system snmp user / notify-hosts6:"


def _text(*settings: str) -> str:
    """A FortiOS text with one SNMPv3 user whose entry states *settings*,
    beside its keys."""
    return "\n".join([
        "config system global",
        '    set hostname "r1"',
        "end",
        "config system snmp sysinfo", "    set status enable", "end",
        "config system snmp user",
        '    edit "fakeV3User"',
        *(f"        set {s}" for s in settings),
        "        set auth-proto sha",
        '        set auth-pwd "fakeAuthPass"',
        "        set priv-proto aes",
        '        set priv-pwd "fakePrivPass"',
        "    next",
        "end",
    ]) + "\n"


def _read(text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    """The hosts *text* gives, and the rows of the parse that name
    ``notify-hosts``."""
    tree = get_codec("fortigate_cli").parse(text)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (tree.snmp.trap_hosts if tree.snmp else [])
    ]
    rows = [r for r in tree.dropped_tier3_sections if "notify-hosts" in r]
    return hosts, rows


#: Entries whose hosts are read, and what each states.
READ = {
    "one host at auth-priv": (
        _text("security-level auth-priv", f"notify-hosts {HOST}"),
        [(HOST, "fakeV3User", "priv")],
    ),
    "at auth-no-priv": (
        _text("security-level auth-no-priv", f"notify-hosts {HOST}"),
        [(HOST, "fakeV3User", "auth")],
    ),
    "no security-level (the default is no-auth-no-priv)": (
        _text(f"notify-hosts {HOST}"),
        [(HOST, "fakeV3User", "noauth")],
    ),
    "two hosts, in the order printed": (
        _text("security-level auth-priv", f"notify-hosts 192.0.2.41 {HOST}"),
        [("192.0.2.41", "fakeV3User", "priv"), (HOST, "fakeV3User", "priv")],
    ),
    "two hosts in one quoted value": (
        _text("security-level auth-priv", f'notify-hosts "192.0.2.41 {HOST}"'),
        [("192.0.2.41", "fakeV3User", "priv"), (HOST, "fakeV3User", "priv")],
    ),
    "an address twice is one host": (
        _text("security-level auth-priv", f"notify-hosts {HOST} {HOST}"),
        [(HOST, "fakeV3User", "priv")],
    ),
    "the defaults stated": (
        _text(
            "security-level auth-priv", "status enable", "trap-status enable",
            "trap-rport 162", f"notify-hosts {HOST}",
        ),
        [(HOST, "fakeV3User", "priv")],
    ),
    # The device's own routing picks the interface: "automatically", or
    # "by SD-WAN or policy routing rules" (Fortinet, FortiOS 7.6.4 CLI
    # reference); VRF 0 is the default.
    "the interface chosen by routing": (
        _text("security-level auth-priv", "interface-select-method auto",
              "vrf-select 0", f"notify-hosts {HOST}"),
        [(HOST, "fakeV3User", "priv")],
    ),
    "the interface chosen by SD-WAN": (
        _text("security-level auth-priv", "interface-select-method sdwan",
              f"notify-hosts {HOST}"),
        [(HOST, "fakeV3User", "priv")],
    ),
}


@pytest.mark.parametrize("case", sorted(READ))
def test_a_host_fortios_sends_traps_to_on_port_162_is_read(case: str) -> None:
    text, hosts = READ[case]
    assert _read(text) == (hosts, [])


#: Entries whose hosts are not read, each a row and no host.
NOT_READ = {
    "traps off": _text("security-level auth-priv", "trap-status disable", f"notify-hosts {HOST}"),
    "another port": _text("security-level auth-priv", "trap-rport 1162", f"notify-hosts {HOST}"),
    "the user disabled": _text("security-level auth-priv", "status disable", f"notify-hosts {HOST}"),
    "a level FortiOS does not name": _text("security-level fake-level", f"notify-hosts {HOST}"),
    "not an address": _text("security-level auth-priv", "notify-hosts nms.example.net"),
    "no address at all": _text("security-level auth-priv", "notify-hosts 0.0.0.0"),
    # Where the tree holds no interface and no VRF (FortiOS 7.6, 7.6.1).
    "an interface stated": _text(
        "security-level auth-priv", "interface-select-method specify",
        'interface "port2"', f"notify-hosts {HOST}",
    ),
    "a VRF stated": _text("security-level auth-priv", "vrf-select 3", f"notify-hosts {HOST}"),
}


@pytest.mark.parametrize("case", sorted(NOT_READ))
def test_a_host_sent_otherwise_is_a_row(case: str) -> None:
    hosts, rows = _read(NOT_READ[case])
    assert hosts == []
    assert len(rows) == 1 and rows[0].startswith(f"{ROW} 1 host(s) ")


def test_an_ipv6_host_is_a_row_beside_the_ipv4_host_read() -> None:
    hosts, rows = _read(_text(
        "security-level auth-priv", f"notify-hosts {HOST}",
        "notify-hosts6 2001:db8::40 2001:db8::41",
    ))
    assert hosts == [(HOST, "fakeV3User", "priv")]
    assert len(rows) == 1 and rows[0].startswith(f"{ROW6} 2 IPv6 host(s) ")


def test_a_user_with_no_hosts_gives_no_host_and_no_row() -> None:
    assert _read(_text("security-level auth-priv")) == ([], [])


def test_the_user_is_read_as_before() -> None:
    tree = get_codec("fortigate_cli").parse(
        _text("security-level auth-priv", f"notify-hosts {HOST}"),
    )
    assert tree.snmp is not None
    assert [
        (u.name, u.auth_protocol, u.auth_passphrase, u.priv_protocol, u.priv_passphrase)
        for u in tree.snmp.v3_users
    ] == [("fakeV3User", "sha", "fakeAuthPass", "aes128", "fakePrivPass")]


def test_what_the_renderer_writes_is_read_back() -> None:
    codec = get_codec("fortigate_cli")
    text = _text("security-level auth-priv", f"notify-hosts 192.0.2.41 {HOST}")
    out = codec.render(codec.parse(text))
    assert _read(out) == _read(text)


def test_a_reader_that_reads_nothing_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    """The check above, handed a reader that reads no host, fails."""
    from netcanon.migration.codecs.fortigate_cli import parse

    monkeypatch.setattr(parse, "read_notify_hosts", lambda user, settings: ([], 0, 0))
    text, hosts = READ["one host at auth-priv"]
    assert _read(text) != (hosts, [])
    assert snmp_notify.read_notify_hosts is not parse.read_notify_hosts
