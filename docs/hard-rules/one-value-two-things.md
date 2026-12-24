# One canonical value for two things

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let one canonical value stand for two things the device at
  the other end of the wire must be.  `CanonicalLAG.mode` had one
  value, `static`, for a static aggregate (a switch's `mode on`, whose
  peer groups its ports too) and for a host bond that needs nothing
  of its peer (Linux `active-backup`, lagg `failover`): the host
  renderers wrote it as the second and their parsers read the second
  as it, so a switch's static port-channel came out as a bond that
  drops what the switch sends on its other port, in jobs that said
  `completed`.  Ask of a value what it obliges the PEER to be, and
  give each answer a value of its own (`netcanon/migration/_bonds.py`);
  where a target has no form for one, write the nearest form and say
  so -- a review line and a job warning -- never a silent pick.
  **The blind spot:** each renderer and its own parser agreed on every
  wrong cell, and the mesh compares trees.  Guarded by
  `tests/unit/migration/test_a_bond_needs_of_its_peer.py`, which reads
  each output with a reader of the target's grammar typed from the
  vendors' pages.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
