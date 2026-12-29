"""Whenever an EOS output leaves out the route distinguisher or the route
targets of a MAC-VRF, a ``review:`` line names it and the job is ``partial``.

EOS states the three under ``vlan <id>`` of ``router bgp``.  A MAC-VRF that no
VLAN of the config is called after (Junos names one as it likes) has no such
place, and its three are not written.  The matrix declares that loss
(``/routing-instances/instance/mac-vrf-of-no-vlan``), and the cross-mesh audit
takes it for expected on the strength of the declaration alone: it reads trees
and cannot see a comment line.  So the line is held here, for each of the
three alone, together with the declaration.
"""
from __future__ import annotations

from itertools import combinations

import pytest

from netcanon.migration._routing_instances import mac_vrfs_of_no_vlan
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

_PATH = "/routing-instances/instance/mac-vrf-of-no-vlan"

#: What Junos states -> the value EOS would write.
_STATED = {
    "route-distinguisher 65000:71": "65000:71",
    "vrf-target import target:65000:72": "65000:72",
    "vrf-target export target:65000:73": "65000:73",
}
_SETS = [chosen for n in (1, 2, 3) for chosen in combinations(_STATED, n)]


def _job(chosen: tuple[str, ...], vlan: str, kind: str = "mac-vrf", routed: bool = False):
    text = (
        f"set system host-name s1\nset vlans {vlan} vlan-id 20\n"
        f"set routing-instances R instance-type {kind}\n"
    )
    if routed:
        text += (
            "set interfaces ge-0/0/6 unit 0 family inet address 192.0.2.1/24\n"
            "set routing-instances R interface ge-0/0/6.0\n"
        )
    text += "".join(f"set routing-instances R {line}\n" for line in chosen)
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec("arista_eos"), text, port_rename_map={},
    )


def _review_lines(job) -> list[str]:
    return [
        line for line in job.rendered.splitlines()
        if line.lstrip().startswith("! review: routing instance R is a MAC-VRF")
    ]


def _values_outside_comments(job) -> set[str]:
    text = "\n".join(
        line for line in job.rendered.splitlines() if not line.lstrip().startswith("!")
    )
    return {value for value in _STATED.values() if value in text}


@pytest.mark.parametrize("routed", [False, True])
@pytest.mark.parametrize("chosen", _SETS)
def test_what_is_left_out_is_named(chosen: tuple[str, ...], routed: bool) -> None:
    job = _job(chosen, "V20", routed=routed)
    assert _values_outside_comments(job) == set()
    assert len(_review_lines(job)) == 1
    assert "they are not written" in _review_lines(job)[0]
    assert _PATH in [u.path for u in job.validation.unsupported_paths]
    assert job.status.value == "partial"


@pytest.mark.parametrize("vlan", ["R", "r"])
@pytest.mark.parametrize("chosen", _SETS)
def test_the_line_and_the_declaration_are_there_together(chosen: tuple[str, ...], vlan: str) -> None:
    """With a VLAN of the MAC-VRF's name the values are written under it,
    and neither the line nor the declaration is there."""
    job = _job(chosen, vlan)
    written = vlan == "R"
    assert _values_outside_comments(job) == ({_STATED[c] for c in chosen} if written else set())
    assert len(_review_lines(job)) == (0 if written else 1)
    assert (_PATH in [u.path for u in job.validation.unsupported_paths]) is not written


def test_a_mac_vrf_that_states_none_of_the_three_loses_none() -> None:
    job = _job((), "V20")
    assert _review_lines(job) == []
    assert _PATH not in [u.path for u in job.validation.unsupported_paths]


def test_a_vrf_is_not_one() -> None:
    job = _job(tuple(_STATED), "V20", kind="vrf")
    assert _values_outside_comments(job) == set(_STATED.values())
    assert _review_lines(job) == []
    assert _PATH not in [u.path for u in job.validation.unsupported_paths]


def test_the_names_are_those_of_the_mac_vrfs_alone() -> None:
    text = (
        "set vlans V20 vlan-id 20\n"
        "set routing-instances A instance-type mac-vrf\n"
        "set routing-instances A route-distinguisher 65000:1\n"
        "set routing-instances B instance-type vrf\n"
        "set routing-instances B route-distinguisher 65000:2\n"
        "set routing-instances V20 instance-type mac-vrf\n"
        "set routing-instances V20 route-distinguisher 65000:3\n"
        "set routing-instances VLAN30 instance-type mac-vrf\n"
        "set routing-instances VLAN30 route-distinguisher 65000:4\n"
    )
    assert mac_vrfs_of_no_vlan(get_codec("juniper_junos").parse(text)) == ["A"]
