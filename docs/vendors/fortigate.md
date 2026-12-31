# Fortinet FortiGate — What works for me?

If you operate Fortinet FortiGate devices and want to know what
Netcanon does for you, this is the page.

## TL;DR

- **`fortigate_cli`** — FortiOS `show full-configuration` (nested
  `config / edit / set / next / end` syntax) parse + render.
  **Certification: certified.**  Bidirectional.

The codec covers FortiOS 7.2.x through 7.6.x across FortiGate VM,
70G branch, and 100E physical-appliance fixtures.

**Important Tier-3 boundary**: FortiGate's flagship surfaces —
firewall policy table, NAT, IPsec VPN, SSL-VPN, web-filter,
antivirus, IPS — are **deliberately deferred** (see Tier 3 below).
Netcanon translates the SHARED-NETWORK-FUNCTION subset (interfaces,
VLANs, DHCP, RADIUS, SNMP) — not the security-product DNA.  If
firewall translation is your primary need, see
[`../COMPARISON.md`](../COMPARISON.md) for adjacent tools.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname` (alias / hostname), `domain`, DNS / NTP servers
  (`syslog_servers` is declared **unsupported** in the capability
  matrix and does not round-trip).  Each resolver is in a slot of
  its address family, two a family: `set primary` / `set
  secondary` for IPv4, `set ip6-primary` / `set ip6-secondary` for
  IPv6 (Fortinet's CLI reference for `config system dns`); a slot
  printed as `0.0.0.0` or `::` holds none.  A third resolver of a
  family, or one that is no address, is not written and is said
  in a `# review:` line, and so is a source that asks an IPv6
  resolver before an IPv4 one: which family FortiOS asks first is
  not established
- The time zone (`set timezone "<name>"` in `config system global`),
  a name of the tz database: the form FortiOS takes from 7.4.2.
  Before 7.4.2 the value is an index into FortiOS's own table of
  zones, read as a zone where two published tables name one for it,
  and otherwise a row (see the gotchas)
- Interfaces — physical (`port1`-`portN`, `wan1`/`wan2`,
  `internal1`-`internalN`), VLAN sub-interfaces (`VL_<id>`,
  `LAN_TRUNK`), aggregate (`fortilink`, `LAG_INTERNAL`), tunnel
  (SSL-VPN, IPsec); descriptions, IPv4 + IPv6, enabled state.
  **Note:** per-interface MTU round-trips both directions — parsed from
  `set mtu N` into the canonical model, and emitted on render as
  `set mtu-override enable` + `set mtu N` (FortiOS requires the override
  flag before `set mtu` takes effect on physical ports).  `mtu` is declared
  `supported` in the codec capability matrix.  An interface in a
  VRF other than 0 (`set vrf <id>`) keeps its record, and its
  addresses, DHCP client and VRRP groups, the DHCP pools on it and
  the routes out it are left out, each with a row of the Tier-3
  banner: the parser reads no VRF, and the output puts nothing in
  one.  The job is `partial`, and the row names the interfaces.
  ⚠️ Up to 0.7.7 they were written into the global table, connected
  to every other interface; from 0.8.0 to 0.8.2 they were left out
  with the row, in a job that could say `completed`.
  **IPv6 and further addresses:** an interface's IPv6 settings are
  read from, and written in, the `config ipv6` table of its edit
  (Fortinet, "IPv6 quick start").  The first address is `set
  ip6-address`; each other is an entry of `config ip6-extra-addr`,
  which FortiOS takes only beside an `ip6-address`, in static mode
  and with `set secondary-IP enable` (Fortinet, "How to configure a
  secondary IPv6 address on an interface").  FortiOS prints no word
  for a link-local address, so one is told by its prefix
  (`fe80::/10`), and is written after the interface's other
  addresses.  `set ip6-mode dhcp` is a DHCPv6 client and `set
  autoconf enable` an address made from a router's advertisements; a
  DHCPv6 client of another vendor that states an IPv6 address as well
  is written with the address, and the client is a `# review:` line
  and a warning of the job.  An interface's further IPv4 addresses, a
  VLAN's among them, are entries of `config secondaryip`.  ⚠️ Up to
  0.8.2 the address and the mode were written in the edit itself,
  where FortiOS has no such setting; one IPv6 address of an interface
  and one IPv4 address of a VLAN were written, and the others left
  out; a link-local address was read as a global one; `config
  ip6-extra-addr` and `set autoconf` were not read, and an interface
  that takes its address from a router's advertisements was written
  with no line for it.
  **hardware-switch members:** a port the config lists under
  `config system virtual-switch` (`edit <switch>`, then `config
  port` and an `edit <port>` for each) is a *switched port* of that
  hardware switch, with no address of its own (FortiOS takes a port
  into a switch only once its address is cleared and nothing refers
  to it: Fortinet, FortiOS 6.4.0 Administration Guide, "Hardware
  switch").  It translates to a positional target name (`internal3`
  → MikroTik `ether3`, etc.), so a **cross-vendor** run surfaces a
  soft advisory in the port-rename panel: the name maps by shape only
  and does **not** carry the L2-switch membership — verify the target
  port's physical cabling and L2 role.  Membership is what the
  listing says, never the name: an `internalN` or `lanN` the switch
  does not list is a routed port and draws nothing, and a `portN` it
  lists draws the advisory.  ⚠️ Up to 0.8.2 every `internalN` and
  `lanN` drew it by its name, routed or not.  Same-vendor round-trip
  preserves the name, so no advisory fires.  The switch itself is a
  row of the Tier-3 banner: no target is written one.  Not read: a
  port the listing names that no `edit` of `config system interface`
  configures, and the members of a software switch (`config system
  switch-interface`).  The bare aggregate (`internal` / `lan` with no
  number) has no cross-vendor equivalent at all and warns separately.
- **The ports a switch connects** are not translated, onto FortiOS
  either.  A row names each software switch (`config system
  switch-interface`), hardware switch (`config system virtual-switch`)
  and virtual wire pair (`config system virtual-wire-pair`) with its
  ports, and the job is `partial`: connect them on the target by hand,
  and keep the ports of two switches apart.  Small FortiGates often have
  a hardware switch, so many of their jobs are `partial` for it.  The
  address of a switch is on the interface of its name, which is read as
  any other.  Not named: a switch that is `set status down`, one with
  no port, and a port that is down.  ⚠️ Up to 0.9.0 a row named the
  block alone, and the job could say `completed`.
- **A loopback or a tunnel is what its `set type` says, whatever its
  name.**  FortiOS names both freely (Fortinet's own loopback example
  is `Lo-BGP-RID`; an IPsec tunnel interface takes the name of its
  phase 1), so the parser reads `set type loopback` and `set type
  tunnel`, and the renderer writes them ahead of the address, for a
  loopback or a tunnel of any vendor.  A tunnel is written under a
  `# review:` line: FortiOS makes a tunnel interface from the `config
  vpn ipsec phase1-interface` or `config system gre-tunnel` entry of
  the same name, which the output does not have.  The tunnels FortiOS
  adds of itself to every VDOM (`ssl.root`, `naf.root`, `l2t.root`)
  have no such line.  A loopback named like a unit of a port
  (`port1.5`) is not sent after the port as its unit, and onto another
  vendor one named like a port (`port9`, `wan2`, `mgmt`, `DMZ`) is no
  port: it keeps its name, with its address, is listed
  (`untranslated_ports`), and the job is `partial` until an entry in
  the port map names it.  So is a VLAN interface on a hardware switch
  (`DMZ` on `lan`).  ⚠️ Up to 0.8.2 its address was on a physical port
  of the target, for a loopback or a tunnel most often in a job that
  said `completed`.  Check such a translation, or run it again.
  Where a port has that name in the output (a loopback `ether9`
  beside `port9`, onto RouterOS) the port keeps it: the other
  interface is left out and listed, and a comment line says what it
  held.
  ⚠️ Up to 0.7.7
  a loopback or a tunnel named freely was a port in the tree: it came
  back with no type between two FortiOS configs, was looked up as an
  Ethernet port onto RouterOS and typed `ethernetCsmacd` onto IOS-XE
  over NETCONF; and a loopback or a tunnel of another vendor was
  written onto FortiOS with no `set type`.
- VLANs — VLAN sub-interface form (`config system interface` →
  `set type vlan` + `set vlanid <N>`), on the interface its
  `set interface` names, with the tag its `set vlanid` states --
  not the digits of its name (`edit "vlan100"` may `set vlanid 20`;
  an OPNsense device `vlan01` may be VLAN 20) -- where that
  interface is a FortiLink aggregate, a hardware or software switch
  (`internal`, `lan`), another VLAN interface, or anything that is
  not a port or an aggregate (on those, below).  The parent is kept
  onto FortiOS, RouterOS and OPNsense; onto any other vendor it is
  not carried, and nothing reports it.  Where the output has no interface of that name, a
  parent is chosen and a `# review:` line in the VLAN's block names
  the one the source stated.  A VLAN that states no parent, or one
  from another vendor, is on the port that carries it in the
  source: a LAG one of whose ports carries it, then a port whose
  trunk names it, then a trunk of every VLAN (the rule OPNsense
  uses).  A VLAN nothing carries is on the parent the renderer
  chooses: a port with a private address before a trunk, never a
  loopback or a tunnel, and a management port only where the
  output has no other; where it has none, the block says so in a
  `# review:` line.  A parent the source does not tag the VLAN on (no
  port carries it, another one does, or the port has it as its access
  VLAN, untagged) is said: one row of the job, `vlan parents:`, and
  one `# review:` line at the head of `config system interface` name
  the port and its VLANs, and the job is `partial` -- choose the port
  that goes to the switch and change their `set interface`.  Where the
  source tags a VLAN on several ports, a second row names the one
  taken and the others, and holds nothing.  ⚠️ Up to 0.9.0 nothing
  said either, and such a job could say `completed`.
  ⚠️ Up to 0.7.7 a loopback with a private
  address was chosen before every trunk, and a switch's management
  port before its trunks, so every VLAN of a fabric switch was
  written `set interface "loopback0"` or `set interface "mgmt1"`;
  and one parent was chosen for every VLAN interface of an output,
  so a switch's VLANs were written on a routed port, or on a trunk
  that does not carry them.
- **A VLAN interface on a port or an aggregate is a sub-interface
  of it.**  FortiOS writes a VLAN interface on a port and on a
  switch with the same lines, so the parser reads the parent: one
  whose own edit says `set type physical`, or `set type aggregate`
  without `set fortilink enable`, or, where its edit states no type
  or there is none, one whose name says it is a port (`port4`,
  `wan1`).  Such a VLAN interface is typed as its parent, its tag
  its own, and makes no VLAN; its alias is its description.  Onto
  another vendor it goes where its parent goes, named by its tag
  (`gn-mgmt` on `port3` onto EOS is `interface Ethernet3.11` with
  `encapsulation dot1q vlan 11`); between two FortiOS configs it
  keeps its name.  An aggregate's name is your own, which no
  classifier reads.  One whose name ends in digits (`agg1`) is the
  target's LAG of that number (`Port-Channel1` onto EOS, `ae1` onto
  Junos, `lag 1` onto AOS-CX), which is the LAG its members join
  there, and its sub-interfaces go with it.  For one whose name ends
  in no digit the job lists it, and the sub-interfaces on it, until
  an entry in the port map names it, and they go with that entry
  (`{"LAG_INTERNAL": "Port-Channel1"}` onto EOS puts `VL_100` on
  `interface Port-Channel1.100`).  Onto AOS-S, AOS-CX, OS10 and
  IOS-XE over NETCONF, which have no form for a sub-interface's tag,
  the job is `partial`, the validation report listing the tag.
  ⚠️ Up to 0.7.7 every VLAN interface was a VLAN interface and a
  VLAN: onto IOS-XE, NX-OS, EOS or Junos one on an aggregate came
  out as `interface Vlan100` or `irb.100`, which nothing on the
  aggregate carries.  One on a hardware switch or another interface
  that is not a port is a VLAN interface onto another vendor, on no
  parent (only RouterOS and OPNsense write one): where no port
  carries its VLAN, the job says so for each parent and is
  `partial`.  ⚠️ Up to 0.8.2 the job named at most the parent, as
  a name it could not translate.
- **Another platform's VLAN is a VLAN interface, and comes back as a
  VLAN where it rides on a switch interface.**  FortiOS has no VLAN
  apart from a VLAN interface on one parent, so the renderer writes a
  switch's VLAN (`vlan 10` with tagged ports) on the LAG or the port
  that carries it, and a VLAN nothing carries on the port it chooses
  (one with a private address or a trunk first, a management port
  last).  Where that parent is a port the
  parser knows (`port1`) or an aggregate, it reads the interface back as a
  sub-interface of it (above): its tag is the VLAN's id, and there
  is no VLAN record (`/vlans/vlan/id` is lossy).  ⚠️ Up to 0.7.7
  every VLAN interface was read back as a VLAN.
- **A sub-interface of another vendor is a VLAN interface on its
  port.**  IOS-XE `GigabitEthernet0/0/1.100` with `encapsulation
  dot1Q 200`, or a Junos `unit 100 vlan-id 200`, is `edit
  "port1.100"` / `set type vlan` / `set vlanid 200` / `set interface
  "port1"`: the tag is the one the sub-interface states, not the
  number in its name.  Read back, it is a sub-interface of the port
  again where the port has a name a FortiGate gives a port (`port1`):
  the output writes no `set type` for a port, so the parser goes by
  its name, and on a port named otherwise -- another vendor's name,
  which the bare pipeline (`run_plan`) leaves as it is, or
  `port-0-1-2`, the name made for NX-OS `Ethernet1/2` -- it is read
  back as a VLAN interface and a VLAN.  A sub-interface you name with
  no port in it (`wan10`) rides on
  the port chosen for a VLAN nothing carries, under a `# review:`
  line: move it to its port.  A FortiGate takes a VLAN id once on an interface
  (Fortinet's "Rules about VLAN configuration and VDOM interface
  assignment"): where the output has one twice on a parent, the
  second block is under a `# review:` line that names the first.  A
  sub-interface of two tags (IOS-XE `second-dot1q`, EOS `inner`,
  Junos `vlan-tags`) is written in Fortinet's form for it,
  ["QinQ 802.1Q in 802.1Q"](https://docs.fortinet.com/document/fortigate/7.0.7/administration-guide/554099): the VLAN interface of its inner tag on the
  VLAN interface of its port and outer tag.  Where the output has no
  VLAN interface of that tag on the port, one is written,
  `<port>.<outer>` (another name where the output has that one), with
  `set vlan-protocol 8021q`, under a comment that says so.  A comment
  beside the unit says what Fortinet says of the form: it documents it
  for FortiGate VM models, and where the NPU of a hardware FortiGate
  does not offload it, the policies that use it need `set
  auto-asic-offload disable` ([technical tip 200376](https://community.fortinet.com/fortigate-3/technical-tip-hardware-acceleration-npu-offloading-not-supported-with-802-1-q-in-q-vlan-tags-200376)).  The
  output writes no policy, so that is yours to do; the comment does not
  hold the job.  A unit whose name gives no port, in an output with no
  port to put it on, is left out under a `# interface <name> (inner
  tag <n>) -- review:` line, which holds the job `partial`.
  ⚠️ Up to 0.8.2 it was written as a VLAN interface of its outer tag
  alone, which takes that VLAN's single-tagged frames.
  ⚠️ Up to 0.7.7 the tag was the number in its name (`set vlanid
  100` for a unit tagged 200).
- **A VLAN's alias is its label.**  FortiOS names a VLAN after its
  interface (`VL_10`), and the parser reads the interface's `set
  alias` as the description of the VLAN, and of the interface where
  that has no `set description`.  Onto
  IOS-XE CLI, NX-OS, EOS, AOS-S, Junos and OS10, which write one
  label for a VLAN, the alias is written as the VLAN's name (`name
  Users`).  Onto FortiOS another platform's VLAN label (an IOS-XE
  `name`, an OPNsense `<descr>`) is the alias of the VLAN's
  interface, cut to the 25 characters an alias holds, and the
  interface's own description is its `set description`.
- **An interface has an alias of 25 characters and a description of
  255** (`set alias`, `set description`).  The description is the
  one translated, and the alias where there is none.  Where both are
  set and differ, the alias is written onto a FortiOS target only,
  and a row of the job names the interface.  Onto FortiOS a
  description of another platform is the alias, or `set description`
  where it is longer than an alias holds; one of more than 255
  characters is cut, under a `# review:` line and a warning of the
  job.  A FortiOS config gets back the lines it states: a short
  description is not made an alias.  Fortinet's CLI reference does not say whether
  the two lengths count characters or bytes.  Netcanon counts
  characters: check a text near either length that is not plain
  English letters.  ⚠️ Up to 0.8.2 `set description` was not read,
  with no word, and every description was written as an alias, cut at
  25 characters.
- A DHCP client (`set mode dhcp` on the interface) — ⚠️ written and
  not read up to 0.7.7, so a FortiOS interface that takes its address
  by DHCP was an interface with no address on every target.  `set
  mode pppoe`, `set ip6-mode pppoe` and `set ip6-mode delegated` have no
  form in the tree: a row names the interface, which has no such address
  on any target, and the job is `partial` (of `set status down` the row
  holds nothing).  ⚠️ Up to 0.9.0 nothing said so.  Fortinet's CLI
  reference does not say whether a `set ip` beside `mode pppoe` is in
  use; it is translated.  Onto FortiOS an interface has one mode:
  beside a static address the client is a `# review:` line, and the
  job is `partial`.  ⚠️ Up to 0.8.2 it was left out with no word.
- Static routes (`config router static`, `config router static6`):
  destination, gateway, device, distance and comment.  A route
  printed with no `set dst` is a default route (`show` leaves out a
  setting at its default, `0.0.0.0 0.0.0.0` and `::/0`), and `set
  gateway 0.0.0.0` (`::`) is no gateway.  A route of `status disable`
  is left out with a `disabled:` row, and one the tree cannot hold is
  left out with a row of the Tier-3 banner that counts them: a route
  of a VRF other than 0 (`set vrf <id>` on the route, or on the
  interface its `set device` names), a blackhole that names a gateway
  or a device, a route to an address object or an Internet service
  (`set dstaddr`, `set internet-service`), one whose gateway is
  learned from DHCP or PPP (`set dynamic-gateway enable`), and an
  SD-WAN route with neither a gateway nor a device.  Such a row makes
  the job `partial` (up to 0.9.0 it could say `completed`).  A blackhole
  route (`set blackhole enable`, no gateway and no device) is the
  tree's route that discards, and is written onto each target in its
  own form at its distance (`Null0` on IOS-XE, NX-OS, EOS and IOS
  XR, `blackhole` on AOS-S, VyOS and RouterOS, `nullroute` on AOS-CX,
  `interface null 0` on OS10, `discard` on Junos); as a target this
  codec writes such a route `set blackhole enable` and its `set
  distance`.  ⚠️ Up to 0.7.7 a route printed with no `set dst` and a
  route to an address object were missing from every output with
  nothing said, a blackhole route was a route with no next hop, and a
  disabled route or a route of another VRF was written as a route in
  force in the global table.  From 0.8.0 to 0.8.2 a blackhole route
  was left out with a row, and a route to `Null0` from another vendor
  was written `set device "Null0"`, a route out an interface FortiOS
  does not have, in a job that said `completed`.
- LAGs (`config system interface` with `set type aggregate` +
  member lists; a member with no `edit` of its own, as in a pasted
  fragment, is given a port record)

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- SNMP v1/v2c/v3 USM — `config system snmp community` for v1/v2c;
  `config system snmp user` with `auth-proto` / `priv-proto` /
  `auth-pwd ENC ...` for v3.  A user is written with no group, so what
  the source's group grants it (read access to every object, or read
  and write access to it) is not written; it has what FortiOS gives
  an SNMPv3 user.  `auth-proto` is md5, sha, sha224,
  sha256, sha384 or sha512 and `priv-proto` des, aes (AES-128), aes256
  or aes256cisco (Fortinet, FortiOS CLI reference), each written as
  FortiOS names it.  The device's `show` prints neither `auth-proto
  sha` nor `priv-proto aes`, the defaults: a protocol the user's
  `security-level` uses, and whose key the entry holds, is read as
  the default where no line prints it (up to 0.8.2 such a user was
  read with no protocol, and written back to FortiOS at
  `no-auth-no-priv` with no key).  A user of AES-192 or 3DES, which FortiOS has not,
  is a `#` comment line with `review:` in place of the user, and the
  job is `partial` (up to 0.8.2 3DES was written `aes` and AES-192
  `aes192`).  MD5, SHA-1 and SHA-224 give a key shorter than AES-256
  takes:
  `aes256cisco` extends it with Cisco's method, which Fortinet calls
  "compatible with CISCO", and `aes256` otherwise, and each is read
  and written back as itself (up to 0.8.2 `aes256cisco` came back
  `aes256`).  A user from IOS-XE with such a hash is written
  `aes256cisco`; from Arista EOS or a platform whose method no vendor
  page names, `aes256` under a `#` comment line that asks for a check
  on the device.  Every community record is read, and
  read-only: FortiOS has no write access for a community, so a
  read-write community from another platform is written read-only.
  The same holds for an SNMPv3 user, which FortiOS writes in no
  group: "The FortiGate SNMP implementation is read-only" (Fortinet,
  "SNMP"), and a user answers queries unless it says `set queries
  disable`.  A user whose group on the source reads is written as it
  is; one whose group could also write, or grants it no access, or
  whose grant the source's parser does not state, is written under a
  `#` comment line that asks for a check (not between two FortiOS
  configs).
  A record with `status disable` is left out, with a row.  So is
  everything where the SNMP service is off.  `config system snmp
  sysinfo` switches it on with `set status enable`, it is off by
  default (Fortinet, CLI reference of 7.0.5, 7.2.4, 7.6.5 and 8.0.0),
  and `show` prints no line for a default: **a text without that line
  counts as one of a FortiGate that answers no one.**  A row says so
  first; if you pasted the community block alone and SNMP is on, add the
  `sysinfo` block to the text and translate it again.  A user with a
  `mib-view`, with `queries disable` or with `status disable` is left
  out with the hosts it notifies, and a row counts them.  Up to 0.8.2
  each of these was written as in force.  Where SNMP is on, a row says
  that the FortiGate answers it on the interfaces whose `allowaccess`
  or `ip6-allowaccess` lists `snmp` (Fortinet, CLI reference, `config
  system interface`), and how many of the text's do: no output states
  that, so limit SNMP on the target.  A
  record's `config hosts` table is two lists, by each entry's
  `host-type` (`any` where none is set): FortiOS answers a
  community's queries only from a manager within an entry of `any`
  or `query` (Fortinet, "SNMP access to FortiGate"), and sends its
  traps to an entry of `any` or `trap` that is one address ("No traps
  will be sent when IP type is subnet", Fortinet's CLI reference).
  The first list is the community's `clients`, in address order --
  none where an entry is the whole address space, `0.0.0.0 0.0.0.0`
  -- and is written back with each entry's `host-type`.  RouterOS
  writes a list of one network (its community's `addresses`), so a
  community that lists one network crosses there with it, and VyOS
  writes a list of any length (each a `network` of the community), so
  every community that lists a host crosses there, and Junos writes
  any list (each a `clients` entry, closed by `default restrict`), a
  record with no host entry included; no other target has a form for
  the list yet, and neither RouterOS nor VyOS has one for a record
  with no host entry (RouterOS none for several networks either), so
  such a community is left out there, never written open to every
  host, and the job says so and is `partial`.
  A RouterOS community restricted to one network arrives as a
  community with that network as a `query` entry.  A record with no
  host entry is read
  as a community no host may query: no Fortinet page found says what
  it answers, and the reading that answers fewer is taken.  A
  community from another platform, which any host may query, is
  written with the whole address space as a `query` entry.  Not read,
  and counted in a row: IPv6 hosts (`config hosts6`), so a community
  is answered from fewer hosts than on the source; an entry of
  `host-type trap` that is a subnet, which is sent no traps; and a
  record with an entry that is not an IPv4 address and mask, or of
  another `host-type`, which is left out with its hosts.  Up to 0.8.2
  every entry was read as a trap host, and on another platform the
  community answered any host.  A record's own settings are read as
  well (Fortinet, FortiOS 7.6.4 CLI reference, `config system snmp
  community`).  A record with a `mib-view` (FortiOS 7.2) is left out,
  its hosts with it, as a community restricted to a view is on every
  platform.  A record that answers no query on port 161 -- both
  `query-v1-status` and `query-v2c-status` `disable`, or each version
  enabled on another `query-v1-port` or `query-v2c-port` -- is read as
  a community no host may query.  Its hosts are no trap hosts where
  both `trap-v1-status` and `trap-v2c-status` are `disable`, or a
  version enabled is sent to a `trap-v1-rport` or `trap-v2c-rport`
  other than 162; nor is a host entry that states its outgoing
  interface (`interface-select-method specify`, FortiOS 7.6) or a
  `vrf-select` other than 0 (7.6.1): the tree holds no host's port,
  interface or VRF, and every output writes a host in the global
  table, to port 162.  `auto` and `sdwan` are the device's own
  routing, and leave a host as it was.  A row counts each, never a
  name or an address; up to 0.8.2 none of those statements was
  read.  A
  record's hosts are read with its name as their
  community, and a trap host is a host of the record of the
  community its source sends it (the tree's first, where the source
  names none for it); with no community, each host is a `review:`
  line.  A host sent a community the tree does not hold is a
  `review:` line too: a record made for it would answer queries
  with a string the source only sent traps with.  A host another
  platform sends v1/v2c informs is a `review:` line too, not a host,
  and the job is `partial`: no FortiOS form for one is written by
  the codec.  A host sent SNMPv3
  notifications as a user is an address of that user's `set
  notify-hosts`, both ways: read where FortiOS sends it traps on port
  162 (the user's `status`, `trap-status` and `trap-rport` at their
  defaults, and no outgoing interface or VRF stated), as a host sent
  at the user's `security-level`, and
  written as one `notify-hosts` line of the user's entry.  FortiOS
  sends a user's notifications at the user's own level, so a host
  another platform sends at another level, one that is not an IPv4
  address, and one whose user is not written are each a `review:`
  line naming the host and the user, and the job is `partial`; a
  host the parser does not read, and each `notify-hosts6` host, is
  counted in a row.  Up to 0.8.2 no `notify-hosts` was read and no
  row said so, and every such host was a `review:` line as a target.
  Up to 0.8.2 every
  host went under the record of the tree's first community.  Up to 0.7.7 a `public`
  community record was made for such hosts -- one whose hosts may
  query the device with that name, `query-v1-status` and
  `query-v2c-status` being `enable` by default.
- RADIUS servers — `config user radius` with shared secret.  An LDAP or
  TACACS+ server (`config user ldap`, `config user tacacs+`) is not
  translated and makes the job `partial`, since it says who can log in; a
  section with no server in it does not
- DHCP servers — `config system dhcp server`, read as the server
  hands addresses out: every `config ip-range` less every `config
  exclude-range`, as the runs that leaves (ranges that meet or
  overlap are one run): the largest is the pool's range (of two as
  large, the lower), and the others are held beside it and written
  as `ip-range` entries of their own after it (`edit 2` and on, in
  address order).  ⚠️ Up to 0.8.2 such a server was read as its
  largest run, and a row said the others.  A run beside a pool's
  range that states one end, has an end that is not an address a
  client can be given, whose first address is above its last, that
  is outside the pool's network or that shares an address with a
  range written before it is not written, under a `# review:` line;
  the DNS servers of
  `dns-service local` (the interface's own address), `default` (the
  FortiGate's own, from `config system dns`, with a row where it does
  not state both — a FortiGate does not print one it has by default)
  or `specify` (`dns-server1` to `dns-server4`; `0.0.0.0` is none);
  the lease (604800 seconds where none is stated, and `0` a lease that
  does not end); subnet, gateway and domain.  A server of `status
  disable` is left out and said; one that hands out no address from a
  range (none stated, every one excluded, or `ip-mode usrgrp`) is said
  and not translated, since a target given a pool with no range hands
  out its whole network.  Reserved addresses, DHCP options, NTP, WINS
  and boot servers, a vendor- or user-class match and the like are a
  row each, never a value.  Written to FortiOS, a pool takes four DNS
  servers (`dns-server1` to `dns-server4`, as FortiOS 7.0 and later
  do; 6.2 takes three), and a fifth and beyond is a `review:` line.
  A pool the source states no range for, or one end of it (a Junos
  address-assignment pool, an OPNsense zone with no range), is written
  its network's hosts as its `config ip-range`, less the addresses the
  output gives its own interfaces (`config exclude-range`), since a
  FortiOS server with no range hands out no address; one with no
  network to take a range from, a range outside its network, or no
  address left is a `review:` comment in place of its `edit`.  A lease
  FortiOS does not take (it takes 300 to 8640000 seconds) is written as
  the nearest it does, and a pool with no interface is written without
  one.  Each is a `review:` line in the output and a warning of the job
- Local admin / user accounts — `config system admin` with
  `set password ENC ...` form-preserving migration.  An admin with no
  password is a `review:` line on every target, FortiOS included: no
  target writes an account with no password.  So is an admin whose
  login a remote server checks (below), with a password or without.
  The settings of an admin that are not read (`two-factor`,
  `schedule`, `peer-auth` and the like) are a row of the job: their
  names and how many admins state each, never a value

### From where an admin may log in

`set trusthost1 10.1.0.0 255.255.0.0` (up to ten, and ten more as `set
ip6-trusthost<N>`) lets an admin in from those networks only.  They are
read, and written back to a FortiGate in the same order, numbered from
1.  Every address (`0.0.0.0 0.0.0.0`, `::/0`) is what FortiOS has for
one nobody set, as a full configuration prints it, and is left out.
RouterOS is given the limit where it is one network.  No other target
is given it: the job has one warning for each such admin, with how many
networks the source names, and is `partial`, and the validation report
lists `/local-users/user/allowed-from`.  So has an admin left out under
a `review:` line, on a FortiGate too: add it with its limit.  Set the
limit on the device before the account is used: without it the account
is let in from any host.

### An admin a remote server checks

```text
config system admin
    edit "ops1"
        set remote-auth enable
        set accprofile "super_admin"
        set remote-group "net-admins"
        set password ENC ...
    next
end
```

FortiOS has the servers of `net-admins` check this login.  A password
on it is a backup, used when they cannot be reached (Fortinet, FortiOS
Administration Guide, "Remote authentication for administrators"), and
with `set wildcard enable` the one entry is every member of the group.
Written as a local admin it would let the backup password in every
day, so no target is written it:

- onto another platform a `review:` line stands in its place;
- onto a FortiGate the `review:` line is followed by the admin's own
  lines, each behind a `#` and without its password.  Make the user
  group first (`config user group` and its servers are not
  translated), then add the admin from those lines.

The job has a warning for each such admin and is `partial`, and the
validation report lists `/local-users/user/remote-login`.  The line
says RADIUS, LDAP or TACACS+ where every member of the group is a
server of that one kind, and "a remote server" otherwise.  ⚠️ Up to
0.8.2 such an admin with a password was written to a FortiGate as a
plain local one, with the backup password, and nothing said so.

## L3 redundancy: VRRP (no anycast)

**New in v0.2.0** (Wave B — classic VRRP wire-up).

FortiGate delivers HA / L3 redundancy exclusively through VRRP
groups; there's no anycast-gateway surface (anycast is a fabric
primitive on DC switches, not on edge firewalls).  The codec parses
the `config vrrp` table of an interface's edit and, for IPv6, the
`config vrrp6` table of its `config ipv6`.

### Grammar

```text
config system interface
    edit "vlan10"
        set vdom "root"
        set ip 10.0.10.1 255.255.255.0
        config ipv6
            set ip6-address 2001:db8:10::1/64
            set vrip6_link_local fe80::10
            config vrrp6
                edit 10
                    set vrip6 2001:db8:10::fe
                    set priority 110
                    set status enable
                next
            end
        end
        config vrrp
            edit 10
                set vrip 10.0.10.254
                set priority 110
                set preempt enable
                set adv-interval 1
                set authentication "secretpass"
                set status enable
            next
        end
    next
end
```

Read in both tables: the virtual address (`set vrip`, `set vrip6`),
`set priority`, `set preempt enable|disable`, `set adv-interval` and
`set status`; in `config vrrp`, `set authentication "<token>"` (→
`plain:<token>`) and `set version 2|3`, the group's VRRP version, as
well.  `set vrip6_link_local` is the virtual
link-local address of every IPv6 group of the interface (Fortinet,
["Adding IPv4 and IPv6 virtual routers to an
interface"](https://docs.fortinet.com/document/fortigate/7.2.0/administration-guide/901837/adding-ipv4-and-ipv6-virtual-routers-to-an-interface)).
Each entry is a `CanonicalVRRPGroup`; the two entries of one ID are
one group, as they are read from every other platform, and where
they state another priority, preemption or interval the `config
vrrp` entry's is translated and a row of the job says so.  An entry
of `set status disable` is left out, with a row.  `set adv-interval`
is a number of seconds up to FortiOS 7.4 and of milliseconds from
7.6.0 ([New Features
7.6.0](https://docs.fortinet.com/document/fortigate/7.6.0/new-features/101935/configure-the-vrrp-hello-timer-in-milliseconds)):
the export's `#config-version` line says which, and a number past
255 is milliseconds in any case; an interval between two seconds is
translated as the next one up, with a row.  ⚠️ Up to 0.8.2 the
number was read as seconds whatever the release, an entry of
`status disable` was read as a group in force, and `config vrrp6`
was not read.
An entry that states no version holds none: what FortiOS then runs
is not established for the releases read now.  A group of `config
vrrp6` alone holds none either: that table has no `version`
([CLI reference 7.0.1, `config system
interface`](https://docs.fortinet.com/document/fortigate/7.0.1/cli-reference/8620/config-system-interface)),
and no page read says which version it runs.  A version that is
neither 2 nor 3 is said in a row.  The version is written in `config
vrrp`; `config vrrp6` is written with none, and where a group holds
one a `# review:` line says that the group's other routers must run
the version FortiOS runs, which holds the job `partial`.  ⚠️ Up to
0.8.2 `set version` was not read, and nothing said so.
A `set vrdst` or `set vrdst6` is not read, and a row of the job names the groups
that have one: it lists the destinations whose route the group
watches ([Fortinet: "Using a Second Destination IP
(VRDST)"](https://help.fortinet.com/fos50hlp/52/FortiOS%205.2%20Help/ha.015.5.html)),
which are addresses, where the VRRP of every other platform
tracks an interface.  ⚠️ Up to 0.8.2 the first address was read as
a tracked interface, and written as one onto every other target
(`track interface <address>` on Junos).

VRID is bounded to 1-255 (IETF spec + pydantic validator); edits
with out-of-range IDs or no virtual address are silently dropped on
parse.

### Known limitations

- **Only IETF VRRP is written.**  A group of another protocol (NX-OS
  HSRP, OPNsense CARP) is not written; a `# review:` line in its
  `config vrrp` says so, and the redundancy has to be made again on
  the target.  The capability matrix declares the group `lossy`
  (severity `warn`), so the job says so.
- **One IPv6 virtual IP a group, one virtual link-local address an
  interface.**  A further one, and a group whose one virtual IP is
  link-local, are not written; a `# review:` line says so.  Where the
  source states no virtual link-local address none is written, and
  Fortinet's example of an IPv6 group states one: check it on the
  target.  Declared `lossy` (`virtual-ipv6s`).  ⚠️ Up to 0.8.2 the
  address was written as `set vrip6` in `config vrrp`, which has no
  such setting; translate such a config again.
- **An advertisement interval is written in seconds.**  FortiOS takes
  milliseconds from 7.6.0, and the output does not know which
  release it is for, so on FortiOS 7.6 or later a `set
  adv-interval` of the output has to be multiplied by 1000.  A config
  read from FortiOS 7.6 or later is written in milliseconds.
- **Single VIP per group.**  FortiOS `set vrip` accepts a single
  address per group.  Cross-vendor migration from multi-IP sources
  (Cisco IOS-XE secondaries, Junos `virtual-address [ X Y Z ]`)
  emits the first VIP and drops the tail with a `# review:` line
  — operator must split into multiple groups manually.
- **Custom virtual-MAC per group drops.**  FortiOS uses
  `set vrrp-virtual-mac enable/disable` as an interface-wide toggle
  (defaults to disable — FortiOS uses its NPU MAC instead of the
  IETF `00:00:5E:00:01:VRID`).  The canonical `virtual_mac`
  per-group override has no FortiOS equivalent.
- **A VRRP key is not written.**  FortiOS has no setting for one
  (Fortinet's [CLI reference](https://docs.fortinet.com/document/fortigate/7.0.0/cli-reference/10620/config-system-interface)
  names none under `config vrrp`, and its Technical Tip
  ["VRRP MD5 authentication is not possible"](https://community.fortinet.com/t5/FortiGate/Technical-Tip-VRRP-MD5-authentication-is-not-possible/ta-p/197577)
  says so of MD5).  A group whose source has a key is written without
  it, under a `# review:` line, and the job is `partial`: the group's
  other routers must run without one too.  Declared `unsupported`
  (`authentication`).  ⚠️ Up to 0.8.2 the key was written `set
  authentication`, and such a line was read as a key.
- **A tracked interface is not written.**  FortiOS VRRP watches
  the route to a destination address (`set vrdst`), not an
  interface, so a group that tracks an interface (an IOS-XE track
  object, Arista `vrrp N track ...`, Junos `track interface`) is
  written without it, under a `# review:` line.  Declared
  `unsupported` (`track-interfaces`).  ⚠️ Up to 0.8.2 the first
  tracked interface was written as `set vrdst <interface>`.
- **A group's description is dropped.**  A FortiOS `config vrrp`
  entry has no description.  Declared `lossy` (`description`).
- **`vrgrp`, `vrdst-priority`, `start-time`**, and other FortiOS-
  specific knobs (group-of-groups synchronisation, alternate-
  priority for destination unreachable, startup-delay) are not in
  canonical scope and drop on cross-vendor render.
- **No anycast-gateway grammar.**  FortiGate is a firewall / edge
  platform; the three anycast canonical paths
  (`virtual-gateway-address` v4/v6, `anycast-gateway-mac`) are
  declared `unsupported` and parse-and-ignore.  The interface's own
  address beside a gateway (Junos `address X virtual-gateway-address
  Y`, AOS-CX `active-gateway`) is written; only the gateway is
  dropped, and the validation report lists it.  ⚠️ Up to 0.7.7 the
  address was dropped with it, and the interface had none.

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model; see `02-per-vendor-grammar.md` §
  "FortiGate" for the per-knob lossiness rationale.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (FortiGate explicitly out of scope as a
  firewall/edge platform without fabric primitives).

## Lossy paths

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  An admin profile is written as it stands
  only from a config of a FortiGate.  From another platform an account
  at privilege 15 is given `super_admin`, and one below it is a review
  comment, since FortiOS documents no built-in profile below
  super_admin (prof_admin can change the configuration); the source's
  role is not carried.  An account at a level from 2 to 14 is such a
  comment, and `/local-users/user/privilege-level/from-2-to-14` is
  `unsupported`.
  An administrator with `set guest-auth enable` may make guest accounts
  and nothing else, whatever its profile.  No target is told that, a
  FortiGate included, so it is left out, with a row that counts them.
  An account in an admin profile the source config defines (any but
  the factory `prof_admin` and `super_admin`) is written under a
  `review:` line onto a FortiGate, since what the profile grants is
  not translated, and the job is `partial`.
- **`/system/dns`** with view scoping — view definitions parse-and-
  ignore (`config system dns-database`); cross-vendor mappings
  collapse to global DNS.
- **`/routing/static-route/vrf`** (unsupported) — no VRF is
  written: the output puts no interface or route in one.  A route of
  another vendor's VRF is left out under a `# review:` line in
  `config router static` (FortiOS names a VRF by a number, `set vrf
  <0-251>`, which a VRF's name does not give), and the job is
  `partial` for its VRF.  ⚠️ Up to 0.7.7 it was written into the
  global table, where it routed traffic the source routed in
  another.
- **`/interfaces/interface/config/description`** — a description
  holds 255 characters, so a longer one of another vendor is cut
  there, under a `# review:` line; and a FortiOS alias beside a
  description goes to a FortiOS target only.
- **`/interfaces/interface/config/type`** — read from `set type`
  (physical, vlan, aggregate, redundant, loopback, tunnel) or a
  `set vlanid`, and otherwise taken from the name's shape.
- **`/interfaces/interface/config/{ip-mtu,ipv6-mtu}-beside-mtu`** —
  FortiOS has one MTU for the payload and the IP packet of either
  family.  An interface whose source states an IP or IPv6 MTU apart
  from its MTU (IOS-XE or AOS-CX `ip mtu`, IOS XR `ipv4 mtu`, Junos
  `family inet mtu`, `ipv6 mtu`, `family inet6 mtu`) is written with
  the MTU alone, and IP packets up to it are sent.
- **`/interfaces/interface/tunnel-type`** — FortiOS makes a tunnel
  from a `config system gre-tunnel` or IPsec phase-1 entry, which the
  output has none of, so a tunnel is `set type tunnel` under a `#
  review:` line (see the interfaces above) and its encapsulation is
  not written.
- **VRRP** — a group of another protocol, a second virtual IP, an
  IPv6 virtual IP, a virtual MAC and a description: see the VRRP
  limitations above.
- **`/vlans/vlan/{id,name,description}`** — FortiOS has no VLAN apart
  from a VLAN interface on a parent, and one label for it, the
  interface's alias: see the VLANs above.  A VLAN another platform
  carries on a port or a LAG is written as a VLAN interface on it,
  and read back as a routed sub-interface of the port with no VLAN
  record.
- **SNMP** — a read-write community is written read-only; an SNMPv3
  user's group and what it grants are not written (a user that could
  write, or had no access, is written under a comment line), nor its engine ID
  (engine IDs are the device's own); a user of AES-192 or 3DES is a
  comment line (see the SNMP paragraphs above).  An `auth-pwd` or
  `priv-pwd` written `ENC` claims a value this device encrypted, so a
  key localised to another agent is refused with its user, a
  `review:` comment line in place of the `edit` block, and a
  portable passphrase is written without `ENC` for FortiOS to
  encrypt.

## What we don't do

These are the FortiGate flagship surfaces deliberately deferred to
[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall policy table** — `config firewall policy` (the
  zone-pair / interface-pair stateful policy table is FortiGate's
  primary semantic; cross-vendor translation doesn't preserve
  meaning).  A policy table with rules in force (`policy`, `policy6`,
  `local-in-policy`, `local-in-policy6`) makes the job `partial`, onto
  every target, and its row counts them.  Up to 0.9.0 it did not
- **NAT** — VIPs, IP pools, central-NAT, SNAT, DNAT
  (`config firewall vip` etc.)
- **IPsec VPN** — `config vpn ipsec phase1-interface` /
  `phase2-interface`
- **SSL-VPN** — `config vpn ssl settings`, portal config, web-mode
  bookmarks
- **Web-filter / antivirus / IPS / application-control** — UTM
  profiles
- **SD-WAN** — health-check, SLA, performance-SLA rules
- **FortiGuard categories** — license-bound URL category lists
- **Routing protocols** — BGP / OSPF stanzas (informational only)
- **Certificates / PKI**

Which headers a LAG hashes on (`set algorithm`, in an aggregate's edit) the tree has no field for.
It is named in a `config system interface / set algorithm:` row of the job's Tier-3 list -- the LAGs,
never the value -- and the target hashes by its own default.  Up
to 0.8.2 the line was left out and nothing said it.

Declared `unsupported` as a target, so a job onto FortiOS that holds
one is `partial` and lists it:

- **Switching**: a port's switchport mode, access VLAN, trunk list,
  native VLAN and voice VLAN, and a VLAN's tagged and untagged port
  lists.  Every FortiOS port is routed, and a VLAN is an interface
  on one parent (see the VLANs above).
- **VRFs** (`/routing-instances/instance` and its fields, an
  interface's VRF, a route's VRF) -- no VRF is written; see the
  interfaces and the static routes above.
- **VXLAN** (`/vxlan-vnis/vni` and every field of a VNI) and **EVPN
  Type-5 routes**.
- **A tunnel's two ends** (see `tunnel-type` above).
- **The routed sub-interface that takes its port's untagged frames**
  (`dot1q-native`): the sub-interface is written for its tag alone.
- **A tracked interface of a VRRP group, and every virtual gateway
  and its MAC** (see the VRRP limitations above).
- **Syslog servers** (see the top of this page).
- **An SNMP community the source answers from an IPv6 network**
  (`config hosts6` is not written, so the community is left out
  rather than answered from fewer hosts), and **a trap host sent a
  community the device does not hold** (a `review:` line: a record
  made for it would answer queries).
- **Firewall policy and NAT rules** (Tier 3, above).

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`kevinguenay_fgt_70g_branch.conf`** — FortiOS 7.6.6 branch
  config for FortiGate 70G ZTP deployment (12,317 lines covering
  system global, fortilink, LAG_INTERNAL aggregates, BGP loopback,
  SD-WAN, IPsec, firewall policies, web-filter, antivirus, IPS —
  each block of the Tier-3 surface here is a row of the banner)
- **`kevinguenay_fgt_vm_hub.conf`** — FortiOS 7.6.6 VM-based hub
  config (13,827 lines; hub-side counterpart to the branch)
- **`user_contrib_fg100e_fos7213.conf`** — operator-contributed
  physical FortiGate 100E on FortiOS 7.2.13 (35K+ lines, 34
  interfaces, 5 VLAN sub-interfaces, 2 LAGs, 6 DHCP servers,
  full firewall policy table, VIPs, SDWAN health-check, IPsec,
  SSL-VPN portal — first physical-appliance + first 7.2.x
  capture in the corpus)

Spans FortiOS 7.2.x and 7.6.x; FortiGate VM, 70G branch hardware,
and 100E physical hardware.

## A quoted value of several lines

FortiOS prints a value of several lines as it is, between its quotes,
as the committed captures show for a certificate (`set certificate
"-----BEGIN CERTIFICATE-----` ... `-----END CERTIFICATE-----"`), a
private key and a replacement message's HTML (`set buffer "<!DOCTYPE
html>` ... `"`).  A quote, an apostrophe or a backslash in a value is printed
with a backslash in front of it (`\"`, `\'`, `\\`), as the committed
captures show; the parser takes a backslash as escaping the character
after it, whichever character that is.

The parser reads such a statement whole, up to the line whose quote no
backslash escapes, so none of its lines is a statement of its own: a
line `end` in a value closes nothing, and a line of HTML that reads
`config system admin` is no account.  The Tier-3 detection and the
release (`#config-version`) are read from the text with the value's
lines emptied, each line keeping its number.  A line that begins with
`#` is a comment, whatever quotes it holds.

Refused, in words that name the line and quote nothing of the text:

- **a value that no later line ends** -- the rest of the config would
  be its text.  Paste the configuration whole, as the FortiGate prints
  it (a backup file, or the output of `show`);
- **a line of a value that ends in another character than a line feed**
  (a form feed, a vertical tab, a carriage return on its own; `\r\n`
  is a line feed) -- the device does not end a line there, so where the
  value ends is not where the lines say.

A value of several lines that the tree keeps -- an interface's alias,
a static route's comment -- reaches every target on one line, each
break as a space, and the job says where
([`../CAPABILITIES.md`](../CAPABILITIES.md) § C1).  A FortiGate target
loses the layout too.

## Where a block ends

FortiOS ends an entry of a table (`edit`) with `next`, and a block
(`config`) with `end`.  Fortinet's Administration Guide ("Command
syntax") says that `next` saves the entry and goes back to the table,
and that `end` saves the entry and the table and leaves it.  A
FortiGate prints every block ended, and the parser reads a text so:

- an `end` with an entry open ends the entry and the block, and the
  entry is kept;
- a `next` with no entry open where it stands -- inside an interface's
  `config ipv6`, which `end` ends -- or an `end` with no block open
  closes nothing.  It is counted in one row of the migrate page's
  Tier-3 banner, `<n> next or end lines that close nothing open (the
  first is line <k>)`, which shows none of the text, and the lines
  after it are read where they stand.  Like the row of the statements
  in no block, it is no sign that the text was a config.

Refused, in words that name a line and quote nothing of the text:

- **a text that stops inside a block** -- a paste cut short, or a block
  whose `end` was lost, so that every block after it was read into the
  one left open.  The sentence names the line of the block at the top
  that is open.  What the block holds after the last line given cannot
  be told, nor whether the FortiGate would keep an entry the text
  leaves open: Fortinet's pages say what `next`, `end` and `abort` do,
  and nothing of a text that stops before them;
- **an `edit` inside an entry that no `next` has ended** -- FortiOS
  opens a table inside an entry with `config`, so the text lost a
  line, and which entry the lines after it belong to cannot be told.

Up to 2026-12-03 an entry open at the end of the text was dropped, and
so was an entry an `end` closed, with nothing said; and a stray `next`
dropped the block it was in and ended the entry around it, so the
entry's `config ipv6` was lost and every entry after it in the table
was a statement in no block.

## Common gotchas

- **A zone goes to FortiOS by its name, which FortiOS takes from
  7.4.2.**  The renderer writes `set timezone "<name>"` and cannot
  tell the target's release; a FortiGate before 7.4.2 takes an index
  into its own table of zones instead (Fortinet Community, "Technical
  Tip: Setting the system time"), so set the zone there by hand.

- **A FortiOS time-zone index is read only where two tables agree.**
  Before 7.4.2, `set timezone` holds a "Number corresponding to your
  time zone from 00 to 86" (FortiOS CLI Reference, `config system
  global`; the list under it runs to 87), and Fortinet publishes no
  table from an index to a name of the tz database.  So an index is
  read as a zone only where (1) Fortinet's table prints the same label
  for it in the CLI reference for 7.0.0, 7.2.0, 7.2.13 and 7.4.1, and
  (2) that label, with `GMT` written `UTC` and the hour in two digits,
  is a Windows display name in Unicode CLDR 48's `windowsZones.xml`,
  whose zone is then the tree's, by the IANA name CLDR's
  `bcp47/timezone.xml` gives it.  `04`, `(GMT-8:00) Pacific Time (US &
  Canada)`, is `America/Los_Angeles`.  The tables are not the same in
  every release: 7.2.13 prints Almaty and Astana at GMT+5:00 under
  index 49 and Dhaka alone under 50, and both 7.2.13 and 7.4.1 add
  Kyiv to 31, so those rows are not read.  That a FortiOS label means
  the Windows zone of the same name is inferred from the two labels
  being the same, and whether FortiOS kept the tz database's
  summer-time rule for a row is not established.  An index is read
  only where the config's `#config-version` line names a release from
  7.0.0 to 7.4.1: the tables of earlier releases were not read, and a
  config with no such line does not say which table it was written
  against.  Any other index is no zone, and a row says why.  The table
  is `netcanon/migration/codecs/fortigate_cli/zone_index.py`.

- **A RADIUS secret typed without `ENC` migrates; an `ENC` secret goes
  to FortiOS only.**  FortiOS prints a stored secret as `set secret
  ENC <blob>`, encrypted under the FortiGate's own key: it is written
  back onto FortiOS, and onto any other target the server is written
  with no key, beside a review line.  A `set secret <secret>` written
  without `ENC` -- a config typed by hand, or a template -- is the
  secret itself, and migrates.  With 0.7.7 or earlier such a secret
  was refused on every other target as if it were encrypted.
- **A redundant interface is the bond that needs nothing of its
  peer.**  In a redundant interface (`set type redundant`) "traffic
  only goes over one interface at any time" (Fortinet, FortiOS
  Administration Guide, "Aggregation and redundancy"), so the ports it
  faces need no aggregate, as a RouterOS `active-backup`, `balance-tlb`
  or `balance-alb` bond, a VyOS `active-backup`,
  `transmit-load-balance` or `adaptive-load-balance` bond and an
  OPNsense `failover` LAGG need none.  It is read as such a LAG, of its
  members, and each of those is written as one.  A `balance-tlb` or
  `balance-alb` bond balances what it sends over every port and a
  redundant interface does not: that balancing is lost.  Onto a switch
  a redundant interface is a static aggregate with a review line beside
  it and a warning in the job.  Its name is the operator's own, as an
  aggregate's is: give it the target's name in the port map.  ⚠️ Up to
  0.7.7 a redundant interface was read as a port with its address and
  its members as ports of no LAG -- onto FortiOS it came back with no
  type and no members -- and such a bond of another platform was
  written as a static aggregate (`set lacp-mode static`).
- **Two 802.1Q tags are read; 802.1ad is left out.**  A VLAN
  interface whose `set interface` is a VLAN interface of one 802.1Q
  tag on a port or an aggregate is two 802.1Q tags on that port, the
  outer interface's outside and its own inside -- Fortinet's
  ["QinQ 802.1Q in 802.1Q"](https://docs.fortinet.com/document/fortigate/7.0.7/administration-guide/554099) -- where neither says `set vlan-protocol 8021ad`
  (`8021q` is the default, [CLI reference, `config system interface`](https://docs.fortinet.com/document/fortigate/7.0.0/cli-reference/10620/config-system-interface)), and it goes onto another
  vendor as a sub-interface of the port with both tags.  ⚠️ Up to
  0.8.2 it was left out with a row of the Tier-3 banner.  A VLAN
  interface that says `8021ad` (Fortinet's "QinQ", whose outer tag is
  another EtherType), one on such an interface, a third tag, and a tag
  on a switch's VLAN interface are still left out with their
  addresses, and a row of the Tier-3 banner names each (a route or a
  DHCP server that names it keeps the name, which is then defined by
  nothing in the output): the tree's tags are 802.1Q tags.  ⚠️ Up to
  0.7.7 each was read as a VLAN interface of one 802.1Q tag.  So is
  a VLAN interface whose `set vlanid` is no VLAN id (0, 4095), which
  up to 0.7.7 made no VLAN and kept the interface with no tag.
- **Names no other vendor has** — a hardware switch (`internal`,
  `lan`) and the SSL-VPN pseudo-interface (`ssl.root`) have no form
  on another vendor and are dropped, with whatever address they
  hold; `naf.root`, `l2t.root` and an interface with a name of your
  own are not read by the port translator and are left under that
  name.  The job is `partial` for each — with no devices declared,
  `unresolved_ports` for the dropped, `untranslated_ports` for the
  ones left; with both declared, a name that is not a port of the
  source device is in `port_mapping_plan.unresolved_ports` and the
  job's own lists hold the rest — until an entry of
  `port_rename_map` decides it: a name on the target, or `null`.  A
  hardware switch that holds the LAN address wants a name (a VLAN
  interface, usually), not a drop.
  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **`ENC <base64>` encrypted secrets** — round-trip through the
  canonical `hashed_password` field with format-preservation; never
  decoded to plaintext.
- **A password typed in the source** (AOS-S `plaintext`, AOS-CX
  `password plaintext`, VyOS `plaintext-password`) is written as
  FortiOS: `set password "<password>"`, for the FortiGate to encrypt
  on save.  ⚠️ Up to 0.7.7 it was written `set password ENC
  <password>` — a claim that it is a blob this FortiGate encrypted —
  so the account did not hold the password; translate such a config
  again.  Every value FortiOS takes in quotes -- an admin's name and
  access profile, the SNMP community, an SNMPv3 user and its keys,
  an interface's name, a LAG's members, a VLAN's parent, a
  route's device, a DHCP pool's interface and domain, a RADIUS server,
  a description -- is written with FortiOS's escape for a `"` and a
  `\` (`\"`, `\\`), and the parser reads an `edit` name back through
  the same escape.  A RADIUS key typed in the source is under it too
  (`set secret "<key>"`).  ⚠️ Up to 0.8.2 such a key was written bare,
  so a key with white space or a quote was not one value of its line.
- **An admin whose password cannot be carried is left out** as a
  target, with a `# ... review:` line in its place.  ⚠️ Up to 0.7.7
  the admin was written without its password (`edit`, `set accprofile
  "super_admin"`) — an admin with no password; read old outputs for
  an `edit` after a `review:` line.
- **Declaring a FortiGate as the source device** — with both devices
  declared (in the Interface rename modal or on the API), a correctly
  declared FortiGate is still
  `partial`: pseudo-interfaces the codec does not classify come back
  as off-inventory, and — onto another vendor's device — a VLAN
  interface on a hardware switch, a loopback or a tunnel under a name
  of its own keeps that name and is listed (`untranslated_ports`).
  ⚠️ Up to 0.8.2 one whose name the codec reads as a port (`DMZ`,
  `MGMT`) was dropped (`displaced`) or listed on a port the target
  does not have (`landed_off_target`).  The stock
  `fortilink` aggregate is a LAG with no number in its name: it keeps
  its name and its address, is listed (`untranslated_ports`), and a
  warning says its member ports may be in no LAG of the output.
  ⚠️ Up to 0.8.2 it was read as a physical port: with no devices
  declared its address was on a port of the target, and with both
  declared it was dropped.  Name such
  an interface in `port_rename_map` to decide it.  Between two
  FortiGates such a name is not read at all: `fortilink`, `DMZ` and
  `MGMT` stay as they are written.
  FortiOS interface names are an operator's free text and are kept
  apart by case: `DMZ` beside a port `dmz` is its own interface.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **A FortiGate with virtual domains (VDOMs) is refused.**  Its
  configuration is printed inside two blocks of its own, `config
  global` (the interfaces among the global settings) and `config
  vdom` (each VDOM's tables, under an `edit` of its name), as
  Fortinet's Administration Guide shows in its multi-VDOM examples.
  The parser reads the configuration of a FortiGate without VDOMs,
  whose tables are each a block at the top of the text; read as it
  is, a configuration with VDOMs was an empty one, in a `partial` job
  that said nothing of why.  It is now refused in a sentence that
  names the line of the first such block and quotes nothing of the
  text.  A configuration without VDOMs, whose interfaces say `set vdom
  "root"`, is read as before.
- **Most of a FortiGate config is Tier-3** (firewall, NAT, VPN,
  UTM); Netcanon translates the cross-vendor-translatable subset
  (interfaces, VLANs, DHCP, RADIUS, SNMP).  Each `config` block at the
  top of the text that no reader takes is a row of the migrate page's
  Tier-3 banner -- `config` and the block's path, never a value -- and
  a statement in no block is counted in one row that shows none of
  its text.  A table or a setting inside a block the parser reads that
  its reader does not take has no row of this kind.  Up to 2026-12-03
  only the blocks the detector knows (firewall, VPN, UTM, router
  policy) had a row, and the rest -- zones, IPv6 addresses, SD-WAN,
  settings, logging -- were carried past with nothing said.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § B, "A block's path".
- **Backup-side**: requires netmiko or paramiko-shell collector
  with `cisco_more_paging: false`.
- **Declaring a FortiGate as the source or target.**  The FortiGate
  40F, 60F (and 61F), 70G (and 71G) and 100E (and 101E) are a model
  family, `fortigate/FortiGate`, with one mode, `standalone`: a unit
  on its own.  Each port is named as the model's port-list in
  Fortinet's Hardware Acceleration guide prints it, in that order: a
  word and a number counted from 1 within the word (`internal1`,
  `port14`, `ha2`), or the word alone for a word the model has one
  port of (a 40F's `wan`, a 60F's `dmz`, a 100E's `mgmt`, and the
  FortiLink ports `a` and `b`).  The uplinks are the WAN ports, and on a 100E
  `port15` and `port16`, which share the two SFP cages, as the older
  flat profiles have them; a 100E's `mgmt` is its management port,
  which pairs with the other side's.  Every name is graded
  `vendor-doc`, and none `capture`: the committed 70G and 100E
  configurations each hold interfaces the parser reads as ports and
  the panel does not have (below).  A port is listed by its own name:
  which ports a model's default hardware switch (`internal`, `lan`)
  or its FortiLink aggregate holds is in no Fortinet document read,
  and is not modelled.  FortiOS names no member and no slot, so an HA
  cluster is declared as one unit.  The flat target profiles of the
  40F, 60F and 100E are still offered beside the family, list their
  ports in the same order, and describe the same ports; each carries
  its model's grade and source from the family (`vendor-doc`).  Not
  described, each for a reason the family's file gives: the FortiWiFi
  models, the 40F-3G4G and 70G-POE, the 100EF and 140E-POE, and the
  Rugged 60F.
  A configuration names the model that saved it on its first line,
  `#config-version=<token>-<version>-FW-build...`, and detection
  reads the token: the source picker of the Interface rename modal
  offers the device it names (`POST
  /api/v1/migration/detect-deployment` on the API).  Fortinet
  documents no token for these models, so the family lists one only
  where a configuration was seen: `FGT70G` and `FG100E`.  A 40F or
  a 60F is declared by hand.  Nothing after the version is read
  (`user=` names the administrator who saved the file).  ⚠️ A
  proposal from either committed configuration is `consistent:
  false`, and lists `modem` with `default-mesh` (70G) or an `ssl`
  interface (100E): the first is the USB modem's interface, written
  `set type physical`, the second a `vap-switch`, and the third an
  `ssl` interface, two types the parser reads by the name's shape, so
  all three are read as Ethernet ports.  None is a port of the panel.
  See [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.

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
