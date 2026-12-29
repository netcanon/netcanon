"""What an AOS-CX interface states and no reader takes is said, by its interface.

Three things an AOS-CX config commonly states under an interface were
read by nothing and named by no row: a VRRP group (``vrrp <id>
address-family ipv4``, with the lines indented below it; such a
block is read now, ``test_a_vrrp_group_is_read.py``, and a ``vrrp``
line of another form is the row read here), the IPv6
active gateway (``active-gateway ipv6 <vip>`` and its ``mac`` line), and
the management port's gateway (``default-gateway`` under ``interface
mgmt``; read now, ``test_the_management_vrf.py``, and one that is no
address of a router is the row read here).  Each was lost with nothing said, AOS-CX to AOS-CX included,
and two of them are in the committed inputs.  And a ``vrrp`` block's
own ``shutdown`` was read as the interface's.  (The management port's
address, ``ip static``, is read: ``test_the_management_address.py``;
and so is the IPv6 active gateway, ``test_an_ipv6_active_gateway.py``,
so that only one no address of the interface holds is a row here.)

Read here: each form, with the row it gives typed by hand; the block's
lines kept from the interface; the lines after the block read as the
interface's; one row a kind, naming a few interfaces and counting them
all; and every committed input whose text holds such a line, found by a
pattern of this module's own, has the row.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import is_left_out_row
from netcanon.migration.codecs.registry import get_codec

AOSCX = get_codec("aruba_aoscx")
HEAD = "!Version ArubaOS-CX FL.10.13.1000\nhostname sw1\n"
FIXTURES = Path(__file__).resolve().parents[5] / "tests/fixtures/real/aruba_aoscx"


def _rows(text: str) -> list[str]:
    return AOSCX.parse(HEAD + text).dropped_tier3_sections


def _iface(text: str, name: str):
    return next(i for i in AOSCX.parse(HEAD + text).interfaces if i.name == name)


#: A ``vrrp`` block that is not of the form read: a VRID above 255.
_VRRP = (
    "interface vlan10\n"
    "    ip address 192.0.2.1/24\n"
    "    vrrp 300 address-family ipv4\n"
    "        address 192.0.2.254 primary\n"
    "        priority 200\n"
    "        shutdown\n"
    "        exit\n"
    "    description after the group\n"
)


_ROW = (
    "interface vrrp: the VRRP groups of {count} interface(s) ({names}) that are "
    "not a `vrrp <id> address-family ipv4|ipv6` block are not translated"
)


class TestEachForm:
    def test_a_vrrp_group(self) -> None:
        assert _rows(_VRRP) == [_ROW.format(count=1, names="vlan10")]

    def test_an_ipv6_active_gateway_no_address_holds(self) -> None:
        # The gateway is read (``test_an_ipv6_active_gateway.py``); one
        # that no global address of the interface holds is not placed.
        text = (
            "interface vlan10\n"
            "    ipv6 address 2001:db8::1/64\n"
            "    active-gateway ipv6 mac 12:00:00:00:00:01\n"
            "    active-gateway ipv6 2001:db8:1::fe\n"
        )
        assert _rows(text) == [
            "interface active-gateway ipv6: the IPv6 active gateway of 1 interface(s) "
            "(vlan10) is not translated",
        ]

    def test_the_ipv4_active_gateway_is_still_read(self) -> None:
        text = (
            "interface vlan10\n"
            "    ip address 192.0.2.1/24\n"
            "    active-gateway ip mac 12:00:00:00:00:01\n"
            "    active-gateway ip 192.0.2.254\n"
        )
        assert _rows(text) == []
        assert _iface(text, "vlan10").ipv4_addresses[0].virtual_gateway_address == "192.0.2.254"

    def test_the_management_gateway(self) -> None:
        text = (
            "interface mgmt\n"
            "    no shutdown\n"
            "    ip static 198.51.100.10/24\n"
            "    default-gateway gw1\n"
        )
        assert _rows(text) == [
            "interface default-gateway: the default gateway of 1 interface(s) "
            "(mgmt) is not read; the job is partial for this",
        ]
        assert [a.ip for a in _iface(text, "mgmt").ipv4_addresses] == ["198.51.100.10"]

    @pytest.mark.parametrize("line", [
        "ip static 2001:db8::10/64",
        "ip static 198.51.100.10 255.255.255.0",
        "ip static 198.51.100.10/33",
        "ip static 198.51.100.300/24",
    ])
    def test_an_ip_static_not_read_is_said(self, line: str) -> None:
        text = f"interface mgmt\n    no shutdown\n    {line}\n"
        assert _rows(text) == [
            "interface ip static: the `ip static` address of 1 interface(s) (mgmt) is not read; "
            "the job is partial for this",
        ]
        assert _iface(text, "mgmt").ipv4_addresses == []

    def test_a_second_ip_static_is_said(self) -> None:
        text = (
            "interface mgmt\n    ip static 198.51.100.10/24\n"
            "    ip static 198.51.100.11/24\n"
        )
        assert _rows(text) == [
            "interface ip static: the `ip static` address of 1 interface(s) (mgmt) is not read; "
            "the job is partial for this",
        ]
        assert [a.ip for a in _iface(text, "mgmt").ipv4_addresses] == ["198.51.100.10"]

    def test_an_ip_dhcp_of_another_interface_is_said(self) -> None:
        text = "interface 1/1/1\n    routing\n    ip dhcp\n"
        assert _rows(text) == [
            "interface ip dhcp: the DHCP client (`ip dhcp`) of 1 interface(s) (1/1/1) "
            "is not read; the job is partial for this",
        ]
        assert _iface(text, "1/1/1").dhcp_client is False

    def test_the_management_ip_dhcp_is_read(self) -> None:
        text = "interface mgmt\n    no shutdown\n    ip dhcp\n"
        assert _rows(text) == []
        assert _iface(text, "mgmt").dhcp_client is True

    def test_an_ip_static_of_another_interface_is_said(self) -> None:
        text = "interface 1/1/1\n    routing\n    ip static 198.51.100.10/24\n"
        assert _rows(text) == [
            "interface ip static: the `ip static` address of 1 interface(s) (1/1/1) is not read; "
            "the job is partial for this",
        ]
        assert _iface(text, "1/1/1").ipv4_addresses == []

    def test_no_row_is_a_left_out_row(self) -> None:
        # Each is in force on the switch: a section not translated, not
        # a statement the device holds and does not run.
        text = _VRRP + "interface mgmt\n    default-gateway gw1\n"
        rows = _rows(text)
        assert len(rows) == 2
        assert not any(is_left_out_row(r) for r in rows)


class TestTheBlockIsTheGroups:
    def test_its_shutdown_is_not_the_interfaces(self) -> None:
        port = (
            "interface 1/1/1\n"
            "    no shutdown\n"
            "    ip address 192.0.2.1/24\n"
            "    vrrp 1 address-family ipv4\n"
            "        address 192.0.2.254 primary\n"
            "        shutdown\n"
            "        exit\n"
        )
        assert _iface(port, "1/1/1").enabled is True

    def test_a_line_after_the_block_is_the_interfaces(self) -> None:
        assert _iface(_VRRP, "vlan10").description == "after the group"

    def test_with_no_exit_the_block_ends_where_its_indentation_does(self) -> None:
        text = (
            "interface 1/1/1\n"
            "    vrrp 1 address-family ipv4\n"
            "        address 192.0.2.254 primary\n"
            "        no shutdown\n"
            "    ip address 192.0.2.1/24\n"
        )
        iface = _iface(text, "1/1/1")
        assert [a.ip for a in iface.ipv4_addresses] == ["192.0.2.1"]
        # A port is down until it says otherwise; the group's ``no
        # shutdown`` is not the port's.
        assert iface.enabled is False


class TestOneRowAKind:
    def test_a_few_are_named_and_all_are_counted(self) -> None:
        text = "".join(
            f"interface vlan{n}\n    ip address 10.{n}.0.1/24\n"
            f"    vrrp {n + 255} address-family ipv4\n        address 10.{n}.0.254 primary\n"
            for n in range(1, 41)
        )
        assert _rows(text) == [
            _ROW.format(count=40, names="vlan1, vlan2, vlan3, ..."),
        ]

    def test_two_groups_on_one_interface_name_it_once(self) -> None:
        text = _VRRP.replace(
            "    description after the group\n",
            "    vrrp 311 address-family ipv6\n        address fe80::1 primary\n",
        )
        assert _rows(text) == [_ROW.format(count=1, names="vlan10")]


_VRRP_LINE = re.compile(r"^[ \t]+vrrp[ \t]+([0-9]+)\b(.*)$", re.MULTILINE)
_A_BLOCK = re.compile(r"[ \t]+address-family[ \t]+ipv[46][ \t]*", re.IGNORECASE)


def _a_vrrp_line_not_a_block(text: str) -> bool:
    # A VRID of 1 to 255 and ``address-family ipv4|ipv6`` is read.
    return any(
        not (len(m[1]) <= 3 and 1 <= int(m[1]) <= 255 and _A_BLOCK.fullmatch(m[2]))
        for m in _VRRP_LINE.finditer(text)
    )


# This module's own reading of the text: an indented line of each form.
_FORMS: dict[str, Callable[[str], object]] = {
    "interface vrrp: ": _a_vrrp_line_not_a_block,
    # A gateway that is an address is read: only another word is a row.
    "interface default-gateway: ": re.compile(
        r"^[ \t]+default-gateway[ \t]+(?![0-9.]+[ \t]*$)", re.MULTILINE,
    ).search,
    # A tunnel's stanza (``test_a_tunnel_is_said.py``).
    "interface tunnel: ": re.compile(r"^interface[ \t]+tunnel[ \t]+\d", re.MULTILINE).search,
}
_INPUTS = sorted(FIXTURES.glob("*.cfg"))


def test_there_are_committed_inputs() -> None:
    assert _INPUTS


@pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
def test_each_committed_input_says_what_it_holds(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    rows = AOSCX.parse(text).dropped_tier3_sections
    for prefix, form in _FORMS.items():
        held = bool(form(text))
        said = any(r.startswith(prefix) for r in rows)
        assert held == said, (prefix, held, said)
    # Every committed management address is of the form that is read.
    assert not any(r.startswith("interface ip static: ") for r in rows)


@pytest.mark.parametrize("text, prefix", [
    ("    vrrp 300 address-family ipv4\n", "interface vrrp: "),
    ("    default-gateway gw1\n", "interface default-gateway: "),
    ("interface tunnel 1\n", "interface tunnel: "),
])
def test_the_walk_sees_each_form(text: str, prefix: str) -> None:
    # No committed input holds one that is not read, so each is typed.
    assert [name for name, form in _FORMS.items() if form(text)] == [prefix]
