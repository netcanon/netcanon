"""An IPv6 MTU of its own is read, carried and written as an IPv6 MTU.

Three platforms state the largest IPv6 packet apart from the interface
MTU: IOS-XE and IOS XR ``ipv6 mtu``, Junos ``family inet6 mtu``.  The
tree had no field for it.  The IOS-XE and IOS XR parsers skipped the
line, so ``ipv6 mtu 1400`` came out of every job with no line at all --
IOS-XE to IOS-XE included -- in jobs that said ``completed``; the Junos
parser did not read it on unit 0, and read it as the MTU of a unit
above 0, which the Junos renderer then wrote for IPv4 as well.

Every check agreed, since no tree held the number.  So the IPv6 MTU
each output SENDS is read here from its text, by a reader per grammar
written here, with each platform's value for an interface that states
none typed by hand (IOS XR: "the interface derives the MTU from the
Layer 2 MTU"; IOS-XE and Junos: taken to be the payload, which no
vendor page read says), and compared with what the source sends, typed
by hand too.  The interface is found by its IPv6 address, not its
name.  Each reader is handed the defect it is for.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import pytest

from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_V6 = "/interfaces/interface/config/ipv6-mtu"
_BESIDE = "/interfaces/interface/config/ipv6-mtu-beside-mtu"
_ADDRESS = "2001:db8:5::1"


def _stanza_with(text: str, address: str) -> list[str]:
    """The ``interface`` stanza -- a line in column 0 and the indented
    lines after it -- one of whose lines holds *address* and a ``/``."""
    stanza: list[str] = []
    for line in text.splitlines() + ["!"]:
        if line and not line[0].isspace():
            if stanza[:1] and stanza[0].startswith("interface ") and any(
                f"{address}/" in ln for ln in stanza
            ):
                return stanza
            stanza = [line]
        else:
            stanza.append(line)
    return []


def _number(stanza: list[str], pattern: str) -> int | None:
    for line in stanza:
        m = re.fullmatch(pattern, line)
        if m:
            return int(m.group(1))
    return None


def _sends_iosxe(text: str, address: str) -> int | None:
    """``ipv6 mtu``; else ``mtu``, which an unstated IPv6 MTU is taken
    to follow (not established by a vendor sentence); else 1500."""
    stanza = _stanza_with(text, address)
    if not stanza:
        return None
    stated = _number(stanza, r"[ \t]+ipv6[ \t]+mtu[ \t]+(\d+)[ \t]*")
    if stated is None:
        stated = _number(stanza, r"[ \t]+mtu[ \t]+(\d+)[ \t]*")
    return 1500 if stated is None else stated


def _sends_iosxr(text: str, address: str) -> int | None:
    """``ipv6 mtu``; else ``mtu`` less the 14-byte Ethernet header and 4
    for a tag (the Layer 2 MTU, which IOS XR derives it from); else
    1500."""
    stanza = _stanza_with(text, address)
    if not stanza:
        return None
    stated = _number(stanza, r"[ \t]+ipv6[ \t]+mtu[ \t]+(\d+)[ \t]*")
    if stated is not None:
        return stated
    media = _number(stanza, r"[ \t]+mtu[ \t]+(\d+)[ \t]*")
    if media is None:
        return 1500
    tagged = any(re.match(r"[ \t]+encapsulation[ \t]+dot1q[ \t]", ln) for ln in stanza)
    return media - 14 - (4 if tagged else 0)


def _sends_one_mtu(text: str, address: str) -> int | None:
    """NX-OS and EOS: ``mtu`` is the MTU of either family; else 1500."""
    stanza = _stanza_with(text, address)
    if not stanza:
        return None
    stated = _number(stanza, r"[ \t]+mtu[ \t]+(\d+)[ \t]*")
    return 1500 if stated is None else stated


def _sends_junos(text: str, address: str) -> int | None:
    """The unit's ``family inet6 mtu``; else its device's media ``mtu``
    less the 14-byte header and 4 on a ``vlan-tagging`` device; else
    1500."""
    m = re.search(
        rf"^set interfaces (\S+) unit (\d+) family inet6 address {re.escape(address)}/",
        text, re.MULTILINE,
    )
    if m is None:
        return None
    device, unit = m.group(1), m.group(2)
    family = re.search(
        rf"^set interfaces {re.escape(device)} unit {unit} family inet6 mtu (\d+)$",
        text, re.MULTILINE,
    )
    if family is not None:
        return int(family.group(1))
    media = re.search(rf"^set interfaces {re.escape(device)} mtu (\d+)$", text, re.MULTILINE)
    if media is None:
        return 1500
    tagged = re.search(
        rf"^set interfaces {re.escape(device)} (?:flexible-)?vlan-tagging$", text, re.MULTILINE,
    )
    return int(media.group(1)) - 14 - (4 if tagged else 0)


#: target -> the reader of what its output sends.
READERS: dict[str, Callable[[str, str], int | None]] = {
    "cisco_iosxe_cli": _sends_iosxe,
    "cisco_iosxr": _sends_iosxr,
    "juniper_junos": _sends_junos,
    "cisco_nxos": _sends_one_mtu,
    "arista_eos": _sends_one_mtu,
}

#: The targets that write an IPv6 MTU of its own, and the ones with one
#: MTU for both families, which write it as that MTU where the tree
#: states no other.  Typed by hand.
OWN = {"cisco_iosxe_cli", "cisco_iosxr", "juniper_junos"}
ONE_MTU = {
    "arista_eos", "cisco_nxos", "fortigate_cli", "mikrotik_routeros",
    "opnsense", "vyos",
}

#: source -> (a config whose interface sends IPv6 packets up to 1400
#: beside a payload of 9000, the same with no payload stated).
SOURCES: dict[str, tuple[str, str]] = {
    "cisco_iosxe_cli": (
        "hostname r1\n!\ninterface GigabitEthernet0/0/1\n mtu 9000\n"
        " ip address 10.5.5.1 255.255.255.0\n"
        f" ipv6 address {_ADDRESS}/64\n ipv6 mtu 1400\n!\nend\n",
        "hostname r1\n!\ninterface GigabitEthernet0/0/1\n"
        " ip address 10.5.5.1 255.255.255.0\n"
        f" ipv6 address {_ADDRESS}/64\n ipv6 mtu 1400\n!\nend\n",
    ),
    "cisco_iosxr": (
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n mtu 9014\n"
        " ipv4 address 10.5.5.1 255.255.255.0\n"
        f" ipv6 address {_ADDRESS}/64\n ipv6 mtu 1400\n!\nend\n",
        "hostname r1\ninterface GigabitEthernet0/0/0/1\n"
        " ipv4 address 10.5.5.1 255.255.255.0\n"
        f" ipv6 address {_ADDRESS}/64\n ipv6 mtu 1400\n!\nend\n",
    ),
    "juniper_junos": (
        "set system host-name r1\nset interfaces ge-0/0/1 mtu 9014\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.5.5.1/24\n"
        f"set interfaces ge-0/0/1 unit 0 family inet6 address {_ADDRESS}/64\n"
        "set interfaces ge-0/0/1 unit 0 family inet6 mtu 1400\n",
        "set system host-name r1\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 10.5.5.1/24\n"
        f"set interfaces ge-0/0/1 unit 0 family inet6 address {_ADDRESS}/64\n"
        "set interfaces ge-0/0/1 unit 0 family inet6 mtu 1400\n",
    ),
}


def _output(source: str, target: str, text: str) -> str:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, (source, target, job.error)
    return job.rendered


def test_the_sources_send_what_is_typed() -> None:
    """The readers agree with the hand-typed number on each source."""
    for source, (beside, alone) in SOURCES.items():
        assert READERS[source](beside, _ADDRESS) == 1400, source
        assert READERS[source](alone, _ADDRESS) == 1400, source


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_each_platform_reads_its_own(source: str) -> None:
    beside, alone = SOURCES[source]
    for text, payload in ((beside, 9000), (alone, None)):
        iface = next(
            i for i in get_codec(source).parse(text).interfaces
            if any(a.ip == _ADDRESS for a in i.ipv6_addresses)
        )
        assert (iface.mtu, iface.ipv6_mtu) == (payload, 1400), source


@pytest.mark.parametrize("target", sorted(OWN))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_an_ipv6_mtu_of_its_own_is_written(source: str, target: str) -> None:
    for text in SOURCES[source]:
        out = _output(source, target, text)
        assert READERS[target](out, _ADDRESS) == 1400, (source, target, out)


@pytest.mark.parametrize("target", sorted(set(READERS) & ONE_MTU))
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_platform_with_one_mtu(source: str, target: str) -> None:
    """With no payload stated, the one MTU is the IPv6 MTU.  Beside a
    payload it is the payload, and the matrix says the IPv6 MTU is lost
    (the walker yields the path and the target does not call it
    supported)."""
    beside, alone = SOURCES[source]
    assert READERS[target](_output(source, target, alone), _ADDRESS) == 1400
    assert READERS[target](_output(source, target, beside), _ADDRESS) == 9000
    tree = get_codec(source).parse(beside)
    assert _BESIDE in set(_walk_canonical(tree))
    assert get_codec(target).capabilities.classify(_BESIDE) == "lossy"


def test_the_matrices_say_which_write_it() -> None:
    """Every public codec that writes an IPv6 MTU calls it supported,
    and no other does; compared for equality, typed by hand."""
    supported = {
        name for name in list_public_codecs()
        if get_codec(name).capabilities.classify(_V6) == "supported"
    }
    assert supported == OWN | ONE_MTU
    beside = {
        name for name in list_public_codecs()
        if get_codec(name).capabilities.classify(_BESIDE) == "supported"
    }
    assert beside == OWN


# --- each reader is handed the defect it is for ------------------------------


@pytest.mark.parametrize("target", sorted(OWN))
def test_a_reader_sees_the_line_go(target: str) -> None:
    """With its IPv6 MTU line taken out, the output sends the payload,
    and the reader says so."""
    out = _output("cisco_iosxe_cli", target, SOURCES["cisco_iosxe_cli"][0])
    lost = "\n".join(
        ln for ln in out.splitlines()
        if not re.search(r"ipv6 mtu 1400$|family inet6 mtu 1400$", ln)
    ) + "\n"
    assert lost != out
    assert READERS[target](lost, _ADDRESS) == 9000


def test_a_reader_finds_no_interface_that_is_not_there() -> None:
    assert _sends_iosxe("interface Gi1\n ipv6 mtu 1400\n", _ADDRESS) is None
    assert _sends_junos("set interfaces ge-0/0/1 unit 0 family inet6 mtu 1400\n", _ADDRESS) is None
