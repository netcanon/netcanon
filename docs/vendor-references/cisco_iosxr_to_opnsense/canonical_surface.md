# IOS-XR → OPNsense: measured canonical surface

<!-- opnsense-snmp-plugin -->
> **Update 2026-12-21 — OPNsense's SNMP settings are the os-net-snmp plugin's.**  This page was written when the opnsense codec read and wrote a `<snmpd>` block with its `<traphost>` entries.  OPNsense removed the plugin that read it in 19.1 ("os-snmp removed, please use os-net-snmp instead", 19.1.r1 release notes).  The codec now writes `<OPNsense><netsnmp><general>` (`enabled`, `community`, `syslocation`, `syscontact`), and no trap host, since the plugin has no setting for one: each is a `review:` comment and the job is `partial`.  As a source it reads the settings of the service that runs, the plugin's or an enabled `<snmpd>` block's, and gives the settings of one that does not a row.  What the page says below of `<snmpd>`, trap hosts and `snmpd.conf` describes the codec before that change.

<!-- iosxr-snmp -->
> **Update 2026-12-05 — IOS XR reads and writes SNMP.**  This page was measured when the cisco_iosxr parser read no `snmp-server` line, so `intent.snmp` was empty on every cell.  It now reads `snmp-server community <c> [RO | RW]`, the location, the contact and a v1/v2c host whose line states `udp-port 162`; a community restricted to a view or an ACL or printed `encrypted`, a host with no port or another port, and a host sent SNMPv3 notifications are left out and counted in a row, and no SNMPv3 user is read.  One committed IOS XR input states communities the parser reads; on this pair the first arrives read-only and the other is not written, as OPNsense's snmpd takes one read community.  What the page says below of SNMP describes the codec before that change.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/cisco_iosxr__opnsense.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the
committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key
dispositions were resolved through the audit's own `actual_disposition()` and
the reconciler's structural-collapse rule replayed in memory, so this file and
the ratchet agree by construction. Every claim below that names a count was
re-derived by parsing the fixture with `cisco_iosxr` and rendering it with
`opnsense` directly, not read off the drift matrix.

> **2026-10-20:** a member of a LAG is now written onto OPNsense in its
> lagg's `<members>` alone, since OPNsense adds only an unassigned
> interface to a LAGG.  A member's own description is no longer
> written (a comment in the `<lagg>` names what is left out), so the
> zero-drift figures below for `description` predate that change; the
> paired expectation YAML has the current measure.

- Fixture cells: **12** (11 real IOS-XR captures + the synthetic kitchen sink)
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-08-25

> **No device-vendor documentation was consulted for this file.** Everything
> below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix`
> declarations, the codec source, and the measured mesh run. Where a
> disposition rests on a declaration rather than an observed round-trip, the
> YAML says so explicitly.

## Device-class framing

`cisco_iosxr` in this corpus is a **service-provider edge/core router** —
4-segment interface names, `Bundle-Ether` LAGs, per-VRF static routing, MPLS
L3VPN PE roles, ISIS/SR/SRv6 labs. `opnsense` is a **BSD edge firewall** whose
entire model is `config.xml`.

The pair is therefore asymmetric in a very specific way: the two codecs agree
almost completely on the *interface* plane and almost not at all on the
*routing* plane. There is no campus L2 surface on either side to argue about.

## The structural finding — and it is the opposite of the usual one

On most pairs in this mesh the dominant loss is the interface inventory
shrinking, which makes every `interfaces[].*` sub-field drift for one shared
reason. **That does not happen here.** The interface record count is preserved
on all 12 cells:

| fixture | source ifaces | round-trip ifaces |
|---|---|---|
| batfish_ebgp_border01 | 15 | 15 |
| batfish_ebgp_border02 | 15 | 15 |
| batfish_ibgp_border01 | 17 | 17 |
| batfish_ibgp_rr | 16 | 16 |
| batfish_vpnv4_pe1 / pe2 / pe3 | 6 | 6 |
| iosxr_design_cst_pa3_xr752 | 54 | 54 |
| xrdtools_isis_r1 | 3 | 3 |
| xrdtools_sr_xrd1 | 5 | 5 |
| xrdtools_srv6_pe1 | 3 | 3 |
| kitchen_sink | 9 | 9 |

155 source interface records, 155 survivors. The 4-segment IOS-XR names
(`GigabitEthernet0/0/0/1.35`, `MgmtEth0/RP0/CPU0/0`) come back byte-identical,
and so do description, admin state, MTU, IPv4 and IPv6 addressing and LAG
membership — zero drift on every one of those, on every cell.

> **Since a sub-interface is a VLAN device on its port** (0.7.8): the table
> holds again. Between the VLAN-device change and then the inventory grew by
> one record on each cell that holds a VLAN: the render linked the VLAN that
> the IOS-XR parser makes from a sub-interface's `encapsulation dot1q` tag to
> no interface, and wrote it as a `<vlan>` device of its own on a port it
> picked (`MgmtEth0/RP0/CPU0/0_vlan35` on `batfish_ebgp_border01`). The
> sub-interface is that VLAN's device now — `GigabitEthernet0/0/0/1.35` is a
> `<vlan>` of tag 35 on `GigabitEthernet0/0/0/1` — so no record is added,
> and `interfaces[].name` is `good`. Since a VLAN device on a port is a
> sub-interface of it (0.7.8), the OPNsense parser reads that device back as
> the sub-interface it is, tagged and typed as its port, with no VLAN record
> (below).

So the losses on this pair are **real per-attribute and per-record losses**,
each independently caused, not one structural signal reflected in a dozen
mirrors. Two consequences worth stating loudly:

1. Almost every `interfaces[].*` key is honestly `good` here. Copying the
   "interfaces are lossy because the list shrinks" pattern from a campus pair
   onto this one would be an unevidenced over-claim.
2. Where a loss *is* declared below, it is not corroborated by its siblings —
   each stands on its own measurement.

## The dominant loss is the routing plane

`opnsense` renders no routing construct that IOS-XR's routing config maps onto:

| surface | cells populated | records in | records out |
|---|---|---|---|
| `static_routes` | 6 | 20 | **0** |
| `routing_instances` (VRFs) | 8 | 15 | **0** |
| `ntp_servers` | 1 | 2 | **0** |

All three are whole-record drops, and all three are declared `unsupported` at
the exact path by the `opnsense` matrix — `/routing/static-route`,
`/routing-instances/instance`, `/system/ntp-server`. This is the migration's
headline: an IOS-XR PE carrying customer VRFs and a static-route table arrives
on OPNsense as an interface list and nothing else routing-wise.

The interface-level VRF binding goes with it: `interfaces[].vrf` drifts to
empty on 16 records across 8 cells. That key is not in the audited YAML key
set, so it is recorded here rather than there — it is the same VRF drop seen
from the interface side, not an independent finding.

## Per-field measurement (12 cells)

| field | preserved | drifted | trivially empty |
|---|---|---|---|
| hostname | 12 | 0 | 0 |
| domain | 8 | 0 | 4 |
| interfaces[].name / enabled / ipv4_addresses | 12 | 0 | 0 |
| interfaces[].description | 9 | 0 | 3 |
| interfaces[].mtu | 4 | 0 | 8 |
| interfaces[].ipv6_addresses | 3 | 0 | 9 |
| interfaces[].lag_member_of | 4 | 0 | 8 |
| interfaces[].interface_type | 0 | 12 | 0 |
| vlans[].id | 0 | 4 | 8 |
| static_routes | 0 | 6 | 6 |
| routing_instances | 0 | 8 | 4 |
| ntp_servers | 0 | 1 | 11 |
| lags | 4 | 0 | 8 |
| local_users[].name | 9 | 0 | 3 |
| local_users[].role | 0 | 9 | 3 |
| local_users[].hashed_password | 0 | 9 | 3 |

The `vlans[].id` row was measured again when a VLAN device on a port became a
sub-interface of it; the pair's expectation YAML holds the current
dispositions (see the VLAN section).

Fields trivially empty on all 12 cells: `dns_servers`, `timezone`,
`syslog_servers`, `interfaces[].vrrp_groups`, every `vlans[]` sub-field except
`id`, `dhcp_servers`, all five `snmp.*` keys, `radius_servers`, all three
`vxlan_vnis[]` sub-fields, `evpn_type5_routes`, `raw_sections`,
`apply_groups`, `group_content`, `anycast_gateway_mac`.

`routing_instances[].description` is deliberately absent from both lists above.
It measures as drifted on the same 8 cells as `routing_instances[].name` — but
only because the parent list emptied, which is a signal `[].name` already
carries. The reconciler collapses it to `STRUCTURAL_ONLY`, so a loss declared
on that key could never be evidenced by any cell. It is recorded `good`; see
the expectation YAML entry for the full reasoning.

## Source-side gaps vs target-side drops

`cisco_iosxr` declares these **unsupported at the exact path**, so as a
*source* it never emits them and there is nothing for OPNsense to lose:

`/snmp/community` · `/snmp/v3-user/*` · `/radius-servers/server/host` ·
`/radius-servers/server/key` · `/dhcp-servers/pool` · `/vxlan-vnis/*` ·
`/evpn-type5-routes/route` · `/anycast-gateway-mac` ·
`/interfaces/interface/vrrp-groups/group/*`

Those are recorded `not_applicable` **except** where OPNsense declares the same
path unsupported too — a symmetric gap, recorded `unsupported`. The
distinction is operational: for `snmp.community`, `snmp.location`,
`snmp.contact` and `snmp.trap_hosts`, **`opnsense` declares the field
SUPPORTED**, so re-authoring SNMP on the firewall will stick and the migration
report should say so rather than implying the target cannot hold it. For
`/snmp/v3-user`, `/vxlan-vnis/*` and `/anycast-gateway-mac`, both sides
declare unsupported and re-authoring will not help.

Running the other way: `cisco_iosxr` declares `/system/ntp-server` and
`/system/syslog-server` SUPPORTED while `opnsense` declares both
**unsupported** — genuine target-side drops. `ntp_servers` was measured
dropping (2 → 0 on `iosxr_design_cst_pa3_xr752`); `syslog_servers` is not
populated by any committed IOS-XR fixture, so its `unsupported` rests on the
target's declaration and its stated render behaviour, not on an observed
round-trip.

## The VLAN surface exists but is one field wide

`vlans[].id` is `lossy` — 4 cells populate exactly one VLAN each (35, 35, 200,
100), and none comes back as a VLAN (below). Every other VLAN field is empty,
because
`cisco_iosxr/parse.py::_parse_dot1q_vlans` synthesises VLAN records from
`encapsulation dot1q <vid>` and returns `CanonicalVlan(id=vid, name="")` —
`name` is hard-coded empty and there is no port membership, no address and no
description. IOS-XR has no `vlan N / name X` stanza to harvest them from.

So `vlans[].description`, `vlans[].ipv4_addresses`, `vlans[].tagged_ports`
and `vlans[].untagged_ports` are **source-side gaps**, recorded
`not_applicable`. `opnsense` declares `/vlans/vlan/description` supported (it
is the `<vlan>`'s `<descr>`), so a source that supplied one would keep it.

`vlans[].name` stays `lossy`, though no cell can show it now: the record does
not come back. An OPNsense `<vlan>` has no name of its own, and where the
parser reads one back as a VLAN (on a bridge) it names the VLAN after the
device. Between the VLAN-device change and the sub-interface change it drifted
on the 4 cells by gaining a name (`GigabitEthernet0/0/0/1.35`).

**`vlans[].id` is lossy: the record does not come back, and the tag does.**
The render writes each sub-interface as a `<vlan>` device of its tag on its
port, and the OPNsense parser reads a device on a port back as the
sub-interface it is: its tag on the interface (`interfaces[].dot1q_vlan`, 4
records on 4 cells), typed as its port, with no VLAN record. So the VLAN
record the IOS-XR parser made of the tag is dropped on all 4. The tag is on
the wire. Up to 0.7.7 the device was read back as a VLAN and as the
interface, the VLAN record kept and the sub-interface's tag lost.

## `interfaces[].interface_type` — a dropped attribute, not a dropped record

`interface_type` drifts on **151 of 155** interface records, on all 12 cells:
`ianaift:ethernetCsmacd`, `ianaift:softwareLoopback`,
`ianaift:ieee8023adLag` and the one `ianaift:other` arrive as the empty
string. The 4 sub-interfaces keep `ianaift:ethernetCsmacd`: the OPNsense
parser types a `<vlan>` device on a port as the port it is a unit of (up to
0.7.7, `ianaift:l3ipvlan`).
OPNsense's `config.xml` `<interfaces>` block has no element that carries an
ianaift type.

This is declared **`lossy`, not `unsupported`**, and the distinction was
checked rather than assumed. The repo's `_vanish` heuristic — "every drifting
observation shows the target side empty, therefore a total drop, therefore
`unsupported`" — reports `interfaces TOTAL` for this pair. That verdict is
computed at the *parent* level and pools `interface_type`, `vrf` and
`dot1q_vlan` together. At the sub-field level the interface **record** survives
intact on all 155 rows with its name, addressing and admin state, so
`unsupported` (which blocks: `compatible=False`) would overstate a migration
that is otherwise clean on the interface plane. `lossy` warns and stays
compatible, which is the truthful signal. Per netcanon #436 the rule is that a
vanished *record* is not lossy — here no record vanishes.

Supporting the same call from the declarations: `cisco_iosxr` declares
`/interfaces/interface/config/type` **lossy** in its own matrix, and `opnsense`
declares nothing at that path at all — neither supported, lossy nor
unsupported. The nearest target declaration is silence, not a block.

## Credential material

<!-- crypt-by-its-id -->
> **Update 2026-12-24 — a type 10 secret is read as the SHA-512 crypt it holds.** Up to 0.8.2 every IOS XR account was left out on OPNsense, a type 10 one included. OPNsense takes a SHA-512 crypt, and the 3 type 10 accounts are now written with it byte for byte; the OPNsense parser reads each back under the `bcrypt:` tag it gives every password. The 6 MD5 type 5 and 5 type 7 accounts are still left out, each with a comment line and a warning.

<!-- account-goes-with-its-secret -->
> **Update 2026-10-20 — a refused secret now drops the whole account.**  Up to 0.7.7 the OPNsense render wrote such an account as a `<user>` element with no `<password>`.  Measured after the change: **0 of 14** local accounts arrive across the 9 cells that populate users; 14 are refused for a secret OPNsense cannot consume (6 MD5 crypt (Cisco type 5), 5 Cisco type-7 reversible obfuscation, 3 IOS-XR type-10 SHA-512 crypt), and the render writes a `review:` comment naming the account IN PLACE of the account.  Any statement below that such an account arrives without its password, or that the review comment sits inside it, describes the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/cisco_iosxr__opnsense.yaml`.

`local_users` records themselves are never lost — 14 source user records, 14
survivors across the 9 cells that populate the field. Both matrices declare
`/local-users/user/name`, `/role` and `/hashed-password` **supported**. Both
sub-fields below nevertheless drift on every single record, which makes the
target matrix an under-declaration on this surface. That is a codec-level
observation, left for a codec change rather than fixed here.

**`role` — a remap, measured on 14 of 14 records.** IOS-XR task-groups
collapse into OPNsense's two-tier model: `root-lr` → `admin` (13 records),
`operator` → `user` (1 record). The value is rewritten, not dropped, so this
is a genuine `lossy`. Any finer IOS-XR task-group grant does not survive.

**`hashed_password` — mixed, and the split is the interesting part.**

- **11 of 14 records lose the secret entirely.** These carry IOS-XR type-5
  (`5 $1$…` md5crypt) or short non-crypt forms. `opnsense/render.py` refuses
  them by design: `_TARGET_ACCEPTS["opnsense"] = {plaintext, bcrypt, sha512}` (sha512 added in #462; IOS-XR's `5 $1$` and `10 $6$` wrappers are still not accepted) in
  `netcanon/migration/_user_secrets.py`, and a non-migratable hash is replaced
  by an XML review comment inside `<user>` naming the source algorithm, with
  `<password>` omitted. This is the correct, deliberate behaviour — the render
  comment cites `tests/fixtures/real/user_smoke_findings.md` issue #1, where
  emitting a foreign hash into `<password>` verbatim is recorded as a critical
  bug. Every one of those accounts arrives without a working credential and
  must have its password set on the target before cutover.
- **3 of 14 records keep the secret but are re-labelled.** These carry IOS-XR
  **type-10** (`secret 10 $6$…`, SHA-512-crypt). `classify_hash()` recognises
  the bare-digit Cisco forms `5`, `7`, `8` and `9` only; `10` is not in that
  set, so the string falls through to the plaintext branch —
  `classify_hash("10 $6$…")` returns `("plaintext", <the whole input>)` and
  `is_migratable(…, "opnsense")` returns `True`. The renderer therefore writes
  the entire `10 $6$…` string into `<password>` as if it were a literal
  password, and the re-parse tags it `bcrypt:`. Measured signature: the
  round-tripped value is exactly the source value plus a 7-character `bcrypt:`
  prefix (63 → 70, 64 → 71, 106 → 113 characters on the three affected
  records), with the `$6$` digest body unchanged.

  That second bullet is the same shape as the failure the first bullet's guard
  exists to prevent, reached through a type digit the guard does not enumerate.
  `user_smoke_findings.md` does not name type-10. It is recorded here as a
  measured behaviour of this pair; correcting it is a codec change and is out
  of scope for an expectation file.

No hash value, salt or digest is reproduced in this file or in the expectation
YAML. Per `AGENTS.md`, crypt-form secrets are operator-traceable even though
they are one-way, and a document that quotes the value it describes defeats its
own redaction. Only lengths, algorithm identifiers and structural prefixes are
recorded above.

## Two smaller things worth carrying forward

**1. `lags` is clean, and the one declared loss is unexercised.** `opnsense`
declares `/lags/lag/mode` lossy — its `lagg` interface has a single `lacp`
proto with no active/passive distinction, so a `passive` bundle would re-parse
as `active`. No committed IOS-XR fixture carries a passive bundle: the corpus
holds 10 `Bundle-Ether` records across 4 cells, 9 `active` and 1 `static`
(`Bundle-Ether500`), and all 10 round-trip with name, mode and member list
intact. The `good` disposition is honest for this corpus and does not clear
that declared path.

**2. `domain` survives without a source declaration.** `cisco_iosxr` declares
nothing for `/system/domain`, yet the field is populated and preserved on 8 of
8 populated cells (`test.com`, `lab.com`, `test.lab`, `lab.example.net`);
`opnsense` declares `/system/domain` supported. Recorded `good` on the
measurement. The gap is in the source matrix, not in the round-trip.
