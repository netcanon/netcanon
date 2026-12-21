"""An AOS-S host sent SNMPv3 notifications is read, and written.

AOS-S states such a host in three lines, each naming the next (HP
ProCurve Management and Configuration Guide, "Configuring SNMPv3
notification"; Aruba 2530 Management and Configuration Guide,
"Configuring SNMPv3 notifications (CLI)"): a ``snmpv3 notify`` entry
whose tag selects the host, a ``snmpv3 targetaddress`` that names the
host's address, the tags it is selected by and its parameters, and
``snmpv3 params``, which names the user and the level.  Up to 0.8.2 the
parser gave each line a row and the renderer wrote such a host as a
comment, so a host of an AOS-S config was in no output, and a host from
any other platform came out on AOS-S as a comment.

Each form below is typed by hand with the host it states, or with the
row that says it is not read.
"""

from __future__ import annotations

import pytest

from netcanon.migration.codecs.registry import get_codec, list_public_codecs
from netcanon.services.migration_pipeline import run_plan_with_checked_names
from tests.unit.migration.test_a_v3_trap_host_names_its_user import WRITTEN

pytestmark = pytest.mark.unit

_ENABLE = "snmpv3 enable"
_USER = 'snmpv3 user "fakeV3User" auth sha "fakeAuthPass" priv aes "fakePrivPass"'
_GROUP = 'snmpv3 group "managerpriv" user "fakeV3User" sec-model ver3'
_NOTIFY = 'snmpv3 notify "fakeNotify" tagvalue "fakeTag"'
_TARGET = 'snmpv3 targetaddress "fakeTarget" params "fakeParams" 192.0.2.40 taglist "fakeTag"'
_PARAMS = (
    'snmpv3 params "fakeParams" user "fakeV3User" sec-model ver3 '
    "message-processing ver3 priv"
)

#: The row that counts the target addresses no notify entry's tag
#: selects or whose parameters are not read, typed here.
UNJOINED = (
    "snmpv3 targetaddress ({count} target address(es) that no notify "
    "entry's tag selects, or whose params are not stated in a form this "
    "parser reads; not translated)"
)

_HOST = ("192.0.2.40", "fakeV3User", "priv")


def _aoss(*lines: str) -> str:
    return "\n".join(['hostname "s1"', _ENABLE, _USER, _GROUP, *lines]) + "\n"


#: (the lines of the host, the hosts they state, the rows of SNMPv3
#: notification they make), typed by hand.
FORMS: dict[str, tuple[list[str], list[tuple[str, str, str]], list[str]]] = {
    "as a switch prints it": ([_NOTIFY, _TARGET, _PARAMS], [_HOST], []),
    "msg-processing, as the guides print the syntax": (
        [_NOTIFY, _TARGET, _PARAMS.replace("message-processing", "msg-processing")],
        [_HOST], [],
    ),
    "names unquoted": (
        [line.replace('"', "") for line in (_NOTIFY, _TARGET, _PARAMS)], [_HOST], [],
    ),
    "a notify entry of type trap": ([_NOTIFY + " type trap", _TARGET, _PARAMS], [_HOST], []),
    # An inform is no trap: the tree holds no host's kind of
    # notification, and every output writes a host sent traps.
    "a notify entry of type inform": (
        [_NOTIFY + " type inform", _TARGET, _PARAMS],
        [], [UNJOINED.format(count=1), "snmpv3 notify"],
    ),
    "a host sent traps and informs": (
        [
            _NOTIFY + " type trap",
            _NOTIFY.replace("fakeNotify", "fakeNotify2") + " type inform",
            _TARGET, _PARAMS,
        ],
        [_HOST], ["snmpv3 notify"],
    ),
    "the lines in another order": ([_PARAMS, _TARGET, _NOTIFY], [_HOST], []),
    "at auth": (
        [_NOTIFY, _TARGET, _PARAMS.replace(" priv", " auth")],
        [("192.0.2.40", "fakeV3User", "auth")], [],
    ),
    "at noauth": (
        [_NOTIFY, _TARGET, _PARAMS.replace(" priv", " noauth")],
        [("192.0.2.40", "fakeV3User", "noauth")], [],
    ),
    "two hosts of one notify entry": (
        [
            _NOTIFY, _TARGET, _PARAMS,
            _TARGET.replace("fakeTarget", "fakeTarget2").replace("192.0.2.40", "192.0.2.41"),
        ],
        [_HOST, ("192.0.2.41", "fakeV3User", "priv")], [],
    ),
    "a tag no notify entry selects": (
        [_NOTIFY.replace("fakeTag", "fakeOtherTag"), _TARGET, _PARAMS],
        [], [UNJOINED.format(count=1)],
    ),
    "no notify entry": ([_TARGET, _PARAMS], [], [UNJOINED.format(count=1)]),
    "parameters not stated": ([_NOTIFY, _TARGET], [], [UNJOINED.format(count=1)]),
    "parameters of SNMPv1": (
        [
            _NOTIFY, _TARGET,
            'snmpv3 params "fakeParams" user "fakeV3User" sec-model ver1 '
            "message-processing ver1 noauth",
        ],
        [], [UNJOINED.format(count=1), "snmpv3 params"],
    ),
    "a target address with a setting after its tags": (
        [_NOTIFY, _TARGET + " filter none", _PARAMS], [], ["snmpv3 targetaddress"],
    ),
    "a target address of two tags": (
        [_NOTIFY, _TARGET.replace('"fakeTag"', '"fakeTag fakeTag2"'), _PARAMS],
        [], ["snmpv3 targetaddress"],
    ),
    "a target address that is IPv6": (
        [_NOTIFY, _TARGET.replace("192.0.2.40", "2001:db8::40"), _PARAMS],
        [], ["snmpv3 targetaddress"],
    ),
    "a notify entry with a setting after its type": (
        [_NOTIFY + " type trap fakeWord", _TARGET, _PARAMS],
        [], [UNJOINED.format(count=1), "snmpv3 notify"],
    ),
}


def _read(text: str) -> tuple[list[tuple[str, str, str]], list[str]]:
    tree = get_codec("aruba_aoss").parse(text)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (tree.snmp.trap_hosts if tree.snmp else [])
        if h.v3_user
    ]
    rows = [
        row for row in tree.dropped_tier3_sections
        if row.startswith(("snmpv3 notify", "snmpv3 targetaddress", "snmpv3 params"))
    ]
    return hosts, rows


@pytest.mark.parametrize("form", sorted(FORMS))
def test_each_form_states_its_host_or_its_row(form: str) -> None:
    lines, hosts, rows = FORMS[form]
    assert _read(_aoss(*lines)) == (hosts, rows)


def test_a_host_of_a_switch_that_does_not_run_snmpv3_names_a_user_it_does_not_have() -> None:
    """With no ``snmpv3 enable`` the users are left out, and the host
    stays: a target says that its user is not written."""
    text = "\n".join(['hostname "s1"', _USER, _GROUP, _NOTIFY, _TARGET, _PARAMS]) + "\n"
    tree = get_codec("aruba_aoss").parse(text)
    assert tree.snmp is not None
    assert tree.snmp.v3_users == []
    assert [(h.address, h.v3_user, h.security_level) for h in tree.snmp.trap_hosts] == [_HOST]


def _check_the_host_reaches(job, target: str) -> None:
    """The host is in the output as the target's parser reads it, or the
    output says it is not written and the job is not ``completed``."""
    assert job.rendered, job.error
    back = get_codec(target).parse(job.rendered)
    hosts = [
        (h.address, h.v3_user, h.security_level)
        for h in (back.snmp.trap_hosts if back.snmp else [])
        if h.v3_user
    ]
    if _HOST in hosts:
        return
    said = [line for line in job.rendered.splitlines() if "192.0.2.40" in line and "review:" in line]
    assert said, (target, hosts)
    assert job.status.value != "completed", target


@pytest.mark.parametrize("target", sorted(list_public_codecs()))
def test_a_host_of_an_aoss_config_reaches_every_target(target: str) -> None:
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec(target),
        _aoss(_NOTIFY, _TARGET, _PARAMS), port_rename_map={},
    )
    _check_the_host_reaches(job, target)


def test_no_target_writes_no_v3_host_and_says_nothing() -> None:
    """Every target writes the host, or a comment line for it, as the
    guard of every target pins them (``WRITTEN``): none is left out of
    the test above as a gap of its own."""
    assert sorted(name for name, how in WRITTEN.items() if how == "none") == []


def test_the_check_fails_on_an_output_with_no_host() -> None:
    """Handed the output with its host's lines taken out, as 0.8.1 wrote
    it, the check fails."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec("aruba_aoss"),
        _aoss(_NOTIFY, _TARGET, _PARAMS), port_rename_map={},
    )
    job.rendered = "".join(
        line for line in job.rendered.splitlines(keepends=True)
        if not line.startswith(("snmpv3 notify", "snmpv3 targetaddress", "snmpv3 params"))
    )
    with pytest.raises(AssertionError):
        _check_the_host_reaches(job, "aruba_aoss")


def test_aoss_onto_aoss_is_the_host_and_completed() -> None:
    """Between two AOS-S configs the host is written as it was read, and
    nothing about it holds the job."""
    job = run_plan_with_checked_names(
        get_codec("aruba_aoss"), get_codec("aruba_aoss"),
        _aoss(_NOTIFY, _TARGET, _PARAMS), port_rename_map={},
    )
    assert _read(job.rendered) == ([_HOST], [])
    assert not [line for line in job.rendered.splitlines() if "review:" in line]
