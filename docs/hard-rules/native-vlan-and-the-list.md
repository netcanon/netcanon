# Two fields, one fact: the native VLAN and the list

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let two fields of the tree hold one fact each in its own
  platform's way.  A trunk's untagged VLAN is in the tree twice over:
  `trunk_native_vlan` says which VLAN, `trunk_allowed_vlans` what the
  trunk carries.  Whether the second has to name the first is not one
  grammar.  On IOS-XE, NX-OS, EOS, AOS-CX and Junos the native VLAN
  is a line of its own, which the allowed line may name or leave
  out; on OS10 it is the trunk's access VLAN, and the allowed line
  names tagged VLANs only; AOS-S lists a VLAN's untagged ports apart
  from its tagged ones.  Each parser put what its text lists, each
  renderer wrote the list as it stood, and the two projections
  between a port's fields and the VLANs' member lists answered the
  question differently from each other.  Failure mode: every AOS-S
  and OS10 trunk that has an untagged VLAN was written for the other
  five with a native line beside an allowed list that left the VLAN
  out -- on AOS-CX, by HPE's own sentence, a port that drops its
  untagged traffic -- in jobs that said `completed` and reported
  nothing; and the other way a native VLAN its list left out was
  written `untagged` on AOS-S and as the access VLAN on OS10.  The
  convention is ONE, and the tree holds it: a trunk's list is what
  the trunk carries, its native VLAN among them, and a native VLAN
  the list does not hold is stated and not carried
  (`trunk_untagged_vlan` in `canonical/transforms.py`: read a trunk
  through it, never from `trunk_native_vlan` alone).  A platform's
  text is brought to it at the platform's edge, by one table
  (`NATIVE_VLAN_AND_THE_LIST` in `codecs/_helpers.py`): the parser of
  a platform that states the untagged VLAN beside its list puts it
  INTO the list, and its renderer takes it out again, in the same
  change.  And a pass that rewrites a trunk's native VLAN or its
  list asks what the trunk carried untagged BEFORE and AFTER
  (`trunk_untagged_vlan`), so that no rewrite turns "stated and not
  carried" into "carried" -- the VLAN rename pass renumbered the two
  fields one after the other, and a native VLAN outside its list
  that a map moved onto an id of the list came out as the trunk's
  untagged VLAN: a VLAN the source carried tagged, or one it did not
  carry at all.  **The blind spot that hid it:** every check read both
  trees the tree's way.  A native VLAN counted as a membership
  whatever the list said, on the source's tree and on the output
  parsed again, so the two always agreed and the guard that looks
  for every membership in the output passed.  A check of a
  convention must not read by the convention: read what the DEVICE
  carries on each side by its own platform's grammar, written out
  by hand in the test, from the output's text as well as from its
  parse.  Two corollaries.
  (1) **What a device does with the statement is the vendor's to
  say.**  That a native VLAN outside the list is not carried is a
  vendor's sentence for AOS-CX and, for the default VLAN 1, for
  IOS-XE and NX-OS; it is an inference for another VLAN there, a
  stated requirement to receive in the Junos ELS grammar, and not
  established for EOS.  Say which, with the sentence, in the vendor
  reference -- and say "not established" in the comment, the
  `review:` line and the document where no page says it (what `no
  switchport access vlan` leaves an OS10 trunk with is one such:
  Dell's pages disagree, and the line is written under a review
  line that says so).  (2) **Right where the list decides is not
  "harmless" everywhere else.**  On a Junos switch that takes the
  older grammar a native VLAN that is ALSO on `vlan members` is sent
  tagged.  The codec writes the ELS grammar only, so no output is
  touched, and its vendor page says the output is not for such a
  switch; a rule for five platforms is a rule for those five.
  Guarded by
  `tests/unit/migration/test_the_list_holds_the_native_vlan.py`:
  every committed capture onto every codec whose parser states
  memberships, each side read by its own row, the output twice;
  each shape of trunk through every pair, with what its source
  carries written beside it by hand; each check handed the defect it
  is for; and a codec that is in one of the three trunk tables and
  not in all of them fails.
  (3) **A native VLAN that is not stated is the defect of the rule
  above, and was mended the same way.**  A trunk that states no
  native VLAN has its platform's default -- VLAN 1 on IOS-XE, NX-OS,
  EOS and AOS-CX, none on Junos -- and the tree had "not stated"
  for it: VLAN 1 of such a trunk was a tagged VLAN like any other,
  and came out TAGGED on Junos, OS10 and AOS-S, in jobs that said
  nothing.  The parser puts the default
  (`TRUNK_THAT_STATES_NO_NATIVE` in `codecs/_helpers.py`), for an
  interface, AFTER its list is resolved -- a trunk with no allowed
  line holds VLAN 1 by the platform's list and not by a line -- and
  before the ports are mirrored onto the VLANs.  In a tree a parser
  made, no native VLAN is no untagged VLAN.  What it cost to get
  there.  A default belongs to what it is the default OF: this
  one is a trunk's, and is put only for a port that SAYS it is a
  trunk.  Given to any port that had a list (caught before
  release), it made an untagged VLAN 1 of an access port that
  keeps a trunk line -- which two parsers then took for a
  trunk -- and the guard, which read the source through the same
  parser, agreed: who says it is a trunk is now read from the
  TEXT, in the test.  A default is put only where the text does
  not say otherwise in words the parser does not read: under `vlan
  dot1q tag native` a native VLAN in the tree would be read as
  untagged, so nothing is filled in.  Where the id of a default is
  not in the
  text (an OS10 switch's default VLAN, a setting) nothing is filled
  in either, and the table says so rather than guess 1.  And a
  renderer leaves out the line its device does not print -- but
  what a device prints is read from the captures, in a test, never
  recalled: no real capture of IOS-XE, NX-OS or EOS prints
  `switchport trunk native vlan 1`, every AOS-CX trunk of the
  captures states `vlan trunk native 1`.  And where the new VLAN 1
  record puts a `vlan 1` line into an IOS-XE output whose capture
  has none, the line is left in and SAID: the tree does not keep
  whether the text had it, and a rule that rebuilds that from the
  tree departs from the text in both directions.
  **The blind spot that hid it:** both readings of an output left
  the default out, the target's parser and the reader of text, so
  they agreed with each other and with the source's tree, which
  left it out as well.  A reader of text applies the platform's
  default itself, typed in the test and compared with the table,
  and a tree is held to its platform's default before anything is
  compared.
  (4) **The TARGET's half: a port that carries NO VLAN untagged**,
  written for a platform whose trunk has a default native VLAN, is
  given that default by the switch unless the output says
  otherwise.  IOS-XE, NX-OS, EOS and AOS-CX are written their own
  form for it (`wants_no_untagged_vlan`), and the parsers read the
  same words back: a trunk whose native VLAN is sent tagged has no
  native VLAN in the tree, a stated one included.  Where a form
  says it of the whole switch (`vlan dot1q tag native`) it is
  written only where no port the check reads blocks it
  (`every_native_vlan_tagged`: the ports in trunk mode, the ports
  with trunk lines and no mode, and the ports in a mode no mode line
  is written for -- dynamic, private-vlan, dot1q-tunnel, fex-fabric
  and the like; a port with no mode and no trunk line is not
  counted, though on a Catalyst it is in dynamic auto by default and
  the line would tag it should it become a trunk), and otherwise the
  port gets a review line -- a line for one port is not a line for
  the switch.  The guard holds each such cell to its review line,
  whole, compared for equality.  OS10 and AOS-S are asked another
  way.  OS10's default VLAN has no id the list can be asked about, so
  an OS10 trunk with no native VLAN is written `no switchport access
  vlan` under a review line -- unless another record of the interface
  states its untagged VLAN (a native VLAN, or an access VLAN), which
  the line would take back.  AOS-S is told VLAN by VLAN, so each name
  the output tags somewhere, lists untagged nowhere and names on no
  line of VLAN 1 is taken out of VLAN 1 with `no untagged` (a trunk
  that carries VLAN 1 tagged is written `tagged` there).  The readers
  of text give each target's default itself.  Open, and in the
  CHANGELOG's known limitations: an AOS-S trunk that carries nothing
  (AOS-S has no form for a port in no VLAN, and it stays in VLAN 1),
  what `no switchport access vlan` leaves an OS10 trunk with, and
  whether OS10 takes VLAN 1 on the allowed line of such a trunk.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
