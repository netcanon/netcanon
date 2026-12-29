"""A config can state an interface's addresses in one stanza and its VRF
in a later one.  An output that does the same loses the addresses on a
device whose VRF line clears them, so the VRF is in the first stanza that
can hold it.  NX-OS has its own cases in
``test_a_client_not_written_is_said.py``.
"""
from __future__ import annotations

from typing import NamedTuple

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names


class _Form(NamedTuple):
    port: str
    vlan: str
    vrf: str
    address: str
    clears: bool


_FORMS = {
    "cisco_iosxe_cli": _Form(
        "GigabitEthernet1/0/5", "Vlan20", " vrf forwarding", " ip address 198.51.100.1 255.255.255.0", True),
    "arista_eos": _Form("Ethernet5", "Vlan20", "   vrf", "   ip address 198.51.100.1/24", True),
    "aruba_aoscx": _Form("1/1/5", "vlan 20", "    vrf attach", "    ip address 198.51.100.1/24", False),
    # IOS XR has no VLAN interface under that name.
    "cisco_iosxr": _Form(
        "GigabitEthernet0/1/0/5", "", " vrf", " ipv4 address 198.51.100.1 255.255.255.0", False),
    "dell_os10": _Form("ethernet1/1/5", "vlan20", " ip vrf forwarding", " ip address 198.51.100.1/24", False),
}
_ADDRESS = " ip address 198.51.100.1 255.255.255.0\n"
_VRF = " vrf forwarding RED\n"
_BLUE = _VRF.replace("RED", "BLUE")
_SWITCHED = " switchport mode access\n switchport access vlan 20\n"
#: A routed port that keeps the VLAN it had as a switched one.
_LEFTOVER = " no switchport\n switchport access vlan 20\n"
_TRUNK_OF_NONE = " switchport mode trunk\n switchport trunk allowed vlan none\n"

_every_target = pytest.mark.parametrize("target", list(_FORMS))


def _job(target: str, name: str, *stanzas: str):
    text = "hostname sw\n!\nvrf definition RED\n!\nvrf definition BLUE\n!\nvlan 20\n!\n" + "".join(
        f"interface {name}\n{lines}!\n" for lines in stanzas
    ) + "end\n"
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text, port_rename_map={},
    )


def _on_one_name(target: str, *stanzas: str, name: str = "GigabitEthernet1/0/{}", to: str | None = None):
    """Each of *stanzas* is an interface of its own, and a port map gives
    all of them one name: an output with several stanzas of that name."""
    names = [name.format(5 + at) for at in range(len(stanzas))]
    text = "hostname sw\n!\nvrf definition RED\n!\nvrf definition BLUE\n!\nvlan 20\n!\n" + "".join(
        f"interface {own}\n{lines}!\n" for own, lines in zip(names, stanzas, strict=True)
    ) + "end\n"
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text,
        port_rename_map=dict.fromkeys(names, to or _FORMS[target].port),
    )


def _stanzas(rendered: str, name: str) -> list[list[str]]:
    """The lines of each stanza of *name*, in the order of the output."""
    found: list[list[str]] = []
    inside = False
    for line in rendered.splitlines():
        if not line.startswith(" "):
            inside = line == f"interface {name}"
            if inside:
                found.append([])
        elif inside:
            found[-1].append(line)
    return found


@_every_target
@pytest.mark.parametrize("kind", ["port", "vlan"])
def test_the_vrf_is_ahead_of_an_address_of_an_earlier_stanza(target: str, kind: str) -> None:
    form = _FORMS[target]
    name = getattr(form, kind)
    if not name:
        return
    source = "Vlan20" if kind == "vlan" else "GigabitEthernet1/0/5"
    routed = "" if kind == "vlan" else " no switchport\n"
    job = _job(target, source, routed + _ADDRESS, _VRF)
    first, *later = _stanzas(job.rendered, name)
    assert first.index(f"{form.vrf} RED") < first.index(form.address), job.rendered
    assert not [line for lines in later for line in lines if "RED" in line]
    assert job.status.value == "completed", job.warnings


@pytest.mark.parametrize("target", [name for name in _FORMS if name != "cisco_iosxr"])
def test_the_vrf_is_not_in_a_switched_stanza(target: str) -> None:
    """Several stanzas under one name of the output: a port that is made a
    switched one keeps nothing of a VRF or an address, and both are in the
    stanzas after it.  IOS XR has no such port."""
    form = _FORMS[target]
    for stanzas in (
        (_SWITCHED, _ADDRESS, _VRF),
        (" description a\n", _SWITCHED, _ADDRESS, _VRF),
        (_ADDRESS, _SWITCHED, _ADDRESS, _VRF),
    ):
        written = _stanzas(_on_one_name(target, *stanzas).rendered, form.port)
        with_the_vrf = [lines for lines in written if f"{form.vrf} RED" in lines]
        assert len(with_the_vrf) == 1 and with_the_vrf[0] is written[len(stanzas) - 2], written
        (lines,) = with_the_vrf
        assert lines.index(f"{form.vrf} RED") < lines.index(form.address)


@pytest.mark.parametrize("stanzas", [
    (_LEFTOVER + _VRF + _ADDRESS, " description d\n"),
    (_LEFTOVER + _ADDRESS, _VRF),
    (_SWITCHED, _ADDRESS, _VRF),
    (_ADDRESS, _SWITCHED, _VRF),
    (" description a\n", _SWITCHED, _ADDRESS, _VRF),
    (_ADDRESS, _SWITCHED, _ADDRESS, _VRF),
])
def test_ios_xr_has_no_switched_stanza_to_pass_over(stanzas: tuple[str, ...]) -> None:
    """A port of IOS XR is a routed one, whatever mode the source's is in."""
    rendered = _on_one_name("cisco_iosxr", *stanzas).rendered
    assert len(_stanzas(rendered, _FORMS["cisco_iosxr"].port)) == len(stanzas), rendered
    lines = [line for stanza in _stanzas(rendered, _FORMS["cisco_iosxr"].port) for line in stanza]
    assert lines.count(" vrf RED") == 1, rendered
    assert lines.index(" vrf RED") < lines.index(_FORMS["cisco_iosxr"].address), rendered
    assert " vrf RED" in _stanzas(rendered, _FORMS["cisco_iosxr"].port)[0]


@pytest.mark.parametrize(("target", "first", "second"), [
    ("arista_eos", " description a\n", _VRF),
    ("dell_os10", " description a\n", _VRF),
    ("arista_eos", _TRUNK_OF_NONE, f" no switchport\n{_VRF}"),
    ("dell_os10", _SWITCHED, f" no switchport\n{_VRF}"),
])
def test_the_port_is_routed_ahead_of_a_vrf_with_no_address(target: str, first: str, second: str) -> None:
    """On the two targets whose ports are switched until ``no switchport``;
    an IOS-XE output has the line by rules of its own
    (``routed_ports.py``)."""
    form = _FORMS[target]
    written = _stanzas(_on_one_name(target, first, second).rendered, form.port)
    assert len(written) == 2, written
    (lines,) = [lines for lines in written if f"{form.vrf} RED" in lines]
    said = [line.strip() for line in lines]
    assert said.index("no switchport") < said.index(f"{form.vrf} RED".strip()), written


@pytest.mark.parametrize("target", [*_FORMS, "cisco_nxos"])
def test_a_sub_interface_with_a_vrf_is_no_switched_port(target: str) -> None:
    """It has no switchport mode, so nothing takes one from it."""
    unit = " encapsulation dot1Q 55\n"
    rendered = _job(target, "GigabitEthernet1/0/5.55", unit, unit + _VRF).rendered
    stanza = rendered[rendered.index(".55\n"):]
    assert "RED" in stanza and "no switchport" not in stanza, rendered


@_every_target
@pytest.mark.parametrize("address", ["", _ADDRESS])
def test_none_of_two_vrfs_is_written(target: str, address: str) -> None:
    form = _FORMS[target]
    job = _on_one_name(target, f" no switchport\n{_VRF}{address}", _BLUE)
    lines = [line for stanza in _stanzas(job.rendered, form.port) for line in stanza]
    assert not [line for line in lines if line.startswith(f"{form.vrf} ")], job.rendered
    assert bool(address) is (form.address in lines)
    (said,) = [line for line in job.rendered.splitlines() if "more than one VRF" in line]
    assert "(RED, BLUE)" in said and f"no `{form.vrf.strip()}` is written" in said
    assert ("which it clears" in said) is form.clears
    assert [warning for warning in job.warnings if "more than one VRF" in warning]
    assert job.status.value == "partial"


def test_a_name_with_nothing_but_two_vrfs_is_not_left_out() -> None:
    """EOS is written no stanza for an interface that states nothing and
    has a name of another platform."""
    job = _on_one_name("arista_eos", _VRF, _BLUE, name="BDI{}", to="BDI30")
    assert job.rendered.count("interface BDI30\n") == 1
    assert job.rendered.count("more than one VRF") == 1 and job.status.value == "partial"


def test_a_vrf_has_the_family_of_an_address_in_another_stanza() -> None:
    """IOS-XE takes an address in a VRF only where the VRF has its family."""
    v6 = " ipv6 address 2001:db8::1/64\n"
    for stanzas in ((_ADDRESS + v6, _VRF), (_VRF, _ADDRESS + v6)):
        rendered = _job("cisco_iosxe_cli", "Vlan20", *stanzas).rendered
        definition = rendered[rendered.index("vrf definition RED\n"):].split("\nvrf ")[0]
        assert " address-family ipv4\n" in definition and " address-family ipv6\n" in definition, rendered


@_every_target
def test_two_ports_a_map_puts_on_one_name_are_in_one_vrf(target: str) -> None:
    form = _FORMS[target]
    text = (
        "hostname sw\n!\nvrf definition RED\n!\n"
        f"interface GigabitEthernet1/0/5\n no switchport\n{_ADDRESS}!\n"
        f"interface GigabitEthernet1/0/6\n no switchport\n{_VRF}!\nend\n"
    )
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text,
        port_rename_map={"GigabitEthernet1/0/5": form.port, "GigabitEthernet1/0/6": form.port},
    )
    first, *later = _stanzas(job.rendered, form.port)
    assert first.index(f"{form.vrf} RED") < first.index(form.address), job.rendered
    assert not [line for lines in later for line in lines if "RED" in line]
    assert job.status.value == "partial"
