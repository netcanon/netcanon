"""AOS-S answers SNMPv3 only after ``snmpv3 enable``.

The command enables the switch "to receive SNMPv3 messages" (HP ProCurve
Management and Configuration Guide, "Configuring SNMPv3"), and ``no
snmpv3 enable`` turns it off; the later of the two lines is what the
switch runs.  Up to 0.8.1 the parser gave the line a row and the renderer
never wrote it: an AOS-S config's users came out onto AOS-S on a switch
that answers no SNMPv3, a user from any other platform as well, and the
users of an AOS-S config with SNMPv3 off were written for every other
target as users in force.

Each form below is typed by hand with what it states.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names

#: The row for a user of a switch that does not run SNMPv3, typed here.
#: It names no user.
ROW = (
    "disabled: snmpv3 user (an SNMPv3 user of a source that does not run "
    "SNMPv3 (no `snmpv3 enable`), so it answers no one as this user; not "
    "translated)"
)

_USER = 'snmpv3 user "fakeV3User" auth sha "fakeAuthPass" priv aes "fakePrivPass"'
_GROUP = 'snmpv3 group "managerpriv" user "fakeV3User" sec-model ver3'
_OTHER = 'snmpv3 user "fakeV3Other" auth md5 "fakeAuthPass"'


def _aoss(*lines: str) -> str:
    return "\n".join(['hostname "s1"', *lines]) + "\n"


#: (lines, whether the switch runs SNMPv3), typed by hand.
FORMS = {
    "enable first": (["snmpv3 enable", _USER, _GROUP], True),
    "enable after the users": ([_USER, _GROUP, "snmpv3 enable"], True),
    "no enable": ([_USER, _GROUP], False),
    "enable, then no enable": (["snmpv3 enable", "no snmpv3 enable", _USER, _GROUP], False),
    "no enable, then enable": (["no snmpv3 enable", "snmpv3 enable", _USER], True),
    "no enable after the users": (["snmpv3 enable", _USER, "no snmpv3 enable"], False),
}


@pytest.mark.parametrize("form", sorted(FORMS))
def test_the_parser_reads_whether_the_switch_runs_snmpv3(form: str) -> None:
    lines, runs = FORMS[form]
    tree = get_codec("aruba_aoss").parse(_aoss(*lines))
    users = [u.name for u in tree.snmp.v3_users] if tree.snmp else []
    rows = [row for row in tree.dropped_tier3_sections if "snmpv3" in row]
    if runs:
        assert users == ["fakeV3User"]
        assert rows == []
    else:
        assert users == []
        assert rows == [ROW]
        # Nothing else of SNMP is in the config.
        assert tree.snmp is None


def test_two_users_of_a_switch_that_does_not_run_snmpv3_are_one_row() -> None:
    tree = get_codec("aruba_aoss").parse(_aoss(_USER, _OTHER))
    assert tree.snmp is None
    assert [row for row in tree.dropped_tier3_sections if "snmpv3" in row] == [
        ROW[:-1] + "; 2 statements)"
    ]


def test_the_rest_of_snmp_stays() -> None:
    """The users go; the community and the location do not."""
    tree = get_codec("aruba_aoss").parse(_aoss(
        'snmp-server community "fakeCommunity" operator',
        'snmp-server location "fakeRoom"',
        _USER,
    ))
    assert tree.snmp is not None
    assert tree.snmp.v3_users == []
    assert [c.community for c in tree.snmp.communities] == ["fakeCommunity"]
    assert tree.snmp.location == "fakeRoom"


def _check_left_out(job) -> None:
    """A user of a switch that does not run SNMPv3 is in no output, and
    the job says so."""
    assert job.rendered, job.error
    assert "fakeV3User" not in job.rendered, job.target_codec
    assert ROW in job.dropped_tier3_sections, job.target_codec


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_user_of_a_switch_that_does_not_run_snmpv3_is_left_out(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec(target), _aoss(_USER, _GROUP), port_rename_map={},
    )
    _check_left_out(job)


def test_the_check_fails_on_a_user_that_is_written() -> None:
    """Handed the job of a switch that runs SNMPv3, whose user is written
    as 0.8.1 wrote every user, the check fails."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec("cisco_iosxe_cli"),
        _aoss("snmpv3 enable", _USER, _GROUP), port_rename_map={},
    )
    with pytest.raises(AssertionError):
        _check_left_out(job)


def _check_answered(rendered: str, names: list[str]) -> None:
    """The output turns SNMPv3 on once, ahead of its first user, and the
    switch's own parser reads every user back."""
    lines = rendered.splitlines()
    enables = [at for at, line in enumerate(lines) if line == "snmpv3 enable"]
    users = [at for at, line in enumerate(lines) if line.startswith("snmpv3 user ")]
    assert users, "no user is written"
    assert len(enables) == 1, enables
    assert enables[0] < users[0]
    tree = get_codec("aruba_aoss").parse(rendered)
    assert tree.snmp is not None
    assert sorted(u.name for u in tree.snmp.v3_users) == sorted(names)


#: A user, in the grammar of each source, typed by hand; each is written
#: for AOS-S (in no group of the switch, which is said).
_IOS = (
    "hostname r1\n"
    "snmp-server group fakeGroup v3 priv\n"
    "snmp-server user fakeV3User fakeGroup v3 auth sha fakeAuthPass "
    "priv aes 128 fakePrivPass\n"
    "end\n"
)
SOURCES = {
    "aruba_aoss": _aoss("snmpv3 enable", _USER, _GROUP, _OTHER),
    "cisco_iosxe_cli": _IOS,
    "arista_eos": _IOS,
    "cisco_nxos": (
        "hostname r1\n"
        "snmp-server user fakeV3User fakeGroup auth sha fakeAuthPass "
        "priv aes-128 fakePrivPass\n"
    ),
    "vyos": (
        "set system host-name 'r1'\n"
        "set service snmp v3 engineid '000000000000000000000001'\n"
        "set service snmp v3 user fakeV3User auth type 'sha'\n"
        "set service snmp v3 user fakeV3User auth plaintext-password 'fakeAuthPass'\n"
        "set service snmp v3 user fakeV3User privacy type 'aes'\n"
        "set service snmp v3 user fakeV3User privacy plaintext-password 'fakePrivPass'\n"
    ),
}
NAMES = {"aruba_aoss": ["fakeV3User", "fakeV3Other"]}


@pytest.mark.parametrize("source", sorted(SOURCES))
def test_a_user_written_for_aoss_is_answered(source: str) -> None:
    job = run_plan_with_checked_names(
        get_codec(source), get_codec("aruba_aoss"), SOURCES[source], port_rename_map={},
    )
    assert job.rendered, job.error
    _check_answered(job.rendered, NAMES.get(source, ["fakeV3User"]))


def test_the_check_fails_on_an_output_that_does_not_turn_snmpv3_on() -> None:
    """Handed the output as 0.8.1 wrote it, with no ``snmpv3 enable``, the
    check fails."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec("aruba_aoss"),
        SOURCES["aruba_aoss"], port_rename_map={},
    )
    without = "".join(
        line for line in job.rendered.splitlines(keepends=True)
        if line.strip() != "snmpv3 enable"
    )
    with pytest.raises(AssertionError):
        _check_answered(without, NAMES["aruba_aoss"])


def test_no_user_written_is_no_enable() -> None:
    """A user the syntax has no protocol for is a review line in place of
    the user; with no user written, SNMPv3 is not turned on."""
    tree = CanonicalIntent(hostname="a1", source_vendor="arista_eos", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeV3User", auth_protocol="sha256",
            auth_passphrase="fakeAuthPass", auth_kind="plaintext",
        ),
    ]))
    lines = get_codec("aruba_aoss").render(tree).splitlines()
    assert "snmpv3 enable" not in lines
    assert [line for line in lines if line.startswith("snmpv3 user")] == []
    assert any(line.startswith("; snmpv3 user fakeV3User -- review:") for line in lines)
