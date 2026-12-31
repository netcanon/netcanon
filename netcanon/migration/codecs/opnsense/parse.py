"""
OPNsense ``config.xml`` parser — XML-to-CanonicalIntent.

Extracted from ``codec.py`` during the parse/render split.  Everything
that consumes OPNsense XML and produces a :class:`CanonicalIntent`
lives here; ``render.py`` holds the reverse path.  ``codec.py`` is
now a thin class that delegates ``parse()`` and ``render()`` to
module-level functions here and in the sibling render module.

Public surface (consumed by codec.py's ``parse()`` method):

* :func:`parse_intent` — one-shot parse entry: raw XML in, fully-
  populated :class:`CanonicalIntent` out.  Performs the bounded
  envelope-trim before delegating to ``xml.etree.ElementTree``.

The virtual IP reader takes each ``<virtualip><vip>`` by its
``<mode>`` (docs.opnsense.org, Firewall -> Virtual IPs):

* ``carp`` -- and ``vrrp``, which no OPNsense page describes but this
  reader has always taken -- is a :class:`CanonicalVRRPGroup` (its
  ``mode`` the same word) on the interface of its ``<interface>`` zone:
  ``<vhid>`` 1-255 its ``group_id``; ``<subnet>`` an address of
  ``virtual_ips`` (``virtual_ipv6s`` for a ``:``); ``<advskew>`` its
  ``priority`` as ``254 - advskew`` (CARP elects the LOWER skew);
  ``<advbase>`` its ``advertisement_interval``; ``<password>`` its
  ``authentication`` as ``carp-key:`` (``plain:`` for ``vrrp``), and
  ``<descr>`` its description.  ``<subnet_bits>`` and ``<type>`` are
  read as of no effect: a target writes a virtual address with no
  prefix of its own, and ``<type>`` only tells a NAT rule a host from
  a network.
* ``ipalias`` -- "a standard extra address" of its interface -- is an
  address of that interface, ``is_secondary`` and of the
  ``<subnet_bits>`` prefix, on an interface that has a static address
  of its family; with a ``<vhid>`` it is an address of that interface's
  CARP or VRRP group of that VHID instead (``_carry_alias``).
* ``proxyarp`` and ``other`` -- an address the firewall answers ARP
  for, or one it only routes, neither on any interface -- are a row of
  ``dropped_tier3_sections``, as is a ``<vip>`` of no mode this reader
  knows, one on a zone ``<interfaces>`` does not have, and a CARP or
  VRRP address with no VHID from 1 to 255.  A row says what was not
  read and shows no address.

Each element a reader takes is held to a table of the children that
reader takes (``_ZONE_TAKES`` and the tables beside it), and every
other child is a row by its path (:func:`_what_readers_skip`), as is
an ``<authserver>`` of a type the parser does not read (it names the
type, never the server or its secret).

What OPNsense holds and does not run is left out, and said in a row
of :func:`.._tier3_detection.left_out_row` that names a path and
nothing of the element (OPNsense core, tag 25.1):

* a ``<system><user>`` whose ``<disabled>`` is set -- ``auth.inc``
  locks an account where ``!empty($user['disabled'])``, so ``0`` and
  an empty element are not set and any other text is (:func:`_set`);
* a ``<dhcpd>`` zone with no ``<enable>`` -- ``dhcpd.inc`` serves no
  zone where ``!isset($dhcpifconf['enable'])``: presence, so
  ``<enable>0</enable>`` is enabled;
* a ``<staticroutes><route>`` whose ``<disabled>`` is set, by the same
  ``!empty`` rule (``system.inc`` deletes such a route and installs
  nothing);
* a ``<gateway_item>`` whose ``<disabled>`` is ``1`` (a boolean field
  of the gateways model, whose default is ``0``);
* the settings of an SNMP service that is not enabled, and those of
  ``<snmpd>`` beside an enabled one of the plugin
  (:func:`_parse_snmp`).

An account whose ``<expires>`` is set is carried, and a row says that
it is carried with no expiry: OPNsense locks it a day after that date,
which may already be past, and no target is told the date.

Envelope-trim helpers (still importable from
``netcanon.migration.codecs.opnsense.codec`` for tests that pin
the parser's structural contract):

* :func:`_trim_xml_envelope` — bounded head + tail trim that rescues
  legacy paramiko-shell backups whose PTY echo wrapped the XML in
  shell-prompt noise.  See the function docstring for the head-window
  / tail-scan bounds.
* ``_trim_xml_prologue`` — backwards-compat alias for the original
  prologue-only name; kept so external test code referencing the old
  identifier still resolves.

Internal element-level helpers:

* :func:`_parse_interface_zone_canonical` — one
  ``<wan>``/``<lan>``/``<optN>`` element to :class:`CanonicalInterface`.
* :func:`_parse_interface_zone` — legacy dict-shape variant retained
  for the dict-tree round-trip path used by older tests.
* :func:`_parse_opnsense_dhcp_zone` — one ``<dhcpd>/<zone>`` element
  to :class:`CanonicalDHCPPool`, on the device the zone is assigned
  to, serving the subnet of the zone's own address
  (:func:`_zone_network`).
* :func:`_parse_snmp` — the settings of the SNMP service the firewall
  runs to :class:`CanonicalSNMP`.
* :func:`_what_no_reader_takes` — the elements at the top of the
  document, under ``<system>`` and under ``<OPNsense>`` that no reader
  takes, each a row of ``dropped_tier3_sections`` that shows its path
  and never a value; the Tier-3 detector's row stands only for a tag
  the walk did not meet.
* :func:`_what_readers_skip` -- the children of each element a reader
  takes that the reader does not take, each a row by its path.
* :func:`_carry_alias` -- an IP alias onto its interface, or its CARP
  group, or the row that says why not.

The constant ``_OPNSENSE_PROTO_TO_CANONICAL`` (LAG proto strings to
canonical mode) lives here; the inverse ``_CANONICAL_MODE_TO_OPNSENSE_PROTO``
lives in :mod:`.render`.  Each module owns the direction it consumes,
mirroring the fortigate_cli convention.

Truly malformed input still raises :class:`ParseError` — the trim is
defensive against KNOWN preamble/postamble noise, not a license to
swallow XML errors silently.
"""

from __future__ import annotations

import ipaddress
import logging
import re
from collections.abc import Iterator
from typing import Any
from xml.etree import ElementTree as ET

from defusedxml.common import DefusedXmlException

from ..._filters_in_use import rules_in_force
from ..._tier3_detection import (
    detect_tier3_sections_opnsense,
    filter_rows,
    left_out_rows,
    opnsense_detector_tag,
    opnsense_element_row,
    row_that_holds_the_job,
    unread_element_rows,
)
from ..._time_zones import unread_zone_row, zone_name
from ...canonical.intent import (
    DISCARD_HOP,
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from ...limits import ticked
from .._bridges import Bridges
from .._helpers import Uniques
from .._lost_addresses import LostAddresses
from .._made_addresses import stay_routed
from .._xml_read import read_xml
from ..base import ParseError
from .default_gateways import (
    IS_LEARNED,
    IS_THE_DEFAULT,
    NOT_CERTAIN,
    default_gateways,
)
from .dhcp_pools import OPNSENSE_DEFAULT_LEASE, OPNSENSE_LONGEST_LEASE
from .port_names import classify_port_name
from .time_servers import read_time_servers

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Envelope-trim — bounded preamble/postamble scrub for legacy backups
# ---------------------------------------------------------------------------


def _trim_xml_envelope(raw: str) -> str:
    """Strip leading + trailing non-XML noise from *raw*.

    Legacy backups captured via the paramiko-shell collector (before
    its echo-strip fix) landed on disk with BOTH:

    * A leading ``cat /conf/config.xml\\r\\r\\n`` preamble before
      the ``<?xml`` prolog (command echo from the PTY).
    * A trailing shell prompt (e.g. ``root@supergate:~ # ``) AFTER
      the ``</opnsense>`` closing tag.

    ``ET.fromstring`` refuses both shapes with cryptic line/column
    errors.  Rather than making operators re-back-up every device,
    the codec tolerates a bounded amount of noise on either end by
    locating the XML prolog/root at the head and the closing tag
    at the tail, slicing between.

    The strip is BOUNDED (head window = 2 KiB, tail scan = last
    ``</opnsense>`` occurrence) so truly malformed input still
    falls through to the parse error — operator visibility for
    genuine failures is preserved.
    """
    if not raw:
        return raw
    # --- Head trim: find first <?xml or <opnsense marker ---
    head_limit = min(len(raw), 2048)
    head = raw[:head_limit]
    prolog_idx = head.find("<?xml")
    root_idx = head.find("<opnsense")
    head_candidates = [idx for idx in (prolog_idx, root_idx) if idx >= 0]
    if head_candidates:
        start = min(head_candidates)
        if start > 0:
            raw = raw[start:]
    # --- Tail trim: find last </opnsense> and slice after it.
    # rfind lets us skip straight to the last occurrence; finding
    # the closing tag alone handles both well-formed close + any
    # trailing whitespace/prompt noise the collector left behind. ---
    close_tag = "</opnsense>"
    close_idx = raw.rfind(close_tag)
    if close_idx >= 0:
        end = close_idx + len(close_tag)
        if end < len(raw):
            raw = raw[:end]
    return raw


# Backwards-compat alias — the tighter prologue-only name was the
# original shape; the envelope rename reflects the extended scope.
_trim_xml_prologue = _trim_xml_envelope


# ---------------------------------------------------------------------------
# Top-level parse entry — codec.parse() is a one-line delegator to this.
# ---------------------------------------------------------------------------


def parse_intent(raw: str) -> CanonicalIntent:  # noqa: C901
    """Parse an OPNsense ``config.xml`` document into a
    :class:`CanonicalIntent`.

    Defensive envelope-trim: if the input has noise before the
    XML prolog (shell command echo, banner MOTD) or after the
    closing tag (shell prompt residue), locate the XML markers
    and slice.  This rescues legacy backups written by a
    pre-fix ParamikoShellCollector that stripped neither end
    of the PTY buffer.  The strip is bounded — a marker MUST
    be present or the input passes through unchanged so truly
    malformed XML still raises the intended ParseError.

    Raises:
        ParseError: On malformed XML or missing ``<opnsense>`` root.
    """
    raw = _trim_xml_envelope(raw)
    try:
        root = read_xml(raw)
    except DefusedXmlException as exc:
        raise ParseError(
            f"opnsense: refusing potentially-malicious XML "
            f"(entity-bomb / XXE attempt): {exc}",
            snippet=raw[:120],
        ) from exc
    except ET.ParseError as exc:
        raise ParseError(
            f"opnsense: malformed XML: {exc}",
            snippet=raw[:120],
        ) from exc

    if root.tag != "opnsense":
        raise ParseError(
            "opnsense: expected <opnsense> root element, "
            f"got <{root.tag}>",
            snippet=raw[:120],
        )

    intent = CanonicalIntent(
        source_vendor="opnsense",
        source_format="xml-opnsense",
    )
    # NOTE: source_version is intentionally left empty for OPNsense.
    # The only version-like element in config.xml is the top-level
    # ``<version>`` (e.g. ``11.2``), which is the config-SCHEMA revision
    # (bumped by config migrations), NOT the OPNsense OS/firmware release
    # (25.x / 24.x — never written to config.xml).  Capturing the schema
    # rev into source_version would conflate two different axes and poison
    # any downstream "version as a translation vector" analysis, so we
    # honestly record nothing rather than a misleading value.

    # Each element a reader takes: the path of tags it is at, the
    # element, and the children that reader takes.  Every other child
    # is a row by its path (_what_readers_skip).
    read: list[tuple[tuple[str, ...], ET.Element, frozenset[str]]] = []
    # What OPNsense holds and does not run, as (kind, path) for
    # left_out_rows: each is left out, and counted in one list.
    left_out: list[tuple[str, tuple[str, ...]]] = []
    # And the parts of a locked account that are not carried with it.
    parts: list[tuple[str, tuple[str, ...]]] = []

    # ----- <system> block -----
    sys_el = root.find("system")
    if sys_el is not None:
        hn = sys_el.find("hostname")
        if hn is not None and hn.text:
            intent.hostname = hn.text.strip()
        dm = sys_el.find("domain")
        if dm is not None and dm.text:
            intent.domain = dm.text.strip()
        # ``<timezone>``: a name of the tz database, ``Etc/UTC`` by
        # default (:mod:`netcanon.migration._time_zones`).
        tz = sys_el.find("timezone")
        if tz is not None and tz.text and tz.text.strip():
            zone = zone_name(tz.text.strip())
            if zone is not None:
                intent.timezone = zone
            else:
                intent.dropped_tier3_sections.append(unread_zone_row(
                    "system timezone", "not a name of the tz database",
                ))
        # System DNS servers — real OPNsense stores top-level
        # resolver targets as repeated ``<system>/<dnsserver>`` children
        # (one IP per element), distinct from per-DHCP-pool DNS-server
        # lists which live under ``<dhcpd>/<zone>/<dnsserver>``.  See
        # tests/fixtures/real/opnsense/user_contrib_supergate_opn25.xml
        # (lines 221, 223) and the "DNS Servers" section of
        # https://docs.opnsense.org/manual/settings_general.html.
        for dns_el in ticked(sys_el.findall("dnsserver")):
            if dns_el.text and dns_el.text.strip():
                # Normally one IP per element, but real-world configs
                # occasionally cram several into a single element
                # (``<dnsserver>10.0.1.10, 10.0.1.11</dnsserver>``).  Split
                # on commas so each resolver becomes its own canonical entry —
                # otherwise the whole "10.0.1.10, 10.0.1.11" string renders as
                # a single bogus name-server downstream.  Mirrors the
                # per-DHCP-zone comma handling further below.
                intent.dns_servers.extend(
                    s.strip() for s in dns_el.text.split(",") if s.strip()
                )
        # Local users — <system>/<user> entries.  OPNsense stores
        # users at the same level as <hostname>, each with name,
        # descr, password (bcrypt $2y$), uid, and an optional
        # groupname.  Group "admins" (and descendants) = admin
        # privilege; anything else defaults to operator.
        # RADIUS servers live under <system>/<authserver> with
        # <type>radius</type>.  A server of another type (LDAP, TOTP,
        # a voucher server) is a row that names its type and nothing
        # of the server, and so is a RADIUS server with no host.
        for auth_el in ticked(sys_el.findall("authserver")):
            if not _holds_something(auth_el):
                continue  # an empty element (a template's) states nothing
            kind = (auth_el.findtext("type") or "").strip().lower()
            if kind != "radius":
                intent.dropped_tier3_sections.append(_authserver_row(kind))
                continue
            host_el = auth_el.find("host")
            if host_el is None or not (host_el.text or "").strip():
                intent.dropped_tier3_sections.append(
                    "<system><authserver>: a RADIUS server with no <host>, "
                    "not translated"
                )
                continue
            read.append((("system", "authserver"), auth_el, _RADIUS_TAKES))
            secret_el = auth_el.find("radius_secret")
            ap_el = auth_el.find("radius_auth_port")
            acctp_el = auth_el.find("radius_acct_port")
            auth_port = 1812
            acct_port = 1813
            if ap_el is not None and ap_el.text:
                try:
                    auth_port = int(ap_el.text.strip())
                except ValueError:
                    pass
            if acctp_el is not None and acctp_el.text:
                try:
                    acct_port = int(acctp_el.text.strip())
                except ValueError:
                    pass
            intent.radius_servers.append(CanonicalRADIUSServer(
                host=host_el.text.strip(),
                key=(secret_el.text or "").strip() if secret_el is not None else "",
                auth_port=auth_port,
                acct_port=acct_port,
            ))
        read_only = _users_of_read_only_groups(sys_el)
        for user_el in ticked(sys_el.findall("user")):
            if not _holds_something(user_el):
                continue  # an empty element (a template's) states nothing
            # Locked on the source: no one logs in with it.  It is in
            # the tree as such, and no target but OPNsense is handed it
            # (``netcanon.migration._disabled_accounts``).
            disabled = _set(user_el.find("disabled"))
            name_el = user_el.find("name")
            if name_el is None or not (name_el.text or "").strip():
                if disabled:
                    left_out.append(("disabled-user", ("system", "user")))
                    continue
                intent.dropped_tier3_sections.append(
                    "<system><user>: an account with no <name>, not translated"
                )
                continue
            if disabled:
                # Its expiry, and what of it no reader takes, are said
                # in rows a target that leaves the account out does not
                # have: the account's own row stands for them there.
                parts.extend(
                    ("disabled-user-part", ("system", "user", _shown_tag(child)))
                    for child in ticked(user_el)
                    if (
                        _set(child) if child.tag == "expires"
                        else child.tag not in _USER_TAKES and _holds_something(child)
                    )
                )
            else:
                read.append((("system", "user"), user_el, _USER_TAKES))
            if not disabled and _set(user_el.find("expires")):
                # The tree has no expiry: on the target the account
                # does not expire.  Neither the account nor the date is
                # shown.
                intent.dropped_tier3_sections.append(
                    "<system><user>: an account with a date in <expires>, "
                    "carried with no expiry -- OPNsense locks it a day after "
                    "that date, which may already be past"
                )
            name = name_el.text.strip()
            password_el = user_el.find("password")
            password = (
                password_el.text.strip()
                if password_el is not None and password_el.text
                else ""
            )
            groupname_el = user_el.find("groupname")
            groupname = (
                groupname_el.text.strip().lower()
                if groupname_el is not None and groupname_el.text
                else ""
            )
            scope_el = user_el.find("scope")
            scope = (
                scope_el.text.strip().lower()
                if scope_el is not None and scope_el.text
                else ""
            )
            # Per-user <priv> elements grant WebGUI privileges directly.
            # OPNsense's "page-all" privilege is the "WebGUI - All pages"
            # token (operationally equivalent to admin) — when present
            # on a <user> element it elevates regardless of group
            # membership.  Real OPNsense exports may carry multiple
            # <priv> children (one per privilege token) so iterate
            # rather than just .find().  See:
            # https://docs.opnsense.org/manual/firewall_users.html
            # (User privileges section).
            user_privs = {
                (p.text or "").strip().lower()
                for p in user_el.findall("priv")
                if p.text and p.text.strip()
            }
            # Admin privilege detection (sub-finding 19).  Two
            # cooperating sources of truth, with explicit
            # ``<groupname>`` taking precedence so we don't regress
            # the synthetic / legacy shape that uses groupname as
            # the privilege carrier:
            #
            #   * If ``<groupname>`` is present, it is authoritative:
            #     ``admins`` → 15, anything else → 1.  This preserves
            #     ``test_scope_does_not_determine_privilege`` (a
            #     ``<scope>system</scope>`` + ``<groupname>users
            #     </groupname>`` user stays at priv 1) and the
            #     kitchen_sink fixture's per-user groupname semantics.
            #   * If ``<groupname>`` is ABSENT (the real-OPNsense
            #     shape — group membership lives under ``<system>/
            #     <group>/<member>UID,UID</member></group>``, not on
            #     the user), fall back to scope/priv heuristics:
            #         - ``<scope>system</scope>`` → 15.  Real OPNsense
            #           reserves system scope for built-in privileged
            #           accounts (root, operator); non-admin daemon
            #           users don't surface under ``<system>/<user>``.
            #         - ``page-all`` in any per-user ``<priv>`` element
            #           → 15.  Direct "WebGUI - All pages" grant.
            #
            # The supergate real fixture's root (scope=system, no
            # groupname) and api (scope=user, priv=page-all, no
            # groupname) both elevate correctly under this rule.
            # Refs: https://docs.opnsense.org/manual/firewall_users.html
            # (User privileges, Groups).
            if groupname:
                is_admin = groupname == "admins"
            else:
                is_admin = (
                    scope == "system"
                    or "page-all" in user_privs
                )
            # "Deny config write", on the account or on a group it is
            # in, takes the changes back whatever else is granted: the
            # way to a read-only administrator is "All pages" with it.
            if _DENY_CONFIG_WRITE in user_privs or (
                (user_el.findtext("uid") or "").strip() in read_only
            ):
                is_admin = False
            intent.local_users.append(CanonicalLocalUser(
                name=name,
                privilege_level=15 if is_admin else 1,
                # Tag as bcrypt so target renderers can route.
                hashed_password=(
                    f"bcrypt:{password}" if password else ""
                ),
                # No role: OPNsense puts a user in a group by the
                # <group> element that lists it as a <member>, which
                # is not read, and <groupname> is read above for the
                # privilege level only.  A role made up here was
                # written by other targets as a name of theirs
                # (netcanon/migration/_roles.py).
                disabled=disabled,
            ))

    # ----- <interfaces> block — flatten into list -----
    iface_parent = root.find("interfaces")
    # Build the OPNsense logical-name → canonical-iface-name alias map
    # while walking the zones.  OPNsense's <virtualip>/<vip>/<interface>
    # element names a LOGICAL zone (e.g. "lan", "opt1", "vlan10"), NOT
    # the underlying BSD device, and so does the tag of each child of
    # <dhcpd>.  The canonical interface name we hand
    # to <CanonicalInterface.name> is the <if> child's value (e.g.
    # "ixl0", "vlan0.10") so any VIP back-pointer must be translated
    # through this map.  See docs/v0.2.0-planning/01-vrrp-canonical/
    # 02-per-vendor-grammar.md § 8 "OPNsense" edge cases.
    iface_alias_to_canonical: dict[str, str] = {}
    # The zones the config holds disabled.
    zones_off: set[str] = set()
    # The subnet of each zone's own address (<ipaddr>/<subnet>), which
    # is the subnet the zone's DHCP server hands addresses out of.
    zone_networks: dict[str, str] = {}
    # The zones whose address the tree has no form for, and their devices.
    lost = LostAddresses()
    lose_theirs: set[str] = set()
    if iface_parent is not None:
        for zone_el in ticked(iface_parent):
            iface = _parse_interface_zone_canonical(zone_el)
            if iface is not None:
                read.append((("interfaces", _shown_tag(zone_el)), zone_el, _ZONE_TAKES))
                intent.interfaces.append(iface)
                # The zone tag is the logical alias ("lan", "opt1",
                # "wan", or operator-named zones like "vlan10").  Map
                # it to the canonical name we settled on (the <if>
                # text if present, else the zone tag — same rule as
                # _parse_interface_zone_canonical).
                iface_alias_to_canonical[zone_el.tag] = iface.name
                if not iface.enabled:
                    zones_off.add(zone_el.tag)
                for stated in _addresses_not_read(zone_el):
                    lost.add(f"<interfaces><{_shown_tag(zone_el)}>", stated, on=iface.enabled)
                    lose_theirs.add(iface.name)
                network = _zone_network(iface)
                if network:
                    zone_networks[zone_el.tag] = network

    intent.dropped_tier3_sections += lost.rows()
    stay_routed(intent.interfaces, lose_theirs)
    intent.dropped_tier3_sections += _bridge_rows(root, iface_alias_to_canonical, zones_off)

    # ----- <virtualip> block — CARP / VRRP groups and IP aliases -----
    # Each <vip> by its <mode> (see the module docstring): a CARP or
    # VRRP address is a CanonicalVRRPGroup on its interface, an IP
    # alias an extra address of the interface or of its CARP group,
    # and anything else a row.  See also
    # docs/v0.2.0-planning/01-vrrp-canonical/02-per-vendor-grammar.md
    # § 8 "OPNsense".
    vip_parent = root.find("virtualip")
    if vip_parent is not None:
        iface_by_name = {i.name: i for i in intent.interfaces}
        # Each group by its interface and VHID, for an alias to join.
        groups: dict[tuple[int, int], CanonicalVRRPGroup] = {}
        aliases: list[tuple[ET.Element, CanonicalInterface]] = []
        for vip_el in ticked(vip_parent.findall("vip")):
            if not _holds_something(vip_el):
                continue  # an empty element (a template's) states nothing
            mode = (vip_el.findtext("mode") or "").strip().lower()
            if mode not in ("carp", "vrrp", "ipalias"):
                intent.dropped_tier3_sections.append(_vip_mode_row(mode))
                continue
            iface_logical = (vip_el.findtext("interface") or "").strip()
            # Resolve the back-pointer through the alias map.  Missing
            # entries fall through to the literal name so foreign
            # canonical names (e.g. cross-vendor renders) still attach.
            canonical_iface_name = iface_alias_to_canonical.get(
                iface_logical, iface_logical,
            )
            target_iface = iface_by_name.get(canonical_iface_name)
            if target_iface is None:
                # The zone is not in <interfaces>: no interface is made
                # up for it, and the address is said.
                intent.dropped_tier3_sections.append(
                    "<virtualip><vip>: on a zone that <interfaces> does not "
                    "have, not translated"
                )
                continue
            if mode == "ipalias":
                # After every group is made: an alias may join one
                # that comes after it.
                aliases.append((vip_el, target_iface))
                continue
            group = _parse_opnsense_vip(vip_el, iface_alias_to_canonical)
            if group is None:
                intent.dropped_tier3_sections.append(
                    "<virtualip><vip>: a CARP or VRRP address with no VHID "
                    "from 1 to 255, not translated"
                )
                continue
            target_iface.vrrp_groups.append(group)
            groups.setdefault((id(target_iface), group.group_id), group)
            read.append((("virtualip", "vip"), vip_el, _VIP_TAKES))
        once = Uniques()
        own: dict[int, set[str]] = {}
        for vip_el, target_iface in ticked(aliases):
            carried, row = _carry_alias(vip_el, target_iface, groups, once, own)
            if row:
                intent.dropped_tier3_sections.append(row)
            if carried:
                read.append((("virtualip", "vip"), vip_el, _VIP_TAKES))

    # ----- the time servers: <system><timeservers> and <ntpd> -----
    # The servers ntpd polls and takes time from, in order; what the
    # tree has no form for is a row (time_servers.py).
    time_servers = read_time_servers(root)
    intent.ntp_servers = time_servers.servers
    intent.dropped_tier3_sections += time_servers.rows

    # ----- <vlans> block -----
    # Each <vlan> is a VLAN DEVICE: a kernel interface, named by its
    # <vlanif>, that sends frames out of its parent <if> with its <tag>.
    # A zone assigns it by that name.  See _parse_vlan_devices.
    left_out_devices: set[str] = set()
    vlans_el = root.find("vlans")
    if vlans_el is not None:
        left_out_devices = _parse_vlan_devices(
            vlans_el, intent,
            laggs=_names_of(root, "laggs/lagg/laggif"),
            bridges=_names_of(root, "bridges/bridged/bridgeif"),
            read=read,
        )

    # ----- <dhcpd> block (Tier 2 DHCP) -----
    dhcpd_el = root.find("dhcpd")
    if dhcpd_el is not None:
        for zone_el in ticked(dhcpd_el):
            if zone_el.find("enable") is None and _holds_something(zone_el):
                # OPNsense serves no zone that has no <enable>, whatever
                # else it holds: the pool is left out, and its zone is
                # said.
                left_out.append(("disabled", ("dhcpd", _shown_tag(zone_el))))
                continue
            pool = _parse_opnsense_dhcp_zone(
                zone_el, iface_alias_to_canonical, zone_networks,
            )
            if pool is None:
                # No range, gateway, server or domain: no pool is made,
                # and what else the zone holds (a static lease) is said
                # by its path.
                read.append((("dhcpd", _shown_tag(zone_el)), zone_el, _DHCP_ZONE_TAKES))
                continue
            if pool.interface in left_out_devices:
                # The zone is on a VLAN device that is not translated
                # (its row says why), and the pool goes with it.
                intent.dropped_tier3_sections.append(
                    f"<dhcpd><{zone_el.tag}>: on {pool.interface}, a VLAN "
                    f"device that is not translated, so its DHCP pool is "
                    f"not either"
                )
                continue
            if not pool.interface:
                # The zone is assigned to no device, so the pool has
                # no interface to be on.  It is left out, and this row
                # goes after the detector's (see the end of
                # parse_intent).  Kept with an empty interface it was a
                # pool bound to nothing on other platforms, and this
                # codec's own renderer writes such a pool under
                # ``<lan>``: a second ``<dhcpd><lan>`` where the
                # config has a zone of that name.
                intent.dropped_tier3_sections.append(
                    f"<dhcpd><{zone_el.tag}>: no <{zone_el.tag}> in "
                    f"<interfaces>, so its DHCP pool has no interface"
                )
                continue
            intent.dhcp_servers.append(pool)
            read.append((
                ("dhcpd", _shown_tag(zone_el)), zone_el,
                _zone_takes(zone_el, pool.lease_time),
            ))

    # ----- <laggs> block (Tier 2 LAGs) -----
    laggs_el = root.find("laggs")
    if laggs_el is not None:
        # Every interface of a name, in order, so that a member is not
        # looked for among all of them for each lagg that names it.
        named: dict[str, list[CanonicalInterface]] = {}
        for iface in intent.interfaces:
            named.setdefault(iface.name, []).append(iface)
        for lagg_el in ticked(laggs_el.findall("lagg")):
            if not _holds_something(lagg_el):
                continue  # an empty element (a template's) states nothing
            laggif_el = lagg_el.find("laggif")
            if laggif_el is None or not (laggif_el.text or "").strip():
                # No device name: nothing can be made of it, and no
                # zone can assign it.
                intent.dropped_tier3_sections.append(
                    "<laggs><lagg>: a LAGG with no <laggif>, not translated"
                )
                continue
            read.append((("laggs", "lagg"), lagg_el, _LAGG_TAKES))
            name = laggif_el.text.strip()
            members_el = lagg_el.find("members")
            members: list[str] = []
            if members_el is not None and members_el.text:
                members = [
                    m.strip() for m in members_el.text.split(",") if m.strip()
                ]
            proto_el = lagg_el.find("proto")
            proto = (proto_el.text.strip().lower()
                     if proto_el is not None and proto_el.text else "lacp")
            mode, balancing = _OPNSENSE_PROTO_TO_CANONICAL.get(
                proto, ("active", "hash"),
            )
            intent.lags.append(CanonicalLAG(
                name=name, members=members, mode=mode, balancing=balancing,
            ))
            if proto == "none":
                # lagg(4): ``none`` "disables any traffic without
                # disabling the lagg interface itself".  The tree has
                # no LAG that carries nothing, and a static aggregate
                # carries everything: a LAG that is shut carries
                # nothing on every target, so that is what is read --
                # the LAG, and the zone that assigns it, down.  Read
                # as an aggregate that is up, it carried traffic on
                # every target, in a job that said ``completed``.
                if name not in named:
                    record = CanonicalInterface(name=name)
                    intent.interfaces.append(record)
                    named[name] = [record]
                for iface in named[name]:
                    iface.enabled = False
            # Reverse-link members to this LAG.  OPNsense adds only an
            # UNASSIGNED interface to a LAGG ("Only unassigned
            # interfaces can be added to LAGG", docs.opnsense.org,
            # Other Types), so a member has no ``<interfaces>`` zone and
            # is named here alone: it is given the record a zone with
            # nothing in it would make.  Without one, every target that
            # writes a member from its interface record wrote the LAG
            # with no member at all.
            for m in members:
                if m not in named:
                    record = CanonicalInterface(name=m, lag_member_of=name)
                    intent.interfaces.append(record)
                    named[m] = [record]
                for iface in named[m]:
                    if iface.lag_member_of is None:
                        iface.lag_member_of = name

    # ----- SNMP (Tier 2) -----
    intent.snmp = _parse_snmp(root, read, left_out)

    # ----- static routes (<gateways> default route + <staticroutes>) -----
    _parse_static_routes(root, intent, read, left_out)

    # ----- what no reader takes -----
    # The detector's rows first, as the codec put them, but for a tag
    # met where the walk looks, whose row the walk gives (or none, where
    # a reader takes it); then the rows of the readers; then what the
    # source holds and does not run, counted; then each element no
    # reader takes, and each child of an element a reader takes that
    # the reader does not.
    labels, met = _what_no_reader_takes(root)
    for path, container, takes in (
        (("virtualip",), vip_parent, _VIRTUALIP_TAKES),
        (("vlans",), vlans_el, _VLANS_TAKES),
        (("laggs",), laggs_el, _LAGGS_TAKES),
    ):
        if container is not None:
            read.append((path, container, takes))
    intent.dropped_tier3_sections = list(dict.fromkeys([
        *(
            row for row in detect_tier3_sections_opnsense(raw)
            if opnsense_detector_tag(row) not in met
        ),
        *intent.dropped_tier3_sections,
        *_rules_in_force_rows(root),
        *left_out_rows(left_out, rest="disabled"),
        *left_out_rows(parts, rest="disabled-user-part"),
        *unread_element_rows([*labels, *_what_readers_skip(read)]),
    ]))

    logger.debug(
        "opnsense parsed: hostname=%r ifaces=%d vlans=%d "
        "routes=%d lags=%d users=%d snmp=%s (input=%d chars)",
        intent.hostname,
        len(intent.interfaces),
        len(intent.vlans),
        len(intent.static_routes),
        len(intent.lags),
        len(intent.local_users),
        "yes" if intent.snmp else "no",
        len(raw),
    )
    return intent


# ---------------------------------------------------------------------------
# What no reader takes
# ---------------------------------------------------------------------------

#: The elements under the root that a reader of this parser takes, with
#: everything under them: :func:`parse_intent`, word for word
#: (``<ntpd>`` by :mod:`.time_servers`, which gives the service's own
#: settings a row of their own).  What such a reader then leaves out of
#: an element under it has no row of this kind.  ``<bridges>`` is not
#: among them: the VLAN reader asks it only for the names of the bridges,
#: to tell a VLAN on a bridge from one on a port, and no bridge is
#: translated: :func:`_bridge_rows` names each with its ports.
_READ: frozenset[str] = frozenset({
    "interfaces", "virtualip", "ntpd", "vlans", "dhcpd", "laggs", "snmpd",
})

#: The elements :func:`_parse_static_routes` takes wherever they are, in
#: any letter case (:func:`_iter_by_tag`): the gateways, which hold the
#: ``<gateway_item>`` elements it reads, and the static routes.  OPNsense
#: 25 and later keep the gateways as ``<OPNsense><Gateways>``.
_READ_ANYWHERE: frozenset[str] = frozenset({"gateways", "staticroutes"})

#: The elements under the root whose children are each looked at, and
#: of those the ones a reader takes: ``<system>``'s settings, and the
#: models of ``<OPNsense>``, of which the gateways
#: (:data:`_READ_ANYWHERE`) and the Net-SNMP plugin's are read.
_READ_UNDER: dict[str, frozenset[str]] = {
    "system": frozenset({
        "hostname", "domain", "timezone", "dnsserver", "authserver", "user", "timeservers",
    }),
    "OPNsense": frozenset({"netsnmp"}),
}

#: What the document says of itself and not of the device: the
#: ``<version>`` of its schema (see the note in :func:`parse_intent`)
#: and the ``<revision>`` that records the last change made to it.
_THE_DOCUMENTS_OWN: frozenset[str] = frozenset({"version", "revision"})

#: A tag a row may show.  Another tag -- a namespace, a letter outside
#: ASCII, a name past 64 characters -- is shown as ``?``.
_A_TAG_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}")


def _shown_tag(element: ET.Element) -> str:
    """The tag of *element* as a row shows it (:data:`_A_TAG_RE`)."""
    tag = element.tag
    return tag if isinstance(tag, str) and _A_TAG_RE.fullmatch(tag) else "?"


def _holds_something(element: ET.Element) -> bool:
    """Whether *element* holds text that is not white space, or an
    element.  An attribute alone is not counted: what an OPNsense model
    with no settings holds is the ``version`` of its schema."""
    return len(element) > 0 or bool((element.text or "").strip())


#: The privilege that takes every change of the configuration back
#: ("System: Deny config write"), whatever other privileges the account
#: or its groups have -- root's too, users of OPNsense found
#: (https://forum.opnsense.org/index.php?topic=22037.0,
#: https://forum.opnsense.org/index.php?topic=10516.0).
_DENY_CONFIG_WRITE = "user-config-readonly"


def _users_of_read_only_groups(sys_el: ET.Element) -> frozenset[str]:
    """The ``<uid>`` of each user a ``<group>`` with
    :data:`_DENY_CONFIG_WRITE` lists as a ``<member>``: one element a
    user, or one with the ids between commas."""
    uids: set[str] = set()
    for group_el in ticked(sys_el.findall("group")):
        if any(
            (priv.text or "").strip().lower() == _DENY_CONFIG_WRITE
            for priv in ticked(group_el.findall("priv"))
        ):
            for member in ticked(group_el.findall("member")):
                uids.update(uid.strip() for uid in (member.text or "").split(","))
    return frozenset(uids - {""})


def _set(element: ET.Element | None) -> bool:
    """Whether OPNsense's ``!empty(...)`` holds for *element*: it is
    there, and it holds an element or text other than ``""`` and
    ``"0"``.  White space is text, as PHP counts it: where a reading is
    in doubt, an account or a route is left out rather than carried."""
    if element is None:
        return False
    return len(element) > 0 or (element.text or "") not in ("", "0")


def _what_no_reader_takes(root: ET.Element) -> tuple[list[str], set[str]]:
    """The rows for the elements of the document *root* that no reader
    of this parser takes -- at the top, under ``<system>`` and under
    ``<OPNsense>`` -- in the order of the first of each
    (:func:`.._tier3_detection.opnsense_element_row`), and the tags of
    every element met at those places.

    An element of a path is ``<tag/>`` where none of the elements of that
    path holds anything (:func:`_holds_something`).  A detector's row for
    a tag met is not kept: the walk has said what such an element is.

    What a reader leaves out of an element it takes is not this walk's:
    :func:`_what_readers_skip` gives it a row.  Not reached, and so
    given no row: an element deeper than these places, but for the
    detector's tags, under none a reader takes; text directly under the
    root.  An element of these places that holds ``<gateway_item>`` or
    ``<staticroutes>`` deeper down, which :func:`_parse_static_routes`
    reads wherever it is, is given a row all the same.
    """
    holds: dict[tuple[str, ...], bool] = {}
    met: set[str] = set()

    def note(path: tuple[str, ...], element: ET.Element) -> None:
        holds[path] = holds.get(path, False) or _holds_something(element)

    for child in ticked(root):
        tag = _shown_tag(child)
        met.add(tag)
        if tag in _READ or tag.lower() in _READ_ANYWHERE or tag in _THE_DOCUMENTS_OWN:
            continue
        if tag not in _READ_UNDER:
            note((tag,), child)
            continue
        for grandchild in ticked(child):
            inner = _shown_tag(grandchild)
            met.add(inner)
            if inner not in _READ_UNDER[tag] and inner.lower() not in _READ_ANYWHERE:
                note((tag, inner), grandchild)
    return [opnsense_element_row(path, holds=held) for path, held in holds.items()], met


# ---------------------------------------------------------------------------
# What a reader skips inside an element it takes
# ---------------------------------------------------------------------------
#
# Each table is the children one reader takes, word for word: a child it
# looks at and that can change the tree, or that it reads as of no
# effect (said beside it).  Any other child of an element that reader
# takes is a row by its path (_what_readers_skip).  A test removes every
# child the rows name and finds the tree unchanged, and removes each
# child of a table and finds it changed, but for those read as of no
# effect (tests/unit/migration/codecs/opnsense/test_what_a_reader_skips.py).

#: An ``<interfaces>`` zone (:func:`_parse_interface_zone_canonical`).
_ZONE_TAKES: frozenset[str] = frozenset({
    "if", "descr", "enable", "mtu", "ipaddr", "subnet", "ipaddrv6", "subnetv6",
})

#: A ``<vip>`` (:func:`_parse_opnsense_vip`, :func:`_carry_alias`).
#: Read as of no effect: ``<subnet_bits>`` of a CARP or VRRP address,
#: which a target writes with no prefix of its own; ``<type>``, which
#: tells a NAT rule a host from a network; and an IP alias's
#: ``<advskew>``, ``<advbase>`` and ``<password>``, which are a CARP
#: address's (an alias joins a group by its ``<vhid>``, and has none of
#: its own).  An IP alias's ``<descr>`` has a row of its own.
_VIP_TAKES: frozenset[str] = frozenset({
    "mode", "vhid", "subnet", "subnet_bits", "type", "advskew", "advbase",
    "password", "descr", "interface",
})

#: A ``<vlans><vlan>`` (:func:`_parse_vlan_devices`).
_VLAN_TAKES: frozenset[str] = frozenset({"if", "tag", "vlanif", "descr", "proto", "pcp"})

#: A ``<dhcpd>`` zone (:func:`_parse_opnsense_dhcp_zone`); its
#: ``<enable>`` is read where the zones are walked.
_DHCP_ZONE_TAKES: frozenset[str] = frozenset({
    "enable", "range", "gateway", "dnsserver", "domain", "defaultleasetime",
    "maxleasetime",
})


def _seconds(zone_el: ET.Element, tag: str) -> int | None:
    """A zone's lease time of *tag*, or ``None`` where OPNsense writes
    none of it into ``dhcpd.conf``: no element, an empty one, a ``0``
    (empty to PHP), or text that is not a number of seconds."""
    element = zone_el.find(tag)
    text = (element.text or "").strip() if element is not None else ""
    if not (text.isascii() and text.isdigit()) or len(text) > 10:
        return None
    return int(text) or None


def lease_it_hands_out(zone_el: ET.Element) -> int:
    """The lease a zone's server gives a client that asks for none:
    the zone's default lease, or OPNsense's own (two hours), no longer
    than the zone's maximum or OPNsense's own (a day).  Read as the
    zone's ``<defaultleasetime>`` alone, a zone that states none was a
    lease of a day on every target, and one of a week a week."""
    default = _seconds(zone_el, "defaultleasetime") or OPNSENSE_DEFAULT_LEASE
    longest = _seconds(zone_el, "maxleasetime") or OPNSENSE_LONGEST_LEASE
    return min(default, longest)


def _zone_takes(zone_el: ET.Element, lease: int) -> frozenset[str]:
    """What of a zone its pool says: its ``<maxleasetime>`` as well,
    unless that is longer than the pool's lease.  Then it is the
    longest lease a client may ask for, which the tree holds nothing
    for, and the element's row says so."""
    longest = _seconds(zone_el, "maxleasetime")
    if longest is not None and longest > lease:
        return _DHCP_ZONE_TAKES - {"maxleasetime"}
    return _DHCP_ZONE_TAKES

#: A ``<laggs><lagg>``.
_LAGG_TAKES: frozenset[str] = frozenset({"laggif", "members", "proto"})

#: ``<snmpd>`` (:func:`_parse_snmp`).
_SNMPD_TAKES: frozenset[str] = frozenset({
    "enable", "rocommunity", "syslocation", "syscontact", "traphost",
})

#: ``<OPNsense><netsnmp>``, the settings of the os-net-snmp plugin, and
#: its ``<general>`` (:func:`_parse_snmp`).  Its SNMPv3 users are in
#: ``<user>``, which no reader takes.
_NETSNMP_TAKES: frozenset[str] = frozenset({"general"})
_NETSNMP_GENERAL_TAKES: frozenset[str] = frozenset({
    "enabled", "community", "syslocation", "syscontact",
})

#: A ``<system><user>``.
_USER_TAKES: frozenset[str] = frozenset({
    "name", "password", "groupname", "scope", "priv", "disabled", "expires",
})

#: A ``<system><authserver>`` of type ``radius``.
_RADIUS_TAKES: frozenset[str] = frozenset({
    "type", "host", "radius_secret", "radius_auth_port", "radius_acct_port",
})

#: A ``<gateway_item>`` (:func:`_parse_static_routes`).
_GATEWAY_TAKES: frozenset[str] = frozenset({
    "name", "gateway", "disabled", "defaultgw", "force_down",
})

#: The default gateway that is a dynamic one: whether its interface is a
#: DHCP client of its family decides whether a row says it is lost
#: (:func:`_say_the_gateways`).
_DYNAMIC_DEFAULT_TAKES: frozenset[str] = _GATEWAY_TAKES | {"interface", "ipprotocol"}

#: A gateway of a config that marks none: its interface and its priority
#: decide whether it is the default (:mod:`.default_gateways`).
_UNMARKED_TAKES: frozenset[str] = _DYNAMIC_DEFAULT_TAKES | {"priority"}

#: OPNsense's built-in gateways of a route that discards
#: (``Routing/Gateways.php``; ``system.inc``: ``-blackhole``).
_NULL_GATEWAYS: frozenset[str] = frozenset({"Null4", "Null6"})

#: A ``<staticroutes><route>`` (:func:`_parse_static_routes`).
_ROUTE_TAKES: frozenset[str] = frozenset({"network", "gateway", "disabled", "descr"})

#: The elements that hold the ones above: each of them takes only the
#: kind it holds, and its other children are rows.
_VIRTUALIP_TAKES: frozenset[str] = frozenset({"vip"})
_VLANS_TAKES: frozenset[str] = frozenset({"vlan"})
_LAGGS_TAKES: frozenset[str] = frozenset({"lagg"})
_GATEWAYS_TAKES: frozenset[str] = frozenset({"gateway_item"})
_STATICROUTES_TAKES: frozenset[str] = frozenset({"route"})


def _parse_snmp(
    root: ET.Element,
    read: list[tuple[Path, ET.Element, frozenset[str]]],
    left_out: list[tuple[str, Path]],
) -> CanonicalSNMP | None:
    """The settings of the SNMP service the firewall runs.

    OPNsense has had two.  Since 19.1 it is the plugin ``os-net-snmp``,
    whose settings are ``<OPNsense><netsnmp><general>`` ("os-snmp
    removed, please use os-net-snmp instead", the release notes of
    19.1.r1); before it, the ``<snmpd>`` element it shares with pfSense.
    A config that was upgraded can hold both, and the plugin's are the
    ones in force where it is enabled.

    A service that is not enabled answers no one, and its settings are
    left out and said: the plugin's where ``<enabled>`` is not ``1``,
    and ``<snmpd>`` where it has no ``<enable>`` ("Enable" "controls
    whether the SNMP daemon will run", Netgate, pfSense documentation,
    SNMP; a flag of its presence, as a ``<dhcpd>`` zone's is).  The
    example configs of OPNsense's own CARP guide hold the community
    ``public`` and no ``<enable>``: read as in force, up to 0.8.2, they
    opened every target to anyone who sends that word.

    Args:
        root: The document.
        read: The elements a reader took; those read here are added.
        left_out: What the source holds and does not run; added to.

    Returns:
        The settings, or ``None`` where no service that is enabled
        states a community, a location, a contact or a trap host.
    """
    snmp = CanonicalSNMP()

    def text_of(element: ET.Element, tag: str) -> str:
        return (element.findtext(tag) or "").strip()

    def take(element: ET.Element, community: str) -> None:
        # Each service has one community, a read community.
        if name := text_of(element, community):
            snmp.communities = [CanonicalSNMPCommunity(community=name)]
        snmp.location = text_of(element, "syslocation")
        snmp.contact = text_of(element, "syscontact")

    plugin = root.find("OPNsense/netsnmp")
    general = plugin.find("general") if plugin is not None else None
    in_force = general is not None and text_of(general, "enabled") == "1"
    if plugin is not None:
        read.append((("OPNsense", "netsnmp"), plugin, _NETSNMP_TAKES))
    if general is not None:
        path = ("OPNsense", "netsnmp", "general")
        if in_force:
            read.append((path, general, _NETSNMP_GENERAL_TAKES))
            take(general, "community")
        elif any(text_of(general, tag) for tag in ("community", "syslocation", "syscontact")):
            left_out.append(("snmp-disabled", path))

    snmpd = root.find("snmpd")
    if snmpd is not None and snmpd.find("enable") is not None and not in_force:
        read.append((("snmpd",), snmpd, _SNMPD_TAKES))
        take(snmpd, "rocommunity")
        for host_el in ticked(snmpd.findall("traphost")):
            if host_el.text and host_el.text.strip():
                # A traphost names no community of its own.
                snmp.trap_hosts.append(
                    CanonicalSNMPTrapHost(address=host_el.text.strip()),
                )
    elif snmpd is not None and any(_holds_something(child) for child in ticked(snmpd)):
        kind = "snmp-replaced" if in_force else "snmp-disabled"
        left_out.append((kind, ("snmpd",)))
    if snmp.communities or snmp.location or snmp.contact or snmp.trap_hosts:
        return snmp
    return None


def _what_readers_skip(read: list[tuple[Path, ET.Element, frozenset[str]]]) -> list[str]:
    """The rows for the children of each element a reader took that the
    reader does not take: for each of *read* -- the path of the element,
    the element, and the children its reader takes -- every other child,
    by its path (:func:`.._tier3_detection.opnsense_element_row`), in the
    order of the first of each.  ``<tag/>`` where no child of that path
    holds anything (:func:`_holds_something`).  Never a value: a row is
    painted on a page and returned to every client.  Bounded with the
    rows of :func:`_what_no_reader_takes`
    (:func:`.._tier3_detection.unread_element_rows`)."""
    holds: dict[Path, bool] = {}
    for path, element, takes in ticked(read):
        for child in ticked(element):
            if isinstance(child.tag, str) and child.tag in takes:
                continue
            key = (*path, _shown_tag(child))
            holds[key] = holds.get(key, False) or _holds_something(child)
    return [opnsense_element_row(path, holds=held) for path, held in holds.items()]


#: The types of ``<authserver>`` OPNsense offers beside RADIUS, which a
#: row may name (System -> Access -> Servers); any other is said
#: without its word.
_AUTHSERVER_TYPES: frozenset[str] = frozenset({"ldap", "ldap-totp", "totp", "voucher", "local"})


def _authserver_row(kind: str) -> str:
    """The row for an ``<authserver>`` of type *kind*, which is not
    RADIUS: its type, where it is one :data:`_AUTHSERVER_TYPES` names,
    and never the server or what it holds."""
    if kind in _AUTHSERVER_TYPES:
        return f"<system><authserver>: a server of type {kind}, not translated"
    if not kind:
        return "<system><authserver>: a server with no <type>, not translated"
    return "<system><authserver>: a server of a type this parser does not read, not translated"


#: The row for a ``<vip>`` of each mode that is not translated.
_VIP_MODE_ROWS: dict[str, str] = {
    "proxyarp": (
        "<virtualip><vip>: a Proxy ARP address, which the firewall answers "
        "ARP for and no interface holds, not translated"
    ),
    "other": (
        "<virtualip><vip>: an address of type Other, which the firewall "
        "routes and no interface holds, not translated"
    ),
    "": "<virtualip><vip>: a virtual IP with no <mode>, not translated",
}


def _vip_mode_row(mode: str) -> str:
    """The row for a ``<vip>`` of *mode*, which this parser does not
    translate; a mode it does not know is said without its word."""
    return _VIP_MODE_ROWS.get(
        mode, "<virtualip><vip>: a virtual IP of a mode this parser does not read, not translated",
    )


_ALIAS_WITH_A_DESCRIPTION = (
    "<virtualip><vip>: the <descr> of an IP alias, which no address "
    "holds, not translated"
)


def _carry_alias(
    vip_el: ET.Element, iface: CanonicalInterface,
    groups: dict[tuple[int, int], CanonicalVRRPGroup],
    once: Uniques, own: dict[int, set[str]],
) -> tuple[bool, str]:
    """Carry the IP alias *vip_el* onto *iface*, the interface of its
    zone, and say what is not carried.

    OPNsense's own words for an IP alias: it "can be used as a standard
    extra address" of its interface, and with a VHID it is an address
    of that interface's CARP group of the VHID (docs.opnsense.org,
    Firewall -> Virtual IPs).  So with a ``<vhid>`` its ``<subnet>``
    goes into the group of that VHID on *iface* (*groups*, by the
    interface's ``id`` and the VHID), once (*once*); with none it is an
    address of *iface* of the ``<subnet_bits>`` prefix, ``is_secondary``,
    on an interface that has a static address of its family -- an
    interface with none would be given a "secondary" address and no
    first one, which IOS-XE refuses -- and once, by the address it
    stands for (*own*, the addresses of each list by its ``id``).

    Returns:
        Whether the alias is carried, and a row: why it is not, or, for
        one that is, that its ``<descr>`` is not (an address holds no
        description), or ``""``.
    """
    subnet = (vip_el.findtext("subnet") or "").strip()
    try:
        address = ipaddress.ip_address(subnet)
    except ValueError:
        return False, (
            "<virtualip><vip>: an IP alias whose <subnet> is not an address, not translated"
        )
    vhid = (vip_el.findtext("vhid") or "").strip()
    if vhid:
        group = (
            groups.get((id(iface), int(vhid)))
            if _a_small_number(vhid) else None
        )
        if group is None:
            return False, (
                "<virtualip><vip>: an IP alias of a VHID that its interface has "
                "no CARP or VRRP group of, not translated"
            )
        addresses = group.virtual_ipv6s if address.version == 6 else group.virtual_ips
        once.add(addresses, subnet)
    else:
        bits = (vip_el.findtext("subnet_bits") or "").strip()
        most = 128 if address.version == 6 else 32
        if not (_a_small_number(bits) and int(bits) <= most):
            return False, (
                "<virtualip><vip>: an IP alias with no prefix length from 0 to "
                f"{most} in <subnet_bits>, not translated"
            )
        if address.version == 4:
            records: list[Any] = iface.ipv4_addresses
        else:
            records = iface.ipv6_addresses
        if not records:
            return False, (
                f"<virtualip><vip>: an IP alias on an interface with no static "
                f"IPv{address.version} address, not translated"
            )
        held = own.get(id(records))
        if held is None:
            held = own[id(records)] = set()
            for record in records:
                try:
                    held.add(str(ipaddress.ip_address(record.ip)))
                except ValueError:
                    held.add(record.ip)
        if str(address) not in held:
            held.add(str(address))
            if address.version == 4:
                records.append(CanonicalIPv4Address(
                    ip=subnet, prefix_length=int(bits), is_secondary=True,
                ))
            else:
                records.append(CanonicalIPv6Address(
                    ip=subnet, prefix_length=int(bits), is_secondary=True,
                    scope="link-local" if address.is_link_local else "global",
                ))
    if (vip_el.findtext("descr") or "").strip():
        return True, _ALIAS_WITH_A_DESCRIPTION
    return True, ""


def _a_small_number(text: str) -> bool:
    """Whether *text* is one to three ASCII digits: a VHID or a prefix
    length, and never a run of digits too long to read as a number."""
    return 0 < len(text) <= 3 and text.isascii() and text.isdigit()


# ---------------------------------------------------------------------------
# Static-route harvest (default route + <staticroutes>)
# ---------------------------------------------------------------------------


def _is_ip(value: str) -> bool:
    """Is *value* a parseable IPv4/IPv6 literal (not a name / empty)?"""
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


Path = tuple[str, ...]


def _walk(root: ET.Element) -> Iterator[tuple[Path, ET.Element]]:
    """Each element under *root*, in document order, with the path of
    tags it is at, its own the last (:func:`_shown_tag`)."""
    stack: list[tuple[Path, ET.Element]] = [((), root)]
    while stack:
        path, element = stack.pop()
        if path:
            yield path, element
        stack.extend(((*path, _shown_tag(child)), child) for child in reversed(element))


def _tag_is(element: ET.Element, name: str) -> bool:
    """Whether the tag of *element* is *name* in any letter case.

    OPNsense 25+ relocates several config sections from the historical
    lowercase root elements (``<gateways>``) into a capitalised
    model-plugin container nested under ``<OPNsense>``
    (``<OPNsense><Gateways>…``).  A case-insensitive whole-tree walk finds
    both shapes; without it a lowercase-only lookup misses a
    ``<Gateways>``-model config's default gateway entirely.
    """
    return isinstance(element.tag, str) and element.tag.lower() == name


def _path_text(path: Path) -> str:
    """*path* as a row writes it: ``<gateways><gateway_item>``."""
    return "".join(f"<{tag}>" for tag in path)


#: A route's ``<gateway>`` or a gateway's own that names no address:
#: the gateway an interface learns (DHCP, PPP), which OPNsense writes
#: ``dynamic`` or leaves empty.
_DYNAMIC = frozenset({"", "dynamic"})


def _zones_with_a_gateway_of_their_own(intent: CanonicalIntent) -> tuple[frozenset[str], frozenset[str]]:
    """The zones whose dynamic gateway is learned on every target too,
    for IPv4 and for IPv6: the interface is a DHCP client of that
    family, or it is off and learns none."""
    zones: tuple[set[str], set[str]] = (set(), set())
    for iface in intent.interfaces:
        for of_family, client in zip(zones, (iface.dhcp_client, iface.dhcp_client_v6), strict=True):
            if iface.zone_key and (client or not iface.enabled):
                of_family.add(iface.zone_key)
    return frozenset(zones[0]), frozenset(zones[1])


def _off(element: ET.Element) -> bool:
    """Whether the gateway *element* is disabled: a boolean field."""
    return (element.findtext("disabled") or "").strip() == "1"


def _rules_in_force_rows(root: ET.Element) -> list[str]:
    """The rows that say how many firewall rules are in force, beside
    the row the element has for being read by nothing: those of
    ``<filter>``, and those the automation pages keep under
    ``<OPNsense>``, where a rule says that it is on."""
    counts = {
        "<filter>": sum(not _off(rule) for rule in ticked(root.findall("filter/rule"))),
        "<OPNsense><Firewall><Filter>": sum(
            (rule.findtext("enabled") or "1").strip() != "0"
            for rule in ticked(root.findall("OPNsense/Firewall/Filter/rules/rule"))
        ),
    }
    return filter_rows(rules_in_force(path, count) for path, count in counts.items() if count)


def _say_the_gateways(
    gateways: list[tuple[Path, ET.Element]], through: set[str], intent: CanonicalIntent,
    of_the_default: dict[int, str],
    read: list[tuple[Path, ET.Element, frozenset[str]]],
    left_out: list[tuple[str, Path]],
) -> None:
    """Put each of *gateways* into *read* or *left_out*, or say in a row
    that it is not translated.  *through* holds the gateways a static
    route goes through, by name or address, and *of_the_default* what each
    is to the default route (:func:`.default_gateways`).  A
    default gateway that no output has holds the job
    (:func:`_parse_static_routes`)."""
    own_v4, own_v6 = _zones_with_a_gateway_of_their_own(intent)
    for index, (path, item) in ticked(enumerate(gateways)):
        if not _holds_something(item):
            continue
        if _off(item):
            left_out.append(("disabled-gateway", path))
            continue
        gw = (item.findtext("gateway") or "").strip()
        name = (item.findtext("name") or "").strip()
        said = of_the_default.get(index, "")
        default = said in (IS_LEARNED, IS_THE_DEFAULT)
        marked = (item.findtext("defaultgw") or "").strip() == "1"
        takes = _UNMARKED_TAKES if said and not marked else _GATEWAY_TAKES
        if said == NOT_CERTAIN:
            intent.dropped_tier3_sections.append(row_that_holds_the_job(
                f"{_path_text(path)}: a gateway that may be the default one, since no "
                f"gateway here is marked as upstream; the output has no default route "
                f"through it"
            ))
            if name in through or gw in through:
                read.append((path, item, takes))
        elif gw.lower() in _DYNAMIC:
            of_ipv6 = (item.findtext("ipprotocol") or "").strip() == "inet6"
            zone = (item.findtext("interface") or "").strip()
            if default and zone not in (own_v6 if of_ipv6 else own_v4):
                intent.dropped_tier3_sections.append(row_that_holds_the_job(
                    f"{_path_text(path)}: a default gateway that an interface learns "
                    f"other than by DHCP, not translated"
                ))
            read.append((path, item, _DYNAMIC_DEFAULT_TAKES if default else _GATEWAY_TAKES))
        elif not _is_ip(gw):
            row = f"{_path_text(path)}: a gateway whose <gateway> is not an address, not translated"
            intent.dropped_tier3_sections.append(row_that_holds_the_job(row) if default else row)
        elif default or name in through or gw in through:
            read.append((path, item, takes))
        else:
            intent.dropped_tier3_sections.append(
                f"{_path_text(path)}: a gateway that is not the default and that "
                f"no static route here goes through, not translated"
            )


def _parse_static_routes(
    root: ET.Element, intent: CanonicalIntent,
    read: list[tuple[Path, ET.Element, frozenset[str]]],
    left_out: list[tuple[str, Path]],
) -> None:
    """Harvest the box default route + explicit static routes.

    Two sources feed :class:`CanonicalStaticRoute` (the renderer writes
    both, :mod:`.static_routes`).

      * ``<gateway_item defaultgw=1>`` synthesises the default route
        (``0.0.0.0/0`` / ``::/0`` keyed off the gateway's address family),
        which lives nowhere in the parsed tree today.  Where no gateway
        of the family is marked OPNsense uses one all the same, and where
        a static route states the default it uses that route alone:
        :mod:`.default_gateways` says which gateway is the default.
      * ``<staticroutes><route>`` carries a ``<network>`` destination and a
        ``<gateway>`` that is EITHER a literal IP OR a gateway_item name.
        ``Null4`` and ``Null6``, where no gateway of the config has the
        name, are OPNsense's built-in gateways of a route that discards
        (``system.inc``: ``-blackhole``).

    Guards: leave out a disabled gateway or route; and — the
    load-bearing one — apply the IP check to the RESOLVED next-hop, so
    an unresolvable gateway name or a dynamic/DHCP gateway is not emitted as an invalid
    literal next-hop that would round-trip as a stable-but-invalid
    string past every fidelity guard.  Such a route is a row of
    ``dropped_tier3_sections`` instead, as is one with no
    ``<network>`` or no ``<gateway>``, and a gateway with an address
    that is not the default and that no route here goes through.  A
    dynamic gateway is read: the interface that learns it is a DHCP
    client on every target (``dhcp_client``).  A default one whose
    interface is no such client (PPPoE, say) is a row.

    A row for a route in force that is in no output, a default gateway
    with no address among them, holds the job; the row for a gateway
    no route goes through does not.  The gateways and routes
    that are read go into *read* with the children their readers take
    (:func:`_what_readers_skip`), and so do the elements that hold
    them, so that what else those hold is said.

    A gateway whose ``<disabled>`` is ``1`` (a boolean field of the
    gateways model) and a route whose ``<disabled>`` is set
    (:func:`_set`: ``system.inc`` installs no route where
    ``!empty($rtent['disabled'])``) go into *left_out*, by the path of
    each: what the source holds and does not run, said in a row of
    :func:`.._tier3_detection.left_out_row`.  A route through a
    disabled gateway has the row of a route through a gateway with no
    address.
    """
    gateways: list[tuple[Path, ET.Element]] = []
    routes: list[tuple[Path, ET.Element]] = []
    for path, element in ticked(_walk(root)):
        if _tag_is(element, "gateway_item"):
            gateways.append((path, element))
        elif _tag_is(element, "route") and path[-2:-1] and path[-2].lower() == "staticroutes":
            routes.append((path, element))
        elif _tag_is(element, "gateways"):
            read.append((path, element, _GATEWAYS_TAKES))
        elif _tag_is(element, "staticroutes"):
            read.append((path, element, _STATICROUTES_TAKES))

    name_to_ip: dict[str, str] = {}
    for _, item in gateways:
        name = (item.findtext("name") or "").strip()
        gw = (item.findtext("gateway") or "").strip()
        if not _off(item) and name and _is_ip(gw):
            name_to_ip[name] = gw

    zones = root.find("interfaces")
    of_the_default = default_gateways(
        [item for _, item in gateways], [] if zones is None else list(zones),
        _zones_with_a_gateway_of_their_own(intent),
        [
            (route_el.findtext("network") or "").strip()
            for _, route_el in ticked(routes) if not _set(route_el.find("disabled"))
        ],
    )

    seen: set[tuple[str, str]] = set()

    def _add(
        destination: str, gateway: str, description: str = "", interface: str = "",
    ) -> None:
        key = (destination, gateway or interface)
        if key in seen:
            return
        seen.add(key)
        intent.static_routes.append(CanonicalStaticRoute(
            destination=destination, gateway=gateway, description=description,
            interface=interface,
        ))

    # Default route(s): one for each gateway that is one and has a real IP.
    for index, (_, item) in enumerate(gateways):
        if of_the_default.get(index) != IS_THE_DEFAULT:
            continue
        gw = (item.findtext("gateway") or "").strip()
        if not _is_ip(gw):
            continue  # dynamic / DHCP-assigned default gateway — nothing to emit
        destination = (
            "::/0" if ipaddress.ip_address(gw).version == 6 else "0.0.0.0/0"
        )
        _add(destination, gw)

    # Explicit <staticroutes><route> entries (a named gateway is resolved).
    through: set[str] = set()
    for path, route_el in ticked(routes):
        if not _holds_something(route_el):
            continue
        if _set(route_el.find("disabled")):
            left_out.append(("disabled-route", path))
            continue
        network = (route_el.findtext("network") or "").strip()
        gw_raw = (route_el.findtext("gateway") or "").strip()
        if not network or not gw_raw:
            intent.dropped_tier3_sections.append(row_that_holds_the_job(
                f"{_path_text(path)}: a static route with no <network> or no "
                f"<gateway>, not translated"
            ))
            continue
        if gw_raw in _NULL_GATEWAYS and gw_raw not in name_to_ip:
            _add(network, "", (route_el.findtext("descr") or "").strip(), DISCARD_HOP)
            read.append((path, route_el, _ROUTE_TAKES))
            continue
        next_hop = gw_raw if _is_ip(gw_raw) else name_to_ip.get(gw_raw, "")
        if not _is_ip(next_hop):
            # An unresolvable name, or a dynamic gateway: the tree has
            # no route but through an address.
            intent.dropped_tier3_sections.append(row_that_holds_the_job(
                f"{_path_text(path)}: a static route through a gateway with no "
                f"address (a dynamic one, a disabled one, or one this config "
                f"does not have), not translated"
            ))
            continue
        through.add(gw_raw)
        _add(network, next_hop, (route_el.findtext("descr") or "").strip())
        read.append((path, route_el, _ROUTE_TAKES))

    _say_the_gateways(gateways, through, intent, of_the_default, read, left_out)


# ---------------------------------------------------------------------------
# Element-level parse helpers
# ---------------------------------------------------------------------------


#: How a zone gets its address, by the word in its ``<ipaddr>`` or
#: ``<ipaddrv6>``, where the tree has no form for it.  The words are from
#: memory of OPNsense's own configs, but for ``idassoc6``, which a
#: committed one has; its manual ("Interfaces", "IPv6") names the ways and
#: not the words.  Another word is a way that is not read.
_BY_A_WAY_NOT_HELD: dict[str, str] = {
    "ppp": "by PPP",
    "pppoe": "by PPPoE",
    "pptp": "by PPTP",
    "l2tp": "by L2TP",
    "pppoev6": "by PPPoE",
    "idassoc6": "from the prefix another interface is given",
}

#: The words that say a zone's client the tree holds.
_IPV6_CLIENTS = ("dhcp6", "slaac", "track6", "6rd", "6to4")


def _is_an_ipv4_address(text: str) -> bool:
    """Whether *text* is an IPv4 address, and not a word for the way the
    zone gets one."""
    try:
        ipaddress.IPv4Address(text)
    except ValueError:
        return False
    return True


def _addresses_not_read(el: ET.Element) -> list[str]:
    """What the zone *el* states of an address that
    :func:`_parse_interface_zone_canonical` does not put in the tree: the
    way it gets one, or an address with no prefix length.  Nothing of the
    element's text is in the words."""
    said: list[str] = []
    for family, tag, mask_tag, clients in (
        ("IPv4", "ipaddr", "subnet", ("dhcp",)),
        ("IPv6", "ipaddrv6", "subnetv6", _IPV6_CLIENTS),
    ):
        text = (el.findtext(tag) or "").strip().lower()
        if not text or text in clients:
            continue
        is_address = ":" in text if family == "IPv6" else _is_an_ipv4_address(text)
        if not is_address:
            way = _BY_A_WAY_NOT_HELD.get(text, "in a way that is not read")
            said.append(f"takes its {family} address {way}")
        elif not (el.findtext(mask_tag) or "").strip():
            said.append(f"states an {family} address with no prefix length")
    return said


def _parse_interface_zone_canonical(el: ET.Element) -> CanonicalInterface | None:
    """Parse one ``<wan>``/``<lan>``/``<optN>`` element into a
    :class:`CanonicalInterface`.

    Canonical name resolution: prefer the ``<if>`` child's text when
    present (real OPNsense XML always carries it: ``<lan><if>igb0</if>``;
    our render emits it carrying the canonical name verbatim so the
    round-trip survives ``_zone_tag_for``'s lossy sanitisation).  Fall
    back to the element tag for legacy XML that lacks ``<if>``.  The
    element tag is the zone's key (``zone_key``), which the renderer
    writes the zone under again: up to 0.8.2 it was kept nowhere, and
    an OPNsense config written as OPNsense had ``<wan>`` as ``<igb0>``.

    Empty-zone-stub rule was previously: if ``<if>`` was missing AND
    the element had zero children, return None.  This dropped sparse
    interfaces (disabled-only, no IP, no descr) on round-trip.  The
    rule is now removed — named-but-empty zones round-trip as a
    CanonicalInterface with just the name set.  The truly degenerate
    case (empty tag with no children AND no ``<if>``) is rare in real
    OPNsense output and the resulting CanonicalInterface is harmless.
    """
    if_el = el.find("if")
    if if_el is not None and if_el.text and if_el.text.strip():
        iface_name = if_el.text.strip()
    else:
        # Legacy fallback for XML that lacks <if> — use the zone tag.
        iface_name = el.tag
    iface = CanonicalInterface(name=iface_name, zone_key=el.tag)
    descr_el = el.find("descr")
    if descr_el is not None and descr_el.text:
        iface.description = descr_el.text.strip()
    enable_el = el.find("enable")
    iface.enabled = enable_el is not None
    # MTU — stored under <mtu> when set; inherits platform default (1500)
    # when absent.  Only populate canonical when explicitly present so
    # round-trips don't introduce spurious mtu fields.
    mtu_el = el.find("mtu")
    if mtu_el is not None and mtu_el.text:
        try:
            iface.mtu = int(mtu_el.text.strip())
        except ValueError:
            pass
    ipaddr_el = el.find("ipaddr")
    subnet_el = el.find("subnet")
    # Sub-finding 9a: ``<ipaddr>dhcp</ipaddr>`` is the DHCP-client
    # keyword.  Real OPNsense WAN zones carry this when the upstream
    # ISP runs DHCP (``<wan><if>igc0</if><ipaddr>dhcp</ipaddr></wan>``).
    # Treat it as a DHCP-client signal (CanonicalInterface.dhcp_client)
    # and skip the static-IP append — "dhcp" is not a valid IPv4
    # address and previously fell through silently, dropping the
    # WAN-DHCP intent on cross-vendor render paths (Cisco IOS-XE,
    # MikroTik RouterOS, Junos all consume ``iface.dhcp_client`` to
    # emit their respective ``ip address dhcp`` / ``family inet
    # dhcp`` lines).  Case-insensitive — operators occasionally
    # type "DHCP" by hand.  See OPNsense docs:
    # https://docs.opnsense.org/manual/interfaces.html
    # (Configure - IPv4 Configuration Type - DHCP).
    if ipaddr_el is not None and ipaddr_el.text and ipaddr_el.text.strip().lower() == "dhcp":
        iface.dhcp_client = True
    elif (
        ipaddr_el is not None and ipaddr_el.text
        # A word (``pppoe``) is the way the zone gets its address, and with
        # a <subnet> beside it was written as the address ``pppoe/32``
        # (:func:`_addresses_not_read` says it).
        and _is_an_ipv4_address(ipaddr_el.text.strip())
        and subnet_el is not None and subnet_el.text and subnet_el.text.strip()
    ):
        try:
            iface.ipv4_addresses.append(CanonicalIPv4Address(
                ip=ipaddr_el.text.strip(),
                prefix_length=int(subnet_el.text.strip()),
            ))
        except ValueError as e:
            raise ParseError(
                f"opnsense: non-integer <subnet> {subnet_el.text!r}",
                path=f"/interfaces/{el.tag}/subnet",
                snippet=(subnet_el.text or "")[:120],
            ) from e
    # GAP-EVPN-3: ``<ipaddrv6>X</ipaddrv6>`` + ``<subnetv6>N</subnetv6>``.
    # OPNsense uses the same shape as IPv4 but with the v6 suffix.
    # Non-static keywords (``dhcp6``, ``track6``, ``slaac``, ``6rd``,
    # ``6to4``) are NOT static addresses; they populate
    # ``CanonicalInterface.dhcp_client_v6`` instead of
    # ``ipv6_addresses``.  See the field's docstring for the keyword
    # set and cross-vendor mapping.  OPNsense doc reference:
    # https://docs.opnsense.org/manual/interfaces.html
    # (Configure - IPv6 Configuration Type).
    ipaddrv6_el = el.find("ipaddrv6")
    subnetv6_el = el.find("subnetv6")
    if ipaddrv6_el is not None and ipaddrv6_el.text:
        v6_text = ipaddrv6_el.text.strip().lower()
        if v6_text in _IPV6_CLIENTS:
            iface.dhcp_client_v6 = v6_text
    if (
        ipaddrv6_el is not None
        and ipaddrv6_el.text
        and ":" in ipaddrv6_el.text  # filter dhcp6 / track6 / slaac
        and subnetv6_el is not None
        and subnetv6_el.text
        and subnetv6_el.text.strip()
    ):
        try:
            ip_v6 = ipaddrv6_el.text.strip()
            lo = ip_v6.lower()
            scope = (
                "link-local"
                if (
                    len(lo) >= 3
                    and lo[:2] == "fe"
                    and lo[2] in ("8", "9", "a", "b")
                )
                else "global"
            )
            iface.ipv6_addresses.append(CanonicalIPv6Address(
                ip=ip_v6,
                prefix_length=int(subnetv6_el.text.strip()),
                scope=scope,
            ))
        except ValueError as e:
            raise ParseError(
                f"opnsense: non-integer <subnetv6> {subnetv6_el.text!r}",
                path=f"/interfaces/{el.tag}/subnetv6",
                snippet=(subnetv6_el.text or "")[:120],
            ) from e
    return iface


def _parse_interface_zone(el: ET.Element) -> dict[str, Any] | None:
    """Parse one ``<wan>``/``<lan>``/``<optN>`` element.

    Returns ``None`` if the element has no content — OPNsense
    occasionally emits empty zone stubs that aren't worth
    round-tripping.
    """
    iface: dict[str, Any] = {"zone": el.tag}
    # All known single-value children.
    field_map = {
        "if":       "if",
        "descr":    "descr",
        "ipaddr":   "ipaddr",
        "subnet":   "subnet",   # special: coerce to int
        "enable":   "enable",   # special: YANG-ish boolean
    }
    found_any = False
    for xml_tag, py_key in field_map.items():
        child = el.find(xml_tag)
        if child is None:
            continue
        text = (child.text or "").strip()
        if py_key == "subnet":
            if not text:
                continue
            try:
                iface["subnet"] = int(text)
            except ValueError as e:
                raise ParseError(
                    f"opnsense: non-integer <subnet> {text!r}",
                    path=f"/interfaces/{el.tag}/subnet",
                    snippet=text[:120],
                ) from e
            found_any = True
        elif py_key == "enable":
            # OPNsense uses an empty <enable/> element as a flag (no
            # text content when present, absent when disabled).  Any
            # non-empty text value also counts as enabled.
            iface["enable"] = True
            found_any = True
        else:
            if text:
                iface[py_key] = text
                found_any = True
    if not found_any:
        return None
    return iface


#: What ``<vlans><vlan><proto>`` may hold (core ``Vlan.xml``): blank for
#: "Automatic", ``802.1q`` or ``802.1ad``.
_VLAN_PROTOS = frozenset({"", "802.1q", "802.1ad"})


def _text_of(el: ET.Element, tag: str) -> str:
    """The stripped text of *el*'s child *tag*, or ``""``."""
    child = el.find(tag)
    return (child.text or "").strip() if child is not None else ""


def _bridge_rows(
    root: ET.Element, devices: dict[str, str], off: set[str],
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the bridges, each with
    the devices it connects (:class:`.._bridges.Bridges`).

    ``<members>`` lists zones (``lan,opt1``): OPNsense's guide assigns
    and enables each port, and picks the assignments as the bridge's
    members.

    Args:
        root: The ``<opnsense>`` element.
        devices: By zone, the name of its device.
        off: The zones that are disabled: such a port is not in force.
    """
    bridges = Bridges("<bridges>")
    for bridge in ticked(root.findall("bridges/bridged")):
        name = (bridge.findtext("bridgeif") or "").strip() or "with no name"
        for zone in ticked((bridge.findtext("members") or "").split(",")):
            zone = zone.strip()
            if zone and zone not in off:
                bridges.port(name, devices.get(zone, zone))
    return bridges.rows()


def _names_of(root: ET.Element, path: str) -> set[str]:
    """The text of every element at *path*, stripped: the names the
    config gives its LAGGs or its bridges."""
    return {
        (el.text or "").strip() for el in ticked(root.findall(path))
    } - {""}


#: What a name says it is when it is no port: a VLAN interface, a
#: loopback, a tunnel.
_NO_PORT_KINDS = frozenset({"svi", "loopback", "tunnel"})


def _is_a_zone_key(name: str) -> bool:
    """Whether *name* is the key ``<interfaces>`` names a zone by
    (``wan``, ``lan``, ``opt`` and digits): never a device, which
    FreeBSD names by its driver and a number.  This codec's renderer
    writes ``lan`` for the parent of a VLAN nothing carries, in a
    config with no port."""
    if name in ("wan", "lan"):
        return True
    number = name[len("opt"):]
    return name.startswith("opt") and number.isascii() and number.isdigit()


def _port_type_of(
    parent: str, laggs: set[str], bridges: set[str], devices: set[str],
) -> str | None:
    """The type of the port or LAGG *parent* is, or ``None`` where it
    is neither: no parent, a zone's key (:func:`_is_a_zone_key`), a
    bridge, another VLAN device, or a name that says it is a VLAN
    interface, a loopback or a tunnel.

    A bridge is one ``<bridges>`` names, or one named as FreeBSD names
    a bridge device (``bridge0``): this codec's renderer writes no
    ``<bridges>``.  Any other parent is a port, whatever its name: the
    classifier does not read every driver's (``igc0``), nor the port
    names of another vendor that a config written from one holds.  A
    LAGG is one ``<laggs>`` names, or one whose name says it is.
    """
    if not parent or parent in bridges or parent in devices:
        return None
    if _is_a_zone_key(parent):
        return None
    number = parent[len("bridge"):]
    if parent.startswith("bridge") and number.isascii() and number.isdigit():
        return None
    kind = classify_port_name(parent).kind
    if kind in _NO_PORT_KINDS:
        return None
    if parent in laggs or kind == "lag":
        return "ianaift:ieee8023adLag"
    return "ianaift:ethernetCsmacd"


def _parse_vlan_devices(
    vlans_el: ET.Element, intent: CanonicalIntent,
    laggs: set[str] = frozenset(), bridges: set[str] = frozenset(),
    read: list[tuple[Path, ET.Element, frozenset[str]]] | None = None,
) -> set[str]:
    """Read every ``<vlan>`` of *vlans_el* into *intent*.

    A ``<vlan>`` is a VLAN device (core ``Vlan.xml``): ``<if>`` the
    device it rides on, ``<tag>`` 1-4094, ``<pcp>``, ``<proto>``,
    ``<descr>``, and ``<vlanif>`` the device's own name, which a zone's
    ``<if>`` assigns.  OPNsense picks that name itself (``vlan01``,
    ``vlan02``... or ``<parent>_vlan<tag>`` on older configs) or takes
    one typed as ``vlan0`` and digits and dots (``Vlan.php``), so its
    digits are not the tag.  The device is given the record its zone
    made, or a record of its own where no zone assigns it, with
    ``vlan_parent`` set to ``<if>``.

    On a port or a LAGG it is a routed sub-interface of it: it tags
    the frames of that one parent, and OPNsense takes the same tag on
    another parent as another device.  It is typed as its parent,
    ``dot1q_vlan`` its tag, and makes no VLAN record -- the form a
    sub-interface has in the tree, from every parser that reads one.
    Its description is its zone's, and the device's ``<descr>`` where
    the zone has none; a ``<descr>`` beside a zone's own is said in a
    row.  Read as a VLAN interface, it was an SVI and a VLAN no port
    carried on every target that has the two (``interface Vlan10``
    on IOS-XE, ``irb.10`` on Junos).  The parent is a bridge where
    ``<bridges>`` names it, another VLAN device where ``<vlans>``
    does (below), a LAGG where ``<laggs>`` does, and otherwise a port, unless
    its name says it is something else (:func:`_port_type_of`):
    zones are not typed, and the classifier does not read every
    driver's name (``igc0``).

    On a bridge or a name that says it is no
    port it is a VLAN interface, typed ``ianaift:l3ipvlan``, and the
    tag is a :class:`CanonicalVlan` named after the device, its
    ``<descr>`` its description -- the RouterOS and FortiOS parsers link a VLAN
    interface to its tag by that name, and the renderers find the tag
    by it.  Read for its tag alone, every VLAN of a config came back on
    one guessed parent under another device name, and each zone on a
    VLAN named a device the output did not have.

    A device on a device of one 802.1Q tag on a port or a LAGG is a
    sub-interface of that port with two 802.1Q tags: OPNsense's
    manual, "802.1ad, also known as QinQ, is supported via the VLAN
    configuration", by stacking "a vlan on top of a vlan".  It is typed
    as the port is, the outer device's tag outside (``dot1q_vlan``) and
    its own inside (``dot1q_inner_vlan``), and its parent is the PORT:
    the tree every parser that reads such a unit makes of it
    (``GigabitEthernet0/1.1100``, ``encapsulation dot1Q 100
    second-dot1q 200``).  Its outer device states
    ``<proto>802.1q</proto>``, since a blank one is 802.1ad (below).
    Read as a device of one tag, it was the SVI of its inner tag and a
    VLAN no port carried.

    A device is not translated where its tag is not one 802.1Q tag:
    ``<proto>802.1ad</proto>``, a blank ``<proto>`` on a device another
    VLAN rides on (``interfaces.inc``, ``interfaces_vlan_configure``,
    sends that as 802.1ad: QinQ), a ``<proto>`` the model does not
    have, or a tag outside 1-4094.  Nor is a device that rides on one
    of those, nor a device on a device that is not one tag on a port
    or a LAGG (a third tag, or a tag on a bridge's VLAN), which the
    tree has no form for.  Each is left out with a row, and so is the
    zone on it, whose record is taken out: the canonical tree holds no
    802.1ad tag, and written as an 802.1Q tag it would be another VLAN
    on the wire.  A ``<pcp>`` other than 0 is said in a row; the VLAN
    is kept.

    Args:
        vlans_el: The ``<vlans>`` element.
        intent: The tree, whose ``<interfaces>`` have been read.
        laggs: The names ``<laggs>`` gives its LAGGs.
        bridges: The names ``<bridges>`` gives its bridges.
        read: Where each ``<vlan>`` that is translated goes, with the
            children read of it (:func:`_what_readers_skip`).  A
            ``<vlan>`` with no ``<tag>`` is a row.

    Returns:
        The names of the devices left out, so that what else is on
        them (a DHCP pool) is left out with them.

    Raises:
        ParseError: A ``<tag>`` that is not an integer.
    """
    if read is None:
        read = []
    entries: list[dict[str, Any]] = []
    for vlan_el in ticked(vlans_el.findall("vlan")):
        if not _holds_something(vlan_el):
            continue  # an empty element (a template's) states nothing
        tag_el = vlan_el.find("tag")
        if tag_el is None or not (tag_el.text or "").strip():
            intent.dropped_tier3_sections.append(
                "<vlans><vlan>: a VLAN device with no <tag>, not translated"
            )
            continue
        try:
            vid = int(tag_el.text.strip())
        except ValueError as e:
            raise ParseError(
                f"opnsense: non-integer <tag> {tag_el.text!r}",
                path="/vlans/vlan/tag",
                snippet=(tag_el.text or "")[:120],
            ) from e
        entries.append({
            "tag": vid,
            "parent": _text_of(vlan_el, "if"),
            "device": _text_of(vlan_el, "vlanif"),
            "descr": _text_of(vlan_el, "descr"),
            "proto": _text_of(vlan_el, "proto").lower(),
            "pcp": _text_of(vlan_el, "pcp"),
            "element": vlan_el,
        })

    # What rides on what.  A device another VLAN rides on is sent as
    # 802.1ad when its <proto> is blank (interfaces.inc,
    # interfaces_vlan_configure).
    children: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        if entry["parent"]:
            children.setdefault(entry["parent"], []).append(entry)

    left_out: set[str] = set()
    devices = {entry["device"] for entry in entries if entry["device"]}
    outer_of = _outer_devices(entries)
    reasons = _not_one_tag(entries, children, outer_of, laggs, bridges, devices)
    # What rides on a device that is left out goes with it: walked
    # from those devices, each entry once.
    walk = [entry for entry in entries if id(entry) in reasons]
    while walk:
        entry = walk.pop()
        if entry["device"]:
            left_out.add(entry["device"])
            for child in children.get(entry["device"], ()):
                if id(child) not in reasons:
                    reasons[id(child)] = (
                        f"{_where(child)}: rides on {entry['device']}, "
                        f"which is not translated, so the VLAN device is "
                        f"not either"
                    )
                    walk.append(child)

    named: dict[str, CanonicalInterface] = {}
    for iface in intent.interfaces:
        named.setdefault(iface.name, iface)
    zoned = set(named)
    made: set[str] = set()
    for entry in entries:
        reason = reasons.get(id(entry))
        if reason is not None:
            intent.dropped_tier3_sections.append(
                reason + (", nor the zone on it" if entry["device"] in zoned else "")
            )
            continue
        device = entry["device"]
        if not device:
            # No device: OPNsense makes none (it creates the device
            # named by <vlanif>), so there is a VLAN and nothing on it.
            # The port its <if> names is not carried, and a row says
            # so: a target that writes the VLAN as an interface puts
            # it on a parent of its own choosing, under a name of its
            # own.
            intent.vlans.append(CanonicalVlan(
                id=entry["tag"], description=entry["descr"],
            ))
            read.append((("vlans", "vlan"), entry["element"], _VLAN_TAKES))
            on = (
                f"on {entry['parent']}" if entry["parent"]
                else "on no <if>"
            )
            intent.dropped_tier3_sections.append(
                f"{_where(entry)} (VLAN {entry['tag']}, {on}): OPNsense "
                f"makes no device for it -- the VLAN is kept with nothing "
                f"on it, and its parent is not translated"
            )
            continue
        if device in made:
            intent.dropped_tier3_sections.append(
                f"{_where(entry)}: a second <vlan> for the same device -- "
                f"not translated"
            )
            continue
        made.add(device)
        read.append((("vlans", "vlan"), entry["element"], _VLAN_TAKES))
        record = named.get(device)
        if record is None:
            record = CanonicalInterface(name=device)
            intent.interfaces.append(record)
            named[device] = record
        outer = outer_of.get(id(entry))
        if outer is not None:
            # A unit of two tags: on the port the outer device rides on.
            record.vlan_parent = outer["parent"]
            _read_the_device(
                record, entry, intent, _where(entry),
                _port_type_of(outer["parent"], laggs, bridges, devices),
                outer=outer["tag"],
            )
        else:
            record.vlan_parent = entry["parent"] or None
            _read_the_device(
                record, entry, intent, _where(entry),
                _port_type_of(entry["parent"], laggs, bridges, devices),
            )
        if entry["pcp"] not in ("", "0"):
            intent.dropped_tier3_sections.append(
                f"{_where(entry)}: <pcp> other than 0 -- the priority its "
                f"frames are sent with is not translated"
            )
    if left_out:
        intent.interfaces = [
            iface for iface in intent.interfaces if iface.name not in left_out
        ]
    return left_out


def _where(entry: dict[str, Any]) -> str:
    """How a row names the ``<vlan>`` of *entry*."""
    return f"<vlans><vlan> {entry['device'] or 'with no <vlanif>'}"


def _not_one_tag(
    entries: list[dict[str, Any]], children: dict[str, list[dict[str, Any]]],
    outer_of: dict[int, dict[str, Any]],
    laggs: set[str], bridges: set[str], devices: set[str],
) -> dict[int, str]:
    """Why each entry of *entries* that is not translated is not, by its
    ``id()``: its own tag is not one 802.1Q tag, or it rides on a device
    that is not one tag on a port or a LAGG (:func:`_parse_vlan_devices`).
    What rides on such an entry is the caller's to walk."""
    reasons: dict[int, str] = {}
    for entry in entries:
        proto = entry["proto"]
        if proto not in _VLAN_PROTOS:
            reasons[id(entry)] = (
                f"{_where(entry)}: <proto> is not 802.1q or 802.1ad -- not "
                f"one 802.1Q tag, so the VLAN device is not translated"
            )
        elif proto == "802.1ad" or (
            not proto and entry["device"] and entry["device"] in children
        ):
            reasons[id(entry)] = (
                f"{_where(entry)}: an 802.1ad (QinQ) tag -- not one 802.1Q "
                f"tag, so the VLAN device is not translated"
            )
        elif not 1 <= entry["tag"] <= 4094:
            reasons[id(entry)] = (
                f"{_where(entry)}: <tag> is not 1-4094 -- not an 802.1Q "
                f"tag, so the VLAN device is not translated"
            )
    # A device on a device is a unit of two tags where the one it rides
    # on is one tag on a port or a LAGG; on any other, it has no form.
    # Decided on the config's own <if> lines, so the order of the
    # <vlan> elements decides nothing.
    for entry in entries:
        outer = outer_of.get(id(entry))
        if outer is None or id(entry) in reasons or id(outer) in reasons:
            continue
        if outer["parent"] in devices or _port_type_of(
            outer["parent"], laggs, bridges, devices,
        ) is None:
            reasons[id(entry)] = (
                f"{_where(entry)}: rides on {outer['device']}, which is "
                f"not one 802.1Q tag on a port or a LAGG -- a third tag, "
                f"or a tag on a bridge's VLAN, so the VLAN device is not "
                f"translated"
            )
    return reasons


def _outer_devices(entries: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """The device each entry of *entries* rides on, where that is
    another ``<vlan>`` of the config (the first for its name), by the
    ``id()`` of the entry."""
    by_device: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if entry["device"]:
            by_device.setdefault(entry["device"], entry)
    return {
        id(entry): by_device[entry["parent"]]
        for entry in entries
        if entry["parent"] in by_device and by_device[entry["parent"]] is not entry
    }


def _read_the_device(
    record: CanonicalInterface, entry: dict[str, Any],
    intent: CanonicalIntent, where: str, port_type: str | None,
    outer: int | None = None,
) -> None:
    """Read the device of *entry* into *record*: a sub-interface of
    its parent where *port_type* is the parent's type, and otherwise a
    VLAN interface and a VLAN of its tag (:func:`_parse_vlan_devices`).

    Args:
        outer: The tag of the device *entry* rides on, where it is a
            unit of two tags (*port_type* is then the type of the port
            that device is on): the record's ``dot1q_vlan``, and the
            entry's own tag its ``dot1q_inner_vlan``.
    """
    if port_type is None:
        record.interface_type = "ianaift:l3ipvlan"
        intent.vlans.append(CanonicalVlan(
            id=entry["tag"], name=record.name, description=entry["descr"],
        ))
        return
    record.interface_type = port_type
    if outer is None:
        record.dot1q_vlan = entry["tag"]
    else:
        record.dot1q_vlan, record.dot1q_inner_vlan = outer, entry["tag"]
    if entry["descr"] and not record.description:
        record.description = entry["descr"]
    elif entry["descr"] and entry["descr"] != record.description:
        intent.dropped_tier3_sections.append(
            f"{where}: a <descr> of its own beside its zone's -- the "
            f"VLAN device's description is not translated"
        )


def _zone_network(iface: CanonicalInterface) -> str:
    """The subnet of a zone's own address, in CIDR form, or ``""``.

    The address is the zone's ``<ipaddr>``/``<subnet>``, the first
    IPv4 address of its record when the record is made.  A zone with
    no static address (``dhcp``, or none) has no subnet.
    """
    if not iface.ipv4_addresses:
        return ""
    first = iface.ipv4_addresses[0]
    try:
        return str(ipaddress.IPv4Network(
            f"{first.ip}/{first.prefix_length}", strict=False,
        ))
    except ValueError:
        return ""


def _parse_opnsense_dhcp_zone(
    zone_el: ET.Element,
    iface_alias_to_canonical: dict[str, str],
    zone_networks: dict[str, str],
) -> CanonicalDHCPPool | None:
    """Parse a single ``<dhcpd>/<zone>`` element into a CanonicalDHCPPool.

    OPNsense keys DHCP config by interface zone (wan/lan/optN), and a
    zone is not a port: ``<lan>`` is whichever device ``<interfaces>
    <lan><if>`` names.  The pool's ``interface`` is that device, the
    name the interface record itself has, so that the pool follows
    its port when the port is renamed.  Left as the zone's name, a
    Junos output bound its DHCP server to ``interface lan`` and this
    codec's own output wrote ``<dhcpd><lan>`` beside an
    ``<interfaces>`` that had no ``<lan>``.  A zone that
    ``<interfaces>`` does not have gives the pool no interface, and
    the caller leaves such a pool out of the tree and lists its zone.
    The caller hands in only a zone that has an ``<enable>``: OPNsense
    serves no other, and the caller leaves such a zone out and says
    so.

    The pool's ``network`` is the subnet of the zone's own address:
    a zone states no network of its own, and its DHCP server hands
    out addresses of the subnet its interface is on.  Left empty, a
    target that writes a pool's network wrote none, and an IOS-XE
    pool with no ``network`` line hands out nothing.  A zone with no
    static address gives the pool no network.

    Args:
        zone_el: One child of ``<dhcpd>``; its tag is the zone.
        iface_alias_to_canonical: Zone tag to the name of the
            interface record made for it, from ``<interfaces>``.
        zone_networks: Zone tag to the subnet of the zone's own
            address, in CIDR form, for each zone that has one.

    Returns:
        The pool, or ``None`` for a zone block that states nothing.
    """
    range_el = zone_el.find("range")
    start_ip = ""
    end_ip = ""
    if range_el is not None:
        from_el = range_el.find("from")
        to_el = range_el.find("to")
        start_ip = (from_el.text or "").strip() if from_el is not None else ""
        end_ip = (to_el.text or "").strip() if to_el is not None else ""

    gateway_el = zone_el.find("gateway")
    domain_el = zone_el.find("domain")

    gateway = (gateway_el.text or "").strip() if gateway_el is not None else ""
    # One server an element, as OPNsense writes them, or several to one
    # element separated by commas: every <dnsserver> is read.
    dns_servers: list[str] = []
    for dns_el in ticked(zone_el.findall("dnsserver")):
        if dns_el.text:
            dns_servers.extend(s.strip() for s in dns_el.text.split(",") if s.strip())
    domain = (domain_el.text or "").strip() if domain_el is not None else ""
    lease = lease_it_hands_out(zone_el)

    # If nothing useful was captured, skip (empty zone blocks exist
    # in upstream config.xml.sample as reserved-zone scaffolding).
    if not (start_ip or end_ip or gateway or dns_servers or domain):
        return None

    return CanonicalDHCPPool(
        interface=iface_alias_to_canonical.get(zone_el.tag, ""),
        network=zone_networks.get(zone_el.tag, ""),
        start_ip=start_ip,
        end_ip=end_ip,
        gateway=gateway,
        dns_servers=dns_servers,
        lease_time=lease,
        domain_name=domain,
    )


# ---------------------------------------------------------------------------
# <virtualip> / <vip> parse — CARP-mode VIPs into CanonicalVRRPGroup
# ---------------------------------------------------------------------------


def _parse_opnsense_vip(
    vip_el: ET.Element,
    iface_alias_to_canonical: dict[str, str],
) -> CanonicalVRRPGroup | None:
    """Parse one ``<vip>`` element into a :class:`CanonicalVRRPGroup`.

    Returns ``None`` for non-FHRP modes (``ipalias``, ``proxyarp``) and
    for malformed records (missing ``<vhid>`` or non-integer values).
    The caller is responsible for attaching the returned group to the
    correct :class:`CanonicalInterface` via the ``<interface>`` back-
    pointer + the alias map, and for every other mode: an IP alias is
    carried by :func:`_carry_alias`, and a mode no reader carries is
    a row (``_vip_mode_row``).

    advskew → priority normalisation (OPNsense CARP election bias):
        OPNsense's ``<advskew>`` is the *advertisement skew* used by
        BSD CARP — a LOWER advskew wins the master election (the
        protocol adds the skew to the advertisement interval, so
        lower skew = more frequent advertisements = win).  Canonical
        :attr:`CanonicalVRRPGroup.priority` follows the IETF VRRP
        convention where HIGHER priority wins.  We invert with
        ``priority = 254 - advskew`` so canonical higher-wins logic
        matches CARP lower-wins behaviour.  The constant ``254``
        keeps the result inside the canonical 1-254 range for the
        common advskew range (0..254).  Note: the mapping is
        intentionally lossy across vendors — VRRP priority values
        are advisory weights, not advertisement skews, so a CARP
        record migrated to a VRRP target preserves the *relative
        ordering* of HA pair members but not the exact election
        timing.  Cross-vendor matrix declares this as Lossy.
    """
    mode_el = vip_el.find("mode")
    if mode_el is None:
        return None
    mode = (mode_el.text or "").strip().lower()
    # OPNsense <virtualip> supports several <mode> values; only CARP
    # (and the rare pure-VRRP variant) maps to CanonicalVRRPGroup.
    # ipalias = additional IP on interface (no election): the caller's.
    # proxyarp = ARP responder for off-link hosts (no election).
    # other = an address the firewall routes; neither is carried.
    if mode not in ("carp", "vrrp"):
        return None
    vhid_el = vip_el.find("vhid")
    if vhid_el is None or not (vhid_el.text or "").strip():
        return None
    try:
        vhid = int(vhid_el.text.strip())
    except ValueError:
        return None
    if not (1 <= vhid <= 255):
        return None

    subnet = (vip_el.findtext("subnet") or "").strip()
    type_el = vip_el.find("type")
    vip_type = (type_el.text or "").strip().lower() if type_el is not None else "single"

    # advskew → priority (see docstring for the inversion rationale).
    advskew_text = (vip_el.findtext("advskew") or "0").strip()
    try:
        advskew = int(advskew_text) if advskew_text else 0
    except ValueError:
        advskew = 0
    priority = 254 - advskew
    # Clamp to canonical 1-254 range — advskew values outside 0..253
    # are unusual but real-world OPNsense XML files have been seen
    # with stray values (and the canonical Pydantic model would
    # reject anything outside the range with a validation error).
    if priority < 1:
        priority = 1
    elif priority > 254:
        priority = 254

    # advbase → advertisement_interval.  Defaults to 1 second
    # (the CARP default and the IETF VRRPv2 default).
    advbase_text = (vip_el.findtext("advbase") or "1").strip()
    try:
        advbase = int(advbase_text) if advbase_text else 1
    except ValueError:
        advbase = 1
    if advbase < 1:
        advbase = 1

    password = (vip_el.findtext("password") or "").strip()
    descr = (vip_el.findtext("descr") or "").strip()

    # Split IPv4 vs IPv6 virtual IPs by literal form.  OPNsense
    # uses a single <subnet> element regardless of family; the
    # presence of a colon (and absence of a dot) is a reliable
    # cheap dispatch.  type="network" carries the network address
    # of a CIDR block rather than a host IP — we surface it the
    # same way (it's still a valid IPv4 literal) but the caller's
    # cross-vendor renderer may want to inspect ``type`` directly;
    # for v1 we don't preserve the distinction (Note: this is an
    # edge case documented in the grammar doc).
    virtual_ips: list[str] = []
    virtual_ipv6s: list[str] = []
    if subnet:
        if ":" in subnet and "." not in subnet:
            virtual_ipv6s.append(subnet)
        else:
            virtual_ips.append(subnet)

    # Authentication — CARP carries a shared passphrase; VRRP mode
    # under <virtualip> doesn't (OPNsense lets you set one but
    # the protocol's authentication semantics differ).  Tag with
    # the family-specific scheme so cross-vendor render can route
    # appropriately (carp-key vs plain/md5 for VRRP targets).
    authentication = ""
    if password:
        if mode == "carp":
            authentication = f"carp-key:{password}"
        else:
            # VRRP mode under OPNsense's <virtualip> — surface as
            # plaintext (operator-supplied) for portability.
            authentication = f"plain:{password}"

    # <type>network</type> indicates the VIP is the network address
    # of a CIDR block rather than a single host IP.  Canonical
    # CanonicalVRRPGroup has no first-class field for this; the
    # address itself is preserved in virtual_ips so cross-vendor
    # renderers see the literal.  The single-vs-network distinction
    # is documented as an edge case in the grammar doc and surfaces
    # as Lossy in the cross-vendor matrix (type=network won't be
    # reconstructed on a non-OPNsense target).
    _ = vip_type  # surface in this scope for the docstring above
    description = descr

    return CanonicalVRRPGroup(
        group_id=vhid,
        mode=mode,
        virtual_ips=virtual_ips,
        virtual_ipv6s=virtual_ipv6s,
        priority=priority,
        advertisement_interval=advbase,
        authentication=authentication,
        description=description,
    )


# ---------------------------------------------------------------------------
# LAG proto map — parse direction (forward).  Render owns the inverse.
# ---------------------------------------------------------------------------

# OPNsense LAG proto values -> (CanonicalLAG.mode, balancing)
# (netcanon.migration._bonds).  ``failover`` sends and receives through
# one port and needs no aggregate on the peer; ``loadbalance`` and
# ``fec`` are "a static setup" that hashes, ``roundrobin`` takes
# turns over the ports and ``broadcast`` sends on all of them
# (lagg(4)).  ``none`` passes no traffic at all, and is read as a
# static aggregate that is shut (below).
_OPNSENSE_PROTO_TO_CANONICAL = {
    "lacp": ("active", "hash"),
    "failover": ("active-backup", "hash"),
    "fec": ("static", "hash"),
    "loadbalance": ("static", "hash"),
    "roundrobin": ("static", "round-robin"),
    "broadcast": ("static", "broadcast"),
    # Its LAG is also read as shut (``none`` passes no traffic).
    "none": ("static", "hash"),
}
