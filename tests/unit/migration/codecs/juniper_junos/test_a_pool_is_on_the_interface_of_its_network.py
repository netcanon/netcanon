"""A DHCP pool of a Junos config is on the interface that serves it.

Junos states its pools and the interfaces its DHCP server listens on
apart, and picks a pool by the network of the interface a request comes
in on.  Up to 0.9.0 the parser kept the last interface of each server
group, whatever its address was, and a pool with no group of its name was
on no interface, in jobs that said ``completed``.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

SERVER = "system services dhcp-local-server"
NET = {101: "192.0.2", 102: "198.51.100", 103: "203.0.113"}


def _vlans(*vids: int) -> str:
    return "set system host-name sw1\n" + "".join(
        f"set vlans v{vid} vlan-id {vid}\nset vlans v{vid} l3-interface irb.{vid}\n"
        f"set interfaces irb unit {vid} family inet address {NET[vid]}.1/24\n"
        for vid in vids
    )


def _pool(name: str, vid: int, *more: str) -> str:
    head = f"set access address-assignment pool {name} family inet"
    return "".join(f"{head} {line}\n" for line in (
        f"network {NET[vid]}.0/24", f"range r low {NET[vid]}.10", f"range r high {NET[vid]}.99", *more,
    ))


def _bind(group: str, *units: str) -> str:
    return "".join(f"set {SERVER} group {group} interface {unit}\n" for unit in units)


def _in_group(text: str, name: str = "G") -> str:
    return text.replace("set ", f"set groups {name} ") + f"set apply-groups {name}\n"


def _on(text: str) -> dict[str, str]:
    """The interface of each pool of the tree, by the pool's name."""
    return {pool._name: pool.interface for pool in get_codec("juniper_junos").parse(text).dhcp_servers}


def _run(text: str, target: str = "cisco_iosxe_cli", vlans: dict[int, int | None] | None = None):
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target), text, port_rename_map={}, vlan_rename_map=vlans or {},
    )


def _rows(job, words: str) -> list[str]:
    return [row for row in job.dropped_tier3_sections if words in row]


def _held(job, words: str) -> bool:
    """Whether the job is partial, and one row with *words* holds it."""
    rows = _rows(job, words)
    return len(rows) == 1 and "the job is partial for this" in rows[0] and job.status.value == "partial"


TWO = _vlans(101, 102) + _pool("P", 101) + _pool("Q", 102)


@pytest.mark.parametrize("binding", [
    _bind("SRV", "irb.101", "irb.102"),
    _bind("SRV", "irb.102", "irb.101"),
    # The names say the other way round, and Junos goes by address.
    _bind("P", "irb.102") + _bind("Q", "irb.101"),
    f"set {SERVER} pool-match-order ip-address-first\n" + _bind("SRV", "irb.101", "irb.102"),
    f"set {SERVER} pool-match-order [ ip-address-first option-82 ]\n" + _bind("SRV", "irb.101", "irb.102"),
])
def test_each_pool_is_on_the_interface_in_its_network(binding: str) -> None:
    assert _on(TWO + binding) == {"P": "irb.101", "Q": "irb.102"}
    job = _run(TWO + binding)
    assert job.status.value == "completed"
    for vid in (101, 102):
        assert re.search(rf"^ network {re.escape(NET[vid])}\.0 255\.255\.255\.0$", job.rendered, re.M)


def test_a_junos_output_binds_each_to_its_own() -> None:
    """And what it says is read back as it was."""
    job = _run(TWO + _bind("SRV", "irb.101", "irb.102"), "juniper_junos")
    assert job.status.value == "completed"
    assert sorted(_on(job.rendered).values()) == ["irb.101", "irb.102"]


def test_a_port_with_two_networks_has_both_pools() -> None:
    text = (
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24 primary\n"
        "set interfaces ge-0/0/1 unit 0 family inet address 198.51.100.1/24\n"
        "set interfaces ge-0/0/2 unit 0 family inet address 203.0.113.1/24\n"
        + _pool("A", 101) + _pool("B", 102) + _pool("C", 103)
        + _bind("SRV", "ge-0/0/1.0", "ge-0/0/2.0")
    )
    assert _on(text) == {"A": "ge-0/0/1", "B": "ge-0/0/1", "C": "ge-0/0/2"}


@pytest.mark.parametrize("order", ["option-82", "[ external-authority ip-address-first ]"])
def test_another_method_first_leaves_the_names(order: str) -> None:
    """Which pool an interface has is then not a matter of its address."""
    text = TWO + f"set {SERVER} pool-match-order {order}\n" + _bind("P", "irb.102") + _bind("Q", "irb.101")
    assert _on(text) == {"P": "irb.102", "Q": "irb.101"}


def test_no_address_in_the_network_leaves_the_names() -> None:
    """A pool for clients behind a relay: the group of its name, or the
    one group of the one pool."""
    behind = _vlans(101) + _pool("Q", 102)
    assert _on(behind + _bind("SRV", "irb.101")) == {"Q": "irb.101"}
    assert _on(behind + _pool("P", 101) + _bind("SRV", "irb.101")) == {"Q": "", "P": "irb.101"}


def test_an_interface_of_an_instance_serves_no_pool_of_the_main_table() -> None:
    text = (
        TWO + "set routing-instances R instance-type virtual-router\n"
        "set routing-instances R interface irb.102\n" + _bind("SRV", "irb.101", "irb.102")
    )
    assert _on(text) == {"P": "irb.101", "Q": ""}


def test_the_group_with_the_pools_name_decides_between_two() -> None:
    """Two interfaces in one network: the other is named and holds the
    job, since its clients have no pool in the output."""
    text = (
        "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/25\n"
        "set interfaces ge-0/0/2 unit 0 family inet address 192.0.2.129/25\n" + _pool("P", 101)
    )
    job = _run(text + _bind("SRV", "ge-0/0/1.0", "ge-0/0/2.0"))
    assert _on(text + _bind("SRV", "ge-0/0/1.0", "ge-0/0/2.0")) == {"P": "ge-0/0/1"}
    assert _held(job, "interface ge-0/0/2 (pool P)")
    assert _on(text + _bind("SRV", "ge-0/0/1.0") + _bind("P", "ge-0/0/2.0")) == {"P": "ge-0/0/2"}


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "juniper_junos"])
def test_a_bound_interface_with_no_pool_holds_the_job(target: str) -> None:
    text = _vlans(101, 102) + _pool("P", 101)
    assert _run(text + _bind("SRV", "irb.101"), target).status.value == "completed"
    assert _held(_run(text + _bind("SRV", "irb.101", "irb.102"), target), "interface irb.102: ")
    assert _held(_run(text + _bind("SRV", "irb.101", "all"), target), "interface all: ")


def test_a_config_with_no_pool_is_told_and_not_held() -> None:
    """Its server asks a RADIUS server for each address, or relays."""
    job = _run(_vlans(101) + _bind("SRV", "irb.101"))
    (row,) = _rows(job, "dhcp-local-server: interface irb.101")
    assert "no DHCP pool" in row and job.status.value == "completed"


@pytest.mark.parametrize("excluded", [
    f"set {SERVER} group SRV interface irb.102 exclude\n" + _bind("SRV", "irb.101"),
    _bind("SRV", "irb.101") + f"set {SERVER} group SRV interface irb.102 exclude\n",
    _bind("SRV", "irb.101", "irb.102") + f"set {SERVER} group SRV interface irb.102 exclude\n",
])
def test_an_excluded_interface_is_not_bound(excluded: str) -> None:
    assert _on(TWO + excluded) == {"P": "irb.101", "Q": ""}


def test_a_pool_of_a_range_that_is_not_expanded_holds_the_job() -> None:
    """``upto`` binds the first interface here, and the others are not
    looked for: a pool that is then on none is named."""
    job = _run(TWO + f"set {SERVER} group SRV interface irb.101 upto irb.102\n")
    assert _on(TWO + f"set {SERVER} group SRV interface irb.101 upto irb.102\n") == {"P": "irb.101", "Q": ""}
    assert _held(job, "address-assignment pool Q: on no interface")


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "juniper_junos"])
def test_a_second_router_holds_the_job(target: str) -> None:
    text = _vlans(101) + _bind("P", "irb.101")
    one = _pool("P", 101, "dhcp-attributes router 192.0.2.1")
    assert _run(text + one, target).status.value == "completed"
    job = _run(text + one + _pool("P", 101, "dhcp-attributes router 192.0.2.2"), target)
    assert _held(job, "more than one `router`")
    assert not re.search(r"192\.0\.2\.", "".join(_rows(job, "`router`")))


def test_so_does_one_of_the_older_form() -> None:
    head = "set system services dhcp pool 192.0.2.0/24"
    text = _vlans(101) + f"{head} address-range low 192.0.2.10 high 192.0.2.99\n{head} router 192.0.2.1\n"
    assert _run(text).status.value == "completed"
    assert _held(_run(text + f"{head} router 192.0.2.2\n"), "more than one `router`")


GROUPED = _vlans(101, 102) + _in_group(
    _pool("P", 101, "dhcp-attributes router 192.0.2.1", "dhcp-attributes router 192.0.2.2")
    + _bind("SRV", "irb.101", "irb.102"),
)


def test_what_a_group_states_is_lost_only_where_the_group_is() -> None:
    """The group is written back between two Junos configs, both routers
    and both interfaces in it, and nowhere else."""
    same = _run(GROUPED, "juniper_junos")
    assert same.status.value == "completed"
    assert not _rows(same, "`router`") and not _rows(same, "dhcp-local-server")
    other = _run(GROUPED)
    assert _held(other, "more than one `router`") and _held(other, "interface irb.102: ")


def test_one_line_gone_from_a_group_that_stays_is_said_once() -> None:
    """A part of the pool stands outside the group, so the pool is written
    outside, with one router.  The group stays, without its lines."""
    text = GROUPED + "set access address-assignment pool P family inet dhcp-attributes domain-name lab.example\n"
    text += "set groups G system services ssh\n"
    job = _run(text, "juniper_junos")
    assert "set groups G system services ssh" in job.rendered
    assert "router 192.0.2.1" not in job.rendered
    said = [line for line in job.rendered.splitlines() if line.startswith("# review:") and "in no output" in line]
    assert len(said) + len(_rows(job, "`router`")) == 1
    assert job.status.value == "partial"
    # The interface's own line is still in the group.
    assert "group SRV interface irb.102" in job.rendered and not _rows(job, "interface irb.102: ")


def test_a_group_a_vlan_map_takes_the_line_out_of() -> None:
    """The interface goes by another name, and its line is in the output no more."""
    job = _run(GROUPED, "juniper_junos", {102: 103})
    assert "interface irb.102" not in job.rendered
    assert _held(job, "interface irb.102: ")
    assert not _rows(job, "`router`")


@pytest.mark.parametrize("target", ["cisco_iosxe_cli", "juniper_junos"])
def test_a_dropped_vlan_takes_its_own_pool(target: str) -> None:
    """One server group of both interfaces, whose last is the dropped."""
    for text in (TWO + _bind("SRV", "irb.101", "irb.102"), _vlans(101, 102) + _in_group(
        _pool("P", 101) + _pool("Q", 102) + _bind("SRV", "irb.101", "irb.102"),
    )):
        out = _run(text, target, {102: None}).rendered
        assert NET[101] in out and NET[102] not in out
        moved = _run(text, target, {102: 103})
        assert NET[101] in moved.rendered and NET[102] in moved.rendered
        if target == "juniper_junos":
            assert sorted(_on(moved.rendered).values()) == ["irb.101", "irb.103"]


def test_the_rows_name_a_few_and_count_the_rest() -> None:
    vids = range(200, 300)
    text = _vlans(101) + _pool("P", 101) + _bind("SRV", "irb.101", *(f"ge-0/0/{n}.0" for n in vids))
    (row,) = _rows(_run(text), "dhcp-local-server: interface ge-")
    assert len(row) < 600 and re.search(r"and \d+ more", row)
