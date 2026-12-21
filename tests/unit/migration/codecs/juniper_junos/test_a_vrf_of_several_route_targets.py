"""A VRF of several route targets, onto a statement that has one.

Every other platform states a VRF's route targets a line each and adds
them up.  Junos's ``vrf-target`` has one community for both directions,
or one for ``import`` and one for ``export`` (``vrf-target { community;
auto; import community; export community; }``, Juniper's CLI reference);
several are stated in ``vrf-import`` and ``vrf-export`` policies.  A line
was written for every target, so the device kept the last, in jobs that
said ``completed`` -- and the codec's own parser took every line back,
so the two trees agreed and nothing that compares trees saw a loss.

So the output is read as TEXT here: at most one ``vrf-target`` line of
each kind an instance, and every target of the source that is on none of
them in a comment line of a job that is held.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalRoutingInstance
from netcanon.migration.codecs._helpers import NAMES_SHOWN
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

TARGET = "juniper_junos"

_TARGET_LINE = re.compile(r'set routing-instances ("[^"]*"|\S+) vrf-target (?:(import|export) )?(\S+)')


def _written(text: str) -> dict[tuple[str, str], list[str]]:
    """(instance, kind of ``vrf-target`` line) -> what the lines give."""
    lines: dict[tuple[str, str], list[str]] = {}
    for line in text.splitlines():
        if m := _TARGET_LINE.fullmatch(line.rstrip()):
            kind = m.group(2) or ("auto" if m.group(3) == "auto" else "both")
            lines.setdefault((m.group(1).strip('"'), kind), []).append(m.group(3).removeprefix("target:"))
    return lines


def _others(text: str, name: str) -> list[str]:
    return [
        line for line in text.splitlines()
        if line.startswith(f"# review: routing instance {name} also ")
    ]


def _render(imports: list[str], exports: list[str]) -> str:
    return get_codec(TARGET).render(CanonicalIntent(
        source_vendor="cisco_nxos",
        routing_instances=[CanonicalRoutingInstance(
            name="BLUE", route_distinguisher="65000:1", rt_imports=imports, rt_exports=exports,
        )],
    ))


A, B, C, D = "65000:101", "65000:102", "65000:103", "65000:104"


@pytest.mark.parametrize(("imports", "exports", "written", "named"), [
    # One target a direction: as before, and nothing to say.
    ([A], [A], {"both": A}, None),
    ([A], [B], {"import": A, "export": B}, None),
    ([A], [], {"import": A}, None),
    ([], [B], {"export": B}, None),
    # Several: the one the VRF both imports and exports.
    ([A, B], [A, B], {"both": A}, f"imports {B} and exports {B}"),
    ([B, A, C], [A, D], {"both": A}, f"imports {B}, {C} and exports {D}"),
    ([A, B], [B], {"both": B}, f"imports {A}"),
    # None shared: the first of each.
    ([A, B], [C, D], {"import": A, "export": C}, f"imports {B} and exports {D}"),
    ([A], [C, D], {"import": A, "export": C}, f"exports {D}"),
    # A target the source derives is a statement of its own.
    (["auto", A], ["auto", A], {"auto": "auto", "both": A}, None),
    (["auto", A, B], ["auto", A, B], {"auto": "auto", "both": A}, f"imports {B} and exports {B}"),
])
def test_one_target_a_direction_and_the_others_said(imports, exports, written, named) -> None:
    text = _render(imports, exports)
    assert _written(text) == {("BLUE", kind): [rt] for kind, rt in written.items()}
    said = _others(text, "BLUE")
    if named is None:
        assert said == []
    else:
        assert len(said) == 1
        assert said[0].startswith(f"# review: routing instance BLUE also {named}: a Junos vrf-target ")


def test_a_long_list_is_one_short_line() -> None:
    many = [f"65000:{n}" for n in range(1, 1001)]
    [said] = _others(_render(many, many[:1]), "BLUE")
    assert f" and {len(many) - 1 - NAMES_SHOWN} more" in said
    assert len(said) < 500


_SOURCES = {
    "cisco_nxos": """hostname leaf
vrf context BLUE
  rd 65000:1
  address-family ipv4 unicast
    route-target import 65000:101
    route-target import 65000:102
    route-target export 65000:101
""",
    "cisco_iosxe_cli": """hostname leaf
!
vrf definition BLUE
 rd 65000:1
 !
 address-family ipv4
  route-target import 65000:101
  route-target import 65000:102
  route-target export 65000:101
 exit-address-family
!
""",
}


@pytest.mark.parametrize("source", _SOURCES)
def test_the_job_is_held_for_a_target_not_written(source: str) -> None:
    def job_of(text: str):
        return run_plan_with_checked_names(
            get_codec(source), get_codec(TARGET), text, port_rename_map={},
        )

    several = job_of(_SOURCES[source])
    assert _written(several.rendered) == {("BLUE", "both"): [A]}
    assert len(_others(several.rendered, "BLUE")) == 1
    assert several.status == MigrationJobStatus.partial

    one = job_of("\n".join(line for line in _SOURCES[source].splitlines() if B not in line) + "\n")
    assert _written(one.rendered) == {("BLUE", "both"): [A]}
    assert one.status == MigrationJobStatus.completed


def test_no_input_has_two_lines_of_a_kind() -> None:
    """Over every committed input onto Junos."""
    several = 0
    for source, rel, path in CAPTURES:
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(TARGET),
            path.read_text(encoding="utf-8", errors="replace"), port_rename_map={},
        )
        text = job.rendered or ""
        twice = {where: rts for where, rts in _written(text).items() if len(rts) > 1}
        assert not twice, f"{rel}: {twice}"
        if any("also imports " in line or "also exports " in line for line in text.splitlines()):
            several += 1
            assert job.status == MigrationJobStatus.partial, rel
    assert several == 5, "a committed input with several route targets came or went"
