"""The AOS-CX management port is in a VRF of its own, which no line states.

``interface mgmt`` prints no ``vrf attach``, and its gateway is
``default-gateway`` in its own stanza.  Up to 0.9.0 the port was read as in
no VRF, so another platform's output had it in one routing table with the
front ports, and the gateway was left out under a row that did not hold the
job.  The port is read as in VRF ``mgmt`` and the gateway as the default
route of that VRF.  Both are INFERRED (``management_vrf.py`` says from
what).

That the management ports of the other sources state their VRF, and are
read as they stand, is held here too.  For IOS-XE a committed input shows
the form; for EOS and IOS XR it is written from memory.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalEvpnType5Route,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalRoutingInstance,
    CanonicalStaticRoute,
)
from netcanon.migration.codecs.aruba_aoscx.management_vrf import give_the_management_vrf
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_intent, sanitize_text

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
HEAD = "!Version ArubaOS-CX FL.10.13.1000\nhostname sw1\n"
_STATIC = "    ip static 192.0.2.5/24\n"
_GATEWAY = "    default-gateway 192.0.2.1\n"
_PORT = "interface mgmt\n    no shutdown\n"
INPUTS = sorted(
    (Path(__file__).resolve().parents[5] / "tests/fixtures/real/aruba_aoscx").glob("*.cfg")
)


def _parse(text: str) -> CanonicalIntent:
    return AOSCX.parse(HEAD + text)


def _vrf(tree: CanonicalIntent) -> str:
    (port,) = [i for i in tree.interfaces if i.name.lower() == "mgmt"]
    return port.vrf


def _routes(tree: CanonicalIntent) -> list[tuple[str, str, str]]:
    return [(r.vrf, r.destination, r.gateway) for r in tree.static_routes]


def _instances(tree: CanonicalIntent) -> list[str]:
    return [ri.name for ri in tree.routing_instances]


def _job(text: str, target: str, source: str = "aruba_aoscx") -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _lines(job: MigrationJob) -> list[str]:
    return (job.rendered or "").splitlines()


class TestWhatIsRead:
    def test_the_port_and_its_gateway(self) -> None:
        tree = _parse(_PORT + _STATIC + _GATEWAY)
        assert _vrf(tree) == "mgmt"
        assert _instances(tree) == ["mgmt"]
        assert _routes(tree) == [("mgmt", "0.0.0.0/0", "192.0.2.1")]
        assert tree.dropped_tier3_sections == []

    def test_an_ipv6_gateway_beside_it(self) -> None:
        tree = _parse(
            _PORT + _STATIC + "    default-gateway 2001:DB8::1\n" + _GATEWAY
        )
        assert _routes(tree) == [
            ("mgmt", "0.0.0.0/0", "192.0.2.1"), ("mgmt", "::/0", "2001:db8::1"),
        ]

    @pytest.mark.parametrize("states", ["    ip dhcp\n", _STATIC])
    def test_with_no_gateway_no_route(self, states: str) -> None:
        tree = _parse(_PORT + states)
        assert (_vrf(tree), _instances(tree), _routes(tree)) == ("mgmt", ["mgmt"], [])

    def test_a_gateway_alone_is_enough(self) -> None:
        assert _vrf(_parse(_PORT + _GATEWAY)) == "mgmt"

    def test_a_route_of_the_vrf_is_enough(self) -> None:
        tree = _parse(_PORT + "ip route 198.51.100.0/24 192.0.2.9 vrf mgmt\n")
        assert (_vrf(tree), _instances(tree)) == ("mgmt", ["mgmt"])

    @pytest.mark.parametrize("more", ["", "ip route 0.0.0.0/0 192.0.2.9\n"])
    def test_a_port_that_states_nothing_is_in_no_vrf(self, more: str) -> None:
        tree = _parse(_PORT + more)
        assert (_vrf(tree), _instances(tree)) == ("", [])

    def test_with_no_port_there_is_no_vrf(self) -> None:
        tree = _parse("ntp vrf mgmt\nssh server vrf mgmt\ninterface 1/1/1\n    no shutdown\n")
        assert _instances(tree) == []

    def test_a_declared_vrf_is_not_made_twice(self) -> None:
        tree = _parse("vrf mgmt\n" + _PORT + _STATIC)
        assert _instances(tree) == ["mgmt"]

    def test_the_other_vrfs_stay_ahead_of_it(self) -> None:
        # A target numbers tables by the order of the VRFs.
        assert _instances(_parse("vrf RED\n" + _PORT + _STATIC)) == ["RED", "mgmt"]

    def test_a_front_port_stays_where_it_is(self) -> None:
        tree = _parse(_PORT + _STATIC + "interface 1/1/1\n    ip address 198.51.100.1/24\n")
        assert {i.name: i.vrf for i in tree.interfaces} == {"mgmt": "mgmt", "1/1/1": ""}

    def test_the_route_is_there_once(self) -> None:
        tree = _parse(_PORT + _STATIC + _GATEWAY + "ip route 0.0.0.0/0 192.0.2.1 vrf mgmt\n")
        assert _routes(tree) == [("mgmt", "0.0.0.0/0", "192.0.2.1")]

    def test_the_same_route_of_another_vrf_is_another(self) -> None:
        tree = _parse(_PORT + _STATIC + _GATEWAY + "ip route 0.0.0.0/0 192.0.2.1\n")
        assert _routes(tree) == [
            ("", "0.0.0.0/0", "192.0.2.1"), ("mgmt", "0.0.0.0/0", "192.0.2.1"),
        ]

    @pytest.mark.parametrize("name, vrf", [("OOB", "OOB"), ("default", "")])
    def test_a_stated_vrf_wins(self, name: str, vrf: str) -> None:
        # The tree names no VRF for the global table, ``default`` here.
        declared = "" if name == "default" else f"vrf {name}\n"
        tree = _parse(declared + _PORT + f"    vrf attach {name}\n" + _STATIC + _GATEWAY)
        assert _vrf(tree) == vrf
        assert "mgmt" not in _instances(tree)
        assert _routes(tree) == [(vrf, "0.0.0.0/0", "192.0.2.1")]

    def test_a_second_default_route_stands_beside_it(self) -> None:
        tree = _parse(_PORT + _STATIC + _GATEWAY + "ip route 0.0.0.0/0 192.0.2.2 vrf mgmt\n")
        assert _routes(tree) == [
            ("mgmt", "0.0.0.0/0", "192.0.2.2"), ("mgmt", "0.0.0.0/0", "192.0.2.1"),
        ]

    def test_what_is_there_is_not_made_again(self) -> None:
        # Asked of the function: the parse boundary merges what is twice
        # there, so a parsed tree does not show it.
        tree = CanonicalIntent(
            interfaces=[CanonicalInterface(name="mgmt")],
            routing_instances=[CanonicalRoutingInstance(name="mgmt", route_distinguisher="1:1")],
            static_routes=[CanonicalStaticRoute(
                destination="0.0.0.0/0", gateway="192.0.2.1", vrf="mgmt",
            )],
        )
        give_the_management_vrf(tree, {4: "192.0.2.1"})
        assert _instances(tree) == ["mgmt"]
        assert _routes(tree) == [("mgmt", "0.0.0.0/0", "192.0.2.1")]

    def test_a_stanza_met_twice_is_one_port(self) -> None:
        tree = _parse(_PORT + _STATIC + "interface MGMT\n" + _GATEWAY)
        assert _vrf(tree) == "mgmt"
        assert _routes(tree) == [("mgmt", "0.0.0.0/0", "192.0.2.1")]


class TestWhatIsNotRead:
    @pytest.mark.parametrize("word", [
        "gw1", "0.0.0.0", "::", "fe80::1", "224.0.0.1", "192.0.2.1/24", "192.0.2.1 5", "",
    ])
    def test_a_word_that_is_no_router(self, word: str) -> None:
        tree = _parse(_PORT + _STATIC + f"    default-gateway {word}".rstrip() + "\n")
        assert _routes(tree) == []
        (row,) = tree.dropped_tier3_sections
        assert row.startswith("interface default-gateway: ")
        assert row.endswith("the job is partial for this")

    def test_a_second_gateway_is_said(self) -> None:
        tree = _parse(_PORT + _STATIC + _GATEWAY + "    default-gateway 192.0.2.2\n")
        assert _routes(tree) == [("mgmt", "0.0.0.0/0", "192.0.2.1")]
        assert len(tree.dropped_tier3_sections) == 1

    def test_the_same_gateway_twice_is_one(self) -> None:
        assert _parse(_PORT + _STATIC + _GATEWAY * 2).dropped_tier3_sections == []

    def test_a_front_ports_gateway_is_said(self) -> None:
        tree = _parse("interface 1/1/1\n    ip address 192.0.2.5/24\n" + _GATEWAY)
        assert _routes(tree) == []
        assert len(tree.dropped_tier3_sections) == 1

    def test_the_row_holds_the_job(self) -> None:
        good = _job(HEAD + _PORT + _STATIC + _GATEWAY, "arista_eos")
        bad = _job(HEAD + _PORT + _STATIC + "    default-gateway gw1\n", "arista_eos")
        assert (good.status.value, bad.status.value) == ("completed", "partial")


_IPV4 = CanonicalIPv4Address(ip="192.0.2.5", prefix_length=24)
_IPV6 = CanonicalIPv6Address(ip="2001:db8::5", prefix_length=64)


class TestOntoAosCx:
    def test_its_own_config_comes_back(self) -> None:
        job = _job(HEAD + _PORT + _STATIC + _GATEWAY, "aruba_aoscx")
        lines = _lines(job)
        at = lines.index("interface mgmt")
        assert lines[at:at + 4] == (_PORT + _STATIC + _GATEWAY).splitlines()
        assert not any("vrf" in line or "ip route" in line for line in lines)
        assert job.status.value == "completed"

    @pytest.mark.parametrize("text", [
        _PORT + _STATIC + _GATEWAY + "    default-gateway 2001:db8::1\n",
        _PORT + "    ip dhcp\n",
        _PORT + "    ip dhcp\n" + _GATEWAY,
        _PORT,
        "vrf OOB\n" + _PORT + "    vrf attach OOB\n" + _STATIC + _GATEWAY,
        "vrf mgmt\n    rd 65000:1\n" + _PORT + _STATIC,
        _PORT + _STATIC + "ip route 198.51.100.0/24 192.0.2.9 vrf mgmt\n",
        _PORT + _STATIC + "ip route 0.0.0.0/0 192.0.2.1 distance 5 vrf mgmt\n",
        _PORT + _STATIC + "ip route 0.0.0.0/0 nullroute vrf mgmt\n",
        _PORT + _STATIC + _GATEWAY + "ip route 0.0.0.0/0 192.0.2.2 vrf mgmt\n",
    ])
    def test_a_round_trip_holds_the_tree(self, text: str) -> None:
        tree = _parse(text)
        back = AOSCX.parse(AOSCX.render(tree))
        assert _vrf(back) == _vrf(tree)
        assert _instances(back) == _instances(tree)
        assert sorted(_routes(back)) == sorted(_routes(tree))
        assert [r.metric for r in back.static_routes] == [r.metric for r in tree.static_routes]
        assert "review" not in AOSCX.render(tree)

    def test_a_client_of_its_own_keeps_its_gateway_line(self) -> None:
        text = AOSCX.render(_parse(_PORT + "    ip dhcp\n" + _GATEWAY))
        assert "    ip dhcp\n    default-gateway 192.0.2.1\n" in text

    def test_a_global_route_is_not_the_ports(self) -> None:
        text = AOSCX.render(_parse(_PORT + _STATIC + "ip route 0.0.0.0/0 198.51.100.1\n"))
        assert "\nip route 0.0.0.0/0 198.51.100.1\n" in text
        assert "default-gateway" not in text

    def test_a_port_in_another_vrf_leaves_the_vrf_of_its_name_alone(self) -> None:
        text = AOSCX.render(_parse(
            "vrf mgmt\nvrf OOB\n" + _PORT + "    vrf attach OOB\n" + _STATIC
            + "interface 1/1/1\n    vrf attach mgmt\n"
            + "ip route 0.0.0.0/0 198.51.100.1 vrf mgmt\n",
        ))
        assert "\nvrf mgmt\n" in text and "    vrf attach OOB\n" in text
        assert "\nip route 0.0.0.0/0 198.51.100.1 vrf mgmt\n" in text
        assert "default-gateway" not in text

    def test_a_vrf_with_something_of_its_own_is_declared(self) -> None:
        text = AOSCX.render(_parse("vrf mgmt\n    rd 65000:1\n" + _PORT + _STATIC))
        assert "vrf mgmt\n    rd 65000:1\n" in text

    def test_a_vrf_of_the_name_with_no_port_in_it_is_declared(self) -> None:
        text = AOSCX.render(_parse("vrf mgmt\ninterface 1/1/1\n    vrf attach mgmt\n"))
        assert "\nvrf mgmt\n" in text and "    vrf attach mgmt\n" in text

    def test_another_vendors_port_and_gateway(self) -> None:
        job = _job(_eos("ip route vrf mgmt 0.0.0.0/0 192.0.2.1"), "aruba_aoscx", "arista_eos")
        lines = _lines(job)
        assert "    default-gateway 192.0.2.1" in lines
        assert not any("vrf" in line for line in lines)
        assert job.status.value == "completed"

    @pytest.mark.parametrize("route", [
        "198.51.100.0/24 192.0.2.9", "0.0.0.0/0 192.0.2.1 200", "0.0.0.0/0 Null0",
        "0.0.0.0/0 Management1", "0.0.0.0/0 Ethernet1 192.0.2.1",
    ])
    def test_a_route_that_is_no_gateway_is_said(self, route: str) -> None:
        job = _job(_eos(f"ip route vrf mgmt {route}"), "aruba_aoscx", "arista_eos")
        said = [line for line in _lines(job) if line.startswith("! vrf mgmt -- review: ")]
        assert len(said) == 1 and route.split()[0] in said[0]
        assert any(line.startswith("ip route ") and "vrf mgmt" in line for line in _lines(job))
        assert not any("default-gateway 1" in line for line in _lines(job))
        assert job.status.value == "partial"

    def test_a_second_default_route_is_said(self) -> None:
        job = _job(
            _eos("ip route vrf mgmt 0.0.0.0/0 192.0.2.1\nip route vrf mgmt 0.0.0.0/0 192.0.2.2"),
            "aruba_aoscx", "arista_eos",
        )
        assert "    default-gateway 192.0.2.1" in _lines(job)
        assert "ip route 0.0.0.0/0 192.0.2.2 vrf mgmt" in _lines(job)
        assert job.status.value == "partial"

    def test_a_dhcp_client_is_given_no_gateway(self) -> None:
        text = _eos("ip route vrf mgmt 0.0.0.0/0 192.0.2.1", address="dhcp")
        job = _job(text, "aruba_aoscx", "arista_eos")
        assert not any("    default-gateway" in line for line in _lines(job))
        assert "ip route 0.0.0.0/0 192.0.2.1 vrf mgmt" in _lines(job)
        assert job.status.value == "partial"

    @pytest.mark.parametrize("states, written", [
        ({}, []),
        ({"ipv4_addresses": [_IPV4]}, ["192.0.2.1"]),
        ({"ipv6_addresses": [_IPV6]}, ["2001:db8::1"]),
        ({"ipv4_addresses": [_IPV4], "ipv6_addresses": [_IPV6]}, ["192.0.2.1", "2001:db8::1"]),
        ({"ipv4_addresses": [_IPV4], "dhcp_client": True}, []),
        ({"ipv6_addresses": [_IPV6], "dhcp_client_v6": "dhcp6"}, []),
        ({"ipv4_addresses": [_IPV4], "dhcp_client_v6": "dhcp6"}, ["192.0.2.1"]),
        ({"ipv6_addresses": [_IPV6], "dhcp_client": True}, ["2001:db8::1"]),
    ])
    @pytest.mark.parametrize("name", ["mgmt", "MGMT"])
    def test_a_gateway_goes_with_a_static_address_of_its_family(
        self, name: str, states: dict, written: list[str],
    ) -> None:
        text = AOSCX.render(CanonicalIntent(
            source_vendor="arista_eos",
            interfaces=[CanonicalInterface(name=name, vrf="mgmt", **states)],
            routing_instances=[CanonicalRoutingInstance(name="mgmt")],
            static_routes=[
                CanonicalStaticRoute(
                    destination="0.0.0.0/0", gateway="192.0.2.1", interface=name, vrf="mgmt",
                ),
                CanonicalStaticRoute(destination="::/0", gateway="2001:db8::1", vrf="mgmt"),
            ],
        ))
        assert re.findall(r"^    default-gateway (\S+)$", text, re.MULTILINE) == written
        assert text.count("vrf mgmt -- review: ") == (len(written) < 2)

    def test_two_ports_of_one_name_have_one_gateway(self) -> None:
        tree = get_codec("arista_eos").parse(_eos("ip route vrf mgmt 0.0.0.0/0 192.0.2.1"))
        tree.interfaces[0].name = "mgmt"
        tree.interfaces.append(tree.interfaces[0].model_copy(deep=True))
        assert AOSCX.render(tree).count("    default-gateway ") == 1


def _eos(*more: str, address: str = "192.0.2.5/24") -> str:
    return (
        "hostname s1\n!\nvrf instance mgmt\n!\ninterface Management1\n   vrf mgmt\n"
        f"   ip address {address}\n!\n" + "".join(f"{part}\n!\n" for part in more)
    )


class TestOntoTheOthers:
    @pytest.mark.parametrize("target, port, route", [
        ("arista_eos", "   vrf mgmt", "ip route vrf mgmt 0.0.0.0/0 192.0.2.1"),
        ("dell_os10", " ip vrf forwarding mgmt", "ip route vrf mgmt 0.0.0.0/0 192.0.2.1"),
        ("cisco_nxos", "  vrf member management", "  ip route 0.0.0.0/0 192.0.2.1"),
        ("cisco_iosxr", " vrf mgmt", "   0.0.0.0/0 192.0.2.1"),
    ])
    def test_the_port_and_its_route_are_in_one_vrf(
        self, target: str, port: str, route: str,
    ) -> None:
        front = "interface 1/1/1\n    no shutdown\n    ip address 198.51.100.1/24\n"
        job = _job(HEAD + front + _PORT + _STATIC + _GATEWAY, target)
        assert port in _lines(job) and route in _lines(job)
        back = get_codec(target).parse(job.rendered or "")
        vrfs = {a.ip: i.vrf for i in back.interfaces for a in i.ipv4_addresses}
        assert vrfs["198.51.100.1"] == ""
        assert vrfs["192.0.2.5"] == back.static_routes[0].vrf != ""

    @pytest.mark.parametrize("states", [
        _STATIC + _GATEWAY, "    ip dhcp\n", _STATIC + "    default-gateway 2001:db8::1\n",
    ])
    def test_onto_nxos_the_port_moves_with_nothing_said(self, states: str) -> None:
        """The config names no VRF, so there is no name to tell of."""
        job = _job(HEAD + _PORT + states, "cisco_nxos")
        assert "  vrf member management" in _lines(job)
        assert "review" not in (job.rendered or "")
        assert job.status.value == "completed"

    @pytest.mark.parametrize("vrf", ["mgmt", "OOB"])
    def test_a_vrf_the_config_names_is_said(self, vrf: str) -> None:
        """``mgmt`` written out is a name of the config's like any other."""
        text = f"vrf {vrf}\n" + _PORT + f"    vrf attach {vrf}\n" + _STATIC
        job = _job(HEAD + text, "cisco_nxos")
        (line,) = [x for x in _lines(job) if "review" in x]
        assert f"the source has the port in VRF {vrf}" in line
        assert job.status.value == "partial"

    def test_a_port_that_shares_its_vrf_stays_and_is_said(self) -> None:
        front = "interface 1/1/1\n    no shutdown\n    vrf attach mgmt\n    ip address 198.51.100.1/24\n"
        job = _job(HEAD + front + _PORT + _STATIC, "cisco_nxos")
        assert "  vrf member mgmt" in _lines(job)
        assert [x for x in _lines(job) if "VRF of its own for the management port" in x]
        assert job.status.value == "partial"

    def test_an_empty_port_says_nothing(self) -> None:
        job = _job(HEAD + _PORT, "cisco_nxos")
        assert job.status.value == "completed" and "review" not in (job.rendered or "")


@pytest.mark.parametrize("path", INPUTS, ids=lambda p: p.stem)
def test_each_committed_input(path: Path) -> None:
    """By a reading of the text of this test's own."""
    text = path.read_text(encoding="utf-8", errors="replace")
    stanza = re.search(r"^interface mgmt[ \t]*\n((?:[ \t]+.*\n)*)", text, re.MULTILINE)
    tree = AOSCX.parse(text)
    if stanza is None or not re.search(r"^[ \t]+ip (?:static|dhcp)", stanza[1], re.MULTILINE):
        assert "mgmt" not in _instances(tree)
        return
    assert "vrf attach" not in stanza[1]
    assert _vrf(tree) == "mgmt"
    gateways = re.findall(r"^[ \t]+default-gateway (\S+)", stanza[1], re.MULTILINE)
    assert [gw for vrf, _, gw in _routes(tree) if vrf == "mgmt"] == gateways


def test_some_committed_input_holds_each_form() -> None:
    texts = [p.read_text(encoding="utf-8", errors="replace") for p in INPUTS]
    assert any("\n    default-gateway " in text for text in texts)
    assert any("\ninterface mgmt\n    no shutdown\n    ip dhcp\n" in text for text in texts)


@pytest.mark.parametrize("source, text, vrf", [
    ("arista_eos", _eos(), "mgmt"),
    ("cisco_iosxe_cli", (
        "hostname s1\n!\nvrf definition Mgmt-vrf\n !\n address-family ipv4\n"
        " exit-address-family\n!\ninterface GigabitEthernet0/0\n vrf forwarding Mgmt-vrf\n"
        " ip address 192.0.2.5 255.255.255.0\n!\nend\n"
    ), "Mgmt-vrf"),
    ("cisco_iosxr", (
        "hostname s1\n!\nvrf MGMT\n!\ninterface MgmtEth0/RP0/CPU0/0\n vrf MGMT\n"
        " ipv4 address 192.0.2.5 255.255.255.0\n!\n"
    ), "MGMT"),
])
def test_the_sources_that_state_the_vrf(source: str, text: str, vrf: str) -> None:
    """Their management port is in the VRF its stanza names, and with that
    line taken out in none: no page or config seen puts it in one unsaid."""
    codec = get_codec(source)
    assert [i.vrf for i in codec.parse(text).interfaces] == [vrf]
    without = re.sub(rf"^ +(?:vrf|vrf forwarding) {vrf}\n", "", text, flags=re.MULTILINE)
    assert without != text
    assert [i.vrf for i in codec.parse(without).interfaces] == [""]


class TestTheSanitiser:
    def test_the_platforms_name_stays(self) -> None:
        text = sanitize_text(
            HEAD + "vrf Tenant_A\n" + _PORT + _STATIC + _GATEWAY
            + "interface 1/1/1\n    vrf attach Tenant_A\n", "aruba_aoscx",
        )
        assert not [s for s in text.substitutions if s.original == "mgmt"]
        assert "Tenant_A" not in text.sanitized_text
        assert "    vrf attach vrf-1\n" in text.sanitized_text
        port = text.sanitized_text.split("interface mgmt\n")[1]
        assert "    default-gateway " in port and "vrf" not in port

    @pytest.mark.parametrize("name", ["mgmt-Tenant_A", "Tenant_A-mgmt", "mgmt2", "MGMT"])
    def test_a_name_that_holds_it_is_the_operators(self, name: str) -> None:
        given = sanitize_text(
            HEAD + f"vrf {name}\ninterface 1/1/1\n    vrf attach {name}\n"
            + _PORT + _STATIC + f"ip route 0.0.0.0/0 192.0.2.1 vrf {name}\n", "aruba_aoscx",
        )
        assert name not in given.sanitized_text
        assert given.sanitized_text.count("vrf-1") == 3

    def test_an_evpn_route_of_it_is_not_said_to_change(self) -> None:
        tree = CanonicalIntent(
            source_vendor="aruba_aoscx",
            evpn_type5_routes=[
                CanonicalEvpnType5Route(vrf=name, prefix="10.1.0.0/16")
                for name in ("mgmt", "Tenant_A")
            ],
        )
        given, said = sanitize_intent(tree)
        assert [route.vrf for route in given.evpn_type5_routes] == ["mgmt", "vrf-1"]
        assert [s.original for s in said if s.category == "vrf-name"] == ["Tenant_A"]

    def test_on_another_platform_it_is_the_operators(self) -> None:
        text = sanitize_text(_eos(), "arista_eos")
        assert "vrf mgmt" not in text.sanitized_text
