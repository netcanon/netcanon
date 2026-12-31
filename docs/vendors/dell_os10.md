# Dell SmartFabric OS10 — What works for me?

If you operate Dell EMC PowerSwitch hardware running **SmartFabric
OS10** — the S-series leaf / ToR and Z-series spine class — and want to
know what Netcanon does for you, this is the page.

## TL;DR

- **`dell_os10`** — `show running-configuration` text **bidirectional**
  (parse AND render).  **Certification: best_effort.**

OS10 is Dell's modern Debian-based NOS.  It is **not** the older
Force10 **OS9 / FTOS** grammar (`interface TenGigabitEthernet 0/1`,
`ManagementEthernet`, VLAN-centric `tagged` / `untagged`) — that is a
different language, and this codec **refuses** it outright rather than
mis-parse it into a plausible-looking wrong answer.

> **Corrected 2026-09-23 (#482).**  This paragraph used to promise that
> "auto-detection returns no candidate" for an OS9 paste.  That was a
> whole-product claim, and it was **false**: the OS10 codec did refuse,
> but `cisco_iosxe_cli` then claimed the file at confidence **95**
> ("IOS-specific banner sequence detected"), because Force10 emits
> `service timestamps` and one such banner was enough.  Measured on four
> real S4810 captures, it parsed them into 90 interfaces collapsed onto
> 5 distinct names, 0 VLANs and 0 IP addresses.  The deferral now lives
> in `cisco_iosxe_cli.probe()`, so the claim above is true again — but
> if you migrated an OS9 config before this, re-check what source codec
> was used.

> **Why `best_effort` and not `certified`?**  Real captures are
> committed for this codec, and every one parses and round-trips
> canonical-stable, which meets the codified bar.  But none of them
> states its OS10 release, while every other certified codec names the
> releases behind its claim, so the tier is held until a licence-clean
> capture with its `! Version` banner intact lands.  See
> [Real-world fixtures](#real-world-fixtures-weve-validated-against).

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- `hostname`
- Interfaces — name, description, admin state, MTU, IPv4 + IPv6
  addresses (CIDR, a link-local one with `link-local` after it), `ip
  vrf forwarding` binding
- L2 switchport — access / trunk mode, access VLAN, trunk allowed-VLAN
  list, trunk **native** VLAN, `channel-group` membership
- VLANs — ID, name, tagged / untagged port lists
- The VRF `default` is the global table: a port (`ip vrf forwarding
  default`) or a route (`ip route vrf default …`) of it is in no VRF in
  the output, and the `ip vrf default` line OS10 prints declares
  nothing.  ⚠️ Up to 0.9.0 it was read as a VRF of its own
- Static routes — including per-VRF (`ip route vrf <name> …`).  A
  route out of `interface null 0` (Dell's null interface) is the
  route that discards, read and written in that form at its
  distance, and onto each other target in its own form (`Null0` on
  IOS-XE, NX-OS, EOS and IOS XR, `blackhole` on AOS-S, VyOS and
  RouterOS, `nullroute` on AOS-CX, `set blackhole enable` on
  FortiOS, `discard` on Junos).  ⚠️ Up to 0.8.2 a route to `Null0`
  from another vendor was written `ip route <destination> Null0`, a
  form no OS10 guide gives, in a job that said `completed`.  A route
  out of an interface is written as Dell types it (OS10 User Guide,
  "Configure static routing"): the address if there is one, then
  `interface` and the interface's type and number apart
  (`<address> interface vlan 12`), then the distance.  It is read in
  that form, joined (`interface vlan12`) and in the form this codec
  wrote up to 0.8.2 (`vlan12 <address>`, no keyword); a next hop the
  parser does not read is left out and counted in a row.  ⚠️ Up to
  0.8.2 the parser kept the keyword in the interface's name and took
  the type's number for the distance (`interface vlan 12` was a route
  out of `interface vlan` at distance 12).  Dell's examples route out
  of VLAN and Ethernet interfaces; a route out of a loopback is
  written the same way, and whether OS10 takes it is not established.
- VRFs — name (`ip vrf <name>`)
- The management plane, in its bare forms: `ip domain-name <name>`,
  `ip name-server <ip> [<ip> …]`, `ntp server <host>` and `logging
  server <host>`, a host being a host name or an address (Dell's
  User Guide gives these forms -- `{hostname | ipv4-address |
  ipv6-address}` for the last two -- and the committed captures
  print no other).  Written after the static routes, one server a
  line.  A value the form does not take is not written -- a name
  server that is not an address, an NTP or syslog server that is
  neither an address nor a host name, a domain not shaped as a
  domain name -- nor are the resolvers after the third (the guide's
  `ip name-server` takes "up to three"): the output says so in a
  `! review:` line that names the kind and not the value.  Until
  2026-11-12 none of the four was read or written.
- The time zone, `clock timezone`, in the two forms of Dell's User
  Guide (10.5.0): `standard-timezone <name>`, a name of the tz
  database, and `<label> <hours> <minutes>`, an offset from UTC (the
  guide's example, `IST 5 30`, is east of UTC).  OS10 has no
  summer-time command, and keeps summer time only for a named zone,
  so an offset is read as the database's fixed zone of that offset
  where there is one -- whole hours from -12 to +14: `clock timezone
  EST -5 0` is `Etc/GMT+5`, five hours behind UTC -- and its label is
  not carried.  An offset with minutes (`IST 5 30`) or past those
  hours, and any other form, is a row that names the command and not
  the value, and the tree holds no zone.  Written after the hostname:
  UTC and a fixed offset in the offset form, under a label of `UTC`
  and the offset (`clock timezone UTC-5 -5 0`), any other name with
  `standard-timezone`, as it stands.  Not established: whether OS10
  takes a sign and digits in the label, whether it takes every name of
  the database, and how a running configuration prints the
  `standard-timezone` form.  Until 2026-12-06 the line was a row and
  nothing more, and a zone from another platform was in no OS10
  output.

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- LAGs (`interface port-channel N`, reconciled with cross-vendor names
  like `Port-channel<N>` / `ae<N>` / `lag N`)
- SNMP v2c (communities / location / contact / trap host) and v3 USM
  users.  A community is `ro` or `rw`, as OS10 requires; a line
  that states neither, or names an ACL, is left out, with a row.
  A trap host is read with the community its host line names, and
  written with the community its source sends it (the tree's first,
  where the source names none for it), one the device does not
  state included; with none, it is a `review:` line.  An address
  the source sends two communities is two host lines, the second
  under a `review:` line that asks for a check on the device: no
  OS10 page found says whether a second host line for one address
  adds a receiver or replaces the first (Dell's OS9 guides say a
  later line replaces the earlier, which is another OS).  The line
  does not hold the job.  A host line that names a VRF (`vrf
  <name>`) or a UDP port other than 162 (`udp-port <n>`) is not
  read, and a row says so: the tree holds no host's VRF or port,
  and every output writes a host in the global table, to port 162;
  up to 0.8.2 such a line was read as a host there.  A host sent
  v1/v2c informs (`informs`, which the host acknowledges and the
  switch sends again until it does) is read as one, and written
  `snmp-server host <address> informs version 2c <community>` (a
  trap host `traps version 2c`); an `informs version 3` line is a
  row, since an SNMPv3 inform is sent as a user of the receiver's
  engine, which the tree does not hold.  Up to 0.8.2 an informs line
  was read as a trap host.  Up to 0.8.2
  every host was written with the tree's first community.  Up to 0.7.7 such a host was
  written `public` under a review line, and a `traps version 3 ...
  <user>` host was read as a v2c host -- from OS10 to OS10 it came
  back as `traps version 2c public`; from 0.8.0 to 0.8.2 it was a
  row.  It is now read as a host sent SNMPv3 notifications as its
  user, at its level, and written `traps version 3 <level> <user>`
  only beside a user of that name in the output: a host whose user
  is absent, or refused with its keys (a localised key from another
  device always is), is a `review:` line, and the job is
  `partial`.
  A v3 user whose group reads, writes or is sent a view that is not
  every object (a view defined only by `iso` or `1`, or by `1.0`,
  `1.1`, `1.2` and `1.3` together, included) or a
  view the config does not define, or whose own line names an ACL
  (`access <acl>`, which up to 0.8.2 was dropped), is left out with
  every host sent notifications as it, and a row counts them and names
  neither: the tree holds a user's group by its name only, and written
  without its restriction the user would read more objects, or be in a
  group the output does not declare.  Up to 0.8.2 such a user was
  written onto every target that writes one, in jobs that said
  `completed`.  A user whose group names no view, or whose group the
  config does not state, is kept.
  What a kept user's group grants it -- read access to every object,
  or read and write access to it, from the entry of the group the user
  meets -- is held, and an output declares the group with it
  (`snmp-server view all-objects 1.0 included` and the same for `1.1`,
  `1.2` and `1.3`, which are together all there is under `iso`;
  `snmp-server group <g> 3 <level> read all-objects`, with `write
  all-objects` where it writes).  Dell's guide has a view's subtree as
  a number in dotted form (`snmp-server view readview 1.3.6.5
  excluded`) and shows no name there, so the view is not written as
  `iso`.  A user that meets no entry of its group (a group the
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
  The committed inputs that have a v3 user give its group the
  internet subtree (`1.3.6.1`), which leaves out the IEEE MIBs, and
  the user and the host sent as it are left out.
- Local users — name, role, `priv-lvl`, hashed password.  As a
  target, OS10 takes a password as typed or an MD5, SHA-256 or SHA-512
  crypt, written without a Cisco type number in front of it. A Cisco
  type 5 or type 10 secret is read by the crypt id of its payload, so an
  IOS-XE, NX-OS or IOS XR account that holds such a crypt is written (up
  to 0.8.2 it was left out with a review line); an EOS `secret 5` is
  still left out. The job warns of each account the output carries an
  MD5 crypt for, a weak hash
- **VRRP** — group ID, priority, preempt, advertise interval, virtual
  addresses

## L3 redundancy: real VRRP

OS10 runs **real VRRP**, not a vendor FHRP dialect:

```text
interface vlan461
 ip address 192.168.46.3/26
 !
 vrrp-group 46
  priority 110
  preempt
  virtual-address 192.168.46.1
```

This matters in both directions:

- **OS10 as target.** A source carrying HSRP (Cisco) or CARP (OPNsense)
  is re-expressed as VRRP.  The operator's redundancy *intent* for the
  virtual IP survives, but **the wire protocol changes** — so
  `/interfaces/interface/vrrp-groups/group/mode` is declared `lossy`
  rather than quietly reported as a faithful translation.  Each such
  group has a `! review:` line in it that says so, which holds the
  job `partial` (⚠️ up to 0.8.2 nothing said it).  Same-vendor
  VRRP round-trips losslessly.
- **IPv6 virtual addresses.**  OS10 states them in a separate
  `vrrp-ipv6-group`, which the renderer does not write: a group's IPv6
  virtual addresses are not written, and a `! review:` line in the
  group says so, which holds the job `partial`.  ⚠️ Up to 0.8.2
  nothing said so.
- **OS10 as source.** `priority`, `preempt`, `advertise-interval` and
  the virtual addresses are read, and reach any target that models
  VRRP.  An interval in hundredths of a second (`centisecs`) is read
  where it is whole seconds.  A group's `track` line, its key and a
  `vrrp-ipv6-group` are not read, and the job names each in a row.
  ⚠️ Up to 0.8.2 the first line the codec did not read ended the group:
  what stood after it was not read either, with nothing said, so a group
  whose `track` line came before its `priority` line was written with
  priority 100.  Check the priorities of the groups in jobs run then.
- **A line indented under a group is the group's.**  A line indented
  deeper than the `vrrp-group` (or `vrrp-ipv6-group`) line is the
  group's, whatever its word, and never the interface's.  Whether
  OS10's VRRP mode takes `shutdown` is not established: the words the
  parser takes in a group are the user guide's for that mode
  (`virtual-address`, `priority`, `preempt`, `advertise-interval`,
  `track`, `authentication`), and `shutdown` is not among them.  A
  running-config prints only lines the switch took, so a group with
  `shutdown` indented under it is read as not in force: it is left
  out, in a row that names its interface and group number.  Read the
  other way, a live gateway would answer for its address on the
  target, which is the worse error.  `no shutdown` there and any other
  word are said in a row and the group is kept; what is under a
  `vrrp-ipv6-group` is said by that group's row.  A line at the indent
  of the `vrrp-group` line is read as before: a word of the group is
  the group's, and any other word ends the group and is the
  interface's.  ⚠️ Up to 0.8.2 a `shutdown` indented under a group
  shut the interface on every target, and a `description` there
  replaced the interface's, with nothing said.

⚠️ **One parsing subtlety worth knowing if you read the configs
yourself:** OS10 device dumps separate an SVI's L3 block from its
nested VRRP block with a **one-space indented `!`**.  A parser that
treats any bare `!` as a stanza terminator drops the entire VRRP group.
This codec closes a stanza only on a column-0 line, which is why the
groups above survive.

⚠️ **A group printed after the column-0 `!` that ends its interface is
not read.**  Four committed inputs (the `dellgeos_S5212F` pair, in two
variants each) print a `vrrp-group` and its `virtual-address`, at one
depth, after the `!` in column 0 that ends an `interface Vlan` stanza.
Such a line is in no stanza, and whether the switch runs it in the mode
the lines above it opened is not established, so it is not read; one
row says it (see [What we don't do](#what-we-dont-do)).  Up to 0.8.2
nothing said so.

## SNMPv3 keys — read this before migrating users

An SNMPv3 USM key is localised against **the agent's own engine ID**, and
Dell states such keys cannot be copied between switches.  So:

- A key that belongs to **another device** is **refused** — the codec
  emits a review comment instead of an `snmp-server user` line.  It is
  never re-emitted behind the `localized` keyword, which would claim the
  digest was already this switch's and make OS10 derive a key from a key.
- A source **passphrase** is portable and renders *without* `localized`,
  so OS10 localises it itself on commit.

⚠️ OS10's per-codec default is **`plaintext`** — the **opposite** of
NX-OS.  An OS10 value with no trailing `localized` marker is a
passphrase.

Practical consequence: **plan to re-key SNMPv3 users** when migrating
between vendors.  Auth algorithms also downgrade — OS10 offers only
`md5` / `sha`, so any SHA-2 variant collapses to `sha`, and privacy
offers only `des` / `aes`, so AES-192/256 collapse to `aes`.  Both are
declared `lossy`; neither is silent.

## Port naming

OS10 uses three-segment lower-case names, `ethernet<stack>/<module>/<port>`:

```text
ethernet1/1/30      ->  stack 1, module 1, port 30
ethernet1/1/10:1    ->  breakout subport (lane 1 of port 10)
mgmt1/1/1           ->  management port
```

Breakout subports (the `:lane` suffix) are unambiguous and classify
properly rather than falling through to `unknown`.  The chassis-level
`interface breakout 1/1/1 map 100g-1x` lines that *declare* the split
are not ports and do not become interfaces; the job lists them as one
row, `interface breakout`.

A type and its number written apart, as Dell types the command
(`interface ethernet 1/1/14`), are one name, read in lower case as
the switch prints it (`ethernet1/1/14`).

An `interface range` of Ethernet ports configures each port it names
with its lines (Dell: "bulk configuration"), and it is read that way:
each port it names is read with every line of the stanza, its VLANs
and its LAG included.  The list is read as Dell's KB types it
(`interface range ethernet 1/1/3, 1/1/14-1/1/15`) and as the switch
prints it (`interface range ethernet1/1/13-1/1/14`), lanes included
(`1/1/1:1-1/1/1:4`); a port the list names twice is one port, as
Dell merges overlapping ranges.  A port that a range names and a
stanza of its own configures as well is one interface, with the
lines of both in the order the text has them.  A range header
printed with a space in front of it is read as one in column 0.

Not read, and listed among the sections the job did not translate,
with the number of lines under the header, for which the job is
`partial` (configure the ports they cover on the target by hand; up to
0.9.0 the row held no job):

* a range of port channels or VLANs (`interface range port-channel
  5-8`, `interface range vlan 30, 40-41`): OS10 makes no interface
  by a range, so such a stanza configures interfaces another stanza
  declares, which this reading does not join;
* a range of Ethernet ports whose list is not read whole -- a run
  that changes more than the last number (`1/1/1-1/2/4`), one that
  counts down, an item this reading does not know;
* a range whose lines set what one interface holds (`ip address`,
  `ipv6 address`, `vrrp-group`, `encapsulation`);
* a range or a list where a name goes (`interface
  ethernet1/1/9-1/1/12`), which names no one interface.

⚠️ Up to 0.8.2 every `interface range` stanza was listed and not
read: a port named only by one was in no output, nor were its VLANs
or its LAG, and the job listed the range's header and no port of
it.  Check trunks
and access ports configured by a range in jobs run then.  Up to 0.7.7
a spaced header other than `vlan`, `port-channel` and the like
opened no stanza, and a range stanza was listed nowhere: such a
port, its address and its VLANs were missing from the output, in
jobs that said `completed`.  A range where a name goes was an
interface of that name, with the range's address.

OS10 does not stack: as a target, the node is always 1, and a port and
a port channel count from 1 (a port channel is 1 to 128).  Translated
from another vendor with no devices declared, a stack member, an FPC or
a slot is not the node (a Junos `ge-2/0/5` is `ethernet1/1/5`), a port
0 or LAG 0 is written as 1, and a management port is `mgmt1/1/1`,
whatever the source numbers it.  Two source ports that end on one name
(a port 0 beside a port 1, or the same port of two stack members) make
the job `partial`, with both listed: an entry in the port map settles
it.  ⚠️ Up to 0.7.7 such ports were written `ethernet0/1/<n>`,
`ethernet2/1/<n>` or `ethernet1/1/0`, a LAG 0 `port-channel0`, and a
management port `mgmt1/1/0` or `mgmt0/1/0` -- names OS10 does not
have -- in jobs that said `completed`.

## What we don't do

Declared `unsupported`, or translated by nothing — the loss is
reported, never silent.  Every line in column 0 that no reader of
the parser takes and no Tier-3 pattern names is a row of the job's
Tier-3 list: its command word, and the word after it where that
says which command it is (`spanning-tree mode`, `logging console`), never a
value; one row a kind, however many lines it has.  A line that
begins with a word OS10 configurations are not seen to begin with
is counted in one row that shows none of its text.  Until
2026-11-12 only the kinds below that a pattern names had a row, and
the rest -- the VXLAN overlay and the management-plane scalars
among them -- were in no output and no row, in jobs that said
`completed`.  Not reached: an indented line of a stanza the parser
reads (an interface's `spanning-tree` or `lldp` lines, say) that
the stanza's reader does not take has no row.  An indented line in
NO stanza -- under a `!` in column 0, or before the first line in
column 0 -- is counted in one row, `<n> lines indented under no
stanza this parser reads (line <k> <word>, ...)`, which names the
first line of each of the first five runs of them, by its first word
only where that is a word of the OS10 grammar the parser lists, and
never a value.  Whether the switch runs such a line in the mode the
lines above it opened is not established, so the lines are not read.
The row is no sign that the text was a config.  An indented
`interface range` header is read as a header.  The four inputs that
hold such lines also hold, under a `!`, a policy-map's `class` lines
and single lines of exec mode (`clock`, `clear logging`, `write`),
which suggests a text written by hand rather than one a switch
printed.

- **VXLAN / EVPN.**  OS10 reaches an overlay through a
  `virtual-network <vnid>` indirection that is deferred past v1.
  The `nve` and `virtual-network` blocks are a row each.
- **BGP / OSPF / IS-IS**, ACLs, QoS/DCB, NAT and firewall surfaces —
  [Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered),
  captured for the dropped-Tier-3 banner and never auto-rendered.  An
  ACL in use on a port, a VLAN or a line makes the job `partial`, onto
  every target, and a row says where.  Up to 0.9.0 it did not.
- **VLT** (Dell's MLAG) — detected for the Tier-3 banner, not modelled.
  Both halves are reported: the column-0 `vlt-domain` block *and* the
  per-bundle `vlt-port-channel <N>` marker, the latter carrying its
  bundle id so you can see which Port-Channels changed meaning.  That
  second half was missed until 2026-09-24 (it is indented inside the
  interface stanza, and every other Dell pattern is anchored at column
  0), so a **dual-homed** bundle rendered as an ordinary
  **single-chassis** port-channel with no marker and no banner line —
  present in 6 of the 9 committed captures.  Note what "modelled" would
  buy on a Cisco IOS-XE target: very little.  VLT is a two-peer
  construct and IOS-XE has no peer MLAG (StackWise Virtual fuses two
  chassis into one logical switch), so there is no faithful target form
  — the honest ceiling is a comment block carrying the parameters.  The
  isomorphic target is NX-OS `vpc`, which netcanon does not model
  either.  Arista's MLAG is the same story — see
  [`arista_eos.md`](arista_eos.md).
- DHCP pools and `radius-server`, a row for each kind (a
  `radius-server host` or `tacacs-server host` also makes the job
  `partial`, since no output has the server); and a time
  zone OS10 states as an offset that no name of the tz database is
  (above).
- An `ip name-server`, `ntp server` or `logging server` line with a
  tail -- a VRF (`ip name-server vrf <name> <ip>`, `logging server
  <ip> vrf <name>`), an NTP `key` or `prefer`, a syslog transport,
  port or `severity` -- or with a value the form does not take, and
  an `ip domain-name` line that is not one domain name.  The tree
  holds no VRF, key or severity for a server, and the server written
  without its tail would be another statement, so the line is not
  read: it is a row, `ntp server` and the like.  `ntp enable vrf
  <name>` and `ip domain-list` are rows as well.
- The NTP servers of a client in a VRF.  `ntp enable vrf <name>` puts
  the NTP client, and with it every `ntp server`, in that VRF; the tree
  has no form for it.  The servers are left out and a row counts them
  (`ntp server: <n> server(s) reached in a VRF other than the global
  table ...`): add each on the target in its VRF.  ⚠️ Up to 0.9.0 they
  were written in the global table on every target.

Declared `unsupported` as a target, so a job onto OS10 that holds one
is `partial` and lists it:

- **A routed sub-interface** (`dot1q-vlan`, and with it the one that
  takes its port's untagged frames and the inner tag of a Q-in-Q one)
  -- see "A routed sub-interface is read, and not written back"
  below.
- **A tunnel's two ends** -- no tunnel encapsulation is written (see
  `tunnel-type` below), and no source or destination either.
- **An interface's IPv6 MTU of its own** (IOS-XE or IOS XR `ipv6 mtu`,
  Junos `family inet6 mtu`): how an OS10 config states one is not
  established, so none is written.
- **A per-port voice VLAN.**
- **A chassis-wide anycast-gateway MAC** (OS10's first-hop redundancy
  is real VRRP) and **EVPN Type-5 routes** (BGP and EVPN are Tier 3
  here).
- **An SNMP community the source answers only from the hosts or
  networks it lists** (a FortiOS community's hosts, a RouterOS
  community's `addresses`, a VyOS community's `network` and
  `client`), or from none: the renderer has no form for the list, so
  the community is left out rather than written open to every host.

## Lossy paths

Declared `lossy` means: translated, but something measurable is left
behind.  Never silent — each one is reported in the migration diff.

**Local users** — a role is the platform's own:

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  It is written as it stands only from a
  config of OS10.  From another platform the account is given `role
  sysadmin` at privilege 15 and `role netoperator` below it, chosen
  from the privilege level; the source's role is not carried.
  Onto another platform only `role sysadmin` is an administrator.  OS10
  gives `secadmin` and `netadmin` privilege level 15 too, and neither
  may change what is the other's: an account in one of them, or in any
  other role at `priv-lvl 15`, is written at privilege 1, and a row
  counts such accounts.
  An account in a role the source config defines is written under a
  `review:` line onto OS10, since what the role grants is not
  translated, and the job is `partial`.
- **`/local-users/user/privilege-level/from-2-to-14`** — an account of
  another platform at a level between is written `role netoperator
  priv-lvl 1`.  Dell's User Guide has the switch take no level above 1
  for `netoperator`; up to 0.8.1 the source's number was written beside
  it.  A level a config of OS10 states is written back as it stands.

An account whose line states no `priv-lvl` is read at the level OS10
gives its role: 15 for `sysadmin`, `secadmin` and `netadmin`, 1 for
`netoperator` and for a role the config defines.  ⚠️ Up to 0.8.1
`netadmin` was read at 1, so an OS10 config came back with `role
netadmin priv-lvl 1`.

**VRRP version** — `vrrp version 2|3` is a setting of the whole
switch.  It is read onto every VRRP group of the config
(`…/vrrp-groups/group/vrrp-version`) and written before the
interfaces: the version most of the groups hold, version 3 on a tie,
with a `! review:` line in each group of the other version.  A config
whose groups hold none is written with none: what an OS10 switch runs
where nothing is stated is not established here.  Where no `vrrp
version` line states 2 or 3, or the config has no VRRP group, the line
is said in a row.  ⚠️ Up to 0.8.2 the line was said in a row as a line not read,
and no target was given the version.

**VRRP sub-fields** — the group itself round-trips; these do not:

- **`…/vrrp-groups/group/mode`** — a cross-family source (HSRP, CARP)
  is re-expressed as real VRRP, under a `! review:` line in the group
  that says so.  The virtual-IP intent survives; the wire protocol
  changes.
- **`…/advertisement-interval`** — written as `advertise-interval
  <seconds>` from 1 through 255, as Dell's guide gives it; a longer one
  is not written, under a `! review:` line.  ⚠️ Up to 0.8.2 none was
  written, and the routers of a group are to have the same.
- **`…/virtual-mac`**, **`…/description`** — not modelled in v1; the
  group renders without them and the target applies its defaults.
- **`…/authentication`** — OS10 takes a key (`authentication
  simple-text <key>`) only while the switch runs VRRP version 2, a
  setting of the whole switch
  ([Dell KB 000135285](https://www.dell.com/support/kbdoc/en-us/000135285/vrrp-version-2-and-version-3-in-dell-emc-networking-os10-switches)).
  The group is written without it, under a `! review:` line that holds
  the job `partial`; from an OS10 config none is read, and a row of the
  job says so.  ⚠️ Up to 0.8.2 nothing in the output said so.
- **`…/virtual-ipv6s`** — OS10 expresses IPv6 VRRP through a separate
  `vrrp-ipv6-group` stanza that v1 does not render, so IPv6 virtual
  addresses are not written, under a `! review:` line in the group
  that holds the job `partial`, while the IPv4 group survives.
- **`…/track-interfaces`** — OS10 tracks a track-*object* id, not an
  interface name, so a canonical track list has no faithful OS10 form.

**Anycast / virtual gateway** — OS10 has no VARP or
distributed-anycast-gateway concept at all:

- **`/interfaces/…/ipv4|ipv6/address/virtual-gateway-address`** and
  **`…/virtual-gateway-mac`**, plus the `/vlans/vlan/…` companions —
  the address renders, the virtual gateway does not.  Migrating from
  Arista VARP or NX-OS anycast gateway means re-authoring as VRRP.

**SNMPv3 USM** — see the section above before migrating users:

- **`auth-passphrase`** / **`priv-passphrase`** — a key localised to
  the source agent's engine ID is refused with its user.
- **`auth-protocol`** — OS10's `auth` is `md5` or `sha` (SHA-1), and
  each is written as the switch names it.  A user of any SHA-2 is a
  `! snmpv3 user <name> -- review:` comment line in place of the user,
  and the job is `partial`: a key derived with another hash matches no
  manager.  Up to 0.8.2 every SHA-2 was written `sha`.
- **`priv-protocol`** — `des` or `aes` (AES-128).  A user of AES-192,
  AES-256 or 3DES is a comment line the same way; up to 0.8.2
  AES-192/256 were written `aes` and 3DES `des`.
- **`engine-id`** — OS10 states it on its own `snmp-server engineID
  local` line, so a per-user engine ID has nowhere to go.

**VRF sub-details** — `ip vrf <name>` carries the name alone:

- **`instance-type`** (mac-vrf downgrades to `vrf`),
  **`description`**, **`route-distinguisher`**, **`rt-imports`**,
  **`rt-exports`**, **`l3-vni`** — the RD and route-targets live under
  Tier-3 `router bgp`; the L3VNI needs the deferred `virtual-network`
  indirection.

**Interface + misc:**

- **`/interfaces/interface/config/type`** — inferred from the name
  prefix on render rather than carried explicitly.
- **`/interfaces/interface/config/{ip-mtu,ip-mtu-beside-mtu}`** —
  OS10's IP MTU is a setting apart from its link MTU (Dell prints
  `MTU 9216 bytes, IP MTU 1500 bytes`), and how a config sets it is
  not established, so none is written: an interface's IP MTU of its
  own (IOS-XE or AOS-CX `ip mtu`, IOS XR `ipv4 mtu`, Junos `family
  inet mtu`) is not in the output.
- **`/interfaces/interface/tunnel-type`** — the port survives as an
  `interface <name>` stanza; its encapsulation does not.
- **`dhcp-client-v6`** — OS10 spells this `ipv6 address autoconfig`
  or `ipv6 address dhcp`; the codec reads and writes both.  Beside a
  static address that is not link-local the client is not written, and
  a review line asks you to choose one: Dell's guide does not recommend
  the two on one interface.  By the same guide `ipv6 address autoconfig`
  puts the interface in host mode, in which it does not route IPv6: from
  another platform the line has a review line above it, on every
  interface but the management port and a loopback.  Each review line
  holds the job `partial`.  An address made from the prefix another
  interface is given (OPNsense `track6`) has no form here: a row names
  the interface, and the job is `partial`.  An interface that states
  both forms is read as the DHCP client, and a row names the other.
  (Dell's OS10 user guides, 10.5.1 and 10.5.4, "IPv6 addresses", read
  as search excerpts and not on the page.)  ⚠️ Up to 0.9.0 neither form
  was read or written, and nothing said so.  A port with no other
  address is written `no
  switchport` (up to 0.9.0 a switched port).  The IPv4 client, `ip
  address dhcp`, is read and written (Dell's OS10 guide gives it in
  INTERFACE mode, from 10.3.0E), and a routed port that is one is
  written `no switchport`; beside a static address it is not
  written, and a review line in the stanza says so, which holds the
  job.  Up to 0.8.2 it was neither read nor written, and nothing
  said so.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui-64`: the config states a prefix, and the
  device makes the last 64 bits from its own hardware address, so no
  config has the address and another device would make another one. It
  is in no output. A row of the sections not translated names the
  interface and the prefix, and the job is `partial`: write an address
  on the target by hand. An ordinary address beside it is translated.
  (Form: Dell's OS10 user guide, 10.5.1, "IPv6 address", read as a
  search excerpt and not on the page.) ⚠️ Up to 0.9.0 nothing said it,
  in jobs that could say `completed`.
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
  that holds the job too: set that route by hand.  (`ipv6 enable`:
  Dell's OS10 user guide, 10.5.0, read as a search excerpt and not on
  the page.)  ⚠️ Up to 0.9.0 none of the three was read, and nothing
  said so.
- **A word after an interface's address that is not known.**  `secondary` and
  `link-local` are read as they are.  Any
  other word (`anycast` on an `ipv6 address` line, say) can change what
  the address is: an IPv6 address with one is left out, an IPv4 address
  is translated, and the row that names the interface holds the job
  `partial`.  ⚠️ Up to 0.9.0 an address with such a word, IPv4 or
  IPv6, was in no output and no row, in jobs that could say
  `completed`.  Translate a config that has such a line again.
- **A port that borrows its address is named, not translated.**  A line
  `ip unnumbered <type> <number>`, or `ipv6 unnumbered`: the port is in
  the output without the address, a row names it and the interface it
  borrows from, and the job is `partial`.  (No page of Dell's was read
  for the form.)  ⚠️ Up to 0.9.0 the line was not read, and nothing said
  so.
- **`no switchport` on a member of a port channel** — OS10 prints the
  line on every member, whatever the port channel is, so it is not
  taken to say that the member is in no VLAN, and it is not written on
  one.  On a port that is no member the line is read and written, with
  an address or with none: such a port is in no VLAN.  Up to 0.8.2 one
  with no address was written without it, on EOS and NX-OS as well.
  A Junos port whose unit 0 has `family inet` or `inet6` and no address
  has the line too.  Switchport lines left on
  a port that says `no switchport` (an access VLAN, a trunk line, a mode)
  are not acted on and not in the output, and a row names the port
  (`disabled: interface <name> switchport`).  ⚠️ Up to 0.9.0 they won,
  and the port was in the VLAN on the target.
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
  `ip vrf forwarding` is in the first stanza of an interface that is not a
  switched port's, ahead of every address, as in Dell's steps: OS10
  refuses to move an interface that has an address, by Dell's page on the
  management VRF (read as a search excerpt; no page read says it of
  another port).  Up to 0.9.0 the line stood where the source had it.
  Where interfaces that a port map gives one name are in two VRFs, no
  line is written, a review line asks you to choose one, and the job is
  `partial`.
- **Another interface in VRF `management`.**  By Dell's guide only
  management interfaces can be in it (read as a search excerpt).  An
  interface that another platform's config has in a VRF `management` is
  written in it all the same, under a review line that asks you to put it
  in a VRF of another name, and the job is `partial`.  The line names the
  routes that go with it: a route of that VRF is written `management
  route`, which is right only for the management port's.
- **The management port's own VRF is not read.**  By Dell's steps
  `interface management` under `ip vrf management` puts the port in that
  VRF (read as a search excerpt).  The line is not translated: the output
  has the port in no VRF, a row says so (`ip vrf interface: ...`), and the
  job is `partial`.  Put the port in its VRF on the target.  ⚠️ Up to 0.9.0
  nothing was said: check an output of 0.9.0 or earlier.
- **The management port in a VRF of another name.**  Dell's steps move the
  port to VRF `management` (`ip vrf management`, then `interface
  management`; read as a search excerpt).  As a target, a management port
  that another platform's config has in a VRF of another name
  (`Mgmt-vrf`, `MGMT`) is written into it with `ip vrf forwarding`, and
  its routes as that VRF's, under a review line that names `management`;
  the job is `partial`.  No page was found that says whether OS10 takes
  the port in a third VRF.  ⚠️ Up to 0.9.0 nothing was said, and the job
  could be `completed`: check an output of 0.9.0 or earlier.
- **`/interfaces/…/ipv6/address/secondary-ip`** — the IPv4 render
  re-emits `secondary`, the IPv6 form does not.
- **`/vlans/vlan/description`** — OS10 carries exactly one human label
  per VLAN (the SVI's `description`) and the render spends it on the
  VLAN **name**.  A VLAN whose name is only an interface's, or
  empty (an OPNsense or RouterOS VLAN), has its description written
  as its name instead.
- **`/vlans/vlan/name`** — written as the description of the VLAN's
  SVI: the one the config has, where it states no description, or
  one made for the VLAN.  An SVI with a description of its own keeps
  it, and the name is written in a `! review:` line of the stanza:

  ```
  interface vlan20
   description voice gateway
   ! review: VLAN 20 is named VOICE in the source; OS10 has one label for a VLAN, this interface's description, which holds the description the source gives the interface -- choose which to keep
  ```
- **`/routing/static-route/description`** — destination, next-hop and
  administrative distance only.

## Real-world fixtures we've validated against

**Nine are now in-tree** (2026-09-23), the codec's first committed corpus —
all MIT-licensed, verified against each upstream repository's licence metadata,
all nine parsing and round-tripping canonical-stable.  They are listed in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md).

⚠️ **This does not promote the codec to `certified`, and the reason is worth
stating plainly.**  The codified bar is "≥3 real captures round-trip cleanly"
and nine do.  But **none of the nine states its OS10 release** — every MIT
source ships its configs with the `! Version` banner stripped, while every
source that *does* pin a release carries no licence file at all.  Every other
certified codec names the versions behind its claim, so promoting on an
unversioned corpus would make the word mean something weaker here.  One
licence-clean capture with its banner intact closes it.

Development also used a **40-capture out-of-tree corpus** covering
five OS10 releases — **10.4.3.1, 10.4.3.4, 10.5.1.0, 10.5.1.4,
10.5.4.4** — across S3048, S4112F-ON, S5212F-ON, S5232F, S5248F-ON and
Z-series platforms, plus four **OS9 / FTOS S4810** captures kept as
negative controls.  Measured over that corpus:

- **40/40 parse** without exception
- **38/40 round-trip canonical-stable.**  The two exceptions are not
  defects: both are Microsoft reference configs scrubbed to a literal
  `$CREDENTIAL_PLACEHOLDER$` token, which the credential gate
  correctly refuses to re-emit — see
  `tests/unit/migration/codecs/dell_os10/test_render_refuses_unmodelled_credential.py`
- **4/4 OS9 captures refused**, as intended

Why it cannot simply be committed: the captures divide almost exactly
along the wrong axis.  The permissively-licensed material (MIT) carries
**no `! Version` banner**, while every capture that pins an OS10
release is **unlicensed**.  So committing the licensed half would not
satisfy the `certified` bar of ≥3 captures across ≥2 OS versions
anyway.  **One permissively-licensed OS10 `show running-configuration`
with its version banner intact remains the single highest-value
contribution to this codec** — see
[`WANTED.md`](../../tests/fixtures/real/WANTED.md).

## A banner is text

The parser reads a banner as text the switch shows, not as lines of
the config: each line of it is passed over by every reader of the
parse (the Tier-3 rows and the check for a JSON or XML paste
included), and nothing of it is translated.  Detection still reads
the text as it came.

- **`banner motd` and `banner login`** in column 0, then the
  delimiter and nothing else: the two characters `^C` as Dell prints
  them whatever was typed (a Dell knowledge-base listing, 10.5.1.0),
  or one other character (a generated config, the committed CANU one,
  has `^`).  `banner motd disable` and `banner login disable` are
  commands of one line and open nothing, nor does `banner motd` with
  nothing after it, nor `no banner ...`.
- **Where it ends**: at a line that is the delimiter and nothing else,
  in column 0 (Dell: "a line that contains only the delimiter
  character").  White space after it is allowed (inferred).  The
  delimiter in the middle of a line, or after white space, does not
  end it -- inferred from Dell's wording, and the safe side: the
  banner runs on to a later line, or is refused.  The last line of the
  text may have no line end.  A `!` in the text is the text's.
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: dell_os10: line <n> ...`):
  - a banner with no end before the end of the text;
  - a banner line with more than its delimiter after the type (`banner
    motd ^CWelcome^C` -- no Dell page shows it; inferred);
  - a line outside every banner that is the delimiter alone of a banner
    opened before it (`is outside every banner, and holds nothing but
    the delimiter ...`): a banner typed with another delimiter may hold
    a line `^C`; printed with `^C`, it ends there, and the `^C` line
    Dell printed after the text is left behind.  Read as it stands, the
    lines between were configuration.  A `!` line is not refused so:
    `!` is OS10's comment mark, and a line of it after a banner
    delimited by `!` is as likely a comment;
  - a line of a banner that ends in another character than a line feed
    -- a form feed, a vertical tab, a carriage return on its own (the
    switch ends a line at a line feed, so where it ends the banner is
    not where those lines say).

  Paste the whole of `show running-configuration`; if a line of the
  banner's text is its delimiter alone, change the banner on the
  switch, or remove its lines from the paste.
- **Not seen (a known limitation)**: a text with a line that is the
  delimiter alone and, after it, a line that opens another banner
  (which takes the line Dell printed for its own end), or one whose
  delimiter is `!`.  The lines between are read as configuration
  (measured: an account line there is an account on the target).

⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
banner line `username <name> password ... role sysadmin` became an
account with privilege 15 on the target, and its `interface vlan`,
`ip route` and `ip access-list` lines became VLANs, interfaces, routes
and a Tier-3 row, in jobs that said `completed`.  If you translated an
OS10 config with a banner with 0.7.7 or earlier, translate it again,
and look in the old output for accounts, interfaces, VLANs and routes
the switch does not have.

## A config without its indentation

The parser reads a stanza's lines by their indentation: `show running-configuration`
prints an interface's lines (a VLAN's and a port channel's among them) indented under it.  A text with NO indentation -- no
line but a comment or a bare `!` begins with white space, and a stanza is followed
by a line at the left margin that is no other stanza, no `!` and no
`exit` or `end` -- is refused in words (`parse failed: dell_os10: this
text has no indentation. ...`), naming the line of the first such
stanza and quoting nothing of the text.  The parser cannot tell where
a stanza of such a text ends, and a guess would put a line where the
switch does not; what the switch itself makes of such a text is not
established here.  Any white space in front of a line is indentation,
a no-break space included, as the parser's readers take it: a config
copied out of a web page is read.  A text in which only SOME lines
lost their indentation is read by its indentation, each dedented line
as a line of the top level.

⚠️ Up to 0.7.7 such a text was read: every interface address, description, VLAN membership and LAG
member was lost, in a job that did not say
so.  If you translated an OS10 config that had lost its indentation,
translate it again from `show running-configuration` as the switch prints it.

## Common gotchas

- **A description that holds white space is written in quotes as a
  target**, as Dell documents for `description` (up to 0.7.7 it was
  written bare).  Dell documents no escape inside the quotes, so a `"`
  in a description, a VLAN's name (written as its interface's
  description) or the SNMP location or contact is written `'`.  A host
  name or VRF name that holds white space or a `"` is written with `_`
  and `'`, and a route whose gateway holds either is left out whole;
  each with a `review:` line.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **A host's active-backup bond has no form on OS10.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  OS10 has no such bond: the LAG is written as a static
  aggregate (`channel-group <N> mode on`) with a `! review:` line
  beside it, and the job carries a warning.  Configure the ports it
  faces as a static aggregate too, or re-design the bond.
⚠️ **Auto-detection finds about three OS10 configs in four.**
OS10 and IOS-XE share the `!`-delimited Cisco shape, so a capture that
spends its opening bytes on a template header, a console login banner or
a block of QoS can reach an IOS-XE marker before an OS10-exclusive one.

Measured across the 40-capture corpus, at the widened window shipped in
#483 (`DEFAULT_PROBE_BYTES = 65536`): **29 detect correctly, 7 return no
candidate, and 4 are still claimed by `cisco_iosxe_cli`.**  Before the
widening it was 19 / 11 / 10 — so most, but not all, of this gap was the
window rather than the markers.  The four that remain are config
*fragments* (a VLAN-only or interface-only excerpt) which carry no OS10
token at all.

If auto-detection picks the wrong vendor, or none, **select `dell_os10`
explicitly** — parsing is unaffected, since only the probe is at issue.  Pinned in
`tests/unit/migration/codecs/dell_os10/test_probe_window_limits.py`
and tracked in
[`../vendor-research/dell_os10/30-codec-plan.md`](../vendor-research/dell_os10/30-codec-plan.md)
§9.

⚠️ **A routed sub-interface is read, and not written back.**  Dell's
OS10 guides document no routed sub-interface, and it is not
established that the switch takes one.  Where a text has a stanza
named `interface ethernet1/1/1.54`, it is read as an interface of
that name, and its `encapsulation dot1q <id>` line -- the line whole,
`dot1q` and one id from 1 to 4094 -- as its tag; any other form of
the line is not read and is listed among the sections not
translated.  Onto another vendor the unit goes where its port goes
(`Ethernet1.54`) with its tag.  A unit that states no tag goes there
with none: the job warns for it and is `partial` until you name it,
and lists it in `untagged_units` (the job's own with no devices
declared, the port plan's with both).  **Onto OS10 itself the tag is
not written** (the renderer writes no tag for a sub-interface, and
the capability matrix says so): the job is `partial` and the
validation details list the tag.  Set the tag on the target by hand.

**`interface vlan<N>` is the VLAN.**  OS10 declares a VLAN by it, so
the output has one for each VLAN whatever an entry of the rename modal
says of the interface.  Its addresses go where the entry sends them,
once: to a port or a loopback, with a warning that the VLAN has no
interface; nowhere, where the entry drops it.  A name OS10 has for no
interface (`users`) is written as it is, and the job lists the entry in
`unshown_entries` and is `partial`.  ⚠️ Up to 0.8.2 the addresses were
written under `interface vlan<N>` as well, renamed or dropped.  See
[`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.

⚠️ **A user whose password hash we can't model is dropped, loudly.**
The renderer refuses to re-emit a credential it cannot prove is safe to
reuse, leaving a `review:` comment naming the user instead of a
`username` line.  A config whose secrets were scrubbed by some other
tool will therefore render with no users at all — that is the gate
working, not a parser fault.

⚠️ **OS10 cannot be told "every VLAN".**  An OS10 trunk with no
`switchport trunk allowed vlan` line carries untagged traffic on its
access VLAN and no tagged VLAN, and is read so: a trunk of that one
VLAN, or of NO VLAN where it states no access VLAN either.
As a target that is written the same way, with no allowed line.  But
OS10 has no word for every VLAN, its VLAN ids end at 4093, and a VLAN
must exist before a port is put in it.  A trunk of EVERY VLAN — a
Cisco or Arista trunk that states no list, an AOS-CX `vlan trunk
allowed all`, a Junos `vlan members all` — is written `switchport
trunk allowed vlan 1-4094`, as it always was, under a `! review:`
line that says so: replace the range with the VLANs the switch has.
A warning of the job restates the line, and the job is `partial`.
A list that is NOT every VLAN is written as it stands, with no such
line, though it can have the same faults: `2-4094` names an id OS10
does not have, and any list can name a VLAN the output does not
declare, which OS10 wants made before a port is put in it.
Release 0.7.7 and earlier had one value, an empty list, for a trunk
that allows no VLAN and for one that states no list: an OS10 trunk
with no tagged VLAN came out as a trunk of every VLAN on IOS-XE,
NX-OS, EOS and AOS-CX, and a Cisco trunk with no list reached OS10
with no allowed line — check trunks translated that way.  The
vendors' own sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunk-that-states-no-allowed-list-platform-by-platform).

⚠️ **A trunk's access VLAN is carried, and is never on its allowed
line.**  `switchport access vlan <N>` on a trunk is the VLAN it
carries untagged, and `switchport trunk allowed vlan` names tagged
VLANs only — Dell: "An interface cannot be an access and trunk member
of the same VLAN."  In the canonical tree a trunk's list is
everything it carries, so the access VLAN is read INTO the list
(`access vlan 1` beside `allowed vlan 32,34` is native 1 and the list
`1,32,34`) and written back out of it: an OS10 config comes back with
the lines it had.  Onto IOS-XE, NX-OS, EOS, AOS-CX and Junos the
trunk is written with that VLAN on the allowed line beside the native
line.  **Release 0.7.7 and earlier left it off that line** — a port
with no untagged VLAN, where the allowed list decides what a trunk
carries — for every OS10 trunk that has an access VLAN, in jobs that
said `completed`: check the allowed list of every trunk with a native
line migrated from OS10 then, and add the native VLAN to it.  A trunk
with an access VLAN and no tagged one was written there as a trunk
that allows NONE; it is a trunk of that one VLAN.  As a target: the
allowed line is the source's list without its native VLAN (those
releases wrote the VLAN on both lines when the source list named
it).  A native VLAN the source list does NOT hold is one the source
trunk does not carry, as the tree reads it.  It is not written as an
access VLAN; `no switchport access vlan` stands in its place under a
`! review:` line: `! review: native VLAN 10 is stated for this trunk
and its allowed list leaves it out, so no untagged VLAN is written
for this port; Dell's pages disagree on whether the next line leaves
an OS10 trunk with no untagged VLAN or with VLAN 1 -- check what this
port is to carry untagged`.  (The VLAN in it is the output's: after a
VLAN map, the new id.  And where a map would bring such a native VLAN
INTO the source list, it is cleared if the map has merged it with a
VLAN of the config that the list names, and the new id is taken out
of the list -- the trunk then written as above -- if the list only
covered that number with a range; the job says which, see
[`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's allowed
list is not what I wrote".)  Dell's page for that command says it resets the
access VLAN membership, and gives VLAN 1 ("The no version of this
command resets access VLAN membership on a L2 access or trunk port
to VLAN 1."); Dell's VLAN-stacking configuration notes (10.5.5 to
10.6.1) describe the trunk the same chapter's procedure makes with it
as "pure trunk ports without any access VLAN membership", which "drop
any untagged or tagged (with other than configured TPID) traffic on
those ports"; which a switch does is not established, so check what
the port carries untagged.  As a source,
that line is read on any switched port: a trunk is left with no
native VLAN, and an access port with no access VLAN stated.  A trunk
that states no access VLAN is read the same way, as carrying no VLAN
untagged -- the reading that carries fewer.  Dell: "By default,
native VLAN of a port is the default VLAN ID of the switch."  Which id
that is is a setting of the switch (`default vlan-id`) that no trunk
states, and that no Dell example and no capture prints as
configuration, so nothing is filled in for it (no committed capture
has such a trunk).  As a target, a trunk with NO native VLAN in the
tree -- one that carries no VLAN untagged, whatever its list, the
empty one included -- is written `no switchport access vlan` after
`switchport mode trunk`, under its own review line: `! review: no
untagged VLAN is stated for this trunk; an OS10 trunk with neither an
access line nor the next line is an untagged member of the switch's
default VLAN, and Dell's pages disagree on whether the next line
leaves it with no untagged VLAN or with VLAN 1 -- check what this
port is to carry untagged`.  Where the allowed line written below it
holds VLAN 1 the line adds `; no Dell page shows VLAN 1 on an OS10
trunk's allowed line` before the dash.  An interface another record
of which states its untagged VLAN -- a native VLAN, or an access VLAN
-- is not written the line: OS10 applies an interface's stanzas in
turn, and the line would take that VLAN back.  Release 0.7.7 and earlier
wrote such a trunk with no access line, which the switch makes an
untagged member of its default VLAN.  The tree
cannot tell "no untagged VLAN, stated" from "not stated", so an OS10
trunk with neither line comes back onto OS10 with the line, and one
that has it keeps it.  As a
target, a Cisco, Arista or AOS-CX trunk that states no native VLAN and
has VLAN 1 on its list -- its platform's default native VLAN -- is
written `switchport access vlan 1` with VLAN 1 off the allowed line;
release 0.7.7 and earlier wrote VLAN 1 ON the allowed line, tagged,
and no access line: check such trunks migrated then.  A trunk
stated by an `interface range` of Ethernet ports is each of its
ports' trunk; up to 0.8.2 the range was not read, and such a trunk
had no VLANs in any output (see [Port naming](#port-naming)).  The
vendors' own sentences are in the
[vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).

**An interface's `mtu` is a frame size.**  Dell: `mtu` "Sets the link
maximum transmission unit (MTU) frame size", and its example gives
tagged members a link MTU of 1522 for an IP MTU of 1500.  The tree's
MTU is the payload, so a port's `mtu 9216` is `mtu 9194` on IOS-XE,
NX-OS, EOS and AOS-CX, and their `mtu 1500` is written `mtu 1522`
here.  The tagged figure, 22 bytes, is used for every interface: the
same example gives an untagged member 1518, and a frame 4 bytes
larger than it needs cuts nothing.  A port, a breakout lane, the
management port, a port-channel and a VLAN interface are converted;
a loopback is copied as it stands.  ⚠️ Up to 0.7.7 the number was
copied as it stood: an OS10 `mtu 9216` was a payload 22 bytes too
large on the target, and an IOS-XE `mtu 1500` a link MTU here that
cuts every 1500-byte packet.  Check MTUs migrated then.  The vendors'
sentences are in the
[vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md).

**No IP MTU of its own is written.**  OS10's IP MTU is a setting apart
from the link MTU (Dell's example prints `MTU 9216 bytes, IP MTU 1500
bytes`), and the statement that sets it in a config is not
established, so another vendor's IP MTU of its own (IOS-XE or AOS-CX
`ip mtu`, IOS XR `ipv4 mtu`, Junos `family inet mtu`) is not in the
output, and the job's report says it is lost.

**Declaring a Dell switch as the source or target device.**  The
PowerSwitch S5200 (S5212F, S5224F, S5232F, S5248F and S5296F), the
Z9100, Z9264F, Z9332F and Z9432F, the S4100 (S4148F, S4148T, S4128F,
S4128T, S4112F and S4112T), the S4048 and S4048T, the S3048 and
S3248T, and the N3248TE are model families with one mode,
`standalone`: a switch on its own.  OS10 has no stacking, and the
two switches of a VLT pair are two devices; declare each, and
translate each config on its own.  A port is `ethernet1/1/<port>`,
named whole: a port broken out into lanes (`ethernet1/1/25:1`) is not
modelled, and its names come back as off-inventory.  An S4148 is
described in its default switch-port profile, profile-1, which turns
its QSFP+ ports 27 and 28 off, so the inventory goes from port 26 to
port 29; a switch in another profile has other ports.  The management
port is `mgmt1/1/1`.  A running-config names no model, so the switch
is not read from the config: choose it by hand.  A panel no Dell text
read numbers is graded `inferred`, and its caveat says why.  Not
described, each for a reason its family's file gives: the Z9664F (no
port count stated), the S6010 (not in the 10.6.0.10 release notes'
list of switches), the Z9964F (its spec sheet names Enterprise SONiC)
and the S6100; the S4148U (its unified ports are Fibre Channel in the
default profile), the S4148FE, and the S4248FB and S4248FBL; the
S5448F and S5148F; and the N3200 models other than the N3248TE.  The E3224F,
which the release notes list, is not described either: no Dell text
read here gives its ports.

## Two things that would have been silent bugs

Recorded here because they change how you should read a migration report:

1. **`switchport access vlan` on a trunk port is the NATIVE VLAN.**
   OS10 emits no `switchport trunk native vlan` line at all.  Reading it
   as the access VLAN inverts the port's L2 semantics.
2. **`management route` is not `ip route`.**  It installs into the
   management VRF only.  In the reference corpus it outnumbers `ip
   route` 8:2, so treating it as a normal static route would put a
   management-only default into the global RIB.
3. **A route line that is not read holds the job.**  `ip route`, `ipv6
   route` and `management route` lines with no next hop, with a word
   that is neither an address nor an interface in its place, with a
   destination that is no prefix or with a word the parser does not know
   after the distance are counted in one row that names their VRF.  Up to
   0.9.0 a line with no next hop was not in it, and the job could say
   `completed`.

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — the full per-codec
  capability matrix (§A lists every lossy / unsupported path with its
  reason).
- [`../vendor-research/dell_os10/`](../vendor-research/dell_os10/) — the
  grammar dossier this codec was built from, including the measured
  counts behind each trap above.
