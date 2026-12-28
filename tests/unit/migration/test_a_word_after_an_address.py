"""An interface's address with a word after it: ``tag 10`` leaves the
address as it is, and a word the parser does not know holds the job.

Up to 0.9.0 the NX-OS, IOS XR and AOS-CX parsers read no IPv6 address
that had a tag after it, in jobs that said ``completed``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN
from netcanon.migration.codecs._address_words import AddressWords
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_REAL = Path(__file__).parents[2] / "fixtures" / "real"

#: By source: a config with one routed port, the name of the port, and
#: how the platform writes an IPv4 address.
_PORT = {
    "cisco_nxos": (
        "hostname r1\ninterface Ethernet1/1\n  no switchport\n{}  no shutdown\n",
        "Ethernet1/1", "ip address 192.0.2.1/24",
    ),
    "cisco_iosxr": (
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n{}!\nend\n",
        "GigabitEthernet0/0/0/1", "ipv4 address 192.0.2.1 255.255.255.0",
    ),
    "aruba_aoscx": (
        "hostname r1\ninterface 1/1/1\n    no shutdown\n{}",
        "1/1/1", "ip address 192.0.2.1/24",
    ),
}

#: By source: the words that leave the address as it is, as typed.
_KNOWN = {
    "cisco_nxos": ("tag 10", "route-preference 5", "route-preference 5 tag 10"),
    "cisco_iosxr": ("route-tag 10", "algorithm 128", "route-tag 10 algorithm 128"),
    "aruba_aoscx": ("tag 10",),
}

_CASES = [(source, words) for source, stated in _KNOWN.items() for words in stated]

V6 = "ipv6 address 2001:db8::1/64"


def _job(source: str, *lines: str, target: str = "arista_eos"):
    config = _PORT[source][0].format("".join(f"  {line}\n" for line in lines))
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), config, port_rename_map={},
    )


def _tree(source: str, *lines: str):
    config = _PORT[source][0].format("".join(f"  {line}\n" for line in lines))
    return get_codec(source).parse(config)


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "address" in row]


@pytest.mark.parametrize("source", sorted(_PORT))
def test_the_config_with_no_word_after_it_is_completed(source: str) -> None:
    """What the other tests compare with: no row, and nothing held."""
    job = _job(source, V6, _PORT[source][2])
    assert (job.status.value, _rows(job)) == ("completed", [])


@pytest.mark.parametrize(("source", "words"), _CASES)
def test_an_ipv6_address_with_a_known_word_is_in_the_output(source: str, words: str) -> None:
    job = _job(source, f"{V6} {words}")
    assert "ipv6 address 2001:db8::1/64" in job.rendered
    assert job.status.value == "completed"
    named = [row.split(" -- ")[0] for row in _rows(job)]
    assert named == [
        f"ipv6 address ... {word}: {_PORT[source][1]}" for word in words.split()[::2]
    ]


@pytest.mark.parametrize(("source", "words"), _CASES)
def test_an_ipv4_address_with_a_known_word_is_named_as_well(source: str, words: str) -> None:
    ipv4 = _PORT[source][2]
    job = _job(source, f"{ipv4} {words}")
    assert "192.0.2.1/24" in job.rendered
    assert job.status.value == "completed"
    statement = " ".join(ipv4.split()[:2])
    assert [row.split(" -- ")[0] for row in _rows(job)] == [
        f"{statement} ... {word}: {_PORT[source][1]}" for word in words.split()[::2]
    ]


@pytest.mark.parametrize("source", sorted(_PORT))
@pytest.mark.parametrize("words", ["eui64", "eui-64", "anycast", "tag", "tag x", "tag 10 more"])
def test_an_ipv6_address_with_another_word_is_left_out_and_holds_the_job(
    source: str, words: str,
) -> None:
    job = _job(source, f"{V6} {words}")
    assert "2001:db8" not in job.rendered
    assert job.status.value == "partial"
    (row,) = [row for row in _rows(job) if "more after it" in row]
    assert row.startswith(f"interface {_PORT[source][1]}: {V6} has more after it")
    assert "is left out" in row


@pytest.mark.parametrize("source", sorted(_PORT))
def test_no_row_shows_a_word_that_is_not_known(source: str) -> None:
    job = _job(source, f"{V6} Zebra7")
    assert not [row for row in job.dropped_tier3_sections if "zebra7" in row.lower()]


@pytest.mark.parametrize("source", sorted(_PORT))
@pytest.mark.parametrize("text", ["Zebra7", "cafe", "2001:db8::zebra7", "1" * 60 + ":"])
def test_a_row_shows_no_text_in_the_place_of_an_address(source: str, text: str) -> None:
    job = _job(source, f"ipv6 address {text}/64 more")
    (row,) = [row for row in _rows(job) if "more after it" in row]
    assert row.startswith(
        f"interface {_PORT[source][1]}: ipv6 address (an address not shown) has more",
    )
    assert text.lower() not in row.lower()
    assert job.status.value == "partial"


@pytest.mark.parametrize("source", sorted(_PORT))
def test_an_ipv4_address_with_another_word_is_read_and_holds_the_job(source: str) -> None:
    job = _job(source, f"{_PORT[source][2]} zebra")
    assert "192.0.2.1/24" in job.rendered
    assert job.status.value == "partial"


@pytest.mark.parametrize("source", sorted(_PORT))
def test_secondary_is_read_before_and_after_a_known_word(source: str) -> None:
    ipv4, word = _PORT[source][2], _KNOWN[source][0]
    other = ipv4.replace("192.0.2.1", "198.51.100.1")
    for words in (f"secondary {word}", f"{word} secondary"):
        (iface,) = _tree(source, ipv4, f"{other} {words}").interfaces
        assert [(a.ip, a.is_secondary) for a in iface.ipv4_addresses] == [
            ("192.0.2.1", False), ("198.51.100.1", True),
        ]


def test_an_ipv6_secondary_is_a_word_of_nxos_alone() -> None:
    """The NX-OS pages have it on the IPv6 line; the IOS XR and AOS-CX
    pages do not."""
    said = {source: _job(source, f"{V6} secondary").status.value for source in _PORT}
    assert said == {
        "cisco_nxos": "completed", "cisco_iosxr": "partial", "aruba_aoscx": "partial",
    }


@pytest.mark.parametrize("source", sorted(_PORT))
def test_the_ordinary_address_beside_one_that_is_left_out_stays(source: str) -> None:
    job = _job(source, V6, "ipv6 address 2001:db8:5::/64 eui64")
    assert "ipv6 address 2001:db8::1/64" in job.rendered
    assert "2001:db8:5" not in job.rendered
    assert job.status.value == "partial"


def test_a_link_local_address_of_iosxr_with_a_tag() -> None:
    job = _job("cisco_iosxr", "ipv6 address fe80::1 link-local route-tag 10")
    assert "fe80::1" in job.rendered
    assert [row.split(" -- ")[0] for row in _rows(job)] == [
        "ipv6 address ... route-tag: GigabitEthernet0/0/0/1",
    ]


def test_the_vlan_interfaces_of_a_real_config_keep_their_tagged_addresses() -> None:
    """Three VLAN interfaces of one committed NX-OS config state such an
    address.  Read from the text, not with the parser."""
    found = 0
    for path in sorted((_REAL / "cisco_nxos").iterdir()):
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        stated: dict[str, str] = {}
        port = ""
        for line in text.splitlines():
            words = line.split()
            if line.startswith("interface "):
                port = words[1]
            elif words[:2] == ["ipv6", "address"] and words[3:4] == ["tag"]:
                stated[port] = words[2].lower()
        if not stated:
            continue
        found += len(stated)
        job = run_plan_with_checked_names(
            get_codec("cisco_nxos"), get_codec("arista_eos"), text, port_rename_map={},
        )
        written: dict[str, list[str]] = {}
        for line in job.rendered.splitlines():
            if line.startswith("interface "):
                port = line.split()[1]
            elif line.split()[:2] == ["ipv6", "address"]:
                written.setdefault(port, []).append(line.split()[2].lower())
        assert {name: [address] for name, address in stated.items()}.items() <= written.items()
    assert found == 3


def test_the_rows_are_few() -> None:
    after = AddressWords(("tag",))
    many = LEFT_OUT_ROWS_SHOWN + 5
    for number in range(many):
        after.read(f"Vlan{number}", V6, " tag 10")
        after.read(f"Vlan{number}", V6, " zebra")
    rows = after.rows()
    assert len(rows) == 1 + LEFT_OUT_ROWS_SHOWN + 1
    assert f"and {many - 3} more" in rows[0]
    assert rows[-1].startswith("interface ...: 5 more addresses")
