"""A profile an interface takes is the interface's lines.

An NX-OS ``port-profile`` and an IOS-XE interface ``template`` are
stanzas whose lines an interface takes by one line of its own
(``inherit port-profile <name>``, ``source template <name>``); the
running config prints that line under the interface and not the lines
it gives.  Unread (up to 0.8.1), a port that took its mode and its VLANs
from one had neither in any output, in jobs that said ``completed``.
Now the profile is written out into each interface that takes it, ahead
of the interface's own lines, which hold, and what is not written out is
a row: a profile the text does not define, an NX-OS profile not ``state
enabled``, a profile taken from a profile past four levels or round a
loop, and an IOS-XE template that sources another.

What the vendor says, which the expected values below are written from:
on NX-OS, commands entered under the interface take precedence over the
profile's, a profile is applied only once it is enabled, a profile
inherited into another is overridden by the inheriting one's own
commands, and four levels of inheritance are supported; on IOS-XE a
template bound with ``source template`` is applied below the
interface's own configuration, and the system's built-in templates are
not printed in the running config until they are changed.

See also :mod:`netcanon.migration.codecs._helpers`
(``with_profiles_written_out``) and ``tests/unit/migration/test_limits.py``
(the lines written out are counted first).
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

NXOS = "cisco_nxos"
IOS = "cisco_iosxe_cli"


def _port(tree, name: str):
    return next(i for i in tree.interfaces if i.name == name)


def _nxos(body: str) -> str:
    return "hostname n1\nfeature interface-vlan\nvlan 10,20,30\n" + body


_BASE = (
    "port-profile type ethernet BASE\n"
    "  switchport\n"
    "  switchport mode trunk\n"
    "  switchport trunk allowed vlan 10,20\n"
    "  description from-base\n"
    "  state enabled\n"
)


class TestNxosPortProfile:
    def test_an_interface_takes_the_profiles_lines(self) -> None:
        tree = get_codec(NXOS).parse(_nxos(
            _BASE + "interface Ethernet1/1\n  inherit port-profile BASE\n"
        ))
        port = _port(tree, "Ethernet1/1")
        assert (port.switchport_mode, port.trunk_allowed_vlans) == ("trunk", [10, 20])
        assert port.description == "from-base"
        assert not any("port-profile" in row for row in tree.dropped_tier3_sections)

    def test_the_interfaces_own_line_holds(self) -> None:
        tree = get_codec(NXOS).parse(_nxos(
            _BASE
            + "interface Ethernet1/1\n  inherit port-profile BASE\n"
            + "  description own\n  switchport trunk allowed vlan 30\n"
        ))
        port = _port(tree, "Ethernet1/1")
        assert (port.description, port.trunk_allowed_vlans) == ("own", [30])

    def test_the_inheriting_profiles_own_line_holds(self) -> None:
        text = _nxos(
            _BASE
            + "port-profile type ethernet EDGE\n  inherit port-profile BASE\n"
            + "  switchport trunk allowed vlan 10\n  state enabled\n"
            + "interface Ethernet1/1\n  inherit port-profile EDGE\n"
        )
        port = _port(get_codec(NXOS).parse(text), "Ethernet1/1")
        assert (port.switchport_mode, port.trunk_allowed_vlans) == ("trunk", [10])

    def test_a_profile_not_enabled_is_left_out_and_said(self) -> None:
        tree = get_codec(NXOS).parse(_nxos(
            "port-profile type ethernet OFF\n  switchport\n  switchport access vlan 30\n"
            "interface Ethernet1/1\n  inherit port-profile OFF\n"
        ))
        assert _port(tree, "Ethernet1/1").access_vlan is None
        rows = [row for row in tree.dropped_tier3_sections if "OFF" in row]
        assert len(rows) == 1 and rows[0].startswith("disabled: port-profile OFF (")

    def test_a_profile_the_text_does_not_define_is_said(self) -> None:
        tree = get_codec(NXOS).parse(_nxos(
            "interface Ethernet1/1\n  inherit port-profile GONE\n  description d\n"
        ))
        assert _port(tree, "Ethernet1/1").description == "d"
        assert any(
            row.startswith("port-profile GONE (an interface inherits it")
            for row in tree.dropped_tier3_sections
        )

    def test_five_levels_and_a_loop_are_said(self) -> None:
        chain = "".join(
            f"port-profile type ethernet P{n}\n  inherit port-profile P{n + 1}\n  state enabled\n"
            for n in range(4)
        ) + "port-profile type ethernet P4\n  description deep\n  state enabled\n"
        tree = get_codec(NXOS).parse(_nxos(
            chain + "interface Ethernet1/1\n  inherit port-profile P0\n"
        ))
        assert _port(tree, "Ethernet1/1").description == ""
        assert "port-profile P3 inherit port-profile P4 (not read)" in tree.dropped_tier3_sections
        loop = (
            "port-profile type ethernet A\n  inherit port-profile B\n  description a\n  state enabled\n"
            "port-profile type ethernet B\n  inherit port-profile A\n  state enabled\n"
        )
        tree = get_codec(NXOS).parse(_nxos(loop + "interface Ethernet1/1\n  inherit port-profile A\n"))
        assert _port(tree, "Ethernet1/1").description == "a"
        assert "port-profile B inherit port-profile A (not read)" in tree.dropped_tier3_sections

    def test_the_profiles_header_is_no_unread_line(self) -> None:
        tree = get_codec(NXOS).parse(_nxos(_BASE))
        assert not any("port-profile" in row for row in tree.dropped_tier3_sections)
        assert all(i.name != "BASE" for i in tree.interfaces)


_PHONE = (
    "template PHONE\n"
    " switchport mode access\n"
    " switchport access vlan 10\n"
    " description from-template\n"
    "!\n"
)


def _ios(body: str) -> str:
    return "hostname s1\n!\nvlan 10\n!\nvlan 20\n!\n" + body + "end\n"


class TestIosxeTemplate:
    def test_an_interface_takes_the_templates_lines(self) -> None:
        tree = get_codec(IOS).parse(_ios(
            _PHONE + "interface GigabitEthernet1/0/1\n source template PHONE\n!\n"
        ))
        port = _port(tree, "GigabitEthernet1/0/1")
        assert (port.switchport_mode, port.access_vlan) == ("access", 10)
        assert port.description == "from-template"
        assert not any(row.startswith("template") for row in tree.dropped_tier3_sections)

    def test_the_interfaces_own_line_holds(self) -> None:
        tree = get_codec(IOS).parse(_ios(
            _PHONE
            + "interface GigabitEthernet1/0/1\n source template PHONE\n"
            + " switchport access vlan 20\n description own\n!\n"
        ))
        port = _port(tree, "GigabitEthernet1/0/1")
        assert (port.access_vlan, port.description) == (20, "own")

    def test_a_built_in_template_not_printed_is_said(self) -> None:
        tree = get_codec(IOS).parse(_ios(
            "interface GigabitEthernet1/0/1\n source template IP_PHONE_INTERFACE_TEMPLATE\n!\n"
        ))
        assert any(
            row.startswith("template IP_PHONE_INTERFACE_TEMPLATE (an interface sources it")
            for row in tree.dropped_tier3_sections
        )

    def test_a_template_that_sources_another_is_said(self) -> None:
        tree = get_codec(IOS).parse(_ios(
            "template OUTER\n source template PHONE\n description outer\n!\n"
            + _PHONE + "interface GigabitEthernet1/0/1\n source template OUTER\n!\n"
        ))
        assert _port(tree, "GigabitEthernet1/0/1").description == "outer"
        assert "template OUTER source template PHONE (not read)" in tree.dropped_tier3_sections


@pytest.mark.parametrize(("source", "text", "port"), [
    (NXOS, _nxos(_BASE + "interface Ethernet1/1\n  inherit port-profile BASE\n"), "Ethernet1/1"),
    (IOS, _ios(_PHONE + "interface GigabitEthernet1/0/1\n source template PHONE\n!\n"),
     "GigabitEthernet1/0/1"),
])
def test_the_profiles_vlans_reach_the_output(source: str, text: str, port: str) -> None:
    # Read back from the output by the platform's own parser: the port
    # holds what the profile gave it, and no line of the output opens a
    # profile.
    job = run_plan_with_checked_names(get_codec(source), get_codec(source), text, port_rename_map={})
    back = _port(get_codec(source).parse(job.rendered), port)
    if source == NXOS:
        assert (back.switchport_mode, back.trunk_allowed_vlans) == ("trunk", [10, 20])
        assert "port-profile" not in job.rendered
    else:
        assert (back.switchport_mode, back.access_vlan) == ("access", 10)
        assert "source template" not in job.rendered
        assert "\ntemplate " not in job.rendered
