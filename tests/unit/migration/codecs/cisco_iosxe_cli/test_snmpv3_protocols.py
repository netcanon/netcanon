"""A Cisco IOS-XE SNMPv3 user's protocols, written as the syntax line
names them, and never as another algorithm or a form IOS-XE does not take.

IOS-XE's ``snmp-server user ... v3`` takes ``auth`` md5, sha (SHA-1) or,
from 17.10.1a, ``sha-2`` with a size of 256, 384 or 512, and ``priv`` des,
3des or ``aes`` with a size of 128, 192 or 256; "The SHA-2 authentication
level only supports AES" for encryption (Cisco, SNMP Configuration Guide,
IOS XE 17, ``snmp-server user``).  There is no SHA-224.  The tables below
are typed by hand from that page, not read from the codec.  A canonical
protocol IOS-XE has is written as its keyword and read back as the same
protocol; one it has not, or SHA-2 with DES or 3DES, is a review line in
place of the user, said in the job's warnings, and the job is
``partial``.  Up to 0.8.2 every SHA-2 was written as one token
(``auth sha256``), which IOS-XE does not take, and the parser read no
``sha-2`` line at all: such a user was lost and nothing said so.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.cisco_iosxe_cli import render as xe_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: Each canonical authentication protocol and the IOS-XE words it is
#: written as, or ``None`` where IOS-XE has none.
AUTH: dict[str, str | None] = {
    "md5": "md5", "sha": "sha", "sha224": None,
    "sha256": "sha-2 256", "sha384": "sha-2 384", "sha512": "sha-2 512",
}

#: Each canonical privacy protocol and the IOS-XE words it is written as.
PRIV: dict[str, str] = {
    "des": "des", "3des": "3des", "aes": "aes 128", "aes128": "aes 128",
    "aes192": "aes 192", "aes256": "aes 256",
}

#: The authentication protocols that are SHA-2, and the privacy protocols
#: IOS-XE does not pair with one.
SHA2 = {"sha256", "sha384", "sha512"}
NOT_WITH_SHA2 = {"des", "3des"}

#: What a protocol is read back as, where not itself: ``aes`` is AES-128,
#: which IOS-XE writes ``aes 128``.
BACK = {"aes": "aes128"}

#: Each form the syntax line gives, with the canonical protocol it is
#: read as.
READS: dict[str, dict[str, str]] = {
    "auth": {
        "md5": "md5", "sha": "sha", "sha-2 256": "sha256",
        "sha-2 384": "sha384", "sha-2 512": "sha512",
    },
    "priv": {
        "des": "des", "3des": "3des", "aes 128": "aes128",
        "aes 192": "aes192", "aes 256": "aes256",
    },
}


#: The cells whose hash gives less key than the AES cipher takes: the
#: user is written with one line that asks for a check on the device,
#: since the tree does not say which method its source extends the key
#: with (``test_an_aes_key_longer_than_its_hash.py``).
DOUBTED = {("sha", "aes192"), ("sha", "aes256")}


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
    """A job onto IOS-XE of a user of *auth* and *priv*, whose keys are
    passphrases (which IOS-XE takes from any source, and derives from)."""
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="fakeGroup", group_access="read",
            auth_protocol=auth, auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol=priv,
            priv_passphrase="fakePrivPass" if priv else "",
            priv_kind="plaintext" if priv else "",
        ),
    ]))
    return run_plan(
        _Gives(get_codec("arista_eos"), tree), get_codec("cisco_iosxe_cli"), "x\n",
    )


def _lacked(auth: str, priv: str) -> list[str]:
    """Each protocol of the user IOS-XE cannot write it with."""
    lacked = [auth] if AUTH[auth] is None else []
    if auth in SHA2 and priv in NOT_WITH_SHA2:
        lacked.append(priv)
    return lacked


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto IOS-XE,
    a sentence each: read from the output's text and from the output
    parsed again, never from the codec's own tables."""
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith("snmp-server user fakeUser ")]
    said = [ln for ln in lines if ln.startswith("! snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("cisco_iosxe_cli").parse(job.rendered or "").snmp
    users = [(u.name, u.auth_protocol, u.priv_protocol) for u in back.v3_users] if back else []
    lacked = _lacked(auth, priv)
    problems: list[str] = []
    if lacked:
        if records:
            problems.append(f"the user is written: {records}")
        if len(said) != 1 or not all(f" {p} " in said[0] for p in lacked):
            problems.append(f"the lines that say it are {said}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if users:
            problems.append(f"it is read back as {users}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    want = [f" auth {AUTH[auth]} fakeAuthPass"]
    if priv:
        want.append(f" priv {PRIV[priv]} fakePrivPass")
    if len(records) != 1 or not all(w in records[0] for w in want):
        problems.append(f"the user is written as {records}, not with {want}")
    asks = [ln for ln in said if "check it on the device" in ln]
    if len(asks) != ((auth, priv) in DOUBTED):
        problems.append(f"the lines that ask for a check are {asks}")
    said = [ln for ln in said if ln not in asks]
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
    ("sha256", "des"),
    ("sha512", "3des"),
    ("sha384", "aes256"),
    ("sha224", "3des"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_the_devices_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [(field, value) for field, values in READS.items() for value in values],
)
def test_the_parser_reads_each_form(field: str, value: str) -> None:
    auth = value if field == "auth" else "sha"
    priv = value if field == "priv" else "aes 128"
    tree = get_codec("cisco_iosxe_cli").parse(
        f"snmp-server user fakeUser fakeGroup v3 auth {auth} fakeAuthPass "
        f"priv {priv} fakePrivPass\n",
    )
    [user] = tree.snmp.v3_users
    got = user.auth_protocol if field == "auth" else user.priv_protocol
    assert got == READS[field][value]
    assert (user.auth_passphrase, user.priv_passphrase) == ("fakeAuthPass", "fakePrivPass")


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_a_form_iosxe_does_not_take(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(xe_render._SNMPV3_AUTH, "sha256", "sha256")
        assert _problems("sha256", "aes128", _job("sha256", "aes128"))

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(xe_render._SNMPV3_AUTH, "sha224", "sha-2 256")
        assert _problems("sha224", "aes128", _job("sha224", "aes128"))

    def test_another_size_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(xe_render._SNMPV3_PRIV, "aes256", "aes 128")
        assert _problems("sha", "aes256", _job("sha", "aes256"))

    def test_a_pairing_iosxe_refuses(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(xe_render, "_SHA2_PRIV", frozenset(PRIV))
        assert _problems("sha256", "des", _job("sha256", "des"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha224", "aes128")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha224", "aes128", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))
