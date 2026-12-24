# A word for everything, for a list that is everything

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a target's word for "everything" for a list that is
  not everything.  `vlan members all` is every VLAN the switch has and
  every VLAN it is given later; the Junos renderer wrote it for any
  trunk list of 4,000 ids or more, so `switchport trunk allowed vlan
  1-99,101-4094` — a line whose whole point is VLAN 100 — came out as
  `all`, VLAN 100 back on the trunk, in a job that said `completed`
  with nothing to report.  The shared projection read `2-4094` as
  "all" as well and stamped the trunk onto a declared VLAN 1.  A
  shorthand is right for the exact set it names and for nothing near
  it: "long enough" is not "all", "all this config declares" is not
  "all", and the ids a nearly-full list leaves out are the ones the
  operator wrote the list for.  Where the target can state the list
  as it stands (Junos takes ids and ranges as members), write that.
  The audit had the evidence and it was explained away: the only
  committed trunks that leave a VLAN out are two Arista `2-4094`
  peer links, and the VLAN 1 they gained on Junos was pinned by a
  test as "a documented one-VID asymmetry".  Guarded by
  `tests/unit/migration/test_a_vlan_left_out_stays_out.py`, which
  renders such trunks onto every public codec and reads the OUTPUT
  three ways — the target's parser for the VLAN left out and for the
  declared VLANs the list holds; the whole list as a set where the
  target's parser reads one (the declared VLANs are a handful of
  ids, and a renderer that lost thousands of the others passed the
  first reading alone); and the text for the word itself, since a
  parser can read its own word for "all" as something a check of ids
  does not see (AOS-CX read it as an empty list).  The same class was
  open one step on — an EMPTY list written as every VLAN on four
  targets — and that module pinned which.  It is mended, the pin is
  gone, and the assertion that no target does it stays there; what
  made it is the rule on "not stated" below.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
