"""Cross-codec user-secret migration policy.

Recognises hash-algorithm formats that cannot be re-used on
a target vendor and exposes helpers each codec calls before
emitting password material.  Centralises the policy that was
previously duplicated in aruba_aoss/render.py.

Canonical ``CanonicalLocalUser.hashed_password`` carries vendor-tagged
hashes from many sources.  The shapes observed in real captures and
the synthetic round-trip fixtures are:

* ``"alg:hash"``  (single colon, e.g. ``sha1:abc``)    -> ("alg", "hash")
* ``"vendor:alg:hash"`` (e.g. ``arista:sha512:$6$..``) -> ("alg", "hash")
* ``"<digit> <payload>"`` (e.g. ``9 $9$..``, ``5 $1$..``)  -> ("<digit>", "payload")
* a Cisco type no target takes (``6 <blob>``, ``4 <blob>``)
  -> (:data:`_CISCO_TYPES_NO_TARGET_TAKES`, "payload")
* any other ``"<digits> <payload>"``                   -> (:data:`_UNKNOWN`, ...)
* bare crypt(3) / vendor ciphertext (e.g. ``$6$..``, ``AQB..``)
  -> ("<algorithm>", "<whole string>") via :data:`_STRUCTURED_PREFIXES`
* structured but unmodelled (any other ``$id$`` shape)  -> (:data:`_UNKNOWN`, ...)
* anything else (no separator, no structure)            -> ("plaintext", ...)

``plaintext`` is a password a human TYPED, and a target takes one only
where its config has a line that means "this is the password, hash it
yourself".  Junos and OPNsense have none: their config holds a hash
(`encrypted-password`, `<password>`), and a typed password written there
was the hash literal of an account no password opens.  So ``plaintext``
is in an accept set like any algorithm, and absent from those two.

⚠️ The last line is a FAIL-OPEN default and is deliberately narrow.  It
used to catch everything unrecognised, including bare crypt strings —
so ``$6$..`` classified as plaintext, ``is_migratable`` returned True,
and the Arista render emitted it under ``secret 0``, EOS's cleartext
marker: the digest became the password, on 14 of 14 VyOS records.  Only
genuinely unstructured values reach it now.  An IOS-XE ``password 6``
reached it as well -- the Cisco parsers keep a type number in front of
the value, and ``6`` was not one the classifier knew -- so onto VyOS,
FortiOS, RouterOS and AOS-S the AES ciphertext was written as the
account's password.  A value that begins with a type number is a Cisco
secret, and one whose type is not modelled is refused.  Guarded by
``tests/unit/migration/test_secret_fail_open.py``.

Each target vendor codec calls :func:`is_migratable` before emitting
a ``password`` line.  When the hash cannot be consumed, the codec
should emit a ``format_review_comment`` line in the appropriate
comment syntax for that vendor and skip the password command — never
fall back to plaintext (would leak the hash literal as the password).

Before that it asks :func:`holds_no_secret`.  An account the source
gives no password is not written either: written without one it is
an account that can log in with none -- ``nopassword`` on EOS and
IOS-XE (Cisco: "No password is required for this user to log in"),
a blank password on RouterOS and FortiOS -- and the tree
cannot say whether the source meant that or only held no password
it could print (a RouterOS export holds none, a FortiOS admin for
remote login has none).  :func:`format_empty_hash_comment` is the
line written in its place, :func:`empty_hash_warnings` the job's
warning for it (the default of ``CodecBase.render_warnings``).

See also:
- netcanon/migration/codecs/aruba_aoss/render.py — original implementation
- tests/fixtures/real/user_smoke_findings.md issue #1 — bug report

Public surface:

* :func:`classify_hash` — split a vendor-tagged
  ``CanonicalLocalUser.hashed_password`` value into
  ``(algorithm, payload)`` per the four shapes documented above.
* :func:`is_migratable` — predicate: can *this* algorithm be re-emitted
  on *that* target vendor?  Codecs call this before deciding whether to
  emit a ``password`` line or a review-comment line.
* :func:`format_review_comment` — vendor-correct comment-syntax
  formatter for the review line emitted when a hash can't be migrated.
* :func:`holds_no_secret` — predicate: does this value hold no
  password at all?  Such an account is not written on any target.
* :func:`format_empty_hash_comment` — the review line written in its
  place; :func:`empty_hash_warnings` — the job's warning for each.
* :func:`weak_hash_warnings` — the job's warning for each account
  whose MD5 crypt password the rendered output carries: a weak hash,
  to be reset on the device.

Configuration surface:

* ``_UNIVERSALLY_UNMIGRATABLE`` — descriptive only.  NOT consulted by
  :func:`is_migratable`, which decides purely from ``_TARGET_ACCEPTS``.
  Its contents in fact contradict that table (it lists ``sha512`` and
  ``bcrypt``, which ``arista_eos``/``juniper_junos``/``opnsense`` do
  accept), so wiring it in would break working migrations.  Retained
  because a unit test asserts its membership; relabelled so the next
  reader is not misled into treating it as policy.
* ``_TARGET_ACCEPTS`` — per-target accepted-algorithm sets; the
  positive list backing :func:`is_migratable`.
* :func:`format_review_comment` builds its comment through
  :func:`netcanon.migration._comments.comment`, so a user name cannot
  end the comment it is named in.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable

from ._comments import comment

# ---------------------------------------------------------------------------
# Algorithm vocabulary
# ---------------------------------------------------------------------------

#: ⚠️ DESCRIPTIVE ONLY — nothing in production reads this.
#: :func:`is_migratable` decides from :data:`_TARGET_ACCEPTS` alone, and
#: this set contradicts it (``sha512`` and ``bcrypt`` below ARE accepted
#: by ``arista_eos`` / ``juniper_junos`` / ``opnsense``), so wiring it in
#: would break working migrations rather than harden them.  Kept because
#: ``test_universally_unmigratable_membership`` asserts its contents.
_UNIVERSALLY_UNMIGRATABLE: frozenset[str] = frozenset({
    "5",         # Cisco IOS type-5 (md5crypt with leading "5 ")
    "7",         # Cisco IOS type-7 reversible XOR
    "8",         # Cisco IOS-XE type-8 (PBKDF2-SHA256)
    "9",         # Cisco IOS-XE type-9 (scrypt)
    "sha512",    # Arista / generic crypt $6$ — not all targets accept
    "bcrypt",    # OPNsense / pfSense / generic $2y$
    "fortios",   # FortiGate ENC-encrypted blob
    "md5crypt",  # Synonym for some sources tagged as "md5crypt:..."
})

#: Per-target accepted algorithms.  ``"plaintext"`` (a password a human
#: typed) is accepted where the target has a line that takes one and
#: hashes it itself; a target missing from this table takes plaintext
#: only.
#:
#: Notes on individual targets:
#:
#: * ``aruba_aoss`` accepts ``plaintext`` plus the two hex hash forms
#:   AOS-S's ``password manager`` command can ingest verbatim, and its
#:   own ``encrypted-password`` ciphertext (:data:`AOSS_ENCRYPTED`).
#: * ``arista_eos`` accepts ``plaintext`` plus the algorithms whose
#:   payloads EOS's ``secret`` command can consume natively:
#:   ``"5"`` (Cisco bare-digit md5crypt), ``"md5crypt"`` (synonym
#:   tagged form), and ``"sha512"`` (Arista vendor-tagged or generic
#:   ``$6$``).  These keys mirror :data:`_ARISTA_SECRET_TYPE` in
#:   ``codecs/arista_eos/render.py`` exactly — the shared helper
#:   gates migratability while the codec-local table dispatches
#:   ``algorithm -> "secret <N>"`` tag for the emit form.
#: * ``cisco_iosxe_cli`` accepts the Cisco-native bare-digit forms
#:   plus the ``md5crypt`` alias.
#: * ``fortigate_cli`` only accepts its own ``ENC <blob>`` format
#:   (tagged ``fortios:`` here); foreign hashes cannot be consumed.
#: * ``juniper_junos`` accepts crypt-format $1$ (md5) and $6$
#:   (sha512) — they're recognised by the Junos commit-time hasher.
#:   Pure ``sha512`` from Arista IS migratable to Junos.  NOT plaintext:
#:   Juniper documents two ways to give an account a password,
#:   ``encrypted-password`` (a hash) and ``plain-text-password``, which
#:   takes no value and asks for the password at a prompt.  A typed
#:   password written as ``encrypted-password "<typed>"`` was the hash
#:   string itself.  (``plain-text-password-value`` takes one, and is a
#:   hidden command no Juniper page documents.)
#: * ``opnsense`` verifies local passwords with PHP ``password_verify()``,
#:   which consumes any crypt(3) hash.  It accepts bcrypt ($2y$) and SHA-512
#:   crypt ($6$); the latter is evidenced by real OPNsense HA configs in the
#:   corpus.  MD5 crypt is not accepted: no OPNsense capture carries it.
#:   NOT plaintext: ``<password>`` is what ``password_verify()`` checks a
#:   password AGAINST, so a typed password written there opens nothing.
#: * ``mikrotik_routeros`` does NOT accept foreign hashes — RouterOS
#:   re-hashes the supplied password itself.  Plaintext only.
#: * ``cisco_nxos`` writes every crypt(3) form under ``password 5``:
#:   ``$5$`` (its default) and the legacy ``$1$``.
#: * ``cisco_iosxr`` takes ``secret 5`` ($1$), ``8`` ($8$), ``9`` ($9$),
#:   ``10`` ($6$) and ``password 7``; a bare ``$6$`` re-tags as type 10.
#: * ``vyos`` stores a Linux crypt(3) string in ``encrypted-password``
#:   ($1$ / $5$ / $6$); plaintext goes to ``plaintext-password``.
#: * ``aruba_aoscx`` only takes its own ``AQB`` ciphertext (device-keyed)
#:   or ``password plaintext``.
#:
#: Each of those four codecs keeps a codec-local emit table whose keys
#: mirror its entry here exactly; a guard test asserts the two agree, so an
#: accepted token can never reach a render with no emit form.
#: Structured-secret prefixes -> algorithm token.  These are secrets that
#: carry NO algorithm tag of their own: a bare crypt(3) string (the form
#: VyOS stores natively) or a vendor ciphertext blob.  Before this table
#: existed they matched none of the tagged shapes above and fell through to
#: the plaintext default, so a digest could be re-emitted as the password
#: itself under a target's cleartext marker.
#:
#: Longest-prefix-first ordering matters: ``$2y$`` must be tested before a
#: hypothetical ``$2`` entry.  crypt(3) ids follow crypt(5).
#:
#: ⚠️ ``$5$`` maps to ``sha256crypt``, deliberately NOT to ``sha256``.
#: ``sha256`` is the token ``aruba_aoss`` accepts, and it means a raw hex
#: digest its ``password manager`` command ingests verbatim — not a crypt
#: string.  Reusing that token would hand AOS-S a value it cannot consume
#: while passing the migratability gate: a new fail-open wearing the shape
#: of a fix.  Guarded by
#: ``tests/unit/migration/test_secret_fail_open.py``.
_STRUCTURED_PREFIXES: tuple[tuple[str, str], ...] = (
    ("$1$",  "md5crypt"),      # crypt(3) MD5
    ("$2a$", "bcrypt"),
    ("$2b$", "bcrypt"),
    ("$2x$", "bcrypt"),
    ("$2y$", "bcrypt"),        # OPNsense / FreeBSD / PHP
    ("$5$",  "sha256crypt"),   # NOT "sha256" — see the warning above
    ("$6$",  "sha512"),        # VyOS native; EOS + Junos can consume it
    ("$7$",  "scrypt"),
    ("$9$",  "junos_type9"),  # Juniper reversible; native ON Junos only
    ("$y$",  "yescrypt"),
    ("AQB",  "aoscx_encrypted"),  # ArubaOS-CX user-password ciphertext
)

#: Sentinel for a structured secret whose format is not in the table above.
#: It is deliberately absent from every entry of :data:`_TARGET_ACCEPTS`, so
#: :func:`is_migratable` refuses it — the *next* unseen secret format fails
#: closed rather than open.  :func:`is_migratable` also refuses it
#: explicitly, so adding it to an accept set cannot silently reopen the
#: hole.
_UNKNOWN = "unknown"

#: The tag the AOS-S parser puts on a password the switch printed as
#: ``encrypted-password <role> ...``: AES-256 under the switch's
#: ``encrypt-credentials`` key.  That key is HPE's default, which is
#: "common to all networking devices", or a pre-shared key set on the
#: switch, which "must be identical" on the destination and is "not
#: visible in any file transfers" (HPE Access Security Guide, AOS-S
#: 16.05, "Encrypting credentials in the configuration file").  So the
#: value is AOS-S's alone: AOS-S takes it, under a review line that
#: names the key, and no other platform does.
AOSS_ENCRYPTED = "aoss_encrypted"

#: Cisco type numbers whose secret no target can take, its own platform
#: included.  Type 6 is AES under the device's master key (``key
#: config-key password-encrypt``), which no config shows: the value is
#: salted to its source device, and only a device with the same master
#: key reads it.  Type 4 is the unsalted SHA-256 form Cisco withdrew;
#: no accept set lists it.  Each has a name of its own, so that the
#: review line says which form it was.  Neither is in any entry of
#: :data:`_TARGET_ACCEPTS`.
_CISCO_TYPES_NO_TARGET_TAKES: dict[str, str] = {
    "4": "cisco_type4",
    "6": "cisco_type6",
}

#: Tags that are a vendor ENVELOPE rather than an algorithm.  The Junos parser
#: stores every account secret as ``junos:<value>`` whatever the value is —
#: ``$1$`` MD5 crypt, ``$6$`` SHA-512 crypt, or a sanitisation placeholder —
#: so the tag says where the secret came from, not how to consume it.
_ENVELOPE_TAGS: frozenset[str] = frozenset({"junos"})

#: Tags that DO name a crypt(3) algorithm, but can be wrong.  The OPNsense
#: parser tags every password ``bcrypt:`` unconditionally, and real HA
#: fixtures carry a ``$6$`` SHA-512 crypt body behind that tag.
_CRYPT_FAMILY_TAGS: frozenset[str] = frozenset({
    "md5crypt", "bcrypt", "sha256crypt", "sha512", "scrypt", "yescrypt",
})

#: crypt(3) ids whose presence in the payload overrides an envelope or a
#: contradicting crypt-family tag.  ``$9$`` is deliberately absent: it is
#: Juniper's reversible form AND Cisco's type-9 scrypt, so the id alone
#: cannot decide.  ``AQB`` is vendor ciphertext, not crypt(3).
_CRYPT_ID_PREFIXES: tuple[tuple[str, str], ...] = tuple(
    (prefix, algorithm) for prefix, algorithm in _STRUCTURED_PREFIXES
    if prefix.startswith("$") and prefix != "$9$"
)


def _trust_payload_id(tag: str, payload: str) -> str:
    """Resolve the algorithm of a tagged secret.

    A tag is kept unless it is an envelope (:data:`_ENVELOPE_TAGS`) or a
    crypt-family name (:data:`_CRYPT_FAMILY_TAGS`), in which case the
    payload's own crypt(3) id wins.  Before this, ``junos:$6$...`` classified
    as the algorithm ``junos`` and ``bcrypt:$6$...`` as ``bcrypt``: every
    target refused the first, and the second was handed to OPNsense and every
    other bcrypt consumer as if it were bcrypt.  Both failed CLOSED, so this
    recovers credentials rather than closing a leak.  A payload with no
    recognisable id keeps its tag, so a sanitisation placeholder behind
    ``junos:`` is still refused everywhere but Junos.
    """
    if tag not in _ENVELOPE_TAGS and tag not in _CRYPT_FAMILY_TAGS:
        return tag
    for prefix, algorithm in _CRYPT_ID_PREFIXES:
        if payload.startswith(prefix):
            return algorithm
    if tag in _ENVELOPE_TAGS and payload.startswith("$9$"):
        return "junos_type9"
    return tag


_TARGET_ACCEPTS: dict[str, frozenset[str]] = {
    "aruba_aoss":        frozenset({"plaintext", "sha1", "sha256", AOSS_ENCRYPTED}),
    "arista_eos":        frozenset({"plaintext", "5", "md5crypt", "sha512"}),
    "cisco_iosxe_cli":   frozenset({"plaintext", "5", "7", "8", "9", "md5crypt"}),
    "fortigate_cli":     frozenset({"plaintext", "fortios"}),
    "juniper_junos":     frozenset({"junos_type1", "junos_type9", "sha512"}),
    "opnsense":          frozenset({"bcrypt", "sha512"}),
    "mikrotik_routeros": frozenset({"plaintext"}),
    "cisco_nxos":        frozenset({"plaintext", "5", "md5crypt", "sha256crypt"}),
    # Dell OS10 stores `username ... password <crypt>` with NO type digit.
    # The switch writes SHA-512 ($6$) itself, and the User Guide documents
    # MD-5 / SHA-256 / SHA-512 as accepted for backward compatibility with
    # releases up to 10.3.1E — hence the three crypt(3) families.  There is
    # no codec-local emit table to mirror (no type digit to dispatch on).
    "dell_os10":         frozenset({
        "plaintext", "md5crypt", "sha256crypt", "sha512",
    }),
    "cisco_iosxr":       frozenset({
        "plaintext", "5", "md5crypt", "7", "8", "9", "10", "sha512",
    }),
    "vyos":              frozenset({
        "plaintext", "5", "md5crypt", "sha256crypt", "10", "sha512",
    }),
    "aruba_aoscx":       frozenset({"plaintext", "aoscx_encrypted"}),
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def classify_hash(hashed: str) -> tuple[str, str]:
    """Classify a canonical ``hashed_password`` into (algorithm, payload).

    Mirrors the three input shapes Aruba's ``_split_aos_hash`` handles:

    * ``vendor:alg:payload`` — two-colon vendor-tagged form.  Returns
      ``(alg, payload)`` with the vendor tag dropped.
    * ``alg:payload`` — single-colon tagged form.  Returns ``(alg, payload)``.
    * ``<digit> <payload>`` — bare-digit Cisco form (``5 $1$..``,
      ``9 $9$..``).  Returns ``("<digit>", "<payload>")``.  Types 4
      and 6 return their name in :data:`_CISCO_TYPES_NO_TARGET_TAKES`;
      any other type number returns :data:`_UNKNOWN`.
    * A bare crypt(3) string or vendor ciphertext returns its
      algorithm (:data:`_STRUCTURED_PREFIXES`); any other ``$`` shape
      returns :data:`_UNKNOWN`.
    * Anything else (no separator, unknown shape) is treated as a
      literal plaintext password and returns ``("plaintext", hashed)``.
      The empty string returns ``("plaintext", "")``.

    Algorithm tokens are normalised to lower-case.  The payload is
    returned verbatim.
    """
    if not hashed:
        return "plaintext", ""

    # Vendor-tagged form: ``arista:sha512:<hash>`` / ``cisco:type9:<hash>``.
    # Two segments before the payload.
    if ":" in hashed:
        first, _, rest = hashed.partition(":")
        if rest and ":" in rest:
            alg, _, payload = rest.partition(":")
            return _trust_payload_id(alg.lower(), payload), payload
        # Single-colon form: ``alg:<value>``.  The tag may be an envelope
        # (``junos:``) or a wrong algorithm name (OPNsense's unconditional
        # ``bcrypt:``) — see :func:`_trust_payload_id`.
        return _trust_payload_id(first.lower(), rest), rest

    # Bare leading-digit Cisco form: ``5 $1$...`` / ``9 $9$...``.
    # ``10`` is IOS-XR's sha512crypt wrapper.  It is recognised here (rather
    # than left to fall through) because the whole string — type number and
    # all — was once treated as a plaintext password, which made the
    # literal ``10`` the credential on the target.
    head, sep, tail = hashed.partition(" ")
    if sep and head in {"5", "7", "8", "9", "10"}:
        # A type number says how the platform stored the value; the
        # crypt(3) id at the front of the payload says what the value IS,
        # and it is the id a target that takes the crypt as it stands
        # (no type number of its own: OS10, Junos, OPNsense) reads.  So a
        # payload with a crypt id is routed by that id, never by the
        # number (the #462 corollary: a tag defers to the payload).
        #
        # Type 5 is NOT always md5crypt.  IOS / IOS-XE / IOS-XR / EOS put a
        # ``$1$`` behind it, but NX-OS writes EVERY crypt(3) variant under
        # ``password 5`` — and its default is ``$5$`` (sha256crypt; 10 of 10
        # corpus records).  Tagging that "5" told EOS and IOS-XE it was
        # md5crypt, so ``secret 5 $5$...`` passed the gate and produced an
        # account nobody could log in to.
        #
        # ``5 $1$`` is md5crypt and ``10 $6$`` is sha512.  Left as the
        # bare numbers they were refused on OS10, whose accept set names
        # the crypt and no number, while OS10 takes the crypt as it
        # stands.  Every renderer that keyed on "5" or "10" maps the
        # family name to the same form (``secret 5`` on IOS-XE and EOS,
        # ``password 5`` on NX-OS, ``secret 10`` on IOS XR), so a
        # target that took the number takes the name.  An md5crypt that
        # is carried is said to be weak (:func:`weak_hash_warnings`).
        # A number with any other payload keeps its number: a ``5``
        # that holds no ``$1$`` is not known to be md5crypt.
        if head == "5" and tail.startswith("$1$"):
            return "md5crypt", tail
        if head == "5" and tail.startswith("$5$"):
            return "sha256crypt", tail
        if head == "5" and tail.startswith("$6$"):
            return "sha512", tail
        if head == "10" and tail.startswith("$6$"):
            return "sha512", tail
        return head, tail
    if sep and head in _CISCO_TYPES_NO_TARGET_TAKES:
        return _CISCO_TYPES_NO_TARGET_TAKES[head], tail
    # Any other type number.  The Cisco parsers keep the number in front
    # of the value, and a type nobody modelled used to fall through to
    # the plaintext default below: ``6 <ciphertext>`` was written as the
    # password.  Fail CLOSED.  The cost is a typed password from another
    # platform that begins with digits and a space, which is refused too.
    if sep and head.isascii() and head.isdigit():
        return _UNKNOWN, hashed

    # Structured secret carrying no algorithm tag of its own: a bare crypt
    # string or a vendor ciphertext blob.
    for prefix, algorithm in _STRUCTURED_PREFIXES:
        if hashed.startswith(prefix):
            return algorithm, hashed

    # Unrecognised but structurally a secret: anything in ``$id$`` shape we
    # do not model.  Fail CLOSED — see :data:`_UNKNOWN`.
    if hashed.startswith("$"):
        return _UNKNOWN, hashed

    # Genuinely untagged and unstructured — a password a human typed.
    # The corpus has some (IOS-XE ``password 0``, OS10 template
    # placeholders).  Refusing everything unrecognised would catch those
    # too, which is why the rule keys on structured-secret SHAPE rather than
    # on "did I recognise it".  A parser that KNOWS a value is not typed
    # says so with a tag: the 5-character word this comment once cited
    # was an AOS-CX ``password ciphertext`` its publisher had replaced.
    return "plaintext", hashed


def is_migratable(hashed: str, target_vendor: str) -> bool:
    """Return True if ``hashed`` can be re-emitted on ``target_vendor``.

    The algorithm token extracted by :func:`classify_hash` must appear
    in the target's accepted set, ``plaintext`` included: a typed
    password is not migratable to a target whose config holds only a
    hash (Junos, OPNsense).  An empty secret is migratable everywhere
    (there is nothing to write).  Unknown vendors are conservatively
    treated as accepting only plaintext.

    A secret whose format is structured but unmodelled (:data:`_UNKNOWN`)
    is refused outright, ahead of the accept-set lookup.  The lookup
    alone would already refuse it — no target lists the sentinel — but
    stating the rule here means a later edit that adds the sentinel to an
    accept set cannot silently reopen the fail-open this guards.  The
    caller is expected to emit a review comment and skip the password
    line; never to fall back to plaintext, which is what made a digest
    the credential in the first place.
    """
    algorithm, payload = classify_hash(hashed)
    if algorithm == _UNKNOWN:
        return False
    if algorithm == "plaintext" and not payload:
        return True
    accepted = _TARGET_ACCEPTS.get(target_vendor, frozenset({"plaintext"}))
    return algorithm in accepted


def format_review_comment(
    user_name: str,
    algorithm: str,
    comment_syntax: str = "hash",
    target_label: str = "this target",
) -> str:
    """Build a one-line review comment naming an unmigratable hash.

    The body names the account in no target's own syntax::

        user "<name>" -- review: <alg> hash from source vendor cannot
        be re-used on <target_label>; the account is left out: add it
        on the device and set its password there

    (It began with AOS-S's ``password manager user-name`` on every
    target, whatever the account's role.  AOS-S writes its own lines:
    :mod:`netcanon.migration.codecs.aruba_aoss.accounts`.)

    It ended "reset this user password manually", which said the
    account was on the target.  It is not: the comment stands IN
    PLACE of the account, so the line says what the job's warning
    says (:func:`unmigratable_hash_warnings`).

    ``comment_syntax`` selects the comment delimiter:

    ============  ==========================================
    Value         Vendors
    ============  ==========================================
    ``hash``      MikroTik, fortigate, Junos
    ``semicolon`` Aruba AOS-S
    ``slash``     C-style block (rarely used)
    ``xml``       OPNsense XML config
    ``exclamation`` Cisco IOS / IOS-XE, Arista EOS
    ============  ==========================================

    ``target_label`` lets each codec inject a vendor-specific label
    ("Cisco IOS-XE", "Junos", "Arista EOS", "FortiOS", "RouterOS")
    so operator-readable comments name the actual target rather
    than the generic "this target" default.  Aruba builds its own
    comment line locally with "AOS-S" wording — this parameter
    matches that pattern for codecs that consume the helper.

    XML safety: the XML 1.0 spec forbids the literal ``--`` substring
    inside a comment body (``<!-- ... -->``); the parser treats it as
    premature termination of the comment.  When ``comment_syntax`` is
    ``"xml"`` the body separator collapses from ``--`` to a single
    ``-`` so the output is embeddable directly into XML without
    post-processing.  All other comment syntaxes keep the ``--``
    separator byte-for-byte (Aruba / FortiGate / Junos rely on it).

    The comment is built by :func:`netcanon.migration._comments.comment`:
    a user name that holds what ends the comment (``*/``, ``--``) is
    broken where it stands, so that what follows it is not configuration.
    """
    # XML 1.0 disallows ``--`` inside comment bodies — collapse to a
    # single hyphen for the xml variant only.  Other syntaxes keep the
    # original ``-- review:`` separator byte-identical (existing Aruba
    # / FortiGate / Junos output stays unchanged).
    separator = "-" if comment_syntax == "xml" else "--"
    if algorithm == "plaintext":
        # A typed password is not a hash, and saying "plaintext hash"
        # would send the operator looking for one.  Never the value.
        body = (
            f'user "{user_name}" {separator} review: '
            f"the source holds this password as typed, and {target_label} "
            f"takes a password into its config only as a hash; the account "
            f"is left out: add it on the device and set its password there"
        )
        return comment(body, comment_syntax)
    body = (
        f'user "{user_name}" {separator} review: '
        f"{algorithm} hash from source vendor cannot be re-used on "
        f"{target_label}; the account is left out: add it on the "
        f"device and set its password there"
    )
    return comment(body, comment_syntax)


def holds_no_secret(hashed: str) -> bool:
    """Return True if ``hashed`` holds no password at all.

    Empty, or a tag with nothing after it (``sha1:``, ``5 ``): the
    payload :func:`classify_hash` finds is empty.  Every renderer of
    local users asks this first, and writes
    :func:`format_empty_hash_comment` in place of such an account,
    whatever the target and the source -- the same platform included,
    since the tree does not say whether the source MEANT an account
    with no password or only printed none.
    """
    return not classify_hash(hashed)[1]


def format_empty_hash_comment(
    user_name: str,
    comment_syntax: str = "hash",
    target_label: str = "this target",
) -> str:
    """The review line written in place of an account with no password::

        user "<name>" -- review: no password for this account was read
        from the source, and an account written for <target_label>
        without one could log in with none; it is left out: add it on
        the device with a password, or as an account for remote (RADIUS
        or TACACS+) login

    ``comment_syntax`` and the XML separator are as for
    :func:`format_review_comment`.  "Could": what an account with no
    password may do is the target's (on IOS-XE it logs in with none,
    on EOS from the console, on RouterOS with an empty password).
    """
    separator = "-" if comment_syntax == "xml" else "--"
    body = (
        f'user "{user_name}" {separator} review: no password for this '
        f"account was read from the source, and an account written "
        f"for {target_label} without one could log in with none; it is "
        f"left out: add it on the device with a password, or as an "
        f"account for remote (RADIUS or TACACS+) login"
    )
    return comment(body, comment_syntax)


def empty_hash_warnings(users, target_label: str) -> list[str]:
    """The job's warning for each of ``users`` that holds no password.

    One sentence a user, naming it (never a secret: it has none), for
    the account :func:`format_empty_hash_comment` stands in for.
    """
    return [
        f'Local user "{user.name}" is not written for {target_label}: '
        f"no password for it was read from the source, and an "
        f"account written without one could log in with none.  It is "
        f"a review comment; add it on the device with a password."
        for user in users
        if holds_no_secret(user.hashed_password)
    ]


def unmigratable_hash_warnings(
    users, target_label: str, takes: Callable[[str], bool],
) -> list[str]:
    """The job's warning for each of ``users`` whose password the target
    does not take: the account :func:`format_review_comment` stands in
    for.

    Args:
        users: The tree's ``local_users``.
        target_label: The target's name in the sentence ("Junos").
        takes: Whether the target takes a password as the tree holds
            it -- the question its renderer asks
            (:meth:`~netcanon.migration.codecs.base.CodecBase.takes_password`).

    Returns:
        One sentence an account, naming it and the form of its
        password, never a secret of it.  An account that holds no
        password is :func:`empty_hash_warnings`'s, not this one's.
    """
    said: list[str] = []
    for user in users:
        hashed = user.hashed_password
        if holds_no_secret(hashed) or takes(hashed):
            continue
        algorithm = classify_hash(hashed)[0]
        if algorithm == "plaintext":
            why = (
                f"the source holds its password as typed, and "
                f"{target_label} takes a password into its config only as "
                f"a hash"
            )
        else:
            why = (
                f"its password is a hash ({algorithm}) from the source "
                f"vendor, which {target_label} cannot re-use"
            )
        said.append(
            f'Local user "{user.name}" is not written for {target_label}: '
            f"{why}.  It is a review comment; add it on the device and set "
            f"its password there."
        )
    return said


#: An MD5 crypt string as an output holds it: ``$1$`` and what follows up
#: to the first character that ends a value in some target's grammar
#: (white space, a quote, an XML tag).  A crypt payload is drawn from
#: ``[./0-9A-Za-z$]``, none of which ends it.  One literal and one run
#: that cannot fail: read once, in time linear in the output.
_MD5_CRYPT_IN_OUTPUT = re.compile(r"\$1\$[^\s\"'<>]*")


def weak_hash_warnings(users, rendered: str, target_label: str) -> list[str]:
    """The job's warning for each of ``users`` whose password the
    rendered output carries as an MD5 crypt (``$1$``): a weak hash,
    which the operator should replace on the device.

    Read from the OUTPUT, not from the tree: an account is carried
    where its password is in the text, and a renderer leaves an
    account out for reasons of its own (a name it cannot write as one
    word, a role below an administrator, a password it does not take),
    each said where it is made.  A warning built from the tree alone
    would say of such an account that it was carried.  Whatever tag
    the tree holds the password under (``5 $1$``, ``md5crypt:``,
    ``junos:``, a bare crypt string) the payload is the same.

    Two accounts can hold one password (a hash copied from one to the
    other, or a sanitised placeholder), and the text cannot say which
    of them a line is: each is named alone only where the output
    carries the password at least as often as accounts hold it, and
    otherwise one sentence names them all and says how often it is
    carried.  A password is found where the output holds it whole,
    ended by a character that ends a value (:data:`_MD5_CRYPT_IN_OUTPUT`);
    one written with another character after it is not found, and is
    not said.

    Args:
        users: The tree's ``local_users``; an account whose login a
            remote server checks is passed over, as everywhere else.
        rendered: The target's rendered output.
        target_label: The target's name in the sentence ("Dell OS10").

    Returns:
        One sentence an account, or one for the accounts that share a
        password, naming them and never the password.
    """
    holders: dict[str, list[str]] = {}
    for user in users:
        if getattr(user, "remote_login", None) is not None:
            continue
        if holds_no_secret(user.hashed_password):
            continue
        payload = classify_hash(user.hashed_password)[1]
        if payload.startswith("$1$"):
            holders.setdefault(payload, []).append(user.name)
    if not holders:
        return []
    carried = Counter(_MD5_CRYPT_IN_OUTPUT.findall(rendered or ""))
    said: list[str] = []
    for payload, names in holders.items():
        times = carried.get(payload, 0)
        if not times:
            continue
        if times >= len(names):
            said += [
                f'Local user "{name}" is written for {target_label} with an '
                f"MD5 crypt password (md5crypt), a weak hash: set a new "
                f"password for it on the device."
                for name in names
            ]
            continue
        listed = ", ".join(f'"{name}"' for name in names)
        said.append(
            f"Local users {listed} hold one MD5 crypt password (md5crypt), "
            f"a weak hash, and the output for {target_label} carries it "
            f"{times} time(s): set a new password on the device for each "
            f"of them that is written."
        )
    return said
