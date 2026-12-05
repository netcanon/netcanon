"""An SNMPv3 user onto VyOS: a passphrase is written as
``plaintext-password``, and a user VyOS would refuse is a review line.

VyOS sets a v3 user's keys with ``auth plaintext-password`` and
``privacy plaintext-password``, and on commit derives a key from each and
its own engine ID and writes it back as ``encrypted-password`` (VyOS
documentation, ``service snmp``; vyos-1x ``service_snmp.py``).  So a
passphrase from any source has a portable form there, and a key another
device localised or encrypted has none.  Up to 0.8.1 every user from
another vendor was refused, a passphrase included.

VyOS's validator refuses a user with no group, no authentication password
or no privacy password (vyos-1x ``service_snmp.py``, the 1.4 branch and
the current one), the documentation asks for a plaintext password of at
least 8 characters, and ``auth type`` is md5 or sha and ``privacy type``
des or aes (AES-128).  Each such user is a review line in place of the
user -- written, it would fail the whole commit -- said in the job's
warnings, and the job is ``partial``.  Up to 0.8.1 a user with no
authentication was left out with no line, one with no privacy written
without it, every SHA-2 written ``sha``, AES-192/256 ``aes`` and 3DES
``des``, in jobs that said ``completed``.

What each shape comes to is typed below by hand, and each job is read
from the output's text and from the output parsed again with the VyOS
parser, never from the renderer's own helpers.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration import _usm_keys
from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.registry import get_codec
from netcanon.migration.codecs.vyos import render as vyos_render
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

AUTH_KEY = "fakeAuthPass"
PRIV_KEY = "fakePrivPass"
WHOLE: dict[str, str] = {
    "group": "fakeGroup", "group_access": "read",
    "auth_protocol": "sha", "auth_passphrase": AUTH_KEY, "auth_kind": "plaintext",
    "priv_protocol": "aes", "priv_passphrase": PRIV_KEY, "priv_kind": "plaintext",
}

#: Each shape of user from IOS-XE: the fields that differ from WHOLE, and
#: what the output holds for it -- ``("written", (auth type, privacy
#: type))`` or ``("left out", <words of the review line>)``.
SHAPES: dict[str, tuple[dict[str, str], tuple[str, Any]]] = {
    "whole": ({}, ("written", ("sha", "aes"))),
    "md5 and des": (
        {"auth_protocol": "md5", "priv_protocol": "des"}, ("written", ("md5", "des")),
    ),
    "aes128": ({"priv_protocol": "aes128"}, ("written", ("sha", "aes"))),
    "a localised key": ({"auth_kind": "localised"}, ("left out", "USM keys are")),
    "an encrypted privacy key": ({"priv_kind": "encrypted"}, ("left out", "USM keys are")),
    "no authentication": (
        {"auth_protocol": "", "auth_passphrase": "", "auth_kind": ""},
        ("left out", "no authentication,"),
    ),
    "no authentication key": (
        {"auth_passphrase": "", "auth_kind": ""}, ("left out", "no authentication key"),
    ),
    "no privacy": (
        {"priv_protocol": "", "priv_passphrase": "", "priv_kind": ""},
        ("left out", "no privacy,"),
    ),
    "no privacy key": (
        {"priv_passphrase": "", "priv_kind": ""}, ("left out", "no privacy key"),
    ),
    "a privacy key and no protocol": (
        {"priv_protocol": ""}, ("left out", "a privacy key with no privacy protocol"),
    ),
    "no group": ({"group": ""}, ("left out", "no group")),
    "a short passphrase": (
        {"priv_passphrase": "fake123"}, ("left out", "privacy passphrase of this user is shorter"),
    ),
    "sha256": ({"auth_protocol": "sha256"}, ("left out", "no sha256 authentication")),
    "aes256": ({"priv_protocol": "aes256"}, ("left out", "no aes256 encryption")),
    "3des": ({"priv_protocol": "3des"}, ("left out", "no 3des encryption")),
}

#: Each privacy protocol written, with the protocol it is read back as.
BACK = {"aes": "aes", "des": "des"}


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
    """A job onto VyOS, from IOS-XE, of a user of *shape*."""
    fields, _ = SHAPES[shape]
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(name="fakeUser", **{**WHOLE, **fields}),
    ]))
    return run_plan(
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("vyos"), "x\n",
    )


def _problems(shape: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *shape* onto VyOS, a
    sentence each."""
    fields, (outcome, expected) = SHAPES[shape]
    text = job.rendered or ""
    lines = [ln.strip() for ln in text.splitlines()]
    records = [ln for ln in lines if ln.startswith("user fakeUser")]
    said = [ln for ln in lines if "fakeUser" in ln and "review:" in ln]
    warned = [w for w in job.warnings if "fakeUser" in w]
    back = get_codec("vyos").parse(text).snmp
    users = list(back.v3_users) if back else []
    problems: list[str] = []
    if outcome == "left out":
        if records:
            problems.append(f"the user is written: {records}")
        for key in (AUTH_KEY, PRIV_KEY, fields.get("priv_passphrase", PRIV_KEY)):
            if key and key in text:
                problems.append("a key of the user is in the output")
        if len(said) != 1 or expected not in said[0]:
            problems.append(f"the lines that say it are {said}")
        if users:
            problems.append(f"it is read back as {[u.name for u in users]}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    auth, priv = expected
    want_lines = [
        f"plaintext-password {AUTH_KEY}", f"type {auth}",
        f"plaintext-password {PRIV_KEY}", f"type {priv}", "group fakeGroup",
    ]
    if records != ["user fakeUser {"]:
        problems.append(f"the user is written as {records}")
    missing = [w for w in want_lines if w not in lines]
    if missing:
        problems.append(f"the output has no line {missing}")
    if "encrypted-password" in text:
        problems.append("a passphrase is written as encrypted-password")
    got = [
        (u.name, u.group, u.auth_protocol, u.auth_passphrase, u.auth_kind,
         u.priv_protocol, u.priv_passphrase, u.priv_kind)
        for u in users
    ]
    want = [("fakeUser", "fakeGroup", auth, AUTH_KEY, "plaintext",
             BACK[priv], PRIV_KEY, "plaintext")]
    if got != want:
        problems.append(f"it is read back as {got}, not as {want}")
    if said or warned:
        problems.append(f"it is said: {said} {warned}")
    if job.status is not MigrationJobStatus.completed:
        problems.append(f"the job is {job.status.value}")
    return problems


@pytest.mark.parametrize("shape", list(SHAPES))
def test_each_user_is_written_as_vyos_takes_it_or_said(shape: str) -> None:
    assert _problems(shape, _job(shape)) == []


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_a_passphrase_refused(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(_usm_keys._TARGET_USM_ACCEPTS, "vyos", frozenset())
        assert _problems("whole", _job("whole"))

    def test_a_localised_key_written(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(vyos_render, "refuses_snmpv3_user", lambda user, source: False)
        assert _problems("a localised key", _job("a localised key"))

    def test_a_user_vyos_refuses_written(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(vyos_render, "snmpv3_not_written", lambda user, source: "")
        for shape in ("no privacy", "no group", "a short passphrase"):
            assert _problems(shape, _job(shape)), shape

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(vyos_render._SNMPV3_AUTH, "sha256", "sha")
        assert _problems("sha256", _job("sha256"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("no privacy")
        quiet = [w for w in job.warnings if "fakeUser" not in w]
        assert quiet != job.warnings
        assert _problems("no privacy", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))

    def test_a_passphrase_written_as_a_key(self) -> None:
        job = _job("whole")
        rendered = (job.rendered or "").replace("plaintext-password", "encrypted-password")
        assert _problems("whole", job.model_copy(update={"rendered": rendered}))
