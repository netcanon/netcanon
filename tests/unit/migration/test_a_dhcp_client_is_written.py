"""A DHCP client is written on AOS-S, NX-OS and OS10, and one beside a
static address is said on every target that is written one of the two.

An interface that takes its IPv4 address from a DHCP server is ``ip
address dhcp`` in an OS10 interface (Dell's OS10 guide gives it in
INTERFACE mode, from 10.3.0E), and ``ip address dhcp-bootp`` in an
AOS-S ``vlan`` stanza or in ``oobm`` (a switch's factory configuration
has it in VLAN 1, and a 2930M prints it in ``oobm``).  Both parsers read
it; neither renderer wrote it, so a client came out with no address.
Nor did NX-OS, whose parser reads ``ip address dhcp``: it writes the
line now on the kinds of interface Cisco's Nexus 9000 interfaces guide
gives the client on, a physical Ethernet port, a management port and
an SVI.

AOS-S takes such an address in a VLAN or in ``oobm`` and not on a port,
and a VLAN or an OS10 interface takes one or the other, a static
address or a client: in those cases the static address is written, the
client is not, and a review line in the stanza says so, which holds the
job.  So it is on NX-OS for a client beside a static address, on any
other kind of interface (a port-channel, a loopback, a sub-interface),
or past the tenth: the guide gives ten IPv4 clients on a switch at
most.

Beside a static address, FortiOS, Junos and OPNsense left the client out
with no word, and EOS, IOS-XE CLI and VyOS wrote both lines; each writes
the static address and a review line now.  Every public codec is in
that table (``BESIDE``) or named with why it has no such line
(``NO_LINE_OF_ITS_OWN``): RouterOS is written both.

Held here: a client from four grammars onto both targets, read back by
the target's parser and by a reader of the text of its own; each review
line, and the job it holds.  Each check is handed the output without
the line it is for, and fails.
"""
from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names

pytestmark = pytest.mark.unit

TARGETS = ("aruba_aoss", "cisco_nxos", "dell_os10")

#: A VLAN interface that is a DHCP client, in each grammar.
SOURCES = {
    "aruba_aoss": 'hostname "sw"\nvlan 20\n   name "V20"\n   untagged 4\n   ip address dhcp-bootp\n   exit\n',
    "dell_os10": "hostname sw\ninterface vlan20\n no shutdown\n ip address dhcp\n!\n",
    "arista_eos": "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n   ip address dhcp\n!\nend\n",
    "cisco_iosxe_cli": "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n ip address dhcp\n!\nend\n",
    "cisco_nxos": (
        "hostname sw\nfeature interface-vlan\nvlan 20\ninterface Vlan20\n"
        "  no shutdown\n  ip address dhcp\n"
    ),
}

#: What each target writes for VLAN 20's client, a stanza header and
#: the line in its body, typed by hand.
WRITTEN = {
    "aruba_aoss": (re.compile(r"^vlan 20$"), "ip address dhcp-bootp"),
    "cisco_nxos": (re.compile(r"^interface Vlan20$"), "ip address dhcp"),
    "dell_os10": (re.compile(r"^interface [Vv]lan20$"), "ip address dhcp"),
}


def _body(text: str, header: re.Pattern[str]) -> list[str]:
    """The lines of the first stanza whose header matches, stripped: a
    reader of the text of its own (a stanza ends at a line in column 0)."""
    lines = text.splitlines()
    for n, line in enumerate(lines):
        if header.match(line):
            body = []
            for after in lines[n + 1:]:
                if not after[:1].isspace():
                    break
                body.append(after.strip())
            return body
    return []


def _check_written(target: str, text: str) -> None:
    header, line = WRITTEN[target]
    assert line in _body(text, header), target
    clients = [i.name.lower() for i in get_codec(target).parse(text).interfaces if i.dhcp_client]
    assert clients == ["vlan20"], (target, clients)


@pytest.mark.parametrize("target", TARGETS)
@pytest.mark.parametrize("source", sorted(SOURCES))
def test_the_client_is_written(source: str, target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[source], port_rename_map={},
    )
    _check_written(target, job.rendered)


@pytest.mark.parametrize("target", TARGETS)
def test_the_check_fails_without_the_line(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec(target), SOURCES["arista_eos"], port_rename_map={},
    )
    _, line = WRITTEN[target]
    without = "\n".join(ln for ln in job.rendered.splitlines() if ln.strip() != line) + "\n"
    assert without != job.rendered
    with pytest.raises(AssertionError):
        _check_written(target, without)


# ---------------------------------------------------------------------------
# Where the client is not written: a review line, and the job held
# ---------------------------------------------------------------------------

#: A VLAN interface with a static address that is a DHCP client as well.
_BOTH = (
    "hostname sw\n!\nvlan 20\n!\ninterface Vlan20\n   ip address 192.0.2.2/24\n"
    "   ip address dhcp\n!\nend\n"
)

#: A routed port that is a DHCP client, sent onto an AOS-S port by an
#: entry of the port map.
_PORT = "hostname sw\n!\ninterface Ethernet1\n   no switchport\n   ip address dhcp\n!\nend\n"


def _check_said(target: str, text: str, header: re.Pattern[str], status: str) -> None:
    body = _body(text, header)
    said = [ln for ln in body if "review:" in ln and "DHCP server" in ln]
    assert len(said) == 1, (target, body)
    assert not any(ln.startswith("ip address dhcp") for ln in body), (target, body)
    assert status != "completed", target


@pytest.mark.parametrize("target", TARGETS)
def test_beside_a_static_address_it_is_said(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec(target), _BOTH, port_rename_map={},
    )
    header, _ = WRITTEN[target]
    _check_said(target, job.rendered, header, job.status.value)
    # The static address is written.
    assert "192.0.2.2" in "\n".join(_body(job.rendered, header)), target


#: For each target that is written one of the two: the interface that has
#: both, named as the target names it, and the client's own form there.
BESIDE = {
    "arista_eos": ("Ethernet1", "ip address dhcp"),
    "aruba_aoss": ("Vlan20", "ip address dhcp-bootp"),
    "cisco_iosxe_cli": ("GigabitEthernet1/0/1", "ip address dhcp"),
    "cisco_nxos": ("Ethernet1/1", "ip address dhcp"),
    "dell_os10": ("ethernet1/1/1", "ip address dhcp"),
    "fortigate_cli": ("port1", "set mode dhcp"),
    "juniper_junos": ("ge-0/0/1", "family inet dhcp"),
    "opnsense": ("igb0", "<ipaddr>dhcp</ipaddr>"),
    "vyos": ("eth1", "address dhcp"),
}

#: The public codecs with no such line, and why.
NO_LINE_OF_ITS_OWN = {
    "aruba_aoscx": "writes a client on the management port alone, with a line of its own there",
    "cisco_iosxe": "NETCONF: the path is declared unsupported",
    "cisco_iosxr": "writes no client: the path is declared lossy",
    "mikrotik_routeros": "writes both: a client is an `add` of its own menu",
}


def test_every_codec_is_in_the_table_or_named() -> None:
    assert not set(BESIDE) & set(NO_LINE_OF_ITS_OWN)
    assert set(BESIDE) | set(NO_LINE_OF_ITS_OWN) == set(list_public_codecs())
    for name in NO_LINE_OF_ITS_OWN:
        matrix = get_codec(name).capabilities
        declared = {p.path for p in [*matrix.lossy, *matrix.unsupported]}
        # RouterOS writes both (``mikrotik_routeros/test_dhcp_client.py``);
        # each of the others says in its matrix that it does not.
        assert ("/interfaces/interface/dhcp-client" in declared) == (
            name != "mikrotik_routeros"
        ), name


class _Gives:
    """A source that gives *tree* for any text."""

    def __init__(self, codec, tree: CanonicalIntent) -> None:
        self._codec = codec
        self._tree = tree

    def __getattr__(self, name: str):
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _with_both(target: str, source: str = "", *, client: bool = True):
    """The job of a tree whose one interface has a static address, and
    is a DHCP client as well where *client* says so."""
    tree = CanonicalIntent(
        hostname="sw",
        source_vendor=source,
        interfaces=[CanonicalInterface(
            name=BESIDE[target][0], dhcp_client=client,
            ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
        )],
    )
    return run_plan(_Gives(get_codec("cisco_iosxe_cli"), tree), get_codec(target), "x\n")


def _check_beside(target: str, rendered: str, warnings: list[str], status: str) -> None:
    """The output has the static address once, says the client in one line
    that holds its form, and writes it nowhere; the job says it too."""
    name, form = BESIDE[target]
    lines = [ln.strip() for ln in rendered.splitlines()]
    said = [ln for ln in lines if "review:" in ln and "DHCP server" in ln]
    assert len(said) == 1, (target, rendered)
    assert form in said[0], said
    assert not [ln for ln in lines if form in ln and ln != said[0]], (target, rendered)
    read = [i for i in get_codec(target).parse(rendered).interfaces if i.ipv4_addresses]
    assert [(i.name, i.ipv4_addresses[0].ip, i.dhcp_client) for i in read] == [
        (name, "192.0.2.2", False),
    ], (target, rendered)
    told = [w for w in warnings if w.startswith("Review: ") and "DHCP server" in w]
    assert len(told) == 1 and name in told[0], warnings
    assert status == "partial", target


@pytest.mark.parametrize("target", sorted(BESIDE))
def test_one_of_the_two_is_written_and_the_other_said(target: str) -> None:
    job = _with_both(target)
    _check_beside(target, job.rendered, job.warnings, job.status.value)


@pytest.mark.parametrize("target", sorted(BESIDE))
def test_the_check_of_the_two_fails(target: str) -> None:
    """Handed the output with the line gone, and with the client written
    beside the address, the check fails; and a static address alone says
    nothing."""
    job = _with_both(target)
    _, form = BESIDE[target]
    lines = job.rendered.splitlines()
    gone = "\n".join(ln for ln in lines if "DHCP server" not in ln) + "\n"
    with pytest.raises(AssertionError):
        _check_beside(target, gone, job.warnings, job.status.value)
    said = next(n for n, ln in enumerate(lines) if "DHCP server" in ln)
    both = "\n".join([*lines[:said + 1], form, *lines[said + 1:]]) + "\n"
    with pytest.raises(AssertionError):
        _check_beside(target, both, job.warnings, job.status.value)
    alone = _with_both(target, client=False)
    assert "DHCP server" not in alone.rendered
    assert not [w for w in alone.warnings if "DHCP server" in w]


def test_a_lagg_member_with_both_is_said_as_a_member() -> None:
    """OPNsense assigns no member of a LAGG, so one is written no zone:
    what it held is named on the LAGG, by element, and nothing speaks of
    a client left out beside an address that is not written either."""
    tree = CanonicalIntent(
        hostname="sw",
        interfaces=[
            CanonicalInterface(
                name="igb0", lag_member_of="lagg0", dhcp_client=True,
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.2", prefix_length=24)],
            ),
            CanonicalInterface(name="lagg0", interface_type="ianaift:ieee8023adLag"),
        ],
        lags=[CanonicalLAG(name="lagg0", members=["igb0"])],
    )
    job = run_plan(_Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("opnsense"), "x\n")
    assert "not written: ipaddr, subnet" in job.rendered
    assert "DHCP server" not in job.rendered
    assert not [w for w in job.warnings if "DHCP server" in w]
    assert job.status.value == "partial"


#: An interface that states both, in each grammar that is written both
#: from itself, and the client's own line there.
_STATES_BOTH = {
    "arista_eos": (
        "hostname sw\n!\ninterface Ethernet1\n   no switchport\n"
        "   ip address 192.0.2.2/24\n   ip address dhcp\n!\nend\n",
        "ip address dhcp",
    ),
    "cisco_iosxe_cli": (
        "hostname sw\n!\ninterface GigabitEthernet0/0/1\n"
        " ip address 192.0.2.2 255.255.255.0\n ip address dhcp\n!\nend\n",
        "ip address dhcp",
    ),
    "vyos": (
        "interfaces {\n    ethernet eth1 {\n        address dhcp\n"
        "        address 192.0.2.2/24\n    }\n}\n",
        "address dhcp",
    ),
}


@pytest.mark.parametrize("codec", sorted(_STATES_BOTH))
def test_a_platform_to_itself_keeps_what_was_read(codec: str) -> None:
    """A config that has both is written back with both: only from
    another platform is one of them chosen."""
    text, form = _STATES_BOTH[codec]
    job = run_plan_with_checked_names(
        get_codec(codec), get_codec(codec), text, port_rename_map={},
    )
    lines = [ln.strip() for ln in job.rendered.splitlines()]
    assert form in lines
    assert any("192.0.2.2" in ln for ln in lines)
    assert not any("DHCP server" in ln for ln in lines)
    assert not [w for w in job.warnings if "DHCP server" in w]


def test_on_an_aoss_port_it_is_said() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("aruba_aoss"), _PORT,
        port_rename_map={"Ethernet1": "1"},
    )
    _check_said("aruba_aoss", job.rendered, re.compile(r"^interface 1$"), job.status.value)


# ---------------------------------------------------------------------------
# NX-OS: the kinds of interface it takes a client on, and how many
# ---------------------------------------------------------------------------

#: A routed port and the management port that are DHCP clients.
_PORT_AND_MGMT = (
    "hostname sw\n!\ninterface Ethernet1\n   no switchport\n   ip address dhcp\n!\n"
    "interface Management1\n   ip address dhcp\n!\nend\n"
)


def test_nxos_writes_it_on_a_routed_port_and_mgmt0() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("cisco_nxos"), _PORT_AND_MGMT,
        port_rename_map={"Ethernet1": "Ethernet1/1"},
    )
    port = _body(job.rendered, re.compile(r"^interface Ethernet1/1$"))
    # NX-OS defaults a port to L2: the routed port says so first.
    assert port.index("no switchport") < port.index("ip address dhcp"), port
    assert "ip address dhcp" in _body(job.rendered, re.compile(r"^interface mgmt0$"))
    clients = {i.name for i in get_codec("cisco_nxos").parse(job.rendered).interfaces if i.dhcp_client}
    assert clients == {"Ethernet1/1", "mgmt0"}
    assert job.status.value == "completed"


#: A port-channel that is a DHCP client: NX-OS takes none on one.
_ON_A_PORT_CHANNEL = (
    "hostname sw\n!\ninterface Port-Channel5\n   no switchport\n   ip address dhcp\n!\nend\n"
)


def test_on_an_nxos_port_channel_it_is_said() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("cisco_nxos"), _ON_A_PORT_CHANNEL, port_rename_map={},
    )
    _check_said(
        "cisco_nxos", job.rendered, re.compile(r"^interface port-channel5$"), job.status.value,
    )


#: Eleven VLAN interfaces that are DHCP clients.
_ELEVEN = "hostname sw\n!\n" + "".join(
    f"vlan {v}\n!\ninterface Vlan{v}\n   ip address dhcp\n!\n" for v in range(20, 31)
) + "end\n"


def test_past_the_tenth_nxos_says_it() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("cisco_nxos"), _ELEVEN, port_rename_map={},
    )
    clients = {i.name for i in get_codec("cisco_nxos").parse(job.rendered).interfaces if i.dhcp_client}
    assert clients == {f"Vlan{v}" for v in range(20, 30)}
    _check_said("cisco_nxos", job.rendered, re.compile(r"^interface Vlan30$"), job.status.value)


def test_the_said_check_fails_without_the_review_line() -> None:
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec("aruba_aoss"), _BOTH, port_rename_map={},
    )
    without = "\n".join(
        ln for ln in job.rendered.splitlines() if not ("review:" in ln and "DHCP server" in ln)
    ) + "\n"
    with pytest.raises(AssertionError):
        _check_said("aruba_aoss", without, WRITTEN["aruba_aoss"][0], job.status.value)
