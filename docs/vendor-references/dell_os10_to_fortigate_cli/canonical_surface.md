# Dell OS10 → FortiGate: measured canonical surface

<!-- os10-management-plane -->
> **Update 2026-11-12 — OS10 reads and writes its management plane.**  This page was measured when the dell_os10 parser read no `ip domain-name`, `ip name-server`, `ntp server` or `logging server` line and its renderer wrote none.  It now reads each in its bare form and writes it (an NTP or syslog server as a host name or an address, at most three name servers, a value the form does not take left out under a `! review:` line), and the four keys are measured again: `domain` good (none of the 10 cells states one); `dns_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `ntp_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `syslog_servers` unsupported (dropped on 2, both sides empty on 8 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__fortigate_cli.yaml` holds the current one.

<!-- vrf-route-left-out -->
> **Update 2026-11-12 — a route of a VRF is left out of a FortiOS output under a review line.**  Up to 0.7.7 the FortiOS render wrote a route of another vendor's VRF as an entry of `config router static` (`static6`), a route of the global table, where it routed traffic the source routed in another VRF; the job was `partial` for the route's VRF and said nothing more.  It now writes `# review: static route <destination> is in VRF <name>, and the output puts nothing in a VRF; not written` in its place (FortiOS names a VRF by a number, `set vrf <0-251>`, which a VRF's name does not give).  On the committed inputs the 4 routes of a VRF, on 3 cells, are left out.  What follows about a route of a VRF on the FortiOS side describes the output before this change.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/dell_os10__fortigate_cli.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key dispositions were resolved through the audit's own `actual_disposition()` rather than inferred from the drift shape, so this file and the ratchet agree by construction.

- Fixture cells: **1**
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-09-21

> **No device-vendor documentation was consulted for this file.** Everything below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix` declarations and the measured mesh run. Where a disposition rests on a declaration rather than an observed round-trip, the YAML says so explicitly.

## Why the dispositions could not be written in advance

The binding constraint on this pair is not the capability matrices, it is `test_no_new_pair_declares_a_loss_it_never_observes`: a pair absent from `_UNEVIDENCED_BASELINE` is allowed **zero** fields that are declared lossy/unsupported but never observed to drift. So a field this corpus preserves on every cell must be `good` — hedging it to `lossy` fails the build exactly as under-declaring a real loss does. Every row below was measured first.

⚠️ **Thin source corpus.** `dell_os10` has no committed real-capture corpus — its OS10 captures carry live password hashes and are held out-of-tree — so this direction measures the synthetic kitchen-sink fixture only. Fields that fixture does not populate are recorded as trivially empty rather than claimed either way.

## Structural finding

Across the 1 cell, 14 source interface records produce 15 re-parsed records — the interface inventory is intact.

## Disposition summary

| Disposition | Fields |
|---|---|
| `good` | 12 |
| `lossy` | 19 |
| `unsupported` | 7 |
| `not_applicable` | 8 |

## Per-field measurement

`preserved` / `drifted` / `both-empty` are cell counts. A field with `drifted` 0 and `preserved` > 0 is `good` by rule. Some fields with `drifted` > 0 are **also** `good`, and that is not a loss being hidden: where a list parent drifted wholesale, the reconciler attributes that single structural event to one owner sub-field and collapses its siblings to `STRUCTURAL_ONLY`, so those siblings evidence no *independent* loss on this pair. Each such field's YAML note says so explicitly, and the parent-level drift stays recorded against the owner key.

| Field | Disposition | preserved | drifted | both-empty |
|---|---|---|---|---|
| `anycast_gateway_mac` | unsupported | 0 | 0 | 1 |
| `apply_groups` | good | 0 | 0 | 1 |
| `dhcp_servers` | not_applicable | 0 | 0 | 1 |
| `dns_servers` | not_applicable | 0 | 0 | 1 |
| `domain` | not_applicable | 0 | 0 | 1 |
| `evpn_type5_routes` | not_applicable | 0 | 0 | 1 |
| `group_content` | good | 0 | 0 | 1 |
| `hostname` | good | 1 | 0 | 0 |
| `interfaces[].description` | lossy | 0 | 1 | 0 |
| `interfaces[].enabled` | lossy | 0 | 1 | 0 |
| `interfaces[].interface_type` | lossy | 0 | 1 | 0 |
| `interfaces[].ipv4_addresses` | lossy | 0 | 1 | 0 |
| `interfaces[].ipv6_addresses` | lossy | 0 | 1 | 0 |
| `interfaces[].lag_member_of` | lossy | 0 | 1 | 0 |
| `interfaces[].mtu` | lossy | 0 | 1 | 0 |
| `interfaces[].name` | lossy | 0 | 1 | 0 |
| `interfaces[].vrrp_groups` | lossy | 0 | 1 | 0 |
| `lags` | good | 1 | 0 | 0 |
| `local_users` | lossy | 0 | 1 | 0 |
| `local_users[].hashed_password` | lossy | 0 | 1 | 0 |
| `local_users[].name` | good | 1 | 0 | 0 |
| `local_users[].role` | lossy | 0 | 1 | 0 |
| `ntp_servers` | not_applicable | 0 | 0 | 1 |
| `radius_servers` | not_applicable | 0 | 0 | 1 |
| `raw_sections` | good | 0 | 0 | 1 |
| `routing_instances` | lossy | 0 | 1 | 0 |
| `routing_instances[].description` | lossy | 0 | 1 | 0 |
| `routing_instances[].name` | lossy | 0 | 1 | 0 |
| `snmp.community` | good | 1 | 0 | 0 |
| `snmp.contact` | good | 1 | 0 | 0 |
| `snmp.location` | good | 1 | 0 | 0 |
| `snmp.trap_hosts` | good | 1 | 0 | 0 |
| `snmp.v3_users` | lossy | 0 | 1 | 0 |
| `static_routes` | lossy | 0 | 1 | 0 |
| `syslog_servers` | unsupported | 0 | 0 | 1 |
| `timezone` | unsupported | 0 | 0 | 1 |
| `vlans[].description` | good | 0 | 0 | 1 |
| `vlans[].id` | good | 1 | 0 | 0 |
| `vlans[].ipv4_addresses` | lossy | 0 | 1 | 0 |
| `vlans[].name` | lossy | 0 | 1 | 0 |
| `vlans[].tagged_ports` | unsupported | 0 | 1 | 0 |
| `vlans[].untagged_ports` | unsupported | 0 | 1 | 0 |
| `vxlan_vnis` | unsupported | 0 | 0 | 1 |
| `vxlan_vnis[].mcast_group` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vlan_id` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vni` | unsupported | 0 | 0 | 1 |

## Observed loss mechanisms

### `anycast_gateway_mac` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> System-wide anycast-gateway MAC parses-and-ignores in v1.  Schema exists on CanonicalIntent; wire-up scheduled for v0.2.0 Wave C.

### `interfaces[].description` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> Written as the interface's alias, or as its description where it is longer than the 25 characters an alias holds.  A description holds 255: a longer one is cut, under a comment line.

### `interfaces[].enabled` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].interface_type` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> FortiOS has no IANA ifType; read from 'set type' (physical, vlan, aggregate, redundant, loopback, tunnel) or the vlanid sub-setting, and otherwise inferred from the name's shape.

### `interfaces[].ipv4_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].ipv6_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].lag_member_of` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].mtu` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `interfaces[].vrrp_groups` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users` — lossy

<!-- account-goes-with-its-secret -->
> **Update 2026-10-20 — a refused secret now drops the whole account.**  Up to 0.7.7 the FortiOS render wrote such an account as an `edit` with its access profile and no `set password` -- an admin with no password.  Measured after the change: **4 of 6** local accounts arrive across the 3 cells that populate users; 2 are refused for a secret FortiOS cannot consume (2 SHA-512 crypt (`$6$`)), and the render writes a `review:` comment naming the account IN PLACE of the account.  Any statement below that such an account arrives without its password, or that the review comment sits inside it, describes the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__fortigate_cli.yaml`.

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].hashed_password` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].role` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `routing_instances` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `all 2 routing_instances dropped`

### `routing_instances[].description` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> The OS10 `ip vrf <name>` stanza carries no description line; the VRF renders, its description does not.

### `routing_instances[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `snmp.v3_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `static_routes` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `{"static_routes[0] {'destination': '0.0.0.0/0'}": {'vrf': {'source': 'management', 'target': ''}}, "static_routes[2] {'destination': '10.50.0.0/16'}": {'vrf': {'source': 'TENANT-A'`

### `syslog_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no logging/syslog config; intent.syslog_servers are dropped on migration.

### `timezone` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no clock/timezone stanza; intent.timezone is dropped on migration.

### `vlans[].ipv4_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `vlans[].tagged_ports` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> FortiOS binds a VLAN to a single parent child-interface; multi-port tagged membership (switchport's VLAN-centric twin) is dropped on render.

### `vlans[].untagged_ports` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> FortiOS binds a VLAN to a single parent child-interface; multi-port untagged membership (switchport's VLAN-centric twin) is dropped on render.

### `vxlan_vnis` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> VXLAN not modelled — FortiGate is a firewall codec.

### `vxlan_vnis[].vni` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> VXLAN not modelled — FortiGate is a firewall codec.
