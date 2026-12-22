"""PR-2b (audit e5b77d7) walk-expansion guard for the VRRP/FHRP sub-fields.

The seven VRRP sub-field leaves (mode / priority / preempt /
advertisement_interval / authentication / virtual_ipv6s / description) were
tracked ``KNOWN_GAP`` exemptions in ``test_walker_completeness.py``: the group
anchor (``/interfaces/interface/vrrp-groups/group``) was walked but these
sub-paths were not, so ``classify()`` fail-opened any codec that downgrades or
drops them to ``supported`` -- a silent FHRP loss reported ``severity: ok``
(a cross-family mode reinterpretation, a dropped election parameter, etc.).

PR-2b walks them and adds the per-codec dispositions.  This guard pins BOTH
halves so a regression -- un-walking a path, or dropping a declaration so
``classify()`` silently fail-opens again -- turns RED.
"""
from __future__ import annotations

import pytest

from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from tests.unit.migration.test_registry_capability_honesty import _maximal_intent

_BASE = "/interfaces/interface/vrrp-groups/group/"
_SUBPATHS = [
    _BASE + leaf for leaf in (
        "mode", "priority", "preempt", "advertisement-interval",
        "authentication", "virtual-ipv6s", "description", "hsrp-version",
        "vrrp-version",
    )
]

# The three codecs that render no FHRP at all -> every sub-path is unsupported.
_NO_FHRP = ("aruba_aoscx", "cisco_iosxr", "vyos")

# Verified disposition matrix (PR-2b).  A codec ABSENT from a leaf's dict
# relies on the classify() supported default BECAUSE it renders the field
# faithfully (verified against each codec's render.py); a codec LISTED here
# must carry an explicit lossy/unsupported declaration or the silent loss
# returns.  `mode` is lossy/unsupported on ALL 12 -- no codec renders every
# FHRP family, so the family discriminator never round-trips guaranteed.
_EXPECTED: dict[str, dict[str, str]] = {
    # dell_os10 renders REAL VRRP (no HSRP normalisation), so `priority`,
    # `preempt` and `virtual-ips` round-trip and it stays absent from those
    # rows.  It IS listed wherever the v1 VRRP model carries no OS10 form.
    _BASE + "mode": dict.fromkeys(_NO_FHRP, "unsupported") | dict.fromkeys(
        (
            "arista_eos", "aruba_aoss", "cisco_iosxe", "cisco_iosxe_cli",
            "cisco_nxos", "dell_os10",
            "fortigate_cli", "juniper_junos", "mikrotik_routeros", "opnsense",
        ),
        "lossy",
    ),
    # IOS-XE NETCONF: OpenConfig's priority is 1-254, its interval
    # centiseconds up to 40.95 seconds; it has no leaf for a key or a
    # description.
    _BASE + "priority": dict.fromkeys(_NO_FHRP, "unsupported") | {"cisco_iosxe": "lossy"},
    _BASE + "preempt": dict.fromkeys(_NO_FHRP, "unsupported") | {"opnsense": "lossy"},
    _BASE + "advertisement-interval": dict.fromkeys(_NO_FHRP, "unsupported") | {
        "aruba_aoss": "lossy", "cisco_iosxe": "lossy", "cisco_nxos": "lossy",
    },
    # OPNsense writes a CARP group with no `<password>`.  FortiOS has no
    # setting for a VRRP key; OS10 takes one in version 2 of VRRP alone.
    _BASE + "authentication": dict.fromkeys(_NO_FHRP, "unsupported") | {
        "aruba_aoss": "unsupported", "cisco_iosxe": "unsupported",
        "dell_os10": "unsupported", "fortigate_cli": "unsupported",
        "opnsense": "lossy",
    },
    # FortiOS and Junos write an IPv6 virtual IP where the device does not
    # take one (`test_a_supported_path_is_written.py`); OPNsense writes one
    # `<subnet>` per CARP group.  IOS-XE has an IPv6 group in version 3
    # alone, which needs a link-local address the source may not state.
    _BASE + "virtual-ipv6s": dict.fromkeys(_NO_FHRP, "unsupported") | {
        "aruba_aoss": "lossy", "cisco_iosxe_cli": "lossy",
        "cisco_nxos": "lossy", "dell_os10": "lossy",
        "fortigate_cli": "lossy", "juniper_junos": "lossy", "opnsense": "lossy",
    },
    _BASE + "description": dict.fromkeys(_NO_FHRP, "unsupported") | {
        "aruba_aoss": "lossy", "cisco_iosxe": "unsupported", "cisco_nxos": "lossy", "dell_os10": "lossy",
        "fortigate_cli": "lossy", "juniper_junos": "lossy", "mikrotik_routeros": "lossy",
    },
    # Only the two Cisco codecs write HSRP; the others write no HSRP
    # group, so neither its version.
    _BASE + "hsrp-version": dict.fromkeys(_NO_FHRP, "unsupported") | dict.fromkeys(
        (
            "arista_eos", "aruba_aoss", "cisco_iosxe", "dell_os10",
            "fortigate_cli", "juniper_junos", "mikrotik_routeros", "opnsense",
        ),
        "lossy",
    ),
    # OS10, RouterOS, IOS-XE CLI and FortiOS write a VRRP version (FortiOS
    # in ``config vrrp``; its ``config vrrp6`` has none, and says so);
    # NX-OS writes a VRRP group as HSRP and OPNsense as CARP, which have
    # none, and the others write the group with no version.
    _BASE + "vrrp-version": dict.fromkeys(_NO_FHRP, "unsupported") | dict.fromkeys(
        (
            "arista_eos", "aruba_aoss", "cisco_iosxe", "cisco_nxos",
            "juniper_junos", "opnsense",
        ),
        "lossy",
    ),
}


@pytest.mark.parametrize("path", _SUBPATHS)
def test_subpath_is_walked(path: str) -> None:
    """The maximal intent populates a full VRRP group, so every sub-path must
    be emitted by the walker (else classify() never sees it = silent loss)."""
    walked = set(_walk_canonical(_maximal_intent()))
    assert path in walked, f"{path} is no longer walked -- PR-2b regressed"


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
            f"(PR-2b disposition regression)"
        )


def test_mode_is_never_silently_supported() -> None:
    """The FHRP family discriminator can never round-trip guaranteed (no codec
    renders all of VRRP/HSRP/CARP), so EVERY codec must declare it lossy or
    unsupported -- never the supported fail-open default."""
    for name in list_public_codecs():
        d = get_codec(name).capabilities.classify(_BASE + "mode")
        assert d in {"lossy", "unsupported"}, (
            f"{name} classifies VRRP mode as {d!r} -- a cross-family FHRP "
            f"reinterpretation would report severity:ok"
        )
