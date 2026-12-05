"""A Junos SNMPv3 user's protocols, written as the statements Junos has,
and never as another algorithm or a statement it does not have.

Under ``snmp v3 usm local-engine user <name>`` Junos has
``authentication-md5``, ``authentication-sha`` and, from 21.1R1,
``authentication-sha224`` to ``authentication-sha512``; and
``privacy-des``, ``privacy-3des``, ``privacy-aes128`` and, from 24.2R1 on
the platforms Juniper lists, ``privacy-aes256`` (Juniper, the
``junos-conf-snmp`` YANG module of 21.4R1 and of 24.2R1).  Neither module
has an AES-192.  The tables below are typed by hand from those modules,
not read from the codec.  A canonical protocol Junos has is written as
its statement and read back as the same protocol; one it has not is a
review line in place of the user -- its VACM binding included -- said in
the job's warnings, and the job is ``partial``.  Up to 0.8.1 a user of
AES-192 was written ``privacy-aes192``, which Junos does not have.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.juniper_junos import render as junos_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: Each canonical authentication protocol and the Junos statement for it.
AUTH: dict[str, str] = {
    "md5": "authentication-md5", "sha": "authentication-sha",
    "sha224": "authentication-sha224", "sha256": "authentication-sha256",
    "sha384": "authentication-sha384", "sha512": "authentication-sha512",
}

#: Each canonical privacy protocol and the Junos statement for it, or
#: ``None`` where Junos has none.
PRIV: dict[str, str | None] = {
    "des": "privacy-des", "3des": "privacy-3des", "aes": "privacy-aes128",
    "aes128": "privacy-aes128", "aes192": None, "aes256": "privacy-aes256",
}

#: What a protocol is read back as, where not itself: ``aes`` is AES-128,
#: which Junos writes ``privacy-aes128``.
BACK = {"aes": "aes128"}

#: Each statement a line can hold, with the canonical protocol it is read
#: as: the modules' statements, and ``privacy-aes192``, which releases up
#: to 0.8.1 wrote.
READS: dict[str, dict[str, str]] = {
    "authentication": {
        "authentication-md5": "md5", "authentication-sha": "sha",
        "authentication-sha224": "sha224", "authentication-sha256": "sha256",
        "authentication-sha384": "sha384", "authentication-sha512": "sha512",
    },
    "privacy": {
        "privacy-des": "des", "privacy-3des": "3des",
        "privacy-aes128": "aes128", "privacy-aes256": "aes256",
        "privacy-aes192": "aes192",
    },
}

_USM = "set snmp v3 usm local-engine user fakeUser "


#: The cells whose hash gives less key than the AES cipher takes: the
#: user is written with one line that asks for a check on the device,
#: since the tree does not say which method its source extends the key
#: with (``test_an_aes_key_longer_than_its_hash.py``).
DOUBTED = {("sha", "aes256")}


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
    """A job onto Junos of a user of *auth* and *priv*, whose keys are
    passphrases (which Junos takes from any source, through its
    ``-password`` statements, and derives a key from)."""
    tree = CanonicalIntent(hostname="j1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="fakeGroup", group_access="read",
            auth_protocol=auth, auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol=priv,
            priv_passphrase="fakePrivPass" if priv else "",
            priv_kind="plaintext" if priv else "",
        ),
    ]))
    return run_plan(
        _Gives(get_codec("arista_eos"), tree), get_codec("juniper_junos"), "x\n",
    )


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto Junos,
    a sentence each: read from the output's text and from the output
    parsed again, never from the codec's own tables."""
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith(_USM)]
    bound = [ln for ln in lines if " security-name fakeUser " in f"{ln} "]
    said = [ln for ln in lines if ln.startswith("# snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("juniper_junos").parse(job.rendered or "").snmp
    users = [(u.name, u.auth_protocol, u.priv_protocol) for u in back.v3_users] if back else []
    problems: list[str] = []
    if priv and PRIV[priv] is None:
        if records or bound:
            problems.append(f"the user is written: {records} {bound}")
        if len(said) != 1 or f" {priv} " not in said[0]:
            problems.append(f"the lines that say it are {said}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if users:
            problems.append(f"it is read back as {users}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    want = [f'{_USM}{AUTH[auth]} authentication-password "fakeAuthPass"']
    if priv:
        want.append(f'{_USM}{PRIV[priv]} privacy-password "fakePrivPass"')
    if sorted(records) != sorted(want):
        problems.append(f"the user is written as {records}, not as {want}")
    if len(bound) != 1:
        problems.append(f"its group is bound by {bound}")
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
    ("sha224", "3des"),
    ("sha512", "aes192"),
    ("sha384", "aes256"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_the_devices_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


@pytest.mark.parametrize(
    ("half", "statement"),
    [(half, statement) for half, statements in READS.items() for statement in statements],
)
def test_the_parser_reads_each_statement(half: str, statement: str) -> None:
    auth = statement if half == "authentication" else "authentication-sha"
    priv = statement if half == "privacy" else "privacy-aes128"
    tree = get_codec("juniper_junos").parse(
        f'{_USM}{auth} authentication-password "fakeAuthPass"\n'
        f'{_USM}{priv} privacy-password "fakePrivPass"\n',
    )
    [user] = tree.snmp.v3_users
    got = user.auth_protocol if half == "authentication" else user.priv_protocol
    assert got == READS[half][statement]
    assert (user.auth_passphrase, user.priv_passphrase) == ("fakeAuthPass", "fakePrivPass")


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_a_statement_junos_does_not_have(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(junos_render._SNMPV3_PRIV, "aes192", "privacy-aes192")
        assert _problems("sha", "aes192", _job("sha", "aes192"))

    def test_another_cipher_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(junos_render._SNMPV3_PRIV, "3des", "privacy-des")
        assert _problems("sha", "3des", _job("sha", "3des"))

    def test_another_size_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(junos_render._SNMPV3_PRIV, "aes256", "privacy-aes128")
        assert _problems("sha", "aes256", _job("sha", "aes256"))

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(junos_render._SNMPV3_AUTH, "sha512", "authentication-sha256")
        assert _problems("sha512", "aes128", _job("sha512", "aes128"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha", "aes192")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha", "aes192", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))

    def test_a_binding_left_behind(self) -> None:
        job = _job("sha", "aes192")
        rendered = (job.rendered or "") + (
            "set snmp v3 vacm security-to-group security-model usm "
            "security-name fakeUser group fakeGroup\n"
        )
        assert _problems("sha", "aes192", job.model_copy(update={"rendered": rendered}))
