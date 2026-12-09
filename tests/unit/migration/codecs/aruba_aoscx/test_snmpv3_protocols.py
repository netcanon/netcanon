"""An AOS-CX SNMPv3 user's protocols, written as the switch names them,
and never as another algorithm.

AOS-CX's ``snmpv3 user`` takes ``auth`` md5, sha, sha224, sha256, sha384
or sha512, and ``priv`` des, aes, aes192 or aes256; the SHA-2 and the
longer AES protocols came with 10.13 (HPE, AOS-CX SNMP/MIB Guide,
``snmpv3 user``), and an output from another vendor is stamped 10.13.
The tables below are typed by hand from that page, not read from the
codec.  A canonical protocol the switch has is written as its keyword
and read back as the same protocol; one it has not (``3des``) is a
review line in place of the user, said in the job's warnings, and the
job is ``partial``.  Up to 0.8.1 every SHA-2 was written ``sha``,
``aes192`` and ``aes256`` ``aes``, and ``3des`` ``des``: a user keyed
with another hash, which authenticates no manager, or encrypted with
another cipher, in a job that said ``completed``.  A user with no
privacy is written under a review line, since the switch's default
security level disables it (``test_snmpv3_users_whole.py``).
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

#: Each canonical authentication protocol and the AOS-CX keyword it is
#: written as, or ``None`` where the switch has none.
AUTH: dict[str, str | None] = {
    "md5": "md5", "sha": "sha", "sha224": "sha224",
    "sha256": "sha256", "sha384": "sha384", "sha512": "sha512",
}

#: Each canonical privacy protocol and the AOS-CX keyword it is written
#: as, or ``None`` where the switch has none.
PRIV: dict[str, str | None] = {
    "des": "des", "3des": None, "aes": "aes", "aes128": "aes",
    "aes192": "aes192", "aes256": "aes256",
}

#: What a protocol is read back as, where not itself: ``aes128`` is
#: AES-128, which AOS-CX calls ``aes``.
BACK = {"aes128": "aes"}

#: Each keyword the reference lists, with the canonical protocol it is
#: read as.
READS: dict[str, dict[str, str]] = {
    "auth": {
        "md5": "md5", "sha": "sha", "sha224": "sha224", "sha256": "sha256",
        "sha384": "sha384", "sha512": "sha512",
    },
    "priv": {"des": "des", "aes": "aes", "aes192": "aes192", "aes256": "aes256"},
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
    """A job onto AOS-CX of a user of *auth* and *priv*, whose keys are
    passphrases (which AOS-CX takes from any source, as ``plaintext``),
    and whose group grants it read and write access, so that nothing
    is said of the grant."""
    tree = CanonicalIntent(hostname="r1", snmp=CanonicalSNMP(v3_users=[
        CanonicalSNMPv3User(
            name="fakeUser", group_access="read-write",
            auth_protocol=auth, auth_passphrase="fakeAuthPass", auth_kind="plaintext",
            priv_protocol=priv,
            priv_passphrase="fakePrivPass" if priv else "",
            priv_kind="plaintext" if priv else "",
        ),
    ]))
    return run_plan(
        _Gives(get_codec("cisco_iosxe_cli"), tree), get_codec("aruba_aoscx"), "x\n",
    )


def _problems(auth: str, priv: str, job: Any) -> list[str]:
    """What is wrong with *job*, the user of *auth* and *priv* onto
    AOS-CX, a sentence each: read from the output's text and from the
    output parsed again, never from the codec's own tables."""
    lines = (job.rendered or "").splitlines()
    records = [ln for ln in lines if ln.startswith("snmpv3 user fakeUser ")]
    said = [ln for ln in lines if ln.startswith("! snmpv3 user fakeUser")]
    warned = [w for w in job.warnings if w.startswith("Review: snmpv3 user fakeUser")]
    back = get_codec("aruba_aoscx").parse(job.rendered or "").snmp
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
    words = records[0].split() if len(records) == 1 else []
    want = [("auth", AUTH[auth])] + ([("priv", PRIV[priv])] if priv else [])
    got = [(k, words[words.index(k) + 1]) for k, _ in want if k in words[:-1]]
    if got != want:
        problems.append(f"the user is written as {records}, not with {want}")
    if users != [("fakeUser", BACK.get(auth, auth), BACK.get(priv, priv))]:
        problems.append(f"it is read back as {users}")
    if not priv:
        # Written, and said: the switch's default security level admits
        # only a user with privacy (test_snmpv3_users_whole.py).
        if len(said) != 1 or "no privacy" not in said[0]:
            problems.append(f"the lines that say it are {said}")
        if len(warned) != 1:
            problems.append(f"the job says {warned}")
        if job.status is not MigrationJobStatus.partial:
            problems.append(f"the job is {job.status.value}")
        return problems
    asks = [ln for ln in said if "check it on the device" in ln]
    if len(asks) != ((auth, priv) in DOUBTED):
        problems.append(f"the lines that ask for a check are {asks}")
    said = [ln for ln in said if ln not in asks]
    if said or warned:
        problems.append(f"it is said: {said} {warned}")
    if job.status is not MigrationJobStatus.completed:
        problems.append(f"the job is {job.status.value}")
    return problems


CASES = [
    *((auth, "aes128") for auth in AUTH),
    *(("sha", priv) for priv in PRIV if priv != "aes128"),
    ("sha256", ""),
    ("sha512", "3des"),
]


@pytest.mark.parametrize(("auth", "priv"), CASES, ids=[f"{a}-{p or 'none'}" for a, p in CASES])
def test_each_protocol_is_the_switchs_own_or_said(auth: str, priv: str) -> None:
    assert _problems(auth, priv, _job(auth, priv)) == []


@pytest.mark.parametrize(
    ("field", "value"),
    [(field, value) for field, values in READS.items() for value in values],
)
def test_the_parser_reads_each_keyword(field: str, value: str) -> None:
    auth = value if field == "auth" else "sha"
    priv = value if field == "priv" else "des"
    tree = get_codec("aruba_aoscx").parse(
        "snmp-server vrf default\n"
        f"snmpv3 user fakeUser auth {auth} auth-pass plaintext fakeAuthPass "
        f"priv {priv} priv-pass plaintext fakePrivPass\n",
    )
    [user] = tree.snmp.v3_users
    got = user.auth_protocol if field == "auth" else user.priv_protocol
    assert got == READS[field][value]


class TestEachCheckFails:
    """Each check of :func:`_problems`, handed the defect it is for."""

    def test_another_hash_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoscx_render._SNMPV3_AUTH, "sha256", "sha")
        assert _problems("sha256", "aes128", _job("sha256", "aes128"))

    def test_a_shorter_key_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoscx_render._SNMPV3_PRIV, "aes256", "aes")
        assert _problems("sha", "aes256", _job("sha", "aes256"))

    def test_a_weaker_cipher_in_place_of_the_sources(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setitem(aoscx_render._SNMPV3_PRIV, "3des", "des")
        assert _problems("sha", "3des", _job("sha", "3des"))

    def test_a_user_left_out_and_not_said(self) -> None:
        job = _job("sha", "3des")
        quiet = [w for w in job.warnings if not w.startswith("Review: ")]
        assert quiet != job.warnings
        assert _problems("sha", "3des", job.model_copy(update={
            "warnings": quiet, "status": MigrationJobStatus.completed,
        }))
