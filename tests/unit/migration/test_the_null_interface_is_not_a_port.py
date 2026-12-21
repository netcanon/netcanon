"""The null interface is not a port.

``interface Null0`` (OS10 ``interface null 0``) is the stanza of the
interface a route that discards goes out of.  The device has it whatever
its config says, and it is no port.  IOS-XE prints it when something is
set under it (``no ip unreachables``), and the parsers of IOS-XE, NX-OS,
EOS, IOS XR and OS10 read it as an interface: a record named ``Null0``,
written onto every other target as an interface of that name
(``ethernet Null0 {`` on VyOS, ``edit "Null0"`` on FortiOS, a port to
look up on RouterOS, ``interface Null0`` on AOS-CX), held as a name the
translator could not read, and -- with devices declared -- listed as a
port the source model does not have, with advice to check the model.
What was set under it was in no record, and lost unsaid.

Now the stanza is taken out before any reader sees it, as an
``interface range`` stanza is (``names_the_null_interface`` in
``netcanon/migration/codecs/_helpers.py``), and where its body states
something its header is a row of ``dropped_tier3_sections``.  A route to
the null interface is a route that discards, as it was.

What is checked here:

* each parser: no record, and the row exactly where the stanza sets
  something;
* every committed input of those five codecs: no record of the null
  interface;
* each source onto every public codec: the output, read back with the
  target's parser, has no null interface and still has the route that
  discards; no line names a null interface but a route's; the job is not
  held for the name;
* with devices declared: the null interface is no port of the source
  model, and the job is ``completed``.

Each check is handed the defect it is for, at the end.
"""

from __future__ import annotations

import functools
from pathlib import Path

import pytest

from netcanon.definitions import LIBRARY_DIR
from netcanon.migration.canonical.intent import is_discard_hop
from netcanon.migration.codecs import _helpers
from netcanon.migration.codecs.base import ParseError
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.device_models import inventory_from_profile
from netcanon.migration.fixture_dirs import DIR_TO_CODEC_NAME
from netcanon.migration.target_profiles import load_profiles_dir
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import (
    run_plan_with_checked_names,
    run_plan_with_models,
)

REAL = Path(__file__).resolve().parents[2] / "fixtures" / "real"
_NOT_CONFIG = {".md", ".json", ".yaml", ".yml", ".py", ".pyc"}
PUBLIC = list_public_codecs()
PROFILES = load_profiles_dir(LIBRARY_DIR / "target_profiles")

#: The route that discards, in each source's text.
DESTINATION = "10.0.0.0/8"

#: Each source: a port with an address, the null interface's stanza with
#: a setting under it as the platform writes one, and a route to the
#: null interface; then the stanza's header as the text writes it.
SOURCES: dict[str, tuple[str, str]] = {
    "cisco_iosxe_cli": (
        "hostname sw\n"
        "interface GigabitEthernet1/0/1\n ip address 192.0.2.1 255.255.255.0\n!\n"
        "interface Null0\n no ip unreachables\n!\n"
        "ip route 10.0.0.0 255.0.0.0 Null0\n",
        "interface Null0",
    ),
    "cisco_nxos": (
        "hostname sw\n"
        "interface Ethernet1/1\n  no switchport\n  ip address 192.0.2.1/24\n\n"
        "interface Null0\n  no ip unreachables\n\n"
        "ip route 10.0.0.0/8 Null0\n",
        "interface Null0",
    ),
    "arista_eos": (
        "hostname sw\n"
        "interface Ethernet1\n   no switchport\n   ip address 192.0.2.1/24\n!\n"
        "interface Null0\n   no ip unreachables\n!\n"
        "ip route 10.0.0.0/8 Null0\n",
        "interface Null0",
    ),
    "cisco_iosxr": (
        "hostname sw\n"
        "interface GigabitEthernet0/0/0/1\n ipv4 address 192.0.2.1 255.255.255.0\n!\n"
        "interface Null0\n ipv4 unreachables disable\n!\n"
        "router static\n address-family ipv4 unicast\n  10.0.0.0/8 Null0\n !\n!\n",
        "interface Null0",
    ),
    "dell_os10": (
        "hostname sw\n"
        "interface ethernet1/1/1\n no switchport\n ip address 192.0.2.1/24\n!\n"
        "interface null 0\n no ip unreachables\n!\n"
        "ip route 10.0.0.0/8 interface null 0\n",
        "interface null 0",
    ),
}

#: The targets whose output holds no static route.  Typed by hand; each
#: declares its routes unsupported.
WRITE_NO_ROUTE = frozenset({"cisco_iosxe", "opnsense"})


def _empty(source: str) -> str:
    """*source*'s text with nothing set under the null interface: the
    one line under its header taken out."""
    text, header = SOURCES[source]
    lines = text.splitlines(keepends=True)
    at = lines.index(header + "\n")
    return "".join(lines[: at + 1] + lines[at + 2:])


def _null_records(names: list[str]) -> list[str]:
    return [name for name in names if is_discard_hop(name)]


# ---------------------------------------------------------------------------
# The parsers
# ---------------------------------------------------------------------------


def _parser_problems(source: str) -> list[str]:
    codec = get_codec(source)
    text, header = SOURCES[source]
    problems: list[str] = []
    said = codec.parse(text)
    if records := _null_records([iface.name for iface in said.interfaces]):
        problems.append(f"a record of {records}")
    if header not in said.dropped_tier3_sections:
        problems.append(f"no row {header!r} for a stanza that sets something")
    empty = codec.parse(_empty(source))
    if records := _null_records([iface.name for iface in empty.interfaces]):
        problems.append(f"a record of {records} for an empty stanza")
    if [row for row in empty.dropped_tier3_sections if is_discard_hop(" ".join(row.split()[1:]))]:
        problems.append("a row for an empty stanza")
    if not [route for route in said.static_routes if route.destination == DESTINATION and route.discards]:
        problems.append("the route that discards is not read")
    return problems


class TestTheParsers:
    @pytest.mark.parametrize("source", sorted(SOURCES))
    def test_no_record_and_a_row_where_it_sets_something(self, source: str) -> None:
        assert _empty(source) != SOURCES[source][0]
        assert _parser_problems(source) == []

    def test_no_committed_input_has_a_record_of_it(self) -> None:
        checked = 0
        for folder, name in sorted(DIR_TO_CODEC_NAME.items()):
            if name not in SOURCES:
                continue
            codec = get_codec(name)
            for path in sorted((REAL / folder).glob("*")):
                if not path.is_file() or path.suffix.lower() in _NOT_CONFIG:
                    continue
                try:
                    tree = codec.parse(path.read_text(encoding="utf-8", errors="replace"))
                except ParseError:
                    continue
                assert _null_records([iface.name for iface in tree.interfaces]) == [], path.name
                checked += 1
        assert checked > 50


# ---------------------------------------------------------------------------
# Every target
# ---------------------------------------------------------------------------


@functools.cache
def _run(source: str, target: str) -> MigrationJob:
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), SOURCES[source][0], port_rename_map={},
    )


def _null_in_a_line(line: str) -> bool:
    folded = line.lower()
    return "null0" in folded or "null 0" in folded


def _target_problems(source: str, target: str, job: MigrationJob) -> list[str]:
    out = job.rendered or ""
    problems = [
        f"the line {line.strip()!r} names a null interface"
        for line in out.splitlines()
        if _null_in_a_line(line) and DESTINATION.split("/")[0] not in line
    ]
    held = [*job.fused_ports, *job.unresolved_ports, *job.untranslated_ports]
    if names := _null_records(held):
        problems.append(f"the job is held for {names}")
    back = get_codec(target).parse(out)
    if records := _null_records([iface.name for iface in back.interfaces]):
        problems.append(f"the output has a record of {records}")
    if target not in WRITE_NO_ROUTE and not [
        route for route in back.static_routes
        if route.destination == DESTINATION and route.discards
    ]:
        problems.append("the route that discards is not in the output")
    return problems


CASES = [(source, target) for source in sorted(SOURCES) for target in PUBLIC]


class TestEveryTarget:
    @pytest.mark.parametrize(("source", "target"), CASES)
    def test_no_null_interface_and_the_route_still_discards(self, source: str, target: str) -> None:
        assert _target_problems(source, target, _run(source, target)) == []


# ---------------------------------------------------------------------------
# With devices declared
# ---------------------------------------------------------------------------

_SOURCE_MODEL = "cisco_iosxe/C9300-48P"
_TARGET_MODELS = {
    "cisco_iosxe_cli": "cisco_iosxe/C9300-48P",
    "arista_eos": "arista_eos/DCS-7050CX3-32S",
    "aruba_aoscx": "aruba_aoscx/6300M-48G-PoE4-SFP56",
}


def _with_devices(target: str) -> MigrationJob:
    return run_plan_with_models(
        get_codec("cisco_iosxe_cli"), get_codec(target), SOURCES["cisco_iosxe_cli"][0],
        inventory_from_profile(PROFILES[_SOURCE_MODEL]),
        inventory_from_profile(PROFILES[_TARGET_MODELS[target]]),
    )


def _device_problems(job: MigrationJob) -> list[str]:
    problems: list[str] = []
    if names := _null_records(job.source_ports):
        problems.append(f"{names} is a port of the source")
    if job.port_mapping_plan is not None and (
        names := _null_records(job.port_mapping_plan.off_inventory)
    ):
        problems.append(f"{names} is off the source model's inventory")
    if job.status != MigrationJobStatus.completed:
        problems.append(f"the job is {job.status.value}")
    return problems


class TestWithDevicesDeclared:
    @pytest.mark.parametrize("target", sorted(_TARGET_MODELS))
    def test_it_is_no_port_of_the_model(self, target: str) -> None:
        assert _device_problems(_with_devices(target)) == []


# ---------------------------------------------------------------------------
# Each check, handed what it is for
# ---------------------------------------------------------------------------


@pytest.fixture
def _read_as_an_interface(monkeypatch: pytest.MonkeyPatch) -> None:
    """What every parser of the five did up to 0.8.2."""
    monkeypatch.setattr(_helpers, "names_the_null_interface", lambda header: False)


@pytest.mark.usefixtures("_read_as_an_interface")
class TestTheChecksSeeTheDefect:
    def test_the_parser_check(self) -> None:
        assert _parser_problems("cisco_iosxe_cli") == [
            "a record of ['Null0']",
            "no row 'interface Null0' for a stanza that sets something",
            "a record of ['Null0'] for an empty stanza",
        ]

    def test_the_target_check(self) -> None:
        job = run_plan_with_checked_names(
            get_codec("cisco_iosxe_cli"), get_codec("vyos"),
            SOURCES["cisco_iosxe_cli"][0], port_rename_map={},
        )
        problems = _target_problems("cisco_iosxe_cli", "vyos", job)
        assert "the job is held for ['Null0']" in problems
        assert "the output has a record of ['Null0']" in problems
        assert any(p.startswith("the line 'ethernet Null0") for p in problems)

    def test_the_device_check(self) -> None:
        assert _device_problems(_with_devices("cisco_iosxe_cli")) == [
            "['Null0'] is a port of the source",
            "['Null0'] is off the source model's inventory",
            "the job is partial",
        ]


def test_a_route_that_discards_is_seen_missing() -> None:
    job = _run("cisco_iosxe_cli", "arista_eos").model_copy()
    job.rendered = "\n".join(
        line for line in (job.rendered or "").splitlines() if DESTINATION not in line
    )
    assert _target_problems("cisco_iosxe_cli", "arista_eos", job) == [
        "the route that discards is not in the output"
    ]
