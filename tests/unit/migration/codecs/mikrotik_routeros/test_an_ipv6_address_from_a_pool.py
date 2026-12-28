"""A RouterOS IPv6 address whose prefix comes from a pool is in no output
and is named.

``address=::1/64 from-pool=isp`` states the last part of the address;
the router takes the prefix from the pool as it runs.  Up to 0.9.0 the
last part was written as the whole address.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

_WITH_LINE = ("arista_eos", "cisco_nxos", "dell_os10")
_ORDINARY = "add address=2001:db8:7::1/64 interface=ether1\n"
_HOLDS = "; the job is partial for this"


def _job(lines: str, target: str = "arista_eos"):
    return run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target),
        f"/ipv6 address\n{lines}/system identity\nset name=r1\n", port_rename_map={},
    )


def _rows(job) -> list[str]:
    return [row for row in job.dropped_tier3_sections if "from a pool" in row]


def _written(job) -> str:
    """The output without its comment lines."""
    return "\n".join(
        line for line in job.rendered.splitlines()
        if not line.lstrip().startswith(("!", "#", ";", "/*", "<!--"))
    )


def test_the_config_with_an_ordinary_address_holds_nothing() -> None:
    """What the other tests compare with."""
    job = _job(_ORDINARY)
    assert (job.status.value, job.dropped_tier3_sections) == ("completed", [])


@pytest.mark.parametrize(("stated", "shown"), [
    ("address=::1/64 ", "ipv6 address ::1/64 from a pool"),
    ("address=::1 ", "ipv6 address ::1 from a pool"),
    ("address=2001:db8:5::1/64 ", "ipv6 address 2001:db8:5::1/64 from a pool"),
    ("address=::/64 eui-64=yes ", "ipv6 address ::/64 from a pool"),
    ("", "ipv6 address from a pool"),
])
@pytest.mark.parametrize("target", list_public_codecs())
def test_it_is_in_no_output_and_is_named(stated: str, shown: str, target: str) -> None:
    job = _job(f"add {stated}from-pool=isp interface=ether1\n", target)
    assert job.rendered
    assert not re.search(r"::1\b|2001:db8", _written(job))
    assert job.status.value == "partial"
    (row,) = _rows(job)
    assert row.startswith(f"interface ether1: {shown} -- ")
    assert row.endswith(_HOLDS)


@pytest.mark.parametrize("target", _WITH_LINE)
def test_the_port_stays_routed(target: str) -> None:
    job = _job("add address=::1/64 from-pool=isp interface=ether1\n", target)
    assert re.search(r"^\s+no switchport$", job.rendered, re.M)


def test_the_ordinary_address_beside_it_is_translated() -> None:
    job = _job("add address=::1/64 from-pool=isp interface=ether1\n" + _ORDINARY)
    assert "ipv6 address 2001:db8:7::1/64" in _written(job)
    assert "::1/64" not in _written(job).replace("2001:db8:7::1/64", "")
    assert len(_rows(job)) == 1


def test_an_empty_pool_is_none() -> None:
    """How a verbose export states that there is none."""
    job = _job('add address=2001:db8:7::1/64 from-pool="" interface=ether1\n')
    assert (job.status.value, _rows(job)) == ("completed", [])
    assert "ipv6 address 2001:db8:7::1/64" in _written(job)


@pytest.mark.parametrize("stated", ["address=::1/64 ", ""])
def test_a_disabled_one_has_the_row_of_a_disabled_address(stated: str) -> None:
    job = _job(f"add {stated}disabled=yes from-pool=isp interface=ether1\n" + _ORDINARY)
    assert not [row for row in job.dropped_tier3_sections if row.endswith(_HOLDS)]
    (row,) = [row for row in job.dropped_tier3_sections if "disabled" in row]
    assert "ipv6 address" in row
    assert job.status.value == "completed"


def test_the_pools_name_is_in_no_row() -> None:
    """A name can be any text."""
    job = _job("add address=::1/64 from-pool=Zebra7 interface=ether1\n")
    assert "Zebra7" not in "\n".join([*job.dropped_tier3_sections, *job.warnings, job.rendered])


def test_an_address_of_a_vrrp_group_makes_no_port() -> None:
    tree = get_codec("mikrotik_routeros").parse(
        "/interface vrrp\nadd interface=ether1 name=vrrp1 v3-protocol=ipv6 version=3 vrid=5\n"
        "/ipv6 address\nadd address=::9/64 from-pool=isp interface=vrrp1\n",
    )
    assert "vrrp1" not in [iface.name for iface in tree.interfaces]
    assert [row for row in tree.dropped_tier3_sections if row.startswith("interface vrrp1: ")]


@pytest.mark.parametrize("words", ["eui-64=yes from-pool=isp", "from-pool=isp eui-64=yes"])
def test_a_pool_and_eui_64_on_one_line_are_one_row(words: str) -> None:
    job = _job(f"add address=::/64 {words} interface=ether1\n")
    (row,) = job.dropped_tier3_sections
    assert row.startswith("interface ether1: ipv6 address ::/64 from a pool -- ")


@pytest.mark.parametrize("target", _WITH_LINE)
@pytest.mark.parametrize(("section", "name"), [
    ("/interface bridge\nadd name=lan\n", "lan"),
    ("/interface vlan\nadd interface=ether2 name=office vlan-id=20\n", "office"),
    ("/interface bridge\nadd name=lan\n/interface vlan\nadd interface=lan name=office vlan-id=20\n", "office"),
])
def test_a_bridge_or_a_vlan_interface_is_made_no_port(section: str, name: str, target: str) -> None:
    """Nor does the parent of the VLAN interface get the note."""
    text = section + "/ipv6 address\nadd address=::1/64 from-pool=isp interface={}\n"
    tree = get_codec("mikrotik_routeros").parse(text.format(name))
    assert [row for row in tree.dropped_tier3_sections if row.startswith(f"interface {name}: ipv6 address ")]
    job = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), text.format(name), port_rename_map={},
    )
    before = run_plan_with_checked_names(
        get_codec("mikrotik_routeros"), get_codec(target), section, port_rename_map={},
    )
    assert job.rendered.count("no switchport") == before.rendered.count("no switchport")
    assert "::1/64" not in _written(job)
