# A value is one line

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a value of the tree on more than one line.  Every
  renderer writes a config a line at a time and puts a value into its
  line as it stands, so a value that held a line break was written as
  lines of its own, and the text after the break was a command: an
  interface description holding a break and then `username <name>
  privilege 15 nopassword` came out with that line on its own onto 12
  of the 13 public codecs.  The OPNsense and IOS-XE NETCONF parsers
  keep such a value from an element's text, and the FortiOS parser
  made one of the device's own printout as well -- FortiOS prints a
  certificate, a key or a replacement message's HTML between its
  quotes, over several lines, and the parser read each line of it as a
  statement: a line `end` in the HTML closed the block it was in, and
  a line `config system admin` after it was an account with no
  password on IOS-XE and EOS, in jobs that said `completed`.  The rule
  is ONE for every field of every target, never a list of the fields a
  target may hold a break in, since a value in the wrong place on such
  a list is an account: the pipeline (and the sanitiser, before it
  renders) writes each run of breaks as a space after the transforms
  -- an operator's map puts values into the tree too -- and says each
  place in the job's warnings (`one_line_each`), and `CodecBase.render`
  refuses a tree that still holds one, naming the field and nothing of
  the value (`netcanon/migration/_one_line.py`).  A break is every
  character `str.splitlines` ends a line at, not the line feed alone.
  The walk reads every field a record HOLDS, not the fields the schema
  declares, and a dict's keys with its values: a value in a place the
  schema does not name is written all the same.  The parsers' half is
  the rule on a body that runs to its own end, above: a FortiOS quoted
  value is read whole, up to the line whose quote no backslash escapes,
  and the Tier-3 rows and the release are read from the text with its
  lines emptied (`without_quoted_values`); and a Junos or VyOS
  set-form line whose quote does not close on it is refused in words,
  the set form being read a statement a line
  (`tests/unit/migration/test_a_quote_closes_on_its_line.py`).
  **The blind spot that hid
  it:** every check read a capture, no committed capture's tree holds a
  value of several lines, and a codec's round trip to itself writes
  the break and reads the same value back.  `raw_sections`, the one
  field built for text of several lines, is under the rule too; no
  parser fills it.  Guarded by
  `tests/unit/migration/test_a_value_is_one_line.py`, which puts a
  break into every place of a tree built from the schema and sends the
  sources that keep one onto every public codec; with the mend taken
  out the render refuses, and with both gates out the line comes back
  on every codec it is pinned for; and by
  `tests/unit/migration/codecs/fortigate_cli/test_a_quoted_value_is_text.py`,
  which holds where each quoted value of every committed input ends to
  a reader of its own, a character at a time.
  **And a value is written as text, not as what a terminal does with
  it.**  A control character a value holds -- every one Unicode names,
  but a tab and the breaks, and every bidirectional control, which
  reorders what an editor shows -- was written as it stood: an IOS-XE
  description holding `ESC [1A ESC [2K` erased the line above it on
  the terminal an operator reviewed the output on.  The same two
  halves (`text_only_each`, `first_control_character`), and a run is a
  space, so that the words on either side stay two.  **A secret is
  mended neither way**: with a space in its place, or with the
  character taken out, it is another secret.  The space was first
  thought safe because the renderers that read a line a word at a
  time leave a secret with white space out -- and the ones that quote
  wrote it.  So each secret (`SECRETS`, which a test holds to the
  schema's field names) that holds a break or a control character is
  LEFT OUT first, with what it composes, and the job is `partial`
  (`secrets_left_out`).  A parser
  that DECODES an escape (RouterOS `\1B`) reads it as the character
  and leaves the rule to the pipeline: one rule in one place, not a
  list of what each parser keeps as written.  Not reached: a format
  character (`Cf`: a zero-width space, a bidirectional override),
  which is also part of text in several scripts.  Guarded by
  `tests/unit/migration/test_a_value_holds_no_control_character.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
