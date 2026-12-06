"""Truth-maintenance guard for the Tier-1 timezone / syslog docs (#1).

The 2026-07-06 Fable review found the Tier-1 promise (README, CAPABILITIES.md,
canonical/README.md, intent.py, several vendor pages) claimed ``timezone`` and
``syslog_servers`` round-trip on every shipped codec, while ``timezone`` was
wired on **none** and ``syslog_servers`` on only ``juniper_junos`` (via a
fail-open undeclared path).  The docs were corrected to say so.

``timezone`` is now read and written by eleven codecs, each from its own
grammar (``netcanon/migration/_time_zones.py``); the roster is
:data:`_TIMEZONE_WIRED`, and every other codec still declares the path.

Since then the syslog surface graduated on two more codecs — ``cisco_iosxe_cli``
and ``arista_eos`` now parse-harvest + render ``logging host <ip>`` (promotions
#1/#11), and ``juniper_junos``'s existing round-trip was declared explicit — so
the roster was then ``{arista_eos, cisco_iosxe_cli, juniper_junos}``; the
comment on :data:`_SYSLOG_WIRED` keeps it current.

These guards pin the underlying matrix facts so a codec that wires (or
regresses) either field trips the test — forcing the Tier-1 docs to be updated
in lockstep rather than silently drifting.  They also lock the honesty property
that ``timezone``'s drop is *declared* (so the cross-vendor unsupported banner
fires) rather than undeclared (fail-open = silent loss).
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_codecs

pytestmark = pytest.mark.unit

# The mock codec has no real vendor capability matrix.
_REAL_CODECS = [c for c in list_codecs() if c != "mock"]


def _status(codec_name: str, path: str) -> str:
    m = get_codec(codec_name).capabilities
    if path in set(m.supported):
        return "supported"
    if any(p.path == path for p in m.lossy):
        return "lossy"
    if any(p.path == path for p in m.unsupported):
        return "unsupported"
    return "undeclared"


# Codecs that read and write a zone, each from its own grammar
# (netcanon/migration/_time_zones.py): Junos ``set system time-zone``, VyOS
# ``system time-zone``, OPNsense ``<system><timezone>``, RouterOS
# ``/system clock time-zone-name``, FortiOS ``config system global`` /
# ``set timezone``, EOS, OS10, IOS-XE and NX-OS ``clock timezone``, AOS-CX
# ``clock timezone`` in lower case, AOS-S ``time timezone``.
_TIMEZONE_WIRED = {
    "arista_eos", "aruba_aoscx", "aruba_aoss", "cisco_iosxe", "cisco_iosxe_cli",
    "cisco_iosxr", "cisco_nxos", "dell_os10",
    "fortigate_cli", "juniper_junos", "mikrotik_routeros", "opnsense",
    "vyos",
}


def test_timezone_declared_supported_matches_wired_roster() -> None:
    """`/system/timezone` is ``supported`` on EXACTLY the codecs that read
    and write it, and declared ``unsupported`` on every other shipped codec --
    this pins the docs' roster and keeps the drop DECLARED (banner fires
    cross-vendor) rather than undeclared (fail-open silent loss)."""
    status = {c: _status(c, "/system/timezone") for c in _REAL_CODECS}
    declared = {c for c, s in status.items() if s == "supported"}
    assert declared == _TIMEZONE_WIRED, (
        f"timezone explicit-supported roster is {sorted(declared)}, expected "
        f"{sorted(_TIMEZONE_WIRED)} — update the Tier-1 docs (README / "
        f"CAPABILITIES.md / canonical/README.md / intent.py / vendor pages) in "
        f"lockstep with this roster change."
    )
    offenders = {
        c: s for c, s in status.items()
        if c not in _TIMEZONE_WIRED and s != "unsupported"
    }
    assert not offenders, (
        f"/system/timezone is neither wired nor declared 'unsupported' on "
        f"{offenders} — a codec that drops it must say so."
    )


# Codecs that genuinely round-trip syslog (parse harvest + render emit) and
# therefore list `/system/syslog-server` in their EXPLICIT ``supported`` set.
# juniper_junos: ``set system syslog host <ip>``.  cisco_iosxe_cli + arista_eos:
# ``logging host <ip>`` (promotions #1/#11).  cisco_nxos: ``logging server
# <ip>`` (promotion #4).  cisco_iosxr: bare ``logging <ip>`` (promotion #13 —
# both #4 and #13 wire the whole Cisco management plane, not just syslog).
# dell_os10: bare ``logging server <host>``, with the rest of its management
# plane (a line with a tail -- a VRF, a severity -- is not read).
# aruba_aoss: ``logging <ip>``, six at most, with the rest of its management
# plane (words after the address are a row).
_SYSLOG_WIRED = {
    "arista_eos", "aruba_aoss", "cisco_iosxe_cli", "cisco_iosxr",
    "cisco_nxos", "dell_os10", "juniper_junos",
}


def test_syslog_declared_supported_matches_wired_roster() -> None:
    """`/system/syslog-server` is declared ``supported`` on EXACTLY the codecs
    that parse + render it.  Any drift from this roster means the Tier-1 docs
    (README / CAPABILITIES.md / canonical/README.md / intent.py / vendor pages)
    are stale — update them in the same change that moves a codec in or out."""
    declared = {
        c for c in _REAL_CODECS
        if _status(c, "/system/syslog-server") == "supported"
    }
    assert declared == _SYSLOG_WIRED, (
        f"syslog explicit-supported roster is {sorted(declared)}, expected "
        f"{sorted(_SYSLOG_WIRED)} — update the Tier-1 docs (README / "
        f"CAPABILITIES.md / canonical/README.md / intent.py / vendor pages) in "
        f"lockstep with this roster change."
    )
