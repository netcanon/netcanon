"""A LAG that states which headers it hashes on is said, not lost.

Five platforms state it in the LAG's own stanza: AOS-CX ``hash
l4-src-dst`` under ``interface lag``, IOS XR ``bundle load-balancing
hash src-ip`` under ``interface Bundle-Ether``, FortiOS ``set algorithm
L4`` in an aggregate's edit, RouterOS ``transmit-hash-policy=`` on a
bond's ``add`` line, VyOS ``hash-policy`` under ``interfaces bonding``.
The tree has no field for it, and up to 0.8.1 the five parsers left
the line out and said nothing: the job said ``completed`` and the
target hashed by its own default.  Each parser now says it in a row of
``dropped_tier3_sections`` (``netcanon.migration._bonds.hash_not_read_row``),
naming the LAGs and never the value.  The switch-wide forms (IOS-XE
``port-channel load-balance`` and the like) were already in a row.

Each source is typed here by hand.  The check is shown a parser that
drops the row and has to fail.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.aruba_aoscx import parse as aoscx_parse
from netcanon.migration.codecs.cisco_iosxr import parse as iosxr_parse
from netcanon.migration.codecs.fortigate_cli import parse as fortios_parse
from netcanon.migration.codecs.mikrotik_routeros import parse as routeros_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import parse as vyos_parse
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: label -> (codec, the source without the line, the source with it,
#: the value the line states, the LAG, the words the row begins with).
_CASES = {
    "aruba_aoscx": (
        "aruba_aoscx",
        "hostname c1\n"
        "interface lag 1\n    no shutdown\n    lacp mode active\n"
        "interface 1/1/1\n    no shutdown\n    lag 1\n",
        "hostname c1\n"
        "interface lag 1\n    no shutdown\n    lacp mode active\n"
        "    hash l4-src-dst\n"
        "interface 1/1/1\n    no shutdown\n    lag 1\n",
        "l4-src-dst", "lag 1", "interface hash",
    ),
    "cisco_iosxr": (
        "cisco_iosxr",
        "hostname x1\n"
        "interface Bundle-Ether1\n!\n"
        "interface GigabitEthernet0/0/0/1\n bundle id 1 mode active\n!\n",
        "hostname x1\n"
        "interface Bundle-Ether1\n bundle load-balancing hash src-ip\n!\n"
        "interface GigabitEthernet0/0/0/1\n bundle id 1 mode active\n!\n",
        "src-ip", "Bundle-Ether1", "interface bundle load-balancing hash",
    ),
    "fortigate_cli": (
        "fortigate_cli",
        "config system interface\n"
        "    edit \"agg1\"\n        set vdom \"root\"\n"
        "        set type aggregate\n        set member \"port1\" \"port2\"\n"
        "    next\nend\n",
        "config system interface\n"
        "    edit \"agg1\"\n        set vdom \"root\"\n"
        "        set type aggregate\n        set member \"port1\" \"port2\"\n"
        "        set algorithm L4\n"
        "    next\nend\n",
        "L4", "agg1", "config system interface / set algorithm",
    ),
    "mikrotik_routeros": (
        "mikrotik_routeros",
        "/interface bonding\n"
        "add name=bond1 slaves=ether1,ether2 mode=802.3ad\n",
        "/interface bonding\n"
        "add name=bond1 slaves=ether1,ether2 mode=802.3ad "
        "transmit-hash-policy=layer-3-and-4\n",
        "layer-3-and-4", "bond1", "/interface bonding transmit-hash-policy",
    ),
    "vyos": (
        "vyos",
        "interfaces {\n    bonding bond1 {\n"
        "        member {\n            interface eth1\n        }\n"
        "        mode 802.3ad\n    }\n}\n",
        "interfaces {\n    bonding bond1 {\n"
        "        hash-policy layer3+4\n"
        "        member {\n            interface eth1\n        }\n"
        "        mode 802.3ad\n    }\n}\n",
        "layer3+4", "bond1", "interfaces bonding hash-policy",
    ),
    "vyos (set form)": (
        "vyos",
        "set interfaces bonding bond1 member interface 'eth1'\n"
        "set interfaces bonding bond1 mode '802.3ad'\n",
        "set interfaces bonding bond1 hash-policy 'layer3+4'\n"
        "set interfaces bonding bond1 member interface 'eth1'\n"
        "set interfaces bonding bond1 mode '802.3ad'\n",
        "layer3+4", "bond1", "interfaces bonding hash-policy",
    ),
}


def _said(rows: list[str], lag: str, head: str) -> list[str]:
    """The rows that say the hash line of *lag*."""
    return [r for r in rows if r.startswith(f"{head}: ") and f"({lag}" in r]


def _what_is_wrong(label: str) -> str | None:
    """Why the parser of *label* does not say the line, or ``None``."""
    codec, plain, hashed, value, lag, head = _CASES[label]
    before = get_codec(codec).parse(plain)
    after = get_codec(codec).parse(hashed)
    if [g.name for g in before.lags] != [lag] or [g.name for g in after.lags] != [lag]:
        return f"the LAG is not read alike: {before.lags} / {after.lags}"
    if _said(before.dropped_tier3_sections, lag, head):
        return "a row says a line the source does not hold"
    added = [r for r in after.dropped_tier3_sections if r not in before.dropped_tier3_sections]
    if len(added) != 1 or not _said(added, lag, head):
        return f"the line is not said in one row: {added}"
    if value in added[0]:
        return f"the row holds the value: {added[0]}"
    return None


@pytest.mark.parametrize("label", sorted(_CASES))
def test_the_parser_says_the_hash_line(label):
    assert _what_is_wrong(label) is None


@pytest.mark.parametrize("label", sorted(_CASES))
def test_the_job_says_it(label):
    codec, _plain, hashed, _value, lag, head = _CASES[label]
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec("arista_eos"), hashed,
        port_rename_map={}, devices_known=False,
    )
    assert _said(job.dropped_tier3_sections, lag, head), job.dropped_tier3_sections


def test_a_row_names_a_few_and_counts_them_all():
    text = "/interface bonding\n" + "".join(
        f"add name=bond{n} slaves=ether{2 * n},ether{2 * n + 1} mode=802.3ad "
        "transmit-hash-policy=layer-2-and-3\n"
        for n in range(1, 6)
    )
    rows = [
        r for r in get_codec("mikrotik_routeros").parse(text).dropped_tier3_sections
        if r.startswith("/interface bonding transmit-hash-policy: ")
    ]
    assert len(rows) == 1, rows
    assert "5 LAG(s) (bond1, bond2, bond3, ...)" in rows[0], rows[0]
    assert "bond4" not in rows[0] and "layer-2-and-3" not in rows[0]


def test_a_sub_interface_of_a_bundle_is_no_lag_that_hashes():
    text = (
        "hostname x1\n"
        "interface Bundle-Ether1\n!\n"
        "interface Bundle-Ether1.10\n bundle load-balancing hash src-ip\n!\n"
        "interface GigabitEthernet0/0/0/1\n bundle id 1 mode active\n!\n"
    )
    rows = get_codec("cisco_iosxr").parse(text).dropped_tier3_sections
    assert not [r for r in rows if "load-balancing hash" in r], rows


def _drops_the_row(monkeypatch, codec: str) -> None:
    """Put back a parser that reads past the line and says nothing."""
    if codec == "aruba_aoscx":
        monkeypatch.delitem(aoscx_parse._NOT_READ, "hash")
        return
    module = {
        "cisco_iosxr": iosxr_parse,
        "fortigate_cli": fortios_parse,
        "mikrotik_routeros": routeros_parse,
        "vyos": vyos_parse,
    }[codec]
    monkeypatch.setattr(module, "hash_not_read_row", lambda head, lags: "")


@pytest.mark.parametrize("label", sorted(_CASES))
def test_the_check_fails_where_the_parser_drops_the_row(monkeypatch, label):
    _drops_the_row(monkeypatch, _CASES[label][0])
    assert _what_is_wrong(label) is not None
