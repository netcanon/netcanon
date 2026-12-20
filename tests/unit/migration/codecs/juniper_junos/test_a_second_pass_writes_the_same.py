"""A Junos config read and written, then read and written again, is
written the same the second time.

Two records were made in an order the output did not keep.  A unit a
routing instance names and no ``set interfaces`` line makes was added
after every interface, and written after them; read back, it was among
its device's units, where every interface the parser makes is (in the
order of their names), so that the second pass wrote its lines
elsewhere.  And the LAGs were in the order each was first named, which
is a port's line as often as the LAG's own; the output writes ports in
the order of THEIR names, so the LAGs read back came in another order.
Both are now in the order of their names.  Nothing else moves: the
same lines, in a stable order, which a second sanitise or a config
kept under version control no longer shows as a change.

What a second pass is allowed to leave out is what the first left
out and said: an account with no password is not written, and the
comment line that says so has no record to be written from the second
time; and a login class the config defines is not written, and the
comment line above an account in it has no definition to be written
from the second time.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent
from netcanon.migration.codecs.registry import get_codec

FIXTURES = Path(__file__).resolve().parents[4] / "fixtures"
JUNOS = "juniper_junos"

COMMITTED = sorted(
    p.relative_to(FIXTURES).as_posix()
    for p in [
        *(FIXTURES / "real" / "junos").glob("*.set"),
        *(FIXTURES / "synthetic" / "juniper_junos").glob("*.set"),
    ]
)

#: The comment line the renderer writes for an account it leaves out
#: (no password was read for it): the second pass has no such account.
#: And the one above an account in a class the config defines: the
#: second pass has no definition of the class.
_LEFT_OUT = re.compile(
    r'^# user "[^"]*" -- review: '
    r'(?:no password |the role "[^"]*" is defined by the source config)'
)

#: A routing instance names a loopback unit no ``set interfaces`` line
#: makes, and the device has units on either side of it.
_A_STUB = """\
set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.1/24
set interfaces lo0 unit 2 family inet address 198.51.100.2/32
set interfaces lo0 unit 30 family inet address 198.51.100.30/32
set interfaces st0 unit 100 family inet
set routing-instances BLUE instance-type virtual-router
set routing-instances BLUE interface lo0.20
"""

#: The port of ``ae1`` is named before the port of ``ae0``, and both
#: before either LAG's own line.
_TWO_LAGS = """\
set chassis aggregated-devices ethernet device-count 2
set interfaces ge-0/0/0 ether-options 802.3ad ae1
set interfaces ge-0/0/1 ether-options 802.3ad ae0
set interfaces ae0 aggregated-ether-options lacp active
set interfaces ae1 aggregated-ether-options lacp active
set interfaces ae0 unit 0 family inet address 192.0.2.1/31
set interfaces ae1 unit 0 family inet address 192.0.2.3/31
"""


def _parse(text: str) -> CanonicalIntent:
    return get_codec(JUNOS).parse(text)


def _second_pass_problems(tree: CanonicalIntent) -> list[str]:
    """The lines the second pass writes otherwise than the first, but
    for the comment lines of what the first left out."""
    codec = get_codec(JUNOS)
    first = codec.render(tree)
    second = codec.render(codec.parse(first))
    kept = [line for line in first.splitlines() if not _LEFT_OUT.match(line)]
    if second.splitlines() == kept:
        return []
    return [
        f"line {n}: {a!r} then {b!r}"
        for n, (a, b) in enumerate(zip(kept, second.splitlines(), strict=False))
        if a != b
    ] or [f"{len(kept)} lines then {len(second.splitlines())}"]


@pytest.mark.parametrize("path", COMMITTED)
def test_a_committed_input_is_written_the_same_twice(path: str) -> None:
    text = (FIXTURES / path).read_text(encoding="utf-8")
    assert _second_pass_problems(_parse(text)) == []


def test_the_inputs_are_there() -> None:
    assert len(COMMITTED) > 5
    assert "real/junos/jnprautomate_mnha_vsrx_a_junos.set" in COMMITTED
    assert "real/junos/ksator_labmgmt_qfx5100_junos173.set" in COMMITTED


def test_a_unit_an_instance_names_is_among_its_devices_units() -> None:
    tree = _parse(_A_STUB)
    names = [i.name for i in tree.interfaces]
    assert names == ["ge-0/0/0", "lo0.2", "lo0.20", "lo0.30", "st0.100"]
    assert next(i for i in tree.interfaces if i.name == "lo0.20").vrf == "BLUE"
    assert _second_pass_problems(tree) == []


def test_the_lags_are_in_the_order_of_their_names() -> None:
    tree = _parse(_TWO_LAGS)
    assert [lag.name for lag in tree.lags] == ["ae0", "ae1"]
    assert {lag.name: lag.members for lag in tree.lags} == {
        "ae0": ["ge-0/0/1"], "ae1": ["ge-0/0/0"],
    }
    assert _second_pass_problems(tree) == []


def test_the_lags_sort_as_numbers() -> None:
    text = "".join(
        f"set interfaces ge-0/0/{n} ether-options 802.3ad ae{lag}\n"
        for n, lag in enumerate([111, 201, 2, 10, 1])
    )
    assert [lag.name for lag in _parse(text).lags] == ["ae1", "ae2", "ae10", "ae111", "ae201"]


# The check is handed each defect it is for.

def _stub_last(tree: CanonicalIntent, name: str) -> CanonicalIntent:
    stub = next(i for i in tree.interfaces if i.name == name)
    tree.interfaces.remove(stub)
    tree.interfaces.append(stub)
    return tree


def test_the_check_sees_a_stub_written_last() -> None:
    """As the parser had it: the unit after every interface."""
    assert _second_pass_problems(_stub_last(_parse(_A_STUB), "lo0.20")) != []
    mnha = (FIXTURES / "real/junos/jnprautomate_mnha_vsrx_a_junos.set").read_text(encoding="utf-8")
    tree = _parse(mnha)
    names = [i.name for i in tree.interfaces]
    assert names.index("lo0.20") == names.index("lo0.10") + 1
    assert _second_pass_problems(_stub_last(tree, "lo0.20")) != []


def test_the_check_sees_lags_in_another_order() -> None:
    """As the parser had it for the QFX5100 configuration, read from
    its own output: ``ae1`` first."""
    qfx = (FIXTURES / "real/junos/ksator_labmgmt_qfx5100_junos173.set").read_text(encoding="utf-8")
    tree = _parse(qfx)
    assert [lag.name for lag in tree.lags] == ["ae0", "ae1"]
    tree.lags.reverse()
    assert _second_pass_problems(tree) != []
