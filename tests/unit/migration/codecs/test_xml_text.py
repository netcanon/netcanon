"""The two XML outputs are written once, and counted while they are built.

``cisco_iosxe`` and ``opnsense`` build their output as elements and write
its text from them (:mod:`netcanon.migration.codecs._xml_text`).  The
text is held to what ``xml.dom.minidom`` writes for the same elements,
which is another implementation; the OPNsense half of that, and the
shapes with no namespace, are in ``opnsense/test_pretty_print.py``.

A record that nothing looks at again is kept as its text; what is
written is the same, and that is asked of each list a renderer writes.

What a renderer counts ahead of the text is held to the text: an output
as long as the limit is written, one a character longer is refused, and
a small limit or a passed deadline stops the renderer while it builds.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from xml.dom.minidom import parseString
from xml.etree import ElementTree as ET
from xml.parsers.expat import ExpatError

import pytest

from netcanon.migration import limits as L
from netcanon.migration._one_line import LINE_BREAKS, one_line_each
from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalLAG,
    CanonicalLocalUser,
    CanonicalRADIUSServer,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalStaticRoute,
    CanonicalVlan,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs import _xml_text as X
from netcanon.migration.codecs.base import RenderError
from netcanon.migration.codecs.opnsense import render as OPNSENSE
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
XML_CODECS = ("cisco_iosxe", "opnsense")

_PREFIXES = {"urn:one": "", "urn:two": "two", "urn:three": "three"}


def _serialised(element: ET.Element) -> str:
    """*element* as ElementTree writes it, with the namespaces its tags
    use declared on the outermost element that has such a tag (it would
    declare them on *element*, beside an ``xmlns`` of its own)."""
    if not isinstance(element.tag, str) or element.tag[0] == "{":
        return ET.tostring(element, encoding="unicode")
    shell = ET.Element(element.tag, element.attrib)
    shell.text = element.text or ""
    opened, end = ET.tostring(shell, encoding="unicode", short_empty_elements=False), f"</{element.tag}>"
    return (
        opened.removesuffix(end) + "".join(map(_serialised, element)) + end
        + (ET.tostring(_tail(element), encoding="unicode").removeprefix("<t>").removesuffix("</t>")
           if element.tail else "")
    )


def _tail(element: ET.Element) -> ET.Element:
    holder = ET.Element("t")
    holder.text = element.tail
    return holder


def _as_minidom_writes_it(
    root: ET.Element, prefixes: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> str:
    monkeypatch.setattr(ET, "_namespace_map", {**ET._namespace_map, **prefixes})
    pretty = parseString(_serialised(root)).toprettyxml(indent="  ")
    return "".join(f"{line}\n" for line in pretty.splitlines()[1:] if line.strip())


def _read_alike(text: str) -> str:
    """Before Python 3.13 minidom writes a quote in text as ``&quot;``."""
    return text if sys.version_info >= (3, 13) else text.replace("&quot;", '"')


def _inputs() -> list[tuple[str, Path]]:
    public, found = set(list_public_codecs()), []
    for top in ("real", "synthetic"):
        for path in sorted(p for p in (FIXTURES / top).rglob("*") if p.is_file()):
            if path.suffix.lower() in {".md", ".json", ".yaml", ".yml", ".py"}:
                continue
            label = path.relative_to(FIXTURES).parts[1]
            codec = DIR_TO_CODEC_NAME.get(label, label)
            if label == "cisco_iosxe" and path.suffix.lower() == ".xml":
                codec = "cisco_iosxe"
            if codec in public:
                found.append((codec, path))
    return found


INPUTS = _inputs()
#: What a name or a description can hold that XML has a rule for.
WRITTEN = {
    "an ampersand": "a & b &amp; c",
    "angle brackets": "<x> y </x>",
    "the end of a CDATA section": "a ]]> b",
    "the end of a comment": "a -- b --> c",
    "quotes": "one \" two ' three",
    "not ASCII": "\u00e9 \u2713 \U0001f600 a\u00a0b",
    "white space round it": "  v \t ",
    "nothing but spaces": "    ",
}
REFUSED = {
    "a control character": "a\x01b",
    "a null": "a\x00b",
    "an escape": "a\x1bb",
    "a character XML has no form for": "a\uffffb",
    "half a character": "a\ud800b",
}


def _holding(value: str) -> CanonicalIntent:
    """A tree with *value* in names and in descriptions."""
    return CanonicalIntent(
        vlans=[CanonicalVlan(id=5, name=value)],
        interfaces=[
            CanonicalInterface(
                name="Ethernet1/1", description=value,
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
            ),
            CanonicalInterface(name="Ethernet1/1.5", description=value, dot1q_vlan=5),
            CanonicalInterface(name=value, description="d"),
        ],
        static_routes=[CanonicalStaticRoute(
            destination="10.0.0.0/8", gateway="192.0.2.9", description=value,
        )],
    )


_every_input = pytest.mark.parametrize(
    ("codec", "path"), INPUTS, ids=[p.relative_to(FIXTURES).as_posix() for _, p in INPUTS],
)


def _tree(codec: str, path: Path) -> CanonicalIntent:
    tree = get_codec(codec).parse(path.read_text(encoding="utf-8", errors="replace"))
    one_line_each(tree)   # as the pipeline does before a render
    return tree


class TestHeldToMinidom:
    @staticmethod
    def _every_shape() -> ET.Element:
        root = ET.Element("config", xmlns="urn:outer")
        one = ET.SubElement(root, "{urn:one}one")
        ET.SubElement(one, "{urn:one}empty")
        ET.SubElement(one, "{urn:one}blank").text = "   "
        ET.SubElement(one, "{urn:one}text").text = " a & b < c > d 'e' \u00e9 \u2713 \U0001f600 "
        one.append(ET.Comment(" a comment & <its> text "))
        two = ET.SubElement(one, "{urn:two}two")
        ET.SubElement(two, "{urn:two}leaf").text = "a\r\nb\rc\nd"
        two.tail = "after"
        ET.SubElement(two, "{urn:one}back").text = "1"
        plain = ET.SubElement(root, "plain", xmlns="urn:plain")
        ET.SubElement(plain, "leaf", {"b": "x & <y>", "a": "1"}).text = "v"
        three = ET.SubElement(plain, "{urn:three}three")
        ET.SubElement(three, "{urn:two}leaf")
        return root

    def test_every_shape(self, monkeypatch: pytest.MonkeyPatch) -> None:
        root = self._every_shape()
        text = X.xml_text(root, _PREFIXES)
        assert _read_alike(_as_minidom_writes_it(root, _PREFIXES, monkeypatch)) == text
        assert '<one xmlns="urn:one" xmlns:two="urn:two">' in text
        assert '<three:three xmlns:three="urn:three" xmlns:two="urn:two">' in text

    def test_a_run_of_any_length(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The text is joined and read a run at a time, whatever a run is."""
        root = self._every_shape()
        whole = X.xml_text(root, _PREFIXES)
        for run in (0, 1, 2, 3, 7):
            monkeypatch.setattr(X, "_RUN", run)
            assert X.xml_text(root, _PREFIXES) == whole

    def test_the_check_can_fail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        root = self._every_shape()
        wanted = _as_minidom_writes_it(root, _PREFIXES, monkeypatch)
        assert X.xml_text(root, {**_PREFIXES, "urn:two": "other"}) != wanted

    @pytest.mark.parametrize("bad", ["a control character", "a comment"])
    def test_text_that_is_not_xml_is_an_error(self, bad: str) -> None:
        root = ET.Element("{urn:one}r")
        if bad == "a comment":
            root.append(ET.Comment("a -- b"))
        else:
            ET.SubElement(root, "{urn:one}v").text = "a\x01b"
        with pytest.raises(ExpatError):
            X.xml_text(root, _PREFIXES)

    @_every_input
    def test_every_committed_input_onto_netconf(
        self, codec: str, path: Path, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        roots: list[tuple[ET.Element, dict[str, str]]] = []
        written = X.xml_text

        def keep(root: ET.Element, prefixes: dict[str, str]) -> str:
            roots.append((root, prefixes))
            return written(root, prefixes)

        monkeypatch.setattr(X, "xml_text", keep)
        # The elements as they are made: a record is kept as its text.
        monkeypatch.setattr(X, "_hold", lambda element, pieces: None)
        tree = _tree(codec, path)
        text = get_codec("cisco_iosxe").render(tree)
        ((root, prefixes),) = roots
        assert _read_alike(_as_minidom_writes_it(root, prefixes, monkeypatch)) == text
        monkeypatch.undo()
        assert get_codec("cisco_iosxe").render(tree) == text


def _under(text: int | None = None, seconds: float | None = None) -> L.Limits:
    return replace(L.UNLIMITED, name="brief", text=text, seconds=seconds)


@pytest.mark.parametrize("target", XML_CODECS)
@_every_input
def test_an_output_as_long_as_the_limit_is_written(codec: str, path: Path, target: str) -> None:
    """What is counted ahead is never more than what is written, on any
    committed input: an output that fits is not refused, and one that is
    a character too long is."""
    tree = _tree(codec, path)
    whole = get_codec(target).render(tree)
    with L.limits_scope(_under(text=len(whole))):
        assert get_codec(target).render(tree) == whole
    with L.limits_scope(_under(text=len(whole) - 1)), pytest.raises(L.LimitExceeded) as caught:
        get_codec(target).render(tree)
    assert caught.value.kind == "text"


@pytest.mark.parametrize("target", XML_CODECS)
def test_a_value_that_held_line_breaks_is_not_counted_too_high(target: str) -> None:
    """The text is written without its blank lines, and what is counted
    ahead has them.  No value brings one: each run of line breaks, of
    every character a line ends at, is a space before a renderer sees
    it, and a tree that still holds one is refused."""
    blank = "a" + "".join(f"{end}{end} {end}b" for end in LINE_BREAKS) + "\r\n\r\nc"
    held = CanonicalIntent(interfaces=[
        CanonicalInterface(name=f"Ethernet1/{n}", description=blank) for n in range(1, 4)
    ])
    with pytest.raises(RenderError):
        get_codec(target).render(held)
    assert one_line_each(held)
    whole = get_codec(target).render(held)
    assert " b" in whole and not set(LINE_BREAKS) - {"\n"} & set(whole)
    assert all(line.strip() for line in whole.splitlines())
    with L.limits_scope(_under(text=len(whole))):
        assert get_codec(target).render(held) == whole


N = 400


def _ports(**fields: Callable[[int], object]) -> CanonicalIntent:
    return CanonicalIntent(interfaces=[
        CanonicalInterface(name=f"Ethernet1/{n}", **{k: make(n) for k, make in fields.items()})
        for n in range(1, N + 1)
    ])


def _one_port(**fields: object) -> CanonicalIntent:
    return CanonicalIntent(interfaces=[CanonicalInterface(name="Ethernet1/1", **fields)])


_V4 = [CanonicalIPv4Address(ip=f"10.0.{n // 250}.{n % 250 + 1}", prefix_length=24) for n in range(N)]
_V6 = [CanonicalIPv6Address(ip=f"2001:db8::{n + 1:x}", prefix_length=64) for n in range(N)]
_VIPS = [a.ip for a in _V4]

#: Each list of the tree that a renderer writes a record of for each
#: entry: (target, what) -> a tree with N entries.
LISTS: dict[tuple[str, str], CanonicalIntent] = {
    ("cisco_iosxe", "interfaces"): _ports(description=lambda n: f"port {n}"),
    ("cisco_iosxe", "sub-interfaces"): CanonicalIntent(interfaces=[
        CanonicalInterface(name=f"Ethernet1/1.{n}", dot1q_vlan=n) for n in range(1, N + 1)
    ]),
    ("cisco_iosxe", "IPv4 addresses"): _one_port(ipv4_addresses=_V4),
    ("cisco_iosxe", "IPv6 addresses"): _one_port(ipv6_addresses=_V6),
    ("cisco_iosxe", "VRRP groups"): _one_port(ipv4_addresses=_V4[:1], vrrp_groups=[
        CanonicalVRRPGroup(group_id=n % 255 + 1, mode="vrrp", virtual_ips=_VIPS[n:n + 1])
        for n in range(N)
    ]),
    ("cisco_iosxe", "virtual addresses"): _one_port(ipv4_addresses=_V4[:1], vrrp_groups=[
        CanonicalVRRPGroup(group_id=1, mode="vrrp", virtual_ips=_VIPS),
    ]),
    ("cisco_iosxe", "tracked interfaces"): _one_port(ipv4_addresses=_V4[:1], vrrp_groups=[
        CanonicalVRRPGroup(
            group_id=1, mode="vrrp", virtual_ips=_VIPS[:1],
            track_interfaces=[f"Ethernet1/{n}" for n in range(N)],
        ),
    ]),
    ("cisco_iosxe", "groups not written"): _one_port(vrrp_groups=[
        CanonicalVRRPGroup(group_id=n, mode="hsrp", virtual_ips=["10.0.0.1"]) for n in range(N)
    ]),
    ("cisco_iosxe", "communities"): CanonicalIntent(snmp=CanonicalSNMP(
        communities=[CanonicalSNMPCommunity(community=f"name{n}") for n in range(N)],
    )),
    ("cisco_iosxe", "trap hosts"): CanonicalIntent(snmp=CanonicalSNMP(
        communities=[CanonicalSNMPCommunity(community="name")],
        trap_hosts=[CanonicalSNMPTrapHost(address=a, community="name") for a in _VIPS],
    )),
    ("cisco_iosxe", "trap hosts not written"): CanonicalIntent(snmp=CanonicalSNMP(
        trap_hosts=[CanonicalSNMPTrapHost(address=a, v3_user="u", security_level="priv") for a in _VIPS],
    )),
    ("opnsense", "interfaces"): _ports(description=lambda n: f"port {n}"),
    ("opnsense", "VLANs"): CanonicalIntent(
        vlans=[CanonicalVlan(id=n, name=f"v{n}") for n in range(1, N + 1)],
    ),
    ("opnsense", "VLAN devices"): CanonicalIntent(interfaces=[
        CanonicalInterface(name=f"em0.{n}", dot1q_vlan=n) for n in range(1, N + 1)
    ]),
    ("opnsense", "name servers"): CanonicalIntent(dns_servers=_VIPS),
    ("opnsense", "time servers not written"): CanonicalIntent(
        ntp_servers=[f"no host {n}" for n in range(N)],
    ),
    ("opnsense", "RADIUS servers"): CanonicalIntent(
        radius_servers=[CanonicalRADIUSServer(host=a, key="fakekey") for a in _VIPS],
    ),
    ("opnsense", "users"): CanonicalIntent(
        local_users=[CanonicalLocalUser(name=f"user{n}") for n in range(N)],
    ),
    ("opnsense", "LAGs"): CanonicalIntent(
        lags=[CanonicalLAG(name=f"lagg{n}", members=[f"em{n}"]) for n in range(N)],
    ),
    ("opnsense", "DHCP pools"): CanonicalIntent(dhcp_servers=[
        CanonicalDHCPPool(network=f"10.{n // 250}.{n % 250}.0/24", interface=f"em{n}")
        for n in range(N)
    ]),
    ("opnsense", "routes"): CanonicalIntent(static_routes=[
        CanonicalStaticRoute(destination=f"10.{n // 250}.{n % 250}.0/24", gateway="192.0.2.1")
        for n in range(N)
    ]),
    ("opnsense", "gateways"): CanonicalIntent(static_routes=[
        CanonicalStaticRoute(destination=f"10.{n // 250}.{n % 250}.0/24", gateway=a)
        for n, a in enumerate(_VIPS)
    ]),
    ("opnsense", "virtual addresses"): _one_port(ipv4_addresses=_V4[:1], vrrp_groups=[
        CanonicalVRRPGroup(group_id=n % 255 + 1, mode="carp", virtual_ips=_VIPS[n:n + 1])
        for n in range(N)
    ]),
    ("opnsense", "trap hosts"): CanonicalIntent(snmp=CanonicalSNMP(
        trap_hosts=[CanonicalSNMPTrapHost(address=a, community="name") for a in _VIPS],
    )),
}


class _Clock:
    now = 0.0

    def monotonic(self) -> float:
        return self.now


@pytest.mark.parametrize(("target", "what"), LISTS, ids=[" ".join(key) for key in LISTS])
class TestCountedWhileItIsBuilt:
    @pytest.fixture(autouse=True)
    def _never_written(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The renderer stops before a line of the output is written."""
        def written(*args: object) -> str:
            raise AssertionError("the output was built to its end")

        monkeypatch.setattr(X.expat, "ParserCreate", written)

    @staticmethod
    def _counts(monkeypatch: pytest.MonkeyPatch, then: Callable[[int], None]) -> list[int]:
        counted, real = [], L.text_ahead

        def keep(n: int) -> None:
            counted.append(n)
            then(len(counted))
            real(n)

        monkeypatch.setattr(L, "text_ahead", keep)
        return counted

    def test_a_small_limit_stops_it(
        self, target: str, what: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        counted = self._counts(monkeypatch, lambda n: None)
        with L.limits_scope(_under(text=3_000)), pytest.raises(L.LimitExceeded) as caught:
            get_codec(target).render(LISTS[target, what])
        assert caught.value.kind == "text" and not caught.value.exact
        assert caught.value.asked > 3_000 >= sum(counted[:-1])
        assert len(counted) < N / 4

    def test_a_passed_deadline_stops_it(
        self, target: str, what: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        clock = _Clock()

        def third(n: int) -> None:
            if n == 3:
                clock.now = 11.0

        monkeypatch.setattr(L, "time", clock)
        counted = self._counts(monkeypatch, third)
        with L.limits_scope(_under(seconds=10.0)), pytest.raises(L.LimitExceeded) as caught:
            get_codec(target).render(LISTS[target, what])
        assert caught.value.kind == "seconds"
        assert len(counted) == 3


def test_a_deadline_that_passes_while_the_text_is_written_stops_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, runs, real = _Clock(), [], L.written_so_far

    def late(length: int) -> None:
        runs.append(length)
        clock.now = 11.0
        real(length)

    monkeypatch.setattr(L, "time", clock)
    monkeypatch.setattr(L, "written_so_far", late)
    monkeypatch.setattr(X, "_RUN", 50)
    with L.limits_scope(_under(seconds=10.0)), pytest.raises(L.LimitExceeded) as caught:
        get_codec("cisco_iosxe").render(LISTS["cisco_iosxe", "interfaces"])
    assert caught.value.kind == "seconds" and len(runs) == 1


def _elements(target: str, tree: CanonicalIntent, monkeypatch: pytest.MonkeyPatch) -> tuple[int, str]:
    """How many elements the output is written from, and the output."""
    found: list[int] = []
    module = X if target == "cisco_iosxe" else OPNSENSE
    written = X.xml_text

    def count(root: ET.Element, *prefixes: dict[str, str]) -> str:
        found.append(sum(1 for _ in root.iter()))
        return written(root, *prefixes)

    with monkeypatch.context() as patch:
        patch.setattr(module, "xml_text", count)
        text = get_codec(target).render(tree)
    (n,) = found
    return n, text


@pytest.mark.parametrize(("target", "what"), LISTS, ids=[" ".join(key) for key in LISTS])
def test_a_record_is_kept_as_its_text(
    target: str, what: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At most an element for each record, and one for the gateway of a
    route, and the same output as from every element."""
    tree = LISTS[target, what]
    n, text = _elements(target, tree, monkeypatch)
    monkeypatch.setattr(X, "_hold", lambda element, pieces: None)
    every, wanted = _elements(target, tree, monkeypatch)
    assert text == wanted
    assert n < 2.1 * N + 20 and n <= every


@pytest.mark.parametrize("target", XML_CODECS)
class TestWhatAValueHolds:
    """A record kept as its text went through the same escapes as one
    that is written from its elements."""

    @pytest.mark.parametrize("what", WRITTEN)
    def test_it_is_escaped_as_before(
        self, target: str, what: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        value = WRITTEN[what]
        roots: list[tuple[ET.Element, dict[str, str]]] = []
        written = X.xml_text

        def keep(root: ET.Element, prefixes: dict[str, str] = {}) -> str:  # noqa: B006
            roots.append((root, prefixes))
            return written(root, prefixes)

        n, text = _elements(target, _holding(value), monkeypatch)
        with monkeypatch.context() as patch:
            patch.setattr(X, "_hold", lambda element, pieces: None)
            patch.setattr(X if target == "cisco_iosxe" else OPNSENSE, "xml_text", keep)
            assert get_codec(target).render(_holding(value)) == text
        ((root, prefixes),) = roots
        assert n < sum(1 for _ in root.iter())
        wanted = _as_minidom_writes_it(root, prefixes, monkeypatch)
        assert _read_alike(text) == _read_alike(wanted)
        # Two descriptions and a name, each whole.
        texts = [e.text for e in ET.fromstring(text).iter()]
        assert texts.count(value) >= 3

    @pytest.mark.parametrize("what", REFUSED)
    def test_it_is_refused_as_before(
        self, target: str, what: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        with pytest.raises((RenderError, ExpatError, UnicodeEncodeError)) as caught:
            get_codec(target).render(_holding(REFUSED[what]))
        monkeypatch.setattr(X, "_hold", lambda element, pieces: None)
        with pytest.raises(type(caught.value)) as wanted:
            get_codec(target).render(_holding(REFUSED[what]))
        assert str(caught.value) == str(wanted.value)


class TestSettled:
    @pytest.mark.parametrize("what", [*WRITTEN, "a line break", "a tab"])
    def test_an_attribute(self, what: str) -> None:
        """No renderer writes a value of a config in an attribute; one
        that did would have it escaped."""
        value = {"a line break": "a\nb\rc", "a tab": "a\tb", **WRITTEN}[what]

        def make() -> ET.Element:
            root = ET.Element("r")
            ET.SubElement(ET.SubElement(root, "record", {"a": value}), "v", {"b": value}).text = "1"
            return root

        root = make()
        X.settle(root[0], 1)
        assert len(root[0]) == 0
        text = X.xml_text(root)
        assert text == X.xml_text(make())
        record = ET.fromstring(text)[0]
        assert record.get("a") == value and record[0].get("b") == value

    def test_every_shape(self) -> None:
        """Whichever elements of a document are kept as text, one inside
        another too, the document is the same."""
        make = TestHeldToMinidom._every_shape
        wanted = X.xml_text(make(), _PREFIXES)
        paths = [(0, 4), (0, 4, 0), (0, 4, 1), (0, 0), (0, 2), (0, 3), (1, 0)]
        for chosen in range(1, 1 << len(paths)):
            root = make()
            # The inner ones first, as a renderer has them.
            for path in sorted((p for i, p in enumerate(paths) if chosen >> i & 1), key=len, reverse=True):
                element = root
                for step in path:
                    element = element[step]
                X.settle(element, len(path), _PREFIXES)
            assert X.xml_text(root, _PREFIXES) == wanted

    def test_it_is_one_element_with_no_children(self) -> None:
        root = TestHeldToMinidom._every_shape()
        two = root[0][4]
        assert len(two) == 2
        X.settle(two, 2, _PREFIXES)
        assert len(two) == 0 and two.tail == "after"
        assert (two.text or "").startswith("    <two:two>")

    def test_a_long_record_keeps_its_element(self) -> None:
        """Its parts are kept as text, and joined they would be there twice."""
        for length, kept in ((X._RECORD_MAX - 100, 0), (X._RECORD_MAX, 1)):
            root = ET.Element("r")
            ET.SubElement(ET.SubElement(root, "record"), "v").text = "x" * length
            X.settle(root[0], 1)
            assert len(root[0]) == kept
            assert X.xml_text(root) == f"<r>\n  <record>\n    <v>{'x' * length}</v>\n  </record>\n</r>\n"

    def test_it_is_written_once(self) -> None:
        """A second writing is an error, not an output with a part missing."""
        root = ET.Element("r")
        ET.SubElement(ET.SubElement(root, "record"), "v").text = "1"
        X.settle(root[0], 1)
        assert "<v>1</v>" in X.xml_text(root)
        with pytest.raises(TypeError):
            X.xml_text(root)


def _made() -> dict[str, CanonicalIntent]:
    """Trees that write into one element more than once, or in another
    order than the tree's."""
    def port(name: str, n: int, **more: object) -> CanonicalInterface:
        return CanonicalInterface(name=name, description=f"d{n}", ipv4_addresses=[_V4[n]], **more)

    def group(n: int, mode: str = "vrrp") -> CanonicalVRRPGroup:
        return CanonicalVRRPGroup(group_id=n, mode=mode, virtual_ips=[_VIPS[n]])

    def route(to: str, by: str, **more: object) -> CanonicalStaticRoute:
        return CanonicalStaticRoute(destination=to, gateway=by, **more)

    return {
        "units before, after and without their port": CanonicalIntent(interfaces=[
            port("Ethernet1/1.5", 1, dot1q_vlan=5), port("Ethernet1/1", 2),
            port("Ethernet1/2.7", 3, dot1q_vlan=7), port("irb.9", 4), port("Ethernet1/1.6", 5, dot1q_vlan=6),
            port("irb.9", 6), port("Ethernet1/2.8", 7, dot1q_vlan=8, dot1q_inner_vlan=9),
        ]),
        "one name twice": CanonicalIntent(interfaces=[
            port("Ethernet1/1", 1), port("Ethernet1/2", 2), port("Ethernet1/1", 3),
        ]),
        "groups on a port and on its unit": CanonicalIntent(interfaces=[
            port("Ethernet1/1", 1, vrrp_groups=[group(1), group(2, "hsrp"), group(3)]),
            port("Ethernet1/1.5", 2, dot1q_vlan=5, vrrp_groups=[group(4), group(5, "carp")]),
        ]),
        "a unit of two tags on a device of one": CanonicalIntent(
            vlans=[CanonicalVlan(id=5, name="five"), CanonicalVlan(id=6, name="six")],
            interfaces=[
                port("em0.100", 1, dot1q_vlan=5, dot1q_inner_vlan=7), port("em0.5", 2, dot1q_vlan=5),
                port("em0.200", 3, dot1q_vlan=6, dot1q_inner_vlan=8),
                port("em1.300", 4, dot1q_vlan=6, dot1q_inner_vlan=8),
            ],
        ),
        "the default route after and before others": CanonicalIntent(static_routes=[
            route("10.1.0.0/16", "192.0.2.1"), route("10.2.0.0/16", "192.0.2.2"),
            route("0.0.0.0/0", "192.0.2.1", description="out"), route("10.3.0.0/16", "192.0.2.1"),
            route("::/0", "2001:db8::1"),
        ]),
        "LAGs whose members hold something": CanonicalIntent(
            lags=[CanonicalLAG(name=f"lagg{n}", members=[f"em{n}"]) for n in range(3)],
            interfaces=[port(f"em{n}", n) for n in range(3)],
        ),
    }


@pytest.mark.parametrize("target", XML_CODECS)
@pytest.mark.parametrize("what", _made())
def test_a_record_written_in_parts_is_whole(
    what: str, target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = _made()[what]
    n, text = _elements(target, tree, monkeypatch)
    monkeypatch.setattr(X, "_hold", lambda element, pieces: None)
    every, wanted = _elements(target, tree, monkeypatch)
    assert text == wanted
    # This codec writes no route.
    assert n < every or (target == "cisco_iosxe" and not tree.interfaces)


def test_the_device_a_unit_of_two_tags_rides_on_says_802_1q() -> None:
    text = get_codec("opnsense").render(_made()["a unit of two tags on a device of one"])
    protos = {v.findtext("vlanif"): v.findtext("proto") for v in ET.fromstring(text).iter("vlan")}
    assert protos == {
        "em0.5": "802.1q", "em0.100": "",
        "em0_vlan6": "802.1q", "em0.200": "",
        "em1_vlan6": "802.1q", "em1.300": "",
        "lan_vlan6": "",
    }


def test_no_stage_no_count() -> None:
    """Outside a render the writer counts nothing and refuses nothing."""
    root = ET.Element("r")
    ET.SubElement(root, "v").text = "x" * 100
    with L.limits_scope(_under(text=10)):
        X.count_ahead(root, 0)
        assert len(X.xml_text(root)) > 100
