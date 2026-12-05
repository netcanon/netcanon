"""An AOS-S SNMPv3 user's protocols, written as the ``snmpv3 user`` syntax
names them, and never as another algorithm or a keyword it does not name.

AOS-S's ``snmpv3 user`` names ``auth md5`` and ``auth sha`` (SHA-1), and
``priv des`` and ``priv aes`` (AES-128) (Aruba, AOS-S Management and
Configuration Guide; the grammar the parser was written from, observed
on 2930F and 3810M).  It names no SHA-2 and no AES-192; the guide says
that non-standard algorithms such as 3-DES are not supported; and
AES-256, listed for SNMPv3 from 16.10.0011, is given no keyword.  The
tables below are typed by hand from that syntax, not read from the
codec.  A canonical protocol the syntax names is written as its keyword
and read back as the same protocol; any other is a review line in place
of the user -- its group binding included -- said in the job's warnings,
and the job is ``partial``.  Up to 0.8.1 each protocol was written as the
source named it (``auth sha256``, ``priv aes256``).
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.aruba_aoss import render as aoss_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: Each canonical authentication protocol and the AOS-S keyword for it, or
#: ``None`` where the syntax names none.
AUTH: dict[str, str | None] = {
    "md5": "md5", "sha": "sha", "sha224": None, "sha256": None,
    "sha384": None, "sha512": None,
}

#: Each canonical privacy protocol and the AOS-S keyword for it, or
#: ``None`` where the syntax names none.
PRIV: dict[str, str | None] = {
    "des": "des", "3des": None, "aes": "aes", "aes128": "aes",
    "aes192": None, "aes256": None,
}

#: What a protocol is read back as: ``aes`` is AES-128.
BACK = {"aes": "aes128"}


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


def _job(auth: str, priv: str) -> Any:
    """A job onto AOS-S of a user of *auth* and *priv*, whose keys are
    passphrases (which AOS-S takes from any source, and derives a key
    from).  The user is in a group of the switch, from AOS-S, so that its
    group is bound and says nothing (``test_a_v3_users_group.py`` is the
    group's)."""
    tree = CanonicalIntent(hostname="a1", source_vendor="aruba_aoss", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="managerpriv",
            auth_protocol=auth, auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol=priv,
            priv_passphrase="fakePrivPass" if priv else "",
            priv_kind="plaintext" if priv else "",
        ),
    ]))
    return run_plan(
        _Gives(get_codec("aruba_aoss"), tree), get_codec("aruba_aoss"), "x\n",
    )


def _lacked(auth: str, priv: str) -> list[str]:
    """Each protocol of the user the AOS-S syntax names no keyword for."""
    return [p for p, table in ((auth, AUTH), (priv, PRIV)) if p and table[p] is None]


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto AOS-S,
    a sentence each: read from the output's text and from the output
    parsed again, never from the codec's own tables."""
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith('snmpv3 user "fakeUser"')]
    bound = [ln for ln in lines if ln.startswith("snmpv3 group ") and ' user "fakeUser" ' in ln]
    said = [ln for ln in lines if ln.startswith("; snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("aruba_aoss").parse(job.rendered or "").snmp
    users = [(u.name, u.auth_protocol, u.priv_protocol) for u in back.v3_users] if back else []
    lacked = _lacked(auth, priv)
    problems: list[str] = []
    if lacked:
        if records or bound:
            problems.append(f"the user is written: {records} {bound}")
        if len(said) != 1 or not all(f" {p} " in said[0] for p in lacked):
            problems.append(f"the lines that say it are {said}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if users:
            problems.append(f"it is read back as {users}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    want = f'snmpv3 user "fakeUser" auth {AUTH[auth]} "fakeAuthPass"'
    if priv:
        want += f' priv {PRIV[priv]} "fakePrivPass"'
    if records != [want]:
        problems.append(f"the user is written as {records}, not as {want!r}")
    if len(bound) != 1:
        problems.append(f"its group is bound by {bound}")
    if said or warned:
        problems.append(f"it is said: {said} {warned}")
    if users != [("fakeUser", auth, BACK.get(priv, priv))]:
        problems.append(f"it is read back as {users}")
    if job.status is not MigrationJobStatus.completed:
        problems.append(f"the job is {job.status.value}")
    return problems


CASES = [
    *((auth, "aes128") for auth in AUTH),
    *(("sha", priv) for priv in PRIV if priv != "aes128"),
    ("md5", ""),
    ("sha256", ""),
    ("md5", "des"),
    ("sha224", "3des"),
    ("sha256", "aes256"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_the_devices_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_a_keyword_the_syntax_does_not_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoss_render._SNMPV3_AUTH, "sha256", "sha256")
        assert _problems("sha256", "aes128", _job("sha256", "aes128"))

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoss_render._SNMPV3_AUTH, "sha512", "sha")
        assert _problems("sha512", "aes128", _job("sha512", "aes128"))

    def test_another_cipher_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoss_render._SNMPV3_PRIV, "3des", "des")
        assert _problems("sha", "3des", _job("sha", "3des"))

    def test_another_size_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoss_render._SNMPV3_PRIV, "aes256", "aes")
        assert _problems("sha", "aes256", _job("sha", "aes256"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha", "aes256")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha", "aes256", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))

    def test_a_binding_left_behind(self) -> None:
        job = _job("sha", "aes256")
        rendered = (job.rendered or "") + (
            'snmpv3 group "fakeGroup" user "fakeUser" sec-model ver3\n'
        )
        assert _problems("sha", "aes256", job.model_copy(update={"rendered": rendered}))
