# Dell OS10 → Cisco NX-OS: measured canonical surface

<!-- fhrp-protocol-said -->
> **Update 2026-12-22 — a group written as another protocol is said.**  The NX-OS render writes every first-hop redundancy group as HSRP, and the OS10 render every group as VRRP, as this page says; each now writes a `! review:` line in a group of another protocol that says so, and the job says it in a warning and is `partial`.  The quoted matrix reasons below predate that change.  No parse moves: both parsers skip the line.

<!-- os10-management-plane -->
> **Update 2026-11-12 — OS10 reads and writes its management plane.**  This page was measured when the dell_os10 parser read no `ip domain-name`, `ip name-server`, `ntp server` or `logging server` line and its renderer wrote none.  It now reads each in its bare form and writes it (an NTP or syslog server as a host name or an address, at most three name servers, a value the form does not take left out under a `! review:` line), and the four keys are measured again: `domain` good (none of the 10 cells states one); `dns_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `ntp_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `syslog_servers` good (preserved on 2, both sides empty on 8 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__cisco_nxos.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/dell_os10__cisco_nxos.yaml`.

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
| `good` | 27 |
| `lossy` | 6 |
| `unsupported` | 3 |
| `not_applicable` | 10 |

## Per-field measurement

`preserved` / `drifted` / `both-empty` are cell counts. A field with `drifted` 0 and `preserved` > 0 is `good` by rule. Some fields with `drifted` > 0 are **also** `good`, and that is not a loss being hidden: where a list parent drifted wholesale, the reconciler attributes that single structural event to one owner sub-field and collapses its siblings to `STRUCTURAL_ONLY`, so those siblings evidence no *independent* loss on this pair. Each such field's YAML note says so explicitly, and the parent-level drift stays recorded against the owner key.

| Field | Disposition | preserved | drifted | both-empty |
|---|---|---|---|---|
| `anycast_gateway_mac` | not_applicable | 0 | 0 | 1 |
| `apply_groups` | good | 0 | 0 | 1 |
| `dhcp_servers` | unsupported | 0 | 0 | 1 |
| `dns_servers` | not_applicable | 0 | 0 | 1 |
| `domain` | not_applicable | 0 | 0 | 1 |
| `evpn_type5_routes` | not_applicable | 0 | 0 | 1 |
| `group_content` | good | 0 | 0 | 1 |
| `hostname` | good | 1 | 0 | 0 |
| `interfaces[].description` | good | 1 | 0 | 0 |
| `interfaces[].enabled` | good | 1 | 0 | 0 |
| `interfaces[].interface_type` | good | 1 | 0 | 0 |
| `interfaces[].ipv4_addresses` | good | 1 | 0 | 0 |
| `interfaces[].ipv6_addresses` | good | 1 | 0 | 0 |
| `interfaces[].lag_member_of` | good | 1 | 0 | 0 |
| `interfaces[].mtu` | good | 1 | 0 | 0 |
| `interfaces[].name` | good | 1 | 0 | 0 |
| `interfaces[].vrrp_groups` | lossy | 0 | 1 | 0 |
| `lags` | good | 1 | 0 | 0 |
| `local_users` | lossy | 0 | 1 | 0 |
| `local_users[].hashed_password` | lossy | 0 | 1 | 0 |
| `local_users[].name` | lossy | 0 | 1 | 0 |
| `local_users[].role` | lossy | 0 | 1 | 0 |
| `ntp_servers` | not_applicable | 0 | 0 | 1 |
| `radius_servers` | unsupported | 0 | 0 | 1 |
| `raw_sections` | good | 0 | 0 | 1 |
| `routing_instances` | good | 1 | 0 | 0 |
| `routing_instances[].description` | good | 0 | 0 | 1 |
| `routing_instances[].name` | good | 1 | 0 | 0 |
| `snmp.community` | good | 1 | 0 | 0 |
| `snmp.contact` | good | 1 | 0 | 0 |
| `snmp.location` | good | 1 | 0 | 0 |
| `snmp.trap_hosts` | good | 1 | 0 | 0 |
| `snmp.v3_users` | lossy | 0 | 1 | 0 |
| `static_routes` | good | 1 | 0 | 0 |
| `syslog_servers` | not_applicable | 0 | 0 | 1 |
| `timezone` | unsupported | 0 | 0 | 1 |
| `vlans[].description` | good | 0 | 0 | 1 |
| `vlans[].id` | good | 1 | 0 | 0 |
| `vlans[].ipv4_addresses` | good | 1 | 0 | 0 |
| `vlans[].name` | good | 1 | 0 | 0 |
| `vlans[].tagged_ports` | good | 1 | 0 | 0 |
| `vlans[].untagged_ports` | good | 1 | 0 | 0 |
| `vxlan_vnis` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].mcast_group` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vlan_id` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vni` | not_applicable | 0 | 0 | 1 |

## Observed loss mechanisms

### `dhcp_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no DHCP server pool; intent.dhcp_servers are dropped on migration.

### `interfaces[].vrrp_groups` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> NX-OS expresses FHRP as HSRP (`interface VlanN / hsrp N / ip <vip> / priority / preempt`).  The codec renders EVERY CanonicalVRRPGroup as an `hsrp` block regardless of the source `mode` discriminator, so a cross-vendor VRRP / CARP group normalises to HSRP on NX-OS — the operator's redundancy intent for the virtual IP survives, but the wire protocol changes.  Same-vendor HSRP round-trips losslessly.  Sub-second timers, virtual-MAC, and track objects are not modelled in v1.

### `local_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].hashed_password` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].role` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `radius_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no AAA radius-server config; RADIUS host is dropped on migration.

### `snmp.v3_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `timezone` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no clock/timezone stanza; intent.timezone is dropped on migration.
