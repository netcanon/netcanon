# Dell OS10 → AOS-CX: measured canonical surface

<!-- aoscx-trap-hosts -->
> **Update 2026-12-05 — AOS-CX reads and writes its trap hosts.**  This page was measured when aruba_aoscx declared `/snmp/trap-host` unsupported: its parser gave every `snmp-server host` line a row, and its renderer wrote no host line.  It now writes a host sent v1 / v2c traps `snmp-server host <address> trap version v2c community <community>`, with the community its source sends it, and a host sent SNMPv3 notifications `snmp-server host <address> trap version v3 user <user>` beside a user whose keys are at the host's level (HPE, AOS-CX SNMP/MIB Guide; the line states no level).  A host it cannot write (no community, not an IP address, another level, past the thirtieth) is a `!` comment line that says why, and the job is `partial`.  Every trap host this page says is dropped now arrives, but for a host line whose community is not known; the expectation file of this pair has the measured disposition.  What the page says below of trap hosts describes the codec before that change.

<!-- aoscx-port-under-a-name-it-cannot-read -->
> **Update 2026-12-03 — AOS-CX writes the VLANs of a port under a name it cannot read.**  This page was measured when the aruba_aoscx renderer wrote `no routing` and `vlan access` / `vlan trunk` only under a name it reads as a port or a LAG, so a port whose name this path carries through verbatim lost its VLAN membership.  It now writes them wherever the tree says the port switches and the port holds no address (a port that holds one as well stays routed, with its address), and the two keys are measured again: `vlans[].untagged_ports` good and `vlans[].tagged_ports` good (each preserved on all 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml` holds the current one.

<!-- os10-management-plane -->
> **Update 2026-11-12 — OS10 reads and writes its management plane.**  This page was measured when the dell_os10 parser read no `ip domain-name`, `ip name-server`, `ntp server` or `logging server` line and its renderer wrote none.  It now reads each in its bare form and writes it (an NTP or syslog server as a host name or an address, at most three name servers, a value the form does not take left out under a `! review:` line), and the four keys are measured again: `domain` unsupported (none of the 10 cells states one); `dns_servers` unsupported (dropped on 3, both sides empty on 7 of 10 cells); `ntp_servers` unsupported (dropped on 3, both sides empty on 7 of 10 cells); `syslog_servers` unsupported (dropped on 2, both sides empty on 8 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml` holds the current one.

<!-- an-aoscx-route-keeps-its-vrf -->
> **Update 2026-11-12 — a route of a VRF is written, and an AOS-CX `vrf <name>` after a next hop is read.**  The AOS-CX render left out every route of a VRF, its parser read past the `vrf <name>` the switch prints after a route's next hop, and its matrix declared `/routing/static-route/vrf` unsupported.  It now writes `ip route <destination> <next hop> [distance <n>] [vrf <name>]`, reads the line back, and declares the path supported.  On this pair every cell that has a route now preserves it, and `static_routes` is `good`.  Sentences below that quote the unsupported declaration, or say that a route of a VRF vanishes, describe the codec before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml`.

> **Update 2026-10-20 — the AOS-CX render now writes a VLAN interface for an address held on a VLAN record, and its matrix no longer declares `/vlans/vlan/ipv4/address/ip` lossy.**  Where a VLAN carries an address and the tree has no interface for it in any spelling, the render writes `interface vlan <N>` for it (`synthesize_svis_from_vlan_l3`).  No measurement of this pair moved: every VLAN of it that carries an address already has an interface of its own, so nothing is written beside it.  The VLAN-record list still measures empty on this path, which translates no name: the render writes `interface vlan700` as it stands and the AOS-CX parser does not fold an interface of that name onto VLAN 700.  With port names translated, as the API and the demo do, the interface is `vlan 700` and every such address folds back onto its VLAN.  Sentences below that quote the lossy declaration, or say the render never writes an SVI from the VLAN record, describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml`.

<!-- aoscx-management-plane -->
> **Update 2026-11-20 — AOS-CX reads and writes its domain, resolvers and time servers.**  This page was measured when the aruba_aoscx renderer wrote no `ip dns domain-name`, `ip dns server-address` or `ntp server` line.  It now writes each (six resolvers and eight time servers at most, a value AOS-CX does not take left out under a `! review:` line), and the three keys are measured again: `domain` good (none of the 10 cells states one); `dns_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `ntp_servers` good (preserved on 3, both sides empty on 7 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/dell_os10__aruba_aoscx.yaml`.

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
| `good` | 18 |
| `lossy` | 12 |
| `unsupported` | 10 |
| `not_applicable` | 6 |

## Per-field measurement

`preserved` / `drifted` / `both-empty` are cell counts. A field with `drifted` 0 and `preserved` > 0 is `good` by rule. Some fields with `drifted` > 0 are **also** `good`, and that is not a loss being hidden: where a list parent drifted wholesale, the reconciler attributes that single structural event to one owner sub-field and collapses its siblings to `STRUCTURAL_ONLY`, so those siblings evidence no *independent* loss on this pair. Each such field's YAML note says so explicitly, and the parent-level drift stays recorded against the owner key.

| Field | Disposition | preserved | drifted | both-empty |
|---|---|---|---|---|
| `anycast_gateway_mac` | not_applicable | 0 | 0 | 1 |
| `apply_groups` | good | 0 | 0 | 1 |
| `dhcp_servers` | unsupported | 0 | 0 | 1 |
| `dns_servers` | unsupported | 0 | 0 | 1 |
| `domain` | unsupported | 0 | 0 | 1 |
| `evpn_type5_routes` | not_applicable | 0 | 0 | 1 |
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
| `local_users[].name` | lossy | 0 | 1 | 0 |
| `local_users[].role` | lossy | 0 | 1 | 0 |
| `ntp_servers` | unsupported | 0 | 0 | 1 |
| `radius_servers` | unsupported | 0 | 0 | 1 |
| `raw_sections` | good | 0 | 0 | 1 |
| `routing_instances` | good | 1 | 0 | 0 |
| `routing_instances[].description` | unsupported | 0 | 0 | 1 |
| `routing_instances[].name` | good | 1 | 0 | 0 |
| `snmp.community` | good | 1 | 0 | 0 |
| `snmp.contact` | good | 1 | 0 | 0 |
| `snmp.location` | good | 1 | 0 | 0 |
| `snmp.trap_hosts` | unsupported | 0 | 1 | 0 |
| `snmp.v3_users` | lossy | 0 | 1 | 0 |
| `static_routes` | lossy | 0 | 1 | 0 |
| `syslog_servers` | unsupported | 0 | 0 | 1 |
| `timezone` | unsupported | 0 | 0 | 1 |
| `vlans[].description` | good | 0 | 0 | 1 |
| `vlans[].id` | good | 1 | 0 | 0 |
| `vlans[].ipv4_addresses` | lossy | 0 | 1 | 0 |
| `vlans[].name` | good | 1 | 0 | 0 |
| `vlans[].tagged_ports` | lossy | 0 | 1 | 0 |
| `vlans[].untagged_ports` | lossy | 0 | 1 | 0 |
| `vxlan_vnis` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].mcast_group` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vlan_id` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vni` | not_applicable | 0 | 0 | 1 |

## Observed loss mechanisms

### `dhcp_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no DHCP server pool; intent.dhcp_servers are dropped on migration.

### `dns_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no name-server config; intent.dns_servers are dropped on migration.

### `domain` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no system domain-name; intent.domain is dropped on migration.

### `interfaces[].interface_type` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> AOS-CX declares no IANA ifType; the codec infers it from the interface-name shape (`1/1/1` -> ethernetCsmacd, `vlan N` -> l3ipvlan, `lag N` -> ieee8023adLag, `loopback N` -> softwareLoopback, `mgmt` -> ethernetCsmacd, `vxlan N` -> tunnel).  Inference is best-effort and may not catch every IANA type.

### `interfaces[].lag_member_of` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].vrrp_groups` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> AOS-CX VRRP (`vrrp <vrid> address-family` under an SVI) is a later phase; the `active-gateway` anycast surface (the VSX/EVPN distributed gateway) IS supported.

### `lags` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `{"lags[0] {'name': 'port-channel100'}": {'mode': {'source': 'active', 'target': 'static'}, 'name': {'source': 'port-channel100', 'target': 'lag 100'}}, "lags[1] {'name': 'port-chan`

### `local_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].hashed_password` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].role` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `ntp_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no NTP config; intent.ntp_servers are dropped on migration.

### `radius_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no AAA radius-server config; RADIUS host is dropped on migration.

### `routing_instances[].description` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> The AOS-CX `vrf <name>` stanza is a bare name in v1; VRF descriptions / RD / route-target live under the deferred `evpn` / `router bgp` blocks.

### `snmp.trap_hosts` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> The `snmp-server host <ip> trap version ... community ...` trap-receiver grammar is deferred; v2c community + system-location / system-contact + v3 USM users are supported.

### `snmp.v3_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `static_routes` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `count drift: 3 → 1 (static_routes)`

### `syslog_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no logging/syslog config; intent.syslog_servers are dropped on migration.

### `timezone` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no clock/timezone stanza; intent.timezone is dropped on migration.

### `vlans[].ipv4_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> Renders VLAN SVI / management L3 only from a sibling interface stanza; an L3 address carried on the VLAN record itself (the Junos irb / Aruba SVI-on-VLAN shape, folded onto CanonicalVlan.ipv4_addresses) is dropped on render because this codec does not synthesize an SVI from the VLAN record. Declared lossy so validate_against surfaces the loss instead of reporting severity:ok (blind-audit 3ec11f3 T0-2).

### `vlans[].tagged_ports` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].untagged_ports` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).
