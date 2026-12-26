"""A FortiOS SNMPv3 user printed with its default protocols is read with them.

FortiOS ``show`` leaves out a setting at its default, and the defaults of
a ``config system snmp user`` entry are ``auth-proto sha`` and
``priv-proto aes`` (AES-128), at ``security-level no-auth-no-priv``
(Fortinet, FortiOS CLI reference, ``config system snmp user``).  Up to
0.8.2 the parser took a user's protocols only from the lines that print
them, so an ``auth-priv`` user of SHA and AES, as the device prints it,
was read with neither, and every target wrote it as a user with no
authentication and no privacy, its keys dropped.

The parser (``parse._protocols_by_default``) fills in a default where the
user's level uses the protocol and the entry holds its key.  Every form
below is typed by hand, with the protocols it states.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs

pytestmark = pytest.mark.unit

HOST = "192.0.2.40"


def _text(*settings: str) -> str:
    """A FortiOS text with one SNMPv3 user whose entry states *settings*."""
    return "\n".join([
        "config system global",
        '    set hostname "r1"',
        "end",
        "config system snmp sysinfo", "    set status enable", "end",
        "config system snmp user",
        '    edit "fakeV3User"',
        *(f"        set {s}" for s in settings),
        "    next",
        "end",
    ]) + "\n"


AUTH_KEY = "auth-pwd ENC fakeEncodedAuth=="
PRIV_KEY = "priv-pwd ENC fakeEncodedPriv=="

#: Each entry, and the ``(auth_protocol, priv_protocol)`` it states.
FORMS = {
    "auth-priv, as the device prints the defaults": (
        _text("security-level auth-priv", AUTH_KEY, PRIV_KEY),
        ("sha", "aes128"),
    ),
    "auth-priv, the authentication protocol printed": (
        _text("security-level auth-priv", "auth-proto sha256", AUTH_KEY, PRIV_KEY),
        ("sha256", "aes128"),
    ),
    "auth-priv, the privacy protocol printed": (
        _text("security-level auth-priv", AUTH_KEY, "priv-proto aes256", PRIV_KEY),
        ("sha", "aes256"),
    ),
    "auth-priv, both printed": (
        _text(
            "security-level auth-priv", "auth-proto sha512", AUTH_KEY,
            "priv-proto des", PRIV_KEY,
        ),
        ("sha512", "des"),
    ),
    "auth-no-priv, as the device prints the default": (
        _text("security-level auth-no-priv", AUTH_KEY),
        ("sha", ""),
    ),
    # The level uses no privacy: a privacy key beside it is not used.
    "auth-no-priv, with a privacy key": (
        _text("security-level auth-no-priv", AUTH_KEY, PRIV_KEY),
        ("sha", ""),
    ),
    # No security-level printed: no-auth-no-priv, the default.
    "no level printed": (_text(AUTH_KEY, PRIV_KEY), ("", "")),
    "no-auth-no-priv": (_text("security-level no-auth-no-priv"), ("", "")),
    # A level that names a key the entry does not hold is read as before.
    "auth-priv, no key": (_text("security-level auth-priv"), ("", "")),
    "auth-priv, a privacy key alone": (_text("security-level auth-priv", PRIV_KEY), ("", "")),
    "auth-priv, no privacy key": (_text("security-level auth-priv", AUTH_KEY), ("sha", "")),
}


def _protocols(text: str) -> tuple[str, str]:
    tree = get_codec("fortigate_cli").parse(text)
    assert tree.snmp is not None
    (user,) = tree.snmp.v3_users
    return user.auth_protocol, user.priv_protocol


@pytest.mark.parametrize("case", sorted(FORMS))
def test_each_form_states_its_protocols(case: str) -> None:
    text, want = FORMS[case]
    assert _protocols(text) == want


@pytest.mark.parametrize("case", sorted(FORMS))
def test_the_renderer_writes_what_the_parser_read(case: str) -> None:
    codec = get_codec("fortigate_cli")
    text, want = FORMS[case]
    assert _protocols(codec.render(codec.parse(text))) == want


def _public_codecs() -> list[str]:
    return sorted(getattr(c, "name", c) for c in list_public_codecs())


@pytest.mark.parametrize("target", _public_codecs())
def test_no_target_writes_the_user_with_no_authentication(target: str) -> None:
    """A FortiOS key is encrypted under the source device, so another
    vendor refuses the user in a review line, and FortiOS writes it at
    its own level.  Up to 0.8.2 FortiOS wrote it at ``no-auth-no-priv``:
    a user in force with no authentication.  Read back with the
    target's parser, and a bare Cisco ``snmp-server user <name>`` line
    as text (the NX-OS parser reads no such line)."""
    text, _ = FORMS["auth-priv, as the device prints the defaults"]
    out = get_codec(target).render(get_codec("fortigate_cli").parse(text))
    back = get_codec(target).parse(out).snmp
    users = [u for u in (back.v3_users if back else []) if u.name == "fakeV3User"]
    assert all(u.auth_protocol for u in users), users
    assert "snmp-server user fakeV3User" not in [ln.strip() for ln in out.splitlines()]


def test_fortios_writes_the_users_level_and_protocols() -> None:
    codec = get_codec("fortigate_cli")
    text, _ = FORMS["auth-priv, as the device prints the defaults"]
    out = [ln.strip() for ln in codec.render(codec.parse(text)).splitlines()]
    assert "set security-level auth-priv" in out
    assert "set auth-proto sha" in out
    assert "set priv-proto aes" in out
    assert "set auth-pwd ENC fakeEncodedAuth==" in out


def test_the_users_hosts_are_written_at_its_level() -> None:
    """The user's ``notify-hosts`` are read at its level, ``priv``; with
    the user read at that level too they are written beside it, not as
    comment lines (up to 0.8.2 a FortiOS-to-FortiOS job wrote the user
    at ``no-auth-no-priv`` and its hosts as review lines)."""
    codec = get_codec("fortigate_cli")
    text = _text("security-level auth-priv", AUTH_KEY, PRIV_KEY, f"notify-hosts {HOST}")
    out = codec.render(codec.parse(text))
    assert f"set notify-hosts {HOST}" in out
    assert " review: " not in out
    assert "set security-level auth-priv" in out


def test_a_reader_that_fills_in_nothing_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    """The checks above, handed a parser that fills in no default, fail:
    the user is read with no protocol, and FortiOS writes it with no
    authentication."""
    from netcanon.migration.codecs.fortigate_cli import parse

    monkeypatch.setattr(
        parse, "_protocols_by_default",
        lambda settings, auth, priv, has_auth, has_priv: (auth, priv),
    )
    text, want = FORMS["auth-priv, as the device prints the defaults"]
    assert _protocols(text) != want
    with pytest.raises(AssertionError):
        test_no_target_writes_the_user_with_no_authentication("fortigate_cli")
