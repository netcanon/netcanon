# A word of the config is not a port name

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** put a word of the config where a port name goes, and never
  make an interface record for a name the config configures nothing
  under.  A parser that takes the first word after a keyword for a
  name writes that word into every target's output, and the job says
  `completed`: IOS XR `interface preconfigure TenGigE0/0/0/12` —
  configuration the router holds for an interface it does not have —
  was an interface called `preconfigure`; `interface ethernet 1/11`
  was one called `ethernet`, and two such stanzas one name; `ip route
  ... loopback 66 100` a route out `loopback` at distance 66; an
  OPNsense pool under `<dhcpd><lan>` was on `interface lan` in a
  Junos output; and `set interfaces irb unit 100` made an empty `irb`
  that no platform has a name for.  In each chain the classifier
  answering `unknown` was the one right thing, so such a name is not
  mended by teaching a classifier to read it.  The PARSER has the
  whole config: it resolves a keyword, a zone or a spaced name to the
  port it stands for, or to nothing, and what is then not translated
  is said in a row of `dropped_tier3_sections`, never left out in
  silence.  Which row is not a detail: a stanza held for hardware
  that is absent is a statement the device does not run, so its row
  is a left-out row (the rule above on such statements — bounded,
  and a text that is all such stanzas is not `completed`), while an
  `interface range` or `interface breakout` header or an OPNsense
  pool whose zone has no device is in force and not in the output, a
  section.  A header that names several interfaces and has lines under
  it holds the job as well: a port of the range with a stanza of its
  own is in the output WITHOUT those lines, up where the source has it
  shut, and up to 0.9.0 such a job could say `completed`.
  And joining two words is itself a reading that can be
  wrong: a second word is joined to a type only where it can be the
  type's number, so a keyword is no type, and an address after a
  type word (`ip route ... Dialer 10.0.0.1`) is the route's gateway.
  Before making a record for the first word of a line, ask what the
  config STATES under that name, not what the parser read of it --
  and of what KIND: `interface Port-channel1.10` states a unit of a
  LAG, and three parsers that took any header with the LAG's prefix
  for a LAG made an empty LAG of it, which Junos wrote as `ae10` and
  FortiOS as an aggregate holding the unit's address.  A
  Junos line under `unit N` configures `<name>.<N>` and states
  nothing on the device the unit hangs off; a line on the device or
  on its unit 0 makes the record whether or not any handler reads
  it; and a name the classifier READS as a port or a LAG keeps its
  record whatever the config says — which is not yet every port:
  `xe-0/0/6:2`, `so-0/0/0` and `reth0` are names it does not read,
  and with nothing but units above 0 they have no record.  The
  first version of this mend asked whether the parser's own bucket
  for the name was empty, and `set interfaces st0 unit 0 family
  inet` — the usual unnumbered tunnel — made no record: jobs went
  from `partial` to `completed` with the route to `st0.0` still in
  the output.
  And a record taken out is no longer there to be counted on:
  re-measure what stood on it.  An empty `st0` was the only evidence
  one declared loss had (the placeholder comment a RouterOS output
  has for a tunnel with no description, read back as one).  And an
  empty `irb`, which an EOS output has no line for, had made a
  cell's interface COUNT differ, and a cell whose count differs is
  not compared record by record: with the `irb` gone the comparison
  showed that the EOS output for a Junos address with a virtual
  gateway beside it — `ip address virtual <gateway>`, then `ip
  address <own>` — reads back as two address records.
  A parser that reads a spaced name a word at a time reads its OWN
  output wrong: AOS-CX writes a route out `loopback 77` as its
  interface stanza names it, and its route parser read `loopback` and
  a distance of 77, until it was taught the types whose name is a word
  and a number apart.  A VTEP's
  source ADDRESS (AOS-CX `source ip`, VyOS `source-address`) was one
  such place: it has a field of its own
  (`vxlan_vnis[].source_address`), and the source interface is the
  one interface whose first address it is, never the address itself.
  So was IOS-XE `ip route ... dhcp`, whose next hop is learned from
  DHCP: a canonical route cannot say that, and the keyword kept
  where the route's interface goes was a route out an interface
  called `dhcp` on other platforms, in jobs that said `completed`.
  Such a route is left out, and a row says how many -- onto IOS-XE
  too, since a value the tree cannot hold is not carried in a field
  that means something else for the sake of one target.
  Guarded by
  `tests/unit/migration/test_a_word_is_not_a_name.py`, which sends
  each form through the plan path onto every public codec and reads
  the rendered output as text and with the target's own parser.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
