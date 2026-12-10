"""An OPNsense lagg of protocol ``none`` carries nothing, on every target.

FreeBSD lagg(4): ``none`` "disables any traffic without disabling the
lagg interface itself".  The tree has no LAG that carries nothing, and
the parser read such a lagg as a static aggregate: every target got a
LAG that carries traffic, in a job that said ``completed``.  A LAG that
is shut carries nothing on every target, so that is what is read: the
LAG, and the zone that assigns it, down.

RouterOS then wrote every bond up whatever its record said, and read
``disabled=yes`` on a bond as nothing, so a shut LAG from any source
came out up there; it is written and read as a bridge or a VLAN is.

Each output is read back with the target's own parser, and the check
is first shown an output it has to fail: a ``loadbalance`` lagg, which
is up.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_TARGETS = list_public_codecs()


def _opnsense(proto: str, *, assigned: bool) -> str:
    zone = (
        "<lan><if>lagg1</if><enable>1</enable>"
        "<ipaddr>10.0.0.1</ipaddr><subnet>24</subnet></lan>"
        if assigned else
        "<lan><if>igb0</if><enable>1</enable>"
        "<ipaddr>10.9.0.1</ipaddr><subnet>24</subnet></lan>"
    )
    return (
        '<?xml version="1.0"?>\n'
        "<opnsense>\n"
        "  <system><hostname>fw1</hostname></system>\n"
        f"  <interfaces>{zone}</interfaces>\n"
        "  <laggs><lagg><laggif>lagg1</laggif><members>igb1,igb2</members>"
        f"<proto>{proto}</proto></lagg></laggs>\n"
        "</opnsense>\n"
    )


def _up(target: str, out: str, *, assigned: bool) -> list[str]:
    """What carries traffic in *out*, read with the target's parser:
    each LAG whose record is up, and the interface that holds the
    lagg's address, if that is up.  A target that writes no LAG
    (IOS-XE NETCONF) is judged by the address alone."""
    tree = get_codec(target).parse(out)
    lags = {lag.name for lag in tree.lags}
    up = [
        f"LAG {iface.name}" for iface in tree.interfaces
        if iface.name in lags and iface.enabled
    ]
    if assigned:
        holders = [
            iface for iface in tree.interfaces
            if any(str(a.ip) == "10.0.0.1" for a in iface.ipv4_addresses)
        ]
        assert len(holders) == 1, (target, [i.name for i in holders])
        if holders[0].enabled:
            up.append(f"address on {holders[0].name}")
    named = {iface.name for iface in tree.interfaces}
    up += [f"LAG {name} with no record" for name in sorted(lags - named)]
    return up


def _job(proto: str, target: str, *, assigned: bool):
    # An empty port map, as the API sends: the names are translated.
    return run_plan_with_checked_names(
        get_codec("opnsense"), get_codec(target),
        _opnsense(proto, assigned=assigned),
        port_rename_map={}, devices_known=False,
    )


@pytest.mark.parametrize("assigned", [True, False], ids=["assigned", "unassigned"])
@pytest.mark.parametrize("target", _TARGETS)
def test_nothing_of_it_is_up_on_the_target(target, assigned):
    job = _job("none", target, assigned=assigned)
    assert _up(target, job.rendered or "", assigned=assigned) == [], target


@pytest.mark.parametrize("target", _TARGETS)
def test_the_check_sees_a_lagg_that_is_up(target):
    job = _job("loadbalance", target, assigned=True)
    assert _up(target, job.rendered or "", assigned=True), target


def test_the_parser_reads_the_lag_and_its_zone_down():
    codec = get_codec("opnsense")
    for assigned in (True, False):
        tree = codec.parse(_opnsense("none", assigned=assigned))
        (lag,) = tree.lags
        assert (lag.name, lag.mode) == ("lagg1", "static")
        records = [i for i in tree.interfaces if i.name == "lagg1"]
        assert len(records) == 1 and not records[0].enabled, assigned
    tree = codec.parse(_opnsense("loadbalance", assigned=True))
    assert [i.enabled for i in tree.interfaces if i.name == "lagg1"] == [True]


_ROS_SHUT_BOND = """\
/interface bonding
add slaves=ether1,ether2 mode=balance-xor name=bond1 disabled=yes
add slaves=ether3,ether4 mode=802.3ad name=bond2
"""

_IOS_SHUT_CHANNEL = """\
hostname r1
interface Port-channel1
 ip address 10.0.0.1 255.255.255.0
 shutdown
interface GigabitEthernet1/0/1
 channel-group 1 mode on
interface GigabitEthernet1/0/2
 channel-group 1 mode on
end
"""


def test_routeros_reads_a_shut_bond_and_writes_it_again():
    codec = get_codec("mikrotik_routeros")
    tree = codec.parse(_ROS_SHUT_BOND)
    state = {i.name: i.enabled for i in tree.interfaces if i.name.startswith("bond")}
    assert state == {"bond1": False, "bond2": True}
    out = codec.render(tree)
    lines = [ln for ln in out.splitlines() if "name=bond" in ln]
    assert ["disabled=yes" in ln for ln in lines] == [True, False], lines


def test_a_shut_port_channel_is_a_shut_bond_on_routeros():
    job = run_plan_with_checked_names(
        get_codec("cisco_iosxe_cli"), get_codec("mikrotik_routeros"),
        _IOS_SHUT_CHANNEL, port_rename_map={}, devices_known=False,
    )
    bonds = [ln for ln in (job.rendered or "").splitlines() if "slaves=" in ln]
    assert len(bonds) == 1 and "disabled=yes" in bonds[0], bonds
