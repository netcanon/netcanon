"""An IOS XR output has the DHCP clients of a management port and a BVI.

Cisco's guides give ``ipv4 address dhcp`` and ``ipv6 address dhcp`` for
these two kinds only, and either a client or a static address there
(``netcanon/migration/codecs/cisco_iosxr/dhcp_clients.py`` has the
sentences).  Up to 0.9.0 no output had one.

See also ``../../test_a_client_not_written_is_said.py``, which asks every
target what became of a client.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_MGMT = "MgmtEth0/RP0/CPU0/0"
_V4, _V6 = " ipv4 address dhcp\n", " ipv6 address dhcp\n"
_STATIC_V4 = " ipv4 address 198.51.100.1 255.255.255.0\n"
_STATIC_V6 = " ipv6 address 2001:db8::1/64\n"
_LOCAL = " ipv6 address fe80::1 link-local\n"
_AGAIN = f"!\ninterface {_MGMT}\n"


def _job(lines: str, name: str = _MGMT):
    text = f"hostname r\nvrf RED\n!\ninterface {name}\n{lines}!\nend\n"
    codec = get_codec("cisco_iosxr")
    return run_plan_with_checked_names(codec, codec, text, port_rename_map={})


def _stanzas(rendered: str, name: str = _MGMT) -> list[str]:
    return [part.split("!\n", 1)[0] for part in rendered.split(f"interface {name}\n")[1:]]


@pytest.mark.parametrize("name", [_MGMT, "BVI20", "bvi7"])
@pytest.mark.parametrize("lines", [_V4, _V6, _V4 + _V6, _V4 + _STATIC_V6, _STATIC_V4 + _V6, _V6 + _LOCAL])
def test_a_management_port_and_a_bvi_have_their_clients(name: str, lines: str) -> None:
    job = _job(" vrf RED\n" + lines, name)
    (stanza,) = _stanzas(job.rendered, name)
    # The router refuses a change of VRF while an address is there.
    assert stanza.startswith(" vrf RED\n")
    assert sorted(stanza.splitlines()) == sorted(f" vrf RED\n{lines}".splitlines())
    assert job.status.value == "completed", job.warnings
    assert not job.dropped_tier3_sections


@pytest.mark.parametrize(("client", "static"), [(_V4, _STATIC_V4), (_V6, _STATIC_V6)])
@pytest.mark.parametrize("between", ["", _AGAIN])
@pytest.mark.parametrize("client_first", [True, False])
def test_no_client_beside_an_address_of_its_family(
    client: str, static: str, between: str, client_first: bool,
) -> None:
    job = _job(client + between + static if client_first else static + between + client)
    assert client not in job.rendered and job.rendered.count(static) == 1
    form = client.strip()
    said = [line for line in job.rendered.splitlines() if f"`{form}` is not written beside it" in line]
    # A comment line inside a stanza would end the mode it is in.
    assert len(said) == 1 and said[0].startswith("! review: "), job.rendered
    assert job.rendered.index(said[0]) < job.rendered.index(f"interface {_MGMT}\n")
    assert job.status.value == "partial"


@pytest.mark.parametrize("lines", [_V4 + _AGAIN + _V4 + _V6, " vrf RED\n" + _AGAIN + _V4 + _V6])
def test_two_stanzas_have_the_clients_once(lines: str) -> None:
    job = _job(lines)
    first, *rest = _stanzas(job.rendered)
    assert first.endswith(_V4 + _V6)
    assert not [stanza for stanza in rest if "dhcp" in stanza]


@pytest.mark.parametrize(("name", "lines"), [
    ("GigabitEthernet0/0/0/1", ""), ("GigabitEthernet0/0/0/1.20", " encapsulation dot1q 20\n"),
    ("Bundle-Ether5", ""), ("Loopback0", ""), ("BVI20.5", ""), ("BVI", ""),
])
def test_another_interface_has_a_row(name: str, lines: str) -> None:
    job = _job(lines + _V4 + _V6, name)
    assert "address dhcp" not in job.rendered
    (row,) = [row for row in job.dropped_tier3_sections if row.startswith(f"interface {name}: takes an")]
    assert "an IPv4 address" in row and "an IPv6 address" in row
    assert job.status.value == "partial"


@pytest.mark.parametrize(("source", "text"), [
    ("arista_eos", "hostname r\ninterface Management1\n   ip address dhcp\n{v6}!\nend\n"),
    ("cisco_nxos", "hostname r\ninterface mgmt0\n  ip address dhcp\n{v6}"),
    ("aruba_aoscx", "hostname r\ninterface mgmt\n    no shutdown\n    ip dhcp\n{v6}"),
])
def test_another_platforms_management_port(source: str, text: str) -> None:
    lines = {"arista_eos": "", "cisco_nxos": "  ipv6 address dhcp\n", "aruba_aoscx": ""}
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("cisco_iosxr"), text.format(v6=lines[source]), port_rename_map={},
    )
    (stanza,) = _stanzas(job.rendered)
    assert _V4 in stanza and (_V6 in stanza) is (source == "cisco_nxos")
    assert not [row for row in job.dropped_tier3_sections if "takes an" in row]


def test_a_vlan_interface_named_as_a_bvi() -> None:
    """The operator's own name for it, in the port map."""
    text = "hostname r\nvlan 20\n!\ninterface Vlan20\n   ip address dhcp\n!\nend\n"
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("cisco_iosxr"), text, port_rename_map={"Vlan20": "BVI20"},
    )
    assert _stanzas(job.rendered, "BVI20") == [_V4]
    assert not [row for row in job.dropped_tier3_sections if "takes an" in row]


def test_an_address_made_from_advertisements_has_a_row() -> None:
    text = "hostname r\ninterface Management1\n   ip address dhcp\n   ipv6 address auto-config\n!\nend\n"
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("cisco_iosxr"), text, port_rename_map={},
    )
    assert _stanzas(job.rendered) == [_V4]
    (row,) = job.dropped_tier3_sections
    assert "takes an IPv6 address from a router's advertisements" in row
    assert job.status.value == "partial"


def test_the_client_is_the_management_ports_wherever_it_stands() -> None:
    """The output has its interfaces in an order of its own."""
    text = (
        "hostname r\ninterface Loopback0\n ipv4 address 192.0.2.1 255.255.255.255\n!\n"
        "interface GigabitEthernet0/0/0/2\n ipv4 address 192.0.2.129 255.255.255.128\n!\n"
        f"interface {_MGMT}\n{_V4}{_V6}!\ninterface GigabitEthernet0/0/0/1\n{_STATIC_V4}!\nend\n"
    )
    codec = get_codec("cisco_iosxr")
    job = run_plan_with_checked_names(codec, codec, text, port_rename_map={})
    assert _stanzas(job.rendered) == [_V4 + _V6], job.rendered
    assert job.rendered.count("address dhcp") == 2 and job.status.value == "completed"
