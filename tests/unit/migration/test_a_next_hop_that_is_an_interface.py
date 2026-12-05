"""A next hop that is an interface is a route out of that interface on
another vendor.

Junos writes a next hop that is an interface as a logical unit
(``next-hop ge-0/0/1.0``), and its parser keeps it in ``gateway``.  Onto
another vendor the translator rewrote a gateway only where it was
exactly an interface's name, so a unit next hop was written into the
output as the source has it: ``ip route 10.9.0.0/16 ge-0/0/1.0`` on EOS
beside a ``ge-0/0/1`` that had become ``Ethernet1`` -- a route out of an
interface the output does not have -- in a job that said ``completed``
on IOS-XE, IOS XR, NX-OS and VyOS.  Now, across codecs, such a route is
a route out of the interface (``interface_next_hop`` in
``netcanon/migration/canonical/port_names.py``), under its new name.

What is checked here, onto every public codec:

* the OUTPUT, read back with the target's parser: each route goes out of
  the interface that holds the address its source interface held, and
  the source's names are nowhere in the output's text;
* the targets that write no route out of an interface say so where the
  route would be, and the job is not ``completed`` -- pinned by hand;
* between two Junos configs the next hop is written as it was;
* a unit the config gives no interface of its own is left as written
  and said in a warning (a known limitation);
* RouterOS, whose parser reads a gateway that names interfaces as each
  route's interface: a route through two of them, and one resolved in
  the main table, follow their ports the same way.

Each check is handed the defect it is for, at the end.
"""

from __future__ import annotations

import functools

import pytest

from netcanon.migration.canonical import port_names
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

PUBLIC = list_public_codecs()

#: Unit 0 of a port, which is the port's own record in the tree, and a
#: unit with a record of its own.
JUNOS = (
    "set system host-name r1\n"
    "set interfaces ge-0/0/1 unit 0 family inet address 192.0.2.1/24\n"
    "set interfaces ge-0/0/2 vlan-tagging\n"
    "set interfaces ge-0/0/2 unit 54 vlan-id 54\n"
    "set interfaces ge-0/0/2 unit 54 family inet address 198.51.100.1/24\n"
    "set routing-options static route 10.9.0.0/16 next-hop ge-0/0/1.0\n"
    "set routing-options static route 10.8.0.0/16 next-hop ge-0/0/2.54\n"
)

#: A route through two interfaces, and one resolved in the main table.
ROUTEROS = (
    "/ip address\n"
    "add address=192.0.2.1/24 interface=ether2\n"
    "add address=198.51.100.1/24 interface=ether3\n"
    "/ip route\n"
    "add dst-address=10.9.0.0/16 gateway=ether2,ether3\n"
    "add dst-address=10.8.0.0/16 gateway=ether3@main\n"
)

#: Each source: its text, the names it gives its interfaces (none of
#: which may be in another vendor's output), and each route's
#: destination with the addresses of the interfaces it goes out of.
SOURCES: dict[str, tuple[str, tuple[str, ...], dict[str, set[str]]]] = {
    "juniper_junos": (
        JUNOS, ("ge-0/0/",),
        {"10.9.0.0/16": {"192.0.2.1"}, "10.8.0.0/16": {"198.51.100.1"}},
    ),
    "mikrotik_routeros": (
        ROUTEROS, ("ether2", "ether3"),
        {"10.9.0.0/16": {"192.0.2.1", "198.51.100.1"}, "10.8.0.0/16": {"198.51.100.1"}},
    ),
}

#: The targets whose output holds no static route at all.  Typed by
#: hand; each declares its routes unsupported.
WRITE_NO_ROUTE = frozenset({"cisco_iosxe", "opnsense"})

#: The routes a target writes no line for, by source, because the
#: target cannot write a route out of that interface.  Typed by hand.
#: AOS-S names an address, a VLAN or a null route as a next hop: a
#: route out of a port is left out, and a ``review`` line naming the
#: destination is in its place.
SAID_IN_A_LINE: dict[tuple[str, str], frozenset[str]] = {
    ("juniper_junos", "aruba_aoss"): frozenset({"10.9.0.0/16"}),
    ("mikrotik_routeros", "aruba_aoss"): frozenset({"10.9.0.0/16", "10.8.0.0/16"}),
}

#: As :data:`SAID_IN_A_LINE`, where no line says it and the job's
#: report does: the Junos renderer writes ``next-hop <gateway>`` only,
#: and its matrix declares a route out of an interface unsupported.
SAID_BY_THE_REPORT: dict[tuple[str, str], frozenset[str]] = {
    ("mikrotik_routeros", "juniper_junos"): frozenset({"10.9.0.0/16", "10.8.0.0/16"}),
}
_THE_PATH = "/routing/static-route/interface"

CASES = [
    (source, target)
    for source in sorted(SOURCES)
    for target in PUBLIC
    if target != source and target not in WRITE_NO_ROUTE
]


def _job(source: str, target: str, text: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


@functools.cache
def _run(source: str, target: str) -> MigrationJob:
    return _job(source, target, SOURCES[source][0])


def _problems(source: str, target: str, job: MigrationJob) -> list[str]:
    """What is wrong with *job*'s output for the routes of *source*:
    read back with the target's parser by address, and as text."""
    _text, names, through = SOURCES[source]
    out = job.rendered or ""
    problems = [f"{name!r} is in the output" for name in names if name in out]
    back = get_codec(target).parse(out)
    owner = {
        address.ip: iface.name
        for iface in back.interfaces
        for address in iface.ipv4_addresses
    }
    in_a_line = SAID_IN_A_LINE.get((source, target), frozenset())
    by_the_report = SAID_BY_THE_REPORT.get((source, target), frozenset())
    skipped = in_a_line | by_the_report
    found: dict[str, set[str]] = {}
    for route in back.static_routes:
        if route.destination not in through:
            continue
        if route.gateway:
            problems.append(f"{route.destination} has the gateway {route.gateway!r}")
        found.setdefault(route.destination, set()).add(route.interface)
    for destination, addresses in through.items():
        if destination in skipped:
            continue
        want = {owner.get(address, f"<no interface holds {address}>") for address in addresses}
        if found.get(destination) != want:
            problems.append(f"{destination} goes out of {found.get(destination)}, not {want}")
    reported = {path.path for path in job.validation.unsupported_paths} if job.validation else set()
    for destination in sorted(skipped):
        if destination in found:
            problems.append(f"{destination} is written, and was pinned as not")
        elif destination in in_a_line:
            if not any("review" in line and destination in line for line in out.splitlines()):
                problems.append(f"{destination} is not written, and no line says so")
        elif _THE_PATH not in reported:
            problems.append(f"{destination} is not written, and the report does not say so")
    if skipped and job.status == MigrationJobStatus.completed:
        problems.append("a route was not written in a job that says completed")
    return problems


class TestARouteOutOfTheInterface:
    @pytest.mark.parametrize(("source", "target"), CASES)
    def test_on_every_target(self, source: str, target: str) -> None:
        assert _problems(source, target, _run(source, target)) == []

    @pytest.mark.parametrize("target", sorted(WRITE_NO_ROUTE))
    def test_the_targets_that_write_no_route(self, target: str) -> None:
        for source in SOURCES:
            assert get_codec(target).parse(_run(source, target).rendered or "").static_routes == []

    def test_between_two_junos_configs_it_is_written_as_it_was(self) -> None:
        out = _run("juniper_junos", "juniper_junos").rendered or ""
        assert "set routing-options static route 10.9.0.0/16 next-hop ge-0/0/1.0" in out
        assert "set routing-options static route 10.8.0.0/16 next-hop ge-0/0/2.54" in out


class TestAUnitWithNoInterfaceOfItsOwn:
    """``ge-0/0/1.7`` beside a ``ge-0/0/1`` with no unit 7: no name on
    another vendor is known for it.  It is written as the source has
    it, and a warning says so -- with devices declared the plan lists
    the route as well (``stale_next_hops``), and the job is
    ``partial``; without, it can be ``completed`` (a known
    limitation)."""

    TEXT = JUNOS + "set routing-options static route 10.7.0.0/16 next-hop ge-0/0/1.7\n"

    def test_it_is_left_and_said(self) -> None:
        job = _job("juniper_junos", "arista_eos", self.TEXT)
        assert "ip route 10.7.0.0/16 ge-0/0/1.7" in (job.rendered or "").splitlines()
        assert [w for w in job.warnings if "10.7.0.0/16" in w] == [
            "static route 10.7.0.0/16: next hop 'ge-0/0/1.7', a unit of 'ge-0/0/1', "
            "is not an interface the output has; it is written as the source has it"
        ]

    def test_between_two_junos_configs_nothing_is_said(self) -> None:
        job = _job("juniper_junos", "juniper_junos", self.TEXT)
        assert not [w for w in job.warnings if "10.7.0.0/16" in w]


# ---------------------------------------------------------------------------
# Each check, handed what it is for
# ---------------------------------------------------------------------------


class TestTheChecksSeeTheDefect:
    def test_without_the_rule_the_junos_unit_is_in_the_output(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # What every job across vendors did up to 0.8.1.
        monkeypatch.setattr(port_names, "interface_next_hop", lambda route, names: None)
        job = _job("juniper_junos", "arista_eos", JUNOS)
        problems = _problems("juniper_junos", "arista_eos", job)
        assert "'ge-0/0/' is in the output" in problems
        assert any(p.startswith("10.9.0.0/16 goes out of {'ge-0/0/1.0'}") for p in problems)

    def test_a_route_left_out_unsaid_is_seen(self) -> None:
        job = _run("juniper_junos", "aruba_aoss").model_copy()
        job.rendered = "\n".join(
            line for line in (job.rendered or "").splitlines() if "review" not in line
        )
        problems = _problems("juniper_junos", "aruba_aoss", job)
        assert problems == ["10.9.0.0/16 is not written, and no line says so"]

    def test_a_route_left_out_unreported_is_seen(self) -> None:
        job = _run("mikrotik_routeros", "juniper_junos").model_copy(deep=True)
        job.validation.unsupported_paths = [
            p for p in job.validation.unsupported_paths if p.path != _THE_PATH
        ]
        assert _problems("mikrotik_routeros", "juniper_junos", job) == [
            "10.8.0.0/16 is not written, and the report does not say so",
            "10.9.0.0/16 is not written, and the report does not say so",
        ]

    def test_a_route_out_of_another_interface_is_seen(self) -> None:
        job = _run("juniper_junos", "arista_eos").model_copy()
        line = "ip route 10.9.0.0/16 Ethernet1"
        assert line in (job.rendered or "").splitlines()
        job.rendered = (job.rendered or "").replace(line, "ip route 10.9.0.0/16 Ethernet9")
        assert _problems("juniper_junos", "arista_eos", job) == [
            "10.9.0.0/16 goes out of {'Ethernet9'}, not {'Ethernet1'}"
        ]
