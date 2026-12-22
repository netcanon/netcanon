"""A layer-2 routing instance written as a VRF is said.

An EVPN MAC-VRF (EOS ``router bgp`` / ``vlan``, Junos ``instance-type
mac-vrf``) or a Junos virtual switch is a routing instance of the tree
that is not a routing table of its own.  A target that writes it as a
VRF writes one the source does not have, and where it gives that VRF
the instance's RD and route-targets, a VRF that imports routes no VRF
of the source did.  Up to 0.8.2 IOS-XE CLI, IOS XR, NX-OS, OS10 and
VyOS did so and said nothing, and EOS for a virtual switch (``instance-type`` declared lossy covers
the kind lost, not a VRF made).  Each now writes a comment line before
the VRF (``.._helpers.written_as_a_vrf_said``), which a warning of the
job restates.

The guard reads the output and the job, and asks the renderer nothing:
every committed input whose tree holds such an instance, and a tree of
the kinds and shapes no input has (a MAC-VRF with no RD or
route-target, a virtual switch), onto every public codec.  Each output
is read back with the target's parser.  A source instance read back as
an instance that is a routing table was written as a VRF: the output
has a comment line that names it, a warning of the job says it, and the
job is ``partial``.  The targets that do so are compared for equality
with a table typed here.
"""
from __future__ import annotations

import functools
from typing import Any
from unittest import mock

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalRoutingInstance
from netcanon.migration.codecs._helpers import L3_INSTANCE_TYPES
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan, run_plan_with_checked_names
from tests.unit.migration.test_a_review_line_holds_the_job import _captures, _Gives

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()

#: The targets that write a layer-2 instance as a VRF.
WRITES_IT_AS_A_VRF = frozenset({
    "arista_eos",
    "aruba_aoscx",
    "cisco_iosxe_cli",
    "cisco_iosxr",
    "cisco_nxos",
    "dell_os10",
    "vyos",
})


def _shapes() -> CanonicalIntent:
    """A MAC-VRF with an RD and route-targets, one with neither, and a
    virtual switch: kinds and shapes no committed input has all of."""
    return CanonicalIntent(
        hostname="leaf1",
        routing_instances=[
            CanonicalRoutingInstance(name="TENANT", route_distinguisher="65001:1"),
            CanonicalRoutingInstance(
                name="VLAN10", instance_type="mac-vrf",
                route_distinguisher="65001:10",
                rt_imports=["65001:10"], rt_exports=["65001:10"],
            ),
            CanonicalRoutingInstance(name="VLAN20", instance_type="mac-vrf"),
            CanonicalRoutingInstance(name="SWITCH1", instance_type="virtual-switch"),
        ],
    )


def _layer_two(tree: CanonicalIntent) -> dict[str, str]:
    """``{name: kind}`` of each instance of *tree* that is not a routing
    table of its own."""
    return {
        ri.name: ri.instance_type
        for ri in tree.routing_instances
        if ri.name and ri.instance_type not in L3_INSTANCE_TYPES
    }


def _written_as_a_vrf(job: Any, target: str, layer_two: dict[str, str]) -> list[str]:
    """The names of *layer_two* that the rendered output of *job* holds
    as a routing table, read back with *target*'s parser."""
    back = get_codec(target).parse(job.rendered or "")
    return sorted(
        ri.name for ri in back.routing_instances
        if ri.name in layer_two and ri.instance_type in L3_INSTANCE_TYPES
    )


def _problems(job: Any, names: list[str], layer_two: dict[str, str]) -> list[str]:
    """What is not said of each of *names* in *job*: a line of the
    output that says ``review`` and names it, a warning that names it,
    and the job ``partial``."""
    problems: list[str] = []
    lines = (job.rendered or "").splitlines()
    for name in names:
        words = f"{name} is of type {layer_two[name]}, not a VRF"
        if not any("review" in line and words in line for line in lines):
            problems.append(f"{name}: no comment line says it")
        if not any(words in warning for warning in job.warnings):
            problems.append(f"{name}: no warning says it")
    if names and job.status != MigrationJobStatus.partial:
        problems.append(f"the job says {job.status.value}")
    return problems


@functools.cache
def _inputs() -> list[tuple[str, str, str]]:
    """``(label, codec, text)`` of every committed input whose tree holds
    a layer-2 routing instance."""
    found: list[tuple[str, str, str]] = []
    for codec, path in _captures():
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = get_codec(codec).parse(text)
        except Exception:  # an input another guard refuses
            continue
        if _layer_two(tree):
            found.append((path.name, codec, text))
    return found


@functools.cache
def _sweep() -> dict[tuple[str, str], tuple[Any, list[str], dict[str, str]]]:
    """``{(source, target): (job, names, layer_two)}`` over every source
    onto every public codec."""
    jobs: dict[tuple[str, str], tuple[Any, list[str], dict[str, str]]] = {}
    for label, codec, text in _inputs():
        layer_two = _layer_two(get_codec(codec).parse(text))
        for target in PUBLIC:
            job = run_plan_with_checked_names(
                get_codec(codec), get_codec(target), text, port_rename_map={},
            )
            jobs[(label, target)] = (
                job, _written_as_a_vrf(job, target, layer_two), layer_two,
            )
    tree = _shapes()
    layer_two = _layer_two(tree)
    for target in PUBLIC:
        job = run_plan(_Gives(get_codec("arista_eos"), tree), get_codec(target), "x\n")
        jobs[("typed shapes", target)] = (
            job, _written_as_a_vrf(job, target, layer_two), layer_two,
        )
    return jobs


def test_the_committed_inputs_hold_such_instances() -> None:
    """The sweep reads inputs of both platforms: the guard is not empty."""
    codecs = {codec for _, codec, _ in _inputs()}
    assert {"arista_eos", "juniper_junos"} <= codecs


def test_the_targets_that_write_it_as_a_vrf_are_the_table() -> None:
    measured = {target for (_, target), (_, names, _) in _sweep().items() if names}
    assert measured == WRITES_IT_AS_A_VRF


def test_each_instance_written_as_a_vrf_is_said() -> None:
    problems = [
        f"{label} -> {target}: {problem}"
        for (label, target), (job, names, layer_two) in _sweep().items()
        for problem in _problems(job, names, layer_two)
    ]
    assert not problems, "\n".join(problems)


def test_every_shape_is_written_as_a_vrf_somewhere() -> None:
    """Each typed instance reaches the check on some target."""
    reached: set[str] = set()
    for (label, _), (_, names, _) in _sweep().items():
        if label == "typed shapes":
            reached.update(names)
    assert reached == set(_layer_two(_shapes()))


class TestTheCheckFails:
    """The check is handed outputs with the defect it is for."""

    def test_without_the_lines(self) -> None:
        tree = _shapes()
        layer_two = _layer_two(tree)
        silent: set[str] = set()
        for target in sorted(WRITES_IT_AS_A_VRF):
            with mock.patch(
                f"netcanon.migration.codecs.{target}.render.written_as_a_vrf_said",
                lambda ri, where, *, with_targets: "",
            ):
                job = run_plan(
                    _Gives(get_codec("arista_eos"), tree), get_codec(target), "x\n",
                )
            names = _written_as_a_vrf(job, target, layer_two)
            if names and _problems(job, names, layer_two):
                silent.add(target)
        assert silent == WRITES_IT_AS_A_VRF

    def test_a_warning_with_no_line(self) -> None:
        words = "VLAN10 is of type mac-vrf, not a VRF"
        job = mock.Mock(
            rendered="ip vrf VLAN10\n",
            warnings=[f"Review: ip vrf VLAN10 -- the source's routing instance {words}."],
            status=MigrationJobStatus.partial,
        )
        assert _problems(job, ["VLAN10"], {"VLAN10": "mac-vrf"}) == [
            "VLAN10: no comment line says it",
        ]

    def test_a_line_in_a_job_that_says_completed(self) -> None:
        words = "VLAN10 is of type mac-vrf, not a VRF"
        job = mock.Mock(
            rendered=f"! review: the source's routing instance {words}\nip vrf VLAN10\n",
            warnings=[f"Review: ip vrf VLAN10 -- {words}."],
            status=MigrationJobStatus.completed,
        )
        assert _problems(job, ["VLAN10"], {"VLAN10": "mac-vrf"}) == [
            "the job says completed",
        ]
