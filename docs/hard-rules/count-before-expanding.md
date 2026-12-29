# Count before expanding, and look at the deadline

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** turn a few bytes of a config into many entries without
  counting them first, never loop over a config's lines without looking
  at the deadline, and never catch broadly between the two and their
  caller.  A range is thousands of entries, `all` is 4,094, two honest
  counts multiply, and an interface stanza is one line: the size of a
  text bounds neither the memory a request takes nor its time.  One
  AOS-S line of 800 port ranges (11 KB) was 295 MB to parse; 1,000
  trunks that allow `2-4000` were gigabytes; 50,000 one-line interface
  stanzas (0.9 MB) were 240 MB.  `netcanon/migration/limits.py` counts
  what a request makes and refuses past a limit, in a sentence:
  (1) **an expander charges before it makes** -- `charge("vlan_ids",
  high - low + 1, token)` on the line before the list -- so that the
  refusal comes before the memory is spent.  The count of every
  finished parse (`census`, at the boundary every `parse` crosses)
  holds a tree whose expander nobody found to the same limits, after
  the fact; a test tells the two apart, and fails a parser that is
  refused only there.  What stands for many entries is not always a
  token.  A trunk that states NO allowed list is the 4,094 ids on
  four platforms, from a stanza of two lines: it is charged as `all`
  is, where its list is made (`unstated_trunk_list`), and so are the
  copy a first `add` or `remove` starts from and, where two records
  are made of one interface, the list each is given
  (`TrunksByName`).  When a
  value is given a meaning that is thousands of entries, look for
  every place that now MAKES them: the rule that reads the source
  finds a new `range(...)`, not a copy of a list that has grown.
  (2) **a loop over lines goes through `ticked(...)`** (a `while`
  calls `tick()`), in every module that reads config text.  A thread
  cannot be stopped from outside; only work that looks at the clock
  stops.  A text that is not read a line at a time is walked all the
  same: hierarchical Junos is cut into tokens a character at a time,
  and whoever takes the tokens takes them through `ticked(...)` --
  the rule that reads the source knows a loop over lines, and does
  not know that walk, so it has a test of its own
  (`TestJunosAsPrinted`).
  (3) **a broad `except` on the way names `LimitExceeded` first.**  The
  handler round the Junos block-form conversion turned a refusal into
  advice to run `display set`; the per-probe net in detection would
  turn "out of time" into "no codec knows this text".
  And a refusal is a RESULT, with the same care a translation gets: a
  `failed` job whose `error` begins `refused:` (never `parse failed`,
  which the migrate page answers with "did you mean another vendor?")
  and whose `refusal` says the same as data; HTTP 413 from the
  sanitiser; a note from `detect-deployment`; exit 2 from the command
  line.  It names what was large, how large, and the limit, and under
  the public demo's limits it names no setting, because a visitor
  cannot change one.  What a refusal quotes from the config goes to
  the client and NEVER to a log.  Every handler that takes config text
  opens the SERVER's scope with the server's own setting
  (`limits.server_scope`, `_migration_helpers.request_limits`): work
  that opens none runs under `standard`, which on the demo is several
  times what an instance holds.
  (4) **every limit is for ONE request, and "one request fits" was
  measured one request at a time.**  Two of the largest requests the
  demo's limits admit, at once, ended an instance either fitted in --
  and the sanitise page itself sent two at once.  Under `small` a
  server therefore works on one request at a time, the turn taken
  where the scope is opened.  Serialising the WORK was not enough, and
  the measurement said why, three times: the answer was made after the
  handler returned, by the framework, at several times its size (a
  job handler returns `job_answer(...)`, and the turn stays with the
  request until its answer has gone out); memory a thread freed was
  kept for that thread (a request with its turn trims first); and a
  body was read before its request could ask for a turn, so a burst
  of bodies ended an instance that refused nearly all of them (a
  request is counted when its HEADERS arrive, in the outermost
  middleware, and one more than may work and wait is answered there,
  unread).  Two more of the same kind, each found by a client that
  did not behave.  **A limit that gives a turn back and keeps the
  memory has limited nothing**: the turn lent to an answer nobody
  read was taken back at the deadline and the answer stayed, so four
  of them ended the instance one at a time -- at its request's
  deadline an answer that has not gone out is abandoned.  And **"the
  server took it" is not "it went out"**: a server takes a whole body
  into its buffer at once, so an answer is handed over a little at a
  time.  And "the server closed the connection" is not "the connection
  is closed": a server closes one when what it wrote has been taken,
  and a client that takes nothing kept megabytes of socket buffer for
  as long as it stayed -- which only the system can end, so the
  launchers ask it to (`listening_sockets`).  Read what the CONTAINER
  holds (`memory.stat`: `sock` is the server's too), not what the
  process holds.  Measure a memory limit in a container shaped
  like the target, with requests AT ONCE, with clients that leave,
  stall and do not read, and many times over -- an
  instance does not come back down, and four rounds do not show where
  it levels off.  And say busy as busy: a request that waited for its
  turn and then ran out of time was refused as slow, with advice to
  run a server that allows more time.
  The deadline does not stop a renderer; SECURITY.md
  says so, and a test pins that the document says no more than the
  code does.  Guarded by `tests/unit/migration/test_limits.py` (each
  limit; every codec's parse stopped at a deadline it has passed;
  the three rules above read from the source, each with a table a new
  case fails until it is in) and
  `tests/integration/test_config_limits_api.py` (every handler that
  takes text, found by what it takes).  A number changes in
  `limits.py`, in the documents and with the measurement that says
  why: `tests/unit/test_limits_docs_truth.py` holds the three together,
  and `small` was sized in a container shaped like a demo instance
  (`docs/demo-plan/07-budget.md`).

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
