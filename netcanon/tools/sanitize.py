"""Sanitization tooling — produce a redacted copy of a network config.

Vendor-aware via the canonical-intermediate-model walk.  Operates by:

1. ``parse(raw, source_codec)`` → :class:`CanonicalIntent`
2. :func:`sanitize_intent` walks the canonical tree and applies
   field-typed redactions.  Counter-per-session stable: same input
   value always maps to the same redaction across the whole config
   (so cross-references survive — a hostname referenced in 5 places
   gets the same redacted value all 5 times).
3. ``render(sanitized_intent, source_codec)`` → text

The output is in the SAME vendor's format as the input, with PII
redacted at AST level rather than via per-vendor regex.

Field-typed rules (counter-per-session):

* ``CanonicalIntent.hostname`` → ``device-N``
* ``CanonicalIntent.domain`` → ``example-N.test``
* Public IPv4 anywhere → RFC 5737 docs ranges (192.0.2.x /
  198.51.100.x / 203.0.113.x); private IPs (RFC 1918, ULA, link-local,
  loopback, multicast, CGNAT 100.64/10) preserved
* Public/global IPv6 anywhere → RFC 3849 docs range (``2001:db8::``);
  ULA (fc00::/7), link-local (fe80::/10), loopback (``::1``),
  unspecified (``::``), multicast (ff00::/8), and the docs range
  itself preserved
* ``CanonicalLocalUser.name`` → ``localuserN`` (Phase-3 R6.1 addition —
  the username is operator-identifying when chosen by the operator,
  e.g. ``alice``, ``john.smith``, or ``user12``)
* ``CanonicalLocalUser.hashed_password`` → format-preserving fake hash
  of the same kind (e.g. ``$9$...`` Junos form preserved; FortiGate
  ``ENC ...`` form preserved; Cisco type-7 hex preserved; every crypt(3)
  ``$id$`` and bcrypt ``$2y$`` shape preserved; AOS-CX ``AQB`` ciphertext
  preserved; a parser's tag such as ``arista:sha512:`` or ``5 `` kept)
* ``CanonicalLocalUser.remote_login.group`` → ``usergroupN`` (the user
  group whose servers check the account's login; an operator's own name)
* ``CanonicalLocalUser.allowed_from`` (the networks the account may log
  in from): a public one → docs ranges, its prefix length kept
* each ``CanonicalSNMPCommunity.community`` → ``public_redacted_N``
* ``CanonicalSNMP.contact`` → ``<contact redacted>`` (operator PII —
  email / name)
* ``CanonicalSNMP.location`` → ``<location redacted>`` (operator PII —
  site / address)
* ``CanonicalSNMP.trap_hosts`` (public IP → docs range; FQDN →
  ``host-N.example.test``; a host's own community → the placeholder
  the community of that value is given)
* ``CanonicalSNMPv3User.name`` → ``snmpv3userN`` (Phase-3 R6.1 — same
  rationale as local-user-name above), and a trap host's ``v3_user`` →
  the placeholder the user of that name is given
* ``CanonicalSNMPv3User.auth_passphrase`` → ``REDACTED-AUTH-N``
* ``CanonicalSNMPv3User.priv_passphrase`` → ``REDACTED-PRIV-N``
* ``CanonicalRADIUSServer.key`` → ``REDACTED-RADIUS-N``
* ``CanonicalRADIUSServer.host`` (public IP → docs range; FQDN →
  ``host-N.example.test``)
* ``CanonicalIntent.ntp_servers`` / ``syslog_servers`` (public IP → docs
  range; FQDN → ``host-N.example.test`` — a DNS name re-leaks the org
  domain).  ``dns_servers`` are IP-only by protocol (resolver addresses)
* ``CanonicalVRRPGroup.authentication`` → ``<scheme>:REDACTED-VRRP-AUTH-N``
  — the ``<scheme>:`` prefix (``plain:`` / ``md5:`` / ``carp-key:``) is
  metadata and is preserved so the renderer still emits valid syntax;
  only the secret value (cleartext for ``plain:`` / ``carp-key:``, a
  key-string for ``md5:``) is replaced
* ``CanonicalVRRPGroup.virtual_ips`` / ``virtual_ipv6s`` (public
  entries) → docs range — a VRRP / CARP VIP is frequently the
  public-facing HA gateway, so it is redacted like any other IP
* ``CanonicalIPv4Address.virtual_gateway_address`` /
  ``CanonicalIPv6Address.virtual_gateway_address`` (public) → docs range
  — the anycast / VARP virtual-gateway IP is the structural twin of a
  VRRP/CARP VIP (a public one reveals real routable infrastructure), and
  is rendered verbatim by Arista/Aruba/Junos/NX-OS/IOS-XE, so it is
  redacted at every address site (interface + VLAN SVI, v4 + v6)
* ``CanonicalIPv4Address.virtual_gateway_mac`` /
  ``CanonicalIPv6Address.virtual_gateway_mac`` /
  ``CanonicalVRRPGroup.virtual_mac`` /
  ``CanonicalIntent.anycast_gateway_mac`` (burned-in / operator-assigned
  MAC) → RFC 7042 documentation MAC (``00:00:5e:00:53:N``), separator
  style preserved.  Protocol-standard VRRP / HSRP / GLBP / CARP virtual
  MACs (derived from the group ID) and multicast / broadcast / all-zero
  addresses are preserved — they identify nothing about the operator
* ``CanonicalInterface.description`` → ``description redacted``
* ``CanonicalInterface.tunnel_source_address`` (public) → docs range,
  and ``CanonicalInterface.tunnel_destination`` (public, or an FQDN →
  ``host-N.example.test``) — a tunnel's far end is as often as not
  another site's public WAN address
* ``CanonicalVxlan.source_address`` and ``CanonicalVxlan.flood_list``
  (public) → docs range, from the table the interface addresses use,
  so a VTEP keeps the address of the loopback that holds it
* ``CanonicalDHCPPool.dns_servers`` (public entries) → docs range
* ``CanonicalDHCPPool.gateway`` (public) → docs range
* ``CanonicalDHCPPool.start_ip`` / ``end_ip`` (public) → docs range,
  and the ends of each run of ``more_ranges``
* ``CanonicalDHCPPool.network`` (public host portion) → docs range,
  prefix length preserved
* ``CanonicalVlan.ipv4_addresses`` (public SVI L3 addresses) → docs
  range — SEPARATE field from ``interfaces[].ipv4_addresses``; the
  Aruba / Junos SVI-on-VLAN model renders these directly
* ``CanonicalStaticRoute.gateway`` (public) → docs range
* ``CanonicalStaticRoute.destination`` (public destination CIDR) → docs
  range, prefix length preserved
* VRF / routing-instance names (``CanonicalRoutingInstance.name``,
  ``CanonicalInterface.vrf``, ``CanonicalStaticRoute.vrf``,
  ``CanonicalEvpnType5Route.vrf``) → ``vrf-N`` — a VRF name can encode
  customer / tenant identity (``Tenant_A``); cross-reference-stable so the
  routing-instance definition and every ``vrf <name>`` reference rename
  together (same risk class as a VLAN name).  AOS-CX's own ``mgmt`` is no
  operator's name and stays
* ``CanonicalIntent.dropped_tier3_sections``, ``raw_sections`` and
  ``group_content`` (with the ``apply_groups`` that name the groups)
  → stripped entirely: each holds text as it was written, which may
  contain anything; never share.  ``roles_defined`` too: it names
  sections that are not translated (a role's definition is a row of
  ``dropped_tier3_sections``), so the sanitised text defines none of
  them, and a role no account names is not shown.  The settings a parser read from a
  Junos group into the tree's own fields are redacted as those are

Limitations:

* The canonical model is the AST; whatever the parser doesn't model
  is not visible to this sanitizer.  Banner text, comments, and raw
  Tier-3 stanzas in the source bytes are not field-typed redacted —
  Tier-3 content is dropped on parse, banners are typically
  parse-and-ignore.
* IP-typed redaction covers both IPv4 and IPv6 (interface / SVI /
  DHCP / VRRP-VIP addresses).  Host fields that legitimately hold DNS
  NAMES (NTP / syslog / SNMP-trap / RADIUS targets) are also redacted:
  a multi-label FQDN (``nms.corp.example``) → a stable
  ``host-N.example.test`` placeholder so the org domain does not
  re-leak; a bare single label (``localhost``) has no domain and is
  preserved.  A host written into a field the model does NOT type as a
  host (e.g. inside an unmodelled Tier-3 stanza) still passes through —
  hand-edit those before sharing.
* Round-trip is sub-lossless: parse drops Tier-3 content, and render
  emits only what the codec models.  Operators sharing a sanitized
  config get the supported subset, not a byte-identical-shape
  original.  This is acceptable for bug reports — operators usually
  don't want to share Tier-3 content (firewall, NAT, VPN) anyway.

CLI invocation::

    netcanon sanitize -i my-config.txt -o sanitised.txt \\
        --source-vendor cisco_iosxe_cli

HTTP API invocation (Docker / running-server users)::

    curl -X POST http://localhost:8000/api/v1/sanitize \\
      -F "source_vendor=cisco_iosxe_cli" \\
      -F "config=@my-config.txt" \\
      -o sanitised.txt
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from ..ip_transition import embedded_ipv4s
from ..migration._derived_values import is_derivation_keyword
from ..migration._disabled_accounts import without_disabled_accounts
from ..migration._one_line import one_line_each, secrets_left_out, text_only_each
from ..migration._routing_instances import vlan_instances
from ..migration._vrrp_keys import key_of_junos, stored_by_junos
from ..migration.canonical.intent import CanonicalIntent
from ..migration.codecs.base import ParseError
from ..migration.codecs.registry import get_codec

#: A DNS hostname: dot-separated labels (alnum, internal hyphen, and
#: underscore — some operator / AD / SRV host names use ``_``), at least two
#: labels (the leading label + the ``(?:\.…)+`` group), with an optional
#: trailing root dot (``nms.corp.example.``), <= 254 chars.  Used by
#: :meth:`_SubstitutionTable.redact_host` to tell an FQDN host field (whose
#: domain suffix re-leaks the org) from a bare single label (``localhost`` /
#: ``nms`` — no domain to leak) or free text.  IP literals are matched +
#: handled BEFORE this regex, so the fact that a dotted-quad also matches the
#: shape is moot.  (Trailing-dot and underscore FQDNs previously slipped
#: through unredacted, re-leaking the org domain — audit e5b77d7 #12.)
_HOSTNAME_RE = re.compile(
    r"^(?=.{1,254}$)[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?"
    r"(?:\.[A-Za-z0-9_](?:[A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?)+\.?$"
)

# ---------------------------------------------------------------------------
# Public API — dataclasses
# ---------------------------------------------------------------------------


@dataclass
class Substitution:
    """A single sanitization replacement.

    Captures both old and new values so ``--dry-run`` can show the
    operator exactly what's about to change before they commit.
    """
    category: str
    field: str
    original: str
    redacted: str


@dataclass
class SanitizationResult:
    """Output of :func:`sanitize_text`."""
    sanitized_text: str
    substitutions: list[Substitution] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Public API — functions
# ---------------------------------------------------------------------------


def sanitize_text(
    raw: str,
    source_codec_name: str,
    *,
    dry_run: bool = False,
) -> SanitizationResult:
    """Sanitize a raw network config.

    Pipeline: ``parse(raw, source_codec)`` → :func:`sanitize_intent`
    → ``render(sanitized_intent, source_codec)``.  The output is in
    the same vendor's format as the input, with PII redacted at the
    canonical-model level.

    Args:
        raw: Raw config text from the source vendor.
        source_codec_name: Name of the codec to use for parse +
            render (e.g. ``"cisco_iosxe_cli"``).  Must be a key in
            :func:`netcanon.migration.codecs.registry.list_codecs`.
        dry_run: If ``True``, returns the substitution audit log
            without rendering output (``sanitized_text`` will be
            empty string).  Useful for the operator to preview
            what's about to change.

    Returns:
        :class:`SanitizationResult` with sanitized text + the full
        list of :class:`Substitution` entries.

    Raises:
        ValueError: ``source_codec_name`` not in the registry.
        netcanon.migration.codecs.base.ParseError: ``raw`` doesn't
            parse as the declared source vendor.
    """
    try:
        codec = get_codec(source_codec_name)
    except LookupError as e:
        # Wrap for consistent caller contract — operators expect
        # "you passed a bad value" to be ValueError.
        raise ValueError(
            f"Unknown source codec: {source_codec_name!r}. "
            f"See netcanon.migration.codecs.registry.list_codecs()."
        ) from e
    # ``codec.parse`` converts any canonical-model ValidationError into a
    # ParseError at the CodecBase boundary (base._validation_error_as_parse_
    # error) — so an out-of-range parsed value (e.g. an HSRP group-id above
    # CanonicalVRRPGroup.group_id's ceiling, a VLAN id > 4094) already
    # surfaces here as the documented ParseError, which the HTTP route maps
    # to 400 and the CLI reports cleanly.  No per-call pydantic handling
    # needed (this generalised #229's single sanitize-boundary conversion).
    # An account the source holds disabled stays in the text as one, or is
    # left out: never written as an open one (`_disabled_accounts`).
    intent = without_disabled_accounts(
        codec.parse(raw), codec.writes_disabled_user,
    )

    # API-4: whole-input-rejection guard.  A permissive ``parse()`` returns an
    # essentially-empty canonical tree for input it doesn't understand (wrong
    # source vendor, garbage) — ``sanitize`` would then emit a bare scaffold
    # with ZERO substitutions, silently discarding a config the operator
    # believed was redacted.  Mirror the migration pipeline's "recognized zero
    # surfaces" signal (services.migration_pipeline._input_not_recognized):
    # non-trivial input that walks to no xpaths is a rejection, surfaced as a
    # ParseError (which the CLI + /sanitize route already report cleanly)
    # rather than a misleading empty scaffold.
    if (
        raw.strip()
        and isinstance(intent, CanonicalIntent)
        and next(iter(codec.iter_xpaths(intent)), None) is None
    ):
        raise ParseError(
            f"input not recognised as {source_codec_name!r} — it parsed to an "
            "empty configuration (wrong source vendor?); nothing was "
            "sanitised.",
            snippet=raw.lstrip()[:120],
        )

    # The tree was parsed here and nothing else holds it, so it is
    # redacted where it stands.  A copy is the whole config a second
    # time, for a request that needs it once.  Measured in a container
    # of 256 MiB, on the largest config the `small` limits admit, eight
    # requests in turn: 232 MB with the copy, 182 MB without.
    sanitized_intent, substitutions = sanitize_intent(intent, in_place=True)

    if dry_run:
        return SanitizationResult(
            sanitized_text="",
            substitutions=substitutions,
        )

    # Every value on one line, as the pipeline writes it: the renderer
    # refuses a tree that holds a line break (`migration._one_line`).
    # Most of the text values that can hold one are redacted above.
    secrets_left_out(sanitized_intent)
    one_line_each(sanitized_intent)
    text_only_each(sanitized_intent)
    sanitized_text = codec.render(sanitized_intent)
    return SanitizationResult(
        sanitized_text=sanitized_text,
        substitutions=substitutions,
    )


def sanitize_intent(  # noqa: C901
    intent: CanonicalIntent,
    *,
    in_place: bool = False,
) -> tuple[CanonicalIntent, list[Substitution]]:
    """Apply field-typed redactions to a :class:`CanonicalIntent`.

    Pure function by default — the input ``intent`` is not mutated;
    a deep-copy is returned with sanitized fields.

    Args:
        intent: The parsed canonical intent to sanitize.
        in_place: Redact ``intent`` itself and return it, making
            no copy.  For a caller that owns the tree and has no
            further use for it as it was read
            (:func:`sanitize_text`): the copy is the whole config
            in memory a second time.  The redactions are the same
            either way.

    Returns:
        Tuple of ``(sanitized_intent, substitutions)``.  The
        ``substitutions`` list is the audit log: every replacement
        with original + redacted values for ``--dry-run`` review.
        With ``in_place``, ``sanitized_intent`` is ``intent``.
    """
    sanitized = intent if in_place else intent.model_copy(deep=True)
    table = _SubstitutionTable(_VRFS_OF_THE_PLATFORM.get(sanitized.source_vendor, frozenset()))
    subs: list[Substitution] = []

    # ---- top-level scalars ----
    if sanitized.hostname:
        new_value = table.redact_hostname(sanitized.hostname)
        subs.append(Substitution(
            category="hostname",
            field="hostname",
            original=sanitized.hostname,
            redacted=new_value,
        ))
        sanitized.hostname = new_value

    if sanitized.domain:
        new_value = table.redact_domain(sanitized.domain)
        subs.append(Substitution(
            category="domain",
            field="domain",
            original=sanitized.domain,
            redacted=new_value,
        ))
        sanitized.domain = new_value

    # ---- anycast-gateway MAC (system-wide DAG / SD-Access / VARP MAC) ----
    if sanitized.anycast_gateway_mac:
        new_mac = table.redact_mac(sanitized.anycast_gateway_mac)
        if new_mac != sanitized.anycast_gateway_mac:
            subs.append(Substitution(
                category="mac",
                field="anycast_gateway_mac",
                original=sanitized.anycast_gateway_mac,
                redacted=new_mac,
            ))
            sanitized.anycast_gateway_mac = new_mac

    # ---- host-list scalars (DNS / NTP / syslog) ----
    # DNS resolvers are IPs by protocol (RFC 2132 option 6); NTP + syslog
    # targets are commonly FQDNs, so those two also redact a DNS-name entry
    # (org-domain re-leak) via ``redact_host``.
    sanitized.dns_servers = _redact_ip_list(
        sanitized.dns_servers, "dns_servers", "ipv4-public", table, subs)
    sanitized.ntp_servers = _redact_ip_list(
        sanitized.ntp_servers, "ntp_servers", "ipv4-public", table, subs,
        redactor=table.redact_host)
    sanitized.syslog_servers = _redact_ip_list(
        sanitized.syslog_servers, "syslog_servers", "ipv4-public", table, subs,
        redactor=table.redact_host)

    # Which routing instances are a VLAN's, read before a name moves.
    evpn_instances = vlan_instances(sanitized)
    vlan_names = {vlan.name for vlan in sanitized.vlans if vlan.name}

    # ---- interfaces ----
    for i, iface in enumerate(sanitized.interfaces):
        if iface.description:
            redacted_desc = "description redacted"
            subs.append(Substitution(
                category="interface-description",
                field=f"interfaces[{i}].description",
                original=iface.description,
                redacted=redacted_desc,
            ))
            iface.description = redacted_desc
        if iface._alias is not None:
            iface._alias = ""

        if iface.vrf:
            new_vrf = table.redact_vrf_name(iface.vrf)
            if new_vrf != iface.vrf:
                subs.append(Substitution(
                    category="vrf-name",
                    field=f"interfaces[{i}].vrf",
                    original=iface.vrf,
                    redacted=new_vrf,
                ))
            iface.vrf = new_vrf

        # A tunnel's two ends.  The source interface is a port name and
        # stays; an address is redacted as every address is, and a
        # destination may be a host name, which re-leaks the domain.
        if iface.tunnel_source_address:
            new_source = table.redact_ip_string(iface.tunnel_source_address)
            if new_source != iface.tunnel_source_address:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"interfaces[{i}].tunnel_source_address",
                    original=iface.tunnel_source_address,
                    redacted=new_source,
                ))
                iface.tunnel_source_address = new_source
        if iface.tunnel_destination:
            new_destination = table.redact_host(iface.tunnel_destination)
            if new_destination != iface.tunnel_destination:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"interfaces[{i}].tunnel_destination",
                    original=iface.tunnel_destination,
                    redacted=new_destination,
                ))
                iface.tunnel_destination = new_destination

        for j, addr in enumerate(iface.ipv4_addresses):
            new_ip = table.redact_ipv4(addr.ip)
            if new_ip != addr.ip:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"interfaces[{i}].ipv4_addresses[{j}].ip",
                    original=addr.ip,
                    redacted=new_ip,
                ))
                addr.ip = new_ip
            # The anycast / VARP virtual-gateway address is a SIBLING of
            # ``.ip`` and is rendered verbatim by 5 codecs (Arista
            # ``ip address virtual``, Aruba ``active-gateway ip``, Junos,
            # NX-OS DAG, IOS-XE SD-Access).  A public one reveals real
            # routable infrastructure exactly like a VRRP/CARP VIP, so
            # redact it the same way (cache-keyed, so it tracks ``.ip``).
            if addr.virtual_gateway_address:
                new_vga = table.redact_ipv4(addr.virtual_gateway_address)
                if new_vga != addr.virtual_gateway_address:
                    subs.append(Substitution(
                        category="ipv4-public",
                        field=f"interfaces[{i}].ipv4_addresses[{j}].virtual_gateway_address",
                        original=addr.virtual_gateway_address,
                        redacted=new_vga,
                    ))
                    addr.virtual_gateway_address = new_vga
            # The anycast / VRRP virtual-gateway MAC sibling — burned-in or
            # operator-chosen, so the OUI leaks the hardware vendor; redact it
            # (well-known protocol vMACs are preserved by redact_mac).
            if addr.virtual_gateway_mac:
                new_vgm = table.redact_mac(addr.virtual_gateway_mac)
                if new_vgm != addr.virtual_gateway_mac:
                    subs.append(Substitution(
                        category="mac",
                        field=f"interfaces[{i}].ipv4_addresses[{j}].virtual_gateway_mac",
                        original=addr.virtual_gateway_mac,
                        redacted=new_vgm,
                    ))
                    addr.virtual_gateway_mac = new_vgm

        for j, addr in enumerate(iface.ipv6_addresses):
            new_ip = table.redact_ipv6(addr.ip)
            if new_ip != addr.ip:
                subs.append(Substitution(
                    category="ipv6-public",
                    field=f"interfaces[{i}].ipv6_addresses[{j}].ip",
                    original=addr.ip,
                    redacted=new_ip,
                ))
                addr.ip = new_ip
            if addr.virtual_gateway_address:
                new_vga = table.redact_ipv6(addr.virtual_gateway_address)
                if new_vga != addr.virtual_gateway_address:
                    subs.append(Substitution(
                        category="ipv6-public",
                        field=f"interfaces[{i}].ipv6_addresses[{j}].virtual_gateway_address",
                        original=addr.virtual_gateway_address,
                        redacted=new_vga,
                    ))
                    addr.virtual_gateway_address = new_vga
            if addr.virtual_gateway_mac:
                new_vgm = table.redact_mac(addr.virtual_gateway_mac)
                if new_vgm != addr.virtual_gateway_mac:
                    subs.append(Substitution(
                        category="mac",
                        field=f"interfaces[{i}].ipv6_addresses[{j}].virtual_gateway_mac",
                        original=addr.virtual_gateway_mac,
                        redacted=new_vgm,
                    ))
                    addr.virtual_gateway_mac = new_vgm

        # ---- VRRP / CARP / HSRP authentication ----
        # Cleartext-bearing: the ``plain:`` / ``carp-key:`` schemes
        # hold the literal secret and ``md5:`` holds a key-string, all
        # of which the renderers emit back verbatim.  Preserve the
        # ``<scheme>:`` prefix (each renderer slices a scheme-width
        # prefix and branches on ``startswith``) and redact only the
        # value portion.
        for k, group in enumerate(iface.vrrp_groups):
            if group.authentication:
                new_auth = table.redact_vrrp_authentication(group.authentication)
                subs.append(Substitution(
                    category="vrrp-authentication",
                    field=f"interfaces[{i}].vrrp_groups[{k}].authentication",
                    original=group.authentication,
                    redacted=new_auth,
                ))
                group.authentication = new_auth
            if group.description:
                subs.append(Substitution(
                    category="vrrp-description",
                    field=f"interfaces[{i}].vrrp_groups[{k}].description",
                    original=group.description,
                    redacted="description redacted",
                ))
                group.description = "description redacted"
            # The per-group virtual MAC — a configured override (Arista VARP /
            # operator-set) leaks the OUI; redact it.  The protocol-standard
            # VRRP/HSRP/CARP vMACs derived from the group ID are preserved by
            # redact_mac (well-known, non-identifying).
            if group.virtual_mac:
                new_vmac = table.redact_mac(group.virtual_mac)
                if new_vmac != group.virtual_mac:
                    subs.append(Substitution(
                        category="mac",
                        field=f"interfaces[{i}].vrrp_groups[{k}].virtual_mac",
                        original=group.virtual_mac,
                        redacted=new_vmac,
                    ))
                    group.virtual_mac = new_vmac

            # The virtual IP is frequently the public-facing HA gateway
            # address — redact it like every other IP field (the sibling
            # ``authentication`` secret above was redacted, but the VIP
            # bypassed sanitisation entirely before this).  ``redact_ip_
            # string`` handles both the IPv4 and IPv6 VIP lists; private
            # VIPs (the LAN-gateway common case) are preserved.
            if group.virtual_ips:
                new_vips: list[str] = []
                for m, vip in enumerate(group.virtual_ips):
                    new_vip = table.redact_ip_string(vip)
                    if new_vip != vip:
                        subs.append(Substitution(
                            category="ipv4-public",
                            field=(f"interfaces[{i}].vrrp_groups[{k}]"
                                   f".virtual_ips[{m}]"),
                            original=vip,
                            redacted=new_vip,
                        ))
                    new_vips.append(new_vip)
                group.virtual_ips = new_vips
            if group.virtual_ipv6s:
                new_vip6s: list[str] = []
                for m, vip in enumerate(group.virtual_ipv6s):
                    new_vip = table.redact_ip_string(vip)
                    if new_vip != vip:
                        subs.append(Substitution(
                            category="ipv6-public",
                            field=(f"interfaces[{i}].vrrp_groups[{k}]"
                                   f".virtual_ipv6s[{m}]"),
                            original=vip,
                            redacted=new_vip,
                        ))
                    new_vip6s.append(new_vip)
                group.virtual_ipv6s = new_vip6s

    # ---- VLAN SVI IPv4 addresses ----
    # R-16 / CF-04: SVI L3 addressing lives on ``CanonicalVlan.
    # ipv4_addresses`` (intent.py), a SEPARATE field from
    # ``interfaces[].ipv4_addresses``.  The interface walk above does
    # NOT reach it.  On Aruba AOS-S the SVI is a property of the VLAN
    # (no sibling interface) and renders straight off this list, so a
    # public SVI IP would otherwise survive sanitisation verbatim;
    # Junos IRB folds here too, and Cisco/Arista keep an independent
    # synthesised copy.  ``redact_ipv4`` is cache-keyed by IP string,
    # so a copy that mirrors an interface address resolves to the SAME
    # docs-range substitute (cross-reference stable).
    for i, vlan in enumerate(sanitized.vlans):
        # R-16 / CF-04 follow-up (v0.4.0 self-audit): VLAN name +
        # description are operator free text (``CEO-OFFICE``,
        # ``Jane-Desk x4012``).  Name is redacted via a stable table so
        # every ``vlan members <name>`` cross-reference stays consistent;
        # description → opaque placeholder.
        if vlan.name:
            new_name = table.redact_vlan_name(vlan.name)
            subs.append(Substitution(
                category="vlan-name",
                field=f"vlans[{i}].name",
                original=vlan.name,
                redacted=new_name,
            ))
            vlan.name = new_name
        if vlan.description:
            subs.append(Substitution(
                category="vlan-description",
                field=f"vlans[{i}].description",
                original=vlan.description,
                redacted="description redacted",
            ))
            vlan.description = "description redacted"

        for j, addr in enumerate(vlan.ipv4_addresses):
            new_ip = table.redact_ipv4(addr.ip)
            if new_ip != addr.ip:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"vlans[{i}].ipv4_addresses[{j}].ip",
                    original=addr.ip,
                    redacted=new_ip,
                ))
                addr.ip = new_ip
            # Anycast/VARP virtual-gateway companion on the SVI address —
            # same leak class as the interface site above (the SVI's
            # ``active-gateway`` / ``ip address virtual`` line).
            if addr.virtual_gateway_address:
                new_vga = table.redact_ipv4(addr.virtual_gateway_address)
                if new_vga != addr.virtual_gateway_address:
                    subs.append(Substitution(
                        category="ipv4-public",
                        field=f"vlans[{i}].ipv4_addresses[{j}].virtual_gateway_address",
                        original=addr.virtual_gateway_address,
                        redacted=new_vga,
                    ))
                    addr.virtual_gateway_address = new_vga
            if addr.virtual_gateway_mac:
                new_vgm = table.redact_mac(addr.virtual_gateway_mac)
                if new_vgm != addr.virtual_gateway_mac:
                    subs.append(Substitution(
                        category="mac",
                        field=f"vlans[{i}].ipv4_addresses[{j}].virtual_gateway_mac",
                        original=addr.virtual_gateway_mac,
                        redacted=new_vgm,
                    ))
                    addr.virtual_gateway_mac = new_vgm

    # ---- local users (usernames + hashed passwords) ----
    # Phase-3 R6.1: redact the username too.  Operator-chosen
    # usernames (`alice`, `john.smith`, or the Windows-login-mirror
    # case `user12`) are operator-PII when shared in public bug
    # reports — leaking them enables operator-correlation attacks
    # ("the operator at this org uses the same login on their laptop
    # and their network gear; let me cross-reference with public
    # social profiles").  The hashed-password redaction below stays
    # unchanged.
    for i, user in enumerate(sanitized.local_users):
        if user.name:
            new_name = table.redact_local_user_name(user.name)
            subs.append(Substitution(
                category="local-user-name",
                field=f"local_users[{i}].name",
                original=user.name,
                redacted=new_name,
            ))
            user.name = new_name
        if user.hashed_password:
            new_hash = table.redact_hash(user.hashed_password)
            subs.append(Substitution(
                category="local-user-hash",
                field=f"local_users[{i}].hashed_password",
                original=user.hashed_password,
                redacted=new_hash,
            ))
            user.hashed_password = new_hash
        # The user group a remote server lets the account in through: a
        # name the operator chose, as often as not the organisation's.
        if user.remote_login is not None and user.remote_login.group:
            new_group = table.redact_user_group_name(user.remote_login.group)
            subs.append(Substitution(
                category="user-group-name",
                field=f"local_users[{i}].remote_login.group",
                original=user.remote_login.group,
                redacted=new_group,
            ))
            user.remote_login.group = new_group
        # Where the account may log in from: an operator's own networks.
        user.allowed_from = _redact_ip_list(
            user.allowed_from, f"local_users[{i}].allowed_from",
            "ipv4-public", table, subs, redactor=table.redact_cidr,
        )

    # ---- SNMP (community + v3 passphrases) ----
    if sanitized.snmp:
        for index, community in enumerate(sanitized.snmp.communities):
            if not community.community:
                continue
            new_value = table.redact_community(community.community)
            subs.append(Substitution(
                category="snmp-community",
                field=f"snmp.communities[{index}].community",
                original=community.community,
                redacted=new_value,
            ))
            community.community = new_value

        # R-16 / CF-04: SNMP contact + location are operator PII.
        # ``contact`` commonly carries an email / name
        # (``admin@corp.example``, ``"Jane Doe x4012"``); ``location``
        # carries a physical site / street address.  Free-text →
        # opaque placeholder (mirrors the ``description redacted``
        # pattern), NOT an IP redaction.
        if sanitized.snmp.contact:
            redacted_contact = "<contact redacted>"
            subs.append(Substitution(
                category="snmp-contact",
                field="snmp.contact",
                original=sanitized.snmp.contact,
                redacted=redacted_contact,
            ))
            sanitized.snmp.contact = redacted_contact

        if sanitized.snmp.location:
            redacted_location = "<location redacted>"
            subs.append(Substitution(
                category="snmp-location",
                field="snmp.location",
                original=sanitized.snmp.location,
                redacted=redacted_location,
            ))
            sanitized.snmp.location = redacted_location

        # R-16 / CF-04: SNMP trap-target hosts.  Public IPv4/IPv6 → docs
        # range; private / loopback preserved.  A trap target written as an
        # FQDN re-leaks the org domain, so route through ``redact_host``
        # (65f9c01 #20) — bare single labels still pass through.  A
        # host's own community is a community like any other, and is
        # given the same placeholder as the community of that value
        # (``redact_community``), so a host still names the community it
        # names in the source.
        for j, trap_host in enumerate(sanitized.snmp.trap_hosts):
            new_host = table.redact_host(trap_host.address)
            if new_host != trap_host.address:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"snmp.trap_hosts[{j}].address",
                    original=trap_host.address,
                    redacted=new_host,
                ))
                trap_host.address = new_host
            if trap_host.community:
                new_value = table.redact_community(trap_host.community)
                subs.append(Substitution(
                    category="snmp-community",
                    field=f"snmp.trap_hosts[{j}].community",
                    original=trap_host.community,
                    redacted=new_value,
                ))
                trap_host.community = new_value

        # The networks whose managers may query a community (a FortiOS
        # record's hosts): a public one is redacted as any address is,
        # its prefix length kept.
        for index, community in enumerate(sanitized.snmp.communities):
            if community.clients:
                community.clients = _redact_ip_list(
                    community.clients, f"snmp.communities[{index}].clients",
                    "ipv4-public", table, subs, redactor=table.redact_cidr,
                )

        for j, v3user in enumerate(sanitized.snmp.v3_users):
            # Phase-3 R6.1: redact the SNMPv3 username too (same
            # rationale as local-user-name above — USM securityName
            # is operator-chosen identity).
            if v3user.name:
                new_name = table.redact_snmpv3_user_name(v3user.name)
                subs.append(Substitution(
                    category="snmpv3-user-name",
                    field=f"snmp.v3_users[{j}].name",
                    original=v3user.name,
                    redacted=new_name,
                ))
                v3user.name = new_name
            if v3user.auth_passphrase:
                new_value = table.redact_secret("AUTH")
                subs.append(Substitution(
                    category="snmpv3-auth",
                    field=f"snmp.v3_users[{j}].auth_passphrase",
                    original=v3user.auth_passphrase,
                    redacted=new_value,
                ))
                v3user.auth_passphrase = new_value
            if v3user.priv_passphrase:
                new_value = table.redact_secret("PRIV")
                subs.append(Substitution(
                    category="snmpv3-priv",
                    field=f"snmp.v3_users[{j}].priv_passphrase",
                    original=v3user.priv_passphrase,
                    redacted=new_value,
                ))
                v3user.priv_passphrase = new_value
            if v3user.engine_id:
                new_value = table.redact_secret("SNMPV3-ENGINE-ID")
                subs.append(Substitution(
                    category="snmpv3-engine-id",
                    field=f"snmp.v3_users[{j}].engine_id",
                    original=v3user.engine_id,
                    redacted=new_value,
                ))
                v3user.engine_id = new_value

        # A trap host sent SNMPv3 notifications names its user, and is
        # given the placeholder that user is given, so that it still
        # names the user it names in the source.  After the users, so
        # that they are numbered in their own order.
        for j, trap_host in enumerate(sanitized.snmp.trap_hosts):
            if trap_host.v3_user:
                new_name = table.redact_snmpv3_user_name(trap_host.v3_user)
                subs.append(Substitution(
                    category="snmpv3-user-name",
                    field=f"snmp.trap_hosts[{j}].v3_user",
                    original=trap_host.v3_user,
                    redacted=new_name,
                ))
                trap_host.v3_user = new_name

    # ---- RADIUS server host + shared secret (field name: ``key``) ----
    for i, server in enumerate(sanitized.radius_servers):
        # R-16 / CF-04: the RADIUS server address is network-
        # identifying.  Public IPv4/IPv6 → docs range; private preserved.
        # An FQDN target re-leaks the org domain, so route through
        # ``redact_host`` (65f9c01 #20) — bare single labels pass through.
        if server.host:
            new_host = table.redact_host(server.host)
            if new_host != server.host:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"radius_servers[{i}].host",
                    original=server.host,
                    redacted=new_host,
                ))
                server.host = new_host
        if server.key:
            new_value = table.redact_secret("RADIUS")
            subs.append(Substitution(
                category="radius-shared-secret",
                field=f"radius_servers[{i}].key",
                original=server.key,
                redacted=new_value,
            ))
            server.key = new_value

    # ---- DHCP pool DNS servers + gateway ----
    for i, pool in enumerate(sanitized.dhcp_servers):
        new_dns = []
        for j, ip in enumerate(pool.dns_servers):
            new_ip = table.redact_ip_string(ip)
            if new_ip != ip:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"dhcp_servers[{i}].dns_servers[{j}]",
                    original=ip,
                    redacted=new_ip,
                ))
            new_dns.append(new_ip)
        pool.dns_servers = new_dns

        # R-16 / CF-04: pool gateway (sibling of the already-redacted
        # static-route gateway).  Public IPv4 → docs range; private
        # preserved (the common case for a LAN default-gateway).
        if pool.gateway:
            new_gw = table.redact_ip_string(pool.gateway)
            if new_gw != pool.gateway:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"dhcp_servers[{i}].gateway",
                    original=pool.gateway,
                    redacted=new_gw,
                ))
                pool.gateway = new_gw

        # Pool range bounds + served subnet are network-location PII
        # (sibling of the already-redacted gateway / dns_servers on the
        # same record — the trust asymmetry the audit flagged).  Public
        # IPv4/IPv6 → docs range; private (the common LAN case) preserved.
        # ``network`` is a CIDR, so redact only its host portion and keep
        # the prefix length.
        if pool.start_ip:
            new_start = table.redact_ip_string(pool.start_ip)
            if new_start != pool.start_ip:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"dhcp_servers[{i}].start_ip",
                    original=pool.start_ip,
                    redacted=new_start,
                ))
                pool.start_ip = new_start
        if pool.end_ip:
            new_end = table.redact_ip_string(pool.end_ip)
            if new_end != pool.end_ip:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"dhcp_servers[{i}].end_ip",
                    original=pool.end_ip,
                    redacted=new_end,
                ))
                pool.end_ip = new_end
        for j, run in enumerate(pool.more_ranges):
            for end in ("start_ip", "end_ip"):
                value = getattr(run, end)
                if not value:
                    continue
                new_value = table.redact_ip_string(value)
                if new_value != value:
                    subs.append(Substitution(
                        category="ipv4-public",
                        field=f"dhcp_servers[{i}].more_ranges[{j}].{end}",
                        original=value,
                        redacted=new_value,
                    ))
                    setattr(run, end, new_value)
        if pool.network:
            new_net = table.redact_cidr(pool.network)
            if new_net != pool.network:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"dhcp_servers[{i}].network",
                    original=pool.network,
                    redacted=new_net,
                ))
                pool.network = new_net

        # v0.4.0 self-audit: the DHCP domain-name is an internal DNS
        # suffix (``corp.acme.example``) — operator/org-identifying PII.
        # Reuse the domain table so it matches the top-level domain
        # redaction style (and stays stable if the same suffix recurs).
        if pool.domain_name:
            new_domain = table.redact_domain(pool.domain_name)
            subs.append(Substitution(
                category="domain",
                field=f"dhcp_servers[{i}].domain_name",
                original=pool.domain_name,
                redacted=new_domain,
            ))
            pool.domain_name = new_domain

    # ---- static-route destinations + gateways + descriptions ----
    for i, route in enumerate(sanitized.static_routes):
        # The destination prefix is a sibling of the already-redacted
        # gateway on the same record — a public destination CIDR (a route
        # to a provider / peer / branch block) is as network-identifying as
        # the next hop, yet bypassed sanitisation entirely before this.
        # ``redact_cidr`` preserves the prefix length; private destinations
        # (the common LAN / aggregate case) are preserved (audit 65f9c01 #20).
        if route.destination:
            new_dest = table.redact_cidr(route.destination)
            if new_dest != route.destination:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"static_routes[{i}].destination",
                    original=route.destination,
                    redacted=new_dest,
                ))
                route.destination = new_dest
        if route.gateway:
            new_gw = table.redact_ip_string(route.gateway)
            if new_gw != route.gateway:
                subs.append(Substitution(
                    category="ipv4-public",
                    field=f"static_routes[{i}].gateway",
                    original=route.gateway,
                    redacted=new_gw,
                ))
                route.gateway = new_gw
        if route.description:
            subs.append(Substitution(
                category="static-route-description",
                field=f"static_routes[{i}].description",
                original=route.description,
                redacted="description redacted",
            ))
            route.description = "description redacted"
        if route.vrf:
            new_vrf = table.redact_vrf_name(route.vrf)
            if new_vrf != route.vrf:
                subs.append(Substitution(
                    category="vrf-name",
                    field=f"static_routes[{i}].vrf",
                    original=route.vrf,
                    redacted=new_vrf,
                ))
            route.vrf = new_vrf

    # ---- Tier-3 carry-through — strip entirely ----
    if sanitized.dropped_tier3_sections:
        n = len(sanitized.dropped_tier3_sections)
        subs.append(Substitution(
            category="tier3-stripped",
            field="dropped_tier3_sections",
            original=f"{n} entries",
            redacted="(stripped)",
        ))
        sanitized.dropped_tier3_sections = []

    # ---- The names of the roles the config defines -- strip ----
    # Each names a definition the rows above held, which the sanitised
    # text does not hold either: an account in one is written as the
    # source names it, and a role no account names is not shown.
    if sanitized.roles_defined:
        subs.append(Substitution(
            category="tier3-stripped",
            field="roles_defined",
            original=f"{len(sanitized.roles_defined)} entries",
            redacted="(stripped)",
        ))
        sanitized.roles_defined = []

    # ---- Tier-3 raw_sections carry-through — strip entirely ----
    # Defense-in-depth (audit finding DATA-02): no production parser
    # populates raw_sections today, but the IOS-XE renderer emits any
    # entries verbatim, so a future parser that fills it must not be
    # able to round-trip unredacted vendor text through the sanitiser.
    if sanitized.raw_sections:
        n = len(sanitized.raw_sections)
        subs.append(Substitution(
            category="tier3-stripped",
            field="raw_sections",
            original=f"{n} entries",
            redacted="(stripped)",
        ))
        sanitized.raw_sections = {}

    # ---- routing-instance descriptions + RD / route-targets ----
    # A VLAN's EVPN instance keeps the name its VLAN has now, or the one
    # made of the VLAN's id alone: a renderer finds the VLAN by it, and
    # given a VRF's placeholder the ``vlan <id>`` block of an EOS
    # ``router bgp`` was not in the output (up to 0.8.2).
    of_a_vlan = {
        id(ri): table.redact_vlan_name(ri.name) if ri.name in vlan_names else ri.name
        for _, ri in evpn_instances
    }
    for i, ri in enumerate(sanitized.routing_instances):
        if ri.name:
            new_name = of_a_vlan.get(id(ri)) or table.redact_vrf_name(ri.name)
            if new_name != ri.name:
                subs.append(Substitution(
                    category="vrf-name",
                    field=f"routing_instances[{i}].name",
                    original=ri.name,
                    redacted=new_name,
                ))
            ri.name = new_name
        if ri.description:
            subs.append(Substitution(
                category="routing-instance-description",
                field=f"routing_instances[{i}].description",
                original=ri.description,
                redacted="description redacted",
            ))
            ri.description = "description redacted"
        if ri.route_distinguisher:
            new_rd = table.redact_route_target(ri.route_distinguisher)
            # The `!=` guard mirrors _redact_route_target_list, which has
            # always had it.  Without it this walk logged a
            # `route-distinguisher` substitution for a value that came back
            # unchanged -- so once `auto` passes through, the audit trail
            # would claim a redaction that did not happen.  An audit log that
            # over-reports is as untrustworthy as one that under-reports.
            if new_rd != ri.route_distinguisher:
                subs.append(Substitution(
                    category="route-distinguisher",
                    field=f"routing_instances[{i}].route_distinguisher",
                    original=ri.route_distinguisher,
                    redacted=new_rd,
                ))
            ri.route_distinguisher = new_rd
        ri.rt_imports = _redact_route_target_list(
            ri.rt_imports, f"routing_instances[{i}].rt_imports", table, subs
        )
        ri.rt_exports = _redact_route_target_list(
            ri.rt_exports, f"routing_instances[{i}].rt_exports", table, subs
        )

    # ---- VXLAN / EVPN overlay (BUM mcast group, VTEP flood-list, Type-5
    #      route-targets + advertised prefix) — network-identifying fabric
    #      values that bypassed every field-typed redaction above ----
    for i, vni in enumerate(sanitized.vxlan_vnis):
        if vni.mcast_group:
            new_g = table.redact_mcast_group(vni.mcast_group)
            if new_g != vni.mcast_group:
                subs.append(Substitution(
                    category="mcast-group",
                    field=f"vxlan_vnis[{i}].mcast_group",
                    original=vni.mcast_group,
                    redacted=new_g,
                ))
                vni.mcast_group = new_g
        vni.flood_list = _redact_ip_list(
            vni.flood_list, f"vxlan_vnis[{i}].flood_list", "vtep-flood", table, subs
        )
        # The VTEP's own address (AOS-CX ``source ip``, VyOS
        # ``source-address``), from the table the interface addresses
        # use, so that it stays the address of the loopback that holds
        # it.  Up to 0.8.2 it sat in ``source_interface``, which no
        # pass redacts, and a public one was written out as it was.
        if vni.source_address:
            new_src = table.redact_ip_string(vni.source_address)
            if new_src != vni.source_address:
                subs.append(Substitution(
                    category="vtep-source",
                    field=f"vxlan_vnis[{i}].source_address",
                    original=vni.source_address,
                    redacted=new_src,
                ))
                vni.source_address = new_src
    for i, r5 in enumerate(sanitized.evpn_type5_routes):
        if r5.vrf:
            new_vrf = table.redact_vrf_name(r5.vrf)
            if new_vrf != r5.vrf:
                subs.append(Substitution(
                    category="vrf-name",
                    field=f"evpn_type5_routes[{i}].vrf",
                    original=r5.vrf,
                    redacted=new_vrf,
                ))
            r5.vrf = new_vrf
        r5.rt_imports = _redact_route_target_list(
            r5.rt_imports, f"evpn_type5_routes[{i}].rt_imports", table, subs
        )
        r5.rt_exports = _redact_route_target_list(
            r5.rt_exports, f"evpn_type5_routes[{i}].rt_exports", table, subs
        )
        if r5.prefix:
            new_p = table.redact_cidr(r5.prefix)
            if new_p != r5.prefix:
                subs.append(Substitution(
                    category="evpn-type5-prefix",
                    field=f"evpn_type5_routes[{i}].prefix",
                    original=r5.prefix,
                    redacted=new_p,
                ))
                r5.prefix = new_p

    # ---- Junos apply-groups verbatim carry-through — strip entirely ----
    # v0.4.0 self-audit (HIGH): ``group_content`` holds the verbatim
    # token tails of every applied ``set groups <G> ...`` line, and the
    # Junos renderer re-emits them byte-for-byte — so a password hash,
    # SNMP community, or username placed INSIDE an apply-group bypasses
    # every field-typed redaction above and round-trips unredacted.  The
    # flattened canonical surfaces (local_users, snmp.communities, ...) are
    # already redacted, so dropping the verbatim group bodies loses no
    # *modelled* intent; strip fail-closed like raw_sections rather than
    # re-parsing arbitrary group bodies (same defense-in-depth posture).
    if sanitized.group_content:
        subs.append(Substitution(
            category="apply-groups-stripped",
            field="group_content",
            original=f"{len(sanitized.group_content)} group(s)",
            redacted="(stripped)",
        ))
        sanitized.group_content = {}
    if sanitized.apply_groups:
        subs.append(Substitution(
            category="apply-groups-stripped",
            field="apply_groups",
            original=f"{len(sanitized.apply_groups)} reference(s)",
            redacted="(stripped)",
        ))
        sanitized.apply_groups = []

    return sanitized, subs


# ---------------------------------------------------------------------------
# Substitution-table — counter-per-session for cross-reference stability
# ---------------------------------------------------------------------------

def _ipv4_is_public(addr: ipaddress.IPv4Address) -> bool:
    """True iff *addr* is a globally-routable IPv4 the sanitizer must
    redact — the exact inverse of :meth:`_SubstitutionTable.redact_ipv4`'s
    preserve set (private / loopback / link-local / multicast / reserved /
    unspecified, the three RFC 5737 docs ranges, and CGNAT)."""
    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    ):
        return False
    if str(addr).startswith(("192.0.2.", "198.51.100.", "203.0.113.")):
        return False
    return addr not in ipaddress.ip_network("100.64.0.0/10")


def _embedded_public_ipv4(
    addr: ipaddress.IPv6Address,
) -> ipaddress.IPv4Address | None:
    """Return the embedded IPv4 of an IPv6 *transition* address (6to4,
    IPv4-mapped, IPv4-compatible, NAT64, Teredo) **iff** that IPv4 is
    public/global and would otherwise leak.

    These formats carry a routable IPv4 in their low bits, but the
    address frequently classifies as ``is_private`` / ``is_reserved`` at
    the v6 layer (6to4 ``2002::/16`` is private, NAT64 ``64:ff9b::/96``
    is reserved, Teredo ``2001:0::/32`` is private), so ``redact_ipv6``'s
    preserve branch emitted them verbatim — leaking the embedded public
    IPv4 (audit 276eaeb T0-4).  Returns ``None`` when no transition IPv4
    is present, or the embedded IPv4 is itself private / docs / reserved
    (nothing to leak — e.g. ``2002:c0a8:0101::`` embeds 192.168.1.1).

    The transition-format extraction is shared with the egress allow-list
    via :func:`netcanon.ip_transition.embedded_ipv4s` (SEC-3 / #42)."""
    for v4 in embedded_ipv4s(addr):
        if _ipv4_is_public(v4):
            return v4
    return None


#: The VRFs a platform names itself, by codec, where its parser puts the
#: name in the tree with no line of the config that states it.
_VRFS_OF_THE_PLATFORM: dict[str, frozenset[str]] = {
    "aruba_aoscx": frozenset({"mgmt"}),
    "cisco_nxos": frozenset({"management"}),
    "dell_os10": frozenset({"management"}),
    "juniper_junos": frozenset({"mgmt_junos"}),
}


class _SubstitutionTable:
    """Per-session redaction table.

    Same input value → same output across the whole config so
    cross-references survive (a hostname referenced in 5 places gets
    the same redacted value all 5 times).

    Args:
        vrfs_kept: The VRF names that are the platform's, not the
            operator's, and stay as they are.
    """

    def __init__(self, vrfs_kept: frozenset[str] = frozenset()) -> None:
        self._vrfs_kept = vrfs_kept
        self._hostnames: dict[str, str] = {}
        self._domains: dict[str, str] = {}
        self._ipv4: dict[str, str] = {}
        self._ipv6: dict[str, str] = {}
        self._ipv6_counter: int = 0
        self._communities: dict[str, str] = {}
        self._secret_counters: dict[str, int] = {}
        self._hash_counter: int = 0
        self._docs_range_counters = {
            "192.0.2": 0,
            "198.51.100": 0,
            "203.0.113": 0,
        }
        # Phase-3 R6.1 additions — operator-chosen identity strings
        # (usernames) that the renderer must preserve across cross-
        # references.  E.g. if an AAA stanza references a local user
        # by name, the rename must apply consistently in both the
        # user definition AND the AAA reference.
        self._local_user_names: dict[str, str] = {}
        self._user_group_names: dict[str, str] = {}
        self._snmpv3_user_names: dict[str, str] = {}
        self._vlan_names: dict[str, str] = {}
        # VRF / routing-instance names — operator-chosen labels that can encode
        # customer / tenant identity (``Tenant_A``, ``ACME-MGMT``), the same
        # risk class as a VLAN name.  Keyed by name string across the
        # routing-instance definition AND every interface / static-route /
        # EVPN-Type5 record that references it, so the rename is
        # cross-reference-stable (audit 81d9740 #5).
        self._vrf_names: dict[str, str] = {}
        # Overlay (EVPN/VXLAN/VRF) identifiers — network-identifying AND
        # cross-referenced (a VRF's RD recurs as a route-target across
        # sibling VRFs + EVPN Type-5 routes; a VXLAN BUM group recurs
        # across VNIs), so they redact cross-reference-stable like the
        # name maps above.
        self._route_targets: dict[str, str] = {}
        self._mcast_groups: dict[str, str] = {}
        # DNS-name host fields (NTP / syslog / SNMP-trap / RADIUS targets
        # written as FQDNs) re-leak the org domain.  Map each distinct
        # name to a stable opaque placeholder so cross-references survive.
        self._host_names: dict[str, str] = {}
        # Burned-in / operator-assigned MACs (anycast virtual-gateway MAC,
        # VRRP virtual MAC) — the OUI reveals the hardware vendor and the
        # full address is device-unique, so a public bug report leaks it.
        # Map each to a stable RFC 7042 documentation MAC; well-known
        # protocol vMACs are preserved (see :meth:`redact_mac`).
        self._macs: dict[str, str] = {}

    def redact_hostname(self, name: str) -> str:
        if name not in self._hostnames:
            self._hostnames[name] = f"device-{len(self._hostnames) + 1}"
        return self._hostnames[name]

    def redact_domain(self, domain: str) -> str:
        if domain not in self._domains:
            self._domains[domain] = f"example-{len(self._domains) + 1}.test"
        return self._domains[domain]

    def redact_ipv4(self, ip: str) -> str:
        """Redact a public IPv4; preserve private / loopback / docs / CGNAT."""
        if ip in self._ipv4:
            return self._ipv4[ip]
        try:
            addr = ipaddress.IPv4Address(ip)
        except ValueError:
            return ip
        if not _ipv4_is_public(addr):
            # private / loopback / link-local / multicast / reserved /
            # unspecified / docs-range / CGNAT — preserve verbatim.
            return ip
        # Public — substitute via cycle through the three docs ranges
        ranges = ["192.0.2", "198.51.100", "203.0.113"]
        chosen = ranges[len(self._ipv4) % 3]
        self._docs_range_counters[chosen] += 1
        host = self._docs_range_counters[chosen]
        if host > 254:  # wrap if we somehow exceed 254 unique IPs per range
            host = ((host - 1) % 254) + 1
        new_ip = f"{chosen}.{host}"
        self._ipv4[ip] = new_ip
        return new_ip

    def redact_ipv6(self, ip: str) -> str:
        """Redact a public/global IPv6 address; preserve ULA / link-local /
        loopback / unspecified / multicast / documentation.

        Mirrors :meth:`redact_ipv4`.  Global unicast maps to a
        deterministic RFC 3849 documentation address (``2001:db8::N``),
        cache-keyed by the source string so the same address redacts
        identically everywhere (cross-reference stable).  Preserved
        as-is: ULA ``fc00::/7``, link-local ``fe80::/10``, loopback
        ``::1``, unspecified ``::``, multicast ``ff00::/8``, reserved,
        and the documentation range ``2001:db8::/32`` itself.

        Exception (audit 276eaeb T0-4): IPv6 *transition* formats (6to4,
        IPv4-mapped, IPv4-compatible, NAT64, Teredo) embed a routable
        IPv4 yet often classify as private/reserved at the v6 layer, so
        they are checked *before* the preserve branch and redacted when
        the embedded IPv4 is public — see :func:`_embedded_public_ipv4`.
        """
        if ip in self._ipv6:
            return self._ipv6[ip]
        try:
            addr = ipaddress.IPv6Address(ip)
        except ValueError:
            return ip
        # Transition address embedding a public IPv4 — redact before the
        # preserve branch below would emit it verbatim and leak the v4.
        if _embedded_public_ipv4(addr) is not None:
            return self._substitute_ipv6(ip)
        # ``is_private`` already covers ULA, link-local, loopback,
        # unspecified, and the 2001:db8::/32 docs range; the rest are
        # listed explicitly for self-documentation / defensive belt.
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            return ip
        if addr in ipaddress.ip_network("2001:db8::/32"):
            return ip
        # Public global unicast — substitute a deterministic docs address.
        return self._substitute_ipv6(ip)

    def _substitute_ipv6(self, ip: str) -> str:
        """Allocate the next deterministic RFC 3849 docs address
        (``2001:db8::N``) for *ip* and cache it (cross-reference stable)."""
        self._ipv6_counter += 1
        new_ip = f"2001:db8::{self._ipv6_counter:x}"
        self._ipv6[ip] = new_ip
        return new_ip

    def redact_ip_string(self, value: str) -> str:
        """Redact a public IPv4 *or* IPv6 address in a free-form string
        field; preserve private addresses and non-IP content."""
        try:
            ipaddress.IPv4Address(value)
            return self.redact_ipv4(value)
        except ValueError:
            pass
        try:
            ipaddress.IPv6Address(value)
            return self.redact_ipv6(value)
        except ValueError:
            return value

    def redact_cidr(self, value: str) -> str:
        """Redact the address portion of a ``host/prefix`` CIDR string,
        preserving the prefix length.  Bare addresses (no ``/``) are
        redacted whole; non-IP content is returned verbatim."""
        addr, sep, prefix = value.partition("/")
        new_addr = self.redact_ip_string(addr)
        return f"{new_addr}{sep}{prefix}" if sep else new_addr

    def redact_host(self, value: str) -> str:
        """Redact a host field that may be an IP *OR* a DNS name.

        IP literals go through :meth:`redact_ip_string` (public → docs
        range; private / loopback preserved) — unchanged behaviour.

        A multi-label DNS name re-leaks the operator's domain: not just
        ``syslog.corp.example.com`` (where the suffix is the org domain)
        but also a bare registered domain like ``acme.com`` (where the
        *first* label is the org).  Because the registered-domain boundary
        can't be found reliably without a public-suffix list, the whole
        name is mapped to a stable opaque placeholder
        (``host-N.example.test``) — same name → same placeholder across the
        config, so cross-references survive.  This deliberately also
        redacts public service names (``pool.ntp.org``): a sanitised config
        is for sharing, and over-redacting a public pool is harmless.

        A bare single label (``localhost`` / ``nms`` — no dot, no domain to
        leak) and any non-host free text are returned unchanged.
        """
        try:
            ipaddress.IPv4Address(value)
            return self.redact_ipv4(value)
        except ValueError:
            pass
        try:
            ipaddress.IPv6Address(value)
            return self.redact_ipv6(value)
        except ValueError:
            pass
        if "." in value and _HOSTNAME_RE.match(value):
            if value not in self._host_names:
                self._host_names[value] = (
                    f"host-{len(self._host_names) + 1}.example.test"
                )
            return self._host_names[value]
        return value

    def redact_route_target(self, value: str) -> str:
        """Cross-reference-stable RD / route-target redaction.

        A route-distinguisher and the route-targets that import/export it
        are network-identifying — they encode the operator's ASN (or a
        loopback IP) plus an internal index — and they are *correlated*:
        a VRF's RD often equals its RT, and the same RT recurs on the
        EVPN Type-5 routes and sibling VRFs that share the VPN.  Map each
        distinct ``<left>:<right>`` token to a stable placeholder built on
        the RFC 5398 documentation ASN ``64496`` so the correlation
        structure survives while the real ASN/IP and index are hidden.
        Same input → same output across the whole config.

        **A derivation keyword is passed through untouched.**  `auto` is not
        an identity — it is an instruction to the device to derive the value
        itself — so redacting it protected nobody and did two kinds of damage:

        * **Fabrication.** It replaced a keyword the operator wrote with a
          synthetic value they never wrote, which is what AGENTS.md's
          "declare it, don't invent it" forbids.  It also contradicted a
          shipped promise: `docs/CAPABILITIES.md` tells operators the keyword
          is preserved "rather than inventing a value", and a same-vendor
          re-render of a sanitised tree emitted ` rd 64496:1`.
        * **Collision — the worse half.**  This map is keyed on the value
          string, which is safe while every string is an identity: two
          different real values can never share a placeholder.  `auto` breaks
          that, because ONE string stands for N different real values.  On
          `akarneliuk_evpn_vxlan_mcast_leaf_c1l1_nxos939.txt` two tenants whose
          RDs genuinely differ on the device both became `64496:1`, and so did
          their export RTs — while the two *explicit* leak RTs in the same
          file correctly mapped to distinct placeholders.  A reviewer reading
          that submission saw a merged-VPN topology that does not exist.

        It also silently defeated the #482 derivation-keyword gate: on a
        sanitised tree the value is no longer `auto`, so the renderers' check
        passes and a fabricated RD ships cross-vendor with no review comment.
        Since `BUG_REPORTING.md` tells operators to sanitise before
        submitting, this hid the whole class from every future contributor.

        The keyword check lives at this choke point rather than at the five
        call sites so no caller can miss it.
        """
        if is_derivation_keyword(value):
            return value
        if value not in self._route_targets:
            self._route_targets[value] = f"64496:{len(self._route_targets) + 1}"
        return self._route_targets[value]

    def redact_mcast_group(self, addr: str) -> str:
        """Redact a VXLAN underlay multicast (BUM) group address.

        :meth:`redact_ipv4` deliberately *preserves* multicast (well-known
        groups are non-identifying), but an administratively-scoped VXLAN
        BUM group (``239.0.0.0/8``) is an operator-chosen fabric value
        that correlates configs, so it must be redacted here.  Map each
        distinct group to a stable address in the RFC 5771 MCAST-TEST-NET
        documentation range (``233.252.0.0/24``).  Non-multicast / non-IP
        values fall through to the normal IP redaction.
        """
        try:
            a = ipaddress.IPv4Address(addr)
        except ValueError:
            return self.redact_ip_string(addr)
        if not a.is_multicast:
            return self.redact_ip_string(addr)
        if addr not in self._mcast_groups:
            host = (len(self._mcast_groups) % 254) + 1
            self._mcast_groups[addr] = f"233.252.0.{host}"
        return self._mcast_groups[addr]

    def redact_mac(self, value: str) -> str:
        """Redact a burned-in / operator-assigned MAC address.

        The anycast virtual-gateway MAC (NX-OS DAG / IOS-XE SD-Access /
        Arista VARP) and a VRRP/CARP virtual MAC are rendered verbatim by
        the codecs, yet a burned-in or operator-chosen MAC leaks the
        hardware vendor (via the OUI) and a device-unique value into a
        shared bug report.  Map each distinct MAC to a stable address in
        the RFC 7042 documentation range (``00:00:5e:00:53:XX``),
        preserving the input's separator style (Cisco dotted / colon /
        hyphen / bare) so the renderer still emits valid syntax.

        PRESERVED (derived from a group ID or a standard — leak nothing
        about the operator, the audit's "well-known VRRP/HSRP MACs"):
        VRRP IPv4/IPv6 (``00:00:5e:00:01|02:XX``), HSRP v1/v2, GLBP, CARP
        (shares the VRRP range), every multicast / group address, and the
        all-zero / broadcast addresses.  Non-MAC-shaped values pass
        through verbatim.

        Cross-reference stable: same input MAC -> same documentation MAC
        across the whole config.
        """
        digits = _mac_digits(value)
        if digits is None or _mac_is_well_known(digits):
            return value
        if value not in self._macs:
            n = len(self._macs) % 256
            self._macs[value] = _format_mac_like(value, f"00005e0053{n:02x}")
        return self._macs[value]

    def redact_community(self, community: str) -> str:
        if community not in self._communities:
            self._communities[community] = f"public_redacted_{len(self._communities) + 1}"
        return self._communities[community]

    def redact_secret(self, category: str) -> str:
        """Generate a category-tagged fake secret (counter-per-category)."""
        n = self._secret_counters.get(category, 0) + 1
        self._secret_counters[category] = n
        return f"REDACTED-{category}-{n}"

    def redact_vrrp_authentication(self, value: str) -> str:
        """Redact a VRRP / CARP / HSRP authentication token.

        Canonical form is ``<scheme>:<value>`` (e.g. ``plain:secret``,
        ``carp-key:bytes``, ``md5:keystring``).  The value after the
        scheme is the secret — cleartext for ``plain:`` / ``carp-key:``
        and a key-string for ``md5:`` — and is always replaced.  The
        ``<scheme>:`` prefix is metadata, NOT a secret, and is preserved
        verbatim: every renderer slices a scheme-width prefix
        (``plain:`` → ``[6:]``, ``md5:`` → ``[4:]``, ``carp-key:`` →
        ``[9:]``) and branches on ``startswith``, so the prefix MUST
        survive intact or the rendered output becomes malformed.  A key
        in the form Junos stores one (``junos:md5:$9$...``) keeps the
        type beside it and the ``$9$`` too, which say what form it is in.

        Per-occurrence counter (like :meth:`redact_secret`) — VRRP auth
        is not cross-referenced, so the value need not be stable across
        groups.
        """
        placeholder = self.redact_secret("VRRP-AUTH")
        stored = stored_by_junos(value)
        if stored:
            return key_of_junos(stored[0], f"$9${placeholder}")
        scheme, sep, _secret = value.partition(":")
        return f"{scheme}{sep}{placeholder}" if sep else placeholder

    def redact_vlan_name(self, name: str) -> str:
        """Cross-reference-stable VLAN-name redaction.

        VLAN membership is modelled by numeric ID (``access_vlan`` /
        ``trunk_allowed_vlans`` are ints), so the human VLAN *name* is a
        display label the renderer resolves from this VLAN object —
        redacting it here flows consistently to every ``set vlans
        <name> ...`` / ``vlan members <name>`` reference.  A VLAN name
        like ``CEO-OFFICE`` or ``Jane-Desk`` is operator PII.
        """
        if name not in self._vlan_names:
            self._vlan_names[name] = f"vlan-{len(self._vlan_names) + 1}"
        return self._vlan_names[name]

    def redact_vrf_name(self, name: str) -> str:
        """Cross-reference-stable VRF / routing-instance name redaction.

        A VRF name is an operator-chosen label that can encode customer /
        tenant identity (``Tenant_A``, ``ACME-MGMT``) — the same risk class
        as a VLAN name (which is redacted).  VRF membership is keyed by the
        name string across the routing-instance definition AND every
        interface / static-route / EVPN-Type5 record that references it, so
        the rename MUST be cross-reference-stable: same input -> same
        ``vrf-N`` placeholder everywhere, or the round-trip breaks (a renamed
        ``ip route vrf <name>`` would dangle off its definition).

        A name the platform gives is not the operator's, and stays
        (:data:`_VRFS_OF_THE_PLATFORM`): under another, the management
        port of an AOS-CX, NX-OS, OS10 or Junos device would be in a VRF
        it is not in, and an OS10 ``management route`` would be a route of
        a VRF an operator made.
        """
        if name in self._vrfs_kept:
            return name
        if name not in self._vrf_names:
            self._vrf_names[name] = f"vrf-{len(self._vrf_names) + 1}"
        return self._vrf_names[name]

    def redact_local_user_name(self, name: str) -> str:
        """Cross-reference-stable local-user-name redaction.

        Same input → same output across the whole config so any
        reference to the user from another stanza (AAA, sudo, role
        assignments, ACL "permit user X" idioms) resolves to the
        same placeholder.

        Returns ``localuser1`` for the first distinct name seen,
        ``localuser2`` for the second, etc.  Numbering is per-session
        — restart of the sanitizer produces the same numbering for
        the same input (assuming deterministic iteration order of
        the canonical model's ``local_users`` list, which Pydantic
        guarantees).
        """
        if name not in self._local_user_names:
            n = len(self._local_user_names) + 1
            self._local_user_names[name] = f"localuser{n}"
        return self._local_user_names[name]

    def redact_user_group_name(self, name: str) -> str:
        """The placeholder of the user group *name*: ``usergroup1`` for
        the first distinct name seen, the same name the same placeholder.
        Numbered apart from the user names."""
        if name not in self._user_group_names:
            n = len(self._user_group_names) + 1
            self._user_group_names[name] = f"usergroup{n}"
        return self._user_group_names[name]

    def redact_snmpv3_user_name(self, name: str) -> str:
        """Cross-reference-stable SNMPv3 user-name redaction.

        Same input → same output across the whole config so any
        SNMPv3 trap-target reference or group-membership stanza
        resolves to the same placeholder.

        Returns ``snmpv3user1`` / ``snmpv3user2`` / etc.  Numbered
        independently from :meth:`redact_local_user_name` — a config
        with one local user + one SNMPv3 user produces ``localuser1``
        and ``snmpv3user1``, NOT ``localuser1`` and ``snmpv3user2``
        (per-class counter, not session-wide).
        """
        if name not in self._snmpv3_user_names:
            n = len(self._snmpv3_user_names) + 1
            self._snmpv3_user_names[name] = f"snmpv3user{n}"
        return self._snmpv3_user_names[name]

    def redact_hash(self, original: str) -> str:
        """Format-preserving fake hash so the codec's render produces valid syntax.

        The fake is the same KIND of secret as the original: the shared
        policy (``classify_hash`` in ``netcanon/migration/_user_secrets.py``)
        reads the two alike, so a stored hash stays a hash of its algorithm,
        a ciphertext a ciphertext, a digest nobody models stays refused, and
        only a password as typed becomes a typed placeholder.  A parser's
        tag in front of the payload is kept (:func:`_secret_envelope`) and
        the payload alone is faked.  Faked whole, every tagged secret --
        EOS ``arista:sha512:``, NX-OS and IOS-XE ``5 `` / ``9 ``, AOS-S
        ``sha1:``, Junos ``junos:``, AOS-CX ``AQB`` -- came out as a
        password as typed, written behind the device's cleartext marker
        (``secret 0 fake-hash-0001``), and was left out where the device
        takes no typed password: a sanitised config that was not the
        config, and a translation of it that was not the translation.

        Recognises the major prefix-keyed payloads — Junos ``$9$``, every
        crypt(3) ``$id$``, FortiGate ``ENC``, AOS-CX ``AQB`` ciphertext,
        Cisco type-7 (hex) — and falls back to opaque-hex / generic for
        unrecognised formats.
        """
        self._hash_counter += 1
        envelope, payload = _secret_envelope(original)
        return envelope + _fake_secret_payload(payload, self._hash_counter)


#: The tags a parser writes in front of a stored secret: ``<vendor>:``
#: ahead of ``<algorithm>:<payload>``, or ``<tag>:<payload>`` alone.  A
#: redacted secret keeps such a tag.  Any other text before a colon may be
#: part of a password, and is redacted with the rest.
_SECRET_VENDOR_TAGS = frozenset({"arista", "aoscx"})
_SECRET_TAGS = frozenset({
    "plaintext", "sha1", "sha256", "junos", "fortios", "bcrypt", "aoss_encrypted",
})

#: The Cisco type numbers written ahead of a secret (``5 $1$...``).
_SECRET_TYPE_DIGITS = frozenset({"5", "7", "8", "9", "10"})

#: A crypt(3) id at the start of a payload: kept, so that the fake is of
#: the same algorithm, or as unmodelled as the original.
_CRYPT_ID_RE = re.compile(r"\$[A-Za-z0-9]{1,8}\$")


def _secret_envelope(value: str) -> tuple[str, str]:
    """Split a stored secret into the tag a parser wrote and its payload.

    Read where ``classify_hash`` reads it, but only for the tags a parser
    writes: the tag is kept, the payload is faked.
    """
    first, colon, rest = value.partition(":")
    if colon:
        if first.lower() in _SECRET_VENDOR_TAGS and ":" in rest:
            algorithm, _, payload = rest.partition(":")
            return f"{first}:{algorithm}:", payload
        if first.lower() in _SECRET_TAGS:
            return f"{first}:", rest
        return "", value
    head, space, tail = value.partition(" ")
    if space and head in _SECRET_TYPE_DIGITS:
        return f"{head} ", tail
    return "", value


def _fake_secret_payload(original: str, n: int) -> str:
    """A fake of the same shape as *original*, numbered *n*."""
    # Junos $9$
    if original.startswith("$9$"):
        return f"$9$fakeSalt$fakeHash{n:04d}ExampleValue"

    # bcrypt (OPNsense, FreeBSD)
    if original.startswith(("$2y$", "$2a$", "$2b$", "$2x$")):
        keep = original[:7] if len(original) >= 7 else "$2y$11$"
        return f"{keep}fakeBcryptHashValue{n:04d}AAAAAAAAAAAAAAAA"

    # Every other crypt(3) id, modelled or not: the id is kept, so a
    # digest nobody models stays one, and stays refused.
    crypt_id = _CRYPT_ID_RE.match(original)
    if crypt_id:
        return f"{crypt_id.group(0)}fakeSalt$fakeHash{n:04d}ExampleHashValue"
    if original.startswith("$"):
        return f"$x$fakeHash{n:04d}ExampleHashValue"

    # FortiGate ENC <base64>
    if original.startswith("ENC "):
        return f"ENC fakeEncodedSecret{n:04d}"

    # AOS-CX device-keyed ciphertext
    if original.startswith("AQB"):
        return f"AQBfakeCiphertext{n:04d}ExampleValue"

    # Cisco type-7 (uppercase hex)
    if re.match(r"^[0-9A-F]{4,}$", original) and len(original) <= 64:
        return f"070C285F4D{n:04X}"

    # Aruba SHA-1 / generic-hex (lowercase or mixed-case hex blob)
    if re.match(r"^[0-9a-fA-F]+$", original):
        length = len(original)
        return ("deadbeef" * (length // 8 + 1))[:length]

    # Unknown format — generic placeholder
    return f"fake-hash-{n:04d}"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

#: 12 hex digits = a MAC with the separators (``.:-``) stripped.
_MAC_RE = re.compile(r"^[0-9A-Fa-f]{12}$")


def _mac_digits(value: str) -> str | None:
    """Return the 12 lowercase hex digits of a MAC string (Cisco-dotted,
    colon, hyphen, or bare), or ``None`` if *value* is not MAC-shaped."""
    digits = re.sub(r"[.:-]", "", value.strip())
    return digits.lower() if _MAC_RE.match(digits) else None


def _mac_is_well_known(digits: str) -> bool:
    """True for protocol-standard / group MACs (12 lowercase hex digits in)
    that are derived from a group ID or a standard and leak nothing about
    the operator: VRRP v4/v6 (RFC 5798) + CARP, HSRP v1/v2, GLBP, every
    multicast / group address (I/G bit set), and the all-zero / broadcast
    addresses.  The RFC 7042 documentation range is also treated as
    well-known so an already-redacted value is idempotent."""
    if digits in ("000000000000", "ffffffffffff"):
        return True
    if int(digits[:2], 16) & 0x01:  # I/G (multicast / group) bit set
        return True
    return digits.startswith((
        "00005e0001",   # VRRP IPv4 virtual MAC (RFC 5798) / CARP
        "00005e0002",   # VRRP IPv6 virtual MAC
        "00000c07ac",   # HSRP v1 virtual MAC
        "00000c9f",     # HSRP v2 virtual MAC
        "0007b4",       # GLBP virtual MAC
        "00005e0053",   # RFC 7042 documentation MAC range (already redacted)
    ))


def _format_mac_like(template: str, digits: str) -> str:
    """Format 12 hex *digits* with the same separator style as *template*
    (Cisco dotted ``aaaa.bbbb.cccc`` / colon / hyphen / bare)."""
    if "." in template:
        return f"{digits[0:4]}.{digits[4:8]}.{digits[8:12]}"
    sep = "-" if "-" in template else ":" if ":" in template else ""
    if not sep:
        return digits
    return sep.join(digits[i:i + 2] for i in range(0, 12, 2))


def _redact_ip_list(
    values: list[str],
    field_name: str,
    category: str,
    table: _SubstitutionTable,
    subs: list[Substitution],
    *,
    redactor: Callable[[str], str] | None = None,
) -> list[str]:
    """Redact a list of host-string entries; record substitutions inline.

    *redactor* defaults to :meth:`_SubstitutionTable.redact_ip_string`
    (IP-only — VTEP flood-list, DNS resolvers).  Pass
    :meth:`_SubstitutionTable.redact_host` for fields that legitimately
    hold FQDNs (NTP / syslog targets) so a DNS-name entry is redacted too.
    """
    fn = redactor or table.redact_ip_string
    out: list[str] = []
    for j, ip in enumerate(values):
        new_ip = fn(ip)
        if new_ip != ip:
            subs.append(Substitution(
                category=category,
                field=f"{field_name}[{j}]",
                original=ip,
                redacted=new_ip,
            ))
        out.append(new_ip)
    return out


def _redact_route_target_list(
    values: list[str],
    field_name: str,
    table: _SubstitutionTable,
    subs: list[Substitution],
) -> list[str]:
    """Redact a list of RD / route-target entries cross-reference-stable."""
    out: list[str] = []
    for j, rt in enumerate(values):
        new_rt = table.redact_route_target(rt)
        if new_rt != rt:
            subs.append(Substitution(
                category="route-target",
                field=f"{field_name}[{j}]",
                original=rt,
                redacted=new_rt,
            ))
        out.append(new_rt)
    return out
