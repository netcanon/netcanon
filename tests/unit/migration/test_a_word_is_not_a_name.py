"""A word is not a name.

A field that holds a port name is given a port name or nothing, and an
interface record is made only for a name the config configures
something under.  Six parsers broke one half of that or the other, in
the forms below, and each put a line into the output that no device
would take as meant:

* IOS XR ``interface preconfigure TenGigE0/0/0/12`` -- configuration
  the router holds for an interface it does not have -- made an
  interface called ``preconfigure``, written into every target's
  output.
* IOS-XE and IOS XR ``interface ethernet 1/11`` made an interface
  called ``ethernet``; two such stanzas made one name.
* IOS-XE ``ip route 0.0.0.0 0.0.0.0 loopback 66 100`` was a route out
  an interface called ``loopback`` at distance 66, and IOS XR
  ``10.5.0.0/16 Bundle-Ether 10 198.51.100.10`` one out ``Bundle-Ether``
  at distance 10.  IOS XR ``10.0.0.0/8 vrf RED 192.0.2.1`` -- a next
  hop in another VRF -- was a route out an interface called ``vrf``.
* OPNsense ``<dhcpd><lan>`` put the ZONE's name in a DHCP pool's
  interface: Junos bound a DHCP server to ``interface lan``.
* Junos ``set interfaces irb unit 100 ...`` made an empty interface
  ``irb`` beside ``irb.100``, which no target has a name for.
* AOS-CX ``source ip <address>`` and VyOS ``source-address <address>``
  put a VTEP's ADDRESS in its source interface: EOS, NX-OS and IOS-XE
  wrote ``source-interface 10.255.0.1``, and the sanitiser, which
  redacts no interface name, left a public one as it was.  The address
  has a field of its own now, and a target that names an interface
  names the one that holds it (section 7).
* IOS-XE ``ip route <prefix> <mask> dhcp`` kept the keyword in the
  route's interface: other platforms were given a route out an
  interface called ``dhcp``.  The canonical route has no way to say
  "the next hop comes from DHCP", so such a route is left out and a
  row says how many (section 3).
* AOS-CX ``ip route 198.51.100.0/24 loopback 77`` -- the form its own
  renderer writes for a route out a loopback -- was a route out an
  interface called ``loopback`` at distance 77 (section 3).
* OS10 ``ip route 198.51.100.0/24 interface vlan 12`` -- Dell's form
  -- was a route out an interface called ``interface vlan`` at
  distance 12, and with an address before the keyword the address was
  in the name too (section 3).

And once each of those places holds a name and nothing else, a name
there that no classifier reads is a name like any other.  Up to 0.8.2
it held no job: IOS-XE ``ip route ... Serial5/0:2``, out of an
interface the config has no stanza for, was a route out of
``Serial5/0:2`` on EOS, in a job that said ``completed`` (section 8).

Each is read here from the OUTPUT, not from the tree alone: a small
config goes through the plan path the API uses
(``run_plan_with_checked_names`` with an empty port map) onto every
public codec, and the rendered text is read as text and with the
target's own parser.  Where a target cannot say something the pin is a
named set compared for equality with what is measured, so that a
target that comes to say it fails here until its name is taken out.
The committed captures that carry each form are read by path.
"""

from __future__ import annotations

import functools
import ipaddress
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from netcanon.migration._tier3_detection import LEFT_OUT_ROWS_SHOWN, is_left_out_row
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs._helpers import (
    NOT_AN_INTERFACE_TYPE,
    keyword_stanza_rows,
    spaced_port_name,
    without_keyword_or_range_stanzas,
)
from netcanon.migration.codecs.aruba_aoscx import parse as aoscx_parse
from netcanon.migration.codecs.cisco_iosxe_cli import parse as ios_parse
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from netcanon.tools.sanitize import sanitize_intent, sanitize_text

pytestmark = pytest.mark.unit

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"
PUBLIC = list_public_codecs()


@functools.cache
def _plan(source: str, text: str, target: str) -> MigrationJob:
    """*text* onto *target*, as the plan endpoints run it."""
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _job(source: str, text: str, target: str) -> MigrationJob:
    """The same, for a text that has something to render."""
    job = _plan(source, text, target)
    assert job.rendered, f"{source} -> {target}: {job.error}"
    return job


def _capture(rel: str) -> str:
    return (FIXTURES / rel).read_text(encoding="utf-8")


def _lines_with(text: str, word: str) -> list[str]:
    """The lines of *text* in which *word* stands as a word of its own:
    not inside a longer name (``irb.100``, ``interface-range``)."""
    alone = re.compile(r"(?<![\w./:-])" + re.escape(word) + r"(?![\w./:-])")
    return [line.strip() for line in text.splitlines() if alone.search(line)]


def _listed(job: MigrationJob) -> list[str]:
    """Every name a job says something about."""
    return [
        *job.port_renames, *job.port_drops, *job.untranslated_ports, *job.unresolved_ports,
        *(name for names in job.fused_ports.values() for name in names),
    ]


def _holder(tree, ip: str) -> list[str]:
    """The names of the interfaces of *tree* that hold address *ip*."""
    return [
        iface.name for iface in tree.interfaces
        if any(address.ip == ip for address in iface.ipv4_addresses)
    ]


def _own_output_read_back(codec_name: str, text: str):
    """The codec's own render of *text*, parsed again."""
    codec = get_codec(codec_name)
    return codec.parse(codec.render(codec.parse(text)))


# ---------------------------------------------------------------------------
# 1. IOS XR: an interface the router does not have
# ---------------------------------------------------------------------------

_XR = """!! IOS XR Configuration 7.5.2
hostname xr1
interface Loopback 0
 ipv4 address 10.255.0.1 255.255.255.255
!
interface Bundle-Ether 7
 description core
!
interface GigabitEthernet0/0/0/12
 description in-service
 ipv4 address 10.12.0.1 255.255.255.0
!
interface GigabitEthernet0/0/0/13
 bundle id 7 mode active
!
interface preconfigure TenGigE0/0/0/12
 description held-for-a-line-card
 ipv4 address 198.51.100.77 255.255.255.0
 bundle id 7 mode active
!
interface preconfigure TenGigE0/0/0/12.300
 ipv4 address 198.51.100.78 255.255.255.0
 encapsulation dot1q 300
!
router static
 address-family ipv4 unicast
  0.0.0.0/0 10.12.0.254
 !
!
end
"""


def _held(name: str) -> str:
    """The row for an ``interface preconfigure <name>`` stanza: a
    left-out row, which shows the stanza's path and no word of its
    body."""
    return f"preconfigure: interface {name} (held for an interface the source does not have; not translated)"


#: What a job's list says of the two stanzas the router holds and does
#: not run, and all it says.
_HELD = [_held("TenGigE0/0/0/12"), _held("TenGigE0/0/0/12.300")]

#: A text that is nothing but a stanza the router holds.
_ALL_HELD = "interface preconfigure TenGigE0/0/0/1\n shutdown\n!\n"

_PA3 = "real/cisco_iosxr/iosxr_design_cst_pa3_xr752.cfg"


class TestAnInterfaceTheRouterDoesNotHave:
    def test_it_makes_no_record_binds_nothing(self) -> None:
        """Neither the keyword nor the port it names is an interface,
        and nothing in the stanza is read: no member of the bundle, no
        VLAN from its sub-interface, no address."""
        tree = get_codec("cisco_iosxr").parse(_XR)
        assert [iface.name for iface in tree.interfaces] == [
            "Loopback0", "Bundle-Ether7", "GigabitEthernet0/0/0/12", "GigabitEthernet0/0/0/13",
        ]
        assert [(lag.name, lag.members) for lag in tree.lags] == [
            ("Bundle-Ether7", ["GigabitEthernet0/0/0/13"]),
        ]
        assert tree.vlans == []
        assert "198.51.100." not in tree.model_dump_json()
        assert tree.dropped_tier3_sections == _HELD

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_names_it(self, target: str) -> None:
        job = _job("cisco_iosxr", _XR, target)
        assert _lines_with(job.rendered, "preconfigure") == []
        assert "198.51.100." not in job.rendered
        assert "held-for-a-line-card" not in job.rendered
        back = get_codec(target).parse(job.rendered)
        assert not [
            iface.name for iface in back.interfaces
            if "preconfigure" in iface.name.lower() or "tengig" in iface.name.lower()
        ]
        # The port in service is there, by its address, once.
        assert len(_holder(back, "10.12.0.1")) == 1
        assert not [
            name for name in _listed(job)
            if "preconfigure" in name.lower() or "tengig" in name.lower()
        ]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_the_job_says_what_was_left_out(self, target: str) -> None:
        """One row a stanza, of the kind every statement a device holds
        and does not run is given: the stanza's path, and no word of
        its body."""
        job = _job("cisco_iosxr", _XR, target)
        rows = [row for row in job.dropped_tier3_sections if "preconfigure" in row]
        assert rows == _HELD
        assert all(is_left_out_row(row) for row in rows)
        assert not [
            row for row in job.dropped_tier3_sections
            if "held-for" in row or "198.51.100" in row
        ]

    def test_the_capture_that_has_one(self) -> None:
        text = _capture(_PA3)
        assert "\ninterface preconfigure TenGigE0/0/0/12\n" in text.replace("\r\n", "\n")
        tree = get_codec("cisco_iosxr").parse(text)
        names = [iface.name for iface in tree.interfaces]
        assert "preconfigure" not in names and "TenGigE0/0/0/12" not in names
        assert names.count("GigabitEthernet0/0/0/12") == 1
        for target in PUBLIC:
            job = _job("cisco_iosxr", text, target)
            assert _lines_with(job.rendered, "preconfigure") == [], target
            assert [row for row in job.dropped_tier3_sections if "preconfigure" in row] == [
                _held("TenGigE0/0/0/12"),
            ], target
            assert "preconfigure" not in _listed(job), target

    def test_its_own_output_gains_no_interface(self) -> None:
        """IOS XR onto IOS XR: the interfaces of the output are the
        interfaces the source has, and neither the keyword nor the
        port the stanza names is one of them."""
        text = _capture(_PA3)
        tree = get_codec("cisco_iosxr").parse(text)
        rendered = _job("cisco_iosxr", text, "cisco_iosxr").rendered
        written = re.findall(r"(?m)^interface (\S+)", rendered)
        assert sorted(written) == sorted(iface.name for iface in tree.interfaces)
        assert "preconfigure" not in written and "TenGigE0/0/0/12" not in written

    def test_its_own_output_reads_back_right(self) -> None:
        """What the text should give, written out: four interfaces,
        one bundle of one member, the address in service on its port,
        and nothing the held stanzas state."""
        back = _own_output_read_back("cisco_iosxr", _XR)
        assert sorted(iface.name for iface in back.interfaces) == [
            "Bundle-Ether7", "GigabitEthernet0/0/0/12", "GigabitEthernet0/0/0/13", "Loopback0",
        ]
        assert [(lag.name, lag.members) for lag in back.lags] == [
            ("Bundle-Ether7", ["GigabitEthernet0/0/0/13"]),
        ]
        assert _holder(back, "10.12.0.1") == ["GigabitEthernet0/0/0/12"]
        assert _holder(back, "10.255.0.1") == ["Loopback0"]
        assert back.vlans == [] and "198.51.100." not in back.model_dump_json()
        # The output holds no such stanza, so it has no row for one.
        assert back.dropped_tier3_sections == []

    @pytest.mark.parametrize("target", PUBLIC)
    def test_all_held_is_not_completed(self, target: str) -> None:
        """Nothing in such a text is in force, so nothing of it was
        translated: the row is not a sign that a config was read."""
        job = _plan("cisco_iosxr", _ALL_HELD, target)
        assert job.dropped_tier3_sections == [_held("TenGigE0/0/0/1")]
        assert job.status.value == "partial"
        assert job.error is not None and job.error.startswith("No source constructs were recognized")
        assert "statements the source held and did not run" in job.error

    def test_beside_a_line_in_force(self) -> None:
        job = _plan("cisco_iosxr", "hostname xr1\n" + _ALL_HELD, "arista_eos")
        assert job.dropped_tier3_sections == [_held("TenGigE0/0/0/1")]
        assert job.status.value == "completed"

    def test_the_rows_are_bounded(self) -> None:
        """The list is in every answer: past the bound one row counts
        the stanzas that are not listed."""
        more = 50
        text = "hostname xr1\n" + "".join(
            f"interface preconfigure TenGigE0/0/0/{number}\n shutdown\n!\n"
            for number in range(LEFT_OUT_ROWS_SHOWN + more)
        )
        tree = get_codec("cisco_iosxr").parse(text)
        rows = tree.dropped_tier3_sections
        assert len(rows) == LEFT_OUT_ROWS_SHOWN + 1
        assert rows[0] == _held("TenGigE0/0/0/0")
        assert rows[-1] == f"preconfigure: ... ({more} more statements left out; not listed)"
        assert all(is_left_out_row(row) for row in rows) and not tree.interfaces

    def test_the_keyword_in_another_letter_case(self) -> None:
        """``interface`` is read in any letter case, and so is the
        keyword after it."""
        text = _XR.replace(
            "interface preconfigure TenGigE0/0/0/12\n", "Interface PRECONFIGURE TenGigE0/0/0/12\n",
        )
        assert "Interface PRECONFIGURE" in text
        tree = get_codec("cisco_iosxr").parse(text)
        assert [iface.name for iface in tree.interfaces] == [
            "Loopback0", "Bundle-Ether7", "GigabitEthernet0/0/0/12", "GigabitEthernet0/0/0/13",
        ]
        assert [(lag.name, lag.members) for lag in tree.lags] == [
            ("Bundle-Ether7", ["GigabitEthernet0/0/0/13"]),
        ]
        assert tree.dropped_tier3_sections == _HELD


# ---------------------------------------------------------------------------
# 2. A type and its number written apart
# ---------------------------------------------------------------------------

_XE_HEADERS = """hostname xe1
!
interface ethernet 1/11
 description first
 ip address 10.11.0.1 255.255.255.0
!
interface ethernet 1/12
 description second
 ip address 10.12.0.1 255.255.255.0
!
interface Cable 1/2/3:4
 description coax
!
interface Port-channel 5
 description uplink
!
interface GigabitEthernet 1/0/3
 channel-group 5 mode active
!
interface Vlan 20
 ip address 10.20.0.1 255.255.255.0
!
interface Serial0/0/0.100 point-to-point
 ip address 10.30.0.1 255.255.255.252
!
end
"""

#: The seven interfaces that text states, one for each header.
_XE_HEADER_NAMES = [
    "Cable1/2/3:4", "GigabitEthernet1/0/3", "Port-channel5", "Serial0/0/0.100",
    "Vlan20", "ethernet1/11", "ethernet1/12",
]

#: The targets on which a port of module 1 has no name: it is dropped,
#: and the job lists it.
_NO_NAME_FOR_MODULE_ONE = {"aruba_aoss"}

_SPACED = "real/cisco_iosxe/batfish_cisco_interface.txt"


class TestATypeAndItsNumberWrittenApart:
    @pytest.mark.parametrize(
        ("first", "second", "name"),
        [
            ("ethernet", "1/11", "ethernet1/11"),
            ("Cable", "1/2/3:4", "Cable1/2/3:4"),
            ("Bundle-Ether", "10", "Bundle-Ether10"),
            ("Dot11Radio", "0", "Dot11Radio0"),
            ("loopback", "66", "loopback66"),
            # A whole name, and the keyword after it.
            ("Serial0/0/0.100", "point-to-point", "Serial0/0/0.100"),
            ("GigabitEthernet0/0/0/1.100", "l2transport", "GigabitEthernet0/0/0/1.100"),
            # A whole name is whole whatever follows it.
            ("Loopback99", "150", "Loopback99"),
            ("Null0", "250", "Null0"),
            # A type with no number after it is left as it is.
            ("Loopback", None, "Loopback"),
            ("Loopback", "description", "Loopback"),
        ],
    )
    def test_when_two_words_are_one_name(self, first: str, second: str | None, name: str) -> None:
        assert spaced_port_name(first, second) == name

    def test_the_keywords(self) -> None:
        assert sorted(NOT_AN_INTERFACE_TYPE) == ["breakout", "preconfigure", "range"]

    @pytest.mark.parametrize("keyword", sorted(NOT_AN_INTERFACE_TYPE))
    def test_a_keyword_is_never_joined(self, keyword: str) -> None:
        assert spaced_port_name(keyword, "1/0/1") == keyword
        assert spaced_port_name(keyword.upper(), "0/0/0/12") == keyword.upper()

    def test_iosxe_reads_each_header_as_one_name(self) -> None:
        tree = get_codec("cisco_iosxe_cli").parse(_XE_HEADERS)
        assert sorted(iface.name for iface in tree.interfaces) == _XE_HEADER_NAMES
        assert [(lag.name, lag.members) for lag in tree.lags] == [
            ("Port-channel5", ["GigabitEthernet1/0/3"]),
        ]
        assert _holder(tree, "10.11.0.1") == ["ethernet1/11"]
        assert _holder(tree, "10.12.0.1") == ["ethernet1/12"]

    def test_iosxr_reads_each_header_as_one_name(self) -> None:
        tree = get_codec("cisco_iosxr").parse(_XR)
        assert "Loopback0" in [iface.name for iface in tree.interfaces]
        assert [lag.name for lag in tree.lags] == ["Bundle-Ether7"]
        spaced_member = _XR.replace(
            "interface GigabitEthernet0/0/0/13", "interface GigabitEthernet 0/0/0/13",
        )
        assert [(lag.name, lag.members) for lag in get_codec("cisco_iosxr").parse(spaced_member).lags] == [
            ("Bundle-Ether7", ["GigabitEthernet0/0/0/13"]),
        ]

    def test_two_stanzas_are_two_ports(self) -> None:
        """Read back by address: the two are two interfaces of the
        output, or the job lists both as dropped; no interface of
        any output is called by the type alone."""
        dropped_on = set()
        for target in PUBLIC:
            job = _job("cisco_iosxe_cli", _XE_HEADERS, target)
            back = get_codec(target).parse(job.rendered)
            assert not [
                iface.name for iface in back.interfaces
                if iface.name.lower() in ("ethernet", "cable", "port-channel", "vlan")
            ], target
            first, second = _holder(back, "10.11.0.1"), _holder(back, "10.12.0.1")
            if {"ethernet1/11", "ethernet1/12"} <= set(job.unresolved_ports):
                dropped_on.add(target)
                assert not first and not second, target
                continue
            assert len(first) == 1 and len(second) == 1 and first != second, (target, first, second)
        assert dropped_on == _NO_NAME_FOR_MODULE_ONE

    def test_the_capture_that_writes_them_apart(self) -> None:
        text = _capture(_SPACED)
        for header in ("interface Cable 1/2/3:4", "interface ethernet 1/11", "interface ethernet 1/12"):
            assert f"\n{header}\n" in text.replace("\r\n", "\n")
        tree = get_codec("cisco_iosxe_cli").parse(text)
        names = [iface.name for iface in tree.interfaces]
        assert {"ethernet1/11", "ethernet1/12", "Cable1/2/3:4"} <= set(names)
        # No interface is a word with no number in it, and none is there twice.
        assert not [name for name in names if not re.search(r"\d", name)]
        assert len(names) == len(set(names))
        own = _job("cisco_iosxe_cli", text, "cisco_iosxe_cli").rendered
        written = re.findall(r"(?m)^interface (\S+)", own)
        assert "ethernet1/11" in written and "ethernet1/12" in written
        assert not [name for name in written if not re.search(r"\d", name)]

    def test_its_own_output_reads_back_right(self) -> None:
        """Seven headers, seven interfaces, each under the one name its
        two words spell, and each address on its own port."""
        back = _own_output_read_back("cisco_iosxe_cli", _XE_HEADERS)
        assert sorted(iface.name for iface in back.interfaces) == _XE_HEADER_NAMES
        assert [(lag.name, lag.members) for lag in back.lags] == [
            ("Port-channel5", ["GigabitEthernet1/0/3"]),
        ]
        for address, name in (
            ("10.11.0.1", "ethernet1/11"), ("10.12.0.1", "ethernet1/12"),
            ("10.20.0.1", "Vlan20"), ("10.30.0.1", "Serial0/0/0.100"),
        ):
            assert _holder(back, address) == [name]


# ---------------------------------------------------------------------------
# 2b. A keyword where a type would be
# ---------------------------------------------------------------------------

_XE_RANGE = """hostname xe1
!
interface GigabitEthernet1/0/1
 ip address 10.1.0.1 255.255.255.0
!
interface range GigabitEthernet1/0/2 - 3
 description held-as-a-range
 channel-group 3 mode active
!
interface GigabitEthernet1/0/4
 channel-group 4 mode active
!
end
"""

_RANGE_HEADER = "interface range GigabitEthernet1/0/2 - 3"
_RANGE_ROW = (
    f"{_RANGE_HEADER}: names more than one interface; 2 line(s) under it are not "
    "in the output; the job is partial for this"
)

#: OS10's line for splitting a port into lanes, in a text the IOS-XE
#: parser is handed: two of them, and an interface after them.
_XE_BREAKOUT = """hostname sw1
!
interface breakout 1/1/49 map 100g-1x
interface breakout 1/1/50 map 25g-4x
!
interface GigabitEthernet1/0/1
 description uplink
 ip address 10.1.0.1 255.255.255.0
!
end
"""

_BREAKOUT_ROWS = [
    "interface breakout 1/1/49 map 100g-1x",
    "interface breakout 1/1/50 map 25g-4x",
]

#: A stanza whose body has a line indented with a tab, and an empty
#: line with more of the body after it.
_ODD_BODY = (
    "hostname xr1\n"
    "interface preconfigure TenGigE0/0/0/12\n"
    "\tdescription tabbed\n"
    " ipv4 address 198.51.100.77 255.255.255.0\n"
    "\n"
    " bundle id 7 mode active\n"
    "!\n"
    "interface GigabitEthernet0/0/0/13\n"
    " description kept\n"
    "!\n"
)


class TestAKeywordWhereATypeWouldBe:
    def test_the_stanzas_are_taken_out_whole(self) -> None:
        text, headers = without_keyword_or_range_stanzas(_XE_RANGE)
        assert headers == {_RANGE_HEADER: 2}
        assert "range" not in text and "held-as-a-range" not in text and "mode active\n!\nend" in text
        assert "interface GigabitEthernet1/0/4\n channel-group 4 mode active\n" in text

    def test_a_tab_or_an_empty_line_is_body(self) -> None:
        """A stanza ends at the next line that is not indented: a line
        that begins with a tab is of the body, and so is what follows
        an empty line."""
        text, headers = without_keyword_or_range_stanzas(_ODD_BODY)
        assert headers == {"interface preconfigure TenGigE0/0/0/12": 3}
        assert text == (
            "hostname xr1\n"
            "!\n"
            "interface GigabitEthernet0/0/0/13\n"
            " description kept\n"
            "!\n"
        )
        tree = get_codec("cisco_iosxr").parse(_ODD_BODY)
        assert [(iface.name, iface.description) for iface in tree.interfaces] == [
            ("GigabitEthernet0/0/0/13", "kept"),
        ]
        assert tree.lags == [] and "198.51.100." not in tree.model_dump_json()

    def test_a_text_with_none_comes_back_itself(self) -> None:
        """Not a copy of it: the text is whatever was pasted, and most
        of what is pasted has no such stanza."""
        text = "hostname r1\ninterface Loopback0\n ip address 10.0.0.1 255.255.255.255\n!\n"
        assert without_keyword_or_range_stanzas(text) == (text, {})
        assert without_keyword_or_range_stanzas(text)[0] is text

    def test_line_endings_are_kept(self) -> None:
        text, headers = without_keyword_or_range_stanzas(_XE_RANGE.replace("\n", "\r\n"))
        assert headers == {_RANGE_HEADER: 2}
        assert "\n" not in text.replace("\r\n", "")

    def test_a_header_met_twice_is_one_row(self) -> None:
        stanza = "interface  preconfigure   TenGigE0/0/0/1\n shutdown\n!\n"
        _text, headers = without_keyword_or_range_stanzas("hostname r\n" + stanza + stanza)
        assert headers == {"interface preconfigure TenGigE0/0/0/1": 2}

    def test_two_keywords_two_kinds_of_row(self) -> None:
        """A stanza held for hardware that is absent is a statement the
        device does not run: a left-out row.  A range or a breakout
        line is in force where it was typed and is not translated: a
        section that begins with the header as written.  Of the four
        the range alone holds the job, whatever stands under them."""
        rows = keyword_stanza_rows({
            _RANGE_HEADER: 2, "Interface PRECONFIGURE TenGigE0/0/0/1": 1,
            "interface preconfigure Bundle-Ether 9": 0, _BREAKOUT_ROWS[0]: 1,
        })
        assert rows == [
            _held("TenGigE0/0/0/1"), _held("Bundle-Ether 9"), _RANGE_ROW, _BREAKOUT_ROWS[0],
        ]
        assert [is_left_out_row(row) for row in rows] == [True, True, False, False]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_a_range_is_no_interface(self, target: str) -> None:
        """``interface range`` configures several ports and names
        none: no record called ``range``, no bundle of its body, and
        its header in the job's list, as a section."""
        tree = get_codec("cisco_iosxe_cli").parse(_XE_RANGE)
        assert [iface.name for iface in tree.interfaces] == [
            "GigabitEthernet1/0/1", "GigabitEthernet1/0/4",
        ]
        assert [(lag.name, lag.members) for lag in tree.lags] == [
            ("Port-channel4", ["GigabitEthernet1/0/4"]),
        ]
        job = _job("cisco_iosxe_cli", _XE_RANGE, target)
        assert _RANGE_ROW in job.dropped_tier3_sections
        assert not [row for row in job.dropped_tier3_sections if is_left_out_row(row)]
        assert "held-as-a-range" not in job.rendered
        back = get_codec(target).parse(job.rendered)
        assert "range" not in [iface.name.lower() for iface in back.interfaces]
        assert "range" not in [name.lower() for name in _listed(job)]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_a_breakout_line_is_no_interface(self, target: str) -> None:
        """``interface breakout <port> map <profile>`` splits a port
        and names no interface: no record called ``breakout`` (two
        such lines were one name, written twice), none called
        ``breakout1/1/49``, and each line in the job's list, as a
        section."""
        tree = get_codec("cisco_iosxe_cli").parse(_XE_BREAKOUT)
        assert [iface.name for iface in tree.interfaces] == ["GigabitEthernet1/0/1"]
        assert tree.dropped_tier3_sections == _BREAKOUT_ROWS
        job = _job("cisco_iosxe_cli", _XE_BREAKOUT, target)
        assert [row for row in job.dropped_tier3_sections if "breakout" in row] == _BREAKOUT_ROWS
        assert not [row for row in job.dropped_tier3_sections if is_left_out_row(row)]
        assert "breakout" not in job.rendered.lower()
        back = get_codec(target).parse(job.rendered)
        assert not [iface.name for iface in back.interfaces if "breakout" in iface.name.lower()]
        assert not [name for name in _listed(job) if "breakout" in name.lower()]
        # The interface after the two lines is there, by its address.
        assert len(_holder(back, "10.1.0.1")) <= 1
        assert _holder(back, "10.1.0.1") or "GigabitEthernet1/0/1" in job.unresolved_ports

    def test_iosxr_reads_the_keywords_the_same(self) -> None:
        """The two parsers share the list: on IOS XR too a range or a
        breakout header makes no interface and is a section row."""
        text = (
            "!! IOS XR Configuration 7.5.2\nhostname xr1\n"
            "interface breakout 0/0/0/4 map 10g-4x\n"
            "interface range GigabitEthernet0/0/0/2 - 3\n description typed\n!\n"
            "interface GigabitEthernet0/0/0/1\n ipv4 address 10.0.0.1 255.255.255.0\n!\nend\n"
        )
        tree = get_codec("cisco_iosxr").parse(text)
        assert [iface.name for iface in tree.interfaces] == ["GigabitEthernet0/0/0/1"]
        assert tree.dropped_tier3_sections == [
            "interface breakout 0/0/0/4 map 10g-4x",
            "interface range GigabitEthernet0/0/0/2 - 3: names more than one interface; 1 line(s) "
            "under it are not in the output; the job is partial for this",
        ]


# ---------------------------------------------------------------------------
# 3. IOS-XE static routes: a spaced interface, and the keyword dhcp;
#    and AOS-CX and OS10 static routes out a spaced interface
# ---------------------------------------------------------------------------

_ROUTES = "real/cisco_iosxe/batfish_cisco_ip_route.txt"
_DHCP_ROUTES = "real/cisco_iosxe/racc_csr1_iosxe173_umbrella_sig.txt"

_XE_ROUTES = """hostname xe1
!
interface Loopback77
 ip address 10.255.0.77 255.255.255.255
!
interface GigabitEthernet1/0/1
 ip address 10.1.0.1 255.255.255.0
!
ip route 198.51.100.0 255.255.255.0 loopback 77 123
ip route 192.0.2.0 255.255.255.0 GigabitEthernet 1/0/1 10.1.0.2 45
!
end
"""

#: Targets whose output, read back, has no route out the loopback: it
#: has no loopback 77, or its codec writes or reads no such route.
_NO_ROUTE_OUT_THE_LOOPBACK = {
    "aruba_aoss",       # no loopback 77: the name is dropped, and listed
    "cisco_iosxe",      # the NETCONF codec renders no static route
    "juniper_junos",    # writes no route whose next hop is an interface alone
    "opnsense",         # writes no route whose next hop is an interface alone
}

#: Targets whose route has no distance: a route is written at none (its
#: validation report says the distance is lost).
_WRITES_NO_DISTANCE = {"opnsense"}



def _dhcp_route_lines(text: str) -> list[str]:
    """The ``ip route ... dhcp`` lines of a text, white space apart."""
    return sorted(
        " ".join(line.split()) for line in text.splitlines()
        if re.match(r"ip route .* dhcp\s*$", line)
    )


def _check_the_loopbacks_route() -> None:
    no_route = set()
    for target in PUBLIC:
        job = _job("cisco_iosxe_cli", _XE_ROUTES, target)
        back = get_codec(target).parse(job.rendered)
        assert "loopback" not in [iface.name.lower() for iface in back.interfaces], target
        routes = [route for route in back.static_routes if route.destination == "198.51.100.0/24"]
        if not routes:
            no_route.add(target)
            continue
        (route,) = routes
        out = route.interface or route.gateway
        assert out == job.port_renames.get("loopback77", "loopback77"), target
        assert route.metric == (0 if target in _WRITES_NO_DISTANCE else 123), target
    assert no_route == _NO_ROUTE_OUT_THE_LOOPBACK
    cx = _job("cisco_iosxe_cli", _XE_ROUTES, "aruba_aoscx").rendered
    assert "ip route 198.51.100.0/24 loopback 77 distance 123" in cx.splitlines()


def _route_words(line: str):
    """(interface, gateway, distance, name) of one IOS-XE route line."""
    tree = get_codec("cisco_iosxe_cli").parse("hostname r1\n!\n" + line + "\n!\nend\n")
    assert tree.dropped_tier3_sections == []
    (route,) = tree.static_routes
    return route.interface, route.gateway, route.metric, route.description


class TestARouteOutASpacedInterface:
    @pytest.mark.parametrize(
        ("line", "read"),
        [
            ("ip route 0.0.0.0 0.0.0.0 loopback 66 100", ("loopback66", "", 100, "")),
            ("ip route 0.0.0.0 0.0.0.0 loopback99 150", ("loopback99", "", 150, "")),
            ("ip route 0.0.0.0 0.0.0.0 dialer 1 250", ("dialer1", "", 250, "")),
            ("ip route 0.0.0.0 0.0.0.0 Dialer2 253", ("Dialer2", "", 253, "")),
            ("ip route 0.0.0.0 0.0.0.0 Null 0", ("Null0", "", 0, "")),
            ("ip route 10.9.0.0 255.255.0.0 GigabitEthernet 0/0/1 10.0.0.2 20 name wan",
             ("GigabitEthernet0/0/1", "10.0.0.2", 20, "wan")),
            ("ip route 10.9.0.0 255.255.0.0 Serial5/1:5 1.2.32.59 240", ("Serial5/1:5", "1.2.32.59", 240, "")),
            ("ip route 10.9.0.0 255.255.0.0 1.2.32.39 210", ("", "1.2.32.39", 210, "")),
            ("ip route vrf red 10.9.0.0 255.255.0.0 loopback 5 7", ("loopback5", "", 7, "")),
            ("ipv6 route ::/0 loopback 66 100", ("loopback66", "", 100, "")),
            ("ipv6 route ::/0 dialer 1 250", ("dialer1", "", 250, "")),
            ("ipv6 route 2001:db8::/32 GigabitEthernet 0/0/1 2001:db8::1 30",
             ("GigabitEthernet0/0/1", "2001:db8::1", 30, "")),
            # The distance is the FIRST bare number after the next hop:
            # a second one is read past, and does not replace it.
            ("ip route 10.9.0.0 255.255.0.0 1.2.32.39 210 77", ("", "1.2.32.39", 210, "")),
            ("ip route 0.0.0.0 0.0.0.0 loopback 66 100 7", ("loopback66", "", 100, "")),
            ("ipv6 route ::/0 dialer 1 250 9", ("dialer1", "", 250, "")),
        ],
    )
    def test_the_number_after_is_the_distance(self, line: str, read: tuple) -> None:
        assert _route_words(line) == read

    @pytest.mark.parametrize(
        ("line", "read"),
        [
            ("ip route 0.0.0.0 0.0.0.0 Dialer 10.0.0.1", ("Dialer", "10.0.0.1", 0, "")),
            ("ip route 0.0.0.0 0.0.0.0 Dialer 10.0.0.1 50", ("Dialer", "10.0.0.1", 50, "")),
            ("ip route vrf red 10.9.0.0 255.255.0.0 Serial 192.0.2.1 name wan", ("Serial", "192.0.2.1", 0, "wan")),
            ("ipv6 route ::/0 Dialer 2001:db8::1", ("Dialer", "2001:db8::1", 0, "")),
            ("ipv6 route ::/0 Dialer 2001:db8::1 30", ("Dialer", "2001:db8::1", 30, "")),
            # An address of the other family is no number either.
            ("ipv6 route ::/0 Dialer 10.0.0.1", ("Dialer", "", 0, "")),
            ("ip route 0.0.0.0 0.0.0.0 Dialer 2001:db8::1", ("Dialer", "", 0, "")),
            # With its number, the type is joined to it and the address is the gateway.
            ("ip route 0.0.0.0 0.0.0.0 Dialer 1 10.0.0.1 50", ("Dialer1", "10.0.0.1", 50, "")),
            ("ipv6 route ::/0 Dialer 1 2001:db8::1 30", ("Dialer1", "2001:db8::1", 30, "")),
        ],
    )
    def test_an_address_is_no_number(self, line: str, read: tuple) -> None:
        """A type word with an ADDRESS after it is not a name written
        apart: the address is the gateway.  Joined, the route went out
        ``Dialer10.0.0.1`` and had no next hop."""
        assert _route_words(line) == read

    @pytest.mark.parametrize(
        ("line", "next_hop"),
        [
            (
                "ip route 0.0.0.0 0.0.0.0 Dialer 10.0.0.1",
                "set routing-options static route 0.0.0.0/0 next-hop 10.0.0.1",
            ),
            (
                "ipv6 route ::/0 Dialer 2001:db8::1",
                "set routing-options rib inet6.0 static route ::/0 next-hop 2001:db8::1",
            ),
        ],
    )
    def test_the_gateway_reaches_the_output(self, line: str, next_hop: str) -> None:
        """Onto Junos, which writes a route by its next hop (an IPv6
        one under ``rib inet6.0``); and this codec's own output has the
        line as it was."""
        text = "hostname r1\n!\n" + line + "\n!\nend\n"
        assert next_hop in _job("cisco_iosxe_cli", text, "juniper_junos").rendered.splitlines()
        assert line in _job("cisco_iosxe_cli", text, "cisco_iosxe_cli").rendered.splitlines()

    def test_it_is_the_loopbacks_route(self) -> None:
        """Read back: the route to 198.51.100.0/24 is out the port the
        job says ``loopback77`` became, at distance 123.  AOS-CX writes
        the loopback as its own grammar does, ``loopback 77``; up to
        0.8.2 its own parser read that as a route out ``loopback``."""
        _check_the_loopbacks_route()

    def test_the_capture_that_writes_them_apart(self) -> None:
        text = _capture(_ROUTES)
        assert "\nip route 0.0.0.0 0.0.0.0 loopback 66 100\n" in text.replace("\r\n", "\n")
        tree = get_codec("cisco_iosxe_cli").parse(text)
        out = [(route.destination, route.interface, route.metric) for route in tree.static_routes if route.interface]
        assert ("0.0.0.0/0", "loopback66", 100) in out and ("::/0", "loopback66", 100) in out
        assert ("0.0.0.0/0", "dialer1", 250) in out and ("::/0", "dialer1", 250) in out
        assert not [route for route in tree.static_routes if not re.search(r"\d", route.interface or "0")]
        own = _job("cisco_iosxe_cli", text, "cisco_iosxe_cli").rendered.splitlines()
        assert "ip route 0.0.0.0 0.0.0.0 loopback66 100" in own
        assert "ipv6 route ::/0 dialer1 250" in own


#: AOS-CX names a loopback, a VLAN interface and a LAG's sub-interface
#: by a type word and a number apart (``interface loopback 77``), and
#: its renderer writes a route out one the same way.
_CX_ROUTES = """hostname cx1
interface loopback 77
    ip address 10.255.0.77/32
interface vlan 10
    ip address 10.1.0.1/24
ip route 198.51.100.0/24 loopback 77 distance 123
ip route 192.0.2.0/24 vlan 10 10.1.0.2 distance 45
ipv6 route 2001:db8:9::/48 loopback 77 7
"""

#: What the source holds: each route out the interface its line names.
_CX_ROUTES_HELD = [
    ("198.51.100.0/24", "loopback 77", "", 123),
    ("192.0.2.0/24", "vlan 10", "10.1.0.2", 45),
    ("2001:db8:9::/48", "loopback 77", "", 7),
]


def _cx_route_words(line: str) -> list[tuple]:
    """(interface, gateway, distance, VRF) of the route of one AOS-CX
    route line."""
    tree = get_codec("aruba_aoscx").parse("hostname cx\n" + line + "\n")
    assert tree.dropped_tier3_sections == []
    return [(route.interface, route.gateway, route.metric, route.vrf) for route in tree.static_routes]


def _check_the_cx_routes() -> None:
    """The source's routes are held as their lines name them, and onto
    every public codec each route that is written goes out the name the
    job says its interface became, at its distance, with its gateway;
    read back, no target has an interface or a route out ``loopback`` or
    ``vlan`` alone."""
    tree = get_codec("aruba_aoscx").parse(_CX_ROUTES)
    held = [(r.destination, r.interface, r.gateway, r.metric) for r in tree.static_routes]
    assert held == _CX_ROUTES_HELD
    no_route = set()
    for target in PUBLIC:
        job = _job("aruba_aoscx", _CX_ROUTES, target)
        back = get_codec(target).parse(job.rendered)
        names = [iface.name.lower() for iface in back.interfaces]
        assert "loopback" not in names and "vlan" not in names, target
        routes = {route.destination: route for route in back.static_routes}
        if "198.51.100.0/24" not in routes:
            no_route.add(target)
        for destination, interface, gateway, metric in _CX_ROUTES_HELD:
            route = routes.get(destination)
            if route is None:
                continue
            assert route.interface.lower() not in ("loopback", "vlan"), (target, destination)
            if route.interface:
                assert route.interface == job.port_renames.get(interface, interface), (target, destination)
            distance = 0 if target in _WRITES_NO_DISTANCE else metric
            assert (route.gateway, route.metric) == (gateway, distance), (target, destination)
    assert no_route == _NO_ROUTE_OUT_THE_LOOPBACK


class TestAnAosCxRouteOutASpacedInterface:
    """Up to 0.8.2 the AOS-CX parser read a route's next hop a word at a
    time: ``loopback 77`` -- the form its own renderer writes -- was a
    route out ``loopback`` at distance 77, and ``vlan 10 10.1.0.2`` one
    out ``vlan`` at distance 10, its gateway lost.  The word and its
    number are one name, the one ``interface loopback 77`` makes."""

    @pytest.mark.parametrize(
        ("line", "read"),
        [
            ("ip route 198.51.100.0/24 loopback 77", ("loopback 77", "", 0, "")),
            ("ip route 198.51.100.0/24 loopback 77 distance 123", ("loopback 77", "", 123, "")),
            ("ip route 198.51.100.0/24 loopback 77 5", ("loopback 77", "", 5, "")),
            ("ip route 198.51.100.0/24 Loopback 7 vrf red", ("Loopback 7", "", 0, "red")),
            ("ip route 198.51.100.0/24 vlan 10 10.0.0.2 distance 20", ("vlan 10", "10.0.0.2", 20, "")),
            ("ip route 198.51.100.0/24 vlan 10 10.0.0.2 20", ("vlan 10", "10.0.0.2", 20, "")),
            ("ip route 198.51.100.0/24 lag 1.201", ("lag 1.201", "", 0, "")),
            ("ip route 198.51.100.0/24 tunnel 3 9", ("tunnel 3", "", 9, "")),
            ("ipv6 route 2001:db8::/32 vlan 10 2001:db8::1 distance 30", ("vlan 10", "2001:db8::1", 30, "")),
            ("ipv6 route 2001:db8::/32 loopback 3 7", ("loopback 3", "", 7, "")),
            # Written joined, it is the name ``interface loopback77`` makes.
            ("ip route 198.51.100.0/24 loopback77 5", ("loopback77", "", 5, "")),
            ("ipv6 route 2001:db8::/32 vlan10", ("vlan10", "", 0, "")),
            # A name that is whole already: the number after it is the distance.
            ("ip route 198.51.100.0/24 1/1/1 5", ("1/1/1", "", 5, "")),
            ("ip route 198.51.100.0/24 1/1/1 10.0.0.2 5", ("1/1/1", "10.0.0.2", 5, "")),
            ("ip route 198.51.100.0/24 10.0.0.2 5 vrf red", ("", "10.0.0.2", 5, "red")),
            ("ipv6 route 2001:db8::/32 2001:db8::1 7", ("", "2001:db8::1", 7, "")),
            # A type word with no number is left as it was.
            ("ip route 198.51.100.0/24 vlan", ("vlan", "", 0, "")),
        ],
    )
    def test_the_type_and_its_number_are_one_name(self, line: str, read: tuple) -> None:
        assert _cx_route_words(line) == [read]

    @pytest.mark.parametrize(
        ("header", "next_hop"),
        [
            ("loopback 77", "loopback 77"),
            ("loopback77", "loopback77"),
            ("vlan 10", "vlan 10 10.1.0.2"),
            ("vlan10", "vlan10 10.1.0.2"),
            ("Tunnel100", "Tunnel100"),
        ],
    )
    def test_the_route_is_out_an_interface_of_the_tree(self, header: str, next_hop: str) -> None:
        """A route is out the name its interface's own stanza makes,
        written apart or joined: in the tree a parse makes, the route
        and the interface are one name."""
        tree = get_codec("aruba_aoscx").parse(
            f"hostname cx\ninterface {header}\n    ip address 10.1.0.1/24\n"
            f"ip route 198.51.100.0/24 {next_hop} distance 5\n",
        )
        (route,) = tree.static_routes
        assert route.interface in [iface.name for iface in tree.interfaces]

    def test_every_target_writes_the_route_out_the_interface(self) -> None:
        _check_the_cx_routes()

    def test_its_own_output_reads_back_the_same(self) -> None:
        own = _job("aruba_aoscx", _CX_ROUTES, "aruba_aoscx").rendered
        assert "ip route 198.51.100.0/24 loopback 77 distance 123" in own.splitlines()
        assert "ip route 192.0.2.0/24 vlan 10 10.1.0.2 distance 45" in own.splitlines()
        back = get_codec("aruba_aoscx").parse(own)
        assert [(r.destination, r.interface, r.gateway, r.metric) for r in back.static_routes] == _CX_ROUTES_HELD

    def test_the_checks_fail_when_the_name_is_read_a_word_at_a_time(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With the 0.8.1 reading put back, the route out the loopback
        read back from AOS-CX is out ``loopback``, and the AOS-CX source
        loses its routes' names and its gateway."""
        monkeypatch.setattr(
            aoscx_parse, "_spaced_next_hop", lambda word, gateway, rest, address: (word, gateway, rest),
        )
        with pytest.raises(AssertionError):
            _check_the_loopbacks_route()
        with pytest.raises(AssertionError):
            _check_the_cx_routes()

    def test_its_own_output_reads_back_right(self) -> None:
        """Two lines, two routes: each out the one name its words
        spell, at the distance written after it."""
        back = _own_output_read_back("cisco_iosxe_cli", _XE_ROUTES)
        assert sorted((r.destination, r.gateway, r.interface, r.metric) for r in back.static_routes) == [
            ("192.0.2.0/24", "10.1.0.2", "GigabitEthernet1/0/1", 45),
            ("198.51.100.0/24", "", "loopback77", 123),
        ]


#: OS10 writes a route's next hop as an address, ``interface`` and the
#: interface's type and number apart, or both, the address first, then
#: the route's preference (Dell, SmartFabric OS10 User Guide, "Configure
#: static routing").  Written out here, not taken from the codec.
_OS10_ROUTES = """hostname os1
interface vlan 12
 no shutdown
 ip address 10.1.0.1/24
!
interface ethernet1/1/5
 no shutdown
 no switchport
 ip address 10.2.0.1/24
!
ip route 198.51.100.0/24 interface vlan 12 123
ip route 192.0.2.0/24 10.2.0.2 interface ethernet 1/1/5 45
ip route 203.0.113.0/24 10.1.0.2
ipv6 route 2001:db8:9::/48 interface vlan 12 7
"""

#: What the source holds: each route out the interface its line names.
_OS10_ROUTES_HELD = [
    ("198.51.100.0/24", "vlan12", "", 123),
    ("192.0.2.0/24", "ethernet1/1/5", "10.2.0.2", 45),
    ("203.0.113.0/24", "", "10.1.0.2", 0),
    ("2001:db8:9::/48", "vlan12", "", 7),
]

#: Targets whose output, read back, has no route out of the VLAN
#: interface: it has no name for ``vlan12``, or its codec writes or
#: reads no such route.  Each job is ``partial``, and the check says so.
_NO_ROUTE_OUT_THE_VLAN = {
    "cisco_iosxe",      # the NETCONF codec renders no static route
    "cisco_iosxr",      # no name for the VLAN interface: dropped, and listed
    "juniper_junos",    # writes no route whose next hop is an interface alone
    "opnsense",         # writes no route whose next hop is an interface alone
    "vyos",             # no name for the VLAN interface: dropped, and listed
}

#: The row for a route line whose next hop the OS10 parser does not
#: read, written out here.
_OS10_ROUTE_NOT_READ = (
    "ip route: {count} route(s) in {where} whose line is not read, for its destination, its "
    "next hop or a word after it: not in the output; the job is partial for this"
)


def _os10_route_words(line: str) -> list[tuple]:
    """(interface, gateway, distance, VRF) of the route of one OS10
    route line."""
    tree = get_codec("dell_os10").parse(line + "\n")
    assert tree.dropped_tier3_sections == []
    return [(route.interface, route.gateway, route.metric, route.vrf) for route in tree.static_routes]


def _check_the_os10_routes() -> None:
    """The source's routes are held as their lines name them, and onto
    every public codec each route that is written goes out the name the
    job says its interface became, at its distance, with its gateway; a
    job whose output has a route the source holds missing is not
    ``completed``; and read back, no target has a route out of a name
    that holds a space, the word ``interface`` or an address."""
    tree = get_codec("dell_os10").parse(_OS10_ROUTES)
    held = [(r.destination, r.interface, r.gateway, r.metric) for r in tree.static_routes]
    assert held == _OS10_ROUTES_HELD
    assert {name for _, name, _, _ in held if name} <= {iface.name for iface in tree.interfaces}
    no_route = set()
    for target in PUBLIC:
        job = _job("dell_os10", _OS10_ROUTES, target)
        back = get_codec(target).parse(job.rendered)
        routes = {route.destination: route for route in back.static_routes}
        if "198.51.100.0/24" not in routes:
            no_route.add(target)
        for destination, interface, gateway, metric in _OS10_ROUTES_HELD:
            route = routes.get(destination)
            if route is None:
                assert job.status != MigrationJobStatus.completed, (target, destination)
                continue
            assert "interface" not in route.interface.lower().split(), (target, destination)
            assert not re.search(r"\d+\.\d+\.\d+\.\d+", route.interface), (target, destination)
            if route.interface:
                expected = job.port_renames.get(interface, interface)
                if not get_codec(target).port_names_case_sensitive:
                    # One name on a platform that does not count case:
                    # AOS-S writes ``vlan 12`` and reads ``Vlan12``.
                    expected, got = expected.lower(), route.interface.lower()
                else:
                    got = route.interface
                assert got == expected, (target, destination)
            distance = 0 if target in _WRITES_NO_DISTANCE else metric
            assert (route.gateway, route.metric) == (gateway, distance), (target, destination)
    assert no_route == _NO_ROUTE_OUT_THE_VLAN


def _split_nexthop_as_in_0_8_1(rest: str) -> tuple[str, str, int]:
    """The OS10 next-hop reader of 0.8.1, written out: a trailing
    number is the distance, an address last is the gateway, and every
    other word is the interface's name."""
    tokens = rest.split()
    metric = 0
    if len(tokens) > 1 and tokens[-1].isdigit():
        metric = int(tokens[-1])
        tokens = tokens[:-1]

    def is_address(token: str) -> bool:
        try:
            ipaddress.ip_address(token)
        except ValueError:
            return False
        return True

    if len(tokens) == 1:
        return (tokens[0], "", metric) if is_address(tokens[0]) else ("", tokens[0], metric)
    if is_address(tokens[-1]):
        return tokens[-1], " ".join(tokens[:-1]), metric
    return "", " ".join(tokens), metric


class TestAnOs10RouteOutAnInterface:
    """Up to 0.8.2 the OS10 parser kept the keyword ``interface`` in a
    route's interface and took the type's number for the distance:
    ``interface vlan 10`` was a route out of ``interface vlan`` at
    distance 10, and ``10.1.1.2 interface vlan 12`` -- Dell's own form
    -- one out of ``10.1.1.2 interface vlan`` with no gateway.  The
    renderer wrote the interface with no keyword and before the
    address, a form Dell does not give."""

    @pytest.mark.parametrize(
        ("line", "read"),
        [
            ("ip route 198.51.100.0/24 interface vlan 12", ("vlan12", "", 0, "")),
            ("ip route 198.51.100.0/24 interface vlan 12 123", ("vlan12", "", 123, "")),
            ("ip route 198.51.100.0/24 interface Vlan 12 123", ("vlan12", "", 123, "")),
            ("ip route 198.51.100.0/24 interface vlan12 5", ("vlan12", "", 5, "")),
            ("ip route 198.51.100.0/24 interface ethernet 1/1/5", ("ethernet1/1/5", "", 0, "")),
            ("ip route 198.51.100.0/24 interface port-channel 10 20", ("port-channel10", "", 20, "")),
            ("ip route 198.51.100.0/24 10.1.1.2 interface vlan 12", ("vlan12", "10.1.1.2", 0, "")),
            ("ip route vrf red 198.51.100.0/24 10.1.1.2 interface vlan 12 45", ("vlan12", "10.1.1.2", 45, "red")),
            ("ip route 198.51.100.0 255.255.255.0 10.1.1.2 interface vlan 12", ("vlan12", "10.1.1.2", 0, "")),
            ("ipv6 route 2001:db8::/32 2001:db8::1 interface vlan 12 30", ("vlan12", "2001:db8::1", 30, "")),
            ("ip route 198.51.100.0/24 10.1.1.2 200", ("", "10.1.1.2", 200, "")),
            # The forms this codec wrote up to 0.8.2: no keyword, the
            # interface before the address.
            ("ip route 198.51.100.0/24 ethernet 1/1/5", ("ethernet1/1/5", "", 0, "")),
            ("ip route 198.51.100.0/24 ethernet1/1/5 10.1.1.2 45", ("ethernet1/1/5", "10.1.1.2", 45, "")),
            ("ip route 198.51.100.0/24 vlan12 7", ("vlan12", "", 7, "")),
        ],
    )
    def test_the_type_and_its_number_are_one_name(self, line: str, read: tuple) -> None:
        assert _os10_route_words(line) == [read]

    @pytest.mark.parametrize(
        "line",
        [
            "ip route 198.51.100.0/24 interface vlan",
            "ip route 198.51.100.0/24 interface",
            "ip route 198.51.100.0/24 interface vlan 12 123 tag 5",
            "ip route 198.51.100.0/24 10.1.1.2 interface null 0",
            "ip route 198.51.100.0/24 200",
            "ip route 198.51.100.0/24 10.1.1.2 99999999999",
            "ip route 198.51.100.0/24 10.1.1.2 vlan12",
        ],
    )
    def test_a_next_hop_not_read_is_left_out_and_said(self, line: str) -> None:
        """No address and no interface, the keyword with no number, a
        null interface beside an address, a distance of more digits than
        a distance has, a bare word after an address, or a word after
        the distance: the route is left out whole and a row counts it
        (the same line twice is one route), where up to 0.8.2 its words
        were an interface's name.  The row reaches a job onto another
        codec, and no route to the destination is in its output."""
        tree = get_codec("dell_os10").parse(f"{line}\n{line}\nip route 203.0.113.0/24 10.1.0.2\n")
        assert [r.destination for r in tree.static_routes] == ["203.0.113.0/24"]
        said = _OS10_ROUTE_NOT_READ.format(count=1, where="the global table")
        assert tree.dropped_tier3_sections == [said]
        job = _job("dell_os10", f"hostname os1\n{line}\nip route 203.0.113.0/24 10.1.0.2\n", "cisco_nxos")
        assert said in job.dropped_tier3_sections
        assert job.status == MigrationJobStatus.partial
        assert _lines_with(job.rendered, "198.51.100.0/24") == []

    @pytest.mark.parametrize(
        ("header", "next_hop"),
        [
            ("vlan 12", "interface vlan 12"),
            ("vlan12", "10.1.0.2 interface vlan 12"),
            ("Vlan 12", "interface vlan12"),
            ("ethernet1/1/5", "interface ethernet 1/1/5"),
            ("ethernet 1/1/5", "10.1.0.2 interface ethernet1/1/5"),
            ("port-channel10", "interface port-channel 10"),
        ],
    )
    def test_the_route_is_out_an_interface_of_the_tree(self, header: str, next_hop: str) -> None:
        """A route is out the name its interface's own header makes,
        written apart or joined: in the tree a parse makes, the route
        and the interface are one name."""
        tree = get_codec("dell_os10").parse(
            f"interface {header}\n no shutdown\n ip address 10.1.0.1/24\n!\n"
            f"ip route 198.51.100.0/24 {next_hop} 5\n",
        )
        (route,) = tree.static_routes
        assert route.interface in [iface.name for iface in tree.interfaces]

    def test_every_target_writes_the_route_out_the_interface(self) -> None:
        _check_the_os10_routes()

    def test_its_own_output_is_dells_form(self) -> None:
        """Parsed and rendered here, not through the cached plan, so
        that the check below can run it with the old reading."""
        codec = get_codec("dell_os10")
        own = codec.render(codec.parse(_OS10_ROUTES)).splitlines()
        assert "ip route 198.51.100.0/24 interface vlan 12 123" in own
        assert "ip route 192.0.2.0/24 10.2.0.2 interface ethernet 1/1/5 45" in own
        assert "ipv6 route 2001:db8:9::/48 interface vlan 12 7" in own
        back = get_codec("dell_os10").parse("\n".join(own))
        assert [(r.destination, r.interface, r.gateway, r.metric) for r in back.static_routes] == _OS10_ROUTES_HELD

    def test_a_route_out_another_vendors_interface(self) -> None:
        """Onto OS10 a route out of the name the job gives an IOS-XE
        port is written in Dell's form and read back out of that name;
        a name of another shape, left as it was, is written whole after
        the keyword and read back whole."""
        out = _job("cisco_iosxe_cli", _XE_ROUTES, "dell_os10")
        lines = out.rendered.splitlines()
        port = out.port_renames["GigabitEthernet1/0/1"]
        assert re.fullmatch(r"ethernet\d+/\d+/\d+", port)
        type_word, number = re.fullmatch(r"(ethernet)(\S+)", port).groups()
        assert f"ip route 192.0.2.0/24 10.1.0.2 interface {type_word} {number} 45" in lines
        tree = CanonicalIntent(source_vendor="cisco_iosxe_cli")
        tree.static_routes = get_codec("cisco_iosxe_cli").parse(
            "hostname r1\n!\nip route 10.9.0.0 255.255.0.0 Tunnel5 10.0.0.2 20\n!\nend\n",
        ).static_routes
        written = get_codec("dell_os10").render(tree)
        assert "ip route 10.9.0.0/16 10.0.0.2 interface Tunnel5 20" in written.splitlines()
        (back,) = get_codec("dell_os10").parse(written).static_routes
        assert (back.interface, back.gateway, back.metric) == ("Tunnel5", "10.0.0.2", 20)

    def test_the_checks_fail_with_the_reading_of_0_8_1(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """With the 0.8.1 reading put back, the OS10 source loses its
        routes' names, its gateway and its distances."""
        from netcanon.migration.codecs.dell_os10 import parse as os10_parse

        monkeypatch.setattr(os10_parse, "_split_nexthop", _split_nexthop_as_in_0_8_1)
        with pytest.raises(AssertionError):
            _check_the_os10_routes()
        with pytest.raises(AssertionError):
            self.test_its_own_output_is_dells_form()


def _dhcp_row(family: str, count: int) -> str:
    """The row a route whose next hop comes from DHCP gives, as written
    out here and not taken from the parser."""
    return (
        f"{family} route: {count} route(s) whose next hop is learned from DHCP "
        f"({family} route ... dhcp): the tree has no form for one; not translated"
        "; the job is partial for this"
    )


#: Routes whose next hop comes from DHCP, beside one that has its own,
#: which reaches every target that writes a route (so that a check of
#: the output cannot pass on an output with no routes in it).
_XE_DHCP = """hostname xe1
!
ip route 0.0.0.0 0.0.0.0 dhcp
ip route 198.51.100.0 255.255.255.0 GigabitEthernet1 dhcp 200
ipv6 route ::/0 dhcp
ip route 192.0.2.0 255.255.255.0 10.1.0.9
!
end
"""
_DHCP_DESTINATIONS = {"0.0.0.0/0", "198.51.100.0/24", "::/0"}

#: Targets whose output has no static route at all.
_RENDERS_NO_STATIC_ROUTE = {"cisco_iosxe"}


def _check_no_route_from_dhcp(target: str, job: MigrationJob) -> None:
    """*job* (``_XE_DHCP`` onto *target*) wrote no route whose next hop
    comes from DHCP, kept the one beside them, and says each.

    Read three ways: the text, for the keyword as a word of its own;
    the target's own parser, for a route to each of those destinations
    or out ``dhcp``; and the job's rows."""
    assert _lines_with(job.rendered, "dhcp") == [], target
    back = get_codec(target).parse(job.rendered)
    assert not [
        route for route in back.static_routes
        if route.destination in _DHCP_DESTINATIONS
        or "dhcp" in (route.interface.lower(), route.gateway.lower())
    ], target
    kept = [route.gateway for route in back.static_routes if route.destination == "192.0.2.0/24"]
    assert kept == ([] if target in _RENDERS_NO_STATIC_ROUTE else ["10.1.0.9"]), target
    assert _dhcp_row("ip", 2) in job.dropped_tier3_sections, target
    assert _dhcp_row("ipv6", 1) in job.dropped_tier3_sections, target


class TestARouteFromDhcpIsLeftOutAndSaid:
    """``ip route <prefix> <mask> [<interface>] dhcp``: the next hop is
    the one a DHCP server hands out (Cisco's command reference: the
    keyword "enables a Dynamic Host Configuration Protocol (DHCP)
    server to assign a static route to a default gateway (option 3)",
    and its example writes it after an interface).  The canonical
    route cannot say that.  Up to 0.8.2 the keyword was kept where the
    route's interface goes, and onto other platforms the route went
    out an interface called ``dhcp`` in a job that said ``completed``;
    after an interface it was read past, and the route went out that
    port with no next hop.  Such a route is left out now, and a row
    says how many."""

    @pytest.mark.parametrize(
        ("line", "family"),
        [
            ("ip route 203.0.113.0 255.255.255.0 dhcp", "ip"),
            ("ip route 203.0.113.0  255.255.255.0   DHCP", "ip"),
            ("ip route 203.0.113.0 255.255.255.0 dhcp 200", "ip"),
            ("ip route 203.0.113.0 255.255.255.0 DHCP 200", "ip"),
            ("ip route vrf red 203.0.113.0 255.255.255.0 dhcp", "ip"),
            ("ipv6 route 2001:db8:dc::/48 dhcp", "ipv6"),
            ("ipv6 route 2001:db8:dc::/48 Dhcp 5", "ipv6"),
            # After an interface, as Cisco's own example writes it.
            ("ip route 203.0.113.0 255.255.255.0 ethernet1 dhcp", "ip"),
            ("ip route 203.0.113.0 255.255.255.0 GigabitEthernet1/0/1 dhcp", "ip"),
            ("ip route 203.0.113.0 255.255.255.0 GigabitEthernet 1/0/1 dhcp 10", "ip"),
        ],
    )
    def test_the_route_is_left_out_and_said(self, line: str, family: str) -> None:
        tree = get_codec("cisco_iosxe_cli").parse("hostname r1\n!\n" + line + "\n!\nend\n")
        assert tree.static_routes == []
        assert tree.dropped_tier3_sections == [_dhcp_row(family, 1)]

    def test_a_route_the_router_does_not_install_is_a_statement_left_out(self) -> None:
        """At distance 255 the route is not in force at all, which is
        what its row says."""
        tree = get_codec("cisco_iosxe_cli").parse(
            "hostname r1\n!\nip route 203.0.113.0 255.255.255.0 dhcp 255\n!\nend\n",
        )
        assert tree.static_routes == []
        (row,) = tree.dropped_tier3_sections
        assert is_left_out_row(row) and "dhcp" not in row

    def test_a_route_named_dhcp_is_a_route(self) -> None:
        assert _route_words("ip route 192.0.2.0 255.255.255.0 10.1.0.9 name dhcp") == (
            "", "10.1.0.9", 0, "dhcp",
        )

    def test_one_row_a_family(self) -> None:
        tree = get_codec("cisco_iosxe_cli").parse(_XE_DHCP)
        assert tree.dropped_tier3_sections == [_dhcp_row("ip", 2), _dhcp_row("ipv6", 1)]
        assert [(r.destination, r.gateway) for r in tree.static_routes] == [("192.0.2.0/24", "10.1.0.9")]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_target_writes_it(self, target: str) -> None:
        _check_no_route_from_dhcp(target, _job("cisco_iosxe_cli", _XE_DHCP, target))

    def test_the_capture_that_has_twenty(self) -> None:
        text = _capture(_DHCP_ROUTES)
        assert len(_dhcp_route_lines(text)) == 20
        tree = get_codec("cisco_iosxe_cli").parse(text)
        assert not [r for r in tree.static_routes if "dhcp" in (r.interface.lower(), r.gateway.lower())]
        assert _dhcp_row("ip", 20) in tree.dropped_tier3_sections
        for target in PUBLIC:
            back = get_codec(target).parse(_job("cisco_iosxe_cli", text, target).rendered)
            assert not [
                r for r in back.static_routes if "dhcp" in (r.interface.lower(), r.gateway.lower())
            ], target
        assert _dhcp_route_lines(_job("cisco_iosxe_cli", text, "cisco_iosxe_cli").rendered) == []

    @pytest.mark.parametrize("target", ["arista_eos", "mikrotik_routeros", "cisco_iosxe_cli"])
    def test_the_check_fails_when_the_keyword_is_a_name(
        self, target: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The reading of 0.8.1 put back: the keyword where an interface
        goes, and read past after one."""
        read = ios_parse._route_after_destination

        def as_it_was(words, is_address, own):
            gateway, iface, metric, name, away, dhcp = read(words, is_address, own)
            if dhcp and not iface and words[0].lower() == "dhcp":
                iface = words[0]
            return gateway, iface, metric, name, away, False

        monkeypatch.setattr(ios_parse, "_route_after_destination", as_it_was)
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec(target), _XE_DHCP, port_rename_map={},
        )
        with pytest.raises(AssertionError):
            _check_no_route_from_dhcp(target, job)

    def test_the_check_fails_when_nothing_says_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Left out with no row."""
        monkeypatch.setattr(ios_parse, "_from_dhcp_rows", lambda counts: [])
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), _XE_DHCP, port_rename_map={},
        )
        with pytest.raises(AssertionError):
            _check_no_route_from_dhcp("arista_eos", job)


# ---------------------------------------------------------------------------
# 4. OPNsense: a DHCP pool is on the device of its zone
# ---------------------------------------------------------------------------

_OPN = """<?xml version="1.0"?>
<opnsense>
  <system><hostname>fw1</hostname><domain>example.net</domain></system>
  <interfaces>
    <wan><if>em1</if><enable/><ipaddr>192.0.2.2</ipaddr><subnet>30</subnet></wan>
    <lan><if>em2</if><enable/><ipaddr>192.168.50.1</ipaddr><subnet>24</subnet></lan>
    <opt1><if>em3</if><enable/><ipaddr>192.168.60.1</ipaddr><subnet>24</subnet></opt1>
  </interfaces>
  <dhcpd>
    <lan><enable/><range><from>192.168.50.100</from><to>192.168.50.200</to></range></lan>
    <opt1><enable/><range><from>192.168.60.100</from><to>192.168.60.200</to></range></opt1>
  </dhcpd>
</opnsense>
"""

#: The same, with a pool keyed by a zone that <interfaces> does not have.
_OPN_ORPHAN = _OPN.replace(
    "  </dhcpd>",
    "    <opt9><enable/><range><from>10.99.0.10</from><to>10.99.0.20</to></range></opt9>\n  </dhcpd>",
)

#: And with the LAN zone assigned to no device, so that the zone is
#: named by its own tag: an interface called ``lan``.
_OPN_ORPHAN_BESIDE_LAN = _OPN_ORPHAN.replace("<lan><if>em2</if>", "<lan>")

_ORPHAN_ROW = "<dhcpd><opt9>: no <opt9> in <interfaces>, so its DHCP pool has no interface"

#: The targets whose output, read back, says which interface a pool is on.
#: The IOS-XE CLI parser puts a pool on the interface whose subnet is its
#: network, which an OPNsense pool has: the subnet of its zone's address.
#: RouterOS writes the ``/ip dhcp-server`` that runs on the pool's
#: interface, and its parser reads the pool from that server.
_SAYS_A_POOLS_INTERFACE = {
    "arista_eos", "cisco_iosxe_cli", "fortigate_cli", "juniper_junos",
    "mikrotik_routeros", "opnsense",
}

_OPN_CAPTURES = {
    "real/opnsense/opnsense_acl_test_config.xml": "mismatch0",
    "real/opnsense/opnsense_docs_carp_ha_master.xml": "em0",
    "real/opnsense/opnsense_docs_carp_ha_backup.xml": "em0",
    "synthetic/opnsense/kitchen_sink.xml": "em1",
}


def _zones(xml: str, section: str) -> list[str]:
    """The tags of the children of <interfaces> or <dhcpd>, as text has them."""
    element = ET.fromstring(xml).find(section)
    return [] if element is None else [child.tag for child in element]


def _pools(tree) -> list[tuple[str, str]]:
    return [(pool.interface, pool.start_ip) for pool in tree.dhcp_servers]


class TestAPoolIsOnTheDeviceOfItsZone:
    def test_the_field_holds_the_device(self) -> None:
        tree = get_codec("opnsense").parse(_OPN)
        assert _pools(tree) == [("em2", "192.168.50.100"), ("em3", "192.168.60.100")]
        assert tree.dropped_tier3_sections == []

    def test_a_pool_with_no_device_is_left_out(self) -> None:
        """It has no interface to be on.  The row says which zone, and
        it is then true of the row that the pool is in no output."""
        tree = get_codec("opnsense").parse(_OPN_ORPHAN)
        assert _pools(tree) == [("em2", "192.168.50.100"), ("em3", "192.168.60.100")]
        assert tree.dropped_tier3_sections == [_ORPHAN_ROW]
        for target in PUBLIC:
            job = _job("opnsense", _OPN_ORPHAN, target)
            assert _ORPHAN_ROW in job.dropped_tier3_sections, target
            assert "10.99.0." not in job.rendered, target
            assert _lines_with(job.rendered, "opt9") == [], target
        # OPNsense onto itself writes each zone under its source's key
        # (``codecs/opnsense/test_a_zone_keeps_its_key.py``).
        own = _job("opnsense", _OPN_ORPHAN, "opnsense").rendered
        assert _zones(own, "dhcpd") == ["lan", "opt1"]
        assert set(_zones(own, "dhcpd")) <= set(_zones(own, "interfaces"))

    def test_it_is_not_a_second_lan(self) -> None:
        """This codec's renderer writes a pool with no interface under
        ``<lan>``.  Kept in the tree, the pool of the zone that has no
        device was a second ``<dhcpd><lan>`` beside the real one."""
        tree = get_codec("opnsense").parse(_OPN_ORPHAN_BESIDE_LAN)
        assert _pools(tree) == [("lan", "192.168.50.100"), ("em3", "192.168.60.100")]
        own = _job("opnsense", _OPN_ORPHAN_BESIDE_LAN, "opnsense").rendered
        assert _zones(own, "dhcpd") == ["lan", "opt1"]
        assert set(_zones(own, "dhcpd")) <= set(_zones(own, "interfaces"))
        assert _pools(get_codec("opnsense").parse(own)) == [
            ("lan", "192.168.50.100"), ("em3", "192.168.60.100"),
        ]

    def test_a_zone_named_by_its_own_tag(self) -> None:
        """A zone with no <if> is named by its tag, as an interface
        and as a pool's interface alike: it is in <interfaces>, so its
        pool is no orphan."""
        text = _OPN.replace("<lan><if>em2</if>", "<lan>")
        tree = get_codec("opnsense").parse(text)
        assert _holder(tree, "192.168.50.1") == ["lan"]
        assert _pools(tree) == [("lan", "192.168.50.100"), ("em3", "192.168.60.100")]
        assert tree.dropped_tier3_sections == []

    def test_the_pool_follows_its_port(self) -> None:
        """Read back: where an output says which interface the LAN
        pool is on, it is the interface that holds the LAN address.
        No line of another vendor's output has the zone's name; an
        OPNsense output writes the zone under it, as its source does."""
        says = set()
        for target in PUBLIC:
            job = _job("opnsense", _OPN, target)
            if target != "opnsense":
                assert _lines_with(job.rendered, "lan") == [], target
            back = get_codec(target).parse(job.rendered)
            pools = {pool.start_ip: pool.interface for pool in back.dhcp_servers}
            for start, address in (("192.168.50.100", "192.168.50.1"), ("192.168.60.100", "192.168.60.1")):
                if pools.get(start):
                    says.add(target)
                    assert [pools[start]] == _holder(back, address), (target, start)
        assert says == _SAYS_A_POOLS_INTERFACE

    def test_its_own_output_agrees_with_itself(self) -> None:
        """OPNsense onto OPNsense: every zone <dhcpd> is keyed by is a
        zone of the same output's <interfaces>, under its source's key."""
        rendered = _job("opnsense", _OPN, "opnsense").rendered
        assert _zones(rendered, "dhcpd") == ["lan", "opt1"]
        assert _zones(rendered, "interfaces") == ["wan", "lan", "opt1"]
        assert set(_zones(rendered, "dhcpd")) <= set(_zones(rendered, "interfaces"))

    @pytest.mark.parametrize("rel", sorted(_OPN_CAPTURES))
    def test_the_captures_that_have_a_pool(self, rel: str) -> None:
        text = _capture(rel)
        device = _OPN_CAPTURES[rel]
        assert "lan" in _zones(text, "dhcpd")
        assert ET.fromstring(text).findtext("interfaces/lan/if") == device
        tree = get_codec("opnsense").parse(text)
        assert [pool.interface for pool in tree.dhcp_servers] == [device]
        # A pool is found by the last address of its range: the IOS-XE
        # CLI parser reads a range as the server hands it out, without
        # the device's own address, which on the two CARP captures is
        # the first address of the range or inside it.
        end = tree.dhcp_servers[0].end_ip
        for target in PUBLIC:
            job = _job("opnsense", text, target)
            assert not [w for w in job.warnings if "'lan'" in w], target
            back = get_codec(target).parse(job.rendered)
            on = [pool.interface for pool in back.dhcp_servers if pool.end_ip == end and pool.interface]
            if target in _SAYS_A_POOLS_INTERFACE:
                # The pool is on the port its zone's device became, or
                # on the device's own name where the job left that.
                assert on == [job.port_renames.get(device, device)], (target, on)
            assert "lan" not in on, target
        own = _job("opnsense", text, "opnsense").rendered
        assert set(_zones(own, "dhcpd")) <= set(_zones(own, "interfaces"))

    def test_junos_binds_the_server_to_a_port(self) -> None:
        """The line that was wrong in two ``completed`` jobs."""
        for rel in ("real/opnsense/opnsense_docs_carp_ha_master.xml", "real/opnsense/opnsense_docs_carp_ha_backup.xml"):
            job = _job("opnsense", _capture(rel), "juniper_junos")
            bound = re.findall(r"(?m)^set system services dhcp-local-server group \S+ interface (\S+)$", job.rendered)
            # The binding names unit 0 of the port (a logical interface).
            assert job.port_renames["em0"] == "ge-0/0/0", rel
            assert bound == ["ge-0/0/0.0"], rel

    def test_its_own_output_reads_back_right(self) -> None:
        """Each pool on the device of its zone, in the config's own
        output as in the config: the device, written out."""
        assert _pools(_own_output_read_back("opnsense", _OPN)) == [
            ("em2", "192.168.50.100"), ("em3", "192.168.60.100"),
        ]
        assert _pools(_own_output_read_back("opnsense", _OPN_ORPHAN)) == [
            ("em2", "192.168.50.100"), ("em3", "192.168.60.100"),
        ]
        for rel, device in _OPN_CAPTURES.items():
            back = _own_output_read_back("opnsense", _capture(rel))
            assert [pool.interface for pool in back.dhcp_servers] == [device], rel


# ---------------------------------------------------------------------------
# 5. Junos: an interface is a name some line configures
# ---------------------------------------------------------------------------

_JUNOS = """set system host-name j1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces ge-0/0/3 unit 7 vlan-id 7
set interfaces ge-0/0/3 unit 7 family inet address 10.7.0.1/24
set interfaces irb unit 100 family inet address 10.1.100.1/24
set interfaces irb unit 100 description users
set interfaces st0 unit 1 family inet address 10.9.9.1/30
set interfaces vlan unit 5 family inet address 10.5.5.1/24
set routing-instances T instance-type vrf
set routing-instances T interface irb.100
"""

#: The interfaces that text states: each unit a line is under, and the
#: one port that is hardware.  No ``irb``, ``st0`` or ``vlan``: every
#: line that names one of them is under a unit above 0.
_JUNOS_NAMES = ["ge-0/0/1", "ge-0/0/3", "ge-0/0/3.7", "irb.100", "st0.1", "vlan.5"]

#: A description on the IRB device itself, and a unit beside it.
_JUNOS_DESCRIBED = """set system host-name j1
set interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24
set interfaces irb description all-the-svis
set interfaces irb unit 100 family inet address 10.1.100.1/24
set routing-instances T instance-type vrf
set routing-instances T interface irb.100
"""

#: An MTU on the device and an address on its unit 0, beside a unit
#: that is folded onto its VLAN.
_JUNOS_UNIT_ZERO = """set system host-name j1
set interfaces irb mtu 9100
set interfaces irb unit 0 family inet address 10.8.0.1/24
set interfaces irb unit 100 family inet address 10.1.100.1/24
set vlans V100 vlan-id 100
set vlans V100 l3-interface irb.100
"""

#: The usual route-based VPN: an unnumbered tunnel on unit 0, and a
#: route out of it.  No handler reads ``family inet`` with no address.
_JUNOS_TUNNEL = """set system host-name srx1
set interfaces ge-0/0/0 unit 0 family inet address 192.0.2.2/30
set interfaces st0 unit 0 family inet
set routing-options static route 10.50.0.0/16 next-hop st0.0
"""

_JUNOS_HEAD = "set system host-name j1\nset interfaces ge-0/0/1 unit 0 family inet address 10.1.0.1/24\n"

#: Lines that configure a device or its unit 0 and that no handler
#: reads, each with the bare name it makes.
_STATED_AND_NOT_READ = [
    ("set interfaces st0 unit 0 family inet", "st0"),
    ("set interfaces st0", "st0"),
    ("set interfaces st0 unit 0", "st0"),
    ("set interfaces irb gratuitous-arp-reply", "irb"),
    ("set interfaces lo0 unit 0 family iso", "lo0"),
    ("set interfaces vlan unit 0 family inet", "vlan"),
    ("set interfaces gr-0/0/0 unit 0 tunnel source 192.0.2.2", "gr-0/0/0"),
    ("set interfaces reth0 redundant-ether-options redundancy-group 1", "reth0"),
]

#: Lines under a unit above 0, each with the one interface it makes:
#: the unit, and no record for the device it hangs off.
_ONLY_A_UNIT = [
    ("set interfaces irb unit 100 family inet address 10.1.100.1/24", "irb.100"),
    ("set interfaces st0 unit 1 family inet", "st0.1"),
    ("set interfaces st0 unit 1", "st0.1"),
    ("set interfaces lo0 unit 1 family inet address 10.255.1.1/32", "lo0.1"),
    ("set interfaces vlan unit 5 family inet address 10.5.5.1/24", "vlan.5"),
    ("set interfaces gr-0/0/0 unit 1 family inet address 10.6.0.1/30", "gr-0/0/0.1"),
    ("set interfaces reth0 unit 9 family inet address 10.9.0.1/24", "reth0.9"),
    # Ports, and not yet read as ports by the classifier: until they
    # are, each is a name like any other, and has no record of its own
    # with nothing but a unit above 0.
    ("set interfaces xe-0/0/6:2 unit 10 family inet address 10.6.0.1/24", "xe-0/0/6:2.10"),
    ("set interfaces so-0/0/0 unit 5 family inet address 10.5.0.1/30", "so-0/0/0.5"),
]

#: Names the classifier reads as hardware or as a bundle, each with
#: only a tagged unit: such a name keeps its record whatever the
#: config says of it, and its unit rides on it.
_PORTS_WITH_ONLY_UNITS = [
    ("set interfaces ge-0/0/3 unit 7 vlan-id 7", ["ge-0/0/3", "ge-0/0/3.7"]),
    ("set interfaces xe-1/0/2 unit 30 vlan-id 30", ["xe-1/0/2", "xe-1/0/2.30"]),
    ("set interfaces fxp0 unit 4 family inet address 10.4.0.1/24", ["fxp0", "fxp0.4"]),
    ("set interfaces em1 unit 2 family inet address 10.4.1.1/24", ["em1", "em1.2"]),
    ("set interfaces ae3 unit 9 vlan-id 9", ["ae3", "ae3.9"]),
]

_CARRIERS = ("irb", "st0", "vlan")

#: Targets that write no description for an interface they have no
#: stanza for.
_WRITES_NO_DESCRIPTION = {"mikrotik_routeros"}

_JUNOS_EMPTY = {
    "real/junos/batfish_evpntype5_router1_junos2541.set": "irb",
    "real/junos/ksator_labmgmt_qfx10k2_junos173.set": "irb",
    "synthetic/juniper_junos/kitchen_sink.set": "irb",
    "real/junos/jnprautomate_mnha_vsrx_a_junos.set": "st0",
}
_JUNOS_DESCRIBED_CAPTURE = "real/junos/saidvandeklundert_snmpv3_junos172.set"


def _junos_names(text: str) -> list[str]:
    return [iface.name for iface in get_codec("juniper_junos").parse(text).interfaces]


def _stanzas_of(text: str, name: str, target: str) -> list[str]:
    """The lines of an output that open a stanza for the bare *name*.

    On Junos a unit's line has the word in it (``set interfaces irb
    unit 100 ...``); the stanza of the device itself is a line that
    says something of ``irb`` and not of a unit of it.
    """
    if target == "juniper_junos":
        return [
            line for line in text.splitlines()
            if re.match(rf"set interfaces {name}(?:\s+(?!unit\s+[1-9])\S.*)?$", line.strip())
        ]
    return _lines_with(text, name)


class TestAnInterfaceIsANameSomeLineConfigures:
    def test_a_unit_line_makes_the_unit_alone(self) -> None:
        assert _junos_names(_JUNOS) == _JUNOS_NAMES

    @pytest.mark.parametrize(("line", "unit"), _ONLY_A_UNIT)
    def test_each_such_line(self, line: str, unit: str) -> None:
        """Whatever the device is called, and whatever follows the
        unit's number: nothing at all, or a statement no handler
        reads."""
        assert _junos_names(_JUNOS_HEAD + line + "\n") == ["ge-0/0/1", unit]

    @pytest.mark.parametrize(("line", "name"), _STATED_AND_NOT_READ)
    def test_a_device_or_unit_zero_line_makes_it(self, line: str, name: str) -> None:
        """What decides is what the line says, not whether a handler
        read it: each of these leaves the record empty, and each
        configures the device."""
        tree = get_codec("juniper_junos").parse(_JUNOS_HEAD + line + "\n")
        assert [iface.name for iface in tree.interfaces] == ["ge-0/0/1", name]
        (made,) = [iface for iface in tree.interfaces if iface.name == name]
        assert not made.ipv4_addresses and not made.description and made.mtu is None

    @pytest.mark.parametrize(("line", "names"), _PORTS_WITH_ONLY_UNITS)
    def test_a_port_with_only_units_stays(self, line: str, names: list[str]) -> None:
        tree = get_codec("juniper_junos").parse("set system host-name j1\n" + line + "\n")
        assert [iface.name for iface in tree.interfaces] == names
        assert not tree.interfaces[0].ipv4_addresses and not tree.interfaces[0].description

    def test_the_kinds_with_a_record_unstated(self) -> None:
        """The classifier's kinds for hardware and for a LAG, all of
        them: two of the five are kinds no Junos name is given yet."""
        assert sorted(junos_parse._HAS_A_RECORD_UNSTATED) == [
            "breakout", "hw_aggregate", "lag", "mgmt", "physical",
        ]

    def test_a_range_member_is_configured(self) -> None:
        text = (
            "set system host-name j1\n"
            "set interfaces interface-range TUNNELS member lo0\n"
            "set interfaces interface-range TUNNELS member ge-0/0/5\n"
        )
        assert _junos_names(text) == ["ge-0/0/5", "lo0"]

    def test_a_deactivated_line_states_nothing(self) -> None:
        """A line the device does not run is left out before it is
        read, here as everywhere."""
        text = _JUNOS_HEAD + "set interfaces st0 unit 0 family inet\nset interfaces st0 unit 1 family inet\n"
        assert _junos_names(text) == ["ge-0/0/1", "st0", "st0.1"]
        assert _junos_names(text + "deactivate interfaces st0 unit 0\n") == ["ge-0/0/1", "st0.1"]
        assert _junos_names(text + "deactivate interfaces st0\n") == ["ge-0/0/1"]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_the_tunnel_of_a_route_is_there(self, target: str) -> None:
        """An unnumbered ``st0.0`` is an interface of the tree, and a
        job says what became of it: no target has a name for it, so
        it is left as the source has it and listed -- never gone in
        silence, with the route to it still in the output."""
        tree = get_codec("juniper_junos").parse(_JUNOS_TUNNEL)
        assert [(iface.name, iface.tunnel_type) for iface in tree.interfaces] == [
            ("ge-0/0/0", ""), ("st0", "ipsec"),
        ]
        assert [(route.destination, route.gateway) for route in tree.static_routes] == [
            ("10.50.0.0/16", "st0.0"),
        ]
        job = _job("juniper_junos", _JUNOS_TUNNEL, target)
        if target == "juniper_junos":
            # This codec's own renderer writes no line for an empty
            # ``st0`` that stands alone (it writes a bare ``set
            # interfaces st0`` where the config has a unit of it too
            # or a routing instance names it), so its output has the
            # route and not the tunnel.  Older than this rule; pinned
            # as it is, to fail when the renderer comes to write the
            # unit.
            assert "set routing-options static route 10.50.0.0/16 next-hop st0.0" in job.rendered.splitlines()
            assert _stanzas_of(job.rendered, "st0", target) == []
        else:
            assert job.untranslated_ports == ["st0"]
            assert job.status.value == "partial"

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_has_a_stanza_for_it(self, target: str) -> None:
        job = _job("juniper_junos", _JUNOS, target)
        back = get_codec(target).parse(job.rendered)
        names = [iface.name for iface in back.interfaces]
        for carrier in _CARRIERS:
            assert carrier not in names, (target, carrier)
            assert carrier not in _listed(job), (target, carrier)
            # As text too -- but `vlan` is a word of other platforms'
            # own grammar (`interface vlan 5`, `set type vlan`), so
            # for that one the text is read on Junos alone.
            if carrier != "vlan" or target == "juniper_junos":
                assert _stanzas_of(job.rendered, carrier, target) == [], (target, carrier)
        # The units are still there, by their addresses, or listed as dropped.
        for unit, address in (("irb.100", "10.1.100.1"), ("st0.1", "10.9.9.1")):
            assert _holder(back, address) or unit in job.unresolved_ports or any(
                address in [a.ip for a in vlan.ipv4_addresses] for vlan in back.vlans
            ), (target, unit)

    @pytest.mark.parametrize("target", PUBLIC)
    def test_one_that_has_a_description_keeps_it(self, target: str) -> None:
        tree = get_codec("juniper_junos").parse(_JUNOS_DESCRIBED)
        assert [(i.name, i.description) for i in tree.interfaces if i.name == "irb"] == [
            ("irb", "all-the-svis"),
        ]
        job = _job("juniper_junos", _JUNOS_DESCRIBED, target)
        assert ("all-the-svis" in job.rendered) is (target not in _WRITES_NO_DESCRIPTION)
        if target != "juniper_junos":
            # No target has a name for it: it is left, and listed.
            assert job.untranslated_ports == ["irb"]

    def test_an_mtu_and_unit_zero_make_one(self) -> None:
        """Beside a unit that is folded onto its VLAN, too: what the
        device itself states is not a unit's to fold."""
        tree = get_codec("juniper_junos").parse(_JUNOS_UNIT_ZERO)
        (irb,) = [iface for iface in tree.interfaces if iface.name == "irb"]
        assert irb.mtu == 9086  # the media MTU less its Ethernet header
        assert [(a.ip, a.prefix_length) for a in irb.ipv4_addresses] == [("10.8.0.1", 24)]
        assert [(v.id, [a.ip for a in v.ipv4_addresses]) for v in tree.vlans] == [(100, ["10.1.100.1"])]
        own = _job("juniper_junos", _JUNOS_UNIT_ZERO, "juniper_junos").rendered.splitlines()
        assert "set interfaces irb mtu 9100" in own
        assert "set interfaces irb unit 0 family inet address 10.8.0.1/24" in own

    @pytest.mark.parametrize("rel", sorted(_JUNOS_EMPTY))
    def test_the_captures_with_units_only(self, rel: str) -> None:
        text = _capture(rel)
        carrier = _JUNOS_EMPTY[rel]
        assert re.search(rf"(?m)^set interfaces {carrier} unit [1-9]", text)
        assert not re.search(rf"(?m)^set interfaces {carrier} (?!unit [1-9])", text)
        tree = get_codec("juniper_junos").parse(text)
        names = [iface.name for iface in tree.interfaces]
        assert carrier not in names
        assert [name for name in names if name.startswith(carrier + ".")]
        for target in PUBLIC:
            job = _job("juniper_junos", text, target)
            assert carrier not in _listed(job), target
            assert carrier not in [iface.name for iface in get_codec(target).parse(job.rendered).interfaces], target
        # Junos onto Junos gains no line for the device that the source did not have.
        own = _job("juniper_junos", text, "juniper_junos").rendered
        assert _stanzas_of(own, carrier, "juniper_junos") == []

    def test_the_capture_that_describes_it(self) -> None:
        text = _capture(_JUNOS_DESCRIBED_CAPTURE)
        assert '\nset interfaces irb description "mgmt"\n' in text.replace("\r\n", "\n")
        tree = get_codec("juniper_junos").parse(text)
        assert [(i.name, i.description) for i in tree.interfaces if i.name == "irb"] == [("irb", "mgmt")]
        for target in PUBLIC:
            job = _job("juniper_junos", text, target)
            assert ("irb" in job.untranslated_ports) is (target != "juniper_junos"), target

    def test_its_own_output_reads_back_right(self) -> None:
        """The interfaces each text states, written out, in the
        config's own output as in the config."""
        assert [iface.name for iface in _own_output_read_back("juniper_junos", _JUNOS).interfaces] == _JUNOS_NAMES
        described = _own_output_read_back("juniper_junos", _JUNOS_DESCRIBED)
        assert [(iface.name, iface.description) for iface in described.interfaces] == [
            ("ge-0/0/1", ""), ("irb", "all-the-svis"), ("irb.100", ""),
        ]
        unit_zero = _own_output_read_back("juniper_junos", _JUNOS_UNIT_ZERO)
        assert [(iface.name, iface.mtu) for iface in unit_zero.interfaces] == [("irb", 9086)]
        assert [(a.ip, a.prefix_length) for a in unit_zero.interfaces[0].ipv4_addresses] == [("10.8.0.1", 24)]
        assert [(v.id, [a.ip for a in v.ipv4_addresses]) for v in unit_zero.vlans] == [(100, ["10.1.100.1"])]


# ---------------------------------------------------------------------------
# 6. IOS XR static routes: a spaced interface, and a next hop in another VRF
# ---------------------------------------------------------------------------


def _xr_static(leaf: str, vrf: str = "") -> str:
    """A config whose ``router static`` holds *leaf*, in *vrf*'s block
    or the default one, under the address family of its prefix."""
    family = "ipv6" if ":" in leaf.split()[0] else "ipv4"
    if vrf:
        body = f" vrf {vrf}\n  address-family {family} unicast\n   {leaf}\n  !\n !\n"
    else:
        body = f" address-family {family} unicast\n  {leaf}\n !\n"
    return "hostname xr1\nrouter static\n" + body + "!\nend\n"


def _xr_route(leaf: str, vrf: str = ""):
    """(interface, gateway, distance) of each route an IOS XR leaf is
    read as, and the rows of the parse."""
    tree = get_codec("cisco_iosxr").parse(_xr_static(leaf, vrf))
    return [(r.interface, r.gateway, r.metric) for r in tree.static_routes], tree.dropped_tier3_sections


def _elsewhere(count: int) -> str:
    """The row that counts the routes whose next hop is in another VRF."""
    return (
        f"router static: {count} route(s) whose next hop is in another VRF "
        "(<prefix> vrf <name> <next hop>): the tree has no form for a next "
        "hop outside the route's own VRF; not translated; the job is partial for this"
    )


_XR_SPACED = """hostname xr1
interface Bundle-Ether10
 ipv4 address 198.51.100.1 255.255.255.0
!
interface GigabitEthernet0/0/0/1
 ipv4 address 192.0.2.1 255.255.255.0
!
router static
 address-family ipv4 unicast
  10.5.0.0/16 Bundle-Ether 10 198.51.100.10
  10.6.0.0/16 GigabitEthernet 0/0/0/1 192.0.2.254 30
 !
!
end
"""


class TestAnIosXrRouteOutASpacedInterface:
    """The type and number of an interface written apart in the place
    of a route's next hop are one name, as they are in a header."""

    @pytest.mark.parametrize(
        ("leaf", "read"),
        [
            ("10.5.0.0/16 Bundle-Ether 10 198.51.100.10", ("Bundle-Ether10", "198.51.100.10", 0)),
            ("10.5.0.0/16 Bundle-Ether 10 198.51.100.10 20", ("Bundle-Ether10", "198.51.100.10", 20)),
            ("10.5.0.0/16 GigabitEthernet 0/0/0/1", ("GigabitEthernet0/0/0/1", "", 0)),
            ("10.5.0.0/16 Null 0 200", ("Null0", "", 200)),
            ("10.5.0.0/16 tunnel-ip 5 7", ("tunnel-ip5", "", 7)),
            ("2001:db8::/32 Bundle-Ether 10 2001:db8::1 30", ("Bundle-Ether10", "2001:db8::1", 30)),
            # Written together, as the router prints them: as they were.
            ("10.5.0.0/16 Bundle-Ether10 198.51.100.10 20", ("Bundle-Ether10", "198.51.100.10", 20)),
            ("10.5.0.0/16 Null0 10", ("Null0", "", 10)),
            ("10.5.0.0/16 198.51.100.10 20", ("", "198.51.100.10", 20)),
            # Only the word in the place of the next hop is joined.
            ("10.5.0.0/16 198.51.100.10 20 tag 7", ("", "198.51.100.10", 20)),
        ],
    )
    def test_how_the_leaf_is_read(self, leaf: str, read: tuple) -> None:
        assert _xr_route(leaf) == ([read], [])

    @pytest.mark.parametrize("leaf", [
        "10.5.0.0/16 Bundle-Ether 198.51.100.10 20", "2001:db8::/32 Bundle-Ether 2001:db8::1",
    ])
    def test_a_type_with_no_number_is_no_interface(self, leaf: str) -> None:
        """An address is no number, so nothing is joined, and a type
        alone names no interface: up to 0.9.0 the output had a route out
        of one called ``Bundle-Ether``.  The line is counted, and the
        job is held."""
        routes, rows = _xr_route(leaf)
        assert routes == []
        [row] = rows
        assert ": 1 route(s) in the global table whose line is not read" in row
        assert row.endswith("; the job is partial for this")

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_names_the_type_alone(self, target: str) -> None:
        """Read a word at a time, ``Bundle-Ether`` was the route's
        interface and 10 its distance, in a job from IOS XR to IOS XR
        that said nothing."""
        job = _job("cisco_iosxr", _XR_SPACED, target)
        for word in ("Bundle-Ether", "GigabitEthernet"):
            assert _lines_with(job.rendered, word) == [], (target, word)
            assert word not in _listed(job), (target, word)

    def test_its_own_output_reads_back_right(self) -> None:
        back = _own_output_read_back("cisco_iosxr", _XR_SPACED)
        assert sorted((r.destination, r.interface, r.gateway, r.metric) for r in back.static_routes) == [
            ("10.5.0.0/16", "Bundle-Ether10", "198.51.100.10", 0),
            ("10.6.0.0/16", "GigabitEthernet0/0/0/1", "192.0.2.254", 30),
        ]


_XR_ELSEWHERE = """hostname xr1
vrf RED
!
interface GigabitEthernet0/0/0/1
 ipv4 address 192.0.2.1 255.255.255.0
!
router static
 address-family ipv4 unicast
  203.0.113.0/24 vrf RED 192.0.2.77
  10.1.0.0/16 192.0.2.254
 !
 vrf RED
  address-family ipv4 unicast
   198.51.100.0/24 vrf default 192.0.2.88
  !
 !
!
end
"""


class TestAnIosXrNextHopInAnotherVrf:
    """``<prefix> vrf <name> <next hop>``: a next hop resolved in
    another VRF.  The tree has no form for it, so the route is left out
    and one row counts such routes; read a word at a time, it was a
    route out an interface called ``vrf``."""

    @pytest.mark.parametrize(
        ("leaf", "vrf"),
        [
            ("10.0.0.0/8 vrf RED 192.0.2.1", ""),
            ("10.0.0.0/8 vrf RED Bundle-Ether 10 192.0.2.1 5", ""),
            ("10.0.0.0/8 VRF RED 192.0.2.1", ""),
            ("10.3.0.0/16 vrf default 192.0.2.1", "RED"),
            ("10.3.0.0/16 vrf BLUE 192.0.2.1", "RED"),
            ("2001:db8::/32 vrf RED 2001:db8::1", ""),
        ],
    )
    def test_the_route_is_left_out_and_counted(self, leaf: str, vrf: str) -> None:
        assert _xr_route(leaf, vrf) == ([], [_elsewhere(1)])

    @pytest.mark.parametrize(
        ("leaf", "vrf", "read"),
        [
            ("10.4.0.0/16 vrf RED 192.0.2.4 5", "RED", ("", "192.0.2.4", 5)),
            ("10.4.0.0/16 vrf default 192.0.2.4", "", ("", "192.0.2.4", 0)),
            ("10.4.0.0/16 vrf default Bundle-Ether 10 192.0.2.4", "", ("Bundle-Ether10", "192.0.2.4", 0)),
        ],
    )
    def test_a_leaf_that_names_its_own_vrf_is_its_route(self, leaf: str, vrf: str, read: tuple) -> None:
        assert _xr_route(leaf, vrf) == ([read], [])

    def test_the_row_is_a_section(self) -> None:
        """The source runs such a route: the row is a section the
        operator writes by hand, not a statement left out."""
        assert not is_left_out_row(_elsewhere(1))

    def test_one_row_counts_them(self) -> None:
        tree = get_codec("cisco_iosxr").parse(_XR_ELSEWHERE)
        assert [route.destination for route in tree.static_routes] == ["10.1.0.0/16"]
        assert tree.dropped_tier3_sections == [_elsewhere(2)]
        assert [iface.name for iface in tree.interfaces] == ["GigabitEthernet0/0/0/1"]

    @pytest.mark.parametrize("target", PUBLIC)
    def test_no_output_has_the_route(self, target: str) -> None:
        job = _job("cisco_iosxr", _XR_ELSEWHERE, target)
        for gone in ("203.0.113.0", "198.51.100.0", "192.0.2.77", "192.0.2.88"):
            assert gone not in job.rendered, (target, gone)
        assert "vrf" not in [name.lower() for name in _listed(job)], target
        assert _elsewhere(2) in job.dropped_tier3_sections, target


# ---------------------------------------------------------------------------
# 7. AOS-CX and VyOS: a VTEP's address where its interface goes
# ---------------------------------------------------------------------------

_VTEP = "10.255.0.1"

#: A VTEP stated by its address, with the loopback that holds it.
_BY_ITS_ADDRESS = {
    "aruba_aoscx": f"""!Version ArubaOS-CX FL.10.13.1000
hostname leaf1
vlan 10
interface loopback 0
    ip address {_VTEP}/32
interface vxlan 1
    source ip {_VTEP}
    no shutdown
    vni 10010
        vlan 10
""",
    "vyos": f"""interfaces {{
    loopback lo {{
        address {_VTEP}/32
    }}
    vxlan vxlan0 {{
        source-address {_VTEP}
        vni 10010
    }}
}}
system {{
    host-name leaf2
}}
""",
}

#: A VTEP stated by its interface.
_BY_ITS_NAME = {
    "arista_eos": f"""hostname leaf3
!
vlan 10
!
interface Loopback1
   ip address {_VTEP}/32
!
interface Vxlan1
   vxlan source-interface Loopback1
   vxlan udp-port 4789
   vxlan vlan 10 vni 10010
!
end
""",
    "cisco_iosxe_cli": f"""hostname leaf5
vlan 10
vlan configuration 10
 member evpn-instance 1 vni 10010
interface Loopback1
 ip address {_VTEP} 255.255.255.255
interface nve1
 no ip address
 source-interface Loopback1
 host-reachability protocol bgp
 member vni 10010 ingress-replication
""",
    "cisco_nxos": f"""hostname leaf6
feature nv overlay
feature vn-segment-vlan-based
vlan 10
  vn-segment 10010
interface loopback1
  ip address {_VTEP}/32
interface nve1
  no shutdown
  host-reachability protocol bgp
  source-interface loopback1
  member vni 10010
""",
    "juniper_junos": f"""set system host-name leaf4
set interfaces lo0 unit 0 family inet address {_VTEP}/32
set vlans V10 vlan-id 10
set vlans V10 vxlan vni 10010
set switch-options vtep-source-interface lo0.0
""",
}

#: Where each target that names a VTEP's interface writes it, typed
#: from the grammar and not asked of the renderer.
_NAME_LINE = {
    "arista_eos": re.compile(r"^ +vxlan source-interface (\S+)$"),
    "cisco_iosxe_cli": re.compile(r"^ source-interface (\S+)$"),
    "cisco_nxos": re.compile(r"^  source-interface (\S+)$"),
    "juniper_junos": re.compile(r"^set switch-options vtep-source-interface (\S+)$"),
}

#: Where each target that states a VTEP's address writes it.
_ADDRESS_LINE = {
    "aruba_aoscx": re.compile(r"^    source ip (\S+)$"),
    "vyos": re.compile(r"^ +source-address (\S+)$"),
}

#: (source, target) cells whose output the target's parser reads no VNI
#: from, for a reason that is not the VTEP's: a VyOS VXLAN has no VLAN,
#: and Junos writes a VNI under its VLAN.  The text is still read.
_NO_VNI_READ_BACK = {("vyos", "juniper_junos")}


def _is_an_address(word: str) -> bool:
    try:
        ipaddress.ip_address(word)
    except ValueError:
        return False
    return True


def _stated(pattern: re.Pattern, text: str) -> list[str]:
    return [m.group(1) for line in text.splitlines() if (m := pattern.match(line))]


def _vtep_named(target: str, text: str, *, read_back: bool = True) -> list[str]:
    """What is wrong with how *text* names its VTEP's source on
    *target*: ``[]`` where the one source-interface line names the
    interface that holds :data:`_VTEP`, by the text and by the target's
    own parser."""
    wrong = []
    named = _stated(_NAME_LINE[target], text)
    if len(named) != 1:
        wrong.append(f"source-interface lines: {named}")
    back = get_codec(target).parse(text)
    holders = {name.casefold() for name in _holder(back, _VTEP)}
    for name in named:
        if _is_an_address(name):
            wrong.append(f"an address where a name goes: {name}")
        elif name.casefold().removesuffix(".0") not in holders:
            wrong.append(f"{name} does not hold {_VTEP}: {sorted(holders)}")
    if read_back:
        if not back.vxlan_vnis:
            wrong.append("no VNI read back")
        for record in back.vxlan_vnis:
            if _is_an_address(record.source_interface):
                wrong.append(f"read back an address as a name: {record.source_interface}")
            if record.source_address != _VTEP:
                wrong.append(f"read back the address {record.source_address!r}")
    return wrong


def _vtep_addressed(target: str, text: str) -> list[str]:
    """What is wrong with how *text* states its VTEP's address on
    *target*: ``[]`` where the one line states :data:`_VTEP`, by the
    text and by the target's own parser."""
    wrong = []
    stated = _stated(_ADDRESS_LINE[target], text)
    if stated != [_VTEP]:
        wrong.append(f"address lines: {stated}")
    back = get_codec(target).parse(text)
    if not back.vxlan_vnis:
        wrong.append("no VNI read back")
    for record in back.vxlan_vnis:
        if record.source_address != _VTEP:
            wrong.append(f"read back the address {record.source_address!r}")
        if _is_an_address(record.source_interface):
            wrong.append(f"read back an address as a name: {record.source_interface}")
    return wrong


def _as_the_old_parsers_read_it(**vxlan) -> CanonicalIntent:
    """The tree up to 0.8.2: the AOS-CX and VyOS parsers put the address
    in ``source_interface``, and the name parsers filled no address."""
    loopback = CanonicalInterface(
        name="Loopback1", interface_type="ianaift:softwareLoopback",
        ipv4_addresses=[CanonicalIPv4Address(ip=_VTEP, prefix_length=32)],
    )
    return CanonicalIntent(
        hostname="leaf", interfaces=[loopback], vlans=[CanonicalVlan(id=10, name="V10")],
        vxlan_vnis=[CanonicalVxlan(vlan_id=10, vni=10010, **vxlan)],
    )


class TestAVtepSendsFromItsAddress:
    """A VTEP's address and the interface that holds it are two fields.
    AOS-CX ``source ip`` and VyOS ``source-address`` state the address,
    and the interface is the one whose first address it is; EOS, NX-OS,
    IOS-XE and Junos name the interface, and the address is its first.
    Up to 0.8.2 the address was put where the interface goes, and EOS,
    NX-OS and IOS-XE wrote ``source-interface 10.255.0.1``."""

    @pytest.mark.parametrize("target", sorted(_NAME_LINE))
    @pytest.mark.parametrize("source", sorted(_BY_ITS_ADDRESS))
    def test_a_target_that_names_it_names_the_loopback(self, source: str, target: str) -> None:
        job = _job(source, _BY_ITS_ADDRESS[source], target)
        read_back = (source, target) not in _NO_VNI_READ_BACK
        assert _vtep_named(target, job.rendered, read_back=read_back) == [], (source, target)
        assert not [w for w in job.warnings if "VTEP" in w], (source, target)

    @pytest.mark.parametrize("target", sorted(_ADDRESS_LINE))
    @pytest.mark.parametrize("source", sorted({*_BY_ITS_ADDRESS, *_BY_ITS_NAME}))
    def test_a_target_that_states_an_address_states_it(self, source: str, target: str) -> None:
        """From its own config too: the round trip keeps the address."""
        text = {**_BY_ITS_ADDRESS, **_BY_ITS_NAME}[source]
        job = _job(source, text, target)
        assert _vtep_addressed(target, job.rendered) == [], (source, target)
        assert not [w for w in job.warnings if "VTEP" in w], (source, target)

    def test_the_cells_with_no_vni_read_back(self) -> None:
        measured = {
            (source, target)
            for source in _BY_ITS_ADDRESS for target in _NAME_LINE
            if not get_codec(target).parse(_job(source, _BY_ITS_ADDRESS[source], target).rendered).vxlan_vnis
        }
        assert measured == _NO_VNI_READ_BACK

    @pytest.mark.parametrize("target", PUBLIC)
    @pytest.mark.parametrize("source", sorted(_BY_ITS_ADDRESS))
    def test_no_output_has_an_address_where_a_name_goes(self, source: str, target: str) -> None:
        job = _job(source, _BY_ITS_ADDRESS[source], target)
        lines = [
            line.strip() for line in job.rendered.splitlines()
            if re.search(r"source-interface\s+\S", line)
            and _is_an_address(line.split("source-interface", 1)[1].split()[0])
        ]
        assert lines == [], (source, target)
        for record in get_codec(target).parse(job.rendered).vxlan_vnis:
            assert not _is_an_address(record.source_interface), (source, target)

    @pytest.mark.parametrize(
        "holders",
        [
            "",
            # Two interfaces hold it first: which one the VTEP is, is
            # not for the parser to choose.
            f"interface loopback 0\n    ip address {_VTEP}/32\n"
            f"interface loopback 1\n    ip address {_VTEP}/32\n",
        ],
        ids=["none", "two"],
    )
    @pytest.mark.parametrize("target", sorted(_NAME_LINE))
    def test_an_address_no_one_interface_holds_is_said(self, target: str, holders: str) -> None:
        text = (
            "!Version ArubaOS-CX FL.10.13.1000\nhostname leaf1\nvlan 10\n" + holders
            + f"interface vxlan 1\n    source ip {_VTEP}\n    no shutdown\n    vni 10010\n        vlan 10\n"
        )
        job = _job("aruba_aoscx", text, target)
        assert _stated(_NAME_LINE[target], job.rendered) == []
        said = [line for line in job.rendered.splitlines() if "review:" in line and _VTEP in line]
        assert len(said) == 1, (target, said)
        assert job.status == MigrationJobStatus.partial
        assert [w for w in job.warnings if w.startswith("Review:") and _VTEP in w], target

    @pytest.mark.parametrize("source", sorted(_BY_ITS_ADDRESS))
    def test_the_sanitiser_redacts_a_public_one(self, source: str) -> None:
        """Up to 0.8.2 it sat in ``source_interface``, which the
        sanitiser keeps as a port name."""
        public = "8.8.8.8"
        text = _BY_ITS_ADDRESS[source].replace(_VTEP, public)
        _, subs = sanitize_intent(get_codec(source).parse(text))
        assert [s.field for s in subs if s.category == "vtep-source"] == ["vxlan_vnis[0].source_address"]
        out = sanitize_text(text, source).sanitized_text
        assert public not in out
        (stated,) = _stated(_ADDRESS_LINE[source], out)
        # The VTEP keeps the address its loopback was given.
        assert _holder(get_codec(source).parse(out), stated), source


class TestTheVtepChecksSeeTheOldOutput:
    """Each check above, handed what the output was up to 0.8.2, fails."""

    @pytest.mark.parametrize("target", sorted(_NAME_LINE))
    def test_an_address_where_the_name_goes(self, target: str) -> None:
        old = get_codec(target).render(_as_the_old_parsers_read_it(source_interface=_VTEP))
        assert _stated(_NAME_LINE[target], old) == [_VTEP], target
        assert _vtep_named(target, old) != []

    @pytest.mark.parametrize("target", sorted(_NAME_LINE))
    def test_a_review_line_in_place_of_the_name(self, target: str) -> None:
        said = get_codec(target).render(_as_the_old_parsers_read_it(source_address=_VTEP))
        assert _vtep_named(target, said) != []

    @pytest.mark.parametrize("target", sorted(_ADDRESS_LINE))
    def test_a_name_with_no_address(self, target: str) -> None:
        old = get_codec(target).render(_as_the_old_parsers_read_it(source_interface="Loopback1"))
        assert _vtep_addressed(target, old) != []

    def test_an_address_line_found_where_none_is(self) -> None:
        assert _vtep_addressed("aruba_aoscx", "hostname leaf\ninterface vxlan 1\n    vni 10010\n") != []


#: Junos's ``vtep-source-interface`` takes a logical interface: Juniper's
#: reference says the interface "is usually the name of a logical
#: interface configured on the loopback interface", and every Juniper
#: EVPN-VXLAN example names ``lo0.0``.  Up to 0.8.2 the renderer wrote the
#: device (``lo0``), which the Junos parser reads back as the same record:
#: the tree keeps unit 0 in the device's record.
_JUNOS_UNIT = "lo0.0"


def _junos_names_the_unit(text: str, *, read_back: bool = True) -> list[str]:
    """What is wrong with how a Junos *text* names its VTEP's source:
    ``[]`` where the one ``vtep-source-interface`` line names unit 0 of
    the loopback that holds :data:`_VTEP`, by the text; and the Junos
    parser gives back that loopback's record."""
    wrong = []
    named = _stated(_NAME_LINE["juniper_junos"], text)
    if named != [_JUNOS_UNIT]:
        wrong.append(f"vtep-source-interface lines: {named}")
    back = get_codec("juniper_junos").parse(text)
    if "lo0" not in _holder(back, _VTEP):
        wrong.append(f"lo0 does not hold {_VTEP}: {_holder(back, _VTEP)}")
    if read_back:
        if not back.vxlan_vnis:
            wrong.append("no VNI read back")
        for record in back.vxlan_vnis:
            if (record.source_interface, record.source_address) != ("lo0", _VTEP):
                wrong.append(
                    f"read back {record.source_interface!r} {record.source_address!r}"
                )
    return wrong


class TestJunosNamesTheLoopbacksUnit:
    """From every grammar that states a VTEP, the Junos output names the
    unit of the loopback, not the device."""

    @pytest.mark.parametrize("source", sorted({*_BY_ITS_ADDRESS, *_BY_ITS_NAME}))
    def test_the_unit(self, source: str) -> None:
        text = {**_BY_ITS_ADDRESS, **_BY_ITS_NAME}[source]
        job = _job(source, text, "juniper_junos")
        read_back = (source, "juniper_junos") not in _NO_VNI_READ_BACK
        assert _junos_names_the_unit(job.rendered, read_back=read_back) == [], source
        assert not [w for w in job.warnings if "VTEP" in w], source

    @pytest.mark.parametrize(
        ("name", "written"),
        [("lo0", "lo0.0"), ("lo0.0", "lo0.0"), ("lo0.5", "lo0.5")],
    )
    def test_a_unit_stays_the_unit(self, name: str, written: str) -> None:
        """A name that is already a unit is written as it is."""
        tree = _as_the_old_parsers_read_it(source_interface=name)
        out = get_codec("juniper_junos").render(tree)
        assert _stated(_NAME_LINE["juniper_junos"], out) == [written]

    @pytest.mark.parametrize("source", sorted({*_BY_ITS_ADDRESS, *_BY_ITS_NAME} - {"juniper_junos"}))
    def test_the_check_sees_the_device(self, source: str) -> None:
        """Handed the output as it was made up to 0.8.2, the check fails."""
        text = {**_BY_ITS_ADDRESS, **_BY_ITS_NAME}[source]
        made = _job(source, text, "juniper_junos").rendered
        old = made.replace(
            f"vtep-source-interface {_JUNOS_UNIT}\n", "vtep-source-interface lo0\n",
        )
        assert old != made, source
        read_back = (source, "juniper_junos") not in _NO_VNI_READ_BACK
        assert _junos_names_the_unit(old, read_back=read_back) != [], source


# ---------------------------------------------------------------------------
# 8. A route out of a name no classifier reads
# ---------------------------------------------------------------------------

_XE_UNREAD_ROUTES = """hostname xe1
!
interface GigabitEthernet1/0/1
 ip address 10.1.0.1 255.255.255.0
!
ip route 198.51.100.0 255.255.255.0 Serial0/1:2
ip route 203.0.113.0 255.255.255.0 POS2/0/1 10.1.0.2
ip route 0.0.0.0 0.0.0.0 Dialer1 250
!
end
"""

#: The names those routes go out of, which the IOS-XE classifier does
#: not read and the config has no stanza for.
_UNREAD = ("Serial0/1:2", "POS2/0/1", "Dialer1")

#: The same in the committed input: `dialer 1` is read as one name.
_UNREAD_IN_THE_CAPTURE = (
    "GigabitEthernet3/0/0.212", "Serial5/0:2", "Serial5/1:5", "POS5/3:10",
    "dialer1", "Dialer2",
)

#: The other codec of the platform, on which such a name is its own.
_ONE_PLATFORM_WITH_IOSXE = {"cisco_iosxe_cli", "cisco_iosxe"}


def _routes_out_of_unread_names(text: str, names: tuple[str, ...], plan=None) -> list[str]:
    """What is wrong with each job of *text* onto every public codec,
    for the routes out of *names*: on a codec of another platform each
    name is listed in ``untranslated_ports`` and the job is not
    ``completed`` -- in particular where the OUTPUT names it -- and on
    the platform's own codecs none is listed.  *plan* runs a job (the
    plan path by default)."""
    run = plan or (lambda target: _plan("cisco_iosxe_cli", text, target))
    wrong: list[str] = []
    written = 0
    for target in PUBLIC:
        job = run(target)
        listed = [name for name in names if name in job.untranslated_ports]
        if target in _ONE_PLATFORM_WITH_IOSXE:
            if listed:
                wrong.append(f"{target}: lists {listed}, its platform's own")
            continue
        in_output = [name for name in names if _lines_with(job.rendered or "", name)]
        written += bool(in_output)
        if listed != list(names):
            wrong.append(f"{target}: lists {listed} of {list(names)}")
        if job.status == MigrationJobStatus.completed:
            wrong.append(f"{target}: completed, with {in_output or list(names)} in it")
    # A check that read no output naming one would pass every line above.
    if not written:
        wrong.append("no output names any of them")
    return wrong


def _as_in_0_8_1(monkeypatch: pytest.MonkeyPatch) -> None:
    """The pipeline as it was up to 0.8.2: a name the config only
    refers to holds no job."""
    from netcanon.migration.canonical.port_names import _only_referred_to
    from netcanon.services import migration_pipeline

    whole = migration_pipeline.run_plan_with_overrides

    def run_plan_with_overrides(*args, **kwargs):
        job = whole(*args, **kwargs)
        source = kwargs.get("source") or args[0]
        text = kwargs.get("raw_text") or args[2]
        referred = _only_referred_to(source.parse(text))
        job._untranslated = [name for name in job._untranslated if name not in referred]
        return job

    monkeypatch.setattr(migration_pipeline, "run_plan_with_overrides", run_plan_with_overrides)


class TestARouteOutOfANameNoClassifierReads:
    """A route out of an interface the config has no stanza for, under
    a name the translator cannot read.  It is left as it stands, and
    the job lists it as it lists a name the config configures: an
    entry settles it (the name itself, where it is right on the target,
    another, or ``None``, which takes the route with it).  Up to 0.8.2
    such a name held no job, since what those places held was not
    always an interface; section 3 and the others above read each of
    those as what it is."""

    def test_each_name_is_left(self) -> None:
        tree = get_codec("cisco_iosxe_cli").parse(_XE_UNREAD_ROUTES)
        assert [route.interface for route in tree.static_routes] == list(_UNREAD)
        assert sorted(iface.name for iface in tree.interfaces) == ["GigabitEthernet1/0/1"]
        job = _job("cisco_iosxe_cli", _XE_UNREAD_ROUTES, "arista_eos")
        for name in _UNREAD:
            assert (
                f"cisco_iosxe_cli: could not classify port name {name!r}; left verbatim"
            ) in job.warnings

    def test_every_target(self) -> None:
        assert _routes_out_of_unread_names(_XE_UNREAD_ROUTES, _UNREAD) == []

    def test_the_capture_that_has_them(self) -> None:
        text = _capture(_ROUTES)
        tree = get_codec("cisco_iosxe_cli").parse(text)
        have = {iface.name for iface in tree.interfaces}
        out = {route.interface for route in tree.static_routes}
        assert set(_UNREAD_IN_THE_CAPTURE) <= out - have
        assert _routes_out_of_unread_names(text, _UNREAD_IN_THE_CAPTURE) == []

    def test_an_entry_settles_each(self) -> None:
        entries: dict[str, str | None] = {
            "Serial0/1:2": "Serial0/1:2", "POS2/0/1": "Ethernet9", "Dialer1": None,
        }
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), _XE_UNREAD_ROUTES,
            port_rename_map=entries,
        )
        assert (job.status, job.untranslated_ports) == (MigrationJobStatus.completed, [])
        routes = sorted(line for line in job.rendered.splitlines() if line.startswith("ip route"))
        assert routes == [
            "ip route 198.51.100.0/24 Serial0/1:2",
            "ip route 203.0.113.0/24 Ethernet9 10.1.0.2",
        ]

    def test_the_check_fails_as_the_pipeline_was(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Put back as it was up to 0.8.2, the pipeline lists none of
        them, and onto EOS the job is ``completed``."""
        _as_in_0_8_1(monkeypatch)

        def plan(target: str) -> MigrationJob:
            return run_plan_with_checked_names(
                get_codec("cisco_iosxe_cli"), get_codec(target), _XE_UNREAD_ROUTES,
                port_rename_map={},
            )

        wrong = _routes_out_of_unread_names(_XE_UNREAD_ROUTES, _UNREAD, plan)
        assert "arista_eos: lists [] of ['Serial0/1:2', 'POS2/0/1', 'Dialer1']" in wrong
        assert any(line.startswith("arista_eos: completed") for line in wrong)
