"""An SNMPv3 user written for AOS-S is put only in a group the switch has.

AOS-S has eight predefined groups, four of them for SNMPv3 users, and no
way to add or change one (AOS-S Management and Configuration Guide,
"Group access levels"; the HP ProCurve guides print the same table, the
names in lower case).  Up to 0.8.2 the renderer wrote the source's group
by its name, so a user from another platform was bound to a group the
switch does not have, in a job that said ``completed``.

A group is bound only where the config came from AOS-S and is one of the
four; any other user is in no group, and a ``review:`` line says so.  A
group another platform names ``managerpriv`` is not bound: it is the
operator's, and reads what that platform gives it.

The groups and the lines below are typed by hand, never taken from the
renderer's table.
"""

from __future__ import annotations

import re

import pytest

from netcanon.migration.codecs.aruba_aoss import render as aoss_render
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: The switch's SNMPv3 groups, typed from the guide's table.
GROUPS = ("managerpriv", "managerauth", "operatorauth", "operatornoauth")

_GROUP_LINE = re.compile(r'^snmpv3\s+group\s', re.MULTILINE)


def _aoss(*lines: str) -> str:
    return "\n".join(['hostname "s1"', *lines]) + "\n"


def _user(name: str = "fakeV3User", group: str = "") -> list[str]:
    """A user, of a switch that runs SNMPv3."""
    lines = ["snmpv3 enable", f'snmpv3 user "{name}" auth sha "fakeAuthPass" priv aes "fakePrivPass"']
    if group:
        lines.append(f'snmpv3 group "{group}" user "{name}" sec-model ver3')
    return lines


def _job(source: str, text: str):
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), text, port_rename_map={},
    )
    assert job.rendered, job.error
    return job


def _read_back(rendered: str) -> dict[str, str]:
    snmp = get_codec("aruba_aoss").parse(rendered).snmp
    return {u.name: u.group for u in (snmp.v3_users if snmp else [])}


@pytest.mark.parametrize(
    "group", [*GROUPS, "ManagerPriv", "OPERATORAUTH"],
)
def test_a_group_of_the_switch_from_aoss_is_written_as_it_was(group: str) -> None:
    job = _job("aruba_aoss", _aoss(*_user(group=group)))
    assert (
        f'snmpv3 group "{group}" user "fakeV3User" sec-model ver3'
        in job.rendered.splitlines()
    )
    assert "review:" not in job.rendered
    assert _read_back(job.rendered) == {"fakeV3User": group}
    assert job.status == MigrationJobStatus.completed


def test_an_aoss_user_in_no_group_is_written_as_it_was() -> None:
    job = _job("aruba_aoss", _aoss(*_user()))
    assert not _GROUP_LINE.search(job.rendered)
    assert "review:" not in job.rendered
    assert _read_back(job.rendered) == {"fakeV3User": ""}
    assert job.status == MigrationJobStatus.completed


def test_a_group_aoss_does_not_have_is_said() -> None:
    """An AOS-S line naming a group the switch has none of (as a hand-edited
    or damaged text may) is not written again as it was."""
    job = _job("aruba_aoss", _aoss(*_user(group="fakeGroup")))
    assert not _GROUP_LINE.search(job.rendered)
    assert "; snmpv3 group fakeGroup user fakeV3User -- review:" in job.rendered
    assert job.status == MigrationJobStatus.partial


#: A user of a group, in the grammar of each source, typed by hand.
_IOS = (
    "hostname r1\n"
    "snmp-server group {group} v3 priv\n"
    "snmp-server user fakeV3User {group} v3 auth sha fakeAuthPass "
    "priv aes 128 fakePrivPass\n"
    "end\n"
)
_NXOS = (
    "hostname r1\n"
    "snmp-server user fakeV3User {group} auth sha fakeAuthPass "
    "priv aes-128 fakePrivPass\n"
)
_VYOS = (
    "set system host-name 'r1'\n"
    "set service snmp v3 engineid '000000000000000000000001'\n"
    "set service snmp v3 user fakeV3User auth type 'sha'\n"
    "set service snmp v3 user fakeV3User auth plaintext-password 'fakeAuthPass'\n"
    "set service snmp v3 user fakeV3User privacy type 'aes'\n"
    "set service snmp v3 user fakeV3User privacy plaintext-password 'fakePrivPass'\n"
    "set service snmp v3 user fakeV3User group '{group}'\n"
)
SOURCES = {
    "cisco_iosxe_cli": _IOS,
    "arista_eos": _IOS,
    "cisco_nxos": _NXOS,
    "vyos": _VYOS,
}


def _assert_in_no_group_and_said(source: str, group: str) -> None:
    text = SOURCES[source].format(group=group)
    assert get_codec(source).parse(text).snmp.v3_users[0].group == group, (
        "the source's parser did not read the group this test is for"
    )
    job = _job(source, text)
    assert not _GROUP_LINE.search(job.rendered), (
        f"{source}: the user from another platform is bound to a group"
    )
    said = [
        ln for ln in job.rendered.splitlines()
        if ln.startswith(f"; snmpv3 group {group} user fakeV3User -- review:")
    ]
    assert len(said) == 1, f"{source}: the group is not said"
    for name in GROUPS:
        assert name in said[0]
    assert _read_back(job.rendered) == {"fakeV3User": ""}
    assert job.status == MigrationJobStatus.partial


@pytest.mark.parametrize("source", sorted(SOURCES))
@pytest.mark.parametrize("group", ["fakeGroup", "managerpriv"])
def test_a_group_from_another_platform_is_said(source: str, group: str) -> None:
    _assert_in_no_group_and_said(source, group)


@pytest.mark.parametrize(
    "vendor",
    sorted(c for c in list_public_codecs() if c != "aruba_aoss"),
)
def test_no_other_source_is_bound_by_a_name(vendor: str) -> None:
    """The tree of an AOS-S user of ``managerpriv``, said to come from each
    other public codec: the render writes no group line for it."""
    tree = get_codec("aruba_aoss").parse(_aoss(*_user(group="managerpriv")))
    tree.source_vendor = vendor
    rendered = get_codec("aruba_aoss").render(tree)
    assert not _GROUP_LINE.search(rendered), vendor


def test_the_check_fails_on_the_render_that_binds_any_name(monkeypatch) -> None:
    """Handed the render of 0.8.1, which wrote the source's group by its
    name and said nothing, the check fails."""
    monkeypatch.setattr(
        aoss_render, "binds_snmpv3_group", lambda user, source_vendor: bool(user.group),
    )
    monkeypatch.setattr(
        aoss_render, "snmpv3_group_said", lambda user, source_vendor: None,
    )
    with pytest.raises(AssertionError):
        _assert_in_no_group_and_said("cisco_iosxe_cli", "fakeGroup")
