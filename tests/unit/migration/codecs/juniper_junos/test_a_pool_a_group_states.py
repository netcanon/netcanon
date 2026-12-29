"""A DHCP pool that an applied configuration group states is written once.

Between two Junos configs the body of an applied group is written back,
and what it gave is written outside it as well.  The tree has no name for
a pool, so the one outside was another pool (``pool_irb_101``) for the
same network, in a job that said ``completed``.

Each output is read here as text, by a reader of its own: which pools and
which server groups its ``set`` lines state, in a group or outside.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

BASE = """\
set system host-name r1
set interfaces irb unit 101 family inet address 192.0.2.1/24
set interfaces irb unit 102 family inet address 198.51.100.1/24
set vlans v101 vlan-id 101
set vlans v101 l3-interface irb.101
set vlans v102 vlan-id 102
set vlans v102 l3-interface irb.102
"""

P = "access address-assignment pool P family inet"
Q = "access address-assignment pool Q family inet"
SERVER = "system services dhcp-local-server group"
POOL_P = (
    f"{P} network 192.0.2.0/24",
    f"{P} range A low 192.0.2.10",
    f"{P} range A high 192.0.2.99",
    f"{P} dhcp-attributes router 192.0.2.1",
    f"{SERVER} P interface irb.101",
)
POOL_Q = (
    f"{Q} network 198.51.100.0/24",
    f"{Q} range A low 198.51.100.10",
    f"{Q} range A high 198.51.100.99",
    f"{SERVER} Q interface irb.102",
)


def _group(name: str, *lines: str) -> str:
    return "".join(f"set groups {name} {line}\n" for line in lines)


def _top(*lines: str) -> str:
    return "".join(f"set {line}\n" for line in lines)


def _run(text: str, vlans: dict[int, int | None] | None = None):
    junos = get_codec("juniper_junos")
    return run_plan_with_checked_names(
        junos, junos, BASE + text, port_rename_map={}, vlan_rename_map=vlans or {},
    )


def _stated(output: str, head: str) -> set[tuple[str, str]]:
    """``(group, name)`` of each object the lines of *output* state after
    the words *head*; the group is ``""`` outside of one."""
    found = set()
    for line in output.splitlines():
        words = line.split()
        if words[:1] != ["set"]:
            continue
        group, words = (words[2], words[3:]) if words[1] == "groups" else ("", words[1:])
        k = len(head.split())
        if words[:k] == head.split():
            found.add((group, words[k]))
    return found


def _pools(output: str) -> set[tuple[str, str]]:
    return _stated(output, "access address-assignment pool") | _stated(output, "system services dhcp pool")


def _servers(output: str) -> set[tuple[str, str]]:
    return _stated(output, SERVER)


def _tree_pools(text: str) -> list[dict]:
    return [p.model_dump() for p in get_codec("juniper_junos").parse(text).dhcp_servers]


IN_ITS_GROUP = {
    "a group applied at the top": _group("G", *POOL_P) + "set apply-groups G\n",
    "applied at the top and lower down": (
        _group("G", *POOL_P) + "set apply-groups G\nset access apply-groups G\n"
    ),
    "stated outside with the same values": (
        _group("G", *POOL_P) + "set apply-groups G\n" + _top(*POOL_P)
    ),
    "a server group of another name": (
        _group("G", *POOL_P[:4], f"{SERVER} SRV interface irb.101") + "set apply-groups G\n"
    ),
    "with what it excludes": (
        _group("G", *POOL_P, f"{P} excluded-address 192.0.2.50") + "set apply-groups G\n"
    ),
    "with a lease and a second range": (
        _group("G", *POOL_P, f"{P} dhcp-attributes maximum-lease-time 600",
               f"{P} range B low 192.0.2.200 high 192.0.2.210") + "set apply-groups G\n"
    ),
}


@pytest.mark.parametrize("text", IN_ITS_GROUP.values(), ids=IN_ITS_GROUP)
def test_a_pool_the_group_gives_is_not_written_outside(text: str) -> None:
    job = _run(text)
    assert job.status.value == "completed"
    assert _pools(job.rendered) == {("G", "P")}
    assert {group for group, _ in _servers(job.rendered)} == {"G"}
    assert not [w for w in job.warnings if "DHCP" in w]
    read = _tree_pools(BASE + text)
    assert len(read) == 1
    assert _tree_pools(job.rendered) == read


def test_a_pool_two_groups_state_together_is_not_written_outside() -> None:
    dns = f"{P} dhcp-attributes name-server"
    text = (
        _group("G1", POOL_P[0], f"{dns} 192.0.2.5", POOL_P[4])
        + _group("G2", *POOL_P[1:4], f"{dns} 192.0.2.6")
        + "set apply-groups [ G1 G2 ]\n"
    )
    job = _run(text)
    assert _pools(job.rendered) == {("G1", "P"), ("G2", "P")}
    assert _tree_pools(job.rendered) == _tree_pools(BASE + text)
    assert sorted(_tree_pools(job.rendered)[0]["dns_servers"]) == ["192.0.2.5", "192.0.2.6"]


def test_a_pool_of_the_older_form_is_not_written_outside() -> None:
    text = _group(
        "G", "system services dhcp pool 192.0.2.0/24 address-range low 192.0.2.10 high 192.0.2.20",
        "system services dhcp pool 192.0.2.0/24 router 192.0.2.1",
    ) + "set apply-groups G\n"
    job = _run(text)
    assert _pools(job.rendered) == {("G", "192.0.2.0/24")}
    assert _tree_pools(job.rendered) == _tree_pools(BASE + text) != []


@pytest.mark.parametrize("text", [
    _group("G", *POOL_P) + _top(*POOL_P),
    _group("G", *POOL_P) + "set access apply-groups G\nset system apply-groups G\n",
], ids=["not applied", "applied lower down only"])
def test_a_group_that_is_not_written_leaves_the_pool_outside(text: str) -> None:
    job = _run(text)
    assert _pools(job.rendered) == {("", "pool_irb_101")}
    assert _servers(job.rendered) == {("", "pool_irb_101")}
    assert _tree_pools(job.rendered) == _tree_pools(BASE + text) != []


DIFFERS = {
    "an option stated outside": (
        _group("G", *POOL_P) + "set apply-groups G\n"
        + _top(f"{P} dhcp-attributes domain-name x.example")
    ),
    "another gateway outside": (
        _group("G", *POOL_P) + "set apply-groups G\n" + _top(f"{P} dhcp-attributes router 192.0.2.2")
    ),
    "a range stated outside": (
        _group("G", *POOL_P) + "set apply-groups G\n"
        + _top(f"{P} range B low 192.0.2.200 high 192.0.2.210")
    ),
    "the network stated outside": (
        _group("G", *POOL_P[1:]) + "set apply-groups G\n" + _top(POOL_P[0])
    ),
    "the interface stated outside": (
        _group("G", *POOL_P[:4]) + "set apply-groups G\n" + _top(POOL_P[4])
    ),
    "another lease lower down": (
        _group("G", *POOL_P) + _group("L", f"{P} dhcp-attributes maximum-lease-time 600")
        + "set apply-groups G\nset access apply-groups L\n"
    ),
}


@pytest.mark.parametrize("text", DIFFERS.values(), ids=DIFFERS)
def test_a_pool_that_differs_is_written_outside_only(text: str) -> None:
    """And the job says so, with the group and no value of the config.  It
    is held only where a line that went states what no output has: the
    group's own router, where the pool outside has another."""
    job = _run(text)
    assert job.status.value == ("partial" if text == DIFFERS["another gateway outside"] else "completed")
    assert _pools(job.rendered) == {("", "pool_irb_101")}
    assert _servers(job.rendered) == {("", "pool_irb_101")}
    said = [w for w in job.warnings if "apply-group(s) `G`" in w]
    assert len(said) == 1
    assert "192.0.2" not in said[0]
    assert _tree_pools(job.rendered) == _tree_pools(BASE + text) != []


def test_one_pool_of_two_differs() -> None:
    text = (
        _group("G", *POOL_P, *POOL_Q) + "set apply-groups G\n"
        + _top(f"{Q} dhcp-attributes domain-name x.example")
    )
    job = _run(text)
    assert _pools(job.rendered) == {("G", "P"), ("", "pool_irb_102")}
    assert _servers(job.rendered) == {("G", "P"), ("", "pool_irb_102")}
    assert any("4 line(s) of the apply-group(s) `G`" in w for w in job.warnings)


def test_a_patterns_range_does_not_double_the_one_outside() -> None:
    """A pool of the top level that a group's pattern gives its range: the
    range is written outside, under another name, so the pattern's goes.
    The option it gives is one value in both places, and stays."""
    text = (
        _top(POOL_P[0], POOL_P[4])
        + _group(
            "G", "access address-assignment pool <*> family inet range Z low 192.0.2.10 high 192.0.2.20",
            "access address-assignment pool <*> family inet dhcp-attributes domain-name x.example",
        )
        + "set apply-groups G\n"
    )
    job = _run(text)
    ranges = [line for line in job.rendered.splitlines() if " range " in line]
    assert ranges == [
        "set access address-assignment pool pool_irb_101 family inet range r1 low 192.0.2.10",
        "set access address-assignment pool pool_irb_101 family inet range r1 high 192.0.2.20",
    ]
    assert any(line.startswith("set groups G ") and "x.example" in line for line in job.rendered.splitlines())
    assert _tree_pools(job.rendered) == _tree_pools(BASE + text) != []


def test_a_pattern_that_matches_no_pool_outside_stays() -> None:
    text = (
        _top(*POOL_P)
        + _group("G", "access address-assignment pool <Z*> family inet range Z low 192.0.2.10 high 192.0.2.20")
        + "set apply-groups G\n"
    )
    assert ("G", "<Z*>") in _pools(_run(text).rendered)


def test_a_renumbered_vlan_takes_its_pool_out_of_the_group() -> None:
    """The map takes out the line that names the interface; what is left
    of the pool in the group is no longer the pool.  Nor is a server group
    left with no interface, which Junos does not commit."""
    text = (
        _group("G", *POOL_P, *POOL_Q, f"{SERVER} P overrides interface-client-limit 5")
        + "set apply-groups G\n"
    )
    job = _run(text, {101: 201})
    assert _pools(job.rendered) == {("G", "Q"), ("", "pool_irb_201")}
    assert _servers(job.rendered) == {("G", "Q"), ("", "pool_irb_201")}
    assert job.status.value == "partial"
    without = _run(text.replace(f"set groups G {SERVER} P overrides interface-client-limit 5\n", ""), {101: 201})
    assert _pools(without.rendered) == _pools(job.rendered)
    assert without.status.value == "completed"


def test_a_dropped_vlan_takes_the_rest_of_its_server_group() -> None:
    text = (
        _group("G", *POOL_P, *POOL_Q, f"{SERVER} P overrides interface-client-limit 5")
        + "set apply-groups G\n"
    )
    job = _run(text, {101: None})
    assert _pools(job.rendered) == {("G", "Q")}
    assert _servers(job.rendered) == {("G", "Q")}
    assert any("'irb.101' removed" in w for w in job.warnings)


#: What the parser reads nothing of, or cannot read, in a group.
NOT_READ = {
    "an option": f"{P} dhcp-attributes boot-file x.bin",
    "a statement of the server group": f"{SERVER} P overrides interface-client-limit 5",
    "another address family": "access address-assignment pool P family inet6 prefix 2001:db8::/64",
    "a range it cannot read": f"{P} range B low 192.0.2.9 high 192.0.2.3",
    "an exclusion it cannot read": f"{P} excluded-address nothing",
}


@pytest.mark.parametrize("line", NOT_READ.values(), ids=NOT_READ)
def test_a_line_that_is_not_read_holds_the_job_where_it_goes(line: str) -> None:
    """It stands in the group as long as the pool does.  Where the pool is
    written outside, the line is in no output: the job is partial and one
    comment line of the output says how many such lines there are."""
    group = _group("G", *POOL_P, line) + "set apply-groups G\n"
    outside = _top(f"{P} dhcp-attributes domain-name x.example")

    stays = _run(group)
    assert f"set groups G {line}" in stays.rendered.splitlines()
    assert stays.status.value == "completed"

    goes = _run(group + outside)
    assert _pools(goes.rendered) == {("", "pool_irb_101")}
    assert line not in goes.rendered
    assert goes.status.value == "partial"
    said = [text for text in goes.rendered.splitlines() if text.startswith("# review:")]
    assert len(said) == 1
    assert "6 line(s) of the apply-group(s) `G`" in said[0]
    assert "1 of the lines state(s) something that is in no output" in said[0]

    # The same job without the line is not held.
    assert _run(_group("G", *POOL_P) + "set apply-groups G\n" + outside).status.value == "completed"


OPTIONS = "access address-assignment pool <*> family inet dhcp-attributes"


@pytest.mark.parametrize("vlans", [{}, {101: 201}], ids=["no map", "a renumbered VLAN"])
@pytest.mark.parametrize(("option", "stays", "status"), [
    ("router 192.0.2.1", True, "completed"),
    ("router 192.0.2.7", False, "partial"),
    ("name-server 192.0.2.8", True, "completed"),
    ("domain-name x.example", True, "completed"),
    ("boot-file x.bin", True, "completed"),
])
def test_a_patterns_option_stays_where_the_pool_outside_has_it(
    option: str, stays: bool, status: str, vlans: dict[int, int | None],
) -> None:
    """A router and a name server are lists on Junos: one of the pattern's
    beside another outside would be two in effect."""
    job = _run(_top(*POOL_P) + _group("G", f"{OPTIONS} {option}") + "set apply-groups G\n", vlans)
    assert (f"set groups G {OPTIONS} {option}" in job.rendered.splitlines()) is stays
    routers = {line.split()[-1] for line in job.rendered.splitlines() if " dhcp-attributes router " in line}
    assert routers == {"192.0.2.1"}
    assert job.status.value == status


def test_a_pattern_goes_that_matches_the_name_made_for_a_pool() -> None:
    """``<pool*>`` gave the source's pool P nothing, and would give
    pool_irb_101 a router; ``<P>`` gave P an option no output has."""
    made = "access address-assignment pool <pool*> family inet dhcp-attributes"
    job = _run(_top(*POOL_P) + _group("G", f"{made} router 192.0.2.7") + "set apply-groups G\n")
    assert _pools(job.rendered) == {("", "pool_irb_101")}
    assert job.status.value == "partial"
    was = "access address-assignment pool <P> family inet dhcp-attributes"
    job = _run(_top(*POOL_P) + _group("G", f"{was} boot-file x.bin") + "set apply-groups G\n")
    assert _pools(job.rendered) == {("", "pool_irb_101")}
    assert job.status.value == "partial"


def test_a_server_group_whose_interface_is_stated_outside_holds_the_job() -> None:
    """Two pools and a server group of another name: the pool of its
    interface's network is on it, and is written outside with it.  What
    the group says of the server group would then bind none."""
    text = (
        _group("G", *POOL_P[:4], *POOL_Q[:3], f"{SERVER} SRV overrides interface-client-limit 5")
        + "set apply-groups G\n" + _top(f"{SERVER} SRV interface irb.101")
    )
    job = _run(text)
    assert _servers(job.rendered) == {("", "pool_irb_101")}
    assert _pools(job.rendered) == {("", "pool_irb_101"), ("G", "Q")}
    assert job.status.value == "partial"


def test_a_dropped_vlan_takes_a_pool_whose_network_stands_outside() -> None:
    """The group's lines for it do not say its network; without them a
    pool with none would be left."""
    job = _run(
        _top(POOL_P[0]) + _group("G", *POOL_P[1:], *POOL_Q) + "set apply-groups G\n",
        {101: None},
    )
    assert " pool P " not in job.rendered
    assert _pools(job.rendered) == {("G", "Q")}
    assert _servers(job.rendered) == {("G", "Q")}


@pytest.mark.parametrize("line", [
    "access address-assignment pool <*>",
    "access address-assignment pool <*> family inet",
    "access address-assignment pool P",
    "access address-assignment pool P family inet",
])
def test_a_line_that_only_opens_a_pool_states_nothing(line: str) -> None:
    job = _run(_top(*POOL_P) + _group("G", line) + "set apply-groups G\n")
    assert job.status.value == "completed", job.error
    # The pattern's line can stand: it gives no pool anything.
    assert _pools(job.rendered) - {("G", "<*>")} == {("", "pool_irb_101")}


@pytest.mark.parametrize("statement", ["", f"{SERVER} P overrides interface-client-limit 5"])
def test_a_server_group_that_serves_another_interface_stands(statement: str) -> None:
    """The group has the name of the pool that goes with its VLAN, and
    serves an interface that stands."""
    text = _group(
        "G", *POOL_P[:4], *POOL_Q[:3], f"{SERVER} P interface irb.101", f"{SERVER} P interface irb.102",
        *([statement] if statement else []),
    ) + "set apply-groups G\n"
    lines = _run(text, {102: None}).rendered.splitlines()
    assert f"set groups G {SERVER} P interface irb.101" in lines
    assert f"set groups G {SERVER} P interface irb.102" not in lines
    if statement:
        assert f"set groups G {statement}" in lines

    # With no interface left it goes whole.
    lines = _run(text.replace(f"set groups G {SERVER} P interface irb.101\n", ""), {102: None}).rendered.splitlines()
    assert not [line for line in lines if f"{SERVER} P" in line]


def test_the_servers_other_interface_stays() -> None:
    text = (
        _group("G", *POOL_P, f"{SERVER} S interface irb.101", f"{SERVER} S interface irb.102")
        + "set apply-groups G\n" + _top(f"{P} dhcp-attributes domain-name x.example")
    )
    lines = _run(text).rendered.splitlines()
    assert [line for line in lines if line.startswith("set groups") and SERVER in line] == [
        f"set groups G {SERVER} S interface irb.102",
    ]


def test_another_target_is_given_the_pool_once() -> None:
    text = _group("G", *POOL_P) + "set apply-groups G\n"
    job = run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), BASE + text, port_rename_map={},
    )
    assert len([p for p in get_codec("arista_eos").parse(job.rendered).dhcp_servers if p.network]) == 1
