"""A port in a mode the tree does not hold is said, on every target.

The tree holds a port's mode as ``access`` or ``trunk``
(``CanonicalInterface.switchport_mode``), and as ``dot1q-tunnel`` or
``dynamic auto|desirable`` where the parser's platform has them
(``test_a_mode_beyond_access_and_trunk.py``).  The IOS-XE CLI, NX-OS
and EOS parsers read a ``switchport mode`` line of another mode --
IOS-XE ``private-vlan host``, NX-OS ``fex-fabric``, EOS ``tap`` or
``tool`` -- and up to 0.8.2 the port came out in no mode, and on most
targets in no VLAN, in a job that said ``completed`` and nothing of the
mode: an IOS-XE or NX-OS Q-in-Q port lost its outer VLAN on eleven of
the thirteen targets, NX-OS itself among them, and an EOS one was an
access port.  No committed input has such a port, so no check that
reads the inputs met one.

Each parser now names such ports in one row of
``dropped_tier3_sections`` (:class:`.._helpers.ModesNotHeld`): a few
named with their modes, the rest counted, nothing of a mode quoted
that is not a word.  The mode itself is still not translated; the row
says what the parser makes of the port.  The tree is not changed: the
IOS-XE parser's mode word keeps ``vlan dot1q tag native`` from being
written, and the EOS parser reads such a port as one that states no
mode, as before.
"""
from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs._helpers import NAMES_SHOWN, ModesNotHeld, switchport_modes
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: Each parser that reads ``switchport mode``: the header of port *n*,
#: the indent of a line under it, and modes of its platform the tree
#: does not hold.
_SOURCES = {
    "cisco_iosxe_cli": (
        "interface GigabitEthernet1/0/{n}", " ",
        ("private-vlan host", "private-vlan promiscuous", "dynamic"),
    ),
    "cisco_nxos": (
        "interface Ethernet1/{n}", "  ",
        ("fex-fabric", "private-vlan host", "dynamic auto"),
    ),
    "arista_eos": (
        "interface Ethernet{n}", "   ",
        ("tap", "tool", "dynamic desirable"),
    ),
}

_CASES = [(codec, mode) for codec, (_h, _i, modes) in _SOURCES.items() for mode in modes]

_TARGETS = sorted(
    c if isinstance(c, str) else c.codec_id for c in list_public_codecs()
)


def _port(codec: str, n: int) -> str:
    return _SOURCES[codec][0].format(n=n).split(" ", 1)[1]


def _config(codec: str, *ports: tuple[str, ...]) -> str:
    """A config of VLANs 10 and 20 and one port for each tuple of
    lines in *ports* (the first is port 1)."""
    header, ind, _modes = _SOURCES[codec]
    lines = ["hostname sw1", "!"]
    for vid, name in ((10, "users"), (20, "more")):
        lines += [f"vlan {vid}", f"{ind}name {name}", "!"]
    for n, body in enumerate(ports, start=1):
        lines.append(header.format(n=n))
        lines.append(f"{ind}switchport")
        lines += [f"{ind}{line}" for line in body]
        lines.append("!")
    return "\n".join([*lines, "end", ""])


def _rows(tree_or_job) -> list[str]:
    return [r for r in tree_or_job.dropped_tier3_sections if r.startswith("switchport mode:")]


@pytest.mark.parametrize(("codec", "mode"), _CASES)
def test_a_mode_the_tree_does_not_hold_is_said(codec: str, mode: str) -> None:
    tree = get_codec(codec).parse(
        _config(codec, (f"switchport mode {mode}", "switchport access vlan 10")),
    )
    rows = _rows(tree)
    assert len(rows) == 1, tree.dropped_tier3_sections
    assert f"({_port(codec, 1)} {mode})" in rows[0]
    assert "1 port(s)" in rows[0]
    assert "the mode is not translated" in rows[0]
    # The port is in force: a section that is not translated, not a
    # statement the device holds and does not run.
    assert not is_left_out_row(rows[0])


@pytest.mark.parametrize(
    ("codec", "mode"),
    [(codec, mode) for codec in sorted(_SOURCES) for mode in sorted(switchport_modes(codec))],
)
def test_a_mode_the_tree_holds_is_not_said(codec: str, mode: str) -> None:
    tree = get_codec(codec).parse(_config(codec, (f"switchport mode {mode}",)))
    assert _rows(tree) == []


@pytest.mark.parametrize("codec", sorted(_SOURCES))
def test_the_mode_line_met_last_stands(codec: str) -> None:
    other = _SOURCES[codec][2][0]
    tree = get_codec(codec).parse(_config(
        codec,
        (f"switchport mode {other}", "switchport mode access"),
        ("switchport mode trunk", f"switchport mode {other}"),
    ))
    rows = _rows(tree)
    assert len(rows) == 1
    assert f"({_port(codec, 2)} {other})" in rows[0]
    assert _port(codec, 1) + " " not in rows[0]


@pytest.mark.parametrize("codec", sorted(_SOURCES))
def test_one_row_however_many_ports(codec: str) -> None:
    many = NAMES_SHOWN * 3
    other = _SOURCES[codec][2][0]
    tree = get_codec(codec).parse(
        _config(codec, *[(f"switchport mode {other}",)] * many),
    )
    rows = _rows(tree)
    assert len(rows) == 1
    assert f"{many} port(s)" in rows[0]
    assert f"and {many - NAMES_SHOWN} more" in rows[0]


@pytest.mark.parametrize("codec", sorted(_SOURCES))
@pytest.mark.parametrize("text", ["s3cr=t", "x" * 40, "dot1q-tunnel extra-words beyond"])
def test_a_mode_that_is_not_a_word_is_not_quoted(codec: str, text: str) -> None:
    tree = get_codec(codec).parse(_config(codec, (f"switchport mode {text}",)))
    rows = _rows(tree)
    assert len(rows) == 1
    if text.startswith("dot1q-tunnel"):
        # A mode is named by its first two words, never more.
        assert "dot1q-tunnel extra-words)" in rows[0]
        assert "beyond" not in rows[0]
    else:
        assert "(a mode)" in rows[0]
        assert text not in rows[0]


@pytest.mark.parametrize("codec", sorted(_SOURCES))
@pytest.mark.parametrize("target", _TARGETS)
def test_the_row_reaches_every_target(codec: str, target: str) -> None:
    other = _SOURCES[codec][2][0]
    text = _config(codec, (f"switchport mode {other}", "switchport access vlan 10"))
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec(target), text, port_rename_map={},
    )
    assert len(_rows(job)) == 1, job.dropped_tier3_sections
    # What the row says: the mode is not translated.  No target writes
    # the mode as the source states it.
    assert other not in (job.rendered or "")


def test_without_the_row_the_job_says_nothing_of_the_mode(monkeypatch) -> None:
    """The row is the one place the job says it: with it taken out,
    nothing in the job names the mode (the defect the row is for)."""
    monkeypatch.setattr(ModesNotHeld, "rows", lambda self: [])
    text = _config(
        "cisco_iosxe_cli", ("switchport mode private-vlan host", "switchport access vlan 10"),
    )
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("juniper_junos"), text,
        port_rename_map={},
    )
    said = " ".join([*job.dropped_tier3_sections, *(job.warnings or []), job.error or ""])
    assert "private-vlan" not in said
    assert job.status.value == "completed"


@pytest.mark.parametrize("codec", ["cisco_iosxe_cli", "cisco_nxos"])
def test_the_cisco_parsers_keep_the_word(codec: str) -> None:
    """The IOS-XE and NX-OS trees keep the mode's word, as before: the
    IOS-XE renderer reads it to keep ``vlan dot1q tag native`` off a
    switch with such a port."""
    tree = get_codec(codec).parse(_config(codec, ("switchport mode private-vlan host",)))
    port = next(i for i in tree.interfaces if i.name == _port(codec, 1))
    assert port.switchport_mode == "private-vlan"
    assert "written in no mode" in _rows(tree)[0]


@pytest.mark.parametrize(("lines", "mode"), [
    (("switchport mode tap", "switchport access vlan 10"), "access"),
    (("switchport access vlan 10", "switchport mode tap"), "access"),
    (("switchport mode tap",), None),
])
def test_eos_reads_the_port_without_its_mode_line(lines: tuple[str, ...], mode: str | None) -> None:
    """What the EOS row says: the port is read as one that states no
    mode, an access port where it states an access VLAN."""
    tree = get_codec("arista_eos").parse(_config("arista_eos", lines))
    port = next(i for i in tree.interfaces if i.name == "Ethernet1")
    assert port.switchport_mode == mode
    assert "read without its mode line" in _rows(tree)[0]


def test_the_record_by_itself() -> None:
    modes = ModesNotHeld("as stated")
    assert modes.rows() == []
    modes.mode_line("Gi1", "dynamic auto")
    modes.mode_line("Gi2", "access")
    modes.mode_line("Gi3", "trunk")
    modes.mode_line("Gi3", "private-vlan host")
    modes.mode_line("Gi1", "trunk")
    modes.not_held("Gi4", "Tap")
    assert modes.rows() == [
        "switchport mode: 2 port(s) (Gi3 private-vlan host, Gi4 tap) in a "
        "mode the tree does not hold (it holds access and trunk): the mode "
        "is not translated; as stated"
    ]
