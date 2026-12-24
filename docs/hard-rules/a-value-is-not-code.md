# A value is no more than a value

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a value of the tree where the target reads it as
  more than a value.  RouterOS imports an `.rsc` as a script: outside
  a string white space parts two words, `;` ends the command, and
  `$`, `[ ]`, `( )` and `{ }` substitute a variable, run a command or
  an expression, or open a scope -- and inside a string `$[...]` and
  `$(...)` run as well.  The renderer escaped `\` and `"` in a string
  and wrote most values bare, so a description `$[/system
  reset-configuration]` from any source vendor came out as that
  command on the router that imported the output, a value holding `;`
  ended its command there, and a RADIUS secret `7 <blob>` was a secret
  `7` and a stray word -- in jobs that said `completed`.  A value is
  written as it stands only when it is made of characters the
  vendor's own printout leaves bare (letters, digits and
  `- . _ / : , %` for RouterOS), and as a string otherwise, escaped
  by the vendor's rules -- `$` included, as an export escapes it
  (`_quote_if_needed` and `_escape` in the RouterOS renderer) -- and
  the parser reads back every form the renderer writes (a quoted
  `[ find name="..." ]`), in the same change.  An allow-list, never a
  list of the characters known to be dangerous: what a grammar gives a
  meaning to is the vendor's to say, and a value nobody vouches for
  finds the one left off.  **The blind spot that hid it:** every check
  read the output with the codec's own parser, which reads `$[...]`
  inside a string as text and a bare value up to its first space as
  the whole of it -- so a description that runs a command
  round-tripped, and a secret cut to `7` was a loss the mesh had
  measured and put down to the secret's encoding.  The guard reads the
  output with a reader of its own, typed from MikroTik's "Scripting"
  page, over a tree built from the schema with such text in every
  place it has and over every committed input, and each of its checks
  is handed the old rule and fails
  (`tests/unit/migration/codecs/mikrotik_routeros/test_a_value_is_not_code.py`).
  The renderers whose lines a device reads a word at a time are
  under the next rule: each writes a value as one value of its
  place, or leaves it out and says so (`netcanon/migration/_one_value.py`).
  A field that rule does not name is written as it stands
  (SECURITY.md, "Known Limitations").

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
