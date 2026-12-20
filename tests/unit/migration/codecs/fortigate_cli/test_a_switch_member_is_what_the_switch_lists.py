"""A port of a FortiGate hardware switch is a port the config LISTS as
one, never a port whose name looks like one.

FortiOS lists a hardware switch's ports in ``config system
virtual-switch`` -- ``edit <switch>``, then ``config port`` and an
``edit <port>`` for each -- and a port can be added only once nothing
refers to it and its address is set to 0.0.0.0/0.0.0.0 (Fortinet,
FortiOS 6.4.0 Administration Guide, "Hardware switch").  A member is a
switched port with no address of its own; onto another vendor it gets
a positional name, and the translator says beside it that the
membership does not go with it.

Failure mode: the classifier flagged every ``internalN`` and ``lanN``
as a member by its name, so the demo's ``internal1`` and ``internal2``
-- routed ports, each with an address of its own -- drew the advisory
of a member on every target, and the landing page printed it.  The
parser now reads the listing (``CanonicalInterface.hardware_switch_member``)
and the translator reads the tree.

See also ``tests/unit/migration/test_port_names.py``
(``TestHwSwitchMemberAdvisory``), which holds the translator to the
field on trees built by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from netcanon.migration.canonical.intent import CanonicalIntent, CanonicalInterface
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

pytestmark = pytest.mark.unit

#: Words of the advisory a member draws.
MEMBER = "is a hardware-switch (L2 fabric) member"

#: A FortiGate whose ``lan`` hardware switch lists ``lan1`` (its
#: address cleared, as FortiOS requires) and ``lan2`` (no address
#: line), beside a routed ``lan3`` and ``wan1`` the switch does not list.
SWITCHED = """\
config system global
    set hostname "fw1"
end
config system interface
    edit "wan1"
        set vdom "root"
        set ip 198.51.100.2 255.255.255.0
        set type physical
    next
    edit "lan"
        set vdom "root"
        set ip 192.0.2.1 255.255.255.0
        set type hard-switch
    next
    edit "lan1"
        set vdom "root"
        set ip 0.0.0.0 0.0.0.0
        set type physical
    next
    edit "lan2"
        set vdom "root"
        set type physical
    next
    edit "lan3"
        set vdom "root"
        set ip 203.0.113.1 255.255.255.0
        set type physical
    next
end
config system virtual-switch
    edit "lan"
        set physical-switch "sw0"
        config port
            edit "lan1"
            next
            edit "lan2"
            next
        end
    next
end
"""

#: The ports of :data:`SWITCHED` its switch lists, and those it does not.
LISTED = ("lan1", "lan2")
NOT_LISTED = ("lan3", "wan1")

#: Two ports named as members are on small FortiGates, each routed with
#: an address of its own, and no switch that lists them -- the shape of
#: the ``fortigate__mikrotik`` demo.
ROUTED = """\
config system interface
    edit "internal1"
        set vdom "root"
        set ip 192.0.2.1 255.255.255.0
        set type physical
    next
    edit "internal2"
        set vdom "root"
        set ip 198.51.100.1 255.255.255.0
        set type physical
    next
end
"""

#: A tree of :data:`SWITCHED` stored by the code as it was before the
#: field (dev ``ddd3625d``).
STORED = (
    Path(__file__).resolve().parents[4]
    / "fixtures" / "stored_trees" / "fortigate_hardware_switch_ddd3625d.json"
)

#: Every public codec a FortiOS config is translated onto, itself apart.
OTHERS = sorted(set(list_public_codecs()) - {"fortigate_cli"})


def _job(target: str, text: str):
    return run_plan_with_checked_names(
        get_codec("fortigate_cli"), get_codec(target), text, port_rename_map={},
    )


def _advised(job) -> set[str]:
    """The source ports the job's warnings say are members."""
    return {
        name for name in (*LISTED, *NOT_LISTED, "internal1", "internal2", "port5")
        if any(f"port {name!r} {MEMBER}" in w for w in job.warnings)
    }


def test_a_port_the_switch_lists_is_a_member() -> None:
    tree = get_codec("fortigate_cli").parse(SWITCHED)
    members = {i.name for i in tree.interfaces if i.hardware_switch_member}
    assert members == set(LISTED)


def test_the_switch_is_still_said_to_be_left_out() -> None:
    """Reading the listing translates nothing of the switch: the block
    keeps its row."""
    tree = get_codec("fortigate_cli").parse(SWITCHED)
    assert "config system virtual-switch" in tree.dropped_tier3_sections


def test_a_member_draws_the_advisory() -> None:
    """The positive control: onto MikroTik both listed ports draw it,
    and the routed ports do not."""
    job = _job("mikrotik_routeros", SWITCHED)
    assert _advised(job) == set(LISTED), job.warnings


@pytest.mark.parametrize("target", OTHERS)
def test_on_every_target_only_a_member_draws_it(target: str) -> None:
    """A listed port the target gives a name draws it; a port the
    switch does not list never does."""
    job = _job(target, SWITCHED)
    advised = _advised(job)
    assert not advised & set(NOT_LISTED), job.warnings
    for name in LISTED:
        renamed = name in (job.port_renames or {})
        assert (name in advised) == renamed, (target, name, job.warnings)


def test_a_routed_port_named_like_a_member_draws_nothing() -> None:
    """The negative control: ``internal1`` with an address of its own
    is a routed port, on every target."""
    tree = get_codec("fortigate_cli").parse(ROUTED)
    assert not any(i.hardware_switch_member for i in tree.interfaces)
    for target in OTHERS:
        job = _job(target, ROUTED)
        assert _advised(job) == set(), (target, job.warnings)


def test_a_listed_port_of_any_name_is_a_member() -> None:
    text = SWITCHED.replace('"lan1"', '"port5"')
    job = _job("mikrotik_routeros", text)
    assert "port5" in _advised(job), job.warnings


def test_every_switch_is_read() -> None:
    """Two switches: the ports of each are members."""
    second = (
        'config system virtual-switch\n'
        '    edit "lan"\n'
        '        set physical-switch "sw0"\n'
        '        config port\n'
        '            edit "lan1"\n'
        '            next\n'
        '        end\n'
        '    next\n'
        '    edit "dmz"\n'
        '        set physical-switch "sw0"\n'
        '        config port\n'
        '            edit "lan2"\n'
        '            next\n'
        '        end\n'
        '    next\n'
        'end\n'
    )
    text = SWITCHED[: SWITCHED.index("config system virtual-switch")] + second
    tree = get_codec("fortigate_cli").parse(text)
    assert {i.name for i in tree.interfaces if i.hardware_switch_member} == set(LISTED)


def test_none_between_two_fortigates() -> None:
    """Between two FortiOS configs the name stands: no advisory."""
    job = _job("fortigate_cli", SWITCHED)
    assert _advised(job) == set(), job.warnings


def test_a_tree_stored_before_the_field_loads_with_none() -> None:
    data = json.loads(STORED.read_text(encoding="utf-8"))
    assert data["interfaces"], "the stored tree holds interfaces"
    assert not any("hardware_switch_member" in i for i in data["interfaces"])
    tree = CanonicalIntent.model_validate(data)
    assert [i.name for i in tree.interfaces] == ["wan1", "lan", "lan1", "lan2", "lan3"]
    assert not any(i.hardware_switch_member for i in tree.interfaces)


def test_a_reader_that_does_not_know_the_field_takes_the_tree() -> None:
    """A tree written with the field is read by code that does not
    know it, as this code reads one with a key it does not know: the
    models ignore an unknown key (pydantic's default), and do not
    refuse it."""
    for model in (CanonicalIntent, CanonicalInterface):
        assert model.model_config.get("extra", "ignore") == "ignore", model
    data = get_codec("fortigate_cli").parse(SWITCHED).model_dump(mode="json")
    data["interfaces"][0]["a_field_of_a_later_release"] = True
    assert CanonicalIntent.model_validate(data).interfaces[0].name == "wan1"
