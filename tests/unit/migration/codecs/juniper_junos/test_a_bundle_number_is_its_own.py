"""No two bundles of a Junos output share an ``ae`` number.

A LAG's Junos name is ``ae<N>``.  The renderer takes N from the digits
its name ends in (``bond0``, ``Port-Channel10``) and gives a LAG whose
name ends in none a number of a count.  The count did not look at the
numbers the names had taken, so a LAG ``bond0`` beside a LAG
``bond-wan`` was ``ae0`` twice, and the output bound the ports of both
to one bundle.

Now the numbers the names state are given first, whatever the order of
the LAGs, and each other LAG takes the lowest number that no bundle
and no interface of the tree has.

A number of its own is half of it.  An operator who settles the name
``bond-wan`` with itself keeps the LAG's address on ``bond-wan`` while
its ports are in ``ae1``: a comment line of the output says so, and a
warning of the job, wherever a line has a bundle by a name that is not
its ``ae<N>``.

The output is read as TEXT, by this module's own reader: a parser that
reads two bundles of one name reads one bundle, with nothing to show
that there were two.
"""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import replace
from types import SimpleNamespace

import pytest

from netcanon.migration import limits as L
from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface, CanonicalLAG
from netcanon.migration.codecs.juniper_junos import render
from netcanon.migration.codecs.juniper_junos.render import _bundles_by_another_name
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

JUNOS = "juniper_junos"

_BOND0 = "add mode=802.3ad name=bond0 slaves=ether1,ether2\n"
_BOND_WAN = "add mode=802.3ad name=bond-wan slaves=ether3,ether4\n"
_HEADER = "# 2026-12-24 00:00:00 by RouterOS 7.16\n/interface bonding\n"
_ADDRESSES = (
    "/ip address\n"
    "add address=192.0.2.1/24 interface=bond0\n"
    "add address=198.51.100.1/24 interface=bond-wan\n"
)


def _tree(*lags: str, others: tuple[str, ...] = ()) -> CanonicalIntent:
    """A tree of *lags*, each with a port of its own, ``xe-0/0/<n>`` in
    their order, and the interfaces *others*."""
    return CanonicalIntent(
        lags=[CanonicalLAG(name=name, members=[f"xe-0/0/{n}"]) for n, name in enumerate(lags)],
        interfaces=[
            *(CanonicalInterface(name=f"xe-0/0/{n}", lag_member_of=name) for n, name in enumerate(lags)),
            *(CanonicalInterface(name=name, description="in use") for name in others),
        ],
    )


def _bundle_of(rendered: str) -> dict[str, str]:
    """Each port of the output that is in a bundle, and the bundle."""
    found: dict[str, str] = {}
    for line in rendered.splitlines():
        words = line.split()
        if words[:2] == ["set", "interfaces"] and words[3:5] == ["ether-options", "802.3ad"]:
            assert words[2] not in found, f"{words[2]} is in two bundles"
            found[words[2]] = words[5]
    return found


def _device_count(rendered: str) -> int:
    counts = [
        line.split()[-1] for line in rendered.splitlines()
        if line.startswith("set chassis aggregated-devices ethernet device-count ")
    ]
    assert len(counts) == 1
    return int(counts[0])


def _rendered(tree: CanonicalIntent) -> str:
    rendered = get_codec(JUNOS).render(tree)
    assert isinstance(rendered, str)
    return rendered


def _numbers(tree: CanonicalIntent) -> list[str]:
    """The bundle of each LAG's port, in the order of the LAGs."""
    bundles = _bundle_of(_rendered(tree))
    return [bundles[f"xe-0/0/{n}"] for n in range(len(tree.lags))]


def _job(text: str, entries: dict[str, str | None]) -> MigrationJob:
    """As a plan request runs it: a port map, empty or not, never none."""
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(JUNOS), text, port_rename_map=entries,
    )
    assert isinstance(job.rendered, str)
    return job


def _ports_of(rendered: str) -> dict[str, set[str]]:
    """Each bundle of the output, and its ports."""
    found: dict[str, set[str]] = {}
    for port, bundle in _bundle_of(rendered).items():
        found.setdefault(bundle, set()).add(port)
    return found


def _device_of(rendered: str, address: str) -> list[str]:
    """The devices *address* is on."""
    return [
        line.split()[2] for line in rendered.splitlines()
        if line.startswith("set interfaces ") and line.endswith(f" address {address}")
    ]


def _bundle_warnings(job: MigrationJob) -> list[str]:
    return [w for w in job.warnings if w.startswith("Review: the LAG ")]


def _bundle_lines(rendered: str) -> list[str]:
    return [line for line in rendered.splitlines() if line.startswith("# review: the LAG ")]


@pytest.mark.parametrize("bonds", [_BOND0 + _BOND_WAN, _BOND_WAN + _BOND0], ids=["digits-first", "digits-last"])
class TestTheThreeAnswers:
    """The name ``bond-wan`` is one the translator cannot read.  The job
    lists it, and an entry settles it: another name, itself, or null."""

    def test_no_answer(self, bonds: str) -> None:
        job = _job(_HEADER + bonds + _ADDRESSES, {})
        assert job.status is MigrationJobStatus.partial
        assert job.untranslated_ports == ["bond-wan"]
        assert {b: len(p) for b, p in _ports_of(job.rendered).items()} == {"ae0": 2, "ae1": 2}
        assert len(_bundle_warnings(job)) == 1

    def test_the_number_the_job_gives(self, bonds: str) -> None:
        """The entry the warning offers, read from its words: the
        bundle it names is one no other LAG has."""
        kept = _job(_HEADER + bonds + _ADDRESSES, {"bond-wan": "bond-wan"})
        [warning] = _bundle_warnings(kept)
        offered = re.search(r"in the source to (ae\d+) moves them", warning)
        assert offered, warning
        assert _ports_of(kept.rendered)[offered.group(1)] == {"ge-0/0/3", "ge-0/0/4"}

        job = _job(_HEADER + bonds + _ADDRESSES, {"bond-wan": offered.group(1)})
        assert job.status is MigrationJobStatus.completed, job.error
        assert job.warnings == []
        assert _ports_of(job.rendered) == {
            "ae0": {"ge-0/0/1", "ge-0/0/2"}, offered.group(1): {"ge-0/0/3", "ge-0/0/4"},
        }
        assert _device_of(job.rendered, "192.0.2.1/24") == ["ae0"]
        assert _device_of(job.rendered, "198.51.100.1/24") == [offered.group(1)]
        assert _bundle_lines(job.rendered) == []

    def test_its_own_name(self, bonds: str) -> None:
        job = _job(_HEADER + bonds + _ADDRESSES, {"bond-wan": "bond-wan"})
        assert job.status is MigrationJobStatus.partial
        assert _ports_of(job.rendered) == {
            "ae0": {"ge-0/0/1", "ge-0/0/2"}, "ae1": {"ge-0/0/3", "ge-0/0/4"},
        }
        assert _device_of(job.rendered, "198.51.100.1/24") == ["bond-wan"]
        [warning] = _bundle_warnings(job)
        assert "the LAG bond-wan is written as ae1," in warning
        assert len(_bundle_lines(job.rendered)) == 1

    def test_null(self, bonds: str) -> None:
        job = _job(_HEADER + bonds + _ADDRESSES, {"bond-wan": None})
        assert _ports_of(job.rendered) == {"ae0": {"ge-0/0/1", "ge-0/0/2"}}
        assert _device_of(job.rendered, "198.51.100.1/24") == []
        assert "bond-wan" not in job.rendered
        assert _bundle_warnings(job) == []

    def test_its_own_name_that_no_line_has(self, bonds: str) -> None:
        """With no address the LAG is its ports and its number, and the
        output has it by no other name."""
        job = _job(_HEADER + bonds, {"bond-wan": "bond-wan"})
        assert {b: len(p) for b, p in _ports_of(job.rendered).items()} == {"ae0": 2, "ae1": 2}
        assert "bond-wan" not in job.rendered
        assert _bundle_warnings(job) == []
        assert job.status is MigrationJobStatus.completed, job.error


def test_a_name_that_states_its_number_is_said_too() -> None:
    """``bond0`` kept as it is: its ports are in ``ae0`` and its address
    is not."""
    job = _job(_HEADER + _BOND0 + _ADDRESSES.replace("bond-wan", "ether3"), {"bond0": "bond0"})
    assert job.status is MigrationJobStatus.partial
    [warning] = _bundle_warnings(job)
    assert "the LAG bond0 is written as ae0," in warning


#: The FortiOS aggregate ``fortilink``, a LAG by the config's own list
#: whose name has no number: the port translator leaves it as it is.
_FORTILINK = """config system interface
    edit "port3"
        set vdom "root"
    next
    edit "port4"
        set vdom "root"
    next
    edit "fortilink"
        set vdom "root"
        set ip 192.0.2.1 255.255.255.0
        set type aggregate
        set member "port3" "port4"
    next
end
"""


def test_the_entry_offered_is_by_the_name_in_the_source() -> None:
    """The renderer has the LAG by the name an entry gave it, and an
    entry by that name moves nothing: the words ask for the source's."""
    def run(entries: dict[str, str | None]) -> MigrationJob:
        job = run_plan_with_checked_names(
            get_codec("fortigate_cli"), get_codec(JUNOS), _FORTILINK, port_rename_map=entries,
        )
        assert isinstance(job.rendered, str)
        return job

    [warning] = _bundle_warnings(run({}))
    assert "the LAG fortilink is written as ae0," in warning

    [warning] = _bundle_warnings(run({"fortilink": "ge-0/0/1"}))
    assert "the LAG ge-0/0/1 is written as ae1," in warning
    assert "from the name the LAG has in the source to ae1 " in warning
    assert _bundle_warnings(run({"fortilink": "ge-0/0/1", "ge-0/0/1": "ae1"})) == [warning]

    job = run({"fortilink": "ae1"})
    assert _bundle_warnings(job) == []
    assert _ports_of(job.rendered) == {"ae1": {"ge-0/0/3", "ge-0/0/4"}}
    assert _device_of(job.rendered, "192.0.2.1/24") == ["ae1"]


@pytest.mark.parametrize("line", [
    "set interfaces lacp trunk description \"to the core\"",
    "set interfaces lacp trunk.10 unit 0 vlan-id 10",
    "set routing-instances RED interface lacp trunk.0",
])
def test_a_line_that_has_an_old_name_of_two_words(line: str) -> None:
    bundles = {"lacp trunk": "ae0", "uplink": "ae1"}
    assert _bundles_by_another_name([line], bundles) == [("lacp trunk", "ae0")]


@pytest.mark.parametrize("line", [
    "set interfaces ge-0/0/1 unit 0",
    "set interfaces " + "interface " * 2_000 + "unit 0",
    "set interfaces ge-0/0/1 description \"" + "interface " * 2_000 + "\"",
], ids=["a-short-line", "a-long-line", "a-long-description"])
def test_the_names_looked_for_on_a_line_are_few(line: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """LAG names of every length up to 300 words, and one line: the
    names tried are no more than the bound for each word of the line."""
    tried: list[str] = []
    real = render._names_a_line_may_have

    def counted(line: str, sizes: list[int]) -> Iterator[str]:
        for name in real(line, sizes):
            tried.append(name)
            yield name

    monkeypatch.setattr(render, "_names_a_line_may_have", counted)
    bundles = {" ".join(["w"] * n): f"ae{n}" for n in range(1, 301)}
    found = _bundles_by_another_name([line], bundles)
    assert 0 < len(tried) <= render._WORDS_LOOKED_FOR * len(render._OUTPUT_WORD_RE.findall(line))
    assert max(len(render._OUTPUT_WORD_RE.findall(name)) for name in tried) <= render._WORDS_LOOKED_FOR
    # The names too long to look for are said all the same, and no other.
    assert [len(name.split()) for name, _ in found] == list(range(render._WORDS_LOOKED_FOR + 1, 301))


def test_a_request_out_of_time_is_refused_and_not_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    """The time runs out at the first line that is looked at: the loop
    stops at its next look at the clock, the job is a refusal, and no
    part of the output is in it."""
    now = [0.0]
    looked_at: list[str] = []
    real = render._names_a_line_may_have

    def late(line: str, sizes: list[int]) -> Iterator[str]:
        looked_at.append(line)
        if out_of_time:
            now[0] = 11.0
        return real(line, sizes)

    monkeypatch.setattr(render, "_names_a_line_may_have", late)
    monkeypatch.setattr(L, "time", SimpleNamespace(monotonic=lambda: now[0]))
    text = _HEADER + _BOND0 + _BOND_WAN + _ADDRESSES + "/ip route\n" + "".join(
        f"add dst-address=10.{n // 256}.{n % 256}.0/24 gateway=192.0.2.2\n" for n in range(1_000)
    )
    looks: list[int] = []
    for out_of_time in (False, True):
        looked_at.clear()
        with L.limits_scope(replace(L.STANDARD, seconds=10.0)):
            job = run_plan_with_checked_names(
                get_codec("mikrotik_routeros"), get_codec(JUNOS), text,
                port_rename_map={"bond-wan": "bond-wan"},
            )
        looks.append(len(looked_at))
        if not out_of_time:
            assert job.status is MigrationJobStatus.partial and len(_bundle_warnings(job)) == 1
    assert looks[0] > 1_000 and 0 < looks[1] <= 256
    assert job.status is MigrationJobStatus.failed and job.rendered is None
    assert job.error is not None and job.error.startswith(
        "refused: the request passed the 10 seconds it may take while writing the config for "
        "juniper_junos, and was stopped."
    )
    assert job.refusal is not None
    assert (job.refusal.limit, job.refusal.stage) == ("seconds", "render")


def test_a_name_too_long_to_look_for_is_said() -> None:
    """Whether or not a line has it, and in words that do not claim it."""
    longest = " ".join(["w"] * render._WORDS_LOOKED_FOR)
    for name, said in ((longest, 0), (longest + " w", 1)):
        text = _HEADER + _BOND0 + _BOND_WAN.replace("bond-wan", f'"{name}"')
        job = _job(text, {name: name})
        assert len(_bundle_warnings(job)) == said, name
        assert all("may have it as" in warning for warning in _bundle_warnings(job))
        assert job.status is (MigrationJobStatus.partial if said else MigrationJobStatus.completed)


@pytest.mark.parametrize("line", [
    "set interfaces uplink unit 0 family inet address 192.0.2.1/24",
    "set interfaces uplink unit 100 vlan-id 100",
    "set interfaces uplink",
    "set routing-instances RED interface uplink.0",
    "set system services dhcp-local-server group g interface uplink.0",
    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24 vrrp-group 1 track interface uplink",
])
def test_a_line_that_has_the_old_name(line: str) -> None:
    assert _bundles_by_another_name([line], {"uplink": "ae1", "ae0": "ae0"}) == [("uplink", "ae1")]


@pytest.mark.parametrize("line", [
    'set interfaces ge-0/0/1 description "interface uplink"',
    'set interfaces ge-0/0/1 description "uplink"',
    "set vlans uplink vlan-id 10",
    "# review: interface uplink",
    "set interfaces uplink2 unit 0",
    "set interfaces ae0 unit 0 family inet address 192.0.2.1/24",
])
def test_a_line_that_does_not(line: str) -> None:
    assert _bundles_by_another_name([line], {"uplink": "ae1", "ae0": "ae0"}) == []


@pytest.mark.parametrize(("lags", "expected"), [
    # A count that met a number a name had taken, or took later.
    (("bond0", "uplink"), ["ae0", "ae1"]),
    (("uplink", "bond0"), ["ae1", "ae0"]),
    (("uplink", "bond1", "wan", "bond0"), ["ae2", "ae1", "ae3", "ae0"]),
    (("Port-Channel1", "bond1", "bond0"), ["ae1", "ae2", "ae0"]),
    # A LAG that has its Junos name keeps it, wherever it stands.
    (("bond0", "ae0"), ["ae1", "ae0"]),
    (("uplink", "bond1", "ae1", "ae0"), ["ae2", "ae3", "ae1", "ae0"]),
    # As they were numbered before.
    (("uplink", "wan"), ["ae0", "ae1"]),
    (("uplink", "bond5", "wan"), ["ae0", "ae5", "ae1"]),
    (("Port-Channel1", "bond1"), ["ae1", "ae0"]),
    (("ae3", "ae7"), ["ae3", "ae7"]),
], ids="-".join)
def test_each_lag_has_a_number_of_its_own(lags: tuple[str, ...], expected: list[str]) -> None:
    assert _numbers(_tree(*lags)) == expected


def test_a_number_an_interface_of_the_tree_has_is_not_given() -> None:
    """``ae0`` with a unit only is a device of the tree all the same."""
    assert _numbers(_tree("uplink", "wan", others=("ae0.100", "ae1"))) == ["ae2", "ae3"]
    assert _numbers(_tree("bond1", others=("ae1",))) == ["ae0"]


def test_a_bundle_only_a_member_names_has_a_number_of_its_own() -> None:
    tree = _tree("uplink")
    tree.interfaces.append(CanonicalInterface(name="xe-0/0/9", lag_member_of="bond0"))
    assert _bundle_of(_rendered(tree)) == {"xe-0/0/0": "ae1", "xe-0/0/9": "ae0"}


def test_the_device_count_holds_every_number_given() -> None:
    """Junos makes ``ae0`` to ``ae<count - 1>``: a bundle past the
    count does not come up.  The count left out the numbers that no
    name states."""
    for lags in (("bond0", "uplink", "wan"), ("uplink",), ("uplink", "bond5")):
        tree = _tree(*lags)
        highest = max(int(name[2:]) for name in _numbers(tree))
        assert _device_count(_rendered(tree)) == highest + 1


def test_two_records_of_one_name_are_one_bundle() -> None:
    """A map that sends two LAGs to one name makes such a tree (the
    job lists the name).  The number is the name's, not a second one."""
    tree = _tree("ae1", "ae1")
    assert _numbers(tree) == ["ae1", "ae1"]
