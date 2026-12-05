# AOS-S → AOS-CX: measured canonical surface

<!-- aoscx-trap-hosts -->
> **Update 2026-12-05 — AOS-CX reads and writes its trap hosts.**  This page was measured when aruba_aoscx declared `/snmp/trap-host` unsupported: its parser gave every `snmp-server host` line a row, and its renderer wrote no host line.  It now writes a host sent v1 / v2c traps `snmp-server host <address> trap version v2c community <community>`, with the community its source sends it, and a host sent SNMPv3 notifications `snmp-server host <address> trap version v3 user <user>` beside a user whose keys are at the host's level (HPE, AOS-CX SNMP/MIB Guide; the line states no level).  A host it cannot write (no community, not an IP address, another level, past the thirtieth) is a `!` comment line that says why, and the job is `partial`.  Every trap host this page says is dropped now arrives, but for a host line whose community is not known; the expectation file of this pair has the measured disposition.  What the page says below of trap hosts describes the codec before that change.

<!-- aoscx-snmpv3-protocols-as-named -->
> **Update 2026-12-04 — AOS-CX writes each SNMPv3 protocol as the switch names it.**  This page was measured when the aruba_aoscx renderer wrote every authentication protocol but MD5 as `sha` (SHA-1), every AES as `aes` (AES-128) and 3DES as `des`.  It now writes `auth` md5, sha, sha224, sha256, sha384 or sha512 and `priv` des, aes, aes192 or aes256 as themselves (HPE added the SHA-2 and the longer AES protocols in AOS-CX 10.13), and a user of 3DES, which AOS-CX has not, is a `! review:` line in place of the user, in a job that is `partial`.  The AOS-S users of this pair use md5 or sha and des or AES-128, so their measurement does not move; the sentence below that says a stronger source algorithm is downgraded describes the codec before that change.

<!-- aoscx-port-under-a-name-it-cannot-read -->
> **Update 2026-12-03 — AOS-CX writes the VLANs of a port under a name it cannot read.**  This page was measured when the aruba_aoscx renderer wrote `no routing` and `vlan access` / `vlan trunk` only under a name it reads as a port or a LAG, so a port whose name this path carries through verbatim lost its VLAN membership.  It now writes them wherever the tree says the port switches and the port holds no address (a port that holds one as well stays routed, with its address), and the two keys are measured again: `vlans[].untagged_ports` lossy (preserved on 6, drifted on 1 of 7 cells: one port that holds an address as well, kept routed); `vlans[].tagged_ports` good (preserved on 6, both sides empty on 1 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml` holds the current one.

<!-- aoss-management-plane -->
> **Update 2026-11-13 — AOS-S reads and writes its management plane.**  This page was measured when the aruba_aoss parser read each `ip dns server-address` and `sntp server` line whatever its priority and whether or not the switch polled the server, and read no `ip dns domain-name`, `ntp server` or `logging` line, and when its renderer wrote every resolver and time server at priority 1 with no `sntp unicast`.  It now reads the domain, the resolvers by priority, the time servers the switch polls and up to six syslog servers, and writes each in the form the switch takes (a resolver or time server given by a name or after the third, and a syslog server that is no IPv4 address or after the sixth, left out under a `; review:` line, the job `partial`); the four keys are measured again: `domain` unsupported (dropped on 1, both sides empty on 6 of 7 cells); `dns_servers` unsupported (dropped on 3, both sides empty on 4 of 7 cells); `ntp_servers` unsupported (dropped on 3, both sides empty on 4 of 7 cells); `syslog_servers` unsupported (dropped on 2, both sides empty on 5 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml` holds the current one.

> **Update 2026-11-05 — an AOS-S switch's own DHCP server is now read.**  This page was written when the aruba_aoss parser read no `dhcp-server pool` and took AOS-S for a relay platform with no pool to translate.  AOS-S runs a DHCP server of its own (HPE's AOS-S 16.11 Management and Configuration Guide: a `dhcp-server pool`, served on a VLAN that states `dhcp-server`, once `dhcp-server enable` is set), and the parser now reads each pool of a server that is enabled: onto the `Vlan<N>` whose subnet is its network (no interface for a pool of relayed clients), with its network, range, default router, DNS servers, domain name and lease.  A server that is not enabled, a pool that is incomplete, and what the canonical pool has no place for (a second range or router, a static binding, an option) are rows of the sections not translated.  Of the committed inputs, `hpe_community_2930f_wc1610_dhcp_server.cfg` holds 3 pools and the others none.  The AOS-CX render writes no pool (`/dhcp-servers/pool` unsupported), so the 3 pools are dropped on this pair: `dhcp_servers` drifted on 1 cell and is no longer among the fields trivially empty on all 7, and what is said below of a source parser that never populates it is no longer so.

> **Update 2026-10-20 — the AOS-CX render now writes a VLAN interface for an address held on a VLAN record, and its matrix no longer declares `/vlans/vlan/ipv4/address/ip` lossy.**  Where a VLAN carries an address and the tree has no interface for it in any spelling, the render writes `interface vlan <N>` for it (`synthesize_svis_from_vlan_l3`).  No measurement of this pair moved: the AOS-S parser emits a `Vlan<N>` interface beside each VLAN that carries an address, so nothing is written beside it.  The VLAN-record list measures empty because the AOS-CX parser does not fold an interface called `Vlan<N>` onto the VLAN, and that holds with port names translated too: the translator leaves the AOS-S `Vlan<N>` as it is, and the job is `partial` with each such name listed as untranslated.  Sentences below that quote the lossy declaration, or say the render never writes an SVI from the VLAN record, describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml`.

> **Update 2026-10-12 — the interface counts in this document have changed, and so has what is said here about the kitchen sink's second LAG and about the port-rename path.**  The AOS-S parser now gives an interface record to every port a VLAN's `untagged` / `tagged` list or a `trunk` line names.  It used to make one only for an `interface` stanza, and a switch's own config has a stanza only for a port with a setting of its own — so most ports of a real capture had no record, and a target that writes a port's VLANs and its LAG from the port's record had no line for them.  After the change the source trees hold several times the interface records, and every one still comes back name for name; `interfaces[].interface_type` degrades to `ianaift:other` on all of them, as it did.  On this bare path no VLAN member token comes back, as before, for the reason this document gives (no AOS-S name classifies as a port).  Through the port-rename path nearly every one now does, where few did: the ports that path could already name had no record to write a `vlan access` line on.  `lags`: every bundle arrives with its members, the kitchen sink's second among them; the LACP mode still falls to `static`.  Any statement below that a bundle vanishes for want of member interface records, or that counts interface records or the member tokens the rename path restores, describes the trees before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml`.

<!-- aoscx-management-plane -->
> **Update 2026-11-20 — AOS-CX reads and writes its domain, resolvers and time servers.**  This page was measured when the aruba_aoscx renderer wrote no `ip dns domain-name`, `ip dns server-address` or `ntp server` line.  It now writes each (six resolvers and eight time servers at most, a value AOS-CX does not take left out under a `! review:` line), and the three keys are measured again: `domain` good (preserved on 1, both sides empty on 6 of 7 cells); `dns_servers` good (preserved on 3, both sides empty on 4 of 7 cells); `ntp_servers` good (preserved on 3, both sides empty on 4 of 7 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the
committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key
dispositions were resolved through the audit's own `actual_disposition()` rather
than inferred from the drift shape, so this file and the ratchet agree by
construction. Two contested calls were additionally settled by an explicit
parse-render-reparse round-trip; both are written up below.

- Fixture cells: **7** (6 real AOS-S captures + the synthetic kitchen sink)
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-08-25

> **No device-vendor documentation was consulted for this file.** Everything
> below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix`
> declarations, the measured mesh run, and direct reads of
> `netcanon/migration/codecs/aruba_aoscx/`. Where a disposition rests on a
> declaration rather than an observed round-trip, the YAML says so explicitly.

## Device-class framing

This is the only **same-vendor, same-device-class** pair in the `aruba_aoscx`
expectation mesh. `aruba_aoss` is HPE/Aruba ProVision — the 2530 / 2920 /
2930F / 2930M / 5406R campus access and aggregation line; `aruba_aoscx` is its
successor platform in the same role. The realistic migration is an in-vendor
refresh: the AOS-S switch in the closet is replaced by an AOS-CX switch
carrying the same VLANs, the same SVI addressing and the same uplink bundle.

That closeness shows in the score. **15 of 43 keys are `good`** — the widest
surviving surface of any pair targeting `aruba_aoscx`, and it includes the one
field that dies on every other pair in the mesh: `local_users[].hashed_password`.

## The structural finding

The interface inventory **does not shrink**. 85 interface records in, 85 out,
name-for-name, across the five cells that carry interfaces (49→49, 9→9, 10→10,
4→4, 13→13; two cells carry none). That is the opposite of
`aruba_aoscx__arista_eos`, where a shrinking record count made every
`interfaces[].*` sub-field measure as drifted.

Instead, **one root cause produces three separate symptoms**. It is stated
once here so the YAML entries are not read as three independent findings.

The `aruba_aoscx` codec derives an interface's kind from the **shape of its
name** (`classify_port_name` in
`netcanon/migration/codecs/aruba_aoscx/port_names.py`): `1/1/25` → physical,
`vlan 10` → svi, `lag 1` → lag, `loopback 0` → loopback, `mgmt` → mgmt,
everything else → `unknown`. Checked directly against the classifier, **every**
AOS-S port name lands in `unknown`:

| AOS-S name | AOS-CX classification |
|---|---|
| `1/25` | `unknown` (needs the 3-segment `m/s/p` triple) |
| `13` | `unknown` |
| `A1` | `unknown` |
| `Vlan1` | `unknown` (AOS-CX wants `vlan 1`, space-separated) |
| `trk1` (the parsed name of the LAG a device prints `Trk1`) | `unknown` (AOS-CX wants `lag 1`) |

From that single fact:

1. **`interfaces[].interface_type` degrades to `ianaift:other`** on all 85
   records. Both codecs infer the IANA ifType from the name shape and their
   shapes disagree — and, fairly, **both matrices already declare
   `/interfaces/interface/config/type` lossy**.
2. **All per-port VLAN membership is dropped.** The render's L2 branch is
   gated on `kind in ("physical", "lag")`, so it never fires. There is **not
   one `vlan access`, `vlan trunk` or `no routing` line in any of the seven
   rendered configs** — 357 VLAN member-port tokens in, 0 out.
3. **The names themselves survive**, which is why `interfaces[].name` is
   `good`: `format_port_identity` returns `None` for an `unknown` kind and the
   orchestrator leaves the name verbatim. The rendered config reads
   `interface 1/25`, not the AOS-CX-native `interface 1/1/25`.

**There is a remediation, and it is worth knowing before cutover.** The bare
mesh path measures a raw parse → render. Routing the migration through the
port-rename path instead — `run_plan_with_overrides`, which engages
`translate_port_names` — classifies the name with the **source** codec and
formats it with the **target** codec, rewriting `1/25` → `1/1/25` and
`trk1` → `lag 1`. Measured on the kitchen-sink cell, that restores real
`vlan access 10` / `vlan trunk allowed 10,20,30,40` lines and brings back 11 of
31 member tokens plus correct `ethernetCsmacd` / `ieee8023adLag` types. It
converts a total drop into a partial one. It does **not** close it: `Vlan<N>`-
and `A<N>`-shaped names still do not map.

## Per-field measurement (7 cells)

| field | preserved | drifted | trivially empty |
|---|---|---|---|
| hostname | 7 | 0 | 0 |
| interfaces[].name / description / enabled | 5 | 0 | 2 |
| interfaces[].ipv4_addresses | 4 | 0 | 3 |
| interfaces[].ipv6_addresses | 1 | 0 | 6 |
| interfaces[].interface_type | 0 | 5 | 2 |
| interfaces[].lag_member_of | 0 | 2 | 5 |
| vlans[].id | 7 | 0 | 0 |
| vlans[].name | 6 | 0 | 1 |
| vlans[].ipv4_addresses | 0 | 4 | 3 |
| vlans[].untagged_ports | 0 | 6 | 1 |
| vlans[].tagged_ports | 0 | 5 | 2 |
| static_routes | 5 | 0 | 2 |
| dns_servers | 0 | 3 | 4 |
| ntp_servers | 0 | 1 | 6 |
| radius_servers | 0 | 1 | 6 |
| snmp.community / location / contact | 6 | 0 | 1 |
| snmp.trap_hosts | 4 | 2 | 1 |
| snmp.v3_users | 5 | 1 | 1 |
| lags | 0 | 2 | 5 |
| local_users[].name / role / hashed_password | 3 | 0 | 4 |

Fields trivially empty on all 7 cells: `domain`, `timezone`, `syslog_servers`,
`dhcp_servers`, `interfaces[].mtu`, `interfaces[].vrrp_groups`,
`vlans[].description`, `vxlan_vnis[].vni` / `vlan_id` / `mcast_group`,
`evpn_type5_routes`, `routing_instances[].name` / `description`,
`raw_sections`, `apply_groups`, `group_content`, `anycast_gateway_mac`.

## Source-side gaps vs target-side drops vs symmetric gaps

Three different shapes of "nothing happened", recorded differently because
they tell an operator different things.

**Source-side gaps** (`not_applicable`) — `aruba_aoss` cannot emit the field,
so there is nothing for AOS-CX to lose. `interfaces[].mtu` (no
`/interfaces/interface/config/mtu` path declared at all),
`vlans[].description`, `routing_instances[].name`
(`/routing-instances/instance` unsupported), all three `vxlan_vnis[].*`
(`/vxlan-vnis/vni` unsupported — "VXLAN not modelled, AOS-S is a campus L2/L3
codec"), `anycast_gateway_mac` (`/anycast-gateway-mac` unsupported),
`raw_sections`, `evpn_type5_routes`, and the two Junos-only keys.

For `interfaces[].mtu`, `vlans[].description`, `routing_instances[].name` and
`anycast_gateway_mac` the **target declares the field supported** — so
re-authoring on the AOS-CX side will stick, and the migration report should
say so rather than implying the target cannot hold it.

**Target-side drops** (`unsupported`) — the source emits it, AOS-CX declares
it unsupported at the exact path, and the record vanishes:
`/system/dns-server`, `/system/ntp-server`, `/snmp/trap-host`,
`/radius-servers/server/host` + `/key`.

**Symmetric gaps** (`unsupported`) — both matrices declare it unsupported:
`/system/domain`, `/system/timezone`, `/system/syslog-server`,
`/dhcp-servers/pool`, and `routing_instances[].description`. Worth one note:
one committed fixture is literally an AOS-S **DHCP-server** config and
`dhcp_servers` is *still* empty on it, because the source parser never
populates a pool.

`interfaces[].vrrp_groups` is its own case: `aruba_aoss` declares the group
anchor **supported**, `aruba_aoscx` declares it **unsupported** (AOS-CX
expresses first-hop redundancy as VSX `active-gateway`; its VRRP wire-up is
deferred). No cell exercises it, so the call rests on the declarations — but
if your AOS-S aggregation pair runs VRRP, this is the one field on this pair
that can silently cost you a default gateway.

## Three findings worth carrying forward

### 1. `vlans[].ipv4_addresses` looks like a vanish and is not

The total-drop heuristic flags the `vlans` parent as a **TOTAL** vanish. The
`aruba_aoscx` matrix declares `/vlans/vlan/ipv4/address/ip` merely **lossy**.
The signals disagreed, so this was settled by round-trip rather than by
grammar.

**All 18 VLAN-record IPv4 addresses in the corpus appear verbatim in the
AOS-CX render text, and all 18 re-parse onto the sibling `interface Vlan<N>`
record.** AOS-S mounts an SVI address on *both* the VLAN record and an
interface record; AOS-CX renders SVI L3 only from the interface stanza, so the
duplicate mount is what empties.

`lossy` is therefore correct and `unsupported` would be actively misleading —
it would tell an operator the SVI address is gone when it is sitting in the
output. **Verify SVI addressing against `interfaces[].ipv4_addresses` after
cutover, not against this field.**

The heuristic's "TOTAL" verdict on the `vlans` parent is an artifact of
aggregating sub-fields: `untagged_ports` and `tagged_ports` genuinely do
vanish (finding 2), and they dominate the parent-level count.

### 2. VLAN port membership is a real total drop — and a matrix under-declaration

357 member-port tokens in, 0 out; zero membership lines in seven renders.
Recorded `unsupported` rather than `lossy` per netcanon #436: `lossy` warns and
stays compatible, and a config in which every access port lands in no VLAN is
not a nuance.

But note what this is **not**. It is not an AOS-CX capability limit — the
platform and the codec both model `vlan access <id>` perfectly well, and the
`aruba_aoscx` matrix declares `/vlans/vlan/untagged-ports` and
`/vlans/vlan/tagged-ports` **supported**. That declaration is a **matrix
under-declaration** against this pair's measured behaviour. It is flagged here
and left for a codec change rather than fixed in an expectation file — the
same call the `aruba_aoscx__arista_eos` pair made about `arista_eos` declaring
nothing for `/lags/lag`.

`vlans[].untagged_ports` and `vlans[].tagged_ports` share this one cause, so
neither is cited as corroborating the other. They are recorded separately only
because the consequences differ: a trunk with no allowed-VLAN list fails
loudly at cutover, a mis-VLANed access port may not.

### 3. `lags` drift is mostly a naming artifact — but check LACP mode

The audit's `_canonical_lag_name` collapses `ae<N>` / `Po<N>` /
`Port-channel<N>` / `trk<N>` / `agg<N>` / `bond<N>` to a common token so a pure
rename does not count as drift. It does **not** recognise the space-separated
AOS-CX `lag <N>` form, so `trk1` → `lag 1` surfaces as drift on both
`lags[].name` and `interfaces[].lag_member_of` even though the member set is
byte-identical (`['23','24']` in, `['23','24']` out) and `lag 1` is present
under the member interface in the render. That canonicaliser gap is a
tools-side matter, noted rather than papered over.

Two things in `lags` are *not* artifacts:

- **LACP mode falls from `active` to `static`.** Both matrices declare
  `/lags/lag/mode` lossy. An active-LACP uplink arriving as a static bundle
  will not negotiate with the far end. Check this first on any uplink.
- **One bundle vanished entirely** on the synthetic cell (2 LAGs → 1). Its
  members exist as member *names* but not as interface *records* in the source
  intent, and the AOS-CX renderer emits a LAG from
  `CanonicalInterface.lag_member_of` rather than from `CanonicalLAG.members` —
  so a bundle with no member interface record renders nothing. The surviving
  bundle keeps its exact member set, which is why the field as a whole is
  `lossy` rather than `unsupported`.

## Credential material

<!-- snmpv3-key-gate-466 -->
> **Update 2026-09-16 (#466) — the SNMPv3 USM behaviour described in this document has changed.**  `auth-pass ciphertext <blob>` claims the value is encrypted under the TARGET device's key, which is true only of a key that switch produced.  This source supplies a key bound to the source device.  Such a key is now refused: no `snmpv3 user` line, and a `review:` comment names the user.  Measured after the change: **2 of 2** USM users arrive across the 1 cells that carry one, 0 refused (2 plaintext).  The 2 that arrive carry a PASSPHRASE, which IS portable: those now render through `auth-pass plaintext` for the switch to encrypt itself, instead of being mislabelled as this device's `ciphertext`.  Any statement below that the key is carried verbatim, round-trips, or merely needs re-keying on the target describes the render before this change.

<!-- secret-gate-461 -->
> **Update 2026-09-15 (#461) — the local-user behaviour described in this document has changed.**  The AOS-CX render now calls the shared `is_migratable()` gate.  Measured after the change: **1 of 5** local accounts now arrive across the 3 cells that populate users. 4 are refused for a secret AOS-CX cannot consume (4 AOS-S `sha1:` digest): the render emits a `review:` comment naming the account and no user entry. Surviving secrets are re-wrapped into the target's native form (1 plaintext password as `password plaintext`); the credential itself is unchanged.  Any statement below that a secret is carried verbatim, or rendered behind `password ciphertext`, a slot that only holds AOS-CX's own device-keyed blob, describes the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/aruba_aoss__aruba_aoscx.yaml`.

This pair is the exception in the mesh: **`local_users[].hashed_password` is
`good`**, preserved on all 3 cells that populate local users (5 accounts). It
survives because source and target are the same vendor family, so AOS-CX
re-emits the AOS-S secret token in the form it arrived in. The corpus carries
`sha1:`-prefixed digests and one `plaintext:`-marked account.

Do not generalise this. It holds for AOS-S → AOS-CX specifically. And the
`plaintext:` marker is a standing reminder to audit what you are carrying
across before you carry it.

`snmp.v3_users` is the opposite story dressed as a survivor. The user records
persist with names and auth protocols intact, so the field is `lossy` — but
`aruba_aoscx` renders SNMPv3 with SHA-1 auth and AES-128 privacy **only**, so
a source using SHA-224/256/384/512 or AES-192/256 is silently **downgraded**;
the VACM group binding drops; and the passphrases re-emit as device-key
ciphertext tokens (crypt-style, `$1$` marker) that are portable to the same
device only. Treat SNMPv3 accounts as re-created, not migrated.

`radius_servers` drops the host and the shared secret together
(`unsupported`); re-key RADIUS out of band on the target.

No secret value — AOS-S digest, `plaintext:` token, SNMPv3 passphrase or
RADIUS key — is reproduced in this file or in the expectation YAML. Per
`AGENTS.md`, encrypted and hashed secrets are operator-traceable even when not
plaintext, and a document that quotes the value it describes defeats its own
redaction.
