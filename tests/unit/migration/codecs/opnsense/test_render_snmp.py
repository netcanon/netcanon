"""
OPNsense SNMP render coverage.

OPNsense's SNMP service is the plugin ``os-net-snmp``, whose settings
are ``<OPNsense><netsnmp><general>``: an ``<enabled>``, one read
community, a location and a contact.  Up to 0.8.2 the codec wrote
``<snmpd>``, the element of the ``os-snmp`` plugin OPNsense removed in
19.1 ("os-snmp removed, please use os-net-snmp instead", the release
notes of 19.1.r1), so nothing on a firewall of the last seven years
read what it wrote.

The plugin has no setting for a host to send traps to: a trap host is a
``review:`` comment, which holds the job, and ``/snmp/trap-host`` is
unsupported.  It keeps SNMPv3 users beside the settings
(``<netsnmp><user>``); which protocols it gives one is not established,
and no user is written.

Coverage includes the cross-vendor cascade (juniper_junos source ->
opnsense target round-trip via the canonical tree).
"""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest
from defusedxml import ElementTree as DET

from netcanon.migration._said import said_while_rendering
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.juniper_junos.parse import (
    parse_intent as junos_parse,
)
from netcanon.migration.codecs.opnsense import OPNsenseCodec
from netcanon.migration.codecs.opnsense.parse import parse_intent
from netcanon.migration.codecs.opnsense.render import render_intent

pytestmark = pytest.mark.unit


def _written(snmp: CanonicalSNMP | None) -> tuple[str, ET.Element | None]:
    """The output for *snmp*, and its ``<OPNsense><netsnmp><general>``."""
    out = render_intent(CanonicalIntent(snmp=snmp))
    return out, DET.fromstring(out).find("OPNsense/netsnmp/general")


def _settings(general: ET.Element | None) -> dict[str, str | None]:
    assert general is not None
    return {child.tag: child.text for child in general if isinstance(child.tag, str)}


def _public() -> list[CanonicalSNMPCommunity]:
    return [CanonicalSNMPCommunity(community="public")]


def test_the_settings_are_the_plugins() -> None:
    """Every setting is where the plugin keeps it, the service is
    enabled, and nothing is written as ``<snmpd>``."""
    out, general = _written(CanonicalSNMP(
        communities=_public(), location="Synthetic Lab Rack 7", contact="noc@example.net",
    ))
    assert _settings(general) == {
        "enabled": "1",
        "community": "public",
        "syslocation": "Synthetic Lab Rack 7",
        "syscontact": "noc@example.net",
    }
    assert "<snmpd" not in out
    assert "<rocommunity" not in out


def test_the_output_says_the_plugin_is_to_be_installed() -> None:
    """A comment names the plugin, and holds no job: it says what to do
    before the settings are in force, not what is missing from them."""
    out, _ = _written(CanonicalSNMP(communities=_public()))
    assert "os-net-snmp" in out
    assert "review:" not in out


def test_a_location_and_a_contact_need_no_community() -> None:
    _, general = _written(CanonicalSNMP(location="fakeRoom", contact="fakeContact"))
    assert _settings(general) == {
        "enabled": "1", "syslocation": "fakeRoom", "syscontact": "fakeContact",
    }


def test_a_trap_host_is_said_and_not_written() -> None:
    """Each trap host is a comment that names its address and no
    community, and no element of the output holds it.  The job's warning
    names the address once."""
    with said_while_rendering() as warnings:
        out, general = _written(CanonicalSNMP(communities=_public(), trap_hosts=[
            CanonicalSNMPTrapHost(address="10.0.0.250"),
            CanonicalSNMPTrapHost(address="10.0.0.251", community="fakeTrapOnly"),
        ]))
    assert [warning.count("10.0.0.25") for warning in warnings] == [1, 1]
    assert _settings(general) == {"enabled": "1", "community": "public"}
    assert "<traphost" not in out
    said = [line for line in out.splitlines() if "review:" in line]
    assert [address in line for line, address in zip(said, ("10.0.0.250", "10.0.0.251"), strict=True)] == [
        True, True,
    ]
    assert "fakeTrapOnly" not in out


def test_trap_hosts_alone_enable_no_service() -> None:
    """With no community, location or contact there is no setting to
    write: the hosts are comments, and SNMP is not turned on for them."""
    out, general = _written(CanonicalSNMP(
        trap_hosts=[CanonicalSNMPTrapHost(address="10.0.0.250")],
    ))
    assert _settings(general) == {}
    assert "10.0.0.250" in out


def test_v3_users_are_not_written() -> None:
    """The codec declares ``/snmp/v3-user`` unsupported: no element of
    the output is a user, or holds a name or a key of one."""
    out, general = _written(CanonicalSNMP(communities=_public(), v3_users=[
        CanonicalSNMPv3User(
            name="fakeMonitor", auth_protocol="sha256", auth_passphrase="fakeAuthKey",
            priv_protocol="aes256", priv_passphrase="fakePrivKey",
        ),
    ]))
    assert _settings(general) == {"enabled": "1", "community": "public"}
    root = DET.fromstring(out)
    assert root.find("OPNsense/netsnmp/user") is None
    for value in ("fakeMonitor", "fakeAuthKey", "fakePrivKey"):
        assert value not in "".join(root.itertext())


@pytest.mark.parametrize("snmp", [None, CanonicalSNMP()], ids=["none", "empty"])
def test_no_snmp_emits_nothing(snmp: CanonicalSNMP | None) -> None:
    """With no SNMP settings nothing of the plugin's is written."""
    out, general = _written(snmp)
    assert general is None
    assert "snmp" not in out.lower()


def test_junos_to_opnsense_snmp_round_trips() -> None:
    """Cross-vendor cascade: a Junos source's community, location and
    contact survive the OPNsense render and parse; its trap targets are
    comments."""
    junos_src = (
        'set snmp community public authorization read-only\n'
        'set snmp location "Synthetic Lab Rack 7"\n'
        'set snmp contact "noc@example.net"\n'
        'set snmp trap-group public targets 10.0.0.250\n'
        'set snmp trap-group public targets 10.0.0.251\n'
    )
    rendered = OPNsenseCodec().render(junos_parse(junos_src))
    back = parse_intent(rendered)

    assert back.snmp is not None
    assert [(c.community, c.read_write) for c in back.snmp.communities] == [("public", False)]
    assert back.snmp.location == "Synthetic Lab Rack 7"
    assert back.snmp.contact == "noc@example.net"
    assert back.snmp.trap_hosts == []
    assert rendered.count("review:") == 2


def test_a_junos_trap_group_that_is_no_community_is_not_named() -> None:
    """Junos sends a trap group's targets the group's NAME as their
    community.  The host is a comment, which does not name it."""
    intent = junos_parse(
        'set snmp community public authorization read-only\n'
        'set snmp trap-group monitoring targets 10.0.0.250\n'
    )
    rendered = OPNsenseCodec().render(intent)
    assert "review:" in rendered and "10.0.0.250" in rendered
    assert "monitoring" not in rendered
