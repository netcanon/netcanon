"""A port the output does not find by its hardware is said.

RouterOS finds a port by the name its device gave it: ``set [ find
default-name=ether1 ] name=WAN`` is the port ``ether1`` whatever it is
called.  A port written under any other name with no such line is a
port no device has.  The renderer writes no Ethernet line for a name
that reads as a bridge, a LAG or a VLAN interface (an IOS-XE port
given ``bridge1`` or ``bond1``; given ``vlan5`` it became a VLAN
interface on the OTHER port), and looks a name that is no factory name
up by itself (``WAN``; the ``qsfpplus48`` the translator makes of
Junos ``et-0/0/48``, which no MikroTik device names a port).  With no
devices declared every such job said ``completed``.  The job now lists
each port (``unbound_ports``) and is ``partial``
(``run_plan_with_checked_names``, which reads the output back with the
target's own parser).

The oracle here does not ask that parser: it reads the output as text,
with the factory names typed below from MikroTik's documentation, and
holds the job's list to it over every committed input onto RouterOS.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import netcanon.services.migration_pipeline as pipeline
from netcanon.migration.canonical.port_names import split_unit
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PUBLIC = sorted(list_public_codecs())
FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"

IOSXE = """hostname r1
interface GigabitEthernet1/0/1
 no switchport
 ip address 192.0.2.1 255.255.255.0
interface GigabitEthernet1/0/2
 no switchport
 ip address 198.51.100.1 255.255.255.0
"""

JUNOS = """set system host-name r1
set interfaces et-0/0/48 unit 0 family inet address 192.0.2.1/24
set interfaces xe-0/0/2 unit 0 family inet address 198.51.100.1/24
"""

#: VLAN devices on two ports, one of which has no zone of its own: its
#: only place in the output is as the parent of VLAN interfaces.
OPNSENSE = """<?xml version="1.0"?>
<opnsense>
  <system><hostname>fw</hostname></system>
  <interfaces>
    <lan><if>igb1</if><enable>1</enable><ipaddr>192.0.2.1</ipaddr><subnet>26</subnet></lan>
    <opt1><if>vlan01</if><enable>1</enable><ipaddr>198.51.100.1</ipaddr><subnet>26</subnet></opt1>
    <opt2><if>igb2_vlan30</if><enable>1</enable><ipaddr>198.51.100.65</ipaddr><subnet>26</subnet></opt2>
  </interfaces>
  <vlans version="1.0.0">
    <vlan uuid="fakeuuid-0001"><if>igb2</if><tag>20</tag><vlanif>vlan01</vlanif></vlan>
    <vlan uuid="fakeuuid-0002"><if>igb2</if><tag>30</tag><vlanif>igb2_vlan30</vlanif></vlan>
  </vlans>
</opnsense>
"""

#: The names a MikroTik device gives its own Ethernet ports, as its
#: documentation shows them ("Default configurations", "Ethernet",
#: "MikroTik wired interface compatibility"): typed here, not taken
#: from the codec.
_FACTORY = re.compile(
    r"(?:ether|sfp|combo|sfp-sfpplus|sfp28-)\d+"
    r"|(?:qsfpplus|qsfp28-|qsfp56-|qsfp56-dd-)\d+-\d+"
)
#: ``set [ find default-name=X ]``, with ``name=Y`` after it or not.
_BY_HARDWARE = re.compile(
    r'^set \[ find default-name=("[^"]*"|\S+) \](?:.*?\sname=("(?:[^"\\]|\\.)*"|\S+))?',
    re.MULTILINE,
)


def _job(source: str, text: str, port_map: dict, target: str = "mikrotik_routeros"):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=dict(port_map),
    )


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


def _found_in_text(rendered: str) -> set[str]:
    """The names the output finds a port by its hardware under, read
    as text: a ``default-name=`` line's name, and a factory name."""
    found = set()
    for factory, name in _BY_HARDWARE.findall(rendered):
        found.add(_unquote(name) if name else _unquote(factory))
    return found


def _in_text(rendered: str, name: str) -> bool:
    """Whether the output uses *name*: in a value, quoted or bare."""
    return re.search(
        r'(?:=|,)"?' + re.escape(name) + r'(?=["\s,]|$)', rendered, re.MULTILINE,
    ) is not None


def _tagged_in_the_source(source: str, text: str) -> set[str]:
    """The source's interfaces that carry an 802.1Q tag: each is written
    as a VLAN interface on its parent, not looked up as hardware."""
    return {
        iface.name for iface in get_codec(source).parse(text).interfaces
        if iface.dot1q_vlan is not None
    }


def _against_the_text(job, source: str, text: str, target: str = "mikrotik_routeros"):
    """What the job lists that the text shows found, and what the text
    shows unfound that the job does not list.  A name the output only
    refers to is found where it is a factory name: the device has a
    port under it as it ships."""
    rendered = job.rendered or ""
    found = _found_in_text(rendered)
    listed = set(job.unbound_ports)
    tagged = _tagged_in_the_source(source, text)
    spurious = {
        name for name, final in job.unbound_ports.items()
        if final in found or _FACTORY.fullmatch(final) or name in tagged
    }
    elsewhere = set(job.untranslated_ports) | set(job.unresolved_ports)
    for group in job.fused_ports.values():
        elsewhere.update(group)
    one_platform = (
        get_codec(source).capabilities.vendor_id
        == get_codec(target).capabilities.vendor_id
    )
    missing = set()
    for name in job.source_ports:
        if (
            name in listed or name in elsewhere or split_unit(name) is not None
            or name in (job.port_drops or ()) or name in tagged
        ):
            continue
        final = (job.port_renames or {}).get(name, name)
        if one_platform and final == name:
            continue
        if final not in found and not _FACTORY.fullmatch(final) and _in_text(rendered, final):
            missing.add(name)
    return spurious, missing


@pytest.mark.parametrize("name", ["bridge1", "bond1", "vlan5", "WAN", "my\nport"])
def test_a_port_given_a_name_no_line_finds_it_by(name: str) -> None:
    """An entry's name that holds a line break is listed as the output
    has it: the one-line pass writes each run of breaks as a space."""
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": name})
    assert job.unbound_ports == {"GigabitEthernet1/0/1": name.replace("\n", " ")}
    assert job.status.value == "partial"
    assert "no line of the output finds the port by" in job.error
    assert _against_the_text(job, "cisco_iosxe_cli", IOSXE) == (set(), set())


@pytest.mark.parametrize("entry", ["ether5", "sfp-sfpplus1", None])
def test_an_entry_that_names_the_hardware_settles_it(entry) -> None:
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": entry})
    assert job.unbound_ports == {}
    assert job.status.value == "completed"


def test_a_port_the_translator_gives_no_factory_name() -> None:
    """Junos ``et-0/0/48`` is ``qsfpplus48`` onto RouterOS, which no
    device names a port; MikroTik's QSFP+ ports are lanes."""
    job = _job("juniper_junos", JUNOS, {})
    assert job.unbound_ports == {"et-0/0/48": "qsfpplus48"}
    assert job.status.value == "partial"
    assert "find name=qsfpplus48" in job.rendered
    settled = _job("juniper_junos", JUNOS, {"et-0/0/48": "qsfpplus1-1"})
    assert (settled.unbound_ports, settled.status.value) == ({}, "completed")


def test_a_vlan_device_and_a_port_only_its_parent() -> None:
    """An OPNsense VLAN device is written as a VLAN interface on its
    parent, and a port that is only that parent is referred to by its
    factory name, which the device has as it ships: neither is listed."""
    job = _job("opnsense", OPNSENSE, {})
    renames = job.port_renames
    port = renames.get("igb2", "igb2")
    assert _FACTORY.fullmatch(port), renames
    assert f"set [ find default-name={port} ]" not in job.rendered
    assert f"interface={port} " in job.rendered
    assert job.unbound_ports == {}
    assert _against_the_text(job, "opnsense", OPNSENSE) == (set(), set())


def test_a_factory_name_a_line_gave_another_name(monkeypatch) -> None:
    """A port only referred to by its factory name is found -- unless a
    line of the output gave that port another name, and the factory
    name then finds nothing."""
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": "ether7"})
    assert "GigabitEthernet1/0/1" not in job.unbound_ports
    routeros = get_codec("mikrotik_routeros")
    referred = "/interface vlan\nadd interface=ether7 name=ether7.20 vlan-id=20\n"
    monkeypatch.setattr(pipeline, "_read_the_output", lambda *_args: routeros.parse(referred))
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": "ether7"})
    assert "GigabitEthernet1/0/1" not in job.unbound_ports
    renamed = "/interface ethernet\nset [ find default-name=ether7 ] name=WAN\n" + referred
    monkeypatch.setattr(pipeline, "_read_the_output", lambda *_args: routeros.parse(renamed))
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": "ether7"})
    assert job.unbound_ports.get("GigabitEthernet1/0/1") == "ether7"


@pytest.mark.parametrize("target", [t for t in PUBLIC if t != "mikrotik_routeros"])
def test_a_target_that_finds_a_port_by_its_name_is_not_asked(target: str) -> None:
    assert not get_codec(target).ports_keep_a_factory_name
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": "bridge1"}, target)
    assert job.unbound_ports == {}


def test_an_output_not_read_back_confirms_nothing(monkeypatch) -> None:
    monkeypatch.setattr(pipeline, "_read_the_output", lambda *_args: None)
    job = _job("cisco_iosxe_cli", IOSXE, {"GigabitEthernet1/0/1": "ether5"})
    assert set(job.unbound_ports) == {"GigabitEthernet1/0/1", "GigabitEthernet1/0/2"}
    assert job.status.value == "partial"


def _committed_inputs():
    for top in ("real", "synthetic"):
        for path in sorted(p for p in (FIXTURES / top).rglob("*") if p.is_file()):
            if path.suffix.lower() in {".md", ".json", ".yaml", ".yml", ".py"}:
                continue
            label = path.relative_to(FIXTURES).parts[1]
            codec = DIR_TO_CODEC_NAME.get(label, label)
            if label == "cisco_iosxe" and path.suffix.lower() == ".xml":
                codec = "cisco_iosxe"
            if codec in PUBLIC:
                yield codec, path


def test_every_committed_input_onto_routeros() -> None:
    """With no map, and with an entry that keeps a port's own name: the
    job lists no port the text shows found by its hardware, and leaves
    out none the text shows used and not found.  Between two RouterOS
    configs nothing stands to be listed."""
    asked = listed = 0
    for source, path in _committed_inputs():
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            names = get_codec(source).parse(text).interfaces
        except Exception:  # an input its own parser refuses
            continue
        maps = [{}]
        if names:
            maps.append({names[0].name: names[0].name})
        for port_map in maps:
            job = _job(source, text, port_map)
            if job.rendered is None:
                continue
            asked += 1
            listed += bool(job.unbound_ports)
            assert _against_the_text(job, source, text) == (set(), set()), (path.name, port_map)
            if source == "mikrotik_routeros" and not port_map:
                assert job.unbound_ports == {}, path.name
    assert asked > 100 and listed > 0, (asked, listed)


def test_the_oracle_catches_a_job_that_hides_one() -> None:
    job = _job("juniper_junos", JUNOS, {})
    job.unbound_ports = {}
    assert _against_the_text(job, "juniper_junos", JUNOS) == (set(), {"et-0/0/48"})
    job.unbound_ports = {"xe-0/0/2": "sfp-sfpplus2"}
    assert _against_the_text(job, "juniper_junos", JUNOS)[0] == {"xe-0/0/2"}
    tagged = _job("opnsense", OPNSENSE, {})
    tagged.unbound_ports = {"vlan01": tagged.port_renames["vlan01"]}
    assert _against_the_text(tagged, "opnsense", OPNSENSE)[0] == {"vlan01"}
