# A credential surface is not gated because its neighbours are

One of the Hard Rules of the contributor rules, with its history.  The
rule's statement and what checks it are in
[`AGENTS.md`](../../AGENTS.md#hard-rules-never-break); this page holds
the rest: the failure that made the rule, what hid it, and the
corollaries found since.  It was moved here from `AGENTS.md` word for
word; what a later change teaches about the rule is added here.

- **Never** assume a credential surface is gated because its NEIGHBOURS are.
  Local-user password hashes (#460-#462) and SNMPv3 USM keys (#463-#472)
  each got a shared portability policy; RADIUS shared secrets, the third
  credential class on the canonical tree, had **no gate at all** until
  #482 -- every render path wrote `CanonicalRADIUSServer.key` verbatim
  into the target's key slot.  Five of the six leaked a FortiGate
  `fortios:ENC <blob>` -- a secret encrypted under the SOURCE device's
  own key -- into a field the target reads as the LITERAL shared secret,
  and the sixth ran it backwards, stamping `ENC` onto a plaintext secret
  from Aruba or OPNsense and so asserting a provenance the value never
  had.  Policy now lives in `netcanon/migration/_radius_secrets.py`.
  When adding ANY new secret-bearing canonical field, the question is
  not "does a policy module exist" but "does THIS field route through
  one".  Guarded by `tests/unit/migration/
  test_radius_secret_portability.py`, whose completeness test walks
  `list_public_codecs()` and fails for any target that emits a foreign
  encrypted secret.
  Two corollaries this class keeps re-teaching.  (1) Refusal granularity
  is per-surface, not universal: refusing a v3 user means dropping every
  line composing it (#465), but refusing a RADIUS secret must KEEP the
  server record -- a keyless `radius-server host <ip>` is a
  half-configured server the operator can see and finish, while a
  vanished one is an invisible hole in their AAA config.  (2) Closing a
  default must not become a false-positive blast: classify by envelope
  and PROVENANCE, so a plaintext secret that merely CONTAINS a colon
  (`my:secret`) stays migratable while an unregistered envelope from an
  unvouched source is refused.  (3) A gate reads what the parsers hand
  it, and is no better than their reading.  The IOS-XE CLI parser kept
  a `key 7` type IN the value (`7 <blob>`) and dropped it on the
  one-line form, the EOS parser read `key 7 <blob>` as the secret `7`,
  and the AOS-S parser read `encrypted-key "<blob>"` as the plaintext
  `<blob>`: none carried an envelope, so the gate called each a typed
  secret and every target wrote the stored form into its
  literal-secret slot, in jobs that said `completed`.  And the
  FortiGate parser put EVERY `set secret` behind `fortios:`, so a
  secret typed without `ENC` was refused everywhere.  A fourth surface,
  the key of a VRRP or HSRP group, had neither gate nor envelope until
  after 0.8.2: Junos's `$9$...` was written as the key itself onto four
  targets (`netcanon/migration/_vrrp_keys.py`;
  `tests/unit/migration/test_a_vrrp_key_is_carried_as_typed.py`).
  What a value is
  is said by the grammar it was read from, which only its parser has:
  each parser envelopes its platform's stored form (`iosxe:`, `eos:`,
  `aoss:`, `fortios:`) and only that platform's renderer writes it
  back.  **The blind spot:** the gate's tests built their trees with
  the envelope already on, or parsed the FortiOS `ENC` form alone, so
  every value they handed it was already right -- and a parser test
  pinned the IOS-XE value `7 <blob>` as the key.  Guarded by
  `tests/unit/migration/test_a_radius_key_says_its_form.py`, which
  sends each stored form of each grammar through its parser onto
  every target and reads the output as text and with the target's
  parser; and the envelope-registry test now fails for a snippet its
  parser reads no keyed server from.  (4) A credential reaches a
  client by more than the output.  The rows of
  `dropped_tier3_sections` are painted on the migrate page and
  returned in every job's answer, and a detector that takes a
  header's whole line took what the line holds: an IOS `crypto isakmp
  key <key> address <peer>` line was its row, the pre-shared key in
  plain text or type 6, from the IOS-XE CLI, EOS, AOS-S and NX-OS
  parsers onto every target, with no output holding it -- and every
  check compared trees or read the output.  A detector's label is cut
  after a word that names a secret, by a PART of the word
  (`_tier3_detection._shown_label`: by substring, `keyring` and
  `mapping` would be cut too).  Guarded by
  `tests/unit/migration/test_a_row_holds_no_secret.py`, which writes
  each grammar's secret lines into every committed capture, looks for
  the secrets in every row and every job's rows, and is handed the
  defect.  A new place that shows a client text of the config is a
  credential surface: plant a secret in it before calling it safe.
  (5) A credential the source did not state is not filled in.  A
  trap host names the community its traps are sent with; with no
  community in the tree, six renderers wrote `public` -- on FortiOS
  a community record its hosts could QUERY the device with -- and
  Junos a trap group called `targets`, the name it sends as the
  community.  A missing secret is a `review:` line for the operator
  to finish (`no_trap_community`), never a default, and least of
  all the word every scanner tries first.  Guarded by
  `tests/unit/migration/test_a_trap_host_has_no_invented_community.py`.
  (6) A credential the source states for ONE thing is not given to
  another, and a secret that is only SENT is not made one the device
  ANSWERS with.  The tree held a trap host as an address, so every
  target sent every host the device's first community -- a host the
  source sent its own, or a Junos group's hosts whose name is their
  community, were sent a string the source never sent them, in jobs
  that said `completed`.  A host now holds its community; a target
  that has one community for every host, or one for an address,
  says the host it cannot send its own; and on a target whose host
  line or record makes the community one it answers queries with
  (IOS's `snmp-server host`, a FortiOS record, RouterOS's
  `trap-community`), a community the device does not state is a
  `review:` line, not a new way in.  Guarded by
  `tests/unit/migration/test_a_trap_host_keeps_its_community.py`.

---

See also: [`AGENTS.md` § Hard Rules](../../AGENTS.md#hard-rules-never-break) ·
[what this folder is](README.md) ·
[`docs/METHODOLOGY.md`](../METHODOLOGY.md)
