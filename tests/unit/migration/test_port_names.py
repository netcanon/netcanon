"""
Cross-vendor port-name translation — per-codec classify/format
symmetry + cross-codec mesh coverage.

This file is the canonical place to verify that:

1. Every codec's ``classify_port_name`` + ``format_port_identity`` pair
   round-trips its OWN vendor's native names (same-vendor identity).

2. Every (source, target) pair produces a sensible translation for
   common port-name forms (the mesh — catches regressions when a new
   codec lands or an existing codec's rules change).

3. The :func:`translate_port_names` orchestrator rewrites every
   place in :class:`CanonicalIntent` that stores a port name
   (``interfaces``, ``vlans[].tagged/untagged_ports``, ``lags[].members``,
   ``static_routes[].interface``, ``dhcp_servers[].interface``).

4. User-supplied rename_map overrides the auto-heuristic (Tier 2).

5. Warnings are emitted with specific advisory text for the complexity
   cases (breakout, hw_aggregate, loopback-into-Aruba, etc.).
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLAG,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
    CanonicalVxlan,
)
from netcanon.migration.canonical.port_names import (
    LAG_NUMBER_MAX_DIGITS,
    PortRenameResult,
    _only_referred_to,
    a_lag_by_its_number,
    build_port_rename_transform,
    translate_port_names,
)
from netcanon.migration.codecs.aruba_aoss import ArubaAOSSCodec
from netcanon.migration.codecs.cisco_iosxe_cli import CiscoIOSXECLICodec
from netcanon.migration.codecs.fortigate_cli import FortiGateCLICodec
from netcanon.migration.codecs.mikrotik_routeros import MikroTikRouterOSCodec
from netcanon.migration.codecs.opnsense import OPNsenseCodec
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------------
# Same-vendor round-trip: classify → format → should equal input
# ---------------------------------------------------------------------------


class TestCiscoClassifyFormat:
    CASES = [
        # Physical ports — every speed prefix.
        "FastEthernet0/1",
        "GigabitEthernet0/1",
        "GigabitEthernet1/0/24",
        "TenGigabitEthernet1/0/1",
        "TwentyFiveGigE1/1/1",
        "FortyGigabitEthernet1/1/1",
        "HundredGigE1/1/1",
        # Breakout (4-part notation).
        "TenGigabitEthernet1/1/1/1",
        "TenGigabitEthernet1/1/1/4",
        # App-hosting virtual (collides with regular gig on lossy
        # translation, preserved via meta hint).
        "AppGigabitEthernet1/0/1",
        # Logical kinds.
        "Port-channel1",
        "Port-channel99",
        "Vlan1",
        "Vlan4094",
        "Loopback0",
        "Loopback999",
        "Tunnel100",
        "VirtualPortGroup0",
    ]

    @pytest.mark.parametrize("name", CASES)
    def test_round_trip(self, name):
        c = CiscoIOSXECLICodec()
        ident = c.classify_port_name(name)
        assert c.format_port_identity(ident) == name, (
            f"Cisco classify→format drift for {name!r} "
            f"(identity={ident.model_dump()})"
        )

    def test_unknown_returns_unknown_kind(self):
        c = CiscoIOSXECLICodec()
        ident = c.classify_port_name("not-a-cisco-name")
        assert ident.kind == "unknown"
        assert ident.original == "not-a-cisco-name"


class TestArubaClassifyFormat:
    CASES = ["1", "24", "48", "1/1", "1/24", "2/48", "1/A1", "1/B24", "Trk1", "Trk99"]

    @pytest.mark.parametrize("name", CASES)
    def test_round_trip(self, name):
        a = ArubaAOSSCodec()
        ident = a.classify_port_name(name)
        assert a.format_port_identity(ident) == name


class TestMikroTikClassifyFormat:
    CASES = [
        "ether1", "ether24",
        "sfp-sfpplus1", "sfp-sfpplus4",
        "sfp1",
        "qsfpplus1", "qsfpplus1-2",
        "bond1",
        "lo", "loopback5",
        "wg1", "gre2", "ipip1",
        "bridge", "br-lan",
        "igb0.10",
    ]

    @pytest.mark.parametrize("name", CASES)
    def test_round_trip(self, name):
        m = MikroTikRouterOSCodec()
        ident = m.classify_port_name(name)
        back = m.format_port_identity(ident)
        # MikroTik VLAN subinterface renders under "bridge.N" when
        # parent hint missing — but with meta-preserving classify,
        # same-vendor round-trip keeps the parent.
        assert back == name


class TestOPNsenseClassifyFormat:
    CASES = ["igb0", "em1", "ix0", "re2", "bnxt0", "lagg0", "igb0.10", "lagg0.100", "lo0", "wg0", "gre1"]

    @pytest.mark.parametrize("name", CASES)
    def test_round_trip(self, name):
        o = OPNsenseCodec()
        ident = o.classify_port_name(name)
        assert o.format_port_identity(ident) == name


class TestFortiGateClassifyFormat:
    CASES = [
        "port1", "port24",
        "wan1", "wan2",
        "lan", "lan5",
        "internal", "internal3",
        "dmz1", "mgmt",
        "ssl.root", "gre1",
        "loopback0",
        # FG-60F / FG-61F bare-letter FortiLink defaults.  These are
        # documented in Fortinet's fast-path architecture doc for the
        # 60F/61F — the NPU-connected ports labelled A and B on the
        # front panel appear in the CLI as literal ``a`` / ``b``,
        # NOT as ``fortilink1`` / ``fortilink2``.  Same-vendor round-
        # trip must preserve the letter; cross-vendor targets see
        # them as physical ports via the fortigate_role=fortilink
        # meta hint.
        "a", "b",
    ]

    @pytest.mark.parametrize("name", CASES)
    def test_round_trip(self, name):
        f = FortiGateCLICodec()
        ident = f.classify_port_name(name)
        assert f.format_port_identity(ident) == name

    def test_fortilink_letter_classifies_as_physical(self):
        """``a`` and ``b`` on FG-60F must NOT fall through to unknown
        — the rename modal relies on kind=physical for correct
        profile-dropdown routing (access vs uplink split)."""
        f = FortiGateCLICodec()
        for letter in ("a", "b"):
            ident = f.classify_port_name(letter)
            assert ident.kind == "physical", (
                f"FG-60F bare ``{letter}`` must classify as physical, "
                f"got {ident.kind!r}"
            )
            assert ident.meta.get("fortigate_role") == "fortilink"
            assert (
                ident.meta.get("fortigate_fortilink_letter") == letter
            )

    def test_fortilink_letter_case_insensitive(self):
        """Classifier accepts ``A`` / ``B`` too (rare but seen in
        community posts where the front-panel label leaked into a
        pasted config)."""
        f = FortiGateCLICodec()
        for upper, lower in [("A", "a"), ("B", "b")]:
            ident = f.classify_port_name(upper)
            assert ident.kind == "physical"
            # Formatter normalises to lowercase — that's the canonical
            # form FortiOS writes.
            assert f.format_port_identity(ident) == lower


# ---------------------------------------------------------------------------
# The Cisco→Aruba /0/ strip — the exact case that motivated this feature
# ---------------------------------------------------------------------------


class TestCiscoToAruba:
    """The specific translation that surfaced this whole design.

    User's complaint: Cisco→Aruba translation preserved
    ``GigabitEthernet1/0/24`` verbatim instead of stripping the
    ``/0/`` middle digit for stacked Aruba switches.
    """

    @pytest.mark.parametrize("cisco,aruba", [
        ("GigabitEthernet1/0/1", "1/1"),
        ("GigabitEthernet1/0/24", "1/24"),
        ("TenGigabitEthernet1/0/1", "1/1"),
        ("TenGigabitEthernet2/0/48", "2/48"),
        ("GigabitEthernet0/1", "1"),   # standalone Cisco → bare Aruba port
        ("Port-channel1", "Trk1"),
        ("Port-channel10", "Trk10"),
    ])
    def test_translates(self, cisco, aruba):
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name(cisco)
        assert tgt.format_port_identity(ident) == aruba

    def test_uplink_module_returns_none_for_warning(self):
        """Non-zero middle digit = Cisco uplink module.  Aruba uses
        letter-prefix (A1/B1) for uplink ports which we can't infer.
        Must return None so the orchestrator flags it."""
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("FortyGigabitEthernet1/1/1")
        assert tgt.format_port_identity(ident) is None

    def test_breakout_returns_none_for_warning(self):
        """Cisco 4-part breakout notation can't be represented in
        AOS-S (no breakout concept).  Must flag."""
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("TenGigabitEthernet1/1/1/1")
        assert tgt.format_port_identity(ident) is None

    def test_loopback_maps_to_aos_s_loopback_form(self):
        """AOS-S 16.04+ DOES support `interface loopback <0-7>` per
        the Aruba Basic Operation Guide ("Managing loopback
        interfaces" chapter).  Loopback0 from a source vendor maps
        to AOS-S `loopback0`: loopback 0 takes addresses of its own,
        and a loopback keeps its number."""
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("Loopback0")
        assert tgt.format_port_identity(ident) == "loopback0"

    def test_loopback_indices_above_seven_return_none(self):
        """AOS-S only supports loopback 0-7; higher indices have
        no representation and must flag for operator review."""
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("Loopback42")
        assert tgt.format_port_identity(ident) is None

    def test_aruba_foreign_port_zero_maps_to_aos_port_one(self):
        """Source vendors with port=0 (OPNsense BSD device names like
        ``ixl0``/``igb0``/``em0``, Cisco ``GigabitEthernet0/0`` without
        Mgmt-vrf binding) map to Aruba ``"1"`` rather than being dropped.

        Finding #15 in user_smoke_findings.md: the previous
        ``port==0 -> None`` short-circuit silently lost foreign-source
        LAN IPs (OPNsense ``<lan><if>ixl0</if><ipaddr>...</ipaddr>``).

        The mgmt-kind path that DOES need to drop is exercised by
        Arista's ``Management1`` test below (kind=mgmt → ``"oobm"``)
        and by the wave-2 Mgmt-vrf cascade test
        (``test_mgmt_vrf_cascades_to_aruba_oobm``); a Cisco Gi0/0
        without Mgmt-vrf still arrives here with kind=physical and
        is handled by collapsing to ``"1"``.  The render-side
        collision detector (commit ``7d93085``) catches duplicate
        emission at output time when multiple foreign ports happen
        to collapse to the same Aruba name."""
        src = CiscoIOSXECLICodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("GigabitEthernet0/0")
        assert ident.port == 0
        assert ident.kind == "physical"
        # Cisco Gi0/0 without Mgmt-vrf binding lands as kind=physical
        # and now maps to AOS-S port "1" (was None pre-fix).
        assert tgt.format_port_identity(ident) == "1"

    def test_aruba_opnsense_ixl0_maps_to_aos_port_one(self):
        """OPNsense ``ixl0`` (Intel ixl driver, first NIC instance —
        the canonical LAN port for many supergate/protectli boxes) now
        maps to Aruba ``"1"`` instead of being silently dropped.

        Finding #15 root cause: every OPNsense BSD device name has
        port=0 for its first instance (igb0, em0, ix0, ixl0).  The
        previous Aruba ``port==0 -> None`` guard fired for all of
        them, dropping the LAN canonical interface (and its IP)
        before render was called.  Now the LAN IP survives the
        port-rename step and reaches Aruba's render path."""
        from netcanon.migration.codecs.opnsense.codec import (
            OPNsenseCodec,
        )
        src = OPNsenseCodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("ixl0")
        assert ident.port == 0
        assert ident.kind == "physical"
        assert tgt.format_port_identity(ident) == "1"

    def test_aruba_opnsense_igb0_maps_to_aos_port_one(self):
        """Same root-cause as ``ixl0`` but for the Intel igb driver
        (1G NIC, common on home / SOHO OPNsense deployments)."""
        from netcanon.migration.codecs.opnsense.codec import (
            OPNsenseCodec,
        )
        src = OPNsenseCodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("igb0")
        assert ident.port == 0
        assert ident.kind == "physical"
        assert tgt.format_port_identity(ident) == "1"

    def test_arista_management_maps_to_oobm(self):
        """Arista's ``Management1`` classifies as kind=mgmt; AOS-S
        has the dedicated `oobm` top-level block.  Formatter returns
        the sentinel name ``oobm`` so the renderer emits the right
        thing instead of silently dropping the interface (verified
        against Aruba MCG for AOS-S 16.10)."""
        from netcanon.migration.codecs.arista_eos.codec import (
            AristaEOSCodec,
        )
        src = AristaEOSCodec()
        tgt = ArubaAOSSCodec()
        ident = src.classify_port_name("Management1")
        assert ident.kind == "mgmt"
        assert tgt.format_port_identity(ident) == "oobm"


class TestSviAbsorption:
    """Codecs that render VLAN SVIs via VLAN-stanza absorption (Aruba
    AOS-S: ``vlan 11 / ip address X / exit``) have no port-name for
    SVIs — but the L3 state still reaches the target via the VLAN
    stanza render path.  The orchestrator should NOT emit a "no
    native representation" warning for these; the rename modal would
    otherwise list non-actionable review rows for something the
    codec handles correctly elsewhere."""

    def test_aruba_declares_absorbs_svi(self):
        assert ArubaAOSSCodec.absorbs_svi_into_vlan is True

    def test_non_absorbing_codecs_default_false(self):
        # MikroTik, OPNsense, FortiGate render VLANs as standalone
        # interfaces with their own port names, not via absorption.
        assert MikroTikRouterOSCodec.absorbs_svi_into_vlan is False
        assert OPNsenseCodec.absorbs_svi_into_vlan is False
        assert FortiGateCLICodec.absorbs_svi_into_vlan is False
        assert CiscoIOSXECLICodec.absorbs_svi_into_vlan is False

    def test_svi_warning_suppressed_when_target_absorbs(self):
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="Vlan11"),
                CanonicalInterface(name="Vlan100"),
                # Non-SVI kinds must still translate without warning
                # IF the target codec has a representation.  Aruba
                # AOS-S 16.04+ supports `interface loopback <0-7>`
                # so Loopback0 maps cleanly to `loopback1`.  Use a
                # tunnel name (no AOS-S equivalent) for the warn-
                # path coverage.
                CanonicalInterface(name="Loopback0"),
                CanonicalInterface(name="Tunnel99"),
            ],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
        )
        # SVIs: no warning, name left verbatim (absorbed into VLAN stanza).
        assert not any("Vlan11" in w for w in result.warnings)
        assert not any("Vlan100" in w for w in result.warnings)
        # Loopback maps cleanly (AOS-S supports loopback) — no warning.
        assert not any("Loopback0" in w for w in result.warnings)
        assert result.applied.get("Loopback0") == "loopback0"
        # Tunnel still warns (AOS-S has no tunnel concept) — regression
        # coverage for "we didn't accidentally silence everything".
        assert any("Tunnel99" in w and "tunnel" in w for w in result.warnings)

    def test_svi_renames_cleanly_when_target_has_native_form(self):
        """FortiGate doesn't absorb SVIs into the VLAN stanza (vlan
        child interfaces are separate ``edit "vlan<id>"`` entries),
        but it DOES have a deterministic native name shape for SVI
        identities: ``vlan<id>``.  Cross-vendor source SVIs (Cisco
        ``Vlan99``, OPNsense ``vlan0.99``) format to the same
        ``vlan99`` post-rename, carrying their ``ipv4_addresses``
        through the rename pass so the FortiGate render's
        ``_build_vlan_children`` synthesis can absorb the IP via the
        sibling-iface walk (Finding 5 in user_smoke_findings.md).
        Result: no "no native representation" warning, name applied
        directly.  Mirrors :func:`test_svi_warning_suppressed_when_
        target_absorbs` for absorbing targets — both paths suppress
        the warning, just for different reasons."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="Vlan99")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), FortiGateCLICodec(),
        )
        assert not any("Vlan99" in w for w in result.warnings)
        assert result.applied.get("Vlan99") == "vlan99"


class TestDropSemantic:
    """Entries with ``None`` value in the rename map DROP the source
    interface from the canonical tree before render.  Cascade sweep
    removes references from vlans/lags/routes/dhcp so the rendered
    output has no dangling pointers to the dropped name."""

    def _build_cat9300ish_intent(self):
        from netcanon.migration.canonical.intent import (
            CanonicalDHCPPool,
            CanonicalIntent,
            CanonicalInterface,
            CanonicalLAG,
            CanonicalStaticRoute,
            CanonicalVlan,
        )
        return CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                CanonicalInterface(name="AppGigabitEthernet1/0/1"),
                CanonicalInterface(
                    name="GigabitEthernet1/0/2",
                    lag_member_of="Port-channel1",
                ),
            ],
            vlans=[
                CanonicalVlan(
                    id=10, name="users",
                    tagged_ports=[
                        "GigabitEthernet1/0/1",
                        "AppGigabitEthernet1/0/1",
                    ],
                    untagged_ports=["GigabitEthernet1/0/2"],
                ),
            ],
            lags=[CanonicalLAG(name="Port-channel1", members=["GigabitEthernet1/0/2"])],
            static_routes=[
                CanonicalStaticRoute(
                    destination="0.0.0.0/0",
                    interface="AppGigabitEthernet1/0/1",
                ),
            ],
            dhcp_servers=[
                CanonicalDHCPPool(interface="AppGigabitEthernet1/0/1"),
            ],
        )

    def test_drop_removes_interface_from_tree(self):
        intent = self._build_cat9300ish_intent()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"AppGigabitEthernet1/0/1": None},
        )
        # Interface gone.
        names = [i.name for i in intent.interfaces]
        assert "AppGigabitEthernet1/0/1" not in names
        # Dropped set echoed in result.
        assert "AppGigabitEthernet1/0/1" in result.dropped

    def test_drop_cascades_to_vlan_port_lists(self):
        intent = self._build_cat9300ish_intent()
        translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"AppGigabitEthernet1/0/1": None},
        )
        vlan10 = next(v for v in intent.vlans if v.id == 10)
        # Gi1/0/1 still in tagged_ports (renamed to 1/1).
        assert "1/1" in vlan10.tagged_ports
        # AppGig dropped; NO reference in any VLAN list.
        for vlan in intent.vlans:
            for p in vlan.tagged_ports + vlan.untagged_ports:
                assert "AppGigabitEthernet" not in p

    def test_drop_cascades_to_static_routes_and_dhcp(self):
        intent = self._build_cat9300ish_intent()
        translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"AppGigabitEthernet1/0/1": None},
        )
        # Static route + DHCP pool pointing at the dropped interface
        # are deleted entirely (no dangling pointer).
        assert len(intent.static_routes) == 0
        assert len(intent.dhcp_servers) == 0

    def test_drop_cascades_to_lag_membership(self):
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
            CanonicalLAG,
        )
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(
                    name="Gi1/0/1", lag_member_of="Port-channel1",
                ),
            ],
            lags=[
                CanonicalLAG(name="Port-channel1", members=["Gi1/0/1"]),
            ],
        )
        translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"Port-channel1": None},
        )
        # LAG gone.
        assert len(intent.lags) == 0
        # Member interface's lag_member_of back-reference cleared.
        assert intent.interfaces[0].lag_member_of is None

    def test_drop_does_not_warn(self):
        """Dropped names emit NO warning — the operator deliberately
        chose not to render this.  Different from 'no target
        equivalent' (which DOES warn).  Warning noise is the whole
        point of having explicit drop."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="Loopback0")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"Loopback0": None},
        )
        # No warning for the dropped Loopback0 — normally would warn
        # ("Aruba has no loopback") but the drop signals intent.
        assert not any("Loopback0" in w for w in result.warnings)
        assert "Loopback0" in result.dropped


# ---------------------------------------------------------------------------
# Cross-codec mesh: every (source, target) pair produces a result
# ---------------------------------------------------------------------------


CODECS = {
    "cisco": CiscoIOSXECLICodec(),
    "aruba": ArubaAOSSCodec(),
    "mikrotik": MikroTikRouterOSCodec(),
    "opnsense": OPNsenseCodec(),
    "fortigate": FortiGateCLICodec(),
}


class TestMesh:
    """Sanity mesh: every codec's classifier sees a recognisable
    sample in its own vendor convention; every target codec either
    returns a string or None (no exceptions, no garbage)."""

    SAMPLES = {
        "cisco": "GigabitEthernet1/0/1",
        "aruba": "1/1",
        "mikrotik": "ether1",
        "opnsense": "igb0",
        "fortigate": "port1",
    }

    @pytest.mark.parametrize("src_name", list(CODECS))
    @pytest.mark.parametrize("tgt_name", list(CODECS))
    def test_every_pair(self, src_name, tgt_name):
        src = CODECS[src_name]
        tgt = CODECS[tgt_name]
        ident = src.classify_port_name(self.SAMPLES[src_name])
        result = tgt.format_port_identity(ident)
        assert result is None or isinstance(result, str)

    def test_every_source_classifies_as_physical(self):
        """Every vendor's representative port name must classify as
        kind='physical' by its own codec — if it falls through to
        unknown, the regex needs fixing."""
        for name, sample in self.SAMPLES.items():
            codec = CODECS[name]
            ident = codec.classify_port_name(sample)
            assert ident.kind == "physical", (
                f"{name} sample {sample!r} classified as "
                f"{ident.kind}, expected physical"
            )


# ---------------------------------------------------------------------------
# Orchestrator — translate_port_names mutates every port-name field
# ---------------------------------------------------------------------------


def _cisco_intent_with_lag():
    """Build a CanonicalIntent that exercises every field where a port
    name might appear: interface names, VLAN membership, LAG members +
    name, interface lag_member_of, static-route interface, DHCP pool
    interface."""
    return CanonicalIntent(
        hostname="test-sw",
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet1/0/1",
                switchport_mode="access",
                access_vlan=10,
            ),
            CanonicalInterface(
                name="GigabitEthernet1/0/2",
                switchport_mode="trunk",
                trunk_allowed_vlans=[10, 20],
                lag_member_of="Port-channel1",
            ),
            CanonicalInterface(
                name="GigabitEthernet1/0/3",
                lag_member_of="Port-channel1",
            ),
            CanonicalInterface(name="Vlan10"),
            CanonicalInterface(name="Loopback0"),
        ],
        vlans=[
            CanonicalVlan(
                id=10,
                name="users",
                untagged_ports=["GigabitEthernet1/0/1"],
                tagged_ports=["GigabitEthernet1/0/2"],
            ),
            CanonicalVlan(
                id=20,
                name="servers",
                tagged_ports=["GigabitEthernet1/0/2"],
            ),
        ],
        lags=[
            CanonicalLAG(
                name="Port-channel1",
                members=["GigabitEthernet1/0/2", "GigabitEthernet1/0/3"],
            ),
        ],
        static_routes=[
            CanonicalStaticRoute(
                destination="10.0.0.0/8",
                gateway="",
                interface="GigabitEthernet1/0/1",
            ),
        ],
        dhcp_servers=[
            CanonicalDHCPPool(interface="Vlan10", network="192.168.10.0/24"),
        ],
    )


class TestOrchestrator:
    def test_rewrites_every_port_name_field(self):
        intent = _cisco_intent_with_lag()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            strip_unmappable=False,  # keep verbatim for reference checks
        )

        # Interfaces — physical ones rewritten; Vlan10 stays verbatim
        # (SVI has no AOS-S port-name form — the Aruba renderer handles
        # VLAN L3 via the VLAN stanza itself).  Loopback0 is AOS-S
        # `loopback0` (16.04+ supports `interface loopback <0-7>`, and
        # loopback 0 takes addresses of its own).
        names = [i.name for i in intent.interfaces]
        assert "1/1" in names
        assert "1/2" in names
        assert "1/3" in names
        # Vlan10 stays verbatim.
        assert "Vlan10" in names
        # Loopback0 → loopback0: the number is kept.
        assert "loopback0" in names
        assert "Loopback0" not in names

        # VLAN port lists rewritten consistently.
        vlan10 = next(v for v in intent.vlans if v.id == 10)
        assert vlan10.untagged_ports == ["1/1"]
        assert vlan10.tagged_ports == ["1/2"]

        # LAG name + members rewritten.
        lag = intent.lags[0]
        assert lag.name == "Trk1"
        assert lag.members == ["1/2", "1/3"]

        # Interface's lag_member_of updated.
        iface2 = next(i for i in intent.interfaces if i.name == "1/2")
        assert iface2.lag_member_of == "Trk1"

        # Static-route interface rewritten.
        assert intent.static_routes[0].interface == "1/1"

        # Applied map includes the rewrites.
        assert result.applied["GigabitEthernet1/0/1"] == "1/1"
        assert result.applied["Port-channel1"] == "Trk1"

        # Warnings: SVI (Vlan10) is NOT warned about because Aruba
        # absorbs SVI L3 into the VLAN stanza.  Loopback0 is NOT
        # warned about because AOS-S 16.04+ supports
        # `interface loopback <N>` and the formatter maps it cleanly
        # to `loopback1` — see TestSviAbsorption for the suppression
        # rule and the dedicated loopback tests for the mapping.
        assert not any("Vlan10" in w for w in result.warnings)
        assert not any("Loopback0" in w for w in result.warnings)

    def test_user_rename_map_wins_over_auto(self):
        intent = _cisco_intent_with_lag()
        # User says: actually map Gi1/0/1 to 2/A1 (uplink on stack 2)
        user_map = {"GigabitEthernet1/0/1": "2/A1"}
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map=user_map,
        )
        # User override wins.
        assert intent.interfaces[0].name == "2/A1"
        # Other ports still auto-translated.
        assert intent.interfaces[1].name == "1/2"
        assert result.applied["GigabitEthernet1/0/1"] == "2/A1"
        assert result.applied["GigabitEthernet1/0/2"] == "1/2"

    def test_transform_factory_returns_usable_pair(self):
        """``build_port_rename_transform`` returns a (callable, result)
        pair that fits the existing transforms= signature and
        accumulates warnings across invocations."""
        transform, result = build_port_rename_transform(
            CiscoIOSXECLICodec(), ArubaAOSSCodec(),
        )
        intent = _cisco_intent_with_lag()
        transform(intent)
        assert intent.interfaces[0].name == "1/1"
        assert "GigabitEthernet1/0/1" in result.applied
        # Loopback0 maps cleanly to AOS-S `loopback0` — no warning,
        # not auto-dropped.  SVI Vlan10 suppressed because Aruba
        # absorbs SVI into VLAN stanza.
        assert not any("Loopback0" in w for w in result.warnings)
        assert "Loopback0" not in result.dropped
        assert result.applied.get("Loopback0") == "loopback0"


class TestAutoDropUnmappable:
    """Default behaviour (``strip_unmappable=True``): when the auto-
    heuristic can't translate a name (target codec's
    ``format_port_identity`` returns None), the source name is
    AUTO-DROPPED from the canonical tree instead of leaking verbatim
    into the rendered output.  Operator can still override with a
    user rename map, or use the Tier 3 UI's "keep verbatim" link."""

    def test_auto_drops_unmappable_by_default(self):
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                # Aruba uplink module (non-zero middle digit) — no
                # auto-translation possible.
                CanonicalInterface(name="FortyGigabitEthernet1/1/1"),
                # Tunnel — AOS-S has no tunnel concept (verified
                # against Aruba 16.10/16.11 docs).  Loopback was
                # previously the unmappable case here but AOS-S
                # 16.04+ supports `interface loopback <N>`, so it
                # now translates cleanly to `loopback1`.
                CanonicalInterface(name="Tunnel99"),
            ],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
        )
        names = [i.name for i in intent.interfaces]
        # Successfully auto-translated: stays (renamed).
        assert "1/1" in names
        # Unmappable: auto-dropped.
        assert "FortyGigabitEthernet1/1/1" not in names
        assert "Tunnel99" not in names
        # Dropped set reflects the auto-drops.
        assert "FortyGigabitEthernet1/1/1" in result.dropped
        assert "Tunnel99" in result.dropped
        # Warnings still fire so the operator sees what happened.
        assert any("FortyGigabitEthernet1/1/1" in w for w in result.warnings)
        assert any("Tunnel99" in w for w in result.warnings)

    def test_strip_unmappable_false_keeps_verbatim(self):
        """Opt-out: ``strip_unmappable=False`` preserves legacy
        leave-verbatim behaviour.  Used by API callers that need
        to inspect unmapped names before deciding what to do."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="FortyGigabitEthernet1/1/1")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            strip_unmappable=False,
        )
        # Name preserved in canonical tree.
        assert intent.interfaces[0].name == "FortyGigabitEthernet1/1/1"
        # Warning still fires (we didn't translate it).
        assert any("FortyGigabitEthernet1/1/1" in w for w in result.warnings)
        # Not auto-dropped.
        assert "FortyGigabitEthernet1/1/1" not in result.dropped

    @pytest.mark.parametrize(("name", "says"), [
        ("FortyGigabitEthernet1/1/1",
         "aruba_aoss: no native representation for physical "
         "'FortyGigabitEthernet1/1/1' (source cisco_iosxe_cli); "),
        # AOS-S has loopbacks 0 to 7.
        ("Loopback9",
         "aruba_aoss: cisco_iosxe_cli loopback 'Loopback9' has no native "
         "representation; "),
    ])
    @pytest.mark.parametrize(("strip", "became"), [
        (True, "dropped, so it is not in the output."),
        (False, "left verbatim."),
    ])
    def test_the_warning_says_what_became_of_the_name(self, name, says, strip, became):
        """Up to 0.9.0 the line ended "left verbatim" over an interface
        that was dropped, on every path a job takes."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(interfaces=[CanonicalInterface(name=name)])
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(), strip_unmappable=strip,
        )
        assert result.warnings == [says + became]
        assert [i.name for i in intent.interfaces] == ([] if strip else [name])

    def test_a_job_says_a_dropped_interface_is_dropped(self):
        """The whole path of a job: the line is read beside the output."""
        text = (
            "/interface bridge\nadd name=br-a\n"
            "/ip address\nadd address=192.0.2.1/24 interface=br-a\n"
        )
        for target in ("cisco_nxos", "juniper_junos", "vyos"):
            job = run_plan_with_checked_names(
                get_codec("mikrotik_routeros"), get_codec(target), text, port_rename_map={},
            )
            assert job.port_drops == ["br-a"]
            assert (
                f"{target}: no native representation for virtual 'br-a' "
                f"(source mikrotik_routeros); dropped, so it is not in the output."
            ) in job.warnings
            assert not [line for line in job.warnings if "left verbatim" in line]
            assert "192.0.2.1" not in (job.rendered or "")

    def test_verbatim_user_override_beats_auto_drop(self):
        """Operators who explicitly want to keep an unmappable name
        verbatim can supply a no-op rename (``{name: name}``) — the
        user map wins over auto-drop."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
        )
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="FortyGigabitEthernet1/1/1")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"FortyGigabitEthernet1/1/1": "FortyGigabitEthernet1/1/1"},
        )
        # User override applied → name preserved, no drop.
        assert intent.interfaces[0].name == "FortyGigabitEthernet1/1/1"
        assert "FortyGigabitEthernet1/1/1" not in result.dropped

    def test_svi_absorbed_not_auto_dropped(self):
        """SVIs that the target codec absorbs into the VLAN stanza
        are a special case — neither warned nor auto-dropped.  The
        L3 data still reaches the target via the VLAN render path."""
        from netcanon.migration.canonical.intent import (
            CanonicalIntent,
            CanonicalInterface,
            CanonicalVlan,
        )
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="Vlan11")],
            vlans=[CanonicalVlan(id=11, name="mgmt")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
        )
        # Name stays verbatim (no port-name rename), NO auto-drop.
        assert "Vlan11" in [i.name for i in intent.interfaces]
        assert "Vlan11" not in result.dropped
        assert not any("Vlan11" in w for w in result.warnings)


class TestHwSwitchMemberAdvisory:
    """A port the source config lists as a port of a hardware switch
    draws a soft positional-mapping advisory on CROSS-vendor
    translation -- blind-audit ``65f9c01`` finding #7.

    The bare ``internal`` / ``lan`` aggregate already warns (kind=
    hw_aggregate).  A member maps to a positional target name and the
    L2-fabric membership does not go with it, so the translator says so
    beside the rename -- only cross-vendor (same-vendor round-trips
    keep the name).  Membership is what the tree says
    (``CanonicalInterface.hardware_switch_member``, which the FortiOS
    parser reads from ``config system virtual-switch``), never the
    port's name: read from the name, a routed ``internal1`` with an
    address of its own drew the advisory too.
    """

    def test_the_name_alone_flags_nothing(self):
        """No identity the classifier makes carries membership: a name
        does not say whether the config made the port a member."""
        f = FortiGateCLICodec()
        for name in ("internal3", "internal1", "lan2", "lan5", "port5"):
            ident = f.classify_port_name(name)
            assert ident.kind == "physical", name
            assert "hw_switch_member" not in type(ident).model_fields
        # The bare aggregate stays hw_aggregate (its own warning path).
        for bare in ("internal", "lan"):
            assert f.classify_port_name(bare).kind == "hw_aggregate", bare

    def test_member_advisory_fires_cross_vendor(self):
        """A listed member → MikroTik: rename SUCCEEDS (positional
        ``etherN``) AND a hardware-switch advisory rides alongside it."""
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="internal3", hardware_switch_member=True),
                CanonicalInterface(name="lan2", hardware_switch_member=True),
            ],
        )
        result = translate_port_names(
            intent, FortiGateCLICodec(), MikroTikRouterOSCodec(),
        )
        # Rename still happened — the port IS real, just positionally
        # mapped; it is NOT dropped.
        assert "internal3" in result.applied
        assert "internal3" not in result.dropped
        assert "lan2" in result.applied
        # The advisory names the source port + the hardware-switch loss.
        assert any(
            "internal3" in w and "hardware-switch" in w
            for w in result.warnings
        ), result.warnings
        assert any(
            "lan2" in w and "hardware-switch" in w for w in result.warnings
        ), result.warnings

    def test_a_port_named_like_a_member_and_not_listed_draws_none(self):
        """``internal3`` and ``lan2`` that the config does not list as
        ports of a switch are routed ports: no advisory."""
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="internal3"),
                CanonicalInterface(name="lan2"),
            ],
        )
        result = translate_port_names(
            intent, FortiGateCLICodec(), MikroTikRouterOSCodec(),
        )
        assert "internal3" in result.applied
        assert not any("hardware-switch" in w for w in result.warnings), result.warnings

    def test_a_listed_port_of_any_name_draws_it(self):
        """``port5`` listed as a port of a switch is a member, whatever
        its name."""
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="port5", hardware_switch_member=True)],
        )
        result = translate_port_names(
            intent, FortiGateCLICodec(), MikroTikRouterOSCodec(),
        )
        assert any(
            "port5" in w and "hardware-switch" in w for w in result.warnings
        ), result.warnings

    def test_no_advisory_same_vendor_round_trip(self):
        """FortiGate → FortiGate reproduces ``internal3`` losslessly, so
        no advisory (would be spurious noise)."""
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="internal3", hardware_switch_member=True)],
        )
        result = translate_port_names(
            intent, FortiGateCLICodec(), FortiGateCLICodec(),
        )
        assert intent.interfaces[0].name == "internal3"
        assert not any("hardware-switch" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# Integration: run_plan_with_rename against the real Cat 9300-24UX fixture
# ---------------------------------------------------------------------------


class TestCat9300ToAruba:
    """End-to-end: take the real user-contributed Cat 9300-24UX
    capture, translate to AOS-S, verify the interface names get
    properly rewritten and the warnings surface the untranslatable
    cases.  This is the integration proof for the whole feature.
    """

    FIXTURE_PATH = (
        "tests/fixtures/real/cisco_iosxe/user_contrib_cat9300_iosxe1712.txt"
    )

    def test_run_plan_with_rename_produces_aruba_port_names(self):
        from pathlib import Path

        from netcanon.services.migration_pipeline import run_plan_with_rename

        raw = Path(self.FIXTURE_PATH).read_text(encoding="utf-8")
        job = run_plan_with_rename(
            CiscoIOSXECLICodec(), ArubaAOSSCodec(), raw,
        )

        # Some ports SHOULD have been rewritten.  Spot-check the
        # canonical trunk ports from the fixture.
        assert "TenGigabitEthernet1/0/1" in job.port_renames
        assert job.port_renames["TenGigabitEthernet1/0/1"] == "1/1"
        assert "Port-channel1" in job.port_renames
        assert job.port_renames["Port-channel1"] == "Trk1"

        # Breakout / uplink / loopback / SVI cases produce warnings.
        warnings_text = "\n".join(job.warnings)
        # Cat 9300-24UX has a Gi0/0 Mgmt-vrf port (0/0 is NOT a
        # breakout, it's the mgmt port) and various multi-type ports.
        # Loopback warning — if the fixture has no Loopback lines
        # this may not fire; keep it loose.
        # At minimum the uplink-module Gi1/1/x ports should warn:
        assert any(
            "1/1/" in w or "1/1/1" in w or "FortyGigabit" in w
            or "TwentyFiveGigE" in w or "GigabitEthernet1/1/" in w
            for w in job.warnings
        ), f"expected uplink-module warning; got:\n{warnings_text}"

    def test_user_map_unblocks_flagged_uplinks(self):
        """When the orchestrator flags an uplink port it can't
        auto-resolve, the user can supply a rename_map entry to pin
        the target name.  The warning for that port goes away."""
        from pathlib import Path

        from netcanon.services.migration_pipeline import run_plan_with_rename

        raw = Path(self.FIXTURE_PATH).read_text(encoding="utf-8")
        user_map = {
            # Pin the uplink ports to specific Aruba letter slots.
            "FortyGigabitEthernet1/1/1": "1/A1",
            "FortyGigabitEthernet1/1/2": "1/A2",
        }
        job = run_plan_with_rename(
            CiscoIOSXECLICodec(), ArubaAOSSCodec(), raw,
            port_rename_map=user_map,
        )
        # User override applied.
        assert job.port_renames.get("FortyGigabitEthernet1/1/1") == "1/A1"
        assert job.port_renames.get("FortyGigabitEthernet1/1/2") == "1/A2"


class TestNonCanonicalIntentTreeIsNoOp:
    """Regression guard: :func:`translate_port_names` must gracefully
    handle trees that aren't :class:`CanonicalIntent` — specifically
    the reference mock codec's plain dict shape.  Without this guard
    the orchestrator crashes with
    ``AttributeError: 'dict' object has no attribute 'interfaces'``
    and the pipeline surfaces a spurious ``status: failed`` job (the
    UI always opts into the rename-aware pipeline via
    ``port_rename_map: {}``, so every mock→mock translation from the
    browser hit this path before the guard landed)."""

    def test_plain_dict_tree_returns_empty_result(self):
        from netcanon.migration.codecs.registry import get_codec
        mock = get_codec("mock")
        # Mock codec returns a plain dict from parse() — mimics any
        # future back-compat codec that predates the canonical intent.
        tree = {"/unsafe/kernel_module": "rootkit"}
        result = translate_port_names(tree, mock, mock, rename_map={})
        assert result.applied == {}
        assert result.warnings == []
        assert result.dropped == []

    def test_run_plan_with_rename_passes_through_mock_tree(self):
        """End-to-end: a mock→mock plan with an unsafe path in the
        input must reach ``partial`` (validate blocks on unsupported)
        rather than ``failed``.  This is the exact path the web UI
        hits because it always sends ``port_rename_map: {}`` to opt
        into the rename-aware pipeline."""
        from netcanon.migration.codecs.registry import get_codec
        from netcanon.services.migration_pipeline import run_plan_with_rename

        mock = get_codec("mock")
        raw = '{"/unsafe/kernel_module": "rootkit"}'
        job = run_plan_with_rename(mock, mock, raw, port_rename_map={})
        # Parse succeeded, render succeeded; validate flagged block
        # severity → job status is ``partial`` (terminal-but-unsafe).
        assert job.status.value == "partial"
        assert job.rendered  # the (unsafe) rendered output is present
        assert job.port_renames == {}
        assert job.warnings == []


class TestAbsentKeyDropHonesty:
    """Drop/rename keys for ports absent from the tree warn + aren't
    over-reported as ``dropped`` (#49b)."""

    def test_absent_drop_key_warns_not_reported(self):
        # Same-vendor so nothing is auto-dropped as unmappable; the only drop
        # candidate is the (absent) map key.
        intent = CanonicalIntent(
            interfaces=[CanonicalInterface(name="GigabitEthernet0/1")],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={"GigabitEthernet9/9": None},
        )
        assert result.dropped == []
        assert any(
            "GigabitEthernet9/9" in w and "does not exist" in w
            for w in result.warnings
        )

    def test_present_drop_key_still_reported(self):
        # Regression guard against over-correcting: a drop for a port that
        # DOES exist is still reported + removed.
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet0/1"),
                CanonicalInterface(name="GigabitEthernet0/2"),
            ],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={"GigabitEthernet0/2": None},
        )
        assert result.dropped == ["GigabitEthernet0/2"]
        assert [i.name for i in intent.interfaces] == ["GigabitEthernet0/1"]


class TestRenameOntoDroppedName:
    """(#6) Renaming A onto B while dropping B must keep the renamed
    survivor: user drops are stripped BEFORE the rename sweep, so the
    post-rename tree isn't re-filtered against the (reused) source name."""

    def test_rename_onto_dropped_target_keeps_survivor(self):
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                CanonicalInterface(name="GigabitEthernet1/0/2"),
            ],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={
                "GigabitEthernet1/0/1": "GigabitEthernet1/0/2",
                "GigabitEthernet1/0/2": None,
            },
        )
        # Pre-fix: BOTH interfaces were deleted (0 survivors) while
        # ``applied`` still claimed the rename landed.
        assert [i.name for i in intent.interfaces] == ["GigabitEthernet1/0/2"]
        assert result.applied == {
            "GigabitEthernet1/0/1": "GigabitEthernet1/0/2"
        }
        assert result.dropped == ["GigabitEthernet1/0/2"]


class TestCrossReferenceRewrite:
    """(#3) The rename sweep must rewrite VRRP ``track_interfaces`` and
    VXLAN ``source_interface`` — else a cross-vendor rename leaves dangling
    references (failover silently disabled, VTEP binding broken)."""

    def _tree(self):
        return CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                CanonicalInterface(
                    name="Vlan10",
                    vrrp_groups=[
                        CanonicalVRRPGroup(
                            group_id=10,
                            virtual_ips=["10.0.0.1"],
                            track_interfaces=["GigabitEthernet1/0/1"],
                        )
                    ],
                ),
            ],
            vxlan_vnis=[
                CanonicalVxlan(
                    vlan_id=10, vni=10010, source_interface="Loopback0"
                )
            ],
        )

    def test_rename_rewrites_track_and_source(self):
        intent = self._tree()
        translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={
                "GigabitEthernet1/0/1": "TenGigabitEthernet1/0/1",
                "Loopback0": "Loopback5",
            },
        )
        vlan_if = next(i for i in intent.interfaces if i.name == "Vlan10")
        assert vlan_if.vrrp_groups[0].track_interfaces == [
            "TenGigabitEthernet1/0/1"
        ]
        assert intent.vxlan_vnis[0].source_interface == "Loopback5"

    def test_drop_clears_track_and_source(self):
        intent = self._tree()
        translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={"GigabitEthernet1/0/1": None, "Loopback0": None},
        )
        vlan_if = next(i for i in intent.interfaces if i.name == "Vlan10")
        # Dangling references removed rather than left pointing at a
        # now-deleted interface.
        assert vlan_if.vrrp_groups[0].track_interfaces == []
        assert intent.vxlan_vnis[0].source_interface == ""


class TestGroupContentFlattenedOnRename:
    """(#4) Verbatim apply-group bodies must be cleared once a rename/drop
    is applied — else the target render re-emits the group body under the
    PRE-rename name, resurrecting the interface with the same IP."""

    def _tree(self):
        return CanonicalIntent(
            interfaces=[CanonicalInterface(name="GigabitEthernet1/0/1")],
            apply_groups=["G"],
            group_content={
                "G": [["interfaces", "GigabitEthernet1/0/1", "x"]]
            },
        )

    def test_rename_clears_group_content_and_warns(self):
        intent = self._tree()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={"GigabitEthernet1/0/1": "TenGigabitEthernet1/0/1"},
        )
        assert intent.group_content == {}
        assert intent.apply_groups == []
        (said,) = [w for w in result.warnings if "apply-group" in w]
        # Not that nothing is lost: a statement no reader takes is.
        assert "what was read of them is in the output" in said
        assert said.endswith("Look at them in the source for a setting that is in no output")

    def test_noop_keeps_group_content(self):
        # No rename applied (identity map) → verbatim bodies preserved for
        # same-vendor round-trip fidelity.
        intent = self._tree()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), CiscoIOSXECLICodec(),
            rename_map={},
        )
        assert intent.group_content != {}
        assert intent.apply_groups == ["G"]
        assert not any("apply-group" in w for w in result.warnings)


# ---------------------------------------------------------------------------
# What was left as the source config has it, said as data
# ---------------------------------------------------------------------------


class TestNamesLeftAsTheyWere:
    """``PortRenameResult.untranslated``.  A name the classifier
    cannot read stays in the tree under the source vendor's name, and
    a warning line was all that said so -- nothing a caller can hold a
    job for."""

    @staticmethod
    def _tree() -> CanonicalIntent:
        """Three names the IOS-XE classifier does not read where the
        config CONFIGURES something (an interface, a VLAN member, a
        LAG member), and two where it only refers to one.  And the
        route that discards, whose ``Null0`` names no interface and is
        not handed to the classifier at all."""
        return CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                CanonicalInterface(name="GigabitEthernet1"),
                CanonicalInterface(name="Vlan10", interface_type="ianaift:l3ipvlan"),
            ],
            vlans=[
                CanonicalVlan(id=10, untagged_ports=["GigabitEthernet1/0/1", "Async1"]),
            ],
            lags=[CanonicalLAG(name="Port-channel1", members=["Cable"])],
            static_routes=[
                CanonicalStaticRoute(destination="10.0.0.0/8", gateway="", interface="Null0"),
                CanonicalStaticRoute(
                    destination="10.9.0.0/16", gateway="", interface="GigabitEthernet1",
                ),
                CanonicalStaticRoute(destination="10.7.0.0/16", gateway="", interface="Dialer1"),
            ],
            dhcp_servers=[CanonicalDHCPPool(interface="lan-zone", network="192.168.10.0/24")],
        )

    def test_each_is_listed_in_order(self):
        intent = self._tree()
        result = translate_port_names(intent, CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert result.untranslated == ["GigabitEthernet1", "Async1", "Cable"]
        for name in result.untranslated:
            assert (
                f"cisco_iosxe_cli: could not classify port name {name!r}; left verbatim"
                in result.warnings
            )
        # Still in the tree, under the IOS name.
        assert "GigabitEthernet1" in [iface.name for iface in intent.interfaces]
        assert intent.vlans[0].untagged_ports == ["1/1", "Async1"]
        # Left, not dropped: the two lists share no name.
        assert not set(result.untranslated).intersection(result.dropped)

    def test_a_reference_is_listed_apart(self):
        """A route out of ``Dialer1``, which the config has no stanza
        for, and a pool keyed by a zone name: what those places hold
        is not always an interface, and nothing says these are.
        ``GigabitEthernet1`` is in a route too, and is an interface of
        the config: it is not one of them."""
        intent = self._tree()
        result = translate_port_names(intent, CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert result.untranslated_references == ["Dialer1", "lan-zone"]
        assert "GigabitEthernet1" not in result.untranslated_references
        assert not set(result.untranslated).intersection(result.untranslated_references)

    def test_the_route_that_discards_names_nothing(self):
        """``Null0`` is the tree's word for the route that discards,
        which every renderer writes in its own form: no list has it,
        the translator is not asked to read it, and the route still
        discards after the pass -- an entry for it in the map is one
        for no port, and said so.  Up to 0.8.2 it was a reference the
        translator could not read, and every such job warned of it;
        and an entry gave the route an interface, so that it no longer
        discarded."""
        intent = self._tree()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(), rename_map={"Null0": "1/9"},
        )
        assert "Null0" not in result.untranslated + result.untranslated_references
        assert [w for w in result.warnings if "Null0" in w] == [
            "port_rename: source port 'Null0' does not exist in the parsed config; entry ignored",
        ]
        assert "Null0" not in result.applied
        assert [r.destination for r in intent.static_routes if r.discards] == ["10.0.0.0/8"]

    def test_references_are_counted_by_place(self):
        intent = self._tree()
        intent.static_routes.append(
            CanonicalStaticRoute(destination="10.8.0.0/16", gateway="", interface="Dialer1"),
        )
        intent.interfaces[0].vrrp_groups = [
            CanonicalVRRPGroup(group_id=1, track_interfaces=["Async1", "7"]),
        ]
        intent.vxlan_vnis = [CanonicalVxlan(vni=10100, vlan_id=10, source_interface="192.0.2.1")]
        # ``Async1`` is tracked AND a member of a VLAN: configured.
        # ``Null0`` in a route that discards is no name at all.
        assert _only_referred_to(intent) == {"Dialer1", "lan-zone", "7", "192.0.2.1"}

    def test_a_name_with_an_entry_is_not_listed(self):
        """To another name, to ``None`` -- or to ITSELF, which is how
        an operator says the name is right on the target."""
        intent = self._tree()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"GigabitEthernet1": "GigabitEthernet1", "Async1": "5", "Cable": None},
        )
        assert result.untranslated == []
        assert "GigabitEthernet1" in [iface.name for iface in intent.interfaces]
        assert not any("could not classify port name 'GigabitEthernet1'" in w for w in result.warnings)
        assert result.dropped == ["Cable"]

    def test_one_codec_lists_nothing(self):
        """No name is classified there: each stands, valid by
        construction."""
        result = translate_port_names(self._tree(), CiscoIOSXECLICodec(), CiscoIOSXECLICodec())
        assert (result.untranslated, result.untranslated_references) == ([], [])
        assert not any("could not classify" in w for w in result.warnings)

    def test_an_absorbed_vlan_is_not_listed(self):
        """``Vlan10`` keeps its name on AOS-S by design: the target
        writes the address from its VLAN stanza."""
        intent = self._tree()
        result = translate_port_names(intent, CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert "Vlan10" in [iface.name for iface in intent.interfaces]
        assert "Vlan10" not in result.untranslated + result.dropped

    def test_no_form_is_listed_when_not_stripped(self):
        """With ``strip_unmappable=False`` a name the target has no
        form for stays as it is too; by default it is dropped, and
        the drop list has it."""
        def tree() -> CanonicalIntent:
            return CanonicalIntent(
                interfaces=[CanonicalInterface(name="FortyGigabitEthernet1/1/1")],
            )

        kept = translate_port_names(
            tree(), CiscoIOSXECLICodec(), ArubaAOSSCodec(), strip_unmappable=False,
        )
        assert (kept.untranslated, kept.dropped) == (["FortyGigabitEthernet1/1/1"], [])
        gone = translate_port_names(tree(), CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert (gone.untranslated, gone.dropped) == ([], ["FortyGigabitEthernet1/1/1"])

    def test_the_transform_hands_both_lists_on(self):
        transform, result = build_port_rename_transform(
            CiscoIOSXECLICodec(), ArubaAOSSCodec(), rename_map={},
        )
        transform(self._tree())
        transform(self._tree())
        assert result.untranslated == ["GigabitEthernet1", "Async1", "Cable"]
        assert result.untranslated_references == ["Dialer1", "lan-zone"]

    def test_a_plain_tree_lists_nothing(self):
        result = translate_port_names({"x": 1}, CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert result == PortRenameResult()


class TestABlankTarget:
    """A value of the map is a name or ``None``.  ``""`` was written
    into the tree as a name: an interface with none.  So was a
    target that draws nothing -- control and format characters
    only."""

    @pytest.mark.parametrize(
        "blank", ["", " ", "\t", "\u200b", "\x00", "\ufeff", "\u2060 \u200e"],
    )
    def test_the_entry_is_set_aside_and_said(self, blank):
        intent = CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="GigabitEthernet1/0/1"),
                CanonicalInterface(name="GigabitEthernet1/0/2"),
            ],
        )
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"GigabitEthernet1/0/1": blank, "GigabitEthernet1/0/2": "7"},
        )
        # Translated by its shape, as a name with no entry is.
        assert [iface.name for iface in intent.interfaces] == ["1/1", "7"]
        assert result.applied == {"GigabitEthernet1/0/1": "1/1", "GigabitEthernet1/0/2": "7"}
        assert result.warnings == [
            "port_rename: the entry for 'GigabitEthernet1/0/1' has no target "
            "name (it is empty or blank); entry skipped \u2014 to drop the port, "
            "map it to null"
        ]

    @pytest.mark.parametrize(
        ("value", "names"),
        [
            (None, True), ("x", True), ("1/1", True), ("\u200bx", True),
            ("x\u200b", True), (" x ", True), ("\u00e9", True),
            ("", False), (" ", False), ("\t\n", False), ("\u00a0", False),
            ("\u200b", False), ("\x00", False), ("\x7f", False), ("\ufeff", False),
            ("\u2060", False), ("\u200e\u200f", False), ("\u00ad", False),
            (" \u200b\t\x00", False), (5, False), ([], False),
        ],
    )
    def test_what_names_a_target(self, value, names):
        """A target has at least one character that is neither
        white space nor a control or format character."""
        from netcanon.migration.canonical.port_names import names_a_target

        assert names_a_target(value) is names

    def test_a_blank_target_leaves_it_listed(self):
        """An entry decides a name the classifier cannot read.  A
        blank one is no entry, and the name is listed."""
        intent = CanonicalIntent(interfaces=[CanonicalInterface(name="GigabitEthernet1")])
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(),
            rename_map={"GigabitEthernet1": ""},
        )
        assert [iface.name for iface in intent.interfaces] == ["GigabitEthernet1"]
        assert result.untranslated == ["GigabitEthernet1"]


class TestAUnitOfAPortThatWasLeft:
    """With ``strip_unmappable=False`` a port the target has no form
    for is left as it is.  A unit of it goes where it goes: nowhere."""

    @staticmethod
    def _tree() -> CanonicalIntent:
        # The unit, and no line for its port: the config names the
        # port only through it.
        return CanonicalIntent(
            interfaces=[CanonicalInterface(name="FortyGigabitEthernet1/1/1.5")],
        )

    def test_the_unit_is_listed_not_its_port(self):
        intent = self._tree()
        result = translate_port_names(
            intent, CiscoIOSXECLICodec(), ArubaAOSSCodec(), strip_unmappable=False,
        )
        assert [iface.name for iface in intent.interfaces] == ["FortyGigabitEthernet1/1/1.5"]
        # Only a name the config has: the port was resolved for its
        # unit, and is no name of this config.
        assert result.untranslated == ["FortyGigabitEthernet1/1/1.5"]
        assert result.dropped == []

    def test_stripped_it_goes_with_its_port(self):
        intent = self._tree()
        result = translate_port_names(intent, CiscoIOSXECLICodec(), ArubaAOSSCodec())
        assert intent.interfaces == []
        assert (result.untranslated, result.dropped) == ([], ["FortyGigabitEthernet1/1/1.5"])

    def test_it_has_the_number_the_target_names_it_by(self):
        """An OS10 breakout lane, which VyOS has no form for: VyOS
        names a sub-interface by its tag, and its unit is so named
        beside a port that was left too.  (A unit of a LAG with no
        number in its name is left whole, with its LAG.)"""
        from netcanon.migration.codecs.registry import get_codec
        lane = "ethernet1/1/1:1"
        intent = CanonicalIntent(interfaces=[
            CanonicalInterface(name=lane),
            CanonicalInterface(name=f"{lane}.100", dot1q_vlan=200),
        ])
        result = translate_port_names(
            intent, get_codec("dell_os10"), get_codec("vyos"), strip_unmappable=False,
        )
        assert [iface.name for iface in intent.interfaces] == [lane, f"{lane}.200"]
        assert result.untranslated == [lane, f"{lane}.100"]
        # OS10 names the lane, and its classifier reads the name.
        assert not [w for w in result.warnings if "could not classify" in w]


class TestALagByItsNumber:
    """A LAG of the tree whose name the source classifier cannot read
    (a FortiOS aggregate) is the LAG of the digits its name ends in."""

    def test_the_number_is_the_digits_it_ends_in(self):
        assert [
            (i.kind, i.index) for i in map(a_lag_by_its_number, ["agg1", "LAG_12", "7"])
        ] == [("lag", 1), ("lag", 12), ("lag", 7)]

    def test_no_number_where_it_ends_in_none_or_in_too_many(self):
        assert a_lag_by_its_number("core") is None
        assert a_lag_by_its_number("agg1x") is None
        assert a_lag_by_its_number("agg" + "1" * LAG_NUMBER_MAX_DIGITS).index == int("1" * LAG_NUMBER_MAX_DIGITS)
        assert a_lag_by_its_number("agg" + "1" * (LAG_NUMBER_MAX_DIGITS + 1)) is None

    def _tree(self, lag: str, other: str):
        return CanonicalIntent(
            interfaces=[
                CanonicalInterface(name="port1", lag_member_of=lag),
                CanonicalInterface(name="port2", lag_member_of=lag),
                CanonicalInterface(name=lag),
                CanonicalInterface(name=other),
            ],
            lags=[CanonicalLAG(name=lag, members=["port1", "port2"])],
        )

    def test_only_a_lag_of_the_tree_is_read_so(self):
        """``agg1`` is the tree's LAG and goes to LAG 1 with its members;
        ``zone3``, no LAG of the tree, is left and listed though its name
        ends in a digit too."""
        intent = self._tree("agg1", "zone3")
        result = translate_port_names(intent, FortiGateCLICodec(), CiscoIOSXECLICodec())
        assert [i.name for i in intent.interfaces][2:] == ["Port-channel1", "zone3"]
        assert [(lag.name, lag.members) for lag in intent.lags] == [
            ("Port-channel1", ["GigabitEthernet0/1", "GigabitEthernet0/2"])
        ]
        assert {i.lag_member_of for i in intent.interfaces[:2]} == {"Port-channel1"}
        assert result.untranslated == ["zone3"]

    def test_a_lag_of_no_number_is_left_and_listed(self):
        intent = self._tree("core", "zone3")
        result = translate_port_names(intent, FortiGateCLICodec(), CiscoIOSXECLICodec())
        assert [lag.name for lag in intent.lags] == ["core"]
        assert sorted(result.untranslated) == ["core", "zone3"]
