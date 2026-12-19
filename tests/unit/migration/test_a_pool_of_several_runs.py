"""A DHCP pool that hands out more than one run of addresses.

A pool can hand out several runs: an IOS-XE pool with an exclusion in
the middle of its network, Junos and FortiOS pools of several ranges,
a RouterOS ``ranges=`` of several, an EOS subnet or an AOS-S pool of
several ``range`` lines.  The tree held one run of a pool
(``start_ip``-``end_ip``), so each of those parsers kept one -- the
largest, or the first -- and said the others in a row of what was not
translated, in a job that said ``completed``: the target handed out
fewer addresses than the source.

The tree holds the others now (``CanonicalDHCPPool.more_ranges``),
beside the largest, which stays the pool's own range so that a target
that takes one run is given the largest.  A pool that holds them is
walked as ``/dhcp-servers/pool/more-ranges``, and every codec that
writes one run of a pool, or none, declares that path unsupported, so
that a job with such a pool is held (``partial``) rather than said to
be complete.

This module holds that in place while each codec is taught to read and
write every run, one change at a time: :data:`WRITES_EVERY_RUN` names
the codecs that do, and is compared for EQUALITY with what each codec's
matrix says, so a codec that starts to write every run fails here until
it is named, and one that declares nothing (and so is ``supported`` by
the default of an exact-string match) fails as well.  A codec named
there has to give every run back from its output twice: through its own
parser, and from the text by a reader this module keeps for its grammar
(:data:`_RUNS_IN_TEXT`), since a parser can read back a line that the
renderer wrote where the device does not take it.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable

import pytest

import netcanon.migration  # noqa: F401  (side effect: the codec registry)
from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalDHCPRange,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.canonical.xpath_walker import _walk_canonical
from netcanon.migration.codecs._dhcp_pools import MORE_RANGES, MORE_RANGES_NOT_WRITTEN
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_validate import validate_against
from netcanon.tools.sanitize import sanitize_intent

pytestmark = pytest.mark.unit

#: The public codecs that read and write every run of a pool.  Each is
#: added by the change that teaches it.
WRITES_EVERY_RUN: frozenset[str] = frozenset({
    "arista_eos", "aruba_aoss", "cisco_iosxe_cli", "fortigate_cli", "juniper_junos",
    "mikrotik_routeros",
})

#: The public codecs that write a DHCP pool at all, with one run of it.
#: The others write no pool, and declare every field of one unsupported.
WRITES_ONE_RUN: frozenset[str] = frozenset({
    "arista_eos", "aruba_aoss", "cisco_iosxe_cli", "fortigate_cli",
    "juniper_junos", "mikrotik_routeros", "opnsense",
})


def _pool(**kw) -> CanonicalDHCPPool:
    """A pool of 10.7.7.0/24 that hands out two runs: .100-.199, its
    largest, and .10-.49 beside it."""
    base = {
        "network": "10.7.7.0/24", "interface": "Ethernet1",
        "start_ip": "10.7.7.100", "end_ip": "10.7.7.199", "gateway": "10.7.7.1",
        "more_ranges": [CanonicalDHCPRange(start_ip="10.7.7.10", end_ip="10.7.7.49")],
    }
    base.update(kw)
    return CanonicalDHCPPool(**base)


def _tree(pool: CanonicalDHCPPool) -> CanonicalIntent:
    return CanonicalIntent(
        hostname="r1",
        interfaces=[CanonicalInterface(
            name="Ethernet1",
            ipv4_addresses=[CanonicalIPv4Address(ip="10.7.7.1", prefix_length=24)],
        )],
        dhcp_servers=[pool],
    )


def _junos_runs(text: str) -> list[tuple[str, str]]:
    """The runs a Junos output's ranges hand out, by the range's name:
    ``set access address-assignment pool <P> family inet range <R>
    low|high <ip>`` (Juniper's CLI reference of ``range``)."""
    ends: dict[tuple[str, str], dict[str, str]] = {}
    for line in text.splitlines():
        m = re.fullmatch(
            r"set access address-assignment pool (\S+) family inet range (\S+) (low|high) (\S+)",
            line,
        )
        if m:
            ends.setdefault((m.group(1), m.group(2)), {})[m.group(3)] = m.group(4)
    return [(e.get("low", ""), e.get("high", "")) for e in ends.values()]


def _eos_runs(text: str) -> list[tuple[str, str]]:
    """The runs an EOS output's subnets hand out: each ``range <start>
    <end>`` a level under a ``subnet`` of a ``dhcp server`` block in
    column 0 (Arista's *EOS User Manual*, "DHCP Server", and AVD's
    ``dhcp-servers`` template)."""
    runs: list[tuple[str, str]] = []
    in_server = False
    for line in text.splitlines():
        if line and line[0] not in " \t":
            in_server = line.split()[:2] == ["dhcp", "server"]
            continue
        m = re.fullmatch(r"[ \t]+range (\S+) (\S+)", line)
        if in_server and m:
            runs.append((m.group(1), m.group(2)))
    return runs


def _aoss_runs(text: str) -> list[tuple[str, str]]:
    """The runs an AOS-S output's pools hand out: each ``range <low>
    [<high>]`` inside a ``dhcp-server pool`` stanza that opens in column
    0, up to its ``exit`` (HPE, ArubaOS-Switch Management and
    Configuration Guide, "DHCPv4 server"; one address where the line
    states one)."""
    runs: list[tuple[str, str]] = []
    in_pool = False
    for line in text.splitlines():
        words = line.split()
        if line and line[0] not in " \t":
            in_pool = words[:2] == ["dhcp-server", "pool"]
            continue
        if words == ["exit"]:
            in_pool = False
        elif in_pool and words[:1] == ["range"] and len(words) in (2, 3):
            runs.append((words[1], words[-1]))
    return runs


def _iosxe_runs(text: str) -> list[tuple[str, str]]:
    """The runs an IOS-XE output's pools hand out: every address of a
    pool's ``network`` a client can be given, less what an ``ip dhcp
    excluded-address <low> [<high>]`` line names and the addresses of
    the device's interfaces (Cisco, *IP Addressing Configuration Guide,
    Cisco IOS XE 17.x*, "Configuring the Cisco IOS XE DHCP Server":
    "The IP address configured on a device interface is automatically
    excluded from the DHCP address pool").  Pools of no VRF only, a
    pool's addresses walked one by one: a reader of its own, not the
    parser's arithmetic of spans."""
    excluded: list[tuple[int, int]] = []
    own: set[int] = set()
    networks: list[ipaddress.IPv4Network] = []
    stanza = ""
    for line in text.splitlines():
        words = line.split()
        if line and line[0] not in " \t":
            stanza = line
            if words[:3] == ["ip", "dhcp", "excluded-address"] and words[3:4] != ["vrf"]:
                ends = [int(ipaddress.IPv4Address(word)) for word in words[3:5]]
                excluded.append((ends[0], ends[-1]))
            continue
        if stanza.startswith("interface ") and words[:2] == ["ip", "address"]:
            own.add(int(ipaddress.IPv4Address(words[2])))
        elif stanza.startswith("ip dhcp pool ") and words[:1] == ["network"]:
            networks.append(ipaddress.IPv4Network(f"{words[1]}/{words[2]}"))
    runs: list[tuple[str, str]] = []
    for network in networks:
        free = [
            int(address) for address in network.hosts()
            if int(address) not in own
            and not any(low <= int(address) <= high for low, high in excluded)
        ]
        start = 0
        for at in range(1, len(free) + 1):
            if at == len(free) or free[at] != free[at - 1] + 1:
                runs.append((
                    str(ipaddress.IPv4Address(free[start])),
                    str(ipaddress.IPv4Address(free[at - 1])),
                ))
                start = at
    return runs


def _fortios_runs(text: str) -> list[tuple[str, str]]:
    """The runs an output's FortiOS DHCP servers hand out: every
    ``config ip-range`` entry of an ``edit`` of ``config system dhcp
    server``, less every ``config exclude-range`` entry of it
    (Fortinet's *FortiOS CLI Reference*, ``system dhcp server``),
    grouped into runs of addresses that follow one another.  An entry
    that states one end hands out nothing."""
    runs: list[tuple[str, str]] = []
    in_server = False
    table: str | None = None
    ends: dict[str, str] = {}
    spans: dict[str, set[int]] = {"ip-range": set(), "exclude-range": set()}

    def close_pool() -> None:
        handed = sorted(spans["ip-range"] - spans["exclude-range"])
        for address in handed:
            if runs and int(ipaddress.IPv4Address(runs[-1][1])) == address - 1:
                runs[-1] = (runs[-1][0], str(ipaddress.IPv4Address(address)))
            else:
                runs.append((str(ipaddress.IPv4Address(address)),) * 2)
        for kept in spans.values():
            kept.clear()

    for line in text.splitlines():
        words = line.split()
        if line == "config system dhcp server":
            in_server = True
        elif not in_server or not words:
            continue
        elif line == "end":
            in_server = False
        elif words in (["config", "ip-range"], ["config", "exclude-range"]):
            table = words[1]
        elif table is None:
            if words == ["next"]:
                close_pool()
        elif words == ["end"]:
            table = None
        elif words[:1] == ["edit"]:
            ends = {}
        elif len(words) == 3 and words[:2] in (["set", "start-ip"], ["set", "end-ip"]):
            ends[words[1]] = words[2]
        elif words == ["next"] and {"start-ip", "end-ip"} <= set(ends):
            low = int(ipaddress.IPv4Address(ends["start-ip"]))
            high = int(ipaddress.IPv4Address(ends["end-ip"]))
            spans[table].update(range(low, high + 1))
    return runs


def _routeros_runs(text: str) -> list[tuple[str, str]]:
    """The runs an output's ``/ip pool`` entries hand out: each
    ``<from>-<to>`` of an ``add`` line's ``ranges=``, a list of
    "non-overlapping IP address ranges in the form of:
    from1-to1,from2-to2,...,fromN-toN" (MikroTik's *RouterOS manual*,
    "IP Pools"), quoted or not."""
    runs: list[tuple[str, str]] = []
    section = ""
    for line in text.splitlines():
        if line.startswith("/"):
            section = line.strip()
            continue
        m = re.search(r'(?:^|\s)ranges=("[^"]*"|\S+)', line)
        if section == "/ip pool" and line.startswith("add ") and m:
            for piece in m.group(1).strip('"').split(","):
                low, _, high = piece.partition("-")
                runs.append((low, high))
    return runs


#: A reader of each codec of :data:`WRITES_EVERY_RUN` that finds the
#: runs of a pool in its output's TEXT, typed by hand from the vendor's
#: grammar.  Kept equal to that set by a test.
_RUNS_IN_TEXT: dict[str, Callable[[str], list[tuple[str, str]]]] = {
    "arista_eos": _eos_runs,
    "aruba_aoss": _aoss_runs,
    "cisco_iosxe_cli": _iosxe_runs,
    "fortigate_cli": _fortios_runs,
    "juniper_junos": _junos_runs,
    "mikrotik_routeros": _routeros_runs,
}


def _in_order(runs: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return sorted(runs, key=lambda run: int(ipaddress.IPv4Address(run[0])))


def _validated(tree: CanonicalIntent, name: str):
    """The validation report of *tree* onto the codec *name*.  The
    report walks a canonical tree only through a source codec, as the
    pipeline gives it one."""
    return validate_against(tree, get_codec(name), source=get_codec("arista_eos"))


class TestTheField:
    def test_a_pool_states_no_other_run_unless_told(self):
        assert CanonicalDHCPPool().more_ranges == []
        assert CanonicalDHCPRange().start_ip == "" and CanonicalDHCPRange().end_ip == ""

    def test_a_tree_of_one_run_dumps_as_before(self):
        # A field at its default is left out of a dump that leaves out
        # defaults, so the pins of every committed input's tree hold.
        dumped = _tree(_pool(more_ranges=[])).model_dump(exclude_defaults=True)
        assert "more_ranges" not in dumped["dhcp_servers"][0]


class TestTheWalk:
    def test_a_pool_of_several_runs_is_walked_as_such(self):
        assert MORE_RANGES in set(_walk_canonical(_tree(_pool())))

    def test_a_pool_of_one_run_is_not(self):
        paths = set(_walk_canonical(_tree(_pool(more_ranges=[]))))
        assert "/dhcp-servers/pool/range" in paths
        assert MORE_RANGES not in paths

    def test_the_walker_and_the_codecs_name_one_path(self):
        walked = set(_walk_canonical(_tree(_pool())))
        assert {MORE_RANGES, "/dhcp-servers/pool/more-ranges"} <= walked


class TestEveryCodecSaysWhatItWrites:
    def test_the_rosters_name_public_codecs(self):
        public = set(list_public_codecs())
        assert public >= WRITES_ONE_RUN
        assert WRITES_ONE_RUN >= WRITES_EVERY_RUN

    def test_each_public_codec_is_supported_exactly_where_it_writes_every_run(self):
        measured = {
            name for name in list_public_codecs()
            if get_codec(name).capabilities.classify(MORE_RANGES) == "supported"
        }
        assert measured == WRITES_EVERY_RUN

    @pytest.mark.parametrize("name", sorted(WRITES_ONE_RUN))
    def test_a_codec_that_writes_one_run_says_why(self, name):
        caps = get_codec(name).capabilities
        if name in WRITES_EVERY_RUN:
            return
        reasons = [u.reason for u in caps.unsupported if u.path == MORE_RANGES]
        assert reasons == [MORE_RANGES_NOT_WRITTEN]


class TestACodecThatWritesEveryRun:
    def test_each_has_a_reader_of_its_text(self):
        assert set(_RUNS_IN_TEXT) == WRITES_EVERY_RUN

    @pytest.mark.parametrize("name", sorted(WRITES_EVERY_RUN))
    @pytest.mark.parametrize("more", [
        pytest.param([("10.7.7.10", "10.7.7.49")], id="one beside"),
        pytest.param(
            [("10.7.7.2", "10.7.7.9"), ("10.7.7.20", "10.7.7.29"), ("10.7.7.220", "10.7.7.254")],
            id="three beside, on both sides",
        ),
    ])
    def test_every_run_comes_back(self, name, more):
        tree = _tree(_pool(more_ranges=[CanonicalDHCPRange(start_ip=a, end_ip=b) for a, b in more]))
        expected = _in_order([("10.7.7.100", "10.7.7.199"), *more])
        codec = get_codec(name)
        text = codec.render(tree)
        (pool,) = codec.parse(text).dhcp_servers
        # The largest is the pool's own range, read back where it was.
        assert (pool.start_ip, pool.end_ip) == ("10.7.7.100", "10.7.7.199")
        assert [(r.start_ip, r.end_ip) for r in pool.more_ranges] == _in_order(more)
        assert _in_order(_RUNS_IN_TEXT[name](text)) == expected


class TestAJobWithSuchAPoolIsHeld:
    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_onto_every_codec_that_does_not_write_every_run(self, name):
        report = _validated(_tree(_pool()), name)
        if name in WRITES_EVERY_RUN:
            assert MORE_RANGES not in {u.path for u in report.unsupported_paths}
            return
        assert report.severity == "block"
        assert MORE_RANGES in {u.path for u in report.unsupported_paths}

    @pytest.mark.parametrize("name", sorted(WRITES_ONE_RUN))
    def test_a_pool_of_one_run_is_not_held_for_it(self, name):
        report = _validated(_tree(_pool(more_ranges=[])), name)
        assert MORE_RANGES not in {u.path for u in report.unsupported_paths}

    @pytest.mark.parametrize("name", sorted(list_public_codecs()))
    def test_every_renderer_takes_such_a_tree(self, name):
        # A renderer that does not write the other runs still writes the
        # pool; none fails on the field.
        assert get_codec(name).render(_tree(_pool()))


class TestTheSanitiser:
    def test_a_public_run_is_redacted_and_a_lan_one_kept(self):
        pool = _pool(
            network="9.9.9.0/24", start_ip="9.9.9.100", end_ip="9.9.9.199",
            gateway="9.9.9.1",
            more_ranges=[
                CanonicalDHCPRange(start_ip="9.9.9.10", end_ip="9.9.9.49"),
                CanonicalDHCPRange(start_ip="10.1.1.10", end_ip="10.1.1.20"),
            ],
        )
        sanitized, subs = sanitize_intent(_tree(pool))
        public, lan = sanitized.dhcp_servers[0].more_ranges
        assert "9.9.9." not in public.start_ip + public.end_ip
        assert (lan.start_ip, lan.end_ip) == ("10.1.1.10", "10.1.1.20")
        fields = {s.field for s in subs}
        assert "dhcp_servers[0].more_ranges[0].start_ip" in fields
        assert "dhcp_servers[0].more_ranges[0].end_ip" in fields
        assert not any("more_ranges[1]" in f for f in fields)
