# Fortinet FortiGate → MikroTik RouterOS

## Scenario

You operate a fleet of FortiGate appliances (FG-100E, 70G branch, etc.)
in branch sites and you're migrating to MikroTik RouterOS for cost
reasons.  The shared-network-function subset — DNS, interfaces, DHCP
pools, static routes — should translate.  The FortiGate-flagship
surfaces (firewall, NAT, IPsec, SD-WAN, UTM) are explicitly out of
scope and you'll handle those separately.

## What Netcanon does for you

**Translates:**

- `config system global / set hostname` → `/system identity`
- `config system dns / set primary` → `/ip dns`
- `config system global / set timezone` → `/system clock` (where the
  FortiOS config states the zone by its tz-database name)
- `config system interface / edit <port> / set ip <addr> <mask>`
  → `/interface ethernet` + `/ip address`
- `config system dhcp server` → `/ip pool` + `/ip dhcp-server` on
  the pool's interface, with its lease time +
  `/ip dhcp-server network`
- VLAN sub-interfaces (`config system interface / edit "VL_10" /
  set type vlan / set vlanid 10 / set interface "internal1"`) →
  `/interface vlan` with parent binding
- Static routes (`config router static`) → `/ip route`

**Deferred (Tier-3):**

- **Firewall policy table** — `config firewall policy`, the zone-pair /
  interface-pair stateful policy that's FortiGate's primary semantic
- **NAT** — VIPs (`config firewall vip`), IP pools, central-NAT
- **IPsec VPN** — `config vpn ipsec phase1-interface` /
  `phase2-interface`
- **SSL-VPN** — `config vpn ssl settings`, portal config
- **UTM profiles** — web-filter, antivirus, IPS, application-control
- **SD-WAN** — health-check, SLA, performance-SLA rules
- **FortiGuard categories** — license-bound URL category lists

If firewall translation is your primary need, see
[`../COMPARISON.md`](../COMPARISON.md) for Capirca / Aerleon.

## Run the demo

```bash
python tools/demo.py --pair fortigate__mikrotik
```

The embedded scenario covers system global (hostname), system dns,
two interfaces (`internal1`, `internal2`), and a DHCP server pool —
plus a `config firewall policy` block that is deliberately NOT
translated: the demo output ends by listing it under "Tier-3 sections
detected but NOT translated", so you see the refusal working before
you ever feed it a real config.

**The job is `partial`, on purpose.**  The policy is in force on the
FortiGate and in no output, so what it held back may pass on the
MikroTik.  The demo prints the job's own sentence for it at the end, and
the API and the migrate page give the same status.  A FortiGate with a
policy is `partial` onto every target, until you have written the rules
there.  (Up to 0.9.0 the job said `completed`.)

## Tier-3 boundary in this scenario

Most of a FortiGate config is Tier-3.  A real-world FortiGate backup
typically splits into:

- A small fraction of Tier-1/2 (interfaces, VLANs, DHCP, DNS, basic
  routes, RADIUS, SNMP) — Netcanon translates this
- The bulk Tier-3 (firewall policies, NAT, VPN, UTM, SD-WAN) —
  Netcanon's parser surfaces these via the migrate-page Tier-3
  banner but does NOT auto-render them

That's the matrix-honesty discipline working as designed: the
operator sees explicitly what didn't translate, with a count and the
section names, rather than getting silently-truncated output.

The embedded demo scenario now exercises exactly this split: its
`config firewall policy` stanza is detected, listed and counted, and
holds the job, while the
system/interface/DHCP surfaces translate — the same behaviour you
will see on a real backup, at miniature scale.

## Manual review checklist

Before deploying the rendered RouterOS config to a real MikroTik
device, verify:

- [ ] **Port naming**: FortiGate's `internal1` / `wan1` / `port5`
      become opaque port names in RouterOS.  RouterOS's renamed-port
      preservation feature lets you use meaningful names like
      "Uplink-WAN" via `set [ find default-name=ether1 ] name=...` —
      verify the mapping makes sense for your hardware.  A port your
      FortiGate lists as a port of a hardware switch (`config system
      virtual-switch`) gets such a name too, and the job warns beside
      it that the switch membership does not go with it.  The demo's
      `internal1` and `internal2` are routed ports, each with an
      address of its own, and draw no such warning.  ⚠️ Up to 0.8.2
      they drew it by their names alone; the output was the same.
- [ ] **DHCP pool ranges**: FortiGate's
      `config ip-range / edit 1 / set start-ip / set end-ip` form
      translates to RouterOS's `/ip pool` ranges; verify the
      start/end IPs align with your existing DHCP plan.
- [ ] **DHCP server**: each pool is served by an `/ip dhcp-server`
      on the interface the FortiGate server was on, with its lease
      time (the demo's pool: `interface=ether1 lease-time=7d`, the
      FortiGate default of a week).  ⚠️ Up to 0.7.7 no
      `/ip dhcp-server` line was written, so the pool was bound to no
      interface and served nobody: a device migrated with an earlier
      version needs that line added by hand.
- [ ] **DNS servers**: the FortiGate `set primary` / `set secondary`
      resolvers are written `/ip dns set servers=...`.  ⚠️ Up to 0.7.7
      they were written under `/system dns`, which RouterOS does not
      have: a device migrated with an earlier version needs its DNS
      servers set in `/ip dns` by hand.
- [ ] **VLAN sub-interface naming**: FortiGate `VL_10` →
      `/interface vlan` (default-named); rename if you have a
      naming convention.
- [ ] **NO firewall policy** — RouterOS has its own firewall model.
      Plan to author the firewall rules natively in RouterOS
      (`/ip firewall filter` / `nat` / `mangle`) since FortiGate's
      zone-based stateful policy doesn't translate cross-vendor.
- [ ] **NO NAT** — same.  Native RouterOS NAT design.
- [ ] **License-bound features (FortiGuard, IPS, web-filter)** —
      FortiGate-only.  Replace with RouterOS-native equivalents
      (DNS-based filtering, custom firewall rules) or offload to
      external appliances.

## See also

- [FortiGate vendor page](../vendors/fortigate.md)
- [MikroTik RouterOS vendor page](../vendors/mikrotik_routeros.md)
- [`../CAPABILITIES.md`](../CAPABILITIES.md)
- [`../COMPARISON.md`](../COMPARISON.md) — Capirca / Aerleon for
  firewall ACL translation
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md)
