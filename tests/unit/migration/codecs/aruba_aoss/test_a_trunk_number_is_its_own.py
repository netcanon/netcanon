"""No LAG of an AOS-S output is put in another LAG's trunk unsaid.

A LAG's AOS-S name is ``trk<N>``.  The renderer took N from the digits
a LAG's name ends in and gave each name with none ``trk1``, whatever
the other LAGs were called: a LAG ``UPLINK`` beside a LAG ``LAG1`` was
one trunk of the ports of both, in a job that said ``completed``.  And
an IOS-XE ``Port-channel200`` was ``trk200``, a number no AOS-S switch
HPE documents has, with nothing said.

Now each LAG has a number of its own from 1 to 144 (but for two whose
names are one name on AOS-S, which the job lists), and where the
output has a LAG by another name than its trunk's a comment line and a
warning of the job say so, with the entry of the port map that moves
the lines.

The output is read as TEXT, by this module's own reader: the parser
adds the ports of a second ``trunk`` line of one name to the first, so
two LAGs on one trunk read back as one, with nothing to show for it.
"""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from netcanon.migration import limits as L
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLAG,
    CanonicalVlan,
)
from netcanon.migration.codecs.aruba_aoss import render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures

pytestmark = pytest.mark.unit

AOSS = "aruba_aoss"


def _ios(*numbers: int) -> str:
    """An IOS-XE config: a trunk of VLAN 10 on ``Port-channel<n>`` for
    each number, of two ports, in that order."""
    lines = ["hostname sw1", "vlan 10", " name users"]
    for at, number in enumerate(numbers):
        for port in (2 * at + 1, 2 * at + 2):
            lines += [f"interface GigabitEthernet1/0/{port}", f" channel-group {number} mode active"]
        lines += [
            f"interface Port-channel{number}", f" description to core {number}",
            " switchport mode trunk", " switchport trunk allowed vlan 10",
        ]
    return "\n".join(lines) + "\n"


def _job(text: str, entries: dict[str, str | None], source: str = "cisco_iosxe_cli") -> MigrationJob:
    """As a plan request runs it: a port map, empty or not, never none."""
    job = run_plan_with_checked_names(
        get_codec(source), get_codec(AOSS), text, port_rename_map=entries,
    )
    assert isinstance(job.rendered, str), job.error
    return job


def _ports(words: str) -> set[str]:
    """The names of a port list: ``1/1-1/3,Trk1``."""
    found: set[str] = set()
    for part in words.split(","):
        ends = re.fullmatch(r"([A-Za-z0-9/]*?)(\d+)-\1(\d+)", part)
        if ends is None:
            found.add(part)
        else:
            found.update(f"{ends[1]}{n}" for n in range(int(ends[2]), int(ends[3]) + 1))
    return found


def _trunks(rendered: str) -> dict[str, set[str]]:
    """Each trunk of the output, and its ports.  A trunk two lines
    make, or a port two trunks have, fails here."""
    found: dict[str, set[str]] = {}
    for line in rendered.splitlines():
        words = line.split()
        if words[:1] == ["trunk"]:
            assert words[2] not in found, f"two lines make {words[2]}"
            ports = _ports(words[1])
            assert not any(ports & others for others in found.values()), line
            found[words[2]] = ports
    return found


def _tagged(rendered: str, vlan: int) -> set[str]:
    stanza = rendered.split(f"\nvlan {vlan}\n")[1].split("\n   exit")[0]
    [line] = [line for line in stanza.splitlines() if line.startswith("   tagged ")]
    return _ports(line.removeprefix("   tagged "))


def _stanzas(rendered: str) -> dict[str, str]:
    """Each ``interface`` line's name, and the text its ``name`` line
    gives it."""
    found: dict[str, str] = {}
    at = ""
    for line in rendered.splitlines():
        if line.startswith("interface "):
            at = line.removeprefix("interface ")
        elif line.startswith("   name ") and at:
            found[at] = line.removeprefix("   name ").strip('"')
        elif not line.startswith(" "):
            at = ""
    return found


def _lag_warnings(job: MigrationJob) -> list[str]:
    said = [w.removeprefix("Review: ").removesuffix(".") for w in job.warnings if "the LAG " in w]
    assert job.rendered is not None
    lines = [
        line.removeprefix("; review: ") for line in job.rendered.splitlines()
        if line.startswith("; review: the LAG ")
    ]
    assert [s for s in said if s in lines] == lines, "a comment line is not a warning"
    return lines


def _offered(said: str) -> str:
    found = re.search(r"in the source to (Trk\d+) moves them$", said)
    assert found, said
    return found[1]


def _tree(*lags: str, others: tuple[str, ...] = (), source: str = "") -> CanonicalIntent:
    """A tree of *lags*, each with a port of its own, ``<n + 1>`` in
    their order, and the interfaces *others*."""
    return CanonicalIntent(
        source_vendor=source,
        lags=[CanonicalLAG(name=name, members=[str(n)]) for n, name in enumerate(lags, 1)],
        interfaces=[
            *(CanonicalInterface(name=str(n), lag_member_of=name) for n, name in enumerate(lags, 1)),
            *(CanonicalInterface(name=name, description="in use") for name in others),
        ],
    )


def _numbers(tree: CanonicalIntent) -> list[str]:
    """The trunk of each LAG's port, in the order of the LAGs."""
    rendered = get_codec(AOSS).render(tree)
    assert isinstance(rendered, str)
    of_port = {port: trunk for trunk, ports in _trunks(rendered).items() for port in ports}
    return [of_port[lag.members[0]] for lag in tree.lags if lag.members]


@pytest.mark.parametrize(("lags", "expected"), [
    # A name with no digits was ``trk1``, whoever had it.
    (("LAG1", "UPLINK"), ["trk1", "trk2"]),
    (("UPLINK", "LAG1"), ["trk2", "trk1"]),
    (("UPLINK", "WAN"), ["trk1", "trk2"]),
    (("UPLINK", "bond2", "WAN", "LAG1"), ["trk3", "trk2", "trk4", "trk1"]),
    # Two names that end in one number were one trunk too.
    (("Port-channel1", "bond1"), ["trk1", "trk2"]),
    # A LAG that has its AOS-S name keeps it, wherever it stands and in
    # any letter case.
    (("bond1", "Trk1"), ["trk2", "trk1"]),
    (("UPLINK", "bond1", "TRK1", "trk2"), ["trk3", "trk4", "trk1", "trk2"]),
    # From 61 to 144 a number is one of some models and not of others.
    (("trk61", "Trk144"), ["trk61", "trk144"]),
    # There is no ``trk0`` and no ``trk145``.
    (("bond0", "Trk0"), ["trk1", "trk2"]),
    (("Trk200", "Trk201"), ["trk1", "trk2"]),
    (("Trk201", "Trk200"), ["trk1", "trk2"]),
    (("Trk200", "Trk1", "Port-channel145"), ["trk2", "trk1", "trk3"]),
    (("Trk" + "9" * 4_000, "bond" + "9" * 4_000), ["trk1", "trk2"]),
    # As they were numbered before.
    (("Port-channel10", "bond3"), ["trk10", "trk3"]),
], ids=lambda value: "-".join(name[:14] for name in value))
def test_each_lag_has_a_trunk_of_its_own(lags: tuple[str, ...], expected: list[str]) -> None:
    assert _numbers(_tree(*lags)) == expected


def test_a_number_a_name_of_the_tree_has_is_not_given() -> None:
    """On an interface, in a VLAN's list, or of a LAG with no ports."""
    tree = _tree("UPLINK", "bond4", others=("Trk1",))
    tree.vlans.append(CanonicalVlan(id=10, tagged_ports=["trk2"]))
    tree.lags.append(CanonicalLAG(name="Trk4", members=[]))
    assert _numbers(tree) == ["trk3", "trk5"]


_HEADER = "# 2026-12-24 00:00:00 by RouterOS 7.16\n/interface bonding\n"
_BOND1 = "add mode=802.3ad name=bond1 slaves=ether1,ether2 comment=one\n"
_UPLINK = "add mode=802.3ad name=uplink slaves=ether3,ether4 comment=two\n"
_USERS = (
    "/interface vlan\nadd interface=uplink name=users vlan-id=10\n"
    "/ip address\nadd address=192.0.2.1/24 interface=users\n"
)


@pytest.mark.parametrize("bonds", [_BOND1 + _UPLINK, _UPLINK + _BOND1], ids=["digits-first", "digits-last"])
class TestAKeptName:
    """``uplink`` beside ``bond1``: both were ``trk1``."""

    @staticmethod
    def _run(text: str, entries: dict[str, str | None]) -> MigrationJob:
        return _job(text, entries, source="mikrotik_routeros")

    def test_its_ports_are_in_a_trunk_of_their_own(self, bonds: str) -> None:
        job = self._run(_HEADER + bonds, {"uplink": "uplink"})
        assert _trunks(job.rendered) == {"trk1": {"1", "2"}, "trk2": {"3", "4"}}
        assert _stanzas(job.rendered) == {"Trk1": "one", "uplink": "two"}
        assert job.status is MigrationJobStatus.partial
        assert _lag_warnings(job) == [
            "the LAG uplink is written as trk2, and other lines of this output have it as "
            "uplink, which is no trunk on AOS-S: an entry in the port map from the name the "
            "LAG has in the source to Trk2 moves them"
        ]

    def test_the_entry_offered_completes_the_job(self, bonds: str) -> None:
        [said] = _lag_warnings(self._run(_HEADER + bonds, {"uplink": "uplink"}))
        job = self._run(_HEADER + bonds, {"uplink": _offered(said)})
        assert _trunks(job.rendered) == {"trk1": {"1", "2"}, "trk2": {"3", "4"}}
        assert _stanzas(job.rendered) == {"Trk1": "one", "Trk2": "two"}
        assert job.warnings == []
        assert job.status is MigrationJobStatus.completed, job.error

    def test_the_entry_offered_moves_the_vlan_lists(self, bonds: str) -> None:
        """The output is then what the config comes out as where its
        bond is called ``bond2``, and so is what the job says: what
        else holds the job is no part of this."""
        text = _HEADER + bonds + _USERS
        kept = self._run(text, {"uplink": "uplink"})
        assert _tagged(kept.rendered, 10) == {"uplink"}
        [said] = _lag_warnings(kept)
        job = self._run(text, {"uplink": _offered(said), "users": "Vlan10"})
        named = self._run(text.replace("uplink", "bond2"), {"users": "Vlan10"})
        assert _tagged(job.rendered, 10) == {"Trk2"}
        assert "uplink" not in job.rendered
        assert job.rendered == named.rendered
        assert (job.status, job.warnings) == (named.status, named.warnings)
        assert _lag_warnings(job) == []

    def test_with_no_entry_it_is_said_as_well(self, bonds: str) -> None:
        job = self._run(_HEADER + bonds, {})
        assert _trunks(job.rendered) == {"trk1": {"1", "2"}, "trk2": {"3", "4"}}
        assert len(_lag_warnings(job)) == 1

    def test_out_with_a_null_entry(self, bonds: str) -> None:
        job = self._run(_HEADER + bonds, {"uplink": None})
        assert _trunks(job.rendered) == {"trk1": {"1", "2"}}
        assert _lag_warnings(job) == []


@pytest.mark.parametrize("names", [("trk1", "Trk1"), ("Trk1", "trk1")], ids="-".join)
class TestTwoNamesAOSSReadsAsOne:
    """RouterOS bonds ``trk1`` and ``Trk1``: two LAGs there, one name on
    AOS-S.  Each has the name of a trunk already, so neither is given
    a number, and the job lists the two."""

    @staticmethod
    def _run(names: tuple[str, str], entries: dict[str, str | None]) -> MigrationJob:
        first, second = names
        text = _HEADER + (
            f"add mode=802.3ad name={first} slaves=ether1,ether2\n"
            f"add mode=802.3ad name={second} slaves=ether3,ether4\n"
        )
        return _job(text, entries, source="mikrotik_routeros")

    @pytest.mark.parametrize("kept", [False, True], ids=["no-entry", "kept-by-entries"])
    def test_the_job_lists_them_and_is_partial(self, names: tuple[str, str], kept: bool) -> None:
        job = self._run(names, {name: name for name in names} if kept else {})
        assert job.status is MigrationJobStatus.partial
        [sources] = job.fused_ports.values()
        assert sorted(sources) == ["Trk1", "trk1"]

    def test_an_entry_settles_it(self, names: tuple[str, str]) -> None:
        job = self._run(names, {names[0]: "Trk1", names[1]: "Trk2"})
        assert _trunks(job.rendered) == {"trk1": {"1", "2"}, "trk2": {"3", "4"}}
        assert not job.fused_ports
        assert job.status is MigrationJobStatus.completed, job.error


def test_a_kept_name_no_line_has_is_not_said() -> None:
    """Its ports and its number are all the output has of the LAG."""
    text = _HEADER + (_BOND1 + _UPLINK).replace(" comment=one", "").replace(" comment=two", "")
    job = _job(text, {"uplink": "uplink"}, source="mikrotik_routeros")
    assert {trunk: len(ports) for trunk, ports in _trunks(job.rendered).items()} == {"trk1": 2, "trk2": 2}
    assert "uplink" not in job.rendered and _lag_warnings(job) == []


class TestANumberAOSSDoesNotHave:
    """The port translator makes ``Trk200`` of ``Port-channel200``."""

    def test_it_is_said_and_the_ports_are_in_a_trunk(self) -> None:
        job = _job(_ios(200), {})
        assert _trunks(job.rendered) == {"trk1": {"1/1", "1/2"}}
        assert _tagged(job.rendered, 10) == {"Trk200"}
        assert job.status is MigrationJobStatus.partial
        assert _lag_warnings(job) == [
            "the LAG Trk200 is written as trk1, since AOS-S numbers a trunk from 1 to 144: "
            "where other lines of this output have it as Trk200, an entry in the port map "
            "from the name the LAG has in the source to Trk1 moves them"
        ]

    def test_the_entry_offered_moves_every_line(self) -> None:
        [said] = _lag_warnings(_job(_ios(1, 200), {}))
        new = _offered(said)
        job = _job(_ios(1, 200), {"Port-channel200": new})
        assert _trunks(job.rendered) == {"trk1": {"1/1", "1/2"}, new.lower(): {"1/3", "1/4"}}
        assert _tagged(job.rendered, 10) == {"Trk1", new}
        assert _stanzas(job.rendered) == {"Trk1": "to core 1", new: "to core 200"}
        assert "200" not in job.rendered.replace("to core 200", "")
        assert _lag_warnings(job) == []
        assert job.status is MigrationJobStatus.completed, job.error

    @pytest.mark.parametrize("numbers", [(200, 201), (201, 200)], ids=str)
    def test_two_of_them_are_two_trunks_and_two_lines(self, numbers: tuple[int, int]) -> None:
        job = _job(_ios(*numbers), {})
        ports_of = {number: {f"1/{2 * n + 1}", f"1/{2 * n + 2}"} for n, number in enumerate(numbers)}
        said = _lag_warnings(job)
        entries: dict[str, str | None] = {}
        for line in said:
            number = int(re.findall(r"^the LAG Trk(\d+) is written as trk\d+, since ", line)[0])
            entries[f"Port-channel{number}"] = _offered(line)
            assert _trunks(job.rendered)[_offered(line).lower()] == ports_of[number]
        assert sorted(entries) == ["Port-channel200", "Port-channel201"]
        assert sorted(filter(None, entries.values())) == ["Trk1", "Trk2"]
        # One entry alone, and then both: each is still right.
        first = _job(_ios(*numbers), dict([next(iter(entries.items()))]))
        assert _lag_warnings(first) == said[1:]
        trunks = _trunks(job.rendered)
        job = _job(_ios(*numbers), entries)
        assert _trunks(job.rendered) == trunks
        assert _tagged(job.rendered, 10) == {"Trk1", "Trk2"}
        assert job.status is MigrationJobStatus.completed, job.error

    @pytest.mark.parametrize("number", [1, 60, 61, 100, 144])
    def test_a_number_some_model_has_is_written_and_not_said(self, number: int) -> None:
        job = _job(_ios(number), {})
        assert _trunks(job.rendered) == {f"trk{number}": {"1/1", "1/2"}}
        assert _tagged(job.rendered, 10) == {f"Trk{number}"}
        assert _lag_warnings(job) == []
        assert job.status is MigrationJobStatus.completed, job.error


def test_the_numbers_run_out() -> None:
    """145 LAGs: 144 trunks, and the one left out is named, with its
    ports, which are in no trunk."""
    names = [f"bond-{n}-x" for n in range(145)]
    text = _HEADER + "".join(
        f"add mode=802.3ad name={name} slaves=ether{2 * n + 1},ether{2 * n + 2}\n"
        for n, name in enumerate(names)
    )
    job = _job(text, {name: name for name in names}, source="mikrotik_routeros")
    trunks = _trunks(job.rendered)
    assert set(trunks) == {f"trk{n}" for n in range(1, 145)}
    assert [len(ports) for ports in trunks.values()] == [2] * 144
    [said] = _lag_warnings(job)
    left_out = re.fullmatch(
        r"the LAG bond-144-x is not written, and its ports \((\S+)\) are in no trunk: AOS-S "
        r"has 144 trunks at most, and every number is in use", said,
    )
    assert left_out, said
    assert _ports(left_out[1]) == {"289", "290"}
    assert not _ports(left_out[1]) & set().union(*trunks.values())
    assert job.status is MigrationJobStatus.partial


_FROM_AOSS = [
    pytest.param(path, id=path.name) for codec, path in _captures() if codec == AOSS
]


@pytest.mark.parametrize("path", _FROM_AOSS)
def test_aoss_to_aoss_names_each_trunk_as_the_source_does(path: Path) -> None:
    """Read from the source's text, by its ``trunk`` lines."""
    text = path.read_text(encoding="utf-8", errors="replace")
    stated = {
        words[2].lower() for line in text.splitlines()
        if (words := line.split())[:1] == ["trunk"] and len(words) > 2
    }
    job = _job(text, {}, source=AOSS)
    assert set(_trunks(job.rendered)) == stated
    assert _lag_warnings(job) == []


def test_some_of_them_have_a_trunk() -> None:
    assert sum(
        "\ntrunk " in param.values[0].read_text(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        for param in _FROM_AOSS
    ) >= 2


def test_a_number_an_aoss_config_has_is_kept_onto_aoss() -> None:
    """The switch that wrote it has the trunk."""
    assert _numbers(_tree("trk200", "trk1", source=AOSS)) == ["trk200", "trk1"]


def test_a_request_out_of_time_is_refused_and_not_finished(monkeypatch: pytest.MonkeyPatch) -> None:
    """The time runs out as the first LAG is numbered: the loop stops
    at its next look at the clock, and the job is a refusal."""
    now = [0.0]
    read: list[str] = []
    real = render._number_of_a_trunk

    def late(digits: str) -> int | None:
        read.append(digits)
        if out_of_time:
            now[0] = 11.0
        return real(digits)

    out_of_time = False
    monkeypatch.setattr(render, "_number_of_a_trunk", late)
    monkeypatch.setattr(L, "time", SimpleNamespace(monotonic=lambda: now[0]))
    text = _HEADER + "".join(
        f"add mode=802.3ad name=bond{n} slaves=ether{n}\n" for n in range(1, 1_001)
    )
    looks: list[int] = []
    for end in (False, True):
        out_of_time = end
        read.clear()
        with L.limits_scope(replace(L.STANDARD, seconds=10.0)):
            job = run_plan_with_checked_names(
                get_codec("mikrotik_routeros"), get_codec(AOSS), text, port_rename_map={},
            )
        looks.append(len(read))
    assert looks[0] > 1_000 and 0 < looks[1] <= 1_000 + 256
    assert job.status is MigrationJobStatus.failed and job.rendered is None
    assert job.refusal is not None
    assert (job.refusal.limit, job.refusal.stage) == ("seconds", "render")
