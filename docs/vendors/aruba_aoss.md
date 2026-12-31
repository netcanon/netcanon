# Aruba AOS-S — What works for me?

If you operate Aruba AOS-S (formerly ProCurve) switches and want to
know what Netcanon does for you, this is the page.

## TL;DR

- **`aruba_aoss`** — AOS-S CLI parse + render.  **Certification:
  certified.**  Bidirectional.

The codec covers AOS-S WB / WC / KB software branches across the
major AOS-S generations represented in the corpus: 2920 / 2930F /
2930M stack / 5400R modular chassis.  The CLI grammar is stable
across the AOS-S product line, so other generations (2530, the YA
branch, etc.) parse and render through the same pipeline — they
just aren't pinned by a fixture yet (operator captures welcome —
see [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)).

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname`, and the management plane: the domain (`ip dns
  domain-name`), up to three resolvers by priority, the time servers
  the switch polls (SNTP in unicast mode, or NTP where `timesync
  ntp`, `ntp unicast` and `ntp enable` say so; written in SNTP form,
  with `timesync sntp` and `sntp unicast`) and up to six IPv4 syslog
  servers (`logging <ip>`).  A time server the switch does not poll
  is left out and said, and one of an NTP client in broadcast mode,
  its default, is not translated: no HPE page says whether such a
  client polls it.  What AOS-S cannot be given (a fourth resolver or
  time server, a seventh syslog server, a name, an IPv6 syslog
  server) is a `; review:` line and holds the job `partial`.
  The zone is read and written in `time timezone <minutes>` for UTC
  and a zone that is one offset all year; an offset beside `time
  daylight-time-rule`, and the rule itself, are rows, and any other
  name is a `; review:` line that holds the job.  ⚠️ Up to 0.7.7 no
  `ntp server`, `ip dns
  domain-name` or `logging` line was read, and every resolver and
  time server was written at priority 1 with no `sntp unicast`.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § A
- Interfaces — slot-port and letter-slot-port (`A1-A24`, `B1-B24`
  on modular 5400R) port-id ranges, descriptions, IPv4 SVI L3
- VLANs — ID, name, tagged/untagged port lists with comma-separated
  range expansion (`A2-A6,A8-A10,A12-A24`), `primary-vlan`
- Static routes (incl. `ip default-gateway` form), with a next hop
  in the forms HPE's routing guide gives: an address, `vlan <id>`
  (a route out `Vlan<id>` elsewhere) and `blackhole` (the route that
  discards: `Null0` on IOS-XE, NX-OS, EOS and IOS XR, `nullroute` on
  AOS-CX, `set blackhole enable` on FortiOS, `interface null 0` on
  OS10, `discard` on Junos), each with its `distance`.  As a target
  this codec writes a route that discards `blackhole`.  HPE's guide for
  AOS-S 16.11 prints `null-route` in its place, and the parser reads
  either (up to 0.8.2 a `null-route` line was listed as not read);
  whether 16.11 still takes `blackhole` is not established.  Up to 0.8.2
  such a route made the job `partial`, as a route out an interface
  still does.  `reject` discards with an ICMP
  error the canonical tree cannot say, so it is not read; it is listed
  with every other route line the parser does not read, and such a line
  makes the job `partial` (up to 0.9.0 it could say `completed`).  A route out
  another interface (a routed port, a LAG, a tunnel) or in a VRF --
  AOS-S has none -- is left out of the output under a `; review:`
  line, and the job is `partial`.  `ip default-gateway` is read as a
  route to the default only where the config does not state `ip
  routing`, or states `no ip routing` after it (the later line is
  the one the switch runs): the default gateway "is used only when routing is not
  enabled on the switch" (HPE, AOS-S Multicast and Routing Guide,
  "IP route table", as its text is indexed), so on a switch that
  routes it is left out, listed as `disabled: ip default-gateway`.  On
  a switch that does not route and states a gateway, an `ip route`
  to the default is left out, listed as `disabled: ip route
  0.0.0.0/0`: no HPE page found says whether such a switch uses it
  as well, and the two would be two default routes on a target.
  HP's management guide for the ProCurve 3500yl, 5400zl and 6200yl
  (2006; the line whose software HPE later named ArubaOS-Switch)
  says the switch uses the default gateway "only while operating as
  a Layer 2 device", and tells an operator to configure a static
  default route with `ip route` before enabling routing: such a
  line is accepted on a switch that does not route, and nothing
  there says it is used before routing is on.  Whether such a
  switch uses its other `ip route` lines is not established either;
  they are read.  Up to 0.8.2 the gateway was
  read as a route whatever the config stated, and a config with both
  was written two default routes
- LAGs (`trk<N>` reconciled with cross-vendor `Port-channel<N>`).  The
  device writes a LAG `trk1` on its `trunk` line and `Trk1` everywhere
  else; it is one name here, `trk1`, as a key of a rename map (`Trk1`
  reaches it too) and as its one row in the rename modal.  A
  translation from AOS-S to AOS-S does not rename it; its row is
  then under *Other names in the config*.  A second `trunk` line for
  a LAG adds its ports to the first, and a second `interface` stanza
  for an interface goes on with the first (an address it states
  again is kept once).  Written from another vendor, a LAG takes the
  number its name ends in (`Port-channel10` is `trk10`) where nothing
  else in the config has it, and the lowest free number where it does
  or the name ends in none, so no LAG is put in another's trunk.  Two
  that come to one name (bonds `trk1` and `Trk1`, one name on AOS-S)
  are one trunk, and the job is `partial` and lists them.  Where the
  LAG has kept a name that is no trunk's (`uplink` mapped to itself),
  the VLAN lists and the `interface` stanza have it by that name: a
  `; review:` line and a warning of the job say so, and the job is
  `partial`; an entry from the LAG's name in the source to the
  `Trk<N>` it names moves them.  So it is for a LAG numbered above
  144, the most trunks we have a document of HPE's for (a 3810M).
  ⚠️ From 61 to 144 the number is written as it is and nothing is
  said, and not every model takes it: a 2930F has `trk1` to `trk60`.
  Check your switch's own limit, and give such a LAG a lower number in
  the port map.  With more than 144 LAGs each one past the last number
  is named in a `; review:` line, with its ports, which are in no
  trunk.  ⚠️ Up to 0.8.2 a LAG whose name has no digits was `trk1`
  even beside another `trk1`, and the ports of both were one trunk,
  and a `Port-channel200` was written `trk200` with nothing said:
  translate such a config again

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- SNMP v1/v2c/v3 — `snmpv3 user` + `snmpv3 group` mappings (a
  user's engine ID is not written: engine IDs are the device's own);
  trap-host with `trap-level` filtering.  Every
  `snmp-server community` is read: `unrestricted` writes, and
  `restricted` (the default) reads; `operator` and `manager` name
  the MIB view a community reads, which is not carried.  A trap
  host is read with the `community` its host line names, and
  written with the community its source sends it (the tree's first,
  where the source names none for it), one the device does not
  state included; with none, it is a `review:` line.  An address
  the source sends two communities is two host lines: HPE documents
  that a second community name for an address already in use makes
  two entries for the same management station (ArubaOS-Switch 16.05
  Management and Configuration Guide, "SNMP Trap Receivers"; up to
  ten receivers).  Up to 0.7.7
  such a host was written `community "public"`, with nothing to say
  so, and up to 0.8.2 every host was written with the tree's first
  community.
  A host sent SNMPv3 notifications as a user is three lines, each
  naming the next (HP ProCurve Management and Configuration Guide,
  "Configuring SNMPv3 notification"; Aruba 2530 Management and
  Configuration Guide, "Configuring SNMPv3 notifications (CLI)"): a
  `snmpv3 notify` entry whose tag selects the host, a `snmpv3
  targetaddress` naming the host's address, the tag and its
  parameters, and `snmpv3 params` naming the user, `sec-model ver3`,
  `message-processing ver3` and the level (`noauth`, `auth` or
  `priv`).  The parser reads a host from the three where a notify
  entry's tag is the one tag of the target address and the parameters
  it names are stated in that form (the guides print the syntax with
  `msg-processing`, a switch's printout `message-processing`; both
  are read), at an IPv4 address.  A notify entry of `type inform` is
  not read, and a row says so: an SNMPv3 inform is sent as a user of
  the receiver's engine, which the tree does not hold.  A host line
  that ends `inform` (the host acknowledges an inform and the switch
  sends it again until it does) is a host sent informs, and is
  written `snmp-server host <address> community "<community>"
  inform`; one that states `retries` or `timeout` after it is a row,
  since the tree holds neither.  The word after `community` is the
  community's name, whatever it spells: `community inform` is a host
  sent traps with the community `inform`.  Up to 0.8.2 both were read as a host
  sent traps.  A target
  address that no notify entry's tag selects, or whose parameters are
  not read, is counted in one row that names none of them, and a line
  in any other form is a row of its own.  Written for AOS-S, a host
  comes after the users, as one notify entry, `v3-traps`, and for
  each host a target address and parameters `v3-trap-<n>`, beside a
  user the output writes, at a level the user's protocols reach, at an
  IPv4 address; any other host is a `review:` line naming the host and
  the user, and the job is `partial`.  With SNMPv3 off the users are
  left out (below), and a host keeps its user's name: a target says
  that its user is not written.  Up to 0.8.2 each of the three lines
  was a row on reading, and a host from another platform was a
  `review:` line, so a host of an AOS-S config was in no output.
  A v3 user's protocols are written as the `snmpv3 user` syntax names
  them: `auth md5` or `auth sha` (SHA-1), and `priv des` or `priv
  aes` (AES-128) (AOS-S Management and Configuration Guide; the
  grammar the parser was written from, observed on 2930F and 3810M).
  The syntax names no SHA-2 and no AES-192, the guide says that 3-DES
  is not supported, and AES-256, listed for SNMPv3 from 16.10.0011,
  is given no keyword: a user of any of these is a `review:` line in
  place of the user and of its `snmpv3 group` line, and the job is
  `partial`.  Up to 0.8.2 each was written as the source named it
  (`auth sha256`, `priv aes256` and the like).
  The switch's SNMPv3 groups are its own four, `managerpriv`,
  `managerauth`, `operatorauth` and `operatornoauth`, and none can be
  added (AOS-S Management and Configuration Guide, "Group access
  levels").  A user's `snmpv3 group` line from AOS-S is written as it
  was.  A user from another platform is not bound by its group's
  name, which is the operator's and reads what that platform gives
  it; it is put in the group that gives what its source group
  grants, as near as the switch has one.  `managerpriv` and
  `managerauth` read every object and write every object but the
  three VACM tables (`vacmContextTable`, `vacmAccessTable`,
  `vacmViewTreeFamilyTable`); `operatorauth` and `operatornoauth`
  read every object but the security MIB, the TFTP mode, the USM user
  table, the community table and those three tables, and write the
  `samplingProbe` MIB (the same guide, the views listed after its
  table).  So a user whose group reads and writes every object is in
  the manager group of its level (`managerpriv` with privacy,
  `managerauth` without), with no line, since no group of the switch
  writes those tables.  A user whose group reads every object is in
  the operator group of its level under a `review:` line, since no
  group reads every object and writes nothing, and so is a user with
  no authentication, which only `operatornoauth` takes.  A user whose
  group grants it no access, or whose grant the source states in no
  form the tree carries, is in no group under a `review:` line naming
  the four: what the switch gives a user in no group is not in the
  guide.  The job is `partial` wherever a line is written.  Up to
  0.8.2 the source's group was written by its name, a group the
  switch does not have, and after it every user from another platform
  was in no group.  What AOS-S's own four groups grant is not read,
  since none reads or writes every object: a user from AOS-S is said
  on a target that declares a grant.
  The switch answers SNMPv3 only after `snmpv3 enable`, which the
  HP ProCurve Management and Configuration Guide ("Configuring
  SNMPv3") says enables the switch to receive SNMPv3 messages; `no
  snmpv3 enable` turns it off, and the later line is what the switch
  runs.  An SNMPv3 user of a config with no such line is one the
  switch holds and answers no one as, so it is left out and said in a
  `disabled: snmpv3 user` row, which names no user.  Written for
  AOS-S, `snmpv3 enable` comes once, ahead of the first user; with no
  user written, it is not written.  Typed at the CLI the command
  starts a dialog that configures initial users; in a config it is a
  line.  That the switch does not answer SNMPv3 without the line is
  read from the guide's sentence; the guide does not print the
  default.  Up to 0.8.2 the line was a row on reading and never
  written, so an AOS-S config's users came out onto AOS-S on a switch
  that did not answer them, in a job that said `completed`, and a
  user with SNMPv3 off was written for every other target as one in
  force.  Under `snmpv3 only` the switch rejects every message that is
  not SNMPv3, so its communities are left out, and a row counts them;
  under `snmpv3 restricted-access` such messages read only, so a
  community of write access is translated without it, and a row says so
  (HP ProCurve Management and Configuration Guide, software K.12.XX,
  chapter 14; no page of a later release was read).  Up to 0.8.2 both
  were a row, and the communities were written as they stand.  `ip
  authorized-managers` and `ipv6 authorized-managers` name the hosts
  that may manage the switch.  A line with no `access-method`, or with
  `all` or `snmp`, limits who may ask SNMPv1, v2c and v3 (HPE, Access
  Security Guide and IPv6 Configuration Guide of 16.10 and 16.11, as
  their text is indexed; the pages themselves were not read), so the
  communities, the SNMPv3 users and the hosts sent notifications as one
  of them are left out, and rows count them.  A line for `ssh`,
  `telnet`, `web` or `tftp` alone does nothing to SNMP.  The list
  itself is in no output, which its own row says: set one on the
  target.  Up to 0.8.2 the line was a row alone.  `no snmp-server
  enable` is a row that says what it may do to SNMP, and the communities
  and the users are translated: no page read says what it does.
- RADIUS — `radius-server host <ip> key <secret>`
- DHCP server pools: **read and written.**  The parser reads a
  `dhcp-server pool` where the server is enabled (`dhcp-server
  enable`; the server defaults to disabled): its network, every
  range (ranges that meet or overlap are one run, and the largest is
  the pool's range), its first default router, its DNS servers,
  domain and lease, on the
  `Vlan<N>` whose subnet is its network and whose stanza states
  `dhcp-server` (on no interface for a pool that serves relayed
  clients).  A pool of a server that is not enabled is left out and
  said (`disabled:`), and so is a pool the server discards
  (`incomplete:`); a second router, a static binding, an option and
  a setting of the server are rows of the sections not translated.
  ⚠️ Up to 0.8.2 a pool of several ranges was read as its first, and
  a row said the others.  Onto AOS-S a pool is written as the switch prints one:
  a `dhcp-server pool "pool-<N>"` stanza after the static routes, with
  `default-router`, `dns-server` (up to eight), `domain-name`, `lease
  DD:HH:MM` or `lease infinite` (none for the default of one day),
  `network <address> <mask>` and a `range` line for each run it hands
  out; `dhcp-server` in
  the stanza of the VLAN that serves it; and `dhcp-server enable`
  after the last pool.  A VLAN serves a pool where its stanza holds an
  address of the pool's network and stands for the pool's interface
  (`Vlan<N>`, the interface its address is taken from, or a name that
  encodes the VLAN's id, such as a Junos `irb.<N>`); a routed
  sub-interface or a VLAN interface is written as its VLAN, and its
  pools with it ([A sub-interface is the VLAN of its tag](#a-sub-interface-is-the-vlan-of-its-tag)).
  A pool on any other interface -- a routed port, a bridge, an
  OPNsense zone's port -- is written with a `; review:`
  line, and the switch serves it only to clients a DHCP relay
  forwards to it.  HPE: the switch discards a pool with no network
  and range, so such a pool is not written and a review line says so;
  a pool that states no range, or one end of one, is written the
  addresses it hands out less the output's own, in as many `range`
  lines as that takes.  No HPE page says what the switch makes of a
  range outside its pool's network or of two that share an address,
  so a run that states one end, is outside the network or shares an
  address with a range written before it is not written.  Onto a
  target that writes one run of a pool, the job is `partial` for the
  others.  A lease is written in whole minutes, and one
  longer than the 99 days of `DD` is not written.  Each review line
  is a warning of the job too
- Routed sub-interfaces and VLAN interfaces of other vendors, each
  written as the VLAN it stands for, by the tree's own VLAN id; see
  [A sub-interface is the VLAN of its tag](#a-sub-interface-is-the-vlan-of-its-tag)
- Local users — one manager and one operator account, in the AOS-S
  forms (`sha1`, `sha256`, `plaintext`), and as a source the
  `aaa authentication local-user` accounts beside them; see
  [Local users](#local-users-one-manager-and-one-operator)

Parse-tolerant (parsed but not currently rendered cross-vendor —
intra-AOS-S round-trip preserves them; cross-vendor render path is
future work):

- `dhcp-snooping` — `authorized-server` lists, VLAN scope, trust-port
- `web-management ssl`, `ip authorized-managers` management-plane
  ACLs

## L3 redundancy: VRRP (no anycast)

**New in v0.2.0** (Wave B — classic VRRP wire-up).

AOS-S nests VRRP groups inside the per-VLAN stanza — the VLAN IS the
SVI on AOS-S, so the redundancy group lives next to the VLAN's IP
address rather than on a separate routed interface.  Canonical
attaches the group to the synthesised `Vlan<N>` interface (see the
codec's `_svi_absorption.py` pattern).

### Grammar

```text
router vrrp
   ipv4 enable
   exit
vlan 100
   name "Mgmt"
   ip address 10.0.100.1/24
   vrrp vrid 10
      backup
      virtual-ip-address 10.0.100.254
      virtual-ip-address 10.0.100.253
      priority 110
      advertise-interval 3
      no preempt-mode
      enable
      exit
   exit
```

The forms are those of HPE's AOS-S 16.11 Multicast and Routing Guide:

- `owner` is the router whose own address the group backs up (priority
  255 in the tree); every other router is a `backup`, with a `priority`
  of 1 through 254 (100 where the group states none).
- `virtual-ip-address` is a line an address: "Additional IP addresses
  can be configured without disabling the VR".  A group is run only
  once it has one, so a group with none is not written, under a
  `; review:` line.
- `advertise-interval` is 1 through 40 seconds, 1 by default.
- `preempt-mode` is "Enabled by default": a group with no such line
  preempts, and `no preempt-mode` is written where the source turns it
  off.
- There is no VRRP authentication.  `show vrrp` counts as mismatched a
  packet whose authentication type is "not equal to 0 (zero, which is
  no authentication)", so a group whose source has a key is written
  without it, under a `; review:` line that shows no value, and the
  group's other routers have to run without one too.

⚠️ Up to 0.8.2 the codec wrote the first address of a group alone and
said AOS-S takes no other; wrote `preempt`, which is not a command, and
took a group with no such line for one that does not preempt; wrote a
key as `authentication mode plaintext-password`, which is not one
either; and wrote no interval, so a group whose other routers state one
of more than a second did not talk to them.  Translate again a config
onto AOS-S whose VRRP groups have a key, an interval or more than one
address, and one from AOS-S that has VRRP groups.

The last of `enable` and `disable` decides: a group
left `disable`d is not in force on the switch, so it is left out and a
left-out row of the job names it.  A group that states neither is
translated, and a row says that whether the switch runs such a group
is not established (no vendor page this project has read says what a
group with no `enable` does; the renderer writes `enable` for every
group).  Every other line of a group's body is named in a row of the
job by its command word, with no value, and is not translated.  ⚠️ Up
to 0.8.2 those lines were skipped with nothing said, and a `disable`d
group was translated as running.

The switch runs a group only where it enables VRRP for IPv4: HPE's
AOS-S 16.08 Multicast and Routing Guide does it with `router vrrp
ipv4 enable` before a VLAN's `vrrp vrid`, a 16.11 printout holds it as
the context `router vrrp` / `ipv4 enable` / `exit`, and `router vrrp`
alone does not run VRRP (a report from a 15.17 switch on HPE's
community).  Both forms are read; the last of `ipv4 enable` and `no
ipv4 enable` decides.  A group of a switch that does not enable it
backs up nothing, so it is left out, and a left-out row of the job
names it (`disabled: vlan <id> vrrp vrid <n>`).  Every other line of
the context (`nonstop`, `ipv6 enable`, `virtual-ip-ping`) is named in
a row by its words, and is not translated.  The renderer writes the
context, with `ipv4 enable`, ahead of the VLANs whenever it writes a
group.  ⚠️ Up to 0.8.2 the parser read none of the context, so a
group of a switch that runs no VRRP was translated as running onto
every target; and the renderer wrote `router vrrp` alone, so no
group of an AOS-S output ran.  Both in jobs that said `completed`.

Multiple `vrrp vrid` blocks in the same `vlan N` stanza produce
multiple `CanonicalVRRPGroup` records on the SVI.

### Known limitations

- **No anycast-gateway grammar.**  AOS-S is a campus L2/L3 codec
  with no equivalent of Arista VARP / Junos virtual-gateway-address /
  NX-OS fabric forwarding.  All anycast canonical paths
  are declared `unsupported` and parse-and-ignore.
- **No CARP, no HSRP.**  Only IETF VRRP.  A group of another
  protocol is not written, and a `; review:` line in the VLAN says
  so.
- **A group is written only in a VLAN.**  A group on an interface
  that is not a VLAN's (a routed port of another vendor) is not
  written, and a `; review:` line in the interface's stanza says so,
  which holds the job `partial`.  ⚠️ Up to 0.8.2 nothing in the
  output said so, and the job could say `completed`.  No tracked interface
  and no virtual MAC is written for a group.  The capability matrix
  declares all three `lossy` (severity `warn`), so the job says so.
- **What a group's stanza has no line for.**  No description, which is
  dropped, and no authentication (above).  An advertisement interval of
  more than 40 seconds is not written, and an IPv6 virtual address is
  not either (the renderer writes the IPv4 addresses of a `vrrp vrid`,
  not a `vrrp ipv6 vrid`): a `; review:` line in the VLAN says each.

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model design (`CanonicalVRRPGroup`); see
  `02-per-vendor-grammar.md` § "Aruba AOS-S" for the first design,
  whose single address a group and preemption off by default are not
  what HPE's guide says.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (no AOS-S participation; declared
  unsupported across all three anycast canonical paths).

## Local users: one manager and one operator

An AOS-S switch holds one manager account and one operator account.
`password manager user-name "<name>" <form> "<value>"` sets the
manager account and names it; a second `password manager` line is
taken without an error and re-points the same account, so the switch
keeps the last one.  And an operator password with no manager password
gives manager access.  Both are in HPE's Access Security Guide for
AOS-S 16.x ("Setting passwords and usernames").

As a target, Netcanon therefore writes at most two live lines:

- the **manager** account: the first user of privilege 15, in the
  source's order, whose secret AOS-S can take (`plaintext`, `sha1`,
  `sha256`, or an AOS-S source's own ciphertext, below) and is not
  empty;
- the **operator** account: the first such user of any other privilege,
  and only when a manager account is written;
- every other user as a `; password <role> user-name "<name>" --
  review: ...` comment that says why and what to do on the switch.
  Beside an account of the same role, the comment says the role is
  taken and never advises setting the password, which would replace
  the account written above it.  No comment holds a secret.

The job carries a warning for each user left out for a reason of
AOS-S's own: a second account of a role, an operator with no manager
beside it, an account with no password.  A secret AOS-S cannot take is
said in the output, as on every other target.  The capability matrix
declares `/local-users/user/privilege-level` lossy, so a job with
local users onto AOS-S has a `warn` validation.  To give a role to
another user, drop the first in the local-user rename map
(`local_user_rename_map`; the **Local users** pane of the rename
window).

A hashed account line needs settings the output does not write.  A
5412R refused `password manager user-name ... sha256 ...` ("Invalid
input: sha256") until `include-credentials` had been run, and Aruba
Central's template help says a template that sets a password must
carry `include-credentials`; for `sha1` the need is inferred.
`sha256` needs `password non-plaintext-sha256` as well, which the
16.11 guides document and a 2530 on 16.10 refuses; in that mode the
switch does not take a password in SHA-1 form.  `include-credentials`
keeps the switch's credentials in its config file, and a startup
config that holds it replaces the credentials the switch kept apart,
so Netcanon writes neither setting.  Where a live account line is
`sha1` or `sha256`, the output has one line above the accounts:

    ; review: a hashed password line (sha1) needs include-credentials
    on the switch, which keeps its credentials in its config file; not
    written -- set it on the switch before the account lines, or set
    the passwords there

(one line in the output), naming `password non-plaintext-sha256` too
where a line is `sha256`, and, where the lines are `sha1` and
`sha256` both, the account whose password is to be set by hand.  The
job has one warning that says the same.  A `plaintext` line has no
such line: the CLI takes it as typed.  Aruba Central's sentence is
about any password in a template, so a config loaded as a file may
need `include-credentials` for a `plaintext` line as well; what a
switch does with a password line in a file without it is not
described in the guides.

An account an AOS-S source prints as `encrypted-password` is
written back that way, onto AOS-S only:

    encrypted-password manager user-name "<name>" "<ciphertext>"

A switch prints its accounts in that form once `encrypt-credentials`
is on beside `include-credentials` (HPE's Access Security Guide for
the 2930F and 2930M, 16.05, "Encrypting credentials in the
configuration file", Tables 3 to 5).  The password is encrypted
under a key.  By default that key is fixed and, in HPE's words,
"common to all networking devices", so the line is as good as the
password to anyone who holds the config, and Netcanon handles it as
one: it is on its own account line and in no comment, warning or
row, and the sanitiser fakes it.  Otherwise the key is a pre-shared
one set with `encrypt-credentials pre-shared-key`, which no config
shows; HPE says the switch that loads the line must hold the same
key, or the password will not work.  Netcanon writes neither
setting, and the review line above the accounts names the key as
well as `include-credentials`:

    ; review: a hashed password line (encrypted) needs
    include-credentials on the switch, which keeps its credentials in
    its config file, and an encrypted one the key the source switch
    encrypted it under: HPE's default key, or the pre-shared key set
    there with encrypt-credentials, which no config shows (under
    another key the password is not the source's); not written --
    set it on the switch before the account lines, with the source
    switch's pre-shared key if it has one, or set the passwords there

(one line in the output).  No other platform reads the ciphertext:
there the account is a review comment and a job warning, as for any
secret the target cannot take, and neither holds it.

Not written: the further named accounts an AOS-S switch can hold,
`aaa authentication local-user`.  They are set from the CLI only,
need a group that exists and `aaa authorization commands local`, and
are not used while RADIUS or TACACS+ is the login method, so Netcanon
does not make them up.  An AOS-S source's local users are review
comments on an AOS-S target too.

As a source, the parser reads every account the switch prints:

- the last `password manager` line and the last `password operator`
  line, as the switch keeps them.  `user-name` may be left out (the
  account is then `manager` or `operator`), and a terminal can wrap
  the quoted hash onto the next line.  An earlier line of a role is
  a row of `dropped_tier3_sections`, which names no user and no
  value;
- the bare `password manager` / `password operator` marker a switch
  prints without `include-credentials`, as an account of the role's
  default name that holds no secret.  Every target writes it as a
  review comment in place of an account, and the job has a warning
  for it, so the password is set by hand;
- an `encrypted-password manager` / `encrypted-password operator`
  line, which a switch prints in place of `password` once
  `encrypt-credentials` is on, as that role's account, its password
  the switch's own ciphertext (`aoss_encrypted:` in the tree).
  `user-name` may be left out, as in HPE's own example, and the last
  line of a role is the one read, whichever of the two forms it is.
  The `encrypt-credentials` line is a row that names the setting;
- each `aaa authentication local-user "<name>" group "<group>"`
  account, with its password or without (wrapped or not), at the
  privilege level of the switch's own group `Level-0` to `Level-15`,
  and at 1 in any other group, which a row says: what such a group
  allows is in its `aaa authorization group` rules, which are not
  translated.  The last line of a user is the one read (names are
  case-sensitive), and a local-user line that sets no account (a
  password policy such as `min-pwd-length`) is a row.

In the tree the manager comes first, then the operator, then the
local users, whatever the order of the lines, so that onto AOS-S the
manager slot goes to the switch's manager and not to a local user of
`Level-15` printed above it.

Known limitations, still open:

- A bare marker is read under the role's default name.  A switch
  whose account was given another name prints the same bare marker
  without `include-credentials`, so that name is not in the text.
- A local user in a group other than `Level-0` to `Level-15` is read
  at privilege level 1, the safe side, and the groups `manager` and
  `operator` are such groups.  So is a user of `Level-0` to `Level-15`
  where the config has an `aaa authorization group` rule for that
  group.  That a rule takes rights from a group the switch ships is a
  reading: no page of HPE's was found that says what it does there.
  Re-check the rights of such a user on the target.
- A local user in a group from `Level-2` to `Level-14` is read at that
  level, and written on another platform with the rights below an
  administrator, whatever the number.  What a config allows such a
  group is not translated.

## A sub-interface is the VLAN of its tag

AOS-S routes on a VLAN: an address is a line of a `vlan <id>` stanza,
and a port is a member of a VLAN, tagged or untagged.  It has no form
for an interface that is one unit of a port.  Two kinds of interface
in another vendor's config stand for a VLAN, and each is written as
that VLAN, by the VLAN id the tree holds -- never by a number in the
interface's name:

- **A routed sub-interface**, an 802.1Q tag on one port (IOS-XE and
  IOS XR `encapsulation dot1Q <tag>`, Junos `unit <n> vlan-id <tag>`,
  a VyOS `vif`, a FortiOS, OPNsense or RouterOS VLAN interface on a
  port), is written as `vlan <tag>` with `tagged <port>`, its IPv4 and
  IPv6 addresses and its VRRP groups: on AOS-S, the frames with that
  tag on that port, routed with that address.  A port the output tags
  in a VLAN and lists untagged in none is taken out of VLAN 1 (`no
  untagged`), as every such port is.  One thing differs, and a warning
  of the job says it: a VLAN of AOS-S is the switch's, so a port
  tagged in the same VLAN later is in the same network, where a
  sub-interface is its port's alone.
- **A VLAN interface its parser links to its VLAN** (on RouterOS and
  OPNsense, among others) is written as the VLAN of that record.  On
  RouterOS a name is free text, and `vlan10` may carry VLAN 20; up to
  0.7.7 its address was written into VLAN 10, or nowhere.  It is the
  VLAN's whatever either is called on AOS-S: a VLAN that has a label
  (`comment=`, `set alias`, `<descr>`) is called by it, an entry of the
  port map can name the interface, and the job can drop the parent it
  rides on -- a bridge AOS-S has no name for, such as RouterOS's
  default `bridge`.  (⚠️ Up to 0.8.2 the address of an OPNsense device
  whose VLAN has a `<descr>`, of an interface whose label two VLANs
  have, and of one an entry named for no VLAN was left out under a
  review line.)

Either is renamed `Vlan<id>` in the whole tree before it is written,
so the VLAN's stanza takes the DHCP pools on it (`dhcp-server`) and
its VRRP groups, and a route out of it is written `vlan <id>`.  One in
a VRF is written without it, as every interface of a VRF is: AOS-S has
none.  A sub-interface's name and description are not written: its
VLAN is written with no `name` line, and the AOS-S parser reads the
VLAN's empty name back as the description of `Vlan<tag>`.

What AOS-S cannot be given so is left out, under a `; review:` line
where its stanza would be and a warning of the job, and no VLAN takes
its addresses: a sub-interface with two tags, one that takes its
port's untagged frames, one that is disabled, one of VLAN 1 (the
switch's default VLAN, which every port is in), one whose VLAN the
config also has as a network of its own (a VLAN with a port or an
address) or as another sub-interface (where the VLAN map gave the two
one id, give one of them another), one on no port AOS-S can tag
(a VLAN, a loopback, another unit, or a name with a space, a comma
or a quote in it: a port list is written without quotes, and a
FortiOS or RouterOS name is free text);
a VLAN interface that is disabled, or that more than one VLAN names;
and either where another interface already stands for its VLAN.  A
route out of one that is left out is not written either, and its own
review line says so.  From IOS XR, which has no VLAN stanza and whose
parser makes a VLAN of each tag, the VLAN of a sub-interface that is
left out is not written either, unless something written carries it:
up to 0.7.7 it was an empty `vlan <id>` stanza.

A unit of a port or a LAG that has no 802.1Q tag is not written
either.  Every OS10 sub-interface is one, since that parser reads
no tag, and so is a unit whose config states none.  The
port translator sends it after its port as `2.100` or `Trk1.100`.
Where it holds an address, a VRRP group, a description or an MTU, a
`; review:` line and a warning say so; one that holds none of them
loses nothing, and nothing is said.  Up to 0.7.7 it was written
`interface 2.100` with its address.  The warning holds the job
`partial`, as every record AOS-S leaves out does, with no devices
declared as well.  A unit of a name of no
AOS-S form (`ge-0/0/2.100`, where the port was not translated) is
written as every such name is, for a reviewer.

`/interfaces/interface/dot1q-vlan` is declared lossy at severity
`error`, so a job with a routed sub-interface is `partial`;
`dot1q-native` and `dot1q-inner-vlan` are unsupported.  Up to 0.7.7 a
sub-interface was written `interface <port>.<unit>`, a line AOS-S has
no form for, or -- where its name ended in its tag -- in a VLAN stanza
that did not tag its port.  Guarded by
`tests/unit/migration/codecs/aruba_aoss/test_an_interface_that_stands_for_a_vlan.py`,
which sends each form from each source through the plan path and reads
the output as text and with the AOS-S parser.

## A VLAN interface is its VLAN

The grammars that have an interface for a VLAN each name it their own
way: `interface Vlan31` on IOS-XE, NX-OS and EOS, `interface vlan 31`
on AOS-CX, `interface vlan31` on OS10.  Any of them, in any letter
case, typed a VLAN interface by its parser and with no 802.1Q tag and
no parent -- and never from RouterOS, FortiOS or OPNsense, whose
parsers link a VLAN interface to its VLAN (above) -- is written in the
stanza of its VLAN: its IPv4 and IPv6
addresses (a link-local one as `ipv6 address <address> link-local`:
AOS-S takes no prefix length on it, and a `; review:` line says one
that is not 64 bits), its VRRP groups, the DHCP pools on it
(`dhcp-server`) and a
route out of it (`vlan <id>`).  It is renamed `Vlan<id>` in the whole
tree first, as an interface that stands for a VLAN is (above), and
one whose VLAN the config does not declare is given a VLAN record
where it holds an address or a VRRP group.  Up to 0.7.7 the renderer
looked for `Vlan<id>` alone: an AOS-CX or OS10 VLAN interface lost its
IPv6 addresses, and an OS10 one its VRRP groups (its IPv4 address is
on its VLAN's record, where those parsers put it).

What AOS-S cannot be given so is left out under a `; review:` line
where its stanza would be and a warning of the job:

- **One that is shut down** and holds an address or a VRRP group, or
  takes its IPv4 address from DHCP.  An
  AOS-S VLAN cannot be disabled, and written, the address would be up
  on the switch -- as it was up to 0.7.7, from every grammar, since
  the parsers put the address on the VLAN, and a DHCP client up to
  0.9.0.  Its VLAN's stanza is still
  written, with its ports and without that address; a pool it served
  and a route out of it each have a review line of their own.  The
  review line holds the job `partial`, from every source codec (a test
  sends one from each).  An IOS XR `BVI` is not read as a VLAN
  interface: it is written under its own name with `disable`, and the
  job is held for the name.  One that holds
  nothing is written as its VLAN, and nothing more is said.  A Junos
  `irb.<id>` that is disabled is left out the same way: its parser
  keeps a disabled unit as an interface, and read by its name, its
  address went into its VLAN's stanza, up.
- **A second interface of one VLAN** (`Vlan30` and `vlan 30` in one
  tree): an AOS-S VLAN stanza is one interface's.  The one named
  `vlan<id>` with no space, in any letter case, is written, and
  otherwise the first.  One that cannot be renamed `Vlan<id>`, another
  interface having that name in some letter case, is left out the
  same way.

An interface whose name only begins `vlan` -- a FortiOS loopback
called `vlan-guest` or `VLAN30`, a RouterOS bridge called `vlanbr` --
is no VLAN's: its type says so, and on those platforms a name is free
text, so its shape vouches for nothing.  It is written as every name
AOS-S has no form for is, `interface <name>` with what it holds, for a
reviewer to see.  Up to 0.7.7 it was left out of the output with its
addresses, and nothing said so.  Guarded by
`tests/unit/migration/codecs/aruba_aoss/test_a_vlan_interface_of_its_grammar.py`,
which sends each form from each grammar through the plan path and
reads the output as text and with the AOS-S parser.

## A loopback is `interface loopback <N>`

HPE gives the command as `interface loopback <0-7>`, with a space (the
context's prompt is `lo-<N>`), and an address on a loopback is given
with no mask: "when you configure an IP address for a loopback
interface, you do not specify a network mask" (HP ProCurve Management
and Configuration Guide).  Each of loopbacks 0 to 7 takes up to 32
addresses; loopback 0, which always holds 127.0.0.1, takes addresses
of its own.  A switch prints such a stanza so:

    interface loopback 0
       ip address 10.0.0.9
       exit

- **Read.**  Up to 0.7.7 the parser took one word after `interface`,
  so it read nothing of that stanza: the loopback and its addresses
  were gone, with no row to say so, in jobs that said `completed`
  onto EOS, IOS-XE, NX-OS and AOS-S itself.  It is now `loopback<N>`
  in the tree, each address a host address (`/32`, an IPv6 one
  `/128`); an address written with a mask or a prefix is read as
  written.
- **Written.**  A loopback is written `interface loopback <N>`, its
  addresses with no mask.  An address the tree holds with a shorter
  prefix is written as the host address it is on the switch, under a
  `; review:` line that says what it was, and the job's warnings say
  it too.  Up to 0.7.7 it was written `interface loopback<N>`, the
  address with its prefix.
- **The number is kept.**  A source's `Loopback0` (IOS-XE, EOS, IOS
  XR), `loopback0` (NX-OS), `loopback 0` (AOS-CX) or Junos `lo0` is
  `loopback 0`.  Up to 0.7.7 it was written `loopback 1`, on a claim
  that loopback 0 is reserved, so `Loopback0` and `Loopback1` were one
  loopback, in a job that was `partial` for it.  A loopback numbered
  above 7 has no AOS-S name: the job is `partial` and lists it.
- **A loopback the source holds down** is refused with a review line
  where its stanza would be, and the job's warnings say it: no HPE
  guide read gives an AOS-S loopback a way to be down, and written, it
  would be up, its addresses with it.

Guarded by
`tests/unit/migration/codecs/aruba_aoss/test_a_loopback_is_read.py`,
which sends two loopbacks onto every public codec and reads each
output back with the target's own parser.

## Lossy paths

See per-codec `CapabilityMatrix.lossy` declarations in the codec
source — most fields parse + render cleanly within the documented
surface.

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  AOS-S has two accounts, `manager` and
  `operator`, and chooses between them by the privilege level (15 is
  `manager`) from any source; a role the source names is not carried.
  An account at a level from 2 to 14 is an `operator`, declared at
  `/local-users/user/privilege-level/from-2-to-14`.
- **An address on a port or a LAG** — AOS-S configures an address
  in a VLAN's context, on a loopback or on the OOBM port.  An
  address of a routed port or a routed LAG of another vendor is
  written as `routing` and `ip address` in the port's stanza, which
  no committed AOS-S capture has, and a `; review:` line ahead of
  them names it (`address 10.1.1.1/24: AOS-S holds an address in a
  VLAN, ...`); the job's warnings say the same, and the job is
  `partial`.  Move it to the stanza of a VLAN the port is untagged
  in.  ⚠️ Up to 0.8.2 nothing in the output said so, and the job
  could say `completed`.  The capability matrix declares the address
  paths supported, for the VLAN interfaces and loopbacks that hold
  one.
- **A management port that is shut down** — `oobm` is written with the
  port's addresses and is in service.  An older HP switch takes
  `disable` in the context; no guide or printout of an AOS-S switch read
  for this shows it, so it is not written, and a `; review:` line in the
  stanza asks you to shut the port on the switch if it is to stay so.
  The job is `partial`.  ⚠️ Up to 0.9.0 nothing said so.
- **`/interfaces/interface/config/vrf`** — AOS-S has no VRF.  A
  management port of another vendor that lands on `oobm` is written
  in the out-of-band context, which HPE documents as a management
  plane apart from the data plane, so the port stays apart as its
  management VRF kept it; any other interface is written without
  its VRF.
- **`/interfaces/interface/config/mtu`** — AOS-S sets the frame size
  of a VLAN (`jumbo`) or of the whole switch, not of a port: an
  interface's MTU is not written.
- **`/interfaces/interface/dhcp-client`** — AOS-S spells a DHCP
  client `ip address dhcp-bootp` in a VLAN (and in `oobm`, as a 2930M
  prints it).  The codec reads it in a VLAN (the VLAN's `Vlan<N>`
  interface is a DHCP client) and writes it in a VLAN and in `oobm`.
  AOS-S takes such an address in no other place, and a VLAN takes a
  static address or a client: a client on an interface that is not
  a VLAN's, or beside a static address, is not written, and a review
  line in the stanza says so, which holds the job.  Up to 0.8.2 the
  line was neither read nor written, and nothing said so.
- **`/interfaces/interface/dhcp-client-v6`** — a VLAN that takes its
  IPv6 address from the network (`ipv6 address dhcp full`, `ipv6 address
  autoconfig`) is read and written.  Beside a static address that is not
  link-local the client is not written, and a review line asks you to
  choose one; the same goes for a client on an interface that is not a
  VLAN's, which AOS-S has no place for.  `oobm` is written the DHCPv6
  client, as a 2930M prints it.  For `autoconfig` in `oobm`, on a
  loopback, and for an address made from the prefix another interface is
  given (OPNsense `track6`), a row names the interface.  Each holds the
  job `partial`.  A VLAN that states both forms is read as the DHCP client,
  and a row names the other.  The lines of an `oobm` context are not
  read.  (HPE's IPv6 configuration guides for AOS-S 16.08 to 16.11, read
  as search excerpts and not on the page; none of them shows a client
  beside a static global address.)  ⚠️ Up to 0.9.0 neither form was read
  or written, and nothing said so.  A port with no other address is said
  to stay in the default VLAN, as any routed port is.
- **`/interfaces/interface/config/type`** — AOS-S declares no
  interface type; it is taken from the name's shape (a bare number is
  a port, `Trk` a LAG, `Vlan` a VLAN interface, `loopback<N>` a
  loopback).
- **`/interfaces/interface/tunnel-type`** — AOS-S has no GRE or
  IP-in-IP tunnel grammar here: a tunnel of another vendor is written
  as `interface <name>` with its address, and no mode.  Its two ends
  are declared `unsupported`, so a job with one is `partial`.
- **`/interfaces/interface/address-beside-sub-interfaces`** — a port's
  own address is written on the port and its sub-interfaces as VLANs
  of the switch (below), so nothing is beside it.
- **`/lags/lag/mode`** — a LAG with LACP is written `trunk <ports>
  trk<N> lacp` whether its source was active or passive, so a passive
  bundle comes back active.
- **`/routing/static-route/description`** — a route is written with
  its destination, next hop and distance; its name or description is
  dropped.
- **`/routing/static-route/interface`** — a route out an interface
  AOS-S cannot name as a next hop is left out under a `; review:`
  line (see the static routes above).
- **`/vlans/vlan/description`** — a VLAN is written with its name and
  no description line.  Where its name is only the name of an
  interface of the config, or empty, its description is written as
  its name (an OPNsense `<descr>`, a RouterOS comment, a FortiOS
  alias); any other description is dropped.
- **SNMPv3** — `engine-id` is not written (above).  An `auth` or
  `priv` value is written only where it is a passphrase AOS-S can
  derive a key from, or came from AOS-S itself: a key localised to
  another agent is refused, with its user and its `snmpv3 group`
  line, a `review:` comment line in their place, and the job is
  `partial` -- re-key the user on the switch.  The protocols, the
  group, what the group grants and a host sent notifications as a
  user are described in the SNMP paragraphs above.
- **`/interfaces/interface/dot1q-vlan`** — a routed sub-interface is
  written as the VLAN of its tag, tagged on its port; its name and
  description are not, and a VLAN of AOS-S is the switch's, not the
  port's.  See [A sub-interface is the VLAN of its tag](#a-sub-interface-is-the-vlan-of-its-tag).

Each but `/interfaces/interface/dot1q-vlan` and
`/routing/static-route/interface` is severity `warn`: the job says so
and stays `completed`, unless a `review:` line it writes holds it.
Those two are severity `error`, so a job with a routed sub-interface
or a route out an interface AOS-S cannot name is `partial`.  A field
of a record AOS-S does not write (a VRF, a VXLAN VNI, a virtual
gateway's MAC) is declared `unsupported` with its record.

## What we don't do

[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Aruba-specific firewall** features (`access-list extended`
  beyond simple ACL parse-tolerance).  An ACL in use on a port or a
  VLAN makes the job `partial`, onto every target, and a row says
  where.  Up to 0.9.0 it did not
- **NAT**
- **IPsec VPN**
- **QoS** policies
- **Routing protocols** (OSPF / RIP / static routes parse, but
  protocol stanzas informational)
- **PoE policy detail** beyond per-port `power-over-ethernet enable`
- **The stack and the OOBM port** — the `stacking`, `vsf` and `oobm`
  stanzas, each listed among the sections not translated by its word
  alone (a member's lines carry its MAC address)

Declared `unsupported`, so a job onto AOS-S that holds one is
`partial` and lists it:

- **VRFs** (`/routing-instances/instance`, with its name,
  description, route distinguisher, route targets, L3 VNI and
  instance type) -- AOS-S has no VRF.  None is written; an
  interface in one is written without it (the OOBM port aside, see
  `config/vrf` above), and a route in one is left out under a `;
  review:` line.  A VRF that holds the port that lands on `oobm` and
  nothing else (no route, no other interface, no field but its name)
  is not listed: the switch keeps that port apart with no VRF.
- **VXLAN** (`/vxlan-vnis/vni` and every field of a VNI) and **EVPN
  Type-5 routes**.
- **An interface's IP or IPv6 MTU** (`config/ip-mtu`, `ipv6-mtu`, and
  either beside an MTU): AOS-S has no per-interface MTU of any kind,
  and its IP MTU is the switch's `jumbo ip-mtu`.
- **A tunnel's two ends** (see `tunnel-type` above).
- **A per-port voice VLAN**: AOS-S gives voice its VLAN through
  LLDP-MED device profiles, which the codec does not write.
- **Every virtual gateway and its MAC**, on an interface, a VLAN or
  the whole switch (see the VRRP section).
- **The routed sub-interface that takes its port's untagged frames,
  and the inner tag of a Q-in-Q one** (see [A sub-interface is the
  VLAN of its tag](#a-sub-interface-is-the-vlan-of-its-tag)).
- **An SNMP community the source answers only from the hosts or
  networks it lists** (a FortiOS community's hosts, a RouterOS
  community's `addresses`, a VyOS community's `network` and
  `client`), or from none: the renderer has no form for the list, so
  the community is left out rather than written open to every host.
- **The daylight-time rule, and a zone kept beside one** (see the
  management plane above).

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`aruba_central_5memberstack_rendered.cfg`** — rendered from
  Aruba Central's bulk-config 5-member-stack template (BSD-2-Clause
  upstream)
- **`hpe_community_2930f_wc1607_intervlan.cfg`** — 2930F on
  WC.16.07.0002 with 12 VLANs, inter-VLAN L3, `ip helper-address`
  on 10 VLANs (HPE Community forum-share)
- **`hpe_community_2920_wb1608_dhcp_snooping.cfg`** — 2920 on
  WB.16.08.0001 — different OS family (WB vs WC) and major version
  from the other captures.  `dhcp-snooping` with 13
  `authorized-server` entries, NTP iburst, ACLs.  It is the `capture`
  claim of the `2920` model family: a standalone J9729A, both bays
  empty, ports `1`-`48`
- **`hpe_community_2930f_wc1610_dhcp_server.cfg`** — 2930F on
  WC.16.10.0005 with `dhcp-server pool` grammar exercised across
  3 pools and 4 VLANs; each pool is read onto its VLAN
- **`user_contrib_2930m_wc1611.cfg`** — 2930M stack on WC.16.11.0025
  (most-current WC LTS), JL323A chassis + JL083A flexible-module
  uplinks, `stacking` stanza, `oobm` per-member IP, SNMPv3 engineid,
  `password manager sha1` hash, slot-port + slot-letter-port range
  expansion
- **`hpe_community_5406rzl2_kb1515.cfg`** — 5406Rzl2 (J9850A)
  modular-chassis on KB.15.15.0008 (first KB-branch and first
  modular-chassis fixture); `module A type j9534a` + `module B
  type j9537a` line-card declarations

Spans WB / WC / KB software branches and 2920 / 2930F / 2930M /
5400R hardware classes (the body above hedges "other generations
including 2530 / YA branch parse + render through the same
pipeline — they just aren't pinned by a fixture yet").

The kb1515 capture is committed with every line at column 0, its
indentation lost between the switch and the repository (a forum or
paste step, inferred).  The 5-member-stack render has five body lines at
column 0 (`ip address` in each VLAN stanza, `no
power-over-ethernet` in two `interface` stanzas): an earlier version
of the in-tree render script put them there, and the file is kept
as it is, as an input whose stanza bodies are partly flat.

## Where a stanza ends, and a port's VLAN lines

**A stanza ends where the switch ends a context, not where the
indentation stops.**  HPE describes the CLI by commands: a command
that enters a context (`vlan 10`, `interface 3`, `oobm`) moves into
it; `exit` -- "Return to the previous context" (Basic Operation
Guide 16.10) -- leaves it, and `end` goes to the Manager level, out of
every context; and HPE's examples go from one context straight into
another with a command that enters it (`vlan-10` to `int-3`, `ospf`
to `vlan-8`).  No HPE switch guide says that indentation plays a
part, either way.  So Netcanon ends a `vlan`, `interface` or `vrrp
vrid` stanza at its `exit` or an `end` (in any letter case: `EXIT` is
the same command; an `end` in a `vrrp vrid` block ends its VLAN's
stanza too), or at a line in column 0 that enters another context or
that the top of the config reads (`ip route ...`, `trunk ...`,
`hostname ...`).  Any other line in column 0 is the stanza's.  A
config pasted with its indentation lost -- a forum post, a page
copied out of a browser -- is read as the one it was: `vlan 2` /
`name "VLAN2"` / `untagged A1` / `exit`, every line at column 0, is
VLAN 2 with its name and its port.  **Release 0.7.7 and earlier**
ended the stanza at the first line in column 0 and skipped every
indented line after it: such a config was read as VLANs with nothing
in them -- the committed KB.15.15 capture as three empty VLANs and no
port -- in jobs that said `completed` onto most targets (AOS-S itself
among them), and no job said a line was not read.  If you migrated a
config whose stanza bodies were not indented with one of those
releases, translate it again.

What is not established, and what Netcanon does there:

- **A line of the top inside a stanza that lost its indentation**
  (`ip route ...` between two of a VLAN's lines) is read as the line
  it is, and ends the stanza: the VLAN's lines after it are read at
  the top, where none of them is a line of its own.  For a port
  context HPE says the global commands are run there ("plus the
  global configuration, Manager, and Operator commands"); whether the
  switch then stays in the context is not established, and for a
  VLAN context whether it takes a global command at all is not.
  HPE's examples and every committed capture a switch printed indent
  their body lines and close each stanza with `exit`, and so do not
  have this shape; whether any release prints otherwise is not
  established.
- **A config with the same white space in front of every line** (a
  mail's quote, a block of a document) is read with that white space
  taken off, its own indentation kept: the switch reads a command and
  not its column.  ⚠️ Up to 0.8.2 it was read as nothing, since a
  line of the top is read only from column 0.
- **An indented stanza header beside a line of the top in column 0 is
  no header**: ` vlan 10` after `hostname "sw"` is read as nothing.
- **Detection needs the indentation, or the banner.**  An AOS-S
  config whose `;` banner was cut off and whose indentation was lost
  is detected as no codec; choose AOS-S as the source by hand.  With
  its banner it is detected whatever its indentation.

**`oobm` is a stanza, and nothing in it is read.**  Its lines
configure the out-of-band management port, and several are lines the
top of the config reads otherwise: HPE configures the OOBM interface's
address "within the OOBM context" (Management and Configuration Guide
16.09), the global forms being `oobm ip address` and `oobm ip
default-gateway`.  The open context decides what such a line means,
so an `ip default-gateway` in an `oobm` stanza is never the switch's
default route -- with its indentation or without -- and `interface
enable` there makes no interface.  The stanza ends at its `exit` (a
stack member's `member N` block in it has its own first) or an `end`,
or at a line in column 0 that enters another context or that the top
of the config reads and is no word of the context (`hostname ...`,
`ip route ...`): an `oobm` with no `exit` keeps its gateway and loses
no line of the switch's after it.  The management port's settings are
not carried into the output (below), and the job lists the stanza
(`oobm`) among the sections it did not translate.

**A port's VLANs can be stated from the port's side.**  In an
`interface` stanza -- `tagged vlan 10,20`, `untagged vlan 5`, `no
tagged vlan 10`, `no untagged vlan 1` (HPE's examples print these in
`show running-config interface <port>`) -- and on one line at the
top, for a list of ports (`interface 1,6,7-10 tagged vlan 1,3,5-10`,
and its `no` form; HPE's syntax).  Netcanon reads each as the VLAN's
own line of the same meaning, where it stands in the text:
`interface 3` / `tagged vlan 20` is `vlan 20` / `tagged 3`.  The later
of two lines wins, whichever context it was typed in -- an inference:
HPE prints the one as the other, and says of the CLI, the menu and
the web interface that "the most recently configured version of a
parameter setting overrides any earlier settings for that parameter".
An `untagged vlan` line moves the port out of the VLAN it was untagged
in, as a later `vlan` stanza's `untagged` does.  HPE's own example
shows it for VLAN 1 (it prints `no untagged 1` under VLAN 1 for a port
made untagged in VLAN 10); for another VLAN it is an inference from
"A port can be an untagged member of only one port-based VLAN".
**Release 0.7.7 and earlier read none of these lines**, and a job
that had them said nothing.

- A port's line applies to a VLAN that a `vlan` stanza ABOVE it
  declares.  One that names another VLAN makes no VLAN: it is left
  out, and `dropped_tier3_sections` has a row for it --
  `interface 3 tagged vlan 30 (VLAN 30: declared by no vlan stanza
  above the line; not translated)`.  On the switch the one-line form
  is refused for a VLAN that does not exist ("If a VLAN or SVLAN does
  not exist, an error message displays"); what the switch does with
  the line in an `interface` stanza is not established.  A config
  that states memberships this way and declares its VLANs after its
  interfaces -- the order `show running-config` prints the two kinds
  of stanza in -- has every such line in that list: move the `vlan`
  stanzas above the `interface` stanzas, or state the memberships
  under `vlan N`.  The rows are bounded in number (lines that read
  alike share one, and past a limit one last row counts the rest),
  and a row quotes the first characters of its line and the first
  few ids it names, then counts the rest.
- A stanza for several ports -- `interface 1,3` or `interface 1-4`,
  HPE's `interface <port-list>` -- gives its VLAN lines to each port
  it names.  No interface is named after the list (release 0.7.7 and
  earlier made one called `1-4`, and read nothing of `interface 1,3`),
  and anything else the stanza sets (`disable`, `name ...`) is not
  translated; a row says so.
- A port a VLAN lists both tagged and untagged -- by the VLAN's
  lines, the port's, or one of each -- is translated in neither.  HPE
  gives a port one participation in each VLAN (tagged, untagged, no
  or forbid), and which of the two the switch keeps is not read.  A
  row names the VLAN and the first four ports and counts the rest,
  and the port keeps its record.  A membership a later `no` line takes
  out is not one of the two.  Release 0.8.2 and earlier kept both.
- `forbid vlan <list>` (and `forbid <ports>` under `vlan N`) is not
  read in either context: it makes no membership ("Prevents the port
  from joining the VLAN, even if GVRP is enabled on the switch"), and
  GVRP is not modelled.
- As a target, AOS-S output states every membership under `vlan N`,
  as a full `show running-config` does: no HPE example of the full
  configuration prints a port's VLAN line in an `interface` stanza.

## A banner is text

The parser reads a `banner motd` (not the `;` Configuration Editor
lines at the top, which detection reads) as text the switch shows,
not as lines of the config: each line of it is passed over by every
reader of the parse -- the Tier-3 rows, the check for a JSON or XML
paste, the release on the config-editor line and the deployment
detector (which had taken a banner line `module 1 type <part>` for the
chassis) included -- and nothing of it is translated.  Detection still
reads the text as it came.

- **The printed form.**  `show running-config` prints `banner motd`
  in column 0 and the banner's text as a double-quoted string that
  starts on that line, right after the quote, and runs across lines,
  the text's own line breaks printed as line breaks; the delimiter the
  operator typed is not printed (HPE's K.11.00 figure; a published
  R.11.121 printout).  A one-line banner is one line (`banner motd
  "Authorized use only."`).  `\'`, `\n` and `\t` are printed as typed
  in HPE's 16.06 and 16.10 listing; `\"` and `\\` are in its table of
  escapes, and are read the same way (inferred).  `banner exec` is read
  the same way, though no HPE page shows that type (inferred).  `banner
  motd` with nothing after it opens nothing, nor does `no banner motd`.
- **Where it ends**: at the first double quote that no backslash
  escapes -- on the line that opens it, at the end of a line of its
  text, or alone on a line.  A backslash takes the next character with
  it, and a backslash at the end of a line takes the line end, nothing
  of the next line.  The lines between are text, whatever they hold
  (`!`, `exit`, words of commands).  A printed line of the text may be
  a longer line wrapped at column 80; inside the quotes that is
  harmless.
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: aruba_aoss: line <n> ...`):
  - a banner with no end before the end of the text;
  - text after the quote that ends a printed banner.  The printer
    writes nothing there, so such text means a quote in the banner's
    text ended it early (how a switch prints a typed `"` is not
    established), or that the listing lost a line -- as one of HPE's own
    guides prints a `banner motd "good morning` whose next quote is in
    the line after it (inferred);
  - a line outside every banner, after a printed one, with an odd
    number of double quotes, counting none a backslash escapes (`is
    outside every banner, and holds an odd number of double quotes
    ...`): a text with a line that ends in a quote, or is one, ends
    there, and the quote the switch printed after the text is left on
    a later line.  Read as it stands, the lines between were
    configuration;
  - a line of a banner that ends in another character than a line feed
    -- a form feed, a vertical tab, a carriage return on its own (the
    switch ends a line at a line feed, so where it ends the banner is
    not where those lines say).

  A detection of the hardware then says the lines that state it could
  not be read.  Paste the whole of `show running-config`; if the
  banner's text holds a double quote, change the banner on the switch,
  or remove its lines from the paste.
- **Not seen (a known limitation)**: a text that holds a quote at the
  end of a line, and after it either a line that opens another banner
  (which takes the switch's quote for its own end) or a last line with
  an odd number of quotes (which the switch's quote makes even).
  Nothing is left with an odd number of quotes, and the lines between
  are read as configuration (measured: an account line there is an
  account on the target).
- **The typed form**, in a pasted script: `banner motd %`, the text,
  and `%` again -- any character but a quote.  It ends at the next
  occurrence of that character, anywhere (the line that opens it
  included), and what follows it on its line is discarded (HPE's
  typed example ends at `penalties!%`).

⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
banner line `password manager user-name ...` became an account with
privilege 15 on the target, its `vlan` and `ip route` lines became a
VLAN with an address and a route, and a line `module 1 type <part>`
the chassis the deployment detector proposed, in jobs that said
`completed`.  If you translated an AOS-S config with a banner of
several lines with 0.7.7 or earlier, translate it again, and look in
the old output for accounts, VLANs and routes the switch does not
have.

## A line nothing reads is a row

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`spanning-tree mode`, `ip routing`, `ip authorized-managers`, `ip
ssh`, `aaa port-access`, `dhcp-snooping vlan`, `router ospf`,
`device-profile name`), never a value; one row a kind, however many
lines it has.  That includes the forms of a command the parser reads
only in one form or only once: an SNMP host or a RADIUS server named
by an IPv6 address, an `snmpv3 user` line of a form the parser does
not read, a `vlan` line of a list, and a `password` line that sets no account
(`password minimum-length`).  A RADIUS server that is not read, and
any `tacacs-server host`, also makes the job `partial`: no output has
the server, and it says who can log in.  A `no logging`
line's row is those two words: what follows `logging` is a server.
A line that begins with a word AOS-S configurations are not seen to
begin with is counted in one row that shows none of its text; the
line the switch prints before the configuration (`Running
configuration:`) is no row.  The lines of a context the parser
reads nothing of (`stacking`, `vsf`, `device-profile`, `router
ospf`) are said by the row of its header, and so they are in a text
whose lines are all in column 0: there a context's lines are its
own up to its `exit`, an `end`, or a line in column 0 that the top
reads or that enters another context, as with a `vlan` stanza.
Until 2026-11-13 only the kinds a pattern named (access lists,
class and policy maps, route maps and the like, `stacking`, `vsf`,
`oobm`) had a row, and the rest were in no output and no row, in
jobs that said `completed`.  Not reached: an indented line of a
stanza the parser reads that the stanza's reader does not take has
no row; a banner's lines are text, and have no row.

## Common gotchas

- **A port of member 0 is written on member 1.**  AOS-S numbers stack
  and VSF members from 1 (a 2930M stack is members 1-10, a 2930F
  fabric 1-8), and a Junos `ge-0/0/2`, an IOS XR
  `GigabitEthernet0/0/0/2` or an IOS-XE router's `GigabitEthernet0/0/2`
  names its first member or slot 0.  With no devices declared, such a
  port is written `1/2`, as the first port of a member, `0`, is written
  `1`.  A port of member 0 beside the same port of member 1 then has
  one name, and the job is `partial` and lists the two.  `1/2` is a
  port of member 1 of a stack or a fabric.  A switch that is neither
  names its ports with no member (`2`), and the source name does not
  say which the target is.  ⚠️ Up to
  0.7.7 such a port was written `0/2`, a member AOS-S does not have, in
  a job that said `completed`.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui-64` in a `vlan` stanza: the config states
  a prefix, and the device makes the last 64 bits from its own hardware
  address, so no config has the address and another device would make
  another one. It is in no output. A row of the sections not translated
  names the interface and the prefix, and the job is `partial`: write
  an address on the target by hand. An ordinary address beside it is
  translated. (Form: HPE's IPv6 Configuration Guide for AOS-S 16.11,
  read as a search excerpt and not on the page.) ⚠️ Up to 0.9.0 nothing
  said it, in jobs that could say `completed`.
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
  that holds the job too: set that route by hand.  (`ipv6 enable`: HPE's
  IPv6 Configuration Guide for ArubaOS-Switch 16.10, read as a search
  excerpt and not on the page.)  ⚠️ Up to 0.9.0 none of the three was
  read, and nothing said so.
- **A word after an interface's address that is not known.**  `link-local` is read
  as it is.  Any
  other word (`anycast` on an `ipv6 address` line, say) can change what
  the address is: an IPv6 address with one is left out, an IPv4 address
  is translated, and the row that names the interface holds the job
  `partial`.  ⚠️ Up to 0.9.0 an address with such a word, IPv4 or
  IPv6, was in no output and no row, in jobs that could say
  `completed`.  Translate a config that has such a line again.
- **A port that borrows its address is named, not translated.**  A line
  `ip unnumbered <type> <number>`, or `ipv6 unnumbered`: the port is in
  the output without the address, a row names it and the interface it
  borrows from, and the job is `partial`.  (No page of HPE's was read
  for the form.)  ⚠️ Up to 0.9.0 the line was not read, and nothing said
  so.
- **A host's active-backup bond has no form on AOS-S.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  AOS-S has no such bond: the LAG is written as a static
  trunk (`trunk <ports> trk<N> trunk`) with a `; review:` line after
  it, and the job carries a warning.  Configure the ports it faces as
  a static aggregate too, or re-design the bond.
- **A RADIUS `encrypted-key` is carried to AOS-S only.**  With
  `encrypt-credentials` on, AOS-S prints a RADIUS key as
  `encrypted-key "<blob>"`, on a host line or on the global
  `radius-server` line (HPE's Access Security Guide documents both
  forms).  It is written back as it was onto AOS-S; onto
  any other target the server is written with no key, beside a review
  line: re-enter the secret there.  `key "<secret>"` migrates
  everywhere.  ⚠️ With 0.7.7 or earlier, the blob came out as the
  secret itself on every target, AOS-S included (`key "<blob>"`).
  Look for such a key in an old output.
- **A RADIUS key that holds a `"` is left out as a target**, with the
  server kept, beside a `review:` line that names the server and not
  the key: AOS-S writes the key between double quotes, with no escape
  for a quote (the next bullet).  ⚠️ Up to 0.8.2 such a key was
  written as it stood.
- **A credential that holds a `"` is left out as a target.**  AOS-S
  writes a password, an SNMP community, an SNMPv3 user and its keys
  and a VRRP password between double quotes, and HPE documents no
  escape for a quote there (only `banner motd` takes escape
  characters): a `"` would end the value and the rest of it would be
  read as CLI words.  Such a record is left out with a `review:` line
  that names it and not the value — a local user and an SNMPv3 user
  whole, a community alone (with the trap hosts sent it), a VRRP
  password alone.
  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **A `"` in a host name, VLAN name, description or the SNMP location
  or contact is written `'` as a target**, for the same reason, with a
  `review:` line for each place; up to 0.7.7 it was written behind a
  backslash, which no HPE page documents.  An NTP, DNS or syslog
  server, the domain or a route's gateway that holds white space or a
  `"` is left
  out and said, the route whole.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **`snmp-server contact "IT" location "1OG"` is two values.**  The
  switch prints the contact and the location on one line (a committed
  WB.16.08 capture does).  Up to 0.7.7 the parser read the contact as
  `IT" location "1OG` and no location, and wrote that onto every
  target; translate such a config again.
- **The routed interface of a VLAN has no name of its own on
  AOS-S.**  Its address is a line of the `vlan` stanza, by the VLAN's
  id.  So a new name for `Vlan<N>` in the rename modal (`users`)
  changes nothing: the job lists the entry in `unshown_entries` and is
  `partial`.  On a port or a loopback of the switch the address is
  there, and a warning says the VLAN has no interface; dropped, it is
  gone from the `vlan` stanza, and the VLAN stays (⚠️ up to 0.8.2 the
  output kept it there in both cases).  To give the VLAN another id,
  renumber it on the VLANs pane.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **AOS-S has no allowed list.**  A port carries the VLANs that name
  it (`tagged`, `untagged`), so there is no trunk that states none.
  As a target: a trunk of every VLAN from another vendor — a Cisco or
  Arista trunk that states no list, an AOS-CX `vlan trunk allowed
  all`, a Junos `vlan members all` — is tagged in each VLAN the
  output declares (AOS-S cannot say "and any VLAN made later", and
  nothing in the output marks that more was meant: tag the port in a
  VLAN you add afterwards), and a trunk of no VLAN is tagged in none.
  Release 0.7.7 and earlier
  tagged a Cisco trunk with no list, and an AOS-CX `all`, in nothing.
- **AOS-S has no port in no VLAN.**  A port that says `no switchport`
  on an EOS, NX-OS, OS10 or IOS-XE source and has no address is in no
  VLAN there, and so is a Junos port whose unit 0 has `family inet` or
  `inet6` and no address.  Here it stays in the default VLAN (VID 1), so its stanza
  says so in a `; review:` line, which holds the job `partial`.  A port
  that is shut has a plain comment line instead, and holds nothing: put
  it in its VLAN before you enable it.  ⚠️ Up to 0.8.2 nothing said it.
- **The VLAN a port is untagged in is on its allowed list on the
  target.**  AOS-S states a port's untagged VLAN apart from its
  tagged ones (`untagged 1` in one VLAN, `tagged 1` in others), and
  the port carries it.  Onto a platform that has an allowed list —
  IOS-XE, NX-OS, EOS, AOS-CX, Junos — such a port is a trunk whose
  native VLAN is ALSO on its allowed line (`switchport trunk native
  vlan 10` beside `switchport trunk allowed vlan 10,20,30`), as HPE's
  own side-by-side of the AOS-S and AOS-CX grammars writes it; onto
  OS10 it is `switchport access vlan 10` beside an allowed line of
  the tagged VLANs.  **Release 0.7.7 and earlier left the untagged
  VLAN off the allowed line** on the first five, in jobs that said
  `completed`: where the list decides what a trunk carries — on
  AOS-CX, by HPE's own page — that port passes no untagged traffic.
  Check the allowed list of every trunk with a native line migrated
  from AOS-S then, and add the native VLAN to it.  As a target: a
  trunk whose own list leaves its native VLAN out is written
  `untagged` in no VLAN (it was written `untagged` in that one), and
  a `; review:` line in that VLAN's stanza names the port and says
  so.  A port is in the default VLAN until a line takes it out of it
  -- HPE: "In the factory default configuration, all ports are
  assigned to the default VLAN (DEFAULT_VLAN; VID=1).", and "Any
  ports not specifically removed from the default VLAN remain in the
  DEFAULT_VLAN, regardless of other port assignments." -- so VLAN 1's
  stanza takes such a port out with `no untagged` where the output
  tags it in some VLAN (below), and the line says so: `; review: port
  5 -- native VLAN 10 is stated for this trunk and its allowed list
  leaves it out, so no untagged line is written for this port and it
  is taken out of the default VLAN -- check what this port is to
  carry untagged`.  Where no line takes it out -- a trunk that
  carries nothing, or one tagged in VLAN 1 -- the line for a port
  says what HPE says of one, and all it says: `; review: port 5 --
  native VLAN 10 is stated for this trunk and its allowed list
  leaves it out, so no untagged line is written for this port; in
  the factory default configuration an AOS-S port is in the default
  VLAN (VID 1), and it remains there until it is removed -- check
  what this port is to carry untagged`.  Neither of HPE's sentences
  says whether that membership is tagged or untagged, and the line
  does not either.  A LAG has its line under `Trk<n>`, and a member
  port that states the same lines under its own name.  For a
  `Trk<n>` name, and for a port the same output puts on a `trunk`
  line, the line gives HPE's sentences for a trunk group instead
  (2530, 2930F/M and 3810/5400R management guides: "Creating a new
  trunk automatically places the trunk in the DEFAULT_VLAN,
  regardless of whether the ports in the trunk were in another
  VLAN.", "You can configure a static trunk in the same way that you
  configure a port for membership in any VLAN.", and of the ports of
  a trunk, "configuration for all ports in a trunk is done at the
  trunk level"): `; review: port Trk1 -- native VLAN 10 is stated
  for this trunk and its allowed list leaves it out, so no untagged
  line is written for this port; a new AOS-S trunk group is placed in
  the default VLAN (VID 1), a static one is configured for VLAN
  membership as a port is, and the VLANs of a port that is in one are
  the group's -- check what this port is to carry untagged`.  The
  groups written are static (`trunk <ports> trk<n> lacp`; HPE's table
  has "TrkX (Static)" beside "DynX (Dynamic)"), so what HPE says of a
  dynamic LACP trunk -- that it "operates only in the default VLAN"
  -- does not bear on them.  Each line says what the text the trunk
  was read from states and no more: what the source switch did with
  that VLAN is each vendor's to say, and not every vendor says it.
  The VLAN in it is the output's: after a VLAN map, the new id.

  **A port or trunk group that carries no VLAN untagged is taken out
  of VLAN 1.**  VLAN 1's stanza is written `no untagged <names>` for
  every name the output tags in some VLAN, lists untagged in none,
  and names on no line of VLAN 1 -- after the `name` line and before
  `untagged` and `tagged`, the order of HPE's examples from 15.14 on
  (`name`, `no untagged`, `untagged`, `ip address`).  A trunk group is named
  `Trk<n>`, as the other lines name it.  A tree with no VLAN 1 record
  (a source that declares none) is written a `vlan 1` stanza for it,
  first among the VLANs and with no `name` line, and a trunk that
  carries VLAN 1 tagged -- a Junos trunk of `vlan members all` -- is
  written `tagged` there.  Such a port is a Junos trunk with no
  `native-vlan-id`, a Cisco or Arista trunk that states no native
  VLAN and whose list leaves VLAN 1 out, an OS10 trunk with no access
  VLAN, an AOS-CX trunk of `vlan trunk native <N> tag`, and a trunk
  whose native VLAN its list leaves out.  Release 0.7.7 and earlier
  wrote no such line, and such a port stayed in VLAN 1, in jobs that
  said nothing.  The AOS-S parser reads the line, above the lists,
  as removing nothing: on lists that share no name that is the tree
  the output was written from.  A trunk that carries nothing -- on no
  VLAN line at all -- has no AOS-S form (HPE: "a port must always be
  a tagged or untagged member of at least one port-based VLAN."), and
  stays in VLAN 1.  Its stanza says so, `; review: this trunk carries
  no VLAN, and AOS-S has no form for that: the port remains in the
  default VLAN (VID 1) -- put it in the VLAN it is to be in, or
  disable it`, and the job is `partial`; so it is for a trunk whose
  every VLAN the VLAN pane's map drops.  A trunk group says it once,
  for its ports as well.  Release 0.8.2 and earlier said nothing of
  it.  That a Junos trunk with no `vlan members` carries nothing is
  read from Juniper's sentence for the statement ("For trunk
  interfaces, configure the VLANs that can carry traffic"); no page
  read here says it outright.  (A Cisco, Arista or AOS-CX trunk that states no
  native VLAN and has VLAN 1 on its list carries VLAN 1 untagged by
  its platform's default, and is written `untagged` in VLAN 1.
  Release 0.7.7 and earlier wrote it `tagged` there: check such
  ports migrated then.  And where the VLAN pane's map merges such a
  trunk's untagged VLAN with a VLAN it carries tagged -- VLAN 10
  given the id 1, say -- the merged VLAN's stanza lists the port
  on its `untagged` AND its `tagged` line, in a job that says only
  that port lists were merged: take the port off the one that is
  not meant.)  For a trunk of nothing, decide what the port is to
  carry, look at what the switch has it in, and write its lines.
  The VLAN pane's map keeps to the same reading: where it would
  bring a native VLAN that the list leaves out INTO the list, the
  native VLAN is cleared if the map has merged it with a VLAN of the
  config that the list names, and the new id is taken out of the
  list -- the review line then standing under that id -- if the
  list only covered that number with a range; the job says which
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's
  allowed list is not what I wrote").  The vendors' own sentences are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
- **A port with no `interface` stanza is a port all the same.**  An
  AOS-S switch prints an `interface` stanza only for a port with a
  setting of its own — a name, `disable`, an address.  Every other
  port is in the config through the `untagged` / `tagged` lists of
  its VLANs, or as a member on a `trunk` line; a switch's own config
  can have no `interface` stanza at all.  Netcanon reads each such
  port as a port: enabled, with the VLANs the lists give it and the
  LAG its `trunk` line gives it.  Onto another vendor it is written
  with its own stanza — `switchport access vlan`, `vlan trunk
  allowed`, `channel-group` — like a port that had one.

  **Release 0.7.7 and earlier wrote no line for such a port** on a
  target that writes a port from the port's own stanza: onto NX-OS,
  AOS-CX, OS10 and IOS-XR the output had none of those ports, and so
  none of their VLANs, in a job that could say `completed`; a `trunk`
  member with no stanza was no member of its LAG on those four and
  on EOS, IOS-XE CLI and Junos.  If you
  migrated an AOS-S switch with one of those releases, compare the
  output with the source's `vlan` and `trunk` lines port by port.

  As a target, AOS-S output follows the device: a port that has
  nothing to say in a stanza of its own — enabled, no name, no
  address — and that a VLAN's list or a `trunk` line names gets no
  `interface` stanza.  A port that is disabled, named or addressed
  has one, and so has a port no other line names.  So has a port
  under a name the switch does not use (`Ethernet1`), and a port
  whose line would not read back as it was written: Netcanon reads
  each `trunk` line and VLAN list back as it writes it, and a
  `trunk` line with a member whose name has a space in it, or a
  list that would write `01` as `1`, leaves its ports their
  stanzas.  The output is a
  whole configuration: read into a switch that already has one, a
  port left out here keeps whatever that switch had for it.
- **A port range is not checked against the switch's ports.**
  `tagged 1-1001` is 1,001 ports to everything downstream, and
  `tagged 1-2000` is 2,000.  What a range names is counted before it
  is made (`memberships`); the DIFFERENT ports that ranges name, and
  the ports that only a VLAN's or a LAG's list names, are held to the
  server's config size limit (`ports`), and the job says `refused:`
  with the range that passed it: under `small` a range of more than
  2,048 ports is refused, and under `standard` one of more than
  8,192.  Each of those ports is
  then an interface, and counts toward `interfaces` with the ports
  that have a stanza.  An AOS-S OUTPUT is held to the same count of
  the ports its ranges name, where it is written.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § H.  ⚠️ Up to
  0.7.7 a range of more than 1,025 ports was read as its two end
  ports, in a job that said nothing of it: a translation made from
  such a text has the VLAN or the LAG on those two ports only.
- **`include-credentials` mode** affects how credentials appear in
  running-config.  Without it a switch prints a bare `password
  manager` marker, which the parser reads as an account that holds
  no secret.  With `encrypt-credentials` on as well, it prints
  `encrypted-password` lines, which only AOS-S takes back; see
  [Local users](#local-users-one-manager-and-one-operator).
- **Banner format + positional port lists** — the codec correctly
  parses the AOS-S banner / "Configuration Editor" prelude and the
  position-sensitive port-list forms (`untagged 1,3,5-10` etc.).
- **Stacking-aware port IDs** — 2930M stacks use `1/1-1/47`,
  `1/A1-1/A4` forms which expand correctly in cross-vendor port
  rename.

  ⚠️ **Uplink-module ports fuse onto access ports on most targets.**
  `1/A1` is a port on uplink module **A**; `1/1` is access port 1.
  They are physically different ports, and Netcanon's parser keeps
  them apart.  But no other vendor models a letter-slot module, so
  every target that formats a `stack/port` pair renders both as one
  name — `ge-1/0/1` on Junos, `Ethernet1/0/1` on NX-OS, `port1` on
  FortiGate, and so on for most targets.  The two ports end on one
  name: a target that writes a stanza for each port writes two under
  it, each with its own port's VLANs, and a device reads one port.

  Since #482 this is **reported** in the job's warnings; before that
  it was silent, and silent specifically on the captures most likely
  to hit it (an AOS-S config with no `interface` stanzas names its
  ports only inside the VLAN lists, which the old collision check
  never looked at).  Netcanon does not repair it automatically —
  there is no correct target port to invent.  Supply an explicit
  `port_rename_map` entry per uplink port, e.g.
  `{"1/A1": "xe-1/1/1"}`, to place them somewhere distinct.  Until
  you do, a job with no devices declared is `partial`, not
  `completed`, and lists each shared name with its two ports in
  `fused_ports` (see [CAPABILITIES.md](../CAPABILITIES.md) section
  D1); declaring both devices pairs each uplink with an uplink.
- **A VLAN's address onto another vendor** — AOS-S writes a VLAN's
  address in the `vlan` stanza, and the codec carries it on an
  interface it names `Vlan<id>` (as it does a VLAN's VRRP group or
  DHCP client, and a route or a relay out of the VLAN).  The port
  translator reads that name as the VLAN's interface and writes
  each target's own name for it: `interface Vlan10` on EOS, IOS-XE
  and NX-OS, `interface vlan 10` on AOS-CX, `vlan10` on OS10,
  `irb.10` on Junos, `vlan0.10` on OPNsense.  IOS-XR and VyOS have
  no name for a VLAN's interface: there the interface is dropped,
  and the job is `partial` and lists it in `unresolved_ports` until
  an entry of the port map gives it a name, or `null`.  Up to 0.8.2
  the translator did not read the
  name, and wrote it as it stands onto every target (`set
  interfaces Vlan10 ...` on Junos), with the job held for it
  everywhere but on EOS, IOS-XE and NX-OS.  See
  [CAPABILITIES.md](../CAPABILITIES.md) section D1.
- **Moving between AOS-S models** — an AOS-S port's name depends on
  the model, its uplink module and whether stacking or VSF is on, and
  a same-vendor translation does not rename ports by itself.  Declare
  both switches — in the Interface rename modal (*Source device* and
  *Target device* on the Ports pane) or on the API — and the ports
  are paired by position: a standalone 2930F's `49`-`52` become a
  stacked 2930M's `1/A1`-`1/A4`.  A VSF fabric or a stack of several
  switches can be declared on either side, or on both: its members
  pair in the order you list them, not by member number (see
  [`CAPABILITIES.md`](../CAPABILITIES.md) section G).  The `vsf` or
  `stacking` stanza itself — which switches the stack is made of,
  their priorities, the ports a fabric uses as its links — and the
  `oobm` block, per-member addresses included, are not carried into
  the output; set the target stack up as its own.  The job lists
  each stanza by its word (`stacking`, `vsf`, `oobm`) among the
  sections it did not translate, and the plan's `caveats` say so
  where the 2930F fabric or 2930M stack is declared from a model
  family.  The source switch is read from the config: an AOS-S
  config states its part number, the modules it is provisioned for
  and whether it is stacked.  The modal fills the source device in
  from those lines and shows them
  (`POST /api/v1/migration/detect-deployment` on the API).
  A stack's banner names no model, so a stack config pasted without
  its `stacking` or `vsf` stanza states no device; and a proposal
  lists a stack's members lowest number first.
  The 2530, 2540, 2920, 2930F and 2930M series are modelled; a 3810M
  can be declared through its target profile; a switch with neither
  cannot be declared yet.  A 2920's port names are graded `inferred`
  -- no HPE document that prints them was read -- except a standalone
  J9729A with both bays empty, which the committed 2920 config proves;
  its bays are `A` and `B`, each empty or holding a J9731A (two SFP+)
  or a J9732A (two 10GBASE-T), and a 2920 stack holds at most four.
  A 2530 or a 2540 has no bay and is modelled standalone only: the
  2530's network "virtual stacking" is a management feature, not a
  stack that renames ports.  The 2530 numbering is from HPE's
  installation guides (its 10/100 models have 2 gigabit RJ-45 and 2
  SFP ports after their access ports; the 8-port ones two
  dual-personality ports, 9 and 10), except the JL070A's, which the
  guide gives only by its siblings and which is graded `inferred`.  A
  2540's names are graded `inferred`: HPE prints its SFP+ port numbers
  (25-28, or 49-52) only on the faceplate drawings of its installation
  guide, and one public JL354A configuration agrees with them.
  Only the port names are translated: a config that removes
  ports from VLAN 1 with `no untagged` gets that line back for the
  ports the output tags in some VLAN and lists untagged in none; a
  port it lists untagged in another VLAN gets none, and leaves VLAN 1
  by that line (HPE: "You can remove all ports from the default VLAN
  by placing them in another port-based VLAN").  A port the source
  removes and puts in no other VLAN gets no line, and stays in VLAN 1
  on a factory-default target — check VLAN 1 on the result.
  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **Hash portability** — `sha1` hashes don't translate to all
  targets cleanly; review-comment surfaces in the rendered output
  when targeting incompatible vendors.
- **Backup-side**: definition YAML lives at
  [`../../netcanon/definitions/library/aruba/aos-s/16.x.yaml`](../../netcanon/definitions/library/aruba/aos-s/16.x.yaml).

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md)
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md)
