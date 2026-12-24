# One value for "not stated"

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let one value stand for "not stated".  The canonical tree
  had ONE value, an empty list, for three statements: a trunk that
  allows no VLAN (`switchport trunk allowed vlan none`, a list a
  `remove` emptied, an OS10 or Junos trunk with no list, a list the
  operator emptied by dropping its VLANs), a trunk that states no
  list (every VLAN on IOS-XE, NX-OS and EOS), and AOS-CX's own `vlan
  trunk allowed all`.  Each renderer then picked one reading for all
  three.  Failure mode: a trunk that carried one VLAN came out as a
  trunk for every VLAN on four targets (IOS-XE, NX-OS, EOS, AOS-CX),
  and a trunk for every VLAN — a vPC peer link — came out carrying
  none on the other three, in jobs that said `completed` and reported
  nothing.  What a platform does with a statement that is not there
  is a fact about the SOURCE, and only its parser knows it.  So the
  parser resolves "not stated" to what its platform does — from one
  table, `TRUNK_THAT_STATES_NO_LIST` in
  `netcanon/migration/codecs/_helpers.py` — the tree holds what is
  meant (on a trunk `[]` is no VLAN, every id is every VLAN, any other
  list is the list), and a renderer writes its target's form for
  each: its word for none, its word or its default for every VLAN.
  Where the target has no form, the cell is a pinned, documented
  limitation, never a silent pick, and the output says so where there
  is a line to say it beside: AOS-CX cannot be told "none" and OS10
  cannot be told "all", and each writes a `! review:` line in the
  stanza.  AOS-S cannot be told "and any VLAN made later" either,
  and has no such line: a trunk of every VLAN is tagged in each VLAN
  the output declares and nothing in the output says more was meant
  (its vendor page does).  And a limitation says what IS written as
  well as what is not: the AOS-CX stanza for "none" is a switched
  port with no `vlan` line, which is something on the switch, and
  what that is has to be said, or said to be unknown.  A
  marker for "not stated" carried to the renderer is the same defect
  with a flag on it: every reader of the value has to remember to
  ask.  **The blind spot that hid it:** a guard that reads the output
  with the TARGET's parser reads the target's default.  That parser
  read its own "no allowed line", and AOS-CX its own `all`, as the
  same empty list the source had, so every wrong cell agreed with
  itself and passed.  Whatever a default can spell is read as TEXT,
  by a reader the test owns for each target's grammar, beside the
  parser.  And a pass that EDITS the
  value has to know what it means: a list of every id is the
  statement "every VLAN", which a VLAN drop or renumber leaves as it
  is (rewritten id by id, a trunk that said `all` came out as
  `1-99,101-4094`, and so would every trunk of a config that states
  no list, for one edit), and a list a drop empties is "none", which
  the job says in a warning.  The same holds for a reader that
  took "has a list" to mean "carries something": a default trunk has
  a list now, and is in the list of every VLAN there is, so where one
  port is chosen for a VLAN a trunk that NAMES it is looked for before
  a trunk of every VLAN.  Three corollaries, each found after the
  rule was built.  (1) **What is stated is stated by the INTERFACE,
  not by a stanza.**  Four parsers make a record a stanza, and
  resolved "no allowed line" a stanza: a trunk of VLAN 10 whose
  stanza was met again with only its mode line got a second record of
  the platform's default — every VLAN, or from OS10 none.  Keep what
  an interface states by its NAME (`TrunksByName` in
  `codecs/_helpers.py`), and resolve "not stated" when the whole
  config has been read.  The name is the one the config WRITES, the
  stanza's header line, not the one the parser reads from it: two
  parsers read `interface port-channel 1` and `interface
  port-channel 2` as one name (each now reads the one name the
  two words spell), and
  keyed by that name a trunk with no list of its own would be given
  its neighbour's.  (2) **A default is given to what the config
  STATES, never to what the parser inferred.**  The NX-OS and EOS
  parsers took a port for a trunk from a trunk line with no
  `switchport mode trunk`; filling "every VLAN" into a trunk the
  parser guessed turned a guess about the mode into every VLAN on
  every target.  Such a trunk was given what its lines name, or
  nothing: when a default has to rest on an inference, choose the
  reading that carries fewer.  And then mend the inference: on both
  platforms a port is an access port until a mode line says
  otherwise, and keeps a trunk line without acting on it, so a trunk
  line makes no port a trunk -- read as one, an EOS access port in
  VLAN 10 that kept a trunk line lost its VLAN on every target.
  (3) **A value that now holds thousands of entries
  is read once.**  A list of every id costs 4,094 comparisons to
  recognise; asked of every port again for every VLAN, it was half a
  minute for a config of a thousand trunks and a thousand VLAN
  interfaces, and no cost test rendered.  Ask once a port, and time
  the render (`TestARenderFitsTheTrunksItIsGiven`).  And it is
  COUNTED where it is made, before it is made: a default trunk is
  two lines of text and 35 KB of tree (the rule on counting;
  `TestATrunkThatStatesNoList` in `tests/unit/migration/test_limits.py`).
  And a reader
  that counts what a value "references" has to skip the statement
  that names nothing in particular: every id of a default trunk
  counted as a reference, and a VLAN map entry for a VLAN the config
  does not have was no longer reported.  Guarded by
  `tests/unit/migration/test_a_trunk_says_none_nothing_or_all.py` —
  every public codec as a target; sources that say none, nothing and
  all in their own grammar, with what each means written out by hand
  and compared with the table; the output read as text and with the
  parser; the gaps that remain as named sets compared for EQUALITY
  with what is measured, so closing one fails until its pin is taken
  out; a stanza met twice and a trunk line with no mode line, from
  each parser of the table; and a public codec is in the table or is
  named with its reason — and by
  `test_a_vlan_drop_and_a_trunks_list.py` and
  `test_the_trunk_that_names_a_vlan.py`.  Still open, and in the
  CHANGELOG's known limitations: on a port that is NOT a trunk an
  empty list is still two statements, `none` and no list at all --
  but for a port that NEGOTIATES one (IOS-XE `dynamic auto` and
  `dynamic desirable`), which carries its list once it is a trunk
  and so has it as a trunk does (`its_list_is_a_trunks`).
  (Whether a trunk's list holds its native VLAN was a third thing
  the tree did not state; the next rule is what it cost.)

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
