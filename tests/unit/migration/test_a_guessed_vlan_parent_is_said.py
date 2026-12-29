"""A VLAN put on a port the source does not name for it is said.

OPNsense and FortiOS hang each VLAN on ONE port.  Another platform's config
states no such port, so the renderer takes one.  Up to 0.9.0 it said
nothing of it: a config with one routed port and its VLANs on no trunk had
each VLAN tagged on that port, in a job that said ``completed``.

The job has at most two rows for the ports taken
(``netcanon/migration/codecs/_chosen_parents.py``): one for the guesses --
the source does not tag the VLAN on that port -- which holds the job
``partial``, and one, which holds nothing, for the VLANs that more than one
port of the source carries.  Small configs here, with what each source says
written beside it by hand; the port a VLAN is on is read from the OUTPUT.

A config with a switched trunk is ``partial`` on both targets whatever the
rows say (they have no switchport), so what stays ``completed`` is shown
with a source that states the parent.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from netcanon.migration._said import rows_while_rendering
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv4Address,
    CanonicalLAG,
    CanonicalVlan,
)
from netcanon.migration.codecs._chosen_parents import ChosenParents
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

TARGETS = ("fortigate_cli", "opnsense")
HOLDS = "; the job is partial for this"
GUESS = "the source does not tag"
SEVERAL = "the output has a VLAN on one port"

#: One routed port, and two VLANs with an address on no port at all.
_ROUTED = """set system host-name r1
set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24
set vlans v20 vlan-id 20
set vlans v20 l3-interface irb.20
set vlans v30 vlan-id 30
set interfaces irb unit 20 family inet address 198.51.100.1/24
"""

#: VLAN 20 on a port the config has no other line for.
_ON_A_PORT_NOT_CONFIGURED = {
    "fortigate_cli": (
        'config system interface\n    edit "port1"\n        set ip 192.0.2.1 255.255.255.0\n    next\n'
        '    edit "v20"\n        set ip 198.51.100.1 255.255.255.0\n        set interface "port9"\n'
        "        set vlanid 20\n    next\nend\n"
    ),
    "opnsense": (
        '<?xml version="1.0"?>\n<opnsense><interfaces>'
        "<lan><enable>1</enable><if>igb0</if><ipaddr>192.0.2.1</ipaddr><subnet>24</subnet></lan>"
        "<opt1><enable>1</enable><if>vlan0.20</if><ipaddr>198.51.100.1</ipaddr><subnet>24</subnet></opt1>"
        "</interfaces><vlans><vlan><if>igb9</if><tag>20</tag><vlanif>vlan0.20</vlanif></vlan></vlans></opnsense>\n"
    ),
}

_TRUNK = "switchport mode trunk"


def _allows(vlans: str) -> tuple[str, str]:
    return _TRUNK, f"switchport trunk allowed vlan {vlans}"


def _iosxe(*ports: tuple[int, tuple[str, ...]], vlans: tuple[int, ...] = (10, 20), more: str = "") -> str:
    out = ["hostname sw1", "!"]
    for vid in vlans:
        out += [f"vlan {vid}", f" name v{vid}", "!"]
    for number, lines in ports:
        out += [f"interface GigabitEthernet1/0/{number}", *(f" {line}" for line in lines), "!"]
    return "\n".join([*out, *more.splitlines(), "end", ""])


def _job(text: str, target: str, source: str = "cisco_iosxe_cli", **ports: str) -> Any:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map=ports.get("ports", {}),
    )
    assert job.rendered, job.error
    return job


def _rows(job: Any) -> list[str]:
    """The rows of the ports taken: never more than one of a kind, and the
    kind that holds the job is the guess."""
    rows = [row for row in job.dropped_tier3_sections if row.startswith("vlan parents: ")]
    assert [GUESS in row for row in rows] in ([], [True], [False], [True, False]), rows
    for row in rows:
        assert (GUESS in row) is row.endswith(HOLDS), row
        assert (GUESS in row) is not (SEVERAL in row), row
        assert "'" not in row and "\n" not in row
    if any(GUESS in row for row in rows):
        assert job.status.value == "partial"
        assert "The output has VLANs on a port the source does not tag them on" in job.error
    else:
        assert "does not tag them on" not in (job.error or "")
    return [row.removeprefix("vlan parents: ").removesuffix(HOLDS) for row in rows]


def _parents(job: Any, target: str) -> dict[int, str]:
    """The port each VLAN of the output is on, read from its text."""
    if target == "opnsense":
        found = re.findall(r"<if>([^<]+)</if>\s*<tag>(\d+)</tag>", job.rendered)
        return {int(tag): port for port, tag in found}
    parents = {}
    for block in re.split(r"\n    next\n", job.rendered):
        tag, port = re.search(r"set vlanid (\d+)", block), re.search(r'set interface "([^"]+)"', block)
        if tag and port:
            parents[int(tag[1])] = port[1]
    return parents


def _comments(job: Any) -> list[str]:
    return [line.strip() for line in job.rendered.splitlines() if "goes to the switch" in line]


def _said_on(target: str, words: str, rows: list[str], job: Any) -> None:
    """*words* are the guess row's, and FortiOS's one comment line has them;
    an OPNsense output has no comment (no proof that its import takes one)."""
    assert [row for row in rows if GUESS in row] == [words]
    assert _comments(job) == ([f"# review: {words}"] if target == "fortigate_cli" else [])


_CHOOSE = "choose the port that goes to the switch"


@pytest.mark.parametrize("target", TARGETS)
class TestAGuess:
    def test_the_vlans_of_a_router_with_one_port(self, target: str) -> None:
        """The job that said ``completed``: nothing else holds it."""
        job = _job(_ROUTED, target, "juniper_junos")
        port = _parents(job, target)[20]
        assert _parents(job, target) == {20: port, 30: port}
        assert port in job.port_renames.values()
        _said_on(target, f"VLANs 20, 30 on {port} -- the source does not tag them there; {_CHOOSE}", _rows(job), job)
        assert len(_rows(job)) == 1
        # Nothing but the row: no other reason, and no warning says it again.
        assert job.error.startswith("The output has VLANs on a port") and job.validation.severity != "block"
        assert not [warning for warning in job.warnings if "goes to the switch" in warning]

    def test_the_vlan_of_an_interface(self, target: str) -> None:
        """A VLAN interface the source states, and no trunk."""
        routed = (1, ("no switchport", "ip address 192.0.2.1 255.255.255.0"))
        svi = "interface Vlan20\n ip address 198.51.100.1 255.255.255.0\n!"
        job = _job(_iosxe(routed, vlans=(20,), more=svi), target)
        port = job.port_renames["GigabitEthernet1/0/1"]
        assert _parents(job, target) == {20: port}
        _said_on(target, f"VLAN 20 on {port} -- the source does not tag it there; {_CHOOSE}", _rows(job), job)

    def test_the_vlan_a_trunk_does_not_name(self, target: str) -> None:
        job = _job(_iosxe((1, _allows("10"))), target)
        port = _parents(job, target)[20]
        _said_on(target, f"VLAN 20 on {port} -- the source does not tag it there; {_CHOOSE}", _rows(job), job)
        assert len(_rows(job)) == 1

    def test_an_access_vlan_is_not_tagged(self, target: str) -> None:
        """The source sends VLAN 10 out of the port untagged."""
        job = _job(_iosxe((1, ("switchport mode access", "switchport access vlan 10")), vlans=(10,)), target)
        port = _parents(job, target)[10]
        _said_on(target, f"VLAN 10 on {port} -- the source does not tag it there; {_CHOOSE}", _rows(job), job)

    def test_the_names_are_the_outputs(self, target: str) -> None:
        name = {"fortigate_cli": "wan1", "opnsense": "igb7"}[target]
        job = _job(_ROUTED, target, "juniper_junos", ports={"ge-0/0/1": name})
        assert _parents(job, target)[20] == name
        assert _rows(job)[0].startswith(f"VLANs 20, 30 on {name} -- ")

    def test_beside_one_of_several(self, target: str) -> None:
        """VLAN 10 on two trunks, VLAN 20 on none: a row each."""
        job = _job(_iosxe((1, _allows("10")), (2, _allows("10"))), target)
        guess, several = _rows(job)
        assert guess.startswith("VLAN 20 on ") and several.startswith("VLAN 10 on ")
        assert len(_comments(job)) == (target == "fortigate_cli")

    def test_many_vlans_are_one_short_row(self, target: str) -> None:
        ids = tuple(range(10, 90, 2))
        job = _job(_iosxe((1, _allows("5")), vlans=ids), target)
        port = _parents(job, target)[10]
        assert _rows(job)[0].startswith(
            f"VLANs 10, 12, 14, 16, 18, 20, 22, 24, 26, 28 and more (40 in all) on {port} -- "
        )


@pytest.mark.parametrize("target", TARGETS)
class TestOneOfSeveral:
    @pytest.mark.parametrize(("first", "second"), [
        (_allows("10,20"), _allows("10,20")),
        ((_TRUNK,), (_TRUNK,)),
        (_allows("10,20"), (_TRUNK,)),
        ((_TRUNK,), _allows("10,20")),
    ], ids=["both name them", "both have every VLAN", "one names them", "the other names them"])
    def test_the_other_is_named(self, first: tuple[str, ...], second: tuple[str, ...], target: str) -> None:
        """Nothing holds the job for it, and the output has no line."""
        job = _job(_iosxe((1, first), (2, second)), target)
        ports = [job.port_renames[f"GigabitEthernet1/0/{n}"] for n in (1, 2)]
        taken = _parents(job, target)[10]
        other = ports[1 - ports.index(taken)]
        (row,) = _rows(job)
        # A trunk with no list carries VLAN 1 too, and only one of them does
        # where the other names its VLANs.
        both = "1, 10, 20" if first == second == (_TRUNK,) else "10, 20"
        assert row.startswith(f"VLANs {both} on {taken} (also on {other}) -- {SEVERAL}"), row
        assert not _comments(job)

    def test_more_ports_than_a_row_names(self, target: str) -> None:
        job = _job(_iosxe(*((n, _allows("10,20")) for n in range(1, 7))), target)
        names = [job.port_renames[f"GigabitEthernet1/0/{n}"] for n in range(1, 7)]
        (row,) = _rows(job)
        taken = _parents(job, target)[10]
        first = [name for name in names if name != taken][:3]
        assert f"on {taken} (also on {', '.join(first)} and more) -- " in row

    def test_no_more_than_a_row_names(self, target: str) -> None:
        job = _job(_iosxe(*((n, _allows("10,20")) for n in range(1, 5))), target)
        assert "and more" not in _rows(job)[0] and _rows(job)[0].count(",") == 3

    def test_a_lag_and_a_port(self, target: str) -> None:
        """The LAG is taken, its members are not named beside it."""
        member = (*_allows("10,20"), "channel-group 1 mode active")
        lag = "interface Port-channel1\n switchport mode trunk\n switchport trunk allowed vlan 10,20\n!"
        job = _job(_iosxe((1, member), (2, member), (3, _allows("20")), more=lag), target)
        lag_name, other = _parents(job, target)[20], job.port_renames["GigabitEthernet1/0/3"]
        assert lag_name == job.port_renames["Port-channel1"]
        assert [row.split(" -- ")[0] for row in _rows(job)] == [f"VLAN 20 on {lag_name} (also on {other})"]


@pytest.mark.parametrize("target", TARGETS)
class TestNothingIsSaid:
    @pytest.mark.parametrize("trunk", [_allows("10,20"), (_TRUNK,)], ids=["names them", "every VLAN"])
    def test_the_only_trunk(self, trunk: tuple[str, ...], target: str) -> None:
        job = _job(_iosxe((1, trunk), (2, ("no switchport", "ip address 192.0.2.1 255.255.255.0"))), target)
        assert _parents(job, target)[10] == job.port_renames["GigabitEthernet1/0/1"]
        assert _rows(job) == [] and not _comments(job)

    def test_a_parent_the_source_states(self, target: str) -> None:
        """A FortiOS VLAN interface names its port: ``completed``."""
        job = _job(
            'config system interface\n    edit "port1"\n        set ip 192.0.2.1 255.255.255.0\n    next\n'
            '    edit "v20"\n        set ip 198.51.100.1 255.255.255.0\n        set interface "port1"\n'
            "        set vlanid 20\n    next\nend\n",
            target, "fortigate_cli",
        )
        assert 20 in _parents(job, target)
        assert _rows(job) == [] and job.status.value == "completed", job.error

    @pytest.mark.parametrize("source", ["fortigate_cli", "opnsense"])
    def test_a_stated_parent_with_no_lines_of_its_own(self, source: str, target: str) -> None:
        """The config names the port the VLAN is on and says nothing else of
        it.  FortiOS to FortiOS has a line of its own for that."""
        job = _job(_ON_A_PORT_NOT_CONFIGURED[source], target, source)
        assert 20 in _parents(job, target)
        assert _rows(job) == [] and not _comments(job)

    def test_a_stated_parent_of_an_interface_with_no_tag(self, target: str) -> None:
        """A tree no parser of today makes: a VLAN interface that states its
        parent, and its tag only by its name."""
        address = [CanonicalIPv4Address(ip="198.51.100.1", prefix_length=24)]
        tree = CanonicalIntent(interfaces=[
            CanonicalInterface(name="port1", ipv4_addresses=address),
            CanonicalInterface(
                name="vlan20", vlan_parent="port9", interface_type="ianaift:l3ipvlan", ipv4_addresses=address,
            ),
        ])
        with rows_while_rendering() as rows:
            get_codec(target).render(tree)
        assert rows == []
        tree.interfaces[1].vlan_parent = ""
        with rows_while_rendering() as rows:
            get_codec(target).render(tree)
        assert len(rows) == 1 and GUESS in rows[0]

    def test_a_unit_whose_tag_is_not_read(self, target: str) -> None:
        """OS10: the name of the unit says the port, whatever its tag."""
        job = _job(
            "hostname r1\n!\ninterface ethernet1/1/1\n no shutdown\n no switchport\n ip address 192.0.2.1/24\n!\n"
            "interface ethernet1/1/1.20\n no shutdown\n ip address 198.51.100.1/24\n!\n",
            target, "dell_os10",
        )
        port = job.port_renames["ethernet1/1/1"]
        assert f"{port}.20" in job.rendered
        assert _rows(job) == [] and not _comments(job)

    def test_a_sub_interface_is_on_its_port(self, target: str) -> None:
        job = _job(
            "hostname r1\n!\ninterface GigabitEthernet0/0/1\n ip address 192.0.2.1 255.255.255.0\n!\n"
            "interface GigabitEthernet0/0/1.20\n encapsulation dot1Q 20\n"
            " ip address 198.51.100.1 255.255.255.0\n!\nend\n",
            target,
        )
        assert 20 in _parents(job, target)
        assert _rows(job) == []


def _settled(intent: CanonicalIntent, *put: tuple[int, str]) -> tuple[str, list[str]]:
    chosen = ChosenParents(intent)
    for vid, parent in put:
        chosen.put(vid, parent)
    with rows_while_rendering() as rows:
        words = chosen.settle()
    return words, [row.removeprefix("vlan parents: ").split(" -- ")[0] for row in rows]


def _trunk(name: str, *vlans: int) -> CanonicalInterface:
    return CanonicalInterface(name=name, switchport_mode="trunk", trunk_allowed_vlans=list(vlans))


class TestTheRule:
    def test_nothing_put_is_nothing_said(self) -> None:
        assert _settled(CanonicalIntent()) == ("", [])

    def test_a_vlan_on_two_parents_is_in_one_row(self) -> None:
        """Two VLAN interfaces of one tag, one of them on a guess."""
        tree = CanonicalIntent(interfaces=[_trunk("a", 10), _trunk("b", 10), CanonicalInterface(name="c")])
        assert _settled(tree, (10, "a"), (10, "c"))[1] == ["VLAN 10 on c"]
        assert _settled(tree, (10, "c"), (10, "a"))[1] == ["VLAN 10 on c"]

    def test_a_port_only_the_vlans_record_lists(self) -> None:
        tree = CanonicalIntent(
            vlans=[CanonicalVlan(id=10, tagged_ports=["m1"]), CanonicalVlan(id=20, untagged_ports=["m1"])],
            lags=[CanonicalLAG(name="lag1", members=["m1"])],
        )
        assert _settled(tree, (10, "lag1"), (20, "lag1"))[1] == ["VLAN 20 on lag1"]
        assert _settled(tree, (10, "m1"), (10, "lag2"))[1] == ["VLAN 10 on lag2"]

    def test_a_lag_the_vlans_record_lists(self) -> None:
        tree = CanonicalIntent(
            vlans=[CanonicalVlan(id=10, tagged_ports=["lag1"])], lags=[CanonicalLAG(name="lag1", members=["m1"])],
        )
        assert _settled(tree, (10, "lag1")) == ("", [])

    def test_a_port_met_twice_is_named_once(self) -> None:
        """Two records of one name: one names the VLAN, one has every VLAN."""
        tree = CanonicalIntent(interfaces=[_trunk("a", 10), _trunk("b", 10), _trunk("b", *range(1, 4095))])
        assert _settled(tree, (10, "a"))[1] == ["VLAN 10 on a (also on b)"]

    def test_the_one_taken_need_not_be_the_first(self) -> None:
        """Past the ports that are kept for a row, the parent still carries it."""
        ports = [f"p{n}" for n in range(9)]
        tree = CanonicalIntent(interfaces=[_trunk(name, 10) for name in ports])
        assert _settled(tree, (10, "p8"))[1] == ["VLAN 10 on p8 (also on p0, p1, p2 and more)"]

    def test_five_groups_and_a_count(self) -> None:
        tree = CanonicalIntent()
        words, _ = _settled(tree, *((vid, f"p{vid}") for vid in range(10, 18)))
        assert words.startswith(
            "VLAN 10 on p10; VLAN 11 on p11; VLAN 12 on p12; VLAN 13 on p13; VLAN 14 on p14; and 3 more -- "
        )

    def test_outside_a_job_the_words_are_the_same(self) -> None:
        chosen = ChosenParents(CanonicalIntent())
        chosen.put(10, "a")
        assert chosen.settle() == _settled(CanonicalIntent(), (10, "a"))[0] != ""
