# Netcanon Capabilities + Known Limitations

Netcanon is a multi-vendor network device configuration translator
with two co-hosted concerns:

1. **Backup** — pull `running-config` (or vendor equivalent) from
   devices over SSH and store in
   `configs/<host>.<ext>`.
2. **Migration** — translate a stored backup from one vendor's native
   config grammar into another, via a shared canonical intent tree.

This document is the operator-facing source of truth for **what the
program does and does not do**.  Internal architecture lives in
[`../ARCHITECTURE.md`](../ARCHITECTURE.md); contributor rules live in
[`../AGENTS.md`](../AGENTS.md).  Per-codec live certification status
lives in [`../tests/fixtures/real/RESULTS.md`](../tests/fixtures/real/RESULTS.md).

---

## Supported vendors

The migration codecs listed below ship today, plus a `_mock` adapter
used in tests.  Backup-side device definitions are listed under
[`../netcanon/definitions/library/`](../netcanon/definitions/library/) (one YAML per vendor/OS family).

**Platform fit.**  The canonical model covers the shared network-function
layer.  On a switch or router that is most of the device's configuration;
on a firewall appliance it is a minority of it.  The policy table, NAT, VPN
and UTM profiles are Tier 3 and are out of scope **in either direction** —
when a firewall is the *source* they are detected and listed by name; when a
firewall is the *target*, nothing is emitted for them at all and the migrate
page raises a **scope advisory** saying so (see § Scope advisories below).
If your migration's centre of gravity is policy, Netcanon is the wrong tool —
see [`COMPARISON.md`](COMPARISON.md).

A codec's **primary device class** — the `Primary class` column below, and
the first entry in its `device_classes` — is the authoritative scope
declaration for that platform: `firewall`-primary codecs are translated at
the L2/L3 layer only.  The two-clause test for setting it lives in
[`hard-rules/primary-device-class.md`](hard-rules/primary-device-class.md), a Hard Rule of [`../AGENTS.md`](../AGENTS.md); the term is defined in
[`glossary.md`](glossary.md); the boundary is guarded by
[`../tests/unit/migration/test_scope_boundary.py`](../tests/unit/migration/test_scope_boundary.py).

| Codec | Vendor | Primary class | Wire format | Direction | Certainty |
|---|---|---|---|---|---|
| `cisco_iosxe_cli` | Cisco IOS-XE | router | `show running-config` text | bidirectional | certified |
| `cisco_iosxe`     | Cisco IOS-XE | router | NETCONF / OpenConfig XML  | bidirectional | best_effort (Phase 0.5 stub render) |
| `cisco_nxos`      | Cisco NX-OS  | switch | `show running-config` text | bidirectional | certified (all 4 phases — L1/L3 + L2 switchport/LAG + SNMP/users + HSRP + VRF RD/RT + per-VRF static + VXLAN-EVPN/L3VNI + IPv4 Distributed Anycast Gateway; round-trip-validated against a 6-config `batfish/lab-validation` corpus across 4 NX-OS 9.x scenarios; IPv6 anycast, plus a documented set of Tier-2/Tier-3 surfaces, remain unsupported — see the live matrix / §A) |
| `cisco_iosxr`     | Cisco IOS-XR | router | `show running-config` text | bidirectional | certified (all 4 phases — interfaces (4-segment) + VRF + RT + RD-from-`router bgp` + per-iface VRF + Bundle-Ether LAGs + local users + per-VRF static + dot1q→VLAN; SP-routing/route-policy/MPLS/IS-IS surfaced via the Tier-3 banner; round-trip-validated against a 10-config corpus from two sources — `batfish/lab-validation` + `ios-xr/xrd-tools` SR/SRv6/IS-IS) |
| `arista_eos`      | Arista EOS    | switch | EOS CLI text              | bidirectional | certified |
| `aruba_aoss`      | Aruba AOS-S   | switch | AOS-S CLI banner + positional port lists | bidirectional | certified |
| `aruba_aoscx`     | Aruba AOS-CX  | switch | `show running-config` text | bidirectional | certified (all 4 phases — hostname + interfaces (multi-token names `interface vlan 11` / `lag 1` / `1/1/1`; L3 + L2 switchport `no routing` / `vlan access` / `vlan trunk`) + VLANs (id/name/description + port projection) + LAGs (`interface lag` + `lacp mode`) + local users + SNMP (community / system-location / system-contact / v3 USM) + `active-gateway` anycast (VSX/EVPN distributed gateway) + top-level `vrf` with its `rd` and `route-target ... evpn` lines + static routes of the global table and of a VRF + VXLAN L2 VLAN↔VNI binding (`interface vxlan` / `vni` / `vlan`) and the L3 VNI of a VRF (`vni` / `routing` / `vrf`); round-trip-validated against a 4-config `aruba/aoscx-ansible-dcn-workflows` corpus (VXLAN leaves + active-gateway cores) on AOS-CX 10.04 / 10.13; per-VLAN L2VNI RD/RT + symmetric-IRB L3VNI + VSX + VRRP remain unsupported) |
| `juniper_junos`   | Juniper Junos | switch | `set`-form CLI            | bidirectional | certified |
| `fortigate_cli`   | Fortinet FortiGate | firewall | nested `config / edit / set / next / end` CLI | bidirectional | certified |
| `mikrotik_routeros` | MikroTik RouterOS | router | `/path` slash-prefixed CLI export | bidirectional | certified |
| `opnsense`        | OPNsense      | firewall | `config.xml`              | bidirectional | certified |
| `vyos`            | VyOS          | router | `config.boot` curly-brace **or** `set`-form text | bidirectional | certified (Phases 1-6 — `system host-name` + ethernet / loopback / dummy interfaces (address IPv4+IPv6 CIDR / `dhcp` / description / `disable` / mtu) + `vif` VLAN sub-interfaces (`ethN.<vid>`, and `bondN.<vid>` under a bond) + `protocols static` routes of the global table and of a VRF (`vrf name <X> protocols static`) + `system login` local users + `system`/`service` ntp servers (bare + 1.4 block form) + `bonding` LAGs (`mode 802.3ad` LACP + both member forms) + `service snmp` (v1/v2c community / location / contact + v3 USM users) + VRF (`vrf name` routing-instances + per-interface `vrf` binding) + `interfaces vxlan` netdevs (one VNI each — vni / source / mcast or remote / port); round-trip-validated against a 10-config real corpus from 4 sources spanning VyOS 1.3/1.4/1.5 (`cisagov/prescup-challenges` MIT IPv4/OSPF + IPv6/BGP, `zhouleyan/wcni-kind` Apache-2.0 VXLAN pair, `scottlaird/vyos-parser` + `rapid7/metasploit-framework` for `service snmp`); accepts BOTH the native curly-brace `config.boot` AND `set`-form input (`show configuration commands`, converted to curly-brace up front; the probe disambiguates VyOS set-form from the `set`-form `juniper_junos` codec); symmetric-IRB L3VNI remains a later phase) |
| `dell_os10`       | Dell SmartFabric OS10 | switch | `show running-configuration` text | bidirectional | best_effort (all 4 phases wired — hostname + interfaces (three-segment `ethernet1/1/1` naming + `ethernet1/1/10:1` breakout subports; L3 CIDR + `ip vrf forwarding` + L2 switchport/`channel-group`) + SVI-derived VLANs (OS10 has no top-level `vlan <id>` stanza) + `port-channel` LAGs + local users (real numeric `priv-lvl`) + SNMP v2c/v3 USM with the per-line `localized` marker + real VRRP + the management plane in its bare forms (`ip domain-name`, `ip name-server`, `ntp server`, `logging server`); validated against the real captures committed under `tests/fixtures/real/dell_os10/`, which all parse cleanly and round-trip canonical-stable, plus a committed synthetic kitchen sink and full mesh coverage.  `best_effort` rather than `certified` because no committed capture states its OS10 release; VXLAN/EVPN (`virtual-network`), VLT and QoS/DCB remain unsupported) |

Backup-side device-definition YAMLs ship for every codec family above
(plus per-OS-version overlays).  Cisco and Aruba each span two NOSes with
separate definitions — `Cisco` (IOS-XE) + `CiscoNXOS` + `CiscoIOSXR`, and
`Aruba` (AOS-S) + `ArubaCX` (AOS-CX) — keyed distinctly because `type_key`
must be unique.  **`CiscoNXOS`, `CiscoIOSXR`, and `ArubaCX` are
provisional**: their backup wiring is verified in code and against sample
`show version` output, but has not yet been run against a live device —
the `/definitions` Notes column flags each with a "NOT YET VALIDATED"
warning.  (`VyOS` was provisional too until it was live-validated against a
real VyOS rolling instance — backup run end-to-end — and graduated.)  See
[`../netcanon/definitions/library/README.md`](../netcanon/definitions/library/README.md) for the
authoring guide and the live `/definitions` page in the running app
for the per-vendor inventory.  RESULTS.md is the source of truth for
current certification — this table summarises but does not gate.

> **Certified ≠ deploy-ready.**  The `certainty` label rates *round-trip
> fidelity* (how reliably a config survives parse → render), not deploy
> automation.  Netcanon has no deploy path today — rendered output is for
> manual review and apply; the deploy endpoints remain on the roadmap.

---

## Translation tiers

The canonical intent model classifies every field by semantic
stability across vendors.  This drives both the validation report and
the UI's notification banners.

### Tier 1 — auto-translatable (cross-vendor stable)

Modelled and wired across the shipped bidirectional codecs.  Most leaves
round-trip cleanly on every codec; a few carry documented per-codec
exceptions (e.g. `tunnel_type` is **lossy** on FortiGate — FortiOS expresses
tunnels in separate top-level sections, not as an encap discriminator on a
tunnel interface; `mtu` is unsupported on Aruba AOS-S, which has no per-port
MTU concept).  The per-codec tables under
[§A](#a-capability-matrix-unsupported--lossy-panels) are the source of
truth for which leaves are lossy/unsupported on which codec; this list
names the canonical surface, not a blanket guarantee.

* `hostname`, `domain`
* `interfaces` — `name`, `description`, `enabled`, IPv4 + IPv6
  addresses, `vrf` binding, `kind` (physical / mgmt / loopback /
  uplink), `mtu`, `ip_mtu` (an IP MTU apart from the MTU), `ipv6_mtu`
  (an IPv6 MTU apart from it), `lag_member_of`,
  `dhcp_client_v6` (IPv6 DHCPv6 /
  SLAAC mode discriminator), `tunnel_type` (GRE / EoIP / IPIP /
  IPSEC / VXLAN encap discriminator)
* `vlans` — `id`, `name`, `tagged_ports`, `untagged_ports`, SVI L3
  (via VLAN-centric projection)
* `static_routes` — `destination`, `gateway`, `interface`, `metric`,
  `description`; plus per-VRF `vrf` discriminator (v0.2.0 Wave A —
  see Tier 2 ship-before-wire note below)
* `dns_servers`, `ntp_servers` — wired on most codecs (the two Cisco
  SP/DC codecs cisco_nxos and cisco_iosxr, which historically render-
  dropped the management plane, now wire it — promotions #4/#13); plus
  `syslog_servers` and `timezone`, which are wired on only a **subset**
  of codecs: `timezone` on juniper_junos, vyos, opnsense,
  mikrotik_routeros, fortigate_cli, arista_eos, dell_os10, aruba_aoscx,
  cisco_iosxr, cisco_iosxe_cli, cisco_iosxe, cisco_nxos and aruba_aoss
  (below);
  `syslog_servers` on
  juniper_junos, cisco_iosxe_cli, arista_eos (`logging host <ip>`,
  promotions #1/#11), cisco_nxos (`logging server <ip>`, #4),
  cisco_iosxr (bare `logging <ip>`, #13), dell_os10 (bare
  `logging server <host>`) and aruba_aoss (bare `logging <ip>`).
  These are
  Tier-1 by data shape but NOT yet a cross-vendor guarantee — the §A
  per-codec panels are authoritative.  An unwired field is dropped on
  parse and surfaces the cross-vendor banner where the codec declares it
  unsupported; for `syslog_servers` and `timezone` every codec declares
  the path (each supported on the codecs above and unsupported on the
  rest), so those drops are always bannered, never silent.  A server is an
  address with no VRF: one the source reaches in another VRF (a
  management VRF's, usually) is left out and said in a row (§ on
  the rows, `... server(s) reached in a VRF other than the global
  table ...`), never written in the target's global table.
* `timezone` — a name of the tz database (`Europe/Berlin`,
  `Etc/GMT+5`, `UTC`), read by its shape rather than looked up
  (`netcanon/migration/_time_zones.py`), and written in each target's
  grammar: Junos `set system time-zone` (an `Etc/GMT±N` as Junos's own
  `GMT±N`, the same POSIX sign), VyOS `system time-zone`, OPNsense
  `<system><timezone>` (UTC as `Etc/UTC`, its default), RouterOS
  `/system clock` `time-zone-name=` (beside `time-zone-autodetect=no`,
  so that the router keeps it), FortiOS `set timezone "<name>"` in
  `config system global` (the form FortiOS takes from 7.4.2), EOS
  `clock timezone <name>`, AOS-CX `clock timezone <name>` in lower
  case (as its committed inputs print it, and read back in the
  database's case), IOS XR `clock timezone <label> <name>` (the form
  of IOS XR 7.x, under a label of the renderer's own), OS10 `clock
  timezone standard-timezone
  <name>` (a fixed offset, UTC included, as `clock timezone <label>
  <hours> <minutes>`, which OS10 reads back as the same offset), and
  IOS-XE and NX-OS `clock timezone <label> <hours> <minutes>` (over
  NETCONF, the same in IOS-XE's native `<clock><timezone>`) and
  AOS-S `time timezone <minutes>` for UTC and a fixed offset only —
  they take an offset and a summer-time rule, not a name, so any
  other name is a comment line (an XML comment over NETCONF) that
  holds the job (§ C).  UTC
  under any of its names is one zone.  A zone stated in a form that is
  not a name of the database — a Junos abbreviation, a FortiOS index
  (before 7.4.2), RouterOS `manual` — is a row (§B) and no zone; an
  OS10 offset is the database's fixed zone of that offset where there
  is one (`EST -5 0` is `Etc/GMT+5`), and a row where there is none
  (`IST 5 30`); an IOS-XE, IOS XR, NX-OS or AOS-S offset likewise, and a row
  as well where the config states `clock summer-time` (on AOS-S,
  `time daylight-time-rule`) beside it.  A
  config that states no zone states none in the output, and the
  target keeps its own (a known limitation).
* `interfaces[].vrrp_groups` (v0.2.0 Wave B — classic FHRP
  redundancy, mode discriminator `vrrp` / `hsrp` / `carp`) — wired
  across the bidirectional codecs, most of which write one protocol
  (most IETF VRRP, OPNsense CARP; IOS-XE CLI and NX-OS write VRRP
  and HSRP): a group of another protocol is not written as that
  protocol, and the job says so (§A).  See
  [`v0.2.0-planning/01-vrrp-canonical/`](v0.2.0-planning/01-vrrp-canonical/)
  for the design rationale and the
  [Cross-vendor L3-redundancy grammar reference](#cross-vendor-l3-redundancy-grammar-reference)
  section below for the per-vendor mapping table.

### Tier 2 — translatable with caveats

Modelled and wired across most codecs; cross-vendor mappings can be
lossy where vendors disagree on representation.

* `snmp` — communities, contact, location, trap-host, plus SNMPv3
  USM users (auth/priv/group/engine — see per-codec notes below).
  The tree holds every v1/v2c community of the source, in its
  order, each with whether it may write (read-only where the line
  states no access, on every platform but OS10, which requires the
  word).  A community the source restricts -- to an ACL, a MIB
  view, a list of clients or addresses, a custom group -- is LEFT
  OUT and a row counts it: the tree has no form for the
  restriction, and written without it the community would answer
  more hosts or more objects.  So is a community the source holds
  disabled (FortiOS `status disable`, RouterOS `disabled=yes`).
  The one restriction the tree holds is a list of networks a
  community is answered from (`clients`): a FortiOS community answers
  queries only from the hosts its record lists, a RouterOS one only
  from the network its `addresses` states, a VyOS one only from
  its `network` and `client` entries, and a Junos one whose `clients`
  close with an entry that restricts every other host (`default`,
  `0/0` or `0.0.0.0/0`) only from the entries that grant.  FortiOS
  reads and writes a list of IPv4 networks, RouterOS a list of one
  IPv4 network, VyOS a list of any length, IPv6 included, and Junos
  any list, IPv6 included, closed by `default restrict` (which also
  says "no host"); every other target has no form for a list
  yet, so such a community is left out there and the job says so and
  is `partial` (`/snmp/community/clients` is unsupported).  Each target
  that writes a list leaves out the shapes it has no form for:
  RouterOS a list of several networks or of none, and an IPv6 network
  (`/snmp/community/clients/more-than-one`,
  `/snmp/community/clients/none`, `/snmp/community/clients/ipv6`);
  FortiOS an IPv6 network; VyOS a list of none.  A RouterOS community
  with several networks or an IPv6 one in `addresses` is still left
  out at the parse, with a row, and so is a VyOS community with a
  `client` and no `network`, which from VyOS 1.4 answers every host,
  and a Junos community whose `clients` grant and close with no entry
  that restricts every other host, or restrict a narrower network:
  what such a list does to a host it does not name is not stated.
  VyOS writes a host as a `network` of one address for the same
  reason.  A FortiOS record with no host entry is a community
  no host may query.  Onto FortiOS, a community the source lets any
  host query is written with the whole address space as a `query`
  entry.  FortiOS has no write access for a community, so a read-write
  community is written read-only there (`/snmp/community/read-write`
  is lossy); OPNsense's SNMP plugin takes one read community, so it
  writes the first, read-only, and a `review:` comment for the
  rest (`/snmp/community/more-than-one` is unsupported).  A trap
  host is sent the community its source sends it: the one named on
  its host line, a Junos trap group's name, the `community` of a
  VyOS `trap-target`, the FortiOS community record that lists it,
  or RouterOS's `trap-community` -- and the first where the source
  names none for it.  EOS, NX-OS, OS10, AOS-S, Junos and VyOS write
  each host its own, a community the device does not state
  included (a trap community only).  A target that cannot is a
  `review:` line for the host, and the job is `partial`: RouterOS
  and OPNsense have one community for every trap host
  (`/snmp/trap-host/community` is lossy), a VyOS trap target holds
  one community for its address, and on IOS-XE CLI, FortiOS and
  RouterOS a community the device does not state would be made one
  it answers queries with (`/snmp/trap-host/trap-only-community` is
  lossy).  An address the source sends two communities is a host
  each on AOS-S (as HPE documents), FortiOS and Junos; IOS-XE CLI
  writes it once, with the first, since a later host line for the
  same host overwrites the earlier (Cisco, `snmp-server host`), and
  each other host is a `review:` line (`partial`); and on EOS,
  NX-OS and OS10, where no vendor page found says whether a second
  host line for one address adds a receiver or replaces the first,
  both lines are written, the second under a `review:` line that
  asks for a check on the device and does not hold the job.  A host with
  no community -- every host of a source whose every community is
  left out -- is a `review:` line on every target whose host line
  takes one (none is invented; the job is `partial` and says each
  host).  AOS-CX writes each host its own community too, and a
  second host line for one address under a `review:` line that
  asks for a check, as on EOS.  A trap host sent SNMPv3 notifications holds the user it
  is sent them as and the level (`noauth`, `auth` or `priv`), and
  no community.  EOS, IOS-XE CLI, NX-OS and OS10 read and write its
  host line (`... version 3 priv <user>`), and write it only beside
  a user of that name in the output: a host whose user is absent,
  or refused with its keys, is a `review:` line, and the job is
  `partial`.  Junos reads and writes it as the statements it sends
  one through (a target address, its parameters, a notify entry and
  a notify view in the VACM access of the user's group), on the same
  terms.  VyOS reads and writes it as a `v3 trap-target` of `type
  trap` that holds its user's keys, for a host at `priv` only (a trap
  target is sent with both keys), on the same terms; a trap target
  that states anything else is a row.  FortiOS reads and writes it
  as an IPv4 address of its user's `notify-hosts`, for a host at the
  user's own level (FortiOS sends a user's notifications at that
  level), on the same terms; a host of a user that sends no traps on
  port 162, and an IPv6 host, are a row.  RouterOS reads and writes
  it as a `trap-target` under `trap-version=3`, sent as the record
  `trap-community` names, where that record is an SNMPv3 user: as a
  target only where every trap host of the tree is one of a single
  user, at that user's own level (RouterOS sends every trap target
  one version, as one record), on the same terms.  AOS-S reads and
  writes it as the three lines it sends one through (a `snmpv3
  notify` entry whose tag selects the host, a `snmpv3 targetaddress`
  and the `snmpv3 params` it names), at an IPv4 address and a level
  the user's protocols reach, on the same terms; a target address no
  notify entry selects, or whose parameters are not read, is counted
  in a row.  AOS-CX reads and writes it as `snmp-server host
  <address> trap version v3 user <user>`, which states no level (the
  switch sends at the level of the user's keys), so only beside a
  user the output writes at the host's level, on the same terms.
  OPNsense writes such a host as a `review:` line
  (`/snmp/trap-host/v3-user` is unsupported there), IOS XR writes it
  as a comment line (no SNMPv3 user is written there), and IOS-XE
  NETCONF as an XML comment (no SNMPv3 user is written there
  either).  A rename
  of the user takes its hosts with it, and a user dropped drops
  them, with a warning.  A `version 3` host line with no level is
  not read (a row), nor are RouterOS's trap hosts under
  `trap-version=3` whose `trap-community` is no SNMPv3 user (a row
  that counts them).  Nor is a host line that sends a host's
  notifications in a VRF other than the global table, or to a UDP
  port other than 162 (IOS-XE and OS10 `vrf <name>`, any name; EOS
  `vrf <name>` and NX-OS `use-vrf <name>` other than `default`;
  NX-OS `filter-vrf`; `udp-port <n>`): the tree holds no host's VRF
  or port, and every output writes a host in the global table, to
  port 162.  On NX-OS, which prints `use-vrf` and `filter-vrf` on
  lines of their own, the host's other lines are not read either.
  Up to 0.8.2 such a host was read as one in the global table.  A
  host sent v1/v2c informs, which the host acknowledges and the
  device sends again until it does, is read as one (IOS-XE, NX-OS,
  EOS, IOS XR and OS10 `informs`, AOS-CX `inform version v2c`, AOS-S
  a host line that ends `inform`, IOS-XE NETCONF `<informs/>`) and
  written as one by IOS-XE, NX-OS, EOS, IOS XR, OS10, AOS-CX and
  AOS-S (`/snmp/trap-host/inform`); onto Junos, VyOS, FortiOS,
  RouterOS, OPNsense and IOS-XE over NETCONF it is a `review:` line
  naming `informs`, no host, and the job is `partial`.  An SNMPv3
  inform is not read, since it is sent as a user of the receiver's
  engine, which the tree does not hold (`informs version 3`, AOS-CX
  `inform version v3`, an AOS-S `snmpv3 notify` entry of `type
  inform`, a Junos notify entry of `type inform`, a VyOS v3 trap
  target that states no `type trap`, its default being `inform`),
  nor an AOS-S inform line that states `retries` or `timeout`: a row
  says each (up to 0.8.2 every parser but the Junos and VyOS ones
  read an inform host as a trap host).  Nor is a Junos trap group's: its hosts are left out where the group
  states a `destination-port` other than 162, a `routing-instance`
  or a `logical-system`, and a VyOS `trap-target` that states a
  `port` other than 162 is no host; a row counts each (up to 0.8.2
  each was read as a host in the global table).  Nor is a FortiOS
  community's host where the record sends no traps or sends them to
  a port other than 162, or where the host entry states an outgoing
  interface or a VRF (an SNMPv3 user's `notify-hosts` too); a
  FortiOS community with a `mib-view` is left out, as one restricted
  to a view is on every platform, and one that answers no query on
  port 161 is read as one no host may query; a row counts each (up
  to 0.8.2 none of those statements was read).  Nor is anything a
  VyOS agent bound to a VRF answers or sends (`service snmp vrf
  <name>`, other than `default`): the agent runs in that VRF, so
  none of its communities, SNMPv3 users and trap targets is read, a
  row counts each, and the location and contact are (up to 0.8.2
  the binding was passed over).  Nor is anything an AOS-CX switch
  answers or sends where `snmp-server vrf` names only VRFs other than
  `default` (a row counts each), or where no such line enables SNMP on
  any VRF: the switch answers no one, and each community, SNMPv3 user
  and trap host is listed as `disabled:` (up to 0.8.2 the lines were
  passed over, and an AOS-CX output wrote none, so it answered no one;
  it writes `snmp-server vrf default` now).  What a source limits
  over the whole of SNMP is left out and counted in a row, in these
  forms: a list of hosts over all of SNMP (EOS; IOS XR
  management plane protection with named peers; AOS-S `ip | ipv6
  authorized-managers`, unless its line names another method than SNMP;
  an ACL on an NX-OS user), SNMP in another VRF only (EOS, RouterOS), SNMPv3 only (AOS-CX,
  AOS-S), and SNMP switched off (EOS, NX-OS, Junos, FortiOS, RouterOS).
  FortiOS and RouterOS print no line where SNMP is off, so a text without the line
  that switches it on counts as off.  A limit by interface or by the
  source's own address is not carried: the communities and the users are
  written, and a row says where the source answers them (Junos `snmp
  interface`, IOS XR management plane protection with no peer named, a
  VyOS `listen-address`, FortiOS `allowaccess`; for OPNsense the row is
  the path of the setting, `<listen>`).  A
  RouterOS or AOS-CX output with no community closes the built-in one
  those platforms have; an AOS-S output leaves the switch's own
  `public` as it is.  Up to 0.8.2 none of this was so.  From 0.8.0 to 0.8.2
  every host line that sends SNMPv3 notifications was a row, and
  before 0.8.0 it was read as a v2c host.  Up to 0.8.2 the
  tree held one community: a second was in no output and a
  read-write one came out read-only; and every trap host was sent
  the first.  RouterOS keeps communities and v3 users in one menu,
  and a record's `security` says which: `none` (the default) is a
  community, `authorized` or `private` a v3 user, which answers no
  v1 or v2c request.  Up to 0.8.2 a RouterOS record that printed an
  authentication protocol was read as a v3 user, so an export that
  prints every property had no community; and onto RouterOS a v3
  user was written with no `security`, which made it a community
  any host could use by its name.  A RouterOS v3 user with
  `disabled=yes` is not in force, and is a row (up to 0.8.2 it was
  read as a user in force).  An SNMPv3 user whose group restricts
  it -- a view that is not every object (IOS-XE, EOS, OS10, Junos,
  VyOS), an ACL (IOS-XE, EOS, OS10), a context (IOS-XE, EOS, OS10,
  Junos), or an ACL on the user's own line (IOS-XE, OS10) -- is left
  out with every trap host sent as it, as a restricted community is,
  and a row counts them; up to 0.8.2 such a user was written with no
  restriction.
* `lags` — name, mode (LACP / a static aggregate / a bond whose peer
  needs no aggregate, § C), members; vendor-native names
  reconciled via the LAG name-equivalence helper (`Po1` /
  `Port-channel1` / `ae1` / `trk1` are recognised as the same bundle)
* `local_users` — name, privilege, role, hashed_password.  Hashes
  that the target's CLI cannot consume surface as comment-form
  review lines (see "Hash-portability policy" below) — **never** as
  a plaintext fallback; an account with no password is such a line
  too, never an account.  A role is carried only between two codecs
  of one platform; onto another the target chooses its own from the
  privilege level (item 8 of that policy)
* `radius_servers`
* `dhcp_servers` (per-pool — network, gateway, range, options)
* `vxlan_vnis`, `evpn_type5_routes` (shipped schema-first; `vxlan_vnis`
  is now wired `supported` on `arista_eos`, `cisco_nxos`,
  `aruba_aoscx`, `vyos`, `cisco_iosxe_cli` — the per-codec §A tables
  are authoritative; `evpn_type5_routes` stays lossy-by-default on
  every codec)
* `routing_instances` + per-interface `vrf` (cross-vendor VRF
  primitive — schema-first, now wired on multiple codecs; see the
  per-codec §A tables)
* `static_routes[].vrf` (v0.2.0 Wave A — per-VRF route
  discriminator; wired `supported` on `juniper_junos`, `arista_eos`,
  `cisco_iosxe_cli`, `cisco_nxos`, `cisco_iosxr`)
* `interfaces[].tunnel_source_address` /
  `tunnel_source_interface` / `tunnel_destination` -- a tunnel's two
  ends (IOS-XE `tunnel source {address | interface}`, `tunnel
  destination {address | host name}`; EOS `tunnel source interface
  <name>` or `tunnel source <address>`, `tunnel destination
  <address>`; IOS XR `tunnel source {interface | IPv4 address}`,
  `tunnel destination <IPv4 address>`; NX-OS `tunnel source
  {interface | IPv4 address}`, `tunnel destination {IPv4 address |
  host name}`; Junos `tunnel source <address>`, `tunnel destination
  <address>` under a `gr-` or `ip-` unit; VyOS `source-address
  <address>`, `remote <address>` in an `interfaces tunnel tunN`
  stanza).  Read and written by `cisco_iosxe_cli`, `arista_eos`,
  `cisco_iosxr`, `cisco_nxos`, `juniper_junos` and `vyos` (onto EOS a
  destination that is a host name, onto IOS XR an end that is not an
  IPv4 address, onto NX-OS an end that is an IPv6 address, onto Junos
  a source that is an interface, a destination that is a host name
  or a tunnel under a name that is not a `gr-` or `ip-` device, and
  onto VyOS a source that is an interface, an end that is not an
  address or a tunnel that is not GRE or IP-IP over IPv4, is a
  review line, and the job is `partial`; Junos and VyOS do not read a
  source that is an interface, and declare that path
  `unsupported`): every other codec
  declares the three paths
  `unsupported`, so a job onto it that holds one is `partial` and
  lists them, where it does not drop the tunnel itself.  `tunnel
  source dynamic` (or `destination`) has no form in the tree and is a
  row of the sections not translated.  The source interface is a port
  name: it follows its port, and a drop of that port is said
  (`lost_tunnel_sources`, § G)
* `interfaces[].ipv4_addresses[].virtual_gateway_address` /
  `virtual_gateway_mac` / `is_secondary` and the matching IPv6
  fields (v0.2.0 Wave C — anycast-gateway companion to the primary
  IP).  Distinct from VRRP: anycast is an IP-address property, not
  a router-group election.  Wired as `supported` on Junos
  (`virtual-gateway-address`), Arista EOS (VARP `ip address
  virtual`, and `ip virtual-router address` beside an own
  address), and Cisco IOS-XE CLI (the interface's `mac-address`,
  the same on every switch of a fabric; IPv4 only).  IPv6 anycast on IOS-XE
  remains `unsupported` (parses-and-ignores; no fixture coverage
  today).  Onto a target that writes no anycast form (AOS-S, IOS-XE
  NETCONF, IOS XR, OS10, FortiOS, RouterOS, OPNsense, VyOS), an
  anycast gateway that is the interface's own address is written as
  an ordinary address of the interface, which two switches given the
  output both hold: a comment line beside it says so, and the job is
  `partial`.  See
  [`v0.2.0-planning/02-anycast-gateway/`](v0.2.0-planning/02-anycast-gateway/)
* An interface's primary IPv4 address.  EOS, NX-OS, IOS-XE, IOS XR,
  AOS-CX and OS10 keep one, and mark every other address of the
  interface `secondary`; Junos, RouterOS, VyOS and AOS-S state
  several as equals.  From those four the first one stated is the
  primary, and on Junos the lowest, or the one stated `primary`; the
  others are `secondary` on the six.  Which of them the old device
  sent its own packets from is worth a look: a source address of
  SNMP, RADIUS or a routing protocol follows the primary one
* `anycast_gateway_mac` (v0.2.0 Wave C — chassis-wide system MAC
  for Arista `ip virtual-router mac-address`, NX-OS
  `fabric forwarding anycast-gateway-mac`; IOS-XE writes it on each
  interface that is an anycast gateway, as `mac-address`, and Junos on
  each IRB unit that is one, as `mac`).
* `apply_groups` + `group_content` (Junos-specific; preserved
  byte-for-byte through round-trip)

### Tier 3 — opaque carry / not auto-rendered

These are present in source devices but **never auto-translated**.
The codec parsers deliberately drop them; the
[`_tier3_detection.py`](../netcanon/migration/_tier3_detection.py)
heuristic surfaces what was dropped via the migrate page banner so
operators see the gap.

* `firewall_rules` — vendor-specific stateful policy; cross-vendor
  semantics don't translate cleanly (zone-pair vs interface ACL vs
  table-driven rule sets)
* `nat_rules` — tightly coupled to interface zone designations
* `vpn` — IPsec / SSL-VPN / WireGuard / OpenVPN; key material and
  peer-specific knobs aren't safely auto-portable
* `routing_protocols` — BGP / OSPF / EIGRP / IS-IS;
  protocol-internal state belongs to the operator, not the
  translator
* QoS — class-maps / policy-maps / shapers / queues
* PKI / crypto — certificate chains, IKE policies, key blobs
* Route-maps / policy-statements / prefix-lists

This is an architectural decision, not a backlog item.  See the
"Architectural decision (Cluster E.X deferred)" entry in
[`../CHANGELOG.md`](../CHANGELOG.md) for the rationale.

---

## Notification mechanisms operators see

The UI surfaces every place the translator can't faithfully cross
the vendor boundary.  Each surface is named so operators can grep
the rendered output or screen-grab the panel.

### A. Capability matrix "Unsupported" / "Lossy" panels

The migrate page renders three lists under **Validation details**:
Supported / Lossy / Unsupported.  Each codec declares its own matrix
in `netcanon/migration/codecs/<vendor>/codec.py`.

> **Authoritative source:** the live capability matrices in
> `netcanon/migration/codecs/<vendor>/codec.py` (surfaced verbatim by the
> `/api/v1/definitions` endpoint and the migrate page's Validation panel)
> are the single source of truth.  The per-codec tables below are a
> hand-maintained **illustrative digest** of the most operator-relevant
> lossy / unsupported paths with their rationale — they are NOT a complete
> enumeration and may lag the code between releases.  When a table and the
> live matrix disagree, the live matrix wins.

**How a matrix is held to its render.**  `classify` matches a path
exactly and calls a path it does not find `supported`.  So a record
declared unsupported once left every field under it reported as
translated, and a VRRP group written for one protocol only was
reported as written for all of them.  Each codec now lists, with the
reason, every walkable path it writes nothing for (`_NOT_RENDERED` in
its `codec.py`, declared `unsupported`) and every path it writes only
in some cases (`_DROPPED`, declared `lossy` with severity `warn`: the
job says so and stays `completed`).
`tests/unit/migration/test_a_supported_path_is_written.py` builds a
small tree for each walkable path, renders it onto every public
codec, reads the output back with that codec's own parser, and fails
for a path the matrix calls `supported` that does not come back.  It
also fails for a field called `supported` under a record called
`unsupported`.  **Its blind spot:** a codec's own parser cannot say
whether a line is one the device takes.  FortiOS and Junos write an
IPv6 VRRP virtual IP in a place neither vendor documents; their own
parsers read it back, and it was found by reading the vendors'
documentation, not by the test.  The tables below name the rows this
changed; the reasons are the matrix's own.

#### `cisco_iosxe_cli` (Cisco IOS-XE CLI, bidirectional)

A text with no indentation is REFUSED in words rather than
mis-parsed: the parser reads a stanza by its indentation, and cannot
tell where a stanza of such a text ends (any white space in front of
a line is indentation, a no-break space included).  See
[`vendors/cisco_iosxe.md`](vendors/cisco_iosxe.md) § "A config
without its indentation".

A banner, and every other text written between two delimiters (`aaa
authentication banner`, a `menu` title, a `busy-message`, a line's
`vacant-message` and a web authentication banner at any indentation),
and a `macro name`, is text and is not read as configuration: a banner
ends at the next occurrence of its delimiter anywhere, a macro at a
line that is `@`.  One with no end, a line of one that ends in a form
feed or the like, and a `^C` left outside every banner because a
banner's own text held it are refused; a text that holds `^C` and then
opens another banner is not seen (see
[`vendors/cisco_iosxe.md`](vendors/cisco_iosxe.md) § "A banner is
text").

A DHCP pool is read as the server hands it out: every address of
its network but those `ip dhcp excluded-address` names and the
device's own, on the interface whose subnet is the pool's network (on
none, for a pool that serves clients a relay forwards).  A range is
written as the exclusions on either side of it; a pool that states no
network is not written, and a `! review:` line and a warning of the
job say so.  What the tree has no
place for is a row of the sections not translated (see
[`vendors/cisco_iosxe.md`](vendors/cisco_iosxe.md) § "Lossy paths").

| Path | Class | Reason summary |
|---|---|---|
| `/dhcp-servers/pool/more-ranges` | Supported | Every run a pool hands out is read: its network less what it excludes, the device's own addresses and the addresses that answer for a router of the subnet.  The largest is the pool's range, and a pool's runs are written as the `ip dhcp excluded-address` lines around them.  A run that states one end, is not inside the network or shares an address with another range of the pool is not written; a `! review:` line says so.  ⚠️ Up to 0.8.2 a pool an exclusion cut in two was read as its larger run, and a row said the other. |
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Parses the `vrrp <vrid> ip|ipv6|priority|preempt|description|authentication|track|timers` family inside `interface` stanzas, and the VRRPv3 block (`vrrp <vrid> address-family ipv4|ipv6`, its lines to `exit-vrrp`: `address`, `priority`, `preempt`, `description`, `timers advertise` in milliseconds, `track`; a family under `shutdown` is left out under a left-out row, and a preempt delay, the prefix length of an IPv6 address, an interval that is not whole seconds and any other line are said in a row); renders the classic single-line per-attribute form (15.x onward), or the VRRPv3 blocks where a group has an IPv6 virtual address to write (`…/group/virtual-ipv6s`) or its source states version 3.  The version is held (`…/group/vrrp-version`): a group of a VRRPv3 block is version 3, unless a `vrrpv2` line in the block (said in a row) leaves it none, and a group of the classic form is version 2, IOS-XE's default, in a config with no `fhrp version vrrp v3` (none in a config with it, or with an IPv6 virtual address).  A group of version 3 with a key (stated, or RouterOS 7's default) is not written, under a `! review:` line: version 3 carries no authentication (RFC 5798), so the key had no effect on the wire, and the line says to write the group by hand without it if that is meant.  ⚠️ Up to 0.8.2 the VRRPv3 block's lines were not read: each group came out with no address, and the block's `description` and `shutdown` were read as the interface's.  A `vrrp <vrid> track <object>` is read through the object it names: `track <object> interface <name> line-protocol` stands for that interface, which is what the group tracks in the tree, and a tracked interface is written back as such an object, numbered from 1, before the interfaces.  An object that tracks anything else (an IP SLA, a route, an interface's IP routing, a list) or that the config does not define is left out, and a row names the groups.  The decrement is held (`…/group/track-decrements`; 10 where a `vrrp <vrid> track` line states none, Cisco's default) and written; one outside 1 through 255 is named in a row, and the lines under an object (a delay) are not held.  ⚠️ Up to 0.8.2 the object's NUMBER was read as an interface's name, and written as one onto every target (`track interface 10` on Junos).  HSRP is read and written too: `standby [<group>]` with `ip <address> [secondary]`, `ipv6`, `priority`, `preempt`, `authentication text` or `authentication md5 key-string [0]`, and `mac-address` (a `vrrp <vrid> authentication` line is read as its forms are, and a key chain, a type-7 key or a `timeout` is said in a row; ⚠️ up to 0.8.2 nothing said so); every other `standby` statement (timers, track, a key chain, a type-7 key) is said in a row of the job, never with its value; `standby version 2` is read onto each group of the interface and written where a group holds it or needs it (a group above 255, an IPv6 address).  A CARP group is not written, a `! review:` line in its interface says so, and the redundancy has to be made again on the target.  A virtual MAC is written for an HSRP group only (`…/group/virtual-mac`, lossy).  ⚠️ Up to 0.7.7 no `standby` line was read, and nothing said so.  ⚠️ Up to 0.7.7 the group was declared supported. |
| `/interfaces/interface/vrrp-groups/group/virtual-ipv6s` | Lossy (warn) | IOS-XE has an IPv6 VRRP group in version 3 alone (`vrrp <vrid> address-family ipv6` under the global `fhrp version vrrp v3`), and the group needs a link-local virtual address to operate.  A group whose source states one is written so, with each other address the interface has a subnet for (`address <address>/<length>`), and every other VRRP group of the output is a block of version 3 too, since the version is the device's.  An address of a group with no link-local one, a second link-local one and an address in no subnet of the interface are not written; a `! review:` line names them.  ⚠️ Up to 0.8.2 the address was written `vrrp <vrid> ipv6 <address>`, a line no Cisco page found has. |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-mac` | Lossy (IPv4) / Unsupported (IPv6) | The MAC of a virtual gateway is written only with the one gateway the codec writes, an anycast gateway that is the interface's own address, as the `mac-address` of that interface; the MAC of any other is dropped with it.  No IPv6 virtual gateway is written, so neither is its MAC. |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Lossy (Wave C) | An anycast gateway that is the interface's own address (`virtual_gateway_address == the interface primary IP`) is written as the interface's `mac-address`, the same on every switch, and read back where the interface's VLAN has a VNI or the interface a `lisp mobility` line; a SEPARATE cross-vendor VARP virtual IP (the Arista/Junos shape, `virtual_gateway_address != the interface IP`) has no IOS-XE equivalent and drops on render (review comment only).  Demoted from supported to **lossy** so the separate-VIP loss surfaces instead of reporting `severity:ok` (silent-loss guard). |
| `/anycast-gateway-mac` | Lossy (Wave C) | IOS-XE has no line for a MAC of the whole switch: it is written as the `mac-address` (`0001.c73a.0000`) of each interface that is an anycast gateway, and one that no such interface uses is not written.  The MAC of the first such interface is read as the switch's.  ⚠️ Up to 0.8.2 it was written as `fabric forwarding anycast-gateway-mac <MAC>`, with `fabric forwarding mode anycast-gateway` on each interface: NX-OS lines, which no Cisco guide of a Catalyst has.  They are still read. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | IPv6 anycast parses-and-ignores in v1.  Corpus has zero fixtures exercising it; wire-up deferred until demand arrives.  An IPv4 anycast gateway IS written (row above). |
| `/routing/static-route/vrf` | Supported (v0.2.0) | Per-VRF static routes: `ip route vrf <NAME> <dest> <mask> <gw>` round-trips through parse + render onto `CanonicalStaticRoute.vrf`.  Administrative-distance is harvested onto `metric` (and re-emitted) and a trailing `name <X>` onto `description`; only the `global` route-leak / `tag` / `track` tokens are not modelled and parse-and-ignore. |
| `/interfaces/interface/config/type` | Lossy | CLI parser infers IANA type from name prefix (GigabitEthernet → ethernetCsmacd, Loopback → softwareLoopback) but cannot detect all IANA types. |
| `/evpn-type5-routes/route` | Lossy | Per-prefix EVPN Type-5 records are a VRF property; no codec populates them today (lossy-by-default extension point). |
| `/interfaces/interface/subinterfaces/subinterface/ipv6` | Unsupported | Phase 0.5 scope — IPv4 only. |
| `/vxlan-vnis/{vni,source-interface,source-address,mcast-group}` | Supported (#351) | IOS-XE VXLAN-EVPN L2 VNI: `interface nve1` VTEP + `member vni <V>` + `vlan configuration` VLAN↔VNI binding round-trips through parse + render; a VNI with no multicast group is written `member vni <V> ingress-replication`, or as a comment line that holds the job where an NX-OS source does not say how it replicates; `/routing-instances/instance/l3-vni` is supported too, and a VNI that is a VRF's is written as that alone, its VLAN with `member vni <V>`.  A VTEP's address (from AOS-CX `source ip` or VyOS `source-address`) is written as the interface that holds it, and read back as that interface's first address; where no one interface of the source holds it, the `source-interface` line is a comment line that says why, and the job is `partial` (EOS, NX-OS and Junos alike). |
| `/vxlan-vnis/{udp-port,flood-list}` | Lossy | The nve1 render keeps the VNI identity but normalizes the UDP port and drops head-end static ingress-replication flood peers (no IOS-XE grammar in v1). |
| `/routing-instances/instance` | Lossy | VRF declarations parse and render bidirectionally (`parse._parse_routing_instances` → `vrf definition` emit loop; cross-vendor confirmed via Wave 10β-B / commit `40de39c`).  Lossy because the `address-family ipv4` / `address-family ipv6` blocks inside `vrf definition` are not read and EVPN `l2vpn evpn` sub-stanzas are parse-and-ignore: a VRF is written with the families its interfaces' addresses and its routes use (`ipv4` also where route targets are written, or nothing in the VRF is IPv6), so a family enabled with nothing in it is not carried, and a route target of the `ipv6` block is written under `ipv4`.  (Per-VRF static-route membership now round-trips via the supported `/routing/static-route/vrf` surface above.) |
| `/access-list/{extended,standard,ipv6}` | Unsupported | Tier 3 — auto-translating ACL semantics across vendors risks shipping subtly-permissive rules. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `snmp-server user <n> <grp> v3 auth <proto> <value>` takes the operator's passphrase and IOS-XE derives the localised USM key from it, so a value that is already another agent's key cannot be re-derived: the render refuses it (review comment, no `snmp-server user` line) rather than deriving a key from a key.  A source passphrase is portable and is emitted unchanged.  The optional `encrypted` keyword (`v3 encrypted auth …`, per the Cisco command reference) IS parsed: it marks the value as the stored, already-derived key, and it is re-emitted behind the same keyword so the device does not re-derive it. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — refused with the user unless it is a portable passphrase or came from IOS-XE itself. |
| `/snmp/v3-user/auth-protocol` | Lossy | IOS-XE's `auth` is `md5`, `sha` (SHA-1) or, from 17.10.1a, `sha-2 256`, `sha-2 384` or `sha-2 512`, and its `priv` is `des`, `3des` or `aes 128`, `aes 192` or `aes 256` (Cisco, SNMP Configuration Guide, IOS XE 17), each written as the syntax line names it.  It has no SHA-224, and "the SHA-2 authentication level only supports AES": a user of SHA-224, or of SHA-2 with DES or 3DES, is a `!` comment line with `review:` in place of the user, and the job is `partial`.  An IOS-XE release before 17.10.1a takes no `sha-2`.  ⚠️ Up to 0.8.2 a SHA-2 was written as one token (`auth sha256`), which IOS-XE does not take, and a `sha-2` line was not read: the user was lost and nothing said so.  MD5 and SHA-1 give a key shorter than AES-192 or AES-256 takes, and IOS-XE extends it with Cisco's method (Cisco, AES and 3-DES Encryption Support for SNMP Version 3); a manager set for the AES draft's method does not decrypt such a user.  So one from Arista EOS (the draft's) or written FortiOS `aes256` (not Cisco's) is a `!` comment line with `review:` in place of the user, and the job is `partial`; from a platform whose method no vendor page names, it is written under a `!` comment line that asks for a check on the device. |
| `/snmp/trap-host/trap-only-community` | Lossy | A trap host whose community is none of the device's: IOS inserts a host line's community that is no `snmp-server community` as a community of its own (Cisco, `snmp-server host`), which any host could query with, so the host is a `!` comment line with `review:`, not written, and the job is `partial`.  A host sent one of the device's communities is an `snmp-server host <address> version 2c <community>` line.  An address the source sends two communities is one such line, with the first: a later host line for the same host and kind of notification overwrites the earlier (the same page), so each other host of the address is a `!` comment line with `review:`, and the job is `partial`. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is `snmp-server host <address> version 3 {noauth \| auth \| priv} <user>`, read back with its user and level (Cisco, `snmp-server host`), and written only beside an `snmp-server user` line of the same name in the output: a host whose user is not written (absent from the source, or refused with its keys) is a `!` comment line with `review:`, and the job is `partial`.  A `version 3` line with no level, or whose user word is another keyword, is not read (a row).  ⚠️ From 0.8.0 to 0.8.2 every `version 3` host line was a row, and before 0.8.0 it was read as a v2c host. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> informs version 2c <community>`, read and written so; an SNMPv3 inform is a row, since it is sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Supported | What the source's group grants a user (read access to every object, or read and write access to it) is declared with the group, at the user's own level: `snmp-server view all-objects iso included` and `snmp-server group <g> v3 <level> read all-objects` (with `write all-objects` where it writes).  A user whose group grants it no access (it meets no entry of the group: a group the source does not declare, or no entry at its level or a weaker one, which RFC 3415 refuses every object) is written into its group, of which no entry it meets is declared, with no line, as the source had it.  Where the tree states no grant (an entry at the user's level that names no read view, a role the config defines), the user is written into its group under a `review:` line, and the job is `partial`.  Where the users of one group differ, no entry is declared that a user of no stated grant, or of no access, would meet, and a user that then meets less than its grant says so.  Between two IOS-XE configs a user whose entry names no read view is under the line as well: it reads the platform's default view, which the tree does not hold. |
| `/firewall` | Unsupported | Zone-based firewall (zone-pair / policy-map type inspect) is Tier 3. |
| `/interfaces/interface/dot1q-native` | Supported | `encapsulation dot1Q N native` -- the sub-interface that takes the untagged frames of its port -- is read and written, and reaches Junos as `native-vlan-id N` with `flexible-vlan-tagging`.  What such a sub-interface sends untagged is not established.  A second one on a port (a device prints none: "only one subinterface can have the encapsulation as native") is written without `native`, with a row.  Every other target reports `/interfaces/interface/dot1q-native` unsupported, and the job is `partial`. |
| `/nat` | Unsupported | NAT is Tier 3 — semantics are tightly coupled to interface zone designations. |
| `/system/timezone` | Supported | `clock timezone <zone> <hours> [<minutes>]`, an offset from UTC, and `clock summer-time` for summer time, a rule of its own (Cisco, Catalyst 9300 System Management Configuration Guide, IOS XE 17.12.x: hours -23 to +23, west of UTC negative); no name of the tz database is taken.  An offset in whole hours, -12 to +14, with no `clock summer-time` in the config is read as the database's fixed zone of that offset (`EST -5 0` is `Etc/GMT+5`); its label is not carried.  An offset kept with a summer-time rule (which zone keeps that rule is not read from it), one with minutes or past those hours, and any other form, is a row and no zone; the last line is the zone.  Written after the hostname: UTC and a fixed offset under a label of `UTC` and the offset (`clock timezone UTC-5 -5 0`); any other name is a comment line that holds the job (§ C), since no summer-time rule is derived from a name here.  Not established: whether IOS-XE takes a sign and digits in the label.  ⚠️ Until 2026-12-06 the line was a row and nothing more, and a zone from another platform was in no IOS-XE output. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  IOS-XE writes a local account's privilege level and no role, from any source; a role the source names is not carried. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `cisco_iosxe` (NETCONF / OpenConfig, bidirectional Phase 0.5 stub)

This codec is an experimental stub — its `_render_canonical()`
emits **the `openconfig-interfaces` subtree**, and of an
interface only its name, description, enabled state, type, MTU,
addresses, VRRP groups and sub-interfaces (each under its port's
`<subinterfaces>`, with its 802.1Q tag), and **the v1/v2c SNMP of
Cisco's native model**
(`<native><snmp-server>`: communities, location, contact and trap
hosts; see [`vendors/cisco_iosxe.md`](vendors/cisco_iosxe.md)) and
its time zone (`<native><clock><timezone>`),
inside the `<config>` element an `<edit-config>` carries.  Every
other canonical surface is declared `unsupported` so the cross-mesh
audit matrix flags the gap honestly rather than masquerading as
drift.

| Path (granular) | Class |
|---|---|
| `/interfaces/interface/config/mtu` | Supported (`<config><mtu>`, the payload, as IOS-XE's own `mtu` -- inferred; a sub-interface's MTU has no OpenConfig leaf and is a `review:` comment; up to 0.8.2 lossy) |
| `/interfaces/interface/dot1q-vlan` | Supported (a sub-interface `<port>.<index>` is written under its port's `<subinterfaces>` with `openconfig-vlan` `<vlan><config><vlan-id>`, and read back; up to 0.8.2 unsupported, and the sub-interface was a top-level interface of its own name) |
| `/interfaces/interface/{dot1q-native,dot1q-inner-vlan}` | Unsupported (OpenConfig's one `<vlan-id>` has no form for the sub-interface that takes the untagged frames, nor for two tags: a sub-interface of two tags is left out, under a `review:` comment) |
| `/interfaces/interface/config/ip-mtu` | Unsupported (no IP MTU is carried between OpenConfig and the tree) |
| `/interfaces/interface/config/ipv6-mtu` | Unsupported (no IPv6 MTU is carried between OpenConfig and the tree) |
| `/interfaces/interface/{config/vrf,dhcp-client,dhcp-client-v6,lag-member-of}` | Unsupported (the interface is written without them, as without its switchport fields; a row of the job names an interface whose DHCP client is not written, and the job is `partial`) |
| `/local-users/user/{name,role,privilege-level,privilege-level/from-2-to-14,hashed-password,remote-login,allowed-from}` | Unsupported (no `<system><aaa>` is written) |
| `/lags/lag/{name,mode,members,balancing}` | Unsupported |
| `/dhcp-servers/pool/{range,more-ranges,interface,gateway,dns-servers,domain-name,lease-time}` | Unsupported |
| `/system/{hostname,dns-server,ntp-server}` | Unsupported |
| `/system/timezone` | Supported (the native `/native/clock/timezone`: `zone`, `hours` -23 to 23 and `minutes` 0 to 59, Cisco-IOS-XE-native for IOS-XE 17.12; `summer-time` beside it is a rule of its own.  Read as the CLI codec reads `clock timezone`: an offset in whole hours, -12 to +14, with no `summer-time` beside it is the database's fixed zone of that offset, the label not read; an offset kept with a summer-time rule, one no name holds, the obsolete `offset` leaf and any other form is a row and no zone, and `summer-time` is a row of its own.  Written as the CLI codec writes the line, under a label of `UTC` and the offset (`<zone>UTC-5</zone><hours>-5</hours><minutes>0</minutes>`); any other name is an XML comment that holds the job (§ C).  Not established: whether IOS-XE takes a sign and digits in the label.  ⚠️ Up to 0.8.2 the zone was a row, and a zone from another platform was in no output) |
| `/vlans/vlan/{id,name}` | Unsupported |
| `/vlans/vlan/ipv4/address/{ip,secondary-ip}` | Supported (a VLAN's address, on `Vlan<N>`: one is made for a VLAN whose address the source keeps on the VLAN alone, as Junos keeps an `irb` unit's; up to 0.8.2 unsupported, and such an address was in no element) |
| `/vlans/vlan/ipv4/address/{virtual-gateway-address,virtual-gateway-mac}` | Unsupported (no anycast gateway is written in OpenConfig; the VLAN's own address is) |
| `/routing/static-route` | Unsupported |
| `/routing/static-route/vrf` | Unsupported (ship-before-wire v0.2.0; schema present but stub renders only interfaces and v1/v2c SNMP) |
| `/snmp/{community,community/read-write,community/more-than-one,location,contact,trap-host,trap-host/community}` | Supported (native `community-config`, `location`, `contact`, and a `host-config` `ip-community` entry; up to 0.8.2 unsupported) |
| `/snmp/trap-host/trap-only-community` | Unsupported (a host sent a community the device does not state is an XML comment: IOS makes such a community one it answers queries with) |
| `/snmp/v3-user`, `/snmp/trap-host/v3-user` | Unsupported (no SNMPv3 user is read or written; a host sent SNMPv3 notifications is an XML comment) |
| `/snmp/trap-host/inform` | Unsupported (a v1/v2c host with an `informs` leaf is read as a host sent informs, and written as an XML comment with `review:`, not an entry: where an `informs` leaf goes in an `ip-community` entry is not established) |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported |
| `/routing-instances/instance` | Unsupported |
| `/evpn-type5-routes/route` | Unsupported |
| `/interfaces/interface/vrrp-groups/group/{preempt,virtual-ips,virtual-ipv6s}` | Supported (`openconfig-if-ip` `address/vrrp/vrrp-group`, written under the address whose subnet holds the group's first virtual IP, IPv4 and IPv6 apart, and read back merged by id; up to 0.8.2 unsupported) |
| `/interfaces/interface/vrrp-groups/group`, `…/group/{mode,priority,advertisement-interval,track-interfaces,track-decrements}` | Lossy (OpenConfig models VRRP only, so an HSRP or CARP group is not written; a priority of 0 or 255, or an interval over 40 seconds, is out of its YANG range and not written; an interval read in centiseconds is rounded to whole seconds; OpenConfig holds one `priority-decrement` a group and the tree one a tracked interface, so a group's tracked interfaces are written with their decrement only where they share one of 1-254, and otherwise with none -- each under a `review:` comment; a decrement of 0 read, OpenConfig's default, is not held, and is counted in a row) |
| `/interfaces/interface/vrrp-groups/group/{authentication,description,virtual-mac}` | Unsupported (OpenConfig's VRRP group config has no leaf for them; the group is written without them, under a `review:` comment that names the group and no value) |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-address`, `/anycast-gateway-mac` | Unsupported (`openconfig-if-ip` has no anycast-gateway leaf, and Cisco's IOS-XE deviations add none; route an EVPN fabric through `cisco_iosxe_cli`) |
| `/access-list`, `/firewall` | Unsupported (Tier 3) |

A row stands for every leaf the walker yields under it, each declared
on its own (`_NOT_RENDERED` in the codec): `classify` matches a path
exactly, and calls one it does not find `supported`.  Until this was
fixed, a local user, a LAG, a VRF, a DHCP pool and the leaves of a
VLAN, a static route, a VNI, an SNMPv3 user and a VRRP group were
declared by their marker or their record's path alone, so each leaf
was in a job's `supported_paths`, and a config of a local user and a
LAG with no hostname was `completed` with an output that held
neither.  `TestEveryWalkablePath`
(`tests/unit/migration/codecs/cisco_iosxe/test_capability_matrix_honesty.py`)
renders the registry's maximal tree, parses it back, and fails for a
lost path the matrix calls `supported`.

Top-level field markers (`/hostname`, `/domain`, `/dns_servers`,
`/ntp_servers`, `/timezone`, `/syslog_servers`, `/vlans`,
`/static_routes`, `/snmp`, `/lags`, `/local_users`, `/radius_servers`,
`/dhcp_servers`, `/routing_instances`, `/vxlan_vnis`,
`/evpn_type5_routes`) are also declared unsupported so the cross-mesh
audit's `f"/{field}"` shape match flips correctly.  Operators
selecting this codec as a target should expect interfaces-only
output.

#### `arista_eos` (bidirectional)

A text with no indentation is REFUSED in words rather than
mis-parsed: the parser reads a stanza by its indentation, and reading
such a text as the switch is inferred to (by the mode each command
leaves open) would need every mode's words, which no Arista page
lists.  A banner, and every other body that Arista's tools end at an
`EOF` line (a `comment`, RCF code, a multi-line `action bash`, a
certificate and its key), is text and is never read as
configuration; a body with no `EOF`, or with a line that ends in a
form feed or the like, is refused.  `router bgp` is read
by relative depth, so tabs and other widths read as EOS's own (see
[`vendors/arista_eos.md`](vendors/arista_eos.md) § "Common
gotchas").

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Parses and renders a group a line a statement, as Arista's manual has them: `vrrp <N> ipv4 <VIP>` (each further address `secondary`), `priority-level`, `preempt`, `session description`, `advertisement interval`, `peer authentication`, `tracked-object`, `ipv4 version 2|3`; the older `ip`, `priority`, `description`, `timers advertise` and `authentication` are read too.  ⚠️ Up to 0.8.2 each address was written without `secondary`, and EOS keeps the last such line alone.  IETF VRRP only: a group of another protocol (HSRP, CARP) is not written, a `! review:` line in its interface says so, and the redundancy has to be made again on the target.  A group's tracking is read from `vrrp <N> track <interface>` and from `vrrp <N> tracked-object <object>`, through the object's `track <object> interface <name> line-protocol` line.  Its decrement is held and written (`…/group/track-decrements`; EOS takes 1 through 254, so 254 is written for 255, under a `! review:` line); a decrement outside 1 through 255, a `shutdown` action, an object that tracks anything else and every other `vrrp` statement are named in a row of the job, and not translated.  ⚠️ Up to 0.8.2 none of those was said, and a `tracked-object` line was not read.  ⚠️ Up to 0.7.7 the group was declared supported. |
| `/interfaces/interface/vrrp-groups/group/track-interfaces` | Lossy (warn) | EOS tracks an object by a decrement or a shutdown (`vrrp <N> tracked-object <object> decrement <n>`): an interface the source tracks by a decrement is written, with the `track <object> interface <name> line-protocol` line it needs, and one it tracks by none is not; a `! review:` line says so.  ⚠️ Up to 0.8.2 it was written `vrrp <N> track <interface>`, a form Arista's manual does not have. |
| `/interfaces/interface/vrrp-groups/group/virtual-mac` | Lossy (warn) | No EOS statement gives a group a MAC of its own: the group is written, and answers with the MAC VRRP gives it; a `! review:` line says so.  ⚠️ Up to 0.8.2 a line `vrrp <N> mac-address` was written, which the manual does not have. |
| `/interfaces/interface/vrrp-groups/group/vrrp-version` | Lossy (warn) | EOS states a version for a group's IPv4 addresses alone (`vrrp <N> ipv4 version 2|3`, EOS User Manual 4.37.1F, "VRRP and VARP"): a group of version 3 that has an IPv4 address is written `vrrp <N> ipv4 version 3`, and one of version 2, EOS's default, with no line.  The parser gives a group of IPv4 that states no version 2, and one of IPv6 addresses alone 3, which is all EOS's IPv6 runs.  A group EOS runs in version 3 is written without its key, which version 3 does not have (RFC 5798), under a `! review:` line.  Lossy because EOS runs a group's IPv6 addresses in version 3 whatever is stated: a group of version 2 that has an IPv6 address runs those in version 3, and does not peer for them with a router of version 2; no line says so.  ⚠️ Up to 0.8.2 the version line was a row of the parse, a group held no version, and a group of version 3 was written with no version line and with its key, so EOS ran it in version 2. |
| `/interfaces/interface/dhcp-client` | Supported | `ip address dhcp`, read and written (Arista's AVD writes it as the interface's `ip address` line).  Beside a static address it is not written, and a review line says so, which holds the job.  Up to 0.8.2 it was neither read nor written, and the interface came out with no address. |
| `/interfaces/interface/dhcp-client-v6` | Lossy (warn) | `ipv6 address auto-config`, an address made from router advertisements, is read and written.  Arista's manual has no DHCPv6 client: an interface that takes its address from a DHCPv6 server is written without it, under a `! review:` line that holds the job, unless an EOS config stated `ipv6 address dhcp`.  ⚠️ Up to 0.8.2 both were written in IOS-XE's words (`autoconfig`, `dhcp`), and `auto-config` was not read. |
| `/interfaces/interface/{tunnel-source-address,tunnel-source-interface,tunnel-destination}` | Supported | A tunnel's ends as AVD writes them: `tunnel source interface <name>` or `tunnel source <address>`, `tunnel destination <address>`.  Another form is a row; a destination that is a host name is a `! review:` line onto EOS.  Up to 0.8.2 the three paths were unsupported, and an EOS tunnel came out with no ends. |
| `/dhcp-servers/pool` | Supported | EOS's own grammar: `dhcp server [vrf <name>]`, a `subnet` a pool, `dhcp server ipv4` under each interface that serves.  A subnet is taken to be served on the interface with that line, in the server's VRF, that holds an address of it (an inference: Arista does not say which); one no such interface holds an address of is served to relayed clients only.  A `disabled` server and a subnet EOS disables are left out and said.  Written back the same way: what EOS cannot be given as the tree has it (a domain not every subnet of a server has, DNS servers past two, a lease that does not end, a range outside the network) is a `! review:` line and a warning of the job.  `ip dhcp pool` is not read as a pool; a row says so.  ⚠️ Up to 0.7.7 only `ip dhcp pool <name>` was read and written, its name where the pool's interface goes, and the interface was declared lossy.  See [`vendors/arista_eos.md`](vendors/arista_eos.md). |
| `/dhcp-servers/pool/more-ranges` | Supported | Every run a subnet's `range` lines hand out is read and written (ranges that meet end to end are one run): the largest is the pool's range, and each is a `range` of the subnet.  A run that states one end, is outside the network or shares an address with a range written before it is not written (EOS disables such a subnet); a `! review:` line says so.  ⚠️ Up to 0.8.2 a subnet of several runs was read as its largest, and a row said the others. |
| `/routing-instances/instance/{rt-imports,rt-exports}` | Supported | A VRF's targets are `route-target import evpn <rt>` and `route-target export evpn <rt>` in its block of `router bgp`, a VLAN's `route-target both <rt>` where the two are the same (Arista, "EVPN and VCS Commands").  `evpn`, `vpn-ipv4` and `vpn-ipv6` are read alike and written `evpn`: the tree keeps no address family, and a review line says so where no VLAN or VRF of the config has a VNI.  ⚠️ Up to 0.8.2 a VRF whose import and export targets were the same was written `route-target both <rt>`, which its block does not take. |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Supported (Wave C) | VARP: `ip address virtual X/M` is the interface's own address and its gateway, one record (`ip` and `virtual_gateway_address` both `X`); secondary trailer preserved via `is_secondary` flag.  A gateway that is the interface's own address is written that way, on one line.  ⚠️ Up to 0.8.2 the record had no address of its own, and seven targets wrote an address line with no address in it. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Supported (Wave C) | IPv6 VARP: `ipv6 address virtual` parses to the IPv6 address record. |
| `/anycast-gateway-mac` | Supported (Wave C) | Chassis-wide `ip virtual-router mac-address <MAC>` round-trips to `CanonicalIntent.anycast_gateway_mac`. |
| `/interfaces/interface/ipv4/address/virtual-gateway-mac` | Lossy (Wave C) | EOS only supports one chassis-wide virtual-router MAC; per-IP MAC overrides (Junos `virtual-gateway-v4-mac`) drop on render — cross-vendor sources carrying per-IP MACs surface a review banner so the operator can either consolidate to a single system-wide MAC or pick a vendor target that preserves per-IP overrides. |
| `/interfaces/interface/ipv6/address/virtual-gateway-mac` | Lossy (Wave C) | Mirror of the IPv4 case — EOS shares one system-wide MAC across IPv4 and IPv6 anycast. |
| `/routing/static-route/vrf` | Supported (#340) | Per-VRF static routes (`ip route vrf <NAME> …`) round-trip onto `CanonicalStaticRoute.vrf`; interface-nexthop (`… <iface>`, e.g. `Null0`) is supported too (#342). |
| `/interfaces/interface/config/type` | Lossy | EOS interface names don't encode speed; parser defaults `Ethernet<N>` to a `gig` speed-hint and target codecs that care about speed (e.g. Cisco's GigabitEthernet vs TenGigabitEthernet distinction) may emit less-specific prefixes. |
| `/evpn-type5-routes/route` | Lossy | Per-prefix records are a lossy-by-default extension point — no codec populates them today (would require route-map / policy-statement parsing). |
| `/snmp/v3-user/auth-passphrase` | Lossy | `snmp-server user … auth <proto> <value>` takes the operator's PASSPHRASE and EOS derives the localised key from it at commit, so a value that is already another agent's key cannot be re-derived: the render refuses it (review comment, no `snmp-server user` line) rather than feeding a digest through key derivation.  A source passphrase is portable and is emitted unchanged.  EOS's own ENGINE clause (`v3 localized <engineID> auth …`) IS parsed: the key is recorded as already-localised and re-emitted behind the same clause, since writing it into the bare passphrase slot would make EOS derive a key from a key.  Grammar per the EOS command reference; no committed fixture carries the clause. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is `snmp-server host <address> version 3 {noauth \| auth \| priv} <user>` (the grammar of the arista.eos Ansible collection's SNMP server resource), read back with its user and level, and written only beside an `snmp-server user` line of the same name in the output: otherwise it is a `!` comment line with `review:`, and the job is `partial`.  ⚠️ From 0.8.0 to 0.8.2 every `version 3` host line was a row, and before 0.8.0 it was read as a v2c host. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> informs version 2c <community>`, read and written so; an SNMPv3 inform is a row, since it is sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Supported | As IOS-XE: `snmp-server view all-objects iso included` and `snmp-server group <g> v3 <level> read all-objects` (with `write all-objects`), at the user's own level.  A user whose group grants it no access (it meets no entry of the group: a group the source does not declare, or no entry at its level or a weaker one, which RFC 3415 refuses every object) is written into its group, of which no entry it meets is declared, with no line, as the source had it.  Where the tree states no grant (an entry at the user's level that names no read view, a role the config defines), the user is written into its group under a `review:` line, and the job is `partial`.  Where the users of one group differ, no entry is declared that a user of no stated grant, or of no access, would meet, and a user that then meets less than its grant says so. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — the privacy value is refused with the user unless it is a portable passphrase or came from EOS itself; re-key the v3 user on the target.  MD5 and SHA-1 give a key shorter than AES-192 or AES-256 takes, and SHA-224 one shorter than AES-256's, and EOS extends it with the AES draft's method (an inference from Arista's AVD, which makes the localised keys an EOS config holds); a manager set for Cisco's method does not decrypt such a user.  So one from IOS-XE or FortiOS `aes256cisco` (Cisco's) is a `!` comment line with `review:` in place of the user, and the job is `partial`; from a platform whose method is not established, it is written under a `!` comment line that asks for a check on the device. |
| `/interfaces/interface/dot1q-native` | Unsupported | The sub-interface that takes the untagged frames of its port (IOS-XE `encapsulation dot1Q N native`, Junos `native-vlan-id N`): the codec writes no form for it, so the sub-interface is written for its tag alone and the job is `partial`.  ⚠️ Up to 0.7.7 it was left out with nothing said. |
| `/routing/bgp` | Unsupported | BGP neighbour tables / redistribution / address-families parse-and-ignore in v1. |
| `/routing/ospf` | Unsupported | OSPF areas / redistribution / per-interface cost tuning parse-and-ignore in v1. |
| `/access-list/{extended,standard,ipv6}` | Unsupported | Tier 3 — auto-translating ACL semantics across vendors risks shipping subtly-permissive rules. |
| `/system/timezone` | Supported | `clock timezone <name>`, a name of the tz database (Arista, "System Clock and Time Protocols"); the last such line is the zone.  A value of another shape (`PST`) is a row and no zone.  Whether EOS takes every name of the database is not established; such a name is written as it stands. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  It is written as it stands only from a config of EOS.  From another platform the account is given `role network-admin` at privilege 15 and `role network-operator` below it, chosen from the privilege level; the source's role is not carried.  An account in a role the source config defines is written under a `review:` line onto EOS, since what the role grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `aruba_aoss` (bidirectional)

A banner -- printed as a double-quoted string across lines, ended by
the first quote no backslash escapes -- is text and is not read as
configuration, by the parser or the deployment detector.  One with no
end, with text after its closing quote, or with a line that ends in a
form feed or the like is refused, and so is a later line with an odd
number of quotes (the quote a banner's own text held ended it early);
a text whose quotes leave no such line is not seen (see
[`vendors/aruba_aoss.md`](vendors/aruba_aoss.md) § "A banner is
text").

An address on a port or a LAG of another vendor (a routed port, a
routed aggregate) is written in the port's stanza with a `; review:`
line ahead of it, which says to move it to a VLAN: AOS-S configures
an address in a VLAN, on a loopback or on the OOBM port.  The job is
`partial` (see [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md)
§ "Lossy paths").

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Parses + renders the global `router vrrp` / `ipv4 enable` / `exit` context (a group of a switch that does not enable VRRP for IPv4 is left out, in a left-out row; ⚠️ up to 0.8.2 the context was not read, and the renderer wrote `router vrrp` alone, which runs no group) + `vrrp vrid <N> / owner\|backup / virtual-ip-address <Y>` (a line an address) `/ priority / advertise-interval / no preempt-mode / enable` inside `vlan N` stanzas, as HPE's AOS-S 16.11 guide has them (preemption is on by default; ⚠️ up to 0.8.2 one address was written, `preempt` for `preempt-mode`, no interval, and an `authentication` line AOS-S does not have) (AOS-S binds VRRP to the SVI's VLAN, not the L3 interface).  The VLAN interface of any grammar is one: `Vlan<id>` (IOS-XE, NX-OS, EOS), `vlan <id>` (AOS-CX) or `vlan<id>` (OS10), in any letter case; one that is shut down is not written, its groups with it, under a `; review:` line.  ⚠️ Up to 0.7.7 the renderer looked for `Vlan<id>` alone, and the groups of an OS10 VLAN interface were dropped. The `vrrp vrid` header carries **no** `ip` prefix per the AOS-S 16.10 CLI reference; the legacy `ip vrrp vrid` form is still accepted on parse. `owner` maps to the canonical priority 255 (the RFC 5798 address-owner value — the full 0-255 range is now representable, and render inverts 255 back to `owner`).  IETF VRRP only, and only in a VLAN: a group of another protocol (HSRP, CARP) is not written, and a `; review:` line in the VLAN says so; a group on an interface that is not a VLAN's is not written, and a `; review:` line in the interface's stanza says so, which holds the job `partial` (⚠️ up to 0.8.2 nothing said so).  No tracked interface and no virtual MAC is written (`…/group/{track-interfaces,virtual-mac}`, lossy).  ⚠️ Up to 0.7.7 the group was declared supported. |
| `/interfaces/interface/config/vrf` | Lossy (warn) | AOS-S has no VRF.  A management port that lands on `oobm` is written in the out-of-band context, which HPE documents as a management plane apart from the data plane, so the port stays apart as its management VRF kept it; any other interface is written without its VRF. |
| `/interfaces/interface/config/mtu` | Lossy (warn) | AOS-S sets the frame size of a VLAN (`jumbo`) or of the whole switch, not of a port: an interface's MTU is not written. |
| `/interfaces/interface/dhcp-client` | Lossy (warn) | AOS-S spells a DHCP client `ip address dhcp-bootp` in a VLAN (or in `oobm`), which the codec reads in a VLAN and writes in both.  One on an interface that is not a VLAN's, or beside a static address, is not written, and a review line in the stanza says so, which holds the job.  Up to 0.8.2 it was not written at all. |
| `/interfaces/interface/dhcp-client-v6` | Lossy (warn) | A VLAN that takes its IPv6 address from the network (`ipv6 address dhcp full`, `ipv6 address autoconfig`) is read and written.  Beside a static global address, and on an interface that is no VLAN, the client is not written and a review line says so.  `oobm` is written the DHCPv6 client, as a 2930M prints it.  For `autoconfig` in `oobm`, on a loopback, and for an address from a delegated prefix a row of the job names the interface.  Each holds the job `partial`. |
| `/interfaces/interface/dot1q-vlan` | Lossy (error) | AOS-S routes on a VLAN and has no form for a routed sub-interface (Cisco `encapsulation dot1Q N`, Junos `unit N vlan-id`, a VyOS `vif`, a FortiOS, OPNsense or RouterOS VLAN interface on a port).  One is written as the VLAN of its tag, tagged on its port, with its addresses and VRRP groups, and is that VLAN's `Vlan<tag>` to every DHCP pool and route of the output; a port the output tags in a VLAN and lists untagged in none is taken out of VLAN 1, as every such port is.  A VLAN of AOS-S is the switch's, not the port's, and a warning of the job says so.  A sub-interface is refused under a `; review:` line where it has two tags, takes its port's untagged frames, is disabled, carries VLAN 1, carries a VLAN the config also has as a network of its own or as another sub-interface, or rides on no port AOS-S can tag; one in a VRF is written without it, as every interface is.  The VLAN the IOS XR parser makes of the tag of such a sub-interface is not written unless something written carries it (up to 0.7.7, an empty `vlan <id>` stanza).  Its name and description are not written.  The job is `partial` for any sub-interface.  A VLAN interface its parser links to its VLAN (RouterOS, OPNsense) is written as that VLAN by the record's id, never by a number in its name: a RouterOS `vlan10` may carry VLAN 20.  AOS-S calls a VLAN that has a label by it, and a RouterOS or FortiOS VLAN interface is then found by the label it shares with its VLAN, whether or not the job kept its parent; one that nothing links to a VLAN (an OPNsense device whose VLAN has a `<descr>`, one a port-map entry named for no VLAN) is refused under a `; review:` line.  A unit of a port with no tag (every OS10 sub-interface, whose parser reads none) is not written, and a `; review:` line and a warning say so where it holds an address, a VRRP group, a description or an MTU; the warning holds the job `partial`, with no devices declared as well.  ⚠️ Up to 0.7.7 the path was declared unsupported, a sub-interface, with a tag or without, was written `interface <port>.<unit>`, a line AOS-S has no form for, and a VLAN interface's VLAN was read from its name.  See [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md#a-sub-interface-is-the-vlan-of-its-tag). |
| `/interfaces/interface/dot1q-native` | Unsupported | Which routed sub-interface takes the untagged frames of its port (IOS-XE `encapsulation dot1Q N native`, Junos `native-vlan-id N` with the unit of that `vlan-id`): AOS-S writes a routed sub-interface as a VLAN tagged on its port, and has no form for one that also takes the port's untagged frames.  Such a sub-interface is left out under a `; review:` line. |
| `/interfaces/interface/dot1q-inner-vlan` | Unsupported | The inner 802.1Q tag of a Q-in-Q sub-interface (Cisco `encapsulation dot1Q N second-dot1q M`, Junos `vlan-tags outer N inner M`) has no form on AOS-S, whose VLAN is one tag.  Such a sub-interface is left out under a `; review:` line. |
| `/interfaces/interface/address-beside-sub-interfaces` | Lossy (warn) | A port's own address beside its sub-interfaces (an EOS or IOS-XE routed port with units): AOS-S has no sub-interface, so the address is written on the port and each sub-interface as a VLAN of the switch (`/interfaces/interface/dot1q-vlan`), and nothing is beside it. |
| `/system/{domain,dns-server,ntp-server,syslog-server}` | Supported | The management plane (HPE, ArubaOS-Switch 16.08 Management and Configuration Guide): `ip dns domain-name`, `ip dns server-address priority <1-3>`, the time servers the switch polls, and `logging <ip>`.  The parser reads each resolver and SNTP server by its priority (a second line for a priority, which the switch refuses, is not read), the SNTP servers where SNTP is in unicast mode and `timesync` selects it, and the NTP servers where `timesync ntp`, `ntp unicast` and `ntp enable` are stated; a time server the switch does not poll is left out and said, and one of an NTP client in broadcast mode, its default, is not translated, no HPE page saying whether such a client polls it.  The renderer writes the time servers in SNTP form, with `timesync sntp` and `sntp unicast`.  A fourth resolver or time server, a seventh syslog server, a value that is no address AOS-S can be given there (a name, the unspecified address, a link-local address whose scope names no VLAN) and an IPv6 syslog server are each a `; review:` line and a warning, and the job is `partial`.  The zone is the next row.  ⚠️ Up to 0.7.7 every resolver and time server was written at priority 1 with no `sntp unicast`, the domain was written while its path was declared unsupported, and no `ntp server`, `ip dns domain-name` or `logging` line was read.  See [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md). |
| `/system/timezone` | Supported | `time timezone <minutes>`, an offset from UTC in minutes, east of UTC positive, and `time daylight-time-rule <rule>` for summer time, a named rule of its own; no name of the tz database is taken (two committed inputs print `time timezone 60` beside `time daylight-time-rule western-europe`, as an answer on HPE's community forum gives for Poland; HPE's configuration guide was not read for this).  An offset in whole hours, -12 to +14, with no `time daylight-time-rule` in the config is read as the database's fixed zone of that offset (`-300` is `Etc/GMT+5`).  An offset kept with a daylight-time rule (which zone keeps that rule is not read from it), one that is no whole number of hours or past those hours, and any other form, is a row and no zone, and the rule is a row of its own; the last line is the zone.  Written after the management plane: UTC and a fixed offset in minutes (`time timezone -300`); any other name is a comment line that holds the job (§ C), since no daylight-time rule is derived from a name here.  Not established: the range of minutes AOS-S takes, and whether it takes +14 hours (`840`).  ⚠️ Until 2026-12-06 the line was a row and nothing more, and a zone from another platform was in no AOS-S output. |
| `/dhcp-servers/pool` | Supported | The switch's own DHCP server (HPE, ArubaOS-Switch Management and Configuration Guide, "DHCPv4 server"): a `dhcp-server pool` stanza for each pool after the static routes, as a 2930F prints one, `dhcp-server` in the stanza of the VLAN that serves it, and `dhcp-server enable` last.  A VLAN serves a pool where its stanza holds an address of the pool's network and stands for the pool's interface (`Vlan<N>`, or a name that encodes the VLAN's id, such as a Junos `irb.<N>`; a routed sub-interface or a VLAN interface is written as its VLAN, `/interfaces/interface/dot1q-vlan`); a pool on any other interface is written with a `; review:` line, and the switch serves it only to clients a DHCP relay forwards to it.  What AOS-S cannot be given as the tree has it -- a pool with no network or range, which the switch discards; a pool that states no whole range, given the addresses it hands out less the output's own; a lease not in whole minutes or past 99 days; a gateway or DNS server that is not IPv4, DNS servers past eight; a domain that cannot stand between AOS-S's quotes -- is a `; review:` line and a warning of the job.  The parser reads the stanzas back.  ⚠️ Up to 0.7.7 a pool was written only as a `;` comment, and the path was declared unsupported.  See [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md). |
| `/dhcp-servers/pool/more-ranges` | Supported | Every run a pool's `range` lines hand out is read and written (ranges that meet or overlap are one run): the largest is the pool's range, and each is a `range` line of the pool.  A run that states one end, is outside the network or shares an address with a range written before it is not written; a `; review:` line says so.  ⚠️ Up to 0.8.2 a pool of several ranges was read as its first, and a row said the others. |
| Fields of records the codec does not write: `/routing-instances/instance/*`, `/vxlan-vnis/{vlan-id,mcast-group,flood-list}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac`, `/evpn-type5-routes/route` | Unsupported | No VRF, VNI, virtual gateway or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/interfaces/interface/vrrp-groups/group/advertisement-interval` | Lossy (warn) | AOS-S takes an `advertise-interval` of 1 through 40 seconds.  A longer one is not written, the group keeps the default of 1, and a `; review:` line says so. |
| `/interfaces/interface/vrrp-groups/group/authentication` | Unsupported | AOS-S has no VRRP authentication: the group is written without its key, under a `; review:` line that shows no value. |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Unsupported | AOS-S has no anycast-gateway grammar (campus L2/L3 codec). |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | Same as IPv4 — no native anycast grammar. |
| `/anycast-gateway-mac` | Unsupported | AOS-S has no chassis-wide anycast MAC concept. |
| `/routing/static-route/metric` | Supported | A route's administrative distance is `distance <N>` on every route form the render writes (an address, `vlan <id>`, `blackhole`), and the parser reads it back; AOS-Switch takes 1 to 255, default 1 (Aruba Central, "Configuring Routing").  ⚠️ Up to 0.7.7 it was declared lossy, while the render wrote it. |
| `/routing/static-route/vrf` | Unsupported | AOS-S has no VRF (HPE's routing guide names none): a route in a VRF is left out under a `; review:` line rather than written into the switch's one table. |
| `/routing/static-route/interface` | Lossy (error) | AOS-S takes an address, `vlan <id>`, `reject` or `blackhole` as a next hop.  A route out a VLAN interface is written `vlan <id>`; a route out any other interface is left out under a `; review:` line.  The job is `partial` for any route out of an interface, since the matrix reads the field and not its value. |
| `/routing/static-route/discard` | Supported | A route that discards is written `blackhole`, at its `distance`, and the parser reads it back.  ⚠️ Up to 0.8.2 it counted as a route out of an interface, and made the job `partial`. |
| `/interfaces/interface/config/type` | Lossy | AOS-S does not declare IANA `ifType`; codec infers type from interface-name shape (bare number → ethernet, `Trk` → port-channel, `Vlan` → l3ipvlan, `loopback<N>` → softwareLoopback). |
| `/filter/rule` | Unsupported | AOS-S access-lists are Tier 3 (informational) and not yet auto-rendered. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `snmpv3 user "<n>" auth <proto> "<value>"` takes the operator's passphrase and AOS-S derives the localised USM key from it, so a value that is already another agent's key cannot be re-derived: the render refuses it (review comment, no `snmpv3 user` line, and the `snmpv3 group` binding drops with it) rather than deriving a key from a key.  A source passphrase is portable and is emitted unchanged. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — refused with the user unless it is a portable passphrase or came from AOS-S itself; re-key the v3 user on the target. |
| `/snmp/v3-user/auth-protocol` | Lossy | AOS-S's `snmpv3 user` names `auth md5` and `auth sha` (SHA-1) and no SHA-2 (Aruba, AOS-S Management and Configuration Guide; the grammar the parser was written from, observed on 2930F and 3810M).  A user of a SHA-2 is a `;` comment line with `review:` in place of the user and of its `snmpv3 group` line, and the job is `partial`.  ⚠️ Up to 0.8.2 the protocol was written as the source named it (`auth sha256` and the like), a keyword the syntax does not name. |
| `/snmp/v3-user/priv-protocol` | Lossy | AOS-S's `snmpv3 user` names `priv des` and `priv aes` (AES-128).  The guide says that non-standard algorithms such as 3-DES are not supported, and names no AES-192; AES-256 is listed for SNMPv3 from 16.10.0011, but the syntax gives no keyword for it.  A user of any of the three is a `;` comment line with `review:` in place of the user and of its `snmpv3 group` line, and the job is `partial`.  ⚠️ Up to 0.8.2 the protocol was written as the source named it (`priv 3des`, `priv aes192`, `priv aes256`). |
| `/snmp/v3-user/group` | Lossy | AOS-S has four SNMPv3 groups, `managerpriv`, `managerauth`, `operatorauth` and `operatornoauth`, and no way to add one (AOS-S Management and Configuration Guide, "Group access levels").  A user's group from AOS-S is written as it was.  A group of any name from another platform is the operator's and reads what that platform gives it, so it is not bound by its name: the user is put in the group that gives what its source group grants, as near as the switch has one (`/snmp/v3-user/group-access`), and where that is not the grant, or there is none, a `;` comment line with `review:` names the four, and the job is `partial`.  ⚠️ Up to 0.8.2 the source's group was written by its name, a group the switch does not have; up to this release a user from another platform was in no group. |
| `/snmp/trap-host/v3-user` | Lossy | A trap host sent SNMPv3 notifications as a user is three lines, each naming the next (HP ProCurve Management and Configuration Guide, "Configuring SNMPv3 notification"): `snmpv3 notify "v3-traps" tagvalue "v3-traps"`, once, then for each host `snmpv3 targetaddress "v3-trap-<n>" params "v3-trap-<n>" <address> taglist "v3-traps"` and `snmpv3 params "v3-trap-<n>" user "<user>" sec-model ver3 message-processing ver3 {noauth \| auth \| priv}`, after the users, read back with its user and level.  It is written beside a user the output writes, at a level the user's protocols reach (`auth` needs an authentication protocol, `priv` a privacy protocol as well), at an IPv4 address; any other host is a `; review:` comment line naming the host and the user, and the job is `partial`.  Up to 0.8.2 every such host was that comment. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> community "<community>" inform`, read and written so; a line that states `retries` or `timeout` after it is a row (the tree holds neither), and so is an `snmpv3 notify` entry of `type inform`, since an SNMPv3 inform is sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Lossy | AOS-S has four SNMPv3 groups and no way to add one (AOS-S 16.10 and 16.11 Management and Configuration Guide, "Group access levels"): `managerpriv` and `managerauth` read every object and write every object but `vacmContextTable`, `vacmAccessTable` and `vacmViewTreeFamilyTable`; `operatorauth` and `operatornoauth` read every object but the security MIB, the TFTP mode, the USM user table, the community table and those three tables, and write the `samplingProbe` MIB.  A user from another platform whose group reads and writes every object is put in the manager group of its level (`managerpriv` with privacy, `managerauth` without), with no line: no group of the switch writes the three tables.  One whose group reads every object is put in the operator group of its level, under a `;` comment line with `review:`, since no group reads every object and writes nothing; so is a user with no authentication, which only `operatornoauth` takes.  One whose group grants it no access, or whose grant the source states in no form the tree carries, is in no group, under a `review:` line: what the switch gives a user in no group is not in HPE's guide.  The job is `partial` wherever a line is written.  What AOS-S's own groups grant is not read, since none reads or writes every object: a user from AOS-S is said on a target that declares a grant. |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported | VXLAN not modelled — AOS-S is a campus L2/L3 codec. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written as the operator account.  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  AOS-S has two accounts, `manager` and `operator`, and chooses between them by the privilege level (15 is `manager`) from any source; a role the source names is not carried. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `juniper_junos` (bidirectional)

A DHCP pool is written as an `access address-assignment pool` and a
`dhcp-local-server` group that binds its interface: unit 0 of a
device (`ge-0/0/1.0`), or the unit the tree names; read back, unit 0
is the device's own record, as the parser keeps it.  A pool the
source states no range for is written as its network, which Junos
hands out itself.  One that states one end of its range is written
from that end to the other end of its network's hosts, less the
addresses the output gives its own interfaces, under a `# review:`
line, since Juniper's reference of `range` does not say what a range
with one end is.  One that can be given no address (no network and
not both ends of a range, a range outside its network, no address
left) is a `# review:` line in place of its lines.  One from another
vendor that states both ends of its range and no network is written
with the network of the address of its interface that holds the
range, under a `# review:` line, and is not written, with one, where
no address of its interface holds it.  Each review line is a warning
of the job too.  A pool with several ranges is read as
the runs they make, the largest being the pool's range and the
others held beside it; what a pool excludes
(`excluded-address`, `excluded-range`, the older `exclude-address`)
is taken out of it, with the device's own addresses, and a row names
a pool its exclusions empty, or state in a form that cannot be
read (see
[`vendors/juniper_junos.md`](vendors/juniper_junos.md)).

A static route is read from `routing-options static` and from
`routing-options rib inet.0` / `rib inet6.0` (`rib
<instance>.inet.0` / `<instance>.inet6.0` in a routing instance),
and an IPv6 route is written under `rib inet6.0`, where Junos holds
one; a static route of any other table is left out, with a row, and
the job is `partial`.
⚠️ Up to 0.7.7 no `rib` line was read -- such a route was lost on
every target, with nothing said -- and an IPv6 route was written
under `routing-options static`.

A route's distance is its `preference`: a qualified next hop's own
(`qualified-next-hop <address> preference <n>`), else the route's
(`route <dest> preference <n>`), else the table's (`static defaults
preference <n>`); beside a next hop that states one, a next hop that
states none is given Junos's default, 5.  The render writes the next
hops at a destination's lowest distance as `next-hop` with one
`preference` line, and each other as a `qualified-next-hop`, so that
a floating route stays the backup.  ⚠️ Up to 0.7.7 no preference
was read or written, and a floating route came out on Junos as a
second next hop of the same preference.

| Path | Class | Reason |
|---|---|---|
| `/dhcp-servers/pool/more-ranges` | Supported | Every run a pool hands out is read and written: its ranges (`range <R> low|high`; ranges that meet or overlap are one run), less what it excludes.  The largest is the pool's range, written as `range r1`, and the others `r2` and on, in address order.  ⚠️ Up to 0.8.2 a pool of several runs was read as its largest, and a row said the others. |
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Parses + renders `set interfaces irb unit N family inet address X vrrp-group <N> { virtual-address Y, priority, preempt }`.  IETF VRRP only: a group of another protocol (HSRP, CARP) is not written, and a `# review:` line in its unit says so, which holds the job `partial` (⚠️ up to 0.8.2 nothing stood in its place).  A group's IPv4 virtual IPs are written under an IPv4 address of its unit, and where the unit has none, a `# review:` line says they are not written (its IPv6 ones: next row).  Each group is written under ONE address of its unit: the first whose subnet holds one of its virtual IPs, else the unit's first address, with a `# review:` line and a warning where the unit has another address (the tree does not keep which address a group was under).  No virtual MAC is written (`…/group/virtual-mac`, lossy).  `set protocols vrrp version-3` is read as version 3 on every group of the config (`…/group/vrrp-version`); a group of a config without it holds none.  `set protocols vrrp version-3` is written where as many groups state version 3 as version 2, or more; a group of the other version, or of none beside it, is written under a review line, and under `version-3` no key is written (RFC 5798 gives version 3 no authentication), with a review line; a group of version 2 runs Junos's own, not established (lossy).  Under `version-3` a group's interval is written `fast-interval`, in milliseconds (Juniper's "Configuring VRRP": `advertise-interval` does not set it there); one longer than the 40,950 milliseconds it takes is a `# review:` line that names it, which holds the job `partial`.  The parser reads a `fast-interval` of whole seconds, and names in a row one that is not.  A key is written `authentication-type simple` or `md5` with its `authentication-key`; one in the form Junos stores it (`$9$...`) is written back to Junos as it stands, and is not the key to any other platform, which is given a comment line in its place.  A key longer than Junos takes (8 characters for `simple`, 16 for `md5`) is a `# review:` line.  ⚠️ Up to 0.8.2 a plain key was written `authentication-type plain`, which Junos does not have, and EOS, IOS-XE, NX-OS and RouterOS were given the stored form as the key itself.  ⚠️ Up to 0.7.7 every group was written under every address of its unit.  ⚠️ Up to 0.7.7 the group was declared supported, and this row said IPv6 (`vrrp-inet6-group`) was wired: it is not (next row). |
| `/interfaces/interface/vrrp-groups/group/virtual-ipv6s` | Lossy (warn) | An IPv6 virtual IP is written in a `vrrp-inet6-group` under an IPv6 address of the interface, as Juniper documents IPv6 VRRP; a link-local one is its `virtual-link-local-address`.  Where the interface has no IPv6 address it is not written, under a review line that holds the job; so is a second link-local virtual IP, an interval past 40 seconds, and an authentication (Juniper documents it for IPv4 groups only).  The parser reads a `vrrp-inet6-group` into the group of its id, and names in a row what it does not read.  ⚠️ Up to 0.8.2 no `vrrp-inet6-group` was read and nothing said so, and an IPv6 virtual IP was written as `virtual-inet6-address` in the IPv4 group. |
| `/interfaces/interface/vrrp-groups/group/description` | Lossy (warn) | Juniper's syntax of a VRRP group has no description: the group is written without the source's.  ⚠️ Up to 0.8.2 a `description` was written in the group. |
| `/interfaces/interface/tunnel-type` | Lossy (warn) | Junos states a tunnel's type by the name of its interface (`gr-` GRE, `ip-` IP-in-IP, `st0` IPsec) and writes no type otherwise: a tunnel whose name does not have that form is written without its type. |
| `/interfaces/interface/{tunnel-source-address,tunnel-destination}` | Supported | `tunnel source <address>` and `tunnel destination <address>` under a `gr-` or `ip-` unit, IPv4 or IPv6 (IPv6 ends on MX routers from 17.3R1; QFX and EX take an IPv4 outer address only).  A destination that is a host name, or a tunnel under a name that is not a `gr-` or `ip-` device, is a `# review:` line.  Any other statement of the block is a row.  ⚠️ Up to 0.8.2 neither end was read or written, and no row said so. |
| `/interfaces/interface/tunnel-source-interface` | Unsupported | Juniper's `tunnel (Interfaces)` statement page says an interface name may stand for the source address, and shows no such line: such a source is a row, and from another platform a `# review:` line. |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Supported (Wave C) | One-line `set interfaces irb unit N family inet address X virtual-gateway-address Y` stores both pieces on the same `CanonicalIPv4Address` record. |
| `/interfaces/interface/dhcp-client-v6` | Supported | `family inet6 dhcpv6-client` with the three statements Juniper calls mandatory: `client-type stateful` for an address from a DHCPv6 server or `client-type autoconfig` for one from a router's advertisements, `client-ia-type ia-na`, `client-identifier duid-type duid-ll`.  The type is read; the block's other statements are not, and a row names them, as it does the options of the IPv4 client (`family inet dhcp`).  Beside a static address it is a review line, which holds the job.  OPNsense's `track6`, `6rd` and `6to4` have no form there and are a review line each.  ⚠️ Up to 0.8.2 the block was written without its statements, and a client by advertisement not at all. |
| `/interfaces/interface/ipv4/address/virtual-gateway-mac` | Supported (Wave C) | Per-IRB-unit `virtual-gateway-v4-mac M` populates the per-address MAC override. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Supported (Wave C) | IPv6 form: `family inet6 address X virtual-gateway-address Y`. |
| `/interfaces/interface/ipv6/address/virtual-gateway-mac` | Supported (Wave C) | `virtual-gateway-v6-mac M`. |
| `/routing/static-route/vrf` | Supported (v0.2.0) | `set routing-instances <NAME> routing-options static route <dest> next-hop <gw>` harvests onto `CanonicalStaticRoute.vrf` and renders back out (the routing-instances dispatcher now descends into `routing-options static`).  Top-level `set routing-options static route` lines round-trip with `vrf=""`.  next-hop form only — a route of `rib <NAME>.inet.0` and `rib <NAME>.inet6.0` is read the same way (an IPv6 one is written there), and a static route of another table is left out with a row; a `discard` route is read and written as in the global table, and `reject` / `receive` routes are left out with a row (⚠️ up to 0.7.7 no `rib` line was read); a VRF implied solely by a static route does not materialise an empty routing-instance. |
| `/routing/static-route/discard` | Supported | A route that discards (`discard`) is read and written with its `preference`, in the global table and in a routing instance, and a route to `Null0` from another vendor is written so.  ⚠️ From 0.8.0 to 0.8.2 a `discard` route was left out with a row, and a route to `Null0` was left out as a route out of an interface. |
| `/routing/static-route/discard/beside-a-next-hop` | Unsupported | Juniper documents `discard` and `next-hop` as forms of a route and does not say whether one route takes both, so a route that discards beside a next hop of the same destination (a floating discard) is left out under a `# review:` line, its next hops written, and the job is `partial`. |
| `/system/timezone` | Supported | `set system time-zone <name>`: a name of the tz database, or Junos's `GMT±N` (POSIX: `GMT+1` is an hour behind GMT; -14 to +12), read as the database's `Etc/GMT±N` and written back as `GMT±N` (Juniper, "Configure the Time Zone").  An abbreviation (`PDT`), or an offset Junos does not take, is a row and no zone.  A config that states none gives the output none, and Junos keeps its default, UTC. |
| `/anycast-gateway-mac` | Lossy (warn) | Junos states a gateway's MAC on its IRB unit and has none for the switch: the MAC a source sets once (Arista, NX-OS) is written on each unit that has a gateway, as its `mac` where the gateway is the unit's own address (Juniper's edge-routed fabric), else as its `virtual-gateway-v4-mac` / `-v6-mac`, and nowhere where no address has one.  The `mac` of an IRB unit is read as such a gateway where its VLAN has a VNI, and is a row otherwise.  ⚠️ Up to 0.8.2 the switch's MAC was not written, an own-address gateway came out as `address X/M virtual-gateway-address X`, and `mac` was not read. |
| `/interfaces/interface/subinterfaces/subinterface` | Lossy | Unit 0 collapses into the parent, unless it carries a tag (`unit 0 vlan-id N` under `vlan-tagging`): then it is `<parent>.0`, beside a parent that keeps its own lines, and onto another vendor it is named by its tag (`Ethernet1.54`); a tagged unit 0 with `family ethernet-switching` is left out, with a row.  A unit of another kind -- one that states a family other than `inet`, `inet6`, `iso` and `mpls` (`bridge`, `ccc`, `vpls`, `ethernet-switching` above unit 0 under `flexible-ethernet-services`), or an `encapsulation` and no inet family (`vlan-bridge`, `vlan-ccc`) -- is left out, with a row; a port's `encapsulation`, and a routed unit's, are said in a row.  Units 1+ materialise as distinct `<parent>.<unit>` interfaces, and per-unit 802.1Q tagging (`unit N vlan-id`) is captured on `/interfaces/interface/dot1q-vlan` (GAP 7 — round-trips), and an inner tag (`vlan-tags outer N inner M`) on `/interfaces/interface/dot1q-inner-vlan`; the device is written `vlan-tagging`, `stacked-vlan-tagging` or `flexible-vlan-tagging` as its units need. From another vendor, a unit numbered above 16,384 (Juniper's range for `unit`) is written as the unit of its tag (of two tags, its inner tag), and one with no tag holds the job. A unit whose tag statement matches more than one tag (a range, a list, a TPID other than 0x8100) is left out, with a row. Per-unit subinterface attributes beyond the address + 802.1Q tags remain unmodelled. |
| `/groups` | Lossy | Apply-groups inheritance is wired for the dispatch surface (system / login / interfaces / protocols / SNMP / routing-options / routing-instances / vlans); group bodies for unsupported surfaces (policy-options, firewall filters, RADIUS server options) parse-and-ignore. |
| `/routing-instances/instance/instance-type` | Lossy (warn) | Junos has two types for what another platform calls a VRF: `vrf`, for which Juniper requires a `route-distinguisher` and import and export policies (or a `vrf-target`), and `virtual-router`, which needs none of them.  A VRF of another platform with no route distinguisher, no route target and no VNI of its own is written `virtual-router`; any other is written `vrf`, and a `# review:` line says which of the two it lacks, which holds the job `partial`.  A config of Junos keeps the type it states.  A VRF an interface or a static route is in and the config does not define is an instance of the output too.  ⚠️ Up to 0.8.2 every VRF was written `vrf`, and an interface of a VRF the config does not define was in no instance, its addresses in the global table. |
| `/routing-instances/instance/rt-imports`, `/rt-exports` | Lossy (warn) | A `vrf-target` states one route target for both directions, or one for `import` and one for `export`.  Of a VRF with more, one is written -- a target the VRF both imports and exports, else its first -- and a `# review:` line names the others, which holds the job `partial`: state every target of the instance in `vrf-import` and `vrf-export` policies.  ⚠️ Up to 0.8.2 a `vrf-target` line was written for each, of which Junos keeps the last, in jobs that said `completed`. |
| `/evpn-type5-routes/route` | Lossy | Per-prefix records lossy-by-default — VRF-property model uses `CanonicalRoutingInstance.l3_vni`; explicit per-prefix lists not populated by any codec today. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `authentication-key` holds the value Junos itself stored for one of its own keys, so a key produced by another agent cannot be written there: the render refuses it (review comment, and the user's VACM `security-to-group` binding is dropped with it) rather than emitting a key that authenticates nobody.  A source PASSPHRASE is portable and is routed through `authentication-password`, from which Junos derives the key on commit, and the parser reads that leaf back.  The parser also records WHICH leaf carried the value, so a Junos config that stores a passphrase in `authentication-password` now classifies as portable and migrates, instead of failing closed because the kind was inferred per-codec. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — a foreign privacy key is refused with the user, and a portable passphrase is routed through `privacy-password` instead of `privacy-key`. |
| `/snmp/v3-user/priv-protocol` | Lossy | Junos's privacy statements are `privacy-des` (deprecated in 24.2), `privacy-3des`, `privacy-aes128` and, from 24.2R1 on the platforms Juniper lists, `privacy-aes256` (Juniper, the `junos-conf-snmp` YANG module of 21.4R1 and of 24.2R1); its authentication statements are `authentication-md5`, `authentication-sha` and, from 21.1R1, `authentication-sha224` to `authentication-sha512`.  Junos has no AES-192: a user of it is a `#` comment line with `review:` in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 such a user was written `privacy-aes192`, which Junos does not have.  MD5, SHA-1 and SHA-224 give a key shorter than AES-256 takes, and the two methods of extending it in use (Cisco's and the AES draft's) do not decrypt each other's users; no Juniper page found says which Junos uses, so a user from another platform with such a pair is written under a `#` comment line that asks for a check on the device, and the job is not held. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is the four statements Junos sends one through: a `snmp v3 target-address` with a `tag-list` and its `target-parameters` (`message-processing-model v3`, `security-model usm`, the level, the user as `security-name`), a `snmp v3 notify` entry of `type trap` whose tag is on the list, and a `vacm access` entry of the user's group whose `notify-view` is every notification (`snmp view ... oid .1 include`), as a Cisco `version 3` host line gives its group.  It is written only beside a user the output writes in a group; otherwise it is a `#` comment line with `review:` naming the host and the user, and the job is `partial`.  Read back only where every statement of a host is one the parser reads and the device sends the host something; an `inform`, a port other than 162, a routing instance or a notify filter keeps the host's statements rows. |
| `/snmp/trap-host/inform` | Unsupported | A host sent v1/v2c informs is a `review:` comment, not a host, and the job is `partial`: a trap group sends its targets traps, and Junos sends an inform only through SNMPv3 (`type inform`), of which the tree holds none. |
| `/snmp/v3-user/group-access` | Supported | Declared as `set snmp v3 vacm access group <g> default-context-prefix security-model usm security-level <level> read-view all-objects` (and `write-view all-objects` where it writes) beside `set snmp view all-objects oid .1 include`.  A user whose group grants it no access (it meets no entry of the group: a group the source does not declare, or no entry at its level or a weaker one, which RFC 3415 refuses every object) is written into its group, of which no entry it meets is declared, with no line, as the source had it.  Where the tree states no grant (an entry at the user's level that names no read view, a role the config defines), the user is written into its group under a `review:` line, and the job is `partial`.  Where the users of one group differ, no entry is declared that a user of no stated grant, or of no access, would meet, and a user that then meets less than its grant says so; a user in no group is written under one too.  Between two Junos configs no line is written: from Junos no stated grant means the group grants the user nothing to read, which the output keeps. |
| `/interfaces/interface/dot1q-native` | Supported | A routed device's `native-vlan-id N` names the unit of `vlan-id N` that takes its untagged frames; it is read onto that unit and written back with `flexible-vlan-tagging`, and reaches IOS-XE as `encapsulation dot1Q N native`.  A `native-vlan-id` that names no unit of one tag is not translated, with a row.  Every other target reports `/interfaces/interface/dot1q-native` unsupported, and the job is `partial`. |
| `/routing/bgp` | Unsupported | BGP / IS-IS / OSPF / MPLS stanzas parse-and-ignore in v1; Junos routing-options grammar warrants a dedicated follow-up. |
| `/firewall/filter` | Unsupported | Junos firewall filters (family / term / from / then) are Tier 3 — distinct from ACL models in other codecs. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written with `class read-only` (with `class operator` for a user of the RouterOS group `write`).  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  A login class is written as it stands only from a config of Junos.  From another platform the account is given `super-user` at privilege 15 and `read-only` below it (`operator` for a user of the RouterOS group `write`), chosen from the privilege level; the source's role is not carried.  An account in a login class the source config defines is written under a `review:` line onto Junos, since what the class grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `fortigate_cli` (bidirectional) — L2/L3 layer only (firewall policy is Tier 3, never translated)

A quoted value printed over several lines -- a certificate, a private
key, a replacement message's HTML -- is read whole, up to
the line whose quote no backslash escapes, and none of its lines is
read as configuration: not by the parser, not by the Tier-3 detector,
and not for the release.  One that no later line ends, or with a line
that ends in a form feed or the like, is refused (see
[`vendors/fortigate.md`](vendors/fortigate.md) § "A quoted value of
several lines").  Such a value reaches every target on one line (§ C1).

An entry ends at its `next`, and a block at its `end`, which ends
the entry open in the block as well and keeps it, as FortiOS's own
description of the command says.  A text that stops inside a block --
a paste cut short, or a block whose `end` was lost -- is refused, in
words that name the line of the block at the top that is open, as is
an `edit` inside an entry that no `next` has ended (see
[`vendors/fortigate.md`](vendors/fortigate.md) § "Where a block
ends").  Until 2026-12-03 an entry left open at the end of the text was
dropped, and an entry an `end` closed was dropped, with nothing said.

The resolvers are read from and written to the four slots of
`config system dns`, two a family: `set primary` and `set
secondary` take an IPv4 address, `set ip6-primary` and `set
ip6-secondary` an IPv6 one, and a slot printed as `0.0.0.0` or `::`
holds none.  A resolver after the second of its family, a value
that is no address and the unspecified address are not written and
are said in a `# review:` line, and so is a source that asks an
IPv6 resolver before an IPv4 one, since which family FortiOS asks
first is not established.

A DHCP server is read as it hands addresses out: every `config
ip-range` less every `config exclude-range`, as the runs that leaves
(the largest is the pool's range, and each other is held beside it
and written as an `ip-range` entry of its own);
the DNS servers its `dns-service` names (`local`, `default` or
`specify`; `0.0.0.0` is none); a lease of 604800 seconds where none
is stated, and `0` as a lease that does not end, which the renderer
writes back as `0`.  A server of `status disable` is left out and
said, and one that hands out no address is said and not translated.
Reserved addresses, DHCP options, NTP, WINS and boot servers and the
like are a row each, never a value.  The renderer writes four DNS
servers (`dns-server1` to `dns-server4`, FortiOS 7.0 and later) and a
fifth and beyond in a `# review:` line.  A pool the source states no
range for, or one end of it, is written its network's hosts, less the
addresses the output gives its own interfaces (`config
exclude-range`), since a FortiOS server with no range hands out no
address; one FortiOS can be given no range for (no network, a range
outside it, no address left) is a `# review:` comment in place of its
`edit`.  A lease outside the 300 to 8640000 seconds FortiOS takes is
written as the nearest it does.  Each is a `# review:` line and a
warning of the job (see [`vendors/fortigate.md`](vendors/fortigate.md)
§ "What translates well").

| Path | Class | Reason |
|---|---|---|
| `/dhcp-servers/pool/more-ranges` | Supported | Every run a server hands out is read and written: its `config ip-range` entries (ranges that meet or overlap are one run), less its `config exclude-range` entries.  The largest is the pool's range, written as `edit 1` of `config ip-range`, and the others as `edit 2` and on, in address order.  A run that states one end, has an end that is not an address a client can be given, is outside the network or shares an address with a range written before it is not written; a `# review:` line says so.  ⚠️ Up to 0.8.2 a server of several runs was read as its largest, and a row said the others. |
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Nested-edit form: `config system interface / edit X / config vrrp / edit <N> / set vrip Y / set priority / set preempt enable`.  `set version 2|3` is read and written in `config vrrp` (`…/group/vrrp-version`, supported); an entry that states none holds none, as what FortiOS then runs is not established, and a version that is neither is said in a row.  `config vrrp6` is written with no version, and a `# review:` line says so where the group holds one.  ⚠️ Up to 0.8.2 `set version` was not read, and nothing said so.  A `set vrdst` (the destinations whose route the group watches) is not read, and a row says so: it names addresses, not interfaces.  IETF VRRP only: a group of another protocol (HSRP, CARP) is not written, a `# review:` line in its `config vrrp` says so, and the redundancy has to be made again on the target.  ⚠️ Up to 0.7.7 the group was declared supported. |
| `/interfaces/interface/vrrp-groups/group/virtual-ipv6s` | Lossy (warn) | A group's IPv6 virtual IP is `set vrip6` in the interface's `config ipv6` / `config vrrp6`, one a group, and the virtual link-local address of all its groups is `set vrip6_link_local`, one an interface.  A further one, and a group whose one virtual IP is link-local, are not written; a `# review:` line says so.  Where the source states no virtual link-local address none is written, and Fortinet's example of an IPv6 group states one.  ⚠️ Up to 0.8.2 the address was written as `set vrip6` in `config vrrp`, which has no such setting, and FortiOS's own `config vrrp6` was not read. |
| `/interfaces/interface/config/vrf` + `/routing-instances/instance/*` | Unsupported | No VRF is written (`/routing-instances/instance` is unsupported), so no field of one is, and no interface is placed in one.  No VRF is read either: a FortiOS interface in a VRF other than 0 (`set vrf <id>`) is kept without its addresses, DHCP client and VRRP groups, and the DHCP pools on it and the routes out it are left out, each with a row, and the job is `partial` (⚠️ from 0.8.0 to 0.8.2 it could be `completed`).  ⚠️ Up to 0.7.7 each interface's VRF and each field of a VRF were declared supported, and a FortiOS interface in a VRF other than 0 was written with its addresses, pools and routes into the global table. |
| Fields of records the codec does not write: `/vxlan-vnis/{vlan-id,mcast-group,flood-list}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac`, `/evpn-type5-routes/route` | Unsupported | No VNI, virtual gateway or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/interfaces/interface/vrrp-groups/group/virtual-ips` | Lossy (Wave B) | FortiOS `config vrrp / edit N` accepts a single `set vrip` per group.  Multi-IP canonical groups (IOS-XE repeated `vrrp N ip X`, Junos `virtual-address [ X Y Z ]`) emit the first VIP and drop the tail with a `# review:` line — operator must split into multiple groups manually. |
| `/interfaces/interface/vrrp-groups/group/virtual-mac` | Lossy (Wave B) | FortiOS uses `set vrrp-virtual-mac enable/disable` as an interface-wide toggle (defaults to disable, meaning FortiOS uses its own NPU MAC instead of `00:00:5E:00:01:VRID`).  The canonical `virtual_mac` per-group override has no FortiOS equivalent and is silently dropped — cross-vendor renders into FortiGate cannot pin a custom VRID MAC at the group level. |
| `/interfaces/interface/vrrp-groups/group/authentication` | Unsupported | FortiOS has no setting for a VRRP key: the group is written without it, under a `# review:` line that shows no value.  ⚠️ Up to 0.8.2 it was written `set authentication`. |
| `/interfaces/interface/vrrp-groups/group/{track-interfaces,track-decrements}` | Unsupported | FortiOS VRRP watches the route to a destination address (`set vrdst`), not an interface, so a group that tracks an interface is written without it, under a `# review:` line, and without the decrement it is tracked by.  ⚠️ Up to 0.8.2 the first tracked interface was written as `set vrdst <interface>`, a line that names an interface where FortiOS takes an address, and a FortiOS `vrdst` address was read as a tracked interface and written as one onto every other target (`track interface <address>` on Junos). |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Unsupported | FortiGate is an edge firewall with no native anycast surface (HA is delivered via VRRP groups, not anycast-MAC fabrics).  **Cross-vendor consequence:** the gateway is dropped and the job is `partial`, the validation report listing it; the interface's own address beside it (Junos `address X virtual-gateway-address Y`, AOS-CX `active-gateway`) is written.  ⚠️ Up to 0.7.7 the address was dropped with it. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | Same as IPv4 — FortiGate has no anycast grammar. |
| `/anycast-gateway-mac` | Unsupported | No chassis-wide anycast MAC concept. |
| `/system/timezone` | Supported | `set timezone "<name>"` in `config system global`, a name of the tz database: the form FortiOS takes from 7.4.2.  Before 7.4.2 the value is an index into FortiOS's own table of zones, read as a zone where the config's `#config-version` line names 7.0.0 to 7.4.1 and Fortinet's table and Unicode CLDR name one zone for it (see `docs/vendors/fortigate.md`), and otherwise a row and no zone; and the renderer cannot tell the target's release, so onto a FortiGate before 7.4.2 set the zone by hand. |
| `/routing/static-route/vrf` | Unsupported | No VRF is read or written.  A FortiOS route of a VRF other than 0 (`set vrf <id>` on the route, or on the interface its `set device` names) is left out, with a row; a route of another vendor's VRF is left out under a `# review:` line, since the output puts nothing in a VRF.  ⚠️ Up to 0.7.7 a FortiOS route of `set vrf <id>` was read as a route of the global table, and a route of another vendor's VRF was written into it. |
| `/interfaces/interface/config/description` | Lossy | Written as the interface's alias, or as its `set description` where it is longer than the 25 characters an alias holds.  A description holds 255: a longer one is cut, under a `# review:` line and a warning of the job.  An alias beside a description is written onto a FortiOS target only, and a row says so.  ⚠️ Up to 0.8.2 a description of another vendor was cut at 25 characters, and a FortiOS `set description` was not read. |
| `/vlans/vlan/id` | Lossy | FortiOS has no VLAN apart from a VLAN interface on a parent (`set vlanid` / `set interface`).  A VLAN on a switch interface (`set type switch`) is read back as a VLAN; one another platform carries on a port or a LAG is written as a VLAN interface on it, which the parser reads back as a routed sub-interface of the port (its tag the VLAN's id), with no VLAN record. |
| `/vlans/vlan/name` | Lossy | A FortiOS VLAN is an interface (`set type vlan`), and its name is that interface's, which other lines refer to.  Another platform's VLAN name is written as the interface's alias, which holds 25 characters: a longer name is cut there, and is whole in the interface's description, or in a `# review:` line where the interface has one of its own; the parser reads the alias as the VLAN's description. |
| `/vlans/vlan/description` | Lossy | FortiOS has one label for a VLAN, the alias of its interface (25 characters).  The parser reads it as the VLAN's description, and as the interface's where that has no `set description`; the render writes the VLAN's label there (its name where the source chose one, else its description).  A longer label is cut, and a VLAN description beside a name of its own is lost.  Onto IOS-XE CLI, NX-OS, EOS, AOS-S, Junos and OS10 the alias is written as the VLAN's name (see "Cross-paradigm exceptions"). |
| `/interfaces/interface/config/type` | Lossy | FortiOS has no IANA `ifType`; read from `set type` (`physical`, `vlan`, `aggregate`, `redundant`, `loopback`, `tunnel`) or the `vlanid` sub-setting, and otherwise inferred from the name's shape.  A loopback or a tunnel of any vendor is written `set type loopback` / `set type tunnel`, a tunnel under a `# review:` line (FortiOS makes it from an IPsec phase 1 or a GRE tunnel of the same name, which the output does not have). |
| `/interfaces/interface/dot1q-vlan` | Supported | A routed sub-interface of another vendor (`encapsulation dot1Q 200` under `GigabitEthernet0/0/1.100`, Junos `unit 100 vlan-id 200`) is written as FortiOS's own VLAN interface on its port, `edit "port1.100"` / `set type vlan` / `set vlanid 200` / `set interface "port1"`: the tag is the sub-interface's own, not the number in its name.  FortiOS writes a VLAN interface on a port and on a switch interface with the same lines, and the parser tells them apart by the parent: on a port (`set type physical`, or, where its edit states no type, a name that says it is a port) or on an aggregate that is not a FortiLink one, it is a sub-interface of it (read back as one where the port has a name a FortiGate gives a port -- the output writes no `set type` for a port, so another vendor's name, or `port-0-1-2` for NX-OS `Ethernet1/2`, is read back as a VLAN interface and a VLAN -- and, from a FortiOS config, sent onto another vendor where its parent goes, named by its tag); on a FortiLink aggregate, a hardware or software switch or anything else, a VLAN interface and a VLAN.  A VLAN interface that says `set vlan-protocol 8021ad`, one on such an interface, a third tag, and a tag on a switch's VLAN interface are left out with a row of the Tier-3 banner: the tree's tags are 802.1Q tags.  So is one whose `set vlanid` is no VLAN id (0, 4095).  A sub-interface that an entry names with no port in it (`wan10`) rides on the port chosen for a VLAN nothing carries, under a `# review:` line that says so.  A FortiGate takes a VLAN id once on an interface: where the output has one twice on a parent, the second block is under a `# review:` line that names the first.  A sub-interface of two tags is the next row. |
| `/interfaces/interface/dot1q-inner-vlan` | Supported | The inner tag of a Q-in-Q sub-interface (Cisco `encapsulation dot1Q N second-dot1q M`, Junos `vlan-tags outer N inner M`) is a VLAN interface of that tag on the VLAN interface of the port and outer tag, Fortinet's ["QinQ 802.1Q in 802.1Q"](https://docs.fortinet.com/document/fortigate/7.0.7/administration-guide/554099), "supported for FortiGate VM models"; `set vlan-protocol` is `8021q` unless stated ([CLI reference, `config system interface`](https://docs.fortinet.com/document/fortigate/7.0.0/cli-reference/10620/config-system-interface)).  Where the output has no VLAN interface of the outer tag on the port, one is written, `<port>.<outer>`, with `set vlan-protocol 8021q`, under a comment that says so.  A comment beside each unit says that where the NPU of a hardware FortiGate does not offload it, the policies that use it need `set auto-asic-offload disable` ([technical tip 200376](https://community.fortinet.com/fortigate-3/technical-tip-hardware-acceleration-npu-offloading-not-supported-with-802-1-q-in-q-vlan-tags-200376)); the output writes no policy, and the comment holds no job.  A unit whose name gives no port, in an output with no port to put it on, is left out under a `# interface <name> (inner tag <n>) -- review:` line, which holds the job `partial`.  The parser reads a VLAN interface on a VLAN interface of one 802.1Q tag on a port or an aggregate, neither saying `8021ad`, as such a sub-interface of the port.  Up to 0.8.2 the renderer wrote such a sub-interface as a VLAN interface of its outer tag alone, which takes that VLAN's single-tagged frames, and the parser left a VLAN interface on a VLAN interface out with a row. |
| `/filter/rule` | Unsupported | `config firewall policy` is Tier 3 — session-based, zone-aware, UTM-enabled semantics don't translate cleanly. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `set auth-pwd ENC <v>` claims the value is encrypted under this FortiGate's key, true only of a value this device produced, so a key belonging to another agent is refused (review comment, no `edit` block).  A source passphrase is portable and is emitted WITHOUT the `ENC` prefix, which is how an operator types one and FortiOS encrypts it on save. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — a foreign privacy key is refused with the user; a portable passphrase is emitted without the prefix. |
| `/snmp/v3-user/priv-protocol` | Lossy | FortiOS's `priv-proto` is `des`, `aes` (AES-128), `aes256` or `aes256cisco` (Fortinet, FortiOS CLI reference), each written as FortiOS names it; `auth-proto` has every canonical hash.  A user of AES-192 or 3DES is a `#` comment line in place of the user, and the job is `partial`.  MD5, SHA-1 and SHA-224 give a key shorter than AES-256 takes: `aes256cisco` extends it with Cisco's method and `aes256` otherwise (Fortinet calls only the first compatible with Cisco), and each is read and written back as itself; a user from IOS-XE with such a hash is written `aes256cisco`, and from Arista EOS or a platform whose method no vendor page names, `aes256` under a `#` comment line that asks for a check on the device.  ⚠️ Up to 0.8.2 3DES was written `aes` and AES-192 `aes192`, which FortiOS does not take.  As a source, a user printed with no `auth-proto` or `priv-proto` line is read with the defaults, `sha` and `aes`, where its `security-level` uses them and the entry holds the key (`show` leaves a default out); ⚠️ up to 0.8.2 such a user was read with no protocol, and written back to FortiOS at `no-auth-no-priv`. |
| `/snmp/trap-host/trap-only-community` | Lossy | A trap host whose community is none of the device's: a FortiOS community record answers queries from its hosts, so a record made for it would let the host query with a string the source only sent; the host is a `#` comment line with `review:`, not written, and the job is `partial`.  A host sent one of the device's communities is a host of that community's record. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is an address of the user's `set notify-hosts` in its `config system snmp user` entry, one line for each user, each address once, read back with its user and the user's `security-level` (Fortinet, FortiOS CLI reference).  FortiOS sends a user's notifications at the user's own level, so a host at another level, one that is not an IPv4 address, and a host whose user is not written are each a `#` comment line with `review:` naming the host and the user, and the job is `partial`.  Read only where FortiOS sends the host traps on port 162 (`status`, `trap-status` and `trap-rport` at their defaults); any other host, and each `notify-hosts6` host, is counted in a row.  ⚠️ Up to 0.8.2 no `notify-hosts` was read and no row said so, and as a target such a host was a comment line. |
| `/snmp/trap-host/inform` | Unsupported | A host sent v1/v2c informs is a `review:` comment, not a host, and the job is `partial`: no FortiOS form for one is written by the codec. |
| `/snmp/v3-user/group-access` | Lossy | FortiOS writes an SNMPv3 user with no group, so what the source's group grants it is not written; the user has what FortiOS gives one: it answers queries, and FortiGate SNMP is read-only (Fortinet, "SNMP").  A user whose group could also write, or grants it no access, or whose grant the source does not state, is written under a `#` comment line that asks for a check. |
| `/nat/rule` | Unsupported | FortiGate NAT lives inside firewall policy and address / VIP objects — not auto-translatable. |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported | VXLAN not modelled — FortiGate is a firewall codec. |
| `/local-users/user/privilege-level/from-2-to-14` | Unsupported | Not written: this target has no built-in role below an administrator, so an account at a level from 2 to 14 is a review comment, never an administrator. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  An admin profile is written as it stands only from a config of a FortiGate.  From another platform an account at privilege 15 is given `super_admin`, and one below it is a review comment, since FortiOS documents no built-in profile below super_admin (prof_admin can change the configuration); the source's role is not carried.  An account in an admin profile the source config defines (any but the factory `prof_admin` and `super_admin`) is written under a `review:` line onto a FortiGate, since what the profile grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day.  The admin's own lines follow it, each behind a `#`. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Supported | The networks an admin may log in from: `set trusthost<N>` and `set ip6-trusthost<N>`, in the tree's order.  Every address is what FortiOS has for one nobody set, and is left out. |

#### `mikrotik_routeros` (bidirectional)

A DHCP pool is written as an `/ip pool`, an `/ip dhcp-server` on the
pool's interface with its lease time, and an `/ip dhcp-server network`
with its options.  A pool on no interface (one an AOS-S or IOS-XE
server keeps for clients a relay forwards, a Junos pool no
`dhcp-local-server` group binds) is written with no server, since a
RouterOS server runs on an interface, and serves nothing until one is
added; a lease that does not end is written with no `lease-time=`; a
pool that states options and no network is written without them.
Each is a `# review:` line and a warning of the job.  As a source, a
pool is an enabled `/ip dhcp-server` that serves clients of its own,
with the range of its pool and the options of the network that holds
it; a server, pool or network that is not translated is a row of the
sections not translated, and a server of `disabled=yes` is left out
and said.  ⚠️ Up to 0.7.7 no server was written, and a pool was read
from every network and pool whether a server served it or not.

A DHCP pool the source states no range for, or one end of it, is
written `ranges=` its network's hosts, less the addresses the output
gives its own interfaces (a run each side of one that falls inside),
since RouterOS takes no `/ip pool` without its `ranges` (MikroTik's
manual marks it mandatory); one RouterOS can be given no range for (no
network, a range outside it, no address left) is a `# review:` line in
place of its `add`.  Each is a `# review:` line and a warning of the
job.  As a source, a pool whose `ranges=` states more than one run
is read as every run: the largest is the pool's range, and the
others are held beside it and written after it in `ranges`.  A
piece of it in a form the parser does not read is a row of the
sections not translated
(see [`vendors/mikrotik_routeros.md`](vendors/mikrotik_routeros.md)).

A static route is read from `/ip route` and from `/ipv6 route`,
which take the same keys, and each route is written into the
section of its family.  ⚠️ Up to 0.7.7 no `/ipv6 route` was read
-- an IPv6 route of a RouterOS config was lost on every target,
with nothing said -- and an IPv6 route of another vendor was
written as an `add` of `/ip route`.

A route with a list of gateways (`gateway=ether1,ether2`, ECMP) is
a route for each gateway, which is how the tree holds ECMP and how
every target writes it; a route out of a port follows the port.
Between two RouterOS 6 configs the routes of one destination,
distance and comment are written as one list again.  ⚠️ Up to
0.7.7 the list was one route whose next hop was the list as
written: one next hop no other target reads, in a job that said
`completed`.  The routes a list makes are counted before they are
made (`routes`, § H).

| Path | Class | Reason |
|---|---|---|
| `/dhcp-servers/pool/more-ranges` | Supported | Every run of an `/ip pool`'s `ranges=` is read and written (ranges that meet end to end are one run): the largest is the pool's range, and the others follow it in `ranges`, in address order.  A run that states one end, has an end that is not an address a client can be given, is outside the network or shares an address with a range written before it (`ranges` is a list of "non-overlapping" ranges) is not written; a `# review:` line says so.  ⚠️ Up to 0.8.2 a pool of several runs was read as its largest, and a row said the others. |
| `/interfaces/interface/vrrp-groups/group` | Lossy (warn) | Top-level section dispatcher: `/interface vrrp add interface=ether1 vrid=10 priority=110 v3-protocol=ipv4` + `/ip address add address=Y/24 interface=vrrp10`; each instance is written under a name of its own, `vrrp<vrid>` for the first group of an id and `vrrp<vrid>-<parent>` (then `-2`, `-3`) for a later one, never the name of another instance or of an interface of the output (⚠️ up to 0.8.2 every instance was `vrrp<vrid>`, and two groups with one id on two interfaces read back as one group holding both addresses, the first group lost, in a job that said `completed`); `version=` is read (where none is stated, `v3-protocol=ipv6` is version 3, and so is a group of an export of RouterOS 7, its default; of RouterOS 6, or of an export that states no release, none) and written where a group holds a version, but for version 3 from RouterOS 7 to RouterOS 7, the default, which is written with none (`…/group/vrrp-version`); authentication is written as `version=2 authentication=simple|ah password=`, since RouterOS authenticates in version 2 of VRRP alone and runs version 3 where nothing is said (⚠️ up to 0.8.2 no version was written or read); a group of version 3 with a key (but from RouterOS 7 to RouterOS 7, which is written with the words of its source in the renderer's fixed order: the key, and no `version=`), or of version 2 with an IPv6 address, is not written, under a `# review:` line; a group of no stated version with an IPv6 address, which version 2 does not have, and a key in the form another device stores it are written without one, under a `# review:` line.  IETF VRRP only: a group of another protocol (HSRP, CARP) is not written, a `# review:` line in `/interface vrrp` says so, and the redundancy has to be made again on the target.  No tracked interface and no virtual MAC is written, and nothing says so (`…/group/{track-interfaces,virtual-mac}`, lossy).  ⚠️ Up to 0.7.7 the group was declared supported, and this row said tracking was written as a review comment. |
| `/interfaces/interface/dhcp-client` | Supported | `/ip dhcp-client add disabled=no interface=<name>`, read and written, beside a static address too.  A client of `disabled=yes`, and one of a release before RouterOS 7 whose line states no `disabled=` (its default there is `yes`), is left out and said; a setting of the line the tree has no place for is a row.  One on a GRE or IPIP tunnel is a `# review:` line, and the job is `partial`.  ⚠️ Up to 0.8.2 the menu was neither read nor written. |
| `/interfaces/interface/config/vrf` + `/routing-instances/instance/*` | Unsupported | No VRF is written (`/routing-instances/instance` is unsupported), so no field of one is, and no interface is placed in one.  No VRF is read either: an interface `/ip vrf` puts in one is kept without its addresses, DHCP client and VRRP groups, the DHCP pools on it and the routes out it are left out, a row names it, and the job is `partial` (⚠️ up to 0.8.2 it was written into the global table with all of them).  ⚠️ Up to 0.7.7 each interface's VRF and each field of a VRF were declared supported. |
| Fields of records the codec does not write: `/vxlan-vnis/{vlan-id,mcast-group,flood-list}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac`, `/evpn-type5-routes/route` | Unsupported | No VNI, virtual gateway or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/interfaces/interface/{tunnel-source-address,tunnel-destination}` | Supported | `local-address=` and `remote-address=` on a tunnel's `add` line, an IPv4 address each; an IPv6 end or a host name is a `# review:` line, and the job is `partial`.  Any other key of the line is not read and is named in a row, never with its value.  ⚠️ Up to 0.8.2 neither end was read or written, and a tunnel was written to `remote-address=0.0.0.0`. |
| `/interfaces/interface/tunnel-source-interface` | Unsupported | RouterOS states a tunnel's local end as an address: a source that is an interface is not written, and a `# review:` line says so. |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Unsupported | RouterOS has no anycast-gateway grammar. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | Same as IPv4 — no native anycast grammar. |
| `/anycast-gateway-mac` | Unsupported | No chassis-wide anycast MAC concept. |
| `/system/timezone` | Supported | `/system clock` `time-zone-name=<name>`, a name of the tz database, written beside `time-zone-autodetect=no`: with detection on, a zone found from the router's public address replaces one set by hand after the next startup (MikroTik, `/system clock`).  `manual` (the offset and daylight saving of `/system clock manual`, not read) is a row and no zone, and a source with `time-zone-autodetect=yes` is a row as well: the zone it names is translated, the detection is not. |
| `/routing/static-route/vrf` | Unsupported | No VRF is read or written.  A RouterOS route of another routing table (`routing-table=`, `routing-mark=`), or with a gateway resolved in one (`<gateway>@<table>`), is left out, with a row; a route of another vendor's VRF is left out under a `# review:` line, since the output puts nothing in a VRF.  ⚠️ Up to 0.7.7 a RouterOS route of another table was read as a route of the main table, and a route of another vendor's VRF was written into it. |
| `/interfaces/interface/config/type` | Lossy | RouterOS does not expose IANA `ifType`; codec infers it from interface-name prefix (`etherN` → ethernetCsmacd, `vlanN` → l3ipvlan). |
| `/interfaces/interface/dot1q-vlan` | Supported | A routed sub-interface of another vendor (`encapsulation dot1Q 10`, Junos `unit 10 vlan-id 10`) is written as RouterOS's own VLAN interface on its port, `/interface vlan add interface=ether2 name=ether2.10 vlan-id=10`, with its description, MTU and admin state.  RouterOS writes a VLAN interface on a port and on a bridge with the same line, and the parser tells them apart by the parent: on a port or a bond it is a sub-interface of it (read back as one, and, from a RouterOS config, sent onto another vendor where its port goes, named by its tag), on a bridge a VLAN interface and a VLAN.  A sub-interface that an entry names with no port in it (`wan10`) rides on the parent chosen for every VLAN, under a `# review:` line that says so.  A sub-interface of two tags (`/interfaces/interface/dot1q-inner-vlan`, supported) is a VLAN interface on the VLAN interface of its port with its outer tag -- Q-in-Q, "adding one VLAN interface over another" -- made, `<port>.<outer>`, where the source has none, and is read back as two tags; from a RouterOS config, a VLAN interface on a sub-interface of a port is one, named by its inner tag onto another vendor.  One that says `use-service-tag=yes` (802.1ad) on a port, a bond or a VLAN interface, and one on a VLAN interface that is not one 802.1Q tag on a port, is left out with a row of the Tier-3 banner, and so is one whose `vlan-id=` is no VLAN id (0, 4095, or nothing after the `=`).  One that states no `vlan-id=` is VLAN 1, MikroTik's default, which an export leaves out. |
| `/vlans/vlan/id` | Lossy | RouterOS has no VLAN apart from an `/interface vlan` on a parent.  A VLAN on a bridge is read back as a VLAN; one another platform carries on a port or a LAG is written as an `/interface vlan` on it, which the parser reads back as a routed sub-interface of the port (its tag the VLAN's id), with no VLAN record. |
| `/vlans/vlan/name` | Lossy | A RouterOS VLAN is an interface (`/interface vlan`), and its name is that interface's (`vlan10`), which other lines refer to.  Another platform's VLAN name is written as the interface's `comment=` where the interface states no description of its own, and in a `# review:` line above it where it does; the parser reads the comment as the VLAN's description. |
| `/vlans/vlan/description` | Lossy | RouterOS has one label for a VLAN, the `comment=` of its `/interface vlan`.  The parser reads it as the description of the VLAN and of its interface; the render writes the interface's own description there, and otherwise the VLAN's label (its name where the source chose one, else its description).  A label the interface's own description displaces is written in a `# review:` line, and a VLAN description beside a name of its own is lost.  Onto IOS-XE CLI, NX-OS, EOS, AOS-S, Junos and OS10 the comment is written as the VLAN's name (see "Cross-paradigm exceptions"). |
| `/vlans/vlan/ipv4/address/{ip,secondary-ip}` | Supported | A VLAN's address, on the VLAN's own `/interface vlan`: a source that keeps it on the VLAN alone (a Junos `irb` unit a VLAN binds) gets the interface `vlan<N>` made for it.  ⚠️ Up to 0.8.2 lossy: such an address was in no line. |
| `/vlans/vlan/ipv4/address/{virtual-gateway-address,virtual-gateway-mac}` | Unsupported | No anycast gateway is written: the VLAN's own address is, and the virtual gateway beside it is not. |
| `/filter/rule` | Unsupported | Firewall filter rules are Tier 3 (informational) and not auto-rendered. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `authentication-password=` takes the operator's passphrase and RouterOS derives the localised USM key from it, so a value that is already another agent's key cannot be re-derived: the render refuses it (review comment, no `add name=` line).  A source passphrase is portable and is emitted unchanged. |
| `/snmp/v3-user/priv-passphrase` | Lossy | Same as the auth key — refused with the user unless it is a portable passphrase or came from RouterOS itself. |
| `/snmp/v3-user/auth-protocol` | Lossy | RouterOS's `authentication-protocol` is `MD5`, `SHA1`, `SHA256`, `SHA384` or `SHA512` ([CLI reference](https://manual.mikrotik.com/docs/cli-reference/snmp/community/), 7.26), each written and read as the router names it.  It has no SHA-224: a user of it is a `#` comment line with `review:` in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 `sha224` was written `SHA256` and `sha384` `SHA512`, a user keyed with another hash, which authenticates no manager. |
| `/snmp/v3-user/priv-protocol` | Lossy | RouterOS's `encryption-protocol` is `DES`, `AES` (AES-128) or `AES256` (the same page), each written as the router names it; the parser also reads the `aes-128-cfb`, `aes-192-cfb` and `aes-256-cfb` names an earlier release may print.  It has no AES-192 and no 3DES: a user of either is a `#` comment line with `review:` in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 `3des` was written `DES`, a weaker cipher, and AES as `aes-128-cfb` / `aes-192-cfb` / `aes-256-cfb`, names the current CLI reference does not list.  MD5 and SHA-1 give a key shorter than AES-256 takes, and the two methods of extending it in use (Cisco's and the AES draft's) do not decrypt each other's users; no MikroTik page found says which RouterOS uses, so a user from another platform with such a pair is written under a `#` comment line that asks for a check on the device, and the job is not held. |
| `/snmp/trap-host/community` | Lossy | RouterOS sends every trap host the one community its `trap-community` names, which is written as the first host's: each host the source sends another community is a `#` comment line with `review:`, not written, and the job is `partial`. |
| `/snmp/trap-host/trap-only-community` | Lossy | A trap host whose community is none of the device's: RouterOS sends its traps with a community record (`trap-community`), which answers queries, so the host is a `#` comment line with `review:`, not written, and the job is `partial`. |
| `/snmp/trap-host/v3-user` | Lossy | RouterOS sends every trap target one `trap-version`, as the one record `trap-community` names, at that record's `security`: under `trap-version=3` the trap uses "the authentication and encryption of the `trap-community`" ([CLI reference, `/snmp`](https://manual.mikrotik.com/docs/cli-reference/snmp/)).  So a trap host sent SNMPv3 notifications as a user is a `trap-target` of `set trap-community=<user> trap-target=<addresses> trap-version=3`, written after the user's record, where the source has no v1 / v2c host, and for one user (the first written host's) at that user's own level, each an IP address; the parser reads it back with its user and level.  Any other such host -- of a tree that also has v1 / v2c hosts, of a second user, at another level, not an IP address, or of a user the output does not write -- is a `#` comment line with `review:` naming the host and the user, and the job is `partial`.  As a source, the targets under `trap-version=3` are read as hosts sent as the user `trap-community` names (`public` where no line states it) where that record is an SNMPv3 user (`security=authorized` or `private`); otherwise a row counts them.  ⚠️ Up to 0.8.2 such a host was a `#` comment line on RouterOS, and the targets under `trap-version=3` were a row. |
| `/snmp/trap-host/inform` | Unsupported | A host sent v1/v2c informs is a `review:` comment, not a host, and the job is `partial`: no RouterOS form for one is written by the codec. |
| `/snmp/v3-user/group-access` | Lossy | RouterOS writes an SNMPv3 user as a `/snmp community` entry, with no group and no view: it reads every object, and writes where it says `write-access=yes`, which a group that reads and writes every object is written as. A user whose grant the tree does not state, or whose group grants it no access, is written under a `review:` line, and the job is `partial`, since RouterOS lets it read every object. The parser reads no grant back. |
| `/nat/rule` | Unsupported | NAT rules are Tier 3 — informational only. |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported | RouterOS VXLAN exists but is rare in canonical scope and not modelled in v1. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written with `group=read` (a user of the RouterOS group `write` is read at level 10, and keeps the group).  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  RouterOS writes `group=full` at privilege 15 and `group=read` below it, chosen from the privilege level.  Only a user a RouterOS config has in `group=write` is written there.  A custom group, or a shipped one the config takes a right from, is read as privilege 1 and written `read`, from a RouterOS config too. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` | Supported | The one network a user may log in from: `/user` `address=`, one address and mask or one IPv6 prefix (MikroTik, User), read and written.  Empty, as a verbose export prints it, or of length 0 is any host.  A user whose `address=` is no network is not translated, and a row says how many there are. |
| `/local-users/user/allowed-from/more-than-one` | Unsupported | An account the source lets log in from several networks (a FortiOS admin's `trusthost` lines): MikroTik documents one for a user, and neither one of several nor a wider one is the source's limit, so the account is a `review:` comment, not written: the job has a warning for each, with how many there are, and is `partial`. |

#### `opnsense` (bidirectional) — L2/L3 layer only (firewall policy is Tier 3, never translated)

A DHCP pool the source states no range for, or one end of it, is
written a `<range>` of its network's hosts, less the addresses the
output gives its own interfaces, and of the runs that leaves the
largest, since a zone takes one range and OPNsense writes a `range`
line for every zone it serves; one OPNsense can be given no range for
(no network, a range outside it, no address left) is a `<!-- review:
-->` comment in place of its zone, where its zone's interface has an
IPv4 address in the output (OPNsense serves no zone whose interface
has none, and such a zone is written as it stands).  Each is a review
comment and a warning of the job (see
[`vendors/opnsense.md`](vendors/opnsense.md)).

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/vrrp-groups/group` | Lossy (Wave B, CARP variant) | Hosts CARP-only HA groups via `<virtualip><vip><mode>carp</mode><vhid>N</vhid>…</vip></virtualip>` with a `mode="carp"` discriminator on the canonical record.  Lossy because `CanonicalVRRPGroup` records with `mode="vrrp"` or `mode="hsrp"` are not written on render, under a `review:` comment that holds the job `partial` (⚠️ up to 0.8.2 nothing said so) — OPNsense has no native HSRP wire protocol, and its pure-VRRP mode under `<virtualip>` is rarely deployed and not yet emitted; only `mode="carp"` round-trips.  Additionally, the `advskew`↔`priority` mapping (`priority = 254 - advskew`) preserves relative HA-pair ordering but not exact election timing. |
| `/interfaces/interface/vrrp-groups/group/{virtual-ips,virtual-ipv6s,authentication,track-interfaces,track-decrements,virtual-mac}` | Lossy (warn) | A CARP group is written with one IPv4 virtual IP (`<subnet>`) and no `<password>`: its other virtual IPs, an IPv6 virtual IP, its authentication and the interfaces it tracks are dropped, and CARP takes its MAC from the VHID, so a virtual MAC the source set is dropped too.  Each virtual IP not written is named in a `review:` comment, which holds the job `partial`.  Set the password on the device.  ⚠️ Up to 0.7.7 each was declared supported. |
| `/interfaces/interface/config/vrf` + `/routing-instances/instance/*` | Unsupported | No VRF is written (`/routing-instances/instance` is unsupported), so no field of one is, and no interface is placed in one.  ⚠️ Up to 0.7.7 each interface's VRF and each field of a VRF were declared supported. |
| Fields of records the codec does not write: `/vxlan-vnis/{vlan-id,mcast-group,flood-list}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac`, `/evpn-type5-routes/route` | Unsupported | No VNI, virtual gateway or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Unsupported | OPNsense uses CARP for HA (distinct semantics); no anycast-gateway grammar. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | Same as IPv4 — no native anycast grammar. |
| `/anycast-gateway-mac` | Unsupported | No chassis-wide anycast MAC concept. |
| `/system/ntp-server` | Supported | `<system><timeservers>`, its servers joined by one space (OPNsense `services_ntpd.php`, `ntpd.inc`), is read and written; ntpd runs where it is set.  A server `<ntpd><noselect>` names is polled and takes no time, and is left out; `prefer`, and a pool (named in `<ntpd><ispool>`, or a name under `pool.ntp.org`), are not kept; each is counted in a row, and so is a word that is no address or host name; the service's own settings under `<ntpd>` are a row naming their elements.  As a target a server that is no address or host name is a `<!-- review: -->` comment and the job is `partial`.  ⚠️ Up to 0.7.7 no time server was read or written (see [`vendors/opnsense.md`](vendors/opnsense.md)). |
| `/system/timezone` | Supported | `<system><timezone>`, a name of the tz database; UTC is written `Etc/UTC`, OPNsense's default.  A value of another shape is a row and no zone. |
| `/routing/static-route` (and `gateway` / `description` / `discard`) | Supported | A route is written as OPNsense routes: a `<gateways><gateway_item>` for its next hop on the zone the route names, or the zone whose written address holds it, and a `<staticroutes><route>` that names the gateway; a default route is the gateway's `<defaultgw>`, where there is none of a family its gateways are marked as down (`<force_down>`, under a comment that says why) so that OPNsense uses none of them as one, and a route that discards goes through the built-in `Null4` / `Null6`.  A next hop no zone of the output holds is a gateway with no interface, under a `review:` comment.  OPNsense installs one route a destination (it deletes the destination before it adds each route), so of several routes to one destination the lowest distance is written and each other is left out under a `review:` comment, which holds the job.  The parser reads routes from `<gateways>` + `<staticroutes>` (a route whose `<disabled>` is set, and a gateway whose `<disabled>` is `1`, are not in force there, and are left out and listed as `disabled:` rows).  Up to 0.8.2 the renderer wrote no route. |
| `/routing/static-route/metric` | Lossy | An OPNsense static route has no distance (a gateway's priority chooses among default gateways only), so a route is written without it. |
| `/routing/static-route/interface` | Unsupported | A gateway has an address: a route out of an interface alone is not written, under a `review:` comment.  A route with a next hop goes through a gateway on the interface it names, which the parser does not read back as the route's interface. |
| `/routing/static-route/discard/beside-a-next-hop` | Unsupported | With no distance, a route that discards cannot be put under a next hop of its destination: it is left out under a `review:` comment, and the next hop is written. |
| `/routing/static-route/vrf` | Unsupported | OPNsense's `config.xml` has no VRF model, so a route of a VRF is not written: a `review:` comment says so where it would be. |
| `/interfaces/interface/config/description` | Lossy | OPNsense imposes no length limit on description text; other vendors (Cisco 240 chars, Juniper 900) may truncate on render. |
| `/vlans/vlan/id` | Lossy | OPNsense has no VLAN apart from a VLAN device on a parent (`<vlan>` with `<if>` and `<tag>`).  A VLAN on a bridge, or on a zone's key (`<if>lan</if>`, written where the config has no port), is read back as a VLAN; one another platform carries on a port or a LAG is written as a VLAN device on it, which the parser reads back as a routed sub-interface of the port (its tag the VLAN's id), with no VLAN record. |
| `/vlans/vlan/name` | Lossy | An OPNsense `<vlan>` has no name of its own: the parser names a VLAN after its device (`<vlanif>`), and the render writes another vendor's VLAN name as the `<descr>` where the VLAN has no description, and drops it where it has one.  The `<descr>` is the VLAN's description (`/vlans/vlan/description`, lossy). |
| `/vlans/vlan/description` | Lossy | A `<vlan>`'s `<descr>`.  It goes with the VLAN: where the VLAN is read back as a sub-interface of its port (`/vlans/vlan/id`), the `<descr>` is the sub-interface's description. |
| `/vlans/vlan/ipv4/address/ip` | Supported | A VLAN's address, in the zone of the VLAN's device: a source that keeps it on the VLAN alone (a Junos `irb` unit a VLAN binds) gets a device `vlan0.<N>` made for it.  ⚠️ Up to 0.8.2 lossy: such an address was in no element. |
| `/vlans/vlan/ipv4/address/{secondary-ip,virtual-gateway-address,virtual-gateway-mac}` | Unsupported | A zone holds one IPv4 address, and no anycast gateway is written: a VLAN's first address is written, and every other one and the virtual gateway are not. |
| `/dhcp-servers/pool` | Lossy | A pool is keyed by the zone of its interface.  A pool whose interface is no interface of the output serves nothing there; one that names no interface (an IOS-XE pool that serves clients a relay forwards, a Junos pool whose server group binds no interface) is written under `<lan>`, a zone the output has only if an interface is called that.  Read back, such a pool is left out.  The report lists this path for every pool written onto OPNsense, a bound one included.  As a **source**, a pool is on the device its zone is assigned to, with the subnet of the zone's own address as its network (none where the zone has no static address), and a pool whose zone `<interfaces>` does not have is left out and listed.  A zone with no `<enable>` is not served, and is left out and listed (`disabled: dhcpd <zone>`); `<enable>0</enable>` is served, since OPNsense asks only whether the element is there.  A pool's lease is written as the zone's `<defaultleasetime>`, and a lease over a day (OPNsense's own `max-lease-time`) as its `<maxleasetime>` as well, under a `review:` comment: OPNsense's DHCP page will not save a maximum that is not higher than the default.  As a source, a zone's lease is the one it hands out: its default (OPNsense's own is two hours) no longer than its maximum (a day); a maximum longer than that is listed.  ⚠️ Up to 0.8.2 a zone that states no default lease was read as a day, and a lease over a day was written so that OPNsense handed out a day. |
| `/dhcp-servers/pool/more-ranges` | Unsupported | One run of a pool's addresses is written, its largest (`start_ip` to `end_ip`); the runs the pool hands out beside it are left out, and the job is `partial` for them.  An OPNsense zone takes one range, so the parser has none to fill. |
| `/interfaces/interface/dot1q-vlan` | Supported | A routed sub-interface of another vendor (`encapsulation dot1Q 200` under `GigabitEthernet0/0/1.100`, Junos `unit 100 vlan-id 200`) is written as OPNsense's own VLAN device on its port, `<vlan>` with `<if>igb1</if>`, `<tag>200</tag>` and `<vlanif>igb1.100</vlanif>`: the tag is the sub-interface's own, not the number in its name, and its zone assigns the device (one that holds a description and nothing else is the device alone, its `<descr>` the description: a zone would assign and enable it).  The parser reads a VLAN device by its parent: on a port or a LAGG it is a sub-interface of it (read back as one, and, from an OPNsense config, sent onto another vendor where its parent goes, named by its tag); on a bridge, a zone's key (`lan`, `opt3`), or a name that says it is a VLAN interface, a loopback or a tunnel, a VLAN interface and a VLAN; on another VLAN device, a sub-interface of two tags or nothing (`/interfaces/interface/dot1q-inner-vlan`).  Zones are not typed, so a parent that is none of those is a port whatever its name.  OPNsense's VLAN form refuses a device name with a dot in it when the VLAN is saved (a `<!-- review: -->` comment says so).  A sub-interface that an entry names with no port in it (`wan10`) rides on the parent chosen for every VLAN, under a review comment.  OPNsense keeps one VLAN device for a tag on a parent: where the output has a tag twice on one, the second `<vlan>` holds a review comment that names the first.  A sub-interface of two tags is written with both (`/interfaces/interface/dot1q-inner-vlan`). |
| `/interfaces/interface/dot1q-inner-vlan` | Supported | The inner tag of a Q-in-Q sub-interface (Cisco `encapsulation dot1Q N second-dot1q M`, Junos `vlan-tags outer N inner M`) is a VLAN device of that tag on the device of the port and outer tag, OPNsense's QinQ ("stack a vlan on top of a vlan", OPNsense manual, "Other interfaces"), and that device states `<proto>802.1q</proto>`: left blank, OPNsense sends a device another rides on as 802.1ad (`interfaces.inc`, `interfaces_vlan_configure`).  Where the output has no device of the outer tag on the port, one is written, `<port>_vlan<outer>`, under a comment that says so.  The parser reads a device on a device of one 802.1Q tag on a port or a LAGG, whose `<proto>` says `802.1q`, as such a sub-interface of the port; a blank or `802.1ad` `<proto>` there, a third tag, or a tag on a bridge's VLAN is left out with a row.  Up to 0.8.2 the renderer wrote such a sub-interface as a device of its outer tag alone, which takes that VLAN's single-tagged frames, and the parser read the inner device as a VLAN interface of its own tag. |
| `/filter/rule` | Unsupported | `<filter>` is Tier 3. |
| `/nat/outbound` | Unsupported | `<nat>` is Tier 3. |
| `/snmp/v3-user` (and every field of one) | Unsupported | The os-net-snmp plugin keeps its SNMPv3 users beside the settings the codec writes, and which protocols it gives a user is not established.  No user is written, so neither is its passphrase or its engine ID. |
| `/snmp/trap-host` (and its `community`, `trap-only-community`, `v3-user` and `inform`) | Unsupported | OPNsense's os-net-snmp plugin has no setting for a host to send traps to.  Each trap host is a `review:` comment that names it (and the user, for one sent SNMPv3 notifications), and the job is `partial`.  Up to 0.8.2 a host was a `<traphost>` of `<snmpd>`, which no OPNsense reads since 19.1. |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported | VXLAN not modelled — OPNsense is a firewall codec. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written in the group `users`.  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  OPNsense writes `<groupname>admins</groupname>` at privilege 15 and `users` below it, chosen from the privilege level from any source, an OPNsense one included: a custom group is not carried.  As a **source**, an account whose `<disabled>` is set is locked on the firewall, and is left out and listed (`disabled: system user`, naming no account); one whose `<expires>` holds a date is carried with no expiry, and a row says so. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `cisco_nxos` (Cisco NX-OS, bidirectional, certified)

A text with no indentation is REFUSED in words rather than
mis-parsed, as on IOS-XE CLI (see
[`vendors/cisco_nxos.md`](vendors/cisco_nxos.md) § "A config without
its indentation").

Broad supported surface (L1/L3 + L2 switchport/LAG + SNMP/local-users +
HSRP + VRF RD/RT + per-VRF static + VXLAN-EVPN/L3VNI + IPv4 Distributed
Anycast Gateway).  An address held on a VLAN record (the address of a
Junos `irb` unit a VLAN binds) is written as `interface Vlan<N>`,
its anycast gateway too where the gateway is the address itself.  A
banner, ended at the next occurrence of its
delimiter anywhere, and a `scheduler job`'s commands, ended by a line
`end-job`, are text and are not read as configuration; one with no
end, or with a line that ends in a form feed or the like, is refused
(see [`vendors/cisco_nxos.md`](vendors/cisco_nxos.md) § "A banner is
text").  The lossy / unsupported exceptions:

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/config/type` | Lossy | Interface-type inferred from the name prefix (Ethernet → ethernetCsmacd, loopback → softwareLoopback, Vlan → l3ipvlan, port-channel → ieee8023adLag, nve → tunnel, mgmt → ethernetCsmacd).  Best-effort; may not catch every IANA type. |
| `/system/raw-sections/vdc` | Lossy | `vdc <name> id N / limit-resource …` (N7K virtualisation) has no canonical primitive; the source block is discarded and a default single-VDC `vdc <hostname> id 1` wrapper is synthesised on render. |
| `/system/raw-sections/features` | Lossy | `feature <name>` lines are derived on render from the canonical-tree shape (any SVI → `feature interface-vlan`, etc).  Source features not motivated by a canonical surface (`feature scp-server`, `feature telnet`) are dropped; re-authorise on the target. |
| `/local-users/user/privilege-level` | Lossy | NX-OS uses a named `role` (network-admin / network-operator / custom), not a numeric privilege.  network-admin / vdc-admin → 15, everything else → 1.  The named role round-trips losslessly same-vendor. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written with `role network-operator`.  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  It is written as it stands only from a config of NX-OS.  From another platform the account is given `role network-admin` at privilege 15 and `role network-operator` below it, chosen from the privilege level; the source's role is not carried.  An account in a role the source config defines is written under a `review:` line onto NX-OS, since what the role grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |
| `/snmp/v3-user/auth-passphrase` | Lossy | The trailing `localizedkey` keyword is a CLAIM that the digest is already localised against this agent's engine ID, so it is both read and re-emitted per line: a key from another agent is refused (review comment, no `snmp-server user` line), a genuine passphrase renders WITHOUT the keyword and the Nexus localises it on commit, and a localised digest keeps its keyword.  NX-OS 10.x `localizedV2key` is normalised to the older `localizedkey` form on render.  Re-key SNMPv3 users on the target across OS-version boundaries. |
| `/snmp/v3-user/engine-id` | Lossy | engineID emitted colon-decimal (`128:0:0:9:…`); cross-vendor sources typically use hex.  Preserved verbatim same-vendor; cross-vendor render may need re-keying. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is `snmp-server host <address> traps version 3 {noauth \| auth \| priv} <user>` (Cisco, NX-OS system management guide), read back with its user and level (an `informs` line too), and written only beside an `snmp-server user` line of the same name in the output: otherwise it is a `!` comment line with `review:`, and the job is `partial`.  ⚠️ From 0.8.0 to 0.8.2 every `version 3` host line was a row, and before 0.8.0 it was read as a v2c host. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> informs version 2c <community>` (a trap host `traps version 2c`), read and written so; an SNMPv3 inform is a row, since it is sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Supported | A group is a role: a user whose group reads and writes every object is written in `network-admin`, one whose group reads it in `network-operator` (Cisco's predefined roles), and those two roles are read back the same way.  Where the tree states no grant, or that the group grants no access (NX-OS has no role that grants none), a group named as a role NX-OS has built in is a `review:` line in the user's place (written, the user would have the role's access), and another group is written under a `review:` line, as is a user of no group from another platform (written in no role, it has the role NX-OS gives such a user); the job is `partial`. |
| `/snmp/v3-user/group` | Lossy | An NX-OS SNMPv3 user's group is a role, so a user is written in `network-admin` or `network-operator` by what its source group grants (above) and the source's group name is not kept; a user whose group's grant the tree does not hold is written in its own group under a `review:` line. |
| `/snmp/v3-user/priv-protocol` | Lossy | NX-OS's `priv` is `des` or `aes-128`, and `aes-256` from 10.5(2); its `auth` is `md5`, `sha` (SHA-1), `sha-256` (from 9.3(7)) or `sha-224`, `sha-384` or `sha-512` (in the 10.3(x) guide on) (Cisco, NX-OS System Management Configuration Guide), each written as the syntax line names it and read back.  It has no AES-192 and no 3DES: a user of either is a `!` comment line with `review:` in place of the user, and the job is `partial`.  An NX-OS release before those named takes no such keyword.  ⚠️ Up to 0.8.2 a SHA-2 was written as one token (`auth sha256`), AES-192 and 3DES as `priv aes-192` and `priv 3des`, none of them keywords NX-OS takes, and a hyphenated SHA-2 line was not read: the user was lost and nothing said so.  MD5, SHA-1 and SHA-224 give a key shorter than AES-256 takes, and the two methods of extending it in use (Cisco's and the AES draft's) do not decrypt each other's users; no NX-OS page found says which NX-OS uses, so a user from another platform with such a pair is written under a `!` comment line that asks for a check on the device, and the job is not held.  A user whose `priv` names no cipher (NX-OS prints `priv <key>` as often as `priv aes-128 <key>`, and its default moved from DES to AES-128 at 10.1(1) on the Nexus 9000) is read with no privacy protocol, written back as it stands onto NX-OS, and onto every other platform is a comment line with `review:` in place of the user, and the job is `partial`. |
| `/interfaces/interface/vrrp-groups/group` | Lossy | FHRP is written as VRRP or HSRP.  A VRRP group of version 2 is a `vrrp` group (`feature vrrp`, then `interface X / vrrp N / priority / no preempt / authentication text <key> / advertisement-interval / address <vip> / no shutdown`: Cisco's Nexus 9000 NX-OS Unicast Routing Configuration Guide, Release 10.6(x)), a VRRP group of version 3 a `vrrpv3` group (`feature vrrpv3`, then `interface X / vrrpv3 N address-family ipv4 / address <vip> primary / address <vip> secondary / priority / preempt or no preempt / timers advertise <ms> / no shutdown`: "Configure VRRPv3", Release 10.6(x)) and, for its IPv6 virtual addresses, a `vrrpv3 N address-family ipv6` group with the same settings (`address <link-local> primary`, then each other address with no word after it, in the group's order: "link local is the primary address", Cisco's NX-API REST SDK guide, Release 10.6(x); the command reference of Releases 10.2(x) and 10.5(x) gives `address <ipv6_addr>` and `address <ipv6_addr> primary` in that mode, the guide `address ip-address [ primary \| secondary ]` -- the bare form is the one all three take, and no printed running-config of such a group was seen), an HSRP group an `hsrp` block (`interface VlanN / hsrp N / ip <vip> / priority / preempt`).  NX-OS runs one VRRP version at a time, so the switch is written in the version most of its groups state (3 where as many state each, 2 where none states one), and a group whose source states the other version, or none, is written in it under a `! review:` line (⚠️ up to 0.8.2 every group of version 3 was written as HSRP).  `no shutdown` in a `vrrpv3` group is written under no review line; that form is inferred from NX-OS's `no` convention, not seen in a printed running-config, and a group is written running whatever its source says of it.  A CARP group, a VRRP group the switch's form does not hold (an IPv6 virtual address on a switch written to version 2, which a group that states no version, as from EOS or AOS-CX, does not change; IPv6 virtual addresses none of which is link-local -- no link-local address is made up; a number past 255), and every VRRP group of an interface that has such a group or an HSRP one (NX-OS takes one first-hop protocol on an interface), is written as an `hsrp` block — the virtual-IP redundancy intent survives but the wire protocol changes, and a `! review:` line in the group says so and holds the job `partial` (⚠️ up to 0.8.2 every group was written as HSRP, and nothing said it).  In a `vrrp` group, a priority of 0 or 255, an interval past 255 seconds, an MD5 key (the guide gives no authentication and plain text alone; an HSRP group's MD5 key is written) and a virtual address after the first are not written, each said in a `! review:` line; in a `vrrpv3` group a priority of 0 or 255, an interval past 40 seconds and any key (Cisco gives authentication for version 2 alone) are not written, each said in one.  A `vrrp` group's `address`, `priority`, `preempt`, `advertisement-interval`, `authentication text` and `shutdown` / `no shutdown` are read; a group is read as in force only where it states `no shutdown` ("disabled by default", Release 10.1(x): a reading of the guide, not verified on a device), and one that is not is left out in a row that names its interface and group number.  A `vrrpv3 N address-family ipv4` group's `address <ip> [primary|secondary]`, `priority`, `preempt` / `no preempt`, `timers advertise` of whole seconds and `shutdown` / `no shutdown` are read; such a group is in force unless it states `shutdown` (Cisco's version 3 examples run a group that states neither), and one with no `preempt` is read as preempting (RFC 5798's default, inferred).  ⚠️ Up to 0.8.2 no `vrrp` or `vrrpv3` block was read: each group was dropped with nothing said, and a group's `no shutdown` was read as its interface's.  An HSRP group's `ip <vip> [secondary]`, `priority`, `preempt` and a key typed as it is (`authentication text`, `authentication md5 key-string [0]`) are read; every other statement (timers, a preempt delay, track, a key chain, a type-7 key, an IPv6 group, a group past 4095) is said in a row of the job, never with its value, and so is what a `vrrpv3` group's parser does not read (a preempt delay, an interval of no whole second, a description, `object-track`, `vrrp2`, an address with a zone or a prefix length, settings the group's two families state differently).  A `vrrpv3 N address-family ipv6` group is read into the group of its number: `address <ipv6> primary` first, then `address <ipv6>` and `address <ipv6> secondary` in their order; where both families are in force the group takes the IPv4 family's settings, and a family under `shutdown` is left out and said on its own (⚠️ up to 0.8.2 an IPv6 group was said in a row and not read).  The interface's `hsrp version 2` is read onto each of its groups, and written where a group holds it or needs it (a group above 255).  The IPv6 virtual IPs of a group written as HSRP are not written (NX-OS states them in an `hsrp <group> ipv6` group, which the codec does not write), under a `! review:` line that holds the job `partial` (⚠️ up to 0.8.2 no IPv6 virtual IP of a VRRP group was written).  The group written, HSRP or VRRP, tracks no interface and has no virtual MAC (`…/group/{track-interfaces,virtual-mac}`, lossy).  ⚠️ Up to 0.7.7 `key-string 7 <key>` was read as the key `7`. |
| `/interfaces/interface/dhcp-client` | Lossy (warn) | NX-OS takes a DHCP client (`ip address dhcp`) on a physical Ethernet port, mgmt0 or a VLAN interface, ten on a switch at most (Cisco's Nexus 9000 interfaces guide): a client there is written and read back.  One on another kind of interface, past the tenth, or beside a static address is not, and a review line in the stanza says so, which holds the job. |
| `/interfaces/interface/dhcp-client-v6` | Lossy (warn) | NX-OS takes a DHCPv6 client (`ipv6 address use-link-local-only`, then `ipv6 address dhcp`) where it takes an IPv4 one, ten on a switch at most: a client there is written and read back.  Beside a static IPv6 address, a link-local one too, on another kind of interface, and past the tenth it is not, and a review line in the stanza says so.  An address made from a router's advertisements or from a delegated prefix has no form, and a row of the job names the interface.  Each holds the job `partial`.  ⚠️ Up to 0.9.0 the output had no such client, and nothing said so. |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-mac` | Lossy (IPv4) / Unsupported (IPv6) | The MAC of a virtual gateway is written only with the gateway the codec writes, a Distributed Anycast Gateway that is the interface's own address; the MAC of any other is dropped with it.  No IPv6 virtual gateway is written, so neither is its MAC. |
| `/dhcp-servers/pool/{range,more-ranges,interface,gateway,dns-servers,domain-name,lease-time}` | Unsupported | No DHCP pool is written (`/dhcp-servers/pool` is unsupported), so no field of one is. |
| `/routing-instances/instance/route-distinguisher` | Lossy | `rd auto` tells the device to derive the RD itself (`<BGP router-id>:<internal VRF ID>` for an IP-VRF) — a value that exists only at runtime and cannot be recovered from a config file. Netcanon preserves the keyword for same-vendor round-trips and, on targets whose grammar has no `auto` form (Junos, IOS-XE CLI), drops it with a review comment rather than inventing a value. An explicit `rd <asn>:<nn>` round-trips losslessly. |
| `/routing-instances/instance/rt-imports` | Lossy | `route-target both <rt> evpn` advertises in both IPv4-unicast and L2VPN-EVPN; the `evpn` address-family scope does not round-trip cross-vendor (RT value preserved, scope reverts to IPv4 unicast).  Same-vendor round-trips. |
| `/vxlan-vnis/vni` | Lossy | A VNI's `suppress-arp` flag under `interface nve1 / member vni N` does not round-trip, and the output is BGP-EVPN on every render (`host-reachability protocol bgp`).  How the VNI replicates broadcast is written: its multicast group, its list of peers, or `ingress-replication protocol bgp`.  A `member vni` line of a range is read as each of its VNIs, and `global mcast-group <group> L2` as the group of each member VNI that states no way of its own.  Where an NX-OS source states no way, none is written; where it states one in a form that is not read, a comment line holds the job.  A VNI that is a VRF's (`associate-vrf`) is written as that alone.  The VLAN↔VNI binding round-trips via `vlan N / vn-segment`. |
| `/evpn-type5-routes/route` | Lossy | EVPN Type-5 is modelled as a VRF property via `CanonicalRoutingInstance.l3_vni` (`vrf context X / vni N` + `member vni N associate-vrf`), not per-prefix records; no route-map / prefix-filter parsing in v1. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Unsupported | IPv4 Distributed Anycast Gateway IS supported; the IPv6 companion parses-and-ignores in v1 (no fixture coverage; parity with the IOS-XE IPv6-anycast deferral). |
| `/routing-protocols/bgp` | Unsupported | `router bgp <asn>` is Tier-3 — captured for the dropped-Tier-3 banner, never auto-rendered cross-vendor. |
| `/routing-protocols/ospf` | Unsupported | Tier-3. |
| `/routing-protocols/eigrp` | Unsupported | Tier-3. |
| `/routing-protocols/isis` | Unsupported | Tier-3. |
| `/interfaces/interface/dot1q-native` | Unsupported | The sub-interface that takes the untagged frames of its port (IOS-XE `encapsulation dot1Q N native`, Junos `native-vlan-id N`): the codec writes no form for it, so the sub-interface is written for its tag alone and the job is `partial`.  ⚠️ Up to 0.7.7 it was left out with nothing said. |
| `/interfaces/interface/{tunnel-source-address,tunnel-source-interface,tunnel-destination}` | Supported | `tunnel source <interface \| IPv4 address>` (an interface written as its type and number together or apart) and `tunnel destination <IPv4 address \| host name>`, the forms of Cisco's Nexus 9000 NX-OS Interfaces Configuration Guide.  An end that is an IPv6 address is a `! review:` line in the stanza, and the job is `partial`; any other `tunnel` line of an interface (`tunnel use-vrf`, another form) is a row that names the statement, no value.  Up to 0.8.2 neither end was read or written. |
| `/interfaces/interface/dot1q-inner-vlan` | Unsupported | The sub-interface statement this codec writes, `encapsulation dot1q <id>`, is one tag: a Q-in-Q sub-interface (IOS-XE `second-dot1q`, EOS `inner`, Junos `vlan-tags`) is left out under a `! interface <name> (inner tag <n>) -- review:` line, which holds the job `partial`.  Up to 0.8.2 it was written with its outer tag alone. |
| `/access-list/{extended,standard,ipv6}` | Unsupported | ACLs are Tier-3 — auto-translating ACL semantics across vendors risks subtly-permissive rules.  Operator authors firewall policy manually (mirrors cisco_iosxe_cli). |
| `/firewall` | Unsupported | NX-OS hosts no stateful firewall; declared unsupported for cross-vendor surface consistency. |
| `/nat` | Unsupported | NX-OS hosts no typical edge NAT. |
| `/system/timezone` | Supported | `clock timezone <zone> <hours> [<minutes>]`, an offset from UTC, and `clock summer-time` for summer time, a rule of its own (Cisco, Nexus 9000 NX-OS Fundamentals Configuration Guide, 10.2(x): the minutes are required, and the hours ranges the guides give do not agree); no name of the tz database is taken.  An offset in whole hours, -12 to +14, with no `clock summer-time` in the config is read as the database's fixed zone of that offset (`EST -5 0` is `Etc/GMT+5`); its label is not carried.  An offset kept with a summer-time rule (which zone keeps that rule is not read from it), one with minutes or past those hours, and any other form, is a row and no zone; the last line is the zone.  Written after the hostname: UTC and a fixed offset under a label of `UTC` and the offset (`clock timezone UTC-5 -5 0`); any other name is a comment line that holds the job (§ C), since no summer-time rule is derived from a name here.  Not established: whether NX-OS takes a sign and digits in the label.  The 9.3(x) guide gives the zone name as a 3-character string; `UTC-5` is six.  ⚠️ Until 2026-12-06 the line was a row and nothing more, and a zone from another platform was in no NX-OS output. |
| `/qos` | Unsupported | `class-map / policy-map type qos / service-policy` is Tier-3 — DC-grade QoS is too platform-specific to auto-translate. |

#### `cisco_iosxr` (Cisco IOS-XR, bidirectional, certified)

Broad supported surface (Tier-1 + VRF + RT + per-interface VRF + LAG +
local users + per-VRF static + dot1q sub-interfaces).  A text with no
indentation, and the `show running-config formal` form, whole or an
excerpt (a setting on the line of a stanza the parser reads, or a
stanza's line written again with a setting after it), are REFUSED in
words rather than mis-parsed: a text with no indentation because IOS
XR places a line by its indentation when it loads a file, the formal
form because the parser reads only the form `show running-config`
prints.  `ntp server <address>` on one line is read, as other vendors
print it (see [`vendors/cisco_iosxr.md`](vendors/cisco_iosxr.md) §
"Common gotchas").  A banner (`banner <type>`, `aaa banner login`) is text and
is not read as configuration: it ends at the next occurrence of the one
character after its type, anywhere, and each kind is a row of the
sections not translated with its count of lines.  One with no end, a
`banner` line IOS XR does not print, a `^` alone in a banner printed
with `^C`, and a line of one that ends in a form feed or the like are
refused; a banner set through NETCONF that is printed with no end runs
on to its first character's next occurrence, and the lines between are
not read (see [`vendors/cisco_iosxr.md`](vendors/cisco_iosxr.md) § "A
banner is text").  The lossy / unsupported exceptions:

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/config/type` | Lossy | Type inferred from the name's prefix alone (GigabitEthernet → ethernetCsmacd, Loopback → softwareLoopback, Bundle-Ether → ieee8023adLag, MgmtEth → ethernetCsmacd, tunnel-ip/te → tunnel): a sub-interface has its port's type, and a name whose prefix is not listed (`BVI`, `nve`) is `other`. |
| `/interfaces/interface/{tunnel-type,tunnel-source-address,tunnel-source-interface,tunnel-destination}` | Supported | `tunnel mode gre ipv4`, `tunnel source <interface \| IPv4 address>`, `tunnel destination <IPv4 address>`, the forms Batfish's IOS XR grammar reads.  Another form is a row; onto IOS XR another mode, or an end that is not an IPv4 address (an IPv6 address, a host name), is a `! review:` line before the `interface` line, and the job is `partial`.  Up to 0.8.2 the ends were unsupported and the mode lossy, and an IOS XR tunnel came out with neither. |
| `/interfaces/interface/4th-port-segment` | Lossy | IOS-XR port names use 4 segments (rack/slot/module/port); the cross-vendor `PortIdentity` supports 3.  The rack round-trips same-vendor via `PortIdentity.meta['iosxr_rack']` and is not carried cross-vendor (it is 0 on every non-clustered system).  Slot, module and port are carried onto IOS-XE, NX-OS and Junos; on every other target ports of two cards can share one name, and a target that counts ports from 1 (EOS, AOS-CX, OS10, AOS-S, FortiOS, RouterOS) writes port 0 and port 1 of a card as one port — the job is `partial` and lists them in `fused_ports`, a sub-interface with its port whether or not the config has a line for the port.  Verify via the rename modal. |
| `/routing-instances/instance` | Lossy | `vrf <name>` + `address-family ipv4 unicast` / `import\|export route-target` + per-interface `vrf <name>` membership round-trip, but `route_distinguisher` must be read from / rendered to the BGP block (`router bgp <asn> / vrf <name> / rd <rd>`).  A minimal BGP-RD carrier is synthesised on render with ASN derived from the RD administrator field; a config whose BGP ASN differs re-emits the RD's ASN (the RD round-trips), and where no RD names an AS number the block is `router bgp 65000`, a placeholder, under a `! review:` line (the job is `partial`).  No `router bgp` ⇒ `route_distinguisher=''`.  `l3_vni` (EVPN Type-5) is not modelled. |
| `/snmp/v3-user` (and every field of a v3 user), `/snmp/trap-host/v3-user` | Unsupported | No SNMPv3 user is read or written, so neither is a host sent SNMPv3 notifications: a row of the parse, a comment line of the output.  The communities, location, contact and v1/v2c hosts are read and written (see [`vendors/cisco_iosxr.md`](vendors/cisco_iosxr.md)); a host is read only where its line states `udp-port 162`, since Cisco's IOS XR reference gives 161 as the default port.  Up to 0.8.2 the codec neither read nor wrote SNMP. |
| `/snmp/trap-host/trap-only-community` | Unsupported | A trap host whose community is none of the device's is a comment line: whether IOS XR, as Cisco documents of IOS, makes a host line's community that is no `snmp-server community` a community of its own is not established. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> informs version 2c <community> udp-port 162`, read and written so.  Up to 0.8.2 an inform line was read as a trap host. |
| `/vlans/vlan/{id,name,description,tagged-ports,untagged-ports}` | Lossy (warn) | IOS-XR has no VLAN database: a VLAN is written only as the `encapsulation dot1q` tag of a sub-interface that carries it.  A VLAN no sub-interface carries is not written, and no VLAN's name, description or port lists are.  From IOS XR the parser makes a VLAN record, with a name, of each sub-interface's tag. |
| `/vlans/vlan/ipv4/address/{ip,secondary-ip,virtual-gateway-address,virtual-gateway-mac}` | Lossy (warn) | IOS XR routes a VLAN on a `BVI`, in a bridge domain with the VLAN's ports, and the codec makes neither: the address is in a `! review:` line, and the job is `partial` (§ C).  ⚠️ Up to 0.8.2 no line said it. |
| `/interfaces/interface/{dhcp-client,dhcp-client-v6}` | Lossy (warn) | A DHCP client (`ipv4 address dhcp`, `ipv6 address dhcp`) is read on every interface and written on a management port and on a `BVI`, the two kinds Cisco gives it for.  Another interface is written without one, and a row of the job names it; beside a static address of its family the client is left out under a `! review:` line that asks you to choose one.  Each holds the job `partial`. |
| Fields of records the codec does not write: `/dhcp-servers/pool/*`, `/interfaces/interface/vrrp-groups/group/*`, `/vxlan-vnis/{vlan-id,mcast-group,flood-list}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac` | Unsupported | No DHCP pool, VRRP group, VNI or virtual gateway is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/system/timezone` | Supported | `clock timezone <zone> <region>`, the form of IOS XR 7.x: the region a name of the tz database (`clock timezone IST Asia/Calcutta`; Cisco, System Management Command Reference for the NCS 5500 and for Cisco 8000) and the zone the name the router shows; and `clock timezone <zone> <hours> [<minutes>]`, which Cisco documents for 32-bit IOS XR with `clock summer-time` beside it.  The last such line is the zone: a region read as a name, an offset as on IOS-XE (the database's fixed zone of an offset in whole hours, -12 to +14, where the config states no `clock summer-time`).  The label is not read.  A region that is not such a name, an offset no name of the database is or one kept with a summer-time rule, and any other form, is a row and no zone.  Written after the hostname in the IOS XR 7.x form, under a label of its own: `UTC` and the offset for UTC and a fixed offset (`clock timezone UTC-5 Etc/GMT+5`), and the name's last part for any other (`clock timezone Berlin Europe/Berlin`).  Not established: what the router shows the label for, and whether it takes every name of the database.  ⚠️ Up to 0.8.2 the line was a row and nothing more, and a zone from another platform was in no IOS XR output. |
| `/routing/bgp` | Unsupported | `router bgp <asn>` is Tier-3 (a minimal per-VRF RD harvest aside); full BGP modelling stays unsupported. |
| `/routing/ospf` | Unsupported | `router ospf <pid>` parse-and-ignore (Tier-3). |
| `/routing/isis` | Unsupported | `router isis <name>` parse-and-ignore (Tier-3). |
| `/mpls` | Unsupported | `mpls ldp` / `mpls traffic-eng` / `mpls oam` are SP-platform fundamentals with no canonical model; Tier-3 banner notes the dropped surface. |
| `/policy/{route-policy,prefix-set,community-set,as-path-set}` | Unsupported | The IOS-XR RPL `… end-policy` / `… end-set` set-form DSL is structurally distinct from IOS-XE `route-map` sequence form; Tier-3 by design (parity with Junos `policy-options`). |
| `/vxlan-vnis/{vni,source-interface,source-address,udp-port}` | Unsupported | IOS-XR VXLAN (NCS 5500 / 540 `nve`) is rare in the SP corpus; no canonical demand surfaced.  Parse-and-ignore in v1. |
| `/evpn-type5-routes/route` | Unsupported | IOS-XR EVPN runs under top-level `l2vpn` + `evpn` + `bridge group` — grammatically distant from the IOS-XE / Arista / NX-OS model.  No canonical mapping in v1. |
| `/access-list/{extended,ipv6}` | Unsupported | `ipv4 access-list NAME / N permit …` is Tier-3 — auto-translating ACL semantics risks subtly-permissive rules (parity with IOS-XE). |
| `/firewall` | Unsupported | IOS-XR firewall features are Tier-3 stateful surfaces (parity with IOS-XE). |
| `/nat` | Unsupported | IOS-XR NAT (`nat64` / `cgnat`) is Tier-3. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written with `group operator`.  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  It is written as it stands only from a config of IOS XR.  From another platform the account is given `group root-lr` at privilege 15 and `group operator` below it, chosen from the privilege level; the source's role is not carried.  An account in a user group the source config defines is written under a `review:` line onto IOS XR, since what the group grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |

#### `aruba_aoscx` (Aruba AOS-CX, bidirectional, certified)

A text with no indentation is REFUSED in words rather than
mis-parsed, as on IOS-XE CLI (see
[`vendors/aruba_aoscx.md`](vendors/aruba_aoscx.md) § "A config
without its indentation").

Broad supported surface (Tier-1 + L2 switchport/LAG + local users + SNMP
v2c/v3 + IPv4 and IPv6 active-gateway anycast + VXLAN L2VNI VLAN↔VNI binding).
Distinct from the campus `aruba_aoss` (AOS-S) codec.  An address held
on a VLAN record (the address of a Junos `irb` unit a VLAN binds) is
written as `interface vlan <N>`, with its anycast gateway.
A port or LAG that switches and holds an address as well (an IOS-XE
trunk or an AOS-S access port with one; an entry of the port map
gives it an AOS-CX port's name) is written `no routing` with its VLAN
lines and no address: HPE sets an address on a layer 3 interface,
and no HPE page found says what the switch does with one typed on a
layer 2 interface.  A `! review:` line in its stanza gives the
address, and the job is `partial`.  Up to 0.8.2 the address was left
out with nothing said.
A banner, ended
at the first later line that ENDS with its one delimiter (one with
text after it is the banner's text), is text and is not read as
configuration; one with no end, more than one character after its
type, or a line that ends in a form feed or the like is refused.  A
banner whose text holds the delimiter at the end of a line ends there,
undetected (see [`vendors/aruba_aoscx.md`](vendors/aruba_aoscx.md) §
"A banner is text").  The lossy / unsupported exceptions:

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/config/type` | Lossy | No IANA ifType is declared; inferred from the name shape (`1/1/1` → ethernetCsmacd, `vlan N` → l3ipvlan, `lag N` → ieee8023adLag, `loopback N` → softwareLoopback, `mgmt` → ethernetCsmacd, `vxlan N` → tunnel).  Best-effort. |
| `/system/raw-sections/version-banner` | Lossy | The `!Version ArubaOS-CX <release>` banner + service footer lines (`ssh server`, `https-server`, `clock` other than `clock timezone`, `spanning-tree`, `system interface-group`) are discarded on parse and a synthesised banner is emitted on render; re-apply management-plane services on the target. |
| `/local-users/user/privilege-level` | Lossy | Named `group` (administrators / operators / auditors / custom), not numeric: administrators → 15, everything else → 1.  The `password ciphertext` blob is AES-encrypted with the device key (portable same-device only); cross-vendor migration requires re-keying. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written with `group operators`.  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  It is written as it stands only from a config of AOS-CX.  From another platform the account is given `group administrators` at privilege 15 and `group operators` below it, chosen from the privilege level; the source's role is not carried.  An account in a user group the source config defines is written under a `review:` line onto AOS-CX, since what the group grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |
| `/snmp/v3-user/auth-passphrase` | Lossy | `auth-pass ciphertext <blob>` claims the value is encrypted under this device's key, true only of a key this switch produced, so a key belonging to another agent is refused (review comment, no `snmpv3 user` line).  A source passphrase is portable and renders through `auth-pass plaintext`, which the switch encrypts itself; the parser already accepts both keywords, so the recovered form round-trips. |
| `/snmp/v3-user/auth-protocol` | Supported | AOS-CX's `auth` is `md5`, `sha` (SHA-1), or since 10.13 `sha224`, `sha256`, `sha384` or `sha512` ([`snmpv3 user`](https://arubanetworking.hpe.com/techdocs/AOS-CX/10.15/HTML/snmp_mib/Content/Chp_SNMP/SNMP_cmds/snm-use.htm), AOS-CX SNMP/MIB Guide), each written and read as the switch names it; an output from another platform is stamped 10.13.  ⚠️ Up to 0.8.2 every protocol but MD5 was written `sha`, a user keyed with another hash, which authenticates no manager. |
| `/snmp/v3-user/priv-protocol` | Lossy | AOS-CX's `priv` is `des`, `aes` (AES-128), or since 10.13 `aes192` or `aes256` (the same page), each written as the switch names it.  It has no 3DES: a user of it is a `!` comment line with `review:` in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 every AES was written `aes` and `3des` `des`, a weaker cipher.  At its default `snmpv3 security-level auth-privacy` the switch admits only a user with privacy (HPE, AOS-CX command reference, `snmpv3 security-level`), and the output does not change that level: a user with no privacy is written under a `review:` line and the job is `partial`.  A user with no authentication, or with a protocol and not its key (or a privacy key and no protocol), is a `review:` line in place of the user.  ⚠️ Up to 0.8.2 a user with no authentication was left out with no line, and one missing a key was written with an empty key slot, in jobs that said `completed`.  MD5 and SHA-1 give a key shorter than AES-192 or AES-256 takes, and SHA-224 one shorter than AES-256's, and the two methods of extending it in use (Cisco's and the AES draft's) do not decrypt each other's users; no HPE page found says which AOS-CX uses, so a user from another platform with such a pair is written under a `!` comment line that asks for a check on the device, and the job is not held. |
| `/vxlan-vnis/source-interface` | Lossy | AOS-CX states the VTEP source as an IPv4 *address* (`interface vxlan 1 / source ip <X>`), not an interface name (NX-OS / Arista `source-interface loopbackN`), so the interface is not written: the address is (`/vxlan-vnis/source-address`, supported).  Read back, the source interface is the one interface whose first address that is, and none where no interface, or more than one, has it first.  An address that is not IPv4, or a VTEP the source gives no address, is a `! source ip -- review:` line that says why, and the job is `partial`.  ⚠️ Up to 0.8.2 the address was kept in the source-interface field: EOS, NX-OS and IOS-XE wrote it where an interface name goes (`source-interface 10.255.0.1`), and the sanitiser left a public one as it was. |
| `/snmp/trap-host/v3-user` | Lossy | A trap host sent SNMPv3 notifications as a user is `snmp-server host <address> trap version v3 user <user>` (HPE, AOS-CX SNMP/MIB Guide, `snmp-server host`), which states no level: the switch sends at the level of the user's keys.  So the host is written only beside a user the output writes at the host's own level (`priv` with a privacy protocol, `auth` without), and read back at the level of its user's keys; any other such host -- at another level, or of a user the output does not write -- is a `!` comment line with `review:` naming the host and the user, and the job is `partial`.  A host sent v1 / v2c traps is `snmp-server host <address> trap version v2c community <community>`, with its own community, a trap community only included: whether a host line's community is also one the switch answers queries with is not established.  A host that is not an IP address, one with no community, and each past the thirtieth (the most AOS-CX takes) is a `!` comment line with `review:`, and the job is `partial`.  As a source, a host line that names a port or a VRF, `inform version v1`, a line with no community, and a `version v3` line whose user no `snmpv3 user` line states are not read (a row).  ⚠️ Up to 0.8.2 every `snmp-server host` line was a row, and no trap host was written. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> inform version v2c community <community>` (HPE, AOS-CX SNMP/MIB Guide, `snmp-server host`), read and written so; a v1 or v3 `inform` line is a row, an SNMPv3 inform being sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Lossy | AOS-CX `snmpv3 user` syntax carries no VACM group: the line ends with `access-level ro` (the user reads) or `access-level rw` (it reads and writes), and a user given no MIB view reaches every object (HPE, AOS-CX SNMP/MIB Guide of 10.13 and 10.16, `snmpv3 user`; the command history dates the level to 10.09).  A user whose group reads every object is written `ro`, one whose group writes it `rw`, with no line; `rw` writes only the objects the switch lets SNMP set.  A user whose group grants it no access, or whose grant the source states in no form the tree carries, is written `ro`, the narrower, under a `!` comment line with `review:`, and the job is `partial`.  Read back, `ro` and `rw` are the two grants; a line that names no level states none, since no guide says which a user has by default, and so does a user given a view (`snmpv3 user <name> view <view>`, from 10.10), whose view line is a row of what is not translated.  Between two AOS-CX configs a user is written at the level it was read with, or with none.  ⚠️ Up to 0.8.2 no level was written, and a user whose group wrote could not. |
| `/routing-instances/instance/description` | Unsupported | The `vrf <name>` stanza is read and written for its `rd` and its `route-target ... evpn` lines only; no VRF description is. |
| `/routing-instances/instance/{route-distinguisher,rt-imports,rt-exports}` | Supported | A VRF's `rd <value>` and `route-target import, export or both <value> evpn` lines, as HPE prints them (AOS-CX 10.06 VXLAN EVPN Guide: `vrf VRF1` / `rd 65001:1` / `route-target export 65001:1 evpn` / `route-target import 65001:1 evpn`); `both` is an import and an export, and a route-target written twice is one.  Any other line of a VRF stanza is counted in a `vrf:` row, which names no VRF.  As a target, `rd auto` (an NX-OS or IOS-XE VRF's) is not written: HPE prints `rd auto` for an EVPN VLAN (`config-evpn-vlan`) and a VRF's rd as a value, so the VRF gets a comment line in its place and the job is `partial`.  A routing instance that is not a VRF (an EOS or Junos MAC-VRF) is written as its name, as before, and its RD and route-targets, which are an EVPN instance's and AOS-CX states under `evpn` / `vlan`, are left out under a comment line that holds the job.  ⚠️ Up to 0.8.2 none of these lines was read or written, and nothing said so: a VRF arrived on AOS-CX as a name, in jobs that said `completed`. |
| `/system/{domain,dns-server,ntp-server}` | Supported | `ip dns domain-name <name>`, `ip dns server-address <address>` and `ntp server <host>` of the `default` VRF are read and written (HPE, AOS-CX command reference).  A time server is read only where `ntp enable` is stated (the NTP client "is disabled by default"), and is otherwise listed as `disabled: ntp server`; a server of another VRF (`vrf <name>` on a resolver, every server under `ntp vrf <name>`) is left out and counted in a row; a domain that a `default`-VRF domain list overrides is not read; a time server's `key` and `prefer` are said in a row.  As a target AOS-CX takes six resolvers, each by its address, and eight time servers: what it is not given is a `! review:` line and the job is `partial`.  ⚠️ Up to 0.7.7 none of the three was read or written. |
| `/system/timezone` | Supported | `clock timezone <name>`, a name of the tz database printed in lower case: two committed inputs (HPE's own design configurations) print `clock timezone america/los_angeles`.  The last such line is the zone, given back the database's case (each run of letters capitalised, and the names that rule does not give back, `America/Port-au-Prince`, `Etc/GMT+5`, `UTC`, whole; `tests/unit/migration/test_time_zones.py` holds the rule to every name of the database), and is written in lower case.  A value that is not such a name (`pdt`) is a row and no zone.  HPE's command reference was not read for this: whether AOS-CX takes every name, UTC's included, and in what case, is not established.  ⚠️ Up to 0.8.2 the line was a row, and a zone from another platform was in no AOS-CX output. |
| `/routing/static-route/vrf` | Supported | A route of a VRF is `ip route <destination> <next hop> vrf <name>` (`ipv6 route` alike), and the VRF is the route's own: "If no VRF name is specified, the route is applied to the default VRF" (HPE, AOS-CX IP Routing Guide); `vrf default` is the global table.  A distance is read from `distance <n>`, as HPE's guides write it, and from the bare number this codec's renderer wrote, and is written `distance <n>`; with a VRF it is written first (no HPE page shows the two together).  The VRF's name is written as it stands, the switch's own `mgmt` included.  ⚠️ Up to 0.7.7 the parser read past `vrf <name>`: a route of a VRF, the management default route among them, was a route of the global table onto every target, AOS-CX itself included, in a job that said `completed`; a distance written `distance <n>` was lost; and the renderer left out every route of a VRF.  A route that discards (`nullroute` or `reject` where the next hop goes, HPE) has no form in the tree, and is left out, as is a route that states no next hop (a keyword where the next hop goes) and a route line the parser does not read; one `ip route:` row a kind counts them.  ⚠️ Up to 0.7.7 such a word was read as the route's interface, and the route was written onto IOS-XE and EOS as a route out an interface called `nullroute`; a route line that was not read was dropped with nothing said. |
| `/interfaces/interface/dot1q-vlan` | Supported | AOS-CX has routed sub-interfaces (`interface 1/1/1.201` with `encapsulation dot1q 10`, HPE, on the 6300/6400 from 10.08 and the 8100, 83xx and 10000 series): the parser reads the tag, and the renderer writes it first in the stanza, onto AOS-CX from AOS-CX itself as from another vendor.  A tag statement that is not one VLAN id (`0`, `4095`, `10 20`) leaves its sub-interface out, and a row of the job says the statement.  HPE numbers a sub-interface 1 to 4,094: from another vendor a unit numbered above that goes by its tag, and one with no tag is listed and holds the job.  A LAG's sub-interface (`interface lag 1.201`, which HPE documents on an L3 LAG) is read and written the same way, and goes where its LAG goes.  A split port's (`1/1/1:1.201`) is not read as one: the classifier does not read the split port's name, and the job lists it and is `partial`.  ⚠️ Up to 0.7.7 the tag was neither read nor written, and nothing said so. |
| `/interfaces/interface/address-beside-sub-interfaces` | Unsupported | HPE gives a port or an L3 LAG that has sub-interfaces no address of its own; an EOS or IOS-XE routed port has one beside its units.  Such an address is not written: the port's stanza has a `! review:` line that gives it, and the job is `partial`.  Which interface has sub-interfaces is read off the names (`X` beside `X.<digits>`), by the rule the walker yields this path by (`ports_with_sub_interfaces`), so the job and the output agree on any vendor's names.  ⚠️ Up to 0.7.7 the address was written on the port as it stood. |
| `/interfaces/interface/{dot1q-native,dot1q-inner-vlan}` | Unsupported | HPE documents one tag for an AOS-CX sub-interface and no native form, so neither has a form here.  A Q-in-Q sub-interface is left out under a `! interface <name> (inner tag <n>) -- review:` line, which holds the job `partial`; up to 0.8.2 it was written with its outer tag alone. |
| `/interfaces/interface/tunnel-type` | Unsupported | AOS-CX's tunnel interface is not modelled.  From an AOS-CX source `interface tunnel <n>` is read for its address, and its mode, source and destination are named in an `interface tunnel:` row; onto AOS-CX a tunnel of another vendor is not written, and the job says so and is `partial`.  ⚠️ Up to 0.8.2 the mode and ends were lost from an AOS-CX source with nothing said, and the path was declared lossy, as though such a tunnel were written as a plain interface. |
| `/interfaces/interface/vrrp-groups/group` (and every field of one) | Unsupported | AOS-CX VRRP (`vrrp <vrid> address-family` under an interface) is not written: onto AOS-CX no group is.  From an AOS-CX source a group is read (its addresses, the `primary` first, its priority and whether it is up); a family that is down, or of a switch with no `router vrrp enable`, is left out in a `disabled:` row, and any other statement of it is named by its keyword in an `interface vrrp address-family` row of `dropped_tier3_sections`.  The `active-gateway` distributed-gateway anycast surface IS supported.  ⚠️ Up to 0.7.7 a group's virtual IPs, tracked interfaces and virtual MAC were declared supported. |
| `/interfaces/interface/dhcp-client` | Lossy (warn) | The codec reads and writes a DHCP client on the management port and on a VLAN interface (`ip dhcp`).  AOS-CX 10.13 takes one VLAN at a time, so from another platform the first VLAN interface that is not shut down has it and a review line on each other says which.  A port, a LAG or a loopback is written without one, and a row of the job names it.  Beside a static address the client is not written, under a review line.  Each holds the job `partial`. |
| `/interfaces/interface/dhcp-client-v6` | Lossy (warn) | `ipv6 address autoconfig` is read and written on a VLAN interface and a routed port, at most 15 of them, and `ipv6 dhcp` on one VLAN interface, with the `ipv6 address link-local` it wants.  One past the limit, or beside a static address, has a review line in place of the client; on another interface a row of the job names it.  Each holds the job `partial`. |
| Fields of records the codec does not write: `/dhcp-servers/pool/*`, `/evpn-type5-routes/route` | Unsupported | No DHCP pool or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/interfaces/interface/ipv4/address/virtual-gateway-address` | Supported | `active-gateway ip <vip>` is read onto the first IPv4 address of the interface whose network holds it, one gateway an address, and written after that address.  A second gateway of one address, a gateway no address holds, or a word that is not an IPv4 address is an `interface active-gateway ip:` row.  ⚠️ Up to 0.8.2 the last such line went on the interface's first address, whatever its network. |
| `/interfaces/interface/ipv6/address/virtual-gateway-address` | Supported | `active-gateway ipv6 <vip>` is read onto the first global IPv6 address of the interface whose network holds it, and written after that address.  A gateway no such address holds (a link-local one included), a second one on an interface, or a word that is not an IPv6 address is an `interface active-gateway ipv6:` row.  ⚠️ Up to 0.8.2 it was not read and not written. |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-mac` | Lossy (warn) | The tree holds one MAC for every virtual gateway of a device (`anycast_gateway_mac`): the first `active-gateway ip mac`, else the first `active-gateway ipv6 mac`, and an AOS-CX MAC that is not the switch's is an `interface active-gateway mac:` row.  A gateway is written with its address's own MAC (a Junos unit states one a family), else the switch's; AOS-CX holds one such MAC an interface, so a second on one interface is a `! review:` line, and a gateway with no MAC at all is written under one (whether the switch takes it is not established), the job `partial`.  ⚠️ Up to 0.8.2 a per-address MAC was not written. |
| `/vxlan-vnis/l2vni-route-target` | Unsupported | The per-VLAN L2VNI RD/RT (`evpn / vlan N / rd auto / route-target …`) is almost always `auto`-derived and has no cross-vendor canonical home; the VLAN↔VNI binding IS translated, the RD/RT is re-derived on the target. |
| `/vxlan-vnis/flood-list` | Supported | A VNI's static VTEP peers, `vtep-peer <address>` under `vni <N>` (HPE, AOS-CX 10.06 VXLAN EVPN Guide), read in order, each once, and written after the VNI's `vlan` line.  A peer that is not an IPv4 address is a comment line in its place, which holds the job; the peers of a VNI that binds no VLAN (the guide: "The VNI must not have routing enabled") are said in an `interface vxlan:` row.  ⚠️ Up to 0.8.2 the path was lossy: a `vtep-peer` line was counted among the lines not read, and no flood list was written. |
| `/routing-instances/instance/l3-vni` | Supported | The symmetric-IRB L3 VNI is `vni <N>` / `routing` / `vrf <name>` under `interface vxlan 1` (HPE, AOS-CX 10.06 VXLAN EVPN Guide, `routing`: "Enables a layer 3 VNI ... The VNI is automatically assigned the default VRF"), read and written; a VRF the config does not declare is made.  Read but not translated, each in an `interface vxlan:` row: the L3 VNI of the default VRF (`routing` and no `vrf`; HPE: the default VRF should not be an EVPN-enabled VRF), a VNI that names a VRF without `routing`, one that holds a VLAN as well (its VLAN is read), a second L3 VNI of one VRF, and any other line.  A VTEP that is shut is left out whole, as before.  As a target, a VNI that the source gives both a VLAN and a VRF (an NX-OS L3 VNI is the VNI of a VLAN of its own) is written as the L3 VNI, and the VLAN's binding is a comment line: an AOS-CX VNI is a VLAN's or a VRF's.  An L3 VNI of the default VRF, one outside 1 to 16777214, or one another VRF has, is a comment line.  Each such line holds the job.  ⚠️ Up to 0.8.2 no L3 VNI was read or written, and nothing said so. |
| `/routing-protocols/bgp` | Unsupported | `router bgp <asn>` (incl. the EVPN address-family) is Tier-3 — captured for the dropped-Tier-3 banner, never auto-rendered cross-vendor. |
| `/routing-protocols/ospf` | Unsupported | Tier-3. |
| `/access-list/{extended,standard}` | Unsupported | ACLs are Tier-3 — auto-translating risks subtly-permissive rules (mirrors cisco_nxos). |
| `/qos` | Unsupported | QoS (`class` / `policy` / `apply qos`) is Tier-3 — too platform-specific to auto-translate. |
| `/nat` | Unsupported | AOS-CX hosts no typical edge NAT. |

#### `vyos` (VyOS, bidirectional, certified)

Broad supported surface (curly-brace `config.boot` **and** set-form
`show configuration commands` input; Tier-1 + local users + NTP +
bonding LAGs + SNMP + VRF + VXLAN L2VNI).  Render always emits the
curly-brace form.  The lossy / unsupported exceptions:

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/config/type` | Lossy | No IANA ifType; inferred from the name shape (`ethN` → ethernetCsmacd, `lo`/`dumN` → softwareLoopback, `bondN` → ieee8023adLag, `tunN` → tunnel).  Best-effort. |
| `/interfaces/interface/tunnel-type` | Lossy (warn) | VyOS states a tunnel's kind as the `encapsulation` of an `interfaces tunnel tunN` stanza (`gre` or `ipip`), and the stanza is chosen by the name: a tunnel the port translator could not name `tunN` (the job lists it), or any tunnel of a render with no port translation, is written as its own name's stanza without its kind. |
| `/interfaces/interface/{tunnel-source-address,tunnel-destination}` | Supported | `source-address <address>` and `remote <address>` in an `interfaces tunnel tunN` stanza, beside `encapsulation gre` or `ipip` (VyOS, "Tunnel"), in both input forms.  A tunnel of another kind or of no kind in the tree, GRE or IP-IP over IPv6, an end that is not an address, or a tunnel under a name that is not `tunN` is a `/* review */` line in the stanza, and the job is `partial`.  Read from VyOS, a tunnel of another encapsulation (`gretap`, `ip6gre`, `sit`, ...) or of none is left out, and a setting that is not translated (`parameters`, `source-interface`) is named, each in a row.  ⚠️ Up to 0.8.2 no VyOS tunnel was read, and onto VyOS a tunnel was an `ethernet` stanza with neither its encapsulation nor its ends. |
| `/interfaces/interface/tunnel-source-interface` | Unsupported | VyOS takes a tunnel's source as an address (`source-address`); its `source-interface` binds the tunnel to a device and is not read into this field.  A source taken from an interface (IOS-XE `tunnel source Loopback0`) is a `/* review */` line in the stanza. |
| `/system/raw-sections/version-banner` | Lossy | The `// vyos-config-version` trailer is discarded on parse and a synthesised trailer is emitted on render.  The `service` / `system` management nodes no reader takes (SSH / syslog / DNS) are not translated: each is a row of the Tier-3 banner (§ B, "A node's path"); re-apply those services on the target. |
| `/local-users/user/privilege-level` | Lossy | `system login user` accounts have no numeric privilege: one is read as privilege 15 with no role, and as privilege 1 where the config says it is an operator (`level operator`, `operator group <g>`).  The `encrypted-password` hash round-trips verbatim same-vendor; cross-vendor migration requires re-keying. |
| `/local-users/user/privilege-level/from-2-to-14` | Unsupported | Not written: this target has no built-in role below an administrator, so an account at a level from 2 to 14 is a review comment, never an administrator. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  VyOS states no role: every login user on VyOS 1.3 to 1.5 has full configuration access and sudo.  An account at privilege 15 is written without its role, and one below it is a review comment rather than an administrator. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |
| `/lags/lag/mode` | Lossy | Bonding `mode 802.3ad`, and a bond with no `mode` (the default), → LACP `active`; `round-robin` / `xor-hash` / `broadcast` → a static aggregate; `active-backup` / `transmit-load-balance` / `adaptive-load-balance` → `active-backup`, a bond whose peer needs no aggregate.  How each spreads its traffic is kept as `/lags/lag/balancing` and each is written as it was.  A passive bundle is written with no `mode`. |
| `/snmp/v3-user/auth-passphrase` | Lossy | v3 USM auth/privacy keys carry one of two leaves under both `auth` and `privacy`: `encrypted-password` (localised against VyOS's own engine ID) or `plaintext-password` (VyOS hashes it on commit).  Both are parsed — `plaintext-password` was previously dropped on the floor, building the user with an empty key — and each is re-emitted through the leaf matching its recorded kind, so a passphrase is never relabelled as this agent's own localised key.  Round-trips verbatim same-vendor.  A passphrase from any source is written as `plaintext-password`, from which VyOS derives its own key on commit ([VyOS, SNMP](https://docs.vyos.io/en/latest/configuration/service/snmp.html)); a key another device localised or encrypted is refused with its user, a `review:` comment in its place.  VyOS refuses on commit a user without a group, an authentication password and a privacy password (vyos-1x `service_snmp.py`, 1.4 and current), and its documentation asks for a plaintext password of at least 8 characters: such a user is a `review:` comment in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 every foreign user was refused, a passphrase included; a user with no authentication was left out with no line, and one with no privacy written without it, in jobs that said `completed`. |
| `/snmp/v3-user/auth-protocol` | Lossy | VyOS's `auth type` is `md5` or `sha` (HMAC-SHA-96), each written as VyOS names it ([VyOS, SNMP](https://docs.vyos.io/en/latest/configuration/service/snmp.html)).  It has no SHA-2: a user of `sha224`, `sha256`, `sha384` or `sha512` is a `review:` comment in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 every SHA-2 was written `sha`, a key derived with another hash, which authenticates no manager. |
| `/snmp/v3-user/priv-protocol` | Lossy | VyOS's `privacy type` is `des` or `aes` (CFB128-AES-128), each written as VyOS names it (the same page).  It has no AES-192, AES-256 or 3DES: a user of one is a `review:` comment in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 AES-192 and AES-256 were written `aes` and 3DES `des`. |
| `/snmp/v3-user/engine-id` | Lossy | VyOS declares a single config-wide `engineid` for the whole agent; the canonical model carries it per-user, so the one value maps onto every v3 user (and a single `engineid` is emitted when the users share one). |
| `/routing-instances/instance/table` | Lossy | VyOS requires a numeric `table <id>` on every `vrf name <X>`; the canonical RoutingInstance carries no table number, so a deterministic id (`100 + sort-index`) is synthesised on render.  The original table id is not preserved. |
| `/vxlan-vnis/source-interface` | Lossy | VyOS states the VTEP source as `source-address <ip>` (`/vxlan-vnis/source-address`, supported); its `source-interface` is the device the VXLAN rides on.  A source interface that only holds the source address is not written beside it; read back, it is the one interface whose first address that is, and none where no interface, or more than one, has it first.  ⚠️ Up to 0.8.2 the address was kept in the source-interface field, and written onto EOS, NX-OS and IOS-XE where an interface name goes. |
| `/vxlan-vnis/vlan-id` | Lossy | VyOS models ONE VNI per `vxlan vxlanN` netdev with no on-device VLAN (the L2 binding lives on a separate `bridge`); the required canonical `vlan_id` is synthesised from the VNI and the netdev name regenerated `vxlan<index>` on render — both deterministic (stable same-vendor, advisory cross-vendor).  A device is read for its VNI or map, its source, its remote ends or group and its port: its own address, its MTU, a `parameters` node and any other setting is named by its word in an `interfaces vxlan:` row of the Tier-3 list, a device with no VNI and no map is a row of its own, and a device that states `disable` is left out with its VNI, in a `disabled:` row.  ⚠️ Up to 0.8.2 those lines were left out with nothing said, and a disabled device's VNI was written live. |
| `/interfaces/interface/dot1q-inner-vlan` | Unsupported | VyOS QinQ (`vif-s <id> vif-c <id>`) is not this field: its service tag is 802.1ad, Ethertype 0x88a8 by default.  The parser leaves a `vif-s` block out with a row of the Tier-3 banner.  A source's sub-interface of two 802.1Q tags is left out of the output, with a comment line, and its inner tag is reported as a drop: as a `vif` of its outer tag it would take that VLAN's single-tagged frames. |
| `/interfaces/interface/dot1q-vlan` | Lossy | A routed sub-interface of another vendor (`encapsulation dot1Q 200` under `GigabitEthernet0/0/1.100`, Junos `unit 100 vlan-id 200`) is a `vif` under its port, and a vif's number IS its tag: the port translator names it `eth1.200`, `vif 200`, so its unit number is not kept where it is not its tag, and two units of one port with one tag are one name (listed in `fused_ports`; the job is `partial`).  Only the port translator makes that name: the bare pipeline writes a sub-interface of another vendor's name under that name with no tag, beneath a `/* review */` line that says so.  An entry that names a unit with another number is a warning and a `/* review */` line.  A source's `vif 0` is left out with a row of the Tier-3 banner: VID 0 is a priority tag and no VLAN. |
| `/vlans/vlan/{id,name,description,tagged-ports,untagged-ports,ipv4/address/ip}` | Unsupported | VyOS has no top-level VLAN database; 802.1Q VLANs are `vif <vid>` sub-interfaces (rendered as `ethN.<vid>` interfaces), which ARE supported.  Nothing held on a VLAN record is written as a VLAN's: neither its name, its description, its port lists nor its address.  ⚠️ Up to 0.7.7 only the id was declared. |
| `/routing-instances/instance/{description,route-distinguisher,rt-imports,rt-exports}` | Lossy (warn) | VyOS writes a VRF as its name and its table only: its description, route distinguisher and route targets are not written. |
| `/system/timezone` | Supported | `system time-zone <name>`, in both input forms, a name of the tz database (VyOS, "Time Zone").  A value of another shape is a row and no zone. |
| `/routing/static-route/interface` | Supported | A route out an interface is written `interface <name>` ("Next-hop IPv4 router interface", vyos-1x), a gateway's own interface `next-hop <address> { interface <name> }`, and a route to `Null0` `blackhole` ("Silently discard pkts when matched").  Each is read back, as is VyOS 1.3's `interface-route <prefix> { next-hop-interface <name> }`, and a `blackhole` is read as a route to `Null0`.  A route the tree has no form for is left out with a `protocols static:` row (see § B).  Up to 0.7.7 a route out an interface was written `next-hop <interface>`, which is not a next hop VyOS takes, and a gateway's interface was not written.  The routes to one destination are one `route <prefix>` block holding each next hop once; a second route by the same next hop, at another distance or out another interface, is a `/* review */` comment before the route.  ⚠️ Up to 0.8.2 each route was a block of its own, and VyOS refuses a config that writes one destination twice (`vyos1x-config`'s parser). |
| `/snmp/trap-host` | Supported | Each host is a `trap-target <address> { community <c> }` block under `service snmp`, sent the community the source sends it (or the tree's first, where the source names none for it), and read back with it (vyos-1x, `service_snmp.xml.in`).  VyOS takes an IP address for a trap target and refuses one with no community at commit (`service_snmp.py`), so a host that is not an address, a community with white space in it, and a host with no community to send are each a `/* review */` comment: no community is made up.  A trap target holds one community, so a host the source sends an address it has already written with another community is a `/* review */` comment too, once for each such community.  A VyOS source's trap target is read by its address, with its community; its `port` is not (see SECURITY.md, "A trap host's own SNMP community").  ⚠️ Up to 0.8.2 no trap target was written onto VyOS, nor read from a VyOS source, which said nothing of it. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is a `service snmp v3 trap-target <address>` of `type trap`, sent as that user with the user's keys and protocols in the leaves the user's are written in (a trap target holds keys of its own, and the commit requires both), written only beside a user the output writes.  A host at a level short of `priv`, one that is not an IP address, a second host of an address already written, and a host whose user is not written are each a `/* review */` comment naming the host and the user, and the job is `partial`.  A source's trap target is read only where it states nothing else (`type trap`, port 162, UDP, a declared user, the user's protocols and keys); any other is the row `service snmp v3 trap-target`. |
| `/snmp/trap-host/inform` | Unsupported | A host sent v1/v2c informs is a `review:` comment, not a host, and the job is `partial`: a v2c `trap-target` is sent traps, and VyOS sends an inform only to an SNMPv3 target. |
| `/snmp/v3-user/group-access` | Supported | A `group <g> { mode ro; seclevel <level>; view all-objects }` block (`mode rw` where it writes) beside `view all-objects { oid 1 { } }`.  A VyOS group has one level, so a group whose users are at two would be written at the weaker with the narrower grant, and a user that then meets less than its grant says so; VyOS writes no user without privacy, so its groups are at the privacy level.  A user whose group grants it no access (a group the source does not declare, or one whose `seclevel` it does not meet) is written into its group, of which nothing it meets is declared, with no line.  Where the tree states no grant, the user is written into its group under a `review:` line (not between two VyOS configs). |
| Fields of records the codec does not write: `/dhcp-servers/pool/*`, `/interfaces/interface/vrrp-groups/group/{virtual-ips,track-interfaces,track-decrements,virtual-mac}`, `…/{ipv4,ipv6}/address/virtual-gateway-mac`, `/evpn-type5-routes/route` | Unsupported | No DHCP pool, VRRP group, virtual gateway or EVPN route is written, so no field of one is.  Each field is declared on its own (`_NOT_RENDERED`). |
| `/routing/static-route/vrf` | Supported | A route of a VRF is written under the VRF, as VyOS writes one (`set vrf name <name> protocols static ...`, VyOS, "VRF"), and read from there.  A VRF a route names and no instance declares (OS10 `management`, AOS-CX `mgmt`) is written after the declared ones, with a table id of its own (synthesised, as every VRF's is).  A next hop looked up in another VRF (`next-hop <address> vrf <name>`, as the same page's route-leaking and NAT examples write it; `vrf default` is the global table) has no form in the tree: such a route is left out, and one `protocols static:` row counts them.  A next hop VyOS holds disabled (`next-hop <address> disable`) installs nothing, and is left out with a `disabled:` row.  ⚠️ Up to 0.7.7 a route under `vrf name <X>` was read as a route of the global table, onto every target VyOS included, and VyOS as a target wrote every route into its global table, a route of another vendor's VRF included. |
| `/vxlan-vnis/l2vni-route-target` | Unsupported | EVPN per-VNI RD/RT lives under `protocols bgp … address-family l2vpn-evpn` (Tier-3, dropped); the L2 VLAN↔VNI binding is supported but the control-plane RD/RT is not auto-translated. |
| `/routing-instances/instance/l3-vni` | Unsupported | Symmetric-IRB L3VNI (a VNI bound to a VRF for inter-subnet routing) is out of scope for the Phase-5 per-netdev L2-VNI model. |
| `/routing-protocols/bgp` | Unsupported | `protocols bgp` is Tier-3 — captured for the dropped-Tier-3 banner, never auto-rendered cross-vendor. |
| `/routing-protocols/ospf` | Unsupported | Tier-3. |
| `/nat` | Unsupported | `nat source` / `nat destination` is Tier-3 — too platform-specific to auto-translate. |
| `/firewall` | Unsupported | `firewall` rule-sets are Tier-3 — auto-translating risks subtly-permissive rules. |
| `/access-list/extended` | Unsupported | VyOS `policy` route-maps / prefix-lists are Tier-3. |

#### `dell_os10` (Dell SmartFabric OS10, bidirectional, best_effort)

A text with no indentation is REFUSED in words rather than
mis-parsed, as on IOS-XE CLI (see
[`vendors/dell_os10.md`](vendors/dell_os10.md) § "A config without
its indentation").

Broad supported surface (Tier-1 + L2 switchport/LAG + SVI-derived VLANs
+ local users + SNMP v2c/v3 + real VRRP + VRF + per-VRF static).
The management plane is read and written in its bare forms (`ip
domain-name <name>`, `ip name-server <ip>`, `ntp server <host>`,
`logging server <host>`, a host being a host name or an address): a
line with a tail -- a VRF, an NTP key or `prefer`, a syslog
transport, port or severity -- is not read and is a row, and a value
the form does not take (a name server that is not an address, a
domain not shaped as a domain name), or a resolver after the third,
is not written and is said in a `! review:` line.
Distinct from Dell's older Force10 **OS9 / FTOS** grammar, which this
codec REFUSES rather than mis-parse.  A banner, ended by a line that
is its delimiter alone, is text and is not read as configuration; one
with no end, with more than its delimiter after its type, or with a
line that ends in a form feed or the like is refused, and so is a
line of its delimiter alone left outside every banner because a
banner's own text held one (see
[`vendors/dell_os10.md`](vendors/dell_os10.md) § "A banner is
text").  The lossy / unsupported exceptions:

| Path | Class | Reason |
|---|---|---|
| `/interfaces/interface/config/type` | Lossy | No IANA ifType is declared; inferred from the name shape (`ethernet` → ethernetCsmacd, `vlan` → l3ipvlan, `port-channel` → ieee8023adLag, `loopback` → softwareLoopback, `mgmt` → ethernetCsmacd).  Best-effort. |
| `/interfaces/interface/dhcp-client` | Supported | `ip address dhcp`, read and written (a routed port that is a client is written `no switchport`).  Beside a static address it is not written, and a review line says so, which holds the job.  Up to 0.8.2 it was neither read nor written. |
| `/interfaces/interface/dhcp-client-v6` | Lossy | OS10 spells this `ipv6 address autoconfig` / `dhcp`, read and written.  Beside a static global address the client is not written, and a review line says so; from another platform `autoconfig` has a review line, since it sets the interface to host mode.  An address from a delegated prefix has no form, and a row of the job names the interface.  Each holds the job `partial`. |
| `/interfaces/interface/ipv6/address/secondary-ip` | Lossy | The IPv4 render re-emits the `secondary` keyword and reads it back, but OS10's `ipv6 address` form has no such keyword, so an IPv6 secondary flag is lost while the address survives. |
| `/interfaces/interface/tunnel-type` | Lossy | v1 models no OS10 tunnel encapsulation; the port renders as a plain `interface <name>` stanza while its encapsulation type drops. |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-address` | Lossy | OS10 has **no VARP / distributed-anycast-gateway concept** — first-hop redundancy is real VRRP (`vrrp-group` + `virtual-address`).  The interface address renders; the anycast virtual IP does not.  Re-author it as a VRRP group on the target. |
| `/interfaces/interface/{ipv4,ipv6}/address/virtual-gateway-mac` | Lossy | Drops with the anycast virtual-gateway IP above. |
| `/vlans/vlan/description` | Lossy | OS10 carries exactly ONE human label for a VLAN — the SVI's `description` — and the render spends it on `CanonicalVlan.name`.  A separate canonical description has no second place to go, except where the VLAN's name is empty or only an interface's: then the description is written as the name. |
| `/vlans/vlan/name` | Lossy | The parser reads an SVI's `description` as its VLAN's name, and the render writes the name there: on the SVI the config has, where it states no description, or on one made for the VLAN.  An SVI with a description of its own that is not the name keeps it, and the name is written only in a `! review:` line of its stanza (IOS-XE `vlan 20` / `name VOICE` beside `interface Vlan20` / `description voice gateway`). |
| `/vlans/vlan/ipv4/address/{virtual-gateway-address,virtual-gateway-mac}` | Lossy | The VLAN's address renders (an `interface vlan<N>` SVI is synthesised for a VLAN that carries one), but the anycast virtual gateway has no OS10 form. |
| `/routing-instances/instance/instance-type` | Lossy | Renders as `ip vrf <name>`, which has no mac-vrf form, so the mac-vrf vs vrf discriminator downgrades to `vrf`.  The instance itself round-trips, and an instance that is not a VRF (an EVPN MAC-VRF, a Junos virtual switch) is written under a `! review:` line that says the source does not have that VRF (§ C). |
| `/routing-instances/instance/{description,route-distinguisher,rt-imports,rt-exports,l3-vni}` | Lossy | The `ip vrf <name>` stanza carries the name and nothing else — RD, route-targets and the L3VNI binding all live under Tier-3 `router bgp` / the deferred `virtual-network` indirection. |
| `/routing/static-route/description` | Lossy | Render emits destination + next-hop + administrative distance only; a route name / description drops. |
| `/snmp/v3-user/{auth-passphrase,priv-passphrase}` | Lossy | A USM key is localised against the agent's OWN engine ID, and Dell states such keys cannot be copied between switches (10.5.2 User Guide L8942).  A key from another agent is REFUSED (review comment, no `snmp-server user` line) rather than emitted behind `localized`, which would claim the digest was already this switch's.  A source PASSPHRASE is portable and is emitted WITHOUT that keyword so OS10 localises it on commit.  Migrating cross-vendor means re-keying SNMPv3 users. |
| `/snmp/v3-user/auth-protocol` | Lossy | OS10's `auth` is `md5` or `sha` (SHA-1) (10.5.2 User Guide, `snmp-server user`), each written as the switch names it.  It has no SHA-2: a user of sha224, sha256, sha384 or sha512 is a `!` comment line with `review:` in place of the user, never written with another hash, and the job is `partial`.  ⚠️ Up to 0.8.2 every SHA-2 was written `sha`, a user keyed with another hash, which authenticates no manager, in a job that said `completed`. |
| `/snmp/v3-user/priv-protocol` | Lossy | OS10's `priv` is `des` or `aes` (AES-128), each written as the switch names it.  A user of AES-192, AES-256 or 3DES is a comment line in place of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 AES-192 and AES-256 were written `aes` and 3DES `des`. |
| `/snmp/trap-host/v3-user` | Supported | A trap host sent SNMPv3 notifications as a user is `snmp-server host <address> traps version 3 {noauth \| auth \| priv} <user>` (10.5.2 User Guide, `snmp-server host`), read back with its user and level (an `informs` line too), and written only beside an `snmp-server user` line of the same name in the output: otherwise it is a `!` comment line with `review:`, and the job is `partial`.  ⚠️ From 0.8.0 to 0.8.2 every `version 3` host line was a row, and before 0.8.0 it was read as a v2c host. |
| `/snmp/trap-host/inform` | Supported | A host sent v1/v2c informs, which it acknowledges and the device sends again until it does, is `snmp-server host <address> informs version 2c <community>` (a trap host `traps version 2c`), read and written so; an SNMPv3 inform is a row, since it is sent as a user of the receiver's engine, which the tree does not hold.  Up to 0.8.2 an inform line was read as a trap host. |
| `/snmp/v3-user/group-access` | Supported | As IOS-XE, with `3` for the version: `snmp-server group <g> 3 <level> read all-objects` (with `write all-objects`) beside a view of `1.0`, `1.1`, `1.2` and `1.3`, which are together all there is under `iso` (`snmp-server view all-objects 1.0 included`, and so on): OS10 takes a view's subtree as a number, not as the name `iso`.  A user whose group grants it no access (it meets no entry of the group: a group the source does not declare, or no entry at its level or a weaker one, which RFC 3415 refuses every object) is written into its group, of which no entry it meets is declared, with no line, as the source had it.  Where the tree states no grant (an entry at the user's level that names no read view, a role the config defines), the user is written into its group under a `review:` line, and the job is `partial`.  Where the users of one group differ, no entry is declared that a user of no stated grant, or of no access, would meet, and a user that then meets less than its grant says so. |
| `/snmp/v3-user/engine-id` | Lossy | OS10 states the engine ID on its own `snmp-server engineID local` line rather than on the user, so a per-user engine ID from a cross-vendor source drops while the user renders. |
| `/interfaces/interface/vrrp-groups/group/mode` | Lossy | OS10 renders **real VRRP**, so a cross-family source mode (HSRP / CARP) is written as VRRP: the operator's redundancy intent for the virtual IP survives but the wire protocol changes, which a `! review:` line in the group says, holding the job `partial` (⚠️ up to 0.8.2 nothing said it).  Same-vendor VRRP round-trips losslessly. |
| `/interfaces/interface/vrrp-groups/group/authentication` | Unsupported | OS10 takes a key (`authentication simple-text`) only while the switch runs VRRP version 2, a setting of the whole switch: the group is written without its key, under a `! review:` line that shows no value.  ⚠️ Up to 0.8.2 nothing in the output said so. |
| `/interfaces/interface/vrrp-groups/group/{virtual-mac,track-interfaces,track-decrements,description}` | Lossy | Not modelled in the v1 VRRP surface; the group renders (id / priority / preempt / `advertise-interval` / virtual addresses) without them.  OS10 tracks a track-OBJECT id, not an interface name, so a canonical track-interface list has no faithful form. |
| `/interfaces/interface/vrrp-groups/group/virtual-ipv6s` | Lossy | OS10 expresses IPv6 VRRP through a SEPARATE `vrrp-ipv6-group` stanza that v1 does not render, so IPv6 virtual addresses are not written, under a `! review:` line that holds the job `partial`, while the IPv4 group survives. |
| `/vxlan-vnis/{vni,vlan-id,source-interface,source-address,mcast-group,flood-list,udp-port}` | Unsupported | OS10 reaches an overlay through a `virtual-network <vnid>` indirection deferred past v1; no VXLAN is rendered. |
| `/evpn-type5-routes/route` | Unsupported | No EVPN is rendered; BGP / EVPN is Tier-3 on OS10. |
| `/anycast-gateway-mac` | Unsupported | No distributed-anycast-gateway concept (see the virtual-gateway rows above). |
| `/system/timezone` | Supported | `clock timezone`, in the two forms of Dell's User Guide (10.5.0): `standard-timezone <name>`, a name of the tz database, and `<label> <hours> <minutes>`, an offset from UTC (the guide's example is `IST 5 30`, east of UTC).  OS10 has no summer-time command and "supports the DST feature only for standard time zones", so an offset is read as the database's fixed zone of that offset, where there is one (whole hours, -12 to +14: `EST -5 0` is `Etc/GMT+5`); its label is not carried.  An offset with minutes or past those hours, and any other form, is a row and no zone; the last line is the zone.  Written after the hostname: UTC and a fixed offset in the offset form, under a label of `UTC` and the offset (`clock timezone UTC-5 -5 0`), any other name with `standard-timezone`, as it stands.  Not established: whether OS10 takes a sign and digits in the label, whether it takes every name of the database, and how a running configuration prints the `standard-timezone` form.  ⚠️ Until 2026-12-06 the line was a row and nothing more, and a zone from another platform was in no OS10 output. |
| `/dhcp-servers/pool` + `/dhcp-servers/pool/{range,more-ranges,interface,gateway,dns-servers,domain-name,lease-time}` | Unsupported | v1 parses no DHCP server pool. |
| `/radius-servers/server/{host,key}` | Unsupported | v1 parses no AAA `radius-server` config. |
| `/interfaces/interface/dot1q-vlan` | Unsupported | Per-port dot1q sub-interface VLAN tagging is not modelled. |
| `/interfaces/interface/dot1q-inner-vlan` | Unsupported | Nor is the inner tag of a Q-in-Q sub-interface. |
| `/interfaces/interface/voice-vlan` | Unsupported | Per-port voice VLAN is not modelled. |
| `/routing-protocols/{bgp,ospf,eigrp,isis}` | Unsupported | Tier-3 — captured for the dropped-Tier-3 banner, never auto-rendered cross-vendor. |
| `/access-list/{extended,standard,ipv6}` | Unsupported | ACLs are Tier-3 — auto-translating risks subtly-permissive rules. |
| `/firewall` | Unsupported | Tier-3. |
| `/nat` | Unsupported | OS10 does not host typical edge NAT. |
| `/qos` | Unsupported | QoS / DCB is Tier-3 — too platform-specific to auto-translate. |
| `/local-users/user/privilege-level/from-2-to-14` | Lossy | An account at a level from 2 to 14 is written `role netoperator priv-lvl 1`, the highest level OS10 takes for that role (one of an OS10 config is written as it stands).  What the source lets such a level do (`privilege exec level 5 ...`, a role's rules) is not translated. |
| `/local-users/user/role` | Lossy | A local user's role is a name of the platform that defines it.  It is written as it stands only from a config of OS10.  From another platform the account is given `role sysadmin` at privilege 15 and `role netoperator` below it, chosen from the privilege level; the source's role is not carried.  An account in a role the source config defines is written under a `review:` line onto OS10, since what the role grants is not translated, and the job is `partial`. |
| `/local-users/user/remote-login` | Unsupported | An account whose login a remote server checks (a FortiOS admin with `set remote-auth enable`) is a `review:` comment in the account's place, with a warning, and the job is `partial`: a password it holds is a backup, and a local account would let it in every day. |
| `/local-users/user/allowed-from` (and `allowed-from/more-than-one`) | Unsupported | The networks an account may log in from (a FortiOS admin's `trusthost` lines, a RouterOS user's `address`) are not written, so the account made from it could log in from any host: the job has a warning for each, with how many there are, and is `partial`. |


### B. Tier-3 sections detected banner

When a source codec parses a config that contains stanzas it
deliberately drops (firewall, NAT, QoS, route-maps, IPsec, etc.),
the parser's per-vendor heuristic detector populates
`CanonicalIntent.dropped_tier3_sections` with the matching
stanza headers.  The migrate page renders these as a warning banner:

> ⚠ Tier-3 sections detected in source — The source config contains
> N section(s) this tool does not translate (firewall rules, NAT,
> QoS, route-maps, IPsec, etc.).  These will NOT appear in the
> rendered output.  Operator must apply them manually on the target
> device.

One kind of row is not a section to apply by hand.  A Junos
statement the source had **deactivated** (`deactivate <path>` in
set-form, `inactive:` in the hierarchical form) is not in force on
the device, so it is left out of the translation and listed here as
`inactive: <path>`; a statement under a load file's `delete:` is
listed as `delete: <path>`; a Junos configuration group that no
`apply-groups` statement names, which the device applies nowhere, is
listed as `unapplied: groups <name>`, one row a group and none for
what is in it (a group that a deactivated `apply-groups` names has
that statement's `inactive:` row instead); and an IOS XR `interface preconfigure
<name>` stanza, which is configuration the router holds for an
interface it does not have until the line card is put in, is listed
as `preconfigure: interface <name>`.  No interface is made of such
a stanza, neither one called `preconfigure` nor the port it names,
and nothing in it is read.  An IOS XR or EOS sub-interface of a port
or a bundle that states no tag, which the device does not bring up,
is listed as `untagged: interface <name>`, and nothing of it is in
the output.  An AOS-S DHCP pool or server setting of a switch whose
DHCP server is not enabled is listed as `disabled: dhcp-server pool
<name>`, and a pool the server discards, with neither a network and
a range nor a static binding, as `incomplete: dhcp-server pool
<name>`: neither served anything.  A FortiGate DHCP server of `status
disable` is listed as `disabled: config system dhcp server edit <id>`,
and is not translated, and a RouterOS route held `disabled=yes`, and
an IOS-XE route of administrative distance 255, which IOS does not
install, as `disabled: ip route <destination>` (`ipv6 route` for an
IPv6 one).  A RouterOS address held `disabled=yes` is listed as
`disabled: ip address <prefix>` (`ipv6 address` for an IPv6 one), and
a RouterOS VRRP instance held so, with the addresses on it, as
`disabled: interface vrrp <name>`: neither answers on anything.  A
RouterOS DHCP client held so, or one of a release before RouterOS 7
whose line states no `disabled=`, is listed as `disabled: ip
dhcp-client <interface>`: it asks for no address.  A FortiGate route of `status disable` is listed as
`disabled: config router static edit <id>` (`router static6` for an
IPv6 one).  An AOS-S time server the switch does not poll -- an SNTP
server where SNTP has no unicast mode or `timesync` selects another
protocol, an NTP server where NTP is not enabled or `timesync` is
not `ntp` -- is listed as `disabled: sntp server` or `disabled: ntp
server`.  An AOS-CX time server of a client that is not enabled (no
`ntp enable`) is listed as `disabled: ntp server`.  An AOS-S SNMPv3
user of a config with no `snmpv3 enable`, which the switch does not
answer, is listed as `disabled: snmpv3 user`, a row that names no
user.  An AOS-S `ip default-gateway` of a config that states `ip
routing`, which a switch that routes does not use, is listed as
`disabled: ip default-gateway`, a row that names no address; and an
`ip route` to the default of a config that states a gateway and no
`ip routing` as `disabled: ip route 0.0.0.0/0` (such a switch uses
its gateway, and whether it uses that route as well is not
established).  An IOS-XE `ip default-gateway` is read the same way.
Whether the device routes is taken from its `ip routing` or `no ip
routing` line; with neither, a Catalyst stack member does not route
and a router (by its `license udi pid`) does.  A config that says
neither and names no platform keeps its `ip route` to the default,
and lists a gateway beside it as `disabled: ip default-gateway`.  An
AOS-CX community, SNMPv3 user or trap host of a switch that
enables SNMP on no VRF (no `snmp-server vrf`), which answers no one
and sends nothing, is listed as `disabled: snmp-server community`,
`disabled: snmpv3 user` or `disabled: snmp-server host`, a row that
names none of them.  An OPNsense
account whose `<disabled>` is set, which OPNsense locks, is listed as
`disabled: system user`, a row that names no account, and so are a
RouterOS `/user` of `disabled=yes` (`disabled: user`) and a VyOS
`system login user` held `disable` (`disabled: system login user`):
onto the account's own platform it is written instead, with its
password and still disabled, and what of an OPNsense one is not
carried is a row (`disabled: system user <element>`), and one with no
password is left out there as well; a `<dhcpd>`
zone with no `<enable>`, which OPNsense does not serve (it is the
element being there that counts, so `<enable>0</enable>` is served),
as `disabled: dhcpd <zone>`; a static route whose `<disabled>` is
set, which OPNsense does not install, as `disabled: staticroutes
route`; and a gateway whose `<disabled>` is `1` as `disabled:
gateways gateway_item`.  Rows that read alike are one row that counts
them.  An OPNsense account whose `<expires>` holds a date is carried,
with no expiry, and a row says so: OPNsense locks it a day after that
date, which may already be past, and no row names the date or the
account.  An AOS-CX
`interface vxlan` that is down (it says
`shutdown`, or no `no shutdown`) carries none of its VNIs, and is
listed as `shutdown: interface vxlan <N>`; none of its VNIs is in
the output.  A VyOS `interfaces vxlan` device that states
`disable` is listed as `disabled: interfaces vxlan <name>`, and
neither its VNI nor its `vlan-to-vni` map is in the output.  The
switchport lines left on a port that says `no switchport` (IOS-XE,
NX-OS, EOS, OS10), which is routed and in no VLAN, are listed as
`disabled: interface <name> switchport`, one row a port.  The
banner counts only the sections,
says in a sentence of its own what the other rows are, and is
headed "Statements the source held and did not run" when it holds
nothing else.  A same-vendor Junos job does not write the statement
back as inactive: it is gone from the output, and the row is the
record.

Such a row names the statement and never a secret.  Its path is cut
after the first word that names one (a word with `community`,
`password`, `secret`, `key`, `psk` or `authentication` in it) and
the cut is marked: `inactive: snmp community ...`.  A deactivated
leaf is named by its first word, without its value.  A row for a
section is the stanza header as the config has it, cut where the
detector takes the whole line: after the first word one of whose
parts (cut at `-` and `_`) is `key`, `password`, `passwd`,
`passphrase`, `secret`, `psk`, `psksecret` or `pin`.  So `crypto
isakmp key <key> address <peer>` is the row `crypto isakmp key ...`,
and a word that merely holds one (`keyring`, `mapping`) cuts
nothing; `community` and
`authentication` are words of a header's path there (`set
policy-options community <name>`, `aaa authentication login`).  Up
to 0.7.7 such a row held the key.

A job whose only rows are of this kind, and which recognised
nothing else, is `partial`: a statement is named whether or not
anything under it would have been read, so the row is not a sign
that the text was a config.  The rows of this kind are bounded:
past the bound, one last row counts the statements not listed.

A row that begins `stated twice:` is not a section either, and
nothing is left out for it.  A config merged by hand, or pasted with
a stanza in it twice, states a route, an address or a server more
than once, and the device holds it once.  Where every parse ends,
each list of the tree keeps the first of entries equal in every
field, and the row counts those taken out, by the place in the tree
that held them and never a value: `stated twice: 1 entry(ies) equal
in every field to one stated before (static_routes: 1): the device
holds each once, and each is written once`.  In an ordered list
(servers tried in turn) an entry is taken out only where every field
matches one before it, so what goes is an entry the first one
shadows and nothing moves.  A record of a thing a later statement
restates (a port by its name, a route by its table, destination and
next hop) is compared with the latest record of that thing alone:
three statements of one route that say one distance, another and the
first again are all kept, and the output ends on the last, as the
device does.
(Access lists and policies, whose
entries carry sequence numbers, are Tier-3 and not in the tree.)  The
banner gives the row a sentence of its own, and is headed "Entries
the source states more than once" when it holds nothing else.

Rows a parser adds itself are sections, counted with the others
and true of the same sentence — they are not in the output:

* **`interface range ...`** (IOS-XE, IOS XR, OS10, AOS-CX) — the
  header of a stanza that configures several ports at once.  It names
  no interface, so no interface is made of it and nothing in it is
  read.  Where it has lines under it, the row gives their number and
  the job is `partial`: `interface range Gi1/0/1 - 4: names more than
  one interface; 2 line(s) under it are not in the output; the job is
  partial for this`.  Configure the ports it covers on the target by
  hand.  Up to 0.9.0 the row was the header alone, in a job that could
  say `completed`.  A header with nothing under it is still such a row,
  and holds nothing.  An
  OS10 range header printed with a space in front of it is read
  as one in column 0.  An OS10 range of Ethernet ports is read, and
  is no row: each port it names is read with every line of the
  stanza.  An OS10 range of port channels or VLANs is a row, and so
  is a range of Ethernet ports whose list is not read whole or whose
  lines set what one interface holds (an address, a VRRP group); the
  [vendor page](vendors/dell_os10.md#port-naming) says which.  Up to
  0.8.2 every OS10 range was a row, and a port named only by one was
  in no output.
* **`interface breakout <port> map <profile>`** (IOS-XE, IOS XR)
  — OS10's line for splitting a port into lanes, in a text read as
  one of those two.  It names no interface either: one row a line,
  and nothing of it in the output.  NX-OS's own line for it,
  `interface breakout module <n> port <ports> map <mapping>`, is a
  row the same way.  From OS10 itself, every such line is one row
  between them, `interface breakout`.
* **`service instance: ...`, `xconnect: ...`** (IOS-XE CLI) and
  **`l2transport: ...`** (IOS XR) — ports in a layer 2 service.  Such a
  port forwards frames and does not route, and the tree has no place for
  a service, a bridge domain or a pseudowire.  One row for each word
  counts them: `service instance: 9 on 4 interface(s)
  (GigabitEthernet1/0/1, GigabitEthernet1/0/2, GigabitEthernet1/0/3 and
  1 more), 2 of them shut: the tags each takes and the bridge domain it
  joins are not in the output; the job is partial for this`.  The port
  itself is in the output as its other lines state it, and an IOS XR
  `l2transport` interface stands there as a ROUTED one: take it out, or
  build the service on it, by hand.  Up to 0.9.0 there was no row, in a
  job that could say `completed`.
* **`interface <a range or a list>`** (every source above, and NX-OS
  and EOS) — a header
  that names several interfaces where a name goes (`interface
  ethernet 2/29-30`, `interface ethernet 2/29, ethernet 2/33`,
  `interface ethernet 1 - 4`, `interface ethernet1/1/9-1/1/12`), or
  words that are no one name.  No interface is made of it and
  nothing in it is read, and with lines under it the job is
  `partial`, as for `interface range`.  Configure the
  ports it covers on the target by hand.  Up to 0.9.0 IOS-XE and IOS
  XR text with `interface GigabitEthernet1/0/1 - 2` was port 1 alone,
  and AOS-CX `interface lag 1-2` LAG 1.  A type and its number
  written apart (`interface ethernet 1/2`; on OS10 `interface
  ethernet 1/1/14`, as Dell types it) is one name, and is read as
  the name the switch prints (`ethernet1/2`, `ethernet1/1/14`).
* **`filter in use: <statement>, on <place>`** (every source but
  IOS-XE NETCONF) — a packet filter the source has in force, and
  where: `filter in use: ip access-group BLOCK in, on interface
  Gi1/0/1, Gi1/0/2`, `filter in use: access-class 10 in, on line vty 0
  4`, `filter in use: family inet filter input ADMINS, on interface
  lo0.0`.  No output holds a filter, so what it held back may pass on
  the target, and what it allowed may stop where the target refuses by
  default.  **Each such row makes the job `partial`**, onto every
  target and onto the source's own platform, until you have set the
  filter up by hand; no map settles it.  Up to 0.9.0 such a row changed
  no status.  The statement is as the source writes it and the place
  has the source's name.  A filter in one direction on several ports is
  one row with its ports, up to 50; past 200 rows one counts the rest.
  What guards the device itself (a line, the control plane, a
  management service or port, a Junos `lo0`) comes first.  A use on a
  port that is shut, or of a list the config does not define, has its
  row as well.  Where the rules are in one table and apply without being
  put on a port, the row counts them: `filter in use: config firewall
  policy, 12 rule(s) in force (allow rules included)`.  A disabled rule
  is not counted, and a table with none in force has no such row.  No
  row shows a rule's name, text or address.  A port in a security zone
  is a filter in use too, also where no policy is stated: a packet
  between two zones that no policy takes is dropped, and an SRX says on
  the zone what may reach it.  A zone with no port, or an IOS-XE zone
  pair with no policy, has its plain row only.  Read: `ip access-group`,
  `ipv4 access-group`, `ipv6 access-group`, `mac access-group`, `ipv6
  traffic-filter`, `access-class` and `vlan filter`; AOS-CX `apply
  access-list`; a Junos `filter` on an interface, a unit or a VLAN (each
  filter of a list in its order, and one an applied group gives) and on a
  forwarding table (`forwarding-options family <family> filter`, in a
  routing instance too); a Junos SRX's `security policies` between zones
  and `global`, counted, and each `security-zone <zone> interfaces`;
  IOS-XE's `zone-member security` on a port, the `service-policy type
  inspect` of a zone pair, and the older `ip inspect` on a port; on
  VyOS `firewall in name` and the like, the later `firewall interface`
  form, a zone's `from <zone> firewall`, `default-firewall` and
  `intra-zone-filtering`, and a base chain (`firewall ipv4 input
  filter`) with its rules or its default of drop; the list a server's
  own line names, which says who may ask the device's server: `ip http
  access-class` (IOS-XE), `ntp access-group` (IOS-XE, NX-OS, and in the
  NTP block of IOS XR), `ssh server ... access-list` (IOS XR),
  `snmp-server ipv4 access-list` (EOS) and an SNMPv3 group's `access`
  (IOS-XE); FortiOS `config firewall policy`, `policy6`,
  `local-in-policy` and `local-in-policy6`; RouterOS `/ip firewall
  filter`, `/ip firewall raw`, `/ipv6 firewall filter`, `/ipv6 firewall
  raw` and `/interface bridge filter`; OPNsense `<filter>` and
  `<OPNsense><Firewall><Filter>`.  Not read: what Junos
  `logical-systems` and `tenants` hold; a filter inside a
  `service-policy` on a control plane, the list of IOS XR's `http
  server` and of IOS-XE's `snmp-server file-transfer`, VyOS
  `global-options state-policy`, RouterOS `/interface ethernet switch
  rule`, FortiOS `interface-policy` and its other policy tables, and
  the filters of an IOS-XE NETCONF source, whose elements are plain rows.
  The list of an SNMP community, and an NX-OS SNMPv3 user's, is named in
  the row that counts the ones left out, which shows no community string
  and no user.  A filter that is defined and used nowhere, NAT, a
  FortiOS VIP, RouterOS mangle rules, address lists and shapers keep
  their plain rows, which hold no job.  Up to 0.8.2 most of the uses had
  no row, and the others did not say where.
* **A command's words** (OS10, Arista EOS, Cisco NX-OS, Aruba AOS-CX,
  Cisco IOS XR, Aruba AOS-S, Cisco IOS-XE CLI) — each kind of line in
  column 0 that no reader of the parser takes and no pattern of the
  detector names.  On OS10: `clock timezone`, `spanning-tree mode`,
  `nve`, `virtual-network`, an `ntp server`, `logging server` or `ip
  name-server` line with a tail (a VRF, a key, a severity) and the
  like.  On EOS: `router bgp`, `router ospf`, `ip access-list` (the
  plain `ip access-list <name>` form; `extended` and `standard` have
  a row of their own), `ip prefix-list`, `spanning-tree mode`, `aaa
  authorization`, `management api`, `daemon`, `logging buffered`, a
  `vlan` line that is a range or a list, an `ip name-server` line of
  more than one server, `ip address` (VARP source NAT) and the like.
  On NX-OS: `vpc domain`, `evpn`, `ip prefix-list`, `spanning-tree
  mode`, `logging level`, `line vty`, `copp profile`, `vdc`, `boot
  nxos`, a `feature` line of a service nothing translates (`feature
  bgp`, `feature ssh`; one whose configuration is read, such as
  `feature interface-vlan` or `feature lacp`, is not a row), a second
  `hostname` line, a second line of a
  local user's name and the like.  The NX-OS renderer writes its own
  `vdc`, `line` and `boot` lines, which are not the source's, so an
  NX-OS job onto NX-OS has those rows as well.  On AOS-CX: `vsx`,
  `evpn`, `ip dns`, `ip prefix-list`, `ssh server`,
  `spanning-tree priority`, `tacacs-server host`, `apply
  access-list`, `router vrrp`, a `logging` line (the word alone:
  AOS-CX takes a syslog server's host name right after it), a
  `vlan` line of a list, a range or an id no switch has, a second
  `hostname` line, a second line of a
  local user's name and the like.  On IOS XR: `snmp-server
  traps`, `ssh server`, `line default`, `telemetry
  model-driven`, `group` and `apply-group`, `segment-routing`,
  `lldp`, `router hsrp`, a `logging` line that names no host
  address (its row is the word alone: IOS XR takes a host's name
  right after it), a `domain` line other than `domain name` and
  `domain name-server`, a second `hostname` or `domain name` line,
  a second line of a local user's name and the like; the lines the
  router prints before the configuration (`Building
  configuration...`, the time) and the line that ends a block
  (`end-policy`, `end-set`, `end-group`) are not.  On AOS-S:
  `spanning-tree` and `spanning-tree mode`, `ip routing`, `ip
  authorized-managers`, `ip ssh`, `aaa port-access`,
  `dhcp-snooping`, `module`, `snmp-server enable`, `router ospf`
  and `device-profile` (each with the lines of its context, with
  their indentation or without), an SNMP host or a RADIUS server
  named by an IPv6 address, an `snmpv3 user` line of a form the
  parser does not read, a `vlan` line of a list, a `password` line
  that sets no account (`password minimum-length`), a `no logging` line (its row is
  those words alone: what follows `logging` is a server) and the
  like; the line the switch prints before the configuration
  (`Running configuration:`) is not.  On IOS-XE: `spanning-tree
  mode`, `line con` and `line vty`, `ip ssh`, `ip http`, `ip
  routing`, `ip dhcp snooping`, `service` and `no service` lines,
  `aaa new-model` and the other `aaa` lines, `router ospf` and
  `router bgp` (each with the lines of its stanza), `snmp-server
  enable`, an SNMP host named by an IPv6 address, a `username`
  line of a form the parser does not read (`algorithm-type`), a
  `logging` line that names no host address (its row is the word
  alone: a syslog host's name or address can come right after
  it), a second `hostname` or `ip domain`
  line, a second line of a local user's name and the like; the
  lines the device prints around the configuration (`Building
  configuration...`, `Current configuration : <n> bytes`, `Using
  <n> out of <n> bytes`, the boot markers) are not.  The IOS-XE
  renderer writes its own `service timestamps` lines, so an IOS-XE
  output read again has that row.
  The row is the line's command
  word, and the word after it where that says which command it
  is, never a value; one row a kind, however many lines it has,
  and past the bound one row counts the kinds not listed.  A line
  that begins with a word the platform's configurations are not
  seen to begin with is counted in one row, `<n> lines in column 0 that
  begin with no command this parser knows (the first is line
  <k>)`, which shows none of its text, and which is no sign that
  the text was a config: a text that gives that row and nothing
  else is `partial`, "No source constructs were recognized", as
  one that gives no row.  An indented line of a stanza the parser
  reads that the stanza's reader does not take has no row.  On OS10
  an indented line in NO stanza (under a `!` in column 0, or before
  the first line in column 0) is counted in one row, `<n> lines
  indented under no stanza this parser reads (line <k> <word>, ...)`,
  which names the first line of the first runs and no value, and is
  no sign that the text was a config either.  Until
  2026-11-12 (OS10) and 2026-11-13 (EOS, NX-OS, AOS-CX, IOS XR,
  AOS-S, IOS-XE) such lines were in no output and no row.
* **A menu's path** (RouterOS) — each menu that has lines and that
  no handler of the parser reads, in whichever form its lines are
  written: under a line of the menu's path, or each with the path
  before it, as `export terse` writes them, the path's words parted
  by spaces or by `/`.  `/ip service`, `/interface bridge port`,
  `/interface bridge vlan`, `/interface wireless security-profiles`,
  `/interface wireguard`, `/ppp secret`, `/system scheduler`,
  `/routing table` and the like; a menu one of the detector's
  patterns below takes is that pattern's row (`/queue`).  The row is
  the path, never a value; one row a menu, and past the bound one
  row counts the menus not listed.  A line in no menu -- before the
  first, or one whose path begins with a word the parser does not
  know as the top of a menu (`/container`, a file's path) -- is
  counted in the one row, as above, that shows none of its text and
  is no sign that the text was a config.  A line of a menu a handler
  reads that the handler does not take has no row.  A bridge with a
  port in force has a row of its own beside its menu's, which names
  the bridge and its ports and makes the job `partial`.  Until 2026-12-03
  only the detector's menus had a row, and only where the usual
  export's form wrote them: every other menu was in no output and no
  row.
* **A block's path** (FortiOS) — each `config` block at the top of
  the text that no reader of the parser takes: `config system zone`,
  `config system settings`, `config system sdwan`, `config firewall
  address6`, `config log syslogd setting`, `config system replacemsg
  admin` and the like.  The row is `config` and the block's path up
  to the first word that is no keyword (a quoted name is not shown),
  never a value; a block one of the detector's patterns below takes
  is that pattern's row (`config vpn ipsec`); one row a path, and
  past the bound one row counts the blocks not listed.  A statement
  in no block -- a `set` or an `edit` before the first `config` or
  after an `end`, or a statement of a block whose path begins with a
  word no FortiOS configuration is seen to begin one with -- is
  counted in one row, `<n> statements in no config block this parser
  knows (the first is line <k>)`, which shows none of its text and
  is no sign that the text was a config.  A `next` with no entry open
  where it stands, or an `end` with no block open, closes nothing: it
  is counted in a row of the same kind, `<n> next or end lines that
  close nothing open (the first is line <k>)`, and the lines after it
  are read where they stand.  Until 2026-12-03 such a `next` ended
  the entry of the block it was in, and every entry after it in the
  table was a statement in no block.  A table or a setting inside
  a block the parser reads that its reader does not take has no row
  of this kind.  Until 2026-12-03 only the detector's blocks had a
  row: every other block was in no output and no row, and a statement
  in no block was dropped with nothing said.
* **A node's path** (VyOS) — each node in the top two levels of the
  text that no reader of the parser takes: `service ssh`, `service
  dhcp-server`, `service dns`, `system syslog`, `system console`,
  `system config-management`, `interfaces bridge`, `interfaces
  wireguard`, `qos interface`, `qos policy`, `high-availability vrrp`
  and the like.  The row is the node's path, two words at most (a word
  of another shape -- a quoted one -- is not shown, and the row is the
  word above it), never a name or a value under it; a node that is a
  Tier-3 section in the table below is that section's row (`nat`,
  `bgp`) -- by its place in the tree, so the `policy` node of `qos`, a
  traffic policy, is `qos policy` and not the `policy` section; one
  row a path, and past the bound one row counts the nodes not listed.  A
  line in no node -- a line at the top that opens none, or a line of
  a node at the top whose word is not one a committed VyOS
  configuration or a `set` line of VyOS's configuration guide begins
  with -- is counted in one row, `<n> lines in no configuration node
  this parser knows (the first is line <k>)`, which shows none of
  its text and is no sign that the text was a config.  A `set` form's
  lines are counted as they were written.  A bridge in force with a
  port or an address has a row of its own beside its node's, which
  names them and makes the job `partial`.  What a node the parser
  reads holds that its reader does not take (a setting of an `interfaces
  ethernet` node) has no row of this kind; a RADIUS or TACACS+ server
  under `system login` has one of its own.
  Until 2026-12-03 only the detector's nodes had a row: every other
  node was in no output and no row, and a line in no node was dropped
  with nothing said.
* **A statement's path** (Junos) — each statement, at the top or in a
  group applied there, that no reader of the parser takes: `set
  system services ssh`, `set system root-authentication`, `set system
  syslog file`, `set system login class`, `set chassis
  aggregated-devices`, `set protocols bgp`, `set protocols lldp`, `set
  routing-options autonomous-system`, `set snmp view`, `set poe
  interface` and the like.  The row is `set` and the statement's path
  down to the first word no reader takes, with the word after it
  where no reader takes anything of a level at the top (`set
  protocols bgp`, not `set protocols`); a word of another shape -- a
  name, a number, a quoted string -- is not shown, and the row is the
  path above it; never a value.  A statement of a VLAN or of a routing
  instance is under a name the operator chose, which the row has as
  `<name>` (`set routing-instances <name> protocols bgp`, `set vlans
  <name> interface`), one row for however many state it; and the VLANs
  with no number (`vlan-id none`, `all`, or none stated), which are not
  translated, are one row that names a few and counts the rest.  A
  statement of something the parser reads a part of -- a port, a unit,
  a user, a syslog host, a static route, a DHCP pool -- is a row down
  to the first word that is not read, after the others, with a
  placeholder for each name, number and address (`set interfaces
  <name> unit <N> family inet rpf-check`, `set system login user <name>
  authentication ssh-rsa`); an account's `uid`, for which every device
  has its own, has none.  A
  statement one of the detector's
  patterns below takes is that pattern's row (`set firewall filter
  <name>`), in an applied group as well; one row a path, and past the
  bound one row counts the paths not listed.  A statement of a
  logical system or of a tenant, neither of which is translated, is
  such a row, with `<name>` for the system's own; but the interfaces
  configured under one are a row that names the system, and an
  interface of the top that its routing instance names is written
  without what it routes and is named: those rows make the job
  `partial`
  ([`vendors/juniper_junos.md`](vendors/juniper_junos.md#common-gotchas)).
  A group that is not
  applied is not in force, and gives none of these rows: it is one
  `unapplied: groups <name>` row (above).  An `apply-groups` below
  the top level gives that level what the group holds under the
  level's path -- written out, or under a pattern that matches the
  level's word -- after the groups of the top and of any outer level,
  and a value the level states itself wins over all of them; what no
  reader takes of it is a row as above.  One that names a group
  holding nothing, or a level deeper than a group's pattern is
  followed, is a row of this kind, its path with the word (`set
  interfaces ge-0/0/1 apply-groups`), and gives nothing.  Nothing is
  made of the word itself -- up to 0.8.2 `set interfaces apply-groups
  G` was an interface called `apply-groups` on every target, and the
  group gave its level nothing.  An `apply-groups-except` below the
  top level is a row of this kind, and keeps its level from a group
  applied above it: the group's statements under it are not given to
  it.  A line in no hierarchy
  level -- a line that is no statement (not a `set`, `delete`,
  `protect`, `unprotect`, `activate` or `deactivate` line, nor a
  comment), or a statement whose first word is no top-level statement
  of the table in Juniper's "CLI Configuration Mode Overview" and none
  a committed Junos configuration begins with -- is counted in one
  row, `<n> lines in no hierarchy level this parser knows (the first
  is line <k>)`, which shows none of its text and is no sign that the
  text was a config.  Its lines are numbered as the text that was
  given numbers them: a hierarchical text's by the line a statement's
  own words begin on.  What a level the parser reads holds that its
  reader does not take (`storm-control` under a port's unit,
  `routing-options rib <table> multipath` in an instance) has no
  row of this kind.  A `delete` line has none either: it is applied,
  and takes out what the lines before it stated (the statement and
  everything under it, by whole words), so a deleted statement is in
  no output and no row, and a `set` after it states it again.  A
  `wildcard`, `rename`, `copy`, `replace` or `insert` command is
  refused in words
  ([`TROUBLESHOOTING.md`](TROUBLESHOOTING.md#the-job-says-parse-failed-for-a-junos-wildcard-line)).
  A job onto Junos that
  moves no name writes an applied group's body as it was, its unread
  statements included, and still has their rows: there they
  over-report.  Until 2026-12-03 only the detector's statements had a
  row, and only at the top: every other statement was in no output
  and no row, and a line in no hierarchy level was dropped with
  nothing said.
* **An element's path** (OPNsense, and IOS-XE over NETCONF) — each
  element at the top of the
  document, under `<system>` or under `<OPNsense>`, that no reader of
  the parser takes: `<unbound>`, `<dnsmasq>`, `<cert>`, `<hasync>`,
  `<system><ssh>`, `<system><webgui>`, `<system><group>`,
  `<OPNsense><Kea>`, `<OPNsense><IPsec>`, `<OPNsense><wireguard>`
  and the like.  The row is the element's path, its tags as XML
  writes them, never an attribute, a text or a child; where no element
  of the path holds a text or an element, the last tag is written
  `<tag/>` (`<system><ipv6allow/>`, `<ipsec/>`): OPNsense reads some
  settings by whether the element is there, and an empty section is
  not one that holds settings.  A tag of another shape -- a namespace,
  a letter outside ASCII -- is shown as `?`.  An element the detector
  below names is the walk's row where the walk meets it, and the
  detector's row where it is deeper than those places; one row a
  path, and past the bound one row counts the
  elements not listed.  The document's `<version>` and `<revision>`
  are not the device's and have no row.  There is no row for a line in
  no element: a text whose root is not `<opnsense>` is refused.  Each
  child of an element a reader takes that the reader does not take is
  a row of this kind too, after these and bounded with them: a zone's
  `<interfaces><lan><blockpriv>`, a DHCP zone's
  `<dhcpd><lan><staticmap>`, a user's `<system><user><descr>`, a
  gateway's `<gateways><gateway_item><interface>` (but for a default
  gateway an interface learns, where it is read), a setting of
  `<snmpd>` or the os-net-snmp plugin other than those it reads.  A
  virtual IP that is not
  CARP or VRRP, and an `<authserver>` that is not RADIUS, is a row of
  its own (below).  Until 2026-12-03 only the detector's elements had a
  row, wherever their tag appeared in the text and whether or not they
  held anything: every other element was in no output and no row; and
  before a later change that day nothing a reader skipped had a row.
  The IOS-XE NETCONF parser makes the same rows: each element of the
  document no reader takes, above the OpenConfig `<interfaces>` it
  reads and the native `<snmp-server>` and `<clock><timezone>` (whose
  own rows are below; `<summer-time>` beside the zone is a row), and
  each child of an interface, a sub-interface or an address that its
  reader does not take -- a switchport (`<ethernet>`), a VLAN
  interface's `<routed-vlan>`, an interface's `<mtu>`, the native host
  name and routing.  A `<state>` container is the device's state and
  has no row, nor does the native `<version>`.  Up to 0.8.2 none of
  these had a row.
* **`<virtualip><vip>: a Proxy ARP address ...`**, **`... an address
  of type Other ...`**, **`... a virtual IP of a mode this parser does
  not read ...`** (OPNsense) — a virtual IP that no interface holds.
  An IP alias is carried: with no `<vhid>` it is a secondary address of
  its zone's interface, of the prefix in `<subnet_bits>`, and with one
  it is a virtual IP of that interface's CARP or VRRP group.  An alias
  that cannot be (a VHID its interface has no group of, a prefix length
  out of range, an interface with no static address of that family) is
  a row that says why, and so is the `<descr>` of an alias, which no
  address holds.  The row names the mode and nothing the element holds.
* **`<system><authserver>: a server of type ldap, not translated`**
  (OPNsense) — an authentication server that is not RADIUS: LDAP,
  LDAP + TOTP, TOTP, a voucher server or the local database.  The row
  names the type and never the host, a bind password or a secret; a
  type OPNsense may add later is "a type this parser does not read".
  LDAP, with TOTP or without, makes the job `partial` (`login servers:
  ...`, above).
* **`<dhcpd><zone>: no <zone> in <interfaces>, so its DHCP pool has
  no interface`** (OPNsense) — a DHCP pool keyed by a zone no
  device is assigned to.  It has no interface to be on, and is
  left out.
* **`/ip route: <n> route(s) in a routing table other than main
  ...`** and **`/ip route: <n> unreachable or prohibit route(s), or
  blackhole route(s) that name a gateway ...`** (RouterOS) — the
  routes of a VRF, the routes that discard what they match and
  answer with an ICMP error, and a `blackhole` route that names a
  gateway as well.  The tree has a form for none of them, and they
  are left out.  Write them on the target by hand, a VRF's routes in
  that VRF.  The job is `partial`.  A `blackhole` route that names no
  gateway is the tree's route that discards, and is translated.
* **`/ip route: <n> line(s) with no destination that are not read as a
  default route ...`** (RouterOS) — an `add` line with no
  `dst-address=` is the default route where it has a gateway or
  discards, and holds the settings of a route only.  Any other such
  line is not translated: look at it in the source, and write what it
  does by hand.  Where one states a gateway or discards, and is not
  disabled, it may be a default route, and the job is `partial`.
* **`/ip route: <n> route(s) with a word that is no key=value and not
  blackhole ...`** (RouterOS) — a route whose `add` line holds a flag
  the parser does not read (a bare `unreachable` or `prohibit`, which
  RouterOS 7 does not give as a form; any other bare word).  Such a
  flag may change what the route does, as `blackhole` does, so the
  route is left out whole, and the job is `partial`; the row names no
  word.  Read the source line and write the route on the target by hand.
* **`/ip route: <n> route(s) that state no gateway ...`** (RouterOS) —
  an `add` line with a `dst-address=` and neither a `gateway=` nor
  `blackhole`.  The tree has no form for a route with no next hop, so
  the route is left out, and the job is `partial`.
* **`ip route: <n> route(s) in <the global table or VRF names> whose
  line is not read, for its destination, its next hop or a word after
  it ...`** (OS10) — a route with no destination or next hop the
  parser reads, `ip route`, `ipv6 route` and `management route` alike:
  the next hop is in none of the
  forms Dell gives (an address, `interface` and the interface's type
  and number, or both, then a distance): `interface` with no number,
  a bare word after an address, a null interface beside an address, a
  word after the distance.  The route is left out whole rather than
  read in part, and the job is `partial`.  Write it on the target by
  hand.  The row quotes no address: find the lines by the VRF it names
  (`management` for a `management route`).
* **`ip route: <n> route(s) in <the global table or VRF names> whose
  line is not read ...`** (IOS-XE) — a line that begins as a route and
  that the parser does not take: one with no next hop, a destination
  written `<address>/<length>`, a route of a `topology`, an `ipv6 route`
  with a space before the length.  The route is not in the output and
  the job is `partial`.  A setting (`ip route static bfd`) is no route,
  and has the row of any line the parser does not read.
* **`router static: <n> route(s) whose next hop is in another VRF
  ...`** (IOS XR), **`ip route: <n> route(s) whose next hop is in
  another VRF ...`** (IOS-XE, NX-OS, EOS) and **`protocols static:
  <n> route(s) whose next hop is in another VRF ...`** (VyOS) — a
  next hop resolved in the table of another VRF: IOS XR `<prefix>
  vrf <name> <next hop>` (`vrf default` from a VRF's block is the
  global table), IOS-XE `global` after a VRF route's next hop and
  IPv6 `nexthop-vrf <name>`, NX-OS `vrf <name>` after the next hop,
  EOS `egress-vrf <name>`, VyOS `next-hop <address> vrf <name>` and
  `interface <name> vrf <name>`.
  The tree has no form for it, and the route is left out:
  written into the route's own table it would carry traffic the
  source keeps apart.  The job is `partial`.  One that names the route's
  own VRF is read as the route it is.
* **`ip route: <n> route(s) in <the global table or VRF names> whose
  line is not read, for its destination or its next hop ...`** (NX-OS,
  EOS; IOS XR says `router static:`) -- a line with no next hop, with a word
  where the next hop goes, or with a destination that is none.  The
  route is not in the output and the job is `partial`.  The row quotes
  no address: find the lines in the source by the VRF it names.
* **`ip route: <n> route(s) to a next-hop group: ...`** (EOS) -- the
  source sends each to a `Nexthop-Group`, and the canonical model has no
  such next hop.  The routes are not in the output and the job is
  `partial`: write them by hand on the target.
* **`ip route: <n> route(s) with track: ...`** (NX-OS, EOS, IOS XR),
  **`ip route: <n> route(s) with label: ...`** (EOS), and
  **`router static: <n> route(s) with tunnel-id: ...`**, **`... with
  vrflabel: ...`** and **`... with metric: ...`** (IOS XR) -- the route
  is in the output without what the word asks for, and the row says
  what that is.  The job is `partial`.
* **`ip route: <n> route(s) with words after the next hop that are not
  read ...`** (NX-OS, EOS; IOS XR says `router static:`) -- the parser knows
  a fixed list of words there.  From the first word it does not know
  the rest of the line is left alone, a number in it included, since
  that number may belong to the word.  The job is `partial`.
* **`ip route: <n> line(s) with a setting of static routing or a route
  that is not unicast ...`** (NX-OS; IOS XR says `router static:`) --
  `ip route static bfd` in a VRF, `maximum path`, a route below
  `address-family ipv4 multicast`.  No unicast route is missing.
* **`ip route: <n> route(s) whose next hop is learned from DHCP
  ...`** (IOS-XE; `ipv6 route` for IPv6) — `ip route <prefix>
  <mask> [<interface>] dhcp`, a route whose next hop a DHCP server
  hands out.  The tree has no form for it, and the route is left
  out, onto IOS-XE as well: up to 0.8.2 the keyword was written onto
  other platforms as a route out an interface called `dhcp`.  Write
  the target's own form by hand (on many platforms the DHCP client
  on the interface installs the route).  The job is `partial`.
* **`<interface>: takes its <family> address by PPPoE; no output has it
  ...`** (OPNsense, FortiOS, VyOS, RouterOS) — the interface gets its
  address in a way the tree has no form for: by PPPoE, PPP, PPTP or
  L2TP, from the server a RouterOS or SSTP client calls, from a mobile
  network, or from the prefix another interface is given (OPNsense
  Identity Association, FortiOS `ip6-mode delegated`).  A word the parser
  does not know is said as `in a way that is not read`, and the word
  itself is not shown.  OPNsense has the row too for an address with no
  prefix length, and VyOS for an address on a kind of interface that is
  not translated (`wwan`, `pseudo-ethernet`).  Set the interface up on the
  target by hand; the job is `partial`.  Where the interface is off in
  the source the row says so and holds nothing.
* **`vrf default: the <what> of the default VRF (<where>): that VRF is
  the global table, for which the tree has none; not translated`** (EOS,
  AOS-CX, NX-OS) — a route distinguisher, route targets or a VNI
  the config states for the VRF `default`.  EOS, AOS-CX, IOS XR, NX-OS,
  OS10 and VyOS call the global table by that name, so a port or a
  static route in it is written in no VRF; what is stated of the VRF
  itself has no place there, and the job is `partial`.  A description
  alone has the row and holds no job.  State the VPN of the global table
  on the target by hand.  ⚠️ Up to 0.9.0 `default` was a VRF of its own
  on every target.  The name counts as it is written, in lower case.
* **`ip name-server: <n> server(s) reached in a VRF other than the
  global table ...`**, **`ntp server: ...`** and **`logging host:
  ...`** (IOS-XE, EOS; `logging server:` on NX-OS; `ntp:` and
  `logging:` on IOS XR; `system name-server:`, `system ntp server:`
  and `system syslog host:` on Junos; `/ip dns:` and `/system ntp
  client:` on RouterOS; `service ntp:` or `system ntp:` on VyOS;
  `ip dns server-address:` and `ntp server:` on AOS-CX; `ntp
  server:` on OS10) — a
  DNS, NTP or syslog server the line reaches in another VRF:
  IOS-XE `vrf <name>` (any name: IOS-XE
  knows no table `default`), EOS and IOS XR `vrf <name>` other than
  `default`, NX-OS `use-vrf <name>` other than `default`, Junos
  `routing-instance <name>` on the server or at the `syslog` level,
  RouterOS `<address>@<vrf>` other than `@main`, any server of a
  RouterOS NTP client whose `vrf=` is not `main`, any server of a
  VyOS NTP service whose `vrf` is not `default`, an AOS-CX resolver
  whose `vrf <name>` is not `default`, or any server of an AOS-CX NTP
  client whose `ntp vrf` is not `default`.
  The tree has no form for a server's VRF, and the server is left
  out: written in the target's global table, a management VRF's
  server may not be reachable.  Add it on the target in the VRF it
  is in.  An NX-OS `logging server` that names no VRF is read as the
  global table's; which VRF NX-OS uses for it is not established.
  On OS10 it is every server where `ntp enable vrf <name>` puts the
  client in a VRF.
* **`radius-server host: <n> server(s) reached in a VRF other than
  the global table ...`** (EOS, `vrf <name>` other than `default`) and
  **`aaa group server radius: ...`** (IOS-XE, a group with `ip vrf
  forwarding <name>`) — the same for a RADIUS server, and the job is
  `partial`: a server in the wrong table changes who can log in.  Add
  it on the target in its VRF, with its key, which the row does not
  show.  On IOS-XE a server asked in the global table as well is
  written there, and the row says that its use in the VRF is not
  translated.
* **`login servers: the output does not have every server that says who
  can log in (<statements>) ...`** — a RADIUS, TACACS+ or LDAP server
  that is not in the output, and the job is `partial`.  One row a job,
  which names the rows it stands for: `tacacs-server host`, `tacacs
  server`, `radius-server host` (AOS-CX, IOS XR, NX-OS and OS10; on EOS,
  AOS-S and IOS-XE only a server named by an IPv6 address or a host name),
  `set system radius-server`, `set system tacplus-server` and `set access
  radius-server` (Junos), `config user ldap` and `config user tacacs+`
  (FortiOS, where the section has a server), `<system><authserver>` of
  type `ldap` or `ldap-totp` (OPNsense), and `system login radius server`
  and `system login tacacs server` (VyOS).  Set the servers up on the
  target by hand, with their keys, which no row shows.  A server the
  output has gives no such row.  Not among them: `config user saml`, a
  log-in through a web page; a line that names no server (`tacacs-server
  key`); a server the source holds disabled, which has a row of its own;
  and the servers in a Junos `access profile` or `system accounting` and
  `management ldap` on EOS, whose rows are plain.  An LDAP server of
  IOS-XE or NX-OS is only counted among the lines the parser does not
  know.
* **`aaa group server radius: <group> (...)`**, **`aaa group server
  tacacs+: <group> (...)`** and, on AOS-S, **`aaa server-group radius:
  <group> (...)`** — a group with a server the output does not have: one
  of its own (`server-private`), one the config does not define, or any
  of TACACS+.  The row names the group and its servers, and counts those
  that go by an address.  A group whose servers are all in the output has
  the plain row `aaa group` alone.
* **`radius server: <name> (its address is not IPv4)`** and **`(it states
  no address)`** (IOS-XE) — a `radius server` stanza that is not
  translated for that reason.
* **`<path>: <what the value is not> -- the time zone is not
  translated`** (`system time-zone` on Junos and VyOS, `system
  timezone` on OPNsense, `system clock time-zone-name` on RouterOS,
  `system global timezone` on FortiOS, `clock timezone` on EOS,
  AOS-CX, OS10, IOS-XE, IOS XR and NX-OS, `time timezone` on AOS-S,
  `/native/clock/timezone` on IOS-XE over NETCONF) — a
  zone stated
  in a form that
  is not a name of the tz database: a Junos abbreviation (`PDT`) or an
  offset outside -14 to +12, a FortiOS index into its own table of
  zones (before FortiOS 7.4.2) that two published tables do not name
  one zone for, or in a config whose release is not 7.0.0 to 7.4.1,
  RouterOS `manual`, an OS10 offset that
  no name of the database is (`IST 5 30`, or past -12 to +14 hours),
  the same of IOS-XE (over NETCONF too, where the obsolete `offset`
  leaf is not read), IOS XR, NX-OS and AOS-S (an AOS-S offset in minutes
  that is no whole number of hours, `330`), an offset of theirs kept
  beside `clock summer-time` or `time daylight-time-rule` (summer
  time is a rule of its own there, and which zone keeps it is not
  read), or any other value.
  The row says what the value is not and never quotes it; the tree
  holds no zone, and the output states none.  Set the zone on the
  target by hand.  **`system clock time-zone-autodetect=yes: ...`**
  (RouterOS) — the router finds its zone from its public address at
  startup.  The zone the config names is translated, and the
  detection is not.
* **`routing-options static: <n> route(s) whose next hop is in
  another VRF (next-table <table>) ...`** and **`routing-options
  static: <n> reject or receive route(s) ...`** (Junos, in the
  global table and in a routing instance) — a route whose next hop
  is looked up in another table, and a route that answers with an
  ICMP error (`reject`) or goes to the Routing Engine (`receive`).
  The tree has a form for neither, and they are left out.  Write
  them on the target by hand; the job is `partial`.  A `discard` route
  is the tree's route that discards, and is translated.
* **`routing-options static: <n> next hop(s) at a preference the
  tree does not hold ...`** and **`routing-options static: <n>
  qualified next hop(s) with a metric of their own ...`** (Junos)
  — a next hop at a preference of 0, or of 255 and above (the tree
  holds a distance of 1 to 254, and 255 is a route a Cisco router
  does not install), and a `qualified-next-hop` that states a
  `metric` at the preference of another next hop of the route: the
  tree holds no such metric, and no Juniper page says whether it
  decides which of them is used.  Each is left out, and the job is
  `partial`, also where the route's other next hops are in the output:
  the row counts next hops, not routes.  Every other
  preference is read as the next hop's distance, so a floating
  route stays the backup on every target that holds static routes.
* **`routing-options static: <n> route(s) with no next hop that is an
  address (none stated, or a label-switched path alone, lsp-next-hop
  <name>) ...`** and **`routing-options static: <n> next hop(s) that are
  a label-switched path (lsp-next-hop <name>) of a route with another
  next hop ...`** (Junos) — a route no line gives a next hop, a route
  through a label-switched path (`lsp-next-hop`, `static-lsp-next-hop`,
  `p2mp-lsp-next-hop`, `spring-te-lsp-next-hop`), and such a path beside
  a next hop that is an address.  The tree holds a next hop by its
  address: the first kind of route is in no output, the second is in the
  output without that path, and the job is `partial` for both.
* **`routing-options rib: <n> static route(s) of a routing table
  other than inet.0 and inet6.0 ...`** (Junos) — a static route of
  a table the tree holds no route of (`inet.3`, `inet.2`, a table
  of another routing instance; in a routing instance, any table
  but its own `<instance>.inet.0` and `<instance>.inet6.0`).  It
  is in force on the device; read as a route of the main table, it
  would carry traffic the source does not, so it is left out, and the
  job is `partial`.
  Write it on the target by hand where the target has such a table.
* **`router static: <n> route(s) of a VRF other than 0 ...`**,
  **`router static: <n> blackhole route(s) (set blackhole enable)
  that name a gateway or a device as well ...`**, **`router static:
  <n> route(s) to an address object or an Internet service ...`**,
  **`router static: <n> route(s) whose gateway is learned from DHCP
  or PPP ...`**, **`router static: <n> route(s) with neither a
  gateway nor a device ...`** and **`router static: <n> route(s)
  whose destination is not read ...`** (FortiOS; `router static6`
  for IPv6) — a route of a VRF (`set vrf <id>`), a route that
  discards (`set blackhole enable`) and names a gateway or a device
  as well, a route whose destination is an object (`set dstaddr`,
  `set internet-service`), a route whose next hop is whatever DHCP
  or PPP gives its interface (`set dynamic-gateway enable`), an
  SD-WAN route (`set sdwan-zone`), and a `set dst` that is not a
  prefix.  The tree has a form for none of them, and they are left
  out: in the global table of the output a route of a VRF would
  carry traffic the source keeps apart.  Write them on the target by
  hand; the job is `partial`.  A blackhole route that names neither is
  the tree's route
  that discards, and is translated.  A route printed with no `set
  dst` is a default route, FortiOS's `show` leaving out a setting at
  its default.
* **`ip route: <n> route(s) that discard and answer with an ICMP
  error (reject) ...`**, **`ip route: <n> route(s) that state no
  next hop ...`** and **`ip route: <n> route line(s) not read ...`**
  (AOS-CX, `ipv6 route` alike) — a route whose next hop is `reject`
  (it discards what it matches and answers the sender with an ICMP
  error), a route whose next hop is a keyword of the rest of the
  line (`distance`, `vrf`, `tag`, ...), and a line that begins as a
  route does and that the parser does not read (a mask written as an
  address).  The tree has a form for none of them, and they are left
  out: each is in force on the switch, and the row says so.  Write
  them on the target by hand; the job is `partial`.  A route of
  `nullroute` is the tree's route that discards, and is translated.
* **`protocols static: <n> reject route(s) ...`**, **`protocols
  static: <n> route(s) through the gateway DHCP gives an interface
  ...`**, **`protocols static: <n> route(s) of a routing table
  other than the main one ...`**, **`protocols static: <n> route(s)
  that state no next hop ...`** and **`protocols static: <n>
  route(s) through SRv6 segments ...`** (VyOS) — a route that
  discards with an ICMP error to the sender (`reject`, "Emit an
  ICMP unreachable when matched", vyos-1x), a route whose gateway
  is what DHCP gives an interface (`dhcp-interface <name>`), a
  route of `protocols static table <id>`, a table only policy
  routing sends traffic to, a `route` or `route6` block with no next
  hop in it, and an IPv6 next hop steered over SRv6
  (`segments`).  The tree has a form for none of them, and they are
  left out.  The one discard the tree holds is the route that
  discards and answers nothing, which is what a `blackhole` route is
  read as.  Write them on the target by hand; the job is `partial`.
* **`<line> (a static route in a form this parser does not read; not
  translated)`** (AOS-S) — an `ip route` or `ipv6 route` line with
  `reject`, a `metric`, `tag-value` or `logging` option, or any other
  form the parser does not know.  The route is not in the output and
  the job is `partial`.
* **`<path>: static routes, which this parser does not read; not
  translated`** and **`<path>: static route settings, which this parser
  does not read; not translated`** (IOS-XE over NETCONF) — the document states static
  routes there: in the native `<ip><route>` or `<ipv6><route>`, or in a
  `<static-routes>` of OpenConfig or of the IETF's routing model.  This
  parser reads none of them, and the job is `partial`; the path is the
  place's tags, and a device that answers in several models has a row
  for each.  A container with no route in it has none.  What stands
  below the native `<ipv6><route>` is not established, so any value
  there has the second row, a mere setting too.  Use the CLI source where the routes are
  to be translated.
* **`<staticroutes><route>: a static route through a gateway with no
  address ...`**, **`<staticroutes><route>: a static route with no
  <network> or no <gateway> ...`**, **`<gateways><gateway_item>: a
  default gateway that an interface learns other than by DHCP ...`**,
  **`<gateways><gateway_item>: a gateway whose <gateway> is not an
  address ...`** and **`<gateways><gateway_item>: a gateway that may be
  the default one ...`** (OPNsense) — a route through a dynamic or a disabled
  gateway, or one the config does not have; a route that lacks one of
  its two halves; and a default route whose gateway PPPoE or the like
  gives, or that names none.  The tree holds no route but through an
  address, and the job is `partial`.  Write the route on the target by
  hand, or let its client learn it.  Where no gateway is marked as
  upstream and no static route states the default, OPNsense uses one all
  the same: the one with the lowest priority number, and of two level
  ones the later, is the default route of the output.  The last of the
  rows above is for a config where that depends on what an interface
  learns: one that learns its gateway other than by DHCP and is ahead,
  or a DHCP client that is behind, whose target would use the learned
  one.  A gateway marked as down (`<force_down>`) or on an interface that
  is off is no default route.  A gateway that is not the default
  and that no route goes through has a row and holds no job: nothing
  was routed by it.  Nor has the default gateway of a DHCP client a
  row: the client learns it on the target too.

Per-vendor detection patterns
([`netcanon/migration/_tier3_detection.py`](../netcanon/migration/_tier3_detection.py)):

| Source codec | Patterns matched (excerpt) |
|---|---|
| `cisco_iosxe_cli` / `arista_eos` / `aruba_aoss` (IOS-style CLI heuristic) | `ip access-list extended/standard <name>`, `ipv6 access-list <name>`, numbered `access-list N permit/deny`, `ip nat inside/outside/pool`, `class-map`, `policy-map`, `route-map <name>`, `crypto isakmp/ipsec/map/pki` (the whole line, cut after a word that names a secret), `zone-pair security` |
| `juniper_junos` (set form, and the hierarchical form as it is read: converted to set form first) | `set firewall [family X] filter <name>`, `set security {policies\|nat\|ike\|ipsec\|zones\|address-book\|flow\|screen\|alg\|utm\|application-tracking\|forwarding-options}`, `set policy-options {policy-statement\|prefix-list\|community} <name>`, `set class-of-service`; and the parser's row for every other statement no reader takes, at the top and in an applied group (§ B, "A statement's path") |
| `fortigate_cli` | `config firewall {policy\|policy6\|vip\|vip6\|central-snat-map\|address\|addrgrp\|service\|shaper}`, `config vpn {ipsec\|ssl}`, `config {webfilter\|antivirus\|ips\|dlp\|application}`, `config router {policy\|route-map}`; and the parser's row for every other block at the top that no reader takes (§ B, "A block's path") |
| `mikrotik_routeros` | `/ip firewall {filter\|nat\|mangle\|raw\|address-list}`, `/ipv6 firewall …`, `/queue`, `/ip ipsec`, `/routing {filter\|bgp\|ospf}`; and the parser's row for every other menu no handler reads (§ B, "A menu's path") |
| `vyos` (the curly-brace form, and the `set` form as it is read: converted to curly braces first) | A node by its place in the tree, whatever its indentation: at the top, `nat`, `nat66`, `firewall`, `policy` or `vpn`; under `protocols` -- at the top or in a VRF -- `bgp`, `ospf`, `ospfv3`, `rip` or `isis`.  The same word anywhere else is another node (`qos policy`, a `redistribute bgp` setting), and no section; and the parser's row for every other node in the top two levels that no reader takes (§ B, "A node's path") |
| `opnsense` | XML elements: `<filter>`, `<nat>`, `<ipsec>`, `<openvpn>`, `<wireguard>`, `<shaper>`, `<load_balancer>`, `<captiveportal>`, where the parser's walk does not meet them; and the parser's row for every other element at the top, under `<system>` and under `<OPNsense>` that no reader takes (§ B, "An element's path") |
| `cisco_iosxe` (NETCONF) | No pattern; the parser's row for every element no reader takes, above the OpenConfig interfaces, the native SNMP and the native time zone and below each interface (§ B, "An element's path") |

Detection is intentionally heuristic on stanza headers — not a
parse.  False positives are preferred to false negatives.  The
output is **notification-only**: it never feeds the renderer or any
transform.

### C. Render-time review comments

When a render path can't faithfully emit a piece of canonical
state, it emits a comment in the target's native syntax instead of
guessing or silently dropping.  Operators searching for `review:`
in rendered output find every such site.

* **Hash-portability policy**
  ([`netcanon/migration/_user_secrets.py`](../netcanon/migration/_user_secrets.py)).
  Every render path that emits a local user calls
  `is_migratable(hash, target_vendor)` first; on a miss, they emit a
  vendor-correct comment of the form:

      user "X" -- review: <alg> hash from source vendor cannot be
      re-used on <target>; the account is left out: add it on the
      device and set its password there

  (AOS-S writes its own lines, which name its own command.)

  Comment delimiter varies by vendor: Aruba AOS-S uses `;`, Cisco
  IOS-XE CLI / NX-OS / IOS-XR, Arista EOS and ArubaOS-CX use `!`,
  VyOS uses `/* … */`, Junos / FortiGate / MikroTik use `#`,
  OPNsense uses `<!-- … -->` (with `--` collapsed to `-` per XML
  1.0).  Per-target accepted-algorithm sets live in
  `_TARGET_ACCEPTS`.  A foreign hash NEVER falls
  back to plaintext (that would leak the hash literal as the password —
  a severe security bug).

  Caveats, each measured rather than asserted:

  1. The policy only binds secrets it can *recognise*.  Until the
     `_STRUCTURED_PREFIXES` table existed, a bare crypt string carrying
     no algorithm tag — the form VyOS stores natively — classified as
     `plaintext`, so the "never falls back" rule did not engage and the
     digest was emitted under the target's cleartext marker on 14 of 14
     VyOS records.  Bare crypt forms and vendor ciphertext blobs are now
     classified by prefix, and an unmodelled `$id$` shape fails closed.
     A Cisco type number the policy did not know took the same path:
     an IOS-XE `password 6 <ciphertext>` (AES under the source
     device's master key, which no config shows) was written as the
     account's password onto VyOS, FortiOS, RouterOS and AOS-S.  Cisco
     types 4 and 6 are refused on every target, IOS-XE included, and
     any other type number fails closed -- a typed password from
     another platform that begins with digits and a space with it.
  2. Until #461, **`aruba_aoscx`, `cisco_iosxr`, `cisco_nxos` and `vyos`
     emitted local users WITHOUT calling the gate**, so as targets they
     accepted any hash.  Measured on the corpus before that change: 61
     source secrets rendered behind NX-OS `password 0` and 61 behind IOS-XR
     `secret 0` — both cleartext markers — plus 116 VyOS and 93 AOS-CX
     values written into hash slots that could not authenticate.  All four
     now gate; a consumable secret is re-tagged into the target's native
     form (IOS-XR `secret 10` for SHA-512 crypt, a bare crypt string in
     VyOS `encrypted-password`) and genuine plaintext goes to the leaf that
     means plaintext.  NX-OS type 5 is now classified by its payload: NX-OS
     writes every crypt form under `password 5` and defaults to `$5$`, which
     had been mis-tagged MD5 crypt and passed the EOS / IOS-XE gates.
     `test_every_user_rendering_codec_refuses_an_unmodelled_secret` fails
     for any codec — current or future — that renders users without the
     gate.
  3. A tag names an algorithm only when it can be trusted.  `junos:` is a
     vendor envelope and OPNsense's `bcrypt:` is applied unconditionally, so
     since #462 both defer to the crypt(3) id inside the payload (`$9$`
     excepted, being both Juniper-reversible and Cisco type-9).  OPNsense
     accepts bcrypt and SHA-512 crypt.
  4. The account goes with its secret, on every target: the review line
     stands in place of the account, never inside it.  FortiOS, RouterOS
     and OPNsense used to write the account without its password, and a
     RouterOS user added with no password has a blank one.
  5. A password a human typed (`plaintext` to the policy: IOS-XE
     `password 0`, AOS-CX `password plaintext`, VyOS
     `plaintext-password`, a RouterOS `/user` line's `password=`) is
     an algorithm like any other, accepted only
     where the target has a line that takes a typed password and hashes
     it itself.  Junos and OPNsense have none (`encrypted-password` and
     `<password>` hold a hash; Junos's `plain-text-password` asks at a
     prompt), so there such an account is left out with a review line:

         # user "<name>" -- review: the source holds this password
         as typed, and Junos takes a password into its config only as
         a hash; the account is left out: add it on the device and set
         its password there

     They used to write the typed string as the hash.
  6. AOS-S holds ONE manager and ONE operator account, and a second
     `password manager` line re-points the one account; an operator
     password with no manager password gives manager access.  So an
     AOS-S output writes the first user of each role it can take, an
     operator only beside a manager, and no account with an empty
     password; each other user is a review line, whose advice never
     says to set a password that would replace the account written
     above it.  The job has a warning for each user left out for a
     reason of AOS-S's own, and `/local-users/user/privilege-level` is
     lossy on `aruba_aoss`.  It used to write a line for every user, so
     the switch kept the last of each role, and an operator account
     alone where every manager's secret was foreign.  A hashed account
     line (`sha1`, `sha256`) needs `include-credentials` on the switch,
     and `sha256` also `password non-plaintext-sha256`; both change how
     the switch keeps every credential, so neither is written, and one
     review line above the accounts (and one job warning) says what
     the switch needs.  As a source, the parser reads the last line
     of each role, as the switch does (an earlier one is a row of
     `dropped_tier3_sections`); the bare `password manager` marker a
     switch prints without `include-credentials`, as an account of
     the role's default name that holds no secret (a review line on
     every target, by item 7); and each `aaa authentication
     local-user` account, at the privilege level of its `Level-N`
     group and at 1 in any other group, which a row says.  It used
     to read the full `password <role> user-name` line only, and
     every one of them.  An `encrypted-password` line, which a switch
     prints once `encrypt-credentials` is on, is the role's account
     too: its ciphertext is written back onto AOS-S only, under a line
     that names the key it was encrypted under, and every other
     target writes a comment line in its place.  See
     [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md#local-users-one-manager-and-one-operator).
  7. No target writes an account that has no password.  A user the
     source gives none -- nothing, or a tag with nothing after it
     (`sha1:`, `5 `; `holds_no_secret`) -- is a review line in place
     of the account on every target, and the job has a warning for
     it:

         ! user "<name>" -- review: no password for this account was
         read from the source, and an account written for Arista EOS
         without one could log in with none; it is left out: add it
         on the device with a password, or as an account for remote
         (RADIUS or TACACS+) login

     What such an account may do is the target's: an IOS-XE
     `nopassword` account logs in with no password, an EOS one from
     the console, and a RouterOS user added with no password has a
     blank one.  IOS-XE and EOS wrote `nopassword` and the others an
     account with no password clause.  It holds between two configs
     of one platform too, since the tree does not say whether the
     source meant such an account or only printed none: an account
     that authenticates only through RADIUS or TACACS+ (a Junos
     `remote` template, a FortiOS remote administrator), an OPNsense
     `<user>` with no `<password>`, a VyOS user with no
     `authentication` and every user of a RouterOS export, which
     prints no passwords, are added on the device by hand.  An EOS
     or IOS-XE `nopassword` account is read as such an account (the
     IOS-XE parser used to read nothing of it, and the account was in
     no output and no job).  An EOS line that gives a user's SSH key
     (`username <name> ssh-key <key>`) is not an account: the tree
     holds no key, and the line is a `username` row (up to 0.7.7 it
     was read as an account with no password).

     An account whose login a remote server checks is a review line
     whatever its password
     ([`_logins.py`](../netcanon/migration/_logins.py)): a FortiOS
     admin with `set remote-auth enable` may hold a password, which is
     a backup for when the server cannot be reached, and a local
     account with it would let that password in every day.  The line
     says so, and never what the password is; onto a FortiGate the
     admin's own lines follow it as comments, for when its user group
     has been made.  Every codec declares
     `/local-users/user/remote-login` `unsupported`.

     An account may also be let in from some networks only (a FortiOS
     admin's `trusthost` lines, a RouterOS user's `address=`).  A
     FortiGate is given all of them, and RouterOS a list of one, which
     is what it has room for: an account with more is a `review:` line
     there.  No other codec writes such a limit.  The
     job has a warning for each account whose limit is not in the
     output, with how many networks the source names, and is `partial`:
     an account left out under a review line too, since whoever adds it
     by hand has to be told.  The path `/local-users/user/allowed-from`
     is `unsupported` on those codecs, and
     `/local-users/user/allowed-from/more-than-one` on RouterOS as well.
  8. A role is a name that a device looks up among the roles it
     has (EOS, NX-OS and OS10 `role`, AOS-CX and IOS XR `group`,
     Junos `class`, FortiOS `accprofile`), so it crosses only
     between two codecs of one platform
     ([`_roles.py`](../netcanon/migration/_roles.py)): the source's
     role is written where the tree's `source_vendor` is the
     target's `vendor_id`, IOS-XE NETCONF and CLI being one
     platform.  Onto any other platform the target chooses one of
     its built-in roles from the privilege level, 15 being an
     administrator: EOS and NX-OS `network-admin` or
     `network-operator`, OS10 `sysadmin` or `netoperator`, AOS-CX
     `administrators` or `operators`, IOS XR `root-lr` or
     `operator`, Junos `super-user` or `read-only`.  AOS-S, IOS-XE,
     RouterOS and OPNsense choose from the privilege level whatever
     the source, their own included.  A level from 2 to 14 is below
     an administrator like level 1: it gives an account no right to
     change anything by itself, and what a config moves to it
     (IOS-XE `privilege exec level 5 ...`) is a section the job
     lists as not translated.  EOS and IOS-XE are written the
     number; every other target declares it at
     `/local-users/user/privilege-level/from-2-to-14`.  The one such
     level that is a role is RouterOS's: a user of the group `write`
     is read at 10, stays in `write` on RouterOS, and is given
     `operator` on Junos.
     VyOS has no role below an administrator (every login user has
     full configuration access and sudo), and FortiOS documents no
     built-in admin profile below `super_admin`, so there an
     account below 15 is left out, with a warning in the job and a
     review line in its place:

         # user "<name>" -- review: the source gives this account
         privilege level 1, below an administrator, and FortiOS
         documents no built-in admin profile below super_admin
         (prof_admin can change the configuration); it is left
         out: add it on the device with the rights it should have

     An account of a FortiGate keeps the profile it names.
     Level 15 crosses only with every right behind it.  Onto
     another platform an account at 15 whose role does not hold
     every right on its own (OS10 `secadmin`, EOS `privilege 15
     role network-operator`, a role the config defines) is written
     at level 1, and a row counts such accounts; the roles that do
     are the table `FULL_RIGHTS_ROLES` of `_roles.py`.  What limits
     an account and is no role is read by the parser: VyOS `level
     operator` and `operator group`, a RouterOS group the config
     takes a right from, OPNsense "Deny config write" and an AOS-S
     group with a rule are level 1, and an IOS-XE account with an
     `autocommand`, `view`, `access-class`, `one-time` or `aaa
     attribute list` line and a FortiOS administrator with
     `guest-auth` are left out, with a row.
     The parsers record the role their config names, or none: IOS-XE
     CLI, VyOS and OPNsense record none (IOS-XE, RouterOS, OPNsense
     and VyOS used to make one up from the privilege level).
     Seven renderers used to write the source's role as it stood,
     whatever platform it came from, and a role another platform
     names is one the target does not ship, or ships with rights
     of its own.  `/local-users/user/role` is lossy on every public
     codec that writes local users (IOS-XE NETCONF writes none).
  9. A Cisco type number says how the device stored a secret; the crypt
     id at the head of the payload says what the hash is. A type 5
     secret that holds an MD5 crypt (`$1$`) and a type 10 one that holds
     a SHA-512 crypt (`$6$`) are read as `md5crypt` and `sha512`, so the
     account is written wherever the target takes that crypt: OS10 now
     writes both, and EOS, Junos and OPNsense a type 10 (up to 0.8.2
     each was left out with a review line). A target that takes neither
     still leaves the account out, and its review line names the crypt
     (`md5crypt hash from source vendor ...`) where it named the type
     number (`5 hash`, `10 hash`). An EOS `secret 5` is held under a tag
     of its own and is not read this way: onto OS10 it is still left
     out. An MD5 crypt is a weak hash: for each account an output
     carries one for, from any source, the job has a warning that names
     the account (never the hash) and says to set a new password on the
     device. The warning is read from the rendered text, so an account
     left out is not said to be carried, and it does not make the job
     `partial`: the account is written as the source holds it.

* **SNMPv3 USM key portability**
  ([`vyos/render.py`](../netcanon/migration/codecs/vyos/render.py)).  A v3 auth
  or privacy key is localised against the agent's engine ID, so it does not
  port between devices even when both sides model USM.  Since #463 the vyos
  render emits a key only when it produced it (`source_vendor == "vyos"`);
  any other key is refused and the whole `user` entry is skipped, with a
  `review:` comment naming it.  Other targets still carried foreign USM
  keys verbatim then; their pair expectations declared that loss.
  ⚠️ That sentence once went on "the target accepts no plaintext USM
  form", which was wrong: VyOS takes a passphrase as `plaintext-password`
  and derives its own key from it on commit
  ([VyOS, SNMP](https://docs.vyos.io/en/latest/configuration/service/snmp.html)).
  Since 2026-12 a passphrase from any source is written there, and only
  a key another device localised or encrypted is refused.

  Since #464 the policy is shared
  ([`_usm_keys.py`](../netcanon/migration/_usm_keys.py)) and NX-OS uses it too.
  NX-OS differs from VyOS in having a portable form: a passphrase renders
  without `localizedkey` and the agent localises it on commit, so passphrase
  sources migrate correctly rather than being refused.  The kind is inferred
  from the source codec's grammar, never from the value's shape.  Three
  grammars mark the kind on the line itself (NX-OS `localizedkey`, AOS-CX
  `ciphertext`/`plaintext`, Junos `authentication-key` vs
  `authentication-password`) and their parsers now RECORD which marker they
  read, onto `CanonicalSNMPv3User.auth_kind` / `priv_kind`; a line carrying no
  marker falls back to the per-codec default.  That is still kind-from-grammar,
  at per-line rather than per-codec resolution — it is not licence to read the
  value, and three committed NX-OS captures prove why: they carry
  `localizedkey` over a value sanitisation left word-like, so the marker
  survived where the shape did not.  Recording it also fixed a SAME-VENDOR
  corruption: NX-OS had been re-emitting a passphrase line with `localizedkey`
  appended, telling the agent a passphrase was already localised against its
  own engine ID.

  Since #465 `arista_eos` and `juniper_junos` are gated too, and they show the
  two shapes this defect takes.  EOS's slot takes a PASSPHRASE and derives the
  key from it, so handing it a digest re-derives a key from a key; Junos's
  `authentication-key` holds a value Junos already processed, so handing it a
  passphrase stores the passphrase as a key.  Junos carries a portable key
  through `authentication-password` (a different LEAF, where NX-OS used the
  same leaf without a keyword) and the parser was taught to read that leaf in
  the same change — a leaf the render emits but the parser ignores is a silent
  loss.  A Junos refusal drops the user's VACM `security-to-group` binding as
  well, since a security-name with no usable key is a half-configured account.

  Since #466 `aruba_aoscx` gates too, and it is the NX-OS shape in a different
  grammar: `auth-pass ciphertext <blob>` claims the value is encrypted under
  this device's key, so a foreign key is refused and a portable passphrase
  renders through `auth-pass plaintext` for the switch to encrypt.  Its parser
  already accepted both keywords, so that recovery needed no parse change —
  and the parser now also RECORDS which keyword it saw, so an AOS-CX *source*
  whose key really is a passphrase migrates instead of failing closed.  Each
  token carries its own keyword, so auth and priv are resolved independently.

  Since #467 `aruba_aoss` gates too, in the Arista shape: its `snmpv3 user`
  slot takes a passphrase and derives the key, so a foreign key is refused and
  passphrase sources are untouched.  A refused AOS-S user also loses its
  `snmpv3 group … user …` binding, which would otherwise name a user that was
  never created.

  Since #468 the series is complete: `cisco_iosxe_cli` and
  `mikrotik_routeros` gate in the Arista shape, and `fortigate_cli` in the
  AOS-CX shape — `set auth-pwd ENC <v>` claims FortiOS encryption, so a
  foreign key is refused and a portable passphrase is emitted WITHOUT the
  prefix for FortiOS to encrypt on save.  **All nine codecs that render
  SNMPv3 USM users now gate.**  FortiGate was missing from the earlier
  "remaining targets" lists in #464-#467; it renders v3 users and was never
  gated, so it is included here.

  Two parsers stamp a FAMILY name rather than the codec name
  (`fortigate_cli` → `fortigate`, `cisco_iosxe_cli` → `cisco_iosxe`).
  `_usm_keys._VENDOR_ALIASES` treats those as same-vendor, without which a
  FortiGate re-render of its own config would refuse its own key — FortiOS
  values classify `encrypted`, which no target accepts from a foreign source.

* **RADIUS shared-secret portability**
  ([`_radius_secrets.py`](../netcanon/migration/_radius_secrets.py)).  A
  shared secret written as typed (`key <secret>`, `key 0 <secret>`,
  FortiOS `set secret <secret>`, OPNsense `<radius_secret>`, RouterOS
  `secret=`) migrates to every target.  A secret the source stored in a
  form of its own -- IOS-XE `key 7` / `key 6`, EOS `key 7`, AOS-S
  `encrypted-key`, FortiOS `set secret ENC` -- is written back as it was
  onto its own platform only.  Onto any other target the server is kept
  with no key, beside a review line in the target's comment syntax:

      ; radius-server host 192.0.2.10 -- review: the source device stored this shared secret in its own encoded form (Cisco IOS-XE type 7), which is not carried to Aruba AOS-S; re-enter the secret manually

  The secret is not decoded (Cisco type 7 could be, and is not), and the
  job is `partial`: a credential the target cannot carry holds the job,
  and the review line says which.

* **Aruba AOS-S DHCP pool review lines**
  ([`aruba_aoss/dhcp_pools.py`](../netcanon/migration/codecs/aruba_aoss/dhcp_pools.py)).
  A pool is written as a `dhcp-server pool` stanza, and what AOS-S
  cannot be given as the tree has it is a `; review:` line in it (or
  in place of it, for a pool the switch would discard) and a warning
  of the job.  A pool no VLAN of the output serves:

      ; review: the source serves this pool on port1.10; AOS-S serves a pool on a VLAN whose stanza states dhcp-server and holds an address of its network, and this output has no VLAN stanza for port1.10: it serves only clients a DHCP relay forwards to it

* **Aruba AOS-S OOBM IPv6**.  AOS-S has documented `oobm` IPv4
  syntax but unverified IPv6 syntax; the renderer emits the IPv6
  address as a comment-form review line rather than guessing.  A
  DHCPv6 client is written there, as a 2930M prints it.

* **A management port that is shut down, on AOS-S.**  `oobm` is written
  with the port's addresses and is in service: no line that shuts it was
  found in what was read of AOS-S.  A review line in the stanza says so,
  and the job is `partial`.

* **A credential that would not be one value**
  ([`_one_value.py`](../netcanon/migration/_one_value.py)).  A local
  user's name, password or role, an SNMP community, an SNMPv3 user's
  name, group or keys, and a VRRP/HSRP key that holds white space or a
  `"` is not written where the target reads one word (IOS-XE CLI,
  NX-OS, EOS, AOS-CX, OS10, IOS XR, and a VyOS user or community name)
  or where it quotes with no escape (AOS-S, for a `"`), and is never
  altered to fit.  The record is left out with a line of the form:

      username <name> -- review: a value of it holds white space or a
      quote, which <target> does not read as one value; it is left out,
      re-create it on the device

  A local user and an SNMPv3 user go whole; a community goes alone,
  and so does every trap host it would be sent to; a VRRP/HSRP key
  goes alone and the group stays.  The line never holds the secret.  A RADIUS
  key goes alone and its server stays.  IOS-XE takes the key to the end
  of its line (Cisco's command reference), so a key with spaces inside
  it is written as it stands there, and one that begins or ends with
  white space, or holds white space other than the space, is left out.

* **A name, an address or a line of text that would not be one
  value** (`one_value_tree`, same module).  The same test for what is
  not a secret, made once on the tree before any line is written:

  - a host name, VLAN name, VRF name or a route's name that holds white
    space or a `"` where the target reads one word (IOS-XE CLI, NX-OS,
    EOS, AOS-CX, OS10, IOS XR, VyOS) is written with `_` for each run
    of white space and `'` for each `"`, at every place it goes -- a
    renamed VRF takes its interfaces and routes with it, with a number
    after it where another VRF has that name.  AOS-CX writes a VLAN's
    name whole: the switch reads it to the end of the line;
  - an address -- the domain, an NTP, syslog or DNS server, a route's
    gateway, a DHCP pool's domain, gateway or DNS servers -- that holds
    white space or a `"` is left out on every line target, and a route
    whose gateway is left out goes whole;
  - a description or the SNMP location or contact is written to the
    end of the line where the vendor says that place reads it so; OS10
    quotes a description that holds white space; AOS-S, OS10 and VyOS,
    which quote with no escape, write a `"` as `'`; and a place no
    vendor page says reads the whole line (the NX-OS SNMP contact, the
    EOS SNMP location, an IOS XR VRF description) is written as it
    stands.

  Each is said in a line at the top of the output, of the form:

      the name of VLAN 10 -- review: it holds white space or a quote,
      which <target> does not read as one word; each run of white space
      is written _ and each double quote '

  The line names the place and never holds the value.  RouterOS is not
  yet under this rule.

* **MikroTik tunnel placeholders**.  When a tunnel's tree states
  no destination RouterOS can hold (none, an IPv6 address or a host
  name), the renderer writes `remote-address=0.0.0.0` and, where the
  tunnel has no description, `comment="review: tunnel endpoint
  placeholder -- set local-address/remote-address"`.

* **Junos `apply-groups` round-trip**.  Group bodies are emitted
  verbatim before their `apply-groups` reference so the operator
  can audit; cross-vendor renderers do not include them.  A routed
  unit that goes by its VLAN's number has that number in the group's
  lines as well.

* **A time zone IOS-XE, NX-OS or AOS-S takes no name for**
  ([`netcanon/migration/_time_zones.py`](../netcanon/migration/_time_zones.py)).
  IOS-XE, NX-OS and AOS-S state a zone as an offset from UTC and
  summer time as a rule of its own, and take no name of the tz
  database.  UTC and a zone that is one offset all year
  (`Etc/GMT+5`) are written as `clock timezone` (on AOS-S, `time
  timezone` in minutes); any other zone is written as

      ! clock timezone -- review: the zone Europe/Berlin is not
      written: IOS-XE takes an offset from UTC and a summer-time rule,
      not a name, and no rule is derived from the name here

  (on one line; on AOS-S it begins `; time timezone -- review:` and
  says that AOS-S takes an offset in minutes and a daylight-time
  rule), and the job is `partial`: set the offset and the
  summer-time rule on the device by hand.

* **Foreign port names** (Cisco IOS-XE CLI render path).  When the
  port-rename mesh hands a foreign port name to a target whose
  `classify_port_name` can't place it, the renderer emits
  `! interface <name> -- review: foreign port` rather than
  emitting an interface stanza for an unknown chassis position.

* **A static address and a DHCP client on one interface**
  (`client_beside_an_address` in
  [`netcanon/migration/codecs/_helpers.py`](../netcanon/migration/codecs/_helpers.py)).
  An interface of the source can have both (RouterOS keeps the two
  apart).  EOS, IOS-XE CLI, NX-OS, OS10, AOS-S, FortiOS, Junos,
  OPNsense and VyOS are written one of them: the static address, with
  a line beside it of the form

      review: the source takes an address for this interface from a
      DHCP server as well as the static one written here; `ip address
      dhcp` is not written beside it -- choose one

  (on one line, with the target's own form for a client), and the job
  is `partial`.  AOS-CX has its own line on the management port.
  RouterOS is written both, and so are EOS, IOS-XE CLI and VyOS from a
  config of their own platform.  Up to 0.8.2 FortiOS, Junos and
  OPNsense left the client out with no word, and EOS, IOS-XE CLI and
  VyOS wrote both lines from any source.  A DHCPv6 client beside a
  static IPv6 address is said the same way onto FortiOS, Junos,
  OPNsense and VyOS, and one that makes its address from a router's
  advertisements onto Junos and OPNsense; the other two are written
  both.

* **A VRF's route targets onto EOS, from a config with no VXLAN**
  (`_route_target_lines` in
  [`netcanon/migration/codecs/arista_eos/render.py`](../netcanon/migration/codecs/arista_eos/render.py)).
  EOS keeps a VRF's targets by address family, which the tree does not
  hold.  They are written `evpn`, and where no VLAN and no VRF of the
  config has a VNI the block begins with

      ! review: vrf CUST: the source has no VXLAN, so the route targets
      below may be those of an MPLS VPN; EOS keeps them by address
      family, and takes `route-target import vpn-ipv4 <rt>` for one of
      IPv4

  (on one line), and the job is `partial`.

* **A bond whose peer needs no aggregate**
  ([`netcanon/migration/_bonds.py`](../netcanon/migration/_bonds.py)).
  A RouterOS `active-backup`, `balance-tlb` or `balance-alb` bond, a
  VyOS `active-backup`, `transmit-load-balance` or
  `adaptive-load-balance` bond, an OPNsense `failover` lagg and a
  FortiOS redundant interface need no aggregate of the switch ports
  they face: `active-backup`, `failover` and a redundant interface
  send through one port at a time, and the others balance what they
  send without the switch's help.  A switch has no such bond.  Onto
  EOS, IOS-XE CLI, NX-OS, OS10, AOS-CX, AOS-S and Junos it is written
  as a static aggregate (`mode on`, a `trunk`, no LACP), with a line
  beside it of the form

      review: <LAG> is a bond in the source that needs no aggregate of
      its peer ports (active-backup or the like); this platform has no
      such bond, and it is written as a static aggregate, which its
      peer must be configured as

  and the job warns of it, wherever the members are written into the
  aggregate.  (Onto EOS and OS10 the members of a LAG whose name
  no entry has given their form are written into none, in a job
  that is `partial` for the name, and the job does not say they are
  an aggregate.)  IOS XR, which writes no review line, says
  it in the job's warnings alone.  Onto RouterOS, VyOS, OPNsense and
  FortiOS it is written as their own (`mode=active-backup`, `mode
  active-backup`, `failover`, `set type redundant`), and a static
  aggregate as theirs (`mode=balance-xor`, `mode xor-hash`,
  `loadbalance`, `set lacp-mode static`).

* **A VLAN's address onto IOS XR**
  ([`netcanon/migration/codecs/cisco_iosxr/render.py`](../netcanon/migration/codecs/cisco_iosxr/render.py)).
  IOS XR has no VLAN interface: it routes a VLAN on a `BVI`, which
  belongs to a bridge domain with the VLAN's ports, and the codec
  makes neither.  For each VLAN whose address no interface of the
  output has, the output has a line of the form

      ! review: vlan 10: 192.0.2.1/24 is on no interface of this
      output: IOS XR routes a VLAN on a BVI, in a bridge domain with
      the VLAN's ports, and neither is made here; add both by hand

  (on one line), and the job is `partial`.  An entry of
  `port_rename_map` that drops the VLAN's interface (`{"Vlan10":
  null}`) takes the address with it, and the line.

  A VLAN's record holds no IPv6 address and no VRF, and nothing of a
  Junos `irb` unit that states more than an address.  Such an interface
  is said in a comment line at the end of the output, with its
  addresses, its VLAN (by both numbers where a map moved it) and its
  VRF.  VyOS has the same line for such an interface, and none for an
  address on a VLAN's record alone: its report lists that path as
  unsupported.  ⚠️ Up to 0.8.2 there was no line of either kind.

* **A layer-2 routing instance written as a VRF**
  ([`netcanon/migration/codecs/_helpers.py`](../netcanon/migration/codecs/_helpers.py),
  `written_as_a_vrf_said`).  An EVPN MAC-VRF (EOS `router bgp` /
  `vlan`, Junos `instance-type mac-vrf`) or a Junos virtual switch is
  not a routing table of its own.  IOS-XE CLI, IOS XR, NX-OS, OS10,
  VyOS, EOS (a virtual switch) and AOS-CX write it as a VRF, which the
  source does not have; before the VRF the output has a line of the
  form

      ! review: the source's routing instance VLAN10 is of type
      mac-vrf, not a VRF: it is written here as a VRF, which the
      source does not have, with its rd and route-targets, which are
      an EVPN instance's and import routes into a VRF that no VRF of
      the source did

  (on one line; the last clause only where the output gives the VRF
  the instance's RD or route-targets, as IOS-XE CLI, IOS XR, NX-OS
  and EOS do), and the job is `partial`.  AOS-CX leaves the RD and
  route-targets out and says that instead.  ⚠️ Up to 0.8.2 no line
  said so on the first five.  EOS writes a MAC-VRF as a VRF only where
  a port with an address is in it, without its RD and route-targets.
  Of a MAC-VRF no VLAN of the config is called after, EOS has no place
  for the three, and its matrix says so
  (`/routing-instances/instance/mac-vrf-of-no-vlan`, unsupported).  The
  other platforms declare the path as well: lossy where the MAC-VRF is
  written as a VRF, unsupported where no VRF is written.

  The ports of such an instance are switched, so none gets the line
  that puts a port in a VRF
  ([`_layer_two_ports.py`](../netcanon/migration/codecs/_layer_two_ports.py)).
  A line at the head of the output names them:

      ! routing instance R -- review: Ethernet5 is in it on the source;
      it is of type mac-vrf, not a VRF, and a line that puts a port in a
      VRF would be wrong for it: none is written

  (on one line), and the job is `partial`.  A port of the instance that
  has an address, or a client that is given one, keeps the VRF: without
  it the address would be in the global table.  ⚠️ Up to 0.9.0 each
  port had the VRF line beside its access VLAN; on EOS the output did
  not have that VRF, and the job could be `completed`.

  A VRF that a port or a static route of the source names and no line of
  it declares (a part of a config, the management VRF of a Dell OS10
  route) is declared by name in the output of every target that states a
  port's VRF on the port, and as an instance on Junos.  ⚠️ Up to 0.9.0
  only IOS-XE CLI and Junos did so.  Its route distinguisher, its route
  targets and its description are not known, so compare it with the
  source device.  A config onto its own platform gains no such line.

### C1. A value of several lines (a job warning)

No target is given a value of more than one line, whatever the field.
A description, a name or any other text value that holds a line break
-- which the OPNsense and IOS-XE NETCONF parsers keep from an
element's text, and the FortiOS parser from a value printed between
quotes over several lines -- is written on one line, each run of
breaks (any character `str.splitlines` ends a line at) as one space,
and the job says where, one warning a value:

    interfaces[em0].description held a line break: it is written on
    one line, each break as a space, because no target is given a
    value of more than one line

Written as it stood, the text after the break was a line of its own in
the output, and so a command on the target.  The job's status is not
changed: the value's words are all there.  What is lost is the layout,
on the targets that could have held it too (an XML target, FortiOS
between its quotes).  A caller that renders a tree without the
pipeline is refused (`RenderError`), naming the field.  A secret is
not mended (C3).

### C2. A control character in a value (a job warning)

Nor is any target given a control character: every character Unicode
calls one, but a tab and the line breaks (an escape, a backspace, a
bell, a C1 control such as U+009B), and every bidirectional control
(a right-to-left override, an isolate, a directional mark), which
makes an editor or a terminal reorder what follows it.  A terminal acts on one rather
than showing it -- `ESC [1A ESC [2K` erases the line above -- so an
output that held one could show less than it holds.  Each run is
written as one space, and the job says where:

    interfaces[Port-channel1].description held a control character:
    each run of them is written as a space, because no target is given
    a character a terminal acts on rather than shows

The job's status is not changed.  A secret is not mended (C3).  The
other format characters (a zero-width space, a joiner) are part of
text in several scripts and are written as they stand.

### C3. A secret that held a line break or a control character (`partial`)

A secret is mended neither way: with a space in its place, or with
the character taken out, it is another secret -- and a target that
writes a secret with white space between quotes (an SNMP community on
AOS-S, FortiOS, Junos, RouterOS and OPNsense) would write it.  So an
SNMP community, an SNMPv3 passphrase, a local user's password, a
RADIUS key or an FHRP authentication that holds a line break or a
control character is left out with what it composes:

* a community -- with every trap host that would carry it: a host
  that names it, or names none while it is the first;
* the community a trap host is sent that is none of the device's --
  with the host;
* a local user or an SNMPv3 user whole;
* a RADIUS key or an FHRP authentication alone -- the server and the
  group are kept.

The job says each place, never the value, and is `partial`:

    snmp.communities[0] held a line break or a control character:
    with a space in its place it would be another secret, so it is
    left out, with every trap host that would carry it; re-create
    them on the device

### D. Validation severity (`ok` / `warn` / `block`)

Every `MigrationJob` carries a validation severity computed from the
target's capability matrix vs. the canonical tree's actually-populated
fields.  The migrate page reflects this in the status banner and
`POST /api/v1/migration/plan` returns it on `job.validation`:

* `ok` — every populated canonical leaf maps to a `supported` xpath
  on the target.
* `warn` — at least one leaf hits a `lossy` xpath; render proceeds.
* `block` — at least one leaf hits an `unsupported` xpath; the job's
  status flips to `partial` (rendered output exists but should be
  reviewed before deploy).

Job status reaches `failed` only when a stage actually raises;
validation alone never fails the job.

A job can be `partial` with a clean validation report: for its port
names.  Section D1 says when, for a request that declares no devices;
section G, for one that declares both.

It can also be `partial` for what the target leaves out, or writes
otherwise than the source states it, for a reason of its own: a
local user that holds no password, one whose login a remote server
checks, an account past the one AOS-S
has for its role, a DHCP pool the target can be given no range for,
a VLAN interface AOS-S cannot place.  The validation report is made
from the tree before the renderer decides, so it does not list
these.  Each is a warning of the job, and the job's `error` says
"The target left out N record(s)".  So is a credential the target
cannot carry: a local user whose password it does not take, an
SNMPv3 user whose key belongs to the source device, a RADIUS secret
it cannot re-use (the server is written, without its secret).  So
is a value the target does not read as one value -- one that holds
white space or a quote, in a place the target reads a word at a time
or quotes with no escape: a record left out for it, or a name or text
written otherwise (`_` for white space, `'` for a `"`).  Its warning
restates the review line (`Review: <place> -- <why>.`).  So is every
other line the target writes under `review:` for what it leaves out
or writes otherwise -- a VLAN FortiOS can give no parent, a VRRP group
of a protocol the target does not run, a trunk of every VLAN on OS10:
its warning restates it the same way.  A line under `review:` that
writes what the source holds -- asking for a check on the device, or
saying what its own form refuses when the record is edited there --
does not hold the job: the output has the value the source had.

### D1. Port names that are not settled (`fused_ports` / `unresolved_ports` / `untranslated_ports` / `untagged_units` / `unbound_ports` / `unshown_entries`)

A warning is not a status.  Unless you declare both devices (section
G), every port name is translated by the shape of the name, and
four things that translation can do to a name are a loss the
capability matrix has no path for:

* **Two source names end on one name of the output**, so the config
  of two interfaces is written as one.  Aruba AOS-S `1/1` and the
  uplink-module port `1/A1` are both `Ethernet1` on EOS; VyOS `eth0`
  and `eth1` are both `port1` on FortiOS, which numbers from 1; Junos
  `ae0` and `ae1` are both `Port-channel1` on IOS-XE.
  Any two names count — a LAG or a loopback as much as a port —
  and they are compared as each platform tells interfaces apart
  (`Trk1` and `trk1` are one port on AOS-S; `DMZ` and `dmz` are two
  interfaces on FortiOS).
* **A name is dropped** because the target has no name for it.  A
  hardware port — a management port onto a platform with no form
  for one, a breakout lane, a port whose shape the target's names
  cannot take — and a logical name just the same: a loopback or a
  tunnel the target has no form for, a FortiGate hardware switch
  (`internal`) that holds the LAN address, a RouterOS bridge or an
  IOS-XE `VirtualPortGroup` (an interface only its own platform
  has).  What was configured on it is not in the output.  What
  referred to it went with it — a static route out of it, a DHCP
  pool on it, a VRRP track entry, a VXLAN source, its place in a
  LAG — and a warning line says each.  A sub-interface that went
  with its port is listed with it.
* **A name is left as the source config has it**, because the
  translator could not read it as any kind of port (`could not
  classify port name ...; left verbatim`).  Whatever the output has
  of it is under a name of the source vendor: an IOS
  `GigabitEthernet1` (the one-number ports of a virtual router) in a
  Junos config, an OPNsense `igc0`, a RouterOS interface an operator
  named, the `VlanN` interface an AOS-S VLAN's address is carried
  on where the target calls that interface something else.  Nobody
  chose that name for the target.  A name the translator left that
  is no foreign name on the target is not listed — see "What is
  not counted" below.
* **A sub-interface goes with its port with no 802.1Q tag** (`...
  went with its port to 'Ethernet1.54' with no 802.1Q tag ...`):
  none was read for it from the source config, so the output has an
  interface of that name with no VLAN, and there is no tag for the
  validation details to list.  Only across vendors: between two
  configs of one codec the unit is as the source has it.

Such a job is `partial`, not `completed`.  `job.error` says "Port
names are not settled: ..." — after the sentence it already had,
if the validation report made it `partial` as well — and the names
are on the job as data:

* **`fused_ports`** — each shared name of the output, with the
  source names that ended on it: two names the run wrote that the
  target compares as one, or two names it reads as one interface
  (a Junos `unit 0` beside its port), found by reading the output
  back with the target's parser where the two hold an address;
* **`unresolved_ports`** — the names that were dropped and that no
  entry of your `port_rename_map` names (`source_ports` says which
  of them are hardware ports);
* **`untranslated_ports`** — the names left as the source has them
  that are a foreign name on the target and that no entry names:
  names the config configures something under, and names it only
  refers to — a route out of an interface it has no stanza for, a
  DHCP pool's interface, a tracked interface, a VXLAN source.  (Up to
  0.8.2 a name it only refers to was listed nowhere, and the job
  could say `completed`.  A route to `Null0` is not one: it is the
  route that discards, which each target writes in its own form,
  `blackhole` on RouterOS.)
* **`untagged_units`** — each sub-interface sent with its port with
  no tag that no entry names, with the name it has in the output.
* **`unbound_ports`** — RouterOS targets only: each port the output
  does not find by its hardware, with the name it has there.
  RouterOS finds a port by the name its device gives it, so a port
  written under a name that reads as a bridge, a LAG or a VLAN
  interface (no Ethernet line), or under one no device gives a port
  with no factory name recorded for it (`set [ find name=WAN ]`, or
  the `qsfpplus48` the translator makes of Junos `et-0/0/48`), is a
  port no device has.  Read from the output with RouterOS's own
  parser.
* **`unshown_entries`** — each entry of yours the output does not
  show, with what it has instead.  Read back with the target's own
  parser, an interface an entry dropped still carries an address
  only it held in the source, or one an entry renamed is under its
  old name as well, or under another.  AOS-S is such a target: it
  writes a VLAN's address in the `vlan` stanza, by the VLAN's id,
  so `{"Vlan10": "users"}` changes nothing there.  Found by the
  addresses, so an interface with no address of its own is not
  followed.  A VLAN interface is listed for two more reasons, each
  for a name that leaves its VLAN with no interface: the name is
  none the target has for an interface (`users` on EOS, where the
  interface of VLAN 10 is `Vlan10`), or it is the interface of
  another VLAN and the job has no such VLAN (`Vlan30`).  With
  devices declared or none.

**What an entry for a VLAN interface does.**  The interface of a VLAN
has the name you give it, once, with its addresses:

* onto RouterOS, FortiOS and OPNsense, where such a name is yours to
  choose, it is still the interface of its VLAN, whatever the name
  (`{"Vlan10": "users"}` is `add interface=bridge1 name=users
  vlan-id=10`; `vlan30` is a name too, and not VLAN 30);
* onto a port, a loopback or a LAG, the addresses are there, and a
  warning says the VLAN has no interface in the output.  A
  sub-interface (`Ethernet5.10`) gets the VLAN's id as its 802.1Q
  tag, and a warning says so;
* onto the interface of another VLAN, the addresses are on that
  VLAN's.  Two entries can swap two interfaces.  To give the VLAN
  another id, renumber it instead (`vlan_rename_map`, the VLANs
  pane);
* `null` takes its addresses off the VLAN, and the VLAN stays.

**What a VLAN map does to the VLAN's interface.**  An entry of
`vlan_rename_map` moves the VLAN and its interface together, and what
names the interface (a static route, a DHCP pool, a VTEP's source)
goes along:

* `{10: 30}` gives the interface the name the target has for VLAN 30's
  (`Vlan30`, `irb.30`, `vlan0.30`).  One with a name of its own keeps
  it, with the new id as its tag; so does one whose new name another
  interface has, with a warning;
* all entries are one change: two VLANs that swap ids swap their
  interfaces, and a chain (`{10: 20, 20: 30}`) moves each once;
* two VLANs made one (`{10: 20}`) have one interface.  VLAN 20's
  addresses, settings and name stand, VLAN 10's addresses are
  secondary ones, and a warning names what is not carried over.  The
  job is `partial` where that is a VRRP group, an address from DHCP or
  one beside it, or whether the interface is shut down.  OPNsense takes
  one address an interface: the second is a loss the job lists;
* where the two interfaces are in different VRFs, or one is in none,
  they are not joined: that would put a network of one routing table in
  the other.  VLAN 10's interface is left out with its addresses, and
  the routes and DHCP pools that name it.  Its ports are in VLAN 20 all
  the same, so they have lost their gateway; a row says so and names
  both VRFs, and the job is `partial`.  A static route by a next hop on
  that network is not removed, and a warning names it;
* a routed sub-interface keeps its name, and its tag is renumbered.
  Two that end on one tag of one port are one sub-interface, on every
  target, by the rules above; on two ports they are two;
* onto VyOS, whose `vif` has no tag but its number, the number goes
  with the tag: with `{20: 99}`, `eth1` `vif 20` is `vif 99`.  An entry
  of the port map that names a sub-interface with a number other than
  its tag (`eth1.77`) stands before the VLAN map: a `/* review */` line
  and a warning say that it carries VLAN 77;
* `null` drops the VLAN with its interface, and with each routed
  sub-interface that has its tag (the outer one of two).  The job names
  each, with its addresses and VRRP groups and the routes, DHCP pools,
  tracked interfaces, VTEP and tunnel sources that named it, and stays
  `completed`: it is what you asked for.  Where the sub-interface had
  its port's untagged traffic a warning says that too.  A static route
  by a next hop on its network is not removed, and a warning names it.
  An entry of the port map for such an interface is not used, and a
  warning says so.

Up to 0.8.2 that was so on EOS, IOS-XE, NX-OS and AOS-S alone, for one
VLAN at a time and without the route.  The other targets had the
address on both the old interface and a new one.  Two interfaces in
different VRFs were joined, a sub-interface whose VLAN was dropped was
written without its tag, or with it (VyOS, FortiOS), and two sub-interfaces that ended on one tag
of a port were written as two, in jobs that could say `completed`: look
again at a conversion for which a VLAN map dropped a VLAN or made two
VLANs one.

Up to 0.8.2, too, an entry for a VLAN interface was not taken whole:
most targets wrote the address a second time, under the
VLAN's own interface, or on an interface of no VLAN; RouterOS took
the VLAN id from the new name, or wrote the address on a name no line
defined; and a dropped interface came back.  Some of those jobs said
`completed`.  An `irb` unit whose config says nothing of it but an
address is on the VLAN when a Junos config is read, and an entry for
it is ignored; the job's warnings say so.

Nothing else about the job moves: the output is the one it always
rendered, and the warning lines (`port_rename: multiple source ports
map to ...`, `... target OOBM model differs ...`, `... could not
classify port name ...`) are the ones it always carried.

**To settle it**, decide each name with an entry of `port_rename_map`
(the Ports pane of the rename modal, or the API):

* two names on one name — give all but one of them a name of its
  own, or `null` to drop it;
* a dropped name — a target name, or `null`, which is you saying
  it is to go.  An entry that drops a port decides its
  sub-interfaces with it;
* a name left as it was — the name it is to have on the target, or
  `null` to drop it.  Where the name is right on the target as it
  stands (a RouterOS interface you named `WAN`, onto FortiOS, where
  a name is yours to choose), give it ITSELF: `{"WAN": "WAN"}` is
  you saying so;
* a sub-interface sent with no tag — set its VLAN on the target by
  hand, then give it the name it went to
  (`{"ethernet1/1/1.54": "Ethernet1.54"}`), another name, or `null`.
  An entry for its PORT does not settle it: the unit moves with the
  port, still with no tag, and is listed under its new name;
* a port not found by its hardware — the name the target device
  gives that port (`{"et-0/0/48": "qsfpplus1-1"}`), or `null`;
* an entry the output does not show — for a VLAN interface, a name
  the target has for an interface (its own for that VLAN, a port, a
  loopback); otherwise not another entry: remove it, or make the
  change where the target takes the interface from.  To move a VLAN
  to another id, renumber it (`vlan_rename_map`, the VLANs pane).

A value is a name or `null`.  A blank one — `""`, only white
space, or only characters that draw nothing (control and format
characters: a zero-width space, a NUL, a byte-order mark) — is
refused with a 422 on every plan endpoint: it is not a way to
drop, and taken as a name it wrote an interface with no name
anyone can see.
Two entries of your own that point at one name are reported like any
other two.

**Declaring both devices settles the hardware ports among these
names, and no others.**  Ports are then paired by position, each
with a port of its own, and the job reports the hardware ports
through `port_mapping_plan` (section G) and every other name in its
three fields, as here — a name is in one account, never both; a
sub-interface sent with no tag is in the plan's `untagged_units`
there.  A
pair of devices decides nothing about two loopbacks on one loopback,
a tunnel that was dropped, a VLAN interface left under its source
name or a unit with no tag: with both devices declared the output
has them the same, and the job is held for them as it is with none.  So the job's sentence
offers the devices only
where a hardware port is among what it lists, and says so where
they would decide only some of it -- and only where a device is
described of the source's vendor and of the target's (a model
family or a target profile), as the rename modal does.  For VyOS
none ships, and the sentence ends with the entries.

The same body gives the same status and the same fields on `/plan`
and on every per-pane endpoint, and every one of them applies the
body's `port_rename_map`.  (`/plan/vlans`, `/plan/local_users`,
`/plan/snmp` and `/plan/snmpv3` used to set a posted port map aside
unless devices were declared.)

**In the browser** the status banner of the migrate page shows the
sentence.  The rename modal says above its table how many names
share one, how many were dropped and how many were left under their
source name.  Rows the job wrote as one interface carry the
collision mark (⛔); a dropped row and a row left under its source
name carry the mark of a row that needs a decision (?), counted on
their section.

* Two rows written as one: give one of them another target, or drop
  it.
* A dropped row: **drop** beside *keep verbatim* is the decision
  that it is to go, and **Accept the drops** records it for all of
  them; with a target device chosen the row's list has a *Drop*
  entry.
* A row left under its source name says so where its auto name
  would be, and has the name field, **keep this name** — the entry
  that names it with itself — and **drop**; with a target device
  chosen its list has *Keep this name*.  No one button does this
  for several rows: whether a name is right on the target is said
  of one name at a time.
* A sub-interface sent with no tag says where it went and that no
  tag went with it, and has the name field, **keep where it went**
  — the entry that names it with that name, once you have set its
  VLAN on the target — and **drop**.  It is decided on its row, as
  a name left as it was is.

The strip sends you to the device pickers only for what they
settle.  With nothing chosen it offers both devices where a
hardware port is among the names and each vendor has a device to
choose.  With one device chosen and no hardware port among the
names, it says that choosing the other pairs hardware ports by
position and settles none of the names above — it used to end
"Choose the target device to pair ports by position" whatever
was listed.  Where the target vendor has no device described, it
says so and does not tell you to choose one.

Then Apply.  Apply is held for rows the job lists as written as one
interface, and for two rows you give one name in the fields before
Apply — nothing has judged those yet.  Two rows that show one auto
name and that the job does not list (a Junos `lo0.0` beside `lo0`)
are one interface, and hold nothing.

What is not counted:

* A Junos reference to unit 0 of an interface (`lo0.0` where the
  interface is `lo0`) is that interface, and no second one -- unless
  unit 0 carries a tag, and is a sub-interface of its own, named by
  its tag on another vendor (`ge-0/0/1.0` tagged 54 is
  `Ethernet1.54`).  A config
  that gives unit 0 a stanza of its own beside its port (a VyOS `vif
  0`) has written two interfaces, and they are counted.
* A VLAN interface on a target that writes it from its VLAN (AOS-S)
  keeps its name by design: it is neither dropped nor left for want
  of a name, and shares it with nothing.
* Between two configs of one vendor nothing is listed unless an
  entry of yours caused it: no name is classified there, and each
  stands.
* **A name the translator left that is no foreign name where it
  lands.**  Between two codecs of one platform — IOS-XE as CLI
  text and over NETCONF — a name the CLI classifier does not read
  (`GigabitEthernet1`) is still a name of IOS-XE, and none is
  listed.  Across platforms a name is not listed where the target
  itself writes exactly that name for the kind of thing the source
  config says it is.  The kinds are the logical ones a parser reads
  from the config around a name: a VLAN's interface, a loopback, an
  aggregate, a tunnel.  No committed input has such a name now:
  the case it was made for, the `Vlan<id>` interface an AOS-S
  VLAN's address is carried on, is read by the AOS-S classifier
  now (up to 0.8.2 it was not), and moved to each target's own
  name.  The rule is narrow on purpose:
  - never a hardware port — which port of another device a port
    is, is what a declared device answers (an IOS `Ethernet0` is
    listed onto EOS, though EOS reads the name);
  - never onto FortiOS or RouterOS, where any string is a name
    and a port under a foreign one is a port no line finds; and
    never from them, where a name is whatever was typed (a
    RouterOS interface called `vlan100` may carry VLAN 20);
  - never a name that says which port it is on (`agg1.100`);
  - only the spelling the target writes itself: OS10 reads
    `Vlan10` and prints `vlan10`, so a name `Vlan10` left by the
    translator is still listed there.

  The translator's `could not classify port name ...; left
  verbatim` warning names every name it left, listed or not.

What still says `completed`, and is yours to check:

* **A LAG under a name the target does not read as a LAG.**  A
  FortiGate aggregate whose name ends in digits (`agg1`) is the
  target's LAG of that number (`Port-channel1`, `ae1`, `lag 1`),
  the LAG its members join there, and so is a RouterOS bond called
  `ether9`: a name in the config's list of LAGs is a LAG, whatever
  port it reads as.  One whose name ends in no digit
  (`core`, FortiOS's `fortilink`) keeps its name, and the job is
  `partial` and lists the name (`untranslated_ports`): onto EOS, OS10 and VyOS that is an
  interface that is no LAG, its members beside it as plain ports,
  and elsewhere the addresses are on an interface the target does
  not have.  Give the aggregate a name in the port map.  Onto Junos
  and AOS-S its ports are in a bundle of a number no other LAG has,
  and a warning names the entry that moves the other lines there.
  Onto AOS-S a LAG numbered above 144 is given a free number the same
  way (up to 0.8.2 it was written as `trk200`, with nothing said).
  A member the config has no
  interface for — an OPNsense
  lagg's, which OPNsense assigns to no zone, one a FortiGate
  aggregate names with no `edit` of its own, an AOS-S port named only
  on a `trunk` line — was no member on seven targets in release 0.7.7
  and earlier; each parser now gives it a record
  (see [`vendors/opnsense.md`](vendors/opnsense.md),
  [`vendors/aruba_aoss.md`](vendors/aruba_aoss.md)).
* **A Junos next hop that names a unit with no interface of its own
  keeps the old name across vendors.**  `next-hop ge-0/0/1.7`, beside
  a `ge-0/0/1` the config gives no unit 7, onto EOS is `ip route
  10.7.0.0/16 ge-0/0/1.7`, and a warning of the job says so.  With
  devices declared the plan lists the route (`stale_next_hops`) and
  the job is `partial`; without, it can be `completed`.  Unit 0
  (`next-hop ge-0/0/1.0`) and a unit that has an interface of its own
  are a route out of that interface on the target, under its new
  name; up to 0.8.2 they kept the old name too.
* **An abbreviation the target expands.**  An entry `"Gi0/1"` onto
  IOS-XE beside the `GigabitEthernet0/1` the translator wrote is one
  interface on the device, and the IOS-XE parser keeps the two
  apart, so the job is not held for it.  Two names the target's
  parser reads as one (a Junos `unit 0` beside its port, an EOS
  `Ethernet 1` beside `Ethernet1`) are found by reading the output
  back, and the job lists them in `fused_ports` -- where their
  interfaces hold an address: two with none are not found.  Use the
  names `POST /inventory` prints.
* **RouterOS as the target.**  With no devices declared, an entry
  that names a port `bridge1`, `vlan5` or a word of your own
  (`WAN`) can leave the port found by no line, or by the new name
  (`set [ find name=WAN ]`).  The job lists it (`unbound_ports`) and
  is `partial`.  Section G: only a declared target device can say
  which hardware a RouterOS port is.
* **A name the output has no line for.**  A name left as the source
  has it is listed whether or not the target's renderer wrote
  anything for it (a Junos `irb` that has only a description, onto
  RouterOS): keeping it then keeps nothing.  Look for the name in
  the output before you keep it.

### D2. Scope advisories (target-platform notices)

Separate from the severity ladder above, and deliberately so: that ladder
grades **per-xpath** loss for fields the source actually carried, whereas a
scope advisory reports something about the **target platform** that no field
can express — the absence of a whole configuration plane.

`job.scope_advisories` is populated by `run_plan` when the target's *primary
device class* is `firewall` and the source's is not (see § Platform fit).  It
is a notice, never a gate: `job.status` and `job.validation.severity` are
untouched, the render proceeds, and the operator may ignore it.

It exists because that direction was otherwise unreported.  The Tier-3 banner
reads the **source** config, so it says nothing when the source is a switch;
and `/filter/rule` / `/nat/rule` are declared `unsupported` but no canonical
field walks to them, so `validate_against` — which is a *loss* detector, not
an *absence* detector — cannot fire on them either.  Building a canonical
firewall surface would not change that: with `firewall_rules == []` the walker
still yields nothing.  So the notice is stated where it can be stated at all.

Firewall→firewall pairs deliberately raise no advisory: there the source
codec's Tier-3 detector already names the lost policy stanzas.

Rendered on the migrate page as `migrate-scope-advisory-banner`, beneath the
Tier-3 banner.

### E. Compatibility-banner per rename pane

The rename modal (Tier-3 rename) shows an amber banner on a pane
when the active target codec declares that pane's category in
`unsupported_rename_categories`.  The `cisco_iosxe` (NETCONF) and
`opnsense` codecs both list `"snmpv3"` (their SNMPv3 render paths
are unsupported), and `cisco_iosxe` also lists `"ntp"` and `"dns"`
(its output writes no NTP or DNS server).  Six codecs list
`"syslog"`, since their output writes no syslog server:
`aruba_aoscx`, `cisco_iosxe`, `fortigate_cli`, `mikrotik_routeros`,
`opnsense` and `vyos`.  Seven list `"radius"`, since their output
writes no RADIUS server: `aruba_aoscx`, `cisco_iosxe`,
`cisco_iosxr`, `cisco_nxos`, `dell_os10`, `juniper_junos` and
`vyos`.  `opnsense` alone lists `"snmp_trap_hosts"`: its SNMP plugin
has no setting for a trap host.  A test holds the NTP, DNS, syslog, RADIUS and
trap-host declarations to what each target's renderer writes.  (`cisco_iosxe` listed `"ports"`
until its port names were translated through the IOS-XE CLI codec's
bridge.)  The banner
prevents the ghost-success
bug where rename overrides apply to canonical but vanish from
rendered output.

### F. Target-profile provenance notice

When you pick a target model in the rename modal, the port names in
its dropdowns come from a target profile, and a name you pick is
written into the generated config exactly as shown.  A line under the
fit-check banner (`migrate-rename-profile-notice`) says what those
names are worth:

* **Port names describe: …** — the one deployment state the profile
  covers.  A port's name depends on how the device is deployed, not
  only on its model: an Aruba 2930F port is `24` standalone and `1/24`
  as a VSF member; a 3810M says `1/24` with stacking enabled and `24`
  without; a Juniper QFX5120-48Y port is `xe-` at its default 10G and
  `et-` at 25G.  If your device is in a different state, the listed
  names are not yours.
* **How the names were established** — *checked against a real capture
  of this model* (re-proven by the test suite on every run), *from
  published documentation* (the vendor's guides, sometimes public
  real-device output; nothing re-checks it), or **not verified for
  this target**, which turns the notice amber.
* **A caveat**, where there is something that would make the names
  wrong on your device — an uplink module that may not be fitted, a
  breakout mode, a stacking prerequisite.

A profile nobody has graded says **Port names not yet graded**.  That
is not a clean bill of health: check the names against your device.
The grade covers port names and counts only — not the profile's
capacity figures (LAG and VLAN ceilings), which are sourced
separately and, for some vendors, not at all.

Known limitation: choosing a profile does **not** change the
auto-translated names.  The translator derives each target name from
the *shape* of the source name — Cisco `GigabitEthernet1/0/1` becomes
Aruba AOS-S `1/1` — whatever model you select, so with a standalone
2930F profile the *Auto target* column shows `1/1` while the profile,
correctly, offers `1`.  Each such row is marked amber with "not on
profile" counted on its section header; left alone, it renders a port
name the selected device does not have.  Pick the right port from the
row's dropdown, or set them all at once through the API's
`port_rename_map` — or declare both devices, which is what section G
is for.

Two things that translation by shape does not do:

* Between two configs of the **same vendor** it changes no port
  name.  A name you did not map stays as it is written — a job from
  a vendor to itself with no entries returns the config's own
  interface names.  Map a port in the Ports pane or with
  `port_rename_map`; to move between two models of one vendor,
  declare both devices (section G).
* A **sub-interface** is not named from the shape of its own name.
  `<port>.<unit>` goes where its port goes, with its unit: a Junos
  `ge-0/0/1.54` onto EOS is `Ethernet1.54` with its `encapsulation
  dot1q`, an IOS-XE `GigabitEthernet0/0/1.54` onto Junos is `unit 54`
  of `ge-0/0/1` with its `vlan-id`.  It is dropped with a port that
  is dropped (listed in `port_drops`, with a warning), and follows a
  `port_rename_map` entry that moves or drops its port.  Its 802.1Q
  tag is not part of its name: where none was read for it from the
  source, the unit is written without one and a warning says so
  (`... went with its port to 'Ethernet1.54' with no 802.1Q tag
  ...`).  Onto VyOS, where the number of a `vif` IS its tag, a unit
  with a tag goes with its tag instead: `ge-0/0/1.100` with
  `vlan-id 200` is `eth1.200`, `vif 200`.  Two units of one port
  with one tag are then one name, which the job lists, and an entry
  that gives such a unit another number is warned about.  Onto
  Junos, whose `unit` statement gives "Range: 0 through 16,384", a
  unit numbered above that goes with its tag the same way (IOS-XE
  `GigabitEthernet0/0/1.20000` tagged 200 is `unit 200` of
  `ge-0/0/1`; of two tags, by its inner tag, since the outer can be
  every unit's of a port), and one with no tag is listed in
  `untranslated_ports`
  (with devices declared, `unresolved_ports`).  Onto AOS-CX, whose
  sub-interface HPE numbers 1 to 4,094, the same holds above 4,094
  (IOS-XE `GigabitEthernet0/0/1.4095` tagged 11 is `1/1/1.11`); so it
  does onto NX-OS, whose sub-interface Cisco numbers 1 to 4,094 on
  the Nexus 9000, and onto IOS-XE above 4,294,967,293, the highest
  number Cisco's `interface` command reference gives.  On the other
  targets a unit keeps its number: what range each numbers is not
  established here (Cisco's IOS XR pages give two answers).  Section
  G lists what is not followed.

Neither held up to 0.7.7 — a same-vendor job renamed and dropped
ports nobody had mapped, and a sub-interface was written onto its
parent port or left under its source name — in jobs that said
`completed`.  Translate again a config that was translated with it;
[`../CHANGELOG.md`](../CHANGELOG.md) says what to look for.

And three things it does do are said in the job's status, not only
in its warnings: it can put two names on one name, it drops a name
the target has none for, and it leaves a name it cannot read as the
source config has it.  Each makes the job `partial` until you decide
the names — section D1.

**Every name has a row.**  The Ports pane has one row for each name
the config uses where a port name goes.  A name the translation
renamed or warned about is under its kind (link aggregations, VLAN
SVIs, loopbacks, ...), and so is every hardware port; every other
name that is no port — a LAG, a VLAN interface, a loopback or a
tunnel the job left as it was — is under *Other names in the
config*, the last section.  A translation from a vendor to itself
renames none of them and warns about none, so that section is
where you rename or drop one.  On the API the two lists are
`source_ports` and
`source_other_names` of every plan response, with or without
devices declared: together they are the names the config uses where
a port name goes.  A `port_rename_map` key outside both has an
effect in two cases: a port the config names only through a
sub-interface of it (an entry for `GigabitEthernet0/0/1` moves or
drops `GigabitEthernet0/0/1.54` where the config has no stanza for
the port), and, where the source platform's names have no letter
case, another spelling of a name in the lists.
`source_other_names` also holds what
a config writes where an interface name goes without naming one.
(A route to `Null0` was one up to
0.8.2; it is the route
that discards, which names no interface.  An IOS-XE VRRP `track
<object number>` was one up to 0.8.2; the object is read for the
interface it tracks.  A VTEP source given as an
address was one up to 0.8.2; the address has a field of its own
now, and the interface that holds it is the VTEP's source
interface.)

**A rename or a drop entered on a row of *Other names in the
config* is recorded, and the output does not always show it.**  The
job lists the entry in `port_renames` or `port_drops`.  Whether the
output shows it depends on whether the target writes that interface
by that name, and for these it does not:

* a **VLAN interface renamed on AOS-S** (`{"Vlan10": "users"}`).
  AOS-S writes a VLAN's address in the `vlan` stanza, by the VLAN's
  id, and the output is the same to the byte.  The job lists the
  entry in `unshown_entries` and is `partial`;
* **Junos `irb`**, the bare name a config lists beside its
  `irb.<unit>` interfaces: neither is shown, and the units stay
  under `irb`.

Over the committed inputs, each onto its own vendor, every other
row of that section did what it said: a LAG, a tunnel, a loopback
(one that is a VXLAN source on EOS or NX-OS too: dropped, the VTEP
is written with a review line where its source line was, and the
job says it lost its source), a VLAN interface.  What an entry for a
VLAN interface does is in § D1, with what it did up to 0.8.2.  To give
a VLAN another id, renumber it (the VLANs pane, `vlan_rename_map`),
which moves the interface with it, and make any other change the output
does not show in the output by hand.

### G. Model-to-model port mapping

Tell netcanon which device the config came from and which one it is
going to, and it pairs the ports by **position** instead of guessing
from the shape of their names: the third access port of the source
with the third access port of the target, the first uplink with the
first uplink.  That is what makes a standalone Aruba 2930F-48G land
correctly on a 2930M-48G with an SFP+ module in a one-member stack —
`1`..`48` become `1/1`..`1/48`, and the built-in uplinks `49`..`52`
become the module's `1/A1`..`1/A4`.

**In the browser:** translate, open **Interface rename**, and on the
Ports pane choose the *Source device* and the *Target device*.

* A device is a model from a model family — then you also choose its
  deployment mode, the module in each bay and, for a stack, its
  members — or a profile, where no family describes the device yet.
* A stack has one row of controls per member (**+ stack member** adds
  one).  Two stacks pair row by row — the first source member with
  the first target member — whatever numbers the members carry; where
  the numbers differ the strip above the table says which member went
  to which, and each port's row says its member.
* The source device is filled in from the config where the config
  states it; open "Read from the config" under it to see the lines.
  It is a proposal: a `member` or `flexible-module` line shows what a
  device is provisioned for, not what is fitted.  Change it if it is
  wrong.  The line turns amber where the proposal does not stand on
  its own: the config uses port names the device does not have (it
  says how many, and the first few), or the config names no port, so
  nothing could be checked against it.  Where no device could be
  read, the line says why.  While the config is being read the line
  says so; a server that has not answered in twenty seconds is given
  up on, the line says that, and the config is asked about again the
  next time the modal opens.
* The line under the source device, and under a target chosen from a
  model family, says what you declared, how many ports that is and
  the first and last name, and how well the names are established.  A
  bay you did not state is counted as empty, and the line says so in
  amber.  A target chosen from a flat profile keeps the profile notice
  it always had (deployment state, grade, caveat), which states no
  port count.  A source device you chose or edited yourself is said
  not to have been checked against the port names the config uses.
* A declaration the server refuses — a member number the mode does
  not have — turns the line red and says why, in the server's words.
  It is still sent with Apply, which the server then refuses: the
  output is left as it was, and the footer of the modal says *Not
  applied* with the server's reason until you change something in
  the modal or the footer has its next thing to say (the footer's
  line is about the last thing done: an edit clears it, looking at
  another pane does not).  A line that
  says the device *could not be checked* is not a refusal: the preview
  did not arrive, and Apply sends the device for the server to compile
  itself.
* Before Apply the table lists the ports the config uses, in the
  declared source device's port order (undeclared: in the order of
  the config's interface stanzas; an AOS-S port that has no stanza
  comes after those that have one, in port order).
* **Apply** pairs the ports.  The table then shows, per source port,
  the target port and the position that decided it ("uplink 1"), and
  a row for every name with no place on the target.
* The strip above the table counts **what happened**: ports that
  stand where they were paired; paired ports your own entries dropped
  or sent elsewhere; ports with no place; ports you gave a place; PoE
  or speed lost.  Green means the job needs nothing from you, amber
  that a name needs a decision or a route still names a port that
  moved, red that the job is held (a target port was given two
  sources, or a RouterOS port is not found by its hardware).  If
  the source device you chose is not the one the config is of,
  nothing can be paired: the strip is headed **No port was paired
  by position**, in amber, whatever is accepted afterwards.  After
  Apply the footer says what the strip says; "Applied." by itself
  is for a job the strip has nothing to say against.
* **Accept as shown** records the outcome on screen as your decision
  for each undecided name (a dropped port stays dropped, a kept one
  stays where it landed), and Apply confirms it.  It is a decision
  about the pairing on screen: with other devices declared it is
  forgotten at the next Apply, and it is not kept across a page load.
* **If Apply is greyed out it says why**, beside the button.  Two rows
  that end on one target name hold it.  With both devices declared
  and not yet applied, only a collision between entries of your own
  does: two ports the name-shape translation put on one name are what
  the pairing by position mends.
* A target chosen with no source device works as before: its port
  list fills the choices in the table, and nothing is paired.  Where
  that leaves port names in the output the target does not have -- a
  switch that stands alone translated for a stack keeps `1`, `2`, `3`
  where the stack's ports are `1/1`, `1/2`, `1/3` -- the strip says
  so in amber, with the count, and Apply's footer says the ports
  were not paired.  Choose the source device and apply again.  A
  target device belongs to the target codec it was chosen for.
* The modal does not block the page: translate again behind it and it
  is redrawn from the new job; an Apply still out for the old one is
  given up.  An Apply the server does not answer in two minutes is
  given up too, and says so.
* Where a vendor has model families, the target model list has the
  family models first and the vendor's flat profiles after them,
  under "Profiles — one fixed port list": a switch can be in both,
  under the same words.
* The modal can be worked from the keyboard.  Tab stops at every
  control it shows, a row's "drop" included, and Esc closes it and
  gives the focus back to the button that opened it.  On a closed
  list of target ports, typing a port's name chooses that port.
* The NTP, DNS, syslog and RADIUS panes have a row for each server of the source
  config's list, in its order.  Type another address or host name to
  rewrite a server in its place, or drop it; two servers made one are
  marked and written once.  Text that is no address or host name is
  not an entry: nothing is sent for that server while the field holds
  it, and the field has a red edge.  The DNS pane is the device's own
  resolvers: the servers a DHCP pool gives its clients are the pool's,
  and the job's warnings name a pool that still gives a server the
  pane moved.  The preview shows a server's new name once it is
  applied, not before: its address is often on other lines of the
  output (a route, an access list) that Apply leaves as they are.
* The SNMP trap-host pane has a row for each address the source
  config sends notifications to, once however many records it has
  there (traps and informs, a community, an SNMPv3 user).  Type
  another IPv4 or IPv6 address to move every record at it, or drop
  them all.  A moved address is sent what it was sent, so the
  receiver there has to accept the same community or user.  The
  row's own address spelled otherwise (`192.000.002.161`,
  `2001:DB8::1`) is no change and is not sent; a host name is not
  an entry.  Only a host given by its IP address can be renamed or
  dropped: one the config gives by a name has no row and passes
  through untouched.  Two addresses made one are marked: the records of both
  are sent there, and one the same in every way is written once.
  The pane lists addresses only: no community and no SNMPv3
  passphrase is on the page outside the output.
* Your own entries — in the ports pane and in the VLAN, user, SNMP,
  NTP, DNS, syslog, RADIUS and trap-host panes — are kept in the browser by source codec, target
  codec and the config's host name, and put back when the modal
  opens on such a config again; the footer says so.  Two configs can
  share a host name: an entry kept for a name the config on the page
  has no row for is left out, the footer says how many were, and
  they stay kept for the config that has the name.  In
  the VLAN pane a number that is no VLAN id (1 to 4094) is not an
  entry: nothing is sent for that VLAN while the field holds it,
  and the field has a red edge.

**Through the API** the same steps are:

1. `GET /api/v1/migration/model-families` lists the device families
   netcanon models, with each one's models, modes and modules.
2. `POST /api/v1/migration/detect-deployment` reads the source device
   out of the config itself, where the config states it (below).
3. `POST /api/v1/migration/inventory` shows the ports a declared
   device has, by their real names, before you translate anything.
4. `POST /api/v1/migration/plan` with `source_deployment` and
   `target_deployment` does the translation.

```json
{
  "source": "aruba_aoss", "target": "aruba_aoss", "raw_text": "...",
  "source_deployment": {"mode": "standalone",
                        "members": [{"model": "JL260A"}]},
  "target_deployment": {"mode": "stacked",
                        "members": [{"model": "JL322A",
                                     "modules": {"A": "JL083A"}}]}
}
```

A model is named by its key or by its part number.  `mode` says how
the device is deployed, which decides its port names; leave it out (or
send it empty) and the family's default is used, and the response
tells you which that was.  `modules` says what is fitted in each bay; a
bay you do not mention is treated as empty, and reported back as *not
stated*.

**A stack on both sides.**  Each `members` list can hold more than
one switch:

```json
{
  "source_deployment": {"mode": "vsf",
                        "members": [{"model": "JL260A", "id": 1},
                                    {"model": "JL260A", "id": 3}]},
  "target_deployment": {"mode": "stacked",
                        "members": [{"model": "JL322A", "id": 1,
                                     "modules": {"A": "JL083A"}},
                                    {"model": "JL322A", "id": 2,
                                     "modules": {"A": "JL083A"}}]}
}
```

`id` is the member's number — the one the device prints in front of
each of its port names (`3/5`).  Leave it out and the members are
numbered in the order listed, from the lowest number the mode allows
that no other member states (1, 2, 3 ...);
`port_mapping_plan.source.members[].member_id` says what each got.
The numbers must be the config's own: a config that names `3/5`
against members numbered 1 and 2 comes back with every `3/...` name in
`off_inventory`.  (The response calls the number `member_id`; in a
request it is `id`.)

Two stacks are paired member by member **in the order the two lists
give them**: the first member you list for the source with the first
you list for the target, whatever their member numbers are.  The
fabric above, numbered 1 and 3, lands on the stack numbered 1 and 2
with `3/5` as `2/5`, and the plan says in a line which member went to
which — between two declared deployments, for a member the config
uses and whose ports you did not decide one by one.  The order of
each list is therefore yours to choose: list the members in the order
you want them paired.  If that puts a member beside a member of its
own number instead of on it — for instance the same two members
listed 2, 1 on one side and 1, 2 on the other — the plan says so in a
line of its own (`... paired with a member of ANOTHER number while
one of the two numbers is declared on both sides ...`): a
**crossing**, which is what a list typed in another order looks like.
The job is still `completed`, because the order is yours to choose.

Within a member the ports pair as they do on one switch — a 2930F
member's built-in uplinks become the module ports of the 2930M member
in the same position.  A port never changes member to find a place.
Where a source member has more access ports than the target member in
its position, the extra ones are unplaced even if another target
member has ports to spare; and a source member beyond the target's
last has no place at all (`reason: "no-member"` on each of its
`unplaced` entries) — its used ports are dropped and listed, like any
other unplaced port.  A target member the source has no member for is
listed in `unused_target` and left alone — unless the config names
ports of a member you did not declare: those names are off-inventory
and stay as they are, which can be on that member.

Two things are yours to do.  A target VSF fabric of more than one
member needs at least one port of each member for its links, and the
pairing does not know
which: it can give configuration to every port.  Send the source
ports that land on the links elsewhere, or drop them, in
`port_rename_map`.  And what makes the switches a stack is not
translated: see *The stack's own configuration* under Known
limitations.

**An AOS-S config usually states its source device.**  An AOS-S `show
running-config` states its own hardware: the chassis part number, the
modules it is provisioned for, and whether it is stacked.
`POST /api/v1/migration/detect-deployment` with `{"source": "<codec>",
"raw_text": "..."}` reads those lines and returns a `deployment` you
can send straight back as `source_deployment`.  It is a proposal to
confirm, never applied by itself, and it tells you how far to trust it:

* `evidence` — the hardware lines it was read from, each as far as its
  part number (a member line's MAC address comes after that and is not
  read).  They are fragments to confirm against, not whole config
  lines;
* `notes` — what those lines cannot show, and what the reading left
  out or had to choose.  A stack member or a module line states what
  the switch is *provisioned* for; a member can be configured before it
  is connected, and a bay can be provisioned for a module that is not
  fitted.  A member, module or `module 1` line that could not be read,
  a member or a bay stated two ways, a banner and a `module 1` line
  that disagree, a second banner or stanza, a banner or `module 1`
  line of one switch beside a stanza are each said here.  A note names
  a few member numbers and counts the rest, and says when `evidence`
  or the notes themselves were cut short;
* `missing_ports` / `consistent` — the check against the config itself:
  port names the config uses that the proposed device does not have.
  One cause is a module the config does not state; another is a partial
  paste.  A sub-interface (`Ethernet1.2`) is a name of the port it rides
  on: it is missing only where that port is, and `used_port_count`
  counts ports, not units.  `missing_ports` holds the first few hundred and
  `missing_port_count` the whole number; a name longer than 128
  characters is cut to that, ending `…`.  `consistent` is `true` when
  none is missing, `false` when some are, and `null` when there was
  nothing to check: nothing was proposed, the text could not be
  parsed, or it names no port (only its top was pasted).  `null` is
  not a pass.

A device you declare yourself is checked the same way.  Send it beside
the text — `"deployment": {...}` as for `/inventory`, or `"profile"`
and `"module"` — and the answer's `declared` holds the same check for
it: `used_port_count`, `missing_ports`, `missing_port_count`,
`consistent` and `notes`.  It is `null` when nothing was declared; a
declaration that does not compile is a 422, as on `/inventory`, and so
is a request that sends both `deployment` and `profile`.  The check runs whether or not the vendor
has a detector, so a Junos or NX-OS device chosen by hand is checked
too.  The rename modal asks it for a source device chosen or edited by
hand, and its note says the answer.

`deployment` is `null` unless every device the config names is a model
of one family, in a mode that is not in doubt, and the result compiles.
So it is `null` when the config does not state its device (only part of
it was pasted, say); when no model family describes a part number it
states (`unknown_parts`); when the members it names belong to different
families; when what it states does not compile — a module the bay does
not take, a member number outside the mode's range, more members than
the mode allows; and when the vendor's configurations do not state
the model (Junos, NX-OS, OS10 and IOS XR, below) or the vendor has no
detector yet.  The first of `notes` says which.  None of these is an error: the answer is a 200
either way.
Detection reads Aruba AOS-S, Aruba AOS-CX, Cisco Catalyst (IOS-XE),
Arista EOS, MikroTik RouterOS and FortiGate configs today; no other
vendor has a detector yet.  An NX-OS running-config names no model, so a Nexus is
declared by hand; nor does a Junos configuration, so an EX or QFX
switch is declared by hand too, and nor does an OS10 one, so a Dell
PowerSwitch is as well.  Nor does an IOS XR running-config, so a Cisco
NCS 540, NCS 5500 or 8200 router is declared by hand.  For these four
the proposal's first note says that the configuration does not state
the model, rather than that a detector is still to come: no committed
configuration of any of them names a model or a part number of a
modelled device, and a hostname or a comment that holds one is not
read.

**An AOS-CX config states each member of its VSF stack.**  A CX 6200
or 6300 prints a `vsf member N` block for each member, with the
member's part number on the `type` line under it ("The part number of
the member being provisioned", HPE's VSF guide for the 6200 and 6300),
and a switch that is alone prints the block as member 1.  Detection
reads those blocks: the members, by member number, in the family's
mode `vsf`.  What it cannot show, which its notes say: the line is
what the member is provisioned as, not a sign that the switch is in
the stack.  A block opens at the left margin and holds the indented
lines under it; a `type` line at the margin is in no block, and a
block with no `type` line that can be read is left out, and a note
names its member.
Where a CX 6100 config has such blocks, they are read the same way,
in its family's mode `vsf` (no 6100 config was seen).  A config with
no such block states no device, and the proposal says so: a CX 6000,
on which HPE's CLI guide says VSF is not supported, is declared by
hand.

**An EOS config names the switch that printed it.**  An Arista
`show running-config` opens with a comment line that names the
switch, its model and its release, `! device: leaf1
(DCS-7050SX3-48YC8, EOS-4.32.1F)`, and detection reads that line: one
switch, with no member number, in the family's mode `standalone`.  A
model with `-F` or `-R` after its part number is that part.  What it
cannot show, which its notes say: the line is a comment, which nothing
in the configuration depends on and a file can be edited, and no
Arista text read describes it.  The host name is not handed back; the
evidence is the line without it.  Lines that name two models are text
from more than one switch, and nothing is proposed.  The two switches
of an MLAG pair are two devices: each config proposes its own switch.
A virtual EOS (`vEOS`, `cEOS`) and a model no family describes are
answered with a note.  On a 7050X whose QSFP+ ports still run as four
10G interfaces, the default, a proposal is `consistent: false` and
lists the names of lanes 2 to 4.

**A RouterOS export names the device that printed it.**  A MikroTik
`/export` opens with comment lines, one of which names the device's
model, `# model = CRS310-8G+2S+` -- the product code without its `-RM`
or `-IN` -- and detection reads that line: one device, with no member
number, in the family's mode `standalone`.  What it cannot show, which
its notes say: the line is a comment, which nothing in the
configuration depends on and a file can be edited, and no MikroTik
text read describes it.  The software id and the serial number on the
lines beside it are never read.  Lines that name two models are text
from more than one device, and nothing is proposed; a model printed
twice is proposed, with a note that the text may be from two devices.
A model no family describes -- the RB750 and RB952 routers of the
committed exports among them -- is answered with a note.  A port the
config gives a name of its own
(`set [ find default-name=ether1 ] name=WAN`) is checked by its
factory name, as a translation pairs it.  Where the names do not say
which port is which -- a port renamed beside a line that still uses
its old name, or given the name of another port -- the proposal is
`consistent: null`, and its note gives the reason a translation with
that device declared gives for pairing no port by position.

**A FortiGate configuration names the model that saved it.**  A
FortiGate's configuration file opens with a header line,
`#config-version=FGT70G-7.6.6-FW-build3652-...`, whose first token
names the model as its firmware does, and detection reads that token:
one device, with no member number, in the family's mode
`standalone`.  Fortinet documents no token for the models the
FortiGate family describes, so the family lists one only where a
configuration of that model was seen -- `FGT70G` (70G) and `FG100E`
(100E); a 40F or a 60F is declared by hand, and a header that names
another token (a FortiGate VM's `FGVM64`, say) is answered with a
note.  What it cannot show, which its notes say: the line is a
comment, which nothing in the configuration depends on and a file can
be edited.  Nothing after the version is read: `user=` is the name
of the administrator who saved the file.  Lines that name two models
are text from more than one device, and nothing is proposed.  The
header this product writes on a FortiGate output names no model and
proposes nothing.  ⚠️ A proposal from the 70G and 100E configurations
committed here is `consistent: false`: each has a `modem`
interface, and a `vap-switch` (70G) or an `ssl` (100E) one, which
the parser reads as Ethernet ports, and which
are not ports of the panel.  The note's third cause, a name that is
not a port of the hardware, is the one.

**A Catalyst config states each switch of its stack.**  A `show
running-config` from a Catalyst has a `switch N provision <type>` line
for each switch, a switch that is alone included (as the number it
keeps), and detection reads those lines: the members, by switch
number, in the family's mode that numbers them (`stack`, or
`standalone` for a 2960-X LAN Lite switch, which does not stack;
whether a LAN Lite switch prints such a line is not established, and
its names are `inferred`).
Three things it cannot show, which its notes say.  The line is what
the stack is *provisioned* for;
Cisco's guide says the stack keeps it "whether or not the provisioned
switch is part of the stack".  No line states a network module, so
no switch is proposed with one fitted: where a switch has a bay,
declare the module that is fitted.  A C9300 config holds an interface for every port of every
module the bay takes, fitted or not, so a proposal from one is
`consistent: false` and lists those names, with
`AppGigabitEthernet1/0/1` (the application-hosting interface): a
proposal's bay is empty, and a module you declare makes only its own
names ports of the switch.  No configuration of another Catalyst was
seen, so whether one does the same is not established.  And the XML
of the NETCONF codec is not read: its proposal says so.

A proposal lists a stack's members by member number, lowest first,
whatever order the config states them in.  Two stacks are paired in the
order their declarations list the members, so that is the order to
check before sending it back.

**Both devices must be declared.**  A source without a target, or a
`target_deployment` without a source, is a 422.  The response carries
`port_mapping_plan` when both devices were declared and the job
rendered, and its `applied` says whether a pairing was made.  If the
plan is `null`, nothing was paired — check the spelling of the field
names, because the plan request ignores top-level fields it does not
know (a misspelt `source_deployment` beside a `target_profile` is
simply not seen).  Whatever was declared, the response lists the
names the source config uses where a port name goes:
`source_ports`, its hardware ports, and `source_other_names`,
every other one — a LAG, a VLAN interface, a loopback.  A
`port_rename_map` entry is keyed by a name from either.

What you get back, on the job's `port_mapping_plan`:

* **`applied`** — `false` when no pairing could be made at all: one
  side is a profile that lists no ports or lists a name twice, or a
  RouterOS config gives a port the name another port of the source
  device still has, or looks two interfaces up by one factory name.
* **`pairings`** — every source port and the target port the pairing
  chose for it, flagged (`slower`, `poe_lost`) where a faster port
  lands on a slower one or a PoE port on a port without PoE.  This is
  the pairing *before* your own `port_rename_map` was applied: a port
  listed in **`overridden`** went where you sent it, and
  `port_renames` / `port_drops` on the job say where every port ended
  up (on a RouterOS target, `target_hardware` as well: a port can be
  on a port of the device under a name of its own).
* **`overridden`** — source ports whose pairing your `port_rename_map`
  replaced.
* **`unplaced`** — source ports with no place on the target: a 48-port
  config on a 24-port switch, or uplinks with no uplink ports to go
  to.  An access or uplink port is **dropped from the output** and
  listed in `port_drops`: it is never moved onto a spare port of
  another kind, and never left in the output under its old name.  Each
  entry's `dropped` says what happened to that port, and `landed` the
  name it ended under if it was kept.

  A management port with no management port in the target model is
  treated differently.  It is handed to the ordinary port translation
  — the *name-shape translator*, which derives a target name from the
  shape of the source name and knows what each target does with
  out-of-band management (on AOS-S it becomes the `oobm` block).  If
  that kept it, the entry says `dropped: false` and where it `landed`;
  if the target has no form for a management port at all, the
  translator drops it and the entry says `dropped: true`.  Either way
  it needs your decision: netcanon does not know whether the target
  device has a management interface (an Aruba 2930F has none).
* **`off_inventory`** — names in the config that are not ports of the
  source device you declared.  They are handed to the name-shape
  translator, which may rename them or drop them.  Usually this means
  the source model, its mode, its modules or — for a stack — its
  members' numbers were declared wrongly: check them.
* **`labelled_ports`** — source ports the config knows by a name of
  its own, each with the port's name in the device model.  RouterOS
  only: it keeps a port's factory name (`ether2`) beside the name you
  gave it (`core-a`), and every other line of the config uses yours.
  Such a port is paired by its factory name and goes by YOUR name
  everywhere else — in `pairings`, in the job's lists, and as the key
  of a `port_rename_map` entry.  An entry keyed by the port's factory
  name is taken for it.
* **`sub_interfaces`** — sub-interface names (`ge-0/0/0.54`) that
  followed their parent port, with the name each was given — the
  parent's name on the target with the unit after it — or `null`
  when the parent was dropped and the sub-interface with it.  Between
  two configs of the same codec and across vendors alike.  Where the
  target's capability matrix lists the 802.1Q tag of a routed
  sub-interface as unsupported, the interface is still written under
  that name, without the tag: the job is `partial` and the validation
  details list the tag.
* **`untagged_units`** — sub-interface names that went with their
  parent port across vendors although no 802.1Q tag was read for
  them from the source, each with the name it has in the output.
  The tag is not in the name, so the output has an interface of
  that name and no VLAN for it — and no tag for the validation
  details to list.  Such a unit is not in `sub_interfaces`: it stays
  in `off_inventory` and in `unresolved_ports`, so the job is
  `partial` until your `port_rename_map` names it.  A unit gets
  here from a config that states no tag for it (a config pasted
  without its indentation is refused, not read).  With no devices
  declared the job lists the same units in its own `untagged_units`
  (section D1).
* **`unvouched_units`** — sub-interface names that went where their
  port went, tag and all, and that the plan does not count as having
  followed, each with the name it has in the output.  The plan takes
  a name for a unit of a port only where the name spells the port as
  the config does, so two kinds are here: a unit typed in another
  letter case than its port (`gigabitethernet1/0/1.54` under
  `GigabitEthernet1/0/1`, where names have no letter case) and a
  unit of a unit (`ge-0/0/1.54.2`).  Each stays in `off_inventory`
  and in `unresolved_ports`, so the job is `partial` until your
  `port_rename_map` names it; a line of the plan says which, and
  where each went.
* **`displaced`** — names nobody decided that the name-shape
  translator would have put on a name another interface ends on, or
  on a port of the target: a name from either group above, or a
  logical interface such as an aggregate.  Rather than merge two
  interfaces into one, netcanon **drops** such a name and says so.
  Where every name in a clash was undecided, one keeps the name — a
  port of the declared source if there is one, otherwise a hardware
  port, otherwise the first — and only the others are dropped.
* **`fused`** — target ports that received more than one source name.
  The pairing never does this and an undecided name is displaced
  before it can, so an entry here means your own `port_rename_map`
  points two ports at one name.  Names are compared as the platform
  tells interfaces apart: on AOS-S or IOS `1/a1` is the port `1/A1`;
  on FortiOS and RouterOS, where you choose interface names, `DMZ`
  and `dmz` are two interfaces; and on a platform that names every
  interface itself in lower case (Junos, OPNsense) `GE-0/0/2`
  is `ge-0/0/2` misspelt, and is that port.  On RouterOS two ports on
  one piece of hardware under two names are fused as well.
* **`off_target`** — names your `port_rename_map` put a port on that
  the declared target device does not list for its ports.  Allowed,
  and reported.  **Only case and surrounding space are understood.**
  An abbreviation the device accepts (`Gi1/0/1` for
  `GigabitEthernet1/0/1`) is not recognised as that port: it is
  listed here, the job can still be `completed`, and the port it
  names can end up with two source ports on it without appearing in
  `fused`.  Use the names `POST /inventory` prints.  Between two
  configs of one codec a unit of a listed port (`ge-0/0/7.54`) is not
  off-target; across vendors it is not for an entry whose SOURCE
  name is a sub-interface (`GigabitEthernet1/0/1.54` given
  `Ethernet1.54`), which is where netcanon itself puts a unit.  On a
  RouterOS target a NAME you give a port is not
  listed here while the port's hardware has a place, or while the
  port is in `unbound_ports`; the plan says in a line of its own what
  became of the entry.
* **`target_hardware`** — RouterOS targets only: source names whose
  port is on a target port that is not the name they have in the
  output, each with that port.  RouterOS finds a port by its factory
  name, so every port the mapping places that the config has an
  interface for — from any source vendor —
  is looked up by the port of the target it is on.  A port you had
  named in a RouterOS config keeps the name, and an entry whose
  target is not a port of the declared target NAMES the port; in both
  cases the hardware is where the mapping put it
  (`set [ find default-name=sfp-sfpplus2 ] name=core-a`).
  `port_renames` records names, so it has no entry for such a move;
  this field does, and `fused` and `unused_target` count the port
  where its hardware is.  A port nobody placed that you kept under a
  name is still looked up by the factory name it had: it is listed
  here if the target has a port of that name, and in
  `source_hardware` if it has not — or in `unbound_ports`, if the
  name you kept it under reads as another kind of interface, since no
  line is then written for it.
* **`source_hardware`** — between two RouterOS configs only: ports
  nobody placed that the output still looks up by the factory name
  they had on the source device, which the declared target does not
  have — one you kept by NAMING it, or one the config names that is
  not a port of the declared source.  Give the port a port of the
  target, or drop it.
* **`unbound_ports`** — RouterOS targets only: ports that no line of
  their own in the output looks up by their hardware, each with that
  hardware.  The finished output is read back to find them, and each
  port is judged by its own line.  Four ways.  The port's name reads
  as another kind of interface: RouterOS output has no Ethernet line
  for a name shaped like a VLAN, a bridge, a LAG or a loopback
  (`bond1`, `bridge-uplink`, `vlan-trunk`, `uplink.10`, `lo0`),
  whoever chose the name — and between two RouterOS configs that
  holds for a port nobody placed as well, which is then listed with
  the factory name it had.  Or the mapping placed a port the config
  has no interface for — it names it only as a LAG member or in a
  route — and your entry gave it a name that is no port of the
  target, which the output then uses (`slaves=`, `gateway=`) and
  nothing defines.  Or you gave two ports of another vendor one name:
  the output finds the first by it, and the second is listed.  Or the
  port has a line of its own, and a list that names it cuts your
  name — `slaves=` at a comma, `gateway=` at a comma, an `@` or a
  `%`: the LAG or the route then names something nothing defines
  (`a`, for `a,b`).  The
  entry for such a port is not listed in `off_target` as well.  The
  job is `partial` while this is not empty: name the port with a port
  of the target (that moves it there), or — where the config has an
  interface for it — with a name of its own that does not read that
  way.
* **`landed_off_target`** — logical names nobody decided that the
  name-shape translator gave a
  port-shaped name the declared target does not list — a data port's
  or a management port's (`em1`, `oobm`) — each with that
  name.  Nothing shares the name, so it is not dropped — but its
  config is on a port the device does not have, so it is in
  `unresolved_ports` until you map or drop it.
* **`stale_next_hops`** — destinations of static routes whose next
  hop still names an interface that has another name in the output,
  or is not in it: across vendors, a Junos unit the config gives no
  interface of its own (`next-hop et-0/0/24.7` beside an `et-0/0/24`
  with no unit 7).  A next hop that is exactly an interface's name
  follows it and is not listed (across vendors as a route out of the
  interface, as is Junos unit 0, `next-hop et-0/0/24.0`), and so does
  each route of a RouterOS list of gateways (`gateway=ether1,ether2`),
  which is a route a gateway.  ⚠️ Up to 0.7.7 such a list was one route, left as
  written, and listed here.  A next hop naming a
  port of the declared source that the config has no interface
  record for is listed.  The job is `partial` while this is not
  empty.  No entry rewrites the route: correct it in the output, or
  keep the names it uses — on a RouterOS target an entry that gives
  each such port its old name (`{"ether3": "ether3"}`) leaves the
  route right, since a name does not decide a port's hardware there.
* **`ignored_overrides`** — entries of a `port_rename_map` whose
  target was blank (empty, white space, or only characters that
  draw nothing), for a name the config uses.  A blank target
  decides nothing.  Through the HTTP API you will not see one: a
  blank target is refused with a 422 before any job is run (send
  `null` to drop).  A caller of the pipeline in Python that passes
  one has it set aside and listed here.
* **`emptied_lags`**, **`shrunk_lags`**, **`lost_routes`**,
  **`lost_dhcp_pools`**, **`lost_tracking`**, **`lost_vtep_sources`**,
  **`lost_tunnel_sources`** — what a dropped port took with it.  A LAG loses a dropped member;
  a static route or a DHCP pool that names a dropped port is removed
  whole, even if the route also has a next-hop address; an interface
  that stays loses a VRRP track entry that named the port
  (`lost_tracking` lists the interface); and a VXLAN source
  interface that was dropped leaves the VTEP without the source it
  was bound to, and without the address that interface held, so a
  target that states a VTEP's address (AOS-CX, VyOS) writes none; a tunnel that stays loses the source interface it
  left from (`lost_tunnel_sources` lists the tunnel).
* **`unused_target`** — target ports nothing ended on.  Between two
  stacks that includes every port of a target member the source has
  no member for.
* **`rename_map`** — the pairing as a rename map, before your own
  entries: what the server handed to the translator for the ports it
  decided.
* **`evidence`**, **`caveats`** — the weaker of the two devices'
  grades for their port names, and what is unverified about either.
* **`warnings`** — the same outcome in sentences.  They are also
  among the job's `warnings`.
* **`unresolved_ports`** — the used source names that still need a
  decision from you.
* **`source` / `target`** — what each declaration resolved to: the
  model, the mode, each member's id and modules, and how well the port
  names are established.  That grade is about the names at each end;
  it does not mean the pairing itself was observed.

The job is `partial` rather than `completed` while `unresolved_ports`
is not empty: a used port that was dropped for want of a place, a
management port with no management port in the target model, a name
that was off-inventory or was displaced — and that you have not
decided yourself.  An entry for that port in `port_rename_map` — a
target name, or `null` to drop it — is you deciding it.  It always
wins over the pairing, on `/plan` and on every per-pane endpoint.  A
target is read as the target device spells it (`1/a1` is `1/A1`)
where another letter case cannot be another interface — the platform
has no case, or names every interface itself in lower case; on
FortiOS and RouterOS it is stripped and taken as typed.  A blank
target is ignored.  The
job is also `partial` while `fused`, `stale_next_hops` or
`unbound_ports` is not empty, whatever you acknowledged, and when no
pairing could be made at all.  `unresolved_ports` also holds every
name in `landed_off_target`.  A port the mapping PLACED that no line
of its own looks up (`unbound_ports`) holds the job.  A port with no
place that you keep under a name is your decision: it is reported in
a line (and in `source_hardware` between two RouterOS configs) and
does not hold the job — with one exception.  Between two RouterOS
configs, a name that reads as another kind of interface (`bridge-x`,
`bond7`, `lo0`) leaves such a port with no line at all, and it is
listed in `unbound_ports` like a placed one, with the factory name it
had.

**Devices no family describes yet** can be declared by the key of a
target profile instead (`source_profile` / `source_module`,
`target_profile` / `target_module`).  The profile is read as one
device in the one state it documents, with its ports in the order the
profile lists them; the plan warns that this order has not been
checked against the faceplate.  For a profile with modules, leave the
module out to take the profile's default, send `""` to say none is
fitted, or name one (in any case); a module the profile does not list
is a 422.  `target_profile` *without* a source declaration changes
nothing, as before.

**Known limitations**

* Model families ship for the HP / Aruba 2530, the Aruba 2540, and
  the Aruba 2920, 2930F and 2930M on AOS-S (a 2920's names are graded
  `inferred`, except those of the standalone J9729A that a committed
  config proves; so are a 2540's, whose port numbers HPE prints only
  on its faceplate drawings, and the panel of the 2530-8-PoE+ with an
  internal power supply, JL070A, which HPE's guide numbers only by
  its siblings), and for the
  Cisco Catalyst 9300, 9300X, 9200, 9200L, 3850, 3650, 9300L,
  9300LM, 2960-X, 2960-XR, 2960-S, 3750-X and 9500 (UADP 2.0), for
  the Aruba CX 6300, 6200, 6100 and 6000 (a 6000 of revision A is
  graded `inferred`: HPE photographs only its revision B), for the
  Arista 7050X, 7050X3,
  7060X, 7260X and 7280R3, and for the Cisco Nexus 9300 (the first
  generation, and the EX, FX, FX2, FX3, GX, GX2 and H models, the
  9332C and the 9364C), and for the Juniper EX2300, EX3400, EX4300,
  EX4400, EX4600, EX4650, QFX5100, QFX5110, QFX5120, QFX5200 and
  QFX5210, and for the Dell PowerSwitch S5200, Z9100, Z9264F, Z9332F,
  Z9432F, S4100, S4048, S3048, S3248T and N3248TE on SmartFabric OS10
  (each port named whole, in the default port profile on an S4148),
  and for the Cisco NCS 540 (small and large density included), the
  NCS 5501-SE and NCS 55A1-36H, and the Cisco 8201 on IOS XR (each
  port named whole, by the interface type of its top speed), and for
  the MikroTik CRS305-1G-4S+, CRS309-1G-8S+, CRS310-8G+2S+,
  CRS317-1G-16S+, CRS326-24G-2S+, CRS326-24S+2Q+, CRS328-24P-4S+,
  CRS354-48G-4S+2Q+, CRS354-48P-4S+2Q+, CRS504-4XQ, CRS510-8XS-2XQ,
  CRS518-16XS-2XQ, CCR2004-1G-12S+2XS, CCR2004-16G-2S+ and
  CCR2216-1G-12XS-2XQ on RouterOS (each port by its factory name, at
  its full speed), and for the FortiGate 40F, 60F, 70G and 100E (each
  port by the name its port-list prints, in that order: `wan` alone
  where a model has one WAN port, `wan1` and `wan2` where it has two);
  `GET /model-families` is the current list.  A part graded `inferred`
  says why in its caveat.  Everything else goes through target
  profiles, and a device with neither a family nor a profile cannot be
  declared yet.  A Catalyst stack, or a 9500's StackWise Virtual pair,
  has one management interface (`GigabitEthernet0/0`; `FastEthernet0`
  on a 2960-X, 2960-XR, 2960-S or 3750-X), which belongs to no member
  and pairs with the other side's management port, whether that is a
  family's or a profile's.  A
  Catalyst's source switches are read from its `switch N provision`
  lines, but not its network modules: declare the module that is
  fitted.  A 3750-X's C3KX-NM-10G and C3KX-SM-10G are described with
  an SFP+ in each 10G slot, the names Cisco gives their ports at 10G;
  a port that holds a 1G SFP has another name, so with 1G SFP modules
  fitted, declare the bay empty.  A 9500's 40G port broken out into 10G
  ports is not modelled: the `TenGigabitEthernet` names of a breakout
  come back as off-inventory.  Nor is an Arista port broken out into
  lanes: a multi-lane port is listed as one interface, its first lane
  (`Ethernet49/1`), and the names of its other lanes come back as
  off-inventory -- on a 7050X a QSFP+ port runs as four 10G
  interfaces until it is set to 40G.  An MLAG pair is two devices:
  declare each.  A Nexus port broken out into lanes (`Ethernet1/49/1`)
  is not modelled either, and comes back as off-inventory; a vPC pair
  is two devices too.  A first-generation Nexus's uplink module is
  module 2 (`Ethernet2/1`); the 4-port CFP2 module is not offered in a
  93128TX, whose active CFP2 ports Cisco's guide gives two ways.  A
  Junos port's name follows the optic in it (`ge-0/2/0` with an SFP,
  `xe-0/2/0` with an SFP+), and a family names each cage for the
  optic its mode states: a port that holds another optic comes back
  as off-inventory, and so do a lane of a port broken out
  (`xe-0/0/48:0`) and the Virtual Chassis management interface
  `vme`.  A Junos switch that left a Virtual Chassis keeps its member
  id in its names (`ge-1/0/0`): declare it with that id.  An IOS XR
  port's name follows the optic in it as well (`TenGigE0/0/0/0` with
  an SFP+, `GigabitEthernet0/0/0/0` with a 1G SFP), and a family names
  each port by the type of its top speed: a port that holds a slower
  optic comes back as off-inventory, and so does a lane of a port
  broken out (`TenGigE0/0/0/20/0`).  A RouterOS port is listed by
  its factory name, the name an export keeps in `default-name` for a
  port you renamed, and a QSFP port as one link, by its first lane
  (`qsfp28-1-1`): a lane of a port broken out (`qsfp28-1-2`) comes
  back as off-inventory.  A MikroTik model that sets an Ethernet port
  apart for management (`ether1` on a CRS309-1G-8S+ or a
  CCR2004-1G-12S+2XS, `ether49` on a CRS354) has it on its own panel;
  it belongs to no member, and pairs with the other side's
  management port.  So does a FortiGate 100E's `mgmt`.  A FortiGate
  port is listed by its own name, never by the hardware switch
  (`internal`, `lan`) or the FortiLink aggregate a model's defaults
  put it in, whose members are not modelled; and an HA cluster is
  declared as one unit, whose names each unit shares.
* **Only port names are translated.**  An AOS-S config that removes
  ports from VLAN 1 with `no untagged` gets that line back for the
  ports the output tags in some VLAN and lists untagged in none; a
  port another VLAN lists untagged leaves VLAN 1 by that line.  A port
  the source removes and puts in no other VLAN gets no line, and stays
  in VLAN 1 on a factory-default target.  Check VLAN 1 on the result.
* A C9300 config lists the interfaces of every network module the
  chassis could take, whichever one is fitted, plus an
  application-hosting port (whether another Catalyst's does is not
  established: no configuration of one was seen).
  Declared with one module, the other
  modules' interface names come back as off-inventory, and one that
  would land on a paired port is displaced.  The job is `partial`
  although the model is right, because netcanon cannot yet tell these
  names from a wrongly declared model.
* What is "a port the config uses" depends on how well the source
  codec tells a port from a logical interface.  Loopbacks, tunnels,
  SVIs and LAGs are left out, and so is a name only a route or a DHCP
  pool mentions unless the codec recognises it as a port (IOS-XE's
  `Dialer1` is not one; `Null0` in the route that discards is no name
  at all).  Some firewall pseudo-interfaces the codec does not
  classify are still reported as off-inventory.  (Up to 0.8.2 so was
  an `interface Null0` stanza, a common hardening stanza on IOS, and
  an IOS-XE VRRP `track <object number>` was read as a port name.  The
  null interface is no port now, and its stanza is a row of
  `dropped_tier3_sections` where it sets something.)
* A source config that spells a port another way than the device
  prints it (`gigabitethernet1/0/1`, `Gi1/0/1`) is not matched to the
  model: every such name is off-inventory.  A real `show
  running-config` prints the full name; a config built from a
  template may not.
* **RouterOS: a name and a move.**  A port you had named is paired
  by its factory name and, between two RouterOS configs, keeps your
  name while its hardware moves; onto any other vendor it takes the
  name of the port it was paired with.  An entry of
  `port_rename_map` is keyed by the name the CONFIG uses for the
  port — yours, where you gave one.  With devices declared an entry
  keyed by the factory name of such a port is taken for it; without,
  it matches nothing and is ignored with a warning.  Whether an
  entry's target is a move or a name is decided from the declared
  target's port list and from nothing else: `sfp1` names the port on
  a device that has no `sfp1`, and the plan says in a line that it
  was taken as a name.  A name you gave a port that is itself a port
  of the target is not kept — there it could only be that port — and
  the port takes its paired port's name.  If the config calls one
  port by the name another port of the source device still has, or
  looks two interfaces up by one factory name, no pairing is made at
  all.  **Without devices declared an entry never moves a port**: it
  names it.  The output then finds the port by the factory name it
  had: a `set [ find default-name= ]` line's, or the port's own name
  where that is one a MikroTik device gives a port (`etherN`, `sfpN`,
  `comboN`, `sfp-sfpplusN`, `sfp28-N`, the QSFP lanes; whole and in
  lower case).  A port known only by a name of yours, with no such
  line, has none recorded, and naming it renders a lookup by the new
  name (`set [ find name=WAN ]`), which matches no port — declare
  both devices, or add the port's `/interface ethernet` line.
* A RouterOS port named so that it reads as another port (a bridge
  called `sfp-sfpplus1`) is translated by that reading, as it is
  without devices declared, and is displaced if that puts it on a
  port of the target.  And a port named so that it reads as a LAG, a
  VLAN, a bridge or a loopback is paired as the port it is, but the
  RouterOS renderer goes by the shape of the name: for `bond1` or
  `bridge1` it writes no line for the port, and for `vlan10` a VLAN
  interface on another port — with or without devices declared.  The
  job lists such a port (`unbound_ports`: with devices declared the
  plan's, without them the job's) and is `partial`; give the port
  another name in `port_rename_map`.
* A port the mapping placed that the config names only as a LAG
  member or in a route has no line of its own in RouterOS output.
  Naming it in `port_rename_map` writes the name where the port is
  referenced and nowhere else; the plan lists it (`unbound_ports`)
  and the job is `partial`.  Give such a port a port of the target,
  not a name.  A port with NO place that you keep under a name is
  written the same way — into `slaves=` or `gateway=`, defined by
  nothing — and that is said in a line of the plan, not in
  `unbound_ports`: the job is `completed`, because keeping it was
  your decision.
* A RouterOS LAG's members (`slaves=`) are cut at a comma, and a
  route's next hop (`gateway=`) at a comma, an `@` or a `%`, so a
  name that holds one is pieces there, whether or not the port has
  an interface.  (White space no longer cuts either: a list that
  holds it is written as a string, and read back whole.)  A placed
  port under such a name is reported (`a,b`, `,a`, `a%b,c`), whether
  or not a line of its own finds it.  It is not where no piece of
  the name is read back as a name — a next hop that holds an `@` not
  followed by `main` (`@a`, `x@a`: what follows is read as a routing
  table, and a route of a table other than `main` is left out) — nor
  where the name has a line break in it: the entry of a port with no
  interface is then listed in `off_target` only, and a next hop by a
  port that has one is not reported at all.
* **A Junos next hop that names a unit with no interface of its own
  is not followed** across vendors when the interface moves
  (`next-hop et-0/0/24.7` beside an `et-0/0/24` with no unit 7).  The
  plan lists the route (`stale_next_hops`) and the job is `partial`.
* **A name shaped like a port's does not make a port.**  A VLAN
  interface, a loopback, a tunnel or a bridge that a FortiOS or
  RouterOS config states as one is no port, whatever its name reads
  as (`DMZ`, `MGMT`, `port9`, `ether9`): it keeps its name, with its
  address, and is listed in `untranslated_ports` until an entry gives
  it a name of the target.  Where that kept name is a port's on the
  target (`mgmt` on AOS-CX) a warning says that the output configures
  that port.  Where a port of the source has that name in the output,
  or the declared target device has a port of it, the port keeps the
  name: the interface is left out and listed, and a comment line of
  the output says what it held.  Up to 0.8.2 such an interface was written on a port of the target.
  The stock `fortilink` aggregate is
  a LAG, whatever its name reads as: it keeps its name, with its
  address, and is listed in `untranslated_ports` until an entry gives
  it a LAG name of the target.
* A **sub-interface** follows its parent port, with its unit, and
  is dropped with a port that is dropped — between two configs of
  the same codec and across vendors (`GigabitEthernet1/0/1.100` onto
  Junos is `unit 100` of the port its own port was paired with).
  What the target makes of `<its port>.<unit>` is the target's: a
  platform with no routed sub-interface still gets an interface of
  that name, without the tag (a Junos unit onto AOS-S is `1.54`,
  which is no name of an AOS-S port — there a tagged routed
  interface is a VLAN), in a job that is `partial` because the
  validation details list the tag.  Map such a unit by hand.  Two
  cases to look for.  A unit with **no tag read from the source** (a
  line the parser did not read, or a config that states none)
  leaves the validation nothing to list, on any target: the unit is
  written under `<port>.<unit>` with no VLAN.  It is recorded in
  `untagged_units` — the plan's with devices declared, the job's own
  without (section D1) — the job is `partial` until you name it,
  and a line of the plan, or a warning, says which units.  Between
  two configs of ONE vendor none of that is said: the unit and its
  tag, or its lack of one, are as the source has them.  OS10 reads
  `encapsulation dot1q <id>` where a text states it (Dell's guides
  document no OS10 sub-interface); its renderer writes no tag, so
  OS10 onto OS10 is `partial` for a tag the text states, and the
  validation details list it.
  **VyOS, FortiOS and OPNsense write the source's own tag**, where
  the number in the name was once taken for it (or, onto OPNsense,
  no tag was written): IOS `GigabitEthernet0/0/1.54` with
  `encapsulation dot1Q 300` is `vif 300` onto VyOS, whose vif's
  number IS its tag (so the unit number 54 is not kept, and two
  units of one port with one tag are one name, listed in
  `fused_ports`), `set vlanid 300` onto FortiOS and a `<vlan>`
  device of tag 300 onto OPNsense, each on the port the name is a
  unit of.

  Not followed across vendors: a unit of a **loopback** or of a
  **management port** (a Junos `lo0.5` is the loopback of a routing
  instance, and is the target's loopback 5, `Loopback5`) — a
  management port by its name (EOS `Management1.5`) or by
  what its config says of it (the Catalyst port in `Mgmt-vrf`,
  whose name reads as any other port's); a unit of a port the
  source codec's classifier does not know
  (a channelized Junos `xe-0/0/6:2.10`), which stays under its
  source name; a reference to Junos unit 0 (`ge-0/0/1.0`), which is
  the port itself on every other platform, and an interface
  numbered 0 (a hand-written `interface Gi0/0/1.0`, or `.00`), which
  stays under its source name; a name that ends in more than ten
  digits, which no platform numbers a sub-interface with and which
  stays under its source name too; and a VLAN
  interface that
  is only NAMED like a unit (FortiOS `port1.55`, RouterOS
  `ether1.55`), which is a name of its own.  Between two configs of
  one codec each of these keeps its name, and a unit of a LAG or a
  loopback (`ae0.100`, `lo0.5`) follows an entry for its LAG or
  loopback.  Where names have no letter case a unit typed in
  another case than its port (`gigabitethernet0/0/1.54`) is still
  that port's unit.  With devices declared that one is not counted
  as having followed, and neither is a unit of a unit
  (`ge-0/0/1.54.2`): each is listed as a name the declared device
  does not have, and asks for a decision.  The plan says of each
  that it moved with its port, where to, and why it does not vouch
  for it (`unvouched_units`, a line of the plan, and the unit's row
  in the rename modal).  Name the unit in the port map, or drop it.
* netcanon does not know whether a model has an out-of-band
  management port.  A source management port with no management port
  in the target model is therefore always left for you to decide,
  even where the translation kept it.
* On an AOS-S module with HPE Smart Rate ports (JL081A), whether a
  port supplies PoE depends on the chassis.  The inventory lists those
  ports without PoE and says so; a PoE warning about one of them is
  not reliable.
* A dropped port can leave a LAG with no members.  The plan names the
  LAG (`emptied_lags`); the VLANs that refer to it are not cleaned up.
  A static route that names a dropped port is removed whole rather
  than kept with its next hop alone; the plan lists it
  (`lost_routes`).
* Not modelled: modular chassis, breakout lanes, ports a stack uses
  as its links (which carry no configuration on the real device), a
  stack of two families' models, and a Juniper Virtual Chassis Fabric
  (see [`vendors/juniper_junos.md`](vendors/juniper_junos.md) for how
  to translate a config of one).
* The pairing is a starting point.  Two switches of the same shape
  pair exactly; a switch onto a firewall, or onto a device with a
  different mix of port types, needs a human look.
* **The stack's own configuration** (`stacking`, `vsf`, member
  provisioning, and the `oobm` block, per-member addresses included)
  is not translated.  Only the port names are made right.  The job
  lists it among the sections it did not translate
  (`dropped_tier3_sections`): each AOS-CX `vsf` line and each
  Catalyst `switch N provision`, `switch N priority`, `stack-power`
  and `stackwise-virtual` line whole, and an AOS-S `stacking`, `vsf`
  or `oobm` stanza by its word alone (a member's lines in it carry
  the member's MAC address).  Where the stack is declared from a
  model family, the plan's `caveats` say so too.
* An AOS-S config defines a LAG as `trk1` and lists it in a VLAN as
  `Trk1`.  That is one LAG and one name, `trk1`, as a key of a rename
  map — a key in another letter case (`Trk1`) reaches it too, with
  or without devices declared — in `source_other_names`, and in the
  rename modal, where it has one row.  Onto another vendor it has
  its one entry in `port_renames` too.  Between two AOS-S configs
  the LAG is not renamed, so it has none there, and its row is
  under *Other names in the config*.
  A HARDWARE port typed in two letter cases (`A1` in one
  VLAN, `a1` in another, which no device prints) is still two names:
  an entry for one leaves the other as it was, and the job says so
  (`... are one name on aruba_aoss, written in more than one letter
  case, and do not end together`).  Give both the same entry —
  through the API.  The rename modal shows the two spellings as two
  rows; onto another vendor, with no target device chosen, it
  counts two rows on one target as a collision and will not apply.
  That holds for a name typed in two letter cases on any platform
  without letter case (an IOS-XE route that names `loopback0`
  beside `interface Loopback0`).
* A key of a rename map is the name the config uses for the port.
  Where the source platform's names have no letter case — every
  vendor but FortiOS and RouterOS — a key in another letter case is
  taken for that name, when the config writes the name one way and
  that spelling has no entry of its own.  A TARGET written in another
  letter case is the same port on a target without letter case: two
  source ports sent to `Trk1` and `trk1` on AOS-S are on one LAG, and
  the job says so.

### H. Config size limits (a job that says `refused:`)

A few characters of a config can stand for a great deal: `2-4000` is
thousands of VLAN ids, `all` is every one, and every trunk that allows
every VLAN is a member of every VLAN.  So Netcanon counts what a
config makes, and refuses past a limit rather than spend the memory.
It also gives each request a time limit.

**What you see.**  The job is `failed`, its error begins `refused:`,
and the sentence names what was large, how large, and the limit:

> refused: reading the config as aruba_aoss would make 9,009 or more
> different ports named by port ranges; the limit is 8,192 (counted
> over 9 ranges; the last one read: 8009-9009).  This server runs with
> the 'standard' config size limit.  To allow more, set
> NETCANON_CONFIG_LIMITS=large (or unlimited) in its environment and
> restart it; in the desktop application, choose Preferences... ->
> Config size limit.

The migrate page shows it in the red banner; the sanitise page shows
it under the form (the API answers 413); `detect-deployment` still
proposes the device, and says in a note why it could not check the
proposal against the port names; the command line prints it and exits
2.  The job also carries it as data (`refusal`: the limit, how many
were asked for, the limit's number), for a client that must tell "too
large for this server" from "could not be read".  "or more" means the
count stopped at the limit: the whole number is larger.

**One other refusal is not about size.**  A server set to `small` works
on one request that reads config text at a time (below).  A request that
waited its whole time behind another is refused too, and says so:

> refused: the server works on one config at a time, and was busy with
> another for the 20 seconds this request may take; this request was not
> started and its config was not read.  Send it again.  This server runs
> with the 'small' config size limit, the one the public demo uses.  A
> Netcanon you run yourself does not make one request wait for another
> by default.

Nothing is wrong with the config: send it again.  The job's `refusal`
has `at_once` as its limit; the sanitiser and `detect` answer **503**
with `Retry-After` (not 413, which is "too large" and would be the same
answer the next time); `detect-deployment` proposes nothing and gives
the sentence as its note.

A request that got its turn after a wait, and then ran out of time, is
busy too.  It is not told that it was slow; it says how long it waited:

> refused: the server works on one config at a time, and this request
> waited 17.5 seconds for its turn; what was left of the 20 seconds it
> may take was not enough, and it was stopped before reading the config
> as cisco_iosxe_cli began.  Send it again.  This server runs with the
> 'small' config size limit, the one the public demo uses.  A Netcanon
> you run yourself does not make one request wait for another by
> default.

It is answered as the one above is: `at_once` in a job's `refusal`, 503
with `Retry-After` from the sanitiser and `detect`.  (A request that did
not wait and ran out of time is refused for its time: `seconds` in a
job's `refusal`, 413 from the sanitiser.)

Two answers come from the server before any handler runs, and are the
same on every endpoint that reads config text -- the seven that return
a job too, since there is no job to make of a request nobody read:

* **503 with `Retry-After`**, at once, to a request that arrives while
  as many are in flight as may work and wait.  Its body is not read.
  The detail is the busy sentence: "... and 2 more were already
  waiting their turn; this request was not started and its config was
  not read.  Send it again. ..."
* **408**, to a request whose body has not arrived inside the time a
  request may take: "... the request passed the 20 seconds it may take
  while its body was still arriving, and was stopped ..."  The
  connection is closed.

**The limits.**  One setting chooses a column by name.

| Limit | What is counted | `small` | `standard` | `large` |
|---|---|---:|---:|---:|
| `vlan_ids` | VLAN ids that lists and ranges name (`2-4000`, `all`, `except 7`); the 4,094 of a trunk that states no allowed list, where that is every VLAN (IOS-XE, NX-OS, EOS, AOS-CX); on AOS-S, one for each VLAN a port is tagged in (never more than the `memberships` those lines are) | 1,048,576 | 16,777,216 | 67,108,864 |
| `memberships` | one port in one VLAN's port list, or in one LAG | 50,000 | 1,000,000 | 4,000,000 |
| `ports` | different ports that port ranges name; ports that only a VLAN's or a LAG's list names | 2,048 | 8,192 | 32,768 |
| `interfaces` | interface records, wherever one is made | 2,500 | 50,000 | 200,000 |
| `routes` | static routes, wherever one is made; a RouterOS route with a list of gateways is one for each gateway | 50,000 | 500,000 | 2,000,000 |
| `copies` | entries a Junos `interface-range` copies onto its members; statements a Junos group's wildcard gives to each name it matches, and a Junos group applied below the top level to each level that names it; lines an OS10 `interface range` of Ethernet ports is written out as, for each of its ports; lines of an NX-OS port profile or an IOS-XE interface template, for each interface that takes it | 10,000 | 100,000 | 400,000 |
| `words` | words of set commands written out from block-form Junos, or from a Junos set line's bracket list | 250,000 | 4,000,000 | 16,000,000 |
| `text` | characters of an output; of the nested blocks VyOS set lines are written out as | 8,000,000 | 64,000,000 | 256,000,000 |
| `seconds` | the time one request may take | 20 | 120 | 600 |

`unlimited` is no limit and no time limit.

**Nor is a number read past Python's limit, under any setting.**  A
text that holds a run of more digits than Python converts to a number
(4,300 digits by default) is refused in words, naming the line --
`parse failed: <codec>: line <n> holds a run of more than 4,300
digits ...` -- and a port map whose target holds one fails the job at
render, naming the field.  It is not a size limit: `unlimited` does not
lift it (see [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md#the-job-says-a-line-holds-a-run-of-more-than-4300-digits)).

**Requests at once.**  Every limit in the table is for one request.
Under `small` the server also works on 1 request that reads config
text at a time: a second waits its turn (inside its own 20 seconds), at
most 2 wait, and one more is refused at once as busy.  A request is
counted when its headers arrive, so that one more is refused before
its body is read; and its 20 seconds run from then, for all of it --
the body to arrive, the turn, the work, and the answer to be read.
**Under `small` an answer has the request's seconds to be read in**:
one that has not gone out by then is abandoned and its connection
closed, however much of it was left (a client that reads, however
slowly, is not cut before that).  A translation or a sanitised text
that is ready only after them is not sent: the request is refused, as
busy (HTTP 503) or for its time (HTTP 413).  A server started with `netcanon
serve` on Linux also has the system end the connection of a client
that has taken nothing for that long.  `standard`,
`large` and `unlimited` limit no requests at once.  Pages, `/health`
and endpoints that read no config text never wait; neither does the
command line.

| Platform | Default | How it is set |
|---|---|---|
| Web, Docker, pip | `standard` | `NETCANON_CONFIG_LIMITS=small\|standard\|large\|unlimited` in the environment or `.env`; restart.  A value that is none of the four stops the server at startup |
| Desktop | `standard` | **Preferences... -> Config size limit** (Standard / Large / Unlimited); restart |
| Command line | `standard` | `netcanon sanitize --limits <name>`, else `NETCANON_CONFIG_LIMITS` |
| Public demo | `small` | Not yours to set: the sentence says so, and says what a Netcanon you run yourself allows.  One request at a time |

**Where the `standard` numbers come from.**  `vlan_ids`: 4,096 ports
that each allow every VLAN.  `memberships`: about three times the most
(port, VLAN) pairs a vendor verifies on one device.  `ports`: about
three times the most ports one system has.  `interfaces`: room for a
router with tens of thousands of sub-interfaces.  `routes`: room for
a config that states hundreds of thousands of static routes.
`seconds`: the
slowest honest request the other limits admit takes seconds on half a
CPU, not minutes.  Every real capture this project holds is far under
the `small` limits.

**What is refused that is real**, so that nobody finds it later:

* Under `standard`: more than 4,096 ports that each state `all`; more
  than a million kept memberships; and an output of more than 64
  million characters — which a few thousand ports that each allow
  every VLAN are when the target writes every id (IOS-XE, EOS: about 19
  KB a port; Junos, NX-OS, AOS-CX and Dell OS10 write a range).  Use
  `large`, or `unlimited` for a config you know.
* Block-form Junos is counted in the words of the set commands it is
  converted to.  The same config pasted as `show configuration |
  display set` is not converted, and is not counted in words.  A set
  line's bracket list (`vlan members [ A B ]`) is one statement a
  value, each with the line's path, and is counted in words too.
* Under `small` (the demo): a switch with more than 256 ports that each
  state `all`, or more than 50,000 memberships.
* **A RouterOS route with a list of gateways is a route for each
  gateway**, and is counted in `routes` as its routes are made: a list
  of more than 50,000 gateways under `small` is refused before one of
  them is ("would make 50,001 or more static routes; the limit is
  50,000 (at: <destination>)"), and so are lines whose lists add up to
  more.  A route of the other platforms is a line, and is counted once
  the parse is done: two megabytes of them are fewer than `small`
  allows.
* **A trunk with no allowed line counts as one that states `all`** on
  IOS-XE, NX-OS, EOS and AOS-CX, where such a trunk carries every VLAN
  (on AOS-CX: a `vlan trunk native` line and no `vlan trunk allowed`).
  A chassis whose every port is a trunk with no list is counted port by
  port like one that writes `all` on each, and the sentence names the
  last such trunk: "... the last one read: a trunk with no allowed list,
  which is every VLAN: GigabitEthernet1/0/257".  On Dell OS10 and Junos
  such a trunk carries no VLAN and counts as nothing.

**What the limits do not bound** — requests in flight under every set
but `small`, how many connections a client opens and leaves open, the
size of an answer, a renderer that runs long, and records no limit
counts (addresses, users, DHCP pools) — is in
[`SECURITY.md`](../SECURITY.md) "Input Validation — Config Text".

---

## Backup-side limitations

The backup concern is architecturally simpler — connection happens
via SSH (Netmiko or Paramiko) with vendor-specific paging
controls.  Operator-visible failure modes:

* **`422 Unknown type_key(s)`** — `POST /api/v1/backups` validates
  every device's `type_key` against the loaded definitions; unknown
  keys reject with a 422 listing both the offenders and the loaded
  set.
* **`type_key` filename grammar** — definition load-time validator
  in [`netcanon/definitions/schema.py`](../netcanon/definitions/schema.py)
  rejects any `type_key` containing `_` or `.`.  The file-store
  filename grammar is `{type_key}_{safe_host}_{timestamp}.{ext}`
  and underscores or dots inside `type_key` make round-trip
  parsing ambiguous.
* **Connection failures** — surfaced on the per-device row of the
  backup-job result with the exception class name and message.
  Mocking is at one factory: `get_collector` (AGENTS.md hard rule).
* **Probe non-match** — backup-side code does not auto-detect
  vendors; the operator declares `type_key` per device.  Migration
  has its own auto-detect probe (see
  [`migration_detect.py`](../netcanon/services/migration_detect.py)).
* **Cisco paging** — Cisco devices use SPACE-injection via
  `connection.cisco_more_paging: true` in the YAML definition.
  AGENTS.md hard rule: never replace this with `terminal length 0`.

---

## Round-trip vs. cross-vendor

Two distinct fidelity surfaces, often confused:

* **Round-trip** — `parse(render(parse(raw))) == parse(raw)` for the
  **same** vendor codec.  The cert harness's primary invariant.
  Per-codec status in
  [`../tests/fixtures/real/RESULTS.md`](../tests/fixtures/real/RESULTS.md).
* **Cross-vendor / cross-mesh** — every-source by every-target pass
  through the canonical bridge.  The audit matrix lives at
  [`../tests/fixtures/real/CROSS_MESH_RESULTS.md`](../tests/fixtures/real/CROSS_MESH_RESULTS.md)
  (Phase 1: mechanical drift) and
  [`../tests/fixtures/real/PHASE4_RECONCILIATION.md`](../tests/fixtures/real/PHASE4_RECONCILIATION.md)
  (Phase 4: classified into ALIGNED / CODEC_BUG /
  EXPECTED_LOSSY / EXPECTED_UNSUPPORTED / METHODOLOGY_ISSUE_under /
  METHODOLOGY_ISSUE_over / STRUCTURAL_ONLY / TRIVIAL_EMPTY).

A codec can be round-trip clean and still drop fields cross-vendor
(`/snmp/v3-user` is valid SNMPv3 on Cisco CLI source, but the
NETCONF target codec doesn't implement render).  Both numbers
matter; the matrix is honest about both.

---

## Cross-paradigm exceptions

* **`cisco_iosxe` (NETCONF) is a Phase 0.5 stub.**  The render path
  emits `openconfig-interfaces` (with each interface's MTU,
  sub-interfaces and VRRP groups) and the v1/v2c SNMP and the time
  zone of the native model only.  Its capability matrix declares the gap — every other
  canonical surface is `unsupported`.  Operators who need full NETCONF output should use
  the CLI sibling (`cisco_iosxe_cli`) which renders complete config
  text.
* **OPNsense SNMPv3 is not translated.**  The os-net-snmp plugin's v3
  users are neither read nor written; the codec
  declares `/snmp/v3-user` unsupported and lists `"snmpv3"` in
  `unsupported_rename_categories`.
* **MikroTik does not accept foreign hashes.**  RouterOS rehashes
  the supplied password itself, so `_user_secrets._TARGET_ACCEPTS`
  permits only `plaintext` for `mikrotik_routeros`.  Cross-vendor
  hashes always trigger a review comment.
* **A static route that states no distance is at its platform's
  default, and the defaults differ.**  5 on Junos, 10 on FortiOS, 1
  on IOS-XE, NX-OS, IOS XR, AOS-CX, AOS-S and VyOS.  A route that
  states none is written with none, at the target's default, where
  no other next hop of its destination states one.  Beside one that
  does, it is given the SOURCE platform's default when it is parsed
  and written at that, so the backup stays the backup: an IOS-XE
  `ip route` with no distance beside a floating route of distance 3
  is written on Junos at preference 1 beside 3.  Where no vendor page
  that could be read states the default (EOS, OS10, RouterOS),
  nothing is filled in, and such a next hop is written at the
  target's default (a known limitation in the CHANGELOG).
* **An interface's MTU counts different bytes on different
  platforms.**  The tree holds the payload, the largest IP packet:
  the number IOS-XE, NX-OS, EOS, AOS-CX, RouterOS, FortiOS, VyOS and
  OPNsense state.  A Junos media MTU and an IOS XR `mtu` count the
  14-byte Ethernet header as well, and 4 bytes more for a tag; a Dell
  OS10 link MTU is a frame, taken as 22 bytes more.  So IOS-XE `mtu
  9000` is written Junos `mtu 9014`, and OS10 `mtu 9216` is IOS-XE
  `mtu 9194`.  A loopback, a tunnel, or a name the codec's classifier
  does not read is copied as it stands.  AOS-CX takes 9198 bytes at
  most and EOS 9214: a larger size is written as that, under a
  `! review:` line that names the source's, and the job is `partial`.
  ⚠️ Up to 0.8.2 the number was written as it stood, a line the switch
  refuses.  On the other platforms the largest differs by model and is
  not checked.  The IP MTU (`ip mtu`,
  `family inet mtu`) is another field (next).  The vendors' sentences are in
  [the vendor reference](vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md).
* **An IP MTU of its own is carried where the target has one.**
  IOS-XE and AOS-CX `ip mtu`, IOS XR `ipv4 mtu` and Junos `family
  inet mtu` state the largest IP packet apart from the MTU; the
  tree holds it as `ip_mtu` where it is not the payload, and those
  four write it as their own statement.  AOS-CX's IP MTU stays 1500
  under a raised `mtu` unless `ip mtu` says otherwise, so a port
  that sends jumbo IP packets elsewhere is written `ip mtu` there,
  and an AOS-CX port with `mtu 9198` alone is an IP MTU of 1500
  elsewhere.  NX-OS, EOS, RouterOS, FortiOS, VyOS and OPNsense have
  one MTU: an IP MTU with no MTU beside it is written as that MTU,
  and one beside a different MTU is lost, and the job's report says
  so (`/interfaces/interface/config/ip-mtu-beside-mtu`, lossy).
  OS10 writes none (lossy); AOS-S and the IOS-XE NETCONF codec
  declare it unsupported.
* **An IPv6 MTU of its own is carried where the target has one.**
  IOS-XE and IOS XR `ipv6 mtu` and Junos `family inet6 mtu` state
  the largest IPv6 packet apart from the MTU; the tree holds it as
  `ipv6_mtu` where it is not the payload, and those three write it
  as their own statement.  A target with one MTU (NX-OS, EOS,
  RouterOS, FortiOS, VyOS, OPNsense) writes it as that MTU where the
  tree states no payload and no IP MTU, and where it states another
  the IPv6 MTU is lost, and the job's report says so
  (`/interfaces/interface/config/ipv6-mtu-beside-mtu`, lossy).
  AOS-CX, OS10, AOS-S and the IOS-XE NETCONF codec write none
  (unsupported).  ⚠️ Up to 0.8.2 IOS-XE and IOS XR `ipv6 mtu` were
  not read, and a Junos unit's `family inet6 mtu` was read as the
  unit's MTU, and so written for IPv4 as well.
* **A VLAN's label on a target whose VLAN has only a name.**
  OPNsense, RouterOS and FortiOS name a VLAN after its interface
  (`vlan0.10`, `vlan10`, `VL_10`); the label an operator typed (an
  OPNsense `<descr>`, a RouterOS `comment=`, a FortiOS `alias`) is
  the VLAN's description.  Onto
  `cisco_iosxe_cli`, `cisco_nxos`, `arista_eos`, `aruba_aoss`,
  `juniper_junos` and `dell_os10`, which write one label for a VLAN
  (on OS10 its SVI's `description`), a VLAN whose
  name is only an interface's, or empty, is written with its
  description as its name (`name USER VLAN`; EOS writes `USER_VLAN`,
  having no white space in a name, and Junos quotes it:
  `set vlans "USER VLAN"`).  A name of the VLAN's own is kept, and a
  description beside it is listed as a loss -- save on `juniper_junos`,
  which writes it beside the name (`set vlans OFFICE description
  "Second-floor"`).  On `dell_os10` an SVI
  with a description of its own keeps it, and the VLAN's name is in
  a `! review:` line of its stanza (`/vlans/vlan/name`, lossy).
  `aruba_aoscx` and `opnsense` write both.  Onto `fortigate_cli` and
  `mikrotik_routeros`, whose VLAN is an interface, the label is the
  interface's alias or `comment=` where the interface states no
  description of its own (`vlan_labels`): an IOS-XE `name USERS`
  beside an `interface Vlan10`.  Where it states one, the
  interface keeps it and the label is in a `# review:` line beside
  it (`/vlans/vlan/name` and `/vlans/vlan/description`, lossy).
* **Aruba AOS-S DHCP pools.**  As a source, a `dhcp-server pool` is
  read where the switch's server is enabled (`dhcp-server enable`;
  HPE: the server defaults to disabled), on the `Vlan<N>` whose
  subnet is its network and whose stanza states `dhcp-server`, or on
  no interface for a pool that serves relayed clients.  A pool of a
  server that is not enabled is a `disabled:` row, and a pool the
  server discards (neither a network and a range nor a static
  binding) an `incomplete:` row; every range is read; a second
  router, a static binding, an option and a setting of the server are
  rows.  As a
  target, a pool is written as a `dhcp-server pool` stanza, served by
  the VLAN whose stanza holds an address of its network; a pool on an
  interface no VLAN stanza of the output stands for (a routed port, a
  bridge, an OPNsense zone's port) is
  served only to clients a DHCP relay forwards to it, and a review
  line says so.
* **An IOS-XE pool is on one interface in the tree.**  An IOS-XE
  pool's subnet can be on more than one interface; the tree holds
  one, so the first is kept, and a row of the sections not translated
  says so.  Every run a pool hands out is read (an exclusion in the
  middle of its network leaves it several).  A manual binding
  (`host`) and an option are rows too.  An exclusion for a pool in a
  VRF is written `ip dhcp excluded-address vrf <name>`, a form
  Cisco's community answers give for IOS XE 17.6 and later and its
  configuration guide does not: a `review:` line above it says so.
* **A trunk's allowed list means what it says.**  On a trunk an
  empty list is NO VLAN, a list of every id (1-4094) is EVERY VLAN,
  and any other list is the list.  A trunk that states no allowed
  list is read as what its platform does with one: every VLAN on
  `cisco_iosxe_cli`, `cisco_nxos`, `arista_eos` and `aruba_aoscx`;
  no VLAN on `dell_os10` and `juniper_junos`.  Each target writes
  its own form: `switchport trunk allowed vlan none` and, for every
  VLAN, a trunk with no allowed line on IOS-XE, NX-OS and EOS;
  `vlan trunk allowed all` on AOS-CX; `vlan members all`, or no
  members, on Junos; no allowed line for no VLAN on OS10; the VLANs
  that tag the port on AOS-S.  Release 0.7.7 and earlier had one
  value, an empty list, for all three statements, and a trunk that
  allowed no VLAN came out allowing every VLAN on four targets:
  check any trunk translated then whose list is empty or absent on
  either side.  These limits remain, each written in the output or
  here:
  * **AOS-CX cannot be told "no VLAN".**  A trunk with no allowed
    VLAN carries every VLAN there.  For a source trunk that allows
    none, neither `vlan trunk` line is written and a `! review:`
    line in the stanza says what the source said.  The job does not
    report it: list the VLANs the port is to carry, or shut it down.
    What is written is a switched port with no `vlan` line, taken
    here to be an access port in VLAN 1 by the switch's default;
    that default is not established here from a vendor's page.
  * **OS10 cannot be told "every VLAN".**  It has no word for it,
    its VLAN ids end at 4093, and a VLAN must exist before a port
    is put in it.  A trunk of every VLAN is written `switchport
    trunk allowed vlan 1-4094` under a `! review:` line: replace
    the range with the VLANs the switch has.  A list that is not
    every VLAN is written as it stands with no such line, though it
    can name an id past 4093 (`2-4094`) or a VLAN the output does
    not declare.
  * **AOS-S cannot be told "and any VLAN made later".**  A trunk of
    every VLAN is tagged in each VLAN the output declares, and
    nothing in the output marks that more was meant.
  * **A port mode other than access, trunk, Q-in-Q and dynamic is
    not translated.**  The tree holds a port's mode as access or
    trunk, and as `dot1q-tunnel` (IOS-XE CLI, NX-OS, EOS) or `dynamic
    auto` / `dynamic desirable` (IOS-XE CLI) where the source has it.
    An IOS-XE CLI, NX-OS or EOS port in another mode (`private-vlan
    host`, `fex-fabric`, `tap`, `tool`) is named in one row of the
    job's Tier-3 sections.  The IOS-XE and NX-OS ports are written in
    no mode, and on most targets in no VLAN; an EOS one is read
    without its mode line, an access port where it states an access
    VLAN.
  * **A Q-in-Q port or a port that negotiates is written as one only
    where the target has the mode.**  A Q-in-Q port is written as
    one, its outer VLAN the access VLAN, on IOS-XE CLI, NX-OS and
    EOS, and a port that negotiates on IOS-XE CLI.  AOS-CX, AOS-S,
    OS10 and Junos (and NX-OS and EOS for a port that negotiates)
    write the port in no mode under a review line, and the job is
    `partial`; the targets whose matrix declares the switchport mode
    `unsupported` say so in the validation report.
  * **`none` on an access port, or one in no mode, is dropped.**
    On such a port an empty list and no list are one value, and no
    line is written for it, same vendor included; on a Catalyst a
    port in no mode is in `dynamic auto`, and carries every VLAN if
    it negotiates a trunk.  A VLAN drop that empties the list kept on
    such a port gives no line and no warning.  A port that states
    `dynamic auto` or `dynamic desirable` keeps its `none`: its list
    means what a trunk's means, written `none` on IOS-XE CLI and on
    NX-OS and EOS, and a drop that empties it is said.
  * **On a port that is not a trunk, `add` and `remove` start from
    nothing.**  `cisco_iosxe_cli`, `cisco_nxos` and `arista_eos` keep
    a trunk line on a port that does not say `switchport mode trunk`
    (no parser takes such a line for a trunk), and write it back
    when that platform is the target.  An `add` or a `remove` on such
    a port's first allowed line is read from an empty list, not from
    the platform's list of every VLAN, so a `remove` alone writes no
    line: should the port become a trunk, it carries more than the
    source would.
  * **A trunk whose list is stated where the parser does not read it
    is a trunk of every VLAN:** a port that takes its list from an
    `inherit port-profile` (NX-OS) or a `source template` (IOS-XE)
    the text does not define (a row names it; a profile the text
    defines is read), and a port-channel member that states the mode and no list
    where its port-channel states no mode or has no stanza.  (A
    member of a port-channel that states its mode carries the
    port-channel's list.)  Check `vlan members all`, OS10's
    `1-4094` and AOS-S tags on such a port.
  * **A stanza met twice is one interface.**  From IOS-XE CLI, NX-OS,
    OS10, AOS-CX, IOS XR and EOS the lines of an interface are applied
    in the order they stand, whichever stanza they are in, and the
    output has one stanza.  Up to 0.9.0 the first five wrote a stanza
    for each, and a target that writes one stanza a name (FortiOS,
    VyOS, AOS-S) lost what the second one states, in jobs that said
    `completed`.  From those five, three things are not applied, and
    each has a row and makes the job `partial`: a `no interface` or `default interface`
    after the stanza (the output still has what stands ahead of it);
    an interface that is also written by a short form of its name
    (`Gi1/0/1` beside `GigabitEthernet1/0/1`: two stanzas in the
    output); and a second VRF (the output has the last one, with the
    addresses stated ahead of it, which some devices remove with the
    change).  An EOS port that states two VRFs has that row too, and
    `vrf <name>` and `vrf forwarding <name>` with one name are one VRF.
    An `interface range` over a port that has a stanza too is
    not applied to it (from OS10 it is).
    FortiOS and AOS-S as sources still make a record of each `edit`
    or stanza.
  * **A port in both layers is said, not settled.**  A port that
    states a switchport mode or a VLAN, and an address, a DHCP client
    or a VRF as well, has a row that names it, and the job is
    `partial` (from IOS-XE CLI, NX-OS, EOS, OS10, AOS-CX and Junos).
    The output has what the target can write of the two; which one
    holds on the source is not read.  A port that says `no switchport`
    is routed and has no such row, and neither has a VLAN interface, a
    loopback, a management port, a sub-interface that states its tag or
    a switched Junos port in a layer-2 instance (`mac-vrf`).
    From AOS-S a port with an address that a VLAN lists has no row:
    whether the switch itself prints that has not been read.
* **A trunk's allowed list holds its native VLAN.**  The list is
  what the trunk carries, the native VLAN among them, and a native
  VLAN the list leaves out is stated and not carried.  The platforms
  do not all write it that way: `cisco_iosxe_cli`, `cisco_nxos`,
  `arista_eos`, `aruba_aoscx` and `juniper_junos` have a native line
  of its own beside an allowed list that may name the VLAN or leave
  it out; on `dell_os10` the untagged VLAN is the trunk's access
  VLAN, beside an allowed line of tagged VLANs; `aruba_aoss` lists a
  VLAN's `untagged` ports apart from its `tagged` ones.  So an AOS-S
  port that is untagged in one VLAN and tagged in others, and an OS10
  trunk with an access VLAN, are written for the first five with
  that VLAN on the allowed line beside the native line
  (`switchport trunk native vlan 10`, `switchport trunk allowed vlan
  10,20,30`).  **Release 0.7.7 and earlier left it off the allowed
  line**, in jobs that said `completed`: where the list decides what
  a trunk carries, that is a port with no untagged VLAN.  Check the
  allowed list of every trunk with a native line that was migrated
  then from AOS-S or OS10, and add the native VLAN to it.  The other
  way, a trunk whose own list leaves its native VLAN out is written
  as it stands on those five; on AOS-S it gets no `untagged` line
  (it was written `untagged` in that VLAN) and a `; review:` line in
  that VLAN's stanza that says so, and on OS10 `no switchport access
  vlan` under a `! review:` line (it was written that VLAN as its
  access VLAN).  Neither line calls the VLAN the source's: its id
  is the output's.  The AOS-S line has three forms.  Of a name the
  output tags in some VLAN, which VLAN 1's `no untagged` line takes
  out of the default VLAN, it says so.  Of a port no line takes out
  it says what HPE's guide says of one (it is in the default VLAN,
  and remains there until it is removed); of a trunk group
  (`Trk<n>`), and of a port the same output puts on a `trunk` line,
  it gives HPE's sentences for a trunk group (a new one is placed in
  the default VLAN; a static one, which is what is written, is
  configured for VLAN membership as a port is).  A VLAN map
  that would bring such a native VLAN INTO its port's list does not
  make it carried, and there are two cases.  Where the map has made
  it one VLAN with a VLAN that the list names (a VLAN of the config,
  or any id of a short allowed list) -- it is given that VLAN's id,
  or the other way -- the native VLAN is
  cleared, so that the merged VLAN stays tagged on every target.
  Where a longer list only covered the new id as a number of a range
  (`native vlan 1000` beside `allowed vlan 2-999,1001-4094`, and
  1000 renumbered to 900) nothing was merged: the new id is taken
  out of the list and the native VLAN is kept, so that the trunk
  carries it on no target.  Each has a `vlan_rename:` warning of
  its own, and both are done whatever the port's mode
  ([`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) § "A trunk's allowed
  list is not what I wrote").  What a switch does with a native
  VLAN outside its list is the vendor's to say: HPE says it of
  AOS-CX (untagged frames dropped); Cisco says it of IOS-XE and
  NX-OS for VLAN 1, and for another VLAN it is an inference from
  Cisco's rule; Juniper states it as a requirement to receive, for
  the ELS grammar this codec writes; for EOS it is not established.
  The sentences are in the
  [vendor reference](vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
  These limits remain:
  * **A port that carries no VLAN untagged, on IOS-XE and NX-OS
    beside one that does.**  A trunk that states no native VLAN has
    its platform's own: VLAN 1 on IOS-XE, NX-OS, EOS and AOS-CX,
    none on Junos.  On the way IN that is read, for a port that
    says it is a trunk (`switchport mode trunk`; on AOS-CX a `vlan
    trunk` line): such a trunk of the four has native VLAN 1 where
    its allowed list holds VLAN 1 -- unless its text says the
    native VLAN is sent tagged (`vlan dot1q tag native`, with
    `exclude control` or without; `switchport trunk native vlan
    tag`; AOS-CX `vlan trunk native <N> tag`), and then it carries
    no VLAN untagged.  On the way OUT a port with no untagged VLAN
    and VLAN 1 on its list -- a Junos trunk with no
    `native-vlan-id`, an AOS-S port that is only `tagged`, a trunk
    whose native VLAN is sent tagged, or that the VLAN pane's map
    cleared -- is written each of the four targets' form for that:
    AOS-CX `vlan trunk native 1 tag`; EOS `switchport trunk native
    vlan tag` (what it then sends for VLAN 1 is not on Arista's
    page); IOS-XE and NX-OS `vlan dot1q tag native`, which tags the
    native VLAN of EVERY trunk of the switch.  So on those two it is
    written only where no port the check reads blocks it: it reads
    the ports written in trunk mode, the ports with trunk lines and
    no mode, and the ports in a mode no mode line is written for
    (dynamic, private-vlan, dot1q-tunnel, fex-fabric and the like),
    and none may carry a VLAN untagged, be in such a mode, or hold
    trunk lines in no mode.  A port written with no mode and no
    trunk line is not counted: on a Catalyst such a port is in
    dynamic auto by default, and should it become a trunk the line
    tags its native VLAN as well.  Otherwise the port is written
    no native line under a `! review:` line, and carries VLAN 1
    untagged by the switch's own default
    ([`TROUBLESHOOTING.md`](TROUBLESHOOTING.md) § "A trunk's
    allowed list is not what I wrote").  The per-port `tag` of the
    Catalyst 9500 High Performance models is not written.  On
    NX-OS, what the line does with an untagged frame it receives
    is a point on which Cisco's pages disagree.  A trunk that sends
    a native VLAN other than 1 tagged comes back with the form for
    VLAN 1 where its list holds VLAN 1 (on IOS-XE and NX-OS, the line
    for every trunk where no port blocks it, and otherwise a review
    line), and with no native line where its list leaves VLAN 1 out:
    the id is not kept.
  * **`vlan members all` beside `native-vlan-id` on Junos.**  A
    trunk of every VLAN that carries a VLAN untagged is written
    `vlan members all` and `native-vlan-id <N>`.  Juniper's page
    asks for the logical interface to be a member of the native
    VLAN, and its procedure names that VLAN on `vlan members`;
    whether `all` takes the native VLAN in is not established.
    Check on the switch that such a trunk receives untagged frames
    into its native VLAN, or name the VLAN on `vlan members`.
  * **A VLAN map that merges a trunk's untagged VLAN with a VLAN
    it carries tagged** makes the merged VLAN the port's untagged
    VLAN on every target: the port's own lines say so, and the merge
    takes the port off the merged VLAN's tagged list, which is what
    an AOS-S output is written from.  The job's warnings name each
    such port (`... taken off its tagged list`).  ⚠️ Up to 0.8.2 an
    AOS-S output listed the port `untagged` AND `tagged` under the
    one VLAN, in a job that spoke of the VLANs only.
  * **The default of OS10 and of AOS-S is not read as a source.**
    An OS10 trunk's native VLAN is the default VLAN of its switch
    when it states no access VLAN, by Dell's page ("By default,
    native VLAN of a port is the default VLAN ID of the switch.");
    which id that is is a setting (`default vlan-id`) that no Dell
    example and no capture prints as configuration, so it is not
    read, and such a trunk is read as carrying no VLAN untagged.  On
    AOS-S a port is in the default VLAN, VLAN 1, until it is removed
    from it; a port that is on no line of `vlan 1` -- which no full
    config printed in HPE's 16.09-16.11 guides has, but a fragment or
    a template can -- is read as carrying no VLAN untagged.  As
    targets, both are written a form for a trunk that carries none
    (Fixed in the CHANGELOG): OS10 `no switchport access vlan` under a
    `! review:` line, and AOS-S `no untagged` in VLAN 1 for every name
    the output tags somewhere, lists untagged nowhere and names on no
    line of VLAN 1.  An AOS-S trunk that carries
    nothing at all has no form: AOS-S has none for a port in no VLAN,
    and such a trunk stays in the default VLAN.  A `; review:` line in
    its stanza says so, and the job is `partial`.  And an OS10
    trunk with no access VLAN whose allowed line holds VLAN 1 -- the
    AOS-CX LAGs of `vlan trunk native 1 tag`, a Junos trunk of `vlan
    members all` -- has no Dell example, and Dell says "An interface
    cannot be an access and trunk member of the same VLAN.": check on
    the switch whether it takes such a trunk's allowed line, and what
    the trunk then carries untagged; its review line says so.
  * **`no switchport access vlan` on an OS10 trunk is not settled.**
    Dell's page for the command says it resets the access VLAN
    membership (to VLAN 1); Dell's VLAN-stacking notes describe the
    trunk it leaves as "pure trunk ports without any access VLAN
    membership", which "drop any untagged" traffic.  The line is
    written under a `! review:` line that says so -- for a native
    VLAN the list leaves out, and for a trunk with no native VLAN
    unless another record of the interface states its untagged VLAN
    (a native VLAN, or an access VLAN): check what the port carries
    untagged.  It is read back as no
    untagged VLAN, which is what the tree has for a trunk with no
    such line as well: an OS10 trunk with neither line comes back
    onto OS10 with it.
  * **`fortigate_cli`, `mikrotik_routeros` and `opnsense` write the
    untagged VLAN as a tagged VLAN device**, like any other VLAN.
    That includes VLAN 1 of a Cisco, Arista or AOS-CX trunk that
    states no native VLAN: it is such a trunk's untagged VLAN by
    its platform's default, and reaches these three as a tagged
    VLAN 1 device.
  * **`fortigate_cli` and `opnsense` hang each VLAN on one port, and
    say where that port is a guess.**  A VLAN from a platform that
    states no parent is on a LAG or a port that carries it.  Where
    the port taken does not have it tagged in the source, one row
    (`vlan parents:`) names the port and its VLANs and the job is
    `partial`; where the source tags it on several ports, one row
    names the one taken and the others.  ⚠️ Up to 0.9.0 neither was
    said.
    Their matrices declare the native VLAN unsupported; nothing in
    the output marks which device was untagged at the source.  On
    `mikrotik_routeros` every VLAN device of an output from a vendor
    other than RouterOS or FortiOS is on the config's one port with
    an address or an allowed list where that port's list has the
    VLAN and no other trunk or LAG carries it, and on `bridge1`
    otherwise, or where there is not exactly one such port.  (From RouterOS or FortiOS, a VLAN device is
    written on the parent its config states.)
  * **A Junos output is ELS grammar** (`interface-mode trunk`,
    `native-vlan-id` on the physical interface, the native VLAN among
    the `vlan members`).  On a switch that takes the older grammar
    (`port-mode trunk`) the native VLAN belongs off the members --
    Juniper's knowledge base has it sent tagged there when it is a
    member -- so the output is not for such a switch as it stands.
    As a source, the older grammar's `native-vlan-id` under the unit
    is read: off the members it is the trunk's native VLAN, carried
    untagged, and written in the ELS grammar.  What the tree has no
    form for is said in a row: a native VLAN that is a member as well (received untagged and sent tagged, which the tree has no form for), one on a port that is not a trunk, one beside a `native-vlan-id` on the interface itself, and one that is not a VLAN id.
    ⚠️ Up to 0.7.7 the statement was not read at all, and the trunk's
    untagged VLAN was lost with nothing said.
  * **`vlan dot1q tag native exclude control` comes back, where the
    line comes back at all, as the line without its last two
    words.**  It is read as the line for every trunk, which is
    written again where a trunk under it holds VLAN 1 and no port
    blocks it (above); the tree keeps no word for the control
    traffic.
* **A VLAN known only to an "allow-everything" trunk is not
  translated.**  On the six port-centric codecs (`cisco_iosxe_cli`,
  `arista_eos`, `cisco_nxos`, `juniper_junos`, `aruba_aoscx`,
  `dell_os10`) Netcanon reconstructs the VLAN database from the
  config text.  A VID counts as real if it has a `vlan <N>` stanza
  or an SVI, if a port binds it as an access or native VLAN, or if a
  *specific* `switchport trunk allowed vlan` list names it.  A VID
  whose only appearance is a wide range — `1-4094`, `2-4094`,
  `100-3000` — is not translated: such a line means "carry whatever
  exists", so expanding it would fabricate thousands of VLANs the
  operator never wrote.  `switchport trunk allowed vlan 701-710`
  therefore yields ten VLANs on the target; `1-4094` yields none
  from that line alone.  This is a parse-time reconstruction rule,
  not a `CapabilityMatrix` declaration, which is why it appears here
  rather than in a per-codec panel.  See
  [`docs/TROUBLESHOOTING.md`](TROUBLESHOOTING.md) § "My VLANs
  disappeared".

---

## Cross-vendor L3-redundancy grammar reference

Classic FHRP and anycast-gateway are sibling surfaces in canonical —
operators searching for "where does my vendor's X land?" use this
table to find the corresponding canonical field.  Full per-vendor
grammar deep-dive lives in
[`v0.2.0-planning/01-vrrp-canonical/02-per-vendor-grammar.md`](v0.2.0-planning/01-vrrp-canonical/02-per-vendor-grammar.md)
and
[`v0.2.0-planning/02-anycast-gateway/02-per-vendor-grammar.md`](v0.2.0-planning/02-anycast-gateway/02-per-vendor-grammar.md).

### Classic FHRP (VRRP / HSRP / CARP) — `CanonicalVRRPGroup`

Wire-protocol discriminator lives in `CanonicalVRRPGroup.mode`
(`"vrrp"` default, `"hsrp"`, `"carp"`).  Same canonical record;
different bytes on the wire.

| Vendor | Native grammar (canonical mapping) | Canonical `mode` |
|---|---|---|
| Cisco IOS-XE | `interface X / vrrp 10 ip 192.168.1.254 / vrrp 10 priority 110 / vrrp 10 preempt`; with an IPv6 virtual address, `fhrp version vrrp v3` and `interface X / vrrp 10 address-family ipv6 / address FE80::1 primary / exit-vrrp`; HSRP: `interface X / standby 10 ip 192.168.1.254 / standby 10 priority 110 / standby 10 preempt` | `vrrp`, `hsrp` (a group is written in its own protocol; a CARP group is not written) |
| Cisco IOS-XE (NETCONF) | `interfaces/interface/subinterfaces/subinterface/ipv4/addresses/address/vrrp/vrrp-group[virtual-router-id=10]/config` with `virtual-address`, `priority`, `preempt`, `advertisement-interval` (centiseconds), and `interface-tracking/config/track-interface` (`openconfig-if-ip`); `ipv6` alike | `vrrp` (OpenConfig models VRRP only) |
| Cisco NX-OS | `feature vrrp` and `interface X / vrrp 10 / priority 110 / address 192.168.1.254 / no shutdown`; HSRP: `interface VlanN / hsrp 10 / ip 192.168.1.254 / priority 110 / preempt` | `vrrp` (version 2), `vrrpv3` (version 3: `vrrpv3 10 address-family ipv4 / address 192.168.1.254 primary / preempt / no shutdown`; the switch is written in one version), `hsrp` (a CARP group, a VRRP group with an IPv6 virtual address on a switch of version 2 or with no link-local IPv6 address, one numbered past 255, and every VRRP group of its interface are written as HSRP, under a `! review:` line that says so); a version 3 group's IPv6 addresses are a `vrrpv3 10 address-family ipv6 / address fe80::1 primary / address 2001:db8::1` group |
| Arista EOS | `interface VlanN / vrrp 10 ipv4 192.168.1.254 / vrrp 10 priority-level 110` | `vrrp` |
| Juniper Junos | `set interfaces irb unit N family inet address X vrrp-group 10 virtual-address Y / priority 110 / preempt`; `family inet6 address X vrrp-inet6-group 10 virtual-inet6-address Y` | `vrrp` (each group under the address of its unit whose subnet holds its virtual IP; its IPv6 virtual IPs in a `vrrp-inet6-group` under an IPv6 address) |
| Aruba AOS-S | `router vrrp / ipv4 enable / exit` + `vlan N / vrrp vrid 10 / backup / virtual-ip-address Y / priority 110 / enable` | `vrrp` |
| FortiGate | `config system interface / edit X / config vrrp / edit 10 / set vrip Y / set priority 110 / set preempt enable / next / end` | `vrrp` |
| MikroTik RouterOS | `/interface vrrp add interface=ether1 vrid=10 priority=110 v3-protocol=ipv4` | `vrrp` |
| OPNsense (BSD CARP) | `<virtualip><vip><mode>carp</mode><vhid>10</vhid><advskew>0</advskew><password>…</password><subnet>Y</subnet></vip></virtualip>` | `carp` (priority ↔ `254 − advskew`) |

### Anycast-gateway — IP-address property, not a group election

Lives on `CanonicalIPv4Address.virtual_gateway_address` /
`virtual_gateway_mac` (and the IPv6 mirror).  Chassis-wide MAC lives
on `CanonicalIntent.anycast_gateway_mac`.

| Vendor | Per-SVI virtual IP grammar | System-wide MAC grammar | Per-SVI MAC override |
|---|---|---|---|
| Arista EOS (VARP) | `interface VlanN / ip address virtual X/M` (`secondary` trailer permitted) | `ip virtual-router mac-address MAC` | none (chassis-wide only) |
| Juniper Junos | `set interfaces irb unit N family inet address X virtual-gateway-address Y` | none (per-unit only) | `set interfaces irb unit N virtual-gateway-v4-mac M` / `-v6-mac M` |
| Cisco NX-OS | `interface VlanN / fabric forwarding mode anycast-gateway` (binds the SVI's own addresses) | `fabric forwarding anycast-gateway-mac MAC` | none |
| Cisco IOS-XE (VXLAN fabric) | none: the interface's own address, the same on every switch, with the interface's `mac-address` | none | `interface VlanN / mac-address MAC` |
| Aruba AOS-S / FortiGate / MikroTik / OPNsense | **none native** (declare `unsupported`) | — | — |

### Cross-vendor migration consequences

The cross-vendor story is asymmetric.  Some examples operators run
into routinely:

* **Junos → Arista anycast.**  Translates cleanly: Junos
  `virtual-gateway-address` populates the canonical record, and
  Arista renders `ip address <own>` and `ip virtual-router address
  <gateway>` (so it does an AOS-CX `active-gateway`).  Junos per-unit
  `virtual-gateway-v4-mac` collapses to Arista's chassis-wide
  `ip virtual-router mac-address` (review banner if multiple
  distinct per-unit MACs appear in the source).
* **NX-OS or IOS-XE → Arista anycast.**  There the gateway is the
  VLAN interface's own address, and Arista has one line for it,
  `ip address virtual <address>`.
* **Junos → FortiGate anycast.**  DROPS the data with a review
  banner.  FortiGate has no anycast grammar; the canonical
  `virtual_gateway_address` field is declared `unsupported` on
  `fortigate_cli`, so the migrate-page Unsupported panel fires for
  every IRB unit carrying a virtual gateway address.  Operator must
  rebuild HA via VRRP on the FortiGate side.
* **Arista VARP → IOS-XE.**  An IPv4 `ip address virtual` is written
  as the interface's own address with the VARP MAC as its
  `mac-address`; a gateway beside an own address is not, and a
  `! review:` line says so; IPv6 VARP DROPS
  because `/interfaces/interface/ipv6/address/virtual-gateway-address`
  is `unsupported` on `cisco_iosxe_cli` (no fixture coverage today).
* **HSRP → any other target.**  The NX-OS parser reads `hsrp N` and
  the IOS-XE CLI parser `standby N` as a group with `mode="hsrp"`,
  and those two codecs write HSRP.  Between them the group goes across with its interface's
  version (`hsrp-version`: `version 2` is written where a group holds
  it or needs it); what neither parser reads of it is said in rows.
  The other codecs declare `hsrp-version` as they declare the group's
  `mode`.  EOS, AOS-S, FortiOS and RouterOS do not
  write such a group, and a review line in the output says so; Junos and
  OPNsense do not write it, and nothing in the output says so; OS10
  writes it as VRRP.  Each of those declares the group `lossy` (OS10
  its `mode`), so the job says so; AOS-CX, IOS XR and VyOS write no group at all
  (`unsupported`, the job is `partial`).  The redundancy has to be
  made again on the target.
* **VRRP version.**  Routers of one group that run version 2 and
  version 3 do not peer, so the version a source states is held on the
  group (`vrrp-version`): OS10 states it for the whole switch (`vrrp
  version 3`), as Junos does (`protocols vrrp version-3`), RouterOS
  and FortiOS on each group (`version=3`, `set version 3`), EOS for a
  group's IPv4 addresses (`vrrp <id> ipv4 version 3`), and an
  IOS-XE group of a VRRPv3 block, and an NX-OS `vrrpv3` group, is
  version 3.  Where a config states
  none, the group holds its platform's default where a vendor page
  says what it is: version 2 for an IOS-XE group of the classic form
  in a config with no `fhrp version vrrp v3`, for an NX-OS `vrrp`
  group and for an EOS group of IPv4 addresses, version 3 for a group
  of a RouterOS 7 export and for an EOS group of IPv6 addresses alone,
  whatever it states (EOS's IPv6 "only supports version 3").  An IOS-XE
  NETCONF document that holds a VRRP group of IPv6 and says it is
  IOS-XE's (an element of a `Cisco-IOS-XE-` model) holds version 3 on
  every group, those of IPv4 alone included: IOS-XE runs one version
  for the device, and only version 3 has IPv6 (Cisco's "VRRPv3
  Protocol Support").  A document of OpenConfig alone does not say
  whose it is, and holds none.  Elsewhere it holds none, and is written in the
  target's default, as before: a group of IPv6 from AOS-CX, AOS-S,
  OS10, Junos or a FortiOS `config vrrp6` holds none, since no
  vendor page read says which version it runs.  OS10, RouterOS, FortiOS and the IOS-XE
  CLI write the version.  Every other codec declares the path, `lossy`
  where the group is written with no version (AOS-S, OPNsense and
  the IOS-XE NETCONF codec), for its IPv4 addresses alone (EOS, which
  writes `vrrp <id> ipv4 version 3` for a group of version 3 and no
  line for version 2, its default, and runs a group's IPv6 addresses
  in version 3 whatever is stated, so a group of version 2 with an
  IPv6 address runs those in version 3 and does not peer for them
  with a router of version 2) or in the device's one version (NX-OS,
  which writes the version most of the groups state, and a group of
  the other version in it under a review line; Junos, which writes
  `protocols vrrp version-3` where as many groups state 3 as 2 or
  more, a group of the other version, or of none beside it, under a
  review line, and otherwise no version, so a group of version 2 runs
  Junos's own, which is not established) and `unsupported`
  where no VRRP group is written (AOS-CX, IOS XR, VyOS), so the job
  says so.  A group of version 3 with a key is not written onto
  RouterOS or IOS-XE, where a key is version 2's alone: RFC 5798
  gives version 3 no authentication, so the key had no effect on the
  wire.  A comment line says so, and to write the group by hand
  without the key if that is meant; the job is `partial`.  EOS writes
  such a group, and any group of IPv6 addresses alone, without its
  key, as Junos does under `version-3`; a comment line says so, and
  the job is `partial`.  From
  RouterOS 7 to RouterOS 7 such a group is written with the words of
  its source, in the renderer's fixed order, which is the group the
  device runs.
* **OPNsense CARP ↔ VRRP devices.**  The `mode="carp"`
  discriminator carries through.  OPNsense as target renders only
  `mode="carp"` records: a `mode="vrrp"` / `"hsrp"` record is not
  written and no line says so, while the matrix declares the group
  `lossy`, so the job does.  Cross-vendor migration *toward*
  OPNsense from VRRP devices currently requires the operator to
  make the CARP group on the target.

---

## What is auto-tested

The cross-mesh fidelity audit harness
([`tools/run_full_mesh.py`](../tools/run_full_mesh.py),
[`tools/run_phase4_reconciliation.py`](../tools/run_phase4_reconciliation.py))
runs every `(source codec, target codec, fixture)` triple and
classifies per-canonical-field drift.  Outputs commit as
`tests/fixtures/real/CROSS_MESH_RESULTS.md` and
`tests/fixtures/real/PHASE4_RECONCILIATION.md`.  Per-vendor
investigation reports (`phase4_findings_<vendor>.md`) carry the
triage decisions.

The unit-tier real-capture harness
([`tests/unit/migration/test_real_captures.py`](../tests/unit/migration/test_real_captures.py))
asserts three invariants per fixture: parse doesn't crash, parse
populates at least one canonical field, and (for bidirectional
codecs) `canonical(parse(render(parse(raw))))` matches
`canonical(parse(raw))`.

For the live numbers on either matrix, consult the markdown files
named above.  This document deliberately omits hard-coded counts
(per AGENTS.md hard rule on prose-rot).

---

## What this document is NOT

* It is **not** a roadmap.  See
  [`../translator-plans.txt`](../translator-plans.txt).
* It is **not** a contributor guide.  See
  [`../AGENTS.md`](../AGENTS.md).
* It is **not** a security model.  See
  [`../SECURITY.md`](../SECURITY.md).
* It is **not** a per-fixture certification matrix.  See
  [`../tests/fixtures/real/RESULTS.md`](../tests/fixtures/real/RESULTS.md).

---

## Reporting issues / feature requests

Bugs and feature requests welcome via the project's issue tracker.
For codec authoring, start at
[`../netcanon/migration/codecs/README.md`](../netcanon/migration/codecs/README.md).

When reporting a translation bug, include:

1. Source codec + target codec.
2. The shortest source snippet that reproduces.
3. Expected vs. actual rendered output.
4. Any review comments / Tier-3 banner contents the UI showed.

---

## See also

- [`../README.md`](../README.md) — quickstart
- [`../ARCHITECTURE.md`](../ARCHITECTURE.md) — internal four-layer design
- [`../AGENTS.md`](../AGENTS.md) — contributor directives
- [`../tests/fixtures/real/RESULTS.md`](../tests/fixtures/real/RESULTS.md) — per-codec certification state (live)
- [`../tests/fixtures/real/PHASE4_RECONCILIATION.md`](../tests/fixtures/real/PHASE4_RECONCILIATION.md) — cross-mesh audit matrix (live)
- [`./glossary.md`](./glossary.md) — project vocabulary (Tier 1/2/3, TRIVIAL_EMPTY, ship-before-wire, etc.)
- [`./v0.2.0-planning/01-vrrp-canonical/`](./v0.2.0-planning/01-vrrp-canonical/) — VRRP / HSRP / CARP canonical-model design (Wave B)
- [`./v0.2.0-planning/02-anycast-gateway/`](./v0.2.0-planning/02-anycast-gateway/) — anycast-gateway canonical-surface design (Wave C)
