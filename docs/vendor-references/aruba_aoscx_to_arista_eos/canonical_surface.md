# AOS-CX → Arista EOS: measured canonical surface

<!-- aoscx-trap-hosts -->
> **Update 2026-12-05 — AOS-CX reads and writes its trap hosts.**  This page was measured when aruba_aoscx declared `/snmp/trap-host` unsupported: its parser gave every `snmp-server host` line a row, and its renderer wrote no host line.  It now reads a host sent v1 / v2c traps with the community its line names, and one sent SNMPv3 notifications as a user at the level of the user's keys (HPE, AOS-CX SNMP/MIB Guide); a line that names a port or a VRF is still a row, as the tree holds neither.  No committed AOS-CX input states a trap host, so no cell of this page moves.  What the page says below of trap hosts describes the codec before that change.

> **Update 2026-10-20 — the EOS render no longer writes a second VLAN interface beside an AOS-CX `interface vlan <N>`, and on this path the VLAN's address is now lost.**  `synthesize_svis_from_vlan_l3` now recognises a VLAN interface however a codec spells it, so a VLAN whose address is already on `interface vlan 101` gets no `interface Vlan101` as well.  That duplicate was the only line that carried the address back on the mesh path, which translates no name: the EOS parser reads no `interface vlan 101`, the same loss as every spaced AOS-CX name (`lag 1`, `loopback 0`).  `vlans[].ipv4_addresses` is therefore recorded `unsupported` on all five cells, and each cell parses back fewer interface records than before.  With port names translated, as the API and the demo do, `vlan 101` arrives as `Vlan101` with its address; the active gateway is not kept on the VLAN.  Statements below that the address survives on this path describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoscx__arista_eos.yaml`.

> **Update 2026-11-11 — the EOS parser reads a header written as a type and its number apart as one interface.**  `interface lag 1` and `interface loopback 0` are now `lag1` and `loopback0` on read-back, where before such a header opened no stanza.  On two cells the interface records now line up, and on those description, admin state, MTU and IPv6 arrive intact, so the YAML declares those four `good`.  The table below is the 2026-08-25 measurement.

<!-- aoscx-management-plane -->
> **Update 2026-11-20 — AOS-CX reads and writes its domain, resolvers and time servers.**  This page was measured when the aruba_aoscx parser read no `ip dns domain-name`, `ip dns server-address` or `ntp server` line.  It now reads each of the `default` VRF (a time server only where `ntp enable` is stated, a server of another VRF left out and counted in a row), and the three keys are measured again: `domain` good (none of the 7 cells states one); `dns_servers` good (preserved on 1, both sides empty on 6 of 7 cells); `ntp_servers` good (preserved on 1, both sides empty on 6 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoscx__arista_eos.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/aruba_aoscx__arista_eos.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the
committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key
dispositions were resolved through the audit's own `actual_disposition()` rather
than inferred from the drift shape, so this file and the ratchet agree by
construction.

- Fixture cells: **7**
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-08-25

> **No device-vendor documentation was consulted for this file.** Everything
> below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix`
> declarations and the measured mesh run. Where a disposition rests on a
> declaration rather than an observed round-trip, the YAML says so explicitly.

## Device-class framing

`aruba_aoscx` in this corpus is a **campus access/aggregation** switch;
`arista_eos` is a **DC leaf/spine**. The pair is therefore asymmetric: the
shared surface is the L2/L3 edge (VLANs, SVI addressing, port membership, LAGs,
local users, SNMP), not the fabric surface EOS is designed around.

## The structural finding

The dominant loss is **not** per-attribute — it is the interface inventory
shrinking, 9 → 5 on the representative cell. AOS-CX enumerates every physical
campus port in `show running-config`, including ports carrying only default
configuration; the EOS render emits what the canonical model considers
configured.

Consequence: on a cell whose interface count differs, a dropped record takes
all of its attributes with it.  The harness charges that loss to
`interfaces[].name` and measures every later `interfaces[].*` sub-field as
`STRUCTURAL_ONLY`, whatever it is declared — so declaring `description` or
`mtu` `good` cannot produce a false `CODEC_BUG` there.  Each sub-field is
declared on what a *surviving* record keeps, which is what the cells whose
records line up measure.

Both matrices declare description, enabled and MTU supported.  The matrices
are right; the records that vanish are `interfaces[].name`'s loss.

## Per-field measurement (7 cells)

| field | preserved | drifted | trivially empty |
|---|---|---|---|
| hostname | 7 | 0 | 0 |
| interfaces (all sub-fields) | 0 | 7 | 0 |
| vlans[].id | 7 | 0 | 0 |
| vlans[].name | 5 | 2 | 0 |
| vlans[].ipv4_addresses | 0 | 5 | 2 |
| vlans[].untagged_ports | 0 | 7 | 0 |
| vlans[].tagged_ports | 1 | 4 | 2 |
| vlans[].description | 0 | 4 | 3 |
| static_routes | 2 | 0 | 5 |
| snmp.community / location / contact / trap_hosts | 4 | 0 | 3 |
| snmp.v3_users | 2 | 2 | 3 |
| lags | 0 | 7 | 0 |
| local_users[].name / role | 6 | 0 | 1 |
| local_users[].hashed_password | 0 | 6 | 1 |
| vxlan_vnis[].vni / vlan_id | 3 | 0 | 4 |
| routing_instances[].name | 3 | 0 | 4 |
| anycast_gateway_mac | 5 | 0 | 2 |

Fields trivially empty on all 7 cells: `domain`, `dns_servers`, `ntp_servers`,
`timezone`, `syslog_servers`, `dhcp_servers`, `radius_servers`,
`evpn_type5_routes`, `raw_sections`, `apply_groups`, `group_content`,
`vxlan_vnis[].mcast_group`, `routing_instances[].description`.

## Source-side gaps vs target-side drops

AOS-CX declares these **unsupported at the exact path**, so as a *source* it
never emits them and there is nothing for EOS to lose:

`/system/domain` · `/system/dns-server` · `/system/ntp-server` ·
`/system/syslog-server` · `/dhcp-servers/pool`

These are recorded `not_applicable`, not `unsupported`. The distinction is
operational: for `dns_servers`, `ntp_servers` and `syslog_servers`,
**arista_eos declares the field SUPPORTED** — so re-authoring them on the
target will stick, and the migration report should say so rather than implying
the target cannot hold them.

`timezone` is different: **both** matrices declare it unsupported, a symmetric
gap. That one is `unsupported`.

## Two findings worth carrying forward

**1. `lags` here is a real loss, not the naming artifact.** The audit
canonicalises LAG names before comparing (`_LAG_NAME_FIELDS`), so a bare
`lag1` ↔ `Port-Channel1` rename does not count as drift. It drifts anyway on
all 7 cells, and `interfaces[].lag_member_of` drifts independently on the same
cells. Membership is genuinely lost.

**2. `anycast_gateway_mac` is `good` but do not read it as "anycast works".**
The fabric-wide MAC round-trips on all 5 populated cells while the per-SVI
`virtual_gateway_address` does **not** (`vlans[].ipv4_addresses` drifts on all
5 cells that populate it). The MAC survives; the gateway addressing it is
supposed to serve does not.

## Credential material

<!-- snmpv3-key-gate-465 -->
> **Update 2026-09-16 (#465) — the SNMPv3 USM behaviour described in this document has changed.**  `snmp-server user ... auth <proto> <value>` takes the operator's PASSPHRASE and EOS derives the localised key from it at commit, so a value that is ALREADY a key cannot be re-derived.  This source supplies an AOS-CX `auth-pass ciphertext` blob, encrypted under the source device's key.  Such a key is now refused: no v3 user line, and a `review:` comment names the user.  Measured after the change: **0 of 2** USM users arrive across the 2 cells that carry one, 2 refused (2 ciphertext).  Any statement below that the key is carried verbatim, round-trips, or merely needs re-keying on the target describes the render before this change.

<!-- a-typed-password-is-not-a-hash -->
> **Update 2026-10-20 — an AOS-CX password is read by its keyword.**  The AOS-CX parser read `password ciphertext <value>` by the value's shape, so the GL CX 10.09 capture's `admin`, whose publisher put a placeholder word where its ciphertext was was taken for a password as typed and written onto EOS as one.  It is now read as the ciphertext it is, and refused like the 6 `AQB` accounts.  Measured after the change: **0 of 7** local accounts arrive across the 6 cells that populate users, and the render writes a `review:` comment naming each account IN PLACE of the account.  An account configured `password plaintext` is read as typed and would arrive; no committed capture has one.  Any statement below that an AOS-CX account arrives, with or without a working password, describes the code before this change or before #461.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoscx__arista_eos.yaml`.

`local_users[].hashed_password` drifts on all 6 populated cells. AOS-CX stores
the user secret in its own encrypted form — an `AQB…`-prefixed ciphertext blob
— which is neither a crypt(3) hash nor anything the EOS render can re-emit.

Every migrated account therefore arrives **without a working credential**.

The ciphertext values are deliberately not reproduced in this file or in the
expectation YAML. Per `AGENTS.md`, encrypted secrets are operator-traceable
even when encrypted, and a document that quotes the value it describes defeats
its own redaction.
