# Cisco IOS-XE — What works for me?

If you operate Cisco IOS-XE devices and want to know what Netcanon
does for you, this is the page.

## TL;DR

Two codecs ship for the IOS-XE family:

- **`cisco_iosxe_cli`** — `show running-config` text **bidirectional**
  (parse AND render).  Cisco IOS-XE CLI is used as both a translation
  *source* and a *target* throughout the walkthrough corpus and
  `tools/demo.py`.  **Certification: certified.**
- **`cisco_iosxe`** — NETCONF / OpenConfig XML.  **Certification:
  best_effort** (Phase 0.5 stub render — parses richly, renders the
  subset Netcanon's NETCONF stub knows how to emit).  Use only when
  you specifically need NETCONF output.

  > **Fixed: a job onto this codec no longer reports what it drops
  > as translated.**  The codec writes interfaces, and of an
  > interface its name, description, state, type, addresses and VRRP
  > groups, and the v1/v2c SNMP (below).  Its
  > capability matrix declared the other surfaces by a marker, which
  > does not cover the leaves under it, so a job's report listed a
  > local user, a LAG, a VRF, a DHCP pool, a VLAN's members and an
  > interface's VRF or LAG membership as `supported` — and a config
  > of a local user and a LAG with no hostname was `completed` with
  > an output that held neither.  Each is `unsupported` now and holds
  > the job `partial`.  If you took a `completed` job onto
  > `cisco_iosxe` to mean nothing was lost, re-run it and read the
  > report.

  > ⚠️ **Up to 0.8.2 the NETCONF parser said nothing of what it did
  > not read, and put each sub-interface's addresses on its port.**  A
  > switchport, a LAG member's `aggregate-id`, a VLAN interface's
  > `<routed-vlan>` addresses, an interface's MTU and every native
  > element but SNMP were in no output, in jobs that said `completed`.
  > Each element no reader takes is a row now, by its path of tags
  > (never a value), and a sub-interface whose index is not 0 is an
  > interface of its own, `<port>.<index>`, with the 802.1Q tag the
  > document states (`<vlan><config><vlan-id>`).  If you translated a
  > NETCONF document before, re-run it and read the rows.

  > ⚠️ **The NETCONF parser reads no static route, and up to 0.9.0 the
  > job could say `completed`.**  Each place of the document that states
  > one (`<native><ip><route>`, a VRF's `<route><vrf>` below it, any
  > `<static-routes>`: OpenConfig's and the IETF's) is a row that holds
  > the job `partial` now, by its path and with no address.  A container
  > with no route in it has no such row.  The names below
  > `<native><ipv6><route>` were not found in a Cisco page, so any value
  > there counts, a mere setting too.  Write the routes on the target
  > by hand, or translate the output of `show running-config`.

  > ⚠️ **Up to 0.8.2 the NETCONF renderer wrote a sub-interface as an
  > interface of its own name, with no tag, and wrote no MTU.**  A
  > routed sub-interface from any source (`GigabitEthernet2.10`, a
  > Junos `unit 10`) came out as a top-level `<interface>` no IOS-XE
  > device has.  It is written under its port's `<subinterfaces>` now,
  > with its index, description, `enabled`, tag (`openconfig-vlan`
  > `<vlan><config><vlan-id>`), addresses and VRRP groups; and an
  > interface's MTU is `<config><mtu>`, the payload, as IOS-XE's own
  > `mtu` counts it (inferred from Cisco's OpenConfig reference, which
  > shows the leaf on NX-OS).  A sub-interface of two tags is left out
  > (one `<vlan-id>` would take the outer VLAN's frames alone), and a
  > sub-interface's own MTU is not written (OpenConfig has no leaf for
  > it): each is a `review:` comment and holds the job `partial`.  A
  > unit whose port is neither an interface of the config nor a port (a
  > Junos `st0.1`) is written under its own name, as the CLI codec
  > writes it.  Sub-interface 0 is the port: its description, where
  > the port states none, and its `enabled` are the port's.  If you sent
  > a sub-interface to NETCONF before, re-run the job.

  > **Fixed in #482 — re-check any NETCONF output produced before it.**
  > Used as a migration **target**, this codec previously dropped
  > foreign port names instead of translating them, and because
  > unmappable names are *deleted* rather than preserved, the interfaces
  > carrying them went with them.  Measured across five source codecs,
  > 96% of interfaces were lost — 100% from Arista EOS, Cisco NX-OS and
  > Aruba AOS-CX — leaving a near-empty render that the job still
  > reported as `completed`.  It now shares the `cisco_iosxe_cli`
  > port-name bridge (same platform, different wire format), so Cisco
  > port names are emitted natively.  If you migrated **to**
  > `cisco_iosxe` previously, re-run the translation and diff the
  > interface list before trusting the earlier output.  Management
  > interfaces (`Management1` / `mgmt0` / `mgmt`) are still dropped, as
  > they are for `cisco_iosxe_cli` — that is reported in the job's
  > warnings, not silent, and in its status: with no devices declared
  > the job is `partial` and lists each in `unresolved_ports` until a
  > `port_rename_map` entry gives the port a name or confirms the drop.
  > So is a tunnel onto a target with no form for one, and a
  > `VirtualPortGroup` onto every other platform: no other vendor has
  > one.  And a port whose name the codec does not read — the
  > one-number ports of a virtual router, `GigabitEthernet1` — is left
  > under that name on every target and listed in `untranslated_ports`:
  > give it the name it is to have.  So is a name a route goes out of
  > that the config has no stanza for and the codec does not read
  > (`Serial0/1:2`, `POS2/0/1`, `Dialer1`); up to 0.8.2 such a job
  > could say `completed`.  (Not between the CLI codec and the NETCONF
  > one: they are one platform, and the name is IOS-XE's own on both.)

For 95% of operators wanting to translate IOS-XE configs to other
vendors (or vice versa), use `cisco_iosxe_cli`.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- `hostname`, `domain`, DNS / NTP / `syslog_servers` (`logging host
  <ip>` harvest + render, promotion #1 — applies to `cisco_iosxe_cli`).
  `timezone` (`clock timezone`) is read and written for UTC and a
  zone that is one offset all year: an offset with no `clock
  summer-time` beside it is the tz database's fixed zone of that offset
  (`clock timezone EST -5 0` is `Etc/GMT+5`), and one beside it is a
  row and no zone.  A zone from another platform that is not one offset
  all year (`Europe/Berlin`) is written as a comment line that holds
  the job, IOS-XE taking an offset and a summer-time rule and no name;
  whether it takes the label `UTC-5` that is written is not
  established.  Over NETCONF (`cisco_iosxe`) the zone is the native
  `/native/clock/timezone` (`zone`, `hours` -23 to 23, `minutes` 0 to
  59, with `summer-time` beside it; Cisco-IOS-XE-native for IOS-XE
  17.12), read and written the same way, a name that is not one
  offset all year as an XML comment that holds the job; the obsolete
  `offset` leaf is a row.  ⚠️ Up to 0.8.2 the NETCONF codec read and
  wrote no zone.  The NETCONF `cisco_iosxe` stub renders interfaces
  (with their VRRP groups), the v1/v2c SNMP and the time zone only,
  so the rest of this list applies to `cisco_iosxe_cli`.
- Interfaces — name, description, enabled state, IPv4 + IPv6
  addresses, MTU, `ip mtu` (the IP MTU, a field of its own; ⚠️ not
  read up to 0.7.7), `ipv6 mtu` (the IPv6 MTU, a field of its own;
  ⚠️ not read up to 0.8.2), VRF binding, `kind` override.  A DHCP
  client (`ip address dhcp`; its `client-id` and
  `hostname` options are not read) — ⚠️ written and not read up to
  0.7.7, so an IOS-XE interface that takes its address by DHCP was an
  interface with no address on every target.  Beside a static address
  (another platform's interface can have both) the client is a `!
  review:` line and the job is `partial`; ⚠️ up to 0.8.2 both lines
  were written, in a job that did not say so.  IOS-XE to IOS-XE writes
  what was read.
- A tunnel's two ends: `tunnel source` (an address, or an interface,
  its type and number together or apart) and `tunnel destination` (an
  address or a host name) -- ⚠️ not read up to 0.7.7, so a tunnel was
  written with no ends, onto IOS-XE itself as well.  IOS-XE CLI,
  EOS, IOS XR, NX-OS, Junos, RouterOS and VyOS write them (as the
  destination EOS an address, IOS XR and RouterOS an IPv4 address,
  NX-OS an IPv4 address or a host name, and Junos and VyOS an
  address; as the source IOS XR and NX-OS an interface or an IPv4
  address, Junos and VyOS an address and RouterOS an IPv4 address:
  any other is a
  review line there, and the job is `partial`; Junos writes the ends
  only under a `gr-` or `ip-` device, so map a tunnel to one); onto
  any other
  target the three paths are listed unsupported and the job is
  `partial`.  `tunnel source
  dynamic` (or `destination`) is not read, and is a row of the sections
  not translated.
- A tunnel's mode, read by its words: `gre`, `gre ip` and `gre ipv6`
  as GRE, `ipip` as IP-in-IP, `ipsec ipv4` and `ipsec ipv6` as
  IPsec, `vxlan` as VXLAN; and a tunnel that states no mode line is
  GRE (Cisco's command reference: "The default is GRE tunneling."),
  where its name is `Tunnel` and a number; a name such as
  `tunnel-ip6`, which IOS has no tunnel interface for, is given no
  kind.
  Any other mode (`gre multipoint`, `ipv6ip`, `ipip
  decapsulate-any`, ...) leaves the tunnel with no kind, and is a row
  of the sections not translated; so is a `tunnel` setting the tree
  does not hold (`tunnel key`, `tunnel protection`, `tunnel vrf`,
  ...).  Onto IOS-XE a tunnel of no kind, or of a kind the renderer
  writes no line for, is written with no mode line, which IOS reads
  as GRE, under a `! review:` line that says so, and the job is
  `partial`.  ⚠️ Up to 0.8.2 nothing in the stanza said so.
  ⚠️ Up to 0.8.2 a mode was read by its first word, so a multipoint
  tunnel was written as `tunnel mode gre ip` and an `ipv6ip` tunnel
  as IP-in-IP, a tunnel with no mode line had no kind, and the
  settings were left out with nothing said.
- VLANs — ID, name, tagged/untagged port lists, SVI L3 (via
  VLAN-centric projection from the `switchport` per-interface form).
  A line of several (`vlan 20-22,30`) is each of them, with the name
  below it; a later `vlan 21` says something of VLAN 21 alone, and a part
  of the list that names no VLAN has a row and the job is `partial`.
  ⚠️ Up to 0.9.0 the CLI codec read the first VLAN of such a line and
  not the others, and the job could say `completed`
- One name, one VLAN, in a CLI output — Cisco's command reference (IOS
  XE 26.x, Catalyst 9200, `vlan`) says that a VLAN's name has to be
  unique; it does not say what the switch does with a second one.
  Another platform can give two VLANs one name.  Each VLAN is written;
  the first keeps the name, and a later one is written with no `name`
  line, so the switch calls it `VLAN` and its id in four digits.  A
  `! review:` line gives the VLAN and the name it lost, and the job is
  `partial`.  A name the switch gives another VLAN by itself is left out
  the same way: `default` on any VLAN but 1, and `VLAN0021` on VLAN 20
  where VLAN 21 has no name.  Names that differ in upper and lower case
  alone are both written, with no line: the page does not say whether
  they are one name.  ⚠️ Up to 0.9.0 the name was written for each of
  them, in a job that could be `completed`.
- A VLAN out of service (CLI codec) — `state suspend` and `shutdown`
  below its `vlan` line, and `shutdown vlan <id>`, which is written below
  the `vlan` line.  They are two settings, and taking one back leaves the
  other.  By Cisco's guides `shutdown` is for VLANs 2-1001 alone, so
  another platform's VLAN above 1005 is suspended instead; VLAN 1 and
  1002-1005 take neither, and get a `! vlan <id> -- review:` line that
  makes the job `partial`.  A NETCONF output has no VLAN state, and a row
  names the VLAN.  ⚠️ Up to 0.9.0 none of these was read, and the VLAN was
  in service in the output
- Static routes
- LAGs (`Port-channel<N>` reconciled with cross-vendor names like
  `ae<N>` / `trk<N>`); `Port-channel<N>.<M>` is a sub-interface of
  the LAG, read as an interface with its tag and not as a LAG of its
  own

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- SNMP v1 / v2c / v3 USM (community, contact, location, trap-hosts;
  v3 with auth + priv per user).  The CLI codec reads every
  community, `RO` or `RW` (read-only where the line says neither);
  one with a `view` or an ACL is left out, with a row.  `no
  snmp-server` switches SNMP off, and a device then prints no
  community; a text that holds both is translated, and a row says that
  SNMP may be off.  A trap host is read with the community its host line names, and written with
  the community its source sends it (the tree's first, where the
  source names none for it); with none -- a config whose every
  community has a `view` or an ACL holds none -- it is a `review:`
  line, and the job is `partial`.  A host sent a community that is
  no `snmp-server community` of the tree is a `review:` line too:
  IOS makes a host line's community that is no community of the
  device one of its own (Cisco, `snmp-server host`), and any host
  could query with it.  An address the source sends two
  communities is written once, with the first: "each succeeding
  command overwrites the previous command" for the same host and
  kind of notification (Cisco, `snmp-server host`), so two lines
  would say two hosts of a device that keeps the last.  Each other
  host of the address is a `review:` line, and the job is
  `partial`.  Up to 0.8.2 every host was written with the
  tree's first community.  A host line that names a VRF (`vrf
  <name>`) or a UDP port other than 162 (`udp-port <n>`) is not
  read, and a row says so: the tree holds no host's VRF or port,
  and every output writes a host in the global table, to port 162.
  Up to 0.8.2 such a line was read as a host there.  A host sent
  v1/v2c informs (`informs`, which the host acknowledges and the
  device sends again until it does) is read as one, and written
  `snmp-server host <address> informs version 2c <community>`; an
  `informs version 3` line is a row, since an SNMPv3 inform is sent
  as a user of the receiver's engine, which the tree does not hold.
  Onto Junos, VyOS, FortiOS, RouterOS, OPNsense and IOS-XE over
  NETCONF such a host is a `review:` line naming `informs`, no
  host, and the job is `partial`.  Up to 0.8.2 an informs line was
  read as a trap host, and a host sent traps and informs with one
  community was two equal trap hosts.
  Up to 0.7.7 such a host was written `public` under a review
  line, and a host line that sends SNMPv3 notifications
  (`... version 3 ...`) was read as a v2c host, and from 0.8.0 to
  0.8.2 it was a row.  It is now read as a host sent SNMPv3
  notifications as its user, at its level (`version 3 priv <user>`), and
  written as one only beside a user of that name in the output:
  a host whose user is absent, or refused with its keys, is a
  `review:` line, and the job is `partial`.  A `version 3` line
  with no level is not read (a row).
  A v3 user whose group reads, writes or is sent a view that is not
  every object (a view defined only by `iso` or `1`, included) or a
  view the config does not define, or is bound to an ACL or a context,
  or whose own line names an ACL (`access <acl>`: up to 0.8.2 such a
  line was not read, and the user was lost with nothing said), is left
  out with every host sent notifications as it, and a row counts them
  and names neither: the tree holds a user's group by its name only,
  and written without its restriction the user would read more
  objects, or be in a group the output does not declare.  Up to 0.8.2
  such a user was written onto every target that writes one, in jobs
  that said `completed`.  A user whose group names no view, or whose
  group the config does not state, is kept.
  What a kept user's group grants it -- read access to every object,
  or read and write access to it, from the entry of the group the user
  meets -- is held, and an output declares the group with it
  (`snmp-server view all-objects iso included`, `snmp-server group <g>
  v3 <level> read all-objects`, with `write all-objects` where it
  writes).  A user that meets no entry of its group (a group the
  config does not declare, or no entry at the user's level or a weaker
  one) reads nothing (RFC 3415), and the tree says so: an output that
  has groups writes it into its group and declares no entry it meets,
  with no line, between two configs of this platform as well; onto
  NX-OS, whose group is a role, and RouterOS a `review:` line says so.
  A user whose group's entry at its level names no read view reads the
  platform's default view, which the tree does not hold: it is written
  into its group under a `review:` line, and the job is `partial`,
  between two configs of this platform as well.
  Up to 0.8.2 every kept user was written into a group the output did
  not declare.
  A v3 user's protocols are written as the `snmp-server user`
  syntax line names them: `auth` md5, sha (SHA-1) or, from
  17.10.1a, `sha-2 256|384|512`; `priv` des, 3des or `aes
  128|192|256` (Cisco, SNMP Configuration Guide, IOS XE 17).
  IOS-XE has no SHA-224 and pairs SHA-2 with AES only, so a user
  of SHA-224, or of SHA-2 with DES or 3DES, is a `review:` line in
  place of the user, and the job is `partial`.  A release before
  17.10.1a takes no `sha-2`, and from 17.11.1a MD5, DES and 3DES
  are disabled by default (Cisco Field Notice FN72509): such a user
  is written as the source has it, and the device may refuse it.
  Up to 0.8.2 a SHA-2 was written as one token (`auth sha256`),
  which IOS-XE does not take, and a `sha-2` line was not read.
  MD5 and SHA-1 give a key shorter than AES-192 or AES-256 takes,
  and IOS-XE extends it with Cisco's method ("as per
  CISCO-SNMP-USM-OIDS-MIB": Cisco, AES and 3-DES Encryption Support
  for SNMP Version 3), where another platform may use the AES
  draft's, and a manager set for one does not decrypt a user made
  with the other.  So such a user from Arista EOS (the draft's
  method) or written FortiOS `aes256` (not Cisco's) is a `review:`
  line in place of the user, and the job is `partial`; from a
  platform whose method no vendor page found names, it is written
  under a `!` comment line that asks for a check on the device.
  Up to 0.8.2 each was written as it stood, in a job that said
  `completed`.
- SNMP over NETCONF (`cisco_iosxe`).  OpenConfig has no SNMP model;
  IOS-XE states its SNMP in Cisco's native one,
  `<native><snmp-server>` (Cisco-IOS-XE-native, with the nodes
  Cisco-IOS-XE-snmp adds to it; the
  [YangModels repository](https://github.com/YangModels/yang/tree/main/vendor/cisco/xe)
  holds both for each release).  The codec reads a community
  (`community-config`, `permission` `ro` -- the default -- or `rw`;
  the older `community` list with its `RO` / `RW` leaves), the
  location, the contact and a v1/v2c trap host (`host-config`'s
  `ip-community`, and `ip-community-port` at port 162; the older
  `host` list), and writes each back as a `community-config` entry
  and an `ip-community` entry of version `2c`, as the CLI codec
  writes a host line.  Left out, each counted in a row that shows no
  value: a community with a `view` or an ACL, one stored encrypted
  (`encryption` other than `0`), one with a setting the codec does
  not read; a host in a VRF (`ip-vrf-community`, `vrf`), one sent to
  another UDP port, one stored encrypted, one sent SNMPv3
  notifications; and every other element of `snmp-server` (an
  SNMPv3 user or group, a view, a trap setting).  No SNMPv3 user is
  read or written over NETCONF.  A v1/v2c host with an `informs`
  leaf is read as a host sent informs (up to 0.8.2 it was read as a
  trap host); as a target it is an XML comment with `review:`, not
  an entry, and the job is `partial`, since where an `informs` leaf
  goes in an `ip-community` entry is not established.  What the CLI codec writes as a
  `review:` line -- a host with no community, one whose community is
  none of the device's, a second host of one address, one sent
  SNMPv3 notifications -- is an XML comment that says the same, and
  the job is `partial`.  A value is the text of an element and is
  written whole, so a community with white space or a quote in it is
  written as it stands (the CLI codec leaves such a community out);
  whether the device takes it is for the device to say when the
  `<edit-config>` is sent.  The elements are those of IOS-XE 17.x:
  no 16.x release has `community-config` or `host-config`.  The
  output is now the `<config>` element an `<edit-config>` carries,
  holding the OpenConfig `<interfaces>` and, where there is SNMP or a
  time zone to write, the native `<native>`.  ⚠️ Up to 0.8.2 the NETCONF codec read
  and wrote no SNMP: a document's communities, location, contact and
  hosts were in no output, and onto `cisco_iosxe` a source's were
  dropped (each `unsupported`, the job `partial`).
- RADIUS servers
- DHCP server pools (network, range, the interface that serves the
  pool, default router, DNS servers, domain name and lease; not the
  pool's name, an option or a manual binding -- see "Lossy paths")
- Local users, where the target takes the secret's form (see
  "Hash portability" under "Common gotchas"); a `nopassword`
  account is a review line on every target
- VXLAN (`cisco_iosxe_cli`) -- VLAN↔VNI bindings (`vlan configuration
  <id>` / `member evpn-instance 1 vni <vni>`) and the `interface nve1`
  VTEP.  A VNI with no multicast group is written `member vni <vni>
  ingress-replication`, Cisco's form for the other way to replicate its
  broadcast (a bare `member vni <vni>` up to 0.8.2); where a source
  does not say how a VNI replicates, a review line stands there.  A
  line of a range (`member vni 10010-10012 mcast-group <group>`) is
  read as each of its VNIs'.  A second address after the group is not
  read, since Cisco does not say which VNI has which group of such a
  range; nor is a list with commas.  Such a line has a row in the
  Tier-3 list and a review line for each of its VNIs in an NX-OS or
  IOS-XE output.  ⚠️ Up to 0.8.2 no line of a range was read, and its
  VNIs were in no output.
  A VNI that is a VRF's is `member vni <vni> vrf <name>` alone, and the
  VLAN it is on has `member vni <vni>` with no EVPN instance.  As a
  target, a VTEP whose source no record states (a VyOS
  one that states none, one whose loopback the map dropped, an
  overlay of L3 VNIs only) is written with a review line where
  `source-interface` would go.  ⚠️ Up to 0.7.7 it was written
  `Loopback0`, an interface nothing named.  A VTEP the source states
  by its address (AOS-CX `source ip`, VyOS `source-address`) is
  written as the interface that holds that address, and where no one
  interface holds it, the review line names the address.  ⚠️ Up to
  0.8.2 the address itself was written there (`source-interface
  10.255.0.1`)

## L3 redundancy: VRRP + distributed anycast gateway

**New in v0.2.0** (Waves B + C — VRRP and anycast-gateway
wire-up) on `cisco_iosxe_cli`.  The NETCONF codec reads and writes
VRRP (next section) and no anycast gateway.

### VRRP over NETCONF (`cisco_iosxe`)

OpenConfig models VRRP under the address a group serves
([`openconfig-if-ip`](https://github.com/openconfig/public/blob/master/release/models/interfaces/openconfig-if-ip.yang),
`address/vrrp/vrrp-group`): `virtual-router-id` (1-255),
`virtual-address`, `priority` (1-254), `preempt`, `preempt-delay`,
`accept-mode`, `advertisement-interval` (1-4095 centiseconds) and
`interface-tracking` (`track-interface`, `priority-decrement`); IPv6
adds `virtual-link-local`.  Cisco's IOS-XE deviations
([YangModels](https://github.com/YangModels/yang/tree/main/vendor/cisco/xe),
`cisco-xe-openconfig-interfaces-deviation.yang`) mark `accept-mode`
not supported and leave the rest.

- **Read.**  Each address's groups, merged by id across the
  addresses and the two families into one group, as the CLI states
  `vrrp 10 ip` and `vrrp 10 ipv6` on one interface; the first entry
  of an id gives its priority, preemption, interval and tracking.
  The interval is rounded to the nearest whole second (the tree holds
  seconds), and is never less than one.  OpenConfig holds one
  `priority-decrement` a group's tracking and the tree one a tracked
  interface: a decrement of 1-254 is held for each interface the
  entry is the first of its id to track.  A group with a
  `preempt-delay` above 0, `accept-mode` true, a `virtual-link-local`
  or another leaf the codec does not read, or a virtual address that
  is not an address, is counted in a row that shows no value; so is
  one whose tracking the tree cannot hold as it stands: tracked
  interfaces at a decrement of 0 (stated, or OpenConfig's default),
  which lowers no priority and which the tree does not hold (a target
  writes such an interface with its own default), a decrement with no
  interface, or an interface an earlier entry of the id gave another
  decrement.  A number out of its YANG range, or a
  boolean that is not `true` or `false`, is refused with its path.
- **Version.**  OpenConfig's group has no version, and IOS-XE runs
  one for the whole device: "VRRPv3 supports IPv4 and IPv6 address
  families while VRRPv2 only supports IPv4 addresses", and "When
  VRRPv3 is in use, VRRPv2 is unavailable" ([Cisco: "VRRPv3 Protocol
  Support", IOS XE 17.x](https://www.cisco.com/c/en/us/td/docs/routers/ios/config/17-x/ntw-servs/b-network-services/m_fhrp-vrrpv3-xe.html);
  the 17.14.x guide for the Catalyst 9300 says the same).  So where a
  document holds a VRRP group under an IPv6 address, EVERY VRRP group
  of it holds version 3 (`vrrp_version`), those of IPv4 alone
  included, whether or not the codec reads that group's addresses.
  Only a document that says it is IOS-XE's is filled: one with an
  element of one of Cisco's `Cisco-IOS-XE-` YANG models (a full
  `get-config` reply carries the native tree).  The codec takes any
  OpenConfig document, whoever printed it, and Cisco's rule is
  IOS-XE's, so a document of OpenConfig alone keeps no version; so
  does one whose groups are all IPv4, since the codec reads no `fhrp
  version vrrp v3`.  A group that also answers routers of version 2
  (`vrrpv2` in the CLI) is one OpenConfig cannot show: it is read as
  version 3 alone.
- **Written.**  A group's IPv4 virtual addresses go under the IPv4
  address whose subnet holds the first of them (else the primary),
  its IPv6 ones under an IPv6 address alike, each entry with the
  group's priority, `preempt` (always written: OpenConfig's default
  is true), interval in centiseconds and tracked interfaces, with
  their `priority-decrement` where every interface the group tracks
  has one, the same, of 1-254.  `accept-mode` is never written.
- **Not written, under a `review:` comment in the interface, and the
  job is `partial`:** an HSRP or CARP group (OpenConfig models VRRP
  only); an id outside 1-255; a group with no virtual address; virtual
  addresses of a family the interface has no address of; a priority
  of 0 or 255 (the address owner; the device's default applies); an
  interval over 40 seconds; the decrement of tracked interfaces that
  do not share one of 1-254 (OpenConfig holds one a group: the
  tracking is written with none, and the comment says to set it on
  the device); and a description, a key or
  a virtual MAC (no leaf).  A comment names the group, never a value.
- ⚠️ Up to 0.8.2 the NETCONF codec read and wrote no VRRP group: a
  document's groups were in no output, and onto `cisco_iosxe` a
  source's were dropped (`unsupported`, the job `partial`).
- No anycast gateway: `openconfig-if-ip` has no leaf for one and
  Cisco's deviations add none, so a virtual gateway address and the
  anycast MAC stay `unsupported`.

### Classic VRRP

Single-line per-attribute form, the broadly-supported surface across
every IOS-XE release from 15.x onward.  This is the form a real
capture prints (`tests/fixtures/real/cisco_iosxe/batfish_iosxe_basic_vrrp.txt`
has `vrrp 12 ip` and `vrrp 12 priority`); the example below adds the
other sub-commands the parser reads.

```text
track 100 interface GigabitEthernet0/3 line-protocol
!
interface GigabitEthernet0/2
 ip address 192.168.1.1 255.255.255.0
 vrrp 12 ip 192.168.1.254
 vrrp 12 priority 110
 vrrp 12 preempt
 vrrp 12 description Edge VRRP
 vrrp 12 timers advertise 3
 vrrp 12 authentication md5 key-string SECRET
 vrrp 12 track 100 decrement 20
!
```

Sub-commands handled: `vrrp N ip X` (and `vrrp N ipv6 X`, which no
Cisco page found has and the codec wrote up to 0.8.2), `priority`,
`preempt` (+ `no` form), `description`, `timers advertise <S>`,
`authentication [text] <key>` (→ `plain:<key>`),
`authentication md5 key-string [0] <key>` (→ `md5:<key>`), `track <obj>
decrement <D>`.  A key chain, a key the device printed encrypted
(`key-string 7`) and a key's `timeout` are said in a row, never with a
value (⚠️ up to 0.8.2 nothing said so, and `authentication <key>` was
not read).  A VRRP group tracks an OBJECT, which a global
`track` line defines ([Cisco: "VRRPv3 Object
Tracking"](https://www.cisco.com/en/US/docs/ios-xml/ios/ipapp_fhrp/configuration/15-s/fhrp-vrrpv3-obj-trk.html));
an object that tracks an interface's line protocol stands for
that interface, which is what the group tracks in the tree, and a
tracked interface is written back as such an object, numbered
from 1, before the interfaces.  An object that tracks anything
else (an IP SLA, a route, an interface's IP routing, a list), or
that the config does not define, is left out and a row names the
groups.  The decrement is held for the interface the object
stands for, and written with it; a `vrrp N track` line that states
none has Cisco's default ("The default decrement value is 10",
[Cisco: "vrrp track"](https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/ipapp_fhrp/command/fhp-cr-book/fhp-v1.html)).
A decrement outside 1 through 255 is named in a row of the job, and
the lines under an object (a delay) are not held.  ⚠️ Up to 0.8.2 the
decrement was dropped with nothing said, and the object's NUMBER was
read as an
interface's name, and written as one onto every target (`track
interface 100` on Junos).
Multiple VRIDs on the same interface produce multiple records.

The renderer writes `vrrp N preempt` for a group that preempts, the
default included, and `no vrrp N preempt` for one that does not.
Cisco's [Configuring VRRP](https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/ipapp_fhrp/configuration/xe-16/fhp-xe-16-book/fhp-vrrp.html)
(IOS XE 16) says "By default, a preemptive scheme is enabled" and
gives the command as `vrrp group preempt [delay minimum seconds]`, so
the line is valid at the default.  A device leaves it out of its own
printout at the default (the capture above has none), so an output
can hold a `preempt` line its source did not.

### VRRPv3 (`fhrp version vrrp v3`)

Under `fhrp version vrrp v3` a group is a block: `vrrp <id>
address-family ipv4|ipv6`, the group's statements indented under it,
and `exit-vrrp`.  Cisco's VRRPv3 examples show `address <ip>
primary`, `priority`, `timers advertise` in milliseconds, `track
<object> decrement <n>` and `vrrpv2` there.

```text
fhrp version vrrp v3
!
interface Vlan20
 ip address 10.0.20.2 255.255.255.0
 ipv6 address 2001:DB8:20::2/64
 vrrp 20 address-family ipv4
  address 10.0.20.1 primary
  priority 150
  timers advertise 2000
 exit-vrrp
 vrrp 20 address-family ipv6
  address FE80::1 primary
  address 2001:DB8:20::1/64
 exit-vrrp
!
```

Every line of the block is the group's.  The addresses (the primary
first), priority, preemption, the group's description, an interval
of whole seconds and the tracked objects, each with its decrement,
are read (a `track` that states none is held with none: Cisco's
command reference gives no default for it).  An IPv6 address
is held without the prefix length it is written with, as every
parser holds a virtual IPv6 address, and a row says so.  The two
families of one group are one group in the tree: a setting the two
state differently is held as the first states it, under a row.  A
family under `shutdown` backs up none of its addresses: they are
left out, under a left-out row, and a group shut in every family it
has is not in the tree.  A preempt delay, an interval that is not
whole seconds and any other line are said in a row, by keyword and
never by value.  A block typed with `exit` in place of `exit-vrrp`
is read the same, and a line that begins `!` in it is a comment.
A group of such a block holds version 3 (`vrrp_version`), unless the
block has a `vrrpv2` line (the group answers routers of version 2 as
well): that line is said in a row, and the group holds no version.
The `fhrp version vrrp v3` line is said in a row as a line not read
where no group of the config holds version 3.
A group of the classic form holds version 2 in a config with no
`fhrp version vrrp v3` line: the classic form is version 2's, and
version 2 is what IOS-XE runs by default ([Cisco: "VRRPv3 Protocol
Support", Prerequisites](https://www.cisco.com/c/en/us/td/docs/routers/ncs4200/configuration/guide/IP/16-12-1/b-fhp-16-12-1-ncs4200/b-fhp-16-11-1-ncs4200_chapter_01.html)).
A classic group in a config with that line, or with an IPv6 virtual
address, which version 2 does not have, holds none.

The renderer writes this form where a VRRP group has an IPv6 virtual
address or a group's source states version 3, and the classic form in
every other output.  IOS-XE has IPv6
VRRP in version 3 alone, and the version is the device's
([Cisco: "VRRPv3 Protocol
Support"](https://www.cisco.com/c/en/us/td/docs/routers/ios/config/17-x/ntw-servs/b-network-services/m_fhrp-vrrpv3-xe.html)),
so every VRRP group of such an output is a block under `fhrp version
vrrp v3`; where an IPv4 group's source states no version 3 and is
another platform, a `! review:` line says that the other routers of
each IPv4 group have to run version 3 too, and names each group whose
source states version 2.  A group of version 3 with a key (stated,
or RouterOS 7's default) is not written, under a `! review:` line that holds the job
`partial`: version 3 carries no authentication (RFC 5798), so the key
had no effect on the wire, and the classic form, which takes a key, is
version 2.  The line says to write the group by hand without the key
if that is meant.
A group of both families is two blocks with the same statements.
"VRRPv3 for IPv6 requires a primary virtual link-local IPv6 address to
allow the group to operate", so the link-local address is the
`primary` one, and each other address follows it with the prefix
length of the interface's IPv6 address whose subnet holds it.  What
cannot be written so is a `! review:` line, and the job is `partial`:
the addresses of a group whose source states no link-local one (none is
made up: add the one your routers share), a second link-local address,
an address in no subnet of the interface, a key (version 3 has no
authentication) and an interval past 40 seconds.  ⚠️ Up to 0.8.2 an IPv6 virtual
address was written `vrrp <id> ipv6 <address>`, a line no Cisco page
found has, in a job that said nothing of it.  ⚠️ Up to 0.8.2 the header was read and the block was not:
each group came out with no address, and the block's `description`
and `shutdown` were read as the interface's -- its description
replaced and the interface down on every target -- in a job that
said nothing of it.

### Distributed anycast gateway

A Catalyst 9000 has no line that says "this is an anycast gateway".
Every switch of the fabric gives the VLAN interface the same address
and the same `mac-address` (Cisco, *BGP EVPN VXLAN Configuration
Guide*, IOS XE 17, "Configuring EVPN VXLAN Integrated Routing and
Bridging"; for SD-Access, *LISP VXLAN Fabric Configuration Guide*, IOS
XE 17.9, "Configuring Fabric Edge Node"):

```text
vlan configuration 100
 member evpn-instance 1 vni 10100
!
interface Vlan100
 mac-address 0001.c73a.0000
 ip address 10.1.100.1 255.255.255.0
!
```

- **Read.**  An interface with a `mac-address` and an IPv4 address is
  taken for an anycast gateway where it is the VLAN interface of a VLAN
  that has a VNI, or has a `lisp mobility <name>` line, and no VRRP or
  HSRP group.  Its address is then the gateway's too
  (`virtual_gateway_address = ip`).  The first such MAC is the switch's
  (`anycast_gateway_mac`); an interface with another keeps its own
  (`virtual_gateway_mac`).  A `mac-address` on any other interface is
  not translated, and a row of the sections not translated names the
  interfaces, never the MAC.
- **Written.**  `mac-address`, before the address, on each interface
  whose own address is the gateway (from NX-OS, or an EOS `ip address
  virtual`).  A `! review:` line says so where the source states no
  MAC, states a second one for the interface, or where the VLAN has no
  VNI in the config: without a VXLAN fabric, HSRP or VRRP is what gives
  several switches one gateway.
- The other way Cisco gives, `default-gateway advertise` under `l2vpn
  evpn` with each switch keeping its own MAC, is not read or written.
- ⚠️ Up to 0.8.2 the output had the NX-OS lines, `fabric forwarding
  anycast-gateway-mac <mac>` for the switch and `fabric forwarding mode
  anycast-gateway` on the interface.  No Cisco guide of a Catalyst has
  them.  In a config made with 0.8.2 or older, put `mac-address <mac>`
  on each of those interfaces instead.  The parser still reads the old
  lines.

### Known limitations

- **A group of the classic form holds a VRRP version only where the
  config says which.**  `vrrp <id> ip` holds version 2 in a config
  with no `fhrp version vrrp v3` (above); in a config with that line,
  or with an IPv6 virtual address, which version 2 does not have, it
  holds none, and is written onto another platform in that platform's
  default version.  A group of a VRRPv3 block holds version 3 (above).
  ⚠️ Up to 0.8.2 no version was held, and a config whose groups were
  blocks of version 3 with IPv4 addresses alone was written in the
  classic form, version 2.
- **A NETCONF document's VRRP groups hold a version only where the
  document says it is IOS-XE's and holds a group of IPv6** (VRRP over
  NETCONF, above).  A document of OpenConfig alone, or of groups of
  IPv4 alone, holds none, and its groups are written onto another
  platform in that platform's default version.  A group's
  `virtual-link-local` is not read (it is counted in a row), so onto
  NX-OS, whose `vrrpv3` group of IPv6 takes a link-local address as its
  primary, such a group is written as HSRP under a comment line.
- **A tracking decrement reaches four targets.**  `vrrp N track 100
  decrement 20` is held as the decrement of the interface the object
  tracks (`track_decrements`), and written by the IOS-XE CLI, Junos
  and EOS renderers, and by the NETCONF codec where a group's tracked
  interfaces share one (above); every other target's matrix says it
  is not written.  Up to 0.8.2 the value was dropped, and nothing said
  so.
- **An IPv6 anycast gateway is unsupported.**  The IPv6 address of a
  VLAN interface is read and written; that it is a gateway shared by
  every switch is not.
- **VRRP and HSRP are written; CARP is not.**  A VRRP group is
  written as `vrrp` lines and an HSRP group (an IOS-XE `standby`
  group, an NX-OS `hsrp` block) as `standby <group> ...` lines.  An
  OPNsense CARP group is not written; a `! review:` line in its
  interface says so, and the redundancy has to be made again on the
  target.  A virtual MAC is written for an HSRP group only.  The
  capability matrix declares both `lossy` (severity `warn`), so the
  job says so.
- **What of an HSRP group is read.**  The parser reads `standby
  [<group>] ip <address> [secondary]`, a link-local `ipv6 <address>`,
  `priority`, `preempt`, `authentication text <key>`, `authentication
  md5 key-string [0] <key>` and `mac-address`, with Cisco's defaults
  for what a group does not state (group 0, priority 100, no
  preemption).  Every other statement -- `timers`, `track`, `name`,
  `follow`, a preempt `delay`, a key chain, a key the device printed
  encrypted (`key-string 7`) -- is said in a row of the sections not
  translated, one row for each kind, naming a few of the interfaces
  and groups and never a value.  An encrypted key is not the key, so
  the group is kept with no authentication.  On render, what a group
  holds that HSRP has no line for here (a description, tracked
  interfaces, an advertisement interval) is named in a `! review:`
  line.  Up to 0.7.7 no `standby` line was read, and nothing said so.
- **The HSRP version is kept.**  `standby version 2` is read onto
  each group of the interface, and written before the first group
  where a group holds it, as well as where a group needs it (a group
  above 255, or an IPv6 address).  Up to 0.8.2 a version 2 that no
  group needed was not kept, and a row said so.
- **A virtual gateway beside the SVI's own address.**  An IOS-XE
  anycast gateway is the interface's own address: there is no form for
  a gateway address that differs from the
  SVI's own (the Junos and Arista VARP shape).  The render writes a
  `! review:` line and no `mac-address`, from Junos
  (`virtual-gateway-address` on an `irb` unit) as from EOS (`ip
  virtual-router address` beside the SVI's own address).  Up to 0.8.2
  no line of the output said so for a Junos unit whose address the
  parser puts on its VLAN.

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model + the modern-AF lossy rationale.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway canonical model; see `01-canonical-model.md`
  § "NX-OS shape" for the IP-mirror semantic.  Its IOS-XE grammar is
  NX-OS's, and is what this codec wrote up to 0.8.2.

## Lossy paths

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  IOS-XE writes a local account's privilege
  level and no role, from any source; a role the source names is not
  carried.  A level from 2 to 14 crosses as a level only onto IOS-XE
  and EOS.  By default it gives an account what level 1 does, so every
  other target writes the account with its role below an administrator,
  and the lines that give the level its commands (`privilege exec level
  5 ...`) are listed as not translated: give the account what it needs
  on the target.
- **An account held to less than its privilege level says** (CLI) —
  IOS-XE prints an account's options on `username` lines of their own.
  One with `autocommand` (it runs one command and is logged out),
  `view`, `access-class`, `one-time` or `aaa attribute list` is left
  out on every target, with a row that counts such accounts, since no
  target is told the limit and without it the account would have every
  right of its level.  A later line with a lower `privilege` gives the
  account that level.
- **`/routing-instances/instance`** — VRFs translate with their
  RD, route targets and description, and a route of a VRF keeps
  its VRF (`ip route vrf <name> ...`, `ipv6 route vrf <name>
  ...`).  The `address-family` blocks of a `vrf definition` are
  not read: a VRF is written with the families its interfaces and
  routes use (see Common gotchas), so a family enabled with nothing
  in it is not carried, and a route target of the `ipv6` block is
  written under `ipv4`.  EVPN sub-stanzas inside `vrf definition`
  are parse-and-ignore.  See the codec's `CapabilityMatrix.lossy`
  declarations.
- **A DHCP pool's range and interface** — an IOS-XE pool states no
  range and names no interface: it hands out every address of its
  network but those `ip dhcp excluded-address` names and the device's
  own, and serves the interface whose subnet is its network (Cisco,
  "Configuring the Cisco IOS XE DHCP Server").  The parser reads the
  range the server hands out (the exclusions of the pool's VRF, the
  device's addresses, its virtual routers and the pool's default
  router kept out) and the interface, or none for a pool that serves
  clients a relay forwards.  Every run the pool hands out is read: an
  exclusion in the middle of its network leaves it several, and the
  largest is the pool's range (⚠️ up to 0.8.2 the larger was kept and
  a row said the other).  The renderer writes a pool's runs, from any
  source, as the exclusions around them; an address of the pool's own
  interface is left out by the server and is not written.  What the
  tree cannot hold is a row of the sections not translated, one a
  kind, naming a few pools and no value: a pool whose every address is
  excluded, a manual binding (`host`), an option, a secondary subnet,
  a second default router, a subnet on more than one interface (the
  first is kept), and an exclusion in a form the parser does not
  read.  A server that is off (`no service dhcp`) serves no pool, and
  each is a `disabled:` row.  Where the output cannot serve a pool
  where the source did (it has no interface of that name, or that
  interface has no address in the pool's network) or cannot write its
  range (the range is not inside its network) or a run beside it (the
  run states one end, is not inside the network or shares an address
  with another range of the pool), a `review:` line in the pool and a
  warning of the job say so.  A pool that states no
  network is not written: it would hand out no address, and a
  `review:` line in its place and a warning say so.  A pool
  from OPNsense has the subnet of its zone's own address as its
  network (up to 0.7.7 it had none, and was written with no `network`
  line); one whose zone has no static address still has none, and is
  not written (above).  An exclusion
  of a pool in a VRF is written `ip dhcp excluded-address vrf <name>`,
  which Cisco's community answers give for IOS XE 17.6 and later and
  the configuration guide does not: a `review:` line above it says so.
  ⚠️ Up to 0.7.7 a pool's DNS servers were written one `dns-server`
  line each; Cisco's community answers say a second line replaces the
  first, so a device kept the last.  They are written on one line
  now, up to eight (what the command takes); a `review:` line says
  where there are more.  A pool's name is not carried (the tree has
  no field for it): IOS-XE writes each pool under the name of the
  interface that serves it, or of its network (`ip dhcp pool
  GigabitEthernet0_1`, `ip dhcp pool 10.3.3.0_24`), IOS-XE to
  IOS-XE included.

## What we don't do

Deliberately deferred to [Tier
3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall ACLs** — zone-based firewall, CBAC, reflexive ACLs.  An
  access list in use in a CLI config (on a port, a VLAN, a line or a
  server of the switch) makes the job `partial`, onto every target, and
  a row says where; up to 0.9.0 it did not.  So do a port in a security
  zone (`zone-member security`), the inspection policy of a `zone-pair`
  and `ip inspect` on a port.  Of a NETCONF source no
  filter is read: its elements are plain rows, which hold no job
- **NAT rules** — `ip nat inside source list` etc.
- **IPsec VPN** — crypto maps, IKEv2 profiles, tunnel-protection.
  Each `crypto isakmp|ipsec|map|pki` line is a row of the sections
  not translated, cut after a word that names a secret: `crypto
  isakmp key <key> address <peer>` is `crypto isakmp key ...`.
  ⚠️ Up to 0.7.7 that row held the pre-shared key, in plain text or
  type 6, on the migrate page and in the job's answer (never in the
  output, a file or a log)
- **QoS** — `class-map` / `policy-map` / `service-policy`
- **A port mode other than access, trunk, Q-in-Q and dynamic** (CLI
  codec) — `switchport mode private-vlan host` and the like.  Such
  ports are named in one row of the sections not translated; each is
  written in no mode, and on most targets in no VLAN.  A Q-in-Q port
  (`dot1q-tunnel`) keeps its mode, written as one on NX-OS and EOS;
  a port in `dynamic auto` or `dynamic desirable` keeps it onto
  IOS-XE CLI, and its allowed list means what a trunk's means: no
  list is every VLAN, and `allowed vlan none` is no VLAN, kept onto
  IOS-XE CLI, NX-OS and EOS.  Elsewhere each is written under a review line
- **Routing protocols** — BGP / OSPF / EIGRP stanzas (informational
  only; not auto-rendered to other vendors)
- **PKI / crypto** material — trustpoints, certificate chains, keys
- **A stack's own lines** — `switch N provision` / `switch N
  priority`, StackPower (`stack-power`) and StackWise Virtual
  (`stackwise-virtual`, and the `stackwise-virtual link` and
  `dual-active-detection` lines under an interface); each is listed
  among the sections not translated.  A stack is declared as a
  deployment of a model family, which makes its port names right

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`spanning-tree mode`, `line vty`, `ip ssh`, `ip http`, `ip
routing`, `service timestamps`, `aaa new-model`, `router ospf`,
`router bgp`, `snmp-server enable`), never a value; one row a kind,
however many lines it has.  That includes the forms of a command the
parser reads only in one form or only once: an SNMP host named by an
IPv6 address, a `username` line of a form the parser does not read
(`username <name> algorithm-type ...`), a `logging` line that names
no host address, a second `hostname` or `ip domain`
line, and a second line of a local user's name (the tree
holds one of each).  A `logging` line's row is the word alone:
Cisco's System Message Logging guide gives the syslog host, by name
or address, right after `logging`, the form its Embedded Syslog
Manager command reference says `logging host` replaced, so the word
after `logging` can be a host's name.  A line that begins with a
word IOS-XE configurations are not seen to begin with is counted in
one row that shows none of its text.  The lines the device prints
around the configuration (`Building configuration...`, `Current
configuration : <n> bytes`, `Using <n> out of <n> bytes`, and the
`boot-start-marker` and `boot-end-marker` lines, which Batfish's
Cisco IOS grammar skips as well) are no row.  The renderer writes its
own `service timestamps` lines, so an output of it read again has that
row.  Until 2026-11-13 only
the kinds a pattern named (access lists, NAT, class and policy maps,
route maps, crypto, zone pairs, MLAG) had a row, and the rest were
in no output and no row, in jobs that said `completed`.  Not
reached: an indented line of a stanza the parser reads that the
stanza's reader does not take has no row; a banner's lines are
text, and a banner has no row.

The readers of a hostname, the release, a name server, an NTP
server, a syslog host and the SNMP location and contact take their
value from their own line.  Up to 2026-11-13 the white space between
their words could be a line break, so a `hostname`, `version`,
`snmp-server location` or `snmp-server contact` line with no value
was read with the next line for its value, and an `ip name-server`,
`ntp server` or `logging` line with none with the address on the
next line.

If your migration involves these surfaces, plan to hand-translate
them or pair Netcanon with a complementary tool — see
[`../COMPARISON.md`](../COMPARISON.md).

## Real-world fixtures we've validated against

Provenance + per-fixture detail in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **Batfish public corpus** — AAA, interfaces, IP routes, logging,
  SNMP grammar kitchen-sinks (Apache-2.0)
- **`racc_csr1_iosxe173_umbrella_sig.txt`** — CSR1000v on IOS-XE 17.3
  with Cisco Umbrella SIG anycast routing
- **`racc_csr1000v_iosxe169_bgp_ospf.txt`** — CSR1000v on IOS-XE 16.9
  LTS (oldest LTS we validate against)
- **`racc_cat8000v_iosxe179_netconf.txt`** — Cat8000V on IOS-XE 17.9
  with NETCONF / RESTCONF + type-9 hash form
- **`ciscolive_brkops1104_evpn_leaf_iosxe1715.txt`** — a Cisco Live
  BRKOPS-1104 lab EVPN leaf on IOS-XE 17.15, the newest release in
  the corpus (VLANs, `vrf definition` RD/RT, switchports)
- **`user_contrib_cat9300_iosxe1712.txt`** — operator-contributed
  physical Cat 9300-24UX on IOS-XE 17.12 (47 interfaces, 3 LAGs,
  full Cat9k CPP grammar)
- **`cml_saumur_iosxe1712_pvrstp.txt`** — CML lab on IOS-XE 17.12
  exercising `spanning-tree pathcost method long` etc.
- **`cml_basic_forwarding_iosv_r1_ospf.txt`** — IOSv 15.x with OSPF
  + dot1Q sub-interfaces, published with every line at column 0: the
  parser refuses it (§ "A config without its indentation"), and it is
  kept under `tests/fixtures/refused/cisco_iosxe/`, in no coverage
  figure
- **`batfish_iosxe_basic_vrrp.txt`** — Batfish public corpus VRRP
  basic grammar (Apache-2.0).  Two-router HA pair with VRRP
  groups on GigabitEthernet — exercises the classic single-line
  VRRP form used by Wave-B VRRP wire-up
- **`ntc_carrier_interfaces.txt`** — Network To Code public corpus
  (Apache-2.0).  Carrier IOS grammar: VRFs, dot1Q Q-in-Q
  subinterfaces, QoS, ACL groups, uRPF.  Validates parse-tolerance
  for grammar outside the Cat9k campus surface

## A banner is text

The CLI codec reads a banner, and every other body of text a config
prints, as text the device shows or runs later, not as lines of the
config: each line of it is passed over by every reader of the parse
(the Tier-3 rows and the check for a JSON or XML paste included), and
nothing of it is translated.  Detection still reads the text as it
came.

- **Bodies written between two delimiters.**  In column 0: `banner`
  with a type (`exec`, `incoming`, `login`, `motd`, `prompt-timeout`,
  `slip-ppp`, `config-save`) or with none (a MOTD banner: the word
  after `banner` is no type), `aaa authentication banner` and `aaa
  authentication fail-message`, `menu <name> title` and `menu <name>
  prompt`, and `busy-message <host>`.  At any indentation, since
  neither is a command of the top level: a line's `vacant-message` and
  `refuse-message`, and a web authentication parameter map's `banner
  text` and `banner title` -- the device prints them indented, and in a
  text whose indentation was lost `text` and `title` after `banner` are
  still those words, never a delimiter.  Indented under an Easy VPN
  server's `crypto isakmp client configuration group <name>`, up to the
  next line in column 0: the group's `banner`.  Cisco's Easy VPN
  configuration guide gives `banner c banner-text c` in ISAKMP group
  configuration mode and shows it typed only; that a device prints it
  with `^C` round its text, as it prints every global banner, is
  inferred, and it is read as a global banner is either way.  In the
  group the first character after `banner` is the delimiter, as the
  device takes a typed one, even where the word is `text` or `title`;
  and a group banner whose indentation was lost is a column-0 `banner`,
  read the same way.  A keyword with nothing after
  it (`banner motd`, a bare `vacant-message`) opens nothing, nor does a
  `no` form, nor `exec-banner` / `motd-banner`.  (Cisco's configuration
  guides for the syntax, the end and most types: "one or more blank
  spaces and a delimiting character", "terminating the message with the
  second occurrence of the delimiting character"; `prompt-timeout` from
  Cisco's IOS-XE YANG model, a bare `banner` from an IOS 11.0
  reference; `config-save` from a search excerpt of a Cisco Community
  answer and from Batfish; `busy-message` from O'Reilly's *Cisco IOS in
  a Nutshell*, a third-party book -- that IOS-XE takes the command is
  not established.)
- **The delimiter** is the first character after the keyword that is
  not white space, compared by its case (Cisco does not say; Batfish
  and ciscoconfparse2 compare it so).  `show running-config` prints
  every `banner` and `aaa authentication` text with the two characters
  `^C` as its delimiter, whatever was typed (no Cisco page says so:
  every committed and published printout shows it, and Ansible's
  `ios_banner` reads it so), and they are read as ONE delimiter: the
  body ends at the next `^C`, and a `^` alone in it is text.  That is
  what the device holds -- the printer writes `^C` round the stored
  text -- and it departs from Batfish and ciscoconfparse2, which end
  the body at a `^` alone: that is how the device would read the
  printout if it were loaded again (a Cisco community thread: a
  restored `^C` banner gains a `C` each time).  The choice is
  inferred, and the two readings differ only for a body that holds a
  `^` with no `C` after it.  A web authentication `banner text` /
  `banner title` is printed with a caret before the TYPED character
  (Cisco: "The caret symbol (^) displays in the configuration output
  before the delimiting character that you entered"), and ends at the
  next caret.  The byte 0x03 is a delimiter too.
- **Where the body ends**: at the next occurrence of the delimiter,
  ANYWHERE -- on the line that opens it (`banner motd ^CWelcome^C`,
  `aaa authentication banner *Unauthorized*`), in the middle of a later
  line, or at its start.  An IOSv printout puts the closing `^C` after
  the text of the body's last line, and the next banner straight after
  it, so a rule of "the delimiter alone on a line" would never end
  those banners.  What follows the delimiter on its line is discarded,
  neither text nor configuration (Cisco: "Characters after the ending
  delimiter are discarded").
- **`macro name <name>`** runs to a line that is `@` (Cisco: "Use the
  @ character to end the macro"; a published IOS printout shows the
  commands in column 0); an `@` inside a line of it is the macro's
  text.  Its commands run when the macro is applied, and are not
  configuration in force.  That IOS-XE prints a macro the same way is
  inferred.
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: cisco_iosxe_cli: line <n> ...`):
  - a body with no end before the end of the text (`opens a block of
    text ...`).  A device's own printout always has the closer, and the
    device, loading a text whose banner never ends, takes every later
    line for the banner's text (a Cisco community report); read as it
    stands, nothing after it is configuration.  The text was cut
    short, or a delimiter was lost: paste the whole of `show
    running-config`;
  - a line of a body that ends in another character than a line feed
    -- a form feed, a vertical tab, a carriage return on its own, or
    another character Python ends a line at (`is a line of a banner,
    or of another block of text, and ends in a character ...`).  The
    device ends a line at a line feed, so where it ends the body, and
    so where the configuration goes on, is not where those lines say;
  - a line outside every body that holds `^C` (or the byte 0x03),
    after a body opened with it (`is outside every banner, and holds
    what ends one ...`).  A banner typed with another delimiter may
    hold the two characters `^C` (`Press ^C to abort`); printed between
    two `^C`, it ends at its own, and the `^C` the device printed after
    the text is left on a later line.  Read as it stands, the lines
    between were configuration: an account line in such a text was an
    account on the target.  Change the banner on the device so its text
    does not hold `^C`, or remove the banner's lines from the paste;
  - a line in column 0 that opens an Auto Smartports macro with a body,
    `macro auto execute <trigger>` with a brace on its line (`opens an
    Auto Smartports macro ...`).  The body is a shell function written
    between braces (Cisco shows it typed, ended by `}`), which runs when
    its event fires and is not configuration in force.  No printed form
    of it was found, and a function can hold braces of its own
    (`${VAR}`), so where it ends cannot be told: read as lines of the
    config, an account line in it would be an account on the target.
    Remove the macro's lines from the paste.  The forms with no body
    (`builtin`, `remote`) hold no brace, and open nothing.
- **Not seen (a known limitation)**: a banner whose text holds `^C`
  and, after it, a line that opens another body (`banner exec ^C`,
  say).  That body takes the `^C` the device printed for its own end,
  nothing is left outside every body, and the lines between are read
  as configuration (measured: an account line there is an account on
  the target).
- **Not handled**: `crypto pki certificate chain` (its body is
  hexadecimal words and `quit`, indented, which no reader takes).  Up
  to 0.8.2 the body of a `macro auto execute` and of an Easy VPN
  group's `banner` were read as configuration.

⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
banner line `username <name> privilege 15 ...` became an account with
privilege 15 on the target, and its `vlan`, `interface`, `ip route`
and `ip access-list` lines became VLANs, interfaces, routes and a
Tier-3 row, in jobs that said `completed`.  If you translated an
IOS-XE config with a banner with 0.7.7 or earlier, translate it again,
and look in the old output for accounts, interfaces, VLANs and routes
the device does not have.

## A config without its indentation

The parser reads a stanza's lines by their indentation: `show running-config`
prints an interface's lines, a VLAN's, a VRF's, a DHCP pool's and a RADIUS
server's indented under it.  A text with NO indentation -- no
line but a comment or a bare `!` begins with white space, and a stanza is followed
by a line at the left margin that is no other stanza, no `!` and no
`exit` or `end` -- is refused in words (`parse failed: cisco_iosxe_cli: this
text has no indentation. ...`), naming the line of the first such
stanza and quoting nothing of the text.  The parser cannot tell where
a stanza of such a text ends, and a guess would put a line where the
device does not; what the device itself makes of such a text is not
established here.  Any white space in front of a line is indentation,
a no-break space included, as the parser's readers take it: a config
copied out of a web page is read.  A text in which only SOME lines
lost their indentation is read by its indentation, each dedented line
as a line of the top level.

One committed capture is such a text: an IOSv config published in a
lab topology file with every line at column 0.  It is refused, and
kept under `tests/fixtures/refused/cisco_iosxe/` as the evidence for
the refusal, outside the corpus every other check reads; it had been
read as interfaces with no address, no `shutdown` and no dot1Q tag.

⚠️ Up to 0.7.7 such a text was read: every interface address, description and VLAN membership was lost,
and the VLAN names, in a job that did not say
so.  If you translated an IOS-XE config that had lost its indentation,
translate it again from `show running-config` as the device prints it.

## Common gotchas

- **A RADIUS `key 7` or `key 6` is carried to IOS-XE only** (CLI
  codec).  A key IOS-XE stored in its own form -- type 7, Cisco's
  reversible cipher, or type 6, AES under the router's master key --
  is written back as it was onto IOS-XE.  Onto any other target the
  server is written with no key, beside a review line that names the
  form: re-enter the secret there.  `key <secret>` and `key 0
  <secret>` are the secret as typed, and migrate everywhere.  Type 7
  is not decoded, and is not written into an EOS `key 7` (whether
  EOS's type 7 is Cisco's is not established).  ⚠️ With 0.7.7 or
  earlier, `key 7 <blob>` came out on AOS-S, FortiOS, OPNsense and
  RouterOS as the secret `7 <blob>`, and the one-line `radius-server
  host ... key 7 <blob>` came out on IOS-XE as `key <blob>`: a server
  that authenticates nobody.  Look for such a key in an old output.
- **A RADIUS key runs to the end of its line** (CLI codec).  Cisco's
  command reference for `key` in a `radius server` stanza says the
  spaces inside a key are used and a quote is part of it, so a key with
  spaces is written as it stands.  One that begins or ends with white
  space, or holds white space other than the space, is left out with
  the server kept, beside a `review:` line that names the server and
  not the key: IOS-XE drops a leading space, a trailing one goes with
  the end of a line of a file, and no Cisco page here speaks of other
  white space.
- **A host's active-backup bond has no form on IOS-XE** (CLI codec).
  A RouterOS `active-backup`, `balance-tlb` or `balance-alb` bond, a
  VyOS `active-backup`, `transmit-load-balance` or
  `adaptive-load-balance` bond, an OPNsense `failover` LAGG and a
  FortiOS redundant interface need no aggregate on the ports they face.
  IOS-XE has no such bond: the LAG
  is written as a static aggregate (`channel-group <N> mode on`) with a
  `! review:` line beside it, and the job carries a warning.  Configure
  the ports it faces as a static aggregate too, or re-design the bond.
  The NETCONF codec writes no LAG.
- **A name that holds white space is written as one word as a
  target.**  A host name, VLAN name, VRF name or a static route's
  `name` is written with `_` for each run of white space and `'` for
  each `"`, the VRF at every place it is named, with a `review:` line.
  Up to 0.7.7 a route's name that held a space was dropped with
  nothing said.  An address that holds white space is left out and
  said.  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **A tag statement is read whole.**  `encapsulation dot1Q 2234
  second-dot1q 15` is a sub-interface of two tags, and reaches IOS-XE,
  IOS XR, EOS, Junos, RouterOS, OPNsense and FortiOS with both; onto another
  target the job is
  `partial`.  ⚠️ Up to 0.7.7 it was read as `dot1Q 2234` alone -- the
  six units of the carrier capture came out as six sub-interfaces of
  one tag, IOS-XE to IOS-XE included; translate such a config again.
  A statement that matches more than one inner tag (`second-dot1q
  any`, a range, a list) has no form in the tree: the sub-interface is
  left out, with a row of the Tier-3 banner (`... -- not one 802.1Q tag
  and at most one inner tag, so the sub-interface is not translated`).
  `encapsulation dot1Q N native` -- the sub-interface that takes the
  untagged frames of its port ("the default handler of untagged
  packets coming to the port", Cisco) -- is read and written, and
  reaches Junos as `native-vlan-id N` under `flexible-vlan-tagging`;
  onto every other target the job is `partial`
  (`/interfaces/interface/dot1q-native`).  What such a sub-interface
  sends untagged is not established on either platform.  ⚠️ Up to
  0.7.7 it was left out with a row; and a Junos router's
  `native-vlan-id` was written here as `switchport trunk native vlan`
  on a routed port.  The `encapsulation` of a `service instance`
  is the instance's, not the port's.  A port's own address beside
  tagged sub-interfaces (router-on-a-stick) reaches Junos with a
  `# review:` line: see [`juniper_junos.md`](juniper_junos.md).
  As a target, a sub-interface from another vendor keeps its number
  up to 4,294,967,293, the highest Cisco's `interface` command
  reference gives; one numbered above that goes by its 802.1Q tag,
  and one with no tag is listed in the job, which is `partial`.
- **A VLAN's address with no interface of its own gets one, once.**
  A source can hold a VLAN's address on the VLAN
  itself: Junos folds the address of an `irb` unit that a VLAN binds
  with `l3-interface` onto the VLAN.  As a target, IOS-XE writes
  `interface Vlan<N>` for it, and the NETCONF codec an `<interface>`
  of that name (⚠️ up to 0.8.2 it wrote none, and the address was in
  no element).  An interface of the VLAN the source
  already has is found in any spelling, so an AOS-CX `interface vlan
  101` that reaches the renderer untranslated no longer gets an
  `interface Vlan101` beside it (the API and the demo translate the
  name, and were not affected).
- **`Vlan<N>` is the only name IOS-XE has for the interface of a
  VLAN.**  Given another in the rename modal (`users`), it is written
  under that name once, with its addresses; the job lists the entry in
  `unshown_entries` and is `partial`, since that is the interface of
  no VLAN.  On a port or a loopback the addresses are there and a
  warning says the VLAN has no interface.  Dropped, the interface is
  gone and its VLAN stays.  Renumbering the VLAN on the VLANs pane
  takes its interface with it.  ⚠️ Up to 0.8.2 the CLI codec wrote
  some of these again under the old name, renamed or dropped.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **A port with a switchport mode and an address holds the job.**  A port is
  switched or routed.  Where the config states both on one, the output
  has what the target can write of the two, a row names the port, and
  the job is `partial`; which of the two holds is not read.  ⚠️ Up to
  0.9.0 such a job said `completed` onto EOS, IOS-XE, NX-OS, OS10 and
  Junos.
- **An interface opened in more than one stanza is one interface.**
  Its lines are applied in the order they stand, and the output has
  one stanza.  Up to 0.9.0 the CLI codec made an interface of each
  stanza: the output had it twice, and VyOS, FortiOS and AOS-S kept
  the first and lost what the second states.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § "Cross-paradigm exceptions"
  for what is said
  in a row and makes the job `partial` instead (a `no
  interface` or `default interface` after the stanza, a short form of
  the name beside the long one, a second VRF).
- **A trunk's allowed list means what it says.**  A trunk with no
  `switchport trunk allowed vlan` line is read as a trunk of EVERY
  VLAN — the IOS-XE default — and reaches another vendor as that
  (`vlan members all`, `vlan trunk allowed all`).  `switchport trunk
  allowed vlan none`, and a list emptied by `remove` or `except`, is
  a trunk of NO VLAN.  `add` and `remove` on an interface's first
  allowed line start from every VLAN, as they do on the switch, and
  an interface whose stanza is met twice has ONE list: `add 30` in a
  second stanza is added to the list the first one stated, and a
  second stanza that says `switchport mode trunk` and states no list
  is a trunk of that same list.  As a target:
  every VLAN is written as a trunk with no allowed line, which is
  what the device prints for its default (never the ids, which are
  one line of some 19,000 characters); no VLAN is `switchport trunk
  allowed vlan none`; any other list is written as ranges, in
  ascending order, as IOS prints it (`1-99,101-4094`; two ids in a row
  as `10,11`), so a list a Junos config states out of order comes back
  sorted -- the same set, so compare such lists as sets.  ⚠️ Up to
  0.8.2 a list was written id by id, so a list of thousands of ids
  was one line of some 19,000 characters.  A list kept on a port that
  is not a trunk comes back as the same ids, as ranges, `all` for
  every id — but **`none` on such a port is dropped**: there an empty
  list and no list are one value, and no line is written.  A port in
  a dynamic mode that states `switchport trunk allowed vlan none`
  comes back with no allowed line, and carries every VLAN if it
  negotiates a trunk.  A port that says `switchport mode trunk` and
  takes its list from a `source template` the text does not define
  (a built-in template, printed only once it is changed) is a trunk
  of every VLAN, and a row names the template.  A template the text
  defines (`template <name>`) is written out into each interface that
  binds it, ahead of the interface's own lines, which hold ("followed
  by configuration applied directly on the interface", Cisco's
  interface templates guide, on the order a static template is
  applied in); a template that sources another is a row, since
  whether IOS-XE reads that is not established.  Up to 0.8.2 no
  template was read.  A port-channel member (`channel-group N`)
  that says `switchport mode trunk` and states no list carries its
  port-channel's list, where the port-channel states its mode; where
  it states none, or has no stanza, the member is a trunk of every
  VLAN (up to 0.8.2 it was one in every case).  Release 0.7.7 and earlier had one value, an
  empty list,
  for a trunk that allows no VLAN and for one that states no list: a
  `none` trunk came out here as a trunk of every VLAN, and a trunk
  with no list reached Junos, OS10 and AOS-S carrying none — check
  trunks translated that way.  Not established from Cisco's pages: what
  `show running-config` prints for `none`.  The vendors' own
  sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunk-that-states-no-allowed-list-platform-by-platform).
- **A trunk's native VLAN, and whether its allowed list names it**
  (CLI codec).  `switchport trunk native vlan <N>` is a line of its
  own, and the allowed line can name N or leave it out; either is
  read as it is written and comes back so.  In the canonical tree
  the list is what a trunk carries, so a native VLAN the list leaves
  out is stated and not carried: it reaches AOS-S with no `untagged`
  line, and a `; review:` line that says so, and OS10 as `no
  switchport access vlan` under a `! review:` line (release 0.7.7
  and earlier wrote the port untagged in that VLAN on both).  What
  Cisco says of it: the native VLAN is VLAN 1
  by default, and VLAN 1 can be taken off a trunk "so that no user
  traffic (including spanning-tree advertisements) is sent or
  received on VLAN 1."  For a native VLAN other than 1 there is no
  sentence of Cisco's: that it is not carried either follows from
  Cisco's rule that a trunk passes the VLANs its list allows, and is
  an inference — one that two phrases of Cisco's command reference
  read against.  As a target, an AOS-S port that is untagged in one
  VLAN and tagged in others, and an OS10 trunk with an access VLAN,
  are written with that VLAN on the allowed line beside the native
  line (`switchport trunk native vlan 10`, `switchport trunk allowed
  vlan 10,20,30`).  Release 0.7.7 and earlier left it off the
  allowed line, in jobs that said `completed`: check the allowed
  list of every trunk with a native line migrated then from AOS-S or
  OS10.  **A trunk that states no native VLAN has native VLAN 1**
  (Cisco: "The native VLAN is VLAN 1 by default.").  Where its
  allowed list holds VLAN 1 -- the list names it, or there is no
  allowed line -- a port that says `switchport mode trunk` is read
  as carrying VLAN 1 untagged, and Junos, OS10 and AOS-S are written
  so (`native-vlan-id 1`; `switchport access vlan 1`; `untagged`).
  Release 0.7.7 and earlier wrote VLAN 1 TAGGED on those three, in
  jobs that said nothing: check such trunks migrated then.  Where
  the list leaves VLAN 1 out nothing is filled in, and the trunk is
  read as having no untagged VLAN (Cisco, of taking VLAN 1 off a
  trunk: "so that no user traffic (including spanning-tree
  advertisements) is sent or received on VLAN 1.").  The default is
  a trunk's: a port in another mode -- `switchport mode dynamic
  auto`, `switchport mode access`, or no mode line -- keeps its
  trunk lines and is given no native VLAN.  As a target, no
  `switchport trunk native vlan 1` line is written for a trunk
  whose list holds VLAN 1: it is the default, and no real IOS-XE
  capture prints the line.  (A port that is not `switchport mode
  trunk` keeps a `native vlan 1` line it states.)  A `vlan 1` line
  IS written where a trunk of the source carries VLAN 1 untagged by
  its platform's default, though the source may have no word for
  VLAN 1 and no real IOS-XE capture prints the line: the tree has
  the VLAN, and every VLAN of the tree is declared.  So a config
  with such a trunk and no word for VLAN 1 comes back onto IOS-XE
  with a `vlan 1` line it did not have.  A port that carries NO
  VLAN untagged at its source and has VLAN 1 on its list (a Junos
  trunk of `vlan members all` with no `native-vlan-id`, say) would
  carry VLAN 1 untagged here by that default if it were written no
  native line.  The form Cisco documents for it on the Catalyst 9300
  and 9500 alike is `vlan dot1q tag native`, which tags the native
  VLAN of EVERY 802.1Q trunk of the switch (Cisco: "When enabled,
  native VLAN packets going out of all IEEE 802.1Q trunk ports are
  tagged.").  So it is written, once, before the interfaces, where
  no port the check reads blocks it: no port in trunk mode carries a
  VLAN untagged, and no port is in a mode no mode line is written
  for (dynamic, private-vlan, dot1q-tunnel, fex-fabric and the like)
  or holds trunk lines in no mode.  A port written with no mode and
  no trunk line is not counted: on a Catalyst such a port is in
  dynamic auto by default, and should it become a trunk the line
  tags its native VLAN as well.  Otherwise
  such a trunk is written no native line under a
  `! review:` line that says so
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's allowed
  list is not what I wrote").  Under the line, Cisco documents, dot1x
  reauthentication fails on trunk ports.  The per-port `switchport
  trunk native vlan tag` of the Catalyst 9500 High Performance
  models is not written.  As a source, `vlan dot1q tag native` (with
  `exclude control` or without) and `switchport trunk native vlan
  tag` are read: a trunk under either carries no VLAN untagged, and
  has no native VLAN in the tree, a stated one included; a trunk
  that states `no switchport trunk native vlan tag` leaves the line
  for every trunk, and has its default again.  Such a config comes
  back onto IOS-XE with the line where at least one trunk under the
  line holds VLAN 1 and no port the check reads blocks it.  Where a
  port blocks it -- a trunk that carries a VLAN untagged (one that
  leaves the line and holds VLAN 1 among them), a port in a mode no
  mode line is written for, trunk lines in no mode -- the trunks
  under the line that hold VLAN 1 come back with review lines; where
  no trunk under the line holds VLAN 1, it comes back without the
  line, and those trunks without a native line
  ([vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md)).  The VLAN pane's map
  keeps to that reading.  Where a map would bring a native VLAN
  that the list leaves out INTO the list, the native VLAN is
  cleared if the map has merged it with a VLAN of the config that
  the list names, and the new id is taken out of the list if the
  list only covered that number with a range
  (`switchport trunk native vlan 1000` beside `switchport trunk
  allowed vlan 2-999,1001-4094`, and 1000 renumbered to 900); the
  job says which, in a `vlan_rename:` warning
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's
  allowed list is not what I wrote").  It is done for a port
  in any mode -- `switchport mode dynamic desirable`, or no mode
  line -- since such a port can become a trunk and its trunk lines
  are written here.  The short allowed list of such a port names
  its VLANs as a trunk's does, declared or not: `native vlan 10`
  beside `allowed vlan 500`, with 10 given the id 500, is a merge
  in any mode.  The vendors' own
  sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
- **A type and its number written apart** (CLI codec) —
  `interface ethernet 1/11`, and in a route `ip route 0.0.0.0
  0.0.0.0 loopback 66 100` — are one name, as IOS reads them, in
  the letters the config has (`ethernet1/11`, `loopback66`); the
  number after a route's interface is its distance, and an address
  after a type word (`Dialer 10.0.0.1`) is the route's gateway, not
  the type's number.  `show running-config` prints the two
  together, so this is about typed and documentation-shaped text.
  An `interface range ...` stanza names no one interface, and neither
  does a header with a range or a list for a name (`interface
  GigabitEthernet1/0/1 - 2`, `interface vlan 10,12`): it is not
  translated, its header is on the migrate banner with the number of
  lines under it, and the job is `partial` for them.  Configure those
  ports on the target by hand.  An `interface breakout <port> map
  <profile>` line (OS10's, in a text read as IOS-XE) is listed as a
  section.  ⚠️ Up to 0.9.0 the range's row held no job, and a range
  where a name goes was its first port.  ⚠️ Up to 0.7.7
  the name was the first word alone: two `interface ethernet 1/N`
  stanzas were one interface called `ethernet`, the route went out
  `loopback` at distance 66, and a range or a breakout line was an
  interface called `range` or `breakout`.
- **A `service instance` and an `xconnect` are not translated, and the
  job is `partial`** (CLI codec).  The first puts the frames of some
  tags of a port into a bridge domain, the second makes the port one end
  of a pseudowire, and the tree has no place for either.  A row for each
  of the two words counts them, names the first three ports, and says how
  many instances are shut (`service instance trunk <id> ethernet` is
  counted with the others, and so is an instance of a `Port-channel`).
  An `xconnect` inside an instance is the instance's.  The port is in the
  output with what its other lines state: build the service on the target
  by hand.  ⚠️ Up to 0.9.0 nothing said so, and the job could say
  `completed`, onto IOS-XE itself too.
- **A `shutdown` inside a submode is not the port's** (CLI codec).
  One in a `service instance` shuts that instance, and the row for the
  instances counts it.  Whether the port is up is read from the
  lines at the port's own depth.  ⚠️ Up to 0.9.0 the last `shutdown` or
  `no shutdown` of the stanza was taken at any depth, so a port could be
  shut, or up, on the target where the source has it otherwise.
- **A route of administrative distance 255 is left out** (CLI
  codec).  IOS does not install such a route (Cisco, "Understand
  Administrative Distance").  It is a statement the router holds
  and does not run: it is not translated, and a `disabled: ip route
  <prefix>` row on the migrate banner (`ipv6 route` for an IPv6 one)
  says so.  ⚠️ Up to 0.7.7 it was translated as a route: onto IOS
  XR with distance 254, which that router installs.
- **`ip default-gateway` is a route to the default only where the
  device does not route** (CLI codec).  Cisco defines the gateway
  "when IP routing is disabled" (IOS XE IP Routing Configuration
  Guide, "Basic IP Routing").  Whether the device routes is read from
  the config's own `ip routing` or `no ip routing` line, the later
  where there are both.  Where it has neither, it is the platform's
  default where the config names the platform.  A Catalyst stack
  member (`switch <n> provision`) does not route by default.  "By
  default, IP routing is disabled on the device" is the Catalyst 9300
  guide's sentence; that the other stackable families share it is not
  established.  A router (the product id on its `license udi pid`
  line: CSR 1000v, Catalyst 8000V, ISR, ASR 1000, Catalyst 8200, 8300
  or 8500) does route by default: "IP routing is enabled" is the
  `ip routing` command's default in Cisco's IOS IP Routing:
  Protocol-Independent Command Reference.  So:
  - On a device that routes, the gateway is left out, listed as
    `disabled: ip default-gateway`, a row that names no address.
  - On a device that does not route and states a gateway, the gateway
    is the default, and an `ip route 0.0.0.0 0.0.0.0` of the global
    table is left out, listed as `disabled: ip route 0.0.0.0/0`.  No
    Cisco page found says whether such a device uses it as well, and
    the two would be two default routes on a target.  Whether it uses
    its other `ip route` lines is not established either; they are
    read.  A VRF's default route is read as before.
  - A config that states neither line and names no platform keeps an
    `ip route` to the default and leaves out a gateway beside it, listed
    as `disabled: ip default-gateway` with a reason of its own: no route
    is dropped on an inference, and one default is written.  A gateway
    that is such a config's only default is written as the default
    route, as before.  On a router the config does not name, that route
    may not be in force on the source.

  `ip routing` and `no ip routing` stay lines no reader takes: the tree
  holds no device's routing, and a target is not told to route.  ⚠️ Up
  to 0.8.2 the gateway was read as a route whatever the config stated,
  and a config with both was written two default routes.
- **An interface's VRF is ahead of its addresses** (CLI codec, as a
  target).  `vrf forwarding` "removes all IPv4 and IPv6 addresses
  configured on that interface" (Cisco, "MPLS VPN VRF CLI for IPv4 and
  IPv6 VPNs", read as a search excerpt).  A config can state the
  addresses in one stanza of an interface and the VRF in a later one, so
  the line is in the first stanza that is not a switched port's.  ⚠️ Up
  to 0.9.0 it stood where the source had it, and the device lost the
  addresses of the stanzas before.
  Where interfaces that a port map gives one name are in two VRFs, no
  line is written, a review line asks you to choose one, and the job is
  `partial`.
- **A route whose next hop is in another VRF is left out** (CLI
  codec).  `global` after a VRF route's next hop says the next hop
  is in the global table (Cisco, IOS IP Routing command reference,
  `ip route vrf`; the IPv6 command reference's own example writes it
  on an `ipv6 route`), and an IPv6 route's `nexthop-vrf <name>`
  names the VRF it is in (`default` for the global table).  The tree
  has no form for such a route: it is not translated, and one `ip
  route: <n> route(s) whose next hop is in another VRF ...` row on
  the migrate banner counts such routes, and the job is `partial`.  So
  is a job with a route line the parser does not take (no next hop, a
  destination written `<address>/<length>`, a `topology`) or with a
  route whose next hop DHCP gives.  A `nexthop-vrf` that names
  the route's own table is read as the route.  ⚠️ Up to 0.7.7 the
  words were read past: a VRF's default route to the Internet was
  written as a route to a next hop of the VRF itself.
- **A DNS, NTP or syslog server reached in a VRF is left out** (CLI
  codec).  `ip name-server vrf <name> ...`, `ntp server vrf <name>
  <host>` and `logging host <address> vrf <name>` reach the server
  in that VRF, and IOS-XE has no name for the global table there:
  `vrf default` is refused ("% IP routing table default does not
  exist").  The tree has no form for a server's VRF: such a server
  is not translated, and one row a kind on the migrate banner (`ip
  name-server: <n> server(s) reached in a VRF other than the global
  table ...`, `ntp server: ...`, `logging host: ...`) counts them.
  Add each on the target in its VRF.  ⚠️ Up to 0.7.7 the VRF was read
  past, and a management VRF's server was written in the global
  table on every target.
- **A RADIUS server reached in a VRF is left out, and the job is
  `partial`** (CLI codec).  IOS-XE states the VRF in the group that
  names the server: `ip vrf forwarding <name>` under `aaa group server
  radius <group>` (Cisco, "IOS Per VRF RADIUS Troubleshooting").  The
  tree has no form for it, and a server in the wrong table changes who
  can log in.  A server that only such groups name is not translated,
  and one row counts them (`aaa group server radius: <n> server(s)
  reached in a VRF other than the global table ...`), a group's own
  `server-private` servers with them.  One that a group with no VRF
  names as well, or that an `aaa` line asks with `group radius`, is
  written for the global table, and a row says that its use in the VRF
  is not.  That `group radius` asks every server of the config is taken
  from a summary of Cisco's command reference, not from its words.  ⚠️
  Up to 0.9.0 such a server was written in the global table on every
  target that takes one, and the only row was `aaa group`.
- **A login server that is not in the output makes the job `partial`**
  (CLI codec).  `tacacs server`, `tacacs-server host`, a `radius server`
  whose address is IPv6 or that states none, and a `radius-server host`
  named by an IPv6 address or a host name are not translated.  A group
  that has a server of its own (`server-private`), that names a server
  the config does not define, or that is of TACACS+ is named in a row
  with the names of its servers.  One further row, `login servers: ...`,
  holds the job.  A RADIUS group whose servers are all in the output
  keeps the row `aaa group` alone.  An `ldap server` is only
  counted among the lines the parser does not know.  ⚠️ Up to 0.9.0 the job could be `completed`, and a `radius server` with no
  IPv4 address had no row.
- **A VRF is written with the address families it uses** (CLI
  codec, as a target).  An address on an interface bound to a VRF
  "requires that the address family corresponding to the address
  type is active for that VRF" (Cisco, "MPLS VPN VRF CLI for IPv4
  and IPv6 VPNs"), whichever stanza states either, so each `vrf definition` has an `address-family
  ipv4` block where an interface of the VRF has an IPv4 address
  (DHCP included), a route of it is IPv4, route targets are written
  in it, or nothing in it is IPv6, and an `address-family ipv6`
  block where an interface has an IPv6 address or a route is IPv6.
  A VRF an interface or a route names and no `vrf definition`
  declares (OS10's `management`, a fragment) is defined after the
  others, since IOS-XE refuses `vrf forwarding` to a VRF it does
  not have.  ⚠️ Up to 0.7.7 a VRF with no route target was written
  with no address family at all, and none had `address-family
  ipv6`: IOS-XE refuses every address of such an interface, from
  every source, IOS-XE itself included; and a VRF no instance
  declared was named and not defined.
- **A route whose next hop comes from DHCP is left out and said**
  (CLI codec).  `ip route <prefix> <mask> [<interface>] dhcp` takes
  its next hop from a DHCP server (Cisco's IP Routing
  Protocol-Independent Command Reference, `ip route`: the keyword
  "enables a Dynamic Host Configuration Protocol (DHCP) server to
  assign a static route to a default gateway (option 3)"), and a
  translated route holds an address or an interface name and
  nothing else.  Such a route is not translated, onto IOS-XE as
  onto any other platform, and one row says how many: `ip route: <n>
  route(s) whose next hop is learned from DHCP ...`.  Write the
  target's own form for a DHCP-learned route by hand (on many
  platforms the DHCP client on the interface installs it).  ⚠️ Up
  to 0.8.2 the keyword was kept where the route's interface goes:
  written back to IOS-XE as it was, and onto other platforms a route
  out an interface called `dhcp` (`ip route 0.0.0.0/0 dhcp`, `set
  device "dhcp"`, `gateway=dhcp`) in a job that said `completed`;
  after an interface (`ip route ... GigabitEthernet1 dhcp`) it was
  read past, and the route went out that port with no next hop.
- **`no switchport` on a port with no address** (CLI codec) — read:
  the port is in no VLAN, and EOS, NX-OS, OS10 and AOS-S outputs say
  so.  ⚠️ Up to 0.8.2 the line was not read, and the port came out in
  the default VLAN of a switch.
- **Switchport lines on a port that says `no switchport`** (CLI codec) —
  the port is routed and in no VLAN: its access VLAN, voice VLAN, trunk
  lines and mode are not in the output, and a row names the port
  (`disabled: interface <name> switchport`), whichever line comes first
  and in whichever stanza of the port.  A `switchport` alone after it
  makes the port switched again, with those lines (that the device keeps
  them over the two is an inference, not a page of Cisco's).  A member of
  a port channel keeps its lines.  ⚠️ Up to 0.9.0 the lines won, and the
  port was in the VLAN on the target.
- **`no switchport` in an output** (CLI codec) — a Catalyst's ports are
  switched until the config says `no switchport`, and an address or a
  sub-interface needs a routed port; a router's ports are routed and do
  not have the line (Cisco, Catalyst 3650 command reference and Catalyst
  9300 interface guide, read as search excerpts and not on the page).
  An output does not say which of the two it is for, so:
  - **With the target device declared**, each port and port channel that
    has an address or a sub-interface, or that the source says is
    routed, has the line, and so has each member of such a port channel.
    The management port never has it.  A 2960-S or 2960-X has a
    `! review:` line instead, which holds the job `partial`: Cisco
    supports static routing on them on VLAN interfaces only.
  - **From IOS-XE, with no device declared**, each port keeps what the
    source said of it.  **Known limitation:** a source read over NETCONF
    says nothing of it, and the translation does not tell the two IOS-XE
    sources apart.  An output from such a source has the line on no port,
    and nothing says so.  For a Catalyst, declare the target device.
  - **Otherwise** no port has it.  One comment line at the top names the
    ports that need it on a Catalyst, and the job has the same sentence
    as a warning that does not hold it.  A declared device whose model is
    not known as a Catalyst (a target profile of your own under another
    name, or a router) has the same comment; from IOS-XE, the ports whose
    line the source states keep it and are not named.
  ⚠️ Up to 0.8.2 no output had the line and nothing said so: on a
  Catalyst, the addresses and sub-interfaces of such ports do nothing.
  Translate such a config again with the target device declared.
- **A port that borrows its address is named, not translated** (CLI
  codec). `ip unnumbered <type> <number>`, with or without `poll`, and
  `ipv6 unnumbered <type> <number>`: the port uses the address of the
  interface it names. The tree has no form for that and no output has
  the statement, so the port is in the output without that address. A
  row of the sections not translated names the port and the interface
  it borrows from, and the job is `partial`: write the target's own
  form, or an address, by hand. (Forms: Cisco's IOS IPv6 command
  reference and the Catalyst 9200 command reference, 17.8.x, read as
  search excerpts and not on the pages.) ⚠️ Up to 0.8.2 nothing said
  it, in jobs that said `completed`.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui-64` (CLI codec): the config states a
  prefix, and the device makes the last 64 bits from its own hardware
  address, so no config has the address and another device would make
  another one. It is in no output. A row of the sections not translated
  names the interface and the prefix, and the job is `partial`: write
  an address on the target by hand. An ordinary address beside it is
  translated. (Form: Cisco's IP Addressing Configuration Guide for IOS
  XE, read as a search excerpt and not on the page.) ⚠️ Up to 0.9.0
  nothing said it, in jobs that could say `completed`.
- **IPv6 that is on with no address stated is named.**  `ipv6 enable`
  on an interface with neither an IPv6 address nor an IPv6 client turns
  IPv6 on with the link-local address the device makes; and `ipv6
  address <name> <last part>/<length>` takes the first part of the
  address from a prefix the config gives by its name.  No output has
  either.  A row of the sections not translated names the interface, and
  the job is `partial`: turn IPv6 on there, or write the address, by
  hand.  Beside an address or a client `ipv6 enable` adds nothing and
  has no row.  `ipv6 address autoconfig default` is read as the client
  it is; the default route it takes with the address is named in a row
  that holds the job too: set that route by hand.  (CLI codec.  Forms:
  Cisco's IPv6 command reference and IPv6 Configuration Guide, read as
  search excerpts and not on the pages.)  ⚠️ Up to 0.9.0 the first two
  were not read, nor an `autoconfig` line with `default`, and nothing
  said so.
- **A word after an interface's address that is not known.**  (CLI codec.)
  `secondary` and `link-local` are read as they are.  Any
  other word (`anycast` on an `ipv6 address` line, say) can change what
  the address is: an IPv6 address with one is left out, an IPv4 address
  is translated, and the row that names the interface holds the job
  `partial`.  ⚠️ Up to 0.9.0 an IPv6 address with such a word was in
  no output and no row, and an IPv4 one was translated with nothing said, in jobs that could say
  `completed`.  Translate a config that has such a line again.
- **An interface with two IPv6 clients.**  (CLI codec.)  `ipv6 address
  dhcp` and `ipv6 address autoconfig` can stand on one interface, and the
  tree holds one: the DHCP client is translated, a row names the other,
  and the job is `partial`.  ⚠️ Up to 0.9.0 the later line was taken and
  nothing said so.
- **No `terminal length 0`.**  Netcanon uses `--More--`
  space-injection for paging.  This is a hard rule (see
  [`../../AGENTS.md`](../../AGENTS.md)) — don't try to bypass.
- **A Catalyst's management port is `GigabitEthernet0/0` in a
  management VRF** (`Mgmt-vrf`, `management`, `mgmt` and their
  spellings), and comes out as the target's management port (AOS-S
  `oobm`, EOS `Management1`).  In the VRFs that Cisco's software makes for
  it (`Mgmt-intf`, `Mgmt-vrf`, `mgmtVrf`), `GigabitEthernet0` (a router's),
  `FastEthernet0` (a 2960-X's) and `FastEthernet1` (a Catalyst 4500's, by a
  community config alone) are the management port too, and
  `GigabitEthernet0/0` is in `Mgmt-intf`.  Any other port in such a VRF is a front
  port that is routed there, and keeps a front port's name.  ⚠️ Up to
  0.9.0 it was taken for the management port as well: check the
  interfaces of that VRF in an output of 0.9.0 or earlier.  The VRF keeps
  its name: NX-OS, OS10 and AOS-CX have one of their own for the port, so
  onto them the port has a review line and the job is `partial`.
- **Another interface in `Mgmt-vrf` or `Mgmt-intf`.**  As a target
  (CLI codec), an interface that another platform's config has in a VRF
  of that name is written in it, under a review line, and the job is
  `partial`.  Cisco's guide to the Catalyst 8400 says that no other
  interface can join `Mgmt-intf` (read as a search excerpt); no page was
  found that says whether one can be in a switch's `Mgmt-vrf`.
- **Declaring a Catalyst as the source or target device** — the
  Catalyst 9300 is a model family: a stack of up to eight switches,
  each with the network module in its bay (or none).  The
  higher-scale models (C9300-24UB, -48UB, -24UXB) are a family of
  their own, because Cisco's data sheet says they "need to be stacked
  with other higher-scale models".  The Catalyst 9300X is in the C9300
  family, because Cisco stacks it with a C9300 at StackWise-480
  speeds; its bay takes the C9300X network modules only
  (`HundredGigE1/1/1-2` on a C9300X-NM-2C), the C9300X-NM-4C only on
  the C9300X-24Y, -48HX and -48TX, and the names of its own ports
  (`TwentyFiveGigE1/0/N`, `TenGigabitEthernet1/0/N`) are `inferred`.
  The C9300X-48HXN is not modelled.  A port's name is its type, then
  switch, module and port, with the type taken from Cisco's interface
  lists for each group of ports: a C9300-48UXM is
  `TwoGigabitEthernet1/0/1-36` and then `TenGigabitEthernet1/0/37-48`,
  and a C9300-NM-8X in switch 2 is `TenGigabitEthernet2/1/1-8`.  State
  each switch's number: a switch that is alone keeps the number it
  was last given, so its ports can be `GigabitEthernet3/0/N`.  The
  stack's one management interface, `GigabitEthernet0/0`, belongs to
  no switch and pairs with the other side's management port.  The
  source switches are read from the config's `switch N provision`
  lines (`detect-deployment`, and the Interface rename modal): Cisco
  says the type on that line "must match the switch type of the newly
  added switch", and that the stack keeps the line "whether or not the
  provisioned switch is part of the stack" (Stack Manager and High
  Availability Configuration Guide, IOS XE 17.12.x, Catalyst 9300,
  "Offline Configuration to Provision a Stack Member") -- so it states
  what the stack is provisioned for.  The lines themselves are not
  translated, and the job lists each.  No line of the config states a
  network module, so no switch is proposed with one fitted; where a
  switch has a bay, declare the module that is fitted.  The XML of the NETCONF codec is not
  read.  The Catalyst 9200 is three families, because Cisco stacks
  none of them with another: `C9200`, `C9200-PB` (the C9200-24PB and
  -48PB) and `C9200L`, whose uplinks are fixed and named as module 1
  (`TenGigabitEthernet1/1/1-4` on a C9200L-24P-4X).  A PXG model's
  Multigigabit ports are `TenGigabitEthernet`, numbered on from its
  gigabit ports; on the C9200L-48PXG-4X that its twelve are ports
  37-48 is inferred, since Cisco's command reference numbers
  TenGigabitEthernet ports 37 to 48 but says a 48-port switch's
  Multigigabit ports are 41-48.  The C9200-NM-2Q is not modelled.
  The Catalyst 3850 is one family, `C3850`, a stack of up to nine;
  Cisco's limit of eight for a stack that holds a WS-C3850-24XS, -24XU
  or -12X48U is not checked.  Two of its parts are `inferred`: the
  WS-C3850-12X48U's Multigigabit ports at 37-48, and the
  C3850-NM-2-10G's names, `GigabitEthernet1/1/1-2` and then
  `TenGigabitEthernet1/1/3-4` (Cisco says only that its two left slots
  take 1G and its two right slots 1G or 10G).  The C3850-NM-2-40G and
  the WS-C3850-48XS are not modelled.  The Catalyst 3650 is one family,
  `C3650`, a stack of up to nine whose uplinks are fixed and named as
  module 1, as a C9200L's are.  The names of a TD, PD, FD or PDM
  model's two 1G and two 10G uplinks are `inferred`
  (`GigabitEthernet1/1/1-2` and then `TenGigabitEthernet1/1/3-4`, from
  Cisco's labels G1-G4 and TE3-TE4), and so are the Multigigabit ports
  of the WS-C3650-12X48UQ and -12X48UR, at 37-48.  The WS-C3650-8X24PD,
  -8X24UQ, -12X48FD and -12X48UZ are not modelled; the family's YAML
  says why.  The Catalyst 9300L and 9300LM are one family, `C9300L`, a
  stack of up to eight whose uplinks are fixed and named as module 1;
  the Multigigabit ports of its UXG models and of the C9300LM-48UX,
  and the C9300LM's `TwentyFiveGigE1/1/1-4` uplinks, are `inferred`.
  The Catalyst 2960-X and 2960-XR are three families: `C2960X` (LAN
  Base) and `C2960XR`, each a stack of up to eight that Cisco does not
  build of the two together, and `C2960X-LL` (LAN Lite), which does
  not stack and whose names are `inferred` (the interface chapters of
  Cisco's 2960-X guides say nothing of LAN Lite, and its 2960-S guide names a LAN Lite 2960-S
  port with no switch number, `gigabitethernet0/4`).  Every port is
  module 0 of the switch, and the SFP
  uplinks are numbered on from the downlinks
  (`GigabitEthernet1/0/49-52` on a WS-C2960X-48TS-L); a D model's two
  SFP+ uplinks, `TenGigabitEthernet1/0/1-2`, are `inferred`, since
  Cisco's guides name them only in examples, on module 0 in one
  release and on module 1 in the next.  The stack's management port is
  `FastEthernet0`: declared, it pairs with the other side's management
  port; with no device declared, it is known by its VRF (`Mgmt-vrf`,
  above), and in none a job onto another vendor lists it as
  untranslated.  The
  WS-C2960X-24PSQ-L, and a stack with a Catalyst 2960-S, are not
  modelled.  The 2960-X runs Cisco IOS 15.2, which the codec reads as
  it reads the IOSv captures.
  The Catalyst 3750-X is one family, `C3750X`, a stack of up to nine
  with one network-module bay, named as a 3850's; its management port
  is `FastEthernet0`.  A port of the C3KX-NM-10G or C3KX-SM-10G is
  named by the optic in it (`GigabitEthernet` with a 1G SFP,
  `TenGigabitEthernet` with an SFP+), so each module is described with
  an SFP+ in each 10G slot (`TenGigabitEthernet1/1/1-2`); with 1G SFP
  modules fitted, declare the bay empty.  The names of the C3KX-NM-1G
  and C3KX-NM-10GT ports, and of the SFP downlinks of the 12S and 24S,
  are `inferred`.  The Catalyst 3560-X, and a stack with a 3750-E or
  3750, are not modelled.
  The Catalyst 2960-S LAN Base models are one family, `C2960S`, a
  FlexStack stack of up to four named as a 2960-X's are; its
  management port is `FastEthernet0`, and a D model's SFP+ uplinks,
  `TenGigabitEthernet1/0/1-2`, are `inferred`.  The 2960-S LAN Lite
  models, the 2960-SF, and a stack of a 2960-S with a 2960-X, are not
  modelled.
  The Catalyst 9500 (UADP 2.0) is one family, `C9500`: the C9500-12Q,
  -24Q, -16X and -40X, alone or one of a StackWise Virtual pair (mode
  `stackwise-virtual`, switches 1 and 2; a switch that is alone is
  switch 1), with one management port, `GigabitEthernet0/0`.  A
  C9500-16X or -40X takes a C9500-NM-8X or C9500-NM-2Q as module 1.
  The 10G ports of the C9500-16X, -40X and C9500-NM-8X are `inferred`.
  A breakout is not modelled: the `TenGigabitEthernet` names of a
  40G port broken out are not ports of the inventory, and come back as
  off-inventory.  A bundle part number (C9500-16X-2Q, C9500-40X-2Q,
  C9500-24X, C9500-48X) is declared as its base model with its module.
  The Catalyst 9500 High Performance models (C9500-32C, C9500-32QC,
  C9500-48Y4C, C9500-24Y4C) and the 9500X are not modelled; target
  profiles describe the C9500-48Y4C and C9500-24Y4C, graded
  `vendor-doc`: Cisco's guides number their ports, name the
  management port `GigabitEthernet0/0`, and give the High Performance
  switches, these two among them, the type words `TwentyFiveGigE` and
  `HundredGigE`.  Each profile is for 100G optics in its uplinks:
  whether an uplink with a 40G optic keeps its name is not established.
  Other Catalyst series are not modelled yet, and a proposal names
  their type in `unknown_parts`.  A C9300 config lists the
  interfaces of every network module the chassis could take, whichever
  one is fitted, and an application-hosting port; no configuration of
  another Catalyst was seen, so whether one does the same is not
  established.  With both devices
  declared — in the Interface rename modal or on the API — those
  names come back as off-inventory (and
  some of them can be displaced), so the job is `partial` although the
  model is right.  Where the target model lists no management port, a
  management port is kept as the target's out-of-band form if it has
  one and still asks for your decision.  (An `interface Null0`
  stanza was reported as off-inventory, and a VRRP `track <object
  number>` read as a port name, up to 0.8.2.)  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **Hash portability.**  A local user keeps its secret where the
  target takes that form, and is otherwise left out under a
  `review:` line in the output, and the job is `partial` with a
  warning that names the account:
  type 5 (`$1$`) onto EOS, NX-OS, IOS-XR, OS10, Junos and VyOS; type 7, 8
  and 9 onto IOS-XR (and back onto IOS-XE); a typed password
  (`password 0`) onto every target that takes one.  IOS-XE takes no
  `$5$` or `$6$` hash from another platform.  A type 5 secret is
  read by the crypt id of its payload (up to 0.8.2 OS10 left it
  out), and the job warns of each account an output carries an MD5
  crypt for: a weak hash, whose password should be set anew on the
  device.  A type 6 password (AES
  under the device's master key) and a type 4 secret are left out on
  every target, IOS-XE included: up to 0.7.7 a type 6 value was
  taken for a typed password, and onto VyOS, FortiOS, RouterOS and
  AOS-S the ciphertext was written as the account's password.  Look
  for such an account in an old output.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) "Hash-portability
  policy".
- **Backup-side**: `cisco_more_paging: true` in the device-definition
  YAML — see [`../../netcanon/definitions/library/cisco/`](../../netcanon/definitions/library/cisco/)
  for the canonical examples.

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md) — when something
  doesn't translate cleanly
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) — diagnostic
  flowchart
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md) — the cross-mesh audit
