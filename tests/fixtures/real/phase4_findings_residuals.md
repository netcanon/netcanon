# Phase 4b findings — residual `CODEC_BUG` cells (2026-06-13 triage)

After the **capability-aware anycast reclassification** landed in
`tools/run_phase4_reconciliation.py` — the reconciler now reads each target
codec's `_CAPS` and treats anycast-companion drift (`virtual_gateway_*`) to
an anycast-**unsupported** target as `EXPECTED_UNSUPPORTED` rather than
`CODEC_BUG` — the 424-cell / 45-real-fixture mesh leaves **5 residual
`CODEC_BUG` cells**.

> **Cell/fixture counts are as-of this 2026-06-13 triage.**  The mesh has since
> grown (1224 cells at HEAD); the live totals + the current residual cell list
> are in [`PHASE4_RECONCILIATION.md`](PHASE4_RECONCILIATION.md).  The cell list
> below was **re-verified against `_phase4_runs/latest.json` on 2026-08-13**:
> the count still holds at 5, but row #4 had drifted and is corrected here —
> the `juniper_junos → fortigate_cli` / `vlans[].id` cell named by the previous
> revision **exists nowhere in the mesh**, and `fortigate_cli` does not appear
> in the residual set at all.  Re-verify this list against `latest.json`
> whenever the count is quoted: the 2026-07-12 HEAD review (finding D19)
> refreshed the *count* and explicitly asserted the cell list still matched,
> which was already untrue.

All 5 were triaged as **benign methodology / modelling artifacts — not
codec defects**; four of them were not (#1, #2, #4 and #5, closed below), and
#3 is counted no longer.  None is left.  Documented here (per the Phase 4b convention) so the count
in `PHASE4_RECONCILIATION.md` reads as *explained* rather than as open
alarms.

> Triage origin: a 13-cell `CODEC_BUG` sweep prompted the reconciler fix.
> 8 of the 13 were the v0.2.0 anycast surface (arista VARP / junos
> anycast-gateway → cisco_iosxe-NETCONF / opnsense targets that declare
> anycast unsupported) and are now auto-classified `EXPECTED_UNSUPPORTED`.
> These 5 remain because they are cross-field / structural differences,
> not a single `_CAPS`-declared-unsupported path.

| # | Source → Target | Fixture | Field | Root cause | Verdict |
|---|---|---|---|---|---|
| 1 | arista_eos → cisco_iosxe_cli | `batfish_eos_evpn_vlan_based_leaf.txt` | `vlans` | **Closed.** The EOS parser read `ip address virtual <X>` as a gateway with no address of the interface's own, and put on the VLAN a record of the address alone, which here was an empty one. The line is the interface's own address and its gateway in one; the record holds both, and the VLAN's is a copy of it. | closed — it was a fault of the EOS codec |
| 2 | arista_eos → cisco_iosxe_cli | `batfish_labval_dc1_leaf2a_eos4230.txt` | `vlans` | **Closed.** Same as #1. | closed |
| 3 | juniper_junos → aruba_aoss | `ksator_labmgmt_qfx10k2_junos173.set` | `vlans[].ipv4_addresses` | Junos carries the SVI address on the `irb` **interface**; Aruba's SVI-on-VLAN model (`absorbs_svi_into_vlan`) relocates it onto the **VLAN** record. The address survives — it's on a different canonical field (`source=[]`, `target=[10.231.0.7]`). | benign — SVI projection asymmetry |
| 4 | juniper_junos → cisco_iosxe_cli | `jnprautomate_mnha_vsrx_a_junos.set` | `interfaces[].ipv4_addresses` | **Closed.** Junos `lo0.10` carries three /32 addresses, which the platform holds as equals and the parser marked as such. IOS-XE was written one primary and two `secondary`, by position; EOS, NX-OS, IOS XR, AOS-CX and OS10 were written three lines with no `secondary`, of which the switch keeps the last. The tree has a primary address and marks the others now, whoever made it. | closed |
| 5 | cisco_iosxe → cisco_iosxe_cli | `kitchen_sink.xml` (synthetic) | `interfaces[].ipv4_addresses` | **Closed.** Same as #4: the OpenConfig list marks none of the three. | closed |

## Why these aren't auto-reclassified (and aren't worth forcing)

This is what the triage said, and what became of it.  Unlike the anycast
surface — where the target codec's `_CAPS` declares the path unsupported,
giving the reconciler an authoritative, general signal — the 5 were taken for
**cross-field / structural** differences the field-by-field reconciler can't
distinguish from real loss without cross-field-aware comparison:

* **#1 / #2** — closed: this triage called them a marker with no data
  behind it.  They were the sign of a real loss: an SVI whose only line
  was `ip address virtual` was written with no address of its own on every
  target that asks for one.
* **#3** — needs interface↔VLAN cross-field awareness (the address moved,
  it wasn't lost).
* **#4 / #5** — closed: this triage called them a correct primary/secondary
  normalisation, which on IOS-XE they were.  They were the sign of a real
  loss on five other targets, which were written several addresses with no
  `secondary` and keep one of them.  Those cells were not counted: the
  comparison left the mark out as cosmetic.  It is compared now.

So "benign" was wrong for four of the five, each time in the same way: the
cell that was counted was right, or nearly, and the loss was in a cell beside
it that nothing counted.  A cell of this class is read together with the same
field on every other target before it is called an artifact.

## See also

* `tools/run_phase4_reconciliation.py` — `_target_anycast_declaration` /
  `_drift_is_anycast_companion_only` implement the capability-aware
  reclassification described above.
* `tests/unit/audit/test_run_phase4_reconciliation.py` — guards the
  reclassification (anycast→unsupported-target reclassifies; real IP drift
  and anycast-supporting targets stay `CODEC_BUG`).
