# A slot takes what it takes

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** fill a slot of the target's grammar with what the slot
  does not take.  AOS-S takes an address, `vlan <id>`, `reject` or
  `blackhole` as a static route's next hop (HPE's routing guide), and
  its renderer wrote whatever the tree held there: a route out an
  interface came out as `ip route <dest>` with nothing after it, a
  route to `Null0` the same, a next hop `Trk1` as itself -- 33 such
  lines over the committed captures, and a config whose one route
  went to `Null0` made a job that said `completed` -- and a route in a
  VRF went into the switch's one table.  A slot is filled from the
  target's grammar, read from the vendor: each value the tree can hold
  there is written in the form that means it, or left out under a
  `review:` line in a job that is not `completed`.  And a parser reads
  the forms its device takes, not the forms its renderer wrote: the
  AOS-S parser read `ip route <dest> Trk1` back, so a round trip agreed
  with itself over a line the switch refuses.  The same was open on
  other targets, each closed by a change of its own: the route that
  discards is the tree's `Null0`, whatever the source's word for it,
  and every renderer writes its own target's form for it, never an
  interface called `Null0` (`tests/unit/migration/test_a_route_that_discards.py`);
  and a route in a VRF is written under that VRF on VyOS, and left
  out under a `review:` line on FortiOS and RouterOS, never put into
  the global table.  Guarded by
  `tests/unit/migration/codecs/aruba_aoss/test_a_route_the_switch_takes.py`,
  which reads the output with a reader of HPE's grammar typed in the
  test and works out each route's next hop from the source's tree.
  And a list is read in the form the DEVICE prints, not the form the
  renderer writes: the VyOS renderer wrote a bond's members as nodes
  (`interface eth1 { }`), the parser read only that, and a round trip
  agreed with itself while a bond as VyOS prints it -- one bare
  `interface eth1` line a member, or `member interface 'eth1'` in the
  set form -- had no members, and its `vif` units no record.  Guarded
  by `tests/unit/migration/codecs/vyos/test_a_bond_and_its_units.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
