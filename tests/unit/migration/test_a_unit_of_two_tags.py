"""A sub-interface that matches two 802.1Q tags is written with both, or
left out and said -- never under its outer tag alone.

The tree holds a Q-in-Q unit (Cisco ``encapsulation dot1Q <outer>
second-dot1q <inner>``, Junos ``vlan-tags outer <outer> inner <inner>``,
EOS ``encapsulation dot1q vlan <outer> inner <inner>``) as
``dot1q_vlan`` and ``dot1q_inner_vlan``.  Such a unit takes only the
frames that carry both tags.  Written as a sub-interface of the outer
tag alone, it takes the outer VLAN's single-tagged frames instead, with
the unit's address: frames the source never carried, which a real
sub-interface of that VLAN on the port would claim too.  And where a
target names a unit by its tag (VyOS), the units of one outer tag were
one ``vif`` written as often as there were units -- six times, on a
committed IOS-XE input -- which VyOS's loader refuses.

Up to 0.8.1 VyOS wrote each such unit as ``vif <outer>``, and AOS-CX,
NX-OS, FortiOS and OPNsense wrote one under its outer tag.  Each of
those jobs was ``partial``, because the validation report lists the
inner tag as a field the target drops, but "dropped" did not say that
the unit was written for another VLAN's frames.  AOS-S left such a
unit out and said it in a comment line, and the other five then did
the same (VyOS by its own line, the four by
``codecs._helpers.two_tags_left_out``).  OPNsense and FortiOS now
write both tags, a VLAN device or interface on the one of its outer
tag, and their parsers read that back (``tests/unit/migration/codecs/
opnsense/test_a_vlan_on_a_vlan_is_two_tags.py``, ``.../fortigate_cli/
test_a_vlan_on_a_vlan_is_two_tags.py``).

Read here, from the OUTPUT read back with each target's own parser and
found by the unit's address: what every public codec does with one
Q-in-Q unit, from each source grammar that states one, compared for
equality with a table typed here; every committed input onto each
target that leaves it out with the shared line or VyOS's; and each
check with the old renderer put back, which has to fail.
"""

from __future__ import annotations

import functools

import pytest

from netcanon.migration.codecs.aruba_aoscx import render as aoscx_render
from netcanon.migration.codecs.cisco_nxos import render as nxos_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.migration.codecs.vyos import render as vyos_render
from netcanon.models.migration import MigrationJob, MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.codecs.vyos.test_a_comment_stands_before_a_node import (
    _comments_the_grammar_refuses,
)
from tests.unit.migration.test_vlan_members_reach_the_output import CAPTURES

pytestmark = pytest.mark.unit

PUBLIC = list_public_codecs()

#: The unit of two tags is at 192.0.2.1, a unit of one tag at
#: 198.51.100.1, in each source's own grammar, written out here.
_SOURCES = {
    "arista_eos": (
        "hostname r1\n"
        "interface Ethernet2\n"
        "   no switchport\n"
        "!\n"
        "interface Ethernet2.215\n"
        "   encapsulation dot1q vlan 2234 inner 15\n"
        "   ip address 192.0.2.1/24\n"
        "!\n"
        "interface Ethernet2.30\n"
        "   encapsulation dot1q vlan 30\n"
        "   ip address 198.51.100.1/24\n"
        "!\n"
        "end\n"
    ),
    "cisco_iosxr": (
        "hostname r1\n"
        "interface GigabitEthernet0/0/0/2\n"
        "!\n"
        "interface GigabitEthernet0/0/0/2.215\n"
        " encapsulation dot1q 2234 second-dot1q 15\n"
        " ipv4 address 192.0.2.1 255.255.255.0\n"
        "!\n"
        "interface GigabitEthernet0/0/0/2.30\n"
        " encapsulation dot1q 30\n"
        " ipv4 address 198.51.100.1 255.255.255.0\n"
        "!\n"
        "end\n"
    ),
    "cisco_iosxe_cli": (
        "hostname r1\n"
        "interface GigabitEthernet0/0/2\n"
        " no shutdown\n"
        "!\n"
        "interface GigabitEthernet0/0/2.215\n"
        " encapsulation dot1Q 2234 second-dot1q 15\n"
        " ip address 192.0.2.1 255.255.255.0\n"
        "!\n"
        "interface GigabitEthernet0/0/2.30\n"
        " encapsulation dot1Q 30\n"
        " ip address 198.51.100.1 255.255.255.0\n"
        "!\n"
        "end\n"
    ),
    "juniper_junos": (
        "set system host-name r1\n"
        "set interfaces ge-0/0/2 flexible-vlan-tagging\n"
        "set interfaces ge-0/0/2 unit 215 vlan-tags outer 2234\n"
        "set interfaces ge-0/0/2 unit 215 vlan-tags inner 15\n"
        "set interfaces ge-0/0/2 unit 215 family inet address 192.0.2.1/24\n"
        "set interfaces ge-0/0/2 unit 30 vlan-id 30\n"
        "set interfaces ge-0/0/2 unit 30 family inet address 198.51.100.1/24\n"
    ),
}

_TWO_TAGS = "192.0.2.1"
_ONE_TAG = "198.51.100.1"

#: What each public codec, as a target, writes for the unit of two
#: tags, typed here from the outputs read back.
_KEEPS_BOTH = {
    "arista_eos", "cisco_iosxe_cli", "cisco_iosxr", "fortigate_cli",
    "juniper_junos", "mikrotik_routeros", "opnsense",
}
#: The targets that leave it out with the shared line, which up to
#: 0.8.1 wrote it under its outer tag alone; and VyOS, and AOS-S.
_SHARED_LINE = {"aruba_aoscx", "cisco_nxos"}
#: The IOS-XE NETCONF renderer leaves it out with the same words; up to
#: 0.8.1 it wrote every unit under its own name, with no tag.
_LEAVES_IT_OUT = {"aruba_aoss", "cisco_iosxe", "vyos", *_SHARED_LINE}
#: Its parser reads no tag back on any unit, of one tag or two, so the
#: output says nothing here either way.
_NO_TAG_READ_BACK = {"dell_os10"}


@functools.cache
def _job(source: str, target: str, text: str) -> MigrationJob:
    return run_plan_with_checked_names(get_codec(source), get_codec(target), text, {})


def _at(target: str, rendered: str, address: str) -> list[tuple[int | None, int | None]]:
    """The tags of each interface of the output that holds *address*."""
    back = get_codec(target).parse(rendered)
    return [
        (iface.dot1q_vlan, iface.dot1q_inner_vlan)
        for iface in back.interfaces
        if any(a.ip == address for a in iface.ipv4_addresses)
    ]


def _what_it_does(source: str, target: str) -> str:
    """What *target* wrote for the unit of two tags from *source*."""
    job = _job(source, target, _SOURCES[source])
    rendered = job.rendered or ""
    two = _at(target, rendered, _TWO_TAGS)
    if not two:
        return "left out"
    if two == [(2234, 15)]:
        return "both"
    if two == [(2234, None)]:
        return "outer alone"
    if two == [(None, None)] and _at(target, rendered, _ONE_TAG) == [(None, None)]:
        return "no tag read back"
    return f"other: {two}"


def _table() -> dict[str, str]:
    table = dict.fromkeys(_KEEPS_BOTH, "both")
    table.update(dict.fromkeys(_LEAVES_IT_OUT, "left out"))
    table.update(dict.fromkeys(_NO_TAG_READ_BACK, "no tag read back"))
    return table


def test_the_table_covers_every_public_codec_once() -> None:
    sets = [_KEEPS_BOTH, _LEAVES_IT_OUT, _NO_TAG_READ_BACK]
    assert sum(len(s) for s in sets) == len(set().union(*sets))
    assert set().union(*sets) == set(PUBLIC)


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_the_source_holds_both_tags(source: str) -> None:
    tree = get_codec(source).parse(_SOURCES[source])
    held = [
        (i.dot1q_vlan, i.dot1q_inner_vlan)
        for i in tree.interfaces
        if any(a.ip == _TWO_TAGS for a in i.ipv4_addresses)
    ]
    assert held == [(2234, 15)]


@pytest.mark.parametrize("source", sorted(_SOURCES))
def test_each_target_does_what_the_table_says(source: str) -> None:
    measured = {target: _what_it_does(source, target) for target in PUBLIC}
    assert measured == _table()


@pytest.mark.parametrize("source", sorted(_SOURCES))
@pytest.mark.parametrize("target", sorted(_LEAVES_IT_OUT))
def test_a_job_that_does_not_keep_both_is_not_completed(source: str, target: str) -> None:
    assert _job(source, target, _SOURCES[source]).status != MigrationJobStatus.completed


@pytest.mark.parametrize("source", sorted(_SOURCES))
@pytest.mark.parametrize("target", sorted(_SHARED_LINE | {"vyos"}))
def test_the_unit_of_one_tag_is_still_written(source: str, target: str) -> None:
    """Only the unit of two tags is left out: its neighbour of one tag
    is in the output, with its tag."""
    rendered = _job(source, target, _SOURCES[source]).rendered or ""
    assert _at(target, rendered, _ONE_TAG) == [(30, None)]


#: Each renderer that writes the shared line, by the module it is
#: looked up in, to put the old renderer back.
_RENDERERS = {
    "aruba_aoscx": aoscx_render,
    "cisco_nxos": nxos_render,
}


def _every_committed_input(target: str) -> None:
    """Every unit of two tags a committed input holds is left out of
    *target*'s output, by its address, and said by its inner tag; and
    the check reads some."""
    seen = 0
    for codec, name, path in CAPTURES:
        text = path.read_text(encoding="utf-8", errors="replace")
        two_tags = [
            i for i in get_codec(codec).parse(text).interfaces
            if i.dot1q_vlan is not None and i.dot1q_inner_vlan is not None
        ]
        if not two_tags:
            continue
        job = run_plan_with_checked_names(get_codec(codec), get_codec(target), text, {})
        assert job.status != MigrationJobStatus.completed, name
        back = get_codec(target).parse(job.rendered or "")
        written = {a.ip for i in back.interfaces for a in i.ipv4_addresses}
        for unit in two_tags:
            seen += 1
            assert not {a.ip for a in unit.ipv4_addresses} & written, name
            assert any(f"(inner tag {unit.dot1q_inner_vlan})" in w for w in job.warnings), name
    assert seen > 0


def test_each_renderer_of_the_shared_line_is_named() -> None:
    assert set(_RENDERERS) == _SHARED_LINE


class TestTheSharedLine:
    """AOS-CX and NX-OS leave the unit out with
    ``interface <name> (inner tag <n>) -- review: ...``, said once."""

    @pytest.mark.parametrize("source", sorted(_SOURCES))
    @pytest.mark.parametrize("target", sorted(_SHARED_LINE))
    def test_it_is_said_once_and_written(self, source: str, target: str) -> None:
        job = _job(source, target, _SOURCES[source])
        said = [w for w in job.warnings if "(inner tag 15)" in w]
        assert len(said) == 1, job.warnings
        assert "two 802.1Q tags here (2234, then 15)" in said[0]
        written = [
            line for line in (job.rendered or "").splitlines()
            if "(inner tag 15)" in line and "review:" in line
        ]
        assert len(written) == 1, target

    @pytest.mark.parametrize("target", sorted(_SHARED_LINE))
    def test_every_committed_input(self, target: str) -> None:
        _every_committed_input(target)

    @pytest.mark.parametrize("source", sorted(_SOURCES))
    @pytest.mark.parametrize("target", sorted(_SHARED_LINE))
    def test_the_check_fails_with_the_renderer_of_0_8_1(
        self, source: str, target: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Put back as it was up to 0.8.1, the renderer writes the unit
        under its outer tag alone, which the reading of the table calls
        "outer alone", and says nothing of it."""
        monkeypatch.setattr(_RENDERERS[target], "two_tags_left_out", lambda iface, as_what: "")
        job = run_plan_with_checked_names(
            get_codec(source), get_codec(target), _SOURCES[source], {},
        )
        assert _at(target, job.rendered or "", _TWO_TAGS) == [(2234, None)]
        assert not [w for w in job.warnings if "(inner tag 15)" in w]


class TestOntoVyos:
    @pytest.mark.parametrize("source", sorted(_SOURCES))
    def test_it_is_said(self, source: str) -> None:
        job = _job(source, "vyos", _SOURCES[source])
        said = [w for w in job.warnings if "(inner tag 15)" in w]
        assert len(said) == 1, job.warnings
        assert "two 802.1Q tags here (2234, then 15)" in said[0]

    @pytest.mark.parametrize("source", sorted(_SOURCES))
    def test_no_vif_of_the_outer_tag_and_the_comment_stands_before_a_node(self, source: str) -> None:
        rendered = _job(source, "vyos", _SOURCES[source]).rendered or ""
        assert not [line for line in rendered.splitlines() if line.split()[:2] == ["vif", "2234"]]
        assert _comments_the_grammar_refuses(rendered) == []

    def test_every_committed_input(self) -> None:
        _every_committed_input("vyos")

    @pytest.mark.parametrize("source", sorted(_SOURCES))
    def test_the_check_fails_with_the_renderer_of_0_8_1(
        self, source: str, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Put back as it was up to 0.8.1, the renderer writes the unit
        as a vif of its outer tag, which the reading of the table calls
        "outer alone", and says nothing of it."""
        monkeypatch.setattr(vyos_render, "_left_out_for_two_tags", lambda viface, where: "")
        job = run_plan_with_checked_names(
            get_codec(source), get_codec("vyos"), _SOURCES[source], {},
        )
        assert _at("vyos", job.rendered or "", _TWO_TAGS) == [(2234, None)]
        assert not [w for w in job.warnings if "(inner tag 15)" in w]
