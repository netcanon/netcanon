"""A user-contributed capture must carry no key material and no hardware identity.

The ``user_contrib_*`` files under ``tests/fixtures/real/`` are configs taken
from real devices (see ``tests/fixtures/real/NOTICE.md``), so whatever key
material the device held, the capture held too.  Sanitising one by hand is
easy to get almost right, and a block that was missed fails nothing, because
nothing looks.

This module looks.  It covers the two shapes key material takes in these
captures, and two things that name the device itself wherever the capture
goes: a certificate's body and a MAC address.  A third-party capture keeps
whatever its upstream published, so it is out of scope here and its licence
row in ``NOTICE.md`` says where it came from; so is the MAC address of a
capture another operator pasted, which its row says it keeps.
"""

from __future__ import annotations

import base64
import binascii
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_REAL = Path(__file__).resolve().parents[1] / "fixtures" / "real"
_PLACEHOLDER = "REMOVED_FIXTURE_SANITISATION"
_KEY_BLOCK = re.compile(r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----(.*?)-----END \1-----", re.S)
_ENC = re.compile(r"^\s*set \S+ ENC (\S+)", re.M)
_CERT_BLOCK = re.compile(r"-----BEGIN ((?:[A-Z0-9]+ )*CERTIFICATE)-----(.*?)-----END \1-----", re.S)
# An element whose text is base64, as OPNsense keeps a PEM certificate.
_B64_ELEMENT = re.compile(r">([A-Za-z0-9+/=\s]{40,})<")
# IOS-XE prints a certificate as hex lines between its `certificate <serial>`
# line and a `quit`.
_IOS_CERT = re.compile(
    r"^[ \t]*certificate (?:ca |self-signed )?[0-9A-Fa-f]+[ \t]*\r?\n(.*?)^[ \t]*quit[ \t]*$", re.M | re.S
)
_MAC_FORMS = {
    "aa:bb:cc:dd:ee:ff": re.compile(r"(?<![0-9A-Fa-f:])[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f:])"),
    "aa-bb-cc-dd-ee-ff": re.compile(r"(?<![0-9A-Fa-f-])[0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f-])"),
    "aabbcc-ddeeff": re.compile(r"(?<![0-9A-Fa-f-])[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}(?![0-9A-Fa-f-])"),
    "aabb.ccdd.eeff": re.compile(r"(?<![0-9A-Fa-f.])[0-9A-Fa-f]{4}(?:\.[0-9A-Fa-f]{4}){2}(?![0-9A-Fa-f.])"),
}
_CONTRIB = sorted(_REAL.glob("*/user_contrib_*"))
#: A capture another operator pasted, whose ``NOTICE.md`` row says it keeps
#: its MAC addresses as public hardware identifiers.
_KEEPS_ITS_MACS = {"aruba_aoss/user_contrib_2930m_wc1611.cfg"}
_OWN_HARDWARE = [p for p in _CONTRIB if f"{p.parent.name}/{p.name}" not in _KEEPS_ITS_MACS]


def _texts(path: Path) -> list[str]:
    """The capture's text, and the text of each base64 element that wraps PEM."""
    text = path.read_text(encoding="utf-8", errors="replace")
    texts = [text]
    for blob in _B64_ELEMENT.findall(text):
        compact = re.sub(r"\s", "", blob)
        try:
            decoded = base64.b64decode(compact + "=" * (-len(compact) % 4)).decode("ascii", "replace")
        except (binascii.Error, ValueError):
            continue
        if "-----BEGIN " in decoded:
            texts.append(decoded)
    return texts


def _names_a_device(mac: str) -> bool:
    """Whether 12 hex digits are one piece of hardware's MAC address.

    Not one: none (all zero), a group address (the multicast bit, which the
    broadcast address has too), IANA's block (VRRP's virtual router MACs), the
    corpus's synthetic block ``02:00:00:...``, or a vendor's OUI followed by
    a device part that is two zero octets and a counter.
    """
    h = mac.lower()
    if set(h) <= {"0"} or int(h[:2], 16) & 1 or h.startswith(("00005e", "020000")):
        return False
    return h[6:10] != "0000"


def test_the_corpus_has_user_contributed_captures() -> None:
    """The glob finds the user-contributed captures.

    Every other test here iterates over that glob.  If the files were renamed
    or moved, the glob would match nothing and those tests would pass while
    checking nothing, so this one fails first.
    """
    assert _CONTRIB, f"no user_contrib_* capture under {_REAL}"
    assert {f"{p.parent.name}/{p.name}" for p in _CONTRIB} >= _KEEPS_ITS_MACS


@pytest.mark.parametrize("path", _CONTRIB, ids=lambda p: p.name)
def test_every_private_key_block_is_the_placeholder(path: Path) -> None:
    """Every PEM or OpenSSH private-key block holds only the placeholder.

    A capture may keep the ``-----BEGIN ... PRIVATE KEY-----`` frame, because
    the codecs parse a quoted multi-line value and the frame is the grammar a
    fixture exists to exercise.  The body is the device's key, so it must be
    gone.  An encrypted key counts too: the passphrase that opens it is held
    on the same device, so it is never more than one leak away.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    kept = [
        kind for kind, body in _KEY_BLOCK.findall(text) if body.strip().strip('"').strip() not in ("", _PLACEHOLDER)
    ]
    assert not kept, f"{path.name}: {len(kept)} private-key block(s) still hold key material: {sorted(set(kept))}"


@pytest.mark.parametrize("path", _CONTRIB, ids=lambda p: p.name)
def test_every_fortios_enc_value_is_a_synthetic_marker(path: Path) -> None:
    """Every FortiOS ``ENC`` value is one of the corpus's synthetic markers.

    FortiOS writes a stored secret as ``ENC <base64>``.  For most fields that
    is the secret encrypted with a key every FortiOS image shares (unless the
    device turns on private-data encryption), so it can be reversed; for an
    admin password it is a salted hash, which can be cracked offline.  Either
    way it stands in for a password, so in a user-contributed capture it must
    be a synthetic ``fakeEncodedSecret...`` marker.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    real = [v for v in _ENC.findall(text) if not v.startswith("fakeEncodedSecret")]
    assert not real, f"{path.name}: {len(real)} ENC value(s) are not synthetic markers"


@pytest.mark.parametrize("path", _CONTRIB, ids=lambda p: p.name)
def test_every_certificate_body_is_the_placeholder(path: Path) -> None:
    """Every certificate holds only the placeholder, in each form it is kept.

    A certificate is public by design, but not anonymous: its body names its
    subject and issuer, and a self-signed one is issued by the device to
    itself, under whatever name its owner gave it.  The frame stays, as for a
    key: a PEM block (FortiOS), a PEM block wrapped in base64 inside an XML
    element (OPNsense), or IOS-XE's hex lines between ``certificate`` and
    ``quit``, which become one line holding the placeholder.
    """
    kept = [
        kind
        for text in _texts(path)
        for kind, body in _CERT_BLOCK.findall(text)
        if body.strip().strip('"').strip() != _PLACEHOLDER
    ]
    text = path.read_text(encoding="utf-8", errors="replace")
    kept += ["IOS-XE hex certificate" for body in _IOS_CERT.findall(text) if body.strip() != _PLACEHOLDER]
    assert not kept, f"{path.name}: {len(kept)} certificate(s) still hold a body: {sorted(set(kept))}"


@pytest.mark.parametrize("path", _OWN_HARDWARE, ids=lambda p: p.name)
def test_no_mac_address_names_a_device(path: Path) -> None:
    """Every MAC address is synthetic.

    A MAC address names one piece of hardware, and goes with it from network
    to network, so a capture that keeps one can be tied to the device it came
    from.  A synthetic one either keeps the vendor's OUI and zeroes the device
    part but for a counter, or is in the corpus's ``02:00:00`` block.
    """
    text = path.read_text(encoding="utf-8", errors="replace")
    forms = [form for form, rx in _MAC_FORMS.items() for m in rx.findall(text) if _names_a_device(re.sub(r"\W", "", m))]
    assert not forms, f"{path.name}: {len(forms)} MAC address(es) name a device, as {sorted(set(forms))}"
