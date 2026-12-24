# A credential is one value

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** write a credential where one value goes unless it IS one
  value there.  A renderer puts a value into its line as it stands,
  and a word-at-a-time CLI reads a value that holds white space as two
  words, the second as whatever that place takes next: NX-OS
  `snmp-server community public rw` is a READ-WRITE community
  `public`, an EOS community's second word is an ACL name, a password
  `secret scrypt` sets `secret`.  Every line-grammar renderer did this
  for every password, community, SNMPv3 user and VRRP/HSRP key, and
  AOS-S, which quotes and documents no escape, ended a value at its
  `"`.  Which places quote, and with what escape, is the VENDOR's to
  say: no word-at-a-time CLI documents a quoted credential, so such a
  value is not written there, and a secret is never altered to fit (a
  secret with a space replaced is another secret).  It is left out
  with the granularity the credential rules above set, and said in a
  line that names the place and never the value -- three review lines
  quoted the very key they could not write.  Where the target quotes,
  escape as it documents (`_one_value.py`; FortiOS and Junos `\"`,
  VyOS none at all).  **The blind spot that hid it:** no committed
  input holds such a value, every check read the captures, and a
  codec's round trip to itself writes the two words and reads the
  same two back.  And a check of "the secret is in no comment" has to
  run whether or not the target writes the field: the first version of
  the guard looked only where the one-word value was written, and the
  AOS-S line that quoted an MD5 key it could not write passed it.
  Guarded by `tests/unit/migration/test_a_secret_is_one_value.py`,
  which reads every target's output as text, and is handed each
  defect it is for.  A RADIUS key is under the rule too, its server
  kept; on IOS-XE, where Cisco documents that the key runs to the end
  of its line, a key with spaces inside it is written as it stands.
  **What is not a secret is under the same rule, by what it is**
  (`one_value_tree`, which each line renderer runs on the tree before
  its first line).  A NAME that labels (host name, VLAN, VRF, route
  name) may be written as one word (`_` for each run of white space,
  `'` for a `"`) and said; an ADDRESS (a server, a domain, a gateway)
  is never altered, so it is left out and said, and a static route
  whose gateway it is goes WHOLE (a route that keeps its destination
  without its next hop is another route); a TEXT is written to the end
  of the line where the vendor documents that place so, written and
  said where no page does, and quoted where the target quotes (OS10's
  description: Dell does not keep the spaces of an unquoted one).  A
  name is changed ON THE TREE, once, never at the line that writes it:
  a VRF is named on its own stanza, on every interface in it and on
  every route of it, and a name relabelled at one of those lines and
  not at another is two VRFs; and a relabel that would give a VRF
  another VRF's name is told apart.  **The blind spot:** two
  renderers already wrote the host name with `_`, from a helper whose
  own docstring said to extend it only after auditing each codec's
  grammar; nobody did, the other six wrote `hostname a b`, and the
  IOS-XE route name holding a space was left out with nothing said.
  Guarded by `tests/unit/migration/test_a_name_is_one_word.py`, which
  reads every target's output as text with a table of the places
  that read to the end of the line typed from the vendor references
  (or a committed capture that prints such a line),
  counts the places a name goes before and after, and is handed each
  defect it is for.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
