# What the translator made of a port name

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** leave a port name to the name-shape translator without
  checking what it made of it.  Positional mapping decides the ports it
  pairs and the data ports it cannot place; an off-inventory name and
  an unplaced management port go to the translator instead, and its
  answer can be a port the pairing already assigned — two source ports
  on one target name, in a job that reports success.  Failure mode,
  caught in review before release: between two shipped MikroTik
  profiles a management `ether1` and a paired SFP+ port both ended on
  `ether1`, two addresses on one interface, `completed`; and the test
  suite's own Catalyst scenario put `AppGigabitEthernet1/0/1` on the
  port `TenGigabitEthernet1/0/1` was paired to.  "The map is total
  over the ports I decide" is not "no two ports share a name in the
  output".  The mapper cannot predict the translator without
  re-deriving it, so `run_plan_with_models` asks the finished run
  (`fused_targets`), drops any name nobody decided that collides, runs
  once more, and records the outcome on the plan (`settle_plan`).
  **The check must read the universe the translator rewrites, not the
  set the plan was made for**: the first version of it looked only at
  the hardware ports, and a FortiGate aggregate whose codec classifies
  its name as a physical port still landed on a paired port, unseen —
  the same defect one level down (#498).  **And that universe is a
  set of FIELDS, not of names**: the next version read every name the
  rename pass rewrites, and RouterOS keeps a port's hardware identity
  in a field the pass did not rewrite (`default_name`), which its
  renderer uses to find the port — every moved port came out as
  "find the port with the OLD name", in a job that reported success,
  on a committed capture.  **And a fix made in shared code is a change
  for every caller of it**: that field was then rewritten by the
  translator itself, which is right for two declared devices and wrong
  for the commonest entry of a rename map on RouterOS — one that gives
  a port a NAME.  `{"ether1": "WAN"}` had always rendered
  `find default-name=ether1 ] name=WAN`; it rendered
  `find default-name=WAN`, a lookup no device matches, with no devices
  declared and nothing reported — and "the ordinary path did not move"
  had been measured with an empty port map only.  A port's factory
  name says which hardware it IS; it is not a reference to the port.
  And it is a name the DEVICE gives, whole: the parser took any name
  that began `ether` and a digit for one, in any letter case, and
  looked `ether1_ADMIN` up as hardware no device has, while an SFP
  port the config named only in `/ip address` had none and was
  looked up by its new name.  The shapes come from the vendor's
  manual and exports (`is_factory_port_name`), never from a prefix.
  The translator leaves it alone, and `run_plan_with_models` — the one
  caller that knows the target device — sets it, and reads back from
  the tree that is rendered where each port's hardware ended.  Nothing
  else can tell a name from a move: `sfp1` is a port of one RouterOS
  model and a short name for a port of another.  When a change touches
  `translate_port_names`, replay requests that CARRY a port map against
  the base branch, not only requests without one — every committed
  capture through `run_plan_with_overrides` on both branches, with
  maps built from the names the capture holds.
  **And "the case I built it for" is a narrowing too**: that handling
  first acted only between two RouterOS configs, and only on a port
  whose factory name the config happened to state, so a port named
  from any other vendor — and any port an export gives no
  `/interface ethernet` line of its own — still came out as "find
  the port with this name".  What decides whether a target
  needs a factory name is the TARGET (`ports_keep_a_factory_name`),
  not where the config came from.  **And the tree is not the
  output**: a factory name set on the tree is not a line that finds
  the port — the RouterOS renderer writes none for a name shaped like
  a VLAN, a bridge, a LAG or a loopback — so the rendered output is
  parsed again with the target's own parser, and a port no line of
  its own looks up is reported (`unbound_ports`) rather than said to
  be where the tree put it.  **And a check must not inherit the reach
  of what it checks**: that read-back first walked only the ports
  recorded by the step that sets the factory name on the tree
  (`_hardware_binder`), so a paired port the config has no interface
  for — a LAG member, a route's interface — was written under an
  operator's name into `slaves=` or `gateway=`, defined by nothing,
  and reported only as a name the device model does not list, in a
  job that said `completed`; and it asked whether ANY line looked a
  piece of hardware up, not whether the port's own did.  Feed a check
  from the widest list there is (the pairing, not that step's
  record), and judge each item by its own evidence.  **And what a
  parser cannot give back, it cannot give back anywhere**: one half
  of that read-back allowed for a name the parser reads otherwise
  than it was written, the other looked a name up as an exact string
  — and a port named `my port`, written into an unquoted list, went
  unreported once more, past a test oracle that asked the same
  parser the same question.  Where a check compares a name with what
  was read back, allow for the reader's losses in every branch and
  for every list (a member list and a next hop are not cut at the
  same characters), and give its oracle another way to look (the
  text).  And a port its own line finds is no less lost to a list
  that cuts its name: when an OPNsense lagg's members were given
  records, `a,b` had a line of its own and was a member `a` in
  `slaves=`, in a job that said `completed`.  Judge such a name by
  every piece a list makes of it, each list by its own cuts: judged
  by the part before its first comma, `@` or `%`, `,a` and `a%b,c`
  went unseen in `slaves=`, and `sfp-sfpplus2@x`, which `slaves=`
  gives back whole, was reported.
  **And a job from a codec to itself changes no name unless an entry
  says so.**  The translator asks the source codec to classify a
  name and the target codec to write it, and that round trip is not
  the identity on several codecs' own names (AOS-S, IOS-XE CLI,
  OS10, FortiOS, Junos and VyOS, over the committed inputs; the
  guard below keeps that list).  A Junos config translated
  to Junos came back with `fxp0` as `em0` and with the tagged unit
  `ge-0/0/1.54` on `ge-0/0/1`, its `vlan-id` gone; FortiOS `dmz` came
  back `dmz1`; a Catalyst's management port and every OS10 breakout
  lane were dropped — all on committed captures, on the commonest
  request there is (no port map at all), in jobs that said
  `completed`.  Every guard compared one output of the translator
  with another, and a loss common to both cancels: the experiment
  below pins each port to its own name first, which is an entry.  A
  name nobody mapped stands between two configs of one codec, and a
  sub-interface goes where its port goes with its unit — no
  classifier keeps one.  Compare the translator's output with
  something it had no hand in: the bare pipeline's output for every
  committed input, and each sub-interface found in the output by its
  address, from every grammar that names one onto every codec.
  Guarded by
  `tests/unit/migration/test_units_follow_their_port.py`.
  **And a name that moves does not carry what is not in the name.**
  A sub-interface's 802.1Q tag is a field of the tree, and some
  parsers read none (AOS-CX and OS10 until each read `encapsulation
  dot1q`), and a config can state none: sent after its port, such a
  unit was an interface with no VLAN on a target that would have
  carried the tag, in a job that said `completed` — where the
  stranded name it replaced had at least been said.  There is no
  tag for the validation report to list, so the translator says it
  (one warning a unit, and `PortRenameResult.untagged` as data), and
  the job is `partial` with the unit listed: with devices declared
  it is not counted as having followed (`port_mapping_plan.
  untagged_units`), and with none `run_plan_with_checked_names`
  holds the job for it as it does for a name it left
  (`MigrationJob.untagged_units`).  A warning alone held nothing:
  the path with no devices said `completed` over the same unit
  until it read the list.  When a rule starts to move a name, ask what the name
  stood for that the rule does not move, and what said so before.
  **And ask what reads the name where it lands.**  A unit sent after
  its port arrives as `<port>.<unit>`, which the FortiOS and VyOS
  renderers make a VLAN id of.  A pasted config can write more digits
  after a dot than an integer is converted from.  A translator that
  makes a number of the unit, to ask whether it is 0, fails the job
  on every target; and with no conversion of its own the same name
  still fails the job in those two renderers.  A unit is read as text, and
  across vendors one of more than ten digits (`UNIT_MAX_DIGITS`) is
  not sent after its port: no longer run of digits reaches another
  vendor's renderer by this rule.  And where the target's name IS
  what the source states apart from it -- a VyOS `vif` number is its
  802.1Q tag -- the name a rule sends is that, not the source's
  number: sent with its unit, a Junos `unit 100 vlan-id 200` was
  `vif 100`, VLAN 100, under a matrix that said only that the tag
  was not wired.  The codec says so (`units_are_named_by_their_tag`),
  the translator names such a unit by its tag, and two units with
  one tag are then one name, which is said; so is an entry that
  names another number.
  **And a name formatted alone cannot say what the target's name for
  it depends on.**  Junos has one loopback interface, `lo0`: its unit
  0 is the global table's loopback, and each routing instance takes a
  unit of its own.  Formatted a name at a time, `Loopback2` came out
  as `lo2`, an interface Junos does not have -- the VTEP source of a
  committed EVPN leaf among them -- in jobs that said `completed`;
  and read a name at a time, every unit of `lo0` was `lo0` itself, so
  each routing instance's loopback came out on the one `Loopback0` of
  every other platform.  Where a target's name for a thing depends on
  the config's other things, the translator gives the target all of
  them at once (`CodecBase.place_loopbacks`), and what has no place
  is dropped and said with its reason, never picked: which of two
  loopbacks of the global table is `lo0` is the operator's choice.
  Guarded by `tests/unit/migration/test_a_loopback_is_a_unit_of_lo0.py`,
  which reads the Junos output by a reader of its own -- each
  loopback's address on its unit of `lo0`, the unit in its source's
  routing instance -- and the other platforms' outputs by address.
  **And a warning is not a status.**  Every check above was built
  where devices are declared.  With none, what the translator found
  reached the job as warning lines and the status was the validation
  report's alone: two source names on one name of the output, a name
  dropped because the target has none for it, or a name the
  translator could not read written into another vendor's config as
  the source has it, in a job that said `completed` — more than a
  third of the jobs that said so over the committed captures, each
  onto each codec with no port map (the guard below pins the count,
  by source codec and reason).  `run_plan_with_checked_names` reads
  the finished run for all three and makes such a job `partial`,
  with the names as fields (`fused_ports`, `unresolved_ports`,
  `untranslated_ports`), and every plan endpoint reaches it through
  `run_translation`.  The same was true of what a TARGET leaves out
  for a reason of its own (`render_warnings`): the validation report
  is made from the tree before the renderer decides, and an account
  that holds no password was left out under a warning in a job that
  said `completed`, between two configs of one codec too.  `run_plan`
  makes such a job `partial`, and a credential the target refuses
  under a `review:` line is such a record: the renderer and the
  warning ask one question of it (`takes_password`,
  `refuses_snmpv3_user`, `refuses_radius_secret`), never two that
  happen to agree.  So is a value the target does not read as one
  value (a record left out for it, a name written as one word): the
  line and its warning are made by one call, as the renderer writes
  (`said_while_rendering`), so that neither is a copy of the other.
  And so is every other `review:` line a renderer writes for a loss
  (`review`, `netcanon/migration/_said.py`); a line that writes what
  the source holds (a check to make on the device, a note for an edit
  there) does not hold the job, and
  every call of `review` in the product is reached by an input that
  `tests/unit/migration/test_a_review_line_holds_the_job.py` reads.
  What it took.  The
  condition is over EVERY name the translator rewrites: with no
  pairing to protect, the model path's reason for looking only at a
  clash that has a hardware port in it does not apply, and the two
  loopbacks of two routing instances on one loopback are in no
  port's clash.  What shares a name is not always two interfaces —
  Junos refers to `lo0` as `lo0.0` — and what tells them apart is
  the tree that was RENDERED (how many interfaces it holds under the
  name), not the shape of the names: a tree can hold unit 0 as a
  stanza of its own (a VyOS `vif 0` did, until 0 was read as no
  VLAN id).  **And two strings are not two interfaces either**:
  names were compared by letter case and the space around them,
  and Junos writes a port's own address under its `unit 0`, EOS
  reads `Ethernet 1` as `Ethernet1` -- an entry for either wrote
  two ports' config as one, in a job that said `completed`, on
  both paths.  The output is read back with the target's parser,
  and an interface that holds the addresses of two names of the
  rendered tree is listed (`_fused_in_the_output`).  It sees what an
  address shows: an abbreviation the device expands and the parser
  keeps apart (`Gi0/1` on IOS-XE) is a known limitation.  And on a
  platform whose names have no letter case, an entry for one
  spelling is every spelling's (`key_by_the_configs_spelling`): an
  AOS-S port written `1/A1` and `1/a1` took the entry under one
  and its shape under the other, one port on two.
  **"Hardware port" was a narrowing too**: the
  first version listed a dropped name only where it was a hardware
  port, and a FortiGate hardware switch that holds the LAN address —
  an aggregate, to its classifier — was dropped in a job that said
  `completed`, past a test oracle that asked the same classifier
  which interfaces were ports.  A loopback, a tunnel or a hardware
  switch is as lost as a port, and the oracle asks after every
  interface that has an address.  **And what the translator does not
  say as data, nothing can hold a job for**: a name it could not
  classify stayed in the tree under its source name with a warning
  line and nothing else.  `PortRenameResult.untranslated` says it
  for a name the config CONFIGURES something under, and
  `untranslated_references` for one it only refers to (a route out
  of a name with no stanza), and a job is held for either.  The
  second held none at first, since what those places held was not
  always an interface -- a route to `Null0`, the keyword `dhcp`, a
  track object's number, a VTEP's source address -- and a job is not
  to be held for every route to nowhere; so `ip route ...
  Serial5/0:2` was a route out of an interface EOS does not have, in
  jobs that said `completed`.  The mend was to read each of those
  words as what it is (the rule on a word where a name goes), not to
  look away from the place: a status that makes up for a parser's
  defect hides the next name that is no word.  An entry decides such
  a name: another name, `None`, or the name ITSELF.  **And "left as it was" is not "under a
  foreign name"**: listing every name the classifier could not read
  made every AOS-S config with a VLAN address `partial` on every
  target — the three whose own name for that interface is exactly
  the `Vlan<id>` that was left included — and listed
  `GigabitEthernet1` between the two codecs of IOS-XE.  A status
  that is raised over a right output teaches its reader to click
  through it.  A name the translator left is not listed between two
  codecs of one platform (one `vendor_id`), nor where the target
  itself WRITES that very name for the kind of thing the source
  parser read from context (`_the_targets_own`).  "The target
  reads it" was not enough to ask: OS10 reads `Vlan10` and prints
  `vlan10`, OPNsense reads any `<name>.<n>`, and on FortiOS or
  RouterOS every string reads.  Nor is a hardware port ever
  vouched for by a name, nor a name from a platform where names are
  free text (a RouterOS `vlan100` may carry VLAN 20).  How many
  names are not listed is pinned by pair of codecs (`_STANDS`): a
  number that moves there is a name that left the list, and its
  line of the output is read before the table is changed.  **A
  status an entry cannot clear is a trap**:
  four of the per-pane endpoints set a posted port map aside, so a
  job that was `partial` there for its names could not be settled
  there, and every plan endpoint applies the body's port map now.
  **So is a status that something short of an entry clears**:
  `{"mgmt0": ""}` was an entry, so it cleared `partial`, and was a
  name, so it wrote an interface with none.  A value is a name or
  `None` (`names_a_target`), and the API refuses a blank one — and
  blank is what DRAWS nothing, not what `strip()` empties: a
  zero-width space passed that, and wrote an interface whose name
  nobody can see.
  **And advice is a claim about another path**: the sentence ended
  "or declare both devices", and for two loopbacks on one loopback
  the path with devices said `completed` for the same output.  Offer
  a way out only where it settles what is listed (`_names_message`
  asks whether a hardware port is among it).  **And a check built
  for one path is not built for the other**: with both devices
  declared the pairing decides the hardware ports, and nothing asked
  what the translator made of any other name -- two Junos VLAN
  interfaces on one EOS `Vlan100`, a FortiGate aggregate written
  under its own name into a Junos config, a tunnel dropped -- each
  a warning in a job that said `completed`, where the same request
  with no devices was `partial`.  The same three questions are asked
  there of the names the pairing leaves
  (`_names_the_pairing_leaves`), with those names on the job and the
  hardware ports on the plan, never one name in both.  **And advice is
  mended wherever it is given**: with the sentence corrected, the
  strip of the rename modal still ended "Choose the target device
  to pair ports by position" beside one chosen device, whatever
  was listed — the same claim, made by other code.  It now says
  there that the pairing settles none of the names when none is a
  hardware port; and an offer needs something to choose from, so no
  pair is offered for a vendor nobody has described a device of.
  The page obeys the
  same authority: rows that are as the job was made collide only
  where the job lists them (`jobFusedRows`: under a port plan, the
  plan's account of the hardware ports and the job's of the rest),
  or Apply is held on a job the server called `completed` until the
  operator breaks something to free it -- under a port plan it was,
  for a Junos `lo0` and `lo0.0`, both `Loopback0`, until the rule
  read both accounts.  **And a unit is on its port whether or not
  the config has a line for the port**: the names the condition
  read were the config's, and an IOS XR unit of port 1 with no line
  for port 1, beside an address on port 0, came out onto every
  target that counts ports from 1 as a unit of port 0's port, in a
  job that said `completed` -- no name of the config was port 1's.
  The ports a config's units imply are counted with its names on both
  paths (`_ports_units_are_on`, `_with_the_ports_of_units`), and a
  unit's port is the one its config states where it states one (an
  OPNsense `vlan0.10` is on its `<if>`, not on a `vlan0`).
  The guard does not ask the function it guards, nor take its list
  of names: it reads the rendered output back with the target's
  parser and finds interfaces BY ADDRESS — no interface of a
  `completed` job carries the addresses of two source interfaces,
  no port of it carries a unit of one source port beside an
  interface of another, and no interface that has an address is
  missing — and reads the
  translator's own warnings for a name the source config configures
  that was left under a foreign name, over every committed capture
  onto every codec.  Which names left are the target's own it
  decides for itself, from the text of the output and a table typed
  by hand (`_OPENS_A_VLAN_INTERFACE`), not by asking the codec the
  question the pipeline asks it.  It counts how often it was asked,
  since a loop that reads
  nothing back passes; and it is itself handed a job with each
  defect.  It sees what an address shows and no more; two access
  ports on one name are the condition's own tests'.
  Guarded by `tests/unit/migration/test_run_plan_checked_names.py`.
  A list of places written by reading the tree cannot show that it is
  complete, and a test that walks the same list agrees with it.  So
  completeness is also checked by experiment:
  `tests/unit/migration/test_port_name_universe.py` sends port names to
  one another through the translator on the committed captures and
  compares the two outputs, parsed again.  It needs no list of fields —
  and it reaches a field only where a capture puts a moved name in it
  and the codec's own parser reads that field back, and only for names
  the device already has.  The same module breaks the translator at
  each place in turn and pins which places a capture catches; each of
  the others has a small config there that does.  A canonical field
  that holds a port name goes in `collect_port_names` and in the rename
  pass, and — unless a committed capture fills it — gets a small config
  in that module; the table, the pass and the collector are compared
  on a tree built from the schema (a name in every `str` and
  `list[str]` field; a field holding text in another shape fails the
  builder until it is taught the shape), so no hand-kept fixture
  stands between them.  Whether a name in another letter case can be another
  interface is a fact about the platform, and there is no safe default
  for it: every codec states `port_names_case_sensitive` in its own
  class body (`True` only where an operator chooses interface names as
  free text, as on FortiOS and RouterOS — an override typed `1/a1`
  cannot hide behind its spelling on AOS-S, and `DMZ` is not folded
  into the port `dmz` on FortiOS), and
  `test_the_codecs_say_which_they_are` fails for one that leaves it to
  the base class.  The same goes
  for what a plan SAYS: build its warnings and its dropped/kept flags
  from the run, not from the intention — a port the operator kept must
  not be reported as dropped, nor a port the translator dropped as
  kept, nor a route that went with a dropped port left unmentioned.
  Guarded on the jobs of
  `tests/unit/migration/test_run_plan_with_models.py`, whose wrapper
  recomputes the grouping for itself — written out in the test,
  because a guard that calls the function it guards shares its blind
  spot (the list of names it groups is still the engine's) — and reads
  each job's RENDERED OUTPUT back with the target codec: an interface
  that can be recognised by its address must be on the port the job
  reports, the output must name no port the job does not report, no
  name that moved may still be in it, and no interface may carry the
  addresses of two source interfaces.  A check nobody has seen fail is
  not known to check anything: each of those is handed a job with the
  defect it is for, in the same module, and has to fail — and so is
  the wrapper, once per assertion, because a check that is never
  CALLED passes every test too.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
