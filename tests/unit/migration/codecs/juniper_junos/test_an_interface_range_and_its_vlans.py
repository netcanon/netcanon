"""
The mode, the VLANs and the native VLAN a Junos ``interface-range``
gives its ports.

They were not read: a port whose VLANs only its range states came out
in none.  The oracle is a config typed port by port: a range's ports
are in the tree, and in the output of every target, what the same
statements on each port make of them.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface
from netcanon.migration.codecs.juniper_junos.interface_ranges import ACCESS_PORT, NO_SWITCHPORT, OWN_VLANS
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.limits import LimitExceeded
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_HEAD = (
    "set system host-name fakeHost\nset vlans users vlan-id 10\nset vlans voice vlan-id 20\n"
    "set vlans guests vlan-id 30\nset vlans spare vlan-id 40\n"
)
_A = "set interfaces interface-range fakeRange "
_B = "set interfaces interface-range second "
_SW = "unit 0 family ethernet-switching "
_TWO = f"{_A}member-range ge-0/0/1 to ge-0/0/2\n"


def _parse(text: str) -> CanonicalIntent:
    return get_codec("juniper_junos").parse(_HEAD + text)


def _port(text: str, name: str = "ge-0/0/1") -> tuple[str | None, int | None, list[int], int | None]:
    [port] = [i for i in _parse(text).interfaces if i.name == name]
    return _of(port)


def _of(port: CanonicalInterface) -> tuple[str | None, int | None, list[int], int | None]:
    return port.switchport_mode, port.access_vlan, port.trunk_allowed_vlans, port.trunk_native_vlan


def _rows(text: str) -> list[str]:
    return [row for row in _parse(text).dropped_tier3_sections if row.startswith("interfaces ")]


#: What a range states of its ports' switching, each as the vendor
#: spells it, and what a port with it is, by hand.
_STATED: dict[str, tuple[list[str], tuple[str, int | None, list[int], int | None]]] = {
    "access, by name": ([_SW + "interface-mode access", _SW + "vlan members users"], ("access", 10, [], None)),
    "no mode is access": ([_SW + "vlan members 20"], ("access", 20, [], None)),
    "the older word": ([_SW + "port-mode access", _SW + "vlan members users"], ("access", 10, [], None)),
    "trunk, a list": (
        [_SW + "interface-mode trunk", _SW + "vlan members users", _SW + "vlan members 20-21"],
        ("trunk", None, [10, 20, 21], None),
    ),
    "trunk, in brackets": (
        [_SW + "interface-mode trunk", _SW + "vlan members [ users 20 ]"], ("trunk", None, [10, 20], None),
    ),
    "trunk, all": (
        [_SW + "interface-mode trunk", _SW + "vlan members all"], ("trunk", None, list(range(1, 4095)), None),
    ),
    "trunk, a native VLAN": (
        ["native-vlan-id 10", _SW + "interface-mode trunk", _SW + "vlan members 10-11"],
        ("trunk", None, [10, 11], 10),
    ),
    "trunk, the older native VLAN": (
        [_SW + "port-mode trunk", _SW + "native-vlan-id 30", _SW + "vlan members 20"],
        ("trunk", None, [20, 30], 30),
    ),
    "trunk that names no VLAN": ([_SW + "interface-mode trunk"], ("trunk", None, [], None)),
}


@pytest.mark.parametrize("what", _STATED)
def test_a_port_has_what_its_range_states(what: str) -> None:
    lines, port = _STATED[what]
    text = _TWO + "".join(f"{_A}{line}\n" for line in lines)
    assert _port(text) == port
    assert _port(text, "ge-0/0/2") == port
    assert _rows(text) == []


@pytest.mark.parametrize("codec", list_public_codecs())
@pytest.mark.parametrize("what", _STATED)
def test_every_target_is_written_what_the_ports_own_lines_make(what: str, codec: str) -> None:
    lines, _port_ = _STATED[what]
    ranged = _TWO + "".join(f"{_A}{line}\n" for line in lines)
    by_port = "".join(f"set interfaces ge-0/0/{n} {line}\n" for n in (1, 2) for line in lines)
    source, target = get_codec("juniper_junos"), get_codec(codec)
    jobs = [
        run_plan_with_checked_names(source, target, _HEAD + text, port_rename_map={}) for text in (ranged, by_port)
    ]
    assert jobs[0].rendered == jobs[1].rendered
    assert jobs[0].status == jobs[1].status
    assert jobs[0].dropped_tier3_sections == jobs[1].dropped_tier3_sections


def test_a_ports_own_vlans_win_and_the_ranges_are_said() -> None:
    trunk = f"{_TWO}{_A}{_SW}interface-mode trunk\n{_A}{_SW}vlan members 10-20\n"
    own = f"set interfaces ge-0/0/1 {_SW}"
    assert _port(f"{trunk}{own}vlan members 30\n") == ("trunk", None, [30], None)
    assert _rows(f"{trunk}{own}vlan members 30\n") == [f"interfaces ge-0/0/1: {OWN_VLANS}"]
    # The same VLANs are no difference to tell of.
    assert _rows(f"{trunk}{own}vlan members 10-20\n") == []
    # Its native VLAN, too.
    native = f"{trunk}{_A}native-vlan-id 10\n"
    assert _port(f"{native}set interfaces ge-0/0/1 native-vlan-id 20\n")[3] == 20
    assert _port(f"{native}set interfaces ge-0/0/1 native-vlan-id 20\n", "ge-0/0/2")[3] == 10


def test_a_trunk_takes_the_vlans_of_an_access_range() -> None:
    """The port states its mode and no VLAN: the two do not conflict,
    and the device makes one port of both."""
    text = (
        f"{_TWO}{_A}{_SW}interface-mode access\n{_A}{_SW}vlan members users\n"
        f"set interfaces ge-0/0/1 {_SW}interface-mode trunk\n"
    )
    assert _port(text) == ("trunk", None, [10], None)
    assert _port(text, "ge-0/0/2") == ("access", 10, [], None)
    assert _rows(text) == []


_ACCESS = f"set interfaces ge-0/0/1 {_SW}interface-mode access\n"


@pytest.mark.parametrize("own", [
    _ACCESS, f"{_B}member ge-0/0/1\n{_B}{_SW}interface-mode access\n",
])
@pytest.mark.parametrize(("lines", "vlan", "said"), [
    (["vlan members users"], 10, False),
    (["vlan members 20-20"], 20, False),
    (["vlan members 20-21"], None, True),
    (["vlan members users", "vlan members 20"], None, True),
    (["vlan members all"], None, True),
    (["vlan members users", "native-vlan-id 30"], 10, True),
    (["native-vlan-id 30"], None, True),
    ([], None, False),
])
def test_an_access_port_takes_one_vlan_of_a_trunk_range(
    lines: list[str], vlan: int | None, said: bool, own: str,
) -> None:
    ranged = _TWO + "".join(f"{_A}{_SW}{line}\n" for line in ("interface-mode trunk", *lines))
    text = own + ranged
    assert _port(text) == ("access", vlan, [], None)
    assert _port(text, "ge-0/0/2")[0] == "trunk"
    assert _rows(text) == ([f"interfaces ge-0/0/1: {ACCESS_PORT}"] if said else [])


def test_two_ranges_of_one_mode() -> None:
    """The first range's VLANs; what it does not state from the next."""
    text = (
        f"{_TWO}{_A}{_SW}interface-mode trunk\n{_A}{_SW}vlan members 10\n"
        f"{_B}member ge-0/0/1\n{_B}{_SW}interface-mode trunk\n{_B}{_SW}vlan members 20\n{_B}native-vlan-id 10\n"
    )
    assert _port(text) == ("trunk", None, [10], 10)
    assert _rows(text) == [f"interfaces ge-0/0/1: {OWN_VLANS}"]


@pytest.mark.parametrize("own", [
    "unit 0 family inet address 192.0.2.1/24", "unit 0 family inet dhcp",
    "unit 0 family inet6 address 2001:db8::1/64", "unit 0 vlan-id 7",
])
def test_a_routed_port_is_made_no_switchport(own: str) -> None:
    text = f"{_TWO}{_A}{_SW}vlan members users\nset interfaces ge-0/0/1 {own}\n"
    assert _port(text) == (None, None, [], None)
    assert _port(text, "ge-0/0/2") == ("access", 10, [], None)
    assert f"interfaces ge-0/0/1: {NO_SWITCHPORT}" in _rows(text)


def test_a_deactivated_statement_of_the_port_stays_out() -> None:
    text = (
        f"{_TWO}{_A}{_SW}vlan members users\nset interfaces ge-0/0/1 {_SW}vlan members users\n"
        f"deactivate interfaces ge-0/0/1 {_SW}vlan members users\n"
    )
    assert _port(text)[1] is None
    assert _port(text, "ge-0/0/2")[1] == 10


def test_the_copies_are_counted_before_one_is_made() -> None:
    names = "".join(f"{_A}{_SW}vlan members v{n}\n" for n in range(600))
    with pytest.raises(LimitExceeded) as refused:
        _parse("".join(f"{_A}member-range ge-{slot}/0/0 to ge-{slot}/0/999\n" for slot in range(8)) + names)
    assert refused.value.kind == "copies"


def test_maps_reach_what_a_range_gives() -> None:
    source, target = get_codec("juniper_junos"), get_codec("arista_eos")
    text = f"{_HEAD}{_TWO}{_A}{_SW}interface-mode trunk\n{_A}{_SW}vlan members 10-20\n"

    def lists(**maps: dict[str, str | None] | dict[int, int | None]) -> list[tuple[str, list[int]]]:
        job = run_plan_with_checked_names(source, target, text, **{"port_rename_map": {}, **maps})
        ports = target.parse(job.rendered).interfaces
        return sorted((i.name, i.trunk_allowed_vlans) for i in ports if i.switchport_mode)

    kept = list(range(11, 20))
    assert lists(port_rename_map={"ge-0/0/2": "Ethernet40"}, vlan_rename_map={10: 110}) == [
        ("Ethernet1", [*kept, 20, 110]), ("Ethernet40", [*kept, 20, 110]),
    ]
    assert lists(vlan_rename_map={10: None}) == [("Ethernet1", [*kept, 20]), ("Ethernet2", [*kept, 20])]


def test_a_range_in_a_group_gives_its_vlans() -> None:
    lines = f"{_TWO}{_A}{_SW}interface-mode trunk\n{_A}{_SW}vlan members 10-20\n".replace("set ", "set groups G ")
    text = f"{lines}set apply-groups G\n"
    assert _port(text) == ("trunk", None, list(range(10, 21)), None)
    codec = get_codec("juniper_junos")
    job = run_plan_with_checked_names(codec, codec, _HEAD + text, port_rename_map={})
    assert [_of(i) for i in codec.parse(job.rendered).interfaces] == [("trunk", None, list(range(10, 21)), None)] * 2
