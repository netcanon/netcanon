# Arista EOS — What works for me?

If you operate Arista EOS devices and want to know what Netcanon
does for you, this is the page.

## TL;DR

- **`arista_eos`** — EOS CLI parse + render.  **Certification:
  certified.**  Bidirectional.

The committed inputs run from EOS 4.20 to 4.32: switches
(DCS-7150S, DCS-7060CX-32S, DCS-7050SX3-48YC8), vEOS EVPN leaves
and labs; see [the fixtures](#real-world-fixtures-weve-validated-against).
A release between those, or after 4.32, has no input of its own;
captures of one are welcome (see
[`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)).

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname`, `domain`, DNS / NTP / `syslog_servers` (`logging host
  <ip>` harvest + render, promotion #11), and the time zone: `clock
  timezone <name>`, a name of the tz database, read from the last such
  line and written after the hostname.  A value of another shape (an
  abbreviation such as `PST`) is a row and no zone.  ⚠️ Up to 0.8.2
  the zone was neither read nor written.  Whether EOS takes every name
  of the database (`Etc/GMT+5`, say) is not established; such a name
  is written as it stands.
- Interfaces — `Ethernet<N>` and QSFP-breakout `Ethernet<N>/<M>`,
  Loopback, Management1; descriptions, IPv4 + IPv6, VRF binding; a
  DHCP client address (`ip address dhcp`).  ⚠️ Up to 0.8.2 `ip
  address dhcp` was not read or written: such an interface came out
  with no address, in a job that said nothing of it.  Beside a static
  address the client is a `! review:` line, and the job is `partial`;
  EOS to EOS writes what was read.  An IPv6 address made from router
  advertisements is `ipv6 address auto-config`; Arista's manual has no
  DHCPv6 client, so an interface that is one on the source is a
  `! review:` line, and the job is `partial`.  ⚠️ Up to 0.8.2 the two
  were written in IOS-XE's words, `ipv6 address autoconfig` and `ipv6
  address dhcp`, and `auto-config` was not read.  EOS takes an `mtu` of 9214 at most
  (Arista's user manual): a larger size, the 9216 of an NX-OS port say,
  is written as 9214 under a `! review:` line that names the source's,
  and the job is `partial`.  ⚠️ Up to 0.8.2 it was written as it stood
- VLANs — ID, name, tagged/untagged member lists.  A line of several
  (`vlan 20-22,30`) is each of them, with the name below it; a later
  `vlan 21` says something of VLAN 21 alone, and a part of the list that
  names no VLAN has a row and the job is `partial`.  ⚠️ Up to 0.9.0 such
  a line declared no VLAN, and the job could say `completed`
- A VLAN out of service — `state suspend` below its `vlan` line, read and
  written.  A VLAN that another platform has shut is written with it too,
  but for VLAN 1, which gets a `! vlan 1 -- review:` line and makes the
  job `partial`: no page read says whether EOS suspends it.  ⚠️ Up to
  0.9.0 the line was not read, and the VLAN was in service in the output
- Static routes
- LAGs (`Port-Channel<N>` reconciled with cross-vendor `ae<N>` /
  `Po<N>` / `trk<N>`)

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- SNMP v1/v2c/v3 — communities (each `ro` or `rw`, read-only where
  the line says neither), contact, location, traps; v3 USM with
  auth + priv per user.  A community with a `view` or an ACL is
  left out, with a row: the tree has no form for what restricts
  it.  Nor is there one for what limits all of SNMP.  Where
  `snmp-server ipv4 access-list` or `ipv6 access-list` names a list
  for the default VRF, the communities and the v3 users are left out,
  with every trap host sent as one of those users, and rows count
  them; one address family alone is a limit too.  The same where `no
  snmp-server vrf default` stops SNMP in the default VRF: with
  `snmp-server vrf <name>` it answers in that VRF only, and with none
  it is off (Arista, [SNMP](https://www.arista.com/en/um-eos/eos-snmp),
  as its text is indexed).  Up to 0.8.2 all of them were written for
  every host.  A text with `no snmp-server` beside communities or users
  is translated, and a row says that SNMP may be off.  A trap host is
  read with the community its host line names,
  and written with the community its source sends it (the tree's
  first, where the source names none for it), one the device does
  not state included; with none, it is a `review:` line.  An
  address the source sends two communities is two host lines, the
  second under a `review:` line that asks for a check on the
  device: no Arista page found says whether a second host line for
  one address adds a receiver or replaces the first.  The line does
  not hold the job.  Up to
  0.8.2 every host was written with the tree's first community.
  A host line that names a VRF other than `default` (`vrf <name>`)
  or a UDP port other than 162 (`udp-port <n>`) is not read, and a
  row says so: the tree holds no host's VRF or port, and every
  output writes a host in the global table, to port 162.  Up to
  0.8.2 such a line was read as a host there.  A host sent v1/v2c
  informs (`informs`, which the host acknowledges and the switch
  sends again until it does) is read as one, and written
  `snmp-server host <address> informs version 2c <community>`; an
  `informs version 3` line is a row, since an SNMPv3 inform is sent
  as a user of the receiver's engine, which the tree does not hold.
  Up to 0.8.2 an informs line was read as a trap host.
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
  view the config does not define, or is bound to a context, is left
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
  MD5 and SHA-1 give a key shorter than AES-192 or AES-256 takes,
  and SHA-224 one shorter than AES-256's.  EOS extends it with the AES draft's method -- an inference from
  Arista's AVD, whose `snmp_hash` filter makes the localised keys an
  EOS config holds, not a sentence of the EOS manual -- where IOS-XE
  and FortiOS `aes256cisco` use Cisco's, and a manager set for one
  does not decrypt a user made with the other.  So such a user from
  either is a `review:` line in place of the user, and the job is
  `partial`; from a platform whose method is not established, it is
  written under a `!` comment line that asks for a check on the
  device.  Up to 0.8.2 each was written as it stood, in a job that
  said `completed`.
- RADIUS — `radius-server host`
- Local users with hashed passwords — `secret sha512 $6$` and
  `secret 5 $1$`.  A hash is carried only where the target takes
  that crypt form: `$6$` onto Junos, OS10, VyOS, IOS XR and
  OPNsense, `$1$` onto IOS-XE CLI, NX-OS, Junos, VyOS and IOS XR,
  and both back onto EOS (`secret 5` is held under a tag of its own,
  and OS10, which takes an MD5 crypt, still leaves it out).  On any
  other target the account is left
  out, beside a `review:` line, and the job is `partial` (IOS-XE
  NETCONF takes no local user at all).  A
  `nopassword` account is a `review:` line on every target, EOS
  included: no target writes an account with no password (on EOS it
  logs in from the console with none).  A user's SSH key (`username
  <name> ssh-key <key>`, `sshkey` before EOS 4.20.10) is not
  translated: the tree holds no key, and the line is a `username`
  row.  ⚠️ Up to 0.7.7 such a line was read as a second account of
  that name with no password, and every target said that no password
  was read for it -- on Junos, OS10, IOS XR and VyOS beside the
  account they had written with its secret.  As a target, EOS writes
  a Cisco type 10 secret that holds a SHA-512 crypt as `secret
  sha512` (up to 0.8.2 such an account was left out), and the job
  warns of each account it writes with an MD5 crypt, a weak hash
- The VRF `default` is the global table: a port (`vrf default`) or a
  route (`ip route vrf default ...`) of it is in no VRF in the output.
  A route distinguisher, route targets or a VNI stated for it are not
  translated, and a row says so and holds the job `partial`.  ⚠️ Up to
  0.9.0 it was read as a VRF of its own
- VRF definitions (`vrf instance ...`), and the route distinguisher
  and route targets of a VRF or an EVPN VLAN under `router bgp`.  The
  two blocks take two statements (Arista, "EVPN and VCS Commands"): a
  VLAN's is `route-target both <rt>`, a VRF's is `route-target import
  evpn <rt>` and `route-target export evpn <rt>`, one line a target.
  The tree does not keep a target's address family, and each is
  written `evpn`; where no VNI of the config says that the VRF is one
  of a VXLAN fabric, a `! review:` line in its block says that an MPLS
  VPN's targets are `vpn-ipv4` on EOS, and the job is `partial`.  ⚠️
  Up to 0.8.2 a VRF whose import and export targets were the same was
  written `route-target both <rt>`, which is no statement of a VRF's
  block: look for one in a config translated onto EOS before
- The EVPN instance of a VLAN (`router bgp` / `vlan <id>`), as a
  routing instance of type `mac-vrf`.  EOS gives it no name; it is
  called after its VLAN, or `VLAN<id>` where the VLAN has no name or a
  VRF or another VLAN has the same one.  Junos writes it as a
  `mac-vrf` of that name; IOS-XE, IOS XR, NX-OS, AOS-CX, OS10 and VyOS
  have no such type here and write a VRF of that name, which no
  interface is in.  ⚠️ Up to 0.8.2 a VLAN and a VRF of one name were
  one record: an EOS output lacked the VRF, and any other had it with
  the VLAN's route targets among its own, in jobs that did not say so.
  Translate a config that calls a VLAN after its VRF again.  Onto EOS,
  a Junos `mac-vrf` that no VLAN is called after is a `! review:`
  line: EOS states its route distinguisher and route targets under
  each VLAN.  Its switched ports are in no VRF; a VRF of its name is
  declared only where a port of it has an address
- Tunnel interfaces — `tunnel mode`, and the two ends in the forms
  Arista's AVD writes after it: `tunnel source interface <name>` or
  `tunnel source <address>`, then `tunnel destination <address>`.
  Another form of either end (a host name, an interface named
  without `interface`) is not read, and a row says so.  Onto EOS a
  destination that is a host name (IOS-XE takes one) is a `review:`
  line: no Arista source found shows that EOS takes one.  ⚠️ Up to
  0.8.2 neither end was read or written: a tunnel came out with no
  ends, in a job that said `completed` when EOS was the source.
  The mode is read by its words (`gre`, `ipip`, `ipsec`, `vxlan`);
  any other (`ipv6ip`, IPv6 over IPv4, which was read as `ipip` up
  to 0.8.2, or more words than the mode) leaves the tunnel with no
  kind, and a row says so.  What EOS takes for a tunnel that states
  no mode line is not established -- no Arista page read here says --
  so such a tunnel has no kind in the tree, and is written back with
  no mode line between two EOS configs.  As a target, a tunnel the
  tree holds no kind for from another platform (a mode its parser
  does not read, such as IOS-XE `tunnel mode gre multipoint`) is
  written with no mode line under a `review:` line that says so, and
  the job is `partial`.  ⚠️ Up to 0.8.2 nothing said so.
- VXLAN — `interface Vxlan1` + `vxlan vlan <id> vni <vni>` mappings
  (ship-before-wire path stabilised).  As a target, a VTEP whose
  source no record states (a VyOS one that states none, one whose
  loopback the map dropped, an overlay of L3 VNIs only) is written
  with a review line where `vxlan source-interface` would go.  ⚠️
  Up to 0.7.7 it was written `Loopback0`, an interface nothing
  named.  A VTEP the source states by its address (AOS-CX `source
  ip`, VyOS `source-address`) is written as the interface that holds
  that address, and where no one interface holds it, the review line
  names the address.  ⚠️ Up to 0.8.2 the address itself was written
  there (`vxlan source-interface 10.255.0.1`)
- Routing instances (`/routing-instances/instance` declared
  supported on Arista — VRF + EVPN paths translate cleanly)
- DHCP server pools — `dhcp server [vrf <name>]`, a `subnet
  <prefix>` a pool (its range, DNS servers, lease, default gateway;
  the server's DNS servers, lease and domain where the subnet states
  none), and `dhcp server ipv4` under each interface that serves
  (Arista's EOS User Manual, "DHCP Server", and the `dhcp-servers`
  template of Arista's AVD).  Which subnet an interface serves is not
  stated: a subnet is taken to be served on the interface with
  `dhcp server ipv4`, in the server's VRF, that holds an address of
  it, and one no such interface holds an address of to be served to
  relayed clients only (no interface).  That is an inference; where
  two interfaces qualify the pool is put on the first, and a row of
  the sections not translated says so.  A `disabled` server, and a
  subnet EOS disables (a range outside it, ranges that overlap, an
  address reserved twice, subnets that overlap), are left out and
  said.  Every run a subnet's ranges hand out is held (ranges that
  meet end to end are one run): the largest is the pool's range, the
  others beside it, and each is a `range` of its own onto EOS.  ⚠️ Up
  to 0.8.2 the largest was kept and a row said the others.  Onto a
  target that writes one run of a pool the job is `partial` for the
  others.  Reservations, TFTP settings, vendor options, client classes and DHCPv6 are rows.  A subnet
  whose server states no lease either is given one day, and a row
  says EOS's own default is not established.  Onto EOS each pool is a
  `subnet` of the server of its interface's VRF, with `dhcp server
  ipv4` under the interface where it holds an address of the pool's
  network; a domain is written for the server where every subnet has
  that one, and what EOS cannot be given (a domain that differs, DNS
  servers past two, a lease that does not end or is longer than 2000
  days, a range outside the network, a run beside it that states one
  end, is outside the network or shares an address with a range
  written before it -- EOS disables such a subnet -- a pool with no
  network or one that overlaps another) is a `! review:` line and a
  warning of the job.  A pool that states no whole range is written as what it
  hands out: its network's hosts less the output's own addresses.
  `ip dhcp pool` is no form Arista documents for the server: it is
  not read as a pool, and a row says so.  ⚠️ Up to 0.7.7 a pool was
  read only from `ip dhcp pool <name>` and written so, with its name
  where the tree keeps the interface a pool is served on (onto
  RouterOS, a server's `interface=` that no interface of the output
  is), and a config in EOS's own grammar had no pool at all

## L3 redundancy: VRRP + VARP anycast-gateway

**New in v0.2.0** (Waves B + C — VRRP and anycast-gateway wire-up).

### Classic VRRP

A line a statement, inside an SVI / routed-port stanza.  What is
written is the form of Arista's manual (EOS user manual, "VRRP and
VARP"), and an interface a group tracks by a decrement gets the object
EOS tracks it through:

```text
track TRACK1 interface Ethernet1 line-protocol
!
interface Vlan30
   ip address 10.0.30.1/24
   vrrp 10 ipv4 10.0.30.254
   vrrp 10 ipv4 10.0.30.253 secondary
   vrrp 10 priority-level 110
   no vrrp 10 preempt
   vrrp 10 session description primary HA pair
   vrrp 10 tracked-object TRACK1 decrement 20
   vrrp 10 advertisement interval 3
!
```

| Statement | Written as | Also read |
|---|---|---|
| address | `ipv4 <ip>`, then `ipv4 <ip> secondary` for each further one | `ip <ip>` |
| IPv6 address | `ipv6 <ip>` | |
| priority | `priority-level <1-254>` | `priority` |
| preemption | `no vrrp <id> preempt` where the source turns it off | `preempt` |
| description | `session description <text>`, at most 80 characters | `description` |
| interval | `advertisement interval <1-255>` | `timers advertise` |
| tracking | `tracked-object <object> decrement <1-254>` and the object's `track` line | `track <interface> [decrement <n>]` |
| key | `peer authentication text <key>` or `peer authentication ietf-md5 key-string 0 <key>` | the same without `peer` or `ietf-`, or without the `0` |
| version | `ipv4 version 3` for a group of version 3 that has an IPv4 address; no line for version 2, EOS's default, nor for a group of IPv6 addresses alone | `ipv4 version 2`, and `no vrrp <id> ipv4 version`, which goes back to 2 |

EOS states a version for a group's IPv4 addresses alone (the manual
4.37.1F): a group of IPv4 runs version 2 unless `vrrp <id> ipv4
version 3` is stated, and IPv6 "only supports version 3".  So the
parser gives a group of IPv4 that states no version 2, and a group of
IPv6 addresses alone 3, whatever is stated.  A group EOS runs in
version 3 is written without its key: VRRP version 3 has no
authentication (RFC 5798).  A `! review:` line says so, and the job is
`partial`.

⚠️ **A group of both families holds one version.**  The tree has one
version for a group, and a group of IPv4 and IPv6 addresses holds the
version of its IPv4 addresses.  The switch runs its IPv6 addresses in
version 3 all the same.  So a group of version 2 with an IPv6 address,
from any source, runs those addresses in version 3 on EOS, and it does
not peer for them with a router of version 2.  No line of the output
says so, and the matrix keeps the version lossy for it.  The other way
round, an EOS group of both families states version 2 for both on a
target that gives a group one version.

A group has one primary address: Arista says "subsequent vrrp ipv4
commands reassign the virtual router's primary IP address".  So of two
lines without `secondary` the later one is read, and the primary is
first in the tree wherever its line stands.  A key after a `7` is one
the switch has coded, which is no key on another device: it is not
read, and a row names the group.  Multiple `vrrp <gid> ...` lines on
the same interface converge onto one `CanonicalVRRPGroup` keyed by
VRID; multiple VRIDs on the same SVI surface as multiple records.

⚠️ Up to 0.8.2 every address of a group was written without
`secondary`, so the switch keeps the last one alone; a tracked
interface was written `vrrp <id> track <interface>` and a group's MAC
`vrrp <id> mac-address <mac>`, which the manual does not have; and a
`session description`, an `advertisement interval`, a `peer
authentication` and a `secondary` address were not read.  Translate
again a config whose groups have more than one address or track an
interface.

The tree records which interface a group tracks and by how much.  An
object is read through its `track <object> interface <name>
line-protocol` line; the tree holds the interface and not the object's
name, so the objects of an output are `TRACK1`, `TRACK2` and so on.
EOS tracks by a decrement of 1 through 254 or by a `shutdown`
(Arista's AVD: "Decrement VRRP priority by 1-254."), so 254 is written
for a decrement of 255, and an interface the source tracks by no
decrement it states is not written; a `! review:` line says each, and
holds the job `partial`.  One outside 1 through 255 is named
in a row of the job.  A row also names each group whose `tracked-object`
line has a `shutdown` action, or names an object that tracks anything
other than an interface's line protocol (or no object the config
defines), and each group with a `vrrp` statement of another kind (a
`shutdown`, a version other than 2 or 3, a delay): none of those is
translated, nor is the `track` line of an object no group tracks.
⚠️ Up to 0.8.2 the decrement was dropped, a `tracked-object` line was
not read, the other statements were eaten, and nothing said so.  And a
`vrrp <id> ipv4 version` line was a row of the parse: a group held no
version, and a group of version 3 from any source was written with no
version line and with its key, so EOS ran it in version 2.  Translate
again a config whose groups state version 3.

What EOS has no statement for is a `! review:` line in the group's
interface: a MAC a source gives one group, a group number over 255 and
a tracked name of more than one word; so is a description or an
interval past what EOS takes.

### VARP (Virtual ARP) anycast-gateway

DC-fabric anycast — every leaf SVI carries the same virtual IP.
Two forms of it, and the system-wide MAC:

```text
interface Vlan110
   ip address virtual 10.1.10.1/24
   ip address virtual 10.1.100.1/24 secondary
   ipv6 address virtual fd20:1::1/64
!
interface Vlan120
   ip address 10.1.20.2/24
   ip virtual-router address 10.1.20.1
!
ip virtual-router mac-address 00:1c:73:00:dc:01
```

Canonical mapping:

- `ip address virtual X/Y [secondary]` is one address that is both:
  Arista's manual gives it to the VLAN interface as its primary
  IPv4 address and as its virtual one ("VXLAN Configuration").  It
  lands on `CanonicalIPv4Address` with `ip="X"` and
  `virtual_gateway_address="X"`, as an NX-OS anycast SVI does; the
  `secondary` trailer round-trips via `is_secondary=True`.  ⚠️ Up to
  0.8.2 the record had no address of its own, and AOS-CX, AOS-S,
  IOS-XE, NX-OS, OS10, Junos and RouterOS outputs had a line with no
  address in it (`ip address /24`).
- `ipv6 address virtual X/Y` (EOS 4.30+) mirrors the IPv4 path onto
  `CanonicalIPv6Address` (an inference: no page of Arista's was found
  that says it of IPv6).
- A gateway that IS the interface's own address, from any source, is
  written `ip address virtual X/Y` and nothing beside it.  Arista
  asks that the interface's other IPv4 addresses be removed before
  that line.  ⚠️ Up to 0.8.2 it was two lines, `ip address virtual
  X/Y` and `ip address X/Y`, which read back as two addresses.
- The classic form, an own address and `ip virtual-router address
  X[/Y]` beside it (`ipv6 virtual-router address` the same), puts
  `X` on the interface's own address whose subnet holds it, as
  its `virtual_gateway_address` -- the shape a Junos
  `virtual-gateway-address` is read into.  The lines may come in
  any order.  A value no address takes (outside every subnet of
  the interface, a second value for one address, the address
  itself) is the row `interface ip virtual-router address`, which
  names a few interfaces and no value.  The renderer writes this
  form for a gateway beside a different own address, after the
  interface's addresses (the order Arista's AVD writes).  ⚠️ Up to
  0.8.2 no such line was read, and nothing said so: the gateway
  was in no output, EOS included, in a job that said `completed`.
- Top-level `ip virtual-router mac-address <MAC>` lands on
  `CanonicalIntent.anycast_gateway_mac` (system-wide; one MAC per
  device, cascades to every VARP IP).
- `ip address virtual source-nat vrf <V> address <Z>` is a DISTINCT
  feature (VARP source-NAT for VRF-leaked traffic, Tier 3) and is
  not translated — does NOT pollute the VARP anycast surface; the
  line is the Tier-3 row `ip address`.

### Known limitations

- **Only IETF VRRP is written.**  A group of another protocol (NX-OS
  HSRP, OPNsense CARP) is not written; a `! review:` line in its
  interface says so, and the redundancy has to be made again on the
  target.  The capability matrix declares the group `lossy`
  (severity `warn`), so the job says so.
- **Per-IP virtual MAC is lossy.** EOS only supports a system-wide
  `ip virtual-router mac-address`; per-address MAC overrides (Junos
  `virtual-gateway-v4-mac` / `-v6-mac`) have no Arista equivalent.
  Cross-vendor renders from Junos sources surface a review banner on
  the migrate page.
- **VARP has no group_id on the wire.**  Discrimination is purely
  structural — `virtual_gateway_address != ""` on the address record
  IS the anycast intent.
- VARP source-NAT (`ip address virtual source-nat ...`) is Tier-3 and
  not modelled (the row `ip address`).
- **A gateway beside a DIFFERENT own address is the classic form.**
  A Junos `virtual-gateway-address` or an AOS-CX `active-gateway`
  is written `ip address <own>` and `ip virtual-router address
  <gateway>`, and read back as one record.  ⚠️ Up to 0.8.2 it was
  written `ip address virtual <gateway>` and `ip address <own>`.

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model design rationale (`CanonicalVRRPGroup` +
  `mode="vrrp"` discriminator).
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (per-IP companion fields + system-wide
  MAC; it holds an `ip address virtual` with no address of its own,
  which the codec no longer does).

## Lossy paths

- See per-codec `CapabilityMatrix.lossy` declarations.  Most fields
  parse + render cleanly within the documented surface; lossy paths
  surface only when translating to vendors with sub-field drift
  (e.g. per-IP virtual-MAC overrides collapsing onto EOS's single
  chassis-wide virtual-router MAC).
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  It is written as it stands only from a
  config of EOS.  From another platform the account is given `role
  network-admin` at privilege 15 and `role network-operator` below it,
  chosen from the privilege level; the source's role is not carried.
  A level from 2 to 14 is written as the source has it, beside `role
  network-operator`: on EOS the role decides what an account may do.
  Onto another platform only an account in `role network-admin`, or in
  none, is an administrator: `privilege 15 role network-operator`, or
  15 in a role of the config's own, is written at privilege 1, and a
  row counts such accounts.  Where the config has the switch ask a role
  for each command (`aaa authorization commands ... local`), an account
  that names none is in the default one: `network-operator`, or what
  `aaa authorization policy local default-role` states.
  An account in a role the source config defines is written under a
  `review:` line onto EOS, since what the role grants is not
  translated, and the job is `partial`.
- **`/routing-instances/instance/description`** — a VRF's
  description is read and not written: the `vrf instance <name>`
  stanza is written without its `description` line (severity
  `warn`).
- **`/routing-instances/instance/mac-vrf-of-no-vlan`** (unsupported) —
  the route distinguisher and the route targets of a MAC-VRF that no
  VLAN of the config is called after.  EOS states them under
  `vlan <id>` of `router bgp`; a `! review:` line there names the
  MAC-VRF, and the job is `partial`.  Add them under each of its VLANs.

## What we don't do

[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall ACLs** — one in use on a port, a line, the control plane
  or a management service makes the job `partial`, onto every target, and
  a row says where.  Up to 0.9.0 it did not
- **NAT**
- **IPsec VPN**
- **QoS**
- **A port mode other than access, trunk and Q-in-Q** — `switchport
  mode tap`, `tool` and the like.  Such ports are named in one row of
  the sections not translated; each is read without its mode line, an
  access port where it states an access VLAN.  A Q-in-Q port
  (`switchport mode dot1q-tunnel`) keeps its mode: it is written as one
  on IOS-XE CLI and NX-OS, and under a review line elsewhere
- **Routing protocols** — `router bgp`, `router ospf`, EVPN
  redistribution policies (`address-family evpn`, route-map in/out
  filters) are not auto-rendered to other vendors.  `router bgp` is
  read only for what it says of a VRF (its RD and route targets) and
  of an EVPN VLAN; its sessions are not translated
- **`management api http-commands`** / `daemon TerminAttr`
- **PKI / crypto material**
- **MLAG** — `mlag configuration` and a Port-Channel's `mlag <id>`
  are rows of the Tier-3 list; see [Common gotchas](#common-gotchas)
- **Voice VLAN** (`switchport phone vlan`) — not read, and no row
  says so (an interface's line its reader does not take, below).
  Onto EOS the path is declared unsupported

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`router bgp`, `ip prefix-list`, `spanning-tree mode`, `logging
buffered`, `management api`), never a value; one row a kind, however
many lines it has.  That includes the forms of a command the parser
reads only in one form: a `vlan` line that says more than its VLANs
(`vlan 10 vni 10010`), an `ip name-server` line of
more than one server, a `logging` line that names no address, an
`snmp-server community` line that names a view or an ACL (counted
in a row of its own, never quoted), and a `username` line that says anything
but the account's privilege, role and `secret` or `nopassword` -- a
user's SSH key, above.  A line that begins with a word EOS
configurations are not
seen to begin with is counted in one row that shows none of its
text.  Until 2026-11-13 only the kinds a pattern named (IOS-form
ACLs, route maps, QoS maps, crypto, MLAG) had a row, and the rest
were in no output and no row, in jobs that said `completed`.  Not
reached: an indented line of a stanza the parser reads (an
interface's `spanning-tree` lines, say) that the stanza's reader
does not take has no row.

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`ksator_dcs_7150s64_eos4224.txt`** — DCS-7150S-64-CL on
  EOS 4.22.4M-2GB (the first Arista fixture); local users mixing
  `nopassword` / `secret sha512 $6$` / `secret 5 $1$`;
  spanning-tree mstp, parse-and-ignore `router bgp` / `daemon
  TerminAttr` / `transceiver qsfp default-mode 4x10G`
- **`batfish_labval_dc1_leaf2a_eos4230.txt`** — vEOS DC1-LEAF2A
  EVPN leaf on EOS 4.23.0.1F; MLAG peer link and Port-Channels,
  VXLAN1 overlay, tenant VLANs, router bgp 65102, VRF definitions,
  SVIs with VARP and the VARP virtual-router MAC
- **`batfish_duplicateprivate_eos4211.txt`** — vEOS DuplicatePrivate
  on EOS 4.21.1.1F; private-ASN scenario (router bgp 65001 +
  neighbor remote-as 65001)
- **`karneliuk_a_eos1_eos4260.txt`** — vEOS on EOS-4.26.0.1F; full
  EVPN/VXLAN kitchen-sink (route-maps, BGP EVPN address-family,
  VLAN VNI mappings)
- **`batfish_eos_evpn_vlan_based_leaf.txt`** — Batfish public
  corpus VLAN-based EVPN leaf reference (Apache-2.0).  SVIs with
  VARP, a VARP secondary on Vlan110 among them, and the system-wide
  MAC.  Wave-C
  reference for Arista VARP wire-up
- **`lwa_dcs_7060cx_32s_eos42014.txt`** — DCS-7060CX-32S on
  EOS-4.20.14M (Apache-2.0); every QSFP100 cage at lane `/1` alone,
  the two SFP+ ports, `Management1`.  The capture behind the `7060X`
  family's DCS-7060CX-32S and the DCS-7060CX-32S target profile
- **`dtn_dcs_7050sx3_48yc8_eos4321.txt`** — DCS-7050SX3-48YC8 on
  EOS-4.32.1F (Apache-2.0), an EVPN-VXLAN leaf; routed dot1q
  sub-interfaces in customer VRFs, VXLAN VNIs bound to VLANs and
  VRFs, per-VRF BGP.  The capture behind the `7050X3` family's
  DCS-7050SX3-48YC8

Spans 6 distinct EOS majors (4.20 + 4.21 + 4.22 + 4.23 + 4.26 + 4.32).

## Common gotchas

- **A header names one interface, or none.**  EOS takes a type and
  its number written apart (`interface ethernet 1`) and a range or a
  list where a name goes (`interface ethernet 1 - 4` opens
  `config-if-Et1-4`, in Arista's manual; `interface ethernet
  4/1,4/3,4/5`).
  A spaced header is read as the one name its words spell
  (`ethernet1`).  A header that names a range or a list is not
  translated: no interface is made of it, nothing in its stanza is
  read, and the job lists the header with the number of lines under it
  and is `partial` for them (up to 0.9.0 the row held no job).  Configure
  the ports it covers on the target by hand.  ⚠️ Up to 0.7.7 a header
  of two words opened no stanza: the interface, its address and its
  VLANs were in no record and nothing said so; and a range written as
  one word was an interface named for the range.  Translate such a
  config again.
- **A port, lane or port channel numbered 0 at the source is written
  as 1 here.**  EOS counts each from 1 (a channel group's number
  "Values range from 1 through 2000", in Arista's manual).  With no
  devices declared, a Junos `ge-0/0/0` and a VyOS `eth0` are
  `Ethernet1`, and `ae0` and `bond0` are `Port-Channel1`.  Beside the
  same name numbered 1, that is one name: the job is `partial` and
  lists both, and an entry in the port map settles it.  ⚠️ Up to 0.7.7
  such a name was written `Ethernet0` or `Port-Channel0`, in a job that
  said `completed`.  Look for them in an old output.
- **A host's active-backup bond has no form on EOS.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  EOS has no such bond: the LAG is written as a static
  aggregate (`channel-group <N> mode on`) with a `! review:` line
  beside it, and the job carries a warning.  Configure the ports it
  faces as a static aggregate too, or re-design the bond.
- **A RADIUS `key 7` is carried to EOS only.**  EOS prints a RADIUS
  key in its own form, `key 7 <blob>`.  It is written back as it was
  onto EOS; onto IOS-XE CLI, AOS-S, RouterOS, FortiOS and OPNsense
  the server is written with no key, beside a review line that names
  the form: re-enter the secret there.  `key <secret>` and `key 0
  <secret>` are written on those five.  NX-OS, AOS-CX, Junos, OS10,
  VyOS, IOS XR and IOS-XE NETCONF take no RADIUS server from a
  translation, and the job is `partial`.  Whether
  EOS's type 7 is Cisco's is not established, so it is not written
  into an IOS-XE `key 7`.  ⚠️ With 0.7.7 or earlier, `key 7 <blob>`
  came out as the secret `7` on every target, EOS included, and `key
  0 <secret>` as the secret `0`.  Look for such a key in an old
  output.
- **A RADIUS key that is not one word is left out as a target**, with
  the server kept, beside a `review:` line that names the server and
  not the key: EOS reads the line a word at a time, and no Arista page
  here says the key runs to the end of it.  ⚠️ Up to 0.8.2 such a key
  was written as it stood, and Netcanon's own EOS parser read back
  only its first word.
- **`secret 0 <password>` is read as a password as typed**, and is
  written so onto every target that takes one.  Up to 0.7.7 it was
  read as an algorithm `0` that no target takes, and the account was
  left out everywhere, EOS included.  Up to 0.7.7 it reached IOS-XE
  as `secret 0 arista:plaintext:<password>`, a password nobody typed;
  it is written `secret 0 <password>`.  A printed EOS config holds no
  `secret 0`: the switch hashes the password when it is entered.
- **A tag statement is read whole.**  `encapsulation dot1q vlan 20
  inner 30` is a sub-interface of two tags, and reaches IOS-XE, IOS XR,
  EOS, Junos, RouterOS, OPNsense and FortiOS with both.  A range of inner tags and a FlexEncap
  block (`encapsulation vlan`, with its `client` and `network` lines)
  have no form in the tree: the sub-interface is left out, with a row
  of the Tier-3 banner (`... -- not one 802.1Q tag and at most one inner tag, so the
  sub-interface is not translated`).  A tag of 0 is no 802.1Q VLAN id, and
  a stanza tagged so is left out the same way.
- **A sub-interface that states no tag is left out.**  For a
  subinterface to be operational "a VLAN must be configured on the
  subinterface" (Arista, "Ethernet Ports").  A sub-interface of an
  Ethernet port or a port channel with no `encapsulation` line is not
  translated, and its row begins `untagged:`, a statement the switch
  held and did not run.  ⚠️ Up to 0.7.7 it was written with no tag on
  every target.  One whose stanza is opened again has the tag either
  stanza states: up to 0.9.0 a stanza with no tag line was left out, a
  `shutdown` in it included.
- **A routed port says `no switchport`.**  Ethernet ports and port
  channels are switched by default, a switched port ignores its IP
  configuration, and a sub-interface works only on a routed port that
  is up (Arista, EOS User Manual, "Ethernet Ports" and "Data
  Transfer", read as search excerpts and not on the pages).  So the
  line is written on a port or port channel that has an address of
  either family or takes one from the network, and on one that carries
  sub-interfaces; a port that only its sub-interfaces name is given a
  stanza for it.  The line stands on the port channel, not on its
  members, and never on `Management1`, a loopback, a VLAN interface, a
  tunnel or `Vxlan1`.  A port in a switchport mode keeps the mode,
  whatever address the source states beside it; a sub-interface of
  such a port is written under a `! review:` line, which holds the job
  `partial`.  A member of a port channel that has sub-interfaces of its
  own, which a source cannot mean, has no line for them, and nothing
  says so.  A port that says `no switchport` on an EOS, NX-OS, OS10
  or IOS-XE source and has neither an address nor a sub-interface is in
  no VLAN there, and has the line as well.  So has a Junos port whose
  unit 0 has `family inet` or `inet6` and no address.  Of two lines of one port,
  `no switchport` and `switchport`, the last one counts; `default
  interface <name>` is not read.  Switchport lines left on
  a port that says `no switchport` (an access VLAN, a trunk line, a mode)
  are not acted on and not in the output, and a row names the port
  (`disabled: interface <name> switchport`).  ⚠️ Up to 0.9.0 they won,
  and the port was in the VLAN on the target.
  ⚠️ Up to 0.8.2 only an Ethernet port with an IPv4 address or a DHCP
  client had it: the address of a port channel, a port's only IPv6
  address and every sub-interface of a port with no address did
  nothing on the switch, and a routed port with no address came out in
  the switch's default VLAN.  Translate such a config again.
- **A port with a switchport mode and an address holds the job.**  A port is
  switched or routed.  Where the config states both on one, the output
  has what the target can write of the two, a row names the port, and
  the job is `partial`; which of the two holds is not read.  ⚠️ Up to
  0.9.0 such a job said `completed` onto EOS, IOS-XE, NX-OS, OS10 and
  Junos.
- **A port that borrows its address is named, not translated.** `ip
  address unnumbered <interface>`: the port uses the address of the
  interface it names. The tree has no form for that and no output has
  the statement, so the port is in the output without that address. A
  row of the sections not translated names the port and the interface
  it borrows from, and the job is `partial`: write the target's own
  form, or an address, by hand. (Form: Arista's EOS 4.23.0F notes,
  read as a search excerpt and not on the page; no page was found for
  an IPv6 form, and such a line has the row too.) ⚠️ Up to 0.8.2
  nothing said it, in jobs that said `completed`.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui-64`, or `eui64`: the config states a
  prefix, and the device makes the last 64 bits from its own hardware
  address, so no config has the address and another device would make
  another one. It is in no output. A row of the sections not translated
  names the interface and the prefix, and the job is `partial`: write
  an address on the target by hand. An ordinary address beside it is
  translated. (No page of Arista's was found that has the form.) ⚠️ Up
  to 0.9.0 the prefix itself was written as the interface's address
  (`2001:db8::/64`), in jobs that could say `completed`: look for such
  an address in an old output.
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
  Arista's EOS manual, 4.37.1F, "IPv6", read as a search excerpt and not
  on the page.)  ⚠️ Up to 0.9.0 the first two were not read, and nothing
  said so.
- **A word after an interface's address that is not known.**  `secondary` and
  `link-local` are read as they are.  Any
  other word (`anycast` on an `ipv6 address` line, say) can change what
  the address is: an IPv6 address with one is left out, an IPv4 address
  is translated, and the row that names the interface holds the job
  `partial`.  ⚠️ Up to 0.9.0 the word was dropped and the address
  written as an ordinary one, on a target where another device may have
  the same, in jobs that could say
  `completed`.  Translate a config that has such a line again.
- **An interface with two IPv6 clients.**  `ipv6 address auto-config`
  and an `ipv6 address dhcp` line, if a config has one: the tree holds
  one, the DHCP client is translated, a row names the other, and the job
  is `partial`.  ⚠️ Up to 0.9.0 the later line was taken and nothing said
  so.
- **A VLAN's address with no interface of its own gets one, once.**
  A source can hold a VLAN's address on the VLAN itself: Junos folds
  the address of an `irb` unit that a VLAN binds with `l3-interface`
  onto the VLAN.  As a target, EOS writes `interface Vlan<N>` for it,
  and writes the addresses after the first `secondary`; release
  0.7.7 and earlier wrote them with no `secondary`, as primary
  addresses.  The address's anycast gateway is written with it (`ip
  address virtual`, or `ip virtual-router address`); up to 0.8.2 it
  was not.  An interface of the VLAN the source already has is
  found in any spelling, so an AOS-CX `interface vlan 101` that
  reaches the renderer untranslated no longer gets an `interface
  Vlan101` beside it (the API and the demo translate the name, and
  were not affected).
- **Paste the config as the switch prints it, with its
  indentation.**  This parser tells which lines belong to a stanza by
  their indentation.  A text with no line indented but a comment or a
  bare `!`, the
  lines of a stanza it reads (`interface`, `vlan <id>`, `vrf instance`
  / `vrf definition`, `dhcp server`, `ip dhcp pool`, `router bgp`) at the left
  margin, is refused: the job is `failed`, its error `parse failed:
  arista_eos: this text has no indentation. ...`, naming the first
  line that opens a stanza with the line after it at the margin.  It
  quotes nothing of the text.  Indentation is a space or a tab: a
  no-break space in front of a line (a paste out of a web page) is
  none, and the stanza readers take such a line for one at the
  margin, so a text indented that way is refused too.  What the
  switch itself makes of such a text
  Arista does not say.  Typed or pasted, a line runs in the deepest
  open mode that accepts it, and otherwise in a parent mode (Arista's
  manual, with its transcripts), and Arista's own config generator
  deploys a config through eAPI as a flat stream of commands, its
  indentation and `!` lines removed: so the switch most likely reads a
  flat text by the mode each command leaves open (inferred -- strongly
  for a configuration session and eAPI, less so for a file loaded with
  `copy` or `configure replace`; whether a file's indentation is
  consulted when it is there is not established).  Reading it that
  way would need the words each mode takes -- `router bgp` takes
  `vlan` and `vrf`, `group interface` takes `interface` -- and no
  Arista page lists them, so Netcanon refuses the text rather than
  guess where its lines belong.  A text in which only some lines lost
  their indentation is read by its indentation.  ⚠️ Up to 0.7.7 a
  text with no indentation was read: a `vlan <id>` block under
  `router bgp` became a second VLAN of that id, and every interface
  address, description, VLAN membership, LAG, VXLAN VNI, route
  distinguisher and route target was lost, in jobs that said
  `completed` or were `partial` for another reason; none said a line
  was not read.  Make such a translation again from `show
  running-config`.
- **A banner is text, never configuration.**  `banner login` and
  `banner motd` are printed with their body as it was typed and a line
  `EOF` in column 0 after it (so Arista's own pyeapi reads a printed
  banner): the body ends there, and a line ` EOF` with white space in
  front of it is the banner's text.  The body is the switch's to show,
  and Netcanon translates no banner.  The same holds for every other
  body that Arista's tools end at an `EOF` line, indented or not: a
  `comment` typed in a mode, RCF `code unit <name>`, a multi-line
  `action bash`, and after `protocol https certificate` a certificate
  and then its key -- a shape Arista's config generator prints, so
  each of those two bodies is taken for one only where its first line
  begins as PEM text does (`-----BEGIN`), and a printout with one
  body, or none, is read as before.  Each line of such a body is
  passed over by every reader of the parse, the Tier-3 rows and the
  check for a JSON or XML paste included (detection still reads the
  text as it came).  A body with no `EOF` line before the end of the
  text is refused (`parse failed: arista_eos: line <n> opens a block
  of text ...`): read, every line after it would be the body's text.
  So is a line that opens a body, or is in one, and ends in another
  character than a line feed -- a form feed, a vertical tab, a carriage
  return on its own (`... is a line of a banner, or of another block of
  text, and ends in a character ...`): the switch ends a line at a line
  feed, so its `EOF` line is not where those lines say, and a banner
  cut short there had its next lines read as configuration.
  ⚠️ Up to 0.7.7 a banner's lines were read as lines of the config: a
  line `username <name> privilege 15 nopassword` in a banner became
  an administrator account with no secret on the target, and a
  banner's `vlan`, `interface`, `ip route` and `ip access-list` lines
  became VLANs, interfaces, routes and a Tier-3 row, in jobs that
  said `completed`.  If you translated an EOS config with a banner (or
  any other body ended by `EOF`) with 0.7.7 or earlier, translate it
  again, and look in the old output for accounts, interfaces, VLANs
  and routes the switch does not have.
- **`router bgp` is read by relative depth, not by its width.**  The
  section's own lines are at the shallowest indentation of any of its
  lines; a `vrf <name>` or `vlan <id>` block's header has to stand
  there, and its lines deeper -- its body is every line deeper than
  it, up to the next line at the section's own depth.  So tabs, or two
  or four spaces a level, read as EOS's own three do, and a `!` inside
  `router bgp` closes no block.  A header deeper than another line of
  the section's own (a hand edit) opens no block, and its lines land
  on nothing.  An interface or a VLAN stanza takes every indented line
  as its own, at any depth: EOS places a line by the mode it is typed
  in, not by its indentation, so no depth tells a submode's line from
  the interface's -- a line this parser reads (`shutdown`,
  `description`, ...) typed inside an interface's submode (`tx-queue`,
  `evpn ethernet-segment`) is read as the interface's (no Arista
  printout shows one there).  An empty line closes nothing anywhere (a
  paste that doubled every line end reads as the config).  ⚠️ Up to
  0.7.7 the `router bgp` reader counted EOS's own widths exactly, so a
  config indented otherwise lost its MAC-VRFs, route distinguishers
  and route targets, and an empty line ended the interface, VLAN or
  `router bgp` it was in, its addresses and descriptions lost after
  it.  If you translated an EOS config indented with tabs or another
  width, or with empty lines in it, with 0.7.7 or earlier, translate
  it again: the old output may lack its MAC-VRFs, route
  distinguishers and route targets, or its addresses and
  descriptions.
- **An interface's VRF is ahead of its addresses.**  "All forms of the
  vrf command remove all IP addresses associated with the configuration
  mode interface" (Arista, EOS User Manual, "IPv4", read as a search
  excerpt).  A config can state the addresses in one stanza of an
  interface and the VRF in a later one, so the line is in the first
  stanza that is not a switched port's.  ⚠️ Up to 0.9.0 it stood where
  the source had it, and the switch lost the addresses of the stanzas
  before.
  Where interfaces that a port map gives one name are in two VRFs, no
  line is written, a review line asks you to choose one, and the job is
  `partial`.
- **A port that states two VRFs has a row.**  `vrf blue` and then `vrf
  red` on one interface (a config merged or typed by hand): the output
  has the last, with the addresses stated ahead of it, which the switch
  removes with the second line (the sentence above).  The row names the
  interface and both VRFs, does not say which is meant, and makes the
  job `partial`.  `vrf <name>` and the older `vrf forwarding <name>` are
  one statement: with one name they state one VRF.  ⚠️ Up to 0.9.0 there
  was no row, and the job could be `completed`.
- **A route whose next hop is in another VRF is left out.**  `ip
  route [vrf <name>] <prefix> egress-vrf <name> <next hop>` resolves
  the next hop in the egress VRF (Arista, "Static Inter-VRF Route").
  The tree has no form for such a route: it is not translated, and
  one `ip route: <n> route(s) whose next hop is in another VRF ...`
  row on the migrate banner counts such routes, and the job is
  `partial`.  An `egress-vrf` that
  names the route's own VRF (`default` for a route with no `vrf`) is
  read as the route.  ⚠️ Up to 0.7.7 the keyword was read as the
  route's interface: a route of its own VRF out an interface called
  `egress-vrf`.
- **A static route is read a word at a time.**  The distance is the
  number with no word before it.  `name`, `tag`, `label` and `track`
  each take the value after them, so in `<next hop> label 17 33` the
  label is 17 and the distance 33 (inferred: Ansible's module for EOS
  static routes prints that line and gives it those two values in its
  structured form).  An interface in two words (`Ethernet 5`) is one
  name.  A route to a `Nexthop-Group` has no form in the canonical
  model and is left out, as is one whose next hop is not read (`vtep
  ...`).  A `label` or a `track` is not carried, and a word that is not
  known (`metric`) ends the reading of the line.  Each is counted in an
  `ip route: ...` row and the job is `partial`.  ⚠️ Up to 0.9.0 a
  distance behind a label, a name or a tag was lost, and
  `Nexthop-Group` and `vtep` were read as interfaces.  Whether a switch
  prints a distance behind a name or a tag, or a mask in four parts, is
  not established; both are read.
- **A DNS, NTP or syslog server of a VRF other than `default` is
  left out.**  `ip name-server vrf <name> <address>`, `ntp server
  vrf <name> <host>` and `logging vrf <name> host <address>` reach
  the server in that VRF; `vrf default` is the global table, and
  such a server is read as before.  The tree has no form for a
  server's VRF: such a server is not translated, and one row a kind
  on the migrate banner (`ip name-server: <n> server(s) reached in a
  VRF other than the global table ...`, `ntp server: ...`, `logging
  host: ...`) counts them.  Add each on the target in its VRF.  ⚠️
  Up to 0.7.7 the VRF was read past, and a `MGMT` server was
  written in the global table on every target.
- **A RADIUS server of a VRF other than `default` is left out, and the
  job is `partial`.**  `radius-server host <address> vrf <name>` is not
  translated: the tree has no form for a server's VRF, and a server in
  the wrong table changes who can log in.  One row counts them
  (`radius-server host: <n> server(s) reached in a VRF other than the
  global table ...`) and shows no key.  Add each on the target in its
  VRF, with its key.  ⚠️ Up to 0.9.0 the VRF was read past: the server
  was written in the global table on every target that takes one, and
  nothing said so.
- **A login server that is not in the output makes the job `partial`.**
  `tacacs-server host`, a `radius-server host` named by an IPv6 address
  or a host name, a TACACS+ group, and a RADIUS group that names a server
  the config does not define are not translated; the rows name them, and
  one further row, `login servers: ...`, holds the job.  `management
  ldap` is a plain row.  ⚠️ Up to 0.9.0 the job could be `completed`.
- **A trunk's allowed list means what it says.**  A trunk with no
  `switchport trunk allowed vlan` line is read as a trunk of EVERY
  VLAN — the EOS default, which EOS states by the absence of the
  line — and reaches another vendor as that.  `switchport trunk
  allowed vlan none`, and a list emptied by `remove` or `except`, is
  a trunk of NO VLAN.  `add` and `remove` on an interface's first
  allowed line start from every VLAN.  As a target: every VLAN is
  written as
  a trunk with no allowed line (never the ids, which are one line of
  some 19,000 characters); no VLAN is `switchport trunk allowed vlan
  none`; any other list is written as ranges, in ascending order
  (`1-99,101-4094`; two ids in a row as `10,11`), and so is a list
  kept on a port that is
  not a trunk.  ⚠️ Up to 0.8.2 a list was written id by id, so a
  list of thousands of ids, such as `2-4094`, was one line of some
  19,000 characters.  Release 0.7.7 and
  earlier had one value, an empty list, for a trunk that allows no
  VLAN and for one that states no list: a `none` trunk came out here
  as a trunk of every VLAN, and a trunk with no list reached Junos,
  OS10 and AOS-S carrying none — check trunks translated that way.
  A port-channel member (`channel-group N`) that says `switchport
  mode trunk` and states no list carries its port-channel's list,
  where the port-channel states its mode; where it states none, or
  has no stanza, the member is a trunk of every VLAN (up to 0.8.2 it
  was one in every case).
  A port with a `switchport trunk` line and no `switchport mode
  trunk` line is NOT a trunk: an EOS port is an access port until it
  is told otherwise, and keeps a trunk line without acting on it.
  Such a port is what its mode line says, or, with none, an access
  port where it states an access VLAN.  It keeps its trunk lines, is
  given nothing from the default (no list, no native VLAN), and its
  lines are written back under it when EOS is the target, as EOS
  keeps them.  Up to 0.8.2 the parser read such a port as a trunk,
  even after `switchport mode access`, and a trunk line below
  `switchport access vlan 10` dropped the access VLAN: an access port
  in VLAN 10 that kept a trunk line lost VLAN 10 on every target.
  On such a port an `add` or a `remove` on its first allowed line is
  read from nothing, not from every VLAN (a known limitation).  A
  trunk keeps a `switchport access vlan` line the same way, without
  acting on it, and the line is written back under the trunk.  Up to
  0.8.2 the parser dropped it where it came ahead of `switchport mode
  trunk` (the order EOS prints), and the renderer wrote none.  The
  vendors' own sentences are in the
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
  **What an EOS switch does with a native VLAN its list leaves out
  is not established**: Arista's manual words the list as a list for
  tagged traffic in one sentence and as the port's VLAN membership
  in another, and no account of the case was found.  As a target, an
  AOS-S port that is untagged in one VLAN and tagged in others, and
  an OS10 trunk with an access VLAN, are written with that VLAN on
  the allowed line beside the native line (`switchport trunk native
  vlan 10`, `switchport trunk allowed vlan 10,20,30`).  Release
  0.7.7 and earlier left it off the allowed line, in jobs that said
  `completed`: check the allowed list of every trunk with a native
  line migrated then from AOS-S or OS10.  **A trunk that states no
  native VLAN has native VLAN 1** (Arista: "The default native VLAN
  for all interfaces is VLAN 1.").  Where its allowed list holds
  VLAN 1 -- the list names it, or there is no allowed line -- a
  port that says `switchport mode trunk` is read as carrying VLAN 1
  untagged, and Junos, OS10 and AOS-S are written so
  (`native-vlan-id 1`; `switchport access vlan 1`; `untagged`).
  Release 0.7.7 and earlier wrote VLAN 1 TAGGED on those three, in
  jobs that said nothing: check such trunks migrated then.  Where
  the list leaves VLAN 1 out nothing is filled in.  That is a
  native VLAN outside its list, and what an EOS switch does with
  one is not established (above): the trunk is read as having no
  untagged VLAN, which says nothing about the switch.  As a
  target, no `switchport trunk native vlan 1` line is written for
  a trunk whose list holds VLAN 1: it is the default, and no real
  EOS capture prints the line.  A `vlan 1` line IS written where a
  trunk of the source carries VLAN 1 untagged by its platform's
  default, though the source may have no word for VLAN 1 and no
  real EOS capture prints the line: the tree has the VLAN, and
  every VLAN of the tree is declared.  A port that carries NO VLAN
  untagged at its source and has VLAN 1 on its list (a Junos trunk
  of `vlan members all` with no `native-vlan-id`, say) is written
  `switchport trunk native vlan tag` (Arista: "tag interface drops
  all untagged frames."), where it was written no native line and
  carried VLAN 1 untagged by that default.  What such an interface
  SENDS for VLAN 1 is not on Arista's page: check it on the switch.
  As a source, `switchport trunk native vlan tag` is read as no
  untagged VLAN, and comes back as it went where the trunk's list
  holds VLAN 1.  Where the list leaves VLAN 1 out it comes back with
  no native line, and what EOS does with untagged frames on such a
  trunk is not established.  The id and `tag` are one argument of
  the line, so the one met last stands.  The
  Cisco line `vlan dot1q tag native` is read as well, as words, and
  is not written: no line for every trunk is in Arista's VLAN
  pages.  The VLAN pane's map keeps to that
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
- **MLAG is NOT translated** — corrected 2026-09-24; this entry
  previously claimed the parser "round-trips the peer-link mapping",
  which was wrong in both halves.  There is no MLAG or peer record on
  the canonical tree and no codec models one, so neither the
  `mlag configuration` block (domain-id / peer-address / peer-link) nor
  the per-bundle `mlag <N>` marker reaches the canonical tree or the
  rendered output.  What *does* round-trip is the Port-Channel itself —
  its name, members and description, via `CanonicalLAG` — and
  cross-vendor renaming of that name works.  That is a LAG surviving,
  not an MLAG surviving: a bundle that was dual-homed across the peer
  pair becomes an ordinary single-chassis Port-Channel on the target.
  Both halves are now reported in the Tier-3 banner (with the bundle id,
  so you can see which Port-Channels changed meaning) rather than
  dropped silently.  The same defect, and the same fix, applies to Dell
  OS10's VLT — see [`dell_os10.md`](dell_os10.md).
- **`channel-group` emission on member Ethernets** — render-side
  bug fixed early in the codec history (`channel-group N mode
  <mode>` on member Ethernet interfaces was missing); regression
  test pinned in `tests/unit/migration/test_arista_eos.py`.
- **EVPN/VXLAN ship-before-wire** — schema shipped early; render
  + parse for `interface Vxlan1` and per-VLAN VNI mappings stabilised
  in Wave 10β-B.
- **`service routing protocols model multi-agent`** is neither read
  nor written: it is a row of the Tier-3 list (`service routing`),
  and no output has it, EOS included.  Re-add it by hand on an EOS
  target.
- **A VLAN name with white space or a double quote** (a RouterOS
  comment, say) is written onto EOS with each run of white space as
  `_` and each double quote as `'`, beside a `review:` line, and the
  job is `partial`.
- **`Vlan<N>` is the only name EOS has for the interface of a
  VLAN.**  Given another in the rename modal (`users`), it is written
  under that name once, with its addresses; the job lists the entry in
  `unshown_entries` and is `partial`, since that is the interface of
  no VLAN.  On a port or a loopback the addresses are there and a
  warning says the VLAN has no interface.  Dropped, the interface is
  gone and its VLAN stays.  ⚠️ Up to 0.8.2 EOS output wrote
  `interface Vlan<id>` again in each case.  A
  loopback that is the VXLAN source can be renamed or dropped there:
  dropped, the VTEP is written with a review line where its `vxlan
  source-interface` line was, and the job says the VTEP lost its
  source.  ⚠️ Up to 0.7.7 that line named `Loopback0`, whatever the
  source had named.
  To give a VLAN another id, renumber it on the VLANs pane, which
  takes its interface with it.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **Declaring an Arista switch as the source or target device** --
  the 7050X, 7050X3, 7060X (which holds the 7260X models) and 7280R3
  are model families with
  one mode, `standalone`: a switch on its own.  The two switches of an
  MLAG pair are two devices; declare each, and translate each config
  on its own.  A single-lane port is `Ethernet<port>` and a QSFP+,
  QSFP100, OSFP or QSFP-DD port is listed as one interface, its first
  lane (`Ethernet49/1`), as EOS names a multi-lane port configured as
  one interface.  With no device declared, the translator reads such a
  name as a breakout lane, which most targets have no name for: the
  job lists it and is `partial` until a port map or a declared pair of
  devices places it.  A port broken out into lanes is not modelled: the
  names of its other lanes (`Ethernet49/2`) come back as
  off-inventory, and so do those of a 7050X's QSFP+ port that still
  runs as four 10G interfaces, its default.  A 7050QX-32's ports 25-32
  run at 40G only and have no lane (`Ethernet25`); that is `inferred`,
  from two public running-configs, as is a 7050SX3-48C8's panel.  The
  management port is `Management1`.  The models not described (the
  2RU and MXP 7050X models, the 7050CX3-32C, the 7280CR3-36S family,
  the 7260QX-64 and others) are listed, with the reason, in each
  family's file.  The source switch is read from the config's `!
  device:` comment line (`! device: leaf1 (DCS-7050SX3-48YC8,
  EOS-4.32.1F)`); a line that names a vEOS or a model no family
  describes is answered with a note, and the device is declared by
  hand.

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md)
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md)
