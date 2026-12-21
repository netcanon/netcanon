"""An AOS-CX SNMPv3 user is written whole, or a review line says why not.

AOS-CX's ``snmpv3 user`` takes ``auth`` as optional, and ``priv`` only
after it, each protocol with its key (HPE, AOS-CX SNMP/MIB Guide,
``snmpv3 user``).  Which users the switch admits is a setting of the
whole switch, ``snmpv3 security-level``: its default, ``auth-privacy``,
admits only a user with authentication and privacy, and ``auth`` admits
one with authentication alone too (HPE, AOS-CX command reference,
``snmpv3 security-level``, as its text is indexed).  The output does not
change that setting, so:

* a user with no authentication is a review line in place of the user;
* so is a user that has a protocol and not its key, or a privacy key and
  no privacy protocol -- up to 0.8.2 the first was written with an empty
  slot after ``auth-pass plaintext`` or ``priv-pass plaintext``, and the
  second with no privacy at all;
* a user with no privacy is written as the source holds it, under a
  review line: at the default level the switch disables it;
* a user with neither key, from another vendor, was already a review
  line (there is nothing to carry), and stays one.

Each is said in the job's warnings and the job is ``partial``.  Up to
0.8.2 a user with no authentication was left out with no line, in a job
that said ``completed``.  What each shape comes to is typed below by
hand, and each job is read from the output's text and from the output
parsed again, never from the renderer's own helpers.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.aruba_aoscx import render as aoscx_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

AUTH = {"auth_passphrase": "fakeAuthPass", "auth_kind": "plaintext"}
PRIV = {"priv_passphrase": "fakePrivPass", "priv_kind": "plaintext"}

#: Each user's group grants it read and write access, so that the line
#: ends with its level and nothing is said of the grant
#: (``test_a_v3_users_group_is_declared.py``).
WHOLE = (
    "snmpv3 user fakeUser auth sha auth-pass plaintext fakeAuthPass "
    "priv aes priv-pass plaintext fakePrivPass access-level rw"
)
NO_PRIVACY = (
    "snmpv3 user fakeUser auth sha auth-pass plaintext fakeAuthPass "
    "access-level rw"
)

#: Each shape of user: its fields, and what the output holds for it --
#: ``("left out", <words of the review line>)``, ``("said", <the line
#: written>)`` or ``("whole", <the line written>)``.
SHAPES: dict[str, tuple[dict[str, str], tuple[str, str]]] = {
    "no authentication": ({}, ("left out", "no authentication,")),
    "no authentication, privacy": (
        {"priv_protocol": "aes", **PRIV}, ("left out", "no authentication,"),
    ),
    "no authentication key": (
        {"auth_protocol": "sha", "priv_protocol": "aes", **PRIV},
        ("left out", "no authentication key"),
    ),
    "no privacy key": (
        {"auth_protocol": "sha", **AUTH, "priv_protocol": "aes"},
        ("left out", "no privacy key"),
    ),
    "a privacy key and no protocol": (
        {"auth_protocol": "sha", **AUTH, **PRIV},
        ("left out", "a privacy key with no privacy protocol"),
    ),
    "neither key": (
        {"auth_protocol": "sha", "priv_protocol": "aes"},
        ("left out", "USM key"),
    ),
    "no privacy": ({"auth_protocol": "sha", **AUTH}, ("said", NO_PRIVACY)),
    "whole": (
        {"auth_protocol": "sha", **AUTH, "priv_protocol": "aes", **PRIV},
        ("whole", WHOLE),
    ),
}


class _Gives:
    """A source that gives *tree* for any text, and is otherwise the
    codec it stands in front of."""

    def __init__(self, codec: Any, tree: CanonicalIntent) -> None:
        self._codec = codec
        self._tree = tree

    def __getattr__(self, name: str) -> Any:
        return getattr(self._codec, name)

    def parse(self, text: str) -> CanonicalIntent:
        return self._tree.model_copy(deep=True)


def _job(shape: str) -> Any:
    """A job onto AOS-CX, from IOS-XE, of a user of *shape*."""
    fields, _ = SHAPES[shape]
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(name="fakeUser", group_access="read-write", **fields),
    ]))
    return run_plan(
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("aruba_aoscx"), "x\n",
    )


def _problems(shape: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *shape* onto AOS-CX, a
    sentence each."""
    _, (outcome, expected) = SHAPES[shape]
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith("snmpv3 user fakeUser")]
    said = [ln for ln in lines if ln.startswith("! snmpv3 user fakeUser ")]
    warned = [w for w in job.warnings if "fakeUser" in w]
    back = get_codec("aruba_aoscx").parse(job.rendered or "").snmp
    users = [(u.name, u.auth_protocol, u.priv_protocol) for u in back.v3_users] if back else []
    problems: list[str] = []
    if outcome == "left out":
        if records:
            problems.append(f"the user is written: {records}")
        if len(said) != 1 or expected not in said[0]:
            problems.append(f"the lines that say it are {said}")
        if users:
            problems.append(f"it is read back as {users}")
    else:
        if records != [expected]:
            problems.append(f"the user is written as {records}, not as {expected!r}")
        want = [("fakeUser", "sha", "aes" if outcome == "whole" else "")]
        if users != want:
            problems.append(f"it is read back as {users}, not as {want}")
    if outcome == "said" and (len(said) != 1 or "no privacy" not in said[0]):
        problems.append(f"the lines that say it are {said}")
    if outcome == "whole":
        if said or warned:
            problems.append(f"it is said: {said} {warned}")
        if job.status is not MigrationJobStatus.completed:
            problems.append(f"the job is {job.status.value}")
        return problems
    if len(warned) != 1:
        problems.append(f"the job says {warned}")
    if job.status is not MigrationJobStatus.partial:
        problems.append(f"the job is {job.status.value}")
    return problems


@pytest.mark.parametrize("shape", list(SHAPES))
def test_each_user_is_written_whole_or_said(shape: str) -> None:
    assert _problems(shape, _job(shape)) == []


def _empty_slots(text: str) -> list[str]:
    """Each line of *text* that names a key keyword (``auth-pass
    plaintext``) with no value, or another keyword, after it (the
    user's ``access-level`` is the last)."""
    empty = []
    for line in text.splitlines():
        words = line.split()
        for i, word in enumerate(words):
            if word in {"auth-pass", "priv-pass"} and (
                len(words) < i + 3
                or words[i + 2] in {"priv", "auth", "access-level"}
            ):
                empty.append(line)
    return empty


@pytest.mark.parametrize("shape", list(SHAPES))
def test_no_key_slot_is_left_empty(shape: str) -> None:
    assert _empty_slots(_job(shape).rendered or "") == []


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_an_empty_key_slot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aoscx_render, "snmpv3_keys_missing", lambda user: [])
        assert _problems("no privacy key", _job("no privacy key"))

    def test_a_privacy_key_dropped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aoscx_render, "snmpv3_keys_missing", lambda user: [])
        assert _problems("a privacy key and no protocol", _job("a privacy key and no protocol"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("no authentication")
        rendered = "\n".join(
            ln for ln in (job.rendered or "").splitlines()
            if not ln.startswith("! snmpv3 user fakeUser ")
        )
        assert _problems("no authentication", job.model_copy(update={
            "rendered": rendered,
            "warnings": [w for w in job.warnings if "fakeUser" not in w],
            "status": MigrationJobStatus.completed,
        }))

    def test_a_user_of_no_privacy_written_and_not_said(self) -> None:
        job = _job("no privacy")
        quiet = [w for w in job.warnings if "fakeUser" not in w]
        assert quiet != job.warnings
        assert _problems("no privacy", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))

    def test_an_empty_slot_in_the_output(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(aoscx_render, "snmpv3_keys_missing", lambda user: [])
        assert _empty_slots(_job("no privacy key").rendered or "")
        assert _empty_slots(_job("no authentication key").rendered or "")
