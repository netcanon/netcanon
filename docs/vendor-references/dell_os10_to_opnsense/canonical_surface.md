# Dell OS10 → OPNsense: measured canonical surface

<!-- a-vlans-address -->
> **Update 2026-12-21 — OPNsense writes an address held on a VLAN record.**  This page was measured when the opnsense renderer wrote an address only from an interface record and its matrix declared `/vlans/vlan/ipv4/address/ip` lossy.  Where a VLAN carries an address and no interface stands for it, the render writes a zone on the VLAN's device with the address, and the matrix declares the path supported.  No measurement of this pair moved: the interface the source states holds the address as well.  Sentences below that quote the old declaration describe the render before that change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__opnsense.yaml`.

<!-- opnsense-snmp-plugin -->
> **Update 2026-12-21 — OPNsense's SNMP settings are the os-net-snmp plugin's.**  This page was written when the opnsense codec read and wrote a `<snmpd>` block with its `<traphost>` entries.  OPNsense removed the plugin that read it in 19.1 ("os-snmp removed, please use os-net-snmp instead", 19.1.r1 release notes).  The codec now writes `<OPNsense><netsnmp><general>` (`enabled`, `community`, `syslocation`, `syscontact`), and no trap host, since the plugin has no setting for one: each is a `review:` comment and the job is `partial`.  As a source it reads the settings of the service that runs, the plugin's or an enabled `<snmpd>` block's, and gives the settings of one that does not a row.  What the page says below of `<snmpd>`, trap hosts and `snmpd.conf` describes the codec before that change.

<!-- os10-management-plane -->
> **Update 2026-11-12 — OS10 reads and writes its management plane.**  This page was measured when the dell_os10 parser read no `ip domain-name`, `ip name-server`, `ntp server` or `logging server` line and its renderer wrote none.  It now reads each in its bare form and writes it (an NTP or syslog server as a host name or an address, at most three name servers, a value the form does not take left out under a `! review:` line), and the four keys are measured again: `domain` good (none of the 10 cells states one); `dns_servers` good (preserved on 3, both sides empty on 7 of 10 cells); `ntp_servers` unsupported (dropped on 3, both sides empty on 7 of 10 cells); `syslog_servers` unsupported (dropped on 2, both sides empty on 8 of 10 cells).  The sections below for these keys keep the measurement of their date; `tests/fixtures/cross_vendor_expectations/dell_os10__opnsense.yaml` holds the current one.

Cached measurement backing
`tests/fixtures/cross_vendor_expectations/dell_os10__opnsense.yaml`.

**Source of every number here:** a full `tools/run_full_mesh.py` pass over the committed corpus, reconciled with `tools/run_phase4_reconciliation.py`. Per-key dispositions were resolved through the audit's own `actual_disposition()` rather than inferred from the drift shape, so this file and the ratchet agree by construction.

- Fixture cells: **1**
- Render errors: **0** · re-parse errors: **0**
- Retrieved: 2026-09-21

> **2026-10-20:** a member of a LAG is now written onto OPNsense in its
> lagg's `<members>` alone, since OPNsense adds only an unassigned
> interface to a LAGG.  A member's own description and MTU are no longer
> written (a comment in the `<lagg>` names what is left out), so the
> zero-drift figures below for `description` and `mtu` predate that change; the
> paired expectation YAML has the current measure.

> **No device-vendor documentation was consulted for this file.** Everything below is derived from in-repo artefacts: the two codecs' `CapabilityMatrix` declarations and the measured mesh run. Where a disposition rests on a declaration rather than an observed round-trip, the YAML says so explicitly.

## Why the dispositions could not be written in advance

The binding constraint on this pair is not the capability matrices, it is `test_no_new_pair_declares_a_loss_it_never_observes`: a pair absent from `_UNEVIDENCED_BASELINE` is allowed **zero** fields that are declared lossy/unsupported but never observed to drift. So a field this corpus preserves on every cell must be `good` — hedging it to `lossy` fails the build exactly as under-declaring a real loss does. Every row below was measured first.

⚠️ **Thin source corpus.** `dell_os10` has no committed real-capture corpus — its OS10 captures carry live password hashes and are held out-of-tree — so this direction measures the synthetic kitchen-sink fixture only. Fields that fixture does not populate are recorded as trivially empty rather than claimed either way.

## Structural finding

Across the 1 cell, 14 source interface records produce 14 re-parsed records — the interface inventory is intact.

> **Since the VLAN-device change** (this file was measured before it): no source record is lost, but the inventory now **grows**. A VLAN that has no SVI in the source is written as a `<parent>_vlan<id>` `<vlan>` device (`port-channel100_vlan1` on the kitchen sink), which the OPNsense parser reads back as an interface record of its own (`ianaift:l3ipvlan`). And a VLAN's name no longer comes back: an OPNsense `<vlan>` has no name of its own, so the OPNsense parser names a VLAN after its device (`<vlanif>`: the SVI's name, `vlan461`, where the source has one) and reads `<descr>` — where the render writes the VLAN's name, OS10 stating no VLAN description — as its description. `TENANT-A-GATEWAY` comes back as the description of a VLAN named `vlan461`. The pair's expectation YAML holds the current dispositions: `interfaces[].name`, `vlans[].name` and `vlans[].description` are `lossy`.

## Disposition summary

| Disposition | Fields |
|---|---|
| `good` | 20 |
| `lossy` | 9 |
| `unsupported` | 10 |
| `not_applicable` | 7 |

Counted before the VLAN-device change, which moved three fields from `good` to `lossy` (see the structural finding); the pair's expectation YAML holds the current disposition.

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
| `interfaces[].description` | good | 1 | 0 | 0 |
| `interfaces[].enabled` | good | 1 | 0 | 0 |
| `interfaces[].interface_type` | lossy | 0 | 1 | 0 |
| `interfaces[].ipv4_addresses` | good | 1 | 0 | 0 |
| `interfaces[].ipv6_addresses` | good | 1 | 0 | 0 |
| `interfaces[].lag_member_of` | good | 1 | 0 | 0 |
| `interfaces[].mtu` | good | 1 | 0 | 0 |
| `interfaces[].name` | lossy | — | — | — |
| `interfaces[].vrrp_groups` | lossy | 0 | 1 | 0 |
| `lags` | good | 1 | 0 | 0 |
| `local_users` | lossy | 0 | 1 | 0 |
| `local_users[].hashed_password` | lossy | 0 | 1 | 0 |
| `local_users[].name` | good | 1 | 0 | 0 |
| `local_users[].role` | lossy | 0 | 1 | 0 |
| `ntp_servers` | unsupported | 0 | 0 | 1 |
| `radius_servers` | not_applicable | 0 | 0 | 1 |
| `raw_sections` | good | 0 | 0 | 1 |
| `routing_instances` | lossy | 0 | 1 | 0 |
| `routing_instances[].description` | lossy | 0 | 1 | 0 |
| `routing_instances[].name` | lossy | 0 | 1 | 0 |
| `snmp.community` | good | 1 | 0 | 0 |
| `snmp.contact` | good | 1 | 0 | 0 |
| `snmp.location` | good | 1 | 0 | 0 |
| `snmp.trap_hosts` | good | 1 | 0 | 0 |
| `snmp.v3_users` | unsupported | 0 | 1 | 0 |
| `static_routes` | unsupported | 0 | 1 | 0 |
| `syslog_servers` | unsupported | 0 | 0 | 1 |
| `timezone` | unsupported | 0 | 0 | 1 |
| `vlans[].description` | lossy | — | — | — |
| `vlans[].id` | good | 1 | 0 | 0 |
| `vlans[].ipv4_addresses` | lossy | 0 | 1 | 0 |
| `vlans[].name` | lossy | — | — | — |
| `vlans[].tagged_ports` | unsupported | 0 | 1 | 0 |
| `vlans[].untagged_ports` | unsupported | 0 | 1 | 0 |
| `vxlan_vnis` | unsupported | 0 | 0 | 1 |
| `vxlan_vnis[].mcast_group` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vlan_id` | not_applicable | 0 | 0 | 1 |
| `vxlan_vnis[].vni` | unsupported | 0 | 0 | 1 |

The three rows shown `—` were measured `good` before the VLAN-device change; their counts are left out rather than restated, and the structural finding above says what changed.

## Observed loss mechanisms

### `anycast_gateway_mac` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> System-wide anycast-gateway MAC parses-and-ignores in v1.  Schema exists on CanonicalIntent; wire-up scheduled for v0.2.0 Wave C.

### `interfaces[].interface_type` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OS10 interface-type is inferred from the name prefix (ethernet -> ethernetCsmacd, vlan -> l3ipvlan, port-channel -> ieee8023adLag, loopback -> softwareLoopback, mgmt -> ethernetCsmacd).  Inference is best-effort and will not recover every IANA type a cross-vendor source carried.

### `interfaces[].vrrp_groups` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OPNsense's <virtualip> hosts CARP-only HA groups in the v1 wire-up.  CanonicalVRRPGroup records with mode='vrrp' or mode='hsrp' are not written on render, and a review comment under <virtualip> says so — OPNsense has no native HSRP wire protocol, and its pure-VRRP mode under <virtualip> is rarely deployed and not yet emitted by this codec.  Only mode='carp' round-trips.  Additionally, the advskew↔priority mapping (priority = 254 - advskew) preserves relative HA-pair ordering but not exact election timing — VRRP priorities are advisory weights, CARP advskews are advertisement-interval offsets, so cross-protocol migration loses the timing semantics.

<!-- a-typed-password-is-not-a-hash -->
> **Update 2026-10-20 — a password as typed is refused on OPNsense.**  OPNsense takes a password into its config only as a hash; up to 0.7.7 a typed password was written into `<password>` as it stood, which opened nothing.  The two Azure Local ToR captures hold each of their 2 accounts' passwords as typed (a template placeholder), so those 4 accounts are now refused, a `review:` comment naming each in place of the account; the kitchen sink's 2 `$6$` accounts arrive.  Measured after the change: **2 of 6** accounts arrive across the 3 cells that populate users.  The counts below describe the code before the change.  Current dispositions are in `tests/fixtures/cross_vendor_expectations/dell_os10__opnsense.yaml`.

### `local_users` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].hashed_password` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `local_users[].role` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `ntp_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no <system><timeservers>; intent.ntp_servers are dropped on migration.

### `routing_instances` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

Sample: `all 2 routing_instances dropped`

### `routing_instances[].description` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> The OS10 `ip vrf <name>` stanza carries no description line; the VRF renders, its description does not.

### `routing_instances[].name` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

### `snmp.v3_users` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OPNsense's SNMPv3 user store lives in the bsnmpd / net-snmp plugin's own configuration format (``/usr/local/etc/snmpd.conf`` createUser lines), not in the config.xml this codec reads.  Tier-3 carry-through is not wired; operators re-declare v3 users on the target after migration.

### `static_routes` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> Parse harvests routes (the <gateways> default route + <staticroutes>/<route> entries, resolving named gateways to their IP; promotion #15), but the config.xml renderer emits no <staticroutes>/<route> block, so the ENTIRE route is dropped on render. Declared unsupported (block): the record does not survive, which is not a lossy round-trip (audit f92e97a T0-1; severity corrected in the scope re-weight wave).

Sample: `all 3 static_routes dropped`

### `syslog_servers` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no remote-syslog config; intent.syslog_servers are dropped on migration.

### `timezone` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> Render emits no time-zone stanza; intent.timezone is dropped on migration.

### `vlans[].ipv4_addresses` — lossy

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> Renders VLAN SVI / management L3 only from a sibling interface stanza; an L3 address carried on the VLAN record itself (the Junos irb / Aruba SVI-on-VLAN shape, folded onto CanonicalVlan.ipv4_addresses) is dropped on render because this codec does not synthesize an SVI from the VLAN record. Declared lossy so validate_against surfaces the loss instead of reporting severity:ok (blind-audit 3ec11f3 T0-2).

### `vlans[].tagged_ports` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OPNsense binds a VLAN to a single parent sub-interface; multi-port tagged membership (switchport's VLAN-centric twin) is dropped on render.

### `vlans[].untagged_ports` — unsupported

Drifted on 1 of 1 cells (preserved on 0, both sides empty on 0).

> OPNsense binds a VLAN to a single parent sub-interface; multi-port untagged membership (switchport's VLAN-centric twin) is dropped on render.

### `vxlan_vnis` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> VXLAN not modelled — OPNsense is a firewall codec.

### `vxlan_vnis[].vni` — unsupported

Drifted on 0 of 1 cells (preserved on 0, both sides empty on 1).

> VXLAN not modelled — OPNsense is a firewall codec.
