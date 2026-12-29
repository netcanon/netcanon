"""Two DHCP pools on one interface are two pools of a Junos output.

A pool is named after its interface, so the second pool on one had the
name of the first, and its network was written over the first's: one pool
in the output, in a job that said ``completed``.  An interface with a
second address and a pool for each network is an ordinary IOS-XE, EOS or
AOS-S config.

Juniper: an interface is in one group of ``dhcp-local-server`` only, a
pool is picked by its network, and a server is configured on an
interface's primary address only (read as search excerpts of the pages
"interface (DHCP Local Server)" and "DHCP Server Configuration").
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalDHCPPool,
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
)
from netcanon.migration.codecs.juniper_junos.render import render_intent
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_POOL = "set access address-assignment pool"
_GROUP = "set system services dhcp-local-server group"

_IOSXE = """\
hostname r1
interface Vlan101
 ip address 198.51.100.1 255.255.255.0 secondary
 ip address 192.0.2.1 255.255.255.0
!
ip dhcp pool SECOND
 network 198.51.100.0 255.255.255.0
 default-router 198.51.100.1
!
ip dhcp pool FIRST
 network 192.0.2.0 255.255.255.0
 default-router 192.0.2.1
!
"""


def _tree(*pools: tuple[str, str], vendor: str = "cisco_iosxe") -> CanonicalIntent:
    """A tree with a pool for each ``(interface, third octet)``, every
    interface with an address in each of its pools' networks."""
    held: dict[str, list[CanonicalIPv4Address]] = {}
    for name, octet in pools:
        held.setdefault(name, []).append(
            CanonicalIPv4Address(ip=f"10.0.{octet}.1", prefix_length=24, is_secondary=name in held),
        )
    return CanonicalIntent(
        source_vendor=vendor,
        interfaces=[CanonicalInterface(name=name, ipv4_addresses=ips) for name, ips in held.items()],
        dhcp_servers=[
            CanonicalDHCPPool(interface=name, network=f"10.0.{octet}.0/24") for name, octet in pools
        ],
    )


def _pools(text: str) -> dict[str, str]:
    """The network of each pool of *text* by its name; a name met twice
    fails."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(_POOL) and " network " in line:
            name = line.split()[4]
            assert name not in found, f"two pools are called {name}"
            found[name] = line.split()[-1]
    return found


def _groups(text: str) -> dict[str, str]:
    """The server group each interface of *text* is in; one met twice
    fails."""
    found: dict[str, str] = {}
    for line in text.splitlines():
        if line.startswith(_GROUP):
            words = line.split()
            assert words[7] not in found, f"{words[7]} is in two groups"
            found[words[7]] = words[5]
    return found


def test_the_pool_of_a_second_address_is_in_the_output() -> None:
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("juniper_junos"), _IOSXE, port_rename_map={},
    )
    assert set(_pools(job.rendered).values()) == {"198.51.100.0/24", "192.0.2.0/24"}
    assert list(_groups(job.rendered)) == ["irb.101"]
    routers = [line.split()[-1] for line in job.rendered.splitlines() if " router " in line]
    assert sorted(routers) == ["192.0.2.1", "198.51.100.1"]
    # The primary address is 192.0.2.1, whichever line comes first.
    said = [w for w in job.warnings if "may not be served" in w]
    assert len(said) == 1 and "198.51.100.0/24" in said[0]
    assert job.status.value == "partial"


_FIRST, _SECOND = "192.0.2", "198.51.100"

#: The same two networks on one interface, each with a pool, as each
#: platform that can state it does.  An OPNsense zone has one pool.
_SOURCES = {
    "cisco_iosxe_cli": _IOSXE,
    "arista_eos": (
        "hostname r1\nvlan 101\ninterface Vlan101\n"
        f"   ip address {_FIRST}.1/24\n   ip address {_SECOND}.1/24 secondary\n   dhcp server ipv4\n!\n"
        "dhcp server\n"
        + "".join(
            f"   subnet {net}.0/24\n      range {net}.10 {net}.20\n      default-gateway {net}.1\n   !\n"
            for net in (_FIRST, _SECOND)
        )
        + "!\n"
    ),
    "aruba_aoss": (
        'hostname "r1"\nvlan 101\n   name "USERS"\n'
        f"   ip address {_FIRST}.1 255.255.255.0\n   ip address {_SECOND}.1 255.255.255.0\n"
        "   dhcp-server\n   exit\n"
        + "".join(
            f'dhcp-server pool "P{net[-1]}"\n   default-router "{net}.1"\n'
            f"   network {net}.0 255.255.255.0\n   range {net}.10 {net}.20\n   exit\n"
            for net in (_FIRST, _SECOND)
        )
        + "dhcp-server enable\n"
    ),
    "mikrotik_routeros": (
        "/interface vlan\nadd interface=ether1 name=vlan101 vlan-id=101\n"
        f"/ip pool\nadd name=p1 ranges={_FIRST}.10-{_FIRST}.20\nadd name=p2 ranges={_SECOND}.10-{_SECOND}.20\n"
        "/ip dhcp-server\nadd address-pool=p1 interface=vlan101 name=d1\n"
        "add address-pool=p2 interface=vlan101 name=d2\n"
        f"/ip address\nadd address={_FIRST}.1/24 interface=vlan101\nadd address={_SECOND}.1/24 interface=vlan101\n"
        f"/ip dhcp-server network\nadd address={_FIRST}.0/24 gateway={_FIRST}.1\n"
        f"add address={_SECOND}.0/24 gateway={_SECOND}.1\n"
    ),
    "fortigate_cli": (
        'config system interface\n    edit "port2"\n        set vdom "root"\n'
        f"        set ip {_FIRST}.1 255.255.255.0\n        set type physical\n"
        "        set secondary-IP enable\n        config secondaryip\n            edit 1\n"
        f"                set ip {_SECOND}.1 255.255.255.0\n            next\n        end\n    next\nend\n"
        "config system dhcp server\n"
        + "".join(
            f"    edit {net[-1]}\n        set default-gateway {net}.1\n        set netmask 255.255.255.0\n"
            '        set interface "port2"\n        config ip-range\n            edit 1\n'
            f"                set start-ip {net}.10\n                set end-ip {net}.20\n"
            "            next\n        end\n    next\n"
            for net in (_FIRST, _SECOND)
        )
        + "end\n"
    ),
}


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_both_pools_come_from_each_platform_that_can_state_them(source: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("juniper_junos"), _SOURCES[source], port_rename_map={},
    )
    named = _pools(job.rendered)
    assert sorted(named.values()) == [f"{_FIRST}.0/24", f"{_SECOND}.0/24"]
    # One interface, in one group; Junos picks the pool by its network,
    # so which of the two the group is named after says nothing.
    ((_unit, group),) = _groups(job.rendered).items()
    assert group in named
    for name, network in named.items():
        assert f"{_POOL} {name} family inet dhcp-attributes router {network[:-5]}.1\n" in job.rendered
    assert [w for w in job.warnings if "may not be served" in w and f"{_SECOND}.0/24" in w]
    assert job.status.value == "partial"


def test_the_same_config_with_one_pool_is_not_held() -> None:
    text = _IOSXE.replace("ip dhcp pool SECOND\n network 198.51.100.0 255.255.255.0\n"
                          " default-router 198.51.100.1\n!\n", "")
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("juniper_junos"), text, port_rename_map={},
    )
    assert _pools(job.rendered) == {"pool_irb_101": "192.0.2.0/24"}
    assert job.status.value == "completed" and "may not be served" not in job.rendered


def test_three_pools_have_three_names() -> None:
    text = render_intent(_tree(("ae0", "113"), ("ae0", "114"), ("ae0", "115")))
    assert _pools(text) == {
        "pool_ae0": "10.0.113.0/24", "pool_ae0_2": "10.0.114.0/24", "pool_ae0_3": "10.0.115.0/24",
    }
    assert _groups(text) == {"ae0.0": "pool_ae0"}


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1), (2, 0, 1)])
def test_a_made_name_is_no_other_pools(order: tuple[int, ...]) -> None:
    """``ae0.2`` has a pool ``pool_ae0_2``, which is what the second pool
    on ``ae0`` would be called."""
    pools = [("ae0", "113"), ("ae0", "114"), ("ae0.2", "115")]
    text = render_intent(_tree(*(pools[i] for i in order)))
    named = _pools(text)
    assert sorted(named.values()) == ["10.0.113.0/24", "10.0.114.0/24", "10.0.115.0/24"]
    assert named["pool_ae0_2"] == "10.0.115.0/24"
    assert _groups(text) == {"ae0.0": "pool_ae0", "ae0.2": "pool_ae0_2"}


def _junos(*units: tuple[int, int, str]) -> str:
    """A Junos config with a pool, on its unit's VLAN interface, for each
    ``(unit, VLAN, network)``."""
    return "".join(
        f"set vlans v{vlan} vlan-id {vlan}\nset vlans v{vlan} l3-interface irb.{vlan}\n"
        f"set interfaces irb unit {vlan} family inet address {net}.1/24\n"
        f"{_POOL} P{number} family inet network {net}.0/24\n"
        f"{_GROUP} P{number} interface irb.{vlan}\n"
        for number, vlan, net in units
    )


def _to_junos(source: str, text: str, vlans: dict[int, int | None] | None = None) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec("juniper_junos"), text, port_rename_map={}, vlan_rename_map=vlans,
    )


def test_a_config_of_junos_is_not_held_for_what_it_has_itself() -> None:
    job = _to_junos("juniper_junos", _junos((1, 101, _FIRST), (2, 101, _SECOND)))
    assert "may not be served" not in job.rendered and job.status.value == "completed"
    assert len(_pools(job.rendered)) == 2 and _groups(job.rendered) == {"irb.101": "pool_irb_101"}


def test_a_pool_a_vlan_map_brings_onto_anothers_interface_is_said() -> None:
    """The source had each on an interface of its own."""
    text = _junos((1, 101, _FIRST), (2, 102, _SECOND))
    assert _to_junos("juniper_junos", text).status.value == "completed"
    job = _to_junos("juniper_junos", text, {102: 101})
    assert sorted(_pools(job.rendered).values()) == [f"{_FIRST}.0/24", f"{_SECOND}.0/24"]
    (said,) = [w for w in job.warnings if "may not be served" in w]
    assert f"{_SECOND}.0/24" in said and job.status.value == "partial"
    # Renumbered and not merged, each is where it was.
    assert _to_junos("juniper_junos", text, {102: 103}).status.value == "completed"


def test_so_is_one_that_stays_in_its_group() -> None:
    """The pool is written by the group and not here."""
    text = _junos((1, 101, _FIRST), (2, 102, _SECOND))
    for word in ("access", "system services"):
        text = text.replace(f"set {word}", f"set groups G {word}")
    text += "set apply-groups G\n"
    assert _to_junos("juniper_junos", text).status.value == "completed"
    job = _to_junos("juniper_junos", text, {102: 101})
    assert f"set groups G access address-assignment pool P2 family inet network {_SECOND}.0/24" in job.rendered
    (said,) = [w for w in job.warnings if "may not be served" in w]
    assert f"P2, {_SECOND}.0/24" in said and job.status.value == "partial"
    assert len([line for line in job.rendered.splitlines() if "may not be served" in line]) == 1


def test_a_pool_given_the_network_of_a_second_address_is_said() -> None:
    """RouterOS states the network of a pool in a list of its own."""
    text = _SOURCES["mikrotik_routeros"].replace(f"add address={_SECOND}.0/24 gateway={_SECOND}.1\n", "")
    job = _to_junos("mikrotik_routeros", text)
    assert f"{_SECOND}.0/24" in _pools(job.rendered).values()
    assert [w for w in job.warnings if "may not be served" in w and f"{_SECOND}.0/24" in w]


def _of_one_network(*pools: tuple[str, str]) -> str:
    """An IOS-XE config with a pool of one network for each ``(name,
    lines)``."""
    return (
        f"hostname r1\ninterface Vlan101\n ip address {_FIRST}.1 255.255.255.0\n!\n"
        + "".join(f"ip dhcp pool {name}\n network {_FIRST}.0 255.255.255.0\n{lines}!\n" for name, lines in pools)
    )


def _of_fortios(second: str) -> str:
    """Two servers of FortiOS on one port, of one network, each with a
    range of its own and *second* the second one's router."""
    return (
        'config system interface\n    edit "port2"\n        set vdom "root"\n'
        f"        set ip {_FIRST}.1 255.255.255.0\n        set type physical\n    next\nend\n"
        "config system dhcp server\n"
        + "".join(
            f"    edit {number}\n        set default-gateway {router}\n        set netmask 255.255.255.0\n"
            '        set interface "port2"\n        config ip-range\n            edit 1\n'
            f"                set start-ip {_FIRST}.{low}\n                set end-ip {_FIRST}.{low + 10}\n"
            "            next\n        end\n    next\n"
            for number, router, low in ((1, f"{_FIRST}.1", 10), (2, second, 30))
        )
        + "end\n"
    )


def _ranges(text: str) -> list[str]:
    return [" ".join(line.split()[-4:]) for line in text.splitlines() if line.startswith(_POOL) and " range " in line]


def test_two_pools_of_one_network_are_one_with_the_ranges_of_both() -> None:
    """Junos takes one pool of a network."""
    job = _to_junos("fortigate_cli", _of_fortios(f"{_FIRST}.1"))
    assert list(_pools(job.rendered).values()) == [f"{_FIRST}.0/24"]
    assert _ranges(job.rendered) == [
        f"range r1 low {_FIRST}.10", f"range r1 high {_FIRST}.20",
        f"range r2 low {_FIRST}.30", f"range r2 high {_FIRST}.40",
    ]
    assert "# review" not in job.rendered and job.status.value == "completed"


def test_what_the_second_of_them_tells_its_clients_is_said() -> None:
    job = _to_junos("fortigate_cli", _of_fortios(f"{_FIRST}.254"))
    assert list(_pools(job.rendered).values()) == [f"{_FIRST}.0/24"] and len(_ranges(job.rendered)) == 4
    assert f" router {_FIRST}.1\n" in job.rendered
    (line,) = [line for line in job.rendered.splitlines() if line.startswith("# review")]
    assert line.endswith(f"left out of the others: router {_FIRST}.254")
    assert len([w for w in job.warnings if "differ in router" in w]) == 1
    assert job.status.value == "partial"


def test_two_pools_of_ios_xe_with_one_network() -> None:
    """Each hands out every host of it but the device's own address."""
    router = f" default-router {_FIRST}.1\n"
    job = _to_junos("cisco_iosxe_cli", _of_one_network(("A", router), ("B", router)))
    assert list(_pools(job.rendered).values()) == [f"{_FIRST}.0/24"]
    assert _ranges(job.rendered) == [f"range r1 low {_FIRST}.2", f"range r1 high {_FIRST}.254"]
    assert "# review" not in job.rendered
    job = _to_junos("cisco_iosxe_cli", _of_one_network(("A", router), ("B", " domain-name b.example\n")))
    (line,) = [line for line in job.rendered.splitlines() if line.startswith("# review")]
    assert line.endswith("left out of the others: no router, domain-name b.example")
    assert job.status.value == "partial"


def test_ranges_that_meet_are_one_range() -> None:
    tree = _tree(("ae0", "113"), ("ae0", "113"), ("ae0", "113"))
    for pool, (low, high) in zip(tree.dhcp_servers, ((10, 20), (90, 200), (15, 30)), strict=True):
        pool.start_ip, pool.end_ip = f"10.0.113.{low}", f"10.0.113.{high}"
    assert _ranges(render_intent(tree)) == [
        "range r1 low 10.0.113.90", "range r1 high 10.0.113.200",
        "range r2 low 10.0.113.10", "range r2 high 10.0.113.30",
    ]
    # One with no range hands out the whole network.
    tree.dhcp_servers[1].start_ip = tree.dhcp_servers[1].end_ip = ""
    assert _ranges(render_intent(tree)) == []


_IN_A_GROUP = """\
set interfaces irb unit 101 family inet address 192.0.2.1/24
set vlans v101 vlan-id 101
set vlans v101 l3-interface irb.101
set groups DHCP access address-assignment pool pool_irb_101 family inet network 192.0.2.0/24
set groups DHCP system services dhcp-local-server group pool_irb_101 interface irb.101
set apply-groups DHCP
"""


def test_a_name_a_group_gives_is_not_made_again() -> None:
    """The group's pool stays in it, with its server group; one the tree
    has beside it is written outside, under a name of its own."""
    junos = get_codec("juniper_junos")
    tree = junos.parse(_IN_A_GROUP)
    tree.dhcp_servers.append(CanonicalDHCPPool(interface="irb.101", network="198.51.100.0/24"))
    text = junos.render(tree)
    assert "set groups DHCP access address-assignment pool pool_irb_101 family inet network 192.0.2.0/24" in text
    assert _pools(text) == {"pool_irb_101_2": "198.51.100.0/24"}
    # The interface is bound in the group.
    assert _groups(text) == {}
    assert "set groups DHCP system services dhcp-local-server group pool_irb_101 interface irb.101" in text


def test_a_pattern_is_asked_with_the_name_a_pool_is_written_with() -> None:
    """``pool <*_2>`` matches the second pool by its new name only, and
    would give it a router it has not."""
    junos = get_codec("juniper_junos")
    tree = _tree(("irb.101", "113"), ("irb.101", "114"), vendor="juniper_junos")
    tree.apply_groups = ["G"]
    line = "access address-assignment pool <*_2> family inet dhcp-attributes router 10.0.114.9"
    tree.group_content = {"G": [line.split()]}
    assert f"set groups G {line}" not in junos.render(tree)
    tree.dhcp_servers.pop()
    assert f"set groups G {line}" in junos.render(tree)
