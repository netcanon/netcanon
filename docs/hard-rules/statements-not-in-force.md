# Statements not in force, and forms not parsed

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** translate a statement the source device holds and does not
  run, and never read a form of a platform's config you do not parse as
  an empty config.  Junos prints `inactive:` ahead of a deactivated
  statement (`deactivate <path>` in set form), and the parser read both
  as configuration: a deactivated BGP neighbour, firewall term or port
  came out live on the target, in a job that said `completed`.  And a
  `show configuration` pasted as the device prints it (braces, where the
  parser's own form is `display set`) was read as nothing at all on
  every public capture tried — an empty config and a bare scaffold for
  output, or a refusal — while detection offered no codec.
  A statement that is not in force is LEFT OUT AND SAID: one row in
  `dropped_tier3_sections`, which shows the path and never a value (a
  row is painted on a page and returned to every client, and a path is
  keyed by its secret often enough), in a list that is bounded.  Such a
  row is not a sign that the parser recognised the text
  (`is_left_out_row`): a config that is all deactivated is not
  `completed`.  What it took to get wrong twice: a form is not read
  until every wrapping a terminal puts around it is (a prompt, a pager
  line, a byte-order mark, carriage returns), and a comment begins only
  where the grammar lets one begin — `member ge-0/*/*;` holds no
  comment.  Each form a parser reads is held beside the other, typed by
  hand, so that neither is the oracle for itself:
  `tests/unit/migration/codecs/juniper_junos/test_two_forms_one_tree.py`
  and `test_statements_left_out.py`.
  **And a stanza ends where the DEVICE ends it, not where the printer
  happens to indent.**  The AOS-S parser ended a `vlan`, `interface`
  or `vrrp vrid` stanza at its `exit` or at any line in column 0, and
  skipped every indented line after that: a KB.15.15 capture committed
  with every line at column 0, its indentation lost between the switch
  and the repository, was three empty VLANs and no interface, in jobs
  that said `completed` onto most targets (AOS-S itself among them),
  no job said a line was not read, and its RESULTS row gave another
  cause for the empty tree.  HPE describes a context by commands --
  `exit` returns to the previous one, `end` to the Manager level, a
  command that enters another context leaves the open one -- and no
  HPE switch guide says anything of indentation.  So the stanza ends
  at its `exit` or an `end`, or at a line in column 0 that enters a
  context or that the top reads (`_ends_the_stanza`: ONE predicate,
  built from the top's own patterns, which a test holds to the loop),
  and a context whose words the top reads otherwise (`oobm`'s `ip
  default-gateway`) is a stanza none of whose words a handler of the
  top sees.  **The blind spot:** every check read the captures as
  printed, and the one test that pinned the old rule pinned a shape
  the renderer writes.  A form the device takes is a form to read: the
  parse of every AOS-S input with its indentation removed is held to
  the parse of the input
  (`tests/unit/migration/codecs/aruba_aoss/test_where_a_stanza_ends.py`).
  The other block parsers refuse such a text in words (below), and
  VyOS keeps its tree and loses a Tier-3 row; the CHANGELOG's known
  limitations say so.  **And where the device places a line BY its
  indentation, a text without it is a form the device takes but does
  not apply as written: it is refused in words, never read.**  IOS XR
  loads a file by its indentation (its vendor page says what that
  rests on), so a flat IOS XR text was interfaces and VRFs made of
  lines nested under routing protocols, users with no secret, and not
  one address, in jobs that said `completed` -- and the router would
  have misplaced the same lines.  A form of the platform's own that
  the parser was not written for is refused the same way (the `show
  running-config formal` form: a setting on the line of a stanza the
  parser reads, or a stanza's line written again with a setting after
  it -- an excerpt has no `interface` line, and recognised by those
  alone it was read as almost nothing).  The sentence names a line and
  quotes nothing of the text, for a parse failure is logged.  And a submode's `!` does
  not end the stanza it is in: the IOS XR interface parser ended an
  interface at the `!` of its `ptp` block and lost every address after
  it, on a committed capture of a certified codec.  **The blind
  spot:** every check read that capture through the parser that lost
  the lines -- the mesh compares the source's tree with the target's,
  and an address neither holds is no drift -- and the scanner's own
  test pinned "an indented `!` closes a stanza" as its rule; the guard
  counts each interface's address lines by its indentation, by hand
  (`tests/unit/migration/test_cisco_iosxr_indentation.py`).
  **And where the device reads a text without its indentation by the
  mode each command leaves open, reading it needs every mode's
  words, which the vendor does not list: it is a form the device
  takes, and still not one to read -- unlike AOS-S, whose printed
  `exit` closes each context, the text says nowhere where a mode
  ends -- so it is refused in words, with the parser's reason, not
  the device's.**  EOS runs a typed or pasted line in the deepest open
  mode that accepts it (Arista's transcripts show it), and Arista's
  own generator deploys a config through eAPI as a flat stream, so a
  flat EOS text has a meaning to the switch (inferred) -- but no
  Arista page lists the words each mode takes, and the parser had
  read such a text as a second VLAN for each `vlan` block under
  `router bgp` and not one address, in jobs that said `completed` or
  were `partial` for another reason, none saying a line was not read.
  The sentence says what the parser cannot do, never what the switch
  would do.  The AOS-CX, IOS-XE CLI, NX-OS and OS10 parsers refuse
  such a text the same way, and the check counts as indentation what
  their READERS count: they take any white space for it, and a check
  that knew a space or a tab alone would have refused a text indented
  with no-break spaces that they read whole
  (`first_flat_stanza(..., any_white_space=True)`,
  `tests/unit/migration/test_a_flat_text_is_refused.py`).  Nor is a depth rule a reading where the device places a
  line by its mode: inside an EOS interface no depth tells a
  submode's line from the interface's own, so every indented line is
  the interface's (a known limitation), and only `router bgp`, whose
  blocks are real, is read by depth.  **And a body that runs to its
  own end (`EOF`) is text, never lines of the config: unread, a
  banner became an administrator account.**  A printed `banner motd`
  body is as it was typed and ends at `EOF` in column 0 (Arista's
  pyeapi reads it so), so every reader took its lines for the top
  level, and a line `username <name> privilege 15 nopassword` in it
  was a privilege-15 account with no secret on the target.  Every
  such body is emptied, its lines keeping their numbers, before any
  reader of the parse -- the Tier-3 rows included -- and a body with
  no `EOF` is refused.  A body that only a generator is seen to print
  (a certificate and its key) is opened only where its own first
  line proves it (PEM): taken on the generator's word, a printout
  with one body lost every line after it (caught before release).
  **The blind spot:** no
  committed capture has a banner, and every check read the captures
  as printed; the guard writes the banner and reads every target's
  output for its words
  (`tests/unit/migration/test_arista_eos_indentation.py`).
  **And the rule is every parser's, each ending a body its own way,
  from its vendor**: IOS-XE and NX-OS at the delimiter anywhere (an
  IOSv printout puts the closing `^C` after the text, so "alone on a
  line" never ends its banners), AOS-CX at a line that ends with its
  delimiter, OS10 at a line of the delimiter alone, AOS-S at a quote no
  backslash escapes, IOS XR at the one character after its type,
  anywhere (XR prints the delimiter that was typed, never a fixed
  `^C`).  A body's lines are a device's lines: one that
  ends in a form feed or the like is refused (EOS's pass too).  Where
  a printout cannot say where a banner ends, the code refuses what it
  can see -- AOS-S text after its quote, and the end a device printed
  left outside every body because the banner's own text held it
  (IOS-XE, AOS-S, OS10) -- and the rest is a stated limitation, not a
  guarantee: a text that holds its end ALONE on a line on AOS-CX, or
  holds it and then opens another banner, ends there unseen (on AOS-CX
  a line with text before its end is refused wherever the two readings
  of it put different lines in the configuration); and
  an IOS XR banner set through NETCONF can be printed with no end, and
  runs on over the configuration after it -- read by nothing, and
  counted in the banner's row, but not translated -- except where its
  first character says it may be such a text (the comment mark, or a
  letter or a digit with more of its line): there the line that ends
  it after text is refused, since read as typed that text is the
  banner's and read with no end it is configuration.  Where two readings
  of the vendor's grammar end a banner on different lines (IOS XR's
  `^C`, one delimiter or two), the line is refused, never one reading
  picked (`_scanner.without_text_bodies`;
  `tests/unit/migration/test_a_banner_is_text.py`).

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
