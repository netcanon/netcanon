# OPNsense — What works for me?

If you operate OPNsense firewalls and want to know what Netcanon
does for you, this is the page.

## TL;DR

- **`opnsense`** — OPNsense `config.xml` parse + render.
  **Certification: certified.**  Bidirectional.

The codec is certified against the committed OPNsense configs,
among them an operator-contributed 25.x `config.xml`.  Of that
config it translates the host name, domain, DNS and time servers,
time zone, interfaces, VLAN devices and local users; its DHCP (in
Kea and Dnsmasq), Unbound, IPsec, WireGuard and certificates are
rows of the banner, not translated.

**Important scope note**: OPNsense's flagship surfaces — firewall
policy, NAT, web-proxy, IPS — are deliberately deferred (Tier 3).
Netcanon translates the shared-network-function subset.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname` (`<system>/<hostname>`), `domain` (`<system>/<domain>`),
  DNS servers (`<system>/<dnsserver>`)
- Time servers (`<system>/<timeservers>`) -- one setting, its servers
  joined by one space, which ntpd polls (see "Time servers" under
  Common gotchas)
- The time zone (`<system><timezone>`), a name of the tz database;
  UTC is written `Etc/UTC`, OPNsense's default
- Interfaces — `<interfaces>` block with per-zone `<descr>`
  (USERVLAN / MGMTVLAN / SERVERVLAN etc.); IPv4 (`<ipaddr>`),
  IPv6 (`<ipaddrv6>`); track-interface forms; MTU (`<mtu>`).
  `<ipaddr>` holds an address or `dhcp`: a DHCP client beside a
  static address, which another platform's interface can have, is a
  `<!-- review: -->` comment in the zone and the job is `partial`,
  and so is an IPv6 client (`dhcp6`, `slaac`) beside a static IPv6
  address in `<ipaddrv6>`; ⚠️ up to 0.8.2 each was left out with no
  word
- VLANs — `<vlans><vlan>` block: each `<vlan>` is a VLAN device,
  kept on the parent (`<if>`) and tag it states, under its own name
  (`<vlanif>`), which the zone that assigns it names (see "VLAN
  devices" below); one on a port or a LAGG is a sub-interface of it

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- DHCP server pools — ISC DHCP's `<dhcpd>`, with per-zone
  configuration; a pool is on the device its zone is assigned to
  (declared lossy: see "A DHCP pool goes with its zone's port"
  below).  A pool configured in Kea (`<OPNsense><Kea>`) or Dnsmasq
  (`<dnsmasq>`) is not read: each is a row of the banner, and the
  pools have to be made again on the target
- RADIUS servers — `<authserver>` of type `radius`.  A shared secret
  the source stored encrypted under its own device key is not
  written: the server is kept, with a `<radius_secret_review>`
  element in place of the secret
- Local users — `<user>` blocks with bcrypt `<password>` hash
  form-preserving migration; `<groupname>` mappings.  A `<user>` with
  no `<password>` is a `review:` comment on every target, OPNsense
  included: no target writes an account with no password.  The
  parser keeps every `<password>` under a `bcrypt:` tag, whatever its
  crypt; the secret check reads the payload's own crypt id ahead of that
  tag, so a SHA-512 crypt is routed as one. As a target, OPNsense takes
  a bcrypt or SHA-512 crypt, a Cisco type 10 secret that holds one
  included (left out up to 0.8.2)
- SNMP v1/v2c as the settings of the os-net-snmp plugin
  (`<OPNsense><netsnmp><general>`: `enabled`, `community`,
  `syslocation`, `syscontact`), under a comment that says the plugin
  has to be installed.  The plugin holds one read community: as a
  target, the first community of the tree is written, read-only, and
  a `review:` comment counts the rest, never quoting them.  It has
  **no setting for a trap host**, so each host the source sends traps,
  SNMPv3 notifications or informs is a `review:` comment that names
  it, and the job is `partial` (`/snmp/trap-host` is unsupported).
  Up to 0.8.2 the codec wrote a `<snmpd>` block, which no OPNsense
  reads: "os-snmp removed, please use os-net-snmp instead" (OPNsense
  19.1.r1 release notes).
  ⚠️ **Not checked on a firewall.**  The place of the plugin's settings,
  the four names in it, and that the plugin has no setting for a trap
  host come from secondary sources: a third party's note on where
  OPNsense keeps its SNMP settings (the place and the names), and
  OPNsense forum replies of 2019 and 2020 (the traps).  The plugin's own
  model file was not read, nor an export of a firewall that runs it.
  If the place is wrong, the firewall passes over the settings and SNMP
  stays off: look at Services, Net-SNMP after an import.
  As a source, the settings of the service that runs are read: the
  plugin's where they are enabled, else those of a `<snmpd>` block
  that has `<enable>` (a config of a release before 19.1, whose
  `<traphost>` entries are read too).  Settings of a service that
  does not run are a row, `disabled: snmpd (...)`, and reach no
  target; up to 0.8.2 the community of a `<snmpd>` block that was
  switched off was written on every target, in force there.
  **SNMPv3 is not translated** for OPNsense: the plugin's v3 users are
  not read, and none is written (`/snmp/v3-user` is unsupported)

## L3 redundancy: CARP (no VRRP, no anycast)

**New in v0.2.0** (Wave B — BSD CARP wire-up).

OPNsense's HA primitive is BSD CARP (Common Address Redundancy
Protocol) — wire-incompatible with VRRP but semantically equivalent
from the operator's standpoint.  The canonical model collapses
CARP / VRRP / HSRP onto one `CanonicalVRRPGroup` shape via the
`mode` discriminator (`mode="carp"` for OPNsense).

### Grammar

CARP VIPs live under `<virtualip>` → `<vip>` envelopes in
`config.xml`.  The `<interface>` child carries a LOGICAL zone alias
(`lan` / `wan` / `opt2`) that the parser resolves through the
`<interfaces>` alias map to the canonical iface name.

```xml
<virtualip version="1.0.1" persisted_at="..." description="...">
  <vip>
    <mode>carp</mode>
    <interface>lan</interface>
    <vhid>10</vhid>
    <advskew>0</advskew>
    <advbase>1</advbase>
    <password>secret-passphrase</password>
    <subnet>10.0.10.254</subnet>
    <subnet_bits>24</subnet_bits>
    <descr>HA pair management VIP</descr>
  </vip>
</virtualip>
```

XML element mapping:

- `<mode>carp</mode>` → `mode="carp"`.  `<mode>vrrp</mode>`, which
  no OPNsense page describes, is read as `mode="vrrp"`, its password
  as a plain-text key, and is written onto VRRP targets but not back
  onto OPNsense.  The other modes — `ipalias`, `proxyarp`, `other`
  — are NOT redundancy groups.
  An `ipalias` is an extra address of its interface: with no `<vhid>`
  it is a secondary address of the zone's interface, of the prefix in
  `<subnet_bits>` (an IPv6 one link-local where the address is), and
  with a `<vhid>` it is one more virtual IP of the interface's CARP or
  VRRP group of that VHID.  An address the interface or the group
  already has is not added twice.  An alias that cannot be carried --
  a VHID the interface has no group of, a prefix length out of range,
  an interface with no static address of that family, a `<subnet>`
  that is not an address -- is a row that says which, and so is an
  alias's `<descr>`, which no address holds.  `proxyarp` and `other`
  are rows (see "What we don't do").  Until 2026-12-03 an IP alias was
  dropped with nothing said.
- Read as of no effect: a CARP address's `<subnet_bits>` and `<type>`
  (which tells a NAT rule a single address from a network), and an IP
  alias's `<advskew>`, `<advbase>` and `<password>`.
- `<vhid>N` → `group_id=N` (CARP VHID; same numeric range as VRRP
  VRID).
- `<subnet>` → split by literal family — `:` and no `.` routes to
  `virtual_ipv6s`; otherwise `virtual_ips`.  `<subnet_bits>` is not
  read (above): on render the prefix length is the interface's own.
- `<advskew>S` + `<advbase>B` → `priority=254-S`,
  `advertisement_interval=B`.  See "Known limitations" below for
  the inversion-lossiness caveat.
- `<password>KEY` → `authentication="carp-key:KEY"` (opaque:
  written back as it was between OPNsense configs, and never onto
  another vendor; see "Known limitations").
- `<descr>` → `description`.
- `<interface>NAME` → back-pointer to `CanonicalInterface.name` via
  the OPNsense zone alias map.

### Known limitations

- **advskew↔priority inversion is declared lossy.**  CARP election
  uses advertisement-interval offsets (lower advskew wins;
  effective interval = advbase + advskew/256); VRRP priority is an
  advisory weight (higher wins).  The mapping `priority = 254 -
  advskew` preserves relative HA-pair ordering for same-vendor
  round-trip but NOT exact election timing.  Cross-protocol
  migration to / from VRRP devices loses the timing semantics —
  declared lossy on the codec capability matrix.
- **CARP-only on render.**  Canonical records with `mode="vrrp"`
  or `mode="hsrp"` are not written on OPNsense render — the codec
  doesn't emit pure-VRRP `<virtualip>` envelopes (rare in practice) —
  and a `review:` comment under `<virtualip>` says so, which holds the
  job `partial`.  Only `mode="carp"` round-trips.  ⚠️ Up to 0.8.2
  nothing said so, and the job could say `completed`.
- **A CARP group is not written as VRRP onto another vendor.**  Onto
  EOS, IOS-XE (CLI and NETCONF), FortiOS and RouterOS, and onto
  AOS-S for a group in a VLAN, a `review:` line says CARP has no
  equivalent there, a warning says so, and the job is `partial`.  Onto AOS-CX, IOS-XR and VyOS nothing stands in
  its place, and the job is `partial`, its validation report listing
  the group as unsupported.  Onto Junos, and onto AOS-S for a group
  on an interface that is not a VLAN's, a `review:` line says so as
  well, and the job is `partial` (⚠️ up to 0.8.2 nothing stood in its
  place there, and the job could say `completed`).  NX-OS writes it as an HSRP group, its
  authentication a `review:` line, and OS10 as a VRRP group with no
  authentication, each under a `review:` line that says the protocol
  changed (⚠️ up to 0.8.2 neither said so).  Make the redundancy again on the target.
- **One VIP per VHID.**  Each `<vip>` carries one `<subnet>`.
  Multi-VIP canonical groups (Junos, IOS-XE secondaries, an IP alias
  on the group's VHID) would need multiple VHIDs on render — same
  constraint as Aruba AOS-S — so the render writes the first IPv4
  virtual IP and drops the others, and any IPv6 virtual IP with
  them; a group with IPv6 virtual IPs only is written with the
  first of them.  Each address not written is named in a `review:`
  comment, which holds the job `partial`.  Declared `lossy`
  (`virtual-ips`, `virtual-ipv6s`).
- **The password is carried between OPNsense configs only.**  A
  group's `<password>` is written back as it was.  A group from
  another vendor is written with no `<password>`, since its
  authentication is not a CARP key: set it on the device
  (`authentication`, declared `lossy`).
- **No tracked interface, no virtual MAC.**  A group is written
  tracking no interface, and CARP takes its MAC from the VHID, so a
  virtual MAC the source set is dropped (both `lossy`).
- **No anycast-gateway grammar.**  OPNsense is a firewall codec
  without fabric primitives: an anycast gateway (its virtual
  addresses and MAC, and the system-wide anycast-gateway MAC) is not
  written.
- **A `<vip>` on a zone the config does not have** is not
  translated, and is a row of the banner — no interface is made up
  for it.
- **`ipalias`, `proxyarp` and `other` virtual IPs** are not
  redundancy groups: an IP alias is an address of its interface, or
  one more virtual IP of the group of its VHID (above); a Proxy ARP
  or Other virtual IP is a row (see "What we don't do").

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP/CARP unified canonical model (`mode` discriminator
  rationale).  See `02-per-vendor-grammar.md` § "OPNsense" for the
  advskew↔priority inversion derivation.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (OPNsense out of scope — firewall
  platform without fabric grammar).

## Lossy paths

- See per-codec `CapabilityMatrix.lossy` declarations in the codec
  source.  Most fields parse + render cleanly within the
  documented surface.
- **`/lags/lag/mode`** — `<proto>lacp</proto>` is LACP, with no
  active/passive distinction (a passive bundle comes back active).
  `failover` sends on one port and accepts traffic "only ... through
  the active port" (lagg(4)): its peer needs no aggregate, and it is
  read and written as such.  `loadbalance`, `fec`, `roundrobin` and
  `broadcast` are a static aggregate, whose peer groups its ports too.
  How it spreads its traffic is kept beside that
  (`/lags/lag/balancing`): `roundrobin` and `broadcast` are written as
  they were, and `loadbalance` and `fec` (which lagg(4) makes an alias
  of `loadbalance`) are written `loadbalance`.  lagg(4) has no bond
  that balances what it sends by load, so a Linux `balance-tlb` or
  `balance-alb` bond (VyOS `transmit-load-balance`,
  `adaptive-load-balance`) is written `failover`, and the job says
  so.  ⚠️ Up to 0.8.2 `roundrobin` and `broadcast` came back
  `loadbalance`.  `none` passes no traffic at all
  (lagg(4)), and the tree has no value for a LAG that carries
  nothing: it is read as a static aggregate that is shut, the LAG
  and the zone that assigns it down, which carries nothing on
  every target (and comes back to OPNsense as `loadbalance` in a
  zone that is not enabled).  ⚠️ Up to 0.8.2 it was read as a
  static aggregate that is up, and carried traffic on every
  target: translate a config with such a lagg again.  Onto a
  switch a `failover` lagg is a static aggregate with a review line
  beside it and a warning in the job.  ⚠️ Up to 0.7.7 a static
  aggregate of another vendor was written `failover`, a `failover`
  lagg was read as a static aggregate, and `fec` and `broadcast` were
  read as LACP: translate a config with a LAG again.
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  OPNsense writes
  `<groupname>admins</groupname>` at privilege 15 and `users` below
  it, chosen from the privilege level from any source, an OPNsense one
  included: a custom group is not carried.  An account at a level from
  2 to 14 is in `users` too, declared at
  `/local-users/user/privilege-level/from-2-to-14`.  An account with the
  privilege "System: Deny config write" (`user-config-readonly`), its
  own or of a group it is in, is read at privilege 1 whatever else it
  is granted: the privilege takes every change back.
- **A VLAN's name is its device.**  An OPNsense `<vlan>` has no name
  of its own: the parser names a VLAN after its device (`<vlanif>`),
  and the renderer writes another vendor's VLAN name as the `<descr>`
  where the VLAN has no description, and drops it where it has one
  (`/vlans/vlan/name` is lossy).  Onto IOS-XE CLI, NX-OS, EOS, AOS-S, Junos and OS10,
  which write one label for a VLAN, the `<descr>` is written as the
  VLAN's name (`name "USER VLAN"` on AOS-S; `USER_VLAN`, under a
  comment line about the white space, on IOS-XE CLI, NX-OS and EOS;
  quoted on Junos; the SVI's `description` on OS10); onto AOS-CX it
  is the
  VLAN's `description` beside the device's name.  Onto FortiOS and
  RouterOS it is the alias or `comment=` of the VLAN's interface,
  unless the device is assigned to a zone whose `<descr>` the
  interface takes: then the VLAN's `<descr>` is in a `# review:`
  line beside it, and the job lists `/vlans/vlan/description` as a
  loss.
- **A VLAN device on a port or a LAGG is a sub-interface of it.**
  It tags the frames of that one parent, and OPNsense takes the same
  tag on another parent as another device, so the parser reads the
  parent: a bridge (one `<bridges>` names, or one named `bridge` and
  digits), a zone's key (`lan`, `opt3`: never a device's name, and
  what Netcanon writes for the parent of a VLAN in a config with no
  port), or a name that says it is a VLAN interface, a loopback or a
  tunnel keeps the device a VLAN interface and a VLAN of its tag;
  another VLAN device makes it a sub-interface of two tags, or leaves
  it out (below, "VLAN devices"); any other parent is a port, or a
  LAGG where `<laggs>` names it, whatever its name -- zones are not
  typed, and no classifier reads every driver's name (`igc0`).  The
  device is then typed as its parent, its tag its own, and makes no
  VLAN; its description is its zone's, or its `<descr>` where the
  zone has none, and a `<descr>` beside a zone's own is said in a
  row.  Onto another vendor it goes where its parent goes, named by
  its tag (`vlan01` on `igb2` with tag 20 onto EOS is `interface
  Ethernet2.20` with `encapsulation dot1q vlan 20`); between two
  OPNsense configs it keeps its name.  A parent no classifier reads
  (`igc0`) is listed, with the device on it, until an entry in the
  port map names it, and the device goes with that entry.  Onto
  AOS-S, OS10 and IOS-XE over NETCONF, which have no form for a
  sub-interface's tag, the job is `partial`, the validation report
  listing the tag; AOS-CX writes `encapsulation dot1q <tag>` on the
  sub-interface.  ⚠️ Up to 0.7.7 every device was a VLAN
  interface and a VLAN: onto IOS-XE, NX-OS, EOS or Junos one on a
  port came out as `interface Vlan10` or `irb.10`, which nothing on
  the port carries.
- **Another platform's VLAN is a VLAN device, and comes back as one
  where it rides on a bridge.**  OPNsense has no VLAN apart from a
  VLAN device on one parent, so the renderer writes a switch's VLAN
  (`vlan 10` with tagged ports) on a LAGG or a port that carries it,
  else on the first LAGG, the first interface that looks like a
  port, or `lan`.  On a port or a LAGG the parser reads that device
  back as a sub-interface of it (above): its tag is the VLAN's id,
  its `<descr>` the sub-interface's description, and there is no
  VLAN record (`/vlans/vlan/id` and `/vlans/vlan/description` are
  lossy).  ⚠️ Up to 0.7.7 every device was read back as a VLAN.
- **A port chosen for a VLAN is said in a row.**  Where the source does
  not tag the VLAN on the port the output has it on (no port carries
  it, another one does, or the port has it as its access VLAN,
  untagged), one row, `vlan parents:`, names the port and its VLANs,
  and the job is `partial`: choose the port that goes to the switch and
  change the `<if>` of those `<vlan>` elements.  Where the source tags
  a VLAN on several ports, a second row names the one taken and the
  others, and holds nothing.  The output has no comment for either.
  ⚠️ Up to 0.9.0 nothing said it: a config with one routed port and its
  VLANs on no trunk had each VLAN on that port in a job that could say
  `completed`.
- **A VLAN's address with no interface of its own gets a zone.**
  Junos folds the address of an `irb` unit a VLAN binds with
  `l3-interface` onto the VLAN.  As a target, OPNsense writes a VLAN
  device `vlan0.<N>` for the VLAN and a zone on it with the address:
  the first one, since a zone holds one IPv4 address.  ⚠️ Up to 0.8.2
  there was no such zone and the address was in no element; the job
  listed `/vlans/vlan/ipv4/address/ip` as lossy and could stay
  `completed`.
- **A sub-interface of another vendor is a VLAN device.**  IOS-XE
  `GigabitEthernet0/0/1.100` with `encapsulation dot1Q 200`, a Junos
  `unit 100 vlan-id 200`: OPNsense has no sub-interface of its own,
  so the renderer writes a `<vlan>` on the port the name is a unit of
  (`<if>igb1</if>`), with the sub-interface's own tag
  (`<tag>200</tag>`) under its name (`<vlanif>igb1.100</vlanif>`),
  and the zone that holds its address assigns that device; one that
  holds nothing a zone holds is the device alone, its `<descr>` the
  sub-interface's description.  The parser reads it back as a
  sub-interface of the port again, and OPNsense's VLAN
  form refuses the dotted name when the VLAN is saved (the review
  comment beside it says so: rename it `vlan0.<n>` or
  `<port>_vlan<tag>`, and the zone's `<if>` with it).  A name an
  entry gives with no port in it rides on the parent chosen for every
  VLAN, under a review comment.  OPNsense keeps one VLAN device for a
  tag on a parent (`Vlan.xml`): where the output has a tag twice on
  one, the second `<vlan>` holds a review comment that names the
  first -- merge the two, or move one to another port.  A Q-in-Q
  sub-interface (IOS-XE `second-dot1q`, EOS `inner`, Junos
  `vlan-tags`) is a VLAN device of its inner tag on the device of its
  port and outer tag ("stack a vlan on top of a vlan", [OPNsense
  manual](https://docs.opnsense.org/manual/other-interfaces.html)),
  and that device states `<proto>802.1q</proto>`: left blank,
  OPNsense sends a device another rides on as 802.1ad
  (`interfaces.inc`, `interfaces_vlan_configure`).  Where the output
  has no device of that tag on the port, one is written,
  `<port>_vlan<outer>`, under a comment that says so.  The parser
  reads both back as two tags.  ⚠️ Up to 0.8.2 such a sub-interface
  was a device of its outer tag alone, which takes that VLAN's
  single-tagged frames, and its inner tag was listed as a loss.
- **Static routes go through gateways, one a destination, with no
  distance.**  OPNsense routes through a gateway: a route names a
  gateway by its name, and the default route is the gateway marked
  `<defaultgw>`.  So a route translated into OPNsense is written as a
  `<gateways><gateway_item>` for its next hop — on the zone the route
  names, or else on the zone whose written address holds the next hop
  (`<fargw>` for an IPv4 next hop outside the named zone's subnet) —
  and a `<staticroutes><route>` that names the gateway; a default
  route sets the gateway's `<defaultgw>`; a route that discards goes
  through the built-in `Null4` / `Null6`, and the parser reads such a
  route back as one that discards.  **Where the source has no default
  route of a family, each gateway of it is marked as down**
  (`<force_down>`, "Mark Gateway as Down" in the GUI): with none marked
  as upstream OPNsense would use one of them as the default route by
  itself, and it passes over one that is down.  Static routes go through
  it all the same (`getDefaultGW` and `system_routing_configure`, read in
  OPNsense 26.7.11; older releases not checked).  The GUI shows such a
  gateway as down: untick the setting before a firewall rule or a gateway
  group uses it.  A comment in the output says this, and nothing holds
  the job.  Up to 0.9.0 such an output had a default route the source
  did not.  What does not cross, each under a
  `review:` comment that holds the job `partial`:
  - a route of a VRF (OPNsense has no VRF);
  - a route out of an interface alone: a gateway has an address
    (`/routing/static-route/interface` is unsupported);
  - every route to a destination beside the one written.  OPNsense
    deletes a route's destination before it adds the route (core
    `system.inc`), so it installs one route a destination: of a
    primary and its floating backup, or of two equal next hops, the
    route with the lowest distance is written (a distance not stated
    counts lowest), and a route that discards beside one that forwards
    is left out (`/routing/static-route/discard/beside-a-next-hop`);
  - the description of a default route, which is a gateway.

  A route's distance is not written — OPNsense has none (a gateway's
  priority chooses among default gateways only) — and is declared
  lossy.  A next hop that no zone of the output holds (one the source
  resolved through another route, or on an interface the output does
  not write) is written as a gateway with no `<interface>`, under a
  `review:` comment: OPNsense uses no gateway without one, so the
  operator chooses the interface.  ⚠️ Up to 0.8.2 the renderer wrote
  no route at all, and every route was declared unsupported.

## What we don't do

[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall rules** — `<filter>` / `<rule>` policy table
  (OPNsense's primary semantic; doesn't translate cross-vendor).  Rules
  in force make the job `partial`, onto every target, and a row counts
  them.  Up to 0.9.0 they did not
- **NAT** — `<nat>` block (port forwards, outbound NAT, 1:1 NAT)
- **IPsec VPN** — `<ipsec>` configuration
- **WireGuard** — `<wireguard>` config (parse-tolerant)
- **OpenVPN** — server / client instances
- **Web proxy / IDS / IPS** — `<proxy>`, Suricata config
- **Captive portal** — `<captiveportal>`
- **Routing protocols** — FRR / OSPF / BGP plugins (parse-tolerant)
- **PKI / certificates** — `<cert>` / `<ca>`: not read, not kept and
  not written (each is a row of the banner, below).  Until 2026-12-03
  this page said they were kept byte for byte; no code ever kept them.
- **A bridge's ports** — `<bridges>`.  Which ports a bridge connects
  is not translated.  A row names each bridge and the devices of its
  members (`<members>` lists zones, a disabled one is left out), and the
  job is `partial`: connect them on the target by hand, and keep the
  ports of two bridges apart.  ⚠️ Up to 0.9.0 a row named the
  `<bridges>` element alone, and the job could say `completed`.
- **Everything else no reader takes** — each element at the top of
  the document, under `<system>` or under `<OPNsense>`, that the
  parser does not read is a row of the banner: its path, its tags as
  XML writes them, never an attribute, a text or a child —
  `<unbound>`, `<dnsmasq>`, `<cert>`, `<hasync>`, `<system><ssh>`,
  `<system><webgui>`, `<system><group>`, `<OPNsense><Kea>`,
  `<OPNsense><IPsec>`.  Where no element of the path holds a text or
  an element, the last tag is written `<tag/>`: OPNsense reads some
  settings by whether the element is there (`<system><ipv6allow/>`),
  and an empty section (`<ipsec/>`) holds no settings.  An element the
  Tier-3 detector names (`<filter>`, `<nat>`, `<ipsec>`, ...) is the
  walk's row where the walk meets it, and the detector's row where it
  is deeper.  The document's `<version>` and `<revision>` have no row.
  Until 2026-12-03 only the detector's elements had a row, wherever
  their tag appeared in the text and whether or not they held anything
  (`<ipsec></ipsec>` was a row for IPsec).
- **What a reader skips** — each reader takes some children of the
  element it reads (a zone's `<if>`, `<descr>`, `<enable>`, `<mtu>`
  and addresses; a user's name, password hash, group, scope and
  privileges), and every other child is a row by its path, after the
  rows above and bounded with them:
  `<interfaces><lan><blockpriv>`, `<interfaces><wan><spoofmac/>`,
  `<dhcpd><lan><staticmap>`, `<system><user><descr>`,
  `<system><user><authorizedkeys>`,
  `<gateways><gateway_item><interface>` (but for a default gateway an
  interface learns and for a config that marks none, where it says
  which), `<gateways><gateway_item><weight>`,
  a setting of `<snmpd>` or of the os-net-snmp plugin other than
  those it reads (`<OPNsense><netsnmp><user>`).  A child several
  elements hold is one row.  Until the same day nothing a reader
  skipped had a row: a zone's blocking of RFC 1918 networks, a DHCP
  zone's static leases and a user's SSH keys were in no output and no
  row.
- **Authentication servers that are not RADIUS** — LDAP, LDAP + TOTP,
  TOTP, a voucher server, the local database: one row each,
  `<system><authserver>: a server of type ldap, not translated`, which
  names the type and never the host, a bind password or a secret.  A
  type the parser does not know is "a server of a type this parser does
  not read".  A server of type LDAP, with TOTP or without, makes the job
  `partial`: it says who can log in, and no output has it.
- **Proxy ARP and Other virtual IPs** — an address the firewall answers
  ARP for, or routes, and that no interface holds: a row that names the
  mode.  An IP alias is carried (below).

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`opnsense_core_default.xml`** — upstream
  `src/etc/config.xml.sample` (BSD-2-Clause)
- **`opnsense_service_test_config.xml`** — service-layer test
  config from upstream OPNsense core (BSD-2-Clause); WAN/LAN
  zones, DHCP client, DHCPv6 prefix delegation, gateway tracking
- **`opnsense_acl_test_config.xml`** — ACL model test (4 groups +
  5 users, richest local_users surface in the corpus)
- **`user_contrib_supergate_opn25.xml`** — operator-contributed
  real OPNsense 25.x `/conf/config.xml` (8 interfaces with
  USERVLAN/MGMTVLAN/SERVERVLAN/CLUSTERVLAN/IOTVLAN zones, 5 VLAN
  devices tagged 10/11/20/100/150, 2 local users with bcrypt hashes,
  time servers; and, read by nothing and each a row of the banner,
  DHCP in Kea and Dnsmasq with static reservations, Unbound DNS
  local overrides, IPsec, WireGuard and certificates)
- **`opnsense_paramiko_shell_capture.xml`** — regression fixture
  for the paramiko-shell command-echo bug (OPNsense backups
  captured via SSH raw PTY shell originally landed with a literal
  `cat /conf/config.xml\r\r\n` preamble before the `<?xml`
  prolog, breaking ET.fromstring; codec now tolerates leading
  noise via `_trim_xml_prologue`)
- **`opnsense_docs_carp_ha_master.xml`** — upstream
  `opnsense/docs` CARP HA tutorial master config (BSD-2-Clause).
  Two-router CARP pair MASTER side; Wave-B CARP-group wire-up
  reference fixture
- **`opnsense_docs_carp_ha_backup.xml`** — paired BACKUP side of
  the same CARP HA tutorial (BSD-2-Clause).  Together with the
  master fixture closes the headline CARP HA documentation gap

## Common gotchas

- **Time servers.**  OPNsense keeps its time servers in one setting,
  `<system><timeservers>`, joined by one space, and ntpd runs where it
  is set ("NTPs is disabled if no Time servers are configured",
  OPNsense manual, Network Time); the options under `<ntpd>` are lists
  of the servers they are for, matched by their exact text.  The
  parser reads each server that is an address or a host name, in
  order, and the renderer writes the servers of any source the same
  way.  What the tree has no form for is a row of the sections not
  translated, counted and never named: a server marked `noselect`,
  which OPNsense polls and takes no time from, is left out (on another
  device it would be a server like the rest); `prefer` is not kept;
  nor that a server is a pool -- one named in `<ntpd><ispool>`, or any
  name under `pool.ntp.org`, which OPNsense always runs as a pool --
  and each is translated as one server of that name; a word that is no
  address or host name is not read; and the service's own settings
  under `<ntpd>` (the interfaces it listens and queries on, among
  them) are a row naming their elements.  `iburst` is a way of polling
  and is read and not kept.  As a target a server that is no address
  or host name -- one with a space in it, which OPNsense would cut in
  two, or the unspecified address -- is a `<!-- review: -->` comment
  and a warning of the job.  The output names no `<ntpd>` interface,
  and OPNsense with none selected listens on every interface.
  ⚠️ Up to 0.7.7 the time servers of an OPNsense config were read by
  nothing and said by nothing, and none was written onto OPNsense:
  translate a config with time servers again.
- **A review comment shows `--` in a name as `- -`.**  XML allows no
  `--` inside `<!-- -->`, and `-->` ends it: a source account left out
  for its password, named with either, made the output malformed or
  wrote what followed as XML (an account the source never had).  The
  name in the comment is the source's name with a space after each
  hyphen that another follows.
- **What OPNsense holds and does not run is left out, and said.**
  Read in OPNsense's own code (core, tag 25.1): an account is locked
  where `<disabled>` holds anything but `0` or nothing (`auth.inc`,
  `!empty`); a DHCP zone is served only where it has an `<enable>`,
  whatever that holds (`dhcpd.inc`, `isset` -- so `<enable>0</enable>`
  is served); a static route is not installed where `<disabled>` holds
  anything but `0` or nothing (`system.inc`); and a gateway's
  `<disabled>` is a boolean field, `1` when it is disabled. Each is
  left out of the translation, and the migrate banner lists it under
  "Statements the source held and did not run": `disabled: system
  user` (naming no account), `disabled: dhcpd <zone>`, `disabled:
  staticroutes route`, `disabled: gateways gateway_item`, one row with
  a count for those that read alike.  A locked account onto OPNsense
  is the exception: it is written with its password and
  `<disabled>1</disabled>`, and what of it is not carried (its
  `<descr>`, its `<expires>`) is a row by its path; one with no
  password is left out there too.  A route through a disabled
  gateway is listed as a route through a gateway with no address.  An
  account whose `<expires>` holds a date is carried with no expiry,
  since no target is given the date, and a row says so: OPNsense locks
  it a day after that date, which may already be past.  ⚠️ Up to 0.8.2
  a locked account was written onto every target as one anybody with
  its password could log in with, and a DHCP zone with no `<enable>`
  was written as a server: translate such a config again.
- **A static route in force that is in no output makes the job
  `partial`** (after 0.9.0).  A row says so for a route with no
  `<network>` or no `<gateway>`, for one through a gateway with no
  address (a disabled gateway among them), and for a default gateway
  whose address is not an address or is learned by an interface other
  than by DHCP (PPPoE, say).  **A config that marks no gateway as
  upstream has a default route all the same:** OPNsense uses one of the
  others, and the parser follows its order (`Routing/Gateways.php` and
  `system.inc` of OPNsense 26.7.11; older releases not checked): the
  lowest priority number, where none stated counts as 255, and of two
  level ones the later in the config.  What an interface learns comes
  after those at a level, with the number of its own gateway item, or
  254, or 255 for a tunnel.  So behind a DHCP client a gateway of the LAN
  is not the default; ahead of one, or behind PPPoE and the like, no
  default is written and a row that says so holds the job.  A gateway
  that is marked as down is passed over.  One on an interface that is off
  is not, and is refused when it is chosen, so there is no default route
  then.  Where a static route states the default, that route is the one
  in the output, beside a gateway that is marked as upstream too: static
  routes are set last.  A gateway that is not the default and that
  no route goes through has a row too, and holds nothing.  Up to 0.9.0
  such a job could say `completed`.
- **An interface that gets its address by PPPoE, PPP, PPTP or L2TP, or
  from the prefix another interface is given** (Identity Association),
  is an interface with no address on every target: the tree has no form
  for it.  A row names the interface, both families in it, and the job is
  `partial`; an interface with no `<enable>` has the row and holds
  nothing.  An address with no `<subnet>` is said the same way.  ⚠️ Up to
  0.9.0 there was no row and the job could say `completed`, and
  `<ipaddr>pppoe</ipaddr>` with a `<subnet>` beside it was written as
  the address `pppoe/32`.
- **A user whose password cannot be carried is left out** as a target,
  with an XML comment in its place.  Up to 0.7.7 the `<user>` element
  stayed, with no `<password>`.  A password the source holds as typed
  (IOS-XE `password 0`, AOS-CX `password plaintext`) is one of them:
  `<password>` is the hash `password_verify()` checks a password
  against, and up to 0.7.7 the typed string was written there.
- **Driver names onto another vendor** — an OPNsense interface is
  named for its FreeBSD driver, and the port translator reads some
  drivers' names (`igb0`, `ix1`, `em0`) and not others (`igc0`).
  One it does not read is left as it is on the target (`set
  interfaces igc0 ...` in a Junos config), and with no devices
  declared the job is `partial` and lists it in
  `untranslated_ports` until an entry of `port_rename_map` gives it
  a name.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **Between two OPNsense configs a zone keeps its key.**  The
  parser names an interface by its device and keeps the key of the
  zone it was assigned to (`wan`, `lan`, `optN`), and the renderer
  writes the zone under that key again: `<wan><if>igb0</if>` is
  written `<wan>`, with the `<dhcpd>` zone and a `<vip>`'s
  `<interface>` that name it.  A port map moves the device and not
  the key (`igb1` to `igb5` writes `<lan><if>igb5</if>`).  A key two
  zones of the tree state is kept by the first, and a key no element
  can have is not kept: such a zone is written under its device's
  name, and a review line holds the job.  ⚠️ Up to 0.8.2 no key was
  kept: `<wan><if>igb0</if>` was written `<igb0>`, `<lan>` `<igb1>`,
  and `<dhcpd>` followed, in a job that said `completed`.
- **From another vendor a zone is keyed by its interface's name.**
  Another platform has no zone key, so the renderer makes one of the
  name (lower case, any other character `_`, `if_` before a leading
  digit: `GigabitEthernet0/1` is `<gigabitethernet0_1>`).  The output
  then has no `wan` or `lan` zone unless an interface is named so;
  OPNsense gives those two keys meaning of their own, so assign the
  zones before loading the output.  Nothing of the source is lost,
  so the job does not say so.
- **A DHCP pool goes with its zone's port.**  `<dhcpd>` is keyed
  by zone (`<lan>`), and the pool's interface is the device
  `<interfaces>` assigns to that zone (`<lan><if>igb1</if>`), so on
  another platform the pool is bound to the port that device
  became — and named after it, where the target names a pool after
  its interface (`ip dhcp pool GigabitEthernet0_1`, Junos
  `pool_ge_0_0_1`).  A pool whose zone `<interfaces>` does not have
  has no interface to be on: it is left out, and the migrate banner
  names the zone (`<dhcpd><opt9>: no <opt9> in <interfaces>, so its
  DHCP pool has no interface`).  Two zones assigned to ONE device
  are not handled: both pools are then on that port, and a target
  that names a pool after its interface writes two pools of one
  name (Junos reads its own two back as one).  OPNsense's own
  output then has the first zone's key twice under `<dhcpd>`
  (`<lan>`, and `<lan>` again), where up to 0.7.7 it had the two
  zones' (`<lan>`, `<opt1>`).  A real config is not expected to have that
  — a device is assigned to one zone — which has not been checked
  against OPNsense's own validation; look for it in a `config.xml`
  edited by hand.  As a source, a pool serves the subnet of its
  zone's own address (the zone's `<ipaddr>` and `<subnet>`), and the
  parser gives the pool that subnet as its network; a zone with no
  static address (a DHCP client, say) gives the pool none.  Up to
  0.7.7 the parser gave no pool a network, so a target that states
  one wrote none.  On IOS-XE CLI a pool with no network is not
  written, and a `review:` line in its place and a warning of the
  job say so; write the pool by hand.  On Junos it is written with
  its range and no `network`, which Junos has not been shown to
  take.  On an OPNsense TARGET a pool
  is written
  under the zone of its interface.  One that names no interface (an
  IOS-XE pool that serves clients a relay
  forwards, a Junos pool whose server group binds no interface) is
  written under `<lan>`, and an EOS pool, whose own
  name is where its interface goes, under a zone of that name
  (`<users>`): either serves nothing unless the output has a zone
  of that name, and read back such a pool is left out.  The
  validation report lists `/dhcp-servers/pool` as lossy for every
  pool written onto OPNsense, a bound one included.  Bind the pool
  to an interface, or move it by hand.
  ⚠️ Up to 0.7.7 the pool's interface was the zone's NAME: a Junos
  output bound its DHCP server to `interface lan`, FortiOS wrote
  `set interface "lan"`, and an OPNsense output had `<dhcpd><lan>`
  beside an `<interfaces>` with no `<lan>` in it.
- **A pool's lease is the one its zone hands out.**  OPNsense
  writes `default-lease-time 7200;` and `max-lease-time 86400;` at
  the top of its `dhcpd.conf`, and a zone's own lines only from a
  `<defaultleasetime>` or `<maxleasetime>` that is not empty
  (`dhcpd.inc`, 24.7); ISC dhcpd gives no lease longer than the
  maximum in force (its `dhcpd.conf` manual).  As a source, a zone's
  lease is its default, or two hours where it states none, no longer
  than its maximum, or a day; a `<maxleasetime>` longer than that is
  the longest lease a client may ask for, which no other platform's
  pool here carries, and the migrate banner lists it.  Onto
  OPNsense, a lease over a day is written as the zone's
  `<maxleasetime>` as well as its `<defaultleasetime>`, so that
  OPNsense's own maximum does not cut it to a day, with a `review:`
  comment (which asks for no change: the output hands out the lease,
  and the job is not held for it): OPNsense's DHCP page will not
  save a maximum that is not higher than the default ("higher than
  the default lease time", `services_dhcp.php`), so raise it there
  before the page is next saved.  ⚠️ Up to 0.8.2 a zone that states
  no default lease was read as a lease of a day, and a lease over a
  day was written as `<defaultleasetime>` alone, which OPNsense
  hands out as a day.
- **A lease that does not end, onto OPNsense**, is written as
  4294967295 seconds, the number the tree holds it as.  OPNsense's
  DHCP page takes it: it checks a lease only to be a number of at
  least 60 seconds, the maximum to be higher than the default, and
  writes both into `dhcpd.conf` as they stand (`services_dhcp.php`
  and `dhcpd.inc`, 24.7).  ISC dhcpd, the server it configures, has
  no lease that does not end: `ack_lease()` (`server/dhcp.c`, ISC
  DHCP 4.4) records a lease of `INFINITE_TIME` (0xffffffff) as
  ending at `MAX_TIME` (0x7fffffff, `includes/dhcpd.h`), on
  2038-01-19, and tells the client the seconds until then in option
  51, never the 0xffffffff RFC 2131 reserves for a lease that does
  not end.  The number is written all the same, the closest form
  there is, with a `review:` comment in the zone and a warning of
  the job that say so.  ⚠️ Up to 0.8.2 the output said nothing of
  it.
- **A pool with no range, onto OPNsense.**  OPNsense's ISC DHCP
  plugin (`opnsense/plugins`,
  `net/isc-dhcp/src/etc/inc/plugins.inc.d/dhcpd.inc`) serves an
  enabled zone whose interface has an IPv4 address and writes a
  `range` line for each such zone's pool, and its GUI saves no zone
  without a range ("A valid range must be specified.").  So a pool
  the source states no range for -- a Junos or IOS-XE pool with no
  range hands out every host of its network -- or one end of one is
  written a `<range>` of its network's hosts, less the addresses the
  output gives its own interfaces.  A zone takes one range: where
  those addresses split the span, the largest run is written and the
  review comment says the others are not handed out.  A pool that
  can be given no range (no network, a range outside its network, no
  address left) is a `<!-- review: -->` comment under `<dhcpd>` in
  place of its zone, where the zone's interface has an IPv4 address
  in the output; on a zone OPNsense does not serve, it is written as
  it stands.  Each is also a warning of the job.  ⚠️ Up to 0.7.7 such
  a pool was an enabled zone with no `<range>`, and nothing said so.
- **A lagg's members** — OPNsense adds only an unassigned interface
  to a lagg ("Only unassigned interfaces can be added to LAGG",
  docs.opnsense.org, Other Types), so a member is named in `<laggs>`
  alone, and Netcanon gives it a port record of its own that names
  its lagg.  Onto OPNsense, a member of a LAG is written in the
  lagg's `<members>` and in no zone of `<interfaces>`; where the
  source gave the member something a zone would carry (a
  description, an MTU, an address, a disabled state), a comment in
  the `<lagg>` names the member and the elements not written, never
  their values.
  ⚠️ Up to 0.7.7 the members had no record: a target that writes a
  LAG on each member's own stanza (EOS, AOS-CX, IOS-XE, IOS-XR,
  NX-OS, OS10, Junos) wrote the LAG with no member, or none at all,
  in a job that could be `completed`; and an OPNsense output
  assigned each member a zone of its own.
- **Declaring an OPNsense device** — BSD device names are the
  system's and are lower-case, so with both devices declared on the
  API or in the Interface rename modal an override typed in another
  case (`IGB0`) is read as the port
  `igb0`, not as a second interface.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **Backup capture artifact** — OPNsense backups via SSH +
  `cat /conf/config.xml` historically left a `cat /conf/config.xml\r\r\n`
  prefix and trailing shell prompt on disk.  The collector now
  strips both; the codec tolerates leading noise on parse for
  legacy backups already on disk.
- **Bcrypt password hashes** — kept as they are between OPNsense
  configs.  Onto a target that does not take a bcrypt hash the
  account is not written: a `review:` comment stands in its place, a
  warning says so, and the job is `partial`.  Set the password on
  the target.
- **Self-signed cert chains** — not read and not kept: `<cert>` and
  `<ca>` are rows of the Tier-3 banner, and a translation or a
  sanitised config, which is written from the parsed tree (see
  [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)), holds no
  certificate and no private key.  Until 2026-12-03 this page said a
  chain was kept byte for byte and its private key stripped; neither
  was done.
- **VLANs render-side** — early codec version silently dropped
  `CanonicalVlan` entries because there was no `<vlans>` render
  block; fix + regression test landed in the same commit
  (operator-contributed fixture surfaced this).
- **VLAN devices** — a `<vlan>` is a device, named by its
  `<vlanif>`: OPNsense names a new one `vlan01`, `vlan02` ... (older
  configs `<parent>_vlan<tag>`), or takes a typed `vlan0` and digits
  and dots, so the digits of the name are NOT the tag.  The parser
  gives each device the record of the zone that assigns it (or a
  record of its own where none does), with its parent from `<if>`:
  on a port or a LAGG it is a sub-interface of it (above); on a
  bridge or a zone's key it is typed
  `ianaift:l3ipvlan`, and
  the VLAN is named after the device, its `<descr>` the VLAN's
  description.  A `<vlan>` with no `<vlanif>` makes no device: it
  is kept as a VLAN with nothing on it, without the port its `<if>`
  names, and a row in the job names the VLAN and that `<if>`.  A
  target that writes such a VLAN as an interface gives it a parent
  and a name of its own (FortiOS and RouterOS write `vlan<id>` on
  the parent they choose).  ⚠️ Up to 0.8.2 nothing said the parent
  was not translated.  The renderer writes each VLAN
  interface as the device of that name on its parent, and no zone for
  a device that holds nothing a zone holds.  A name OPNsense's VLAN
  form would refuse (`Vlan.php`: `vlan0` and digits and dots, `qinq0`
  ... on a parent whose name holds `vlan`, or `<parent>_vlan<tag>`) is
  written with a `<!-- review: -->` comment beside it; an SVI from
  another vendor is named `vlan0.<id>`.  A device on a device of one
  802.1Q tag on a port or a LAGG is QinQ: where the device it rides on
  states `<proto>802.1q</proto>`, it is a sub-interface of that port
  with two 802.1Q tags, the other device's outside and its own
  inside, and reaches IOS-XE, IOS XR, EOS, Junos, RouterOS and
  FortiOS with both.  ⚠️ Up to 0.8.2 it was a VLAN interface of its own tag and a
  VLAN no port carried.  Not translated, and said in
  a row: a device that is not one 802.1Q tag (`802.1ad`, or a blank
  `<proto>` on a device another VLAN rides on, which OPNsense sends as
  802.1ad; a tag outside 1-4094), with what rides on it, its zone and
  a DHCP pool on it; a device on a device that is not one tag on a
  port or a LAGG (a third tag, or a tag on a bridge's VLAN); and a
  `<pcp>` other than 0, whose VLAN is kept.
  Onto another vendor, a device on a bridge or a zone's key is the
  VLAN interface of its `<tag>`, whatever its name (`vlan0.5` of tag
  10 is VLAN 10's; up to 0.8.2 it was VLAN 5's); on a port it is a
  sub-interface named by its tag.  The bridge or the zone itself is
  written by RouterOS and FortiOS alone: onto any other vendor the
  VLAN interface is on no parent, and where no port carries its VLAN
  (a bridge's members are not read as members of the VLAN) the job
  says so for each parent and is `partial`.  ⚠️ Up to 0.8.2 the job
  named only the parent, as a name it could not translate.
  Guarded by
  `tests/unit/migration/codecs/opnsense/test_a_vlan_device_is_defined.py`,
  `test_a_vlan_on_a_vlan_is_two_tags.py`,
  `test_a_vlan_device_is_its_tag.py` and
  `tests/unit/migration/test_a_vlan_parent_lost_is_said.py`.
- **Backup-side**: requires `paramiko_shell` collector strategy
  in the device-definition YAML (`opnsense_shell_menu: true`).

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../COMPARISON.md`](../COMPARISON.md) — Capirca / Aerleon for
  firewall ACL translation
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md)
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md)
