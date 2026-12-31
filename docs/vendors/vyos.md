# VyOS — What works for me?

If you operate VyOS routers / firewalls (the open-source Vyatta
successor) and want to know what Netcanon does for you, this is the
page.

## TL;DR

- **`vyos`** — `config.boot` (curly-brace) **bidirectional** (parse
  AND render).  **Certification: certified.**

VyOS is Netcanon's 12th codec and its **first curly-brace parser** (a
brace-stack walker, distinct from the `set`-form `juniper_junos`
codec).  The codec is declared for VyOS 1.3 / 1.4, and a committed
1.5 config is read as well.  It covers interfaces with
`vif` VLAN sub-interfaces and DHCP clients, `system login` users, NTP,
`interfaces bonding` LAGs, `service snmp`, VRFs, and `interfaces
vxlan` netdevs.  Routing-protocol + firewall stanzas (`protocols bgp`
/ `protocols ospf` / `firewall`) are surfaced on the migrate banner
via `dropped_tier3_sections`, **not** translated; so is every other
node in the top two levels that no reader takes (`service ssh`,
`system syslog`, `interfaces bridge`, `qos interface`), each by its
path, and the lines in no node are counted in one row.

> **Input forms.**  Both `config.boot` (curly-brace) and `show
> configuration commands` (set-form) are accepted — set-form is
> converted to curly-brace up front so the brace-stack walker is
> reused.  Set-form is detected as VyOS from an interface of VyOS's
> own name (`ethernet eth0`, `bonding bond0`, `loopback lo`, …), a
> `set service`, a `set protocols static route` or a `set vrf name`
> line; a Junos-only line (`set version`, a port such as
> `ge-0/0/0`, `routing-options`, `routing-instances`, …) leaves it to
> the `juniper_junos` codec.  ⚠️ Up to 0.7.7 an interface name did not
> count, and a paste of interfaces, `protocols bgp` and a host name
> was detected as Junos.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- `hostname`
- Interfaces — name, description, enabled state, MTU, IPv4 + IPv6
  addresses, `dhcp` / `dhcpv6` client, per-interface VRF binding.
  VyOS's tracker (T2281) says one commit cannot set `address dhcp`
  beside a static address: from another platform the static address is
  written and the client is a review line at the top of the output,
  which holds the job `partial` (⚠️ up to 0.8.2 both were written);
  its forum says the same of `address dhcpv6` and a static IPv6
  address.  VyOS to VyOS keeps what was read.
  `ipv6 address autoconf`, an address made from a router's
  advertisements, is read and written, of an interface and of a `vif`;
  VyOS stops forwarding IPv6 on an interface that has it (VyOS,
  "Ethernet"), so a router's upstream port needs a look.  An interface
  that has both it and `address dhcpv6` is read as the DHCPv6 client,
  and a row says so.  A prefix another interface was given (OPNsense
  `track6`), 6rd and 6to4 are a review line.  ⚠️ Up to 0.8.2
  `address dhcpv6` was read under a word no other codec knows, so the
  client was a review line or nothing on every other target and no
  mode OPNsense has on OPNsense, `ipv6 address autoconf` was not read,
  and each way another platform takes an IPv6 address was written
  `address dhcpv6`.
  802.1Q VLANs are `vif <vid>` sub-interfaces, modelled as
  `ethN.<vid>` interfaces (there is **no** top-level VLAN database).
- Static routes — of the global table and of a VRF (`vrf name <X> {
  protocols { static { … } } }`), with administrative `distance`:
  `next-hop <address>` with the `interface` beside it, a route out
  an interface (`interface <name>`, and 1.3's `interface-route
  <prefix> { next-hop-interface <name> }`), and `blackhole`, which
  is read as a route to `Null0` and written for one.  A `reject`
  route, a gateway from DHCP, a route of a policy-routing table,
  SRv6 `segments`, a next hop in another VRF and a next hop held
  `disable` are left out and said (see the gotchas).  ⚠️ Up to
  0.7.7 only the `next-hop <address>` form was read, and onto VyOS
  a route out an interface was written `next-hop <interface>`,
  which is not a next hop VyOS takes: translate a config with such
  routes again.  The routes to one destination (an ECMP pair, a
  route that discards beside one that forwards) are written as one
  `route <prefix> { }` block holding each next hop once; a second
  route by the same next hop, at another distance or out another
  interface, has no form beside the first and is a `/* review */`
  comment line before the route.  ⚠️ Up to 0.8.2 each route was a
  block of its own, and VyOS's loader refuses a config that writes
  one destination twice (the parser of `vyos1x-config`, the library
  VyOS reads a config with): an output with such routes did not load
- NTP servers (`system ntp` / `service ntp`, bare + block form) of
  the global table: the servers of a service bound to another VRF are
  left out and said (see the gotchas)
- The time zone (`system time-zone`), a name of the tz database, in
  both input forms

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- Local users — `system login user` (name + `encrypted-password`
  hash; VyOS states no role).  A user with no `authentication` is a
  `review:` line on every target, VyOS included: no target writes an
  account with no password.  A user held `disable`, which VyOS locks,
  is written onto VyOS with its hash and `disable`; onto every other
  target, or with no hash, it is left out and said (`disabled: system
  login user`, a row that names no account).  ⚠️ Up to 0.8.2 `disable` was read by nothing, and the
  account came out live, with its password, on every target
- LAGs — `interfaces bonding bondN` (members + `lag-member-of`
  back-link).  Members are read as VyOS prints them — one bare
  `interface ethN` line each under `member`, or `member interface
  'ethN'` in the set form — and written the first way; a `vif <vid>`
  under a bond is a unit of the LAG, `bondN.<vid>`, as it is under an
  ethernet port
- SNMP — `service snmp` v1/v2c communities (`authorization ro`
  or `rw`) + v3 USM (community,
  location, contact, v3 users) + v1/v2c trap targets
  (`trap-target <address> { community <c> }`).  A trap target is
  read by its address, with its community.  One that states a `port`
  other than 162 (the default) is not read, and the row `service
  snmp trap-target` counts it: the tree holds no host's port, and
  every output writes a host to port 162 (up to 0.8.2 it was read
  as a host on 162).  A host another platform sends v1/v2c informs
  is a `/* review */` comment, not a trap target: a v2c trap target
  is sent traps, and VyOS sends an inform only to an SNMPv3 target.
  The job is `partial`.  An agent bound to a VRF (`service snmp vrf
  <name>`, other than `default`) runs in it: vyos-1x starts snmpd
  under `ip vrf exec <name>`, so it answers its communities and
  users, and sends its traps, in that VRF only.  The tree holds no
  agent's VRF, and every output answers and sends in the global
  table, so under such a binding no community, SNMPv3 user or trap
  target is read: the rows `service snmp community` and `service
  snmp vrf` count them, and the location and contact are read (up
  to 0.8.2 the binding was passed over with nothing said).  An agent
  with a `listen-address` answers at the addresses it names; with none
  it listens on every address of the router (VyOS, SNMP).  The
  communities and users are read, and the row `service snmp
  listen-address` says to limit SNMP on the target (up to 0.8.2 nothing
  was said).  As a
  target, a trap target is sent the community its source sends it
  (the tree's first, where the source names none for it).  VyOS
  takes an address for a trap target and refuses one with no
  community at commit (vyos-1x), so a host that is not an address, a
  community with white space in it, and a host with no community to
  send are each a `/* review */` comment
  (`service snmp trap-target <address> -- review: ...`); no community
  is made up.  A trap target holds one community: a source that
  sends one address its traps with two writes the first, and the
  other is a `/* review */` comment.  A host sent SNMPv3
  notifications as a user is a `v3 trap-target <address>` of `type
  trap`, sent as that user with the user's keys and protocols, written
  only beside a user the output writes: a trap target holds an
  authentication and a privacy key of its own, and the commit requires
  both ([VyOS, "SNMP"](https://docs.vyos.io/en/latest/configuration/service/snmp.html)).
  A host sent at a level short of `priv`, one that is not an address,
  a second host of an address already written, and a host whose user
  is not written are each a `/* review */` comment naming the host and
  the user.  A source's `v3 trap-target` is read as such a host only
  where it states nothing else -- `type trap` (the default is
  `inform`), port 162, UDP, a user the config declares, and on each
  side that user's protocol and key in the user's leaf; any other is
  the row `service snmp v3 trap-target`.  Up to 0.8.2 no trap target
  was written or read, and a `v3 trap-target` was not a row either.
  A source's `v3 group` (its `mode`, `seclevel` and the `view` its
  users read) and `v3 view` (its OIDs) have no form in the tree, which
  holds a user's group by its name only: each is a row of its path,
  `service snmp v3 group` or `service snmp v3 view`, never its name
  (up to 0.8.2 both were left out with no row).  A user whose group
  reads a view that is not every object (a view whose `oid` nodes are
  each `1`, with no `exclude`), a view the config does not define, or
  a view with a statement this parser does not read (a `mask`), is
  left out, with every `v3 trap-target` sent as it, and a row
  (`service snmp v3 user`) counts them and names neither; a group's
  `mode` and `seclevel` restrict nothing of what it reads.  Up to
  0.8.2 such a user was written with no view onto every target that
  writes one.  A user whose group the config does not state is kept.
  What a kept user's group grants it -- read access to every object
  (`mode ro`), or read and write access to it (`mode rw`), where the
  user meets the group's `seclevel` -- is held, and a VyOS output
  declares the group with it (`group <g> { mode ...; seclevel ...;
  view all-objects }`, beside `view all-objects { oid 1 { } }`).
  A user whose group the config does not state, or whose group's
  `seclevel` it does not meet, reads nothing, and the tree says so:
  an output that has groups writes it into its group and declares no
  entry it meets, with no line, between two VyOS configs as well; onto
  NX-OS, whose group is a role, and RouterOS a `review:` line says so.  Up to 0.8.2
  every kept user was written into a group the output did not declare.
  In the `set` form, `group <g>` and `view <v> oid <o>` under `service
  snmp v3` are read as the nodes VyOS prints them as (up to 0.8.2 a
  group was read as one setting of `v3`).
  A community answers a manager within any of its `network` entries
  ("Subnet of SNMP client(s) allowed to contact system", VyOS, SNMP)
  and its `client` entries, so they are read as the networks the
  community is answered from (`clients`): IPv4 first, in address
  order, host bits cleared, a bare address as `/32` or `/128`, and
  `0.0.0.0/0` with `::/0` as every host.  Each network of a list is
  written back as a `network` of the community, a host as one of
  `/32` or `/128`: from VyOS 1.4 `network` defaults to every address
  (vyos-1x, `service_snmp.xml.in`), so a community with a `client` and
  no `network` answers every host there, and on 1.3 that is not
  established.  Such a community is left out at the parse, with a
  row, and so is one whose entry is not an address.  So a FortiOS or
  RouterOS community restricted to its hosts arrives restricted to
  them, IPv6 networks included, and a VyOS one reaches Junos as its
  `clients` entries, closed by `default restrict`.  No VyOS form for a
  community no host
  may query is established: as a target VyOS leaves out a community
  the source answers from no host, and says so (the job is
  `partial`).  Up to 0.8.2 a community with any `network` or `client`
  was left out
  ([VyOS, SNMP](https://docs.vyos.io/en/latest/configuration/service/snmp.html)).
- VRFs — `vrf name <X>` instances + the per-interface binding
  (`interfaces ethernet ethN { vrf X }`).  `vrf default` on an interface
  is the global table, and the interface is in no VRF in the output (⚠️
  up to 0.9.0 it was in a VRF of its own); VyOS makes no VRF of that name
- VXLAN — `interfaces vxlan vxlanN` netdevs (one VNI per netdev:
  VNI, source, multicast group / flood list, UDP port)
- Tunnels — `interfaces tunnel tunN` of `encapsulation gre` or
  `ipip`, with `source-address` and `remote` as its two ends and
  its addresses, description, MTU, state and VRF as any
  interface's.  A tunnel of another vendor reaches VyOS as `tunN`
  (the port translator's name for it) and is written so.  What
  VyOS has no form for here is a `/* review */` line in the
  stanza, and the job is `partial`: a tunnel of another kind
  (IPsec, VXLAN, EoIP) or of no kind in the tree, GRE or IP-IP over IPv6
  (VyOS's `ip6gre`, `ipip6` and `ip6ip6` depend on what the
  tunnel carries, which the tree does not hold), an end that is a
  host name, and a source taken from an interface (IOS-XE `tunnel
  source Loopback0`): VyOS takes the address itself, and its
  `source-interface` binds the tunnel to a device instead.  Read
  from VyOS, a tunnel of another encapsulation (`gretap`,
  `ip6gre`, `sit`, ...) or of none is left out, and a setting that
  is not translated (`parameters`, such as the GRE key,
  `source-interface`, an end that is not an address) is named;
  each in a row of the sections not translated.  ⚠️ Up to 0.8.2
  no VyOS tunnel was read, and onto VyOS every tunnel was written
  as an `ethernet` stanza with neither its encapsulation nor its
  ends

> **Management-plane caveat.**  When VyOS is the **target**, the codec
> renders no `system syslog` / DHCP-server / `radius-server` config
> — those surfaces are declared `unsupported` (the live validation
> report flags the loss rather than reporting `severity: ok`).
> **NTP, `system domain-name`, and `system name-server` (DNS) ARE
> translated** (#347), **and so is `system time-zone`**.  See
> [What we don't do](#what-we-dont-do).

## Lossy paths

- **`/routing/static-route/description`** — render emits destination +
  next-hop + distance only; the static-route name / description drops.
- **`/lags/lag/mode`** — bonding `mode 802.3ad`, and a bond with no
  `mode` line ("The default is 802.3ad", VyOS), is LACP; a passive
  LACP bundle is written with no `mode` line.  `round-robin`,
  `xor-hash` and `broadcast` are a static aggregate, whose peer groups
  its ports too; `active-backup`, `transmit-load-balance` and
  `adaptive-load-balance` need nothing of their peer.  How the bond
  spreads its traffic is kept beside that (`/lags/lag/balancing`),
  and each mode is written as it was; a static aggregate of another
  vendor, which hashes, is `mode xor-hash`.  Onto another target
  that has no bond of the kind, a `round-robin`, `broadcast`,
  `transmit-load-balance` or `adaptive-load-balance` bond is written
  as the target's plain bond of its mode, and the job says so (⚠️ up
  to 0.8.2 they came back `xor-hash` and `active-backup`).  Onto a
  switch, which has no bond that needs nothing of its peer, an
  `active-backup` bond is a static aggregate with a review line beside
  it and a warning in the job.  ⚠️ Up to 0.7.7 a bond with no `mode`
  line was read as a static aggregate, a bond that needs nothing of
  its peer was read as one too, and a static aggregate of another
  vendor was written with no `mode` line — an LACP bond: translate a
  config with a LAG again.
- **`/routing-instances/instance/table`** — VyOS requires a numeric
  `table <id>` on every `vrf name <X>`; the canonical model carries no
  table number, so the codec synthesises a deterministic id
  (`100 + sort-index`) on render.  The original table id is not
  preserved.
- **`/vxlan-vnis/source-interface`** — the VTEP source is
  `source-address <ip>`, and `source-interface <if>` is the device
  the VXLAN rides on.  The address is a field of its own: read back,
  the VTEP's source interface is the one interface whose first
  address it is (none where no interface, or more than one, has it
  first), and EOS, IOS-XE (CLI), NX-OS and Junos name that interface.
  As a target, VyOS writes `source-address` from the source's address
  (from a source that names an interface, that interface's first
  address), and `source-interface` only for an interface that does
  more than hold that address.  ⚠️ Up to 0.8.2 `source-address` was
  read into the source-interface field: EOS, IOS-XE and NX-OS wrote
  the address where an interface name goes, and the sanitiser left a
  public one as it was.  A VyOS VTEP that states neither is written
  with no source onto every target, and onto EOS, IOS-XE (CLI) and
  NX-OS with a review line where the source line would go.  ⚠️ Up
  to 0.7.7 those three wrote `Loopback0` / `loopback0` there, an
  interface the VyOS config does not name.
- **`/vxlan-vnis/vlan-id`** — VyOS models one VNI per `vxlan vxlanN`
  netdev with no on-device VLAN (the L2 binding lives on a separate
  `bridge`); the canonical `vlan_id` is synthesised from the VNI and
  the netdev name regenerated `vxlan<index>` on render (deterministic;
  same-vendor round-trip stable, cross-vendor advisory).  Onto EOS,
  NX-OS, AOS-CX and IOS-XE (CLI) the VNI is written with that id under
  a `review:` comment line that names the VNI and the id; Junos leaves
  the VNI out under a `review:` line, since it binds a VNI to a VLAN.
  The job is `partial`.  ⚠️ Up to 0.8.2 the id was written as the
  VNI's VLAN, and Junos wrote nothing for the VNI, with nothing said.
  The id is one no other VNI of the config is on: counting up from
  `((vni - 1) % 4094) + 1`, and round from 4094 to 1, past each id a
  `vlan-to-vni` map states or a smaller VNI has; a device whose VNI
  no id is left for is an `interfaces vxlan:` row of the Tier-3
  list.  ⚠️ Up to 0.8.2 two VNIs that came to one id (VNI 10 and VNI
  4104) were both written on that VLAN, and on the device one binding
  took the other's place.
  As a target, a VNI whose VLAN the source states is written as a
  `vxlan` device of its own under a `review:` line that names the VNI
  and the VLAN, which is not written: the codec writes for 1.3 as well,
  and only 1.4 and later state a VLAN for a VNI.  ⚠️ Up to 0.8.2 the
  VLAN was left out with nothing in the output to say so.
- **What else a VXLAN device states** — a device is read for its
  VNI (or its map, below), its source, its remote ends or group and
  its port.  Its own address, its MTU, a `parameters` node (such as
  `external` or `nolearning`) and any other setting has no field in
  the tree: an `interfaces vxlan:` row of the Tier-3 list names the
  devices and the settings' words, never their values.  A device
  that states no VNI and no map is a row of its own.  A device that
  states `disable` carries none of its VNIs: it is left out, its
  map with it, in a `disabled: interfaces vxlan <name>` row.  ⚠️ Up
  to 0.8.2 every such line was left out with nothing said, and a
  disabled device's VNI was written live, in jobs that said
  `completed` (both committed `wcni-kind` configurations give the
  device an address).
- **A single VXLAN device** (VyOS 1.4 and later, `vlan-to-vni <vlan>
  vni <vni>`, which VyOS's VXLAN page calls "Single VXLAN device
  (SVD)") states a VLAN for each VNI.  Each entry is read as a VNI on
  its VLAN, with the device's source and port, and the VNI's record
  says its VLAN is stated: EOS, NX-OS, AOS-CX and IOS-XE (CLI) write
  the VLAN with no comment line, Junos binds the VNI to a VLAN the
  output declares, and VyOS writes it as above.  An entry whose VLAN
  is not 1-4094 or whose VNI is not 1-16777215 is a row of the
  sections not translated.  ⚠️ Up to 0.8.2 the map was dropped with
  nothing said.
- **`/local-users/user/privilege-level`** — VyOS login users have no
  numeric privilege; the codec reads one as privilege 15 with no role,
  unless the config says it is an operator.  `level operator` (up to
  1.2, a shell with the operational commands only) and `operator group
  <g>` (the rolling release since 2025, what the group's
  `command-policy` allows) are read at privilege 1: the account is
  another target's read-only one, and onto VyOS it is a review comment
  in the account's place.  The `encrypted-password` hash
  (a crypt string) is carried to a target that takes its algorithm
  (Junos, EOS); onto IOS-XE, NX-OS and AOS-CX the user is a `review:`
  comment and the job is `partial`: set the password there.
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  VyOS states no role: every login user on
  VyOS 1.3 to 1.5 has full configuration access and sudo.  An account
  at privilege 15 is written without its role, and one below it is a
  review comment rather than an administrator.  For a level from 2 to
  14, `/local-users/user/privilege-level/from-2-to-14` is
  `unsupported`.
- **SNMPv3 `auth-passphrase` / `engine-id`** — a VyOS v3 key is an
  `encrypted-password` blob VyOS derived with its own engine ID, which
  round-trips same-vendor.  A passphrase from any source is written as
  `plaintext-password`: VyOS derives its own key from it and the
  engine ID on commit, and stores that key in its place
  ([VyOS, SNMP](https://docs.vyos.io/en/latest/configuration/service/snmp.html)).
  A key another device localised or encrypted (an NX-OS
  `localizedkey`, a Junos key, an AOS-CX `ciphertext`, a FortiGate
  `ENC` blob) has no such form, and its user is a `review:` comment.
  VyOS's validator refuses a user with no group, no authentication
  password or no privacy password (vyos-1x `service_snmp.py`, the 1.4
  branch and the current one), and the documentation asks for a
  plaintext password of at least 8 characters; such a user is a
  `review:` comment in place of the user, since written it would fail
  the whole commit.  The group is named and not declared: the output
  writes no `v3 group` (the tree holds none), so declare it, with its
  view, on the target.  VyOS declares a single config-wide `engineid`,
  which the codec maps onto every v3 user; the current VyOS branch
  refuses a v3 user when no `engineid` is set, which the output writes
  only where the source states one.  ⚠️ Up to 0.8.2 every user from
  another vendor was refused, a passphrase included.
- **SNMPv3 protocols** — `auth type` is `md5` or `sha` (HMAC-SHA-96),
  `privacy type` `des` or `aes` (CFB128-AES-128), each written as
  VyOS names it (the same page).  A user of a SHA-2, AES-192, AES-256
  or 3DES is a `review:` comment in place of the user, and the job is
  `partial`.  ⚠️ Up to 0.8.2 every SHA-2 was written `sha`, AES-192
  and AES-256 `aes` and 3DES `des`, in jobs that said `completed`.
- **`/interfaces/interface/dot1q-vlan`** — a routed sub-interface of
  another vendor (`encapsulation dot1Q 200` under
  `GigabitEthernet0/0/1.100`, Junos `unit 100 vlan-id 200`) is a
  `vif` of its TAG under its port: `eth1.200`, `vif 200`.  Its unit
  number is not kept where it is not the tag, and two units of one
  port with one tag are one `vif`, which the job lists as two names
  on one (`partial`).  Only the port translator makes that name;
  without it a sub-interface of another vendor's name is written
  under that name with no tag, beneath a `/* review */` line.
- **`/interfaces/interface/config/type`** — VyOS states no IANA type
  and the parser records none.  On render the block is chosen from
  the name: `lo` is `loopback`, `dumN` `dummy`, `bondN` `bonding`,
  `tunN` `tunnel`, and any other name `ethernet`.
- **`/interfaces/interface/tunnel-type`** — VyOS states a tunnel's
  kind as the `encapsulation` of a `tunnel tunN` stanza.  A tunnel
  the port translator could not name `tunN` (the job lists it) is
  written as its own name's stanza without its kind, and its ends
  are a `/* review */` line there.
- **`/interfaces/interface/config/ip-mtu-beside-mtu`** — VyOS has one
  MTU an interface.  An IP MTU the source states apart from a
  different MTU (IOS-XE `ip mtu`, IOS XR `ipv4 mtu`, Junos `family
  inet mtu`) is not written; the interface's `mtu` is.
- **`/routing-instances/instance/{description,route-distinguisher,rt-imports,rt-exports}`**
  — VyOS writes a VRF as its name and its table only: its
  description, route distinguisher and route targets are not
  written.

Every path above is declared severity `warn`: a path alone leaves the
job `completed`, and a `review:` line written for it makes the job
`partial`.

## What we don't do

**Surfaces VyOS render drops** (declared `unsupported` so the loss is
visible, not silent):

- **L2 switchport** — VyOS has no access/trunk model (L2 via
  `bridge` / `vif`); switchport mode / access-VLAN / trunk
  allowed-list / native VLAN / voice-VLAN all drop on render
- **Management plane** — syslog servers, DHCP server pools, RADIUS
  servers (host + secret).  *(NTP, `domain`, and DNS name-servers ARE
  supported — #347; so is the time zone.)*
- **Top-level VLAN database** — VyOS has none; 802.1Q VLANs are `vif`
  sub-interfaces (which ARE supported).  Nothing held on a VLAN
  record is written as a VLAN's: neither its name, its description,
  its port lists nor its address
- **First-hop redundancy** — no VRRP group is written, so neither
  are its virtual IPs, its tracked interfaces or its virtual MAC
- **VLAN interfaces of another vendor** — an IOS-XE `Vlan20` has
  no VyOS form here: it is left out with its addresses, a warning
  names it, and the job is `partial`.  Where it has an IPv6 address
  or a VRF, or is a Junos unit that states more than an address, a
  comment line at the end of the output names its addresses, its
  VLAN and its VRF.  An address on a VLAN's record alone is in no
  line; the report lists the path.  (A GRE or IP-IP tunnel is
  written: see Tier 2 above.)
- **VXLAN control plane** — per-VNI EVPN RD/RT and symmetric-IRB
  **L3VNI**.  Onto VyOS the VLAN a VNI carries is not written
  either (see `/vxlan-vnis/vlan-id` above): bind the `vxlan` device
  to a `bridge` by hand

Which headers a LAG hashes on (`hash-policy`, under `interfaces bonding`, in either
form) the tree has no field for.
It is named in an `interfaces bonding hash-policy:` row of the job's Tier-3 list -- the LAGs,
never the value -- and the target hashes by its own default.  Up
to 0.8.2 the line was left out and nothing said it.

Deliberately deferred to [Tier
3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Routing protocols** — `protocols bgp` / `ospf` / `rip` / `isis`,
  and the same under a VRF's `protocols` (surfaced on the
  `dropped_tier3_sections` banner; not auto-rendered).  A protocol
  named as a setting of another (`redistribute bgp` under `protocols
  ospf`) is no section of its own
- **Firewall** — `firewall` rule-sets (auto-translating firewall
  policy across vendors risks subtly-permissive rules).  A rule-set in
  use on an interface or between zones, and a base chain with rules in
  force or a default of drop, make the job `partial`, onto every target,
  and a row says where.  Up to 0.9.0 they did not
- **NAT** — `nat source` / `nat destination`, and `nat66`
- **VPN** — the `vpn` node (IPsec and the like)
- **Policy** — `policy` route-maps / prefix-lists, the node at the
  top.  A section is named by its place in the tree, never by its
  word alone: the `policy` node of `qos` (a traffic policy) is the
  row `qos policy` below
- **Bridges** — `interfaces bridge`, VyOS to VyOS included.  A bridge
  puts its ports in one network, apart from the ports of every other
  bridge, and no output says so.  Each bridge that is not `disable`d
  has a row that names it and its ports (`member interface <name>`, or
  the older `bridge-group` of a port), and the job is `partial`:
  connect them on the target by hand, as the source does.  Where the
  target is a switch, that is a VLAN of its own for each bridge, or,
  for a bridge with `enable-vlan`, the VLANs its members name.  An
  address on the bridge or on a `vif` of it is in no output either, and
  the row names the interface.  (Forms: VyOS, "Bridge", 1.4, and the
  VyOS Support Portal's "Bridge Interfaces", read as search excerpts
  and not on the pages.)  ⚠️ Up to 0.8.2 no row said any of this, and
  the job could say `completed`
- **Everything else no reader takes** — each node in the top two
  levels that the parser does not read is a row of the banner, its
  path and never a name or a value under it: `service ssh`, `service
  dhcp-server`, `service dns`, `system syslog`, `system console`,
  `interfaces bridge`, `interfaces wireguard`, `qos interface`, `qos
  policy`, `high-availability vrrp`, `vrf bind-to-all`.  A line in no node
  this parser knows (a prompt pasted with the config, a node at the
  top whose word no VyOS configuration is seen to begin with) is
  counted in one row that shows none of its text; for a `set` form,
  by the lines as they were written.  What a node the parser reads
  holds that its reader does not take (a setting of an `interfaces
  ethernet` node) has no row of this kind.  A RADIUS or TACACS+ server
  under `system login` has one of its own (`system login radius server`)
  and makes the job `partial`; one of `disable` is said as a statement
  not in force.  ⚠️ Up to 0.9.0 neither had a row.
  Up to 0.8.2 each of these was dropped with nothing said.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § B, "A node's path".

If your migration involves these surfaces, plan to hand-translate
them or pair Netcanon with a complementary tool — see
[`../COMPARISON.md`](../COMPARISON.md).

## Real-world fixtures we've validated against

Provenance + per-fixture detail in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md).
Real `config.boot` files from the sources below (NOTICE.md lists
each), spanning three VyOS majors (1.3 / 1.4 / 1.5):

- **`cisagov/prescup-challenges`** (6 configs, MIT (SEI), VyOS
  1.4-rolling) — round-1 IPv4 / OSPF border + core (`pc5-round1-*`)
  and round-3b IPv6 / BGP routers (`pc5-round3b-*`, AS65001-65005;
  the `routere` capture is a dense 8-interface / 8-neighbor box)
- **`zhouleyan/wcni-kind`** (2 configs, Apache-2.0, VyOS 1.4-rolling)
  — `wcni-kind-gw0/gw1`, the two ends of one `vni 10` VXLAN tunnel
- **`scottlaird/vyos-parser`** (Apache-2.0, VyOS **1.5**) —
  `service snmp` (`community public`); 5 block-form NTP
- **`rapid7/metasploit-framework`** (BSD-3, VyOS **1.3**) — `service
  snmp` (`community ro` / `write`)
- **`Hou-dev/Vyos-Config`** (device output, no licence file) — a
  DHCPv6 prefix-delegation client
- **A forum.vyos.io paste** (an operator's share) — an SNMPv3 user

The round-tripping surface is interfaces + hostname + local-users +
NTP (bare + block form) + `interfaces vxlan` + `service snmp`;
OSPF / BGP / firewall are Tier-3, and every other node the parser
does not read is a row of the banner.  **Honest scope:** only **VRF**
round-trip remains validated by the synthetic kitchen-sink alone — a
2026-06 hunt found no permissive + curly-brace real capture carrying
`vrf name` (only GPL `vyos-1x` smoketests or unlicensed configs), so
VRF stays synthetic-validated.  A permissive real `vrf name` (and a
real set-form) capture are welcomed via
[`WANTED.md`](../../tests/fixtures/real/WANTED.md).

## Common gotchas

- **A route of a VRF is in its VRF, both ways.**  VyOS writes a
  route of a VRF under the VRF (`set vrf name <name> protocols static
  ...`, VyOS, "VRF"), and it is read from there and written there,
  a route of another vendor's VRF included.  A VRF that a route names
  and no instance declares — OS10 `management`, AOS-CX `mgmt` — is
  written after the declared VRFs, with a table id of its own; every
  VRF's table id is synthesised (`100` up), so set the ones the
  device needs.  ⚠️ Up to 0.7.7 a route under `vrf name <X>` was read
  as a route of the global table, onto every target VyOS included, in
  a job that said `completed`, and VyOS as a target wrote every route
  into its global table: re-check the routes of a VRF on a device
  migrated from or onto VyOS with an earlier release.
- **An NTP service bound to a VRF is left out and said.**  `set
  service ntp vrf <name>` (VyOS 1.4 and later; `set system ntp vrf
  <name>` on 1.3) binds the whole service to that VRF ("Bind the NTP
  service to the specified VRF instance", VyOS's NTP page), so every
  server of it is reached there, which the tree has no form for: the
  servers are not translated, and one `service ntp:` (or `system
  ntp:`) row of the Tier-3 banner counts them.  Add each on the
  target in its VRF.  `vrf default` is read as the global table, as
  it is for a next hop.  `system name-server` has no VRF on VyOS, and
  is read as before.  ⚠️ Up to 0.7.7 the VRF was not read, and the
  servers were written in the target's global table.
- **PPPoE, SSTP client and modem interfaces have their address nowhere.**
  `interfaces pppoe`, `sstpc` and `wwan` are not translated, nor is any
  other kind that states an `address` (`pseudo-ethernet`).  A row names
  each and the job is `partial`; one that is `disable`d has the row and
  holds nothing.  PPPoE under its port (`ethernet eth0 pppoe 0`), as
  releases up to 1.2 are remembered to write it, is said too
  (UNVERIFIED: VyOS's page says the form changed after 1.2 and does not
  print the older one).  ⚠️ Up to 0.9.0 the job could say `completed`.
- **A next hop in another VRF, or held `disable`, is left out and
  said.**  `next-hop <address> vrf <name>` (and `interface <name>
  vrf <name>`) looks the next hop up in
  another VRF (as the route-leaking and NAT examples of VyOS's "VRF"
  page write it; `vrf default` is the global table), which the tree
  has no form for: the route is left out, and one `protocols
  static:` row of the Tier-3 banner counts such routes.  A next hop that names the route's own
  table is read as the route.  `next-hop <address> disable` ("Disable
  the route via the specified next-hop IP address", VyOS, "Static")
  installs nothing, and is left out with a `disabled:` row that names
  it, as is `interface <name> disable`.
- **A route that rejects, takes its gateway from DHCP, is of a
  policy-routing table, goes over SRv6 segments, or states no next hop
  is left out and said.**  `reject` ("Emit an ICMP unreachable when matched",
  vyos-1x) answers the sender, which the tree's one discard — a
  route to `Null0`, which `blackhole` ("Silently discard pkts when
  matched") is read as — does not say; `dhcp-interface <name>`
  ("DHCP interface supplying next-hop IP address") has a gateway
  the config does not state; a route under `protocols static table
  <id>` ("Policy route table number") is in a table only policy
  routing sends traffic to; an IPv6 next hop's `segments` steer
  it over SRv6; and a `route <prefix>` block may hold no next hop.  The tree has a form for none of them: each is left
  out, and one `protocols static:` row of the Tier-3 banner counts
  each kind, and the job is `partial` (up to 0.9.0 it could say
  `completed`).  Write them on the target by hand.  ⚠️ Up to 0.7.7 each
  was dropped with nothing said, and a route with `segments` was
  read and written without them.
- **A user or community whose NAME holds white space is left out as
  a target.**  `user <name> {` and `community <name> {` are tag
  nodes, one word, so such a record is left out with a `/* review */`
  line (a user's names it; a community's does not, a community
  being a secret).  A password or SNMPv3 passphrase that holds a
  space is written in quotes; one that holds a `"` is left out, since
  VyOS refuses an embedded quote even escaped (vyos.dev/T1246) and a
  secret with its quote replaced is another secret.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **A host name or VRF name that holds white space or a `"` is
  written with `_` and `'` as a target**, the VRF at every place it is
  named, with a `review:` line.  A `"` in a description or the SNMP
  location or contact is written `'` (VyOS refuses one even escaped).
  An NTP or DNS server, the domain or a route's gateway that holds
  either is left out and said, the route whole.
- **An address the device makes itself is named, not translated.**
  `ipv6 address eui64 <prefix>`, of an interface or a `vif`: the config
  states a prefix, and the device makes the last 64 bits from its own
  hardware address, so no config has the address and another device
  would make another one. It is in no output. A row of the sections not
  translated names the interface and the prefix, and the job is
  `partial`: write an address on the target by hand. An ordinary
  address beside it is translated. A bridge's own is in the row of the
  bridge. (Form: VyOS 1.5, "Bridge", read as a search excerpt and not
  on the page.) ⚠️ Up to 0.9.0 nothing said it, in jobs that could say
  `completed`.
- **A review comment shows `*/` in a name as `* /`.**  VyOS ends a
  `/* */` comment at its first `*/`, so a name that held one (a source
  account left out for its password) would have ended the comment, and
  what followed was configuration.  The name in the comment is the
  source's name with that one change.
- **A review comment stands before a node.**  The parser VyOS reads a
  config with (`vyos1x-config`) makes a token of a `/* */` comment and
  takes one only at the start of a node or a leaf, so a comment before
  a `}` or at the end of the file fails the load, and with it the
  whole config.  A comment that no node follows in its block (the last
  local user of `login` left out, an SNMPv3 user left out) is written
  before the line that opens the block, which may then be empty (`login
  { }` loads).  ⚠️ Up to 0.8.2 it was written where the thing left out
  would have been, and nearly half the outputs of the committed inputs
  onto VyOS did not load, each in a job that was `partial`: translate
  such a config again.
- **QinQ (`vif-s`) is not translated.**  A `vif-s <id>` block is a
  service VLAN whose tag is 802.1ad, Ethertype 0x88a8 by default
  (VyOS, "QinQ (802.1ad)"), and its `vif-c <id>` blocks the
  sub-interfaces inside it; the tree has no form for an 802.1ad tag.
  The block is left out, with a row of the Tier-3 banner (`interfaces
  ethernet eth0 vif-s 1000: an 802.1ad service VLAN; it and its vif-c
  sub-interfaces are not translated`).  ⚠️ Up to 0.7.7 it went with
  nothing said.  A source's sub-interface of two 802.1Q tags (IOS-XE
  and IOS XR `second-dot1q`, EOS `inner`, Junos `vlan-tags`) has no
  form here either: it is left out, with a `/* review */` comment line
  before a node, and the job is `partial`.  ⚠️ Up to 0.8.2 it was
  written as a `vif` of its outer tag, which takes that VLAN's
  single-tagged frames, and the units of one outer tag were one `vif`
  written once for each, which VyOS does not load; translate such a
  config again.  A `vif 0` is left out with its
  addresses, and a row names it (`interfaces ethernet eth0: vif 0 --
  not one 802.1Q tag and at most one inner tag, so the sub-interface
  is not translated`): VID 0 is a priority tag and no VLAN (IEEE
  802.1Q).  ⚠️ Up to 0.7.7 it was a sub-interface of tag 0 on
  every target that writes a tag.
- **VLANs are `vif` sub-interfaces.**  There is no VLAN database — a
  tagged VLAN is `interfaces ethernet ethN vif <vid>`, modelled as an
  `ethN.<vid>` interface.  A switch-source's per-port VLAN membership
  drops (declared `unsupported`).  Onto another vendor a `vif` goes
  where its port goes, with its number (`Ethernet1.54`).  ⚠️ Up to
  0.7.7 a `vif` was written onto its parent port — and a translation
  from VyOS to VyOS lost it with its addresses; translate such a
  config again.  ⚠️ Up to 0.7.7 a `vif` under a **bond** was not
  read at all, and a bond printed in the block form had no members:
  translate a config with a bond again too.
- **Onto VyOS a sub-interface is named by its tag.**  `vif 200` is
  VLAN 200 whatever the source called the unit, so a Junos `unit
  100 vlan-id 200` is `eth1.200`.  An entry in `port_rename_map`
  that names such a unit `eth1.100` gives it VLAN 100: the job warns
  and the output has a `/* review */` line before the `vif`.  A
  Q-in-Q unit is named by its outer tag, its inner tag listed as a
  loss, so the units of one service VLAN on a port are one name, which
  the job lists; no such unit is written (above).  A VLAN map that
  gives VLAN 200 another id renumbers the `vif` with it, and what names
  it; up to 0.8.2 the output kept `vif 200`, under a comment line.  See
  "What a VLAN map does to the VLAN's interface" in
  [`CAPABILITIES.md`](../CAPABILITIES.md).  ⚠️ Up to 0.7.7
  every such unit was written with its unit number, a VLAN it is not
  tagged with; translate such a config again.
- **`protocols bgp` / `protocols ospf` are SHARED with Junos.**  Both
  VyOS and Junos use `set protocols …`, `set system host-name` and
  `set firewall`, so a set-form text is told apart by its interface
  names and its other lines (above), never by those.  A short paste
  of nothing but shared lines is detected as no codec, or as Junos;
  pick **VyOS as the source vendor** then.
- **Curly-brace vs set-form.**  Either input works — `config.boot`
  (curly-brace) is the native form; `show configuration commands`
  (set-form) is converted up front, and a set form, as VyOS prints it
  or with every value bare, is read as the same tree as its braces.
  A quoted name is the name without its quotes in either form.  A
  set-form line that opens a quoted value and does not close it is
  refused in words, naming the line and quoting nothing of it: the
  set form is read a statement a line, so the lines after it would
  be read as statements of their own (up to 0.8.2 they were).  A
  word that ends with the quote a value opened with closes it, so
  `'Bob's link'` is one value.
  Distinct from the `juniper_junos` codec, which owns the Junos
  set-form.  ⚠️ Up to 0.7.7 a set form's `system name-server` and
  `system domain-name` were lost, and a tag value the line ends at --
  quoted in VyOS's printout, `set system ntp server
  '0.pool.ntp.org'` -- kept its quotes on every target: translate
  such a config again.
- **A node with nothing under it is printed on one line.**  VyOS
  writes `server time1.vyos.net { }`, `loopback lo { }` or `disable
  { }` for a node that holds nothing; such a line is read as a block
  that opens and closes (`disable { }` as the leaf `disable`), the
  reading the set form gives the same path.  ⚠️ Up to 0.7.7 it was
  read as a word with ` { }` in it: an NTP server's name came out with
  its braces, and an empty loopback, `vif` or `next-hop` was lost;
  translate such a config again.
- **A set line nested more than 64 levels deep is a parse failure.**
  A real path is a dozen words.  Set-form input is written out as
  nested blocks before it is read, each level indented once more, so
  what a line becomes grows with the square of its depth; the
  characters of those blocks are held to the server's config size
  limit (`text`).  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § H.
- **No VyOS device can be declared.**  No VyOS model family or
  target profile ships: a VyOS job pairs no ports by position, and
  the device pickers offer no VyOS model.
- **VRF table ids are synthesised.**  Render emits a deterministic
  `table <id>` per VRF (`100 + sort-index`); the source table id is
  not preserved.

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
