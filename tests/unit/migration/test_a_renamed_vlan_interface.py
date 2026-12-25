"""A VLAN interface an entry of the port map renames is where the entry
says, once, and what the VLAN has instead is said.

A VLAN interface's name is what said which VLAN it is of.  An entry of
the port map can give it any name, and each renderer then found the VLAN
in its own way: Junos, OS10, EOS and IOS-XE wrote the address a second
time under the VLAN's own interface; RouterOS wrote ``/ip address`` on a
name no line defined, or made an interface of the VLAN it read in the
new name; FortiOS and OPNsense wrote an interface of no VLAN; AOS-CX and
Junos said ``completed`` over it.  The translator notes the VLAN now,
before any name is rewritten, and reads what the new name is on the
target.

Every case is read from the rendered OUTPUT: with the target's own
parser, by address, and as text.  What a name is on each platform is
typed by hand here.
"""

from __future__ import annotations

from collections import Counter

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration.canonical import port_names
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import inventory_from_profile
from netcanon.migration.target_profiles import load_profiles_dir
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_models,
)
from tests.unit.migration.test_a_review_line_holds_the_job import _captures

_V4 = "10.0.10.1"
_V6 = "2001:db8:10::1"
_OTHER = "10.0.20.1"

_SOURCE = (
    "hostname sw1\n"
    "vlan 10\n"
    " name staff\n"
    "vlan 20\n"
    " name voice\n"
    "!\n"
    "interface GigabitEthernet1/0/1\n"
    " switchport mode access\n"
    " switchport access vlan 10\n"
    "!\n"
    "interface Vlan10\n"
    f" ip address {_V4} 255.255.255.0\n"
    f" ipv6 address {_V6}/64\n"
    "!\n"
    "interface Vlan20\n"
    f" ip address {_OTHER} 255.255.255.0\n"
    "!\n"
)

#: Platforms that take any name for a VLAN interface and state its tag
#: on a line of its own, with the lines that make one of VLAN 10.
_FREE_NAMES = {
    "mikrotik_routeros": ("name=users vlan-id=10",),
    "fortigate_cli": ('edit "users"', "set vlanid 10"),
    "opnsense": ("<tag>10</tag>", "<vlanif>users</vlanif>"),
}

#: What each other platform calls the interface of VLAN 10; the ones
#: that have no such name (IOS XR routes a VLAN on a BVI, VyOS on a vif
#: of a port) are left out.
_ITS_OWN = {
    "arista_eos": "Vlan10",
    "aruba_aoscx": "vlan 10",
    "cisco_iosxe": "Vlan10",
    "cisco_iosxe_cli": "Vlan10",
    "cisco_nxos": "Vlan10",
    "dell_os10": "vlan10",
    "juniper_junos": "irb.10",
}

#: A port and a loopback of each target.
_OTHER_KINDS = {
    "arista_eos": ("Ethernet5", "Loopback7"),
    "aruba_aoscx": ("1/1/5", "loopback 7"),
    "aruba_aoss": ("1/5", "loopback7"),
    "cisco_iosxe": ("GigabitEthernet1/0/5", "Loopback7"),
    "cisco_iosxe_cli": ("GigabitEthernet1/0/5", "Loopback7"),
    "cisco_iosxr": ("GigabitEthernet0/0/0/5", "Loopback7"),
    "cisco_nxos": ("Ethernet1/5", "loopback7"),
    "dell_os10": ("ethernet1/1/5", "loopback7"),
    "fortigate_cli": ("port5",),
    "juniper_junos": ("ge-0/0/5", "lo0.7"),
    "mikrotik_routeros": ("ether5",),
    "opnsense": ("igb5",),
    "vyos": ("eth5", "lo"),
}

#: A sub-interface of each target that names one, with the line that
#: gives it the VLAN's tag (``None``: the name is the tag).
_SUB_INTERFACES = {
    "arista_eos": ("Ethernet5.10", "encapsulation dot1q vlan 10"),
    "cisco_iosxe_cli": ("GigabitEthernet1/0/5.10", "encapsulation dot1Q 10"),
    "cisco_iosxr": ("GigabitEthernet0/0/0/5.10", "encapsulation dot1q 10"),
    "cisco_nxos": ("Ethernet1/5.10", "encapsulation dot1q 10"),
    "juniper_junos": ("ge-0/0/5.10", "set interfaces ge-0/0/5 unit 10 vlan-id 10"),
    "vyos": ("eth5.10", None),
}

#: What each target that has one calls the interface of VLAN 30.
_OF_VLAN_30 = {
    "arista_eos": "Vlan30",
    "aruba_aoscx": "vlan 30",
    "aruba_aoss": "Vlan30",
    "cisco_iosxe": "Vlan30",
    "cisco_iosxe_cli": "Vlan30",
    "cisco_nxos": "Vlan30",
    "dell_os10": "vlan30",
    "juniper_junos": "irb.30",
}


def _job(target: str, entries, text: str = _SOURCE, **more):
    return run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec(target), text,
        port_rename_map=entries, **more,
    )


def _on(job, ip: str) -> list[str]:
    """The interfaces of the output that carry *ip*, by the target's
    parser.  Unit 0 of a Junos port is the port."""
    read = get_codec(job.target_codec).parse(job.rendered)
    return [
        i.name.removesuffix(".0")
        for i in read.interfaces
        if ip in {a.ip for a in [*i.ipv4_addresses, *i.ipv6_addresses]}
    ]


def _ips(iface) -> set[str]:
    return {a.ip for a in [*iface.ipv4_addresses, *iface.ipv6_addresses]}


def _hold_the_address_once(job, name: str) -> None:
    """The check every case ends on: both addresses of VLAN 10's
    interface on *name* and nowhere else, in the parse and in the text,
    and VLAN 20's where it was."""
    assert _on(job, _V4) == [name], job.rendered
    assert _on(job, _V6) == [name], job.rendered
    _in_one_line(job)
    assert name not in _on(job, _OTHER)


def _in_one_line(job) -> None:
    """VLAN 10's IPv4 address is in one line of the output."""
    lines = [
        line for line in job.rendered.splitlines()
        if _V4 in line and not line.lstrip().startswith(("!", ";", "#", "<!--"))
    ]
    # An OpenConfig list states its key beside the record.
    assert len(lines) == (2 if job.target_codec == "cisco_iosxe" else 1), lines


@pytest.mark.parametrize("target", sorted(_FREE_NAMES))
@pytest.mark.parametrize("name", ["users", "vlan30"])
def test_where_names_are_free_it_is_still_the_vlans_interface(target, name) -> None:
    """``vlan30`` too: RouterOS made an interface of VLAN 30 of it, with
    VLAN 10's address."""
    job = _job(target, {"Vlan10": name})
    _hold_the_address_once(job, name)
    for line in _FREE_NAMES[target]:
        assert line.replace("users", name) in job.rendered
    assert job.unshown_entries == {}
    said = [w for w in job.warnings if "it is still the interface of VLAN 10" in w]
    assert len(said) == (name == "vlan30")


@pytest.mark.parametrize("target", sorted(_ITS_OWN))
def test_a_name_of_no_interface_holds_the_job(target: str) -> None:
    """The output has the interface the entry names, with the address on
    it alone; it is the interface of no VLAN there, and the job says
    which name would be."""
    job = _job(target, {"Vlan10": "users"})
    _hold_the_address_once(job, "users")
    assert job.status is MigrationJobStatus.partial
    assert list(job.unshown_entries) == ["Vlan10"]
    assert (
        f"the interface of VLAN 10 is {_ITS_OWN[target]} there"
        in job.unshown_entries["Vlan10"]
    )


@pytest.mark.parametrize("name", ["Vlan10", "vlan10", "vlan 10"])
@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_another_platforms_name_of_the_same_vlan(target: str, name: str) -> None:
    """The entry leaves the interface the name it has, or spells it as
    another platform does.  On Junos that is no VLAN interface, and the
    address was on ``irb.10`` as well: the name says VLAN 10, and what
    was asked is whether it does, not whether Junos reads it."""
    job = _job(target, {"Vlan10": name})
    _in_one_line(job)
    if target == "juniper_junos":
        assert job.status is MigrationJobStatus.partial
        assert any(f"is named {name} here" in w for w in job.warnings)
    if target != "juniper_junos" or " " not in name:
        assert len(_on(job, _V4)) == 1, job.rendered


def test_on_aos_s_it_is_the_vlans_stanza_whatever_its_name() -> None:
    """AOS-S has no VLAN interface to name: the address is a line of the
    ``vlan`` stanza, and the job says the entry is not shown."""
    job = _job("aruba_aoss", {"Vlan10": "users"})
    _hold_the_address_once(job, "Vlan10")
    assert "interface users" not in job.rendered
    assert "its address is on Vlan10" in job.unshown_entries["Vlan10"]


def test_a_junos_irb_unit_is_a_vlans_interface_and_no_unit_of_a_port() -> None:
    """``irb.10`` is written as ``<port>.<unit>``.  A unit that ends on
    another name is not held, since AOS-S writes a routed sub-interface
    as the VLAN of its tag; the interface of VLAN 10 is.  (The unit has
    a description here: with an address alone the parser puts it on the
    VLAN, and there is no interface to rename.)"""
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("aruba_aoss"),
        "set vlans users vlan-id 10\n"
        "set vlans users l3-interface irb.10\n"
        f"set interfaces irb unit 10 family inet address {_V4}/24\n"
        "set interfaces irb unit 10 description staff\n",
        port_rename_map={"irb.10": "users"},
    )
    assert _on(job, _V4) == ["Vlan10"]
    assert "its address is on Vlan10" in job.unshown_entries["irb.10"]


@pytest.mark.parametrize(
    ("target", "name"),
    [(target, name) for target, names in sorted(_OTHER_KINDS.items()) for name in names],
)
def test_a_port_or_a_loopback_takes_the_address(target: str, name: str) -> None:
    """The entry is what the output shows, so it holds nothing: OS10,
    RouterOS and FortiOS declare VLAN 10 by an interface of the old
    name, which is no sign of the entry."""
    job = _job(target, {"Vlan10": name})
    _hold_the_address_once(job, name)
    assert job.unshown_entries == {}
    said = [w for w in job.warnings if "VLAN 10 has no interface in the output" in w]
    assert len(said) == 1
    assert repr(name) in said[0]


@pytest.mark.parametrize("target", sorted(_SUB_INTERFACES))
def test_a_sub_interface_is_given_the_vlans_tag(target: str) -> None:
    name, line = _SUB_INTERFACES[target]
    job = _job(target, {"Vlan10": name})
    _hold_the_address_once(job, name)
    assert line is None or line in job.rendered
    assert job.unshown_entries == {}
    assert any("it is given the 802.1Q tag 10" in w for w in job.warnings)


@pytest.mark.parametrize("target", sorted(_OF_VLAN_30))
def test_the_interface_of_a_vlan_there_is_not_holds_the_job(target: str) -> None:
    job = _job(target, {"Vlan10": _OF_VLAN_30[target]})
    _hold_the_address_once(job, _OF_VLAN_30[target])
    assert job.status is MigrationJobStatus.partial
    assert "VLAN 30, which this config does not have" in job.unshown_entries["Vlan10"]


@pytest.mark.parametrize("target", ["arista_eos", "cisco_iosxe_cli", "cisco_nxos"])
def test_beside_a_vlan_map_that_makes_the_vlan_it_is_shown(target: str) -> None:
    job = _job(target, {"Vlan10": "Vlan30"}, vlan_rename_map={10: 30})
    _hold_the_address_once(job, "Vlan30")
    assert job.unshown_entries == {}
    assert job.status is MigrationJobStatus.completed


@pytest.mark.parametrize(
    "target", ["arista_eos", "cisco_iosxe_cli", "cisco_nxos", "aruba_aoss"],
)
def test_two_entries_that_swap_two_interfaces(target: str) -> None:
    job = _job(target, {"Vlan10": "Vlan20", "Vlan20": "Vlan10"})
    _hold_the_address_once(job, "Vlan20")
    assert _on(job, _OTHER) == ["Vlan10"]
    assert job.unshown_entries == {}
    assert job.fused_ports == {}


def test_one_entry_onto_an_interface_the_config_has_is_said_as_two_on_one() -> None:
    job = _job("arista_eos", {"Vlan10": "Vlan20"})
    assert job.status is MigrationJobStatus.partial
    assert job.fused_ports == {"Vlan20": ["Vlan10", "Vlan20"]}


def test_an_interface_with_ipv6_alone_is_found_too() -> None:
    """The VLAN's record holds IPv4 addresses only."""
    text = _SOURCE.replace(f" ip address {_V4} 255.255.255.0\n", "")
    assert _V4 not in text
    for target, name in (("mikrotik_routeros", "users"), ("dell_os10", "ethernet1/1/5")):
        job = _job(target, {"Vlan10": name}, text)
        assert _on(job, _V6) == [name]
    assert "name=users vlan-id=10" in _job("mikrotik_routeros", {"Vlan10": "users"}, text).rendered


def test_a_name_the_source_config_gives_freely_is_read_from_its_vlan() -> None:
    """RouterOS names a VLAN interface as the operator likes, and an
    entry can name that interface: the VLAN is its record's, not a
    number in the name."""
    text = (
        "/interface bridge\nadd name=bridge1\n"
        "/interface vlan\nadd interface=bridge1 name=vlan99 vlan-id=10\n"
        f"/ip address\nadd address={_V4}/24 interface=vlan99\n"
    )
    for target, entry, line in (
        ("fortigate_cli", "users", "set vlanid 10"),
        ("mikrotik_routeros", "users", "name=users vlan-id=10"),
    ):
        job = run_plan_with_checked_names(
            get_codec("mikrotik_routeros"), get_codec(target), text,
            port_rename_map={"vlan99": entry},
        )
        assert _on(job, _V4) == [entry]
        assert line in job.rendered


def test_with_devices_declared_it_is_the_same() -> None:
    profiles = load_profiles_dir(LIBRARY_DIR / "target_profiles")
    device = inventory_from_profile(profiles["arista_eos/DCS-7050SX-64"])
    text = (
        "hostname s1\nvlan 10\n!\ninterface Ethernet1\n   no switchport\n"
        "   ip address 10.1.1.1/24\n!\ninterface Vlan10\n"
        f"   ip address {_V4}/24\n!\n"
    )
    eos = get_codec("arista_eos")
    job = run_plan_with_models(
        eos, eos, text, device, device, port_rename_map={"Vlan10": "Loopback7"},
    )
    assert _on(job, _V4) == ["Loopback7"]
    assert job.unshown_entries == {}
    held = run_plan_with_models(
        eos, eos, text, device, device, port_rename_map={"Vlan10": "users"},
    )
    assert _on(held, _V4) == ["users"]
    assert "which is no VLAN's interface on arista_eos" in held.unshown_entries["Vlan10"]


def test_routeros_says_which_interface_has_no_vlan() -> None:
    """RouterOS takes no VLAN interface without a ``vlan-id``: one whose
    VLAN nothing states was left out, and its address written on a name
    no line defines, with nothing said."""
    tree = CanonicalIntent(interfaces=[CanonicalInterface(
        name="mgmt", interface_type="ianaift:l3ipvlan",
        ipv4_addresses=[CanonicalIPv4Address(ip=_V4, prefix_length=24)],
    )])
    text = get_codec("mikrotik_routeros").render(tree)
    assert "# interface mgmt -- review: its VLAN is not known here" in text
    tree.interfaces[0].ipv4_addresses = []
    assert "review" not in get_codec("mikrotik_routeros").render(tree)


def test_the_management_port_of_aos_s_is_no_vlans_interface() -> None:
    """AOS-S has a management port that is no ``interface``: ``oobm``
    is a context of its own, and the codec's classifier reads nothing of
    the name.  An interface an entry puts there has its address there,
    not in the stanza of its VLAN.  (The translator took a FortiGate
    VLAN interface called ``MGMT`` for the management port; it is what
    the config states now, and goes there by an entry.)"""
    entry = _job("aruba_aoss", {"Vlan10": "oobm"})
    fortigate = (
        "config system interface\n"
        "    edit \"MGMT\"\n"
        "        set ip 10.90.0.1 255.255.255.0\n"
        "        set interface \"internal\"\n"
        "        set vlanid 90\n"
        "    next\n"
        "end\n"
    )
    own = run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec("aruba_aoss"), fortigate,
        port_rename_map={"MGMT": "oobm"},
    )
    assert own.port_renames == {"MGMT": "oobm"}
    for job, address in ((entry, "10.0.10.1/24"), (own, "10.90.0.1/24")):
        assert job.rendered.count(address) == 1, job.rendered
        assert f"oobm\n   ip address {address}" in job.rendered, job.rendered


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_vlan_interface_of_every_committed_config(target: str) -> None:
    """The first VLAN interface of each committed config, given a name
    and then a port: the addresses it alone holds are on one interface
    of the output, the one the entry names, or the job lists the entry
    (``unshown_entries``) or the name as two on one (``fused_ports``).
    Only addresses the output has with no entry are looked for."""
    codec = get_codec(target)
    asked = 0
    for source, path in _captures():
        parser = get_codec(source)
        text = path.read_text(encoding="utf-8", errors="replace")
        tree = parser.parse(text)
        of_a_vlan = port_names._vlans_of_the_interfaces(tree, parser)
        held = Counter(ip for iface in tree.interfaces for ip in _ips(iface))
        name, ips = next(
            (
                (iface.name, alone) for iface in tree.interfaces
                if iface.name in of_a_vlan
                and (alone := {ip for ip in _ips(iface) if held[ip] == 1})
            ),
            ("", set()),
        )
        if not name:
            continue
        plain = codec.parse(run_plan_with_checked_names(
            parser, codec, text, port_rename_map={},
        ).rendered)
        ips &= {ip for iface in plain.interfaces for ip in _ips(iface)}
        for entry in ("users", _OTHER_KINDS[target][0]) if ips else ():
            job = run_plan_with_checked_names(
                parser, codec, text, port_rename_map={name: entry},
            )
            on = {
                iface.name.removesuffix(".0")
                for iface in codec.parse(job.rendered).interfaces
                if ips & _ips(iface)
            }
            asked += 1
            if name in job.unshown_entries or entry in job.fused_ports:
                assert job.status is MigrationJobStatus.partial
                continue
            assert on == {entry}, (path.name, name, entry, on)
    # IOS XR and VyOS have no VLAN interface, and most addresses of one
    # are in no output of theirs.
    assert asked >= (4 if target in ("cisco_iosxr", "vyos") else 60)


def test_every_public_codec_is_in_these_tables() -> None:
    """A target that is in none has been looked at by nobody."""
    free, own = set(_FREE_NAMES), set(_ITS_OWN)
    assert not free & own
    assert free | own | {"aruba_aoss", "cisco_iosxr", "vyos"} == set(list_public_codecs())
    assert set(_OTHER_KINDS) == set(list_public_codecs())


@pytest.mark.parametrize("target", ["dell_os10", "juniper_junos", "mikrotik_routeros"])
def test_without_the_step_the_check_fails(
    target: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard is handed the defect it is for."""
    monkeypatch.setattr(
        port_names, "_keep_their_vlans", lambda *a: ([], {}, {}, []),
    )
    job = _job(target, {"Vlan10": _OTHER_KINDS[target][0] if target != "mikrotik_routeros" else "users"})
    with pytest.raises(AssertionError):
        _hold_the_address_once(job, job.port_renames["Vlan10"])
        assert "name=users vlan-id=10" in job.rendered
