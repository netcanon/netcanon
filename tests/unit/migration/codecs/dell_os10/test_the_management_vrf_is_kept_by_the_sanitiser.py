"""``management`` is the VRF Dell OS10 has for its management port, not a
name an operator chose: a sanitised config keeps it.  Dell's guide: "You
can assign only management interfaces to the management VRF instance"."""
from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.tools.sanitize import sanitize_text

_CONFIG = (
    "hostname sw\n!\nip vrf management\n!\nip vrf Tenant_A\n!\n"
    "interface mgmt1/1/1\n no shutdown\n no ip address dhcp\n"
    " ip vrf forwarding management\n ip address 192.0.2.5/24\n!\n"
    "interface ethernet1/1/1\n no shutdown\n no switchport\n"
    " ip vrf forwarding Tenant_A\n ip address 198.51.100.1/24\n!\n"
    "management route 0.0.0.0/0 192.0.2.1\n"
    "ip route vrf Tenant_A 203.0.113.0/24 198.51.100.9\n"
)


def test_the_platforms_name_stays_and_the_operators_goes() -> None:
    given = sanitize_text(_CONFIG, "dell_os10")
    assert not [s for s in given.substitutions if s.original == "management"]
    assert "Tenant_A" not in given.sanitized_text
    lines = given.sanitized_text.splitlines()
    for line in (
        "ip vrf management", " ip vrf forwarding management", "management route 0.0.0.0/0 192.0.2.1",
        "ip vrf vrf-1", " ip vrf forwarding vrf-1", "ip route vrf vrf-1 203.0.113.0/24 198.51.100.9",
    ):
        assert lines.count(line) == 1, line


def test_a_config_whose_route_alone_gives_the_name_keeps_the_route() -> None:
    """``management route`` names no VRF; the parser gives the route one."""
    text = _CONFIG.replace("ip vrf management\n!\n", "").replace(" ip vrf forwarding management\n", "")
    assert "management route 0.0.0.0/0 192.0.2.1\n" in sanitize_text(text, "dell_os10").sanitized_text


@pytest.mark.parametrize("name", ["management2", "Tenant_A-management", "Management"])
def test_a_name_that_only_looks_like_it_is_the_operators(name: str) -> None:
    given = sanitize_text(_CONFIG.replace("Tenant_A", name), "dell_os10").sanitized_text
    assert name not in given
    assert "ip vrf vrf-1\n" in given and "ip vrf management\n" in given


def test_the_sanitised_config_reads_as_the_config_does() -> None:
    codec = get_codec("dell_os10")
    before = codec.parse(_CONFIG)
    after = codec.parse(sanitize_text(_CONFIG, "dell_os10").sanitized_text)
    kept = {"management": "management", "Tenant_A": "vrf-1", "": ""}
    assert [kept[i.vrf] for i in before.interfaces] == [i.vrf for i in after.interfaces]
    assert [kept[r.vrf] for r in before.static_routes] == [r.vrf for r in after.static_routes]
