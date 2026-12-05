"""A route that discards is written in each target's own form.

A route that discards drops what it matches and answers nothing.  The
tree names one by the interface ``Null0`` and no gateway
(``DISCARD_HOP``; ``CanonicalStaticRoute.discards``), which is what
IOS-XE, NX-OS, EOS and IOS XR print.  Up to 0.8.1 AOS-CX and OS10
wrote it as ``ip route ... Null0``, FortiOS as ``set device "Null0"``
and RouterOS as ``gateway=Null0`` -- a route out of an interface none
of them has -- in jobs that said ``completed``; Junos left it out; and
the AOS-CX ``nullroute``, FortiOS ``set blackhole enable``, RouterOS
``blackhole`` and Junos ``discard`` were left out by their parsers with
a row that said the tree had no form for them.

Each target writes its own form now, and each of those parsers reads
it back:

* IOS-XE, NX-OS, EOS, IOS XR: ``Null0``;
* AOS-S: ``blackhole``; AOS-CX: ``nullroute``;
* OS10: ``interface null 0``;
* VyOS: ``blackhole { }``; RouterOS 7: ``blackhole`` (6: ``type=blackhole``);
* FortiOS: ``set blackhole enable``;
* Junos: ``discard`` -- and a route that discards beside a next hop of
  the same destination is left out under a ``# review:`` line, since
  Juniper documents the two as forms of a route and does not say one
  route takes both (``/routing/static-route/discard/beside-a-next-hop``,
  unsupported, so the job is ``partial``).

The forms that answer with an ICMP error (AOS-CX and VyOS ``reject``,
RouterOS ``unreachable`` and ``prohibit``, Junos ``reject`` and
``receive``) and a FortiOS or RouterOS blackhole that names a gateway
are still rows: each codec's ``test_a_route_the_tree_cannot_hold.py``
or ``test_a_route_that_discards.py``.

Read here: each source form onto every public codec, the output read
as text by a reader typed from each vendor's grammar -- the route, its
distance, and no line that names a null interface but a route that
discards -- and read back with the target's own parser; and the status
of the job.
"""

from __future__ import annotations

import functools
import ipaddress
import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()

_VYOS = (
    "protocols {\n    static {\n        route 10.88.0.0/16 {\n            blackhole {\n"
    "                distance 200\n            }\n        }\n    }\n}\n"
)
_FORTIOS = (
    "config router static\n    edit 1\n        set dst 10.88.0.0 255.255.0.0\n"
    "        set blackhole enable\n        set distance 200\n    next\nend\n"
)

#: (source codec, the form): a config of one route that discards, to
#: 10.88.0.0/16 at a distance of 200, in the source's own form.
_SOURCES: dict[tuple[str, str], str] = {
    ("cisco_iosxe_cli", "Null0"): "hostname r1\n!\nip route 10.88.0.0 255.255.0.0 Null0 200\n!\nend\n",
    ("cisco_nxos", "Null0"): "hostname r1\nip route 10.88.0.0/16 Null0 200\n",
    ("arista_eos", "Null0"): "hostname r1\n!\nip route 10.88.0.0/16 Null0 200\n!\nend\n",
    ("cisco_iosxr", "Null0"): (
        "hostname r1\n!\nrouter static\n address-family ipv4 unicast\n"
        "  10.88.0.0/16 Null0 200\n !\n!\nend\n"
    ),
    ("aruba_aoss", "blackhole"): 'hostname "r1"\nip route 10.88.0.0 255.255.0.0 blackhole distance 200\n',
    ("aruba_aoscx", "nullroute"): "hostname r1\nip route 10.88.0.0/16 nullroute distance 200\n",
    ("dell_os10", "interface null 0"): "ip route 10.88.0.0/16 interface null 0 200\n",
    ("vyos", "blackhole"): _VYOS,
    ("mikrotik_routeros", "blackhole"): (
        "# 2026-01-01 00:00:00 by RouterOS 7.18.2\n/ip route\n"
        "add blackhole distance=200 dst-address=10.88.0.0/16\n"
    ),
    ("mikrotik_routeros", "type=blackhole"): (
        "# jan/01/2026 00:00:00 by RouterOS 6.49.10\n/ip route\n"
        "add distance=200 dst-address=10.88.0.0/16 type=blackhole\n"
    ),
    ("fortigate_cli", "set blackhole enable"): _FORTIOS,
    ("juniper_junos", "discard"): (
        "set routing-options static route 10.88.0.0/16 discard\n"
        "set routing-options static route 10.88.0.0/16 preference 200\n"
    ),
}

#: The public codecs that are no source of a route that discards, and why.
_NO_SOURCE_FORM = {
    "cisco_iosxe": "its parser reads no static route (/static_routes is unsupported)",
    "opnsense": (
        "a route that discards goes through the built-in Null4 or Null6 and "
        "states no distance, and each form here states one (its own form is "
        "read in TestOpnsenseOwnForm)"
    ),
}

#: The targets that write no static route at all: the job says so.
_WRITES_NO_ROUTE = {"cisco_iosxe"}

#: The targets whose route has no distance: the route is written, and
#: the distance is said lost (the job's validation report).
_WRITES_NO_DISTANCE = {"opnsense"}


# ---------------------------------------------------------------------------
# The readers: what each target's text says, typed from its grammar
# ---------------------------------------------------------------------------


def _prefix(address: str, mask_or_length: str) -> str:
    return str(ipaddress.ip_network(f"{address}/{mask_or_length}"))


def _distance(text: str | None) -> int:
    return int(text) if text else 0


def _by_line(pattern: str):
    """A reader of one line a route: the groups ``p`` (a prefix) or
    ``a`` and ``m`` (an address and a mask), and ``d`` (a distance)."""
    compiled = re.compile(pattern)

    def read(text: str) -> tuple[list[tuple[str, int]], set[int]]:
        found, taken = [], set()
        for number, line in enumerate(text.splitlines()):
            match = compiled.fullmatch(line)
            if match:
                groups = match.groupdict()
                destination = groups.get("p") or _prefix(groups["a"], groups["m"])
                found.append((destination, _distance(groups.get("d"))))
                taken.add(number)
        return sorted(found), taken

    return read


def _read_junos(text: str) -> tuple[list[tuple[str, int]], set[int]]:
    """``discard`` and ``preference <n>`` of ``routing-options static
    route <prefix>``."""
    head = r"set routing-options static route (?P<p>\S+)"
    discards, preferences, taken = {}, {}, set()
    for number, line in enumerate(text.splitlines()):
        if match := re.fullmatch(head + " discard", line):
            discards[match["p"]] = number
            taken.add(number)
        elif match := re.fullmatch(head + r" preference (?P<d>\d+)", line):
            preferences[match["p"]] = int(match["d"])
    return sorted((p, preferences.get(p, 0)) for p in discards), taken


def _read_routeros(text: str) -> tuple[list[tuple[str, int]], set[int]]:
    """An ``add`` of ``/ip route`` or ``/ipv6 route`` with the word
    ``blackhole`` (or ``type=blackhole``) and no ``gateway=``."""
    found, taken, section = [], set(), ""
    for number, line in enumerate(text.splitlines()):
        if line.startswith("/"):
            section = line.strip()
            continue
        if section not in ("/ip route", "/ipv6 route") or not line.startswith("add "):
            continue
        words = line.split()[1:]
        values = dict(word.split("=", 1) for word in words if "=" in word)
        if ("blackhole" in words or values.get("type") == "blackhole") and "gateway" not in values:
            found.append((values["dst-address"], _distance(values.get("distance"))))
            taken.add(number)
    return sorted(found), taken


def _read_fortios(text: str) -> tuple[list[tuple[str, int]], set[int]]:
    """An ``edit`` of ``config router static`` (or ``static6``) that
    says ``set blackhole enable`` and names no gateway and no device."""
    found, taken = [], set()
    lines = text.splitlines()
    in_static, block = False, None
    for number, line in enumerate(lines):
        stripped = line.strip()
        if stripped in ("config router static", "config router static6"):
            in_static = True
        elif in_static and stripped.startswith("edit "):
            block = {"lines": {number}}
        elif in_static and block is not None and stripped == "next":
            words = block
            if words.get("blackhole") == "enable" and not (words.get("gateway") or words.get("device")):
                dst = words["dst"].split()
                destination = dst[0] if "/" in dst[0] else _prefix(dst[0], dst[1])
                found.append((destination, _distance(words.get("distance"))))
                taken |= block["lines"]
            block = None
        elif in_static and block is not None and stripped.startswith("set "):
            key, _, value = stripped[4:].partition(" ")
            block[key] = value.strip('"')
            block["lines"].add(number)
        elif in_static and block is None and stripped == "end":
            in_static = False
    return sorted(found), taken


def _read_vyos(text: str) -> tuple[list[tuple[str, int]], set[int]]:
    """A ``blackhole { }`` block of a ``route <prefix> { }``, its
    ``distance`` inside it."""
    found, taken = [], set()
    destination, inside = "", False
    for number, line in enumerate(text.splitlines()):
        stripped = line.strip()
        if match := re.fullmatch(r"route6? (\S+) \{", stripped):
            destination = match[1]
        elif stripped == "blackhole {":
            found.append([destination, 0])
            inside = True
            taken.add(number)
        elif inside and (match := re.fullmatch(r"distance (\d+)", stripped)):
            found[-1][1] = int(match[1])
        elif inside and stripped == "}":
            inside = False
    return sorted((d, n) for d, n in found), taken


def _read_opnsense(text: str) -> tuple[list[tuple[str, int]], set[int]]:
    """A ``<route>`` of ``<staticroutes>`` whose ``<gateway>`` is the
    built-in ``Null4`` or ``Null6`` (core ``system.inc``: a route
    through one is ``-blackhole``), at no distance: OPNsense has none."""
    found, taken = [], set()
    lines = text.splitlines()
    network, start = "", -1
    for number, line in enumerate(lines):
        stripped = line.strip()
        if stripped == "<route>":
            network, start = "", number
        elif match := re.fullmatch(r"<network>(\S+)</network>", stripped):
            network = match[1]
        elif start >= 0 and re.fullmatch(r"<gateway>Null[46]</gateway>", stripped) and network:
            found.append((network, 0))
            taken |= set(range(start, number + 1))
        elif stripped == "</route>":
            start = -1
    return sorted(found), taken


_NULL0_LINE = r"(?P<p>\S+/\d+) Null0(?: (?P<d>\d+))?"

#: Each target's reader: the routes that discard, (prefix, distance),
#: and the lines it took.
_READERS = {
    "cisco_iosxe_cli": _by_line(r"ip route (?P<a>[\d.]+) (?P<m>[\d.]+) Null0(?: (?P<d>\d+))?"),
    "cisco_nxos": _by_line(r"ip route " + _NULL0_LINE),
    "arista_eos": _by_line(r"ip route " + _NULL0_LINE),
    "cisco_iosxr": _by_line(r"\s+" + _NULL0_LINE),
    "aruba_aoss": _by_line(r"ip route (?P<p>\S+/\d+) blackhole(?: distance (?P<d>\d+))?"),
    "aruba_aoscx": _by_line(r"ip route (?P<p>\S+/\d+) nullroute(?: distance (?P<d>\d+))?"),
    "dell_os10": _by_line(r"ip route (?P<p>\S+/\d+) interface null 0(?: (?P<d>\d+))?"),
    "juniper_junos": _read_junos,
    "mikrotik_routeros": _read_routeros,
    "fortigate_cli": _read_fortios,
    "vyos": _read_vyos,
    "opnsense": _read_opnsense,
}

#: A null interface, in any spelling.
_A_NULL_INTERFACE = re.compile(r"null[ \t]*0", re.IGNORECASE)


def _named_elsewhere(text: str, taken: set[int]) -> list[str]:
    """The lines a reader did not take that name a null interface."""
    return [
        line for number, line in enumerate(text.splitlines())
        if number not in taken and _A_NULL_INTERFACE.search(line)
    ]


@functools.cache
def _job(source: str, target: str, text: str) -> MigrationJob:
    job = run_plan_with_checked_names(get_codec(source), get_codec(target), text, port_rename_map={})
    assert job.rendered is not None, f"{source} -> {target}: {job.error}"
    return job


def _discards_read_back(target: str, rendered: str) -> list[tuple[str, int]]:
    tree = get_codec(target).parse(rendered)
    return sorted((r.destination, r.metric) for r in tree.static_routes if r.discards)


class TestTheTables:
    def test_every_public_codec_is_a_source_or_named(self) -> None:
        assert {codec for codec, _ in _SOURCES} | set(_NO_SOURCE_FORM) == set(PUBLIC)
        assert not {codec for codec, _ in _SOURCES} & set(_NO_SOURCE_FORM)

    def test_every_target_has_a_reader_or_writes_no_route(self) -> None:
        assert set(_READERS) | _WRITES_NO_ROUTE == set(PUBLIC)
        assert not set(_READERS) & _WRITES_NO_ROUTE

    @pytest.mark.parametrize("key", list(_SOURCES), ids="-".join)
    def test_each_source_reads_its_form(self, key: tuple[str, str]) -> None:
        tree = get_codec(key[0]).parse(_SOURCES[key])
        assert [
            (r.destination, r.gateway, r.interface, r.metric, r.discards) for r in tree.static_routes
        ] == [("10.88.0.0/16", "", "Null0", 200, True)]
        assert not tree.dropped_tier3_sections


_PAIRS = [(key, target) for key in _SOURCES for target in PUBLIC]


class TestOntoEveryTarget:
    @pytest.mark.parametrize(("key", "target"), _PAIRS, ids=[f"{k[0]}-{k[1]}-{t}" for k, t in _PAIRS])
    def test_the_route_is_written_in_the_targets_form(self, key: tuple[str, str], target: str) -> None:
        job = _job(key[0], target, _SOURCES[key])
        if target in _WRITES_NO_ROUTE:
            assert job.status == MigrationJobStatus.partial
            assert "10.88." not in job.rendered
            return
        distance = 0 if target in _WRITES_NO_DISTANCE else 200
        routes, taken = _READERS[target](job.rendered)
        assert routes == [("10.88.0.0/16", distance)], job.rendered
        assert _named_elsewhere(job.rendered, taken) == []
        assert _discards_read_back(target, job.rendered) == [("10.88.0.0/16", distance)]
        assert job.status == MigrationJobStatus.completed, job.error


#: A route that discards alone, and one beside a next hop of the same
#: destination (a floating discard: it holds the prefix when the next
#: hop is gone).
_BESIDE = (
    "hostname r1\n!\n"
    "ip route 10.88.0.0 255.255.0.0 Null0 200\n"
    "ip route 10.89.0.0 255.255.0.0 10.7.7.9\n"
    "ip route 10.89.0.0 255.255.0.0 Null0 250\n"
    "!\nend\n"
)


class TestBesideANextHop:
    @pytest.mark.parametrize("target", sorted(set(_READERS) - {"juniper_junos", "opnsense"}))
    def test_both_routes_are_written(self, target: str) -> None:
        job = _job("cisco_iosxe_cli", target, _BESIDE)
        routes, taken = _READERS[target](job.rendered)
        assert routes == [("10.88.0.0/16", 200), ("10.89.0.0/16", 250)]
        assert _named_elsewhere(job.rendered, taken) == []
        tree = get_codec(target).parse(job.rendered)
        assert [(r.destination, r.gateway) for r in tree.static_routes if not r.discards] == [
            ("10.89.0.0/16", "10.7.7.9"),
        ]
        assert job.status == MigrationJobStatus.completed, job.error

    def test_junos_writes_the_next_hop_and_says_the_route_left_out(self) -> None:
        job = _job("cisco_iosxe_cli", "juniper_junos", _BESIDE)
        lines = job.rendered.splitlines()
        routes, taken = _READERS["juniper_junos"](job.rendered)
        assert routes == [("10.88.0.0/16", 200)]
        assert _named_elsewhere(job.rendered, taken) == []
        assert "set routing-options static route 10.89.0.0/16 next-hop 10.7.7.9" in lines
        (comment,) = [line for line in lines if "10.89.0.0/16" in line and line.startswith("#")]
        assert "discards beside a next hop" in comment
        assert job.status == MigrationJobStatus.partial

    def test_opnsense_writes_the_next_hop_and_says_the_route_left_out(self) -> None:
        """OPNsense installs one route a destination, with no distance:
        the next hop is written, and the discard beside it is left out
        and said."""
        job = _job("cisco_iosxe_cli", "opnsense", _BESIDE)
        routes, taken = _READERS["opnsense"](job.rendered)
        assert routes == [("10.88.0.0/16", 0)]
        assert _named_elsewhere(job.rendered, taken) == []
        tree = get_codec("opnsense").parse(job.rendered)
        assert [(r.destination, r.gateway) for r in tree.static_routes if not r.discards] == [
            ("10.89.0.0/16", "10.7.7.9"),
        ]
        (comment,) = [
            line for line in job.rendered.splitlines()
            if "10.89.0.0/16" in line and line.strip().startswith("<!--")
        ]
        assert "discards beside a route of its destination that forwards" in comment
        assert job.status == MigrationJobStatus.partial


class TestOpnsenseOwnForm:
    """OPNsense's own route that discards: through the built-in gateway
    of its family, which the config does not list."""

    def test_it_reads_as_a_route_that_discards(self) -> None:
        text = (
            "<opnsense><staticroutes><route><network>10.88.0.0/16</network>"
            "<gateway>Null4</gateway></route><route><network>2001:db8:88::/48</network>"
            "<gateway>Null6</gateway></route></staticroutes></opnsense>"
        )
        tree = get_codec("opnsense").parse(text)
        assert [(r.destination, r.gateway, r.discards) for r in tree.static_routes] == [
            ("10.88.0.0/16", "", True), ("2001:db8:88::/48", "", True),
        ]

    def test_a_gateway_the_config_names_null4_is_that_gateway(self) -> None:
        """A gateway of the config's own called Null4 is a next hop, not
        the built-in one."""
        text = (
            "<opnsense><gateways><gateway_item><name>Null4</name><interface>lan</interface>"
            "<gateway>192.0.2.9</gateway></gateway_item></gateways>"
            "<staticroutes><route><network>10.88.0.0/16</network>"
            "<gateway>Null4</gateway></route></staticroutes></opnsense>"
        )
        tree = get_codec("opnsense").parse(text)
        assert [(r.gateway, r.discards) for r in tree.static_routes] == [("192.0.2.9", False)]


class TestTheChecksCanFail:
    """Each check is handed an output with the defect it is for."""

    def test_a_reader_sees_a_distance_lost(self) -> None:
        routes, _ = _READERS["cisco_iosxe_cli"]("ip route 10.88.0.0 255.255.0.0 Null0\n")
        assert routes == [("10.88.0.0/16", 0)]

    @pytest.mark.parametrize(("target", "text"), [
        ("juniper_junos", "set routing-options static route 10.88.0.0/16 next-hop Null0\n"),
        ("mikrotik_routeros", "/ip route\nadd dst-address=10.88.0.0/16 gateway=Null0\n"),
        ("fortigate_cli", (
            'config router static\n    edit 1\n        set dst 10.88.0.0 255.255.0.0\n'
            '        set device "Null0"\n    next\nend\n'
        )),
        ("vyos", "route 10.88.0.0/16 {\n    interface Null0 {\n    }\n}\n"),
        ("dell_os10", "ip route 10.88.0.0/16 Null0\n"),
        ("aruba_aoscx", "ip route 10.88.0.0/16 Null0\n"),
    ])
    def test_a_route_out_of_a_null_interface_is_seen(self, target: str, text: str) -> None:
        routes, taken = _READERS[target](text)
        assert routes == []
        assert _named_elsewhere(text, taken)

    def test_a_blackhole_that_names_a_gateway_is_no_route_that_discards(self) -> None:
        text = (
            "config router static\n    edit 1\n        set dst 10.88.0.0 255.255.0.0\n"
            "        set blackhole enable\n        set gateway 192.0.2.9\n    next\nend\n"
        )
        assert _READERS["fortigate_cli"](text)[0] == []
        assert _READERS["mikrotik_routeros"](
            "/ip route\nadd blackhole dst-address=10.88.0.0/16 gateway=192.0.2.9\n",
        )[0] == []

    def test_the_readers_read_what_they_are_for(self) -> None:
        """A reader that took nothing would pass the check of the lines
        it did not take only where nothing names a null interface."""
        assert _READERS["vyos"](_VYOS)[0] == [("10.88.0.0/16", 200)]
        assert _READERS["fortigate_cli"](_FORTIOS)[0] == [("10.88.0.0/16", 200)]
        assert _READERS["juniper_junos"](_SOURCES[("juniper_junos", "discard")])[0] == [
            ("10.88.0.0/16", 200),
        ]
