"""An AOS-CX VNI's static VTEP peers are its flood list, read and written.

HPE, *AOS-CX 10.06 VXLAN EVPN Guide*, ``vtep-peer``: the command "Adds a
VTEP peer to a VNI", in context ``config-vni``, with an address in IPv4
format, and "The VNI must not have routing enabled".  The peers of a VNI
are its head-end flood list (:attr:`CanonicalVxlan.flood_list`), which
NX-OS writes as ``ingress-replication protocol static`` / ``peer-ip``
and VyOS as ``remote``.  Up to 0.8.2 the AOS-CX parser counted a
``vtep-peer`` line among the lines it does not read, and the renderer
wrote no flood list: the two committed VyOS gateway configurations lost
every remote end onto AOS-CX, and the validation said only that the
path is lossy.

Read here: each form of the stanza, with the flood list typed by hand;
the rows for a peer that is not read; the AOS-CX output read as TEXT, by
a reader of this module's own, from every source grammar that states a
flood list; and every target that writes a flood list, for the peers of
an AOS-CX VNI.  Each check is handed the defect it is for.
"""

from __future__ import annotations

import functools
import re

import pytest

from netcanon.migration.codecs.aruba_aoscx import render as aoscx_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()

_HEAD = (
    "hostname sw1\n"
    "vlan 10\n"
    "vlan 20\n"
)


def _vtep(*lines: str) -> str:
    return (
        "interface vxlan 1\n"
        "    source ip 198.51.100.1\n"
        "    no shutdown\n"
        + "".join(f"    {line}\n" for line in lines)
    )


_PEERS = _vtep(
    "vni 10010",
    "    vlan 10",
    "    vtep-peer 198.51.100.2",
    "    vtep-peer 198.51.100.3",
    "vni 10020",
    "    vlan 20",
)

#: The row for peers of a VNI that binds no VLAN, by count.
def _no_vlan_row(count: int) -> str:
    return (
        f"interface vxlan: {count} `vtep-peer` line(s) of a VNI that binds "
        "no VLAN; not translated"
    )


def _other_row(count: int) -> str:
    return f"interface vxlan: {count} other line(s) not read; not translated"


#: Each form: the stanza, the (VNI, flood list) read, and the
#: ``interface vxlan:`` rows.
FORMS = {
    "two peers": (
        _PEERS,
        [(10010, ["198.51.100.2", "198.51.100.3"]), (10020, [])],
        [],
    ),
    "a peer before the vlan line": (
        _vtep("vni 10010", "    vtep-peer 198.51.100.2", "    vlan 10"),
        [(10010, ["198.51.100.2"])],
        [],
    ),
    "a peer twice is one peer, where it was first": (
        _vtep(
            "vni 10010", "    vlan 10", "    vtep-peer 198.51.100.3",
            "    vtep-peer 198.51.100.2", "    vtep-peer 198.51.100.3",
        ),
        [(10010, ["198.51.100.3", "198.51.100.2"])],
        [],
    ),
    "a peer of an L3 VNI": (
        _vtep(
            "vni 10010", "    vlan 10",
            "vni 50000", "    routing", "    vrf red", "    vtep-peer 198.51.100.9",
        ),
        [(10010, [])],
        [_no_vlan_row(1)],
    ),
    "peers of a bare VNI": (
        _vtep("vni 10030", "    vtep-peer 198.51.100.8", "    vtep-peer 198.51.100.9"),
        [],
        [_no_vlan_row(2)],
    ),
    "an address that is not one": (
        _vtep("vni 10010", "    vlan 10", "    vtep-peer 198.51.100.300"),
        [(10010, [])],
        [_other_row(1)],
    ),
    # A line at the VTEP's own depth is not the VNI's.
    "a peer at the depth of the VTEP": (
        _vtep("vni 10010", "    vlan 10", "vtep-peer 198.51.100.2"),
        [(10010, [])],
        [_other_row(1)],
    ),
}


@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form(form):
    body, read, rows = FORMS[form]
    tree = get_codec("aruba_aoscx").parse(_HEAD + body)
    assert sorted((v.vni, v.flood_list) for v in tree.vxlan_vnis) == read
    assert [
        r for r in tree.dropped_tier3_sections if r.startswith("interface vxlan:")
    ] == rows


# ---- the AOS-CX output, read as text -----------------------------------

_STANZA = re.compile(r"^interface vxlan 1$")
_VNI_LINE = re.compile(r"^    vni (\d+)$")
_PEER_LINE = re.compile(r"^        vtep-peer (\S+)$")


def peers_in_text(rendered: str) -> dict[int, list[str]]:
    """The ``vtep-peer`` addresses of each ``vni`` of ``interface vxlan
    1``, as written: a reader of this module's own, by indentation."""
    peers: dict[int, list[str]] = {}
    vni = None
    inside = False
    for line in rendered.splitlines():
        if _STANZA.match(line):
            inside = True
            continue
        if inside and line and not line[0].isspace():
            inside = False
        if not inside:
            continue
        m = _VNI_LINE.match(line)
        if m:
            vni = int(m.group(1))
            peers.setdefault(vni, [])
            continue
        p = _PEER_LINE.match(line)
        if p and vni is not None:
            peers[vni].append(p.group(1))
    return peers


_NXOS = (
    "hostname leaf1\n"
    "feature nv overlay\n"
    "feature vn-segment-vlan-based\n"
    "vlan 10\n"
    "  vn-segment 10010\n"
    "vlan 20\n"
    "  vn-segment 10020\n"
    "interface loopback0\n"
    "  ip address 198.51.100.1/32\n"
    "interface nve1\n"
    "  no shutdown\n"
    "  source-interface loopback0\n"
    "  member vni 10010\n"
    "    ingress-replication protocol static\n"
    "      peer-ip 198.51.100.2\n"
    "      peer-ip 198.51.100.3\n"
    "  member vni 10020\n"
    "    ingress-replication protocol static\n"
    "      peer-ip 198.51.100.4\n"
)

_VYOS = (
    "interfaces {\n"
    "    vxlan vxlan0 {\n"
    "        remote 198.51.100.2\n"
    "        remote 198.51.100.3\n"
    "        source-address 198.51.100.1\n"
    "        vni 10010\n"
    "    }\n"
    "}\n"
    "system {\n"
    "    host-name gw1\n"
    "}\n"
)

#: Each source that states a flood list: (codec, text, the peers of each
#: VNI, typed by hand).
SOURCES = {
    "aruba_aoscx": (
        "aruba_aoscx", _HEAD + _PEERS,
        {10010: ["198.51.100.2", "198.51.100.3"], 10020: []},
    ),
    "cisco_nxos": (
        "cisco_nxos", _NXOS,
        {10010: ["198.51.100.2", "198.51.100.3"], 10020: ["198.51.100.4"]},
    ),
    "vyos": (
        "vyos", _VYOS, {10010: ["198.51.100.2", "198.51.100.3"]},
    ),
}


@functools.cache
def _job(source: str, text: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def check_aoscx_output(rendered: str, peers: dict[int, list[str]]) -> None:
    """The AOS-CX output writes each VNI's peers, in order, read as text
    and by the AOS-CX parser."""
    assert peers_in_text(rendered) == peers
    back = get_codec("aruba_aoscx").parse(rendered)
    assert {v.vni: v.flood_list for v in back.vxlan_vnis} == peers


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_each_source_onto_aoscx(name):
    source, text, peers = SOURCES[name]
    check_aoscx_output(_job(source, text, "aruba_aoscx").rendered or "", peers)


#: The public targets that write a flood list (NX-OS ``peer-ip``, VyOS
#: ``remote``, AOS-CX ``vtep-peer``), typed here.
WRITES_FLOOD = {"aruba_aoscx", "cisco_nxos", "vyos"}


@pytest.mark.parametrize("target", PUBLIC)
def test_an_aoscx_vnis_peers_on_every_target(target):
    """Where a target writes a flood list, each peer is in its output;
    where it does not, its matrix says the path is not supported."""
    job = _job("aruba_aoscx", _HEAD + _PEERS, target)
    rendered = job.rendered or ""
    found = {
        peer
        for peer in ("198.51.100.2", "198.51.100.3")
        if re.search(rf"(?<![\d.]){re.escape(peer)}(?![\d.])", rendered)
    }
    if target in WRITES_FLOOD:
        assert found == {"198.51.100.2", "198.51.100.3"}, target
    else:
        assert (
            get_codec(target).capabilities.classify("/vxlan-vnis/flood-list")
            != "supported"
        ), target


def test_writes_flood_names_public_codecs():
    assert set(PUBLIC) >= WRITES_FLOOD
    for name in WRITES_FLOOD:
        assert get_codec(name).capabilities.classify("/vxlan-vnis/flood-list") == "supported"


def test_a_peer_that_is_not_ipv4_is_said():
    cx = get_codec("aruba_aoscx")
    tree = cx.parse(_HEAD + _PEERS)
    record = next(v for v in tree.vxlan_vnis if v.vni == 10010)
    record.flood_list = ["198.51.100.2", "2001:db8::2"]
    rendered = cx.render(tree)
    assert peers_in_text(rendered)[10010] == ["198.51.100.2"]
    assert (
        "        ! vtep-peer -- review: the flood peer 2001:db8::2 is not an "
        "IPv4 address, which is what `vtep-peer` takes; it is not written"
    ) in rendered.splitlines()


def test_an_l3_vni_says_the_peers_it_does_not_write():
    """A VNI that is a VLAN's and a VRF's L3 VNI on the source (NX-OS) is
    written as the L3 VNI, and its comment line counts its peers."""
    text = _NXOS.replace(
        "  member vni 10020\n",
        "  member vni 50000 associate-vrf\n  member vni 10020\n",
    ).replace(
        "vlan 20\n",
        "vrf context red\n  vni 50000\nvlan 50\n  vn-segment 50000\nvlan 20\n",
    )
    tree = get_codec("cisco_nxos").parse(text)
    assert [ri.l3_vni for ri in tree.routing_instances if ri.name == "red"] == [50000]
    records = [v for v in tree.vxlan_vnis if v.vni == 50000]
    assert [v.vlan_id for v in records] == [50]
    records[0].flood_list = ["198.51.100.7"]
    rendered = get_codec("aruba_aoscx").render(tree)
    said = [line for line in rendered.splitlines() if "! vni 50000 -- review:" in line]
    assert len(said) == 1, rendered
    assert said[0].endswith(
        "nor its 1 flood peer(s) (an L3 VNI takes no `vtep-peer`)"
    ), said
    assert "198.51.100.7" not in rendered


class TestTheCheckCanFail:
    """Each check, handed the defect it is for, fails."""

    def test_no_peer_lines(self, monkeypatch):
        monkeypatch.setattr(aoscx_render, "_vtep_peer_lines", lambda peers: [])
        _job.cache_clear()
        try:
            source, text, peers = SOURCES["vyos"]
            rendered = _job(source, text, "aruba_aoscx").rendered or ""
            with pytest.raises(AssertionError):
                check_aoscx_output(rendered, peers)
        finally:
            _job.cache_clear()

    def test_peers_in_another_order(self):
        rendered = (
            "interface vxlan 1\n"
            "    vni 10010\n"
            "        vlan 10\n"
            "        vtep-peer 198.51.100.3\n"
            "        vtep-peer 198.51.100.2\n"
        )
        with pytest.raises(AssertionError):
            check_aoscx_output(rendered, {10010: ["198.51.100.2", "198.51.100.3"]})

    def test_a_peer_under_the_wrong_vni(self):
        rendered = (
            "interface vxlan 1\n"
            "    vni 10010\n"
            "        vlan 10\n"
            "    vni 10020\n"
            "        vlan 20\n"
            "        vtep-peer 198.51.100.2\n"
        )
        with pytest.raises(AssertionError):
            check_aoscx_output(rendered, {10010: ["198.51.100.2"], 10020: []})
