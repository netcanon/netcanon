# Cisco NX-OS → Dell OS10

## Scenario

You run a data-centre fabric of Cisco Nexus leaves and are moving the
leaf layer to Dell PowerSwitch on OS10.  Each leaf has the same shape:
a few VLANs with their gateway addresses, LACP bonds down to servers,
routed /31 uplinks to the spines, a vPC pair, NTP and SNMP.  The two
grammars look alike line by line, and differ where it matters: port
numbering, how a trunk states its untagged VLAN, and the dual-homing
feature (vPC on NX-OS, VLT on OS10).

## What Netcanon does for you

**Translates:**

- `hostname` → `hostname`
- `vlan <id>` + `name` → OS10's `interface vlan<id>`, with the VLAN's
  name as its `description`
- VLAN interface addresses (`interface Vlan10` / `ip address`) →
  `interface vlan10` / `ip address`
- Port-channels and their LACP members (`channel-group <n> mode
  active`)
- Access ports (`switchport access vlan`) and trunks (`switchport
  trunk allowed vlan`, `switchport trunk native vlan`)
- Routed ports (`no switchport` + an address)
- Static routes, NTP servers, SNMP communities
- Interface names, by shape: `Ethernet1/49` → `ethernet1/1/49`,
  `Vlan10` → `vlan10`

**Deferred (Tier-3):**

- vPC (`feature vpc`, `vpc domain`) — listed by name, not translated.
  OS10's counterpart, VLT, is built by hand (below).
- Routing protocols (`router bgp`, `router ospf`) — listed by name;
  BGP is Tier 3 on both platforms, so a fabric underlay is re-created
  on the target.
- ACLs, QoS — see [`../CAPABILITIES.md`](../CAPABILITIES.md).

## Run the demo

```bash
netcanon demo --pair nxos__os10
# or, from a source checkout
python tools/demo.py --pair nxos__os10
```

The embedded leaf has two VLANs with their gateway addresses, a
server bond (`port-channel10`, member `Ethernet1/1`) that is a trunk
of VLANs 10 and 20 with native VLAN 10, an access port, a routed
uplink on `Ethernet1/49`, a default route, NTP, an SNMP community and
a vPC domain.  The plan endpoints call this job `completed`: every
NX-OS name in it has an OS10 name.

## The trunk's untagged VLAN — the headline difference

NX-OS states a trunk's untagged VLAN on a line of its own, and its
allowed list may name it:

```
interface port-channel10
  switchport mode trunk
  switchport trunk native vlan 10
  switchport trunk allowed vlan 10,20
```

OS10 states it as the trunk's **access** VLAN, and its allowed line
names the tagged VLANs only:

```
interface port-channel10
 switchport mode trunk
 switchport access vlan 10
 switchport trunk allowed vlan 20
```

Same port, same traffic: VLAN 10 untagged, VLAN 20 tagged.  Netcanon
holds one convention in its canonical model (a trunk's list is what it
carries, its native VLAN among them) and each codec writes its own
platform's form.

## Tier-3 boundary in this scenario

The demo's Tier-3 banner lists `feature vpc` and `vpc domain`.  A real
leaf adds its `router bgp` (or OSPF) underlay, and often EVPN, to that
list.  Neither is translated: they are the parts of a leaf that most
need a person who knows the fabric.

## Manual review checklist

Before applying the rendered OS10 config to a switch, verify:

- [ ] **vPC → VLT, by hand**: a `vlt-domain` with the peer's discovery
      interfaces and backup destination, and a `vlt-port-channel <n>`
      on each dual-homed bond.  Nothing in the output does this.
- [ ] **Routing protocols**: re-create the underlay (`router bgp` and
      its neighbours) on the target; it is in the Tier-3 banner, not
      the output.
- [ ] **Port numbering**: the translator maps names by shape
      (`Ethernet1/49` → `ethernet1/1/49`).  If the Dell model numbers
      its uplinks differently, or a port is broken out, declare both
      devices so ports pair by position, or set each port in the
      rename modal (`port_rename_map` in the API).
- [ ] **A trunk with no native VLAN line**: NX-OS gives it native
      VLAN 1.  Where the allowed list leaves VLAN 1 out, the trunk
      carries nothing untagged, and the OS10 output says `no
      switchport access vlan` under a `! review:` line — Dell's pages
      disagree on what that line leaves the port with.  Check what
      each such port is to carry untagged.
- [ ] **SNMP**: the community's NX-OS role is read as its access
      (`network-operator` is read-only, written `ro`).  Re-check any
      community that is in a role of your own.
- [ ] **What the output adds**: a `! Version` line and `ip vrf
      default`, which OS10 prints; NX-OS's `feature` lines have no
      line in the output.

## See also

- [`../vendors/cisco_nxos.md`](../vendors/cisco_nxos.md) — NX-OS
  codec reference
- [`../vendors/dell_os10.md`](../vendors/dell_os10.md) — OS10 codec
  reference, including VLT and the trunk's untagged VLAN
- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) — when the
  translation does not go cleanly for your input
- [`README.md`](README.md) — the other walkthroughs
