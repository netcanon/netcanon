# A credential salted to its source device

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** re-emit a credential that is SALTED TO ITS SOURCE DEVICE.  An
  SNMPv3 USM key is localised against the agent's engine ID, so writing another
  vendor's key into the target's key leaf yields a config that commits cleanly
  and authenticates nobody — 30 records on the corpus before #463.  Where the
  canonical value is an opaque blob on both sides, gate on PROVENANCE
  (`tree.source_vendor`), not on the value's shape, and refuse rather than
  invent a plaintext form the target does not accept.
  Corollary (#464): where the target DOES have a portable form, use it rather
  than refusing — NX-OS localises a passphrase itself, so a passphrase must
  render WITHOUT `localizedkey`.  Classify the key by the SOURCE CODEC'S
  GRAMMAR, never by the value's shape: a sanitised fixture makes a localised
  digest look like a word.  Shared policy: `netcanon/migration/_usm_keys.py`.
  Corollary (#465): the portable form may be a DIFFERENT LEAF, not merely the
  same leaf without a keyword.  Junos derives the key from
  `authentication-password`, so a passphrase routes there while
  `authentication-key` stays reserved for Junos's own value; Arista's slot
  takes a passphrase and DERIVES the key, so feeding it a digest is the same
  defect wearing the opposite shape.  When a render starts emitting a leaf,
  teach the parser to read it back in the SAME change, or the recovery path is
  itself a silent loss.  And refusing a v3 user means refusing every line that
  composes it: a Junos VACM `security-to-group` binding left behind without a
  usable key is a half-configured account.  Gate on
  `auth_protocol or priv_protocol` -- gating on auth alone lets a
  privacy-only user carry a foreign key straight through.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
