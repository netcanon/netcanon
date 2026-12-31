# Cisco IOS-XR — What works for me?

If you operate Cisco IOS-XR service-provider routers (ASR 9000 / NCS
5500 / NCS 540 / XRd) and want to know what Netcanon does for you,
this is the page.

## TL;DR

- **`cisco_iosxr`** — `show running-config` text **bidirectional**
  (parse AND render).  **Certification: certified.**

IOS-XR is a routing-only platform with grammar distinct from both
IOS-XE and NX-OS — it gets its own codec and `CapabilityMatrix`.  The
codec targets the IOS-XR 6.x / 7.x surface: 4-segment interface
naming, Bundle-Ether LAGs, top-level `vrf` stanzas with route-targets
(and route-distinguishers harvested from the BGP block), dot1q
sub-interface VLANs, and the `username` block.  The SP-routing /
policy stanzas (`router bgp` / `router ospf` / `router isis` / `mpls
ldp` / `route-policy` / `prefix-set`) are surfaced on the migrate
banner via `dropped_tier3_sections`, **not** translated.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable)
— auto-translatable:

- `hostname`
- Interfaces — name, description, enabled state, MTU, IPv4 + IPv6
  addresses (a link-local one as `ipv6 address <address> link-local`,
  which has no prefix length: a source that gives another than 64 bits
  is a `! review:` line), per-interface VRF membership (bare `vrf
  <name>`)
- Static routes — default VRF **and** per-VRF (`router static / vrf
  <name>`), from every `router static` block of the config (a second
  block, as a config merged by hand has, is the same static
  configuration)
- The VRF `default` is the global table (Cisco: "You cannot create a
  VRF named default, but you can reference the default VRF"): a port
  (`vrf default`) or a route (`router static / vrf default`) of it is
  in no VRF in the output.  ⚠️ Up to 0.9.0 it was read as a VRF of its
  own

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats) —
translatable with caveats:

- VLANs — the 802.1Q tag of a routed sub-interface (`encapsulation
  dot1q <id>`): IOS XR has no VLAN database, so a VLAN is read from a
  tag and written only as the tag of a sub-interface that carries it,
  with no name and no port membership (see [lossy](#lossy-paths))
- VRFs — name, description, route-target import/export (the
  route-distinguisher is harvested from / rendered to the `router bgp`
  block; see [lossy](#lossy-paths))
- LAGs — Bundle-Ether (`bundle id <N> mode <m>` on member interfaces),
  reconciled with cross-vendor names like `Port-channel<N>` / `ae<N>`;
  `Bundle-Ether<N>.<M>` is a sub-interface of the bundle, read as an
  interface and not as a LAG of its own
- Local users — `username` block (group → role + secret hash),
  form-preserving.  The secrets IOS XR takes are written `secret 0`,
  `5`, `8`, `9` or `10`, or `password 7` (a `$1$` digest from another
  platform as `secret 5`, a `$6$` one as `secret 10`); an account with
  no secret, or with a secret in a form IOS XR cannot take, is a
  comment line (`! user "<name>" -- review: ...`) and not an account.
  As a source, a type 5 secret that holds an MD5 crypt and a type 10 one
  that holds a SHA-512 crypt are read by that crypt id, and the account
  is written wherever the target takes it: type 5 onto IOS-XE, NX-OS,
  EOS, OS10, Junos and VyOS, type 10 onto EOS, OS10, Junos, OPNsense and
  VyOS (up to 0.8.2 a type 10 reached only VyOS, and neither reached
  OS10). The job warns of each account an output carries an MD5 crypt
  for, a weak hash: set a new password for it on the device
- SNMP — `snmp-server community <c> [RO | RW]` (read-only where no
  access is stated, as Cisco says), `snmp-server location`,
  `snmp-server contact`, and a v1/v2c trap host.  A community
  restricted to a view or an ACL, or printed `encrypted` (the value
  is the router's encryption of the community, not the community),
  is not read.  Nor is any community where management plane protection
  takes SNMP from named hosts only (`control-plane`,
  `management-plane`, `allow SNMP peer` or `allow all peer` with an
  address: Cisco, "Management Plane Protection Commands", as its text
  is indexed); a row counts them, and up to 0.8.2 they were written for
  every host.  With interfaces named and no host, "no interfaces except
  designated management interfaces accept network management traffic"
  (Cisco, "Implementing Management Plane Protection", as its text is
  indexed): the communities are read, and a row says to limit SNMP on
  the target, unless `interface all` allows SNMP.  A host is read only where its line states `udp-port
  162`: Cisco's IOS XR command reference gives 161 as the default
  port of `snmp-server host`, the tree holds no host's port, and
  every output writes a host to port 162, so a host whose line names
  no port is not read rather than sent where its line may not send
  it.  Nor is a host sent to another port, one whose community is
  printed `encrypted`, or one sent SNMPv3 notifications.  A row of
  the job counts each, and shows no value; the hosts of a `snmp-server
  vrf` stanza are said by the stanza's row.  As a target each host
  is written `snmp-server host <address> traps version 2c <community>
  udp-port 162`, the port stated so that the line does not rest on
  the default.  A host sent v1/v2c informs (`informs`, which the
  host acknowledges and the router sends again until it does) is
  read as one, and written `snmp-server host <address> informs
  version 2c <community> udp-port 162`; up to 0.8.2 an informs line
  was read as a trap host.  Whether IOS XR, as Cisco documents of IOS, makes a
  host line's community that is no `snmp-server community` a
  community of its own is not established, and a host whose
  community is none of the device's is a comment line.  Nor does
  the reference say whether a second host line for one address
  adds a receiver or replaces the first: a second host of one
  address sent another community is written as the source holds
  it, under a line that asks for a check on the device.  Up to
  0.8.2 the codec neither read nor wrote SNMP
- Time zone — `clock timezone <zone> <region>`, the form Cisco
  documents for IOS XR 7.x: the region is a name of the tz database
  (`clock timezone IST Asia/Calcutta`) and the zone is the name the
  router shows.  The offset form Cisco documents for 32-bit IOS XR
  (`clock timezone PST -8`, hours and optional minutes) is read as
  the IOS-XE parser reads it: the database's fixed zone of an offset
  in whole hours (`Etc/GMT+8`), where no `clock summer-time` is
  stated.  The last line is the zone, and its label is not read; any
  other value is a row and no zone.  As a target IOS XR is written
  the 7.x form, under a label of the renderer's own: `UTC` and the
  offset for UTC and a fixed offset (`clock timezone UTC-5
  Etc/GMT+5`), and the name's last part for any other (`clock
  timezone Berlin Europe/Berlin`).  A label the source states (`IST`)
  is not carried.  Cisco's YANG model gives both words as strings
  with no limit of length; what the router shows the label for, and
  whether it takes every name of the database, is not established,
  and no committed input has a `clock timezone` line.  Up to 0.8.2
  the line was a row, and a zone from another platform was in no IOS
  XR output

> **Management-plane caveat.**  When IOS-XR is the **target**, the codec
> now renders `domain name-server` / `ntp` / `logging <ip>` (promotion
> #13 — DNS / NTP / syslog round-trip, alongside the pre-existing
> `domain name`) and `clock timezone`, but still emits no `dhcp` /
> `radius-server` config or SNMPv3 user — those surfaces stay declared
> `unsupported` (the live validation report flags the loss rather than
> reporting `severity: ok`).  See [What we don't do](#what-we-dont-do).

## Lossy paths

- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  It is written as it stands only from a
  config of IOS XR.  From another platform the account is given `group
  root-lr` at privilege 15 and `group operator` below it, chosen from
  the privilege level; the source's role is not carried.
  An account at a level from 2 to 14 is in `operator` too, declared at
  `/local-users/user/privilege-level/from-2-to-14`.
  An account in a user group the source config defines is written
  under a `review:` line onto IOS XR, since what the group grants is
  not translated, and the job is `partial`.
- **A route's administrative distance past 254.**  IOS XR takes 1
  to 254.  A route of a larger distance from another platform is
  written with 254, which the router installs, under a `! review:
  static route <prefix> has administrative distance <n> in the
  source ...` line written before `router static`.  A source that keeps a route of distance 255 out
  of its table did not run that route: check it by hand.  An IOS-XE
  route of distance 255 is left out at the source (see the IOS-XE
  page).  ⚠️ Up to 0.7.7 it was written with 254 and said nothing.
- **`/routing/static-route/description`** — the static-route name /
  description drops on render.
- **`/routing-instances/instance`** — VRF name / description /
  route-target round-trip cleanly, but the **route-distinguisher**
  lives in the BGP block (`router bgp <asn> / vrf <name> / rd <rd>`),
  not the `vrf` stanza.  The codec wires a minimal BGP-RD harvest +
  a minimal `router bgp` RD-carrier on render whose ASN is derived
  from the RD administrator field (`<asn>:<nn>` convention).  The
  tree holds no BGP AS number, so the block's AS is the first RD
  administrator that is an AS number: a config whose AS differs from
  it comes out with the RD's number, and one whose RDs are all
  IP-based (`10.254.1.1:65102`, as on the batfish PEs) comes out as
  `router bgp 65000` — a placeholder, from IOS XR onto IOS XR as
  well, under a `! review:` line that says so, and the job is
  `partial` (⚠️ up to 0.8.2 nothing said so, and the job was
  `completed`).  Replace it with the router's own AS before the
  config is loaded.  The RD values themselves round-trip.  An XR
  source with no `router bgp` stanza keeps `route_distinguisher=""`.
  `l3_vni` (EVPN Type-5) is not modelled — IOS-XR EVPN is a Tier-3
  `l2vpn` / `evpn` surface.
- **`/interfaces/interface/4th-port-segment`** — IOS-XR port names
  have **4 segments** (rack/slot/module/port) while the
  cross-vendor `PortIdentity` supports 3 (stack/module/port).  The
  **rack** is kept for the same-vendor round-trip only and is not
  carried cross-vendor (it is `0` on every non-clustered system).
  Slot, module and port are carried onto IOS-XE, NX-OS and Junos
  (`Gi0/0/0/1` → `GigabitEthernet0/0/1`, `Ethernet0/0/1`,
  `ge-0/0/1`).  Onto every other target ports of two cards can come
  out as one name (`Gi0/0/0/1` and `Gi0/1/0/1` are both `eth1` on
  VyOS), and a target that counts
  ports from 1 (EOS, AOS-CX, OS10, AOS-S, FortiOS, RouterOS) writes
  port 0 and port 1 of a card as one port as well (`Ethernet1` on
  EOS).  Such a job is `partial` and lists the ports in
  `fused_ports`.  A sub-interface is on its port whether or not the
  config has a line for the port: a unit of port 1 beside an address
  on port 0 is two ports on one name too.  Verify port mappings via
  the rename modal.
  ⚠️ Up to and including v0.7.7 a unit of a port the config has no
  line for was not counted as on its port: onto a target that counts
  ports from 1 it came out as a unit of port 0's port — port 1's
  VLAN on port 0 — in a job that said `completed`, and with both
  devices declared the unit was given that name and held the job as
  a name of no inventory.
  ⚠️ Releases up to and including v0.7.6 parked the *port* instead:
  every port on a card translated to the **same** cross-vendor name
  (`Gi0/0/0/0`, `/5` and `/17` all became `ge-0/0/0`).  This page
  described that as the segment "dropping to 0", which understated a
  many-to-one collapse.  Re-check any IOS-XR-sourced translation made
  on those releases.
- **`/interfaces/interface/config/type`** — interface type is
  inferred from the name's prefix alone (GigabitEthernet →
  ethernetCsmacd, Bundle-Ether → ieee8023adLag, tunnel-ip → tunnel,
  etc.): a sub-interface has its port's type, and a name whose prefix
  the codec does not list (`BVI`, `nve`) is `other`.
- **`/vlans/vlan/{id,name,description,tagged-ports,untagged-ports}`**
  — IOS-XR has no VLAN database: a VLAN is written only as the
  `encapsulation dot1q` tag of a sub-interface that carries it.  A
  VLAN no sub-interface carries is not written, and no VLAN's name,
  description or port lists are.
- **`/vlans/vlan/ipv4/address/*`** — IOS XR has no VLAN interface:
  it routes a VLAN on a `BVI`, in a bridge domain with the VLAN's
  ports, and the codec makes neither.  An address the tree keeps on a
  VLAN (a Junos `irb` unit, a `Vlan<N>` of IOS-XE or EOS, whose name
  has no IOS XR form) is on no interface of the output: a
  `! review:` line gives it with its VLAN, and the job is `partial`.
  Make the gateway again on a BVI by hand.  A VLAN's record holds no
  IPv6 address and no VRF, and nothing of a Junos unit that states
  more than an address: such an interface has a comment line of its
  own at the end of the output, with all its addresses, its VLAN and
  its VRF.  Under a VLAN map it gives both numbers (`VLAN 40 (20 in
  the source)`).  ⚠️ Up to 0.8.2 there was no line of either kind, and
  from Junos the job could stay `completed`.
- **`/interfaces/interface/{dhcp-client,dhcp-client-v6}`** — a DHCP
  client (`ipv4 address dhcp`, `ipv6 address dhcp`) is read on every
  interface and written on a management port and on a `BVI`: Cisco's
  guide for the NCS 540 (IOS XR 26.1.x) says "DHCPv4 or DHCPv6 client can
  be enabled only on management and BVI interfaces."  It does not say
  since which release, and its guide for IOS XR 4.3 (XR 12000) names
  management interfaces alone: if your release refuses the line on a
  `BVI`, set the address by hand.  Any other interface is written without
  its client, and a row of the job names it; so is an IPv6 address made
  from a router's advertisements, which has no form here.  The first
  guide has "Either DHCPv4, DHCPv6, static IPv4, or static IPv6" on an
  interface, and the one for the NCS 1020 (24.3) shows both clients on
  one port.  So the first is taken for each family by itself, and not for
  a link-local address, of which neither says anything: beside a static
  address the client is left out under a `! review:` line ahead of the
  stanza that asks you to choose one.  Each of these holds
  the job `partial`.  ⚠️ Up to 0.9.0 no output had a client, the lines
  were not read, no row named the interface, and the job could say
  `completed`.

Every lossy path is severity `warn`: the job lists it, and the path
alone leaves the job `completed` (a comment line, or a port name left
unsettled, makes it `partial`).

## What we don't do

**Surfaces IOS-XR render drops** (declared `unsupported` so the loss
is visible, not silent):

- **L2 switchport** — IOS-XR has no Cisco-style access/trunk model
  (VLANs are dot1q sub-interfaces); switchport mode / access-VLAN /
  trunk allowed-list / native VLAN / voice-VLAN all drop on render
- **Management plane** — DHCP server pools, RADIUS servers
  (host + secret).  A `radius-server host`, a `tacacs-server host` or a
  group with a server of its own in a source makes the job `partial`: no
  output has the server, and it says who can log in.  (DNS / NTP / syslog servers now round-trip —
  promotion #13 — and so does the time zone.)
- **SNMPv3** — no SNMPv3 user is read or written, so neither is a
  host sent SNMPv3 notifications (a row of the parse; a comment line
  of the output)
- **First-hop redundancy** — no VRRP group is written, so neither are
  its virtual IPs, its tracked interfaces or its virtual MAC; nor is
  an IPv4 or IPv6 virtual gateway address, or the MAC that goes with
  one
- **A native sub-interface** (`/interfaces/interface/dot1q-native`)
  — which routed sub-interface takes its port's untagged frames
  (IOS-XE `encapsulation dot1Q N native`, Junos `native-vlan-id`) has
  no form here: the sub-interface is written for its tag alone
- **An anycast gateway MAC** (`/anycast-gateway-mac`) — IOS XR has no
  VARP or distributed-anycast-gateway grammar, so the chassis-wide MAC
  is not written
- **A MAC-VRF** (`/routing-instances/instance/instance-type`, lossy)
  — the codec writes a plain `vrf <name>`, so an EVPN MAC-VRF comes
  out as an L3 VRF

Which headers a LAG hashes on (`bundle load-balancing hash`, under `interface
Bundle-Ether`) the tree has no field for.
It is named in an `interface bundle load-balancing hash:` row of the job's Tier-3 list -- the LAGs,
never the value -- and the target hashes by its own default.  Up
to 0.8.2 the line was left out and nothing said it.

Deliberately deferred to [Tier
3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Routing protocols** — `router bgp` / `router ospf` / `router
  isis` / `mpls ldp` / `mpls traffic-eng` (surfaced on the
  `dropped_tier3_sections` banner; not auto-rendered)
- **Routing policy** — `route-policy` (the structured
  if/elseif/else/endif DSL), `prefix-set` / `community-set` /
  `as-path-set` set-form lists
- **EVPN / VXLAN** — IOS-XR EVPN runs under top-level `l2vpn` +
  `evpn` + `bridge group` stanzas, grammatically distant from the
  IOS-XE / Arista / NX-OS model; no canonical mapping in v1
- **ACLs / firewall / NAT** — `ipv4 access-list` / stateful firewall
  / `nat64` / `cgnat`.  An access list in use (`ipv4 access-group` on an
  interface, `access-class` on a line, a list for SSH or NTP) makes the
  job `partial`, onto every target, and a row says where.  Up to 0.9.0
  it did not

Every line in column 0 that no reader of the parser takes and no
Tier-3 pattern names is a row of the job's Tier-3 list: its command
word, and the word after it where that says which command it is
(`snmp-server traps`, `ssh server`, `line default`,
`telemetry model-driven`, `group`, `apply-group`,
`segment-routing`, `lldp`, `router hsrp`), never a value; one row a
kind, however many lines it has.  That includes the forms of a
command the parser reads only in one form or only once: a `vrf` line
with more than a name, a `logging` line that names no host address
(its row is the word alone, since IOS XR takes a host's name right
after it), a `domain` line other than `domain name` and `domain name-server`, a
second `hostname` or `domain name` line, and a second line of a local
user's name, in either form (the tree holds one of each).  A line
that begins with a word IOS XR configurations are not seen to begin
with is counted in one row that shows none of its text.  The lines
the router prints before the configuration (`Building
configuration...`, and the time the output was made) and a line
that ends a block (`end-policy`, `end-set`, `end-group`) are no row.
Until 2026-11-13 only the kinds a pattern named (routing protocols,
MPLS, route policies and their sets, access lists, classes,
policies, L2VPN, EVPN, multicast) had a row, and the rest were in no
output and no row, in jobs that said `completed`.  Not reached: an
indented line of a stanza the parser reads that the stanza's reader
does not take has no row; a banner's lines are text, with a row of
their own.

The readers of a hostname, a domain, a name server, a syslog host,
an NTP server and the release take their value from their own line.
Up to 2026-11-13 the white space between their words could be a line
break, so a `hostname` or `domain name` line with no value was read
with the next line's first word for the hostname or the domain, and
a `logging` line with none with the next line's address for a syslog
host.

If your migration involves these surfaces, plan to hand-translate
them or pair Netcanon with a complementary tool — see
[`../COMPARISON.md`](../COMPARISON.md).

## A tunnel's mode and two ends

A `tunnel-ip` interface's `tunnel mode gre ipv4`, `tunnel source
<interface>` or `tunnel source <IPv4 address>`, and `tunnel
destination <IPv4 address>` are read and written: the forms
[Batfish's IOS XR grammar](https://raw.githubusercontent.com/batfish/batfish/master/projects/batfish/src/main/antlr4/org/batfish/grammar/cisco_xr/CiscoXr_interface.g4) reads.  Another form of one
of those lines (another mode, `tunnel source dynamic`, an IPv6
address, a host name) is not read: a row of the job's Tier-3 list
names the statement and a few of the interfaces, counts them all, and
says the tunnel is translated without it.  As a target, a mode other
than GRE over IPv4, a source that is neither an interface nor an IPv4
address, and a destination that is not an IPv4 address are each a
`! interface <name> -- review: ...` comment line, written before the
`interface` line (a `!` inside the stanza would end it), and the job
is `partial`.  What IOS XR makes of a `tunnel-ip` with no mode line
is not established (no Cisco page found says), so a tunnel the tree
holds no kind for from another platform (a mode its parser does not
read) is such a line as well; between two IOS XR configs a tunnel
with no mode line is written back as it was, with nothing said.
⚠️ Up to 0.8.2 nothing said so.  The other `tunnel` lines (`tunnel key`, `tunnel
path-mtu-discovery`, `tunnel bandwidth`, a protection profile) are not
read.  Onto IOS-XE CLI and EOS, the two other codecs that write a
tunnel's ends, the mode and ends are carried.
⚠️ Up to 0.8.2 no tunnel mode, source or destination was read or
written: a tunnel came out with no mode and no ends, on IOS XR as
well, in a job that said `completed`.

## Real-world fixtures we've validated against

Provenance + per-fixture detail in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md).
Configs from **three independent sources** (two of them Apache-2.0;
the third's terms are in NOTICE.md):

- **`batfish/lab-validation`** (7 configs) — `cisco_xr_ios_vpnv4` PEs
  (`batfish_vpnv4_pe1/2/3.txt`), `iosxr_ebgp_basic` borders
  (`batfish_ebgp_border01/02.txt`), `iosxr_ibgp_rr_over_ospf` RR +
  client (`batfish_ibgp_rr.txt` / `batfish_ibgp_border01.txt`).  IP-
  based RDs (`10.254.1.1:65102`) harvested from `router bgp / vrf /
  rd`; dot1q `.35` sub-interface → synthesised VLAN.
- **`ios-xr/xrd-tools` `xr_compose_topos`** (3 configs) —
  `xrdtools_srv6_pe1.cfg` (SRv6 L3VPN PE), `xrdtools_sr_xrd1.cfg`
  (SR-MPLS), `xrdtools_isis_r1.cfg` (IS-IS IP-FRR).  These add the
  IS-IS / SR / SRv6 grammar the batfish trio lacks.
- **`ios-xr/design`** (1 config) — `iosxr_design_cst_pa3_xr752.cfg`,
  an IOS XR 7.5.2 Converged-SDN-Transport design config from Cisco's
  own GitHub organisation, which has no LICENSE file (see NOTICE.md).
  It adds deep 4-segment and `Bundle-Ether` names, `interface
  preconfigure` (a stanza for hardware that is absent), and the PIM,
  L2VPN, QoS and telemetry stanzas the other two lack.

Collectively the corpus exercises 4-segment ports, Bundle-Ether LAGs,
MgmtEth / Loopback, the top-level `vrf` stanza with RT import/export,
RD-from-BGP harvest, per-interface `vrf` membership, per-VRF + default
`router static`, and the `username` block.  The certification spans
three independent upstreams so it doesn't rest on one source's grammar
conventions.  Further grammar diversity (flex-algo, L2VPN
bridge-groups, ACL, QoS) is welcomed via
[`WANTED.md`](../../tests/fixtures/real/WANTED.md).

## A banner is text

The parser reads a banner as text, not as lines of the config: each
line of it is passed over by every reader of the parse (the Tier-3
rows, the check for a JSON or XML paste and the check for a text with
no indentation included), and nothing of it is translated.  Up to
0.7.7 every line of a banner was read as configuration: a body line
`username <name>` with ` group root-lr` under it was an account on 12
of the 13 public targets (with privilege 15 on nine), and a `vrf` line
a VRF, in jobs that said `completed`.  Detection still reads the text as it came.

- **What opens one**: a line in column 0, `banner` and its type --
  `exec`, `incoming`, `login`, `motd`, `prompt-timeout` or `slip-ppp`,
  the six of Cisco's `Cisco-IOS-XR-um-banner-cfg` model; Cisco's IOS XR
  command reference lists each in global configuration only -- or
  `aaa banner login`, whose value Cisco's AAA model describes in the
  same words.  Then white space and the delimiter.
- **The delimiter is the one character after the type.**  Unlike IOS,
  which prints every banner between two `^C`, IOS XR prints `banner
  <type>` and the text as it is stored, beginning with the delimiter
  that was typed: printed configs show `;`, `#`, `/`, `^`, `"`, `c` and
  `^C`.  Cisco calls it "a delimiting character" ("End with the
  character 'c'"), so `^C` is the delimiter `^` and a text that begins
  with `C`, as Batfish and scrapli_cfg read it.  Whether the router
  takes `^C` as one delimiter is not established.  The two readings end
  a banner on the same line unless a line holds a `^` without the `C`
  (or `c`) after it: read as one character the banner would end there
  and the lines after it be configuration, read as two it would run on.
  Such a line is refused (below); no printed config seen has one.  The
  delimiter is compared by its case.
- **Where the banner ends**: at the next occurrence of the delimiter,
  anywhere (Cisco: "terminating the message with the second occurrence
  of the delimiting character") -- on the line that opens it (`banner
  motd cc`, a banner with no text, is printed so), in the middle of a
  later line, or at its start or end (`<text>^C`, `<text>"`).  The
  whole of the line that ends it is the banner's: IOS XR prints what
  follows the delimiter there (spaces, or more text) as part of the
  stored text.  A line `!` or `end` inside it is its text.
- **A row for each kind of banner**: `banner motd (9 lines, from line
  4)` in the sections not translated.  It quotes nothing of the text
  and says how many lines the banners of that kind took -- see the
  limitation below.
- **Refused in words**, naming the line and quoting nothing (`parse
  failed: cisco_iosxr: line <n> ...`): a banner with no end before the
  end of the text (`opens a banner that runs to the end of this text`;
  read as it stands, nothing after it is configuration); a line in
  column 0 that names a banner IOS XR does not print (`banner` and a
  delimiter with no type, or `banner config-save`, as IOS has them; a
  type with no text after it; another `aaa banner`); a line of a
  banner printed with `^C` that holds a `^` and not the two (`holds a
  caret with no C after it`); the line that ends a banner which may
  have been printed with no end of its own, where text lies before it
  (`ends a banner that line <n> opens, and that banner may have been
  printed with no end of its own`; see the next item); and a line of a
  banner that ends in another character than a line feed -- a form
  feed, a vertical tab, a carriage return on its own (`is a line of a
  banner, or of another block of text, and ends in a character ...`).
- **Not handled**: the value of `crypto key generate rsa ... pubkey`,
  which Cisco's model calls "Generated keys in pem format" and whose
  printed form no source shows.  No other body of free text was found
  in Cisco's IOS XR configuration models or in printed configs.
- **A banner set through NETCONF can be printed with no end.**  Typed
  at the CLI, a banner's text begins and ends with its delimiter; set
  through the YANG model it is stored as it is sent, which need not
  (Cisco's own YDK sample sends its delimiters inside the text; the
  Ansible `iosxr_banner` module, over NETCONF, sends none), and IOS XR
  then prints it with its first character where a delimiter would be.
  Cisco's xrdocs.io shows two such prints: `banner login ! <text>` in
  `show running-config`, with no second `!`, and `banner login <text>`
  in `show configuration commit changes`.  Read as typed, such a text
  runs on to the next occurrence of its first character, and the lines
  between are taken for its text.  Two first characters say a banner
  may be one of these, and there the line that ends it is refused if
  text lies before that end (where only blank lines do, the two
  readings agree and the banner is read):
  - `!`, the comment mark, which IOS XR also prints alone on a line
    between stanzas, so the "end" can be one of those;
  - a letter or a digit with more of the line after it, as a text of
    words begins.  A delimiter typed at the CLI stands on its own:
    every letter-delimited banner of the public printouts found ends
    on the line that opens it (`banner motd cc`), and none of them
    opens a banner with `!`.

  The refusal costs a banner typed that way from the CLI as well: the
  text does not say which it is.  Give the banner an end on the router
  (set it again from the CLI with a delimiter such as `;`), or remove
  its lines from the text you paste.
- **A limitation: a text with no end that begins with another
  character.**  Its text runs on to the next occurrence of that
  character, and the lines between are taken for the banner's text:
  none of them is read (the safe side -- no line of a banner becomes
  an account), but configuration among them is not translated, in a
  job that says nothing else of it.  The banner's row counts its
  lines: a banner that took many more lines than you wrote ended later
  than you meant.

## Common gotchas

- **A tag statement is read whole.**  `encapsulation dot1q 20
  second-dot1q 30` is a sub-interface of two 802.1Q tags, and reaches
  IOS-XE, IOS XR, EOS, Junos, RouterOS, OPNsense and FortiOS with both.  An 802.1ad tag
  (`encapsulation dot1ad 20 dot1q 30`), `second-dot1q any` and a range
  of tags have no form in the tree: the sub-interface is left out,
  with a row of the Tier-3 banner (`... -- not one 802.1Q tag and at most one inner tag, so the
  sub-interface is not translated`).  The older form, `dot1q vlan 20`
  (`dot1q vlan 20 30` for two tags), is read the same way.
- **A word after an interface's address is named, not translated.**
  `ipv4 address` and `ipv6 address` with `route-tag <n>` or `algorithm
  <n>`.
  The address is translated; the word has no form in the tree, and a
  row of the sections not translated names it with its interfaces. Any
  other word can change what the address is, so an IPv6 address with
  one is left out, and its row holds the job `partial`. (Forms:
  Cisco's IP Addresses and Services Command Reference, for the 8000 and
  the NCS 5500, read as search excerpts and not on the page.) ⚠️ Up to
  0.9.0 an IPv6 address with such a word was in no output and no row,
  in jobs that could say `completed`. Translate such a config again.
- **A port that borrows its address is named, not translated.** `ipv4
  unnumbered <type> <number>`: the port uses the address of the
  interface it names. The tree has no form for that and no output has
  the statement, so the port is in the output without that address. A
  row of the sections not translated names the port and the interface
  it borrows from, and the job is `partial`: write the target's own
  form, or an address, by hand. (Form: Cisco's IP Addresses and
  Services Command Reference for the NCS 5500, read as a search
  excerpt and not on the page; no page was found for an IPv6 form, and
  such a line has the row too.) ⚠️ Up to 0.8.2 nothing said it, in
  jobs that said `completed`.
- **An address the device makes itself is named, not translated.**
  `ipv6 address <prefix> eui-64`: the config states a prefix, and the
  device makes the last 64 bits from its own hardware address, so no
  config has the address and another device would make another one. It
  is in no output. A row of the sections not translated names the
  interface and the prefix, and the job is `partial`: write an address
  on the target by hand. An ordinary address beside it is translated.
  (Form: Cisco's IP Addresses and Services Command Reference for the
  8000, read as a search excerpt and not on the page.) ⚠️ Up to 0.9.0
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
  that holds the job too: set that route by hand.  ⚠️ Up to 0.9.0 none of
  the three was read, and nothing said so.
- **A host's active-backup bond has no form on IOS XR.**  A RouterOS
  `active-backup`, `balance-tlb` or `balance-alb` bond, a VyOS
  `active-backup`, `transmit-load-balance` or `adaptive-load-balance`
  bond, an OPNsense `failover` LAGG and a FortiOS redundant interface
  need no aggregate on the ports they face.
  IOS XR has no such bond: the LAG is written as a static
  bundle (`bundle id <N> mode on`), and the job carries a warning; the
  output has no review line for it.  Configure the ports it faces as a
  static aggregate too, or re-design the bond.
- **An `l2transport` interface is in the output as a routed one, and
  the job is `partial`.**  A port or a sub-interface with `l2transport`,
  behind its name or on a line of its own, is an attachment circuit: the
  router forwards its frames, in a bridge domain or a pseudowire of
  `l2vpn`, and does not route them.  The tree has no place for that, so
  what is written is the interface its other lines state, which routes.
  A row counts such interfaces, names the first three, and says how many
  are shut.  Take each out of the output, or build the service on it by
  hand.  The `l2vpn` stanza has a row of its own.  ⚠️ Up to 0.9.0 nothing
  said so, and the job could say `completed`.
- **An encapsulation that is no 802.1Q tag is left out.**
  `encapsulation untagged` maps "untagged frames on an interface", and
  `encapsulation default` "any tagged or untagged traffic that has not
  been matched by another subinterface" (Cisco).  The tree has no form
  for either, so a sub-interface that states one -- an `l2transport`
  attachment circuit, as a rule -- is left out with the same row.  ⚠️
  Up to 0.7.7 it was written as a sub-interface of no tag on every
  target, and VyOS took its number for the tag.
- **A sub-interface that states no tag is left out.**  "An 802.1Q VLAN
  subinterface must have a configured VLAN ID to send and receive
  traffic; without a VLAN ID, the subinterface remains in the down
  state" (Cisco, `dot1q vlan`).  A sub-interface of a port, a
  management port or a `Bundle-Ether` with no `encapsulation` line is
  not translated, and its row begins `untagged:`, a statement the
  router held and did not run.  One of a serial line is read as
  before.  ⚠️ Up to 0.7.7 such a sub-interface was
  written with no tag on every target, and `dot1q vlan` was read as no
  tag.  One whose stanza is opened again has the tag either stanza
  states: up to 0.9.0 a stanza with no tag line was left out, a
  `shutdown` in it included.
- **An interface's `mtu` counts the Ethernet header.**  Cisco: the
  L2 MTU "includes 14 bytes for an Ethernet interface", and 4 bytes
  more for each tag of a sub-interface.  The tree's MTU is the
  payload, so `mtu 9014` is `mtu 9000` on IOS-XE, NX-OS, EOS and
  AOS-CX, and their `mtu 9000` is written `mtu 9014` here (`mtu 9018`
  on a sub-interface with a tag).  A port, a management port, a
  `Bundle-Ether` and their sub-interfaces are converted; a loopback,
  a tunnel and a `BVI` are copied as they stand.  A Q-in-Q
  sub-interface's `second-dot1q` is a tag like its `dot1q`.
  ⚠️ Up to 0.7.7 the number was copied as it stood: IOS XR `mtu
  1514`, its default, was an IP MTU 14 bytes too large on the
  target, and IOS-XE `mtu 9000` an IP MTU of 8986 here.  Check MTUs
  migrated then.  The vendors' sentences are in the
  [vendor reference](../vendor-references/cisco_iosxe_cli_to_juniper_junos/mtu.md).
- **`ipv4 mtu` is the IP MTU, a field of its own.**  It is read and
  written as `ipv4 mtu`, and where it is the payload the `mtu` line
  says it (Cisco: "IP MTU value in the hardware is Ethernet
  MTU-14B").  ⚠️ Up to 0.7.7 `ipv4 mtu` was not read.
- **`ipv6 mtu` is the IPv6 MTU, a field of its own**, read and
  written as `ipv6 mtu`; where none is stated, "the interface
  derives the MTU from the Layer 2 MTU" (Cisco).  ⚠️ Up to 0.8.2 it
  was not read.
- **Paste the config as the router prints it, with its
  indentation.**  IOS XR places each line of a configuration by its
  indentation when it loads a file: a line at the left margin is a
  line of the top level.  No Cisco manual says this in a sentence:
  Cisco's CLI model has an "indentation tracking" feature (`service
  cli indentation`, on unless disabled), and a Cisco engineer's router
  output (IOS XR 7.1.1) shows a file with no indentation loading with
  its VRFs' address-families moved to the top level and only the lines
  that then failed reported.  What the router does with such text
  typed or pasted at its prompt is not established.  A text with no
  indentation at all, the lines of a stanza this parser reads at the
  left margin, is refused (an indented comment or a bare `!` is no indentation, nor
  is a no-break space in front of a line, which the `ntp` reader
  takes for the margin; `exit`, like `!` and `end`, is no line of a
  stanza's body): the job is `failed`,
  its error `parse failed: cisco_iosxr: this text has no
  indentation. ...`, naming the first line that opens a stanza with
  the line after it at the margin.  Neither the router nor Netcanon
  can tell where such a stanza ends -- the `!` lines say how many
  submodes close, not which line opened one -- so nothing is read
  rather than records made of the wrong lines.  A text in which only
  some lines lost their indentation is read by its indentation, as
  the router reads it: a line at the margin is a line of the top
  level.  ⚠️ Up to 0.7.7 a text with no indentation was read: it gave
  interfaces and VRFs made of lines nested under routing protocols,
  MPLS and config groups (interfaces called `all` or
  `'Bundle-Ether.*'` among them), with no address and no route, and
  local users with no secret, in jobs that said `completed`.  A
  translation made from such a text then holds interfaces and VRFs
  the router does not have, and none of its addresses: make it again
  from `show running-config`.  So was, up to 0.7.7, a text whose only
  indented lines were a submode's bare `!`.
- **A whole `show running-config formal` config is refused, not
  read.**  A formal text is recognised by its `interface` lines: a
  line in column 0 that states an interface's setting on the
  `interface` line (`interface <name> description ...`, `... ipv4
  address ...`, `interface <name> l2transport encapsulation ...`) is
  the form `show running-config formal` prints, by the shape Cisco
  shows it printing for class and policy maps.  It is refused with its
  line number (the error begins `parse failed: cisco_iosxr: line <n>
  states an interface's setting`): paste `show running-config`
  without `formal`.  A one-line command typed
  into a printed config is refused the same way; write the setting on
  a line of its own under the interface.  A formal excerpt holds no
  such `interface` line (`show running-config formal router static`,
  or formal output filtered by `| include`), and is refused by the
  lines of the other stanzas the parser reads: a setting on the line
  of a `vrf <name>`, `router static`, `router bgp <number>` (its
  `vrf`) or `username <name>` (its `group`), the error naming the
  stanza; or a line that opens a stanza and is then written again
  with a setting after it, as the formal form prints each stanza.
  `ntp server <address>` on one line is read, as the `ntp` block's
  `server` line is: IOS-XE, NX-OS, EOS, AOS-CX, AOS-S and OS10 print
  that line in column 0, and refusing it would refuse their configs.
  ⚠️ Up to 0.7.7 each such `interface` line was a second record of
  the interface, with its setting lost; and up to 0.8.2 a formal
  excerpt was read as almost nothing, in a job that could say
  `completed`.  Translate a config made of such lines again from
  `show running-config`.
- **A submode inside an interface does not end it.**  `ptp`, `lldp`
  and the like are closed by a `!` one level in; the interface's own
  lines after it are read, and a line indented under the submode is
  the submode's, not the interface's.  A line indented deeper than the
  interface's first line is read as nested, as the router reads it,
  and is not the interface's own: an `ipv4 address` indented one
  space too far is not translated.  ⚠️ Up to 0.7.7 the interface
  ended at the submode's `!`, and every line after it was lost: an
  address after a `ptp` block was not translated.  If you translated
  an IOS XR config whose interfaces hold a submode before their own
  lines with 0.7.7 or earlier, translate it again: its addresses, MTU,
  VRF and `shutdown` after the submode were not carried.
- **An interface opened in more than one stanza is one interface.**
  Its lines are applied in the order they stand, and the output has one
  stanza.  Up to 0.9.0 the output had it twice, and VyOS, FortiOS and
  AOS-S kept the first and lost what the second states.  A `no
  interface` or `default interface` after the stanza, a short form of
  the name beside the long one, and a second VRF each have a row and make
  the job `partial` ([`../CAPABILITIES.md`](../CAPABILITIES.md) § "Cross-paradigm
  exceptions").
- **Up or shut.**  An interface is shut by `shutdown` and up without
  it.  Where its stanza is opened more than once the word stated last
  holds, `no shutdown` included, which a router does not print.  ⚠️ Up
  to 0.9.0 `no shutdown` was not read, and a second stanza without
  `shutdown` was read as up.
- **4-segment port names.**  `GigabitEthernet0/0/0/3` is
  rack/slot/instance/port.  Same-vendor round-trip preserves all four;
  onto another vendor the rack is dropped, and the slot, instance and
  port are carried where the target's name has places for them (see
  `4th-port-segment` under [lossy](#lossy-paths) for the targets where
  ports of two cards share a name) — confirm via the rename modal.
- **The RD lives in `router bgp`, not `vrf`.**  IOS-XR keeps the VRF
  route-distinguisher under `router bgp <asn> / vrf <name> / rd <rd>`.
  The codec harvests it from there and re-emits a minimal RD-carrier
  `router bgp` block on render.
- **VLANs are sub-interfaces.**  There is no VLAN database — a tagged
  VLAN appears as `encapsulation dot1q <vid>` on a sub-interface and
  is synthesised into the canonical VLAN id-list (no port membership).
  Onto AOS-S, which writes a sub-interface as the VLAN of its tag, the
  VLAN of a sub-interface it leaves out is not written either.
- **SP routing is Tier-3.**  BGP / OSPF / IS-IS / MPLS / route-policy
  are surfaced on the migrate banner but never auto-rendered — every
  fixture's routing stanzas show up there.
- **`interface preconfigure <name>` is not translated.**  IOS XR
  holds such a stanza for an interface it does not have until the
  line card is put in, and applies it then.  It makes no interface
  here — neither one called `preconfigure` nor the port it names —
  nothing in it is read, and the migrate banner lists it as a
  statement the source held and did not run (`preconfigure:
  interface <name> (held for an interface the source does not
  have; not translated)`).  Such a row is not counted with the
  sections, the rows are bounded, and a text that is nothing but
  such stanzas is `partial`: nothing of it was translated.  A job
  from IOS XR to IOS XR does not write the stanza back.  ⚠️ Up to
  0.7.7 it was an interface called `preconfigure` in every target's
  output: look for one in a config translated then.
- **A type and its number written apart** (`interface Bundle-Ether
  10`, `interface Loopback 0`) are one name, as the router reads
  them.  ⚠️ Up to 0.7.7 the name was the first word alone, and two
  such stanzas were one interface.  So is one in the place of a
  route's next hop (`10.5.0.0/16 Bundle-Ether 10 198.51.100.10` is a
  route out `Bundle-Ether10`); an address after the type word is the
  route's gateway, not the type's number.  ⚠️ Up to 0.7.7 such a
  route went out an interface called `Bundle-Ether` at distance 10,
  in every target's output, and from IOS XR to IOS XR with no
  warning.  A route whose next hop is in another VRF (`<prefix> vrf
  <name> <next hop>`) is not translated: the tree has no form for
  it, and one `router static: <n> route(s) whose next hop is in
  another VRF ...` row on the migrate banner counts such routes, and
  the job is `partial` (up to 0.7.7 it was a route out an interface called `vrf`).  A
  header that begins `interface range` or `interface breakout`
  names no one interface: it is not translated, and is listed on the
  migrate banner as a section (up to 0.7.7 it was an interface
  called `range` or `breakout`).  So is a range or a list where a name
  goes (`interface GigabitEthernet0/0/0/1 - 2`, `interface
  Bundle-Ether1-2`; up to 0.9.0 it was the first of them).  A range or
  a list with lines under it holds the job `partial`, and its row gives
  their number: configure those ports on the target by hand.
- **The distance of a static route is the number with no word before
  it.**  `track`, `tunnel-id`, `vrflabel`, `metric`, `description` and
  `tag` each take the value after them (Cisco, IOS XR static routing
  commands; `metric` is in no form of that page and is read as a word
  with a value).  Of these `track`, `tunnel-id`, `vrflabel` and `metric`
  are not carried: a row for each says how many routes state it and
  what the output does without it, and the job is `partial`.  It is
  `partial` too for a word that is not known and for a route line that
  is not read.  ⚠️ Up to 0.9.0 the number after `metric`, `vrflabel` or
  `tunnel-id` was the route's distance and the word could be its
  interface, in jobs that could say `completed`.  A mask in four parts
  is read as a length; whether a router prints one is not established.
- **An interface's VRF is ahead of its addresses.**  A config can state
  the addresses in one stanza of an interface and the VRF in a later one;
  `vrf <name>` is in the first stanza, the order of Cisco's steps.  The
  router refuses a change of VRF while an address is there; whether the
  order counts within one commit is not established.  Up to 0.9.0 the
  line stood where the source had it.
  Where interfaces that a port map gives one name are in two VRFs, no
  line is written, a review line asks you to choose one, and the job is
  `partial`.
- **An NTP or syslog server of a VRF other than `default` is left
  out.**  `server vrf <name> <address>` in the `ntp` block (or `ntp
  server vrf <name> <address>` on one line) and
  `logging <address> vrf <name>` reach the server in that VRF; `vrf
  default` is the global table, and such a server is read as
  before.  The tree has no form for a server's VRF: such a server is
  not translated, and one `ntp: <n> server(s) reached in a VRF other
  than the global table ...` or `logging: ...` row on the migrate
  banner counts them.  Add each on the target in its VRF.  A name
  server of a VRF (`domain vrf <name> name-server`) is not read, and
  is a row of its own.  ⚠️ Up to 0.7.7 the VRF was read past, and
  a management VRF's server was written in the global table on
  every target.
- **Declaring an IOS XR router as the source or target device.**  The
  Cisco NCS 540 (N540-24Z8Q2C-SYS, N540-28Z4C-SYS, N540-12Z20G-SYS,
  N540X-12Z16G-SYS, N540X-16Z4G8Q2C and N540X-16Z8Q2C-D), the NCS 540
  small density routers (N540X-6Z18G-SYS, N540X-4Z14G2Q and
  N540X-6Z6G-SYS), the NCS 540 large density N540-24Q2C2DD-SYS, the
  NCS 5501-SE and NCS 55A1-36H, and the Cisco 8201 (8201-SYS) are
  model families with one mode, `standalone`: a router on its own,
  rack 0, slot 0.  A port is `<Type>0/0/<module>/<port>`, counting
  from 0, and is named at its top speed.  The type follows the optic,
  so a port that holds a slower optic (`GigabitEthernet0/0/0/0` in an
  SFP+ port) and a lane of a port broken out come back as
  off-inventory.  The management port is `MgmtEth0/RP0/CPU0/0`.  A
  running-config names no model, so the router is not read from the
  config: choose it by hand.  A panel that Cisco numbers without
  giving each port's interface type, or whose numbering comes from
  Cisco's published design configurations, which state no model, is
  graded `inferred`, and its caveat says why.  Not described, each
  for a reason its family's file gives: the N540X-8Z16G-SYS, the
  N540-24Q8L2DD-SYS, the NCS-5501, NCS-5502, NCS-5502-SE,
  NCS-55A1-24H, NCS-55A1-48Q6H and NCS-55A1-24Q6H-S, the NCS-55A2-MOD
  routers, the 8201-32FH, 8201-24H8FH, 8202, 8202-32FH-M and
  8212-48FH-M, and the 8100, 8010 and 8700 series.  No family
  describes a modular chassis or its line cards.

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
