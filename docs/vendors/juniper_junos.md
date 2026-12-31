# Juniper Junos — What works for me?

If you operate Juniper Junos devices and want to know what Netcanon
does for you, this is the page.

## TL;DR

- **`juniper_junos`** — `set`-form CLI parse + render.
  **Certification: certified.**  Bidirectional.

The codec works against `show configuration | display set` output
across Junos majors from 15.1 through 25.4, and reads the
hierarchical output of `show configuration` too — what of it is
read, and what is not, is under *Common gotchas* below.  Fixtures
cover QFX, EX, vMX-style routers and one vSRX; the set-form grammar
is consistent across Junos platform families, so other SRX and MX
configs parse + render through the same pipeline (insofar as the
surfaces overlap with Tier 1+2; SRX firewall / NAT / VPN are Tier 3
regardless).  Where the grammar is NOT the same across families, the
output is the EX / QFX form: a bundle's members are written under
`ether-options` (below, "LAGs").

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname` (via `set system host-name`), `domain`, DNS / NTP /
  syslog servers
- The time zone (`set system time-zone`): a name of the tz database,
  or `GMT±N`, which is the database's `Etc/GMT±N` (the same POSIX
  sign) and is written back as `GMT±N`.  An abbreviation (`PDT`) is
  not read, and a row says so; a config that states no zone gives the
  output none, and Junos keeps its default, UTC
- Interfaces — `set interfaces <name> unit <N> family inet address`
  CIDR form; IPv4 + IPv6; per-unit and bare-interface forms.  A DHCP
  client (`family inet dhcp`) beside a static address, which another
  platform's interface can have, is a `# review:` line and the job is
  `partial`; ⚠️ up to 0.8.2 it was left out with no word.  The client
  is read with whatever options it has, under its older name
  `dhcp-client` too, and from an `interface-range`; it is written with
  no option, and a row names those left out (`vendor-id`,
  `client-identifier`, `update-server`, ...) and no value.  ⚠️ Up to
  0.8.2 only the bare line was read: a port whose client had an option
  came out with no address, in jobs that said nothing of it
- Several IPv4 addresses on one unit are equals, and the primary one
  is the lowest, or the one stated `primary`.  The word is read, and
  is written where the source's primary address is not the lowest;
  onto a platform with one primary address an interface, the others
  are `secondary`.  `preferred` is not read, and is a row.  ⚠️ Up to 0.8.2 no
  address was marked, and EOS, NX-OS, IOS XR, AOS-CX and OS10 were
  written each as a line that takes the place of the one before it:
  translate such a config again
- An interface that takes its IPv6 address from the network: `family
  inet6 dhcpv6-client` with the three statements Juniper calls
  mandatory, `client-type` (`stateful` from a DHCPv6 server,
  `autoconfig` from a router's advertisements), `client-ia-type ia-na`
  and `client-identifier duid-type duid-ll`.  The type is read; the
  block's other statements (`vendor-id`, `rapid-commit`, a delegated
  prefix) are not, and a row names them, as it does the IPv4 client's
  options.  Beside a static address it is a `# review:` line,
  as the IPv4 client is.  ⚠️ Up to 0.8.2 the block was written with
  none of the three, which Junos does not commit, and an interface that
  takes its address from advertisements was written with no IPv6 at
  all, in jobs that said nothing of it: translate such a config again
- A GRE (`gr-`) or IP-IP (`ip-`) tunnel's two ends, `tunnel source
  <address>` and `tunnel destination <address>` under its unit, IPv4
  or IPv6.  Juniper's GRE page puts IPv6 ends on MX routers from
  17.3R1; on QFX and EX switches the outer address must be IPv4, so
  an IPv6 end written for one of those is not one it takes.  ⚠️ Up to
  0.8.2 neither end was read or written, and no row said so: a GRE
  tunnel came out with no ends, in a job that said `completed`.  Any
  other statement of the block (`key`, `ttl`, the destination's
  `routing-instance`, a source or a destination that is not an
  address) is a row that names the statement and a few tunnels, and
  no value.  Onto Junos a source that is an interface, a destination
  that is a host name, and a tunnel under a name that is not a `gr-`
  or `ip-` device are each a `# review:` line, and the job is
  `partial`.  The port translator gives an IOS-XE, EOS or NX-OS
  `Tunnel0` no Junos name: map it to one (`gr-0/0/0`) and its ends
  are written
- VLANs (`set vlans <name> vlan-id <id>`, and its `description`) with
  VLAN-centric membership projection
- Static routes (`set routing-options static route <destination>
  next-hop <address>`, and under `rib inet.0` / `rib inet6.0`,
  where an IPv6 route is and where the render writes one), in the
  global table and in a routing instance (`rib
  <instance>.inet6.0`).  ⚠️ Up to 0.7.7 no `rib` line was read,
  and an IPv6 route was written under `routing-options static`.
  A route's `preference`, a `qualified-next-hop <address>
  preference <n>` and `static defaults preference <n>` are read
  as each next hop's distance, and written back as `next-hop`
  with one `route <destination> preference <n>` line and a
  `qualified-next-hop` for each other next hop.  ⚠️ Up to 0.7.7
  no preference was read or written, and a floating route came
  out equal-cost with its primary.
- LAGs (`ae<N>` aggregated-ethernet, reconciled with cross-vendor
  names like `Port-channel<N>` / `trk<N>`).  A port joins one with
  `802.3ad ae<N>` under `ether-options` (EX), `gigether-options` or
  `fastether-options` (routers and SRX, per Juniper's `802.3ad`
  statement pages), on the port or on an `interface-range` it is a
  `member` of; only an `ae<N>` is read as a bundle's name.  Another
  word after `802.3ad` -- link protection's `primary` / `backup`, a
  member's own `lacp` (`force-up`, `port-priority`) -- has no form in
  the tree and is one row of the banner for every port that states
  it.  Written back, the membership is in the EX form, `ether-options
  802.3ad ae<N>`; Juniper's router page lists the statement under
  `gigether-options` and `fastether-options` only, and whether a
  router takes it under `ether-options` is not established: onto an
  MX or SRX, move the line under the port's own container before
  committing.  ⚠️ Up to 0.8.2 only `ether-options` on a port was read
  -- a router's bundle came out with no member, in a job that said
  `completed` -- and any word after `802.3ad` was taken for a
  bundle's name, so `802.3ad lacp force-up` moved the port into a
  bundle called `lacp`.  Translate such a config again.
  Written from another vendor, a LAG takes the number its name ends
  in (`Port-Channel10` is `ae10`) where no other bundle and no
  interface of the config has it, and otherwise the lowest free one;
  no two LAGs have one number.  An address, a VRF or a DHCP pool
  follows the LAG by its name in the port map: where the LAG has kept
  a name that is no bundle's (`bond-wan` mapped to itself), those
  lines have the old name while the member ports are in `ae<N>`.  A
  `# review:` line and a warning of the job say so, with the number,
  and the job is `partial`; an entry from the LAG's name in the source
  to that `ae<N>` moves them.  ⚠️ Up to 0.8.2 a LAG whose name has no
  digits could be given another LAG's number, and the ports of both
  were one bundle: translate such a config again.
  A member link is written with its own physical settings and its
  bundle, and with no logical unit: the unit -- its family, its VLANs,
  its addresses -- is the bundle's, on `ae<N>`.  Juniper's examples
  configure nothing of a unit on a member, and operators report that
  Junos refuses to commit one there.  IOS-XE, NX-OS and EOS print a
  port-channel's switchport lines on each member as well: the bundle
  is written with what its own stanza states, or -- where it states
  nothing -- with what every member states alike (so is an AOS-S
  trunk whose VLANs are listed by its ports).  A member that states
  more than its bundle carries (other VLANs, an address, a DHCP
  client, a tag) is a review line above the member's line, and the
  job is `partial`.  ⚠️ Up to 0.8.2 each member's lines were written
  as the member's own `unit 0` -- a config Junos does not commit -- in
  jobs that said `completed`.  Translate such a config again.

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- SNMP v1/v2c/v3 USM — `set snmp v3 usm local-engine user`
  authentication-key + privacy-key forms; VACM mappings via
  `security-to-group`.  Under `set system processes snmp disable` the
  SNMP process does not run (Juniper, "Disabling SNMP on a QFX
  Series", Junos 13.2): no community, user or trap host is read, and a
  row counts them; up to 0.8.2 they were written as in force.  `set
  snmp interface` names the interfaces requests are taken on, which
  the tree does not hold: the communities and the users are written,
  the output answers them on every interface, and the row says so.  A
  user whose group restricts it is left out,
  with every trap host sent notifications as it, and a row (`snmp v3
  usm local-engine user`) counts them and names neither: a `vacm
  access` entry of the group for USM users (`security-model usm` or
  `any`) that names a `read-view`, `write-view` or `notify-view` that
  is not every object (a view of `.1`, `1` or `iso`, `include`, and
  nothing else), a view the config does not define, a view with an
  `oid` that says neither `include` nor `exclude`, or an entry under a
  `context-prefix` (a routing instance's context).  The tree holds a
  user's group by its name only, and written without its view the
  user would read more objects, or be in a group the output does not
  declare; up to 0.8.2 such a user was written onto every target that
  writes one.  A user whose group has no access entry, or only an
  entry of `v1` or `v2c`, is kept, as is a user in no group.  What
  a kept user's group grants it -- read access to every object, or
  read and write access to it, from the access entry the user meets --
  is held, and an output declares the group with it (as `set snmp v3
  vacm access group <g> default-context-prefix security-model usm
  security-level <level> read-view all-objects`, and `write-view` where
  it writes, beside `set snmp view all-objects oid .1 include`).  A
  user that meets no access entry of its group (none at its level or a
  weaker one, or only one of `v1` or `v2c`), or that is in no group,
  reads nothing, and the tree says so: an output that has groups writes
  it into its group and declares no entry it meets, with no line; onto
  NX-OS, whose group is a role, and RouterOS a `review:` line says so.
  Onto another platform a user whose access entry names no read view
  -- it reads nothing on Junos, which the tree does not hold -- is
  written into its group under a `review:` line, and the job is
  `partial`; between two Junos configs no line is written, since the
  output keeps the user reading nothing.  Up to 0.8.2 every kept user
  was written into a group the output did not declare.  So a
  group whose notify view is some notifications, which up to 0.8.2
  was a row beside the host sent as its user, now leaves the user and
  the host out.  Every `snmp community` is read,
  `authorization read-write` as read-write, and `read-only` or no
  statement as read-only; one with any other statement (a
  `client-list-name`, a `view`, a `routing-instance`) is left out,
  with a row.  With no `clients` statement every client may use a
  community; a `clients` entry with no `restrict` grants its network,
  and one closed by an entry that restricts every other host
  (`default restrict`, which Juniper recommends to deny every client
  not granted, or `0/0` / `0.0.0.0/0 restrict`, its example's form
  for "all other hosts") is read as the networks the community is
  answered from (`clients`): IPv4 first, in address order, host bits
  cleared, a bare address as `/32` or `/128`
  ([SNMP Communities](https://www.juniper.net/documentation/us/en/software/junos/network-mgmt/topics/topic-map/snmp-communities.html)).
  A list that grants and has no such entry, or that restricts a
  narrower network, is left out, with a row: what it does to a host
  it does not name is not stated.  Where the list is closed by the
  IPv4 space alone, whether an IPv6 manager it does not grant is
  refused is not stated either, and the list read refuses it.  As a
  target, each network of a list is written as a `clients` entry,
  IPv6 included (the
  [`clients`](https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/statement/clients-edit-snmp.html)
  statement names IPv4 and IPv6 client addresses), closed by
  `clients default restrict`, which is also the form of a community
  no host may query.  So a FortiOS, RouterOS or VyOS community
  restricted to its hosts arrives restricted to them.  A trap
  group's name is the community its
  v1 / v2c traps are sent with: a source group's hosts are read with
  its name as their community, and a trap host goes in a group named
  by the community its source sends it (the tree's first, where the
  source names none for it), one the device does not state
  included; with none it is a `review:` line.  Up to 0.7.7 every
  host went into a group called `targets`, a community nobody
  wrote, and up to 0.8.2 a source group's name was not read: its
  hosts were sent the tree's first community.  A group's
  `categories` are not carried.  A group that states a
  `destination-port` other than 162, a `routing-instance` or a
  `logical-system` sends its targets where the tree has no form
  for (every output writes a host in the global table, to port
  162): its hosts are left out, and the row `snmp trap-group`
  counts them.  Up to 0.8.2 they were read as hosts of the global
  table.  A host another platform sends v1/v2c informs is a
  `review:` comment, not a target: a trap group sends its targets
  traps, and Junos sends an inform only through SNMPv3 (`type
  inform`), of which the tree holds none.  The job is `partial`.
  A host sent SNMPv3 notifications as a user is never a trap group,
  whose name is a v1 / v2c community.  Junos sends such a host
  notifications through four statements together
  ([SNMPv3 Traps](https://www.juniper.net/documentation/us/en/software/junos/network-mgmt/topics/topic-map/snmpv3-traps.html);
  [Access Privileges for an SNMP Group](https://www.juniper.net/documentation/us/en/software/junos/network-mgmt/topics/topic-map/access-privileges-for-an-snmp-group.html)):
  a `target-address` with a `tag-list` and its `target-parameters`
  (the user and the level), a `notify` entry of `type trap` whose
  tag is on that list, and a `notify-view` in the `vacm access`
  entry of the user's group -- with none, the group sends nothing.
  As a target each such host is written as all four, beside a user
  the output writes in a group, with a notify view of every
  notification (`snmp view all-notifications oid .1 include`), as
  the `snmp-server host ... version 3` line of IOS-XE, NX-OS, EOS
  and OS10 gives the user's group.  A host whose user is not
  written, or is in no group, is a `review:` line naming the host
  and the user, and the job is `partial`.  An address the source
  sends v2c traps and v3 notifications both is written both ways: a
  trap group and a target address hold no place in common.
  As a source a host is read only where every statement of it is
  one the parser reads and the device sends the host something: the
  parameters say `v3` and `usm`, a `type trap` entry's tag is on its
  list, and the user's group has a notify view at the host's level
  or a weaker one.  An `inform`, a `port` other than 162, a
  `routing-instance` or a `notify-filter` stays a row of the parse,
  and so does every statement of such a host; a notify view of some
  notifications is a row beside the host it sends them to.  Up to
  0.8.2 every one of these statements was a row, and such a host
  was a `review:` line as a target.
  A v3 user's protocols are written as the statements Juniper's
  `junos-conf-snmp` YANG module names them (21.4R1 and 24.2R1):
  `authentication-md5`, `authentication-sha`, and from 21.1R1
  `authentication-sha224` to `authentication-sha512`; and
  `privacy-des` (deprecated in 24.2), `privacy-3des`,
  `privacy-aes128`, and from 24.2R1, on the platforms Juniper lists
  for it, `privacy-aes256`.  An older release, or another platform,
  refuses such a statement.  Junos has no AES-192, so a user of it is
  a `review:` line in place of the user, and the job is `partial`;
  up to 0.8.2 it was written `privacy-aes192`, which Junos does not
  have.  MD5, SHA-1 and SHA-224 give a key shorter than AES-256
  takes, and
  the two methods of extending it in use (Cisco's and the AES
  draft's) do not decrypt each other's users; no Juniper page found
  says which Junos uses, so a user from another platform with such
  a pair is written under a `#` comment line that asks for a check
  on the device, and the job is not held.
- DHCP server pools — `access address-assignment pool` and a
  `dhcp-local-server` group that binds the pool's interface; the
  legacy `system services dhcp pool` form is read and never written.
  The group binds a logical interface: a pool on a port is bound to
  its unit 0 (`ge-0/0/1.0`), and a group on `ge-0/0/1.0` is read as
  the port's own record, where its addresses are.  ⚠️ Up to 0.8.2 the
  pool was read on `ge-0/0/1.0`, a name no interface record has, so
  another vendor's output served it nowhere or under a `review:`
  line; and a pool of another source was bound to the bare port.
  A pool the source states no range for is written as its network,
  which Junos hands out itself ("If no range is specified, the pool
  will use all available addresses within the subnet specified",
  Junos DHCP User Guide).  Juniper's reference of `range` names its
  `low` and its `high` and does not say what a range with one of
  them is, so a pool that states one end is written from that end to
  the other end of its network's hosts, less the addresses the output
  gives its own interfaces (the largest run where those leave
  several), under a `# review:` line.  A pool there is no address of
  to write (no network and not both ends of a range, a range outside
  its network, no address left) is a `# review:` line in place of its
  lines, with no group.  Each review line is a warning of the job
  too.  Two pools on one interface, one for each of its addresses, are
  two pools of the output: the first is named after the interface
  (`pool_irb_101`), and each other has a number after it that gives a
  name no other pool has (`pool_irb_101_2`).  The interface is bound
  once, since Juniper's page on `interface` of the DHCP local server
  says that the same interface cannot be in more than one group; Junos
  picks a pool by its network.  Juniper's DHCP guide configures a
  server on an interface's primary address only, so a pool from another
  vendor whose network is not the primary address's has a `# review:`
  line that it may not be served, and the job is `partial`; whether
  Junos serves it has not been seen.  So has a pool that a VLAN map
  brings onto another VLAN's interface, from a Junos config too.  Two
  pools of ONE network on one interface are one pool of the output,
  since Juniper's page on address-assignment pools says that two with
  one network prefix cannot be created: it has the addresses of both
  and the options (router, name servers, lease, domain) of the first,
  and where the second's differ a `# review:` line names what is left
  out and holds the job.  ⚠️ Up to 0.9.0 the two had one
  name, so the second pool's network was written over the first's, in
  a job that could say `completed`.
  As a source, a pool is on the interface that serves it.  A server
  group can bind many interfaces, and Juniper's pages say that a pool is
  picked by the network of the interface a request comes in on, unless
  `pool-match-order` puts another method before `ip-address-first`.  So
  a pool goes on the bound interface that has an address in its network
  (of several, the one of the group with the pool's name, or else the
  first).  Only interfaces of no routing instance are looked at, since
  the DHCP server of an instance is not read.  Where none has such an
  address, the pool goes on the last interface of the group with its
  name, or of the one group for the one pool.  A row holds the job
  `partial` for a bound interface that no pool is on (`interface all`
  too), for a pool on no interface where a group binds a range (`upto`,
  not expanded), and for a pool with more than one `router`, of which
  the last is translated.  None is given where the output keeps those
  lines in their configuration group.  A config with no pool at all has
  such a row and is not held for it: its server may ask a RADIUS server
  or relay.  ⚠️ Up to 0.9.0 the last interface of each group was taken
  whatever its address, so a pool could be written on another VLAN's
  interface, or on none, in a job that said `completed`; and an
  interface under `exclude` was read as bound.
  A pool is read as every run it hands out: its
  ranges (ranges that meet or overlap are one run) or, with none, its
  network.  What it excludes (`excluded-address`, `excluded-range`,
  and the older form's `exclude-address`) is taken out of that, with
  the device's own interface addresses, unless it takes out none of
  what the pool hands out, when the pool is read as it was.  The
  largest run (of two as large, the lower) is the pool's range, and
  the others are held beside it, each with both its ends stated, and
  written as ranges of their own (`r1` the largest, then `r2` and
  on); a target that writes one run of a pool is given the largest,
  and the job is `partial` for the others.  ⚠️ Up to 0.8.2 such a pool
  was read as its largest run, and a row said the others.  A row of
  the sections not translated names a pool with a range that cannot
  be read, one that states neither a network nor a range, one whose
  exclusions leave it no address (not translated), and one with an
  exclusion that cannot be read (not taken out).  A
  pool from another vendor with both ends of a range and no network is
  written with the network of the address of its interface that holds
  the range, under a `# review:` line (Juniper's procedure configures
  a pool's network, and does not say what a pool with none does), or,
  where no such address is in the output, is a `# review:` line in
  place of its lines.  ⚠️ Up to 0.8.2 it was written with no `network`,
  and nothing said.  A lease that does not end (an IOS-XE, EOS or
  AOS-S `lease infinite`, a FortiOS `lease-time 0`) is written
  `maximum-lease-time 4294967295`, the top of the range
  [Juniper's reference](https://www.juniper.net/documentation/en_US/junos13.2/topics/reference/configuration-statement/maximum-lease-time-edit-access.html)
  gives the statement (Junos 12.3 and 13.2; the current page is not
  found), which it calls the equivalent of DHCP option 51:
  [RFC 2131 §3.3](https://www.rfc-editor.org/rfc/rfc2131#section-3.3)
  reserves that value for infinity
- Local users with hashed passwords.  Between two Junos configs an
  `encrypted-password` is written as it was, whatever its form
  (`$1$`, `$5$`, `$6$`, `$9$`).  From another platform an MD5 crypt
  (`$1$`) or SHA-512 crypt (`$6$`) hash is written as
  `encrypted-password` (a Cisco type 5 or type 10 secret too, read
  by the crypt id of its payload; up to 0.8.2 a type 10 was left
  out), and the job warns of each MD5 crypt it carries, a weak hash;
  any other form, a SHA-256 crypt (`$5$`)
  included, is a `review:` line in place of the user.  A `$9$` secret
  is Junos's own reversible form, and no other target takes it.  A
  user with no `authentication` (a
  `remote` template for RADIUS or TACACS+ login) is a `review:` line
  on every target, Junos included: no target writes an account with
  no password
- **`apply-groups`** + group content — between two Junos configs
  that move no port name, each applied group's body is
  written back statement for statement (Junos-specific structural
  primitive); see *Common gotchas*
- Routing instances + VRFs

## L3 redundancy: VRRP + virtual-gateway-address anycast

**New in v0.2.0** (Waves B + C — VRRP and anycast-gateway wire-up).

Junos's grammar is distinctive: every redundancy sub-command nests
under a parent `family inet address <X>/<prefix>` line, so the
address acts as the binding anchor.  The canonical model keeps a
unit's groups beside its addresses (`vrrp_groups` on
`CanonicalInterface`), and the parser keeps no record of which
address each was under.  The renderer writes each group once:
under the first address of its unit whose subnet holds one of its
virtual addresses, else under the unit's first address.  Where the
unit has another address, a virtual address outside the chosen
address's subnet is said in a `# review:` line and a warning of the
job.  ⚠️ Up to 0.7.7 every group was written under every address of
its unit, a group of one subnet under an address of another
included.  No committed input has a `vrrp-group`: the grammar is
held by synthetic tests
(`tests/unit/migration/codecs/juniper_junos/test_a_vrrp_group_under_its_address.py`).
The QFX10K2 fixture (`ksator_labmgmt_qfx10k2_junos173.set`)
exercises the anycast half below.

### Classic vrrp-group grammar

```text
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 virtual-address 10.1.1.1
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 priority 200
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 no-preempt
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 authentication-type simple
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 authentication-key "OPAQUE-KEY"
set interfaces ge-0/0/0 unit 0 family inet address 10.1.1.5/24 vrrp-group 10 track interface ge-0/0/1
```

Sub-commands handled: `virtual-address`, `priority` and
`advertise-interval` (up to 255), a `fast-interval` of whole
seconds (`fast-interval 2000` is two seconds), `preempt` / `no-preempt`,
`accept-data` (no canonical form),
`authentication-type` + `authentication-key` (merged into the
canonical `<scheme>:<value>` form), `track interface` with its
`priority-cost` (held as the tracked interface's decrement; a cost
outside Juniper's 1 through 254 is not read, and a row names the
group).  A group has no `description` in Juniper's syntax: the one of
another platform's group is not written (⚠️ up to 0.8.2 it was, as a
statement no Juniper page found has; the parser still reads it).  Any other statement of a group -- a `fast-interval`
that is not whole seconds (a row of its own: the tree holds seconds), `preempt hold-time`,
`track route`, `track priority-hold-time` -- is not read, and a row
names the group; the group is translated without it.  ⚠️ Up to 0.8.2
such a statement was dropped with nothing said.  Multiple groups can
attach to the same address.

`set protocols vrrp version-3` turns version 3 on for every VRRP
group of the device, and is read so: each group of such a config
holds version 3 (`vrrp_version`).  A group of a config without it
holds none: Juniper's pages say how version 3 is turned on, and not
what a group runs without it.

The renderer writes `set protocols vrrp version-3` where as many of
the groups it writes state version 3 as state version 2, or more (the
rule NX-OS and OS10 follow, each with one version for the switch), and
no version otherwise.  A group whose source states the other version,
or that states none on an output with `version-3`, is written under a
`# review:` line that says so, and the job is `partial`: a router of
version 2 and one of version 3 of one group do not peer.  Under
`version-3` a group's key is not written, and a review line says so:
VRRP version 3 has no authentication (RFC 5798).  Under `version-3`
a group's interval is written `fast-interval`, in milliseconds:
Juniper's [Configuring VRRP](https://www.juniper.net/documentation/us/en/software/junos/high-availability/topics/topic-map/vrrp-configuring.html)
says that once VRRPv3 is on, `advertise-interval` does not set the
interval and `fast-interval` does (10 through 40,950 milliseconds).
The default of one second is not written, as without `version-3`.
An interval longer than 40 seconds is not written, under a `# review:`
line that names it, and the job is `partial`.  A group of version 2
runs what Junos runs without `version-3`, which is not established, so
the path stays declared `lossy`.  ⚠️ Up to 0.8.2 no version was
written, and `version-3` was lost even from Junos to Junos.

### Anycast-gateway (virtual-gateway-address)

DC-fabric anycast on the IRB unit — both halves of the surface
arrive on one `set` line:

```text
set interfaces irb unit 2021 family inet address 10.221.0.5/16 virtual-gateway-address 10.221.0.1
set interfaces irb unit 2021 family inet6 address fd20:2021::5/64 virtual-gateway-address fd20:2021::1
set interfaces irb unit 2021 family inet6 address fe80:2021::1/64
set interfaces irb unit 2021 virtual-gateway-v4-mac 02:00:21:00:00:01
set interfaces irb unit 2021 virtual-gateway-v6-mac 02:00:21:06:00:01
```

Canonical mapping:

- `family inet address X/M virtual-gateway-address Y` populates
  `CanonicalIPv4Address(ip=X, prefix_length=M,
  virtual_gateway_address=Y)` — both halves on the same record.
- `family inet6 address X/M virtual-gateway-address Y` mirrors the
  IPv4 path onto `CanonicalIPv6Address`.  The auto-emitted
  `fe80::/10` link-local lives on a SEPARATE record with
  `scope="link-local"` and no anycast companion.
- `virtual-gateway-v4-mac <MAC>` / `-v6-mac <MAC>` are per-IRB-unit
  (one MAC per address-family per unit) and apply to every
  global-scope address on the unit.  They land on
  `CanonicalIP{v4,v6}Address.virtual_gateway_mac`; the MAC line can
  come BEFORE or AFTER the address lines (order-independent parse).
- `set interfaces irb unit N mac <MAC>` is Juniper's other anycast
  gateway, the one of its edge-routed EVPN-VXLAN fabric: the unit has
  the same address and the same MAC on every switch, and no
  `virtual-gateway-address`, whose address Juniper says must differ
  from the unit's own.  The unit's addresses are read as gateways
  (`virtual_gateway_address` equal to `ip`) where the VLAN that names
  the unit (`l3-interface irb.N`) has a VNI and the unit has no
  `virtual-gateway-address` and no VRRP group.  Any other unit's `mac`
  is a row of the banner, which names the unit and not the MAC.
- The gateways of NX-OS (`fabric forwarding mode anycast-gateway`),
  Arista (`ip address virtual`) and a Catalyst (`mac-address`) are of
  that second kind, and are written so.  A `# review:` line stands
  beside one whose source states no MAC or a second MAC, and one on a
  port that is no IRB unit; each holds the job.  So does the line for a
  gateway of either kind whose VLAN has no VNI in the output: Juniper
  describes both for an EVPN-VXLAN fabric, and without one the way is
  VRRP between the switches.  (Junos to Junos, no such line is
  written.)
  ⚠️ Up to 0.8.2 such a gateway was written `address X/M
  virtual-gateway-address X`, with no MAC, and `mac` was not read,
  which nothing said.

### Known limitations

- **No system-wide anycast-gateway MAC.**  Junos states a gateway's
  MAC on its IRB unit.  The one a source sets for the whole switch
  (Arista's `ip virtual-router mac-address`, NX-OS's `fabric
  forwarding anycast-gateway-mac`) is written on each unit that has a
  gateway: as `mac` where the gateway is the unit's own address, else
  as `virtual-gateway-v4-mac` / `-v6-mac`.  Where no address of the
  config has a gateway it is not written, so the matrix declares
  `/anycast-gateway-mac` `lossy`.  ⚠️ Up to 0.8.2 it was never written.
- **Which address a group was under is not kept.**  Junos binds the
  group to an address; the canonical model is interface-scope.
  The renderer places a group by the subnet of its virtual
  address (above), so a group whose virtual address is in no
  subnet of its unit goes under the unit's first address, with a
  review line where the unit has another.  Whether Junos commits
  such a group is not established.
- **A track's `priority-cost` is the tree's decrement.**  It is read
  and written as the decrement of the tracked interface (up to 0.8.2
  it was dropped, and nothing said so).  A decrement of 255 (the top
  of IOS-XE's range) is past Junos's 254: the interface is tracked
  without a cost, under a `# review:` line.  A tracked interface the
  tree holds no decrement for is written `track interface <name>` with
  no `priority-cost`; Juniper's YANG gives the leaf no default, and
  whether Junos commits such a line is not established.
- **A `fast-interval` that is not whole seconds** is not read: a
  row names the group, which keeps the default of one second.
- **An IPv6 group under `version-3`.**  Whether a
  `vrrp-inet6-group`'s `inet6-advertise-interval` still sets its
  interval under `version-3` is not established (the part of
  Juniper's page that would say was not read); it is written as
  without `version-3`.
- **Only IETF VRRP is written.**  A group of another protocol (HSRP
  from IOS-XE or NX-OS, CARP from OPNsense) is not written as Junos,
  and a `# review:` line in its unit says so, which holds the job
  `partial`: the redundancy has to be made again on the target.  So
  does a VRRP group whose IPv4 virtual IPs have no IPv4 address of the
  unit to be written under.  ⚠️ Up to 0.8.2 no line stood in its
  place, and a job whose only loss was such a group said `completed`.
- **An IPv6 VRRP group is a `vrrp-inet6-group`.**  Juniper documents
  IPv6 VRRP as a `vrrp-inet6-group` under a `family inet6 address`
  ([Configuring VRRP](https://www.juniper.net/documentation/us/en/software/junos/high-availability/topics/topic-map/vrrp-configuring.html)).
  The parser reads one: its `virtual-inet6-address` and
  `virtual-link-local-address` as the group's IPv6 virtual IPs, its
  `priority`, `preempt` / `no-preempt`, `track interface` (with its
  `priority-cost`, as for IPv4) and `inet6-advertise-interval` in whole
  seconds.  A group of one id under both families is one group of the
  tree; where the IPv6 group states another priority, preemption,
  interval or tracking, a row of the job says so and the IPv4 group's
  is kept.  Any other statement of the group, an interval that is not
  whole seconds and an id outside 0 to 255 are rows as well.  The
  renderer writes a group's IPv6 virtual IPs that way, under the first
  IPv6 address of the interface whose subnet holds one, a link-local
  one as the `virtual-link-local-address`.  Juniper's pages disagree on
  whether that address is required (the statement's page says current
  releases make one; the configuring guide says a commit fails
  without it), so one is written only where the source states one.  A
  review line holds the job where the interface has no IPv6 address,
  for a second link-local virtual IP, for an interval past the 40
  seconds Junos takes, and for an authentication, which Juniper
  documents for IPv4 groups only.  ⚠️ Up to 0.8.2 the parser read no
  `vrrp-inet6-group` and nothing said so, and the renderer wrote an
  IPv6 virtual IP as `virtual-inet6-address` in the IPv4 group, a line
  Juniper documents nowhere.
- **A key as Junos prints it is not the key.**  Junos prints an
  `authentication-key` encoded (`$9$...`).  That is written back to
  Junos as it stands; any other platform would take it for the key
  itself, so it is a comment line there, or a row, and the job is
  `partial`: type the key on the target.  A key a config holds as typed
  is carried.  Onto Junos a key is `authentication-type simple` or
  `md5`, up to the 8 and the 16 characters Juniper gives for them
  ([authentication-key](https://www.juniper.net/documentation/us/en/software/junos/cli-reference/topics/ref/statement/authentication-key-edit-interfaces-vrrp.html));
  a longer one is a `# review:` line.  ⚠️ Up to 0.8.2 EOS, IOS-XE,
  NX-OS and RouterOS were given the encoded form as the key, in jobs
  that said `completed`, and a plain key from another platform was
  `authentication-type plain`, which Junos does not have.
- **No virtual MAC is written** for a VRRP group: a MAC the source
  set is dropped, and the group uses Junos's own (`lossy`).

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model; see `02-per-vendor-grammar.md` §
  "Juniper Junos" for the per-address-binding rationale.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (`01-canonical-model.md` covers the
  decision to keep per-IP virtual_gateway_mac despite no other
  vendor having it).

## Lossy paths

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  A login class is written as it stands
  only from a config of Junos.  From another platform the account is
  given `super-user` at privilege 15 and `read-only` below it, chosen
  from the privilege level; the source's role is not carried.  A user
  is in the last class the config sets, and only `super-user` is read
  as privilege 15.
  An account in a login class the source config defines is written
  under a `review:` line onto Junos, since what the class grants is
  not translated, and the job is `partial`.
- **`/local-users/user/privilege-level/from-2-to-14`** — an account at
  a level between is written `class read-only`.  Another platform's
  level 5 or 10 gives an account no right of its own, and `operator`
  may clear, restart and trace.  ⚠️ Up to 0.8.1 such an account was
  written `class operator` from level 5: look at the accounts of a
  config translated onto Junos before.  `class operator` is given to a
  user of the RouterOS group `write` alone, which holds those rights.
- **`/routing-instances/instance/instance-type`** — onto Junos a VRF
  of another platform is `virtual-router` or `vrf` by what it states
  ("A VRF is a `virtual-router` ..." below).  Onto IOS-XE a
  routing instance is written as a `vrf definition` whatever its
  type (`virtual-router`, `mac-vrf`), and the type is not carried.
  Its static routes keep their VRF (`ip route vrf <name> ...`).
- **`/evpn-type5-routes/route`** — the tree holds EVPN Type-5 as a
  property of the routing instance: its L3 VNI (`set
  routing-instances <vrf> protocols evpn ip-prefix-routes vni <N>`)
  is read, and an interface bound to the instance is what it
  advertises.  The per-prefix list is filled by no codec (it would
  need `policy-options` read), so what an export policy selects is
  not carried.
- **`/interfaces/interface/subinterfaces/subinterface`** — unit 0 is
  the interface itself; a unit above 0 is an interface of its own,
  `<parent>.<unit>`, with its 802.1Q tag (`vlan-id`, or `vlan-tags
  outer` / `inner`).  A unit whose tag statement matches more than
  one tag (a range, a list, a TPID other than 0x8100) is left out
  with a row, and what a unit states beyond its addresses and tags is
  not modelled.
- **`/groups`** — what an applied group gives the system, login,
  interfaces, protocols, SNMP, routing options, routing instances and
  VLANs is read; what it holds under any other statement (policy
  options, firewall filters) is not.
- **`/interfaces/interface/tunnel-type`** — Junos states a tunnel's
  type by its interface's name (`gr-` GRE, `ip-` IP-in-IP, `st0`
  IPsec): a tunnel whose name has no such form is written without
  its type.
- **VRRP** (`/interfaces/interface/vrrp-groups/group`, its `mode`,
  `virtual-mac` and `virtual-ipv6s`) — see "L3 redundancy" above:
  only IETF VRRP is written, with no virtual MAC, and an IPv6 virtual
  address in a form the device does not take.
- **SNMPv3** (`/snmp/v3-user/auth-passphrase`, `priv-passphrase`,
  `priv-protocol`, `engine-id`) — a key localised by another agent is
  refused with its user; a passphrase is written through
  `authentication-password` / `privacy-password`, from which Junos
  derives the key; AES-192 has no statement (see SNMP above); a
  per-user engine ID is not written.
- **`/routing/static-route/description`** — a static route's name or
  description is not written.
- **`/vxlan-vnis/mcast-group`, `/vxlan-vnis/flood-list`** — a VNI's
  binding to its VLAN is written; its multicast group and a static
  flood list are not.

Every lossy path is severity `warn`.

## What we don't do

[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall filters** — `set firewall family inet filter ...`.  A
  filter applied to an interface, a unit or a VLAN makes the job
  `partial`, onto every target, and a row says where.  Up to 0.9.0 it
  did not.  So does a filter on a forwarding table
  (`forwarding-options family inet filter`, in a routing instance too)
- **Zones and security policies of an SRX** — `set security policies
  ...`, between zones and `global`, and each `security-zone` with a port
  in it make the job `partial`, onto every target.  The policies in
  force are counted (not a deactivated one, nor one of a group that is
  not applied) and a zone is named with its ports; up to 0.9.0 both were
  plain rows.  Write them on the target by hand: its ports let through
  what the zones held back.  What a logical system or a tenant holds is not read
- **NAT** — `set security nat source rule-set ...`
- **IPsec VPN** — `set security ipsec ...`
- **QoS / CoS** — `set class-of-service ...`
- **Routing protocols** — BGP / OSPF / IS-IS / MPLS / LDP stanzas
  (informational only)
- **SRX chassis cluster redundant Ethernet** — a child link's
  `redundant-parent reth<N>` and the reth's `redundant-ether-options`
  are a row each (`interfaces <ports>: redundant-parent -- ...`,
  `interfaces <reth>: redundant-ether-options -- ...`).  The reth's
  units are translated under its name; its child links are bare
  ports, bound to nothing.  ⚠️ Up to 0.8.2 both were read as nothing
  and said nowhere.
- **PKI / crypto material**
- **RADIUS** — `set system radius-server` is not read (a row, `set
  system radius-server`), and no RADIUS server is written onto Junos:
  the matrix declares its host and its secret unsupported, so the
  job's validation report lists a server the source has.  `set system
  radius-server`, `set access radius-server` and `set system
  tacplus-server` in a source make the job `partial`, since the servers
  that say who can log in are in no output.  The servers inside a `set
  access profile` and under `set system accounting` are plain rows.
- **Voice VLAN** — `set switch-options voip` is a row, and a voice
  VLAN from another platform is not written.
- **A tunnel's source as an interface**
  (`/interfaces/interface/tunnel-source-interface`) — Juniper's
  `tunnel (Interfaces)` statement page says an interface name may
  stand for the source address, and shows no such line.  Read as a
  row; from another platform (IOS-XE `tunnel source Loopback0`) a
  `# review:` line, and the tunnel is written without its source.
- **A static route out of an interface with no next-hop address**
  (`/routing/static-route/interface`) — from another platform such a
  route is not written.
- **An anycast-gateway MAC of a config with no gateway**
  (`/anycast-gateway-mac`; Arista `ip virtual-router mac-address`,
  NX-OS `fabric forwarding anycast-gateway-mac`) — Junos has no line
  for the switch's; it is written on each `irb` unit that has a
  gateway, and nowhere else.
- **Everything else no reader takes** — each statement, at the top
  or in a group applied there, that the parser does not read is a
  row of the banner: `set` and its path down to the first word no
  reader takes, never a name or a value under it — `set system
  services ssh`, `set system root-authentication`, `set system
  syslog file`, `set system login class`, `set chassis
  aggregated-devices`, `set protocols lldp`, `set routing-options
  autonomous-system`, `set snmp view`, `set poe interface`.  Under a
  VLAN or a routing instance the row has `<name>` where your own name
  stands, and says the kind once however many state it: `set
  routing-instances <name> protocols bgp`, `... vrf-import`, `... vlans`
  (the VLANs of a virtual switch or a MAC-VRF), `set vlans <name>
  interface`.  A VLAN with no number of its own (`vlan-id none` or
  `all`, or no `vlan-id`) is not translated, nor its description and
  its VNI: one row names a few of them and counts the rest.  A group
  that is not applied gives none of these, and is one row of its
  own, `unapplied: groups <name>`.  An `apply-groups` below the top
  level gives its level what the group holds there; it is a row, `set
  <path> apply-groups`, only where it gives nothing (see "Common
  gotchas").
  A block `display max-depth` does not show (`name { ... }`, or `...`
  where a page leaves lines out) is a row wherever it is, since what
  it holds is not in the text: `set` and the path down to the deepest
  level the parser reads, never a word below it -- `set interfaces`,
  `set system login user`, `set snmp community`, `set routing-instances
  <name>` -- and two such blocks that end at one label are one row.  A
  bare `set <path>` line is an empty block, and has none, but for a
  family (below).  ⚠️ Up to 0.8.2 only `protocols { ... }` was a row.
  A statement of a logical system or of a tenant is a row with
  `<name>` for the system's name (`set logical-systems <name>
  protocols`); its interfaces have rows of their own ("Common
  gotchas").
  A line in no hierarchy level
  this parser knows (a line that is no statement, or a statement
  whose first word is no top-level statement) is counted in one row
  that shows none of its text, numbered as the text that was given
  numbers it.  A `delete` line, which is applied, has no row.  ⚠️ A
  Junos to Junos job that moves no name writes an applied group's
  body as it was, the statements no reader takes included, and they
  still have their rows: on that path the banner over-reports.
  What the parser reads only a part of -- a port, a unit, a user, a
  syslog host, an NTP server, a static route, a DHCP pool, a trap
  group -- has a row for each statement of it that is not read, after
  the other rows, with a placeholder for every name, number and
  address: `set interfaces <name> speed`, `set interfaces <name> unit
  <N> family inet rpf-check`, `set system login user <name>
  authentication ssh-rsa`, `set system syslog host <address> port`,
  `set routing-options static route <address> tag`, `set access
  address-assignment pool <name> family inet host`.  A line that
  states several things is named by the first that is not read.  A
  family with nothing under it (`family inet6;`) is such a row: it
  turns the protocol on with no address, which no output is given.
  The number of an account's record (`uid`) is not carried over and
  has no row: the target assigns its own.  A unit's `description` is
  still lost with no row where its port has one too.  ⚠️ Up to 0.8.2
  none of these statements had a row, and the job could say
  `completed`: check them by hand in a config 0.8.2 translated.
  Until 2026-12-03 only the detector's kinds (firewall filters,
  security, three kinds of policy option, class of service) had a
  row, and only at the top of the text.

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`buraglio_netlab_junos184.set`** — Junos 18.4R1-S1.1 from a
  public ES.net netlab-ns demo (Nick Buraglio, BGP / IS-IS / MPLS
  parse-tolerance)
- **`ksator_labmgmt_qfx5100_junos173.set`** — Junos 17.3R1.10 on
  QFX5100 (DC access leaf with `apply-groups POC_Lab`, ae0/ae1 LAGs,
  16 VLANs)
- **`ksator_labmgmt_ex4550_junos151.set`** — Junos 15.1R6.7 on
  EX4550 (oldest Junos major in corpus; xe-0/0/0-2 trunk ports
  with `vlan members`)
- **`batfish_evpntype5_router1_junos2541.set`** — Junos 25.4R1.12
  EVPN Type-5 lab snapshot (4 IRB sub-interfaces, VRRP, VXLAN VNIs)
- **`batfish_l3vpn_pe1_junos2541.set`** — Junos 25.4R1.12 MPLS L3VPN
  PE (VRF + iBGP `family inet-vpn unicast` + LDP)
- **`ksator_labmgmt_qfx5110_junos173.set`** — Junos 17.3 on
  QFX5110 (DC leaf grammar; complements the QFX5100 fixture above)
- **`ksator_labmgmt_qfx10k2_junos173.set`** — Junos 17.3 on
  QFX10K2; **7 IRB units (2021-2025, 2031)** with v4 + v6
  anycast + per-unit v4/v6 MAC overrides.  Wave-C anycast-gateway
  reference fixture; closes the channelized-subinterface render
  bug fix from commit `f52489c`
- **`saidvandeklundert_snmpv3_junos172.set`** — Junos 17.2R3.4 lab
  config: SNMPv3 USM users (`authentication-sha`, `privacy-aes128`)
  and VACM, SNMP location, 802.3ad LAGs, 87 VLANs
- **`tsg8139_evpn_leaf_dhcpv6_junos232.set`** — Junos 23.2R1.14
  EVPN-VXLAN leaf: a DHCPv6 client on `fxp0`, three routing instances
  (route distinguisher + `vrf-target`), IPv6, tagged units
- **`jnprautomate_mnha_vsrx_a_junos.set`** — a vSRX of a multi-node
  high-availability pair, which states no release: five routing
  instances (`virtual-router` and `vrf`), a loopback unit of three
  addresses, `st0` units; its IKE / IPsec and the MNHA `apply-groups`
  are Tier 3 (rows)

The committed inputs cover Junos majors 15.1, 17.2, 17.3, 18.4, 23.2
and 25.4, and a vSRX that states no release (the 17.3 captures span
QFX5100 / QFX5110 / QFX10K2 hardware; the 25.4 captures are two
scenario-distinct EVPN-Type-5 and MPLS L3VPN snapshots).

## Common gotchas

- **An account whose password the source holds as typed is left out**
  as a target, with a review line in its place.  Junos takes a
  password into its config only as a hash (`encrypted-password`;
  `plain-text-password` asks at a prompt), and up to 0.7.7 the typed
  string was written as `encrypted-password "<typed>"`, which no
  password matches.
- **A host's active-backup bond has no form on Junos.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  Junos has no such bond: the LAG is written as a static
  aggregate (an `ae<N>` with no `aggregated-ether-options lacp`) with a
  `# review:` line beside it, and the job carries a warning.  Configure
  the ports it faces as a static aggregate too, or re-design the bond.
- **A disabled unit stays down.**  `set interfaces irb unit 10
  disable` keeps `irb.10` as an interface, disabled, instead of folding
  its address onto VLAN 10 (a VLAN record has no state of its own).
  A unit of a device that is disabled -- `set interfaces lo0 disable`,
  or an `interface-range` that disables its members -- is disabled
  with it: Juniper's page on disabling a physical interface says that
  logical interfaces use the physical interface to reach the network,
  and that a disabled one is marked down.  A `unit 0 disable` disables
  no other unit.  ⚠️ Up to 0.7.7 both were lost, and the unit's
  address was up on every target that writes it (`interface Vlan10`,
  `interface Loopback1`), Junos to Junos included; translate such a
  config again.
  Onto AOS-S a disabled `irb.<id>` that holds an address is left out
  under a review line: an AOS-S VLAN cannot be disabled.
- **Tagged units and their device.**  A unit's tag is `vlan-id N`,
  or `vlan-tags outer N inner M` for two (a TPID of `0x8100` is read);
  the output gives the device the statement its units need --
  `vlan-tagging` for units of one tag, `stacked-vlan-tagging` for units
  of two, `flexible-vlan-tagging` for both (Juniper, "Binding VLAN IDs
  to Logical Interfaces") -- on a port, an `ae` bundle, a channel or a
  `reth`.  ⚠️ Up to 0.7.7 no such statement was written, from any
  source, Junos included; translate a config with tagged units again.
  A routed port's `native-vlan-id` names the unit of that `vlan-id`
  as the one that takes the port's untagged frames ("The logical
  interface on which untagged packets are to be received must be
  configured with the same native VLAN ID"), and is written with
  `flexible-vlan-tagging` ("To accept untagged packets, include the
  native-vlan-id statement and the flexible-vlan-tagging statement").
  It reaches IOS-XE as `encapsulation dot1Q N native` on that
  sub-interface; onto every other target the job is `partial`
  (`/interfaces/interface/dot1q-native`).  One that names no unit of
  one tag is not translated, with a row.  What such a unit sends
  untagged is not established.  ⚠️ Up to 0.7.7 it was read as a
  trunk's native VLAN: IOS-XE wrote it as `switchport trunk native
  vlan` on a routed port, and EOS and NX-OS left it out, in jobs that
  said `completed`.  A port's `encapsulation`
  (`flexible-ethernet-services` and the like) has no form in the
  tree: it is not translated, and a row of the Tier-3 banner says so.
  A unit with an address and no tag beside tagged units -- the address
  on the port of an IOS-XE router-on-a-stick -- is written as it
  stands with a `# review:` line: Juniper documents untagged frames on
  such a device through `native-vlan-id` and a unit of that id, and
  the output cannot choose the id without a guess.  A unit whose tag
  statement matches more than one tag (`vlan-id-range`, `vlan-id
  none`, an `inner-range`, a TPID other than `0x8100`, or two tag
  statements) is left out, with a row of the Tier-3 banner (`... -- not one 802.1Q tag and at most one inner tag, so the
  sub-interface is not translated`).
- **Block-form input is counted in the set commands it becomes.**  A
  block-form config is converted to set commands before it is read,
  and the whole path is written again for every statement under it, so
  a deep hierarchy with many statements is many times its own size
  (a statement marked `inactive:` is two commands, its `set` line and
  a `deactivate` line, and both are counted).
  The server's config size limit counts it in words (`words`), and a
  config past it is `refused:` with advice that is also the cure:
  paste `show configuration | display set`, which is not converted and
  not counted in words.  An `interface-range` with addresses on it is
  counted too (`copies`): every address goes onto every member.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § H.
- **A set line's bracket list is a statement a value.**  `set ...
  vlan members [ DATA VOICE ]`, as the CLI takes it, is read as one
  `vlan members` line a VLAN, the way `display set` prints it and
  the way the block form's list is read, and is counted in words
  the same way.  ⚠️ Up to 0.7.7 the list was read as the value `[`:
  a port given its VLANs so was in none, a name server was `[`.
- **A port with no mode is an access port.**  A port whose `family
  ethernet-switching` states `vlan members` and no `interface-mode`
  (or `port-mode`) is in access mode, the switch's default (Juniper,
  "Configuring Gigabit Ethernet Interfaces (CLI Procedure)", ELS:
  "when you boot the switch and do not explicitly configure a port
  mode, all interfaces on the switch are in access mode"; the
  `port-mode` statement's Default says the same).  ⚠️ Up to 0.7.7
  such a port was read as a TRUNK of its VLANs and written as one on
  every target: check the ports of a Junos config translated then
  whose source states no mode.  An access port -- stated or not --
  whose `vlan members` name more than one VLAN, or `all`, is written
  in its first VLAN, and one row of the Tier-3 banner says so for all
  such ports (`... -- an access port (no interface-mode is access)
  that names more than one VLAN is written in its first VLAN only`).
- **A trunk's allowed list is written as a list.**  `vlan members
  all` is written only when the list is every VLAN id (1-4094).
  Any other list is cut into runs of consecutive ids: a run made
  only of VLANs this config defines is written by name; any other
  run is written as one id range, which covers the defined VLANs
  inside it (`1-99,101-4094` becomes `vlan members 1-99` and `vlan
  members 101-4094`; `2-4094` becomes `vlan members 2-4094`).  The
  output is the ELS form (`interface-mode`).  Release 0.7.7 and
  earlier wrote `all` for any list of 4,000 ids or more, which put
  the VLANs the source left out back on the trunk: check the `vlan
  members` line of any trunk translated that way.  Not verified on
  a device: that a switch commits a member range most of whose ids
  have no VLAN — run `commit check` on the output before relying on
  it.  A Junos trunk with no `vlan members` is read as a trunk of NO
  VLAN, and reaches IOS-XE, NX-OS and EOS as `switchport trunk
  allowed vlan none` (release 0.7.7 and earlier wrote it there as a
  trunk with no allowed line, which is every VLAN).  The other way: a
  Cisco or Arista trunk that states no list, and an AOS-CX `vlan
  trunk allowed all`, are every VLAN and are written `vlan members
  all` (those releases wrote them with **no** members).  So is a
  source port that states the trunk mode and keeps its list where it
  is not read — a port that takes it from `inherit port-profile` or
  `source template`, or a port-channel member whose port-channel
  states no mode (a member of one that does carries its list): check
  `vlan members all` on a port whose source stanza has no allowed
  line.  Not
  established from Juniper's pages: the sentence that says what a
  trunk with no members carries; it is read as none from the page
  for `members` and the one for `native-vlan-id`.  The vendors' own
  sentences are in the [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunk-that-states-no-allowed-list-platform-by-platform).
- **A trunk's native VLAN is among its `vlan members`, in the ELS
  grammar this codec writes.**  `native-vlan-id <N>` is written on
  the physical interface, beside the unit's `interface-mode trunk`
  and `vlan members`.  Juniper, of that grammar: "The logical
  interface on which untagged packets are to be received must be
  configured with the same VLAN ID as the native VLAN ID configured
  on the physical interface." — and its procedure fulfils that with
  `vlan members`.  So an AOS-S port that is untagged in one VLAN and
  tagged in others, and an OS10 trunk with an access VLAN, are
  written with that VLAN among the members as well as on
  `native-vlan-id`.  Release 0.7.7 and earlier left it off the
  members, in jobs that said `completed`: check the `vlan members`
  of every trunk with a `native-vlan-id` migrated then from AOS-S or
  OS10.  (That an untagged frame is dropped otherwise is not printed
  by Juniper, and the send direction is not established.)  A source
  trunk whose own list leaves its native VLAN out is written as it
  stands: `native-vlan-id` and members without it.  **The older
  grammar is another matter.**  On a switch that takes `port-mode
  trunk`, with `native-vlan-id` under the unit, the native VLAN
  belongs OFF the members: Juniper's knowledge base (KB17419, for EX
  Series, read in an archived copy) has it carried untagged both
  ways when it is not a member, and SENT TAGGED when it is.  An
  output of this codec is not for such a switch as it stands.  As a
  source, that grammar's `native-vlan-id` under the unit ("Configure
  the VLAN identifier to associate with untagged packets received on
  the interface") is read: off the members it is the trunk's native
  VLAN, carried untagged, and written in the ELS grammar.  What the
  tree has no form for is said in a row: a native VLAN that is a member as well (received untagged and sent tagged, which the tree has no form for), one on a port that is not a trunk, one beside a `native-vlan-id` on the interface itself, and one that is not a VLAN id.  ⚠️ Up to 0.7.7
  the statement was not read at all: the port's untagged VLAN was
  lost, and the job did not say so.  A Junos trunk with no
  `native-vlan-id` has no untagged VLAN (Juniper: "By default, the
  untagged packets are dropped on trunk interfaces."), and is
  written none.  **As a target, a Cisco, Arista or AOS-CX trunk that
  states no native VLAN and has VLAN 1 on its list is written
  `native-vlan-id 1`**, with the port a member of VLAN 1 and a `set
  vlans VLAN-1 vlan-id 1` line where the source declared no VLAN 1:
  on those platforms such a trunk has native VLAN 1, and carries it
  untagged.  Release 0.7.7 and earlier wrote the port a member of
  VLAN 1 with no `native-vlan-id`, a tagged VLAN: check such trunks
  migrated then.  Where the source trunk is every VLAN -- it states
  no allowed list -- the output is `vlan members all` beside
  `native-vlan-id 1`.  Juniper asks for the logical interface to be
  a member of the native VLAN ("The logical interface on which
  untagged packets are to be received must be configured with the
  same VLAN ID as the native VLAN ID configured on the physical
  interface."), and whether `all` takes the native VLAN in is not
  established: check on the switch that such a trunk receives
  untagged frames into VLAN 1, or name the VLAN on `vlan members`
  as Juniper's procedure does.  **As a source**, a Junos trunk with
  no `native-vlan-id` and VLAN 1 among its members (or `vlan members
  all`) drops untagged packets, and is written so on the four
  targets whose trunk would otherwise have native VLAN 1: AOS-CX
  `vlan trunk native 1 tag`, EOS `switchport trunk native vlan tag`,
  and on IOS-XE and NX-OS `vlan dot1q tag native`, a line for every
  trunk of the switch, where no port of the output that the check
  reads blocks it (a trunk that carries a VLAN untagged, a port in a
  mode no mode line is written for, trunk lines in no mode) -- or,
  where one does, no native line under a `! review:` line, with VLAN 1
  untagged by the target's default
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's
  allowed list is not what I wrote").  Release 0.7.7 and earlier
  wrote it no native line on all four, and it carried VLAN 1
  untagged there.  OS10 is written `no switchport access vlan` for it,
  under a `! review:` line (Dell's pages disagree on what that line
  leaves a trunk with), and AOS-S `tagged` in VLAN 1 where its members
  hold VLAN 1 or are `all` -- in a `vlan 1` stanza of its own where the
  Junos config declares no VLAN 1 -- and otherwise `no untagged` in
  VLAN 1 (see [`aruba_aoss.md`](aruba_aoss.md) and the limits in
  [`CAPABILITIES.md`](../CAPABILITIES.md)).
  The VLAN pane's map keeps to that
  reading.  Where a map would bring a native VLAN that the list
  leaves out INTO the list, the native VLAN is cleared if the map
  has merged it with a VLAN of the config that the list names, and
  the new id is taken out of the list if the list only covered that
  number with a range
  (`native-vlan-id 1000` beside `vlan members 2-999` and
  `1001-4094`, and 1000 renumbered to 900); the job says which, in
  a `vlan_rename:` warning
  ([`TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) § "A trunk's
  allowed list is not what I wrote").  The vendors' own sentences
  are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/vlans.md#a-trunks-untagged-vlan-and-its-allowed-list-platform-by-platform).
- **A VLAN named `all`, or named like another VLAN's number or
  like a range (`50` for VLAN 100, `200-330`)** is written as
  `VLAN-<id>`, with a `# review:` line saying so: in a member list
  those names read as every VLAN, or as VLAN ids.  A VLAN named by
  its own number keeps its name.
- **VLANs that share a name are written as `VLAN-<id>`**, each of them.
  Junos keeps a VLAN by its name, so a second `set vlans staff vlan-id`
  line would change the first VLAN's id and take its ports along.  The
  same goes for a VLAN named like the number of another (`VLAN-21` for
  VLAN 20), and for one other than VLAN 1 that another platform names
  `default`: a Junos switch has a VLAN of that name itself, with id 1
  (Juniper's feature page on the default VLAN, read as a search
  excerpt).  A `# review:` line names the VLANs and the job is
  `partial`; set the names you want by hand.  ⚠️ Up to 0.9.0 both VLANs
  were written under the one name, so a port of the first was a port of
  the second, and the job could say `completed`: translate such a config
  again.  VLAN 1 is written under the source's name for it
  (`DEFAULT_VLAN` from AOS-S) or as `VLAN-1`, beside the `default` the
  switch has with the same id.  Whether Junos takes two VLANs of one id
  in one switch is in no page of Juniper's we found: if a commit is
  refused for it, give the switch's own VLAN another id or none, or take
  the line for VLAN 1 out.
- **A static route whose next hop is an interface**
  (`next-hop et-0/0/24.0`) follows that interface when a translation
  between two Junos configs renames it, and is removed with it when
  it is dropped.  Across vendors it is a route out of that interface,
  under its new name, in the target's own form (`ip route <prefix>
  Ethernet<n>` on EOS); AOS-S, which names only an address,
  a VLAN or a null route as a next hop, leaves a route out of a port
  out and writes a `review` line in its place.  Unit 0 is the port
  itself.  A unit the config gives no interface of its own
  (`next-hop et-0/0/24.7` beside an `et-0/0/24` with no unit 7) is
  left as written across vendors, and a warning of the job says so;
  with both devices declared (in the Interface rename modal or on the
  API) the route is then listed (`stale_next_hops`) and the job is
  `partial`.
- **A DNS, NTP or syslog server in a routing instance is left
  out.**  `routing-instance <name>` after a `name-server`, an `ntp
  server` or a `syslog host` reaches the server in that instance,
  and at the `syslog` level it does so for every host that names
  none (Juniper, "System Logging": the host's own instance, then the
  level's, and with neither the default instance).  The tree has no
  form for a server's instance: such a server is not translated, and
  one row a kind on the migrate banner (`system name-server: <n>
  server(s) reached in a VRF other than the global table ...`,
  `system ntp server: ...`, `system syslog host: ...`) counts them.
  Add each on the target in its VRF.  ⚠️ Up to 0.7.7 the instance
  was read past, and a `mgmt_junos` server was written in the global
  table on every target.
- **A static route the tree has no form for is left out, and
  said.**  A route whose next hop is looked up in another table
  (`next-table <table>`, "the next routing table to the
  destination", Juniper, "static (Routing Options)"), a route
  that answers with an ICMP error or goes to the Routing Engine
  (`reject`, `receive`), a route that no line gives a next hop or
  that has a label-switched path alone (`lsp-next-hop <name>`),
  a next hop at a preference the tree does not hold (0, or 255
  and above) and a `qualified-next-hop` with a `metric` of its
  own at the preference of another next hop of the route are not
  translated, nor is a label-switched path beside a next hop that is an
  address (the route is in the output without it), and the job is
  `partial` (up to 0.9.0 it could say
  `completed`);
  one row of the Tier-3 banner a kind says how many, in the
  global table and in a routing instance.  Write them on the
  target by hand.  A static route of a table that is not `inet.0`
  or `inet6.0` (the instance's own two, in a routing instance) is
  left out as well, and one row counts them, with the job `partial`.
  ⚠️ Up to 0.7.7 they
  were left out and nothing said so.
- **A route of `discard` is the route that discards.**  It drops
  what it matches and answers nothing, and it is written onto each
  target in its own form at its `preference` (`Null0` on IOS-XE,
  NX-OS, EOS and IOS XR, `blackhole` on AOS-S, VyOS and RouterOS,
  `nullroute` on AOS-CX, `set blackhole enable` on FortiOS,
  `interface null 0` on OS10).  As a target this codec writes one
  `discard` and its `preference`.  Juniper documents `discard` and
  `next-hop` as forms of a route and does not say one route takes
  both, so a route that discards beside a next hop of the same
  destination (a floating discard, which IOS-XE writes as a second
  `ip route` to `Null0` at a higher distance) is left out under a
  `# review:` line, its next hops written, and the job is `partial`
  (`/routing/static-route/discard/beside-a-next-hop`).  Write it on
  the device by hand.  ⚠️ From 0.8.0 to 0.8.2 a
  `discard` route was left out with a row; before 0.8.0 it was left
  out and nothing said so; and a route to `Null0` from another
  vendor was left out of the output as a route out of an interface,
  which this codec does not write.
- **Units.**  A tagged unit (`set interfaces ge-0/0/1 unit 54
  vlan-id 54`) is an interface of its own here, `ge-0/0/1.54`.
  Between two Junos configs it keeps its name, and follows a
  `port_rename_map` entry for its port (`ge-0/0/7.54`).  Onto another
  vendor it goes where its port goes, with its unit and its tag
  (`Ethernet1.54`, `encapsulation dot1q vlan 54`).  A unit 0 that
  carries a tag (`unit 0 vlan-id 54` under `vlan-tagging`) is such
  an interface too, `ge-0/0/1.0`, beside its device: the device
  keeps what its own lines state (its description, its media MTU,
  `disable`) and the unit what unit 0's lines state.  That is so on
  a device where Juniper puts `vlan-tagging` -- a port, a channel of
  one, an `ae` or `reth`; a tagged unit 0 of any other name is read
  onto its device, which is how another vendor's VLAN interface (a
  FortiGate `VL_100`) is written here and read back.  Juniper's
  router examples tag unit 0; the EX and QFX references say a tag
  "cannot be configured on logical interface unit 0".  Onto another
  vendor it goes named by its TAG (`Ethernet1.54`; of two tags, its
  inner tag): `.0` is the port itself everywhere else.  Between two
  Junos configs it stays unit 0, an `ae` or `reth` unit 0 included (`set interfaces ae2
  unit 0 vlan-id 54`).  A routing instance or a route that names
  `ge-0/0/1.0` names the unit, and follows it.  A unit 0 with no
  tag is the device, as before.  A unit 0 tagged 54 beside a unit 54
  of the same port is one name on another vendor: the job is
  `partial` and lists both (`fused_ports`).  From another vendor a
  unit goes where its port goes with its number up to 16,384 --
  Juniper's `unit` statement: "Range: 0 through 16,384" -- and one
  numbered above that goes named by its 802.1Q tag (IOS-XE
  `GigabitEthernet0/0/1.20000` with `encapsulation dot1Q 200` is
  `unit 200 vlan-id 200`) -- of two tags, its inner tag, since the
  outer can be every unit's of a port (the IOS-XE carrier capture's
  `GigabitEthernet2/0/4.223415`, `dot1Q 2234 second-dot1q 15`, is
  `unit 15 vlan-tags outer 2234 inner 15`); one with no tag is not
  sent after its port, and the job is `partial` and lists it.  ⚠️ Up
  to 0.7.7 it was written with its own number (`unit 20000`), in a
  job that said `completed`.  A tagged unit 0 with
  `family ethernet-switching` has no form in the tree: it is left
  out, its device kept, and a row of the Tier-3 banner says so.  So
  is a unit of another kind: one that states a family other than
  `inet`, `inet6`, `iso` and `mpls` -- `bridge`, `ccc`, `tcc`,
  `vpls`, or `ethernet-switching` above unit 0, which a port takes
  under `encapsulation flexible-ethernet-services` ("allows the
  ethernet-switching family to be configured on any logical interface
  unit number instead of only unit 0", Juniper, Flexible Ethernet
  Services) -- or an `encapsulation` and no inet family (`vlan-bridge`,
  `vlan-ccc`: "you can configure the `ccc` family only", Juniper,
  `encapsulation (Logical Interface)`).  Unit 0 of such a kind leaves
  its port with what the port's own lines state, and a routing
  instance that names such a unit binds nothing.  A routed unit that
  states an `encapsulation` (`ethernet` on a logical tunnel, whose
  units then "behave as Ethernet interfaces", Juniper, Configuring
  Logical Tunnel Interfaces) is kept, and its encapsulation is said.  ⚠️ Up to 0.7.7 each was read as a
  routed sub-interface with its tag, or as an empty one, and an L2
  sub-unit's VLANs had no member, in jobs that said `completed` with
  nothing to report.
  ⚠️ Up to 0.7.7 a tagged unit 0 was read onto its device: its tag
  and its addresses were the port's own on every target
  (`encapsulation dot1Q 54` and the unit's address on the main
  interface), its description took the device's place, and a
  routing instance bound the port; translate such a config again.
- **A bridge domain is not translated, and the job is `partial`.**  A
  row names each domain (`set bridge-domains <name>`, or one of a
  virtual switch) and the interfaces its own lines name; one more row
  names the units that join by their VLANs (`family bridge` with
  `interface-mode`, `vlan-id` or `vlan-id-list`).  Connect them on the
  target by hand: ports of separate bridge domains are not kept apart in
  the output.  The `irb` unit of a domain (`routing-interface`) is
  translated, as the interface of the domain's `vlan-id`.  ⚠️ Up to
  0.9.0 it was the interface of the VLAN with the unit's own number: a
  config whose unit and `vlan-id` differ has its address on the wrong
  VLAN, so translate it again.  Two virtual switches can each have a
  domain with the same `vlan-id`, and an output has one VLAN of a number:
  the unit of the first domain is translated, a row names the other's,
  whose address is in no output, and the job is `partial`.  Not named: `family
  bridge` on an `interface-range`, and the circuits of a VPLS instance.
- **A VRF is a `virtual-router` unless it is in an MPLS or EVPN
  VPN.**  Other platforms have one kind of VRF; Junos has two.
  Juniper's `instance-type` page says of `vrf` that you must
  configure its `route-distinguisher` and its import and export
  policies (`vrf-target` makes them), and of `virtual-router` that
  you need none of them.  So a VRF of another platform with no
  route distinguisher, no route target and no VNI of its own is
  written `instance-type virtual-router`; any other is written
  `vrf`, and where the source states no distinguisher, or no route
  target, a `# review:` line says which is missing and the job is
  `partial`.  A config of Junos keeps the type it states.  A VRF an
  interface or a static route is in and the config does not define
  (part of a config) is written as an instance too.
  ⚠️ A management port (`em0`, `fxp0`) in a VRF of another platform
  is written in the default instance, under a `# review:` line:
  Junos moves it to an instance of its own, `mgmt_junos`, by `set
  system management-instance`, and takes it in no other.  Move the
  static routes of that VRF to `mgmt_junos` too.  The VRF is an
  instance of the output only where it holds more than the port.
  ⚠️ Up to 0.8.2 every VRF was written `instance-type vrf`, and an
  interface of a VRF the config does not define had no line in any
  instance: its addresses were in the global table, in jobs that
  said `completed` with nothing to say of it.  Translate such a
  config again.
- **The management port's own instance, from Junos.**  Where a config
  has `set system management-instance`, `fxp0` and `em0` are read in the
  VRF `mgmt_junos`, with the static routes the config states there; onto
  Junos the statement is written back.  That the port's addresses are in
  the instance is inferred: Juniper's pages (read as search excerpts) say
  the statement confines the port to it and that it takes those two ports
  alone, and no line of a config names the port there.  Without the
  statement the port is read in the global table, and where `mgmt_junos`
  has static routes all the same, a row says that the port and they are
  in two tables, as the config has them.  ⚠️ Up to 0.9.0 the statement
  was only a row: every other platform's output had the port in the table
  of the front ports and its routes in a VRF no interface was in, in jobs
  that could be `completed`.  Translate such a config again.
  `me0` and `vme` are management ports too, and none of Juniper's pages
  read for this says whether the statement moves them: they stay in the
  table their own lines give them, and on another platform a row names
  the port, asks you to check on the device which table the port and its
  default route are in, and holds the job `partial`.  Onto Junos the
  statement is written back.
- **Another interface in `mgmt_junos`.**  By Juniper's guide that
  instance takes `em0` and `fxp0` alone (read as a search excerpt).  An
  interface that another platform's config has in a VRF of that name is
  written in it, a `# interface <name> -- review:` line ahead of the
  instances asks you to put it in a VRF of another name, and the job is
  `partial`.
- **A VRF with several route targets needs policies on Junos.**
  Juniper's syntax for `vrf-target` is one community, one `import` and
  one `export` (`vrf-target { community; auto; import community; export
  community; }`, CLI reference); `vrf-import` and `vrf-export` take a
  list of policies, and a policy can name any number of targets.  So of a VRF with more than one target a
  direction, one is written -- a target the VRF both imports and
  exports, else its first -- and a `# review:` line names the others,
  which holds the job `partial`.  State every target of the instance in
  the two policies, the written one among them: Junos then takes the
  policies in place of `vrf-target`.  (That a second `vrf-target` line
  of a kind replaces the first is inferred from that syntax; no
  sentence of Juniper's that says it was found.)
  ⚠️ Up to 0.8.2 a line was written for each target, and Junos keeps the
  last: the VRF took in and gave out the routes of one target, in jobs
  that said `completed`.  Translate such a config again.
- **Loopbacks.**  Junos has one loopback interface, `lo0`: unit 0 is
  the loopback of the global routing table, and each routing
  instance takes a unit of its own.  A unit of `lo0` is the loopback
  of that number on another platform (`lo0.2` is `Loopback2` on
  IOS-XE, `loopback2` on NX-OS), and a reference to unit 0 (`lo0.0`)
  is the loopback itself.  Onto Junos the translator places the
  config's loopbacks together: the one loopback of the global table
  is `lo0` (of several, the one numbered 0), and a routing
  instance's one loopback numbered N is `lo0.N`, in that routing
  instance.  A loopback with no place — a second one in the global
  table, one of several in a routing instance, one numbered 0 in a
  routing instance, a number two routing instances share — is
  dropped and listed in `unresolved_ports`, with a warning that says
  why.  An entry decides it: `lo0` for the loopback of the global
  table (and `null` for the one that had the place), or another unit
  (`{"Loopback1": "lo0.1"}`), which Junos takes only in a routing
  instance — put the unit in one yourself.  `vme`, the management
  interface of a Virtual Chassis (or of one EX or QFX switch), is
  read as the management port, as `me0`, `em0` and `fxp0` are:
  `Management1` on EOS, `mgmt0` on NX-OS.  A target with no name
  for such a port drops it and lists it in `unresolved_ports`, and
  a config that has `vme` and `me0` too lists both as two names on
  one port: Junos reaches `vme` through that very port, so say with
  an entry which of the two to keep.  Names the port translator
  does not read — the units of `st0`, a channelized
  `xe-0/0/6:2`, and a bare `irb` or
  `st0` that a line configures — are left as they are on the
  target, and such a job lists them in `untranslated_ports` until
  each has an entry.  An interface is a name some line configures:
  `set interfaces irb unit 100 ...` configures `irb.100` and makes
  no `irb`, and `lo0 unit 1` alone makes `lo0.1` and no `lo0`.  The
  bare name is made by a line on the device itself or on its unit
  0, whether or not the rest of the line is read — a description,
  an MTU, `gratuitous-arp-reply`, a bare `set interfaces st0`, or
  `set interfaces st0 unit 0 family inet`, the unnumbered tunnel a
  route to `st0.0` goes out of.  A name the port translator reads
  as a port or as an `ae` bundle keeps its record whatever the
  config says of it: `ge-0/0/3` with only tagged units keeps its
  record.  (Not yet every port is read as one: with only units
  above 0 and no line of its own, a channelized `xe-0/0/6:2`, a
  `so-0/0/0` or a `reth0` has its units and no record.)  For an
  empty `st0` a Junos output has a bare `set interfaces st0` where
  the config has a unit of it too or a routing instance names it,
  and no line where it stands alone: an unnumbered `st0` is listed
  onto other platforms, and alone it is not written back to Junos.
  ⚠️ Up to 0.7.7 an empty `irb` (or `st0`, or `lo0`) was made beside
  its units, written into other platforms' output under that name
  and into a Junos output as a `set interfaces irb` line the source
  did not have; and an MTU or a unit-0 address on `irb` was lost
  where a unit beside it was folded onto its VLAN.  ⚠️ Up to
  0.7.7 a unit was written ONTO its port, also in a translation from
  Junos to Junos, where `fxp0` and `me0` also came back as `em0`;
  translate such a config again.  A unit of any device is written
  under its device (`set interfaces lo0 unit 10`, `set interfaces
  st0 unit 100`, `set interfaces ae1 unit 10 vlan-id 10`).  ⚠️ Up to
  0.7.7 that was so only for a device shaped like a port: a unit of
  `lo0`, `st0`, `ae`, `reth`, `me0`, `em0`, `fxp0` or `vme` was
  written `set interfaces lo0.10 unit 0 ...`, which Junos refuses,
  and a unit of an aggregate lost its `vlan-id`; translate such a
  config again.  A unit's MTU is written and read per family
  (`family inet mtu`, `family inet6 mtu`; on `family inet` where the
  unit has no address).  `family inet mtu`, on any unit, unit 0
  included, is the IP MTU (`ip_mtu`): IOS-XE and AOS-CX write it
  `ip mtu`, IOS XR `ipv4 mtu`, and a target with one MTU writes it
  as that MTU where the device states no other, and says it is lost
  where it does.  `family inet6 mtu`, on any unit, unit 0 included,
  is the IPv6 MTU (`ipv6_mtu`): IOS-XE and IOS XR write it `ipv6
  mtu`, and a target with one MTU writes it as that MTU where the
  device states no other.  ⚠️ Up to 0.7.7 a unit's `family inet mtu`
  came out as an interface `mtu` on IOS-XE and IOS XR; up to 0.8.2 a
  unit's `family inet6 mtu` above unit 0 was read as the unit's MTU,
  and so written for IPv4 as well, and unit 0's was not read.  Juniper requires the device's media MTU
  to hold a family MTU and its encapsulation overhead, so where the
  device states no MTU (and the unit's is above 1500) or one that
  cannot hold it, a `# review:` line says so.  ⚠️ Up to
  0.7.7 a unit's MTU was not read, and was written only under a name
  Junos refuses.  An IRB unit that a VLAN names (`l3-interface
  irb.100`) is folded onto the VLAN -- its address goes on the VLAN
  -- unless it states anything a VLAN record does not hold, which
  is anything but its IPv4 addresses and a `vlan-id` that is the
  VLAN's own: a description, a VRF, an IPv6 address, an MTU, a VRRP
  group or a DHCP client among them.  Such a unit stays `irb.100`.
  So does one that a static route, a DHCP group, the VTEP or a VRRP
  group names, wherever the line stands: what names it is then written
  with the target's name for it, and moves with it under a VLAN map.
  ⚠️ Up to 0.8.2 a route with `next-hop irb.100` had that name on
  every target.
  ⚠️ Until then an IRB unit's MTU was lost where it was folded; up
  to 0.8.2 so were its VRRP groups and a DHCP client (`family inet
  dhcp`), Junos to Junos included; translate such a config again.
  Every target that has a VLAN interface writes one from it; IOS XR has
  none, and gets the address in a `! review:` line.  ⚠️ Up to 0.8.2 the
  address was in no output onto RouterOS, OPNsense, IOS XR and IOS-XE
  over NETCONF.
- **An IRB unit goes by its VLAN's number.**  Junos lets you number a
  unit as you like, and the VLAN is the one that names it: with `set
  vlans tenant vlan-id 101` and `set vlans tenant l3-interface irb.5`,
  unit 5 is VLAN 101's interface.  It is `Vlan101` on the other
  platforms and `irb.101` in a Junos output and in the port list, and
  so is every route, routing instance, tracked interface and DHCP
  group that names it.  The Tier-3 banner lists the units that go by
  another number: what you add by hand, an OSPF interface say, has to
  name the new one.  The older device, `l3-interface vlan.5`, is read
  the same way and stays `vlan`; a VLAN map gives it, and the line that
  binds it, the VLAN's new number.  A unit whose number a VLAN's own
  unit takes this way, and which no VLAN with a number names, is left
  out and said; so is the unit of a VLAN whose number another VLAN has.
  Where a VLAN names the unit, its address is missing from the output and
  the job is `partial`.  An applied group that is written back has the unit's
  new number in its lines too.  A line of it that names a unit left
  out goes, and so does a DHCP range (`interface irb.5 upto irb.9`)
  that a unit was renumbered in, for all its units; a group whose
  filter or policy asks for a unit left out goes whole, since the term
  would match another interface.  A row names the groups and counts
  the lines.  ⚠️ Up to 0.8.2 the unit's number was taken for the
  VLAN's: the address above was VLAN 5's on every target.  Translate
  such a config again.
- **A VTEP's source.**  `set switch-options vtep-source-interface`
  names the interface the VTEP sends from, and its address is that
  interface's first.  A VTEP the source states by its address
  (AOS-CX `source ip`, VyOS `source-address`) is written as the
  interface that holds that address.  The line names a logical
  interface, the loopback's unit (`lo0.0`, or the unit itself where
  the name already has one), as Juniper's statement reference and
  every Juniper EVPN-VXLAN example do; the reference says the
  interface "is usually the name of a logical interface configured on
  the loopback interface".  ⚠️ Up to 0.8.2 the device was written
  (`vtep-source-interface lo0`); whether a switch commits that is not
  established.  A VTEP whose source no record
  names — no one interface holds its address, the loopback it sent
  from has no place on Junos, or the source states none — is a
  `# set switch-options vtep-source-interface -- review:` line that
  says why, and the job is `partial`.  ⚠️ Up to 0.8.2 no line was
  written for such a VTEP and nothing was said.
- **A VNI is bound to a VLAN of the output** (`set vlans <name> vxlan
  vni`).  A VNI that no VLAN of the output holds -- a VyOS VNI, which
  is bound to a bridge and has no VLAN, or a VNI another source binds
  to a VLAN it does not declare -- is a `# review:` line that says it
  is not written, and the job is `partial`.  ⚠️ Up to 0.8.2 such a VNI
  was left out with nothing said.
- **A device's `mtu` is a media MTU.**  It counts the 14-byte
  Ethernet header, and 4 bytes more for each 802.1Q tag its tagging
  statement names (Juniper's overhead table: 14, and 18 for 802.1Q):
  one under `vlan-tagging`, two under `stacked-vlan-tagging`, and two
  under `flexible-vlan-tagging`, whose MTU Juniper says to "increase
  ... to 4 bytes more" for "the future addition of a stacked VLAN
  tag".  A port that states none is counted by its units' tags.  The
  tree's MTU is the payload, so a port's `mtu 9014` is `mtu 9000` on
  IOS-XE, NX-OS, EOS, AOS-CX and the other platforms that count none,
  and their `mtu 9000` is written `mtu 9014` here (`mtu 9018` on a
  `vlan-tagging` port, `mtu 9022` under the other two).  A port, an
  aggregate and `irb` are converted (an `irb`'s units are not tags on
  it); a loopback, a tunnel, and a name the classifier does not read
  (`reth0`, a
  channelised `xe-0/0/6:2`, a wildcard range member) are copied as
  they stand.  A trunk in `family ethernet-switching` is given no
  tag's bytes: what its media MTU has to hold is not established.  A
  jumbo value near the platform's maximum can pass it once converted,
  and the commit refuses it.  ⚠️ Up to 0.7.7 the number was copied
  as it stood: a Junos `mtu 1514` was an IP MTU 14 bytes too large on
  the target, and an IOS-XE `mtu 9000` an IP MTU of 8986 on Junos.
  Check MTUs migrated then.  The vendors' sentences are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md).
- **Declaring a Junos device** — every interface name is the system's
  and is lower-case, so an override typed in another case
  (`GE-0/0/2`) is read as the port `ge-0/0/2`, not as a second
  interface.  A non-zero unit of a management port (`me0 unit 5`)
  follows its port (`set interfaces em0 unit 5 ...`).  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **Declaring an EX or QFX switch as the source or target device**
  -- the EX2300, EX3400, EX4300, EX4400, EX4600 and EX4650, and the
  QFX5100, QFX5110, QFX5120 (each model a family of its own),
  QFX5200 and QFX5210 are model families.  The mode is
  `virtual-chassis` -- a Virtual Chassis, or a switch on its own --
  and `standalone` on the QFX5210.  A port is `type-fpc/pic/port`,
  and the FPC is the member id: a switch that left a Virtual Chassis
  keeps it, so declare the id its config shows.  PIC 0 is the panel;
  an EX2300's uplinks are PIC 1 and an EX3400's PIC 2, an EX4300's or
  EX4400's module bay is PIC 2, and an EX4600 has two bays, PIC 1
  and 2.  A port's prefix follows the optic in it: each mode names
  its cages for the optics it states, and a port that holds another
  optic, a lane of a port broken out (`xe-0/0/48:0`) and `vme` come
  back as off-inventory.  The management port is `me0` on the
  EX2300, EX3400, EX4300 and EX4400, and `em0` (with `em1` where the
  switch has one) on the others.  On the EX2300, EX3400 and EX4300
  `me0` is graded `inferred`: no text of those models names the MGMT
  port, and their Quick Starts call it `vme`.  A Junos configuration
  names no model, so the switch is chosen by hand.  A part graded `inferred`
  says why in its caveat, and what a family leaves out is listed,
  with the reason, in its file; the EX4100, the modular chassis and
  the switches that run Junos OS Evolved are not described.
- **A Virtual Chassis Fabric cannot be declared**, nor can a Virtual
  Chassis that mixes two families' models (a QFX5100 with an EX4300
  or a QFX5110).  A Virtual Chassis Fabric has up to 20 members,
  numbered 0 to 19, and Juniper has ended its support.  A mode takes
  one family's models, and a member id outside its range is refused.
  Translate such a config with no device declared.  Its port names
  then go through the name translator, and no device is there to
  check them against: onto IOS-XE `xe-12/0/25` is written
  `TenGigabitEthernet12/0/25`, a member the target may not have, and
  onto EOS, whose names carry no member number, `Ethernet25`.  Where
  two ports land on one name (port 25 of members 0 and 12, onto EOS)
  the job is `partial` and lists them (`fused_ports`).  Give each
  port the name of a port the target has, in the Interface rename
  modal or `port_rename_map`.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **`apply-groups` content** is written back statement for
  statement between two Junos configs, and is **opaque to
  translation**: a group's body is kept as the source states it, but
  for the number of an IRB unit that goes by its VLAN's (see *An IRB
  unit goes by its VLAN's number*).
  When a port name moves or is dropped, the bodies and their
  `apply-groups` lines are left out and the config is written flat --
  what was read of each group is in it already -- and a warning says
  so: a body kept would bring the old names back beside the new ones.
  When a VLAN moves or is dropped, only the lines of a group that name
  it go: its number, its name where the VLAN is gone, its interface, and
  a static route or a DHCP pool that went with that.  A line that names
  others beside it (`members 10-30`) stays for the others.  A condition
  of a filter or a policy stays as it is, since the term matches more
  without it.  A warning counts both kinds for each group.
  A DHCP pool is written once.  Where the lines of the groups give the
  very pool the config has (its name, network, ranges, options and
  interface), it stands in its group only.  Where anything differs (an
  option stated outside the group, a renumbered VLAN), it is written
  outside, under a name made from its interface, the groups' lines for
  it are left out and a warning counts them.  Where one of them states
  what is then in no output (an option that is not read, another
  router), a comment line in the output says so and the job is
  `partial`.  A group for every pool (`pool <*>`) keeps the options that
  the pools outside have with the same value, and those that are not
  read.  ⚠️ Up to 0.9.0 it was
  written in both places, under two names, and Juniper's page on
  address-assignment pools says that two pools with one network prefix
  cannot be created.  What a device does with such an output has not
  been seen.
  When migrating TO Junos from a non-Junos source,
  configs come out flat (no apply-groups inheritance).
- **Renaming or dropping the bare `irb` in the rename modal does
  nothing to its units.**  Where a line configures the IRB device
  itself (a description, an MTU), a translation from
  Junos to Junos lists `irb` under *Other names in the config*
  beside each `irb.<unit>`.  An entry on an `irb.<unit>` row is
  shown by the output; one on the bare `irb` moves or removes what
  the device states, and the units stay under `irb`.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § F.
- **Root authentication** (`set system root-authentication
  encrypted-password`) is parse-and-ignore — root auth is
  distinct from user accounts and not in the canonical
  `local_users` model.
- **Bare-interface forms** (interface declared via `unit 0 family
  ethernet-switching ...` only) used to be dropped on render until
  the placeholder-line fix landed; now preserved with empty unit
  attributes.
- **A unit with `family ethernet-switching` and `family inet` holds the
  job.**  A port is switched or routed.  Where one unit states both, the
  output has what the target can write of the two, a row names the port,
  and the job is `partial`; which of the two holds is not read.  Two
  units of one port are two interfaces, and have no such row, and
  neither has a switched port in a layer-2 instance (`mac-vrf`,
  `virtual-switch`), which is no VRF.  ⚠️ Up to 0.9.0 such a job said `completed` onto EOS, IOS-XE, NX-OS, OS10 and
  Junos.
- **A switched port of a `mac-vrf` or a `virtual-switch` is in no VRF on
  the target.**  Such an instance is no routing table.  The targets that
  state a port's VRF on the port (EOS, AOS-CX, IOS-XE CLI, IOS XR, NX-OS,
  OS10, VyOS) write no such line for it; one `review:` line an instance
  names its ports, and the job is `partial`.  A port of the instance that
  has an address keeps the VRF, or its address would be in the global
  table.  ⚠️ Up to 0.9.0 each port had the line: look for one in a config
  translated before.
- **A routed port with no address is in no VLAN on the target.**  A
  port (a channel of one, as `xe-0/0/6:2`, too), an `ae` bundle or a
  `reth` whose unit 0 has `family inet` or `family inet6`, and neither
  an address nor a DHCP client, is routed: the EOS,
  NX-OS and OS10 outputs have `no switchport` on it.  AOS-S has no form
  for a port in no VLAN: a `; review:` line in the port's stanza says
  so, and the job is `partial`; a port that is shut has a plain comment.
  An IOS-XE output names the port in the comment line that lists where a
  Catalyst needs `no switchport`.  Not read for this: `family inet` of
  an `interface-range`, and a unit 0 of `family iso` or `mpls` alone.
  A port whose address is not in the output, since it borrows one
  (`unnumbered-address`) or makes it itself (`eui-64`), has the line too;
  ⚠️ up to 0.9.0 one that borrows its address had none.  ⚠️ Up to 0.8.2 the port came out in
  the default VLAN of the target switch, and nothing said so.
- **An address the device makes itself is named, not translated.**
  `family inet6 address <prefix> eui-64`, of a unit, `irb` or an
  `interface-range`: the config states a prefix, and the device makes
  the last 64 bits from its own hardware address, so no config has the
  address and another device would make another one. It is in no
  output. A row of the sections not translated names the interface and
  the prefix, and the job is `partial`: write an address on the target
  by hand. An ordinary address beside it is translated. (Form:
  Juniper's IPv6 neighbor discovery example, read as a search excerpt
  and not on the page.) ⚠️ Up to 0.9.0 the prefix itself was written as
  the interface's address (`2001:db8::/64`), under a row that did not
  name the interface, in jobs that could say `completed`: look for such
  an address in an old output.
- **Set-form and hierarchical** — both are read, detection offers
  the Junos codec for either, and both list the same Tier-3
  sections.  Of the hierarchical form, read:
  - what a device prints around its statements: the `## Last
    commit:` line, the `version` statement ahead of the first
    block, `## SECRET-DATA` after a secret, `##` warnings and the
    blocks of `display inheritance` and `display detail`,
    annotations (`/* */` above a statement, or `#`), `{ /* OMITTED
    */ }`, the `{ ... }` of `display max-depth` (what it elides is
    not in the text, and each such block is a row: see "Everything
    else no reader takes"), a block with nothing in it;
  - the tags ahead of a statement: `inactive:` and `protect:`,
    which a device prints, and the operators of a load file, which
    no device prints — `replace:`, `active:` and `unprotect:` are
    taken off, and a statement under `delete:` is left out and
    listed as `delete: <path>`;
  - a capture as it leaves a terminal: the `{master:0}` line, the
    prompt with or without the command, `[edit]`, a pager's
    `---(more)---`, a Markdown fence, a byte-order mark, carriage
    returns;
  - a block written on one line (`system { host-name r1; }`), which
    no device prints and `load merge terminal` takes.  Up to 0.8.2 a
    text that OPENED with one was read as set-form, every line of it
    a row, and detection offered no codec for it.  Detection offers
    the Junos codec for such a text where `system { host-name X;`
    is on one line, as it does for `system {` and `host-name X;` on
    two.

  A comment begins only where a word could (`/* */`) or a
  statement could (`#`): `member ge-0/*/*;` and a group's `<*/*>`
  are words.  A `}` that closes nothing, a block left open and a
  `/*` opened after the first block and never closed are refused,
  each with a sentence.  (A `/*` left open ahead of the first
  block is not: the text is then not taken for this form.)  A
  secret the viewer was not shown (`encrypted-password /*
  SECRET-DATA */;`) is the same in both forms — the placeholder is
  the value, as `display set` prints it.  (Left out as a comment,
  it made a user with no credential at all.)

  **A group's wildcard** (`set groups G interfaces <ge-*> mtu
  9014`) is given to the names the config states at the top level
  that it matches, under the same path -- an interface, or a unit
  under one (`interfaces <*> unit <*>`).  Where two items of a level
  give one name a value, the item the group names first wins; a
  value the top level states wins over both.  A pattern that matches
  nothing gives nothing.  A row, giving nothing: a pattern that would
  match a name only a group states (whether the device matches one is
  not established), and a pattern not read -- a class that is not
  closed, more than 64 characters, eight words or more into its
  statement, in a statement of more than 64 words, or met after 64
  other patterns.  A name is matched whole and in its case.

  **The ports of an `interface-range`.**  What the range states (a
  description, an MTU, `disable`, a bundle, the addresses and DHCP
  client of unit 0, the mode, the VLANs and the native VLAN of a
  switch port) is given to each of its members that does not state it
  itself.
  - `member ge-0/0/1`, and `member-range ge-0/0/1 to ge-0/0/24`,
    which is every port from the one to the other, named elsewhere
    in the config or not.
  - A `member-range` over more than one slot or PIC: how many ports
    each has is not in the config, so it is its two ends and the
    ports between that have a statement under `interfaces`, are in
    another interface-range or are in a routing instance.  A row says
    that any other is missing: add those by hand.
  - Numbers in square brackets (`ge-0/0/[1-10]`, `et-0/[1,2,3]/3`).
    Any other wildcard (`ge-0/0/*`) stands for as many ports as the
    platform has: it is given to no port, and a row says so.
  - A range with no member, and a `member-range` that does not go up
    between two ports of one type, are given to no port, with a row.
  - A range that switches its ports off (`disable`) and is given to
    no port, or not to all, says so in its row: a port that is not
    in the output keeps the target's own default, which is often up.
    Shut those by hand.
  - A job with a row for a wildcard, a bad `member-range` or one over
    several slots is `partial`: the source configures ports there that
    the output does not have.  So is one where the config happens to
    name every port of the several slots, which cannot be known; and,
    between two Junos configs, one whose range is in an applied group
    that is written back, where nothing is lost.
  - A port that names VLANs of its own, or has them from an earlier
    range, has those only, and a row says that the range's are not
    given to it.  From release 14.1X53-D15 on Junos adds the range's to
    the port's own, so check which VLANs that port carries on the
    device.
  - A port that states its `interface-mode` and no VLAN has its own
    mode and the range's VLANs.  An access port takes them only where
    they are one VLAN, and takes no native VLAN: those are a trunk's,
    and a row says that they are not given to it.
  - A port whose own unit 0 has an address or a tag is made no switch
    port by its range; a row says so.
  - Of two ranges that give one port the same statement, the one
    defined first wins, as Juniper's page says.  **UNVERIFIED:** that
    what an applied group states for the port wins over its range,
    and that a range of the top level counts as defined before a
    group's.  Juniper's pages were read as excerpts, not in full.

  **Not read:** `apply-groups "${node}"` (an SRX cluster) is not resolved, so
  what is under `node0` / `node1` is not read: each is a row, `set
  groups node0` and `set groups node1`, and neither is called a
  group applied nowhere.  Both are the same in set-form.  A Junos
  target is written no `apply-groups "${node}"`, nor an
  `apply-groups` for a group the config does not define: it is given
  no group of that name.

  Every committed capture is set-form, so the hierarchical reader
  is held by built configs — each beside its set form typed by
  hand — and by public captures that were read and not committed.
  A real `show configuration` capture is welcome.
- **Deactivated statements are not translated.**  `deactivate
  <path>` in set-form and `inactive:` in the hierarchical form
  mark a statement the device holds and does not run.  It, and
  everything under it, is left out of the translation and listed
  in the Tier-3 banner as `inactive: <path>`.  (Before, its `set`
  lines were read as if in force, and an interface the source had
  switched off came out configured on the target.)  A Junos to
  Junos job does not write it back as inactive either.
  - The row names the statement and no secret: the path is cut
    after a word that names one (`inactive: snmp community ...`),
    and a leaf is named by its first word, as `display set` names
    one — so a deactivated `unit 0;` is listed as `... unit`.
  - What an applied group or an interface-range gives to a
    deactivated path is left out with it, and a group with nothing
    left is not applied.  No Juniper page was found that says what
    a device does there; batfish, an independent reader, prunes
    deactivated paths again after inheritance, and this follows it.
  - `activate <path>` further down takes a `deactivate` back (a
    typed script; no device prints one).  A `delete` of the path
    takes the mark with the statement (below).
  - A `deactivate` that no `set` line is under is not listed.
  - **Not handled:** a reference to a deactivated statement from
    one that is in force.  An OSPF `interface` line for a
    deactivated port is still there to be read.  A port that a
    `routing-instances` statement still names comes back as a bare
    interface in that instance.  The member ports of a LAG whose
    own interface (`ae0`) is deactivated still say `802.3ad ae0`,
    and the LAG is made from them without the LACP mode or the
    `disable` it had: a target is given a static bundle that is
    up.
- **`delete` lines are applied; `wildcard` is refused.**  A typed
  set-form script can take a statement out again: `delete <path>`
  removes the statement and everything under it ("the statement and
  all its subordinate statements and identifiers", in Juniper's CLI
  guide) from what the lines BEFORE it stated, and a `set` after it
  states it again.  Paths are compared by whole words
  (`ge-0/0/1` is not the start of `ge-0/0/10`); a bare `delete` takes
  everything before it; a bracketed list deletes each of its values.
  A deleted statement is in no output and no row, and a deleted group
  or `apply-groups` is not applied.  (Before, every `delete` line was
  passed over and what it deleted was translated.)  A `wildcard`
  command (`wildcard delete`, `wildcard range`) acts on every
  statement its pattern matches, which this parser does not match as
  Junos does: the text is refused in words, naming the line and
  quoting nothing of it.  Paste `show configuration | display set`
  from the device once the command is committed.  A `rename`,
  `copy`, `replace pattern` or `insert` line, which no device prints
  either, changes what the lines before it stated, and this parser
  applies none of them: the text is refused the same way, the
  sentence naming the line and the command.  (Up to 0.8.2 each was
  counted in the row of lines in no hierarchy level, and the lines
  were translated as if it were not there.)
- **A set-form line whose `"` does not close on it is refused.**
  The set form is read a statement a line, so the lines after such
  a line would be read as statements of their own, and text of the
  value shaped like one as configuration.  Where the value ends
  cannot be told, so the text is refused in words, naming the line
  and quoting nothing of it; paste `show configuration | display
  set`, each statement on a line of its own.  A `'` that does not
  close is read as a character of its word, and a `"` after one is
  still found: whether Junos takes `'` for a quote is not
  established, so a `"` between two `'` is refused as well.  (Up to
  0.8.2 such a line was read as far as it went, and the lines after
  it as statements.)
- **Groups applied nowhere, and `apply-groups` below the top.**  A
  group no `apply-groups` names is in force nowhere: nothing of it is
  translated, and it is one row, `unapplied: groups <name>`, which
  names the group and nothing in it (a group with no statement in it
  has none).  A group that a deactivated `apply-groups` names has
  that statement's `inactive:` row instead.  An `apply-groups` at a
  level below the top (`set interfaces ge-0/0/1 apply-groups G`)
  applies its groups to that level only: `ge-0/0/1` is given what
  `G` holds under `interfaces ge-0/0/1`, written out or under a
  pattern that matches it (`interfaces <*>`), and nothing else.  The
  order is Juniper's: "Groups listed in nested apply-groups
  statements take priority over groups in outer statements", in one
  list the first group wins, and a value the level states itself wins
  over every group.  Juniper's one example of this writes the level's
  whole path in the group; that a group gives a level only what it
  holds under the level's path is read from that example, not stated.
  The statement is a row, `set interfaces ge-0/0/1 apply-groups`,
  only where it gives nothing -- the group holds nothing, or the
  level is deeper than a group's pattern is followed -- and `G` is
  not called a group applied nowhere.  On a Junos target what the
  group gave is written at the level itself, not as a group.  (Up to
  0.8.2 `set interfaces apply-groups G` was read as an interface
  called `apply-groups`, written onto every target, and the group
  gave the level nothing.)  An
  `apply-groups-except G` keeps its level from a group applied at the
  top: `G`'s statements under that level are not given to it, and
  the statement is a row as well.  An `apply-groups` or
  `apply-groups-except` inside a group's own body gives or keeps
  nothing: it is a row where that group is applied, and the groups of
  the levels above still give that level what they hold.  Juniper's
  pages do not say whether either statement takes effect there (the
  `groups` statement's page says its contents "are to be applied
  elsewhere in the configuration"), so neither is read.
- **A logical system (`logical-systems <name>`) and a tenant
  (`tenants <name>`) are not translated, and one that has an
  interface makes the job `partial`.**  Each is a router of its own
  on the device, and the output of a job is one router.  Two things
  are said by name, in rows that end `the job is partial for this`:
  - The interfaces configured under it (`set logical-systems LS1
    interfaces ...`) are in no output.  The row names the system.
  - An interface configured at the top, which a routing instance of
    the system names (`set tenants T1 routing-instances RI interface
    ge-0/0/1.5`), keeps its record -- its description, its MTU, its
    VLAN tag -- without what it routes: its addresses, its DHCP
    client, its VRRP groups, the DHCP pools on it and the static
    routes out of it.  It is matched by its unit, so unit 0 of the
    same port stays as it was.  Put it in a VRF, or on a router of
    its own, on the target.  One that a routing instance at the top
    names as well is translated as in that instance, and its row says
    to check which of the two it is in.
  A deactivated statement, and one of a group applied nowhere, is not
  in force and changes nothing.  A group (`groups`) that can state an
  address of an interface left out is not written back onto a Junos
  target, and a row names it; the other groups are.  ⚠️ Neither form
  is confirmed, and no configuration we hold has one.  Juniper's
  "Tenant Systems Overview" says in words that a tenant's routing
  instance names an interface of the top, and no command line was
  seen there; the page on logical systems could not be opened.  That
  a tenant takes an `interfaces` level of its own is read nowhere,
  and one would be named the same way.  (Up to 0.8.2 the
  first was counted in the row of lines in no hierarchy level, and
  the second was written with its addresses into the one table of the
  target, both in jobs that could say `completed`.)

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md) — when something
  doesn't translate cleanly
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md)
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md)
