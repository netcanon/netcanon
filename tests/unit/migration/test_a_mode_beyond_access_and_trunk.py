"""A Q-in-Q port and a port that negotiates keep their mode.

The tree held a port's mode as ``access`` or ``trunk``, and an IOS-XE,
NX-OS or EOS port in another mode was named in a row of the job's
Tier-3 sections and written in no mode: a Q-in-Q port
(``switchport mode dot1q-tunnel``, whose access VLAN is its outer VLAN)
lost that VLAN on most targets, NX-OS itself among them, and an IOS-XE
port that negotiates whether it is a trunk (``switchport mode dynamic
auto`` or ``dynamic desirable``) came back from IOS-XE in no mode.

The tree now holds those three modes
(``codecs/_helpers.py``, ``SWITCHPORT_MODES``).  Each parser reads the
ones its platform has; each target writes the mode in its own words,
or a review line that holds the job, or -- where its matrix declares
the switchport mode ``unsupported`` -- says so in its validation
report.  What each target does is typed here by hand, compared for
equality with what is measured, and read from the output as text and
with the target's own parser.  A mode the tree does not hold
(``private-vlan host``, ``fex-fabric``, ``tap``) is still named in a
row (``test_a_mode_the_tree_does_not_hold.py``).
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs import _helpers
from netcanon.migration.codecs._helpers import SWITCHPORT_MODES, a_mode_read
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: Each parser that reads ``switchport mode``: the header of its port,
#: the indent of a line under it, and the modes beyond access and trunk
#: its platform has, by hand (Cisco's ``switchport mode`` pages for the
#: Catalyst 9300 and the Nexus 9000, and Arista's EOS manual).
_SOURCES = {
    "cisco_iosxe_cli": (
        "interface GigabitEthernet1/0/1", " ",
        ("dot1q-tunnel", "dynamic auto", "dynamic desirable"),
    ),
    "cisco_nxos": ("interface Ethernet1/1", "  ", ("dot1q-tunnel",)),
    "arista_eos": ("interface Ethernet1", "   ", ("dot1q-tunnel",)),
}

_TARGETS = sorted(
    c if isinstance(c, str) else c.codec_id for c in list_public_codecs()
)

#: The targets that write each mode, in the words of the source.
_WRITE = {
    "dot1q-tunnel": {"cisco_iosxe_cli", "cisco_nxos", "arista_eos"},
    "dynamic auto": {"cisco_iosxe_cli"},
    "dynamic desirable": {"cisco_iosxe_cli"},
}

#: The targets whose matrix declares the switchport mode
#: ``unsupported``: their validation report lists it, whatever the mode.
_REPORT = {
    "cisco_iosxe", "cisco_iosxr", "fortigate_cli", "mikrotik_routeros",
    "opnsense", "vyos",
}

#: Every other target writes a review line.
_REVIEW = {
    mode: set(_TARGETS) - written - _REPORT for mode, written in _WRITE.items()
}

_CASES = [
    (codec, mode, target)
    for codec, (_h, _i, modes) in _SOURCES.items()
    for mode in modes
    for target in _TARGETS
]

_OUTER = 100


def _config(codec: str, *body: str) -> str:
    header, ind, _modes = _SOURCES[codec]
    lines = [
        "hostname sw1", "!", f"vlan {_OUTER}", f"{ind}name outer", "!",
        header, f"{ind}switchport", *(f"{ind}{line}" for line in body), "!",
        "end", "",
    ]
    return "\n".join(lines)


def _port(codec: str) -> str:
    return _SOURCES[codec][0].split(" ", 1)[1]


def _job(codec: str, mode: str, target: str):
    text = _config(codec, f"switchport mode {mode}", f"switchport access vlan {_OUTER}")
    # AOS-S has no name for an NX-OS or EOS port of its own: an entry
    # gives it one, as an operator's would.
    names = {_port(codec): "1"} if target == "aruba_aoss" else {}
    return run_plan_with_checked_names(
        get_codec(codec), get_codec(target), text, port_rename_map=names,
    )


def _mode_lines(text: str, mode: str) -> list[str]:
    return re.findall(rf"(?m)^[^\S\n]*switchport mode {re.escape(mode)}[^\S\n]*$", text)


def test_the_hand_typed_table_is_the_products() -> None:
    assert {
        codec: set(modes) - {"access", "trunk"}
        for codec, modes in SWITCHPORT_MODES.items()
    } == {codec: set(modes) for codec, (_h, _i, modes) in _SOURCES.items()}
    assert {
        codec for mode, targets in _WRITE.items() for codec in targets
    } == set(SWITCHPORT_MODES)


@pytest.mark.parametrize(
    ("codec", "mode"),
    [(codec, mode) for codec, (_h, _i, modes) in _SOURCES.items() for mode in modes],
)
@pytest.mark.parametrize("mode_first", [True, False])
def test_the_parser_holds_the_mode(codec: str, mode: str, mode_first: bool) -> None:
    body = [f"switchport mode {mode}", f"switchport access vlan {_OUTER}"]
    if not mode_first:
        body.reverse()
    tree = get_codec(codec).parse(_config(codec, *body))
    port = next(i for i in tree.interfaces if i.name == _port(codec))
    assert port.switchport_mode == mode
    assert port.access_vlan == _OUTER
    assert not [r for r in tree.dropped_tier3_sections if r.startswith("switchport mode:")]


@pytest.mark.parametrize(("codec", "mode", "target"), _CASES)
def test_each_target_writes_the_mode_says_it_or_reports_it(
    codec: str, mode: str, target: str,
) -> None:
    job = _job(codec, mode, target)
    out = job.rendered or ""
    reviews = [
        line for line in out.splitlines()
        if "review" in line and f"switchport mode {mode} in the source" in line
    ]
    warned = [
        w for w in job.warnings or []
        if w.startswith("Review: ") and f"switchport mode {mode} in the source" in w
    ]
    reported = [
        p.path for p in job.validation.unsupported_paths
        if p.path == "/interfaces/interface/switchport-mode"
    ] if job.validation else []
    if target in _WRITE[mode]:
        assert job.status.value == "completed", job.error
        assert len(_mode_lines(out, mode)) == 1, out
        # The target's own parser reads the port back in the mode, with
        # its outer VLAN.
        back = get_codec(target).parse(out)
        ports = [i for i in back.interfaces if i.switchport_mode == mode]
        assert len(ports) == 1, [(i.name, i.switchport_mode) for i in back.interfaces]
        assert ports[0].access_vlan == _OUTER
        assert not reviews and not warned and not reported
    elif target in _REVIEW[mode]:
        assert job.status.value == "partial"
        assert len(reviews) == 1, out
        assert len(warned) == 1, job.warnings
        assert not _mode_lines(out, mode)
        assert not reported
    else:
        assert target in _REPORT
        assert job.status.value == "partial"
        assert reported, job.validation
        assert not _mode_lines(out, mode)


def test_without_the_review_line_the_job_says_nothing_of_the_mode(monkeypatch) -> None:
    """The review line is what holds the job: with it taken out, an OS10
    job of a Q-in-Q port says ``completed`` and nothing of the mode
    (the defect it is for)."""
    from netcanon.migration.codecs.dell_os10 import render

    monkeypatch.setattr(render, "a_mode_not_written", lambda codec, mode: False)
    job = _job("cisco_iosxe_cli", "dot1q-tunnel", "dell_os10")
    said = " ".join([*job.dropped_tier3_sections, *(job.warnings or []), job.error or ""])
    assert "dot1q-tunnel" not in said
    assert "dot1q-tunnel" not in (job.rendered or "")
    assert job.status.value == "completed"


@pytest.mark.parametrize(("codec", "text", "read"), [
    ("cisco_iosxe_cli", "dynamic  Auto", "dynamic auto"),
    ("cisco_iosxe_cli", "dynamic", None),
    ("cisco_iosxe_cli", "dot1q-tunnel extra", None),
    ("cisco_iosxe_cli", "trunk extra", "trunk"),
    ("cisco_nxos", "dynamic auto", None),
    ("arista_eos", "dynamic desirable", None),
    ("arista_eos", "DOT1Q-TUNNEL", "dot1q-tunnel"),
    ("aruba_aoscx", "dot1q-tunnel", None),
    ("cisco_nxos", "", None),
])
def test_what_a_mode_line_is_read_as(codec: str, text: str, read: str | None) -> None:
    assert a_mode_read(codec, text) == read


def test_the_review_line_names_what_is_not_written() -> None:
    port = get_codec("cisco_iosxe_cli").parse(
        _config("cisco_iosxe_cli", "switchport mode dot1q-tunnel", f"switchport access vlan {_OUTER}"),
    ).interfaces[0]
    words = _helpers.mode_not_written_review("OS10", port, "ethernet1/1/1")
    assert words == (
        "ethernet1/1/1 is in switchport mode dot1q-tunnel in the source (a "
        f"Q-in-Q port, outer VLAN {_OUTER}), which this OS10 output has no "
        f"line for: the port is written in no mode, and VLAN {_OUTER} is not "
        "written for it; check what it is to carry"
    )
