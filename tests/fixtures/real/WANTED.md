# Wanted: real-world config captures

The fastest way to make Netcanon better is to feed it real configs it
hasn't seen yet.  This page documents the **specific gaps** in the
real-fixture corpus so contributors can target high-value additions
rather than re-submitting things we already cover.

Before submitting, read [`BUG_REPORTING.md`](../../../BUG_REPORTING.md)
for the sanitization workflow and license requirements.  Every file
here ships under a permissive license (Apache / MIT / BSD / CC0) with
documented provenance in [`NOTICE.md`](NOTICE.md).  Submissions
violating either constraint can't be accepted no matter how rich the
grammar.

---

## Current corpus snapshot

| Codec | Fixtures | OS versions covered | Notable gaps |
|---|---|---|---|
| **cisco_iosxe** | 13 (one, an IOSv 15.x capture with no indentation, is refused) | 16.9 / 17.3 / 17.9 / 17.12 / **17.15** | tag-VLAN trunk on physical with sub-interfaces *(17.13+ branch gap closed 2026-06-15 via `ciscolive_brkops1104_evpn_leaf` 17.15)* |
| **arista_eos** | 7 | 4.20 / 4.21 / 4.22 / 4.23 / 4.26 / 4.32 | a 7280R3 or 7050X switch (a model family with no capture); a QSFP port broken out into lanes; MLAG + EVPN VxLAN-multihoming |
| **aruba_aoss** | 6 | WB.16.08 / WC.16.07-11 / KB.15.15 | YA branch (2530), RA branch (2620), YC branch (2540); KA branch (3800 / 5400zl gen-1) |
| **fortigate** | 3 | FortiOS 7.2.13 / 7.6.6 | 6.4.x (still common); 7.0.x / 7.4.x bridge versions; SD-WAN multi-link with health-check |
| **junos** | 10 | 15.1 / **17.2** / 17.3 / 18.4 / **23.2** / 25.4 | SRX security platform; vJunos / cMX from CML *(19–22.x bridge now partly covered by `tsg8139_evpn_leaf_dhcpv6` 23.2, added 2026-06-15)* |
| **mikrotik** | 4 | RouterOS 6.48.1 / 6.48.6 / 7.18.2 | RouterOS 7.0-7.10 (early v7); CHR (cloud-hosted router); CCR variants |
| **opnsense** | 7 | OPNsense 25.x + config-schema 11.2 CARP HA pair | 22.x / 23.x / 24.x branches (HA-pair gap closed in commit 4686198 via `opnsense/docs` CARP examples; production-deployed HA pairs still welcome) |
| **cisco_nxos** | 12 | NX-OS 9.2(3) / 9.3(3) / 9.3(9) / 9.3(12) / 10.2(7) / 10.3(9) | `nxos_ebgp_loop_prevention` |
| **cisco_iosxr** | 11 | IOS-XR (3 sources: `batfish/lab-validation` + `ios-xr/xrd-tools` + `ios-xr/design`) | an extended ACL (`ipv4 access-list` / `ipv6 access-list`: no configuration has one; flex-algo, an L2VPN bridge group and QoS class-maps are in `iosxr_design_cst_pa3_xr752.cfg`) (remaining `xrd-tools` topos `simple-bgp` / `ospf-bgp-rr` / 8-node `segment-routing` are easy pulls) |
| **aruba_aoscx** | 6 | AOS-CX 10.04 / 10.09 / 10.13 | symmetric-IRB **L3VNI** (`vni N / vrf`); **VRRP**; an operator capture from a non-Aruba-published source (every committed configuration has a `vsx` stanza) |
| **vyos** | 12 | VyOS 1.3 / 1.4 / 1.5 | a **permissive + curly-brace** real capture exercising **`vrf name`** (VRF stays synthetic-validated — see below); a permissive real **set-form** capture |
| **dell_os10** | **9** | — (none states a release) | **a permissively-licensed OS10 `show running-configuration` WITH ITS `! Version` BANNER INTACT.** ⚠️ The ask is now NARROWER than it was: nine MIT-licensed captures landed 2026-09-23, so "any licence-clean OS10 capture" is **no longer** the gap. What is still missing is a licence-clean capture that *states its release*. The blocker is a near-perfect **inverse correlation**, verified against each repository's licence metadata rather than assumed: every source that pins a version (`segusaro/OS10_BGP_EVPN_ansible`, `dell-tsb/dell-mec`, `dell-tsb/dell-dme`, `install-safe-press/gb10-playbooks`) carries **no licence file at all**, while every MIT source (`canu`, `azsupport`, `azlocal`, `dellgeos`, `msnetcfg`) ships its configs banner-stripped. One versioned licence-clean capture promotes the codec to `certified`. Also wanted: **OS9 / FTOS** material (a different grammar this codec deliberately refuses, now also declined by `cisco_iosxe_cli`'s probe) |

---

## High-priority asks

### Junos 19-22.x bridge

We have Junos 15.1, 17.2, 17.3 and 18.4 (legacy), one 23.2 capture
(an EVPN-VXLAN leaf, `tsg8139_evpn_leaf_dhcpv6_junos232.set`), and
25.4 (current).  **Nothing from 19.x to 22.x is represented**, and
23.x is one capture from one source.  Junos grammar
evolved meaningfully through that period — set-form behaviour
around `set vlans <name> vxlan vni`, MPLS-EVPN family expansion,
`set chassis network-services` defaults.  A capture from each of
19.x, 20.x, 21.x, or 22.x would close a real gap.

Realistic sources we'd love to ingest:
* Operator-contributed captures from production MX / EX / QFX in
  any of those versions, sanitized per `BUG_REPORTING.md`
* Public lab repos using Juniper Apstra freeform Jinja templates
  rendered against synthetic data
* CML / vrnetlab demos that boot a 19-22.x Junos image

### FortiOS bridge versions

Current corpus is 7.2.13 + 7.6.6.  The **7.0.x and 7.4.x branches**
are widely deployed and have grammar differences worth pinning:
* 7.0.x: `config system` stanza order has subtle differences
* 7.4.x: introduced `config system standalone-cluster` for native HA
  declaration that 7.2 lacks
* 6.4.x: still common at SMBs; legacy syntax for SD-WAN

A capture per major-minor would be high-impact.

### Arista EOS 4.27+ (current GA train)

Between 4.26 (karneliuk) and 4.32.1F the corpus has nothing, and
4.32.1F is one capture from one source
(`dtn_dcs_7050sx3_48yc8_eos4321.txt`, an EVPN-VXLAN leaf).  4.30+
brought significant changes to EVPN underlay grammar
(`router bgp / address-family evpn / no neighbor X activate` →
opt-in instead of opt-out in some sub-cases) and CloudVision
configuration handlers.  Anyone running an Arista DC fabric in
4.27+ would have a capture that would meaningfully expand coverage,
a spine or a border leaf above all, since the one modern capture is
a leaf.

### MikroTik RouterOS 7.0-7.10 (early v7)

Existing v7 capture is 7.18.2 (recent).  The early v7 series
(7.0 → 7.10) had grammar quirks that got smoothed out — `/interface
bridge` defaults changed, IPv6 ND addressed-prefix syntax was
revised.  Captures from that period would surface migration
behaviours the current codec hasn't been tested against.

### Sub-aspects worth specifically targeting

* **OPNsense 24.x or 23.x `config.xml`** with VLAN tagging on parent
  interfaces (not 802.1Q sub-interfaces).  We have grammar for VLANs
  but no real-capture for that exact form.
* **An Aruba AOS-S stack or VSF fabric of more than one member**
  (2930F VSF; 2930M / 3810M backplane stack): a `show running-config`
  that names ports of a second member (`2/1`, `2/A1`), with its `vsf`
  or `stacking` stanza and a `trunk` that a VLAN lists.  The corpus
  has one-member stacks only (the five-member template is rendered
  with member 1's ports alone), so pairing two stacks member by
  member is tested on configs written for the tests.
* **FortiGate physical-appliance VPN/IPsec heavy config** from any
  OS version.  Current FortiGate fixtures are SD-WAN / firewall
  focussed; an IPsec-heavy capture (multiple phase1-interface /
  phase2-interface stanzas) would exercise different code paths.

---

## How to submit

* **Sanitize first.**  Use `netcanon sanitize` (CLI or web UI) per
  [`BUG_REPORTING.md`](../../../BUG_REPORTING.md).  Real WAN IPs,
  password hashes, RADIUS secrets, hostnames, and personal-identifier
  usernames must be replaced.
* **Confirm license.**  Permissive (Apache / MIT / BSD) or CC0 for
  your own contributions.  Configs you don't have the right to share
  (employer-confidential, customer-deployed-but-not-yours) cannot
  be accepted.
* **Open a fixture submission issue** on
  [GitLab.com](https://gitlab.com/netcanon/netcanon/-/issues/new).  Include the OS version, platform model, sanitization
  notes, and the source provenance.
* **Or open a PR directly.**  Drop the file into
  `tests/fixtures/real/<vendor>/`, add a row to
  [`NOTICE.md`](NOTICE.md) with origin URL + license + what the file
  exercises, and update [`RESULTS.md`](RESULTS.md) if the new fixture
  changes a per-codec coverage tier.

---

## Tier-D — entirely-new codec opportunities

These are vendor / platform classes Netcanon doesn't model yet.
Real-capture donations for these have **double value**: they
demonstrate the platform is worth modelling AND they become the
parser regression fixture once the codec ships.

| Platform | Why it's missing | Highest-value capture source |
|---|---|---|
| Cisco IOS classic | Pre-IOS-XE; still in production at SMB | NTC-templates `tests/cisco_ios/`, NAPALM IOS fixtures |
| Juniper SRX | Security platform; distinct from EX/QFX/MX grammar | Juniper Day One Books PDFs (© Juniper, free download — discovery-only, not direct-import), Junos Genius |
| pfSense | Apache-2.0 (per `pfsense/pfsense` repo); structurally similar to OPNsense `config.xml`, could share codec layer | `sheridans/pfopn-convert` fixtures (BSD-2), `pfsense/pfsense` factory default, pfSense forum captures |

> **Already shipped (no longer Tier-D).**  `cisco_nxos`, `cisco_iosxr`,
> `aruba_aoscx`, and `vyos` graduated from this list — they are
> certified codecs with real-capture corpora, now tracked in the
> [Current corpus snapshot](#current-corpus-snapshot) above.  Their
> remaining per-codec grammar gaps live in that table's "Notable gaps"
> column; the VyOS **`vrf name`** gap (VRF stays synthetic-validated
> until a permissive curly-brace real capture lands) is the
> highest-leverage outstanding ask.

If you're a maintainer at any of these vendors and would like to
collaborate on bringing your platform into Netcanon's matrix, open
an issue and we'll work the details.

---

## Cross-vendor canonical-model enrichment (v0.2.0+)

These aren't fixture gaps — they're **canonical-model gaps** in the
existing codecs.  A real capture exercising the surface already
exists in the corpus (or is one of the Tier-D batfish snapshots
above), but the canonical intent tree has no place to put the
parsed value, so it parses-and-ignores today.

### VRRP / HSRP / anycast-gateway (highest leverage)

**Shipped in v0.2.0: commits `c5da044` (Wave A schema) + `e542b49`
(Waves B + C, 7-codec wire-up).**  See
[`docs/v0.2.0-planning/01-vrrp-canonical/IMPLEMENTED.md`](../../../docs/v0.2.0-planning/01-vrrp-canonical/IMPLEMENTED.md)
and [`docs/v0.2.0-planning/02-anycast-gateway/IMPLEMENTED.md`](../../../docs/v0.2.0-planning/02-anycast-gateway/IMPLEMENTED.md)
for the closure stubs + deferral notes.  The per-vendor grammar
tables below remain useful reference for future codec additions
(NX-OS HSRP / IOS-XR VRRP land alongside their codecs in v0.3.0+).

The universal Layer-3 redundancy primitive.  Every shipped codec
has a vendor-native grammar for it.

| Vendor | Grammar | Where in corpus | Wire-up state |
|---|---|---|---|
| Cisco IOS-XE | `interface ... / vrrp N ip X / vrrp N priority P` | `batfish_iosxe_basic_vrrp.txt` | shipped (classic + modern AF group-id shell, lossy on AF priority) |
| Cisco NX-OS | `interface Vlan10 / hsrp N { preempt; ip X }` | `batfish_nxos_hsrp_nxos1.txt` + `batfish_nxos_hsrp_nxos2.txt` | shipped (read as a group whose `mode` is hsrp; NX-OS renders every group as `hsrp`, declared lossy) |
| Arista EOS | `interface Vlan10 / ip address virtual X/Y` (VARP) | indirectly in `batfish_labval_dc1_leaf2a_eos4230.txt` + `batfish_eos_evpn_vlan_based_leaf.txt` | shipped (classic + modern multi-line + VARP) |
| Juniper Junos | `set interfaces irb unit N family inet address X virtual-gateway-address Y` (anycast) **or** `vrrp-group N virtual-address X` (classic) | `ksator_labmgmt_qfx10k2_junos173.set` (anycast form) | shipped (classic + anycast + per-unit MAC overrides) |
| Aruba AOS-S | `router vrrp / ipv4 enable` + `vlan N / vrrp vrid N / owner\|priority / virtual-ip-address X / enable` | not in corpus | shipped (parse + render); parser now accepts the **real** `vrrp vrid` grammar (no `ip` prefix) per AOS-S 16.10 CLI ref — a real forum-share capture can now be imported (donor-blocked: forum snippets only, no full running-config) |
| FortiGate | `config system interface / edit X / config vrrp / edit N / set vrip X` | not in corpus | shipped (parse + render; IPv6 groups in `config ipv6 / config vrrp6`; fixture still wanted) |
| MikroTik | `/ip address vrrp` (older) or `/ip vrrp` | not in corpus | shipped (two-stage `/interface vrrp` + `/ip address` correlation; fixture still wanted) |
| OPNsense (CARP) | `<virtualip><vip><mode>carp</mode>...` | not in corpus | shipped (CARP variant via `mode="carp"` discriminator; fixture still wanted) |

Canonical surface as shipped: **HYBRID resolution** (per
`docs/v0.2.0-planning/README.md` § "Cross-task synthesis").  Classic
FHRP lives on `CanonicalInterface.vrrp_groups: list[CanonicalVRRPGroup]`
with `mode in {"vrrp", "hsrp", "carp"}` discriminator; anycast lives
on `CanonicalIPv4Address.virtual_gateway_address` /
`CanonicalIPv6Address.virtual_gateway_address` per-IP plus a
chassis-wide `CanonicalIntent.anycast_gateway_mac` — NOT merged into
the VRRP group.  Total: 6079 insertions, +180 tests across Wave A
schema (31) + Waves B+C codec wire-up (149).

### Anycast gateway (Tier-2 enrichment, after VRRP/HSRP)

**Shipped in v0.2.0 across 3 codecs: commit `e542b49`.**  Distinct
from VRRP in semantics — anycast-gateway has no group ID, just a
stable IP that's present on every leaf and never moves on host
migration.  The DC-fabric audience cares most.

| Vendor | Grammar | Wire-up state |
|---|---|---|
| Arista EOS | `ip address virtual X/Y` (VARP) | shipped (system MAC + IPv4/IPv6 VARP + `secondary` trailer) |
| Juniper Junos | `family inet address X virtual-gateway-address Y` + `virtual-gateway-v4-mac Z` | shipped (per-unit MAC overrides, IRB-to-VLAN fold preserves new fields) |
| Cisco NX-OS | `fabric forwarding anycast-gateway-mac X` (system) + per-SVI `ip address X anycast` + `fabric forwarding mode anycast-gateway` | shipped (system MAC + per-SVI marker, which mirrors the SVI's IPv4 address as the anycast address; IPv6 anycast is read and ignored) |
| Cisco IOS-XE | `fabric forwarding mode anycast-gateway` (SD-Access) | shipped (per-SVI mirror semantics + system anycast-gateway-mac in 3 MAC formats) |

Resolution: independent per-address fields (NOT merged with VRRP)
— see `docs/v0.2.0-planning/02-anycast-gateway/IMPLEMENTED.md`.
The remaining 4 codecs (cisco_iosxe NETCONF stub, aruba_aoss,
fortigate_cli, mikrotik_routeros, opnsense) declare anycast
`unsupported` — their grammar doesn't model anycast natively.
