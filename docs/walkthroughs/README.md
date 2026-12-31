# Walkthroughs

Narrative walkthroughs of real-world migration scenarios.  Where the
[per-vendor pages](../vendors/) are reference docs ("what does Netcanon
do for vendor X?"), these are *workflow* docs ("you have a fleet of X
and want to migrate to Y — here's the path, the friction points, and
the manual review checklist at the end").

Each walkthrough is paired with a reproducible demo scenario in
[`tools/demo.py`](../../tools/demo.py).  Run the demo to see exactly
what the operator sees:

```bash
python tools/demo.py --list                 # show every available pair
python tools/demo.py --pair cisco__junos    # run a specific scenario
```

Each walkthrough names one scenario, and what it shows of that
scenario's printout is held to the printout by a test
(`TestTheWalkthroughExcerpts` in `tests/unit/tools/test_demo.py`):
a block under "Actual demo output:" is the printout as printed, any
other block an excerpt of one section, with `...` for lines left out.

## The pages

| Walkthrough | Demo scenario | Frame |
|---|---|---|
| [Cisco IOS-XE → Juniper Junos](cisco_iosxe_to_junos.md) | `cisco__junos` | Data-center leaf migration: VLANs + interfaces + static routes |
| [FortiGate → MikroTik RouterOS](fortigate_to_mikrotik.md) | `fortigate__mikrotik` | Branch-firewall consolidation: DNS + interfaces + DHCP pools; `partial` on purpose, for the firewall policy it leaves out |
| [Aruba AOS-S → Arista EOS](aruba_to_arista.md) | `aruba__arista` | Switch refresh: VLAN-centric → port-centric grammar |
| [Cisco NX-OS → Dell OS10](cisco_nxos_to_dell_os10.md) | `nxos__os10` | Data-centre leaf refresh: LACP trunk, routed uplink, vPC left for VLT |

## Walkthrough format

Every walkthrough follows the same shape:

1. **Scenario** — operator's situation in 1-2 sentences
2. **What Netcanon does for you** — what's covered + what's not
3. **Run the demo** — copy-pasteable command + sample output
4. **Tier-3 boundary** — what gets dropped on this pair and why
5. **Manual review checklist** — what to verify after the rendered config is delivered, before applying to a target device
6. **See also** — capabilities matrix, vendor pages, troubleshooting

The walkthroughs are intentionally short.  They give operators a
30-second answer to "should I be using Netcanon for this migration?"
and a 5-minute answer to "what's the actual workflow look like?".
The deep technical detail lives in the per-vendor pages and the
capability matrix.

## Why these four pairs

The four scenarios were picked to span:

* **Different paradigms** — Cisco's per-interface vs Junos's
  VLAN-centric; AOS-S banner-positional vs Arista per-port; FortiOS
  nested `config` blocks vs RouterOS `/path` form; NX-OS's trunk
  native VLAN vs OS10's access VLAN on a trunk.
* **Different scope** — access switch / branch firewall / data-centre
  leaf; Tier-1 only vs a Tier-3 section left for the operator.
* **Different operator workflows** — campus access, branch firewall,
  switch refresh, data-centre leaf refresh.

At most one of the four has a firewall at either end (the scope rule
in `AGENTS.md`, held by `tests/unit/migration/test_scope_boundary.py`):
Netcanon translates a firewall's L2/L3 layer only.  The OPNsense →
Junos walkthrough was retired for the NX-OS → OS10 one; see
[`../vendors/opnsense.md`](../vendors/opnsense.md) for what the
OPNsense codec translates.

If your migration doesn't match one of these four exactly, the closest
walkthrough still applies — the matrix-honesty discipline (what's
supported, lossy, unsupported per pair) is the same regardless.

## See also

- [`../vendors/`](../vendors/) — per-vendor reference pages
- [`../CAPABILITIES.md`](../CAPABILITIES.md) — full capability matrix
- [`../HOW_WE_TEST.md`](../HOW_WE_TEST.md) — the cross-mesh audit
- [`../TROUBLESHOOTING.md`](../TROUBLESHOOTING.md) — when a walkthrough
  doesn't translate cleanly for your input
- [`../../BUG_REPORTING.md`](../../BUG_REPORTING.md) — submit a
  fixture / bug
- [`../../tools/demo.py`](../../tools/demo.py) — the runnable demo
  script paired with these walkthroughs
