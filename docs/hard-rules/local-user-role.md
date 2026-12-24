# A local user's role is the platform's own

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a local user's role from another platform's config.
  A role is a NAME the target looks up among the roles it has, and
  another platform's name is one the target does not ship, or ships
  with rights of its own.  Seven renderers wrote the source's role as
  it stood: a Junos `super-user` became an NX-OS role NX-OS does not
  have, and an IOS-XE account at privilege 1 a Junos `operator` that
  may clear, reset and trace; and VyOS, whose every login user has
  full configuration access and sudo, wrote an account the source
  kept at privilege 1 as an administrator -- in jobs that said
  `completed`.  The role is written only where `tree.source_vendor`
  is the target's `vendor_id`; everywhere else the target chooses its
  own built-in role from `privilege_level`, the one fact about an
  account's rights every parser states on one scale, and a target
  with no built-in role below an administrator leaves such an account
  out, with a review line and a job warning, rather than make it one
  (`netcanon/migration/_roles.py`).  A parser records the role its
  config NAMES, or none: four made one up from the privilege level,
  and FortiOS wrote such a made-up name back as an admin profile.
  **The blind spot that hid it:** the cross-mesh audit compares the
  source's tree with the target's parse, and a foreign role written
  as it stands reads back as it stands, so the defect scored as
  fidelity, and the expectation YAMLs called it `good`.  "Read back
  the same" is not "means the same on the target": ask what the
  target DOES with the value.  Guarded by
  `tests/unit/migration/test_a_role_is_the_platforms_own.py`, which
  reads every target's output as text, with what each target writes
  typed in the test (`BUILT_IN`) rather than asked of the codec; a new
  user-rendering codec goes there.
  **And level 15 is a claim about the account, not a number on its
  line.**  Every target writes it as an administrator, so what a config
  says to limit an account has to reach the level, and nine parsers
  missed such a word: VyOS `level operator`, OS10 `role netoperator
  priv-lvl 15`, an IOS-XE `autocommand` on a line of its own.  Each came
  out as an administrator of every other platform, in a job that said
  `completed`.  A role crosses at level 15 only if it is in
  `FULL_RIGHTS_ROLES` and the config does not define it; a limit that is
  no role the parser reads as level 1, or leaves the account out with a
  row where the tree has no form for it.  Where a vendor's page does not
  say what a form does, read it as the limit, and say that it is a
  reading.  The blind spot: each parser's tests gave it the forms the
  parser knew, and a word it skipped was in none.  Guarded by
  `tests/unit/migration/test_an_administrator_has_every_right.py`: each
  limited form beside its unlimited twin, onto every target, so that the
  mend cannot take a true administrator's rights either.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
