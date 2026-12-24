"""An unrecognised secret must never be re-emitted as a cleartext password.

``classify_hash`` used to end with "anything I don't recognise is a literal
plaintext password".  That is a fail-open default on credential material, and
it was not theoretical: a **bare Unix crypt string** — the form VyOS stores
natively — matched none of its three tagged shapes, so ``$6$...`` classified as
``plaintext``, ``is_migratable`` returned True, and the Arista render mapped
plaintext to ``secret 0``, EOS's CLEARTEXT marker.  The digest became the
password.

Measured before the fix, on the committed corpus:

====================  ========  ==================================
source form           records   classified as
====================  ========  ==================================
vyos bare ``$6$``           14   plaintext
aruba_aoscx ``AQB…``         4   plaintext
cisco_iosxr ``10 $6$…``      1   plaintext
====================  ========  ==================================

All three were re-emitted under a cleartext marker while both capability
matrices declared ``/local-users/user/hashed-password`` SUPPORTED — so the
migration reported no loss at all.  An operator got a config that looked
complete and carried a working credential in the clear.

The two halves of the fix are tested separately below because they are
independently load-bearing:

1. **Prefix-classify the crypt forms.**  Shrinks the unknown set so the
   common real-world hashes are recognised and routed to the correct
   target-side tag (or correctly refused).
2. **Refuse the unknown.**  Closes the door behind (1): the *next* secret
   format nobody has seen yet must fail closed, not open.

Order matters and is asserted by
:func:`test_genuine_plaintext_is_still_migratable`: flipping (2) without (1)
would refuse all 19 records above, which is a false-positive blast rather than
a fix.

⚠️ No digest body appears in this file.  Every fixture value is a synthetic
shape (salt ``S``\\ s, digest ``B``\\ s) of the right form and length class.
"""

from __future__ import annotations

import pathlib
import re
import sys

import pytest

from netcanon.migration._user_secrets import classify_hash, is_migratable

pytestmark = pytest.mark.unit

_REPO = pathlib.Path(__file__).resolve().parents[3]

# Synthetic stand-ins — correct shape, no real secret material.
_MD5CRYPT = "$1$" + "S" * 8 + "$" + "B" * 22
_SHA256CRYPT = "$5$" + "S" * 8 + "$" + "B" * 43
_SHA512CRYPT = "$6$" + "S" * 8 + "$" + "B" * 86
_BCRYPT = "$2y$10$" + "B" * 53
_YESCRYPT = "$y$j9T$" + "S" * 8 + "$" + "B" * 38
_IOSXR_T10 = "10 " + _SHA512CRYPT
_AOSCX_ENC = "AQB" + "b" * 181
_UNKNOWN_CRYPT = "$zz$" + "S" * 8 + "$" + "B" * 40


# ---------------------------------------------------------------------------
# Part 1 — the crypt forms are recognised, not mistaken for plaintext
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("hashed", "label"),
    [
        (_MD5CRYPT, "bare $1$ md5crypt"),
        (_SHA256CRYPT, "bare $5$ sha256crypt"),
        (_SHA512CRYPT, "bare $6$ sha512crypt (VyOS native)"),
        (_BCRYPT, "bare $2y$ bcrypt"),
        (_YESCRYPT, "bare $y$ yescrypt"),
        (_IOSXR_T10, "IOS-XR type-10"),
        (_AOSCX_ENC, "AOS-CX AQB ciphertext"),
        (_UNKNOWN_CRYPT, "unknown $zz$ crypt variant"),
    ],
)
def test_structured_secret_is_never_classified_plaintext(hashed, label) -> None:
    """None of these is a password a human typed.

    Classifying any of them ``plaintext`` licenses every downstream codec to
    emit it under a cleartext marker, because ``is_migratable`` short-circuits
    to True for plaintext on every target.
    """
    algorithm, _payload = classify_hash(hashed)
    assert algorithm != "plaintext", (
        f"{label} classified as plaintext — this is the fail-open default that "
        f"let a digest be re-emitted as the password itself"
    )


def test_sha256crypt_is_not_confused_with_aruba_hex_sha256() -> None:
    """``$5$`` must NOT classify as the token AOS-S accepts.

    ``aruba_aoss`` accepts ``sha256`` — meaning a raw hex digest its
    ``password manager`` command ingests verbatim, NOT a crypt(3) ``$5$``
    string.  Reusing the ``sha256`` token for sha256crypt would hand AOS-S a
    value it cannot consume while passing the migratability gate: a new
    fail-open in the shape of a fix.
    """
    algorithm, _ = classify_hash(_SHA256CRYPT)
    assert algorithm != "sha256", (
        "sha256crypt must use a token distinct from AOS-S's hex `sha256`"
    )
    assert not is_migratable(_SHA256CRYPT, "aruba_aoss")


@pytest.mark.parametrize(
    ("hashed", "target", "label"),
    [
        (_SHA512CRYPT, "arista_eos", "EOS consumes $6$ as `secret sha512`"),
        (_IOSXR_T10, "arista_eos", "an IOS-XR type 10 is a $6$: `secret sha512`"),
        (_SHA512CRYPT, "juniper_junos", "Junos commit-hasher accepts $6$"),
        (_MD5CRYPT, "arista_eos", "EOS consumes $1$ as `secret 5`"),
        (_MD5CRYPT, "cisco_iosxe_cli", "IOS-XE consumes $1$ as `secret 5`"),
        (_BCRYPT, "opnsense", "OPNsense is FreeBSD/PHP-style bcrypt"),
    ],
)
def test_recognised_crypt_forms_stay_migratable_where_the_target_can_take_them(
    hashed, target, label
) -> None:
    """Recognising a form must not make it *less* usable.

    Part 1 exists to route these correctly, not to refuse everything.  If this
    goes red the fix has over-corrected into a denial-of-migration.
    """
    assert is_migratable(hashed, target), label


@pytest.mark.parametrize(
    ("hashed", "target"),
    [
        (_SHA512CRYPT, "aruba_aoss"),
        (_SHA512CRYPT, "mikrotik_routeros"),
        (_SHA512CRYPT, "fortigate_cli"),
        (_SHA256CRYPT, "arista_eos"),
        (_YESCRYPT, "arista_eos"),
        (_AOSCX_ENC, "aruba_aoss"),
        (_AOSCX_ENC, "arista_eos"),
        (_UNKNOWN_CRYPT, "arista_eos"),
    ],
)
def test_unconsumable_secret_is_refused(hashed, target) -> None:
    """A target that cannot consume the form must refuse it.

    Refusal is what makes the codec emit a review comment in place of the
    account, telling the operator to add it on the device and set its
    password there, instead of silently writing a broken or cleartext
    credential.
    """
    assert not is_migratable(hashed, target)


# ---------------------------------------------------------------------------
# Part 2 — the door stays shut behind Part 1
# ---------------------------------------------------------------------------

def test_unknown_is_refused_by_every_known_target() -> None:
    """The *next* unseen format must fail closed.

    Part 1 shrinks the unknown set; it cannot empty it.  This is the assertion
    that survives the next vendor introducing a hash nobody has modelled.
    """
    from netcanon.migration._user_secrets import _TARGET_ACCEPTS

    algorithm, _ = classify_hash(_UNKNOWN_CRYPT)
    for target in _TARGET_ACCEPTS:
        assert not is_migratable(_UNKNOWN_CRYPT, target), (
            f"unknown secret form (classified {algorithm!r}) is migratable to "
            f"{target} — the fail-open default is back"
        )


def test_no_target_accept_set_contains_the_unknown_sentinel() -> None:
    """Belt and braces: the sentinel must never be added to an accept set.

    ``is_migratable`` is a membership test, so adding the sentinel to any
    target's set would silently reopen the hole this module exists to close.
    """
    from netcanon.migration._user_secrets import _TARGET_ACCEPTS, _UNKNOWN

    for target, accepted in _TARGET_ACCEPTS.items():
        assert _UNKNOWN not in accepted, (
            f"{target} accepts the unknown-secret sentinel {_UNKNOWN!r}"
        )


def test_genuine_plaintext_is_still_migratable() -> None:
    """A password a human actually typed is still a password.

    The corpus has some (IOS-XE ``password 0``).  Refusing *everything*
    unrecognised would have caught them too — which is why the rule keys on
    structured-secret shape (a ``$``-form or a known vendor ciphertext
    prefix) rather than on "did I recognise it".  The 5-character word on an
    AOS-CX ``admin`` account this once cited is a ``password ciphertext``
    its publisher replaced, and the AOS-CX parser now reads it so.
    """
    for target in ("arista_eos", "aruba_aoss", "mikrotik_routeros"):
        assert is_migratable("h0rse", target)
        assert is_migratable("plaintext", target)
    assert classify_hash("h0rse") == ("plaintext", "h0rse")


def test_empty_secret_is_still_plaintext() -> None:
    """Empty stays empty — no accidental refusal of an absent password."""
    assert classify_hash("") == ("plaintext", "")


# ---------------------------------------------------------------------------
# The behavioural regression, end to end
# ---------------------------------------------------------------------------

def _render_users(source_codec: str, target_codec: str, fixture_dir: str):
    """Yield rendered ``username`` lines for every fixture in a directory."""
    import netcanon.migration.codecs as _c  # noqa: F401  (registry population)
    from netcanon.migration.codecs.registry import get_codec

    src, tgt = get_codec(source_codec), get_codec(target_codec)
    root = _REPO / "tests" / "fixtures" / "real" / fixture_dir
    for fx in sorted(root.glob("*")):
        if not fx.is_file():
            continue
        try:
            intent = src.parse(fx.read_text(encoding="utf-8", errors="replace"))
            out = tgt.render(intent)
        except Exception:  # pragma: no cover - a parse break is another test's job
            continue
        for line in out.splitlines():
            if line.strip().startswith("username"):
                yield fx.name, line.strip()


@pytest.mark.skipif(sys.platform == "emscripten", reason="filesystem fixtures")
def test_vyos_secrets_never_render_under_the_eos_cleartext_marker() -> None:
    """The defect, stated as the operator sees it.

    ``secret 0`` is EOS's CLEARTEXT marker.  Before the fix this fired on 14 of
    14 password-bearing vyos records — 100%, no exception.
    """
    offenders = [
        (name, re.sub(r"(secret\s+\S+\s+)\S+", r"\1<REDACTED>", line))
        for name, line in _render_users("vyos", "arista_eos", "vyos")
        if re.search(r"\bsecret\s+0\b", line)
    ]
    assert not offenders, (
        "VyOS secrets rendered under EOS's cleartext `secret 0` marker — the "
        f"digest becomes the password: {offenders[:3]}"
    )


@pytest.mark.skipif(sys.platform == "emscripten", reason="filesystem fixtures")
def test_iosxr_type10_never_renders_the_type_number_as_the_password() -> None:
    """``secret 0 10 <hash>`` makes the literal string ``10`` the password.

    EOS reads the token after the cleartext marker as the password, so the
    leftover IOS-XR type number became the credential and the SHA-512 body
    trailed as garbage.
    """
    offenders = [
        (name, re.sub(r"(secret\s+\S+\s+)\S+", r"\1<REDACTED>", line))
        for name, line in _render_users("cisco_iosxr", "arista_eos", "cisco_iosxr")
        if re.search(r"\bsecret\s+0\s+10\b", line)
    ]
    assert not offenders, f"IOS-XR type-10 rendered as cleartext: {offenders[:3]}"


@pytest.mark.skipif(sys.platform == "emscripten", reason="filesystem fixtures")
def test_aoscx_ciphertext_is_not_retyped_as_an_aos_s_plaintext_password() -> None:
    """AOS-S's ``plaintext "<value>"`` form is a cleartext marker too.

    The AOS-CX ``AQB…`` blob is encrypted vendor ciphertext; re-emitting it
    behind ``plaintext`` both breaks the account and writes secret-bearing
    material onto a line that claims to be cleartext.
    """
    import netcanon.migration.codecs as _c  # noqa: F401
    from netcanon.migration.codecs.registry import get_codec

    src, tgt = get_codec("aruba_aoscx"), get_codec("aruba_aoss")
    root = _REPO / "tests" / "fixtures" / "real" / "aruba_aoscx"
    offenders = []
    for fx in sorted(root.glob("*")):
        if not fx.is_file():
            continue
        try:
            out = tgt.render(src.parse(fx.read_text(encoding="utf-8", errors="replace")))
        except Exception:  # pragma: no cover
            continue
        for line in out.splitlines():
            if "plaintext" in line and "AQB" in line:
                offenders.append((fx.name, re.sub(r"AQB\S+", "AQB<REDACTED>", line.strip())))
    assert not offenders, (
        f"AOS-CX ciphertext re-typed as an AOS-S plaintext password: {offenders[:3]}"
    )


# ---------------------------------------------------------------------------
# Every render path gates — the second route to the same leak
# ---------------------------------------------------------------------------
#
# Classification alone does not close the leak: a codec that renders users
# WITHOUT calling ``is_migratable`` accepts whatever it is handed.
# ``aruba_aoscx``, ``cisco_iosxr``, ``cisco_nxos`` and ``vyos`` did exactly
# that.  Rendering the committed corpus put 61 source secrets behind NX-OS's
# ``password 0`` and 61 behind IOS-XR's ``secret 0`` — both cleartext markers —
# and wrote 116 (VyOS) / 93 (AOS-CX) values into hash slots that could not
# authenticate.  The tests below are shaped so the NEXT codec to skip the gate
# goes red too, not just these four.

#: Every codec that renders local users.  ``cisco_iosxe`` (the NETCONF stub)
#: models no AAA subtree and is deliberately absent.
_USER_RENDERING_TARGETS = (
    "arista_eos", "aruba_aoss", "aruba_aoscx", "cisco_iosxe_cli", "cisco_iosxr",
    "cisco_nxos", "dell_os10", "fortigate_cli", "juniper_junos",
    "mikrotik_routeros", "opnsense", "vyos",
)


def _intent_with_users(*secrets: str):
    """A real parsed intent whose local users carry exactly ``secrets``."""
    import netcanon.migration.codecs as _c  # noqa: F401
    from netcanon.migration.canonical.intent import CanonicalLocalUser
    from netcanon.migration.codecs.registry import get_codec

    fx = _REPO / "tests" / "fixtures" / "synthetic" / "vyos"
    intent = get_codec("vyos").parse(next(p for p in sorted(fx.glob("kitchen_sink*"))).read_text(
        encoding="utf-8"))
    intent.local_users = [
        CanonicalLocalUser(name=f"u{i}", privilege_level=15, hashed_password=s)
        for i, s in enumerate(secrets)
    ]
    return intent


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_every_user_rendering_codec_refuses_an_unmodelled_secret(target) -> None:
    """No target accepts an unmodelled ``$id$`` form, so no render may emit it.

    The digest body must not appear ANYWHERE in the output — not behind a
    cleartext marker, not in a hash slot, not in a comment.  A codec that
    renders users without consulting the gate fails this on the first run.
    """
    from netcanon.migration.codecs.registry import get_codec

    out = get_codec(target).render(_intent_with_users(_UNKNOWN_CRYPT))
    assert "B" * 40 not in out, (
        f"{target} rendered an unmodelled secret it cannot consume — its user "
        f"render path does not call is_migratable()"
    )


#: The comment markers of every target's grammar, XML's included.
_COMMENT_MARKERS = ("!", "#", ";", "/*", "//", "<!--")


def _outside_comments(text: str) -> list[str]:
    """The lines of *text* that are not a comment, read as text."""
    return [
        line for line in text.splitlines()
        if not line.lstrip().startswith(_COMMENT_MARKERS)
    ]


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_a_refused_secret_takes_its_account_with_it(target) -> None:
    """Refusing a secret drops the whole account, never the secret alone.

    An account written without the password it had is an account with
    NO password: RouterOS documents that a user added with none has a
    blank one ("hit [Enter] when logging in"), and a FortiOS admin with
    no ``set password`` is the same.  FortiOS (``edit`` and an access
    profile), RouterOS (``add group=full``) and OPNsense (a ``<user>``
    element) wrote the account and left out only the password.  The
    review line stays; the account's name is in no line but a comment.
    """
    from netcanon.migration.codecs.registry import get_codec

    intent = _intent_with_users(_UNKNOWN_CRYPT)
    intent.local_users[0].name = "zqrefused"
    out = get_codec(target).render(intent)
    assert "review" in out
    written = [line for line in _outside_comments(out) if "zqrefused" in line]
    assert written == [], (
        f"{target} wrote an account whose secret it refused: {written[:3]}"
    )


def test_nxos_type5_is_classified_by_its_payload_not_as_md5crypt() -> None:
    """NX-OS writes EVERY crypt form under ``password 5``, and defaults to $5$.

    Tagging ``5 $5$…`` as Cisco type-5 MD5 crypt told EOS and IOS-XE it was a
    ``secret 5`` they could consume, so it passed the gate and produced an
    account nobody could log in to.  All 10 NX-OS corpus secrets have this
    shape.
    """
    assert classify_hash("5 " + _SHA256CRYPT) == ("sha256crypt", _SHA256CRYPT)
    assert classify_hash("5 " + _SHA512CRYPT) == ("sha512", _SHA512CRYPT)
    # IOS type 5 is an MD5 crypt, by its payload's id too.
    assert classify_hash("5 " + _MD5CRYPT) == ("md5crypt", _MD5CRYPT)
    for target in ("arista_eos", "cisco_iosxe_cli"):
        assert not is_migratable("5 " + _SHA256CRYPT, target), target
    for target in ("cisco_nxos", "vyos"):
        assert is_migratable("5 " + _SHA256CRYPT, target), target


@pytest.mark.parametrize(
    ("module", "table", "target"),
    [
        ("netcanon.migration.codecs.cisco_nxos.render", "_NXOS_PASSWORD_TYPE", "cisco_nxos"),
        ("netcanon.migration.codecs.cisco_iosxr.render", "_IOSXR_SECRET_FORM", "cisco_iosxr"),
    ],
)
def test_emit_table_mirrors_the_accept_set_exactly(module, table, target) -> None:
    """An accepted token with no emit form would crash the render (KeyError);
    an emit form with no accepted token is dead code that hides a policy gap."""
    import importlib

    from netcanon.migration._user_secrets import _TARGET_ACCEPTS

    assert set(getattr(importlib.import_module(module), table)) == set(_TARGET_ACCEPTS[target])


@pytest.mark.parametrize(
    ("target", "secret", "must_contain", "must_not_contain"),
    [
        # A consumable crypt string is re-tagged into the target's native form.
        ("cisco_iosxr", _SHA512CRYPT, "secret 10 $6$", "secret 0"),
        ("cisco_nxos", "5 " + _SHA256CRYPT, "password 5 $5$", "password 0"),
        ("vyos", "5 " + _MD5CRYPT, "encrypted-password $1$", "encrypted-password 5"),
        # Genuine plaintext goes to the leaf that means plaintext.
        ("vyos", "h0rse", "plaintext-password h0rse", "encrypted-password h0rse"),
        ("aruba_aoscx", "h0rse", "password plaintext h0rse", "password ciphertext h0rse"),
        # An unconsumable secret is refused — review comment, no account line.
        ("cisco_nxos", _BCRYPT, "review:", "B" * 40),
        ("cisco_iosxr", _BCRYPT, "review:", "B" * 40),
        ("vyos", _AOSCX_ENC, "review:", "b" * 40),
        ("aruba_aoscx", _SHA512CRYPT, "review:", "B" * 40),
    ],
)
def test_newly_gated_codecs_emit_the_right_form(
    target, secret, must_contain, must_not_contain
) -> None:
    from netcanon.migration.codecs.registry import get_codec

    out = get_codec(target).render(_intent_with_users(secret))
    assert must_contain in out
    assert must_not_contain not in out


# ---------------------------------------------------------------------------
# A tag that cannot be trusted must not decide the algorithm
# ---------------------------------------------------------------------------
#
# ``junos:`` is an envelope — the Junos parser wraps every secret in it — and
# OPNsense tags every password ``bcrypt:`` even when the body is ``$6$``.
# Classifying by the tag refused every Junos account on every foreign target
# and mislabelled OPNsense SHA-512 secrets as bcrypt.  Both failed closed; the
# fix recovers accounts, so these tests pin the recovery AND the edges that
# must stay closed.

@pytest.mark.parametrize(
    ("hashed", "expected"),
    [
        ("junos:" + _SHA512CRYPT, "sha512"),
        ("junos:" + _MD5CRYPT, "md5crypt"),
        ("bcrypt:" + _SHA512CRYPT, "sha512"),
        ("bcrypt:" + _BCRYPT, "bcrypt"),
        ("junos:$9$" + "B" * 20, "junos_type9"),
    ],
)
def test_envelope_and_contradicting_tags_defer_to_the_payload_id(hashed, expected) -> None:
    assert classify_hash(hashed)[0] == expected


def test_payload_id_does_not_override_a_tag_it_cannot_disambiguate() -> None:
    """``$9$`` is Juniper-reversible AND Cisco type-9 scrypt; the id alone
    cannot decide, so a Cisco type-9 secret must keep its Cisco classification."""
    assert classify_hash("9 $9$" + "B" * 40)[0] == "9"
    assert classify_hash("cisco:type9:$9$" + "B" * 40)[0] == "type9"


def test_a_sanitised_junos_placeholder_is_still_refused_off_junos() -> None:
    for target in ("arista_eos", "cisco_iosxr", "vyos", "opnsense"):
        assert not is_migratable("junos:" + "X" * 24, target), target


@pytest.mark.parametrize(
    ("hashed", "target"),
    [
        ("junos:" + _SHA512CRYPT, "arista_eos"),
        ("junos:" + _SHA512CRYPT, "cisco_iosxr"),
        ("junos:" + _SHA512CRYPT, "vyos"),
        ("junos:" + _SHA512CRYPT, "opnsense"),
        ("junos:" + _MD5CRYPT, "cisco_iosxe_cli"),
        ("junos:" + _MD5CRYPT, "cisco_nxos"),
        ("bcrypt:" + _SHA512CRYPT, "opnsense"),
        ("bcrypt:" + _SHA512CRYPT, "juniper_junos"),
    ],
)
def test_recovered_secrets_are_migratable_where_the_target_consumes_them(hashed, target) -> None:
    assert is_migratable(hashed, target)


def test_opnsense_sha512_body_is_not_handed_to_a_bcrypt_only_consumer() -> None:
    """The mislabel's other face: ``bcrypt:$6$`` must not pass as bcrypt."""
    assert classify_hash("bcrypt:" + _SHA512CRYPT)[0] != "bcrypt"


@pytest.mark.parametrize(
    ("target", "secret", "must_contain"),
    [
        ("cisco_iosxr", "junos:" + _SHA512CRYPT, "secret 10 $6$"),
        ("vyos", "junos:" + _MD5CRYPT, "encrypted-password $1$"),
        ("opnsense", "junos:" + _SHA512CRYPT, "<password>$6$"),
        ("opnsense", "bcrypt:" + _SHA512CRYPT, "<password>$6$"),
    ],
)
def test_recovered_secrets_render_in_the_target_native_form(target, secret, must_contain) -> None:
    from netcanon.migration.codecs.registry import get_codec

    out = get_codec(target).render(_intent_with_users(secret))
    assert must_contain in out
    assert "junos:" not in out and "bcrypt:" not in out


@pytest.mark.parametrize(
    ("target", "secret"),
    [("vyos", "h0rse"), ("aruba_aoscx", "h0rse"), ("cisco_iosxr", "7 0822455D0A16")],
)
def test_new_emit_forms_round_trip_through_their_own_parser(target, secret) -> None:
    """A form the render now writes must be one its own parser reads back."""
    from netcanon.migration.codecs.registry import get_codec

    codec = get_codec(target)
    back = codec.parse(codec.render(_intent_with_users(secret)))
    assert [u.hashed_password for u in back.local_users] == [secret]


# ---------------------------------------------------------------------------
# A Cisco type number the policy does not model
# ---------------------------------------------------------------------------
#
# The Cisco parsers keep a type number in front of the value (``6 <blob>``).
# Type 6 -- AES under the source device's master key, which no config
# shows -- was not a number the classifier knew, so it fell through to the
# plaintext default: onto VyOS, FortiOS, RouterOS and AOS-S the ciphertext
# was written as the account's password, in a job that said ``completed``.
# Types 4 and 6 are recognised and refused on every target, IOS-XE's own
# included, and any other type number is refused as unknown.

_BODY = "Q" * 44
_TYPE6 = "6 " + _BODY
_TYPE4 = "4 " + _BODY

_IOSXE_TYPE6 = (
    "hostname zq\n"
    f"username zqsix privilege 15 password 6 {_BODY}\n"
    "!\n"
    "end\n"
)


@pytest.mark.parametrize(
    ("hashed", "expected"),
    [
        (_TYPE6, "cisco_type6"),
        (_TYPE4, "cisco_type4"),
        ("3 " + _BODY, "unknown"),
        ("42 " + _BODY, "unknown"),
    ],
)
def test_a_cisco_type_no_target_takes_is_refused_everywhere(hashed, expected) -> None:
    from netcanon.migration._user_secrets import _TARGET_ACCEPTS

    assert classify_hash(hashed)[0] == expected
    for target in _TARGET_ACCEPTS:
        assert not is_migratable(hashed, target), (
            f"{hashed[:2]!r}-typed secret is migratable to {target}"
        )


def test_no_accept_set_lists_a_cisco_type_no_target_takes() -> None:
    from netcanon.migration._user_secrets import (
        _CISCO_TYPES_NO_TARGET_TAKES,
        _TARGET_ACCEPTS,
    )

    for target, accepted in _TARGET_ACCEPTS.items():
        assert not accepted & set(_CISCO_TYPES_NO_TARGET_TAKES.values()), target


@pytest.mark.parametrize("typed", ["123456", "2024summer", "h0rse"])
def test_a_typed_password_that_begins_with_digits_is_still_typed(typed) -> None:
    """Only a type number FOLLOWED BY A SPACE is a Cisco type."""
    assert classify_hash(typed) == ("plaintext", typed)


def _type6_written(target: str) -> list[str]:
    """What of the type-6 value *target* writes, and whether it said so.

    Returns the lines that hold the ciphertext, and a line ``no review``
    when the account has no review line, so that a render that never
    reached the account cannot pass.
    """
    from netcanon.migration.codecs.registry import get_codec

    tree = get_codec("cisco_iosxe_cli").parse(_IOSXE_TYPE6)
    out = get_codec(target).render(tree)
    found = [line.strip() for line in out.splitlines() if _BODY in line]
    if not any("zqsix" in c and "review" in c for c in out.splitlines()):
        found.append("no review")
    return found


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_a_type_6_password_is_written_on_no_target(target) -> None:
    """The ciphertext is in no line of any output, and the account is
    left out under a review line -- IOS-XE's own output included."""
    assert _type6_written(target) == []


def test_the_type_6_check_fails_on_the_old_classifier(monkeypatch) -> None:
    """Handed the classifier as it was, the check above fails."""
    import netcanon.migration._user_secrets as secrets

    real = secrets.classify_hash

    def old(hashed: str) -> tuple[str, str]:
        if hashed.startswith("6 "):
            return "plaintext", hashed
        return real(hashed)

    monkeypatch.setattr(secrets, "classify_hash", old)
    for target in ("vyos", "fortigate_cli", "mikrotik_routeros", "aruba_aoss"):
        assert _type6_written(target), target


def test_the_iosxe_parser_keeps_the_type_number() -> None:
    """What the policy reads: the type number in front of the value."""
    from netcanon.migration.codecs.registry import get_codec

    tree = get_codec("cisco_iosxe_cli").parse(_IOSXE_TYPE6)
    assert [u.hashed_password for u in tree.local_users] == [_TYPE6]


# ---------------------------------------------------------------------------
# A typed password reaches IOS-XE as typed, never with its tag
# ---------------------------------------------------------------------------
#
# ``_split_cisco_hash`` wrote the whole canonical value after ``secret 0``,
# so an EOS ``secret 0 <pw>`` (``arista:plaintext:<pw>``) reached IOS-XE as
# ``secret 0 arista:plaintext:<pw>``: a password nobody typed.


@pytest.mark.parametrize(
    "secret", ["arista:plaintext:Typed-pw1", "plaintext:Typed-pw1", "Typed-pw1"],
)
def test_a_typed_password_reaches_ios_xe_as_typed(secret) -> None:
    from netcanon.migration.codecs.registry import get_codec

    out = get_codec("cisco_iosxe_cli").render(_intent_with_users(secret))
    lines = [line for line in out.splitlines() if line.startswith("username u0")]
    assert lines == ["username u0 privilege 15 secret 0 Typed-pw1"]


def test_an_eos_secret_0_reaches_ios_xe_as_typed() -> None:
    from netcanon.migration.codecs.registry import get_codec

    tree = get_codec("arista_eos").parse(
        "hostname zq\n"
        "username zqe privilege 15 role network-admin secret 0 Typed-pw1\n"
        "!\nend\n"
    )
    out = get_codec("cisco_iosxe_cli").render(tree)
    assert "username zqe privilege 15 secret 0 Typed-pw1" in out.splitlines()
    assert "plaintext:" not in out


# ---------------------------------------------------------------------------
# IOS-XE ``nopassword`` is read, as an account with no secret
# ---------------------------------------------------------------------------
#
# The parser's pattern asked for ``secret`` or ``password``, so
# ``username <name> privilege 15 nopassword`` matched nothing: the account
# was in no output and no job.  It is read as an account that holds no
# secret, which every target writes as a review line in its place
# (``test_an_account_with_no_password.py`` holds the targets to that).


@pytest.mark.parametrize(
    ("line", "privilege"),
    [
        ("username zqnp privilege 15 nopassword", 15),
        ("username zqnp nopassword", 1),
        ("username zqnp privilege 15 nopassword  ", 15),
    ],
)
def test_the_iosxe_parser_reads_nopassword(line, privilege) -> None:
    from netcanon.migration.codecs.registry import get_codec

    tree = get_codec("cisco_iosxe_cli").parse(f"hostname zq\n{line}\n!\nend\n")
    assert [(u.name, u.privilege_level, u.hashed_password)
            for u in tree.local_users] == [("zqnp", privilege, "")]


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_an_iosxe_nopassword_account_is_a_review_line_everywhere(target) -> None:
    from netcanon.migration.codecs.registry import get_codec

    tree = get_codec("cisco_iosxe_cli").parse(
        "hostname zq\nusername zqnp privilege 15 nopassword\n!\nend\n"
    )
    out = get_codec(target).render(tree)
    said = [c for c in out.splitlines() if "zqnp" in c and "review" in c]
    assert said, f"{target} says nothing of the account"
    written = [line for line in _outside_comments(out) if "zqnp" in line]
    assert written == [], f"{target} wrote the account: {written[:2]}"


# ---------------------------------------------------------------------------
# A type number defers to the crypt id of its payload
# ---------------------------------------------------------------------------
#
# A Cisco type number says how the platform stored a value; the crypt(3) id
# at the front of the payload says what the value is.  ``5 $1$`` stayed
# "5" and IOS XR's ``10 $6$`` stayed "10", and Dell OS10 -- whose accept
# set names the crypt and no number -- refused both, though OS10 takes the
# crypt as it stands: from IOS XR, 14 accounts on 9 inputs were left out
# that way.  Each is routed by its id now (md5crypt, sha512); a target that
# took the number takes the name, and writes the same line.  An MD5 crypt
# that is carried is a weak hash, and the job says so, from the output.

_IOS_T5 = "5 " + _MD5CRYPT

#: Each user-rendering target that takes a type 5 MD5 crypt, and a type 10
#: SHA-512 crypt, written out by hand.
_TAKES_T5 = frozenset({
    "arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "cisco_nxos",
    "dell_os10", "juniper_junos", "vyos",
})
_TAKES_T10 = frozenset({
    "arista_eos", "cisco_iosxr", "dell_os10", "juniper_junos", "opnsense",
    "vyos",
})

#: An IOS XR config with one account of each, as the router prints it.
_SHA_BODY = "$6$" + "S" * 8 + "$" + "C" * 86
_IOSXR_ACCOUNTS = (
    "hostname r1\n"
    "username zqmd\n group root-lr\n secret 5 " + _MD5CRYPT + "\n!\n"
    "username zqsha\n group root-lr\n secret 10 " + _SHA_BODY + "\n!\n"
    "end\n"
)


def test_a_type_number_defers_to_the_crypt_id_of_its_payload() -> None:
    assert classify_hash(_IOS_T5) == ("md5crypt", _MD5CRYPT)
    assert classify_hash(_IOSXR_T10) == ("sha512", _SHA512CRYPT)
    # A number whose payload carries no crypt id it is known for keeps
    # its number: nothing says what it is.
    assert classify_hash("5 " + "Q" * 30)[0] == "5"
    assert classify_hash("10 " + "Q" * 30)[0] == "10"
    assert classify_hash("10 " + _MD5CRYPT)[0] == "10"


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_which_targets_take_a_type_5_md5_crypt_and_a_type_10(target) -> None:
    """Asked as the renderer asks (``takes_password``), against the table
    above: OS10 now takes both, EOS, Junos and OPNsense a type 10, and an
    MD5 crypt stays refused on every target that cannot take one."""
    from netcanon.migration.codecs.registry import get_codec

    codec = get_codec(target)
    assert codec.takes_password(_IOS_T5) is (target in _TAKES_T5)
    assert codec.takes_password(_IOSXR_T10) is (target in _TAKES_T10)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_each_crypt_is_read_back_by_the_targets_parser_or_left_out(target) -> None:
    """What each target writes for the two, read back with its own
    parser: the same crypt where it takes it, and otherwise a review line
    and no trace of the value."""
    from netcanon.migration.codecs.registry import get_codec

    codec = get_codec(target)
    out = codec.render(_intent_with_users(_IOS_T5, _IOSXR_T10))
    back = {u.name: u.hashed_password for u in codec.parse(out).local_users}
    for name, hashed, payload, takes in (
        ("u0", _IOS_T5, _MD5CRYPT, _TAKES_T5),
        ("u1", _IOSXR_T10, _SHA512CRYPT, _TAKES_T10),
    ):
        if target in takes:
            assert name in back, f"{target} did not write {name}"
            assert classify_hash(back[name])[1] == payload, (
                f"{target} read {name} back as another value"
            )
        else:
            assert name not in back, f"{target} wrote {name}: {hashed[:6]}"
            assert payload not in out
            assert any(
                f'"{name}"' in line and "review" in line
                for line in out.splitlines()
            ), f"{target} left {name} out unsaid"


def _weak_said(job, carried: set[str], payloads: list[str]) -> list[str]:
    """What is wrong with *job*'s weak-hash warnings: each account in
    *carried* (by name) has one, no other account has one, and no warning
    of the job holds a password of *payloads* or a crypt id."""
    wrong: list[str] = []
    weak = [w for w in job.warnings if "weak hash" in w]
    named = {w.split('"')[1] for w in weak}
    if named != carried:
        wrong.append(f"weak hash said of {sorted(named)}, carried {sorted(carried)}")
    for warning in job.warnings:
        if any(p in warning for p in payloads) or "$1$" in warning or "$6$" in warning:
            wrong.append("a warning holds a password")
    return wrong


def _iosxr_job(target: str):
    import netcanon.migration.codecs as _c  # noqa: F401
    from netcanon.migration.codecs.registry import get_codec
    from netcanon.services.migration_pipeline import run_plan

    return run_plan(get_codec("cisco_iosxr"), get_codec(target), _IOSXR_ACCOUNTS)


@pytest.mark.parametrize("target", _USER_RENDERING_TARGETS)
def test_a_carried_md5_crypt_is_said_to_be_weak(target) -> None:
    """Through the pipeline, from an IOS XR config: the weak-hash warning
    is given where the MD5 crypt is in the output, and only there, and no
    warning holds a password."""
    job = _iosxr_job(target)
    out = job.rendered or ""
    assert (_MD5CRYPT in out) is (target in _TAKES_T5)
    assert (_SHA_BODY in out) is (target in _TAKES_T10)
    carried = {"zqmd"} if target in _TAKES_T5 else set()
    assert _weak_said(job, carried, [_MD5CRYPT, _SHA_BODY]) == []


def test_a_weak_hash_is_said_between_two_configs_of_one_platform() -> None:
    """Wherever an MD5 crypt is carried: the platform's own included."""
    job = _iosxr_job("cisco_iosxr")
    assert _weak_said(job, {"zqmd"}, [_MD5CRYPT, _SHA_BODY]) == []


def test_a_weak_hash_is_a_warning_and_not_a_status() -> None:
    """The account is written as the source states it: the job is not
    held ``partial`` for it."""
    from netcanon.models.migration import MigrationJobStatus

    assert _iosxr_job("dell_os10").status == MigrationJobStatus.completed


def test_an_account_left_out_is_not_said_to_be_carried() -> None:
    """A name IOS XR cannot write as one word leaves the account out
    under a review line; the weak-hash warning, read from the output,
    does not speak of it."""
    import netcanon.migration.codecs as _c  # noqa: F401
    from netcanon.migration._user_secrets import weak_hash_warnings
    from netcanon.migration.codecs.registry import get_codec

    other = "5 $1$" + "T" * 8 + "$" + "B" * 22
    intent = _intent_with_users(other, _IOS_T5)
    intent.local_users[0].name = "zq left"
    out = get_codec("cisco_iosxr").render(intent)
    said = weak_hash_warnings(intent.local_users, out, "Cisco IOS-XR")
    assert [w.split('"')[1] for w in said] == ["u1"]


def test_accounts_that_share_a_password_are_not_each_said_to_be_carried() -> None:
    """Two accounts hold one password and one of them is left out: the
    output carries the password once, and the text cannot say whose it
    is.  One sentence names both and says how often it is carried."""
    import netcanon.migration.codecs as _c  # noqa: F401
    from netcanon.migration._user_secrets import weak_hash_warnings
    from netcanon.migration.codecs.registry import get_codec

    intent = _intent_with_users(_IOS_T5, _IOS_T5)
    intent.local_users[0].name = "zq left"
    out = get_codec("cisco_iosxr").render(intent)
    said = weak_hash_warnings(intent.local_users, out, "Cisco IOS-XR")
    assert len(said) == 1
    assert '"zq left", "u1"' in said[0] and "1 time(s)" in said[0]
    assert _MD5CRYPT not in said[0]
    # Both written: each is named alone.
    intent.local_users[0].name = "u0"
    out = get_codec("cisco_iosxr").render(intent)
    said = weak_hash_warnings(intent.local_users, out, "Cisco IOS-XR")
    assert [w.split('"')[1] for w in said] == ["u0", "u1"]


def test_the_take_check_fails_on_the_old_classifier(monkeypatch) -> None:
    """Handed the classifier as it was, OS10 refuses both again."""
    import netcanon.migration._user_secrets as secrets

    real = secrets.classify_hash

    def old(hashed: str) -> tuple[str, str]:
        head, _, tail = hashed.partition(" ")
        if (head, tail[:3]) in {("5", "$1$"), ("10", "$6$")}:
            return head, tail
        return real(hashed)

    monkeypatch.setattr(secrets, "classify_hash", old)
    with pytest.raises(AssertionError):
        test_which_targets_take_a_type_5_md5_crypt_and_a_type_10("dell_os10")


def test_the_weak_hash_check_fails_without_the_warning(monkeypatch) -> None:
    """With the warning taken out of the pipeline, the check fails."""
    import netcanon.services.migration_pipeline as pipeline

    monkeypatch.setattr(pipeline, "weak_hash_warnings", lambda *a, **k: [])
    job = _iosxr_job("dell_os10")
    assert _weak_said(job, {"zqmd"}, [_MD5CRYPT, _SHA_BODY])


def test_the_weak_hash_check_fails_on_a_warning_that_holds_the_hash() -> None:
    """Handed a job whose warning holds the password, the check fails."""
    job = _iosxr_job("dell_os10")
    job.warnings = [
        w.replace("a weak hash", f"a weak hash ({_MD5CRYPT})") for w in job.warnings
    ]
    assert _weak_said(job, {"zqmd"}, [_MD5CRYPT, _SHA_BODY]) == [
        "a warning holds a password",
    ]
