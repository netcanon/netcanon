"""
Unit tests for ``FortiGateCLICodec`` — 5th real codec, Session D.

Covers the canonical contract (parse / render / round-trip / xpath /
capabilities / registry) plus FortiOS-specific quirks:

    * Recursive ``config/edit/set/next/end`` grammar
    * Nested ``config`` inside ``config`` (NTP ntpserver sub-table)
    * Quoted values with spaces (``set alias "WAN uplink"``)
    * Multi-token set values (``set allowaccess ping https ssh``)
    * ``set ip A.B.C.D M.M.M.M`` dotted-decimal form
    * VLAN interfaces via ``set type vlan`` + ``set vlanid``
    * Integer edit IDs (static routes) + quoted edit IDs (ifaces)
"""

from __future__ import annotations

from pathlib import Path

import pytest

import netcanon.migration  # noqa: F401
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalStaticRoute,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.base import ParseError, RenderError
from netcanon.migration.codecs.cisco_iosxe import CiscoIOSXECodec
from netcanon.migration.codecs.cisco_iosxe_cli import CiscoIOSXECLICodec
from netcanon.migration.codecs.fortigate_cli import FortiGateCLICodec
from netcanon.migration.codecs.fortigate_cli.codec import (
    _mask_to_prefix,
    _parse_blocks,
    _prefix_to_mask,
)
from netcanon.migration.codecs.opnsense import OPNsenseCodec
from netcanon.models.migration import DeviceClass, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit


FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "fortigate_cli"


_MIN = """\
#config-version=FGT60E-7.4
config system global
    set hostname "test-fgt"
end
config system interface
    edit "port1"
        set alias "WAN"
        set ip 10.0.0.2 255.255.255.252
        set status up
    next
end
"""


# ---------------------------------------------------------------------------
# R3 field declarations
# ---------------------------------------------------------------------------


class TestR3Fields:
    def test_direction(self):
        assert FortiGateCLICodec.direction == "bidirectional"

    def test_certainty(self):
        # Promoted from best_effort after a sanitised real capture from
        # a physical FortiGate 100E on FortiOS 7.2.13 (user-contributed)
        # landed the corpus at 3 fixtures across 2 major.minor OS
        # versions (7.2.13 + 7.6.6) and 2 device classes (FG100E
        # physical + FGT-70G + FGT-VM).  Real capture surfaced a real
        # round-trip bug (radius-port 0 parsed literally but renderer
        # omitted when 1812, causing drift); fix + regression test
        # (TestRoundTrip::test_radius_port_zero_canonicalised_to_default)
        # landed in the same commit.  See tests/fixtures/real/RESULTS.md.
        assert FortiGateCLICodec.certainty == "certified"

    def test_input_format(self):
        assert FortiGateCLICodec.input_format == "cli-fortigate"

    def test_vendor_id(self):
        assert FortiGateCLICodec().capabilities.vendor_id == "fortigate"

    def test_device_classes(self):
        classes = FortiGateCLICodec().capabilities.device_classes
        assert DeviceClass.firewall in classes
        assert DeviceClass.router in classes


# ---------------------------------------------------------------------------
# Grammar primitives
# ---------------------------------------------------------------------------


class TestBlockParser:
    def test_simple_config_end(self):
        raw = 'config system global\n    set hostname "fw"\nend\n'
        blocks = _parse_blocks(raw)
        assert len(blocks) == 1
        assert blocks[0].config_path == "system global"
        assert blocks[0].settings["hostname"] == ["fw"]

    def test_edit_next_inside_config(self):
        raw = (
            'config system interface\n'
            '    edit "port1"\n'
            '        set ip 10.0.0.1 255.255.255.0\n'
            '    next\n'
            'end\n'
        )
        blocks = _parse_blocks(raw)
        assert len(blocks[0].edits) == 1
        assert blocks[0].edits[0].edit_id == "port1"
        assert blocks[0].edits[0].settings["ip"] == ["10.0.0.1", "255.255.255.0"]

    def test_nested_config_inside_config(self):
        """config ntpserver inside config system ntp — parser must
        attach the inner block to the outer config's sub_blocks."""
        raw = (
            'config system ntp\n'
            '    set ntpsync enable\n'
            '    config ntpserver\n'
            '        edit 1\n'
            '            set server "pool.ntp.org"\n'
            '        next\n'
            '    end\n'
            'end\n'
        )
        blocks = _parse_blocks(raw)
        assert len(blocks) == 1
        outer = blocks[0]
        assert outer.config_path == "system ntp"
        assert len(outer.sub_blocks) == 1
        assert outer.sub_blocks[0].config_path == "ntpserver"
        assert outer.sub_blocks[0].edits[0].edit_id == "1"

    def test_quoted_value_with_spaces(self):
        raw = (
            'config system interface\n'
            '    edit "port1"\n'
            '        set alias "WAN uplink"\n'
            '    next\n'
            'end\n'
        )
        blocks = _parse_blocks(raw)
        assert blocks[0].edits[0].settings["alias"] == ["WAN uplink"]

    def test_multi_token_set(self):
        raw = (
            'config system interface\n'
            '    edit "port1"\n'
            '        set allowaccess ping https ssh\n'
            '    next\n'
            'end\n'
        )
        blocks = _parse_blocks(raw)
        assert blocks[0].edits[0].settings["allowaccess"] == ["ping", "https", "ssh"]

    def test_comment_lines_ignored(self):
        raw = '#config-version=something\n# banner\nconfig system global\nend\n'
        blocks = _parse_blocks(raw)
        assert len(blocks) == 1


class TestMaskHelpers:
    def test_mask_to_prefix_roundtrip(self):
        for prefix in (0, 8, 16, 24, 30, 32):
            mask = _prefix_to_mask(prefix)
            assert _mask_to_prefix(mask, vendor="fortigate_cli") == prefix

    def test_non_contiguous_mask_rejected(self):
        with pytest.raises(ParseError, match="non-contiguous"):
            _mask_to_prefix("255.0.255.0", vendor="fortigate_cli")

    def test_invalid_cidr_rejected(self):
        from netcanon.migration.codecs.base import RenderError
        with pytest.raises(RenderError):
            _prefix_to_mask(33)


# ---------------------------------------------------------------------------
# Parse
# ---------------------------------------------------------------------------


class TestParse:
    def test_hostname(self):
        tree = FortiGateCLICodec().parse(_MIN)
        assert tree.hostname == "test-fgt"

    def test_source_version_parsed(self):
        """FortiOS release captured from the ``#config-version`` header;
        the variable-length model token is skipped, the triple captured."""
        raw = (
            "#config-version=FG100E-7.2.13-FW-build1762-260128:"
            "opmode=1:vdom=0:user=admin\n"
            "config system global\n"
            '    set hostname "fgt1"\n'
            "end\n"
        )
        tree = FortiGateCLICodec().parse(raw)
        assert tree.source_version == "7.2.13"

    def test_source_version_absent(self):
        """No ``#config-version`` header → honest empty string."""
        raw = (
            "config system global\n"
            '    set hostname "fgt1"\n'
            "end\n"
        )
        tree = FortiGateCLICodec().parse(raw)
        assert tree.source_version == ""

    def test_interface_with_ip(self):
        tree = FortiGateCLICodec().parse(_MIN)
        port1 = tree.interfaces[0]
        assert port1.name == "port1"
        assert port1.description == "WAN"
        assert port1.enabled is True
        assert port1.ipv4_addresses[0].ip == "10.0.0.2"
        assert port1.ipv4_addresses[0].prefix_length == 30

    def test_fixture_full_tree(self):
        raw = FIXTURES.joinpath("fortios_simple.conf").read_text()
        tree = FortiGateCLICodec().parse(raw)
        assert tree.hostname == "fgt-edge-01"
        assert tree.dns_servers == ["1.1.1.1", "8.8.8.8"]
        assert tree.ntp_servers == ["pool.ntp.org", "time.google.com"]

        # 4 interfaces (port1, port2, port3, port2.10)
        names = [i.name for i in tree.interfaces]
        assert names == ["port1", "port2", "port3", "port2.10"]

        # port3 is disabled (status down)
        port3 = next(i for i in tree.interfaces if i.name == "port3")
        assert port3.enabled is False

        # A VLAN interface on a port is a sub-interface of it: its tag
        # is its own, and it makes no VLAN.
        vlan_iface = next(i for i in tree.interfaces if i.name == "port2.10")
        assert vlan_iface.interface_type == "ianaift:ethernetCsmacd"
        assert (vlan_iface.dot1q_vlan, vlan_iface.vlan_parent) == (10, "port2")
        assert vlan_iface.ipv4_addresses[0].ip == "192.168.11.1"
        assert tree.vlans == []

        # Static routes with device field preserved
        default = next(r for r in tree.static_routes if r.destination == "0.0.0.0/0")
        assert default.gateway == "198.51.100.1"
        assert default.interface == "port1"

    def test_disabled_status_maps_to_enabled_false(self):
        raw = (
            'config system interface\n'
            '    edit "port1"\n'
            '        set status down\n'
            '    next\nend\n'
        )
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].enabled is False


class TestParseErrors:
    def test_empty_input(self):
        with pytest.raises(ParseError, match="empty input"):
            FortiGateCLICodec().parse("")

    def test_xml_rejected(self):
        with pytest.raises(ParseError, match="looks like XML"):
            FortiGateCLICodec().parse("<?xml version='1.0'?>")

    def test_json_rejected(self):
        with pytest.raises(ParseError, match="looks like JSON"):
            FortiGateCLICodec().parse('{"key": "value"}')

    def test_bad_mask_raises(self):
        raw = (
            'config system interface\n'
            '    edit "p1"\n'
            '        set ip 10.0.0.1 255.0.255.0\n'
            '    next\nend\n'
        )
        with pytest.raises(ParseError, match="non-contiguous"):
            FortiGateCLICodec().parse(raw)


# ---------------------------------------------------------------------------
# Render
# ---------------------------------------------------------------------------


class TestRender:
    def test_render_deterministic(self):
        tree = FortiGateCLICodec().parse(_MIN)
        a = FortiGateCLICodec().render(tree)
        b = FortiGateCLICodec().render(tree)
        assert a == b

    def test_render_rejects_non_canonical(self):
        with pytest.raises(RenderError, match="CanonicalIntent"):
            FortiGateCLICodec().render({"foo": "bar"})  # type: ignore[arg-type]

    def test_render_hostname(self):
        tree = CanonicalIntent(hostname="test")
        out = FortiGateCLICodec().render(tree)
        assert "config system global" in out
        assert 'set hostname "test"' in out
        assert "end" in out

    def test_render_ntp_subtable(self):
        tree = CanonicalIntent(ntp_servers=["a.ntp", "b.ntp"])
        out = FortiGateCLICodec().render(tree)
        assert "config system ntp" in out
        assert "    config ntpserver" in out
        assert 'set server "a.ntp"' in out
        assert 'set server "b.ntp"' in out

    def test_render_alias_truncated_to_25_chars(self):
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="port1",
                description="A very very very very long description",
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        # alias length should be <= 25 chars.
        import re as _re
        m = _re.search(r'set alias "([^"]*)"', out)
        assert m
        assert len(m.group(1)) <= 25

    def test_render_static_route_uses_mask_form(self):
        tree = CanonicalIntent(static_routes=[
            CanonicalStaticRoute(
                destination="192.168.0.0/16",
                gateway="10.0.0.1",
                interface="port1",
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        assert "set dst 192.168.0.0 255.255.0.0" in out
        assert "set gateway 10.0.0.1" in out
        assert 'set device "port1"' in out

    def test_ipv6_static_route_renders_static6_without_crash(self):
        # Regression: an IPv6 static route (prefix len > 32) used to be forced
        # through the IPv4 ``set dst <ip> <mask>`` path and blew up
        # _prefix_to_mask with ``prefix length 48 out of range``.  FortiOS
        # keeps v6 routes in a SEPARATE ``config router static6`` stanza with
        # the prefix (no-mask) form.
        tree = CanonicalIntent(static_routes=[
            CanonicalStaticRoute(
                destination="2001:db8:1::/48",
                gateway="2001:db8::1",
                interface="port2",
            ),
        ])
        out = FortiGateCLICodec().render(tree)  # must not raise RenderError
        assert "config router static6" in out
        assert "set dst 2001:db8:1::/48" in out
        assert "set gateway 2001:db8::1" in out
        assert 'set device "port2"' in out
        # v6 must NOT leak into the IPv4 stanza / dotted-mask form.
        assert "config router static\n" not in out  # no bare v4 block here

    def test_ipv4_and_ipv6_static_routes_split_into_static_and_static6(self):
        tree = CanonicalIntent(static_routes=[
            CanonicalStaticRoute(destination="10.0.0.0/8", gateway="192.0.2.1"),
            CanonicalStaticRoute(destination="2001:db8:1::/48", gateway="2001:db8::1"),
        ])
        out = FortiGateCLICodec().render(tree)
        assert "config router static\n" in out
        assert "set dst 10.0.0.0 255.0.0.0" in out
        assert "config router static6" in out
        assert "set dst 2001:db8:1::/48" in out

    def test_ipv6_static_route_round_trip(self):
        tree = CanonicalIntent(static_routes=[
            CanonicalStaticRoute(
                destination="2001:db8:1::/48",
                gateway="2001:db8::1",
                interface="port2",
                description="v6up",
            ),
            CanonicalStaticRoute(destination="::/0", gateway="2001:db8::9"),
        ])
        codec = FortiGateCLICodec()
        reparsed = codec.parse(codec.render(tree))
        got = sorted(
            (r.destination, r.gateway, r.interface, r.description)
            for r in reparsed.static_routes
        )
        assert got == [
            ("2001:db8:1::/48", "2001:db8::1", "port2", "v6up"),
            ("::/0", "2001:db8::9", "", ""),
        ]


# ---------------------------------------------------------------------------
# Round-trip
# ---------------------------------------------------------------------------


class TestRealConfigVlanInference:
    """Real FortiOS configs often omit ``set type vlan`` on subinterfaces,
    relying on ``set vlanid`` + ``set interface <parent>`` to imply VLAN
    semantics.  Surfaced by KevinGuenay/fortinet-resources FGT-70G-BRANCH
    during real-capture validation."""

    def test_vlanid_plus_parent_without_type_recognised_as_a_tag(self):
        """On an aggregate, a sub-interface of it."""
        raw = """\
config system interface
    edit "LAG_INTERNAL"
        set type aggregate
        set member "port1" "port2"
    next
    edit "VL_100"
        set alias "TEST100"
        set ip 192.168.100.1 255.255.255.0
        set interface "LAG_INTERNAL"
        set vlanid 100
    next
end
"""
        intent = FortiGateCLICodec().parse(raw)
        vl100 = next(i for i in intent.interfaces if i.name == "VL_100")
        assert vl100.interface_type == "ianaift:ieee8023adLag"
        assert (vl100.dot1q_vlan, vl100.vlan_parent) == (100, "LAG_INTERNAL")
        assert intent.vlans == []

    def test_canonical_vlan_name_matches_iface_name(self):
        """For the render path to map iface -> vlan id without help,
        the CanonicalVlan.name must equal the iface name (not the
        alias).  Otherwise round-trip drops VLANs.  (A VLAN interface
        on a switch: on a port it makes no VLAN.)"""
        raw = """\
config system interface
    edit "VL_100"
        set alias "TEST100"
        set interface "internal"
        set vlanid 100
    next
end
"""
        intent = FortiGateCLICodec().parse(raw)
        vlan = next(v for v in intent.vlans if v.id == 100)
        assert vlan.name == "VL_100"

    def test_round_trip_stable_with_implicit_vlan(self):
        raw = """\
config system interface
    edit "port1"
        set status up
    next
    edit "VL_100"
        set alias "TEST100"
        set ip 192.168.100.1 255.255.255.0
        set interface "port1"
        set vlanid 100
    next
end
"""
        c = FortiGateCLICodec()
        first = c.parse(raw)
        second = c.parse(c.render(first))
        def norm(i):
            d = i.model_dump()
            for k in ('source_vendor', 'source_format', 'source_version'):
                d.pop(k, None)
            return d
        assert norm(first) == norm(second)


class TestSecondaryIp:
    """Promotion #3: additional interface IPs via ``config secondaryip``."""

    _CFG = (
        "config system interface\n"
        '    edit "port1"\n'
        "        set ip 10.0.0.1 255.255.255.0\n"
        "        set secondary-IP enable\n"
        "        config secondaryip\n"
        "            edit 1\n"
        "                set ip 10.0.1.1 255.255.255.0\n"
        "            next\n"
        "            edit 2\n"
        "                set ip 10.0.2.1 255.255.255.0\n"
        "            next\n"
        "        end\n"
        "    next\n"
        "end\n"
    )

    def test_parse_harvests_secondaries(self):
        iface = FortiGateCLICodec().parse(self._CFG).interfaces[0]
        got = [(a.ip, a.is_secondary) for a in iface.ipv4_addresses]
        assert got == [
            ("10.0.0.1", False),
            ("10.0.1.1", True),
            ("10.0.2.1", True),
        ]

    def test_round_trips(self):
        codec = FortiGateCLICodec()
        intent = codec.parse(self._CFG)
        rendered = codec.render(intent)
        assert "config secondaryip" in rendered
        reparsed = codec.parse(rendered)
        assert [(a.ip, a.is_secondary) for a in reparsed.interfaces[0].ipv4_addresses] == \
               [(a.ip, a.is_secondary) for a in intent.interfaces[0].ipv4_addresses]

    def test_coequal_source_emits_secondaryip_table(self):
        """A donor with co-equal (unflagged) additional IPs still renders the
        secondaryip table — every subnet survives."""
        tree = CanonicalIntent(interfaces=[CanonicalInterface(
            name="port1",
            ipv4_addresses=[
                CanonicalIPv4Address(ip="10.0.0.1", prefix_length=24),
                CanonicalIPv4Address(ip="10.0.9.1", prefix_length=24),
            ],
        )])
        rendered = FortiGateCLICodec().render(tree)
        assert "set secondary-IP enable" in rendered
        assert "set ip 10.0.9.1 255.255.255.0" in rendered

    def test_varp_row_not_emitted_as_secondary(self):
        """A VARP anycast row (ip='' + virtual_gateway_address) must NOT emit
        a ``set ip  <mask>`` line into the secondaryip table (invalid CLI)."""
        tree = CanonicalIntent(interfaces=[CanonicalInterface(
            name="vlan110",
            ipv4_addresses=[
                CanonicalIPv4Address(ip="10.1.1.1", prefix_length=24),
                CanonicalIPv4Address(
                    ip="", prefix_length=24,
                    virtual_gateway_address="10.1.1.254",
                ),
            ],
        )])
        rendered = FortiGateCLICodec().render(tree)
        assert "config secondaryip" not in rendered
        assert "set ip  " not in rendered

    def test_varp_only_primary_not_emitted_as_invalid_set_ip(self):
        """HEAD-review L1-6: a row at index 0 with a gateway and no
        address (ip='' + virtual_gateway_address, which the EOS parser
        made up to 0.8.1) must NOT render the invalid ``set ip <mask>``
        PRIMARY line — the secondary predicate now guards the primary too, so a
        real IP is promoted and a VARP-only SVI emits no ``set ip`` at all."""
        # VARP-only SVI (no real IP): no ``set ip`` line, not the invalid one.
        varp_only = CanonicalIntent(interfaces=[CanonicalInterface(
            name="vlan10",
            ipv4_addresses=[CanonicalIPv4Address(
                ip="", prefix_length=24, virtual_gateway_address="10.0.10.1",
            )],
        )])
        out = FortiGateCLICodec().render(varp_only)
        assert "set ip  " not in out  # pre-fix: ``set ip  255.255.255.0``
        # VARP row FIRST, real IP second: the real IP is promoted to primary.
        varp_then_real = CanonicalIntent(interfaces=[CanonicalInterface(
            name="vlan20",
            ipv4_addresses=[
                CanonicalIPv4Address(
                    ip="", prefix_length=24,
                    virtual_gateway_address="10.0.20.1",
                ),
                CanonicalIPv4Address(ip="10.0.20.2", prefix_length=24),
            ],
        )])
        out2 = FortiGateCLICodec().render(varp_then_real)
        assert "set ip 10.0.20.2 255.255.255.0" in out2
        assert "set ip  " not in out2

    def test_nested_config_ipv6_ip6_mode_dhcp_harvested(self):
        """HEAD-review L1-7: FortiOS 7.x nests ``set ip6-mode`` under
        ``config ipv6``.  The direct-then-nested fallback (the sibling of the
        #345 ``ip6-address`` harvest) must read it — pre-fix a nested DHCPv6
        client was silently dropped though ``dhcp-client-v6`` is supported."""
        raw = (
            "config system interface\n"
            '    edit "port1"\n'
            "        set ip 10.0.0.1 255.255.255.0\n"
            "        config ipv6\n"
            "            set ip6-mode dhcp\n"
            "        end\n"
            "    next\n"
            "end\n"
        )
        intent = FortiGateCLICodec().parse(raw)
        port1 = next(i for i in intent.interfaces if i.name == "port1")
        assert port1.dhcp_client_v6 == "dhcp6"

    def test_every_further_address_is_supported(self):
        """An interface's of either family, and a VLAN's own."""
        caps = FortiGateCLICodec().capabilities
        assert caps.classify("/interfaces/interface/ipv4/address/secondary-ip") == "supported"
        assert caps.classify("/vlans/vlan/ipv4/address/secondary-ip") == "supported"
        assert caps.classify("/interfaces/interface/ipv6/address/secondary-ip") == "supported"


class TestRoundTrip:
    def test_roundtrip_minimal(self):
        codec = FortiGateCLICodec()
        tree = codec.parse(_MIN)
        tree2 = codec.parse(codec.render(tree))
        assert tree.hostname == tree2.hostname

    def test_roundtrip_fixture(self):
        codec = FortiGateCLICodec()
        raw = FIXTURES.joinpath("fortios_simple.conf").read_text()
        tree = codec.parse(raw)
        tree2 = codec.parse(codec.render(tree))
        assert tree.hostname == tree2.hostname
        assert tree.dns_servers == tree2.dns_servers
        assert tree.ntp_servers == tree2.ntp_servers
        # Interface names preserved.
        assert [i.name for i in tree.interfaces] == [
            i.name for i in tree2.interfaces
        ]
        # Static route dst + gateway preserved.
        for r1, r2 in zip(tree.static_routes, tree2.static_routes):
            assert r1.destination == r2.destination
            assert r1.gateway == r2.gateway

    def test_radius_port_zero_canonicalised_to_default(self):
        # Regression: real FortiOS captures (e.g. FG100E 7.2.13 export)
        # emit `set radius-port 0` under `config user radius` to mean
        # "use the default port 1812".  Our parser used to store 0
        # literally, then the renderer (which omits radius-port when
        # auth_port == 1812 to mirror FortiOS's default-omission idiom)
        # would not emit anything — so a parse → render → parse cycle
        # drifted from auth_port=0 to auth_port=1812.  Fix canonicalises
        # `radius-port 0` to 1812 at parse time; both passes now see
        # auth_port=1812, round-trip stable.
        raw = """config user radius
    edit "TestRadius"
        set server "10.1.1.1"
        set secret ENC fakePayloadAbcXyz==
        set radius-port 0
    next
end
"""
        codec = FortiGateCLICodec()
        tree = codec.parse(raw)
        assert len(tree.radius_servers) == 1
        assert tree.radius_servers[0].host == "10.1.1.1"
        assert tree.radius_servers[0].auth_port == 1812, (
            "radius-port 0 means 'use default 1812' in FortiOS; canonical "
            "should reflect the effective value, not the literal 0"
        )
        # Round-trip stable.
        tree2 = codec.parse(codec.render(tree))
        assert tree2.radius_servers[0].auth_port == 1812


# ---------------------------------------------------------------------------
# Capabilities + iter_xpaths
# ---------------------------------------------------------------------------


class TestCapabilities:
    def test_firewall_policy_unsupported(self):
        paths = [u.path for u in FortiGateCLICodec().capabilities.unsupported]
        assert "/filter/rule" in paths

    def test_alias_truncation_lossy(self):
        reasons = [l.reason for l in FortiGateCLICodec().capabilities.lossy]
        assert any("25 character" in r for r in reasons)

    def test_caps_declares_mtu_supported(self):
        """R-06: FortiGate parses + renders per-interface MTU (see
        test_mtu_wire_through.py::TestFortiGateMTUParseRender) — the
        capability matrix must declare it ``supported``, matching the
        MTU worked example in docs/adding-a-canonical-field.md step 6.
        It must not also be double-declared lossy/unsupported."""
        caps = FortiGateCLICodec().capabilities
        assert "/interfaces/interface/config/mtu" in caps.supported
        assert "/interfaces/interface/config/mtu" not in {
            p.path for p in caps.lossy
        }
        assert "/interfaces/interface/config/mtu" not in {
            p.path for p in caps.unsupported
        }


class TestIterXpaths:
    def test_xpaths_match_matrix(self):
        caps = FortiGateCLICodec().capabilities
        declared = (
            set(caps.supported)
            | {l.path for l in caps.lossy}
            | {u.path for u in caps.unsupported}
        )
        raw = FIXTURES.joinpath("fortios_simple.conf").read_text()
        tree = FortiGateCLICodec().parse(raw)
        for x in FortiGateCLICodec().iter_xpaths(tree):
            assert x in declared, f"undeclared: {x}"


# ---------------------------------------------------------------------------
# Probe
# ---------------------------------------------------------------------------


class TestProbe:
    def test_config_version_banner(self):
        raw = '#config-version=FGT60E-7.4\nconfig system global\nend\n'
        hit = FortiGateCLICodec.probe(raw)
        assert hit is not None
        assert hit[0] >= 95

    def test_grammar_markers(self):
        raw = (
            'config system global\n'
            'end\n'
            'config system interface\n'
            '    edit "port1"\n'
            '    next\n'
            'end\n'
        )
        hit = FortiGateCLICodec.probe(raw)
        assert hit is not None
        assert hit[0] >= 75

    def test_ignores_xml(self):
        assert FortiGateCLICodec.probe("<data/>") is None

    def test_ignores_ios_cli(self):
        raw = "!\ninterface GigabitEthernet0/0/0\n ip address 10.0.0.1 255.255.255.0\n!\n"
        assert FortiGateCLICodec.probe(raw) is None


# ---------------------------------------------------------------------------
# Cross-adapter
# ---------------------------------------------------------------------------


class TestCrossAdapter:
    def test_fortigate_to_opnsense(self):
        """FortiGate -> OPNsense.  The FortiGate fixture carries NTP
        servers, which OPNsense writes as ``<system><timeservers>``,
        joined by one space.  It carries static routes as well, each
        through a gateway on the port it names: OPNsense writes each
        next hop as a gateway of that zone, the default route as the
        gateway's ``<defaultgw>``, and the other route as a
        ``<staticroutes>`` entry that names its gateway.  A route's
        interface is declared unsupported (a route out of an interface
        alone is not written, and the parser does not read a gateway's
        interface back as the route's), so the migration terminates as
        ``partial`` with a ``block`` severity for that, and for nothing
        about its time servers or its routes as such."""
        raw = FIXTURES.joinpath("fortios_simple.conf").read_text()
        job = run_plan(FortiGateCLICodec(), OPNsenseCodec(), raw)
        assert job.status is MigrationJobStatus.partial
        assert job.validation is not None
        assert job.validation.severity == "block"
        unsupported = {u.path for u in job.validation.unsupported_paths}
        assert unsupported == {"/routing/static-route/interface"}
        rendered = job.rendered or ""
        assert "<timeservers>pool.ntp.org time.google.com</timeservers>" in rendered
        assert "<hostname>fgt-edge-01</hostname>" in rendered
        routes = OPNsenseCodec().parse(rendered).static_routes
        assert sorted((r.destination, r.gateway) for r in routes) == [
            ("0.0.0.0/0", "198.51.100.1"), ("10.100.0.0/24", "192.168.10.254"),
        ]

    def test_fortigate_to_iosxe_netconf(self):
        """FortiGate -> Cisco IOS-XE NETCONF.  The cisco_iosxe NETCONF
        codec is a Phase 0.5 stub whose render emits ONLY the
        openconfig-interfaces subtree; FortiGate sources carry
        hostname / VLANs / etc. that the target render drops.  Wave
        10γ-2 lifted those un-rendered surfaces from ``supported`` to
        ``unsupported`` in the matrix, so this run terminates as
        ``partial`` with a ``block`` validation severity.  The
        ``<interfaces>`` subtree is still emitted."""
        raw = FIXTURES.joinpath("fortios_simple.conf").read_text()
        job = run_plan(FortiGateCLICodec(), CiscoIOSXECodec(), raw)
        assert job.status is MigrationJobStatus.partial
        assert job.validation is not None
        assert job.validation.severity == "block"
        assert "<interfaces" in (job.rendered or "")

    def test_ios_cli_to_fortigate(self):
        ios_cli = (
            "hostname ios-to-fgt\n"
            "!\ninterface GigabitEthernet0/0/0\n"
            " description WAN\n"
            " ip address 10.0.0.2 255.255.255.252\n"
            " no shutdown\n!\n"
            "ip route 0.0.0.0 0.0.0.0 10.0.0.1\n"
            "!\nend\n"
        )
        job = run_plan(CiscoIOSXECLICodec(), FortiGateCLICodec(), ios_cli)
        assert job.status is MigrationJobStatus.completed
        assert 'set hostname "ios-to-fgt"' in (job.rendered or "")
        assert "config router static" in (job.rendered or "")


# ---------------------------------------------------------------------------
# VRRP groups (Wave B — v0.2.0)
# ---------------------------------------------------------------------------


class TestVRRPGroups:
    """Coverage for the nested ``config vrrp / edit N`` sub-block
    inside ``config system interface / edit X``.

    FortiGate is a firewall / edge platform: it has NO anycast-gateway
    surface, so HA / L3 redundancy is delivered exclusively through
    VRRP groups.  The codec lives at the ``CanonicalVRRPGroup`` layer
    (Wave B, see ``docs/v0.2.0-planning/01-vrrp-canonical/``).
    """

    _BASIC = """\
config system interface
    edit "vlan10"
        set vdom "root"
        set ip 10.0.10.1 255.255.255.0
        config vrrp
            edit 10
                set vrip 10.0.10.254
                set priority 110
                set preempt enable
                set adv-interval 1
                set start-time 3
                set status enable
            next
        end
    next
end
"""

    def test_basic_nested_edit_parsed(self):
        """``config vrrp / edit N`` block attaches a CanonicalVRRPGroup
        to the enclosing ``CanonicalInterface``."""
        tree = FortiGateCLICodec().parse(self._BASIC)
        iface = next(i for i in tree.interfaces if i.name == "vlan10")
        assert len(iface.vrrp_groups) == 1
        group = iface.vrrp_groups[0]
        assert group.group_id == 10
        assert group.mode == "vrrp"
        assert group.virtual_ips == ["10.0.10.254"]
        assert group.priority == 110
        assert group.preempt is True
        assert group.advertisement_interval == 1

    def test_priority_255_master_preserved(self):
        """A legitimate FortiOS VRRP master (``set priority 255`` — the
        address-owner value; FortiOS permits 1-255) parses without raising
        AND is preserved verbatim: ``CanonicalVRRPGroup.priority`` now spans
        the full 0-255 FHRP union, so 255 is no longer clamped down to 254
        (it round-trips)."""
        raw = """\
config system interface
    edit "vlan20"
        set ip 10.0.20.1 255.255.255.0
        config vrrp
            edit 5
                set vrip 10.0.20.254
                set priority 255
                set preempt enable
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)  # must NOT raise
        iface = next(i for i in tree.interfaces if i.name == "vlan20")
        assert iface.vrrp_groups[0].priority == 255

    def test_preempt_disable_maps_to_false(self):
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 5
                set vrip 192.0.2.254
                set preempt disable
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        iface = next(i for i in tree.interfaces if i.name == "port1")
        assert iface.vrrp_groups[0].preempt is False

    def test_preempt_enable_maps_to_true(self):
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 5
                set vrip 192.0.2.254
                set preempt enable
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].vrrp_groups[0].preempt is True

    def test_status_disable_is_left_out_with_a_row(self):
        """``set status disable`` is a per-edit on/off knob; FortiOS
        treats absent ``status`` as enabled, and the canonical model
        has no per-group enabled flag.  A group read from such an entry
        was in force on every target; it is left out, and a row of the
        job says so."""
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 7
                set vrip 192.0.2.7
                set status disable
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].vrrp_groups == []
        (row,) = tree.dropped_tier3_sections
        assert "port1 vrrp 7" in row and "192.0.2.7" not in row

    def test_multiple_groups_per_interface(self):
        """Multiple ``edit N`` blocks under a single ``config vrrp``
        — codec creates one CanonicalVRRPGroup record per edit."""
        raw = """\
config system interface
    edit "vlan10"
        set ip 10.0.10.1 255.255.255.0
        config vrrp
            edit 10
                set vrip 10.0.10.254
                set priority 110
            next
            edit 11
                set vrip 10.0.10.253
                set priority 90
                set preempt disable
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        iface = next(i for i in tree.interfaces if i.name == "vlan10")
        assert len(iface.vrrp_groups) == 2
        gid_to_group = {g.group_id: g for g in iface.vrrp_groups}
        assert gid_to_group[10].priority == 110
        assert gid_to_group[10].preempt is True  # FortiOS default
        assert gid_to_group[11].priority == 90
        assert gid_to_group[11].preempt is False
        assert gid_to_group[11].virtual_ips == ["10.0.10.253"]

    def test_missing_vrip_drops_edit(self):
        """A ``config vrrp / edit N`` block without ``set vrip`` is
        malformed — FortiOS would reject it on commit.  Parser drops
        silently rather than constructing a half-populated record."""
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 10
                set priority 110
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].vrrp_groups == []

    def test_out_of_range_group_id_drops(self):
        """VRID is bounded to 1-255 by the IETF VRRP spec — and the
        ``CanonicalVRRPGroup`` pydantic validator enforces the bound.
        Edits with out-of-range IDs are silently dropped."""
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 999
                set vrip 192.0.2.254
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].vrrp_groups == []

    def test_advertisement_interval_is_read_and_authentication_is_a_row(self):
        """``set adv-interval N`` → ``advertisement_interval``.  FortiOS
        has no ``set authentication`` for a group: up to 0.8.1 this codec
        wrote one, and read it as the group's key."""
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 1
                set vrip 192.0.2.254
                set adv-interval 5
                set authentication "secretpass"
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        group = tree.interfaces[0].vrrp_groups[0]
        assert group.advertisement_interval == 5
        assert group.authentication == ""
        (row,) = tree.dropped_tier3_sections
        assert "set authentication" in row
        assert "secretpass" not in row

    def test_vrdst_is_no_tracked_interface(self):
        """FortiOS ``set vrdst <address> ...`` names destinations whose
        route the group watches (Fortinet, "Using a Second Destination
        IP (VRDST)"), not interfaces: it is not put where a port name
        goes, and a row says it is not translated.  (Up to 0.8.1 it was
        ``track_interfaces``, written ``track interface <address>`` on
        Junos.)"""
        raw = """\
config system interface
    edit "port1"
        config vrrp
            edit 1
                set vrip 192.0.2.254
                set vrdst 203.0.113.7 203.0.113.8
            next
        end
    next
end
"""
        tree = FortiGateCLICodec().parse(raw)
        assert tree.interfaces[0].vrrp_groups[0].track_interfaces == []
        rows = [r for r in tree.dropped_tier3_sections if "set vrdst" in r]
        assert len(rows) == 1
        assert "port1 vrrp 1" in rows[0]
        # The row names the group, never the destination.
        assert "203.0.113" not in rows[0]

    def test_a_tracked_interface_is_not_written_as_vrdst(self):
        """A group that tracks an interface is written without it, under
        a review line: ``set vrdst`` takes an address.  (Up to 0.8.1 the
        first tracked interface was written ``set vrdst <interface>``.)"""
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="port1",
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=1, virtual_ips=["192.0.2.254"],
                    track_interfaces=["port2", "port3"],
                )],
            ),
        ])
        rendered = FortiGateCLICodec().render(tree)
        assert "vrdst" not in rendered.replace("(set vrdst)", "")
        reviews = [ln for ln in rendered.splitlines() if "# review:" in ln and "port2" in ln]
        assert len(reviews) == 1
        assert "port3" in reviews[0]

    def test_render_basic_group(self):
        """Render emits the nested ``config vrrp / edit N / set vrip
        / set priority / set preempt / set status enable / next / end``
        block inside the interface edit body."""
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="vlan10",
                ipv4_addresses=[CanonicalIPv4Address(
                    ip="10.0.10.1", prefix_length=24,
                )],
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=10,
                    virtual_ips=["10.0.10.254"],
                    priority=110,
                    preempt=True,
                )],
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        assert "        config vrrp" in out
        assert "            edit 10" in out
        assert "                set vrip 10.0.10.254" in out
        assert "                set priority 110" in out
        # Preempt at FortiOS default (enable) suppressed — keep render
        # minimal so it mirrors a fresh export from a real FortiGate.
        assert "set preempt disable" not in out
        assert "                set status enable" in out
        assert "            next" in out
        assert "        end" in out

    def test_render_preempt_disable_emits_explicit_line(self):
        """When the canonical diverges from FortiOS's preempt default,
        the renderer emits ``set preempt disable`` explicitly."""
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="port1",
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=1,
                    virtual_ips=["192.0.2.254"],
                    preempt=False,
                )],
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        assert "                set preempt disable" in out

    def test_render_multi_vip_emits_lossy_review_comment(self):
        """FortiOS ``set vrip`` accepts a single VIP per group.
        Canonical ``virtual_ips`` with >1 entry emits the first VIP
        and a ``# review:`` line naming the dropped tail."""
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="port1",
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=1,
                    virtual_ips=["192.0.2.254", "192.0.2.253"],
                )],
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        assert "                set vrip 192.0.2.254" in out
        assert "# review:" in out
        assert "192.0.2.253" in out

    def test_round_trip_stable(self):
        """``parse(render(parse(raw))) == parse(raw)`` for VRRP
        groups — every wire-token round-trips on the same vendor."""
        codec = FortiGateCLICodec()
        first = codec.parse(self._BASIC)
        rendered = codec.render(first)
        second = codec.parse(rendered)
        iface1 = next(i for i in first.interfaces if i.name == "vlan10")
        iface2 = next(i for i in second.interfaces if i.name == "vlan10")
        assert len(iface1.vrrp_groups) == len(iface2.vrrp_groups) == 1
        g1, g2 = iface1.vrrp_groups[0], iface2.vrrp_groups[0]
        assert g1.group_id == g2.group_id
        assert g1.virtual_ips == g2.virtual_ips
        assert g1.priority == g2.priority
        assert g1.preempt == g2.preempt
        assert g1.advertisement_interval == g2.advertisement_interval

    def test_round_trip_multi_group_stable(self):
        """Multi-group round-trip — order + per-group fields
        preserved across one parse-render-parse cycle."""
        raw = """\
config system interface
    edit "vlan10"
        set ip 10.0.10.1 255.255.255.0
        config vrrp
            edit 10
                set vrip 10.0.10.254
                set priority 110
            next
            edit 11
                set vrip 10.0.10.253
                set priority 90
                set preempt disable
            next
        end
    next
end
"""
        codec = FortiGateCLICodec()
        first = codec.parse(raw)
        second = codec.parse(codec.render(first))
        iface1 = next(i for i in first.interfaces if i.name == "vlan10")
        iface2 = next(i for i in second.interfaces if i.name == "vlan10")
        gid_first = sorted(g.group_id for g in iface1.vrrp_groups)
        gid_second = sorted(g.group_id for g in iface2.vrrp_groups)
        assert gid_first == gid_second == [10, 11]
        # Priority + preempt survive on both groups.
        as_dict_first = {g.group_id: g for g in iface1.vrrp_groups}
        as_dict_second = {g.group_id: g for g in iface2.vrrp_groups}
        for gid in (10, 11):
            assert as_dict_first[gid].priority == as_dict_second[gid].priority
            assert as_dict_first[gid].preempt == as_dict_second[gid].preempt

    def test_render_hsrp_mode_emits_review_not_vrrp(self):
        """Cross-vendor HSRP source -> FortiGate target: the wire
        protocol is not interoperable.  Renderer emits a ``review:``
        comment rather than fabricating a VRRP block."""
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(
                name="port1",
                vrrp_groups=[CanonicalVRRPGroup(
                    group_id=10,
                    mode="hsrp",
                    virtual_ips=["192.0.2.254"],
                )],
            ),
        ])
        out = FortiGateCLICodec().render(tree)
        # The config vrrp wrapper still emits (interface had at least
        # one redundancy group), but the HSRP record collapses to a
        # comment-form review line.
        assert "config vrrp" in out
        assert "# review:" in out
        assert "hsrp" in out
        # No ``edit <gid>`` line for the HSRP group.
        assert "            edit 10" not in out

    def test_capability_matrix_vrrp_lossy(self):
        """A VRRP group is written; an HSRP group is not (the test
        above), so the path is lossy, not supported."""
        caps = FortiGateCLICodec().capabilities
        assert "/interfaces/interface/vrrp-groups/group" not in caps.supported
        assert caps.classify("/interfaces/interface/vrrp-groups/group") == "lossy"

    def test_capability_matrix_anycast_still_unsupported(self):
        """FortiGate is a firewall / edge platform — anycast-gateway
        remains unsupported.  HA on FortiGate is delivered through
        VRRP groups, not anycast fabrics."""
        unsupported = {u.path for u in FortiGateCLICodec().capabilities.unsupported}
        assert (
            "/interfaces/interface/ipv4/address/virtual-gateway-address"
            in unsupported
        )
        assert (
            "/interfaces/interface/ipv6/address/virtual-gateway-address"
            in unsupported
        )
        assert "/anycast-gateway-mac" in unsupported


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class TestRegistry:
    def test_registered(self):
        from netcanon.migration.codecs.registry import list_codecs
        assert "fortigate_cli" in list_codecs()
