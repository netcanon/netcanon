# "The target decides it" is no pass

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let the audit pass over a field because "the target decides
  it".  `is_secondary` of an IPv4 address was on the mesh's list of
  fields that are cosmetic between two vendors (`_COSMETIC_LIST_SUBFIELDS`
  in `tools/run_full_mesh.py`): the set of addresses survives and only the
  mark differs, it said.  The mark is what the device acts on.  Junos,
  RouterOS, VyOS and AOS-S state several addresses of an interface as
  equals, and their parsers marked none; EOS, NX-OS, IOS XR, AOS-CX and
  OS10 keep ONE address without `secondary`, and were written two such
  lines: the switch keeps the last, the other address is gone, and the job
  said `completed`.  The strip hid it from the audit for as long as it was
  there.  A field two platforms state differently is given ONE meaning in
  the tree, at the boundary every parse crosses (the first address is the
  primary one, the others are marked: `_primary_address.py`), and is then
  compared like any other; an entry on that list needs a sentence saying
  why no device acts on the difference.  And a mark read back by a target
  that has no word for it is no evidence: what the output says is read as
  TEXT, by a reader of each target's grammar.  Guarded by
  `tests/unit/migration/test_one_primary_address.py` and by
  `test_which_address_is_the_primary_one_is_compared` in
  `tests/unit/audit/test_run_full_mesh.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
