"""An OPNsense VLAN device carries the VLAN of its ``<tag>``, whatever its name.

An OPNsense ``<vlan>`` names its device (``<vlanif>``) apart from its
tag, and the VLAN form takes ``vlan0`` and digits and dots for a name:
``vlan0.5`` may carry tag 10.  The port-name translator read the digits
after the dot as the VLAN, so such a device on a bridge came out as the
VLAN interface of VLAN 5 (``interface Vlan5``, ``irb`` unit 5, RouterOS
``vlan-id=5``) carrying VLAN 10's address, while VLAN 10 was written
with nothing on it -- in jobs that said nothing of it.

The translator now takes the VLAN of a VLAN device from the VLAN the
parser named after the device, and the pipeline moves a VLAN's label to
its name only after the translator has read that name.

Two readings, neither of which asks the translator: the output for
``vlan0.5`` of tag 10 is the output for ``vlan0.10`` of tag 10, on
every target, once the device's name is swapped; and no output names a
VLAN interface of VLAN 5, by a pattern typed here.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.port_names import translate_port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

TARGETS = sorted(name for name in list_public_codecs() if name != "opnsense")


def _config(device: str, tag: int = 10) -> str:
    return f"""<opnsense>
<interfaces>
<lan><if>igb0</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>
<opt1><if>{device}</if><enable>1</enable><descr>USERS</descr><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1>
</interfaces>
<bridges><bridged><bridgeif>bridge0</bridgeif><members>lan</members></bridged></bridges>
<vlans><vlan><if>bridge0</if><tag>{tag}</tag><vlanif>{device}</vlanif><descr>users</descr></vlan></vlans>
</opnsense>
"""


def _job(target: str, device: str):
    return run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target), _config(device), port_rename_map={},
    )


#: A VLAN interface of VLAN 5 in any target's grammar: ``interface
#: Vlan5`` / ``vlan5`` / ``vlan 5``, an ``irb`` unit 5, RouterOS
#: ``vlan-id=5``, FortiOS ``set vlanid 5``, a NETCONF ``<name>Vlan5``.
_VLAN_5 = re.compile(r"(?i)(?:\bvlan ?|\bunit |vlan-id=|\bvlanid )5\b")


@pytest.mark.parametrize("target", TARGETS)
def test_the_device_is_written_as_the_device_named_for_its_tag(target: str) -> None:
    named_otherwise = _job(target, "vlan0.5")
    named_for_its_tag = _job(target, "vlan0.10")
    assert named_otherwise.rendered.replace("vlan0.5", "vlan0.10") == named_for_its_tag.rendered
    assert named_otherwise.status == named_for_its_tag.status


@pytest.mark.parametrize("target", TARGETS)
def test_no_output_names_the_vlan_of_the_devices_digits(target: str) -> None:
    assert not _VLAN_5.search(_job(target, "vlan0.5").rendered)


def test_the_pattern_finds_what_the_old_rule_wrote() -> None:
    """What the translator wrote before, on four targets."""
    for line in (
        "interface Vlan5", "set interfaces irb unit 5 family inet address 198.51.100.1/24",
        "add comment=\"USERS\" interface=bridge0 name=vlan5 vlan-id=5", "interface vlan5",
    ):
        assert _VLAN_5.search(line), line
    assert not _VLAN_5.search("<vlanif>vlan0.5</vlanif> 198.51.100.1/24 vlan 10")


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "arista_eos", "juniper_junos"])
def test_the_translator_names_the_device_by_its_vlan(target: str) -> None:
    tree = get_codec("opnsense").parse(_config("vlan0.5"))
    assert [(v.id, v.name) for v in tree.vlans] == [(10, "vlan0.5")]
    result = translate_port_names(tree, get_codec("opnsense"), get_codec(target), {})
    assert result.applied["vlan0.5"] == get_codec(target).format_port_identity(
        get_codec("opnsense").classify_port_name("vlan0.10"),
    )


def test_a_vlan_interface_named_for_its_vlan_on_a_platform_that_names_vlans_freely() -> None:
    """IOS-XE ``Vlan20`` is VLAN 20's interface, whatever VLAN is
    called ``Vlan20``: the VLAN of a device is read only where the
    config states the device apart from the VLAN, on a parent."""
    text = (
        "vlan 10\n name Vlan20\n!\nvlan 20\n!\n"
        "interface Vlan20\n ip address 198.51.100.1 255.255.255.0\n!\nend\n"
    )
    tree = get_codec("cisco_iosxe_cli").parse(text)
    translate_port_names(tree, get_codec("cisco_iosxe_cli"), get_codec("arista_eos"), {})
    assert [iface.name for iface in tree.interfaces] == ["Vlan20"]
