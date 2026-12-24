# Port ids from evidence

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** take a target-profile port id from `format_port_identity`, a
  sibling model, or recall.  A profile id is written **verbatim** into the
  generated config when an operator picks it, so it must be the name the
  hardware itself prints: take it from a capture of that exact model or the
  vendor's own documentation, and grade it (`evidence` + `evidence_ref`).  If
  the right name is not established for that model, **flag** the profile
  (`evidence: inferred` + `caveat`) rather than swapping one plausible name
  for another.  Failure mode: a third of the shipped profiles named ports the
  device does not have — `1/A1` uplinks on a switch with no module slot, a
  stacking module and a power supply offered as 40G uplink modules, an
  AOS-CX switch filed under AOS-S — because the authoring guide said to
  derive ids from the formatter, and because part numbers were paired with
  the wrong row of a vendor table.  Two corollaries.  (1) A port's name is a
  function of the model **and** its deployment state (stacking, breakout,
  port speed), so a profile describes one state and says which.  (2) A
  self-consistency check is worthless here: a profile that agrees with the
  codec proves nothing, since both can be wrong together.  Guarded by
  `tests/unit/migration/test_target_profile_evidence.py`, which re-proves
  every `capture` grade against a fixture that must identify itself as that
  model.
  The same rule governs the model families under
  `definitions/library/model_families/`, whose names are computed and
  then written into a config just the same.  More corollaries from
  building those.  (3) `capture` is GRANTED to one exact deployment
  (model, mode, member id, module), never inherited: a sibling with
  identical port names, a TAA twin, or the same model as member 2 is a
  deployment no capture shows.  (4) A capture can prove NAMES and
  nothing else — on a grammar with no role in the name, two port
  groups written in the wrong order produce a byte-identical name list
  with the uplinks on the wrong ports — so every shipped model's
  `(name, role)` sequence is also pinned by hand.  (5) `capture` means
  "a test re-proves it on every run", so only the claims that test
  re-proves grant it (`PROVEN_CAPTURE_CLAIMS`): a claim in an
  operator's own family file names a fixture nothing reads, and
  grants nothing; and an entry is the WHOLE claim, so a proven fixture
  cited for another model grants nothing either.  Guarded by
  `tests/unit/migration/test_device_models_shipped.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
