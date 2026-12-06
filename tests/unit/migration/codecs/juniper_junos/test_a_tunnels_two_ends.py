"""A Junos tunnel's two ends are read and written.

A Junos ``gr-`` (GRE) or ``ip-`` (IP-IP) tunnel states its ends in its
unit's ``tunnel`` block: ``source <address>`` and ``destination
<address>``.  Juniper's ``tunnel (Interfaces)`` statement page says the
two "support IPv4 addresses", and its GRE page puts IPv6 ones at the
same level on MX routers from 17.3R1.  Up to 0.8.1 the parser read no
``tunnel`` line and said nothing: a GRE tunnel came out with no ends on
every target, in jobs that said ``completed``; and the renderer wrote
neither end (the matrix listed both unsupported).  The parser reads
them now, every other statement of the block is a row by its name, and
the renderer writes them back under a ``gr-`` or ``ip-`` device.  A
source that is an interface (which the statement page says may stand
for the address, and shows no line of) and a destination that is a
host name are a row onto the tree and a review line onto Junos; so is a
tunnel written under a name that is not a tunnel device's.

The IOS-XE, EOS, IOS XR and NX-OS side of the same fields is pinned in
``tests/unit/migration/codecs/cisco_iosxe_cli/test_a_tunnels_two_ends.py``
and beside it.  Each check here is also handed the defect it is for.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

JUNOS = "juniper_junos"
IOS = "cisco_iosxe_cli"

#: The paths of the ends this codec writes.
_PATHS = (
    "/interfaces/interface/tunnel-source-address",
    "/interfaces/interface/tunnel-destination",
)

_TUNNELS = """set system host-name r1
set interfaces lo0 unit 0 family inet address 192.0.2.1/32
set interfaces gr-0/0/0 unit 0 tunnel source 192.0.2.1
set interfaces gr-0/0/0 unit 0 tunnel destination 198.51.100.7
set interfaces gr-0/0/0 unit 0 family inet address 10.9.0.1/30
set interfaces gr-0/0/0 unit 5 tunnel source 2001:db8::1
set interfaces gr-0/0/0 unit 5 tunnel destination 2001:db8::7
set interfaces gr-0/0/0 unit 5 family inet address 10.9.5.1/30
set interfaces ip-0/0/1 unit 0 tunnel source 192.0.2.1
set interfaces ip-0/0/1 unit 0 tunnel destination 198.51.100.9
set interfaces ip-0/0/1 unit 0 family inet address 10.9.1.1/30
"""

#: What each tunnel of :data:`_TUNNELS` states, typed by hand: type,
#: source address, destination.
_STATED = {
    "gr-0/0/0": ("gre", "192.0.2.1", "198.51.100.7"),
    "gr-0/0/0.5": ("gre", "2001:db8::1", "2001:db8::7"),
    "ip-0/0/1": ("ipip", "192.0.2.1", "198.51.100.9"),
}

#: The tunnel lines of the output, typed by hand, in order.
_LINES = [
    "set interfaces gr-0/0/0 unit 0 tunnel source 192.0.2.1",
    "set interfaces gr-0/0/0 unit 0 tunnel destination 198.51.100.7",
    "set interfaces gr-0/0/0 unit 5 tunnel source 2001:db8::1",
    "set interfaces gr-0/0/0 unit 5 tunnel destination 2001:db8::7",
    "set interfaces ip-0/0/1 unit 0 tunnel source 192.0.2.1",
    "set interfaces ip-0/0/1 unit 0 tunnel destination 198.51.100.9",
]

#: The first tunnel of :data:`_TUNNELS` as the device prints it.
_AS_PRINTED = """system {
    host-name r1;
}
interfaces {
    gr-0/0/0 {
        unit 0 {
            tunnel {
                source 192.0.2.1;
                destination 198.51.100.7;
            }
            family inet {
                address 10.9.0.1/30;
            }
        }
    }
}
"""


def _one_tunnel(*statements: str) -> str:
    body = "".join(
        f"set interfaces gr-0/0/0 unit 0 {statement}\n" for statement in statements
    )
    return (
        "set system host-name r1\n"
        "set interfaces gr-0/0/0 unit 0 family inet address 10.9.0.1/30\n"
        f"{body}"
    )


def _tunnels(tree) -> dict[str, tuple[str, str, str]]:
    return {
        iface.name: (
            iface.tunnel_type,
            iface.tunnel_source_address,
            iface.tunnel_destination,
        )
        for iface in tree.interfaces
        if iface.name.startswith(("gr-", "ip-"))
    }


def _rows(tree) -> list[str]:
    return [row for row in tree.dropped_tier3_sections if "tunnel" in row]


def _round_trip_problems(codec, text: str) -> list[str]:
    """What a parse, a render and a parse again lose of the ends, and
    the tunnel lines of the output that are not the ones typed above."""
    rendered = codec.render(codec.parse(text))
    back = _tunnels(codec.parse(rendered))
    problems = [
        f"{name}: {stated} came back as {back.get(name)}"
        for name, stated in _STATED.items()
        if back.get(name) != stated
    ]
    written = [line for line in rendered.splitlines() if " tunnel " in line]
    if written != _LINES:
        problems.append(f"the tunnel lines are {written}, not {_LINES}")
    return problems


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------


class TestTheParser:
    def test_every_tunnel_of_the_config(self) -> None:
        tree = get_codec(JUNOS).parse(_TUNNELS)
        assert _tunnels(tree) == _STATED
        assert _rows(tree) == []

    def test_the_form_the_device_prints(self) -> None:
        tree = get_codec(JUNOS).parse(_AS_PRINTED)
        assert _tunnels(tree) == {"gr-0/0/0": _STATED["gr-0/0/0"]}
        assert _rows(tree) == []

    @pytest.mark.parametrize(("statement", "label"), [
        ("tunnel key 5", "tunnel key -- the tree has no form for it"),
        ("tunnel ttl 64", "tunnel ttl -- the tree has no form for it"),
        (
            "tunnel routing-instance destination blue",
            "tunnel routing-instance -- the tree has no form for it",
        ),
        ("tunnel allow-fragmentation", "tunnel allow-fragmentation -- the tree has no form for it"),
        (
            "tunnel source lo0.0",
            "tunnel source that is not an address -- the parser reads an address there",
        ),
        (
            "tunnel destination vpn.example.test",
            "tunnel destination that is not an address -- the parser reads an address there",
        ),
        ("tunnel source 192.0.2.1 extra", "a tunnel statement of another kind -- not read"),
        ("tunnel destination", "a tunnel statement of another kind -- not read"),
        ("tunnel keepalive 10", "a tunnel statement of another kind -- not read"),
    ])
    def test_a_statement_not_read_is_said(self, statement: str, label: str) -> None:
        tree = get_codec(JUNOS).parse(_one_tunnel(statement))
        assert _tunnels(tree) == {"gr-0/0/0": ("gre", "", "")}
        # Named once, though a line of unit 0 is read twice.
        assert _rows(tree) == [
            f"interfaces gr-0/0/0: {label}, so the tunnel is translated without it",
        ]

    def test_a_row_names_a_few_and_counts_them_all(self) -> None:
        text = "set system host-name r1\n" + "".join(
            f"set interfaces gr-0/0/{n} unit 0 tunnel key 5\n" for n in range(5)
        )
        assert _rows(get_codec(JUNOS).parse(text)) == [
            "interfaces gr-0/0/0, gr-0/0/1, gr-0/0/2 and 2 more: tunnel key -- "
            "the tree has no form for it, so the tunnel is translated without it",
        ]

    def test_a_row_shows_no_value(self) -> None:
        tree = get_codec(JUNOS).parse(_one_tunnel(
            "tunnel s3cretword 1", "tunnel key 98765", "tunnel source s3cr3t.host",
        ))
        for word in ("s3cretword", "98765", "s3cr3t"):
            assert all(word not in row for row in tree.dropped_tier3_sections)

    def test_a_unit_above_0_is_its_own(self) -> None:
        tree = get_codec(JUNOS).parse(_one_tunnel().replace(
            "unit 0 family", "unit 5 family",
        ) + "set interfaces gr-0/0/0 unit 5 tunnel destination 198.51.100.1\n")
        assert _tunnels(tree)["gr-0/0/0.5"] == ("gre", "", "198.51.100.1")
        assert _tunnels(tree).get("gr-0/0/0", ("gre", "", ""))[2] == ""


# ---------------------------------------------------------------------------
# Junos onto Junos
# ---------------------------------------------------------------------------


class TestOntoItself:
    def test_the_round_trip(self) -> None:
        assert _round_trip_problems(get_codec(JUNOS), _TUNNELS) == []

    def test_the_job(self) -> None:
        junos = get_codec(JUNOS)
        job = run_plan_with_checked_names(junos, junos, _TUNNELS, port_rename_map={})
        assert job.status == MigrationJobStatus.completed
        assert _tunnels(junos.parse(job.rendered)) == _STATED
        assert set(_PATHS) <= set(job.validation.supported_paths)
        assert "review:" not in job.rendered


# ---------------------------------------------------------------------------
# From IOS-XE
# ---------------------------------------------------------------------------

_IOS = """hostname sw
!
interface Loopback0
 ip address 192.0.2.1 255.255.255.255
!
interface Tunnel0
 ip address 10.9.0.1 255.255.255.252
 tunnel source 192.0.2.1
 tunnel destination 198.51.100.7
!
interface Tunnel1
 ip address 10.9.1.1 255.255.255.252
 tunnel source Loopback0
 tunnel destination 198.51.100.8
!
interface Tunnel2
 ip address 10.9.2.1 255.255.255.252
 tunnel source 192.0.2.1
 tunnel destination vpn.example.test
!
end
"""

#: Each tunnel of :data:`_IOS` on a tunnel device of Junos.
_ONTO_TUNNEL_DEVICES = {
    "Loopback0": "lo0",
    "Tunnel0": "gr-0/0/0",
    "Tunnel1": "gr-0/0/1",
    "Tunnel2": "gr-0/0/2",
}

#: The review lines of the output, typed by hand, by the unit each is
#: for.
_SAID = {
    "gr-0/0/1 unit 0": (
        "# review: the tunnel's source is lo0, and this codec writes a "
        "source address only: the tunnel is written without it"
    ),
    "gr-0/0/2 unit 0": (
        "# review: the tunnel's destination is vpn.example.test, and Junos "
        "takes an address: the tunnel is written without it"
    ),
}


class TestFromIOS:
    def _job(self, port_map: dict[str, str]):
        return run_plan_with_checked_names(
            get_codec(IOS), get_codec(JUNOS), _IOS, port_rename_map=port_map,
        )

    def test_the_ends(self) -> None:
        job = self._job(_ONTO_TUNNEL_DEVICES)
        ends = _tunnels(get_codec(JUNOS).parse(job.rendered))
        assert {name: end[1:] for name, end in ends.items()} == {
            "gr-0/0/0": ("192.0.2.1", "198.51.100.7"),
            "gr-0/0/1": ("", "198.51.100.8"),
            "gr-0/0/2": ("192.0.2.1", ""),
        }

    def test_what_is_not_written_is_a_review_line(self) -> None:
        job = self._job(_ONTO_TUNNEL_DEVICES)
        assert job.status == MigrationJobStatus.partial
        assert [line for line in job.rendered.splitlines() if "review:" in line] == list(
            _SAID.values(),
        )
        for unit, line in _SAID.items():
            why = line.split("review: ", 1)[1]
            assert f"Review: interface {unit} -- {why}." in job.warnings

    def test_a_tunnel_kept_under_its_own_name(self) -> None:
        job = self._job({name: name for name in ("Tunnel0", "Tunnel1", "Tunnel2")})
        assert job.status == MigrationJobStatus.partial
        assert [line for line in job.rendered.splitlines() if " tunnel " in line] == []
        assert [line for line in job.rendered.splitlines() if "review:" in line] == [
            f"# review: Tunnel{n} unit 0 is a tunnel, and Junos states a "
            f"tunnel's ends under a gr- or ip- interface only: its ends are "
            f"not written"
            for n in range(3)
        ]


# ---------------------------------------------------------------------------
# From Junos onto IOS-XE, which writes the ends too
# ---------------------------------------------------------------------------


class TestOntoIOS:
    def test_the_ends(self) -> None:
        job = run_plan_with_checked_names(
            get_codec(JUNOS), get_codec(IOS), _TUNNELS, port_rename_map={},
        )
        tree = get_codec(IOS).parse(job.rendered)
        ends = {
            (iface.tunnel_source_address, iface.tunnel_destination)
            for iface in tree.interfaces
            if iface.tunnel_destination
        }
        assert ends == {stated[1:] for stated in _STATED.values()}


# ---------------------------------------------------------------------------
# Each check is handed the defect it is for
# ---------------------------------------------------------------------------


class TestTheChecksCanFail:
    def test_a_parser_that_reads_no_tunnel_statement(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(junos_parse, "_read_tunnel_statement", lambda *_args: None)
        assert _tunnels(get_codec(JUNOS).parse(_TUNNELS)) != _STATED

    def test_a_parser_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(junos_parse, "_tunnel_rows", lambda _found: [])
        assert _rows(get_codec(JUNOS).parse(_one_tunnel("tunnel key 5"))) == []

    def test_a_renderer_that_writes_no_destination(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        junos = get_codec(JUNOS)
        real = junos.render

        def without(tree, *args, **kwargs):
            return "\n".join(
                line for line in real(tree, *args, **kwargs).splitlines()
                if " tunnel destination " not in line
            )

        monkeypatch.setattr(junos, "render", without)
        assert _round_trip_problems(junos, _TUNNELS) != []
