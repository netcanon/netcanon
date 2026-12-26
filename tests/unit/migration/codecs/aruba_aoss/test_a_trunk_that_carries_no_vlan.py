"""A trunk that carries no VLAN, onto AOS-S.

HPE: "a port must always be a tagged or untagged member of at least one
port-based VLAN."  So AOS-S has no form for such a trunk, and the port,
closed on the source, stays in the default VLAN of the switch.  Its
stanza says so, and the job is ``partial``.  Up to 0.8.2 the job said
``completed``, and nothing of it.

A trunk that states NO list is another thing: every VLAN on IOS-XE and
EOS, none on Junos (Juniper: "For trunk interfaces, configure the VLANs
that can carry traffic").
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_SAYS = "; review: this trunk carries no VLAN"


def _job(source: str, text: str, vlan_map: dict[int, int | None] | None = None):
    return run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), text,
        port_rename_map={}, vlan_rename_map=vlan_map,
    )


def _stanzas_that_say_it(rendered: str) -> list[str]:
    """The header of each stanza that holds the line, read as text."""
    found, header = [], ""
    for line in rendered.splitlines():
        if line and not line[0].isspace():
            header = line
        elif line.strip().startswith(_SAYS):
            found.append(header)
    return found


def _iosxe(*lines: str) -> str:
    return (
        "hostname r1\nvlan 10\n name A\nvlan 20\n name B\n"
        "interface GigabitEthernet1/0/1\n switchport mode trunk\n"
        + "".join(f" {line}\n" for line in lines)
    )


def _eos(*lines: str) -> str:
    return (
        "hostname r1\nvlan 10\n   name A\ninterface Ethernet1\n   switchport mode trunk\n"
        + "".join(f"   {line}\n" for line in lines)
    )


def _junos(*members: str) -> str:
    port = "set interfaces ge-0/0/1 unit 0 family ethernet-switching"
    return (
        "set system host-name r1\nset vlans A vlan-id 10\n"
        f"{port} interface-mode trunk\n"
        + "".join(f"{port} vlan members {member}\n" for member in members)
    )


@pytest.mark.parametrize(("source", "text", "header"), [
    ("cisco_iosxe_cli", _iosxe("switchport trunk allowed vlan none"), "interface 1/1"),
    ("arista_eos", _eos("switchport trunk allowed vlan none"), "interface 1"),
    ("juniper_junos", _junos(), "interface 1/1"),
    (
        "cisco_iosxe_cli",
        _iosxe("switchport trunk allowed vlan 10", "switchport trunk allowed vlan remove 10"),
        "interface 1/1",
    ),
    (
        "cisco_iosxe_cli",
        _iosxe("switchport trunk allowed vlan none", "shutdown"),
        "interface 1/1",
    ),
], ids=["ios-xe", "eos", "junos", "ios-xe, a list taken back", "ios-xe, shut"])
def test_a_trunk_of_no_vlan_is_said_and_holds_the_job(
    source: str, text: str, header: str,
) -> None:
    job = _job(source, text)
    assert job.status.value == "partial"
    assert _stanzas_that_say_it(job.rendered) == [header]
    assert (
        "the port remains in the default VLAN (VID 1) -- "
        "put it in the VLAN it is to be in, or disable it\n"
    ) in job.rendered
    said = [w for w in job.warnings if "this trunk carries no VLAN" in w]
    assert len(said) == 1 and header in said[0], job.warnings


@pytest.mark.parametrize(("source", "text"), [
    ("cisco_iosxe_cli", _iosxe()),
    ("cisco_iosxe_cli", _iosxe("switchport trunk allowed vlan 10")),
    ("arista_eos", _eos()),
    ("arista_eos", _eos("switchport trunk allowed vlan 10")),
    ("juniper_junos", _junos("A")),
    ("juniper_junos", _junos("all")),
], ids=["ios-xe, no list", "ios-xe, a list", "eos, no list", "eos, a list",
        "junos, a list", "junos, all"])
def test_a_trunk_that_carries_a_vlan_is_not_said(source: str, text: str) -> None:
    """One that states no list on IOS-XE or EOS carries every VLAN, and
    the output tags it."""
    job = _job(source, text)
    assert job.status.value == "completed", job.warnings
    assert _stanzas_that_say_it(job.rendered) == []
    assert "   tagged 1" in job.rendered


def test_a_native_vlan_it_states_keeps_its_own_line_beside_it() -> None:
    job = _job("cisco_iosxe_cli", _iosxe(
        "switchport trunk native vlan 10", "switchport trunk allowed vlan none",
    ))
    assert job.status.value == "partial"
    assert "; review: port 1/1 -- native VLAN 10 is stated" in job.rendered
    assert _stanzas_that_say_it(job.rendered) == ["interface 1/1"]


def test_a_native_vlan_beside_a_list_keeps_its_own_line() -> None:
    job = _job("cisco_iosxe_cli", _iosxe(
        "switchport trunk native vlan 10", "switchport trunk allowed vlan 20",
    ))
    assert _stanzas_that_say_it(job.rendered) == []
    assert "; review: port 1/1 -- native VLAN 10 is stated" in job.rendered


def test_a_group_says_it_once_and_its_ports_do_not() -> None:
    nothing = " switchport mode trunk\n switchport trunk allowed vlan none\n"
    job = _job("cisco_iosxe_cli", (
        "hostname r1\nvlan 10\n name A\n"
        f"interface Port-channel1\n{nothing}"
        f"interface GigabitEthernet1/0/1\n{nothing} channel-group 1 mode active\n"
        f"interface GigabitEthernet1/0/2\n description uplink\n{nothing}"
        " channel-group 1 mode active\n"
    ))
    assert job.status.value == "partial"
    assert _stanzas_that_say_it(job.rendered) == ["interface Trk1"]
    assert (
        "a new trunk group is placed in the default VLAN (VID 1) -- "
        "put it in the VLAN it is to be in, or disable its ports\n"
    ) in job.rendered


def test_a_port_of_a_group_that_carries_a_vlan_is_not_said() -> None:
    """The port's own lines allow nothing; its VLANs are the group's."""
    job = _job("cisco_iosxe_cli", (
        "hostname r1\nvlan 10\n name A\n"
        "interface Port-channel1\n switchport mode trunk\n switchport trunk allowed vlan 10\n"
        "interface GigabitEthernet1/0/1\n switchport mode trunk\n"
        " switchport trunk allowed vlan none\n channel-group 1 mode active\n"
    ))
    assert _stanzas_that_say_it(job.rendered) == []
    assert "   tagged Trk1" in job.rendered


def test_a_vlan_map_that_empties_a_list_says_it() -> None:
    """The source's trunk carried VLAN 10; the output's carries none."""
    text = _iosxe("switchport trunk allowed vlan 10")
    job = _job("cisco_iosxe_cli", text, {10: None})
    assert job.status.value == "partial"
    assert _stanzas_that_say_it(job.rendered) == ["interface 1/1"]
    assert "source" not in next(line for line in job.rendered.splitlines() if _SAYS in line)
    # One VLAN of two taken off leaves a trunk of the other.
    two = _job("cisco_iosxe_cli", _iosxe("switchport trunk allowed vlan 10,20"), {10: None})
    assert _stanzas_that_say_it(two.rendered) == []
    assert "   tagged 1/1" in two.rendered


def test_a_port_an_aos_s_config_has_in_vlan_1_is_not_said() -> None:
    """In VLAN 1 because the source says so, or named by its stanza
    alone: the output is what the source is."""
    text = (
        'hostname "r1"\nvlan 1\n   name "DEFAULT_VLAN"\n   untagged 1-2\n   exit\n'
        'vlan 10\n   name "A"\n   exit\n'
        'interface 1\n   name "a"\n   exit\ninterface 5\n   name "b"\n   exit\n'
    )
    job = _job("aruba_aoss", text)
    assert job.status.value == "completed", job.warnings
    assert "review:" not in job.rendered
    assert "   untagged 1-2" in job.rendered


def test_the_line_changes_nothing_the_parser_reads() -> None:
    rendered = _job("cisco_iosxe_cli", _iosxe("switchport trunk allowed vlan none")).rendered
    without = "".join(line for line in rendered.splitlines(True) if _SAYS not in line)
    assert without != rendered
    aoss = get_codec("aruba_aoss")
    assert aoss.parse(rendered) == aoss.parse(without)
