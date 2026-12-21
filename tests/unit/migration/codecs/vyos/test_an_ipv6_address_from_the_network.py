"""An interface that gets its IPv6 address from the network.

VyOS has two ways, each a setting of its own (its documentation of an
ethernet interface): ``address dhcpv6``, a DHCPv6 client, and ``ipv6
address autoconf``, an address made from a router's advertisements.  The
tree holds one of them in ``dhcp_client_v6``, by a word every codec
shares: ``dhcp6`` and ``slaac``.

Up to 0.8.1 the parser wrote ``dhcpv6`` there, which no other codec
knows, so the client was in no output but VyOS's own; it did not read
``ipv6 address autoconf``; and the renderer wrote ``address dhcpv6`` for
whatever word was there, a prefix taken from another interface included.
The matrix declared the field supported, and both of the VyOS codec's own
ends agreed on the word, so no check of VyOS against itself saw it.

What each target prints for the two is typed here by hand, and read from
the output's text.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_VYOS = get_codec("vyos")
_REAL = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "vyos"


def _config(body: str) -> str:
    return "interfaces {\n    ethernet eth0 {\n" + body + "    }\n}\n"


_DHCPV6 = "        address dhcpv6\n"
_AUTOCONF = """\
        ipv6 {
            address {
                autoconf
            }
        }
"""


def _read(text: str) -> dict[str, str]:
    return {i.name: i.dhcp_client_v6 for i in _VYOS.parse(text).interfaces}


class TestWhatIsRead:
    @pytest.mark.parametrize(("text", "client"), [
        (_config(_DHCPV6), "dhcp6"),
        (_config(_AUTOCONF), "slaac"),
        # Newer releases print a setting with no value as a node.
        (_config(_AUTOCONF.replace("autoconf", "autoconf { }")), "slaac"),
        ("set interfaces ethernet eth0 address dhcpv6\n", "dhcp6"),
        ("set interfaces ethernet eth0 address 'dhcpv6'\n", "dhcp6"),
        ("set interfaces ethernet eth0 ipv6 address autoconf\n", "slaac"),
        (_config("        address 192.0.2.1/24\n"), ""),
        # Another setting of the same node is no client.
        (_config("        ipv6 {\n            address {\n                no-default-link-local\n"
                 "            }\n        }\n"), ""),
        ("set interfaces ethernet eth0 ipv6 address eui64 2001:db8::/64\n", ""),
    ])
    def test_each_way_is_its_own_word(self, text: str, client: str) -> None:
        assert _read(text) == {"eth0": client}

    @pytest.mark.parametrize("text", [
        _config("        vif 10 {\n" + _AUTOCONF + "        }\n"),
        "set interfaces ethernet eth0 vif 10 ipv6 address autoconf\n",
    ])
    def test_a_tagged_unit_has_its_own(self, text: str) -> None:
        assert _read(text)["eth0.10"] == "slaac"
        assert _read(text).get("eth0", "") == ""

    def test_a_tunnels_is_in_the_tunnels_own_row(self) -> None:
        """What a tunnel states in a node is not read, and its row has it."""
        tree = _VYOS.parse(
            "interfaces {\n    tunnel tun0 {\n        encapsulation gre\n"
            "        remote 192.0.2.1\n        source-address 192.0.2.2\n"
            + _AUTOCONF + "    }\n}\n"
        )
        assert [(i.name, i.dhcp_client_v6) for i in tree.interfaces] == [("tun0", "")]
        assert [r for r in tree.dropped_tier3_sections if "tun0" in r and "ipv6" in r]

    @pytest.mark.parametrize("body", [_DHCPV6 + _AUTOCONF, _AUTOCONF + _DHCPV6])
    def test_an_interface_with_both_is_the_dhcpv6_client_and_a_row_says_so(self, body: str) -> None:
        tree = _VYOS.parse(_config(body))
        assert tree.interfaces[0].dhcp_client_v6 == "dhcp6"
        (row,) = [r for r in tree.dropped_tier3_sections if "autoconf" in r]
        assert row.startswith("interfaces ipv6 address autoconf: 1 interface(s) (eth0) ")

    @pytest.mark.parametrize("body", [_DHCPV6, _AUTOCONF])
    def test_one_of_them_has_no_row(self, body: str) -> None:
        assert not [r for r in _VYOS.parse(_config(body)).dropped_tier3_sections if "autoconf" in r]

    def test_the_committed_input_that_has_both(self) -> None:
        text = (_REAL / "houdev_vyos_dhcpv6_pd_client.conf").read_text(encoding="utf-8")
        assert "address dhcpv6" in text.replace('"', "") and "autoconf" in text
        tree = _VYOS.parse(text)
        assert {i.name: i.dhcp_client_v6 for i in tree.interfaces if i.dhcp_client_v6} == {"eth0": "dhcp6"}
        assert len([r for r in tree.dropped_tier3_sections if "autoconf" in r]) == 1


#: What each target prints for the two ways, and nothing where it has no
#: form the codec writes.
_PRINTED = {
    "cisco_iosxe_cli": ("ipv6 address dhcp", "ipv6 address autoconfig"),
    "fortigate_cli": ("set ip6-mode dhcp", "set autoconf enable"),
    "opnsense": ("<ipaddrv6>dhcp6</ipaddrv6>", "<ipaddrv6>slaac</ipaddrv6>"),
    "vyos": ("address dhcpv6", "autoconf"),
}


class TestWhatTheOthersPrint:
    @pytest.mark.parametrize("target", sorted(_PRINTED))
    @pytest.mark.parametrize("way", [0, 1], ids=["dhcpv6", "autoconf"])
    def test_a_vyos_client_is_one_there(self, target: str, way: int) -> None:
        text = _config([_DHCPV6, _AUTOCONF][way])
        job = run_plan_with_checked_names(_VYOS, get_codec(target), text)
        lines = [line.strip() for line in job.rendered.splitlines()]
        assert _PRINTED[target][way] in lines
        assert _PRINTED[target][1 - way] not in lines
        assert "review:" not in job.rendered

    def test_arista_has_a_line_for_an_advertised_address_alone(self) -> None:
        """Arista's ``ipv6 address`` takes ``auto-config``, and its manual
        has no DHCPv6 client."""
        advertised = run_plan_with_checked_names(_VYOS, get_codec("arista_eos"), _config(_AUTOCONF))
        assert "   ipv6 address auto-config\n" in advertised.rendered
        assert not _said(advertised.rendered)
        asked = run_plan_with_checked_names(_VYOS, get_codec("arista_eos"), _config(_DHCPV6))
        assert "   ipv6 address" not in asked.rendered
        (said,) = _said(asked.rendered)
        assert "DHCPv6" in said
        assert asked.status == "partial"

    @pytest.mark.parametrize(
        ("body", "kind"), [(_DHCPV6, "stateful"), (_AUTOCONF, "autoconfig")],
    )
    def test_a_junos_client_is_one_there(self, body: str, kind: str) -> None:
        """Junos has one block for both, under the unit's ``family inet6``."""
        job = run_plan_with_checked_names(_VYOS, get_codec("juniper_junos"), _config(body))
        assert f"family inet6 dhcpv6-client client-type {kind}\n" in job.rendered


def _tree(**fields: object) -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="arista_eos",
        interfaces=[CanonicalInterface(name="eth0", **fields)],  # type: ignore[arg-type]
    )


def _v6(ip: str) -> CanonicalIPv6Address:
    return CanonicalIPv6Address(ip=ip, prefix_length=64)


def _said(text: str) -> list[str]:
    return [line for line in text.splitlines() if "review:" in line]


class TestWhatIsWritten:
    def test_a_dhcpv6_client(self) -> None:
        text = _VYOS.render(_tree(dhcp_client_v6="dhcp6"))
        assert "        address dhcpv6\n" in text
        assert "autoconf" not in text and not _said(text)

    def test_a_client_by_advertisement_in_its_node(self) -> None:
        text = _VYOS.render(_tree(dhcp_client_v6="slaac", mtu=1400, description="up"))
        assert _AUTOCONF + "        mtu 1400\n" in text
        assert text.index("description") < text.index("ipv6 {")
        assert "address dhcpv6" not in text and not _said(text)
        assert _read(text) == {"eth0": "slaac"}

    @pytest.mark.parametrize("way", ["track6", "6rd", "6to4"])
    def test_another_way_is_said_and_no_client_is_written(self, way: str) -> None:
        text = _VYOS.render(_tree(dhcp_client_v6=way))
        (said,) = _said(text)
        assert "interface eth0" in said and f"dhcp_client_v6={way}" in said
        assert "address dhcpv6" not in text and "autoconf" not in text

    @pytest.mark.parametrize("beside", [[], ["fe80::1"]], ids=["alone", "with a link-local"])
    def test_a_static_address_beside_a_dhcpv6_client(self, beside: list[str]) -> None:
        text = _VYOS.render(_tree(
            dhcp_client_v6="dhcp6",
            ipv6_addresses=[_v6(ip) for ip in ["2001:db8::1", *beside]],
        ))
        (said,) = _said(text)
        assert "interface eth0" in said and "`address dhcpv6`" in said
        assert [line.strip() for line in text.splitlines() if line.strip().startswith("address ")] == [
            f'address "{ip}/64"' for ip in ["2001:db8::1", *beside]
        ]

    def test_a_link_local_address_beside_a_dhcpv6_client(self) -> None:
        text = _VYOS.render(_tree(dhcp_client_v6="dhcp6", ipv6_addresses=[_v6("fe80::1")]))
        (said,) = _said(text)
        assert "interface eth0" in said and "link-local" in said
        assert "        address dhcpv6\n" in text and "fe80::1" not in text

    def test_an_ipv4_address_is_no_ipv6_one(self) -> None:
        text = _VYOS.render(_tree(
            dhcp_client_v6="dhcp6",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
        ))
        assert "        address dhcpv6\n" in text and "192.0.2.1/24" in text
        assert not _said(text)

    def test_both_families_beside_static_addresses_are_two_lines(self) -> None:
        text = _VYOS.render(_tree(
            dhcp_client=True, dhcp_client_v6="dhcp6",
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
            ipv6_addresses=[_v6("2001:db8::1")],
        ))
        assert len(_said(text)) == 2
        assert "address dhcp" not in [line.strip() for line in text.splitlines()]
        assert "address dhcpv6" not in [line.strip() for line in text.splitlines()]

    def test_a_vyos_config_keeps_what_it_states(self) -> None:
        text = _config(_DHCPV6 + "        address 2001:db8::1/64\n")
        job = run_plan_with_checked_names(_VYOS, _VYOS, text)
        assert "address dhcpv6" in job.rendered and "2001:db8::1/64" in job.rendered
        assert not _said(job.rendered)
