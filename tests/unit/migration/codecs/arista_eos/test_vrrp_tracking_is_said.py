"""What an EOS VRRP group tracks is read, and what is not is said.

Arista's AVD writes a group's tracking as ``vrrp <id> tracked-object
<object> decrement <n>`` (or ``shutdown``) under the interface, and the
object as ``track <object> interface <name> line-protocol`` in column 0.
The tree records which interface a group tracks and by how much (a
decrement of 1 through 255), and has no form for a group that gives up
when the object goes down.  Up to 0.8.2 the parser read ``vrrp <id>
track <interface>`` only: the decrement was dropped, a
``tracked-object`` line was not read, every other ``vrrp`` statement
(a ``shutdown``, a version) was eaten, and nothing said so.
Now the object is resolved to its interface, the decrement is held,
and each of the others is named in a row of the job.  The ``track``
line of an object that is translated so is no row; one that defines an
object no group tracks, or that has a line under it, is.  The rows are
typed by hand.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.arista_eos import parse as eos_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

EOS = "arista_eos"
_T1 = "track T1 interface Ethernet1 line-protocol"

_DECREMENT = (
    "interface vrrp track ... decrement: 1 group(s) (Vlan30 vrrp 10) track "
    "by a decrement that is not 1 through 255: what is tracked is "
    "translated, the decrement is not"
)
_SHUTDOWN = (
    "interface vrrp tracked-object ... shutdown: 1 group(s) (Vlan30 vrrp "
    "10) give the group up when the object goes down, which the tree has "
    "no form for: the tracking is not translated"
)
_OBJECT = (
    "interface vrrp tracked-object: 1 group(s) (Vlan30 vrrp 10) name an "
    "object that tracks no interface's line protocol, or one the config "
    "does not define: the tracking is not translated"
)
_OTHER = (
    "interface vrrp of another kind: 1 group(s) (Vlan30 vrrp 10) state a "
    "vrrp statement this parser does not read: it is not translated"
)


def _config(*lines: str, objects: tuple[str, ...] = (_T1,)) -> str:
    return "\n".join([
        "hostname s1",
        *objects,
        "interface Ethernet1",
        "   no switchport",
        "   ip address 10.0.1.1/24",
        "interface Vlan30",
        "   ip address 10.0.30.1/24",
        "   vrrp 10 ipv4 10.0.30.254",
        *(f"   {line}" for line in lines),
        "!",
        "",
    ])


def _read(text: str) -> tuple[list[str], dict[str, int], list[str]]:
    """Group 10's tracked interfaces, their decrements and the
    ``vrrp`` rows."""
    tree = get_codec(EOS).parse(text)
    vlan30 = next(i for i in tree.interfaces if i.name == "Vlan30")
    group = next(g for g in vlan30.vrrp_groups if g.group_id == 10)
    rows = [r for r in tree.dropped_tier3_sections if r.startswith("interface vrrp ")]
    return group.track_interfaces, group.track_decrements, rows


class TestTheParser:
    @pytest.mark.parametrize(("lines", "objects", "tracked", "costs", "rows"), [
        (
            ["vrrp 10 tracked-object T1 decrement 20"], (_T1,),
            ["Ethernet1"], {"Ethernet1": 20}, [],
        ),
        (["vrrp 10 tracked-object T1"], (_T1,), ["Ethernet1"], {}, []),
        (["vrrp 10 tracked-object T1 shutdown"], (_T1,), [], {}, [_SHUTDOWN]),
        (["vrrp 10 tracked-object T2 decrement 20"], (_T1,), [], {}, [_OBJECT]),
        (["vrrp 10 tracked-object T1 decrement 20"], (), [], {}, [_OBJECT]),
        (
            ["vrrp 10 tracked-object T1"],
            ("track T1 interface Ethernet2 line-protocol", _T1),
            ["Ethernet1"],
            {},
            [],
        ),
        (["vrrp 10 tracked-object T1 decrement twenty"], (_T1,), [], {}, [_OTHER]),
        (["vrrp 10 tracked-object T1 decrement \u00b2"], (_T1,), [], {}, [_OTHER]),
        (
            ["vrrp 10 tracked-object T1 decrement 0"], (_T1,),
            ["Ethernet1"], {}, [_DECREMENT],
        ),
        (
            ["vrrp 4096 tracked-object T1"],
            (_T1,),
            [],
            {},
            [_OTHER.replace("Vlan30 vrrp 10", "Vlan30 vrrp")],
        ),
        (["vrrp 10 track Ethernet1"], (), ["Ethernet1"], {}, []),
        (
            ["vrrp 10 track Ethernet1 decrement 5"], (),
            ["Ethernet1"], {"Ethernet1": 5}, [],
        ),
        (
            ["vrrp 10 track Ethernet1 decrement 255"], (),
            ["Ethernet1"], {"Ethernet1": 255}, [],
        ),
        (
            ["vrrp 10 track Ethernet1 decrement 256"], (),
            ["Ethernet1"], {}, [_DECREMENT],
        ),
        (
            ["vrrp 10 track Ethernet1 decrement 0020"], (),
            ["Ethernet1"], {}, [_DECREMENT],
        ),
        (["vrrp 10 shutdown"], (), [], {}, [_OTHER]),
        # The version is read (``test_vrrp_version_not_stated.py``);
        # one EOS does not have is a statement of another kind.
        (["vrrp 10 ipv4 version 3"], (), [], {}, []),
        (["vrrp 10 ipv4 version 4"], (), [], {}, [_OTHER]),
        (["vrrp 10 ipv4 10.0.30.253 secondary"], (), [], {}, []),
        (
            [
                "vrrp 10 priority 110", "no vrrp 10 preempt",
                "vrrp 10 description primary", "vrrp 10 timers advertise 3",
                "vrrp 10 mac-address 00:00:5e:00:01:0a",
            ],
            (),
            [],
            {},
            [],
        ),
    ])
    def test_a_line(
        self, lines: list[str], objects: tuple[str, ...],
        tracked: list[str], costs: dict[str, int], rows: list[str],
    ) -> None:
        assert _read(_config(*lines, objects=objects)) == (tracked, costs, rows)

    @pytest.mark.parametrize(("lines", "objects", "is_a_row"), [
        (["vrrp 10 tracked-object T1 decrement 20"], (_T1,), False),
        (["vrrp 10 tracked-object T1"], (_T1 + "  ",), False),
        # The group gives up when the object goes down: not translated.
        (["vrrp 10 tracked-object T1 shutdown"], (_T1,), True),
        # No group names the object, or none it could be.
        ([], (_T1,), True),
        (["vrrp 10 tracked-object T2 decrement 20"], (_T1,), True),
        # A line under it, which nothing reads.
        (["vrrp 10 tracked-object T1 decrement 20"], (_T1, "   delay up 5"), True),
        # An object of another kind.
        (["vrrp 10 tracked-object T1 decrement 20"], ("track T1 ip route 10.9.0.0/16",), True),
    ])
    def test_the_line_that_makes_the_object(
        self, lines: list[str], objects: tuple[str, ...], is_a_row: bool,
    ) -> None:
        tree = get_codec(EOS).parse(_config(*lines, objects=objects))
        assert ("track" in tree.dropped_tier3_sections) is is_a_row

    def test_a_row_names_a_few_groups_and_counts_them(self) -> None:
        lines = []
        for gid in range(10, 15):
            lines += [f"vrrp {gid} ipv4 10.0.30.{gid}", f"vrrp {gid} shutdown"]
        _, _, rows = _read(_config(*lines))
        assert rows == [
            "interface vrrp of another kind: 5 group(s) (Vlan30 vrrp 10, "
            "Vlan30 vrrp 11, Vlan30 vrrp 12, ...) state a vrrp statement "
            "this parser does not read: it is not translated"
        ]


class TestThroughThePipeline:
    @pytest.mark.parametrize(("target", "pattern"), [
        ("cisco_iosxe_cli", r"^ vrrp 10 track \d+ decrement 20$"),
        ("juniper_junos", r"vrrp-group 10 track interface \S+ priority-cost 20$"),
        (EOS, r"^   vrrp 10 tracked-object TRACK1 decrement 20$"),
    ])
    def test_the_interface_is_written_with_its_decrement(
        self, target: str, pattern: str,
    ) -> None:
        job = run_plan_with_checked_names(
            get_codec(EOS), get_codec(target),
            _config("vrrp 10 tracked-object T1 decrement 20"), port_rename_map={},
        )
        assert re.search(pattern, job.rendered, re.MULTILINE)
        assert _DECREMENT not in job.dropped_tier3_sections


class TestTheChecksCanFail:
    def test_a_parser_that_resolves_no_object(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_parse, "_TRACK_LINE_PROTOCOL_RE", re.compile(r"(?!)"))
        assert _read(_config("vrrp 10 tracked-object T1 decrement 20")) == ([], {}, [_OBJECT])

    def test_a_parser_that_holds_no_decrement(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_parse, "_hold_a_decrement", lambda *_: None)
        assert _read(_config("vrrp 10 tracked-object T1 decrement 20")) == (
            ["Ethernet1"], {}, [],
        )

    def test_a_parser_that_says_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(eos_parse, "_vrrp_rows", lambda _rows: [])
        assert _read(_config("vrrp 10 shutdown")) == ([], {}, [])
