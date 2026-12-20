"""The round-trip harnesses' reading of a tree sets aside order and
the parse's own metadata, and nothing that a render could lose.

:func:`tests.unit.migration._round_trip_meaning.meaning` is what every
round-trip harness compares.  A relaxation added to it relaxes all of
them at once, so each thing it must still see is handed to it here.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalInterface,
    CanonicalLAG,
    CanonicalVlan,
)
from tests.unit.migration._round_trip_meaning import meaning

pytestmark = pytest.mark.unit


def _tree() -> CanonicalIntent:
    return CanonicalIntent(
        hostname="sw1",
        source_vendor="arista_eos",
        source_format="cli",
        source_version="4.30",
        interfaces=[
            CanonicalInterface(name="Ethernet2", trunk_allowed_vlans=[20, 10]),
            CanonicalInterface(name="Ethernet1", description="uplink"),
        ],
        vlans=[
            CanonicalVlan(id=20, tagged_ports=["Ethernet2", "Ethernet1"]),
            CanonicalVlan(id=10, untagged_ports=["Ethernet1"]),
        ],
        lags=[CanonicalLAG(name="Port-Channel1", members=["Ethernet2", "Ethernet1"])],
        dropped_tier3_sections=["router bgp"],
    )


def test_order_and_the_parses_own_metadata_are_set_aside() -> None:
    reordered = _tree()
    reordered.interfaces.reverse()
    reordered.vlans.reverse()
    for vlan in reordered.vlans:
        vlan.tagged_ports.reverse()
    reordered.lags[0].members.reverse()
    reordered.interfaces[1].trunk_allowed_vlans.reverse()
    reordered.source_vendor = "cisco_iosxe_cli"
    reordered.source_version = ""
    reordered.dropped_tier3_sections = []
    assert meaning(reordered) == meaning(_tree())


@pytest.mark.parametrize(
    "lose",
    [
        pytest.param(lambda t: t.interfaces.pop(), id="an interface"),
        pytest.param(lambda t: t.vlans[0].tagged_ports.pop(), id="a tagged port"),
        pytest.param(lambda t: t.vlans[1].untagged_ports.clear(), id="an untagged port"),
        pytest.param(lambda t: t.lags[0].members.pop(), id="a LAG member"),
        pytest.param(lambda t: t.interfaces[0].trunk_allowed_vlans.pop(), id="an allowed VLAN"),
        pytest.param(
            lambda t: setattr(t.interfaces[1], "description", ""), id="a description",
        ),
        pytest.param(lambda t: setattr(t, "hostname", ""), id="the hostname"),
    ],
)
def test_a_loss_is_seen(lose) -> None:
    lost = _tree()
    lose(lost)
    assert meaning(lost) != meaning(_tree())


def test_a_dump_the_caller_relaxed_is_read_the_same_way() -> None:
    dump = _tree().model_dump()
    dump.pop("vlans")
    relaxed = meaning(dump)
    assert "vlans" not in relaxed
    assert [i["name"] for i in relaxed["interfaces"]] == ["Ethernet1", "Ethernet2"]
