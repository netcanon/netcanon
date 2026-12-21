"""An EOS gateway beside an interface's own address is read and written.

The classic EOS VARP form gives an SVI its own address and, on a line
of its own, the gateway its hosts use::

    interface Vlan10
       ip address 10.0.0.2/24
       ip virtual-router address 10.0.0.1

Arista's AVD writes that form (one ``ip virtual-router address`` line
a value, after the interface's own addresses), beside the newer
``ip address virtual`` form, whose one address is both.  Up to 0.8.1
the parser read no ``ip virtual-router address`` line and said
nothing: the gateway was in no output, EOS included, in jobs that
said ``completed``.  And the renderer wrote a gateway beside a
DIFFERENT own address (a Junos ``virtual-gateway-address``) as ``ip
address virtual <gateway>`` and then ``ip address <own>``, which the
parser read back as two addresses.

Now the line is put on the interface's own address whose subnet holds
it (``virtual_gateway_address``, the shape a Junos gateway is read
into), a value no address takes is a row that names the interface and
no value, and the renderer writes the classic form.  No committed
input has the line; the configs here are typed from the form above.
"""

from __future__ import annotations

import pytest

import netcanon.migration  # noqa: F401  (registers the codecs)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

EOS = get_codec("arista_eos")

CLASSIC = (
    "hostname leaf1\n"
    "vlan 10\n"
    "!\n"
    "interface Vlan10\n"
    "   ip address 10.0.0.2/24\n"
    "   ip address 10.9.0.2/24 secondary\n"
    "   ipv6 address 2001:db8::2/64\n"
    "   ip virtual-router address 10.0.0.1\n"
    "   ip virtual-router address 10.9.0.1/24\n"
    "   ipv6 virtual-router address 2001:db8::1\n"
    "!\n"
    "interface Vlan20\n"
    "   ip virtual-router address 10.20.0.1\n"
    "   ip address 10.20.0.2/24\n"
    "!\n"
)

JUNOS = (
    "set system host-name j1\n"
    "set vlans v10 vlan-id 10\n"
    "set vlans v10 l3-interface irb.10\n"
    "set interfaces irb unit 10 family inet address 10.0.0.2/24"
    " virtual-gateway-address 10.0.0.1\n"
    "set interfaces irb unit 10 family inet6 address 2001:db8::2/64"
    " virtual-gateway-address 2001:db8::1\n"
)


def _pairs(tree, name: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    iface = next(i for i in tree.interfaces if i.name == name)
    return (
        [(a.ip, a.virtual_gateway_address) for a in iface.ipv4_addresses],
        [(a.ip, a.virtual_gateway_address) for a in iface.ipv6_addresses],
    )


def _stanza(text: str, header: str) -> list[str]:
    lines = text.splitlines()
    at = lines.index(header)
    body = []
    for line in lines[at + 1:]:
        if not line.startswith(" "):
            break
        body.append(line.strip())
    return body


def test_each_gateway_is_on_the_address_whose_subnet_holds_it():
    tree = EOS.parse(CLASSIC)
    assert _pairs(tree, "Vlan10") == (
        [("10.0.0.2", "10.0.0.1"), ("10.9.0.2", "10.9.0.1")],
        [("2001:db8::2", "2001:db8::1")],
    )
    # The line may come before the address it serves.
    assert _pairs(tree, "Vlan20") == ([("10.20.0.2", "10.20.0.1")], [])
    assert not [r for r in tree.dropped_tier3_sections if "virtual-router" in r]


@pytest.mark.parametrize("line", [
    "ip virtual-router address 10.30.0.1",       # outside every subnet
    "ip virtual-router address 10.0.0.1/16",     # a length no address has
    "ip virtual-router address 10.0.0.2",        # the address itself
    "ip virtual-router address gateway",         # not an address
    "ip virtual-router address 2001:db8::1",     # the other family
])
def test_a_gateway_no_address_takes_is_a_row_that_quotes_nothing(line):
    text = (
        "hostname leaf1\n"
        "interface Vlan10\n"
        "   ip address 10.0.0.2/24\n"
        f"   {line}\n"
        "!\n"
    )
    tree = EOS.parse(text)
    assert _pairs(tree, "Vlan10") == ([("10.0.0.2", "")], [])
    rows = [r for r in tree.dropped_tier3_sections if "virtual-router" in r]
    assert rows == [
        "interface ip virtual-router address: a gateway of 1 interface(s)"
        " (Vlan10) is on no address of its own, and is not read"
    ]


def test_a_second_gateway_for_one_address_is_a_row():
    text = (
        "hostname leaf1\n"
        "interface Vlan10\n"
        "   ip address 10.0.0.2/24\n"
        "   ip virtual-router address 10.0.0.1\n"
        "   ip virtual-router address 10.0.0.3\n"
        "!\n"
    )
    tree = EOS.parse(text)
    assert _pairs(tree, "Vlan10") == ([("10.0.0.2", "10.0.0.1")], [])
    assert len([r for r in tree.dropped_tier3_sections if "virtual-router" in r]) == 1


def test_a_row_names_a_few_interfaces_and_counts_them_all():
    text = "hostname leaf1\n" + "".join(
        f"interface Vlan{n}\n   ip address 10.{n}.0.2/24\n"
        f"   ipv6 virtual-router address 2001:db8::{n}\n!\n"
        for n in range(10, 15)
    )
    rows = [r for r in EOS.parse(text).dropped_tier3_sections if "virtual-router" in r]
    assert rows == [
        "interface ipv6 virtual-router address: a gateway of 5 interface(s)"
        " (Vlan10, Vlan11, Vlan12, ...) is on no address of its own, and is"
        " not read"
    ]


def test_eos_to_eos_writes_the_classic_form_after_the_addresses():
    job = run_plan_with_checked_names(EOS, EOS, CLASSIC, port_rename_map={})
    assert job.status.value == "completed"
    assert _stanza(job.rendered, "interface Vlan10") == [
        "ip address 10.0.0.2/24",
        "ip address 10.9.0.2/24 secondary",
        "ipv6 address 2001:db8::2/64",
        "ip virtual-router address 10.0.0.1",
        "ip virtual-router address 10.9.0.1",
        "ipv6 virtual-router address 2001:db8::1",
    ]
    again = EOS.parse(job.rendered)
    for name in ("Vlan10", "Vlan20"):
        assert _pairs(again, name) == _pairs(EOS.parse(CLASSIC), name)


def test_a_junos_gateway_is_written_in_the_classic_form_and_read_as_one():
    junos = get_codec("juniper_junos")
    job = run_plan_with_checked_names(junos, EOS, JUNOS, port_rename_map={})
    assert job.status.value == "completed"
    body = _stanza(job.rendered, "interface Vlan10")
    assert not [ln for ln in body if ln.startswith("ip address virtual")]
    assert body == [
        "ip address 10.0.0.2/24",
        "ipv6 address 2001:db8::2/64",
        "ip virtual-router address 10.0.0.1",
        "ipv6 virtual-router address 2001:db8::1",
    ]
    assert _pairs(EOS.parse(job.rendered), "Vlan10") == (
        [("10.0.0.2", "10.0.0.1")], [("2001:db8::2", "2001:db8::1")],
    )


def test_an_eos_gateway_reaches_junos():
    job = run_plan_with_checked_names(
        EOS, get_codec("juniper_junos"), CLASSIC, port_rename_map={},
    )
    out = job.rendered
    assert "family inet address 10.0.0.2/24 virtual-gateway-address 10.0.0.1" in out
    assert "family inet6 address 2001:db8::2/64 virtual-gateway-address 2001:db8::1" in out


def test_ip_address_virtual_is_written_as_it_was():
    text = (
        "hostname leaf1\n"
        "interface Vlan10\n"
        "   ip address virtual 10.1.10.1/24\n"
        "   ip address virtual 10.1.100.1/24 secondary\n"
        "!\n"
    )
    job = run_plan_with_checked_names(EOS, EOS, text, port_rename_map={})
    assert _stanza(job.rendered, "interface Vlan10") == [
        "ip address virtual 10.1.10.1/24",
        "ip address virtual 10.1.100.1/24 secondary",
    ]
