"""DHCP-server parse + render symmetry for the juniper_junos codec.

Cluster E.1-B addition.  Junos has two DHCP server grammars:

* ``set system services dhcp`` (legacy; deprecated on M / MX / SRX
  from the early-2010s, still works on EX 4.x trains).
* ``set system services dhcp-local-server`` + ``set access
  address-assignment pool`` (modern stack-based form, supported on
  every current LTS Junos 22.x train).

The codec emits the modern form; the parser accepts BOTH so old
captures still produce :class:`CanonicalDHCPPool` records.  Mapping:

* ``set access address-assignment pool <P> family inet network <N>``
  — :attr:`CanonicalDHCPPool.network`
* ``... family inet range <R> low|high <ip>`` —
  :attr:`CanonicalDHCPPool.start_ip` / :attr:`end_ip`
* ``... family inet dhcp-attributes router <ip>`` —
  :attr:`gateway`
* ``... family inet dhcp-attributes name-server <ip>`` —
  :attr:`dns_servers`
* ``... family inet dhcp-attributes maximum-lease-time <sec>`` —
  :attr:`lease_time`
* ``... family inet dhcp-attributes domain-name "<name>"`` —
  :attr:`domain_name`
* ``set system services dhcp-local-server group <G> interface
  <iface>`` — :attr:`interface` (matched to the pool by the same
  emit-time naming scheme on render).

Junos doc reference (modern form):
* "Configuring Address-Assignment Pools" (Junos OS Network Management)
  https://www.juniper.net/documentation/us/en/software/junos/dhcp/topics/topic-map/dhcp-address-assignment-pool.html
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
)
from netcanon.migration.codecs.cisco_iosxe_cli import CiscoIOSXECLICodec
from netcanon.migration.codecs.juniper_junos import JunosCodec
from netcanon.migration.codecs.juniper_junos.parse import parse_intent
from netcanon.migration.codecs.juniper_junos.render import render_intent
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Parse — modern form (`access address-assignment pool` + `dhcp-local-server`)
# ---------------------------------------------------------------------------


class TestJunosDHCPParseModernForm:
    def test_parse_basic_pool_network_range_gateway(self) -> None:
        raw = """\
set access address-assignment pool MY_POOL family inet network 192.168.10.0/24
set access address-assignment pool MY_POOL family inet range MY_RANGE low 192.168.10.100
set access address-assignment pool MY_POOL family inet range MY_RANGE high 192.168.10.200
set access address-assignment pool MY_POOL family inet dhcp-attributes router 192.168.10.1
set system services dhcp-local-server group MY_GROUP interface ge-0/0/1.0
"""
        intent = parse_intent(raw)
        assert len(intent.dhcp_servers) == 1
        p = intent.dhcp_servers[0]
        assert p.network == "192.168.10.0/24"
        assert p.start_ip == "192.168.10.100"
        assert p.end_ip == "192.168.10.200"
        assert p.gateway == "192.168.10.1"
        # The group binds unit 0, which the tree keeps in the
        # device's record.
        assert p.interface == "ge-0/0/1"

    def test_parse_lease_time_and_domain(self) -> None:
        raw = """\
set access address-assignment pool POOL_A family inet network 10.0.0.0/24
set access address-assignment pool POOL_A family inet dhcp-attributes maximum-lease-time 86400
set access address-assignment pool POOL_A family inet dhcp-attributes domain-name "example.com"
"""
        intent = parse_intent(raw)
        assert len(intent.dhcp_servers) == 1
        p = intent.dhcp_servers[0]
        assert p.lease_time == 86400
        assert p.domain_name == "example.com"

    def test_parse_multiple_dns_servers(self) -> None:
        raw = """\
set access address-assignment pool POOL_A family inet network 10.0.0.0/24
set access address-assignment pool POOL_A family inet dhcp-attributes name-server 8.8.8.8
set access address-assignment pool POOL_A family inet dhcp-attributes name-server 1.1.1.1
"""
        intent = parse_intent(raw)
        assert len(intent.dhcp_servers) == 1
        p = intent.dhcp_servers[0]
        assert p.dns_servers == ["8.8.8.8", "1.1.1.1"]

    def test_parse_multiple_pools(self) -> None:
        raw = """\
set access address-assignment pool A family inet network 10.0.0.0/24
set access address-assignment pool A family inet dhcp-attributes router 10.0.0.1
set access address-assignment pool B family inet network 10.0.1.0/24
set access address-assignment pool B family inet dhcp-attributes router 10.0.1.1
"""
        intent = parse_intent(raw)
        networks = sorted(p.network for p in intent.dhcp_servers)
        assert networks == ["10.0.0.0/24", "10.0.1.0/24"]

    def test_pool_without_dhcp_local_server_group_still_parses(self) -> None:
        """Pool body alone is enough — the group binding only adds
        the interface field; missing it should leave interface empty
        rather than dropping the whole pool."""
        raw = """\
set access address-assignment pool ORPHAN family inet network 10.0.0.0/24
set access address-assignment pool ORPHAN family inet dhcp-attributes router 10.0.0.1
"""
        intent = parse_intent(raw)
        assert len(intent.dhcp_servers) == 1
        assert intent.dhcp_servers[0].interface == ""


# ---------------------------------------------------------------------------
# Parse — legacy form (`system services dhcp`)
# ---------------------------------------------------------------------------


class TestJunosDHCPParseLegacyForm:
    def test_parse_legacy_pool_network_range_gateway(self) -> None:
        """Older EX 4.x train: ``system services dhcp`` grammar.  The
        parser accepts it for fixture compatibility — render always
        emits the modern form."""
        raw = """\
set system services dhcp pool 192.168.20.0/24 address-range low 192.168.20.100
set system services dhcp pool 192.168.20.0/24 address-range high 192.168.20.200
set system services dhcp pool 192.168.20.0/24 router 192.168.20.1
set system services dhcp pool 192.168.20.0/24 name-server 8.8.8.8
set system services dhcp pool 192.168.20.0/24 maximum-lease-time 7200
set system services dhcp pool 192.168.20.0/24 domain-name "legacy.example.net"
"""
        intent = parse_intent(raw)
        assert len(intent.dhcp_servers) == 1
        p = intent.dhcp_servers[0]
        assert p.network == "192.168.20.0/24"
        assert p.start_ip == "192.168.20.100"
        assert p.end_ip == "192.168.20.200"
        assert p.gateway == "192.168.20.1"
        assert p.dns_servers == ["8.8.8.8"]
        assert p.lease_time == 7200
        assert p.domain_name == "legacy.example.net"


# ---------------------------------------------------------------------------
# Render — emits modern form
# ---------------------------------------------------------------------------


class TestJunosDHCPRender:
    def test_render_emits_modern_address_assignment_pool(self) -> None:
        intent = CanonicalIntent(
            source_vendor="test",
            source_format="test",
            dhcp_servers=[CanonicalDHCPPool(
                interface="ge-0/0/1.0",
                network="192.168.10.0/24",
                start_ip="192.168.10.100",
                end_ip="192.168.10.200",
                gateway="192.168.10.1",
                dns_servers=["8.8.8.8", "1.1.1.1"],
                lease_time=86400,
                domain_name="example.com",
            )],
        )
        out = render_intent(intent)
        # Modern grammar: address-assignment pool body
        assert "set access address-assignment pool" in out
        assert "family inet network 192.168.10.0/24" in out
        assert "family inet range" in out
        assert "low 192.168.10.100" in out
        assert "high 192.168.10.200" in out
        assert "dhcp-attributes router 192.168.10.1" in out
        assert "dhcp-attributes name-server 8.8.8.8" in out
        assert "dhcp-attributes name-server 1.1.1.1" in out
        assert "dhcp-attributes maximum-lease-time 86400" in out
        assert 'dhcp-attributes domain-name "example.com"' in out
        # And the dhcp-local-server group binding
        assert "set system services dhcp-local-server group" in out
        assert "interface ge-0/0/1.0" in out

    def test_render_skips_dhcp_local_server_when_no_interface(self) -> None:
        """When the canonical pool has no interface, only the
        address-assignment pool block emits.  The dhcp-local-server
        group binding requires a known interface."""
        intent = CanonicalIntent(
            source_vendor="test",
            source_format="test",
            dhcp_servers=[CanonicalDHCPPool(
                network="10.0.0.0/24",
                gateway="10.0.0.1",
            )],
        )
        out = render_intent(intent)
        assert "set access address-assignment pool" in out
        assert "set system services dhcp-local-server" not in out

    def test_render_no_dhcp_servers_no_block(self) -> None:
        """No pools -> no DHCP-related output."""
        intent = CanonicalIntent(
            source_vendor="test", source_format="test",
        )
        out = render_intent(intent)
        assert "address-assignment" not in out
        assert "dhcp-local-server" not in out

    def test_render_uses_stable_pool_name_from_interface(self) -> None:
        """When a canonical interface is present, the synthesised pool
        + group names derive from it deterministically (so two renders
        produce byte-identical output).  Without an interface, fall
        back to ``pool0`` / ``pool1`` based on list position."""
        intent = CanonicalIntent(
            source_vendor="test",
            source_format="test",
            dhcp_servers=[
                CanonicalDHCPPool(
                    interface="ge-0/0/1.0",
                    network="10.0.0.0/24",
                    gateway="10.0.0.1",
                ),
                CanonicalDHCPPool(
                    network="10.0.1.0/24",
                    gateway="10.0.1.1",
                ),
            ],
        )
        out_a = render_intent(intent)
        out_b = render_intent(intent)
        assert out_a == out_b
        # Pool 1 derives a name from its interface; pool 2 falls back
        # to the enumerated form.
        assert "pool1" in out_a or "pool0" in out_a


# ---------------------------------------------------------------------------
# Round-trip — same-vendor parse(render(parse(raw))) preservation
# ---------------------------------------------------------------------------


class TestJunosDHCPRoundTrip:
    def test_round_trip_preserves_all_fields(self) -> None:
        original = CanonicalDHCPPool(
            interface="ge-0/0/1",
            network="192.168.10.0/24",
            start_ip="192.168.10.100",
            end_ip="192.168.10.200",
            gateway="192.168.10.1",
            dns_servers=["8.8.8.8", "1.1.1.1"],
            lease_time=86400,
            domain_name="example.com",
        )
        intent = CanonicalIntent(
            source_vendor="test", source_format="test",
            dhcp_servers=[original],
        )
        rendered = render_intent(intent)
        assert "dhcp-local-server group pool_ge_0_0_1 interface ge-0/0/1.0\n" in rendered
        re_parsed = parse_intent(rendered)
        assert len(re_parsed.dhcp_servers) == 1
        rt = re_parsed.dhcp_servers[0]
        assert rt.network == original.network
        assert rt.start_ip == original.start_ip
        assert rt.end_ip == original.end_ip
        assert rt.gateway == original.gateway
        assert rt.dns_servers == original.dns_servers
        assert rt.lease_time == original.lease_time
        assert rt.domain_name == original.domain_name
        assert rt.interface == original.interface

    def test_render_render_byte_identical(self) -> None:
        """render(parse(render(intent))) is byte-identical to
        render(intent) — second render has nothing left to change."""
        intent = CanonicalIntent(
            source_vendor="test", source_format="test",
            dhcp_servers=[CanonicalDHCPPool(
                interface="ge-0/0/1",
                network="10.0.0.0/24",
                start_ip="10.0.0.100",
                end_ip="10.0.0.200",
                gateway="10.0.0.1",
                dns_servers=["1.1.1.1"],
                lease_time=3600,
                domain_name="corp.local",
            )],
        )
        first = render_intent(intent)
        second = render_intent(parse_intent(first))
        assert first == second


class TestTheGroupBindsAUnit:
    """``dhcp-local-server group <G> interface`` names a logical
    interface ("Junos requires the unit suffix on the interface
    binding", docs/vendor-references/mikrotik_routeros_to_juniper_junos/
    dhcp.md).  The tree keeps unit 0 in the device's record, so the
    parser reads ``ge-0/0/1.0`` as ``ge-0/0/1`` and the renderer
    writes ``ge-0/0/1`` as ``ge-0/0/1.0``.  Up to 0.8.2 the pool was
    on ``ge-0/0/1.0``, a name no interface record has, and a pool of
    another vendor was bound to the bare device."""

    _POOL = (
        "set access address-assignment pool P family inet network 192.0.2.0/24\n"
        "set access address-assignment pool P family inet range r1 low 192.0.2.10\n"
        "set access address-assignment pool P family inet range r1 high 192.0.2.99\n"
    )

    @pytest.mark.parametrize(
        ("lines", "bound", "held"),
        [
            pytest.param(
                "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
                "ge-0/0/1.0", "ge-0/0/1", id="unit 0 of a port",
            ),
            pytest.param(
                "set interfaces ge-0/0/1 vlan-tagging\n"
                "set interfaces ge-0/0/1 unit 0 vlan-id 10\n"
                "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
                "ge-0/0/1.0", "ge-0/0/1.0", id="a tagged unit 0, a record of its own",
            ),
            pytest.param(
                "set interfaces ge-0/0/1 vlan-tagging\n"
                "set interfaces ge-0/0/1 unit 100 vlan-id 100\n"
                "set interfaces ge-0/0/1 unit 100 family inet address 192.0.2.1/24\n",
                "ge-0/0/1.100", "ge-0/0/1.100", id="a unit above 0",
            ),
            pytest.param(
                "set interfaces irb unit 100 family inet address 192.0.2.1/24\n",
                "irb.100", "irb.100", id="an IRB unit",
            ),
            pytest.param(
                "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
                "ge-0/0/5.0", "ge-0/0/5", id="unit 0 of a port the config has no line for",
            ),
            pytest.param(
                "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n",
                "ge-0/0/5.100", "ge-0/0/5.100", id="a unit above 0 the config has no line for",
            ),
        ],
    )
    def test_the_pool_is_on_the_record_and_the_unit_is_written_back(
        self, lines: str, bound: str, held: str,
    ) -> None:
        raw = lines + self._POOL + f"set system services dhcp-local-server group P interface {bound}\n"
        tree = parse_intent(raw)
        assert [p.interface for p in tree.dhcp_servers] == [held]
        out = render_intent(tree)
        assert re.findall(r"(?m)^set system services dhcp-local-server group \S+ interface (\S+)$", out) == [bound]
        assert [p.interface for p in parse_intent(out).dhcp_servers] == [held]

    def test_another_vendors_pool_is_bound_to_unit_0(self) -> None:
        intent = CanonicalIntent(
            source_vendor="test", source_format="test",
            dhcp_servers=[CanonicalDHCPPool(interface="ge-0/0/2", network="10.0.0.0/24")],
        )
        assert "dhcp-local-server group pool_ge_0_0_2 interface ge-0/0/2.0\n" in render_intent(intent)

    @pytest.mark.parametrize(
        "target",
        ["arista_eos", "cisco_iosxe_cli", "fortigate_cli", "juniper_junos", "mikrotik_routeros", "opnsense"],
    )
    def test_the_pool_is_served_where_its_address_is(self, target: str) -> None:
        """On every target whose parser reads a pool's interface back,
        the pool is on the interface that holds its address, and no
        line says the output has no interface ``ge-0/0/1.0``."""
        raw = (
            "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
            + self._POOL
            + "set system services dhcp-local-server group P interface ge-0/0/1.0\n"
        )
        codec = get_codec(target)
        job = run_plan(get_codec("juniper_junos"), codec, raw, force=True)
        assert "ge-0/0/1.0" not in " ".join(job.warnings), target
        rendered = job.rendered or ""
        if target != "juniper_junos":
            assert "ge-0/0/1.0" not in rendered, target
        assert [p.interface for p in codec.parse(rendered).dhcp_servers] == ["ge-0/0/1"], target


# ---------------------------------------------------------------------------
# Cross-vendor: cisco_iosxe_cli source -> juniper_junos render
# ---------------------------------------------------------------------------


class TestCiscoToJunosDHCP:
    def test_cisco_source_dhcp_pool_renders_into_junos(self) -> None:
        raw = """\
ip dhcp pool USERS
 network 10.0.0.0 255.255.255.0
 default-router 10.0.0.1
 dns-server 10.0.0.4 8.8.8.8
 domain-name corp.local
 lease 1
!
"""
        intent = CiscoIOSXECLICodec().parse(raw)
        out = JunosCodec().render(intent)
        # Modern form, all key fields preserved
        assert "set access address-assignment pool" in out
        assert "family inet network 10.0.0.0/24" in out
        assert "dhcp-attributes router 10.0.0.1" in out
        assert "dhcp-attributes name-server 10.0.0.4" in out
        assert "dhcp-attributes name-server 8.8.8.8" in out
        assert 'dhcp-attributes domain-name "corp.local"' in out
        # Cisco "lease 1" = 1 day = 86400 seconds.
        assert "dhcp-attributes maximum-lease-time 86400" in out

    def test_a_lease_that_does_not_end(self) -> None:
        """Juniper's reference gives ``maximum-lease-time`` a range of
        30 through 4,294,967,295 seconds and calls it DHCP option 51,
        whose 0xffffffff RFC 2131 reserves for infinity."""
        raw = """\
ip dhcp pool USERS
 network 10.0.0.0 255.255.255.0
 lease infinite
!
"""
        out = JunosCodec().render(CiscoIOSXECLICodec().parse(raw))
        assert "dhcp-attributes maximum-lease-time 4294967295" in out
        assert [p.lease_time for p in parse_intent(out).dhcp_servers] == [0xFFFFFFFF]

    def test_cross_vendor_round_trip_preserves_pool(self) -> None:
        """cisco -> junos render -> junos parse: every CanonicalDHCPPool
        field that the cisco parser populated survives into the junos
        re-parsed canonical."""
        raw = """\
ip dhcp pool USERS
 network 10.0.0.0 255.255.255.0
 default-router 10.0.0.1
 dns-server 10.0.0.4
 domain-name corp.local
 lease 7
!
"""
        cisco_intent = CiscoIOSXECLICodec().parse(raw)
        junos_text = JunosCodec().render(cisco_intent)
        junos_intent = JunosCodec().parse(junos_text)
        assert len(junos_intent.dhcp_servers) == 1
        p = junos_intent.dhcp_servers[0]
        assert p.network == "10.0.0.0/24"
        assert p.gateway == "10.0.0.1"
        assert p.dns_servers == ["10.0.0.4"]
        assert p.domain_name == "corp.local"
        assert p.lease_time == 7 * 86400
