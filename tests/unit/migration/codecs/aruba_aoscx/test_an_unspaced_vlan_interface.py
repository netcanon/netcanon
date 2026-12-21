"""A VLAN interface AOS-CX prints as ``interface vlan101`` is a VLAN
interface.

AOS-CX 10.03 prints a VLAN interface's header with no space between the
word and the id (``interface vlan101``: every VLAN interface of the
running-configs in HPE's validated reference design for AOS-CX VRRP,
ERPS and DCI, on TL.10.03.0001CP), where later releases print
``interface vlan 101`` (every VLAN interface of the committed inputs).
Up to 0.8.2 the classifier read only the second: the first was no kind
of interface, so the parser's default for it was admin-down, and onto
every target the VLAN interface was written ``shutdown`` under the
name ``vlan101``.

The checks read each output with the target's own parser and find each
VLAN interface by its address.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.aruba_aoscx import port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

AOSCX = get_codec("aruba_aoscx")

TEXT = "\n".join([
    "hostname sw1",
    "vlan 101",
    "    name users",
    "vlan 102",
    "    name voice",
    "vlan 103",
    "    name lab",
    "interface vlan101",
    "    ip address 10.1.0.2/16",
    "interface vlan 102",
    "    ip address 10.2.0.2/16",
    "interface vlan103",
    "    shutdown",
    "    ip address 10.3.0.2/16",
    "",
])

#: Each VLAN interface's address and whether it is up, as TEXT states
#: it: up by AOS-CX's default for a VLAN interface, and 10.3.0.2 under
#: ``shutdown``.
UP = {"10.1.0.2": True, "10.2.0.2": True, "10.3.0.2": False}


def _state_by_address(tree) -> dict[str, bool]:
    return {
        address.ip: interface.enabled
        for interface in tree.interfaces
        for address in interface.ipv4_addresses
        if address.ip in UP
    }


class TestTheClassifier:
    @pytest.mark.parametrize(("name", "index"), [
        ("vlan101", 101),
        ("VLAN101", 101),
        ("vlan 101", 101),
        ("vlan1", 1),
        ("vlan4094", 4094),
    ])
    def test_a_vlan_interface(self, name: str, index: int) -> None:
        identity = port_names.classify_port_name(name)
        assert (identity.kind, identity.index) == ("svi", index)

    @pytest.mark.parametrize("name", [
        "vlan",
        "vlan12345",
        "vlan 12345",
        "vlan" + chr(0x661) + chr(0x660) + chr(0x661),  # Arabic-Indic 101
        "vlan" + "9" * 5000,
        "vlanx101",
    ])
    def test_not_a_vlan_interface(self, name: str) -> None:
        assert port_names.classify_port_name(name).kind == "unknown"


class TestTheParser:
    def test_each_is_up_or_down_as_stated(self) -> None:
        assert _state_by_address(AOSCX.parse(TEXT)) == UP

    def test_the_name_is_the_one_the_config_writes(self) -> None:
        names = [i.name for i in AOSCX.parse(TEXT).interfaces]
        assert names == ["vlan101", "vlan 102", "vlan103"]


#: TEXT as later releases print it, every header ``interface vlan <id>``.
SPACED = TEXT.replace("interface vlan1", "interface vlan 1")

#: The targets that write no VLAN interface from AOS-CX, by either
#: spelling (they say so in the job; that is not this module's matter).
WRITES_NO_VLAN_INTERFACE = {"cisco_iosxr", "vyos"}


def _held(target: str, text: str) -> tuple[dict[str, bool], object]:
    job = run_plan_with_checked_names(AOSCX, get_codec(target), text, port_rename_map={})
    return _state_by_address(get_codec(target).parse(job.rendered)), job


@pytest.mark.parametrize("target", list_public_codecs())
def test_onto_every_codec_each_is_up_or_down_as_stated(target: str) -> None:
    held, job = _held(target, TEXT)
    assert "vlan101" not in job.untranslated_ports
    assert "vlan103" not in job.untranslated_ports
    # The output holds what it holds for the spelling of later releases.
    assert held == _held(target, SPACED)[0]
    if target in WRITES_NO_VLAN_INTERFACE:
        assert held == {}
        return
    # Not every target's parser gives a VLAN interface back as an
    # interface (Junos holds an IRB unit's address on its VLAN; AOS-S
    # writes no disabled VLAN interface and says so), but each one it
    # gives back is up or down as the source states.
    assert held, target
    for address, up in held.items():
        assert up is UP[address], (target, address)


def test_between_two_aoscx_configs_the_name_is_as_written() -> None:
    job = run_plan_with_checked_names(AOSCX, AOSCX, TEXT, port_rename_map={})
    headers = [ln for ln in job.rendered.splitlines() if ln.startswith("interface vlan")]
    assert headers == ["interface vlan101", "interface vlan 102", "interface vlan103"]


def test_the_spaced_text_is_the_other_spelling() -> None:
    assert SPACED.count("interface vlan 10") == 3
    assert "interface vlan1" not in SPACED


class TestTheChecksCanFail:
    def test_with_the_old_pattern_the_interface_is_down(self, monkeypatch) -> None:
        import re

        old = tuple(
            (re.compile(r"^vlan[^\S\n]+(\d+)$", re.IGNORECASE), kind)
            if kind == "svi" else (pattern, kind)
            for pattern, kind in port_names._LOGICAL_RES
        )
        monkeypatch.setattr(port_names, "_LOGICAL_RES", old)
        assert _state_by_address(AOSCX.parse(TEXT)) != UP
        job = run_plan_with_checked_names(
            AOSCX, get_codec("cisco_iosxe_cli"), TEXT, port_rename_map={},
        )
        assert _state_by_address(get_codec("cisco_iosxe_cli").parse(job.rendered)) != UP
