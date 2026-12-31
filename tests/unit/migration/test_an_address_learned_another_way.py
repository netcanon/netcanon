"""An interface that gets its address in a way the tree has no form for is
named in a row that holds the job, and the word for the way is never
written as an address.

Up to 0.9.0 a WAN port that takes its address by PPPoE was a port with no
address on every target, in a job that said ``completed``: OPNsense and
FortiOS had no row for it, VyOS and RouterOS a plain one.  An OPNsense
``<ipaddr>pppoe</ipaddr>`` with a ``<subnet>`` beside it was written as
the address ``pppoe/32``.

Each config here is ``completed`` onto EOS without the statement, so that
``partial`` is the statement's doing.
"""
from __future__ import annotations

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, holds_the_job
from netcanon.migration.codecs._lost_addresses import LostAddresses
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.vyos.test_two_forms_one_tree import _set_form

pytestmark = pytest.mark.unit

_ON = "; no output has it: set it up on the target by hand; the job is partial for this"
_OFF = "; no output has it (the interface is off in the source)"

_WORD = "carrierword"
_LONG = "n" * 60
_CUT = "n" * 39 + "\N{HORIZONTAL ELLIPSIS}"


def _opnsense(wan: str) -> str:
    return (
        "<opnsense><system><hostname>fw</hostname></system><interfaces>"
        f"<wan><if>igb1</if>{wan}</wan>"
        "<lan><if>igb2</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>"
        "</interfaces></opnsense>"
    )


def _fortios(settings: str) -> str:
    lines = "".join(f"        {line}\n" for line in settings.split("\n") if line)
    return (
        'config system global\n    set hostname "fw"\nend\n'
        "config system interface\n"
        f'    edit "port1"\n        set vdom "root"\n{lines}        set type physical\n    next\n'
        '    edit "port2"\n        set vdom "root"\n        set ip 192.0.2.1 255.255.255.0\n'
        "        set type physical\n    next\nend\n"
    )


def _vyos(under_the_port: str, beside: str = "") -> str:
    return (
        "interfaces {\n    ethernet eth1 {\n        address 192.0.2.1/24\n"
        f"{under_the_port}    }}\n{beside}}}\nsystem {{\n    host-name r\n}}\n"
    )


def _routeros(menu: str = "", line: str = "") -> str:
    said = f"/interface {menu}\nadd {line}\n" if menu else ""
    return (
        "# by RouterOS 7.16\n"
        f"{said}/ip address\nadd address=192.0.2.1/24 interface=ether2 network=192.0.2.0\n"
        "/system identity\nset name=r\n"
    )


#: One config a platform with nothing of the kind.
_PLAIN = {
    "opnsense": _opnsense("<enable>1</enable>"),
    "fortigate_cli": _fortios(""),
    "vyos": _vyos(""),
    "mikrotik_routeros": _routeros(),
}

_PPPOE_NODE = "    pppoe pppoe0 {\n        source-interface eth1\n%s    }\n"

#: The source, its config, and what the row says ahead of its ending.
_ROWS: dict[str, tuple[str, str, str]] = {
    "opnsense PPPoE": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>pppoe</ipaddr>"),
        "<interfaces><wan>: takes its IPv4 address by PPPoE",
    ),
    "opnsense PPPoE with a mask": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>pppoe</ipaddr><subnet>32</subnet>"),
        "<interfaces><wan>: takes its IPv4 address by PPPoE",
    ),
    "opnsense PPP": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>ppp</ipaddr>"),
        "<interfaces><wan>: takes its IPv4 address by PPP",
    ),
    "opnsense PPTP": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>pptp</ipaddr>"),
        "<interfaces><wan>: takes its IPv4 address by PPTP",
    ),
    "opnsense L2TP": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>l2tp</ipaddr>"),
        "<interfaces><wan>: takes its IPv4 address by L2TP",
    ),
    "opnsense both families": (
        "opnsense",
        _opnsense("<enable>1</enable><ipaddr>pppoe</ipaddr><ipaddrv6>pppoev6</ipaddrv6>"),
        "<interfaces><wan>: takes its IPv4 address by PPPoE and takes its IPv6 address by PPPoE",
    ),
    "opnsense another interface's prefix": (
        "opnsense", _opnsense("<enable>1</enable><ipaddrv6>idassoc6</ipaddrv6>"),
        "<interfaces><wan>: takes its IPv6 address from the prefix another interface is given",
    ),
    "opnsense a word nobody knows": (
        "opnsense",
        _opnsense(f"<enable>1</enable><ipaddr>{_WORD}</ipaddr><subnet>24</subnet>"),
        "<interfaces><wan>: takes its IPv4 address in a way that is not read",
    ),
    "opnsense an IPv6 word nobody knows": (
        "opnsense",
        _opnsense(f"<enable>1</enable><ipaddrv6>{_WORD}</ipaddrv6><subnetv6>64</subnetv6>"),
        "<interfaces><wan>: takes its IPv6 address in a way that is not read",
    ),
    "opnsense no mask": (
        "opnsense", _opnsense("<enable>1</enable><ipaddr>192.0.2.77</ipaddr>"),
        "<interfaces><wan>: states an IPv4 address with no prefix length",
    ),
    "opnsense an empty IPv6 mask": (
        "opnsense",
        _opnsense("<enable>1</enable><ipaddrv6>2001:db8::7</ipaddrv6><subnetv6> </subnetv6>"),
        "<interfaces><wan>: states an IPv6 address with no prefix length",
    ),
    "fortios PPPoE": (
        "fortigate_cli", _fortios("set mode pppoe"),
        "config system interface edit port1: takes its IPv4 address by PPPoE",
    ),
    "fortios PPPoE in capitals": (
        "fortigate_cli", _fortios("set mode PPPOE"),
        "config system interface edit port1: takes its IPv4 address by PPPoE",
    ),
    "fortios a mode nobody knows": (
        "fortigate_cli", _fortios(f"set mode {_WORD}"),
        "config system interface edit port1: takes its IPv4 address in a way that is not read",
    ),
    "fortios IPv6 PPPoE": (
        "fortigate_cli", _fortios("config ipv6\n    set ip6-mode pppoe\nend"),
        "config system interface edit port1: takes its IPv6 address by PPPoE",
    ),
    "fortios IPv6 delegated": (
        "fortigate_cli", _fortios("config ipv6\n    set ip6-mode delegated\nend"),
        "config system interface edit port1: takes its IPv6 address from the prefix another "
        "interface is given",
    ),
    "vyos PPPoE": (
        "vyos", _vyos("", _PPPOE_NODE % ""),
        "interfaces pppoe pppoe0: takes its address by PPPoE",
    ),
    "vyos PPPoE under its port": (
        "vyos", _vyos("        pppoe 0 {\n            user-id u\n        }\n"),
        "interfaces ethernet eth1 pppoe 0: takes its address by PPPoE",
    ),
    # What a node holds is no interface of its own.
    "vyos PPPoE with a node in it": (
        "vyos", _vyos("", _PPPOE_NODE % "        authentication {\n            user u\n        }\n"),
        "interfaces pppoe pppoe0: takes its address by PPPoE",
    ),
    "vyos PPPoE under its port with a node in it": (
        "vyos",
        _vyos("        pppoe 0 {\n            ipv6 {\n                enable\n            }\n        }\n"),
        "interfaces ethernet eth1 pppoe 0: takes its address by PPPoE",
    ),
    "vyos PPPoE that states an address": (
        "vyos", _vyos("", _PPPOE_NODE % "        address 198.51.100.9/24\n"),
        "interfaces pppoe pppoe0: takes its address by PPPoE",
    ),
    "vyos a long name": (
        "vyos", _vyos("", f"    pppoe {_LONG} {{\n        source-interface eth1\n    }}\n"),
        f"interfaces pppoe {_CUT}: takes its address by PPPoE",
    ),
    "vyos an SSTP client": (
        "vyos", _vyos("", "    sstpc sstpc0 {\n        server 198.51.100.1\n    }\n"),
        "interfaces sstpc sstpc0: takes its address from the SSTP server it calls",
    ),
    "vyos a modem": (
        "vyos", _vyos("", "    wwan wwan0 {\n        address dhcp\n    }\n"),
        "interfaces wwan wwan0: has an address, on a kind of interface that is not translated",
    ),
    "vyos another kind": (
        "vyos",
        _vyos("", "    pseudo-ethernet peth0 {\n        address 198.51.100.9/24\n    }\n"),
        "interfaces pseudo-ethernet peth0: has an address, on a kind of interface that is not "
        "translated",
    ),
    "vyos a VLAN of another kind": (
        "vyos",
        _vyos("", "    pseudo-ethernet peth0 {\n        vif 10 {\n            address dhcp\n"
                  "        }\n        vif 20 {\n            disable\n        }\n    }\n"),
        "interfaces pseudo-ethernet peth0 vif 10: has an address, on a kind of interface that is "
        "not translated",
    ),
    "vyos an address the interface makes": (
        "vyos",
        _vyos("", "    wwan wwan0 {\n        ipv6 {\n            address {\n"
                  "                autoconf\n            }\n        }\n    }\n"),
        "interfaces wwan wwan0: has an address, on a kind of interface that is not translated",
    ),
    "vyos an address a VLAN of a VLAN makes": (
        "vyos",
        _vyos("", "    pseudo-ethernet peth0 {\n        vif-s 10 {\n            vif-c 20 {\n"
                  "                ipv6 {\n                    address {\n"
                  "                        autoconf\n                    }\n                }\n"
                  "            }\n        }\n    }\n"),
        "interfaces pseudo-ethernet peth0 vif-s 10 vif-c 20: has an address, on a kind of "
        "interface that is not translated",
    ),
    "vyos PPPoE under a VLAN of its port": (
        "vyos",
        _vyos("        vif 10 {\n            pppoe 0 {\n                user-id u\n"
              "            }\n        }\n"),
        "interfaces ethernet eth1 vif 10 pppoe 0: takes its address by PPPoE",
    ),
    "vyos a modem in set form": (
        "vyos",
        "set interfaces ethernet eth1 address '192.0.2.1/24'\n"
        "set interfaces wwan wwan0 address 'dhcp'\nset system host-name 'r'\n",
        "interfaces wwan wwan0: has an address, on a kind of interface that is not translated",
    ),
    "routeros PPPoE": (
        "mikrotik_routeros", _routeros("pppoe-client", "disabled=no interface=ether1 name=out1"),
        "/interface pppoe-client out1: takes its address by PPPoE",
    ),
    **{
        f"routeros {kind}": (
            "mikrotik_routeros", _routeros(f"{kind}-client", "disabled=no name=out1"),
            f"/interface {kind}-client out1: takes its address from the server it calls",
        )
        for kind in ("l2tp", "ovpn", "ppp", "pptp", "sstp")
    },
    "routeros a client with no name": (
        "mikrotik_routeros", _routeros("pppoe-client", "disabled=no interface=ether1"),
        "/interface pppoe-client: takes its address by PPPoE",
    ),
    "routeros a client with a long name": (
        "mikrotik_routeros", _routeros("pppoe-client", f"disabled=no name={_LONG}"),
        f"/interface pppoe-client {_CUT}: takes its address by PPPoE",
    ),
    "routeros a modem": (
        "mikrotik_routeros", _routeros("lte", "name=lte1"),
        "/interface lte lte1: takes its address from the mobile network",
    ),
    "routeros a modem by its factory name": (
        "mikrotik_routeros",
        _routeros("lte", "").replace("add \n", "set [ find default-name=lte1 ] mtu=1430\n"),
        "/interface lte lte1: takes its address from the mobile network",
    ),
}

#: The same, on an interface the source holds off.
_ROWS_OFF: dict[str, tuple[str, str, str]] = {
    "opnsense": (
        "opnsense", _opnsense("<ipaddr>pppoe</ipaddr>"),
        "<interfaces><wan>: takes its IPv4 address by PPPoE",
    ),
    "fortios": (
        "fortigate_cli", _fortios("set mode pppoe\nset status down"),
        "config system interface edit port1: takes its IPv4 address by PPPoE",
    ),
    "vyos": (
        "vyos", _vyos("", _PPPOE_NODE % "        disable\n"),
        "interfaces pppoe pppoe0: takes its address by PPPoE",
    ),
    "vyos under a port that is off": (
        "vyos", _vyos("        disable\n        pppoe 0 {\n            user-id u\n        }\n"),
        "interfaces ethernet eth1 pppoe 0: takes its address by PPPoE",
    ),
    "vyos a VLAN that is off": (
        "vyos",
        _vyos("", "    pseudo-ethernet peth0 {\n        vif 10 {\n            address dhcp\n"
                  "            disable\n        }\n    }\n"),
        "interfaces pseudo-ethernet peth0 vif 10: has an address, on a kind of interface that is "
        "not translated",
    ),
}

#: Two of a kind, one of them off: a row each, and the one that is on
#: holds the job.
_TWO = {
    "sstpc": "takes its address from the SSTP server it calls",
    "pppoe": "takes its address by PPPoE",
    "wwan": "has an address, on a kind of interface that is not translated",
}

#: Statements with no row of this kind.
_NOT_SAID = {
    "opnsense DHCP": (
        "opnsense",
        _opnsense("<enable>1</enable><ipaddr>dhcp</ipaddr><ipaddrv6>slaac</ipaddrv6>"),
    ),
    "opnsense empty": ("opnsense", _opnsense("<enable>1</enable><ipaddr/><ipaddrv6/>")),
    "fortios static": ("fortigate_cli", _fortios("set mode static")),
    "fortios DHCP": ("fortigate_cli", _fortios("set mode dhcp")),
    # A tunnel's mode is how it is negotiated.
    "fortios a mode of something else": (
        "fortigate_cli",
        _fortios("") + "config vpn ipsec phase1-interface\n    edit \"port1\"\n"
        "        set mode aggressive\n    next\nend\n",
    ),
    "fortios set back": ("fortigate_cli", _fortios("set mode pppoe\nset mode static")),
    "vyos a modem with no address": (
        "vyos", _vyos("", "    wwan wwan0 {\n        apn internet\n    }\n"),
    ),
    "vyos an address that is none": (
        "vyos",
        _vyos("", "    wwan wwan0 {\n        ipv6 {\n            address {\n"
                  "                no-default-link-local\n            }\n        }\n    }\n"),
    ),
    "vyos an address of something else": (
        "vyos", _vyos("") + "service {\n    tftp-server {\n        address 198.51.100.9\n    }\n}\n",
    ),
    # Where the other end is.
    "vyos the address of a peer": (
        "vyos",
        _vyos("", "    wireguard wg0 {\n        peer a {\n            address 198.51.100.9\n"
                  "        }\n    }\n"),
    ),
    "routeros a client nobody enabled": (
        "mikrotik_routeros", _routeros("pppoe-client", "interface=ether1 name=out1"),
    ),
    "routeros a client that is off": (
        "mikrotik_routeros", _routeros("sstp-client", "disabled=yes name=out1"),
    ),
    "routeros a modem that is off": (
        "mikrotik_routeros", _routeros("lte", "disabled=yes name=lte1"),
    ),
}


def _job(source: str, text: str, target: str = "arista_eos"):
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )
    assert job.rendered, job.error
    return job


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "no output has it" in row]


@pytest.mark.parametrize("source", _PLAIN)
def test_the_config_without_it_is_completed(source: str) -> None:
    job = _job(source, _PLAIN[source])
    assert job.status.value == "completed", job.error
    assert not _rows(job)


@pytest.mark.parametrize("case", _ROWS)
def test_it_is_named_and_holds_the_job(case: str) -> None:
    source, text, said = _ROWS[case]
    job = _job(source, text)
    assert _rows(job) == [said + _ON]
    assert job.status.value == "partial"


@pytest.mark.parametrize("case", _ROWS_OFF)
def test_one_that_is_off_is_named_and_holds_nothing(case: str) -> None:
    source, text, said = _ROWS_OFF[case]
    job = _job(source, text)
    assert _rows(job) == [said + _OFF]
    assert job.status.value == "completed", job.error


@pytest.mark.parametrize("case", _NOT_SAID)
def test_what_is_read_or_off_has_no_such_row(case: str) -> None:
    source, text = _NOT_SAID[case]
    job = _job(source, text)
    assert not _rows(job)
    assert job.status.value == "completed", job.error


@pytest.mark.parametrize("printed", [True, False], ids=["as-printed", "bare"])
@pytest.mark.parametrize("case", [
    *(case for case in _ROWS if case.startswith("vyos")),
    *(case for case in _ROWS_OFF if case.startswith("vyos")),
    *(case for case in _NOT_SAID if case.startswith("vyos")),
])
def test_vyos_says_the_same_in_its_set_form(case: str, printed: bool) -> None:
    """``show configuration commands`` prints a ``set`` line a leaf."""
    _source, text, *_said = {**_NOT_SAID, **_ROWS_OFF, **_ROWS}[case]
    brace = _job("vyos", text)
    job = _job("vyos", text if text.startswith("set ") else _set_form(text, printed=printed))
    assert _rows(job) == _rows(brace)
    assert job.status.value == brace.status.value


@pytest.mark.parametrize("set_form", [True, False])
@pytest.mark.parametrize("kind", _TWO)
def test_two_of_a_kind_have_a_row_each(kind: str, set_form: bool) -> None:
    text = _vyos("", (
        f"    {kind} one1 {{\n        address dhcp\n        disable\n    }}\n"
        f"    {kind} two2 {{\n        address dhcp\n    }}\n"
    ))
    job = _job("vyos", _set_form(text, printed=True) if set_form else text)
    assert sorted(_rows(job)) == [
        f"interfaces {kind} one1: {_TWO[kind]}{_OFF}", f"interfaces {kind} two2: {_TWO[kind]}{_ON}",
    ]
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize("word", ["pppoe", _WORD])
def test_the_word_is_in_no_output_and_no_row(word: str, target: str) -> None:
    """Up to 0.9.0 it was written as the address ``pppoe/32``."""
    wan = (
        f"<enable>1</enable><ipaddr>{word}</ipaddr><subnet>32</subnet>"
        f"<ipaddrv6>{word}</ipaddrv6><subnetv6>64</subnetv6>"
    )
    job = _job("opnsense", _opnsense(wan), target)
    assert "192.0.2.1" in job.rendered
    # A VyOS output ends with a comment that lists VyOS's own components,
    # ``pppoe-server`` among them.
    lines = [line for line in job.rendered.lower().split("\n") if not line.startswith("//")]
    assert word not in "\n".join(lines)
    assert word not in " ".join([*job.dropped_tier3_sections, *job.warnings])
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", ["arista_eos", "cisco_nxos", "dell_os10"])
@pytest.mark.parametrize("case", ["opnsense PPPoE", "fortios PPPoE"])
def test_the_port_stays_routed(case: str, target: str) -> None:
    """With its only address left out the port is no switched port."""
    source, text, _said = _ROWS[case]
    stanzas = [part for part in _job(source, text, target).rendered.split("\ninterface ")[1:]
               if "thernet" in part.split("\n", 1)[0]]
    assert len(stanzas) == 2
    assert all("no switchport" in part for part in stanzas)


@pytest.mark.parametrize("states", [(True, False), (False, True)])
def test_one_that_is_stated_twice_is_on_if_either_is(states: tuple[bool, bool]) -> None:
    lost = LostAddresses()
    for on in states:
        lost.add("port 1", "takes its address by PPPoE", on=on)
    assert lost.rows() == ["port 1: takes its address by PPPoE" + _ON]


def test_the_rows_are_bounded_and_the_rest_is_counted() -> None:
    for on in (True, False):
        lost = LostAddresses()
        for number in range(LEFT_OUT_ROWS_SHOWN + 3):
            # Only the last one, which is not listed, is on.
            lost.add(f"port {number}", "takes its address by PPPoE",
                     on=on and number == LEFT_OUT_ROWS_SHOWN + 2)
        *shown, rest = lost.rows()
        assert len(shown) == LEFT_OUT_ROWS_SHOWN
        assert not any(holds_the_job(row) for row in shown)
        assert rest.startswith("interface ...: 3 more interfaces")
        assert holds_the_job(rest) is on
