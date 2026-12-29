"""``vme`` is the management interface of an EX or QFX Virtual Chassis, or
of one such switch.  Juniper: it "is accessed via the ``me0`` port" on an EX
and via ``em0`` on a QFX, so it is the target's management port, as those are.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

JUNOS = "juniper_junos"
OTHERS = sorted(set(list_public_codecs()) - {JUNOS})
_HEAD = "set system host-name H\n"
_FRONT = "set interfaces ge-0/0/1 unit 0 family inet address 198.51.100.1/24\n"
_OWN = "192.0.2.5"

#: The management port of each platform, typed from its own grammar: the line
#: that opens it in an output.  The rest have no name for one.
OPENS = {
    "arista_eos": "interface Management1",
    "aruba_aoscx": "interface mgmt",
    "aruba_aoss": "oobm",
    "cisco_iosxr": "interface MgmtEth0/RP0/CPU0/0",
    "cisco_nxos": "interface mgmt0",
    "dell_os10": "interface mgmt1/1/1",
    "fortigate_cli": 'edit "mgmt1"',
    "opnsense": "<opt_mgmt>",
}
NO_NAME_FOR_IT = {"cisco_iosxe", "cisco_iosxe_cli", "mikrotik_routeros", "vyos"}


def _address(name: str, ip: str = _OWN) -> str:
    return f"set interfaces {name} unit 0 family inet address {ip}/24\n"


def _job(text: str, target: str, **ports: str | None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(JUNOS), get_codec(target), _HEAD + text, port_rename_map=dict(ports)
    )


def _lines(job: MigrationJob) -> list[str]:
    return [line.strip() for line in (job.rendered or "").splitlines()]


@pytest.mark.parametrize("name", ["vme", "vme.0", "VME"])
def test_it_is_read_as_me0_is(name: str) -> None:
    codec = get_codec(JUNOS)
    read, me0 = codec.classify_port_name(name), codec.classify_port_name("me0")
    assert (read.kind, read.port) == (me0.kind, me0.port) == ("mgmt", 0)
    assert read.original == name


@pytest.mark.parametrize("name", ["vme0", "vme1", "xvme", "vme.", "vmem"])
def test_another_name_is_not(name: str) -> None:
    assert get_codec(JUNOS).classify_port_name(name).kind == "unknown"


def test_each_target_is_in_one_of_the_tables() -> None:
    assert sorted(OPENS.keys() | NO_NAME_FOR_IT) == OTHERS
    assert not OPENS.keys() & NO_NAME_FOR_IT


@pytest.mark.parametrize("target", sorted(OPENS))
def test_it_is_the_targets_management_port(target: str) -> None:
    job = _job(_address("vme") + _FRONT, target)
    assert OPENS[target] in _lines(job)
    assert "vme" not in (job.rendered or "").lower()
    assert _OWN in (job.rendered or "")
    assert not (job.untranslated_ports or job.unresolved_ports or job.fused_ports)


@pytest.mark.parametrize("target", ["arista_eos", "aruba_aoscx", "cisco_nxos", "dell_os10"])
def test_the_job_is_completed(target: str) -> None:
    assert _job(_address("vme") + _FRONT, target).status.value == "completed"


@pytest.mark.parametrize("target", sorted(NO_NAME_FOR_IT))
def test_a_target_with_no_name_for_it_leaves_it_out_and_says_so(target: str) -> None:
    job = _job(_address("vme") + _FRONT, target)
    assert job.unresolved_ports == ["vme"]
    assert job.status.value == "partial"
    assert "vme" not in (job.rendered or "").lower()
    assert _OWN not in (job.rendered or "")


#: What a management port is given beside its address.
_BESIDE = {
    "address": _address("%s"),
    "dhcp": "set interfaces %s unit 0 family inet dhcp\n",
    "description": _address("%s") + 'set interfaces %s description "oob"\n',
    "filter": (
        _address("%s") + "set interfaces %s unit 0 family inet filter input F\n"
        "set firewall family inet filter F term a then accept\n"
    ),
    "gateway": _address("%s") + "set routing-options static route 0.0.0.0/0 next-hop 192.0.2.1\n",
}


@pytest.mark.parametrize("target", OTHERS)
@pytest.mark.parametrize("what", sorted(_BESIDE))
def test_the_output_is_the_one_of_me0(what: str, target: str) -> None:
    vme, me0 = (_job(_BESIDE[what].replace("%s", name) + _FRONT, target) for name in ("vme", "me0"))
    assert vme.rendered == me0.rendered
    assert vme.status == me0.status
    assert [row.replace("vme", "me0") for row in vme.dropped_tier3_sections] == list(
        me0.dropped_tier3_sections
    )


@pytest.mark.parametrize("other", ["me0", "em0"])
def test_the_port_under_two_names_is_said(other: str) -> None:
    job = _job(_address("vme") + _address(other, "192.0.2.6"), "arista_eos")
    assert {name: sorted(of) for name, of in job.fused_ports.items()} == {
        "Management1": sorted(["vme", other])
    }
    assert job.status.value == "partial"


def test_an_entry_settles_the_two() -> None:
    job = _job(_address("vme") + _address("me0", "192.0.2.6"), "arista_eos", me0=None)
    assert job.status.value == "completed"
    assert _OWN in (job.rendered or "")
    assert "192.0.2.6" not in (job.rendered or "")


def test_an_entry_stands_over_the_name() -> None:
    lines = _lines(_job(_address("vme"), "arista_eos", vme="Management2"))
    assert "interface Management2" in lines
    assert "interface Management1" not in lines


def test_junos_onto_junos_keeps_it() -> None:
    job = _job(_address("vme") + _FRONT, JUNOS)
    assert job.status.value == "completed"
    assert _address("vme").strip() in _lines(job)


@pytest.mark.parametrize("source", sorted(OPENS))
def test_no_other_platforms_management_port_becomes_it(source: str) -> None:
    """The formatter of Junos names a management port ``em<n>``, whatever
    port of a source it is asked for."""
    source_codec, junos = get_codec(source), get_codec(JUNOS)
    names = {
        "arista_eos": ["Management0", "Management1", "Management2"],
        "aruba_aoscx": ["mgmt"],
        "aruba_aoss": ["oobm"],
        "cisco_iosxr": ["MgmtEth0/RP0/CPU0/0", "MgmtEth0/RP1/CPU0/0"],
        "cisco_nxos": ["mgmt0"],
        "dell_os10": ["mgmt1/1/1"],
        "fortigate_cli": ["mgmt", "mgmt1", "mgmt2"],
        "opnsense": ["opt_mgmt"],
    }[source]
    for name in names:
        assert "vme" not in (junos.format_port_identity(source_codec.classify_port_name(name)) or "")


def test_no_output_of_a_management_port_has_it() -> None:
    text = "hostname H\n!\ninterface Management1\n   ip address 192.0.2.5/24\n!\n"
    job = run_plan_with_checked_names(
        get_codec("arista_eos"), get_codec(JUNOS), text, port_rename_map={}
    )
    assert _OWN in (job.rendered or "")
    assert "vme" not in (job.rendered or "")
