"""
FortiGate CLI SNMP render coverage.

The codec consumes ``CanonicalSNMP`` (community / location / contact /
trap_hosts / v3_users) and emits the FortiOS ``config system snmp
sysinfo`` + ``config system snmp community`` + ``config system snmp
user`` blocks.  These tests pin the wire forms from the FortiOS 7.x
CLI reference:

* https://docs.fortinet.com/document/fortigate/7.6.4/cli-reference/111967164/config-system-snmp-community
* https://docs.fortinet.com/document/fortigate/7.6.6/cli-reference/292257317/config-system-snmp-user

Coverage includes the cross-vendor cascade (juniper_junos source ->
fortigate_cli target round-trip via the canonical tree) since that is
the path Phase 4b flagged for SNMP fidelity audits.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.fortigate_cli import FortiGateCLICodec
from netcanon.migration.codecs.fortigate_cli.parse import parse_intent
from netcanon.migration.codecs.fortigate_cli.render import render_intent
from netcanon.migration.codecs.juniper_junos.parse import (
    parse_intent as junos_parse,
)

pytestmark = pytest.mark.unit

def test_fortigate_renders_snmp_community() -> None:
    intent = CanonicalIntent()
    intent.snmp = CanonicalSNMP(communities=[CanonicalSNMPCommunity(community="public")])
    out = render_intent(intent)

    assert "config system snmp community" in out
    assert "    edit 1" in out
    assert '        set name "public"' in out


def test_fortigate_renders_snmp_location_contact() -> None:
    intent = CanonicalIntent()
    intent.snmp = CanonicalSNMP(
        location="Synthetic Lab Rack 7",
        contact="noc@example.net",
    )
    out = render_intent(intent)

    # sysinfo carries location + contact.
    assert "config system snmp sysinfo" in out
    assert "    set status enable" in out
    assert '    set location "Synthetic Lab Rack 7"' in out
    assert '    set contact-info "noc@example.net"' in out


def test_fortigate_renders_snmp_trap_hosts() -> None:
    intent = CanonicalIntent()
    intent.snmp = CanonicalSNMP(
        communities=[CanonicalSNMPCommunity(community="public")],
        trap_hosts=["10.0.0.250", "10.0.0.251"],
    )
    out = render_intent(intent)

    # Trap targets nest inside ``config hosts`` per FortiOS schema.
    assert "        config hosts" in out
    assert "            edit 1" in out
    assert '                set ip "10.0.0.250 255.255.255.255"' in out
    assert "            edit 2" in out
    assert '                set ip "10.0.0.251 255.255.255.255"' in out


def test_fortigate_makes_no_community_for_trap_hosts_without_one() -> None:
    """FortiOS nests trap targets inside a community record, and a
    record lets its hosts QUERY the device with its name
    (``query-v1-status`` / ``query-v2c-status`` are ``enable`` by
    default).  Up to 0.7.7 a tree with trap hosts and no community was
    given a ``public`` record for them: a read credential the source
    never had.  Each host is a review line now.
    """
    intent = CanonicalIntent()
    intent.snmp = CanonicalSNMP(trap_hosts=["10.0.0.250"])
    out = render_intent(intent)

    assert "config system snmp community" not in out
    assert "public" not in out
    assert "# snmp trap host 10.0.0.250 -- review: " in out


def test_fortigate_renders_snmp_v3_user_auth_priv() -> None:
    # Stamped as a FortiGate capture: the USM key gate (#468) refuses a key
    # belonging to another agent, and this test is about FortiOS's own wire
    # grammar.  `fortigate` is the family name the parser writes.
    intent = CanonicalIntent(source_vendor="fortigate")
    intent.snmp = CanonicalSNMP(
        v3_users=[
            CanonicalSNMPv3User(
                name="monitor",
                group="netadmin",
                auth_protocol="sha256",
                auth_passphrase="ENC opaque-auth-blob",
                priv_protocol="aes256",
                priv_passphrase="ENC opaque-priv-blob",
            ),
        ],
    )
    out = render_intent(intent)

    assert "config system snmp user" in out
    assert '    edit "monitor"' in out
    assert "        set security-level auth-priv" in out
    assert "        set auth-proto sha256" in out
    assert "        set auth-pwd ENC opaque-auth-blob" in out
    assert "        set priv-proto aes256" in out
    assert "        set priv-pwd ENC opaque-priv-blob" in out


def test_fortigate_renders_snmp_v3_user_no_priv() -> None:
    """auth-no-priv is a valid USM mode; FortiOS expects the
    explicit security-level keyword."""
    intent = CanonicalIntent(source_vendor="fortigate")
    intent.snmp = CanonicalSNMP(
        v3_users=[
            CanonicalSNMPv3User(
                name="auth-only",
                auth_protocol="md5",
                auth_passphrase="hash",
            ),
        ],
    )
    out = render_intent(intent)

    assert "        set security-level auth-no-priv" in out
    assert "        set auth-proto md5" in out


def test_fortigate_renders_snmp_v3_user_sha224_preserved() -> None:
    """Regression: FortiOS natively accepts the full SHA-2 auth family,
    so a canonical ``auth_protocol='sha224'`` must render as
    ``set auth-proto sha224`` — NOT be silently upgraded to sha256.

    The render map previously coerced ``sha224 -> sha256``, which
    contradicted both the parse map (``sha224 -> sha224``) and the
    declared junos->fortigate expectation, mangling the value on a
    same-vendor round-trip."""
    intent = CanonicalIntent(source_vendor="fortigate")
    intent.snmp = CanonicalSNMP(
        v3_users=[
            CanonicalSNMPv3User(
                name="sha224user",
                auth_protocol="sha224",
                auth_passphrase="ENC opaque-auth-blob",
                priv_protocol="aes256",
                priv_passphrase="ENC opaque-priv-blob",
            ),
        ],
    )
    out = render_intent(intent)

    assert "        set auth-proto sha224" in out
    assert "        set auth-proto sha256" not in out


def test_fortigate_snmp_v3_sha224_round_trips() -> None:
    """End-to-end: a FortiGate config carrying ``set auth-proto sha224``
    survives parse -> render -> parse with the auth protocol intact."""
    cfg = (
        "config system snmp sysinfo\n    set status enable\nend\n"
        "config system snmp user\n"
        '    edit "sha224user"\n'
        "        set security-level auth-priv\n"
        "        set auth-proto sha224\n"
        '        set auth-pwd "ENC opaque-auth-blob"\n'
        "        set priv-proto aes256\n"
        '        set priv-pwd "ENC opaque-priv-blob"\n'
        "    next\n"
        "end\n"
    )
    intent = parse_intent(cfg)
    assert intent.snmp is not None
    assert intent.snmp.v3_users[0].auth_protocol == "sha224"

    rendered = render_intent(intent)
    assert "        set auth-proto sha224" in rendered

    back = parse_intent(rendered)
    assert back.snmp.v3_users[0].auth_protocol == "sha224"


def test_fortigate_no_snmp_emits_nothing() -> None:
    """Regression guard: when ``intent.snmp`` is None the renderer
    must NOT emit any ``config system snmp`` block."""
    intent = CanonicalIntent()
    out = render_intent(intent)

    assert "config system snmp" not in out


def test_fortigate_empty_snmp_emits_nothing() -> None:
    """Empty SNMP record (no fields populated) is equivalent to no
    SNMP at all."""
    intent = CanonicalIntent()
    intent.snmp = CanonicalSNMP()
    out = render_intent(intent)

    assert "config system snmp" not in out


def test_junos_to_fortigate_snmp_round_trips() -> None:
    """Cross-vendor cascade: Junos source carrying community / location
    / contact / trap_hosts survives parse -> FortiGate render ->
    FortiGate parse with all four fields preserved."""
    junos_src = (
        'set snmp community public authorization read-only\n'
        'set snmp location "Synthetic Lab Rack 7"\n'
        'set snmp contact "noc@example.net"\n'
        'set snmp trap-group public targets 10.0.0.250\n'
        'set snmp trap-group public targets 10.0.0.251\n'
    )
    intent = junos_parse(junos_src)
    rendered = FortiGateCLICodec().render(intent)
    back = parse_intent(rendered)

    assert back.snmp is not None
    assert back.snmp.trap_community == "public"
    assert back.snmp.location == "Synthetic Lab Rack 7"
    assert back.snmp.contact == "noc@example.net"
    assert [h.address for h in back.snmp.trap_hosts] == [
        "10.0.0.250", "10.0.0.251",
    ]


def test_a_junos_trap_group_that_is_no_community_is_held_on_fortios() -> None:
    """Junos sends a trap group's targets the group's NAME as their
    community.  A group named after no community of the device is a
    string it sends and does not answer, and a FortiOS community
    record made for it would answer queries from the host,
    so the host is a comment line and is not written."""
    intent = junos_parse(
        'set snmp community public authorization read-only\n'
        'set snmp trap-group monitoring targets 10.0.0.250\n'
    )
    rendered = FortiGateCLICodec().render(intent)
    back = parse_intent(rendered)

    assert back.snmp is not None
    assert back.snmp.trap_hosts == []
    assert "review:" in rendered and "10.0.0.250" in rendered
    assert "monitoring" not in rendered
