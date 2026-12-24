# An unrecognised secret is not plaintext

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** let an unrecognised secret classify as plaintext.  A classifier
  whose final branch is "anything I don't recognise is a literal password"
  fails OPEN on credential material: the digest is then re-emitted under the
  target's cleartext marker and BECOMES the password.  A bare crypt string
  carrying no algorithm tag — the form VyOS stores natively — did exactly
  this on 14 of 14 records, while both capability matrices declared the
  field SUPPORTED so the migration reported no loss at all.  Classify
  structured secrets by prefix, and make the default for an unmodelled
  `$id$` shape REFUSE migration.  Order matters when fixing this: recognise
  the known forms FIRST, then close the default — flipping the default
  first refuses every real record at once, which is a false-positive blast
  rather than a fix.  Note that refusing a secret drops the whole account,
  so the paired expectation YAMLs must be re-authored in the same change
  (the doc-sync row on a capability-matrix change).  Guarded by
  `tests/unit/migration/test_secret_fail_open.py`.
  Classification is only half of it: **every codec that renders a local
  user must call `is_migratable()`**.  Four did not until #461, and two of
  them wrote foreign digests behind a cleartext marker regardless of how
  well the secret was classified.  A new user-rendering codec goes in
  `_USER_RENDERING_TARGETS` in that test file, which fails for any render
  path that skips the gate.
  And the gate is only half of a refusal: **the account goes with its
  secret.**  FortiOS, RouterOS and OPNsense called the gate, wrote the
  review line, and then wrote the account without its password --
  `edit` and an access profile, `add group=full`, a `<user>` element --
  and a RouterOS user added with no password has a blank one: on the
  committed captures, 93 accounts onto FortiOS and 99 onto RouterOS
  were written with no password, in jobs that reported the review
  line and nothing else.  Every check asked whether the SECRET reached
  the output; none asked whether the ACCOUNT did.
  `test_a_refused_secret_takes_its_account_with_it` reads every
  target's output for the account's name outside a comment.
  And never let a TAG decide the algorithm when the tag cannot be trusted:
  a vendor envelope (`junos:`) or a parser that tags everything one way
  (OPNsense `bcrypt:` over a `$6$` body) must defer to the payload's own
  crypt(3) id (#462).  Fails closed, but refuses every account it mislabels.
  And never take a TYPED password to be accepted everywhere: `plaintext`
  is an algorithm like any other, in a target's accept set only where
  the target has a line that takes a typed password and hashes it
  itself.  The policy called it "implicitly accepted by every target",
  and Junos and OPNsense, whose config holds a password only as a hash,
  wrote the typed string as the hash -- an account no password opens.
  Guarded by `tests/unit/migration/test_a_typed_password_is_not_a_hash.py`,
  which reads each target's output as text against that vendor's form
  for a typed password, typed by hand, not asked of the renderer.  The
  same holds for anything that REPLACES a secret: the sanitiser faked
  every tagged hash (`arista:sha512:`, `5 `, `junos:`, `sha1:`) and every
  AOS-CX ciphertext as `fake-hash-NNNN`, which the policy reads as typed,
  so a sanitised config held typed passwords where the device held
  hashes, and on Junos lost the account.  A fake is the same kind of
  secret as what it replaces (`tests/unit/tools/test_sanitize_keeps_a_secrets_kind.py`).
  And no secret at all is not a secret that every target takes: a
  user the source gives no password (nothing, or a tag with nothing
  after it) was written by every target but AOS-S -- `nopassword` on
  IOS-XE and EOS, an account that logs in with none -- since every
  gate asked whether a hash could be re-used and an empty one raised
  no question.  Every renderer of local users asks `holds_no_secret`
  first and writes a review line in place of the account, the
  source's own platform included (the tree does not say whether the
  source MEANT no password).  Guarded by
  `tests/unit/migration/test_an_account_with_no_password.py`, which
  reads each target's output for an account with a reader of the
  target's grammar the test owns, not only with the target's parser
  -- the IOS-XE, NX-OS and AOS-CX parsers did not read back the
  account their renderer wrote, so a parse of the output found nothing
  to object to.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
