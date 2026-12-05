"""PR-2a (audit e5b77d7) walk-expansion guard for the SNMPv3 USM sub-fields.

The four SNMPv3 sub-field leaves (auth_protocol / priv_protocol /
priv_passphrase / group) were tracked ``KNOWN_GAP`` exemptions in
``test_walker_completeness.py``: the anchor (``/snmp/v3-user``) was walked but
these sub-paths were not, so ``classify()`` fail-opened any codec that drops or
downgrades them to ``supported`` -- a silent SNMPv3 crypto downgrade reported
``severity: ok``.

PR-2a walks them and adds the per-codec dispositions.  This guard pins BOTH
halves so a regression -- un-walking a path, or dropping a declaration so
``classify()`` silently fail-opens again -- turns RED.
"""
from __future__ import annotations

import pytest

from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from tests.unit.migration.test_registry_capability_honesty import _maximal_intent

_SUBPATHS = [
    "/snmp/v3-user/auth-protocol",
    "/snmp/v3-user/priv-protocol",
    "/snmp/v3-user/priv-passphrase",
    "/snmp/v3-user/group",
]

# Verified disposition matrix (PR-2a).  A codec ABSENT from a leaf's dict relies
# on the classify() supported default BECAUSE it renders the field faithfully
# (verified against each codec's render.py); a codec LISTED here must carry an
# explicit lossy/unsupported declaration or the silent loss returns.
_EXPECTED: dict[str, dict[str, str]] = {
    "/snmp/v3-user/auth-protocol": {
        # dell_os10 offers only `auth md5` / `auth sha`: a user of any
        # SHA-2 is a review line in place of the user.
        # aruba_aoscx has every canonical one (sha224 to sha512 since
        # 10.13), each written as the switch names it.
        # cisco_iosxe_cli has no SHA-224 and pairs SHA-2 with AES only.
        # aruba_aoss names `md5` and `sha` alone: a SHA-2 is a review line.
        "aruba_aoss": "lossy", "cisco_iosxe_cli": "lossy", "dell_os10": "lossy",
        "mikrotik_routeros": "lossy", "vyos": "lossy",
        "cisco_iosxe": "unsupported", "cisco_iosxr": "unsupported",
        "opnsense": "unsupported",
    },
    "/snmp/v3-user/priv-protocol": {
        # dell_os10 offers only `priv des` / `priv aes`: a user of AES-192,
        # AES-256 or 3DES is a review line in place of the user.
        # fortigate_cli has no AES-192 and no 3DES (the same), and reads
        # `aes256cisco` as AES-256.  cisco_nxos has no AES-192 and no
        # 3DES either, and juniper_junos no AES-192.  aruba_aoss names
        # `des` and `aes` (AES-128) alone.
        "aruba_aoscx": "lossy", "aruba_aoss": "lossy", "cisco_nxos": "lossy",
        "dell_os10": "lossy", "fortigate_cli": "lossy",
        "juniper_junos": "lossy",
        "mikrotik_routeros": "lossy", "vyos": "lossy",
        "cisco_iosxe": "unsupported", "cisco_iosxr": "unsupported",
        "opnsense": "unsupported",
    },
    "/snmp/v3-user/priv-passphrase": {
        # arista_eos + juniper_junos gained the USM key gate in #465: a
        # privacy key bound to the source device is refused with its user.
        # dell_os10 refuses a privacy key localised to another agent's
        # engine ID rather than re-emit it behind `localized` (#471 shape).
        "arista_eos": "lossy", "aruba_aoscx": "lossy", "aruba_aoss": "lossy",
        "cisco_iosxe_cli": "lossy", "cisco_nxos": "lossy",
        "dell_os10": "lossy",
        "fortigate_cli": "lossy", "juniper_junos": "lossy",
        "mikrotik_routeros": "lossy", "vyos": "lossy",
        "cisco_iosxe": "unsupported", "cisco_iosxr": "unsupported",
        "opnsense": "unsupported",
    },
    "/snmp/v3-user/group": {
        "aruba_aoscx": "lossy", "fortigate_cli": "lossy",
        "mikrotik_routeros": "lossy",
        "cisco_iosxe": "unsupported", "cisco_iosxr": "unsupported",
        "opnsense": "unsupported",
        # aruba_aoss has four SNMPv3 groups and no way to add one: a
        # user from another platform is written in no group, said.
        "aruba_aoss": "lossy",
        # cisco_nxos: a group is a role, so a user is written in the role
        # its group's grant names and the source's group name is not kept.
        "cisco_nxos": "lossy",
    },
}


@pytest.mark.parametrize("path", _SUBPATHS)
def test_subpath_is_walked(path: str) -> None:
    """The maximal intent populates a full v3 user, so every sub-path must be
    emitted by the walker (else classify() never sees it = silent loss)."""
    walked = set(_walk_canonical(_maximal_intent()))
    assert path in walked, f"{path} is no longer walked -- PR-2a regressed"


@pytest.mark.parametrize("path", _SUBPATHS)
def test_every_codec_declares_or_faithfully_supports(path: str) -> None:
    """Every codec classifies each sub-path per the verified matrix; a codec
    that drops or downgrades the field must NOT silently rely on the supported
    default (that is exactly the silent loss the walk-expansion closes)."""
    for name in list_public_codecs():
        got = get_codec(name).capabilities.classify(path)
        exp = _EXPECTED[path].get(name, "supported")
        assert got == exp, (
            f"{name} classifies {path} as {got!r}, expected {exp!r} "
            f"(PR-2a disposition regression)"
        )
