"""An AOS-CX active gateway is written with its own MAC, and one with
none is said.

AOS-CX states an active gateway's MAC under the interface, beside its
address (``active-gateway ip mac <mac>`` / ``active-gateway ipv6 mac
<mac>``).  The tree holds a MAC on each address (``virtual_gateway_mac``:
a Junos unit states one a family) and one for the device
(``anycast_gateway_mac``), the address's taking precedence.  Up to 0.8.1
the renderer wrote the device's alone: from Junos, which states no
device MAC, every gateway of the qfx10k2 committed input was written
with no MAC line at all, and a gateway the source gave no MAC was
written so as well, with nothing said.

The checks read the output's interface stanzas with a reader of this
module's own, never the codec's parser.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.aruba_aoscx import render as cx_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

CX = get_codec("aruba_aoscx")
JUNOS = get_codec("juniper_junos")
_JUNOS_DIR = Path(__file__).resolve().parents[5] / "tests" / "fixtures" / "real" / "junos"
_QFX = (_JUNOS_DIR / "ksator_labmgmt_qfx10k2_junos173.set").read_text(encoding="utf-8")
_NO_MAC = (_JUNOS_DIR / "batfish_evpntype5_router1_junos2541.set").read_text(encoding="utf-8")

_GATEWAY = re.compile(
    r"set interfaces irb unit (\d+) family (inet6?) address \S+ "
    r"virtual-gateway-address (\S+)$",
)
_UNIT_MAC = re.compile(r"set interfaces irb unit (\d+) virtual-gateway-v([46])-mac (\S+)$")
_CX_LINE = re.compile(r"^\s+active-gateway (ipv6|ip) (mac )?(\S+)$")


def _junos_gateways(text: str) -> dict[str, str]:
    """Each virtual-gateway address of a Junos set text, with the MAC its
    unit states for its family (``""`` where none)."""
    macs = {}
    gateways = []
    for line in text.splitlines():
        found = _GATEWAY.match(line.strip())
        if found:
            unit, family, vip = found.groups()
            gateways.append((unit, "6" if family == "inet6" else "4", vip))
        found = _UNIT_MAC.match(line.strip())
        if found:
            unit, family, mac = found.groups()
            macs[(unit, family)] = mac.lower()
    return {vip: macs.get((unit, family), "") for unit, family, vip in gateways}


def _cx_gateways(text: str) -> dict[str, str]:
    """Each active gateway of an AOS-CX text, with the MAC its interface
    states for its family before it (``""`` where none)."""
    gateways: dict[str, str] = {}
    held: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith("interface "):
            held = {}
            continue
        found = _CX_LINE.match(line)
        if not found:
            continue
        family, is_mac, value = found.groups()
        if is_mac:
            held.setdefault(family, value.lower())
        else:
            gateways[value] = held.get(family, "")
    return gateways


class TestFromJunos:
    def test_each_gateway_has_its_units_mac(self) -> None:
        stated = _junos_gateways(_QFX)
        # The committed input states a MAC for every unit and family.
        assert stated and all(stated.values())
        job = run_plan_with_checked_names(JUNOS, CX, _QFX, port_rename_map={})
        assert _cx_gateways(job.rendered) == stated

    def test_a_gateway_with_no_mac_is_a_review_line_and_holds_the_job(self) -> None:
        stated = _junos_gateways(_NO_MAC)
        assert stated and not any(stated.values())
        job = run_plan_with_checked_names(JUNOS, CX, _NO_MAC, port_rename_map={})
        assert _cx_gateways(job.rendered) == stated
        reviews = [
            ln for ln in job.rendered.splitlines()
            if "! review:" in ln and "no MAC for the active gateway" in ln
        ]
        assert sorted(vip for vip in stated if any(vip in ln for ln in reviews)) == sorted(stated)
        assert job.status is MigrationJobStatus.partial
        assert all(any(vip in w for w in job.warnings) for vip in stated)


class TestOntoItself:
    @pytest.mark.parametrize("name", sorted(
        p.name for p in (_JUNOS_DIR.parent / "aruba_aoscx").glob("*.cfg")
        if "active-gateway" in p.read_text(encoding="utf-8")
    ))
    def test_the_switch_mac_is_written_as_before(self, name: str) -> None:
        text = (_JUNOS_DIR.parent / "aruba_aoscx" / name).read_text(encoding="utf-8")
        job = run_plan_with_checked_names(CX, CX, text, port_rename_map={})
        assert _cx_gateways(job.rendered) == _cx_gateways(text)
        assert "no MAC for the active gateway" not in job.rendered


class TestTwoMacsOnOneInterface:
    def test_the_first_is_written_and_the_second_said(self) -> None:
        tree = CanonicalIntent(
            hostname="sw",
            interfaces=[CanonicalInterface(name="vlan10", ipv4_addresses=[
                CanonicalIPv4Address(
                    ip="192.0.2.2", prefix_length=24,
                    virtual_gateway_address="192.0.2.1",
                    virtual_gateway_mac="02:00:00:00:00:0a",
                ),
                CanonicalIPv4Address(
                    ip="198.51.100.2", prefix_length=24, is_secondary=True,
                    virtual_gateway_address="198.51.100.1",
                    virtual_gateway_mac="02:00:00:00:00:0b",
                ),
            ])],
        )
        text = CX.render(tree)
        assert _cx_gateways(text) == {
            "192.0.2.1": "02:00:00:00:00:0a",
            "198.51.100.1": "02:00:00:00:00:0a",
        }
        assert "active-gateway ip mac 02:00:00:00:00:0b" not in text
        assert any(
            "! review:" in ln and "02:00:00:00:00:0b" in ln for ln in text.splitlines()
        )

    def test_the_address_mac_comes_before_the_switch_mac(self) -> None:
        tree = CanonicalIntent(
            hostname="sw", anycast_gateway_mac="02:00:00:00:00:01",
            interfaces=[CanonicalInterface(name="vlan10", ipv4_addresses=[
                CanonicalIPv4Address(
                    ip="192.0.2.2", prefix_length=24,
                    virtual_gateway_address="192.0.2.1",
                    virtual_gateway_mac="02:00:00:00:00:0a",
                ),
            ]), CanonicalInterface(name="vlan20", ipv4_addresses=[
                CanonicalIPv4Address(
                    ip="198.51.100.2", prefix_length=24,
                    virtual_gateway_address="198.51.100.1",
                ),
            ])],
        )
        assert _cx_gateways(CX.render(tree)) == {
            "192.0.2.1": "02:00:00:00:00:0a",
            "198.51.100.1": "02:00:00:00:00:01",
        }


class TestTheCheckCanFail:
    def test_a_renderer_that_writes_the_switch_mac_alone_is_seen(self, monkeypatch) -> None:
        def switch_mac_alone(iface, family, addr, anycast_mac, held):
            lines = [f"    active-gateway {family} mac {anycast_mac}"] if anycast_mac else []
            return [*lines, f"    active-gateway {family} {addr.virtual_gateway_address}"]

        monkeypatch.setattr(cx_render, "_gateway_lines", switch_mac_alone)
        job = run_plan_with_checked_names(JUNOS, CX, _QFX, port_rename_map={})
        assert _cx_gateways(job.rendered) != _junos_gateways(_QFX)
        job = run_plan_with_checked_names(JUNOS, CX, _NO_MAC, port_rename_map={})
        assert "no MAC for the active gateway" not in job.rendered
