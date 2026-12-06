"""An OPNsense zone keeps its key between two OPNsense configs.

OPNsense assigns each interface under a key of ``<interfaces>`` (``wan``,
``lan``, ``optN``), and every rule and service of the config names the
interface by that key: ``<dhcpd>`` is keyed by it, and a ``<vip>``'s
``<interface>`` is one.  The parser names an interface by its device
(``<if>``), and up to 0.8.1 kept no record of the key, so an OPNsense
config written as OPNsense had ``<wan><if>igb0</if>`` as ``<igb0>``,
``<lan>`` as ``<igb1>``, its DHCP zones with them, in a job that said
``completed``.  The parser now keeps the key (``zone_key``) and the
renderer writes the zone under it.

The checks read the source and the output as XML text, with a reader of
their own (``ElementTree``), never through the codec: the keys the
source gives each device, and the keys the output writes it under.
"""

from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.opnsense import render as opn_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names

pytestmark = pytest.mark.unit

OPN = "opnsense"
_INPUTS = sorted(
    (Path(__file__).resolve().parents[4] / "fixtures" / "real" / "opnsense").glob("*.xml")
)

_THREE_ZONES = """<?xml version="1.0"?>
<opnsense>
  <system><hostname>fw</hostname></system>
  <interfaces>
    <wan><if>igb0</if><enable>1</enable><ipaddr>dhcp</ipaddr></wan>
    <lan><if>igb1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>
    <opt1><if>igb2</if><enable>1</enable><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1>
  </interfaces>
  <dhcpd>
    <lan><enable>1</enable><range><from>192.0.2.100</from><to>192.0.2.200</to></range></lan>
  </dhcpd>
  <virtualip>
    <vip><mode>carp</mode><interface>opt1</interface><vhid>5</vhid><advskew>0</advskew>
    <advbase>1</advbase><subnet>198.51.100.254</subnet><subnet_bits>24</subnet_bits></vip>
  </virtualip>
</opnsense>
"""


def _xml(text: str) -> ET.Element:
    """The <opnsense> document of *text*, read as XML; a committed
    input may hold the shell session it was taken in around it."""
    start = text.find("<opnsense")
    end = text.rfind("</opnsense>")
    return ET.fromstring(text[start:end + len("</opnsense>")].encode("utf-8"))


def _zones(text: str) -> list[tuple[str, str]]:
    """Each zone of ``<interfaces>`` as ``(key, device)``, the device
    being its ``<if>`` (its key where it has none), read as XML."""
    found = _xml(text).find("interfaces")
    if found is None:
        return []
    out = []
    for zone in found:
        device = (zone.findtext("if") or "").strip() or zone.tag
        out.append((zone.tag, device))
    return out


def _dhcp_keys(text: str) -> list[str]:
    found = _xml(text).find("dhcpd")
    return [] if found is None else [zone.tag for zone in found]


def _vip_keys(text: str) -> list[str]:
    found = _xml(text).find("virtualip")
    if found is None:
        return []
    return [(vip.findtext("interface") or "").strip() for vip in found.iter("vip")]


def _not_kept(source: str, output: str) -> list[str]:
    """Each zone of *output* written under a key *source* does not give
    its device, each zone of *source* whose device *output* writes and
    not under its key, and each ``<dhcpd>`` and ``<vip>`` key of
    *output* that *source*'s own does not have."""
    problems = []
    given = _zones(source)
    written = _zones(output)
    if not set(written) <= set(given):
        problems.append(f"zones under another key: {sorted(set(written) - set(given))}")
    devices = {device for _, device in written}
    lost = {(key, device) for key, device in given if device in devices} - set(written)
    if lost:
        problems.append(f"zones not under their key: {sorted(lost)}")
    if not set(_dhcp_keys(output)) <= set(_dhcp_keys(source)):
        problems.append(f"dhcpd keys: {_dhcp_keys(output)} of {_dhcp_keys(source)}")
    if not set(_vip_keys(output)) <= set(_vip_keys(source)):
        problems.append(f"vip keys: {_vip_keys(output)} of {_vip_keys(source)}")
    return problems


def _to_itself(text: str, rename: dict[str, str] | None = None):
    return run_plan_with_checked_names(
        get_codec(OPN), get_codec(OPN), text, port_rename_map=rename or {},
    )


class TestEveryCommittedInput:
    @pytest.mark.parametrize("path", _INPUTS, ids=lambda p: p.name)
    def test_each_zone_keeps_its_key(self, path: Path) -> None:
        source = path.read_text(encoding="utf-8")
        job = _to_itself(source)
        assert _not_kept(source, job.rendered) == []

    def test_the_inputs_have_zones_and_dhcp_to_keep(self) -> None:
        # Not vacuous: the inputs hold zones under OPNsense's own keys,
        # and DHCP zones the output writes.
        keys, dhcp = set(), 0
        for path in _INPUTS:
            output = _to_itself(path.read_text(encoding="utf-8")).rendered
            keys |= {key for key, _ in _zones(output)}
            dhcp += len(_dhcp_keys(output))
        assert {"wan", "lan"} <= keys
        assert any(key.startswith("opt") for key in keys)
        assert dhcp > 0


class TestThreeZones:
    def test_each_zone_and_what_names_it_keep_the_key(self) -> None:
        job = _to_itself(_THREE_ZONES)
        assert _zones(job.rendered) == [("wan", "igb0"), ("lan", "igb1"), ("opt1", "igb2")]
        assert _dhcp_keys(job.rendered) == ["lan"]
        assert _vip_keys(job.rendered) == ["opt1"]
        assert job.status is MigrationJobStatus.completed
        assert job.warnings == []

    def test_a_port_map_moves_the_device_and_not_the_key(self) -> None:
        job = _to_itself(_THREE_ZONES, {"igb1": "igb5"})
        assert _zones(job.rendered) == [("wan", "igb0"), ("lan", "igb5"), ("opt1", "igb2")]
        assert _dhcp_keys(job.rendered) == ["lan"]

    def test_the_output_is_read_back_with_the_keys(self) -> None:
        tree = get_codec(OPN).parse(_to_itself(_THREE_ZONES).rendered)
        assert [(i.name, i.zone_key) for i in tree.interfaces] == [
            ("igb0", "wan"), ("igb1", "lan"), ("igb2", "opt1"),
        ]


class _Gives:
    """A source that gives *tree* for any text."""

    def __init__(self, tree: CanonicalIntent) -> None:
        self._codec = get_codec("cisco_iosxe_cli")
        self._tree = tree

    def __getattr__(self, name: str):
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _iface(name: str, key: str = "", last: int = 1) -> CanonicalInterface:
    return CanonicalInterface(
        name=name, zone_key=key,
        ipv4_addresses=[CanonicalIPv4Address(ip=f"192.0.2.{last}", prefix_length=32)],
    )


def _written(*interfaces: CanonicalInterface):
    job = run_plan(
        _Gives(CanonicalIntent(hostname="fw", interfaces=list(interfaces))),
        get_codec(OPN), "x\n",
    )
    return job, _zones(job.rendered)


class TestAKeyThatIsNotKept:
    def test_a_tree_that_states_no_key_is_keyed_by_name(self) -> None:
        # A tree of another vendor: no key is stated, and none is lost.
        job, zones = _written(_iface("igb0"), _iface("igb1", last=2))
        assert zones == [("igb0", "igb0"), ("igb1", "igb1")]
        assert job.status is MigrationJobStatus.completed

    def test_a_stated_key_comes_before_a_name_of_that_shape(self) -> None:
        job, zones = _written(_iface("lan", last=2), _iface("igb1", "lan"))
        assert zones == [("lan_2", "lan"), ("lan", "igb1")]
        assert job.status is MigrationJobStatus.completed

    def test_a_key_two_zones_state_is_kept_once_and_said(self) -> None:
        job, zones = _written(_iface("igb1", "lan"), _iface("igb2", "lan", last=2))
        assert zones == [("lan", "igb1"), ("igb2", "igb2")]
        assert job.status is MigrationJobStatus.partial
        assert job.warnings == [
            "Review: the zone of igb2 is not written under lan, the key the "
            "source assigns it: another zone is written under lan."
        ]
        assert "review: the zone of igb2 is not written under lan" in job.rendered

    def test_a_key_no_element_can_have_is_said(self) -> None:
        job, zones = _written(_iface("igb1", "a b"))
        assert zones == [("igb1", "igb1")]
        assert job.status is MigrationJobStatus.partial
        assert job.warnings == [
            "Review: the zone of igb1 is not written under the key the source "
            "assigns it: that key is not one an element can have."
        ]


class TestTheChecksCanFail:
    def test_keys_made_of_names_fail_the_inputs(self, monkeypatch) -> None:
        keyed = opn_render._zone_keys

        def by_name(zones):
            return keyed([zone.model_copy(update={"zone_key": ""}) for zone in zones])

        monkeypatch.setattr(opn_render, "_zone_keys", by_name)
        failed = [
            path.name for path in _INPUTS
            if _not_kept(path.read_text(encoding="utf-8"),
                         _to_itself(path.read_text(encoding="utf-8")).rendered)
        ]
        assert failed
        assert _not_kept(_THREE_ZONES, _to_itself(_THREE_ZONES).rendered)

    def test_dhcp_under_the_device_fails(self, monkeypatch) -> None:
        pools = opn_render.render_pools

        def by_device(root, servers, interfaces, key_of):
            return pools(root, servers, interfaces, opn_render._zone_tag_for)

        monkeypatch.setattr(opn_render, "render_pools", by_device)
        problems = _not_kept(_THREE_ZONES, _to_itself(_THREE_ZONES).rendered)
        assert [p for p in problems if p.startswith("dhcpd keys")]

    def test_a_vip_on_the_device_fails(self, monkeypatch) -> None:
        vips = opn_render._render_virtualip_block

        def by_device(intent, root, key_of=None):
            return vips(intent, root)

        monkeypatch.setattr(opn_render, "_render_virtualip_block", by_device)
        problems = _not_kept(_THREE_ZONES, _to_itself(_THREE_ZONES).rendered)
        assert [p for p in problems if p.startswith("vip keys")]
