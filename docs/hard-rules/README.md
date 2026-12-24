# Hard rules: their histories

Each page here is one Hard Rule of the contributor rules
([`AGENTS.md`](../../AGENTS.md#hard-rules-never-break)) with what it took
to learn it: the failure that made the rule, what hid that failure, and
the corollaries found since.  `AGENTS.md` keeps each rule's statement and
what checks it, and links the rule's page; this folder keeps the rest, so
that the file every session reads stays short.  The text was moved here
word for word.

Read a rule's page before you change what the rule guards.  When a bug
teaches something new about a rule, add it to the rule's page in the same
change.  A new rule gets a page when there is more to say than a few lines
(the doc-sync row "A new hard rule" in `AGENTS.md`).

`tests/unit/test_the_rules_link_their_history.py` checks every link in
`AGENTS.md` and in these pages, every path a rule's `Check:` names, that
every rule ends with a `Check:` that names its tests or says "no
automated check" in those words, that each page is linked from one rule
and states what that rule states, and that a rule with no page stays
short.

---

See also: [`AGENTS.md`](../../AGENTS.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md) ·
[`docs/agent-workflow.md`](../agent-workflow.md)
