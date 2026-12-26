"""A VLAN's interface that the target has no name for is said with what
it held.

IOS XR and VyOS have no name for the interface of a VLAN here.  IOS XR
writes a comment line for the addresses on the VLAN's own record; that
record holds no IPv6 address and no VRF, and nothing of a Junos unit
that states more than an address.  Such an interface went from the
output with its addresses, and only its name was said.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_JUNOS, _IOSXE = "juniper_junos", "cisco_iosxe_cli"
_NO_NAME = ("cisco_iosxr", "vyos")
_ITS, _V6 = "198.51.100.1", "2001:db8:20::1"

_PLAIN = (
    "set vlans users vlan-id 20\n"
    "set vlans users l3-interface irb.20\n"
    f"set interfaces irb unit 20 family inet address {_ITS}/24\n"
)
_MTU = "set interfaces irb unit 20 family inet mtu 1400\n"
_SVI = (
    "vlan 20\n name users\n!\n"
    f"interface Vlan20\n vrf forwarding R\n ip address {_ITS} 255.255.255.0\n!\n"
)


def _job(
    source: str, target: str, text: str,
    vlans: dict[int, int | None] | None = None,
    ports: dict[str, str | None] | None = None,
) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text,
        port_rename_map=ports or {}, vlan_rename_map=vlans,
    )


def _said(job: MigrationJob) -> list[str]:
    """The comment lines of the output for what was left out, each of
    which is one warning of the job as well."""
    lines = [line for line in job.rendered.splitlines() if "left out: " in line]
    assert sum("left out: " in line for line in job.warnings) == len(lines)
    return lines


@pytest.mark.parametrize("target", _NO_NAME)
def test_the_addresses_are_said(target: str) -> None:
    more = f"set interfaces irb unit 20 family inet6 address {_V6}/64\n"
    job = _job(_JUNOS, target, _PLAIN + _MTU + more + "set interfaces irb unit 20 disable\n")
    assert job.status is MigrationJobStatus.partial
    [said] = _said(job)
    for part in (
        "VLAN interface irb.20 ", f"left out: {target} has no name for the interface of a VLAN",
        f"address {_ITS}/24, {_V6}/64;", "; VLAN 20;", "; shut down;",
    ):
        assert part in said, said
    assert said.count(_ITS) == said.count(_V6) == 1


@pytest.mark.parametrize("target", _NO_NAME)
@pytest.mark.parametrize("vlans", [None, {20: 40}, {20: None}], ids=["no-map", "renumbered", "dropped"])
def test_of_many_addresses_the_first_are_named_and_the_rest_counted(
    target: str, vlans: dict[int, int | None] | None,
) -> None:
    more = "".join(
        f"set interfaces irb unit 20 family inet address 203.0.113.{n}/32\n" for n in range(1, 41)
    )
    job = _job(_JUNOS, target, _PLAIN + _MTU + more, vlans)
    [warning] = [line for line in job.warnings if "203.0.113." in line]
    said = [warning, *_said(job)]
    assert len(said) == (1 if vlans == {20: None} else 2)
    for line in said:
        assert len(re.findall(r"(?:198\.51\.100|203\.0\.113)\.\d+/", line)) == 8, line
        assert " and 33 more" in line


@pytest.mark.parametrize("target", _NO_NAME)
def test_its_vrf_is_said(target: str) -> None:
    vrf = (
        "set routing-instances R instance-type virtual-router\n"
        "set routing-instances R interface irb.20\n"
    )
    [said] = _said(_job(_JUNOS, target, _PLAIN + vrf))
    assert "; in VRF R;" in said


@pytest.mark.parametrize("target", _NO_NAME)
def test_a_moved_vlan_is_named_by_both_its_numbers(target: str) -> None:
    [said] = _said(_job(_JUNOS, target, _PLAIN + _MTU, {20: 40}))
    assert "; VLAN 40 (20 in the source);" in said
    other = (_PLAIN + _MTU).replace("20", "30").replace("users", "lab")
    first, second = _said(_job(_JUNOS, target, _PLAIN + _MTU + other, {20: 30, 30: 20}))
    assert "irb.20 " in first and "; VLAN 30 (20 in the source);" in first
    assert "irb.30 " in second and "; VLAN 20 (30 in the source);" in second


@pytest.mark.parametrize("target", _NO_NAME)
@pytest.mark.parametrize(
    ("source", "text"), [(_JUNOS, _PLAIN + _MTU), (_IOSXE, _SVI)], ids=[_JUNOS, _IOSXE],
)
def test_a_dropped_vlan_takes_the_line_with_it(source: str, text: str, target: str) -> None:
    job = _job(source, target, text, {20: None})
    assert _said(job) == []
    assert _ITS not in job.rendered
    # The job says what went, as for a target that has a name for it.
    name = "irb.20" if source == _JUNOS else "Vlan20"
    vrf = "" if source == _JUNOS else " of VRF R"
    assert (
        f"vlan_rename: SVI interface {name!r}{vrf} removed because VLAN 20 was "
        f"dropped, and with it {_ITS}/24"
    ) in job.warnings


@pytest.mark.parametrize("target", _NO_NAME)
def test_a_dropped_port_is_not_said(target: str) -> None:
    job = _job(_JUNOS, target, _PLAIN + _MTU, ports={"irb.20": None})
    assert _said(job) == []
    assert _ITS not in job.rendered


@pytest.mark.parametrize(("target", "name"), [("cisco_iosxr", "BVI20"), ("vyos", "br0")])
def test_the_entry_the_line_asks_for_brings_it_back(target: str, name: str) -> None:
    job = _job(_JUNOS, target, _PLAIN + _MTU, ports={"irb.20": name})
    assert _said(job) == []
    [holder] = [
        iface.name for iface in get_codec(target).parse(job.rendered).interfaces
        if _ITS in [a.ip for a in iface.ipv4_addresses]
    ]
    assert holder == name


def test_what_the_vlans_record_holds_is_not_said_twice() -> None:
    job = _job(_IOSXE, "cisco_iosxr", _SVI.replace(" vrf forwarding R\n", ""))
    assert _said(job) == []
    assert job.rendered.count(_ITS) == 1


@pytest.mark.parametrize(
    ("vlans", "number", "words"),
    [(None, "20", "; VLAN 20;"), ({20: 40}, "40", "; VLAN 40 (20 in the source);")],
    ids=["no-map", "map"],
)
def test_two_lines_of_one_interface_agree(
    vlans: dict[int, int | None] | None, number: str, words: str,
) -> None:
    """IOS XR says the address on the VLAN's record in a line of its
    own; the interface's line has its VRF."""
    job = _job(_IOSXE, "cisco_iosxr", _SVI, vlans)
    of_the_vlan, of_the_interface = [
        line for line in job.rendered.splitlines() if _ITS in line
    ]
    assert re.match(rf"! review: vlan {number}: {re.escape(_ITS)}/24 ", of_the_vlan)
    assert f"address {_ITS}/24{words} in VRF R;" in of_the_interface


@pytest.mark.parametrize("target", ["cisco_nxos", "arista_eos", "aruba_aoscx", _JUNOS])
def test_a_target_with_a_name_for_it_says_nothing(target: str) -> None:
    job = _job(_JUNOS, target, _PLAIN + _MTU)
    assert _said(job) == []
    assert _ITS in job.rendered


@pytest.mark.parametrize("target", _NO_NAME)
def test_a_name_in_the_line_stays_in_its_comment(target: str) -> None:
    """The VRF's name is the config's own text."""
    name = "R */ x -- y"
    vrf = (
        f'set routing-instances "{name}" instance-type virtual-router\n'
        f'set routing-instances "{name}" interface irb.20\n'
    )
    [said] = _said(_job(_JUNOS, target, _PLAIN + _MTU + vrf))
    if target == "vyos":
        assert said.startswith("/* ") and said.index("*/") == len(said) - 2
    else:
        assert said.startswith("! ")
    assert "in VRF R " in said
