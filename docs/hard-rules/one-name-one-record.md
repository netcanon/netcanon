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
  **And an interface opened twice is one interface.**  Five CLI
  parsers made a record of each stanza, and the targets did three
  different things with two records of one name: most wrote two
  stanzas, which the device reads as one; VyOS, FortiOS and AOS-S
  wrote the first and lost what the second one states, VyOS without
  a word, in jobs that said `completed`.  Whatever one stanza says
  that the other does not had to be mended a value at a time (the
  allowed list, the native VLAN, up or shut, the tag of a
  sub-interface), and each mend came after a loss.  The parser now
  goes on with the record of the first stanza, as the device does
  (`one_of` of `scan_stanzas`,
  `netcanon/migration/codecs/_one_interface.py`).  What it took.  A
  block that is open where a stanza ends (VRRP, HSRP, an address
  family) must not be open where the next begins.  A line that takes
  the interface back between two stanzas is not read, so the merge
  joins what the device has thrown away: it has a row that holds the
  job.  And two records that disagreed were a sign a renderer could
  see -- two VRFs on one interface held the job because the records
  were two -- which one record does not give: the parser says it now.
  When records are made one, ask what was read from their being two.
  **The blind spot:** no committed config opens an interface twice, so
  every comparison over the captures says nothing of it either way.
  Guarded by
  `tests/unit/migration/test_a_stanza_met_again_goes_on.py`, which
  holds two stanzas to the tree and to every output of one.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
