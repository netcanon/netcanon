# Cisco NX-OS — What works for me?

If you operate Cisco Nexus (NX-OS) data-center switches and want to
know what Netcanon does for you, this is the page.

## TL;DR

- **`cisco_nxos`** — `show running-config` text **bidirectional**
  (parse AND render).  **Certification: certified.**

NX-OS is a distinct grammar from IOS-XE — it gets its own codec, its
own `CapabilityMatrix`, and its own render path.  The codec targets
the NX-OS 9.x+ data-center surface (Nexus 3000/9000-class): L2
switchport + VLAN database, port-channel LAGs, VRFs with RD /
route-target, VXLAN-EVPN (L2VNI + symmetric-IRB L3VNI), HSRP, VRRP
version 2, and the
IPv4 Distributed Anycast Gateway.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- A port profile (`port-profile [type <type>] <name>`) is written out
  into each interface that inherits it (`inherit port-profile
  <name>`), ahead of the interface's own lines, which hold ("Commands
  that you enter under the interface mode take precedence", Cisco
  Nexus 9000 NX-OS Interfaces Configuration Guide, Port Profiles).  A
  profile that inherits another is that one's lines and then its own,
  its own holding, up to four profiles in a chain ("Four levels of
  inheritance are supported"); a fifth, or one that closes a loop, is
  a row.  A profile an interface inherits is applied only where it
  says `state enabled`; one that does not is a `disabled:` row, and so
  is not applied.  A profile the text does not define is a row.  Not
  established: whether NX-OS gives a profile's `description` line to
  the interfaces that inherit it; it is taken as theirs.  Up to 0.8.2
  no profile was read: a port that took its mode and its VLANs from
  one had neither in the output.
- `hostname`, or `switchname`, which NX-OS takes for the same setting
  ("The switchname command performs the same function as the hostname
  command", Cisco Nexus 9000 NX-OS Fundamentals Configuration Guide,
  Basic Device Management): the first line of the two names the
  device, and a later one is a row.  ⚠️ Up to 0.7.7 a `switchname`
  line was a row and the device had no name in the output (`switch`
  on NX-OS, where the renderer writes a default): translate such a
  config again
- Interfaces — name, description, enabled state, MTU, IPv4 + IPv6
  addresses (a link-local one as `ipv6 link-local <address>`, NX-OS's
  own line for it, which has no prefix length: a source that gives
  another than 64 bits is a `! review:` line), VRF binding
- A tunnel's mode and two ends, in the forms Cisco's Nexus 9000 NX-OS
  Interfaces Configuration Guide gives: `tunnel mode gre ip` or
  `tunnel mode ipip [ip]`, `tunnel source` (an IPv4 address, or an
  interface, its type and number together or apart, as in the guide's
  `tunnel source ethernet 1/2`) and `tunnel destination` (an IPv4
  address or a host name).  Any other `tunnel` line of an interface
  -- `tunnel use-vrf`, `tunnel path-mtu-discovery`, an IPv6 end,
  `tunnel mode ipip decapsulate-any` -- is a row of the sections not
  translated, which names the statement and the tunnels and no value.
  Onto NX-OS an end that is an IPv6 address is a `! review:` line in
  the stanza, and the job is `partial`.  ⚠️ Up to 0.8.2 neither end
  was read or written: a tunnel came out with no ends on every
  target, NX-OS included, in jobs that said `completed`, and
  `decapsulate-any` was read as a plain `ipip`.  Translate such a
  config again.  A tunnel that states no mode line is GRE (the
  guide: "GRE mode is the default tunnel mode."), and is written
  `tunnel mode gre ip`, where its name is `Tunnel` and a number (a
  name that only begins with those letters is given no kind); one
  whose mode is not read has no kind.
  Onto NX-OS a tunnel the tree holds as neither GRE nor IP-in-IP --
  of no kind, IPsec, VXLAN or EoIP -- is written with no mode line,
  which the switch takes for GRE, under a `! review:` line that says
  so, and the job is `partial` (up to 0.8.2 nothing said it).
  ⚠️ Up to 0.8.2 a tunnel with no mode line had no kind, and
  `tunnel mode ipv6ip` (IPv6 over IPv4) was read as `ipip`; it is a
  row now.
- L2 switchport — access / trunk mode, access-VLAN, trunk allowed-VLAN
  list, trunk native VLAN, port-channel (`channel-group <N> [force]
  [mode <m>]`) membership: a line with no mode is `on` (static), as
  NX-OS has it by default.  ⚠️ Up to 0.8.2 a member line with no mode,
  or with `force`, was read as nothing: the port left its
  port-channel, in a job that said `completed`
- VLANs — ID, name, tagged/untagged port lists (VLAN-centric
  projection from the per-interface `switchport` form), and an
  address held on the VLAN record (see Common gotchas).  A name below a
  line of several (`vlan 20-22,30`) is each one's, and a part of the
  list that names no VLAN has a row and the job is `partial`.  ⚠️ Up to
  0.9.0 such a name was read as nothing, and the job could say
  `completed`
- A VLAN out of service — `state suspend` and `shutdown` below its `vlan`
  line.  They are two settings, and taking one back leaves the other.
  By Cisco's guides VLAN 1 and those above 1001 take neither, so such a
  VLAN of another platform gets a `! vlan <id> -- review:` line, and the
  job is `partial`.  ⚠️ Up to 0.9.0 neither was read, and the VLAN was in
  service in the output
- Static routes — default VRF **and** per-VRF (`ip route` under
  `vrf context <name>`); a `vrf <name>` after a route's next hop
  names the next hop's VRF, and such a route is left out and counted
  (see Common gotchas)
- The VRF `default` is the global table (Cisco: "All Layer 3 interfaces
  exist in the default VRF until they are assigned to another VRF"): a
  port (`vrf member default`) or a route (under `vrf context default`)
  of it is in no VRF in the output.  An `rd`, route targets or a `vni`
  stated for it are not translated, and a row says so and holds the job
  `partial`.  A management port another platform states in the global
  table (`vrf default` on an EOS `Management1`) is `mgmt0`, which NX-OS
  has in `management`: a comment line says that the routes of the global
  table do not serve it there, and the job is `partial`.  With no such
  line on the source nothing says so yet.  ⚠️ Up to 0.9.0 it was read as a
  VRF of its own
- LAGs (`port-channel<N>` reconciled with cross-vendor names like
  `ae<N>` / `Port-channel<N>` / `trk<N>`); `port-channel<N>.<M>` is a
  sub-interface of the LAG, read as an interface and not as a LAG of
  its own

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- Who may ask SNMP -- a user whose own line names an ACL (`snmp-server
  user <name> use-ipv4acl <acl>`, `use-ipv6acl`, `use-acl`) is left
  out, with every trap host sent as it, as a community with one is; and
  under `no snmp-server protocol enable` SNMP is off, so no community,
  user or trap host is read.  A row counts them.  Up to 0.8.2 the user
  was written for every host, and the second line was passed over.
- SNMPv3 user groups -- an NX-OS user's group is a role:
  `network-admin` reads and writes every object and `network-operator`
  reads it (Cisco's predefined roles), and those two are read as that
  grant; another role is one the config defines, whose grant the tree
  does not hold.  As a target, a user whose group reads and writes
  every object is written in `network-admin`, one whose group reads it
  in `network-operator`.  A user whose grant the tree does not hold, or
  whose group grants it no access (NX-OS has no role that grants none),
  is written into its group under a `review:` line, and the job is
  `partial`; where that group is named as one of NX-OS's built-in
  roles, the line is in the user's place, since written the user would
  have the role's access.  A user of no group from another platform is
  written in no role, under a `review:` line, since it then has the
  role NX-OS gives such a user.  Up to 0.8.2 a user's group was written by
  its name alone, and a group named `network-admin` on another
  platform gave the user that role on NX-OS.
- SNMP v2c community + v3 USM (community, location, contact,
  trap-hosts, v3 users with auth + priv).  Every community is read:
  `rw` or `group network-admin` writes, `ro` or `group
  network-operator` reads (read-only where the line says nothing);
  one with another group or an ACL is left out, with a row.  A trap
  host is read with the community its host line names, and written
  with the community its source sends it (the tree's first, where
  the source names none for it), one the device does not state
  included; with none, it is a `review:` line.  An address the
  source sends two communities is two host lines, the second under
  a `review:` line that asks for a check on the device: Cisco's
  NX-OS system management guide says a switch can have more than
  one host receiver, and no page found says whether a second host
  line for one address adds a receiver or replaces the first.  The
  line does not hold the job.  A host sent v1/v2c informs (`informs`,
  which the host acknowledges and the switch sends again until it
  does) is read as one, and written `snmp-server host <address>
  informs version 2c <community>` (a trap host `traps version 2c`);
  an `informs version 3` line is a row, since an SNMPv3 inform is sent
  as a user of the receiver's engine, which the tree does not hold.
  Up to 0.8.2 an informs line was read as a trap host.  Up to 0.8.2 every
  host was written with the tree's first community.
  Up to 0.7.7 such a host was written `public` under a review
  line, and a host line that sends SNMPv3 notifications
  (`... version 3 ...`) was read as a v2c host, and from 0.8.0 to
  0.8.2 it was a row.  It is now read as a host sent SNMPv3
  notifications as its user, at its level (`traps version 3 priv <user>`), and
  written as one only beside a user of that name in the output:
  a host whose user is absent, or refused with its keys, is a
  `review:` line, and the job is `partial`.  A `version 3` line
  with no level is not read (a row).
  The `use-vrf`, `filter-vrf` or `source-interface` line NX-OS
  prints beside a host's `traps` line is a row as well (its VRF and
  source interface are not translated); up to 0.7.7 it was read as
  a host.  Where that line sends the host in a VRF other than
  `default` (`use-vrf <name>`) or filters it by one (`filter-vrf`),
  the host's `traps` line is not read either, and is a row; so is a
  host line that names a UDP port other than 162 (`udp-port <n>`).
  The tree holds no host's VRF or port, and every output writes a
  host in the global table, to port 162: up to 0.8.2 such a host
  was written there.
- Local users — named NX-OS `role` (network-admin / network-operator
  / custom) + hashed password, form-preserving.  A `password 5` is
  read by the crypt id of its payload, so one that holds an MD5
  crypt is written onto OS10 as well (up to 0.8.2 it was left out
  there), and the job warns of each account an output carries an
  MD5 crypt for, a weak hash
- VRFs — name, description, route-distinguisher, route-target
  import/export
- VXLAN-EVPN — VLAN↔VNI binding (`vlan N / vn-segment`), the `nve1`
  VTEP (source-interface, UDP port, multicast group, flood list), and
  the symmetric-IRB **L3VNI** (`vrf context X / vni N`).  As a
  target, a VTEP whose source no record states (a VyOS one that
  states none, one whose loopback the map dropped, an overlay of L3
  VNIs only) is written with a review line where `source-interface`
  would go.  ⚠️ Up to 0.7.7 it was written `loopback0`, an interface
  nothing named.  A VTEP the source states by its address (AOS-CX
  `source ip`, VyOS `source-address`) is written as the interface
  that holds that address, and where no one interface holds it, the
  review line names the address.  ⚠️ Up to 0.8.2 the address itself
  was written there (`source-interface 10.255.0.1`)

> **Management-plane caveat.**  When NX-OS is the **target**, the codec
> now renders `ip domain-name` / `ip name-server` / `ntp server` /
> `logging server` (promotion #4 — domain / DNS / NTP / syslog
> round-trip), but still emits no `ip dhcp` / `radius-server` config —
> those surfaces stay declared `unsupported` (the live validation
> report flags the loss rather than reporting `severity: ok`).  See
> [What we don't do](#what-we-dont-do).  `clock timezone` is read and
> written for UTC and a zone that is one offset all year (`clock
> timezone EST -5 0` is `Etc/GMT+5`; one beside `clock summer-time` is
> a row and no zone); any other zone is a comment line that holds the
> job, NX-OS taking an offset and a summer-time rule and no name.
> Whether NX-OS takes the label `UTC-5` that is written is not
> established: the 10.2(x) guide allows up to eight characters, the
> 9.3(x) guide three.

## L3 redundancy: HSRP, VRRP + IPv4 Distributed Anycast Gateway

### HSRP (FHRP)

NX-OS states first-hop redundancy as HSRP or as VRRP, each nested
under its interface:

```text
interface Vlan10
  hsrp 10
    priority 110
    preempt
    ip 10.1.10.1
```

The canonical model is vendor-neutral (`CanonicalVRRPGroup` with a
`mode in {"vrrp", "hsrp", "carp"}` discriminator).  On render, an
HSRP group is an `hsrp` block, and a VRRP group a `vrrp` group where
NX-OS's `vrrp` form holds it ([VRRP](#vrrp), below).  A CARP group, a
VRRP group that form does not hold, and every other VRRP group of the
same interface are written as `hsrp` blocks: NX-OS takes one
first-hop redundancy protocol on an interface ("Do not configure more
than one first-hop redundancy protocol on the same interface", Cisco's
Nexus 9000 NX-OS Unicast Routing Configuration Guide, Release
10.6(x)).  The operator's redundancy intent for the virtual IP
survives; the wire protocol changes (this is declared
[lossy](#lossy-paths)), and a `! review:` line in the group says so:
HSRP does not peer with VRRP or CARP, so replace every router of the
group together, or change the protocol by hand.  The line holds the
job `partial` (⚠️ up to 0.8.2 every group was written as HSRP, a VRRP
group among them, nothing said it, and a job whose only loss it was
said `completed`).

What the parser reads of a group's block: `ip <address> [secondary]`,
`priority`, `preempt`, `authentication text <key>` and
`authentication md5 key-string [0] <key>`, with Cisco's defaults for
what the block does not state (priority 100, no preemption).  Every
other statement -- `timers`, `track`, `name`, a preempt `delay`, a key
chain, a key the switch printed encrypted (`key-string 7`), an `hsrp
<group> ipv6` block, a group past 4095 -- is said in a row of the
sections not translated, one row for each kind, never with its value.
An encrypted key is not the key, so the group is kept with no
authentication (up to 0.7.7 the parser read `key-string 7 <key>` as
the key `7`).  A `!` line inside a block is a comment, not a
statement.

The interface's `hsrp version 2` is read onto each group of the
interface, and the renderer writes it where a group holds it, as
well as where a group needs it (a group above 255).  So a
same-vendor round trip keeps a group's addresses, priority,
preemption, key and version; nothing states version 1, which is
the default (Cisco's HSRP guides: "Version 1 is the default version
of HSRP").  Up to 0.8.2 a version 2 that no group needed was not
kept, and a row said so.

### VRRP

A VRRP group of version 2 is written in NX-OS's own form, after a
`feature vrrp` line (Cisco's Nexus 9000 NX-OS Unicast Routing
Configuration Guide, Release 10.6(x), "Configure VRRP"):

```text
interface Vlan10
  vrrp 10
    priority 110
    authentication text <key>
    advertisement-interval 3
    address 10.1.10.1
    no shutdown
```

The priority, the interval and a key are written only where the group
is not at Cisco's default (priority 100, an interval of one second, no
authentication), and `no preempt` only for a group that does not
preempt (a group preempts by default); the address is always written,
and so is `no shutdown`, a group being "disabled by default"
(Release 10.1(x)).  What the form does not take is not written, and a
`! review:` line in the group says so and holds the job `partial`:

- a group whose source states no VRRP version, or version 3, on a
  switch written in version 2 (below): it is written as version 2, and
  a router of the group that runs version 3 does not peer with it;
- a priority of 0 or 255 (NX-OS takes 1 to 254) or an interval past
  255 seconds: the group is written with the default;
- an MD5 key: "VRRP supports two authentication functions: no
  authentication and plain text authentication" (10.6(x)), so the
  group is written with no key, and the line says where, never the
  key.  An HSRP group's MD5 key is written as before
  (`authentication md5 key-string 0`);
- a virtual address after the first: an NX-OS `vrrp` group takes one
  virtual IPv4 address.

A VRRP group of version 3 is written in NX-OS's `vrrpv3` form, after a
`feature vrrpv3` line ("Configure VRRPv3", Release 10.6(x); the ranges
are from the command reference of Release 10.1(x)):

```text
interface Vlan10
  vrrpv3 10 address-family ipv4
    address 10.1.10.1 primary
    address 10.1.10.2 secondary
    priority 110
    preempt
    timers advertise 3000
    no shutdown
```

Every virtual address is written, the first `primary` and the others
`secondary`.  The priority is written where it is not 100, and the
interval in milliseconds (`timers advertise`, 100 to 40950) where it is
not one second.  `preempt` or `no preempt` is always written: no page
of Cisco's that was read says what a version 3 group does with neither.
`no shutdown` is always written, with no `! review:` line: it leaves
the group running whichever default a group has.  That form is
inferred from NX-OS's `no` convention, and was not seen in a printed
running-config.  A group is written running whatever its source says
of it: the tree holds no state for a group.  No committed OS10 input
states `shutdown` inside a `vrrp-group` block, so no OS10 group is
written running that its source held shut.  What the form does not
take is not written, under a `! review:` line that holds the job
`partial`: a priority of 0 or 255; an interval past 40 seconds; and any
key -- Cisco gives authentication for version 2 alone, and the line
says where, never the key.  A description, tracking and a virtual MAC
are not written, as for a `vrrp` group.

A version 3 group's IPv6 virtual addresses are written in a `vrrpv3
<N> address-family ipv6` group, after its IPv4 one where it has IPv4
addresses too, with the same settings (a `! review:` line is written
once, in the group's first block):

```text
interface Vlan10
  vrrpv3 10 address-family ipv6
    address fe80::1 primary
    address 2001:db8:10::1
    priority 110
    preempt
    no shutdown
```

The first link-local address is written `primary`, and every other
address after it with no word after it, in the group's order.  What
the sources read (December 2026) say:

- Cisco's NX-API REST SDK guide, Release 10.6(x), "Configuring VRRPv3"
  ([developer.cisco.com](https://developer.cisco.com/docs/cisco-nexus-3000-and-9000-series-nx-api-rest-sdk-user-guide-and-api-reference/latest/configuring-vrrpv3/)): "For VRRPv3 IPv6 configurations,
  link local is the primary address."  Its CLI example writes the
  link-local address `primary` and a global one bare.  RFC 5798
  (§5.2.9, [rfc-editor.org](https://www.rfc-editor.org/rfc/rfc5798.html)) puts the link-local address first
  in an IPv6 advertisement as well.
- The command reference, Releases 10.2(x) and 10.5(x), "A Commands"
  ([10.2(x)](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/102x/command-reference/config/b_n9k_config_commands_1021/m_a_cmds.html), [10.5(x)](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/105x/command-reference/config/b_n9k_config_commands_1051/m_a_cmds.html)): two address statements in
  the IPv6 mode, `address <ipv6_addr>` and `address <ipv6_addr>
  primary`; `secondary` is in its IPv4 mode alone.
- The configuration guide, Release 10.6(x), "Create VRRPv3 groups"
  ([10.6(x)](https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/106x/configuration/unicast-routing-configuration/cisco-nexus-9000-series-nx-os-unicast-routing-configuration-guide/m_configuring_vrrp.html)): `address ip-address [ primary | secondary ]`,
  for a primary or a secondary address of either family.

The bare form is the one all three take, so it is written; the parser
reads all three forms.  No printed running-config of such a group was
seen, as for `no shutdown`.  No page read says NX-OS makes up a
link-local virtual address, and none is made up: a group none of whose
IPv6 addresses is link-local is written as HSRP (below), its line
citing the NX-API guide's sentence.  ⚠️ Up to 0.8.2 no IPv6 address of
a VRRP group was written: every such group was written as HSRP.

NX-OS runs one version at a time: "When VRRPv3 is in use, VRRPv2 is
unavailable; you must disable any VRRPv2 configuration before
configuring VRRPv3" (10.6(x)).  So the switch is written in one
version: the one most of the groups written in a VRRP form state, 3
where as many state each, and 2 where none states one -- the rule the
OS10 renderer has for its switch-wide `vrrp version`.  A group whose
source states the other version, or none, is written in the switch's
version under a `! review:` line that says so.  ⚠️ Up to 0.8.2 every
group of version 3 was written as HSRP.  A group that states no
version does not decide it, for an IPv6 group as for an IPv4 one: a
config whose groups state none (an EOS or an AOS-CX one) is written to
version 2, and its IPv6 groups as HSRP.

A group the switch's form does not hold is written as HSRP, with
every other VRRP group of its interface: one with an IPv6 virtual
address on a switch written to version 2 (the `vrrp` form takes none),
one none of whose IPv6 addresses is link-local, one numbered past 255,
or any VRRP group of an interface that also has an HSRP group.  Its
line gives the reason, and a second line says its IPv6 addresses are
not written; a group moved there by a neighbour's says "another group
of this interface is written as HSRP".

What the parser reads of a `vrrp` group: `address`, `priority`,
`preempt` and `no preempt`, `advertisement-interval`, `authentication
text <key>`, and `shutdown` / `no shutdown`, which are the group's,
not its interface's.  A group is read as in force only where it states
`no shutdown`; one under `shutdown`, or that states neither, is left
out and said in a row (`disabled:`) that names its interface and group
number and never a value.  That is a reading of Cisco's "disabled by
default", not verified on a device.  Every other statement -- `track`,
a forwarding threshold, a second address -- is said in a row, one for
each kind, never with its value.

What the parser reads of a `vrrpv3 <N> address-family ipv4` group:
`address <ip> [primary]` and `address <ip> secondary`, `priority`,
`preempt` and `no preempt` (a `delay minimum` is said in a row),
`timers advertise` where it is a whole number of seconds (another is
said in a row, and the group advertises every second), and `shutdown` /
`no shutdown`.  A version 3 group is read as in force unless it states
`shutdown`: Cisco's version 3 examples configure a group with neither
and show it running, and the sentence on a disabled default is in the
version 2 section alone.  A group that states no `preempt` is read as
preempting, RFC 5798's default (inferred).  A `description`,
`object-track` and `vrrp2` are said in rows, and so is a block of the
other version whose number the interface has already opened, which is
not read.  A `vrrpv3 <N> address-family ipv6` group is read into the
group of its number: `address <ipv6> primary` is its primary address,
and `address <ipv6>` and `address <ipv6> secondary` the others, in the
order they are stated (an address with a zone or a prefix length is
said in a row); its other statements are read as the IPv4 family's.
Where both families of a number are in force, the group takes the IPv4
family's priority, preemption and interval, and an IPv6 family that
states others is said in a row (`vrrpv3 ipv6 settings`); a family
under `shutdown` is left out and said on its own.  ⚠️ Up to 0.8.2 an
IPv6 group was said in a row and not read.  ⚠️ Up to 0.8.2
the parser read no `vrrp` or `vrrpv3` block: each group was dropped
and nothing said so, and a group's `no shutdown` was read as its
interface's, so an interface the config shuts came out enabled.

### IPv4 Distributed Anycast Gateway

Fabric-mode anycast: a chassis-wide MAC plus a per-SVI marker.

```text
fabric forwarding anycast-gateway-mac 0001.c73a.0000
!
interface Vlan100
  ip address 10.1.100.1/24
  fabric forwarding mode anycast-gateway
```

Canonical mapping:

- `fabric forwarding anycast-gateway-mac AABB.CCDD.EEFF` lands on
  `CanonicalIntent.anycast_gateway_mac` (dotted-triplet ↔ canonical
  colon-hex).
- Per-SVI `fabric forwarding mode anycast-gateway` mirrors the
  primary IP as the anycast (`virtual_gateway_address = ip`).  The
  IOS-XE CLI codec holds its anycast gateway the same way, and writes
  it as the interface's `mac-address`: a Catalyst has no `fabric
  forwarding` lines.

**IPv6 anycast is unsupported** — IPv4 DAG is fully wired; the IPv6
companion parses-and-ignores in v1 (parity with the IOS-XE codec's
identical IPv6-anycast deferral).

## Lossy paths

- **`/interfaces/interface/vrrp-groups/group`** — a VRRP group of
  version 2 is written as a `vrrp` group, one of version 3 as a
  `vrrpv3` group, in the switch's one version, and an HSRP group as an
  `hsrp` block; a CARP group, a VRRP group neither form holds, and
  every other VRRP group of its interface are written as HSRP (see
  above).  A statement of a group the parser does not read (timers of
  a `vrrp` group, a preempt delay, a type-7 key, an interval of no
  whole second, settings a group's two families state differently,
  tracking) is said in a row of the job.  Each of the
  two fields is declared lossy on its own
  (`vrrp-groups/group/{track-interfaces,virtual-mac}`): the group is
  written tracking no interface, and with its protocol's own MAC.
- **`/interfaces/interface/vrrp-groups/group/{mode,advertisement-interval,virtual-ipv6s,description,vrrp-version}`**
  — each is lossy on its own as well: a group written as HSRP from
  another protocol is under a `! review:` line that says so, with
  HSRP's default timers (a `vrrp` group keeps an interval of 1 to 255
  seconds, a `vrrpv3` group one of 1 to 40); IPv6 virtual addresses
  are written in a `vrrpv3 <group> address-family ipv6` group only
  where the switch is written to version 3 and one of them is
  link-local, and otherwise are not written (an HSRP group's would be
  an `hsrp <group> ipv6` group, which the codec does not write), under
  a `! review:` line in the group that holds the job `partial`; no
  description (the `vrrp` and HSRP groups have none, and
  none is written in a `vrrpv3` group); and a group of the version the
  switch is not written in is written in the switch's, under a
  `! review:` line.
- **`/interfaces/interface/ipv4/address/virtual-gateway-address`** —
  a Distributed Anycast Gateway, the gateway that is the interface's
  own address, is written (above); a virtual address of its own beside
  the interface's (EOS `ip virtual-router address`, Junos
  `virtual-gateway-address`) has no NX-OS form and is dropped.
- **`/interfaces/interface/ipv4/address/virtual-gateway-mac`** — the
  MAC of a virtual gateway is written only with the gateway the codec
  writes, a Distributed Anycast Gateway that is the interface's own
  address (above).  The MAC of any other virtual gateway is dropped
  with it.
- **`/interfaces/interface/dhcp-client`** — NX-OS takes a DHCP
  client, `ip address dhcp`, on a physical Ethernet port, mgmt0 or a
  VLAN interface, and ten on a switch at most (Cisco Nexus 9000 NX-OS
  Interfaces Configuration Guide, 7.x, "Limitations for Using DHCP
  Client on Interfaces"): a client there is written, a routed port
  that is one with `no switchport` first, and read back.  A client on
  another kind of interface (a port-channel, a loopback, a
  sub-interface), past the tenth, or beside a static address is not
  written, and a review line in the stanza says so, which holds the
  job.  ⚠️ Up to 0.8.2 the codec wrote no client and the parser did
  not read the line: an interface that took its address by DHCP came
  out with none.
- **`/interfaces/interface/dhcp-client-v6`** — a DHCPv6 client is
  written where an IPv4 one is, on a physical port (`no switchport`
  first), mgmt0 or a VLAN interface, ten on a switch at most, and read
  back: `ipv6 address use-link-local-only` and then `ipv6 address dhcp`,
  ahead of every address of the stanza.  Cisco's guide wants the first
  line before the second, and says that static addresses are cleared
  where the client is not the first (Nexus 9000 NX-OS Interfaces
  Configuration Guide, 7.x and 10.7(x), read as search excerpts and not
  on the page).  So beside a static IPv6 address, a link-local one too,
  the client is not written, and a review line asks you to choose one.
  On another kind of interface and past the tenth a review line says
  why it is not written.  No NX-OS form was found for an address made
  from a router's advertisements or from a delegated prefix: a row of
  the job names the interface.  Each of these makes the job `partial`.
  The guide also says that a switch takes no DHCP relay beside a DHCP
  client.  ⚠️ Up to 0.9.0 the line was not read and no client was
  written; such a port came out as a switched one, and the job could
  say `completed`.
- **`/interfaces/interface/config/{ip-mtu-beside-mtu,ipv6-mtu-beside-mtu}`**
  — NX-OS has one MTU for the payload and the IP packet of either
  family.  An IP or IPv6 MTU the source states apart from its MTU
  (IOS-XE `ip mtu` or `ipv6 mtu`, IOS XR `ipv4 mtu`, Junos `family
  inet mtu`, AOS-CX's default IP MTU of 1500 under a raised `mtu`) is
  not written: the interface is written with its MTU, and packets up
  to it are sent.
- **`/interfaces/interface/tunnel-type`** — `gre` and `ipip` are
  written (`tunnel mode gre ip`, `tunnel mode ipip`, with `feature
  tunnel`); an IPsec, VXLAN or EoIP tunnel has no NX-OS
  interface-encapsulation form, and the tunnel is written with no
  mode.
- **`/interfaces/interface/config/type`** — an interface's type is
  taken from its name's prefix (`Ethernet`, `loopback`, `Vlan`,
  `port-channel`, `nve`, `mgmt`), which may not catch every IANA type.
- **`/vlans/vlan/description`** — a VLAN is written with its name and
  no description line.  Where its name is only the name of an
  interface of the config, or empty, its description is written as
  its name (an OPNsense `<descr>`, a RouterOS comment, a FortiOS
  alias); any other description is dropped.
- **`/vlans/vlan/ipv4/address/{secondary-ip,virtual-gateway-address,virtual-gateway-mac}`**
  — an address held on a VLAN record (the address of a Junos `irb`
  unit a VLAN binds) is written as `interface Vlan<N>`: a secondary
  address is marked so by its place after the first, and an anycast
  gateway that is the address itself is `fabric forwarding mode
  anycast-gateway`.  A gateway beside the address, and the MAC of one
  address, have no NX-OS form and are not written.
- **`/routing/static-route/description`** — render emits destination
  + next-hop + metric only; the static-route name/description drops.
- **`/routing-instances/instance/route-distinguisher`** — `rd auto`
  is preserved verbatim as a sentinel; cross-vendor renderers that
  don't recognise it must synthesise an explicit RD.  An explicit RD
  round-trips losslessly.
- **`/routing-instances/instance/rt-imports`** — `route-target both
  <rt> evpn` preserves the RT value but the L2VPN-EVPN address-family
  discriminator reverts to IPv4-unicast cross-vendor.
- **`/vxlan-vnis/vni`** — a VNI's `suppress-arp` flag doesn't
  round-trip.  How it replicates broadcast does: its multicast group,
  its list of peers (`ingress-replication protocol static`), or
  `ingress-replication protocol bgp`.  Where an NX-OS source states no
  way for a VNI, none is written.
  ⚠️ Up to 0.8.2 the last was written as a bare `member vni <n>`, which
  does not ask for BGP replication, and a group stated for every VNI
  (`global mcast-group <group> L2`) was not read; it is the group of
  each member VNI that states neither a group nor a replication of its
  own.  A `member vni` line of a range (`5001-5008`) is each of its
  VNIs; a second group address on a line, and a list of VNIs with
  commas, are not read: they have a row in the Tier-3 list and a review
  line in an NX-OS or IOS-XE output.  A VNI that is a VRF's is written
  `member vni <n> associate-vrf` alone.  The output is BGP-EVPN on every
  render (`host-reachability protocol bgp`).  The VLAN↔VNI binding
  itself round-trips.
- **`/vxlan-vnis/udp-port`** — no `vxlan udp-port` line is written,
  so a VXLAN UDP port other than the IANA 4789 (the older 8472, say)
  is dropped and reads back as 4789.
- **`/routing-instances/instance/instance-type`** — a VRF is written
  as `vrf context <name>`, which has no MAC-VRF form: a Junos
  `mac-vrf` instance is written as a VRF.
- **`/evpn-type5-routes/route`** — EVPN Type-5 is modelled as the
  VRF's L3 VNI (`vrf context X / vni N` with `member vni N
  associate-vrf`), not as a record a prefix: a source's per-prefix
  Type-5 routes are not written.
- **`/local-users/user/privilege-level`** — NX-OS named roles map to
  numeric privilege (network-admin / vdc-admin → 15, else → 1) for
  cross-vendor targets; the named role round-trips losslessly
  same-vendor.
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  It is written as it stands only from a
  config of NX-OS.  From another platform the account is given `role
  network-admin` at privilege 15 and `role network-operator` below it,
  chosen from the privilege level; the source's role is not carried.
  An account at a level from 2 to 14 is a `network-operator` too,
  declared at `/local-users/user/privilege-level/from-2-to-14`.
  An account in a role the source config defines is written under a
  `review:` line onto NX-OS, since what the role grants is not
  translated, and the job is `partial`.
- **`/snmp/v3-user/group`** — an NX-OS user's group is a role
  (above), so the source's group name is not kept; a user whose
  group's grant the tree does not hold, or whose group grants it no
  access, is written in its own group under a `review:` comment line.
- **SNMPv3 `auth-passphrase` / `priv-passphrase` / `engine-id`** — the 10.x
  `localizedV2key` digest normalises to the older `localizedkey`
  form, and engineIDs are colon-decimal; cross-vendor / cross-version
  migration requires re-keying the v3 user on the target.
- **SNMPv3 protocols** — a v3 user's `auth` is written `md5`, `sha`,
  or with a hyphen `sha-224`, `sha-256`, `sha-384` or `sha-512`, and
  its `priv` `des`, `aes-128` or `aes-256`, as Cisco's NX-OS System
  Management Configuration Guide names them.  `sha-256` arrived in
  9.3(7), the other SHA-2 sizes are first listed in the 10.3(x) guide,
  and `aes-256` in 10.5(2): an older Nexus refuses such a line.  NX-OS
  has no AES-192 and no 3DES, so a user of either is a `review:` line
  in place of the user and the job is `partial`.  Up to 0.8.2 a SHA-2
  was written as one token (`auth sha256`) and AES-192 and 3DES as
  keywords NX-OS does not take, and a hyphenated SHA-2 line was not
  read, so its user was lost.  MD5, SHA-1 and SHA-224 give a key
  shorter than AES-256 takes, and the two methods of extending it in
  use (Cisco's and the AES draft's) do not decrypt each other's users;
  no Cisco page found says which NX-OS uses (the IOS-XE page that
  names Cisco's method is not a page of NX-OS), so a user from another
  platform with such a pair is written under a `!` comment line that
  asks for a check on the device, and the job is not held.
- **A `priv` that names no cipher** — NX-OS prints `priv <key>` with
  no cipher as often as `priv aes-128 <key>`, and which cipher the
  bare form is the text does not say: the default moved from DES to
  AES-128 ("New users (Release 10.1(1) and later) are default
  configured with AES-128 protocol", Cisco, Nexus 9000 System
  Management Configuration Guide; the Nexus 7000 8.x guide names no
  release for the same change).  Such a user is read with its key and
  no privacy protocol, written back as it stands onto NX-OS, and onto
  every other platform is a comment line with `review:` in place of
  the user, and the job is `partial`.  Up to 0.8.2 it was written onto
  most platforms with no privacy at all, its key dropped, and onto
  Dell OS10 with AES, in jobs that said `completed`.
- **`/system/raw-sections/vdc`** and **`…/features`** — N7K VDC
  virtualisation grammar is discarded (a default single-VDC wrapper
  is synthesised on render); `feature <name>` lines are derived on
  render from the canonical-tree shape, so source `feature` lines not
  motivated by a canonical surface (e.g. `feature scp-server`) drop.

## What we don't do

**Management-plane Tier-1/2 surfaces NX-OS render drops** (declared
`unsupported` so the loss is visible, not silent):

- `timezone` other than UTC and a zone that is one offset all year
  (a comment line that holds the job; `domain`, DNS, NTP and syslog
  servers round-trip — promotion #4)
- DHCP server pools (and every field of one: gateway, DNS servers,
  domain, lease)
- RADIUS servers (host + shared secret)
- IPv6 anycast-gateway (and the MAC that goes with one)
- A per-port voice VLAN
- An SNMP community the source answers only from the hosts or
  networks it lists (a FortiOS community's hosts, a RouterOS
  community's `addresses`, a VyOS community's `network` and
  `client`), or from none: the renderer has no form for the list, so
  the community is left out rather than written open to every host
- The routed sub-interface that takes its port's untagged frames
  (IOS-XE `encapsulation dot1Q N native`, Junos `native-vlan-id N`):
  it is written for its tag alone, and nothing in the output sends
  the port's untagged frames to it
- The inner tag of a Q-in-Q sub-interface (see "One tag per
  sub-interface" below)

Deliberately deferred to [Tier
3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Routing protocols** — `router bgp` / `router ospf` / `eigrp` /
  `isis` stanzas (surfaced on the `dropped_tier3_sections` banner;
  not auto-rendered)
- **ACLs** — standard / extended / IPv6 (auto-translating ACL
  semantics across vendors risks shipping subtly-permissive rules).
  One in use on a port, a VLAN (`vlan filter`) or a line makes the job
  `partial`, onto every target, and a row says where.  Up to 0.9.0 it
  did not
- **Firewall / NAT** — NX-OS does not host a stateful firewall or
  typical edge NAT
- **QoS** — `class-map type qos` / `policy-map type qos` /
  `service-policy`
- **A port mode other than access, trunk and Q-in-Q** — `switchport
  mode fex-fabric`, `private-vlan host` and the like.  Such ports are
  named in one row of the sections not translated; each is written in
  no mode, and on most targets in no VLAN.  A Q-in-Q port
  (`switchport mode dot1q-tunnel`) keeps its mode: it is written as
  one on IOS-XE CLI and EOS, and under a review line elsewhere

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`vpc domain`, `evpn`, `ip prefix-list`, `spanning-tree mode`,
`logging level`, `line vty`, `copp profile`), never a value; one row a
kind, however many lines it has.  A `feature` line is a row where
nothing reads what it enables (`feature bgp`, `feature ssh`, `feature
vpc`); one whose configuration the parser reads (`feature
interface-vlan`, `feature lacp`, `feature hsrp`, `feature tunnel`,
`feature vrrp`, `feature nv overlay`, `feature vn-segment-vlan-based`,
`feature fabric forwarding`) is not: what it enables is translated, and the renderer
writes its own `feature` lines from the tree -- none for the anycast
gateway, which Cisco's VXLAN BGP EVPN design guide configures with no
`feature fabric forwarding` line.
That includes the forms of a command the parser reads only in one
form or only once: a `logging` or `ip name-server` line that names no
address, a `vlan configuration` line, an `snmp-server user` line with
no `auth`, a second `hostname` or `switchname`, `ip domain-name`,
`location` or `contact` line, and a second line of a local
user's name (`username <name> sshkey ...`; the tree holds one line of
each).  The renderer writes its own `vdc`, `line` and `boot` lines,
which are not the source's, so their rows are on an NX-OS job onto
NX-OS too.  A line that begins with a word NX-OS configurations are
not seen to begin with (a terminal's prompt above the printout, say)
is counted in one row that shows none of its text.  Until 2026-11-13
only the kinds a pattern named (routing protocols, ACLs, route maps,
QoS maps, crypto, AAA, SPAN sessions) had a row, and the rest were in
no output and no row, in jobs that said `completed`.  Not reached: an
indented line of a stanza the parser reads that the stanza's reader
does not take has no row (an interface's `tunnel` lines excepted,
above), nor has a banner or a scheduler job, whose lines are text.

If your migration involves these surfaces, plan to hand-translate
them or pair Netcanon with a complementary tool — see
[`../COMPARISON.md`](../COMPARISON.md).

## Real-world fixtures we've validated against

Provenance + per-fixture detail, for every committed capture, in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md);
the releases they state are in
[`RESULTS.md`](../../tests/fixtures/real/RESULTS.md).  The
`batfish/lab-validation` NX-OS 9.2(3) configs (Apache-2.0) among them
span four scenarios:

- **`batfish_nxos_hsrp_nxos1.txt`** / **`…nxos2.txt`** — HSRP (FHRP)
  HA pair + port-channel LAG
- **`batfish_nxos_evpn_l3vni_nx1.txt`** / **`…nx2.txt`** —
  VXLAN-EVPN symmetric-IRB **L3VNI** + `nve1` VTEP
- **`batfish_nxos_evpn_l2vni_nx1.txt`** — VXLAN-EVPN **L2VNI**
  (`vn-segment`)
- **`batfish_nxos_bgp_redist_d1.txt`** — BGP redistribute-connected
  + VRF

(The high interface counts in these captures reflect batfish's full
chassis dumps — every Ethernet port appears, most unconfigured.)
What is still wanted is in
[`WANTED.md`](../../tests/fixtures/real/WANTED.md).

## A banner is text

The parser reads a banner, and a scheduler job's commands, as text,
not as lines of the config: each line of it is passed over by every
reader of the parse (the Tier-3 rows and the check for a JSON or XML
paste included), and nothing of it is translated.  Detection still
reads the text as it came.

- **`banner motd` and `banner exec`** in column 0, then the delimiter:
  the first character after the type that is not white space (Cisco:
  "Very first char is delimiter char"; every printout has one space
  there, and Batfish passes over any).  NX-OS prints the delimiter as
  it was typed, and a config carried over an upgrade keeps one that
  10.1(x) no longer takes for a new banner, so any character is one,
  compared by its case.  `banner motd` with nothing after it opens
  nothing, nor does `no banner ...`.
- **Where the body ends**: at the next occurrence of the delimiter,
  anywhere -- on the line that opens it (`banner motd #Welcome to the
  Switch#`, Cisco's own example), in the middle of a later line, or at
  its start; every published printout has it alone on a line.  What
  follows it on its line is discarded: Cisco's NX-API page pairs the
  line `banner exec 123:12` with the message `23:` (the rule that
  pairing needs is inferred from it).  A typed text ends at the
  delimiter's first occurrence, and the printer writes the delimiter
  that was typed, so no stored text holds its own end.
- **`scheduler job name <name>`** runs to a line that is `end-job`, in
  column 0 (an indented `end-job`, or `end-jobs`, is the job's text).
  The job's commands are printed as they were entered -- in column 0
  on 9.2(2), indented on 10.3(3) -- and run when the job runs; they
  are not configuration in force.  (The end line is from published
  `show running-config` files; no Cisco page prints a job.)
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: cisco_nxos: line <n> ...`): a body with no end before the end
  of the text (`opens a block of text ...`; every printout has the
  closer, so the text was cut short; read as it stands, nothing after
  it is configuration), and a line of a body that ends in another
  character than a line feed -- a form feed, a vertical tab, a carriage
  return on its own (`is a line of a banner, or of another block of
  text, and ends in a character ...`): the switch ends a line at a line
  feed, so where it ends the body is not where those lines say.  Paste
  the whole of `show running-config`.

⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
banner line `username <name> password ... role network-admin` became
an account with privilege 15 on the target, and its `vlan`,
`interface`, `ip route` and `ip access-list` lines became VLANs,
interfaces, routes and a Tier-3 row, in jobs that said `completed`.
If you translated an NX-OS config with a banner with 0.7.7 or earlier,
translate it again, and look in the old output for accounts,
interfaces, VLANs and routes the switch does not have.

## A config without its indentation

The parser reads a stanza's lines by their indentation: `show running-config`
prints an interface's lines, a VLAN's and a VRF context's indented under it.  A text with NO indentation -- no
line but a comment or a bare `!` begins with white space, and a stanza is followed
by a line at the left margin that is no other stanza, no `!` and no
`exit` or `end` -- is refused in words (`parse failed: cisco_nxos: this
text has no indentation. ...`), naming the line of the first such
stanza and quoting nothing of the text.  The parser cannot tell where
a stanza of such a text ends, and a guess would put a line where the
switch does not; what the switch itself makes of such a text is not
established here.  Any white space in front of a line is indentation,
a no-break space included, as the parser's readers take it: a config
copied out of a web page is read.  A text in which only SOME lines
lost their indentation is read by its indentation, each dedented line
as a line of the top level.

An `ip route` after an empty `vrf context` is one such line: typed
after it, it is the VRF's route, and read as a line of the top level
it would be a global one.

⚠️ Up to 0.7.7 such a text was read: every interface address, description and VLAN membership was lost,
and the VLAN names and VNIs, in a job that did not say
so.  If you translated an NX-OS config that had lost its indentation,
translate it again from `show running-config` as the switch prints it.

## Common gotchas

- **A header names one interface, or none.**  NX-OS takes a type and
  its number written apart (`interface ethernet 2/1`) and a range or
  a list where a name goes (`interface ethernet 2/29-30`, `interface
  ethernet 2/29, ethernet 2/33, ethernet 2/35`: "Dashes separate
  contiguous interfaces and commas separate noncontiguous
  interfaces", in Cisco's Nexus 9000 interfaces guide).  A spaced
  header is read as the one name its two words spell, in the letters
  the config has (`ethernet2/1`).  A header that names a range or a
  list configures each interface it names and is not translated: no
  interface is made of it, nothing in its stanza is read, and the
  job lists the header with the number of lines under it, and is
  `partial` for them (up to 0.9.0 the row held no job).  `interface
  breakout module <n> port <ports> map <mapping>` is listed too, and
  holds none.  Configure the
  ports a range covers on the target by hand.  ⚠️ Up to 0.7.7 the
  parser took the first word of a header for the name: `interface
  ethernet 1/1` was an interface called `ethernet`, two such stanzas
  one interface, `interface port-channel 1` and `interface
  port-channel 2` one port-channel, a range an interface named for
  the range and a breakout line one called `breakout`, in jobs that
  said `completed`.  Translate such a config again.
- **A port under sub-interfaces says `no switchport`.**  Cisco has the
  parent of a sub-interface configured as a routed interface (Nexus
  9000 Interfaces Configuration Guide, 9.3(x), "Configuring Layer 3
  Interfaces", read as a search excerpt and not on the page), so a
  port or port channel that carries one has the line, as one with an
  address does; a port that only its sub-interfaces name is given a
  stanza for it.  A port in a switchport mode keeps the mode, and a
  sub-interface of it is written under a `! review:` line, which holds
  the job `partial`.  `mgmt0`, a loopback, a VLAN interface and a
  tunnel never have the line.  ⚠️ Up to 0.8.2 a port with no address of
  its own was written as a switched port under its sub-interfaces, and
  a tunnel with an address had the line.  Translate such a config
  again.
- **A word after an interface's address is named, not translated.**
  `ip address` and `ipv6 address` with `tag <n>` or `route-preference
  <n>`, and `ipv6 address` with `secondary`.
  The address is translated; the word has no form in the tree, and a
  row of the sections not translated names it with its interfaces. Any
  other word can change what the address is, so an IPv6 address with
  one is left out, and its row holds the job `partial`. (Forms:
  Nexus 9000 command reference, "I Commands", read as a search excerpt
  and not on the page.) ⚠️ Up to
  0.9.0 an IPv6 address with such a word was in no output and no row,
  in jobs that could say `completed`. Translate such a config again.
- **A port that borrows its address is named, not translated.** `ip
  unnumbered loopback <number>`: the port uses the address of the
  interface it names. The tree has no form for that and no output has
  the statement, so the port is in the output without that address. A
  row of the sections not translated names the port and the interface
  it borrows from, and the job is `partial`: write the target's own
  form, or an address, by hand. (Form: Nexus 9000 Interfaces
  Configuration Guide, 7.x, "Configuring Layer 3 Interfaces", read as
  a search excerpt and not on the page; no page was found that has
  `ipv6 unnumbered` on NX-OS, and such a line has the row too.) ⚠️ Up
  to 0.8.2 nothing said it, in jobs that said `completed`.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui64`: the config states a prefix, and the
  device makes the last 64 bits from its own hardware address, so no
  config has the address and another device would make another one. It
  is in no output. A row of the sections not translated names the
  interface and the prefix, and the job is `partial`: write an address
  on the target by hand. An ordinary address beside it is translated.
  `ipv6 address use-link-local-only`, which turns IPv6 on with the
  link-local address the switch makes, has a row as well and holds the
  job the same way: turn IPv6 on there by hand. Ahead of `ipv6 address
  dhcp` it has none: the client turns IPv6 on. (Forms: Nexus 9000
  command reference, 9.3(x), "I Commands", read as a search excerpt and
  not on the page.) ⚠️ Up to 0.9.0 nothing said it, in jobs that could
  say `completed`.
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
  that holds the job too: set that route by hand.  ⚠️ Up to 0.9.0 none of
  the three was read, and nothing said so.
- **A routed port with no address, and the members of a routed port
  channel.**  A port that says `no switchport` on an NX-OS, EOS, OS10
  or IOS-XE source and has neither an address nor a sub-interface is in
  no VLAN there, and has the line in the output.  So has a Junos port
  whose unit 0 has `family inet` or `inet6` and no address.  Of two lines of one
  port, `no switchport` and `switchport`, the last one counts; `default
  interface <name>` is not read.  Switchport lines left on
  a port that says `no switchport` (an access VLAN, a trunk line, a mode)
  are not acted on and not in the output, and a row names the port
  (`disabled: interface <name> switchport`).  ⚠️ Up to 0.9.0 they won,
  and the port was in the VLAN on the target.  Cisco has the members of a port
  channel all in Layer 2 or all in Layer 3, and puts `no switchport`
  on a Layer 3 member ahead of `channel-group` (Nexus 9000 Interfaces
  Configuration Guide, 7.x, "Configuring Port Channels", read as a
  search excerpt and not on the page), so each member of a port channel
  that the output writes as routed has the line too, and a member of
  any other has none.  A source that gives a member of a port channel
  sub-interfaces of its own contradicts itself: the member has no line
  for them, and nothing says so.  ⚠️ Up to 0.8.2 neither was written:
  such a port came out in the switch's default VLAN.  Translate such a
  config again.
- **One tag per sub-interface.**  The sub-interface statement this
  codec reads and writes is `encapsulation dot1q <id>`, one tag: a
  source's sub-interface of two tags (IOS-XE `second-dot1q`, EOS
  `inner`, Junos `vlan-tags`) is left out under a `! interface <name>
  (inner tag <n>) -- review:` line, which holds the job `partial`;
  its neighbours of one tag are written.  ⚠️ Up to 0.8.2 it was
  written with its outer tag alone, which gives its address to that
  VLAN's single-tagged frames, and only the validation report's
  "inner tag dropped" said anything.  Translate such a config again.
  An `encapsulation dot1q` line that is not one VLAN id, 1 to 4094
  (`encapsulation dot1q 0`: VID 0 is a priority tag and no VLAN),
  is not read: the sub-interface is left out with its addresses, and
  a row of the Tier-3 banner names it.  ⚠️ Up to 0.7.7 the line's
  first number was the tag.  Cisco numbers a Nexus 9000
  sub-interface 1 to 4094 (Interfaces Configuration Guide, 10.2(x)):
  from another vendor a unit numbered above that goes where its port
  goes named by its tag (IOS-XE `GigabitEthernet0/0/1.4095` with
  `encapsulation dot1Q 11` is unit 11 of the port), and one with no
  tag is listed in the job, which is `partial`.  ⚠️ Up to 0.8.2 such
  a unit was written with its own number, which NX-OS does not take.
- **A host's active-backup bond has no form on NX-OS.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  NX-OS has no such bond: the LAG is written as a static
  aggregate (`channel-group <N> mode on`) with a `! review:` line
  beside it, and the job carries a warning.  Configure the ports it
  faces as a static aggregate too, or re-design the bond.
- **A VLAN's address with no interface of its own gets one.**  A
  source can hold a VLAN's address on the VLAN itself: Junos folds
  the address of an `irb` unit that a VLAN binds with `l3-interface`
  onto the VLAN.  As a target, NX-OS writes `interface Vlan<N>` for
  it (and `feature interface-vlan`), with the addresses after the
  first `secondary`; an interface of the VLAN the source already
  has, in any spelling, is the one written.  The address's anycast
  virtual gateway is not written.  Release 0.7.7 and earlier wrote
  nothing for such an address, and the job's validation report
  listed it as lossy.
- **A port with a switchport mode and an address holds the job.**  A port is
  switched or routed.  Where the config states both on one, the output
  has what the target can write of the two, a row names the port, and
  the job is `partial`; which of the two holds is not read.  ⚠️ Up to
  0.9.0 such a job said `completed` onto EOS, IOS-XE, NX-OS, OS10 and
  Junos.
- **An interface opened in more than one stanza is one interface.**
  Its lines are applied in the order they stand, and the output has one
  stanza.  Up to 0.9.0 the output had it twice, and VyOS, FortiOS and
  AOS-S kept the first and lost what the second states.  A `no
  interface` or `default interface` after the stanza, a short form of
  the name beside the long one, and a second VRF each have a row and make
  the job `partial` ([`../CAPABILITIES.md`](../CAPABILITIES.md) § "Cross-paradigm
  exceptions").
- **An interface's VRF is ahead of its addresses.**
  NX-OS clears the addresses of an interface when `vrf member` is
  entered, so the line is in the first stanza of an interface, ahead of
  every address (a stanza with a switchport mode, whose port refuses
  the line, is passed over; up to 0.9.0 it stood in the stanza the source had it
  in, and the switch lost the addresses of the ones before).  Where
  interfaces that a port map gives one name are in two VRFs, no line is
  written, a review line asks you to choose one, and the job is
  `partial`.
- **A front port in VRF `management` is a front port.**  The management
  port is `mgmt0`, by its name; `Ethernet1/1` with `vrf member
  management` keeps a front port's name on every target.  ⚠️ Up to 0.9.0
  it was taken for the management port, and with `mgmt0` in the same
  config both came out under one name: check an output of 0.9.0 or
  earlier.  As a target, an interface other than `mgmt0` that another
  platform's config has in a VRF `management` is written in it under a
  review line, and the job is `partial`: Cisco's Nexus 9000 unicast
  routing guide says that only `mgmt0` can be in that VRF.
- **`mgmt0` with no VRF line.**  A device prints `vrf member management`
  on the port; a config written by hand may leave it out.  A port with an
  address, or with a route in that VRF, is then read as in `management`.
  **This is inferred** from two sentences of the same guide (`mgmt0`
  cannot be assigned to another VRF, and NX-OS creates the VRF by
  default); it does not say where a port with no line is.  A port with
  neither is read as in no VRF.  ⚠️ Up to 0.9.0 such a port was in one
  routing table with the front ports in the output: check an output of
  0.9.0 or earlier.
- **`mgmt0` in a VRF of another name.**  By the same guide `mgmt0` can be
  in no VRF but `management`.  As a target, a management port that
  another platform's config has in a VRF of another name (`Mgmt-vrf`,
  `MGMT`) is written in `management` with the static routes and the
  description of its VRF, and no VRF of the old name is written.  A review
  line on the port names the old VRF, and the job is `partial`.  Nothing
  moves, and the line asks you to put the port and its routes in
  `management`, where the source's VRF holds more than that: another
  interface, a second management port, an RD, a route-target, an L3 VNI
  or a type-5 route, or a static route that joins it to another VRF
  through an interface.  The same goes where the source has a VRF
  `management` beside it, in any letter case, or a second VRF whose name
  differs in the case alone.  A line that is not translated and names the
  old VRF (an NTP or a log server) has its row as before: write it for
  `management`.
  ⚠️ Up to 0.9.0 nothing was said, and the job could be `completed`:
  check an output of 0.9.0 or earlier.
- **A route whose next hop is in another VRF is left out.**  NX-OS
  writes `vrf <name>` after a route's next hop for "the VRF for the
  next hop, if it is different from the present VRF" (Cisco, Nexus
  9000 "Configuring Static Routing").  The tree has no form for such
  a route: it is not translated, and one `ip route: <n> route(s)
  whose next hop is in another VRF ...` row on the migrate banner
  counts such routes, and the job is `partial`.  A `vrf` that names the
  route's own VRF (`vrf
  default` at the top level) is read past, and a preference written
  after it is the route's.  ⚠️ Up to 0.7.7 the words were read past:
  the route was written into its own VRF, its next hop looked up
  where it is not, and a preference after them was lost.
- **A route's preference may stand behind `name` and `tag`.**  Cisco
  gives the order `[name <name>] [tag <value>] [<preference>] [track
  <object>]` (Nexus 9000 command reference, `ip route`), and the
  preference is read in that place and right after the next hop.  An
  interface in two words (`vlan 10`, `ethernet 1/2`, `null 0`) is one
  name.  A `track` is not carried, and a word that is not known ends
  the reading of the line; each is counted in a row and the job is
  `partial`, and so is a route line that is not read at all.
  ⚠️ Up to 0.9.0 a preference behind `name` or `tag` was lost, so a
  backup route became the equal of the route it stands behind, and
  `vlan 10` was an interface `vlan` at preference 10, in jobs that
  could say `completed`.  A mask in four parts is read as a length;
  whether a switch prints one is not established.
- **A DNS, NTP or syslog server of a VRF other than `default` is
  left out.**  `use-vrf <name>` at the end of `ip name-server`,
  `ntp server` and `logging server` names the VRF the server is
  reached in; `use-vrf default` is the global table, and such a
  server is read as before.  The tree has no form for a server's
  VRF: such a server is not translated, and one row a kind on the
  migrate banner (`ip name-server: <n> server(s) reached in a VRF
  other than the global table ...`, `ntp server: ...`, `logging
  server: ...`) counts them.  Add each on the target in its VRF.  A
  `logging server` line that names no VRF is read as the global
  table's: which VRF NX-OS uses for it is not established by any
  Cisco page, and reports differ, so check such a server on the
  target.  ⚠️ Up to 0.7.7 the `use-vrf` was read past, and a
  `management` server was written in the global table on every
  target.
- **A trunk's allowed list means what it says.**  A trunk with no
  `switchport trunk allowed vlan` line — a vPC peer link, usually —
  is read as a trunk of EVERY VLAN, the NX-OS default, and reaches
  another vendor as that.  `switchport trunk allowed vlan none`, and
  a list emptied by `remove` or `except`, is a trunk of NO VLAN.
  `add` and `remove` on an interface's first allowed line start from
  every VLAN, and an interface whose stanza is met twice has ONE
  list.  As a target: every VLAN is written as a trunk with no
  allowed line, never as `1-4094` — NX-OS keeps a block of ids for
  itself (3968-4047 unless it is moved) and does not take them in a
  list; no VLAN is `switchport trunk allowed vlan none`; any other
  list is written as ranges.  Release 0.7.7 and earlier had one
  value, an empty list, for a trunk that allows no VLAN and for one
  that states no list: a `none` trunk came out here as a trunk of
  every VLAN, and a peer link reached Junos, OS10 and AOS-S carrying
  none — check trunks translated that way.  A port with a
  `switchport trunk` line and no `switchport mode trunk` line is NOT
  a trunk: an NX-OS port is an access port until it is told
  otherwise.  Such a port is what its mode line says, or, with none,
  an access port where it states an access VLAN.  It keeps its trunk
  lines, is given nothing from the default (no list, no native VLAN),
  and its lines are written back under it when NX-OS is the target.
  Up to 0.8.2 the parser read such a port as a trunk where the trunk
  line came before any access line, and it was written as a trunk on
  every target.  On a port that is not a trunk
  an `add` or a `remove` on its first allowed line is read from
  nothing, not from every VLAN (a known limitation).  A trunk keeps a
  `switchport access vlan` line the same way, without acting on it,
  and the line is written back under the trunk (up to 0.8.2 the
  renderer wrote none).  A port
  that says
  `switchport mode trunk` and takes its list from `inherit
  port-profile`, which is not read, is a trunk of every VLAN; so is a
  port-channel member that states the mode and no list where its
  port-channel states no mode.  A member of a port-channel that
  states its mode carries the port-channel's list (up to 0.8.2 it was
  a trunk of every VLAN).  The vendors' own sentences are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunk-that-states-no-allowed-list-platform-by-platform).
- **A trunk's native VLAN, and whether its allowed list names it.**
  `switchport trunk native vlan <N>` is a line of its own, and the
  allowed line can name N or leave it out; either is read as it is
  written and comes back so.  In the canonical tree the list is what
  a trunk carries, so a native VLAN the list leaves out is stated
  and not carried: it reaches AOS-S with no `untagged` line, and a
  `; review:` line that says so, and OS10 as `no switchport access
  vlan` under a `! review:` line (release 0.7.7 and earlier wrote
  the port untagged in that VLAN on both).
  What Cisco says of it: a trunk with no native line uses the default
  VLAN, and "When you remove VLAN1, all data traffic for VLAN1 on
  this port is blocked, but the control traffic continues to move on
  the port."  For a native VLAN other than 1 there is no sentence of
  Cisco's; that it is not carried either follows from Cisco's
  definition of the allowed list, and is an inference.  As a target,
  an AOS-S port that is untagged in one VLAN and tagged in others,
  and an OS10 trunk with an access VLAN, are written with that VLAN
  on the allowed line beside the native line (`switchport trunk
  native vlan 10`, `switchport trunk allowed vlan 10,20,30`), as
  Cisco's own example on that page does.  Release 0.7.7 and earlier
  left it off the allowed line, in jobs that said `completed`: check
  the allowed list of every trunk with a native line migrated then
  from AOS-S or OS10.  **A trunk that states no native VLAN has
  native VLAN 1.**  Cisco: "If you do not configure a native VLAN
  ID, the trunk port uses the default VLAN.", and on the same
  page: "The default VLAN is VLAN1."  Where the trunk's allowed
  list holds VLAN 1 -- the list names it, or there is no allowed
  line -- a port that says `switchport mode trunk` is read as
  carrying VLAN 1 untagged, and Junos, OS10 and AOS-S are written
  so (`native-vlan-id 1`; `switchport access vlan 1`; `untagged`).
  Release 0.7.7 and earlier wrote VLAN 1 TAGGED on those three, in
  jobs that said nothing: check such trunks migrated then.  Where
  the list leaves VLAN 1 out nothing is filled in, and the trunk is
  read as having no untagged VLAN (Cisco: "When you remove VLAN1,
  all data traffic for VLAN1 on this port is blocked, but the
  control traffic continues to move on the port.").  As a target,
  no `switchport trunk native vlan 1` line is written for a trunk
  whose list holds VLAN 1: it is the default, and no real NX-OS
  capture prints the line.  A port that carries NO VLAN untagged
  at its source and has VLAN 1 on its list (a Junos trunk of `vlan
  members all` with no `native-vlan-id`, say) would have the default
  here if it were written no native line.  The one form Cisco
  documents for it on the Nexus 9000 is `vlan dot1q tag native`,
  and it is the device's: "This configuration is global; trunk ports
  on the device either do or do not retain the tagging for the
  native VLAN."  So it is written, once, before the VLANs, where no
  port the check reads blocks it: no port in trunk mode carries a
  VLAN untagged, and no port is in a mode no mode line is written
  for (dynamic, private-vlan, dot1q-tunnel, fex-fabric and the like)
  or holds trunk lines in no mode.  A port written with no mode and
  no trunk line is not counted; should it become a trunk, the line
  tags its native VLAN as well.  Otherwise
  such a trunk is written no native line under a
  `! review:` line that says so
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's allowed
  list is not what I wrote").  Its send half is settled (tagged);
  what it does with an untagged frame it receives, Cisco's pages
  disagree on.  Cisco recommends leaving it off where the connected
  switch does not have it.  **vPC:** Cisco lists "Tagging of native
  VLAN traffic" among the parameters that "must be configured
  identically on both devices of the vPC Peer-Link".  The line is
  decided for one output at a time, so two vPC peers translated
  apart can differ -- one written the line, the other review lines.
  Compare the two peers' outputs.  As a source, `vlan dot1q tag native`
  (with `exclude control` or without) and `switchport trunk native
  vlan tag` are read: a trunk under either carries no VLAN
  untagged, and has no native VLAN in the tree, a stated one
  included; `no switchport trunk native vlan tag` takes a trunk out
  of the line for every trunk.  The VLAN pane's map keeps to that
  reading.  Where a map would bring a native VLAN that the list
  leaves out INTO the list, the native VLAN is cleared if the map
  has merged it with a VLAN of the config that the list names, and
  the new id is taken out of the list if the list only covered that
  number with a range
  (`switchport trunk native vlan 1000` beside `switchport trunk
  allowed vlan 2-999,1001-4094`, and 1000 renumbered to 900); the
  job says which, in a `vlan_rename:` warning
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's
  allowed list is not what I wrote").  The vendors' own sentences
  are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
- **CARP, and an IPv6 VRRP group the switch's form does not hold, are
  written as HSRP; the switch runs one VRRP version.**  A VRRP group of
  version 2 is written as a `vrrp` group and one of version 3 as a
  `vrrpv3` group (see [VRRP](#vrrp)), in the version most of the groups
  state, a group of the other version under a `! review:` line; a CARP
  group, a VRRP group with an IPv6 virtual address on a switch of
  version 2 or with no link-local IPv6 address, one numbered past 255,
  and every
  VRRP group of an interface that has such a group or an HSRP one
  render as `hsrp` blocks, each under a `! review:` line that says
  so.  A `vrrpv3` group is written `no shutdown` whatever its source
  says of it (the tree holds no state for a group), and that form is
  inferred, not seen in a printed running-config; so is a `vrrpv3`
  IPv6 group's `address <ipv6>` with no word after it, which the
  command reference gives.  A VRRP group's MD5 key is not
  written: NX-OS's `vrrp` group takes a text key alone.  Same-vendor
  HSRP round-trips but for the statements the parser says in rows
  (see [HSRP](#hsrp-fhrp)), and a `vrrp` group but for what
  [VRRP](#vrrp) lists.
- **`nve1` is the VTEP, not a routed port.**  The codec intercepts
  `interface nve1` as the VXLAN tunnel-endpoint container (`tunnel`
  kind), not an L3 interface.
- **Some management services don't carry.**  DHCP / RADIUS are
  render-dropped on an NX-OS target, and a time zone that is not one
  offset all year is a comment line — re-apply them on the device.  A
  `radius-server host` or a `tacacs-server host` in an NX-OS source makes
  the job `partial`: no output has the server, and it says who can log in.
  The validation panel flags each.  (DNS / NTP / syslog / domain now
  round-trip — promotion #4.)
- **`feature` lines are regenerated.**  The renderer derives `feature
  interface-vlan` / `feature lacp` / `feature hsrp` etc. from the
  canonical shape; it does not preserve arbitrary source `feature`
  declarations.
- **Dropping the loopback a VTEP sources from leaves the VTEP with
  no source.**  A translation from NX-OS to NX-OS lists the loopback
  under *Other names in the config* in the rename modal.  Renamed
  there, the output follows.  Dropped, its stanza goes, the VTEP is
  written with a review line where its `source-interface` line was,
  and the job says the VTEP lost its source.  ⚠️ Up to 0.7.7 that
  line named `loopback0`, whatever the source had named.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § F.
- **Declaring a Nexus switch as the source or target device** -- the
  Nexus 9300 switches are model families with one mode, `standalone`:
  a switch on its own.  The two switches of a vPC pair are two
  devices; declare each, and translate each config on its own.  A
  port is `Ethernet<module>/<port>`, and a switch's own panel is
  module 1.  The uplink module of a 9396PX, 9396TX or 93128TX is
  module 2 (`Ethernet2/1` onward); in a 93128TX the 12-port module
  has eight active ports, and the 4-port CFP2 module is not offered
  there, because Cisco's guide gives its two active ports in that
  switch two ways.  A port broken out into lanes (`Ethernet1/49/1`)
  is not modelled: its names come back as off-inventory.  The
  management port is `mgmt0`.  A running-config names no Nexus
  model, so the source switch is not read from the config: choose it
  by hand.  A panel Cisco numbers in a figure only, or in no text
  read, is graded `inferred` and its caveat says why.  The 9300 parts
  a family leaves out (the 24-port licensed parts, the ACI-only
  models and others) are listed, with the reason, in its file; no
  Nexus outside the 9300 line, and no modular chassis, is described.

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
