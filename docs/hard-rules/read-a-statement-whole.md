# Read a statement whole

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** read a statement for its first value.  A reader that
  takes the first id of a line and ignores the rest has read another
  statement: `encapsulation dot1Q 2234 second-dot1q 15` was VLAN
  2234, and the six Q-in-Q units of a committed IOS-XE capture -- each
  a customer's tag inside service VLAN 2234 -- came out as six
  sub-interfaces of VLAN 2234 alone onto every target that writes a
  tag, IOS-XE itself among them, in jobs that said `completed`.  So
  were `second-dot1q any`, a range or a list of inner tags, an IOS XR
  `dot1ad` tag, an EOS FlexEncap block and a Junos `vlan-id-range`:
  each read as the tag it begins with, or as no tag at all.  A
  statement is read WHOLE -- every word accounted for, by a reader
  that says which forms it takes (`second_dot1q_tags` and `a_tag` in
  `codecs/_helpers.py`) -- or it is not read: where the tree has no
  form for what it says, what it governs is left out and a row says
  so (`without_unread_tags`), since a sub-interface written with
  fewer tags than it matches is another sub-interface.  And a
  statement is the stanza's only at the stanza's own depth: the
  `encapsulation` of an IOS-XE `service instance` is the instance's,
  and tagged the port it was under.  **The blind spot:** the
  capture's units round-tripped -- a codec that reads the first id
  and writes the first id agrees with itself, and the mesh compares
  two trees that both lost the inner tag.  A field the target
  needs a second statement for is the same defect from the other
  side: the Junos renderer wrote each unit's `vlan-id` and never the
  device's `vlan-tagging`, the statement Juniper puts on the device
  for its units' tags ("Binding VLAN IDs to Logical Interfaces"),
  Junos to Junos included.  When a renderer writes a value, ask what
  else on the device the value depends on.  Guarded by
  `tests/unit/migration/test_a_tag_statement_is_read_whole.py`,
  which reads each output with a reader of its own per target, from
  the capture and from a source typed in each grammar, and hands
  each check the defect it is for.
  **And a target that quotes is escaped in EVERY place it quotes, and
  read back through the same escape.**  The FortiOS renderer escaped a
  description, a host name and an account's name, and wrote an
  interface's own name, a LAG's members, a VLAN's parent, a route's
  device, a DHCP pool's interface and the RADIUS server between quotes
  as they stood -- a member `port"1` was two members -- and its parser
  read an `edit` name with the escapes left in, so an escaped name came
  back as another name.  An escape added line by line covers the lines
  someone looked at: the guard reads the renderer's SOURCE for a value
  between quotes that skips `_esc`, as well as the output, with a
  reader of its own
  (`tests/unit/migration/codecs/fortigate_cli/test_every_quoted_value_is_escaped.py`).

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
