# MikroTik RouterOS — What works for me?

If you operate MikroTik RouterOS devices and want to know what
Netcanon does for you, this is the page.

## TL;DR

- **`mikrotik_routeros`** — RouterOS `/path` slash-prefixed CLI
  export (`/export verbose` output) parse + render.
  **Certification: certified.**  Bidirectional.

The codec covers RouterOS 6.48.x and 7.18+ across home-router (RB952),
provisioning-script, and CRS310 + Proxmox-cluster fixtures.

It reads the usual export (a menu's path on a line of its own, its
commands under it), `export terse` (each command written with its
menu's path) and a path written with `/` between its words
(`/ip/address/add ...`), and any mix of them: a command written with
its path is read in that menu, and the lines after it stay in the
menu above, as the router takes them ("execute commands from other
menu levels without changing the current level", MikroTik, "Command
Line Interface").  ⚠️ Up to 0.8.2 such a line was read as a line of
the menu above it, or not at all before the first menu: a terse
export's hostname and users were in no output.

## What translates well

[Tier 1](../CAPABILITIES.md#tier-1--auto-translatable-cross-vendor-stable):

- `hostname` (`/system identity`)
- Interfaces — physical (`ether<N>`, `sfp<N>`, `combo<N>`,
  `sfp-sfpplus<N>`, `sfp28-<N>`, `qsfp28-<N>-<lane>`), bridge
  (`/interface bridge`), VLAN (`/interface vlan` named e.g.
  `gn-mgmt`, with its `mtu`; ⚠️ not written or read up to 0.7.7);
  IPv4 (`/ip address`), IPv6 (`/ipv6 address`).  An address of
  `disabled=yes` is held by the router and answers on nothing: it is
  left out, and a row says so (`disabled: ip address <prefix>`,
  `ipv6 address` for IPv6).  ⚠️ Up to 0.8.2 the flag was not read,
  and such an address came out live on every target.  An interface is
  shut where the last line of the text shuts it: `disable ether5`, `set
  wan disabled=yes` or `[ find name=wan ]`, in its own menu or in
  `/interface`, by its name or its factory name, and one that is
  removed is written shut.  A line that may shut
  one and does not say which (a number, another search, a script)
  shuts nothing, and a row says how many there are: check the ports
  before you connect them.  Up to 0.8.2 all of these were passed over.
  RouterOS has one
  MTU: another vendor's IP MTU of its own is written as `mtu` where
  no other MTU is stated, and is lost where one is (the job's
  report says so).  A sub-interface of another vendor (IOS-XE
  `GigabitEthernet1/0/2.10` with `encapsulation dot1Q 10`, Junos
  `unit 10 vlan-id 10`) is a VLAN interface on its port: `/interface
  vlan add interface=ether2 name=ether2.10 vlan-id=10`, and is read
  back as a sub-interface of the port.  A sub-interface you name
  with no port in it (`wan10`) rides on the parent chosen for every
  VLAN, under a `# review:` line: move it to its port.  A
  sub-interface of two tags (IOS-XE `second-dot1q`, EOS `inner`,
  Junos `vlan-tags`) is a VLAN interface on the VLAN interface of
  its port with its outer tag -- "In RouterOS, Q-in-Q can be
  configured by adding one VLAN interface over another" (MikroTik,
  "VLAN") -- and where the source has none for that tag, one is
  made, `<port>.<outer>` (`<port>.<outer>-2` where another interface
  already has that name), under a comment that says so.  ⚠️ Up to
  0.7.7 such a sub-interface got no line, and its address named an
  interface the output did not define.  A VLAN interface read FROM
  RouterOS is a sub-interface where it rides on a port (a port an
  `/interface ethernet` line names, or one whose name says it is a
  port) or on a bond: onto another vendor it goes where its port
  goes, named by its tag whatever you named it (`gn-mgmt` on
  `ether3`, VLAN 11, is EOS `Ethernet3.11`).  One on a bridge is a
  VLAN interface onto another vendor, on no parent (only FortiOS and
  OPNsense write one): the bridge's ports and VLAN table are not
  read, so no port of the output carries its VLAN, and the job says
  so for each bridge and is `partial`.  ⚠️ Up to 0.8.2 the job
  named only the bridge, as a name it could not translate.  A VLAN
  interface on
  such a sub-interface is a second tag: a sub-interface of the port
  with two 802.1Q tags, which reaches IOS-XE, IOS XR, EOS, Junos,
  OPNsense and FortiOS named by its inner tag.  ⚠️ Up to 0.7.7 it was read as a VLAN
  interface of one tag, its inner tag, in jobs that said nothing.
  One that says `use-service-tag=yes` on a port, a bond or a VLAN
  interface is an 802.1ad tag, and one on a VLAN interface that is
  not one 802.1Q tag on a port (a bridge's VLAN interface, a third
  tag) has no form in the tree: each is left out, with its
  addresses, and a row of the Tier-3 banner names it (a route or a
  DHCP server that names it keeps the name, which is then defined by
  nothing in the output).  On a
  bridge it is a VLAN interface and a VLAN.  A VLAN interface whose
  `vlan-id=` is no VLAN id (0, 4095, or nothing after the `=`) is
  left out the same way, with a VLAN interface on it: ⚠️ up to 0.7.7
  such a `vlan-id=` refused the whole config.  One that states no
  `vlan-id=` at all is VLAN 1, MikroTik's default ("vlan-id (integer:
  1..4094; Default: 1)", "VLAN"), which an export leaves out: ⚠️ up
  to 0.7.7 such a line was passed over, and its addresses were
  written on a name the output defined nowhere.  AOS-S, OS10 and
  IOS-XE NETCONF have no form for a sub-interface's tag, and a job
  onto them is `partial` for it (AOS-S writes it as the VLAN, tagged
  on the port, and a warning says so); AOS-CX writes `encapsulation
  dot1q <tag>` on the sub-interface.  ⚠️ Up to 0.7.7 every one was a VLAN interface
  and a VLAN, which no port carried on the target.  Another
  platform's VLAN (`vlan 10` with tagged ports) is an `/interface
  vlan` too: on the one port or bond with an address or a trunk,
  where the config has exactly one, and otherwise on a bridge
  (`bridge1` where the config has none).  It is read back as a VLAN
  only on a bridge: on a port or a bond it is a
  sub-interface of it, its tag the VLAN's id, with no VLAN record
  (`/vlans/vlan/id` is lossy).
- Tunnels — `/interface gre`, `/interface eoip`, `/interface ipip`:
  name, comment and `mtu`.  The endpoints are not translated: they
  come out as `remote-address=0.0.0.0`, for you to fill in.
  ⚠️ Up to 0.7.7 a tunnel's MTU was not written or read.
- VLANs — as `/interface vlan` (above).  A bridge's ports and its
  VLAN table (`/interface bridge port`, `/interface bridge vlan`) are
  neither read nor written: each is a row of the Tier-3 banner
  ([What we don't do](#what-we-dont-do)).  ⚠️ Up to 0.8.2 this page
  said they were translated, and no row said they were not.
- Static routes (`/ip route`, `/ipv6 route`) of the main table, in
  force (the others: [Lossy paths](#lossy-paths)).  ⚠️ Up to 0.7.7
  no `/ipv6 route` was read, and an IPv6 route of another vendor
  was written into `/ip route`.
- LAGs (`/interface bonding`)
- DNS and NTP servers (`/ip dns`; `/system ntp client` and `/system
  ntp client servers`) of the main table (the others: [Lossy
  paths](#lossy-paths)).  ⚠️ Up to 0.7.7 DNS servers were read from
  and written to `/system dns`, which RouterOS does not have: no DNS
  server of an export was read, and an output's were under a menu the
  device does not have.
- The time zone (`/system clock` `time-zone-name=`), a name of the tz
  database, written beside `time-zone-autodetect=no` so that the
  router keeps it: with detection on, a zone found from the router's
  public address replaces one set by hand after the next startup.
  `manual` is not read, nor is the detection itself; a row says each

[Tier 2](../CAPABILITIES.md#tier-2--translatable-with-caveats):

- SNMP — `/snmp community` (RouterOS keeps v1/v2c communities and
  v3 users in one menu — community + auth-protocol + auth-password +
  encryption-protocol + encryption-password).  A record's `security`
  says which it is: `none`, the default, is a community, and
  `authorized` (authNoPriv) or `private` (authPriv) a v3 user, which
  answers no v1 or v2c request
  ([MikroTik, SNMP community](https://manual.mikrotik.com/docs/cli-reference/snmp/community/)).
  A v3 user with `disabled=yes` is not in force: it is not read, and
  a row counts it (up to 0.8.2 it was read as a user in force).
  Nor is one whose `addresses` name some hosts, or that has
  `read-access=no`.  The service is off until `/snmp set enabled=yes`,
  and an export prints no setting at its default
  ([MikroTik, SNMP](https://manual.mikrotik.com/docs/cli-reference/snmp/)):
  **a text without that line counts as one of a router that answers no
  one**, and no community, user or trap host is read.  A row says so
  first; if you pasted the communities alone and SNMP is on, add the
  line to the text and translate it again.  With a `vrf` other than
  `main` they are left out too, for the tree holds none.  Up to 0.8.2
  each of these was written as in force, for every host.
  The last line that states `enabled` or `vrf` stands, its key cut short
  or not (`set enab=no`).  A later line in a form that is not read
  (`Set enabled=no`, a script) that may switch SNMP off or to another
  VRF counts as switching it off, and a row says so; if SNMP is on, end
  the text with `/snmp set enabled=yes vrf=main`.
  A record is what the last line of the text leaves of it, as an account
  is (`/user`, below).  Number 0 is the built-in record, which the router
  lists first; a line that may limit a record by another number, or in a
  form that is not read, leaves out every community and user added
  before it, and a row says so.  A new name is such a limit, for the old
  one is given up.  Up to 0.8.2 a line that gives no `name=` was passed
  over, and what it limited was answered to every host.
  The built-in community is `public`, and an export of a router that
  never renamed it need not print it: where SNMP is on and no line
  gives its name, it is not read and no output lets it in, and a row
  says that the source answers it, with its access and whether
  `addresses` limits it (up to 0.8.2 nothing said so).  If tools poll
  the router by that name, give the new device a community of your own
  for them.
  As a target, an output whose tree has no community switches the
  built-in one off (`set [ find default=yes ] disabled=yes`): it is
  named `public`, is read-only and answers every address.  Up to 0.8.2
  the output left it on.  RouterOS sends v1 and v2c traps as that record
  where no other is named, and no page read says whether it does so once
  the record is switched off: an output with such trap hosts says to
  check it, and the job is `partial`.
  Up to 0.8.2 a record that printed an `authentication-protocol` was
  read as a v3 user — and an export that prints every property
  prints the default record's protocols, so its community was a v3
  user with no key, in no target's output; as a target, a v3 user
  was written with no `security`, which made it a community anyone
  could use by its name.  A v3 user is written with its level now;
  one with no authentication has no v3-only form, and is written
  with no level (so `security=none`, the default) under a `review:`
  line that says so, which the job's warnings say too, and the job is
  `partial` (up to 0.8.2 the line was in the output alone, in a job
  that said `completed`).  A v3 user is a `/snmp community` entry with
  no group and no view.  MikroTik's SNMP page says
  "All SNMP data will be available to communities configured", and an
  entry writes where it says `write-access=yes` (no by default; the
  same page says write support covers only some OIDs)
  ([MikroTik, SNMP](https://help.mikrotik.com/docs/spaces/ROS/pages/8978519/SNMP)).
  So a user whose group reads every object on the source is written as
  the entry is by default, and one whose group reads and writes it
  with `write-access=yes`.  A user whose grant the tree does not state
  (an entry with no read view, a platform with no groups), or whose
  group grants it no access (a group the source does not declare, or
  no entry at the user's level), is written under a `review:` line, and
  the job is `partial`: RouterOS would let it read every object.  Between
  two RouterOS configs no line is written, and an entry's own
  `write-access` is not kept there yet (the parser reads no grant).
  Up to 0.8.2 every user was written with RouterOS's default access,
  whatever its group granted.
  A v3 user whose key the source stored localised to its own SNMP
  engine (a Junos `authentication-key`, for one) is not written: it
  is a `# snmpv3 user <name> -- review:` line, a warning says so, and
  the job is `partial`.  Create the user on the router and key it
  there.
  A v3 user's protocols are written as the router names them —
  `MD5`, `SHA1`, `SHA256`, `SHA384`, `SHA512`; `DES`, `AES`
  (AES-128), `AES256` — and the `aes-…-cfb` names an earlier release
  may print are read as well.  RouterOS has no SHA-224, AES-192 or
  3DES, and a user of one is a `review:` line in place of the user,
  and the job is `partial`.  Up to 0.8.2 `sha224` was written
  `SHA256`, `sha384` `SHA512` and `3des` `DES`: a user keyed with
  another hash, which authenticates no manager, or encrypted with a
  weaker cipher.  MD5 and SHA-1 give a key shorter than AES-256
  takes, and the two methods of extending it in use (Cisco's and the
  AES draft's) do not decrypt each other's users; no MikroTik page
  found says which RouterOS uses, so a user from another platform
  with such a pair is written under a `#` comment line that asks for
  a check on the device, and the job is not held.
  Every v1/v2c community is read, `write-access=yes` as
  read-write.  A community answers only the addresses its
  `addresses` allows (a request from any other gets no reply), and
  one IPv4 address or network there is read as the network the
  community is answered from (`clients`), and written back as
  `addresses=<network>`.  So a FortiOS, VyOS or Junos community that
  lists one IPv4 network arrives restricted to it, and a RouterOS one
  restricted to one network reaches FortiOS as a `query` entry, VyOS
  as a `network` and Junos as a `clients` entry closed by `default
  restrict`; every other target has no form for the list,
  and leaves such a community out and says so (the job is
  `partial`).  RouterOS states one network a community answers, and
  no form for several, or for none, is established, nor is one the
  parser reads back for an IPv6 network: as a target it leaves out a
  community the source answers from several networks, from an IPv6
  one or from no host, and says so.  Up
  to 0.8.2 a community with any `addresses` narrower than every host
  was left out.  One with several networks or an IPv6 one in
  `addresses`, `read-access=no` or a `security` level the parser
  does not know is still left out, with a row, and so is one with
  `disabled=yes`, which is not in force.  The
  `trap-target` hosts are read with the community `trap-community`
  names.  Under `trap-version=3` the hosts are sent SNMPv3
  notifications as the v3 user that record is ("the authentication
  and encryption of the `trap-community`", in MikroTik's words), and
  each is read as a host sent as that user at its level, where the
  record is a v3 user (`security=authorized` or `private`); where it
  is not, a row counts them.  `trap-community` is `public` where no
  line states it.  (Up to 0.8.2 they were a row, and before that
  they were read as v1/v2c hosts and sent the tree's first
  community on every target.)  As a target, RouterOS
  sends every trap host one community: the first host's, named by
  `trap-community` where it is not the default record; a host sent
  another is
  a `review:` line, and so is a host sent a community the tree does
  not hold, since a record made for it would answer queries.  A
  host another platform sends v1/v2c informs is a `review:` line,
  not a `trap-target`, and the job is `partial`: no RouterOS form for
  one is written by the codec.  A
  host another platform sends SNMPv3 notifications as a user is a
  `trap-target` under `set trap-community=<user> ... trap-version=3`,
  after the user's record, where every trap host of the tree is one
  of a single user, at that user's own level, and an IP address:
  RouterOS sends every target one version, as one record, at that
  record's security.  Any other such host is a `review:` line naming
  the host and the user, never a `trap-target` sent the v1 / v2c
  community (up to 0.8.2 every such host was that line).  Up to
  0.8.2 `trap-community` was not read or written.
- RADIUS — `/radius`.  A shared secret the source stored encrypted
  under its own device key (FortiOS `ENC ...`) is not written: the
  server is kept without it, under a `# review:` line, a warning says
  so, and the job is `partial`.  Enter the secret on the router.
  An entry of `disabled=yes` is held by the router and asked nothing
  (`no` is the default,
  [MikroTik, RADIUS](https://manual.mikrotik.com/docs/authentication-authorization-accounting/radius/)):
  it is not read, and a row counts them, without address or secret.
  ⚠️ Up to 0.8.2 it was written as a server in use.
- From where a user may log in — `/user` `address=`, one network
  ("Host or network address from which the user is allowed to log in",
  MikroTik, User), read and written, without host bits.  An account of
  another source with several networks (a FortiOS admin's `trusthost`
  lines) is a `review:` line, since one is all MikroTik documents for a
  user, and neither one of several nor a wider one is the source's
  limit: the job names it, says how many there are and is `partial`.
  Add it on the device with a limit.  A user whose `address=` is no network is not
  translated, and a row says how many there are.  An `address=` with
  commas is read as each network it names, though no page documents
  that form.  ⚠️ Up to 0.8.2 `address=` was read by nothing, and such a
  user was open to any host on every target
- Local users — `/user`.  An export prints no passwords, so as a
  source every user of an export is a `review:` line on every target,
  RouterOS included (no target writes an account with no password;
  RouterOS gives one an empty password): add each on the device with
  a password.  A `password=` on an `add` line (a config written by
  hand, or Netcanon's own output) is the password as typed, and goes
  to every target that takes a typed password; Junos and OPNsense
  take only a hash, and leave the account out under a `review:` line.
  ⚠️ Up to 0.7.7 it was read as no password, so such a user was a
  `review:` line on every target, RouterOS included.  A user of
  `disabled=yes`, which can log nobody in, is written onto RouterOS
  with its password and `disabled=yes`; onto every other target, or
  with no password (as in every export), it is left out and said
  (`disabled: user`, a row that names no account).  ⚠️ Up to 0.8.2
  `disabled=` was read by nothing on a `/user` line, and the account
  came out live on every target that took its password.
  An account is what the last line of the text leaves of it: a later
  `set`, `disable`, `enable` or `remove` is applied where it selects by
  name (`ops`, `ops,joe`, `numbers=ops`) or by a search for equal
  values (`[ find name=ops ]`, `[ find ]`).  The line may give its menu
  (`/user disable ops`), a `;` may part it from another, and a command
  or a key may be cut short (`dis ops`), which RouterOS takes where it
  is not ambiguous
  ([MikroTik, Command Line Interface](https://help.mikrotik.com/docs/spaces/ROS/pages/328134/Command+Line+Interface)).
  A name that no account has changes nothing, unless an account's name
  differs from it in letter case alone.  A number is a place in a
  list that holds the router's own `admin` as well, so the text does
  not say whose it is; such a line, or one in a form not read here, that
  may limit an account leaves out every account added before it, and a
  `/user` row says so (and that no account is in the output, where none
  is left).  ⚠️ Up to 0.8.2 only the `add` line was read, so an account
  limited further down was written without the limit
- An interface that takes its IPv4 address from a DHCP server — `/ip
  dhcp-client`, read and written (`add disabled=no interface=ether1`),
  beside a static address too, since RouterOS keeps the two apart.  A
  client of `disabled=yes` is left out and said (`disabled: ip
  dhcp-client <interface>`), and so is one of a release before
  RouterOS 7 whose line states no `disabled=`: MikroTik's wiki, the
  manual of those releases, gives its default as `yes`, and their
  exports print `disabled=no` for a client that is on.  RouterOS 7
  exports print none for one that is on; a text that names no release
  is read as RouterOS 7's, and a row says so.  What a line states
  besides and the tree has no place for (`default-route-distance=`,
  `use-peer-dns=`, `script=`) is a row a key where it is not at the
  default MikroTik's CLI reference gives.  Onto RouterOS the client
  has those defaults: it takes its default route (distance 1), its DNS
  and its NTP servers from the server.  A client on a GRE or IPIP
  tunnel is a `# review:` line, since the client is for "any
  Ethernet-like interface" (MikroTik, "DHCP Client").  An IPv6 one
  (`/ipv6 dhcp-client`) is neither read nor written: a row of the job
  names the interface, and the job is `partial`.  ⚠️ Up to 0.8.2
  the menu was neither read nor written: a router's WAN port came out
  with no address, and a client of another vendor was lost, which the
  job's report said as a warning
- An interface that takes its address from what it calls — `/interface
  pppoe-client`, `l2tp-client`, `ovpn-client`, `pptp-client`,
  `sstp-client`, `ppp-client` and `lte` — is not translated.  A row names
  each that is on, and the job is `partial`.  ⚠️ Up to 0.9.0 the menu had
  a row and the job could say `completed`.  A client counts as on where
  its line says `disabled=no`; one with no `disabled=` keeps the row of
  its menu alone.  MikroTik's manual says that a new client is disabled
  for PPTP only; for the other clients its examples, which all write
  `disabled=no`, are what speaks for it (UNVERIFIED).  An `lte` interface
  is on unless its line says `disabled=yes`.  That a `ppp-client` takes
  its address from the server is INFERRED from PPP itself
- DHCP server pools — `/ip dhcp-server` + `/ip pool` + `/ip
  dhcp-server network`.  A pool of the tree is an enabled server that
  serves clients of its own (no `relay=`, or `relay=0.0.0.0`): its
  interface, its lease time, the range of its `address-pool=`, and
  the gateway, DNS servers and domain of the first `/ip dhcp-server
  network` that holds the start of that range.  Two servers of one
  pool are two pools.  A server that states no `lease-time=` has
  RouterOS's default, 30m (MikroTik's CLI reference of `/ip
  dhcp-server`); from an export that does not say it is of RouterOS
  7 that is also a row of the sections not translated, since the
  default of the source's release is not established.  What is not
  translated is a row of those sections, which names the server, the
  pool or the network: a server of static leases only
  (`address-pool=static-only`, or none), one of the requests a relay
  sends, one whose `address-pool=` names no pool or a pool with no
  range the parser reads, a `lease-time=` in a form it does not read
  (read as 30m), a pool's `next-pool=`, a pool no server takes (a pool
  can be PPP's, a hotspot's or IPsec's), and a network no server
  uses.  A server of `disabled=yes` is not in force: it is left out
  and said.  Static leases (`/ip dhcp-server lease`), `/ip dhcp-server
  option`, option sets and any other section under `/ip dhcp-server`
  that holds a line are not translated, and each is a row that counts
  its lines.  So is each key of a translated server or of the network
  it uses that the tree has no place for (`ntp-server=`,
  `next-server=`, `boot-file-name=`, `dhcp-option=`, `use-radius=`,
  `lease-script=`, `add-arp=` and the like): a row a key, naming the
  servers or networks that state it and never the value.  A key whose
  value is blank, or MikroTik's default for it (the RouterOS manual,
  "DHCP", gives one for each), states nothing: an export with
  `verbose` prints every key.  Those defaults are RouterOS 7's, so
  from an export that does not say it is of RouterOS 7 the keys at
  that default are named in one row, since the default of the
  source's release is not established.  A `netmask=` of the entry's
  own prefix length states nothing either.  `/ip dhcp-server config`
  (how the router stores its leases, and its RADIUS accounting) is not
  said: the manual gives no default for it, and a verbose export
  prints it in every config.  ⚠️ Up to 0.8.2 none of these was said.
  ⚠️ Up to 0.7.7 a pool was made of each
  network and each pool whether or not a server served it, with no
  interface and a lease of one day.  Onto RouterOS each pool is an
  `/ip pool` (`dhcp_pool<N>`), an `/ip dhcp-server` (`dhcp<N>`,
  `disabled=no`, on the pool's interface, with its lease time) and an
  `/ip dhcp-server network`.  A server runs on an interface
  ("(mandatory)", in that reference), so a pool on no interface -- an
  AOS-S or IOS-XE pool kept for clients a relay forwards, a Junos pool
  no `dhcp-local-server` group binds -- has a `# review:` line in
  place of its server, and serves nothing until one is added; read
  back, it is no pool.  A lease that does not end is written with no
  `lease-time=` (RouterOS states no such lease), and a pool that
  states a gateway, DNS servers or a domain and no network is written
  without them (they are given from an `/ip dhcp-server network`,
  whose `address` is the network): each under a `# review:` line.
  ⚠️ Up to 0.7.7 no `/ip dhcp-server` was written, so no pool was
  served on the target.  Of a
  `ranges=` that states several runs
  (`10.0.0.10-10.0.0.20,10.0.0.100-10.0.0.200`; ranges that meet end
  to end are one run) the largest is the pool's range (the lower of
  two as large), and the others are held beside it and written after
  it in `ranges`, in address order.  ⚠️ Up to 0.8.2 the others were
  a row of the sections not translated, and up to 0.7.7 the first
  run was kept and the others dropped, silently.  A run beside a
  pool's range that states one end, has an end that is not an
  address a client can be given, whose first address is above its
  last, that is outside the pool's network or that shares an address
  with another range of the pool (`ranges` is a list of
  "non-overlapping" ranges) is not written, under a `# review:`
  line.  A piece of `ranges=` in a form the parser does not read (it
  reads `<from>-<to>`) is a row of the sections not translated.  Onto RouterOS,
  `ranges` is mandatory (MikroTik's manual, `/ip pool`), so a pool
  the source states no range for -- a Junos or IOS-XE pool with no
  range hands out every host of its network -- or one end of one is
  written `ranges=` its network's hosts, less the addresses the
  output gives its own interfaces, a run each side of one that falls
  inside; one that can be given no range (no network, a range
  outside its network, no address left) is a `# review:` line in
  place of its `add`.  Each is also a warning of the job.  ⚠️ Up to
  0.7.7 such a pool was left out of `/ip pool`, and nothing said so
- **Renamed-port preservation** — RouterOS lets operators rename
  `ether2` to "Access Point" etc.; Netcanon preserves the renamed
  name + the factory `default-name` so render emits
  `set [ find default-name=ether2 ] ...` lookup syntax (intra-vendor
  round-trip preservation; not a cross-vendor translation surface)

## L3 redundancy: VRRP (no anycast)

**New in v0.2.0** (Wave B — classic VRRP wire-up).

RouterOS models VRRP as a top-level pseudo-interface declared in
`/interface vrrp`, with the virtual IP bound via a separate
`/ip address` line that references the synthetic pseudo-name.  The
codec does a two-stage cross-reference: parse walks both sections
and stitches the VIP onto the parent interface; render emits the
two-stage structure, each instance under a name of its own: the
first group of an id is `vrrp<vrid>`, and a later group of the same
id is `vrrp<vrid>-<parent>` (then `-2`, `-3`), never the name of
another instance or of an interface of the output.  A group added
ahead of the first group of its id takes `vrrp<vrid>` from it.  A
RouterOS source's own instance names are not kept.  ⚠️ Up to 0.8.2
every instance was `vrrp<vrid>`: two groups with one id on two
interfaces (one id for each VLAN) were written as two instances of
one name, and read back as one group, on the second interface,
holding both addresses -- the first group was lost, in a job that
said `completed`.

### Grammar

```text
/interface vrrp
add interface=ether1 name=vrrp10 vrid=10 priority=110 \
    preemption-mode=yes interval=3s \
    version=2 authentication=ah password=hmackey
/ip address
add address=10.0.10.254/24 interface=vrrp10
```

Keywords handled (on `/interface vrrp add ...`): `interface=` (the
parent — the group lands here, NOT on the pseudo-name), `vrid`,
`priority`, `preemption-mode=yes|no`, `interval=Ns` (the trailing
`s` time-unit suffix is stripped), `v3-protocol=ipv4|ipv6` (an IPv6
discriminator — when `ipv6`, the cross-referenced `/ipv6 address`
populates `virtual_ipv6s`), `authentication=simple|ah` +
`password=<token>` (merged into `<scheme>:<token>` canonical form).

`version=` is read and written: the tree holds the version a group's
source states (`vrrp_version`), and an instance that states none and
has `v3-protocol=ipv6` is version 3, since `v3-protocol` is valid in
version 3 alone.  A key is written with `version=2`: MikroTik gives
authentication for version 2 of VRRP alone, and an instance is version
3 where nothing is said
([VRRP](https://manual.mikrotik.com/docs/high-availability-solutions/vrrp/)).
So a group of an export whose header states RouterOS 7 and that
states no `version=` holds version 3 (`version`, default `3`, in
MikroTik's [CLI reference for `/interface
vrrp`](https://manual.mikrotik.com/docs/cli-reference/interface/vrrp/)),
and is written back to RouterOS 7 with no `version=`; a group of an
export of RouterOS 6, or of one that states no release, holds none:
no page of RouterOS 6 could be read.
A group of version 3 with a key is not written from another
platform, under a `# review:` line that holds the job `partial`: version 3 carries no
authentication (RFC 5798), so the key had no effect on the wire, and
written with it the group would run version 2, which the other routers
of it do not run.  The line says to write the group by hand without
the key if that is meant.  From RouterOS 7 to RouterOS 7 such a
group, keyed and of version 3 by default, is written with the words
of its source, in the renderer's fixed order: the key, and no
`version=`.  That is the group the device runs.
A group whose source states
version 2 and has an IPv6 address is not written either.
A key for a digest (`md5`) is written `authentication=ah`, MikroTik's
HMAC-MD5 and the only digest it has; whether another vendor's router
that runs MD5 takes it is not established, so check the group.  A group
with an IPv6 address, which version 2 does not have, and a key in the
form another device stores it are written without a key, under a `#
review:` line that holds the job `partial`.  ⚠️ Up to 0.8.2 no version
was written or read, and a key RouterOS could not be given was dropped with
nothing said.

An instance of `disabled=yes` is held by the router and not run: it
is left out with the addresses on it, and a row says so
(`disabled: interface vrrp <name>`).  ⚠️ Up to 0.8.2 the flag was
not read, and a disabled instance came out backing up its address on
every target, in a job that said `completed`.

The pseudo-name (`vrrp10`) is NOT materialised as a
`CanonicalInterface` — the v0.2.0 schema models the group as a
property of the parent.  Pre-walk ordering is tolerant: `/ip address`
can appear BEFORE `/interface vrrp` in the source.

### Known limitations

- **No description / track surface.**  RouterOS `/interface vrrp`
  has no description field and no native interface-track grammar
  (priority adjustments come from `on-master` / `on-backup` scripts).
  Canonical `description` and `track_interfaces` round-trip empty
  when RouterOS is the target, and nothing in the output says so.
  No virtual MAC is written either.  The capability matrix declares
  the three `lossy` (severity `warn`), so the job says so.
- **`on-master` / `on-backup` / `on-fail` scripts are not
  translated.**  One row of the banner counts the instances that
  have one and names the keys, never the script's text: re-create
  them on the target.  ⚠️ Up to 0.8.2 they were dropped and nothing
  said so, though this page said a comment line would.
- **No anycast-gateway grammar.**  All three anycast canonical
  paths (`virtual-gateway-address` v4/v6, `anycast-gateway-mac`)
  are declared `unsupported` — RouterOS targets a SOHO / SMB
  router niche without fabric-anycast primitives.
- **HSRP / CARP / anycast modes** on incoming canonical records
  (e.g. cross-vendor migration FROM an NX-OS HSRP or OPNsense
  CARP source) surface as `# review:` comments on render instead of
  silently dropping; the group itself is not written, and is
  declared `lossy`.

### Cross-references

- [`../v0.2.0-planning/01-vrrp-canonical/`](../v0.2.0-planning/01-vrrp-canonical/)
  — VRRP canonical model; see `02-per-vendor-grammar.md` §
  "MikroTik RouterOS" for the pseudo-interface cross-reference
  pattern.
- [`../v0.2.0-planning/02-anycast-gateway/`](../v0.2.0-planning/02-anycast-gateway/)
  — anycast-gateway design (RouterOS out of scope; SOHO/SMB
  platform without fabric grammar).

## Lossy paths

- **`/lags/lag/mode`** — `mode=802.3ad` is LACP (a passive bundle is
  written `802.3ad` and comes back active).  `balance-rr`,
  `balance-xor`, `broadcast` and a bond with no `mode` (RouterOS's
  default is `balance-rr`) are a static aggregate, whose peer groups
  its ports too; `active-backup`, `balance-tlb` and `balance-alb`
  "do not require any specific configuration of the switch" (Linux
  bonding).  How the bond spreads its traffic is kept beside that
  (`/lags/lag/balancing`), and each mode is written as it was: a
  static aggregate of another vendor, which hashes, is
  `mode=balance-xor`, which MikroTik says works with a static LAG.
  Onto another target that has no bond of the kind, a `balance-rr`,
  `broadcast`, `balance-tlb` or `balance-alb` bond is written as the
  target's plain bond of its mode, and the job says so.  ⚠️ Up to
  0.8.2 `balance-rr` (and a bond with no `mode`) and `broadcast` came
  back `balance-xor`, and `balance-tlb` and `balance-alb`
  `active-backup`.
  Onto a switch such a bond is a static aggregate with a review line
  beside it and a warning in the job.  ⚠️ Up to 0.7.7 a static
  aggregate of another vendor was written `mode=active-backup`, and
  an `active-backup`, `balance-tlb` or `balance-alb` bond was read as
  a static aggregate: translate a config with a LAG again.
- **`/local-users/user/role`** — a local user's role is a name of the
  platform that defines it.  RouterOS writes `group=full` at privilege
  15 and `group=read` below it, chosen from the privilege level.  Only
  a user a RouterOS config has in `group=write` is written there.  A
  custom group is read as privilege 1 and written `read`, from a
  RouterOS config too.  The
  `/user group` menu that defines such a group is not read,
  RouterOS to RouterOS included: it is a row of the banner, and the
  group has to be made again on the target.  One thing in it is read: a
  `set` line that takes a right from a group RouterOS ships (`set full
  policy=...,!write,!policy`, or a list without them) makes the group's
  users privilege 1, since no output holds the narrower group.  A
  policy that only says how a user may log in (`!telnet`, `!web`) takes
  no right.
  ⚠️ `read` changes no configuration, but it is more than looking.
  RouterOS ships it with the policies `reboot`, `sensitive` and `sniff`
  ([User](https://help.mikrotik.com/docs/spaces/ROS/pages/8978504/User)),
  so its user can restart the router, see the passwords and keys of the
  config, and capture traffic.  For an account that may only look, make
  a group without them on the router (`/user group add`) and move the
  user to it.
- **`/local-users/user/privilege-level/from-2-to-14`** — an account of
  another platform at a level between is written `group=read`.  Its
  level gives it no right to change anything there, and MikroTik's
  `write` changes the configuration.  ⚠️ Up to 0.8.1 such an account
  was written `group=write` from level 10 (an IOS-XE or EOS `privilege
  10` to `14`, an OS10 `priv-lvl` of the same): look at the users of a
  config translated onto RouterOS before.
- **Tunnels** — `/interface gre`, `/interface eoip`,
  `/interface ipip`.  A tunnel's two ends are read and written,
  `local-address=` and `remote-address=`, an IPv4 address each:
  MikroTik's [GRE](https://help.mikrotik.com/docs/display/ROS/GRE),
  [EoIP](https://help.mikrotik.com/docs/spaces/ROS/pages/24805521/EoIP)
  and [IPIP](https://help.mikrotik.com/docs/display/ROS/IPIP) pages
  type both as an IP address, and every example there is IPv4.  An
  IPv6 end, a host name, or a source that is an interface (as IOS-XE
  can state one) is a `# review:` line, and the job is `partial`; a
  tunnel written with no destination has the placeholder
  `remote-address=0.0.0.0` (with a `review:` comment when it has no
  description of its own).  Any other key of a tunnel's line is not
  read -- EoIP's `tunnel-id` (which "must match other side of the
  tunnel", says the EoIP page), `ipsec-secret`, `keepalive` and the
  rest: one row a menu names the keys, never their values, and the
  tunnels, leaving out a key at the default those pages give it.
  ⚠️ Up to 0.8.2 no end was read or written, so RouterOS to RouterOS
  wrote a tunnel to `0.0.0.0` in a job that said `completed`, and no
  row named the keys not read.
  A tunnel the tree holds as neither GRE, EoIP nor IP-in-IP -- of no
  kind, IPsec or VXLAN -- is written under `/interface gre` with a
  `# review:` line that says so, and the job is `partial` (up to
  0.8.2 nothing said it).
  A tunnel that is shut on the source is written `disabled=yes`
  (MikroTik's GRE and EoIP pages list the property; for IPIP it is
  inferred from the `X - disabled` flag that page prints).
- **`/queue tree`, `/queue simple`** — not read on any path,
  RouterOS to RouterOS included; a row of the Tier-3 banner names
  the section.  Re-enter QoS on the target.  ⚠️ Up to 0.8.2 this page
  said a RouterOS-to-RouterOS job kept the queue tree.
- **No VRF is written.**  `/routing-instances/instance` is
  `unsupported`, and so is each field of a VRF and each interface's
  VRF: no interface is placed in one.  A route of another vendor's
  VRF is left out under a `# review:` line, and the job is
  `partial` for its VRF.  ⚠️ Up to 0.7.7 it was written into the
  main table, where it routed traffic the source routed in another.
- **An interface in a VRF is written without what it routes, and the
  job is `partial`.**  `/ip vrf add interfaces=ether2 name=red` puts
  `ether2` in a VRF, whose table holds its connected routes; no VRF
  of a RouterOS config is read, and the output puts nothing in one.
  The interface keeps its record (name, comment, state, MTU, VLAN
  tag, bond); its IPv4 and IPv6 addresses, DHCP client and VRRP
  groups, the DHCP pools on it and the routes whose gateway is the
  interface are left out.  A row of the Tier-3 banner names the
  interfaces, each with its VRF: put them in a VRF on the target, and
  give them their addresses there.  An interface two entries name is
  the first one's ("matching is done starting from the top entry",
  MikroTik's VRF page).  `main` is the global table, and an interface
  it is given to keeps everything.  In these cases the addresses are
  written in the global table, a row says so, and the job is
  `partial`:
  - `interfaces=all`: every interface no entry above it names is in
    that one VRF, so nothing the source keeps apart is joined.
  - A VLAN interface that no entry names, on a port or a bridge that
    is in a VRF: which table it is in is not confirmed.  The row names
    the ports and bridges, and counts the VLAN interfaces.  Check the
    VRF of each.
  - The interfaces of an interface list that are on no `/interface
    list member` line of its own (`include=`, or a list RouterOS
    makes).  Check the VRF of each.
  - An entry of `disabled=yes`, read as a VRF that is not in force:
    not confirmed, MikroTik's page does not show one.

  Two more forms are not confirmed either, and are read the way that
  carries less: the name of an interface list in `interfaces=` is
  each of its members, and RouterOS 6's `/ip route vrf add
  interfaces=ether2 routing-mark=red` is what `/ip vrf` is on
  RouterOS 7.  ⚠️ Up to 0.8.2 each such interface was written into
  the global table with its addresses, connected to every other
  interface, on every target, under a row that said `/ip vrf` and no
  more, in a job that could say `completed`.
- **A route with no `dst-address=` is the default route.**  RouterOS 6
  prints a default route as `add distance=1 gateway=192.0.2.1`, with no
  destination, and it is read as a route to `0.0.0.0/0` (`::/0` under
  `/ipv6 route`, which is inferred).  A `disabled=yes` one and a
  `type=blackhole` one are read as any other such route is.  A line with
  no destination that has no gateway, an empty `dst-address=`, or a
  setting that is not a route's own (`action=`, `table=`, `copy-from=`)
  is no default route: a row counts those.  A route WITH a
  `dst-address=` that states no `gateway=` and does not discard is left
  out under a row of its own, and the job is `partial`.  ⚠️ Up to 0.9.0 every line
  with no `dst-address=` was passed over with no row, so the default
  route of a RouterOS 6 config was missing from the output of every
  target, in a job that could say `completed`.  Check the default route
  of a device that was migrated from such a config.
- **A route the tree cannot hold is left out, with a row.**  A route
  of another routing table (`routing-table=` on RouterOS 7,
  `routing-mark=` on 6), or one whose gateway is resolved in one
  (`192.0.2.9@vrf1`), is a VRF's route, and no VRF of a RouterOS
  config is read; an `unreachable` or `prohibit` route discards what
  it matches and answers with an ICMP error, and a `blackhole` route
  that names a gateway discards it on a route that also forwards,
  neither of which the tree has a form for.  One row counts the
  routes of each of the two.  A route whose line holds any other word
  that is no `key=value` -- a flag the parser does not read -- is
  left out too, and a third row counts those: RouterOS 7 has no
  `type=`, and a bare `unreachable` or `prohibit` is not a form
  MikroTik's manual gives for it (a MikroTik forum reply says
  RouterOS 7 has blackhole routes only).  Each of these rows makes the
  job `partial` (up to 0.9.0 it could say `completed`).  ⚠️ Up to 0.8.2 such a word
  was not looked at: with no gateway the route was one with no next
  hop, and with one a route that forwards, with no row.  A
  `blackhole` route that names no gateway (RouterOS 7's bare word,
  RouterOS 6's `type=blackhole`) is
  the tree's route that discards, and is written onto each target in
  its own form at its distance (`Null0` on IOS-XE, NX-OS, EOS and IOS
  XR, `blackhole` on AOS-S and VyOS, `nullroute` on AOS-CX, `set
  blackhole enable` on FortiOS, `interface null 0` on OS10, `discard`
  on Junos); as a target this codec writes one `add
  dst-address=<destination> blackhole`, and `type=blackhole` where a
  RouterOS 6 config is written back.  From 0.8.0 to 0.8.2 a
  `blackhole` route was left out with a row, and a route to `Null0`
  from another vendor was written `gateway=Null0`, a gateway no
  RouterOS device has, in a job that said `completed`.  A route held
  `disabled=yes` installs nothing,
  and is a `disabled: ip route <destination>` row (`ipv6 route` for
  one of `/ipv6 route`, which is read the same way).  ⚠️ Up to 0.7.7
  each was read as a route of the main table, in force: a VRF's route
  carried traffic the source keeps apart, on every target, RouterOS
  included; a disabled route was installed; and a route that discards
  was a route with no next hop, or, with a gateway, one that forwards.
- **A DNS or NTP server of another VRF is left out, with a row.**  A
  server written `<address>@<vrf>` in the `servers=` of `/ip dns` or
  of the NTP client is reached in that VRF ("Upstream servers without
  a VRF suffix are reached through the main routing table", MikroTik's
  `ip/dns` reference), and so is every server of an NTP client whose
  `vrf=` is not `main` -- one written `@main` included, since which
  VRF the client uses for it is not established.  The tree has no
  form for a server's VRF: such a server is not translated, and one
  row a kind (`/ip dns: <n> server(s) reached in a VRF other than the
  global table ...`, `/system ntp client: ...`) counts them.  Add
  each on the target in its VRF.  `@main` is the global table, and is
  read.  The resolver's own `/ip dns vrf=` is where it answers
  clients, and is not read.  An IPv6 link-local server written
  `<address>%<interface>` is copied as written: the tree holds a
  server's address only.  ⚠️ Up to 0.7.7 an NTP server's `@<vrf>` was
  copied into the tree as part of its address, and a client's `vrf=`
  was not read.
- See per-codec `CapabilityMatrix.lossy` declarations.

## What we don't do

[Tier 3](../CAPABILITIES.md#tier-3--opaque-carry--not-auto-rendered):

- **Firewall** — `/ip firewall filter`, `/ip firewall mangle`,
  `/ip firewall raw`.  Rules in force in `filter` and `raw`, IPv4 or
  IPv6, and in `/interface bridge filter` make the job `partial`, onto
  every target, and a row counts them.  Up to 0.9.0 they did not
- **NAT** — `/ip firewall nat`
- **VPN** — `/ip ipsec`, `/interface ovpn-server`,
  `/interface l2tp-server`, `/interface sstp-server`,
  `/interface wireguard`
- **QoS** — `/queue simple`, `/queue tree` (not translated on
  any path, RouterOS included)
- **Wireless** — `/interface wireless` and its sub-menus: not read,
  RouterOS to RouterOS included.  ⚠️ Up to 0.8.2 this page listed it
  as carried through.
- **A bridge's ports and VLAN table** — `/interface bridge port`,
  `/interface bridge vlan` (see [What translates well](#what-translates-well)),
  RouterOS to RouterOS included.  A bridge puts its ports in one
  network, apart from the ports of every other bridge, and no output
  says so.  Each bridge with a port in force has a row that names it
  and its ports, and the job is `partial`: connect them on the target
  by hand, as the source does.  Where the target is a switch, that is a
  VLAN of its own for each bridge, or, for a bridge with
  `vlan-filtering=yes`, the VLANs of its VLAN table.  A port or a
  bridge that is `disabled=yes` has no such row, and a port that is an
  interface list is named as one.  The bridge's own address is read as
  any interface's.  ⚠️ Up to 0.8.2 no row said any of this, and
  the job could say `completed`.
- **Routing protocols** — `/routing bgp`, `/routing ospf`,
  `/routing rip`
- **MPLS** — `/mpls`
- **PKI** — `/certificate`

Which headers a LAG hashes on (`transmit-hash-policy=` on a bond's `add` line) the tree has no field for.
It is named in a `/interface bonding transmit-hash-policy:` row of the job's Tier-3 list -- the LAGs,
never the value -- and the target hashes by its own default.  Up
to 0.8.2 the line was left out and nothing said it.

Every menu the parser does not read is a row of the banner, by its
path and never a value (`/ip service`, `/interface bridge port`,
`/interface wireless security-profiles`, `/ppp secret`, `/system
scheduler`), in whichever form its lines are written.  A line in no
menu -- before the first, or one whose path begins with a word the
parser does not know as the top of a menu (`/container`, a file's
path) -- is counted in one row that shows none of its text.  The
words it knows are the ones the committed inputs begin a menu with,
since MikroTik's manual does not list them: a menu at the top of the
tree that no committed input writes is counted in that row rather
than named.  ⚠️ Up to 0.8.2 only the firewall and NAT, the queues,
IPsec and the BGP, OSPF and filter menus of `/routing` had a row,
and only where written as the usual export writes them: every other
menu -- WireGuard, MPLS and the certificates above among them -- was
in no output and no row, in jobs that said `completed`.

## Real-world fixtures we've validated against

Provenance in
[`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md):

- **`ntc_ip_address_export.rsc`** — RouterOS 6.48.6 `/export verbose`
  snippet from the networktocode/ntc-templates corpus (Apache-2.0)
- **`routeros_diff_verbose_export.rsc`** — RouterOS 6.48.1
  `/export verbose` from RB952Ui-5ac2nD home router ("Quinta
  Router") with bridge / VLAN (gn-mgmt) / DHCP / queue tree
  (MIT, adamcharnock/routeros-diff)
- **`taqavi_initial_provisioning.rsc`** — provisioning script
  (not a `/export` capture — a script an admin runs to provision
  an L009UiGS-2HaxD), bridge port + ip service + DHCP +
  WireGuard + firewall (MIT)
- **`user_contrib_crs310_ros7.rsc`** — operator-contributed
  CRS310-8G+2S+ on RouterOS 7.18.2 (renamed
  ethernet-port fleet "Desktop" / "Access Point" / "CLUSTER -
  PVE3/5/NAS" / "PROD - PVE3/5/NAS" / "UPLINKSFP", 5 VLANs
  cluster/IOT/mgmt/server/user, BGP template stub, IPv6 ND,
  l2tp-server, sstp-server, MPLS, system clock + leds + watchdog)

Spans RouterOS 6.48.1, 6.48.6, and 7.18.2 — three OS versions.

## Common gotchas

- **A value is written as one string where it holds anything but
  letters, digits and `- . _ / : , %`** — white space, `;`, `$`, a
  bracket, a quote.  RouterOS reads an imported `.rsc` as a script:
  outside a string white space parts two words, `;` ends the command
  and `$` and the brackets substitute a variable or run a command, and
  inside a string `$` still substitutes, so it is escaped there (`\$`),
  as an export escapes it.  ⚠️ Up to 0.7.7 the renderer escaped only
  `\` and `"` and wrote most values bare: a description
  `$[/system reset-configuration]` from any source was that command on
  the router that imported the output, and a value with a space or a
  `;` in it was cut there or ran on as another command.  Read an older
  output for `$`, `;`, `[` and `(` before it reaches a router.  The
  parser reads a string back whole.
- **A string's escapes are read by MikroTik's table.**  `\_` is a
  space, `\t` a tab, `\n`, `\r`, `\v` and `\f` line breaks (each
  written as a space onto any target, and said in the job), and a
  run of hex escapes (`\C3\A9`) the text its bytes are in UTF-8.  The
  page gives `\f` as "form feed (0xFF)"; it is read as the form
  feed.  RouterOS keeps a string as bytes and an export does not say
  their encoding, so a run that is not UTF-8 -- a comment typed in
  Windows-1251 -- is kept as written: the target is given the
  escape's text, and so is RouterOS, where the string then holds a
  backslash and two digits in place of the byte.  `\a` (bell), `\b`
  (backspace) and a control character's byte (`\1B`) are read as the
  character, which no target is given: each run is written as a
  space, and said in the job.  ⚠️ Up to 0.7.7 a
  backslash took the character after it whatever it was, so
  `Caf\C3\A9` reached the target as `CafC3A9` and `\n` as `n`.
- **A user whose password cannot be carried is left out** as a target,
  with a `# ... review:` line in its place.  ⚠️ Up to 0.7.7 the `/user
  add group=... name=...` line stayed without its password, and
  RouterOS gives such a user a blank one; read old outputs for an
  `add` after a `review:` line.
- **A bridge's tag type is not read.**  A VLAN interface on a
  bridge that says `use-service-tag=yes` -- the VLAN of a bridge
  whose `ether-type` is 802.1ad -- is read as the bridge's VLAN
  interface, and its VLAN as an 802.1Q VLAN on every target.
- **VLAN interfaces, bridges and names of your own, onto another
  vendor** — the port translator reads the names RouterOS gives a
  port or a bond (`ether2`, `sfp-sfpplus1`, `bonding1`).  A VLAN
  interface, a named bridge or a port an operator named (`vlan10`,
  `bridge-lan`, `eth3_vlan1`) it does not read, and leaves under
  that name on the target.  With no
  devices declared such a job is `partial` and lists each in
  `untranslated_ports` until an entry of `port_rename_map` gives it
  the target's name — also where the name happens to read as one
  of the target's (`vlan100` onto OS10): a RouterOS name is
  whatever was typed, and `vlan100` may carry VLAN 20.  A bridge
  it does read (`bridge`, `br-lan`) is RouterOS's own, and no other
  vendor has a form for it: it is dropped with what is on it -- the
  LAN address of the default configuration included -- and listed
  in `unresolved_ports`; an entry that names the target's interface
  for the LAN keeps it.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **A VLAN interface has any name you give it.**  Renamed in the
  rename modal, from RouterOS or from another vendor, it is one
  `/interface vlan` line under the new name, with the `vlan-id` of its
  VLAN: a number in the new name says nothing (`vlan30` for the
  interface of VLAN 10 is `name=vlan30 vlan-id=10`, and a warning says
  so).  Dropped, its address is gone, and the `/interface vlan` line
  stays, since it is the VLAN.  On a port or a loopback the address is
  there, and the line of the VLAN stays too.  ⚠️ Up to 0.8.2 the VLAN
  id was read from the new name; the old line came back beside it; and
  a name with no number (`clustervlan100` renamed `users`) left the
  address on an interface no line defined.  An interface that is a
  VLAN's by its type and whose VLAN nothing states is a comment line
  beside its address, since RouterOS takes no VLAN interface without a
  `vlan-id`.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § D1.
- **A VLAN's address with no interface of its own gets one.**  Junos
  folds the address of an `irb` unit a VLAN binds with `l3-interface`
  onto the VLAN.  As a target, RouterOS writes it on the VLAN's own
  `/interface vlan`, named `vlan<N>`.  ⚠️ Up to 0.8.2 the VLAN was
  written and its address was in no line; the job listed
  `/vlans/vlan/ipv4/address/ip` as lossy and could stay `completed`.
- **An address the device makes itself is named, not translated.**
  `/ipv6 address add address=<prefix> eui-64=yes`: the config states a
  prefix, and the device makes the last 64 bits from its own hardware
  address, so no config has the address and another device would make
  another one. It is in no output. A row of the sections not translated
  names the interface and the prefix, and the job is `partial`: write
  an address on the target by hand. An ordinary address beside it is
  translated. An address whose last 64 bits the export has filled in is
  left out as well: it is this router's, and its row shows it. (Form:
  MikroTik's "IP Addressing", read as a search excerpt and not on the
  page.) ⚠️ Up to 0.9.0 the prefix itself was written as the
  interface's address (`2001:db8::/64`), in jobs that could say
  `completed`: look for such an address in an old output.
- **An address with its prefix from a pool is named, not translated.**
  `/ipv6 address add address=::1/64 from-pool=isp`: the router takes the
  prefix from the pool, often one the provider hands out, and `address=`
  is the last part. The config does not say what the address is, so it
  is in no output. A row of the sections not translated names the
  interface and the part that is stated, and the job is `partial`: write
  an address on the target by hand. The port stays routed. (Form:
  MikroTik's "IP Addressing" and "DHCP", read as search excerpts and not
  on the pages.) ⚠️ Up to 0.9.0 the last part was written as the whole
  address, `::1/64`, in jobs that could say `completed`; with no length
  (`address=::1`) nothing was written and nothing said.
- **Renamed ports** — operators commonly rename `ether2` to
  meaningful names like "Access Point" or "PROD - PVE3"; the
  parser captures both `name` and `default-name`, and the renderer
  emits `set [ find default-name=X ] ...` lookup syntax so the
  config remains valid even if port enumeration changes between
  device replacements.  An entry of `port_rename_map` gives a port a
  NAME: `{"ether1": "WAN"}` renders
  `set [ find default-name=ether1 ] name=WAN`, and the port is still
  found by the factory name it had: a `set [ find default-name= ]`
  line's, or the port's own name where that is one a MikroTik device
  gives a port — `etherN`, `sfpN`, `comboN`, `sfp-sfpplusN`, `sfp28-N`, and the
  QSFP lanes `qsfpplusN-L`, `qsfp28-N-L`, `qsfp56-N-L` and
  `qsfp56-dd-N-L`, whole and in lower case, as MikroTik's
  manual and exports show them.  So an SFP port the export mentions
  only in `/ip address` is found too.  A name of yours
  (`ether1_ADMIN`, `Ether1`) is not one, and a port known only by
  such a name, with no `set [ find default-name= ]` line for it, has
  none recorded: naming it renders `set [ find name=WAN ]`, a lookup
  by the new name that matches no port, unless both device models
  are declared (below).  Such a port is listed (`unbound_ports`) and
  the job is `partial`, as is a port given a name that reads as a
  bridge, a LAG or a VLAN interface (no Ethernet line is written for
  it), and one the translator names `qsfpplusN` from another vendor
  (Junos `et-`, IOS-XE `FortyGigabitEthernet`, IOS XR `HundredGigE`):
  MikroTik's QSFP+ ports are lanes.  ⚠️ Up to 0.8.2, with no devices
  declared, such a job could say `completed`.  RouterOS names are free text in their own
  letter case, so `SFP-SFPPLUS1` is not read as a port: onto another
  vendor the job lists it as a name the translator could not read.
  The key of an entry is the name the config uses for the port —
  yours, where you gave one; without devices declared an entry keyed
  by the factory name of a port you named matches nothing and is
  ignored with a warning.  Onto another vendor with no devices
  declared, a port you named is translated only by an entry: the
  translator reads a RouterOS port by the shape of its name, a name
  of your own has none, and the port's factory name is not used to
  place it.  The job lists such a port (`untranslated_ports`) and is
  `partial` until an entry decides it.
- **Moving a port onto other hardware needs both device models
  declared** (the *Source device* and *Target device* rows of the
  Interface rename modal; on the API, `source_profile` /
  `target_profile`).  Then every
  port the mapping places that the config has an interface for is
  looked up by the port of the target it is on — also when the config
  came from another vendor, or stated no factory name for the port —
  and a name you gave it is kept, unless that name is itself a port
  of the target; an
  entry whose target is a port of the declared target moves the port
  there, and one whose target is not names it (the plan says so in a
  line).  Nothing else can tell a move from a name: `sfp1` is a port
  of some RouterOS models and not of others.  Onto another vendor a
  port you named takes the name of the port it was paired with.  See
  [`../CAPABILITIES.md`](../CAPABILITIES.md) § G.
- **A port named like a VLAN, a bridge, a LAG or a loopback**
  (`bond1`, `bridge-uplink`, `vlan10`, `lo0`) gets no Ethernet line
  in the output: the renderer goes by the shape of the name.  With
  both devices declared the plan lists such a port (`unbound_ports`)
  and the job is `partial`; without, nothing is reported.  Give the
  port another name.
- **A bond is a LAG onto another vendor, whatever it is called.**  A
  bond named like a port (`ether9`) is the target's LAG of the number
  its name ends in (`Port-Channel9`, `ae9`), and one whose name has
  no digits (`UPLINK`) keeps its name and is listed: the job is
  `partial`, and a warning says how many ports the bond has, which
  may be in no LAG of the output until an entry in the port map names
  it.  ⚠️ Up to 0.8.2 a bond called `ether9` was read as the physical
  port: its address was on a port of the target and its slaves in a
  LAG with no address, onto most targets in a job that said
  `completed`.  Translate such a config again.
- **A bridge, a tunnel or a bridge's VLAN interface is no port onto
  another vendor, whatever it is called.**  Named like a port
  (`ether9`, `sfp9`), it keeps its name, with its address, and is
  listed (`untranslated_ports`): the job is `partial` until an entry
  in the port map gives it a name of the target.  Onto AOS-S the
  address of a VLAN interface is in the VLAN.  ⚠️ Up to 0.8.2 its
  address was on a physical port of the target, for a bridge or a
  tunnel most often in a job that said `completed`.  Check such a
  translation, or run it again.
- **`lo` is RouterOS's own loopback, from 7.14.**  Every router of
  7.14 or later has an interface `lo` that cannot be removed, and no
  interface can be added under its name.  So the renderer writes no
  line for a `lo` and puts its addresses on it, and a loopback from
  another vendor (an IOS `Loopback0`, a Junos `lo0`, a VyOS `lo`) is
  the empty bridge `loopback<N>`, which loads on 6 and on 7.  What no
  line can say of `lo` -- its description, that it is disabled -- is
  a `# review:` line and a warning, and the addresses of a `lo` the
  source holds disabled are left out rather than put into service.  A
  bridge a config names `lo` (a RouterOS 6 config can have one) is
  written as a bridge.  RouterOS 6 has no `lo`, so an output with
  addresses on it -- from a RouterOS 7 config -- needs a bridge of
  that name before a 6.x router takes it.  An output of 0.7.7 or
  earlier has `add name=lo` under `/interface bridge`, which 7.14 and
  later refuses: see
  [TROUBLESHOOTING](../TROUBLESHOOTING.md#routeros-refuses-interface-bridge-add-namelo).
- **A port numbered 0 at the source is written as port 1 here.**
  RouterOS counts a port from 1 (with no configuration of its own a
  router puts its address "on ether1, or combo1, or sfp1", in
  MikroTik's Default configurations).  With no devices declared, a
  VyOS `eth0`, an OPNsense `igb0` and a Junos `ge-0/0/0` are
  `ether1`, an OPNsense `ixl0` and a Junos `xe-0/0/0`
  `sfp-sfpplus1`, and `bond0` and `ae0` `bond1`.  Beside the same
  port numbered 1 that is one name: the job is `partial` and lists
  both, and an entry in the port map settles it.  A port of a Junos
  FPC 0 or 1 is written by its port number alone, so `ge-0/0/3` and
  `ge-1/0/3` are both `ether3`, listed the same way.  Tunnels are
  counted the same way: IOS-XE `Tunnel0` and `Tunnel1` are both
  `gre1`, listed the same way.  ⚠️ Up to 0.7.7
  a port 0 was written `ether0` or `sfp-sfpplus0`, a port no router
  has, in a job that said `completed`.  Look for them in an old
  output.
- **A port a config from another vendor names only as a LAG member
  or in a route** (an IOS route's interface that no stanza configures)
  has no interface of its own, and so no line of its own in the
  output.  The name the mapping gives it — the target port's — needs
  none.  A name YOU give it in `port_rename_map` is written into
  `slaves=` or `gateway=` and defined nowhere; with both devices
  declared the plan lists a port the mapping PLACED (`unbound_ports`)
  and the job is `partial`.  Give such a port a port of the target,
  not a name.  A port with no place that you keep under a name is
  written the same way, and is said in a line of the plan, not in
  `unbound_ports`.  (A comma parts two names in either list, and an
  `@` or a `%` a next hop, so a name that holds one is pieces there;
  with both devices declared a placed port under such a name is
  listed in `unbound_ports`, whether or not it has a line of its
  own -- except under a name that holds an `@` not followed by
  `main`, which makes the route one of another routing table: no
  piece of it is read back, and it is not listed.)
- **`gateway=<interface>` routes** follow the interface when it is
  renamed, and are removed with it when it is dropped.  A gateway
  resolved in the main table (`ether3@main`, `192.0.2.9@main`) is
  that gateway: `main` is where a gateway that names no table is
  resolved.  ⚠️ Up to 0.7.7 the `@main` was written as part of the
  next hop.
- **A list of gateways** (`gateway=ether1,ether2`, an ECMP route) is
  a route for each gateway it names, once each.  That is how the tree
  holds ECMP -- several routes to one destination at one distance --
  and how every target writes it; each route out of a port follows
  the port, and goes with it when it is dropped.  RouterOS 7 prints
  ECMP so itself, a route a line, and groups the routes again
  ("Multiple equally preferred routes are grouped together
  automatically", MikroTik, [How Packets Are
  Routed](https://help.mikrotik.com/docs/pages/viewpage.action?pageId=30146592)).
  Between two
  RouterOS 6 configs the routes of one destination, distance and
  comment are written as one list again, after the ports are
  renamed: a list is the RouterOS 6 form of ECMP.  So two routes a
  RouterOS 6 config writes on separate lines with one destination
  and distance are read as ECMP as well, and written there as one
  list; what RouterOS 6 does with such routes is not established
  (the same page says the choice of the active route is arbitrary,
  under a note that asks whether that is still so).  Onto RouterOS
  from another vendor the routes are written apart, the RouterOS 7
  form.  The routes a list makes are counted before they are made
  (`routes`, [`CAPABILITIES.md`](../CAPABILITIES.md) § H).  ⚠️ Up to
  0.7.7 a list was one route whose next hop was the list as written:
  onto another vendor one next hop that no target reads, in a job
  that said `completed`, and between two RouterOS configs a route
  the port rename did not reach.
- **A gateway that is one name**
  and not an address is read as the route's interface, the form
  RouterOS output is written in for a route out of an interface.
  ⚠️ Up to 0.7.7 it was read as the route's gateway: onto a target
  whose matrix declares a route out of an interface lost (AOS-S,
  which writes none), the job said `completed`; Junos wrote the name
  as a next hop, and FortiOS as a gateway address.
- **A VLAN interface's parent** (`/interface vlan add
  interface=bridge name=mgmtvlan11 vlan-id=11`) is kept, and onto
  RouterOS the VLAN is written on it again.  An entry of
  `port_rename_map` for the parent moves its VLANs with it; an entry
  that drops it is said in the job's warnings, and the renderer then
  chooses a parent for the VLAN as below.  Onto FortiOS and OPNsense
  the parent is carried, and a FortiGate VLAN or an OPNsense VLAN
  device comes with its own.  Onto any other vendor it is not — no other codec writes a VLAN interface on a
  parent the config names — and nothing reports it.  From any other
  vendor the renderer chooses one port: the config's one port with an
  address or an allowed list that is in no LAG.  It is the parent of the
  VLANs on its allowed list that nothing else carries.  A LAG with the
  VLAN on its list carries it, and so does one of every VLAN, a peer link
  or an uplink: on the port, the VLAN's interface would not reach what is
  behind the LAG.  Every other VLAN is on a `bridge1` the output adds, and
  so are all of them where there is not exactly one such port.  The tag of a
  sub-interface is local to its port and brings no VLAN of the switch
  there; RouterOS takes a tag on a port once.
  ⚠️ Up to 0.9.0 every VLAN was written on that port, whether it
  carried it or not and whatever else did, in a job that could be
  `completed`, and the VLANs of a LAG with one member could be on that
  member: translate a config with one routed port, or with one trunk
  port beside LAGs, again.
- **A VLAN's `comment=` is its label.**  RouterOS names a VLAN after
  its `/interface vlan` (`vlan10`, `clustervlan100`), and the parser
  reads the `comment=` as the description of the VLAN and of the
  interface.  Onto IOS-XE CLI, NX-OS, EOS, AOS-S and Junos, which
  write one label for a VLAN, the comment is written as the VLAN's
  name (`name Cluster`; on EOS, IOS-XE CLI and NX-OS each run of
  white space becomes `_` under a comment line that says so, and
  AOS-S and Junos quote a name that has one); a VLAN with no comment is named after its
  interface.  The comment is also the VLAN interface's description,
  and a target that writes that interface writes it there (FortiOS
  as its `alias`).  Onto RouterOS another platform's VLAN label (an
  IOS-XE `name`, an OPNsense `<descr>`) is the `comment=` of the
  VLAN's `/interface vlan` where that interface states no
  description of its own; where it states one, the comment is the
  interface's description and the label is in a `# review:` line
  above it.
- **6.x vs 7.x grammar drift** — the parser reads a menu's path
  with spaces (`/ip address`) or with `/` between its words
  (`/ip/address`), as the [TL;DR](#tldr) says, and both NTP forms
  (6's `/system ntp client` and 7's `/system ntp client servers`).
  A menu it does not read is a row of the banner in either form,
  `/routing bgp` among them.
- **Bridge port + VLAN mapping** — not read: a bridge's port
  memberships (pvid, tagged, untagged) are not translated in either
  direction, RouterOS included.  Each menu is a row of the banner, and
  each bridge with a port in force is one that names its ports and
  makes the job `partial` ([What we don't do](#what-we-dont-do)).
  ⚠️ Up to 0.8.2 this line said they were translated.
- **Backup-side**: definition YAML lives at
  [`../../netcanon/definitions/library/mikrotik/`](../../netcanon/definitions/library/mikrotik/);
  uses `cisco_more_paging: false`.
- **Declaring a MikroTik device as the source or target.**  The
  CRS305-1G-4S+, CRS309-1G-8S+, CRS310-8G+2S+, CRS317-1G-16S+,
  CRS326-24G-2S+, CRS326-24S+2Q+, CRS328-24P-4S+, CRS354-48G-4S+2Q+
  and CRS354-48P-4S+2Q+ (family CRS3xx), the CRS504-4XQ,
  CRS510-8XS-2XQ and CRS518-16XS-2XQ (CRS5xx), and the
  CCR2004-1G-12S+2XS, CCR2004-16G-2S+ and CCR2216-1G-12XS-2XQ
  (CCR2000) are model families with one mode, `standalone`: a
  device on its own, each port at its full speed and none broken
  out.  A port is named by its factory name, each type counted from
  1 (`ether1`, `sfp-sfpplus1`, `sfp28-1`), and a QSFP port by its
  first lane (`qsfpplus1-1`, `qsfp28-1-1`): a lane of a port broken
  out comes back as off-inventory.  A model that sets an Ethernet
  port apart for management has it as its management port
  (`ether1`, or `ether49` on a CRS354), which pairs with the other
  side's management port.  The CRS310-8G+2S+ is graded `capture`,
  from a committed export; a panel whose names or management port
  MikroTik's pages leave in doubt is graded `inferred`, and its
  caveat says why.  An export prints its model on its `# model =`
  line, and detection reads it: the source picker of the Interface
  rename modal offers the device it names (`POST
  /api/v1/migration/detect-deployment` on the API).  The software id
  and the serial number beside it are never read.  A port the config
  renamed is checked by its factory name, as a translation pairs it.
  The flat target profiles of the CRS310-8G+2S+ and the
  CCR2004-1G-12S+2XS are still offered beside the families, and
  describe the same ports; the CCR2004's carries its model's grade and
  source from the family (`vendor-doc`), the CRS310's its capture.  Not described, each for a reason its
  family's file gives: the CRS312-4C+8XG, CRS328-4C-20S-4S+ and
  CRS326-4C+20G+2Q+ (their combo ports), the CRS520-4XS-16XQ and
  CRS504-4XQ-OUT, the CCR2116-12G-4S+ (no MikroTik text read says
  which port is its management port), the CCR2004-16G-2S+PC and the
  CCR2004-1G-2XS-PCIe.

## See also

- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../../tests/fixtures/real/RESULTS.md`](../../tests/fixtures/real/RESULTS.md)
  — live certification state
- [`../../tests/fixtures/real/NOTICE.md`](../../tests/fixtures/real/NOTICE.md)
  — fixture provenance
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md)
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md)
