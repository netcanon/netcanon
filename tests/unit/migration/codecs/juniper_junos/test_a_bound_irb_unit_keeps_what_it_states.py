"""An IRB unit bound to a VLAN (``set vlans <name> l3-interface
irb.<vid>``) is folded onto the VLAN record only where it states
nothing that record does not hold: its IPv4 addresses, its kind, and a
``vlan-id`` that is the VLAN's own (the renderer writes one).  Up to
0.8.2 the fold asked a list of fields typed by hand, and a unit with a
VRRP group or a DHCP client was folded and lost it -- Junos to Junos
included -- in jobs that said ``completed``.

Held here: the predicate over every field of the schema, with a value
for each typed by hand; the tree of each form, typed by hand; and every
public codec as a target, its output read back with its own parser.
Which targets give the group back is pinned by name; a target that
does not give the DHCP client back says so in its job.  Each check
is handed the defect it is for.
"""

from __future__ import annotations

import sys

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalIPv6Address,
    CanonicalVRRPGroup,
)
from netcanon.migration.codecs.juniper_junos import parse as junos_parse
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

JUNOS = get_codec("juniper_junos")

#: A value for each field of an interface that a VLAN record does not
#: hold, typed by hand.  Compared with the schema, so a field added to
#: the interface fails here until it has a value.
_NOT_HELD = {
    "default_name": "ge-0/0/0",
    "zone_key": "trust",
    "description": "uplink",
    "enabled": False,
    "mtu": 9000,
    "ip_mtu": 9000,
    "ipv6_mtu": 9000,
    "ipv6_addresses": [CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64)],
    "switchport_mode": "access",
    "access_vlan": 5,
    "dot1q_vlan": 11,
    "dot1q_inner_vlan": 8,
    "dot1q_native": True,
    "trunk_allowed_vlans": [5],
    "trunk_native_vlan": 5,
    "voice_vlan": 5,
    "lag_member_of": "ae0",
    "vlan_parent": "ge-0/0/0",
    "dhcp_client": True,
    "dhcp_client_v6": "stateful",
    "tunnel_type": "gre",
    "tunnel_source_address": "192.0.2.1",
    "tunnel_source_interface": "lo0",
    "tunnel_destination": "192.0.2.2",
    "vrf": "BLUE",
    "kind": "vlan",
    "vrrp_groups": [CanonicalVRRPGroup(group_id=1, virtual_ips=["10.0.0.1"])],
    # Only the FortiOS parser sets it, so a unit the Junos parser made
    # never carries it; were one to, a VLAN record could not hold it.
    "hardware_switch_member": True,
}

_ADDRESS = [CanonicalIPv4Address(ip="10.10.0.2", prefix_length=24)]


def _the_old_list(iface: CanonicalInterface, vid: int) -> bool:
    """The check the fold made up to 0.8.2, for the tests that hand
    each check its defect."""
    del vid
    return bool(
        iface.vrf
        or iface.description
        or iface.ipv6_addresses
        or iface.lag_member_of
        or iface.mtu is not None
        or iface.ip_mtu is not None
        or iface.ipv6_mtu is not None
        or not iface.enabled
    )


class TestThePredicate:
    def test_the_table_is_the_schema(self) -> None:
        assert set(_NOT_HELD) == (
            set(CanonicalInterface.model_fields) - junos_parse._A_FOLD_KEEPS
        )

    @pytest.mark.parametrize("field", sorted(_NOT_HELD))
    def test_a_field_the_vlan_does_not_hold_keeps_the_unit(self, field: str) -> None:
        iface = CanonicalInterface(name="irb.10", ipv4_addresses=_ADDRESS, **{field: _NOT_HELD[field]})
        assert junos_parse._states_more_than_a_vlan_holds(iface, 10)

    @pytest.mark.parametrize("dot1q", [None, 10])
    def test_what_the_vlan_holds_folds(self, dot1q: int | None) -> None:
        iface = CanonicalInterface(
            name="irb.10", interface_type="ianaift:l3ipvlan",
            ipv4_addresses=_ADDRESS, dot1q_vlan=dot1q,
        )
        assert not junos_parse._states_more_than_a_vlan_holds(iface, 10)

    def test_the_old_list_missed_a_group_and_a_client(self) -> None:
        for field in ("vrrp_groups", "dhcp_client"):
            iface = CanonicalInterface(name="irb.10", **{field: _NOT_HELD[field]})
            assert not _the_old_list(iface, 10), field


_BOUND = (
    "set system host-name sw1\n"
    "set vlans V10 vlan-id 10\n"
    "set vlans V10 l3-interface irb.10\n"
    "set vlans V20 vlan-id 20\n"
    "set vlans V20 l3-interface irb.20\n"
)

#: Each form, and what it means, typed by hand: the unit kept (its
#: name, its addresses, its groups as (id, addresses, priority), and
#: whether it is a DHCP client), or ``None`` where it is folded; and the
#: addresses VLAN 10 holds.
_FORMS = {
    "a group on the unit": (
        "set interfaces irb unit 10 family inet address 10.10.0.2/24 "
        "vrrp-group 10 virtual-address 10.10.0.1\n"
        "set interfaces irb unit 10 family inet address 10.10.0.2/24 "
        "vrrp-group 10 priority 120\n",
        ("irb.10", ["10.10.0.2"], [(10, ["10.10.0.1"], 120)], False),
        [],
    ),
    "a group on the dotted name": (
        "set interfaces irb.10 unit 0 family inet address 10.10.0.2/24 "
        "vrrp-group 10 virtual-address 10.10.0.1\n",
        ("irb.10", ["10.10.0.2"], [(10, ["10.10.0.1"], 100)], False),
        [],
    ),
    "a DHCP client": (
        "set interfaces irb unit 10 family inet dhcp\n",
        ("irb.10", [], [], True),
        [],
    ),
    "an address alone": (
        "set interfaces irb unit 10 family inet address 10.10.0.2/24\n",
        None,
        ["10.10.0.2"],
    ),
    "the renderer's own vlan-id": (
        "set interfaces irb unit 10 family inet address 10.10.0.2/24\n"
        "set interfaces irb unit 10 vlan-id 10\n",
        None,
        ["10.10.0.2"],
    ),
}


def _check_the_tree(lines: str, unit, vlan_addresses: list[str]) -> None:
    tree = JUNOS.parse(_BOUND + lines)
    kept = [
        (
            i.name,
            [a.ip for a in i.ipv4_addresses],
            [(g.group_id, g.virtual_ips, g.priority) for g in i.vrrp_groups],
            i.dhcp_client,
        )
        for i in tree.interfaces
        if i.name.startswith("irb")
    ]
    assert kept == ([] if unit is None else [unit])
    vlan = next(v for v in tree.vlans if v.id == 10)
    assert [a.ip for a in vlan.ipv4_addresses] == vlan_addresses


class TestTheTree:
    @pytest.mark.parametrize("form", sorted(_FORMS))
    def test_each_form(self, form: str) -> None:
        _check_the_tree(*_FORMS[form])

    @pytest.mark.parametrize("form", ["a group on the unit", "a group on the dotted name", "a DHCP client"])
    def test_with_the_old_list_the_unit_is_folded(self, form: str, monkeypatch) -> None:
        monkeypatch.setattr(junos_parse, "_states_more_than_a_vlan_holds", _the_old_list)
        with pytest.raises(AssertionError):
            _check_the_tree(*_FORMS[form])


#: A source with one bound unit that holds a group and one that is a
#: DHCP client, behind a trunk that carries both VLANs.
TEXT = (
    "set system host-name sw1\n"
    "set vlans V101 vlan-id 101\n"
    "set vlans V101 l3-interface irb.101\n"
    "set vlans V102 vlan-id 102\n"
    "set vlans V102 l3-interface irb.102\n"
    "set interfaces irb unit 101 family inet address 10.1.0.2/16 "
    "vrrp-group 101 virtual-address 10.1.0.1\n"
    "set interfaces irb unit 101 family inet address 10.1.0.2/16 "
    "vrrp-group 101 priority 120\n"
    "set interfaces irb unit 102 family inet dhcp\n"
    "set interfaces ge-0/0/1 unit 0 family ethernet-switching interface-mode trunk\n"
    "set interfaces ge-0/0/1 unit 0 family ethernet-switching vlan members [ V101 V102 ]\n"
)

#: The targets that give the group back, measured.  The others write
#: no VLAN interface from a Junos source (IOS XR, VyOS) or no VRRP
#: group (AOS-CX; OPNsense, which writes CARP), each in a job that is
#: not ``completed``.
GIVES_THE_GROUP_BACK = {
    "arista_eos", "aruba_aoss", "cisco_iosxe", "cisco_iosxe_cli", "cisco_nxos",
    "dell_os10", "fortigate_cli", "juniper_junos", "mikrotik_routeros",
}

#: Where a target writes no DHCP client on a VLAN interface in a job
#: that is otherwise ``completed``, its capability matrix declares the
#: path, and the job lists it.  (No target does since AOS-S, NX-OS and
#: OS10 write one.)
_DHCP_CLIENT = "/interfaces/interface/dhcp-client"


def _job(target: str):
    return run_plan_with_checked_names(JUNOS, get_codec(target), TEXT, port_rename_map={})


def _what_comes_back(target: str, rendered: str) -> tuple[bool, bool]:
    """Whether the target's parser gives back the group, on the
    interface that holds the unit's own address, and a DHCP client."""
    tree = get_codec(target).parse(rendered)
    group = any(
        any(a.ip == "10.1.0.2" for a in i.ipv4_addresses)
        and any(
            g.group_id == 101 and g.virtual_ips == ["10.1.0.1"] and g.priority == 120
            for g in i.vrrp_groups
        )
        for i in tree.interfaces
    )
    client = any(i.dhcp_client for i in tree.interfaces)
    return group, client


def _said(job, path: str) -> bool:
    """Whether *job*'s validation lists *path* as lost."""
    report = job.validation
    return report is not None and any(
        entry.path == path for entry in [*report.lossy_paths, *report.unsupported_paths]
    )


def _check_the_group(target: str) -> None:
    job = _job(target)
    group, _ = _what_comes_back(target, job.rendered)
    assert group == (target in GIVES_THE_GROUP_BACK), target
    if not group:
        assert job.status.value != "completed", target


def _check_the_client(target: str) -> None:
    job = _job(target)
    _, client = _what_comes_back(target, job.rendered)
    if not client and job.status.value == "completed":
        assert _said(job, _DHCP_CLIENT), target


@pytest.mark.parametrize("target", list_public_codecs())
def test_no_completed_job_hides_what_the_unit_states(target: str) -> None:
    _check_the_group(target)
    _check_the_client(target)


def test_junos_to_junos_gives_both_back() -> None:
    assert _what_comes_back("juniper_junos", _job("juniper_junos").rendered) == (True, True)


def test_the_pin_is_public_codecs() -> None:
    public = set(list_public_codecs())
    assert public >= GIVES_THE_GROUP_BACK


def test_with_the_old_list_a_completed_job_hides_the_group(monkeypatch) -> None:
    monkeypatch.setattr(junos_parse, "_states_more_than_a_vlan_holds", _the_old_list)
    with pytest.raises(AssertionError):
        _check_the_group("cisco_iosxe_cli")


def test_with_the_old_list_a_completed_job_hides_the_client(monkeypatch) -> None:
    monkeypatch.setattr(junos_parse, "_states_more_than_a_vlan_holds", _the_old_list)
    with pytest.raises(AssertionError):
        _check_the_client("arista_eos")


def test_a_completed_job_that_does_not_say_it_fails(monkeypatch) -> None:
    # No target loses the client in a job that says ``completed`` (NX-OS
    # was the last to), so the check is handed one: the EOS job, whose
    # client comes back, with its line taken out and nothing said.
    real = _job

    def unsaid(target: str):
        job = real(target)
        assert job.status.value == "completed", target
        lines = job.rendered.splitlines()
        kept = [ln for ln in lines if ln.strip() != "ip address dhcp"]
        assert len(kept) < len(lines), target
        job.rendered = "\n".join(kept) + "\n"
        job.validation.lossy_paths = [
            entry for entry in job.validation.lossy_paths if entry.path != _DHCP_CLIENT
        ]
        return job

    monkeypatch.setattr(sys.modules[__name__], "_job", unsaid)
    with pytest.raises(AssertionError):
        _check_the_client("arista_eos")
