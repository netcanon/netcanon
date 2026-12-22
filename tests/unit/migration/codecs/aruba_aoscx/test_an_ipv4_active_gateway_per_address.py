"""Each IPv4 active gateway of an AOS-CX interface goes on its own address.

AOS-CX states an interface's IPv4 active gateway (the VSX distributed
gateway) as ``active-gateway ip <vip>``, one line a gateway, beside the
interface's addresses.  The tree holds a gateway on an address
(``CanonicalIPv4Address.virtual_gateway_address``).  Up to 0.8.2 the
parser kept one gateway an interface, the last line's, and put it on
the interface's first address whatever its network: with a gateway for
a secondary address, the primary was read with that gateway and the
secondary with none -- and onto every target the primary's gateway was
another subnet's address, which a target that writes the gateway as an
address holds on every switch given the output.

Each gateway now goes on the first address whose network holds it.  A
second gateway of one address, a gateway no address holds, and a word
that is not an IPv4 address are each left out, and an ``interface
active-gateway ip:`` row says so.

The checks read the text with a reader of this module's own (each
``interface`` stanza's ``ip address`` and ``active-gateway ip`` lines,
by indentation) and place each gateway by a walk of the addresses, not
by the parser's lookup of networks.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from unittest import mock

import pytest

from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "aruba_aoscx"
_INPUTS = sorted(FIXTURES.glob("*.cfg"))

_HEADER = re.compile(r"^interface[ \t]+(\S+(?:[ \t]+\S+)?)[ \t]*$")
_ADDRESS = re.compile(r"^[ \t]+ip[ \t]+address[ \t]+(\S+)/(\d+)(?:[ \t]+secondary)?[ \t]*$")
_GATEWAY = re.compile(r"^[ \t]+active-gateway[ \t]+ip[ \t]+(?!mac[ \t])(\S+)[ \t]*$")

_ROW = "interface active-gateway ip:"


def _stanzas(text: str) -> dict[str, tuple[list[str], list[str]]]:
    """Each interface's ``(addresses, gateways)``, as ``ip/len`` and
    the gateway's word, in the order of the text, by the name its
    header writes."""
    out: dict[str, tuple[list[str], list[str]]] = {}
    name = None
    for line in text.splitlines():
        header = _HEADER.match(line)
        if header:
            name = header.group(1)
            out.setdefault(name, ([], []))
            continue
        if line and not line[0].isspace():
            name = None
            continue
        if name is None:
            continue
        if found := _ADDRESS.match(line):
            out[name][0].append(f"{found.group(1)}/{found.group(2)}")
        elif found := _GATEWAY.match(line):
            out[name][1].append(found.group(1))
    return out


def _expected(addresses: list[str], gateways: list[str]) -> tuple[list[str], bool]:
    """The gateway each address holds (``""`` for none), and whether
    a gateway is left: each gateway on the first address whose network
    holds it, if that address holds none yet."""
    held = [""] * len(addresses)
    left = False
    for word in gateways:
        try:
            gateway = ipaddress.IPv4Address(word)
        except ValueError:
            left = True
            continue
        for idx, address in enumerate(addresses):
            if gateway in ipaddress.IPv4Interface(address).network:
                if held[idx]:
                    left = True
                else:
                    held[idx] = str(gateway)
                break
        else:
            left = True
    return held, left


def _problems(text: str) -> list[str]:
    """Where the parse of *text* differs from :func:`_expected`, for
    each interface that states a gateway: the gateway on each address,
    and the interface named in a row where a gateway is left."""
    tree = AOSCX.parse(text)
    by_name = {i.name: i for i in tree.interfaces}
    rows = [r for r in tree.dropped_tier3_sections if r.startswith(_ROW)]
    problems: list[str] = []
    for name, (addresses, gateways) in _stanzas(text).items():
        if not gateways:
            continue
        held, left = _expected(addresses, gateways)
        iface = by_name.get(name)
        got = [a.virtual_gateway_address for a in iface.ipv4_addresses] if iface else []
        if got != held:
            problems.append(f"{name}: gateways {got}, not {held}")
        if left is not any(name in row for row in rows):
            problems.append(f"{name}: a gateway is {'left' if left else 'held'}, and the rows {rows}")
    return problems


def _stanza(*lines: str) -> str:
    return "hostname s1\ninterface vlan 10\n" + "".join(f"    {line}\n" for line in lines)


class TestTheCommittedInputs:
    @pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
    def test_each_gateway_is_on_its_address(self, path: Path) -> None:
        assert _problems(path.read_text(encoding="utf-8", errors="replace")) == []

    def test_an_input_states_a_gateway(self) -> None:
        # Not vacuous: the walk above meets a gateway.
        assert any(
            gateways
            for p in _INPUTS
            for _, gateways in _stanzas(p.read_text(encoding="utf-8", errors="replace")).values()
        )


#: Each form, and what the parse holds of it, typed by hand: the gateway
#: on each address, and whether the row names the interface.
FORMS = {
    "a gateway for each of two addresses": (
        _stanza(
            "ip address 192.0.2.2/24",
            "ip address 198.51.100.2/24 secondary",
            "active-gateway ip mac 12:00:00:00:01:00",
            "active-gateway ip 192.0.2.1",
            "active-gateway ip 198.51.100.1",
        ),
        ["192.0.2.1", "198.51.100.1"], False,
    ),
    "the secondary's gateway alone": (
        _stanza(
            "ip address 192.0.2.2/24",
            "ip address 198.51.100.2/24 secondary",
            "active-gateway ip 198.51.100.1",
        ),
        ["", "198.51.100.1"], False,
    ),
    "the gateways before the addresses": (
        _stanza(
            "active-gateway ip 198.51.100.1",
            "active-gateway ip 192.0.2.1",
            "ip address 192.0.2.2/24",
            "ip address 198.51.100.2/24 secondary",
        ),
        ["192.0.2.1", "198.51.100.1"], False,
    ),
    "a gateway no address holds": (
        _stanza("ip address 192.0.2.2/24", "active-gateway ip 203.0.113.1"),
        [""], True,
    ),
    "two gateways of one address": (
        _stanza(
            "ip address 192.0.2.2/24",
            "active-gateway ip 192.0.2.1",
            "active-gateway ip 192.0.2.3",
        ),
        ["192.0.2.1"], True,
    ),
    "a word that is not an IPv4 address": (
        _stanza("ip address 192.0.2.2/24", "active-gateway ip 192.0.2.999"),
        [""], True,
    ),
    "two addresses whose networks overlap": (
        _stanza(
            "ip address 10.1.0.2/16",
            "ip address 10.1.1.2/24 secondary",
            "active-gateway ip 10.1.1.1",
        ),
        ["10.1.1.1", ""], False,
    ),
    "a gateway and no address": (
        _stanza("active-gateway ip 192.0.2.1"),
        [], True,
    ),
}


class TestTheForms:
    @pytest.mark.parametrize("form", sorted(FORMS))
    def test_the_parse_holds_what_is_typed(self, form: str) -> None:
        text, held, row = FORMS[form]
        tree = AOSCX.parse(text)
        (iface,) = [i for i in tree.interfaces if i.name == "vlan 10"]
        assert [a.virtual_gateway_address for a in iface.ipv4_addresses] == held
        rows = [r for r in tree.dropped_tier3_sections if r.startswith(_ROW)]
        assert bool(rows) is row
        assert all("vlan 10" in r for r in rows)

    @pytest.mark.parametrize("form", sorted(FORMS))
    def test_the_reader_agrees(self, form: str) -> None:
        assert _problems(FORMS[form][0]) == []


class TestWritten:
    def test_onto_aoscx_each_gateway_is_beside_its_address(self) -> None:
        source = FORMS["a gateway for each of two addresses"][0]
        job = run_plan_with_checked_names(AOSCX, AOSCX, source, port_rename_map={})
        assert _stanzas(job.rendered)["vlan 10"] == _stanzas(source)["vlan 10"]
        assert _problems(job.rendered) == []

    def test_from_eos_each_own_gateway_is_read_back_on_its_address(self) -> None:
        eos = (
            "hostname s1\n"
            "ip virtual-router mac-address 00:1c:73:00:00:99\n"
            "vlan 10\n"
            "interface Vlan10\n"
            "   ip address virtual 192.0.2.1/24\n"
            "   ip address virtual 198.51.100.1/24 secondary\n"
        )
        job = run_plan_with_checked_names(
            get_codec("arista_eos"), AOSCX, eos, port_rename_map={},
        )
        back = AOSCX.parse(job.rendered)
        (iface,) = [i for i in back.interfaces if i.name == "vlan 10"]
        assert [(a.ip, a.virtual_gateway_address) for a in iface.ipv4_addresses] == [
            ("192.0.2.1", "192.0.2.1"), ("198.51.100.1", "198.51.100.1"),
        ]


class TestTheCheckFails:
    """The check is handed the parse of 0.8.2: the last gateway line on
    the first address."""

    @staticmethod
    def _as_it_was(raw: dict) -> dict[int, str]:
        gateways = raw.get("active_gw_ips") or []
        return {0: gateways[-1]} if gateways and raw.get("ipv4") else {}

    def test_on_the_forms(self) -> None:
        with mock.patch.object(cx_parse, "_gateways_of_v4", self._as_it_was):
            caught = {form for form, (text, _, _) in FORMS.items() if _problems(text)}
        assert caught >= {
            "a gateway for each of two addresses",
            "the secondary's gateway alone",
            "a gateway no address holds",
        }

    def test_on_the_way_back_from_eos(self) -> None:
        with (
            mock.patch.object(cx_parse, "_gateways_of_v4", self._as_it_was),
            pytest.raises(AssertionError),
        ):
            TestWritten().test_from_eos_each_own_gateway_is_read_back_on_its_address()
