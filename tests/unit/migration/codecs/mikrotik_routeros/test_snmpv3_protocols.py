"""A RouterOS SNMPv3 user's protocols, written as the router names them,
and never as another algorithm.

RouterOS's ``authentication-protocol`` is MD5, SHA1, SHA256, SHA384 or
SHA512, and its ``encryption-protocol`` DES, AES (AES-128) or AES256
(MikroTik, CLI reference, ``/snmp community``, 7.26).  The tables below
are typed by hand from that page, not read from the codec.  A canonical
protocol the router has is written as its value and read back as the
same protocol; one it has not (``sha224``, ``aes192``, ``3des``) is a
review line in place of the user, said in the job's warnings, and the
job is ``partial``.  Up to 0.8.2 ``sha224`` was written ``SHA256``,
``sha384`` ``SHA512`` and ``3des`` ``DES``: a user keyed with another
hash, which authenticates no manager, or encrypted with a weaker
cipher, in a job that said ``completed``.
"""
from __future__ import annotations

from typing import Any

import pytest

from netcanon.migration.canonical.intent import (
    CanonicalIntent,
    CanonicalSNMP,
    CanonicalSNMPv3User,
)
from netcanon.migration.codecs.mikrotik_routeros import render as routeros_render
from netcanon.migration.codecs.registry import get_codec
from netcanon.models.migration import MigrationJobStatus
from netcanon.services.migration_pipeline import run_plan

pytestmark = pytest.mark.unit

#: Each canonical authentication protocol and the RouterOS value it is
#: written as, or ``None`` where the router has none.
AUTH: dict[str, str | None] = {
    "md5": "MD5", "sha": "SHA1", "sha224": None,
    "sha256": "SHA256", "sha384": "SHA384", "sha512": "SHA512",
}

#: Each canonical privacy protocol and the RouterOS value it is written
#: as, or ``None`` where the router has none.
PRIV: dict[str, str | None] = {
    "des": "DES", "3des": None, "aes": "AES", "aes128": "AES",
    "aes192": None, "aes256": "AES256",
}

#: What a protocol is read back as, where not itself: ``aes`` is
#: AES-128.
BACK = {"aes": "aes128"}

#: Each value the CLI reference lists, and the ``-cfb`` names an earlier
#: release may print, with the canonical protocol it is read as.
READS: dict[str, dict[str, str]] = {
    "authentication-protocol": {
        "MD5": "md5", "SHA1": "sha", "SHA256": "sha256",
        "SHA384": "sha384", "SHA512": "sha512",
    },
    "encryption-protocol": {
        "DES": "des", "AES": "aes128", "AES256": "aes256",
        "aes-128-cfb": "aes128", "aes-192-cfb": "aes192",
        "aes-256-cfb": "aes256",
    },
}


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
    """A job onto RouterOS of a user of *auth* and *priv*, whose keys
    are passphrases (which RouterOS takes from any source), and whose
    group reads every object (which a RouterOS entry does by default;
    a user whose grant is not stated is written under a line,
    ``test_a_v3_users_group_is_declared.py``)."""
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group="G", group_access="read",
            auth_protocol=auth, auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol=priv,
            priv_passphrase="fakePrivPass" if priv else "",
            priv_kind="plaintext" if priv else "",
        ),
    ]))
    return run_plan(
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("mikrotik_routeros"), "x\n",
    )


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto
    RouterOS, a sentence each: read from the output's text and from
    the output parsed again, never from the codec's own tables."""
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith("add ") and "name=fakeUser" in ln.split()]
    said = [ln for ln in lines if ln.startswith("# snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("mikrotik_routeros").parse(job.rendered or "").snmp
    users = [(u.name, u.auth_protocol, u.priv_protocol) for u in back.v3_users] if back else []
    lacked = [p for p, table in ((auth, AUTH), (priv, PRIV)) if p and table[p] is None]
    problems: list[str] = []
    if lacked:
        if records:
            problems.append(f"the user is written: {records}")
        if len(said) != 1 or not all(f"{p} " in said[0] for p in lacked):
            problems.append(f"the lines that say it are {said}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if users:
            problems.append(f"it is read back as {users}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    want = [f"authentication-protocol={AUTH[auth]}"]
    if priv:
        want.append(f"encryption-protocol={PRIV[priv]}")
    if len(records) != 1 or not all(w in records[0].split() for w in want):
        problems.append(f"the user is written as {records}, not with {want}")
    asks = [ln for ln in said if "check it on the device" in ln]
    if len(asks) != ((auth, priv) in DOUBTED):
        problems.append(f"the lines that ask for a check are {asks}")
    said = [ln for ln in said if ln not in asks]
    if said or warned:
        problems.append(f"it is said: {said} {warned}")
    if users != [("fakeUser", BACK.get(auth, auth), BACK.get(priv, priv))]:
        problems.append(f"it is read back as {users}")
    if job.status is not MigrationJobStatus.completed:
        problems.append(f"the job is {job.status.value}")
    return problems


CASES = [
    *((auth, "aes128") for auth in AUTH),
    *(("sha", priv) for priv in PRIV if priv != "aes128"),
    ("sha256", ""),
    ("sha224", "3des"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_the_routers_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


@pytest.mark.parametrize(
    ("prop", "value"),
    [(prop, value) for prop, values in READS.items() for value in values],
)
def test_the_parser_reads_each_value(prop: str, value: str) -> None:
    other = "encryption-protocol=DES" if prop == "authentication-protocol" else (
        "authentication-protocol=SHA1"
    )
    tree = get_codec("mikrotik_routeros").parse(
        "/snmp\nset enabled=yes\n/snmp community\n"
        f"add name=fakeUser security=private {prop}={value} {other}\n",
    )
    [user] = tree.snmp.v3_users
    got = user.auth_protocol if prop == "authentication-protocol" else user.priv_protocol
    assert got == READS[prop][value]


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(routeros_render._SNMPV3_AUTH, "sha224", "SHA256")
        assert _problems("sha224", "aes128", _job("sha224", "aes128"))

    def test_a_weaker_cipher_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(routeros_render._SNMPV3_PRIV, "3des", "DES")
        assert _problems("sha", "3des", _job("sha", "3des"))

    def test_a_name_the_router_does_not_list(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(routeros_render._SNMPV3_PRIV, "aes256", "aes-256-cfb")
        assert _problems("sha", "aes256", _job("sha", "aes256"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha224", "aes128")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha224", "aes128", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))
