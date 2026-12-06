# Aruba AOS-S -> Cisco NX-OS: measured canonical surface

> **Update 2026-12-06 — an AOS-S DHCP client is read, and NX-OS writes none.**  The AOS-S parser reads `ip address dhcp-bootp` in a VLAN now, and gives the VLAN its `Vlan<N>` interface for it; this page was measured when it did not, so no record held a DHCP client.  The NX-OS codec writes none and declares `/interfaces/interface/dhcp-client` lossy: the 2930M fixture's VLANs 1, 2 and 10 come out as `interface Vlan<N>` with no address, and the job lists the path as lossy.  The pair's `interfaces[].dhcp_client` row is lossy, and what is said below of `dhcp_client` being preserved on every cell is no longer so.

<!-- aoss-management-plane -->
> **Update 2026-11-13 — AOS-S reads and writes its management plane.**  This page was measured when the aruba_aoss parser read each `ip dns server-address` and `sntp server` line whatever its priority and whether or not the switch polled the server, and read no `ip dns domain-name`, `ntp server` or `logging` line, and when its renderer wrote every resolver and time server at priority 1 with no `sntp unicast`.  It now reads the domain, the resolvers by priority, the time servers the switch polls and up to six syslog servers, and writes each in the form the switch takes (a resolver or time server given by a name or after the third, and a syslog server that is no IPv4 address or after the sixth, left out under a `; review:` line, the job `partial`); the four keys are measured again: `domain` good (preserved on 1, both sides empty on 6 of 7 cells); `dns_servers` good (preserved on 3, both sides empty on 4 of 7 cells); `ntp_servers` good (preserved on 3, both sides empty on 4 of 7 cells); `syslog_servers` good (preserved on 2, both sides empty on 5 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_nxos.yaml` holds the current one.

> **Update 2026-11-05 — an AOS-S switch's own DHCP server is now read.**  This page was written when the aruba_aoss parser read no `dhcp-server pool` and took AOS-S for a relay platform with no pool to translate.  AOS-S runs a DHCP server of its own (HPE's AOS-S 16.11 Management and Configuration Guide: a `dhcp-server pool`, served on a VLAN that states `dhcp-server`, once `dhcp-server enable` is set), and the parser now reads each pool of a server that is enabled: onto the `Vlan<N>` whose subnet is its network (no interface for a pool of relayed clients), with its network, range, default router, DNS servers, domain name and lease.  A server that is not enabled, a pool that is incomplete, and what the canonical pool has no place for (a second range or router, a static binding, an option) are rows of the sections not translated.  Of the committed inputs, `hpe_community_2930f_wc1610_dhcp_server.cfg` holds 3 pools and the others none.  NX-OS renders no pool, so the 3 pools are dropped: the `dhcp_servers` row below is now drifted on 1 cell and empty on both sides on 6, and what is said here of a source with no DHCP-server surface is no longer so.

> **Update 2026-10-20 — the NX-OS render now writes a VLAN interface for an address held on a VLAN record, and its matrix no longer declares `/vlans/vlan/ipv4/address/ip` lossy.**  Where a VLAN carries an address and the tree has no interface for it in any spelling, the render writes `interface Vlan<N>` for it (`synthesize_svis_from_vlan_l3`).  No measurement of this pair moved: the AOS-S parser emits a `Vlan<N>` interface beside each VLAN that carries an address, so nothing is written beside it, and the address is preserved as before.  Sentences below that quote the lossy declaration, or say the render never writes an SVI from the VLAN record, describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_nxos.yaml`.

> **Update 2026-10-12 — the interface counts in this document have changed, and so has everything said here about VLAN port membership and about the kitchen sink's second LAG.**  The AOS-S parser now gives an interface record to every port a VLAN's `untagged` / `tagged` list or a `trunk` line names.  It used to make one only for an `interface` stanza, and a switch's own config has a stanza only for a port with a setting of its own — so most ports of a real capture had no record, and a target that writes a port's VLANs and its LAG from the port's record had no line for them.  After the change the source trees hold several times the interface records, and every one comes back.  `vlans[].tagged_ports` and `vlans[].untagged_ports` are preserved whole on every cell that populates them — every member token, where few came back — and both keys are now `good`.  `lags`: every bundle arrives, the kitchen sink's `trk2` (members `A3`, `A4`) among them; what still drifts is the name, `trk<N>` -> `port-channel<N>`.  `interfaces[].interface_type` drifts on every cell that populates interfaces, for every record that is a port or a LAG (an SVI keeps its type).  Any statement below that a VLAN's member list comes back short, that membership survives only for a port that already has an interface record, that `trk2` vanishes, or that counts interface records or member tokens, describes the trees before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_nxos.yaml`.

<!-- secret-gate-461 -->
> **Update 2026-09-15 (#461) — the local-user behaviour described in this document has changed.**  The NX-OS render now calls the shared `is_migratable()` gate.  Measured after the change: **1 of 5** local accounts now arrive across the 3 cells that populate users. 4 are refused for a secret NX-OS cannot consume (4 AOS-S `sha1:` digest): the render emits a `review:` comment naming the account and no user entry. Surviving secrets are re-wrapped into the target's native form (1 plaintext password as `password 0`); the credential itself is unchanged.  Any statement below that a secret is carried verbatim, or rendered behind `password 0`, the NX-OS cleartext marker, describes the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_nxos.yaml`.

Source: `netcanon/migration/codecs/aruba_aoss/codec.py` and
`netcanon/migration/codecs/cisco_nxos/codec.py` (`CapabilityMatrix`), joined
against a full in-process `tools/run_full_mesh.py` pass over the committed
fixture corpus.
Retrieved: 2026-08-20

7 fixture cells (6 real AOS-S captures under `tests/fixtures/real/aruba_aoss/`
plus the synthetic `tests/fixtures/synthetic/aruba_aoss/kitchen_sink.cfg`);
**0 render errors, 0 re-parse errors**.

The pair is asymmetric by device class. `aruba_aoss` declares a campus access
switch (L2 + basic L3, no VRF / VXLAN / EVPN / DHCP-server surface);
`cisco_nxos` declares a DC leaf/spine. Nearly all of the NX-OS-only fabric
surface is therefore *structurally absent on the source* rather than dropped
by the target — those rows are `not_applicable`, not `unsupported`. The real
losses on this direction are concentrated in three places: VLAN port
membership, LAG bundles whose members are not themselves interface records,
and the administrative privilege of local users.

The mesh path is a bare `parse -> render -> parse`
(`tools/run_full_mesh.process_cell`): no port-name translation and no
overrides. It scores PRESERVATION of canonical content, not target-syntax
validity.

## Per-field measurement (7 cells)

| field | preserved | drifted | untested | what drifts |
|---|---:|---:|---:|---|
| `hostname` | 7 | 0 | 0 | — |
| `dns_servers` | 3 | 0 | 4 | — |
| `ntp_servers` | 1 | 0 | 6 | — |
| `static_routes` | 5 | 0 | 2 | — |
| `snmp` | 6 | 0 | 1 | — |
| `vlans` | 2 | 5 | 0 | `untagged_ports`, `tagged_ports` |
| `interfaces` | 1 | 4 | 2 | `interface_type`, `lag_member_of` |
| `local_users` | 0 | 3 | 4 | `privilege_level` |
| `lags` | 0 | 2 | 5 | `name`; one whole record dropped |
| `radius_servers` | 0 | 1 | 6 | whole record — all servers dropped |
| `domain` | 0 | 0 | 7 | — |
| `timezone` | 0 | 0 | 7 | — |
| `syslog_servers` | 0 | 0 | 7 | — |
| `dhcp_servers` | 0 | 0 | 7 | — |
| `vxlan_vnis` | 0 | 0 | 7 | — |
| `evpn_type5_routes` | 0 | 0 | 7 | — |
| `routing_instances` | 0 | 0 | 7 | — |
| `raw_sections` | 0 | 0 | 7 | — |
| `apply_groups` | 0 | 0 | 7 | — |
| `group_content` | 0 | 0 | 7 | — |
| `anycast_gateway_mac` | 0 | 0 | 7 | — |

"untested" is the reconciler's `trivially_preserved`: both sides carry no data
on the field, so the cell cannot validate any disposition claim.

## Per-sub-field measurement (the keys the YAML actually declares)

Resolved through `run_phase4_reconciliation.actual_disposition`, i.e. exactly
what the Phase-4 reconciler will compare each YAML key against. `pres` /
`drift` / `triv` are counts of the 7 cells.

| key | pres | drift | triv |
|---|---:|---:|---:|
| `interfaces[].name` | 5 | 0 | 2 |
| `interfaces[].description` | 5 | 0 | 2 |
| `interfaces[].enabled` | 5 | 0 | 2 |
| `interfaces[].dhcp_client` | 5 | 0 | 2 |
| `interfaces[].ipv4_addresses` | 4 | 0 | 3 |
| `interfaces[].switchport_mode` | 4 | 0 | 3 |
| `interfaces[].access_vlan` | 4 | 0 | 3 |
| `interfaces[].trunk_allowed_vlans` | 3 | 0 | 4 |
| `interfaces[].trunk_native_vlan` | 1 | 0 | 6 |
| `interfaces[].ipv6_addresses` | 1 | 0 | 6 |
| `interfaces[].interface_type` | 1 | **4** | 2 |
| `interfaces[].lag_member_of` | 0 | **2** | 5 |
| `interfaces[].mtu` | 0 | 0 | 7 |
| `interfaces[].dot1q_vlan` | 0 | 0 | 7 |
| `interfaces[].voice_vlan` | 0 | 0 | 7 |
| `interfaces[].vrf` | 0 | 0 | 7 |
| `vlans[].id` | 7 | 0 | 0 |
| `vlans[].name` | 6 | 0 | 1 |
| `vlans[].ipv4_addresses` | 4 | 0 | 3 |
| `vlans[].tagged_ports` | 2 | **3** | 2 |
| `vlans[].untagged_ports` | 1 | **5** | 1 |
| `vlans[].description` | 0 | 0 | 7 |
| `snmp.community` / `.location` / `.contact` / `.trap_hosts` / `.v3_users` | 6 | 0 | 1 |
| `local_users[].name` | 3 | 0 | 4 |
| `local_users[].hashed_password` | 3 | 0 | 4 |
| `local_users[].role` | 3 | 0 | 4 |
| `local_users[].privilege_level` | 0 | **3** | 4 |
| `lags` (whole record) | 0 | **2** | 5 |
| `radius_servers` (whole record) | 0 | **1** | 6 |
| `static_routes` (whole record) | 5 | 0 | 2 |

Every sub-field not listed above as drifting is preserved on every cell that
exercises it. Six keys carry a real, observed loss:
`interfaces[].interface_type`, `interfaces[].lag_member_of`,
`vlans[].tagged_ports`, `vlans[].untagged_ports`, `lags`,
`local_users[].privilege_level`; plus `radius_servers`, where the record does
not survive at all.

## Mechanisms behind each observed loss

* **`vlans[].untagged_ports` / `vlans[].tagged_ports`** — the largest loss on
  this pair. AOS-S membership is VLAN-centric (`vlan 2 / untagged 1-24 /
  tagged 45-48`) and lands directly on the canonical VLAN record. The NX-OS
  render emits `vlan <id> / name <name>` plus the SVIs, and expresses port
  membership ONLY as per-interface `switchport access vlan N` /
  `switchport trunk allowed vlan ...` lines. Membership therefore survives
  only for a port that has a `CanonicalInterface` record — which, when this
  was measured, was a port with an `interface` stanza of its own.
  Everything else was dropped. Measured on
  `hpe_community_2930f_wc1607_intervlan.cfg`: 12 VLANs re-render with **every**
  tagged/untagged list emptied except a single port on VLAN 2. On
  `hpe_community_2920_wb1608_dhcp_snooping.cfg` VLAN 1 goes from 48 untagged
  ports to 8. On the kitchen sink, VLAN 10 goes from 12 untagged ports to 1.
* **`lags`** — the NX-OS render emits NO `interface port-channel<N>` stanza; a
  bundle exists on the target only as `channel-group <N> mode <mode>` lines on
  its member interfaces. So (a) the bundle name is reconstructed on re-parse as
  `port-channel<N>` from an AOS-S `trk<N>` — a vendor-correct rename that the
  reconciler's LAG canonicalisation does NOT absorb here, because the
  re-parsed token is lower-case `port-channel1` and `_LAG_NAME_RE` only accepts
  `Po` / `Port-channel` / `Port-Channel`; and (b) a LAG whose members are not
  themselves interface records leaves no trace at all. Measured on the kitchen
  sink: `trk1` (members `23`, `24`, both interface records) survives as
  `port-channel1` with members and LACP mode intact, while `trk2` (members
  `A3`, `A4`, which have no interface record) vanishes entirely — `lags` count
  drift 2 -> 1.
* **`interfaces[].lag_member_of`** — same root cause, seen from the member
  side: `trk1` -> `port-channel1` on the two member ports of the kitchen sink
  and on `aruba_central_5memberstack_rendered.cfg`. The membership relation
  survives; the operator-facing bundle name does not.
* **`interfaces[].interface_type`** — NX-OS infers the IANA ifType from the
  interface-name prefix (`Ethernet` -> `ethernetCsmacd`, `Vlan` -> `l3ipvlan`,
  `port-channel` -> `ieee8023adLag`, ...). AOS-S port names are bare numerics
  or module-lettered (`1`, `1/1`, `A1`), so the inference falls through:
  `ianaift:ethernetCsmacd` -> `ianaift:other` on every physical port (49 of 49
  records on the 5-member stack). The one cell that preserves the field,
  `hpe_community_2930f_wc1610_dhcp_server.cfg`, carries only SVIs, whose
  `Vlan<N>` names the NX-OS inference does recognise.
* **`local_users[].privilege_level`** — 15 -> 1 on every AOS-S manager account
  (4 records across 3 cells). The NX-OS codec derives the numeric privilege
  from the named role, mapping `network-admin` / `vdc-admin` -> 15 and
  everything else -> 1. AOS-S roles are `manager` / `operator`, which are not
  NX-OS role names, so every administrator re-parses as privilege 1.
* **`radius_servers`** — dropped wholesale (`all 2 radius_servers dropped` on
  the kitchen sink). The `cisco_nxos` matrix declares both
  `/radius-servers/server/host` and `/radius-servers/server/key` unsupported:
  the render emits no AAA radius-server config at all, so the records do not
  survive. This is `unsupported`, not `lossy`.

## Surfaces that survive, and why that is worth stating

> **Superseded in part (2026-11).**  The local-user role measured in this
> section is of the code before a role crossed only between two codecs of
> one platform.  The account an AOS-S `password` line sets (`manager` or
> `operator`) is not carried.  NX-OS is given `role network-admin` at
> privilege 15 and `role network-operator` below it, chosen from the
> privilege level.  Every target's capability matrix declares
> `/local-users/user/role` lossy, and
> [`aruba_aoss__cisco_nxos.yaml`](../../../tests/fixtures/cross_vendor_expectations/aruba_aoss__cisco_nxos.yaml)
> states what the code does now.

* **`vlans[].ipv4_addresses`** — preserved on all 4 cells that carry an SVI.
  The `cisco_nxos` matrix declares `/vlans/vlan/ipv4/address/ip` lossy ("renders
  VLAN SVI L3 only from a sibling interface stanza"), but the `aruba_aoss`
  parser's SVI absorption (`_svi_absorption.py`) populates BOTH the VLAN record
  and a matching `CanonicalInterface`, so the sibling stanza the NX-OS renderer
  needs is always there and the address folds back onto the VLAN on re-parse.
  The matrix declaration is honest in general and simply does not bind on this
  source — which is why the measurement, not the matrix, decides the
  disposition.
* **`snmp.v3_users`** — the kitchen sink carries two SNMPv3 USM users; name,
  group, auth-protocol, priv-protocol and both opaque passphrase blobs
  round-trip byte-identically. The NX-OS matrix declares
  `/snmp/v3-user/auth-passphrase` / `priv-passphrase` / `engine-id` lossy
  (`localizedkey` digest normalisation), and that caveat is real for a live
  device, but it does not fire on this corpus.
* **`local_users[].hashed_password`** — preserved verbatim, including the
  AOS-S vendor tag, in the shape `sha1:<digest>` / `plaintext:<secret>`. The
  NX-OS render emits it as `username <name> password 0 <tagged-hash>
  role <role>` — a type-0 (plaintext-marker) field. The canonical string
  survives; it is not a credential the target device would accept.
* **`local_users[].role`** — the string survives verbatim (`manager` /
  `operator`), which is what the mesh scores; those are not NX-OS role names.
* **`interfaces[].ipv4_addresses` / `ipv6_addresses` / `switchport_mode` /
  `access_vlan` / `trunk_allowed_vlans` / `trunk_native_vlan` / `description` /
  `enabled` / `name` / `dhcp_client`** — all preserved on every cell that
  exercises them.
* **`static_routes`** — preserved on all 5 cells that populate routes, including
  the AOS-S `ip default-gateway` legacy form normalised to a `0.0.0.0/0`
  record. `metric` / `description` / `vrf` are never populated by this source.

## Structural absences (source-side, not target losses)

The `aruba_aoss` matrix declares these unsupported, so `CanonicalIntent` is
empty on every cell and the NX-OS target has nothing to drop:
`/system/domain`, `/system/syslog-server`, `/dhcp-servers/pool`,
`/vxlan-vnis/*`, `/routing-instances/instance`, `/anycast-gateway-mac`,
`/interfaces/interface/dot1q-vlan`. The AOS-S parser likewise never sets
`CanonicalInterface.mtu`, `CanonicalInterface.vrf` or
`CanonicalVlan.description`. `apply_groups` / `group_content` are Junos-only.
NX-OS *can* render most of these (domain, syslog, VXLAN, VRFs, anycast MAC),
so closing an AOS-S parse-side gap would move that row off `not_applicable`
rather than leave it there.

Two surfaces are dropped by BOTH codecs and are therefore `unsupported` rather
than `not_applicable` — closing the AOS-S parse side would not help, because
`cisco_nxos` renders neither: `/system/timezone` ("render emits no
clock/timezone stanza") and `/dhcp-servers/pool`. The same applies to
`/interfaces/interface/voice-vlan`, which the NX-OS codec explicitly declares
unsupported on render.

## Surfaces intentionally left without a YAML key

`interfaces[].vrrp_groups` and `interfaces[].tunnel_type` are modelled by both
codecs (each matrix declares them `lossy`, not `unsupported`) but no committed
AOS-S fixture populates either, so this corpus cannot evidence a disposition
for them. They carry no key rather than an invented one. The caveat operators
should know: the AOS-S parser DOES read `vrrp vrid N` inside a `vlan` stanza,
and the NX-OS renderer emits every `CanonicalVRRPGroup` as an `hsrp` block
regardless of the source `mode` — so an AOS-S VRRP group would arrive on the
target as HSRP, with the advertisement interval and group description dropped.
Re-audit both keys as soon as a fixture exercises them.
