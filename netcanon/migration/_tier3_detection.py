"""
Tier-3 section detection — surface what the codecs deliberately drop.

The canonical model classifies firewall_rules / nat_rules / vpn /
routing_protocols as Tier-3 ("parse for display, never auto-render";
see ``netcanon/migration/canonical/intent.py`` Tier 3 docstring).
Codec parsers silently skip these stanzas because there's no canonical
surface to populate.

This module surfaces the silent drop honestly: each codec calls a
per-vendor detector (``detect_tier3_sections_<vendor>(raw)``) before
returning its parsed intent, populating
:attr:`CanonicalIntent.dropped_tier3_sections` with a list of
human-readable section labels.  The migrate page renders these as a
"Detected in source but not translated" banner so operators see what
was dropped.  (The detectors here are not the list's only writers:
a parser that reads something and does not translate it adds a row
itself -- the IOS-XE CLI and IOS XR parsers for a stanza a keyword
opens -- and its codec's ``parse()`` puts those rows after the
detector's.  The VyOS parser has no detector of text: it asks
:func:`vyos_section_row` of each node as it walks the tree (a ``set``
form converted to curly braces first), and puts its own rows after
those.  The Junos codec puts its parser's rows ahead of the
detector's.  Where a packet filter is in use has rows of its own, which
the CLI and Junos detectors add: :mod:`._filters_in_use`.  The OPNsense
parser calls its detector itself too, keeps
a detector's row only for a tag it did not meet where it looks, and
puts its own rows after.)

Public functions:
    * :func:`detect_tier3_sections_iosxe_cli` — IOS-XE / Arista CLI shape
    * :func:`detect_tier3_sections_junos` — Junos ``set`` form
    * :func:`detect_tier3_sections_fortios` — FortiOS ``config <path>`` shape
    * :func:`detect_tier3_sections_routeros` — RouterOS ``/path`` shape
    * :func:`detect_tier3_sections_opnsense` — OPNsense XML element list
    * :func:`detect_tier3_sections_iosxe_xml` — Cisco IOS-XE NETCONF / OpenConfig
      XML; currently a no-op (NETCONF input is rarely a vehicle for
      firewall / QoS / route-map config — those live in CLI), but
      retained for symmetry so the per-codec hook is structurally
      identical.
    * :func:`detect_tier3_sections_aoss`, ``_nxos``, ``_iosxr``,
      ``_aoscx`` and ``_dellos10`` — each its platform's CLI; :func:`is_an_iosxe_cli_section_line`,
      :func:`is_a_nxos_section_line`,
      :func:`is_an_iosxr_section_line`,
      :func:`is_an_aoss_section_line`,
      :func:`is_an_aoscx_section_line` and
      :func:`is_a_dellos10_section_line` ask one line what the
      IOS-XE, NX-OS, IOS XR, AOS-S, AOS-CX and OS10 detectors ask a
      text.
    * :func:`left_out_row` / :func:`left_out_rows` /
      :func:`is_left_out_row` — the row for a statement a parser
      read and left out on purpose (a Junos statement the source
      had deactivated, an IOS XR stanza held for an interface the
      router does not have), the rows for all of them (bounded,
      and one row for statements that read alike), and the test
      that tells such a row from a section header.
    * :func:`unread_top_level_rows` / :func:`command_label` — the
      rows for the lines in column 0 that no reader of a parser takes
      (the Arista EOS, Cisco NX-OS, Cisco IOS XR, Cisco IOS-XE CLI,
      Aruba AOS-S, Aruba AOS-CX and OS10 parsers ask every such
      line), each a command's words; :func:`no_command_row` /
      :func:`is_no_command_row` — the row that counts such lines that
      begin with no command the parser knows, and the test that tells
      it from the others; :func:`in_no_stanza_row` — the OS10
      parser's row for indented lines in no stanza, which
      :func:`is_no_command_row` knows as well.
    * :func:`unread_menu_rows` — the rows for the RouterOS menus that
      have lines and that no handler of its parser reads, each a
      menu's path, and the row that counts the lines in no menu
      (:func:`no_command_row` again).
    * :func:`unread_block_rows` — the rows for the FortiOS ``config``
      blocks at the top of a text that no reader of its parser takes,
      each ``config`` and the block's path, and the row that counts the
      statements in no block the parser knows (:func:`no_block_row`,
      which :func:`is_no_command_row` tells from the others too), and
      the one that counts the ``next`` and ``end`` lines that close
      nothing (:func:`closes_nothing_row`, which it knows as well).
    * :func:`unread_node_rows` — the rows for the VyOS configuration
      nodes in the top two levels of a text that no reader of its
      parser takes, each a node's path, and the row that counts the
      lines in no node the parser knows (:func:`no_node_row`, which
      :func:`is_no_command_row` knows as well);
      :func:`vyos_section_row` names the Tier-3 section a node is, by
      its place in the tree, and :func:`vyos_section_rows` puts such
      rows in order.
    * :func:`unread_level_rows` — the rows for the Junos statements
      that no reader of its parser takes, each ``set`` and the path of
      its hierarchy level, and the row that counts the lines in no
      hierarchy level the parser knows (:func:`no_level_row`, which
      :func:`is_no_command_row` knows as well);
      :func:`junos_section_row` asks one ``set`` line what
      :func:`detect_tier3_sections_junos` asks a text.
    * :func:`unread_element_rows` — the rows for the OPNsense elements
      at the top of the document, under ``<system>`` and under
      ``<OPNsense>``, that no reader of its parser takes, each
      :func:`opnsense_element_row`; :func:`opnsense_detector_tag`
      names the tag of a row :func:`detect_tier3_sections_opnsense`
      gives.

Each returns a list of section labels like::

    ["ip access-list extended OUTSIDE_IN",
     "ip nat inside source list 10",
     "crypto isakmp policy 10"]

A row shows a statement's path and never a value: a row is painted on
the migrate page and returned in every job's answer.  Where a pattern
takes a header's whole line, its label is cut after the first word
that names a secret (``crypto isakmp key <key> address <peer>`` is the
row ``crypto isakmp key ...``); ``tests/unit/migration/
test_a_row_holds_no_secret.py`` writes each grammar's secret lines
into every committed capture and looks for the secrets in every row.

Detection is best-effort heuristic on stanza headers — not a parse.
False positives are preferred to false negatives (the goal is
"operator sees something" not "operator sees an exact list").  The
output is OUTPUT-ONLY: it never feeds the renderer or any transform.
This is a notification surface, not a translator.

Every pattern here is applied to the whole source text, which is
whatever was pasted.  A pattern for an indented line begins
``^[^\\S\\n]`` — white space that is not a newline — never ``^\\s``:
``\\s`` crosses newlines, so from every line start it would walk the
whole run of blank lines it is in, and a run costs its square.
``tests/unit/test_untrusted_text_cost.py`` times each of them.  And
every white space in a pattern is ``[^\\S\\n]``, not only the first:
``^route-map\\s+\\S+`` made a row of a bare ``route-map`` line and the
first word of the line after it
(``tests/unit/migration/test_a_pattern_reads_one_line.py``).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence

from ._filters_in_use import filters_in_use_cli, filters_in_use_junos, names_a_filter_in_use
from .limits import ticked

# IOS-XE CLI / Arista EOS shape — patterns target only stanzas that
# the CLI parsers do NOT consume (firewall, QoS, route-maps, crypto).
# Stanzas that the parsers DO consume (`interface`, `vlan`, `router`,
# `snmp-server`, `ntp server`, `username`, `radius server`, etc.) are
# deliberately excluded so the banner doesn't lie about what was
# dropped.
_IOSXE_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^ip access-list (?:extended|standard)[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^ipv6 access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^access-list[^\S\n]+\d+[^\S\n]+(?:permit|deny)\b.*$", re.MULTILINE),
    # Where such a list is IN USE (`ip access-group BLOCK in` under an
    # interface, `access-class` under a line) is no pattern here: its row
    # names the place, which no pattern of one line knows
    # (`_filters_in_use`).
    re.compile(r"^ip nat[^\S\n]+(?:inside|outside|pool)\b.*$", re.MULTILINE),
    re.compile(r"^class-map\b.*$", re.MULTILINE),
    re.compile(r"^policy-map\b.*$", re.MULTILINE),
    re.compile(r"^route-map[^\S\n]+\S+", re.MULTILINE),
    # The whole line, cut after a word that names a secret
    # (`_shown_label`): `crypto isakmp key <key> address <peer>` holds
    # the pre-shared key, `crypto pki token <name> user-pin <pin>` a PIN.
    re.compile(r"^crypto (?:isakmp|ipsec|map|pki)\b.*$", re.MULTILINE),
    re.compile(r"^zone-pair security\b.*$", re.MULTILINE),
    # Arista MLAG.  Neither half has a canonical surface — there is no
    # MLAG/peer record on `CanonicalIntent` and no codec models one — so
    # before 2026-09-24 BOTH were dropped with no banner at all, which is
    # a silent loss rather than a declared one.
    #
    # `mlag configuration` is the column-0 peer block (domain-id,
    # peer-address, peer-link).  `mlag <N>` is the INDENTED per-bundle
    # marker that makes a Port-Channel dual-homed across the pair; without
    # it the same Port-Channel is local to one switch.  Same shape as the
    # a filter in use (`_filters_in_use`) and as `vlt-port-channel` in the Dell
    # set: the meaning-bearing line is indented, so the column-0 anchors
    # every other entry uses walked straight past it.
    #
    # The bundle id is kept in the label because it is the payload — an
    # operator told "MLAG existed" cannot act; one told WHICH
    # Port-Channels were dual-homed can.
    re.compile(r"^mlag configuration\b", re.MULTILINE),
    re.compile(r"^[^\S\n]+mlag[^\S\n]+\d+[^\S\n]*$", re.MULTILINE),
    # A Catalyst stack's own lines: `switch N provision <type>` (a
    # switch that is alone prints it too, as a stack of one) and
    # `switch N priority`; StackPower (`stack-power stack <name>`,
    # `stack-power switch N`); and StackWise Virtual
    # (`stackwise-virtual` with its `domain`, and `stackwise-virtual
    # link N` / `stackwise-virtual dual-active-detection` INDENTED
    # under the interfaces that carry the pair).  None has a canonical
    # surface: a stack is declared as the deployment of a model
    # family, which makes its port names right, and its own lines are
    # not written.  Until 2026-10 they were dropped with no row.  Kept
    # whole: the switch number and the type say which member was
    # provisioned as what, and an indented line keeps its link number,
    # as `mlag N` keeps its bundle.  No other grammar this table
    # serves has these lines.
    re.compile(r"^switch[ \t]+\d+[ \t]+(?:provision|priority)\b.*$", re.MULTILINE),
    re.compile(r"^stack-power\b.*$", re.MULTILINE),
    re.compile(r"^stackwise-virtual\b.*$", re.MULTILINE),
    re.compile(
        r"^[^\S\n]+stackwise-virtual[ \t]+(?:link[ \t]+\d+|dual-active-detection)\b",
        re.MULTILINE,
    ),
)

# Aruba AOS-S -- the set above (AOS-S has the Cisco-derived ACL
# grammar), and the contexts the parser reads nothing of: the stack's
# (`stacking`, a 2930M's or 3810M's backplane stack; `vsf`, a
# 2930F's or 5400R's fabric) and the out-of-band management port's
# (`oobm`, its addresses, a member's included).  Until 2026-10 they
# were dropped with no row.  The label is the context's word alone:
# a member's line under `stacking` or `vsf` carries the member's MAC
# address, and a row is painted on a page and returned to every
# client.  In any letter case, as the parser takes the header.  The
# word ends at white space or the end of the line, so a one-line form
# (`oobm ip address ...`) is taken by its word too, and a longer word
# that begins with one of these (`stacking-port`) is not, as `\b`
# would take it.
_AOSS_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^(?:stacking|vsf|oobm)(?!\S)", re.MULTILINE | re.IGNORECASE),
)

# FortiOS shape — `config <path>` headers for sections the FortiGate
# CLI codec does NOT consume.  Excludes `config system interface`,
# `config system dns`, etc. (parsed) and `config system global`
# (parsed for hostname / timezone).  These name a FAMILY of blocks
# (`config vpn ipsec` is every phase of it); the parser gives a row
# of its own to every other block at the top that no reader takes
# (`unread_block_rows`), and one these take is given these rows.
_FORTIOS_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^config firewall policy\b", re.MULTILINE),
    re.compile(r"^config firewall policy6\b", re.MULTILINE),
    re.compile(r"^config firewall vip\b", re.MULTILINE),
    re.compile(r"^config firewall vip6\b", re.MULTILINE),
    re.compile(r"^config firewall central-snat-map\b", re.MULTILINE),
    re.compile(r"^config firewall (?:address|addrgrp|service)\b", re.MULTILINE),
    re.compile(r"^config firewall shaper\b", re.MULTILINE),
    re.compile(r"^config vpn ipsec\b", re.MULTILINE),
    re.compile(r"^config vpn ssl\b", re.MULTILINE),
    re.compile(r"^config webfilter\b", re.MULTILINE),
    re.compile(r"^config antivirus\b", re.MULTILINE),
    re.compile(r"^config ips\b", re.MULTILINE),
    re.compile(r"^config dlp\b", re.MULTILINE),
    re.compile(r"^config application\b", re.MULTILINE),
    re.compile(r"^config router policy\b", re.MULTILINE),
    re.compile(r"^config router route-map\b", re.MULTILINE),
)

# Junos set-form shape — `set firewall ...`, `set security policies ...`,
# `set policy-options ...`, `set class-of-service ...`.  These name a
# FAMILY of statements; the parser gives a row of its own to every other
# hierarchy level that no reader takes (`unread_level_rows`: `set
# protocols bgp`, `set system services ssh`), and none to a statement one
# of these takes (`junos_section_row`) at the top of the text, where this
# detector finds it.
_JUNOS_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"^set firewall(?:[^\S\n]+family[^\S\n]+\S+)?[^\S\n]+filter[^\S\n]+\S+",
        re.MULTILINE,
    ),
    re.compile(
        r"^set security (?:policies|nat|ike|ipsec|zones|address-book|"
        r"flow|screen|alg|utm|application-tracking|forwarding-options)",
        re.MULTILINE,
    ),
    re.compile(r"^set policy-options policy-statement[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^set policy-options prefix-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^set policy-options community[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^set class-of-service\b", re.MULTILINE),
)

# RouterOS shape — `/ip firewall ...`, `/queue ...`, `/ip ipsec ...`.
# Excludes `/ip address`, `/ip route`, `/ip dns`, `/interface`, `/snmp`,
# `/system`, `/user` etc. which are parsed.
_ROUTEROS_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^/ip firewall (?:filter|nat|mangle|raw|address-list)", re.MULTILINE),
    re.compile(r"^/ipv6 firewall (?:filter|nat|mangle|address-list)", re.MULTILINE),
    re.compile(r"^/queue\b", re.MULTILINE),
    re.compile(r"^/ip ipsec\b", re.MULTILINE),
    re.compile(r"^/routing filter\b", re.MULTILINE),
    re.compile(r"^/routing bgp\b", re.MULTILINE),
    re.compile(r"^/routing ospf\b", re.MULTILINE),
)

# NX-OS shape — Cisco Nexus `show running-config` headers for sections
# the NX-OS codec does NOT consume (routing protocols, ACLs, route-maps,
# QoS class/policy-maps, crypto, AAA, SPAN, multicast).  Excludes
# `interface`, `vlan`, `vrf context`, `ip route`, `hostname`, `feature`
# (discarded / render-derived) which the parser handles.
_NXOS_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^router (?:bgp|ospf|eigrp|isis)\b.*$", re.MULTILINE),
    re.compile(r"^ip access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^ipv6 access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^mac access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^route-map[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^class-map\b.*$", re.MULTILINE),
    re.compile(r"^policy-map\b.*$", re.MULTILINE),
    re.compile(r"^crypto\b.*$", re.MULTILINE),
    re.compile(r"^aaa\b.*$", re.MULTILINE),
    re.compile(r"^monitor session[^\S\n]+\d+", re.MULTILINE),
    re.compile(r"^feature pim\b", re.MULTILINE),
    re.compile(r"^ip pim\b.*$", re.MULTILINE),
)

# IOS-XR shape — Cisco IOS-XR `show running-config` headers for the
# SP-routing / policy / L2VPN sections the codec does NOT consume.
# Excludes `interface`, `router static`, `vrf`, `hostname`, `domain name`
# (parsed or Phase-2) which the parser handles.
_IOSXR_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    # Routing protocols
    re.compile(r"^router bgp[^\S\n]+\d+", re.MULTILINE),
    re.compile(r"^router ospf(?:v3)?[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^router isis[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^router rip\b", re.MULTILINE),
    re.compile(r"^router pim\b", re.MULTILINE),
    # MPLS
    re.compile(r"^mpls ldp\b", re.MULTILINE),
    re.compile(r"^mpls traffic-eng\b", re.MULTILINE),
    re.compile(r"^mpls oam\b", re.MULTILINE),
    # Policy primitives (XR set-form DSL)
    re.compile(r"^route-policy[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^prefix-set[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^community-set[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^extcommunity-set[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^as-path-set[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^rd-set[^\S\n]+\S+", re.MULTILINE),
    # Filters
    re.compile(r"^ipv4 access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^ipv6 access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^class-map\b.*$", re.MULTILINE),
    re.compile(r"^policy-map\b.*$", re.MULTILINE),
    # L2VPN / EVPN
    re.compile(r"^l2vpn\b", re.MULTILINE),
    re.compile(r"^evpn\b", re.MULTILINE),
    re.compile(r"^bridge group[^\S\n]+\S+", re.MULTILINE),
    # Misc
    re.compile(r"^multicast-routing\b", re.MULTILINE),
    re.compile(r"^call-home\b", re.MULTILINE),
)

# Aruba AOS-CX shape — `show running-config` headers for the routing /
# ACL / QoS / policy sections the codec does NOT consume.  Excludes
# `interface`, `vlan`, `vrf`, `ip route`, `hostname` (parsed) and the
# deferred Tier-2 `evpn` / `vsx` / `interface vxlan` blocks (which have
# planned canonical surfaces, so flagging them as Tier-3 would mislead).
#
# `vsf` is a CX 6200's or 6300's stack (`vsf member N`, with the
# `type` and `link` lines indented under it, `vsf secondary-member`,
# `vsf split-detect`).  It has no canonical surface -- a stack is
# declared as the deployment of a model family, and its port names
# are made right; its own lines are not written -- so each line is a
# row, kept whole: the member number says which block was left out.
# The indented lines are under their header's row.
_AOSCX_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^router (?:bgp|ospf|ospfv3|rip|pim)\b.*$", re.MULTILINE),
    re.compile(r"^access-list (?:ip|ipv6|mac)[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^route-map[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^class (?:ip|ipv6|mac)[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^policy[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^vsf\b.*$", re.MULTILINE),
)

# VyOS: the nodes whose whole tree the codec does NOT consume (the
# routing protocols, NAT, firewall, policy, VPN), each named by its
# PLACE in the tree, never by a line's indentation or by its word
# alone.  Five are nodes at the top.  The routing protocols are nodes
# under ``protocols``, which VyOS has at the top and in a VRF (``set vrf
# name <name> protocols ...``, VyOS, "VRF").  The same word anywhere
# else is another node: ``qos policy`` is a traffic policy of ``qos``,
# ``redistribute bgp`` under ``protocols ospf`` a setting of OSPF, and
# ``nat-traversal`` a setting of ``vpn ipsec`` -- each is the parser's
# row for the node it is in (``unread_node_rows``), or in a node that
# has one.  Up to 0.8.2 a pattern took the word on a line at any depth,
# so ``qos policy`` was given the row of the top-level ``policy`` node,
# and ``redistribute bgp`` a row for a BGP the config did not run.  The
# parser walks the tree, which ends a node at its brace whatever the
# indentation, and asks ``vyos_section_row`` of each node.

#: The VyOS nodes at the top that are Tier 3 whole, in the order their
#: rows come (:func:`vyos_section_rows`).
VYOS_SECTIONS_AT_THE_TOP: tuple[str, ...] = ("nat", "nat66", "firewall", "policy", "vpn")

#: The VyOS routing protocols, each a node under ``protocols`` -- at the
#: top, or in a VRF -- in the order their rows come, after those above.
VYOS_SECTIONS_UNDER_PROTOCOLS: tuple[str, ...] = ("bgp", "ospf", "ospfv3", "rip", "isis")

#: The paths of the ``protocols`` nodes VyOS has: at the top, and in a
#: VRF (``vrf name <name> protocols``), as the first word of each node.
_VYOS_PROTOCOLS_PATHS: frozenset[tuple[str, ...]] = frozenset({
    ("protocols",), ("vrf", "name", "protocols"),
})

#: How deep a VyOS Tier-3 section can be: a protocol of a VRF, ``vrf
#: name <name> protocols <protocol>``.  A caller need not ask of a node
#: deeper than this.
VYOS_SECTION_DEPTH = 4

# OPNsense XML element shape (heuristic — substring presence check on
# top-level elements that the parser doesn't currently extract).  The
# OPNsense codec consumes ``<vlans>``, ``<interfaces>``, ``<dhcpd>``,
# ``<system>``, ``<staticroutes>``, etc.; everything below is dropped.
# The parser gives every other element it meets that no reader takes a
# row of its own (``unread_element_rows``), and where it meets one of
# these tags its own row stands for it (``opnsense_detector_tag``): a
# substring is no element, and ``<ipsec></ipsec>`` holds no IPsec.
_OPNSENSE_TIER3_HEADERS: tuple[str, ...] = (
    "<filter>",
    "<nat>",
    "<ipsec>",
    "<openvpn>",
    "<wireguard>",
    "<shaper>",
    "<load_balancer>",
    "<captiveportal>",
)


# Dell SmartFabric OS10 shape — `show running-configuration` headers for
# the sections the OS10 codec does NOT consume, each with a row of its
# own.  Excludes `interface`, `hostname`, `ip vrf`, `ip route` /
# `management route` (parsed).  These are not all there is: the OS10
# parser gives a row to each kind of line in column 0 that no reader
# takes and no pattern here names (`nve`, `virtual-network`, `ntp
# server` and the like; `dell_os10.parse._rows_for_what_no_reader_takes`).
# The capability matrix does not say those: it is asked of a field of
# the tree, and the parser puts nothing there.
#
# `interface breakout` is matched WITHOUT its port/profile tail on
# purpose: a 32-port switch carries 32 distinct breakout lines, and
# `_detect_regex` dedupes by label, so capturing the tail would flood the
# operator's dropped-sections banner with 32 near-identical entries
# instead of one.
_DELLOS10_TIER3_HEADERS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^router (?:bgp|ospf|ospfv3|isis|rip)\b.*$", re.MULTILINE),
    re.compile(r"^ip access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^ipv6 access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^mac access-list[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^route-map[^\S\n]+\S+", re.MULTILINE),
    # DCB / RoCE QoS — heavy in real Azure Local switch configs.
    re.compile(r"^class-map\b.*$", re.MULTILINE),
    re.compile(r"^policy-map\b.*$", re.MULTILINE),
    re.compile(r"^trust dot1p-map[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^qos-map[^\S\n]+\S+", re.MULTILINE),
    re.compile(r"^system qos\b", re.MULTILINE),
    # VLT (Dell's MLAG) — no canonical surface; present in 10 of 12
    # OS10 captures, so this banner fires on most real configs.
    re.compile(r"^vlt-domain[^\S\n]+\d+", re.MULTILINE),
    # The SECOND half of VLT, and the one that silently changes meaning.
    # `vlt-port-channel <N>` is what makes a bundle dual-homed ACROSS the
    # peer pair; without it the same `port-channel <N>` is local to one
    # chassis.  Nothing models it, so the bundle renders as an ordinary
    # single-chassis LAG — a semantic downgrade that looks like a clean
    # translation.  The `vlt-domain` pattern above does NOT cover it: this
    # line is INDENTED inside an `interface port-channel` stanza, and every
    # other entry here is anchored at column 0.  Measured 2026-09-24: 6 of
    # the 9 committed captures carry it and none was detected.
    #
    # Unlike `interface breakout` the tail is KEPT.  The bundle id is the
    # payload — an operator told "VLT existed" still cannot act; one told
    # WHICH port-channels were dual-homed can.  Cardinality is bounded by
    # the number of dual-homed bundles (1 per capture on the committed
    # corpus), not by port count, so this does not flood the banner.
    re.compile(r"^[^\S\n]*vlt-port-channel[^\S\n]+\d+", re.MULTILINE),
    re.compile(r"^interface breakout\b", re.MULTILINE),
    # `system-user linuxadmin` is the switch's underlying LINUX shell
    # account, not a NOS login, so the codec deliberately does not model it
    # as a local user (re-emitting it as `username` would convert a shell
    # account into a NOS operator).  Matched WITHOUT its tail so the
    # secret-bearing `password <hash>` never reaches the banner.
    re.compile(r"^system-user\b", re.MULTILINE),
    # The chassis-wide VRRP delay (`vrrp delay reload <s>`).  The
    # per-group canonical record is per-interface, so a SYSTEM-wide
    # setting has no canonical home and is permanently dropped —
    # surfaced here rather than silently discarded.  Matched without
    # the value so the label stays constant.  `vrrp version 2|3` is
    # held on each VRRP group (`vrrp_version`), and the OS10 parser
    # gives its row where no group holds it.
    re.compile(r"^vrrp[^\S\n]+delay\b", re.MULTILINE),
    re.compile(r"^telemetry\b", re.MULTILINE),
    re.compile(r"^support-assist\b", re.MULTILINE),
    re.compile(r"^aaa\b.*$", re.MULTILINE),
)


def detect_tier3_sections_iosxe_cli(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in IOS-XE / Arista CLI text.

    Args:
        raw: Source config as a single newline-joined string.

    Returns:
        Ordered list of unique stanza headers found.  Empty list when
        the input contains no Tier-3 stanzas.
    """
    return [*_detect_regex(raw, _IOSXE_TIER3_HEADERS), *filter_rows(filters_in_use_cli(raw))]


def detect_tier3_sections_aoss(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Aruba AOS-S CLI text: those
    :func:`detect_tier3_sections_iosxe_cli` detects, then AOS-S's own
    (``stacking``, ``vsf``, ``oobm``), each by its word."""
    return [
        *_detect_regex(raw, _IOSXE_TIER3_HEADERS + _AOSS_TIER3_HEADERS),
        *filter_rows(filters_in_use_cli(raw, flat=True)),
    ]


def detect_tier3_sections_fortios(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in FortiOS CLI text."""
    return _detect_regex(raw, _FORTIOS_TIER3_HEADERS)


def detect_tier3_sections_junos(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Junos set-form text.

    Every pattern begins ``set ``, so hierarchical text has to be
    handed over as the set-form the parser read it as
    (``juniper_junos.parse.read_intent`` returns that text): given the
    hierarchical text itself this found nothing, and a firewall's
    filters, NAT and policies were dropped with no row to say so.
    """
    return [*_detect_regex(raw, _JUNOS_TIER3_HEADERS), *filter_rows(filters_in_use_junos(raw))]


def junos_section_row(line: str) -> str:
    """The row :func:`detect_tier3_sections_junos` gives the one line
    *line* (``set security policies``, ``set firewall filter <name>``),
    or an empty string when none of its patterns takes the line: what
    the Junos parser asks of a statement no reader of it takes, which
    then has that row and no other."""
    for pattern in _JUNOS_TIER3_HEADERS:
        match = pattern.match(line)
        if match is not None:
            return _shown_label(match.group().strip())
    return ""


def unread_level_rows(
    labels: Iterable[str], *, in_no_level: int, first_in_no_level: int,
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the Junos statements
    that no reader of the parser takes (``juniper_junos.parse.read_intent``),
    each given as its *labels* row: ``set`` and the path of its
    hierarchy level down to the first word no reader takes (``set
    protocols bgp``, ``set system services ssh``), never the name or
    the value after it, and ``<name>`` for a VLAN's or a routing
    instance's within it (``set routing-instances <name> protocols
    bgp``), and under a path a reader takes a placeholder for each word
    an operator chose (``set interfaces <name> speed``,
    ``juniper_junos.unread_below``); or, for a statement one of the detector's
    patterns takes, that pattern's row (:func:`junos_section_row`) --
    what a group the config applies gives such a level, which the
    detector, reading the text, does not see under ``set groups``.
    And the row for the *in_no_level* lines the parser reads as in no
    hierarchy level it knows, the first of them line
    *first_in_no_level* of the text as it was given.

    One row a label however often it comes, each cut after a word that
    names a secret as every row is; past :data:`LEFT_OUT_ROWS_SHOWN`
    one counts the rest.  The lines in no level are counted in one row
    with nothing of their text (:func:`no_level_row`), which is no sign
    that the text was a config.
    """
    return _unread_rows(
        labels, _JUNOS_TIER3_HEADERS, "hierarchy levels", no_level_row,
        in_none=in_no_level, first_in_none=first_in_no_level,
    )


def detect_tier3_sections_nxos(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Cisco NX-OS CLI text."""
    return [*_detect_regex(raw, _NXOS_TIER3_HEADERS), *filter_rows(filters_in_use_cli(raw))]


def detect_tier3_sections_iosxr(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Cisco IOS-XR CLI text."""
    return [*_detect_regex(raw, _IOSXR_TIER3_HEADERS), *filter_rows(filters_in_use_cli(raw))]


def detect_tier3_sections_aoscx(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Aruba AOS-CX CLI text."""
    return [*_detect_regex(raw, _AOSCX_TIER3_HEADERS), *filter_rows(filters_in_use_cli(raw))]


def detect_tier3_sections_dellos10(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in Dell SmartFabric OS10 CLI text."""
    return [*_detect_regex(raw, _DELLOS10_TIER3_HEADERS), *filter_rows(filters_in_use_cli(raw))]


def no_command_row(count: int, first: int) -> str:
    """The row that counts the *count* lines in column 0 of a text
    that begin with no command its parser knows, the first of them
    line *first*.  It shows none of their text: such a line can be
    anything that was pasted.  And any text that is not a config gives
    it, so it is no sign that the text was one
    (:func:`is_no_command_row`)."""
    if count == 1:
        return (
            "a line in column 0 that begins with no command this parser "
            f"knows (line {first})"
        )
    return (
        f"{count} lines in column 0 that begin with no command this "
        f"parser knows (the first is line {first})"
    )


def no_block_row(count: int, first: int) -> str:
    """The row that counts the *count* statements of a FortiOS text
    that are in no ``config`` block its parser knows -- in no block at
    all, or in a block whose path begins with a word the parser does
    not know as the top of one -- the first of them beginning on line
    *first*.  :func:`no_command_row` for a text that is made of blocks,
    whose lines are indented: it shows none of their text either, and
    is no sign that the text was a config (:func:`is_no_command_row`)."""
    if count == 1:
        return f"a statement in no config block this parser knows (line {first})"
    return (
        f"{count} statements in no config block this parser knows "
        f"(the first is line {first})"
    )


def closes_nothing_row(count: int, first: int) -> str:
    """The row that counts the *count* ``next`` and ``end`` lines of a
    FortiOS text that close nothing -- a ``next`` with no entry open in
    the innermost block, an ``end`` with no block open -- the first of
    them line *first*.  The parser reads on past such a line as if it
    were not there; what FortiOS makes of one is not established, so it
    is said.  It shows nothing else of the text, and is no sign that the
    text was a config (:func:`is_no_command_row`)."""
    if count == 1:
        return f"a next or end line that closes nothing open (line {first})"
    return (
        f"{count} next or end lines that close nothing open "
        f"(the first is line {first})"
    )


def no_node_row(count: int, first: int) -> str:
    """The row that counts the *count* lines of a VyOS text that are in
    no configuration node its parser knows -- a line at the top that
    opens no node, or a line of a node whose word the parser does not
    know as the top of one -- the first of them line *first*.
    :func:`no_command_row` for a text made of nodes: it shows none of
    their text either, and is no sign that the text was a config
    (:func:`is_no_command_row`)."""
    if count == 1:
        return f"a line in no configuration node this parser knows (line {first})"
    return (
        f"{count} lines in no configuration node this parser knows "
        f"(the first is line {first})"
    )


def no_level_row(count: int, first: int) -> str:
    """The row that counts the *count* lines of a Junos text that are in
    no hierarchy level its parser knows -- a line that is no statement
    (no ``set``, ``deactivate`` or ``activate``), or a statement whose
    first word the parser does not know as a top-level statement -- the
    first of them line *first* of the text as it was given.
    :func:`no_command_row` for a text made of statements: it shows none
    of their text either, and is no sign that the text was a config
    (:func:`is_no_command_row`)."""
    if count == 1:
        return f"a line in no hierarchy level this parser knows (line {first})"
    return (
        f"{count} lines in no hierarchy level this parser knows "
        f"(the first is line {first})"
    )


#: How many runs of lines the row of :func:`in_no_stanza_row` names by
#: the number of their first line; it counts the rest.
IN_NO_STANZA_RUNS_SHOWN = 5


def in_no_stanza_row(count: int, runs: list[tuple[int, str]], more: int) -> str:
    """The row that counts the *count* indented lines of a text that are
    in no stanza its parser reads -- lines under a comment line in
    column 0, or before the first line in column 0 -- with the number
    of the first line of each of the first runs of them, and *more*
    runs past those.

    Whether the device runs such a line in the mode the lines above it
    opened is not established, so it is said and not read.  The row
    shows a run's first word only where the parser lists it as a word
    of its grammar (the caller passes ``""`` otherwise): any other word
    can be anything that was pasted.  Like :func:`no_command_row`, it
    is no sign that the text was a config (:func:`is_no_command_row`):
    any text with an indented line in such a place gives it.

    Args:
        count: How many lines, every run together.
        runs: ``(line, word)`` for the first line of each run shown, at
            most :data:`IN_NO_STANZA_RUNS_SHOWN`, in the order they
            come; *word* is ``""`` where the line's first word is not
            one the parser lists.
        more: How many runs are not shown.

    Returns:
        The row's words.
    """
    where = ", ".join(f"line {line} {word}" if word else f"line {line}" for line, word in runs)
    if more:
        where += f", and {more} more run{'s' if more > 1 else ''}"
    lines = "a line" if count == 1 else f"{count} lines"
    it = "it" if count == 1 else "them"
    return (
        f"{lines} indented under no stanza this parser reads ({where}): "
        f"whether the device runs {it} in the mode the lines above {it} "
        "opened is not established; not translated"
    )


#: The row :func:`in_no_stanza_row` makes, whole.  The repeat names the
#: runs after the first: one fewer than :data:`IN_NO_STANZA_RUNS_SHOWN`.
_IN_NO_STANZA_ROW = re.compile(
    r"(?:a line|[1-9][0-9]* lines) indented under no stanza this parser reads"
    r" \(line [1-9][0-9]*(?: [a-z][a-z0-9-]*)?"
    r"(?:, line [1-9][0-9]*(?: [a-z][a-z0-9-]*)?){0,4}"
    r"(?:, and [1-9][0-9]* more runs?)?\)"
    r": whether the device runs (?:it|them) in the mode the lines above (?:it|them)"
    r" opened is not established; not translated\Z"
)


_NO_COMMAND_ROW = re.compile(
    r"(?:(?:(?:a line|[1-9][0-9]* lines) in column 0 that begins? with no command"
    r"|(?:a statement|[1-9][0-9]* statements) in no config block"
    r"|(?:a line|[1-9][0-9]* lines) in no configuration node"
    r"|(?:a line|[1-9][0-9]* lines) in no hierarchy level)"
    r" this parser knows"
    r"|(?:a next or end line that closes|[1-9][0-9]* next or end lines that close)"
    r" nothing open)"
    r" \((?:the first is )?line [1-9][0-9]*\)\Z"
)


def is_no_command_row(label: str) -> bool:
    """Whether *label* is a row made by :func:`no_command_row`,
    :func:`no_block_row`, :func:`closes_nothing_row`,
    :func:`no_node_row`, :func:`no_level_row` or
    :func:`in_no_stanza_row`.

    A reader of ``dropped_tier3_sections`` that takes a row for a sign
    that the parser recognised something has to ask this, as it asks
    :func:`is_left_out_row`: ``lorem ipsum`` given to the OS10 parser
    is such a row and nothing else."""
    return bool(_NO_COMMAND_ROW.match(label) or _IN_NO_STANZA_ROW.match(label))


def is_a_dellos10_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_dellos10`
    takes the one line *line*, which then has a row of its own: what
    the OS10 parser asks of every line in column 0 it does not read
    (``dell_os10.parse._rows_for_what_no_reader_takes``), a quarter
    of the time a call of the detector for each line took."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _DELLOS10_TIER3_HEADERS
    )


def is_an_iosxe_cli_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_iosxe_cli`
    takes the one line *line*, which then has a row of its own: what
    the Arista EOS and Cisco IOS-XE CLI parsers ask of every line in
    column 0 they do not read
    (``arista_eos.parse._rows_for_what_no_reader_takes``,
    ``cisco_iosxe_cli.parse._rows_for_what_no_reader_takes``)."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _IOSXE_TIER3_HEADERS
    )


def is_a_nxos_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_nxos` takes the
    one line *line*, which then has a row of its own: what the Cisco
    NX-OS parser asks of every line in column 0 it does not read
    (``cisco_nxos.parse._rows_for_what_no_reader_takes``)."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _NXOS_TIER3_HEADERS
    )


def is_an_iosxr_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_iosxr` takes the
    one line *line*, which then has a row of its own: what the Cisco
    IOS XR parser asks of every line in column 0 it does not read
    (``cisco_iosxr.parse._rows_for_what_no_reader_takes``)."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _IOSXR_TIER3_HEADERS
    )


def is_an_aoss_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_aoss` takes the
    one line *line*, which then has a row of its own: what the Aruba
    AOS-S parser asks of every line in column 0 it reads nothing of
    (``aruba_aoss.parse._rows_for_what_no_reader_takes``)."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _IOSXE_TIER3_HEADERS + _AOSS_TIER3_HEADERS
    )


def is_an_aoscx_section_line(line: str) -> bool:
    """Whether a pattern of :func:`detect_tier3_sections_aoscx` takes the
    one line *line*, which then has a row of its own: what the Aruba
    AOS-CX parser asks of every line in column 0 it does not read
    (``aruba_aoscx.parse._rows_for_what_no_reader_takes``)."""
    return names_a_filter_in_use(line) or any(
        pattern.match(line) for pattern in _AOSCX_TIER3_HEADERS
    )


#: A word that says which command of a family a line is
#: (:func:`command_label`): no digit, dot or slash, which a value (an
#: address, a number, a time zone) has, and no longer than a command
#: word.
_A_SUB_COMMAND_RE = re.compile(r"[a-z][a-z-]{0,63}\Z")


def command_label(
    words: Sequence[str],
    command_words: frozenset[str],
    families: frozenset[str],
) -> str:
    """The row for a line in column 0 whose first words are *words*:
    its command word, and after a word of *families* the word that
    says which of its commands it is (``ntp server``, ``logging
    buffered``); after ``no``, the same of the command it takes back.
    Empty where the command word is not one of *command_words*.  Never
    a value: after any other command word the second word is often a
    name the operator chose, a word with a digit, dot or slash is no
    command's, and the row is cut after a word that names a secret, as
    every row is (:func:`_shown_label`).

    Args:
        words: The line's first words, as ``str.split`` gives them.
        command_words: The words the platform's configurations begin
            a line in column 0 with, in lower case.
        families: The words of *command_words* whose second word says
            which of their commands a line is.
    """
    shown: list[str] = []
    if words and words[0].lower() == "no":
        shown.append("no")
        words = words[1:]
    if not words or words[0].lower() not in command_words:
        return ""
    shown.append(words[0].lower())
    if (
        shown[-1] in families
        and len(words) > 1
        and _A_SUB_COMMAND_RE.match(words[1].lower())
    ):
        shown.append(words[1].lower())
    return _shown_label(" ".join(shown))


def unread_top_level_rows(
    raw: str,
    *,
    taken: Callable[[str], object],
    command_words: frozenset[str],
    families: frozenset[str],
    session_words: frozenset[str],
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the lines in column
    0 of *raw* that nothing translates.

    A line in column 0 is a statement of the top level, or the header
    of a stanza whose lines are under it.  One that begins with a
    letter, whose first word is not a word of a session
    (*session_words*: ``configure``, ``end``, ``write``) and that
    *taken* does not take -- a reader of the parser, a header that is a
    record or a row of its own, a line a Tier-3 pattern gives a row --
    is in no output, and a row says so.  It is a row of its command
    (:func:`command_label`), one for each kind of line, past
    :data:`LEFT_OUT_ROWS_SHOWN` of them one that counts the rest; a
    line that begins with a word the platform's configurations are not
    seen to begin with is counted in one row, with the number of the
    first such line and nothing of its text (:func:`no_command_row`),
    which is no sign that the text was a config.  A line that does not
    begin with a letter (a comment, a ``!``, an indented line) is not
    asked.

    Every line is asked, not a list of kinds: a list says nothing of a
    kind nobody put on it.  Not reached: a line of a stanza (indented)
    that the stanza's reader does not take.

    Args:
        raw: The text the readers are given, before any stanza is
            taken out of it, so that a line has the number it has in
            the text that was pasted.
        taken: Whether a reader takes the line, or it is said
            elsewhere.
        command_words: As :func:`command_label` takes them.
        families: As :func:`command_label` takes them.
        session_words: First words of a session, not of the
            configuration, in lower case.

    Returns:
        The rows, in the order their lines come; the row that counts
        lines with no known command word last.
    """
    rows: dict[str, None] = {}
    unknown = 0
    first_unknown = 0
    for number, line in enumerate(ticked(raw.splitlines()), start=1):
        if not line[:1].isalpha():
            continue
        words = line.split(None, 3)
        if words[0].lower() in session_words:
            continue
        if taken(line):
            continue
        label = command_label(words, command_words, families)
        if label:
            rows[label] = None
            continue
        unknown += 1
        first_unknown = first_unknown or number
    shown = list(rows)
    if len(shown) > LEFT_OUT_ROWS_SHOWN:
        unlisted = len(shown) - LEFT_OUT_ROWS_SHOWN
        shown[LEFT_OUT_ROWS_SHOWN:] = [
            f"({unlisted} more kinds of top-level command not read; not listed)"
        ]
    if unknown:
        shown.append(no_command_row(unknown, first_unknown))
    return shown


def vyos_section_row(path: Sequence[str]) -> str | None:
    """The Tier-3 row of the VyOS node whose path is *path*, or ``None``
    where that node is no Tier-3 section.

    Args:
        path: The node's place in the tree, as the first word of each
            node's header from the top down -- ``("nat",)``,
            ``("qos", "policy")``, ``("vrf", "name", "protocols",
            "bgp")`` -- never a name or a value.  A node no deeper than
            :data:`VYOS_SECTION_DEPTH` can be a section.

    Returns:
        The node's word, for a node of :data:`VYOS_SECTIONS_AT_THE_TOP`
        at the top or a node of :data:`VYOS_SECTIONS_UNDER_PROTOCOLS`
        directly under ``protocols`` (at the top, or in a VRF);
        ``None`` for every other node, whatever its word.  Such a node
        has this row and none of the parser's
        (:func:`unread_node_rows`).
    """
    if len(path) == 1:
        return path[0] if path[0] in VYOS_SECTIONS_AT_THE_TOP else None
    if (
        len(path) <= VYOS_SECTION_DEPTH
        and path[-1] in VYOS_SECTIONS_UNDER_PROTOCOLS
        and tuple(path[:-1]) in _VYOS_PROTOCOLS_PATHS
    ):
        return path[-1]
    return None


def vyos_section_rows(rows: Iterable[str]) -> list[str]:
    """Rows of :func:`vyos_section_row`, each once, in the order of
    :data:`VYOS_SECTIONS_AT_THE_TOP` and then
    :data:`VYOS_SECTIONS_UNDER_PROTOCOLS`: the order the rows came in
    when a pattern of each word was run over the text in turn."""
    order = {
        word: n
        for n, word in enumerate((*VYOS_SECTIONS_AT_THE_TOP, *VYOS_SECTIONS_UNDER_PROTOCOLS))
    }
    return sorted(dict.fromkeys(rows), key=order.__getitem__)


def unread_node_rows(
    paths: Iterable[Sequence[str]], *, in_no_node: int, first_in_no_node: int,
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the VyOS configuration
    nodes whose paths are *paths* -- each a node in the top two levels of
    the text (``service ssh``, ``system syslog``, ``interfaces bridge``,
    ``qos``) that no reader of the parser takes
    (``vyos.parse.parse_intent``), given as its words, never the name
    or the value after a word -- and for the *in_no_node* lines that the
    parser reads as in no node it knows, the first of them line
    *first_in_no_node*.

    One row a path, however often it comes, cut after a word that names
    a secret as every row is; past :data:`LEFT_OUT_ROWS_SHOWN` rows one
    counts the rest.  A node that is a Tier-3 section
    (:func:`vyos_section_row`) has that row, and is not given here.
    The other lines are counted in one row with nothing of their text
    (:func:`no_node_row`), which is no sign that the text was a
    config.  Not reached: a node or a setting inside a node a reader
    takes that the reader does not take -- but for ``service snmp v3``,
    whose nodes and settings no reader takes (a ``group``, a ``view``)
    are given here as paths of four words.
    """
    return _unread_rows(
        (" ".join(path) for path in paths), (), "configuration nodes", no_node_row,
        in_none=in_no_node, first_in_none=first_in_no_node,
    )


def detect_tier3_sections_routeros(raw: str) -> list[str]:
    """Detect Tier-3 stanza headers in RouterOS ``.rsc`` text."""
    return _detect_regex(raw, _ROUTEROS_TIER3_HEADERS)


def unread_menu_rows(
    menus: Iterable[str], *, in_no_menu: int, first_in_no_menu: int,
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the RouterOS menus
    *menus* -- each a menu that has lines and that no handler of the
    parser reads (``mikrotik_routeros.parse.parse_intent``) -- and for
    the *in_no_menu* lines that are in no menu, the first of them line
    *first_in_no_menu*.

    A menu is its path (``/ip service``, ``/interface wireguard``),
    one row however often it comes, cut after a word that names a
    secret as every row is (``/ppp secret``); one a pattern of
    :func:`detect_tier3_sections_routeros` takes is that pattern's row
    (``/queue``), which the detector gives too, from the text, and the
    codec keeps once -- so a menu written ``/ip/firewall/filter``,
    which no pattern of the text takes, has its row all the same.  Past
    :data:`LEFT_OUT_ROWS_SHOWN` rows one counts the rest.  The lines
    in no menu (before the first, or a line that begins with ``/`` and
    names none) are counted in one row with nothing of their text
    (:func:`no_command_row`), which is no sign that the text was a
    config.  Not reached: a line of a menu a handler reads that the
    handler does not take.
    """
    return _unread_rows(
        menus, _ROUTEROS_TIER3_HEADERS, "menus", no_command_row,
        in_none=in_no_menu, first_in_none=first_in_no_menu,
    )


def unread_block_rows(
    paths: Iterable[Sequence[str]], *, in_no_block: int, first_in_no_block: int,
    closing_nothing: int = 0, first_closing_nothing: int = 0,
) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the FortiOS ``config``
    blocks at the top of a text whose paths are *paths* -- each a block
    that no reader of the parser takes
    (``fortigate_cli.parse.parse_intent``), given as the words of its
    path up to the first that is no keyword (a quoted name) -- and for
    the *in_no_block* statements at the top that the parser reads as no
    block, the first of them line *first_in_no_block*.

    A block is ``config`` and its path (``config system zone``,
    ``config firewall address6``), one row however often it comes, cut
    after a word that names a secret as every row is; one a pattern of
    :func:`detect_tier3_sections_fortios` takes is that pattern's row
    (``config vpn ipsec``), which the detector gives too, from the
    text, and the codec keeps once.  Past :data:`LEFT_OUT_ROWS_SHOWN`
    rows one counts the rest.  The other statements (in no block, or in
    a block whose path begins with a word the parser does not know as
    the top of a path) are counted in one row with nothing of their
    text (:func:`no_block_row`), which is no sign that the text was a
    config.  Not reached: a block or a setting inside a block a reader
    takes that the reader does not take.  Last, the *closing_nothing*
    ``next`` and ``end`` lines that close nothing, the first of them
    line *first_closing_nothing*, are counted in a row of their own
    (:func:`closes_nothing_row`).
    """
    rows = _unread_rows(
        ("config " + " ".join(path) for path in paths),
        _FORTIOS_TIER3_HEADERS, "config blocks", no_block_row,
        in_none=in_no_block, first_in_none=first_in_no_block,
    )
    if closing_nothing:
        rows.append(closes_nothing_row(closing_nothing, first_closing_nothing))
    return rows


def _unread_rows(
    labels: Iterable[str],
    patterns: tuple[re.Pattern[str], ...],
    noun: str,
    counted: Callable[[int, int], str],
    *,
    in_none: int,
    first_in_none: int,
) -> list[str]:
    """The rows for the parts of a text that no reader takes, each one
    of *labels* (:func:`unread_menu_rows`, :func:`unread_block_rows`):
    a label one of the detector's *patterns* takes is that pattern's
    row, any other the label; each cut after a word that names a
    secret, as the detector cuts its own (:func:`_detect_regex`), so
    that a row the detector also gives is the same row; one row a
    label, and past :data:`LEFT_OUT_ROWS_SHOWN` one row that counts the
    rest (*noun* says what they are); then the row *counted* makes of
    the *in_none* lines or statements read as none of them, the first
    of them line *first_in_none*."""
    rows: dict[str, None] = {}
    for label in ticked(labels):
        named = ""
        for pattern in patterns:
            match = pattern.match(label)
            if match is not None:
                named = match.group().strip()
                break
        rows[_shown_label(named or label)] = None
    shown = list(rows)
    if len(shown) > LEFT_OUT_ROWS_SHOWN:
        unlisted = len(shown) - LEFT_OUT_ROWS_SHOWN
        shown[LEFT_OUT_ROWS_SHOWN:] = [f"({unlisted} more {noun} not read; not listed)"]
    if in_none:
        shown.append(counted(in_none, first_in_none))
    return shown


def detect_tier3_sections_opnsense(raw: str) -> list[str]:
    """Detect Tier-3 elements in OPNsense XML — heuristic substring match."""
    return [hdr for hdr in _OPNSENSE_TIER3_HEADERS if hdr in raw]


def opnsense_element_row(path: Sequence[str], *, holds: bool) -> str:
    """The row for the OPNsense element at *path* -- the tags from below
    the root, each written ``<tag>`` -- that no reader of the parser
    takes: the last tag ``<tag/>`` where the element holds no text and
    no element (*holds* false), as XML writes an element with nothing in
    it, so that a flag OPNsense reads by whether the element is there
    (``<system><ipv6allow/>``) is told from a section that holds
    settings (``<unbound>``).  Never a value."""
    *above, last = path
    return "".join(f"<{tag}>" for tag in above) + (f"<{last}>" if holds else f"<{last}/>")


def opnsense_detector_tag(row: str) -> str:
    """The tag of the detector's row *row* (``<filter>`` is ``filter``),
    or an empty string where *row* is none of
    :func:`detect_tier3_sections_opnsense`'s."""
    return row[1:-1] if row in _OPNSENSE_TIER3_HEADERS else ""


def unread_element_rows(labels: Iterable[str]) -> list[str]:
    """The rows of ``dropped_tier3_sections`` for the OPNsense elements
    that no reader of the parser takes (``opnsense.parse.parse_intent``),
    each given as its :func:`opnsense_element_row` -- an element at the
    top of the document, under ``<system>`` or under ``<OPNsense>``.
    The IOS-XE NETCONF parser gives its own the same way
    (``cisco_iosxe/not_read.py``).

    One row a label however often it comes; past
    :data:`LEFT_OUT_ROWS_SHOWN` one counts the rest.  There is no row
    that counts lines in none: a text whose root is not ``<opnsense>``
    is refused before any row is made.  The parser hands in, with these
    labels, a row for each child of an element a reader takes that the
    reader does not take (``_what_readers_skip``), so the two are
    bounded together.  Not reached: an element below such a child, which
    its child's row stands for.
    """
    # in_none is 0: the counting row is never made (see above).
    return _unread_rows(labels, (), "elements", no_command_row, in_none=0, first_in_none=0)


def detect_tier3_sections_iosxe_xml(raw: str) -> list[str]:
    """Detect Tier-3 elements in Cisco IOS-XE NETCONF / OpenConfig XML.

    A no-op, retained for parity so every codec's parse() goes through
    the same one-line hook.  What a NETCONF document states that the
    parser does not read is not this hook's to find: each element no
    reader takes is a row of its own
    (``netcanon/migration/codecs/cisco_iosxe/not_read.py``, through
    :func:`unread_element_rows`).

    Args:
        raw: Source XML as a single string.

    Returns:
        Empty list (no-op detector).
    """
    del raw  # unused; reserved for future extension
    return []


# ---------------------------------------------------------------------------
# Statements a parser read and left out
# ---------------------------------------------------------------------------

#: Kind of statement to what its row begins with and why it is there.
#: Such a row is in the list because the statement is not in the
#: output; it is not a section the parser has no model for, and it is
#: not something to apply by hand.  (A ``preconfigure`` stanza is,
#: where the target is to hold configuration for the same hardware,
#: and there alone: the migrate page gives that kind its own words.)
_LEFT_OUT: dict[str, tuple[str, str]] = {
    "inactive": ("inactive: ", "deactivated in the source; not translated"),
    "delete": ("delete: ", "marked for deletion in a load file; not translated"),
    "unapplied": (
        "unapplied: ",
        "a configuration group no apply-groups statement names, which the "
        "source applies nowhere; not translated",
    ),
    "preconfigure": (
        "preconfigure: ",
        "held for an interface the source does not have; not translated",
    ),
    "untagged": (
        "untagged: ",
        "states no 802.1Q tag, so the source passes no traffic on it; not translated",
    ),
    "disabled": (
        "disabled: ",
        "the source's DHCP server is not enabled, so it serves nothing; not translated",
    ),
    "incomplete": (
        "incomplete: ",
        "a DHCP pool with neither a network and a range nor a static binding, "
        "which the source's server discards; not translated",
    ),
    "disabled-route": (
        "disabled: ",
        "a route the source holds disabled, so it installs nothing; not translated",
    ),
    "disabled-address": (
        "disabled: ",
        "an address the source holds disabled, so no interface answers on "
        "it; not translated",
    ),
    "disabled-client": (
        "disabled: ",
        "a DHCP client the source holds disabled (before RouterOS 7, one "
        "whose line states no `disabled=` as well), so it asks for no "
        "address; not translated",
    ),
    "disabled-vrrp": (
        "disabled: ",
        "a VRRP instance the source holds disabled, so it backs up no "
        "address; not translated",
    ),
    "disabled-user": (
        "disabled: ",
        "an account the source holds disabled, so no one logs in with it; "
        "not translated",
    ),
    "disabled-user-part": (
        "disabled: ",
        "part of an account the source holds disabled; not translated",
    ),
    "disabled-radius": (
        "disabled: ",
        "a RADIUS server the source holds disabled, so it is asked nothing; "
        "not translated",
    ),
    "disabled-tacacs": (
        "disabled: ",
        "a TACACS+ server the source holds disabled, so it is asked nothing; "
        "not translated",
    ),
    "disabled-gateway": (
        "disabled: ",
        "a gateway the source holds disabled, so no route goes through it; "
        "not translated",
    ),
    "distance-255": (
        "disabled: ",
        "a route of administrative distance 255, which the source does not "
        "install; not translated",
    ),
    "disabled-subnet": (
        "disabled: ",
        "a subnet the source's DHCP server disables (a range outside it or "
        "over another, an address reserved twice, or a subnet over another), "
        "so it serves nothing; not translated",
    ),
    "unpolled": (
        "disabled: ",
        "a time server the source does not poll: its client is not enabled, "
        "not in unicast mode, or not the protocol the source's timesync "
        "selects; not translated",
    ),
    "shutdown": (
        "shutdown: ",
        "a VXLAN interface the source holds shut, so it carries none of "
        "its VNIs; not translated",
    ),
    "disabled-vxlan": (
        "disabled: ",
        "a VXLAN device the source holds disabled, so it carries none of "
        "its VNIs; not translated",
    ),
    "routing-gateway": (
        "disabled: ",
        "a default gateway, which a switch that routes (`ip routing`) does "
        "not use; not translated",
    ),
    "gateway-default": (
        "disabled: ",
        "a default route of a switch that does not route (no `ip routing`) "
        "and states a default gateway, the one default such a switch is "
        "documented to use (whether it uses this route as well is not "
        "established); not translated",
    ),
    "router-gateway": (
        "disabled: ",
        "a default gateway, which a device that routes does not use (`ip "
        "routing`, or a router that states neither `ip routing` nor `no ip "
        "routing`); not translated",
    ),
    "host-default": (
        "disabled: ",
        "a default route of a device that does not route (`no ip routing`, "
        "or a Catalyst stack member that states neither) and states a "
        "default gateway, the one default such a device is documented to "
        "use (whether it uses this route as well is not established); not "
        "translated",
    ),
    "unstated-gateway": (
        "disabled: ",
        "a default gateway beside a route to the default, of a config that "
        "states neither `ip routing` nor `no ip routing` and names no "
        "platform; the route is kept (whether the device uses the gateway "
        "is not established); not translated",
    ),
    "snmpv3-off": (
        "disabled: ",
        "an SNMPv3 user of a source that does not run SNMPv3 (no "
        "`snmpv3 enable`), so it answers no one as this user; not translated",
    ),
    "snmp-off": (
        "disabled: ",
        "a community, an SNMPv3 user or a trap host of a source whose "
        "SNMP agent is enabled on no VRF (no `snmp-server vrf`), so it "
        "answers no one and sends nothing; not translated",
    ),
    "snmp-disabled": (
        "disabled: ",
        "the settings of an SNMP service the source does not run: it is "
        "not enabled, so it answers no one; not translated",
    ),
    "snmp-replaced": (
        "disabled: ",
        "the settings of an SNMP service that is not the one the source "
        "runs, which is its os-net-snmp plugin; not translated",
    ),
    "vrrp-off": (
        "disabled: ",
        "a VRRP group of a source that does not run VRRP (no `router "
        "vrrp enable`), so it backs up no address; not translated",
    ),
    "vrrp-ipv4-off": (
        "disabled: ",
        "a VRRP group of a source that does not run VRRP for IPv4 (no "
        "`ipv4 enable` under `router vrrp`), so it backs up no address; "
        "not translated",
    ),
    "profile-off": (
        "disabled: ",
        "a profile that is not in force (no `state enabled`), which the "
        "source applies to no interface; not translated",
    ),
    "routed-port": (
        "disabled: ",
        "the switchport lines of a port that says `no switchport`: a routed "
        "port is in no VLAN, so the source does not act on them; not translated",
    ),
}

#: A word of a path that names a secret.  What follows it is the
#: secret (a community string, a hash, a key) or leads to it, and is
#: not shown.
_NAMES_A_SECRET = ("community", "password", "secret", "key", "psk", "authentication")


def shown_words(path: Sequence[str]) -> list[str]:
    """The words of a statement's path that may be shown to someone:
    all of them, or those up to and including the first that names
    a secret and has something after it (:data:`_NAMES_A_SECRET`).
    A statement is keyed by its secret often enough (``snmp
    community <string>``) or ends in one (``authentication
    encrypted-password <hash>``)."""
    shown = list(path)
    for at, word in enumerate(shown[:-1]):
        lowered = word.lower()
        if any(name in lowered for name in _NAMES_A_SECRET):
            del shown[at + 1:]
            break
    return shown


def left_out_row(kind: str, path: Sequence[str]) -> str:
    """The row for a statement a parser read and left out.

    The row names the statement and never a secret: a path is the
    words of the statement, and a statement is keyed by its secret
    often enough (``snmp community <string>``) or ends in one
    (``authentication encrypted-password <hash>``).  The words are
    cut after the first that names a secret and has something after
    it (:func:`shown_words`), and the cut is marked ``...``.

    Args:
        kind: ``"inactive"`` (deactivated in the source),
            ``"delete"`` (under a load file's ``delete:``),
            ``"unapplied"`` (a Junos configuration group that no
            ``apply-groups`` statement names; the path is ``groups
            <name>``) or
            ``"preconfigure"`` (an IOS XR ``interface preconfigure``
            stanza: configuration for an interface that is not there)
            or ``"untagged"`` (an IOS XR or EOS sub-interface that
            states no tag, which passes no traffic there), or
            ``"disabled"`` (an AOS-S ``dhcp-server`` statement of a
            server that is not enabled, a FortiOS DHCP server of
            ``status disable``, a RouterOS ``/ip dhcp-server`` of
            ``disabled=yes``, or an OPNsense ``<dhcpd>`` zone with no
            ``<enable>``) or ``"disabled-route"`` (a RouterOS
            ``/ip route`` of ``disabled=yes``, a VyOS ``next-hop``
            held ``disable``, a FortiOS ``config router static``
            or ``static6`` route of ``status disable``, or an OPNsense
            ``<staticroutes><route>`` whose ``<disabled>`` is set) or
            ``"disabled-address"`` (a RouterOS ``/ip address`` or
            ``/ipv6 address`` of ``disabled=yes``) or
            ``"disabled-radius"`` (a RouterOS ``/radius`` entry of
            ``disabled=yes``, or a VyOS ``system login radius server`` of
            ``disable``) or ``"disabled-tacacs"`` (the same of ``system
            login tacacs server``) or
            ``"disabled-client"`` (a RouterOS ``/ip dhcp-client`` of
            ``disabled=yes``, or of a release before 7 that states no
            ``disabled=``) or
            ``"disabled-vrrp"`` (a RouterOS ``/interface vrrp`` of
            ``disabled=yes``, with the addresses on it, an AOS-S
            ``vrrp vrid`` whose last ``enable`` or ``disable`` is
            ``disable``, an IOS-XE VRRPv3 family of a group under
            ``shutdown``, an AOS-CX VRRP family whose block does
            not say ``no shutdown``, an OS10 ``vrrp-group`` with a
            ``shutdown`` indented under it, or a FortiOS ``config
            vrrp`` or ``vrrp6`` entry of ``status disable``) or
            ``"disabled-user"`` (an OPNsense ``<system><user>`` whose
            ``<disabled>`` is set, a RouterOS ``/user`` of
            ``disabled=yes``, or a VyOS ``system login user`` held
            ``disable``; the path names no account) or
            ``"disabled-user-part"`` (an element of such an OPNsense
            ``<user>`` that is not carried with it: its ``<expires>``,
            or one no reader takes) or
            ``"disabled-gateway"`` (an OPNsense ``<gateway_item>``
            whose ``<disabled>`` is ``1``) or
            ``"distance-255"``
            (an IOS-XE ``ip route`` of administrative distance 255,
            which IOS does not install) or ``"incomplete"`` (an AOS-S
            DHCP pool the server discards) or ``"disabled-subnet"``
            (an EOS DHCP server's subnet that EOS disables) or
            ``"shutdown"`` (an AOS-CX ``interface vxlan`` that is
            down, with every VNI under it) or ``"disabled-vxlan"``
            (a VyOS ``interfaces vxlan`` device that states
            ``disable``, with its VNI or its map) or ``"unpolled"`` (an
            AOS-S SNTP or NTP server whose client the switch does
            not run) or ``"routing-gateway"`` (an AOS-S ``ip
            default-gateway`` of a switch that states ``ip
            routing``; the path names no address) or
            ``"gateway-default"`` (an AOS-S route to the default of
            a switch that states a default gateway and no ``ip
            routing``) or ``"router-gateway"``, ``"host-default"``
            and ``"unstated-gateway"`` (an IOS-XE ``ip
            default-gateway`` of a device that routes; a route to
            the default beside a gateway of a device that does not;
            and a gateway beside a route to the default of a config
            that does not say which; no path names an address) or
            ``"snmpv3-off"`` (an AOS-S SNMPv3 user of a
            switch with no ``snmpv3 enable``; the path names no
            user) or ``"snmp-off"`` (an AOS-CX community, SNMPv3
            user or trap host of a switch whose agent is enabled on
            no VRF; the path names none) or ``"snmp-disabled"`` (an
            OPNsense ``<snmpd>`` with no ``<enable>``, or the
            ``<netsnmp><general>`` of its plugin whose ``<enabled>``
            is not ``1``) or ``"snmp-replaced"`` (an OPNsense
            ``<snmpd>`` beside such a plugin that is enabled) or
            ``"vrrp-off"`` (an
            AOS-CX VRRP family of a
            switch with no ``router vrrp enable``) or
            ``"vrrp-ipv4-off"`` (an AOS-S VRRP group of a switch with
            no ``ipv4 enable`` under ``router vrrp``) or
            ``"profile-off"`` (an NX-OS ``port-profile`` that an
            interface inherits and that is not ``state enabled``; the
            path is ``port-profile <name>``) or
            ``"routed-port"`` (the switchport lines left on a port
            that says ``no switchport``, on IOS-XE, NX-OS, EOS and
            OS10; the path is ``interface <name> switchport``).
        path: The words of the statement's path, outermost first.

    Returns:
        ``"<kind>: <path> (<why it was left out>)"``.
    """
    shown = shown_words(path)
    words = [f'"{word}"' if not word or any(ch.isspace() for ch in word) else word for word in shown]
    if len(shown) < len(path):
        words.append("...")
    prefix, why = _LEFT_OUT[kind]
    return f"{prefix}{' '.join(words)} ({why})"


#: The most rows given for the statements a parser left out.  The
#: list is in every answer, and a row is longer than the statement
#: it names: eighty thousand deactivated leaves made an answer of
#: thirty-six megabytes to a request of one and a half.
LEFT_OUT_ROWS_SHOWN = 200


def left_out_rows(
    statements: Iterable[tuple[str, Sequence[str]]], rest: str = "inactive",
) -> list[str]:
    """The rows for the statements a parser read and left out.

    Statements whose rows read alike share one, which says how
    many it stands for: two deactivated NTP servers are both
    ``inactive: system ntp server``, the value of a leaf being
    left out of its row.  Past :data:`LEFT_OUT_ROWS_SHOWN` rows
    one last row counts the statements that are not listed.

    Args:
        statements: ``(kind, path)`` for each, in the order the
            rows are to have (see :func:`left_out_row`).
        rest: The kind whose prefix the last row begins with when
            it counts statements that are not listed.

    Returns:
        The rows, each one :func:`is_left_out_row` knows.
    """
    counts: dict[str, int] = {}
    for kind, path in statements:
        row = left_out_row(kind, path)
        counts[row] = counts.get(row, 0) + 1
    rows = [
        row if count == 1 else f"{row[:-1]}; {count} statements)"
        for row, count in counts.items()
    ]
    if len(rows) > LEFT_OUT_ROWS_SHOWN:
        unlisted = sum(list(counts.values())[LEFT_OUT_ROWS_SHOWN:])
        rows[LEFT_OUT_ROWS_SHOWN:] = [
            f"{_LEFT_OUT[rest][0]}... ({unlisted} more statements left out; not listed)"
        ]
    return rows


def is_left_out_row(label: str) -> bool:
    """Whether *label* is a row made by :func:`left_out_row`.

    A reader of ``dropped_tier3_sections`` that takes a row for a sign
    that the parser recognised something has to ask this first: a
    deactivated statement is named whether or not any handler would
    have read a line of it, and so is a stanza held for an interface
    that is not there.
    """
    return label.startswith(tuple(prefix for prefix, _why in _LEFT_OUT.values()))


#: What a row says where the parser took a feature for switched off
#: because no line of the text switches it on.
_LACKS_A_LINE = "because the text has no `"


def missing_line_said(rows: Iterable[str]) -> str:
    """The words of the first of *rows* that names a line the text lacks,
    without which the parser took a feature for switched off, or ``""``.

    A part of a config lacks such a line more often than the feature is
    off, so a job that translated nothing for it says it first: "most
    likely another vendor" would send the reader the wrong way.
    """
    prefix, _why = _LEFT_OUT["disabled"]
    for row in rows:
        if row.startswith(prefix) and _LACKS_A_LINE in row:
            return row.removeprefix(prefix).removesuffix("; not translated")
    return ""


#: What :func:`row_that_holds_the_job` ends a row with.
_HOLDS_THE_JOB = "; the job is partial for this"


def row_that_holds_the_job(row: str) -> str:
    """*row*, a row of ``dropped_tier3_sections`` a parser made, as one
    that holds the job ``partial``.

    For a row that says the output does not hold an interface's
    addresses as the source has them: they were left out, or are
    written where the source does not have them (in the global table,
    of an interface the source keeps in a VRF), or the port borrows one
    (``ip unnumbered``, :mod:`.codecs._unnumbered`).  And for one that says
    the source configures ports the output does not have, because the
    config does not say which they are (a Junos ``interface-range`` of
    ``ge-0/0/*``), or connects ports the output does not connect (a
    bridge, :mod:`.codecs._bridges`).  And for one that says a static
    route in force on the source, or one of its next hops, is not in
    the output: a route that is stated and not disabled, whether the
    tree has no form for it or its line is not read.  What decides is
    the place the route is dropped, never the words of the row.
    Nothing else says it
    where a program looks: the tree the parser made has no such address
    for the validation report to list, or has one it takes for the
    global table's.  Up to 0.8.2 a FortiOS interface of ``set vrf 5``
    was written without its addresses, with a row, in a job that said
    ``completed``.  And for one that says a filter is in use
    (:func:`filter_rows`), which no output holds.  A row that names a
    section nobody translates (a filter's own rules, a queue) holds no
    job, as before.

    The words end the row, so that nothing the row quotes from a config
    comes after them, and they tell its reader what it did."""
    return f"{row}{_HOLDS_THE_JOB}"


def filter_rows(rows: Iterable[str]) -> list[str]:
    """*rows* of :mod:`._filters_in_use`, each as one that holds the
    job: a filter the source has in force is in no output, so traffic it
    held back may pass and traffic it allowed may stop.  It holds the job
    whatever the target, one of the source's own platform among them."""
    return [row_that_holds_the_job(row) for row in rows]


def holds_the_job(label: str) -> bool:
    """Whether *label* is a row made by :func:`row_that_holds_the_job`."""
    return label.endswith(_HOLDS_THE_JOB)


def is_disabled_account_part_row(label: str) -> bool:
    """Whether *label* is a row of the kind ``"disabled-user-part"``:
    part of an account the source holds disabled that is not carried
    with it.  A target that leaves the account out has a row for the
    account, which stands for every part of it
    (``_disabled_accounts.without_disabled_accounts``)."""
    prefix, why = _LEFT_OUT["disabled-user-part"]
    return label.startswith(prefix) and f" ({why}" in label


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _detect_regex(
    raw: str, patterns: tuple[re.Pattern[str], ...]
) -> list[str]:
    """Run every pattern; dedupe matches preserving first-occurrence order.

    Args:
        raw: Source config text.
        patterns: Ordered tuple of compiled regexes; each match's
            ``group(0)`` is taken as the section label after stripping
            white space at its ends, and cut after a word that names
            a secret (:func:`_shown_label`).

    Returns:
        Ordered list of unique section labels.
    """
    seen: list[str] = []
    # Looked for in a set, kept in the list: where a pattern takes
    # the whole line, every distinct `class-map` or `policy-map` line
    # is a label, and looking through the list for each match cost
    # the square of their number.
    known: set[str] = set()
    for pattern in patterns:
        for match in ticked(pattern.finditer(raw)):
            label = _shown_label(match.group(0).strip())
            if label and label not in known:
                known.add(label)
                seen.append(label)
    return seen


#: A part of a word (cut at ``-`` and ``_``) that names a secret in a
#: line a detector took (:func:`_shown_label`).  By part, not by
#: substring: a header's own words hold these as substrings
#: (``keyring``, ``mapping``).  ``community`` and
#: ``authentication`` are not here, as they are in
#: :data:`_NAMES_A_SECRET`: in a detector's line they are words of a
#: path (a BGP community's name, ``set policy-options community
#: <name>``; ``aaa authentication login``), and no detector takes an
#: SNMP line, which every parser reads.
_REDACT_AFTER_PART = frozenset({
    "key", "password", "passwd", "passphrase", "secret", "psk", "psksecret", "pin",
})


def _redacts_what_follows(word: str) -> bool:
    """Whether a part of *word* is one of :data:`_REDACT_AFTER_PART`."""
    return any(part in _REDACT_AFTER_PART for part in word.lower().replace("_", "-").split("-"))


def _shown_label(label: str) -> str:
    """*label*, a line a detector took, as a row may show it: whole, or
    cut after the first word that names a secret
    (:func:`_redacts_what_follows`) and has something after it, the cut
    marked ``...``.

    A row is painted on the migrate page and returned in every job's
    answer, so it shows a statement's path and never a value.  A
    pattern that takes a header's whole line (``crypto ...``, ``aaa
    ...``, ``class-map ...``) takes what the line holds, and an IOS
    ``crypto isakmp key <key> address <peer>`` line holds the
    pre-shared key: its row was the key, in plain text or type 6, from
    every parser that uses such a pattern (IOS-XE CLI, EOS, AOS-S and
    NX-OS).  It is now ``crypto isakmp key ...``, and two such lines
    are one row.
    """
    words = label.split()
    for at, word in enumerate(words[:-1]):
        if _redacts_what_follows(word):
            return " ".join([*words[: at + 1], "..."])
    return label
