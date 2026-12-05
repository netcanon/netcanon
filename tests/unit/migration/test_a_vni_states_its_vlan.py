"""A VNI is written with a VLAN only where the source states one.

VyOS binds a VNI to a bridge and states no VLAN for it.  The VyOS parser
gives each VNI the id ``((vni - 1) % 4094) + 1``, since the tree's field
is required, and up to 0.8.1 the EOS, NX-OS, AOS-CX and IOS-XE CLI
renderers wrote that id as the VNI's VLAN -- ``vxlan vlan 1822 vni
10010``, a VLAN the operator never wrote -- in jobs that said
``completed`` with no warning; Junos wrote nothing for the VNI, in a job
that said ``completed`` as well.  Now each of the four writes a review
line beside the mapping that names the VNI and the id, and Junos, which
binds a VNI to a VLAN of its own output, leaves out under a review line
a VNI that no VLAN of the output holds -- from VyOS, and from any source
that binds a VNI to a VLAN it does not declare.  Each line is a warning
of the job, and the job is ``partial``.

The record says which (``vlan_derived``), not the source vendor: a VyOS
single VXLAN device's map states its VLANs
(``codecs/vyos/test_a_single_vxlan_device_is_read.py``).

Read here: the output as TEXT, by a reader of this module's own, for the
mapping each grammar writes and the review line beside it, typed by hand
for each target; each check is handed the output with the line taken out
and has to fail.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalVlan,
    CanonicalVxlan,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: A VyOS overlay: one VNI on a bridge, no VLAN anywhere.
_VYOS = (
    "set system host-name 'r1'\n"
    "set interfaces dummy dum0 address '198.51.100.1/32'\n"
    "set interfaces vxlan vxlan10 vni '10010'\n"
    "set interfaces vxlan vxlan10 source-address '198.51.100.1'\n"
    "set interfaces bridge br10 member interface vxlan10\n"
)

#: The id the VyOS parser derives for VNI 10010.
_DERIVED = 1822

#: Per target, the line that writes VNI 10010 with the derived VLAN, as
#: the target's grammar spells it.
_WRITES_THE_ID = {
    "arista_eos": "vxlan vlan 1822 vni 10010",
    "aruba_aoscx": "vlan 1822",
    "cisco_iosxe_cli": "vlan configuration 1822",
    "cisco_nxos": "vn-segment 10010",
}

#: The comment marker of each target's grammar.
_COMMENT = {
    "arista_eos": "!",
    "aruba_aoscx": "!",
    "cisco_iosxe_cli": "!",
    "cisco_nxos": "!",
    "juniper_junos": "#",
}

_SAYS = (
    "VNI 10010: the source states no VLAN for it (VyOS binds a VNI to a "
    "bridge); it is written with VLAN 1822, an id derived from the VNI, "
    "which the source does not have"
)


def _lines(out: str) -> list[str]:
    return [line.strip() for line in out.splitlines()]


def _comments(out: str, target: str) -> list[str]:
    marker = _COMMENT[target]
    return [line for line in _lines(out) if line.startswith(marker)]


def check_a_derived_vlan_is_said(out: str, target: str) -> None:
    """The mapping is written, and a comment line names the VNI and the id."""
    assert _WRITES_THE_ID[target] in _lines(out)
    assert f"{_COMMENT[target]} review: {_SAYS}" in _comments(out, target)


def check_junos_leaves_it_out(out: str, why: str) -> None:
    """No Junos line binds the VNI, and a comment line says why."""
    assert not [
        line for line in _lines(out)
        if not line.startswith("#") and "vxlan vni" in line
    ]
    assert f"# review: {why}" in _comments(out, "juniper_junos")


def _run(source: str, target: str, text: str):
    return run_plan_with_checked_names(
        get_codec(source), get_codec(target), text, port_rename_map={},
    )


def test_the_parser_derives_the_id():
    """The premise: the VyOS tree holds an id its text does not state."""
    tree = get_codec("vyos").parse(_VYOS)
    assert [(v.vni, v.vlan_id) for v in tree.vxlan_vnis] == [(10010, _DERIVED)]
    assert tree.vxlan_vnis[0].vlan_derived
    assert str(_DERIVED) not in _VYOS


@pytest.mark.parametrize("target", sorted(_WRITES_THE_ID))
def test_a_target_that_writes_the_id_says_so(target):
    job = _run("vyos", target, _VYOS)
    check_a_derived_vlan_is_said(job.rendered or "", target)
    assert f"Review: {_SAYS}." in job.warnings
    assert job.status.value == "partial"


@pytest.mark.parametrize("target", sorted(_WRITES_THE_ID))
def test_the_check_fails_without_the_line(target):
    """Handed the output as it was written up to 0.8.1, the check fails."""
    out = _run("vyos", target, _VYOS).rendered or ""
    old = "\n".join(
        line for line in out.splitlines() if "review: VNI 10010" not in line
    )
    assert old != out
    with pytest.raises(AssertionError):
        check_a_derived_vlan_is_said(old, target)


_JUNOS_VYOS = (
    "VNI 10010 is not written: the source states no VLAN for it (VyOS "
    "binds a VNI to a bridge), and Junos binds a VNI to a VLAN"
)


def test_junos_leaves_a_vyos_vni_out_and_says_so():
    job = _run("vyos", "juniper_junos", _VYOS)
    check_junos_leaves_it_out(job.rendered or "", _JUNOS_VYOS)
    assert f"Review: {_JUNOS_VYOS}." in job.warnings
    assert job.status.value == "partial"


#: An EOS overlay with one VNI on a declared VLAN and one on a VLAN the
#: config does not declare.
_EOS = (
    "hostname a\n"
    "vlan 10\n"
    "interface Loopback1\n"
    "   ip address 192.0.2.1/32\n"
    "interface Vxlan1\n"
    "   vxlan source-interface Loopback1\n"
    "   vxlan udp-port 4789\n"
    "   vxlan vlan 10 vni 10010\n"
    "   vxlan vlan 30 vni 10030\n"
)

_JUNOS_EOS = (
    "VNI 10030 is not written: it is bound to VLAN 30, which no VLAN of "
    "the output is, and Junos binds a VNI to a VLAN"
)


def test_junos_says_a_vni_on_a_vlan_it_does_not_write():
    job = _run("arista_eos", "juniper_junos", _EOS)
    out = job.rendered or ""
    assert "set vlans VLAN-10 vxlan vni 10010" in _lines(out)
    assert f"# review: {_JUNOS_EOS}" in _comments(out, "juniper_junos")
    assert f"Review: {_JUNOS_EOS}." in job.warnings
    assert job.status.value == "partial"


def test_junos_binds_no_vyos_vni_to_a_vlan_that_shares_its_id():
    """A VyOS VLAN whose id is the one derived for a VNI is another
    VLAN: the VNI is not bound to it."""
    tree = CanonicalIntent(
        source_vendor="vyos",
        vlans=[CanonicalVlan(id=_DERIVED, name="v1822")],
        vxlan_vnis=[
            CanonicalVxlan(vlan_id=_DERIVED, vni=10010, vlan_derived=True),
        ],
    )
    out = get_codec("juniper_junos").render(tree)
    check_junos_leaves_it_out(out, _JUNOS_VYOS)
    assert any(line.endswith(f"vlan-id {_DERIVED}") for line in _lines(out))


def test_the_junos_check_fails_without_the_line():
    out = _run("vyos", "juniper_junos", _VYOS).rendered or ""
    old = "\n".join(
        line for line in out.splitlines() if "VNI 10010 is not written" not in line
    )
    assert old != out
    with pytest.raises(AssertionError):
        check_junos_leaves_it_out(old, _JUNOS_VYOS)


@pytest.mark.parametrize(
    "target", sorted(set(_WRITES_THE_ID) | {"juniper_junos"}),
)
def test_a_vlan_the_source_states_is_not_said(target):
    """A VNI on a VLAN the source declares gets no such line."""
    text = _EOS.replace("   vxlan vlan 30 vni 10030\n", "")
    out = _run("arista_eos", target, text).rendered or ""
    assert not [line for line in _comments(out, target) if "VNI 10010" in line]


@pytest.mark.parametrize("target", sorted(_WRITES_THE_ID))
@pytest.mark.parametrize("derived", [True, False])
def test_the_record_decides_not_the_vendor(target, derived):
    """A derived VLAN is said whatever the source vendor, and a stated one
    is not, from VyOS too."""
    tree = CanonicalIntent(
        source_vendor="arista_eos" if derived else "vyos",
        vxlan_vnis=[
            CanonicalVxlan(vlan_id=_DERIVED, vni=10010, vlan_derived=derived),
        ],
    )
    out = get_codec(target).render(tree)
    said = f"{_COMMENT[target]} review: {_SAYS}" in _comments(out, target)
    assert said is derived

