"""Onto EOS and IOS XR, a tunnel the tree holds no kind for is said.

What Arista EOS and IOS XR make of a tunnel stanza with no mode line
is not established: no vendor page found says.  A tunnel whose kind
the tree does not hold -- a mode its source parser does not read
(IOS-XE ``tunnel mode gre multipoint``), or a source whose form states
none -- was written onto them with no mode line and nothing said, in a
job that said ``completed``.  Each renderer now writes a comment line
for such a tunnel (``tunnel_of_no_kind`` in ``codecs/_helpers.py``),
and the job is ``partial``.  Between two configs of the platform's own
nothing is said: its parser reads no mode line as no kind, and a stanza
written back as it was read claims nothing.

The IOS-XE, NX-OS and RouterOS half, where the platform's default is
GRE, is in
``tests/unit/migration/codecs/cisco_iosxe_cli/test_a_tunnels_mode_is_read.py``.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_INPUT = (
    Path(__file__).resolve().parents[2]
    / "fixtures" / "real" / "cisco_iosxe" / "batfish_cisco_interface.txt"
)

_WORDS = "the tunnel's kind is not in the tree"

_EOS = """hostname e1
!
interface Tunnel1
   ip address 192.0.2.1/30
   tunnel source 192.0.2.5
   tunnel destination 192.0.2.9
!
"""

_XR = """hostname x1
interface tunnel-ip1
 ipv4 address 192.0.2.1 255.255.255.252
 tunnel source 192.0.2.5
 tunnel destination 192.0.2.9
!
"""


def _job(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def _said(rendered: str) -> list[str]:
    return [line for line in rendered.splitlines() if _WORDS in line]


def _a_tree(kind: str, source_vendor: str = "") -> CanonicalIntent:
    return CanonicalIntent(
        hostname="t1",
        source_vendor=source_vendor,
        interfaces=[
            CanonicalInterface(
                name="Tunnel3",
                interface_type="ianaift:tunnel",
                tunnel_type=kind,
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.17", prefix_length=30)],
            ),
        ],
    )


class TestFromAnotherPlatform:
    def test_onto_eos_the_tunnel_is_said_and_the_job_held(self) -> None:
        job = _job("cisco_iosxe_cli", "arista_eos", _INPUT.read_text(encoding="utf-8"))
        lines = job.rendered.splitlines()
        said = _said(job.rendered)
        assert len(said) == 1
        # Inside the stanza of the tunnel it is for.
        at = lines.index(said[0])
        assert lines[at - 1] == "interface Tunnel0"
        assert said[0].startswith("   ! review: ")
        assert "Arista EOS" in said[0]
        assert job.status.value == "partial"

    def test_onto_iosxr_the_tunnel_is_said_and_the_job_held(self) -> None:
        job = _job("cisco_iosxe_cli", "cisco_iosxr", _INPUT.read_text(encoding="utf-8"))
        lines = job.rendered.splitlines()
        said = _said(job.rendered)
        assert len(said) == 1
        # Before the stanza: a ``!`` inside it ends the mode it is in.
        at = lines.index(said[0])
        assert said[0].startswith("! interface tunnel-ip6 -- review: ")
        assert lines[at + 1] == "interface tunnel-ip6"
        assert "IOS XR" in said[0]
        assert job.status.value == "partial"

    def test_eos_onto_iosxr_a_tunnel_of_no_kind_is_not_completed(self) -> None:
        job = _job("arista_eos", "cisco_iosxr", _EOS)
        assert job.status.value == "partial"

    def test_iosxr_onto_eos_the_tunnel_is_said(self) -> None:
        job = _job("cisco_iosxr", "arista_eos", _XR)
        assert len(_said(job.rendered)) == 1
        assert job.status.value == "partial"


class TestBetweenTwoConfigsOfOnePlatform:
    @pytest.mark.parametrize(("codec", "text"), [("arista_eos", _EOS), ("cisco_iosxr", _XR)])
    def test_nothing_is_said(self, codec: str, text: str) -> None:
        tree = get_codec(codec).parse(text)
        assert [i.tunnel_type for i in tree.interfaces if i.interface_type == "ianaift:tunnel"] == [""]
        job = _job(codec, codec, text)
        assert _said(job.rendered) == []
        assert "tunnel mode" not in job.rendered
        assert job.status.value == "completed"


class TestTheRenderers:
    @pytest.mark.parametrize("codec", ["arista_eos", "cisco_iosxr"])
    def test_a_tree_from_elsewhere_is_said_once(self, codec: str) -> None:
        rendered = get_codec(codec).render(_a_tree("", source_vendor="cisco_iosxe"))
        said = _said(rendered)
        assert len(said) == 1
        # The line names no value of the tunnel.
        assert "192.0.2" not in said[0]

    @pytest.mark.parametrize("codec", ["arista_eos", "cisco_iosxr"])
    def test_a_tree_of_no_source_is_said(self, codec: str) -> None:
        assert len(_said(get_codec(codec).render(_a_tree("")))) == 1

    @pytest.mark.parametrize("codec", ["arista_eos", "cisco_iosxr"])
    def test_a_gre_tunnel_is_written_and_not_said(self, codec: str) -> None:
        rendered = get_codec(codec).render(_a_tree("gre", source_vendor="cisco_iosxe"))
        assert _said(rendered) == []
        assert "tunnel mode gre" in rendered

    @pytest.mark.parametrize("codec", ["arista_eos", "cisco_iosxr"])
    def test_the_platforms_own_tree_is_not_said(self, codec: str) -> None:
        tree = get_codec(codec).parse(_EOS if codec == "arista_eos" else _XR)
        assert tree.source_vendor == codec
        assert _said(get_codec(codec).render(tree)) == []
