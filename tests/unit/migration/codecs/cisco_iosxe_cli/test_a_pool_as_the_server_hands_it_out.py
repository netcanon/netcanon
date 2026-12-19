"""An IOS-XE DHCP pool is read as the server hands it out, and a range
is written as the exclusions on either side of it.

Cisco, "Configuring the Cisco IOS XE DHCP Server": a pool hands out
every address of its network but those ``ip dhcp excluded-address``
names and the device's own; a directly connected client is given the
pool whose subnet is on the interface it arrived on.  The parser read
the network alone and left the range empty, so a pool that served
part of its subnet served all of it on every target that writes a
range; and the renderer wrote no exclusion, so a range from another
vendor came out as the whole subnet on IOS-XE, in jobs that said
``completed``.

A pool an exclusion cuts in two hands out both runs: the parser kept
the larger and said the other in a row, which holds no job.  It holds
every run now (``more_ranges``, the largest the pool's range), and
the renderer writes a pool's runs as the exclusions around them.

Every config here is typed by hand from Cisco's syntax
(:mod:`netcanon.migration.codecs.cisco_iosxe_cli.dhcp_pools`); no
committed capture of IOS-XE has a pool.
"""

from __future__ import annotations

import time

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs._dhcp_pools import MORE_RANGES
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan
from tests.unit.migration.test_a_pool_of_several_runs import WRITES_EVERY_RUN, WRITES_ONE_RUN

IOS = get_codec("cisco_iosxe_cli")


def _config(*stanzas: str) -> str:
    return "hostname R1\n!\n" + "!\n".join(stanzas) + "!\nend\n"


VLAN10 = "interface Vlan10\n ip address 10.0.10.1 255.255.255.0\n"
POOL10 = "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n default-router 10.0.10.1\n"


def _pools(text: str) -> list[tuple[str, str, str, str]]:
    return [
        (pool.interface, pool.network, pool.start_ip, pool.end_ip)
        for pool in IOS.parse(text).dhcp_servers
    ]


def _beside(text: str) -> list[list[tuple[str, str]]]:
    """The runs each pool hands out beside its range."""
    return [
        [(run.start_ip, run.end_ip) for run in pool.more_ranges]
        for pool in IOS.parse(text).dhcp_servers
    ]


def _rows(text: str) -> list[str]:
    return [row for row in IOS.parse(text).dropped_tier3_sections if "dhcp" in row]


def _iface(name: str, ip: str, length: int = 24, vrf: str = "", **kw) -> CanonicalInterface:
    return CanonicalInterface(
        name=name, vrf=vrf,
        ipv4_addresses=[CanonicalIPv4Address(ip=ip, prefix_length=length)], **kw,
    )


def _tree(pools: list[CanonicalDHCPPool], interfaces: list[CanonicalInterface]) -> CanonicalIntent:
    return CanonicalIntent(
        source_vendor="juniper_junos", hostname="r1",
        interfaces=interfaces, dhcp_servers=pools,
    )


# --- the parser ---------------------------------------------------------------


class TestWhatAPoolHandsOut:
    def test_the_whole_subnet_but_the_devices_own_address(self) -> None:
        # "The IP address configured on a device interface is
        # automatically excluded from the DHCP address pool."
        assert _pools(_config(VLAN10, POOL10)) == [
            ("Vlan10", "10.0.10.0/24", "10.0.10.2", "10.0.10.254"),
        ]

    def test_what_is_excluded_is_not_handed_out(self) -> None:
        text = _config(
            "ip dhcp excluded-address 10.0.10.1 10.0.10.99\n"
            "ip dhcp excluded-address 10.0.10.201 10.0.10.254\n",
            VLAN10, POOL10,
        )
        assert _pools(text) == [("Vlan10", "10.0.10.0/24", "10.0.10.100", "10.0.10.200")]
        assert _rows(text) == []

    def test_one_excluded_address(self) -> None:
        text = _config("ip dhcp excluded-address 10.0.10.2\n", VLAN10, POOL10)
        assert _pools(text)[0][2:] == ("10.0.10.3", "10.0.10.254")

    def test_an_address_that_answers_for_a_router_is_not_handed_out(self) -> None:
        # The server pings an address before it assigns it: the default
        # router and a virtual router answer for theirs.
        text = _config(
            "interface Vlan10\n ip address 10.0.10.2 255.255.255.0\n"
            " vrrp 1 ip 10.0.10.3\n",
            "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n default-router 10.0.10.1\n",
        )
        assert _pools(text)[0][2:] == ("10.0.10.4", "10.0.10.254")

    def test_a_relayed_pool_is_on_no_interface(self) -> None:
        # A pool whose subnet is on none of the device's interfaces
        # serves clients a relay forwards.
        text = _config(VLAN10, "ip dhcp pool FAR\n network 192.168.50.0 255.255.255.0\n")
        assert _pools(text) == [("", "192.168.50.0/24", "192.168.50.1", "192.168.50.254")]

    @pytest.mark.parametrize(("line", "network"), [
        (" network 10.0.10.0 /24", "10.0.10.0/24"),
        (" network 10.0.10.0/24", "10.0.10.0/24"),
        (" network 10.0.0.0", "10.0.0.0/8"),          # the natural mask
        (" network 172.16.0.0", "172.16.0.0/16"),
        (" network 192.168.1.0", "192.168.1.0/24"),
    ])
    def test_every_form_of_the_network(self, line: str, network: str) -> None:
        assert _pools(_config(f"ip dhcp pool P\n{line}\n"))[0][1] == network

    def test_the_vrf_of_a_pool(self) -> None:
        # A global exclusion is not an exclusion of a pool of a VRF.
        text = _config(
            "ip dhcp excluded-address 172.16.0.1 172.16.0.200\n"
            "ip dhcp excluded-address vrf GUEST 172.16.0.1 172.16.0.9\n",
            "interface Vlan20\n vrf forwarding GUEST\n ip address 172.16.0.1 255.255.255.0\n",
            "interface Vlan21\n ip address 172.16.0.1 255.255.255.0\n",
            "ip dhcp pool GUESTS\n vrf GUEST\n network 172.16.0.0 255.255.255.0\n",
        )
        assert _pools(text) == [("Vlan20", "172.16.0.0/24", "172.16.0.10", "172.16.0.254")]

    def test_a_pool_of_a_vrf_no_interface_serves_is_said(self) -> None:
        text = _config(VLAN10, "ip dhcp pool G\n vrf GUEST\n network 10.0.10.0 255.255.255.0\n")
        assert _pools(text)[0][0] == ""
        assert any(row.startswith("ip dhcp pool vrf (in pool G:") for row in _rows(text))


class TestEveryRunIsHeld:
    def test_a_pool_split_in_two_holds_both_runs(self) -> None:
        text = _config("ip dhcp excluded-address 10.0.10.100 10.0.10.109\n", VLAN10, POOL10)
        # The larger is the pool's range; the other is beside it.
        assert _pools(text)[0][2:] == ("10.0.10.110", "10.0.10.254")
        assert _beside(text) == [[("10.0.10.2", "10.0.10.99")]]
        assert _rows(text) == []

    def test_several_exclusions_leave_several_runs_in_address_order(self) -> None:
        text = _config(
            "ip dhcp excluded-address 10.0.10.20 10.0.10.29\n"
            "ip dhcp excluded-address 10.0.10.50\n"
            "ip dhcp excluded-address 10.0.10.200 10.0.10.254\n",
            VLAN10, POOL10,
        )
        assert _pools(text)[0][2:] == ("10.0.10.51", "10.0.10.199")
        assert _beside(text) == [[("10.0.10.2", "10.0.10.19"), ("10.0.10.30", "10.0.10.49")]]

    def test_the_devices_own_address_cuts_a_pool_too(self) -> None:
        text = _config(
            "interface Vlan10\n ip address 10.0.10.100 255.255.255.0\n",
            "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n",
        )
        assert _pools(text)[0][2:] == ("10.0.10.101", "10.0.10.254")
        assert _beside(text) == [[("10.0.10.1", "10.0.10.99")]]

    def test_of_two_as_large_the_lower_is_the_pools_range(self) -> None:
        text = _config(
            "ip dhcp excluded-address 10.0.10.1 10.0.10.9\n"
            "ip dhcp excluded-address 10.0.10.20 10.0.10.29\n"
            "ip dhcp excluded-address 10.0.10.40 10.0.10.254\n",
            "interface Vlan10\n ip address 10.0.10.9 255.255.255.0\n", POOL10,
        )
        assert _pools(text)[0][2:] == ("10.0.10.10", "10.0.10.19")
        assert _beside(text) == [[("10.0.10.30", "10.0.10.39")]]

    def test_a_pool_of_one_run_holds_nothing_beside_it(self) -> None:
        assert _beside(_config(VLAN10, POOL10)) == [[]]


class TestWhatTheTreeHasNoPlaceFor:

    def test_a_pool_with_nothing_to_hand_out_is_not_a_pool(self) -> None:
        text = _config("ip dhcp excluded-address 10.0.10.1 10.0.10.254\n", VLAN10, POOL10)
        assert _pools(text) == []
        assert [row.split(" (")[0] for row in _rows(text)] == ["ip dhcp pool excluded-address"]

    def test_a_manual_binding_is_not_a_pool(self) -> None:
        text = _config(
            VLAN10,
            "ip dhcp pool PHONE\n host 10.0.10.150 255.255.255.0\n"
            " client-identifier 0100.1122.3344.55\n",
        )
        assert _pools(text) == []
        assert [row.split(" (")[0] for row in _rows(text)] == [
            "ip dhcp pool host", "ip dhcp pool client-identifier", "ip dhcp pool network",
        ]

    def test_a_secondary_subnet_and_a_second_router(self) -> None:
        text = _config(
            VLAN10,
            "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n"
            " network 10.0.11.0 255.255.255.0 secondary\n"
            " default-router 10.0.10.1 10.0.10.2\n",
        )
        tree = IOS.parse(text)
        assert tree.dhcp_servers[0].network == "10.0.10.0/24"
        assert tree.dhcp_servers[0].gateway == "10.0.10.1"
        assert [row.split(" (")[0] for row in _rows(text)] == [
            "ip dhcp pool network secondary", "ip dhcp pool default-router",
        ]

    def test_a_row_names_the_kind_and_never_a_value(self) -> None:
        text = _config(VLAN10, POOL10.replace("USERS", "P1"), (
            "ip dhcp pool P2\n network 10.0.20.0 255.255.255.0\n"
            " option 150 ip 192.0.2.10\n"
        ), "ip dhcp pool P3\n network 10.0.30.0 255.255.255.0\n option 43 hex f104c0000201\n")
        rows = _rows(text)
        assert rows == ["ip dhcp pool option (in pools P2, P3: a DHCP option; not translated)"]
        assert "192.0.2.10" not in " ".join(rows) and "f104" not in " ".join(rows)

    def test_an_exclusion_in_a_form_not_read_is_said(self) -> None:
        text = _config("ip dhcp excluded-address 10.0.10.9 10.0.10.1\n", VLAN10, POOL10)
        assert any(row.startswith("ip dhcp excluded-address (1 line ") for row in _rows(text))

    def test_the_last_dns_server_line_is_the_pools(self) -> None:
        # A second ``dns-server`` line replaces the first.
        text = _config(VLAN10, POOL10 + " dns-server 198.51.100.1 198.51.100.2\n"
                       " dns-server 198.51.100.3\n")
        assert IOS.parse(text).dhcp_servers[0].dns_servers == ["198.51.100.3"]


class TestAServerThatIsOff:
    def test_no_pool_is_in_force(self) -> None:
        text = _config("no service dhcp\n", VLAN10, POOL10)
        tree = IOS.parse(text)
        assert tree.dhcp_servers == []
        rows = [row for row in tree.dropped_tier3_sections if is_left_out_row(row)]
        assert rows and all(row.startswith("disabled: ip dhcp pool USERS") for row in rows)

    def test_the_last_line_is_the_devices(self) -> None:
        text = _config("no service dhcp\nservice dhcp\n", VLAN10, POOL10)
        assert len(IOS.parse(text).dhcp_servers) == 1


# --- the renderer -------------------------------------------------------------


class TestARangeIsWrittenAsItsExclusions:
    def test_a_range_from_another_vendor(self) -> None:
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan10", network="10.0.10.0/24",
                               start_ip="10.0.10.100", end_ip="10.0.10.200",
                               gateway="10.0.10.1")],
            [_iface("Vlan10", "10.0.10.1")],
        )
        out = IOS.render(tree)
        assert [line for line in out.splitlines() if "excluded-address" in line] == [
            # The interface's own .1 is excluded by the server itself.
            "ip dhcp excluded-address 10.0.10.2 10.0.10.99",
            "ip dhcp excluded-address 10.0.10.201 10.0.10.254",
        ]
        back = IOS.parse(out).dhcp_servers[0]
        assert (back.interface, back.start_ip, back.end_ip) == ("Vlan10", "10.0.10.100", "10.0.10.200")
        assert IOS.render_warnings(tree) == []

    def test_a_pool_of_a_vrf(self) -> None:
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan20", network="172.16.0.0/24",
                               start_ip="172.16.0.10", end_ip="172.16.0.254")],
            [_iface("Vlan20", "172.16.0.1", vrf="GUEST")],
        )
        lines = IOS.render(tree).splitlines()
        stanza = lines[lines.index("ip dhcp pool Vlan20"):][:3]
        assert stanza == ["ip dhcp pool Vlan20", " vrf GUEST", " network 172.16.0.0 255.255.255.0"]
        excluded = [line for line in lines if "excluded-address" in line]
        assert excluded[0].startswith("! ip dhcp excluded-address vrf GUEST -- review:")
        assert excluded[1:] == ["ip dhcp excluded-address vrf GUEST 172.16.0.2 172.16.0.9"]
        back = IOS.parse("\n".join(lines)).dhcp_servers[0]
        assert (back.interface, back.start_ip, back.end_ip) == ("Vlan20", "172.16.0.10", "172.16.0.254")

    def test_dns_servers_go_on_one_line(self) -> None:
        tree = _tree(
            [CanonicalDHCPPool(network="10.0.10.0/24", dns_servers=["198.51.100.1", "198.51.100.2"])],
            [],
        )
        out = IOS.render(tree)
        assert " dns-server 198.51.100.1 198.51.100.2" in out.splitlines()
        assert IOS.parse(out).dhcp_servers[0].dns_servers == ["198.51.100.1", "198.51.100.2"]

    def test_a_pool_not_served_where_the_source_serves_it_is_said(self) -> None:
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan10", network="10.0.10.0/24")],
            [_iface("Vlan10", "10.9.9.1")],
        )
        assert " ! review: the source serves this pool on Vlan10;" in IOS.render(tree)
        assert len(IOS.render_warnings(tree)) == 1

    def test_a_range_outside_its_network_is_said(self) -> None:
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan10", network="10.0.10.0/24",
                               start_ip="10.0.11.1", end_ip="10.0.11.9")],
            [_iface("Vlan10", "10.0.10.1")],
        )
        out = IOS.render(tree)
        assert "excluded-address" not in out
        assert " ! review: the range 10.0.11.1-10.0.11.9 is not written:" in out
        assert len(IOS.render_warnings(tree)) == 1

    def test_a_virtual_router_is_written_as_an_exclusion(self) -> None:
        # Not the interface's own: the server does not leave it out by
        # itself, so the output says it.
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan10", network="10.0.10.0/24",
                               start_ip="10.0.10.4", end_ip="10.0.10.254")],
            [_iface("Vlan10", "10.0.10.2", vrrp_groups=[
                CanonicalVRRPGroup(group_id=1, virtual_ips=["10.0.10.1"])])],
        )
        excluded = [line for line in IOS.render(tree).splitlines() if "excluded-address" in line]
        assert excluded == ["ip dhcp excluded-address 10.0.10.1", "ip dhcp excluded-address 10.0.10.3"]

    @pytest.mark.parametrize("ends", [{}, {"start_ip": "10.0.10.4", "end_ip": "10.0.10.9"}])
    def test_a_pool_with_no_network_is_not_written_and_is_said(self, ends: dict[str, str]) -> None:
        # A pool hands out the addresses of its network: written with
        # its options alone, it would be a pool that hands out nothing,
        # and the parser reads no pool of it.
        tree = _tree(
            [CanonicalDHCPPool(interface="Vlan10", gateway="10.0.10.1", **ends)],
            [_iface("Vlan10", "10.0.10.1")],
        )
        out = IOS.render(tree)
        assert "ip dhcp pool" not in out
        assert "excluded-address" not in out
        assert "! review: a DHCP pool of the source (Vlan10) is not written: it states no network" in out
        assert IOS.render_warnings(tree) == [
            "IOS-XE DHCP pool Vlan10: it is not written, since it states no network; "
            "a review line in the output says so.",
        ]
        assert IOS.parse(out).dhcp_servers == []


class TestTheRunsBeside:
    """A run a pool hands out beside its range is written as the
    exclusions around it, and one that cannot be written is said."""

    @staticmethod
    def _pool(*more: tuple[str, str], **kw) -> CanonicalDHCPPool:
        base: dict = {
            "interface": "Vlan10", "network": "10.0.10.0/24", "gateway": "10.0.10.1",
            "start_ip": "10.0.10.100", "end_ip": "10.0.10.199",
            "more_ranges": [CanonicalDHCPRange(start_ip=a, end_ip=b) for a, b in more],
        }
        base.update(kw)
        return CanonicalDHCPPool(**base)

    @staticmethod
    def _render(pool: CanonicalDHCPPool) -> tuple[CanonicalIntent, list[str]]:
        tree = _tree([pool], [_iface("Vlan10", "10.0.10.1")])
        return tree, IOS.render(tree).splitlines()

    @staticmethod
    def _excluded(lines: list[str]) -> list[str]:
        return [line for line in lines if line.startswith("ip dhcp excluded-address")]

    @staticmethod
    def _back(lines: list[str]) -> tuple[str, str, list[tuple[str, str]]]:
        (pool,) = IOS.parse("\n".join(lines)).dhcp_servers
        return pool.start_ip, pool.end_ip, [(r.start_ip, r.end_ip) for r in pool.more_ranges]

    def test_each_is_written_as_the_exclusions_around_it(self) -> None:
        tree, lines = self._render(self._pool(
            ("10.0.10.220", "10.0.10.254"), ("10.0.10.10", "10.0.10.49"),
        ))
        assert self._excluded(lines) == [
            # The interface's own .1 is excluded by the server itself.
            "ip dhcp excluded-address 10.0.10.2 10.0.10.9",
            "ip dhcp excluded-address 10.0.10.50 10.0.10.99",
            "ip dhcp excluded-address 10.0.10.200 10.0.10.219",
        ]
        assert self._back(lines) == (
            "10.0.10.100", "10.0.10.199",
            [("10.0.10.10", "10.0.10.49"), ("10.0.10.220", "10.0.10.254")],
        )
        assert IOS.render_warnings(tree) == []

    def test_a_run_that_meets_the_range_is_handed_out_with_it(self) -> None:
        # No exclusion stands between the two, so the server hands out
        # one run: every address the source did.
        tree, lines = self._render(self._pool(("10.0.10.200", "10.0.10.254")))
        assert self._excluded(lines) == ["ip dhcp excluded-address 10.0.10.2 10.0.10.99"]
        assert self._back(lines) == ("10.0.10.100", "10.0.10.254", [])
        assert IOS.render_warnings(tree) == []

    @pytest.mark.parametrize(("run", "why"), [
        (("", "10.0.10.20"), "it does not state both its ends"),
        (("10.0.10.10", ""), "it does not state both its ends"),
        (("10.0.10.x", "10.0.10.20"), "an end of it is not an IPv4 address"),
        (("10.0.10.20", "10.0.10.10"), "its first address is above its last"),
        (("10.0.11.10", "10.0.11.20"), "it is not inside the network 10.0.10.0/24"),
        (("10.0.10.0", "10.0.10.20"), "it is not inside the network 10.0.10.0/24"),
        (("10.0.10.240", "10.0.10.255"), "it is not inside the network 10.0.10.0/24"),
        (("10.0.10.150", "10.0.10.160"), "it shares an address with another range of this pool"),
        (("10.0.10.50", "10.0.10.100"), "it shares an address with another range of this pool"),
    ])
    def test_a_run_that_cannot_be_written_is_said(self, run: tuple[str, str], why: str) -> None:
        tree, lines = self._render(self._pool(run))
        start, end = run
        assert (
            f" ! review: the range {start or '(none)'}-{end or '(none)'} of this pool is "
            f"not written: {why}"
        ) in lines
        assert IOS.render_warnings(tree) == [
            f"IOS-XE DHCP pool 10.0.10.0/24: a range of it is not written, since {why}; "
            "a review line in the pool says so.",
        ]
        # The pool's own range is written all the same.
        assert self._excluded(lines) == [
            "ip dhcp excluded-address 10.0.10.2 10.0.10.99",
            "ip dhcp excluded-address 10.0.10.200 10.0.10.254",
        ]
        assert self._back(lines) == ("10.0.10.100", "10.0.10.199", [])

    def test_of_two_runs_that_overlap_the_first_is_written(self) -> None:
        tree, lines = self._render(self._pool(
            ("10.0.10.20", "10.0.10.49"), ("10.0.10.10", "10.0.10.30"),
        ))
        assert (
            " ! review: the range 10.0.10.20-10.0.10.49 of this pool is not written: "
            "it shares an address with another range of this pool"
        ) in lines
        assert self._back(lines) == ("10.0.10.100", "10.0.10.199", [("10.0.10.10", "10.0.10.30")])
        assert len(IOS.render_warnings(tree)) == 1

    @pytest.mark.parametrize("own", [
        pytest.param({"start_ip": "", "end_ip": ""}, id="no range"),
        pytest.param({"start_ip": "10.0.11.1", "end_ip": "10.0.11.9"}, id="a range outside"),
    ])
    def test_beside_a_pool_that_hands_out_its_whole_network_none_is_written(
        self, own: dict[str, str],
    ) -> None:
        tree, lines = self._render(self._pool(("10.0.10.10", "10.0.10.49"), **own))
        assert self._excluded(lines) == []
        assert (
            " ! review: the range 10.0.10.10-10.0.10.49 of this pool is not written: "
            "this pool hands out every address of its network"
        ) in lines
        assert self._back(lines) == ("10.0.10.2", "10.0.10.254", [])
        assert len(IOS.render_warnings(tree)) == (1 if not own["start_ip"] else 2)

    def test_a_pool_of_a_vrf_takes_the_vrf_form_for_every_run(self) -> None:
        tree = _tree(
            [self._pool(("10.0.10.10", "10.0.10.49"), interface="Vlan20")],
            [_iface("Vlan20", "10.0.10.1", vrf="GUEST")],
        )
        lines = IOS.render(tree).splitlines()
        assert self._excluded(lines) == [
            "ip dhcp excluded-address vrf GUEST 10.0.10.2 10.0.10.9",
            "ip dhcp excluded-address vrf GUEST 10.0.10.50 10.0.10.99",
            "ip dhcp excluded-address vrf GUEST 10.0.10.200 10.0.10.254",
        ]
        assert self._back(lines) == ("10.0.10.100", "10.0.10.199", [("10.0.10.10", "10.0.10.49")])


# --- through the pipeline -----------------------------------------------------


SOURCE = _config(
    "ip dhcp excluded-address 10.0.10.1 10.0.10.99\n",
    "interface GigabitEthernet1/0/1\n no switchport\n ip address 10.0.10.1 255.255.255.0\n",
    "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n default-router 10.0.10.1\n",
)


@pytest.mark.parametrize("target", [
    name for name in ("juniper_junos", "fortigate_cli", "opnsense", "arista_eos", "mikrotik_routeros")
    if name in list_public_codecs()
])
def test_the_range_reaches_every_target_that_writes_one(target: str) -> None:
    codec = get_codec(target)
    job = run_plan(IOS, codec, SOURCE, force=True)
    assert job.status in ("completed", "partial"), job.error
    pools = codec.parse(job.rendered or "").dhcp_servers
    assert [(p.start_ip, p.end_ip) for p in pools] == [("10.0.10.100", "10.0.10.254")]


SPLIT = _config(
    "ip dhcp excluded-address 10.0.10.1 10.0.10.49\n"
    "ip dhcp excluded-address 10.0.10.100 10.0.10.109\n",
    "interface GigabitEthernet1/0/1\n no switchport\n ip address 10.0.10.1 255.255.255.0\n",
    "ip dhcp pool USERS\n network 10.0.10.0 255.255.255.0\n default-router 10.0.10.1\n",
)


@pytest.mark.parametrize("target", sorted(WRITES_EVERY_RUN))
def test_every_run_reaches_every_target_that_writes_them(target: str) -> None:
    codec = get_codec(target)
    job = run_plan(IOS, codec, SPLIT, force=True)
    assert job.status in ("completed", "partial"), job.error
    assert MORE_RANGES not in {u.path for u in job.validation.unsupported_paths}
    pools = codec.parse(job.rendered or "").dhcp_servers
    assert [
        (p.start_ip, p.end_ip, [(r.start_ip, r.end_ip) for r in p.more_ranges]) for p in pools
    ] == [("10.0.10.110", "10.0.10.254", [("10.0.10.50", "10.0.10.99")])]


@pytest.mark.parametrize("target", sorted(WRITES_ONE_RUN - WRITES_EVERY_RUN))
def test_onto_a_target_that_writes_one_run_the_job_is_held(target: str) -> None:
    job = run_plan(IOS, get_codec(target), SPLIT, force=True)
    assert job.status == "partial"
    assert MORE_RANGES in {u.path for u in job.validation.unsupported_paths}


def test_a_pool_is_read_in_time_however_many_there_are() -> None:
    # One pass over the lines, and one look at the spans of a network:
    # a config of thousands of pools and exclusions is read in time
    # that grows with its length.
    lines = []
    for n in range(2000):
        a, b = divmod(n, 250)
        lines.append(f"ip dhcp excluded-address 10.{a}.{b}.1 10.{a}.{b}.9")
    for n in range(2000):
        a, b = divmod(n, 250)
        lines += [f"ip dhcp pool P{n}", f" network 10.{a}.{b}.0 255.255.255.0", "!"]
    started = time.perf_counter()
    tree = IOS.parse("hostname R1\n" + "\n".join(lines) + "\nend\n")
    assert len(tree.dhcp_servers) == 2000
    assert time.perf_counter() - started < 20
