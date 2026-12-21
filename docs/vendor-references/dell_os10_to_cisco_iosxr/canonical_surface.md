# Dell OS10 → Cisco IOS-XR: measured canonical surface

<!-- a-vlans-address -->
> **Update 2026-12-21 — IOS XR gives an address held on a VLAN record.**  This page was measured when the cisco_iosxr renderer left out an address held on a VLAN record without a word and its matrix declared `/vlans/vlan/ipv4/address/ip` lossy.  Where a VLAN carries an address and no interface stands for it, the render gives the address in a `! review:` line, since IOS XR routes a VLAN on a BVI, which the codec does not make.  The path is still lossy.  No measurement of this pair moved: the interface the source states holds the address as well.  Sentences below that quote the old declaration describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__cisco_iosxr.yaml`.

<!-- iosxr-snmp -->
> **Update 2026-12-05 — IOS XR reads and writes SNMP.**  This page was measured when cisco_iosxr declared SNMP out of its v1 scope: its parser read no `snmp-server` line and its renderer wrote none, so the whole `snmp` object was dropped on this pair.  It now writes each community `RO` or `RW`, the location, the contact and each v1/v2c trap host as `snmp-server host <address> traps version 2c <community> udp-port 162`; a host sent SNMPv3 notifications, one with no community and one whose community is none of the device's are comment lines, and no SNMPv3 user is written.  On this pair's committed cells the communities, location and contact now arrive, and the trap host of one cell; a host sent SNMPv3 notifications is a comment line, and the SNMPv3 users do not arrive.  What the page says below of SNMP describes the codec before that change.

<!-- os10-management-plane -->
> **Update 2026-11-12 — OS10 reads and writes its management plane.**  This page was measured when the dell_os10 parser read no `ip domain-name`, `ip name-server`, `ntp server` or `logging server` line and its renderer wrote none.  It now reads each in its bare form and writes it (an NTP or syslog server as a host name or an address, at most three name servers, a value the form does not take left out under a `! review:` line), and the four keys are measured again: `domain` good (none of the 10 cells states one); `dns_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `ntp_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `syslog_servers` good (preserved on 2, both sides empty on 8 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__cisco_iosxr.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/dell_os10__cisco_iosxr.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key dispositions were resolved through the audit's own `actual_disposition()` rather than inferred from the drift shape, so this file and the ratchet agree by construction.

- Fixture cells: **1**
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-09-21

> **No device-vendor documentation was consulted for this file.** Everything below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix` declarations and the measured mesh run. Where a disposition rests on a declaration rather than an observed round-trip, the YAML says so explicitly.

## Why the dispositions could not be written in advance

The binding constraint on this pair is not the capability matrices, it is `test_no_new_pair_declares_a_loss_it_never_observes`: a pair absent from `_UNEVIDENCED_BASELINE` is allowed **zero** fields that are declared lossy/unsupported but never observed to drift. So a field this corpus preserves on every cell must be `good` — hedging it to `lossy` fails the build exactly as under-declaring a real loss does. Every row below was measured first.

⚠️ **Thin source corpus.** `dell_os10` has no committed real-capture corpus — its OS10 captures carry live password hashes and are held out-of-tree — so this direction measures the synthetic kitchen-sink fixture only. Fields that fixture does not populate are recorded as trivially empty rather than claimed either way.

## Structural finding

Across the 1 cell, 14 source interface records produce 14 re-parsed records — the interface inventory is intact.

## Disposition summary

| Disposition | Fields |
|---|---|
| `good` | 16 |
| `lossy` | 15 |
| `unsupported` | 9 |
| `not_applicable` | 6 |

## Per-field measurement

`preserved` / `drifted` / `both-empty` are cell counts. A field with `drifted` 0 and `preserved` > 0 is `good` by rule. Some fields with `drifted` > 0 are **also** `good`, and that is not a loss being hidden: where a list parent drifted wholesale, the reconciler attributes that single structural event to one owner sub-field and collapses its siblings to `STRUCTURAL_ONLY`, so those siblings evidence no *independent* loss on this pair. Each such field's YAML note says so explicitly, and the parent-level drift stays recorded against the owner key.

| Field | Disposition | preserved | drifted | both-empty |
|---|---|---|---|---|
| `anycast_gateway_mac` | unsupported | 0 | 0 | 1 |
| `apply_groups` | good | 0 | 0 | 1 |
| `dhcp_servers` | unsupported | 0 | 0 | 1 |
| `dns_servers` | not_applicable | 0 | 0 | 1 |
| `domain` | not_applicable | 0 | 0 | 1 |
| `evpn_type5_routes` | unsupported | 0 | 0 | 1 |
| `group_content` | good | 0 | 0 | 1 |
| `hostname` | good | 1 | 0 | 0 |
| `interfaces[].description` | good | 1 | 0 | 0 |
| `interfaces[].enabled` | good | 1 | 0 | 0 |
| `interfaces[].interface_type` | lossy | 0 | 1 | 0 |
| `interfaces[].ipv4_addresses` | good | 1 | 0 | 0 |
| `interfaces[].ipv6_addresses` | good | 1 | 0 | 0 |
| `interfaces[].lag_member_of` | lossy | 0 | 1 | 0 |
| `interfaces[].mtu` | good | 1 | 0 | 0 |
| `interfaces[].name` | good | 1 | 0 | 0 |
| `interfaces[].vrrp_groups` | unsupported | 0 | 1 | 0 |
| `lags` | lossy | 0 | 1 | 0 |
| `local_users` | lossy | 0 | 1 | 0 |
| `local_users[].hashed_password` | lossy | 0 | 1 | 0 |
| `local_users[].name` | good | 1 | 0 | 0 |
| `local_users[].role` | good | 1 | 0 | 0 |
| `ntp_servers` | not_applicable | 0 | 0 | 1 |
| `radius_servers` | unsupported | 0 | 0 | 1 |
| `raw_sections` | good | 0 | 0 | 1 |
| `routing_instances` | good | 1 | 0 | 0 |
| `routing_instances[].description` | good | 0 | 0 | 1 |
| `routing_instances[].name` | good | 1 | 0 | 0 |
| `snmp.community` | unsupported | 0 | 1 | 0 |
| `snmp.contact` | lossy | 0 | 1 | 0 |
| `snmp.location` | lossy | 0 | 1 | 0 |
| `snmp.trap_hosts` | lossy | 0 | 1 | 0 |
| `snmp.v3_users` | lossy | 0 | 1 | 0 |
| `static_routes` | good | 1 | 0 | 0 |
| `syslog_servers` | not_applicable | 0 | 0 | 1 |
| `timezone` | unsupported | 0 | 0 | 1 |
| `vlans[].description` | lossy | 0 | 1 | 0 |
| `vlans[].id` | lossy | 0 | 1 | 0 |
| `vlans[].ipv4_addresses` | lossy | 0 | 1 | 0 |
| `vlans[].name` | lossy | 0 | 1 | 0 |
| `vlans[].tagged_ports` | lossy | 0 | 1 | 0 |
| `vlans[].untagged_ports` | lossy | 0 | 1 | 0 |
| `vxlan_vnis` | unsupported | 0 | 0 | 1 |
| `vxlan_vnis[].mcast_group` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vlan_id` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vni` | unsupported | 0 | 0 | 1 |

## Observed loss mechanisms

### `anycast_gateway_mac` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Companion to the anycast virtual-gateway entries above: IOS-XR has no VARP / distributed-anycast-gateway grammar, so the chassis-wide anycast-gateway MAC is dropped on render. Previously undeclared (classify() fail-opened to supported) — Fable review MTX-3.

### `dhcp_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no DHCP server pool; intent.dhcp_servers are dropped on migration.

### `evpn_type5_routes` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> IOS-XR EVPN runs under top-level `l2vpn` + `evpn` + `bridge group` stanzas — grammatically distant from the IOS-XE / Arista / NX-OS EVPN model.  No canonical mapping in v1.

### `interfaces[].interface_type` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> CLI parser infers interface type from the name prefix (GigabitEthernet -> ethernetCsmacd, Loopback -> softwareLoopback, Bundle-Ether -> ieee8023adLag, MgmtEth -> ethernetCsmacd, tunnel-ip/te -> tunnel) but cannot detect every IANA type — sub-interfaces with vendor-specific encapsulation classify as 'other'.

### `interfaces[].lag_member_of` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].vrrp_groups` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> VRRP / FHRP redundancy groups are out of the v1 IOS-XR scope; the group is dropped on migration.

### `lags` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `{"lags[0] {'name': 'port-channel100'}": {'name': {'source': 'port-channel100', 'target': 'Bundle-Ether100'}}, "lags[1] {'name': 'port-channel200'}": {'name': {'source': 'port-chann`

### `local_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].hashed_password` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `radius_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no AAA radius-server config; RADIUS host is dropped on migration.

### `snmp.community` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> SNMP parse + render is out of the v1 XR scope.

### `snmp.contact` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `snmp.location` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `snmp.trap_hosts` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `snmp.v3_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `timezone` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no clock/timezone stanza; intent.timezone is dropped on migration.

### `vlans[].description` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OS10 carries exactly one human label for a VLAN — the SVI's `description` — and the render spends it on CanonicalVlan.name.  A separate canonical VLAN description has no second place to go and is dropped.

### `vlans[].id` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].ipv4_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> Renders VLAN SVI / management L3 only from a sibling interface stanza; an L3 address carried on the VLAN record itself (the Junos irb / Aruba SVI-on-VLAN shape, folded onto CanonicalVlan.ipv4_addresses) is dropped on render because this codec does not synthesize an SVI from the VLAN record. Declared lossy so validate_against surfaces the loss instead of reporting severity:ok (blind-audit 3ec11f3 T0-2).

### `vlans[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].tagged_ports` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].untagged_ports` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vxlan_vnis` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> IOS-XR VXLAN (NCS 5500 / 540 `nve` interfaces) is rare in the SP corpus; no canonical demand surfaced. Parse-and-ignore in v1.

### `vxlan_vnis[].vni` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> IOS-XR VXLAN (NCS 5500 / 540 `nve` interfaces) is rare in the SP corpus; no canonical demand surfaced. Parse-and-ignore in v1.
