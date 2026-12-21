"""An interface's IPv6 settings are in ``config ipv6`` of its edit.

FortiOS states every one of them there (Fortinet, "IPv6 quick start":
``config system interface / edit port1 / config ipv6 / set ip6-address
.../64 / end``; the CLI reference, ``config system interface``, lists
``ip6-address``, ``ip6-mode``, ``autoconf`` and ``config ip6-extra-addr``
under ``config ipv6`` and none of them beside ``set ip``).  Up to 0.8.1
the renderer wrote the address and the mode in the edit itself, wrote
one address where the source has several, and read every address back as
global.

Where a line is, is read here from the text by :func:`_placed`, a reader
that knows ``config``, ``edit``, ``next`` and ``end`` and nothing of the
codec.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVlan,
)
from netcanon.migration.codecs.fortigate_cli.codec import FortiGateCLICodec

_CODEC = FortiGateCLICodec()


def _v6(ip: str, prefix_length: int = 64, scope: str = "global") -> CanonicalIPv6Address:
    return CanonicalIPv6Address(ip=ip, prefix_length=prefix_length, scope=scope)


def _port(**fields: object) -> CanonicalIntent:
    return CanonicalIntent(
        interfaces=[CanonicalInterface(name="port1", **fields)],  # type: ignore[arg-type]
    )


def _placed(text: str, edit: str = "port1") -> list[tuple[str, str]]:
    """Each statement of *edit* of ``config system interface``, with the
    path of tables it is in inside that edit (``""`` for the edit's own),
    in the order of the text."""
    stack: list[str] = []
    found: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        inside = stack[:2] == ["system interface", f'edit "{edit}"']
        if inside and line != "next":
            found.append(("/".join(stack[2:]), line))
        if line.startswith("config "):
            stack.append(line[len("config "):])
        elif line.startswith("edit "):
            stack.append(line)
        elif line in ("next", "end"):
            stack.pop()
    assert stack == [], f"a table or an entry is not closed: {stack}"
    return found


def _said(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if "# review:" in line]


# --- what is written, and where ------------------------------------------------


def test_the_address_is_in_config_ipv6() -> None:
    placed = _placed(_CODEC.render(_port(ipv6_addresses=[_v6("2001:db8::1")])))
    assert ("ipv6", "set ip6-address 2001:db8::1/64") in placed
    assert [line for where, line in placed if not where and "ip6" in line] == []


def test_every_further_address_is_an_entry_of_ip6_extra_addr() -> None:
    placed = _placed(_CODEC.render(_port(ipv6_addresses=[
        _v6("2001:db8::1"), _v6("2001:db8:1::1", 48), _v6("2001:db8:2::1", 128),
    ])))
    lines = [(where, line) for where, line in placed if where.startswith("ipv6")]
    assert lines == [
        ("ipv6", "set ip6-address 2001:db8::1/64"),
        ("ipv6", "config ip6-extra-addr"),
        ("ipv6/ip6-extra-addr", "edit 2001:db8:1::1/48"),
        ("ipv6/ip6-extra-addr", "edit 2001:db8:2::1/128"),
        ("ipv6/ip6-extra-addr", "end"),
        ("ipv6", "end"),
    ]


@pytest.mark.parametrize(("ipv4", "ipv6", "times"), [
    (1, 1, 0),
    (2, 1, 1),
    (1, 2, 1),
    (0, 2, 1),
    (2, 2, 1),
])
def test_further_addresses_are_turned_on_once(ipv4: int, ipv6: int, times: int) -> None:
    """``set secondary-IP enable`` "must be enabled" before a further
    address of either family (Fortinet, the page above)."""
    placed = _placed(_CODEC.render(_port(
        ipv4_addresses=[
            CanonicalIPv4Address(ip=f"198.51.{n}.1", prefix_length=24)
            for n in range(ipv4)
        ],
        ipv6_addresses=[_v6(f"2001:db8:{n}::1") for n in range(ipv6)],
    )))
    assert placed.count(("", "set secondary-IP enable")) == times
    if times:
        on = placed.index(("", "set secondary-IP enable"))
        tables = [
            at for at, (_, line) in enumerate(placed)
            if line in ("config secondaryip", "config ip6-extra-addr")
        ]
        assert on < min(tables)


def test_a_link_local_address_comes_after_a_routed_one() -> None:
    """``ip6-address`` is the interface's one address wherever the config
    has one address, so it is the routed one, in whatever order the
    source states them."""
    placed = _placed(_CODEC.render(_port(ipv6_addresses=[
        _v6("fe80::1", scope="link-local"), _v6("2001:db8::1"),
    ])))
    assert ("ipv6", "set ip6-address 2001:db8::1/64") in placed
    assert ("ipv6/ip6-extra-addr", "edit fe80::1/64") in placed


def test_a_link_local_address_alone_is_the_address() -> None:
    placed = _placed(_CODEC.render(_port(
        ipv6_addresses=[_v6("fe80::1", scope="link-local")],
    )))
    assert ("ipv6", "set ip6-address fe80::1/64") in placed
    assert not [line for _, line in placed if "ip6-extra-addr" in line]


def test_an_address_stated_twice_is_one_entry() -> None:
    text = _CODEC.render(_port(ipv6_addresses=[
        _v6("2001:db8::1"), _v6("2001:db8::1"),
    ]))
    assert text.count("2001:db8::1/64") == 1
    assert "ip6-extra-addr" not in text


def test_a_virtual_gateway_alone_is_no_address() -> None:
    """A row with a virtual gateway and no address of its own has nothing
    FortiOS can be told."""
    text = _CODEC.render(_port(description="lan", ipv6_addresses=[
        CanonicalIPv6Address(
            ip="", prefix_length=64, virtual_gateway_address="2001:db8::ffff",
        ),
    ]))
    assert "config ipv6" not in text


# --- the clients ---------------------------------------------------------------


@pytest.mark.parametrize(("client", "line"), [
    ("dhcp6", "set ip6-mode dhcp"),
    ("slaac", "set autoconf enable"),
])
def test_a_client_is_in_config_ipv6(client: str, line: str) -> None:
    tree = _port(dhcp_client_v6=client)
    text = _CODEC.render(tree)
    assert ("ipv6", line) in _placed(text)
    assert _said(text) == []
    assert _CODEC.parse(text).interfaces[0].dhcp_client_v6 == client


def test_slaac_stands_beside_an_address() -> None:
    placed = _placed(_CODEC.render(_port(
        dhcp_client_v6="slaac", ipv6_addresses=[_v6("2001:db8::1")],
    )))
    assert ("ipv6", "set autoconf enable") in placed
    assert ("ipv6", "set ip6-address 2001:db8::1/64") in placed


def test_a_dhcpv6_client_beside_a_routed_address_is_said() -> None:
    """The mode is one word and the addresses need ``static``: the
    address is written and the client is a comment line."""
    text = _CODEC.render(_port(
        dhcp_client_v6="dhcp6", ipv6_addresses=[_v6("2001:db8::1")],
    ))
    placed = _placed(text)
    assert ("ipv6", "set ip6-address 2001:db8::1/64") in placed
    assert not [line for _, line in placed if "ip6-mode" in line]
    (said,) = _said(text)
    assert "set ip6-mode dhcp" in said


def test_a_link_local_address_beside_a_dhcpv6_client_is_said() -> None:
    text = _CODEC.render(_port(
        dhcp_client_v6="dhcp6", ipv6_addresses=[_v6("fe80::1", scope="link-local")],
    ))
    placed = _placed(text)
    assert ("ipv6", "set ip6-mode dhcp") in placed
    assert not [line for _, line in placed if "ip6-address" in line]
    (said,) = _said(text)
    assert "fe80::1/64" in said


@pytest.mark.parametrize("client", ["track6", "6rd", "6to4"])
def test_a_client_fortios_has_no_form_for_is_said(client: str) -> None:
    text = _CODEC.render(_port(dhcp_client_v6=client))
    assert "config ipv6" not in text
    (said,) = _said(text)
    assert client in said


# --- what is read --------------------------------------------------------------


_AS_PRINTED = """config system interface
    edit "port1"
        set secondary-IP enable
        config ipv6
            set ip6-address 2001:db8::1/64
            set ip6-allowaccess ping
            config ip6-extra-addr
                edit 2001:db8:1::1/48
                next
                edit fe80::1/64
                next
                edit 2001:db8:2::1
                next
                edit ::/0
                next
            end
            set autoconf enable
        end
        set mtu-override enable
        set mtu 1400
    next
end
"""


def test_every_address_of_the_table_is_read() -> None:
    iface = _CODEC.parse(_AS_PRINTED).interfaces[0]
    assert [(a.ip, a.prefix_length, a.scope) for a in iface.ipv6_addresses] == [
        ("2001:db8::1", 64, "global"),
        ("2001:db8:1::1", 48, "global"),
        ("fe80::1", 64, "link-local"),
        # An address typed with no prefix length is taken as one host.
        ("2001:db8:2::1", 128, "global"),
    ]
    assert iface.dhcp_client_v6 == "slaac"
    assert iface.mtu == 1400


def test_the_mode_wins_over_autoconf() -> None:
    text = _AS_PRINTED.replace(
        "set ip6-allowaccess ping", "set ip6-mode dhcp",
    )
    assert _CODEC.parse(text).interfaces[0].dhcp_client_v6 == "dhcp6"


@pytest.mark.parametrize("line", [
    "set autoconf disable", "set ip6-mode static", "set ip6-mode delegated",
])
def test_no_client_is_read_from_another_setting(line: str) -> None:
    text = _AS_PRINTED.replace("set autoconf enable", line)
    assert _CODEC.parse(text).interfaces[0].dhcp_client_v6 == ""


def test_the_form_this_codec_wrote_before_is_read() -> None:
    """An output of 0.8.1 or earlier has the two settings in the edit."""
    iface = _CODEC.parse(
        "config system interface\n"
        '    edit "port1"\n'
        "        set ip6-address fe80::1/64\n"
        "        set ip6-mode dhcp\n"
        "    next\n"
        "end\n",
    ).interfaces[0]
    assert [(a.ip, a.scope) for a in iface.ipv6_addresses] == [("fe80::1", "link-local")]
    assert iface.dhcp_client_v6 == "dhcp6"


def test_a_written_interface_reads_back() -> None:
    tree = _port(
        ipv4_addresses=[
            CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24),
            CanonicalIPv4Address(ip="203.0.113.1", prefix_length=24, is_secondary=True),
        ],
        ipv6_addresses=[
            _v6("2001:db8::1"), _v6("2001:db8:1::1", 48), _v6("fe80::1", scope="link-local"),
        ],
        dhcp_client_v6="slaac",
    )
    (iface,) = _CODEC.parse(_CODEC.render(tree)).interfaces
    (stated,) = tree.interfaces
    assert iface.ipv4_addresses == stated.ipv4_addresses
    assert iface.ipv6_addresses == stated.ipv6_addresses
    assert iface.dhcp_client_v6 == "slaac"


# --- a VLAN's own interface ----------------------------------------------------


def test_a_vlans_further_addresses_are_written() -> None:
    """A VLAN that keeps its addresses on its own record is an interface
    of FortiOS, with each address the VLAN has."""
    text = _CODEC.render(CanonicalIntent(vlans=[CanonicalVlan(id=10, ipv4_addresses=[
        CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24),
        CanonicalIPv4Address(ip="", prefix_length=24, virtual_gateway_address="198.51.100.254"),
        CanonicalIPv4Address(ip="203.0.113.1", prefix_length=25, is_secondary=True),
    ])]))
    placed = _placed(text, "vlan10")
    assert ("", "set ip 198.51.100.1 255.255.255.0") in placed
    assert ("", "set secondary-IP enable") in placed
    assert ("secondaryip/edit 1", "set ip 203.0.113.1 255.255.255.128") in placed
    back = next(i for i in _CODEC.parse(text).interfaces if i.name == "vlan10")
    assert [(a.ip, a.prefix_length) for a in back.ipv4_addresses] == [
        ("198.51.100.1", 24), ("203.0.113.1", 25),
    ]


# --- the matrix ----------------------------------------------------------------


@pytest.mark.parametrize("path", [
    "/interfaces/interface/ipv6/address/scope",
    "/interfaces/interface/ipv6/address/secondary-ip",
    "/vlans/vlan/ipv4/address/secondary-ip",
])
def test_the_matrix_says_so(path: str) -> None:
    assert _CODEC.capabilities.classify(path) == "supported"
