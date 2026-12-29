"""IPv6 that a config turns on for an interface without stating an
address: ``ipv6 enable``, and an address from a prefix given by its name.

Up to 0.9.0 no parser read either.  The interface came out with no IPv6,
and nothing said so.
"""

from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.canonical.intent import CanonicalInterface
from netcanon.migration.codecs._address_lines import AddressLines
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_HOLDS = "; the job is partial for this"
_LINK_LOCAL = (
    "IPv6 runs on the link-local address the device makes, which is not "
    f"translated: turn IPv6 on there by hand{_HOLDS}"
)
_NAMED = (
    "the device makes the address from this and a prefix the config gives by its "
    f"name, so it is left out: write the address on the target by hand{_HOLDS}"
)

#: By source: a config with one interface (``{}`` is where its lines go),
#: and its name.
_SOURCES = {
    "cisco_iosxe_cli": (
        "version 17.9\nhostname r1\n!\ninterface GigabitEthernet0/0/1\n{}!\nend\n",
        "GigabitEthernet0/0/1",
    ),
    "arista_eos": (
        "hostname r1\n!\ninterface Ethernet1\n   no switchport\n{}!\nend\n", "Ethernet1",
    ),
    "cisco_nxos": ("hostname r1\n\ninterface Ethernet1/1\n  no switchport\n{}\n", "Ethernet1/1"),
    "cisco_iosxr": (
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n{}!\nend\n", "GigabitEthernet0/0/0/1",
    ),
    "dell_os10": (
        "hostname r1\n!\ninterface ethernet1/1/1\n no shutdown\n no switchport\n{}!\n",
        "ethernet1/1/1",
    ),
    "aruba_aoss": (
        'hostname "r1"\nvlan 10\n   name "a"\n   untagged 1\n{}   exit\n', "Vlan10",
    ),
    "aruba_aoscx": ("hostname r1\ninterface 1/1/1\n    no shutdown\n{}", "1/1/1"),
}
_V6 = "ipv6 address 2001:db8::1/64"


def _job(source: str, *lines: str, target: str = "juniper_junos"):
    config = _SOURCES[source][0].format("".join(f"   {line}\n" for line in lines))
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), config, port_rename_map={},
    )


def _said(job, port: str) -> list[str]:
    """What the rows say of *port*."""
    start = f"interface {port}: "
    return [row[len(start):] for row in job.dropped_tier3_sections if row.startswith(start)]


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_enable_alone_is_named_and_holds_the_job(source: str, target: str) -> None:
    job = _job(source, "ipv6 enable", target=target)
    assert _said(job, _SOURCES[source][1]) == [f"ipv6 enable -- {_LINK_LOCAL}"]
    assert job.status.value == "partial"


@pytest.mark.parametrize("lines", [
    (), (_V6,), ("ipv6 enable", _V6), (_V6, "ipv6 enable"),
    ("ipv6 enable", "ipv6 address autoconfig"),
    ("ipv6 enable", "no ipv6 enable"), ("IPv6  Enable", "No IPv6 Enable"),
])
@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_enable_beside_an_address_or_a_client_adds_nothing(source: str, lines: tuple[str, ...]) -> None:
    job = _job(source, *lines)
    assert _said(job, _SOURCES[source][1]) == []
    assert job.status.value == "completed"


@pytest.mark.parametrize("address", ["ip address 192.0.2.1/24", "ip address 192.0.2.1/24 zebra"])
@pytest.mark.parametrize("enable", ["ipv6 enable", " IPv6  Enable"])
def test_an_ipv4_address_beside_it_does_not_answer_for_it(address: str, enable: str) -> None:
    said = _said(_job("arista_eos", address, enable), "Ethernet1")
    assert f"ipv6 enable -- {_LINK_LOCAL}" in said
    assert len(said) == (2 if "zebra" in address else 1)


@pytest.mark.parametrize(("line", "head"), [
    (f"{_V6} anycast", f"{_V6} has more after it that is not read"),
    ("ipv6 address 2001:db8:5::/64 eui-64", "ipv6 address 2001:db8:5::/64 eui-64 -- "),
    ("ipv6 unnumbered Loopback0", "ipv6 unnumbered Loopback0 -- "),
    ("ipv6 address use-link-local-only", "ipv6 address use-link-local-only -- "),
])
@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_a_statement_with_a_row_of_its_own_is_said_once(source: str, line: str, head: str) -> None:
    for lines in (("ipv6 enable", line), (line, "ipv6 enable")):
        (said,) = _said(_job(source, *lines), _SOURCES[source][1])
        assert said.startswith(head)


@pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos", "dell_os10"])
@pytest.mark.parametrize("source", sorted(set(_SOURCES) - {"aruba_aoss"}))
@pytest.mark.parametrize("line", ["ipv6 enable", "ipv6 address ISP1 ::1:0:0:0:1/64"])
def test_the_port_stays_routed(source: str, target: str, line: str) -> None:
    assert "\n   no switchport\n" in _job(source, line, target=target).rendered.replace(
        "\n  no", "\n   no").replace("\n no", "\n   no")


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_an_address_from_a_named_prefix_is_named_without_the_name(source: str) -> None:
    job = _job(source, "ipv6 address Zebra7 ::1:0:0:0:1/64")
    assert _said(job, _SOURCES[source][1]) == [
        f"ipv6 address ::1:0:0:0:1/64 with a named prefix -- {_NAMED}",
    ]
    assert job.status.value == "partial"
    assert "zebra7" not in "".join([job.rendered, *job.dropped_tier3_sections, *job.warnings]).lower()
    assert "::1:0:0:0:1" not in job.rendered


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_the_ordinary_address_beside_a_named_prefix_is_translated(source: str) -> None:
    job = _job(source, "ipv6 address Zebra7 ::1:0:0:0:1/64", _V6)
    assert "2001:db8::1/64" in job.rendered
    assert job.status.value == "partial"


@pytest.mark.parametrize(("source", "line", "stated"), [
    ("arista_eos", "ipv6 address virtual 2001:db8::1/64", "2001:db8::1"),
    ("aruba_aoscx", "ipv6 address link-local fe80::1/64", "fe80::1"),
])
def test_a_word_of_the_platform_is_no_prefixs_name(source: str, line: str, stated: str) -> None:
    job = _job(source, line)
    assert _said(job, _SOURCES[source][1]) == []
    config = _SOURCES[source][0].format(f"   {line}\n")
    assert [a.ip for i in get_codec(source).parse(config).interfaces for a in i.ipv6_addresses] == [stated]


def test_the_rows_are_few() -> None:
    stated = AddressLines()
    many = LEFT_OUT_ROWS_SHOWN + 5
    for number in range(many):
        assert stated.line(f"Vlan{number}", " ipv6 enable")
    rows = stated.finish([CanonicalInterface(name=f"Vlan{number}") for number in range(many)])
    assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
    assert rows[-1].startswith("interface ...: 5 more IPv6 addresses the device makes itself")
