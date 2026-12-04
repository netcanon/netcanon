"""Cross-codec SNMPv3 USM key portability policy.

Sibling of :mod:`netcanon.migration._user_secrets`, for the other credential
surface.  A USM key is not a password: the agent derives it from a passphrase
and **localises it against its own engine ID**, so a localised key is
meaningful only on the device that produced it.  A *passphrase* ports fine —
every target whose CLI takes one re-derives the key on commit.

``CanonicalSNMPv3User.auth_passphrase`` / ``priv_passphrase`` carry both
shapes in one string field, so the kind has to be inferred.  It is inferred
from the SOURCE CODEC'S GRAMMAR, never from the value's shape: a sanitised
fixture makes a localised digest look like a word, and "it looks like a
passphrase" is the fail-open that #460 closed on the other credential surface.

============  =========================================================
kind          where it comes from
============  =========================================================
``plaintext`` A passphrase the operator typed.  ``arista_eos``,
              ``cisco_iosxe_cli``, ``aruba_aoss`` and
              ``mikrotik_routeros`` parse only this form — EOS's
              pre-hashed ``localized <engineID>`` form is
              parse-and-ignore per its own parser comment, and RouterOS
              uses ``authentication-password=``.
``localised`` A key the SOURCE agent already processed for itself and
              cannot hand on: NX-OS ``localizedkey`` and VyOS
              ``encrypted-password`` are localised against that agent's
              engine ID, and Junos ``authentication-key`` is the value
              Junos stored for a key of its own.
``ciphertext`` A blob encrypted under the source device's key: AOS-CX
              ``auth-pass ciphertext``.
``encrypted`` FortiGate's ``ENC `` blob — the one kind that marks
              itself, because FortiOS keeps the marker in the value.
============  =========================================================

Three grammars mark the kind ON THE LINE, and those markers are now CAPTURED
per value rather than inferred per codec: NX-OS ``localizedkey`` /
``localizedV2key``, AOS-CX ``ciphertext`` vs ``plaintext``, and Junos
``authentication-key`` vs ``authentication-password``.  Each parser records
what it read into ``CanonicalSNMPv3User.auth_kind`` / ``priv_kind``, and
:func:`classify_usm_key` prefers that over
:data:`_SOURCE_DEFAULT_KIND`.  The table above therefore describes the
DEFAULT for a line that carried no marker.

⚠️ This is still kind-from-grammar, at finer resolution -- it is NOT a licence
to read the value.  Three committed NX-OS captures carry ``localizedkey`` over
a value sanitisation turned word-like: the marker survived, the shape did not.

Recording the marker fixed two failures at once.  Cross-vendor, a genuine
passphrase from any of the three was refused rather than migrated.  And
SAME-VENDOR, NX-OS re-emitted a passphrase line WITH ``localizedkey``
appended, telling the Nexus a passphrase was already localised against its own
engine ID -- corruption on the one path that is supposed to be lossless, and
invisible to the round-trip guard because parse -> render -> parse stayed
stable while the rendered TEXT was wrong.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ._said import review_line

PLAINTEXT = "plaintext"
LOCALISED = "localised"
CIPHERTEXT = "ciphertext"
ENCRYPTED = "encrypted"

#: What a value from this source IS, per that codec's parse grammar.
_SOURCE_DEFAULT_KIND: dict[str, str] = {
    "arista_eos": PLAINTEXT,
    "cisco_iosxe_cli": PLAINTEXT,
    "cisco_iosxe": PLAINTEXT,
    "aruba_aoss": PLAINTEXT,
    "mikrotik_routeros": PLAINTEXT,
    # Dell OS10 marks the kind ON THE LINE with a trailing `localized`
    # keyword (10.5.2 User Guide L9085), so the parser stamps auth_kind /
    # priv_kind per value and this entry is only the default for an
    # UNMARKED line — which on OS10 is a passphrase the switch localises
    # itself on commit.  Omitting it would fail closed to `localised` and
    # make every Dell USM key unmigratable.
    "dell_os10": PLAINTEXT,
    "cisco_nxos": LOCALISED,
    "juniper_junos": LOCALISED,
    "vyos": LOCALISED,
    "aruba_aoscx": CIPHERTEXT,
    "fortigate_cli": ENCRYPTED,
    "fortigate": ENCRYPTED,
}

#: Kinds each target can consume from a FOREIGN source.  A same-vendor
#: re-render always re-emits its own value verbatim and does not consult this.
#:
#: Every entry is ``{PLAINTEXT}``, and that is the point: no target can use
#: another agent's localised key.  ``vyos`` was once empty, on its matrix's
#: word that "plaintext keys are never accepted" (#463); but VyOS takes a
#: passphrase as ``plaintext-password`` and derives the key from it and its
#: own engine ID on commit (VyOS documentation, ``service snmp``; vyos-1x
#: ``service_snmp.py``), so a passphrase from any source has a portable
#: form there.  ``opnsense`` and ``cisco_iosxr`` render no USM users at all
#: and are absent.
_TARGET_USM_ACCEPTS: dict[str, frozenset[str]] = {
    "arista_eos": frozenset({PLAINTEXT}),
    "aruba_aoss": frozenset({PLAINTEXT}),
    "aruba_aoscx": frozenset({PLAINTEXT}),
    "cisco_iosxe_cli": frozenset({PLAINTEXT}),
    "cisco_nxos": frozenset({PLAINTEXT}),
    # Dell states a localised key is generated from the switch's OWN engine
    # ID and cannot be copied between switches (10.5.2 User Guide L8942),
    # so OS10 accepts only a portable passphrase from a foreign source.
    "dell_os10": frozenset({PLAINTEXT}),
    "fortigate_cli": frozenset({PLAINTEXT}),
    "juniper_junos": frozenset({PLAINTEXT}),
    "mikrotik_routeros": frozenset({PLAINTEXT}),
    "vyos": frozenset({PLAINTEXT}),
}


#: Kinds this policy models.  A *kind* arriving from anywhere else is not
#: trusted: it fails closed to ``localised`` exactly as an unknown SOURCE
#: does, so a codec that later records a kind this module does not know
#: cannot smuggle a device-bound key past the gate.
_KNOWN_KINDS: frozenset[str] = frozenset(
    {PLAINTEXT, LOCALISED, CIPHERTEXT, ENCRYPTED},
)


def classify_usm_key(value: str, source_vendor: str, kind: str = "") -> str:
    """Return the kind of a canonical USM key.

    *kind* is the per-value provenance recorded by the parser
    (:attr:`CanonicalSNMPv3User.auth_kind` / ``priv_kind``) for the three
    grammars that mark the kind ON THE LINE.  It wins over the per-codec
    default, because it is the more precise reading of the SAME evidence --
    the source grammar -- not a different kind of evidence.  ``""`` means the
    source line carried no marker, and the codec default applies.

    An unknown source vendor classifies ``localised`` — the unportable kind —
    so a codec added later fails closed until it declares itself in
    :data:`_SOURCE_DEFAULT_KIND`.  An unrecognised *kind* fails closed the
    same way.

    The ``ENC `` test stays ahead of *kind*: FortiOS keeps that marker inside
    the value, and ``encrypted`` is unportable, so honouring it first can only
    ever refuse more.
    """
    if not value:
        return PLAINTEXT
    if value.upper().startswith("ENC "):
        return ENCRYPTED
    if kind:
        return kind if kind in _KNOWN_KINDS else LOCALISED
    return _SOURCE_DEFAULT_KIND.get(source_vendor, LOCALISED)


#: Parsers that stamp a FAMILY name rather than the codec name.  A
#: ``fortigate_cli`` capture is stamped ``fortigate``; an IOS-XE CLI capture is
#: stamped ``cisco_iosxe``.  Both must count as same-vendor against the codec
#: that produced them, or re-rendering a device's OWN config refuses its OWN
#: key.  FortiGate showed this: its values classify ``encrypted``, which no
#: target accepts from a foreign source, so the family stamp is the only thing
#: marking them as native.
_VENDOR_ALIASES: dict[str, frozenset[str]] = {
    "fortigate_cli": frozenset({"fortigate", "fortigate_cli"}),
    "cisco_iosxe_cli": frozenset({"cisco_iosxe", "cisco_iosxe_cli"}),
}


def _same_vendor(source_vendor: str, target_vendor: str) -> bool:
    """True when *source_vendor* names the same platform as *target_vendor*,
    allowing for the family-name stamps in :data:`_VENDOR_ALIASES`.

    ⚠️ **`source_vendor` records which PARSER RAN, not what the config is.**
    It is stamped unconditionally by whichever codec parsed the text
    (`<vendor>/parse.py`), and nothing validates that the choice was right.
    The `source` field on a plan request is caller-supplied with no
    validator, and both migrate-page dropdowns default to the same vendor —
    so an operator can hand a Dell FTOS file to `cisco_iosxe_cli` and this
    function will then answer True for a platform the data never came from,
    opening the same-vendor pass on a credential that platform cannot use.

    This was investigated in depth (2026-09-23) and **deliberately left as a
    property rather than gated**, because every candidate gate was measured
    to be worse than the problem:

    * Across 1236 successful wrong-codec parses over both corpora, the free
      pass changes the verdict on exactly **one** record — and that record is
      the NX-OS parser reading an NX-OS line in its own grammar and writing
      it back unchanged, on values that are literally `dummypassword`.
    * Requiring the chosen codec to self-attest (re-probe the text) is
      circular — it asks the heuristic that already erred for a second
      opinion — and measurably inverts: on a Dell OS10 capture
      `cisco_iosxe_cli` attests while `dell_os10` fails to attest itself.
    * Removing the pass outright would refuse **16 of 17 SNMPv3 users and
      1 of 1 RADIUS secrets across 15 committed fixtures** on legitimate
      same-vendor round-trips — the false-positive blast #460 warns against.

    The honest disposition is therefore this docstring plus operator-facing
    detection honesty, NOT a gate. If a future grammar pairs a Cisco-shaped
    `snmp-server user … v3 …` line with a device-bound key, the response
    surface is live and this decision should be revisited — absence over two
    corpora is not proof. Workings:
    `docs/reviews/2026-09-23-provenance-sanitiser/`.
    """
    if not source_vendor:
        return False
    if source_vendor == target_vendor:
        return True
    return source_vendor in _VENDOR_ALIASES.get(target_vendor, frozenset())


def usm_is_migratable(
    value: str,
    source_vendor: str,
    target_vendor: str,
    kind: str = "",
) -> bool:
    """True if *target_vendor* can actually use this key.

    A same-vendor re-render always can: the key is going back to the kind of
    device that made it.  Cross-vendor, only a passphrase survives — a
    localised key belongs to one engine ID and a ciphertext blob to one device
    key.
    """
    # Same-vendor FIRST: a device re-rendering its own config keeps its own
    # users, including one whose `/export` omitted the secret.  The
    # empty-value rule below is about cross-vendor portability ("nothing to
    # migrate"), and must not refuse a record the operator still has on the
    # box (a RouterOS `security=private` user exported without its password).
    if _same_vendor(source_vendor, target_vendor):
        return True
    if not value:
        return False
    return classify_usm_key(value, source_vendor, kind) in _TARGET_USM_ACCEPTS.get(
        target_vendor, frozenset(),
    )


def user_usm_is_migratable(user, source_vendor: str, target_vendor: str) -> bool:
    """True when EVERY key this user actually carries can reach the target.

    ``auth_passphrase`` and ``priv_passphrase`` are separate leaves with
    separate provenance, and they CAN disagree: Junos writes them on two
    independent ``set`` lines, and AOS-CX marks each token on its own.  The
    render paths used to collapse them to ``auth_passphrase or
    priv_passphrase`` and judge the user on that one value, which would leak a
    device-bound PRIVACY key whenever the auth key happened to be portable.

    A user carrying no key at all is decided by vendor alone -- same-vendor
    keeps the record (a ``/export`` that omitted the secret is still that
    device's own user), cross-vendor has nothing to migrate.
    """
    populated = [
        (value, kind)
        for value, kind in (
            (user.auth_passphrase, user.auth_kind),
            (user.priv_passphrase, user.priv_kind),
        )
        if value
    ]
    if not populated:
        return _same_vendor(source_vendor, target_vendor)
    return all(
        usm_is_migratable(value, source_vendor, target_vendor, kind)
        for value, kind in populated
    )


def user_usm_kind(user, source_vendor: str) -> str:
    """The kind to NAME when refusing *user* -- its least portable key.

    Reporting the auth key's kind while refusing on the privacy key's would
    put a misleading word in the operator's review comment.
    """
    for value, kind in (
        (user.auth_passphrase, user.auth_kind),
        (user.priv_passphrase, user.priv_kind),
    ):
        if value:
            resolved = classify_usm_key(value, source_vendor, kind)
            if resolved != PLAINTEXT:
                return resolved
    return PLAINTEXT


def usm_warning(user, source_vendor: str, target_label: str) -> str:
    """The job's warning for an SNMPv3 user the target leaves out under
    a review line, because a key of it cannot be carried there.

    It names the user and the kind of its least portable key
    (:func:`user_usm_kind`), never a key.  A user that carries no key at
    all is said to: across vendors there is nothing to carry.

    Args:
        user: The :class:`CanonicalSNMPv3User` left out.
        source_vendor: The tree's ``source_vendor``.
        target_label: The target's name in the sentence ("Junos").
    """
    if not (user.auth_passphrase or user.priv_passphrase):
        why = "no USM key of it was read from the source"
    else:
        kind = user_usm_kind(user, source_vendor)
        if kind == PLAINTEXT:
            why = (
                f"its USM key is a passphrase, which is not written for "
                f"{target_label} from another vendor's config"
            )
        else:
            why = (
                f"its USM key is {kind}, bound to the source device, and "
                f"{target_label} cannot use it"
            )
    return (
        f'SNMPv3 user "{user.name}" is not written for {target_label}: '
        f"{why}.  It is a review comment; create the user on the device "
        f"and key it there."
    )


def unstated_cipher(user, source_vendor: str, target_vendor: str) -> str:
    """The review line for an SNMPv3 *user* whose privacy key names no
    cipher, or ``""``.

    A parser leaves ``priv_protocol`` empty beside a privacy key where
    the source's text names no cipher and what its device takes for one
    is not established from the text.  NX-OS's bare ``priv <key>`` is
    such a line: its default moved from DES to AES-128 ("New users
    (Release 10.1(1) and later) are default configured with AES-128
    protocol", Cisco, Nexus 9000 System Management Configuration Guide;
    the Nexus 7000 8.x guide names no release for the same change), and
    a printout need not say which release wrote it.

    Onto another platform such a user was written with no privacy at
    all -- the key dropped, the user's traffic sent in the clear -- or,
    on Dell OS10, with AES, in jobs that said ``completed``.  Neither is
    the user the source holds, so the line takes its place (it is said:
    :func:`netcanon.migration._said.review_line`).  Between two configs
    of one platform the user is written as it stands.

    Args:
        user: The :class:`CanonicalSNMPv3User`.
        source_vendor: ``tree.source_vendor``.
        target_vendor: The rendering codec's name.

    Returns:
        The line, without the target's comment marker; ``""`` where the
        user names its cipher, has no privacy key, or the job is between
        two configs of one platform.
    """
    if (
        not user.priv_passphrase or user.priv_protocol
        or _same_vendor(source_vendor, target_vendor)
    ):
        return ""
    return review_line(f"snmpv3 user {user.name}", (
        "the source gives this user a privacy key with no privacy "
        "protocol, and which cipher the source device uses with it is not "
        "established; written with another cipher, or with none, the user "
        "would not match its manager; re-create this user on the target"
    ))


def protocols_lacked(user, auth: Mapping[str, str], priv: Mapping[str, str]) -> list[str]:
    """Each protocol of an SNMPv3 *user* a target has no value for, as a
    review line names it (``sha224 authentication``, ``3des encryption``).

    A renderer writes such a user as a review line, never as a record
    with another protocol in its place: a key derived with another hash
    matches no manager, and a user encrypted with another cipher -- a
    weaker one, where ``3des`` was written ``des`` -- is not the user the
    source holds.

    Args:
        user: The :class:`CanonicalSNMPv3User`.
        auth: Each canonical authentication protocol the target has,
            with the word it writes for it.
        priv: The same for the privacy protocols.

    Returns:
        A phrase for each protocol of *user* that is not in its table;
        empty where the target has both.  AES-256 with Cisco's key
        extension (``aes256c``) is looked up, and named, as AES-256:
        which extension a target writes is :func:`aes_key_fit`'s.
    """
    lacked = []
    if user.auth_protocol and user.auth_protocol.lower() not in auth:
        lacked.append(f"{user.auth_protocol} authentication")
    cipher = aes_cipher(user.priv_protocol)
    if cipher and cipher not in priv:
        lacked.append(f"{cipher} encryption")
    return lacked


# ---------------------------------------------------------------------------
# AES-192 / AES-256: how a key too short for the cipher is extended
# ---------------------------------------------------------------------------
#
# A localised key is as long as the authentication hash makes it: 16 bytes
# from MD5, 20 from SHA-1, 28 from SHA-224.  AES-192 needs 24 bytes and
# AES-256 32, and RFC 3826 defines AES-128 only, so there are two ways of
# extending such a key, and an agent and its manager have to use the same:
#
# * the AES draft's (draft-blumenthal-aes-usm-04): the key is followed by
#   the hash of itself, again until it is long enough -- net-snmp's
#   ``AES-192`` / ``AES-256``;
# * Cisco's, after the 3DES draft (draft-reeder-snmpv3-usm-3desede): the
#   key is taken for a passphrase, localised again, and appended --
#   net-snmp's ``AES-192-C`` / ``AES-256-C``, whose OIDs are in
#   CISCO-SNMP-USM-OIDS-MIB.
#
# Both extend a key only where it is too short (net-snmp,
# ``snmplib/keytools.c``, ``netsnmp_extend_kul``), so a user whose hash
# gives the cipher enough -- SHA-256 or longer for AES-256 -- is the same
# user on every platform.  The extension is a property of the device, not
# of the key or the passphrase: the device derives it from either, so a
# passphrase carried across vendors is still the wrong user where the two
# extend it differently.

#: Cisco's extension: Cisco's page for the feature defines AES-192 and
#: AES-256 by CISCO-SNMP-USM-OIDS-MIB, not by the AES draft ("AES and 3-DES
#: Encryption Support for SNMP Version 3"); Fortinet's ``aes256cisco`` is
#: "compatible with CISCO" and its ``aes256`` is not.
CISCO_EXTENSION = "Cisco's method"
#: The AES draft's extension.
DRAFT_EXTENSION = "the AES draft's method"
#: An extension established to differ from Cisco's and no more: FortiOS's
#: ``aes256``, which Fortinet sets beside the one compatible with Cisco.
NOT_CISCO_EXTENSION = "a method other than Cisco's"

#: How each platform's own AES-192 / AES-256 keyword extends a key, where
#: a vendor's own page or tool says it.  A platform that is not here is
#: one no page found says it of: NX-OS, Junos, AOS-CX and RouterOS.
#:
#: * IOS-XE -- Cisco, "AES and 3-DES Encryption Support for SNMP
#:   Version 3": AES-192 and AES-256 are "as per CISCO-SNMP-USM-OIDS-MIB".
#: * EOS -- Arista's AVD (``pyavd/j2filters/snmp_hash.py``), which makes
#:   the localised keys an EOS config holds, appends the hash of the key
#:   to itself: the AES draft's method.  An inference from Arista's tool,
#:   not a sentence of the EOS manual.
#: * FortiOS -- Fortinet, CLI reference, ``config system snmp user``:
#:   ``aes256cisco`` is the AES-256 "compatible with CISCO", so ``aes256``
#:   is not; which method it is, Fortinet does not say.
_PLATFORM_EXTENSION: dict[str, str] = {
    "cisco_iosxe": CISCO_EXTENSION,
    "cisco_iosxe_cli": CISCO_EXTENSION,
    "arista_eos": DRAFT_EXTENSION,
    "fortigate": NOT_CISCO_EXTENSION,
    "fortigate_cli": NOT_CISCO_EXTENSION,
}

#: The AES ciphers whose key a hash can be too short for, with the bytes
#: each needs.  ``aes256c`` is AES-256 with Cisco's extension, named apart
#: where a platform has a keyword of its own for it (FortiOS
#: ``aes256cisco``); it is the same cipher.
_AES_KEY_BYTES: dict[str, int] = {"aes192": 24, "aes256": 32, "aes256c": 32}
_CIPHER_OF: dict[str, str] = {"aes256c": "aes256"}

#: The bytes of a localised key, by the authentication protocol that made
#: it (the length of the hash), and the name a line gives the hash.
_HASH_BYTES: dict[str, tuple[int, str]] = {
    "md5": (16, "MD5"), "sha": (20, "SHA-1"), "sha1": (20, "SHA-1"),
    "sha224": (28, "SHA-224"), "sha256": (32, "SHA-256"),
    "sha384": (48, "SHA-384"), "sha512": (64, "SHA-512"),
}

#: The keywords a target has for one AES cipher, each with the extension
#: it makes a key with, the first the one written where neither is known
#: to fit.  A target not here has one keyword, of its platform's method.
_TARGET_FORMS: dict[str, dict[str, tuple[tuple[str, str], ...]]] = {
    "fortigate_cli": {
        "aes256": (
            (NOT_CISCO_EXTENSION, "aes256"), (CISCO_EXTENSION, "aes256c"),
        ),
    },
}


def aes_cipher(protocol: str) -> str:
    """The cipher of a canonical privacy *protocol*, lower-cased:
    ``aes256`` for ``aes256c``, the protocol itself otherwise."""
    protocol = (protocol or "").lower()
    return _CIPHER_OF.get(protocol, protocol)


@dataclass(frozen=True)
class AesKeyFit:
    """How a target writes an SNMPv3 user's AES-192 or AES-256 privacy.

    Attributes:
        protocol: The canonical privacy protocol whose keyword the target
            writes (``aes256c`` only on a target that has a keyword for
            Cisco's method).
        refused: The review line written in place of the user (with no
            comment marker), already said as a warning of the job, or
            ``""``: the two platforms are established to extend the key
            differently, and the target has no keyword for the source's
            method.
        doubted: The line written beside the user that asks for a check
            on the device (with no comment marker; a doubt, which no
            warning restates), or ``""``: the user is written, and that
            the two extend the key alike is not established.
    """

    protocol: str
    refused: str = ""
    doubted: str = ""


def _agree(source: str | None, target: str | None) -> bool | None:
    """Whether two methods of extending a key are the same: ``None``
    where that is not established."""
    if source is None or target is None:
        return None
    if source == target and source != NOT_CISCO_EXTENSION:
        return True
    if CISCO_EXTENSION in (source, target) and source != target:
        return False
    return None


def aes_key_fit(user, source_vendor: str, target_vendor: str, target_label: str) -> AesKeyFit:
    """How *target_vendor* writes the privacy of SNMPv3 *user*.

    A user of no AES-192 or AES-256, a same-platform job and a user whose
    hash gives the cipher a key long enough are written as they stand.
    Otherwise the target writes the keyword that extends the key with
    the source's method; a review line stands in place of the user where
    every keyword it has is established to extend it otherwise; and
    where that is not established either way, the user is written and a
    line asks for a check on the device.

    The refusal is said as a warning of the job when the fit is made
    (:func:`netcanon.migration._said.review_line`), so a renderer asks
    once for each user it writes, and writes ``fit.refused`` or
    ``fit.doubted`` after its own comment marker.

    Args:
        user: The :class:`CanonicalSNMPv3User`.
        source_vendor: The tree's ``source_vendor``.
        target_vendor: The target codec's registered name.
        target_label: The target as a line names it (``Cisco IOS-XE``).

    Returns:
        The :class:`AesKeyFit`.
    """
    protocol = (user.priv_protocol or "").lower()
    if protocol not in _AES_KEY_BYTES or _same_vendor(source_vendor, target_vendor):
        return AesKeyFit(protocol)
    cipher = aes_cipher(protocol)
    hash_bytes, hash_name = _HASH_BYTES.get(
        (user.auth_protocol or "").lower(), (0, "its authentication hash"),
    )
    if hash_bytes >= _AES_KEY_BYTES[protocol]:
        return AesKeyFit(cipher)
    source = (
        CISCO_EXTENSION if protocol != cipher
        else _PLATFORM_EXTENSION.get(source_vendor)
    )
    forms = _TARGET_FORMS.get(target_vendor, {}).get(cipher) or (
        (_PLATFORM_EXTENSION.get(target_vendor), cipher),
    )
    for method, form in forms:
        if _agree(source, method):
            return AesKeyFit(form)
    unknown = next(
        ((method, form) for method, form in forms if _agree(source, method) is None),
        None,
    )
    method, form = unknown or forms[0]
    unnamed = "with a method no vendor page found names"
    why = (
        f"{cipher.upper().replace('AES', 'AES-')} needs more key than "
        f"{hash_name} gives, and the source extends it "
        f"{'with ' + source if source else unnamed} where {target_label} "
        f"extends it {'with ' + method if method else unnamed}"
    )
    place = f"snmpv3 user {user.name}"
    if unknown is None:
        return AesKeyFit(form, refused=review_line(place, (
            f"{why}: a manager set for the source would not decrypt this "
            f"user here; re-create this user on the target"
        )))
    return AesKeyFit(form, doubted=(
        f"{place} -- review: {why}: that a manager set for the source "
        f"decrypts this user here is not established, check it on the device"
    ))
