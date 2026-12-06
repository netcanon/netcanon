"""An AOS-CX tunnel's mode and ends are said, not lost.

AOS-CX states a tunnel as ``interface tunnel <n>`` with its mode
(``tunnel mode ...``) and its ends (``source ip``, ``destination ip``).
The parser reads such a stanza's address and none of those, and up to
0.8.1 named them in no row: AOS-CX to AOS-CX wrote a tunnel with no
mode or ends in a job that said ``completed``.  As a target the codec
declared the tunnel type lossy, as though a tunnel of another vendor
were written as a plain interface; it is not written at all.

Each tunnel stanza is now named in an ``interface tunnel:`` row, and
the type is declared unsupported.  The checks read the text with a
reader of this module's own: the ``interface tunnel <n>`` headers.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.codecs.aruba_aoscx import parse as cx_parse
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")
FIXTURES = Path(__file__).resolve().parents[4] / "fixtures" / "real" / "aruba_aoscx"
_INPUTS = sorted(FIXTURES.glob("*.cfg"))

_TUNNEL_HEADER = re.compile(r"^interface[ \t]+(tunnel[ \t]+\d+)[ \t]*$", re.MULTILINE)

_TWO_TUNNELS = (
    "hostname s1\n"
    "interface 1/1/1\n"
    "    no shutdown\n"
    "    ip address 192.0.2.1/30\n"
    "interface tunnel 1\n"
    "    tunnel mode gre ipv4\n"
    "    source ip 192.0.2.1\n"
    "    destination ip 198.51.100.1\n"
    "    ip address 172.16.0.1/30\n"
    "    no shutdown\n"
    "interface tunnel 2\n"
    "    tunnel mode gre ipv4\n"
    "    source ip 192.0.2.1\n"
    "    destination ip 203.0.113.1\n"
    "    ip address 172.16.0.5/30\n"
)

_ROW = (
    "interface tunnel: the tunnel mode, source and destination of 2 "
    "interface(s) (tunnel 1, tunnel 2) are not translated"
)

_IOS_TUNNEL = (
    "hostname r1\n"
    "interface Tunnel1\n"
    " ip address 172.16.0.1 255.255.255.252\n"
    " tunnel source 192.0.2.1\n"
    " tunnel destination 198.51.100.1\n"
    "!\n"
)


def _tunnel_rows(text: str) -> list[str]:
    return [
        r for r in AOSCX.parse(text).dropped_tier3_sections
        if r.startswith("interface tunnel: ")
    ]


def _tunnels(text: str) -> list[str]:
    """The tunnels the text states, by its own headers."""
    return _TUNNEL_HEADER.findall(text)


class TestFromAOSCX:
    def test_the_tunnels_are_named_in_one_row(self) -> None:
        assert _tunnels(_TWO_TUNNELS) == ["tunnel 1", "tunnel 2"]
        assert _tunnel_rows(_TWO_TUNNELS) == [_ROW]

    def test_the_address_is_still_read(self) -> None:
        tree = AOSCX.parse(_TWO_TUNNELS)
        held = {i.name: [a.ip for a in i.ipv4_addresses] for i in tree.interfaces}
        assert held["tunnel 1"] == ["172.16.0.1"]
        assert held["tunnel 2"] == ["172.16.0.5"]

    def test_a_port_is_no_tunnel(self) -> None:
        assert _tunnel_rows("hostname s1\ninterface 1/1/1\n    ip address 192.0.2.1/30\n") == []

    def test_aoscx_to_aoscx_the_job_carries_the_row(self) -> None:
        job = run_plan_with_checked_names(AOSCX, AOSCX, _TWO_TUNNELS, port_rename_map={})
        assert _ROW in job.dropped_tier3_sections
        # What the row says is not translated is not in the output.
        assert "tunnel mode" not in job.rendered
        assert "destination ip" not in job.rendered

    @pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.stem)
    def test_a_committed_input_has_the_row_where_it_has_a_tunnel(self, path: Path) -> None:
        text = path.read_text(encoding="utf-8", errors="replace")
        assert bool(_tunnel_rows(text)) == bool(_tunnels(text))


class TestOntoAOSCX:
    def test_a_tunnel_of_another_vendor_is_not_written_and_the_job_says_so(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), AOSCX, _IOS_TUNNEL, port_rename_map={},
        )
        assert job.status is MigrationJobStatus.partial
        assert "172.16.0.1" not in job.rendered
        assert any("Tunnel1" in w for w in job.warnings)

    def test_the_matrix_says_it_is_not_written(self) -> None:
        assert AOSCX.capabilities.classify("/interfaces/interface/tunnel-type") == "unsupported"


class TestTheCheckCanFail:
    def test_a_tunnel_not_noted_is_seen(self, monkeypatch) -> None:
        monkeypatch.setattr(cx_parse, "_is_a_tunnel", lambda name: False)
        assert bool(_tunnel_rows(_TWO_TUNNELS)) != bool(_tunnels(_TWO_TUNNELS))
