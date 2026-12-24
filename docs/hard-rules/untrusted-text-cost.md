# The cost of text nobody vouches for

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** hand text nobody vouches for to code whose cost you have not
  measured.  A config is whatever was pasted, a request carries megabytes
  of it, and a pattern at work does not let the server's other threads
  run.  Five shapes took time that grew with the SQUARE of the text, each
  in shipped code, each found after the one before it had been declared
  fixed:
  (1) **a line-anchored pattern that begins with `\s`**, applied to a
  whole text under `re.MULTILINE`.  `^\s+X` does not mean "X, indented":
  `\s` matches a newline, so from every line start the pattern walks to
  the end of the run of blank lines it is in.  A probe window of lines of
  spaces held `/detect` for about a minute.  Write `[^\S\n]` (white space
  that is not a newline — `arista_eos/parse.py` already called it `_WS`).
  It was also not what the pattern meant: `^\s+bgp\b` matched a
  top-level `bgp` line that followed a blank one.  Nor is it only the
  first: EVERY white space of a pattern applied to a whole text under
  `re.MULTILINE` is `[^\S\n]`, or a word with nothing after it on its
  line takes the first word of the next line for its value -- a bare
  `hostname` named the device after the line below it, an NX-OS
  `snmp-server user` line with no `auth` took its key from the next
  line, and that line was read a second time as itself.  Guarded by
  `tests/unit/migration/test_a_pattern_reads_one_line.py`, over every
  pattern of `netcanon/migration` the cost test finds.
  (2) **a lazy value in front of trailing white space** — `(\S.*?)\s*$`
  re-reads the rest of the line for every character it takes.  Write
  `(\S(?:.*\S)?)\s*$`: from the first character that is not white space
  to the last.  And its cousin, two runs that can each take the separator
  between them (`\S+:\S+`, `[ \t]+.*`): make one of them unable to.
  (3) **a search that fails and starts again inside the run it has just
  crossed** — `(\d+)$` on digits and then a letter, `([\w-]+)=` on a long
  word.  Say where the thing begins: `(?<!\d)(\d+)$`.
  (4) **code that is no pattern at all**: a continued line joined with
  `buffer += ...` and trimmed with `buffer.rstrip()[:-1]` copies everything
  gathered so far for every line it grows by.  Parsing three megabytes of
  RouterOS lines that each end in a backslash took two and a half minutes.
  Gather pieces and join once.
  (5) **a handler that runs once per line and looks through everything
  the earlier lines made** — `next(r for r in intent.routing_instances
  if r.name == name)`, `any(...)` over the routes so far, `name in
  a_list`, `{i.name: i for i in intent.interfaces}` built for every
  `trunk` line, a pass over every interface at the end of every block.
  Nothing about one such line is slow; the cost is the square of the
  NUMBER of stanzas, on a config with nothing odd in it.  Six thousand
  RouterOS DHCP networks and their pools took 37 seconds; an Arista
  `interface Vxlan1` stanza written six thousand times, 9; sixteen
  thousand Junos static routes, 7.  Find the record by key:
  `GrowingIndex` (`netcanon/migration/codecs/_helpers.py`) reads each
  record of a growing list once, whoever appended it, and a pass over the
  whole tree is made once, after the last line.
  The first of these was fixed as "the class", with a test that timed
  whole filler lines and short units repeated from the first character;
  it passed, and the next three were then found by reading — one of
  them in a file that change had edited.  The fifth was found after the
  test had been rewritten to build its texts from each pattern: no text
  built from a pattern or a run has many stanzas in it.  **A check does
  not reach further than the texts it builds**, so
  `tests/unit/test_untrusted_text_cost.py` builds each text from the thing
  it is for: for every regex the product holds (source literals, compiled
  patterns and pattern-shaped strings a module or class keeps, patterns in
  the shipped device definitions) what the pattern needs before one of its
  repeats, then a run of what that repeat accepts, then something the rest
  refuses; and for every public codec's `probe` and `parse`, a real capture
  with a run put into it — of empty lines, of lines that go on (a
  continuation, an open quote, an open brace), of white space inside each
  of its own lines.  The fifth shape has a search of its own, which
  takes minutes and is run by hand: `tools/stanza_cost_search.py` writes
  every line and block of every capture many times over (and of every
  other codec's captures translated onto the codec, for the lines its
  own captures lack), and every two
  kinds of top-level line whose first words agree and then part (a view
  and a user, a pool and a DHCP network) many times over together.
  With `--stage render` it times each codec's RENDERER on the trees its
  parser makes of the same texts, since no deadline stops a renderer;
  with `--stage plan`, what a job from the codec onto each other codec
  does after the parse (the transforms, the checks, the target's
  renderer and the read of its output) on the trees the SOURCE's parser
  makes, which hold what the target's own parser may never give its
  renderer.
  Each codec is searched in a process held to `--memory` megabytes, and
  a unit that needs more is a finding, not a crash: no limit bounds
  what a renderer holds either.
  **Run it when you change a parser's handler or a renderer, or add a
  codec**; what it found is pinned
  in the same test module, a text for each handler that was mended, and
  a new finding is added there with its fix.  None of it is a proof.
  Not reached: a pattern assembled at call time from parts that are not
  literals and not kept, where no committed input makes the product
  assemble it (one that a committed input does is recorded where it is
  handed to `re` and timed like any other); a handler for a line no
  capture has and no
  translation writes; work that
  needs two kinds of stanza to grow together where they are not two such
  top-level lines (two kinds inside one block or a config written all
  in braces, unless the search is asked for them with `--kinds
  inside`; two top-level stanzas whose first words differ, unless it
  is asked for them with `--kinds apart`, and then not past the first
  ten kinds of stanza of a text; two kinds in two blocks, unless it
  is asked for them with `--kinds across`, and then not past the first
  record of each of the ten sections of a text that hold the most
  records; a top-level line beside a kind of another first word,
  unless it is asked for them with `--kinds lines`, and then not past
  the ten kinds of a text that hold the most units; a kind past
  the first twelve after one path, or the first eight inside a block;
  a reader that looks, for
  each line of the earlier kind, through what the later kind made,
  unless the search is asked for the order with `--order turn`, and
  then not where a RouterOS section line it writes again holds a
  command, nor, for two records in two sections, where the parser
  does not read a section written again as it reads it once); records
  of an XML list whose entries share one element name and are told
  apart by no number in the text under them; a copy of XML whose
  numbered name or value the parser refuses; a shape nobody
  thought to build.  A sixth shape was known when that list was written, and is
  mended: a list of ONE record that a line adds to after reading it
  (`if pair not in entry["ipv4"]: entry["ipv4"].append(pair)` — the
  addresses of one interface, the members of one LAG, the route targets
  of one VRF).  No index of the records helps, there being one; use
  `Uniques` (beside `GrowingIndex`), or keep a set beside the list.  The
  test module reads the source for that idiom, and a new one fails
  until it is mended or listed there with the bound that makes it
  harmless.  And time is not the only cost: **a repeat of a GROUP
  keeps a record of every time round** until its match ends
  (`(?:[^"\\]|\\.)*` inside quotes, `(?:,\w+)+`, `(?:[ \t].*\n)+`), 50
  to 200 bytes a character in CPython, where a repeat of one character
  class keeps none.  Its time is linear, so the clock passed it: an
  AOS-S `snmp-server location "` and a megabyte held 194 MB, on a demo
  instance of 256 MiB -- found only when a runner short of memory made
  it look steep.  Make such a repeat possessive (`*+`, `++`) where
  giving a time round back cannot make a match, and show that it
  cannot on every short text there is; or bound the text before the
  match (`LONGEST_NAME` in `netcanon/storage/file_store.py`).  The
  same module reads what every regex HOLDS for each character of the
  texts it builds (`_held_on`), by `tracemalloc`, which a busy machine
  does not move; a pattern that holds and is bounded goes in
  `KNOWN_HOLDING` with its bound.  None of this is about what a
  config EXPANDS to (`1-4094`
  is seven bytes) or the product of two kinds of stanza that grow
  together: those are counted and limited, by the rule after this
  one.  When you find a
  shape the search missed, add it to the search in the same change as
  the fix.  A pattern that is slow and safe (it reads only data the
  server ships) goes in that module's `KNOWN_SLOW` with the reason; an
  `re` call whose pattern is not a literal, or whose flags are not
  written out, goes in `NOT_LITERAL` with what covers it.  Earlier fixes
  of single patterns are pinned in
  `tests/unit/migration/test_redos_hardening.py` and
  `test_parse_quadratic_scan_perf.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
