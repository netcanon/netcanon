"""An interface that takes its IPv6 address from the network is written
with the statements Junos asks of one.

Juniper's "dhcpv6-client" page calls ``client-type``,
``client-ia-type`` and ``client-identifier`` mandatory.  Up to 0.8.2 the
block was written with none of them, and an address made from a router's
advertisements (``client-type autoconfig``) was not written at all and
was read as a DHCPv6 client.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv6Address,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_JUNOS = get_codec("juniper_junos")
_REAL = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "real"

_TYPES = [("dhcp6", "stateful"), ("slaac", "autoconfig")]


def _tree(name: str = "ge-0/0/0", **fields: object) -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="arista_eos",
        interfaces=[CanonicalInterface(name=name, **fields)],  # type: ignore[arg-type]
    )


def _client_lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if "dhcpv6-client" in line]


def _said(text: str) -> list[str]:
    return [line for line in text.splitlines() if "review:" in line]


def _three(device: str, unit: int, kind: str) -> list[str]:
    block = f"set interfaces {device} unit {unit} family inet6 dhcpv6-client"
    return [
        f"{block} client-type {kind}",
        f"{block} client-ia-type ia-na",
        f"{block} client-identifier duid-type duid-ll",
    ]


class TestWhatIsWritten:
    @pytest.mark.parametrize(("way", "kind"), _TYPES)
    @pytest.mark.parametrize(
        ("name", "device", "unit"),
        [("ge-0/0/0", "ge-0/0/0", 0), ("ge-0/0/0.54", "ge-0/0/0", 54), ("irb.10", "irb", 10)],
    )
    def test_the_three_statements(
        self, name: str, device: str, unit: int, way: str, kind: str,
    ) -> None:
        text = _JUNOS.render(_tree(name, dhcp_client_v6=way))
        assert _client_lines(text) == _three(device, unit, kind)
        assert not _said(text)

    @pytest.mark.parametrize("way", ["dhcp6", "slaac"])
    @pytest.mark.parametrize("name", ["ge-0/0/0", "ge-0/0/0.54"])
    def test_beside_a_static_address_it_is_said(self, name: str, way: str) -> None:
        """Up to 0.8.2 the client was left out with no word."""
        text = _JUNOS.render(_tree(name, dhcp_client_v6=way, ipv6_addresses=[
            CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64),
        ]))
        assert not [line for line in _client_lines(text) if not line.startswith("#")]
        (said,) = _said(text)
        assert "`family inet6 dhcpv6-client` is not written" in said
        assert ("from a DHCP server" in said) == (way == "dhcp6")
        assert ("from a router's advertisements" in said) == (way == "slaac")
        assert "address 2001:db8::1/64" in text

    @pytest.mark.parametrize("way", ["track6", "6rd", "6to4"])
    @pytest.mark.parametrize("name", ["ge-0/0/0", "ge-0/0/0.54"])
    def test_a_way_junos_has_no_form_for_is_said(self, name: str, way: str) -> None:
        text = _JUNOS.render(_tree(name, dhcp_client_v6=way))
        assert not _client_lines(text)
        (said,) = _said(text)
        assert said.endswith(f"dhcp_client_v6={way} has no Junos equivalent on {name}")

    @pytest.mark.parametrize("name", ["ge-0/0/0", "ge-0/0/0.54"])
    def test_an_interface_that_asks_nothing_has_no_line(self, name: str) -> None:
        text = _JUNOS.render(_tree(name, description="up"))
        assert not _client_lines(text) and not _said(text)

    @pytest.mark.parametrize("way", ["dhcp6", "slaac"])
    def test_a_units_mtu_is_written_for_the_family_it_has(self, way: str) -> None:
        text = _JUNOS.render(_tree("ge-0/0/0.54", dhcp_client_v6=way, mtu=1400))
        assert "set interfaces ge-0/0/0 unit 54 family inet6 mtu 1400" in text


class TestWhatIsRead:
    @pytest.mark.parametrize("way", ["dhcp6", "slaac"])
    @pytest.mark.parametrize("name", ["ge-0/0/0", "ge-0/0/0.54"])
    def test_what_is_written_is_read_back(self, name: str, way: str) -> None:
        tree = _JUNOS.parse(_JUNOS.render(_tree(name, dhcp_client_v6=way)))
        assert {i.name: i.dhcp_client_v6 for i in tree.interfaces if i.dhcp_client_v6} == {name: way}

    @pytest.mark.parametrize(("way", "kind"), [*_TYPES, ("dhcp6", "statefull")])
    @pytest.mark.parametrize("order", [1, -1])
    def test_the_type_is_read_wherever_it_stands(self, order: int, way: str, kind: str) -> None:
        """``statefull`` is how the older guides spell it."""
        lines = _three("ge-0/0/0", 0, kind)[::order]
        tree = _JUNOS.parse("set system host-name r1\n" + "\n".join(lines) + "\n")
        assert tree.interfaces[0].dhcp_client_v6 == way

    def test_the_form_an_earlier_release_wrote_is_read(self) -> None:
        tree = _JUNOS.parse("set interfaces ge-0/0/0 unit 0 family inet6 dhcpv6-client\n")
        assert tree.interfaces[0].dhcp_client_v6 == "dhcp6"


class TestTheCommittedConfigs:
    def test_a_real_client_comes_back_as_it_was(self) -> None:
        """The one committed Junos config that has a DHCPv6 client."""
        text = (_REAL / "junos" / "tsg8139_evpn_leaf_dhcpv6_junos232.set").read_text(encoding="utf-8")
        three = _three("fxp0", 0, "stateful")
        assert set(three) <= {line.strip() for line in _client_lines(text)}
        job = run_plan_with_checked_names(_JUNOS, _JUNOS, text)
        assert _client_lines(job.rendered) == three

    def test_an_interface_of_another_platform(self) -> None:
        text = (_REAL / "opnsense" / "opnsense_core_default.xml").read_text(encoding="utf-8")
        job = run_plan_with_checked_names(get_codec("opnsense"), _JUNOS, text)
        assert [line.split("dhcpv6-client ")[1] for line in _client_lines(job.rendered)] == [
            "client-type stateful", "client-ia-type ia-na",
            "client-identifier duid-type duid-ll",
        ]
