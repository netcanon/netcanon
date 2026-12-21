"""An entry of the port map is what the output shows, or the job says so.

An entry renames or drops a name of the source config: the tree is
changed as it says, and the job lists the name in ``port_renames`` or
``port_drops``.  A target that writes an interface from something the
entry does not change writes it all the same.  EOS, OS10, IOS-XE and
NX-OS write a VLAN interface for its VLAN, so a renamed one came out
under both names and a dropped one kept its address; AOS-S writes a
VLAN's address in the VLAN's stanza, by id; RouterOS took the VLAN id of
a VLAN interface from its new name, and moved the address onto that
VLAN.  Each such job said ``completed``.  A dropped VLAN interface now
takes its addresses off its VLAN's record, and a renamed one keeps its
VLAN or leaves it with them
(``test_a_renamed_vlan_interface.py``): the address is once in the
output, on the interface the entry names.

A renamed VLAN interface is still listed where the name makes it no
interface of a VLAN: ``interface users`` of an EOS output, and
``interface Vlan20`` with no VLAN 20.

The check reads the OUTPUT back with the target's own parser and finds
each entry's interface by the addresses it held alone in the source
(``MigrationJob.unshown_entries``).  These tests hold it to the cases
it is for, to the entries it must leave alone -- every public codec,
an entry that says what the translator would have written anyway, and
a port moved to another port of the target -- and on both paths, with
devices declared and with none.
"""

from __future__ import annotations

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration.canonical import port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import inventory_from_profile
from netcanon.migration.target_profiles import load_profiles_dir
from netcanon.models.migration import MigrationJobStatus
from netcanon.services import migration_pipeline
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_models,
)

_IOS = (
    "hostname r1\n"
    "vlan 10\n"
    "!\n"
    "interface GigabitEthernet1/0/1\n"
    " no switchport\n"
    " ip address 10.1.1.1 255.255.255.0\n"
    "!\n"
    "interface Vlan10\n"
    " ip address 10.10.0.1 255.255.255.0\n"
    "!\n"
)

_EOS = (
    "hostname s1\n"
    "vlan 10\n"
    "!\n"
    "interface Ethernet1\n"
    "   no switchport\n"
    "   ip address 10.1.1.1/24\n"
    "!\n"
    "interface Vlan10\n"
    "   ip address 10.10.0.1/24\n"
    "!\n"
    "interface Loopback1\n"
    "   ip address 10.0.0.1/32\n"
    "!\n"
)

_AOSS = (
    'hostname "s1"\n'
    "vlan 1\n"
    '   name "DEFAULT_VLAN"\n'
    "   untagged 1-4\n"
    "   exit\n"
    "vlan 10\n"
    '   name "V10"\n'
    "   ip address 10.10.0.1 255.255.255.0\n"
    "   exit\n"
)

_SAID = "entry(ies) of port_rename_map are not what the output shows"
_NO_VLAN_20 = "the interface of VLAN 20, which this config does not have"


def _job(source: str, target: str, text: str, entries: dict[str, str | None]):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=entries,
    )


def _read(job):
    return get_codec(job.target_codec).parse(job.rendered)


#: (source, target, text, entries, the source name held, words of what
#: the output has instead).
_HELD = [
    # The interface of a VLAN the config does not have: it is down, and
    # VLAN 10 has none.
    ("arista_eos", "arista_eos", _EOS, {"Vlan10": "Vlan20"}, "Vlan10", _NO_VLAN_20),
    ("cisco_iosxe_cli", "cisco_iosxe_cli", _IOS, {"Vlan10": "Vlan20"}, "Vlan10", _NO_VLAN_20),
    ("cisco_iosxe_cli", "aruba_aoss", _IOS, {"Vlan10": "Vlan20"}, "Vlan10", _NO_VLAN_20),
    ("cisco_iosxe_cli", "dell_os10", _IOS, {"Vlan10": "vlan20"}, "Vlan10", _NO_VLAN_20),
    ("aruba_aoss", "aruba_aoss", _AOSS, {"Vlan10": "Vlan20"}, "Vlan10", _NO_VLAN_20),
    # A name of no interface on a target that names a VLAN's by its id.
    ("arista_eos", "arista_eos", _EOS, {"Vlan10": "users"}, "Vlan10", "of VLAN 10 is Vlan10 there"),
    ("cisco_iosxe_cli", "cisco_nxos", _IOS, {"Vlan10": "users"}, "Vlan10", "of VLAN 10 is Vlan10 there"),
    ("cisco_iosxe_cli", "dell_os10", _IOS, {"Vlan10": "users"}, "Vlan10", "of VLAN 10 is vlan10 there"),
    ("cisco_iosxe_cli", "juniper_junos", _IOS, {"Vlan10": "users"}, "Vlan10", "of VLAN 10 is irb.10 there"),
]


@pytest.mark.parametrize(
    ("source", "target", "text", "entries", "name", "words"), _HELD,
    ids=[f"{c[0]}-{c[1]}-{c[4]}-{c[3][c[4]]}" for c in _HELD],
)
def test_an_entry_the_output_does_not_show_holds_the_job(
    source, target, text, entries, name, words,
) -> None:
    job = _job(source, target, text, entries)
    assert job.status is MigrationJobStatus.partial
    assert list(job.unshown_entries) == [name]
    assert words in job.unshown_entries[name]
    assert _SAID in job.error


#: (target, a port of the target's own shape for GigabitEthernet1/0/1).
_PORT_MOVED = [
    ("cisco_iosxe_cli", "GigabitEthernet1/0/2"),
    ("juniper_junos", "ge-0/0/5"),
    ("arista_eos", "Ethernet5"),
    ("mikrotik_routeros", "ether5"),
    ("opnsense", "igb1"),
    ("fortigate_cli", "port5"),
    ("vyos", "eth5"),
    ("cisco_iosxr", "GigabitEthernet0/0/0/5"),
    ("aruba_aoscx", "1/1/5"),
    ("cisco_nxos", "Ethernet1/5"),
]


@pytest.mark.parametrize(("target", "port"), _PORT_MOVED)
def test_a_port_moved_to_another_port_is_shown(target: str, port: str) -> None:
    job = _job("cisco_iosxe_cli", target, _IOS, {"GigabitEthernet1/0/1": port})
    assert job.unshown_entries == {}
    assert port in job.rendered


@pytest.mark.parametrize("target", list_public_codecs())
def test_an_entry_that_says_what_the_translator_wrote_is_shown(target: str) -> None:
    """Every name that held an address, entered as the translator wrote
    it: the output is the same, and no entry is listed."""
    base = _job("cisco_iosxe_cli", target, _IOS, {})
    entries = {
        name: base.port_renames.get(name, name)
        for name in base._source_addresses if name not in base.port_drops
    }
    assert entries, "the input holds no address the check can follow"
    job = _job("cisco_iosxe_cli", target, _IOS, entries)
    assert job.unshown_entries == {}
    assert job.rendered == base.rendered


_XR_UNIT = (
    "hostname r1\n"
    "interface GigabitEthernet0/0/0/1\n"
    " ipv4 address 10.1.1.1 255.255.255.0\n"
    "!\n"
    "interface GigabitEthernet0/0/0/1.35\n"
    " encapsulation dot1q 35\n"
    " ipv4 address 10.35.0.1 255.255.255.0\n"
    "!\n"
)


def test_a_unit_written_in_the_targets_own_form_is_shown() -> None:
    """AOS-S has no sub-interface: it writes a routed one as VLAN <tag>,
    tagged on its port, and says so.  An entry that names the unit as
    the translator did is not held for that."""
    base = _job("cisco_iosxr", "aruba_aoss", _XR_UNIT, {})
    unit = "GigabitEthernet0/0/0/1.35"
    entries = {unit: base.port_renames.get(unit, unit)}
    job = _job("cisco_iosxr", "aruba_aoss", _XR_UNIT, entries)
    assert "10.35.0.1" in job.rendered
    assert job.unshown_entries == {}
    assert job.rendered == base.rendered


def test_a_dropped_vlan_interface_routeros_writes_for_its_vlan_is_shown() -> None:
    """On RouterOS a VLAN interface IS the VLAN: it is written for the
    VLAN, with the dropped address gone.  Its name alone is no sign."""
    job = _job("cisco_iosxe_cli", "mikrotik_routeros", _IOS, {"Vlan10": None})
    assert "10.10.0.1" not in job.rendered
    assert job.unshown_entries == {}


@pytest.mark.parametrize("target", list_public_codecs())
@pytest.mark.parametrize(
    ("source", "text"),
    [("arista_eos", _EOS), ("cisco_iosxe_cli", _IOS), ("aruba_aoss", _AOSS)],
)
def test_a_dropped_vlan_interface_is_gone_from_every_output(source, text, target) -> None:
    """The VLAN holds its interface's address too, and a target writes
    a VLAN's address from there: the drop takes it off the VLAN."""
    assert "10.10.0.1" in text, "the input states no address for Vlan10"
    job = _job(source, target, text, {"Vlan10": None})
    assert "10.10.0.1" not in job.rendered
    assert job.port_drops == ["Vlan10"]
    assert job.unshown_entries == {}


def test_a_drop_leaves_another_vlan_its_address() -> None:
    """Two VLANs of two VRFs can have one address."""
    text = _EOS + "vlan 20\n!\ninterface Vlan20\n   vrf CUST\n   ip address 10.10.0.1/24\n!\n"
    job = _job("arista_eos", "arista_eos", text, {"Vlan10": None})
    assert job.rendered.count("10.10.0.1/24") == 1
    held = {v.id: [a.ip for a in v.ipv4_addresses] for v in _read(job).vlans}
    assert held == {10: [], 20: ["10.10.0.1"]}


def test_without_the_step_a_dropped_vlan_interface_comes_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(port_names, "_take_off_their_vlans", lambda intent, leaving: None)
    job = _job("arista_eos", "arista_eos", _EOS, {"Vlan10": None})
    assert job.status is MigrationJobStatus.partial
    assert job.unshown_entries == {
        "Vlan10": "dropped, and its address is on Vlan10 in the output",
    }


def test_a_dropped_loopback_is_shown() -> None:
    job = _job("arista_eos", "arista_eos", _EOS, {"Loopback1": None})
    assert job.unshown_entries == {}
    assert "10.0.0.1/32" not in job.rendered


def test_the_job_with_devices_declared_says_it_too() -> None:
    profiles = load_profiles_dir(LIBRARY_DIR / "target_profiles")
    device = inventory_from_profile(profiles["arista_eos/DCS-7050SX-64"])
    job = run_plan_with_models(
        get_codec("arista_eos"), get_codec("arista_eos"), _EOS, device, device,
        port_rename_map={"Vlan10": "Vlan20"},
    )
    assert job.status is MigrationJobStatus.partial
    assert list(job.unshown_entries) == ["Vlan10"]
    assert _SAID in job.error


def test_an_output_that_cannot_be_read_is_said(monkeypatch) -> None:
    """No read, no claim: the job says the entries were not looked for,
    and lists none."""
    monkeypatch.setattr(migration_pipeline, "_read_the_output", lambda *a, **k: None)
    job = _job("arista_eos", "arista_eos", _EOS, {"Vlan10": "Vlan20"})
    assert job.unshown_entries == {}
    assert any("no entry of port_rename_map was looked for" in w for w in job.warnings)


def test_a_map_with_no_entry_for_an_interface_with_an_address_reads_nothing(
    monkeypatch,
) -> None:
    """Only an entry for a name that held an address is looked for: the
    output is not read for the rest."""
    calls: list[str] = []
    real = migration_pipeline._entries_not_shown

    def counted(*args, **kwargs):
        found, read = real(*args, **kwargs)
        calls.append("read" if read is not migration_pipeline._NOT_READ else "not read")
        return found, read

    monkeypatch.setattr(migration_pipeline, "_entries_not_shown", counted)
    _job("arista_eos", "arista_eos", _EOS, {"Ethernet9": "Ethernet10"})
    assert calls == ["not read"]
