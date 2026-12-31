# Aruba AOS-CX — What works for me?

If you operate modern Aruba (AOS-CX) switches — the 6300 / 6400 /
8320 / 8325 / 8400 class — and want to know what Netcanon does for
you, this is the page.

## TL;DR

- **`aruba_aoscx`** — `show running-config` text **bidirectional**
  (parse AND render).  **Certification: certified.**

AOS-CX is the modern Aruba NOS, **distinct from the legacy
`aruba_aoss`** (ProVision / AOS-Switch) codec — different grammar,
different codec, different `CapabilityMatrix`.  The codec targets the
AOS-CX 10.x surface: L2 switchport + VLAN port membership, `interface
lag N` LAGs, VRFs with their RD and route-targets, `active-gateway`
anycast (the VSX / EVPN distributed gateway), VXLAN L2VNI bindings
and the symmetric-IRB L3 VNI of a VRF.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- `hostname`
- Interfaces — name, description, enabled state, MTU, IPv4 + IPv6
  addresses (a link-local one as `ipv6 address link-local
  <address>/<length>`, the word ahead of the address), VRF binding,
  and `ip mtu`, the IP MTU.  AOS-CX's IP MTU
  stays 1500 under a raised `mtu` unless `ip mtu` says otherwise
  (HPE: `ip mtu` "Default: 1500"), so a port with `mtu 9198` alone
  is an IP MTU of 1500 on every target, and a port another vendor
  sends jumbo IP packets on is written `ip mtu` here.  ⚠️ Up to 0.7.7
  `ip mtu` was not read: a VLAN interface's `ip mtu 9198` was an IP
  MTU of 1500 on every target.  See the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md).
  A VLAN interface and a sub-interface are written `ip mtu` alone:
  HPE's command reference has `mtu` for a port.  ⚠️ Up to 0.8.2 both
  were given an `mtu` line too, and one with no IPv4 address had that
  line only.  A size over 9198, the most AOS-CX takes for either (the
  9216 of an NX-OS port, say), is written as 9198 under a `! review:`
  line that names the source's, and the job is `partial`; up to 0.8.2
  it was written as it stood.
  A VLAN interface (`interface vlan N`) and a loopback are up unless
  they say `shutdown`; a port, a LAG, a sub-interface of either,
  `interface mgmt` and `interface vxlan` are down unless they say
  `no shutdown` (for a sub-interface that is the parser's reading:
  what the switch makes of one that states neither is not
  established here).  AOS-CX prints the
  state of each of the latter whichever it is, and prints none under
  a VLAN interface that is up (inferred from its printout and HPE's
  own templates).  ⚠️ Up to 0.7.7 every VLAN interface was read as
  shut, and written so onto every target.  A VLAN interface is one
  by either spelling the switch prints: `interface vlan 101`, and
  `interface vlan101` as AOS-CX 10.03 prints it (every VLAN
  interface of the running-configs in HPE's validated reference
  design for AOS-CX VRRP, ERPS and DCI, on TL.10.03.0001CP).
  ⚠️ Up to 0.8.2 the second was no kind of interface: it was read
  as down, and written `shutdown` onto every target under the name
  `vlan101`.  The management port's
  address (`ip static <address>/<length>` under `interface mgmt`,
  the form the switch prints and HPE's hardening guide for AOS-CX
  10.x gives) is read as the port's address.  The port is read as in a
  VRF `mgmt`, and its `default-gateway` (IPv4 or IPv6) as the default
  route of that VRF; see "The management port's VRF is not in the
  config" below.  A `default-gateway` of any other form, or under another
  interface, is a row of `dropped_tier3_sections` (`interface
  default-gateway: ...`), as an `ip static` of any other form is.  Its
  `ip dhcp` is read as
  the port's DHCP client, as a VLAN interface's is; under another
  interface `ip dhcp` is a row.  The rows of `ip dhcp`, `ip static` and
  `default-gateway` hold the job `partial`, since the interface has no
  address, or no gateway, in the output (⚠️ up to 0.9.0 the job could say
  `completed`).  Onto AOS-CX the
  management port is written `ip dhcp` if it takes its address from DHCP,
  and otherwise its first IPv4 address
  as `ip static`, from any vendor; any other address is a `!`
  comment line with `review:`, and the job is `partial`.  ⚠️ Up to
  0.8.2 the address, the gateway and `ip dhcp` were dropped with
  nothing said, and onto AOS-CX the management port's addresses
  were written `ip address`, a form no HPE page found shows there.
- L2 switchport — access / trunk mode, access-VLAN, trunk allowed-VLAN
  list, trunk native VLAN, `lag` membership
- VLANs — ID, name, description, tagged/untagged port lists, and an
  address held on the VLAN record (see Common gotchas).  A line of
  several (`vlan 20-22,30`) is each of them, with the name and the
  description below it; a later `vlan 21` says something of VLAN 21
  alone, and a part of the list that names no VLAN has a row and the job
  is `partial`.  ⚠️ Up to 0.9.0 such a line declared no VLAN, and the job
  could say `completed`
- A VLAN out of service — `shutdown` below its `vlan` line, read and
  written.  A VLAN that another platform has suspended is written with it
  too, but for VLAN 1, which gets a `! vlan 1 -- review:` line and makes
  the job `partial`: no page read says whether AOS-CX shuts it.  ⚠️ Up to
  0.9.0 the line was not read, and the VLAN was in service in the output
- Static routes — of the global table and of a VRF (`ip route
  <destination> <next hop> [distance <n>] [vrf <name>]`, and `ipv6
  route`; see Common gotchas).  ⚠️ Up to 0.7.7 a route of a VRF was
  read as a route of the global table, and written so onto every
  target: the management default route (`vrf mgmt`) was the
  switch's default route.  Look for one in an old output.  A
  route that discards (`nullroute`) is read and written; one of
  `reject` is left out and said (see Common gotchas).
- The VRF `default` is the global table: a port of it (`vrf attach
  default`) is in no VRF in the output, as a route of it was before.
  An `rd`, route targets or a VNI stated for it are not translated, and
  a row says so and holds the job `partial`.  The port `mgmt` is in VRF
  `mgmt` with no line, so one stated in the global table, here or on
  another platform (`vrf default` on an EOS `Management1`), is written
  with `vrf attach default`; from another platform a comment line says to
  check whether AOS-CX takes it.  ⚠️ Up to 0.9.0 the port was in a VRF of
  its own
- VRFs — a `vrf <name>` stanza, with its `rd <value>` and its
  `route-target import|export|both <value> evpn` lines, as HPE's
  *AOS-CX 10.06 VXLAN EVPN Guide* prints them (`vrf VRF1` / `rd
  65001:1` / `route-target export 65001:1 evpn` / `route-target
  import 65001:1 evpn`).  `both` is an import and an export.  Any
  other line of the stanza is counted in a `vrf:` row.  As a
  target, `rd auto` is not written (HPE prints it for an EVPN VLAN,
  and a VRF's rd as a value): the VRF gets a comment line in its
  place, and the job is `partial`.  A MAC-VRF of another vendor
  (EOS `router bgp` / `vlan N`, Junos `instance-type mac-vrf`) is
  written as its name, and its RD and route-targets, an EVPN
  instance's, are left out under a comment line.  ⚠️ Up to 0.8.2
  only the name was read or written, and nothing said the rest
  was lost
- The L3 VNI of a VRF (symmetric IRB) — `vni <N>` / `routing` /
  `vrf <name>` under `interface vxlan 1` (the same guide).  A VRF
  the config does not declare is made.  An L3 VNI of the default
  VRF (`routing` and no `vrf`), a VNI that names a VRF without
  `routing` or that holds a VLAN as well, and a second L3 VNI of
  one VRF are each said in an `interface vxlan:` row and not
  translated.  As a target, a VNI the source gives both a VLAN and
  a VRF (NX-OS carries an L3 VNI on a VLAN of its own) is written
  as the L3 VNI, with the VLAN's binding in a comment line: an
  AOS-CX VNI is a VLAN's or a VRF's.  ⚠️ Up to 0.8.2 no L3 VNI was
  read or written, and nothing said so
- A VNI's static VTEP peers — `vtep-peer <address>` under `vni <N>`
  (the same guide: the command "Adds a VTEP peer to a VNI") — are
  its flood list, read in order and written after its `vlan` line.
  A peer that is not an IPv4 address is a comment line in its place,
  and the peers of a VNI that binds no VLAN are said in an
  `interface vxlan:` row.  ⚠️ Up to 0.8.2 a `vtep-peer` line was
  counted among the lines not read, and no flood list was written:
  a VyOS `remote` or an NX-OS `peer-ip` was lost onto AOS-CX
- The domain, the resolvers and the time servers — `ip dns
  domain-name <name>`, `ip dns server-address <address>` and `ntp
  server <host>` of the `default` VRF, read and written (HPE's AOS-CX
  command reference; the pages are cited in
  `netcanon/migration/codecs/aruba_aoscx/management_plane.py`).  The
  NTP client "is disabled by default", so a time server is read only
  where `ntp enable` is stated, and is otherwise left out and said
  (`disabled: ntp server`).  A server of another VRF (`ip dns
  server-address <address> vrf <name>`, every server under `ntp vrf
  <name>`) is left out and counted in a row: the tree holds no
  server's VRF.  A domain that a `default`-VRF `ip dns domain-list`
  overrides is not read (HPE: with a domain list "the domain name
  defined with this command is ignored").  A time server's poll
  options are not kept, and its `key` and `prefer` are said in a row.
  As a target, AOS-CX takes six resolvers, each by its address, and
  eight time servers (HPE's "up to six" and "up to eight"); what it is
  not given is a `! review:` line, and the job is `partial`.  ⚠️ Up to
  0.7.7 none of the three was read or written: an AOS-CX config's
  domain, resolvers and time servers were rows of the sections not
  translated, and a tree from another platform lost them onto AOS-CX
  under the unsupported banner.
- The time zone — `clock timezone <name>`, a name of the tz
  database, which the switch prints in lower case: two committed
  inputs (HPE's own design configurations) print `clock timezone
  america/los_angeles`.  The last such line is the zone, given back
  the database's case (`America/Los_Angeles`), and the renderer
  writes it in lower case.  A value that is not such a name (`pdt`)
  is a row and no zone.  HPE's command reference was not read for
  this: whether a switch takes every name of the database, UTC's
  included, and in what case, is not established.  Onto IOS-XE,
  NX-OS and AOS-S, which take an offset and no name, a zone that is
  not one offset all year is a comment line that holds the job.
  ⚠️ Up to 0.8.2 the line was a row, and a zone from any other
  platform was in no AOS-CX output.

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- LAGs (`interface lag N`, reconciled with cross-vendor names like
  `Port-channel<N>` / `ae<N>`)
- SNMP v2c communities + v3 USM (communities, location, contact, v3
  users, trap hosts).  A community is read-only unless its context says
  `access-level rw`; one with a `view` is left out, with a row.
  The switch enables SNMP on no VRF until `snmp-server vrf <name>`
  names one (HPE, AOS-CX SNMP/MIB Guide of 10.13, "Configuring SNMP",
  and the AOS-CX 10.01 command reference, `snmp-server vrf`, as their
  text is indexed: the pages refuse an automated read), and the tree
  holds no VRF for it: every output answers a community or a user, and
  sends a trap, in the global table.  So the communities, the SNMPv3
  users and the trap hosts are read only where a line names `default`;
  where the lines name only other VRFs a row counts them (`snmp-server
  community`, `snmp-server vrf`); and where no line names a VRF each
  is left out and listed as `disabled: snmp-server community`,
  `disabled: snmpv3 user` or `disabled: snmp-server host`, a row that
  names none of them.  The location and the contact are read in each
  case.  An AOS-CX output writes `snmp-server vrf default` before its
  communities, users and trap hosts.  `snmp-server snmpv3-only` has the
  switch accept SNMPv3 messages only: the communities are left out, and
  a row counts them.  As a target, an output with no community writes
  that line itself.  While no other community is there AOS-CX answers a
  built-in one, `public`, read-only and to every host (HPE, AOS-CX
  SNMP/MIB Guide of 10.14, `snmp-server community`, as its text is
  indexed).  The command is one of 10.10 and later: **an earlier
  release refuses the line, and `public` answers still.  Configure a
  community of your own there, which takes its place.**  Whether v1 and
  v2c traps are sent under the line is on no page found: an output with
  such trap hosts and no community asks you to check that they arrive,
  and the job is `partial`.  ⚠️ Up to 0.8.2 the lines were
  passed over: a switch that answered no one came out on every target
  as one that answers, and an AOS-CX output answered no one.
- Local users — named AOS-CX `group` (administrators / operators /
  auditors / custom) + `password ciphertext` blob.  Onto AOS-CX an
  account that holds no password is not written: a `!` comment
  line with `review:` names it, and the job is `partial`
- VXLAN — VLAN↔VNI binding (`interface vxlan 1 / vni <VNI>` with
  nested `vlan <VLAN>`).  A VTEP that is down (`shutdown`, or no
  `no shutdown`) carries none of its VNIs: it is left out with
  them, and said in a `shutdown: interface vxlan <N>` row.  ⚠️ Up
  to 0.7.7 its state was not read, and the VNIs of a shut VTEP
  were written onto every target that writes an overlay, onto
  AOS-CX under `no shutdown`.  As a target, AOS-CX writes the VTEP
  as `interface vxlan 1`, whatever number the source gave it:
  every committed AOS-CX input numbers it 1, and whether a switch
  takes another number is not established.

> **Management-plane caveat.**  When AOS-CX is the **target**, the
> codec renders no `logging` / `dhcp-server` / `radius-server` config
> (the domain, the resolvers, the time servers and the time zone are
> written; see above) — those surfaces
> are declared `unsupported` (the live validation report flags the
> loss rather than reporting `severity: ok`).  See
> [What we don't do](#what-we-dont-do).

## L3 redundancy: active-gateway anycast

AOS-CX models the VSX / EVPN distributed gateway as `active-gateway`
under the SVI — an Arista-VARP-style anycast (a stable IP present on
every switch, no group ID):

```text
interface vlan 100
    ip address 10.1.100.2/24
    active-gateway ip mac 12:01:00:00:01:00
    active-gateway ip 10.1.100.1
```

Canonical mapping:

- `active-gateway ip <vip>` goes on the first IPv4 address of the
  interface whose network holds it
  (`CanonicalIPv4Address.virtual_gateway_address`), one gateway an
  address, and is written after that address.  A second gateway of
  one address, a gateway no address holds, or a word that is not an
  IPv4 address is an `interface active-gateway ip:` row.  ⚠️ Up to
  0.8.2 the last such line went on the interface's first address,
  whatever its network.
- `active-gateway ipv6 <vip>` goes on the first global IPv6 address
  of the interface whose network holds it
  (`CanonicalIPv6Address.virtual_gateway_address`), and is written
  after that address.
- `active-gateway ip mac <mac>` lands on
  `CanonicalIntent.anycast_gateway_mac`, the one MAC the tree holds
  for every virtual gateway of a device; where no interface states
  one, the first `active-gateway ipv6 mac <mac>` does.
- A gateway is written with its address's own MAC where the tree
  holds one (a Junos unit states one a family), else the switch's,
  IPv4 and IPv6 alike.  AOS-CX states the MAC under the interface,
  one a family, so a second MAC on one interface is not written: the
  first is, and a `! review:` line says so.  A gateway the source
  gives no MAC is written under a `! review:` line, and the job is
  `partial`: HPE's [`active-gateway`](https://arubanetworking.hpe.com/techdocs/AOS-CX/10.17/HTML/vsx/Content/VSX_cmds/act-gat-10.htm) examples set the MAC
  beside each address, and whether the switch takes a gateway with
  none is not established.  ⚠️ Up to 0.8.2 the per-address MAC was
  not written, so every gateway from Junos was written with no MAC
  line, and nothing was said.

An IPv6 gateway that no global address of its interface holds (a
link-local one included), a second IPv6 gateway on one interface, a
word that is not an IPv6 address, and an `active-gateway` MAC that
is not the switch's are each a row of `dropped_tier3_sections`, one
a kind, naming the first three interfaces and counting them all
(`interface active-gateway ipv6: ...`, `interface active-gateway
mac: ...`).  ⚠️ Up to 0.8.2 `active-gateway ipv6` was not read: it
was a row, and the gateway reached no target, AOS-CX included.

This co-exists with — and is the inverse of — classic FHRP: **VRRP**
(`vrrp <vrid> address-family ipv4|ipv6` under an interface, the
group's statements one level deeper, to `exit`) is read from an
AOS-CX source: a group's addresses (the `primary` first), its
`priority`, and whether it is up.  Onto AOS-CX no group is written
(`unsupported`); the `active-gateway` anycast surface IS the
supported distributed-gateway path.  A family is down until its
block says `no shutdown`, and the switch runs no group without
`router vrrp enable` at the top: every group in use in HPE's
validated reference design for AOS-CX VRRP states both, which is
evidence of the defaults rather than HPE's sentence.  A family that
is down, or of a switch with no such line, is left out and said in
a `disabled:` row.  Any other statement of a block (`preempt`,
`timers`, `version`, `track` and the like) is named by its keyword
in a row (`interface vrrp address-family preempt: ...`), never its
value, and the group is translated without it; what the tree holds
for those (preempt on, an advertisement each second) is RFC 5798's
default, not read from an HPE page.  The two families of one VRID
are one group; where they state a priority each, the ipv4 family's
is kept and a row says so.  A `vrrp` line of another form (a VRID
outside 1-255) is a row (`interface vrrp: the VRRP groups of 2
interface(s) (vlan10, vlan20) that are not a ... block are not
translated`).  The lines indented below a `vrrp` line are the
group's.  ⚠️ Up to 0.8.2 a group
was lost from an AOS-CX source with nothing said, and a group's
`shutdown` was read as its interface's: a port with a group held shut
came out shut.

## Lossy paths

- **`/lags/lag/mode`** — `lacp mode` is written under a LAG
  interface the tree holds, so AOS-CX to AOS-CX keeps it; a source
  whose LAG is only a bundle under another vendor's name loses it.
- **`/routing-instances/instance/instance-type`** — AOS-CX writes a
  routing instance as `vrf <name>`, so a MAC-VRF comes out a VRF
  (its RD and route-targets are left out, under a comment line).
- **`/vxlan-vnis/{mcast-group,udp-port}`** — the VTEP, its VLAN↔VNI
  bindings and a VNI's static peers are written, but not a VNI's
  multicast group or a UDP port other than 4789.
- **`/routing/static-route/description`** — render emits destination +
  next-hop only; the static-route name / description drops.
- **`/interfaces/interface/config/type`** — AOS-CX declares no IANA
  ifType; the codec infers it from the name shape (`1/1/1` →
  ethernetCsmacd, `vlan N` or `vlanN` → l3ipvlan, `lag N` → ieee8023adLag,
  `loopback N` → softwareLoopback, `vxlan N` → tunnel).
- **`/local-users/user/privilege-level`** — the named `group` maps to
  numeric privilege (administrators → 15, else → 1) for cross-vendor
  targets; the named group round-trips losslessly same-vendor.  The
  `password ciphertext` blob is AES-encrypted with the device key
  (portable same-device only) — cross-vendor migration requires
  re-keying: such an account is left out on every other target, with
  a review line that names it.  The keyword decides, not the value's
  shape: `ciphertext` is ciphertext whatever it looks like (a
  published capture holds a placeholder word there), and `plaintext`
  is a password as typed, which arrives on every target that takes
  one (not Junos or OPNsense).
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  It is written as it stands only from a
  config of AOS-CX.  From another platform the account is given `group
  administrators` at privilege 15 and `group operators` below it,
  chosen from the privilege level; the source's role is not carried.
  An account at a level from 2 to 14 is in `operators` too, declared at
  `/local-users/user/privilege-level/from-2-to-14`.
  An account in a user group the source config defines is written
  under a `review:` line onto AOS-CX, since what the group grants is
  not translated, and the job is `partial`.
- **`/snmp/v3-user/auth-passphrase`** — `auth-pass ciphertext <blob>`
  claims the value is encrypted under this switch's key, so a key
  another device encrypted or localised is refused with its user (a
  `!` comment line in place of the user); a source passphrase is
  written through `auth-pass plaintext`, which the switch encrypts
  itself.  Re-key users refused this way on the target.
- **`/snmp/v3-user/priv-protocol`** — HPE's `snmpv3 user` takes `priv`
  `des`, `aes` (AES-128), or since AOS-CX 10.13 `aes192` or `aes256`,
  and `auth` `md5`, `sha`, or since 10.13 `sha224`, `sha256`, `sha384`
  or `sha512`.  Each protocol is written and read as the switch names
  it (an output from another platform is stamped 10.13).  AOS-CX has
  no 3DES: a user of it is a `!` comment line with `review:` in place
  of the user, and the job is `partial`.  ⚠️ Up to 0.8.2 every
  authentication protocol but MD5 was written `sha`, every AES `aes`
  and 3DES `des`: a user keyed with another hash, which authenticates
  no manager, or encrypted with a weaker cipher, in a job that said
  `completed`.  MD5 and SHA-1 give a key shorter than AES-192 or
  AES-256 takes, and SHA-224 one shorter than AES-256's; the two
  methods of extending it in use (Cisco's
  and the AES draft's) do not decrypt each other's users; no HPE
  page found says which AOS-CX uses, so a user from another platform
  with such a pair is written under a `!` comment line that asks for
  a check on the device, and the job is not held.
- **`/snmp/v3-user/group-access`** — AOS-CX's `snmpv3 user` carries no
  group: the line ends with `access-level ro` (the user reads) or
  `access-level rw` (it reads and writes), and a user given no MIB
  view reaches every object (HPE, AOS-CX SNMP/MIB Guide of 10.13 and
  10.16, `snmpv3 user`).  A user whose group reads every object is
  written `ro`, one whose group writes it `rw`; `rw` writes only the
  objects the switch lets SNMP set.  A user whose group grants it no
  access, or whose grant the source states in no form the tree
  carries, is written `ro` under a `!` comment line with `review:`,
  and the job is `partial`.  As a source, `ro` and `rw` are read as
  the two grants; a line with no level states none (no guide says
  which a user has by default), and neither does a user given a view,
  whose `view` line is a row of what is not translated.  Up to 0.8.2
  no level was written, and a user whose group wrote could not.
- **SNMPv3 users the switch admits** — which users an AOS-CX switch
  admits is a setting of the whole switch, `snmpv3 security-level`:
  at its default, `auth-privacy`, only a user with authentication and
  privacy; at `auth`, one with authentication alone too (HPE, AOS-CX
  command reference, `snmpv3 security-level`, as its text is indexed:
  the pages refuse an automated read).  The output does not change
  that level, and the parser does not read it.  So a user with no
  privacy is written as the source holds it, under a `!` comment line
  with `review:` that says the switch disables it until the level is
  `auth`; a user with no authentication, or with a protocol and not
  its key, or with a privacy key and no privacy protocol, is such a
  line in place of the user.  Each is said in the job's warnings and
  the job is `partial`.  ⚠️ Up to 0.8.2 a user with no authentication
  was left out with no line, a user with a protocol and no key was
  written with an empty slot after `auth-pass plaintext` or
  `priv-pass plaintext`, and a privacy key with no protocol was
  dropped, in jobs that said `completed`.
- **Trap hosts (`/snmp/trap-host/v3-user`)** — a host is one line
  (HPE, AOS-CX SNMP/MIB Guide, `snmp-server host`, as its text is
  indexed): `snmp-server host <address> trap version v2c community
  <community>` for a host sent v1 / v2c traps, with the community its
  source sends it, and `snmp-server host <address> trap version v3
  user <user>` for one sent SNMPv3 notifications as a user.  The v3
  line states no level: the switch sends at the level of the user's
  keys, so such a host is written only beside a user the output writes
  at the host's own level (`priv` with a privacy protocol, `auth`
  without), and read back at that level.  Whether a host line's
  community is also one the switch answers queries with is not
  established; the switch's own communities are `snmp-server
  community` lines.  The tree does not say whether a host is sent v1
  or v2c, nor its port or its VRF: the output writes v2c to the
  default port in the default VRF, and as a source a line that names
  a port or a VRF is not read (a row), nor is a v1 or v3 `inform`
  line (SNMPv1 has no inform, and an SNMPv3 one is sent as a user
  of the receiver's engine, which the tree does not hold), a line
  with no community, or a `version v3` line whose user no
  `snmpv3 user` line states.  An `inform version v2c` line (the host
  acknowledges an inform and the switch sends it again until it
  does) is a host sent informs, written `snmp-server host <address>
  inform version v2c community <community>`; up to 0.8.2 a v2c or v3
  one was read as a trap host.  A host at another
  level, of a user the output does not write, that is not an IP
  address, with no community, or past the thirtieth (the most AOS-CX
  takes) is a `!` comment line with `review:`, and the job is
  `partial`; a second host line for one address is written under a
  `!` comment line that asks for a check on the device.  ⚠️ Up to
  0.8.2 every `snmp-server host` line was a row, and no trap host was
  written.
- **`/vxlan-vnis/source-interface`** — AOS-CX states the VTEP source
  as an IPv4 *address* (`interface vxlan 1 / source ip <X>`), not an
  interface name like NX-OS / Arista, so the interface is not written:
  the address is.  Read back, the VTEP's source interface is the one
  interface whose first address that is (none where no interface, or
  more than one, has it first), and EOS, IOS-XE (CLI), NX-OS and Junos
  name that interface.  From a source that names an interface, the
  address is that interface's first; where the source gives it none,
  or one that is not IPv4, the `source ip` line is a comment line that
  says why and the job is `partial`.  ⚠️ Up to 0.8.2 the address was
  kept where the interface name goes: EOS, IOS-XE and NX-OS wrote
  `source-interface 10.255.0.1`, the sanitiser left a public address
  as it was, and from a source that names an interface the `source
  ip` line was left out with nothing said.
- **`/system/raw-sections/version-banner`** — the `!Version
  ArubaOS-CX <release>` banner + management-plane service footer
  (`ssh server`, `https-server`, `clock` other than `clock
  timezone`, `spanning-tree`) is discarded on parse; a synthesised banner is emitted on render.
- **`/interfaces/interface/{dhcp-client,dhcp-client-v6}`** — the codec
  reads and writes `ip dhcp` on the management port and on a VLAN
  interface, `ipv6 dhcp` on a VLAN interface, and `ipv6 address
  autoconfig` on a VLAN interface and on a routed port.  On another
  interface the client is left out, a row of the job names it, and the
  job is `partial`.  HPE's guides, read as search excerpts and not on the
  page, give the limits the output keeps to:
  - `ip dhcp` on one VLAN at a time (10.13; 10.17 takes several) and
    `ipv6 dhcp` on one (10.15 and 10.16): the first VLAN interface of the
    output that is not shut down has it (the first of all, if each is),
    and a `! review:` line on each other names the one that has.  The two
    are counted apart.
  - `ipv6 dhcp` wants a link-local address: `ipv6 address link-local` is
    written ahead of it, unless the interface states one of its own.
  - at most 15 addresses from `ipv6 address autoconfig` (10.10): each
    further interface has a `! review:` line.
  - a client beside a static address is not written, and a `! review:`
    line asks you to choose one.  `autoconfig` counts a stated link-local
    address too: HPE says that stating one "turns off
    auto-configuration", and not of what.
  - a port that is switched, in a LAG or has sub-interfaces has a
    `! review:` line in place of the client.

  Each such line holds the job `partial`.  **Check a client on an
  interface that is in a VRF:** it is written below `vrf attach` with no
  `! review:` line, and no page found says whether the switch takes the
  two together.  A config from AOS-CX itself
  keeps every client its switch printed, but for a DHCP client beside a
  static address, which has the line there too.  **Check VLAN 1 on a 6000, 6100
  or 4100i:** `ip dhcp` is on there by default, so by the one-VLAN limit
  the switch may refuse it on another VLAN until you enter `no ip dhcp`
  under `interface vlan 1`; no page found says so either way, and the
  output has no line for it.  ⚠️ Up to 0.9.0 no output had a client off
  the management port, nothing named it, neither IPv6 line was read, and
  the job could say `completed`.

## What we don't do

**Surfaces AOS-CX render drops** (declared `unsupported` so the loss
is visible, not silent):

- **Management plane** — syslog servers, DHCP server pools, RADIUS
  servers (host + secret), and SNMP enabled on a VRF other than
  `default` (`snmp-server vrf <name>`: a row, see the SNMP bullet
  above).  The domain, the resolvers, the time servers, the time
  zone and the SNMP trap hosts are translated (see What translates
  well and the trap hosts above).
- **VRF description** — a `vrf <name>` stanza is read and written
  for its `rd` and its `route-target ... evpn` lines only
- **VRRP** (FHRP) as a target — no group is written, and so no field
  of one: its virtual IPs, tracked interfaces and virtual MAC.  From
  an AOS-CX source a group's addresses, priority and state are read,
  and what else it states is a row (see the anycast section above).
  Nor is a
  gateway's own MAC, IPv4 or IPv6, where it is not the switch's one
  MAC (a Junos source states one a unit)
- **Tunnels** (`interface tunnel <n>`) — not modelled.  From an
  AOS-CX source the interface is read for its address, and its mode
  (`tunnel mode ...`), source and destination are named in an
  `interface tunnel:` row; it is written with its address alone.
  Onto AOS-CX a tunnel of another vendor is not written, and the job
  says so and is `partial`.  ⚠️ Up to 0.8.2 the mode and ends were
  lost from an AOS-CX source with nothing said, and this page said a
  tunnel of another vendor was written as a plain interface
- **DHCP server pool fields** — no pool is written, so neither is its
  range, its interface, its gateway, its DNS servers, its domain or
  its lease
- **Per-port voice VLAN**, and **the sub-interface that takes a
  port's untagged frames** (IOS-XE `encapsulation dot1Q <n> native`)
- **VXLAN control plane** — per-VLAN L2VNI RD/RT (almost always
  `auto`-derived) and EVPN Type-5 routes; the L2 VLAN↔VNI binding
  and the symmetric-IRB L3 VNI of a VRF ARE supported

Which headers a LAG hashes on (`hash l4-src-dst` and the like, under `interface lag`) the tree has no field for.
It is named in an `interface hash:` row of the job's Tier-3 list -- the LAGs,
never the value -- and the target hashes by its own default.  Up
to 0.8.2 the line was left out and nothing said it.

Deliberately deferred to [Tier
3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Routing protocols** — `router bgp` (incl. the EVPN
  address-family) / `router ospf` (surfaced on the
  `dropped_tier3_sections` banner; not auto-rendered)
- **ACLs** — standard / extended.  One in use (`apply access-list`)
  makes the job `partial`, onto every target, and a row says where.  Up
  to 0.9.0 it did not
- **QoS** — `class` / `policy` / `apply qos`
- **VSF** — a CX 6100's, 6200's or 6300's stack lines (`vsf member` with
  its `type` and `link` lines, `vsf secondary-member`, `vsf
  split-detect`): each line is a row of the
  `dropped_tier3_sections` banner.  The stack itself is declared as
  the deployment of a model family, which makes its port names right
- **NAT** — AOS-CX does not host typical edge NAT

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`vsx`, `evpn`, `ip dns`, `ip prefix-list`, `ssh server`,
`spanning-tree priority`, `tacacs-server host`),
never a value; one row a kind, however
many lines it has.  A RADIUS or TACACS+ server (`radius-server host`,
`tacacs-server host`, `aaa group server`) also makes the job `partial`:
no output has it, and it says who can log in.  A `logging` line's row is the word alone, since
AOS-CX takes a syslog server's host name right after it.  That
includes the forms of a command the parser
reads only in one form or only once: an `ntp server` line with a
tail HPE does not list, an `ip dns` line of another VRF's domain or
of a host, a `vlan` line of
an id no switch has (`vlan 5000`), a `vrf` line with
more than a name, an `snmpv3 user` line with no `auth`, a `user` line
with no `password`, a second `hostname`,
`system-location` or `system-contact` line, and a second line of a
local user's name (the tree holds one line of each).  A line that
begins with a word AOS-CX configurations are not seen to begin with
is counted in one row that shows none of its text.  Until 2026-11-13
only the kinds a pattern named (routing protocols, access lists,
route maps, classes, policies, VSF) had a row, and the rest were in
no output and no row, in jobs that said `completed`.  Not reached: an
indented line of a stanza the parser reads that the stanza's reader
does not take has no row, nor has a banner, whose lines are text.

The readers of a hostname, the release, a local user, an SNMP
community, location, contact and SNMPv3 user take their value from
their own line.  Up to 2026-11-13 the white space between their
words could be a line break, so an `snmp-server system-location`
line with no value was read with the next line for its location, and
a `hostname` or `user` line with none with the next line for the
hostname or the account.  A `vlan` line in digits of another script
was read as the VLAN those digits stand for; it is a row now.

If your migration involves these surfaces, plan to hand-translate
them or pair Netcanon with a complementary tool — see
[`../COMPARISON.md`](../COMPARISON.md).

## Real-world fixtures we've validated against

Provenance + per-fixture detail in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md).
Six configs from three sources (AOS-CX GL.10.04 to GL.10.13, where
a config states its release): four from Aruba's published
`aruba/aoscx-ansible-dcn-workflows` reference fabric (Apache-2.0),
one from HPE Cray's `canu` config generator (MIT) and one from
Network to Code's `netutils` (Apache-2.0):

- **`aoscx_dcn_arch3_ibgp_leaf1a.cfg`** / **`…ebgp_leaf1a.cfg`** —
  EVPN-VXLAN leaves (iBGP + eBGP), `interface vxlan` L2VNI, `rd auto`
  vs explicit `route-target 1:11` (GL.10.04.0020)
- **`aoscx_dcn_arch4_core1_1.cfg`** / **`…core1_2.cfg`** — L3-agg
  cores with real `active-gateway` SVIs + multi-chassis LAGs; the
  arch4 cores are the first **real** `active-gateway` capture (the
  anycast surface was synthetic-only through Phase 3) — the
  `core1_2` VSX-secondary peer has a dense 42-interface table
  (GL.10.13.1000)
- **`canu_csm17_spine001_ipv6_vrf.cfg`** — a VSX spine with IPv6
  and VRFs, and no `!Version` banner (it is detected by its own
  lines)
- **`netutils_aoscx_snmpv3_glcx1009.cfg`** — SNMPv3 users and
  per-interface VRFs (GL.10.09)

An operator's own config, and configs exercising symmetric-IRB
**L3 VNI** (no committed AOS-CX configuration has one, nor a VRF
with an `rd`) and **VRRP**, are welcomed via
[`WANTED.md`](../../tests/fixtures/real/WANTED.md).

## A banner is text

The parser reads a banner as text the switch shows, not as lines of
the config: each line of it is passed over by every reader of the
parse (the Tier-3 rows and the check for a JSON or XML paste
included), and nothing of it is translated.  Detection still reads
the text as it came.

- **`banner motd` and `banner exec`** in column 0, then ONE character
  and nothing else (HPE: `banner {motd | exec} <DELIMITER>`, "the
  character used to terminate the input string").  `show
  running-config` prints the banner's text on the lines below it.  The
  character is usually `!` (a published sample prints `$`), so it is
  taken from the line, never assumed; it is compared by its case.
  `banner motd` with nothing after it opens nothing, nor does `no
  banner ...`.  (No HPE page prints a banner in a running config; the
  printed form is from published captures.)
- **Where the banner ends**: at the first later line that ENDS with the
  character, white space after it allowed -- alone on a line, or at the
  end of the text's last line when the text was typed with no line end
  after it (HPE: the input "will be terminated when the delimiter
  character is encountered").  The whole of that line is the banner's.
  The switch prints the stored text and then the character and a line
  end, so the character with text after it on its line is the text's
  own: a banner line `WARNING! Authorised access only` is text, and the
  banner runs on past it.
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: aruba_aoscx: line <n> ...`): a banner with no end before the
  end of the text; more than one character after the type (`banner
  motd !Welcome!` -- no printout has it, so where the text ends cannot
  be told; inferred); and a line of a banner that ends in another
  character than a line feed -- a form feed, a vertical tab, a carriage
  return on its own (the switch ends a line at a line feed, so where it
  ends the banner is not where those lines say).  Paste the whole of
  `show running-config`.  A text typed in a script with more after the
  character that ends it (which the switch discards) runs on to a later
  line that ends with the character, or to that first refusal: the safe
  side.
- **A line that ends with the character after text of its own**
  (`WARNING!`, under the usual `!`) is how the switch prints a last
  line typed with no line end after it, and it can as well be a line
  of the text: nothing in the printout tells which.  It is read as the
  end where both readings come to the same: no later line ends with
  the character, or the next line that is not empty is the character
  alone.  Anywhere else it is refused in words, naming the line,
  because the lines after it would be configuration on one reading
  and the banner's text on the other.  Since `!` is also the comment
  mark, most configs have a later line that ends with it, so a banner
  printed this way is usually refused: remove its lines from the
  paste, or retype the banner on the switch with its closing character
  on a line of its own.
- **The known limits**: a line of the text that is the character ALONE
  ends the banner, since that is the form in which the switch prints
  the end of nearly every banner, and the lines after it are read as
  configuration (measured: an account line there is an account on the
  target).  And a paste cut short before the banner's real end, with
  no later line ending in the character, is read as ending at the last
  line that does.
- **Not handled**: a `ta-certificate` paste, up to its
  `END_OF_CERTIFICATE` line (its lines are base64, which no reader
  takes).

⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
banner line `user <name> group administrators ...` became an account
with privilege 15 on the target, and its `vlan`, `interface`, `ip
route` and `access-list` lines became VLANs, interfaces, routes and a
Tier-3 row, in jobs that said `completed`.  If you translated an
AOS-CX config with a banner with 0.7.7 or earlier, translate it again,
and look in the old output for accounts, interfaces, VLANs and routes
the switch does not have.

## A config without its indentation

The parser reads a stanza's lines by their indentation: `show running-config`
prints an interface's lines, a VLAN's and a VRF's indented under it.  A text with NO indentation -- no
line but a comment or a bare `!` begins with white space, and a stanza is followed
by a line at the left margin that is no other stanza, no `!` and no
`exit` or `end` -- is refused in words (`parse failed: aruba_aoscx: this
text has no indentation. ...`), naming the line of the first such
stanza and quoting nothing of the text.  The parser cannot tell where
a stanza of such a text ends, and a guess would put a line where the
switch does not; what the switch itself makes of such a text is not
established here.  Any white space in front of a line is indentation,
a no-break space included, as the parser's readers take it: a config
copied out of a web page is read.  A text in which only SOME lines
lost their indentation is read by its indentation, each dedented line
as a line of the top level.

⚠️ Up to 0.7.7 such a text was read: every interface address, description and VLAN membership was lost,
and every interface was read as shut, in a job that did not say
so.  If you translated an AOS-CX config that had lost its indentation,
translate it again from `show running-config` as the switch prints it.

## Common gotchas

- **A member, slot, port or LAG numbered 0 at the source is written
  as 1 here.**  AOS-CX counts each from 1 (HPE gives a LAG id of "1 to
  256").  With no devices declared, a Junos `ge-0/0/2` is `1/1/2` and
  `ae0` is `lag 1`.  A port 0 beside a port 1 (`ge-0/0/0` and
  `ge-0/0/1`), or `ae0` beside `ae1`, is then one name: the job is
  `partial` and lists both, and an entry in the port map settles it.
  ⚠️ Up to 0.7.7 such a port was written `0/1/<n>` or `<m>/1/0`, and
  such a LAG `lag 0`, in a job that said `completed`.  Look for them
  in an old output.
- **A header names one interface, or none.**  A header with a range or a
  list (`interface 1/1/1-1/1/4`, `interface lag 1-2`, `interface vlan
  10,12`) names several.  No interface is made of it and nothing under
  it is read; the job lists the header with the number of lines under
  it, and is `partial` for them.  Configure those interfaces on the
  target by hand.  (Whether the switch takes each of these forms is not
  established.)  ⚠️ Up to 0.9.0 `interface lag 1-2` was LAG 1 and
  `interface vlan 10,12` VLAN 10, with the lines of the range, and a
  range of ports was in no output and no row.  Translate such a config
  again.
- **A word after an interface's address is named, not translated.**
  `ipv6 address` with `tag <n>`, and an `ip address` with one if a
  config has it.  The address is translated; the tag has no form in the
  tree, and a row of the sections not translated names it with its
  interfaces.  Any other word can change what the address is,
  so an IPv6 address with one is left out, and its row holds the job
  `partial`.  (Form: HPE's `ipv6 address` command page, 10.07, read as a
  search excerpt and not on the page.)  ⚠️ Up to 0.9.0 an address with a
  tag, IPv4 or IPv6, was in no output and no row, in jobs that could say
  `completed`.  Translate such a config again.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui64`: the config states a prefix, and the
  device makes the last 64 bits from its own hardware address, so no
  config has the address and another device would make another one. It
  is in no output. A row of the sections not translated names the
  interface and the prefix, and the job is `partial`: write an address
  on the target by hand. An ordinary address beside it is translated.
  (Form: HPE's `ipv6 address` command page, 10.07, read as a search
  excerpt and not on the page.) ⚠️ Up to 0.9.0 nothing said it, in jobs
  that could say `completed`.
- **IPv6 that is on with no address stated is named.**  `ipv6 enable`
  on an interface with neither an IPv6 address nor an IPv6 client turns
  IPv6 on with the link-local address the device makes; and `ipv6
  address <name> <last part>/<length>` takes the first part of the
  address from a prefix the config gives by its name.  No output has
  either.  A row of the sections not translated names the interface, and
  the job is `partial`: turn IPv6 on there, or write the address, by
  hand.  `ipv6 address link-local` with no address behind it is AOS-CX's
  line for the first, and is named the same way.  Beside an address or a
  client either adds nothing and has no row.  `ipv6 address autoconfig default` is read as the client
  it is; the default route it takes with the address is named in a row
  that holds the job too: set that route by hand.  ⚠️ Up to 0.9.0 none of
  the three was read, and nothing said so.
- **A port that borrows its address is named, not translated.**  A line
  `ip unnumbered <type> <number>`, or `ipv6 unnumbered`: the port is in
  the output without the address, a row names it and the interface it
  borrows from, and the job is `partial`.  (No page of HPE's was read
  for the form.)  ⚠️ Up to 0.9.0 the line was not read, and nothing said
  so.
- **A host's active-backup bond has no form on AOS-CX.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  AOS-CX has no such bond: the LAG is written as a static
  aggregate (`interface lag <N>` with no `lacp mode`) with a
  `! review:` line in its stanza, and the job carries a warning.
  Configure the ports it faces as a static aggregate too, or re-design
  the bond.
- **A VLAN's name is written whole as a target; a host name or VRF
  name is not.**  The switch reads a VLAN's `name` to the end of the
  line (a committed capture prints `name VLAN 11`), so a name with a
  space is written as it stands.  A host name or VRF name that holds
  white space or a `"` is written with `_` and `'`, the VRF at every
  place it is named, and a route whose gateway holds either is left
  out whole; each with a `review:` line.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § C.
- **A VLAN's address with no interface of its own gets one.**  A
  source can hold a VLAN's address on the VLAN itself: Junos folds
  the address of an `irb` unit that a VLAN binds with `l3-interface`
  onto the VLAN.  As a target, AOS-CX writes `interface vlan <N>`
  for it, with the addresses after the first `secondary`; an
  interface of the VLAN the source already has, in any spelling, is
  the one written.  The address's anycast gateway is written with it
  (`active-gateway`); up to 0.8.2 it was not.  Release 0.7.7 and
  earlier wrote nothing for such an
  address, and the job's validation report listed it as lossy.  As
  a source, an AOS-CX `interface vlan 101` reaches EOS and IOS-XE as
  `Vlan101` where port names are translated (the API, the demo); a
  `render` of the parsed tree with no translation writes it as it
  stands, and 0.7.7 and earlier wrote an `interface Vlan101` beside
  it there.
- **A trunk's allowed list means what it says, and AOS-CX cannot say
  "no VLAN".**  `vlan trunk allowed all` is read as EVERY VLAN, and so
  is `vlan trunk native <N>` with no allowed line: the switch adds
  `all` itself.  Both reach another vendor as that.  As a target:
  every VLAN is `vlan trunk allowed all`, and only that list is
  (`1-4094` reads back as 4,094 VLANs).  A trunk of NO VLAN has no
  AOS-CX form — HPE: when the last VLAN is removed from a trunk it
  trunks every VLAN — so for a source trunk that allows none
  (`switchport trunk allowed vlan none`, a Junos trunk with no
  members, an OS10 trunk with no tagged VLAN and no access VLAN)
  neither `vlan trunk`
  line is written, and a `! review:` line in the stanza says what the
  source said and names its native VLAN.  A warning of the job
  restates the line, and the job is `partial` (up to 0.7.7 it could
  say `completed`): list the VLANs the port is to carry, or shut it
  down.  What IS
  written is a switched port (`no routing`) with no `vlan` line,
  which is taken here to be an access port in VLAN 1 by the switch's
  default — one untagged VLAN, on a port that is up, where the source
  had none.  That default is not established here from an HPE page or
  from a switch.  Release
  0.7.7 and earlier read `all` as an empty list, the value of a trunk
  that allows no VLAN, and wrote both as `vlan trunk allowed all` —
  check trunks translated that way.  The vendors'
  own sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunk-that-states-no-allowed-list-platform-by-platform).
- **A trunk's native VLAN has to be on its allowed list, and is
  written there.**  HPE: "If the native VLAN is not included in the
  allowed list, all untagged frames that ingress on the trunk
  interface are dropped."  So the list written here is everything
  the source trunk carries: an AOS-S port that is untagged in one
  VLAN and tagged in others, and an OS10 trunk with an access VLAN,
  are `vlan trunk native 5` beside `vlan trunk allowed 5,10,30` —
  which is how HPE's own side-by-side of the AOS-S and AOS-CX
  grammars writes it.  **Release 0.7.7 and earlier left the untagged
  VLAN off the list**, in jobs that said `completed`: check every
  trunk migrated then from AOS-S or OS10, and add its native VLAN to
  `vlan trunk allowed`.  As a source, an AOS-CX trunk whose own list
  leaves its native VLAN out is read as stating that VLAN and not
  carrying it.  It comes back as it was, is written as it stands for
  IOS-XE, NX-OS, EOS and Junos, reaches AOS-S with no `untagged`
  line (it was written `untagged` in that VLAN) and a `; review:`
  line that says so, and OS10 as `no switchport access vlan` under a
  `! review:` line (it was written that VLAN as its access VLAN).
  **A trunk that states no native VLAN has native VLAN 1** (HPE: "By
  default, VLAN ID 1 is assigned as the native VLAN ID for all trunk
  interfaces.").  A trunk stated by `vlan trunk allowed` alone is
  read so where its list holds VLAN 1, and comes back with `vlan
  trunk native 1` beside it, the line every trunk of the committed
  captures has; Junos, OS10 and AOS-S are written VLAN 1 untagged
  for it, where release 0.7.7 and earlier wrote it tagged.  As a
  target, a Cisco or Arista trunk that states no native VLAN and
  has VLAN 1 on its list is written `vlan trunk native 1`.  **`vlan
  trunk native <N> tag` is read as what it is** (HPE: "Only incoming
  packets that are tagged with the matching VLAN ID are accepted.
  Incoming packets that are untagged are dropped except for BPDUs.
  Egress packets are tagged."): a trunk that carries no VLAN
  untagged, with no native VLAN in the tree.  It was read as native
  VLAN N untagged, the word `tag` dropped -- so an AOS-CX source
  written for any target carried VLAN N untagged there, and came
  back onto AOS-CX without the word.  The id is not kept: such a
  trunk takes only tagged frames and tags what it sends, so it
  comes back as `vlan trunk native 1 tag` where its list holds VLAN
  1 and with no native line where it does not.  And a port of any
  source that carries no VLAN untagged and has VLAN 1 on its list (a
  Junos trunk of `vlan members all` with no `native-vlan-id`, say)
  is written `vlan trunk native 1 tag` before its allowed line,
  where it was written no native line and carried VLAN 1 untagged
  by that default.  The committed captures that have the line are
  two of Aruba's published sample configurations and two
  configurations made by tools.  How a switch prints it is not
  established ([vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md)).  The VLAN
  pane's map keeps to that reading.  Where a map would bring a
  native VLAN that the list leaves out INTO the list, the native
  VLAN is cleared if the map has merged it with a VLAN of the config
  that the list names, and the new id is taken out of the list if
  the list only covered that number with a range (`vlan trunk native
  1000` beside `vlan trunk allowed 2-999,1001-4094`, and 1000
  renumbered to 900); the job says which, in a `vlan_rename:`
  warning ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A
  trunk's allowed list is not what I wrote").  The vendors'
  own sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
- **A port with a VLAN and an address holds the job.**  A port is
  switched or routed.  Where the config states both on one, the output
  has what the target can write of the two, a row names the port, and
  the job is `partial`; which of the two holds is not read.  ⚠️ Up to
  0.9.0 such a job said `completed` onto EOS, IOS-XE, NX-OS, OS10 and
  Junos.
- **An interface opened in more than one stanza is one interface.**
  Its lines are applied in the order they stand, and the output has one
  stanza.  Up to 0.9.0 the output had it twice, and VyOS, FortiOS and
  AOS-S kept the first and lost what the second states.  Of an
  `interface vxlan 1` in two stanzas, the one with no `no shutdown` of
  its own lost its VNIs on every target.  A `no
  interface` or `default interface` after the stanza and a second VRF
  each have a row and make the job `partial` ([`../CAPABILITIES.md`](../CAPABILITIES.md) § "Cross-paradigm
  exceptions").
- **An interface's VRF is ahead of its addresses.**  A config can state
  the addresses in one stanza of an interface and the VRF in a later one;
  `vrf attach` is in the first stanza that is not a switched port's, the
  order the switch prints.  No page read says what the line does to an
  address that is there already.  Up to 0.9.0 it stood where the source
  had it.
  Where interfaces that a port map gives one name are in two VRFs, no
  line is written, a review line asks you to choose one, and the job is
  `partial`.
- **The management port's VRF is not in the config.**  AOS-CX prints
  `interface mgmt` with no `vrf attach`, no `vrf mgmt` for it, and its
  gateway as `default-gateway <address>` under the port.  Netcanon reads
  the port as in a VRF `mgmt` and the gateway as that VRF's default
  route.  **This is inferred**; no HPE page found says it in so many
  words.  It rests on the printed form in every config tried, on the
  services that name the VRF with nothing that declares it (`ntp vrf
  mgmt`, `ssh server vrf mgmt`), and on HPE's text for Central, which
  gives the gateway as the Management VRF's route.  A `vrf attach` that a
  config states on the port wins over it, and a port with no address and
  no gateway is read as in no VRF.  Onto NX-OS the port is written in
  `management`, with a review line where the config names the port's VRF
  and with none where it does not, and onto any other platform that has VRFs in a VRF `mgmt`.
  Onto AOS-CX a port `mgmt` in VRF `mgmt` is written with no
  VRF line, and the VRF's default route as `default-gateway`, for a port
  with a static address.  Any other route of the VRF is written `ip route
  ... vrf mgmt` under a review line, and the job is `partial`: no page
  found shows such a route on the switch.  ⚠️ Up to 0.9.0 the port was
  read as in no VRF, so its output shared a routing table with the front
  ports, and the gateway was left out under a row that did not hold the
  job: check an output of 0.9.0 or earlier.
- **Another interface in VRF `mgmt`.**  AOS-CX has its port `mgmt` in a
  VRF of that name.  An interface that another platform's config has in
  a VRF `mgmt` is written with `vrf attach mgmt` under a review line, and
  the job is `partial`: no page was found that says whether the switch
  takes it there.
- **A management port in a VRF no line names.**  NX-OS keeps `mgmt0` in
  its VRF `management` whether or not the config says so.  Where it does
  not, the port and the routes of that VRF are written as in AOS-CX's own
  `mgmt`, with no line said.
- **The port `mgmt` in a VRF of another name.**  As a target, a management
  port that another platform's config has in a VRF of another name
  (`Mgmt-vrf`, NX-OS's `management`) is written with `vrf attach` of that
  name, and its routes as that VRF's, under a review line that names
  `mgmt`; the job is `partial`.  No page was found that says whether
  AOS-CX takes the port in another VRF than its own.  ⚠️ Up to 0.9.0
  nothing was said, and the job could be `completed`: check an output of
  0.9.0 or earlier.
- **A static route's VRF and distance come after its next hop.**
  HPE's form is `ip route <destination> <next hop> [distance <n>]
  [vrf <name>]`; with no VRF the route is the default VRF's, and
  `vrf default` names that VRF.  As a target a distance is written
  `distance <n>`, before the VRF (no HPE page shows the two
  together, so the order is not established); HPE gives a range of
  1 to 255, and the 6200 takes no distance.  A source's management
  VRF keeps its name: a route of NX-OS's `management` is written
  into a VRF of that name, not into the switch's own `mgmt`, and
  `mgmt` is written as it stands onto every target but NX-OS, whose
  management port can be in `management` alone.  `name`, `tag`,
  `track` and `bfd` are read past: a tracked route is translated as
  a route that is always installed.  ⚠️ Up to 0.7.7 a distance was
  written as a bare number after the next hop, a form no AOS-CX
  printout or guide shows; it is still read.
- **A route of `nullroute` is the route that discards; one of
  `reject` is left out and said.**  HPE documents both words where
  the next hop goes: `nullroute` discards what the route matches and
  tells the sender nothing, `reject` discards it and sends an ICMP
  error.  The tree's route that discards is the first, and is
  written onto each target in its own form (`Null0` on IOS-XE,
  NX-OS, EOS and IOS XR, `blackhole` on AOS-S, VyOS and RouterOS,
  `set blackhole enable` on FortiOS, `interface null 0` on OS10,
  `discard` on Junos) at its distance; as a target this codec writes
  one `ip route <destination> nullroute [distance <n>]`.  The tree
  has no form for the second, so a `reject` route is left out, as is
  a route whose next hop is a keyword of the rest of the line (`ip
  route 10.8.0.0/16 distance 5` states none) and a route line the
  parser does not read (a mask written as an address); one `ip
  route:` row a kind counts them, and names no destination.  Write
  them on the target by hand: the job is `partial` (up to 0.9.0 it could
  say `completed`).  ⚠️ Up to 0.7.7 the word was read as
  the route's interface, and the route was written onto IOS-XE and
  EOS as a route out an interface called `nullroute`, in a job that
  said `completed`; from 0.8.0 to 0.8.2 a `nullroute` route was left
  out, and a route to `Null0` from another vendor was written `ip
  route ... Null0`, a route out an interface AOS-CX does not have,
  in a job that said `completed`.  Look for one in an old output.
- **A route out an interface named by a type and a number is out
  that interface.**  A loopback, a VLAN interface, a LAG, a VXLAN
  interface and a tunnel are named by a type word and a number apart
  (`interface loopback 77`), and as a target this codec writes a
  route out one the same way (`ip route 198.51.100.0/24 loopback 77
  distance 123`).  The parser reads the word and its number as one
  name, the one the interface's own stanza makes, and an address
  after the number as the route's gateway; a name written joined
  (`loopback77`) stays as it is written, the name the stanza
  `interface loopback77` makes.  What the switch
  prints for a route out such an interface is not established: no
  printout of one was found.  ⚠️ Up to 0.8.2 the parser read the
  next hop a word at a time: `loopback 77` was a route out an
  interface called `loopback`, at distance 77, and `vlan 10
  10.1.0.2` a route out `vlan` at distance 10 with no gateway --
  written so onto every target, its own included.  Look in an old
  output for a route out `loopback` or `vlan`.
- **AOS-CX is L3-by-default; `no routing` opts into L2.**  This is the
  **inverse** of NX-OS (where ports are L2 by default).  A physical
  port with no `no routing` is a routed interface; the switchport L2
  model engages only when the port opts out of routing.
- **Declaring a CX 6300 or 6200 as the source or target device** —
  each is a model family with one mode, `vsf`: a stack of up to ten
  6300s (the 6300M and 6300F models HPE's VSF guide lists for `type`,
  JL658A to JL668A and JL762A) or up to eight 6200s (the 6200M and
  6200F).  A port is `<member>/1/<port>`, and a switch that is alone
  is member 1 ("If the switch is not a member of a VSF stack, then
  member is 1"), so its ports are `1/1/1` on.  The stack's one
  management interface, `mgmt`, belongs to no member and pairs with
  the other side's management port.  A 6300 and a 6200 do not stack
  together.  The four uplinks are numbered by HPE (`1/1/49-52` on a
  48-port model); that the RJ45 ports before them are `1/1/1-48` is
  `inferred` on every model, since no HPE text read numbers them (the
  JL658A's SFP+ ports are numbered).  The 6300L, the models whose
  ports or uplinks are of two kinds, the QSFP28 models and the TAA
  twins are not modelled; the families' files list them.  The source
  members are read from the config's `vsf member N` blocks (the `type`
  line under each is "The part number of the member being
  provisioned", HPE's VSF guide for the 6200 and 6300), and a switch
  that is alone prints the block too.  The `vsf` lines themselves are
  not translated: onto any target, AOS-CX included, the output has no
  `vsf` line, and the job lists each among the sections it did not
  translate (`vsf member 1`, `vsf split-detect mgmt`).  Another AOS-CX
  switch (a 4100i, a 6400, an 8xxx) has no shipped family or profile: describe
  it in a target profile of your own (see
  [`../adding-a-target-profile.md`](../adding-a-target-profile.md)).
  The shipped 6300M profile lists `mgmt`,
  and is graded `inferred` for the reason its family's JL661A is.
  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **Declaring a CX 6100 or 6000 as the source or target device** —
  three model families, with names made as on a 6300
  (`<member>/1/<port>`).  `6100` (JL675A to JL678A, R9Y04A) is a
  `vsf` stack of up to six, and a switch that is alone is member 1;
  `6100-12` (JL679A) is a family of its own, since HPE's VSF guide
  says a 12-port 6100 stacks only with other 12-port switches.  HPE's
  CLI guide for the same release says VSF is not supported on a 6100:
  a stack rests on the VSF guide alone, and a switch that is alone has
  the same names either way.  `6000` is one mode, `standalone`,
  member 1 only, since the CLI guide says VSF is not supported on a
  6000.  Port numbers come from HPE's QuickSpecs photographs, which
  label each switch with its part number and each port with its
  number: the uplinks are numbered after the access ports (`1/1/49-52`
  on a 48-port model, `1/1/9-10` on an 8-port one) though their cages
  are the leftmost on the panel, and a 12-port model has two gigabit
  RJ-45 ports (`1/1/13-14`) and then two SFP or SFP+ ports
  (`1/1/15-16`).  A 6000 of revision A, and the R9Y03A, is
  photographed only as revision B, and its panel is `inferred`.
  Neither series has an out-of-band management port, so no `mgmt`
  port is listed, and nothing pairs with the other side's management
  port.  The TAA twins are not modelled.  No configuration of a 6100
  or 6000 was seen.
- **A routed sub-interface's tag is read and written.**  HPE's form is `interface 1/1/1.201` with
  `encapsulation dot1q 10` (one VLAN id, 1 to 4094, on the 6300/6400
  from 10.08 and the 8100, 83xx and 10000 series), and the parser
  reads it as sub-interface `1/1/1.201` with 802.1Q tag 10.  Onto
  another vendor it goes where its port goes, with tag 10
  (`encapsulation dot1q vlan 10` on EOS, `unit 201 vlan-id 10` on
  Junos, `vif 10` on VyOS, `set vlanid 10` on FortiOS).  Up to 0.7.7
  the line was not read, and the unit went with no VLAN, or on VyOS
  and FortiOS with its number as its VLAN id, in jobs that said
  `completed`.  A tag statement that is not one VLAN id (`0`,
  `4095`, `10 20`) leaves its sub-interface out of the output, and a
  row of the job says the statement.  Onto AOS-CX, from AOS-CX
  itself as from another vendor, the renderer writes `encapsulation
  dot1q <id>` ahead of the sub-interface's VRF and address; up to
  0.7.7 it wrote none, and
  nothing said so.  HPE numbers a sub-interface 1 to 4094, so from
  another vendor a unit numbered above that goes by its tag
  (`GigabitEthernet0/0/1.4095` with `encapsulation dot1Q 11` is
  `1/1/1.11`), and one with no tag is listed in the job, which is
  `partial`.  A LAG's sub-interface (`interface lag 1.201`, which
  HPE documents on an L3 LAG) is read and written the same way, and goes
  where its LAG goes (`Port-Channel1.201` on EOS).  Up to 0.7.7 its
  header was read as `lag 1`: the sub-interface was a second record
  of the LAG, its address on the LAG itself, in jobs that said
  `completed`.  A split port's sub-interface (`1/1/1:1.201`) is read
  with its tag, but the split port's name is not read: onto another
  vendor the job lists the name and is `partial`, and onto AOS-CX
  the stanza is written as it stands, its tag with it.  ⚠️ Up to
  0.8.2 the tag was not read there, and AOS-CX to AOS-CX the stanza
  came out with no `encapsulation dot1q` line, in a job that said
  `completed`.  A source's sub-interface of two
  tags (IOS-XE `second-dot1q`, EOS `inner`, Junos `vlan-tags`) has
  no form here -- HPE documents one tag -- and is left out under a
  `! interface <name> (inner tag <n>) -- review:` line, which holds
  the job `partial`; its neighbours of one tag are written.  ⚠️ Up to
  0.8.2 it was written as a sub-interface of its outer tag alone,
  which gives its address to that VLAN's single-tagged frames: frames
  the source never carried.  Translate such a config again.
- **A port or LAG that has sub-interfaces is written with no address
  of its own.**  HPE's guide gives such an interface no IP address of
  its own, and an EOS or IOS-XE routed port has one beside its units.
  Onto AOS-CX that address is not written: the port's stanza has a
  `! review:` line that gives it, and the job is `partial`, its
  validation listing
  `/interfaces/interface/address-beside-sub-interfaces`.  Put the
  address on a sub-interface, or on another port.  Which interface
  has sub-interfaces is read off the names (`X` beside
  `X.<digits>`), by the rule the validation uses, so the job and the
  output agree on any vendor's names.  Up to 0.7.7 the address was
  written on the port as it stood.
- **A port under a name AOS-CX cannot read keeps its VLANs.**  As a
  target, AOS-CX writes `no routing` and the port's `vlan access` /
  `vlan trunk` lines for a port the tree says switches, whether its
  name reads as a port or a LAG (`1/1/3`, `lag 1`) or not: a port
  left under its source name, or given a name of your own in the
  port map (`{"3": "uplink-x"}`).  Up to 0.8.2 such a port had its
  `interface` stanza and no VLAN in it, with nothing said.  The name
  itself is still yours to check: AOS-CX takes only its own port
  names, and a name that was left is listed by the job
  (`untranslated_ports`).  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **A switch port that holds an address is said, not written.**  The
  tree can say both of one port: it switches, and it holds an
  address (an IOS-XE trunk with an address, an AOS-S access port with
  one).  Under a name AOS-CX reads as a port or a LAG (`1/1/49`,
  which an entry of the port map gives it), the port is written `no
  routing` with its VLAN lines, as the tree says it switches, and no
  address.  HPE's `ip address` page: "Sets an IPv4 address for the
  current layer 3 interface"; its `routing` page gives `no routing`
  as making a layer 2 interface.  No HPE page found says what the
  switch does with an address typed on a layer 2 interface (not
  established), so none is written.  A `! review:` line in the
  stanza gives the address, a warning of the job restates it, and
  the job is `partial`: put the address on a VLAN interface, or
  route the port, by hand.  Up to 0.8.2 the address was left out with
  nothing said, in a job that could say `completed`.  Under a name
  AOS-CX cannot read, such a port stays routed with its address, and
  its VLANs are not written (the job lists the name).
- **`active-gateway` is the anycast, not VRRP.**  The supported
  distributed-gateway surface is `active-gateway ip` / `active-gateway
  ip mac`; classic VRRP (`vrrp <vrid>`) is read from an AOS-CX
  source (a group's addresses, priority and state), and onto AOS-CX
  no group is written.
- **Distinct from `aruba_aoss`.**  AOS-CX (10.x) and AOS-Switch /
  ProVision (16.x, the `aruba_aoss` codec) are different NOSes.  The
  `!Version ArubaOS-CX` banner decides detection at once, and a
  config pasted without it is recognised by lines only AOS-CX
  writes (`interface 1/1/1`-style ports, `interface lag`, `vlan
  access` / `vlan trunk`, `vrf attach`, `no routing`).  Pick the
  right vendor in the target dropdown.
- **Most management services don't carry.**  Syslog / DHCP / RADIUS
  are render-dropped on an AOS-CX target — the validation panel
  flags each; re-apply them on the device.  The time zone carries,
  and the domain, the resolvers and the time servers carry in the
  `default` VRF only.
  An AOS-CX switch often reaches its servers in the `mgmt` VRF, and
  each such server is left out and counted in a row; re-create it on
  the target in its management VRF.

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
