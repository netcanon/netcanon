"""The IPv6 active gateway of an AOS-CX interface is read and written.

AOS-CX states an interface's IPv6 active gateway (the VSX distributed
gateway) as ``active-gateway ipv6 <vip>``, with its MAC on an
``active-gateway ipv6 mac <mac>`` line, as it states the IPv4 one.  Up
to 0.8.1 only the IPv4 form was read: the IPv6 one was a row, and onto
every target, AOS-CX included, the gateway was not written.

The tree holds an IPv6 address's virtual gateway, and one MAC for every
virtual gateway of a device (``anycast_gateway_mac``).  So the gateway
goes on the first global address of the interface whose network holds
it, and the MAC is the switch's: the first ``active-gateway ip mac``,
else the first ``active-gateway ipv6 mac``.  A gateway no such address
holds, a second gateway, a word that is not an IPv6 address, and a MAC
that is not the switch's are each a row.

The checks read the text with a reader of this module's own: each
``interface`` stanza's ``active-gateway`` lines, by indentation.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.aruba_aoscx import render as cx_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "aruba_aoscx"
_INPUTS = sorted(FIXTURES.glob("*.cfg"))
_CANU = FIXTURES / "canu_csm17_spine001_ipv6_vrf.cfg"

_HEADER = re.compile(r"^interface[ \t]+(\S+(?:[ \t]+\S+)?)[ \t]*$")
_V6_GATEWAY = re.compile(r"^[ \t]+active-gateway[ \t]+ipv6[ \t]+(?!mac[ \t])(\S+)[ \t]*$")
_V6_MAC = re.compile(r"^[ \t]+active-gateway[ \t]+ipv6[ \t]+mac[ \t]+(\S+)[ \t]*$")


def _gateways(text: str) -> dict[str, list[str]]:
    """Each interface's ``active-gateway ipv6 <vip>`` words, by the
    name its header writes, read from the text."""
    out: dict[str, list[str]] = {}
    name = None
    for line in text.splitlines():
        header = _HEADER.match(line)
        if header:
            name = header.group(1)
            continue
        if line and not line[0].isspace():
            name = None
            continue
        found = _V6_GATEWAY.match(line)
        if found and name is not None:
            out.setdefault(name, []).append(found.group(1))
    return out


def _macs(text: str) -> set[str]:
    return {m.group(1) for line in text.splitlines() if (m := _V6_MAC.match(line))}


def _rows(text: str) -> list[str]:
    return [r for r in AOSCX.parse(text).dropped_tier3_sections if "active-gateway" in r]


def _to(target: str, text: str, source: str = "aruba_aoscx"):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


class TestTheCommittedInputs:
    def test_the_gateway_of_the_capture_is_read(self) -> None:
        tree = AOSCX.parse(_CANU.read_text(encoding="utf-8"))
        held = [
            (i.name, a.ip, a.virtual_gateway_address)
            for i in tree.interfaces for a in i.ipv6_addresses
            if a.virtual_gateway_address
        ]
        assert held == [("vlan 6", "2001:db8:100::2", "2001:db8:100::1")]
        assert tree.anycast_gateway_mac == "12:00:00:00:6b:00"

    @pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
    def test_each_gateway_is_held_and_none_is_a_row(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8", errors="replace")
        tree = AOSCX.parse(text)
        held = {
            i.name: [a.virtual_gateway_address for a in i.ipv6_addresses
                     if a.virtual_gateway_address]
            for i in tree.interfaces
        }
        for name, vips in _gateways(text).items():
            assert held.get(name) == vips, (name, vips, held.get(name))
        assert _rows(text) == []

    def test_an_input_states_a_gateway(self) -> None:
        # Not vacuous: the walk above meets a gateway.
        assert any(_gateways(p.read_text(encoding="utf-8")) for p in _INPUTS)


class TestWritten:
    def test_onto_aoscx_the_gateway_and_its_mac_are_written(self) -> None:
        source = _CANU.read_text(encoding="utf-8")
        job = _to("aruba_aoscx", source)
        assert _gateways(job.rendered) == _gateways(source)
        assert _macs(job.rendered) == _macs(source) == {"12:00:00:00:6b:00"}

    def test_from_eos_the_gateway_is_written(self) -> None:
        eos = (
            "hostname s1\n"
            "ip virtual-router mac-address 00:1c:73:00:00:99\n"
            "interface Vlan10\n"
            "   ip address 192.0.2.2/24\n"
            "   ipv6 address 2001:db8:10::2/64\n"
            "   ipv6 virtual-router address 2001:db8:10::1\n"
        )
        job = _to("aruba_aoscx", eos, source="arista_eos")
        assert job.status is MigrationJobStatus.completed
        assert _gateways(job.rendered) == {"vlan 10": ["2001:db8:10::1"]}
        assert _macs(job.rendered) == {"00:1c:73:00:00:99"}
        lines = job.rendered.splitlines()
        assert lines.index("    ipv6 address 2001:db8:10::2/64") < lines.index(
            "    active-gateway ipv6 2001:db8:10::1"
        )

    def test_onto_eos_and_junos_the_gateway_is_written(self) -> None:
        source = _CANU.read_text(encoding="utf-8")
        eos = _to("arista_eos", source).rendered
        assert "   ipv6 virtual-router address 2001:db8:100::1" in eos.splitlines()
        junos = _to("juniper_junos", source).rendered
        assert any(
            line.endswith("address 2001:db8:100::2/64 virtual-gateway-address 2001:db8:100::1")
            for line in junos.splitlines()
        )


class TestWhatIsNotRead:
    def _one(self, *lines: str) -> str:
        return "interface vlan 20\n    ipv6 address 2001:db8:20::2/64\n" + "".join(
            f"    {line}\n" for line in lines
        )

    _ROW = (
        "interface active-gateway ipv6: the IPv6 active gateway of 1 interface(s) "
        "(vlan 20) is not translated"
    )

    def test_a_gateway_no_address_holds(self) -> None:
        assert _rows(self._one("active-gateway ipv6 2001:db8:99::1")) == [self._ROW]

    def test_a_link_local_gateway(self) -> None:
        # No global address holds it.
        assert _rows(self._one("active-gateway ipv6 fe80::1")) == [self._ROW]

    def test_a_second_gateway(self) -> None:
        text = self._one("active-gateway ipv6 2001:db8:20::1", "active-gateway ipv6 2001:db8:20::3")
        assert _rows(text) == [self._ROW]
        tree = AOSCX.parse(text)
        assert tree.interfaces[0].ipv6_addresses[0].virtual_gateway_address == "2001:db8:20::1"

    def test_a_word_that_is_not_an_address(self) -> None:
        assert _rows(self._one("active-gateway ipv6 2001:db8:20::zz")) == [self._ROW]

    def test_a_mac_that_is_not_the_switchs(self) -> None:
        text = (
            "interface vlan 30\n"
            "    ip address 198.51.100.2/24\n"
            "    active-gateway ip mac 12:00:00:00:00:02\n"
            "    active-gateway ip 198.51.100.1\n"
            + self._one("active-gateway ipv6 mac 12:00:00:00:00:01",
                        "active-gateway ipv6 2001:db8:20::1")
        )
        assert _rows(text) == [
            "interface active-gateway mac: the active-gateway MAC of 1 interface(s) "
            "(vlan 20) is not the switch's first and is not translated",
        ]
        assert AOSCX.parse(text).anycast_gateway_mac == "12:00:00:00:00:02"

    def test_the_ipv6_mac_alone_is_the_switchs(self) -> None:
        text = self._one("active-gateway ipv6 mac 12:00:00:00:00:01",
                         "active-gateway ipv6 2001:db8:20::1")
        assert _rows(text) == []
        assert AOSCX.parse(text).anycast_gateway_mac == "12:00:00:00:00:01"


class TestTheChecksCanFail:
    def test_a_gateway_not_placed_fails_the_capture(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_parse, "_gateway_of_v6", lambda raw: None)
        text = _CANU.read_text(encoding="utf-8")
        tree = AOSCX.parse(text)
        assert not any(
            a.virtual_gateway_address for i in tree.interfaces for a in i.ipv6_addresses
        )
        assert _rows(text)

    def test_a_render_that_drops_the_gateway_fails(self, monkeypatch) -> None:
        lines_of = cx_render._address_lines

        def without_v6_gateway(iface, anycast_mac):
            return [ln for ln in lines_of(iface, anycast_mac) if "active-gateway ipv6" not in ln]

        monkeypatch.setattr(cx_render, "_address_lines", without_v6_gateway)
        source = _CANU.read_text(encoding="utf-8")
        assert _gateways(_to("aruba_aoscx", source).rendered) != _gateways(source)
