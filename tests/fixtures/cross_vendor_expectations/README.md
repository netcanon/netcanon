# Cross-vendor expectation YAML — schema spec

This directory holds **per-pair vendor-doc-grounded expectations** for
cross-vendor translation fidelity.  One YAML file per ordered
(source, target) codec pair, named `<source>__<target>.yaml` (double
underscore separator).

These files turn the mechanical drift matrix in
`tests/fixtures/real/CROSS_MESH_RESULTS.md` into actionable judgement:
"this field drifted because Junos doesn't model it" vs "this field
drifted and that's a codec bug".  Each per-field record cites the
vendor documentation that grounds the assessment; cited docs are
cached in `docs/vendor-references/<source>_to_<target>/` so external
URL rot doesn't invalidate the audit.

## File naming

```
<source_codec>__<target_codec>.yaml
```

Where the codec names match `CodecBase.name` (e.g. `arista_eos`,
`juniper_junos`, `cisco_iosxe_cli`).  Use a double underscore to
separate; single underscores appear inside multi-word codec names.

Reverse pairs are independent files — `arista_eos__juniper_junos.yaml`
and `juniper_junos__arista_eos.yaml` are not assumed symmetric.  A
field can be "good" one way and "lossy" the other (e.g. Junos models
per-unit interface detail Arista doesn't, so Junos → Arista loses
detail Arista → Junos doesn't have to lose).

## Schema

```yaml
meta:
  source_vendor: <codec_name>           # CodecBase.name of the source codec
  target_vendor: <codec_name>           # CodecBase.name of the target codec
  primary_use_case: <free-text>         # what migration this pair is most relevant to
  certainty: high | medium | low        # confidence calibration over the per-field assessments
  references:
    - id: <stable-handle>               # used by per_field_expectation entries
      path: <repo-relative path to curated markdown>
      title: <human-readable doc title>
      source_url: <vendor doc URL>
      retrieved: <YYYY-MM-DD>
      excerpt: <optional 1-2 sentence quote>      # optional

per_field_expectation:
  <canonical-field-key>:
    disposition: good | lossy | unsupported | not_applicable
    note: <optional positive note>                # optional, present on 'good' or 'lossy'
    reason: <required for lossy / unsupported>    # absent for 'good' / 'not_applicable'
    references: [<id>, <id>, ...]                 # optional list of meta.references[].id
```

### Field keys

Field keys mirror the dotted path through `CanonicalIntent`.  Top-level
scalars use their direct name (`hostname`, `domain`).  List fields can
be addressed at the list level (`syslog_servers`) when the disposition
applies uniformly, OR at a sub-field level using `[].field` notation
(`interfaces[].name`, `vlans[].name`, `vxlan_vnis[].udp_port`).
Single-value sub-objects use dot notation (`snmp.communities`,
`snmp.v3_users`).

The full enumeration of top-level fields is the union of the public
attributes on `CanonicalIntent` in `netcanon/migration/canonical/intent.py`.
Every authored YAML file should walk the whole list — fields not
researched yet should still appear with `disposition: lossy` +
`reason: "deferred to subsequent audit pass"` rather than be silently
omitted, so the coverage gap is explicit.

### Disposition values

- **`good`** — both vendors model the concept, the canonical
  representation captures the cross-vendor surface, and a typical
  config round-trips with semantic preserved.  No `reason` required.
  Optional `note` for clarifying details.
- **`lossy`** — the canonical model carries the data but a typical
  cross-vendor render drops nuance the source had.  Common causes:
  vendor-specific syntax quirks, hash-format incompatibility,
  policy-statement plumbing that doesn't survive without a richer
  canonical model.  `reason` REQUIRED; cite at least one reference
  unless the loss is internally documented (e.g. a codec
  `CapabilityMatrix` `LossyPath` entry).
- **`unsupported`** — the target vendor doesn't model the concept at
  all (in the auto-render canonical-portable form), so the renderer
  emits a comment / TODO marker / nothing.  `reason` REQUIRED.
- **`not_applicable`** — the field is structurally absent on the
  source vendor's wire format (e.g. `apply_groups` is a Junos-only
  concept; sources from any other vendor never populate it).  `reason`
  not strictly required if obvious; `note` is fine for clarification.

### Certainty calibration

`meta.certainty` flags the whole pair's confidence:

- **`high`** — author has working DC experience with both vendors AND
  vendor docs were cited for every non-trivial field.  Tighten this
  bar over time as the cross-mesh audit matures.
- **`medium`** — most fields cited; some assessments derive from
  general principles (e.g. "both support standard NTP") without a
  per-field doc lookup.
- **`low`** — multiple fields tagged `lossy` with `reason: deferred`.
  Schedule a re-pass before relying on this file.

## Authoring workflow

1.  Read `netcanon/migration/canonical/intent.py` end-to-end to
    enumerate every top-level field.
2.  For each field, read the source codec's `CapabilityMatrix` (in
    `netcanon/migration/codecs/<source>/codec.py`) and the target
    codec's matrix.  Drift only matters when both list it as
    `supported`.
3.  Search vendor docs (Arista TechHub, Junos TechLibrary, Cisco
    Configuration Guides) for the canonical concept.  Use `WebFetch`
    to grab the page, summarise into
    `docs/vendor-references/<source>_to_<target>/<topic>.md`, and
    cite by `id` in the YAML.
4.  A reason or a note may say what the committed inputs show, in
    one of the sentences `tools/refresh_measured_counts.py` lists:
    `Measured over N cells: drifted on a, preserved on b, both sides
    empty on c`, `Preserved on P of N cells; no cell drifts`, `all N
    cells are empty on both sides`, `Drifts on D of N cells`, `Empty
    on all N cells` and the others there.  The numbers are counts of
    the reconciliation's cells for the pair and field ("all N cells"
    is every cell of the pair), and
    `tests/integration/test_cross_mesh_ci_guard.py` holds each
    sentence to its run, a sentence such as "no cell drifts", "the
    whole list drifted" or "drifts on" by what it says as well as by
    its numbers.  "All N cells" followed by a clause ("preserved on
    all 5 cells that carry IPv6") is read as the cells that populate
    the field, so it is untrue where the field is empty on some of
    the cells the clause counts ("all 4 cells that carry an SNMP
    block", of a contact set on 3): say that as "preserved on 3 of 7
    cells, and empty on both sides on the other 4".  A count of some
    of the cells ("on 2 of 5 cells that carry data") and a comment
    line are not read.
    Write them with `python tools/refresh_measured_counts.py --write`,
    and after a change that moves them run it again; a sentence it
    names as untrue whatever its numbers is rewritten by hand.  A count
    of cells in other words ("on the 4 cells with a VLAN") is held to
    no run, so give one only where nothing would ever need to change
    it.  `tests/unit/audit/test_refresh_measured_counts.py` pins how
    many each pair's notes give, compared for equality: a new one fails
    there until it is written as one of these sentences, and one taken
    out until its pin is lowered.  A reference's `title` and the file's
    header comments count no cells of a run ("6 fixture cells", "0
    render errors", a tally of the dispositions): the same test module
    fails for one.

    **A new input under `tests/fixtures/real/` or
    `tests/fixtures/synthetic/` moves these counts for every pair of
    its source**, whatever the change around it is for.  All three, in
    this order, before the change is pushed:

    1. `python tools/run_full_mesh.py --matrix`, then
       `python tools/run_phase4_reconciliation.py --write-baseline`
       (the table and the baseline, in a commit of their own);
    2. `python tools/refresh_measured_counts.py --archive
       tests/fixtures/real/_phase4_runs/<the run just made>.json
       --write`, which needs no second run of the mesh.  Read each
       sentence whose DRIFTED count went up: a count made equal to the
       run hides a new loss as well as it follows an old one;
    3. `pytest tests/integration/test_cross_mesh_ci_guard.py`, the test
       that fails where step 2 was left out.

    Then the test modules that read every input.  Most of them name no
    folder: they call `_captures()`, of
    `tests/unit/migration/test_a_review_line_holds_the_job.py`, or a
    `_captures`, `_committed` or `_corpus` of their own.  A search for
    the folder's path does not find them; `grep -rlE
    "\b_(captures|committed|corpus)\w*\(" tests` does.
5.  Honest classification beats optimistic.  When you can't decide
    after ~5 minutes, mark `lossy` with `reason: "deferred to
    subsequent audit pass"` and move on — `meta.certainty` already
    flags incomplete pairs.

## See also

- [`docs/vendor-references/README.md`](../../../docs/vendor-references/README.md)
  — citation cache layout.
- [`tests/fixtures/real/CROSS_MESH_RESULTS.md`](../real/CROSS_MESH_RESULTS.md)
  — the mechanical drift matrix these YAMLs interpret.
- [`netcanon/migration/canonical/intent.py`](../../../netcanon/migration/canonical/intent.py)
  — the canonical schema whose top-level fields drive the YAML key list.
