"""A FortiOS switch connects ports, and no output does: a row names the
switch and the ports, and the job is ``partial``.

The three tables are those of Fortinet's CLI Reference: a software
switch (``config system switch-interface``, ``set member``), a hardware
switch (``config system virtual-switch``, ``config port``) and a virtual
wire pair (``config system virtual-wire-pair``, ``set member``).  No
committed input has a filled one, so every text here is typed.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

HOLDS = "the job is partial for this"

#: Two routed ports named as FortiOS names its own, so that no job is
#: ``partial`` for a name.
_INTERFACES = """\
config system interface
    edit "port1"
        set ip 192.0.2.1 255.255.255.0
        set type physical
    next
    edit "port3"
        set type physical
    next
    edit "port4"
        set type physical
    next
end
"""


def _table(path: str, *entries: str) -> str:
    return f"config system {path}\n{''.join(entries)}end\n"


def _members(name: str, *ports: str, more: str = "") -> str:
    listed = " ".join(f'"{port}"' for port in ports)
    return f'    edit "{name}"\n        set member {listed}\n{more}    next\n'


def _ports(name: str, *ports: str, off: str = "") -> str:
    """The nested form of a hardware switch; *off* is a port that its
    entry in the switch puts down."""
    listed = "".join(
        f'            edit "{port}"\n'
        + ("                set status down\n" if port == off else "")
        + "            next\n"
        for port in ports
    )
    return (
        f'    edit "{name}"\n        set physical-switch "sw0"\n'
        f"        config port\n{listed}        end\n    next\n"
    )


SOFTWARE = _table("switch-interface", _members("sw", "port3", "port4"))
HARDWARE = _table("virtual-switch", _ports("sw", "port3", "port4"))
WIRE_PAIR = _table("virtual-wire-pair", _members("sw", "port3", "port4"))
EACH = pytest.mark.parametrize(
    ("path", "text"),
    [("switch-interface", SOFTWARE), ("virtual-switch", HARDWARE), ("virtual-wire-pair", WIRE_PAIR)],
    ids=["software", "hardware", "wire pair"],
)


def _rows(text: str) -> list[str]:
    """The rows that hold a job, of *text* after the interfaces."""
    tree = get_codec("fortigate_cli").parse(_INTERFACES + text)
    return [row for row in tree.dropped_tier3_sections if row.endswith(HOLDS)]


def _job(text: str, target: str = "fortigate_cli"):
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), _INTERFACES + text, port_rename_map={},
    )


@EACH
def test_a_switch_and_its_ports(path: str, text: str) -> None:
    (row,) = _rows(text)
    assert row.startswith(f"config system {path} sw: it connects port3, port4, ")
    assert "the connection alone" not in row


@pytest.mark.parametrize("target", list_public_codecs())
@EACH
def test_the_job_is_partial_onto_every_target(path: str, text: str, target: str) -> None:
    job = _job(text, target)
    assert job.status.value == "partial"
    assert job.untranslated_ports == []


@pytest.mark.parametrize("target", ["fortigate_cli", "arista_eos"])
def test_the_job_of_a_config_without_one(target: str) -> None:
    """The other side: what is partial above is partial for its row."""
    assert _job("", target).status.value == "completed"


@pytest.mark.parametrize("text", [SOFTWARE, HARDWARE], ids=["software", "hardware"])
def test_the_switchs_own_address_is_in_the_output(text: str) -> None:
    """The address stands on the interface of the switch's name: it is
    in the output, and the row says that the connection alone is not."""
    own = (
        'config system interface\n    edit "sw"\n'
        "        set ip 198.51.100.1 255.255.255.0\n    next\nend\n"
    )
    job = _job(own + text)
    assert "198.51.100.1" in job.rendered
    (row,) = [r for r in job.dropped_tier3_sections if r.endswith(HOLDS)]
    assert "this row is about the connection alone" in row


def test_two_switches_are_two_rows() -> None:
    rows = _rows(_table(
        "switch-interface", _members("a", "port3"), _members("b", "port4", more="        set type hub\n"),
    ))
    assert [row.split(",")[0] for row in rows] == [
        "config system switch-interface a: it connects port3",
        "config system switch-interface b: it connects port4",
    ]


def test_an_entry_met_again() -> None:
    """``set member`` states the whole list, so the later one holds."""
    (row,) = _rows(SOFTWARE + _table("switch-interface", _members("sw", "port4")))
    assert "it connects port4, " in row


@pytest.mark.parametrize("text", [
    # The switch's own interface is down.
    'config system interface\n    edit "sw"\n        set status down\n    next\nend\n' + SOFTWARE,
    # It has no port.
    _table("switch-interface", '    edit "sw"\n        set vdom "root"\n    next\n'),
    _table("virtual-switch", _ports("sw")),
    _table("virtual-switch"),
], ids=["down", "no member", "no port", "no entry"])
def test_what_says_nothing(text: str) -> None:
    assert _rows(text) == []


@pytest.mark.parametrize("text", [
    'config system interface\n    edit "port3"\n        set status down\n    next\nend\n' + SOFTWARE,
    'config system interface\n    edit "port3"\n        set status down\n    next\nend\n' + HARDWARE,
    _table("virtual-switch", _ports("sw", "port3", "port4", off="port3")),
], ids=["software", "hardware", "in the switch's entry"])
def test_a_port_that_is_down_is_not_named(text: str) -> None:
    (row,) = _rows(text)
    assert "it connects port4, " in row
    assert "port3" not in row


def _status(name: str, *states: str) -> str:
    """One block of the interface table for each of *states*; an empty
    one states no status."""
    return "".join(_table("interface", (
        f'    edit "{name}"\n' + (f"        set status {state}\n" if state else "") + "    next\n"
    )) for state in states)


@pytest.mark.parametrize(("states", "named"), [
    (("down", "up"), True),
    (("up", "down"), False),
    (("down", ""), False),
    (("down", "up", ""), True),
], ids=["down then up", "up then down", "down then none", "down, up, none"])
@pytest.mark.parametrize("text", [SOFTWARE, HARDWARE], ids=["software", "hardware"])
def test_the_later_status_holds(text: str, states: tuple[str, ...], named: bool) -> None:
    """Of a port, and of the switch's own interface; a block that states
    none changes nothing, and the switch may stand before or after."""
    port = _status("port3", *states)
    for config in (port + text, text + port):
        (row,) = _rows(config)
        assert ("port3" in row) is named
        assert "port4" in row
    own = _status("sw", *states)
    for config in (own + text, text + own):
        assert len(_rows(config)) == int(named)


@pytest.mark.parametrize(("first", "second", "named"), [
    ("port3", "", True), ("", "port3", False),
], ids=["down then up", "up then down"])
def test_the_later_status_in_the_switchs_entry_holds(first: str, second: str, named: bool) -> None:
    entries = [
        _ports("sw", "port3", "port4", off=off).replace(
            'edit "port3"\n            next', 'edit "port3"\n                set status up\n            next',
        )
        for off in (first, second)
    ]
    (row,) = _rows("".join(_table("virtual-switch", entry) for entry in entries))
    assert ("port3" in row) is named


def test_two_switches_of_one_name_in_two_vdoms() -> None:
    """A config with VDOMs is refused, so one name is one switch."""
    text = "".join(f"config vdom\nedit {name}\n{SOFTWARE}next\nend\n" for name in ("a", "b"))
    with pytest.raises(ParseError, match="VDOM"):
        get_codec("fortigate_cli").parse(text)


def test_the_rows_are_bounded() -> None:
    more = 7
    rows = _rows(_table("switch-interface", *(
        _members(f"s{n}", "port3") for n in range(LEFT_OUT_ROWS_SHOWN + more)
    )))
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert f"{more} more bridge(s)" in rows[-1]


def test_a_name_that_is_no_name_is_not_shown() -> None:
    (row,) = _rows(_table("switch-interface", _members("<b>x</b>", "port3")))
    assert "<b>" not in row
    assert "(a name not shown)" in row
