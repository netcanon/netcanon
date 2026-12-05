"""An AOS-CX trap host is read, and written.

AOS-CX states a host in one line (HPE, AOS-CX SNMP/MIB Guide,
``snmp-server host``): ``snmp-server host <address> {trap | inform}
version {v1 | v2c} [community <string>] [port <n>] [vrf <name>]``, and
``... version v3 user <name> ...``, which states no level -- the switch
sends at the level of the user's keys.  Up to 0.8.1 the parser gave every
such line a row and the codec declared every host unsupported, so a host
of an AOS-CX config was in no output, and a host from any other platform
was in no AOS-CX output.

Each form below is typed by hand with the host it states, or with the row
that says it is not read; each tree with the lines the renderer writes for
it.  The hosts of an AOS-CX config are looked for in the output of every
target, and the check that looks is handed an output with no host.
"""

from __future__ import annotations

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPCommunity,
    CanonicalSNMPTrapHost,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.aruba_aoscx.snmp_trap_hosts import MOST
from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_trap_host_keeps_its_community import (
    WRITTEN as WRITTEN_V2C,
)
from tests.unit.migration.test_a_v3_trap_host_names_its_user import WRITTEN as WRITTEN_V3

pytestmark = pytest.mark.unit

_USER = (
    "snmpv3 user fakeV3User auth sha auth-pass plaintext fakeAuthPass "
    "priv aes priv-pass plaintext fakePrivPass"
)
_NO_PRIV = "snmpv3 user fakeNoPriv auth sha auth-pass plaintext fakeAuthPass"
_A = "192.0.2.40"


def _cx(*lines: str) -> str:
    return "\n".join(["hostname s1", _USER, _NO_PRIV, *lines]) + "\n"


#: Each host line, typed by hand, and the ``(address, community, user,
#: level)`` it states, or ``None`` for a line that is not read (a row).
FORMS: dict[str, tuple[str, tuple[str, str, str, str] | None]] = {
    "v2c traps": (
        f"snmp-server host {_A} trap version v2c community fakeComm",
        (_A, "fakeComm", "", ""),
    ),
    "v1 traps": (
        f"snmp-server host {_A} trap version v1 community fakeComm",
        (_A, "fakeComm", "", ""),
    ),
    "v2c informs": (
        f"snmp-server host {_A} inform version v2c community fakeComm",
        (_A, "fakeComm", "", ""),
    ),
    "in capitals": (
        f"snmp-server host {_A} TRAP VERSION V2C COMMUNITY fakeComm",
        (_A, "fakeComm", "", ""),
    ),
    "at an IPv6 address": (
        "snmp-server host 2001:db8::40 trap version v2c community fakeComm",
        ("2001:db8::40", "fakeComm", "", ""),
    ),
    "v3 traps as a user with privacy": (
        f"snmp-server host {_A} trap version v3 user fakeV3User",
        (_A, "", "fakeV3User", "priv"),
    ),
    "v3 informs as a user of authentication alone": (
        f"snmp-server host {_A} inform version v3 user fakeNoPriv",
        (_A, "", "fakeNoPriv", "auth"),
    ),
    # The tree holds neither a host's port nor its VRF.
    "with a port": (f"snmp-server host {_A} trap version v2c community fakeComm port 1162", None),
    "in a VRF": (f"snmp-server host {_A} trap version v3 user fakeV3User vrf mgmt", None),
    # ``inform`` is of v2c alone.
    "v1 informs": (f"snmp-server host {_A} inform version v1 community fakeComm", None),
    # What the switch sends a host with no community is not established.
    "no community": (f"snmp-server host {_A} trap version v2c", None),
    "a user no line states": (f"snmp-server host {_A} trap version v3 user fakeNobody", None),
    "a name, not an address": (
        "snmp-server host traps.example.net trap version v2c community fakeComm", None,
    ),
    "the unspecified address": (
        "snmp-server host 0.0.0.0 trap version v2c community fakeComm", None,
    ),
    "a v2c line that names a user": (f"snmp-server host {_A} trap version v2c user fakeV3User", None),
    "a v3 line that names a community": (
        f"snmp-server host {_A} trap version v3 community fakeComm", None,
    ),
}


def _read(text: str) -> tuple[list[tuple[str, str, str, str]], list[str]]:
    """The hosts of *text*, each with the community it is sent (a host
    sent the first community holds none of its own in the tree), and the
    rows of its host lines."""
    tree = get_codec("aruba_aoscx").parse(text)
    snmp = tree.snmp
    hosts = [
        (h.address, snmp.community_of(h), h.v3_user, h.security_level)
        for h in (snmp.trap_hosts if snmp else [])
    ]
    rows = [row for row in tree.dropped_tier3_sections if row.startswith("snmp-server host")]
    return hosts, rows


@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form_states_its_host_or_its_row(form: str) -> None:
    line, host = FORMS[form]
    assert _read(_cx(line)) == (([host], []) if host else ([], ["snmp-server host"]))


def test_a_line_twice_is_one_host() -> None:
    line = FORMS["v2c traps"][0]
    assert _read(_cx(line, line)) == ([(_A, "fakeComm", "", "")], [])


# --- the renderer -----------------------------------------------------------


def _user(name: str, priv: bool = True) -> CanonicalSNMPv3User:
    return CanonicalSNMPv3User(
        name=name,
        auth_protocol="sha", auth_passphrase="fakeAuthPass", auth_kind="plaintext",
        priv_protocol="aes" if priv else "",
        priv_passphrase="fakePrivPass" if priv else "",
        priv_kind="plaintext" if priv else "",
    )


def _written(
    hosts: list[CanonicalSNMPTrapHost],
    communities: tuple[str, ...] = (),
    users: tuple[CanonicalSNMPv3User, ...] = (),
) -> list[str]:
    """The ``snmp-server host`` lines of the output, comment lines
    included."""
    tree = CanonicalIntent(
        hostname="s1",
        snmp=CanonicalSNMP(
            communities=[CanonicalSNMPCommunity(community=c) for c in communities],
            v3_users=list(users),
            trap_hosts=hosts,
        ),
    )
    out = get_codec("aruba_aoscx").render(tree)
    return [ln.strip() for ln in out.splitlines() if "snmp-server host" in ln]


_H = CanonicalSNMPTrapHost


def test_a_host_sent_the_first_community_is_written_with_it() -> None:
    assert _written([_H(address=_A)], communities=("fakeComm", "fakeOther")) == [
        f"snmp-server host {_A} trap version v2c community fakeComm",
    ]


def test_a_host_sent_a_community_of_its_own_is_written_with_it() -> None:
    assert _written([_H(address=_A, community="fakeTrapOnly")], communities=("fakeComm",)) == [
        f"snmp-server host {_A} trap version v2c community fakeTrapOnly",
    ]


def test_a_v3_host_is_written_beside_its_user_at_the_users_level() -> None:
    assert _written(
        [
            _H(address=_A, v3_user="fakeV3User", security_level="priv"),
            _H(address="192.0.2.41", v3_user="fakeNoPriv", security_level="auth"),
        ],
        users=(_user("fakeV3User"), _user("fakeNoPriv", priv=False)),
    ) == [
        f"snmp-server host {_A} trap version v3 user fakeV3User",
        "snmp-server host 192.0.2.41 trap version v3 user fakeNoPriv",
    ]


#: Each host the renderer cannot write, with the words its comment line
#: holds after ``review:``, typed by hand.
NOT_WRITTEN: dict[str, tuple[CanonicalSNMPTrapHost, tuple[CanonicalSNMPv3User, ...], str]] = {
    "no community is known": (_H(address=_A), (), "no SNMP community of this trap host"),
    "a community that holds a space": (
        _H(address=_A, community="fake Comm"), (), "holds white space or a quote",
    ),
    "a name, not an address": (
        _H(address="traps.example.net", community="fakeComm"), (), "not an IP address",
    ),
    "a level below the user's keys": (
        _H(address=_A, v3_user="fakeV3User", security_level="auth"), (_user("fakeV3User"),),
        "at the level of the user's keys, which is priv",
    ),
    "a level above the user's keys": (
        _H(address=_A, v3_user="fakeNoPriv", security_level="priv"),
        (_user("fakeNoPriv", priv=False),),
        "at the level of the user's keys, which is auth",
    ),
    "a user not written": (
        _H(address=_A, v3_user="fakeNobody", security_level="priv"), (_user("fakeV3User"),),
        "fakeNobody, which is not written here",
    ),
}


@pytest.mark.parametrize("case", sorted(NOT_WRITTEN))
def test_a_host_that_cannot_be_written_is_a_comment_line(case: str) -> None:
    host, users, words = NOT_WRITTEN[case]
    lines = _written([host], users=users)
    assert len(lines) == 1, lines
    assert lines[0].startswith(f"! snmp-server host {host.address} -- review: ")
    assert words in lines[0]


def test_past_the_most_a_switch_takes_a_host_is_a_comment_line() -> None:
    hosts = [_H(address=f"192.0.2.{n}") for n in range(100, 100 + MOST + 1)]
    lines = _written(hosts, communities=("fakeComm",))
    assert lines[:MOST] == [
        f"snmp-server host 192.0.2.{n} trap version v2c community fakeComm"
        for n in range(100, 100 + MOST)
    ]
    assert len(lines) == MOST + 1
    assert lines[MOST].startswith(f"! snmp-server host 192.0.2.{100 + MOST} -- review: ")
    assert f"at most {MOST}" in lines[MOST]


def test_one_host_twice_is_one_line() -> None:
    host = _H(address=_A, community="fakeComm")
    assert _written([host, host.model_copy()]) == [
        f"snmp-server host {_A} trap version v2c community fakeComm",
    ]


def test_a_second_line_for_one_address_is_written_behind_a_comment_line() -> None:
    lines = _written(
        [_H(address=_A, community="fakeComm"),
         _H(address=_A, v3_user="fakeV3User", security_level="priv")],
        users=(_user("fakeV3User"),),
    )
    assert lines[0] == f"snmp-server host {_A} trap version v2c community fakeComm"
    assert lines[1].startswith(f"! snmp-server host {_A} -- review: ")
    assert "a second host line for one address" in lines[1]
    assert lines[2] == f"snmp-server host {_A} trap version v3 user fakeV3User"
    assert len(lines) == 3


# --- every target ------------------------------------------------------------

_V2C = (_A, "fakeComm", "")
_V3 = ("192.0.2.41", "", "fakeV3User")
#: One user, with authentication and privacy: a user of authentication
#: alone is said on AOS-CX itself (the switch admits by default only a
#: user with both).
_SOURCE = "\n".join([
    "hostname s1",
    _USER,
    "snmp-server community fakeComm",
    f"snmp-server host {_A} trap version v2c community fakeComm",
    "snmp-server host 192.0.2.41 trap version v3 user fakeV3User",
]) + "\n"


def _check_the_hosts_reach(job, target: str) -> None:
    """Each host is in the output as the target's parser reads it (its
    community, or its user), or a comment line that asks for a check
    names its address and the job is not ``completed``."""
    assert job.rendered, job.error
    back = get_codec(target).parse(job.rendered)
    snmp = back.snmp
    hosts = [
        (h.address, snmp.community_of(h), h.v3_user)
        for h in (snmp.trap_hosts if snmp else [])
    ]
    for want in (_V2C, _V3):
        if want in hosts:
            continue
        said = [
            line for line in job.rendered.splitlines()
            if want[0] in line and "review:" in line
        ]
        assert said, (target, want, hosts)
        assert job.status.value != "completed", (target, want)


#: The targets that write no trap host and say nothing of one, as the
#: guards of every target pin them: a gap of their own, not of this codec.
WRITE_NONE = sorted(
    name for name in list_public_codecs()
    if WRITTEN_V3[name] == "none" and set(WRITTEN_V2C[name]) == {"none"}
)


@pytest.mark.parametrize("target", sorted(set(list_public_codecs()) - set(WRITE_NONE)))
def test_the_hosts_of_an_aoscx_config_reach_every_target(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec(target), _SOURCE, port_rename_map={},
    )
    _check_the_hosts_reach(job, target)


@pytest.mark.parametrize("target", WRITE_NONE)
def test_a_target_that_writes_no_host_still_has_none(target: str) -> None:
    """When one of them is given a form, its pins change and this test
    with them."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec(target), _SOURCE, port_rename_map={},
    )
    with pytest.raises(AssertionError):
        _check_the_hosts_reach(job, target)


def test_the_targets_that_write_no_host_are_the_two_named() -> None:
    assert WRITE_NONE == ["cisco_iosxe", "cisco_iosxr"]


def test_the_check_fails_on_an_output_with_no_host() -> None:
    """Handed the output with its host lines taken out, as 0.8.1 wrote
    it, the check fails."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec("aruba_aoscx"), _SOURCE, port_rename_map={},
    )
    job.rendered = "".join(
        line for line in job.rendered.splitlines(keepends=True)
        if not line.startswith("snmp-server host")
    )
    with pytest.raises(AssertionError):
        _check_the_hosts_reach(job, "aruba_aoscx")


def test_aoscx_onto_aoscx_is_the_hosts_and_completed() -> None:
    """Between two AOS-CX configs each host is written as it was read,
    and nothing about one holds the job."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoscx"), get_codec("aruba_aoscx"), _SOURCE, port_rename_map={},
    )
    assert _read(job.rendered) == (
        [(_A, "fakeComm", "", ""), ("192.0.2.41", "", "fakeV3User", "priv")], [],
    )
    assert not [line for line in job.rendered.splitlines() if "review:" in line]
    assert job.status.value == "completed", job.warnings
