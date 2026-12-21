"""
Regression-guard: cisco_iosxe NETCONF codec's CapabilityMatrix must
honestly reflect its render coverage.

The cisco_iosxe codec is a Phase 0.5 stub whose ``_render_canonical()``
emits the ``openconfig-interfaces`` subtree and, from Cisco's native
model, the v1/v2c SNMP (communities, location, contact, trap hosts).
Every other canonical surface (system / vlans / static-routes / SNMPv3
users / lags / local_users / radius / dhcp / vrf / vxlan / evpn) lands
on the canonical tree but is dropped on render.

Wave 10β-A flagged the previous matrix as artifactual: it declared
those surfaces ``supported`` to keep cross-mesh translations from
classifying them as unsupported on the target side, but the actual
emit path was narrow.  Wave 10γ-2 lifted those un-rendered surfaces to
``unsupported`` so cross-mesh expectation YAMLs and the
:func:`netcanon.services.migration_validate.validate_against`
classifier reason against accurate capability data.

This module is the regression guard against a future render expansion
silently outpacing the matrix (or vice versa — a matrix loosening
without the render to back it up).  The pattern: build a
``CanonicalIntent`` populated with each top-level field, call
``codec.render(...)``, and assert that any field absent from the
rendered XML is declared ``unsupported`` in the codec's
:class:`CapabilityMatrix`.

When the cisco_iosxe render is genuinely expanded to walk e.g.
``intent.hostname`` and emit ``<system><config><hostname>``, this
test will fail loudly — at which point the operator should:

1. Move the corresponding ``UnsupportedPath`` to ``supported``.
2. Update :func:`netcanon.migration.codecs.cisco_iosxe_cli.codec._walk_canonical`
   if the new emission needs new xpath shapes.
3. Update the relevant per-pair YAMLs under
   ``tests/fixtures/cross_vendor_expectations/*__cisco_iosxe.yaml``
   to flip the disposition from ``unsupported`` to ``good`` / ``lossy``.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalRoutingInstance,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPv3User,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.cisco_iosxe import CiscoIOSXECodec
from netcanon.migration.codecs.cisco_iosxe_cli.codec import _walk_canonical
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import CapabilityMatrix, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan
from tests.unit.migration.test_registry_capability_honesty import (
    _WALKABLE,
    _maximal_intent,
)

pytestmark = pytest.mark.unit


def _populate_kitchen_sink_intent() -> CanonicalIntent:
    """Build a CanonicalIntent that exercises every top-level field.

    Used to drive the render and observe what survives to the wire.
    Each field carries a sentinel value chosen to be readily-grep-able
    in the rendered output (e.g. distinctive names / IPs / hashes).
    """
    return CanonicalIntent(
        # ── Tier 1 scalars / lists ──
        hostname="iosxe-honest-stub",
        domain="example.test",
        dns_servers=["10.255.0.53", "10.255.0.54"],
        ntp_servers=["10.255.0.123"],
        timezone="UTC",
        syslog_servers=["10.255.0.514"],
        interfaces=[
            CanonicalInterface(
                name="GigabitEthernet0/0/0",
                description="WAN uplink — render guard",
                enabled=True,
                interface_type="ianaift:ethernetCsmacd",
                ipv4_addresses=[
                    CanonicalIPv4Address(ip="198.51.100.1", prefix_length=30),
                ],
                # The honest matrix declares ``/system/hostname`` etc.
                # unsupported but does NOT yet declare the per-interface
                # switchport sub-fields (no top-level field for them in
                # CanonicalIntent — they live on CanonicalInterface).
                # These attributes are populated to verify the render
                # observably ignores them; the matrix-level honesty
                # check below focuses on top-level fields.
                switchport_mode="access",
                access_vlan=10,
            ),
        ],
        vlans=[
            CanonicalVlan(
                id=10,
                name="USERS",
                tagged_ports=[],
                untagged_ports=["GigabitEthernet0/0/0"],
            ),
        ],
        static_routes=[
            CanonicalStaticRoute(
                destination="0.0.0.0/0",
                gateway="198.51.100.2",
            ),
        ],
        # ── Tier 2 ──
        dhcp_servers=[
            CanonicalDHCPPool(
                interface="GigabitEthernet0/0/0",
                network="192.0.2.0/24",
                start_ip="192.0.2.10",
                end_ip="192.0.2.100",
            ),
        ],
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community="readonly-guard")],
            location="lab",
            contact="netops-guard",
            trap_hosts=["10.255.0.10"],
            v3_users=[
                CanonicalSNMPv3User(
                    name="snmpv3-guard",
                    group="ro-group",
                    auth_protocol="sha",
                    auth_passphrase="$9$fake$auth",
                    priv_protocol="aes",
                    priv_passphrase="$9$fake$priv",
                ),
            ],
        ),
        lags=[
            CanonicalLAG(
                name="Port-Channel1",
                members=["GigabitEthernet0/0/1", "GigabitEthernet0/0/2"],
                mode="active",
            ),
        ],
        local_users=[
            CanonicalLocalUser(
                name="admin-guard",
                privilege_level=15,
                hashed_password="$9$fake$hash",
                role="admin",
            ),
        ],
        radius_servers=[
            CanonicalRADIUSServer(host="10.255.0.1812", key="$9$fake$radius"),
        ],
        # ── Tier 2 (ship-before-wire) ──
        vxlan_vnis=[
            CanonicalVxlan(
                vlan_id=10,
                vni=10010,
                source_interface="Loopback0",
            ),
        ],
        evpn_type5_routes=[
            CanonicalEvpnType5Route(
                vrf="TENANT-A",
                prefix="10.10.0.0/16",
            ),
        ],
        routing_instances=[
            CanonicalRoutingInstance(
                name="TENANT-A",
                instance_type="vrf",
                route_distinguisher="65000:100",
                rt_imports=["65000:100"],
                rt_exports=["65000:100"],
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Top-level fields the render path is observed to walk.  Driven by
# inspection of ``CiscoIOSXECodec._render_canonical``.  Update in lockstep
# whenever the render is genuinely expanded.
# ---------------------------------------------------------------------------

#: Top-level CanonicalIntent fields the cisco_iosxe NETCONF render
#: walks to XML.  Anything outside this set is dropped on render.
_RENDERED_TOP_LEVEL_FIELDS: frozenset[str] = frozenset({
    "interfaces",
    "snmp",
    "timezone",
})

#: The paths outside an interface and SNMP the render writes: the
#: time zone (``clock.py``), an offset from UTC.
_RENDERED_SYSTEM: frozenset[str] = frozenset({"/system/timezone"})

#: The paths of a VLAN's record the render writes on an interface: the
#: addresses of a VLAN are on its ``Vlan<N>``.  The VLAN itself is
#: defined nowhere in the output.
_RENDERED_ON_AN_INTERFACE: frozenset[str] = frozenset({
    "/vlans/vlan/ipv4/address/ip",
    "/vlans/vlan/ipv4/address/secondary-ip",
})

#: The SNMP leaves the render writes (``snmp.py``): every other leaf of
#: ``/snmp`` -- an SNMPv3 user, a host sent SNMPv3 notifications, a
#: community only a host is sent -- is dropped.
_RENDERED_SNMP: frozenset[str] = frozenset({
    "/snmp/community",
    "/snmp/community/read-write",
    "/snmp/community/more-than-one",
    "/snmp/location",
    "/snmp/contact",
    "/snmp/trap-host",
    "/snmp/trap-host/community",
})


#: Top-level CanonicalIntent fields the render path observably DROPS.
#: Every entry here MUST appear in the codec's
#: :class:`CapabilityMatrix.unsupported` list as ``f\"/{field}\"`` so
#: ``run_full_mesh.py``'s field-disposition matrix can flip
#: ``unsupported_in_target=True`` for these cells.  Mirror of the
#: positive ``_RENDERED_TOP_LEVEL_FIELDS`` set above.
_DROPPED_TOP_LEVEL_FIELDS: frozenset[str] = frozenset({
    "hostname",
    "domain",
    "dns_servers",
    "ntp_servers",
    "syslog_servers",
    "vlans",
    "static_routes",
    "dhcp_servers",
    "lags",
    "local_users",
    "radius_servers",
    "vxlan_vnis",
    "evpn_type5_routes",
    "routing_instances",
})


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRenderCoverageHonesty:
    """The matrix's `unsupported` set must mirror what render observably
    drops; the matrix's `supported` set must mirror what render emits.
    """

    def test_render_emits_only_interfaces_and_snmp(self):
        """Walk a kitchen-sink CanonicalIntent through the render and
        confirm every sentinel but those of the interfaces, the v1/v2c
        SNMP and the time zone is absent from the output.  Regression guard against
        a partial render expansion landing without a matrix update."""
        intent = _populate_kitchen_sink_intent()
        rendered = CiscoIOSXECodec().render(intent)

        # Hostname / domain / DNS / NTP / timezone / syslog sentinels.
        assert "iosxe-honest-stub" not in rendered, (
            "intent.hostname leaked into rendered output — render path "
            "expanded; update matrix to move /system/hostname + /hostname "
            "from `unsupported` to `supported`."
        )
        assert "example.test" not in rendered
        assert "10.255.0.53" not in rendered
        assert "10.255.0.123" not in rendered
        assert "10.255.0.514" not in rendered
        # The time zone is written, in the native model.
        assert "<zone>UTC</zone>" in rendered
        # VLAN sentinel name.
        assert "USERS" not in rendered
        # Static-route sentinel.
        assert "198.51.100.2" not in rendered
        # DHCP sentinel.
        assert "192.0.2." not in rendered
        # SNMP: the community, the contact and the trap host are
        # written; the SNMPv3 user is not.
        assert "readonly-guard" in rendered
        assert "netops-guard" in rendered
        assert "10.255.0.10<" in rendered
        assert "snmpv3-guard" not in rendered
        # LAG sentinel.
        assert "Port-Channel1" not in rendered
        # Local-user sentinel.
        assert "admin-guard" not in rendered
        # RADIUS sentinel.
        assert "10.255.0.1812" not in rendered
        # VXLAN / EVPN sentinels.
        assert "Loopback0" not in rendered
        assert "TENANT-A" not in rendered
        # Interface sentinel SHOULD appear (positive control).
        assert "GigabitEthernet0/0/0" in rendered

    def test_dropped_fields_declared_unsupported_at_top_level(self):
        """Every field in :data:`_DROPPED_TOP_LEVEL_FIELDS` must appear
        in the codec's :class:`CapabilityMatrix.unsupported` list with
        the top-level ``f\"/{field}\"`` xpath shape (or under a documented
        prefix mapping in :mod:`tools.run_full_mesh`).  The matrix tool
        consumes either shape to flag the field as
        ``unsupported_in_target=True``."""
        caps = CiscoIOSXECodec().capabilities
        unsupported_paths = {up.path for up in caps.unsupported}

        # Mirrors tools/run_full_mesh.py::_FIELD_TO_IDENTITY_XPATHS.
        # (Fid-F2) A field gets `unsupported_in_target` only when its
        # record IDENTITY leaf is declared unsupported (not merely a
        # sub-detail); other fields need exact `/<field>`.
        identity_covered = {
            "vxlan_vnis": ("/vxlan-vnis/vni",),
            "evpn_type5_routes": ("/evpn-type5-routes/route",),
            "routing_instances": (
                "/routing-instances/instance",
                "/routing-instances/instance/name",
            ),
        }

        for field in _DROPPED_TOP_LEVEL_FIELDS:
            identity = identity_covered.get(field)
            if identity:
                # Either an identity-leaf match OR exact `/<field>` works.
                ok = (
                    any(idx in unsupported_paths for idx in identity)
                    or f"/{field}" in unsupported_paths
                )
                assert ok, (
                    f"render drops intent.{field} but no identity xpath "
                    f"({' / '.join(identity)} or exact /{field}) is "
                    f"declared unsupported.  Add an UnsupportedPath."
                )
            else:
                assert f"/{field}" in unsupported_paths, (
                    f"render drops intent.{field} but the matrix's "
                    f"unsupported list contains no exact /{field} "
                    f"declaration.  Add UnsupportedPath(path='/{field}', "
                    f"reason=...) so run_full_mesh.py recognises this "
                    f"field as unsupported-in-target."
                )

    def test_rendered_fields_not_in_unsupported(self):
        """The render-emitted top-level field MUST NOT appear in
        ``unsupported`` (otherwise the matrix lies in the OTHER
        direction).  Self-consistency check between the positive and
        negative coverage sets."""
        caps = CiscoIOSXECodec().capabilities
        unsupported_paths = {up.path for up in caps.unsupported}
        for field in _RENDERED_TOP_LEVEL_FIELDS:
            assert f"/{field}" not in unsupported_paths, (
                f"render emits intent.{field} but the matrix declares "
                f"/{field} as unsupported — contradiction.  Remove the "
                f"UnsupportedPath or add the field to "
                f"_RENDERED_TOP_LEVEL_FIELDS guard set."
            )

    def test_no_overlap_between_supported_and_unsupported(self):
        """Strictness: no xpath should appear in BOTH the supported
        and unsupported lists.  Catches drift from copy-paste."""
        caps = CiscoIOSXECodec().capabilities
        sup = set(caps.supported)
        unsup = {up.path for up in caps.unsupported}
        overlap = sup & unsup
        assert not overlap, (
            f"xpath(s) declared as both supported AND unsupported: {overlap}"
        )


def _said_translated_but_dropped(caps: CapabilityMatrix) -> list[str]:
    """Every walkable path the render does not write back that *caps*
    still classifies ``supported``: a leaf a job onto this codec lists
    among the paths it emits.

    Found by experiment, not from a list: the registry-wide maximal
    intent, rendered and parsed again, and walked.
    """
    codec = CiscoIOSXECodec()
    emitted = set(_walk_canonical(codec.parse(codec.render(_maximal_intent()))))
    return sorted(p for p in _WALKABLE - emitted if caps.classify(p) == "supported")


def _outside_an_interface_not_unsupported(caps: CapabilityMatrix) -> list[str]:
    """Every walkable path outside an interface's record, the SNMP
    leaves, the time zone and the addresses of a VLAN the render writes
    that *caps* does not classify ``unsupported``.  The render writes no
    other record, so nothing else survives, even in part."""
    return sorted(
        p for p in _WALKABLE
        if not p.startswith("/interfaces/")
        and p not in _RENDERED_SNMP
        and p not in _RENDERED_SYSTEM
        and p not in _RENDERED_ON_AN_INTERFACE
        and caps.classify(p) != "unsupported"
    )


class TestEveryWalkablePath:
    """``classify`` is an exact-string match and an undeclared path is
    ``supported``, so a field marker (``/local_users``) or a record's own
    path (``/vrrp-groups/group``) left each leaf under it reported as
    translated: a job onto this codec listed local users, LAGs, VRFs,
    VXLAN and DHCP pools among the paths it would emit.  These checks
    read every path the canonical walker can yield, so a surface that
    joins the tree and not the render fails them."""

    def test_no_dropped_path_is_said_to_be_translated(self):
        assert _said_translated_but_dropped(CiscoIOSXECodec().capabilities) == []

    def test_no_record_but_an_interface_survives(self):
        assert _outside_an_interface_not_unsupported(CiscoIOSXECodec().capabilities) == []

    def test_the_checks_find_a_surface_declared_by_its_marker_alone(self):
        """Handed the defect -- local users declared by ``/local_users``
        alone, as they were -- both checks name every leaf."""
        caps = CiscoIOSXECodec().capabilities
        marker_alone = caps.model_copy(
            update={"unsupported": [u for u in caps.unsupported if not u.path.startswith("/local-users/")]}
        )
        assert "/local_users" in {u.path for u in marker_alone.unsupported}
        leaves = [
            "/local-users/user/allowed-from",
            "/local-users/user/allowed-from/more-than-one",
            "/local-users/user/hashed-password",
            "/local-users/user/name",
            "/local-users/user/privilege-level",
            "/local-users/user/privilege-level/from-2-to-14",
            "/local-users/user/remote-login",
            "/local-users/user/role",
        ]
        assert _said_translated_but_dropped(marker_alone) == leaves
        assert _outside_an_interface_not_unsupported(marker_alone) == leaves

    def test_a_job_that_drops_a_user_and_a_lag_is_not_completed(self):
        """End to end, as an operator sees it: a config of a local user,
        a LAG and its member (no hostname, which is ``unsupported`` and
        would hold the job on its own).  Every leaf of the user and the
        LAG used to classify ``supported``, so the job said ``completed``
        with an output that held neither."""
        text = (
            "username opsuser privilege 15 secret 9 $9$fake$hash\n!\n"
            "interface Port-channel1\n description uplink\n!\n"
            "interface GigabitEthernet1/0/1\n description member\n"
            " channel-group 1 mode active\n!\nend\n"
        )
        job = run_plan(get_codec("cisco_iosxe_cli"), CiscoIOSXECodec(), text)
        assert "opsuser" not in (job.rendered or "")
        assert job.status == MigrationJobStatus.partial
        report = job.validation
        assert report is not None
        assert {
            "/local-users/user/name",
            "/local-users/user/hashed-password",
            "/lags/lag/name",
            "/lags/lag/members",
            "/interfaces/interface/lag-member-of",
        } <= {u.path for u in report.unsupported_paths}
        assert [p for p in report.supported_paths if p.startswith(("/local-users/", "/lags/"))] == []


class TestGranularXpathDeclarations:
    """The granular xpaths emitted by ``_walk_canonical`` for un-rendered
    surfaces must classify as ``unsupported`` so
    :func:`validate_against` correctly flags them on cross-codec runs.
    (Named examples; :class:`TestEveryWalkablePath` reads every path.)
    """

    def test_walker_xpaths_for_unrendered_surfaces_classify_unsupported(self):
        """For each canonical-walker xpath that corresponds to an
        un-rendered surface, the matrix's ``classify`` method must
        return ``"unsupported"``."""
        caps = CiscoIOSXECodec().capabilities
        # Granular xpath shapes from _walk_canonical that target
        # un-rendered surfaces.  Mirrors the canonical walker's emit
        # shapes — see netcanon.migration.codecs.cisco_iosxe_cli.codec
        # ._walk_canonical.
        unrendered_walker_xpaths = [
            "/system/hostname",
            "/system/dns-server",
            "/system/ntp-server",
            "/vlans/vlan/id",
            "/vlans/vlan/name",
            "/routing/static-route",
            "/snmp/v3-user",
            "/snmp/trap-host/v3-user",
            "/snmp/trap-host/trap-only-community",
        ]
        for xp in unrendered_walker_xpaths:
            assert caps.classify(xp) == "unsupported", (
                f"{xp!r} classifies as {caps.classify(xp)!r}; expected "
                f"`unsupported` because the cisco_iosxe NETCONF render "
                f"does not emit this surface."
            )

    def test_interface_subtree_xpaths_classify_supported(self):
        """Positive control: the interface subtree xpaths the render
        DOES emit must classify as ``supported``."""
        caps = CiscoIOSXECodec().capabilities
        rendered_walker_xpaths = [
            "/interfaces/interface/name",
            "/interfaces/interface/config/description",
            "/interfaces/interface/config/enabled",
            "/interfaces/interface/config/type",
            "/interfaces/interface/ipv4/address/ip",
            "/interfaces/interface/ipv4/address/prefix-length",
            "/interfaces/interface/ipv6/address/ip",
            "/interfaces/interface/ipv6/address/prefix-length",
        ]
        for xp in rendered_walker_xpaths:
            assert caps.classify(xp) == "supported", (
                f"{xp!r} classifies as {caps.classify(xp)!r}; expected "
                f"`supported` — this xpath is emitted by "
                f"_render_canonical()."
            )

    def test_snmp_xpaths_classify_supported(self):
        """Positive control: the SNMP leaves the render writes classify
        as ``supported``, and each is a path the walker yields."""
        caps = CiscoIOSXECodec().capabilities
        assert _RENDERED_SNMP <= _WALKABLE
        assert _RENDERED_SYSTEM <= _WALKABLE
        assert _RENDERED_ON_AN_INTERFACE <= _WALKABLE
        assert caps.classify("/system/timezone") == "supported"
        for xp in sorted(_RENDERED_SNMP):
            assert caps.classify(xp) == "supported", (xp, caps.classify(xp))
