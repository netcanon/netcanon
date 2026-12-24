# A name held once is one record

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let a name the device holds once be two records of the
  tree.  A hand-merged config writes `vrf context A` twice, and the
  device enters the same VRF each time; the EOS, IOS-XE CLI, IOS XR
  and NX-OS parsers made a record of each stanza, and the NX-OS and
  Junos renderers write what belongs to a VRF under each record of
  its name.  Two stanzas wrote each route of the VRF twice, and two
  thousand of a short stanza held more than 600 MB to render, from
  0.4 MB of text.  No test had a VRF stated twice; it was found by
  timing each renderer on stanzas written many times.  The records
  of a name are made one -- a value stated later replaces, a list
  holds the entries of both, each once -- where every parse ends
  and again before every render, since a map of the operator's can
  give two VRFs one name (`netcanon/migration/_routing_instances.py`).
  A renderer that looks up what a record owns BY NAME inside a loop
  over the records writes it once a record: look for that shape
  wherever a list of the tree is keyed by a name.  Guarded by
  `tests/unit/migration/test_a_vrf_stated_twice.py`, which types
  each grammar's two stanzas, one combined stanza and what the
  device holds, and pins which parsers and renderers fail with
  each gate taken out.
  **And an entry stated twice is one entry.**  A route, an address,
  a server or a stanza entered again is held once by the device;
  nine parsers made an entry of each statement, and every target
  wrote each route twice, IOS-XE the address as a secondary of
  itself, FortiOS one RADIUS server as two.  Where every parse
  ends, each list of the tree keeps the first of entries equal in
  every field, a record's own lists first
  (`netcanon/migration/_stated_twice.py`) -- and only there: after
  the parse an operator's map makes equal entries (two ports given
  one name), and the checks that report such a map have to see
  them.  And what is taken out is SAID, in one `stated twice:` row
  of the banner, by path and count and never a value: a config
  that states a thing twice is a quirk of the source the operator
  should see, and a fold nobody hears of is a loss nobody can
  check.  Records of one name that state DIFFERENT things are still
  two records outside the VRF's rule, and so is what stands between
  them: a record of a thing a later statement restates (a port by
  its name, a route by its table, destination and next hop) is taken
  out only where the LATEST record of that thing before it is equal.
  Folded into the first, three stanzas of one port that say
  `uplink`, `spare` and `uplink` ended on `spare` where a target
  writes each record, as EOS does, and the device ends on `uplink`
  (caught before release).  Guarded by
  `tests/unit/migration/test_an_entry_stated_twice.py`, which types
  each grammar's statements twice and once and holds the two to one
  tree and one output on every target.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
