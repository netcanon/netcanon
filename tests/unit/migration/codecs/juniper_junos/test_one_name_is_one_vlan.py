"""Two VLANs of one name are two VLANs in the Junos output.

Junos keeps a VLAN by its name: ``set vlans staff vlan-id 20`` and then
``set vlans staff vlan-id 21`` is VLAN 21 alone.  Up to 0.9.0 the output
said exactly that for two VLANs both named ``staff``, and a port of VLAN
20 was a port of VLAN 21, in a job that said ``completed``.

The output is read here as text, as the switch takes it: a later
``vlan-id`` line of a name replaces an earlier one.  The codec's own
parser is not asked -- it keeps a record for each line.
"""

from __future__ import annotations

import random
import shlex

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.juniper_junos.render import render_intent
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names


def _the_switch(rendered: str) -> tuple[dict[str, int], dict[str, set[int]], dict[str, dict]]:
    """``(vlans, ports, more)``: each VLAN's id by its name, the ids each
    port is a member of, and what else the ``vlans`` lines state."""
    ids: dict[str, int] = {}
    more: dict[str, dict] = {}
    members: dict[str, list[str]] = {}
    for line in rendered.splitlines():
        if not line.startswith("set "):
            continue
        words = shlex.split(line)
        if words[1] == "vlans" and words[3] == "vlan-id":
            ids[words[2]] = int(words[4])
        elif words[1] == "vlans":
            more.setdefault(words[2], {})[words[3]] = words[-1]
        elif words[-3:-1] == ["vlan", "members"]:
            members.setdefault(words[2], []).append(words[-1])
    ports: dict[str, set[int]] = {}
    for port, tokens in members.items():
        found = ports.setdefault(port, set())
        for token in tokens:
            if token in ids:
                found.add(ids[token])
            else:
                low, _, high = token.partition("-")
                found.update(range(int(low), int(high or low) + 1))
    return ids, ports, more


def _renames(rendered: str) -> list[str]:
    return [
        line for line in rendered.splitlines()
        if line.startswith("# review: ") and line.rstrip(".").endswith(" here") and "VLAN-" in line
    ]


def _vlans_named_in(lines: list[str]) -> set[int]:
    """The ids the *lines* are about: the list each begins with."""
    named: set[int] = set()
    for line in lines:
        listed = line.split(" VLAN", 1)[1].lstrip("s ").split(" ", 1)[0].rstrip(",")
        for token in listed.split(","):
            low, _, high = token.partition("-")
            named.update(range(int(low), int(high or low) + 1))
    return named


#: Source -> a config with VLANs 20 and 21 of one name, one port in each.
_SOURCES = {
    "arista_eos": (
        "hostname s\n!\nvlan 20\n   name staff\n!\nvlan 21\n   name staff\n!\n"
        "interface Ethernet5\n   switchport access vlan 20\n!\n"
        "interface Ethernet6\n   switchport access vlan 21\n!\n"
    ),
    "aruba_aoss": (
        'hostname "s"\n'
        'vlan 20\n   name "staff"\n   untagged 5\n   exit\n'
        'vlan 21\n   name "staff"\n   untagged 6\n   exit\n'
    ),
    "aruba_aoscx": (
        "hostname s\n!\nvlan 20\n    name staff\nvlan 21\n    name staff\n"
        "interface 1/1/5\n    no shutdown\n    no routing\n    vlan access 20\n"
        "interface 1/1/6\n    no shutdown\n    no routing\n    vlan access 21\n"
    ),
    "cisco_nxos": (
        "hostname s\n!\nvlan 20\n  name staff\nvlan 21\n  name staff\n!\n"
        "interface Ethernet1/5\n  switchport access vlan 20\n!\n"
        "interface Ethernet1/6\n  switchport access vlan 21\n!\n"
    ),
}


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_each_port_stays_in_its_vlan(source: str) -> None:
    config = _SOURCES[source]
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("juniper_junos"), config, port_rename_map={},
    )
    ids, ports, _more = _the_switch(job.rendered)
    assert ids == {"VLAN-20": 20, "VLAN-21": 21}
    assert sorted(map(sorted, ports.values())) == [[20], [21]]
    assert job.status.value == "partial"
    assert any("VLANs 20,21 would all be named 'staff' here" in w for w in job.warnings)

    # With two names there is nothing to say, and the names stand.
    apart = config[::-1].replace("staff"[::-1], "guests"[::-1], 1)[::-1]
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("juniper_junos"), apart, port_rename_map={},
    )
    ids, ports, _more = _the_switch(job.rendered)
    assert ids == {"staff": 20, "guests": 21}
    assert sorted(map(sorted, ports.values())) == [[20], [21]]
    assert job.status.value == "completed"


def _output(names: dict[int, str], **more) -> str:
    """The output for VLANs of these *names*, an access port in each."""
    return render_intent(CanonicalIntent(
        vlans=[CanonicalVlan(id=vid, name=name) for vid, name in names.items()],
        interfaces=[
            CanonicalInterface(
                name=f"ge-0/0/{vid}", switchport_mode="access", access_vlan=vid,
            )
            for vid in names
        ],
        **more,
    ))


@pytest.mark.parametrize(("source", "written", "says"), [
    ({20: "staff", 21: "staff", 22: "guests"},
     {"VLAN-20": 20, "VLAN-21": 21, "guests": 22}, 1),
    # A name the output makes itself, for a VLAN that has none.
    ({20: "VLAN-21", 21: ""}, {"VLAN-20": 20, "VLAN-21": 21}, 1),
    # The number of a renamed VLAN is a third one's name, and that
    # one's is a fourth's.
    ({20: "staff", 21: "staff", 22: "VLAN-20", 23: "VLAN-22"},
     {"VLAN-20": 20, "VLAN-21": 21, "VLAN-22": 22, "VLAN-23": 23}, 3),
    # ... and the name of a VLAN whose own name a member list misreads.
    ({5: "all", 6: "VLAN-5"}, {"VLAN-5": 5, "VLAN-6": 6}, 2),
    # The name of a VLAN that is not renamed, and of one that is not
    # there, is a name like any other.
    ({20: "staff", 22: "VLAN-20", 23: "VLAN-99"},
     {"staff": 20, "VLAN-20": 22, "VLAN-99": 23}, 0),
    # Junos takes these for two names.
    ({20: "Staff", 21: "staff"}, {"Staff": 20, "staff": 21}, 0),
    # The switch has a VLAN `default` itself, which is VLAN 1.
    ({1: "default", 20: "staff"}, {"default": 1, "staff": 20}, 0),
    ({20: "default"}, {"VLAN-20": 20}, 1),
    ({1: "default", 20: "default"}, {"default": 1, "VLAN-20": 20}, 1),
])
def test_no_two_vlans_have_one_name(
    source: dict[int, str], written: dict[str, int], says: int,
) -> None:
    rendered = _output(source)
    ids, ports, _more = _the_switch(rendered)
    assert ids == written
    assert ports == {f"ge-0/0/{vid}": {vid} for vid in source}
    assert len(_renames(rendered)) == says


def test_a_junos_config_may_give_the_switchs_own_vlan_another_id() -> None:
    text = (
        "set system host-name s\n"
        "set vlans default vlan-id 20\n"
        "set interfaces ge-0/0/5 unit 0 family ethernet-switching vlan members default\n"
    )
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("juniper_junos"), text, port_rename_map={},
    )
    ids, ports, _more = _the_switch(job.rendered)
    assert ids == {"default": 20}
    assert ports == {"ge-0/0/5": {20}}
    assert _renames(job.rendered) == []


def test_every_line_that_names_the_vlan_has_the_new_name() -> None:
    """The members of a trunk, the routed interface, the description and
    the VNI go with the VLAN."""
    rendered = render_intent(CanonicalIntent(
        vlans=[
            CanonicalVlan(
                id=20, name="staff", description="first floor",
                ipv4_addresses=[CanonicalIPv4Address(ip="192.0.2.1", prefix_length=24)],
            ),
            CanonicalVlan(id=21, name="staff", description="second floor"),
        ],
        vxlan_vnis=[
            CanonicalVxlan(vni=10020, vlan_id=20), CanonicalVxlan(vni=10021, vlan_id=21),
        ],
        interfaces=[
            CanonicalInterface(
                name="ge-0/0/1", switchport_mode="trunk",
                trunk_allowed_vlans=[20, 21], trunk_native_vlan=20,
            ),
            CanonicalInterface(name="irb.21", ipv4_addresses=[
                CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24),
            ]),
        ],
    ))
    ids, ports, more = _the_switch(rendered)
    assert ids == {"VLAN-20": 20, "VLAN-21": 21}
    assert ports == {"ge-0/0/1": {20, 21}}
    assert "set interfaces ge-0/0/1 native-vlan-id 20" in rendered.splitlines()
    assert more == {
        "VLAN-20": {"description": "first floor", "vxlan": "10020", "l3-interface": "irb.20"},
        "VLAN-21": {"description": "second floor", "vxlan": "10021", "l3-interface": "irb.21"},
    }


def test_a_vlan_stated_twice_is_one_vlan() -> None:
    """With its last name, which its ports have too; a record with no
    name takes none away."""
    rendered = render_intent(CanonicalIntent(
        vlans=[
            CanonicalVlan(id=20, name="old"), CanonicalVlan(id=20, name="staff"),
            CanonicalVlan(id=20, name=""),
        ],
        interfaces=[CanonicalInterface(name="ge-0/0/5", switchport_mode="access", access_vlan=20)],
    ))
    ids, ports, _more = _the_switch(rendered)
    assert ids == {"staff": 20}
    assert ports == {"ge-0/0/5": {20}}
    assert _renames(rendered) == []


def test_many_shared_names_are_said_in_a_bounded_number_of_lines() -> None:
    """One line a name, 200 of them, and one for the rest; every VLAN is
    in a line and in the output."""
    names = {vid: f"n{vid // 2}" for vid in range(2, 1002)}
    rendered = _output(names)
    ids, ports, _more = _the_switch(rendered)
    assert ids == {f"VLAN-{vid}": vid for vid in names}
    assert ports == {f"ge-0/0/{vid}": {vid} for vid in names}
    lines = _renames(rendered)
    assert len(lines) == 201
    assert _vlans_named_in(lines) == set(names)


def test_one_name_for_a_long_run_of_vlans_is_one_line() -> None:
    rendered = _output(dict.fromkeys(range(100, 900), "staff"))
    ids, _ports, _more = _the_switch(rendered)
    assert ids == {f"VLAN-{vid}": vid for vid in range(100, 900)}
    (line,) = _renames(rendered)
    assert "VLANs 100-899 would all be named 'staff' here" in line


def test_a_long_chain_of_names_ends() -> None:
    """Each VLAN has the name the one before it is given."""
    names = {2: "staff", 3: "staff"} | {vid: f"VLAN-{vid - 1}" for vid in range(4, 4095)}
    rendered = _output(names)
    ids, _ports, _more = _the_switch(rendered)
    assert ids == {f"VLAN-{vid}": vid for vid in names}


@pytest.mark.parametrize("seed", range(40))
def test_whatever_the_names_no_port_changes_its_vlan(seed: int) -> None:
    rng = random.Random(seed)
    vids = rng.sample(range(1, 30), rng.randint(2, 12))
    stock = ["staff", "guests", "", "all", "default", "7", "3-9"] + [f"VLAN-{v}" for v in vids]
    names = {vid: rng.choice(stock) for vid in vids}
    rendered = _output(names)
    ids, ports, _more = _the_switch(rendered)
    assert sorted(ids.values()) == sorted(vids)
    assert ports == {f"ge-0/0/{vid}": {vid} for vid in vids}
    # A VLAN that is not called as the source calls it is in a line.
    renamed = {vid for name, vid in ids.items() if names[vid] and names[vid] != name}
    assert renamed <= _vlans_named_in(_renames(rendered))
