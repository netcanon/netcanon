"""A port of a routing instance that is no VRF gets no VRF line.

A Junos config lists the ports of an EVPN MAC-VRF, or of a virtual
switch, under the instance.  They are switched ports.  Up to 0.9.0 the
seven targets that state a port's VRF on the port wrote a VRF line for
each of them, beside its access VLAN; on EOS the VRF was one the output
did not have, and the job could say ``completed``.

Each output is read two ways: the text of the port's stanza, by a reader
of this module, and the target's own parser.  The port is written in no
VRF, one line of the output names it, a warning restates that line and
the job is ``partial``.  A port with an address keeps the instance: in no
VRF its address would be in the global table.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalIPv6Address,
    CanonicalRoutingInstance,
)
from netcanon.migration.codecs._layer_two_ports import ports_in_no_vrf
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: By target: the names of ``ge-0/0/5`` and ``ge-0/0/6`` there, and the
#: line that puts a port in VRF ``R``.
_WRITES = {
    "arista_eos": ("Ethernet5", "Ethernet6", "vrf R"),
    "aruba_aoscx": ("1/1/5", "1/1/6", "vrf attach R"),
    "cisco_iosxe_cli": ("GigabitEthernet0/0/5", "GigabitEthernet0/0/6", "vrf forwarding R"),
    "cisco_iosxr": ("GigabitEthernet0/0/0/5", "GigabitEthernet0/0/0/6", "vrf R"),
    "cisco_nxos": ("Ethernet0/0/5", "Ethernet0/0/6", "vrf member R"),
    "dell_os10": ("ethernet1/1/5", "ethernet1/1/6", "ip vrf forwarding R"),
    "vyos": ("eth5", "eth6", 'vrf "R"'),
}

_LAYER_TWO = ("mac-vrf", "virtual-switch", "vpls")

_SWITCHED = (
    "set interfaces ge-0/0/{n} unit 0 family ethernet-switching interface-mode access\n"
    "set interfaces ge-0/0/{n} unit 0 family ethernet-switching vlan members V20\n"
)
_ROUTED = "set interfaces ge-0/0/{n} unit 0 family inet address 192.0.2.{n}/24\n"
_BARE = "set interfaces ge-0/0/{n} unit 0 description bare\n"


def _config(kind: str, **ports: str) -> str:
    """A switch with instance R of *kind* and *ports* (``p5=<lines>``)."""
    lines = "set system host-name s1\nset vlans V20 vlan-id 20\n"
    for name, stated in ports.items():
        lines += stated.format(n=name[1:])
    if kind:
        lines += f"set routing-instances R instance-type {kind}\n"
        lines += "".join(f"set routing-instances R interface ge-0/0/{name[1:]}.0\n" for name in ports)
    return lines


def _job(text: str, target: str) -> Any:
    return run_plan_with_checked_names(
        get_codec("juniper_junos"), get_codec(target), text, port_rename_map={},
    )


def _stanza(rendered: str, name: str) -> list[str]:
    """The lines under *name*'s header, up to the next line that stands as
    far left as it."""
    lines = rendered.splitlines()
    (place,) = [
        i for i, line in enumerate(lines)
        if line.strip() in (f"interface {name}", f"ethernet {name} {{")
    ]
    left = len(lines[place]) - len(lines[place].lstrip())
    held = []
    for line in lines[place + 1:]:
        if len(line) - len(line.lstrip()) <= left:
            break
        held.append(line.strip())
    return held


def _vrf_read_back(job: Any, target: str, name: str) -> str:
    (port,) = [i for i in get_codec(target).parse(job.rendered).interfaces if i.name == name]
    return port.vrf


def _lines(job: Any) -> list[str]:
    """The lines of the output that say a port is in no VRF."""
    return [line for line in job.rendered.splitlines() if "a line that puts a port in a VRF" in line]


def _said(job: Any) -> list[str]:
    return [w for w in job.warnings if "a line that puts a port in a VRF" in w]


@pytest.mark.parametrize("kind", _LAYER_TWO)
@pytest.mark.parametrize("target", sorted(_WRITES))
def test_a_switched_port_is_in_no_vrf(target: str, kind: str) -> None:
    name, _, vrf_line = _WRITES[target]
    job = _job(_config(kind, p5=_SWITCHED), target)
    assert vrf_line not in _stanza(job.rendered, name)
    assert _vrf_read_back(job, target, name) == ""
    (line,) = _lines(job)
    assert "review:" in line and f"instance R -- review: {name} is in it on the source" in line
    assert f"it is of type {kind}, not a VRF" in line and "wrong for it" in line
    (warning,) = _said(job)
    assert warning.startswith(f"Review: routing instance R -- {name} is in it on the source")
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", sorted(_WRITES))
def test_the_two_ports_of_one_instance_come_out_differently(target: str) -> None:
    """The one that is switched is in no VRF.  The one with an address
    stays in the instance, and the output has the VRF it is in."""
    switched, routed, vrf_line = _WRITES[target]
    job = _job(_config("mac-vrf", p5=_SWITCHED, p6=_ROUTED), target)
    assert vrf_line not in _stanza(job.rendered, switched)
    assert vrf_line in _stanza(job.rendered, routed)
    assert (_vrf_read_back(job, target, switched), _vrf_read_back(job, target, routed)) == ("", "R")
    (line,) = _lines(job)
    assert switched in line and routed not in line
    back = get_codec(target).parse(job.rendered)
    assert "R" in {ri.name for ri in back.routing_instances}, "a VRF the output does not have"
    assert any("R is of type mac-vrf, not a VRF" in w for w in job.warnings)
    assert job.status.value == "partial"


def test_eos_declares_the_mac_vrf_only_for_a_port_with_an_address() -> None:
    assert "vrf instance R" not in _job(_config("mac-vrf", p5=_SWITCHED), "arista_eos").rendered
    text = _config("mac-vrf", p5=_ROUTED) + (
        "set routing-instances R route-distinguisher 65000:1\n"
        "set routing-instances R vrf-target target:65000:1\n"
    )
    lines = _job(text, "arista_eos").rendered.splitlines()
    said = lines[lines.index("vrf instance R") - 1]
    assert said.startswith("! review: ") and "R is of type mac-vrf, not a VRF" in said
    # The VRF has neither in this output, and the line does not say it has.
    assert "65000:1" not in "\n".join(lines) and "route-targets" not in said


@pytest.mark.parametrize("kind", ["vrf", "virtual-router"])
@pytest.mark.parametrize("target", sorted(_WRITES))
def test_a_port_of_a_vrf_keeps_it(target: str, kind: str) -> None:
    """With an address and without one."""
    first, second, vrf_line = _WRITES[target]
    job = _job(_config(kind, p5=_BARE, p6=_ROUTED), target)
    for name in (first, second):
        assert vrf_line in _stanza(job.rendered, name)
    assert not _lines(job) and not _said(job)


def test_the_same_port_in_no_instance_is_completed() -> None:
    """What makes the job ``partial`` is the instance, and up to 0.9.0 the
    line on EOS was in a job that said ``completed``."""
    assert _job(_config("", p5=_SWITCHED), "arista_eos").status.value == "completed"


@pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - set(_WRITES)))
def test_no_other_target_has_the_line(target: str) -> None:
    job = _job(_config("mac-vrf", p5=_SWITCHED), target)
    assert not _lines(job) and not _said(job)
    if target == "juniper_junos":
        assert "set routing-instances R interface ge-0/0/5.0" in job.rendered


def test_many_ports_are_one_line() -> None:
    ports = {f"p{n}": _SWITCHED for n in range(1, 41)}
    (line,) = _lines(_job(_config("mac-vrf", **ports), "arista_eos"))
    assert "Ethernet1," in line and " more are in it" in line and "wrong for them" in line
    assert "Ethernet40" not in line


def _tree(*kinds: str, **stated: Any) -> CanonicalIntent:
    return CanonicalIntent(
        interfaces=[CanonicalInterface(name="et1", vrf="R", **stated)],
        routing_instances=[CanonicalRoutingInstance(name="R", instance_type=kind) for kind in kinds],
    )


@pytest.mark.parametrize(("kinds", "stated", "stays"), [
    (("mac-vrf",), {}, False),
    # A name that a VRF has too is a VRF's.
    (("mac-vrf", "vrf"), {}, True),
    (("virtual-router", "vpls"), {}, True),
    # Nothing declares it, or its type is not stated.
    ((), {}, True),
    (("",), {}, True),
    # An address, or a client that is given one.
    (("mac-vrf",), {"ipv6_addresses": [CanonicalIPv6Address(ip="2001:db8::1", prefix_length=64)]}, True),
    (("mac-vrf",), {"dhcp_client": True}, True),
    (("mac-vrf",), {"dhcp_client_v6": "slaac"}, True),
])
def test_which_ports_are_taken_out(kinds: tuple[str, ...], stated: dict[str, Any], stays: bool) -> None:
    tree = _tree(*kinds, **stated)
    out, said = ports_in_no_vrf(tree, ["first"])
    assert [i.vrf for i in out.interfaces] == ["R" if stays else ""]
    assert said[0] == "first" and len(said) == (1 if stays else 2)
    assert tree.interfaces[0].vrf == "R", "the tree that was handed in is not changed"


def test_an_address_in_another_record_of_the_port_counts() -> None:
    tree = _tree("mac-vrf")
    tree.interfaces.append(CanonicalInterface(name="ET1", dhcp_client=True))
    out, said = ports_in_no_vrf(tree)
    assert out is tree and said == []


def test_a_port_in_two_records_is_named_once() -> None:
    tree = _tree("mac-vrf")
    tree.interfaces.append(CanonicalInterface(name="et1", vrf="R"))
    tree.interfaces[0]._no_switchport = True
    out, (line,) = ports_in_no_vrf(tree)
    assert line.count("et1") == 1 and "et1 is in it" in line
    assert [i.vrf for i in out.interfaces] == ["", ""]
    assert out.interfaces[0]._no_switchport, "what the parser noted stays on the port"
