# A line in the vendor's own form

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a line in the form another vendor has for it, and
  never take our own parser's word that a form is the platform's.  The
  IOS-XE renderer wrote `vrrp <g> ipv6 <address>`, the Arista one
  `ipv6 address autoconfig` and `ipv6 address dhcp`, the Junos one a
  `description` under a `vrrp-group`, and five wrote a link-local
  address in the form of a global one or with a prefix length the
  platform takes none of: none is in the vendor's syntax, each was
  read back by the codec's own parser, and the jobs said nothing.
  Before a renderer writes a line, find its form in a
  committed config of that platform or in the vendor's documentation;
  where the vendor has no line for the value, declare the path lossy
  and hold the job with a `review:` line, and where the search shows
  neither, say so.  Guarded by
  `tests/unit/migration/test_a_line_form_is_the_vendors.py`, which
  reduces every line the text codecs write for the trees of
  `test_a_supported_path_is_written.py` to its form, and fails for one
  that no committed config of the platform's own has and no table: the
  documented forms, each under its page, and the forms looked for and
  not found, each with what was looked for.  A config this project
  wrote vouches for nothing there: it has the forms the project thought
  right, and the lines that stand in it alone are a third table, of
  forms nobody has looked up, which may only get shorter.  The test
  reads forms, not values, and the pages were read as search results
  quote them.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
